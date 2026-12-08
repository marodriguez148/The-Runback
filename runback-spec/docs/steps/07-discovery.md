# Step 07 — Series discovery

**Goal:** find the series' tournaments with ranked, combined signals and confidence.

**Read:** §5 (all of it), §10 (only the `[series.*]` and `[discovery]` keys), §18.1 `Candidate`/`DiscoveryResult`, §18.2 `Prompter`, §18.3 `core/discovery/matcher.py` (and the `DataService`/`Repository` signatures).

**Depends on:** step 06.

## Build
- `core/discovery/signals.py`: one small function or class per signal in §5.1. Each returns `(points, reason | None)`.
- `core/discovery/matcher.py`: `score_candidate` and `discover`.

## Requirements
- Precedence: exclude slug > include slug > saved decision > score. Include/exclude/saved decisions set the status directly and add a reason such as `"included by config"`.
- Gathering (§5.2): run every `search_terms` entry, every `owner_ids` entry, the league (if set) and the include slugs; remove duplicates by ID; restrict to the period.
- `sources` passed to `score_candidate` says how a candidate was found (`"search"`, `"owner"`, `"league"`, `"include"`); scoring uses this together with checks on the tournament itself (the owner ID actually matches, the regex matches, location, the game is present).
- Clamp to 0–100; thresholds come from the config.
- Uncertain + `prompter` → call `confirm_candidate`; accept/reject are saved with `repo.save_decision`; skip goes to `needs_review` and isn't saved. Uncertain with no prompter → `needs_review`.
- Sort the results by `start_at`.

## Tests (factories + a stub DataService or the real one on an in-memory repo + `ScriptedPrompter`)
Each signal alone; combined scores at and around both thresholds; wrong game → excluded; exclude beats include; saved decisions short-circuit the prompt; accept/reject are saved and skip isn't; no-input behaviour; duplicates removed when found through several sources; reasons are human-readable.

## Done when
All the discovery tests from §14 pass.

## Out of scope
Choosing the event inside a tournament (step 08); CLI prompts (step 12).

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 08), SPEC §18 updated if a contract changed, commit `step 07-discovery: ...`, then stop.
