"""Read/write access to the SQLite cache and saved user decisions (SPEC §13, §18.3).

Models are stored column-for-column next to the raw start.gg JSON they were parsed
from, so a parsing bug can be fixed by re-parsing `raw_json` instead of fetching again.
"""

import json
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Self

from pydantic import BaseModel

from runback.core.models import Event, Player, SetResult, Standing, Tournament
from runback.core.storage import db

Decision = Literal["accept", "reject"]
_DECISIONS: tuple[Decision, ...] = ("accept", "reject")

# Cached API data. `clear()` empties these; saved decisions and event choices survive.
_DATA_TABLES = (
    "sets",
    "standings",
    "entrants",
    "fetch_log",
    "events",
    "tournaments",
    "players",
    "search_cache",
)
_DECISION_TABLES = ("discovery_decisions", "event_choices")

# Keep IN (...) lists well under SQLite's bound-parameter limit.
_MAX_PARAMS = 500


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Repository:
    """The cache. Upserts are idempotent: writing an object again replaces its row.

    Write tournaments before their events, and events before their standings and sets
    (foreign keys are enforced; a missing parent raises `sqlite3.IntegrityError`).
    `raw` lists, where given, must line up one-to-one with the models.
    """

    def __init__(self, db_path: Path | str, *, clock: Callable[[], datetime] = _utc_now) -> None:
        self._path = str(db_path)
        self._clock = clock
        self._conn = db.connect(db_path)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # --- tournaments, events -------------------------------------------------------

    def upsert_tournaments(
        self, ts: Sequence[Tournament], raw: Sequence[dict[str, Any]] | None = None
    ) -> None:
        self._upsert("tournaments", ("id",), _rows(ts, raw))

    def get_tournament(self, tid: int) -> Tournament | None:
        row = self._conn.execute(
            f"SELECT {_columns(Tournament)} FROM tournaments WHERE id = ?", (tid,)
        ).fetchone()
        return None if row is None else Tournament.model_validate(dict(row))

    def upsert_events(
        self, events: Sequence[Event], raw: Sequence[dict[str, Any]] | None = None
    ) -> None:
        self._upsert("events", ("id",), _rows(events, raw))

    def get_events(self, tournament_id: int) -> list[Event]:
        rows = self._conn.execute(
            f"SELECT {_columns(Event)} FROM events WHERE tournament_id = ? ORDER BY id",
            (tournament_id,),
        ).fetchall()
        return [Event.model_validate(dict(row)) for row in rows]

    # --- standings, sets, players --------------------------------------------------

    def upsert_standings(
        self, standings: Sequence[Standing], raw: Sequence[dict[str, Any]] | None = None
    ) -> None:
        """Also records each standing's entrant (raw: the standing's `entrant` object)."""
        rows = _rows(standings, raw)
        entrants = [
            {
                "id": row["entrant_id"],
                "event_id": row["event_id"],
                "player_id": row["player_id"],
                "raw_json": _entrant_json(raw[i]) if raw is not None else None,
            }
            for i, row in enumerate(rows)
        ]
        with db.transaction(self._conn):
            self._upsert_rows("entrants", ("id",), entrants)
            self._upsert_rows("standings", ("event_id", "entrant_id"), rows)

    def get_standings(self, event_id: int) -> list[Standing]:
        rows = self._conn.execute(
            f"SELECT {_columns(Standing)} FROM standings WHERE event_id = ? "
            "ORDER BY placement, entrant_id",
            (event_id,),
        ).fetchall()
        return [Standing.model_validate(dict(row)) for row in rows]

    def upsert_sets(
        self, sets: Sequence[SetResult], raw: Sequence[dict[str, Any]] | None = None
    ) -> None:
        self._upsert("sets", ("id",), _rows(sets, raw))

    def get_sets(self, event_id: int) -> list[SetResult]:
        rows = self._conn.execute(
            f"SELECT {_columns(SetResult)} FROM sets WHERE event_id = ? ORDER BY id",
            (event_id,),
        ).fetchall()
        return [SetResult.model_validate(dict(row)) for row in rows]

    def upsert_players(
        self, players: Sequence[Player], raw: Sequence[dict[str, Any]] | None = None
    ) -> None:
        self._upsert("players", ("id",), _rows(players, raw))

    def get_players(self, ids: Iterable[int]) -> dict[int, Player]:
        """Cached players by ID; IDs not in the cache are left out."""
        unique = sorted(set(ids))
        players: dict[int, Player] = {}
        for start in range(0, len(unique), _MAX_PARAMS):
            chunk = unique[start : start + _MAX_PARAMS]
            marks = ", ".join("?" * len(chunk))
            rows = self._conn.execute(
                f"SELECT {_columns(Player)} FROM players WHERE id IN ({marks})", chunk
            ).fetchall()
            for row in rows:
                player = Player.model_validate(dict(row))
                players[player.id] = player
        return players

    # --- freshness -----------------------------------------------------------------

    def delete_event_results(self, event_id: int) -> None:
        """Drop an event's standings, entrants, sets and final flag before a re-fetch.

        Upserts never delete, so without this, rows from an earlier fetch of an unfinished
        event (e.g. a dropped entrant) would survive into the final cache.
        """
        with db.transaction(self._conn):
            for table in ("sets", "standings", "entrants", "fetch_log"):
                self._conn.execute(f"DELETE FROM {table} WHERE event_id = ?", (event_id,))

    def is_event_final(self, event_id: int) -> bool:
        row = self._conn.execute(
            "SELECT final FROM fetch_log WHERE event_id = ?", (event_id,)
        ).fetchone()
        return row is not None and bool(row["final"])

    def mark_event_final(self, event_id: int) -> None:
        """Cache this event's standings and sets for good.

        Raises `ValueError` unless the event is cached with state COMPLETED: events
        that aren't completed are never saved as final (SPEC §13).
        """
        row = self._conn.execute("SELECT state FROM events WHERE id = ?", (event_id,)).fetchone()
        if row is None:
            raise ValueError(f"event {event_id} is not in the cache")
        if row["state"] != "COMPLETED":
            raise ValueError(f"event {event_id} is {row['state']}, only COMPLETED can be final")
        self._conn.execute(
            "INSERT INTO fetch_log (event_id, final, fetched_at) VALUES (?, 1, ?) "
            "ON CONFLICT (event_id) DO UPDATE SET final = 1, fetched_at = excluded.fetched_at",
            (event_id, self._now()),
        )

    def get_search_cache(self, key: str, max_age: timedelta) -> list[int] | None:
        """The tournament IDs stored under `key`, or None if missing or older than `max_age`."""
        row = self._conn.execute(
            "SELECT tournament_ids, cached_at FROM search_cache WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        if self._clock() - datetime.fromisoformat(row["cached_at"]) > max_age:
            return None
        ids: list[int] = json.loads(row["tournament_ids"])
        return ids

    def put_search_cache(self, key: str, tournament_ids: list[int]) -> None:
        self._conn.execute(
            "INSERT INTO search_cache (key, tournament_ids, cached_at) VALUES (?, ?, ?) "
            "ON CONFLICT (key) DO UPDATE SET "
            "tournament_ids = excluded.tournament_ids, cached_at = excluded.cached_at",
            (key, json.dumps(tournament_ids), self._now()),
        )

    # --- saved user decisions --------------------------------------------------------

    def save_decision(self, series: str, tournament_id: int, decision: Decision) -> None:
        if decision not in _DECISIONS:
            raise ValueError(f"decision must be 'accept' or 'reject', got {decision!r}")
        self._conn.execute(
            "INSERT INTO discovery_decisions (series, tournament_id, decision) VALUES (?, ?, ?) "
            "ON CONFLICT (series, tournament_id) DO UPDATE SET decision = excluded.decision",
            (series, tournament_id, decision),
        )

    def get_decisions(self, series: str) -> dict[int, str]:
        rows = self._conn.execute(
            "SELECT tournament_id, decision FROM discovery_decisions WHERE series = ? "
            "ORDER BY tournament_id",
            (series,),
        ).fetchall()
        return {row["tournament_id"]: row["decision"] for row in rows}

    def clear_decisions(self, series: str) -> None:
        """Forget the series' discovery decisions **and** event choices
        (`runback decisions clear`, SPEC §11)."""
        with db.transaction(self._conn):
            for table in _DECISION_TABLES:
                self._conn.execute(f"DELETE FROM {table} WHERE series = ?", (series,))

    def save_event_choice(self, series: str, tournament_id: int, event_id: int) -> None:
        self._conn.execute(
            "INSERT INTO event_choices (series, tournament_id, event_id) VALUES (?, ?, ?) "
            "ON CONFLICT (series, tournament_id) DO UPDATE SET event_id = excluded.event_id",
            (series, tournament_id, event_id),
        )

    def get_event_choices(self, series: str) -> dict[int, int]:
        rows = self._conn.execute(
            "SELECT tournament_id, event_id FROM event_choices WHERE series = ? "
            "ORDER BY tournament_id",
            (series,),
        ).fetchall()
        return {row["tournament_id"]: row["event_id"] for row in rows}

    # --- maintenance -----------------------------------------------------------------

    def clear(self) -> None:
        """Delete all cached API data (`runback cache clear`). Saved decisions and event
        choices are kept; `clear_decisions` resets those."""
        with db.transaction(self._conn):
            for table in _DATA_TABLES:
                self._conn.execute(f"DELETE FROM {table}")

    def info(self) -> dict[str, Any]:
        """`path`, `size_bytes` (database pages in use) and `counts` (rows per table)."""
        page_count = self._conn.execute("PRAGMA page_count").fetchone()[0]
        page_size = self._conn.execute("PRAGMA page_size").fetchone()[0]
        counts = {
            table: self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (*_DATA_TABLES, *_DECISION_TABLES)
        }
        return {
            "path": self._path,
            "size_bytes": page_count * page_size,
            "counts": counts,
        }

    # --- helpers ---------------------------------------------------------------------

    def _now(self) -> str:
        return self._clock().astimezone(UTC).isoformat()

    def _upsert(self, table: str, keys: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
        with db.transaction(self._conn):
            self._upsert_rows(table, keys, rows)

    def _upsert_rows(self, table: str, keys: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
        # ON CONFLICT ... DO UPDATE rather than INSERT OR REPLACE: REPLACE deletes the old
        # row first, which would cascade-delete its children (e.g. an event's sets).
        if not rows:
            return
        columns = list(rows[0])
        updates = ", ".join(f"{c} = excluded.{c}" for c in columns if c not in keys)
        sql = (
            f"INSERT INTO {table} ({', '.join(columns)}) "
            f"VALUES ({', '.join(':' + c for c in columns)}) "
            f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates}"
        )
        self._conn.executemany(sql, rows)


def _columns(model: type[BaseModel]) -> str:
    # Table columns are named after the model fields (table and column names come from
    # code, never from input, so building SQL from them is safe).
    return ", ".join(model.model_fields)


def _rows(
    models: Sequence[BaseModel], raw: Sequence[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    if raw is not None and len(raw) != len(models):
        raise ValueError(f"got {len(models)} models but {len(raw)} raw objects")
    rows = []
    for i, model in enumerate(models):
        row = model.model_dump(mode="json")
        row["raw_json"] = json.dumps(raw[i]) if raw is not None else None
        rows.append(row)
    return rows


def _entrant_json(raw_standing: dict[str, Any]) -> str | None:
    entrant = raw_standing.get("entrant")
    return json.dumps(entrant) if isinstance(entrant, dict) else None
