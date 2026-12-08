# Step 13 — Polish (v1 complete)

**Goal:** ready to ship v1.

**Read:** §14 (testing targets), §16 (open decisions), `PROGRESS.md` "Known gaps".

## Build
- `README.md`: what it does; install with uv; getting a start.gg token and setting `STARTGG_TOKEN`; a walkthrough of writing a series config (how to find the organizer IDs, `videogame_id` and slugs); example commands and output; how discovery confidence works; how scoring works; running tests (including live).
- Fix the known gaps from `PROGRESS.md`, if they're small.
- Push `core/` coverage to ≥ 90% (`uv run pytest --cov=runback.core --cov-report=term-missing`).
- Optional: `.github/workflows/ci.yml` (ruff, mypy, pytest on 3.12).

## Done when
Coverage target met, all checks green, and the README is enough for a new user to produce a leaderboard.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 14 (future feature; confirm with the user before starting)), SPEC §18 updated if a contract changed, commit `step 13-polish: ...`, then stop.
