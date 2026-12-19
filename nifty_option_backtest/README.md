# NIFTY 50 option backtest (CE and PE) with Dhan data

Only NIFTY 50. Signals come from the NIFTY spot 5-minute chart. The trade buys a weekly CE or PE and is measured on Dhan's 1-minute option premiums. **It never places orders.**

## Strike rule
Target premium = NIFTY / 100. If NIFTY is 25,000, the target is Rs 250, and the engine buys the CE or PE whose premium is nearest 250 at that moment. If nothing is within 20% of the target, the signal is skipped.

## How to run
1. Settings > Secrets and variables > Actions: add `DHAN_CLIENT_ID` and `DHAN_ACCESS_TOKEN`. The token needs Dhan's Data API plan. Make a fresh one just before a run. Never paste it in a file or chat.
2. Actions > **NIFTY option backtest** > Run workflow > `smoke`. This uses the last 45 days and only checks that the token and data work. Ignore its verdicts: there are too few trades to judge.
3. If it is green, run again with `full`. If it stops midway, run it again: finished months are kept.
4. Open the run, download the `nifty-option-backtest` artifact, open `NIFTY_Option_Backtest.xlsx`.

On a laptop, inside this folder: `pip install -r requirements.txt`, set `DHAN_ACCESS_TOKEN` and `DHAN_CLIENT_ID`, then `python run.py --mode smoke`.

## Strategies
`strategies.csv` is a copy of the rules in `96_Intraday_Trading_Strategies_Master.xlsx` (S01 to S96). Two more run beside them: `ST50` (Supertrend 50% alone) and `RANDOM` (coin-flip entries, to compare against).

From the Excel: 5-minute chart, entries 09:30 to 14:15, square off 15:15, stop to entry at 1:1, trail after target, stop for the day after 2 losses in a row. The sheet `Excel exits only` shows each strategy with its own Excel SL and target.

Where the Excel leaves room, this is what the code does:
- **Signal:** fires when all three conditions first become true together, not on every candle while they stay true.
- **Narrow CPR:** CPR width at or below the middle value of the last 20 days.
- **ST 50% Retest:** the candle after the Supertrend flip closes beyond 50% of the flip candle, wicks included. If not, a later retest of the Supertrend line that bounces confirms it. It stays confirmed until the next flip.
- **EMA9 retest:** previous close on the trend side, wick touches EMA 9, close back on the trend side.
- **Trail:** follows the best price by the SL distance.

**CPR + SMC (`smc.py`)**, four entries tested side by side: `C01` plain CPR breakout, `C02` CPR + SMC (sweep, strong break, gap, retest), `C03` the same without the sweep, `C04` an easy version (trend plus a retest of the CPR edge, no sweep or gap). They use the 8 normal exits plus `CHART SL + R1/S1`: stop beyond the gap (or CPR for C01), target the next pivot, stop to entry at 1:1, reward at least 1.5 times the risk. `CPR_SMC_NIFTY.pine` has C01 to C04 as a mode setting (Breakout, Strict, Balanced, Easy) for the NIFTY 5-minute TradingView chart.

CPR and pivots use Dhan's official daily high, low and close.

## Settings (`config.json`)
8 exits for every strategy: 4 on NIFTY spot (SL 0.5/0.4%, target 1/0.7%, breakeven at 1:1, then trailing) and 4 on the option premium. 1 lot, 0.5% slippage each side, brokerage and taxes included.

## Reading the result
- Ranking uses the first 70% of days. The last 30% is an unseen check.
- **PASS** = 100+ trades, profit after costs in both periods, better than random entries, and a `t_stat` of 3 or more.
- Hundreds of combinations are tested, so some will look good by luck. On made-up random prices, up to 17 of 216 looked profitable in both periods, which is why the `t_stat` rule exists. Paper trade a PASS before using money.

## Known limits
- Dhan answers at most two dates per request, so five years needs over 20,000 requests (about 2 hours the first time). Later runs reuse the saved months.
- Dhan gives ATM +/-10 strikes. Far out-of-the-money strikes are fetched only on days they could match the target premium. If a held strike moves outside, the trade closes at the last price seen and is marked `DATA GAP`.
- Lot sizes, STT and exchange charges change by date (tables at the top of `engine.py`). They are close estimates, not a contract note.
- If the stop and target are both touched in one minute, the stop is counted.
