# Step 15 — Head-to-head stats: CLI + output (future feature)

**Goal:** the `runback h2h` command.

**Read:** §19.1 and §19.4, the `run_h2h` signature, §11 (exit codes and global flags only).

**Depends on:** step 14.

## Build
- `runback h2h SERIES PLAYER_A PLAYER_B` with the period flags, `--top-rank`, `--format table|json`, `--output` and `--no-input`.
- `cli/render.py`: two player summary panels side by side (record, win rate, rank/points, best placements with tournament names and dates, notable wins with opponent rank), a head-to-head line (for example `PlayerA 5 – 3 PlayerB (62.5% / 37.5%)`, with game totals and DQ count), and the set history table.
- JSON: `HeadToHead.model_dump_json(indent=2)`.
- Add an h2h section to the README.

## Tests
`CliRunner`: happy path (table + JSON golden file), ambiguous tag with `--no-input` → exit code 1 listing the IDs, players who've never played, an unknown player.

## Done when
`runback h2h` works end to end against fixtures and the README documents it.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to none — project complete; update the README), SPEC §18 updated if a contract changed, commit `step 15-h2h-cli: ...`, then stop.
