# Demo video narration

Read by the macOS Aman (English, India) voice, with the narration burned in as captions. Each line plays over the screen
named before it: the report page, a live run on the hosted runner, a paid run on devnet and its transaction on the
Solana explorer. docs/make_demo.py captures those screens and cuts the video.

**Boneyard.** Most backtests of Solana DEX trading rules run on the pools a screener shows today. Those pools survived.
Boneyard runs the same rule on every pool that existed at the time, including the ones that died, and shows how far the
answer moves.

**Who it is for.** A trader or a fund deciding whether to put money behind a rule needs to know what it did on the pools
they would really have bought, not only on the winners. Boneyard picks 7,911 Solana pools by creation time alone, from
Coingecko onchain data, and charges three percent a round trip.

**The result.** The dip buy, buying at half the peak, looks like a winner on today's pools: the median trade makes 38
percent and wins seven times in ten. On every pool that existed, the median trade loses 33 percent. The gap's 95 percent
interval is 27 to 84 points. The breakout rule loses either way. The rules and the bar were committed before any data
was collected. One broken candle was found and dropped in a dated amendment, with the first run kept beside it.

**Test your own rule.** Any rule written as JSON runs on the same pools from the report page, in about fifteen seconds,
with no key. This one buys a fresh six hour high after a thirty percent drop. On today's survivors the median trade makes
eleven percent. On every pool it loses twenty five.

**An agent pays per run.** Past the free limit, a run costs a Solana Pay transfer. The agent asks for a quote, sends
0.001 SOL with a one-time reference key, and the runner finds that transfer on chain, checks it reached the recipient,
and runs the rule. This is a real paid run on devnet.

**Checked on chain.** Here is that transaction on the Solana explorer. The same reference sent twice is refused, and a
broken rule is rejected before any payment is spent.

**Run it yourself.** The repository has the study, the tests, the runner and the agent client. One command reproduces
every number from Coingecko pool history.
