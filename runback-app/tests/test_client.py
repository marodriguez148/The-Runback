"""StartGGClient over HttpxTransport, with start.gg mocked by respx and a fake clock."""

import json
import random
from collections.abc import Callable
from typing import Any

import httpx
import pytest
import respx
from loguru import logger

from runback.core.api.client import ENDPOINT, HttpxTransport, StartGGClient
from runback.core.errors import (
    ApiError,
    AuthError,
    ComplexityError,
    NetworkError,
    RateLimitError,
    ServerError,
)
from tests.helpers import FakeClock

TOKEN = "tok-SECRET-123"
QUERY = "query Q($id: ID) { thing(id: $id) { id } }"
PAGED_QUERY = "query P($id: ID, $page: Int, $perPage: Int) { event(id: $id) { standings { x } } }"
RATE_LIMITED = {"success": False, "message": "Rate limit exceeded - api-token"}
COMPLEXITY = {"errors": [{"message": "Your query complexity is too high. A maximum of 1000..."}]}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def make_client(clock: FakeClock) -> Callable[..., StartGGClient]:
    def make(**kwargs: Any) -> StartGGClient:
        return StartGGClient(
            TOKEN,
            transport=HttpxTransport(TOKEN),
            sleep=clock.sleep,
            clock=clock,
            rng=random.Random(0),
            **kwargs,
        )

    return make


def ok(data: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"data": data})


def request_json(call: Any) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(call.request.content)
    return body


# --- requests and auth --------------------------------------------------------------


def test_sends_bearer_token_and_payload(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    route = respx_mock.post(ENDPOINT).mock(return_value=ok({"thing": {"id": 1}}))
    data = make_client().execute(QUERY, {"id": 7})
    assert data == {"thing": {"id": 1}}
    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request_json(route.calls.last) == {"query": QUERY, "variables": {"id": 7}}


def test_empty_token_is_rejected() -> None:
    with pytest.raises(AuthError):
        StartGGClient("  ")


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_token_raises_auth_error_without_retry(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient], status: int
) -> None:
    route = respx_mock.post(ENDPOINT).mock(
        return_value=httpx.Response(status, json={"message": "Invalid authentication token"})
    )
    with pytest.raises(AuthError, match=str(status)):
        make_client().execute(QUERY, {})
    assert route.call_count == 1


# --- error classification -------------------------------------------------------------


def test_graphql_error_with_http_200_raises_api_error(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient], clock: FakeClock
) -> None:
    route = respx_mock.post(ENDPOINT).mock(
        return_value=httpx.Response(
            200,
            json={"data": None, "errors": [{"message": "Bad field a"}, {"message": "Bad b"}]},
        )
    )
    with pytest.raises(ApiError, match="Bad field a; Bad b") as excinfo:
        make_client().execute(QUERY, {})
    assert type(excinfo.value) is ApiError
    assert route.call_count == 1  # never retried
    assert clock.sleeps == []


def test_success_false_raises_api_error(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    respx_mock.post(ENDPOINT).mock(
        return_value=httpx.Response(200, json={"success": False, "message": "Something broke"})
    )
    with pytest.raises(ApiError, match="Something broke"):
        make_client().execute(QUERY, {})


def test_non_json_body_raises_api_error(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    respx_mock.post(ENDPOINT).mock(return_value=httpx.Response(200, text="<html>oops</html>"))
    with pytest.raises(ApiError, match="isn't a JSON object"):
        make_client().execute(QUERY, {})


def test_complexity_error_is_not_retried_by_execute(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    route = respx_mock.post(ENDPOINT).mock(return_value=httpx.Response(200, json=COMPLEXITY))
    with pytest.raises(ComplexityError):
        make_client().execute(QUERY, {})
    assert route.call_count == 1


# --- retries --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "limited",
    [
        httpx.Response(200, json=RATE_LIMITED),
        httpx.Response(429, json={"message": "Too many requests"}),
        httpx.Response(200, json={"errors": [{"message": "Rate limit exceeded - api-token"}]}),
    ],
    ids=["success-false", "http-429", "graphql-error"],
)
def test_rate_limit_is_retried_then_succeeds(
    respx_mock: respx.MockRouter,
    make_client: Callable[..., StartGGClient],
    clock: FakeClock,
    limited: httpx.Response,
) -> None:
    route = respx_mock.post(ENDPOINT).mock(side_effect=[limited, ok({"thing": None})])
    assert make_client().execute(QUERY, {}) == {"thing": None}
    assert route.call_count == 2
    assert len(clock.sleeps) == 1
    assert 1.0 <= clock.sleeps[0] <= 2.0  # first backoff: 2 s with equal jitter


def test_requests_and_retries_are_logged(
    respx_mock: respx.MockRouter,
    make_client: Callable[..., StartGGClient],
    clock: FakeClock,
    logs: list[str],
) -> None:
    respx_mock.post(ENDPOINT).mock(
        side_effect=[httpx.Response(200, json=RATE_LIMITED), ok({"thing": None})]
    )
    make_client().execute(QUERY, {"id": 7})
    assert logs[0] == "DEBUG start.gg Q {'id': 7} (attempt 1)"
    assert logs[1].startswith("INFO start.gg Q failed (start.gg rate limit exceeded")
    assert logs[1].endswith(f"retrying in {clock.sleeps[0]:.1f}s (attempt 2/5)")
    assert logs[2] == "DEBUG start.gg Q {'id': 7} (attempt 2)"


def test_library_logs_nothing_unless_enabled(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    seen: list[str] = []
    logger.add(seen.append)  # a sink alone isn't enough: `runback` is disabled on import
    respx_mock.post(ENDPOINT).mock(return_value=ok({"thing": None}))
    make_client().execute(QUERY, {})
    assert seen == []


def test_rate_limit_retries_exhausted(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient], clock: FakeClock
) -> None:
    route = respx_mock.post(ENDPOINT).mock(return_value=httpx.Response(200, json=RATE_LIMITED))
    with pytest.raises(RateLimitError, match="gave up after 5 attempts"):
        make_client().execute(QUERY, {})
    assert route.call_count == 5
    # Four backoffs, each within [d/2, d] for d = 2, 4, 8, 16.
    assert len(clock.sleeps) == 4
    for sleep, full in zip(clock.sleeps, [2, 4, 8, 16], strict=True):
        assert full / 2 <= sleep <= full


def test_server_error_is_retried_then_succeeds(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    route = respx_mock.post(ENDPOINT).mock(
        side_effect=[httpx.Response(503, text="Service Unavailable"), ok({"thing": 1})]
    )
    assert make_client().execute(QUERY, {}) == {"thing": 1}
    assert route.call_count == 2


def test_server_error_retries_exhausted(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    route = respx_mock.post(ENDPOINT).mock(return_value=httpx.Response(502, json={}))
    with pytest.raises(ServerError, match="HTTP 502"):
        make_client(max_attempts=3).execute(QUERY, {})
    assert route.call_count == 3


def test_network_error_is_retried(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    route = respx_mock.post(ENDPOINT).mock(
        side_effect=[httpx.ConnectError("connection refused"), ok({"thing": 1})]
    )
    assert make_client().execute(QUERY, {}) == {"thing": 1}
    assert route.call_count == 2


def test_network_retries_exhausted(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    respx_mock.post(ENDPOINT).mock(side_effect=httpx.ReadTimeout("timed out"))
    with pytest.raises(NetworkError, match="ReadTimeout"):
        make_client().execute(QUERY, {})


# --- rate limiter ---------------------------------------------------------------------


def test_limiter_waits_once_bucket_is_empty(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient], clock: FakeClock
) -> None:
    respx_mock.post(ENDPOINT).mock(return_value=ok({}))
    client = make_client(requests_per_minute=60)
    for _ in range(5):  # default burst
        client.execute(QUERY, {})
    assert clock.sleeps == []
    client.execute(QUERY, {})
    assert clock.sleeps == [pytest.approx(1.0)]


# --- pagination -----------------------------------------------------------------------


def paged_server(
    items: list[int], max_ok_per_page: Callable[[int], int] = lambda _call: 10**6
) -> tuple[Callable[[httpx.Request], httpx.Response], list[dict[str, Any]]]:
    """A fake paginated `event.standings` endpoint over `items`.

    `max_ok_per_page(call_index)` gives the largest perPage accepted on that call; bigger
    pages get a complexity error. Returns the handler and the list of variables it saw.
    """
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        variables: dict[str, Any] = json.loads(request.content)["variables"]
        call = len(seen)
        seen.append(variables)
        page, per_page = variables["page"], variables["perPage"]
        if per_page > max_ok_per_page(call):
            return httpx.Response(200, json=COMPLEXITY)
        start = (page - 1) * per_page
        total_pages = -(-len(items) // per_page)
        nodes = [{"x": i} for i in items[start : start + per_page]]
        standings = {"pageInfo": {"totalPages": total_pages}, "nodes": nodes}
        return ok({"event": {"standings": standings}})

    return handler, seen


def test_paginates_over_three_pages(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    handler, seen = paged_server(list(range(7)))
    respx_mock.post(ENDPOINT).mock(side_effect=handler)
    variables = {"id": 10}
    nodes = list(make_client().paginate(PAGED_QUERY, variables, "event.standings", per_page=3))
    assert [n["x"] for n in nodes] == list(range(7))
    assert seen == [
        {"id": 10, "page": 1, "perPage": 3},
        {"id": 10, "page": 2, "perPage": 3},
        {"id": 10, "page": 3, "perPage": 3},
    ]
    assert variables == {"id": 10}  # caller's dict untouched


def test_empty_result_stops_after_one_request(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    route = respx_mock.post(ENDPOINT).mock(
        return_value=ok({"event": {"standings": {"pageInfo": {"totalPages": None}, "nodes": None}}})
    )
    assert list(make_client().paginate(PAGED_QUERY, {}, "event.standings", per_page=5)) == []
    assert route.call_count == 1


def test_complexity_error_halves_page_size(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    handler, seen = paged_server(list(range(10)), max_ok_per_page=lambda _call: 2)
    respx_mock.post(ENDPOINT).mock(side_effect=handler)
    nodes = list(make_client().paginate(PAGED_QUERY, {}, "event.standings", per_page=8))
    assert [n["x"] for n in nodes] == list(range(10))
    per_pages = [v["perPage"] for v in seen]
    assert per_pages[:3] == [8, 4, 2]  # halved twice on page 1
    assert set(per_pages[3:]) == {2}  # smaller size kept
    assert [v["page"] for v in seen[2:]] == [1, 2, 3, 4, 5]


def test_page_size_cut_is_logged(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient], logs: list[str]
) -> None:
    handler, _seen = paged_server(list(range(4)), max_ok_per_page=lambda _call: 2)
    respx_mock.post(ENDPOINT).mock(side_effect=handler)
    list(make_client().paginate(PAGED_QUERY, {}, "event.standings", per_page=4))
    assert "INFO start.gg query too complex; page size cut to 2" in logs


def test_complexity_mid_run_neither_skips_nor_repeats(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    # Page 1 succeeds at perPage 5; from then on only perPage 2 is accepted, which
    # doesn't divide the 5 nodes already read.
    handler, seen = paged_server(list(range(11)), max_ok_per_page=lambda c: 5 if c == 0 else 2)
    respx_mock.post(ENDPOINT).mock(side_effect=handler)
    nodes = list(make_client().paginate(PAGED_QUERY, {}, "event.standings", per_page=5))
    assert [n["x"] for n in nodes] == list(range(11))
    assert [(v["page"], v["perPage"]) for v in seen] == [
        (1, 5),
        (2, 5),  # complexity error
        (3, 2),  # nodes 4-5; node 4 was already yielded
        (4, 2),
        (5, 2),
        (6, 2),
    ]


def test_complexity_at_page_size_one_raises(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    respx_mock.post(ENDPOINT).mock(return_value=httpx.Response(200, json=COMPLEXITY))
    with pytest.raises(ComplexityError):
        list(make_client().paginate(PAGED_QUERY, {}, "event.standings", per_page=2))


def test_missing_path_raises_api_error(
    respx_mock: respx.MockRouter, make_client: Callable[..., StartGGClient]
) -> None:
    respx_mock.post(ENDPOINT).mock(return_value=ok({"event": None}))
    with pytest.raises(ApiError, match="event.standings"):
        list(make_client().paginate(PAGED_QUERY, {}, "event.standings", per_page=2))


# --- token hygiene --------------------------------------------------------------------


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"message": f"bad token {TOKEN}"}),
        httpx.Response(200, text=f"<html>echo {TOKEN}</html>"),
        httpx.ConnectError(f"proxy said {TOKEN}"),
    ],
    ids=["401", "non-json", "network"],
)
def test_token_never_appears_in_errors_or_repr(
    respx_mock: respx.MockRouter,
    make_client: Callable[..., StartGGClient],
    response: httpx.Response | Exception,
    logs: list[str],
) -> None:
    respx_mock.post(ENDPOINT).mock(side_effect=[response] * 5)
    client = make_client()
    with pytest.raises(Exception) as excinfo:
        client.execute(QUERY, {})
    assert TOKEN not in str(excinfo.value)
    assert TOKEN not in repr(excinfo.value)
    assert TOKEN not in repr(client)
    assert TOKEN not in repr(HttpxTransport(TOKEN))
    assert logs  # requests (and, for network errors, retries) were logged
    assert not [m for m in logs if TOKEN in m]
