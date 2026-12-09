# Boneyard study design, fixed before results

Written 2026-12-09, before any pool's outcome or any rule's result was computed. A change after results are seen is
added at the end as a dated amendment with its reason; nothing above it is edited.

## Question

How much does a Solana DEX trading rule's backtest change when it is tested on every pool that existed at the time,
rather than on the pools still alive today?

## Sample

Every Solana pool that Coingecko megafilter lists with a creation time 45 to 74 days before the freeze time in
data/freeze.json, read hour by hour of creation (sort pool_created_at_desc, all pages). No other megafilter filter is
used: liquidity, volume and transaction filters describe the pool today, so filtering on them is the bias under study.

Each pool is read as hourly USD candles over the first 1,000 hours of its life (the request ends 1,000 hours after its
creation). Every pool in the sample is older than 1,000 hours, so that window is complete for all of them.

Known limit: megafilter lists pools Coingecko still indexes. A pool it dropped is absent, so the measured gap is a floor.

## Two universes

- All pools: every pool in the sample.
- Survivors: pools that a screener shows today, meaning reserve_in_usd of at least $50,000 and 24 hour volume of at least
  $10,000 at the freeze time, read from megafilter's current fields.

## Tradable at the time

A rule may enter only at an hour when the pool's trailing 24 hour volume, from its own candles, is at least $50,000. This
is the only liquidity test, and it uses data available at that hour.

## Rules (fixed, no parameter is fitted)

Signals use hourly closes known at the end of the hour. Entry is at that close. One open position per pool.

- R1 Volume breakout: the close is above every close of the previous 24 hours and the hour's volume is at least 3 times
  the mean hourly volume of those 24 hours, with the pool at least 24 hours old. Exit at +50% take profit, -25% stop or
  72 hours.
- R2 Dip buy: the close is at or below 50% of the highest close since the pool's first candle, with the pool at least
  24 hours old. Exit at +30% take profit, -30% stop or 72 hours.
- R3 Early momentum: at the close of hour 6 of the pool's life, the close is at least twice the first close. Exit at a
  -40% stop or at hour 72.

## Exits as a holder would get them

A take profit or stop is checked on each later hourly close, and the exit is at that close, not at the trigger price, so a
gap through a stop is taken in full. Hours with no candle carry the last close and cannot be exited. A position whose pool
has no candle after entry is exited at its last close and counted as stuck.

## Costs

Every result is shown gross and at three round-trip costs: 1%, 3% and 6% of the position, covering pool fees and
slippage. No single cost is called the truth.

## Reported per rule and universe

Trades, mean and median net return per trade, win rate, the share of trades on pools that later died (reserve under $1,000
at the freeze time), and a 95% interval on the mean from 2,000 bootstrap resamples of pools, seed 7. The headline is the
difference in mean net return per trade between survivors and all pools, with its paired bootstrap interval.

## What counts as a finding

The bias is reported as found when, at the 3% cost, the survivor minus all-pools difference has a 95% interval that
excludes zero. Otherwise the result is reported as no measurable bias for that rule. Every rule is published either way.

## Amendment 2026-12-09, after the first run

The first run, exactly as designed above, is kept as results-raw.json and shown on the report beside the amended run.

1. Bad prints. The largest dip-buy trade read +101,133%: one hourly close of 1.439 between closes of 1,438 and 1,457, a
   price a thousand times off its neighbours that no trade could have filled. A candle whose close is more than 10 times
   above, or more than 10 times below, both neighbouring candles' closes is now dropped as a bad print. A move that
   stays down is kept. 155 candles were dropped.
2. Medians. In the dip buy, the top 1% of trades carried 45% of all gains, so its mean moves with a handful of pools. The
   median per trade and a bootstrap interval on the survivors minus all-pools difference in medians are now reported
   beside the mean, with the same resampling.

Neither change touches a rule, an exit, a universe, a cost or the pass bar.
