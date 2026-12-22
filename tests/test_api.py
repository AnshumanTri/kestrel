"""API smoke tests against the precomputed patrol (offline: no model API calls)."""
import os, pathlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not (ROOT / "data/patrolmind.db").exists(), reason="run scripts/precompute.py first")
os.environ["PM_OFFLINE"] = "1"


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from backend.app import app
    c = TestClient(app)
    c.post("/api/reset")
    yield c
    c.post("/api/reset")


def test_read_endpoints(client):
    assert client.get("/api/health").json()["frames"] > 400
    clips = client.get("/api/clips").json()
    assert len(clips) == 10 and clips[0]["start_ts"] <= clips[-1]["start_ts"]
    inc = client.get("/api/incidents?include_info=false").json()
    assert len(inc) == 3 and all(i["verified"] for i in inc)
    d = client.get(f"/api/incidents/{inc[0]['id']}").json()
    assert d["evidence"] and d["evidence"][0]["image_url"].startswith("/media/frames/")
    assert client.get(d["evidence"][0]["image_url"]).status_code == 200
    s = client.get("/api/search", params={"q": "truck", "t0": "12:00", "t1": "12:01"}).json()
    assert s["by_object"] and s["by_time"]


def test_approval_and_feedback(client):
    pend = client.get("/api/actions").json()
    assert pend and pend[0]["kind"] == "notify_guard"
    r = client.post(f"/api/actions/{pend[0]['id']}/decide", json={"approve": True, "by": "tester"}).json()
    assert r["status"] == "approved"
    assert client.post(f"/api/actions/{pend[0]['id']}/decide", json={"approve": True}).status_code == 409
    iid = pend[0]["incident_id"]
    assert client.post(f"/api/incidents/{iid}/feedback", json={"verdict": "dismiss", "reason": "staff car"}).json()["ok"]


def test_chat_fallback_and_rule_studio(client):
    r = client.post("/api/chat", json={"question": "show incidents"}).json()
    assert r["mode"] == "fallback" and "Unknown vehicle" in r["answer"]
    y = """- id: bus_loop_stop
  name: stopped in the bus loop
  category: vehicle
  severity: warning
  suppressible: true
  when: {classes: [car], zones: {ids: [bus_loop]}, dwell_s_gte: 60}
  group: {by: [category, zone], window_min: 60}
"""
    bt = client.post("/api/rules/backtest", json={"yaml": y}).json()
    assert bt["frames"] > 400 and bt["pushes"] >= 1
    bad = client.post("/api/rules/backtest", json={"yaml": y.replace("bus_loop]", "nowhere]")})
    assert bad.status_code == 422


def test_replay_streams_frames(client):
    with client.websocket_connect("/ws/replay?clip_id=east_lot_night&speed=20") as ws:
        msgs = [ws.receive_json() for _ in range(54)]
    assert all(m["type"] == "frame" for m in msgs)
    assert any(m["incidents_opened"] for m in msgs)


def test_text_simulator_endpoint(client):
    text = "\n".join(['12:00:00 @yard | truck#t1 "blue Ford F150" in driveway'] +
                     [f'00:0{m}:00 @gate_b | person#p1 "dark hoodie" in gate_b_lane' for m in range(0, 4)])
    r = client.post("/api/simulate", json={"text": text}).json()
    assert "Blue Ford F150 spotted at Driveway, 12:00." in r["logs"]
    assert any("loitering at Gate B lane" in a["message"] for a in r["alerts"])
    assert client.post("/api/simulate", json={"text": "00:01:00 @gate_b | person#p1 \"x\" in moon"}).status_code == 400
    assert "truck" in client.post("/api/chat", json={"question": "What objects were in the video?"}).json()["answer"]
