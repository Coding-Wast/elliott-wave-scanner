import pandas as pd
import pytest

from elliott_scanner import quotes
from elliott_scanner.config import Asset
from elliott_scanner.store import Store

STOCK = Asset("SAP.DE", "SAP", "dax", "yahoo")
COIN = Asset("BTC/USDT", "Bitcoin", "crypto", "binance")


def utc(text: str) -> pd.Timestamp:
    return pd.Timestamp(text, tz="UTC")


@pytest.fixture
def store(tmp_path):
    instance = Store(tmp_path / "test.sqlite")
    yield instance
    instance.close()


def test_quote_is_shown_with_change_against_last_close():
    prices = {"SAP.DE": (110.0, utc("2026-11-09 12:00"))}
    row = quotes.view(prices, {"SAP.DE": ("2026-11-06", 100.0)})["SAP.DE"]
    assert (row["price"], row["change"]) == ("110.00", "+10.0%")


def test_quote_of_the_stored_day_is_not_shown_again():
    prices = {"SAP.DE": (110.0, utc("2026-11-06 16:25"))}
    assert quotes.view(prices, {"SAP.DE": ("2026-11-06", 100.0)}) == {}


def test_quote_without_stored_close_is_not_shown():
    assert quotes.view({"SAP.DE": (110.0, utc("2026-11-09 12:00"))}, {}) == {}


def test_update_stores_every_source(store, monkeypatch):
    moment = utc("2026-11-09 12:00")
    monkeypatch.setitem(quotes.FETCHERS, "yahoo", lambda symbols: {symbols[0]: (110.0, moment)})
    monkeypatch.setitem(quotes.FETCHERS, "binance", lambda symbols: {symbols[0]: (70000.0, moment)})
    assert quotes.update(store, [STOCK, COIN]) == 2
    assert store.load_quotes() == {"SAP.DE": (110.0, moment), "BTC/USDT": (70000.0, moment)}


def test_failed_source_keeps_old_quote_and_spares_the_other(store, monkeypatch):
    old, new = utc("2026-11-06 12:00"), utc("2026-11-09 12:00")
    store.save_quotes({"SAP.DE": (100.0, old)})

    def fail(symbols):
        raise OSError("weg")

    monkeypatch.setitem(quotes.FETCHERS, "yahoo", fail)
    monkeypatch.setitem(quotes.FETCHERS, "binance", lambda symbols: {symbols[0]: (70000.0, new)})
    assert quotes.update(store, [STOCK, COIN]) == 1
    assert store.load_quotes() == {"SAP.DE": (100.0, old), "BTC/USDT": (70000.0, new)}


def test_source_without_assets_is_not_asked(store, monkeypatch):
    def fail(symbols):
        raise AssertionError("must not run")

    monkeypatch.setitem(quotes.FETCHERS, "yahoo", lambda symbols: {})
    monkeypatch.setitem(quotes.FETCHERS, "binance", fail)
    assert quotes.update(store, [STOCK]) == 0


def test_older_quote_shows_an_iso_date():
    assert quotes.time_text(pd.Timestamp("2020-03-05 12:00", tz="UTC")).startswith("2020-03-05 ")
