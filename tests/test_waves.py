from math import log

import numpy as np
import pandas as pd
import pytest

from elliott_scanner.config import load_params
from elliott_scanner.pivots import Pivot, zigzag
from elliott_scanner.scan import Analysis, analyze, assess, rank, to_row
from elliott_scanner.store import Store
from elliott_scanner.waves import (
    Structure,
    diagonal_is_valid,
    find_counts,
    impulse_is_valid,
    near,
    project,
    structure_score,
)

PARAMS = load_params()
LEG_BARS = 20


def bars_through(*prices: float) -> pd.DataFrame:
    """Builds candles that run exactly through the turning points. The price ends at the last one."""
    legs = [np.geomspace(a, b, LEG_BARS, endpoint=False) for a, b in zip(prices, prices[1:])]
    closes = np.append(np.concatenate(legs), prices[-1])
    index = pd.date_range("2015-01-01", periods=len(closes), freq="D", name="date")
    series = pd.Series(closes, index=index)
    return pd.DataFrame({"open": series, "high": series, "low": series, "close": series, "volume": 1.0})


def counts_for(*prices: float) -> list:
    return find_counts(zigzag(bars_through(*prices), atr_factor=3), PARAMS)


def find(counts: list, kind: str, stage: str, length: int | None = None):
    matches = [
        count
        for count in counts
        if count.kind == kind and count.stage == stage and (length is None or len(count.points) == length)
    ]
    assert matches, f"no count {kind}/{stage} in{[(c.kind, c.stage) for c in counts]}"
    return matches[0]


# textbook impulse: wave 3 = 1.618 x wave 1, waves 2 and 4 in the typical range
LEAD_IN = (150, 100)
BULL = (100, 130, 113, 170, 150, 190)


@pytest.mark.parametrize(
    "y, valid",
    [
        ([0, 10, 4], True),
        ([0, 10, -1], False),  # wave 2 below the start
        ([0, 10, 4, 20, 14, 26], True),
        ([0, 10, 4, 20, 9, 26], False),  # wave 4 in the territory of wave 1
        ([0, 10, 4, 9, 6], False),  # wave 3 does not reach the end of wave 1
        ([0, 10, 4, 12, 11, 25], False),  # wave 3 is the shortest
        ([0, 10, 4, 8], True),  # a running wave 3 need not have reached the end of wave 1 yet
    ],
)
def test_hard_rules(y, valid):
    assert impulse_is_valid(y) is valid


def test_near_hits_reference_and_fades():
    assert near(0.618, (0.618,), 0.25) == 1
    assert near(2.0, (0.618,), 0.25) == 0


def test_textbook_impulse_is_found():
    count = find(counts_for(*LEAD_IN, *BULL[1:]), "impulse", "5", 6)
    assert [round(p.price) for p in count.points] == list(BULL)
    assert count.direction == 1
    assert count.bias == "neutral"
    assert count.invalidation == pytest.approx(150)


def test_wave2_running_targets_wave3():
    count = find(counts_for(*LEAD_IN, 130, 113), "impulse", "2")
    assert count.bias == "long"
    assert count.invalidation == pytest.approx(100)
    assert count.targets[1] == pytest.approx(113 + 1.618 * 30)


def test_wave4_targets_are_capped_when_wave3_is_short():
    count = find(counts_for(100, 200, 150, 240, 215), "impulse", "4", 5)
    assert max(count.targets) <= 215 + (240 - 150) + 1e-9


def test_downward_targets_stay_positive():
    assert project(10, 100, 2, 2.618, -1) > 0
    assert project(100, 200, 100, 1.0, -1) == pytest.approx(50)


def test_bearish_impulse_is_the_mirror_image():
    prices = [10000 / price for price in BULL]
    count = find(counts_for(10000 / 150, *prices[:1], *prices[1:]), "impulse", "5", 6)
    assert count.direction == -1
    assert count.invalidation == pytest.approx(10000 / 150)


def test_zigzag_correction():
    count = find(counts_for(50, 200, 140, 170, 125), "zigzag", "C")
    assert [round(p.price) for p in count.points] == [200, 140, 170, 125]
    assert count.direction == -1
    assert count.bias == "long"
    assert count.invalidation == pytest.approx(50)
    assert count.targets[0] == pytest.approx(200)


def test_flat_correction_has_deep_b_wave():
    count = find(counts_for(50, 200, 140, 198, 138), "flat", "C")
    assert count.bias == "long"


def test_correction_needs_a_prior_trend():
    assert not [c for c in counts_for(200, 140, 170, 125) if c.kind in ("zigzag", "flat")]


def test_early_wave_c_is_neutral():
    count = find(counts_for(50, 200, 140, 170, 160), "zigzag", "C")
    assert count.bias == "neutral"


def test_contracting_triangle():
    count = find(counts_for(50, 200, 140, 185, 152, 175, 160), "triangle", "E")
    assert count.bias == "long"
    assert count.invalidation == pytest.approx(152)


def test_expanding_swings_are_no_triangle():
    assert not [c for c in counts_for(50, 200, 170, 190, 150, 195, 120) if c.kind == "triangle"]


@pytest.mark.parametrize(
    "y, valid",
    [
        ([0, 10, 4, 12, 8, 13], True),  # wave 4 overlaps, everything gets shorter
        ([0, 10, 4, 12, 8], True),  # wave 5 still to come
        ([0, 10, 4, 12, 11, 13], False),  # no overlap: that is an impulse
        ([0, 10, 4, 15, 9, 17], False),  # wave 3 longer than wave 1
        ([0, 10, 4, 12, 3, 13], False),  # wave 4 below the end of wave 2
    ],
)
def test_diagonal_rules(y, valid):
    assert diagonal_is_valid(y) is valid


def test_ending_diagonal_is_found():
    count = find(counts_for(150, 100, 200, 160, 210, 180, 225), "diagonal", "5", 6)
    assert count.bias == "neutral"
    assert count.invalidation == pytest.approx(180)


def pivots_of(*prices: float) -> list[Pivot]:
    start = pd.Timestamp("2020-01-01")
    kinds = ["low", "high"] if prices[1] > prices[0] else ["high", "low"]
    return [Pivot(start + pd.Timedelta(days=10 * i), p, kinds[i % 2], None) for i, p in enumerate(prices)]


FIVE_UP = (100, 120, 110, 150, 135, 165)
THREE_DOWN = (165, 140, 150, 125)


def test_structure_recognises_five_waves():
    fine = pivots_of(*FIVE_UP)
    assert Structure(fine).fits(fine[0], fine[-1], "5") is True
    assert Structure(fine).fits(fine[0], fine[-1], "3") is False


def test_structure_recognises_three_waves():
    fine = pivots_of(*THREE_DOWN)
    assert Structure(fine).fits(fine[0], fine[-1], "3") is True
    assert Structure(fine).fits(fine[0], fine[-1], "5") is False


def test_structure_is_unknown_without_subwaves():
    fine = pivots_of(100, 120)
    assert Structure(fine).fits(fine[0], fine[-1], "5") is None


def test_structure_score_ignores_the_running_wave():
    fine = pivots_of(*FIVE_UP, 140, 150, 130)
    points = [fine[0], fine[5], fine[8], fine[8]]
    assert structure_score(points[:3], "53", Structure(fine)) == 1.0


def test_structure_flows_into_the_score():
    fine = pivots_of(*FIVE_UP, 140, 150, 130)
    coarse = [fine[0], fine[5], fine[8]]
    count = find(find_counts(coarse, PARAMS, fine), "impulse", "2")
    assert count.components["structure"] == 1.0
    assert count.score > find(find_counts(coarse, PARAMS), "impulse", "2").score


DOUBLE_PARAMS = {**PARAMS, "double_corrections": True}
THREE_WAVE_W = (50, 200, 160, 175, 140, 155, 148, 170, 125)
FIVE_WAVE_A = (50, 200, 170, 180, 150, 165, 140, 155, 148, 170, 125)


def corrections(prices: tuple, params: dict, turns: tuple) -> list:
    fine = pivots_of(*prices)
    return [c for c in find_counts([fine[i] for i in turns], params, fine) if len(c.points) == 4]


def test_three_waves_in_w_make_a_double_correction():
    count = find(corrections(THREE_WAVE_W, DOUBLE_PARAMS, (0, 1, 4, 7, 8)), "double", "C")
    assert count.labels == ("0", "W", "X", "Y")
    assert count.bias == "long"
    assert count.components["structure"] == 1.0


def test_five_waves_in_a_stay_a_zigzag():
    counts = corrections(FIVE_WAVE_A, DOUBLE_PARAMS, (0, 1, 6, 9, 10))
    assert find(counts, "zigzag", "C").labels == ("0", "A", "B", "C")
    assert not [count for count in counts if count.kind == "double"]


def test_reference_counts_no_double_corrections():
    counts = corrections(THREE_WAVE_W, PARAMS, (0, 1, 4, 7, 8))
    assert find(counts, "zigzag", "C").labels == ("0", "A", "B", "C")
    assert not [count for count in counts if count.kind == "double"]


def test_potential_and_risk():
    count = find(counts_for(*LEAD_IN, 130, 113), "impulse", "2")
    setup = assess(count, "1d", 3, close=113)
    assert setup.target == count.targets[0]
    assert setup.risk == pytest.approx(13 / 113)
    assert setup.reward_risk == pytest.approx(setup.potential / setup.risk)


def test_count_is_dropped_beyond_invalidation():
    count = find(counts_for(*LEAD_IN, 130, 113), "impulse", "2")
    assert assess(count, "1d", 3, close=99) is None


def test_passed_targets_are_skipped():
    count = find(counts_for(*LEAD_IN, 130, 113), "impulse", "2")
    setup = assess(count, "1d", 3, close=count.targets[0] * 1.01)
    assert setup.target == count.targets[1]


def test_too_short_history_is_skipped():
    assert analyze("X", bars_through(100, 130, 113), PARAMS) is None


def wave_history(*tail: float) -> pd.DataFrame:
    return bars_through(*(([300, 100, 200] * 8) + list(tail)))


def random_walk(seed: int = 7, length: int = 1500) -> pd.DataFrame:
    closes = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.015, length)))
    index = pd.date_range("2015-01-01", periods=length, freq="D", name="date")
    series = pd.Series(closes, index=index)
    return pd.DataFrame(
        {"open": series, "high": series * 1.005, "low": series * 0.995, "close": series, "volume": 1.0}
    )


def test_analysis_offers_a_different_alternative():
    analysis = analyze("X", random_walk(), PARAMS)
    primary, alternative = analysis.primary.count, analysis.alternative.count
    assert (primary.direction, primary.stage, primary.bias) != (
        alternative.direction,
        alternative.stage,
        alternative.bias,
    )


def test_only_the_last_point_of_a_count_is_provisional():
    """All points before the last are confirmed on the as-of date, so the backtest can trust them."""
    bars = wave_history(100, 130, 113, 170).iloc[:-15]
    points = analyze("X", bars, PARAMS).primary.count.points
    assert all(point.confirmed_at <= bars.index[-1] for point in points[:-1])
    assert points[-1].confirmed_at is None


def test_rank_filters_and_sorts():
    count = find(counts_for(*LEAD_IN, 130, 113), "impulse", "2")
    small = Analysis("S", pd.Timestamp("2024-01-01"), 113, assess(count, "1d", 3, close=113), None)
    large = Analysis("L", pd.Timestamp("2024-01-01"), 110, assess(count, "1d", 3, close=110), None)
    limits = {"min_score": 0, "min_reward_risk": 0, "potential_cap": 1.0, "max_risk": 1.0, "max_horizon_days": 9999}
    loose = {**PARAMS, "ranking": limits}
    assert rank([small, large], {**PARAMS, "ranking": {**limits, "min_score": 101}}) == []
    assert rank([small, large], {**PARAMS, "ranking": {**limits, "max_risk": 0.01}}) == []
    assert rank([small, large], {**PARAMS, "ranking": {**limits, "max_horizon_days": 1}}) == []
    assert rank([small, large], loose) == [large, small]
    assert rank([small, large], loose, top=1) == [large]


def test_counts_roundtrip(tmp_path):
    analysis = analyze("X", wave_history(100, 130, 113), PARAMS)
    store = Store(tmp_path / "test.sqlite")
    store.save_counts([to_row(analysis, "primary", analysis.primary, PARAMS["version"])])
    saved = store.load_counts("X")
    store.close()
    assert saved[0]["params_version"] == PARAMS["version"]
    assert saved[0]["points"][0]["label"] == "0"
    assert saved[0]["score"] == analysis.primary.count.score
