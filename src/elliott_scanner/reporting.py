"""Running evaluation for the second tab: live check, markets, learned versions and backtest for comparison."""

from pathlib import Path

import pandas as pd

from . import backtest, learn, live, report
from .store import Store

WATCH_LIST = "Watchlist long"
FINISHED = ["target", "stop", "timeout"]


def signed(value: float | None) -> str | None:
    return None if value is None or pd.isna(value) else report.percent(value, signed=True)


def digit(value: float | None) -> str | None:
    return None if value is None or pd.isna(value) else report.one_digit(value)


def selection_view(name: str, chosen: pd.DataFrame) -> dict:
    row = backtest.stats(chosen)
    return {
        "name": name,
        "signals": len(chosen),
        "rated": int(chosen["outcome"].isin(FINISHED).sum()),
        "target": row and report.percent(row["target_rate"]),
        "ret": row and signed(row["ret"]),
        "dip": row and signed(row["dip_edge"]),
        "t": row and digit(row["dip_t"]),
    }


def market_rows(frame: pd.DataFrame) -> list[dict]:
    return [selection_view(name, chosen) for name, chosen in backtest.market_selections(frame).items()]


def progress(frame: pd.DataFrame) -> dict:
    """Trades that hit target or stop have ended but are not scored yet: otherwise fast stops would enter the statistics first."""
    rated = frame["outcome"].isin(FINISHED)
    return {
        "frozen": len(frame),
        "rated": int(rated.sum()),
        "ended": int((frame["early"].isin(["target", "stop"]) & ~rated).sum()),
        "targets": int(((frame["early"] == "target") & ~rated).sum()),
        "stops": int(((frame["early"] == "stop") & ~rated).sum()),
    }


def dip_edge(frame: pd.DataFrame) -> pd.Series:
    """Edge per scored trade of the watchlist, measured the way the learning loop does."""
    chosen = live.candidates(frame)[WATCH_LIST]
    trades = chosen[chosen["outcome"].isin(FINISHED) & chosen["matched_ret"].notna()]
    return pd.Series((trades["ret"] - trades["matched_ret"]).to_numpy(), index=pd.DatetimeIndex(trades["date"]))


def live_view(frame: pd.DataFrame, reference: pd.Series) -> dict:
    if frame.empty:
        return {"frozen": 0, "rated": 0, "better": None, "t": None, "state": "no as-of dates yet"}
    result = learn.compare(dip_edge(frame), reference)
    if learn.clears(result, learn.LIVE_MIN_TRADES, learn.LIVE_MIN_MONTHS):
        state = "better than the reference"
    elif result["trades"] >= learn.LIVE_MIN_TRADES and result["months"] >= learn.LIVE_MIN_MONTHS:
        state = "not better"
    else:
        state = "running"
    return {
        "frozen": len(frame),
        "rated": result["trades"],
        "better": signed(result["better"]),
        "t": digit(result["t"]),
        "state": state,
    }


def version_view(row: dict, reference_weights: dict, frame: pd.DataFrame, reference: pd.Series) -> dict:
    walk = row["report"]
    return {
        "version": row["version"],
        "created": f"{pd.Timestamp(row['created']):%Y-%m-%d}",
        "walk": {
            "trades": walk["trades"],
            "months": walk["months"],
            "better": signed(walk["better"]),
            "t": digit(walk["t"]),
            "passed": walk["passed"],
        },
        "live": live_view(frame, reference),
        "changes": [
            {"name": name, "before": report.one_digit(before), "after": report.one_digit(row["weights"][name])}
            for name, before in reference_weights.items()
            if row["weights"][name] != before
        ],
    }


def backtest_view(path: Path) -> dict | None:
    if not path.exists():
        return None
    frame = pd.read_csv(path, dtype={"stage": str}, parse_dates=["date"], low_memory=False)
    return {
        "from": f"{frame['date'].min():%Y-%m-%d}",
        "to": f"{frame['date'].max():%Y-%m-%d}",
        "days": len(frame),
        "markets": market_rows(frame),
    }


def overview(store: Store, params: dict, backtest_file: Path) -> dict:
    version = params["version"]
    frame = live.evaluate(store, version)
    reference = pd.Series(dtype=float, index=pd.DatetimeIndex([])) if frame.empty else dip_edge(frame)
    empty = frame.empty
    rows = store.load_versions()
    chosen = {} if empty else live.candidates(frame)
    return {
        "version": version,
        "since": None if empty else f"{frame['date'].min():%Y-%m-%d}",
        "progress": None if empty else progress(frame),
        "candidates": [
            {**selection_view(name, part), "passed": live.passed(backtest.stats(part))} for name, part in chosen.items()
        ],
        "hurdle": f"at least {live.MIN_TRADES} scored trades, better than dip buying with t of {report.one_digit(live.MIN_T)} or more",
        "markets": [] if empty else market_rows(frame),
        "versions": [
            version_view(row, params["weights"], live.evaluate(store, row["version"]), reference) for row in reversed(rows)
        ],
        "walkHurdle": f"at least {learn.WALK_MIN_TRADES} trades in {learn.WALK_MIN_MONTHS} months, t of {report.one_digit(learn.MIN_T)} or more",
        "liveHurdle": f"at least {learn.LIVE_MIN_TRADES} trades in {learn.LIVE_MIN_MONTHS} months, t of {report.one_digit(learn.MIN_T)} or more",
        "backtest": backtest_view(backtest_file),
    }
