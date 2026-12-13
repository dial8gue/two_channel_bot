"""
Hour windows like "10-23" (from 10:00 to 23:00) used by the initiative.

The end hour is exclusive: "10-23" allows 10:00-22:59. A window may cross
midnight ("22-3"). "0-24" is the whole day.
"""
import re
from typing import Optional, Tuple


_RANGE_RE = re.compile(r"^(\d{1,2})(?::00)?-(\d{1,2})(?::00)?$")
ALL_DAY = "0-24"


def parse_active_hours(value: str) -> Optional[Tuple[int, int]]:
    """(start, end) of a window like "10-23" or "10:00-23:00"; None when invalid."""
    text = str(value or "").strip().replace(" ", "").replace("–", "-").replace("—", "-")
    match = _RANGE_RE.match(text)
    if not match:
        return None
    start, end = int(match.group(1)), int(match.group(2))
    if end == 0:
        end = 24
    if not (0 <= start <= 23 and 1 <= end <= 24) or start == end:
        return None
    return start, end


def normalize_active_hours(value: str) -> Optional[str]:
    """Canonical "start-end" text of a window, None when invalid."""
    parsed = parse_active_hours(value)
    return None if parsed is None else f"{parsed[0]}-{parsed[1]}"


def in_active_hours(hour: int, start: int, end: int) -> bool:
    """Whether a local hour (0-23) is inside the window."""
    if start < end:
        return start <= hour < end
    # Across midnight: 22-3 = 22, 23, 0, 1, 2
    return hour >= start or hour < end


def window_minutes(start: int, end: int) -> int:
    """Length of the window in minutes."""
    hours = end - start if start < end else 24 - start + end
    return hours * 60
