"""S38 on real ATM NIFTY weekly option premiums (1-minute Dhan candles). Data only: places no orders.
Entries come from trades.csv (Kite 5-minute signals). Stop, target and trail are watched on NIFTY 1-minute candles:
stop 0.25%, target 0.5%, trail 0.25% behind the best price after target, trail moved only at a 5-minute close."""
import sys, time, gzip, base64, collections
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd
import dhan_data as dd
OFF = 359                                     # last minute held: 15:14
limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0
T = pd.read_csv("trades.csv"); T["d"] = pd.to_datetime(T.date)
if limit: T = T[T.date.isin(sorted(T.date.unique())[::max(1, T.date.nunique() // limit)])]
days = sorted(T.d.unique())
def simulate(S, m, e, s, fixed):
    """Returns (minute the exit triggered, reason)."""
    stop, goal, best, run = e * (1 - s * .0025), e * (1 + s * .005), e, False
    for i in range(m, OFF + 1):
        o, h, l = S[:3, i]
        if not np.isnan(o):
            good, bad = (h, l) if s > 0 else (l, h)
            if (bad - stop) * s <= 0: return i, "TRAIL" if run and (stop - e) * s > 0 else "STOP"
            if not run and (good - goal) * s >= 0:
                if fixed: return i, "TARGET"
                run = True
            if (good - best) * s > 0: best = good
        if run and i % 5 == 4: stop = max(stop, best * .9975) if s > 0 else min(stop, best * 1.0025)
    return OFF, "SQUARE OFF"
def main():
    t0 = time.time(); need = collections.defaultdict(set)
    for r in T.itertuples():
        for n in range(-r.up, -r.dn + 1): need[(r.side, n)].add(r.d)
    jobs = [(a, side, n if side == "CE" else -n, b) for (side, n), ds in need.items() for a, b in dd.pairs(sorted(ds))]
    print(len(T), "trades", len(days), "days", len(jobs), "requests", flush=True)
    refused = []
    def one(j):
        try: return dd.option_day(*j)
        except dd.DhanError as x:
            if "HTTP 400" not in str(x): raise
            refused.append((j, str(x)[:160])); return pd.DataFrame()
    months = sorted({pd.Timestamp(d).replace(day=1) for d in days})
    with ThreadPoolExecutor(6) as p:
        spot = pd.concat(list(p.map(lambda m: dd.spot_window(m, m + pd.offsets.MonthEnd(0) + pd.Timedelta(days=1)), months)))
        parts = []
        for k, f in enumerate(p.map(one, jobs)):
            if len(f): parts.append(f[["ts", "side", "strike", "open", "close"]])
            if k % 500 == 0: print(k, round(time.time() - t0), "s", flush=True)
    print("refused", len(refused), refused[:2])
    opt = pd.concat(parts).drop_duplicates(["ts", "side", "strike"]); opt = opt[opt.open > 0]
    opt["strike"] = opt.strike.round().astype(int); opt["day"] = opt.ts.dt.normalize(); opt["m"] = opt.ts.dt.hour * 60 + opt.ts.dt.minute - 555
    book = {}
    for k, g in opt.groupby(["day", "side", "strike"]):
        a = np.full((2, 376), np.nan); q = g.m.between(0, 375); a[:, g.m[q]] = g.loc[q, ["open", "close"]].to_numpy(float).T; book[k] = a
    spot = spot.drop_duplicates("ts"); spot["day"] = spot.ts.dt.normalize(); SP = {}
    for d, g in spot.groupby("day"):
        a = np.full((4, 376), np.nan); m = (g.ts.dt.hour * 60 + g.ts.dt.minute - 555); q = m.between(0, 375)
        a[:, m[q]] = g.loc[q, ["open", "high", "low", "close"]].to_numpy(float).T; SP[d] = a
    out = []
    for r in T.itertuples():
        S, B = SP.get(r.d), book.get((r.d, r.side, r.strike)); m = int(r.entry[:2]) * 60 + int(r.entry[3:]) - 555
        if S is None or B is None or np.isnan(B[0, m]): out.append((r.Index, "", "", "", "NO ENTRY PRICE", "")); continue
        s = 1 if r.side == "CE" else -1
        i, why = simulate(S, m, r.nifty, s, r.exit == "Fixed")
        if why == "SQUARE OFF": c = [B[1, j] for j in range(OFF, OFF - 4, -1)]; x = OFF
        else: c = [B[0, j] for j in range(i + 1, i + 5)]; x = i + 1
        ok = [v for v in c if not np.isnan(v)]
        out.append((r.Index, B[0, m], ok[0] if ok else "", x, why if ok else "NO EXIT PRICE", round(S[0, m], 2)))
    o = pd.DataFrame(out, columns=["i", "buy", "sell", "xm", "why", "spot1m"]); print(o.why.value_counts().to_string())
    z = base64.b64encode(gzip.compress(o.to_csv(index=False).encode(), 9)).decode()
    for k in range(0, len(z), 4000): print("DATA|" + z[k:k + 4000])
    print("END|", len(z), round(time.time() - t0), "s")
if __name__ == "__main__": main()
