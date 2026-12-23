import numpy as np
import pandas as pd
import pytest
from test_zones_report import OPEN_LIMITS, analysis_for, make_count

from elliott_scanner import live
from elliott_scanner.backtest import stats
from elliott_scanner.config import Asset
from elliott_scanner.scan import Analysis
from elliott_scanner.store import Store

ASSET = Asset("L", "Long asset", "metals", "yahoo")
PRICE = 140.0


def flat_bars(days):
    index = pd.bdate_range("2024-01-01", periods=days)
    return pd.DataFrame({"open": PRICE, "high": PRICE, "low": PRICE, "close": PRICE, "volume": 1.0}, index=index)


def wave_two(day):
    count = make_count("impulse", 1, "2", [100, 200, PRICE], [260, 322, 422], 100)
    analysis = analysis_for(count, PRICE, "L")
    return Analysis("L", day, PRICE, analysis.primary, None)


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path / "market.sqlite")
    yield result
    result.close()


def test_first_run_writes_a_row_with_the_frozen_plan(store):
    bars = flat_bars(300)
    store.upsert("L", bars)
    assert live.record(store, [wave_two(bars.index[250])], [ASSET], OPEN_LIMITS) == 1
    data = store.load_live(OPEN_LIMITS["version"])[0]["data"]
    assert (data["side"], data["target"], data["stop"], data["group"]) == ("long", 260, 100, "metals")
    assert data["z_side"] == "long"


def test_next_row_waits_for_twenty_bars(store):
    bars = flat_bars(300)
    store.upsert("L", bars)
    live.record(store, [wave_two(bars.index[250])], [ASSET], OPEN_LIMITS)
    store.conn.execute("DELETE FROM bars WHERE date > ?", (f"{bars.index[269]:%Y-%m-%d}",))
    assert live.record(store, [wave_two(bars.index[269])], [ASSET], OPEN_LIMITS) == 0
    store.upsert("L", bars)
    assert live.record(store, [wave_two(bars.index[270])], [ASSET], OPEN_LIMITS) == 1


def test_stored_row_is_not_overwritten(store):
    row = {"as_of": "2024-01-01", "symbol": "L", "data": {"target": 1}}
    store.save_live(1, [row])
    store.save_live(1, [{**row, "data": {"target": 2}}])
    assert store.load_live(1)[0]["data"] == {"target": 1}


def test_numpy_values_can_be_stored(store):
    row = {"as_of": "2024-01-01", "symbol": "L", "data": {"eligible": np.bool_(True), "bars": np.int64(40)}}
    store.save_live(1, [row])
    assert store.load_live(1)[0]["data"] == {"eligible": True, "bars": 40}


def test_new_rule_version_starts_from_scratch(store):
    store.save_live(1, [{"as_of": "2024-01-01", "symbol": "L", "data": {}}])
    assert store.load_live(2) == []


def plan(**fields):
    return {"close": PRICE, "side": "long", "target": 150.0, "stop": 130.0, "max_bars": 40, "stage": "2", "kind": "impulse",
            "eligible": True, **fields}


def item(day, **fields):
    return {"as_of": f"{day:%Y-%m-%d}", "symbol": "L", "data": plan(**fields)}


def test_trade_counts_only_after_its_full_holding_time():
    bars = flat_bars(300)
    bars.loc[bars.index[255]:, ["high", "close"]] = 155.0  # the target is reached early
    early = live.play_symbol("L", [item(bars.index[250])], bars.iloc[:280])[0]
    assert "outcome" not in early
    done = live.play_symbol("L", [item(bars.index[250])], bars)[0]
    assert done["outcome"] == "target"


def test_placebos_only_draw_from_the_time_after_the_start():
    bars = flat_bars(300)
    bars.iloc[:250, bars.columns.get_loc("low")] = 1.0  # every entry before the start would run into the stop
    row = live.play_symbol("L", [item(bars.index[250], max_bars=10)], bars)[0]
    assert row["placebo_outcome"] != "stop"


def test_split_scales_the_frozen_prices():
    bars = flat_bars(300)
    split = bars / 2
    split["volume"] = 1.0
    split.loc[split.index[255]:, ["high", "close"]] = 76.0  # 152 in old prices, target 150 is reached
    row = live.play_symbol("L", [item(split.index[250])], split)[0]
    assert row["outcome"] == "target"


def test_unknown_day_stays_unrated():
    bars = flat_bars(300)
    rows = live.play_symbol("L", [item(pd.Timestamp("2030-01-01"))], bars)
    assert rows == []


def test_evaluate_without_rows_is_empty(store):
    assert live.evaluate(store, 3).empty
    assert live.report_lines(live.evaluate(store, 3), 3) == ["Live check version 3: no as-of dates yet."]


def test_report_names_each_candidate_before_any_trade_is_done(store):
    bars = flat_bars(300)
    store.upsert("L", bars)
    live.record(store, [wave_two(bars.index[-1])], [ASSET], OPEN_LIMITS)
    lines = live.report_lines(live.evaluate(store, OPEN_LIMITS["version"]), OPEN_LIMITS["version"])
    assert "Watchlist long: 1 signals, 0 evaluated, too few to say anything" in lines
    assert "Wave 2: 1 signals, 0 evaluated, too few to say anything" in lines
    assert "Passed: none so far" in lines


def trades(amount, edge):
    days = pd.date_range("2027-01-01", periods=amount, freq="7D")
    rng = np.random.default_rng(1)
    return pd.DataFrame({
        "date": days, "outcome": "target", "placebo_outcome": "target", "held": 20.0, "ret": 0.05 + edge + rng.normal(0, 0.01, amount),
        "placebo_ret": 0.05, "matched_ret": 0.05,
    })


def test_candidate_passes_only_with_enough_trades_and_a_clear_edge():
    assert live.passed(stats(trades(120, 0.02)))
    assert not live.passed(stats(trades(60, 0.02)))
    assert not live.passed(stats(trades(120, -0.02)))
    assert not live.passed(None)
