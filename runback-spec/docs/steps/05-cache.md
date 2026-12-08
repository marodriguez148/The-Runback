# Step 05 — SQLite cache

**Goal:** a persistent cache and saved user decisions.

**Read:** §13, §18.3 `core/storage/repo.py`, §18.1 models (as storage targets).

**Depends on:** step 02 (models). Doesn't need the API.

## Build
- `core/storage/db.py`: connect (file path or `":memory:"`), set `PRAGMA foreign_keys=ON` and WAL for file databases, and run a numbered migration list tracked in `schema_meta`.
- Migration 001 creates every table in §13. `sets` needs columns for every `SetResult` field. Every entity table has a `raw_json` column. Add indexes on `event_id` and on player IDs in `sets`/`standings` (the h2h feature will query by player).
- `core/storage/repo.py`: `Repository` exactly as in §18.3. Upserts are idempotent. `search_cache` entries store a timestamp, and `get_search_cache` honours `max_age`. `info()` returns the path, size and row counts.
- Default path helper using `platformdirs.user_cache_dir("runback")`.

## Tests (use `tests/factories.py`)
Migrations run once and are idempotent; round-trip every entity; upserting the same object twice doesn't duplicate it; event final flag; search cache expiry with an injected clock; decisions and event choices save/get/clear per series; `clear()`; `info()`.

## Done when
Every repository method is tested and works with both `:memory:` and a temp file.

## Out of scope
Fetch logic (step 06).

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 06), SPEC §18 updated if a contract changed, commit `step 05-cache: ...`, then stop.
