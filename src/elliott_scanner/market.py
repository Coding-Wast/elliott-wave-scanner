"""Market brief in at most 140 characters. The code computes the figures, Haiku only words them.

That keeps the call small: the model sees a short JSON instead of price series, and without a new close there is no call
at all. If it fails or the text gets too long, a fixed line built from the same figures is sent.
"""

import json
import logging
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta

import pandas as pd

from . import fetch, llm, report
from .config import Asset
from .store import Store

MODEL = "claude-haiku-5-5"
LIMIT = 140
TIMEOUT_SECONDS = 120
LONG_AVERAGE = 200
MONTH = 20  # trading days
VIX = "^VIX"  # only for this line, not part of the counted universe
MARKETS = {
    "^GSPC": "S&P 500",
    "^NDX": "Nasdaq 100",
    "^GDAXI": "DAX",
    "^HSI": "Hang Seng",
    "GLD": "Gold",
    "BTC/USDT": "Bitcoin",
}
STOCK_INDICES = ("^GSPC", "^NDX", "^GDAXI", "^HSI")  # crypto trades all the time and does not trigger a message on its own
NOT_STOCKS = {"indices", "metals", "crypto"}
SHORT_NAMES = {"^GSPC": "S&P", "^GDAXI": "DAX", "^HSI": "HSI", "BTC/USDT": "BTC"}
# the model is poor at character limits, it counts words and numbers more reliably
SYSTEM_PROMPT = f"""Summarise the state of the market in English, telegram style: one sentence, at most 14 words, at most two numbers.
The JSON holds per market the change in percent over 1 and {MONTH} trading days and whether the price is above its
{LONG_AVERAGE} day average, plus the VIX and the share of stocks above that average. Name the overall mood and what stands
out most. Use only these numbers, name no causes and give no recommendation. Answer only with the sentence."""

log = logging.getLogger(__name__)


def change(closes: pd.Series, days: int) -> float | None:
    return round((closes.iloc[-1] / closes.iloc[-1 - days] - 1) * 100, 1) if len(closes) > days else None


def above_average(closes: pd.Series) -> bool | None:
    return bool(closes.iloc[-1] > closes.iloc[-LONG_AVERAGE:].mean()) if len(closes) >= LONG_AVERAGE else None


def latest_close(store: Store) -> str | None:
    """The day the message refers to. If it does not change there is nothing new to report."""
    days = [store.load(symbol).index.max() for symbol in STOCK_INDICES]
    known = [day for day in days if not pd.isna(day)]
    return f"{max(known):%Y-%m-%d}" if known else None


def load_vix() -> float | None:
    """Without the VIX the rest is enough for the line."""
    start = (datetime.now(UTC) - timedelta(days=10)).strftime("%Y-%m-%d")
    try:
        return round(float(fetch.fetch_yahoo(VIX, start)["close"].iloc[-1]), 1)
    except Exception as error:  # data sources raise very different errors
        log.warning("VIX not loaded: %s", error)
        return None


def collect(store: Store, assets: list[Asset], vix: float | None) -> dict:
    """What the model sees, by market, plus the market breadth across all stocks of the universe."""
    markets = {}
    for symbol, name in MARKETS.items():
        closes = store.load(symbol)["close"]
        if not closes.empty:
            markets[name] = {"1d": change(closes, 1), f"{MONTH}d": change(closes, MONTH), "above200": above_average(closes)}
    states = [above_average(store.load(asset.symbol)["close"]) for asset in assets if asset.group not in NOT_STOCKS]
    known = [state for state in states if state is not None]
    breadth = round(100 * sum(known) / len(known)) if known else None
    return {"markets": markets, "vix": vix, "stocksAbove200Pct": breadth}


def plain_line(facts: dict) -> str:
    """The fixed line used when no text comes from the model. Stays below the limit even with all parts."""
    parts = [
        f"{SHORT_NAMES[symbol]} {report.percent(facts['markets'][MARKETS[symbol]]['1d'] / 100, signed=True)}"
        for symbol in SHORT_NAMES
        if facts["markets"].get(MARKETS[symbol], {}).get("1d") is not None
    ]
    if facts["vix"] is not None:
        parts.append(f"VIX {facts['vix']:.0f}")
    if facts["stocksAbove200Pct"] is not None:
        parts.append(f"{facts['stocksAbove200Pct']}% of stocks above the 200 day average")
    return f"Market: {' · '.join(parts)}"[:LIMIT]


def clean_text(text: str) -> str | None:
    """Cut off, the sentence would lose its meaning, so texts that are too long are dropped entirely."""
    line = " ".join(text.split()).strip("\"„“")
    if 0 < len(line) <= LIMIT:
        return line
    log.warning("Market brief without model: text has %d characters: %s", len(line), line[:300])
    return None


def ask_model(facts: dict) -> str | None:
    """A single call without tools and project context. Deliberately no second attempt."""
    payload = json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
    if llm.provider() != "claude":
        answer = llm.chat(SYSTEM_PROMPT, payload, TIMEOUT_SECONDS)
        return clean_text(answer) if answer else None
    claude = shutil.which("claude")
    if claude is None:
        log.warning("Market brief without model: claude not found")
        return None
    command = [
        claude, "-p", "--model", llm.model(MODEL), "--effort", "low", "--tools", "", "--output-format", "json",
        "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
        "--system-prompt", SYSTEM_PROMPT,
    ]
    try:
        done = subprocess.run(
            command, input=payload, capture_output=True, encoding="utf-8",
            timeout=TIMEOUT_SECONDS, cwd=tempfile.gettempdir(), check=True,
        )
        answer = json.loads(done.stdout)
        log.info("Market brief: %s USD, tokens %s", answer.get("total_cost_usd"), answer.get("usage"))
        return clean_text(answer["result"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, AttributeError) as error:
        log.warning("Market brief without model: %s", error)
        return None


def write(facts: dict) -> str:
    return ask_model(facts) or plain_line(facts)
