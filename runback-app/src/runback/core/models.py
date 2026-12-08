"""Domain models (SPEC §18.1). Step 01 adds only `Period`; step 02 adds the rest."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict


class Period(BaseModel):
    """An inclusive date range, read in a local timezone."""

    model_config = ConfigDict(frozen=True)

    start: date  # inclusive, local to `timezone`
    end: date  # inclusive
    timezone: str

    def contains(self, ts: datetime) -> bool:
        """True if `ts` (timezone-aware, normally UTC) falls on a local date in the range."""
        if ts.tzinfo is None or ts.utcoffset() is None:
            raise ValueError("Period.contains needs a timezone-aware datetime")
        local_day = ts.astimezone(ZoneInfo(self.timezone)).date()
        return self.start <= local_day <= self.end
