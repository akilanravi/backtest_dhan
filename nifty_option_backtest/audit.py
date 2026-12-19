"""Print checks on the trades, so problems can be seen in the Actions log."""
import pandas as pd

import dhan_data as dd


def main():
    t = pd.read_csv("results/all_trades.csv.gz", parse_dates=["date"])
    r = pd.read_csv("results/all_results.csv")
    pd.set_option("display.width", 250, "display.max_columns", 40, "display.max_rows", 200)
    u = t.drop_duplicates(["date", "side", "entry_time", "divisor"])
    gap = (u.premium_at_signal / u.target_premium - 1).abs() * 100
    print(f"AUDIT premium distance from target %: median {gap.median():.1f}, 95th {gap.quantile(.95):.1f}, max {gap.max():.1f}")
    print("AUDIT strike side:", ((u.nifty - u.strike) * u.side.map({"CE": 1, "PE": -1})).describe().round(0).to_dict())
    print("AUDIT exit reasons %:", (t.reason.value_counts(normalize=True) * 100).round(2).to_dict())
    print("AUDIT lots:", t.groupby(t.date.dt.year).qty.unique().map(list).to_dict())
    g = t.groupby("exit")
    print(pd.DataFrame({"trades": g.size(), "win%": g.net.apply(lambda x: 100 * (x > 0).mean()), "gross Rs/trade": g.gross.mean(),
                        "tax+brokerage": g.costs.mean(), "net Rs/trade": g.net.mean()}).round(1).to_string())
    # Compare sampled fills with the raw saved candles.
    bad = n = 0
    pick = u[u.date.isin(u.date.drop_duplicates().sample(min(12, u.date.nunique()), random_state=3))]
    for d, f in dd.option_days(pick.date.min(), pick.date.max()):
        for x in pick[pick.date == d].itertuples():
            at = d + pd.Timedelta(x.entry_time + ":00")
            side = f[f.side == x.side]
            fill = side[(side.ts == at) & (side.strike == x.strike)].open
            near = (side[side.ts == at - pd.Timedelta(minutes=1)].close - x.target_premium).abs().min()
            n += 1
            bad += not (len(fill) == 1 and abs(fill.iloc[0] * 1.005 - x.buy) < .02 and abs(abs(x.premium_at_signal - x.target_premium) - near) < .03)
    print(f"AUDIT {n} entries compared with raw Dhan candles, {bad} mismatches")
    c = ["id", "strategy", "exit", "trades", "win_%", "net_rs", "profit_factor", "max_drawdown_rs", "net_rs_old", "net_rs_new", "t_stat", "random_avg_rs", "avg_rs", "verdict"]
    print("AUDIT profitable combinations:", int((r.net_rs > 0).sum()), "of", len(r), "| profitable in both periods:", int(((r.net_rs_old > 0) & (r.net_rs_new > 0)).sum()),
          "| verdicts:", r.verdict.value_counts().to_dict())
    print("RANDOM\n" + r[r.id == "RANDOM"][c].round(2).to_string(index=False))
    print("BEST BY TOTAL NET\n" + r.sort_values("net_rs", ascending=False).head(15)[c].round(2).to_string(index=False))
    print("EXCEL EXITS\n" + r[r.excel_exit == "YES"].sort_values("net_rs", ascending=False)[c].round(2).to_string(index=False))
    print("CPR + SMC\n" + r[r.id.str.startswith("C")].sort_values(["id", "net_rs"], ascending=[True, False])[c].round(2).to_string(index=False))
    y = t.assign(y=t.date.dt.year).groupby(["id", "exit", "y"]).net.sum().unstack()
    top = r.sort_values("net_rs", ascending=False).head(10)
    print("YEARLY NET, BEST 10\n" + y.loc[list(zip(top.id, top.exit))].round(0).to_string())


if __name__ == "__main__":
    main()
