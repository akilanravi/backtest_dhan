"""The 96 strategies from 96_Intraday_Trading_Strategies_Master.xlsx, on the NIFTY spot 5-minute chart.

strategies.csv is a copy of the Excel rules. Each rule is three phrases joined by ";" (trend; momentum; trigger).
WORDS below turns every phrase into code, so a changed or unknown phrase stops the run instead of being ignored.

A signal fires on the candle where all three phrases first become true together, and can fire again only after
they stop being true. The option is bought in the next minute, so a rule never sees the future.
"""
import csv
from pathlib import Path

import numpy as np
import pandas as pd

import smc


def rma(s, n):
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def supertrend(h, l, c, atr, k):
    mid, a = ((h + l) / 2).to_numpy(), atr.to_numpy()
    c = c.to_numpy()
    ub, lb = mid + k * a, mid - k * a
    d, line = np.zeros(len(c)), np.full(len(c), np.nan)
    started = False
    for i in range(1, len(c)):
        if np.isnan(a[i]):
            continue
        if not started:
            d[i], started = 1, True
        else:
            if not (ub[i] < ub[i - 1] or c[i - 1] > ub[i - 1]):
                ub[i] = ub[i - 1]
            if not (lb[i] > lb[i - 1] or c[i - 1] < lb[i - 1]):
                lb[i] = lb[i - 1]
            d[i] = (-1 if c[i] < lb[i] else 1) if d[i - 1] == 1 else (1 if c[i] > ub[i] else -1)
        line[i] = lb[i] if d[i] == 1 else ub[i]
    return d, line


def parabolic(h, l, step=.02, top=.2):
    """Parabolic SAR. Returns the dot for each candle, already switched sides if that candle hit it."""
    out = np.full(len(h), np.nan)
    if len(h) < 2:
        return out
    long, af, ep, sar = h[1] >= h[0], step, (h[1] if h[1] >= h[0] else l[1]), (l[0] if h[1] >= h[0] else h[0])
    out[1] = sar
    for i in range(2, len(h)):
        sar += af * (ep - sar)
        sar = min(sar, l[i - 1], l[i - 2]) if long else max(sar, h[i - 1], h[i - 2])
        if (l[i] < sar) if long else (h[i] > sar):
            long, sar, af = not long, ep, step
            ep = h[i] if long else l[i]
        elif (h[i] > ep) if long else (l[i] < ep):
            ep, af = (h[i] if long else l[i]), min(top, af + step)
        out[i] = sar
    return out


def confirmed(f):
    """Supertrend 50% rule. +1 / -1 while a Supertrend leg is confirmed, else 0.

    Candle 1 flips Supertrend. Candle 2 must close beyond 50% of candle 1 (wicks included). If it does not, the leg
    is confirmed later by a retest: a wick within 0.25 ATR of the Supertrend line that closes in the trend's direction.
    """
    st, mid = f.st.to_numpy(), ((f.high + f.low) / 2).to_numpy()
    o, h, l, c, line, atr = (f[k].to_numpy() for k in ("open", "high", "low", "close", "stl", "atr10"))
    out, ok, flip = np.zeros(len(f)), False, -1
    for i in range(1, len(f)):
        if st[i] == 0:
            continue
        if st[i] != st[i - 1]:
            ok, flip = False, i
        elif not ok:
            s = st[i]
            if i == flip + 1:
                ok = (c[i] - mid[flip]) * s > 0
            else:
                ok = ((l[i] <= line[i] + .25 * atr[i]) if s > 0 else (h[i] >= line[i] - .25 * atr[i])) and (c[i] - o[i]) * s > 0
        out[i] = st[i] if ok else 0
    return out


def features(m1, daily=None):
    """1-minute spot -> 5-minute candles with every indicator the rules use.

    daily: official daily candles (date, high, low, close) for CPR and pivots. NIFTY's official close is not its last trade.
    """
    f = m1.set_index("ts").resample("5min").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna(subset=["open"])
    h, l, c = f.high, f.low, f.close
    day = pd.Series(f.index.normalize(), index=f.index)
    f["day"], f["bar"] = day, f.groupby(day).cumcount()
    for n in (9, 21):
        f[f"ema{n}"] = ema(c, n)
    pc = c.shift()
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    f["atr"], f["atr10"] = rma(tr, 14), rma(tr, 10)
    ch = c.diff()
    f["rsi"] = 100 - 100 / (1 + rma(ch.clip(lower=0), 14) / rma(-ch.clip(upper=0), 14))
    pu, pd_ = h.diff(), -l.diff()
    f["pdi"] = 100 * rma(pu.where((pu > pd_) & (pu > 0), 0.0), 14) / f.atr
    f["mdi"] = 100 * rma(pd_.where((pd_ > pu) & (pd_ > 0), 0.0), 14) / f.atr
    f["adx"] = rma(100 * (f.pdi - f.mdi).abs() / (f.pdi + f.mdi), 14)
    f["macd"] = ema(c, 12) - ema(c, 26)
    f["macds"] = ema(f.macd, 9)
    sd, mid = c.rolling(20).std(ddof=0), c.rolling(20).mean()
    f["bbu"], f["bbl"] = mid + 2 * sd, mid - 2 * sd
    lo, hi = f.rsi.rolling(14).min(), f.rsi.rolling(14).max()
    f["k"] = (100 * (f.rsi - lo) / (hi - lo).replace(0, np.nan)).rolling(3).mean()
    f["d"] = f.k.rolling(3).mean()
    tp = (h + l + c) / 3
    dev = np.lib.stride_tricks.sliding_window_view(tp.to_numpy(), 20)
    mad = np.r_[np.full(19, np.nan), np.abs(dev - dev.mean(axis=1, keepdims=True)).mean(axis=1)]
    f["cci"] = (tp - tp.rolling(20).mean()) / (.015 * pd.Series(mad, f.index).replace(0, np.nan))
    f["sar"] = parabolic(h.to_numpy(), l.to_numpy())
    f["st"], f["stl"] = supertrend(h, l, c, f.atr10, 2)
    f["st50"] = confirmed(f)
    f["vwap"] = (tp * f.volume).groupby(day).cumsum() / f.volume.groupby(day).cumsum().replace(0, np.nan)
    f["orh"] = h.where(f.bar < 3).groupby(day).transform("max").where(f.bar >= 3)
    f["orl"] = l.where(f.bar < 3).groupby(day).transform("min").where(f.bar >= 3)
    x = f.groupby(day).agg(H=("high", "max"), L=("low", "min"), C=("close", "last"))
    if daily is not None:
        x = x.assign(**{k: daily.set_index("date")[c].reindex(x.index).fillna(x[k]) for k, c in {"H": "high", "L": "low", "C": "close"}.items()})
    x = x.shift()
    P, B = (x.H + x.L + x.C) / 3, (x.H + x.L) / 2
    tc, bc = np.maximum(B, 2 * P - B), np.minimum(B, 2 * P - B)
    width = (tc - bc) / P
    narrow = (width <= width.rolling(20, min_periods=5).median()).astype(float)
    for k, v in {"tc": tc, "bc": bc, "r1": 2 * P - x.L, "s1": 2 * P - x.H, "narrow": narrow,
                 "r2": P + x.H - x.L, "s2": P - x.H + x.L, "r3": x.H + 2 * (P - x.L), "s3": x.L - 2 * (x.H - P), "pdh": x.H, "pdl": x.L}.items():
        f[k] = day.map(v)
    return f


WORDS = {
    # Trend
    "ADX(14) > 22 & DI+ > DI-": lambda f: (f.adx > 22) & (f.pdi > f.mdi),
    "ADX(14) > 22 & DI- > DI+": lambda f: (f.adx > 22) & (f.mdi > f.pdi),
    "ST(10,2) Bullish (50% Retest)": lambda f: f.st50 == 1,
    "ST(10,2) Bearish (50% Retest)": lambda f: f.st50 == -1,
    "EMA 9 > EMA 21 & Rising": lambda f: (f.ema9 > f.ema21) & (f.ema9 > f.ema9.shift()),
    "EMA 9 < EMA 21 & Falling": lambda f: (f.ema9 < f.ema21) & (f.ema9 < f.ema9.shift()),
    "Price > PSAR (0.02, 0.2)": lambda f: f.close > f.sar,
    "Price < PSAR (0.02, 0.2)": lambda f: f.close < f.sar,
    # Momentum
    "RSI > 55": lambda f: f.rsi > 55,
    "RSI < 45": lambda f: f.rsi < 45,
    "K > D & > 20": lambda f: (f.k > f.d) & (f.k > 20),
    "K < D & < 80": lambda f: (f.k < f.d) & (f.k < 80),
    "CCI > +100": lambda f: f.cci > 100,
    "CCI < -100": lambda f: f.cci < -100,
    "MACD > Signal": lambda f: f.macd > f.macds,
    "MACD < Signal": lambda f: f.macd < f.macds,
    # Trigger. Narrow CPR = today's CPR width is at or below the middle value of the last 20 days
    "Close > TC (Narrow CPR)": lambda f: (f.close > f.tc) & (f.narrow == 1),
    "Close < BC (Narrow CPR)": lambda f: (f.close < f.bc) & (f.narrow == 1),
    "Close > R1": lambda f: f.close > f.r1,
    "Close < S1": lambda f: f.close < f.s1,
    "Close > Upper BB (20,2)": lambda f: f.close > f.bbu,
    "Close < Lower BB (20,2)": lambda f: f.close < f.bbl,
    "Touch & Close > VWAP": lambda f: (f.low <= f.vwap) & (f.close > f.vwap),
    "Touch & Close < VWAP": lambda f: (f.high >= f.vwap) & (f.close < f.vwap),
    "Break 15m High": lambda f: f.close > f.orh,
    "Break 15m Low": lambda f: f.close < f.orl,
    "Retest & Hold EMA9": lambda f: (f.close.shift() > f.ema9.shift()) & (f.low <= f.ema9) & (f.close > f.ema9),
    "Reject below EMA9": lambda f: (f.close.shift() < f.ema9.shift()) & (f.high >= f.ema9) & (f.close < f.ema9),
}

# id -> name, CE rule, PE rule, SL %, target %
RULES = {r["id"]: (r["name"], r["ce"], r["pe"], float(r["sl_pct"]), float(r["tgt_pct"]))
         for r in csv.DictReader(open(Path(__file__).with_name("strategies.csv"), encoding="utf-8"))}
RULES["ST50"] = ("Supertrend 50% alone", "ST(10,2) Bullish (50% Retest)", "ST(10,2) Bearish (50% Retest)", .5, 1.0)
RULES.update(smc.RULES)
RULES["RANDOM"] = ("Random entry (benchmark)", "Coin flip", "Coin flip", .5, 1.0)


def signals(f):
    made = {}

    def true(rule):
        ok = np.ones(len(f), bool)
        for w in (x.strip() for x in rule.split(";")):
            if w not in WORDS:
                raise ValueError(f"Unknown rule in strategies.csv: {w!r}")
            if w not in made:
                made[w] = WORDS[w](f).fillna(False).to_numpy(bool)
            ok &= made[w]
        # Bar 2 closes at 09:30, the first allowed entry. A rule already true by then fires there, once.
        ok &= (f.bar >= 2).to_numpy()
        return ok & ~np.r_[False, ok[:-1]]
    r = np.random.default_rng(7).random(len(f))
    own = smc.build(f)          # these four-part entries also carry their own stop and target
    return {sid: own[sid] if sid in own else (r < .02, r > .98) if sid == "RANDOM" else (true(ce), true(pe))
            for sid, (_, ce, pe, _, _) in RULES.items()}
