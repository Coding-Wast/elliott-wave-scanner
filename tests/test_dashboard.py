import sys
import time
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_verdict import bars_until
from test_zones_report import OPEN_LIMITS, analysis_for, make_count

from elliott_scanner import dashboard, outlook, report, verdict
from elliott_scanner.config import Asset
from elliott_scanner.dashboard import DailyRun, Scanner, create_app, stand_text, versioned_index
from elliott_scanner.report import Position
from elliott_scanner.store import Store

ASSETS = [Asset("L", "Long asset", "a", "yahoo", "First"), Asset("BTC/USDT", "Bitcoin", "b", "binance", "Second")]
LOCAL = "http://127.0.0.1"


@pytest.fixture
def scanner(tmp_path):
    days = pd.date_range("2024-01-01", periods=30, freq="D")
    bars = pd.DataFrame(
        {"open": 100.0, "high": 110.0, "low": 90.0, "close": 105.0, "volume": 1.0}, index=days
    )
    store = Store(tmp_path / "market.sqlite")
    store.upsert("L", bars)
    store.close()
    scanner = Scanner(ASSETS, OPEN_LIMITS, tmp_path / "market.sqlite")
    count = make_count("impulse", 1, "2", [100, 200, 160], [260, 322, 422], 100)
    scanner.analyses = {"L": analysis_for(count, 160, "L")}
    return scanner


@pytest.fixture
def client(scanner):
    return TestClient(create_app(scanner, [Position("L", 150, 2)]), base_url=LOCAL)


def test_overview_lists_every_active_signal(client, scanner):
    count = make_count("impulse", 1, "2", [100, 200, 140], [260, 322, 422], 100)
    scanner.analyses = {"L": analysis_for(count, 140, "L")}
    first = client.get("/api/overview").json()["sections"][0]
    assert [row["symbol"] for row in first["entries"]] == ["L"]
    assert first["entries"][0]["name"] == "Long asset"
    assert first["entries"][0]["text"].startswith("Long entry")
    assert first["exits"] == []


def test_overview_groups_by_section(client):
    data = client.get("/api/overview").json()
    assert [section["title"] for section in data["sections"]] == ["First", "Second"]
    assert data["sections"][0]["long"][0]["symbol"] == "L"
    assert data["sections"][1]["long"] == []
    spark = data["sections"][0]["long"][0]["spark"]
    assert spark["closes"][-1] == 105.0
    assert spark["change"] == "+0.0%"
    assert (data["counted"], data["total"]) == (1, 2)
    assert data["positions"][0]["gain"] == "+6.7%"


def test_overview_shows_the_date_of_each_market(client, scanner):
    count = make_count("impulse", 1, "2", [100, 200, 160], [260, 322, 422], 100)
    stock = analysis_for(count, 160, "L")
    day, next_day = f"{stock.as_of:%Y-%m-%d}", f"{stock.as_of + pd.Timedelta(days=1):%Y-%m-%d}"
    coin = replace(stock, symbol="BTC/USDT", as_of=stock.as_of + pd.Timedelta(days=1))
    assert stand_text(ASSETS, {"L": stock, "BTC/USDT": coin}) == f"Exchanges {day} · Crypto {next_day}"
    assert stand_text(ASSETS, {}) is None
    scanner.analyses = {"L": stock}
    assert client.get("/api/overview").json()["sections"][0]["long"][0]["asOf"] == day


def save_quotes(scanner, found) -> None:
    store = Store(scanner.database)
    store.save_quotes(found)
    store.close()


def test_pages_show_stored_quotes_that_are_newer_than_the_close(client, scanner):
    newer = pd.Timestamp("2024-02-05 12:00", tz="UTC")
    save_quotes(scanner, {"L": (115.5, newer), "BTC/USDT": (1.0, newer)})
    rows = client.get("/api/overview").json()["quotes"]
    assert set(rows) == {"L"}  # there is no stored close for BTC
    assert (rows["L"]["price"], rows["L"]["change"]) == ("115.50", "+10.0%")
    assert set(client.get("/api/asset", params={"symbol": "L"}).json()["quotes"]) == {"L"}


def test_quote_of_the_stored_day_stays_hidden(client, scanner):
    save_quotes(scanner, {"L": (115.5, pd.Timestamp("2024-01-30 12:00", tz="UTC"))})
    assert client.get("/api/overview").json()["quotes"] == {}
    assert client.get("/api/asset", params={"symbol": "L"}).json()["quotes"] == {}


def test_asset_detail_has_bars_and_scenario(client):
    data = client.get("/api/asset", params={"symbol": "l"}).json()
    assert data["symbol"] == "L" and len(data["bars"]) == 30
    scenario = data["scenarios"][0]
    assert scenario["title"] == "Primary scenario"
    assert scenario["zone"]["side"] == "long"
    assert [point["label"] for point in scenario["points"]][-1] == "2"


def test_weekly_detail_keeps_points_on_existing_bars(client):
    data = client.get("/api/asset", params={"symbol": "L", "timeframe": "1w"}).json()
    times = {bar["time"] for bar in data["bars"]}
    points = [point["time"] for point in data["scenarios"][0]["points"]]
    assert set(points) <= times
    assert points == sorted(set(points))


def test_unknown_and_empty_assets_give_404(client):
    assert client.get("/api/asset", params={"symbol": "XYZ"}).status_code == 404
    assert client.get("/api/asset", params={"symbol": "BTC"}).status_code == 404


def test_foreign_host_is_rejected(scanner):
    foreign = TestClient(create_app(scanner, []), base_url="http://evil.example")
    assert foreign.get("/api/overview").status_code == 400


def test_refresh_needs_the_dashboard_header(client, scanner):
    scanner.start = lambda load_prices: True
    assert client.post("/api/refresh").status_code == 403
    assert client.post("/api/refresh", headers={"X-Requested-With": "dashboard"}).status_code == 200


def test_second_refresh_is_refused(client, scanner):
    scanner.start = lambda load_prices: False
    assert client.post("/api/refresh", headers={"X-Requested-With": "dashboard"}).status_code == 409


def test_failed_run_reports_the_error_and_can_restart(scanner, monkeypatch):
    def fail(*args):
        raise ValueError("broken")

    monkeypatch.setattr("elliott_scanner.dashboard.scan.scan_assets", fail)
    scanner.step = "Counting"
    scanner.run(load_prices=False)
    assert scanner.status() == {"step": None, "error": "broken"}


def test_new_bars_from_another_process_trigger_a_scan(scanner):
    started = []
    scanner.start = lambda load_prices: started.append(load_prices)
    scanner.rescan_if_changed()
    assert started == []  # nothing to compare before the first run
    scanner.bars_seen = 30
    scanner.rescan_if_changed()
    assert started == []
    scanner.bars_seen = 29
    scanner.rescan_if_changed()
    assert started == [False]


def test_detail_and_overview_show_fundamentals(client, scanner):
    store = Store(scanner.database)
    store.save_fundamentals("L", "2026-11-06T12:00:00+00:00", {"kind": "stock", "pe": 15.0, "roe": 0.2})
    store.save_comments("2026-11-06", {"L": "Solide."})
    store.close()
    assert client.get("/api/overview").json()["sections"][0]["long"][0]["basis"] == "not enough data"
    data = client.get("/api/asset", params={"symbol": "L"}).json()["fundamentals"]
    assert data["comment"] == "Solide."
    assert ["P/E", "15.0"] in data["rows"]


def test_comment_needs_the_dashboard_header(client):
    assert client.post("/api/comment", params={"symbol": "L"}).status_code == 403
    answer = client.post("/api/comment", params={"symbol": "L"}, headers={"X-Requested-With": "dashboard"})
    assert answer.json() == {"comment": None}


def test_index_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200 and "Elliott Wave Scanner" in response.text


def test_report_page_is_available_and_cached(client, scanner, monkeypatch):
    first = client.get("/api/report").json()
    assert first["version"] == scanner.params["version"] and first["versions"] == []
    monkeypatch.setattr("elliott_scanner.dashboard.reporting.overview", lambda *args: pytest.fail("neu gerechnet"))
    assert client.get("/api/report").json() == first


def test_page_names_the_version_of_its_files(client):
    html = client.get("/").text
    assert "/static/app.js?v=" in html and "/static/style.css?v=" in html


def test_daily_button_starts_one_run_at_a_time(scanner, tmp_path):
    log = tmp_path / "daily.log"
    run = DailyRun(log, [sys.executable, "-c", "import time; print('run'); time.sleep(1)"])
    client = TestClient(create_app(scanner, [], run), base_url=LOCAL)
    headers = {"X-Requested-With": "dashboard"}
    assert client.get("/api/status").json()["daily"] == {"state": None}
    assert client.post("/api/daily").status_code == 403
    assert client.post("/api/daily", headers=headers).json()["state"] == "running"
    assert client.post("/api/daily", headers=headers).status_code == 409
    run.process.wait(timeout=10)
    time.sleep(0.1)
    assert client.get("/api/status").json()["daily"]["state"] == "done"
    text = log.read_text(encoding="utf-8")
    assert "Dashboard" in text and "run" in text


# Outlook

OUTLOOK_ASSETS = [Asset("^GDAXI", "DAX", "indices", "yahoo", "Indices"), Asset("^GSPC", "S&P 500", "indices", "yahoo", "Indices")]


@pytest.fixture
def outlook_scanner(tmp_path):
    store = Store(tmp_path / "market.sqlite")
    for symbol in ("^GDAXI", "^GSPC"):
        store.upsert(symbol, bars_until("2026-12-14", periods=900))
    store.close()
    return Scanner(OUTLOOK_ASSETS, OPEN_LIMITS, tmp_path / "market.sqlite")


def outlook_of(scanner) -> dict:
    response = TestClient(create_app(scanner, []), base_url=LOCAL).get("/api/outlook")
    assert response.status_code == 200
    return response.json()


def test_outlook_before_the_first_run_shows_the_stored_text(outlook_scanner):
    store = Store(outlook_scanner.database)
    store.save_outlook("2026-12-11", {"text": "Lage", "news": []})
    store.close()
    data = outlook_of(outlook_scanner)
    assert (data["ready"], data["markets"]) == (False, [])
    assert data["text"] == {"day": "2026-12-11", "text": "Lage", "news": [], "stale": True}


def test_outlook_lists_the_markets_in_fixed_order(outlook_scanner, monkeypatch):
    short = make_count("impulse", -1, "2", [900, 500, 700], [300, 200, 100], 2000)
    monkeypatch.setattr(verdict.scan, "analyze", lambda symbol, bars, params: None if symbol == "^GDAXI" else analysis_for(short, 600, symbol))
    store = Store(outlook_scanner.database)
    store.upsert("^GSPC", bars_until("2026-12-14", periods=900, closes=range(1900, 1000, -1)))
    outlook_scanner.facts = outlook.collect(store, OUTLOOK_ASSETS, OPEN_LIMITS)
    store.close()

    data = outlook_of(outlook_scanner)

    assert data["ready"] is True and data["text"] is None
    spx, dax = data["markets"]
    assert (spx["symbol"], dax["symbol"]) == ("^GSPC", "^GDAXI")
    assert (spx["verdict"], spx["label"]) == ("short", "Short (defensive)")
    assert spx["hint"].startswith("Short as long as the weekly close stays below ")
    assert {point["time"] for point in spx["points"]} <= {bar["time"] for bar in spx["bars"]}
    assert spx["points"]
    assert spx["wave"].startswith("count expects Short: Impulse down")
    assert (dax["wave"], dax["points"], dax["label"]) == (None, [], "Wait")
    assert dax["hint"] == "The count has to show a direction first."
    assert [row["label"] for row in data["history"]["rows"]] == ["Long", "Wait", "Short (defensive)"]


def test_failing_outlook_keeps_the_scan(outlook_scanner, monkeypatch):
    def fail(*args):
        raise RuntimeError("broken")

    monkeypatch.setattr(outlook, "collect", fail)
    count = make_count("impulse", 1, "2", [100, 200, 160], [260, 322, 422], 100)
    monkeypatch.setattr(dashboard.scan, "scan_assets", lambda *args: [analysis_for(count, 160, "^GSPC")])
    outlook_scanner.run(load_prices=False)
    assert outlook_scanner.analyses and outlook_scanner.facts is None
    assert outlook_scanner.status()["error"] == "Outlook: broken"


def test_run_fills_the_outlook(outlook_scanner):
    outlook_scanner.run(load_prices=False)
    assert [item.symbol for item in outlook_scanner.facts.verdicts] == ["^GSPC", "^GDAXI"]
    assert outlook_of(outlook_scanner)["ready"] is True


def test_outlook_is_the_first_tab(client):
    page = client.get("/").text
    assert page.index('id="tab-outlook" href="#/"') < page.index('id="tab-scanner" href="#/scanner"')


def test_page_offers_the_four_themes():
    html = versioned_index()
    for value, label in (("", "Automatic"), ("light", "Light"), ("dark", "Dark"), ("terminal", "Terminal")):
        assert f'<option value="{value}">{label}</option>' in html
    assert html.index("localStorage") < html.index("style.css")  # no flash of the wrong colors


def test_page_has_the_comparison_tab():
    assert '<a id="tab-compare" href="#/compare">Compare</a>' in versioned_index()


def test_page_carries_the_hobby_project_notice():
    html = Path(dashboard.__file__).with_name("static").joinpath("index.html").read_text(encoding="utf-8")
    assert report.HOBBY_NOTE in html and report.FOOTNOTE.startswith(report.HOBBY_NOTE)
    assert "not financial advice" in report.HOBBY_NOTE and "no reliable edge" in report.HOBBY_NOTE
