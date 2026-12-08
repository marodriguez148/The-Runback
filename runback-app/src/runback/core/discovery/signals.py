"""The scored discovery signals (SPEC §5.1, ranks 4-8).

Each signal returns `(points, reason)`. `reason` is a short human-readable phrase shown in
the CLI and saved in the JSON output, or `None` when the signal has nothing to say. A
signal can carry a reason with 0 points (for example a location mismatch), so the user
sees why a candidate didn't score higher.

Ranks 1-3 (exclude/include slugs, saved decisions) aren't scored; they set the status
directly in `matcher.py`.
"""

import re
from collections.abc import Iterable

from runback.core.config import DiscoveryWeights, SeriesConfig
from runback.core.models import Event, Tournament

Signal = tuple[int, str | None]

NO_SIGNAL: Signal = (0, None)

# How a candidate was found (`sources` in `score_candidate`).
SOURCE_SEARCH = "search"
SOURCE_OWNER = "owner"
SOURCE_LEAGUE = "league"
SOURCE_INCLUDE = "include"


def league_signal(sources: Iterable[str], series: SeriesConfig, w: DiscoveryWeights) -> Signal:
    """Found through the configured start.gg League."""
    if series.league_slug and SOURCE_LEAGUE in sources:
        return w.league, f"in league {series.league_slug}"
    return NO_SIGNAL


def owner_signal(t: Tournament, series: SeriesConfig, w: DiscoveryWeights) -> Signal:
    """Created by one of the configured organizer accounts (checked on the tournament, not
    on how it was found)."""
    if t.owner_id is not None and t.owner_id in series.owner_ids:
        return w.owner, f"owner match (id {t.owner_id})"
    return NO_SIGNAL


def name_regex_signal(t: Tournament, series: SeriesConfig, w: DiscoveryWeights) -> Signal:
    """`name_regex` matches the tournament name (`re.search`, so anchor it with `^` if
    needed; add `(?i)` for case-insensitive)."""
    if series.name_regex is not None and re.search(series.name_regex, t.name):
        return w.name_regex, "name regex matched"
    return NO_SIGNAL


def keyword_signal(sources: Iterable[str], has_identity: bool, w: DiscoveryWeights) -> Signal:
    """Found only by the fuzzy name search: weak, so it scores only when no stronger
    identity signal (league, owner, name regex) did."""
    if SOURCE_SEARCH in sources and not has_identity:
        return w.keyword_only, "name search only"
    return NO_SIGNAL


def location_signal(t: Tournament, series: SeriesConfig, w: DiscoveryWeights) -> Signal:
    """The venue matches `expected_location`.

    Only the configured fields that the tournament also has are compared (case- and
    space-insensitive). All of them must match; with none to compare there's no signal.
    """
    expected = series.expected_location
    if expected is None:
        return NO_SIGNAL
    pairs = [
        (want, have)
        for want, have in ((expected.city, t.city), (expected.state, t.state))
        if want is not None and have is not None
    ]
    if not pairs:
        return NO_SIGNAL
    where = ", ".join(have.strip() for _, have in pairs)
    if all(_same(want, have) for want, have in pairs):
        return w.location, f"location match ({where})"
    return 0, f"location mismatch ({where})"


def online_signal(t: Tournament, series: SeriesConfig, w: DiscoveryWeights) -> Signal:
    """The tournament's online flag contradicts the configured `online`.

    ASSUMPTION: there's no separate weight for this, so a mismatch costs the `location`
    weight (both are venue checks) and a match adds nothing.
    """
    if series.online is None or t.is_online is None or t.is_online == series.online:
        return NO_SIGNAL
    expected, actual = ("online", "offline") if series.online else ("offline", "online")
    return -w.location, f"expected {expected}, tournament is {actual}"


def game_signal(events: list[Event], series: SeriesConfig, w: DiscoveryWeights) -> Signal:
    """The tournament has an event for the series' game (wrong game → large penalty)."""
    if not events:
        return 0, "no events listed"
    if any(e.videogame_id == series.videogame_id for e in events):
        return w.game_present, f"has an event for game {series.videogame_id}"
    return w.wrong_game, f"no event for game {series.videogame_id}"


def _same(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()
