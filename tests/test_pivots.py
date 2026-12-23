import pandas as pd

from elliott_scanner.chart import safe_name
from elliott_scanner.pivots import resample_weekly, zigzag


def bars_from(closes: list[float]) -> pd.DataFrame:
    index = pd.date_range("2024-01-01", periods=len(closes), freq="D", name="date")
    closes_series = pd.Series(closes, index=index, dtype=float)
    return pd.DataFrame(
        {
            "open": closes_series,
            "high": closes_series + 0.5,
            "low": closes_series - 0.5,
            "close": closes_series,
            "volume": 1.0,
        }
    )


def ramp(*points: float, step: float = 1.0) -> list[float]:
    values = [points[0]]
    for point in points[1:]:
        while abs(point - values[-1]) > step / 2:
            values.append(values[-1] + (step if point > values[-1] else -step))
    return values


def test_finds_alternating_turns():
    found = zigzag(bars_from(ramp(100, 130, 110, 150, 120)), atr_factor=3)
    assert [p.kind for p in found] == ["low", "high", "low", "high", "low"]
    assert [p.price for p in found] == [99.5, 130.5, 109.5, 150.5, 119.5]


def test_small_noise_is_ignored():
    found = zigzag(bars_from(ramp(100, 130, 128, 131, 100)), atr_factor=4)
    assert [p.price for p in found if p.kind == "high"] == [131.5]


def test_last_pivot_is_provisional_and_rest_confirmed():
    found = zigzag(bars_from(ramp(100, 130, 110, 150)), atr_factor=3)
    assert found[-1].confirmed_at is None
    assert all(p.confirmed_at is not None for p in found[:-1])


def test_no_lookahead():
    """Pivots established with data up to day X must not change with later prices."""
    bars = bars_from(ramp(100, 130, 110, 150, 120, 170, 140))
    full = zigzag(bars, atr_factor=3)
    for pivot in full:
        assert pivot.confirmed_at is None or pivot.confirmed_at > pivot.date
    for cut in range(20, len(bars)):
        partial = [p for p in zigzag(bars.iloc[:cut], atr_factor=3) if p.confirmed_at is not None]
        assert partial == full[: len(partial)]


def test_empty_input():
    assert zigzag(bars_from([])) == []


def test_weekly_resample_keeps_extremes():
    bars = bars_from(ramp(100, 120, 90))
    weekly = resample_weekly(bars)
    assert weekly["high"].max() == bars["high"].max()
    assert weekly["low"].min() == bars["low"].min()


def test_safe_name_is_valid_on_windows():
    assert safe_name("BTC/USDT") == "BTC_USDT"
    assert safe_name("^GDAXI") == "GDAXI"
    assert safe_name("SAP.DE") == "SAP.DE"
