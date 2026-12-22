"""Site map from top-down drone video (near-nadir or moderate tilt only).
Frames are registered with SIFT + RANSAC homographies chained to the first frame, the ground plane is
straightened using the plane normal from homography decomposition (no objects used), and the map is the
per-pixel median of all warped frames, so moving objects drop out. Every frame's footprint and every
detection are projected into map coordinates, so the app can show the map being built while the video plays.
Health check: refuses oblique clips where the map geometry explodes (tested: depot/steel/factory fail).
Usage: python -m perception.sitemap dock_north yard_day"""
import json, pathlib, sys, warnings
import cv2
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
PERC, OUT = ROOT / "data/perception", ROOT / "data/maps"


def build(clip_id, focal=None, max_side=1400):
    P = json.load(open(PERC / f"{clip_id}.json"))
    frames = [cv2.imread(str(PERC / f["image"])) for f in P["frames"]]
    h, w = frames[0].shape[:2]
    s = 640 / w
    sift, bf = cv2.SIFT_create(4000), cv2.BFMatcher()
    clahe = cv2.createCLAHE(3.0, (8, 8))
    S = np.diag([s, s, 1.0])

    def feats(img):
        g = clahe.apply(cv2.cvtColor(cv2.resize(img, (640, int(h * s))), cv2.COLOR_BGR2GRAY))
        return sift.detectAndCompute(g, None)

    H, ratios = [np.eye(3)], []
    kp0, d0 = feats(frames[0])
    for fr in frames[1:]:
        kp1, d1 = feats(fr)
        m = [a for a, b in bf.knnMatch(d1, d0, k=2) if a.distance < 0.75 * b.distance] if d1 is not None else []
        if len(m) < 15:
            ratios.append(0.0); H.append(H[-1]); kp0, d0 = kp1, d1; continue
        src = np.float32([kp1[a.queryIdx].pt for a in m]); dst = np.float32([kp0[a.trainIdx].pt for a in m])
        Hk, mask = cv2.findHomography(src, dst, cv2.RANSAC, 3.0)
        ratios.append(float(mask.mean()))
        H.append(H[-1] @ (np.linalg.inv(S) @ Hk @ S))            # full-resolution homography
        kp0, d0 = kp1, d1
    # ground tilt from wide-baseline pairs
    f = focal or 0.67 * w
    K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1]])
    normals = []
    for k in range(max(3, len(H) // 8), len(H), max(1, len(H) // 8)):
        try:
            _, _, _, ns = cv2.decomposeHomographyMat(np.linalg.inv(H[k]), K)
        except cv2.error:
            continue
        normals.append([(n.ravel() / np.linalg.norm(n)) * (1 if n.ravel()[2] > 0 else -1) for n in ns])
    tilt, spread, Hr = 0.0, 0.0, np.eye(3)
    if normals:
        flat = [c for cs in normals for c in cs]
        ref = flat[int(np.argmin([sum(min(np.linalg.norm(c - x) for x in cs) for cs in normals) for c in flat]))]
        ch = np.array([min(cs, key=lambda x: np.linalg.norm(x - ref)) for cs in normals]); n = ch.mean(0)
        n /= np.linalg.norm(n)
        spread = float(np.degrees(np.arccos(np.clip(ch @ n, -1, 1))).max()); tilt = float(np.degrees(np.arccos(n[2])))
        if tilt >= 10:
            z = np.array([0, 0, 1.]); v = np.cross(n, z); sv = np.linalg.norm(v); c = n @ z
            vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
            Hr = K @ (np.eye(3) + vx + vx @ vx * ((1 - c) / sv ** 2)) @ np.linalg.inv(K)
    G = [Hr @ Hi for Hi in H]
    corners = np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2)
    allc = np.concatenate([cv2.perspectiveTransform(corners, Gi) for Gi in G]).reshape(-1, 2)
    x0, y0 = allc.min(0); x1, y1 = allc.max(0)
    ext = float(max(x1 - x0, y1 - y0) / w)
    aligned = sum(r >= 0.3 for r in ratios)
    health = {"tilt_deg": round(tilt, 1), "normal_spread_deg": round(spread, 1), "extent_frames": round(ext, 2),
              "aligned_pairs": f"{aligned}/{len(ratios)}", "median_inlier_ratio": round(float(np.median(ratios)), 2)}
    if ext > 12 or spread > 10 or aligned < 0.8 * len(ratios):
        return {"ok": False, "health": health}
    sc = min(1.0, max_side / max(x1 - x0, y1 - y0))
    T = np.array([[sc, 0, -x0 * sc], [0, sc, -y0 * sc], [0, 0, 1]])
    size = (int((x1 - x0) * sc), int((y1 - y0) * sc))
    stack = np.full((len(frames), size[1], size[0], 3), np.nan, np.float32)
    white = np.full((h, w), 255, np.uint8); kern = np.ones((5, 5), np.uint8)
    out_frames = []
    for k, (fr, Gi) in enumerate(zip(frames, G)):
        M = T @ Gi
        val = cv2.erode(cv2.warpPerspective(white, M, size, flags=cv2.INTER_NEAREST), kern) > 0
        stack[k][val] = cv2.warpPerspective(fr, M, size)[val]
        poly = cv2.perspectiveTransform(corners, M).reshape(-1, 2)
        dets = []
        for d in P["frames"][k]["dets"]:
            x_a, y_a, x_b, y_b = d["bbox"]
            pts = cv2.perspectiveTransform(np.float32([[(x_a + x_b) / 2, (y_a + y_b) / 2], [x_a, y_a], [x_b, y_b]])
                                           .reshape(-1, 1, 2), M).reshape(-1, 2)
            dets.append({"track": d["track"], "cls": d["cls"], "x": round(float(pts[0][0]), 1),
                         "y": round(float(pts[0][1]), 1),
                         "r": round(float(np.linalg.norm(pts[2] - pts[1]) / 2), 1)})
        out_frames.append({"t": P["frames"][k]["t"], "footprint": [[round(float(a), 1), round(float(b), 1)] for a, b in poly],
                           "dets": dets})
    warnings.simplefilter("ignore")
    bg = np.nan_to_num(np.nanmedian(stack, 0), nan=0).astype(np.uint8)
    OUT.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(OUT / f"{clip_id}.jpg"), bg, [cv2.IMWRITE_JPEG_QUALITY, 86])
    res = {"ok": True, "clip_id": clip_id, "image": f"{clip_id}.jpg", "size": list(size), "health": health,
           "frames": out_frames}
    (OUT / f"{clip_id}.json").write_text(json.dumps(res))
    return res


if __name__ == "__main__":
    for c in sys.argv[1:]:
        r = build(c)
        print(c, "OK" if r["ok"] else "REFUSED", r["health"], r.get("size"))
