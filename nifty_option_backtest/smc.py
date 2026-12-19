"""CPR + SMC entries with their own stop-loss and target on the NIFTY chart. Same rules as CPR_SMC_NIFTY.pine.

The PE side is the CE side on prices multiplied by -1, so both sides share one set of rules.
"""
import numpy as np

LIFE = 12            # candles a sweep, and later a gap, stays valid (1 hour)
BODY = .6            # break candle: body at least 60% of its range, and range at least 1 ATR
BUFFER = .1          # stop this many ATR beyond the gap
MIN_STOP = .5        # stop never closer than this many ATR
MIN_RR = 1.5

RULES = {
    "C01": ("CPR breakout only", "Close crosses above TC", "Close crosses below BC", None, None),
    "C02": ("CPR + SMC (sweep, break, gap retest)",
            "Sweep of swing/previous-day low; strong close above TC and swing high leaving a gap; retest; green close above gap",
            "Sweep of swing/previous-day high; strong close below BC and swing low leaving a gap; retest; red close below gap", None, None),
    "C03": ("CPR + SMC without sweep", "As C02 without the sweep", "As C02 without the sweep", None, None),
    "C04": ("CPR retest with trend (easy)",
            "Structure up; candle touches TC area, closes green above TC with body 50%+; stop under last 3 lows",
            "Structure down; candle touches BC area, closes red below BC with body 50%+; stop over last 3 highs", None, None),
}


def side_arrays(f, s):
    g = lambda k: f[k].to_numpy(float)
    if s > 0:
        return [g(k) for k in ("open", "high", "low", "close", "tc", "bc", "pdl", "r1", "r2", "r3")]
    return [-g(k) for k in ("open", "low", "high", "close", "bc", "tc", "pdh", "s1", "s2", "s3")]


def levels(c, stop, atr, targets):
    """Stop and target for an entry at close c, or None when the reward is under MIN_RR."""
    stop = min(stop - BUFFER * atr, c - MIN_STOP * atr)
    goal = next((t for t in targets if t > c), None)
    return (stop, goal) if goal is not None and goal - c >= MIN_RR * (c - stop) else None


def plain(f, s):
    o, h, l, c, tc, bc, _, *R = side_arrays(f, s)
    bar, atr, out = f.bar.to_numpy(), f.atr.to_numpy(float), {}
    for i in range(1, len(c)):
        if bar[i] >= 1 and c[i] > tc[i] and c[i - 1] <= tc[i]:
            x = levels(c[i], bc[i], atr[i], [r[i] for r in R])
            if x:
                out[i] = x
    return out


def smc(f, s, need_sweep, log=lambda i, t: None):
    o, h, l, c, tc, bc, pdl, *R = side_arrays(f, s)
    bar, atr, out = f.bar.to_numpy(), f.atr.to_numpy(float), {}
    lo = hi = hi1 = np.nan                                         # last confirmed swing low / high
    sweep = sweep1 = -999
    on = touched = False
    top = bot = low = np.nan
    born = 0
    for i in range(4, len(c)):
        if bar[i] == 0:
            sweep, on = -999, False
        hi1, sweep1 = hi, sweep                                    # as known on the previous candle
        j = i - 2                                                  # a swing needs 2 candles on each side
        if l[j] < l[j - 1] and l[j] < l[j - 2] and l[j] <= l[j + 1] and l[j] <= l[i]:
            lo = l[j]
        if h[j] > h[j - 1] and h[j] > h[j - 2] and h[j] >= h[j + 1] and h[j] >= h[i]:
            hi = h[j]
        if (l[i] < lo and c[i] > lo) or (l[i] < pdl[i] and c[i] > pdl[i]):
            sweep = i
        b = i - 1
        size = h[b] - l[b]
        if (bar[i] >= 2 and l[i] > h[i - 2] and size >= atr[b] and c[b] - o[b] >= BODY * size and c[b] > tc[i] and c[b] > hi1
                and (not need_sweep or b - sweep1 <= LIFE)):
            on, touched, top, bot, low, born = True, False, l[i], h[i - 2], np.inf, i
            log(i, f"gap {abs(bot):.1f} to {abs(top):.1f}")
        elif on:
            if i - born > LIFE or c[i] < bot:
                on = False
                log(i, "gap ended: " + ("no retest entry within an hour" if c[i] >= bot else "price closed through it"))
            else:
                touched = touched or l[i] <= top
                if touched:
                    low = min(low, l[i])
                    if c[i] > top and c[i] > o[i] and c[i] > tc[i]:
                        on = False
                        x = levels(c[i], min(bot, low), atr[i], [r[i] for r in R])
                        risk, left = c[i] - min(min(bot, low) - BUFFER * atr[i], c[i] - MIN_STOP * atr[i]), [abs(r[i]) for r in R if r[i] > c[i]][:1]
                        log(i, f"entry at {abs(c[i]):.1f}, risk {risk:.1f}, next pivot {left}: " + ("SIGNAL" if x else "skipped, target too near"))
                        if x:
                            out[i] = x
    return out


def easy(f, s, log=lambda i, t: None):
    """No sweep and no gap needed. Structure = which side of the last confirmed swing price closed beyond last."""
    o, h, l, c, tc, bc, _, *R = side_arrays(f, s)
    bar, atr, out = f.bar.to_numpy(), f.atr.to_numpy(float), {}
    lo = hi = np.nan
    trend, last = 0, -999
    for i in range(4, len(c)):
        j = i - 2
        if l[j] < l[j - 1] and l[j] < l[j - 2] and l[j] <= l[j + 1] and l[j] <= l[i]:
            lo = l[j]
        if h[j] > h[j - 1] and h[j] > h[j - 2] and h[j] >= h[j + 1] and h[j] >= h[i]:
            hi = h[j]
        trend = 1 if c[i] > hi else -1 if c[i] < lo else trend
        if bar[i] >= 2 and c[i] > tc[i] and l[i] <= tc[i] + .25 * atr[i]:
            log(i, f"at CPR edge, close {abs(c[i]):.1f}, structure {trend}, last swing {abs(hi):.1f}, body {(c[i] - o[i]) / (h[i] - l[i]):.2f}, atr {atr[i]:.1f}, low3 {abs(min(l[i - 2:i + 1])):.1f}")
        if (bar[i] >= 2 and trend == 1 and i - last > 3 and c[i] > tc[i] and l[i] <= tc[i] + .25 * atr[i]
                and c[i] - o[i] >= .5 * (h[i] - l[i]) and c[i] > o[i]):
            last = i
            stop = min(min(l[i - 2:i + 1]) - BUFFER * atr[i], c[i] - MIN_STOP * atr[i])
            goal = next((r[i] for r in R if r[i] - c[i] >= MIN_RR * (c[i] - stop)), None)      # nearest pivot far enough
            if goal is not None:
                out[i] = (stop, goal)
    return out


def explain(f, day):
    """Every strong candle of one day and the C02 rule that stopped it. For the log."""
    x = f[f.day == day]
    f = f[f.day <= day]
    name = lambda i: f"{f.index[i]:%H:%M}"
    is_day = (f.day == day).to_numpy()
    say = lambda i, t: is_day[i] and print(f"  TRACE {name(i)} {t}")
    smc(f, 1, True, lambda i, t: say(i, "CE strict: " + t))
    smc(f, 1, False, lambda i, t: say(i, "CE balanced: " + t))
    smc(f, -1, False, lambda i, t: say(i, "PE balanced: " + t))
    easy(f, 1, lambda i, t: say(i, "CE easy: " + t))
    easy(f, -1, lambda i, t: say(i, "PE easy: " + t))
    print(f"EXPLAIN {day:%d-%b}: TC {x.tc.iloc[0]:.1f} BC {x.bc.iloc[0]:.1f} R1 {x.r1.iloc[0]:.1f} S1 {x.s1.iloc[0]:.1f}, "
          f"previous high {x.pdh.iloc[0]:.1f} low {x.pdl.iloc[0]:.1f}")
    for k in range(1, len(x) - 1):
        p, b, n = x.iloc[k - 1], x.iloc[k], x.iloc[k + 1]
        size, body = b.high - b.low, b.close - b.open
        if abs(body) < BODY * size or size < .7 * b.atr:
            continue
        s = 1 if body > 0 else -1
        gap = (n.low - p.high) if s > 0 else (p.low - n.high)
        print(f"  {x.index[k]:%H:%M} {'up' if s > 0 else 'down'} close {b.close:.1f} size/ATR {size / b.atr:.2f} | "
              f"beyond CPR {bool(b.close > b.tc if s > 0 else b.close < b.bc)} | gap {gap:.1f}")


def build(f):
    """id -> (ce, pe, stop, target): two signal arrays and two NIFTY price arrays."""
    made = {}
    for sid, fn in {"C01": plain, "C02": lambda f, s: smc(f, s, True), "C03": lambda f, s: smc(f, s, False), "C04": easy}.items():
        ce, pe = np.zeros(len(f), bool), np.zeros(len(f), bool)
        stop, goal = np.full(len(f), np.nan), np.full(len(f), np.nan)
        for s, sig in ((1, ce), (-1, pe)):
            for i, (a, b) in fn(f, s).items():
                sig[i], stop[i], goal[i] = True, s * a, s * b
        made[sid] = (ce, pe, stop, goal)
    return made
