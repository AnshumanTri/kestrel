"""Minimal multi-object tracker. Boxes are matched in reference-frame coordinates (camera motion removed
by the frame-to-frame homography), greedily by IoU, then by centre distance. Same class only.
A track survives `max_lost` sampled frames without a match (covers missed detections)."""
import numpy as np


def _iou(a, b):
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0.0


class Tracker:
    def __init__(self, max_lost=4, min_iou=0.15, max_centre_ratio=0.8):
        self.tracks, self.next_id = {}, 1           # id -> {"cls", "box", "lost"}
        self.max_lost, self.min_iou, self.max_c = max_lost, min_iou, max_centre_ratio

    def update(self, dets):
        """dets: list of (cls, conf, box) with box in matching coordinates. Returns track ids in the same order."""
        ids = [None] * len(dets)
        pairs = []
        for di, (cls, _, b) in enumerate(dets):
            for tid, t in self.tracks.items():
                if t["cls"] != cls:
                    continue
                iou = _iou(b, t["box"])
                cb, ct = np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]), np.array(
                    [(t["box"][0] + t["box"][2]) / 2, (t["box"][1] + t["box"][3]) / 2])
                size = max(b[2] - b[0], b[3] - b[1], 1.0)
                dist = float(np.linalg.norm(cb - ct)) / size
                if iou >= self.min_iou or dist <= self.max_c:
                    pairs.append((-(iou) + dist * 0.1, di, tid))
        used_d, used_t = set(), set()
        for _, di, tid in sorted(pairs):
            if di in used_d or tid in used_t:
                continue
            ids[di] = tid; used_d.add(di); used_t.add(tid)
            self.tracks[tid].update(box=dets[di][2], lost=0)
        for di, (cls, _, b) in enumerate(dets):
            if ids[di] is None:
                ids[di] = self.next_id
                self.tracks[self.next_id] = {"cls": cls, "box": b, "lost": 0}
                self.next_id += 1
        for tid in list(self.tracks):
            if tid not in used_t and tid not in ids:
                self.tracks[tid]["lost"] += 1
                if self.tracks[tid]["lost"] > self.max_lost:
                    del self.tracks[tid]
        return ids
