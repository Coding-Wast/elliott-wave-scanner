import pandas as pd
import pytest

from elliott_scanner import fetch


def at(text):
    return pd.Timestamp(text, tz="Europe/Berlin")


@pytest.mark.parametrize(
    ("timezone", "now", "first_open"),
    [
        ("Europe/Berlin", "2026-11-06 08:00", "2026-11-06"),  # before the Xetra close the candle is still running
        ("Europe/Berlin", "2026-11-06 18:00", "2026-11-07"),  # the 18:00 run gets today's DAX
        ("Asia/Hong_Kong", "2026-11-06 08:00", "2026-11-06"),  # Hong Kong is still trading at 08:00
        ("Asia/Hong_Kong", "2026-11-06 18:00", "2026-11-07"),
        ("America/New_York", "2026-11-06 08:00", "2026-11-06"),  # previous day complete, today not started yet
        ("America/New_York", "2026-11-06 18:00", "2026-11-06"),  # the US is still trading at 18:00
        ("America/New_York", "2026-11-06 22:30", "2026-11-07"),
        ("Europe/Berlin", "2026-07-06 18:00", "2026-07-07"),  # daylight saving time
    ],
)
def test_open_day_follows_the_exchange_clock(timezone, now, first_open):
    assert fetch.open_day(timezone, at(now)) == pd.Timestamp(first_open)


def test_unknown_exchange_keeps_today_out(monkeypatch):
    monkeypatch.setattr(fetch, "_today", lambda: pd.Timestamp("2026-11-06"))
    assert fetch.open_day("Asia/Tokyo", at("2026-11-06 18:00")) == pd.Timestamp("2026-11-06")


def test_clean_drops_only_the_running_candle():
    days = pd.date_range("2026-11-04", periods=3, freq="D")
    bars = pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 1.0}, index=days)
    assert list(fetch.clean(bars, pd.Timestamp("2026-11-06")).index) == list(days[:2])
    assert list(fetch.clean(bars, pd.Timestamp("2026-11-07")).index) == list(days)
