"""Follow-up Q&A agent. An LLM plans tool calls over the patrol database; every answer must cite frame ids,
so an operator can check it against the footage. Tools are read-only (SQL runs under a deny-all-writes authorizer).
Without an LLM, a small pattern parser answers the common questions so the demo never goes blank."""
import json
import re
import sqlite3

from . import clock, search
from .vlm import GEMINI_FAST

SCHEMA = """Tables (times are unix epoch seconds; local time = datetime(ts,'unixepoch','{offset}')):
frames(id, clip_id, ts, watch_day, waypoint_id, quality_ok, caption, image_path)
detections(id, frame_id, entity_id, cls, attrs, conf, zone_id, ts)
entities(id, cls, attrs, first_ts, last_ts, on_allowlist)
visits(entity_id, waypoint_id, zone_id, watch_day, start_ts, last_seen_ts, end_ts)
changes(waypoint_id, ts, kind appeared|gone, cls, entity_id, frame)
incidents(id, category, zone_id, entity_id, severity info|warning|critical, status open|acked|closed, verified,
          opened_ts, updated_ts, watch_day, summary, xref_json)
incident_evidence(incident_id, rule_hit_id, frame_id)
rule_hits(rule_id, ts, entity_id, zone_id, frame_id, severity, verdict, reason, incident_id)
actions(incident_id, kind, status, decided_by)
zones/waypoints: see site list below. A watch day runs 06:00 to 06:00 local.
Counting objects: detections are per frame, so never report total detection rows as object counts. Report the most
seen at once (MAX over frames of COUNT per frame and class), per clip when relevant, and say "up to N".
rule_hits.verdict: confirmed = alert raised; rejected = a rule fired but the vision check withdrew it (give its reason);
suppressed = silenced by an operator lesson; second_look = waiting for a closer look; appended = folded into an incident."""

PROMPT = """You are Kestrel's analyst assistant for drone security patrol data at {site}.
Answer the operator's question using tools. Never invent facts; if the data does not show it, say so.
{schema}
Zones: {zones}
Tools (reply with exactly one JSON object per turn):
{{"tool": "sql", "args": {{"query": "SELECT ..."}}}}            read-only SQL, at most 50 rows returned
{{"tool": "search", "args": {{"text": "red truck near gate"}}}}  keyword search over captions, detections and logs
{{"tool": "entity", "args": {{"id": "E-12"}}}}                    one entity's visits, incidents and sightings
{{"tool": "frame", "args": {{"id": 123}}}}                        one frame's caption and detections
{{"tool": "incident", "args": {{"id": 1}}}}                       one incident: rules that fired, VLM check, actions, evidence frames
{{"tool": "hits", "args": {{"zone": "yard_zone"}}}}               every rule that fired in a zone (or "rule": id), incl. ones the vision check rejected — use for "why was X (not) flagged"
{{"answer": "concise answer with times in HH:MM local", "frames": [frame ids that support it]}}
Site hours: {hours}; closed days (whole day counts as after hours): {closed}.
Before saying nothing was flagged or alerted somewhere, call the hits tool for that zone. Prefer one good SQL query over many small ones. Answer as soon as the results are enough; give counts and times.
Cite 1-4 frames. {must}
Conversation so far:
{history}
Tool results so far:
{scratch}
Question: {question}"""


def _ro_authorizer(action, *_):
    ok = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE)
    return sqlite3.SQLITE_OK if action in ok else sqlite3.SQLITE_DENY


def run_sql(db, query, limit=50):
    if not re.match(r"^\s*(select|with)\b", query, re.I):
        return {"error": "only SELECT queries are allowed"}
    db.set_authorizer(_ro_authorizer)
    try:
        cur = db.execute(query)
        cols = [c[0] for c in cur.description or []]
        rows = [list(r) for r in cur.fetchmany(limit)]
        return {"columns": cols, "rows": rows}
    except sqlite3.Error as e:
        return {"error": str(e)}
    finally:
        db.set_authorizer(None)


def entity_info(db, eid):
    e = db.execute("SELECT id, cls, attrs, first_ts, last_ts FROM entities WHERE id=?", (eid,)).fetchone()
    if not e:
        return {"error": f"no entity {eid}"}
    visits = [dict(r) for r in db.execute("SELECT zone_id, start_ts, last_seen_ts, end_ts FROM visits "
                                          "WHERE entity_id=? ORDER BY start_ts LIMIT 20", (eid,))]
    inc = [dict(r) for r in db.execute("SELECT id, severity, summary, status FROM incidents WHERE entity_id=?", (eid,))]
    frames = [r[0] for r in db.execute("SELECT DISTINCT frame_id FROM detections WHERE entity_id=? ORDER BY ts "
                                       "LIMIT 4", (eid,))]
    return {"entity": dict(e), "visits": visits, "incidents": inc, "frames": frames}


def frame_info(db, fid):
    f = db.execute("SELECT id, clip_id, ts, waypoint_id, quality_ok, caption, image_path FROM frames WHERE id=?",
                   (fid,)).fetchone()
    if not f:
        return {"error": f"no frame {fid}"}
    dets = [dict(r) for r in db.execute("SELECT entity_id, cls, attrs, zone_id, conf FROM detections "
                                        "WHERE frame_id=?", (fid,))]
    return {"frame": dict(f), "detections": dets}


def incident_info(db, iid, tz):
    i = db.execute("SELECT id, category, severity, status, verified, zone_id, entity_id, summary, opened_ts, xref_json "
                   "FROM incidents WHERE id=?", (iid,)).fetchone()
    if not i:
        return {"error": f"no incident {iid}"}
    hits = [dict(r) for r in db.execute("SELECT rule_id, verdict, reason, severity, frame_id FROM rule_hits WHERE "
                                        "incident_id=? AND verdict!='appended' ORDER BY ts", (iid,))]
    n = db.execute("SELECT COUNT(*), MIN(frame_id), MAX(frame_id) FROM incident_evidence WHERE incident_id=?",
                   (iid,)).fetchone()
    acts = [dict(r) for r in db.execute("SELECT kind, status FROM actions WHERE incident_id=?", (iid,))]
    return {"incident": dict(i) | {"opened": clock.hhmm(i["opened_ts"], tz)}, "decisions": hits,
            "evidence_frames": {"count": n[0], "first": n[1], "last": n[2]}, "actions": acts}


class Agent:
    def __init__(self, db, site, vlm=None, max_steps=5):
        self.db, self.site, self.vlm, self.max_steps = db, site, vlm, max_steps
        off = clock.local(0, site.timezone).utcoffset().total_seconds() / 3600
        self.offset = f"{'+' if off >= 0 else '-'}{int(abs(off)):02d}:{int(abs(off) % 1 * 60):02d}"

    def _tool(self, name, args):
        if name == "sql":
            return run_sql(self.db, str(args.get("query", "")))
        if name == "search":
            rows = search.keyword(self.db, str(args.get("text", "")), limit=20)
            return [dict(r) | {"time": clock.hhmm(r["ts"], self.site.timezone)} for r in rows]
        if name == "entity":
            return entity_info(self.db, str(args.get("id", "")))
        if name == "frame":
            return frame_info(self.db, int(args.get("id", 0)))
        if name == "hits":
            q, a = "SELECT rule_id, verdict, reason, entity_id, zone_id, frame_id, ts FROM rule_hits WHERE verdict!='appended'", []
            for col in ("zone", "rule"):
                if args.get(col):
                    q += f" AND {'zone_id' if col == 'zone' else 'rule_id'}=?"; a.append(str(args[col]))
            rows = [dict(r) | {"time": clock.hhmm(r["ts"], self.site.timezone)} for r in self.db.execute(q + " ORDER BY ts LIMIT 30", a)]
            return rows or {"note": "no rule fired there"}
        if name == "incident":
            return incident_info(self.db, int(args.get("id", 0)), self.site.timezone)
        return {"error": f"unknown tool {name}"}

    def ask(self, question, history=()):
        """Returns {answer, frames, steps, mode}. history: [(question, answer), ...]"""
        if self.vlm is None:
            return self.fallback(question)
        zones = "; ".join(f"{z.id} ({z.name}, {z.sensitivity}, waypoint {w.id})"
                          for w in self.site.waypoints for z in w.zones)
        hist = "\n".join(f"Q: {q}\nA: {a}" for q, a in list(history)[-4:]) or "(none)"
        steps = []
        for k in range(self.max_steps):
            must = "You have no tool calls left: answer now from the results." if k == self.max_steps - 1 else ""
            scratch = "\n".join(f"{json.dumps(s['call'])} -> {json.dumps(s['result'], default=str)[:3000]}"
                                for s in steps) or "(none)"
            out = self.vlm.ask_json(PROMPT.format(site=self.site.name, schema=SCHEMA.format(offset=self.offset),
                                                  zones=zones, history=hist, scratch=scratch, question=question,
                                                  hours="-".join(self.site.business_hours),
                                                  closed=", ".join(self.site.closed_days) or "none", must=must),
                                    model=GEMINI_FAST)
            if not out:
                break
            if "answer" in out:
                frames = [int(f) for f in out.get("frames", []) if str(f).isdigit()]
                valid = {r[0] for r in self.db.execute(
                    f"SELECT id FROM frames WHERE id IN ({','.join('?' * len(frames))})", frames)} if frames else set()
                return {"answer": out["answer"], "frames": [f for f in frames if f in valid], "steps": steps,
                        "mode": "agent"}
            call = {"tool": out.get("tool"), "args": out.get("args", {})}
            steps.append({"call": call, "result": self._tool(call["tool"], call["args"] or {})})
        res = self.fallback(question)
        res["steps"] = steps
        return res

    # ---------- no-LLM fallback ----------
    def fallback(self, question):
        q, tz, db = question.lower(), self.site.timezone, self.db
        times = re.findall(r"\b(\d{1,2}):(\d{2})\b", q)
        if times:
            days = [r[0] for r in db.execute("SELECT DISTINCT watch_day FROM frames ORDER BY watch_day DESC")]
            day = days[0] if days else None
            t0 = clock.to_ts(day, f"{int(times[0][0]):02d}:{times[0][1]}:00", tz) if day else 0
            t1 = clock.to_ts(day, f"{int(times[-1][0]):02d}:{times[-1][1]}:00", tz) + 59 if len(times) > 1 else t0 + 600
            rows = search.by_time(db, t0, t1)
            kinds = {}
            for r in rows:
                kinds.setdefault(f"{r['attrs'] or r['cls']} in {r['zone_id']}", r["frame_id"])
            ans = ("; ".join(list(kinds)[:8]) or "nothing detected") + f" ({len(rows)} detections)"
            return {"answer": ans, "frames": list(kinds.values())[:4], "steps": [], "mode": "fallback"}
        if "object" in q or "what was seen" in q or "what did you see" in q:
            rows = db.execute("SELECT cls, COUNT(DISTINCT entity_id) n, MIN(frame_id) f FROM detections "
                              "GROUP BY cls ORDER BY n DESC").fetchall()
            return {"answer": "Objects seen: " + ", ".join(f"{r['n']} {r['cls']}" for r in rows) if rows else
                    "no objects detected", "frames": [r["f"] for r in rows][:4], "steps": [], "mode": "fallback"}
        if "incident" in q or "alert" in q:
            rows = db.execute("SELECT i.id, i.summary, MIN(e.frame_id) f FROM incidents i LEFT JOIN incident_evidence e"
                              " ON e.incident_id=i.id WHERE i.severity!='info' GROUP BY i.id ORDER BY i.id").fetchall()
            return {"answer": "; ".join(f"#{r['id']} {r['summary']}" for r in rows) or "no incidents",
                    "frames": [r["f"] for r in rows if r["f"]][:4], "steps": [], "mode": "fallback"}
        words = [w for w in re.findall(r"[a-z]+", q) if len(w) > 2 and w not in
                 {"show", "find", "the", "all", "any", "what", "where", "when", "was", "were", "did", "see", "seen"}]
        rows = search.keyword(db, " OR ".join(words[:3]), 20) if words else []
        rows = [r for r in rows if r["kind"] in ("log", "caption")] or rows
        return {"answer": "; ".join(r["text"] for r in rows[:6]) or "no matching records",
                "frames": [], "steps": [], "mode": "fallback"}


def one_line_summary(db, site, vlm=None, clip_id=None):
    """Bonus: one-sentence summary of a clip (or the whole patrol)."""
    where, args = ("WHERE clip_id=?", (clip_id,)) if clip_id else ("", ())
    # most seen at once in one frame (distinct-entity totals overcount when tracks fragment)
    counts = dict(db.execute(f"SELECT cls, MAX(n) FROM (SELECT d.cls, d.frame_id, COUNT(*) n FROM detections d JOIN frames f "
                             f"ON f.id=d.frame_id {where.replace('clip_id', 'f.clip_id')} GROUP BY d.cls, d.frame_id) "
                             "GROUP BY cls", args).fetchall())
    inc = [r[0] for r in db.execute(
        "SELECT summary FROM incidents i WHERE severity!='info'" +
        (" AND EXISTS (SELECT 1 FROM incident_evidence e JOIN frames f ON f.id=e.frame_id WHERE e.incident_id=i.id "
         "AND f.clip_id=?)" if clip_id else ""), args)]
    caps = [r[0] for r in db.execute(f"SELECT caption FROM frames {where} {'AND' if where else 'WHERE'} "
                                     "caption IS NOT NULL LIMIT 3", args)]
    if vlm:
        out = vlm.ask_json("Write ONE sentence (max 30 words) summarising this drone patrol footage for a security "
                           f"log. Facts: most objects visible at once={counts}; alerts={inc}; scene={caps}. Use only these facts; "
                           "say 'up to N' for counts. "
                           'Return {"summary": "..."}', model=GEMINI_FAST)
        if out and out.get("summary"):
            return out["summary"]
    objs = ", ".join(f"{n} {c}{'s' if n > 1 else ''}" for c, n in sorted(counts.items(), key=lambda kv: -kv[1])[:4])
    return f"Patrol saw {objs or 'no objects'}; {len(inc)} alert{'s' if len(inc) != 1 else ''}" + \
        (f" ({inc[0]})." if inc else ".")
