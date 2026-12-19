"""Buy the option whose premium is nearest NIFTY / divisor and manage it on real 1-minute option candles."""
import numpy as np
import pandas as pd
from numba import njit

MINUTES = 375                       # 09:15 .. 15:29
REASONS = ["TARGET", "STOP LOSS", "TRAIL STOP", "SQUARE OFF", "DATA GAP", "BREAKEVEN STOP"]
# Lot size by trade date, from the first weekly contract with the new lot.
LOTS = [("2000-01-01", 75), ("2021-07-30", 50), ("2024-04-26", 25), ("2024-12-27", 75), ("2025-12-31", 65)]
# STT % on the sell premium, and NSE transaction charge % on both sides.
STT = [("2000-01-01", .05), ("2023-04-01", .0625), ("2024-10-01", .10), ("2026-04-01", .15)]
TXN = [("2000-01-01", .053), ("2024-10-01", .03503)]


def asof(table, d):
    return [v for k, v in table if pd.Timestamp(k) <= d][-1]


def costs(buy, sell, qty, d, brokerage):
    b, s = buy * qty, sell * qty
    txn = (b + s) * asof(TXN, d) / 100
    sebi = (b + s) * 1e-6
    return 2 * brokerage + s * asof(STT, d) / 100 + txn + sebi + b * .00003 + .18 * (2 * brokerage + txn + sebi)


def hhmm(s):
    return int(s[:2]) * 60 + int(s[3:]) - 555


@njit(cache=True)
def run_exit(O, H, L, C, i0, last, entry, direction, sl, tgt, trail, be, on_spot, S_O, S_H, S_L, spot_entry):
    """Returns (exit minute, raw exit price, reason). The stop is checked before the target in every candle."""
    ref = spot_entry if on_spot else entry
    sign = direction if on_spot else 1.0
    stop, goal = ref * (1 - sign * sl / 100), ref * (1 + sign * tgt / 100)
    gap = ref * sl / 100
    trailing, moved, peak, seen = False, False, ref, i0
    for i in range(i0, last + 1):
        if not np.isnan(C[i]):
            seen = i
        if on_spot:
            o, h, l = S_O[i], S_H[i], S_L[i]
        else:
            o, h, l = O[i], H[i], L[i]
        if np.isnan(o):
            continue
        good, bad = (h, l) if sign > 0 else (l, h)
        why = -1
        if (bad - stop) * sign <= 0:
            why, px = (2 if trailing else 5 if moved else 1), (o if (o - stop) * sign < 0 else stop)
        elif not trailing and (good - goal) * sign >= 0:
            if trail:
                trailing = True
            else:
                why, px = 0, (o if (o - goal) * sign > 0 else goal)
        if why >= 0:
            if not on_spot:
                return i, px, why
            # Spot trigger: the option is sold at the next minute's open that exists.
            for j in range(i + 1, last + 1):
                if not np.isnan(O[j]):
                    return j, O[j], why
            return seen, C[seen], 4
        if (good - peak) * sign > 0:
            peak = good
        if be and not moved and not trailing and (peak - ref) * sign >= gap:
            moved, stop = True, ref                # 1:1 reached: stop to entry, from the next candle
        if trailing:                # new stop only applies from the next candle
            n = peak - sign * gap
            if (n - stop) * sign > 0:
                stop = n
    if seen < last - 5:
        return seen, C[seen], 4
    return seen, C[seen], 3


def day_cube(g):
    """side -> (strikes, array[strike, minute, OHLC])"""
    out = {}
    minute = (g.ts.dt.hour * 60 + g.ts.dt.minute - 555).to_numpy()
    for side in ("CE", "PE"):
        m = (g.side == side).to_numpy() & (minute >= 0) & (minute < MINUTES)
        x = g[m]
        strikes, idx = np.unique(x.strike.to_numpy(), return_inverse=True)
        a = np.full((len(strikes), 4, MINUTES), np.nan)
        for k, c in enumerate(("open", "high", "low", "close")):
            a[idx, k, minute[m]] = x[c].to_numpy(float)
        out[side] = (strikes, a)
    return out


def pick(strikes, cube, minute, target, max_gap):
    """Strike whose premium at the signal close is nearest the target. Returns (index, premium) or None."""
    if not len(strikes):
        return None
    p = cube[:, 3, minute]
    if np.isnan(p).all():
        return None
    k = int(np.nanargmin(np.abs(p - target)))
    return (k, p[k]) if abs(p[k] - target) / target * 100 <= max_gap else None


def backtest(spot1, feats, sigs, day_iter, cfg):
    first, lastent, off = (hhmm(cfg[k]) for k in ("first_entry", "last_entry", "square_off"))
    slip = cfg["slippage_pct_per_side"] / 100
    exits, rows, cover = cfg["exits"], [], []
    by_day = {d: np.flatnonzero((feats.day == d).to_numpy()) for d in feats.day.unique()}
    spot_days = dict(list(spot1.groupby(spot1.ts.dt.normalize())))
    for d, g in day_iter:
        if d not in by_day or d not in spot_days:
            continue
        s = spot_days[d]
        mi = (s.ts.dt.hour * 60 + s.ts.dt.minute - 555).to_numpy()
        S = np.full((4, MINUTES), np.nan)
        for k, c in enumerate(("open", "high", "low", "close")):
            S[k, mi] = s[c].to_numpy(float)
        cubes = day_cube(g)
        bars = by_day[d]
        bmin = ((feats.index[bars] - d).total_seconds() // 60 - 555).astype(int) + 4      # last minute inside the candle
        lot = asof(LOTS, d) * cfg["lots"]
        picks, done, skipped = {}, {}, 0

        def entry_for(div, side, m):
            key = (div, side, m)
            if key not in picks:
                strikes, cube = cubes[side]
                r = None
                if m + 1 < MINUTES and not np.isnan(S[3, m]) and not np.isnan(S[0, m + 1]):
                    t = S[3, m] / div
                    k = pick(strikes, cube, m, t, cfg["max_premium_gap_pct"])
                    if k and not np.isnan(cube[k[0], 0, m + 1]):
                        r = (k[0], int(strikes[k[0]]), t, k[1], cube[k[0], 0, m + 1])
                picks[key] = r
            return picks[key]

        for sid, (ce, pe, *own) in sigs.items():
            order = [(int(m), "CE" if ce[b] else "PE", b) for b, m in zip(bars, bmin)
                     if (ce[b] or pe[b]) and first <= m + 1 <= lastent]
            if not order:
                continue
            for div in cfg["premium_divisors"]:
                for xi, x in enumerate(exits):
                    if x["on"] == "chart" and not own:
                        continue
                    free, n, lost = -1, 0, 0
                    for m, side, b in order:
                        if n >= cfg["max_trades_per_day"] or lost >= cfg["max_consecutive_losses"]:
                            break
                        if m < free:
                            continue
                        e = entry_for(div, side, m)
                        if e is None:
                            skipped += 1
                            continue
                        key = (div, side, m, xi, sid if x["on"] == "chart" else "")
                        way, sl, tgt = (1.0 if side == "CE" else -1.0), x.get("sl"), x.get("tgt")
                        if x["on"] == "chart":
                            ref = S[0, m + 1]
                            sl, tgt = (ref - own[0][b]) / ref * 100 * way, (own[1][b] - ref) / ref * 100 * way
                            if sl <= 0 or tgt <= 0:          # opened beyond the stop or target: no trade
                                continue
                        if key not in done:
                            k, strike, target, seen, raw = e
                            A = cubes[side][1][k]
                            buy = raw * (1 + slip)
                            j, px, why = run_exit(A[0], A[1], A[2], A[3], m + 1, off, buy, way,
                                                  float(sl), float(tgt), x["trail"], x.get("breakeven", False), x["on"] != "premium",
                                                  S[0], S[1], S[2], S[0, m + 1])
                            sell = px * (1 - slip)
                            gross = (sell - buy) * lot
                            c = costs(buy, sell, lot, d, cfg["brokerage_per_order"])
                            done[key] = (side, strike, round(S[3, m], 2), round(target, 2), round(float(seen), 2), m + 1, round(buy, 2),
                                         int(j), round(sell, 2), REASONS[why], lot, gross, c, gross - c)
                        t = done[key]
                        rows.append((d, sid, div, x["name"], *t))
                        free, n, lost = t[7], n + 1, (lost + 1 if t[-1] < 0 else 0)
        cover.append((d, len(s), len(cubes["CE"][0]), len(cubes["PE"][0]), skipped))
    cols = ["date", "id", "divisor", "exit", "side", "strike", "nifty", "target_premium", "premium_at_signal", "entry_min",
            "buy", "exit_min", "sell", "reason", "qty", "gross", "costs", "net"]
    t = pd.DataFrame(rows, columns=cols)
    for c in ("entry", "exit"):
        v = t.pop(f"{c}_min") + 555
        t.insert(t.columns.get_loc("buy" if c == "entry" else "sell"), f"{c}_time",
                 (v // 60).astype(str).str.zfill(2) + ":" + (v % 60).astype(str).str.zfill(2))
    return t, pd.DataFrame(cover, columns=["date", "spot_minutes", "ce_strikes", "pe_strikes", "signals_without_premium"])
