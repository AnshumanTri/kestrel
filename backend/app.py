"""Kestrel API. Serves the precomputed patrol (real clips) and the live paths: chat, Rule Studio, approvals,
feedback, upload (<=30 s clip) and Try-a-Frame.
Run: uvicorn backend.app:app --port 8000   (env: PM_DATA=data, PM_OFFLINE=1 to forbid API calls)"""
import collections, json, os, pathlib, shutil, sys, threading, time, uuid, asyncio

import yaml
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import clock, search                                              # noqa: E402
from core.agent import Agent, one_line_summary                             # noqa: E402
from core.analyst import Analyst                                           # noqa: E402
from core.db import connect                                                # noqa: E402
from core.dispatcher import Dispatcher                                     # noqa: E402
from core.incidents import IncidentManager                                 # noqa: E402
from core.rule_studio import backtest, draft, validate                     # noqa: E402
from core.rules import load_rules, load_site                               # noqa: E402
from core.vlm import VLM                                                   # noqa: E402

DATA = pathlib.Path(os.environ.get("PM_DATA", ROOT / "data"))
PERC, UPLOADS = DATA / "perception", DATA / "uploads"
SITE = load_site((ROOT / "sim/site_patrol.yaml").read_text())
BASE_RULES_TEXT = (ROOT / "rules/site_rules.yaml").read_text()
CUSTOM_RULES = DATA / "custom_rules.yaml"
LIMITS = {"chat": 30, "rules": 15, "upload": 3, "frame": 10}               # requests per IP per hour
DAILY_LLM_CAP = int(os.environ.get("PM_DAILY_LLM_CAP", 400))               # protects the free API tier

app = FastAPI(title="Kestrel")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("PM_CORS", "*").split(","), allow_methods=["*"],
                   allow_headers=["*"])
UPLOADS.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=str(PERC)), name="media")
for _name in ("video", "maps"):
    (DATA / _name).mkdir(parents=True, exist_ok=True)
    app.mount(f"/{_name}", StaticFiles(directory=str(DATA / _name)), name=_name)
CLIPS_CFG = {c["id"]: c for c in yaml.safe_load((DATA / "clips.yaml").read_text())}
app.mount("/uploads", StaticFiles(directory=str(UPLOADS)), name="uploads")


# ---------------- state ----------------
class State:
    lock = threading.Lock()

    def __init__(self):
        self.reset()
        self.vlm = VLM(str(DATA / "vlm_cache.db"), offline=os.environ.get("PM_OFFLINE") == "1")
        self.hits = collections.defaultdict(collections.deque)
        self.llm_day, self.llm_used = None, 0
        self.jobs = {}
        self.models = None

    def reset(self):
        """The live DB is a copy of the precomputed patrol, so judges' clicks never damage the original."""
        live = DATA / "live.db"
        shutil.copy(DATA / "patrolmind.db", live)
        self.db = connect(str(live))
        self.rules = load_rules(BASE_RULES_TEXT)
        if CUSTOM_RULES.exists():
            self.rules += load_rules(CUSTOM_RULES.read_text()) or []

    def limit(self, request: Request, kind):
        ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0]
        q, now = self.hits[(ip, kind)], time.time()
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= LIMITS[kind]:
            raise HTTPException(429, f"rate limit: {LIMITS[kind]} {kind} requests per hour")
        q.append(now)
        day = time.strftime("%Y-%m-%d")
        if day != self.llm_day:
            self.llm_day, self.llm_used = day, 0
        if self.llm_used >= DAILY_LLM_CAP:
            raise HTTPException(429, "daily model budget used up; precomputed data is still browsable")
        self.llm_used += 1

    def get_models(self):
        if self.models is None:                      # heavy: torch + RT-DETR + CLIP, loaded on first upload only
            from perception.clipper import Clipper
            from perception.detector import Detector
            self.models = (Detector("PekingU/rtdetr_r50vd", threshold=0.3), Clipper())
        return self.models


S = State()
# Slim deploy (512 MB free host): no torch, so clip upload and Try-a-frame are switched off. KESTREL_LITE=1 turns this on.
LITE = os.environ.get("KESTREL_LITE") == "1"
LITE_MSG = ("Not available on this free demo server: it has 512 MB of memory and the vision models (RT-DETR + CLIP) "
            "need about 2 GB. Run the full build locally (see the README) to analyse your own footage.")


def require_full():
    if LITE:
        raise HTTPException(503, LITE_MSG)


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def hhmm(ts):
    return clock.hhmm(ts, SITE.timezone) if ts else None


def frame_json(fid, db=None):
    db = db or S.db
    f = db.execute("SELECT id, clip_id, ts, watch_day, waypoint_id, quality_ok, quality_score, blur, brightness, "
                   "is_keyframe, caption, image_path FROM frames WHERE id=?", (fid,)).fetchone()
    if not f:
        raise HTTPException(404, "no such frame")
    out = dict(f) | {"time": hhmm(f["ts"]), "image_url": f"/media/{f['image_path']}" if f["image_path"] else None,
                     "frame_w": CLIPS_CFG.get(f["clip_id"], {}).get("width", 1280)}
    out["detections"] = rows(db.execute("SELECT entity_id, cls, attrs, conf, x1, y1, x2, y2, zone_id FROM detections "
                                        "WHERE frame_id=?", (fid,)))
    return out


# ---------------- read endpoints ----------------
@app.get("/api/health")
def health():
    return {"ok": True, "frames": S.db.execute("SELECT COUNT(*) FROM frames").fetchone()[0],
            "llm_offline": S.vlm.offline, "llm_used_today": S.llm_used, "llm_daily_cap": DAILY_LLM_CAP,
            "lite": LITE, "lite_note": LITE_MSG if LITE else None}


@app.get("/api/site")
def site():
    return json.loads(SITE.model_dump_json())


@app.get("/api/clips")
def clips():
    out = rows(S.db.execute("SELECT c.*, MIN(f.ts) AS start_ts, MAX(f.ts) AS end_ts, COUNT(f.id) AS frames, "
                            "MIN(f.waypoint_id) AS waypoint_id, MIN(f.id) AS first_frame FROM clips c "
                            "JOIN frames f ON f.clip_id=c.id GROUP BY c.id ORDER BY start_ts"))
    wp_name = {w.id: w.name for w in SITE.waypoints}
    for c in out:
        c["start"], c["watch_day"] = hhmm(c["start_ts"]), clock.watch_day(c["start_ts"], SITE.timezone)
        c["ref_image_url"] = f"/media/{c['id']}_ref.jpg"
        c["waypoint_name"] = wp_name.get(c["waypoint_id"], c["waypoint_id"])
        c["day_name"] = clock.local(c["start_ts"], SITE.timezone).strftime("%a")
        c["has_map"] = (DATA / "maps" / f"{c['id']}.json").exists()
        c["pushed"] = S.db.execute("SELECT COUNT(DISTINCT i.id) FROM incidents i JOIN incident_evidence e ON "
                                   "e.incident_id=i.id JOIN frames f ON f.id=e.frame_id WHERE f.clip_id=? AND "
                                   "i.severity!='info'", (c["id"],)).fetchone()[0]
    return out


@app.get("/api/clips/{clip_id}/timeline")
def clip_timeline(clip_id: str):
    """Everything the Live Watch view needs for one clip, on clip-relative time t (seconds = video time)."""
    fr = rows(S.db.execute("SELECT id, ts, quality_ok, quality_score, caption, image_path FROM frames WHERE clip_id=? "
                           "ORDER BY ts", (clip_id,)))
    if not fr:
        raise HTTPException(404, "no such clip")
    t0, cfg = fr[0]["ts"], CLIPS_CFG.get(clip_id, {})
    dets = collections.defaultdict(list)
    for d in S.db.execute("SELECT d.frame_id, d.entity_id, d.cls, d.attrs, d.conf, d.x1, d.y1, d.x2, d.y2, d.zone_id "
                          "FROM detections d JOIN frames f ON f.id=d.frame_id WHERE f.clip_id=?", (clip_id,)):
        dets[d["frame_id"]].append({"entity": d["entity_id"], "cls": d["cls"], "attrs": d["attrs"],
                                    "conf": round(d["conf"] or 0, 2),
                                    "bbox": [d["x1"], d["y1"], d["x2"], d["y2"]] if d["x1"] is not None else None,
                                    "zone": d["zone_id"]})
    a, b = fr[0]["ts"], fr[-1]["ts"]
    tel = rows(S.db.execute("SELECT ts, lat, lon, rel_alt, gimbal_pitch, battery, wind, waypoint_id FROM telemetry "
                            "WHERE clip_id=? ORDER BY ts", (clip_id,)))
    logs = [{"t": r["ts"] - t0, "text": r["text"]} for r in S.db.execute(
        "SELECT ts, text FROM search_fts WHERE kind='log' AND ts BETWEEN ? AND ? ORDER BY ts", (a, b))]
    hits = [dict(r) | {"t": r["ts"] - t0} for r in S.db.execute(
        "SELECT ts, rule_id, verdict, reason, severity, incident_id, entity_id FROM rule_hits WHERE ts BETWEEN ? AND ? "
        "AND verdict!='appended' ORDER BY ts", (a, b))]
    inc_ids = sorted({h["incident_id"] for h in hits if h["incident_id"]})
    incs = []
    for iid in inc_ids:
        i = S.db.execute("SELECT id, severity, category, status, verified, summary, opened_ts, zone_id FROM incidents "
                         "WHERE id=?", (iid,)).fetchone()
        acts = rows(S.db.execute("SELECT id, kind, status FROM actions WHERE incident_id=?", (iid,)))
        incs.append(dict(i) | {"t": max(0, i["opened_ts"] - t0), "time": hhmm(i["opened_ts"]), "actions": acts})
    trace_rows = [dict(r) | {"t": r["ts"] - t0} for r in S.db.execute(
        "SELECT ts, role, step, incident_id, output_json FROM agent_trace WHERE ts BETWEEN ? AND ? AND "
        "step NOT IN ('frame') ORDER BY id LIMIT 400", (a, b))]
    mp = DATA / "maps" / f"{clip_id}.json"
    mdata = None
    if mp.exists():
        mdata = json.loads(mp.read_text())
        t2e = dict(S.db.execute("SELECT DISTINCT d.track_id, d.entity_id FROM detections d JOIN frames f ON f.id=d.frame_id "
                                "WHERE f.clip_id=?", (clip_id,)).fetchall())
        for mf in mdata["frames"]:
            for d in mf["dets"]:
                d["entity"] = t2e.get(d["track"])
    return {"clip_id": clip_id, "video_url": f"/video/{clip_id}.mp4", "start": hhmm(t0), "start_ts": t0,
            "watch_day": clock.watch_day(t0, SITE.timezone), "frame_w": cfg.get("width", 1280),
            "source": cfg.get("source"), "license": cfg.get("license"), "waypoint": cfg.get("waypoint"),
            "detector": "Gemini (open-vocabulary)" if cfg.get("detector") == "vlm" else "RT-DETR r50 (COCO)",
            "frames": [{"id": f["id"], "t": f["ts"] - t0, "quality_ok": bool(f["quality_ok"]),
                        "caption": f["caption"], "image_url": f"/media/{f['image_path']}", "dets": dets[f["id"]]}
                       for f in fr],
            "telemetry": [dict(r) | {"t": r["ts"] - t0} for r in tel], "logs": logs, "rule_hits": hits,
            "incidents": incs, "trace": trace_rows,
            "map": mdata | {"image_url": f"/maps/{clip_id}.jpg"} if mdata else None}


@app.get("/api/clips/{clip_id}/summary")
def clip_summary(clip_id: str):
    # cached VLM answer when available; otherwise a template sentence (no budget spent)
    return {"clip_id": clip_id, "summary": one_line_summary(S.db, SITE, S.vlm, clip_id)}


@app.get("/api/frames")
def frames(clip_id: str | None = None, t0: float | None = None, t1: float | None = None, limit: int = 500):
    q, args = "SELECT id, clip_id, ts, quality_ok, is_keyframe, caption, image_path FROM frames WHERE 1=1", []
    for cond, v in (("clip_id=?", clip_id), ("ts>=?", t0), ("ts<=?", t1)):
        if v is not None:
            q += f" AND {cond}"; args.append(v)
    out = rows(S.db.execute(q + " ORDER BY ts LIMIT ?", (*args, limit)))
    for f in out:
        f["time"], f["image_url"] = hhmm(f["ts"]), f"/media/{f['image_path']}"
        f["frame_w"] = CLIPS_CFG.get(f["clip_id"], {}).get("width", 1280)
    return out


@app.get("/api/frames/{fid}")
def frame(fid: int):
    return frame_json(fid)


@app.get("/api/incidents")
def incidents(status: str | None = None, include_info: bool = True):
    q = "SELECT * FROM incidents WHERE 1=1"
    args = []
    if status:
        q += " AND status=?"; args.append(status)
    if not include_info:
        q += " AND severity!='info'"
    out = rows(S.db.execute(q + " ORDER BY opened_ts", args))
    for i in out:
        i["opened"], i["xref"] = hhmm(i["opened_ts"]), json.loads(i.pop("xref_json") or "[]")
        f = S.db.execute("SELECT MIN(frame_id) FROM incident_evidence WHERE incident_id=?", (i["id"],)).fetchone()[0]
        i["first_frame"] = f
        i["evidence_count"] = S.db.execute("SELECT COUNT(*) FROM incident_evidence WHERE incident_id=?",
                                           (i["id"],)).fetchone()[0]
    return out


@app.get("/api/incidents/{iid}")
def incident(iid: int):
    i = S.db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
    if not i:
        raise HTTPException(404, "no such incident")
    out = dict(i) | {"opened": hhmm(i["opened_ts"]), "xref": json.loads(i["xref_json"] or "[]")}
    fids = [r[0] for r in S.db.execute("SELECT DISTINCT frame_id FROM incident_evidence WHERE incident_id=? "
                                       "ORDER BY frame_id", (iid,))]
    pick = fids if len(fids) <= 6 else [fids[round(k * (len(fids) - 1) / 5)] for k in range(6)]
    out["evidence"] = [frame_json(f) for f in pick]
    out["evidence_total"] = len(fids)
    out["rule_hits"] = rows(S.db.execute("SELECT rule_id, ts, verdict, reason, severity, frame_id FROM rule_hits "
                                         "WHERE incident_id=? AND verdict!='appended' ORDER BY ts", (iid,)))
    out["actions"] = rows(S.db.execute("SELECT * FROM actions WHERE incident_id=? ORDER BY id", (iid,)))
    out["trace"] = rows(S.db.execute("SELECT ts, role, step, input_json, output_json FROM agent_trace "
                                     "WHERE incident_id=? ORDER BY id", (iid,)))
    out["feedback"] = rows(S.db.execute("SELECT * FROM feedback WHERE incident_id=?", (iid,)))
    return out


@app.get("/api/actions")
def actions(status: str | None = "pending_approval"):
    q = "SELECT a.*, i.summary FROM actions a JOIN incidents i ON i.id=a.incident_id"
    return rows(S.db.execute(q + (" WHERE a.status=?" if status else "") + " ORDER BY a.id",
                             (status,) if status else ()))


@app.get("/api/logs")
def logs(limit: int = 200, clip_id: str | None = None):
    out = rows(S.db.execute("SELECT kind, ref_id, ts, text FROM search_fts WHERE kind='log' ORDER BY ts LIMIT ?",
                            (limit,)))
    for l in out:
        l["time"] = hhmm(l["ts"])
    return out


@app.get("/api/trace")
def trace(limit: int = 300, role: str | None = None):
    q = "SELECT id, ts, role, step, incident_id, input_json, output_json FROM agent_trace"
    out = rows(S.db.execute(q + (" WHERE role=?" if role else "") + " ORDER BY id DESC LIMIT ?",
                            ((role, limit) if role else (limit,))))
    for t in out:
        t["time"] = hhmm(t["ts"])
    return out


@app.get("/api/search")
def search_all(q: str = "", t0: str | None = None, t1: str | None = None, day: str | None = None):
    """Frame index: by object/keyword (q) and/or by local time range (t0/t1 as HH:MM on a watch day)."""
    out = {}
    if t0:
        day = day or S.db.execute("SELECT MAX(watch_day) FROM frames").fetchone()[0]
        a = clock.to_ts(day, t0 + ":00", SITE.timezone)
        b = clock.to_ts(day, (t1 or t0) + ":59", SITE.timezone)
        out["by_time"] = [dict(r) | {"time": hhmm(r["ts"])} for r in search.by_time(S.db, a, b)]
    if q:
        out["by_object"] = [dict(r) | {"time": hhmm(r["ts"])} for r in search.by_object(S.db, q)]
        out["keyword"] = [dict(r) | {"time": hhmm(r["ts"])} for r in search.keyword(S.db, q, 100)]
    # one card per matching frame (objects matched in it), newest first is less useful here: keep patrol order
    hits = collections.OrderedDict()
    for key in ("by_object", "by_time"):
        for r in out.get(key, []):
            hits.setdefault(r["frame_id"], set()).add(r["attrs"] or r["cls"])
    for r in out.get("keyword", []):
        if r["kind"] == "caption":
            hits.setdefault(int(r["ref_id"]), set()).add("caption match")
    fids = list(hits)
    # spread results across clips (round-robin), skipping black frames at clip ends
    by_clip = collections.OrderedDict()
    for fid, clip, br in S.db.execute(f"SELECT id, clip_id, brightness FROM frames WHERE id IN ({','.join('?' * len(fids))}) "
                                      "ORDER BY ts", fids).fetchall() if fids else []:
        if br is None or br >= 12:
            by_clip.setdefault(clip, []).append(fid)
    pick, lists = [], [v[::max(1, len(v) // 12)] for v in by_clip.values()]
    while len(pick) < 48 and any(lists):
        for v in lists:
            if v and len(pick) < 48:
                pick.append(v.pop(0))
    out["frames"] = [frame_json(f) | {"matched": sorted(hits[f])} for f in pick]
    out["frames_total"] = len(fids)
    out["counts"] = {k: len(out.get(k, [])) for k in ("by_time", "by_object", "keyword")}
    for k in ("by_time", "by_object"):
        if k in out:
            out[k] = out[k][:300]
    return out


@app.get("/api/entities/{eid}")
def entity(eid: str):
    from core.agent import entity_info
    return entity_info(S.db, eid)


@app.get("/api/rules")
def rules_list():
    return [json.loads(r.model_dump_json()) for r in S.rules]


@app.get("/api/eval")
def eval_results():
    out = {}
    for name in ("eval_keys", "eval_results", "eval_hituav"):
        p = DATA / f"{name}.json"
        if p.exists():
            out[name] = json.loads(p.read_text())
    return out


# ---------------- operator actions ----------------
class FeedbackIn(BaseModel):
    verdict: str            # confirm | dismiss
    reason: str = ""


@app.post("/api/incidents/{iid}/feedback")
def feedback(iid: int, body: FeedbackIn):
    if body.verdict not in ("confirm", "dismiss"):
        raise HTTPException(400, "verdict must be confirm or dismiss")
    with S.lock:
        ts = S.db.execute("SELECT updated_ts FROM incidents WHERE id=?", (iid,)).fetchone()
        if not ts:
            raise HTTPException(404, "no such incident")
        out = IncidentManager(S.db, SITE, []).feedback(iid, body.verdict, body.reason, ts[0])
        S.db.commit()
    return {"ok": True, "result": out}


class DecideIn(BaseModel):
    approve: bool
    by: str = "operator"


@app.post("/api/actions/{aid}/decide")
def decide(aid: int, body: DecideIn):
    with S.lock:
        try:
            Dispatcher(S.db, []).decide(aid, body.approve, body.by, time.time())
        except ValueError as e:
            raise HTTPException(409, str(e))
        S.db.commit()
    return rows(S.db.execute("SELECT * FROM actions WHERE id=?", (aid,)))[0]


@app.post("/api/reset")
def reset():
    with S.lock:
        S.reset()
    return {"ok": True}


# ---------------- chat + Rule Studio ----------------
class ChatIn(BaseModel):
    question: str
    history: list[list[str]] = []


@app.post("/api/chat")
def chat(body: ChatIn, request: Request):
    S.limit(request, "chat")
    res = Agent(S.db, SITE, None if S.vlm.offline else S.vlm).ask(body.question[:500], body.history)
    res["frames"] = [frame_json(f) for f in res["frames"][:4]]
    return res


class DraftIn(BaseModel):
    request: str


@app.post("/api/rules/draft")
def rules_draft(body: DraftIn, request: Request):
    S.limit(request, "rules")
    rule, text, assumptions, errors = draft(body.request[:600], SITE, S.vlm)
    return {"valid": rule is not None, "yaml": text, "assumptions": assumptions, "errors": errors}


class RuleYaml(BaseModel):
    yaml: str


def _parse(text):
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise HTTPException(400, f"YAML error: {e}")
    data = data[0] if isinstance(data, list) and data else data
    rule, errs = validate(data, SITE)
    if errs:
        raise HTTPException(422, "; ".join(errs))
    return rule


@app.post("/api/rules/backtest")
def rules_backtest(body: RuleYaml):
    rule = _parse(body.yaml)
    res = backtest(rule, SITE, S.db)
    for i in res["incidents"]:
        i["opened"], i["image_url"] = hhmm(i["opened_ts"]), f"/media/{i['image']}" if i["image"] else None
    return res


@app.post("/api/rules/enable")
def rules_enable(body: RuleYaml):
    rule = _parse(body.yaml)
    with S.lock:
        if any(r.id == rule.id for r in S.rules):
            raise HTTPException(409, f"a rule with id {rule.id} already exists")
        S.rules.append(rule)
        custom = yaml.safe_load(CUSTOM_RULES.read_text()) if CUSTOM_RULES.exists() else []
        CUSTOM_RULES.write_text(yaml.safe_dump((custom or []) + [json.loads(rule.model_dump_json())], sort_keys=False))
    return {"ok": True, "rules": len(S.rules), "note": "applies to new footage (uploads); history is unchanged"}


# ---------------- text simulator (assignment prototype input) ----------------
DEMO_SITE = load_site((ROOT / "sim/site_demo.yaml").read_text())


class SimIn(BaseModel):
    text: str
    day: str = "2026-12-21"


@app.post("/api/simulate")
def simulate(body: SimIn):
    """Text frames + telemetry -> the same Analyst. One line per frame, e.g.
    00:01:00 @gate_b bat=80 | person#p1 "dark hoodie" in gate_b_lane"""
    from sim.text_sim import parse
    try:
        frames = parse(body.text[:20000], body.day, DEMO_SITE.timezone, "typed")
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))
    known = {z.id for w in DEMO_SITE.waypoints for z in w.zones}
    bad = sorted({d.zone_id for f in frames for d in f.dets if d.zone_id not in known})
    if bad:
        raise HTTPException(400, f"unknown zones {bad}; known: {sorted(known)}")
    a = Analyst(connect(":memory:"), DEMO_SITE, load_rules(BASE_RULES_TEXT))     # verifier: always confirm
    events = []
    for f in frames[:2000]:
        events += a.process(f)
    alerts = [e for e in events if e["type"] in ("incident_opened", "incident_escalated")]
    return {"frames": len(frames), "logs": a.logs, "alerts": alerts, "events": events,
            "index": {"by_object_example": [dict(r) for r in search.by_object(a.db, "truck")][:20]},
            "note": "demo site (sim/site_demo.yaml); VLM verification replaced by always-confirm"}


# ---------------- upload and Try-a-Frame ----------------
def _run_upload(job, path, waypoint, zone, day, start_time):
    from perception.ingest import ingest_clip, make_verifier
    from perception.run import run_clip
    J = S.jobs[job]
    try:
        import cv2
        cap = cv2.VideoCapture(str(path))
        dur = cap.get(cv2.CAP_PROP_FRAME_COUNT) / max(cap.get(cv2.CAP_PROP_FPS), 1)
        cap.release()
        if dur <= 0:
            raise ValueError("could not read the video")
        wp = next(w for w in SITE.waypoints if w.id == waypoint)
        cfg = {"id": f"upload_{job}", "path": str(path), "source": "user upload", "license": "user",
               "waypoint": waypoint, "default_zone": zone or wp.zones[0].id, "day": day, "start_time": start_time,
               "sample_fps": 0.5, "width": 960, "duration_s": 30, "rel_alt": 60, "gimbal_pitch": -45}
        J.update(status="detecting", duration_s=round(min(dur, 30), 1))
        det, clipper = S.get_models()
        out = UPLOADS / job
        run_clip(cfg, out, det, clipper)
        J["status"] = "analysing"
        stats = {"verify": 0, "captions": 0, "captions_dropped": 0}
        an = Analyst(connect(":memory:"), SITE, list(S.rules), verifier=make_verifier(S.vlm, stats, out))
        an.memory.thr = 0.90
        events = ingest_clip(an, cfg, S.vlm, clipper, out, stats, [], out)
        db = an.db
        incs = rows(db.execute("SELECT id, severity, category, zone_id, summary, verified, opened_ts FROM incidents"))
        for i in incs:
            i["opened"] = hhmm(i["opened_ts"])
            f = db.execute("SELECT f.image_path FROM incident_evidence e JOIN frames f ON f.id=e.frame_id WHERE "
                           "e.incident_id=? ORDER BY e.frame_id LIMIT 1", (i["id"],)).fetchone()
            i["image_url"] = f"/uploads/{job}/{f[0]}" if f else None
        J.update(status="done", incidents=incs, logs=an.logs[:100], events=events[:200], stats=stats,
                 summary=one_line_summary(db, SITE, S.vlm), frames=db.execute("SELECT COUNT(*) FROM frames").fetchone()[0])
    except Exception as e:                                          # report, never crash the server
        J.update(status="error", error=f"{type(e).__name__}: {e}")


@app.post("/api/upload")
async def upload(request: Request, file: UploadFile = File(...), waypoint: str = Form("yard"),
                 zone: str | None = Form(None), day: str = Form("2026-12-21"), start_time: str = Form("23:30:00")):
    """<=30 s clip, sampled at 0.5 fps; every detection is placed in the chosen zone of that waypoint
    (zone polygons belong to the demo clips' reference frames, so they do not transfer to new footage)."""
    require_full()
    S.limit(request, "upload")
    wp = next((w for w in SITE.waypoints if w.id == waypoint), None)
    if not wp or (zone and zone not in {z.id for z in wp.zones}):
        raise HTTPException(400, "unknown waypoint or zone")
    data = await file.read()
    if len(data) > 60 * 1024 * 1024:
        raise HTTPException(413, "max 60 MB")
    job = uuid.uuid4().hex[:10]
    (UPLOADS / job).mkdir(parents=True)
    path = UPLOADS / job / ("clip" + pathlib.Path(file.filename or "x.mp4").suffix[:6])
    path.write_bytes(data)
    S.jobs[job] = {"id": job, "status": "queued", "waypoint": waypoint, "zone": zone, "day": day, "start_time": start_time}
    threading.Thread(target=_run_upload, args=(job, path, waypoint, zone, day, start_time), daemon=True).start()
    return S.jobs[job]


@app.get("/api/upload/{job}")
def upload_status(job: str):
    if job not in S.jobs:
        raise HTTPException(404, "no such job")
    return S.jobs[job]


@app.post("/api/try-frame")
async def try_frame(request: Request, file: UploadFile = File(...), waypoint: str = Form("yard"),
                    zone: str | None = Form(None), time_hhmm: str = Form("23:30"), day: str = Form("2026-12-21")):
    """One still image -> detector + VLM caption + the site's rules, as if the drone saw it at that time."""
    require_full()
    S.limit(request, "frame")
    import cv2, numpy as np
    from perception.ingest import jpg
    from core.vlm import CAPTION_PROMPT
    from core.watcher import Det, Frame
    img = cv2.imdecode(np.frombuffer(await file.read(), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(400, "not an image")
    if img.shape[1] > 1280:
        img = cv2.resize(img, (1280, int(img.shape[0] * 1280 / img.shape[1])))
    wp = next((w for w in SITE.waypoints if w.id == waypoint), None)
    if not wp:
        raise HTTPException(400, "unknown waypoint")
    zone = zone or wp.zones[0].id
    det, _ = S.get_models()
    from perception.run import THRESH
    raw = [x for x in det.detect(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)) if x[1] >= THRESH.get(x[0], 0.5)]
    cap = S.vlm.ask_json(CAPTION_PROMPT, [jpg(img)]) or {}
    job = uuid.uuid4().hex[:10]
    (UPLOADS / job).mkdir(parents=True)
    cv2.imwrite(str(UPLOADS / job / "frame.jpg"), img)
    ts = clock.to_ts(day, time_hhmm + ":00", SITE.timezone)
    f = Frame(clip_id=f"frame_{job}", ts=ts, waypoint_id=waypoint, image_path="frame.jpg", caption=cap.get("caption"))
    for k, (n, s, b) in enumerate(raw):
        f.dets.append(Det(track_id=str(k), cls=n, attrs=n, zone_id=zone, conf=float(s), bbox=tuple(b)))
    if (cap.get("smoke_or_fire") or {}).get("present"):
        f.dets.append(Det(track_id="smoke", cls="smoke", zone_id=zone, conf=0.8))
    from perception.ingest import make_verifier
    an = Analyst(connect(":memory:"), SITE, list(S.rules), verifier=make_verifier(S.vlm, {"verify": 0}, UPLOADS / job))
    events = an.process(f)
    hits = rows(an.db.execute("SELECT rule_id, verdict, reason, severity FROM rule_hits"))
    return {"image_url": f"/uploads/{job}/frame.jpg", "caption": cap,
            "detections": [{"cls": n, "conf": round(float(s), 3), "bbox": [round(float(v), 1) for v in b]}
                           for n, s, b in raw],
            "rule_hits": hits, "events": events,
            "note": "single frame: dwell, visit and baseline rules need more than one observation"}


# ---------------- live replay ----------------
@app.websocket("/ws/replay")
async def replay(ws: WebSocket):
    """Streams the stored patrol frame by frame with the decisions made at each frame, as if live.
    Query: clip_id (optional), speed (frames per second, default 2)."""
    await ws.accept()
    clip_id = ws.query_params.get("clip_id")
    speed = max(0.2, min(20.0, float(ws.query_params.get("speed", 2))))
    db = S.db
    q = "SELECT id FROM frames" + (" WHERE clip_id=?" if clip_id else "") + " ORDER BY ts, id"
    ids = [r[0] for r in db.execute(q, (clip_id,) if clip_id else ())]
    try:
        for fid in ids:
            f = frame_json(fid, db)
            hits = rows(db.execute("SELECT rule_id, verdict, reason, severity, incident_id FROM rule_hits "
                                   "WHERE frame_id=? AND verdict!='appended'", (fid,)))
            logs = [r[0] for r in db.execute("SELECT text FROM search_fts WHERE kind='log' AND ts=?", (f["ts"],))]
            opened = rows(db.execute("SELECT id, severity, summary FROM incidents WHERE opened_ts=?", (f["ts"],)))
            acts = rows(db.execute("SELECT id, incident_id, kind, status FROM actions WHERE created_ts=?", (f["ts"],)))
            await ws.send_json({"type": "frame", "frame": f, "rule_hits": hits, "logs": logs,
                                "incidents_opened": opened, "actions": acts})
            await asyncio.sleep(1 / speed)
        await ws.send_json({"type": "end", "frames": len(ids)})
    except WebSocketDisconnect:
        pass


# ---------------- built frontend (single deploy) ----------------
WEB = ROOT / "web/dist"
if WEB.exists():
    from fastapi.responses import FileResponse
    app.mount("/assets", StaticFiles(directory=str(WEB / "assets")), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = WEB / path
        return FileResponse(f if path and f.is_file() else WEB / "index.html")
