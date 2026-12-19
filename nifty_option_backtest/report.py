from pathlib import Path

import pandas as pd

from strategies import RULES

KEY = ["id", "divisor", "exit"]


def stats(t, cap):
    n = t.net
    eq = n.groupby(t.date).sum().cumsum()
    dd = (eq - eq.cummax().clip(lower=0)).min()
    loss = -n[n < 0].sum()
    daily = n.groupby(t.date).sum()
    t_stat = daily.mean() / daily.std() * len(daily) ** .5 if len(daily) > 2 and daily.std() > 0 else 0.0
    return {"trades": len(t), "win_%": 100 * (n > 0).mean(), "net_rs": n.sum(), "avg_rs": n.mean(),
            "profit_factor": n[n > 0].sum() / loss if loss else None, "max_drawdown_rs": dd,
            "return_on_capital_%": 100 * n.sum() / cap, "costs_rs": t.costs.sum(), "t_stat": t_stat}


def table(t, by, cap):
    return pd.DataFrame([{**dict(zip(by, k if isinstance(k, tuple) else (k,))), **stats(g, cap)}
                         for k, g in t.groupby(by, sort=True)])


def build(trades, cover, cfg, out=Path("results")):
    out.mkdir(exist_ok=True)
    if trades.empty:
        raise RuntimeError("No trades were produced. Check coverage and config.")
    cap = cfg["capital"]
    trades = trades.sort_values(["date", "entry_time"])
    days = cover.date.sort_values().reset_index(drop=True)
    cut = days[min(int(len(days) * cfg["train_fraction"]), len(days) - 1)]
    a = table(trades[trades.date < cut], KEY, cap)
    b = table(trades[trades.date >= cut], KEY, cap)
    full = table(trades, KEY, cap)
    keep = KEY + ["trades", "net_rs", "profit_factor", "win_%"]
    r = full.merge(a[keep] if len(a) else pd.DataFrame(columns=keep), on=KEY, how="left", suffixes=("", "_old")) \
            .merge(b[keep] if len(b) else pd.DataFrame(columns=keep), on=KEY, how="left", suffixes=("", "_new"))
    r.insert(1, "strategy", r.id.map(lambda i: RULES[i][0]))
    own = {x["name"]: (x["sl"], x["tgt"]) for x in cfg["exits"] if x["on"] == "spot"}
    r.insert(4, "excel_exit", ["YES" if i != "RANDOM" and own.get(e) == RULES[i][3:] else "" for i, e in zip(r.id, r.exit)])
    rand = r[r.id == "RANDOM"].set_index(["divisor", "exit"]).avg_rs
    r["random_avg_rs"] = [rand.get((d, e)) for d, e in zip(r.divisor, r.exit)]
    num = lambda c: pd.to_numeric(r[c], errors="coerce").fillna(0)
    r["verdict"] = "FAIL"
    ok = (r.id != "RANDOM") & (r.trades >= cfg["min_trades"]) & (num("net_rs_old") > 0) & (num("net_rs_new") > 0) \
        & (r.t_stat >= cfg["min_t_stat"]) & (r.avg_rs > pd.to_numeric(r.random_avg_rs, errors="coerce").fillna(0))
    r.loc[ok, "verdict"] = "PASS"
    # Ranked on the OLD period only, so the new period stays an honest check.
    r["rank_value"] = num("net_rs_old").where(r.trades >= cfg["min_trades"], float("-inf"))
    r = r.sort_values("rank_value", ascending=False).drop(columns="rank_value").reset_index(drop=True)
    top = r[r.id != "RANDOM"].drop_duplicates("id").head(10)
    sel = trades.merge(top[KEY], on=KEY)
    yearly = table(trades.assign(year=trades.date.dt.year), KEY + ["year"], cap)
    monthly = table(sel.assign(month=sel.date.dt.strftime("%Y-%m")), KEY + ["month"], cap)
    side = table(trades, KEY + ["side"], cap)
    about = pd.DataFrame([
        ["Period", f"{days.iloc[0]:%d-%b-%Y} to {days.iloc[-1]:%d-%b-%Y} ({len(days)} trading days with option data)"],
        ["Old / new split", f"Ranking uses dates before {cut:%d-%b-%Y}. Dates from then on are the unseen check"],
        ["PASS means", f"At least {cfg['min_trades']} trades, profit after costs in BOTH periods, better average than random entries, and t_stat of {cfg['min_t_stat']} or more (too strong to be ordinary luck)"],
        ["CHART exit", "C01 to C03 only: stop and target come from the chart (gap or CPR, and the next pivot), stop to entry at 1:1. No random benchmark for this exit"],
        ["Strike rule", "Option whose premium is nearest NIFTY / divisor at the signal candle close"],
        ["Fills", "Next minute's open, with slippage; stop checked before target inside each 1-minute candle"],
        ["Position", f"{cfg['lots']} lot, a strategy stops for the day after {cfg['max_consecutive_losses']} losses in a row, square off {cfg['square_off']}"],
        ["Combinations tested", f"{len(full)}. With this many, some will look good by luck: trust PASS on the unseen period, then paper trade"],
        ["DATA GAP exits", f"{(trades.reason == 'DATA GAP').mean() * 100:.2f}% of trades. Strike left Dhan's ATM +/-10 range; closed at the last price seen"],
    ], columns=["Item", "Meaning"])
    rules = pd.DataFrame([(k, *v) for k, v in RULES.items()], columns=["id", "strategy", "CE rule", "PE rule", "Excel SL %", "Excel target %"])
    with pd.ExcelWriter(out / "NIFTY_Option_Backtest.xlsx", engine="xlsxwriter", datetime_format="dd-mmm-yyyy") as w:
        for name, f in {"About": about, "Top 10": top, "Excel exits only": r[r.excel_exit == "YES"], "All results": r, "Yearly": yearly, "CE vs PE": side,
                        "Top 10 monthly": monthly, "Top 10 trades": sel.head(1_000_000), "Rules": rules, "Data coverage": cover}.items():
            f.to_excel(w, sheet_name=name, index=False)
            ws, book = w.sheets[name], w.book
            ws.freeze_panes(1, 0)
            if len(f):
                ws.autofilter(0, 0, len(f), len(f.columns) - 1)
            for i, c in enumerate(f.columns):
                is_num = pd.api.types.is_float_dtype(f[c])
                width = 110 if c in ("Meaning",) else 70 if c in ("CE rule", "PE rule", "strategy") else max(len(str(c)) + 3, min(30, int(f[c].astype(str).str.len().head(200).max() or 0) + 2))
                ws.set_column(i, i, 13 if is_num and width < 13 else (width if not is_num else max(13, len(c) + 3)),
                              book.add_format({"num_format": "#,##0.00"}) if is_num else None)
    trades.to_csv(out / "all_trades.csv.gz", index=False)
    r.to_csv(out / "all_results.csv", index=False)
    lines = ["## NIFTY option backtest", "", f"{days.iloc[0]:%d %b %Y} to {days.iloc[-1]:%d %b %Y}, {len(days)} days. "
             f"**{int((r.verdict == 'PASS').sum())} of {len(r)} combinations passed** (profit after costs in both periods, better than random, strong enough not to be ordinary luck).", "",
             "| Strategy | Exit | Trades | Win % | Net Rs | Max drawdown Rs | Unseen period Rs | Verdict |", "|---|---|---|---|---|---|---|---|"]
    for x in top.itertuples():
        new = getattr(x, "net_rs_new")
        lines.append(f"| {x.id} {x.strategy} | {x.exit} | {x.trades} | {r.at[x.Index, 'win_%']:.1f} | {x.net_rs:,.0f} | {x.max_drawdown_rs:,.0f} | "
                     f"{'-' if pd.isna(new) else format(new, ',.0f')} | {x.verdict} |")
    (out / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return r, top
