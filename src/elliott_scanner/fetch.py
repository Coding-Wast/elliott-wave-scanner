"""Price download from Yahoo Finance and Binance.

Stored is the split-adjusted price without dividend adjustment, that is what an ordinary chart shows. A split
rewrites the history; `update_asset` detects this in the overlap window and then reloads everything.
"""

import logging
import time
from datetime import UTC, datetime, timedelta
from datetime import time as clock

import ccxt
import pandas as pd
import yfinance as yf

from .config import Asset
from .store import COLUMNS, Store

log = logging.getLogger(__name__)

OVERLAP_DAYS = 10
MISMATCH_TOLERANCE = 0.005
CRYPTO_START = "2017-01-01"
BINANCE_PAGE = 1000

# When the daily candle is complete, in exchange time. Includes the buffer for the closing auction and Yahoo's delay.
MARKET_CLOSE = {
    "Europe/Berlin": clock(17, 50),
    "Europe/Paris": clock(17, 50),
    "Europe/Amsterdam": clock(17, 50),
    "America/New_York": clock(16, 20),
    "Asia/Hong_Kong": clock(16, 20),
}


def _today() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(UTC).date())


def open_day(timezone: str, now: pd.Timestamp | None = None) -> pd.Timestamp:
    """First day whose candle is still running. For unknown exchanges the whole of today is counted as running."""
    closing = MARKET_CLOSE.get(timezone)
    if closing is None:
        return _today()
    local = (pd.Timestamp.now(tz="UTC") if now is None else now).tz_convert(timezone)
    day = local.normalize().tz_localize(None)
    return day + pd.Timedelta(days=1) if local.time() >= closing else day


def clean(bars: pd.DataFrame, first_open: pd.Timestamp | None = None) -> pd.DataFrame:
    """Removes incomplete candles and aligns high/low with open/close.

    Yahoo occasionally reports closes outside the daily range for old German quotes.
    """
    bars = bars[bars.index < (_today() if first_open is None else first_open)]
    bars = bars.dropna(subset=["open", "high", "low", "close"])
    bars = bars[~bars.index.duplicated(keep="last")].sort_index()
    return bars.assign(
        high=bars[["open", "high", "close"]].max(axis=1),
        low=bars[["open", "low", "close"]].min(axis=1),
    )


def fetch_yahoo(symbol: str, start: str | None = None) -> pd.DataFrame:
    ticker = yf.Ticker(symbol)
    args = {"start": start} if start else {"period": "max"}
    raw = ticker.history(interval="1d", auto_adjust=False, actions=False, **args)
    if raw.empty:
        return pd.DataFrame(columns=COLUMNS)
    bars = raw.rename(columns=str.lower)[COLUMNS]
    bars.index = pd.DatetimeIndex(raw.index.tz_localize(None).normalize(), name="date")
    return clean(bars, open_day(str(raw.index.tz)))


def fetch_binance(symbol: str, start: str | None = None) -> pd.DataFrame:
    exchange = ccxt.binance({"enableRateLimit": True})
    since = exchange.parse8601(f"{start or CRYPTO_START}T00:00:00Z")
    rows: list[list[float]] = []
    while True:
        page = exchange.fetch_ohlcv(symbol, timeframe="1d", since=since, limit=BINANCE_PAGE)
        rows.extend(page)
        if len(page) < BINANCE_PAGE:
            break
        since = page[-1][0] + 1
    bars = pd.DataFrame(rows, columns=["ts", *COLUMNS])
    bars.index = pd.DatetimeIndex(pd.to_datetime(bars.pop("ts"), unit="ms"), name="date")
    return clean(bars)


FETCHERS = {"yahoo": fetch_yahoo, "binance": fetch_binance}


def history_changed(stored: pd.DataFrame, fresh: pd.DataFrame) -> bool:
    """True if already stored closes have changed noticeably, for example because of a split."""
    common = stored.index.intersection(fresh.index)
    if common.empty:
        return True
    deviation = (fresh.loc[common, "close"] / stored.loc[common, "close"] - 1).abs()
    return bool((deviation > MISMATCH_TOLERANCE).any())


def update_asset(store: Store, asset: Asset) -> int:
    """Updates one asset and returns the number of newly written candles."""
    fetcher = FETCHERS[asset.source]
    stored = store.load(asset.symbol)
    if stored.empty:
        bars = fetcher(asset.symbol)
        store.replace(asset.symbol, bars)
        return len(bars)

    start = (stored.index[-1] - timedelta(days=OVERLAP_DAYS)).strftime("%Y-%m-%d")
    fresh = fetcher(asset.symbol, start)
    if fresh.empty:
        return 0
    if history_changed(stored, fresh):
        log.warning("%s: history has changed, reloading everything", asset.symbol)
        bars = fetcher(asset.symbol)
        store.replace(asset.symbol, bars)
        return len(bars)
    store.upsert(asset.symbol, fresh)
    return len(fresh.index.difference(stored.index))


def update_all(store: Store, assets: list[Asset], pause: float = 0.3) -> dict[str, list[str]]:
    """One failing symbol must not abort the run, it goes into the error list."""
    result: dict[str, list[str]] = {"ok": [], "empty": [], "failed": []}
    for number, asset in enumerate(assets, 1):
        try:
            written = update_asset(store, asset)
        except Exception as error:  # data sources raise very different errors
            log.error("%s: %s", asset.symbol, error)
            result["failed"].append(asset.symbol)
            continue
        key = "ok" if not store.load(asset.symbol).empty else "empty"
        result[key].append(asset.symbol)
        log.info("[%d/%d] %s: %d neue Kerzen", number, len(assets), asset.symbol, written)
        time.sleep(pause)
    return result
