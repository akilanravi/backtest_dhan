import argparse
import json

import pandas as pd

import dhan_data as dd
import smc
from engine import backtest
from report import build
from strategies import RULES, features, signals

p = argparse.ArgumentParser()
p.add_argument("--mode", choices=["smoke", "full", "backtest-only"], default="smoke")
p.add_argument("--years", type=float, default=5)
p.add_argument("--divisors", default="", help="for example 100 or 100,150,200")
a = p.parse_args()
cfg = json.load(open("config.json"))
if a.divisors.strip():
    cfg["premium_divisors"] = [float(x) for x in a.divisors.split(",")]
if any(x <= 0 for x in cfg["premium_divisors"]):
    p.error("divisors must be above zero")
end = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).normalize() - pd.Timedelta(days=1)
start = end - pd.Timedelta(days=45 if a.mode == "smoke" else int(a.years * 365.25) - 5)
if a.mode == "full" and start.day > 1:              # whole months only, so saved months are reused
    start = (start + pd.offsets.MonthBegin(1)).normalize()
if a.mode != "backtest-only" and not dd.download(start, end):
    raise SystemExit("Time limit reached before all months were downloaded. Finished months are kept: run the workflow again.")
spot = dd.load_spot(start, end)
daily = pd.read_parquet(dd.DATA / "daily.parquet") if a.mode == "backtest-only" else dd.daily(start, end)
last = spot.groupby(spot.ts.dt.normalize()).close.last()
diff = (daily.set_index("date").close.reindex(last.index) - last).abs()
print(f"Official close vs last trade: median gap {diff.median():.1f}, max {diff.max():.1f} points, {int(diff.isna().sum())} days missing")
feats = features(spot, daily)
sigs = signals(feats)
days = sorted(feats.day.unique())
for d in days[-2:]:
    smc.explain(feats, pd.Timestamp(d))
for sid in smc.RULES:
    ce, pe, stop, goal = sigs[sid]
    k = [i for i in range(len(feats)) if (ce[i] or pe[i]) and feats.day.iloc[i] >= days[-min(10, len(days))]]
    print(sid, "signals in the last 10 days:", ce.sum() + pe.sum(), "in total")
    for i in k:
        print(f"  {feats.index[i] + pd.Timedelta(minutes=5):%d-%b %H:%M} {'CE' if ce[i] else 'PE'} at {feats.close.iloc[i]:.1f} SL {stop[i]:.1f} target {goal[i]:.1f}")
trades, cover = backtest(spot, feats, sigs, dd.option_days(start, end), cfg)
print(f"{len(RULES)} rules x {len(cfg['exits'])} exits x {len(cfg['premium_divisors'])} premium rules, {len(cover)} days, {len(trades):,} trades")
build(trades, cover, cfg)
print(open("results/SUMMARY.md", encoding="utf-8").read())
