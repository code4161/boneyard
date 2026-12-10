"""Pay-per-run checks against a simulated chain: no network, no money.

    python3 test_payments.py
"""
import json
import tempfile
from pathlib import Path

import serve

TO = "Recipient1111111111111111111111111111111111"
PAYER = "Payer11111111111111111111111111111111111111"
PRICE = 4_000_000
failures = []


def check(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        failures.append(name)


class Chain:
    """Transactions by signature; getSignaturesForAddress finds those listing an address."""

    def __init__(self):
        self.txs, self.down = {}, False

    def pay(self, sig, refs, lamports=PRICE, to=TO, err=None, block_time=None):
        keys = [PAYER, to, "11111111111111111111111111111111", *refs]
        post = [0] * len(keys)
        post[1] = lamports
        self.txs[sig] = {"keys": keys, "pre": [0] * len(keys), "post": post, "err": err, "bt": block_time}

    def __call__(self, url, method, params):
        if self.down:
            raise OSError("HTTP Error 429: Too Many Requests")
        if method == "getSignaturesForAddress":
            return [{"signature": s, "err": t["err"], "blockTime": t["bt"]} for s, t in self.txs.items() if params[0] in t["keys"]]
        t = self.txs[params[0]]
        return {"meta": {"err": t["err"], "preBalances": t["pre"], "postBalances": t["post"]},
                "transaction": {"message": {"accountKeys": t["keys"]}}}


def fresh(state):
    return serve.Payments("mainnet", {"rpc": "x", "to": TO, "lamports": PRICE}, state)


def main():
    chain = Chain()
    serve.rpc = chain
    state = Path(tempfile.mkdtemp())
    pay = fresh(state)

    ref = pay.quote()["reference"]
    check("unpaid reference is refused", "no confirmed payment" in (pay.claim(ref) or ""))
    check("made-up reference is refused", "unknown" in (pay.claim("NotAQuote") or ""))

    chain.pay("sigUnder", [ref], lamports=PRICE - 1)
    check("underpayment is refused", pay.claim(ref) is not None)
    chain.pay("sigWrongTo", [ref], to="Someone1111111111111111111111111111111111111")
    check("payment to another address is refused", pay.claim(ref) is not None)
    chain.pay("sigFailed", [ref], err={"InstructionError": [0, "Custom"]})
    check("failed transaction is refused", pay.claim(ref) is not None)

    chain.down = True
    reason = pay.claim(ref) or ""
    check("unreachable cluster says so and asks to retry", "could not reach" in reason and "retry" in reason)
    chain.down = False

    chain.pay("sigGood", [ref])
    check("paid reference is held for a run", pay.claim(ref) is None)
    check("a held reference cannot start a second run", "in progress" in (pay.claim(ref) or ""))
    pay.release(ref)
    check("after a failed run the same reference runs again", pay.claim(ref) is None)
    pay.done(ref)
    check("a spent reference is refused", "already paid" in (pay.claim(ref) or ""))

    a, b = pay.quote()["reference"], pay.quote()["reference"]
    chain.pay("sigTwoRefs", [a, b])
    first = pay.claim(a)
    second = pay.claim(b)
    check("one transaction pays for one reference only", first is None and second is not None)

    c = pay.quote()["reference"]
    chain.pay("sigC", [c])
    check("paid quote verified before a restart", pay.claim(c) is None)
    after = fresh(state)  # restart while the run was in progress
    check("restart keeps a paid run deliverable", after.claim(c) is None)
    after.done(c)
    check("restart keeps a spent reference spent", "already paid" in (fresh(state).claim(ref) or ""))
    d = after.quote()["reference"]
    check("restart keeps open quotes", d in fresh(state).quotes)

    e = pay.quote()["reference"]
    t0 = pay.quotes[e]["t"]
    chain.pay("sigLate", [e], block_time=int(t0 + serve.QUOTE_TTL + 3600))
    check("a transfer made after the quote expired is refused", pay.claim(e) is not None)

    receipts = [json.loads(x) for x in (state / "receipts.jsonl").read_text().splitlines()]
    check("every verified payment is in the receipts ledger, once",
          sorted(r["signature"] for r in receipts) == ["sigC", "sigGood", "sigTwoRefs"])

    old = serve.MAX_OPEN_QUOTES
    serve.MAX_OPEN_QUOTES = len([q for q in pay.quotes.values() if q["state"] == "open"])
    try:
        pay.quote()
        check("open quotes are capped", False)
    except OverflowError:
        check("open quotes are capped", True)
    serve.MAX_OPEN_QUOTES = old

    print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all payment checks pass'}")
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
