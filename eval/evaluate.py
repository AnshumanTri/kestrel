"""Kestrel evaluation. Writes data/eval_results.json and eval/RESULTS.md.
  A. simulated 3-night patrols (5 seeds), ground truth by construction:
     ablations full / no VLM / no memory / no feedback / naive per-detection alerting
  B. loitering dwell threshold sweep (simulation) + bus-loop dwell sweep on real footage
  C. VLM error-rate sensitivity (simulation)
  D. real clips vs answer keys (data/eval_keys.json from eval/check_keys.py)
  E. latency (detector, analyst, VLM) and model-call cost per patrol hour
Usage: python eval/evaluate.py [--seeds 5] [--skip-latency]"""
import argparse, json, pathlib, statistics as st, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.analyst import Analyst                                  # noqa: E402
from core.db import connect                                       # noqa: E402
from core.rules import load_rules, load_site                      # noqa: E402
from eval.sim_scenarios import make_nights, sim_verifier          # noqa: E402

SITE = load_site((ROOT / "sim/site_demo.yaml").read_text())
RULES = load_rules((ROOT / "rules/site_rules.yaml").read_text())
CONTENT = [r for r in RULES if r.category != "system"]            # drone-health rules are scored separately


def evidence_tracks(db, iid):
    return {r[0] for r in db.execute("SELECT DISTINCT d.track_id FROM incident_evidence e JOIN detections d ON "
                                     "d.frame_id=e.frame_id JOIN rule_hits h ON h.id=e.rule_hit_id "
                                     "WHERE e.incident_id=? AND d.entity_id=h.entity_id", (iid,))}


def run_sim(seed, use_vlm=True, use_memory=True, use_feedback=True, err=0.1, rules=None):
    frames, events = make_nights(seed)
    ver = sim_verifier(err, seed)
    a = Analyst(connect(":memory:"), SITE, rules or CONTENT, verifier=ver, use_vlm=use_vlm, use_memory=use_memory,
                use_feedback=use_feedback)
    pushes, first_push, night_of = [], {}, {}
    cur_day, t_proc = None, 0.0
    for f in frames:
        if f.clip_id != cur_day and cur_day is not None:
            operator_review(a, f.ts)                               # morning review of the previous night
        cur_day = f.clip_id
        t0 = time.perf_counter()
        ev = a.process(f)
        t_proc += time.perf_counter() - t0
        for e in ev:
            if e["type"] in ("incident_opened", "incident_escalated") and e.get("severity") != "info":
                pushes.append(e)
    db = a.db
    threats = [e for e in events if e["label"] == "threat"]
    pushed_inc = {r[0] for r in db.execute("SELECT id FROM incidents WHERE severity!='info'")}
    tp_inc, fp_inc, caught = 0, 0, {}
    for iid in pushed_inc:
        tr = evidence_tracks(db, iid)
        if any(t.startswith("t") for t in tr):
            tp_inc += 1
            opened = db.execute("SELECT opened_ts FROM incidents WHERE id=?", (iid,)).fetchone()[0]
            for t in tr:
                if t.startswith("t"):
                    caught[t] = min(caught.get(t, 1e18), opened)
        else:
            fp_inc += 1
    delays = [caught[e["track"]] - e["start"] for e in threats if e["track"] in caught]
    cleaner = sum("bclean" in evidence_tracks(db, iid) for iid in pushed_inc)     # same benign pattern, 3 nights
    return {"threats": len(threats), "caught": sum(e["track"] in caught for e in threats),
            "missed": sorted(e["track"] for e in threats if e["track"] not in caught),
            "incidents_pushed": len(pushed_inc), "true_incidents": tp_inc, "false_incidents": fp_inc,
            "notifications": len(pushes), "notifications_per_night": round(len(pushes) / 3, 1),
            "vlm_calls": ver.calls["n"] if use_vlm else 0, "repeat_benign_pushes": cleaner, "frames": len(frames),
            "median_time_to_alert_s": st.median(delays) if delays else None,
            "analyst_ms_per_frame": round(1000 * t_proc / len(frames), 3)}


def operator_review(a, ts):
    """Simulated operator: confirms incidents with a real threat in the evidence, dismisses the rest."""
    for (iid,) in a.db.execute("SELECT id FROM incidents WHERE status='open' AND severity!='info'").fetchall():
        tr = evidence_tracks(a.db, iid)
        a.feedback(iid, "confirm" if any(t.startswith("t") for t in tr) else "dismiss",
                   "real threat" if any(t.startswith("t") for t in tr) else "not a security issue", ts)


def naive(seed):
    """Baseline without the agent: push on every after-hours frame with a person/vehicle/smoke/bag detection
    outside public zones (no verification, memory, schedule nuance or folding)."""
    frames, events = make_nights(seed)
    public = {z.id for w in SITE.waypoints for z in w.zones if z.sensitivity == "public"}
    pushes = tp = 0
    caught = set()
    for f in frames:
        for d in f.dets:
            if d.zone_id not in public:
                pushes += 1
                tp += d.track_id.startswith("t")
                if d.track_id.startswith("t"):
                    caught.add(d.track_id)
    threats = [e for e in events if e["label"] == "threat"]
    return {"threats": len(threats), "caught": len(caught), "notifications": pushes,
            "notifications_per_night": round(pushes / 3, 1), "precision_of_pushes": round(tp / max(1, pushes), 3)}


def agg(runs, keys):
    out = {}
    for k in keys:
        vals = [r[k] for r in runs if r.get(k) is not None]
        out[k] = {"mean": round(st.mean(vals), 2), "sd": round(st.pstdev(vals), 2)} if vals else None
    return out


def summarize(runs):
    a = agg(runs, ["caught", "threats", "incidents_pushed", "true_incidents", "false_incidents", "notifications",
                   "notifications_per_night", "vlm_calls", "median_time_to_alert_s", "analyst_ms_per_frame",
                   "repeat_benign_pushes"])
    tot_c, tot_t = sum(r["caught"] for r in runs), sum(r["threats"] for r in runs)
    tot_tp, tot_inc = sum(r["true_incidents"] for r in runs), sum(r["incidents_pushed"] for r in runs)
    a["recall"] = round(tot_c / max(1, tot_t), 3)
    a["incident_precision"] = round(tot_tp / max(1, tot_inc), 3)
    a["missed_examples"] = sorted({m for r in runs for m in r["missed"]})[:10]
    return a


def with_loiter_dwell(x):
    out = []
    for r in CONTENT:
        if r.id == "loitering":
            r = r.model_copy(update={"when": r.when.model_copy(update={"dwell_s_gte": x})})
        out.append(r)
    return out


def loiter_sweep(seeds):
    res = {}
    for x in (15, 30, 60, 90, 120, 180):
        rules = [r for r in with_loiter_dwell(x) if r.id == "loitering"]
        tp = fp = fn = 0
        for s in seeds:
            frames, events = make_nights(s)
            a = Analyst(connect(":memory:"), SITE, rules, verifier=sim_verifier(0.0, s))
            for f in frames:
                a.process(f)
            flagged = set()
            for (iid,) in a.db.execute("SELECT id FROM incidents").fetchall():
                flagged |= evidence_tracks(a.db, iid)
            loiterers = {e["track"] for e in events if e["track"].endswith("loit")}
            walkers = {e["track"] for e in events if "pass" in e["track"]}
            tp += len(flagged & loiterers); fn += len(loiterers - flagged); fp += len(flagged & walkers)
        res[x] = {"loiterers_caught": tp, "loiterers_missed": fn, "passers_by_flagged": fp,
                  "precision": round(tp / max(1, tp + fp), 3), "recall": round(tp / max(1, tp + fn), 3)}
    return res


def real_dwell_sweep():
    """Bus loop, Sunday (real MEVA footage): how many tracked vehicles would count as 'stopped' at each threshold.
    Ground truth from watching the clip: 2-3 vehicles stop >= 80 s; others pass through."""
    import sqlite3
    db = sqlite3.connect(ROOT / "data/patrolmind.db")
    rows = db.execute("SELECT d.entity_id, MIN(d.ts), MAX(d.ts), COUNT(*) FROM detections d JOIN frames f ON "
                      "f.id=d.frame_id WHERE f.clip_id='bus_loop_sunday' AND d.zone_id='bus_loop' AND d.cls IN "
                      "('car','truck','bus') GROUP BY d.entity_id").fetchall()
    return {x: sum(1 for _, a, b, n in rows if b - a >= x) for x in (15, 30, 60, 90)}


def latency():
    import cv2
    from perception.detector import Detector
    from core.vlm import VLM, CAPTION_PROMPT
    from perception.ingest import jpg
    det = Detector("PekingU/rtdetr_r50vd", threshold=0.3)
    imgs = sorted((ROOT / "data/perception/frames").glob("yard_day_*.jpg"))[:6]
    det.detect(cv2.cvtColor(cv2.imread(str(imgs[0])), cv2.COLOR_BGR2RGB))       # warm-up
    t = []
    for p in imgs:
        rgb = cv2.cvtColor(cv2.imread(str(p)), cv2.COLOR_BGR2RGB)
        t0 = time.perf_counter(); det.detect(rgb); t.append(time.perf_counter() - t0)
    vlm = VLM(str(ROOT / "data/vlm_cache.db"))
    vt = []
    for p in sorted((ROOT / "data/perception/frames").glob("depot_day_*.jpg"))[5:8]:   # non-keyframes: not cached
        t0 = time.perf_counter()
        vlm.ask_json(CAPTION_PROMPT + "\n(latency probe)", [jpg(cv2.imread(str(p)))])
        vt.append(time.perf_counter() - t0)
    return {"detector_ms_per_frame_1280px_cpu2": round(1000 * st.median(t)), "vlm_caption_s": round(st.median(vt), 2),
            "vlm_tokens_in_per_call": round(vlm.tokens_in / max(1, vlm.calls)),
            "vlm_tokens_out_per_call": round(vlm.tokens_out / max(1, vlm.calls)), "vlm_probe_calls": vlm.calls}


def cost(lat, keyframe_s=10, verifies_per_hour=6, price_in=None, price_out=None):
    """Model calls per patrol hour under three policies, and $/month for one drone flying 10 h a night.
    Prices are per 1M tokens and must be filled from the provider's current price page (see report)."""
    tin, tout = lat.get("vlm_tokens_in_per_call", 1300), lat.get("vlm_tokens_out_per_call", 80)
    pol = {"Kestrel (keyframe every 10 s + gated verify)": 3600 / keyframe_s + verifies_per_hour,
           "verify every detection frame at 1 fps (calculated, not run)": 3600,
           "caption every frame at 2 fps (calculated, not run)": 7200}
    out = {}
    for k, calls in pol.items():
        row = {"calls_per_hour": round(calls)}
        if price_in is not None:
            usd = calls * (tin * price_in + tout * price_out) / 1e6
            row |= {"usd_per_hour": round(usd, 4), "usd_per_month_10h_nights": round(usd * 300, 2)}
        out[k] = row
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=5); ap.add_argument("--skip-latency", action="store_true")
    ap.add_argument("--price-in", type=float); ap.add_argument("--price-out", type=float)
    a = ap.parse_args()
    seeds = list(range(a.seeds))
    R = {"note": "Sections A-C are SIMULATED (synthetic frames, ground truth by construction, sim VLM with "
                 "a set error rate). Section D is real footage. See eval/sim_scenarios.py."}
    print("A. ablations ...")
    R["ablations"] = {
        "full": summarize([run_sim(s) for s in seeds]),
        "no_vlm": summarize([run_sim(s, use_vlm=False) for s in seeds]),
        "no_memory": summarize([run_sim(s, use_memory=False) for s in seeds]),
        "no_feedback": summarize([run_sim(s, use_feedback=False) for s in seeds]),
        "naive_per_detection": agg([naive(s) for s in seeds], ["caught", "threats", "notifications",
                                                               "notifications_per_night", "precision_of_pushes"]),
    }
    print("B. dwell sweeps ...")
    R["loiter_dwell_sweep_sim"] = loiter_sweep(seeds)
    R["bus_loop_dwell_sweep_real"] = real_dwell_sweep()
    print("C. VLM error sensitivity ...")
    R["vlm_error_sensitivity"] = {e: summarize([run_sim(s, err=e) for s in seeds]) for e in (0.0, 0.1, 0.2, 0.3)}
    keys = ROOT / "data/eval_keys.json"
    R["real_clips"] = json.loads(keys.read_text()) if keys.exists() else "run eval/check_keys.py"
    if not a.skip_latency:
        print("E. latency ...")
        R["latency"] = latency()
        R["cost"] = cost(R["latency"], price_in=a.price_in, price_out=a.price_out)
    (ROOT / "data/eval_results.json").write_text(json.dumps(R, indent=1, default=str))
    write_md(R)
    print(json.dumps(R["ablations"], indent=1, default=str)[:3000])


def write_md(R):
    L = ["# Kestrel evaluation results", "", R["note"], "", "## A. Ablations (simulated, 3 nights x seeds)", "",
         "| config | threats caught | recall | pushed incidents | incident precision | notifications/night | VLM calls | median time-to-alert (s) | night-cleaner pushes (3 nights) |",
         "|---|---|---|---|---|---|---|---|---|"]
    for k, v in R["ablations"].items():
        if k == "naive_per_detection":
            L.append(f"| naive per-detection | {v['caught']['mean']}/{v['threats']['mean']} | "
                     f"{round(v['caught']['mean'] / v['threats']['mean'], 3)} | - | {v['precision_of_pushes']['mean']} (per push) | "
                     f"{v['notifications_per_night']['mean']} | 0 | - | - |")
        else:
            L.append(f"| {k} | {v['caught']['mean']}/{v['threats']['mean']} | {v['recall']} | "
                     f"{v['incidents_pushed']['mean']} | {v['incident_precision']} | {v['notifications_per_night']['mean']} | "
                     f"{v['vlm_calls']['mean']} | {(v['median_time_to_alert_s'] or {}).get('mean')} | {v['repeat_benign_pushes']['mean']} |")
    L += ["", "## B. Loitering dwell threshold (simulated)", "", "| dwell (s) | loiterers caught | missed | passers-by flagged | precision | recall |",
          "|---|---|---|---|---|---|"]
    for x, v in R["loiter_dwell_sweep_sim"].items():
        L.append(f"| {x} | {v['loiterers_caught']} | {v['loiterers_missed']} | {v['passers_by_flagged']} | {v['precision']} | {v['recall']} |")
    L += ["", "Real footage (MEVA bus loop, Sunday): vehicles counted as stopped at each threshold "
          "(watched ground truth: 2-3 stop for >= 80 s): " + ", ".join(f"{k}s -> {v}" for k, v in R["bus_loop_dwell_sweep_real"].items()),
          "", "## C. Sensitivity to VLM verification errors (simulated)", "", "| VLM error rate | recall | incident precision | notifications/night |", "|---|---|---|---|"]
    for e, v in R["vlm_error_sensitivity"].items():
        L.append(f"| {e} | {v['recall']} | {v['incident_precision']} | {v['notifications_per_night']['mean']} |")
    rc = R["real_clips"]
    if isinstance(rc, dict):
        L += ["", "## D. Real clips vs answer keys (written before rules/VLM ran)", "",
              f"{rc['clips_passed']}/{rc['clips_total']} clips pass; expected incidents found {rc['expected_found']}, "
              f"missed {rc['missed']}, false pushes {rc['false_pushes']}.", "", "| clip | held out | pushed | result |", "|---|---|---|---|"]
        for c in rc["clips"]:
            L.append(f"| {c['clip']} | {c['held_out']} | {c['pushed']} | {'pass' if c['pass'] else '; '.join(c['problems'])} |")
    if "latency" in R:
        L += ["", "## E. Latency and cost", "", "```", json.dumps(R["latency"], indent=1), json.dumps(R["cost"], indent=1), "```"]
    H = ROOT / "data/eval_hituav.json"
    if H.exists():
        h = json.loads(H.read_text())
        L += ["", "## F. Detector on real thermal drone images (HIT-UAV test, IoU>=0.5)", "",
              "COCO-trained RGB detector (RT-DETR r50), no thermal training. First 150 test images unless noted.", "",
              "| setting | person recall | person precision | vehicle recall | vehicle precision | s/image (2 CPU) |",
              "|---|---|---|---|---|---|"]
        for k, v in h.items():
            m = v["_meta"]
            L.append(f"| {k} ({m['images']} imgs) | {v['person']['recall']} | {v['person']['precision']} | "
                     f"{v['vehicle']['recall']} | {v['vehicle']['precision']} | {m['sec_per_image']} |")
    T = ROOT / "data/eval_tiling_nadir.json"
    if T.exists():
        t = json.loads(T.read_text())
        L += ["", "Night top-down car park from 120 m (Pexels 5607784, hundreds of ~8 px cars): vehicles found per frame "
              "with n x n tiling: " + "; ".join(f"{k}x{k}: {v['vehicles_per_frame']} ({v['sec_per_frame']} s)" for k, v in t.items())]
    (ROOT / "eval/RESULTS.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
