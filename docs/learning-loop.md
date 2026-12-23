# Learning loop

Once a month the loop learns the score weights anew and runs the result as a version of its own in shadow mode. Telegram
and the scanner stay on the reference until a version has proven live that it is better. The state is shown in the
dashboard on the "Evaluation" tab.

## Procedure

1. **Trigger:** the first daily run of a month starts `elliott learn` after sending. If learning fails, the next run tries
   again; the message has already gone out by then.
2. **Collect:** for all assets, all counts (not only the best) are taken every 20 trading days since 2005. For every count
   that passes all watchlist filters except the score, the trade is played against the dip placebo.
3. **Learn:** the search goes through the weights one by one in steps 0 to 4 and keeps whatever raises the t-value against
   dip buying on the long watchlist. A weighting needs at least 300 trades for that. If nothing better is found, the
   reference stays.
4. **Check:** walk-forward with five cuts from 2011 to 2023. Learning uses only trades that had ended before the cut,
   measurement the three years after it. The comparison with the reference is month by month.
5. **Store:** the result on all data becomes the next version, even if it misses the hurdle. It stays in the `versions`
   table of the database.
6. **Shadow mode:** from then on the daily run also freezes as-of dates for this version every 20 trading days.
7. **Evaluate:** the "Evaluation" tab compares every version with the reference as soon as its trades are scored.

## Fixed decisions

- **Reference:** `config/params.yaml`, currently version 3. The loop does not change it. Its live check continues
  unchanged, see [backtest.md](backtest.md).
- **Always from the reference:** every version starts at the weights of the reference, not of the previous month. Errors do
  not build up, and every version is measured against the same yardstick.
- **What may change:** only the weights in `weights`. Thresholds and ATR factors stay fixed, and so do the hard rules in
  [rules.md](rules.md).
- **All versions are kept:** at least for the first 12 months. `elliott backtest --params-version N` recalculates any of them
  over the whole history and writes `data/backtest_vN.csv`.
- **No LLM:** the loop is pure computation.
- **Cost:** weights only change the score, never the count. Every asset is counted once per as-of date and all versions rate
  the result. Twelve versions therefore cost hardly more than one.

## Hurdles

The numbers follow from the backtest. The monthly averages against dip buying scatter by 9 percentage points, the watchlist
delivers about 20 to 40 trades a month.

| Check | Minimum | t against reference | Smallest edge it can show |
|---|---|---:|---:|
| Walk-forward | 1,000 trades in 60 months | 2 or more | about 2.4 percentage points |
| Live | 300 trades in 12 months | 2 or more | about 5 percentage points |

The months decide, not the trades, because trades of one month are correlated. The hurdle of 100 trades for the five
candidates of the live check stays, it was fixed before the first as-of date. It is weak though: 100 trades are about five
months, and over five months only an edge of about 8 percentage points reaches t = 2.

## Limits

- **Walk-forward is not untouched:** the check sees the weights only after the cut, but the rules were developed on the same
  years. The universe contains survivors only. Only the live measurement is clean.
- **Many attempts:** twelve versions are twelve chances of a lucky hit. A version that barely passes live needs
  confirmation on the following as-of dates.
- **Slow feedback:** a trade runs for up to 500 trading days, so live comparisons take at least a year.
- **No switch-over yet:** no version goes into Telegram automatically. The live hurdle can fall in a year at the earliest.
- **Your own trades** from `config/positions.yaml` are not used.
- **Paper portfolios** are not used either. They hold at most about 20 positions, their results depend on free cash and on
  the order of purchases, and a trade runs for months. That is too little and too noisy to learn from. Above all they would
  no longer be an independent yardstick: what a version has learned from cannot test it at the same time. The portfolios
  therefore remain the live control next to the live check.
- **Version numbers:** a new hand-made reference needs a number above all learned versions.
