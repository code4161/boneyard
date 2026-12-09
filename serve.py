"""The hosted rule runner: POST a rule, get the same answer boneyard.py run gives.

    python3 serve.py build [--data data] [--out store.json.gz]     on the machine holding data/: keep only pools that
                                                                    can ever trade (24 h volume reaches $50,000)
    python3 serve.py serve --store store.json.gz [--port 8077]      answer POST /v1/run and GET /health

One run at a time, at most RUNS_PER_HOUR per client address, rules up to 4 KB. The store holds prices computed from
Coingecko data and stays on the server; responses carry only results.
"""
import argparse
import gzip
import json
import threading
import time
from array import array
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import backtest as bt
import rules

RUNS_PER_HOUR = 30
MAX_BODY = 4096


def build(data: Path, out: Path):
    loaded = bt.load(data)
    keep, n_surv, n_dead = {}, 0, 0
    for addr, (p, g) in loaded.items():
        n_surv += bt.survivor(p)
        n_dead += bt.dead(p)
        if any(bt.trailing_volume(g, i) >= bt.TRADABLE_24H_VOLUME for i in range(len(g.close))):
            keep[addr] = {"s": bt.survivor(p), "d": bt.dead(p), "c": g.close, "v": [round(x, 2) for x in g.volume],
                          "t": "".join("1" if x else "0" for x in g.traded)}
    store = {"pools": len(loaded), "survivors": n_surv, "dead": n_dead, "bad_prints_dropped": bt.BAD_PRINTS[0],
             "tradable": keep}
    with gzip.open(out, "wt") as f:
        json.dump(store, f)
    print(f"{out}: {len(keep):,} of {len(loaded):,} pools can trade; {out.stat().st_size / 1e6:.1f} MB")


class Store:
    def __init__(self, path: Path):
        with gzip.open(path, "rt") as f:
            raw = json.load(f)
        self.meta = {k: raw[k] for k in ("pools", "survivors", "dead", "bad_prints_dropped")}
        self.grids, self.flags = {}, {}
        for addr, p in raw["tradable"].items():
            self.grids[addr] = bt.Grid(array("d", p["c"]), array("d", p["v"]), bytes(ch == "1" for ch in p["t"]))
            self.flags[addr] = {"reserve_now": 60_000 if p["s"] else (0 if p["d"] else 10_000),
                                "volume_24h_now": 20_000 if p["s"] else 0}

    def run(self, spec: dict, cost: float) -> dict:
        name, sig, tp, sl, mh = rules.compile_rule(spec)
        by_pool = {a: bt.run_rule(g, sig, tp, sl, mh) for a, g in self.grids.items()}
        surv = {a: t for a, t in by_pool.items() if bt.survivor(self.flags[a])}
        out = {"rule": name, "exit": {"take_profit": tp, "stop": sl, "max_hours": mh}, "cost": cost, "sample": self.meta,
               "every_pool": bt.summarise(by_pool, self.flags, cost), "survivors": bt.summarise(surv, self.flags, cost)}
        if out["every_pool"].get("trades") and out["survivors"].get("trades"):
            out["gap"] = bt.boot_gap(by_pool, self.flags, cost)
        return out


def serve(store_path: Path, port: int):
    store = Store(store_path)
    lock = threading.Lock()
    seen = defaultdict(deque)

    class H(BaseHTTPRequestHandler):
        def _send(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("access-control-allow-origin", "*")
            self.send_header("access-control-allow-headers", "content-type")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self._send(204, {})

        def do_GET(self):
            if self.path == "/health":
                return self._send(200, {"ok": True, **store.meta, "tradable_pools": len(store.grids)})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/v1/run":
                return self._send(404, {"error": "not found"})
            who = self.headers.get("x-forwarded-for", self.client_address[0]).split(",")[0].strip()
            q, now = seen[who], time.time()
            while q and now - q[0] > 3600:
                q.popleft()
            if len(q) >= RUNS_PER_HOUR:
                return self._send(429, {"error": f"limit is {RUNS_PER_HOUR} runs an hour; try again later"})
            n = int(self.headers.get("content-length") or 0)
            if n <= 0 or n > MAX_BODY:
                return self._send(413, {"error": f"send a rule of at most {MAX_BODY} bytes"})
            try:
                body = json.loads(self.rfile.read(n))
                cost = float(body.get("cost", 0.03))
                if not 0 <= cost <= 0.5:
                    raise ValueError("cost is a fraction between 0 and 0.5")
                q.append(now)
                with lock:
                    res = store.run(body["rule"], cost)
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
                return self._send(400, {"error": str(e)})
            self._send(200, res)

        def log_message(self, fmt, *args):  # the path and status only; no client address is logged
            pass

    print(f"serving {len(store.grids):,} tradable pools on 127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data", default=str(Path(__file__).resolve().parent / "data"))
    b.add_argument("--out", default=str(Path(__file__).resolve().parent / "data" / "store.json.gz"))
    s = sub.add_parser("serve")
    s.add_argument("--store", required=True)
    s.add_argument("--port", type=int, default=8077)
    a = ap.parse_args()
    if a.cmd == "build":
        build(Path(a.data), Path(a.out))
    else:
        serve(Path(a.store), a.port)


if __name__ == "__main__":
    main()
