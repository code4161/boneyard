"""Collect the Boneyard sample: every Solana pool created 45 to 74 days before the freeze time, and its first 1,000 hours.

Stage 1 lists pools by creation hour through megafilter (sort pool_created_at_desc, every page), with no other filter.
Stage 2 reads each pool's hourly USD candles over the first 1,000 hours of its life.
Every response is cached under data/, so a rerun resumes and never spends a call twice. The key is read from the
environment (CG_KEY) and is never written anywhere.

    CG_KEY=... python3 -I collect.py [--max-calls 20000]
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://pro-api.coingecko.com/api/v3"
HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
MIN_INTERVAL = 0.2  # five calls a second, under the plan's 500 a minute
AGE_DAYS = (45, 74)
LIFE_HOURS = 1000
_last = [0.0]
calls = {"made": 0, "cached": 0, "failed": 0}


class Budget(Exception):
    pass


def get(path, cache: Path, max_calls: int, **params):
    if cache.exists():
        calls["cached"] += 1
        return json.loads(cache.read_text())
    if calls["made"] >= max_calls:
        raise Budget(f"call ceiling {max_calls} reached")
    url = BASE + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"x-cg-pro-api-key": os.environ["CG_KEY"], "accept": "application/json"})
    for attempt in range(4):
        wait = MIN_INTERVAL - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                body = json.load(r)
            calls["made"] += 1
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(body))
            return body
        except urllib.error.HTTPError as e:
            calls["made"] += 1
            if e.code == 429 or e.code >= 500:
                # A refusal is answered by waiting, never by asking again at once.
                time.sleep(30 * (attempt + 1))
                continue
            calls["failed"] += 1
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"error": e.code}))  # a 4xx is a stable answer; cache it
            return {"error": e.code}
        except (urllib.error.URLError, TimeoutError):
            time.sleep(10 * (attempt + 1))
    calls["failed"] += 1
    raise SystemExit(f"{path}: no answer after 4 tries; stopping so nothing is skipped silently")


def freeze() -> int:
    f = DATA / "freeze.json"
    if not f.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"frozen_at": int(time.time())}))
    return json.loads(f.read_text())["frozen_at"]


def ts(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-calls", type=int, default=20000)
    args = ap.parse_args()
    frozen = freeze()
    hours_ago_now = (int(time.time()) - frozen) // 3600
    pools = {}
    try:
        for h in range(24 * AGE_DAYS[0], 24 * (AGE_DAYS[1] + 1)):
            page = 1
            while True:
                # Ages are measured from now by the API, so shift each window by the hours since the freeze.
                body = get("/onchain/pools/megafilter", DATA / "list" / f"h{h}-p{page}.json", args.max_calls,
                           networks="solana", sort="pool_created_at_desc", page=page,
                           pool_created_hour_min=h + hours_ago_now, pool_created_hour_max=h + hours_ago_now + 1)
                rows = body.get("data") or []
                for p in rows:
                    a = p["attributes"]
                    pools[a["address"]] = {
                        "address": a["address"], "name": a.get("name"), "created": a["pool_created_at"],
                        "dex": p["relationships"]["dex"]["data"]["id"],
                        "reserve_now": float(a.get("reserve_in_usd") or 0),
                        "volume_24h_now": float((a.get("volume_usd") or {}).get("h24") or 0),
                    }
                if len(rows) < 20:
                    break
                page += 1
        (DATA / "pools.json").write_text(json.dumps(pools, indent=0))
        print(f"listed {len(pools)} pools", flush=True)
        for i, p in enumerate(pools.values()):
            end = min(ts(p["created"]) + LIFE_HOURS * 3600, frozen)
            get(f"/onchain/networks/solana/pools/{p['address']}/ohlcv/hour", DATA / "hour" / f"{p['address']}.json",
                args.max_calls, limit=LIFE_HOURS, currency="usd", before_timestamp=end)
            if i % 250 == 0:
                print(f"candles {i}/{len(pools)} {calls}", flush=True)
    except Budget as e:
        print(e, calls)
        sys.exit(2)
    print("done", calls)


if __name__ == "__main__":
    main()
