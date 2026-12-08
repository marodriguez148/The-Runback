# Step 11 — Orchestration service + exports

**Goal:** a single `run_leaderboard()` call that the CLI (and a future GUI) uses, plus the JSON/CSV exporters.

**Read:** §12 (output formats), §18.3 `core/service.py` and `core/export/*`, the signatures of `discover`, `select_event`, `DataService.get_event_data`, `IdentityResolver` and `build_leaderboard`.

**Depends on:** steps 07, 08, 10.

## Build
- `core/service.py`:
  - `load_event_data(cfg, series, period, data, repo, prompter, progress) -> tuple[list[EventData], DiscoveryResult]`: discover → get events → select an event → fetch data. Tournaments with no usable event go to `needs_review` or `excluded` with a reason.
  - `run_leaderboard(...)`: `load_event_data` → `build_leaderboard` → put together a `Leaderboard` (included tournaments with confidence/reasons/multiplier, excluded, needs_review, the resolved scoring config as a dict).
- `core/export/json_export.py`, `core/export/csv_export.py` (`to_csv`, `to_detail_csv`). Round to 2 decimal places **only here**.

## Requirements
- `load_event_data` is public: the h2h feature (step 14) reuses it.
- CSV columns exactly as §12, plus `player_id`; the detail CSV has one row per player per event.
- JSON matches §12 and has `schema_version: 1`.

## Tests
An integration test: fixtures → respx-mocked client → in-memory repo → `ScriptedPrompter` → `run_leaderboard`, compared with golden files in `tests/golden/` (JSON, CSV, detail CSV). Add `--update-golden` handling (a pytest option or an env var) so the golden files can be regenerated on purpose. Plus a test that a no-input run sends uncertain tournaments to `needs_review`.

## Done when
The golden-file integration tests pass.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 12), SPEC §18 updated if a contract changed, commit `step 11-service-exports: ...`, then stop.
