"""Latest quotes for display in the dashboard, loaded together with the candles.

They live in their own table: wave count, zones, backtest and learning loop keep using completed candles only.
At 18:00 they mostly show the running US session, at 08:00 Hong Kong, crypto at both times.
"""

import logging

import ccxt
import pandas as pd
import yfinance as yf

from . import report
from .config import Asset
from .store import Store

YAHOO_THREADS = 8

log = logging.getLogger(__name__)


def fetch_yahoo(symbols: list[str]) -> dict[str, tuple[float, pd.Timestamp]]:
    raw = yf.download(
        symbols, period="1d", interval="5m", auto_adjust=False, actions=False,
        progress=False, group_by="ticker", threads=YAHOO_THREADS,
    )
    found = {}
    for symbol in symbols:
        closes = raw[symbol]["Close"].dropna() if symbol in raw.columns.get_level_values(0) else pd.Series()
        if not closes.empty:
            found[symbol] = (float(closes.iloc[-1]), closes.index[-1].tz_convert("UTC"))
    return found


def fetch_binance(symbols: list[str]) -> dict[str, tuple[float, pd.Timestamp]]:
    tickers = ccxt.binance({"enableRateLimit": True}).fetch_tickers(symbols)
    return {
        symbol: (float(ticker["last"]), pd.Timestamp(ticker["timestamp"], unit="ms", tz="UTC"))
        for symbol, ticker in tickers.items()
        if ticker.get("last") is not None and ticker.get("timestamp") is not None
    }


FETCHERS = {"yahoo": fetch_yahoo, "binance": fetch_binance}


def update(store: Store, assets: list[Asset]) -> int:
    """Display only: a failure keeps the old quotes and must not disturb the price download."""
    written = 0
    for source, fetcher in FETCHERS.items():
        symbols = [asset.symbol for asset in assets if asset.source == source]
        if not symbols:
            continue
        try:
            found = fetcher(symbols)
        except Exception as error:  # data sources raise very different errors
            log.warning("Latest quotes from %s not loaded: %s", source, error)
            continue
        store.save_quotes(found)
        written += len(found)
    return written


def time_text(moment: pd.Timestamp) -> str:
    local = moment.to_pydatetime().astimezone()
    today = pd.Timestamp.now(tz="UTC").to_pydatetime().astimezone().date()
    return local.strftime("%H:%M" if local.date() == today else "%Y-%m-%d %H:%M")


def view(prices: dict[str, tuple[float, pd.Timestamp]], last: dict[str, tuple[str, float]]) -> dict[str, dict]:
    """Only shows quotes newer than the last candle, otherwise it would be the same close again.

    The comparison uses the UTC day. That works because no exchange trades across 00:00 UTC.
    """
    rows = {}
    for symbol, (price, moment) in prices.items():
        stored = last.get(symbol)
        if stored is None or moment.strftime("%Y-%m-%d") <= stored[0]:
            continue
        rows[symbol] = {
            "price": report.number(price),
            "change": report.percent(price / stored[1] - 1, signed=True),
            "time": time_text(moment),
        }
    return rows
