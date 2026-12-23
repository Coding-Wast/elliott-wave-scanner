"""Trend break hint for your own orders: has the level from back then fallen, does the scanner now count against it?

A hint only. Selling happens through stop, target and maximum duration alone.
"""

import pandas as pd

from . import report

SIGNS = {"long": 1, "short": -1}
AGAINST = {"long": "short", "short": "long"}


def mark(trade: dict, bars: pd.DataFrame) -> float | None:
    """Invalidation from back then: your own if it is on the losing side, otherwise the scanner's for the same side."""
    sign = SIGNS[trade["side"]]
    own = (trade["own_count"] or {}).get("invalidation")
    reference = trade["entry_price"] or trade["price"]
    if reference is None and not bars.empty:
        before = bars[bars.index <= pd.Timestamp(trade["start"])]
        reference = None if before.empty else float(before["close"].iloc[-1])
    if own is not None and reference is not None and sign * (reference - own) > 0:
        return own
    then = trade["scanner_count"] or {}
    return then.get("invalidation") if then.get("bias") == trade["side"] else None


def count_text(wave: str, bias: str) -> str:
    return f"wave {wave} {report.SIDE_NAMES.get(bias, 'neutral')}"


def assess(trade: dict, bars: pd.DataFrame, history: list[dict]) -> dict:
    """`bars` are the asset's daily candles, `history` its primary scenarios of the reference version, oldest first."""
    sign, level = SIGNS[trade["side"]], mark(trade, bars)
    then = trade["scanner_count"]
    now = history[-1] if history else None
    states, details = [], []

    if level is not None and not bars.empty:
        after = bars[bars.index > pd.Timestamp(trade["start"])]
        hit = after[after["low"] <= level] if sign == 1 else after[after["high"] >= level]
        if not hit.empty:
            states.append("level broken")
            details.append(f"level {report.number(level)} reached on {hit.index[0]:%Y-%m-%d}")

    against = AGAINST[trade["side"]]
    if then and now and now["bias"] == against and then["bias"] != against:
        states.append("count flipped")
        # if the whole history predates the order, for example after a parameter change, the last entry counts
        first = next((row["as_of"] for row in history if row["bias"] == against and row["as_of"] >= then["as_of"]), now["as_of"])
        details.append(f"flipped since {pd.Timestamp(first):%Y-%m-%d}")
        details.append(f"then: {count_text(then['wave'], then['bias'])}, now: {count_text(now['stage'], now['bias'])}")

    warn = bool(states)
    if not states:
        # if the scanner already counted against it when the order was placed, there is nothing that could break
        states = ["intact"] if level is not None and then and now else ["n/a"]
    if level is not None:
        if trade["stop_loss"] is None:
            details.append("no stop")
        elif sign * (level - trade["stop_loss"]) > 0:
            details.append("stop is further away than the level")
    return {"states": states, "details": details, "warn": warn}
