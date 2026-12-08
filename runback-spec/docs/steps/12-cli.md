# Step 12 — CLI

**Goal:** every v1 command as a thin layer over core.

**Read:** §11 (CLI), §12 (console output only), and the signatures of `run_leaderboard`, `load_event_data`, `find_duplicates`, `find_players`, `Repository` (decisions/cache) and `load_config`/`resolve_period`.

**Depends on:** step 11.

## Build
- `cli/app.py`: `init` (already there), `discover`, `leaderboard`, `player`, `players dupes`, `decisions list|clear`, `cache info|clear`, with the global flags and exit codes from §11.
- `cli/prompts.py`: `TerminalPrompter` implementing `Prompter` (shows the candidate's details and reasons; accept/reject/skip).
- `cli/render.py`: the rich leaderboard table, the per-player breakdown, the discovery table and the duplicates table; a rich `ProgressReporter`.
- A shared helper that builds config → period → client → repo → data service from the CLI options.

## Requirements
- `--format table` (default) prints to stdout; `csv`/`json` write to `--output`, or to stdout if it isn't given.
- `--no-input` passes `prompter=None`.
- Map `ConfigError` → 1, `AuthError` → 2, `ApiError` → 3, with a one-line red message and no traceback unless `-v`.
- `player`: resolve the tag/ID with `find_players` (prompt if it's ambiguous), then show that player's `LeaderboardRow.results` and W-L.

## Tests (Typer `CliRunner`, with core service functions monkeypatched or the fixture-backed stack)
Each command's happy path; each exit code; `--no-input`; the output files get written; `--top`; table output contains the expected columns.

## Done when
Every §11 command works end to end against fixtures.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 13), SPEC §18 updated if a contract changed, commit `step 12-cli: ...`, then stop.
