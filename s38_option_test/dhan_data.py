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
# Steps from ATM, counted so that minus = in the money. NIFTY/100 is normally an in-the-money premium,
# so the far out-of-the-money strikes are fetched only on days when they could be the nearest match.
NEAR, FAR = range(-10, 4), range(4, 11)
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


def post(path, body, patience=90 * 60):
    """Dhan blocks an account for a while after roughly 9,000 requests. Then try only every 10 minutes."""
    errors, blocked = 0, None
    while True:
        with _lock:                                   # about 4.5 requests a second in total (Dhan allows 5)
            time.sleep(max(0, _next[0] - time.monotonic()))
            _next[0] = time.monotonic() + 0.22
        try:
            r = requests.post(API + path, json=body, headers=headers(), timeout=90)
        except requests.RequestException as e:
            errors += 1
            if errors > 8:
                raise DhanError(f"Network failure: {type(e).__name__}")
            time.sleep(min(60, 2 ** errors))
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429 or "DH-904" in r.text:
            now = time.monotonic()
            blocked = blocked or now
            if now - blocked > patience:
                raise DhanError(f"Still blocked by Dhan's request limit after {patience // 60} minutes")
            wait = 5 if now - blocked < 30 else 600
            with _lock:                               # every worker pauses, not only this one
                _next[0] = max(_next[0], now + wait)
            if wait > 5:
                print(f"{time.strftime('%H:%M')} UTC: Dhan's request limit reached, trying again in 10 minutes", flush=True)
            continue
        if r.status_code in (401, 403):
            raise DhanError(f"HTTP {r.status_code}: token expired or Data API plan not active. {r.text[:200]}")
        if r.status_code >= 500:
            errors += 1
            if errors > 8:
                raise DhanError(f"Dhan server error HTTP {r.status_code}: {r.text[:200]}")
            time.sleep(min(60, 2 ** errors))
            continue
        if "DH-907" in r.text:                        # Dhan's "no data" code
            return {}
        raise DhanError(f"HTTP {r.status_code}: {r.text[:300]}")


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


def option_day(day, side, step, last=None, code=1):
    """One strike step for one day, or for two dates in a row (the longest range Dhan accepts). Minus = in the money."""
    last = last or day
    n = step if side == "CE" else -step
    body = {"exchangeSegment": "NSE_FNO", "interval": "1", "securityId": 13, "instrument": "OPTIDX",
            "expiryFlag": "WEEK", "expiryCode": code, "strike": f"ATM{n:+d}" if n else "ATM",
            "drvOptionType": "CALL" if side == "CE" else "PUT", "requiredData": COLS,
            "fromDate": f"{day:%Y-%m-%d}", "toDate": f"{last:%Y-%m-%d}"}
    raw = post("rollingoption", body)
    f = to_frame((raw.get("data") or {}).get(side.lower()), COLS)
    f = f[(f.ts >= day) & (f.ts < last + pd.Timedelta(days=1))] if len(f) else f
    f["side"] = side
    return f


def pairs(days):
    """[Mon, Tue, Wed, Thu, Fri] -> [(Mon, Tue), (Wed, Thu), (Fri, Fri)]"""
    out, i = [], 0
    while i < len(days):
        two = i + 1 < len(days) and days[i + 1] - days[i] == pd.Timedelta(days=1)
        out.append((days[i], days[i + two]))
        i += 1 + two
    return out


def daily(start, end):
    """Official daily candles, always fetched fresh (one request)."""
    path = DATA / "daily.parquet"
    body = {"securityId": "13", "exchangeSegment": "IDX_I", "instrument": "INDEX", "expiryCode": 0, "oi": False,
            "fromDate": f"{pd.Timestamp(start) - pd.Timedelta(days=15):%Y-%m-%d}", "toDate": f"{pd.Timestamp(end) + pd.Timedelta(days=1):%Y-%m-%d}"}
    f = to_frame(post("historical", body), COLS[:5])
    if f.empty:
        raise DhanError("Dhan returned no daily NIFTY candles")
    f = f.assign(date=f.ts.dt.normalize()).drop_duplicates("date")[["date", "high", "low", "close"]]
    save(f, path)
    return f


def months(start, end):
    m = start.replace(day=1)
    while m <= end:
        yield max(m, start), min(m + pd.offsets.MonthEnd(0), end), f"{m:%Y-%m}"
        m += pd.offsets.MonthBegin(1)


def check_expiry(days):
    """Make sure code 1 is the nearest weekly expiry: on expiry day the ATM time value must fall to about zero."""
    left = {}
    for d in days[-8:]:
        f = option_day(d, "CE", 0)
        f = f[f.ts.dt.strftime("%H:%M") <= "15:29"] if len(f) else f
        if len(f):
            x = f.iloc[-1]
            left[f"{d:%d-%b}"] = round(float((x.close - max(x.spot - x.strike, 0)) / x.spot * 100), 3)
    print("ATM time value at the close, % of spot:", left, flush=True)
    if not left:
        raise DhanError("Dhan returned no NIFTY option history for the last 8 trading days")
    if min(left.values()) > .12:
        raise DhanError("Expiry code 1 does not behave like the nearest weekly expiry")


def too_high(near, spot):
    """Sides where even the cheapest strike fetched costs more than 60% of NIFTY/100 at some minute."""
    s = spot.set_index("ts").close / 100
    out = []
    for side, g in near.groupby("side"):
        low = g.groupby("ts").close.min()
        if (low > .6 * s.reindex(low.index)).any():
            out.append(side)
    return out


def save(frame, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    frame.to_parquet(tmp, index=False)
    tmp.replace(path)


def full_days(spot):
    """Normal sessions only. Muhurat evenings and other short sessions are left out."""
    n = spot.groupby(spot.ts.dt.normalize()).size()
    return list(n[n >= 300].index)


def download(start, end, workers=8, minutes=285):
    """Fetch month by month. Returns False if it ran out of time; run again and it continues."""
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    stop_at, checked = time.monotonic() + minutes * 60, False
    for a, b, tag in reversed(list(months(start, end))):              # newest first
        whole = a.day == 1 and b == a + pd.offsets.MonthEnd(0)
        stem = tag if whole else f"{tag}_part_{a:%d}_{b:%d}"
        sp, op = DATA / "spot" / f"{stem}.parquet", DATA / "options" / f"{stem}.parquet"
        if sp.exists() and op.exists():
            continue
        if time.monotonic() > stop_at:
            return False
        z = b + pd.Timedelta(days=1)
        spot = spot_window(a, z)
        spot = spot[(spot.ts >= a) & (spot.ts < z)].drop_duplicates("ts").sort_values("ts")
        days = full_days(spot)
        if not days:
            print(f"{stem}: no trading days", flush=True)
            continue
        if not checked:
            check_expiry(days)
            checked = True
        bad = []

        def one(j):
            try:
                return option_day(*j)
            except DhanError as e:
                if "HTTP 400" not in str(e):
                    raise
                bad.append((j, str(e)))
                return pd.DataFrame()

        def fetch(jobs):
            parts = [f for f in pool.map(one, jobs) if len(f)]
            return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["ts", *COLS, "side"])
        with ThreadPoolExecutor(workers) as pool:
            jobs = [(d, s, k, e) for d, e in pairs(days) for s in ("CE", "PE") for k in NEAR]
            opt = fetch(jobs)
            by_day = {d: g for d, g in opt.groupby(opt.ts.dt.normalize())} if len(opt) else {}
            need = {s: [d for d, g in by_day.items() if s in too_high(g, spot)] for s in ("CE", "PE")}
            more = [(d, s, k, e) for s, v in need.items() for d, e in pairs(v) for k in FAR]
            if more:
                opt = pd.concat([opt, fetch(more)], ignore_index=True)
        if len(bad) > .02 * len(jobs + more) or opt.empty:
            raise DhanError(f"{stem}: {len(bad)} of {len(jobs + more)} requests refused. First: {bad[:1]}")
        opt = opt[(opt.open > 0) & (opt.low > 0)].drop_duplicates(["ts", "side", "strike"])
        num = ["open", "high", "low", "close", "spot"]
        opt[num] = opt[num].astype("float32")
        opt["strike"] = opt.strike.round().astype("int32")
        save(spot, sp)
        save(opt.sort_values(["ts", "side", "strike"]), op)
        print(f"{stem}: {opt.ts.dt.normalize().nunique()} of {len(days)} days, {len(opt):,} option candles, "
              f"{len(jobs + more)} requests, {len(bad)} refused", flush=True)
    return True


def load_spot(start, end):
    files = sorted((DATA / "spot").glob("*.parquet"))
    if not files:
        raise DhanError("No spot data downloaded yet")
    f = pd.concat([pd.read_parquet(p) for p in files]).drop_duplicates("ts").sort_values("ts")
    hm = f.ts.dt.strftime("%H:%M")
    f = f[(hm >= "09:15") & (hm <= "15:29") & (f.ts >= pd.Timestamp(start)) & (f.ts < pd.Timestamp(end) + pd.Timedelta(days=1))]
    return f[f.ts.dt.normalize().isin(full_days(f))].reset_index(drop=True)


def option_days(start, end):
    """Yield (date, frame) one day at a time, so five years never sits in memory together."""
    done = set()
    for p in sorted((DATA / "options").glob("*.parquet")):
        f = pd.read_parquet(p)
        for d, g in f.groupby(f.ts.dt.normalize()):
            if d not in done and pd.Timestamp(start) <= d <= pd.Timestamp(end):
                done.add(d)
                yield d, g
