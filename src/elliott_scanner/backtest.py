"""Backtest of the wave counts.

At every as-of date the engine only sees prices up to that day. Entry is at the next open, the stop is the
invalidation, exit at the first target or after a maximum holding period.

The hit rate alone says little: with a reward/risk of 3, the target is reached by chance in about every fourth case.
So every signal gets a placebo trade with the same percentage distances, in the same asset, but entered at a random
time nearby. What is measured is the difference to it.

The universe consists of today's index members, that is of survivors, for which buying setbacks has almost always
paid off in hindsight. A second placebo trade therefore enters on a random day with an equally deep drop from the
one-year high. Only the edge over that is an edge of the wave count rather than of plain dip buying.

Besides the trades by bias, the test checks the Fibonacci zones: if the price is inside the entry zone on the as-of
date, the trade uses the zone's stop and next exit (columns `z_*`).
"""

import logging
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

from . import scan
from .config import Asset
from .pivots import atr
from .store import Store
from .zones import trade_zone

log = logging.getLogger(__name__)

COST = 0.002  # fees and spread for buying and selling together
FORWARD_BARS = (20, 60, 120, 250)
BARS_PER_DAY = 5 / 7
MIN_HOLD_BARS = 40
MAX_HOLD_BARS = 500
PLACEBO_RANGE = 250
MATCHED_RANGE = 500
DRAWDOWN_TOLERANCE = 0.05
SPLIT_DATE = "2018-01-01"
SIGNS = {"long": 1, "short": -1}
MARKETS = {
    "Indices": ["indices"],
    "S&P 100 and Dow": ["sp100", "dow_extras"],
    "DAX": ["dax"],
    "Hang Seng": ["hsi"],
    "Precious metals": ["metals"],
    "Crypto": ["crypto"],
}
TRADE_COLUMNS = ["outcome", "ret", "held", "placebo_outcome", "placebo_ret", "matched_outcome", "matched_ret"]


def simulate(opens, highs, lows, closes, entry: int, target: float, stop: float, max_bars: int, sign: int = 1):
    """Plays through one trade, `sign` is 1 for long and -1 for short. Without later data it stays "open".

    If stop and target are touched on the same day, the stop counts: daily candles do not show the order, and this way
    the test does not overstate the result.
    """
    start = opens[entry]
    last = entry + max_bars - 1
    for i in range(entry, min(last + 1, len(opens))):
        if sign == 1:
            hit_stop, hit_target = lows[i] <= stop, highs[i] >= target
            stop_fill, target_fill = min(stop, opens[i]), max(target, opens[i])
        else:
            hit_stop, hit_target = highs[i] >= stop, lows[i] <= target
            stop_fill, target_fill = max(stop, opens[i]), min(target, opens[i])
        if hit_stop:
            return "stop", sign * (stop_fill / start - 1) - COST, i - entry + 1
        if hit_target:
            return "target", sign * (target_fill / start - 1) - COST, i - entry + 1
    if last >= len(opens):
        return "open", np.nan, np.nan
    return "timeout", sign * (closes[last] / start - 1) - COST, max_bars


def hold_bars(horizon_days: int) -> int:
    return int(np.clip(2 * horizon_days * BARS_PER_DAY, MIN_HOLD_BARS, MAX_HOLD_BARS))


class Market:
    """Prices of one asset as arrays, plus the placebo trades for this asset."""

    def __init__(self, bars: pd.DataFrame, first: int, rng: np.random.Generator):
        self.prices = tuple(bars[name].to_numpy() for name in ("open", "high", "low", "close"))
        self.first = first
        self.rng = rng
        self.size = len(bars)
        self.drawdown = (bars["close"] / bars["high"].rolling(250, min_periods=50).max() - 1).to_numpy()

    def trade(self, i: int, target: float, stop: float, max_bars: int, sign: int, prefix: str = "") -> dict:
        """Real trade after as-of date i and both placebos with the same percentage distances."""
        entry = i + 1
        opens = self.prices[0]
        outcome, result, held = simulate(*self.prices, entry, target, stop, max_bars, sign)
        row = {f"{prefix}outcome": outcome, f"{prefix}ret": result, f"{prefix}held": held}

        reward = sign * (target / opens[entry] - 1)
        risk = sign * (1 - stop / opens[entry])
        if reward <= 0 or risk <= 0:
            return row

        def placebo(day: int) -> tuple:
            base = opens[day]
            return simulate(
                *self.prices, day, base * (1 + sign * reward), base * (1 - sign * risk), max_bars, sign
            )

        day = int(self.rng.integers(max(self.first, i - PLACEBO_RANGE), min(self.size - 1, i + PLACEBO_RANGE)))
        row[f"{prefix}placebo_outcome"], row[f"{prefix}placebo_ret"], _ = placebo(day)

        days = np.arange(max(self.first, i - MATCHED_RANGE), min(self.size - 1, i + MATCHED_RANGE))
        similar = days[np.abs(self.drawdown[days - 1] - self.drawdown[i]) <= DRAWDOWN_TOLERANCE]
        if len(similar):
            row[f"{prefix}matched_outcome"], row[f"{prefix}matched_ret"], _ = placebo(int(self.rng.choice(similar)))
        return row

    def play(self, i: int, plan: dict) -> dict:
        row = {}
        if "side" in plan:
            row |= self.trade(i, plan["target"], plan["stop"], plan["max_bars"], SIGNS[plan["side"]])
        if "z_side" in plan:
            row |= self.trade(i, plan["z_target"], plan["z_stop"], plan["max_bars"], SIGNS[plan["z_side"]], "z_")
        return row


def setup_fields(setup: scan.Setup, params: dict) -> dict:
    """What an as-of date records about the count."""
    count = setup.count
    return {
        "kind": count.kind,
        "stage": count.stage,
        "degree": setup.degree,
        "bias": count.bias,
        "score": count.score,
        "structure": count.components.get("structure"),
        "potential": setup.potential,
        "risk": setup.risk,
        "reward_risk": setup.reward_risk,
        "horizon_days": count.horizon_days,
        "eligible": scan.is_eligible(setup, params, count.bias),
    }


def trade_plan(setup: scan.Setup) -> dict:
    """Trade by bias and trade from the zone, as far as they exist on this day."""
    count = setup.count
    plan: dict = {"max_bars": hold_bars(count.horizon_days)}
    if count.bias != "neutral" and setup.potential is not None:
        plan |= {"side": count.bias, "target": setup.target, "stop": count.invalidation}
    zone = trade_zone(count, setup.close)
    target = zone.next_exit(setup.close)
    if zone.is_open(setup.close) and target is not None:
        plan |= {"z_side": zone.side, "z_target": target, "z_stop": zone.stop}
    return plan


def run_symbol(asset: Asset, bars: pd.DataFrame, params: dict, start: str, step: int) -> list[dict]:
    opens, _, _, closes = (bars[name].to_numpy() for name in ("open", "high", "low", "close"))
    ranges = atr(bars).to_numpy()
    trend = bars["close"].rolling(200).mean().to_numpy()
    first = max(int(bars.index.searchsorted(pd.Timestamp(start))), params["min_bars"])
    market = Market(bars, first, np.random.default_rng(zlib.crc32(asset.symbol.encode())))
    top_degree = params["degrees"][-1]

    rows = []
    for i in range(first, len(bars) - 1, step):
        entry = i + 1
        row: dict = {"symbol": asset.symbol, "group": asset.group, "date": bars.index[i]}
        row["above_sma200"] = bool(closes[i] > trend[i]) if not np.isnan(trend[i]) else None
        for bars_ahead in FORWARD_BARS:
            end = entry + bars_ahead
            row[f"fwd{bars_ahead}"] = closes[end] / opens[entry] - 1 if end < len(bars) else np.nan

        setups = scan.find_setups(bars.iloc[: i + 1], params)
        if setups:
            setup = setups[0]
            count = setup.count
            higher = next(
                (
                    item
                    for item in setups
                    if item.timeframe == top_degree["timeframe"] and item.atr_factor == top_degree["atr_factor"]
                ),
                None,
            )
            row.update(
                setup_fields(setup, params),
                higher_bias=higher.count.bias if higher else "none",
                bounce_atr=(closes[i] - count.points[-1].price) / ranges[i],
            )
            plan = trade_plan(setup)
            row.update({key: plan[key] for key in ("side", "z_side") if key in plan})
            row.update(market.play(i, plan))
        rows.append(row)
    return rows


def _run_task(task: tuple) -> list[dict]:
    asset, path, params, start, step = task
    store = Store(path)
    bars = store.load(asset.symbol)
    store.close()
    return run_symbol(asset, bars, params, start, step) if len(bars) > params["min_bars"] else []


def run(assets: list[Asset], path: Path, params: dict, start: str, step: int, workers: int) -> pd.DataFrame:
    rows: list[dict] = []
    tasks = [(asset, path, params, start, step) for asset in assets]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_run_task, task) for task in tasks]
        for done, future in enumerate(as_completed(futures), 1):
            rows.extend(future.result())
            log.info("%d/%d Werte fertig", done, len(tasks))
    return pd.DataFrame(rows).sort_values(["date", "symbol"]).reset_index(drop=True)


def t_value(edge: pd.Series, dates: pd.Series) -> float:
    """Averages per month first, because signals of the same month are correlated."""
    months = edge.groupby(dates.dt.to_period("M")).mean()
    deviation = months.std()
    return months.mean() / deviation * len(months) ** 0.5 if deviation and deviation > 0 else np.nan


def stats(frame: pd.DataFrame) -> dict | None:
    trades = frame[frame["outcome"].isin(["target", "stop", "timeout"]) & frame["placebo_ret"].notna()]
    if len(trades) < 30:
        return None
    edge = trades["ret"] - trades["placebo_ret"]
    years = edge.groupby(trades["date"].dt.year).mean()
    matched = trades[trades["matched_ret"].notna()]
    dip_edge = matched["ret"] - matched["matched_ret"]
    return {
        "n": len(trades),
        "target_rate": (trades["outcome"] == "target").mean(),
        "placebo_target_rate": (trades["placebo_outcome"] == "target").mean(),
        "ret": trades["ret"].mean(),
        "placebo": trades["placebo_ret"].mean(),
        "edge": edge.mean(),
        "t": t_value(edge, trades["date"]),
        "years_positive": (years > 0).mean(),
        "days": trades["held"].mean(),
        "per_year": trades["ret"].mean() / trades["held"].mean() * 250,
        "dip_edge": dip_edge.mean(),
        "dip_t": t_value(dip_edge, matched["date"]),
    }


def table(selections: dict[str, pd.DataFrame]) -> str:
    lines = [
        f"{'Selection':34}{'n':>7}{'Target':>7}{'Plac.':>7}{'Ret':>8}{'Plac.':>8}{'Edge':>9}{'t':>6}{'J+':>6}{'Days':>6}"
        f"{'p.a.':>8}{'vs Dip':>8}{'t':>6}"
    ]
    for name, frame in selections.items():
        row = stats(frame)
        if row is None:
            lines.append(f"{name:34}{'too few cases':>20}")
            continue
        lines.append(
            f"{name:34}{row['n']:7}{row['target_rate']:7.1%}{row['placebo_target_rate']:7.1%}{row['ret']:8.2%}{row['placebo']:8.2%}"
            f"{row['edge']:9.2%}{row['t']:6.1f}{row['years_positive']:6.0%}{row['days']:6.0f}"
            f"{row['per_year']:8.1%}{row['dip_edge']:8.2%}{row['dip_t']:6.1f}"
        )
    return "\n".join(lines)


def forward_table(frame: pd.DataFrame) -> str:
    """Return after fixed holding periods, minus the average over all as-of dates of the same asset."""
    lines = [f"{'Bias':12}{'n':>8}" + "".join(f"{f'{n} d':>10}" for n in FORWARD_BARS)]
    columns = [f"fwd{n}" for n in FORWARD_BARS]
    excess = frame[columns] - frame.groupby("symbol")[columns].transform("mean")
    for bias in ("long", "neutral", "short"):
        chosen = excess[frame["bias"] == bias]
        lines.append(f"{bias:12}{len(chosen):8}" + "".join(f"{chosen[c].mean():10.2%}" for c in columns))
    return "\n".join(lines)


def zone_trades(period: pd.DataFrame, side: str) -> pd.DataFrame:
    """View of the zone trades with the same columns as the trades by bias."""
    chosen = period[period["z_side"] == side].drop(columns=TRADE_COLUMNS)
    return chosen.rename(columns={f"z_{name}": name for name in TRADE_COLUMNS})


def market_selections(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Signals and zones per market and side over the whole period."""
    selections = {}
    for market, groups in MARKETS.items():
        members = frame[frame["group"].isin(groups)]
        for side, name in (("long", "Long"), ("short", "Short")):
            selections[f"{market}, {name}"] = members[members["side"] == side]
            selections[f"{market}, zones {name}"] = zone_trades(members, side)
    return selections


def report(frame: pd.DataFrame) -> str:
    frame = frame.assign(date=pd.to_datetime(frame["date"]))
    parts = ["=== By market, whole period ===", table(market_selections(frame)), ""]
    for title, period in (
        ("Development up to 2017", frame[frame["date"] < SPLIT_DATE]),
        ("Test from 2018", frame[frame["date"] >= SPLIT_DATE]),
    ):
        long = period[period["side"] == "long"]
        short = period[period["side"] == "short"]
        eligible = long[long["eligible"] == True]  # noqa: E712
        short_eligible = short[short["eligible"] == True]  # noqa: E712
        zone_long = zone_trades(period, "long")
        zone_short = zone_trades(period, "short")
        scores = pd.cut(long["score"], [0, 60, 65, 70, 75, 100], right=False)
        selections = {
            "All long signals": long,
            "Top 20 criteria": eligible,
            "All short signals": short,
            "Short by top criteria": short_eligible,
            "Zones long": zone_long,
            "Zones long, structure fits": zone_long[zone_long["structure"] >= 0.99],
            "Zones short": zone_short,
            "Zones short, structure fits": zone_short[zone_short["structure"] >= 0.99],
            "Long, structure fits": long[long["structure"] >= 0.99],
            "Long, structure partly": long[(long["structure"] > 0) & (long["structure"] < 0.99)],
            "Long, structure does not fit": long[long["structure"] == 0],
            "Long, structure unknown": long[long["structure"].isna()],
            "Top 20, structure fits": eligible[eligible["structure"] >= 0.99],
        }
        selections |= {f"Wave {stage}": long[long["stage"] == stage] for stage in sorted(long["stage"].unique())}
        selections |= {f"Degree {degree}": long[long["degree"] == degree] for degree in sorted(long["degree"].unique())}
        selections |= {f"Pattern {kind}": long[long["kind"] == kind] for kind in sorted(long["kind"].unique())}
        selections |= {f"Score {bucket}": long[scores == bucket] for bucket in scores.cat.categories}
        selections |= {f"Group {group}": long[long["group"] == group] for group in sorted(long["group"].unique())}
        parts += [
            f"=== {title} ===",
            f"Buy and hold, all as-of dates: {period['fwd250'].mean():.1%} in 250 trading days",
            table(selections),
            "",
            "Return above the asset's average:",
            forward_table(period),
            "",
        ]
    return "\n".join(parts)
