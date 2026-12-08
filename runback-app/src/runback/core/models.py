"""Domain models (SPEC §18.1)."""

from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    field_serializer,
    field_validator,
)


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


# All model timestamps are timezone-aware UTC (SPEC §18). `AwareDatetime` rejects naive
# values; aware values in other zones are normalised to UTC.
UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class Period(_Frozen):
    """An inclusive date range, read in a local timezone."""

    start: date  # inclusive, local to `timezone`
    end: date  # inclusive
    timezone: str

    def contains(self, ts: datetime) -> bool:
        """True if `ts` (timezone-aware, normally UTC) falls on a local date in the range."""
        if ts.tzinfo is None or ts.utcoffset() is None:
            raise ValueError("Period.contains needs a timezone-aware datetime")
        local_day = ts.astimezone(ZoneInfo(self.timezone)).date()
        return self.start <= local_day <= self.end


class Tournament(_Frozen):
    id: int
    slug: str
    name: str
    start_at: UtcDatetime
    end_at: UtcDatetime | None
    owner_id: int | None
    city: str | None
    state: str | None
    is_online: bool | None
    num_attendees: int | None


class Event(_Frozen):
    id: int
    tournament_id: int
    name: str
    slug: str
    videogame_id: int
    state: str  # "COMPLETED", "ACTIVE", "CREATED", ...
    num_entrants: int
    is_singles: bool
    start_at: UtcDatetime | None


class Player(_Frozen):
    id: int
    tag: str
    prefix: str | None
    user_slug: str | None  # None => guest/unlinked

    @property
    def is_guest(self) -> bool:
        return self.user_slug is None


class Standing(_Frozen):
    event_id: int
    entrant_id: int
    player_id: int
    placement: int


class SetResult(_Frozen):
    id: int
    event_id: int
    completed_at: UtcDatetime | None
    round_text: str | None  # e.g. "Winners Semi-Final"
    player_a_id: int
    player_b_id: int
    winner_player_id: int | None  # None => unfinished/no result
    player_a_score: int | None
    player_b_score: int | None
    is_dq: bool
    display_score: str | None

    def loser_player_id(self) -> int | None:
        """The other player in the set, or None when the set has no winner."""
        if self.winner_player_id is None:
            return None
        if self.winner_player_id == self.player_a_id:
            return self.player_b_id
        if self.winner_player_id == self.player_b_id:
            return self.player_a_id
        raise ValueError(
            f"set {self.id}: winner {self.winner_player_id} is neither "
            f"{self.player_a_id} nor {self.player_b_id}"
        )


class EventData(_Frozen):
    """Everything scoring needs for one event."""

    tournament: Tournament
    event: Event
    standings: list[Standing]
    sets: list[SetResult]
    players: dict[int, Player]


class Candidate(_Frozen):
    tournament: Tournament
    confidence: int  # 0-100
    reasons: list[str]
    status: Literal["include", "uncertain", "exclude"]


class DiscoveryResult(_Frozen):
    included: list[Candidate]
    excluded: list[Candidate]
    needs_review: list[Candidate]


class EventResult(_Frozen):
    """One player's result at one event."""

    event_id: int
    tournament_slug: str
    tournament_name: str
    date: date
    placement: int
    num_entrants: int
    base_points: float
    multiplier: float
    points: float


class LeaderboardRow(_Frozen):
    rank: int
    rank_display: str  # "5" or "T-5"
    player_id: int
    tag: str
    points: float
    events: int
    best_placement: int
    sets_won: int
    sets_lost: int
    win_rate: float | None
    results: list[EventResult]


class IncludedTournament(_Frozen):
    id: int
    slug: str
    name: str
    start_at: UtcDatetime
    event_id: int
    num_entrants: int
    multiplier: float
    confidence: int
    reasons: list[str]


class Leaderboard(_Frozen):
    """Serializes to the SPEC §12 JSON."""

    schema_version: int = 1
    generated_at: UtcDatetime
    series: str
    period: Period
    scoring_config: dict[str, Any]
    tournaments: list[IncludedTournament]
    excluded: list[dict[str, str]]
    needs_review: list[dict[str, str]]
    standings: list[LeaderboardRow]

    # §12 writes the period as {"from", "to", "timezone"}; `Period` itself uses start/end.
    @field_serializer("period")
    def _serialize_period(self, period: Period) -> dict[str, str]:
        return {
            "from": period.start.isoformat(),
            "to": period.end.isoformat(),
            "timezone": period.timezone,
        }

    @field_validator("period", mode="before")
    @classmethod
    def _parse_period(cls, value: Any) -> Any:
        if isinstance(value, dict) and ("from" in value or "to" in value):
            return {
                "start": value.get("from"),
                "end": value.get("to"),
                "timezone": value.get("timezone"),
            }
        return value
