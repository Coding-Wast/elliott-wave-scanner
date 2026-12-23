# Wave counting rules

The basis is Frost/Prechter, "Elliott Wave Principle"; some checks follow Neely, "Mastering Elliott Wave". This file
describes what `src/elliott_scanner/waves.py` implements. Rules and ratios are measured logarithmically, so they stay
comparable across decades and across large crypto moves. Price targets, however, are projected linearly upwards, because
logarithmic targets explode unrealistically for large waves; downwards they stay logarithmic, otherwise they would turn
negative. Apart from that, downward structures are the mirror image.

## Hard rules

A violation rules a count out. The system never learns these away.

**Impulse (waves 1 to 5)**

1. Wave 2 does not go beyond the start of wave 1.
2. Wave 3 exceeds the end of wave 1.
3. Wave 3 is never the shortest of waves 1, 3 and 5.
4. Wave 4 does not enter the territory of wave 1 (otherwise it is a diagonal, see below).
5. Wave 5 exceeds the end of wave 3 (no truncated wave 5 in this version).

The running wave is exempt from rules 2 and 5, because it can still reach its goal.

**Diagonal (contracting)**

- Wave 4 overlaps wave 1 but stays above the end of wave 2.
- Wave 3 is shorter than wave 1, wave 4 shorter than wave 2, wave 5 shorter than wave 3.

**Corrections**

- Every correction needs a preceding trend and retraces less than 100% of it.
- Zigzag: B retraces less than 90% of A.
- Flat: B retraces 90 to 138.2% of A.
- C is at most 2.618 times as long as A.
- Contracting triangle: five waves a to e, each shorter than the one before.

**Structure of every wave:** its end point is the extreme since its start, all pivots in between lie within the wave.

## Soft guidelines (score)

They produce the score from 0 to 100. The weights are in `config/params.yaml`. The [learning loop](learning-loop.md) learns
its own versions from them every month; the file itself stays the fixed reference.

| Guideline | Expectation |
|---|---|
| `retrace2` | Wave 2 retraces 38.2 to 61.8% of wave 1 |
| `wave3` | Wave 3 is 1.618 or 2.618 times as long as wave 1 |
| `retrace4` | Wave 4 retraces 23.6 to 50% of wave 3 |
| `alternation` | Waves 2 and 4 differ in depth |
| `wave5` | Wave 5 is as long as wave 1, or 0.618 times as long |
| `time` | The waves do not differ extremely in duration |
| `origin` | The start is an extreme over at least the duration of the structure |
| `retrace_trend` | The correction takes back 38.2 to 61.8% of the trend |
| `b_depth` | B fits the pattern (zigzag 38.2 to 61.8%, flat around 100%) |
| `c_ratio` | C is as long as A, or 0.618 or 1.618 times as long |
| `contraction` | Triangle waves shrink by a factor of about 0.618 |
| `structure` | Completed waves subdivide correctly: motive waves into five, corrective waves into three subwaves |
| `diagonal_shape` | Wave 3 of a diagonal is 0.618 to 0.786 times wave 1 |

The inner structure is checked on finer pivots (`fine_factor`). If these show no subwaves, the wave counts as unknown and
is not considered.

A few fulfilled guidelines should not produce a top score. That is why `evidence_prior` pulls the score towards the middle
(50) as long as there is little evidence.

## Targets and invalidation

| Stage | Bias | Invalidation | Targets |
|---|---|---|---|
| Wave 2 running | trend | start of wave 1 | wave 3: 1 / 1.618 / 2.618 × wave 1 from the end of wave 2 |
| Wave 3 running | trend | end of wave 1 | as above |
| Wave 4 running | trend | end of wave 1 | wave 5: 0.618 / 1 × wave 1 and 0.618 × distance 0 to 3 |
| Wave 5 running | neutral (warning) | end of wave 4 | as above |
| Correction, B running | neutral | start of the correction | C: 0.618 / 1 / 1.618 × A from the end of B |
| Correction, C running, still below 0.618 × A | neutral | start of the trend | as above |
| Correction, C running, at least 0.618 × A | trend | start of the trend | start of the correction, then 0.618 / 1 × trend beyond it |
| Triangle, e running | trend | end of c | 0.618 / 1 × wave a from the end of e |

If wave 3 is shorter than wave 1, this limits the targets of wave 5 to the length of wave 3.

The horizon is a rough expectation: the duration of wave 1 for an impulse, of wave a for a triangle, and the duration so
far for corrections.

## Fibonacci zones

`src/elliott_scanner/zones.py` derives the textbook ranges from every count. Retracements are calculated linearly in price,
as a Fibonacci tool shows them on a chart. Downward structures give the same zones as short.

| Stage | Side | Entry | Stop | Exit |
|---|---|---|---|---|
| Wave 2 running | trend | 50-78.6% of wave 1 | start of wave 1 | targets of wave 3 |
| Wave 3 running | trend | none | end of wave 1 | targets of wave 3 |
| Wave 4 running | trend | 23.6-50% of wave 3 | end of wave 1 | targets of wave 5 |
| Wave 4 running, diagonal | trend | 61.8-78.6% of wave 3 | end of wave 2 | targets of wave 5 |
| Wave 5 running | against the trend | target zone of wave 5 | 1.618 × wave 1 from the end of wave 4 | 38.2-61.8% retracement of the impulse |
| Correction, B running | against the trend | zigzag 50-78.6%, flat 90-100% of A | start of the correction or 123.6% | targets of wave C |
| Correction, C running | trend | C = 0.618-1 × A | C = 1.618 × A | retracement to the start of the correction |
| Triangle, e running | trend | 61.8-78.6% of d | end of c | breakout targets |

If the price is already in the exit zone, the message says so and the target is its far end. If all targets are behind the
price, there is no exit zone any more and the output shows "targets reached".

The message reports assets whose price has newly entered a zone. An entry only counts if the asset also passes the filters
of the watchlist; an exit needs the minimum score. When a wave 5 ends, the target zone is at the same time the zone of the
opposite direction. That is not a short signal: short zones lost money in the backtest.

## Deep Zone

A variant with deeper entry zones and its own trade handling (`zones.deep_zone`, `paper.deep_zone_plan`). It is this
project's own interpretation and applies only to the "Deep Zone" list and paper portfolio; the watchlist, the entry zones
and the Telegram messages do not use it. No edge is proven for it: it is not covered by the backtest.

**Zones.** Only two stages differ from the table above, all others are the same.

| Stage | Entry zone of the scanner | Deep Zone |
|---|---|---|
| Wave 4 running (impulse) | 23.6-50% of wave 3 | 38.2-61.8% of wave 3, not beyond the invalidation |
| Correction, C running | C = 0.618-1 × A | 61.8-78.6% of the trend being corrected |

**Orders.**

| Rule | Value |
|---|---|
| Price before the zone | limit at the near edge (long: upper edge, short: lower edge) |
| Price inside the zone | market order at the next open |
| Price past the zone | no trade |
| Stop | 1% beyond the far edge, never further than the invalidation of the count. If the invalidation is not beyond the zone, the stop of the scanner zone is the limit instead |
| Target | the next target of the zone |
| Partial sale | at +10% from the entry half is sold and the stop moves to the entry, long and short alike |
| Limit order validity | 30 calendar days from the count |
| Maximum duration | twice the horizon of the count, converted to trading days, at least 40 and at most 500 |
| Size | 5% of the portfolio value per trade |

Candidates are the primary scenarios of all assets, best score first. Assets already in the portfolio are skipped, and
buying stops when the free cash runs out. An order is not created if target or stop would be on the wrong side of the entry.

## Ranking

The watchlists only contain primary scenarios with bias long or short that meet the minimum score, minimum reward/risk,
maximum risk and maximum horizon from `config/params.yaml` and are not in a running wave 3. They are sorted by potential
times score, with potential capped. The dashboard ranks every section of `config/universe.yaml` on its own.

## Limits of this version

- The inner structure is checked only one level deep, and not at all for diagonals and triangles.
- There are no truncated fifth waves. Double corrections (W-X-Y) are only an experiment and switched off, see
  [backtest.md](backtest.md).
- The wave degrees are not reconciled with each other: a small downward count can beat a large upward count
  (this happened for the S&P 500 in April 2020).
- A count is a hypothesis, not a finding. Only the backtest shows whether the score is worth anything.
