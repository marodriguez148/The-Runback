import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from runback.core.errors import CacheError
from runback.core.storage import db
from runback.core.storage.repo import Repository
from tests.factories import (
    make_event,
    make_player,
    make_players,
    make_set,
    make_standing,
    make_tournament,
)

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(params=["memory", "file"])
def db_path(request: pytest.FixtureRequest, tmp_path: Path) -> str | Path:
    return db.MEMORY if request.param == "memory" else tmp_path / "sub" / "cache.db"


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def repo(db_path: str | Path, clock: Clock) -> Iterator[Repository]:
    with Repository(db_path, clock=clock) as r:
        yield r


def seed_event(repo: Repository, **event_overrides: Any) -> None:
    """Tournament 1 with event 10 (COMPLETED unless overridden)."""
    repo.upsert_tournaments([make_tournament()])
    repo.upsert_events([make_event(**event_overrides)])


# --- db / migrations ---------------------------------------------------------------


def test_connect_runs_migrations(db_path: str | Path) -> None:
    conn = db.connect(db_path)
    try:
        assert db.schema_version(conn) == len(db.MIGRATIONS)
        tables = {
            row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            "schema_meta",
            "tournaments",
            "events",
            "players",
            "entrants",
            "standings",
            "sets",
            "discovery_decisions",
            "event_choices",
            "fetch_log",
            "search_cache",
        } <= tables
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()


def test_migrations_are_idempotent_and_keep_data(tmp_path: Path) -> None:
    path = tmp_path / "cache.db"
    with Repository(path) as repo:
        repo.upsert_tournaments([make_tournament()])

    conn = db.connect(path)  # second run: nothing to migrate
    try:
        db.migrate(conn)
        assert db.schema_version(conn) == len(db.MIGRATIONS)
        assert conn.execute("SELECT COUNT(*) FROM schema_meta").fetchone()[0] == 1
    finally:
        conn.close()

    with Repository(path) as repo:
        assert repo.get_tournament(1) == make_tournament()


def test_file_database_uses_wal(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "cache.db")
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        conn.close()


def test_newer_schema_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "cache.db"
    db.connect(path).close()
    raw = sqlite3.connect(path)
    raw.execute("UPDATE schema_meta SET version = ?", (len(db.MIGRATIONS) + 1,))
    raw.commit()
    raw.close()
    with pytest.raises(CacheError, match="newer"):
        db.connect(path)


def test_failed_transaction_rolls_back() -> None:
    conn = db.connect(db.MEMORY)
    try:
        with pytest.raises(RuntimeError), db.transaction(conn):
            conn.execute("INSERT INTO players (id, tag) VALUES (1, 'a')")
            raise RuntimeError("boom")
        assert conn.execute("SELECT COUNT(*) FROM players").fetchone()[0] == 0
    finally:
        conn.close()


def test_default_db_path(tmp_path: Path) -> None:
    assert db.default_db_path(tmp_path) == tmp_path / "cache.db"
    default = db.default_db_path()
    assert default.name == "cache.db"
    assert "runback" in str(default).lower()


# --- entity round-trips ------------------------------------------------------------


def test_tournament_round_trip(repo: Repository) -> None:
    t = make_tournament(
        end_at=NOW, city="Austin", state="TX", is_online=None, num_attendees=32, owner_id=None
    )
    repo.upsert_tournaments([t], [{"id": 1, "name": "Weekly #1"}])
    assert repo.get_tournament(1) == t
    assert repo.get_tournament(2) is None


def test_event_round_trip(repo: Repository) -> None:
    repo.upsert_tournaments([make_tournament(), make_tournament(id=2)])
    e1 = make_event(id=11, start_at=None, state="ACTIVE", is_singles=False)
    e2 = make_event(id=10)
    other = make_event(id=20, tournament_id=2)
    repo.upsert_events([e1, e2, other], [{"id": 11}, {"id": 10}, {"id": 20}])
    assert repo.get_events(1) == [e2, e1]  # ordered by id
    assert repo.get_events(2) == [other]
    assert repo.get_events(3) == []


def test_player_round_trip(repo: Repository) -> None:
    players = [*make_players(3), make_player(id=200, prefix="TSM", user_slug=None)]
    repo.upsert_players(players)
    assert repo.get_players([101, 200, 999]) == {101: players[0], 200: players[3]}
    assert repo.get_players([]) == {}


def test_get_players_handles_many_ids(repo: Repository) -> None:
    players = make_players(1200, start_id=1)
    repo.upsert_players(players)
    got = repo.get_players(range(1, 1301))
    assert len(got) == 1200
    assert got[1200] == players[-1]


def test_standings_round_trip_and_entrants(repo: Repository) -> None:
    seed_event(repo)
    standings = [
        make_standing(player_id=102, placement=2),
        make_standing(player_id=101, placement=1),
        make_standing(player_id=103, placement=2),
    ]
    raw = [{"placement": s.placement, "entrant": {"id": s.entrant_id}} for s in standings]
    repo.upsert_standings(standings, raw)
    assert repo.get_standings(10) == [standings[1], standings[0], standings[2]]
    assert repo.get_standings(99) == []
    assert repo.info()["counts"]["entrants"] == 3


def test_set_round_trip(repo: Repository) -> None:
    seed_event(repo)
    sets = [
        make_set(id=501),
        make_set(
            id=502,
            completed_at=None,
            round_text=None,
            winner_player_id=None,
            player_a_score=None,
            player_b_score=None,
        ),
        make_set(
            id=503,
            winner_player_id=102,
            player_a_score=None,
            player_b_score=0,
            is_dq=True,
            display_score="DQ",
        ),
    ]
    repo.upsert_sets(sets, [{"id": s.id} for s in sets])
    assert repo.get_sets(10) == sets
    assert repo.get_sets(99) == []


def test_raw_json_is_stored(repo: Repository) -> None:
    raw = {"id": 1, "nested": {"x": [1, 2]}}
    repo.upsert_tournaments([make_tournament()], [raw])
    conn = repo._conn
    stored = conn.execute("SELECT raw_json FROM tournaments WHERE id = 1").fetchone()[0]
    assert stored == '{"id": 1, "nested": {"x": [1, 2]}}'


def test_raw_must_match_models(repo: Repository) -> None:
    with pytest.raises(ValueError, match="2 models but 1 raw"):
        repo.upsert_players(make_players(2), [{}])


def test_children_need_their_parent(repo: Repository) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_events([make_event(tournament_id=404)])
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_sets([make_set(event_id=404)])


# --- idempotent upserts --------------------------------------------------------------


def test_upserting_twice_does_not_duplicate(repo: Repository) -> None:
    for _ in range(2):
        repo.upsert_tournaments([make_tournament()])
        repo.upsert_events([make_event()])
        repo.upsert_players(make_players(2))
        repo.upsert_standings([make_standing(player_id=101), make_standing(player_id=102)])
        repo.upsert_sets([make_set()])
    counts = repo.info()["counts"]
    assert counts["tournaments"] == 1
    assert counts["events"] == 1
    assert counts["players"] == 2
    assert counts["entrants"] == 2
    assert counts["standings"] == 2
    assert counts["sets"] == 1


def test_upsert_updates_fields_and_keeps_children(repo: Repository) -> None:
    seed_event(repo, state="ACTIVE")
    repo.upsert_sets([make_set()])
    repo.upsert_tournaments([make_tournament(name="Renamed")])
    repo.upsert_events([make_event(state="COMPLETED")])
    repo.upsert_players([make_player(tag="NewTag")])

    assert repo.get_tournament(1) == make_tournament(name="Renamed")
    assert repo.get_events(1)[0].state == "COMPLETED"
    assert repo.get_players([101])[101].tag == "NewTag"
    assert repo.get_sets(10) == [make_set()]  # the event update didn't cascade-delete


# --- freshness -----------------------------------------------------------------------


def test_event_final_flag(repo: Repository) -> None:
    seed_event(repo)
    assert not repo.is_event_final(10)
    repo.mark_event_final(10)
    assert repo.is_event_final(10)
    repo.mark_event_final(10)  # idempotent
    assert repo.is_event_final(10)
    assert repo.info()["counts"]["fetch_log"] == 1
    assert not repo.is_event_final(11)


def test_unfinished_event_cannot_be_final(repo: Repository) -> None:
    seed_event(repo, state="ACTIVE")
    with pytest.raises(ValueError, match="only COMPLETED"):
        repo.mark_event_final(10)
    assert not repo.is_event_final(10)


def test_uncached_event_cannot_be_final(repo: Repository) -> None:
    with pytest.raises(ValueError, match="not in the cache"):
        repo.mark_event_final(10)


def test_delete_event_results(repo: Repository) -> None:
    seed_event(repo)
    repo.upsert_tournaments([make_tournament(id=2, slug="tournament/other")])
    repo.upsert_events([make_event(id=20, tournament_id=2)])
    repo.upsert_players([make_player()])
    for event_id in (10, 20):
        repo.upsert_standings([make_standing(event_id=event_id, entrant_id=1000 + event_id)])
        repo.upsert_sets([make_set(id=500 + event_id, event_id=event_id)])
        repo.mark_event_final(event_id)

    repo.delete_event_results(10)

    assert repo.get_standings(10) == [] and repo.get_sets(10) == []
    assert not repo.is_event_final(10)
    assert len(repo.get_standings(20)) == 1 and len(repo.get_sets(20)) == 1
    assert repo.is_event_final(20)
    counts = repo.info()["counts"]
    assert counts["entrants"] == 1 and counts["players"] == 1 and counts["events"] == 2


def test_search_cache_expiry(repo: Repository, clock: Clock) -> None:
    max_age = timedelta(hours=12)
    assert repo.get_search_cache("k", max_age) is None
    repo.put_search_cache("k", [3, 1, 2])
    assert repo.get_search_cache("k", max_age) == [3, 1, 2]

    clock.now = NOW + max_age
    assert repo.get_search_cache("k", max_age) == [3, 1, 2]  # exactly max_age is fresh
    clock.now = NOW + max_age + timedelta(seconds=1)
    assert repo.get_search_cache("k", max_age) is None

    repo.put_search_cache("k", [])  # overwrite refreshes the timestamp
    assert repo.get_search_cache("k", max_age) == []
    assert repo.get_search_cache("other", max_age) is None


# --- decisions and event choices -----------------------------------------------------


def test_decisions_per_series(repo: Repository) -> None:
    repo.save_decision("weekly", 1, "accept")
    repo.save_decision("weekly", 2, "reject")
    repo.save_decision("weekly", 1, "reject")  # overwrite
    repo.save_decision("monthly", 1, "accept")
    assert repo.get_decisions("weekly") == {1: "reject", 2: "reject"}
    assert repo.get_decisions("monthly") == {1: "accept"}
    assert repo.get_decisions("none") == {}


def test_invalid_decision_is_rejected(repo: Repository) -> None:
    with pytest.raises(ValueError, match="accept"):
        repo.save_decision("weekly", 1, "maybe")  # type: ignore[arg-type]


def test_event_choices_per_series(repo: Repository) -> None:
    repo.save_event_choice("weekly", 1, 10)
    repo.save_event_choice("weekly", 1, 11)  # overwrite
    repo.save_event_choice("weekly", 2, 20)
    repo.save_event_choice("monthly", 1, 10)
    assert repo.get_event_choices("weekly") == {1: 11, 2: 20}
    assert repo.get_event_choices("monthly") == {1: 10}


def test_clear_decisions_only_touches_one_series(repo: Repository) -> None:
    repo.save_decision("weekly", 1, "accept")
    repo.save_event_choice("weekly", 1, 10)
    repo.save_decision("monthly", 1, "reject")
    repo.save_event_choice("monthly", 1, 10)

    repo.clear_decisions("weekly")
    assert repo.get_decisions("weekly") == {}
    assert repo.get_event_choices("weekly") == {}
    assert repo.get_decisions("monthly") == {1: "reject"}
    assert repo.get_event_choices("monthly") == {1: 10}


# --- maintenance ---------------------------------------------------------------------


def test_clear_drops_cached_data_but_keeps_decisions(repo: Repository) -> None:
    seed_event(repo)
    repo.upsert_players(make_players(2))
    repo.upsert_standings([make_standing()])
    repo.upsert_sets([make_set()])
    repo.mark_event_final(10)
    repo.put_search_cache("k", [1])
    repo.save_decision("weekly", 1, "accept")
    repo.save_event_choice("weekly", 1, 10)

    repo.clear()

    counts = repo.info()["counts"]
    assert counts["discovery_decisions"] == 1
    assert counts["event_choices"] == 1
    assert {k: v for k, v in counts.items() if not v} == {
        k: 0 for k in counts if k not in ("discovery_decisions", "event_choices")
    }
    assert repo.get_tournament(1) is None
    assert not repo.is_event_final(10)
    assert repo.get_decisions("weekly") == {1: "accept"}


def test_info(repo: Repository, db_path: str | Path) -> None:
    repo.upsert_players(make_players(3))
    info = repo.info()
    assert info["path"] == str(db_path)
    assert info["size_bytes"] > 0
    assert info["counts"]["players"] == 3
    assert info["counts"]["sets"] == 0
