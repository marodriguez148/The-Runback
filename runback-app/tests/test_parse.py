"""Raw start.gg nodes -> models, against the fixtures in tests/fixtures/."""

import copy
from datetime import UTC, datetime
from typing import Any

import pytest

from runback.core.api.parse import (
    entrant_player_ids,
    is_placeholder_set,
    is_singles_event,
    parse_event,
    parse_set,
    parse_standing,
    parse_tournament,
)
from runback.core.errors import ApiError, ParseError
from runback.core.models import Event, Player, SetResult, Standing, Tournament
from tests.helpers import FIXTURES_DIR, fixture_nodes, load_fixture

TOURNAMENT_FIXTURES = ["small", "large", "in_progress"]


def raw_tournament(name: str) -> dict[str, Any]:
    return copy.deepcopy(load_fixture(name, "tournament.json")["data"]["tournament"])


def raw_event(name: str, event_id: int) -> dict[str, Any]:
    return next(e for e in raw_tournament(name)["events"] if e["id"] == event_id)


def raw_sets(name: str, event_id: int) -> dict[int | str, dict[str, Any]]:
    return {s["id"]: copy.deepcopy(s) for s in fixture_nodes(name, f"sets_{event_id}")}


def raw_standings(name: str, event_id: int) -> list[dict[str, Any]]:
    return copy.deepcopy(fixture_nodes(name, f"standings_{event_id}"))


# --- tournaments -----------------------------------------------------------------------


def test_parse_tournament_fields() -> None:
    t = parse_tournament(raw_tournament("small"))
    assert t == Tournament(
        id=1001,
        slug="tournament/anon-weekly-1",
        name="Anon Weekly #1",
        start_at=datetime(2026, 3, 7, 18, tzinfo=UTC),
        end_at=datetime(2026, 3, 8, 0, tzinfo=UTC),
        owner_id=9001,
        city="Austin",
        state="TX",
        is_online=False,
        num_attendees=6,
    )
    assert t.start_at.tzinfo is UTC


def test_parse_tournament_optional_fields_missing() -> None:
    t = parse_tournament(raw_tournament("in_progress"))
    assert (t.owner_id, t.city, t.state, t.num_attendees) == (None, None, None, None)
    assert t.is_online is True


def test_parse_tournament_string_ids_are_accepted() -> None:
    raw = raw_tournament("small") | {"id": "1001", "owner": {"id": "9001"}}
    t = parse_tournament(raw)
    assert (t.id, t.owner_id) == (1001, 9001)


@pytest.mark.parametrize("missing", ["id", "slug", "name", "startAt"])
def test_parse_tournament_missing_required_field(missing: str) -> None:
    raw = raw_tournament("small") | {missing: None}
    with pytest.raises(ParseError, match=missing):
        parse_tournament(raw)


def test_parse_error_is_an_api_error() -> None:
    assert issubclass(ParseError, ApiError)


# --- events ----------------------------------------------------------------------------


def test_parse_event_singles() -> None:
    e = parse_event(raw_event("small", 2001), tournament_id=1001)
    assert e == Event(
        id=2001,
        tournament_id=1001,
        name="Ultimate Singles",
        slug="tournament/anon-weekly-1/event/ultimate-singles",
        videogame_id=1386,
        state="COMPLETED",
        num_entrants=4,
        is_singles=True,
        start_at=datetime(2026, 3, 7, 18, tzinfo=UTC),
    )


def test_parse_event_doubles_is_not_singles() -> None:
    assert parse_event(raw_event("small", 2002), tournament_id=1001).is_singles is False


def test_parse_event_state_is_kept() -> None:
    assert parse_event(raw_event("in_progress", 2201), tournament_id=1201).state == "ACTIVE"


@pytest.mark.parametrize(
    ("event_type", "roster", "expected"),
    [
        (1, None, True),
        (5, None, False),
        (1, {"minPlayers": 1, "maxPlayers": 1}, True),
        (None, {"minPlayers": 2, "maxPlayers": 2}, False),
        (1, {"minPlayers": 2, "maxPlayers": 3}, False),  # roster beats type
        (None, None, True),  # unknown: entrant check is the fallback
    ],
)
def test_is_singles_event(
    event_type: int | None, roster: dict[str, int] | None, expected: bool
) -> None:
    assert is_singles_event({"type": event_type, "teamRosterSize": roster}) is expected


def test_parse_event_null_entrants_and_start() -> None:
    raw = raw_event("small", 2001) | {"numEntrants": None, "startAt": None}
    e = parse_event(raw, tournament_id=1001)
    assert (e.num_entrants, e.start_at) == (0, None)


def test_parse_event_without_videogame() -> None:
    with pytest.raises(ParseError, match="videogame"):
        parse_event(raw_event("small", 2001) | {"videogame": None}, tournament_id=1001)


# --- standings -------------------------------------------------------------------------


def test_parse_standing_maps_entrant_to_player() -> None:
    standing, player = parse_standing(raw_standings("small", 2001)[0], event_id=2001)
    assert standing == Standing(event_id=2001, entrant_id=3001, player_id=4001, placement=1)
    assert player == Player(id=4001, tag="Player1", prefix=None, user_slug="user/anon1")
    assert not player.is_guest


def test_parse_standing_guest() -> None:
    _, player = parse_standing(raw_standings("small", 2001)[3], event_id=2001)
    assert player.id == 4004
    assert player.user_slug is None
    assert player.is_guest


def test_parse_standing_prefers_tournament_tag_and_prefix() -> None:
    raw = raw_standings("small", 2001)[0]
    participant = raw["entrant"]["participants"][0]
    participant.update(gamerTag="OldTag", prefix="TEAM")
    participant["player"].update(gamerTag="NewTag", prefix="OTHER")
    _, player = parse_standing(raw, event_id=2001)
    assert (player.tag, player.prefix) == ("OldTag", "TEAM")


def test_parse_standing_falls_back_to_player_tag_and_drops_empty_prefix() -> None:
    raw = raw_standings("small", 2001)[0]
    participant = raw["entrant"]["participants"][0]
    participant.update(gamerTag=None, prefix="  ")
    _, player = parse_standing(raw, event_id=2001)
    assert (player.tag, player.prefix) == ("Player1", None)


def test_parse_standing_team_entrant_is_rejected() -> None:
    raw = raw_standings("small", 2002)[0]
    with pytest.raises(ParseError, match="2 participants"):
        parse_standing(raw, event_id=2002)
    assert entrant_player_ids(raw["entrant"]) == [4001, 4002]


def test_parse_standing_without_player() -> None:
    raw = raw_standings("small", 2001)[0]
    raw["entrant"]["participants"][0]["player"] = None
    with pytest.raises(ParseError, match="no player"):
        parse_standing(raw, event_id=2001)


def test_parse_standing_without_placement() -> None:
    raw = raw_standings("small", 2001)[0] | {"placement": None}
    with pytest.raises(ParseError, match="placement"):
        parse_standing(raw, event_id=2001)


def test_entrant_player_ids_participant_without_player() -> None:
    with pytest.raises(ParseError, match="no player"):
        entrant_player_ids({"id": 1, "participants": [{"player": None}]})


# --- sets ------------------------------------------------------------------------------


def test_parse_set_completed() -> None:
    s = parse_set(raw_sets("small", 2001)[5006], event_id=2001)
    assert s == SetResult(
        id=5006,
        event_id=2001,
        completed_at=datetime(2026, 3, 7, 19, 40, tzinfo=UTC),
        round_text="Grand Final",
        player_a_id=4001,
        player_b_id=4002,
        winner_player_id=4001,
        player_a_score=3,
        player_b_score=1,
        is_dq=False,
        display_score="Player1 3 - Player2 1",
    )
    assert s.loser_player_id() == 4002


def test_parse_set_winner_in_slot_b() -> None:
    raw = raw_sets("small", 2001)[5006]
    raw["winnerId"] = 3002
    assert parse_set(raw, event_id=2001).winner_player_id == 4002


def test_parse_set_dq() -> None:
    s = parse_set(raw_sets("small", 2001)[5004], event_id=2001)
    assert s.is_dq
    assert s.display_score == "DQ"
    assert (s.winner_player_id, s.loser_player_id()) == (4003, 4004)
    assert (s.player_a_score, s.player_b_score) == (0, None)  # -1 is a marker, not a score


def test_parse_set_dq_from_score_alone() -> None:
    raw = raw_sets("small", 2001)[5004] | {"displayScore": None}
    assert parse_set(raw, event_id=2001).is_dq


def test_parse_set_dq_from_display_score_alone() -> None:
    raw = raw_sets("small", 2001)[5004] | {"displayScore": " dq "}
    for slot in raw["slots"]:
        slot["standing"] = None
    assert parse_set(raw, event_id=2001).is_dq


def test_parse_set_unfinished() -> None:
    s = parse_set(raw_sets("in_progress", 2201)[5202], event_id=2201)
    assert s.winner_player_id is None
    assert s.loser_player_id() is None
    assert (s.completed_at, s.player_a_score, s.player_b_score) == (None, None, None)
    assert not s.is_dq


def test_parse_set_preview_id_is_rejected() -> None:
    with pytest.raises(ParseError, match="preview"):
        parse_set(raw_sets("in_progress", 2201)["preview_2201_1"], event_id=2201)


def test_parse_set_bye_is_rejected() -> None:
    raw = raw_sets("small", 2001)[5001]
    raw["slots"][1]["entrant"] = None
    with pytest.raises(ParseError, match="two entrants"):
        parse_set(raw, event_id=2001)


def test_is_placeholder_set() -> None:
    sets = raw_sets("in_progress", 2201)
    bye = raw_sets("small", 2001)[5001]
    bye["slots"][1]["entrant"] = None
    assert is_placeholder_set(sets["preview_2201_1"])
    assert is_placeholder_set(bye)
    assert is_placeholder_set(sets[5201] | {"slots": sets[5201]["slots"][:1]})
    assert not is_placeholder_set(sets[5201])
    assert not is_placeholder_set(sets[5202])  # unfinished, but a real match


def test_parse_set_unknown_winner() -> None:
    raw = raw_sets("small", 2001)[5001] | {"winnerId": 9999}
    with pytest.raises(ParseError, match="9999"):
        parse_set(raw, event_id=2001)


def test_parse_set_team_entrant_is_rejected() -> None:
    raw = raw_sets("small", 2001)[5001]
    raw["slots"][0]["entrant"]["participants"].append({"player": {"id": 4999}})
    with pytest.raises(ParseError, match="2 players"):
        parse_set(raw, event_id=2001)


# --- every fixture parses --------------------------------------------------------------


def test_fixture_directories_are_covered() -> None:
    names = {p.name for p in FIXTURES_DIR.iterdir() if p.is_dir()}
    assert names == {*TOURNAMENT_FIXTURES, "search", "league"}


@pytest.mark.parametrize("name", TOURNAMENT_FIXTURES)
def test_every_fixture_parses(name: str) -> None:
    raw = raw_tournament(name)
    tournament = parse_tournament(raw)
    for raw_ev in raw["events"]:
        event = parse_event(raw_ev, tournament.id)
        standings = fixture_nodes(name, f"standings_{event.id}")
        if event.is_singles:
            parsed = [parse_standing(node, event.id) for node in standings]
            assert len(parsed) == len(standings)
        else:
            for node in standings:
                with pytest.raises(ParseError):
                    parse_standing(node, event.id)
        for node in fixture_nodes(name, f"sets_{event.id}"):
            if str(node["id"]).startswith("preview_"):
                with pytest.raises(ParseError):
                    parse_set(node, event.id)
            else:
                assert isinstance(parse_set(node, event.id), SetResult)


@pytest.mark.parametrize(("name", "prefix"), [("search", "search"), ("league", "league_events")])
def test_listing_fixtures_parse(name: str, prefix: str) -> None:
    for node in fixture_nodes(name, prefix):
        raw_t = node.get("tournament", node)
        tournament = parse_tournament(raw_t)
        if "tournament" in node:
            assert parse_event(node, tournament.id).tournament_id == tournament.id
