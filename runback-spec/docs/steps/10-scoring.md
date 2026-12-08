# Step 10 — Scoring + tiebreakers

**Goal:** a deterministic, explainable leaderboard from `EventData`.

**Read:** §9 (all of it), §10 `[scoring]`, §18.1 `EventData`/`EventResult`/`LeaderboardRow`, §18.3 `core/scoring/*` and the `IdentityResolver` signature.

**Depends on:** steps 02 and 09.

## Build
- `core/scoring/points.py`: `multiplier`, `base_points`, `full_dq_player_ids`.
- `core/scoring/tiebreak.py`: a comparator/sort key that applies §9.5 in order.
- `core/scoring/leaderboard.py`: `build_leaderboard`.

## Requirements
- `base_points`: a placement not in the table uses the nearest table entry at or above it (a worse placement) if one exists. Past the last row, it's `participation_points`. (Pin this rule down in tests.)
- `num_entrants` for the multiplier = entrants with standings minus fully DQ'd players.
- Fully DQ'd players get no `EventResult` and no attendance.
- W-L counts only sets with a winner where `is_dq` is false, and maps players through `resolver.canonical`.
- The head-to-head tiebreaker applies only when exactly two players are tied after steps 1–3 and `head_to_head_tiebreak` is true.
- Players still tied share the rank: both get `rank = k`, `rank_display = "T-k"`, the next rank is `k + group size`, and they're ordered by tag for stable output.
- Full precision internally; no rounding in core.

## Tests (table-driven, using factories)
Multiplier at 4/16/36/64/200 entrants and the clamps; points for each table row, the gaps and participation; DQ exclusion from points, entrants and W-L; aliases merge results; each tiebreaker on its own; a three-way tie skips head-to-head; shared ranks and the next rank; a worked example of 3 events × 6 players with hand-calculated expected totals written in the test.

## Done when
Every scoring test passes and the worked example matches.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 11), SPEC §18 updated if a contract changed, commit `step 10-scoring: ...`, then stop.
