# DhanHQ Official NSE Feed Paper Trading & 60-Day Backtest (All 221 F&O)

100% chart-matched paper trading and 60-day backtesting engine powered directly by **DhanHQ v2 Official APIs** (`POST /v2/charts/intraday`, `POST /v2/optionchain`, and `api-scrip-master.csv`)—zero Yahoo Finance delay, zero real orders placed.

## Why This Matches Your Chart 1:1
1. **Same Official NSE 5-Minute Feed as `tradingcharts.co` / `tv.dhan.co`:** Fetches candles from `/v2/charts/intraday` with 5-day lookback context for Daily CPR, 15m HTF Supertrend + 20 EMA alignment, and 100-bar SMC pivots.
2. **Exact `MYscript` Signal & Exit Order:** Processes entries before exits on each bar, fills intraday stop-losses at exact `slPrice`, and runs your post-target `1.0x ATR` trailing engine.
3. **Real NSE Lot Sizes & Live Option Chain LTPs:** Reads exact lot sizes from Dhan's Scrip Master and queries `/v2/optionchain` for live **ATM (`0.50Δ`)**, **ITM (`0.70Δ`)**, and **OTM (`0.30Δ`)** option premiums, deducting exact NSE brokerage & taxes (`₹40` flat + `0.10%` STT + `0.03503%` Exchange Txn + `0.0001%` SEBI + `0.003%` Stamp + `18%` GST).
4. **Strict 5-Slot Capital Cap (`₹1,00,000` Account = max 5 open `₹20,000` trades).**

## Required GitHub Secrets (`Settings → Secrets and variables → Actions`)
- `DHAN_CLIENT_ID`
- `DHAN_ACCESS_TOKEN` *(refresh daily before `09:15 IST`)*
- `TG_BOT_TOKEN`
- `TG_CHAT_ID`
