"""Rebuild Frame observations from a stored database, so rules can be re-run on history (Rule Studio backtest,
evaluation ablations) without re-running perception or the VLM."""
from .watcher import Det, Frame


def frames_from_db(db, clip_ids=None):
    q = ("SELECT f.*, t.lat, t.lon, t.rel_alt, t.gimbal_pitch, t.battery, t.wind FROM frames f "
         "LEFT JOIN telemetry t ON t.clip_id=f.clip_id AND t.ts=f.ts")
    args = ()
    if clip_ids:
        q += f" WHERE f.clip_id IN ({','.join('?' * len(clip_ids))})"
        args = tuple(clip_ids)
    emb = {r["id"]: r["embedding"] for r in db.execute("SELECT id, embedding FROM entities")}
    out = []
    for r in db.execute(q + " ORDER BY f.ts, f.id", args).fetchall():
        f = Frame(clip_id=r["clip_id"], ts=r["ts"], waypoint_id=r["waypoint_id"], quality_ok=bool(r["quality_ok"]),
                  quality_score=r["quality_score"], battery=r["battery"], wind=r["wind"], lat=r["lat"], lon=r["lon"],
                  rel_alt=r["rel_alt"], gimbal_pitch=r["gimbal_pitch"], caption=r["caption"],
                  image_path=r["image_path"])
        for d in db.execute("SELECT * FROM detections WHERE frame_id=?", (r["id"],)):
            bbox = (d["x1"], d["y1"], d["x2"], d["y2"]) if d["x1"] is not None else None
            # the stored entity id becomes the track id, and its embedding lets re-ID reproduce the same entity
            f.dets.append(Det(track_id=d["entity_id"], cls=d["cls"], attrs=d["attrs"] or "", zone_id=d["zone_id"],
                              conf=d["conf"], bbox=bbox, embedding=emb.get(d["entity_id"])))
        out.append(f)
    return out
