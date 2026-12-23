import pandas as pd
import pytest

from elliott_scanner import fetch
from elliott_scanner.config import Asset
from elliott_scanner.store import Store


def bars(start: str, closes: list[float]) -> pd.DataFrame:
    index = pd.date_range(start, periods=len(closes), freq="D", name="date")
    series = pd.Series(closes, index=index, dtype=float)
    return pd.DataFrame({"open": series, "high": series, "low": series, "close": series, "volume": 1.0})


@pytest.fixture
def store(tmp_path):
    instance = Store(tmp_path / "test.sqlite")
    yield instance
    instance.close()


ASSET = Asset("TEST", "Test", "demo", "fake")


def use_source(monkeypatch, responses: list[pd.DataFrame]) -> list:
    calls = []

    def fake(symbol, start=None):
        calls.append(start)
        return responses.pop(0)

    monkeypatch.setitem(fetch.FETCHERS, "fake", fake)
    return calls


def test_store_roundtrip(store):
    store.upsert("TEST", bars("2024-01-01", [1, 2, 3]))
    loaded = store.load("TEST")
    assert list(loaded["close"]) == [1, 2, 3]
    assert loaded.index[0] == pd.Timestamp("2024-01-01")


def test_first_fetch_loads_everything(store, monkeypatch):
    calls = use_source(monkeypatch, [bars("2024-01-01", [10, 11])])
    assert fetch.update_asset(store, ASSET) == 2
    assert calls == [None]


def test_update_appends_only_new_days(store, monkeypatch):
    store.upsert("TEST", bars("2024-01-01", [10, 11, 12]))
    calls = use_source(monkeypatch, [bars("2024-01-02", [11, 12, 13])])
    assert fetch.update_asset(store, ASSET) == 1
    assert calls == ["2023-12-24"]
    assert list(store.load("TEST")["close"]) == [10, 11, 12, 13]


def test_split_triggers_full_reload(store, monkeypatch):
    store.upsert("TEST", bars("2024-01-01", [100, 110, 120]))
    after_split = bars("2024-01-01", [50, 55, 60, 61])
    calls = use_source(monkeypatch, [after_split.iloc[1:], after_split])
    fetch.update_asset(store, ASSET)
    assert len(calls) == 2
    assert list(store.load("TEST")["close"]) == [50, 55, 60, 61]


def test_running_candle_is_dropped():
    today = pd.Timestamp.now("UTC").tz_localize(None).normalize()
    frame = bars((today - pd.Timedelta(days=1)).strftime("%Y-%m-%d"), [1, 2])
    assert len(fetch.clean(frame)) == 1


def test_close_outside_range_is_repaired():
    frame = bars("2020-01-01", [10.0]).assign(high=9.0, low=8.0)
    repaired = fetch.clean(frame)
    assert repaired["high"].iloc[0] == 10.0
    assert repaired["low"].iloc[0] == 8.0


def test_one_failure_does_not_stop_the_run(store, monkeypatch):
    def fake(symbol, start=None):
        if symbol == "BAD":
            raise RuntimeError("broken")
        return bars("2024-01-01", [1])

    monkeypatch.setitem(fetch.FETCHERS, "fake", fake)
    result = fetch.update_all(store, [Asset("BAD", "", "g", "fake"), ASSET], pause=0)
    assert result["failed"] == ["BAD"]
    assert result["ok"] == ["TEST"]
