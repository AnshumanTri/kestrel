"""Behaviour tests for the core pipeline (Step 1). Run: pytest -q"""
import pathlib
import pytest
from pydantic import ValidationError

from core.analyst import Analyst
from core.clock import to_ts
from core.db import connect
from core.rules import load_rules, load_site, Rule
from core.search import by_object, by_time, keyword
from core.telemetry import read_srt, write_srt
from sim.text_sim import every, parse, parse_line, telemetry_of

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITE = load_site((ROOT / "sim/site_demo.yaml").read_text())
RULES = load_rules((ROOT / "rules/site_rules.yaml").read_text())
SITE_FULL = SITE
SITE = SITE.model_copy(update={"patrol_waypoints": []})   # most tests feed sparse frames; coverage rule tested separately
TZ = SITE.timezone
DAY = "2026-12-22"


def make(site=None, **kw):
    return Analyst(connect(), site or SITE, RULES, **kw)


def feed(a, lines, day=DAY):
    ev = []
    for l in lines:
        ev += a.process(parse_line(l, day, TZ))
    return ev


def pushed(ev):
    return [e for e in ev if e["type"] in ("incident_opened", "incident_escalated")
            and e.get("severity") in ("warning", "critical")]


def incidents(a):
    return a.db.execute("SELECT * FROM incidents ORDER BY id").fetchall()


# 1. vehicle logged in the required format, repeat visit counted, no alert in business hours
def test_vehicle_logged_and_repeat_visit_counted():
    a = make()
    ev = feed(a, ['12:00:00 @yard | car#c1 "blue Ford F150" in driveway',
                  '12:10:00 @yard',                                   # clean frame, car gone -> visit closes
                  '15:00:00 @yard | car#c2 "blue Ford F150" in driveway'])
    assert "Blue Ford F150 spotted at Driveway, 12:00." in a.logs
    eid = a.db.execute("SELECT entity_id FROM detections LIMIT 1").fetchone()[0]
    assert a.memory.visit_count(eid, to_ts(DAY, "15:00:00", TZ)) == 2
    assert pushed(ev) == []                                           # repeat visit is a notice, not a push
    assert [i["severity"] for i in incidents(a)] == ["info"]


# 2. activity that needs no attention produces logs only
def test_truck_at_noon_logged_without_alert():
    a = make()
    ev = feed(a, [f'{t} @yard | truck#t1 "red dump truck" in yard_zone' for t in every("12:00:00", "12:05:00", 30)])
    assert any("spotted at Truck yard, 12:00" in l for l in a.logs)
    assert pushed(ev) == [] and incidents(a) == []


# 3. midnight loitering -> exactly one alert, then one escalation, with approval-gated actions
def test_midnight_loitering_one_incident_and_escalation():
    a = make()
    ev = feed(a, [f'{t} @gate_b | person#p1 "dark hoodie" in gate_b_lane' for t in every("00:01:00", "00:07:00", 10)])
    p = pushed(ev)
    assert [e["type"] for e in p] == ["incident_opened", "incident_escalated"]
    assert p[0]["message"] == "Person (dark hoodie) loitering at Gate B lane, 00:02"
    assert len(incidents(a)) == 1 and incidents(a)[0]["severity"] == "critical"
    n_evidence = a.db.execute("SELECT COUNT(*) FROM incident_evidence").fetchone()[0]
    assert n_evidence > 10                                            # folded: evidence added, no new alerts
    acts = {r["kind"]: r["status"] for r in a.db.execute("SELECT kind, status FROM actions")}
    assert acts["hold"] == "done" and acts["speaker_warning"] == "pending_approval"


# 4. approval gate
def test_approval_gate_decisions_are_logged():
    a = make()
    feed(a, [f'{t} @gate_b | person#p1 "dark hoodie" in gate_b_lane' for t in every("00:01:00", "00:02:30", 10)])
    aid = a.db.execute("SELECT id FROM actions WHERE kind='notify_guard'").fetchone()[0]
    assert a.dispatcher.decide(aid, True, "operator", 0) == "approved"
    with pytest.raises(ValueError):
        a.dispatcher.decide(aid, False, "operator", 0)
    assert a.db.execute("SELECT COUNT(*) FROM agent_trace WHERE step='decision:notify_guard'").fetchone()[0] == 1


# 5. safety floor: dismissing a smoke alert never silences the next one
def test_dismissal_never_silences_non_suppressible_rule():
    a = make()
    feed(a, ['13:00:00 @plant | smoke#s1 "grey smoke" in plant_yard'])
    a.feedback(incidents(a)[0]["id"], "dismiss", "it was dust", 0)
    ev = feed(a, ['13:10:00 @plant | smoke#s2 "grey smoke" in plant_yard'], day="2026-12-23")
    assert any(e["type"] == "incident_opened" and e["severity"] == "critical" for e in ev)


def test_known_source_smoke_is_ignored():
    a = make()
    ev = feed(a, ['13:00:00 @plant | smoke#s1 "chimney exhaust" in chimney_zone'])
    assert pushed(ev) == [] and incidents(a) == []


# 6. learned lesson suppresses only the same entity, only inside the learned hours
def test_lesson_window_and_entity_specific():
    a = make()
    feed(a, ['22:00:00 @yard | van#v1 "grey delivery van" in yard_zone'])
    a.feedback(incidents(a)[0]["id"], "dismiss", "night delivery", 0)
    same_in_window = feed(a, ['22:30:00 @yard | van#v2 "grey delivery van" in yard_zone'], day="2026-12-23")
    assert pushed(same_in_window) == []
    assert a.db.execute("SELECT COUNT(*) FROM rule_hits WHERE verdict='suppressed'").fetchone()[0] >= 1
    same_outside = feed(a, ['03:00:00 @yard | van#v3 "grey delivery van" in yard_zone'], day="2026-12-23")
    assert any("Unknown vehicle" in e["message"] for e in pushed(same_outside))  # outside its learned window
    other = feed(a, ['22:40:00 @yard | car#k1 "black sedan" in yard_zone'], day="2026-12-24")
    assert any("Unknown vehicle" in e["message"] for e in pushed(other))        # a different vehicle still alerts


def test_allowlisted_vehicle_never_alerts():
    a = make()
    ev = feed(a, ['23:00:00 @yard | van#v1 "white staff van" in yard_zone'])
    assert pushed(ev) == []


# 7. coverage-aware visits
def test_visit_survives_skipped_patrol_and_bad_frames():
    a = make()
    feed(a, ['21:00:00 @yard | car#c1 "black sedan" in yard_zone',
             '21:05:00 @yard q=blur',                                  # failed quality: must not close
             '21:10:00 @gate_b',                                       # drone elsewhere: must not close
             '21:15:00 @yard q=dark'])
    v = a.db.execute("SELECT * FROM visits").fetchall()
    assert len(v) == 1 and v[0]["end_ts"] is None
    feed(a, ['21:20:00 @yard'])                                        # clean view, car gone -> closes
    v = a.db.execute("SELECT * FROM visits").fetchone()
    assert v["end_ts"] == to_ts(DAY, "21:20:00", TZ)


def test_waypoint_changes_appeared_and_gone():
    a = make()
    feed(a, ['21:00:00 @gate_b', '21:01:00 @gate_b | bag#b1 "black duffel bag" in gate_b_lane', '21:02:00 @gate_b'])
    kinds = [r["kind"] for r in a.db.execute("SELECT kind FROM changes ORDER BY id")]
    assert kinds == ["appeared", "gone"]


# 8. index queries
def test_queries_by_time_object_and_keyword():
    a = make()
    feed(a, ['12:00:00 @yard | car#c1 "blue Ford F150" in driveway',
             '12:30:00 @yard | truck#t1 "red dump truck" in yard_zone'])
    assert len(by_time(a.db, to_ts(DAY, "11:59:00", TZ), to_ts(DAY, "12:01:00", TZ))) == 1
    assert [r["cls"] for r in by_object(a.db, "truck")] == ["truck"]
    assert any("Ford" in r["text"] for r in keyword(a.db, "Ford"))
    assert any(r["kind"] == "log" for r in keyword(a.db, "spotted"))


# 9. telemetry
def test_srt_round_trip():
    frames = parse('00:01:00 @gate_b bat=80 wind=3.5\n00:01:01 @gate_b bat=79.5 wind=3.6', DAY, TZ)
    frames[0].lat, frames[0].lon, frames[0].rel_alt, frames[0].gimbal_pitch = 11.175, -74.2017, 50.0, -60.0
    recs = telemetry_of(frames)
    back = read_srt(write_srt(recs, TZ), TZ)
    assert len(back) == 2
    for r, b in zip(recs, back):
        assert abs(r.ts - b.ts) < 0.002 and (r.battery, r.wind, r.waypoint) == (b.battery, b.wind, b.waypoint)
    assert (back[0].lat, back[0].lon, back[0].rel_alt, back[0].gimbal_pitch) == (11.175, -74.2017, 50.0, -60.0)


def test_real_dji_srt_line_without_extension_fields():
    srt = ('1\n00:00:00,000 --> 00:00:00,033\n<font size="28">FrameCnt: 1, DiffTime: 33ms\n'
           '2023-04-01 12:00:00.123\n[iso: 100] [shutter: 1/1000.0] [latitude: 11.175012] [longitude: -74.201734] '
           '[rel_alt: 50.300 abs_alt: 80.123] </font>\n')
    r = read_srt(srt, TZ)[0]
    assert (r.lat, r.rel_alt, r.battery) == (11.175012, 50.3, None)


# 10. rule schema validation (Rule Studio uses the same validator)
def test_rule_schema_validation():
    base = {"id": "x", "name": "x", "category": "behaviour", "severity": "warning", "when": {"classes": ["person"]}}
    with pytest.raises(ValidationError):
        Rule.model_validate(base)                                      # suppressible missing
    with pytest.raises(ValidationError):
        Rule.model_validate({**base, "category": "safety", "suppressible": True})
    with pytest.raises(ValidationError):
        Rule.model_validate({**base, "suppressible": True, "colour": "red"})
    with pytest.raises(ValidationError):
        Rule.model_validate({**base, "suppressible": True, "when": {"classes": ["person"], "battery_lt": 20}})
    assert Rule.model_validate({**base, "suppressible": True}).id == "x"


# 11. cross-incident entity linking
def test_cross_reference_same_entity():
    a = make()
    feed(a, ['23:00:00 @loading_dock | pickup#e1 "blue pickup" in dock_zone',
             '23:05:00 @loading_dock',
             '23:40:00 @yard | pickup#e2 "blue pickup" in gate_b_lane'])
    inc = [i for i in incidents(a) if i["severity"] != "info"]
    assert len(inc) == 2 and f"same entity as Incident #{inc[0]['id']}" in inc[1]["summary"]


# 12. system alerts
def test_low_battery_and_unseen_waypoint():
    a = make(site=SITE_FULL)
    ev = feed(a, ['21:00:00 @gate_b', '21:00:10 @loading_dock'] +
              [f'{t} @yard bat=50' for t in every("21:00:20", "21:31:00", 60)] + ['21:31:30 @yard bat=15'])
    msgs = [e["message"] for e in pushed(ev)]
    assert any("Gate B not observed" in m for m in msgs) and any("battery low" in m for m in msgs)


# 13. second look and VLM verification are traced
def test_second_look_then_verify():
    calls = []
    def verifier(rule, frame, det, zoom):
        calls.append(zoom)
        return True, "person standing by the lane"
    a = make(verifier=verifier)
    feed(a, [f'{t} @gate_b | person#p1 "dark hoodie" in gate_b_lane 0.40' for t in every("00:01:00", "00:02:30", 10)])
    assert calls[0] is True                                            # verified on the second look
    steps = [r[0] for r in a.db.execute("SELECT step FROM agent_trace WHERE role IN ('analyst','dispatcher')")]
    assert "hypothesis" in steps and "vlm_verify" in steps and "action:second_look" in steps


def test_vlm_rejection_withdraws_critical():
    a = make(verifier=lambda r, f, d, z: (False, "steam from a vent"))
    ev = feed(a, ['13:00:00 @plant | smoke#s1 "white plume" in plant_yard'])
    assert [e["type"] for e in ev] == ["incident_verifying", "incident_withdrawn"] and incidents(a) == []


# 14. unattended object, learned baseline, ablation behaviour
def test_unattended_object_only_without_person():
    a = make()
    ev = feed(a, [f'{t} @gate_b | bag#b1 "black duffel bag" in gate_b_lane' for t in every("21:00:00", "21:03:00", 30)])
    assert any("Unattended" in e["message"] for e in pushed(ev))
    b = make()
    ev = feed(b, [f'{t} @gate_b | bag#b1 "black duffel bag" in gate_b_lane | person#p1 "guard" in gate_b_lane'
                  for t in every("21:00:00", "21:03:00", 30)])
    assert not any("Unattended" in e.get("message", "") for e in ev)


def test_learned_baseline_flags_new_hour():
    a = make()
    feed(a, ['14:00:00 @loading_dock | truck#t1 "white box truck" in dock_zone'], day="2026-12-20")
    feed(a, ['14:00:00 @loading_dock | truck#t2 "white box truck" in dock_zone'], day="2026-12-21")
    hits = a.db.execute("SELECT COUNT(*) FROM rule_hits WHERE rule_id='unusual_activity'").fetchone()[0]
    assert hits == 0                                                    # same hour as before -> normal
    feed(a, ['16:30:00 @loading_dock | truck#t3 "silver tanker" in dock_zone'], day="2026-12-22")
    assert a.db.execute("SELECT COUNT(*) FROM rule_hits WHERE rule_id='unusual_activity'").fetchone()[0] == 1


def test_ablation_without_memory_cannot_measure_loitering():
    a = make(use_memory=False)
    ev = feed(a, [f'{t} @gate_b | person#p1 "dark hoodie" in gate_b_lane' for t in every("00:01:00", "00:07:00", 10)])
    assert not any("loitering" in e.get("message", "") for e in ev)


def test_closed_day_counts_as_after_hours():
    site = SITE.model_copy(update={"closed_days": ["Sun"]})
    a = make(site=site)
    ev = feed(a, ['14:10:00 @yard | person#p1 "visitor" in yard_zone'], day="2026-12-20")   # Sunday afternoon
    assert len(pushed(ev)) == 1
    b = make(site=site)
    ev = feed(b, ['14:10:00 @yard | person#p1 "visitor" in yard_zone'], day="2026-12-21")   # Monday afternoon
    assert pushed(ev) == []


def test_visit_survives_short_detection_dropout():
    a = make()
    feed(a, ['12:00:00 @yard | car#c1 "blue Ford F150" in driveway',
             '12:00:05 @yard',                                          # one missed detection, 5 s later
             '12:00:10 @yard | car#c1 "blue Ford F150" in driveway'])
    eid = a.db.execute("SELECT entity_id FROM detections LIMIT 1").fetchone()[0]
    assert a.memory.visit_count(eid, to_ts(DAY, "12:00:10", TZ)) == 1


def test_baseline_needs_history_of_that_zone():
    a = make()
    feed(a, ['14:00:00 @loading_dock | truck#t1 "white box truck" in dock_zone'], day="2026-12-20")
    feed(a, ['16:30:00 @yard | car#c9 "red hatchback" in yard_zone'], day="2026-12-21")   # yard never seen before
    assert a.db.execute("SELECT COUNT(*) FROM rule_hits WHERE rule_id='unusual_activity'").fetchone()[0] == 0


def test_rule_studio_validates_and_backtests():
    from core.rule_studio import validate, backtest
    rule, errs = validate({"id": "bad", "name": "x", "category": "safety", "severity": "critical", "suppressible": True,
                           "when": {"classes": ["smoke"]}}, SITE)
    assert rule is None and errs                                        # safety floor enforced on drafted rules
    rule, errs = validate({"id": "z", "name": "x", "category": "vehicle", "severity": "warning", "suppressible": True,
                           "when": {"classes": ["car"], "zones": {"ids": ["moon_base"]}}}, SITE)
    assert rule is None and "moon_base" in errs[0]
    hist = make()
    feed(hist, [f'{t} @yard | car#c1 "red hatchback" in fire_lane' for t in every("12:00:00", "12:04:00", 30)])
    rule, errs = validate({"id": "fire_lane_parking", "name": "parked in fire lane", "category": "vehicle",
                           "severity": "warning", "suppressible": True,
                           "when": {"classes": ["car"], "zones": {"ids": ["fire_lane"]}, "dwell_s_gte": 120},
                           "group": {"by": ["category", "zone"], "window_min": 30}}, SITE)
    assert not errs
    bt = backtest(rule, SITE, hist.db)
    assert bt["frames"] == 9 and bt["pushes"] == 1 and len(bt["incidents"]) == 1


def test_agent_sql_is_read_only_and_loop_cites_frames():
    from core.agent import Agent, run_sql
    a = make()
    feed(a, ['12:00:00 @yard | car#c1 "blue Ford F150" in driveway'])
    assert "error" in run_sql(a.db, "DELETE FROM frames")
    assert "error" in run_sql(a.db, "SELECT 1; DROP TABLE frames") or a.db.execute("SELECT COUNT(*) FROM frames").fetchone()[0] == 1
    assert run_sql(a.db, "SELECT COUNT(*) FROM frames")["rows"] == [[1]]

    class FakeLLM:                                   # plans one SQL call, then answers citing a real and a fake frame
        def __init__(self): self.n = 0
        def ask_json(self, prompt, images=(), model=None):
            self.n += 1
            if self.n == 1:
                return {"tool": "sql", "args": {"query": "SELECT frame_id FROM detections WHERE cls='car'"}}
            assert '"rows": [[1]]' in prompt                                   # tool result fed back
            return {"answer": "A blue Ford F150 at 12:00.", "frames": [1, 999]}
    r = Agent(a.db, SITE, FakeLLM()).ask("which cars came?")
    assert r["frames"] == [1] and r["mode"] == "agent" and len(r["steps"]) == 1
    fb = Agent(a.db, SITE).ask("what happened at 12:00?")
    assert "Ford" in fb["answer"] and fb["frames"] == [1]
