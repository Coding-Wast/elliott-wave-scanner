import pytest
from test_paper import frame, order, store  # noqa: F401 (store is a fixture)

from elliott_scanner import paper, trend


def sample(**fields):
    base = {"side": "long", "start": "2024-01-01", "entry_price": 100.0, "price": None, "stop_loss": 90.0,
            "own_count": None, "scanner_count": {"bias": "long", "wave": "2", "invalidation": 95.0, "as_of": "2024-01-01"}}
    return base | fields


CALM = frame([(100, 101, 99, 100)] * 3)
LONG = [{"as_of": "2024-01-02", "bias": "long", "stage": "2"}]
SHORT = [{"as_of": "2024-01-02", "bias": "short", "stage": "C"}]


def test_intact_while_mark_holds_and_count_agrees():
    assert trend.assess(sample(), CALM, LONG)["states"] == ["intact"]


def test_low_at_the_old_invalidation_breaks_the_mark_even_above_the_stop():
    result = trend.assess(sample(), frame([(100, 101, 99, 100), (100, 100, 95, 98)]), LONG)
    assert result["states"] == ["level broken"] and result["warn"]
    assert any("2024-01-02" in line for line in result["details"])
    assert "stop is further away than the level" in result["details"]


def test_bar_of_the_start_day_does_not_count():
    assert trend.assess(sample(), frame([(100, 101, 90, 100)]), LONG)["states"] == ["intact"]


def test_count_turned_against_the_order():
    result = trend.assess(sample(), CALM, SHORT)
    assert result["states"] == ["count flipped"]
    assert "then: wave 2 Long, now: wave C Short" in result["details"]


def test_count_that_was_already_against_is_not_a_turn():
    then = {"bias": "short", "wave": "C", "invalidation": 130.0, "as_of": "2024-01-01"}
    assert trend.assess(sample(scanner_count=then), CALM, SHORT)["states"] == ["n/a"]


def test_both_at_once_are_listed():
    bars = frame([(100, 101, 99, 100), (100, 100, 94, 95)])
    assert trend.assess(sample(), bars, SHORT)["states"] == ["level broken", "count flipped"]


def test_own_invalidation_wins_and_short_is_mirrored():
    own = {"wave": None, "invalidation": 105.0, "target": None, "note": ""}
    trade = sample(side="short", stop_loss=None, scanner_count=None, own_count=own)
    result = trend.assess(trade, frame([(100, 101, 99, 100), (100, 106, 99, 104)]), [])
    assert result["states"] == ["level broken"] and "no stop" in result["details"]


def test_order_without_any_count_says_nothing():
    result = trend.assess(sample(scanner_count=None), CALM, [])
    assert (result["states"], result["warn"]) == (["n/a"], False)


def test_overview_adds_trend_only_to_own_open_rows(store):  # noqa: F811
    store.upsert("L", frame([(100,) * 4] * 3))
    order(store, start="2024-01-01")
    paper.process(store)
    data = paper.overview(store, {"L": "Long asset"}, version=1)
    assert data["depots"][0]["positions"][0]["trend"]["states"] == ["n/a"]


def test_history_older_than_the_order_does_not_break_the_view():
    then = {"bias": "long", "wave": "2", "invalidation": 95.0, "as_of": "2024-01-05"}
    result = trend.assess(sample(scanner_count=then), CALM, SHORT)
    assert result["states"] == ["count flipped"] and "flipped since 2024-01-02" in result["details"]
