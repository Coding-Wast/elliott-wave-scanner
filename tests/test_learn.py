from datetime import date

import numpy as np
import pandas as pd
import pytest
from test_live import ASSET, PRICE, flat_bars
from test_zones_report import OPEN_LIMITS

from elliott_scanner import learn, live, reporting, scan
from elliott_scanner.config import load_params
from elliott_scanner.store import Store

PARAMS = load_params()
NAMES = list(PARAMS["weights"])
RIGHT, WRONG = NAMES.index("retrace2"), NAMES.index("wave3")


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path / "market.sqlite")
    yield result
    result.close()


def cases(days, good=0.05, bad=-0.05, seed=1):
    """Two counts per as-of date: the reference picks the bad one, a higher weight on `retrace2` the good one."""
    rng = np.random.default_rng(seed)
    values = np.zeros((2 * len(days), len(NAMES)), dtype=np.float32)
    present = np.zeros_like(values)
    values[0::2, WRONG] = 1.0
    values[1::2, RIGHT] = 0.9
    present[:, [RIGHT, WRONG]] = 1.0
    edge = np.empty(2 * len(days))
    edge[0::2] = bad + rng.normal(0, 0.01, len(days))
    edge[1::2] = good + rng.normal(0, 0.01, len(days))
    return learn.Cases(
        values, present, np.repeat(np.arange(len(days)), 2), days.to_numpy(), edge, np.repeat(days.to_numpy(), 2) + np.timedelta64(30, "D")
    )


def limits(**fields):
    return {**PARAMS, "ranking": {**PARAMS["ranking"], "min_score": 0, **fields}}


def row(version, passed=False, weights=None):
    report = {"trades": 1200, "months": 70, "edge": 0.01, "reference_edge": 0.0, "better": 0.01, "t": 1.0, "passed": passed}
    return {"version": version, "created": "2026-11-07T10:00:00", "reference": 3, "weights": weights or PARAMS["weights"], "report": report}


def test_rescore_with_the_same_weights_keeps_the_scores():
    bars = sample_bars()
    setups = scan.find_setups(bars, PARAMS)
    assert [s.count.score for s in scan.rescore(setups, PARAMS)] == [s.count.score for s in setups]


def test_rescore_matches_a_full_count_with_other_weights():
    bars = sample_bars()
    other = {**PARAMS, "weights": {name: 1.0 + (i % 3) for i, name in enumerate(NAMES)}}
    direct = scan.find_setups(bars, other)
    assert [s.count.score for s in scan.rescore(scan.find_setups(bars, PARAMS), other)] == [s.count.score for s in direct]


def sample_bars():
    rng = np.random.default_rng(7)
    days = pd.bdate_range("2018-01-01", periods=900)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.02, 900)))
    return pd.DataFrame(
        {"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 1.0}, index=days
    )


def test_picks_takes_the_best_count_of_each_day_under_the_weights():
    days = pd.bdate_range("2020-01-01", periods=5)
    data = cases(days)
    reference = np.array(list(PARAMS["weights"].values()))
    assert (learn.picks(data, reference, limits()) < 0).all()
    tuned = reference.copy()
    tuned[WRONG], tuned[RIGHT] = 0.0, 4.0
    assert (learn.picks(data, tuned, limits()) > 0).all()


def test_picks_respects_the_score_threshold():
    data = cases(pd.bdate_range("2020-01-01", periods=5))
    assert learn.picks(data, np.array(list(PARAMS["weights"].values())), limits(min_score=101)).empty


def test_fit_finds_the_better_weighting():
    days = pd.date_range("2015-01-01", periods=400, freq="7D")
    weights = learn.fit(cases(days), limits())
    assert (learn.picks(cases(days), weights, limits()) > 0).all()


def test_fit_keeps_the_reference_without_enough_trades():
    days = pd.date_range("2015-01-01", periods=20, freq="7D")
    assert learn.fit(cases(days), limits()).tolist() == list(PARAMS["weights"].values())


def test_known_at_hides_trades_that_ended_after_the_cut():
    days = pd.DatetimeIndex(["2020-01-01", "2020-06-20", "2020-08-01"])
    known = cases(days).known_at("2020-07-01")
    assert len(known.days) == 2
    assert np.isnan(known.edge[2:]).all() and not np.isnan(known.edge[:2]).any()


def test_period_renumbers_the_days():
    data = cases(pd.bdate_range("2020-01-01", periods=6)).period("2020-01-03", "2020-01-07")
    assert data.group.tolist() == [0, 0, 1, 1, 2, 2][: len(data.group)] and data.group.max() + 1 == len(data.days)


def test_walk_forward_passes_a_real_improvement_on_unseen_data():
    days = pd.date_range("2005-01-01", "2026-01-01", freq="3D")
    result = learn.walk_forward(cases(days), limits())
    assert result["passed"] and result["better"] > 0.05


def test_walk_forward_rejects_noise():
    days = pd.date_range("2005-01-01", "2026-01-01", freq="3D")
    data = cases(days, good=0.0, bad=0.0)
    noisy = np.random.default_rng(3).normal(0, 0.1, len(data.edge))
    result = learn.walk_forward(learn.Cases(data.values, data.present, data.group, data.days, noisy, data.exits), limits())
    assert not result["passed"]


def test_hurdle_needs_trades_months_and_a_clear_edge():
    good = {"trades": 1000, "months": 60, "better": 0.02, "t": 2.1}
    assert learn.clears(good, 1000, 60)
    assert not learn.clears({**good, "trades": 999}, 1000, 60)
    assert not learn.clears({**good, "months": 59}, 1000, 60)
    assert not learn.clears({**good, "t": 1.9}, 1000, 60)
    assert not learn.clears({**good, "better": -0.02, "t": 2.1}, 1000, 60)
    assert not learn.clears({**good, "better": None, "t": None}, 1000, 60)


def test_compare_measures_month_by_month():
    days = pd.date_range("2020-01-15", periods=24, freq="30D")
    noise = np.random.default_rng(2).normal(0, 0.001, 24)
    result = learn.compare(pd.Series(0.03 + noise, index=days), pd.Series(0.01, index=days))
    assert result["better"] == pytest.approx(0.02, abs=0.001) and result["t"] > 2


def test_compare_without_common_months_gives_no_verdict():
    result = learn.compare(pd.Series(dtype=float, index=pd.DatetimeIndex([])), pd.Series(dtype=float, index=pd.DatetimeIndex([])))
    assert result["t"] is None and result["trades"] == 0


def test_calibration_is_due_once_a_month():
    versions = [row(4)]
    assert not learn.is_due(versions, date(2026, 11, 30))
    assert learn.is_due(versions, date(2026, 12, 1))
    assert learn.is_due([], date(2026, 11, 7))


def test_every_version_stays_stored(store):
    store.save_version(row(4))
    store.save_version(row(5, passed=True))
    assert [item["version"] for item in store.load_versions()] == [4, 5]
    assert store.load_versions()[1]["report"]["passed"] is True


def test_shadow_versions_keep_everything_but_the_weights(store):
    weights = {**PARAMS["weights"], "wave3": 0.5}
    store.save_version(row(4, weights=weights))
    shadow = learn.shadow_params(store, PARAMS)[0]
    assert (shadow["version"], shadow["weights"]["wave3"]) == (4, 0.5)
    assert shadow["ranking"] == PARAMS["ranking"] and PARAMS["weights"]["wave3"] == 2.0


def test_shadow_versions_freeze_their_own_rows(store):
    bars = sample_bars()
    store.upsert("L", bars)
    versions = [{**OPEN_LIMITS, "version": 4}, {**OPEN_LIMITS, "version": 5}]
    assert live.record_versions(store, [ASSET], versions) == 2
    assert live.record_versions(store, [ASSET], versions) == 0
    assert len(store.load_live(4)) == len(store.load_live(5)) == 1
    assert store.load_live(OPEN_LIMITS["version"]) == []


def test_report_without_any_data_still_renders(store, tmp_path):
    data = reporting.overview(store, PARAMS, tmp_path / "fehlt.csv")
    assert data["progress"] is None and data["candidates"] == [] and data["versions"] == [] and data["backtest"] is None


def test_report_counts_frozen_days_and_lists_versions(store, tmp_path):
    bars = flat_bars(300)
    store.upsert("L", bars)
    plan = {"group": "metals", "close": PRICE, "side": "long", "target": 150.0, "stop": 130.0, "max_bars": 40, "stage": "2",
            "kind": "impulse", "eligible": True}
    store.save_live(PARAMS["version"], [{"as_of": f"{bars.index[-1]:%Y-%m-%d}", "symbol": "L", "data": plan}])
    store.save_version(row(4, weights={**PARAMS["weights"], "wave3": 0.5}))
    data = reporting.overview(store, PARAMS, tmp_path / "fehlt.csv")
    assert data["progress"]["frozen"] == 1 and data["progress"]["rated"] == 0
    assert data["candidates"][0]["name"] == "Watchlist long" and data["candidates"][0]["passed"] is False
    assert data["versions"][0]["changes"] == [{"name": "wave3", "before": "2.0", "after": "0.5"}]
    assert data["versions"][0]["live"]["state"] == "no as-of dates yet"
