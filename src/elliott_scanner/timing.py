"""Rough time span to the target for long candidates of the watchlist.

The span only applies if the target is reached and covers the middle half of the cases. It is based on the wave
duration, the distance to the target and the volatility of the asset. The numbers come from scripts/fit_timing.py,
the derivation is in docs/backtest.md. The span is display only, it changes neither count nor filter.
"""

from dataclasses import dataclass
from math import exp, log

import numpy as np
import pandas as pd

from . import scan

VOLATILITY_BARS = 60
BARS_PER_MONTH = 21
MODEL = (1.068, 0.189, 0.515)  # base value and exponents for wave duration and pace, all in logarithms
BAND = (-0.431, 0.509)  # distance of the middle half from the estimate
HORIZON_LIMITS = (72, 148, 330)  # calendar days, separates the groups in OUTCOMES
OUTCOMES = ((0.421, 0.561), (0.428, 0.528), (0.422, 0.456), (0.283, 0.466))  # share of target and stop per group


@dataclass(frozen=True)
class Estimate:
    months: tuple[int, int]
    target: float
    stop: float


def volatility(bars: pd.DataFrame) -> float:
    returns = np.log(bars["close"].iloc[-VOLATILITY_BARS - 1 :]).diff().dropna()
    return float(returns.std())


def pace(potential: float, daily: float) -> float:
    """Trading days a price with this volatility needs on average to cover the distance to the target."""
    return (log(1 + potential) / daily) ** 2 if daily > 0 else float("inf")


def to_months(bars: float) -> int:
    return max(1, round(bars / BARS_PER_MONTH))


def estimate(setup: scan.Setup, bars: pd.DataFrame, params: dict) -> Estimate | None:
    """Only the long watchlist has been measured, there is no figure for anything else."""
    if not scan.is_eligible(setup, params, "long") or setup.count.horizon_days <= 0:
        return None
    speed = pace(setup.potential, volatility(bars))
    if not 0 < speed < float("inf"):
        return None
    base, by_horizon, by_pace = MODEL
    middle = base + by_horizon * log(setup.count.horizon_days) + by_pace * log(speed)
    target, stop = OUTCOMES[int(np.searchsorted(HORIZON_LIMITS, setup.count.horizon_days))]
    return Estimate((to_months(exp(middle + BAND[0])), to_months(exp(middle + BAND[1]))), target, stop)


def text(found: Estimate | None) -> str | None:
    if found is None:
        return None
    first, last = found.months
    span = f"usually about {first} month{'s' if first > 1 else ''}" if first == last else f"usually in {first} to {last} months"
    return (
        f"If the target is reached, {span}. "
        f"So far target in {found.target * 100:.0f}%, stop in {found.stop * 100:.0f}% of cases."
    )


def short_text(found: Estimate | None) -> str:
    if found is None:
        return "-"
    first, last = found.months
    return f"{first} mo." if first == last else f"{first}-{last} mo."
