"""Check the payment verifier against real Solana mainnet transfers, read-only: no key, no money.

    python3 test_mainnet_replay.py [--rpc URL] [--hot ADDRESS]

It reads recent transactions into a busy wallet (an exchange deposit wallet by default), picks plain SOL transfers into
it, and asks Payments._find_payment, through the public mainnet RPC, to accept each one as a payment: the sender's
address stands in for the quote's reference key (it is in the transaction's accounts, and getSignaturesForAddress finds
the transaction by it), the receiving wallet for the recipient, and the transferred lamports for the price. A transfer is
accepted at its own amount and refused at one lamport more, to another recipient, and after its quote has expired.
It stops on the first HTTP 429 rather than asking again.
"""
import argparse
import tempfile
import time
from pathlib import Path

import serve

SYSTEM = "11111111111111111111111111111111"
COMPUTE_BUDGET = "ComputeBudget111111111111111111111111111111"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", default="https://api.mainnet-beta.solana.com")
    ap.add_argument("--hot", default="5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9")
    ap.add_argument("--want", type=int, default=3)
    a = ap.parse_args()

    calls, rpc_real = [0], serve.rpc

    def rpc(url, method, params):  # paced, and counted, for the public endpoint
        calls[0] += 1
        time.sleep(0.6)
        return rpc_real(url, method, params)

    serve.rpc = rpc

    found = []
    try:
        for s in serve.rpc(a.rpc, "getSignaturesForAddress", [a.hot, {"limit": 25, "commitment": "confirmed"}]):
            if s.get("err") or len(found) >= a.want:
                continue
            tx = serve.rpc(a.rpc, "getTransaction", [s["signature"], {"encoding": "json", "commitment": "confirmed",
                                                                        "maxSupportedTransactionVersion": 0}])
            if not tx or tx["meta"].get("err"):
                continue
            msg = tx["transaction"]["message"]
            keys = msg["accountKeys"]
            ins = msg["instructions"]
            # One system transfer into the hot wallet; wallets add compute-budget instructions beside it.
            progs = [keys[x["programIdIndex"]] for x in ins]
            if progs.count(SYSTEM) != 1 or set(progs) - {SYSTEM, COMPUTE_BUDGET} or a.hot not in keys:
                continue
            i = keys.index(a.hot)
            got = tx["meta"]["postBalances"][i] - tx["meta"]["preBalances"][i]
            if got <= 0:
                continue
            found.append((s["signature"], keys[0], got, s.get("blockTime") or tx.get("blockTime")))
    except Exception as e:
        if "429" in str(e):
            print(f"stopped on HTTP 429 after {calls[0]} calls; run again later")
            raise SystemExit(2)
        raise
    if not found:
        print("no plain SOL transfer into the wallet among its last 25 transactions; try --hot with another address")
        raise SystemExit(2)

    failures = []
    for sig, sender, got, bt in found:
        state = Path(tempfile.mkdtemp())

        def pay(to, lamports):
            return serve.Payments("mainnet", {"rpc": a.rpc, "to": to, "lamports": lamports}, state)

        t0 = (bt or time.time()) - 60
        checks = [
            ("accepted at its own amount", pay(a.hot, got)._find_payment(sender, t0) == sig),
            ("refused at one lamport more", pay(a.hot, got + 1)._find_payment(sender, t0) is None),
            ("refused for another recipient", pay(SYSTEM, got)._find_payment(sender, t0) is None),
            ("refused when sent after the quote expired",
             pay(a.hot, got)._find_payment(sender, (bt or time.time()) - serve.QUOTE_TTL - 3600) is None),
        ]
        for name, ok in checks:
            print(("ok   " if ok else "FAIL ") + f"{sig[:12]}... {got / 1e9:.6f} SOL: {name}")
            if not ok:
                failures.append(name)
    print(f"\n{calls[0]} mainnet RPC calls; " + ("FAILED: " + ", ".join(failures) if failures else
                                                 f"all checks pass on {len(found)} real mainnet transfers"))
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
