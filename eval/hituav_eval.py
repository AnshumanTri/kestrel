"""Measured detector accuracy on HIT-UAV test split (579 real thermal drone images, CC0, boxes by humans).
Recall / precision at IoU>=0.5 for persons and vehicles, split by the filename's day/night field
(first field: 0 or 1; we read 1 as night from image appearance) and by altitude.
Usage: python eval/hituav_eval.py --root <HIT-UAV dir> [--model PekingU/rtdetr_r50vd] [--limit N]"""
import argparse, collections, json, pathlib, sys, time
import cv2

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from perception.detector import Detector, iou

GT_MAP = {0: "person", 1: "vehicle", 3: "vehicle", 2: "bicycle"}        # 4 = DontCare (ignored)
PRED_MAP = {"person": "person", "car": "vehicle", "truck": "vehicle", "bus": "vehicle", "motorcycle": "vehicle",
            "bicycle": "bicycle"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True); ap.add_argument("--model", default="PekingU/rtdetr_r50vd")
    ap.add_argument("--limit", type=int, default=0); ap.add_argument("--thr", type=float, default=0.4)
    ap.add_argument("--out", default="data/eval_hituav.json"); ap.add_argument("--tiles", type=int, default=1)
    a = ap.parse_args()
    root = pathlib.Path(a.root) / "normal_json"
    ann = json.load(open(root / "annotations/test.json"))
    gt = collections.defaultdict(list)
    for x in ann["annotation"]:
        c = GT_MAP.get(x["category_id"])
        if c:
            bx, by, bw, bh = x["bbox"]; gt[x["image_id"]].append((c, (bx, by, bx + bw, by + bh)))
    det = Detector(a.model, threshold=a.thr)
    imgs = ann["images"][: a.limit] if a.limit else ann["images"]
    S = collections.defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    t0 = time.time()
    for im in imgs:
        night = "night" if im["filename"].split("_")[0] == "1" else "day"
        alt = int(im["filename"].split("_")[1]); band = "60-80 m" if alt <= 80 else "90-130 m"
        bgr = cv2.imread(str(root / "test" / im["filename"]))
        preds = [(PRED_MAP[n], b) for n, s, b in det.detect(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), tiles=a.tiles) if n in PRED_MAP]
        for cls in ("person", "vehicle"):
            g = [b for c, b in gt[im["id"]] if c == cls]; p = [b for c, b in preds if c == cls]
            used = set(); tp = 0
            for pb in p:
                best = max(((iou(pb, gb), j) for j, gb in enumerate(g) if j not in used), default=(0, None))
                if best[0] >= 0.5:
                    used.add(best[1]); tp += 1
            for key in (cls, f"{cls}|{night}", f"{cls}|{band}"):
                S[key]["tp"] += tp; S[key]["fp"] += len(p) - tp; S[key]["fn"] += len(g) - tp
    res = {}
    for k, v in sorted(S.items()):
        rec = v["tp"] / max(1, v["tp"] + v["fn"]); prec = v["tp"] / max(1, v["tp"] + v["fp"])
        res[k] = {**v, "recall": round(rec, 3), "precision": round(prec, 3)}
        print(f"{k:22s} recall {rec:.2f}  precision {prec:.2f}  (tp {v['tp']}, fp {v['fp']}, fn {v['fn']})")
    res["_meta"] = {"model": a.model, "threshold": a.thr, "tiles": a.tiles, "images": len(imgs),
                    "sec_per_image": round((time.time() - t0) / max(1, len(imgs)), 3)}
    print(res["_meta"])
    json.dump(res, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
