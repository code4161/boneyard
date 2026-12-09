"""Render results.json as docs/index.html: the headline, one chart and the full table. No Coingecko response is copied.

    python3 report.py [--results results.json] [--out docs/index.html]
"""
import argparse
import html
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERIES = [("all", "Every pool that existed", "--s1"), ("survivors", "Only pools alive today", "--s2")]
COSTS = ["0%", "1%", "3%", "6%"]


def pct(v, signed=True):
    return f"{v:+.1%}" if signed else f"{v:.0%}"


def chart(res) -> str:
    """Median net return per trade at a 3% round-trip cost, the two universes side by side for each rule."""
    rules = list(res["rules"].items())
    few = lambda st: st.get("trades", 0) < 30
    vals = [r["by_cost"]["3%"][k]["median"] for _, r in rules for k, _, _ in SERIES
            if r["by_cost"]["3%"][k].get("trades") and not few(r["by_cost"]["3%"][k])]
    lo, hi = min(vals + [0.0]), max(vals + [0.0])
    span = (hi - lo) or 1.0
    lo, hi = lo - 0.18 * span, hi + 0.18 * span
    W, left, right, row, bar, gap = 760, 190, 30, 86, 22, 4
    H = 40 + row * len(rules)
    x = lambda v: left + (v - lo) / (hi - lo) * (W - left - right)
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-labelledby="ct"><title id="ct">Median net return per trade at a '
           f'3% round-trip cost, every pool against only pools alive today</title>']
    out.append(f'<line x1="{x(0):.1f}" x2="{x(0):.1f}" y1="20" y2="{H - 10}" class="zero"/>')
    out.append(f'<text x="{x(0):.1f}" y="14" class="axis" text-anchor="middle">0%</text>')
    for i, (name, r) in enumerate(rules):
        y0 = 30 + i * row
        out.append(f'<text x="0" y="{y0 + bar + 2}" class="rule">{html.escape(name)}</text>')
        for j, (key, label, var) in enumerate(SERIES):
            st = r["by_cost"]["3%"][key]
            y = y0 + j * (bar + gap)
            if not st.get("trades") or few(st):
                out.append(f'<text x="{x(0) + 6:.1f}" y="{y + 16}" class="val">{st.get("trades", 0)} trades: too few</text>')
                continue
            m = st["median"]
            a, b = sorted((x(0), x(m)))
            tip = f"{name}, {label.lower()}: median {pct(m)} per trade, mean {pct(st['mean'])}, {st['trades']:,} trades"
            out.append(f'<g class="mark"><title>{html.escape(tip)}</title>'
                       f'<rect x="{a:.1f}" y="{y}" width="{max(b - a, 1):.1f}" height="{bar}" rx="4" fill="var({var})"/>')
            tx, anchor = (b + 6, "start") if m >= 0 else (a - 6, "end")
            out.append(f'<text x="{tx:.1f}" y="{y + 16}" class="val" text-anchor="{anchor}">{pct(m)}</text></g>')
    out.append("</svg>")
    return "".join(out)


def table(res) -> str:
    rows = []
    for name, r in res["rules"].items():
        for c in COSTS:
            for key, label, _ in SERIES:
                s = r["by_cost"][c][key]
                if not s.get("trades"):
                    rows.append(f"<tr><td>{html.escape(name)}</td><td>{c}</td><td>{label}</td><td colspan=6>no trades</td></tr>")
                    continue
                rows.append(
                    f"<tr><td>{html.escape(name)}</td><td>{c}</td><td>{label}</td><td>{s['trades']:,}</td>"
                    f"<td>{s['pools']:,}</td><td>{pct(s['mean'])}</td><td>{pct(s['median'])}</td>"
                    f"<td>{pct(s['win_rate'], False)}</td><td>{pct(s['share_on_dead_pools'], False)}</td></tr>")
    head = ("<tr><th>Rule</th><th>Round-trip cost</th><th>Universe</th><th>Trades</th><th>Pools</th><th>Mean</th>"
            "<th>Median</th><th>Win rate</th><th>Trades on pools now dead</th></tr>")
    return f"<table>{head}{''.join(rows)}</table>"


MIN_TRADES = 30  # fewer survivor trades than this cannot carry a verdict either way


def headline(res, raw=None) -> str:
    lines = []
    for name, r in res["rules"].items():
        a, s, h = r["by_cost"]["3%"]["all"], r["by_cost"]["3%"]["survivors"], r["headline"]
        if not (a.get("trades") and s.get("trades")):
            continue
        if s["trades"] < MIN_TRADES:
            lines.append(f"<li><b>{html.escape(name)}</b>: only {s['trades']} trades on today's survivors, too few to "
                         f"compare. On every pool it averaged {pct(a['mean'])} a trade (median {pct(a['median'])}).</li>")
            continue
        m0, m1 = h["median_gap_ci"]
        g0, g1 = h["gap_ci"]
        real = r["finding"] or r["median_finding"]
        lines.append(
            f"<li><b>{html.escape(name)}</b>: the median trade returned {pct(s['median'])} on today's survivors and "
            f"{pct(a['median'])} on every pool that existed (gap {pct(s['median'] - a['median'])}, 95% interval "
            f"{pct(m0)} to {pct(m1)}). Means: {pct(s['mean'])} against {pct(a['mean'])} (interval on the gap {pct(g0)} "
            f"to {pct(g1)}). {'The survivor-only backtest overstates this rule.' if real else 'No gap we can tell from noise.'}</li>")
    note = ""
    if raw:
        r2 = raw["rules"].get("R2 dip buy", {}).get("by_cost", {}).get("3%", {}).get("all", {})
        if r2.get("trades"):
            note = (f"<p class='muted'>The run exactly as pre-registered, before bad prints were dropped, read a dip-buy mean "
                    f"of {pct(r2['mean'])} on every pool, carried by one broken candle worth +101,133%. Its medians match "
                    f"the cleaned run. Both runs are in the repository.</p>")
    return "<ul>" + "".join(lines) + "</ul>" + note


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Boneyard: Solana DEX rules tested on every pool, including the dead ones</title>
<style>
:root{--surface:#ffffff;--text:#191919;--muted:#666666;--grid:#e5e5e5;--s1:#257de0;--s2:#f47230}
@media (prefers-color-scheme:dark){:root{--surface:#191919;--text:#efefef;--muted:#9c9c9c;--grid:#383838;--s1:#338ced;--s2:#e76624}}
body{margin:0;background:var(--surface);color:var(--text);font:16px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif}
main{max-width:820px;margin:0 auto;padding:32px 20px}
h1{font-size:28px;margin:0 0 8px} h2{font-size:19px;margin:32px 0 8px} p,li{color:var(--text)} .muted{color:var(--muted)}
svg{width:100%;height:auto} .zero{stroke:var(--muted);stroke-width:1} .ci{stroke:var(--text);stroke-width:2}
.axis,.val{fill:var(--muted);font-size:13px} .rule{fill:var(--text);font-size:14px;font-weight:600}
.legend{display:flex;gap:20px;font-size:14px;color:var(--muted)} .key{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}
table{border-collapse:collapse;font-size:13px;width:100%} th,td{border-bottom:1px solid var(--grid);padding:5px 6px;text-align:right}
th:nth-child(-n+3),td:nth-child(-n+3){text-align:left} a{color:var(--s1)}
textarea{width:100%;box-sizing:border-box;font:13px/1.4 ui-monospace,Menlo,monospace;background:var(--surface);color:var(--text);border:1px solid var(--grid);border-radius:6px;padding:8px}
button,select{font:inherit;padding:6px 12px;border-radius:6px;border:1px solid var(--grid);background:var(--surface);color:var(--text);cursor:pointer}
#out td:first-child,#out th:first-child{text-align:left} #out td,#out th{text-align:right}
</style></head><body><main>
<h1>Boneyard</h1>
<p>Most Solana DEX backtests run on the pools a screener shows today. Those pools survived. Boneyard runs the same rule on
every pool that existed at the time, including the ones that died, and shows how far the result moves.</p>
<p class="muted">{sample}</p>
<h2>What changes when the dead pools are counted</h2>
{headline}
<h2>Median net return per trade, 3% round-trip cost</h2>
<div class="legend"><span><span class="key" style="background:var(--s1)"></span>Every pool that existed</span>
<span><span class="key" style="background:var(--s2)"></span>Only pools alive today</span><span>Hover a bar for its mean and trade count</span></div>
{chart}
<h2>Every number, at every cost</h2>
{table}
<h2>Test your own rule</h2>
<p>Edit the rule and run it on the same pools. The conditions you can use are listed at the top of
<a href="https://github.com/code4161/boneyard/blob/main/rules.py">rules.py</a>. A run takes about 15 seconds.</p>
<textarea id="rule" rows="7" spellcheck="false">{rule}</textarea>
<p><label>Round-trip cost <select id="cost"><option value="0.01">1%</option><option value="0.03" selected>3%</option>
<option value="0.06">6%</option></select></label> <button id="run">Run on every pool</button></p>
<div id="out" aria-live="polite"></div>
<h2>How it was measured</h2>
<p>The rules, universes, costs and the bar for calling a gap real were written down and committed before any data was
collected: <a href="https://github.com/code4161/boneyard/blob/main/DESIGN.md">DESIGN.md</a>. Pools are picked by creation
time only, a trade is allowed only when the pool's own trailing 24 hour volume was at least $50,000 at that hour, exits fill
at the hourly close that crosses the take profit or stop (a gap through a stop is taken in full), and a pool that stops trading leaves the position stuck.
Intervals come from 2,000 bootstrap resamples of pools.</p>
<p class="muted">Data by <a href="https://www.coingecko.com/en/api">Coingecko API</a>. Coingecko's responses are not
republished here; this page shows only results computed from them.</p>
</main>
<script>
const RUNNER = "https://62-238-12-15.sslip.io/boneyard/v1/run";
const pct = (v) => (v >= 0 ? "+" : "") + (100 * v).toFixed(1) + "%";
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
document.getElementById("run").onclick = async () => {
  const out = document.getElementById("out"), btn = document.getElementById("run");
  let rule;
  try { rule = JSON.parse(document.getElementById("rule").value); }
  catch (e) { out.innerHTML = "<p>The rule is not valid JSON: " + esc(e.message) + "</p>"; return; }
  btn.disabled = true; out.innerHTML = "<p class='muted'>Running on 3,912 tradable pools...</p>";
  try {
    const r = await fetch(RUNNER, {method: "POST", headers: {"content-type": "application/json"},
      body: JSON.stringify({rule, cost: Number(document.getElementById("cost").value)})});
    const d = await r.json();
    if (!r.ok) { out.innerHTML = "<p>" + esc(d.error || "The runner refused the rule.") + "</p>"; return; }
    const row = (label, x) => x.trades ? `<tr><td>${label}</td><td>${x.trades.toLocaleString()}</td><td>${pct(x.mean)}</td>
      <td>${pct(x.median)}</td><td>${Math.round(100 * x.win_rate)}%</td></tr>` : `<tr><td>${label}</td><td colspan=4>no trades</td></tr>`;
    let verdict = "";
    if (d.gap && d.gap.median_gap_ci) {
      const [lo, hi] = d.gap.median_gap_ci;
      verdict = lo > 0 ? "A test on today's survivors overstates this rule." : hi < 0 ?
        "A test on today's survivors understates this rule." : "No gap we can tell from noise.";
      verdict = `<p><b>${verdict}</b> Gap in the median trade, survivors minus every pool: 95% interval ${pct(lo)} to ${pct(hi)}.</p>`;
    }
    out.innerHTML = `<table><tr><th>Universe</th><th>Trades</th><th>Mean</th><th>Median</th><th>Win rate</th></tr>
      ${row("Every pool that existed", d.every_pool)}${row("Only pools alive today", d.survivors)}</table>${verdict}`;
  } catch (e) { out.innerHTML = "<p>The runner did not answer. Try again in a minute.</p>"; }
  finally { btn.disabled = false; }
};
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(HERE / "results.json"))
    ap.add_argument("--out", default=str(HERE / "docs" / "index.html"))
    a = ap.parse_args()
    res = json.loads(Path(a.results).read_text())
    rawp = Path(a.results).with_name("results-raw.json")
    raw = json.loads(rawp.read_text()) if rawp.exists() else None
    sample = (f"Sample: {res['pools']:,} Solana pools created 45 to 74 days before the freeze. {res['survivors']:,} of them "
              f"pass a screener today; {res['dead']:,} have under $1,000 of liquidity left. "
              f"{res.get('bad_prints_dropped', 0)} bad candles dropped (see the amendment in DESIGN.md).")
    rule = html.escape((HERE / "rules" / "r2-dip-buy.json").read_text().strip())
    page = (PAGE.replace("{rule}", rule).replace("{sample}", sample).replace("{headline}", headline(res, raw)).replace("{chart}", chart(res))
            .replace("{table}", table(res)))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    print(out)


if __name__ == "__main__":
    main()
