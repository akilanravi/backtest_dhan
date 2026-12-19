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


def smc(f, s, need_sweep):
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
        elif on:
            if i - born > LIFE or c[i] < bot:
                on = False
            else:
                touched = touched or l[i] <= top
                if touched:
                    low = min(low, l[i])
                    if c[i] > top and c[i] > o[i] and c[i] > tc[i]:
                        on = False
                        x = levels(c[i], min(bot, low), atr[i], [r[i] for r in R])
                        if x:
                            out[i] = x
    return out


def build(f):
    """id -> (ce, pe, stop, target): two signal arrays and two NIFTY price arrays."""
    made = {}
    for sid, fn in {"C01": plain, "C02": lambda f, s: smc(f, s, True), "C03": lambda f, s: smc(f, s, False)}.items():
        ce, pe = np.zeros(len(f), bool), np.zeros(len(f), bool)
        stop, goal = np.full(len(f), np.nan), np.full(len(f), np.nan)
        for s, sig in ((1, ce), (-1, pe)):
            for i, (a, b) in fn(f, s).items():
                sig[i], stop[i], goal[i] = True, s * a, s * b
        made[sid] = (ce, pe, stop, goal)
    return made
