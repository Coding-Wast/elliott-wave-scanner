# Backtest of the rule engine

As of 2026-11-06. Regenerate with `elliott backtest --workers 12`, which takes about 10 minutes.

The breakdown by market is in the [README](../README.md#backtest-by-market). It comes from the run of 2026-11-07 including
Hang Seng and precious metals; the figures here are from earlier runs and therefore differ slightly.

## Time span to the target

As of 2026-11-07. Recompute with `python scripts/fit_timing.py`; the result belongs in `src/elliott_scanner/timing.py`.

The backtest ends trades after twice their horizon, so its holding periods are capped. For the time span, all long trades of
the watchlist therefore run for a uniform 500 trading days at most. That is 5,361 trades with 2,082 targets.

- **Estimate:** it uses the wave duration and the pace, that is, the days the distance to the target would arithmetically
  take at the volatility of the last 60 days. Together they explain 39% of the scatter, the pace alone 37%, the wave
  duration alone 27%.
- **Span:** it should cover the middle half of the cases. Fitted up to 2017, 52.6% of 846 targets fell inside it from 2018.
- **Target and stop:** the shares come from the same trades and contain the survivor advantage.
- **Scope:** only for long assets of the watchlist and only for the case that the target is reached. The span is display
  only, it changes neither count nor filter.

## Experiment: double corrections (W-X-Y)

**Fixed on 2026-11-07, before the run:** with W-X-Y the long watchlist must beat dip buying by at least 2.4 points more than
without, with t of 2 or more, compared month by month. **Not passed:** +0.34 points, t 0.9. The switch stays off.

Rerun with `elliott backtest --double --workers 12`, which writes `data/backtest_wxy.csv`. On one degree W-X-Y looks like
A-B-C. A correction therefore counts as a double correction if it looks like a zigzag and its first wave consists of three
instead of five subwaves. The experiment does not count chains such as W-X-Y-X-Z.

| Period | Trades | Edge over dip buying, before | with W-X-Y | Difference (t) |
|---|---:|---:|---:|---:|
| Total | 5,127 | −0.06% | +0.25% | +0.34 points (0.9) |
| up to 2017 | 2,791 | +0.50% | +0.92% | +0.59 points (1.2) |
| from 2018 | 2,336 | −0.71% | −0.55% | −0.03 points (0.0) |

- **Effect:** the primary count changes on 5.1% of the as-of dates. The list loses 223 signals and gains 18.
- **Dropped signals:** they did worse than the rest (−2.3% against dip buying, t −1.6, stop in 56.7%). The filter points in
  the right direction but is too small and not established.
- **Point to watch:** long double corrections were +4.5% ahead of dip buying overall (t 2.5, 269 trades), but only from 2018
  (+8.3%, up to 2017 −1.0%). Found after the fact, so it is not a finding. Only 27 of them are on the list.

## Experiment: trend filter with the 200 day average

**Fixed on 2026-11-11, before the evaluation:** long signals only count if the close on the as-of date is above the 200 day
average, short signals only if it is below. With the filter the long watchlist must beat dip buying by at least 2.4 points
more than without, with t of 2 or more, compared month by month as in the W-X-Y experiment. The same calculation for the
short signals that pass the list filters is reported but does not decide. **Not passed:** −0.93 points, t −1.2. The filter
rather makes the list worse. Recompute with `python scripts/trend_filter.py`.

| Selection | Signals | with filter | Difference per month (t) | Dropped ones against dip buying |
|---|---:|---:|---:|---:|
| Long total | 5,324 | 1,500 | −0.93 points (−1.2) | +0.18% |
| Long up to 2017 | 2,881 | 881 | −0.09 points (−0.1) | +1.01% |
| Long from 2018 | 2,443 | 619 | −2.13 points (−1.9) | −0.73% |
| Short total | 3,097 | 456 | −0.45 points (−0.5) | −0.53% |

- **Effect:** only 28% of the long signals on the list are above the 200 day average. The list mainly buys corrections that
  have already fallen below the average, and those did not do worse. With the filter the share of stops does not rise, it
  even falls slightly (38.0% against 43.8% for the dropped ones), but so does the return against dip buying.
- **Consequence:** no filter in the count. Whether trend following on its own does better than Elliott is shown by the trend
  following portfolio.

- **Data:** the run of 2026-11-07 in `data/backtest.csv`, version 3. The backtest has been writing the column
  `above_sma200` for some time, it had not been evaluated before. Without an average, that is in the first 200 days of an
  asset, the signal is dropped.
- **Limit:** the dip placebo has no trend filter. If the filter passes, Elliott with trend beats dip buying, but that does
  not show that the count contributes anything. Only the trend following paper portfolio settles that, because it trades the
  rule without a count.
- **Passed does not mean adopted:** the filter would enter the live check with a new `version`.

## Long-term verdict on the start page

**No proven edge, and "Short" is no good as an entry.** The verdict on the "Outlook" tab requires that trend (200 day
average and 12 months) and weekly count agree. The rule was fixed before the evaluation and is not adjusted to these figures.
As of 2026-12-15, one verdict per month since 1995 using only the candles up to then, change after 250 trading days.
Recompute with `python scripts/outlook_history.py`; the values are also in `verdict.HISTORY`.

| Verdict | Indices: cases | Mean | Median | Crypto: cases | Mean | Median |
|---|---:|---:|---:|---:|---:|---:|
| Long | 534 | +13.2% | +14.2% | 22 | +56.0% | +17.3% |
| Wait | 1,233 | +9.6% | +11.5% | 162 | +63.1% | +22.2% |
| Short | 88 | +12.6% | +18.0% | 0 | - | - |
| all | 1,855 | +10.8% | +12.3% | 184 | +62.3% | +21.6% |

- **Limit:** the periods overlap and the indices move alike, so the number of independent cases is much smaller. A t-value
  would be misleading and is therefore missing.
- **Short:** after that verdict the indices rose more than average. That is why the page calls it "Short (defensive)".

## Live check

**Fixed on 2026-11-07, before the first as-of date.** The daily run freezes target, stop and holding period for every asset
every 20 trading days (`live.py`), `elliott live` evaluates them. Unlike with the backtest, the result can no longer
influence the rules.

- **Candidates:** long watchlist, long zones, wave 2, zigzag, wave C.
- A candidate with at least 100 evaluated trades has **passed** if it beats dip buying with t of 2 or more. These are five
  candidates, so one can also clear the hurdle by chance. It then needs confirmation on the following as-of dates.
- A trade is **evaluated** only after its maximum holding period, that is after 40 to 500 trading days. Otherwise fast stops
  would enter the statistics before slow targets. Reliable figures therefore exist after about a year at the earliest.
- **Placebos** draw their days only from the time since the first as-of date. The universe is fixed on that day, so the
  survivor bias of the backtest disappears. Assets that are later delisted stay open though and are missing from the
  statistics.
- **New rules:** every change to the count or the filters needs a new `version` in `config/params.yaml`. The check then
  starts over, the old as-of dates stay stored.
- **Learning loop:** it does not touch this check. Its versions run alongside in shadow mode, see
  [learning-loop.md](learning-loop.md).

## Check on new data: precious metals and small caps

**On data never used during development, too, no rule beats dip buying.**

Tested were GLD, SLV, PPLT, PALL, ^RUT and every sixth member of the S&P SmallCap 600, together 105 assets and 21,060 as-of
dates. The single stocks of the Russell 2000 were not available at the time; the S&P 600 was only a substitute for small caps
and, like the rest of the universe, contains survivors only. Fixed in advance: a rule only counts if it beats dip buying in
both periods of the old data and on the new data, on the new data with t of 2 or more.

| Candidate | New up to 2017 vs. dip (t) | New from 2018 vs. dip (t) | Result |
|---|---:|---:|---|
| Long zones | −0.1% (1.2) | −1.8% (−1.6) | not passed |
| Wave 2 | +1.0% (1.5) | −2.9% (−2.1) | not passed |
| Zigzag | −6.3% (−1.1) | −0.5% (0.6) | not passed |
| Wave C | −2.9% (−0.2) | −4.2% (−1.5) | not passed |

- **Confirmed:** the edge over random entries is there as well (long zones +6.2% and +7.5%, t 2.6 and 3.7), but again it
  comes from buying the dip. The score does not sort here either.
- **Precious metals:** long zones returned −4.3% on average (158 trades, −3.3% against dip buying). Only gold was clearly
  positive for long signals (+11.5%), but not better than dip buying. The sample is small.
- **Russell index:** 25 long and 40 short zones are too few to say anything.
- **Short:** all short signals again lag the dip placebo clearly (−5.4% and −3.1%, t −2.5 and −2.3).
- **Only change, chosen after the fact:** wave 3 is removed from the lists. It was not a candidate fixed in advance. Without
  it the return of the list rises slightly in all four data sets (6.3 to 6.7%, 5.3 to 5.4%, 5.5 to 5.7%, 2.2 to 2.3%),
  against dip buying nothing changes. The rule tidies up the list, it creates no edge.
- This check is used up: whoever improves on these data now has no untouched test data left.

## Version 2: inner structure, diagonals, zones, short

> Correction after this run: 87 of 9,462 zone trades (0.9%, almost all in wave 4) already had their target behind the entry
> and ended immediately at −0.2%. They had no placebo partners, so the comparisons below are not affected. Without them the
> simple average of the long zones would be 14.1% instead of 13.9%. The code now takes the next target ahead of the price.
> The figures below are still from the old run; the new Hang Seng universe will also change them when regenerated.

**Even with inner wave structure and diagonals there is no edge over dip buying. Fibonacci zones do better in absolute terms
than the ranking list, but not better than buying a dip either. Short trades lose money.**

The period from 2018 had already been used by version 1. Here it is no longer an untouched test.

| Selection | Period | Trades | Return | p.a. | vs. placebo (t) | vs. dip placebo (t) |
|---|---|---:|---:|---:|---:|---:|
| Top 20 criteria | up to 2017 | 2,006 | 6.3% | 10.9% | +2.6% (2.9) | +0.2% (0.3) |
| | from 2018 | 1,535 | 5.2% | 8.7% | +2.2% (1.7) | −0.5% (0.2) |
| Top 20, structure fits | up to 2017 | 1,706 | 6.6% | 11.4% | +2.7% (2.8) | +0.3% (0.6) |
| | from 2018 | 1,290 | 5.0% | 8.6% | +1.7% (1.2) | 0.0% (0.7) |
| Long zones | up to 2017 | 2,282 | 12.7% | 16.2% | +6.8% (4.9) | −1.4% (0.6) |
| | from 2018 | 2,243 | 15.5% | 18.7% | +4.7% (3.0) | −0.1% (0.6) |
| Short zones | up to 2017 | 2,952 | −7.9% | −10.7% | +1.5% (1.0) | −1.5% (−1.4) |
| | from 2018 | 1,812 | −5.7% | −11.7% | +2.0% (3.0) | −0.6% (0.0) |
| All short signals | up to 2017 | 6,287 | −13.5% | −13.5% | −0.2% (0.8) | −2.0% (−1.3) |
| | from 2018 | 4,056 | −14.7% | −21.4% | −0.5% (−0.3) | −3.4% (−2.1) |

Buy and hold for comparison: 14.2% up to 2017 and 26.7% from 2018 over 250 trading days.

- **Structure:** it does not measurably improve the result. We keep it anyway, because it brings the count closer to the
  theory and makes nothing worse.
- **Diagonals:** no edge (−2.6% and −2.2% against the dip placebo, t −1.0 and −0.9).
- **Score:** it still does not sort.
- **Running wave 3:** clearly worse than chance from 2018 (−3.1%, t −4.9). The zones deliberately offer no entry there.
- **Short:** the universe of survivors and the rising market disadvantage shorts. The loss is therefore overstated, but
  against the placebos there is no edge either. Borrowing costs are not included.
- **Zigzag as a point to watch:** it is ahead in both periods (+5.6% and +4.9%, t 2.0 and 2.1), but with only 71 and 74
  cases. In version 1 the picture was contradictory (−4.1% and +9.1%), and with about 40 rows per period outliers are to be
  expected. This is a point for the live check, not a finding.

## Version 1

**The wave count of this version gives no measurable edge over buying after an equally deep decline in the same asset.**
The edge over random entries is real, but it comes from buying the dip, not from the count. The top 20 criteria also lag
buy and hold. The ranking list is therefore not a buy list.

## Setup

- 167 assets, an as-of date every 20 trading days since 2005, about 39,500 as-of dates. The engine only sees prices up to
  the as-of date.
- Entry at the next open, stop at the invalidation, exit at the first target or after a maximum holding period.
  Costs 0.2% per trade. If stop and target are touched on the same day, the stop applies.
- **Placebo:** same asset, same percentage distances, a random day nearby in time.
- **Dip placebo:** like the placebo, but on a day with an equally deep decline from the yearly high (± 5 percentage points).
- **Periods:** rules are developed on 2005 to 2017 only and tested on 2018 to 2026.
- The t-value averages per month first, because signals in the same month are correlated. From about 2 a value is notable.

## Figures for version 1

Return per trade; "p.a." is the return extrapolated to 250 trading days in the market.

| Selection | Period | Trades | Target reached | Return | p.a. | vs. placebo (t) | vs. dip placebo (t) |
|---|---|---:|---:|---:|---:|---:|---:|
| All long signals | up to 2017 | 9,270 | 44.5% | 9.1% | 14.2% | +2.7% (3.2) | −0.3% (0.1) |
| | from 2018 | 7,483 | 41.9% | 11.3% | 16.1% | +2.3% (2.4) | −0.5% (−0.4) |
| Top 20 criteria | up to 2017 | 2,113 | 29.9% | 6.1% | 10.6% | +2.2% (2.7) | +0.5% (0.5) |
| | from 2018 | 1,526 | 27.2% | 5.9% | 10.1% | +3.1% (3.3) | −1.0% (−1.6) |
| Proposal (W2/C/E, without 1d/3) | up to 2017 | 651 | 31.0% | 9.5% | 11.5% | +4.1% (3.3) | +1.1% (0.2) |
| | from 2018 | 488 | 29.3% | 8.3% | 9.6% | +4.8% (2.5) | −2.5% (−1.4) |

Buy and hold returned 14.2% (up to 2017) and 26.7% (from 2018) over 250 trading days on average across all as-of dates.
These values are too high because of the universe, see limits.

## Answers to the open questions

| Question | Finding |
|---|---|
| Top 20 only wave 2: signal or artifact? | Artifact. Wave 2 beats the placebo (+4.6% and +3.3%), but not the dip placebo (−0.2% and −0.8%) |
| Does the score sort the signals? | No, the results do not rise with the score |
| Small degree 1d/3? | No edge against either placebo (+0.6% and +0.5%), yet it dominates the ranking list |
| Alignment with the large degree? | No stable benefit, the edge against the dip placebo does not appear |
| Confirmation by a bounce off the low? | No benefit |
| Buying a running wave 3? | Worse than the placebo (−1.3% and −1.4%, t −3.2 and −2.5), neutral against the dip placebo |
| Crypto? | No edge, data only from 2018 |
| Long or short as a directional statement? | With fixed holding periods of 20 to 250 days none of the bias values shows a reliable excess return |

Individual rows look good from 2018, for example wave C with +3.1% against the dip placebo (t 2.3). Up to 2017, however, the
same value was −1.0%, and with about 25 rows checked per period such outliers are to be expected.

## Limits

- **Survivors:** the universe consists of today's index members. That pushes up buy and hold and every dip purchase.
  Comparing with the placebos in the same asset largely offsets this, the absolute returns do not.
- **This implementation, not the theory:** what was tested is this engine. An experienced analyst counts differently. The
  test says nothing final about Elliott in general.
- **Trading rule:** exactly one exit was tested, stop at the invalidation and first target.
- **The period from 2018 is now used:** the test has been run once. Whoever keeps optimizing against it adapts to it.
  Only the as-of dates from now on remain clean.
- **Risk control not tested:** this test does not measure whether the invalidation protects existing positions.
