"""Recomputes the numbers in src/elliott_scanner/timing.py from data/backtest.csv.

The backtest ends trades after twice their horizon, so its holding periods are capped. That is why
this script replays the watchlist long trades with a uniform 500 trading days. As a check the model is fitted up to 2017
and tested from 2018 on how often the duration falls in the band: it should cover the middle half of the cases.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from elliott_scanner import timing
from elliott_scanner.backtest import SPLIT_DATE
from elliott_scanner.store import Store

MAX_BARS = 500
FINISHED = ["target", "stop", "timeout"]
NEVER = 10**6


def first_touch(hits: np.ndarray) -> int:
    return int(np.argmax(hits)) if hits.any() else NEVER


def replay(trades: pd.DataFrame, bars: pd.DataFrame) -> list[dict]:
    """Stop before target if both are touched on the same day, as in the backtest."""
    highs, lows, closes = (bars[name].to_numpy() for name in ("high", "low", "close"))
    rows = []
    for trade in trades.itertuples():
        i = int(bars.index.searchsorted(trade.date, side="right")) - 1
        window = bars.iloc[: i + 1]
        if len(window) <= timing.VOLATILITY_BARS or i + 1 >= len(bars):
            continue
        ahead = slice(i + 1, i + 1 + MAX_BARS)
        to_target = first_touch(highs[ahead] >= closes[i] * (1 + trade.potential))
        to_stop = first_touch(lows[ahead] <= closes[i] * (1 - trade.risk))
        if min(to_target, to_stop) == NEVER and len(highs[ahead]) < MAX_BARS:
            continue
        outcome = "timeout" if min(to_target, to_stop) == NEVER else "stop" if to_stop <= to_target else "target"
        rows.append({
            "date": trade.date,
            "outcome": outcome,
            "bars": to_target + 1,
            "horizon": trade.horizon_days,
            "pace": timing.pace(trade.potential, timing.volatility(window)),
        })
    return rows


def fit(hits: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    design = np.column_stack([np.ones(len(hits)), np.log(hits["horizon"]), np.log(hits["pace"])])
    answer = np.log(hits["bars"].to_numpy())
    model = np.linalg.lstsq(design, answer, rcond=None)[0]
    return model, np.quantile(answer - design @ model, [0.25, 0.75])


def covered(hits: pd.DataFrame, model: np.ndarray, band: np.ndarray) -> float:
    expected = model[0] + model[1] * np.log(hits["horizon"]) + model[2] * np.log(hits["pace"])
    gap = np.log(hits["bars"]) - expected
    return float(gap.between(*band).mean())


def main() -> None:
    frame = pd.read_csv(Path("data/backtest.csv"), dtype={"stage": str}, parse_dates=["date"], low_memory=False)
    chosen = frame[
        (frame["bias"] == "long")
        & (frame["eligible"] == True)  # noqa: E712
        & frame["outcome"].isin(FINISHED)
        & (frame["horizon_days"] > 0)
    ]
    store = Store(Path("data/market.sqlite"))
    rows = [row for symbol, trades in chosen.groupby("symbol") for row in replay(trades, store.load(symbol))]
    store.close()

    trades = pd.DataFrame(rows)
    trades = trades[np.isfinite(trades["pace"]) & (trades["pace"] > 0)]
    hits = trades[trades["outcome"] == "target"]
    early, late = hits[hits["date"] < SPLIT_DATE], hits[hits["date"] >= SPLIT_DATE]
    model, band = fit(early)
    print(f"{len(trades)} trades, {len(hits)} targets")
    print(f"Fitted up to 2017, in the band from 2018: {covered(late, model, band):.1%} of {len(late)}")

    model, band = fit(hits)
    print(f"MODEL = {tuple(round(float(value), 3) for value in model)}")
    print(f"BAND = {tuple(round(float(value), 3) for value in band)}")
    print("Target and stop per horizon:")
    groups = pd.cut(trades["horizon"], [0, *timing.HORIZON_LIMITS, np.inf])
    for group, part in trades.groupby(groups, observed=True):
        print(f"  {group}: {len(part)} trades, target {(part['outcome'] == 'target').mean():.1%}, "
              f"stop {(part['outcome'] == 'stop').mean():.1%}")


if __name__ == "__main__":
    sys.exit(main())
