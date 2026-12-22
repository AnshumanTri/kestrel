"""Watcher role (read-only): turns sensor input into Frame observations. It never decides or acts.
In Step 1 frames come from the text simulator; in Step 2 from perception (detector + tracker + quality)."""
from dataclasses import dataclass, field


@dataclass
class Det:
    track_id: str
    cls: str
    attrs: str = ""
    zone_id: str | None = None
    conf: float = 1.0
    bbox: tuple | None = None
    embedding: bytes | None = None


@dataclass
class Frame:
    clip_id: str
    ts: float
    waypoint_id: str | None
    quality_ok: bool = True
    quality_score: float = 0.9
    battery: float | None = None
    wind: float | None = None
    lat: float | None = None
    lon: float | None = None
    rel_alt: float | None = None
    gimbal_pitch: float | None = None
    dets: list[Det] = field(default_factory=list)
    caption: str | None = None
    image_path: str | None = None
