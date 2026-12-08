"""Client-side token-bucket rate limiter (SPEC §4)."""

from collections.abc import Callable

# ASSUMPTION: start.gg allows about 80 requests per 60 s. In any 60 s window a token
# bucket lets through at most `burst + rate`, so the default 70/min plus a burst of 5
# stays at 75, under the server limit.
DEFAULT_BURST = 5


class TokenBucket:
    """Blocks in `acquire()` until a request may be sent.

    `clock` and `sleep` are injected so tests can run on a fake clock.
    """

    def __init__(
        self,
        requests_per_minute: int,
        *,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
        burst: int = DEFAULT_BURST,
    ) -> None:
        if requests_per_minute < 1:
            raise ValueError(f"requests_per_minute must be at least 1, got {requests_per_minute}")
        if burst < 1:
            raise ValueError(f"burst must be at least 1, got {burst}")
        self._per_second = requests_per_minute / 60.0
        self._capacity = float(min(burst, requests_per_minute))
        self._tokens = self._capacity
        self._clock = clock
        self._sleep = sleep
        self._last = clock()

    def acquire(self) -> None:
        """Take one token, sleeping first if the bucket is empty."""
        self._refill()
        if self._tokens < 1:
            self._sleep((1 - self._tokens) / self._per_second)
            self._refill()
        # After the sleep this can land a hair below zero from float rounding; the next
        # call simply waits that much longer.
        self._tokens -= 1

    def _refill(self) -> None:
        now = self._clock()
        elapsed = max(0.0, now - self._last)
        self._last = now
        self._tokens = min(self._capacity, self._tokens + elapsed * self._per_second)
