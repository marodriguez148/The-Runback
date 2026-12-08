"""Rounding for exported numbers. Scoring keeps full precision; only exports round."""

POINTS_DECIMALS = 2
# win_rate is a fraction, so 4 places keep two decimals of the percentage (66.67%).
WIN_RATE_DECIMALS = 4


def round_points(value: float) -> float:
    """Points, base points and multipliers."""
    return round(value, POINTS_DECIMALS)


def round_win_rate(value: float | None) -> float | None:
    return None if value is None else round(value, WIN_RATE_DECIMALS)
