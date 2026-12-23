"""Elliott wave count following docs/rules.md.

Counting works from the right edge: every count ends at the last pivot, because for a daily check only the wave
currently running matters. The last pivot is provisional, so the last wave always counts as in progress.

The maths runs on `y = direction * log(price)`. That way downward structures look like upward ones in the code and
every rule is written only once.
"""

from dataclasses import dataclass
from math import exp, log

from .pivots import Pivot

IMPULSE_LABELS = ("0", "1", "2", "3", "4", "5")
CORRECTION_LABELS = ("0", "A", "B", "C")
DOUBLE_LABELS = ("0", "W", "X", "Y")
TRIANGLE_LABELS = ("0", "a", "b", "c", "d", "e")

ZIGZAG_MAX_B = 0.9
FLAT_MAX_B = 1.382
MAX_C_RATIO = 2.618
CORRECTION_ROLES = {"zigzag": "535", "flat": "335", "double": "333"}
TIME_RATIO_LIMIT = 20
MAX_SUB_PIVOTS = 40


@dataclass(frozen=True)
class Count:
    kind: str  # "impulse", "diagonal", "zigzag", "flat", "double", "triangle"
    direction: int  # direction of the structure: 1 up, -1 down
    stage: str  # wave in progress
    labels: tuple[str, ...]
    points: tuple[Pivot, ...]
    bias: str  # "long", "short", "neutral"
    invalidation: float
    targets: tuple[float, ...]
    score: float
    components: dict[str, float]
    horizon_days: int  # rough expectation: how long the comparable wave took


def project(base: float, start: float, end: float, factor: float, sign: int) -> float:
    """Projects `factor` times the distance start-end from `base`.

    Linear upwards, because logarithmic targets explode for large waves. Logarithmic downwards, otherwise targets
    would turn negative.
    """
    if sign == 1:
        return base + factor * abs(end - start)
    return base * (min(start, end) / max(start, end)) ** factor


def near(value: float, references: tuple[float, ...], tolerance: float) -> float:
    """1.0 exactly on a reference value, falling to 0 at a distance of `tolerance` in logarithms."""
    if value <= 0:
        return 0.0
    return max(max(0.0, 1 - abs(log(value / reference)) / tolerance) for reference in references)


def score(components: dict[str, float], params: dict) -> float:
    weights = params["weights"]
    prior = params["evidence_prior"]
    total = sum(weights[name] * value for name, value in components.items())
    weight = sum(weights[name] for name in components)
    return round(100 * (total + prior * 0.5) / (weight + prior), 1)


def spans(pivots: list[Pivot], start: int, end: int) -> bool:
    """True if all pivots between start and end lie within this wave."""
    low, high = sorted((pivots[start].price, pivots[end].price))
    return all(low < pivot.price < high for pivot in pivots[start + 1 : end])


def paths(pivots: list[Pivot], length: int):
    """All pivot sequences of this length that end at the last pivot. Pivots in between are subwaves."""

    def extend(path: list[int]):
        if len(path) == length:
            yield path
            return
        for index in range(path[0] - 1, -1, -2):
            if spans(pivots, index, path[0]):
                yield from extend([index, *path])

    yield from extend([len(pivots) - 1])


def impulse_is_valid(y: list[float]) -> bool:
    """Checks the hard rules. `y` is normalised, so the impulse always runs upwards."""
    waves = len(y) - 1
    if waves >= 2 and y[2] <= y[0]:
        return False
    if waves >= 4 and y[3] <= y[1]:
        return False
    if waves >= 4 and y[4] <= y[1]:
        return False
    if waves == 5:
        wave1, wave3, wave5 = y[1] - y[0], y[3] - y[2], y[5] - y[4]
        if wave3 < wave1 and wave3 < wave5:
            return False
    return True


def diagonal_is_valid(y: list[float]) -> bool:
    """Contracting diagonal: wave 4 overlaps wave 1 and the waves keep getting shorter."""
    waves = len(y) - 1
    if waves < 4 or y[2] <= y[0] or y[3] <= y[1]:
        return False
    if not y[2] < y[4] <= y[1]:
        return False
    if y[3] - y[2] >= y[1] - y[0] or y[3] - y[4] >= y[1] - y[2]:
        return False
    return waves == 4 or y[5] - y[4] < y[3] - y[2]


class Structure:
    """Checks on finer pivots whether a wave splits into five (motive) or three (corrective) subwaves."""

    def __init__(self, fine: list[Pivot]):
        self.fine = fine
        self.memo: dict[tuple, bool | None] = {}

    def fits(self, start: Pivot, end: Pivot, role: str) -> bool | None:
        """None means unknown: the finer pivots show no subwaves or do not fit the wave."""
        key = (start.date, end.date, role)
        if key not in self.memo:
            self.memo[key] = self._check(start, end, role)
        return self.memo[key]

    def _check(self, start: Pivot, end: Pivot, role: str) -> bool | None:
        sub = [pivot for pivot in self.fine if start.date <= pivot.date <= end.date]
        if not 3 <= len(sub) <= MAX_SUB_PIVOTS or sub[0].date != start.date or sub[-1].date != end.date:
            return None
        sign = 1 if sub[0].kind == "low" else -1

        def normed(indices: list[int]) -> list[float]:
            return [sign * log(sub[i].price) for i in indices]

        motive = any(
            indices[0] == 0 and (impulse_is_valid(normed(indices)) or diagonal_is_valid(normed(indices)))
            for indices in paths(sub, 6)
        )
        if role == "5":
            return motive
        return not motive and any(indices[0] == 0 for indices in paths(sub, 4))


def structure_score(points: list[Pivot], roles: str, structure: Structure | None) -> float | None:
    """Share of completed waves with a fitting subdivision. The wave in progress does not count."""
    if structure is None:
        return None
    waves = zip(points, points[1:-1], roles)
    results = [structure.fits(start, end, role) for start, end, role in waves]
    known = [result for result in results if result is not None]
    return sum(known) / len(known) if known else None


def add_structure(components: dict, points: list[Pivot], roles: str, structure: Structure | None) -> None:
    value = structure_score(points, roles, structure)
    if value is not None:
        components["structure"] = value


def time_score(points: list[Pivot]) -> float:
    """Scores completed waves only, the running one can still grow."""
    days = [(b.date - a.date).days for a, b in zip(points, points[1:])][:-1]
    if len(days) < 2 or min(days) <= 0:
        return 0.0
    return max(0.0, 1 - log(max(days) / min(days)) / log(TIME_RATIO_LIMIT))


def origin_score(pivots: list[Pivot], start: int, end_date, sign: int) -> float:
    """1.0 if the start of the structure is an extreme over at least its own duration."""
    origin = pivots[start]
    since = origin.date - (end_date - origin.date)
    earlier = [pivot for pivot in pivots[:start] if pivot.date >= since]
    if not earlier:
        return 0.0
    return float(all(sign * pivot.price > sign * origin.price for pivot in earlier))


def to_price(y: float, sign: int) -> float:
    return exp(sign * y)


def impulse(pivots: list[Pivot], indices: list[int], params: dict, structure: Structure | None = None) -> Count | None:
    points = [pivots[i] for i in indices]
    sign = 1 if points[0].kind == "low" else -1
    y = [sign * log(point.price) for point in points]
    waves = len(y) - 1
    if not impulse_is_valid(y):
        return None

    tolerance = params["fib_tolerance"]
    wave1 = y[1] - y[0]
    retrace2 = (y[1] - y[2]) / wave1
    components = {
        "retrace2": near(retrace2, (0.382, 0.5, 0.618), tolerance),
        "origin": origin_score(pivots, indices[0], points[-1].date, sign),
    }
    if waves >= 3:
        wave3 = y[3] - y[2]
        components["wave3"] = near(wave3 / wave1, (1.618, 2.618), tolerance)
        components["time"] = time_score(points)
    if waves >= 4:
        retrace4 = (y[3] - y[4]) / wave3
        components["retrace4"] = near(retrace4, (0.236, 0.382, 0.5), tolerance)
        components["alternation"] = min(1.0, abs(retrace2 - retrace4) / 0.3)
    if waves == 5:
        components["wave5"] = near((y[5] - y[4]) / wave1, (0.618, 1.0), tolerance)
    add_structure(components, points, "53535", structure)

    prices = [point.price for point in points]
    if waves <= 3:
        levels = [project(prices[2], prices[0], prices[1], factor, sign) for factor in (1.0, 1.618, 2.618)]
        invalidation = y[0] if waves == 2 else y[1]
    else:
        levels = [
            project(prices[4], prices[0], prices[1], 0.618, sign),
            project(prices[4], prices[0], prices[1], 1.0, sign),
            project(prices[4], prices[0], prices[3], 0.618, sign),
        ]
        if wave3 < wave1:
            cap = project(prices[4], prices[2], prices[3], 1.0, sign)
            levels = [sign * min(sign * level, sign * cap) for level in levels]
        invalidation = y[1] if waves == 4 else y[4]

    bias = "neutral" if waves == 5 else ("long" if sign == 1 else "short")
    return Count(
        kind="impulse",
        direction=sign,
        stage=str(waves),
        labels=IMPULSE_LABELS[: waves + 1],
        points=tuple(points),
        bias=bias,
        invalidation=to_price(invalidation, sign),
        targets=tuple(sorted(set(levels), key=lambda level: sign * level)),
        score=score(components, params),
        components=components,
        horizon_days=(points[1].date - points[0].date).days,
    )


def diagonal(pivots: list[Pivot], indices: list[int], params: dict) -> Count | None:
    points = [pivots[i] for i in indices]
    sign = 1 if points[0].kind == "low" else -1
    y = [sign * log(point.price) for point in points]
    if not diagonal_is_valid(y):
        return None

    waves = len(y) - 1
    tolerance = params["fib_tolerance"]
    components = {
        "retrace2": near((y[1] - y[2]) / (y[1] - y[0]), (0.618, 0.786), tolerance),
        "diagonal_shape": near((y[3] - y[2]) / (y[1] - y[0]), (0.618, 0.786), tolerance),
        "origin": origin_score(pivots, indices[0], points[-1].date, sign),
    }
    prices = [point.price for point in points]
    levels = [project(prices[4], prices[2], prices[3], factor, sign) for factor in (0.618, 1.0)]
    side = "long" if sign == 1 else "short"
    return Count(
        kind="diagonal",
        direction=sign,
        stage=str(waves),
        labels=IMPULSE_LABELS[: waves + 1],
        points=tuple(points),
        bias=side if waves == 4 else "neutral",
        invalidation=to_price(y[2] if waves == 4 else y[4], sign),
        targets=tuple(levels),
        score=score(components, params),
        components=components,
        horizon_days=(points[1].date - points[0].date).days,
    )


def trend_context(pivots: list[Pivot], start: int, trend: int) -> float | None:
    """Returns the start of the trend before a correction in y coordinates, if there was a trend."""
    earlier = [trend * log(pivot.price) for pivot in pivots[:start]]
    if not earlier:
        return None
    origin = earlier.index(min(earlier))
    if not spans(pivots, origin, start):
        return None
    return earlier[origin]


def is_double(points: list[Pivot], params: dict, structure: Structure | None) -> bool:
    """W-X-Y looks like A-B-C on this degree. Only the first wave tells them apart: three subwaves instead of five."""
    return bool(params.get("double_corrections") and structure and structure.fits(points[0], points[1], "3"))


def correction(
    pivots: list[Pivot], indices: list[int], params: dict, structure: Structure | None = None
) -> Count | None:
    points = [pivots[i] for i in indices]
    trend = 1 if points[0].kind == "high" else -1
    y = [trend * log(point.price) for point in points]
    trend_start = trend_context(pivots, indices[0], trend)
    if trend_start is None or min(y[1:]) <= trend_start:
        return None

    tolerance = params["fib_tolerance"]
    wave_a = y[0] - y[1]
    depth_b = (y[2] - y[1]) / wave_a
    if depth_b > FLAT_MAX_B:
        return None
    kind = "zigzag" if depth_b < ZIGZAG_MAX_B else "flat"
    if kind == "zigzag" and is_double(points, params, structure):
        kind = "double"
    trend_length = y[0] - trend_start
    components = {
        "b_depth": near(depth_b, (1.0, 1.236) if kind == "flat" else (0.382, 0.5, 0.618), tolerance),
        "retrace_trend": near((y[0] - min(y[1:])) / trend_length, (0.382, 0.5, 0.618), tolerance),
    }
    add_structure(components, points, CORRECTION_ROLES[kind], structure)

    prices = [point.price for point in points]
    c_levels = sorted(
        (project(prices[2], prices[0], prices[1], factor, -trend) for factor in (0.618, 1.0, 1.618)),
        key=lambda level: -trend * level,
    )
    if len(y) == 3:
        stage, bias, invalidation, levels = "B", "neutral", y[0], c_levels
    else:
        wave_c = y[2] - y[3]
        if wave_c / wave_a > MAX_C_RATIO:
            return None
        components["c_ratio"] = near(wave_c / wave_a, (0.618, 1.0, 1.618), tolerance)
        stage, invalidation = "C", trend_start
        if wave_c / wave_a >= 0.618:
            bias = "long" if trend == 1 else "short"
            origin = to_price(trend_start, trend)
            levels = [
                prices[0],
                project(prices[0], origin, prices[0], 0.618, trend),
                project(prices[0], origin, prices[0], 1.0, trend),
            ]
        else:
            bias, levels = "neutral", c_levels

    return Count(
        kind=kind,
        direction=-trend,
        stage=stage,
        labels=(DOUBLE_LABELS if kind == "double" else CORRECTION_LABELS)[: len(y)],
        points=tuple(points),
        bias=bias,
        invalidation=to_price(invalidation, trend),
        targets=tuple(levels),
        score=score(components, params),
        components=components,
        horizon_days=(points[-1].date - points[0].date).days,
    )


def triangle(pivots: list[Pivot], indices: list[int], params: dict) -> Count | None:
    points = [pivots[i] for i in indices]
    trend = 1 if points[0].kind == "high" else -1
    y = [trend * log(point.price) for point in points]
    trend_start = trend_context(pivots, indices[0], trend)
    if trend_start is None or min(y[1:]) <= trend_start:
        return None

    lengths = [abs(b - a) for a, b in zip(y, y[1:])]
    if any(later >= earlier for earlier, later in zip(lengths, lengths[1:])):
        return None

    tolerance = params["fib_tolerance"]
    ratios = [later / earlier for earlier, later in zip(lengths, lengths[1:-1])]
    components = {
        "contraction": sum(near(ratio, (0.618,), tolerance) for ratio in ratios) / len(ratios),
        "retrace_trend": near((y[0] - min(y[1:])) / (y[0] - trend_start), (0.382, 0.5, 0.618), tolerance),
    }
    levels = [project(points[5].price, points[0].price, points[1].price, factor, trend) for factor in (0.618, 1.0)]
    return Count(
        kind="triangle",
        direction=-trend,
        stage="E",
        labels=TRIANGLE_LABELS,
        points=tuple(points),
        bias="long" if trend == 1 else "short",
        invalidation=to_price(y[3], trend),
        targets=tuple(levels),
        score=score(components, params),
        components=components,
        horizon_days=(points[1].date - points[0].date).days,
    )


def find_counts(pivots: list[Pivot], params: dict, fine: list[Pivot] | None = None) -> list[Count]:
    """All rule-conforming counts that end at the current edge, best first.

    `fine` are pivots of a smaller degree, used to check the inner structure of the waves.
    """
    window = pivots[-params["max_pivots"] :]
    if len(window) < 3:
        return []

    structure = Structure(fine) if fine else None
    candidates = []
    for length in (3, 4, 5, 6):
        candidates += [impulse(window, indices, params, structure) for indices in paths(window, length)]
    for length in (5, 6):
        candidates += [diagonal(window, indices, params) for indices in paths(window, length)]
    for length in (3, 4):
        candidates += [correction(window, indices, params, structure) for indices in paths(window, length)]
    candidates += [triangle(window, indices, params) for indices in paths(window, 6)]

    counts = [count for count in candidates if count is not None]
    return sorted(counts, key=lambda count: (-count.score, count.points[0].date))
