# Step 14 — Head-to-head stats: core (future feature)

**Goal:** `build_h2h()` per SPEC §19.

**Read:** §19 (all of it), §18.1 `EventData`/`SetResult`/`EventResult`/`LeaderboardRow`, and the signatures of `load_event_data`, `build_leaderboard` and `IdentityResolver`.

**Depends on:** v1 complete (steps 01–13).

## Build
- `core/h2h.py`: the models from §19.3 and `build_h2h`.
- Add `notable_top_n` (default 10) to `ScoringConfig` or a new `[h2h]` config table, and update §10/§18.
- Add `run_h2h(cfg, series, period, a_query, b_query, data, repo, prompter, progress, top_rank) -> HeadToHead` in `core/service.py`. It reuses `load_event_data` and `build_leaderboard`, and resolves players with `find_players` + `Prompter.choose_player` (no prompter and an ambiguous match → raise `RunbackError` listing the candidate IDs).

## Requirements (§19.2)
- Overall record = the player's `LeaderboardRow` W-L; a player who isn't on the leaderboard gets zeros and `leaderboard_rank=None`.
- Best placements: top 3 `EventResult`s by placement, then larger bracket, then most recent.
- Notable wins: non-DQ set wins over opponents whose leaderboard rank ≤ `top_rank`; one per opponent (most recent); order by opponent rank, then most recent; up to 3. Never count the player themself.
- Head-to-head: sets where both canonical IDs took part; W-L excluding DQs; `dq_sets` counted separately; game totals from the scores when every counted set has them, otherwise `None`; the set list newest first.
- The same player given twice → `RunbackError`.
- Aliases apply everywhere.

## Tests (factories)
A rivalry with a known record; DQ sets excluded but counted; no shared sets; notable wins capped at 3 and one per opponent; an opponent just outside `top_rank` left out; best-placement tiebreaks; aliases merging sets; the same player twice; an ambiguous tag with and without a prompter.

## Done when
`build_h2h` and `run_h2h` are fully tested against §19.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 15), SPEC §18 updated if a contract changed, commit `step 14-h2h-core: ...`, then stop.
