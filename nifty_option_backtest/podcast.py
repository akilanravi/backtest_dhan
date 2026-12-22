"""Two option-buying rules from the Dhan Tamil podcast, tested on real 1-minute NIFTY option premiums. Never places orders.

P01  R1/S1 filter + RSI (video 2). 3-minute close above R1 with RSI(14) > 70 buys a CE; below S1 with RSI < 30 buys a PE.
     Stop 15% of the premium; after every 15% gain the stop moves up a step. Out after 3 hours or at 15:15.
     The speaker did not give an exact trigger or the PE side of the RSI rule: both are readings of what he said.
P02  DD Nifty PE (video 11). 3-minute close below Supertrend(10,3), RSI < 30, below S1 and below the lower Bollinger(22,2).
     Out when a 3-minute candle closes back above Supertrend, or at 15:28.
P03  DD Nifty CE: the mirror of P02, for comparison.
RND  Random entries, two a day, five runs, with P01's exits.

Rules were fixed before this data was seen. Signals use closed candles; the option is bought at the next minute's open.
Strike: premium nearest NIFTY/100 at the signal close, skipped if none is within 20%.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import dhan_data as dd
from engine import LOTS, MINUTES, asof, costs, day_cube, pick
from strategies import rma, supertrend

NAMES = {"P01": "R1/S1 filter + RSI", "P02": "DD Nifty PE", "P03": "DD Nifty CE", "RND": "Random entries"}
STEP, HOLD, GAP = .15, 180, .007


def bars3(spot, daily):
    f = spot.set_index("ts").resample("3min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    h, l, c = f.high, f.low, f.close
    f["day"] = f.index.normalize()
    pc = c.shift()
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    f["st"], _ = supertrend(h, l, c, rma(tr, 10), 3)
    d = c.diff()
    f["rsi"] = 100 - 100 / (1 + rma(d.clip(lower=0), 14) / rma(-d.clip(upper=0), 14))
    m, s = c.rolling(22).mean(), c.rolling(22).std(ddof=0)
    f["up"], f["dn"] = m + 2 * s, m - 2 * s
    x = f.groupby("day").agg(O=("open", "first"), H=("high", "max"), L=("low", "min"), C=("close", "last"))
    off = daily.set_index("date").reindex(x.index)
    H, L, C = (off[k].fillna(x[q]).shift() for k, q in (("high", "H"), ("low", "L"), ("close", "C")))
    P = (H + L + C) / 3
    f["r1"], f["s1"] = f.day.map(2 * P - L), f.day.map(2 * P - H)
    f["gap"] = f.day.map((x.O / x.C.shift() - 1).abs())
    f["end"] = f.index.hour * 60 + f.index.minute - 555 + 3            # first minute after the candle
    f["bar"] = f.groupby("day").cumcount()
    return f


def fresh(ok, bar):
    """True on the candle where a rule first becomes true, counting again from each day's first candle."""
    ok = ok.fillna(False).to_numpy(bool)
    return ok & ~(np.r_[False, ok[:-1]] & (bar > 0).to_numpy())


def signals(f):
    up, dn = (f.close > f.r1) & (f.rsi > 70), (f.close < f.s1) & (f.rsi < 30)
    t = (f.end >= 3) & (f.end <= 315) & ~((f.gap > GAP) & (f.end < 30))     # after a big gap, only from 9:45
    d = (f.end >= 3) & (f.end <= 350)
    no = np.zeros(len(f), bool)
    return {"P01": (fresh(up, f.bar) & t.to_numpy(), fresh(dn, f.bar) & t.to_numpy()),
            "P02": (no, fresh(dn & (f.st == -1) & (f.close < f.dn), f.bar) & d.to_numpy()),
            "P03": (fresh(up & (f.st == 1) & (f.close > f.up), f.bar) & d.to_numpy(), no)}


def step_exit(O, H, L, C, m, off):
    """15% premium stop that climbs a step for each 15% gain. In every minute the stop is checked before the high."""
    base, stop, seen = O[m], O[m] * (1 - STEP), m
    end = min(off, m + HOLD)
    for i in range(m, end):
        if np.isnan(O[i]):
            continue
        seen = i
        if L[i] <= stop:
            return i, min(O[i], stop), "STOP" if stop < O[m] else "TRAIL"
        while H[i] >= base * (1 + STEP):
            base *= 1 + STEP
            stop = base * (1 - STEP)
    return at_open(O, C, end, off, seen, "TIME")


def at_open(O, C, m, off, seen, why):
    for i in range(m, min(m + 6, MINUTES)):
        if not np.isnan(O[i]):
            return i, O[i], why
    return seen, C[seen], "DATA GAP"


def flip_exit(O, C, m, flips, off):
    end = next((e for e in flips if m < e < off), off)
    k = np.flatnonzero(~np.isnan(C[m:end])) + m
    return at_open(O, C, end, off, int(k[-1]), "SUPERTREND" if end < off else "TIME")


def run(f, days, slip=.005, brokerage=20):
    sig, rows, missed, n_days = signals(f), [], {}, 0
    at = {d: np.flatnonzero((f.day == d).to_numpy()) for d in f.day.unique()}
    end, st, cl = f.end.to_numpy(), f.st.to_numpy(), f.close.to_numpy()
    rng = [np.random.default_rng(s) for s in range(5)]
    for d, g in days:
        if d not in at:
            continue
        n_days += 1
        cubes, b, lot = day_cube(g), at[d], asof(LOTS, d)
        flips = {s: [int(end[i]) for i in b if st[i] == s] for s in (-1, 1)}
        jobs = [(k, 0, [(int(end[i]), "CE" if ce[i] else "PE", cl[i]) for i in b if ce[i] or pe[i]]) for k, (ce, pe) in sig.items()]
        for s, r in enumerate(rng):
            q = sorted(r.integers(5, 105, 2))
            jobs.append(("RND", s, [(int(end[b[i]]), "CE" if r.random() < .5 else "PE", cl[b[i]]) for i in q if i < len(b)]))
        for sid, seed, todo in jobs:
            free = -1
            for m, side, px in todo:
                if m <= free or m >= MINUTES:
                    continue
                strikes, cube = cubes[side]
                k = pick(strikes, cube, m - 1, px / 100, 20)
                if k is None or np.isnan(cube[k[0], 0, m]):
                    missed[sid] = missed.get(sid, 0) + 1
                    continue
                O, H, L, C = cube[k[0]]
                if sid in ("P01", "RND"):
                    j, out, why = step_exit(O, H, L, C, m, 360)
                else:
                    j, out, why = flip_exit(O, C, m, flips[1 if side == "PE" else -1], 373)
                buy, sell = O[m] * (1 + slip), out * (1 - slip)
                c = costs(buy, sell, lot, d, brokerage)
                rows.append((d, sid, seed, side, int(strikes[k[0]]), m, round(buy, 2), int(j), round(sell, 2), why, lot,
                             round((sell - buy) * lot, 2), round(c, 2), round((sell - buy) * lot - c, 2)))
                free = int(j)
    t = pd.DataFrame(rows, columns=["date", "id", "seed", "side", "strike", "in_min", "buy", "out_min", "sell", "reason", "qty", "gross", "costs", "net"])
    return t, missed, n_days


def line(t):
    if t.empty:
        return "no trades"
    n = t.net
    day = n.groupby(t.date).sum()
    eq = day.cumsum()
    pct = n / (t.buy * t.qty) * 100
    e = np.sqrt(((pct - pct.mean()).groupby(t.date).sum() ** 2).sum())
    loss = -n[n < 0].sum()
    return (f"trades {len(t)} | win {100 * (n > 0).mean():.1f}% | gross {t.gross.sum():.0f} | net {n.sum():.0f} | avg {n.mean():.0f} | "
            f"avg {pct.mean():.2f}% | PF {n[n > 0].sum() / loss if loss else 0:.2f} | maxDD {(eq.cummax().clip(lower=0) - eq).max():.0f} | score {pct.sum() / e if e else 0:.2f}")


def main():
    end = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).normalize() - pd.Timedelta(days=1)
    start = (end - pd.Timedelta(days=int(5 * 365.25) - 5) + pd.offsets.MonthBegin(1)).normalize()
    if "--saved" not in sys.argv:
        try:                                            # add the newest days if the token works; otherwise use what is saved
            dd.daily(start, end)
            dd.download(start, end, minutes=60)
        except dd.DhanError as e:
            print("POD could not add new days, using the saved data:", str(e)[:150])
    spot, daily = dd.load_spot(start, end), pd.read_parquet(dd.DATA / "daily.parquet")
    f = bars3(spot, daily)
    t, missed, n = run(f, dd.option_days(start, end))
    out = Path("results")
    out.mkdir(exist_ok=True)
    t.to_csv(out / "podcast_trades.csv", index=False)
    print(f"POD {n} days with option prices, {f.day.min():%d-%b-%Y} to {f.day.max():%d-%b-%Y}. Signals without a matching premium: {json.dumps(missed)}")
    days = np.sort(t.date.unique())
    cut, year = days[int(len(days) * .7)], pd.Timestamp("2025-12-22")
    for k, x in t.groupby("id"):
        print(f"POD {k} {NAMES[k]}")
        print("POD   all      ", line(x))
        print("POD   last year", line(x[x.date >= year]))
        print("POD   first 70%", line(x[x.date < cut]))
        print("POD   last 30% ", line(x[x.date >= cut]))
        for y, z in x.groupby(x.date.dt.year):
            print(f"POD   {y}     ", line(z))
        for s, z in x.groupby("side"):
            print(f"POD   {s} side  ", line(z))
        top = x.groupby("date").net.sum().sort_values()
        print(f"POD   without best 10 days: net {top[:-10].sum():.0f} | exits {x.reason.value_counts().to_dict()}")
    t2, _, _ = run(f, dd.option_days(start, end), slip=.01)
    for k, x in t2[t2.id != "RND"].groupby("id"):
        print(f"POD {k} with 1% slippage each side:", line(x))
    for x in t[t.id != "RND"].itertuples():
        print(f"TRD,{x.date:%Y-%m-%d},{x.id},{x.side},{x.strike},{x.in_min},{x.buy},{x.out_min},{x.sell},{x.reason},{x.qty},{x.costs},{x.net}")


if __name__ == "__main__":
    main()
