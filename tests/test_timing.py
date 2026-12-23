from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from elliott_scanner import timing
from elliott_scanner.config import load_params
from elliott_scanner.pivots import Pivot
from elliott_scanner.scan import Setup
from elliott_scanner.waves import Count

PARAMS = load_params()


def bars_with(daily: float, days: int = 120) -> pd.DataFrame:
    moves = np.tile([daily, -daily], days // 2)
    closes = 100 * np.exp(np.cumsum(moves))
    index = pd.date_range("2024-01-01", periods=days, freq="D", name="date")
    return pd.DataFrame({"close": closes}, index=index)


def setup_with(horizon_days: int = 100, potential: float = 0.3, bias: str = "long") -> Setup:
    point = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low", None)
    count = Count("impulse", 1, "2", ("0", "1", "2"), (point,), bias, 80.0, (130.0,), 70.0, {}, horizon_days)
    return Setup(count, "1d", 5, 100.0, 130.0, potential, 0.1)


def test_volatility_reads_the_last_bars():
    assert timing.volatility(bars_with(0.02)) == pytest.approx(0.02, rel=0.05)


def test_estimate_gives_a_rising_span_in_months():
    found = timing.estimate(setup_with(), bars_with(0.02), PARAMS)
    assert found.months[0] < found.months[1]
    assert (found.target, found.stop) == timing.OUTCOMES[1]


def test_farther_targets_take_longer():
    near = timing.estimate(setup_with(potential=0.2), bars_with(0.02), PARAMS)
    far = timing.estimate(setup_with(potential=0.6), bars_with(0.02), PARAMS)
    assert far.months[1] > near.months[1]


def test_calmer_values_take_longer():
    wild = timing.estimate(setup_with(), bars_with(0.03), PARAMS)
    calm = timing.estimate(setup_with(), bars_with(0.01), PARAMS)
    assert calm.months[1] > wild.months[1]


def test_horizon_group_includes_its_upper_limit():
    assert timing.estimate(setup_with(horizon_days=72), bars_with(0.02), PARAMS).target == timing.OUTCOMES[0][0]
    assert timing.estimate(setup_with(horizon_days=73), bars_with(0.02), PARAMS).target == timing.OUTCOMES[1][0]


def test_nothing_outside_the_long_list():
    assert timing.estimate(setup_with(bias="short"), bars_with(0.02), PARAMS) is None
    setup = setup_with()
    low_score = replace(setup, count=replace(setup.count, score=10.0))
    assert timing.estimate(low_score, bars_with(0.02), PARAMS) is None


def test_nothing_without_any_movement():
    assert timing.estimate(setup_with(), bars_with(0.0), PARAMS) is None


def test_texts():
    found = timing.Estimate((3, 8), 0.42, 0.53)
    assert timing.short_text(found) == "3-8 mo."
    assert timing.text(found) == "If the target is reached, usually in 3 to 8 months. So far target in 42%, stop in 53% of cases."
    assert timing.short_text(None) == "-"
    assert timing.text(None) is None
    assert "about 1 month." in timing.text(timing.Estimate((1, 1), 0.42, 0.53))
