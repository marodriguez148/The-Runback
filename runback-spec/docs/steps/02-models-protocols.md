# Step 02 — Models + protocols

**Goal:** put every shared contract from SPEC §18.1–18.2 into code, so later steps build against real types.

**Read:** §18.1, §18.2. (Leave §19 alone; the h2h models come in step 14.)

**Depends on:** step 01 (`core/models.py` already has `Period`).

## Build
- `core/models.py`: every model in §18.1. Use `ConfigDict(frozen=True)` where practical. Implement `Player.is_guest`, `SetResult.loser_player_id`.
- `core/progress.py`: the `Prompter` and `ProgressReporter` protocols, `NullProgress`, and a `ScriptedPrompter` test helper (in `tests/helpers.py`) that returns queued answers and records the calls it receives.
- `tests/factories.py`: small builder functions (`make_tournament(**overrides)`, `make_event`, `make_player`, `make_standing`, `make_set`, `make_event_data`) with sensible defaults. Later steps will use these instead of writing fixtures by hand, so keep them easy to use.

## Requirements
- `Leaderboard.model_dump_json()` must produce the §12 JSON shape (dates as ISO strings).
- Timestamps must be timezone-aware; reject naive datetimes with a validator.
- `SetResult.loser_player_id()` returns `None` when there's no winner.

## Tests
Model validation (naive datetime rejected, `loser_player_id`, `is_guest`), JSON round-trips for `Leaderboard`, and the factories producing valid objects.

## Done when
Every §18.1/18.2 type exists, is importable, and type-checks under mypy strict.

## Out of scope
Any behaviour beyond the trivial methods above.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 03 (or 05 / 09, which also only need 02)), SPEC §18 updated if a contract changed, commit `step 02-models-protocols: ...`, then stop.
