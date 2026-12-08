# Step 09 — Player identity

**Goal:** resolve player IDs to canonical identities with display tags; find likely duplicates.

**Read:** §8, §18.3 `core/identity.py`, the `Player` model.

**Depends on:** step 02 only.

## Build
`core/identity.py` per §18.3.

## Requirements
- `canonical`: alias IDs map to their canonical ID; unknown IDs map to themselves. Reject alias cycles or an ID listed under two canonical IDs, raising `ConfigError`.
- `display_tag`: the most recent tag (by event time) across every ID that maps to the canonical one, without the prefix.
- `find_duplicates`: group by a normalized tag (lowercase, trimmed, internal whitespace collapsed); return only groups with more than one distinct canonical ID; put guests first in each group.
- `find_players`: a numeric query matches by ID; otherwise a case-insensitive exact tag match, falling back to case-insensitive substring matches if there's no exact match.

## Tests
Alias mapping; cycle/conflict errors; the most recent tag wins across aliases; duplicate grouping and normalization; `find_players` exact, substring, ID and no match.

## Done when
All identity tests pass.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 10), SPEC §18 updated if a contract changed, commit `step 09-identity: ...`, then stop.
