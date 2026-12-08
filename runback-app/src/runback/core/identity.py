"""Player identity (SPEC §8): alias resolution, display tags, duplicate detection, lookup.

Players are keyed by start.gg player ID. The config's `[aliases]` table
(`canonical_id = [other_ids...]`) merges several IDs into one canonical player.
"""

import re
from collections.abc import Iterable
from datetime import datetime

from runback.core.errors import ConfigError
from runback.core.models import Player

_WHITESPACE_RE = re.compile(r"\s+")


class IdentityResolver:
    """Maps player IDs to canonical IDs using the config's aliases.

    Chains are followed (`A = [B]` and `B = [C]` → C and B both resolve to A).
    An ID listed under two canonical IDs, an ID aliased to itself, or a cycle
    (`A = [B]`, `B = [A]`) raises `ConfigError`.
    """

    def __init__(self, aliases: dict[int, list[int]]):
        parent: dict[int, int] = {}
        for canonical_id, alias_ids in aliases.items():
            for alias_id in alias_ids:
                if alias_id == canonical_id:
                    raise ConfigError(f"[aliases] player {canonical_id} lists itself as an alias")
                previous = parent.get(alias_id)
                if previous is not None and previous != canonical_id:
                    raise ConfigError(
                        f"[aliases] player {alias_id} is listed under both "
                        f"{previous} and {canonical_id}"
                    )
                parent[alias_id] = canonical_id
        self._canonical = {alias_id: _root(alias_id, parent) for alias_id in parent}

    def canonical(self, player_id: int) -> int:
        """The canonical ID for `player_id` (itself when it isn't an alias)."""
        return self._canonical.get(player_id, player_id)

    def display_tag(self, player_id: int, players_by_event: list[tuple[datetime, Player]]) -> str:
        """The most recent tag (by event time) across every ID that maps to the same
        canonical player as `player_id`. `Player.tag` never includes the sponsor prefix.
        On equal times the later entry in the list wins.

        Raises `ValueError` if no entry belongs to that player.
        """
        target = self.canonical(player_id)
        latest: tuple[datetime, Player] | None = None
        for when, player in players_by_event:
            if self.canonical(player.id) != target:
                continue
            if latest is None or when >= latest[0]:
                latest = (when, player)
        if latest is None:
            raise ValueError(f"no tag seen for player {player_id} (canonical {target})")
        return latest[1].tag


def _root(player_id: int, parent: dict[int, int]) -> int:
    seen = [player_id]
    current = player_id
    while current in parent:
        current = parent[current]
        if current in seen:
            cycle = " -> ".join(str(i) for i in [*seen[seen.index(current) :], current])
            raise ConfigError(f"[aliases] cycle: {cycle}")
        seen.append(current)
    return current


def normalize_tag(tag: str) -> str:
    """Lowercase, trim, and collapse internal whitespace, for comparing tags."""
    return _WHITESPACE_RE.sub(" ", tag.strip()).casefold()


def _unique_by_id(players: Iterable[Player]) -> list[Player]:
    """First occurrence of each player ID, in order."""
    seen: dict[int, Player] = {}
    for player in players:
        seen.setdefault(player.id, player)
    return list(seen.values())


def find_duplicates(
    players: list[Player], *, resolver: IdentityResolver | None = None
) -> list[list[Player]]:
    """Groups of players whose normalized tags match but whose canonical IDs differ
    (likely the same person under several IDs). Without a resolver each ID is its own
    canonical ID. Guests come first in each group, then by ID; groups are ordered by tag.
    """
    canonical = resolver.canonical if resolver is not None else (lambda player_id: player_id)
    groups: dict[str, list[Player]] = {}
    for player in _unique_by_id(players):
        groups.setdefault(normalize_tag(player.tag), []).append(player)
    return [
        sorted(group, key=lambda p: (not p.is_guest, p.id))
        for _, group in sorted(groups.items())
        if len({canonical(p.id) for p in group}) > 1
    ]


def find_players(query: str, players: list[Player]) -> list[Player]:
    """Players matching `query`: a numeric query matches by ID; otherwise tags that
    equal the query (after `normalize_tag`), falling back to tags that contain it.
    A blank query matches nothing.
    """
    query = query.strip()
    unique = _unique_by_id(players)
    if query.isascii() and query.isdigit():
        return [p for p in unique if p.id == int(query)]
    needle = normalize_tag(query)
    if not needle:
        return []
    exact = [p for p in unique if normalize_tag(p.tag) == needle]
    if exact:
        return exact
    return [p for p in unique if needle in normalize_tag(p.tag)]
