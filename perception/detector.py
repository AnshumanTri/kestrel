"""Object detector: RT-DETR (Apache-2.0, via Hugging Face transformers). Optional tiling for small objects."""
import numpy as np
import torch
from PIL import Image
from transformers import AutoImageProcessor, RTDetrForObjectDetection

# COCO label -> Kestrel class
CLASS_MAP = {"person": "person", "car": "car", "truck": "truck", "bus": "bus", "motorcycle": "motorcycle",
             "bicycle": "bicycle", "backpack": "bag", "handbag": "bag", "suitcase": "suitcase"}


class Detector:
    def __init__(self, model_id="PekingU/rtdetr_r50vd", threshold=0.35, threads=2):
        torch.set_num_threads(threads)
        self.proc = AutoImageProcessor.from_pretrained(model_id)
        self.model = RTDetrForObjectDetection.from_pretrained(model_id).eval()
        self.labels, self.thr, self.model_id = self.model.config.id2label, threshold, model_id

    @torch.inference_mode()
    def _run(self, rgb):
        img = Image.fromarray(rgb)
        inputs = self.proc(images=img, return_tensors="pt")
        out = self.model(**inputs)
        res = self.proc.post_process_object_detection(out, target_sizes=[(img.height, img.width)],
                                                      threshold=self.thr)[0]
        dets = []
        for s, l, b in zip(res["scores"].tolist(), res["labels"].tolist(), res["boxes"].tolist()):
            name = CLASS_MAP.get(self.labels[l])
            if name:
                dets.append((name, s, b))
        return dets

    def detect(self, rgb, tiles=1, overlap=0.15):
        """tiles=2 -> 2x2 grid plus the full frame, merged with class-wise NMS."""
        dets = self._run(rgb)
        if tiles > 1:
            h, w = rgb.shape[:2]
            th, tw = int(h / tiles * (1 + overlap)), int(w / tiles * (1 + overlap))
            for i in range(tiles):
                for j in range(tiles):
                    y0, x0 = min(int(i * h / tiles), h - th), min(int(j * w / tiles), w - tw)
                    for n, s, (a, b, c, d) in self._run(rgb[y0:y0 + th, x0:x0 + tw]):
                        dets.append((n, s, (a + x0, b + y0, c + x0, d + y0)))
            dets = nms(dets)
        return dets


def nms(dets, iou_thr=0.5):
    out = []
    for n, s, b in sorted(dets, key=lambda x: -x[1]):
        if all(n2 != n or iou(b, b2) < iou_thr for n2, _, b2 in out):
            out.append((n, s, b))
    return out


def iou(a, b):
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0
