"""Open-vocabulary detection with the VLM, for footage where the COCO detector fails (straight-down views of
trailers and cabs: RT-DETR finds 0-4 boxes per frame on the dock clip, mostly whole-frame false 'trucks').
Same interface as perception.detector.Detector. Gemini returns box_2d = [ymin, xmin, ymax, xmax] on a 0-1000 grid."""
import cv2

from core.vlm import VLM, GEMINI_SMART

PROMPT = """Detect every person, car, pickup, van, truck cab, semi-trailer, container and forklift visible in this
aerial drone image. Include small and partly visible objects. Return JSON:
{"objects": [{"label": "person|car|pickup|van|truck|trailer|container|forklift", "box_2d": [ymin, xmin, ymax, xmax]}]}
with coordinates normalised to 0-1000. Return {"objects": []} if none."""
MAP = {"person": "person", "car": "car", "pickup": "car", "van": "car", "truck": "truck", "trailer": "trailer",
       "container": "trailer", "forklift": "forklift"}


class VLMDetector:
    def __init__(self, vlm=None):
        self.vlm = vlm or VLM()
        self.calls = 0

    def detect(self, rgb, tiles=1):
        h, w = rgb.shape[:2]
        ok, buf = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])
        out = self.vlm.ask_json(PROMPT, [buf.tobytes()], model=GEMINI_SMART) or {}
        self.calls += 1
        dets = []
        for o in out.get("objects", []) if isinstance(out, dict) else []:
            cls = MAP.get(str(o.get("label", "")).lower())
            b = o.get("box_2d")
            if not cls or not isinstance(b, list) or len(b) != 4:
                continue
            y0, x0, y1, x1 = (float(v) for v in b)
            box = (x0 * w / 1000, y0 * h / 1000, x1 * w / 1000, y1 * h / 1000)
            if box[2] - box[0] < 3 or box[3] - box[1] < 3 or (box[2] - box[0]) * (box[3] - box[1]) > 0.5 * w * h:
                continue
            dets.append((cls, 0.8, box))                 # the VLM gives no score; 0.8 marks "VLM-detected"
        return dets
