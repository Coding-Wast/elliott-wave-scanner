import json
import subprocess
from datetime import date

import pandas as pd
import pytest

from elliott_scanner import bot, comment, fundamentals
from elliott_scanner.report import NOTE_HINT, basis_rows, basis_text
from elliott_scanner.config import Asset, load_params
from elliott_scanner.store import Store

YEARS = [pd.Timestamp("2025-12-31"), pd.Timestamp("2024-12-31")]


def frame(rows):
    return pd.DataFrame(rows, index=YEARS).T


GOOD_INCOME = frame({"Net Income": [20, 10], "Total Revenue": [200, 150], "Gross Profit": [100, 60]})
GOOD_BALANCE = frame({
    "Total Assets": [100, 100], "Long Term Debt": [10, 20], "Current Assets": [60, 50],
    "Current Liabilities": [20, 25], "Ordinary Shares Number": [10, 10],
})
GOOD_CASH = frame({"Operating Cash Flow": [30, 20]})


def stock(**changes):
    return {
        "kind": "stock", "sector": "Technology", "pe": 15.0, "pb": 2.0, "dividendYield": 1.2, "margin": 0.2,
        "roe": 0.2, "debtToEquity": 50.0, "revenueGrowth": 0.1, "piotroski": {"passed": 8, "tests": 9}, **changes,
    }


def test_piotroski_passes_all_nine_tests():
    assert fundamentals.piotroski(GOOD_INCOME, GOOD_BALANCE, GOOD_CASH) == {"passed": 9, "tests": 9}


def test_piotroski_skips_what_banks_do_not_report():
    income = GOOD_INCOME.drop("Gross Profit")
    balance = GOOD_BALANCE.drop(["Current Assets", "Current Liabilities"])
    assert fundamentals.piotroski(income, balance, GOOD_CASH) == {"passed": 7, "tests": 7}


def test_piotroski_needs_enough_data():
    assert fundamentals.piotroski(pd.DataFrame(), pd.DataFrame(), pd.DataFrame()) is None


def test_finite_drops_text_and_nan():
    assert fundamentals.finite("Infinity") is None
    assert fundamentals.finite(float("nan")) is None
    assert fundamentals.finite(1) == 1.0


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, "good"),
        ({"roe": 0.01, "revenueGrowth": -0.1, "pe": 40.0, "debtToEquity": 300.0, "piotroski": None}, "weak"),
        ({"revenueGrowth": 0.02, "debtToEquity": 150.0, "piotroski": {"passed": 5, "tests": 9}}, "average"),
        ({"roe": None, "revenueGrowth": None, "piotroski": None}, "not enough data"),
    ],
)
def test_rate(changes, expected):
    assert fundamentals.rate(stock(**changes), 20.0) == expected


def test_debt_does_not_count_against_banks():
    bank = stock(sector="Financial Services", debtToEquity=900.0, roe=0.1, revenueGrowth=0.02, pe=18.0,
                 piotroski={"passed": 5, "tests": 7})
    assert fundamentals.rate(bank, 20.0) != "weak"


def test_sector_median_needs_enough_members():
    entries = [stock(pe=float(pe)) for pe in (10, 20, 30, 40, 50)] + [stock(sector="Energy"), stock(pe=-5.0)]
    assert fundamentals.sector_medians(entries) == {"Technology": 30.0}


def test_is_stale_after_a_week():
    now = pd.Timestamp("2026-11-06T12:00:00+00:00").to_pydatetime()
    assert fundamentals.is_stale(None, now)
    assert fundamentals.is_stale("2026-10-30T11:00:00+00:00", now)
    assert not fundamentals.is_stale("2026-11-01T12:00:00+00:00", now)


def test_notes_combine_data_rating_and_comment(tmp_path):
    store = Store(tmp_path / "market.sqlite")
    store.save_fundamentals("A", "2026-11-06T12:00:00+00:00", stock())
    store.save_fundamentals("C", "2026-11-06T12:00:00+00:00", {"kind": "crypto", "rank": 3})
    store.save_comments("2026-11-06", {"A": "Solid figures."})
    notes = fundamentals.notes(store)
    store.close()
    assert notes["A"]["rating"] == "good"
    assert notes["A"]["comment"] == "Solid figures."
    assert notes["A"]["fetched"] == "2026-11-06"
    assert "rating" not in notes["C"]


def test_update_keeps_going_after_a_failed_value(tmp_path, monkeypatch):
    from elliott_scanner.config import Asset

    def fetch(symbol):
        if symbol == "BAD":
            raise ValueError("broken")
        return stock()

    monkeypatch.setattr(fundamentals, "fetch_stock", fetch)
    assets = [Asset("BAD", "", "g", "yahoo"), Asset("OK", "", "g", "yahoo"), Asset("^IDX", "", "g", "yahoo")]
    store = Store(tmp_path / "market.sqlite")
    assert fundamentals.update(store, assets, pause=0) == 1
    assert set(store.load_fundamentals()) == {"OK"}
    assert fundamentals.update(store, assets[1:2], pause=0) == 0  # freshly loaded, nothing to do
    store.close()


def test_funds_are_skipped(tmp_path, monkeypatch):
    from elliott_scanner.config import Asset

    monkeypatch.setattr(fundamentals, "fetch_stock", lambda symbol: None)
    store = Store(tmp_path / "market.sqlite")
    assert fundamentals.update(store, [Asset("GLD", "", "g", "yahoo")], pause=0) == 0
    assert store.load_fundamentals() == {}
    store.close()


def test_basis_text_shows_the_comparison_and_marks_gaps():
    note = {**stock(pe=30.5), "sectorPe": 24.0, "rating": "good"}
    assert basis_text(note) == "Fundamentals: good | P/E 30.5 (sector 24.0) | F-score 8/9 | ROE 20.0%"
    gaps = {"kind": "stock", "rating": "not enough data", "pe": None, "piotroski": None, "roe": None}
    assert basis_text(gaps) == "Fundamentals: not enough data | P/E n/a | F-score n/a | ROE n/a"


def test_basis_text_for_crypto_has_no_rating():
    note = {"kind": "crypto", "rank": 18, "athDrawdown": -0.94, "dilution": 1.2}
    assert basis_text(note) == "Fundamentals: rank 18 | -94.0% to the high | dilution 1.20x"


def test_basis_rows_list_missing_values():
    rows = dict(basis_rows({**stock(margin=None), "sectorPe": None, "rating": "good"}))
    assert rows["Net margin"] == "n/a"
    assert rows["Sector P/E"] == "n/a"
    assert rows["Dividend yield"] == "1.2%"


def fake_run(monkeypatch, result=None, error=None):
    calls = []

    def run(command, **options):
        calls.append((command, options))
        if error:
            raise error
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps({"result": result}))

    monkeypatch.setattr(comment.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(comment.subprocess, "run", run)
    return calls


def test_comment_uses_no_tools_and_keeps_only_known_symbols(monkeypatch):
    calls = fake_run(monkeypatch, '```json\n{"A": " Text. ", "X": "fremd", "B": 3}\n```')
    assert comment.write({"A": {"pe": 1}, "B": {"pe": 2}}) == {"A": "Text."}
    command, options = calls[0]
    assert command[command.index("--tools") + 1] == ""
    assert command[command.index("--model") + 1] == comment.MODEL
    assert '"pe": 1' in options["input"]


@pytest.mark.parametrize(
    "error", [subprocess.TimeoutExpired("claude", 1), subprocess.CalledProcessError(1, "claude"), OSError("weg")]
)
def test_comment_failure_is_not_fatal(monkeypatch, error):
    fake_run(monkeypatch, error=error)
    assert comment.write({"A": {}}) == {}


def test_broken_comment_output_is_not_fatal(monkeypatch):
    fake_run(monkeypatch, "no data")
    assert comment.write({"A": {}}) == {}


def test_comment_without_claude_is_skipped(monkeypatch):
    monkeypatch.setattr(comment.shutil, "which", lambda name: None)
    assert comment.write({"A": {}}) == {}


def test_facts_hide_internal_fields():
    assert comment.facts("Name", {"pe": 1.0, "roe": None, "comment": "alt", "fetched": "x"}) == {"name": "Name", "pe": 1.0}


def test_refresh_only_asks_for_stale_comments(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(comment, "write", lambda items: asked.append(set(items)) or {s: "neu" for s in items})
    today = date.today().isoformat()
    notes = {"A": {"commentDay": today, "comment": "frisch"}, "B": {"commentDay": None}, "C": {"commentDay": "2020-01-01"}}
    store = Store(tmp_path / "market.sqlite")
    comment.refresh(store, {"A": "a", "B": "b", "C": "c", "D": "n/a"}, notes)
    assert asked == [{"B", "C"}]
    assert notes["B"]["comment"] == "neu" and notes["A"]["comment"] == "frisch"
    assert store.load_comments()["C"]["text"] == "neu"
    store.close()


def test_check_loads_missing_basis_and_marks_the_source(tmp_path, monkeypatch):
    monkeypatch.setattr(fundamentals, "fetch_stock", lambda symbol: stock())
    monkeypatch.setattr(comment, "write", lambda items: {"X": "Solid figures."})
    path = tmp_path / "market.sqlite"
    Store(path).close()
    text = bot.check("X", [Asset("X", "Asset", "g", "yahoo")], load_params(), path)
    assert "Fundamentals: " in text and "Solid figures." in text
    assert text.endswith(NOTE_HINT)
