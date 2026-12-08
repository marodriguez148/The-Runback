"""Raw start.gg GraphQL objects -> domain models (SPEC §18.3).

Each parser takes one node as returned by the queries in `queries.py`. Anything that
can't be represented raises `ParseError` with the object's ID in the message.
"""

from datetime import UTC, datetime
from typing import Any

from runback.core.errors import ParseError
from runback.core.models import Event, Player, SetResult, Standing, Tournament

# start.gg `Event.type`: 1 = one participant per entrant (singles), 5 = teams.
SINGLES_EVENT_TYPE = 1

# displayScore start.gg shows for a set decided by a DQ.
DQ_DISPLAY_SCORE = "DQ"
# Game score start.gg reports for the DQ'd side.
DQ_GAME_SCORE = -1


def parse_tournament(raw: dict[str, Any]) -> Tournament:
    tid = _int(raw, "id", "tournament")
    what = f"tournament {tid}"
    start_at = _timestamp(raw.get("startAt"))
    if start_at is None:
        raise ParseError(f"start.gg {what} has no startAt")
    owner = raw.get("owner")
    return Tournament(
        id=tid,
        slug=_str(raw, "slug", what),
        name=_str(raw, "name", what),
        start_at=start_at,
        end_at=_timestamp(raw.get("endAt")),
        owner_id=_optional_int(owner.get("id")) if isinstance(owner, dict) else None,
        city=_optional_str(raw.get("city")),
        state=_optional_str(raw.get("addrState")),
        is_online=raw.get("isOnline"),
        num_attendees=_optional_int(raw.get("numAttendees")),
    )


def parse_event(raw: dict[str, Any], tournament_id: int) -> Event:
    eid = _int(raw, "id", "event")
    what = f"event {eid}"
    videogame = raw.get("videogame")
    if not isinstance(videogame, dict):
        raise ParseError(f"start.gg {what} has no videogame")
    return Event(
        id=eid,
        tournament_id=tournament_id,
        name=_str(raw, "name", what),
        slug=_str(raw, "slug", what),
        videogame_id=_int(videogame, "id", f"{what} videogame"),
        state=_str(raw, "state", what),
        num_entrants=_optional_int(raw.get("numEntrants")) or 0,
        is_singles=is_singles_event(raw),
        start_at=_timestamp(raw.get("startAt")),
    )


def is_singles_event(raw: dict[str, Any]) -> bool:
    """Singles per the event's own fields (SPEC §6).

    A team roster of more than one player means not singles; otherwise `type` decides.
    With neither field set this returns True, and the entrant check (every entrant has
    exactly one participant, see `entrant_player_ids`) is the fallback.
    """
    roster = raw.get("teamRosterSize")
    if isinstance(roster, dict) and (_optional_int(roster.get("maxPlayers")) or 1) > 1:
        return False
    event_type = _optional_int(raw.get("type"))
    if event_type is not None:
        return event_type == SINGLES_EVENT_TYPE
    return True


def entrant_player_ids(entrant: dict[str, Any]) -> list[int]:
    """Player IDs of an entrant's participants, in order. Singles entrants have one."""
    what = f"entrant {entrant.get('id')}"
    participants = entrant.get("participants") or []
    ids: list[int] = []
    for participant in participants:
        player = participant.get("player") if isinstance(participant, dict) else None
        if not isinstance(player, dict):
            raise ParseError(f"start.gg {what} has a participant with no player")
        ids.append(_int(player, "id", f"{what} player"))
    return ids


def parse_standing(raw: dict[str, Any], event_id: int) -> tuple[Standing, Player]:
    entrant = raw.get("entrant")
    if not isinstance(entrant, dict):
        raise ParseError(f"start.gg standing in event {event_id} has no entrant")
    entrant_id = _int(entrant, "id", f"entrant in event {event_id}")
    what = f"entrant {entrant_id} (event {event_id})"
    participant = _only_participant(entrant, what)
    player_raw = participant.get("player")
    if not isinstance(player_raw, dict):
        raise ParseError(f"start.gg {what} has no player")
    player_id = _int(player_raw, "id", f"{what} player")

    # The participant's tag/prefix are what they used at this tournament; the player's
    # are their current ones. Identity (step 09) wants the tag as of each event.
    tag = _optional_str(participant.get("gamerTag")) or _optional_str(player_raw.get("gamerTag"))
    if tag is None:
        raise ParseError(f"start.gg {what} has no gamer tag")
    prefix = _optional_str(participant.get("prefix")) or _optional_str(player_raw.get("prefix"))
    user = participant.get("user")
    user_slug = _optional_str(user.get("slug")) if isinstance(user, dict) else None

    placement = _optional_int(raw.get("placement"))
    if placement is None:
        raise ParseError(f"start.gg standing for {what} has no placement")
    standing = Standing(
        event_id=event_id, entrant_id=entrant_id, player_id=player_id, placement=placement
    )
    player = Player(id=player_id, tag=tag, prefix=prefix, user_slug=user_slug)
    return standing, player


def parse_set(raw: dict[str, Any], event_id: int) -> SetResult:
    raw_id = raw.get("id")
    what = f"set {raw_id} (event {event_id})"
    set_id = _optional_int(raw_id)
    if set_id is None:
        # Unstarted brackets return placeholder sets with IDs like "preview_123_1".
        raise ParseError(f"start.gg {what} has no numeric ID (preview set?)")

    slots = [s for s in raw.get("slots") or [] if isinstance(s, dict)]
    entrants = [s.get("entrant") for s in slots]
    if len(slots) != 2 or not all(isinstance(e, dict) for e in entrants):
        raise ParseError(f"start.gg {what} doesn't have two entrants (bye or placeholder?)")

    player_ids: list[int] = []
    by_entrant: dict[int, int] = {}
    for entrant in entrants:
        assert isinstance(entrant, dict)  # checked above; narrows the type for mypy
        entrant_id = _int(entrant, "id", f"entrant in {what}")
        ids = entrant_player_ids(entrant)
        if len(ids) != 1:
            raise ParseError(
                f"start.gg entrant {entrant_id} in {what} has {len(ids)} players, expected 1"
            )
        player_ids.append(ids[0])
        by_entrant[entrant_id] = ids[0]

    winner_entrant = _optional_int(raw.get("winnerId"))
    winner_player_id: int | None = None
    if winner_entrant is not None:
        if winner_entrant not in by_entrant:
            raise ParseError(f"start.gg {what} winner {winner_entrant} isn't one of its entrants")
        winner_player_id = by_entrant[winner_entrant]

    raw_scores = [_game_score(slot) for slot in slots]
    display_score = _optional_str(raw.get("displayScore"))
    is_dq = (display_score or "").strip().upper() == DQ_DISPLAY_SCORE or any(
        score == DQ_GAME_SCORE for score in raw_scores
    )
    # A negative score is a marker (DQ), not a game count.
    scores = [s if s is not None and s >= 0 else None for s in raw_scores]

    return SetResult(
        id=set_id,
        event_id=event_id,
        completed_at=_timestamp(raw.get("completedAt")),
        round_text=_optional_str(raw.get("fullRoundText")),
        player_a_id=player_ids[0],
        player_b_id=player_ids[1],
        winner_player_id=winner_player_id,
        player_a_score=scores[0],
        player_b_score=scores[1],
        is_dq=is_dq,
        display_score=display_score,
    )


def is_placeholder_set(raw: dict[str, Any]) -> bool:
    """True for sets that aren't real matches: preview sets (non-numeric ID, from
    unstarted brackets) and byes/placeholders (not two entrants). `parse_set` rejects
    these; callers skip them instead."""
    if _optional_int(raw.get("id")) is None:
        return True
    slots = [s for s in raw.get("slots") or [] if isinstance(s, dict)]
    return len(slots) != 2 or not all(isinstance(s.get("entrant"), dict) for s in slots)


def _only_participant(entrant: dict[str, Any], what: str) -> dict[str, Any]:
    participants = [p for p in entrant.get("participants") or [] if isinstance(p, dict)]
    if len(participants) != 1:
        raise ParseError(
            f"start.gg {what} has {len(participants)} participants; "
            "only singles entrants (exactly 1) are supported"
        )
    return participants[0]


def _game_score(slot: dict[str, Any]) -> int | None:
    standing = slot.get("standing")
    stats = standing.get("stats") if isinstance(standing, dict) else None
    score = stats.get("score") if isinstance(stats, dict) else None
    value = score.get("value") if isinstance(score, dict) else None
    return int(value) if isinstance(value, int | float) else None


def _timestamp(value: Any) -> datetime | None:
    """start.gg timestamps are Unix seconds."""
    seconds = _optional_int(value)
    return None if seconds is None else datetime.fromtimestamp(seconds, tz=UTC)


def _int(raw: dict[str, Any], key: str, what: str) -> int:
    value = _optional_int(raw.get(key))
    if value is None:
        raise ParseError(f"start.gg {what} has no valid `{key}` (got {raw.get(key)!r})")
    return value


def _optional_int(value: Any) -> int | None:
    """start.gg sends IDs as ints or numeric strings; anything else counts as missing."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return None


def _str(raw: dict[str, Any], key: str, what: str) -> str:
    value = _optional_str(raw.get(key))
    if value is None:
        raise ParseError(f"start.gg {what} has no `{key}`")
    return value


def _optional_str(value: Any) -> str | None:
    """Strings with only whitespace count as missing (start.gg sends "" for no prefix)."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None
