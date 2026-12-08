"""SQLite connection, schema and numbered migrations for the cache (SPEC §13)."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from loguru import logger
from platformdirs import user_cache_dir

from runback.core.errors import CacheError

MEMORY = ":memory:"
CACHE_FILENAME = "cache.db"

# Each migration is a list of statements run in one transaction. Never edit a migration
# that has shipped: append a new one. A migration's number is its 1-based list position.
# Timestamps are stored as ISO-8601 UTC strings; booleans as 0/1.
MIGRATIONS: list[list[str]] = [
    # 001: initial schema
    [
        """CREATE TABLE tournaments (
            id INTEGER PRIMARY KEY,
            slug TEXT NOT NULL,
            name TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT,
            owner_id INTEGER,
            city TEXT,
            state TEXT,
            is_online INTEGER,
            num_attendees INTEGER,
            raw_json TEXT
        )""",
        "CREATE INDEX idx_tournaments_slug ON tournaments (slug)",
        """CREATE TABLE events (
            id INTEGER PRIMARY KEY,
            tournament_id INTEGER NOT NULL REFERENCES tournaments (id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            slug TEXT NOT NULL,
            videogame_id INTEGER NOT NULL,
            state TEXT NOT NULL,
            num_entrants INTEGER NOT NULL,
            is_singles INTEGER NOT NULL,
            start_at TEXT,
            raw_json TEXT
        )""",
        "CREATE INDEX idx_events_tournament_id ON events (tournament_id)",
        """CREATE TABLE players (
            id INTEGER PRIMARY KEY,
            tag TEXT NOT NULL,
            prefix TEXT,
            user_slug TEXT,
            raw_json TEXT
        )""",
        """CREATE TABLE entrants (
            id INTEGER PRIMARY KEY,
            event_id INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
            player_id INTEGER NOT NULL,
            raw_json TEXT
        )""",
        "CREATE INDEX idx_entrants_event_id ON entrants (event_id)",
        "CREATE INDEX idx_entrants_player_id ON entrants (player_id)",
        """CREATE TABLE standings (
            event_id INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
            entrant_id INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            placement INTEGER NOT NULL,
            raw_json TEXT,
            PRIMARY KEY (event_id, entrant_id)
        )""",
        "CREATE INDEX idx_standings_player_id ON standings (player_id)",
        """CREATE TABLE sets (
            id INTEGER PRIMARY KEY,
            event_id INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
            completed_at TEXT,
            round_text TEXT,
            player_a_id INTEGER NOT NULL,
            player_b_id INTEGER NOT NULL,
            winner_player_id INTEGER,
            player_a_score INTEGER,
            player_b_score INTEGER,
            is_dq INTEGER NOT NULL,
            display_score TEXT,
            raw_json TEXT
        )""",
        "CREATE INDEX idx_sets_event_id ON sets (event_id)",
        "CREATE INDEX idx_sets_player_a_id ON sets (player_a_id)",
        "CREATE INDEX idx_sets_player_b_id ON sets (player_b_id)",
        # One row per event whose standings and sets are cached for good (SPEC §13).
        """CREATE TABLE fetch_log (
            event_id INTEGER PRIMARY KEY REFERENCES events (id) ON DELETE CASCADE,
            final INTEGER NOT NULL,
            fetched_at TEXT NOT NULL
        )""",
        """CREATE TABLE search_cache (
            key TEXT PRIMARY KEY,
            tournament_ids TEXT NOT NULL,
            cached_at TEXT NOT NULL
        )""",
        # User decisions are keyed by series and deliberately have no foreign keys, so
        # clearing cached API data never drops them.
        """CREATE TABLE discovery_decisions (
            series TEXT NOT NULL,
            tournament_id INTEGER NOT NULL,
            decision TEXT NOT NULL CHECK (decision IN ('accept', 'reject')),
            PRIMARY KEY (series, tournament_id)
        )""",
        """CREATE TABLE event_choices (
            series TEXT NOT NULL,
            tournament_id INTEGER NOT NULL,
            event_id INTEGER NOT NULL,
            PRIMARY KEY (series, tournament_id)
        )""",
    ],
]


def default_db_path(cache_dir: Path | None = None) -> Path:
    """`<cache_dir>/cache.db`, with `cache_dir` defaulting to the platform user cache dir."""
    base = cache_dir if cache_dir is not None else Path(user_cache_dir("runback"))
    return base / CACHE_FILENAME


def connect(db_path: Path | str) -> sqlite3.Connection:
    """Open the cache database and bring its schema up to date.

    `db_path` is a file path (parent directories are created) or `":memory:"`. The
    connection is in autocommit mode; group writes with `transaction()`.
    """
    is_memory = str(db_path) == MEMORY
    if not is_memory:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if not is_memory:
            conn.execute("PRAGMA journal_mode = WAL")
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Run the block in one transaction: commit on success, roll back on any error."""
    conn.execute("BEGIN")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def schema_version(conn: sqlite3.Connection) -> int:
    """The number of the last migration applied (0 for a new database)."""
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if has_meta is None:
        return 0
    row = conn.execute("SELECT version FROM schema_meta").fetchone()
    return 0 if row is None else int(row["version"])


def migrate(conn: sqlite3.Connection) -> None:
    """Apply every migration newer than the database's version, each in its own
    transaction. Raises `CacheError` if the database comes from a newer Runback."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_meta (version INTEGER NOT NULL)")
    current = schema_version(conn)
    if current > len(MIGRATIONS):
        raise CacheError(
            f"cache schema version {current} is newer than this Runback supports "
            f"({len(MIGRATIONS)}); upgrade Runback or delete the cache"
        )
    for number, statements in enumerate(MIGRATIONS[current:], start=current + 1):
        logger.info("Applying cache migration {}", number)
        with transaction(conn):
            for statement in statements:
                conn.execute(statement)
            conn.execute("DELETE FROM schema_meta")
            conn.execute("INSERT INTO schema_meta (version) VALUES (?)", (number,))
