# Step 01 — Scaffold + config

**Goal:** a working uv project with tooling, config loading/validation, period resolution and `runback init`.

**Read (spec sections only):** §3 (stack, layout), §7 (time period), §10 (config file), §18.1 `Period` + config models, §18.3 `core/config.py` and `core/errors.py`.

**Depends on:** nothing.

## Build
- `pyproject.toml` (uv, src layout, package `runback`, console script `runback = runback.cli.app:app`), with dependencies from §3 and dev dependencies `pytest`, `pytest-cov`, `respx`, `ruff`, `mypy`.
- ruff, mypy (strict for `src/runback/core`) and pytest config (register the `live` marker; exclude it by default).
- The empty package tree from §3, each folder with an `__init__.py`.
- `core/errors.py`, `core/config.py` (Pydantic config models, `load_config`, `resolve_period`, `write_template`).
- `core/models.py`: only `Period` for now (step 02 adds the rest).
- `cli/app.py`: a Typer app with just `runback init [--path]`; it refuses to overwrite unless `--force` is passed.
- `.gitignore` (include `.env`, caches), `.env.example` with `STARTGG_TOKEN=`.

## Requirements
- Config errors raise `ConfigError` naming the key/table (and the line where you can).
- Integer keys in `[scoring.points]` and `[aliases]` come in as strings from TOML; convert and validate them.
- `resolve_period`: `--season` and `--from/--to` can't be used together; `from` must be ≤ `to`; an unknown season gives an error listing the valid ones; with nothing given, the default is Jan 1 of the current year → `today`.
- `Period.contains(ts)` converts the UTC timestamp to `timezone`, and both ends are inclusive.

## Tests
- Valid template round-trip (`write_template` → `load_config`).
- Each validation error: missing series, bad regex, bad thresholds (uncertain ≥ auto), non-numeric point keys, bad timezone.
- `resolve_period` for every branch; `Period.contains` at 23:59 and 00:00 local on both boundaries, including a DST change date.
- CLI: `runback init` creates the file, refuses to overwrite, and overwrites with `--force`.

## Done when
`uv run runback init` writes a template that `load_config` accepts, and every check passes.

## Out of scope
Every other CLI command, the API and the cache.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 02), SPEC §18 updated if a contract changed, commit `step 01-scaffold-config: ...`, then stop.
