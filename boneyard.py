"""Run your own trading rule on every pool, including the dead ones, and see how far a survivors-only test misleads.

    python3 boneyard.py run rules/r2-dip-buy.json [--cost 0.03] [--data data]

The rule format is described at the top of rules.py. Data comes from collect.py (your own Coingecko key).
"""
import argparse
import statistics
from pathlib import Path

import backtest as bt
import rules


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("rule")
    r.add_argument("--cost", type=float, default=0.03, help="round-trip cost as a fraction (fees and slippage)")
    r.add_argument("--data", default=str(Path(__file__).resolve().parent / "data"))
    a = ap.parse_args()
    name, sig, tp, sl, mh = rules.load(a.rule)
    loaded = bt.load(Path(a.data))
    pools = {k: p for k, (p, _) in loaded.items()}
    by_pool = {k: bt.run_rule(g, sig, tp, sl, mh) for k, (_, g) in loaded.items()}
    surv = {k: t for k, t in by_pool.items() if bt.survivor(pools[k])}
    print(f"{name}: take profit {tp}, stop {sl}, max {mh} h, round-trip cost {a.cost:.1%}")
    print(f"{len(pools):,} pools, {sum(map(bt.survivor, pools.values())):,} of them alive on a screener today")
    for label, d in (("every pool that existed", by_pool), ("only pools alive today", surv)):
        s = bt.summarise(d, pools, a.cost)
        if not s.get("trades"):
            print(f"  {label}: no trades")
            continue
        print(f"  {label:24} {s['trades']:6,} trades  mean {s['mean']:+.1%}  median {s['median']:+.1%}  "
              f"win {s['win_rate']:.0%}  stuck {s['stuck']}")
    h = bt.boot_gap(by_pool, pools, a.cost)
    if h.get("median_gap_ci"):
        lo, hi = h["median_gap_ci"]
        verdict = "a survivors-only backtest overstates this rule" if lo > 0 else (
            "a survivors-only backtest understates this rule" if hi < 0 else "no gap we can tell from noise")
        print(f"  median gap, survivors minus all: 95% interval {lo:+.1%} to {hi:+.1%}: {verdict}")


if __name__ == "__main__":
    main()
