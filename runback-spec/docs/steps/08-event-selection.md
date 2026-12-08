# Step 08 — Event selection

**Goal:** choose the one singles event for the configured game in each tournament.

**Read:** §6, §18.3 `core/discovery/events.py`, the `Prompter.choose_event` signature.

**Depends on:** step 06 (only the models and `Repository` signatures).

## Build
`core/discovery/events.py` with `eligible_events` and `select_event`.

## Requirements
- Eligible = matching `videogame_id`, `is_singles`, passes `event_name_include`/`event_name_exclude` (case-insensitive), and is in the completed state.
- `select_event`: none eligible → `None`; exactly one → it; more than one → a saved choice if there is one, otherwise `prompter.choose_event` (save the result); no prompter → `None`, and the caller reports it as needs review.
- Return a reason string for skips (for example `"no completed singles event for game"`, `"multiple eligible events"`) so the service can report them. Changing the return type to a small result model is fine; if you do, update §18.

## Tests
Each filter; the include/exclude regexes; an unfinished event skipped; the multiple-event prompt with the choice saved and reused; no-input.

## Done when
Every branch is tested.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 09), SPEC §18 updated if a contract changed, commit `step 08-event-selection: ...`, then stop.
