"""Download NIFTY spot and weekly option candles (1 minute) from Dhan. Data only: never places orders."""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

API = "https://api.dhan.co/v2/charts/"
DATA = Path("data")
OFFSETS = ["ATM"] + [f"ATM{s}{n}" for n in range(1, 11) for s in "+-"]
COLS = ["open", "high", "low", "close", "volume", "oi", "strike", "spot"]
_lock, _next = threading.Lock(), [0.0]


class DhanError(RuntimeError):
    pass


def headers():
    token = os.environ.get("DHAN_ACCESS_TOKEN", "").strip()
    if not token:
        raise DhanError("Missing DHAN_ACCESS_TOKEN. Add it in Settings > Secrets and variables > Actions.")
    h = {"access-token": token, "Content-Type": "application/json"}
    if os.environ.get("DHAN_CLIENT_ID", "").strip():
        h["client-id"] = os.environ["DHAN_CLIENT_ID"].strip()
    return h


def post(path, body):
    for attempt in range(6):
        with _lock:                                   # about 4 requests a second in total
            time.sleep(max(0, _next[0] - time.monotonic()))
            _next[0] = time.monotonic() + 0.26
        try:
            r = requests.post(API + path, json=body, headers=headers(), timeout=90)
        except requests.RequestException as e:
            if attempt == 5:
                raise DhanError(f"Network failure: {type(e).__name__}")
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code in (401, 403):
            raise DhanError(f"HTTP {r.status_code}: token expired or Data API plan not active. {r.text[:200]}")
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 ** attempt)
            continue
        if "DH-907" in r.text:                        # Dhan's "no data" code
            return {}
        raise DhanError(f"HTTP {r.status_code}: {r.text[:300]}")
    raise DhanError("Dhan kept rate-limiting or failing after 6 tries")


def to_frame(block, cols):
    if not block or not block.get("timestamp"):
        return pd.DataFrame(columns=["ts", *cols])
    n = len(block["timestamp"])
    d = {}
    for c in cols:
        v = block.get(c) or block.get({"oi": "open_interest"}.get(c, c)) or []
        if len(v) != n:
            if c in ("oi", "volume"):
                v = [0] * n
            else:
                raise DhanError(f"Dhan response: '{c}' has {len(v)} values for {n} candles")
        d[c] = v
    ts = pd.to_datetime(block["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None)
    return pd.DataFrame({"ts": ts.floor("min"), **d})


def spot_window(a, b):
    body = {"securityId": "13", "exchangeSegment": "IDX_I", "instrument": "INDEX", "interval": "1", "oi": False,
            "fromDate": f"{a:%Y-%m-%d} 09:15:00", "toDate": f"{b:%Y-%m-%d} 15:30:00"}
    return to_frame(post("intraday", body), COLS[:5])


def option_window(a, b, side, offset, code):
    body = {"exchangeSegment": "NSE_FNO", "interval": "1", "securityId": 13, "instrument": "OPTIDX",
            "expiryFlag": "WEEK", "expiryCode": code, "strike": offset,
            "drvOptionType": "CALL" if side == "CE" else "PUT", "requiredData": COLS,
            "fromDate": f"{a:%Y-%m-%d}", "toDate": f"{b:%Y-%m-%d}"}
    raw = post("rollingoption", body)
    return to_frame((raw.get("data") or {}).get(side.lower()), COLS)


def months(start, end):
    m = start.replace(day=1)
    while m <= end:
        yield max(m, start), min(m + pd.offsets.MonthEnd(0), end), f"{m:%Y-%m}"
        m += pd.offsets.MonthBegin(1)


def expiry_residual(code, a, b):
    """Smallest end-of-day time value of the ATM call. Near zero only if this code is the current weekly expiry."""
    f = option_window(a, b, "CE", "ATM", code)
    if f.empty:
        return None
    f = f[f.ts.dt.strftime("%H:%M") <= "15:29"]
    last = f.groupby(f.ts.dt.date).tail(1)
    tv = (last.close - (last.spot - last.strike).clip(lower=0)) / last.spot * 100
    return float(tv.min())


def find_expiry_code(end):
    """Dhan's docs and library do not agree on numbering, so measure which code is the nearest weekly expiry."""
    b = end - pd.Timedelta(days=14)
    a = b - pd.Timedelta(days=25)
    seen = {}
    for code in (0, 1):
        try:
            seen[code] = expiry_residual(code, a, b)
        except DhanError as e:
            if "HTTP 40" in str(e) and "token" not in str(e):
                seen[code] = None
            else:
                raise
    print("Expiry-code check (lowest end-of-day ATM time value, % of spot):", seen)
    ok = {k: v for k, v in seen.items() if v is not None}
    if not ok:
        raise DhanError("Dhan returned no expired NIFTY option data. Check the Data API subscription.")
    best = min(ok, key=ok.get)
    if ok[best] > 0.12:
        raise DhanError(f"Neither expiry code behaves like the nearest weekly expiry: {seen}")
    return best


def save(frame, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    frame.to_parquet(tmp, index=False)
    tmp.replace(path)


def download(start, end, workers=4):
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    code = find_expiry_code(end)
    print("Using expiryCode", code)
    for a, b, tag in months(start, end):
        whole = a.day == 1 and b == a + pd.offsets.MonthEnd(0)
        stem = tag if whole else f"{tag}_part_{a:%d}_{b:%d}"
        sp = DATA / "spot" / f"{stem}.parquet"
        op = DATA / "options" / f"{stem}.parquet"
        if sp.exists() and op.exists():
            continue
        # One extra day on each request: end dates may be exclusive. Trimmed straight after.
        z = b + pd.Timedelta(days=1)
        inside = lambda f: f[(f.ts >= a) & (f.ts < z)]
        spot = inside(spot_window(a, z)).drop_duplicates("ts").sort_values("ts")
        cuts = [(a, b)] if (b - a).days < 28 else [(a, a + pd.Timedelta(days=14)), (a + pd.Timedelta(days=15), b)]
        jobs = [(x, y + pd.Timedelta(days=1), s, o) for x, y in cuts for s in ("CE", "PE") for o in OFFSETS]

        def one(j):
            f = option_window(*j, code)
            f["side"] = j[2]
            return f
        with ThreadPoolExecutor(workers) as pool:
            parts = [f for f in pool.map(one, jobs) if len(f)]
        if spot.empty or not parts:
            print(f"{stem}: NO DATA (spot {len(spot)}, option parts {len(parts)})", flush=True)
            continue
        opt = inside(pd.concat(parts, ignore_index=True))
        opt = opt[(opt.open > 0) & (opt.low > 0)].drop_duplicates(["ts", "side", "strike"])
        num = ["open", "high", "low", "close", "spot"]
        opt[num] = opt[num].astype("float32")
        opt["strike"] = opt.strike.round().astype("int32")
        save(spot, sp)
        save(opt.sort_values(["ts", "side", "strike"]), op)
        print(f"{stem}: {spot.ts.dt.date.nunique()} days, {len(opt):,} option candles", flush=True)


def load_spot(start, end):
    files = sorted((DATA / "spot").glob("*.parquet"))
    if not files:
        raise DhanError("No spot data downloaded yet")
    f = pd.concat([pd.read_parquet(p) for p in files]).drop_duplicates("ts").sort_values("ts")
    hm = f.ts.dt.strftime("%H:%M")
    f = f[(hm >= "09:15") & (hm <= "15:29") & (f.ts >= pd.Timestamp(start)) & (f.ts < pd.Timestamp(end) + pd.Timedelta(days=1))]
    return f.reset_index(drop=True)


def option_days(start, end):
    """Yield (date, frame) one day at a time, so five years never sits in memory together."""
    done = set()
    for p in sorted((DATA / "options").glob("*.parquet")):
        f = pd.read_parquet(p)
        for d, g in f.groupby(f.ts.dt.normalize()):
            if d not in done and pd.Timestamp(start) <= d <= pd.Timestamp(end):
                done.add(d)
                yield d, g
