import argparse
import json
import subprocess
from datetime import date

import pandas as pd
import pytest
from test_verdict import bars_until
from test_zones_report import PARAMS, analysis_for, make_count

from elliott_scanner import cli, outlook, verdict
from elliott_scanner.config import Asset
from elliott_scanner.outlook import breadth, checked, collect, macro, market_trends, parse_news, run_outlook, write
from elliott_scanner.store import Store

TODAY = date(2026, 12, 15)
END = "2026-12-14"
ASSETS = [Asset("^GSPC", "S&P 500", "indices", "yahoo", "Indices"), Asset("A", "A", "dax", "yahoo", "DAX"),
          Asset("B", "B", "dax", "yahoo", "DAX"), Asset("GLD", "Gold", "metals", "yahoo", "Precious metals")]


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path / "market.sqlite")
    yield result
    result.close()


# Trends and economic data


def test_changes_use_calendar_months(store):
    bars = bars_until(END)  # close rises by 1 per trading day to 499
    store.upsert("^GSPC", bars)
    row = market_trends(store, ASSETS)[0]
    month_ago = bars["close"].asof(pd.Timestamp("2026-11-14"))
    assert row["name"] == "S&P 500"
    assert row["m1"] == pytest.approx(499 / month_ago - 1)
    assert row["high"] == 0
    assert row["average"] == pytest.approx(499 / bars["close"].iloc[-200:].mean() - 1)


def test_short_history_gives_no_invented_changes(store):
    store.upsert("^GSPC", bars_until(END, periods=30))
    row = market_trends(store, ASSETS)[0]
    assert row["m1"] is not None
    assert (row["m3"], row["m12"], row["average"]) == (None, None, None)


def test_breadth_counts_stocks_per_section_now_and_a_month_ago(store):
    store.upsert("A", bars_until(END))
    store.upsert("B", bars_until(END, closes=[*range(100, 490), *[50] * 10]))
    store.upsert("GLD", bars_until(END))
    assert breadth(store, ASSETS) == [{"section": "DAX", "now": 0.5, "month_ago": 1.0, "n": 2}]


def test_yields_change_in_points(store):
    store.upsert("^TNX", bars_until(END, closes=[4.0] * 390 + [4.5] * 10))
    store.upsert("^IRX", bars_until(END, closes=[3.0] * 400))
    rows = {row["name"]: row for row in macro(store)}
    assert rows["US 10 year yield"] == {"name": "US 10 year yield", "value": 4.5, "m1": 0.5, "m12": 0.5, "unit": "pp"}
    assert rows["Spread 10 year to 3 month"]["value"] == 1.5


def test_missing_series_drops_its_row(store):
    store.upsert("^TNX", bars_until(END, closes=[4.0] * 400))
    assert [row["name"] for row in macro(store)] == ["US 10 year yield"]


# News and text

NEWS = {"topic": "Rates", "text": "The Fed left rates unchanged.", "source": "https://example.org/a", "date": "2026-12-10"}


def news(**change):
    return json.dumps({"topics": [{**NEWS, **change}]})


def test_news_passes():
    assert parse_news(news(), TODAY) == [
        {"topic": "Rates", "text": NEWS["text"], "url": NEWS["source"], "host": "example.org", "day": "2026-12-10"}]


@pytest.mark.parametrize("change", [
    {"text": "The Dow lost 3.48 percent on Friday."}, {"text": "Dow -3.48%"}, {"text": "The DAX closed at 25,315 points."},
    {"text": "Bitcoin traded near 44,700 US dollars."}, {"text": ""}, {"text": None},
    {"topic": "Dow -3 %"}, {"source": "http://example.org"}, {"source": "javascript:alert(1)"}, {"source": None},
    {"source": "https://["}, {"source": "https://"}, {"source": "https://exa mple.com/a"}, {"source": "https://a.de:99999/"},
    {"text": "Bitcoin fell below the 90,000 dollar mark."}, {"text": "The DAX lost the 25,000-point mark."},
    {"text": "The DAX rose above 25,000."}, {"text": "Bitcoin slipped below 45,000."},
    {"date": ""}, {"date": "2026-11-30"}, {"date": "2026-12-16"},
])
def test_unusable_news_is_dropped(change):
    assert parse_news(news(**change), TODAY) == []


@pytest.mark.parametrize("text", [
    "The ECB wants to check European banks more strictly in 2026.", "The Fed met on 2026-12-09.",
    "A group plans investments of $500 billion.",
])
def test_harmless_numbers_stay_in_the_news(text):
    assert len(parse_news(news(text=text), TODAY)) == 1


def test_news_survives_markdown_fences():
    assert len(parse_news(f"Hier:\n```json\n{news()}\n```", TODAY)) == 1


@pytest.mark.parametrize("text", [None, "", "no results", "[]", '{"topics": null}', '{"topics": ["x"]}'])
def test_broken_news_gives_an_empty_list(text):
    assert parse_news(text, TODAY) == []


def test_at_most_five_topics():
    assert len(parse_news(json.dumps({"topics": [NEWS] * 8}), TODAY)) == 5


def test_text_may_only_use_given_numbers():
    payload = "S&P 500: -5.3% vs the 200 day average, level 7,375"
    text = "The S&P 500 is 5.3% below the 200 day average, level 7,375."
    assert checked(text, payload) == text
    assert checked("The S&P 500 is 6% below the average.", payload) is None
    assert checked(None, payload) is None


def test_dates_from_the_input_may_be_written_out():
    payload = "News:\n2026-12-09 Fed: rates unchanged."
    for text in ("The Fed met on 2026-12-09.", "The Fed met on December 9.", "The Fed met on 9 December 2026."):
        assert checked(text, payload) == text
    assert checked("The Fed meets on 2026-12-17.", payload) is None


def test_blank_text_is_no_text():
    payload = "egal"
    assert checked("  ", payload) is None


def facts_for(store):
    store.upsert("^GSPC", bars_until(END, closes=[*range(600, 200, -1)]))
    return collect(store, ASSETS, PARAMS)


def test_failed_calls_leave_the_gaps_open(store, monkeypatch):
    monkeypatch.setattr(outlook, "ask", lambda *args, **kwargs: None)
    assert write(facts_for(store), TODAY) == {"text": None, "news": []}


def test_text_call_has_no_tools_and_reads_plain_words(store, monkeypatch):
    calls = []

    def ask(prompt, payload, tools=""):
        calls.append((payload, tools))
        return news() if tools else "The picture is weak."

    monkeypatch.setattr(outlook, "ask", ask)
    assert write(facts_for(store), TODAY)["text"] == "The picture is weak."
    assert [tools for _, tools in calls] == ["WebSearch", ""]
    assert "below the 200 day average" in calls[1][0]
    assert NEWS["text"] in calls[1][0]
    assert "last 14 days" in calls[1][0]
    assert "False" not in calls[1][0] and "None" not in calls[1][0] and "nan" not in calls[1][0]


def test_ask_allows_only_the_named_tool(monkeypatch):
    seen = []

    def run(command, **kwargs):
        seen.append(command)
        return subprocess.CompletedProcess([], 0, stdout=json.dumps({"result": "ok"}))

    monkeypatch.setattr(outlook.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(outlook.subprocess, "run", run)
    assert outlook.ask("p", "x", "WebSearch") == "ok"
    assert outlook.ask("p", "x") == "ok"
    assert seen[0][seen[0].index("--allowedTools") + 1] == "WebSearch"
    assert "--allowedTools" not in seen[1]
    assert seen[1][seen[1].index("--tools") + 1] == ""


def test_error_answer_is_no_text(monkeypatch):
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps({"result": "Limit erreicht", "is_error": True}))
    monkeypatch.setattr(outlook.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(outlook.subprocess, "run", lambda *args, **kwargs: done)
    assert outlook.ask("p", "x") is None


# Storage and run


def test_newest_outlook_is_loaded(store):
    assert store.load_outlook() is None
    store.save_outlook("2026-12-14", {"text": "neu", "news": []})
    store.save_outlook("2026-12-11", {"text": "alt", "news": []})
    assert store.load_outlook() == {"day": "2026-12-14", "text": "neu", "news": []}


def test_outlook_runs_once_per_stock_close(store, monkeypatch):
    calls = []
    monkeypatch.setattr(outlook, "write", lambda facts, today: calls.append(today) or {"text": "t", "news": []})
    store.upsert("^GSPC", bars_until("2026-12-11"))
    assert run_outlook(store, ASSETS, PARAMS) == "2026-12-11"
    assert run_outlook(store, ASSETS, PARAMS) is None
    assert len(calls) == 1
    assert run_outlook(store, ASSETS, PARAMS, dry_run=True) == "2026-12-11"
    assert len(calls) == 2
    store.upsert("^GSPC", bars_until("2026-12-14"))
    assert run_outlook(store, ASSETS, PARAMS) == "2026-12-14"


def test_failed_text_keeps_the_old_outlook_and_can_be_repeated(store, monkeypatch):
    store.upsert("^GSPC", bars_until(END))
    store.save_outlook("2026-12-11", {"text": "yesterday", "news": []})
    monkeypatch.setattr(outlook, "write", lambda facts, today: {"text": None, "news": []})
    with pytest.raises(RuntimeError, match="no usable text"):
        run_outlook(store, ASSETS, PARAMS)
    assert store.load_outlook()["text"] == "yesterday"
    monkeypatch.setattr(outlook, "write", lambda facts, today: {"text": "neu", "news": []})
    assert run_outlook(store, ASSETS, PARAMS) == "2026-12-14"


def test_dry_run_saves_nothing(store, monkeypatch):
    monkeypatch.setattr(outlook, "write", lambda facts, today: {"text": "t", "news": []})
    store.upsert("^GSPC", bars_until(END))
    run_outlook(store, ASSETS, PARAMS, dry_run=True)
    assert store.load_outlook() is None


def test_no_prices_no_outlook(store):
    assert run_outlook(store, ASSETS, PARAMS) is None


# Following the market brief


def market_run(monkeypatch, dry_run=False, fail=None):
    seen = {"outlook": 0, "alerts": []}

    def refresh(**kwargs):
        seen["outlook"] += 1
        if fail:
            raise fail

    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(cli, "run_market", lambda args: None)  # "nothing new" also ends without an error
    monkeypatch.setattr(cli, "refresh_outlook", refresh)
    monkeypatch.setattr(cli.notify, "alert", seen["alerts"].append)
    cli.cmd_market(argparse.Namespace(dry_run=dry_run))
    return seen


def test_outlook_follows_the_market_message(monkeypatch):
    assert market_run(monkeypatch) == {"outlook": 1, "alerts": []}


def test_market_dry_run_leaves_the_outlook_out(monkeypatch):
    assert market_run(monkeypatch, dry_run=True)["outlook"] == 0


def test_failed_outlook_is_reported_and_does_not_stop_the_market_run(monkeypatch):
    assert market_run(monkeypatch, fail=RuntimeError("broken"))["alerts"] == ["Outlook aborted: broken"]


def test_rates_keep_two_decimals_in_the_text(store):
    store.upsert("^TNX", bars_until(END, closes=[4.6] * 400))
    store.upsert("^IRX", bars_until(END, closes=[4.0] * 400))
    assert "Spread 10 year to 3 month: 0.60%" in outlook.facts_text(collect(store, ASSETS, PARAMS))


def test_wave_c_down_says_that_it_expects_long(store, monkeypatch):
    falling = make_count("zigzag", -1, "C", [900, 500, 700], [300, 200, 100], 50, bias="long")
    monkeypatch.setattr(verdict.scan, "analyze", lambda symbol, bars, params: analysis_for(falling, 400, symbol))
    assert "count expects Long" in outlook.facts_text(facts_for(store))
    neutral = make_count("zigzag", -1, "C", [900, 500, 700], [300, 200, 100], 50, bias="neutral")
    monkeypatch.setattr(verdict.scan, "analyze", lambda symbol, bars, params: analysis_for(neutral, 400, symbol))
    assert "count without clear direction" in outlook.facts_text(facts_for(store))
