"""Text of the daily message."""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd

from . import scan
from .zones import TradeZone, opposite, trade_zone

KIND_NAMES = {
    "impulse": "Impulse",
    "diagonal": "Diagonal",
    "zigzag": "Zigzag",
    "flat": "Flat",
    "double": "Double correction",
    "triangle": "Triangle",
}
SIDE_NAMES = {"long": "Long", "short": "Short"}
NEAR_INVALIDATION = 0.03
TOP_NEW = 5  # per section and kind, the rest is in the dashboard
MINI_MAX = 6
REPEAT_PAUSE = timedelta(days=7)  # within this time an asset oscillating around the zone edge counts as the same case
HOBBY_NOTE = (
    "Private hobby project, not financial advice. Signals may be wrong and backtests show no reliable edge. "
    "Use at your own risk."
)
FOOTNOTE = HOBBY_NOTE + " " + (
    "Zones are textbook ranges of Elliott theory, with no proven edge over dip buying. "
    "Short zones lost 6 to 8% per trade in the backtest. The fundamentals rating follows fixed rules and "
    "is not tested against prices, comments are written by an AI from these figures alone."
)

SHORT_NOTE = "Zones with no proven edge over dip buying, short zones lost money in the backtest. Not investment advice."
NOTE_HINT = "The rating is not tested against prices, the comment is written by an AI from these figures alone."


@dataclass(frozen=True)
class Position:
    symbol: str
    entry: float
    quantity: float


@dataclass(frozen=True)
class Signal:
    kind: str  # "position", "entry" or "exit"
    symbol: str
    close: float
    order: float  # smaller ranks higher
    text: str

    @property
    def key(self) -> tuple[str, str]:
        return self.symbol, self.kind


def number(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:,.2f}" if abs(value) >= 1 else f"{value:,.4f}"


def percent(value: float, signed: bool = False) -> str:
    return f"{value:{'+' if signed else ''}.1%}"


def span(levels: tuple[float, float]) -> str:
    return f"{number(levels[0])}-{number(levels[1])}"


def wave_text(setup: scan.Setup) -> str:
    count = setup.count
    direction = "up" if count.direction == 1 else "down"
    return f"{KIND_NAMES[count.kind]} {direction}, wave {count.stage} in progress ({setup.degree})"


def exit_text(zone: TradeZone, close: float) -> str:
    if zone.exit is None:
        return "targets reached"
    return f"Exit {span(zone.exit)}{' (price inside)' if zone.in_exit(close) else ''}"


def zone_text(zone: TradeZone, close: float) -> str:
    side = SIDE_NAMES[zone.side]
    if zone.entry is None:
        return f"{side}: no new entry | {exit_text(zone, close)} | Stop {number(zone.stop)}"
    return (
        f"{side}: Entry {span(zone.entry)} ({zone.basis}, price {zone.position(close)}) | "
        f"{exit_text(zone, close)} | Stop {number(zone.stop)}"
    )


def warnings_for(analysis: scan.Analysis) -> list[str]:
    """Warnings for a long position."""
    count = analysis.primary.count
    found = []
    if count.bias == "short":
        found.append("primary scenario points down")
    if count.kind in ("impulse", "diagonal") and count.stage == "5" and count.direction == 1:
        found.append("late wave 5, consider exiting")
    distance = (analysis.close - count.invalidation) / analysis.close
    if count.bias == "long" and distance <= NEAR_INVALIDATION:
        found.append(f"only {percent(distance)} to the invalidation")
    return found


def optional(value: float | None, render=number) -> str:
    return "n/a" if value is None else render(value)


def f_score(note: dict) -> str:
    score = note.get("piotroski")
    return f"{score['passed']}/{score['tests']}" if score else "n/a"


def one_digit(value: float) -> str:
    return f"{value:.1f}"


def basis_text(note: dict) -> str:
    if note["kind"] == "crypto":
        return (
            f"Fundamentals: rank {note.get('rank') or 'n/a'} | {optional(note.get('athDrawdown'), percent)} to the high | "
            f"dilution {optional(note.get('dilution'))}x"
        )
    sector = note.get("sectorPe")
    compare = f" (sector {one_digit(sector)})" if sector else ""
    return (
        f"Fundamentals: {note['rating']} | P/E {optional(note.get('pe'), one_digit)}{compare} | "
        f"F-score {f_score(note)} | ROE {optional(note.get('roe'), percent)}"
    )


def basis_rows(note: dict) -> list[tuple[str, str]]:
    """All figures as pairs for the detail page. Missing ones are shown as missing."""
    if note["kind"] == "crypto":
        return [
            ("Market cap rank", str(note.get("rank") or "n/a")),
            ("Market cap (USD)", optional(note.get("marketCap"))),
            ("Distance to high", optional(note.get("athDrawdown"), percent)),
            ("Dilution", optional(note.get("dilution"))),
        ]
    dividend = note.get("dividendYield")
    return [
        ("Rating", note["rating"]),
        ("Sector", note.get("sector") or "n/a"),
        ("P/E", optional(note.get("pe"), one_digit)),
        ("Sector P/E", optional(note.get("sectorPe"), one_digit)),
        ("Forward P/E", optional(note.get("forwardPe"), one_digit)),
        ("P/B", optional(note.get("pb"), one_digit)),
        ("Dividend yield", "n/a" if dividend is None else f"{one_digit(dividend)}%"),
        ("Net margin", optional(note.get("margin"), percent)),
        ("Return on equity", optional(note.get("roe"), percent)),
        ("Debt to equity", optional(note.get("debtToEquity"), lambda value: f"{one_digit(value)}%")),
        ("Revenue growth", optional(note.get("revenueGrowth"), percent)),
        ("Piotroski F-score", f_score(note)),
    ]


def note_lines(note: dict | None, indent: str = "") -> list[str]:
    if note is None:
        return []
    lines = [f"{indent}{basis_text(note)}"]
    return [*lines, f"{indent}{note['comment']}"] if note.get("comment") else lines


def check_block(analysis: scan.Analysis, name: str) -> list[str]:
    """Reply to /check. Unlike the lists it shows every asset, without filters."""
    setup = analysis.primary
    count = setup.count
    lines = [
        f"{analysis.symbol} ({name}): {number(analysis.close)}, as of {analysis.as_of:%Y-%m-%d}",
        f"{wave_text(setup)}, Score {count.score:.0f}, invalidation {number(count.invalidation)}",
        zone_text(trade_zone(count, analysis.close), analysis.close),
    ]
    if analysis.alternative:
        lines.append(f"Alternative: {wave_text(analysis.alternative)}")
    return lines


def entry_signal(analysis: scan.Analysis, params: dict) -> str | None:
    """Text if the price is inside the entry zone and the asset passes the watchlist filters."""
    setup = analysis.primary
    zone = trade_zone(setup.count, analysis.close)
    if not zone.is_open(analysis.close) or not scan.is_eligible(setup, params, zone.side):
        return None
    return f"{SIDE_NAMES[zone.side]} entry {span(zone.entry)}, stop {number(zone.stop)}, target {number(setup.target)}"


def exit_signal(analysis: scan.Analysis) -> tuple[float, str] | None:
    """Remaining way to the end of the zone and a text if the price is inside an exit zone."""
    count = analysis.primary.count
    zone = trade_zone(count, analysis.close)
    if count.kind in ("impulse", "diagonal") and count.stage == "5" and zone.is_open(analysis.close):
        held = SIDE_NAMES[opposite(zone.side)]
        text = f"End of wave 5: {held} exit {span(zone.entry)}, also {SIDE_NAMES[zone.side]} zone, stop {number(zone.stop)}"
        return 0.0, text
    if zone.in_exit(analysis.close):
        target = zone.next_exit(analysis.close)
        rest = abs(target / analysis.close - 1)
        return rest, f"{SIDE_NAMES[zone.side]} exit {span(zone.exit)}, {percent(rest)} left to {number(target)}"
    return None


def signals(analyses: list[scan.Analysis], positions: list[Position], params: dict) -> list[Signal]:
    """Everything active right now: position warnings, entries and exits."""
    by_symbol = {analysis.symbol: analysis for analysis in analyses}
    found = []
    for position in positions:
        analysis = by_symbol.get(position.symbol)
        warnings = warnings_for(analysis) if analysis else []
        if warnings:
            found.append(Signal("position", position.symbol, analysis.close, 0.0, ", ".join(warnings)))
    for analysis in analyses:
        entry = entry_signal(analysis, params)
        if entry:
            order = -scan.quality(analysis.primary, params)
            found.append(Signal("entry", analysis.symbol, analysis.close, order, entry))
        leaving = exit_signal(analysis) if analysis.primary.count.score >= params["ranking"]["min_score"] else None
        if leaving:
            found.append(Signal("exit", analysis.symbol, analysis.close, *leaving))
    return found


def changes(current: list[Signal], seen: dict[tuple[str, str], str]) -> tuple[list[Signal], Counter]:
    """New signals and the number of ended ones per kind. Without a stored state everything counts as known.

    seen holds per signal the timestamp of the last run in which it was active.
    """
    if not seen:
        return [], Counter()
    last_run = max(seen.values())
    pause_start = (datetime.fromisoformat(last_run) - REPEAT_PAUSE).isoformat(timespec="seconds")
    fresh = [signal for signal in current if seen.get(signal.key, "") < pause_start]
    active = {signal.key for signal in current}
    gone = Counter(key[1] for key, stamp in seen.items() if stamp == last_run and key not in active)
    return fresh, gone


def command(symbol: str) -> str:
    """Tappable command. Telegram only links letters, digits and underscores."""
    return "/check_" + re.sub(r"\W", "_", symbol.lstrip("^"))


def by_section(chosen: list[Signal], sections: dict[str, str]) -> dict[str, list[Signal]]:
    """Signals per section, keeping the order of the sections."""
    grouped = {
        title: sorted((signal for signal in chosen if sections.get(signal.symbol) == title), key=lambda s: s.order)
        for title in dict.fromkeys(sections.values())
    }
    return {title: members for title, members in grouped.items() if members}


def signal_lines(signal: Signal, names: dict[str, str]) -> list[str]:
    return [
        f"{signal.symbol} ({names.get(signal.symbol, signal.symbol)}): {number(signal.close)}",
        f"  {signal.text} {command(signal.symbol)}",
    ]


def kind_block(title: str, chosen: list[Signal], names: dict[str, str], sections: dict[str, str], top: int) -> list[str]:
    if not chosen:
        return []
    lines = [f"{title} ({len(chosen)})"]
    for section, members in by_section(chosen, sections).items():
        lines.append(section)
        for signal in members[:top]:
            lines += signal_lines(signal, names)
        if len(members) > top:
            lines.append(f"  and {len(members) - top} more in the dashboard")
    return [*lines, ""]


def of_kind(items: list[Signal], kind: str) -> list[Signal]:
    return [signal for signal in items if signal.kind == kind]


def pushed(fresh: list[Signal], sections: dict[str, str], top: int = TOP_NEW) -> list[str]:
    """Symbols for the mini chart image: what the message lists, entries first."""
    shown = [
        signal.symbol
        for kind in ("entry", "exit")
        for members in by_section(of_kind(fresh, kind), sections).values()
        for signal in members[:top]
    ]
    return list(dict.fromkeys(shown))[:MINI_MAX]


def daily_message(
    current: list[Signal],
    fresh: list[Signal],
    gone: Counter,
    names: dict[str, str],
    sections: dict[str, str],
    as_of: pd.Timestamp,
    top: int = TOP_NEW,
) -> str:
    """Only changes since the last run. /check gives count and fundamentals, the dashboard all candidates."""
    lines = [
        f"Elliott update {as_of:%Y-%m-%d}",
        f"New: {len(fresh)}, no longer active: {sum(gone.values())}",
        f"Active: entry {len(of_kind(current, 'entry'))}, exit {len(of_kind(current, 'exit'))}",
    ]
    if not fresh:
        return "\n".join(lines)
    lines.append("")
    warned = of_kind(fresh, "position")
    if warned:
        lines.append("YOUR POSITIONS")
        for signal in warned:
            lines += signal_lines(signal, names)
        lines.append("")
    lines += kind_block("NEW ENTRIES", of_kind(fresh, "entry"), names, sections, top)
    lines += kind_block("NEW EXITS", of_kind(fresh, "exit"), names, sections, top)
    lines.append(SHORT_NOTE)
    return "\n".join(lines)
