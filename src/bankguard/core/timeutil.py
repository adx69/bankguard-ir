"""UTC storage with fixed-width text, so string order equals time order."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FMT = "%Y-%m-%dT%H:%M:%S"


def to_utc_text(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamp has no timezone")
    value = value.astimezone(UTC)
    return f"{value.strftime(FMT)}.{value.microsecond // 1000:03d}Z"


def parse_aware(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise ValueError("timestamp has no timezone")
    return value


def from_text(text: str) -> datetime:
    return datetime.fromisoformat(text)


def shift(text: str, **delta: float) -> str:
    return to_utc_text(from_text(text) + timedelta(**delta))


def minutes_between(a: str, b: str) -> float:
    return (from_text(b) - from_text(a)).total_seconds() / 60


def valid_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def local(text: str, zone: str = "Asia/Kolkata") -> datetime:
    return from_text(text).astimezone(ZoneInfo(zone))


def show(text: str | None, zone: str = "Asia/Kolkata") -> str:
    """Local wall-clock time with its zone, e.g. '15 Mar 2026, 02:13:00 IST'."""
    if not text:
        return "not recorded"
    value = local(text, zone)
    return f"{value.day} {value.strftime('%b %Y, %H:%M:%S %Z')}"


def now_utc() -> str:
    return to_utc_text(datetime.now(UTC))
