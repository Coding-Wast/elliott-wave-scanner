"""ZigZag pivots as the basis of the wave count.

The threshold is a multiple of the ATR instead of a fixed percentage, so the same setting works for the calm Dow
and for volatile crypto.

Every pivot remembers `confirmed_at`, the day it was first established. The backtest may only use a pivot from that
day on, otherwise it would look into the future.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

ATR_PERIOD = 14
DEFAULT_ATR_FACTOR = 5.0


@dataclass(frozen=True)
class Pivot:
    date: pd.Timestamp
    price: float
    kind: str  # "high" or "low"
    confirmed_at: pd.Timestamp | None  # None: provisional, the extreme can still move


def atr(bars: pd.DataFrame, period: int = ATR_PERIOD) -> pd.Series:
    previous = bars["close"].shift()
    true_range = pd.concat(
        [bars["high"] - bars["low"], (bars["high"] - previous).abs(), (bars["low"] - previous).abs()],
        axis=1,
    ).max(axis=1)
    return true_range.ewm(alpha=1 / period, adjust=False).mean()


def zigzag(bars: pd.DataFrame, atr_factor: float = DEFAULT_ATR_FACTOR) -> list[Pivot]:
    """Finds alternating highs and lows. The last pivot is always provisional."""
    if bars.empty:
        return []
    highs = bars["high"].to_numpy()
    lows = bars["low"].to_numpy()
    thresholds = (atr(bars) * atr_factor).to_numpy()
    dates = bars.index

    pivots: list[Pivot] = []
    direction = 0  # 1 looks for a high, -1 for a low, 0 still undetermined
    high_index = low_index = 0

    for i in range(1, len(bars)):
        if direction == 0:
            if highs[i] > highs[high_index]:
                high_index = i
            if lows[i] < lows[low_index]:
                low_index = i
            rose = highs[high_index] - lows[low_index] >= thresholds[i]
            if rose and low_index < high_index:
                pivots.append(Pivot(dates[low_index], lows[low_index], "low", dates[i]))
                direction = 1
            elif rose and high_index < low_index:
                pivots.append(Pivot(dates[high_index], highs[high_index], "high", dates[i]))
                direction = -1
        elif direction == 1:
            if highs[i] > highs[high_index]:
                high_index = i
            elif highs[high_index] - lows[i] >= thresholds[i]:
                pivots.append(Pivot(dates[high_index], highs[high_index], "high", dates[i]))
                direction = -1
                low_index = i
        else:
            if lows[i] < lows[low_index]:
                low_index = i
            elif highs[i] - lows[low_index] >= thresholds[i]:
                pivots.append(Pivot(dates[low_index], lows[low_index], "low", dates[i]))
                direction = 1
                high_index = i

    if direction == 1:
        pivots.append(Pivot(dates[high_index], highs[high_index], "high", None))
    elif direction == -1:
        pivots.append(Pivot(dates[low_index], lows[low_index], "low", None))
    return pivots


def resample_weekly(bars: pd.DataFrame) -> pd.DataFrame:
    weekly = bars.resample("W-FRI").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    return weekly.dropna(subset=["close"])


def as_frame(pivots: list[Pivot]) -> pd.DataFrame:
    frame = pd.DataFrame(pivots, columns=["date", "price", "kind", "confirmed_at"])
    frame["swing_pct"] = (frame["price"].pct_change() * 100).round(1).replace([np.inf, -np.inf], np.nan)
    return frame
