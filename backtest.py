"""Run the rules in DESIGN.md on every pool and on today's survivors, and report the gap.

    python3 -I backtest.py [--data data] [--out results.json]

Reads data/pools.json and data/hour/<pool>.json written by collect.py. Writes results.json and prints a table.
"""
import argparse
import json
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
SURVIVOR_RESERVE = 50_000
SURVIVOR_VOLUME = 10_000
DEAD_RESERVE = 1_000
TRADABLE_24H_VOLUME = 50_000
LIFE_HOURS = 1000
COSTS = (0.0, 0.01, 0.03, 0.06)
HEADLINE_COST = 0.03
BOOT = 2000
SEED = 7


@dataclass
class Grid:
    close: list  # carried forward where an hour had no candle
    volume: list  # 0 where an hour had no candle
    traded: list  # True where a candle exists


SPIKE = 10  # amendment 2026-12-09: a close this many times off both traded neighbours, same side, is a bad print
CLEAN = True


def drop_bad_prints(rows):
    """Remove isolated candles whose close is SPIKE times above or below both neighbouring candles' closes."""
    if not CLEAN or len(rows) < 3:
        return rows, 0
    keep, dropped = [rows[0]], 0
    for k in range(1, len(rows) - 1):
        c, a, b = rows[k][4], rows[k - 1][4], rows[k + 1][4]
        if (c > SPIKE * a and c > SPIKE * b) or (c * SPIKE < a and c * SPIKE < b):
            dropped += 1
            continue
        keep.append(rows[k])
    keep.append(rows[-1])
    return keep, dropped


BAD_PRINTS = [0]


def grid_from(rows) -> Grid | None:
    """rows are Coingecko ohlcv_list entries [t, o, h, l, c, v], any order."""
    rows = sorted((r for r in rows if r and r[4] and r[4] > 0), key=lambda r: r[0])
    rows, n = drop_bad_prints(rows)
    BAD_PRINTS[0] += n
    if not rows:
        return None
    t0 = rows[0][0]
    by_hour = {int((r[0] - t0) // 3600): r for r in rows}
    n = min(max(by_hour) + 1, LIFE_HOURS)
    close, volume, traded, last = [], [], [], rows[0][4]
    for i in range(n):
        r = by_hour.get(i)
        if r:
            last = r[4]
        close.append(last)
        volume.append(float(r[5] or 0) if r else 0.0)
        traded.append(r is not None)
    return Grid(close, volume, traded)


def trailing_volume(g: Grid, i: int, hours: int = 24) -> float:
    return sum(g.volume[max(0, i - hours + 1): i + 1])


# Each rule: signal(grid, i) -> bool, and its exit (take profit or None, stop, max hours).
def r1_signal(g: Grid, i: int) -> bool:
    if i < 24:
        return False
    prev = g.close[i - 24:i]
    mean_vol = sum(g.volume[i - 24:i]) / 24
    return g.close[i] > max(prev) and mean_vol > 0 and g.volume[i] >= 3 * mean_vol


def r2_signal(g: Grid, i: int) -> bool:
    return i >= 24 and g.close[i] <= 0.5 * max(g.close[:i + 1])


def r3_signal(g: Grid, i: int) -> bool:
    return i == 6 and g.close[6] >= 2 * g.close[0]


RULES = {
    "R1 volume breakout": (r1_signal, 0.50, -0.25, 72),
    "R2 dip buy": (r2_signal, 0.30, -0.30, 72),
    "R3 early momentum": (r3_signal, None, -0.40, 72),
}


def run_rule(g: Grid, signal, tp, sl, max_h):
    """Trades as (gross return, stuck). Entry and exit only at hours with a real candle."""
    trades, i, n = [], 0, len(g.close)
    while i < n:
        if not (g.traded[i] and trailing_volume(g, i) >= TRADABLE_24H_VOLUME and signal(g, i)):
            i += 1
            continue
        entry, exit_i = g.close[i], None
        for j in range(i + 1, n):
            if not g.traded[j]:
                continue
            ret = g.close[j] / entry - 1
            if (tp is not None and ret >= tp) or ret <= sl or j - i >= max_h:
                exit_i = j
                break
        if exit_i is None:
            last = max((j for j in range(i + 1, n) if g.traded[j]), default=None)
            if last is None:  # nothing traded after entry: the position is stuck at the entry price's last print
                trades.append((g.close[i] / entry - 1, True))
                break
            trades.append((g.close[last] / entry - 1, True))
            break
        trades.append((g.close[exit_i] / entry - 1, False))
        i = exit_i + 1
    return trades


def load(data: Path):
    pools = json.loads((data / "pools.json").read_text())
    out = {}
    for addr, p in pools.items():
        f = data / "hour" / f"{addr}.json"
        if not f.exists():
            continue
        body = json.loads(f.read_text())
        rows = ((body.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        g = grid_from(rows)
        if g:
            out[addr] = (p, g)
    return out


def survivor(p) -> bool:
    return p["reserve_now"] >= SURVIVOR_RESERVE and p["volume_24h_now"] >= SURVIVOR_VOLUME


def dead(p) -> bool:
    return p["reserve_now"] < DEAD_RESERVE


def summarise(trades_by_pool: dict, pools: dict, cost: float):
    rets = [r - cost for ts in trades_by_pool.values() for r, _ in ts]
    if not rets:
        return {"trades": 0}
    on_dead = sum(len(ts) for a, ts in trades_by_pool.items() if dead(pools[a]))
    stuck = sum(1 for ts in trades_by_pool.values() for _, s in ts if s)
    return {
        "trades": len(rets), "pools": sum(1 for ts in trades_by_pool.values() if ts),
        "mean": statistics.fmean(rets), "median": statistics.median(rets),
        "win_rate": sum(1 for r in rets if r > 0) / len(rets),
        "share_on_dead_pools": on_dead / len(rets), "stuck": stuck,
    }


def boot_gap(trades_by_pool: dict, pools: dict, cost: float):
    """Paired bootstrap over pools of mean(survivors) - mean(all), and of each mean."""
    rng = random.Random(SEED)
    addrs = [a for a, ts in trades_by_pool.items() if ts]
    gaps, alls, survs, mgaps = [], [], [], []
    for _ in range(BOOT):
        pick = [rng.choice(addrs) for _ in addrs]
        a = [r - cost for x in pick for r, _ in trades_by_pool[x]]
        s = [r - cost for x in pick if survivor(pools[x]) for r, _ in trades_by_pool[x]]
        if a and s:
            alls.append(statistics.fmean(a))
            survs.append(statistics.fmean(s))
            gaps.append(survs[-1] - alls[-1])
            mgaps.append(statistics.median(s) - statistics.median(a))

    def ci(v):
        v = sorted(v)
        return [v[int(0.025 * len(v))], v[int(0.975 * len(v)) - 1]] if v else None
    return {"gap_ci": ci(gaps), "all_ci": ci(alls), "survivor_ci": ci(survs), "median_gap_ci": ci(mgaps)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--out", default=str(HERE / "results.json"))
    ap.add_argument("--raw", action="store_true", help="the pre-registered run: keep bad prints")
    args = ap.parse_args()
    global CLEAN
    CLEAN = not args.raw
    loaded = load(Path(args.data))
    pools = {a: p for a, (p, _) in loaded.items()}
    n_surv = sum(1 for p in pools.values() if survivor(p))
    n_dead = sum(1 for p in pools.values() if dead(p))
    result = {"pools": len(pools), "survivors": n_surv, "dead": n_dead, "bad_prints_dropped": BAD_PRINTS[0],
              "cleaned": CLEAN, "rules": {}}
    print(f"bad prints dropped: {BAD_PRINTS[0]} (cleaning {'on' if CLEAN else 'off, pre-registered run'})")
    print(f"{len(pools)} pools with candles: {n_surv} survivors today, {n_dead} dead (reserve under ${DEAD_RESERVE:,})")
    for name, (sig, tp, sl, mh) in RULES.items():
        by_pool = {a: run_rule(g, sig, tp, sl, mh) for a, (_, g) in loaded.items()}
        surv = {a: ts for a, ts in by_pool.items() if survivor(pools[a])}
        r = {"exit": {"take_profit": tp, "stop": sl, "max_hours": mh}, "by_cost": {}}
        for c in COSTS:
            r["by_cost"][f"{c:.0%}"] = {"all": summarise(by_pool, pools, c), "survivors": summarise(surv, pools, c)}
        r["headline"] = {"cost": HEADLINE_COST, **boot_gap(by_pool, pools, HEADLINE_COST)}
        g = r["headline"]["gap_ci"]
        r["finding"] = bool(g and (g[0] > 0 or g[1] < 0))
        mg = r["headline"]["median_gap_ci"]
        r["median_finding"] = bool(mg and (mg[0] > 0 or mg[1] < 0))
        result["rules"][name] = r
        a, s = r["by_cost"]["3%"]["all"], r["by_cost"]["3%"]["survivors"]
        if a.get("trades") and s.get("trades"):
            print(f"{name}: all {a['trades']} trades mean {a['mean']:+.1%} median {a['median']:+.1%} | survivors "
                  f"{s['trades']} mean {s['mean']:+.1%} median {s['median']:+.1%} | mean gap CI {g[0]:+.1%} to "
                  f"{g[1]:+.1%} | median gap CI {mg[0]:+.1%} to {mg[1]:+.1%}")
        else:
            print(f"{name}: all {a.get('trades', 0)} trades, survivors {s.get('trades', 0)} trades")
    Path(args.out).write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
