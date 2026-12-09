"""Behaviour the design promises, checked on hand-built candles.  python3 -I test_backtest.py"""
from pathlib import Path

import backtest as bt

H = 3600


def rows(closes, vol=10_000.0, gaps=()):
    """Hourly candles [t, o, h, l, c, v]; hours listed in gaps have no candle."""
    return [[i * H, c, c, c, c, vol] for i, c in enumerate(closes) if i not in gaps]


def check(name, cond):
    print(("ok  " if cond else "FAIL") + " " + name)
    assert cond, name


def main():
    # Grid: a missing hour carries the last close, has zero volume and cannot trade.
    g = bt.grid_from(rows([1, 2, 3, 4], gaps=(2,)))
    check("missing hour carries the close", g.close == [1, 2, 2, 4] and g.traded == [True, True, False, True])
    check("missing hour has no volume", g.volume[2] == 0)

    # Dip buy: entry at hour 24 (half the peak), then a gap straight through the -30% stop.
    closes = [10] * 20 + [10, 9, 8, 6, 5, 5, 2, 2, 2]
    g = bt.grid_from(rows(closes, vol=5_000))
    sig, tp, sl, mh = bt.RULES["R2 dip buy"]
    t = bt.run_rule(g, sig, tp, sl, mh)
    check("gap through a stop is taken at the close, not the stop", round(t[0][0], 2) == -0.6 and not t[0][1])

    # The same path with too little volume never trades.
    g = bt.grid_from(rows(closes, vol=1_000))
    check("liquidity gate blocks entry", bt.run_rule(g, sig, tp, sl, mh) == [])

    # A pool that stops trading after entry: the position is stuck at its last print.
    closes = [10] * 24 + [5, 4] + [4] * 10
    g = bt.grid_from(rows(closes, vol=5_000, gaps=tuple(range(26, 36))))
    t = bt.run_rule(g, sig, tp, sl, mh)
    check("no exit fill means stuck", t and t[-1][1] is True)

    # Early momentum fires only at hour 6 and holds to hour 72 without a take profit.
    closes = [1, 1.2, 1.5, 1.8, 2, 2.2, 2.5] + [2.6] * 70
    g = bt.grid_from(rows(closes, vol=10_000))
    sig, tp, sl, mh = bt.RULES["R3 early momentum"]
    t = bt.run_rule(g, sig, tp, sl, mh)
    check("R3 fires once at hour 6 and exits at hour 72", len(t) == 1 and round(t[0][0], 2) == round(2.6 / 2.5 - 1, 2))

    # Survivor and dead definitions follow DESIGN.md.
    check("survivor needs both liquidity and volume today",
          bt.survivor({"reserve_now": 60_000, "volume_24h_now": 20_000})
          and not bt.survivor({"reserve_now": 60_000, "volume_24h_now": 5_000}))
    check("dead is reserve under $1,000", bt.dead({"reserve_now": 999}) and not bt.dead({"reserve_now": 1_000}))
    # A one-hour print a thousand times below both neighbours is dropped; a real crash that stays down is kept.
    g = bt.grid_from(rows([1438, 1443, 1.439, 1457, 1461]))
    check("isolated bad print is dropped", min(g.close) > 1000)
    g = bt.grid_from(rows([1438, 1443, 1.4, 1.3, 1.2]))
    check("a crash that stays down is kept", min(g.close) < 2)
    # The JSON rule files make exactly the trades the built-in study rules make, on 300 random price paths.
    import random
    import rules
    rng = random.Random(3)
    files = {"R1 volume breakout": "rules/r1-volume-breakout.json", "R2 dip buy": "rules/r2-dip-buy.json",
             "R3 early momentum": "rules/r3-early-momentum.json"}
    same, traded = True, 0
    for k in range(300):
        c, path = 1.0, []
        for _ in range(rng.randint(40, 300)):
            c *= max(0.05, 1 + rng.gauss(0, 0.25))
            path.append(c)
        g = bt.grid_from([[i * H, v, v, v, v, rng.choice([0, 500, 5_000, 40_000])] for i, v in enumerate(path)])
        for name, f in files.items():
            built = bt.run_rule(g, *bt.RULES[name])
            _, sig, tp, sl, mh = rules.load(Path(__file__).resolve().parent / f)
            same &= built == bt.run_rule(g, sig, tp, sl, mh)
            traded += len(built)
    check(f"JSON rules match the study rules trade for trade ({traded} trades)", same and traded > 100)
    for bad in ({"entry": []}, {"entry": [{"nope": 1}]}, {"entry": [{"below_peak": 0.5}], "exit": {"stop": 0.2}}):
        try:
            rules.compile_rule(bad)
            ok = False
        except ValueError:
            ok = True
        check(f"bad rule refused: {bad}", ok)
    print("all checks passed")


if __name__ == "__main__":
    main()
