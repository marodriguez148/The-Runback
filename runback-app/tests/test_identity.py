"""Player identity: alias mapping and validation, display tags, duplicates, player lookup."""

from datetime import UTC, datetime

import pytest

from runback.core.errors import ConfigError
from runback.core.identity import (
    IdentityResolver,
    find_duplicates,
    find_players,
    normalize_tag,
)
from runback.core.models import Player
from tests.factories import make_player


def at(day: int) -> datetime:
    return datetime(2026, 3, day, 19, tzinfo=UTC)


def guest(player_id: int, tag: str) -> Player:
    return make_player(id=player_id, tag=tag, user_slug=None)


# --- canonical ---------------------------------------------------------------


def test_aliases_map_to_canonical_and_unknown_ids_to_themselves() -> None:
    resolver = IdentityResolver({1: [2, 3], 10: [11]})
    assert resolver.canonical(2) == 1
    assert resolver.canonical(3) == 1
    assert resolver.canonical(11) == 10
    assert resolver.canonical(1) == 1
    assert resolver.canonical(999) == 999


def test_no_aliases() -> None:
    assert IdentityResolver({}).canonical(5) == 5


def test_alias_chain_resolves_to_root() -> None:
    resolver = IdentityResolver({1: [2], 2: [3]})
    assert resolver.canonical(3) == 1
    assert resolver.canonical(2) == 1


def test_same_alias_repeated_under_one_canonical_is_fine() -> None:
    assert IdentityResolver({1: [2, 2]}).canonical(2) == 1


def test_id_under_two_canonicals_is_rejected() -> None:
    with pytest.raises(ConfigError, match="player 3 is listed under both 1 and 2"):
        IdentityResolver({1: [3], 2: [3]})


def test_self_alias_is_rejected() -> None:
    with pytest.raises(ConfigError, match="lists itself"):
        IdentityResolver({1: [1]})


@pytest.mark.parametrize(
    "aliases",
    [{1: [2], 2: [1]}, {1: [2], 2: [3], 3: [1]}],
    ids=["two-cycle", "three-cycle"],
)
def test_cycles_are_rejected(aliases: dict[int, list[int]]) -> None:
    with pytest.raises(ConfigError, match="cycle"):
        IdentityResolver(aliases)


# --- display_tag -------------------------------------------------------------


def test_display_tag_is_most_recent_tag() -> None:
    resolver = IdentityResolver({})
    seen = [
        (at(10), make_player(id=1, tag="New")),
        (at(1), make_player(id=1, tag="Old")),
    ]
    assert resolver.display_tag(1, seen) == "New"


def test_display_tag_most_recent_wins_across_aliases() -> None:
    resolver = IdentityResolver({1: [2]})
    seen = [
        (at(1), make_player(id=1, tag="Linked")),
        (at(5), guest(2, "GuestTag")),
        (at(9), make_player(id=3, tag="SomeoneElse")),
    ]
    assert resolver.display_tag(1, seen) == "GuestTag"
    assert resolver.display_tag(2, seen) == "GuestTag"
    assert resolver.display_tag(3, seen) == "SomeoneElse"


def test_display_tag_excludes_prefix() -> None:
    seen = [(at(1), make_player(id=1, tag="Tag", prefix="SPN"))]
    assert IdentityResolver({}).display_tag(1, seen) == "Tag"


def test_display_tag_tie_goes_to_later_entry() -> None:
    seen = [(at(1), make_player(id=1, tag="First")), (at(1), make_player(id=1, tag="Second"))]
    assert IdentityResolver({}).display_tag(1, seen) == "Second"


def test_display_tag_unknown_player_raises() -> None:
    with pytest.raises(ValueError, match="no tag seen for player 7"):
        IdentityResolver({}).display_tag(7, [(at(1), make_player(id=1))])


# --- find_duplicates ---------------------------------------------------------


def test_normalize_tag() -> None:
    assert normalize_tag("  Big   Mike\t ") == "big mike"


def test_duplicates_grouped_by_normalized_tag_with_guests_first() -> None:
    players = [
        make_player(id=1, tag="Big Mike"),
        guest(2, "  big   MIKE "),
        make_player(id=3, tag="Solo"),
        make_player(id=4, tag="Alpha"),
        guest(5, "alpha"),
        make_player(id=6, tag="ALPHA"),
    ]
    groups = find_duplicates(players)
    assert [[p.id for p in g] for g in groups] == [[5, 4, 6], [2, 1]]


def test_duplicates_ignore_repeated_player_objects() -> None:
    players = [make_player(id=1, tag="Same"), make_player(id=1, tag="Same")]
    assert find_duplicates(players) == []


def test_duplicates_skip_groups_already_merged_by_aliases() -> None:
    players = [make_player(id=1, tag="Tag"), guest(2, "tag")]
    assert len(find_duplicates(players)) == 1
    assert find_duplicates(players, resolver=IdentityResolver({1: [2]})) == []


def test_duplicates_keep_group_with_unmerged_member() -> None:
    players = [make_player(id=1, tag="Tag"), guest(2, "tag"), guest(3, "TAG")]
    groups = find_duplicates(players, resolver=IdentityResolver({1: [2]}))
    assert [[p.id for p in g] for g in groups] == [[2, 3, 1]]


# --- find_players ------------------------------------------------------------

PLAYERS = [
    make_player(id=1, tag="Mike"),
    make_player(id=2, tag="Big Mike"),
    make_player(id=3, tag="Mikey"),
    make_player(id=4, tag="Zed"),
]


def ids(players: list[Player]) -> list[int]:
    return [p.id for p in players]


def test_find_players_exact_match_is_case_insensitive() -> None:
    assert ids(find_players("  mIKE ", PLAYERS)) == [1]


def test_find_players_falls_back_to_substring() -> None:
    assert ids(find_players("ike", PLAYERS)) == [1, 2, 3]
    assert ids(find_players("BIG", PLAYERS)) == [2]


def test_find_players_by_id() -> None:
    assert ids(find_players("4", PLAYERS)) == [4]
    assert ids(find_players(" 3 ", PLAYERS)) == [3]


def test_find_players_no_match() -> None:
    assert find_players("nobody", PLAYERS) == []
    assert find_players("99", PLAYERS) == []
    assert find_players("   ", PLAYERS) == []
