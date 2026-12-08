"""Smoke test against the real start.gg API. Run with `uv run pytest -m live`."""

import pytest

from runback.core.api.auth import get_token
from runback.core.api.client import StartGGClient
from runback.core.errors import AuthError

pytestmark = pytest.mark.live


@pytest.fixture
def token() -> str:
    try:
        return get_token()
    except AuthError:
        pytest.skip("STARTGG_TOKEN is not set")


def test_current_user_query(token: str) -> None:
    with StartGGClient(token) as client:
        data = client.execute("query { currentUser { id } }", {})
    assert isinstance(data["currentUser"]["id"], int)


def test_queries_against_live_schema(token: str) -> None:
    """Runs every query in `queries.py` once and parses the results.

    Starts from a search for recent past Ultimate tournaments, so no slug is hardcoded.
    A GraphQL error here usually means a field name in `queries.py` is wrong.
    """
    from runback.core.api import queries
    from runback.core.api.parse import (
        parse_event,
        parse_set,
        parse_standing,
        parse_tournament,
    )

    ultimate = 1386
    with StartGGClient(token) as client:
        search = client.execute(
            queries.TOURNAMENT_SEARCH,
            {"page": 1, "perPage": 5, "filter": {"videogameIds": [ultimate], "past": True}},
        )
        found = [parse_tournament(t) for t in search["tournaments"]["nodes"]]
        assert found

        for tournament in found:
            raw = client.execute(queries.TOURNAMENT_BY_SLUG, {"slug": tournament.slug})
            events = [parse_event(e, tournament.id) for e in raw["tournament"]["events"]]
            event = next(
                (
                    e
                    for e in events
                    if e.videogame_id == ultimate and e.is_singles and e.state == "COMPLETED"
                ),
                None,
            )
            if event is None:
                continue
            standings = client.paginate(
                queries.EVENT_STANDINGS, {"eventId": event.id}, queries.EVENT_STANDINGS_PATH, 50
            )
            assert [parse_standing(n, event.id) for n in standings]
            sets = client.paginate(
                queries.EVENT_SETS, {"eventId": event.id}, queries.EVENT_SETS_PATH, 40
            )
            assert [parse_set(n, event.id) for n in sets]
            return
    pytest.skip("no completed Ultimate singles event among the search results")
