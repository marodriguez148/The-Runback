"""The fixture recorder's anonymizing and paging (no network)."""

import json
from pathlib import Path
from typing import Any

import pytest
import respx

from runback.core.api import queries
from runback.core.api.client import ENDPOINT, StartGGClient
from scripts.record_fixtures import Anonymizer, _pair, record_pages, record_tournament
from tests.helpers import FakeClock, FixtureServer

REAL_TAGS = ["RealTagOne", "RealTagTwo"]


def standings_body() -> dict[str, Any]:
    def node(placement: int, pid: int, tag: str, user: dict[str, str] | None) -> dict[str, Any]:
        participant = {
            "gamerTag": tag,
            "prefix": "SPONSOR",
            "player": {"id": pid, "gamerTag": tag, "prefix": "SPONSOR"},
            "user": user,
        }
        return {
            "placement": placement,
            "entrant": {"id": pid + 1000, "participants": [participant]},
        }

    nodes = [
        node(1, 77, REAL_TAGS[0], {"slug": "user/realhash"}),
        node(2, 55, REAL_TAGS[1], None),
    ]
    page_info = {"total": 2, "totalPages": 1}
    return {"data": {"event": {"id": 1, "standings": {"pageInfo": page_info, "nodes": nodes}}}}


def sets_body(display: str) -> dict[str, Any]:
    def slot(pid: int, score: int) -> dict[str, Any]:
        return {
            "entrant": {"id": pid + 1000, "participants": [{"player": {"id": pid}}]},
            "standing": {"stats": {"score": {"value": score}}},
        }

    node = {"id": 9, "winnerId": 1077, "displayScore": display, "slots": [slot(77, 2), slot(55, 1)]}
    page_info = {"total": 1, "totalPages": 1}
    return {"data": {"event": {"id": 1, "sets": {"pageInfo": page_info, "nodes": [node]}}}}


def test_standings_are_anonymized() -> None:
    body = standings_body()
    Anonymizer().standings_page(body)
    text = json.dumps(body)
    assert not any(tag in text for tag in REAL_TAGS)
    assert "SPONSOR" not in text and "realhash" not in text
    first, second = (
        n["entrant"]["participants"][0] for n in body["data"]["event"]["standings"]["nodes"]
    )
    assert (first["gamerTag"], first["player"]["gamerTag"]) == ("Player1", "Player1")
    assert first["user"] == {"slug": "user/anon1"}
    assert second["gamerTag"] == "Player2"
    assert second["user"] is None  # guests stay guests
    assert first["player"]["id"] == 77  # IDs are kept


def test_set_display_score_is_rebuilt_with_aliases() -> None:
    anonymizer = Anonymizer()
    anonymizer.standings_page(standings_body())
    body = sets_body(f"{REAL_TAGS[0]} 2 - {REAL_TAGS[1]} 1")
    anonymizer.sets_page(body)
    node = body["data"]["event"]["sets"]["nodes"][0]
    assert node["displayScore"] == "Player1 2 - Player2 1"


def test_set_dq_display_score_is_kept() -> None:
    body = sets_body("DQ")
    Anonymizer().sets_page(body)
    assert body["data"]["event"]["sets"]["nodes"][0]["displayScore"] == "DQ"


def test_aliases_are_stable_per_player() -> None:
    anonymizer = Anonymizer()
    assert [anonymizer.alias(77), anonymizer.alias(55), anonymizer.alias(77)] == [
        "Player1",
        "Player2",
        "Player1",
    ]


def test_pair_parsing() -> None:
    assert _pair("small=tournament/x") == ("small", "tournament/x")
    with pytest.raises(Exception, match="NAME=SLUG"):
        _pair("tournament/x")


def test_record_pages_keeps_whole_bodies(respx_mock: respx.MockRouter) -> None:
    respx_mock.post(ENDPOINT).mock(side_effect=FixtureServer("large"))
    clock = FakeClock()
    with StartGGClient("tok", sleep=clock.sleep, clock=clock) as client:
        bodies, size = record_pages(
            client, queries.EVENT_SETS, {"eventId": 2101}, queries.EVENT_SETS_PATH, 5
        )
    assert size == 5
    assert [len(b["data"]["event"]["sets"]["nodes"]) for b in bodies] == [5, 5, 2]


def test_record_tournament_writes_fixture(respx_mock: respx.MockRouter, tmp_path: Path) -> None:
    respx_mock.post(ENDPOINT).mock(side_effect=FixtureServer("large"))
    clock = FakeClock()
    with StartGGClient("tok", sleep=clock.sleep, clock=clock) as client:
        record_tournament(
            client,
            Anonymizer(),
            "copy",
            "tournament/anon-monthly-1",
            event_ids=set(),
            videogame_id=1386,
            standings_per_page=4,
            sets_per_page=5,
            out_dir=tmp_path,
        )
    files = sorted(p.name for p in (tmp_path / "copy").iterdir())
    assert files == [
        "meta.json",
        *(f"sets_2101_p{n}.json" for n in (1, 2, 3)),
        *(f"standings_2101_p{n}.json" for n in (1, 2, 3)),
        "tournament.json",
    ]
    meta = json.loads((tmp_path / "copy" / "meta.json").read_text("utf-8"))
    assert meta["events"] == [
        {
            "id": 2101,
            "standings_pages": 3,
            "sets_pages": 3,
            "standings_per_page": 4,
            "sets_per_page": 5,
        }
    ]
