import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import dhan_data as dd
import engine
import strategies
from report import build
from strategies import RULES, WORDS, features, signals

N = engine.MINUTES
cdf = np.vectorize(lambda x: .5 * (1 + math.erf(x / 2 ** .5)))


def market(days=30, seed=1):
    """Made-up prices, only for checking the code."""
    rng = np.random.default_rng(seed)
    px, spot, opts = 25000.0, [], {}
    for n, d in enumerate(pd.bdate_range("2026-01-05", periods=days)):
        ts = d + pd.to_timedelta(np.arange(555, 555 + N), "min")
        c = px * np.exp(np.cumsum(rng.normal(0, .00035, N)))
        o = np.r_[px, c[:-1]]
        px = c[-1]
        spot.append(pd.DataFrame({"ts": ts, "open": o, "high": np.maximum(o, c) + 2, "low": np.minimum(o, c) - 2, "close": c, "volume": 1000}))
        T = ((4 - n % 5) + 1 - np.arange(N) / N) / 252
        v = .13 * np.sqrt(T)
        parts = []
        for k in range(-10, 11):
            K = np.round(c / 50) * 50 + 50 * k
            def price(S, side):
                d1 = np.log(S / K) / v + v / 2
                call = S * cdf(d1) - K * cdf(d1 - v)
                return np.maximum(.05, call if side == "CE" else call - S + K)
            for side in ("CE", "PE"):
                a, b = price(o, side), price(c, side)
                parts.append(pd.DataFrame({"ts": ts, "open": a, "high": np.maximum(a, b) * 1.002, "low": np.minimum(a, b) * .998,
                                           "close": b, "strike": K.astype(int), "spot": c, "side": side}))
        opts[d] = pd.concat(parts)
    return pd.concat(spot, ignore_index=True), opts


@pytest.fixture(scope="module")
def result():
    cfg = json.load(open(ROOT / "config.json"))
    spot, opts = market()
    f = features(spot)
    t, c = engine.backtest(spot, f, signals(f), opts.items(), cfg)
    return cfg, spot, opts, f, t, c


def call(o, h, l, c, sl=20, tgt=40, trail=False, be=False):
    z = lambda v: np.array(v, float)
    n = len(o)
    return engine.run_exit(z(o), z(h), z(l), z(c), 0, n - 1, 100.0, 1.0, float(sl), float(tgt), trail, be, False, z(o), z(h), z(l), 100.0)


def test_exits():
    assert call([100, 100], [101, 141], [99, 99], [100, 139])[1:] == (140, 0)
    assert call([100, 100], [101, 145], [99, 79], [100, 100])[1:] == (80, 1)          # both touched: the stop wins
    assert call([100, 70], [101, 75], [99, 65], [100, 72])[1:] == (70, 1)             # gap below the stop fills at the open
    i, px, why = call([100, 130, 165, 150], [101, 160, 170, 151], [99, 130, 160, 140], [100, 160, 165, 145], trail=True)
    assert (i, px, why) == (3, 150, 2)                                               # peak 170 - 20 = 150
    i, px, why = call([100, 110, 105], [101, 121, 106], [99, 109, 95], [100, 112, 96], be=True)
    assert (i, px, engine.REASONS[why]) == (2, 100, "BREAKEVEN STOP")
    assert call([100] * 3, [101] * 3, [99] * 3, [100] * 3)[2] == 3


def test_spot_put_stop_fills_next_minute():
    z = lambda *v: np.array(v, float)
    r = engine.run_exit(z(100, 90, 80), z(100, 90, 80), z(100, 90, 80), z(100, 90, 80), 0, 2, 100., -1., .5, 1., False, False, True,
                        z(25000, 25100, 25200), z(25000, 25150, 25200), z(25000, 25100, 25200), 25000.)
    assert r == (2, 80, 1)


def test_pick_nearest_premium():
    cube = np.full((3, 4, N), np.nan)
    cube[:, 3, 10] = [310, 262, 215]
    assert engine.pick(np.array([24800, 24850, 24900]), cube, 10, 250, 20) == (1, 262)
    assert engine.pick(np.array([24800, 24850, 24900]), cube, 10, 100, 20) is None


def test_strike_is_really_nearest(result):
    _, _, opts, _, t, _ = result
    assert len(t) > 500
    for r in t.sample(40, random_state=1).itertuples():
        assert abs(r.target_premium - r.nifty / 100) < .02
        g = opts[r.date]
        before = r.date + pd.Timedelta(r.entry_time + ":00") - pd.Timedelta(minutes=1)
        x = g[(g.ts == before) & (g.side == r.side)].close
        assert abs(abs(r.premium_at_signal - r.target_premium) - (x - r.target_premium).abs().min()) < .03


def test_limits(result):
    cfg, *_, t, _ = result
    k = t.groupby(["date", "id", "exit"])
    assert k.size().max() <= cfg["max_trades_per_day"]
    assert (t.exit_time <= cfg["square_off"]).all() and (t.entry_time >= cfg["first_entry"]).all()
    s = t.sort_values(["id", "exit", "date", "entry_time"])
    g = s.groupby(["id", "exit", "date"])
    prev = g.exit_time.shift()
    assert (s.entry_time[prev.notna()] >= prev.dropna()).all()


def test_no_future_data(result):
    _, spot, _, f, _, _ = result
    full, cut = signals(f), len(f) * 2 // 3
    part = signals(features(spot[spot.ts < f.index[cut]]))
    for sid in full:
        if sid != "RANDOM":
            for x, y in zip(full[sid], part[sid]):
                assert np.array_equal(x[:cut], y, equal_nan=x.dtype.kind == "f"), sid


def test_two_losses_stop_the_day(result):
    t = result[4]
    for _, g in t.groupby(["date", "id", "exit"]):
        lost = (g.net < 0).tolist()
        assert not any(lost[i] and lost[i + 1] for i in range(len(lost) - 2))


def test_all_96_rules(result):
    _, _, _, f, t, _ = result
    ids = [k for k in RULES if k[0] == "S" and k != "ST50"]
    assert ids == [f"S{i:02d}" for i in range(1, 97)]
    assert len({v[1] for k, v in RULES.items() if k in ids}) == 96
    used = {w.strip() for k, v in RULES.items() if k[0] == "S" for r in v[1:3] for w in r.split(";")}
    assert used == set(WORDS)
    sig = signals(f)
    for sid in ids:
        for s, rule in zip(sig[sid], RULES[sid][1:3]):
            for w in rule.split(";"):
                assert WORDS[w.strip()](f)[s].all(), (sid, w)
    for w in WORDS:
        assert WORDS[w](f).any(), w


def test_parabolic_sar_side():
    h = np.r_[np.arange(10., 40), np.arange(39., 5, -1)]
    s = strategies.parabolic(h, h - 1)
    assert (s[5:28] < h[5:28] - 1).all() and (s[-15:] > h[-15:]).all()


def test_smc_levels(result):
    cfg, _, _, f, t, _ = result
    sig = signals(f)
    for sid in ("C01", "C03", "C04"):
        ce, pe, stop, goal = sig[sid]
        assert ce.sum() and pe.sum()
        c = f.close.to_numpy()
        assert (stop[ce] < c[ce]).all() and (goal[ce] - c[ce] >= 1.5 * (c[ce] - stop[ce]) - 1e-9).all()
        assert (stop[pe] > c[pe]).all() and (c[pe] - goal[pe] >= 1.5 * (stop[pe] - c[pe]) - 1e-9).all()
    assert set(t[t.exit.str.startswith("CHART")].id) <= {"C01", "C02", "C03", "C04"}


def test_smc_textbook_call():
    """The drawing: sweep, strong break leaving a gap, retest, green close. And its exact mirror for the put."""
    o = [105, 104, 102, 101, 102, 103, 102, 101, 99.5, 101, 106, 107, 105.5, 106.5]
    c = [104, 102, 101, 102, 103, 102, 101, 100, 101, 106, 107, 105.5, 104.6, 108]
    h = [105.5, 104.5, 102.5, 102.5, 103.5, 103.2, 102.2, 101.2, 101.5, 106.5, 107.5, 107.2, 106, 108.5]
    l = [103.5, 101.5, 99.8, 100.5, 101.5, 101.5, 100.5, 99.9, 98.5, 100.8, 104.5, 105.2, 104, 106]
    c[12], o[13], l[13] = 104.6, 104.8, 104.2
    f = pd.DataFrame({"open": o, "high": h, "low": l, "close": c})
    f = f.assign(bar=range(len(f)), atr=2., tc=104., bc=103., pdl=95., pdh=130., r1=125., r2=130., r3=140., s1=80., s2=70., s3=60.)
    got = strategies.smc.smc(f, 1, True)
    assert list(got) == [13]
    stop, goal = got[13]
    assert goal == 125 and stop == pytest.approx(101.5 - .2)
    m = f.assign(open=-f.open, close=-f.close, high=-f.low, low=-f.high, tc=-f.bc, bc=-f.tc, pdh=-f.pdl, pdl=-f.pdh,
                 s1=-f.r1, s2=-f.r2, s3=-f.r3, r1=-f.s1, r2=-f.s2, r3=-f.s3)
    assert strategies.smc.smc(m, -1, True) == got


def test_official_daily_close_is_used():
    spot, _ = market(4)
    d = pd.DataFrame({"date": spot.ts.dt.normalize().unique()}).assign(high=25100., low=24900., close=25060.)
    f = features(spot, d)
    assert f.r1.dropna().iloc[-1] == pytest.approx(2 * (25100 + 24900 + 25060) / 3 - 24900)


def test_lots_and_stt():
    D = pd.Timestamp
    assert [engine.asof(engine.LOTS, D(x)) for x in ("2022-01-03", "2024-06-03", "2025-06-02", "2026-01-05")] == [50, 25, 75, 65]
    assert engine.asof(engine.STT, D("2026-04-01")) == .15
    assert 55 < engine.costs(250, 250, 65, D("2026-05-01"), 20) < 95


def test_report(result, tmp_path):
    cfg, *_, t, c = result
    r, top = build(t, c, cfg, tmp_path)
    assert (tmp_path / "NIFTY_Option_Backtest.xlsx").stat().st_size > 10000
    assert r.net_rs.sum() == pytest.approx(t.net.sum())
    assert len(top) == top.id.nunique() <= 10


def test_download(monkeypatch, tmp_path):
    monkeypatch.setattr(dd, "DATA", tmp_path)
    spot, opts = market(12)
    epoch = lambda ts: ((ts - pd.Timedelta(hours=5, minutes=30) - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).tolist()
    calls = []

    def fake(path, b):
        calls.append(b)
        lo, hi = pd.Timestamp(b["fromDate"][:10]), pd.Timestamp(b["toDate"][:10])
        if path == "rollingoption":
            assert (hi - lo).days <= 1, "Dhan refuses longer ranges"
            hi += pd.Timedelta(days=1)
        if path == "intraday":
            x = spot[(spot.ts >= lo) & (spot.ts < hi)]
            return {"timestamp": epoch(x.ts), **{c: x[c].tolist() for c in dd.COLS[:5]}}
        side, off = {"CALL": "CE", "PUT": "PE"}[b["drvOptionType"]], int(b["strike"][3:] or 0) * 50
        x = pd.concat(opts.values())
        x = x[(x.ts >= lo) & (x.ts < hi) & (x.side == side) & (x.strike == np.round(x.spot / 50) * 50 + off)]
        return {"data": {side.lower(): {"timestamp": epoch(x.ts), "volume": [1] * len(x), "oi": [1] * len(x),
                                        **{c: x[c].tolist() for c in ("open", "high", "low", "close", "strike", "spot")}}}}
    monkeypatch.setattr(dd, "post", fake)
    monkeypatch.setattr(dd, "check_expiry", lambda d: None)
    monkeypatch.setattr(dd, "FAR", range(4, 11))
    assert dd.download("2026-01-05", "2026-01-20")
    got = dd.load_spot("2026-01-05", "2026-01-20")
    assert got.ts.dt.date.nunique() == 12 and got.ts.min().strftime("%H:%M") == "09:15"
    day, g = next(iter(dd.option_days("2026-01-05", "2026-01-20")))
    want = opts[day]
    k = (want.strike - np.round(want.spot / 50) * 50) / 50 * np.where(want.side == "CE", 1, -1)
    near = want[k <= 3]
    assert len(g) >= len(near) and set(g.side) == {"CE", "PE"}
    m = near.merge(g, on=["ts", "side", "strike"], suffixes=("", "_got"))
    assert len(m) == len(near) and np.allclose(m.close, m.close_got, rtol=1e-5)
    n = len(calls)
    dd.download("2026-01-05", "2026-01-20")
    assert len(calls) == n                                                          # cached, no second download


def test_expiry_check(monkeypatch):
    def fake(last):
        return lambda d, *_: pd.DataFrame({"ts": [d + pd.Timedelta(hours=15, minutes=29)], "close": [last], "spot": [25010.], "strike": [25000]})
    days = list(pd.bdate_range("2026-12-01", periods=8))
    monkeypatch.setattr(dd, "option_day", fake(12.))
    dd.check_expiry(days)
    monkeypatch.setattr(dd, "option_day", fake(150.))
    with pytest.raises(dd.DhanError):
        dd.check_expiry(days)


def test_far_strikes_only_when_needed():
    ts = pd.Timestamp("2026-01-05 10:00")
    spot = pd.DataFrame({"ts": [ts], "close": [25000.]})
    near = pd.DataFrame({"ts": [ts] * 4, "side": ["CE", "CE", "PE", "PE"], "close": [400., 190., 300., 60.]})
    assert dd.too_high(near, spot) == ["CE"]


def test_pairs():
    d = list(pd.bdate_range("2026-01-05", periods=6))
    assert dd.pairs(d) == [(d[0], d[1]), (d[2], d[3]), (d[4], d[4]), (d[5], d[5])]


def test_waits_out_the_request_limit(monkeypatch):
    class R:
        def __init__(self, code, text):
            self.status_code, self.text = code, text

        def json(self):
            return {"ok": 1}
    clock, answers = [0.0], [R(429, "DH-904")] * 9 + [R(200, "")]
    monkeypatch.setattr(dd.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(dd.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(dd, "_next", [0.0])
    monkeypatch.setattr(dd, "headers", dict)
    monkeypatch.setattr(dd.requests, "post", lambda *a, **k: answers.pop(0))
    assert dd.post("x", {}) == {"ok": 1} and clock[0] < 2400
    answers[:] = [R(429, "DH-904")] * 50
    with pytest.raises(dd.DhanError):
        dd.post("x", {})
