"""Time helpers. Every timestamp this module writes has the SAME text shape (UTC, microseconds, +00:00) so that string
comparison and database comparison agree. Tests replace `now` to control the clock."""
from datetime import datetime, timezone


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def parse(value) -> datetime | None:
    """Parse a database or device timestamp (ISO-8601, `Z` or an offset). None for anything unusable."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)
