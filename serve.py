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
import os
import threading
import urllib.request
import time
from array import array
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import backtest as bt
import rules

RUNS_PER_HOUR = 30
MAX_BODY = 4096

# Pay per run with Solana Pay: a quote carries a one-time reference key; the payer's transfer lists that key, and the
# server finds the transfer by it on chain. Devnet is the default cluster (test money, as submitted to Long Tail); mainnet
# is offered beside it only when its recipient is configured, and a client picks it with "cluster": "mainnet".
CLUSTERS = {
    "devnet": {"rpc": os.environ.get("BONEYARD_RPC", "https://api.devnet.solana.com"),
               "to": os.environ.get("BONEYARD_RECIPIENT", ""),
               "lamports": int(os.environ.get("BONEYARD_LAMPORTS", "1000000"))},  # 0.001 SOL
    "mainnet": {"rpc": os.environ.get("BONEYARD_MAINNET_RPC", "https://api.mainnet-beta.solana.com"),
                "to": os.environ.get("BONEYARD_MAINNET_RECIPIENT", ""),
                "lamports": int(os.environ.get("BONEYARD_MAINNET_LAMPORTS", "4000000"))},  # 0.004 SOL
}
QUOTE_TTL = 3600            # pay within an hour of the quote
KEEP_QUOTES = 7 * 86400     # a paid quote can still be run for a week, so a late request never loses a payment
MAX_OPEN_QUOTES = 5000      # per cluster; more open quotes than this and new ones are refused
QUOTES_PER_HOUR = 60        # per client address
STATE_DIR = Path(os.environ.get("BONEYARD_STATE", Path(__file__).resolve().parent / "state"))
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58(data: bytes) -> str:
    n, out = int.from_bytes(data, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "1" * (len(data) - len(data.lstrip(b"\0"))) + out


def rpc(url, method, params):
    req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        body = json.load(r)
    if "error" in body:
        raise RuntimeError(body["error"].get("message", "rpc error"))
    return body["result"]


class Payments:
    """Quotes and the signatures that paid them, kept on disk so a restart never loses a payment.

    A quote is open until a confirmed transfer that lists its reference pays the recipient at least the quoted lamports.
    claim() then holds it for one run; done() spends it; release() returns it after a failed run so the payer can retry.
    Each transaction signature pays for one reference only. Every payment found is appended to receipts.jsonl.
    """

    def __init__(self, cluster: str, cfg: dict, state_dir: Path):
        self.cluster, self.rpc_url, self.to, self.lamports = cluster, cfg["rpc"], cfg["to"], cfg["lamports"]
        self.dir = state_dir
        self.path = state_dir / f"payments-{cluster}.json"
        self.receipts = state_dir / "receipts.jsonl"
        self.lock = threading.Lock()
        self.quotes, self.sigs = {}, {}  # ref -> {"t", "state": open|held|spent, "sig"}; sig -> ref
        if self.path.exists():
            raw = json.loads(self.path.read_text())
            self.quotes, self.sigs = raw["quotes"], raw["sigs"]
            for q in self.quotes.values():  # a run interrupted by a restart is paid and not yet delivered
                if q["state"] == "held":
                    q["state"] = "paid"

    def _save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"quotes": self.quotes, "sigs": self.sigs}))
        os.replace(tmp, self.path)

    def quote(self) -> dict:
        ref = b58(os.urandom(32))
        with self.lock:
            now = time.time()
            for k in [k for k, q in self.quotes.items() if now - q["t"] > KEEP_QUOTES]:
                self.sigs.pop(self.quotes[k].get("sig"), None)
                del self.quotes[k]
            if sum(q["state"] == "open" for q in self.quotes.values()) >= MAX_OPEN_QUOTES:
                raise OverflowError("too many open quotes; try again later")
            self.quotes[ref] = {"t": now, "state": "open"}
            self._save()
        sol = self.lamports / 1e9
        return {"reference": ref, "recipient": self.to, "lamports": self.lamports, "cluster": self.cluster,
                "expires_in_seconds": QUOTE_TTL,
                "url": f"solana:{self.to}?amount={sol:.9f}".rstrip("0").rstrip(".") + f"&reference={ref}&label=Boneyard&message=One%20backtest"}

    def _find_payment(self, ref: str, t0: float) -> str | None:
        """The signature of a confirmed transfer listing `ref` that paid the recipient enough, made within the quote's
        hour, and not already used for another reference."""
        for s in rpc(self.rpc_url, "getSignaturesForAddress", [ref, {"limit": 10, "commitment": "confirmed"}]):
            if s.get("err"):
                continue
            if s.get("blockTime") and s["blockTime"] > t0 + QUOTE_TTL + 300:
                continue  # paid after the quote expired
            other = self.sigs.get(s["signature"])
            if other and other != ref:
                continue
            tx = rpc(self.rpc_url, "getTransaction", [s["signature"], {"encoding": "json", "commitment": "confirmed",
                                                                         "maxSupportedTransactionVersion": 0}])
            if not tx or tx["meta"].get("err"):
                continue
            keys = tx["transaction"]["message"]["accountKeys"]
            if self.to not in keys or ref not in keys:
                continue
            i = keys.index(self.to)
            if tx["meta"]["postBalances"][i] - tx["meta"]["preBalances"][i] >= self.lamports:
                return s["signature"]
        return None

    def claim(self, ref: str) -> str | None:
        """Hold a paid quote for one run. None when held; otherwise the reason it cannot be used."""
        with self.lock:
            q = self.quotes.get(ref)
            if not q:
                return "unknown or expired reference: ask /v1/quote for a new one"
            if q["state"] == "spent":
                return "this reference has already paid for a run"
            if q["state"] == "held":
                return "a run for this reference is in progress"
            if q["state"] == "paid":  # verified earlier; its run did not complete
                q["state"] = "held"
                self._save()
                return None
            t0 = q["t"]
        try:
            sig = self._find_payment(ref, t0)
        except Exception as e:  # an unreachable cluster is reported, never read as unpaid or paid
            return f"could not reach the {self.cluster} cluster to check the payment ({e}); retry with the same reference"
        if not sig:
            return "no confirmed payment with this reference yet; wait a few seconds after sending and retry"
        with self.lock:
            q = self.quotes.get(ref)
            if not q or q["state"] != "open" or self.sigs.get(sig, ref) != ref:
                return "this reference has already paid for a run"
            q.update(state="held", sig=sig)
            self.sigs[sig] = ref
            self._save()
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.receipts, "a") as f:
                f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "cluster": self.cluster,
                                    "reference": ref, "signature": sig, "lamports": self.lamports,
                                    "recipient": self.to}) + "\n")
        return None

    def done(self, ref: str):
        with self.lock:
            self.quotes[ref]["state"] = "spent"
            self._save()

    def release(self, ref: str):
        with self.lock:
            self.quotes[ref]["state"] = "paid"
            self._save()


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
    pays = {c: Payments(c, cfg, STATE_DIR) for c, cfg in CLUSTERS.items() if cfg["to"]}
    quoted = defaultdict(deque)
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
            if self.path not in ("/v1/quote", "/v1/run"):
                return self._send(404, {"error": "not found"})
            who = self.headers.get("x-forwarded-for", self.client_address[0]).split(",")[0].strip()
            n = int(self.headers.get("content-length") or 0)
            if n < 0 or n > MAX_BODY:
                return self._send(413, {"error": f"send a body of at most {MAX_BODY} bytes"})
            try:
                body = json.loads(self.rfile.read(n)) if n else {}
                if not isinstance(body, dict):
                    raise ValueError("send a JSON object")
                cluster = body.get("cluster", "devnet")
                if cluster not in CLUSTERS:
                    raise ValueError(f"cluster is one of {', '.join(CLUSTERS)}")
            except (ValueError, json.JSONDecodeError) as e:
                return self._send(400, {"error": str(e)})
            pay, now = pays.get(cluster), time.time()

            if self.path == "/v1/quote":
                if not pay:
                    return self._send(503, {"error": f"payments on {cluster} are not configured on this server"})
                qq = quoted[who]
                while qq and now - qq[0] > 3600:
                    qq.popleft()
                if len(qq) >= QUOTES_PER_HOUR:
                    return self._send(429, {"error": f"at most {QUOTES_PER_HOUR} quotes an hour"})
                qq.append(now)
                try:
                    return self._send(200, pay.quote())
                except OverflowError as e:
                    return self._send(503, {"error": str(e)})

            q = seen[who]
            while q and now - q[0] > 3600:
                q.popleft()
            try:
                cost = float(body.get("cost", 0.03))
                if not 0 <= cost <= 0.5:
                    raise ValueError("cost is a fraction between 0 and 0.5")
                rules.compile_rule(body["rule"])  # a bad rule is refused before any payment is spent
            except (ValueError, KeyError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            ref = body.get("reference")
            if ref:
                if not pay:
                    return self._send(503, {"error": f"payments on {cluster} are not configured on this server"})
                reason = pay.claim(str(ref))
                if reason:
                    return self._send(402, {"error": reason})
            elif len(q) >= RUNS_PER_HOUR:
                # Over the free limit: say how to pay for one more run.
                try:
                    offer = pay.quote() if pay else None
                except OverflowError:
                    offer = None
                return self._send(402, {"error": f"the free limit is {RUNS_PER_HOUR} runs an hour; pay for this run "
                                                 f"with the quote below and send its reference", "quote": offer})
            else:
                q.append(now)
            try:
                with lock:
                    res = store.run(body["rule"], cost)
            except Exception as e:  # a paid run that fails is released, so the same reference can be retried
                if ref:
                    pay.release(str(ref))
                return self._send(500, {"error": f"the run failed ({type(e).__name__}); retry with the same reference"})
            if ref:
                pay.done(str(ref))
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
