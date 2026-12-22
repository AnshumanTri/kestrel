"""One telemetry format for real and simulated flights: DJI-style .SRT subtitles.

Standard DJI fields used: FrameCnt, date-time line, [latitude], [longitude], [rel_alt].
Kestrel extension fields (DJI does not write these; our simulator and converters do):
[gimbal_pitch], [battery], [wind], [waypoint]. Missing fields parse as None.
"""
import re
from dataclasses import dataclass, asdict
from datetime import datetime
from zoneinfo import ZoneInfo


@dataclass
class TelemetryRecord:
    ts: float
    lat: float | None = None
    lon: float | None = None
    rel_alt: float | None = None
    gimbal_pitch: float | None = None
    battery: float | None = None
    wind: float | None = None
    waypoint: str | None = None


def _srt_time(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(records: list[TelemetryRecord], tz: str, step_s: float = 1.0) -> str:
    out, t0 = [], records[0].ts if records else 0
    for i, r in enumerate(records, 1):
        start = r.ts - t0
        dt = datetime.fromtimestamp(r.ts, ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        fields = []
        for k in ("latitude", "longitude", "rel_alt", "gimbal_pitch", "battery", "wind", "waypoint"):
            v = {"latitude": r.lat, "longitude": r.lon}.get(k, getattr(r, k, None))
            if v is not None:
                fields.append(f"[{k}: {v}]")
        out.append(f"{i}\n{_srt_time(start)} --> {_srt_time(start + step_s)}\n"
                   f"<font size=\"28\">FrameCnt: {i}, DiffTime: {int(step_s * 1000)}ms\n{dt}\n{' '.join(fields)} </font>\n")
    return "\n".join(out)


_FIELD = re.compile(r"\[(\w+)\s*:\s*([^\]\s]+)")
_DT = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)")


def read_srt(text: str, tz: str) -> list[TelemetryRecord]:
    recs = []
    for block in re.split(r"\n\s*\n", text.strip()):
        m = _DT.search(block)
        if not m:
            continue
        ts = datetime.fromisoformat(m.group(1)).replace(tzinfo=ZoneInfo(tz)).timestamp()
        f = {k: v for k, v in _FIELD.findall(block)}
        num = lambda k: float(f[k]) if k in f else None
        recs.append(TelemetryRecord(ts=ts, lat=num("latitude"), lon=num("longitude"), rel_alt=num("rel_alt"),
                                    gimbal_pitch=num("gimbal_pitch"), battery=num("battery"), wind=num("wind"),
                                    waypoint=f.get("waypoint")))
    return recs


def as_dict(r: TelemetryRecord) -> dict:
    return asdict(r)
