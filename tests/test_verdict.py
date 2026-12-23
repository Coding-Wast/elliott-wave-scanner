import pandas as pd
import pytest
from test_zones_report import PARAMS, analysis_for, make_count

from elliott_scanner import verdict
from elliott_scanner.config import Asset
from elliott_scanner.verdict import decide, flip_level, full_weeks, judge, weekly_params

INDEX = Asset("^GSPC", "S&P 500", "indices", "yahoo", "Indices")


def bars_until(end: str, periods: int = 400, closes=None) -> pd.DataFrame:
    days = pd.bdate_range(end=end, periods=periods)
    series = pd.Series(range(100, 100 + periods) if closes is None else closes, index=days, dtype=float)
    return pd.DataFrame({"open": series, "high": series, "low": series, "close": series, "volume": 1.0})


def count_is(monkeypatch, count) -> None:
    monkeypatch.setattr(verdict.scan, "analyze", lambda symbol, bars, params: count and analysis_for(
        count, float(bars["close"].iloc[-1]), symbol))


@pytest.mark.parametrize("trend, bias, expected", [
    ("long", "long", "long"), ("short", "short", "short"), ("long", "short", "wait"), ("short", "long", "wait"),
    ("mixed", "long", "wait"), ("long", "neutral", "wait"), (None, "long", "wait"), ("long", None, "wait"),
])
def test_verdict_needs_agreement(trend, bias, expected):
    assert decide(trend, bias) == expected


def test_flip_level_is_the_harder_condition():
    assert flip_level("long", 100, 110) == 110
    assert flip_level("short", 100, 110) == 100
    assert flip_level("neutral", 100, 110) is None


def test_running_week_is_left_out():
    assert full_weeks(bars_until("2026-12-14")).index[-1] == pd.Timestamp("2026-12-11")


def test_friday_close_counts_at_once():
    assert full_weeks(bars_until("2026-12-11")).index[-1] == pd.Timestamp("2026-12-11")


def test_holiday_friday_closes_with_the_next_bar():
    bars = bars_until("2026-04-06").drop(pd.Timestamp("2026-04-03"))  # Good Friday
    assert full_weeks(bars).index[-1] == pd.Timestamp("2026-04-02")
    assert full_weeks(bars.iloc[:-1]).index[-1] == pd.Timestamp("2026-03-27")


def test_only_weekly_degrees_are_counted():
    assert {degree["timeframe"] for degree in weekly_params(PARAMS)["degrees"]} == {"1w"}
    assert {degree["timeframe"] for degree in PARAMS["degrees"]} == {"1d", "1w"}


def test_judge_agrees_on_friday_and_shows_the_newest_close(monkeypatch):
    count_is(monkeypatch, make_count("impulse", 1, "2", [100, 200, 160], [900, 950, 999], 100))
    found = judge(INDEX, bars_until("2026-12-14"), PARAMS)
    assert (found.verdict, found.trend, found.broken) == ("long", "long", False)
    assert (found.as_of, found.close_day) == (pd.Timestamp("2026-12-11"), pd.Timestamp("2026-12-14"))
    assert found.close == 499  # Monday, the verdict uses Friday
    assert found.average == pytest.approx(sum(range(299, 499)) / 200)
    assert found.flip == max(found.average, found.year_ago)


def test_judge_marks_a_count_broken_by_the_current_close(monkeypatch):
    count_is(monkeypatch, make_count("impulse", 1, "2", [100, 200, 160], [900, 950, 999], 100))
    closes = [*range(101, 500), 95]
    found = judge(INDEX, bars_until("2026-12-14", closes=closes), PARAMS)
    assert found.broken is True
    assert found.verdict == "long"


def test_short_history_waits(monkeypatch):
    count_is(monkeypatch, make_count("impulse", 1, "2", [100, 200, 160], [900, 950, 999], 50))
    found = judge(INDEX, bars_until("2026-12-14", periods=100), PARAMS)
    assert (found.trend, found.verdict, found.flip) == (None, "wait", None)


def test_no_count_waits(monkeypatch):
    count_is(monkeypatch, None)
    found = judge(INDEX, bars_until("2026-12-14"), PARAMS)
    assert (found.primary, found.verdict, found.flip, found.broken) == (None, "wait", None, False)


def test_no_bars_give_no_verdict():
    assert judge(INDEX, bars_until("2026-12-14").iloc[:0], PARAMS) is None


def test_history_names_every_verdict():
    assert [name for name, *_ in verdict.HISTORY] == ["long", "wait", "short"]
    assert all(cases > 0 for _, cases, _, _ in verdict.HISTORY)
    assert verdict.HISTORY_NOTE
