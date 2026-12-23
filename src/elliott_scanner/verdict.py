"""Long-term verdict per market: long or short only if trend and weekly count agree, otherwise wait.

Both are computed on the close of the last completed week so that the verdict does not swing daily. The current close is
shown next to it. No edge is proven, see docs/backtest.md.
"""

from dataclasses import dataclass

import pandas as pd

from . import paper, scan
from .config import Asset

SYMBOLS = ("^GSPC", "^NDX", "^DJI", "^GDAXI", "^HSI", "BTC/USDT", "ETH/USDT")
LABELS = {"long": "Long", "short": "Short (defensive)", "wait": "Wait"}
FRIDAY = 4
# verdict, cases, mean and median after 250 trading days, five indices, from scripts/outlook_history.py, 2026-12-15
HISTORY = (("long", 534, 0.132, 0.142), ("wait", 1233, 0.096, 0.115), ("short", 88, 0.126, 0.180))
HISTORY_NOTE = (
    "Five indices, monthly from 1995, change after 250 trading days. Across all cases the average was +10.8%. The cases "
    "overlap and the indices move alike, so no edge is proven. After \"Short\" the indices still rose on average: the "
    "verdict therefore only means not to open new longs. There are too few cases for crypto."
)


@dataclass(frozen=True)
class Verdict:
    symbol: str
    name: str
    as_of: pd.Timestamp  # last candle of the completed week, basis of the verdict
    close: float  # current close
    close_day: pd.Timestamp
    verdict: str  # key of LABELS
    trend: str | None  # "long", "short", "mixed", None if the history is too short
    average: float | None
    year_ago: float | None
    flip: float | None  # from here on the trend agrees with the wave
    primary: scan.Setup | None
    alternative: scan.Setup | None
    broken: bool  # the current close is already beyond the invalidation


def full_weeks(bars: pd.DataFrame) -> pd.DataFrame:
    """If Friday is a holiday, the week counts as completed once a later candle exists."""
    last = bars.index[-1]
    friday = last - pd.Timedelta(days=(last.weekday() - FRIDAY) % 7)
    return bars[bars.index <= friday]


def weekly_params(params: dict) -> dict:
    return {**params, "degrees": [degree for degree in params["degrees"] if degree["timeframe"] == "1w"]}


def decide(trend: str | None, bias: str | None) -> str:
    return trend if trend in ("long", "short") and trend == bias else "wait"


def flip_level(bias: str | None, average: float, year_ago: float) -> float | None:
    if bias == "long":
        return max(average, year_ago)
    return min(average, year_ago) if bias == "short" else None


def is_broken(setup: scan.Setup | None, close: float) -> bool:
    if setup is None or setup.count.bias == "neutral":
        return False
    sign = 1 if setup.count.bias == "long" else -1
    return sign * (close - setup.count.invalidation) <= 0


def judge(asset: Asset, bars: pd.DataFrame, params: dict) -> Verdict | None:
    if bars.empty:
        return None
    weeks = full_weeks(bars)
    if weeks.empty:
        return None
    reading = paper.reading(asset, weeks)
    analysis = scan.analyze(asset.symbol, weeks, weekly_params(params))
    primary = analysis.primary if analysis else None
    bias = primary.count.bias if primary else None
    trend = average = year_ago = flip = None
    if reading is not None:
        trend = reading.trend or "mixed"
        closes = weeks["close"]
        average = float(closes.iloc[-paper.TREND_BARS:].mean())
        year_ago = float(closes.asof(closes.index[-1] - pd.DateOffset(months=12)))
        flip = flip_level(bias, average, year_ago)
    close = float(bars["close"].iloc[-1])
    return Verdict(
        asset.symbol, asset.name, weeks.index[-1], close, bars.index[-1], decide(trend, bias), trend, average, year_ago, flip,
        primary, analysis.alternative if analysis else None, is_broken(primary, close),
    )
