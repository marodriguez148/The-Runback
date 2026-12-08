"""GraphQL transport for start.gg: auth, rate limiting, retries and pagination (SPEC §4)."""

import random
import re
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol, Self

import httpx
from loguru import logger

from runback.core.api.ratelimit import TokenBucket
from runback.core.errors import (
    ApiError,
    AuthError,
    ComplexityError,
    NetworkError,
    RateLimitError,
    ServerError,
)

ENDPOINT = "https://api.start.gg/gql/alpha"

MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 2.0
BACKOFF_CAP_SECONDS = 60.0

# Errors worth trying again: they're about load or connectivity, not the query itself.
_RETRYABLE = (RateLimitError, ServerError, NetworkError)

_OPERATION_NAME = re.compile(r"\b(?:query|mutation)\s+(\w+)")


class Transport(Protocol):
    def post(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Send one GraphQL request; return (HTTP status, JSON body).

        Raises `NetworkError` when no response arrives at all.
        """
        ...


class HttpxTransport:
    """`Transport` over httpx. Holds the token; `repr` never shows it."""

    def __init__(self, token: str, *, url: str = ENDPOINT, timeout: float = 30.0) -> None:
        self._token = token
        self._url = url
        self._http = httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {token}"})

    def __repr__(self) -> str:
        return f"HttpxTransport(url={self._url!r})"

    def post(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            response = self._http.post(self._url, json=payload)
        except httpx.TransportError as exc:  # connect errors, timeouts, protocol errors
            detail = _scrub(f"{type(exc).__name__}: {exc}", self._token)
            raise NetworkError(f"Couldn't reach start.gg ({detail})") from exc
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            snippet = _scrub(response.text[:200], self._token)
            body = {"message": f"start.gg sent a response that isn't a JSON object: {snippet!r}"}
        return response.status_code, body

    def close(self) -> None:
        self._http.close()


class StartGGClient:
    """Runs GraphQL queries against start.gg.

    Every request waits on a token-bucket limiter. Rate-limit errors, HTTP 5xx and
    network errors are retried with exponential backoff and jitter; every other error is
    raised straight away.
    """

    def __init__(
        self,
        token: str,
        requests_per_minute: int = 70,
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        *,
        max_attempts: int = MAX_ATTEMPTS,
        rng: random.Random | None = None,
    ) -> None:
        if not token.strip():
            raise AuthError("The start.gg API token is empty.")
        if max_attempts < 1:
            raise ValueError(f"max_attempts must be at least 1, got {max_attempts}")
        # The token is handed to the transport and not kept here.
        self._transport: Transport = transport if transport is not None else HttpxTransport(token)
        self._requests_per_minute = requests_per_minute
        self._limiter = TokenBucket(requests_per_minute, clock=clock, sleep=sleep)
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._rng = rng if rng is not None else random.Random()

    def __repr__(self) -> str:
        return f"StartGGClient(requests_per_minute={self._requests_per_minute})"

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if isinstance(self._transport, HttpxTransport):
            self._transport.close()

    def execute(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        """Run one query and return its `data` object."""
        payload = {"query": query, "variables": variables}
        operation = _operation_name(query)
        for attempt in range(1, self._max_attempts + 1):
            self._limiter.acquire()
            # Variables are IDs, slugs and filters; the token lives in the transport's headers.
            logger.debug("start.gg {} {} (attempt {})", operation, variables, attempt)
            try:
                status, body = self._transport.post(payload)
                return _data_or_raise(status, body)
            except _RETRYABLE as exc:
                if attempt == self._max_attempts:
                    raise type(exc)(f"{exc} (gave up after {attempt} attempts)") from exc
                delay = self._backoff(attempt)
                logger.info(
                    "start.gg {} failed ({}); retrying in {:.1f}s (attempt {}/{})",
                    operation,
                    exc,
                    delay,
                    attempt + 1,
                    self._max_attempts,
                )
                self._sleep(delay)
        raise AssertionError("unreachable: the retry loop always returns or raises")

    def paginate(
        self, query: str, variables: dict[str, Any], path: str, per_page: int
    ) -> Iterator[dict[str, Any]]:
        """Yield every node of the paginated object at `path` (dotted, inside `data`).

        The query must declare `$page` and `$perPage`. On a complexity error the page
        size is halved (down to 1) and the same items are requested again; the smaller
        size is kept for the rest of the run.
        """
        if per_page < 1:
            raise ValueError(f"per_page must be at least 1, got {per_page}")
        consumed = 0  # nodes yielded so far
        while True:
            # Derived from `consumed` so a page-size change mid-run neither skips nor
            # repeats nodes.
            page, skip = divmod(consumed, per_page)
            try:
                data = self.execute(query, {**variables, "page": page + 1, "perPage": per_page})
            except ComplexityError:
                if per_page == 1:
                    raise
                per_page //= 2
                logger.info("start.gg query too complex; page size cut to {}", per_page)
                continue

            connection = _dig(data, path)
            nodes = connection.get("nodes") or []
            fresh = nodes[skip:]
            yield from fresh
            consumed += len(fresh)

            total_pages = _total_pages(connection, path)
            if page + 1 >= total_pages or not fresh:
                return

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff with "equal jitter": a random delay in [d/2, d]."""
        delay = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2.0 ** (attempt - 1))
        return delay / 2 + self._rng.random() * delay / 2


def _operation_name(query: str) -> str:
    """The query's GraphQL operation name (e.g. `EventSets`), for logs."""
    match = _OPERATION_NAME.search(query)
    return match.group(1) if match else "query"


def _data_or_raise(status: int, body: dict[str, Any]) -> dict[str, Any]:
    """Turn a response into its `data`, or raise the matching error.

    start.gg can report errors with HTTP 200, so the body is checked regardless of status.
    """
    if status in (401, 403):
        raise AuthError(
            f"start.gg rejected the API token (HTTP {status}). It may be wrong or expired; "
            "create a new one in your start.gg developer settings and set STARTGG_TOKEN."
        )

    messages = _error_messages(body)
    lowered = " ".join(messages).lower()
    detail = "; ".join(messages)
    if status == 429 or "rate limit exceeded" in lowered:
        raise RateLimitError(f"start.gg rate limit exceeded: {detail or f'HTTP {status}'}")
    if "complexity" in lowered:
        raise ComplexityError(f"start.gg query too complex: {detail}")
    if status >= 500:
        raise ServerError(f"start.gg server error (HTTP {status}){f': {detail}' if detail else ''}")
    if messages:
        raise ApiError(f"start.gg API error: {detail}")
    if not 200 <= status < 300:
        raise ApiError(f"start.gg returned HTTP {status}")

    data = body.get("data")
    if not isinstance(data, dict):
        raise ApiError("start.gg response has no `data` object")
    return data


def _error_messages(body: dict[str, Any]) -> list[str]:
    messages: list[str] = []
    errors = body.get("errors")
    if isinstance(errors, list):
        for error in errors:
            message = error.get("message") if isinstance(error, dict) else None
            messages.append(str(message) if message else str(error))
    elif errors:
        messages.append(str(errors))
    # The non-GraphQL error form: {"success": false, "message": "..."}. A bare `message`
    # with no `data` (for example a gateway error page we wrapped) counts too.
    if body.get("success") is False or ("data" not in body and "message" in body):
        messages.append(str(body.get("message") or "request failed (success: false)"))
    return messages


def _dig(data: dict[str, Any], path: str) -> dict[str, Any]:
    current: Any = data
    for key in path.split("."):
        if not isinstance(current, dict) or current.get(key) is None:
            raise ApiError(f"start.gg response has nothing at `{path}` (no `{key}`)")
        current = current[key]
    if not isinstance(current, dict):
        raise ApiError(f"start.gg response has no paginated object at `{path}`")
    return current


def _total_pages(connection: dict[str, Any], path: str) -> int:
    page_info = connection.get("pageInfo")
    if not isinstance(page_info, dict) or "totalPages" not in page_info:
        raise ApiError(f"start.gg response has no `pageInfo.totalPages` at `{path}`")
    # start.gg sends null totalPages when there are no results.
    return int(page_info["totalPages"] or 0)


def _scrub(text: str, token: str) -> str:
    return text.replace(token, "***") if token else text
