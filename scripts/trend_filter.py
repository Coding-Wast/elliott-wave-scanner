"""Trend filter experiment from docs/backtest.md: long only above the 200 day average, short only below.

Reads data/backtest.csv and compares the edge over dip buying month by month with and without the filter, as in the
W-X-Y experiment. The hurdle was fixed before the first evaluation.
"""

import pandas as pd

from elliott_scanner.backtest import SPLIT_DATE
from elliott_scanner.config import data_dir

FINISHED = ["target", "stop", "timeout"]
HURDLE = 0.024
MIN_T = 2.0


def dip_edges(frame: pd.DataFrame) -> pd.DataFrame:
    done = frame[frame["outcome"].isin(FINISHED) & frame["matched_ret"].notna()]
    return done.assign(edge=done["ret"] - done["matched_ret"])


def compare(chosen: pd.DataFrame, side: str) -> dict:
    """Edge without and with the filter, plus the difference per month. Only months with trades on both sides count."""
    trend = chosen["above_sma200"].astype("boolean")
    kept = chosen[trend == (side == "long")]
    base, filtered = dip_edges(chosen), dip_edges(kept)
    months = lambda frame: frame.groupby(frame["date"].dt.to_period("M"))["edge"].mean()  # noqa: E731
    both = pd.concat([months(base), months(filtered)], axis=1, keys=["base", "filtered"]).dropna()
    difference = both["filtered"] - both["base"]
    t = difference.mean() / difference.std() * len(difference) ** 0.5 if len(difference) > 1 else float("nan")
    dropped = dip_edges(chosen[trend != (side == "long")])
    return {
        "trades": len(base), "kept": len(filtered), "before": base["edge"].mean(), "after": filtered["edge"].mean(),
        "difference": difference.mean(), "t": t, "months": len(difference),
        "dropped": dropped["edge"].mean(), "dropped_n": len(dropped),
        "stop_kept": (filtered["outcome"] == "stop").mean(), "stop_dropped": (dropped["outcome"] == "stop").mean(),
    }


def line(name: str, row: dict) -> str:
    return (
        f"{name:22}{row['trades']:7}{row['kept']:7}{row['before']:9.2%}{row['after']:9.2%}"
        f"{row['difference'] * 100:+9.2f}{row['t']:6.1f}{row['months']:7}"
        f"{row['dropped']:9.2%}{row['dropped_n']:7}{row['stop_kept']:8.1%}{row['stop_dropped']:8.1%}"
    )


def main() -> None:
    frame = pd.read_csv(data_dir() / "backtest.csv", dtype={"stage": str}, parse_dates=["date"], low_memory=False)
    eligible = frame[frame["eligible"] == True]  # noqa: E712
    print(f"{'Selection':22}{'n':>7}{'kept':>7}{'before':>9}{'after':>9}{'points':>9}{'t':>6}{'months':>7}"
          f"{'dropped':>9}{'n drop':>7}{'stop':>8}{'stop d.':>8}")
    for side in ("long", "short"):
        chosen = eligible[eligible["side"] == side]
        for title, period in (("total", chosen), ("to 2017", chosen[chosen["date"] < SPLIT_DATE]),
                              ("from 2018", chosen[chosen["date"] >= SPLIT_DATE])):
            print(line(f"{side} {title}", compare(period, side)))
    result = compare(eligible[eligible["side"] == "long"], "long")
    passed = result["difference"] >= HURDLE and result["t"] >= MIN_T
    print(f"\nHurdle long: at least {HURDLE * 100:.1f} points with t of {MIN_T:.0f} or more. "
          f"{'Passed' if passed else 'Not passed'}: {result['difference'] * 100:+.2f} points, t {result['t']:.1f}.")


if __name__ == "__main__":
    main()
