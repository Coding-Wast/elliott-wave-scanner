"""History of the long-term verdict: what happened in the 250 trading days after Long, Wait and Short?

One verdict per month since 1995, using only the candles up to then. The result is in docs/backtest.md and verdict.HISTORY.
It describes the fixed rule, nothing is tuned on it. Usage: python scripts/outlook_history.py
"""

import sqlite3

import pandas as pd

from elliott_scanner.config import data_dir, load_params, load_universe
from elliott_scanner.store import COLUMNS
from elliott_scanner.verdict import SYMBOLS, judge

START = "1995-01-01"
FORWARD = 250


def load(conn: sqlite3.Connection, symbol: str) -> pd.DataFrame:
    query = f"SELECT date, {', '.join(COLUMNS)} FROM bars WHERE symbol = ? ORDER BY date"
    return pd.read_sql_query(query, conn, params=(symbol,), parse_dates=["date"], index_col="date")


def cases(asset, bars: pd.DataFrame, params: dict) -> list[dict]:
    closes = bars["close"]
    month_ends = pd.Series(range(len(bars)), index=bars.index).groupby(bars.index.to_period("M")).last()
    rows = []
    for position in month_ends:
        if bars.index[position] < pd.Timestamp(START) or position + FORWARD >= len(bars):
            continue
        found = judge(asset, bars.iloc[: position + 1], params)
        if found is None or found.trend is None:
            continue
        rows.append({"group": "Crypto" if asset.source == "binance" else "Indices", "verdict": found.verdict,
                     "ret": closes.iloc[position + FORWARD] / closes.iloc[position] - 1})
    return rows


def main() -> None:
    params = load_params()
    assets = {asset.symbol: asset for asset in load_universe()}
    conn = sqlite3.connect(f"file:{(data_dir() / 'market.sqlite').as_posix()}?mode=ro", uri=True)
    rows = [row for symbol in SYMBOLS for row in cases(assets[symbol], load(conn, symbol), params)]
    conn.close()
    frame = pd.DataFrame(rows)
    for group, part in frame.groupby("group"):
        print(f"\n{group}\n\n| Verdict | Cases | Mean | Median |\n|---|---:|---:|---:|")
        for name in ("long", "wait", "short"):
            chosen = part.loc[part["verdict"] == name, "ret"]
            if len(chosen):
                print(f"| {name} | {len(chosen)} | {chosen.mean():+.1%} | {chosen.median():+.1%} |")
        print(f"| all | {len(part)} | {part['ret'].mean():+.1%} | {part['ret'].median():+.1%} |")


if __name__ == "__main__":
    main()
