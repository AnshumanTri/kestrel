"""Build the demo database from real perception output.
For each clip (in patrol order): simulated telemetry -> SRT file -> parsed back through the same SRT reader
real DJI files use -> Frames; keyframe captions from the VLM, checked against the image with CLIP; then the
Analyst runs rules, VLM verification, incidents and the Dispatcher.
Usage: python scripts/precompute.py [--offline] [--no-vlm] [--no-memory] [--no-feedback] [--db data/patrolmind.db]"""
import argparse, json, os, pathlib, sys
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from core.analyst import Analyst
from core.clock import to_ts
from core.db import connect
from core.rules import load_rules, load_site
from core.vlm import VLM
from perception.ingest import ingest_clip, make_verifier

ROOT = pathlib.Path(__file__).resolve().parents[1]
PERC = ROOT / "data/perception"
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data/patrolmind.db"))
    ap.add_argument("--offline", action="store_true", help="cache only, no API calls")
    ap.add_argument("--no-vlm", action="store_true"); ap.add_argument("--no-memory", action="store_true")
    ap.add_argument("--no-feedback", action="store_true"); ap.add_argument("--keyframe-s", type=float, default=10)
    ap.add_argument("--clip-check", action="store_true", default=True)
    a = ap.parse_args()
    site = load_site((ROOT / "sim/site_patrol.yaml").read_text())
    rules = load_rules((ROOT / "rules/site_rules.yaml").read_text())
    clips = yaml.safe_load((ROOT / "data/clips.yaml").read_text())
    if os.path.exists(a.db):
        os.remove(a.db)
    db = connect(a.db)
    vlm = VLM(str(ROOT / "data/vlm_cache.db"), offline=a.offline)
    stats = {"verify": 0, "captions": 0, "captions_dropped": 0}
    an = Analyst(db, site, rules, verifier=make_verifier(vlm, stats, PERC), use_vlm=not a.no_vlm,
                 use_memory=not a.no_memory, use_feedback=not a.no_feedback)
    an.memory.thr = 0.90
    clipper = None
    if a.clip_check:
        from perception.clipper import Clipper
        clipper = Clipper()
    (ROOT / "data/telemetry").mkdir(parents=True, exist_ok=True)
    order = sorted(clips, key=lambda c: to_ts(c["day"], c["start_time"], site.timezone))
    seen_captions = []
    for cfg in order:
        ingest_clip(an, cfg, vlm, clipper, PERC, stats, seen_captions, ROOT / "data/telemetry", a.keyframe_s)
        n_inc = db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
        print(f"{cfg['id']}: incidents so far {n_inc}")
    db.commit()
    rows = db.execute("SELECT id, severity, category, zone_id, summary, verified FROM incidents ORDER BY id").fetchall()
    print("\nINCIDENTS")
    for r in rows:
        print(f"  #{r['id']} [{r['severity']}] {r['summary']} (verified={r['verified']})")
    print("\nverdicts:", dict(db.execute("SELECT verdict, COUNT(*) FROM rule_hits GROUP BY verdict").fetchall()))
    print("stats:", stats, "| VLM API calls", vlm.calls, "cache hits", vlm.cache_hits,
          "tokens in/out", vlm.tokens_in, vlm.tokens_out)
    print("logs:", len(an.logs), "| entities:", db.execute("SELECT COUNT(*) FROM entities").fetchone()[0])


if __name__ == "__main__":
    main()
