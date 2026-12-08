"""The GraphQL queries, run through a respx-mocked client against the fixture pages."""

import re
from collections.abc import Iterator

import pytest
import respx

from runback.core.api import queries
from runback.core.api.client import ENDPOINT, StartGGClient
from runback.core.api.parse import parse_event, parse_set, parse_standing, parse_tournament
from runback.core.errors import ApiError
from tests.helpers import FakeClock, FixtureServer

TOKEN = "tok-test"

PAGINATED = [
    queries.TOURNAMENT_SEARCH,
    queries.LEAGUE_EVENTS,
    queries.EVENT_STANDINGS,
    queries.EVENT_SETS,
]
ALL_QUERIES = [*PAGINATED, queries.TOURNAMENT_BY_SLUG]


@pytest.fixture
def client() -> Iterator[StartGGClient]:
    clock = FakeClock()
    with StartGGClient(TOKEN, sleep=clock.sleep, clock=clock) as c:
        yield c


def serve(respx_mock: respx.MockRouter, name: str) -> FixtureServer:
    server = FixtureServer(name)
    respx_mock.post(ENDPOINT).mock(side_effect=server)
    return server


# --- static checks ---------------------------------------------------------------------


@pytest.mark.parametrize("query", ALL_QUERIES)
def test_query_braces_balance(query: str) -> None:
    depth = 0
    for char in query:
        depth += {"{": 1, "}": -1}.get(char, 0)
        assert depth >= 0
    assert depth == 0


@pytest.mark.parametrize("query", PAGINATED)
def test_paginated_queries_declare_page_variables(query: str) -> None:
    assert "$page: Int!" in query and "$perPage: Int!" in query
    assert "pageInfo { total totalPages }" in query


@pytest.mark.parametrize("query", ALL_QUERIES)
def test_fragments_used_are_defined_once(query: str) -> None:
    used = set(re.findall(r"\.\.\.(\w+)", query))
    defined = re.findall(r"fragment (\w+) on", query)
    assert used == set(defined)
    assert len(defined) == len(set(defined))


def test_operation_names_are_unique() -> None:
    names = [re.search(r"query (\w+)", q).group(1) for q in ALL_QUERIES]  # type: ignore[union-attr]
    assert len(names) == len(set(names))


# --- through the client ----------------------------------------------------------------


def test_tournament_by_slug(respx_mock: respx.MockRouter, client: StartGGClient) -> None:
    serve(respx_mock, "small")
    data = client.execute(queries.TOURNAMENT_BY_SLUG, {"slug": "tournament/anon-weekly-1"})
    raw = data["tournament"]
    tournament = parse_tournament(raw)
    events = [parse_event(e, tournament.id) for e in raw["events"]]
    assert [(e.id, e.is_singles) for e in events] == [(2001, True), (2002, False)]


def test_standings_across_pages(respx_mock: respx.MockRouter, client: StartGGClient) -> None:
    server = serve(respx_mock, "large")
    nodes = list(
        client.paginate(
            queries.EVENT_STANDINGS, {"eventId": 2101}, queries.EVENT_STANDINGS_PATH, per_page=4
        )
    )
    assert [page for _, v in server.requests for page in [v["page"]]] == [1, 2, 3]
    parsed = [parse_standing(n, 2101) for n in nodes]
    assert [s.placement for s, _ in parsed] == list(range(1, 11))
    assert len({p.id for _, p in parsed}) == 10


def test_sets_across_pages(respx_mock: respx.MockRouter, client: StartGGClient) -> None:
    server = serve(respx_mock, "large")
    nodes = list(
        client.paginate(queries.EVENT_SETS, {"eventId": 2101}, queries.EVENT_SETS_PATH, per_page=5)
    )
    assert len(server.requests) == 3
    sets = [parse_set(n, 2101) for n in nodes]
    assert len(sets) == 12
    assert len({s.id for s in sets}) == 12
    assert all(s.winner_player_id == s.player_a_id for s in sets)


def test_tournament_search_across_pages(
    respx_mock: respx.MockRouter, client: StartGGClient
) -> None:
    server = serve(respx_mock, "search")
    variables = {"filter": {"name": "Anon", "videogameIds": [1386]}}
    nodes = list(
        client.paginate(
            queries.TOURNAMENT_SEARCH, variables, queries.TOURNAMENT_SEARCH_PATH, per_page=2
        )
    )
    assert [parse_tournament(n).id for n in nodes] == [1001, 1101, 1201]
    assert all(v["filter"] == variables["filter"] for _, v in server.requests)


def test_league_events(respx_mock: respx.MockRouter, client: StartGGClient) -> None:
    serve(respx_mock, "league")
    nodes = list(
        client.paginate(
            queries.LEAGUE_EVENTS, {"slug": "anon-league"}, queries.LEAGUE_EVENTS_PATH, per_page=50
        )
    )
    assert [(n["tournament"]["id"], n["id"]) for n in nodes] == [(1001, 2001), (1101, 2101)]


def test_fixture_server_rejects_wrong_page_size(
    respx_mock: respx.MockRouter, client: StartGGClient
) -> None:
    serve(respx_mock, "large")
    with pytest.raises(AssertionError, match="perPage=4"):
        list(
            client.paginate(
                queries.EVENT_STANDINGS, {"eventId": 2101}, queries.EVENT_STANDINGS_PATH, 100
            )
        )


def test_fixture_server_missing_file_is_an_api_error(
    respx_mock: respx.MockRouter, client: StartGGClient
) -> None:
    serve(respx_mock, "small")
    # Event 2002 (doubles) has no recorded sets.
    with pytest.raises(ApiError, match="no fixture small/sets_2002_p1.json"):
        list(client.paginate(queries.EVENT_SETS, {"eventId": 2002}, queries.EVENT_SETS_PATH, 40))
