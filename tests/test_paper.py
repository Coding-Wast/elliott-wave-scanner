import sqlite3
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_zones_report import OPEN_LIMITS, analysis_for, make_count

from elliott_scanner import backup, paper
from elliott_scanner.config import Asset
from elliott_scanner.dashboard import Scanner, create_app
from elliott_scanner.scan import Analysis
from elliott_scanner.store import Store

NOW = datetime(2024, 1, 2, 12, 0)
DAYS = pd.bdate_range("2024-01-01", periods=6)  # Mon 01-01 to Mon 01-08


def frame(rows, days=DAYS):
    bars = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=days[: len(rows)])
    return bars.assign(volume=1.0)


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path / "market.sqlite")
    result.upsert("EURUSD=X", frame([(1.25, 1.25, 1.25, 1.25)] * 6))
    result.save_depots([{"name": name, "label": label, "capital": 10_000.0, "started": "2024-01-01"}
                        for name, label in paper.DEPOTS.items()])
    yield result
    result.close()


def order(store, start="2024-01-02", **fields):
    store.insert_trades([paper.new_trade("you", fields.pop("symbol", "L"), fields.pop("side", "long"),
                                         fields.pop("quantity", 10.0), start, NOW, **fields)])
    return store.load_trades()[-1]


def trade(store):
    return store.load_trades()[-1]


def test_currency_follows_the_exchange():
    assert [paper.currency(s) for s in ("SAP.DE", "AIR.PA", "0700.HK", "^HSI", "^GDAXI", "AAPL", "BTC/USDT")] == [
        "EUR", "EUR", "HKD", "HKD", "EUR", "USD", "USD"]


@pytest.mark.parametrize("kind, side, level, bar, expected", [
    ("market", "long", None, (100, 105, 95), 100),
    ("limit", "long", 97, (100, 105, 95), 97),
    ("limit", "long", 102, (100, 105, 95), 100),  # gap below the limit: filled at the open
    ("limit", "long", 90, (100, 105, 95), None),
    ("stop", "long", 104, (100, 105, 95), 104),
    ("stop", "long", 98, (100, 105, 95), 100),
    ("limit", "short", 104, (100, 105, 95), 104),
    ("stop", "short", 96, (100, 105, 95), 96),
    ("stop", "short", 90, (100, 105, 95), None),
])
def test_fill_price(kind, side, level, bar, expected):
    assert paper.fill_price({"kind": kind, "side": side, "price": level}, *bar) == expected


def test_market_order_fills_on_the_bar_after_the_order_day(store):
    store.upsert("L", frame([(100, 100, 100, 100), (101, 101, 101, 101), (110, 112, 108, 111)]))
    order(store, start="2024-01-02")
    paper.process(store)
    done = trade(store)
    assert (done["status"], done["entry_date"], done["entry_price"], done["entry_fx"]) == ("position", "2024-01-03", 110, 1.25)
    depot = store.load_depots()[0]
    # 10 shares at 110 USD with 1.25 USD per euro are 880 euro, plus 0.1% costs
    assert paper.cash(depot["capital"], store.load_trades()) == pytest.approx(10_000 - 880 * 1.001)


def test_processing_twice_books_nothing_twice(store):
    store.upsert("L", frame([(100, 100, 100, 100)] * 4))
    order(store, start="2024-01-01", stop_loss=50.0)
    assert paper.process(store) == 1
    assert paper.process(store) == 0
    assert trade(store)["bars_held"] == 3


def test_stop_wins_when_stop_and_target_share_a_bar(store):
    store.upsert("L", frame([(100, 100, 100, 100), (100, 100, 100, 100), (100, 120, 80, 100)]))
    order(store, start="2024-01-01", stop_loss=90.0, take_profit=110.0)
    paper.process(store)
    done = trade(store)
    assert (done["status"], done["exit_reason"], done["exit_price"], done["exit_date"]) == ("closed", "stop", 90, "2024-01-03")


def test_short_gains_when_the_price_falls(store):
    store.upsert("L", frame([(100, 100, 100, 100), (100, 100, 100, 100), (95, 96, 79, 80)]))
    order(store, start="2024-01-01", side="short", take_profit=80.0)
    paper.process(store)
    done = trade(store)
    assert (done["exit_reason"], done["exit_price"]) == ("target", 80)
    assert paper.trade_return(done) == pytest.approx(0.2 - 0.002)
    # collateral 800 euro, profit 160 euro, minus costs on entry and exit
    assert paper.exit_proceeds(done) - paper.entry_cost(done) == pytest.approx(160 - 0.8 - 0.64)


def test_order_without_enough_money_is_rejected(store):
    store.upsert("L", frame([(100, 100, 100, 100)] * 3))
    order(store, start="2024-01-01", quantity=1000.0)
    paper.process(store)
    done = trade(store)
    assert (done["status"], done["exit_reason"], done["entry_date"]) == ("closed", "rejected", None)


def test_limit_order_expires(store):
    store.upsert("L", frame([(100, 100, 100, 100)] * 4))
    order(store, start="2024-01-01", kind="limit", price=90.0, valid_until="2024-01-02")
    paper.process(store)
    assert (trade(store)["status"], trade(store)["exit_reason"]) == ("closed", "expired")


def test_sale_happens_at_the_next_open(store):
    store.upsert("L", frame([(100, 100, 100, 100)] * 3))
    order(store, start="2024-01-01")
    paper.process(store)
    paper.request_close(store, trade(store)["id"], date(2024, 1, 3))
    store.upsert("L", frame([(100, 100, 100, 100)] * 3 + [(105, 106, 104, 105)]))
    paper.process(store)
    done = trade(store)
    assert (done["exit_reason"], done["exit_price"], done["exit_date"]) == ("manual", 105, "2024-01-04")


def test_scanner_depot_holding_ends_after_its_maximum(store):
    store.upsert("L", frame([(100, 100, 100, 100)] * 6))
    order(store, start="2024-01-01", max_bars=3)
    paper.process(store)
    assert (trade(store)["exit_reason"], trade(store)["exit_date"]) == ("timeout", "2024-01-04")


def test_waits_for_the_exchange_rate(store):
    store.conn.execute("DELETE FROM bars WHERE symbol = 'EURUSD=X'")
    store.upsert("L", frame([(100, 100, 100, 100)] * 3))
    order(store, start="2024-01-01")
    paper.process(store)
    assert trade(store)["status"] == "order"


def wave_two(day, symbol="L", price=140.0):
    count = make_count("impulse", 1, "2", [100, 200, price], [260, 322, 422], 100)
    analysis = analysis_for(count, price, symbol)
    return Analysis(symbol, day, price, analysis.primary, None)


def test_scanner_places_an_order_per_signal_and_skips_what_it_holds(store):
    store.upsert("L", frame([(140, 140, 140, 140)] * 3))
    analyses = [wave_two(DAYS[2])]
    assert paper.place_scanner_orders(store, analyses, OPEN_LIMITS, NOW) == 2  # list and zone
    placed = {row["depot"]: row for row in store.load_trades()}
    order = placed["watchlist"]
    assert (order["side"], order["stop_loss"], order["take_profit"], order["start"]) == ("long", 100, 260, "2024-01-03")
    assert order["quantity"] * 140 / 1.25 == pytest.approx(500)  # 5% of 10,000 euro
    assert order["scanner_count"]["wave"] == "2"
    assert paper.place_scanner_orders(store, analyses, OPEN_LIMITS, NOW) == 0


def test_touch_tells_which_count_was_right():
    bars = frame([(100, 100, 100, 100), (100, 130, 95, 120), (100, 100, 70, 80)])
    assert paper.touch(bars, "2024-01-01", 125, 90) == ("confirmed", "2024-01-02")
    assert paper.touch(bars, "2024-01-01", 140, 90) == ("refuted", "2024-01-03")
    assert paper.touch(bars, "2024-01-01", 140, 60) == ("open", None)
    assert paper.touch(bars, "2024-01-01", 75, 135) == ("confirmed", "2024-01-03")


def test_curve_starts_at_zero_and_follows_the_position(store):
    store.upsert("L", frame([(100, 100, 100, 100), (100, 100, 100, 100), (100, 100, 100, 150)]))
    order(store, start="2024-01-01")
    paper.process(store)
    data = paper.overview(store, {"L": "Long asset"})
    points = data["curves"]["you"]
    assert points[0] == {"time": "2024-01-01", "value": 0.0}
    # 10 shares rise by 50 USD, that is 400 euro on 10,000
    assert points[2]["value"] == pytest.approx(4.0 - 0.008, abs=0.001)
    assert data["depots"][0]["positions"][0]["gain"] == "+50.0%"


def test_backup_keeps_the_depot_and_old_backups_still_restore(store, tmp_path):
    order(store)
    target = backup.write(store, tmp_path / "sicherung", date(2024, 1, 2))
    copy = Store(target)
    assert len(copy.load_trades()) == 1 and len(copy.load_depots()) == len(paper.DEPOTS)
    copy.conn.execute("DROP TABLE paper_trades")
    copy.conn.commit()
    copy.close()
    fresh = Store(tmp_path / "neu.sqlite")
    fresh.restore_from(target)
    assert len(fresh.load_depots()) == len(paper.DEPOTS)
    fresh.close()


@pytest.fixture
def client(tmp_path):
    database = tmp_path / "market.sqlite"
    store = Store(database)
    store.upsert("L", frame([(140, 140, 140, 140)] * 3))
    store.upsert("EURUSD=X", frame([(1.25, 1.25, 1.25, 1.25)] * 3))
    store.close()
    scanner = Scanner([Asset("L", "Long asset", "a", "yahoo", "First")], OPEN_LIMITS, database)
    scanner.analyses = {"L": wave_two(DAYS[2])}
    return TestClient(create_app(scanner, []), base_url="http://127.0.0.1")


HEADERS = {"X-Requested-With": "dashboard"}


def test_browser_checks_for_new_files(client):
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"


def test_dashboard_runs_the_depot(client):
    assert client.get("/api/depot").json()["depots"] == []
    assert client.post("/api/depot/start", json={"capital": "5000"}).status_code == 403
    assert client.post("/api/depot/start", json={"capital": "5000"}, headers=HEADERS).status_code == 200
    assert client.post("/api/depot/start", json={"capital": "5000"}, headers=HEADERS).status_code == 400

    form = {"symbol": "L", "side": "long", "kind": "limit", "price": "130", "quantity": "2",
            "stopLoss": "120", "takeProfit": "200", "wave": "2", "invalidation": "100", "target": "260"}
    assert client.post("/api/depot/order", json={**form, "kind": "limit", "price": ""}, headers=HEADERS).status_code == 400
    assert client.post("/api/depot/order", json={**form, "takeProfit": "110"}, headers=HEADERS).status_code == 400
    assert client.post("/api/depot/order", json=form, headers=HEADERS).status_code == 200

    data = client.get("/api/depot").json()
    mine = data["depots"][0]
    assert (mine["label"], mine["value"], len(mine["orders"])) == ("You","€5,000", 1)
    assert mine["orders"][0]["kind"] == "Limit"
    row = data["counts"]["rows"][0]
    assert (row["own"], row["ownResult"], row["agree"]) == ("wave 2, Long", "open", True)

    trade_id = mine["orders"][0]["id"]
    assert client.post(f"/api/depot/close?id={trade_id}", headers=HEADERS).status_code == 400
    assert client.post(f"/api/depot/cancel?id={trade_id}", headers=HEADERS).status_code == 200
    assert client.get("/api/depot").json()["depots"][0]["closed"][0]["reason"] == "cancelled"


def test_proposal_follows_the_entry_zone():
    above = wave_two(DAYS[2], price=160.0).primary  # zone 121.4 to 150: limit at its upper edge
    assert paper.proposal(above) | {"basis": None} == {
        "side": "long", "kind": "limit", "price": 150.0, "stopLoss": 100.0, "takeProfit": 260.0, "reference": 150.0, "basis": None}
    inside = paper.proposal(wave_two(DAYS[2], price=140.0).primary)
    assert (inside["kind"], inside["price"], inside["reference"]) == ("market", None, 140.0)


def test_proposal_is_dropped_when_the_target_is_behind_the_price():
    count = make_count("impulse", 1, "2", [100, 200, 140], [130], 100)
    assert paper.proposal(analysis_for(count, 140, "L").primary) is None


def test_adopted_order_keeps_its_source(store):
    store.upsert("L", frame([(100, 100, 100, 100)] * 2))
    form = {"side": "long", "kind": "market", "quantity": "1", "source": "Primary scenario"}
    assert paper.user_order(store, "L", form, None, NOW)["source"] == "Primary scenario"
    assert paper.user_order(store, "L", {**form, "source": "erfunden"}, None, NOW)["source"] is None


def test_sources_are_counted_apart(store):
    store.upsert("L", frame([(100, 100, 100, 100)] * 2 + [(100, 100, 100, 110)]))
    order(store, start="2024-01-01")
    order(store, start="2024-01-01", source="Primary scenario")
    paper.process(store)
    rows = paper.overview(store, {})["depots"][0]["sources"]
    assert [(row["source"], row["trades"], row["average"]) for row in rows] == [
        ("own", 1, "+9.8%"), ("Primary scenario", 1, "+9.8%")]


def test_older_database_gets_the_source_column(tmp_path):
    path = tmp_path / "alt.sqlite"
    Store(path).close()
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE paper_trades DROP COLUMN source")
    conn.commit()
    conn.close()
    store = Store(path)
    assert "source" in store.columns("main", "paper_trades")
    store.close()


def test_backup_without_the_source_column_still_restores(store, tmp_path):
    order(store)
    target = backup.write(store, tmp_path / "sicherung", date(2024, 1, 2))
    copy = Store(target)
    copy.conn.execute("ALTER TABLE paper_trades DROP COLUMN source")
    copy.conn.commit()
    copy.close()
    fresh = Store(tmp_path / "neu.sqlite")
    fresh.restore_from(target)
    assert fresh.load_trades()[0]["source"] is None
    fresh.close()


def line_bars(first, last, days=300):
    closes = np.linspace(first, last, days)
    index = pd.bdate_range(end=DAYS[-1], periods=days)
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1.0}, index=index)


RULE_ASSETS = [Asset("UP", "Up", "sp100", "yahoo"), Asset("DOWN", "Down", "dax", "yahoo"),
               Asset("^GSPC", "Index", "indices", "yahoo")]


def test_reading_tells_trend_and_strength():
    up = paper.reading(RULE_ASSETS[0], line_bars(100, 200))
    assert (up.trend, up.momentum > 0, up.trend_score > 0) == ("long", True, True)
    down = paper.reading(RULE_ASSETS[1], line_bars(200, 100))
    assert down.trend == "short"
    index = paper.reading(RULE_ASSETS[2], line_bars(100, 200))
    assert index.momentum is None  # relative strength among stocks only
    assert paper.reading(RULE_ASSETS[0], line_bars(100, 200, days=150)) is None


def test_rule_depots_buy_and_sell_by_their_rule(store, monkeypatch):
    for asset, (first, last) in zip(RULE_ASSETS, [(100, 200), (200, 100), (100, 150)]):
        store.upsert(asset.symbol, line_bars(first, last))
    monkeypatch.setattr(paper, "BUY_RANK", 1)
    monkeypatch.setattr(paper, "HOLD_RANK", 1)
    assert paper.place_rule_orders(store, RULE_ASSETS, NOW) == (4, 0)
    placed = {(row["depot"], row["symbol"]): row for row in store.load_trades()}
    assert {key: row["side"] for key, row in placed.items()} == {
        ("trend", "UP"): "long", ("trend", "DOWN"): "short", ("trend", "^GSPC"): "long", ("strength", "UP"): "long"}
    assert placed[("trend", "UP")]["stop_loss"] is None and placed[("trend", "UP")]["max_bars"] is None

    store.upsert("DOWN", line_bars(100, 300))  # turns up: no short any more, and stronger than UP
    assert paper.place_rule_orders(store, RULE_ASSETS, NOW) == (1, 2)
    after = {(row["depot"], row["symbol"], row["status"], row["exit_reason"]) for row in store.load_trades()}
    assert ("trend", "DOWN", "closed", "cancelled") in after
    assert ("strength", "UP", "closed", "cancelled") in after
    assert ("strength", "DOWN", "order", None) in after


def test_position_leaves_at_the_next_open(store):
    store.upsert("UP", line_bars(100, 200))
    order(store, start="2023-12-01")
    trade_row = {**trade(store), "status": "position", "entry_date": "2024-01-02", "entry_price": 190.0, "entry_fx": 1.25}
    changed = paper.leave(trade_row, pd.Timestamp("2024-01-08"))
    assert changed["close_requested"] == "2024-01-08"
    assert paper.leave(changed, pd.Timestamp("2024-01-09")) is None


def test_new_depots_join_later_with_the_same_capital_and_start(tmp_path):
    store = Store(tmp_path / "market.sqlite")
    store.save_depots([{"name": "you", "label": "You","capital": 5000.0, "started": "2024-01-01"}])
    assert paper.ensure_depots(store) == len(paper.DEPOTS) - 1
    added = {depot["name"]: depot for depot in store.load_depots()}
    assert (added["deep_zone"]["capital"], added["deep_zone"]["started"]) == (5000.0, "2024-01-01")
    assert paper.ensure_depots(store) == 0
    store.close()


# Partial sale and trailing stop


def test_partial_sale_at_ten_percent_then_stop_at_entry(store):
    store.upsert("L", frame([(100,) * 4, (100,) * 4, (105, 111, 104, 110), (108, 109, 99, 100)]))
    order(store, start="2024-01-01", stop_loss=90.0, take_profit=150.0, partial_at=110.0, breakeven_at=110.0)
    paper.process(store)
    done = trade(store)
    assert (done["partial_date"], done["partial_price"], done["partial_quantity"]) == ("2024-01-03", 110, 5)
    assert (done["exit_reason"], done["exit_price"], done["exit_date"]) == ("stop", 100, "2024-01-04")
    assert paper.trade_return(done) == pytest.approx(0.5 * 0.10 + 0.5 * 0.0 - 0.002)


def test_stop_wins_over_partial_sale_in_the_same_bar(store):
    store.upsert("L", frame([(100,) * 4, (100,) * 4, (100, 111, 89, 100)]))
    order(store, start="2024-01-01", stop_loss=90.0, partial_at=110.0, breakeven_at=110.0)
    paper.process(store)
    assert (trade(store)["exit_reason"], trade(store)["partial_date"]) == ("stop", None)


def test_gap_over_the_partial_mark_fills_at_the_open(store):
    store.upsert("L", frame([(100,) * 4, (100,) * 4, (115, 116, 114, 115)]))
    order(store, start="2024-01-01", partial_at=110.0, breakeven_at=110.0)
    paper.process(store)
    assert trade(store)["partial_price"] == 115


def test_partial_sale_on_the_day_of_the_fill(store):
    store.upsert("L", frame([(100,) * 4, (100, 112, 99, 111)]))
    order(store, start="2024-01-01", partial_at=-1.0)
    paper.process(store)
    done = trade(store)
    assert (done["entry_date"], done["partial_date"], done["partial_price"]) == ("2024-01-02", "2024-01-02", pytest.approx(110))
    assert done["stop_loss"] == 100


def test_short_partial_sale_and_cash(store):
    store.upsert("L", frame([(100,) * 4, (100,) * 4, (95, 96, 89, 90)]))
    order(store, start="2024-01-01", side="short", partial_at=90.0, breakeven_at=90.0)
    paper.process(store)
    done = trade(store)
    assert (done["partial_price"], done["stop_loss"]) == (90, 100)
    # 5 shares: collateral 400 euro plus 40 euro profit, minus 0.1% on 360 euro market value
    assert paper.partial_proceeds(done) == pytest.approx(440 - 0.36)
    assert paper.cash(10_000.0, [done]) == pytest.approx(10_000 - paper.entry_cost(done) + paper.partial_proceeds(done))
    assert paper.depot_value({"capital": 10_000.0}, [done], {"L": ("2024-01-03", 90.0)}, paper.Rates(store)) == pytest.approx(
        paper.cash(10_000.0, [done]) + 5 * 110 / 1.25)


def test_relative_marks_are_set_at_the_fill(store):
    store.upsert("L", frame([(100,) * 4, (100,) * 4, (100, 100, 100, 100)]))
    order(store, start="2024-01-01", side="short", partial_at=-1.0)
    paper.process(store)
    assert (trade(store)["partial_at"], trade(store)["breakeven_at"]) == pytest.approx((90, 90))


def test_partial_sale_shows_in_the_trade_row(store):
    store.upsert("L", frame([(100,) * 4, (100,) * 4, (105, 111, 104, 110)]))
    order(store, start="2024-01-01", partial_at=110.0, breakeven_at=110.0)
    paper.process(store)
    row = paper.trade_view(trade(store), {}, {"L": ("2024-01-03", 110.0)}, paper.Rates(store))
    assert row["partial"] == "½ at 110.00 on 2024-01-03"


def test_older_database_gets_the_partial_columns(tmp_path):
    path = tmp_path / "alt.sqlite"
    Store(path).close()
    conn = sqlite3.connect(path)
    for name in paper.PARTIAL_FIELDS:
        conn.execute(f"ALTER TABLE paper_trades DROP COLUMN {name}")
    conn.commit()
    conn.close()
    store = Store(path)
    assert set(paper.PARTIAL_FIELDS) <= set(store.columns("main", "paper_trades"))
    store.close()


# Deep Zone portfolio


def deep_case(price):
    count = make_count("impulse", 1, "4", [100, 150, 130, 230, price], [260, 300], 150)
    return analysis_for(count, price, "L")


def test_deep_zone_plan_puts_a_limit_at_the_upper_edge_when_the_price_is_above():
    plan = paper.deep_zone_plan(deep_case(200).primary, DAYS[2])
    assert (plan["side"], plan["kind"], plan["price"]) == ("long", "limit", pytest.approx(191.8))
    assert plan["stop_loss"] == pytest.approx(168.2 * 0.99)
    assert plan["valid_until"] == "2024-02-02"  # 30 days after 01-03


def test_deep_zone_plan_buys_at_market_inside_the_zone_and_skips_below():
    plan = paper.deep_zone_plan(deep_case(180).primary, DAYS[2])
    assert (plan["kind"], plan["price"], plan["valid_until"]) == ("market", None, None)
    assert paper.deep_zone_plan(deep_case(160).primary, DAYS[2]) is None


def test_deep_zone_plan_never_sets_the_stop_beyond_the_zone_stop():
    count = make_count("impulse", 1, "4", [100, 168, 130, 230, 200], [260, 300], 168)
    plan = paper.deep_zone_plan(analysis_for(count, 200, "L").primary, DAYS[2])
    assert plan["stop_loss"] == 168  # 1% below 168.2 would be beyond the invalidation


def test_deep_zone_plan_drops_a_zone_whose_target_is_behind_the_entry():
    count = make_count("impulse", 1, "4", [100, 150, 130, 230, 200], [190, 195], 150)
    assert paper.deep_zone_plan(analysis_for(count, 200, "L").primary, DAYS[2]) is None


def test_deep_zone_depot_orders_with_ten_percent_marks(store):
    store.upsert("L", frame([(200,) * 4] * 3))
    analyses = [Analysis("L", DAYS[2], 200.0, deep_case(200).primary, None)]
    assert paper.place_deep_zone_orders(store, analyses, OPEN_LIMITS, NOW) == 1
    placed = trade(store)
    assert (placed["depot"], placed["kind"], placed["partial_at"]) == ("deep_zone", "limit", -1)
    assert placed["quantity"] * placed["price"] / 1.25 == pytest.approx(500)  # 5% at the limit price
    assert placed["scanner_count"]["wave"] == "4"
    assert paper.place_deep_zone_orders(store, analyses, OPEN_LIMITS, NOW) == 0


# Findings of the final review


def partially_sold(store):
    store.upsert("L", frame([(100,) * 4, (100,) * 4, (100,) * 4, (105, 111, 104, 110), (101,) * 4]))  # stays open
    order(store, start="2024-01-01", partial_at=110.0, breakeven_at=110.0)
    paper.process(store)
    return trade(store)


def test_curve_values_the_whole_position_before_the_partial_sale(store):
    partially_sold(store)
    depot = {"capital": 10_000.0, "started": "2024-01-01"}
    points = {p["time"]: p["value"] for p in paper.curve(depot, store.load_trades(), {"L": store.load("L")},
                                                         paper.Rates(store), DAYS[4])}
    assert points["2024-01-03"] == pytest.approx(-0.008, abs=0.001)  # only the costs of the buy
    # on the day of the partial sale: 5 sold at 110, 5 held at the close of 110
    assert points["2024-01-04"] == pytest.approx(100 * (10_000 - 800.8 + 5 * 110 / 1.25 * 0.999 + 440) / 10_000 - 100, abs=0.001)


def test_open_position_counts_its_partial_sale_in_the_source_rows(store):
    held = partially_sold(store)
    rows = paper.source_rows([held], {"L": ("2024-01-05", 100.0)}, paper.Rates(store))
    assert rows[0]["average"] == "+4.8%"  # half +10%, half 0%, minus 0.2% costs


def test_copy_of_a_partially_sold_position_takes_what_is_left(store):
    held = partially_sold(store)
    row = paper.trade_view(held, {}, {"L": ("2024-01-05", 100.0)}, paper.Rates(store))
    assert row["copy"]["quantity"] == 5


def test_deep_zone_stop_for_wave_c_lies_below_the_zone_not_inside():
    # trend 100 to 200, A to 160, B to 180, price 140: zone 121.4 to 138.2, invalidation 100 (origin of the trend)
    count = make_count("zigzag", -1, "C", [200, 160, 180, 140], [200, 230], 100, bias="long")
    plan = paper.deep_zone_plan(analysis_for(count, 140, "L").primary, DAYS[2])
    assert plan["price"] == pytest.approx(138.2)
    assert plan["stop_loss"] == pytest.approx(121.4 * 0.99)


# Idea lists per scanner


def deep_analyses():
    return [Analysis("L", DAYS[2], 200.0, deep_case(200).primary, None)]


def test_ideas_ignore_a_full_depot_but_say_so(store):
    store.upsert("L", frame([(200,) * 4] * 3))
    used = paper.new_trade("deep_zone", "X", "long", 125.0, "2024-01-01", NOW)  # 10,000 euro, all committed
    store.insert_trades([{**used, "status": "position", "entry_date": "2024-01-02", "entry_price": 100.0, "entry_fx": 1.25}])
    before = store.load_trades()
    rows = paper.ideas(store, "deep_zone", deep_analyses(), OPEN_LIMITS)
    assert (rows[0]["kind"], rows[0]["price"], rows[0]["validUntil"], rows[0]["partial"]) == (
        "limit", pytest.approx(191.8), "2024-02-02", True)
    assert rows[0]["status"] == "no (full)" and store.load_trades() == before


def test_ideas_show_the_frozen_levels_of_a_waiting_order(store):
    store.upsert("L", frame([(200,) * 4] * 3))
    paper.place_deep_zone_orders(store, deep_analyses(), OPEN_LIMITS, NOW)
    row = paper.ideas(store, "deep_zone", deep_analyses(), OPEN_LIMITS)[0]
    assert row["status"] == "order pending" and row["held"]["price"] == pytest.approx(191.8)


def test_ideas_without_a_depot_or_counts(tmp_path):
    empty = Store(tmp_path / "empty.sqlite")
    assert paper.ideas(empty, "entry_zones", [], OPEN_LIMITS) == []
    assert paper.ideas(empty, "entry_zones", [wave_two(DAYS[2])], OPEN_LIMITS)[0]["status"] == "no"
    empty.close()


def test_ideas_endpoint(client):
    assert client.get("/api/ideas?scanner=entry_zones").json()["rows"][0]["name"] == "Long asset"
    assert client.get("/api/ideas?scanner=trend").status_code == 400


# Rules in your own orders

FORM = {"side": "long", "kind": "limit", "price": "130", "quantity": "2", "stopLoss": "120", "takeProfit": "200"}


def test_own_order_takes_over_partial_sale_and_holding_time(store):
    made = paper.user_order(store, "L", {**FORM, "partial": "on", "maxBars": "40"}, None, NOW)
    assert (made["partial_at"], made["max_bars"]) == (paper.RELATIVE, 40)
    plain = paper.user_order(store, "L", FORM, None, NOW)
    assert (plain["partial_at"], plain["max_bars"]) == (None, None)


@pytest.mark.parametrize("value", ["abc", "0", "2.5", "-3"])
def test_bad_holding_time_is_refused(store, value):
    with pytest.raises(ValueError, match="Max duration"):
        paper.user_order(store, "L", {**FORM, "maxBars": value}, None, NOW)


def test_copy_of_a_waiting_order_stays_a_limit(store):
    order(store, kind="limit", price=90.0, valid_until="2024-02-01", max_bars=50, partial_at=paper.RELATIVE)
    copy = paper.trade_view(trade(store), {}, {}, paper.Rates(store))["copy"]
    assert (copy["kind"], copy["price"], copy["validUntil"], copy["maxBars"], copy["partial"]) == (
        "limit", 90.0, "2024-02-01", 50, True)


def test_copy_after_the_partial_sale_has_no_second_one(store):
    copy = paper.trade_view(partially_sold(store), {}, {"L": ("2024-01-05", 100.0)}, paper.Rates(store))["copy"]
    assert (copy["kind"], copy["partial"], copy["quantity"]) == ("market", False, 5)


def test_copy_of_a_position_keeps_only_the_remaining_holding_time(store):
    store.upsert("L", frame([(100,) * 4] * 4))
    order(store, start="2024-01-01", max_bars=10)
    paper.process(store)
    copy = paper.trade_view(trade(store), {}, {}, paper.Rates(store))["copy"]
    assert (copy["maxBars"], copy["price"], copy["validUntil"]) == (7, None, None)


def test_ideas_offer_the_waiting_order_exactly_as_the_depot_holds_it(store):
    store.upsert("L", frame([(200,) * 4] * 5))
    paper.place_deep_zone_orders(store, deep_analyses(), OPEN_LIMITS, NOW)
    later = [Analysis("L", DAYS[4], 200.0, deep_case(200).primary, None)]  # recalculated two days later
    row = paper.ideas(store, "deep_zone", later, OPEN_LIMITS)[0]
    assert (row["validUntil"], row["held"]["validUntil"]) == ("2024-02-04", "2024-02-02")
    copy = row["held"]["copy"]
    assert (copy["kind"], copy["price"], copy["validUntil"], copy["partial"]) == (
        "limit", pytest.approx(191.8), "2024-02-02", True)
    assert copy["maxBars"] == row["held"]["maxBars"] and "quantity" not in copy  # the form computes your size
