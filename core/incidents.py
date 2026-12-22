"""Incident folding, escalation, cross-references, and operator feedback with a safety floor."""
import json
from . import clock
from .rules import SEV_RANK
from .trace import trace


class IncidentManager:
    def __init__(self, db, site, events):
        self.db, self.site, self.events = db, site, events

    def group_key(self, rule, entity_id, place):
        parts = {"entity": f"ent:{entity_id}", "zone": f"zone:{place}", "category": f"cat:{rule.category}"}
        return "|".join(parts[b] for b in rule.group.by)

    def find_open(self, key, ts, window_min):
        return self.db.execute("SELECT * FROM incidents WHERE group_key=? AND status='open' AND updated_ts>=? "
                               "ORDER BY id DESC LIMIT 1", (key, ts - window_min * 60)).fetchone()

    def fold(self, rule, hit_id, entity_id, place, frame_id, ts, severity, summary):
        """Returns (incident_id, kind) where kind is 'opened', 'escalated' or 'appended'."""
        key = self.group_key(rule, entity_id, place)
        inc = self.find_open(key, ts, rule.group.window_min)
        if inc is None:
            xref = self._xref(entity_id, ts)
            if xref:
                summary += " — same entity as " + "; ".join(f"Incident #{x['id']} ({x['summary']})" for x in xref)
            cur = self.db.execute(
                "INSERT INTO incidents(group_key, category, zone_id, entity_id, severity, status, opened_ts, updated_ts,"
                " watch_day, summary, xref_json) VALUES (?,?,?,?,?,'open',?,?,?,?,?)",
                (key, rule.category, place, entity_id, severity, ts, ts,
                 clock.watch_day(ts, self.site.timezone), summary, json.dumps(xref)))
            iid, kind = cur.lastrowid, "opened"
        else:
            iid = inc["id"]
            kind = "escalated" if SEV_RANK[severity] > SEV_RANK[inc["severity"]] else "appended"
            if kind == "escalated":
                self.db.execute("UPDATE incidents SET severity=?, summary=?, updated_ts=? WHERE id=?",
                                (severity, summary, ts, iid))
            else:
                self.db.execute("UPDATE incidents SET updated_ts=? WHERE id=?", (ts, iid))
        self.db.execute("UPDATE rule_hits SET incident_id=? WHERE id=?", (iid, hit_id))
        self.db.execute("INSERT INTO incident_evidence(incident_id, rule_hit_id, frame_id) VALUES (?,?,?)",
                        (iid, hit_id, frame_id))
        if kind != "appended":
            trace(self.db, ts, "analyst", f"incident:{kind}", iid, {"rule": rule.id}, {"severity": severity})
            if severity != "info":                    # info = notice, shown in the shift summary, never pushed
                self.events.append({"type": f"incident_{kind}", "incident_id": iid, "severity": severity,
                                    "message": summary, "ts": ts})
        return iid, kind

    def _xref(self, entity_id, ts):
        if not entity_id:
            return []
        wd = clock.watch_day(ts, self.site.timezone)
        rows = self.db.execute("SELECT id, summary, opened_ts FROM incidents WHERE entity_id=? AND watch_day=? "
                               "ORDER BY id", (entity_id, wd)).fetchall()
        return [{"id": r["id"], "summary": r["summary"].split(" — same entity")[0]} for r in rows]

    # ---------- operator feedback ----------
    def feedback(self, incident_id, verdict, reason, ts):
        self.db.execute("INSERT INTO feedback(incident_id, verdict, reason, ts) VALUES (?,?,?,?)",
                        (incident_id, verdict, reason, ts))
        inc = self.db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
        self.db.execute("UPDATE incidents SET status=? WHERE id=?",
                        ("acked" if verdict == "confirm" else "closed", incident_id))
        lessons = []
        if verdict == "dismiss":
            ent = inc["entity_id"]
            cls = self.db.execute("SELECT cls FROM entities WHERE id=?", (ent,)).fetchone() if ent else None
            h = clock.hour(inc["opened_ts"], self.site.timezone)
            rule_ids = {r[0] for r in self.db.execute("SELECT DISTINCT rule_id FROM rule_hits WHERE incident_id=?",
                                                      (incident_id,))}
            for rid in rule_ids:
                key = (rid, inc["zone_id"], ent, cls[0] if cls else None, (h - 1) % 24, (h + 1) % 24)
                self.db.execute(
                    "INSERT INTO site_memory(rule_id, zone_id, entity_id, entity_cls, hour_start, hour_end, count, reason,"
                    " last_ts) VALUES (?,?,?,?,?,?,1,?,?) ON CONFLICT(rule_id, zone_id, entity_id, entity_cls,"
                    " hour_start, hour_end) DO UPDATE SET count=count+1, last_ts=excluded.last_ts", (*key, reason, ts))
                lessons.append(key)
        trace(self.db, ts, "analyst", f"feedback:{verdict}", incident_id, {"reason": reason}, {"lessons": lessons})
        return lessons

    def suppressed_by_lesson(self, rule, place, entity_id, entity_cls, ts):
        """Safety floor: only suppressible rules, only inside the learned hour window."""
        if not rule.suppressible:
            return None
        h = clock.hour(ts, self.site.timezone)
        for r in self.db.execute("SELECT * FROM site_memory WHERE rule_id=? AND zone_id IS ? AND "
                                 "(entity_id=? OR (entity_id IS NULL AND entity_cls IS ?))",
                                 (rule.id, place, entity_id, entity_cls)):
            s, e = r["hour_start"], r["hour_end"]
            inside = (s <= h <= e) if s <= e else (h >= s or h <= e)
            if inside:
                return r["reason"]
        return None
