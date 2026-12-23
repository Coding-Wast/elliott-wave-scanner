import pytest
from test_paper import DAYS, NOW, client, frame, order, store, wave_two  # noqa: F401 (fixtures)
from test_zones_report import OPEN_LIMITS

from elliott_scanner import compare, paper
from elliott_scanner.store import Store


def test_two_scanners_on_the_same_side_agree():
    row = compare.matrix([wave_two(DAYS[2])], OPEN_LIMITS)[0]
    assert (row["watchlist"], row["entry_zones"], row["verdict"]) == ("long", "long", "agree")


def test_opposite_sides_are_a_contradiction(monkeypatch):
    monkeypatch.setattr(paper, "deep_zone_plan", lambda setup, as_of: {"side": "short"})
    assert compare.matrix([wave_two(DAYS[2])], OPEN_LIMITS)[0]["verdict"] == "conflict"


def test_performance_counts_from_the_first_deep_zone_order(store):  # noqa: F811
    store.upsert("L", frame([(100, 100, 100, 100), (100, 100, 100, 100), (100, 100, 100, 150)]))
    order(store, start="2024-01-01")
    store.insert_trades([paper.new_trade("deep_zone", "L", "long", 1.0, "2024-01-03", NOW, kind="limit", price=1.0)])
    paper.process(store)
    data = compare.performance(store)
    mine = data["rows"][0]
    assert data["since"] == "2024-01-02"
    assert mine["return"] == pytest.approx(0.04, abs=1e-4) and mine["drawdown"] == 0
    assert (mine["closed"], mine["average"], mine["enough"]) == (0, None, False)


def test_nothing_to_compare_yet(tmp_path):
    empty = Store(tmp_path / "empty.sqlite")
    assert compare.matrix([], OPEN_LIMITS) == [] and compare.performance(empty) == {"since": None, "rows": []}
    empty.close()


def test_compare_endpoint(client):  # noqa: F811
    data = client.get("/api/compare").json()
    assert data["ideas"][0]["name"] == "Long asset" and data["performance"]["rows"] == []
