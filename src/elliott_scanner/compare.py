"""Scanner comparison: what each would order today and how their paper portfolios have done."""

import numpy as np
import pandas as pd

from . import paper, scan
from .store import Store

SCANNERS = ("watchlist", "entry_zones", paper.DEEP_DEPOT)
ENOUGH_TRADES = 30  # as in backtest.stats: below this an average says nothing


def sides(analysis: scan.Analysis, params: dict) -> dict[str, str | None]:
    found = {}
    for name in SCANNERS:
        if name == paper.DEEP_DEPOT:
            plan = paper.deep_zone_plan(analysis.primary, analysis.as_of)
        else:
            plan = paper.scanner_plan(name, analysis.primary, params)
        found[name] = plan["side"] if plan else None
    return found


def matrix(analyses: list[scan.Analysis], params: dict) -> list[dict]:
    """The side per scanner for every asset with at least one idea. Conflicts first, then the strongest agreement."""
    rows = []
    for analysis in analyses:
        found = sides(analysis, params)
        named = [side for side in found.values() if side]
        if not named:
            continue
        verdict = "conflict" if len(set(named)) > 1 else "agree" if len(named) > 1 else ""
        rows.append({"symbol": analysis.symbol, **found, "verdict": verdict})
    return sorted(rows, key=lambda row: (row["verdict"] != "conflict", -sum(bool(row[name]) for name in SCANNERS), row["symbol"]))


def performance(store: Store) -> dict:
    """All paper portfolios from the first Deep Zone order on, because only since then do all trade side by side."""
    depots = paper.active_depots(store)
    trades = store.load_trades()
    since = min((trade["placed"][:10] for trade in trades if trade["depot"] == paper.DEEP_DEPOT), default=None)
    if since is None or not depots:
        return {"since": None, "rows": []}
    last, rates = store.last_closes(), paper.Rates(store)
    end = max([pd.Timestamp(since)] + [pd.Timestamp(day) for symbol, (day, _) in last.items() if symbol not in paper.FX.values()])
    bars = {symbol: store.load(symbol) for symbol in {trade["symbol"] for trade in trades}}

    rows = []
    for depot in depots:
        mine = [trade for trade in trades if trade["depot"] == depot["name"]]
        points = paper.curve(depot, mine, bars, rates, end)
        values = np.array([1 + point["value"] / 100 for point in points if point["time"] >= since])
        recent = [trade for trade in mine if trade["entry_date"] and trade["entry_date"] >= since]
        returns = [paper.trade_return(trade) for trade in recent if trade["exit_date"]]
        rows.append({
            "name": depot["name"],
            "label": depot["label"],
            "return": float(values[-1] / values[0] - 1) if len(values) else None,
            "drawdown": float((values / np.maximum.accumulate(values) - 1).min()) if len(values) else None,
            "closed": len(returns),
            "hitRate": sum(r > 0 for r in returns) / len(returns) if returns else None,
            "average": float(np.mean(returns)) if returns else None,
            "enough": len(returns) >= ENOUGH_TRADES,
        })
    return {"since": since, "rows": rows}
