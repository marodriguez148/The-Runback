from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from runback.core.models import Period

NY = ZoneInfo("America/New_York")


def _utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    """A New York wall-clock time, converted to UTC like start.gg timestamps."""
    return datetime(year, month, day, hour, minute, tzinfo=NY).astimezone(UTC)


# 2026 DST in New York: starts Sun 2026-03-08, ends Sun 2026-11-01.
DST_PERIOD = Period(start=date(2026, 3, 8), end=date(2026, 11, 1), timezone="America/New_York")
PLAIN_PERIOD = Period(start=date(2026, 1, 10), end=date(2026, 1, 20), timezone="America/New_York")


@pytest.mark.parametrize(
    ("ts", "expected"),
    [
        (_utc(2026, 1, 9, 23, 59), False),
        (_utc(2026, 1, 10, 0, 0), True),
        (_utc(2026, 1, 20, 23, 59), True),
        (_utc(2026, 1, 21, 0, 0), False),
    ],
)
def test_contains_plain_boundaries(ts: datetime, expected: bool) -> None:
    assert PLAIN_PERIOD.contains(ts) is expected


@pytest.mark.parametrize(
    ("ts", "expected"),
    [
        # Start falls on spring-forward day (EST, UTC-5, at local midnight).
        (_utc(2026, 3, 7, 23, 59), False),
        (_utc(2026, 3, 8, 0, 0), True),
        # End falls on fall-back day; 23:59 that night is EST again.
        (_utc(2026, 11, 1, 23, 59), True),
        (_utc(2026, 11, 2, 0, 0), False),
    ],
)
def test_contains_dst_boundaries(ts: datetime, expected: bool) -> None:
    assert DST_PERIOD.contains(ts) is expected


def test_contains_uses_local_date_not_utc_date() -> None:
    # 2026-01-21 03:00 UTC is still 2026-01-20 22:00 in New York.
    assert PLAIN_PERIOD.contains(datetime(2026, 1, 21, 3, 0, tzinfo=UTC))
    # 2026-01-10 03:00 UTC is 2026-01-09 22:00 in New York.
    assert not PLAIN_PERIOD.contains(datetime(2026, 1, 10, 3, 0, tzinfo=UTC))


def test_contains_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        PLAIN_PERIOD.contains(datetime(2026, 1, 15, 12, 0))


def test_period_is_frozen() -> None:
    with pytest.raises(ValueError):
        PLAIN_PERIOD.start = date(2020, 1, 1)  # type: ignore[misc]
