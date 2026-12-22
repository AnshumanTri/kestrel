"""Text simulator: turns readable frame descriptions into the same Frame objects perception produces.

Line format (one line = one frame):
  HH:MM:SS @waypoint [q=ok|blur|dark] [bat=NN] [wind=NN] | cls#id "description" in zone [conf] | ...
Example:
  00:01:00 @gate_b q=ok bat=80 | person#p1 "dark hoodie" in gate_b_fence 0.91
Times before 06:00 belong to the night after `day` (watch day runs 06:00 -> 06:00).
"""
import re
from core.clock import to_ts
from core.telemetry import TelemetryRecord
from core.watcher import Det, Frame

_HEAD = re.compile(r"^(\d{2}:\d{2}:\d{2})\s+@(\w+)(.*)$")
_DET = re.compile(r'(\w+)#(\w+)\s+"([^"]*)"\s+in\s+(\w+)(?:\s+([\d.]+))?')
QUALITY = {"ok": (True, 0.9), "blur": (False, 0.3), "dark": (False, 0.2), "soft": (True, 0.5)}


def parse_line(line: str, day: str, tz: str, clip_id: str = "sim") -> Frame:
    head, *dets = [p.strip() for p in line.split("|")]
    m = _HEAD.match(head)
    if not m:
        raise ValueError(f"bad frame line: {line}")
    hms, wp, opts = m.groups()
    kv = dict(re.findall(r"(\w+)=([\w.]+)", opts))
    ok, score = QUALITY[kv.get("q", "ok")]
    f = Frame(clip_id=clip_id, ts=to_ts(day, hms, tz), waypoint_id=wp, quality_ok=ok, quality_score=score,
              battery=float(kv["bat"]) if "bat" in kv else None, wind=float(kv["wind"]) if "wind" in kv else None)
    for d in dets:
        dm = _DET.match(d)
        if not dm:
            raise ValueError(f"bad detection: {d}")
        cls, tid, attrs, zone, conf = dm.groups()
        f.dets.append(Det(track_id=tid, cls=cls, attrs=attrs, zone_id=zone, conf=float(conf) if conf else 0.9))
    return f


def parse(text: str, day: str, tz: str, clip_id: str = "sim") -> list[Frame]:
    return [parse_line(l, day, tz, clip_id) for l in text.strip().splitlines() if l.strip() and not l.startswith("#")]


def every(start: str, end: str, step_s: int):
    """Clock times from start to end inclusive (may cross midnight)."""
    h, m, s = map(int, start.split(":"))
    t = h * 3600 + m * 60 + s
    h2, m2, s2 = map(int, end.split(":"))
    t2 = h2 * 3600 + m2 * 60 + s2
    if t2 < t:
        t2 += 86400
    while t <= t2:
        x = t % 86400
        yield f"{x // 3600:02d}:{x % 3600 // 60:02d}:{x % 60:02d}"
        t += step_s


def telemetry_of(frames: list[Frame]) -> list[TelemetryRecord]:
    return [TelemetryRecord(ts=f.ts, lat=f.lat, lon=f.lon, rel_alt=f.rel_alt, gimbal_pitch=f.gimbal_pitch,
                            battery=f.battery, wind=f.wind, waypoint=f.waypoint_id) for f in frames]
