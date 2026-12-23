"""Scores the wave counts per asset and ranks them by price potential."""

from dataclasses import dataclass, replace

import pandas as pd

from .pivots import resample_weekly, zigzag
from .store import Store
from .waves import Count, find_counts, score


@dataclass(frozen=True)
class Setup:
    count: Count
    timeframe: str
    atr_factor: float
    close: float
    target: float | None
    potential: float | None  # distance to the target as a share of the price
    risk: float | None  # distance to the invalidation as a share of the price

    @property
    def degree(self) -> str:
        return f"{self.timeframe}/{self.atr_factor:g}"

    @property
    def reward_risk(self) -> float | None:
        return self.potential / self.risk if self.potential is not None else None


@dataclass(frozen=True)
class Analysis:
    symbol: str
    as_of: pd.Timestamp
    close: float
    primary: Setup
    alternative: Setup | None


def assess(count: Count, timeframe: str, atr_factor: float, close: float) -> Setup | None:
    """Computes potential and risk. If the price is already beyond the invalidation, the count is dropped."""
    if count.bias == "neutral":
        return Setup(count, timeframe, atr_factor, close, None, None, None)

    sign = 1 if count.bias == "long" else -1
    risk = sign * (close - count.invalidation) / close
    if risk <= 0:
        return None
    ahead = [target for target in sorted(count.targets, key=lambda t: sign * t) if sign * (target - close) > 0]
    if not ahead:
        return Setup(count, timeframe, atr_factor, close, None, None, None)
    return Setup(count, timeframe, atr_factor, close, ahead[0], sign * (ahead[0] / close - 1), risk)


def find_setups(bars: pd.DataFrame, params: dict) -> list[Setup]:
    """All counts across all wave degrees, best first."""
    if len(bars) < params["min_bars"]:
        return []

    close = float(bars["close"].iloc[-1])
    frames = {"1d": bars, "1w": resample_weekly(bars)}
    setups = []
    for degree in params["degrees"]:
        timeframe, atr_factor = degree["timeframe"], degree["atr_factor"]
        frame = frames[timeframe]
        fine = zigzag(frame, atr_factor * params["fine_factor"])
        for count in find_counts(zigzag(frame, atr_factor), params, fine):
            setup = assess(count, timeframe, atr_factor, close)
            if setup is not None:
                setups.append(setup)
    return sorted(setups, key=lambda setup: -setup.count.score)


def rescore(setups: list[Setup], params: dict) -> list[Setup]:
    """The same counts under different weights. Weights only change the score, never the count."""
    scored = [replace(s, count=replace(s.count, score=score(s.count.components, params))) for s in setups]
    return sorted(scored, key=lambda setup: -setup.count.score)


def analyze(symbol: str, bars: pd.DataFrame, params: dict) -> Analysis | None:
    """Searches all wave degrees for the primary scenario and an alternative that says something different."""
    setups = find_setups(bars, params)
    if not setups:
        return None
    primary = setups[0]
    differs = (setup for setup in setups if setup_key(setup) != setup_key(primary))
    return Analysis(symbol, bars.index[-1], primary.close, primary, next(differs, None))


def setup_key(setup: Setup) -> tuple:
    return setup.count.direction, setup.count.stage, setup.count.bias


def quality(setup: Setup, params: dict) -> float:
    """Potential with a cap, weighted by the score. The cap tames extreme crypto targets."""
    return min(setup.potential, params["ranking"]["potential_cap"]) * setup.count.score / 100


def is_eligible(setup: Setup, params: dict, side: str = "long") -> bool:
    limits = params["ranking"]
    return (
        setup.count.bias == side
        and setup.count.stage not in limits.get("excluded_stages", ())
        and setup.potential is not None
        and setup.count.score >= limits["min_score"]
        and setup.reward_risk >= limits["min_reward_risk"]
        and setup.risk <= limits["max_risk"]
        and setup.count.horizon_days <= limits["max_horizon_days"]
    )


def rank(analyses: list[Analysis], params: dict, top: int = 20, side: str = "long") -> list[Analysis]:
    """Watchlist by potential. Only the primary scenario counts, not the alternative."""
    candidates = [analysis for analysis in analyses if is_eligible(analysis.primary, params, side)]
    return sorted(candidates, key=lambda analysis: -quality(analysis.primary, params))[:top]


def scan_assets(store: Store, assets: list, params: dict) -> list[Analysis]:
    """Counts all assets and stores the result for later evaluation."""
    analyses = []
    for asset in assets:
        bars = store.load(asset.symbol)
        analysis = analyze(asset.symbol, bars, params) if not bars.empty else None
        if analysis is not None:
            analyses.append(analysis)

    rows = []
    for analysis in analyses:
        rows.append(to_row(analysis, "primary", analysis.primary, params["version"]))
        if analysis.alternative:
            rows.append(to_row(analysis, "alternative", analysis.alternative, params["version"]))
    store.save_counts(rows)
    return analyses


def to_row(analysis: Analysis, slot: str, setup: Setup, version: int) -> dict:
    count = setup.count
    return {
        "as_of": analysis.as_of.strftime("%Y-%m-%d"),
        "symbol": analysis.symbol,
        "slot": slot,
        "params_version": version,
        "degree": setup.degree,
        "kind": count.kind,
        "direction": count.direction,
        "stage": count.stage,
        "bias": count.bias,
        "close": setup.close,
        "invalidation": count.invalidation,
        "target": setup.target,
        "score": count.score,
        "potential": setup.potential,
        "risk": setup.risk,
        "horizon_days": count.horizon_days,
        "components": count.components,
        "points": [
            {"label": label, "date": point.date.strftime("%Y-%m-%d"), "price": point.price}
            for label, point in zip(count.labels, count.points)
        ],
    }
