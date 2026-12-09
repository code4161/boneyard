"""A trading rule written as JSON, run by the same engine as the study.

A rule enters at an hourly close when every condition in "entry" holds (and the pool's own trailing 24 hour volume is at
least $50,000), and exits at the first hourly close that reaches "take_profit" or "stop", or after "max_hours".

    {
      "name": "My dip buy",
      "entry": [{"min_age_hours": 24}, {"below_peak": 0.5}],
      "exit": {"take_profit": 0.30, "stop": -0.30, "max_hours": 72}
    }

Entry conditions (all must hold at hour i):
    min_age_hours N         the pool is at least N hours old
    at_age_hour N           only at hour N of the pool's life
    breakout_hours N        the close is above every close of the previous N hours
    volume_spike {hours, x} the hour's volume is at least x times the mean of the previous `hours` hours
    below_peak f            the close is at or below f times the highest close so far
    above_peak f            the close is at or above f times the highest close so far
    up_from_first x         the close is at least x times the pool's first close
    down_from_first x       the close is at or below x times the pool's first close
    rise_hours {hours, pct} the close is at least pct above the close `hours` hours earlier
    drop_hours {hours, pct} the close is at least pct below the close `hours` hours earlier
"""
import json
from pathlib import Path

from backtest import Grid


def _cond(kind, arg):
    if kind == "min_age_hours":
        return lambda g, i: i >= int(arg)
    if kind == "at_age_hour":
        return lambda g, i: i == int(arg)
    if kind == "breakout_hours":
        n = int(arg)
        return lambda g, i: i >= n and g.close[i] > max(g.close[i - n:i])
    if kind == "volume_spike":
        n, x = int(arg["hours"]), float(arg["x"])

        def f(g, i):
            if i < n:
                return False
            mean = sum(g.volume[i - n:i]) / n
            return mean > 0 and g.volume[i] >= x * mean
        return f
    if kind == "below_peak":
        return lambda g, i: g.close[i] <= float(arg) * max(g.close[:i + 1])
    if kind == "above_peak":
        return lambda g, i: g.close[i] >= float(arg) * max(g.close[:i + 1])
    if kind == "up_from_first":
        return lambda g, i: g.close[i] >= float(arg) * g.close[0]
    if kind == "down_from_first":
        return lambda g, i: g.close[i] <= float(arg) * g.close[0]
    if kind == "rise_hours":
        n, p = int(arg["hours"]), float(arg["pct"])
        return lambda g, i: i >= n and g.close[i] >= (1 + p) * g.close[i - n]
    if kind == "drop_hours":
        n, p = int(arg["hours"]), float(arg["pct"])
        return lambda g, i: i >= n and g.close[i] <= (1 - p) * g.close[i - n]
    raise ValueError(f"unknown entry condition {kind!r}; see the list at the top of rules.py")


def compile_rule(spec: dict):
    """Returns (name, signal, take_profit, stop, max_hours), the shape backtest.RULES uses."""
    conds = []
    for c in spec.get("entry") or []:
        if len(c) != 1:
            raise ValueError(f"each entry condition has exactly one key, got {c}")
        (kind, arg), = c.items()
        conds.append(_cond(kind, arg))
    if not conds:
        raise ValueError("a rule needs at least one entry condition")
    ex = spec.get("exit") or {}
    tp = ex.get("take_profit")
    stop = float(ex.get("stop", -1.0))
    if stop >= 0:
        raise ValueError("stop is a loss, so it must be below 0 (for example -0.25)")
    if tp is not None and float(tp) <= 0:
        raise ValueError("take_profit must be above 0")
    mh = int(ex.get("max_hours", 72))

    def signal(g: Grid, i: int) -> bool:
        return all(c(g, i) for c in conds)
    return spec.get("name", "custom rule"), signal, (float(tp) if tp is not None else None), stop, mh


def load(path) -> tuple:
    return compile_rule(json.loads(Path(path).read_text()))
