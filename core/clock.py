"""Site clock helpers. The watch day runs 06:00 -> 06:00 local time, so a night shift is one day."""
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo


def local(ts: float, tz: str) -> datetime:
    return datetime.fromtimestamp(ts, ZoneInfo(tz))


def watch_day(ts: float, tz: str) -> str:
    return (local(ts, tz) - timedelta(hours=6)).date().isoformat()


def hhmm(ts: float, tz: str) -> str:
    return local(ts, tz).strftime("%H:%M")


def hour(ts: float, tz: str) -> int:
    return local(ts, tz).hour


def in_business_hours(ts: float, tz: str, start: str, end: str, closed_days=()) -> bool:
    lt = local(ts, tz)
    if lt.strftime("%a") in closed_days:
        return False
    return time.fromisoformat(start) <= lt.time() < time.fromisoformat(end)


def to_ts(day: str, hms: str, tz: str) -> float:
    """Watch-day date + clock time -> epoch. Times before 06:00 belong to the next calendar date."""
    d = datetime.fromisoformat(day)
    t = time.fromisoformat(hms)
    if t < time(6, 0):
        d += timedelta(days=1)
    return datetime.combine(d.date(), t, ZoneInfo(tz)).timestamp()
