"""Turns one clip's perception output into Analyst frames: simulated SRT telemetry (written and parsed back
through the real-SRT reader), VLM keyframe captions checked by CLIP, VLM-only classes (smoke/fire, person lying)
and VLM verification. Shared by the precompute script, the upload endpoint and the evaluation."""
import json, pathlib
import cv2
import numpy as np

from core.clock import to_ts
from core.telemetry import TelemetryRecord, read_srt, write_srt
from core.vlm import CAPTION_PROMPT, VERIFY_PROMPT
from core.watcher import Det, Frame

GENERIC_DISTRACTORS = ["an indoor office with desks and computers", "a sandy beach with waves",
                       "a dense forest with no buildings", "a crowded city street at street level",
                       "a close-up of a person's face"]


def jpg(img, max_w=960):
    if img.shape[1] > max_w:
        img = cv2.resize(img, (max_w, int(img.shape[0] * max_w / img.shape[1])))
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def make_verifier(vlm, stats, img_root):
    img_root = pathlib.Path(img_root)
    def verify(rule, frame, det, zoom):
        img = cv2.imread(str(img_root / frame.image_path))
        images = []
        hyp = f"{rule.name} ({det.cls} {det.attrs})" if det else rule.name
        if det is not None and det.bbox is not None:
            x1, y1, x2, y2 = map(int, det.bbox)
            framed = img.copy(); cv2.rectangle(framed, (x1, y1), (x2, y2), (0, 0, 255), 3)
            images.append(jpg(framed))
            m = max(x2 - x1, y2 - y1)
            pad = m * (1.5 if zoom else 0.8)
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            crop = img[max(0, int(cy - m / 2 - pad)):int(cy + m / 2 + pad), max(0, int(cx - m / 2 - pad)):int(cx + m / 2 + pad)]
            if crop.size:
                images.append(jpg(cv2.resize(crop, (384, int(384 * crop.shape[0] / max(crop.shape[1], 1)))), 384))
        else:
            images.append(jpg(img))
        out = vlm.ask_json(VERIFY_PROMPT.format(hypothesis=hyp, question=rule.verify.question or rule.name), images)
        stats["verify"] += 1
        if out is None:                                    # every backend failed: fail safe
            return (rule.severity == "critical"), "VLM unavailable; " + (
                "kept because critical" if rule.severity == "critical" else "held back")
        ans = str(out.get("answer", "unsure")).lower()
        ok = ans == "yes" or (ans == "unsure" and rule.severity == "critical")
        return ok, f"VLM {ans} ({out.get('confidence', '?')}): {out.get('reason', '')}"
    return verify


def simulated_telemetry(cfg, frames, ts0):
    recs = []
    for f in frames:
        minutes = f["t"] / 60
        lat, lon = (cfg.get("gps") or (None, None))
        recs.append(TelemetryRecord(ts=ts0 + f["t"], lat=lat, lon=lon, rel_alt=cfg.get("rel_alt"),
                                    gimbal_pitch=cfg.get("gimbal_pitch"), battery=round(cfg.get("battery", 88) - 1.2 * minutes, 1),
                                    wind=cfg.get("wind", 4.0), waypoint=cfg["waypoint"]))
    return recs


def ingest_clip(an, cfg, vlm, clipper, img_root, stats, seen_captions, telemetry_dir, keyframe_s=10):
    """Process one clip (perception output in img_root) through the Analyst. Returns the events it produced."""
    db, site, img_root, events = an.db, an.site, pathlib.Path(img_root), []
    P = json.load(open(img_root / f"{cfg['id']}.json"))
    emb = dict(np.load(img_root / f"{cfg['id']}_emb.npz"))
    db.execute("INSERT INTO clips VALUES (?,?,?,?,?,?,?)", (cfg["id"], cfg["path"], cfg["source"], cfg["license"],
               P["fps_sampled"], P["frames"][-1]["t"] if P["frames"] else 0, "simulated"))
    ts0 = to_ts(cfg["day"], cfg["start_time"], site.timezone)
    srt_path = pathlib.Path(telemetry_dir) / f"{cfg['id']}.srt"
    srt_path.write_text(write_srt(simulated_telemetry(cfg, P["frames"], ts0), site.timezone,
                                  step_s=1 / P["fps_sampled"]))
    tel = read_srt(srt_path.read_text(), site.timezone)          # same code path as a real DJI .SRT
    next_key = 0.0
    for fr, tr in zip(P["frames"], tel):
        f = Frame(clip_id=cfg["id"], ts=tr.ts, waypoint_id=tr.waypoint, quality_ok=fr["quality_ok"],
                  quality_score=min(1.0, fr["blur"] / 300) if fr["quality_ok"] else 0.2, battery=tr.battery,
                  wind=tr.wind, lat=tr.lat, lon=tr.lon, rel_alt=tr.rel_alt, gimbal_pitch=tr.gimbal_pitch,
                  image_path=fr["image"])
        for d in fr["dets"]:
            col = d.get("colour") or P["track_colour"].get(d["track"], "")
            attrs = (f"{col} clothing" if col else "") if d["cls"] == "person" else f"{col} {d['cls']}".strip()
            e = emb.get(d["track"].replace(":", "__"))
            f.dets.append(Det(track_id=d["track"], cls=d["cls"], attrs=attrs, zone_id=d["zone"], conf=d["conf"],
                              bbox=tuple(d["bbox"]), embedding=e.tobytes() if e is not None else None))
        # keyframe caption (VLM) + CLIP caption check + VLM-only classes (smoke/fire, person lying)
        if fr["t"] >= next_key and fr["quality_ok"]:
            next_key = fr["t"] + keyframe_s
            img = cv2.imread(str(img_root / fr["image"]))
            cap = vlm.ask_json(CAPTION_PROMPT, [jpg(img)])
            if cap:
                stats["captions"] += 1
                text = cap.get("caption", "")
                keep, margin = True, None
                if clipper and text:
                    distract = [c for cid, c in seen_captions[-6:] if cid != cfg["waypoint"]] + GENERIC_DISTRACTORS
                    _, margin = clipper.caption_score(img, text, distract)
                    keep = margin > 0
                if keep:
                    f.caption = text
                    seen_captions.append((cfg["waypoint"], text))
                else:
                    stats["captions_dropped"] += 1
                db_note = {"caption": text, "kept": keep, "clip_margin": margin, "raw": cap}
                f.caption_meta = db_note
                sf = cap.get("smoke_or_fire") or {}
                if sf.get("present"):
                    f.dets.append(Det(track_id=f"{cfg['id']}:smoke", cls="smoke", attrs=sf.get("source", ""),
                                      zone_id=cfg["default_zone"], conf=0.8))
                if cap.get("person_lying_on_ground"):
                    f.dets.append(Det(track_id=f"{cfg['id']}:lying", cls="person_lying", attrs="",
                                      zone_id=cfg["default_zone"], conf=0.7))
        events += an.process(f)
        fid = db.execute("SELECT MAX(id) FROM frames").fetchone()[0]
        db.execute("UPDATE frames SET blur=?, brightness=? WHERE id=?", (fr["blur"], fr["brightness"], fid))
        if getattr(f, "caption_meta", None) is not None:
            db.execute("UPDATE frames SET is_keyframe=1, caption_clip_score=? WHERE id=?",
                       (f.caption_meta["clip_margin"], fid))
            db.execute("INSERT INTO agent_trace(ts, role, step, input_json, output_json) VALUES (?,?,?,?,?)",
                       (f.ts, "watcher", "keyframe_caption", json.dumps({"frame": fid}),
                        json.dumps(f.caption_meta)))
    db.commit()
    return events
