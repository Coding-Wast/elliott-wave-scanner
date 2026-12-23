import numpy as np
import pandas as pd
import pytest

from elliott_scanner import cli
from elliott_scanner.backtest import COST, hold_bars, market_selections, run_symbol, simulate, stats
from elliott_scanner.config import Asset, load_params

PARAMS = load_params()


def arrays(*bars: tuple[float, float, float, float]):
    return tuple(np.array(column, dtype=float) for column in zip(*bars))


def test_target_is_reached():
    data = arrays((100, 101, 99, 100), (100, 111, 99, 110))
    outcome, result, held = simulate(*data, 0, target=110, stop=90, max_bars=5)
    assert (outcome, held) == ("target", 2)
    assert result == pytest.approx(0.10 - COST)


def test_stop_is_reached():
    data = arrays((100, 101, 99, 100), (100, 100, 89, 95))
    outcome, result, _ = simulate(*data, 0, target=110, stop=90, max_bars=5)
    assert outcome == "stop"
    assert result == pytest.approx(-0.10 - COST)


def test_stop_wins_when_both_are_touched_on_one_day():
    data = arrays((100, 120, 80, 100), (100, 101, 99, 100))
    assert simulate(*data, 0, target=110, stop=90, max_bars=5)[0] == "stop"


def test_gap_through_stop_costs_more_than_the_stop():
    data = arrays((100, 101, 99, 100), (80, 81, 79, 80))
    outcome, result, _ = simulate(*data, 0, target=110, stop=90, max_bars=5)
    assert outcome == "stop"
    assert result == pytest.approx(-0.20 - COST)


def test_timeout_exits_at_the_close():
    data = arrays((100, 101, 99, 100), (100, 102, 99, 102), (100, 103, 99, 103))
    outcome, result, held = simulate(*data, 0, target=110, stop=90, max_bars=2)
    assert (outcome, held) == ("timeout", 2)
    assert result == pytest.approx(0.02 - COST)


def test_unfinished_trade_stays_open():
    data = arrays((100, 101, 99, 100), (100, 102, 99, 101))
    assert simulate(*data, 0, target=110, stop=90, max_bars=10)[0] == "open"


def test_short_trade_profits_from_falling_prices():
    data = arrays((100, 101, 99, 100), (100, 100, 89, 90))
    outcome, result, held = simulate(*data, 0, target=90, stop=110, max_bars=5, sign=-1)
    assert (outcome, held) == ("target", 2)
    assert result == pytest.approx(0.10 - COST)


def test_short_stop_is_above_the_entry():
    data = arrays((100, 101, 99, 100), (120, 121, 119, 120))
    outcome, result, _ = simulate(*data, 0, target=90, stop=110, max_bars=5, sign=-1)
    assert outcome == "stop"
    assert result == pytest.approx(-0.20 - COST)


def test_hold_time_is_limited():
    assert hold_bars(1) == 40
    assert hold_bars(100000) == 500


def random_bars(length: int = 1800, seed: int = 3) -> pd.DataFrame:
    closes = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0.0003, 0.015, length)))
    index = pd.date_range("2010-01-01", periods=length, freq="B", name="date")
    series = pd.Series(closes, index=index)
    return pd.DataFrame(
        {"open": series, "high": series * 1.006, "low": series * 0.994, "close": series, "volume": 1.0}
    )


def test_future_prices_do_not_change_the_signal():
    """Changing everything after an as-of date must leave the signals up to it unchanged."""
    bars = random_bars()
    asset = Asset("X", "X", "demo", "fake")
    cut = bars.index[1200]
    changed = bars.copy()
    changed.loc[changed.index > cut, ["open", "high", "low", "close"]] *= 3

    columns = ["date", "kind", "stage", "degree", "bias", "score", "potential", "risk", "bounce_atr"]
    before = pd.DataFrame(run_symbol(asset, bars, PARAMS, "2011-01-01", 50))
    after = pd.DataFrame(run_symbol(asset, changed, PARAMS, "2011-01-01", 50))
    before, after = (frame[frame["date"] <= cut][columns].reset_index(drop=True) for frame in (before, after))
    assert len(before) > 10
    pd.testing.assert_frame_equal(before, after)


def test_stats_measures_the_edge_over_placebo():
    dates = pd.date_range("2010-01-31", periods=40, freq="ME")
    frame = pd.DataFrame(
        {
            "date": dates,
            "outcome": ["target", "stop"] * 20,
            "ret": [0.10, -0.04] * 20,
            "placebo_outcome": ["stop"] * 40,
            "placebo_ret": [-0.04, -0.05] * 20,
            "matched_ret": [0.03] * 40,
            "held": [10] * 40,
        }
    )
    row = stats(frame)
    assert row["n"] == 40
    assert row["target_rate"] == 0.5
    assert row["edge"] == pytest.approx(0.03 + 0.045)
    assert row["dip_edge"] == pytest.approx(0)


def test_stats_refuses_tiny_samples():
    frame = pd.DataFrame(
        {"date": pd.to_datetime(["2020-01-01"]), "outcome": ["target"], "ret": [0.1],
         "placebo_outcome": ["stop"], "placebo_ret": [-0.1], "held": [5]}
    )
    assert stats(frame) is None


def test_market_selections_split_by_market_and_side():
    frame = pd.DataFrame({
        "group": ["sp100", "dow_extras", "crypto"], "side": ["long", "long", "short"], "z_side": ["long", None, None],
        "outcome": "target", "ret": 0.1, "held": 5.0, "placebo_outcome": "stop", "placebo_ret": 0.0, "matched_outcome": "stop",
        "matched_ret": 0.0, "z_outcome": "target", "z_ret": 0.2, "z_held": 5.0, "z_placebo_outcome": "stop",
        "z_placebo_ret": 0.0, "z_matched_outcome": "stop", "z_matched_ret": 0.0,
    })
    chosen = market_selections(frame)
    assert len(chosen["S&P 100 and Dow, Long"]) == 2
    assert len(chosen["S&P 100 and Dow, zones Long"]) == 1
    assert chosen["S&P 100 and Dow, zones Long"]["ret"].iloc[0] == 0.2
    assert len(chosen["Crypto, Short"]) == 1
    assert chosen["DAX, Long"].empty


def test_report_without_a_backtest_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.setenv("ELLIOTT_DATA_DIR", str(tmp_path))
    with pytest.raises(SystemExit, match="elliott backtest"):
        cli.cmd_backtest_report(None)
