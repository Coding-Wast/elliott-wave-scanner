"""Fibonacci zones for entry, stop and exit per wave count.

Retracements are computed linearly in price, the way a Fibonacci tool shows them on a chart. The zones are the
textbook ranges of Elliott theory; no edge is proven by them (docs/backtest.md).
"""

from dataclasses import dataclass, replace

from .waves import Count, project


@dataclass(frozen=True)
class TradeZone:
    side: str  # "long" or "short"
    entry: tuple[float, float] | None  # None: no entry, the zone only serves the exit
    stop: float
    exit: tuple[float, float] | None  # None: all targets are already behind the price
    basis: str

    @property
    def sign(self) -> int:
        return 1 if self.side == "long" else -1

    def next_exit(self, close: float) -> float | None:
        """Next target ahead of the price. If the price is already inside the zone, this is its far end."""
        if self.exit is None:
            return None
        near, far = self.exit if self.side == "long" else self.exit[::-1]
        return near if self.sign * (near - close) > 0 else far

    def in_exit(self, close: float) -> bool:
        return self.exit is not None and self.exit[0] <= close <= self.exit[1]

    def position(self, close: float) -> str:
        """Position of the price relative to the entry zone: "below", "inside" or "above"."""
        if self.entry is None:
            return "no entry"
        if close < self.entry[0]:
            return "below"
        return "above" if close > self.entry[1] else "inside"

    def is_open(self, close: float) -> bool:
        return self.position(close) == "inside"


def retrace(start: float, end: float, ratio: float) -> float:
    return end - ratio * (end - start)


def band(first: float, second: float) -> tuple[float, float]:
    return min(first, second), max(first, second)


def exit_band(targets: tuple[float, ...], close: float, sign: int) -> tuple[float, float]:
    """The first pair of targets whose far end is still ahead of the price, otherwise the last pair."""
    pairs = list(zip(targets, targets[1:])) or [(targets[0], targets[0])]
    for near_level, far_level in pairs:
        if sign * (far_level - close) > 0:
            return band(near_level, far_level)
    return band(*pairs[-1])


def opposite(side: str) -> str:
    return "short" if side == "long" else "long"


def after_motive(count: Count, close: float, side: str, prices: list[float]) -> TradeZone:
    """Wave 5 in progress: the target zone is also the range for the opposite direction."""
    sign = count.direction
    zone = exit_band(count.targets, close, sign)
    stop = project(prices[4], prices[0], prices[1], 1.618, sign)
    if sign * (stop - max(zone, key=lambda level: sign * level)) <= 0:
        stop = project(max(zone, key=lambda level: sign * level), prices[0], prices[1], 0.382, sign)
    back = band(retrace(prices[0], prices[-1], 0.382), retrace(prices[0], prices[-1], 0.618))
    return TradeZone(opposite(side), zone, stop, back, "target zone wave 5")


def motive_zone(count: Count, close: float) -> TradeZone:
    prices = [point.price for point in count.points]
    sign = count.direction
    side = "long" if sign == 1 else "short"
    exits = exit_band(count.targets, close, sign)

    if count.stage == "5":
        return after_motive(count, close, side, prices)
    if count.stage == "2":
        entry = band(retrace(prices[0], prices[1], 0.5), retrace(prices[0], prices[1], 0.786))
        return TradeZone(side, entry, count.invalidation, exits, "50-78.6% of wave 1")
    if count.stage == "3":
        return TradeZone(side, None, count.invalidation, exits, "targets wave 3")
    if count.kind == "diagonal":
        entry = band(retrace(prices[2], prices[3], 0.618), retrace(prices[2], prices[3], 0.786))
        return TradeZone(side, entry, count.invalidation, exits, "61.8-78.6% of wave 3")
    deep = retrace(prices[2], prices[3], 0.5)
    deep = sign * max(sign * deep, sign * count.invalidation)
    entry = band(retrace(prices[2], prices[3], 0.236), deep)
    return TradeZone(side, entry, count.invalidation, exits, "23.6-50% of wave 3")


def correction_zone(count: Count, close: float) -> TradeZone:
    prices = [point.price for point in count.points]
    trend = -count.direction
    side = "long" if trend == 1 else "short"

    if count.stage == "B":
        ratios = (0.9, 1.0) if count.kind == "flat" else (0.5, 0.786)
        entry = band(*(retrace(prices[0], prices[1], ratio) for ratio in ratios))
        stop = retrace(prices[0], prices[1], 1.236) if count.kind == "flat" else count.invalidation
        basis = "90-100% of wave A" if count.kind == "flat" else "50-78.6% of wave A"
        return TradeZone(opposite(side), entry, stop, exit_band(count.targets, close, -trend), basis)

    entry = band(*(project(prices[2], prices[0], prices[1], factor, -trend) for factor in (0.618, 1.0)))
    stop = project(prices[2], prices[0], prices[1], 1.618, -trend)
    back = band(retrace(prices[0], prices[3], 0.618), prices[0])
    return TradeZone(side, entry, stop, back, "wave C = 0.618-1 × wave A")


def triangle_zone(count: Count, close: float) -> TradeZone:
    prices = [point.price for point in count.points]
    trend = -count.direction
    entry = band(retrace(prices[3], prices[4], 0.618), retrace(prices[3], prices[4], 0.786))
    side = "long" if trend == 1 else "short"
    return TradeZone(side, entry, count.invalidation, exit_band(count.targets, close, trend), "wave e = 61.8-78.6% of d")


def raw_zone(count: Count, close: float) -> TradeZone:
    if count.kind in ("impulse", "diagonal"):
        return motive_zone(count, close)
    if count.kind == "triangle":
        return triangle_zone(count, close)
    return correction_zone(count, close)


def without_passed_exit(zone: TradeZone, close: float) -> TradeZone:
    far = max(zone.exit, key=lambda level: zone.sign * level)
    return zone if zone.sign * (far - close) > 0 else replace(zone, exit=None)


def trade_zone(count: Count, close: float) -> TradeZone:
    return without_passed_exit(raw_zone(count, close), close)


def deep_zone(count: Count, close: float) -> TradeZone:
    """Deeper zones, only for the Deep Zone portfolio.

    Wave 4 at 38.2-61.8% of wave 3 instead of 23.6-50%, wave C at 61.8-78.6% of the trend being corrected instead
    of C = 0.618-1 × A. Everything else as in the scanner.
    """
    zone = raw_zone(count, close)
    prices = [point.price for point in count.points]
    if count.kind == "impulse" and count.stage == "4":
        sign = count.direction
        deep = retrace(prices[2], prices[3], 0.618)
        deep = sign * max(sign * deep, sign * count.invalidation)
        entry = band(retrace(prices[2], prices[3], 0.382), deep)
        zone = replace(zone, entry=entry, basis="38.2-61.8% of wave 3")
    elif count.kind in ("zigzag", "flat", "double") and count.stage == "C":
        origin = count.invalidation  # for wave C the invalidation is the origin of the trend (waves.correction)
        entry = band(retrace(origin, prices[0], 0.618), retrace(origin, prices[0], 0.786))
        zone = replace(zone, entry=entry, basis="61.8-78.6% of the trend")
    return without_passed_exit(zone, close)
