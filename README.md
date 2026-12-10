# Boneyard

Backtest a Solana DEX trading rule on every pool that existed at the time, including the ones that died, and see how far
a test on today's surviving pools misleads you.

A screener shows the pools that are alive today. A backtest run on that list only ever buys tokens that survived. Boneyard
picks pools by creation time alone, so the dead pools stay in, and runs the same rule on both lists.

- Report and "test your own rule": https://code4161.github.io/boneyard/
- Demo video (106 seconds): https://www.youtube.com/watch?v=s_esBxy3QTo
- Hosted runner API, no key needed: https://62-238-12-15.sslip.io/boneyard/v1/run

## The result

7,911 Solana pools created 45 to 74 days before the freeze (2026-12-09), hourly Coingecko candles over each pool's first
1,000 hours. 154 of them pass a screener today ($50,000 of liquidity and $10,000 of daily volume); 1,214 have under $1,000
left. Costs are 3% a round trip. Intervals are 95%, from 2,000 bootstrap resamples of whole pools.

| Rule | Median trade, pools alive today | Median trade, every pool | Gap in the median (95% interval) |
|---|---|---|---|
| Dip buy: buy at half the peak, +30% target, -30% stop, 72 h | **+38.3%** (545 trades, 21 pools) | **-33.3%** (9,281 trades, 1,984 pools) | +71.5 points (+26.6 to +84.4) |
| Volume breakout: new 24 h high on 3x volume, +50%, -25%, 72 h | -3.4% (977 trades) | -3.9% (2,599 trades) | +0.5 points (+0.2 to +3.5) |
| Early momentum: doubled by hour 6, -40% stop, 72 h | 6 trades, too few | -49.2% (264 trades) | none |

Tested on the pools alive today, the dip buy looks like a rule that wins 70% of the time. On every pool that existed, its
median trade loses a third of the stake. The breakout loses money either way. Its survivor-only test overstates it by a
smaller, still measurable margin.

The full report, every cost and both universes: docs/index.html, served at https://code4161.github.io/boneyard/.

<img src="docs/screenshots/report-headline.png" width="420" alt="Report headline and chart"> <img src="docs/screenshots/report-table.png" width="420" alt="Every number at every cost">

<img src="docs/screenshots/report-own-rule.png" width="640" alt="A rule of your own, run live on the hosted runner">

## How the test is kept honest

- The rules, universes, costs and the bar for calling a gap real were committed in DESIGN.md before any data was
  collected (commit 1d855a4). Nothing was tuned on the results.
- Pools are chosen by creation time only. Megafilter's liquidity, volume and transaction filters describe a pool today,
  so using them to pick the sample would be the bias being measured.
- A trade may enter only when the pool's own trailing 24 hour volume was at least $50,000 at that hour.
- Exits fill at the hourly close that crosses the target or stop, so a gap through a stop is taken in full. A pool that
  stops trading leaves the position stuck at its last print.
- One change was made after the first run, written as a dated amendment at the end of DESIGN.md: 155 bad candles (an
  hourly price a thousand times off both neighbours) are dropped, and medians are reported beside means. The first run is
  kept in results-raw.json.

## Run it

Python 3.10 or later, no packages to install.

    python3 test_backtest.py                      15 checks on hand-built candles, no key needed
    cp .env.example .env                          then put your Coingecko API key in it
    set -a; . ./.env; set +a
    python3 collect.py                            about 9,000 calls; every response is cached in data/
    python3 backtest.py                           the study; writes results.json
    python3 report.py                             writes docs/index.html
    python3 boneyard.py run rules/r2-dip-buy.json --cost 0.03

collect.py freezes the sample at its first run, so a second run reads its cache and spends nothing.

## Test your own rule

No key and no setup: open the report page, edit the rule in the box and press Run. A hosted runner answers from the same
7,911 pools in about 15 seconds, free for up to 30 runs an hour. It is also an API:

    curl -s -X POST https://62-238-12-15.sslip.io/boneyard/v1/run -H 'content-type: application/json' \
      -d '{"rule": {"entry": [{"min_age_hours": 24}, {"below_peak": 0.5}], "exit": {"take_profit": 0.3, "stop": -0.3}}}'

To run it on your own machine, write a rule as JSON and run it on the same pools. The conditions available are listed at the top of rules.py.

    {
      "name": "A fresh 6 hour high after a 30% drop in 24 hours",
      "entry": [{"min_age_hours": 48}, {"drop_hours": {"hours": 24, "pct": 0.3}}, {"breakout_hours": 6}],
      "exit": {"take_profit": 0.4, "stop": -0.2, "max_hours": 48}
    }

    python3 boneyard.py run my-rule.json

The output gives trades, mean, median and win rate for every pool and for today's survivors, and the interval on the gap.
The test suite checks that the three study rules written as JSON make exactly the trades the built-in rules make.

## How Coingecko API is used

Coingecko data is the whole sample. The onchain megafilter endpoint lists every Solana pool by creation hour, with today's
liquidity and volume used only to label survivors. The pool OHLCV endpoint (hourly, before_timestamp set to 1,000 hours
after creation) gives each pool's price and volume history, including pools that have since died, which Coingecko keeps.
Coingecko responses are not republished here; the repository holds the code and the results computed from them.

## How Solana is used

The sample is Solana's own DEX market: pools on Raydium, Meteora, Orca, PumpSwap and the other Solana venues Coingecko
indexes, read as onchain pool data. Every trade is priced from that pool's onchain trades.

Backtests can be paid for per run with Solana Pay, so a trading agent can buy one without an account. The runner issues a
quote with a one-time reference key; the agent's wallet sends the quoted SOL in a transfer that lists that key; the
runner finds the transfer on chain by the reference, checks it reached the recipient, and runs the rule. Each reference
pays for one run. Past the free hourly limit the runner answers 402 Payment Required with a quote attached. This build
runs on devnet at 0.001 SOL a run.

    cd agent && npm install
    node pay-and-run.mjs ../rules/r1-volume-breakout.json --keypair <your devnet keypair file>

The quote is also a standard Solana Pay transfer request URL (solana:<recipient>?amount=...&reference=...), which a
wallet app can open directly.

A paid run on devnet, 2026-12-09, through the hosted runner: the agent paid 0.001 SOL with reference
3U5x3sLxmvBHGxKduyK6XBpxBA4mzMbeRZ5NiygHZPgG and the runner returned the dip-buy result above (545 survivor trades,
median +38.3%; 9,281 trades on every pool, median -33.3%). The transaction is
[2G7r4uFd...LCajXN4r](https://explorer.solana.com/tx/2G7r4uFdiYSBs7g1BUiTzAdU8HzsjoXzotmXnh2pJ8wwfq2dSgK7etyrJu1JM44XpD5jj88LeC5iBKZXLCajXN4r?cluster=devnet).
Sending the same reference again is refused with 402: "this reference has already paid for a run".

## Built for Long Tail

Everything here was built from 2026-12-09, starting with DESIGN.md. Data by Coingecko API.

## Added after submission, 2026-12-10: pay on mainnet

Everything above is the version submitted to Long Tail, and the hosted runner still answers it exactly so (devnet, 0.001
SOL). Since 2026-12-10 the runner also takes real SOL on mainnet, 0.004 SOL a run, when a request names the cluster:

    node pay-and-run.mjs ../rules/r2-dip-buy.json --keypair <your mainnet keypair file> --cluster mainnet

The same request in HTTP is POST /v1/quote with {"cluster": "mainnet"}, then POST /v1/run with the rule, the cluster and
the quote's reference. The quote's url field is a Solana Pay transfer request a wallet app can open. Payments are kept on
disk, so a restart never loses one; a transaction pays for one run; a run that fails keeps its reference for a retry; a
paid reference stays usable for a week. test_payments.py checks this on a simulated chain, and test_mainnet_replay.py
checks the verifier against real mainnet transfers, read-only.
