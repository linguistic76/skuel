"""A moment on the laptop's wall clock, as the instant a writer stamps for it.

Every stored instant is aware UTC, so a stamp written at 09:00 on the laptop's
wall clock (America/Vancouver) is 16:00Z in summer. A test that means "a stamp
written at this wall-clock time on the laptop" builds it here, rather than
hand-writing digits that would read seven or eight hours off.

    completed_at = laptop_wall(2026, 7, 21, 8, 30)  # 08:30 in Vancouver, 15:30Z

See: /docs/decisions/ADR-089-instants-utc-days-in-a-zone.md
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from core.utils.timestamp_helpers import as_utc

#: The laptop's zone — the app default, ``DEFAULT_TIMEZONE``.
LAPTOP = ZoneInfo("America/Vancouver")


def laptop_wall(
    year: int,
    month: int,
    day: int,
    hour: int = 0,
    minute: int = 0,
    second: int = 0,
    microsecond: int = 0,
) -> datetime:
    """The instant (aware UTC) a moment on the laptop's wall clock names."""
    return as_utc(datetime(year, month, day, hour, minute, second, microsecond, tzinfo=LAPTOP))
