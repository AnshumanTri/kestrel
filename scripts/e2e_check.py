"""End-to-end check of every API path against a running server (default http://localhost:8000).
Exercises the live model paths too (chat, Rule Studio draft, upload, Try-a-Frame), then resets state."""
import json, pathlib, sys, time
import httpx, websockets, asyncio

B = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
ROOT = pathlib.Path(__file__).resolve().parents[1]
c = httpx.Client(base_url=B, timeout=300)
ok = []
def check(name, cond, info=""):
    ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""))

r = c.post("/api/reset").json(); check("reset", r.get("ok"))
h = c.get("/api/health").json(); check("health", h["ok"] and h["frames"] > 500, h)
clips = c.get("/api/clips").json(); check("clips", len(clips) == 10)
for cl in clips:
    tl = c.get(f"/api/clips/{cl['id']}/timeline").json()
    v = c.head(tl["video_url"]).status_code
    check(f"timeline+video {cl['id']}", tl["frames"] and v == 200, f"{len(tl['frames'])} frames, map={'yes' if tl['map'] else 'no'}")
check("map image", c.get("/maps/dock_north.jpg").status_code == 200)
check("summary", len(c.get("/api/clips/dock_north/summary").json()["summary"]) > 20)
inc = c.get("/api/incidents?include_info=false").json(); check("incidents", len(inc) == 3)
d = c.get(f"/api/incidents/{inc[0]['id']}").json(); check("incident detail", d["evidence"] and d["rule_hits"])
check("frame image", c.get(d["evidence"][0]["image_url"]).status_code == 200)
check("frame detail", c.get(f"/api/frames/{d['evidence'][0]['id']}").json()["detections"] is not None)
s = c.get("/api/search", params={"q": "truck"}).json(); check("search object", s["frames"] and s["counts"]["by_object"] > 100)
s = c.get("/api/search", params={"q": "", "t0": "11:50", "t1": "11:51", "day": "2026-12-21"}).json(); check("search time", s["counts"]["by_time"] > 0, s["counts"])
check("entity", "entity" in c.get(f"/api/entities/{d['entity_id']}").json())
check("rules", len(c.get("/api/rules").json()) >= 16)
check("eval", set(c.get("/api/eval").json()) >= {"eval_keys", "eval_results", "eval_hituav"})
check("logs+trace", c.get("/api/logs").json() and c.get("/api/trace").json())
acts = c.get("/api/actions").json(); check("pending actions", len(acts) >= 3)
r = c.post(f"/api/actions/{acts[0]['id']}/decide", json={"approve": True, "by": "e2e"}); check("approve", r.status_code == 200 and r.json()["status"] == "approved")
check("approve twice -> 409", c.post(f"/api/actions/{acts[0]['id']}/decide", json={"approve": True}).status_code == 409)
check("reject", c.post(f"/api/actions/{acts[1]['id']}/decide", json={"approve": False}).json()["status"] == "rejected")
check("feedback dismiss", c.post(f"/api/incidents/{inc[1]['id']}/feedback", json={"verdict": "dismiss", "reason": "e2e"}).json()["ok"])
sim = c.post("/api/simulate", json={"text": "\n".join([f'00:0{m}:00 @gate_b | person#p1 "dark hoodie" in gate_b_lane' for m in range(4)])}).json()
check("text simulator", any("loitering" in a["message"] for a in sim["alerts"]))
t0 = time.time(); a = c.post("/api/chat", json={"question": "What objects were in the video?"}).json()
check("chat (agent)", a["answer"] and a["mode"] in ("agent", "fallback"), f"{a['mode']}, {len(a['frames'])} frames, {time.time()-t0:.0f}s")
a2 = c.post("/api/chat", json={"question": "Why was the private car flagged at the North dock?"}).json()
check("chat follow-up", a2["answer"], a2["answer"][:120])
t0 = time.time(); dr = c.post("/api/rules/draft", json={"request": "Alert if a forklift is in the North dock truck court for more than 5 seconds"}).json()
check("rule draft", dr["valid"], f"{time.time()-t0:.0f}s {dr['errors']}")
if dr["valid"]:
    bt = c.post("/api/rules/backtest", json={"yaml": dr["yaml"]}).json(); check("backtest", bt["frames"] > 500, f"hits {bt['hits']} pushes {bt['pushes']}")
check("bad rule -> 422", c.post("/api/rules/backtest", json={"yaml": "- {id: x, name: y, category: safety, severity: critical, suppressible: true, when: {classes: [smoke]}}"}).status_code == 422)
img = ROOT / "data/perception/frames/east_lot_night_0030.jpg"
if h.get("lite"):   # slim free-server build: both vision-model paths must refuse with the explanatory note
    r1 = c.post("/api/try-frame", files={"file": ("f.jpg", img.read_bytes(), "image/jpeg")}, data={"waypoint": "east_lot"})
    check("try-a-frame off (lite)", r1.status_code == 503 and "free demo server" in r1.text)
    vid = ROOT / "data/video/east_lot_night.mp4"
    r2 = c.post("/api/upload", files={"file": ("e.mp4", vid.read_bytes(), "video/mp4")}, data={"waypoint": "east_lot"})
    check("upload off (lite)", r2.status_code == 503 and "free demo server" in r2.text)
else:
    t0 = time.time(); tf = c.post("/api/try-frame", files={"file": ("f.jpg", img.read_bytes(), "image/jpeg")}, data={"waypoint": "east_lot", "time_hhmm": "00:10"}).json()
    check("try-a-frame", "detections" in tf, f"{len(tf['detections'])} dets, hits {[h['rule_id'] for h in tf['rule_hits']]}, {time.time()-t0:.0f}s")
    vid = ROOT / "data/video/east_lot_night.mp4"
    job = c.post("/api/upload", files={"file": ("e.mp4", vid.read_bytes(), "video/mp4")}, data={"waypoint": "east_lot", "day": "2026-12-21", "start_time": "23:50:00"}).json()
    t0 = time.time()
    while True:
        j = c.get(f"/api/upload/{job['id']}").json()
        if j["status"] in ("done", "error") or time.time() - t0 > 900: break
        time.sleep(5)
    check("upload clip", j["status"] == "done", f"{time.time()-t0:.0f}s, incidents {[i['summary'] for i in j.get('incidents', []) if i['severity'] != 'info']} {j.get('error', '')}")
async def ws():
    async with websockets.connect(B.replace("http", "ws") + "/ws/replay?clip_id=dock_north&speed=20") as w:
        msgs = [json.loads(await w.recv()) for _ in range(19)]
    return msgs
m = asyncio.run(ws()); check("websocket replay", len(m) == 19 and any(x["incidents_opened"] for x in m))
check("SPA routes", all(c.get(p).status_code == 200 for p in ("/", "/incidents", "/index", "/ask", "/rules", "/try", "/evidence")))
c.post("/api/reset")
print(f"\n{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
