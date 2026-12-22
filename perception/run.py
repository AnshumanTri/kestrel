"""Watcher perception for one clip: sample frames -> quality check -> detect (tiled / low-light boost) ->
ByteTrack -> zone of each object (polygons on the waypoint's reference frame, kept aligned by homography)
-> CLIP embedding per track. Writes data/perception/<clip>.json and <clip>_emb.npz plus keyframe JPEGs.
Usage: python -m perception.run --clips data/clips.yaml [--only clip_id]"""
import argparse, json, pathlib
import cv2
import numpy as np
import yaml

from perception.detector import Detector, nms
from perception.tracker import Tracker

CLASS_IDS = {"person": 0, "car": 1, "truck": 2, "bus": 3, "motorcycle": 4, "bicycle": 5, "bag": 6, "suitcase": 7, "trailer": 8, "forklift": 9}
CLASS_NAMES = {v: k for k, v in CLASS_IDS.items()}
THRESH = {"person": 0.40}                      # vehicles and bags use 0.5 (truck chassis false positives at 0.35-0.45)


def quality(bgr):
    g = cv2.cvtColor(cv2.resize(bgr, (640, int(bgr.shape[0] * 640 / bgr.shape[1]))), cv2.COLOR_BGR2GRAY)
    blur = float(cv2.Laplacian(g, cv2.CV_64F).var())
    bright, contrast = float(g.mean()), float(g.std())
    return blur, bright, contrast


def enhance(bgr):
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    lab[..., 0] = cv2.createCLAHE(3.0, (8, 8)).apply(lab[..., 0])
    out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    return np.clip(((out / 255.0) ** 0.6) * 255, 0, 255).astype(np.uint8)


class Aligner:
    """Homography from the current frame to the clip's reference frame (frame 0), chained frame to frame.
    Health check: inlier ratio and sane geometry; on failure zones fall back to the waypoint's default zone."""

    def __init__(self, ref_gray):
        self.sift, self.bf = cv2.SIFT_create(2000), cv2.BFMatcher()
        self.prev_kp, self.prev_d = self.sift.detectAndCompute(ref_gray, None)
        self.H, self.ok, self.shape = np.eye(3), True, ref_gray.shape

    def step(self, gray):
        kp, d = self.sift.detectAndCompute(gray, None)
        if d is None or self.prev_d is None:
            self.ok = False
            return
        m = [a for a, b in self.bf.knnMatch(d, self.prev_d, k=2) if a.distance < 0.75 * b.distance]
        if len(m) < 20:
            self.ok = False
        else:
            src = np.float32([kp[a.queryIdx].pt for a in m]); dst = np.float32([self.prev_kp[a.trainIdx].pt for a in m])
            Hk, mask = cv2.findHomography(src, dst, cv2.RANSAC, 3.0)
            if Hk is None or mask.mean() < 0.3:
                self.ok = False
            else:
                self.H = self.H @ Hk
                h, w = self.shape
                c = cv2.perspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2), self.H)
                self.ok = bool(np.all(np.abs(c) < 3 * max(w, h)))
        self.prev_kp, self.prev_d = kp, d

    def to_ref(self, pt, scale):
        p = cv2.perspectiveTransform(np.float32([[pt]]) / scale, self.H)[0, 0] * scale
        return float(p[0]), float(p[1])


def zone_of(pt, zones, default):
    for z in zones:
        if cv2.pointPolygonTest(np.float32(z["polygon"]), pt, False) >= 0:
            return z["id"]
    return default


def colour_name(bgr_crop):
    if bgr_crop.size == 0:
        return ""
    hsv = cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2HSV).reshape(-1, 3)
    h, s, v = np.median(hsv[:, 0]), np.median(hsv[:, 1]), np.median(hsv[:, 2])
    if v < 60: return "black"
    if s < 40: return "white" if v > 170 else "grey"
    for lim, name in ((10, "red"), (22, "orange"), (34, "yellow"), (85, "green"), (130, "blue"), (160, "purple"), (180, "red")):
        if h < lim: return name
    return ""


def run_clip(cfg, out_dir, det, clip_model=None):
    out_dir = pathlib.Path(out_dir); (out_dir / "frames").mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(cfg["path"])
    fps = cap.get(cv2.CAP_PROP_FPS); step = max(1, round(fps / cfg.get("sample_fps", 2)))
    W, tiles = cfg.get("width", 1280), cfg.get("tiles", 1)
    start, dur = cfg.get("start_s", 0), cfg.get("duration_s", 1e9)
    zones, default_zone = cfg.get("zones", []), cfg["default_zone"]
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    tracker = Tracker(max_lost=cfg.get("max_lost", 4))
    frames, aligner, best_crop, i, t = [], None, {}, 0, 0.0
    while True:
        ok, bgr = cap.read()
        if not ok:
            break
        t = i / fps
        if t > dur:
            break
        if i % step:
            i += 1; continue
        h0, w0 = bgr.shape[:2]
        bgr = cv2.resize(bgr, (W, int(h0 * W / w0)), interpolation=cv2.INTER_AREA)
        gray_s = cv2.cvtColor(cv2.resize(bgr, (640, int(bgr.shape[0] * 640 / W))), cv2.COLOR_BGR2GRAY)
        if aligner is None:
            aligner = Aligner(gray_s)
            cv2.imwrite(str(out_dir / f"{cfg['id']}_ref.jpg"), bgr)
        else:
            aligner.step(gray_s)
        blur, bright, contrast = quality(bgr)
        dark = bright < cfg.get("dark_below", 40)
        q_ok = blur >= cfg.get("min_blur", 30) and contrast >= cfg.get("min_contrast", 8)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        raw = det.detect(rgb, tiles=tiles)
        if dark:
            raw = nms(raw + det.detect(cv2.cvtColor(enhance(bgr), cv2.COLOR_BGR2RGB), tiles=tiles))
        raw = [x for x in raw if x[1] >= THRESH.get(x[0], 0.5)]
        sc = W / 640
        def ref_box(b):                          # box in reference-frame coordinates (camera motion removed)
            if not aligner.ok:
                return b
            (a, c), (d, e) = aligner.to_ref((b[0], b[1]), sc), aligner.to_ref((b[2], b[3]), sc)
            return (min(a, d), min(c, e), max(a, d), max(c, e))
        tids = tracker.update([(n, s, ref_box(b)) for n, s, b in raw])
        dets = []
        for (name, conf, (x1, y1, x2, y2)), tid in zip(raw, tids):
            cid = CLASS_IDS[name]
            foot = ((x1 + x2) / 2, y2)
            zid = zone_of(aligner.to_ref(foot, W / 640), zones, default_zone) if (aligner.ok and zones) else default_zone
            tkey = f"{cfg['id']}:{int(tid)}"
            crop = bgr[max(0, int(y1)):int(y2), max(0, int(x1)):int(x2)]
            if crop.size and (tkey not in best_crop or conf > best_crop[tkey][0]):
                best_crop[tkey] = (float(conf), crop.copy())
            dets.append({"track": tkey, "cls": CLASS_NAMES[int(cid)], "conf": round(float(conf), 3),
                         "bbox": [round(float(v), 1) for v in (x1, y1, x2, y2)], "zone": zid,
                         "colour": colour_name(crop)})
        fname = f"{cfg['id']}_{len(frames):04d}.jpg"
        cv2.imwrite(str(out_dir / "frames" / fname), bgr, [cv2.IMWRITE_JPEG_QUALITY, 80])
        frames.append({"t": round(t, 3), "image": f"frames/{fname}", "quality_ok": bool(q_ok),
                       "blur": round(blur, 1), "brightness": round(bright, 1), "contrast": round(contrast, 1),
                       "dark": bool(dark), "aligned": bool(aligner.ok), "dets": dets})
        i += 1
    # one CLIP embedding per track (best-confidence crop) for entity re-identification
    emb = {}
    if clip_model is not None:
        for k, (_, crop) in best_crop.items():
            emb[k] = clip_model.embed_image(crop)
    attrs = {}
    for k, (_, crop) in best_crop.items():
        attrs[k] = colour_name(crop)
    json.dump({"clip": cfg["id"], "fps_sampled": cfg.get("sample_fps", 2), "frames": frames, "track_colour": attrs,
               "width": W}, open(out_dir / f"{cfg['id']}.json", "w"))
    np.savez(out_dir / f"{cfg['id']}_emb.npz", **{k.replace(":", "__"): v for k, v in emb.items()})
    return frames


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clips", default="data/clips.yaml"); ap.add_argument("--out", default="data/perception")
    ap.add_argument("--only"); ap.add_argument("--model", default="PekingU/rtdetr_r50vd")
    a = ap.parse_args()
    cfgs = yaml.safe_load(open(a.clips))
    det = Detector(a.model, threshold=0.3)
    from perception.clipper import Clipper
    cm = Clipper()
    for c in cfgs:
        if a.only and c["id"] != a.only:
            continue
        if c.get("detector") == "vlm":
            from perception.vlm_detector import VLMDetector
            fr = run_clip(c, a.out, VLMDetector(), cm)
        else:
            fr = run_clip(c, a.out, det, cm)
        n_q = sum(f["quality_ok"] for f in fr); n_al = sum(f["aligned"] for f in fr)
        from collections import Counter
        cnt = Counter(d["cls"] for f in fr for d in f["dets"])
        tracks = len({d["track"] for f in fr for d in f["dets"]})
        print(f"{c['id']}: {len(fr)} frames, quality ok {n_q}, aligned {n_al}, tracks {tracks}, dets {dict(cnt)}")


if __name__ == "__main__":
    main()
