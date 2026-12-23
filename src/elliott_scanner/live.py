"""Live check: as-of dates are written down before the outcome and later evaluated against the placebos.

A backtest can be adjusted afterwards, this check cannot. Every as-of date freezes target, stop and holding period.
A trade is only scored once its maximum duration is over: if it counted as soon as it closed, the fast stops would
enter the statistics before the slow targets and the first figures would look too bad. The placebos draw their days
only from the time since the first as-of date, so that no survivorship bias from the past plays a part.

New rules get a new `version` in config/params.yaml and with it a new check from scratch.
"""

import zlib
from pathlib import Path

import numpy as np
import pandas as pd

from . import backtest, report, scan
from .config import Asset
from .store import Store

STEP = 20  # trading days between two as-of dates of an asset, as in the backtest
MIN_TRADES = 100
MIN_T = 2.0
PLAN_PRICES = ("target", "stop", "z_target", "z_stop")
COLUMNS = ["early", "side", "z_side", *backtest.TRADE_COLUMNS, *(f"z_{name}" for name in backtest.TRADE_COLUMNS)]


def frozen_row(symbol: str, group: str, day: pd.Timestamp, setup: scan.Setup, params: dict) -> dict:
    data = {"group": group, "close": setup.close, **backtest.setup_fields(setup, params), **backtest.trade_plan(setup)}
    return {"as_of": f"{day:%Y-%m-%d}", "symbol": symbol, "data": data}


def latest_days(store: Store, version: int) -> dict[str, str]:
    return {row["symbol"]: row["as_of"] for row in store.load_live(version)}


def is_due(store: Store, symbol: str, latest: dict[str, str]) -> bool:
    return symbol not in latest or store.bars_after(symbol, latest[symbol]) >= STEP


def record(store: Store, analyses: list[scan.Analysis], assets: list[Asset], params: dict) -> int:
    """Writes an as-of date for every asset once STEP candles have passed since the last one."""
    version = params["version"]
    groups = {asset.symbol: asset.group for asset in assets}
    latest = latest_days(store, version)
    rows = [
        frozen_row(analysis.symbol, groups[analysis.symbol], analysis.as_of, analysis.primary, params)
        for analysis in analyses
        if is_due(store, analysis.symbol, latest)
    ]
    store.save_live(version, rows)
    return len(rows)


def record_versions(store: Store, assets: list[Asset], versions: list[dict]) -> int:
    """As-of dates of the learned versions. Counted once per asset, each version scores the result anew."""
    latest = {params["version"]: latest_days(store, params["version"]) for params in versions}
    rows: dict[int, list[dict]] = {params["version"]: [] for params in versions}
    for asset in assets:
        due = [params for params in versions if is_due(store, asset.symbol, latest[params["version"]])]
        bars = store.load(asset.symbol) if due else pd.DataFrame()
        setups = scan.find_setups(bars, due[0]) if not bars.empty else []
        for params in due if setups else []:
            setup = scan.rescore(setups, params)[0]
            rows[params["version"]].append(frozen_row(asset.symbol, asset.group, bars.index[-1], setup, params))
    for version, chosen in rows.items():
        store.save_live(version, chosen)
    return sum(len(chosen) for chosen in rows.values())


def play_symbol(symbol: str, items: list[dict], bars: pd.DataFrame) -> list[dict]:
    days = bars.index.get_indexer(pd.to_datetime([item["as_of"] for item in items]))
    known = days[days >= 0]
    if not len(known):
        return []
    market = backtest.Market(bars, int(known[0]), np.random.default_rng(zlib.crc32(symbol.encode())))
    closes = bars["close"].to_numpy()
    rows = []
    for item, i in zip(items, days):
        data = item["data"]
        row = {"symbol": symbol, "date": pd.Timestamp(item["as_of"]), **data}
        if i >= 0 and i + 1 < len(bars):
            scale = closes[i] / data["close"]  # a split rewrites prices, the targets are in old prices
            plan = {key: value * scale if key in PLAN_PRICES else value for key, value in data.items()}
            trades = market.play(int(i), plan)
            row["early"] = trades.get("outcome", trades.get("z_outcome"))  # interim only, scored later
            if i + 1 + data["max_bars"] <= len(bars):
                row |= trades
        rows.append(row)
    return rows


def evaluate(store: Store, version: int) -> pd.DataFrame:
    by_symbol: dict[str, list[dict]] = {}
    for item in store.load_live(version):
        by_symbol.setdefault(item["symbol"], []).append(item)
    rows = [row for symbol, items in by_symbol.items() for row in play_symbol(symbol, items, store.load(symbol))]
    frame = pd.DataFrame(rows)
    return frame.reindex(columns=[*frame.columns.difference(COLUMNS), *COLUMNS])


def candidates(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Fixed before the first as-of date, see docs/backtest.md."""
    long = frame[frame["side"] == "long"]
    return {
        "Watchlist long": long[long["eligible"] == True],  # noqa: E712
        "Zones long": backtest.zone_trades(frame, "long"),
        "Wave 2": long[long["stage"] == "2"],
        "Zigzag": long[long["kind"] == "zigzag"],
        "Wave C": long[long["stage"] == "C"],
    }


def passed(row: dict | None) -> bool:
    return row is not None and row["n"] >= MIN_TRADES and row["dip_edge"] > 0 and row["dip_t"] >= MIN_T


def candidate_line(name: str, chosen: pd.DataFrame) -> str:
    row = backtest.stats(chosen)
    done = chosen["outcome"].isin(["target", "stop", "timeout"]).sum()
    text = f"{name}: {len(chosen)} signals, {done} evaluated"
    if row is None:
        return f"{text}, too few to say anything"
    return f"{text}, against dip buying {report.percent(row['dip_edge'], signed=True)} (t {report.one_digit(row['dip_t'])})"


def report_lines(frame: pd.DataFrame, version: int) -> list[str]:
    if frame.empty:
        return [f"Live check version {version}: no as-of dates yet."]
    chosen = candidates(frame)
    winners = [name for name, part in chosen.items() if passed(backtest.stats(part))]
    return [
        f"Live check version {version}, since {frame['date'].min():%Y-%m-%d}: {len(frame)} as-of dates",
        *(candidate_line(name, part) for name, part in chosen.items()),
        f"Passed: {', '.join(winners) or 'none so far'}",
        f"Bar: at least {MIN_TRADES} evaluated trades, better than dip buying with t of {report.one_digit(MIN_T)} or more.",
    ]


def summary(database: Path, version: int) -> str:
    store = Store(database)
    try:
        return "\n".join(report_lines(evaluate(store, version), version))
    finally:
        store.close()
