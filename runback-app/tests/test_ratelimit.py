import pytest

from runback.core.api.ratelimit import TokenBucket
from tests.helpers import FakeClock


def test_burst_passes_then_waits_for_refill() -> None:
    clock = FakeClock()
    bucket = TokenBucket(60, clock=clock, sleep=clock.sleep, burst=3)
    for _ in range(3):
        bucket.acquire()
    assert clock.sleeps == []

    bucket.acquire()  # bucket empty: 60/min means one token per second
    assert clock.sleeps == [pytest.approx(1.0)]


def test_refills_with_elapsed_time() -> None:
    clock = FakeClock()
    bucket = TokenBucket(60, clock=clock, sleep=clock.sleep, burst=3)
    for _ in range(3):
        bucket.acquire()
    clock.now += 2.0  # two tokens back
    bucket.acquire()
    bucket.acquire()
    assert clock.sleeps == []
    bucket.acquire()
    assert clock.sleeps == [pytest.approx(1.0)]


def test_refill_never_exceeds_capacity() -> None:
    clock = FakeClock()
    bucket = TokenBucket(60, clock=clock, sleep=clock.sleep, burst=2)
    clock.now += 1000.0
    for _ in range(3):
        bucket.acquire()
    assert len(clock.sleeps) == 1


def test_sustained_rate_matches_requests_per_minute() -> None:
    clock = FakeClock()
    bucket = TokenBucket(70, clock=clock, sleep=clock.sleep, burst=5)
    for _ in range(5 + 70):
        bucket.acquire()
    # Burst of 5 is free, the next 70 take one minute.
    assert clock.now == pytest.approx(60.0)


@pytest.mark.parametrize("kwargs", [{"requests_per_minute": 0}, {"burst": 0}])
def test_rejects_invalid_settings(kwargs: dict[str, int]) -> None:
    clock = FakeClock()
    args = {"requests_per_minute": 60, "burst": 1} | kwargs
    with pytest.raises(ValueError):
        TokenBucket(
            args["requests_per_minute"], clock=clock, sleep=clock.sleep, burst=args["burst"]
        )
