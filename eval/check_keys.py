"""Score a patrol database against the answer keys written before rules/VLM ran on the real clips.
Usage: python eval/check_keys.py [--db data/patrolmind.db] [--keys eval/answer_keys/real_clips.yaml]"""
import argparse, json, pathlib, sqlite3, sys
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


def pushed_by_clip(db):
    rows = db.execute(
        "SELECT i.id, i.category, i.zone_id, i.summary, "
        "(SELECT group_concat(DISTINCT r.rule_id) FROM rule_hits r WHERE r.incident_id=i.id) AS rules, "
        "(SELECT f.clip_id FROM incident_evidence e JOIN frames f ON f.id=e.frame_id WHERE e.incident_id=i.id "
        " ORDER BY e.frame_id LIMIT 1) AS clip FROM incidents i WHERE i.severity!='info'").fetchall()
    out = {}
    for r in rows:
        out.setdefault(r[5], []).append({"id": r[0], "category": r[1], "zone": r[2], "summary": r[3],
                                         "rules": (r[4] or "").split(",")})
    return out


def check(db, keys):
    got = pushed_by_clip(db)
    logged = {c: set(x[0] for x in db.execute("SELECT DISTINCT d.cls FROM detections d JOIN frames f ON "
                                               "f.id=d.frame_id WHERE f.clip_id=?", (c,))) for c in
              [k["clip"] for k in keys]}
    report, tp, fp, fn = [], 0, 0, 0
    for k in keys:
        inc = got.get(k["clip"], [])
        problems, matched = [], set()
        for e in k.get("expect", []):
            m = [i for i in inc if i["category"] == e["rule_category"] and i["zone"] == e["zone"]]
            if len(m) == e.get("count", 1):
                tp += 1
            else:
                fn += 1
                problems.append(f"expected {e.get('count', 1)} {e['rule_category']} incident(s) in {e['zone']}, got {len(m)}")
            matched |= {i["id"] for i in m}
        for i in inc:
            if i["id"] not in matched:
                fp += 1
                problems.append(f"unexpected: {i['summary']}")
        for m in k.get("must_not", []):
            if isinstance(m, dict) and any(i["zone"] == m["zone"] for i in inc):
                problems.append(f"incident in forbidden zone {m['zone']}")
            elif isinstance(m, str) and m != "any_pushed" and any(m in i["rules"] for i in inc):
                problems.append(f"forbidden rule fired: {m}")
        for cls in k.get("expect_logged", []):
            if cls not in logged.get(k["clip"], set()):
                problems.append(f"{cls} not logged")
        report.append({"clip": k["clip"], "held_out": bool(k.get("held_out")), "pushed": len(inc),
                       "pass": not problems, "problems": problems})
    return {"clips": report, "expected_found": tp, "missed": fn, "false_pushes": fp,
            "clips_passed": sum(r["pass"] for r in report), "clips_total": len(report)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data/patrolmind.db"))
    ap.add_argument("--keys", default=str(ROOT / "eval/answer_keys/real_clips.yaml"))
    a = ap.parse_args()
    res = check(sqlite3.connect(a.db), yaml.safe_load(open(a.keys)))
    for r in res["clips"]:
        print(f"{'PASS' if r['pass'] else 'FAIL'} {r['clip']:18s} held_out={r['held_out']!s:5s} pushed={r['pushed']} "
              + "; ".join(r["problems"]))
    print({k: v for k, v in res.items() if k != "clips"})
    json.dump(res, open(ROOT / "data/eval_keys.json", "w"), indent=1)
    sys.exit(0 if res["clips_passed"] == res["clips_total"] else 1)
