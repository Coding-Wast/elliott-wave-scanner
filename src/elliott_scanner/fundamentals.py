"""Fundamentals per asset: ratios from Yahoo, market data from CoinGecko, rating by fixed rules.

The rating describes the figures, it is not tested against prices. Missing values stay missing and do not count,
otherwise banks without a gross margin would look worse than they are.
"""

import json
import logging
import math
import numbers
import statistics
import time
import urllib.request
from datetime import UTC, datetime, timedelta

import pandas as pd
import yfinance as yf

from .config import Asset
from .store import Store

log = logging.getLogger(__name__)

MAX_AGE = timedelta(days=7)
MIN_SECTOR_MEMBERS = 5
MIN_CRITERIA = 3
GOOD_POINTS = 3
WEAK_POINTS = 0
COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/coins/markets"
    "?vs_currency=usd&order=market_cap_desc&per_page=250&page=1"
)
HEADERS = {"User-Agent": "elliott-wave-scanner/0.1"}
YAHOO_FIELDS = {
    "pe": "trailingPE",
    "forwardPe": "forwardPE",
    "pb": "priceToBook",
    "dividendYield": "dividendYield",  # Yahoo already delivers this in percent
    "margin": "profitMargins",
    "roe": "returnOnEquity",
    "debtToEquity": "debtToEquity",  # in percent
    "revenueGrowth": "revenueGrowth",
}


def finite(value) -> float | None:
    """Yahoo occasionally delivers texts such as 'Infinity' or NaN instead of a number."""
    return float(value) if isinstance(value, numbers.Real) and math.isfinite(value) else None


def last_two(frame: pd.DataFrame, row: str) -> tuple[float | None, float | None]:
    """Value of the last and the previous fiscal year."""
    if row not in frame.index:
        return None, None
    years = sorted(frame.columns, reverse=True)[:2]
    values = [finite(frame.loc[row, year]) for year in years]
    return (values + [None, None])[0], (values + [None, None])[1]


def ratio(top: float | None, bottom: float | None) -> float | None:
    return None if top is None or not bottom else top / bottom


def above(first: float | None, second: float | None) -> bool | None:
    return None if first is None or second is None else first > second


def piotroski(income: pd.DataFrame, balance: pd.DataFrame, cash: pd.DataFrame) -> dict | None:
    """F-score over those of the nine tests that can be checked. Banks lack gross margin and working capital, for example."""
    profit, profit_before = last_two(income, "Net Income")
    revenue, revenue_before = last_two(income, "Total Revenue")
    gross, gross_before = last_two(income, "Gross Profit")
    assets, assets_before = last_two(balance, "Total Assets")
    debt, debt_before = last_two(balance, "Long Term Debt")
    current, current_before = last_two(balance, "Current Assets")
    owed, owed_before = last_two(balance, "Current Liabilities")
    shares, shares_before = last_two(balance, "Ordinary Shares Number")
    cashflow, _ = last_two(cash, "Operating Cash Flow")

    return_on_assets = ratio(profit, assets)
    checks = [
        above(return_on_assets, 0),
        above(cashflow, 0),
        above(return_on_assets, ratio(profit_before, assets_before)),
        above(cashflow, profit),
        above(ratio(debt_before, assets_before), ratio(debt, assets)),
        above(ratio(current, owed), ratio(current_before, owed_before)),
        None if shares is None or shares_before is None else shares <= shares_before,
        above(ratio(gross, revenue), ratio(gross_before, revenue_before)),
        above(ratio(revenue, assets), ratio(revenue_before, assets_before)),
    ]
    known = [check for check in checks if check is not None]
    return {"passed": sum(known), "tests": len(known)} if len(known) >= 4 else None


def fetch_stock(symbol: str) -> dict | None:
    """None for everything but stocks: funds such as GLD have no balance sheet."""
    ticker = yf.Ticker(symbol)
    info = ticker.info
    if info.get("quoteType") != "EQUITY":
        return None
    data = {name: finite(info.get(field)) for name, field in YAHOO_FIELDS.items()}
    return {
        "kind": "stock",
        "sector": info.get("sector"),
        "currency": info.get("currency"),
        **data,
        "piotroski": piotroski(ticker.financials, ticker.balance_sheet, ticker.cashflow),
    }


def crypto_markets() -> dict[str, dict]:
    """The 250 largest coins by symbol. For equal symbols the larger one wins."""
    with urllib.request.urlopen(urllib.request.Request(COINGECKO_URL, headers=HEADERS), timeout=30) as response:
        coins = json.load(response)
    markets: dict[str, dict] = {}
    for coin in coins:
        markets.setdefault(coin["symbol"].upper(), coin)
    return markets


def crypto_data(coin: dict) -> dict:
    return {
        "kind": "crypto",
        "rank": coin.get("market_cap_rank"),
        "marketCap": finite(coin.get("market_cap")),
        "dilution": ratio(finite(coin.get("fully_diluted_valuation")), finite(coin.get("market_cap"))),
        "athDrawdown": None if coin.get("ath_change_percentage") is None else coin["ath_change_percentage"] / 100,
    }


def is_stale(fetched: str | None, now: datetime) -> bool:
    return fetched is None or now - datetime.fromisoformat(fetched) > MAX_AGE


def update(store: Store, assets: list[Asset], limit: int | None = None, pause: float = 0.3) -> int:
    """Reloads outdated assets, the oldest first. An error for one asset does not abort the run."""
    now = datetime.now(UTC)
    stored = store.load_fundamentals()
    fetched = {symbol: entry["fetched"] for symbol, entry in stored.items()}
    stale = [a for a in assets if not a.symbol.startswith("^") and is_stale(fetched.get(a.symbol), now)]
    stale = sorted(stale, key=lambda asset: fetched.get(asset.symbol) or "")[:limit]

    markets = None
    written = 0
    for asset in stale:
        try:
            if asset.source == "binance":
                markets = crypto_markets() if markets is None else markets
                coin = markets.get(asset.symbol.split("/")[0])
                if coin is None:
                    continue
                data = crypto_data(coin)
            else:
                data = fetch_stock(asset.symbol)
                time.sleep(pause)
                if data is None:
                    continue
        except Exception as error:  # Yahoo reports errors in many forms
            log.warning("%s: fundamentals not loaded: %s", asset.symbol, error)
            continue
        store.save_fundamentals(asset.symbol, now.isoformat(), data)
        written += 1
    return written


def sector_medians(entries: list[dict]) -> dict[str, float]:
    """Median P/E per sector within the own universe, only with enough comparison values."""
    by_sector: dict[str, list[float]] = {}
    for data in entries:
        if data.get("kind") == "stock" and data.get("sector") and (data.get("pe") or 0) > 0:
            by_sector.setdefault(data["sector"], []).append(data["pe"])
    return {sector: statistics.median(pes) for sector, pes in by_sector.items() if len(pes) >= MIN_SECTOR_MEMBERS}


def criteria(data: dict, sector_pe: float | None) -> list[int]:
    """+1, 0 or -1 per criterion that can be checked."""
    points = []
    pe = data.get("pe")
    if pe is not None and pe > 0 and sector_pe:
        points.append(1 if pe < sector_pe else -1 if pe > 1.5 * sector_pe else 0)
    score = data.get("piotroski")
    if score:
        share = score["passed"] / score["tests"]
        points.append(1 if share >= 2 / 3 else -1 if share <= 1 / 3 else 0)
    roe = data.get("roe")
    if roe is not None:
        points.append(1 if roe >= 0.15 else -1 if roe < 0.05 else 0)
    debt = data.get("debtToEquity")
    if debt is not None and data.get("sector") != "Financial Services":  # for banks debt is the business
        points.append(1 if debt < 100 else -1 if debt > 200 else 0)
    growth = data.get("revenueGrowth")
    if growth is not None:
        points.append(1 if growth > 0.05 else -1 if growth < 0 else 0)

    return points


def rate(data: dict, sector_pe: float | None) -> str:
    """With fewer than three criteria there is no rating."""
    points = criteria(data, sector_pe)
    if len(points) < MIN_CRITERIA:
        return "not enough data"
    return "good" if sum(points) >= GOOD_POINTS else "weak" if sum(points) <= WEAK_POINTS else "average"


def notes(store: Store) -> dict[str, dict]:
    """Everything the interfaces show per symbol: figures, rating and last comment."""
    stored = store.load_fundamentals()
    comments = store.load_comments()
    medians = sector_medians([entry["data"] for entry in stored.values()])
    result = {}
    for symbol, entry in stored.items():
        data = entry["data"]
        comment = comments.get(symbol, {})
        note = {**data, "fetched": entry["fetched"][:10], "comment": comment.get("text"), "commentDay": comment.get("day")}
        if data["kind"] == "stock":
            note["sectorPe"] = medians.get(data.get("sector"))
            note["rating"] = rate(data, note["sectorPe"])
        result[symbol] = note
    return result
