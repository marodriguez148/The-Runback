# CLAUDE.md — Runback (start.gg series leaderboard)

Python CLI that builds a points leaderboard for a start.gg tournament series over a time period. Full spec: `docs/SPEC.md`. The build is split into small steps in `docs/steps/`.

## Folder layout

Spec and code live in separate folders under `Runback/`:
- `runback-spec/`: this file, `PROGRESS.md`, `docs/` (spec and step files). No code here.
- `runback-app/`: the uv project (`pyproject.toml`, `src/runback/`, `tests/`). Every code path in the spec and step files (`src/...`, `tests/...`, `.gitignore`, etc.) is relative to `runback-app/`, and every `uv` command runs from there.

## One step per session

Each session builds **exactly one step**, and the context is cleared afterwards. Everything the next session needs has to be in the repo, not in this conversation.

**Start of session**
1. Read `PROGRESS.md`. It says which step is next and records decisions and contract changes from earlier steps.
2. Read **only** that step's file in `docs/steps/`. Don't open other step files.
3. Read **only** the `SPEC.md` sections the step file lists. Find them with `rg -n "^## " docs/SPEC.md` and read just those line ranges, not the whole spec.
4. Use earlier steps through their contracts in SPEC §18. Open earlier source files only when the step file names them, or to check a contract you're about to call (read just the signature you need).

**During the session**
- Keep context small: search with `rg`, read targeted line ranges, and never dump large files. For JSON fixtures, use `jq`/`head` instead of reading them whole.
- Run tests quietly: `uv run pytest -q -x` (and the step's own test path while iterating). Look only at the failures.
- Keep to the step's scope. If you spot something outside it, note it in `PROGRESS.md` under "Notes for later" instead of doing it.

**End of session** (required)
1. All checks pass (run in `runback-app/`): `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src/runback/core`.
2. Update `PROGRESS.md`: mark the step done, set "Next step", and record any decisions, deviations, new contract details and known gaps. Keep it short: facts the next session needs, not a diary.
3. If you changed a contract, update SPEC §18 to match.
4. Commit: `step NN: <summary>`.
5. Stop. Don't start the next step.

## Project rules
- `src/runback/core/` must never import `typer` or `rich`, print, or read stdin. User interaction goes through the `Prompter` and `ProgressReporter` protocols.
- The default test run must make no live network calls. Live tests use `@pytest.mark.live` and need `STARTGG_TOKEN`.
- Never log, print, cache or commit the API token.
- Python 3.12+, `uv`, Pydantic v2, full type hints, `mypy --strict` on core.
- Where the spec says **ASSUMPTION**, use that default and keep it configurable.
- Verify GraphQL field names against the live schema; the spec's field names may be wrong. Record what you confirm in `PROGRESS.md`.
