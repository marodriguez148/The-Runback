"""Builders for domain models with sensible defaults.

Every builder takes keyword overrides for any field. Default IDs are fixed (not
auto-incrementing) so tests stay order-independent; pass `id=` when you need several.

Default IDs: tournament 1, event 10, players 101+, entrant = player id + 1000, set 500.
"""

from datetime import UTC, date, datetime
from typing import Any

from runback.core.models import (
    Event,
    EventData,
    Player,
    SetResult,
    Standing,
    Tournament,
)

DEFAULT_START = datetime(2026, 1, 10, 23, 0, tzinfo=UTC)  # 18:00 in New York
DEFAULT_DATE = date(2026, 1, 10)


def make_tournament(**overrides: Any) -> Tournament:
    fields: dict[str, Any] = {
        "id": 1,
        "slug": "tournament/weekly-1",
        "name": "Weekly #1",
        "start_at": DEFAULT_START,
        "end_at": None,
        "owner_id": 9000,
        "city": None,
        "state": None,
        "is_online": False,
        "num_attendees": None,
    }
    return Tournament(**(fields | overrides))


def make_event(**overrides: Any) -> Event:
    fields: dict[str, Any] = {
        "id": 10,
        "tournament_id": 1,
        "name": "Ultimate Singles",
        "slug": "tournament/weekly-1/event/ultimate-singles",
        "videogame_id": 1386,
        "state": "COMPLETED",
        "num_entrants": 4,
        "is_singles": True,
        "start_at": DEFAULT_START,
    }
    return Event(**(fields | overrides))


def make_player(**overrides: Any) -> Player:
    player_id = overrides.get("id", 101)
    fields: dict[str, Any] = {
        "id": player_id,
        "tag": f"Player{player_id}",
        "prefix": None,
        "user_slug": f"user/{player_id}",
    }
    return Player(**(fields | overrides))


def make_players(n: int, start_id: int = 101) -> list[Player]:
    """`n` linked players with consecutive IDs."""
    return [make_player(id=start_id + i) for i in range(n)]


def make_standing(**overrides: Any) -> Standing:
    player_id = overrides.get("player_id", 101)
    fields: dict[str, Any] = {
        "event_id": 10,
        "entrant_id": player_id + 1000,
        "player_id": player_id,
        "placement": 1,
    }
    return Standing(**(fields | overrides))


def make_set(**overrides: Any) -> SetResult:
    """A completed 2-0 set won by player A unless overridden."""
    player_a_id = overrides.get("player_a_id", 101)
    fields: dict[str, Any] = {
        "id": 500,
        "event_id": 10,
        "completed_at": DEFAULT_START,
        "round_text": "Winners Final",
        "player_a_id": player_a_id,
        "player_b_id": 102,
        "winner_player_id": player_a_id,
        "player_a_score": 2,
        "player_b_score": 0,
        "is_dq": False,
        "display_score": None,
    }
    return SetResult(**(fields | overrides))


def make_event_data(
    *,
    tournament: Tournament | None = None,
    event: Event | None = None,
    players: list[Player] | None = None,
    standings: list[Standing] | None = None,
    sets: list[SetResult] | None = None,
) -> EventData:
    """A consistent event. With no arguments: 4 players placing 1st-4th, no sets.

    Missing pieces are derived from the ones given: players from standings (or 4 defaults),
    standings from players (placed in list order), and the event from the tournament.
    """
    tournament = tournament or make_tournament()
    if players is None:
        players = (
            make_players(4)
            if standings is None
            else [make_player(id=s.player_id) for s in standings]
        )
    event = event or make_event(tournament_id=tournament.id, num_entrants=len(players))
    if standings is None:
        standings = [
            make_standing(event_id=event.id, player_id=p.id, placement=i + 1)
            for i, p in enumerate(players)
        ]
    return EventData(
        tournament=tournament,
        event=event,
        standings=standings,
        sets=sets or [],
        players={p.id: p for p in players},
    )
