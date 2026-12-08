"""The versioned SPEC §12 JSON export (the future GUI reads this)."""

import json
from typing import Any

from runback.core.export.rounding import round_points, round_win_rate
from runback.core.models import Leaderboard


def to_json(lb: Leaderboard) -> str:
    """`lb` as indented JSON, numbers rounded for display (see `rounding`)."""
    doc: dict[str, Any] = lb.model_dump(mode="json")
    for tournament in doc["tournaments"]:
        tournament["multiplier"] = round_points(tournament["multiplier"])
    for row in doc["standings"]:
        row["points"] = round_points(row["points"])
        row["win_rate"] = round_win_rate(row["win_rate"])
        for result in row["results"]:
            for key in ("base_points", "multiplier", "points"):
                result[key] = round_points(result[key])
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
