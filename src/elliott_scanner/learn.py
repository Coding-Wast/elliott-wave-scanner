"""Learning loop: learns the score weights once a month and runs the result as a new version in shadow mode.

The reference from config/params.yaml stays fixed and drives Telegram and the dashboard. Every learned version starts
from the reference again so that errors do not build up month after month, and every one is kept, even if it misses
the bar: the live check freezes its as-of dates too, and `elliott backtest --params-version` recalculates it later.

Weights only change the score, never the count. So the counts per as-of date are collected once and every weighting
is only re-scored. The learning target is the t value against dip buying on the long watchlist.

The bar is measured walk-forward: learning uses only trades that had ended before the cut, measurement the time after.
"""

import logging
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import backtest, scan
from .config import Asset
from .store import Store

log = logging.getLogger(__name__)

FOLDS = ("2011-01-01", "2014-01-01", "2017-01-01", "2020-01-01", "2023-01-01", "2100-01-01")
STEPS = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0)
PASSES = 2
FIT_MIN_TRADES = 300  # below this the search learns lucky hits of a small selection
MIN_T = 2.0
# Monthly means against dip buying scatter by 9 percentage points. 60 months show an edge from about 2.4 points.
WALK_MIN_TRADES = 1000
WALK_MIN_MONTHS = 60
# Live there are about 20 to 40 trades a month. After 12 months only an edge of about 5 points passes t of 2.
LIVE_MIN_TRADES = 300
LIVE_MIN_MONTHS = 12
NO_TRADE = (np.nan, np.datetime64("NaT", "ns"))


@dataclass(frozen=True)
class Cases:
    """All counts of all as-of dates, grouped by date and in the order of the reference."""

    values: np.ndarray  # components of the score, missing ones as 0
    present: np.ndarray  # 1 where a component exists
    group: np.ndarray  # number of the as-of date per count
    days: np.ndarray  # date per as-of date
    edge: np.ndarray  # return minus dip placebo, NaN if the count yields no scored trade
    exits: np.ndarray  # end of the trade

    def period(self, start: str, end: str) -> "Cases":
        day = self.days[self.group]
        rows = (day >= np.datetime64(start)) & (day < np.datetime64(end))
        kept, group = np.unique(self.group[rows], return_inverse=True)
        return Cases(self.values[rows], self.present[rows], group, self.days[kept], self.edge[rows], self.exits[rows])

    def known_at(self, cut: str) -> "Cases":
        """What was known at the cut: earlier as-of dates, trades only if they had already ended."""
        chosen = self.period("1900-01-01", cut)
        edge = np.where(chosen.exits < np.datetime64(cut), chosen.edge, np.nan)
        return Cases(chosen.values, chosen.present, chosen.group, chosen.days, edge, chosen.exits)


def closed_trade(market: backtest.Market, bars: pd.DataFrame, i: int, setup: scan.Setup) -> tuple:
    max_bars = backtest.hold_bars(setup.count.horizon_days)
    row = market.trade(i, setup.target, setup.count.invalidation, max_bars, 1)
    if row["outcome"] == "open" or np.isnan(row.get("matched_ret", np.nan)):
        return NO_TRADE
    return row["ret"] - row["matched_ret"], bars.index[i + int(row["held"])].to_datetime64()


def collect_symbol(asset: Asset, bars: pd.DataFrame, params: dict, start: str, step: int) -> dict:
    names = list(params["weights"])
    # Only the score still decides about the list, everything else is fixed with the count.
    without_score = {**params, "ranking": {**params["ranking"], "min_score": 0}}
    first = max(int(bars.index.searchsorted(pd.Timestamp(start))), params["min_bars"])
    market = backtest.Market(bars, first, np.random.default_rng(zlib.crc32(asset.symbol.encode())))
    values, sizes, days, edges, exits = [], [], [], [], []
    for i in range(first, len(bars) - 1, step):
        setups = scan.find_setups(bars.iloc[: i + 1], params)
        if setups:
            days.append(bars.index[i].to_datetime64())
            sizes.append(len(setups))
        for setup in setups:
            values.append([setup.count.components.get(name, np.nan) for name in names])
            edge, end = closed_trade(market, bars, i, setup) if scan.is_eligible(setup, without_score) else NO_TRADE
            edges.append(edge)
            exits.append(end)
    return {"values": values, "sizes": sizes, "days": days, "edges": edges, "exits": exits}


def _collect_task(task: tuple) -> dict | None:
    asset, path, params, start, step = task
    store = Store(path)
    bars = store.load(asset.symbol)
    store.close()
    return collect_symbol(asset, bars, params, start, step) if len(bars) > params["min_bars"] else None


def merge(parts: list[dict]) -> Cases:
    values = np.array([row for part in parts for row in part["values"]], dtype=np.float32)
    sizes = np.array([size for part in parts for size in part["sizes"]])
    return Cases(
        np.nan_to_num(values),
        (~np.isnan(values)).astype(np.float32),
        np.repeat(np.arange(len(sizes)), sizes),
        np.array([day for part in parts for day in part["days"]], dtype="datetime64[ns]"),
        np.array([edge for part in parts for edge in part["edges"]]),
        np.array([day for part in parts for day in part["exits"]], dtype="datetime64[ns]"),
    )


def collect(assets: list[Asset], path: Path, params: dict, workers: int, start: str, step: int) -> Cases:
    tasks = [(asset, path, params, start, step) for asset in assets]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        parts = [future.result() for future in as_completed([pool.submit(_collect_task, task) for task in tasks])]
    return merge([part for part in parts if part and part["sizes"]])


def picks(cases: Cases, weights: np.ndarray, params: dict) -> pd.Series:
    """Plays one weighting: the best count per as-of date, of those the ones on the list. Result: edge per trade."""
    prior = params["evidence_prior"]
    vector = weights.astype(np.float32)
    scores = np.round(100 * (cases.values @ vector + prior * 0.5) / (cases.present @ vector + prior), 1)
    best = np.full(len(cases.days), -np.inf, dtype=scores.dtype)
    np.maximum.at(best, cases.group, scores)
    top = np.flatnonzero(scores == best[cases.group])
    first = top[np.r_[True, cases.group[top][1:] != cases.group[top][:-1]]]  # on a tie the first count wins
    chosen = first[~np.isnan(cases.edge[first]) & (scores[first] >= params["ranking"]["min_score"])]
    return pd.Series(cases.edge[chosen], index=pd.DatetimeIndex(cases.days[cases.group[chosen]]))


def t_of(edge: pd.Series) -> float:
    return backtest.t_value(edge, edge.index.to_series(index=edge.index))


def fit(cases: Cases, params: dict) -> np.ndarray:
    """Looks for the best level weight by weight. The reference stays if nothing beats it."""

    def goal(weights: np.ndarray) -> float:
        edge = picks(cases, weights, params)
        value = t_of(edge) if len(edge) >= FIT_MIN_TRADES else np.nan
        return -np.inf if np.isnan(value) else value

    current = np.array(list(params["weights"].values()), dtype=float)
    best = goal(current)
    for _ in range(PASSES):
        for position in range(len(current)):
            for step in STEPS:
                trial = current.copy()
                trial[position] = step
                value = goal(trial)
                if value > best:
                    current, best = trial, value
    return current


def compare(learned: pd.Series, reference: pd.Series) -> dict:
    """Compares two series month by month, because trades of one month are correlated."""
    months = learned.groupby(learned.index.to_period("M")).mean()
    base = reference.groupby(reference.index.to_period("M")).mean()
    difference = (months - base).dropna()
    spread = difference.std()
    usable = len(difference) > 1 and spread > 0
    return {
        "trades": len(learned),
        "months": len(months),
        "edge": float(learned.mean()) if len(learned) else None,
        "reference_edge": float(reference.mean()) if len(reference) else None,
        "better": float(difference.mean()) if usable else None,
        "t": float(difference.mean() / spread * len(difference) ** 0.5) if usable else None,
    }


def clears(result: dict, min_trades: int, min_months: int) -> bool:
    enough = result["trades"] >= min_trades and result["months"] >= min_months
    return enough and result["t"] is not None and result["better"] > 0 and result["t"] >= MIN_T


def walk_forward(cases: Cases, params: dict) -> dict:
    reference = np.array(list(params["weights"].values()), dtype=float)
    learned, base = [], []
    for cut, end in zip(FOLDS, FOLDS[1:]):
        unseen = cases.period(cut, end)
        learned.append(picks(unseen, fit(cases.known_at(cut), params), params))
        base.append(picks(unseen, reference, params))
    result = compare(pd.concat(learned), pd.concat(base))
    return {**result, "passed": clears(result, WALK_MIN_TRADES, WALK_MIN_MONTHS)}


def calibrate(cases: Cases, params: dict) -> tuple[dict, dict]:
    weights = dict(zip(params["weights"], fit(cases, params).tolist()))
    return weights, walk_forward(cases, params)


def is_due(versions: list[dict], day: date) -> bool:
    return not any(version["created"].startswith(f"{day:%Y-%m}") for version in versions)


def run(assets: list[Asset], path: Path, params: dict, workers: int, start: str = "2005-01-01", step: int = 20) -> dict:
    weights, report = calibrate(collect(assets, path, params, workers, start, step), params)
    store = Store(path)
    try:
        version = max([params["version"], *(row["version"] for row in store.load_versions())]) + 1
        row = {
            "version": version,
            "created": datetime.now().isoformat(timespec="seconds"),
            "reference": params["version"],
            "weights": weights,
            "report": report,
        }
        store.save_version(row)
    finally:
        store.close()
    return row


def as_params(params: dict, row: dict) -> dict:
    return {**params, "version": row["version"], "weights": row["weights"]}


def shadow_params(store: Store, params: dict) -> list[dict]:
    return [as_params(params, row) for row in store.load_versions()]
