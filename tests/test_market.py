import json
import subprocess

import pandas as pd
import pytest

from elliott_scanner import market
from elliott_scanner.config import Asset
from elliott_scanner.store import Store


def bars(closes: list[float], end: str = "2026-11-06") -> pd.DataFrame:
    index = pd.date_range(end=end, periods=len(closes), freq="B", name="date")
    series = pd.Series(closes, index=index, dtype=float)
    return pd.DataFrame({"open": series, "high": series, "low": series, "close": series, "volume": 1.0})


@pytest.fixture
def store(tmp_path):
    instance = Store(tmp_path / "test.sqlite")
    yield instance
    instance.close()


FACTS = {
    "markets": {"S&P 500": {"1d": 0.3, "20d": -2.0, "above200": True}, "DAX": {"1d": -1.9, "20d": 1.0, "above200": False}},
    "vix": 17.6,
    "stocksAbove200Pct": 62,
}


def answer_with(monkeypatch, text: str) -> None:
    monkeypatch.setattr(market.shutil, "which", lambda name: "claude")
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps({"result": text}))
    monkeypatch.setattr(market.subprocess, "run", lambda *args, **kwargs: done)


def test_collect_computes_changes_and_breadth(store):
    store.upsert("^GSPC", bars([100.0] * 220 + [110.0]))
    store.upsert("AAA", bars([100.0] * 220 + [110.0]))
    store.upsert("BBB", bars([100.0] * 220 + [90.0]))
    assets = [Asset("^GSPC", "S&P", "indices", "yahoo"), Asset("AAA", "A", "dax", "yahoo"), Asset("BBB", "B", "dax", "yahoo")]

    facts = market.collect(store, assets, 17.6)

    assert facts["markets"]["S&P 500"] == {"1d": 10.0, "20d": 10.0, "above200": True}
    assert facts["stocksAbove200Pct"] == 50  # the index itself does not count


def test_short_history_gives_no_invented_values(store):
    store.upsert("^GSPC", bars([100.0]))
    facts = market.collect(store, [Asset("^GSPC", "S&P", "indices", "yahoo")], None)
    assert facts["markets"]["S&P 500"] == {"1d": None, "20d": None, "above200": None}
    assert facts["stocksAbove200Pct"] is None


def test_latest_close_ignores_crypto(store):
    store.upsert("^GDAXI", bars([1.0, 2.0], end="2026-11-06"))
    store.upsert("BTC/USDT", bars([1.0, 2.0], end="2026-11-09"))
    assert market.latest_close(store) == "2026-11-06"


def test_latest_close_without_data(store):
    assert market.latest_close(store) is None


def test_model_text_is_used_when_short_enough(monkeypatch):
    answer_with(monkeypatch, '"Quiet trading, S&P slightly up."\n')
    assert market.write(FACTS) == "Quiet trading, S&P slightly up."


def test_too_long_text_falls_back_instead_of_cutting(monkeypatch):
    answer_with(monkeypatch, "x" * (market.LIMIT + 1))
    assert market.write(FACTS).startswith("Market: S&P +0.3%")


def test_failed_call_falls_back(monkeypatch):
    monkeypatch.setattr(market.shutil, "which", lambda name: "claude")

    def fail(*args, **kwargs):
        raise subprocess.TimeoutExpired("claude", 1)

    monkeypatch.setattr(market.subprocess, "run", fail)
    assert market.write(FACTS) == "Market: S&P +0.3% · DAX -1.9% · VIX 18 · 62% of stocks above the 200 day average"


def test_full_plain_line_stays_within_limit():
    full = {name: {"1d": -12.3} for name in market.MARKETS.values()}
    line = market.plain_line({"markets": full, "vix": 99.9, "stocksAbove200Pct": 100})
    assert len(line) <= market.LIMIT


def test_brief_is_stored_per_day(store):
    assert store.load_brief() is None
    store.save_brief("2026-11-05", "alt")
    store.save_brief("2026-11-06", "neu")
    assert store.load_brief() == {"day": "2026-11-06", "text": "neu"}
