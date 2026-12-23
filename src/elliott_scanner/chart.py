"""Check chart as PNG. The Agg backend needs no display and runs headless on a Raspberry Pi."""

import io
import math
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates
import matplotlib.pyplot as plt
import matplotlib.ticker
import pandas as pd

from .pivots import Pivot
from .report import SIDE_NAMES, number
from .scan import Analysis, Setup
from .waves import Count
from .zones import trade_zone

MINI_BARS = 125  # about six months
MINI_COLUMNS = 2  # two columns stay readable on a phone
MINI_INK = "#52514e"
MINI_WAVE = "#6250d6"
MINI_ENTRY = "#1baf7a"
MINI_INVALID = "#e34948"


def safe_name(symbol: str) -> str:
    """Turns symbols such as ^GDAXI or BTC/USDT into a file name that is valid everywhere."""
    return re.sub(r"[^A-Za-z0-9.-]+", "_", symbol).strip("_")


def draw_count(axis, count: Count) -> None:
    axis.plot([p.date for p in count.points], [p.price for p in count.points], color="#8250df", linewidth=2)
    for label, point in zip(count.labels, count.points):
        offset = 10 if point.kind == "high" else -16
        axis.annotate(label, (point.date, point.price), xytext=(0, offset), textcoords="offset points",
                      ha="center", color="#8250df", fontweight="bold")
    axis.axhline(count.invalidation, color="#cf222e", linestyle="--", linewidth=1, label="Invalidation")
    for level in count.targets:
        axis.axhline(level, color="#1a7f37", linestyle=":", linewidth=1)


def render(
    symbol: str,
    bars: pd.DataFrame,
    pivots: list[Pivot],
    target: Path,
    log_scale: bool = True,
    count: Count | None = None,
) -> Path:
    first = bars.index[0]
    shown = [pivot for pivot in pivots if pivot.date >= first]

    figure, axis = plt.subplots(figsize=(13, 6.5), dpi=110)
    axis.plot(bars.index, bars["close"], color="#9aa5b1", linewidth=0.9, label="Close")
    axis.plot([p.date for p in shown], [p.price for p in shown], color="#1f6feb", linewidth=1.3, label="ZigZag")
    for pivot, color in ((p, "#1a7f37" if p.kind == "low" else "#cf222e") for p in shown):
        axis.scatter(pivot.date, pivot.price, color=color, s=18, zorder=3)
    if shown and shown[-1].confirmed_at is None:
        axis.scatter(shown[-1].date, shown[-1].price, facecolors="white", edgecolors="#1f6feb", s=45, zorder=4)

    if count is not None:
        draw_count(axis, count)
    if log_scale:
        axis.set_yscale("log")
    axis.set_title(f"{symbol}: {len(shown)} pivots, as of {bars.index[-1]:%Y-%m-%d}")
    axis.grid(alpha=0.25)
    axis.legend(loc="upper left", frameon=False)
    figure.tight_layout()

    target.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(target)
    plt.close(figure)
    return target


def recent_closes(bars: pd.DataFrame, setup: Setup) -> pd.Series:
    """Closes for a mini chart: at least MINI_BARS candles, the whole count for long waves."""
    start = min(bars.index[-MINI_BARS:][0], setup.count.points[0].date)
    return bars["close"][start - (bars.index[-1] - start) * 0.08:]


def draw_mini(axis, analysis: Analysis, name: str, bars: pd.DataFrame) -> None:
    setup = analysis.primary
    count = setup.count
    zone = trade_zone(count, analysis.close)
    closes = recent_closes(bars, setup)

    axis.plot(closes.index, closes.values, color=MINI_INK, linewidth=1.1)
    axis.plot([p.date for p in count.points], [p.price for p in count.points], color=MINI_WAVE, linewidth=1.5,
              marker="o", markersize=3)
    for label, point in zip(count.labels, count.points):
        axis.annotate(label, (point.date, point.price), xytext=(0, 6 if point.kind == "high" else -12),
                      textcoords="offset points", ha="center", color=MINI_WAVE, fontsize=8, fontweight="bold")
    if zone.entry:
        axis.axhspan(*zone.entry, color=MINI_ENTRY, alpha=0.22, linewidth=0)
    axis.axhline(count.invalidation, color=MINI_INVALID, linestyle="--", linewidth=1)

    title = f"{analysis.symbol} {name[:24]}".replace("$", r"\$")
    axis.set_title(title, loc="left", fontsize=10, fontweight="bold")
    axis.set_title(f"{SIDE_NAMES[zone.side]} | {number(analysis.close)}", loc="right", fontsize=9, color=MINI_INK)
    axis.xaxis.set_major_locator(matplotlib.ticker.MaxNLocator(4))
    axis.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%m/%y"))
    axis.yaxis.tick_right()
    axis.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda value, _: number(value)))
    axis.margins(y=0.14)  # room for the wave labels
    axis.tick_params(labelsize=7.5, colors=MINI_INK, length=0)
    axis.grid(axis="y", color="#e2e1dc", linewidth=0.6)
    for side in ("top", "left", "right"):
        axis.spines[side].set_visible(False)


def render_minis(title: str, items: list[tuple[Analysis, str, pd.DataFrame]]) -> bytes:
    """One image per section so that the message does not break into dozens of single pictures."""
    columns = min(MINI_COLUMNS, len(items))
    rows = math.ceil(len(items) / columns)
    figure, axes = plt.subplots(rows, columns, figsize=(5 * columns, 2.6 * rows + 0.6), dpi=130,
                                squeeze=False, layout="constrained")
    cells = list(axes.flat)
    for axis, (analysis, name, bars) in zip(cells, items):
        draw_mini(axis, analysis, name, bars)
    for axis in cells[len(items):]:
        axis.set_visible(False)

    figure.suptitle(title, x=0.01, ha="left", fontsize=13, fontweight="bold")
    handles = [
        plt.Line2D([], [], color=MINI_INK, label="Price"),
        plt.Line2D([], [], color=MINI_WAVE, marker="o", markersize=3, label="Waves"),
        plt.Rectangle((0, 0), 1, 1, color=MINI_ENTRY, alpha=0.22, label="Entry zone"),
        plt.Line2D([], [], color=MINI_INVALID, linestyle="--", label="Invalidation"),
    ]
    figure.legend(handles=handles, loc="outside lower left", ncols=4, fontsize=8, frameon=False)
    image = io.BytesIO()
    figure.savefig(image, format="png")
    plt.close(figure)
    return image.getvalue()
