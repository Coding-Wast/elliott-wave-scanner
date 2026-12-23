"""Paper trading: no real money, against portfolios the scanner trades by itself.

Execution is on daily candles and at the earliest with the first candle after the day of the order. That way no order
knows the price it is filled at, and the scanner enters at the next open as in the backtest. If stop and target touch
the same candle, the stop wins, as in the backtest. Costs are the same too: 0.1% per buy and sell.

The portfolio is kept in euro. Prices in USD and HKD use the daily close of EURUSD and EURHKD, crypto counts as USD.
A short ties up the entry value as collateral and earns the price difference, both in the asset's currency.

For every order of your own you can record your own count with invalidation and target; the scanner's count is stored
automatically. Which of the levels is reached first shows whose count was right, independent of stop and target.
"""

from dataclasses import dataclass
from datetime import date, datetime

import numpy as np
import pandas as pd

from . import backtest, report, scan, trend
from .config import Asset
from .store import Store
from .zones import deep_zone, trade_zone

FEE = backtest.COST / 2
SIZE = 0.05  # share of the portfolio value per position of the scanner portfolios
SIGNS = backtest.SIGNS
DEPOTS = {
    "you": "You",
    "watchlist": "Scanner: Watchlist",
    "entry_zones": "Scanner: Entry zones",
    "trend": "Rule: Trend following",
    "strength": "Rule: Relative strength",
    "deep_zone": "Scanner: Deep Zone",
}
SCANNER_DEPOTS = ("watchlist", "entry_zones")
RULE_DEPOTS = ("trend", "strength")
TREND_BARS = 200
READ_DAYS = 400  # calendar days for trend and strength: 12 month return and 200 day average
STOCK_GROUPS = ("sp100", "dow_extras", "dax", "hsi")  # relative strength among stocks only, as in the literature
BUY_RANK = 20
HOLD_RANK = 40  # buffer: what drops just out of the top 20 stays, otherwise there would be constant trading at the edge
NOTES = {
    "watchlist": "Trades the watchlist long and short, stop at the invalidation, target is the next price target.",
    "entry_zones": "Trades as soon as the price is inside an entry zone, with the zone's stop and exit.",
    "trend": f"No wave count. Long above the {TREND_BARS} day average with a positive 12 months, short the other way round, "
             "strongest trends first. Sells once the condition no longer holds. No stop, no target.",
    "strength": f"No wave count. Buys the {BUY_RANK} stocks with the highest return from 12 months to 1 month ago, "
                f"sells below rank {HOLD_RANK}. Long only, no stop, no target.",
    "deep_zone": "The scanner's count with deeper zones: wave 4 at 38.2-61.8%, wave C at 61.8-78.6% of the trend, "
                 "limit at the near edge of the zone, stop 1% beyond the far edge, at +10% half is sold and the stop "
                 "moves to the entry.",
}
DEEP_DEPOT = "deep_zone"
DEEP_STOP = 0.01  # stop 1% beyond the far edge of the zone
DEEP_DAYS = 30  # calendar days a limit order of the Deep Zone portfolio stays valid
FX = {"USD": "EURUSD=X", "HKD": "EURHKD=X"}
FX_ASSETS = [Asset(symbol, f"EUR/{name}", "fx", "yahoo", "Currencies") for name, symbol in FX.items()]
KINDS = {"market": "Market", "limit": "Limit", "stop": "Stop"}
OPEN_STATES = ("order", "position")
PARTIAL_SHARE = 0.5  # share sold in the partial sale
PARTIAL_MOVE = 0.10  # partial sale and stop to entry at 10% gain
RELATIVE = -1.0  # partial_at of an order: set the marks at entry, PARTIAL_MOVE from the entry price
PARTIAL_FIELDS = ("partial_at", "breakeven_at", "partial_date", "partial_price", "partial_fx", "partial_quantity")
REASONS = {
    "stop": "Stop", "target": "Target", "manual": "sold", "timeout": "Max duration",
    "expired": "expired", "cancelled": "cancelled", "rejected": "not enough cash",
}
WAVES = ("1", "2", "3", "4", "5", "A", "B", "C", "W", "X", "Y")
SOURCES = ("Primary scenario", "Alternative",
           *(DEPOTS[name] for name in (*SCANNER_DEPOTS, "deep_zone", *RULE_DEPOTS)),  # copied
           )
OWN = "own"


def currency(symbol: str) -> str:
    if "/" in symbol:
        return "USD"
    if symbol.endswith((".DE", ".PA")) or symbol == "^GDAXI":
        return "EUR"
    if symbol.endswith(".HK") or symbol == "^HSI":
        return "HKD"
    return "USD"


class Rates:
    """Exchange rates as units of foreign currency per euro, always the last close up to the day."""

    def __init__(self, store: Store):
        self.series = {name: store.load(symbol)["close"] for name, symbol in FX.items()}

    def at(self, name: str, day: pd.Timestamp) -> float | None:
        if name == "EUR":
            return 1.0
        series = self.series.get(name)
        if series is None or series.empty or day < series.index[0]:
            return None
        return float(series.asof(day))

    def along(self, name: str, days: pd.DatetimeIndex) -> np.ndarray:
        series = self.series.get(name)
        if name == "EUR" or series is None or series.empty:
            return np.ones(len(days))
        return series.asof(days).bfill().to_numpy()


def remaining(trade: dict) -> float:
    """Quantity after a partial sale."""
    return trade["quantity"] - (trade.get("partial_quantity") or 0.0)


def value_of(trade: dict, quantity: float, price, fx):
    entry = trade["entry_price"]
    return quantity * (entry + SIGNS[trade["side"]] * (price - entry)) / fx


def worth(trade: dict, price, fx):
    """Value of a position in euro. Long: quantity times price, short: collateral plus price difference."""
    return value_of(trade, remaining(trade), price, fx)


def entry_cost(trade: dict) -> float:
    return trade["quantity"] * trade["entry_price"] / trade["entry_fx"] * (1 + FEE)


def exit_proceeds(trade: dict) -> float:
    fee = remaining(trade) * trade["exit_price"] / trade["exit_fx"] * FEE
    return worth(trade, trade["exit_price"], trade["exit_fx"]) - fee


def partial_proceeds(trade: dict) -> float:
    """Proceeds of the partial sale in euro after costs, 0 without one."""
    if not trade.get("partial_date"):
        return 0.0
    quantity, price, fx = trade["partial_quantity"], trade["partial_price"], trade["partial_fx"]
    return value_of(trade, quantity, price, fx) - quantity * price / fx * FEE


def cash(capital: float, trades: list[dict]) -> float:
    spent = sum(entry_cost(trade) for trade in trades if trade["entry_date"])
    back = sum(exit_proceeds(trade) for trade in trades if trade["exit_date"])
    back += sum(partial_proceeds(trade) for trade in trades)
    return capital - spent + back


def fill_price(trade: dict, open_: float, high: float, low: float) -> float | None:
    """A limit buys at the price or below, a stop from the price on. Mirrored for shorts. A gap fills at the open."""
    kind, sign, level = trade["kind"], SIGNS[trade["side"]], trade["price"]
    if kind == "market":
        return open_
    if kind == "limit":
        if sign * (open_ - level) <= 0:
            return open_
        reached = low <= level if sign == 1 else high >= level
    else:
        if sign * (open_ - level) >= 0:
            return open_
        reached = high >= level if sign == 1 else low <= level
    return level if reached else None


def exit_price(trade: dict, open_: float, high: float, low: float) -> tuple[float, str] | None:
    """As in backtest.simulate: stop before target, a gap beyond the level fills at the open."""
    sign, stop, target = SIGNS[trade["side"]], trade["stop_loss"], trade["take_profit"]
    if stop is not None and (low <= stop if sign == 1 else high >= stop):
        return (min(stop, open_) if sign == 1 else max(stop, open_)), "stop"
    if target is not None and (high >= target if sign == 1 else low <= target):
        return (max(target, open_) if sign == 1 else min(target, open_)), "target"
    return None


def partial_marks(side: str, entry: float) -> tuple[float, float]:
    """Partial sale and stop to entry at PARTIAL_MOVE gain."""
    level = entry * (1 + SIGNS[side] * PARTIAL_MOVE)
    return level, level


def manage(trade: dict, stamp: str, open_: float, high: float, low: float, fx: float) -> float:
    """Partial sale and trailing the stop if neither stop nor target triggered. Returns the proceeds of the sale.

    The partial sale fills at the level like the target, at the open in case of a gap beyond it. The moved stop applies
    from the next candle on, because this candle's stop has already been checked.
    """
    sign, back = SIGNS[trade["side"]], 0.0
    mark = trade.get("partial_at")
    if mark and mark > 0 and not trade.get("partial_date") and (high >= mark if sign == 1 else low <= mark):
        price = max(mark, open_) if sign == 1 else min(mark, open_)
        trade |= {"partial_date": stamp, "partial_price": float(price), "partial_fx": fx,
                  "partial_quantity": trade["quantity"] * PARTIAL_SHARE}
        back = partial_proceeds(trade)
    level, entry, stop = trade.get("breakeven_at"), trade["entry_price"], trade["stop_loss"]
    if level and (high >= level if sign == 1 else low <= level) and (stop is None or sign * (entry - stop) > 0):
        trade["stop_loss"] = entry
    return back


def step(trade: dict, day: pd.Timestamp, bar: tuple, money: float, fx: float) -> float:
    """One candle for an order or position. Returns the free cash afterwards."""
    open_, high, low, close = (float(value) for value in bar)
    stamp = f"{day:%Y-%m-%d}"
    trade["checked"] = stamp
    if trade["status"] == "order":
        if trade["valid_until"] and stamp > trade["valid_until"]:
            trade |= {"status": "closed", "exit_reason": "expired"}
            return money
        fill = fill_price(trade, open_, high, low)
        if fill is None:
            return money
        trade |= {"entry_date": stamp, "entry_price": fill, "entry_fx": fx, "bars_held": 0}
        if entry_cost(trade) > money:
            trade |= {"status": "closed", "exit_reason": "rejected", "entry_date": None, "entry_price": None, "entry_fx": None}
            return money
        trade["status"] = "position"
        money -= entry_cost(trade)
        if trade.get("partial_at") == RELATIVE:
            trade["partial_at"], trade["breakeven_at"] = partial_marks(trade["side"], fill)

    trade["bars_held"] += 1
    leaving = None
    if trade["close_requested"] and trade["close_requested"] < stamp and trade["entry_date"] < stamp:
        leaving = open_, "manual"
    leaving = leaving or exit_price(trade, open_, high, low)
    if leaving is None and trade["max_bars"] and trade["bars_held"] >= trade["max_bars"]:
        leaving = close, "timeout"
    if leaving is None:
        return money + manage(trade, stamp, open_, high, low, fx)
    trade |= {"status": "closed", "exit_date": stamp, "exit_price": float(leaving[0]), "exit_fx": fx, "exit_reason": leaving[1]}
    return money + exit_proceeds(trade)


def active_depots(store: Store) -> list[dict]:
    """Without retired portfolios: their rows stay in the database but are no longer booked or shown."""
    return [depot for depot in store.load_depots() if depot["name"] in DEPOTS]


def process(store: Store) -> int:
    """Plays all new candles for open orders and positions, day by day and with shared cash per portfolio.

    Runs in the daily job and when the portfolio is opened. The lock keeps both from booking the same candle twice.
    """
    store.conn.execute("BEGIN IMMEDIATE")
    try:
        trades = store.load_trades()
        rates = Rates(store)
        changed: dict[int, dict] = {}
        for depot in active_depots(store):
            mine = [trade for trade in trades if trade["depot"] == depot["name"]]
            active = [trade for trade in mine if trade["status"] in OPEN_STATES]
            if not active:
                continue
            money = cash(depot["capital"], mine)
            since = min(trade["checked"] for trade in active)  # older candles are already booked
            bars = {symbol: store.load(symbol, since) for symbol in {trade["symbol"] for trade in active}}
            first = pd.Timestamp(since)
            days = sorted(set().union(*(frame.index[frame.index > first] for frame in bars.values())))
            waiting: set[int] = set()  # without an exchange rate the rest waits, otherwise the order of events would be wrong
            for day in days:
                # positions first: a sale on the same day frees cash for new buys
                for trade in sorted(active, key=lambda item: (item["status"] != "position", item["id"])):
                    frame = bars[trade["symbol"]]
                    if trade["status"] not in OPEN_STATES or trade["id"] in waiting or day <= pd.Timestamp(trade["checked"]):
                        continue
                    if day not in frame.index:
                        continue
                    fx = rates.at(currency(trade["symbol"]), day)
                    if fx is None:
                        waiting.add(trade["id"])
                        continue
                    bar = tuple(frame.loc[day, ["open", "high", "low", "close"]])
                    money = step(trade, day, bar, money, fx)
                    changed[trade["id"]] = trade
        store.update_trades(list(changed.values()))  # writes and releases the lock
        return len(changed)
    except BaseException:
        store.conn.rollback()
        raise


def start(store: Store, capital: float, today: date) -> None:
    if not capital or capital <= 0:
        raise ValueError("The starting capital must be greater than zero.")
    if store.load_depots():
        raise ValueError("The paper portfolio already exists.")
    store.save_depots([
        {"name": name, "label": label, "capital": float(capital), "started": f"{today:%Y-%m-%d}"} for name, label in DEPOTS.items()
    ])


def snapshot(analysis: scan.Analysis | None) -> dict | None:
    """What the scanner counted when the order was placed. Numbers as float, json does not know numpy."""
    if analysis is None:
        return None
    setup = analysis.primary
    count = setup.count
    return {
        "wave": count.stage,
        "kind": count.kind,
        "bias": count.bias,
        "text": report.wave_text(setup),
        "score": round(float(count.score)),
        "invalidation": float(count.invalidation),
        "target": None if setup.target is None else float(setup.target),
        "as_of": f"{analysis.as_of:%Y-%m-%d}",
    }


def new_trade(depot: str, symbol: str, side: str, quantity: float, start_day: str, placed: datetime, **fields) -> dict:
    return {
        "depot": depot, "symbol": symbol, "side": side, "kind": "market", "price": None, "quantity": quantity,
        "stop_loss": None, "take_profit": None, "valid_until": None, "max_bars": None,
        "placed": placed.isoformat(timespec="seconds"), "start": start_day, "checked": start_day, "status": "order",
        "entry_date": None, "entry_price": None, "entry_fx": None, "exit_date": None, "exit_price": None,
        "exit_fx": None, "exit_reason": None, "close_requested": None, "bars_held": 0,
        "own_count": None, "scanner_count": None, "source": None, **dict.fromkeys(PARTIAL_FIELDS), **fields,
    }


def number_or_none(form: dict, key: str, label: str) -> float | None:
    value = form.get(key)
    if value in (None, ""):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} is not a number.") from None
    if not np.isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be greater than zero.")
    return value


def bars_or_none(form: dict) -> int | None:
    value = str(form.get("maxBars") or "").strip()
    if not value:
        return None
    if not value.isdecimal() or int(value) == 0:
        raise ValueError("Max duration is a whole number greater than zero.")
    return int(value)


def user_order(store: Store, symbol: str, form: dict, analysis: scan.Analysis | None, now: datetime) -> dict:
    """Validates your own order. It takes effect from the first candle after today and after the last stored one."""
    if not store.load_depots():
        raise ValueError("Create the paper portfolio first.")
    side, kind = form.get("side"), form.get("kind")
    if side not in SIGNS:
        raise ValueError("Direction is missing.")
    if kind not in KINDS:
        raise ValueError("Order type is missing.")
    quantity = number_or_none(form, "quantity", "Quantity")
    if quantity is None:
        raise ValueError("Quantity is missing.")
    price = number_or_none(form, "price", "Price")
    if kind != "market" and price is None:
        raise ValueError(f"A {KINDS[kind].lower()} order needs a price.")
    stop_loss = number_or_none(form, "stopLoss", "Stop loss")
    take_profit = number_or_none(form, "takeProfit", "Price target")
    sign = SIGNS[side]
    if stop_loss is not None and take_profit is not None and sign * (take_profit - stop_loss) <= 0:
        raise ValueError("For a long the price target is above the stop loss, for a short below it.")
    valid_until = form.get("validUntil") or None
    if valid_until is not None:
        try:
            valid_until = f"{date.fromisoformat(valid_until):%Y-%m-%d}"
        except ValueError:
            raise ValueError("Valid until is not a date.") from None

    wave = form.get("wave") or None
    own = {
        "wave": wave if wave in WAVES else None,
        "invalidation": number_or_none(form, "invalidation", "Invalidation of your count"),
        "target": number_or_none(form, "target", "Target of your count"),
        "note": str(form.get("note") or "").strip()[:500],
    }
    if own["invalidation"] is not None and own["target"] is not None and own["invalidation"] == own["target"]:
        raise ValueError("Invalidation and target of your count are equal.")
    last = store.last_closes().get(symbol)
    start_day = max(last[0] if last else "", f"{now:%Y-%m-%d}")
    has_count = any(value for value in own.values())
    source = form.get("source")
    return new_trade(
        "you", symbol, side, quantity, start_day, now, kind=kind, price=price if kind != "market" else None,
        stop_loss=stop_loss, take_profit=take_profit, valid_until=valid_until,
        own_count=own if has_count else None, scanner_count=snapshot(analysis),
        source=source if source in SOURCES else None,
        max_bars=bars_or_none(form), partial_at=RELATIVE if form.get("partial") else None,
    )


def proposal(setup: scan.Setup) -> dict | None:
    """Order for a scenario, as a suggestion for the form.

    With an entry zone its plan applies: if the price is already past it, a limit goes at its near edge, otherwise market.
    Without a zone the trade by bias as in the watchlist: stop at the invalidation, target is the next price target.
    """
    count, close = setup.count, setup.close
    zone = trade_zone(count, close)
    target = zone.next_exit(close)
    if zone.entry is not None and target is not None:
        side, stop, kind, price = zone.side, zone.stop, "market", None
        low, high = zone.entry
        if side == "long" and close > high:
            kind, price = "limit", high
        elif side == "short" and close < low:
            kind, price = "limit", low
        basis = f"Entry zone {zone.basis}"
    elif count.bias in SIGNS and setup.target is not None:
        side, stop, target, kind, price = count.bias, count.invalidation, setup.target, "market", None
        basis = "Bias, stop at the invalidation"
    else:
        return None
    sign, reference = SIGNS[side], price or close
    if sign * (target - reference) <= 0 or sign * (reference - stop) <= 0:
        return None  # target or stop are already on the wrong side
    return {"side": side, "kind": kind, "price": price and float(price), "stopLoss": float(stop),
            "takeProfit": float(target), "reference": float(reference), "basis": basis}


def scanner_plan(depot: str, setup: scan.Setup, params: dict) -> dict | None:
    """Watchlist: trade by bias with the list's filters. Zones: price inside the entry zone, as in the backtest."""
    plan = backtest.trade_plan(setup)
    if depot == "watchlist":
        if "side" not in plan or not scan.is_eligible(setup, params, plan["side"]):
            return None
        return {"side": plan["side"], "take_profit": plan["target"], "stop_loss": plan["stop"], "max_bars": plan["max_bars"]}
    if "z_side" not in plan:
        return None
    return {"side": plan["z_side"], "take_profit": plan["z_target"], "stop_loss": plan["z_stop"], "max_bars": plan["max_bars"]}


def ranked(depot: str, analyses: list[scan.Analysis], params: dict) -> list[tuple[scan.Analysis, dict]]:
    found = [(analysis, scanner_plan(depot, analysis.primary, params)) for analysis in analyses]
    found = [(analysis, plan) for analysis, plan in found if plan]
    if depot == "watchlist":
        return sorted(found, key=lambda item: -scan.quality(item[0].primary, params))
    return sorted(found, key=lambda item: -item[0].primary.count.score)


def depot_value(depot: dict, mine: list[dict], last: dict[str, tuple[str, float]], rates: Rates) -> float:
    total = cash(depot["capital"], mine)
    for trade in mine:
        if trade["status"] == "position":
            day, close = last.get(trade["symbol"], (trade["entry_date"], trade["entry_price"]))
            fx = rates.at(currency(trade["symbol"]), pd.Timestamp(day)) or trade["entry_fx"]
            total += worth(trade, close, fx)
    return total


def reserved(mine: list[dict], last: dict[str, tuple[str, float]], rates: Rates) -> float:
    """Cash that open orders will probably need."""
    total = 0.0
    for trade in mine:
        if trade["status"] == "order" and trade["symbol"] in last:
            day, close = last[trade["symbol"]]
            fx = rates.at(currency(trade["symbol"]), pd.Timestamp(day)) or 1.0
            total += trade["quantity"] * (trade["price"] or close) / fx * (1 + FEE)
    return total


@dataclass(frozen=True)
class Candidate:
    """A buy request of a portfolio, best first. Executed at the open after `as_of`."""

    symbol: str
    side: str
    as_of: pd.Timestamp
    close: float
    fields: dict


def buy_in_order(name: str, depot: dict, mine: list[dict], candidates: list[Candidate], now: datetime,
                 last: dict, rates: Rates) -> list[dict]:
    """Every candidate not yet in the portfolio gets an order at the next open.

    The size is a fixed share of the portfolio value. If the free cash runs out, the rest is dropped, best first.
    """
    held = {trade["symbol"] for trade in mine if trade["status"] in OPEN_STATES}
    amount = SIZE * depot_value(depot, mine, last, rates)
    free = cash(depot["capital"], mine) - reserved(mine, last, rates)
    rows = []
    for candidate in candidates:
        fx = rates.at(currency(candidate.symbol), candidate.as_of)
        if candidate.symbol in held or fx is None:
            continue
        if free < amount * (1 + FEE):
            break
        rows.append(new_trade(name, candidate.symbol, candidate.side, amount * fx / (candidate.fields.get("price") or candidate.close),
                              f"{candidate.as_of:%Y-%m-%d}", now, **candidate.fields))
        free -= amount * (1 + FEE)
        held.add(candidate.symbol)
    return rows


def place_scanner_orders(store: Store, analyses: list[scan.Analysis], params: dict, now: datetime) -> int:
    """The Elliott portfolios: list or zone by today's count, stop and target from the count."""
    depots = {depot["name"]: depot for depot in store.load_depots()}
    trades = store.load_trades()
    last = store.last_closes()
    rates = Rates(store)
    rows = []
    for name in SCANNER_DEPOTS:
        if name not in depots:
            continue
        candidates = [
            Candidate(analysis.symbol, plan["side"], analysis.as_of, analysis.close, {
                "stop_loss": float(plan["stop_loss"]), "take_profit": float(plan["take_profit"]),
                "max_bars": int(plan["max_bars"]), "scanner_count": snapshot(analysis),
            })
            for analysis, plan in ranked(name, analyses, params)
        ]
        mine = [trade for trade in trades if trade["depot"] == name]
        rows += buy_in_order(name, depots[name], mine, candidates, now, last, rates)
    store.insert_trades(rows)
    return len(rows)


def deep_zone_plan(setup: scan.Setup, as_of: pd.Timestamp) -> dict | None:
    """Deep Zone order: limit at the near edge while the price is before the zone, market inside it, nothing past it.

    Stop 1% beyond the far edge, but never further than the invalidation. If that is not beyond the zone, as for the
    opposite direction after wave 5, the scanner zone's stop applies instead. Target is the zone's next target.
    """
    close = setup.close
    zone = deep_zone(setup.count, close)
    target = zone.next_exit(close)
    if zone.entry is None or target is None:
        return None
    low, high = zone.entry
    near, far = (high, low) if zone.side == "long" else (low, high)
    where = zone.position(close)
    if where == "inside":
        kind, price = "market", None
    elif where == ("above" if zone.side == "long" else "below"):
        kind, price = "limit", near
    else:
        return None
    sign = zone.sign
    hard = setup.count.invalidation
    if sign * (far - hard) <= 0:
        hard = zone.stop
    stop = far * (1 - sign * DEEP_STOP)
    stop = sign * max(sign * stop, sign * hard)
    reference = price or close
    if sign * (target - reference) <= 0 or sign * (reference - stop) <= 0:
        return None
    until = f"{as_of + pd.Timedelta(days=DEEP_DAYS):%Y-%m-%d}" if kind == "limit" else None
    return {"side": zone.side, "kind": kind, "price": price and float(price), "stop_loss": float(stop),
            "take_profit": float(target), "valid_until": until}


def place_deep_zone_orders(store: Store, analyses: list[scan.Analysis], params: dict, now: datetime) -> int:
    """The Deep Zone portfolio: primary scenario with the deeper zone, best counts first, partial sale at +10%."""
    depot = next((depot for depot in store.load_depots() if depot["name"] == DEEP_DEPOT), None)
    if depot is None:
        return 0
    found = [(analysis, deep_zone_plan(analysis.primary, analysis.as_of)) for analysis in analyses]
    found = sorted(((a, plan) for a, plan in found if plan), key=lambda item: -item[0].primary.count.score)
    candidates = [
        Candidate(analysis.symbol, plan.pop("side"), analysis.as_of, analysis.close, plan | {
            "partial_at": RELATIVE, "max_bars": int(backtest.hold_bars(analysis.primary.count.horizon_days)),
            "scanner_count": snapshot(analysis),
        })
        for analysis, plan in found
    ]
    mine = [trade for trade in store.load_trades() if trade["depot"] == DEEP_DEPOT]
    rows = buy_in_order(DEEP_DEPOT, depot, mine, candidates, now, store.last_closes(), Rates(store))
    store.insert_trades(rows)
    return len(rows)


# Idea lists: what a scanner would order today, even if its portfolio is full

IDEA_DEPOTS = ("entry_zones", DEEP_DEPOT)


def idea_plans(depot: str, analyses: list[scan.Analysis], params: dict) -> list[tuple[scan.Analysis, dict]]:
    """The same plans and ranking as when ordering, in the fields of an order."""
    if depot == DEEP_DEPOT:
        found = [(analysis, deep_zone_plan(analysis.primary, analysis.as_of)) for analysis in analyses]
        found = sorted(((a, plan) for a, plan in found if plan), key=lambda item: -item[0].primary.count.score)
        return [(a, plan | {"max_bars": int(backtest.hold_bars(a.primary.count.horizon_days)), "partial": True})
                for a, plan in found]
    return [(a, plan | {"kind": "market", "price": None, "valid_until": None, "partial": False})
            for a, plan in ranked(depot, analyses, params)]


def held_view(trade: dict) -> dict:
    """The fixed levels in the scanner portfolio. A pending order can be copied as is, only the size is yours."""
    copy = {key: value for key, value in copy_fields(trade).items() if key != "quantity"}
    return {
        "price": trade["price"], "stopLoss": trade["stop_loss"], "takeProfit": trade["take_profit"],
        "validUntil": trade["valid_until"], "maxBars": trade["max_bars"],
        "copy": copy if trade["status"] == "order" else None,
    }


def ideas(store: Store, depot: str, analyses: list[scan.Analysis], params: dict) -> list[dict]:
    """Read only. `status` says what the scanner portfolio does with the idea."""
    account = next((item for item in store.load_depots() if item["name"] == depot), None)
    mine = [trade for trade in store.load_trades() if trade["depot"] == depot]
    held = {trade["symbol"]: trade for trade in mine if trade["status"] in OPEN_STATES}
    full = False
    if account:
        last, rates = store.last_closes(), Rates(store)
        free = cash(account["capital"], mine) - reserved(mine, last, rates)
        full = free < SIZE * depot_value(account, mine, last, rates) * (1 + FEE)

    rows = []
    for analysis, plan in idea_plans(depot, analyses, params):
        trade = held.get(analysis.symbol)
        if trade:
            status = "position" if trade["status"] == "position" else "order pending"
        else:
            status = "no (full)" if full else "no"
        rows.append({
            "symbol": analysis.symbol, "side": plan["side"], "kind": plan["kind"], "price": plan["price"],
            "stopLoss": float(plan["stop_loss"]), "takeProfit": float(plan["take_profit"]),
            "validUntil": plan["valid_until"], "maxBars": int(plan["max_bars"]), "partial": plan["partial"],
            "score": round(float(analysis.primary.count.score)), "reference": float(plan["price"] or analysis.close),
            "status": status,
            "held": trade and held_view(trade),
        })
    return rows


# Rule portfolios without wave counts, as a yardstick for the Elliott ones. The rules are fixed before the first trade.


@dataclass(frozen=True)
class Reading:
    symbol: str
    as_of: pd.Timestamp
    close: float
    trend: str | None  # "long", "short" or None
    trend_score: float  # 12 month return per unit of volatility
    momentum: float | None  # return from 12 months to 1 month ago, stocks only


def reading(asset: Asset, bars: pd.DataFrame) -> Reading | None:
    """Trend: close above the 200 day average and a positive 12 months means long, both reversed means short."""
    closes = bars["close"]
    if len(closes) < TREND_BARS:
        return None
    as_of, close = closes.index[-1], float(closes.iloc[-1])
    year_ago = as_of - pd.DateOffset(months=12)
    if closes.index[0] > year_ago:
        return None
    change = close / float(closes.asof(year_ago)) - 1
    above = close > closes.iloc[-TREND_BARS:].mean()
    trend = "long" if above and change > 0 else "short" if not above and change < 0 else None
    per_year = 365 if asset.source == "binance" else 252
    volatility = float(np.log(closes.iloc[-per_year - 1:]).diff().std() * per_year ** 0.5)
    momentum = None
    if asset.group in STOCK_GROUPS:
        momentum = float(closes.asof(as_of - pd.DateOffset(months=1))) / float(closes.asof(year_ago)) - 1
    return Reading(asset.symbol, as_of, close, trend, change / volatility if volatility > 0 else 0.0, momentum)


def readings(store: Store, assets: list[Asset]) -> list[Reading]:
    found = (reading(asset, store.load_recent(asset.symbol, READ_DAYS)) for asset in assets)
    return [item for item in found if item is not None]


def strength_ranks(found: list[Reading]) -> dict[str, int]:
    ranked_stocks = sorted((item for item in found if item.momentum is not None), key=lambda item: -item.momentum)
    return {item.symbol: rank for rank, item in enumerate(ranked_stocks, 1)}


def leave(trade: dict, as_of: pd.Timestamp) -> dict | None:
    """Sell at the next open, an open order is dropped. None if already on its way."""
    if trade["status"] == "order":
        return {**trade, "status": "closed", "exit_reason": "cancelled"}
    if trade["close_requested"]:
        return None
    return {**trade, "close_requested": f"{as_of:%Y-%m-%d}"}


def place_rule_orders(store: Store, assets: list[Asset], now: datetime) -> tuple[int, int]:
    """Trend following and relative strength: first sell what no longer meets the rule, then buy.

    The sale happens at the next open. Its cash is only available afterwards, so for the next run's buys.
    """
    depots = {depot["name"]: depot for depot in store.load_depots()}
    if not any(name in depots for name in RULE_DEPOTS):
        return 0, 0
    trades = store.load_trades()
    last = store.last_closes()
    rates = Rates(store)
    found = readings(store, assets)
    by_symbol = {item.symbol: item for item in found}
    ranks = strength_ranks(found)
    wanted = {
        "trend": [Candidate(item.symbol, item.trend, item.as_of, item.close, {})
                  for item in sorted(found, key=lambda item: -abs(item.trend_score)) if item.trend],
        "strength": [Candidate(item.symbol, "long", item.as_of, item.close, {})
                    for item in sorted(found, key=lambda item: ranks.get(item.symbol, 10**6))
                    if ranks.get(item.symbol, 10**6) <= BUY_RANK],
    }
    keeps = {
        "trend": lambda trade, item: item is not None and item.trend == trade["side"],
        "strength": lambda trade, item: item is not None and ranks.get(trade["symbol"], 10**6) <= HOLD_RANK,
    }
    exits, rows = [], []
    for name in RULE_DEPOTS:
        if name not in depots:
            continue
        mine = [trade for trade in trades if trade["depot"] == name]
        for trade in mine:
            item = by_symbol.get(trade["symbol"])
            if trade["status"] in OPEN_STATES and not keeps[name](trade, item):
                changed = leave(trade, item.as_of if item else pd.Timestamp(now.date()))
                if changed:
                    exits.append(changed)
        rows += buy_in_order(name, depots[name], mine, wanted[name], now, last, rates)
    store.update_trades(exits)
    store.insert_trades(rows)
    return len(rows), len(exits)


def idea_date(value) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return f"{value:%Y-%m-%d}"
    return f"{date.fromisoformat(str(value)):%Y-%m-%d}"


def ensure_depots(store: Store) -> int:
    """A portfolio added later gets capital and start date of the others, so all curves begin on the same day.

    It stays at 0% until its first order. It still only trades from the day it places that order.
    """
    depots = store.load_depots()
    missing = [name for name in DEPOTS if name not in {depot["name"] for depot in depots}]
    if not depots or not missing:
        return 0
    store.save_depots([{"name": name, "label": DEPOTS[name], "capital": depots[0]["capital"],
                        "started": depots[0]["started"]} for name in missing])
    return len(missing)


def own_trade(store: Store, trade_id: int) -> dict:
    found = next((trade for trade in store.load_trades() if trade["id"] == trade_id), None)
    if found is None or found["depot"] != "you":
        raise ValueError("There is no such order in your portfolio.")
    return found


def cancel(store: Store, trade_id: int) -> None:
    trade = own_trade(store, trade_id)
    if trade["status"] != "order":
        raise ValueError("Only open orders can be cancelled.")
    store.update_trades([{**trade, "status": "closed", "exit_reason": "cancelled"}])


def request_close(store: Store, trade_id: int, today: date) -> None:
    """Sells at the open of the first candle after today."""
    trade = own_trade(store, trade_id)
    if trade["status"] != "position":
        raise ValueError("Only open positions can be sold.")
    store.update_trades([{**trade, "close_requested": f"{today:%Y-%m-%d}"}])


def modify(store: Store, trade_id: int, form: dict) -> None:
    trade = own_trade(store, trade_id)
    if trade["status"] not in OPEN_STATES:
        raise ValueError("The order is already closed.")
    stop_loss = number_or_none(form, "stopLoss", "Stop loss")
    take_profit = number_or_none(form, "takeProfit", "Price target")
    if stop_loss is not None and take_profit is not None and SIGNS[trade["side"]] * (take_profit - stop_loss) <= 0:
        raise ValueError("For a long the price target is above the stop loss, for a short below it.")
    store.update_trades([{**trade, "stop_loss": stop_loss, "take_profit": take_profit}])


# Evaluation


def trade_return(trade: dict, exit_price: float | None = None) -> float:
    """Return in the asset's currency after costs, comparable with the backtest. Weighted by quantity over both parts.

    `exit_price` replaces the exit price, for example with the last close of an open position.
    """
    sign, entry = SIGNS[trade["side"]], trade["entry_price"]
    whole = sign * ((trade["exit_price"] if exit_price is None else exit_price) / entry - 1)
    if not trade.get("partial_date"):
        return whole - backtest.COST
    share = trade["partial_quantity"] / trade["quantity"]
    return share * sign * (trade["partial_price"] / entry - 1) + (1 - share) * whole - backtest.COST


def curve(depot: dict, mine: list[dict], bars: dict[str, pd.DataFrame], rates: Rates, end: pd.Timestamp) -> list[dict]:
    """Portfolio value per calendar day in percent of the starting capital, positions at the last close up to that day."""
    days = pd.date_range(depot["started"], end, freq="D")
    if days.empty:
        return []
    value = np.full(len(days), depot["capital"], dtype=float)
    for trade in mine:
        if not trade["entry_date"]:
            continue
        entered = days >= pd.Timestamp(trade["entry_date"])
        value[entered] -= entry_cost(trade)
        held = entered.copy()
        if trade["exit_date"]:
            left = days >= pd.Timestamp(trade["exit_date"])
            value[left] += exit_proceeds(trade)
            held &= ~left
        if trade.get("partial_date"):
            value[days >= pd.Timestamp(trade["partial_date"])] += partial_proceeds(trade)
        frame = bars.get(trade["symbol"])
        if held.any() and frame is not None and not frame.empty:
            closes = frame["close"].asof(days[held]).fillna(trade["entry_price"]).to_numpy()
            quantity = np.full(len(closes), remaining(trade))
            if trade.get("partial_date"):  # before the partial sale the whole position is still held
                quantity[days[held] < pd.Timestamp(trade["partial_date"])] = trade["quantity"]
            value[held] += value_of(trade, quantity, closes, rates.along(currency(trade["symbol"]), days[held]))
    return [{"time": f"{day:%Y-%m-%d}", "value": round(float(100 * (total / depot["capital"] - 1)), 3)} for day, total in zip(days, value)]


def touch(bars: pd.DataFrame, start_day: str, target: float | None, invalidation: float | None) -> tuple[str, str | None]:
    """What the count reaches first: target means confirmed, invalidation refuted. On the same day refuted wins."""
    if target is None or invalidation is None or target == invalidation:
        return "n/a", None
    if bars.empty:
        return "open", None
    sign = 1 if target > invalidation else -1
    after = bars[bars.index > pd.Timestamp(start_day)]
    for day, high, low in zip(after.index, after["high"], after["low"]):
        if (low <= invalidation) if sign == 1 else (high >= invalidation):
            return "refuted", f"{day:%Y-%m-%d}"
        if (high >= target) if sign == 1 else (low <= target):
            return "confirmed", f"{day:%Y-%m-%d}"
    return "open", None


def direction(target: float | None, invalidation: float | None) -> str | None:
    if target is None or invalidation is None:
        return None
    return "long" if target > invalidation else "short"


def count_rows(trades: list[dict], bars: dict[str, pd.DataFrame], names: dict[str, str]) -> list[dict]:
    """Your own counts against the scanner's."""
    rows = []
    for trade in trades:
        own = trade["own_count"]
        if trade["depot"] != "you" or not own:
            continue
        machine = trade["scanner_count"] or {}
        frame = bars.get(trade["symbol"], pd.DataFrame())
        mine, mine_day = touch(frame, trade["start"], own["target"], own["invalidation"])
        theirs, theirs_day = touch(frame, trade["start"], machine.get("target"), machine.get("invalidation"))
        own_side = direction(own["target"], own["invalidation"]) or trade["side"]
        agree = own_side == machine.get("bias") and (own["wave"] is None or own["wave"] == machine.get("wave"))
        rows.append({
            "symbol": trade["symbol"],
            "name": names.get(trade["symbol"], trade["symbol"]),
            "day": pd.Timestamp(trade["start"]).strftime("%Y-%m-%d"),
            "own": f"wave {own['wave'] or '?'}, {report.SIDE_NAMES[own_side]}",
            "ownLevels": levels_text(own.get("invalidation"), own.get("target")),
            "ownResult": mine,
            "ownDay": mine_day,
            "note": own["note"],
            "scanner": machine.get("text", "no count"),
            "scannerLevels": levels_text(machine.get("invalidation"), machine.get("target")),
            "scannerResult": theirs,
            "scannerDay": theirs_day,
            "agree": bool(machine) and agree,
        })
    return rows


def levels_text(invalidation: float | None, target: float | None) -> str:
    parts = [f"Inv. {report.number(invalidation)}" if invalidation else "", f"target {report.number(target)}" if target else ""]
    return ", ".join(part for part in parts if part) or "-"


def count_summary(rows: list[dict]) -> list[dict]:
    """Confirmed and refuted per side, split into agreeing and disagreeing."""
    result = []
    for title, chosen in (("All", rows), ("Agree", [r for r in rows if r["agree"]]), ("Disagree", [r for r in rows if not r["agree"]])):
        line = {"title": title, "n": len(chosen)}
        for who in ("own", "scanner"):
            results = [row[f"{who}Result"] for row in chosen]
            line[who] = f"{results.count('confirmed')} confirmed, {results.count('refuted')} refuted, {results.count('open')} open"
        result.append(line)
    return result


def money(value: float) -> str:
    return f"{'-' if value < 0 else ''}€{report.number(abs(value))}"


def copy_fields(trade: dict) -> dict:
    """A pending order 1:1, a position at market with what is left of holding period and partial sale."""
    waiting = trade["status"] == "order"
    held = trade["max_bars"]
    return {
        "symbol": trade["symbol"], "side": trade["side"], "kind": trade["kind"] if waiting else "market",
        "price": trade["price"] if waiting else None, "quantity": remaining(trade),
        "stopLoss": trade["stop_loss"], "takeProfit": trade["take_profit"],
        "validUntil": trade["valid_until"] if waiting else None,
        "maxBars": held and (held if waiting else max(held - trade["bars_held"], 1)),
        "partial": trade.get("partial_at") is not None and not trade.get("partial_date"),
    }


def trade_view(trade: dict, names: dict[str, str], last: dict, rates: Rates) -> dict:
    row = {
        "id": trade["id"],
        "symbol": trade["symbol"],
        "name": names.get(trade["symbol"], trade["symbol"]),
        "side": report.SIDE_NAMES[trade["side"]],
        "kind": KINDS[trade["kind"]],
        "price": trade["price"] and report.number(trade["price"]),
        "quantity": report.number(trade["quantity"]),
        "currency": currency(trade["symbol"]),
        "stopLoss": trade["stop_loss"],
        "takeProfit": trade["take_profit"],
        "stopText": trade["stop_loss"] and report.number(trade["stop_loss"]),
        "targetText": trade["take_profit"] and report.number(trade["take_profit"]),
        "placed": datetime.fromisoformat(trade["placed"]).strftime("%Y-%m-%d"),
        "validUntil": trade["valid_until"] and pd.Timestamp(trade["valid_until"]).strftime("%Y-%m-%d"),
        "wave": (trade["own_count"] or {}).get("wave"),
        "scanner": (trade["scanner_count"] or {}).get("text"),
        "source": source_label(trade),
        # raw values to copy into your own form
        "copy": copy_fields(trade),
    }
    if trade["entry_date"]:
        row |= {"entry": report.number(trade["entry_price"]), "entryDate": pd.Timestamp(trade["entry_date"]).strftime("%Y-%m-%d")}
    if trade.get("partial_date"):
        row["partial"] = (f"½ at {report.number(trade['partial_price'])} on "
                          f"{pd.Timestamp(trade['partial_date']):%Y-%m-%d}")
    if trade["status"] == "position" and trade["symbol"] in last:
        day, close = last[trade["symbol"]]
        fx = rates.at(currency(trade["symbol"]), pd.Timestamp(day)) or trade["entry_fx"]
        value = worth(trade, close, fx)
        row |= {
            "close": report.number(close),
            "gain": report.percent(SIGNS[trade["side"]] * (close / trade["entry_price"] - 1), signed=True),
            "value": money(value),
            "pnl": money(value + partial_proceeds(trade) - entry_cost(trade)),
            "closeRequested": bool(trade["close_requested"]),
        }
    if trade["status"] == "closed":
        row["reason"] = REASONS[trade["exit_reason"]]
        if trade["exit_date"]:
            row |= {
                "exit": report.number(trade["exit_price"]),
                "exitDate": pd.Timestamp(trade["exit_date"]).strftime("%Y-%m-%d"),
                "ret": report.percent(trade_return(trade), signed=True),
                "pnl": money(exit_proceeds(trade) + partial_proceeds(trade) - entry_cost(trade)),
            }
    return row


def source_label(trade: dict) -> str:
    return trade["source"] or OWN


def source_rows(mine: list[dict], last: dict, rates: Rates) -> list[dict]:
    """Own and copied trades separately. Open ones count with the last close so that there is something to see early."""
    rows = []
    for source in (OWN, *SOURCES):
        chosen = [trade for trade in mine if source_label(trade) == source and trade["entry_date"]]
        if not chosen:
            continue
        results = []
        for trade in chosen:
            if trade["exit_date"]:
                results.append(trade_return(trade))
            elif trade["symbol"] in last:
                results.append(trade_return(trade, last[trade["symbol"]][1]))
        done = sum(1 for trade in chosen if trade["exit_date"])
        rows.append({
            "source": source,
            "trades": len(chosen),
            "done": done,
            "average": report.percent(float(np.mean(results)), signed=True) if results else "-",
            "hitRate": report.percent(sum(r > 0 for r in results) / len(results)) if results else "-",
        })
    return rows


def depot_view(depot: dict, mine: list[dict], names: dict, last: dict, rates: Rates) -> dict:
    value = depot_value(depot, mine, last, rates)
    done = [trade for trade in mine if trade["exit_date"]]
    returns = [trade_return(trade) for trade in done]
    views = [trade_view(trade, names, last, rates) for trade in reversed(mine)]
    by_status = {status: [view for view, trade in zip(views, reversed(mine)) if trade["status"] == status]
                 for status in ("order", "position", "closed")}
    return {
        "name": depot["name"],
        "label": depot["label"],
        "note": NOTES.get(depot["name"], ""),
        "started": pd.Timestamp(depot["started"]).strftime("%Y-%m-%d"),
        "value": money(value),
        "cash": money(cash(depot["capital"], mine)),
        "return": report.percent(value / depot["capital"] - 1, signed=True),
        "trades": len(done),
        "hitRate": report.percent(sum(r > 0 for r in returns) / len(returns)) if returns else "-",
        "average": report.percent(float(np.mean(returns)), signed=True) if returns else "-",
        "positions": by_status["position"],
        "orders": by_status["order"],
        "closed": by_status["closed"],
        "sources": source_rows(mine, last, rates) if depot["name"] == "you" else [],
        "amount": SIZE * value,  # suggested size of a copied order, in euro
    }


def add_trends(store: Store, shown: list[dict], mine: list[dict], bars: dict, version: int | None) -> None:
    """Attaches the trend state to your open positions and orders."""
    by_id = {trade["id"]: trade for trade in mine}
    for depot in shown:
        if depot["name"] != "you":
            continue
        for row in (*depot["positions"], *depot["orders"]):
            trade = by_id[row["id"]]
            history = [] if version is None else store.load_primary_counts(trade["symbol"], version)
            row["trend"] = trend.assess(trade, bars[trade["symbol"]], history)


def strength_view(found: list[Reading], names: dict[str, str], top: int = BUY_RANK) -> list[dict]:
    ranks = strength_ranks(found)
    by_symbol = {item.symbol: item for item in found}
    return [
        {"rank": rank, "symbol": symbol, "name": names.get(symbol, symbol),
         "momentum": report.percent(by_symbol[symbol].momentum, signed=True),
         "trend": report.SIDE_NAMES.get(by_symbol[symbol].trend, "no trend")}
        for symbol, rank in sorted(ranks.items(), key=lambda pair: pair[1])[:top]
    ]


def overview(store: Store, names: dict[str, str], found: list[Reading] = (), version: int | None = None) -> dict:
    depots = active_depots(store)
    names_shown = {depot["name"] for depot in depots}
    trades = [trade for trade in store.load_trades() if trade["depot"] in names_shown]
    if not depots:
        return {"depots": [], "fees": report.percent(FEE), "size": report.percent(SIZE)}
    last = store.last_closes()
    rates = Rates(store)
    # the portfolio only needs candles from its start, plus a few days for the close before the first day
    since = min([depot["started"] for depot in depots] + [trade["start"] for trade in trades])
    since = f"{pd.Timestamp(since) - pd.Timedelta(days=10):%Y-%m-%d}"
    bars = {symbol: store.load(symbol, since) for symbol in {trade["symbol"] for trade in trades}}
    end = max((pd.Timestamp(day) for symbol, (day, _) in last.items() if symbol not in FX.values()), default=pd.Timestamp(depots[0]["started"]))
    end = max(end, pd.Timestamp(depots[0]["started"]))
    rows = count_rows(trades, bars, names)
    by_depot = {depot["name"]: [trade for trade in trades if trade["depot"] == depot["name"]] for depot in depots}
    shown = [depot_view(depot, by_depot[depot["name"]], names, last, rates) for depot in depots]
    add_trends(store, shown, by_depot.get("you", []), bars, version)
    return {
        "started": pd.Timestamp(depots[0]["started"]).strftime("%Y-%m-%d"),
        "capital": money(depots[0]["capital"]),
        "fees": report.percent(FEE),
        "size": report.percent(SIZE),
        "depots": shown,
        "curves": {depot["name"]: curve(depot, by_depot[depot["name"]], bars, rates, end) for depot in depots},
        "counts": {"rows": rows, "summary": count_summary(rows)},
        "waves": list(WAVES),
        "sources": list(SOURCES),
        "strength": strength_view(list(found), names),
        "rules": {"buy": BUY_RANK, "hold": HOLD_RANK, "trend": TREND_BARS},
        # foreign currency per euro at the last close, so the form can compute the quantity for an amount
        "rates": {name: rates.at(name, end) or 1.0 for name in ("EUR", *FX)},
    }
