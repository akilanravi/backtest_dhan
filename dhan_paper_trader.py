import os
import io
import json
import math
import time
import pytz
import requests
import numpy as np
import pandas as pd
from scipy.stats import norm
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

# ==========================================
# 1. CONFIGURATION & SECRETS
# ==========================================
DHAN_CLIENT_ID     = os.environ.get("DHAN_CLIENT_ID", "").strip()
DHAN_ACCESS_TOKEN  = os.environ.get("DHAN_ACCESS_TOKEN", "").strip()
TG_BOT_TOKEN       = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID         = os.environ.get("TG_CHAT_ID", "").strip()
RUN_MODE           = os.environ.get("RUN_MODE", "live").strip().lower()  # "live", "backtest60d", "backtest1y", "test"

DHAN_BASE_URL      = "https://api.dhan.co/v2"
SCRIP_MASTER_URL   = "https://images.dhan.co/api-data/api-scrip-master.csv"

IST                = pytz.timezone("Asia/Kolkata")
STATE_FILE         = Path("paper_state.json")
REPORTS_DIR        = Path("reports")
REPORTS_DIR.mkdir(exist_ok=True)

CAPITAL_PER_TRADE    = 20000.0   # Rs 20,000 per option slot (5 slots from Rs 1,00,000)
DAILY_CAP_MODE       = os.environ.get("DAILY_CAP_MODE", "1L_DAILY_CAP").strip().upper()
MAX_DAILY_BUDGET     = 100000.0  # Strict Rs 1,00,000 max total capital deployed per day
MAX_TRADES_PER_DAY   = 2
FIRST_ENTRY_HOUR     = 9
FIRST_ENTRY_MIN      = 40
LAST_ENTRY_HOUR      = 14
LAST_ENTRY_MIN       = 15
EOD_HOUR, EOD_MIN    = 15, 15

# Strategy Parameters (Exact 1:1 Match with 1_Master_Strategy_Plus_Box5.pine)
ST_PERIOD          = 10
ST_FACTOR          = 2.0
C1_MIN_ATR         = 0.8
C1_BODY_RATIO      = 0.55
USE_CHOP_IDX       = True
CHOP_LEN           = 14
CHOP_MAX           = 50.0
USE_ST_COOL        = True
ST_MIN_BARS        = 6
USE_HTF            = True
USE_CPR_WIDTH      = True
MAX_CPR_PCT        = 0.35
MIN_VWAP_DIST      = 0.12
USE_ADX            = True
ADX_LEN            = 14
ADX_MIN            = 22.0
ADX_RISING         = True
USE_VOL            = True
VOL_MULT           = 1.1
USE_CPR            = True
USE_FLIP_50        = True
FLIP_MIN_BARS      = 1
FLIP_MAX_BARS      = 6
FLIP_TOUCH_TOL     = 0.15
SWING_LEN          = 5
BOX_EXTEND         = 35
ATR_SL_MULT        = 0.75

# Anti-Stop-Loss Confirmation Shields
USE_RSI_FILTER     = True
RSI_LEN            = 14
RSI_CE_MIN         = 55.0
RSI_CE_MAX         = 78.0
RSI_PE_MIN         = 22.0
RSI_PE_MAX         = 45.0

USE_EMA20_FILTER   = True
EMA20_LEN          = 20
EMA20_MAX_ATR_DIST = 2.8

USE_NIFTY_REGIME   = True

# Market Microstructure Model Thresholds (OHLCV Proxies)
MICRO_ROLL_WIN       = 20     # Rolling window for Roll implied spread & Amihud Lambda
MICRO_GM_MAX_TR_ATR  = 2.20   # Glosten-Milgrom: skip if signal bar range > 2.2x ATR (news/spread spike)
MICRO_KYLE_MAX_RATIO = 2.50   # Kyle's Lambda: skip if Amihud illiquidity > 2.5x 20-bar median
MICRO_TIGHT_SL_MULT  = 0.45   # Tightened ATR SL multiplier (down from 0.75)
MICRO_TIGHT_MAX_ATR  = 1.15   # Tightened max SL cap (down from 1.75)
MICRO_TIGHT_RST_ATR  = 0.80   # Tightened reset SL (down from 1.20)
MICRO_ROLL_FLOOR_MUL = 1.25   # Roll Model floor: minimum SL distance >= 1.25 * implied bid-ask bounce spread

# Post-Target Trailing & Breakeven Lock Parameters
BE_LOCK            = True
BE_LOCK_PCT        = 0.05
TRAIL_AFTER_TGT    = True
POST_TGT_LOCK_FRAC = 0.50
POST_TGT_MUL       = 1.0
PRE_TGT_TRAIL      = True
ATR_TRAIL_MUL      = 1.2
TRAIL_ACT_PCT      = 0.30

# ==========================================
# 2. SYMBOL UNIVERSE & VOLATILITY TIERS (ALL 221 F&O)
# ==========================================
INDEX_SECURITY_IDS = {
    "NIFTY":     {"securityId": "13", "exchangeSegment": "IDX_I", "instrument": "INDEX", "lotSize": 75},
    "BANKNIFTY": {"securityId": "25", "exchangeSegment": "IDX_I", "instrument": "INDEX", "lotSize": 30},
    "FINNIFTY":  {"securityId": "27", "exchangeSegment": "IDX_I", "instrument": "INDEX", "lotSize": 65},
}

TIER_1_SYMS = {
    "NIFTY", "BANKNIFTY", "FINNIFTY",
    "HDFCBANK", "ICICIBANK", "KOTAKBANK", "INFY", "HCLTECH",
    "WIPRO", "ITC", "HINDUNILVR", "BHARTIARTL", "LT",
    "ASIANPAINT", "NTPC", "POWERGRID", "IOC", "NESTLEIND",
    "BRITANNIA", "CIPLA", "DRREDDY", "GRASIM", "MARICO",
    "COLPAL", "DABUR", "SBILIFE", "ICICIGI", "TATACONSUM",
    "TORNTPHARM", "ULTRACEMCO", "PETRONET"
}

TIER_2_SYMS = {
    "RELIANCE", "TCS", "SBIN", "M&M", "MARUTI",
    "BAJAJ-AUTO", "BAJAJFINSV", "TITAN", "TECHM", "JSWSTEEL",
    "TATAPOWER", "BEL", "GAIL", "ONGC", "BPCL",
    "LUPIN", "DIVISLAB", "INDUSINDBK", "HEROMOTOCO", "TVSMOTOR",
    "UPL", "ZYDUSLIFE", "SUNPHARMA", "ABB", "ALKEM",
    "ASHOKLEY", "CUMMINSIND", "DMART", "HAVELLS", "HDFCAMC",
    "HDFCLIFE", "HINDZINC", "ICICILIFE", "INDHOTEL", "IRFC",
    "LICI", "LTM", "MUTHOOTFIN", "NHPC", "OFSS",
    "PAGEIND", "PIDILITIND", "SHREECEM", "SOLARINDS", "360ONE"
}

TIER_4_SYMS = {
    "ANGELONE", "MCX", "BSE", "MAZDOCK", "COCHINSHIP",
    "BDL", "RVNL", "KPITTECH", "TATAELXSI", "KAYNES",
    "POLICYBZR", "PAYTM", "JSWENERGY", "RBLBANK", "IDFCFIRSTB",
    "APLAPOLLO", "BANKINDIA", "BHARATFORG", "CGPOWER", "DATAPATTNS",
    "DELHIVERY", "FORTIS", "GLENMARK", "GMRAIRPORT", "HINDPETRO",
    "IDEA", "INDIANB", "INOXWIND", "KEI", "KFINTECH",
    "LODHA", "MAHABANK", "MAXHEALTH", "MPHASIS", "NBCC",
    "PIIND", "PNBHOUSING", "SUZLON", "TIINDIA", "YESBANK"
}

WATCHLIST = [
    "NIFTY", "BANKNIFTY", "FINNIFTY", "RECLTD", "BANDHANBNK", "BANKBARODA", "CANBK", "MCX", "HAL", "TMPV",
    "UNIONBANK", "MOTHERSON", "PAYTM", "PFC", "JIOFIN", "TITAN", "ANGELONE", "RELIANCE", "UPL", "POLICYBZR",
    "INDUSINDBK", "BAJAJ-AUTO", "VBL", "JINDALSTEL", "TATAPOWER", "HDFCAMC", "SWIGGY", "M&M", "BIOCON", "PREMIERENE",
    "HEROMOTOCO", "SRF", "BHARTIARTL", "APOLLOHOSP", "LTF", "CDSL", "SBIN", "SONACOMS", "360ONE", "ABB",
    "ABCAPITAL", "ACUTAAS", "ADANIENSOL", "ADANIENT", "ADANIGREEN", "ADANIPORTS", "ADANIPOWER", "ALKEM", "AMBER", "AMBUJACEM",
    "ANANDRATHI", "APARINDS", "APLAPOLLO", "ASHOKLEY", "ASIANPAINT", "ASTRAL", "ATHERENERG", "AUBANK", "AUROPHARMA", "AXISBANK",
    "BAJAJFINSV", "BAJFINANCE", "BANKINDIA", "BDL", "BEL", "BHARATFORG", "BHEL", "BLUESTARCO", "BOSCHLTD", "BPCL",
    "BRITANNIA", "BSE", "CAMS", "CGPOWER", "CHOLAFIN", "CIPLA", "COALINDIA", "COCHINSHIP", "COFORGE", "COLPAL",
    "CONCOR", "COROMANDEL", "CROMPTON", "CUB", "CUMMINSIND", "DABUR", "DATAPATTNS", "DELHIVERY", "DIVISLAB", "DIXON",
    "DLF", "DMART", "DRREDDY", "EICHERMOT", "ENRIN", "ETERNAL", "FEDERALBNK", "FORCEMOT", "FORTIS", "GAIL",
    "GLENMARK", "GMRAIRPORT", "GODFRYPHLP", "GODREJCP", "GODREJPROP", "GRASIM", "GVT&D", "HAVELLS", "HCLTECH", "HDFCBANK",
    "HDFCLIFE", "HINDALCO", "HINDPETRO", "HINDUNILVR", "HINDZINC", "HYUNDAI", "ICICIBANK", "ICICIGI", "ICICILIFE", "IDEA",
    "IDFCFIRSTB", "INDHOTEL", "INDIANB", "INDIGO", "INDUSTOWER", "INFY", "INOXWIND", "IOC", "IRFC", "ITC",
    "JSWENERGY", "JSWSTEEL", "JUBLFOOD", "KALYANKJIL", "KARURVYSYA", "KAYNES", "KEI", "KFINTECH", "KOTAKBANK", "KPITTECH",
    "LAURUSLABS", "LICHSGFIN", "LICI", "LODHA", "LT", "LTM", "LUPIN", "MAHABANK", "MANAPPURAM", "MANKIND",
    "MARICO", "MARUTI", "MAXHEALTH", "MAZDOCK", "MFSL", "MOTILALOFS", "MPHASIS", "MUTHOOTFIN", "NAM-INDIA", "NATIONALUM",
    "NAUKRI", "NAVINFLUOR", "NBCC", "NESTLEIND", "NHPC", "NMDC", "NTPC", "NYKAA", "OBEROIRLTY", "OFSS",
    "OIL", "ONGC", "PAGEIND", "PATANJALI", "PERSISTENT", "PETRONET", "PGEL", "PHOENIXLTD", "PIDILITIND", "PIIND",
    "PNB", "PNBHOUSING", "POLYCAB", "POWERGRID", "POWERINDIA", "PRESTIGE", "RADICO", "RBLBANK", "RVNL", "SAGILITY",
    "SAIL", "SBICARD", "SBILIFE", "SHREECEM", "SHRIRAMFIN", "SIEMENS", "SOLARINDS", "SUNPHARMA", "SUPREMEIND", "SUZLON",
    "SYRMA", "TATACONSUM", "TATAELXSI", "TATASTEEL", "TCS", "TECHM", "TIINDIA", "TORNTPHARM", "TRENT", "TVSMOTOR",
    "UJJIVANSFB", "ULTRACEMCO", "UNITDSPR", "UNOMINDA", "VEDL", "VMM", "VOLTAS", "WAAREEENER", "WIPRO", "YESBANK",
    "ZYDUSLIFE",
]


def get_symbol_tier_info(sym: str) -> tuple:
    t = sym.upper().strip()
    if t in TIER_1_SYMS:
        return "Tier 1 (0.45%)", 0.45, "ATM"
    elif t in TIER_2_SYMS:
        return "Tier 2 (0.55%)", 0.55, "ATM"
    elif t in TIER_4_SYMS:
        return "Tier 4 (0.85%)", 0.85, "ATM"
    else:
        return "Tier 3 (0.70%)", 0.70, "ATM"


# ==========================================
# 3. DHANHQ MASTER INSTRUMENT LOADER & API HELPERS
# ==========================================
def dhan_headers() -> dict:
    return {
        "Content-Type": "application/json",
        "access-token": DHAN_ACCESS_TOKEN,
        "client-id": DHAN_CLIENT_ID,
    }


def load_dhan_instrument_map(symbols: list) -> dict:
    inst_map = {}
    for idx_sym, info in INDEX_SECURITY_IDS.items():
        if idx_sym in symbols:
            inst_map[idx_sym] = info.copy()

    eq_lookup = {}
    lot_lookup = {}

    try:
        r_eq = requests.get(f"{DHAN_BASE_URL}/instrument/NSE_EQ", headers=dhan_headers(), timeout=25)
        r_fno = requests.get(f"{DHAN_BASE_URL}/instrument/NSE_FNO", headers=dhan_headers(), timeout=25)
        if r_eq.status_code == 200 and len(r_eq.text) > 500:
            df_eq = pd.read_csv(io.StringIO(r_eq.text), low_memory=False)
            df_eq.columns = [c.strip() for c in df_eq.columns]
            sym_col = "UNDERLYING_SYMBOL" if "UNDERLYING_SYMBOL" in df_eq.columns else ("SEM_TRADING_SYMBOL" if "SEM_TRADING_SYMBOL" in df_eq.columns else "SYMBOL_NAME")
            id_col  = "SECURITY_ID" if "SECURITY_ID" in df_eq.columns else "SEM_SMST_SECURITY_ID"
            ser_col = "SERIES" if "SERIES" in df_eq.columns else ("SEM_SERIES" if "SEM_SERIES" in df_eq.columns else None)
            if ser_col:
                df_eq = df_eq[df_eq[ser_col].astype(str).str.strip().str.upper().isin(["EQ", "NAN", ""])]
            for _, row in df_eq.iterrows():
                raw_s = str(row.get(sym_col, "")).strip().upper()
                clean_s = raw_s[:-3] if raw_s.endswith("-EQ") else raw_s
                sec_id = str(row.get(id_col, "")).strip().split(".")[0]
                if clean_s and sec_id and clean_s not in eq_lookup:
                    eq_lookup[clean_s] = sec_id

        if r_fno.status_code == 200 and len(r_fno.text) > 500:
            df_fno = pd.read_csv(io.StringIO(r_fno.text), low_memory=False)
            df_fno.columns = [c.strip() for c in df_fno.columns]
            u_col = "UNDERLYING_SYMBOL" if "UNDERLYING_SYMBOL" in df_fno.columns else "SEM_CUSTOM_SYMBOL"
            l_col = "LOT_SIZE" if "LOT_SIZE" in df_fno.columns else "SEM_LOT_SIZE"
            if u_col in df_fno.columns and l_col in df_fno.columns:
                df_fno = df_fno.copy()
                df_fno["_ROOT"] = df_fno[u_col].astype(str).str.split().str[0].str.strip().str.upper()
                lot_lookup = df_fno.groupby("_ROOT")[l_col].first().to_dict()
    except Exception as e:
        print(f"[INFO] Segmentwise instrument fetch note: {e}")

    if len(eq_lookup) < 100:
        try:
            resp = requests.get(SCRIP_MASTER_URL, timeout=30)
            resp.raise_for_status()
            df_m = pd.read_csv(io.StringIO(resp.text), low_memory=False)
            df_m.columns = [c.strip() for c in df_m.columns]

            eq_df = df_m[
                (df_m["SEM_EXM_EXCH_ID"].astype(str).str.strip().str.upper() == "NSE")
                & (df_m["SEM_SEGMENT"].astype(str).str.strip().str.upper() == "E")
                & (df_m["SEM_INSTRUMENT_NAME"].astype(str).str.strip().str.upper() == "EQUITY")
            ].copy()
            eq_df["_is_eq"] = eq_df["SEM_SERIES"].astype(str).str.strip().str.upper() == "EQ"
            eq_df = eq_df.sort_values("_is_eq", ascending=False)

            for _, row in eq_df.iterrows():
                raw_s = str(row["SEM_TRADING_SYMBOL"]).strip().upper()
                clean_s = raw_s[:-3] if raw_s.endswith("-EQ") else raw_s
                sec_id = str(row["SEM_SMST_SECURITY_ID"]).strip().split(".")[0]
                if clean_s and sec_id and clean_s not in eq_lookup:
                    eq_lookup[clean_s] = sec_id

            opt_df = df_m[
                (df_m["SEM_EXM_EXCH_ID"].astype(str).str.strip().str.upper() == "NSE")
                & (df_m["SEM_SEGMENT"].astype(str).str.strip().str.upper() == "D")
                & (df_m["SEM_INSTRUMENT_NAME"].astype(str).str.strip().str.upper() == "OPTSTK")
            ]
            if not opt_df.empty and "SEM_CUSTOM_SYMBOL" in opt_df.columns:
                opt_df = opt_df.copy()
                opt_df["ROOT_SYM"] = opt_df["SEM_CUSTOM_SYMBOL"].astype(str).str.split().str[0].str.strip().str.upper()
                lot_lookup.update(opt_df.groupby("ROOT_SYM")["SEM_LOT_SIZE"].first().to_dict())
        except Exception as e:
            print(f"[WARN] Failed to load DhanHQ Scrip Master CSV: {e}")

    for sym in symbols:
        if sym in inst_map:
            continue
        s_up = sym.upper().strip()
        sec_id = eq_lookup.get(s_up)
        if sec_id:
            inst_map[sym] = {
                "securityId": sec_id,
                "exchangeSegment": "NSE_EQ",
                "instrument": "EQUITY",
                "lotSize": int(float(lot_lookup.get(s_up, 1) or 1)),
            }

    print(f"[MASTER] Mapped {len(inst_map)}/{len(symbols)} symbols from DhanHQ Scrip Master.")
    return inst_map


def _fetch_dhan_single_window(inst_info: dict, from_str: str, to_str: str) -> pd.DataFrame:
    payload = {
        "securityId": str(inst_info["securityId"]),
        "exchangeSegment": inst_info["exchangeSegment"],
        "instrument": inst_info["instrument"],
        "interval": "5",
        "oi": False,
        "fromDate": from_str,
        "toDate": to_str,
    }
    try:
        r = None
        for attempt in range(4):
            r = requests.post(f"{DHAN_BASE_URL}/charts/intraday", headers=dhan_headers(), json=payload, timeout=25)
            if r.status_code == 429:
                time.sleep(1.2 * (attempt + 1))
                continue
            break
        if r is None or r.status_code != 200:
            return pd.DataFrame()
        data = r.json()
        ts = data.get("timestamp", [])
        if not ts:
            return pd.DataFrame()
        dt_series = pd.to_datetime(ts, unit="s", utc=True).tz_convert(IST)
        df = pd.DataFrame({
            "datetime": dt_series,
            "open": np.array(data["open"], dtype=float),
            "high": np.array(data["high"], dtype=float),
            "low": np.array(data["low"], dtype=float),
            "close": np.array(data["close"], dtype=float),
            "volume": np.array(data.get("volume", [0] * len(ts)), dtype=float),
        })
        return df.dropna(subset=["open", "high", "low", "close"])
    except Exception:
        return pd.DataFrame()


def fetch_dhan_intraday_5m(inst_info: dict, days_back: int = 60) -> pd.DataFrame:
    now_ist = datetime.now(IST)
    end_dt  = now_ist + timedelta(days=1)
    start_dt = now_ist - timedelta(days=days_back)

    if days_back <= 85:
        df = _fetch_dhan_single_window(inst_info, start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d"))
        return df.reset_index(drop=True)

    frames = []
    cur_start = start_dt
    while cur_start < end_dt:
        cur_end = min(cur_start + timedelta(days=85), end_dt)
        chunk_df = _fetch_dhan_single_window(inst_info, cur_start.strftime("%Y-%m-%d"), cur_end.strftime("%Y-%m-%d"))
        if not chunk_df.empty:
            frames.append(chunk_df)
        cur_start = cur_end
        time.sleep(0.22)

    if not frames:
        return pd.DataFrame()
    combined = pd.concat(frames, ignore_index=True)
    combined = combined.drop_duplicates(subset=["datetime"]).sort_values("datetime").reset_index(drop=True)
    return combined


def fetch_live_dhan_option_chain(inst_info: dict, side: str) -> dict:
    seg = "IDX_I" if inst_info["exchangeSegment"] == "IDX_I" else "NSE_EQ"
    scrip = int(inst_info["securityId"])
    try:
        r_exp = requests.post(
            f"{DHAN_BASE_URL}/optionchain/expirylist",
            headers=dhan_headers(),
            json={"UnderlyingScrip": scrip, "UnderlyingSeg": seg},
            timeout=10,
        )
        if r_exp.status_code != 200:
            return {}
        expiries = r_exp.json().get("data", [])
        if not expiries:
            return {}
        nearest_exp = sorted(expiries)[0]

        time.sleep(0.35)
        r_oc = requests.post(
            f"{DHAN_BASE_URL}/optionchain",
            headers=dhan_headers(),
            json={"UnderlyingScrip": scrip, "UnderlyingSeg": seg, "Expiry": nearest_exp},
            timeout=12,
        )
        if r_oc.status_code != 200:
            return {}
        oc_data = r_oc.json().get("data", {}).get("oc", {})
        if not oc_data:
            return {}

        opt_key = "ce" if side == "CE" else "pe"
        candidates = []
        for strike_str, legs in oc_data.items():
            leg = legs.get(opt_key)
            if not leg:
                continue
            ltp = float(leg.get("last_price", 0) or 0)
            delta = abs(float(leg.get("greeks", {}).get("delta", 0) or 0))
            if ltp > 0.5 and delta > 0.05:
                candidates.append({"strike": float(strike_str), "ltp": ltp, "delta": delta, "expiry": nearest_exp})

        if not candidates:
            return {}

        out = {}
        for label, target_d in [("ITM", 0.70), ("ATM", 0.50), ("OTM", 0.30)]:
            best = min(candidates, key=lambda x: abs(x["delta"] - target_d))
            out[label] = best
        return out
    except Exception:
        return {}


# ==========================================
# 4. OPTION PRICING & INDIAN BROKERAGE CALCULATOR
# ==========================================
def bs_option_price(spot: float, strike: float, dte_days: float, iv: float, side: str, r: float = 0.07) -> float:
    T = max(dte_days / 365.0, 1.0 / (365.0 * 24.0))
    sigma = max(iv, 0.12)
    d1 = (math.log(spot / strike) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    if side == "CE":
        price = spot * norm.cdf(d1) - strike * math.exp(-r * T) * norm.cdf(d2)
    else:
        price = strike * math.exp(-r * T) * norm.cdf(-d2) - spot * norm.cdf(-d1)
    return max(price, 0.50)


def get_strike_for_delta(spot: float, dte_days: float, iv: float, side: str, target_delta: float) -> float:
    T = max(dte_days / 365.0, 1.0 / (365.0 * 24.0))
    sigma = max(iv, 0.12)
    r = 0.07
    d1 = norm.ppf(target_delta) if side == "CE" else norm.ppf(1.0 - target_delta)
    strike = spot * math.exp(-d1 * sigma * math.sqrt(T) + (r + 0.5 * sigma ** 2) * T)
    step = max(1.0, round(spot * 0.005))
    return round(strike / step) * step


def calc_indian_option_charges(buy_val: float, sell_val: float) -> dict:
    brokerage = 40.0
    turnover  = buy_val + sell_val
    stt       = round(sell_val * 0.001, 2)
    exch_txn  = round(turnover * 0.0003503, 2)
    sebi_fee  = round(turnover * 0.000001, 2)
    stamp     = round(buy_val * 0.00003, 2)
    gst       = round((brokerage + exch_txn + sebi_fee) * 0.18, 2)
    total_tax_brok = round(brokerage + stt + exch_txn + sebi_fee + stamp + gst, 2)
    return {
        "brokerage": brokerage,
        "taxes": round(total_tax_brok - brokerage, 2),
        "total_charges": total_tax_brok,
    }


def compute_option_pnl_legs(spot_entry: float, spot_exit: float, hold_mins: float, iv: float, side: str, lot_size: int, live_oc: dict = None) -> dict:
    dte_entry = 4.5
    dte_exit  = max(dte_entry - (hold_mins / (60.0 * 24.0)), 0.1)
    lot = max(1, int(lot_size))

    results = {}
    for label, delta in [("ITM", 0.70), ("ATM", 0.50), ("OTM", 0.30)]:
        if live_oc and label in live_oc:
            strike  = live_oc[label]["strike"]
            opt_ent = live_oc[label]["ltp"]
            bs_ent  = bs_option_price(spot_entry, strike, dte_entry, iv, side)
            bs_ext  = bs_option_price(spot_exit,  strike, dte_exit,  iv, side)
            opt_ext = max(0.50, round(opt_ent + (bs_ext - bs_ent), 2))
        else:
            strike  = get_strike_for_delta(spot_entry, dte_entry, iv, side, delta)
            opt_ent = round(bs_option_price(spot_entry, strike, dte_entry, iv, side), 2)
            opt_ext = round(bs_option_price(spot_exit,  strike, dte_exit,  iv, side), 2)

        num_lots = max(1, int(round(CAPITAL_PER_TRADE / max(opt_ent * lot, 1.0))))
        qty      = num_lots * lot
        buy_val  = round(qty * opt_ent, 2)
        sell_val = round(qty * opt_ext, 2)
        gross_pnl = round(sell_val - buy_val, 2)
        charges   = calc_indian_option_charges(buy_val, sell_val)
        net_pnl   = round(gross_pnl - charges["total_charges"], 2)
        net_pct   = round((net_pnl / max(buy_val, 1.0)) * 100.0, 2)

        results[label] = {
            "strike": strike,
            "opt_entry": opt_ent,
            "opt_exit": opt_ext,
            "lots": num_lots,
            "lot_size": lot,
            "qty": qty,
            "buy_val": buy_val,
            "sell_val": sell_val,
            "gross_pnl": gross_pnl,
            "brokerage": charges["brokerage"],
            "taxes": charges["taxes"],
            "charges": charges["total_charges"],
            "net_pnl": net_pnl,
            "net_pct": net_pct,
        }
    return results


# ==========================================
# 5. INDICATOR, MICROSTRUCTURE & STRATEGY ENGINE
# ==========================================
def wilder_rma(series: pd.Series, length: int) -> pd.Series:
    return series.ewm(alpha=1.0 / length, min_periods=length, adjust=False).mean()


def calc_supertrend(high: pd.Series, low: pd.Series, close: pd.Series, period: int, factor: float):
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    atr = wilder_rma(tr, period)
    hl2 = (high + low) / 2.0
    upper_band = (hl2 + factor * atr).to_numpy().copy()
    lower_band = (hl2 - factor * atr).to_numpy().copy()
    close_arr  = close.to_numpy()
    atr_arr    = atr.to_numpy()

    n = len(close)
    st_val = np.full(n, np.nan)
    st_dir = np.ones(n, dtype=int)

    for i in range(1, n):
        if np.isnan(atr_arr[i]):
            continue
        if np.isnan(atr_arr[i - 1]):
            st_dir[i] = -1
            st_val[i] = lower_band[i]
            continue

        if not (lower_band[i] > lower_band[i - 1] or close_arr[i - 1] < lower_band[i - 1]):
            lower_band[i] = lower_band[i - 1]
        if not (upper_band[i] < upper_band[i - 1] or close_arr[i - 1] > upper_band[i - 1]):
            upper_band[i] = upper_band[i - 1]

        if st_dir[i - 1] == -1:
            if close_arr[i] < lower_band[i]:
                st_dir[i], st_val[i] = 1, upper_band[i]
            else:
                st_dir[i], st_val[i] = -1, lower_band[i]
        else:
            if close_arr[i] > upper_band[i]:
                st_dir[i], st_val[i] = -1, lower_band[i]
            else:
                st_dir[i], st_val[i] = 1, upper_band[i]

    return st_val, st_dir


def calc_adx(high: pd.Series, low: pd.Series, close: pd.Series, length: int):
    prev_high, prev_low, prev_close = high.shift(1), low.shift(1), close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    up_move, down_move = high - prev_high, prev_low - low

    plus_dm  = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=high.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=high.index)

    tr_rma   = wilder_rma(tr, length)
    di_plus  = 100.0 * wilder_rma(plus_dm, length) / tr_rma.replace(0, np.nan)
    di_minus = 100.0 * wilder_rma(minus_dm, length) / tr_rma.replace(0, np.nan)
    dx       = 100.0 * (di_plus - di_minus).abs() / (di_plus + di_minus).replace(0, np.nan)
    adx      = wilder_rma(dx, length)
    return di_plus, di_minus, adx


def calc_rsi(close: pd.Series, length: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = wilder_rma(gain, length)
    avg_loss = wilder_rma(loss, length)
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def prepare_symbol_df(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy().sort_values("datetime").reset_index(drop=True)
    df["date"] = df["datetime"].dt.date

    # Daily CPR from previous trading day
    daily = df.groupby("date").agg(d_high=("high", "max"), d_low=("low", "min"), d_close=("close", "last")).reset_index()
    daily["prev_h"] = daily["d_high"].shift(1)
    daily["prev_l"] = daily["d_low"].shift(1)
    daily["prev_c"] = daily["d_close"].shift(1)
    daily["pivot"]  = (daily["prev_h"] + daily["prev_l"] + daily["prev_c"]) / 3.0
    daily["bc"]     = (daily["prev_h"] + daily["prev_l"]) / 2.0
    daily["tc"]     = (daily["pivot"] - daily["bc"]) + daily["pivot"]
    daily["cpr_top"] = daily[["tc", "bc"]].max(axis=1)
    daily["cpr_bot"] = daily[["tc", "bc"]].min(axis=1)
    df = df.merge(daily[["date", "cpr_top", "cpr_bot"]], on="date", how="left")

    prev_close = df["close"].shift(1)
    tr1 = pd.concat([df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()], axis=1).max(axis=1)
    df["atr1"] = tr1
    df["atr"]  = wilder_rma(tr1, 14)
    df["di_plus"], df["di_minus"], df["adx"] = calc_adx(df["high"], df["low"], df["close"], ADX_LEN)
    df["rsi"] = calc_rsi(df["close"], RSI_LEN)
    df["ema20"] = df["close"].ewm(span=EMA20_LEN, adjust=False).mean()
    df["st_val"], df["st_dir"] = calc_supertrend(df["high"], df["low"], df["close"], ST_PERIOD, ST_FACTOR)

    # --- MARKET MICROSTRUCTURE PROXIES ---
    # 1. Roll Model Implied Bounce Spread: s = 2 * sqrt(max(-Cov(dP_t, dP_{t-1}), 0))
    dp = df["close"].diff()
    roll_cov = dp.rolling(MICRO_ROLL_WIN).cov(dp.shift(1))
    df["roll_spread"] = (2.0 * np.sqrt((-roll_cov).clip(lower=0.0))).fillna(0.0)

    # 2. Glosten-Milgrom Adverse Selection Proxy: bar range spike relative to ATR
    df["gm_range_ratio"] = (df["atr1"] / df["atr"].replace(0, np.nan)).fillna(1.0)

    # 3. Kyle's Lambda Proxy (Amihud Illiquidity Ratio vs 20-bar median)
    has_vol = df["volume"].sum() > 0
    df["has_vol"] = has_vol
    if has_vol:
        df["vol_sma"] = df["volume"].rolling(20).mean()
        hlc3 = (df["high"] + df["low"] + df["close"]) / 3.0
        df["vwap"] = (hlc3 * df["volume"]).groupby(df["date"]).cumsum() / df["volume"].groupby(df["date"]).cumsum().replace(0, np.nan)
        amihud_raw = (dp.abs() / df["close"].replace(0, np.nan)) / df["volume"].replace(0, np.nan)
        amihud_med = amihud_raw.rolling(MICRO_ROLL_WIN).median().replace(0, np.nan)
        df["kyle_lambda_ratio"] = (amihud_raw / amihud_med).fillna(1.0)
    else:
        df["vol_sma"] = np.nan
        hlc3 = (df["high"] + df["low"] + df["close"]) / 3.0
        df["vwap"] = hlc3.groupby(df["date"]).expanding().mean().reset_index(level=0, drop=True)
        df["kyle_lambda_ratio"] = 1.0

    log_ret = np.log(df["close"] / df["close"].shift(1))
    df["iv"] = (log_ret.rolling(75).std() * np.sqrt(75 * 252)).fillna(0.24).clip(0.14, 0.75)

    atr_sum = df["atr1"].rolling(CHOP_LEN).sum()
    hl_span = (df["high"].rolling(CHOP_LEN).max() - df["low"].rolling(CHOP_LEN).min()).clip(lower=0.0001)
    df["chop"] = 100.0 * np.log10(atr_sum / hl_span) / np.log10(CHOP_LEN)

    st_flip = df["st_dir"].diff().fillna(0) != 0
    df["bars_since_flip"] = df.groupby(st_flip.cumsum()).cumcount()

    df_15 = (
        df.set_index("datetime")
        .resample("15min", origin="start_day", offset="15min")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
        .dropna()
    )
    if len(df_15) >= 20:
        _, htf_st_dir = calc_supertrend(df_15["high"], df_15["low"], df_15["close"], ST_PERIOD, ST_FACTOR)
        df_15["conf_st_dir"] = pd.Series(htf_st_dir, index=df_15.index).shift(1)
        df_15["conf_ema"]    = df_15["close"].ewm(span=20, adjust=False).mean().shift(1)
        df_15["conf_close"]  = df_15["close"].shift(1)
        df = pd.merge_asof(df, df_15[["conf_st_dir", "conf_ema", "conf_close"]].reset_index(), on="datetime", direction="backward")
    else:
        df["conf_st_dir"], df["conf_ema"], df["conf_close"] = np.nan, np.nan, np.nan

    return df


def run_symbol_simulation(
    sym: str,
    df_raw: pd.DataFrame,
    inst_info: dict,
    target_date=None,
    live_oc_cache: dict = None,
    nifty_regime_df: pd.DataFrame = None,
    prepared_df: pd.DataFrame = None,
    micro_mode: str = "BASELINE",
) -> list:
    """
    Runs synchronized bar-by-bar simulation.
    micro_mode options:
      - "BASELINE"          : Original ATR_SL_MULT=0.75, no microstructure filters
      - "MICRO_FILTER_ONLY" : Original ATR_SL_MULT=0.75 + Glosten-Milgrom & Kyle's Lambda filters
      - "MICRO_TIGHT_SL"    : Tighter ATR_SL_MULT=0.45 floored by Roll Model spread + Glosten-Milgrom & Kyle's Lambda filters
    """
    df = prepared_df if prepared_df is not None else prepare_symbol_df(df_raw)
    if len(df) < 40:
        return []
    if "nifty_bull" not in df.columns:
        if nifty_regime_df is not None and not nifty_regime_df.empty and sym != "NIFTY":
            df = pd.merge_asof(df, nifty_regime_df[["datetime", "nifty_bull", "nifty_bear"]], on="datetime", direction="backward")
        else:
            df = df.copy()
            df["nifty_bull"] = True
            df["nifty_bear"] = True

    use_micro_filters = micro_mode in ("MICRO_FILTER_ONLY", "MICRO_TIGHT_SL")
    use_tight_sl      = micro_mode == "MICRO_TIGHT_SL"

    sl_mult    = MICRO_TIGHT_SL_MULT if use_tight_sl else ATR_SL_MULT
    sl_max_atr = MICRO_TIGHT_MAX_ATR if use_tight_sl else 1.75
    sl_rst_atr = MICRO_TIGHT_RST_ATR if use_tight_sl else 1.20

    tier_name, tgt_pct, rec_strike = get_symbol_tier_info(sym)
    lot_size = int(inst_info.get("lotSize", 1))

    n = len(df)
    highs   = df["high"].to_numpy()
    lows    = df["low"].to_numpy()
    opens   = df["open"].to_numpy()
    closes  = df["close"].to_numpy()
    vols    = df["volume"].to_numpy()
    atrs    = df["atr"].to_numpy()
    st_v    = df["st_val"].to_numpy()
    st_d    = df["st_dir"].to_numpy()
    adxs    = df["adx"].to_numpy()
    rsis    = df["rsi"].to_numpy()
    ema20s  = df["ema20"].to_numpy()
    n_bull  = df["nifty_bull"].fillna(True).to_numpy()
    n_bear  = df["nifty_bear"].fillna(True).to_numpy()
    dip     = df["di_plus"].to_numpy()
    dim     = df["di_minus"].to_numpy()
    vwaps   = df["vwap"].to_numpy()
    chops   = df["chop"].to_numpy()
    bsf     = df["bars_since_flip"].to_numpy()
    vsma    = df["vol_sma"].to_numpy()
    cpr_t   = df["cpr_top"].to_numpy()
    cpr_b   = df["cpr_bot"].to_numpy()
    htf_d   = df["conf_st_dir"].to_numpy()
    htf_e   = df["conf_ema"].to_numpy()
    htf_c   = df["conf_close"].to_numpy()
    ivs     = df["iv"].to_numpy()
    rolls   = df["roll_spread"].to_numpy()
    gm_rat  = df["gm_range_ratio"].to_numpy()
    kl_rat  = df["kyle_lambda_ratio"].to_numpy()
    dts     = df["datetime"].tolist()
    dates   = df["date"].tolist()
    has_vol = bool(df["has_vol"].iloc[0])

    last_sh, sh_broken = np.nan, False
    last_sl, sl_broken = np.nan, False
    bull_ob_top, bull_ob_bot, bull_ob_exp, bull_ob_used = np.nan, np.nan, -1, True
    bear_ob_top, bear_ob_bot, bear_ob_exp, bear_ob_used = np.nan, np.nan, -1, True

    flip_mid_up, flip_bar_up, flip_up_broke, flip_up_used = np.nan, -1, False, False
    flip_mid_dn, flip_bar_dn, flip_dn_broke, flip_dn_used = np.nan, -1, False, False

    trade_state = 0
    entry_px, sl_px, tp_px = np.nan, np.nan, np.nan
    tp_reached, is_trailing, peak_px = False, False, np.nan
    entry_dt, entry_iv, entry_setup, entry_side = None, 0.24, "", ""
    entry_bar_idx = -1
    entry_at_open = False
    daily_trades = 0
    cur_day = None

    completed_trades = []

    for i in range(25, n):
        dt = dts[i]
        d  = dates[i]
        if cur_day != d:
            trade_state = 0
            daily_trades = 0
            cur_day = d

        # Swing pivots
        piv_idx = i - SWING_LEN
        if piv_idx >= SWING_LEN:
            win_h = highs[piv_idx - SWING_LEN : piv_idx + SWING_LEN + 1]
            win_l = lows[piv_idx - SWING_LEN : piv_idx + SWING_LEN + 1]
            if highs[piv_idx] == np.max(win_h):
                last_sh, sh_broken = highs[piv_idx], False
            if lows[piv_idx] == np.min(win_l):
                last_sl, sl_broken = lows[piv_idx], False

        if not bull_ob_used and not np.isnan(bull_ob_bot) and closes[i] < bull_ob_bot:
            bull_ob_used = True
        if not bear_ob_used and not np.isnan(bear_ob_top) and closes[i] > bear_ob_top:
            bear_ob_used = True

        if not np.isnan(last_sh) and not sh_broken and closes[i] > last_sh and closes[i - 1] <= last_sh:
            sh_broken = True
            for k in range(1, 11):
                if i - k >= 0 and closes[i - k] < opens[i - k]:
                    bull_ob_top, bull_ob_bot, bull_ob_exp, bull_ob_used = highs[i - k], lows[i - k], i + BOX_EXTEND, False
                    break

        if not np.isnan(last_sl) and not sl_broken and closes[i] < last_sl and closes[i - 1] >= last_sl:
            sl_broken = True
            for k in range(1, 11):
                if i - k >= 0 and closes[i - k] > opens[i - k]:
                    bear_ob_top, bear_ob_bot, bear_ob_exp, bear_ob_used = highs[i - k], lows[i - k], i + BOX_EXTEND, False
                    break

        if st_d[i] == -1 and st_d[i - 1] == 1:
            flip_mid_up, flip_bar_up, flip_up_broke, flip_up_used = (highs[i] + lows[i]) / 2.0, i, False, False
        elif not np.isnan(flip_mid_up) and closes[i] < flip_mid_up:
            flip_up_broke = True

        if st_d[i] == 1 and st_d[i - 1] == -1:
            flip_mid_dn, flip_bar_dn, flip_dn_broke, flip_dn_used = (highs[i] + lows[i]) / 2.0, i, False, False
        elif not np.isnan(flip_mid_dn) and closes[i] > flip_mid_dn:
            flip_dn_broke = True

        hr, mn = dt.hour, dt.minute
        mins_day = hr * 60 + mn
        in_entry_time = ((FIRST_ENTRY_HOUR * 60 + FIRST_ENTRY_MIN) <= mins_day <= (LAST_ENTRY_HOUR * 60 + LAST_ENTRY_MIN))
        is_eod_bar    = (hr == EOD_HOUR and mn >= EOD_MIN) or (hr > EOD_HOUR)

        # ------------------------------------------
        # A. CHECK ENTRIES FIRST
        # ------------------------------------------
        if trade_state == 0 and in_entry_time and daily_trades < MAX_TRADES_PER_DAY and not is_eod_bar:
            if not np.isnan(atrs[i - 1]) and not np.isnan(cpr_t[i - 1]) and not np.isnan(st_v[i - 1]):
                # Microstructure Adverse-Selection & Liquidity Gate (Glosten-Milgrom + Kyle's Lambda)
                micro_ok = True
                if use_micro_filters:
                    gm_ok   = gm_rat[i - 1] <= MICRO_GM_MAX_TR_ATR
                    kyle_ok = (not has_vol) or (kl_rat[i - 1] <= MICRO_KYLE_MAX_RATIO)
                    micro_ok = gm_ok and kyle_ok

                if micro_ok:
                    cpr_w_pct  = ((cpr_t[i - 1] - cpr_b[i - 1]) / closes[i - 1]) * 100.0
                    vwap_d_pct = (abs(closes[i - 1] - vwaps[i - 1]) / closes[i - 1]) * 100.0

                    chop_ok = (not USE_CHOP_IDX) or (chops[i - 1] < CHOP_MAX)
                    cool_ok = (not USE_ST_COOL) or (bsf[i - 1] >= ST_MIN_BARS)
                    cprw_ok = (not USE_CPR_WIDTH) or (cpr_w_pct <= MAX_CPR_PCT)
                    vwpd_ok = vwap_d_pct >= MIN_VWAP_DIST

                    is_choppy_mkt  = not (chop_ok and cool_ok and cprw_ok and vwpd_ok)
                    is_choppy_flip = not (cprw_ok and vwpd_ok)

                    htf_bull = (not USE_HTF) or (np.isnan(htf_d[i - 1])) or ((htf_d[i - 1] == -1) and (htf_c[i - 1] > htf_e[i - 1]))
                    htf_bear = (not USE_HTF) or (np.isnan(htf_d[i - 1])) or ((htf_d[i - 1] == 1)  and (htf_c[i - 1] < htf_e[i - 1]))

                    vol_ok   = (not USE_VOL) or (not has_vol) or (np.isnan(vsma[i - 2])) or (vols[i - 2] >= vsma[i - 2] * VOL_MULT)
                    adx_base = (adxs[i - 1] >= ADX_MIN) and (not ADX_RISING or adxs[i - 1] > adxs[i - 2])
                    adx_ce   = (not USE_ADX) or (adx_base and dip[i - 1] > dim[i - 1])
                    adx_pe   = (not USE_ADX) or (adx_base and dim[i - 1] > dip[i - 1])

                    cpr_ce   = (not USE_CPR) or (closes[i - 1] > cpr_t[i - 1])
                    cpr_pe   = (not USE_CPR) or (closes[i - 1] < cpr_b[i - 1])
                    vwap_ce  = closes[i - 1] > vwaps[i - 1]
                    vwap_pe  = closes[i - 1] < vwaps[i - 1]

                    rsi_ce   = (not USE_RSI_FILTER) or (not np.isnan(rsis[i - 1]) and (RSI_CE_MIN <= rsis[i - 1] <= RSI_CE_MAX))
                    rsi_pe   = (not USE_RSI_FILTER) or (not np.isnan(rsis[i - 1]) and (RSI_PE_MIN <= rsis[i - 1] <= RSI_PE_MAX))

                    ema_ce   = (not USE_EMA20_FILTER) or (
                        not np.isnan(ema20s[i - 1])
                        and (closes[i - 1] > ema20s[i - 1])
                        and (ema20s[i - 1] > ema20s[i - 2])
                        and ((closes[i - 1] - ema20s[i - 1]) <= atrs[i - 1] * EMA20_MAX_ATR_DIST)
                    )
                    ema_pe   = (not USE_EMA20_FILTER) or (
                        not np.isnan(ema20s[i - 1])
                        and (closes[i - 1] < ema20s[i - 1])
                        and (ema20s[i - 1] < ema20s[i - 2])
                        and ((ema20s[i - 1] - closes[i - 1]) <= atrs[i - 1] * EMA20_MAX_ATR_DIST)
                    )

                    mkt_ce   = (not USE_NIFTY_REGIME) or bool(n_bull[i - 1])
                    mkt_pe   = (not USE_NIFTY_REGIME) or bool(n_bear[i - 1])
                    shield_ce = rsi_ce and ema_ce and mkt_ce
                    shield_pe = rsi_pe and ema_pe and mkt_pe

                    # 1. RETEST
                    c1_rng  = highs[i - 2] - lows[i - 2]
                    c1_body = abs(closes[i - 2] - opens[i - 2])
                    c1_mid  = (highs[i - 2] + lows[i - 2]) / 2.0

                    imp_ce  = (closes[i - 2] > opens[i - 2]) and (closes[i - 2] > st_v[i - 2]) and (c1_body >= atrs[i - 2] * C1_MIN_ATR) and (c1_body >= c1_rng * C1_BODY_RATIO) and vol_ok
                    imp_pe  = (closes[i - 2] < opens[i - 2]) and (closes[i - 2] < st_v[i - 2]) and (c1_body >= atrs[i - 2] * C1_MIN_ATR) and (c1_body >= c1_rng * C1_BODY_RATIO) and vol_ok

                    ret_ce  = imp_ce and (closes[i - 1] >= c1_mid) and (lows[i - 1] >= lows[i - 2]) and (st_d[i - 1] == -1) and cpr_ce and vwap_ce and adx_ce and (not is_choppy_mkt) and htf_bull and shield_ce
                    ret_pe  = imp_pe and (closes[i - 1] <= c1_mid) and (highs[i - 1] <= highs[i - 2]) and (st_d[i - 1] == 1)  and cpr_pe and vwap_pe and adx_pe and (not is_choppy_mkt) and htf_bear and shield_pe

                    # 2. SMC OB
                    ob_ce   = (not bull_ob_used) and (not np.isnan(bull_ob_top)) and (i <= bull_ob_exp) and (lows[i] <= bull_ob_top) and (closes[i] > bull_ob_bot) and (closes[i] > opens[i]) and (st_d[i] == -1) and (closes[i] > vwaps[i]) and adx_ce and cpr_ce and (not is_choppy_mkt) and htf_bull and shield_ce
                    ob_pe   = (not bear_ob_used) and (not np.isnan(bear_ob_top)) and (i <= bear_ob_exp) and (highs[i] >= bear_ob_bot) and (closes[i] < bear_ob_top) and (closes[i] < opens[i]) and (st_d[i] == 1)  and (closes[i] < vwaps[i]) and adx_pe and cpr_pe and (not is_choppy_mkt) and htf_bear and shield_pe

                    # 3. FLIP50
                    age_up  = (i - 1) - flip_bar_up
                    age_dn  = (i - 1) - flip_bar_dn
                    flp_ce  = USE_FLIP_50 and (not flip_up_used) and (not flip_up_broke) and (FLIP_MIN_BARS <= age_up <= FLIP_MAX_BARS) and (st_d[i - 1] == -1) and (lows[i - 1] <= flip_mid_up + atrs[i - 1] * FLIP_TOUCH_TOL) and (closes[i - 1] > flip_mid_up) and (closes[i - 1] > opens[i - 1]) and cpr_ce and vwap_ce and (dip[i - 1] > dim[i - 1]) and (not is_choppy_flip) and htf_bull and shield_ce
                    flp_pe  = USE_FLIP_50 and (not flip_dn_used) and (not flip_dn_broke) and (FLIP_MIN_BARS <= age_dn <= FLIP_MAX_BARS) and (st_d[i - 1] == 1)  and (highs[i - 1] >= flip_mid_dn - atrs[i - 1] * FLIP_TOUCH_TOL) and (closes[i - 1] < flip_mid_dn) and (closes[i - 1] < opens[i - 1]) and cpr_pe and vwap_pe and (dim[i - 1] > dip[i - 1]) and (not is_choppy_flip) and htf_bear and shield_pe

                    if ret_ce or ob_ce or flp_ce:
                        is_ob = (not ret_ce) and ob_ce
                        trade_state   = 1
                        entry_side    = "CE"
                        entry_setup   = "RETEST" if ret_ce else ("SMC OB" if is_ob else "FLIP50")
                        entry_px      = float(closes[i]) if is_ob else float(opens[i])
                        atr_ref       = float(atrs[i]) if is_ob else float(atrs[i - 1])
                        roll_ref      = float(rolls[i]) if is_ob else float(rolls[i - 1])
                        buf           = atr_ref * sl_mult
                        if is_ob:
                            bull_ob_used  = True
                            sl_px         = float(bull_ob_bot) - buf
                            entry_at_open = False
                        else:
                            if entry_setup == "FLIP50":
                                flip_up_used = True
                            sl_px         = min(float(lows[i - 1]), float(lows[i - 2])) - buf
                            entry_at_open = False
                        if sl_px >= entry_px or (entry_px - sl_px) > (atr_ref * sl_max_atr):
                            sl_px = entry_px - (atr_ref * sl_rst_atr)
                        # Roll Model Noise Floor: never set SL tighter than 1.25x natural bounce spread
                        if use_tight_sl and roll_ref > 0:
                            min_sl_dist = roll_ref * MICRO_ROLL_FLOOR_MUL
                            if (entry_px - sl_px) < min_sl_dist:
                                sl_px = entry_px - min_sl_dist
                        tp_px         = entry_px * (1.0 + tgt_pct / 100.0)
                        tp_reached    = False
                        is_trailing   = False
                        peak_px       = entry_px
                        entry_dt      = dt
                        entry_iv      = float(ivs[i - 1])
                        entry_bar_idx = i
                        daily_trades += 1

                    elif ret_pe or ob_pe or flp_pe:
                        is_ob = (not ret_pe) and ob_pe
                        trade_state   = -1
                        entry_side    = "PE"
                        entry_setup   = "RETEST" if ret_pe else ("SMC OB" if is_ob else "FLIP50")
                        entry_px      = float(closes[i]) if is_ob else float(opens[i])
                        atr_ref       = float(atrs[i]) if is_ob else float(atrs[i - 1])
                        roll_ref      = float(rolls[i]) if is_ob else float(rolls[i - 1])
                        buf           = atr_ref * sl_mult
                        if is_ob:
                            bear_ob_used  = True
                            sl_px         = float(bear_ob_top) + buf
                            entry_at_open = False
                        else:
                            if entry_setup == "FLIP50":
                                flip_dn_used = True
                            sl_px         = max(float(highs[i - 1]), float(highs[i - 2])) + buf
                            entry_at_open = False
                        if sl_px <= entry_px or (sl_px - entry_px) > (atr_ref * sl_max_atr):
                            sl_px = entry_px + (atr_ref * sl_rst_atr)
                        if use_tight_sl and roll_ref > 0:
                            min_sl_dist = roll_ref * MICRO_ROLL_FLOOR_MUL
                            if (sl_px - entry_px) < min_sl_dist:
                                sl_px = entry_px + min_sl_dist
                        tp_px         = entry_px * (1.0 - tgt_pct / 100.0)
                        tp_reached    = False
                        is_trailing   = False
                        peak_px       = entry_px
                        entry_dt      = dt
                        entry_iv      = float(ivs[i - 1])
                        entry_bar_idx = i
                        daily_trades += 1

        # ------------------------------------------
        # B. CHECK EXITS
        # ------------------------------------------
        exit_window = (i > entry_bar_idx) or entry_at_open
        if trade_state == 1 and exit_window:
            tp_hit = (not tp_reached) and (highs[i] >= tp_px)
            sl_hit = lows[i] <= sl_px
            exit_px, exit_reason = np.nan, ""

            if tp_hit and not sl_hit:
                if TRAIL_AFTER_TGT:
                    tp_reached  = True
                    is_trailing = True
                    peak_px     = float(highs[i])
                    lock_lvl    = entry_px + (tp_px - entry_px) * POST_TGT_LOCK_FRAC
                    sl_px       = max(sl_px, lock_lvl)
                else:
                    exit_px, exit_reason = tp_px, f"TARGET (+{tgt_pct}%)"
            elif sl_hit:
                exit_px = float(opens[i]) if opens[i] < sl_px else sl_px
                if tp_reached and exit_px < entry_px:
                    exit_px = entry_px + (tp_px - entry_px) * POST_TGT_LOCK_FRAC
                exit_reason = "POST-TGT TRAIL EXIT" if tp_reached else ("ATR TRAIL EXIT" if is_trailing else "STOP LOSS")
            elif is_eod_bar:
                exit_px, exit_reason = float(closes[i]), "EOD SQUARE-OFF"

            if not np.isnan(exit_px):
                hold_mins = max((dt - entry_dt).total_seconds() / 60.0, 5.0)
                spot_pnl_pct = round(((exit_px - entry_px) / entry_px) * 100.0, 3)
                live_oc = live_oc_cache.get((sym, "CE")) if (live_oc_cache and d == target_date) else None
                opt_legs = compute_option_pnl_legs(entry_px, exit_px, hold_mins, entry_iv, "CE", lot_size, live_oc)
                rec_leg  = opt_legs[rec_strike]
                if target_date is None or d == target_date:
                    completed_trades.append({
                        "Variant": micro_mode,
                        "Date": str(d),
                        "Symbol": sym,
                        "Tier": tier_name,
                        "Setup": entry_setup,
                        "Side": "CE",
                        "Rec_Strike": rec_strike,
                        "Entry_Time": entry_dt.strftime("%H:%M"),
                        "Exit_Time": dt.strftime("%H:%M"),
                        "Spot_Entry": round(entry_px, 2),
                        "Spot_Exit": round(exit_px, 2),
                        "Spot_PnL_%": spot_pnl_pct,
                        "Exit_Reason": exit_reason,
                        "Lot_Size": lot_size,
                        "Strike_Price": rec_leg["strike"],
                        "Opt_Entry": rec_leg["opt_entry"],
                        "Opt_Exit": rec_leg["opt_exit"],
                        "Qty": rec_leg["qty"],
                        "Capital_Used": rec_leg["buy_val"],
                        "Gross_PnL_Rs": rec_leg["gross_pnl"],
                        "Brokerage_Rs": rec_leg["brokerage"],
                        "Taxes_Charges_Rs": rec_leg["taxes"],
                        "Total_Cost_Rs": rec_leg["charges"],
                        "Net_PnL_Rs": rec_leg["net_pnl"],
                        "Net_ROI_%": rec_leg["net_pct"],
                        "ITM_Net_PnL_Rs": opt_legs["ITM"]["net_pnl"],
                        "ATM_Net_PnL_Rs": opt_legs["ATM"]["net_pnl"],
                        "OTM_Net_PnL_Rs": opt_legs["OTM"]["net_pnl"],
                    })
                trade_state = 0
            else:
                if tp_reached:
                    peak_px = max(peak_px, float(highs[i]))
                    sl_px = max(sl_px, peak_px - float(atrs[i]) * POST_TGT_MUL)
                elif PRE_TGT_TRAIL:
                    gain_pct = ((float(highs[i]) - entry_px) / entry_px) * 100.0
                    if gain_pct >= TRAIL_ACT_PCT:
                        is_trailing = True
                        if BE_LOCK and gain_pct >= max(0.42, tgt_pct * 0.75):
                            sl_px = max(sl_px, entry_px * (1.0 + BE_LOCK_PCT / 100.0))
                        sl_px = max(sl_px, float(closes[i]) - float(atrs[i]) * ATR_TRAIL_MUL)

        elif trade_state == -1 and exit_window:
            tp_hit = (not tp_reached) and (lows[i] <= tp_px)
            sl_hit = highs[i] >= sl_px
            exit_px, exit_reason = np.nan, ""

            if tp_hit and not sl_hit:
                if TRAIL_AFTER_TGT:
                    tp_reached  = True
                    is_trailing = True
                    peak_px     = float(lows[i])
                    lock_lvl    = entry_px - (entry_px - tp_px) * POST_TGT_LOCK_FRAC
                    sl_px       = min(sl_px, lock_lvl)
                else:
                    exit_px, exit_reason = tp_px, f"TARGET (-{tgt_pct}%)"
            elif sl_hit:
                exit_px = float(opens[i]) if opens[i] > sl_px else sl_px
                if tp_reached and exit_px > entry_px:
                    exit_px = entry_px - (entry_px - tp_px) * POST_TGT_LOCK_FRAC
                exit_reason = "POST-TGT TRAIL EXIT" if tp_reached else ("ATR TRAIL EXIT" if is_trailing else "STOP LOSS")
            elif is_eod_bar:
                exit_px, exit_reason = float(closes[i]), "EOD SQUARE-OFF"

            if not np.isnan(exit_px):
                hold_mins = max((dt - entry_dt).total_seconds() / 60.0, 5.0)
                spot_pnl_pct = round(((entry_px - exit_px) / entry_px) * 100.0, 3)
                live_oc = live_oc_cache.get((sym, "PE")) if (live_oc_cache and d == target_date) else None
                opt_legs = compute_option_pnl_legs(entry_px, exit_px, hold_mins, entry_iv, "PE", lot_size, live_oc)
                rec_leg  = opt_legs[rec_strike]
                if target_date is None or d == target_date:
                    completed_trades.append({
                        "Variant": micro_mode,
                        "Date": str(d),
                        "Symbol": sym,
                        "Tier": tier_name,
                        "Setup": entry_setup,
                        "Side": "PE",
                        "Rec_Strike": rec_strike,
                        "Entry_Time": entry_dt.strftime("%H:%M"),
                        "Exit_Time": dt.strftime("%H:%M"),
                        "Spot_Entry": round(entry_px, 2),
                        "Spot_Exit": round(exit_px, 2),
                        "Spot_PnL_%": spot_pnl_pct,
                        "Exit_Reason": exit_reason,
                        "Lot_Size": lot_size,
                        "Strike_Price": rec_leg["strike"],
                        "Opt_Entry": rec_leg["opt_entry"],
                        "Opt_Exit": rec_leg["opt_exit"],
                        "Qty": rec_leg["qty"],
                        "Capital_Used": rec_leg["buy_val"],
                        "Gross_PnL_Rs": rec_leg["gross_pnl"],
                        "Brokerage_Rs": rec_leg["brokerage"],
                        "Taxes_Charges_Rs": rec_leg["taxes"],
                        "Total_Cost_Rs": rec_leg["charges"],
                        "Net_PnL_Rs": rec_leg["net_pnl"],
                        "Net_ROI_%": rec_leg["net_pct"],
                        "ITM_Net_PnL_Rs": opt_legs["ITM"]["net_pnl"],
                        "ATM_Net_PnL_Rs": opt_legs["ATM"]["net_pnl"],
                        "OTM_Net_PnL_Rs": opt_legs["OTM"]["net_pnl"],
                    })
                trade_state = 0
            else:
                if tp_reached:
                    peak_px = min(peak_px, float(lows[i]))
                    sl_px = min(sl_px, peak_px + float(atrs[i]) * POST_TGT_MUL)
                elif PRE_TGT_TRAIL:
                    gain_pct = ((entry_px - float(lows[i])) / entry_px) * 100.0
                    if gain_pct >= TRAIL_ACT_PCT:
                        is_trailing = True
                        if BE_LOCK and gain_pct >= max(0.42, tgt_pct * 0.75):
                            sl_px = min(sl_px, entry_px * (1.0 - BE_LOCK_PCT / 100.0))
                        sl_px = min(sl_px, float(closes[i]) + float(atrs[i]) * ATR_TRAIL_MUL)

    return completed_trades


def apply_strict_daily_cap(trades: list, mode: str = DAILY_CAP_MODE) -> list:
    if not trades:
        return []
    df_t = pd.DataFrame(trades)
    df_t["_ent"] = pd.to_datetime(df_t["Date"] + " " + df_t["Entry_Time"])
    setup_prio = {"FLIP50": 0, "RETEST": 1, "SMC OB": 2}
    df_t["_prio"] = df_t["Setup"].map(setup_prio).fillna(3)
    df_t = df_t.sort_values(["Date", "_ent", "_prio", "Symbol"]).reset_index(drop=True)
    kept = []
    for _, grp in df_t.groupby("Date", sort=True):
        cum_cap = 0.0
        cnt = 0
        for _, row in grp.iterrows():
            cap = float(row["Capital_Used"])
            if mode == "MAX_5_DAILY":
                if cnt < 5:
                    cnt += 1
                    kept.append(row.drop(["_ent", "_prio"]).to_dict())
            elif mode == "MAX_10_DAILY":
                if cnt < 10:
                    cnt += 1
                    kept.append(row.drop(["_ent", "_prio"]).to_dict())
            else:  # 1L_DAILY_CAP
                if cum_cap + cap <= MAX_DAILY_BUDGET:
                    cum_cap += cap
                    cnt += 1
                    kept.append(row.drop(["_ent", "_prio"]).to_dict())
    return kept


def build_variant_comparison_csv(variant_trades_map: dict, tag_lbl: str, today_str: str) -> pd.DataFrame:
    """Builds and saves the side-by-side CSV comparison across BASELINE, MICRO_FILTER_ONLY, and MICRO_TIGHT_SL."""
    rows = []
    for v_name, t_list in variant_trades_map.items():
        if not t_list:
            rows.append({
                "Variant": v_name,
                "Daily_Cap_Mode": DAILY_CAP_MODE,
                "Total_Trades": 0,
                "Winning_Trades": 0,
                "Win_Rate_%": 0.0,
                "Initial_SL_Hits": 0,
                "SL_Hit_Rate_%": 0.0,
                "Avg_Loss_on_SL_Rs": 0.0,
                "Avg_Win_Rs": 0.0,
                "Profit_Factor": 0.0,
                "Gross_PnL_Rs": 0.0,
                "Total_Charges_Rs": 0.0,
                "Net_PnL_Rs": 0.0,
                "ITM_Net_PnL_Rs": 0.0,
                "OTM_Net_PnL_Rs": 0.0,
                "Max_Drawdown_Rs": 0.0,
            })
            continue

        df_v = pd.DataFrame(t_list).sort_values(["Date", "Entry_Time"]).reset_index(drop=True)
        tot = len(df_v)
        wins = df_v[df_v["Net_PnL_Rs"] > 0]
        losses = df_v[df_v["Net_PnL_Rs"] <= 0]
        sl_only = df_v[df_v["Exit_Reason"] == "STOP LOSS"]

        gross_win = wins["Net_PnL_Rs"].sum() if not wins.empty else 0.0
        gross_loss = abs(losses["Net_PnL_Rs"].sum()) if not losses.empty else 0.0
        pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else 999.0

        cum_eq = df_v["Net_PnL_Rs"].cumsum()
        max_dd = round((cum_eq.cummax() - cum_eq).max(), 2)

        rows.append({
            "Variant": v_name,
            "Daily_Cap_Mode": DAILY_CAP_MODE,
            "Total_Trades": tot,
            "Winning_Trades": len(wins),
            "Win_Rate_%": round((len(wins) / tot) * 100.0, 2),
            "Initial_SL_Hits": len(sl_only),
            "SL_Hit_Rate_%": round((len(sl_only) / tot) * 100.0, 2),
            "Avg_Loss_on_SL_Rs": round(sl_only["Net_PnL_Rs"].mean(), 2) if not sl_only.empty else 0.0,
            "Avg_Win_Rs": round(wins["Net_PnL_Rs"].mean(), 2) if not wins.empty else 0.0,
            "Profit_Factor": pf,
            "Gross_PnL_Rs": round(df_v["Gross_PnL_Rs"].sum(), 2),
            "Total_Charges_Rs": round(df_v["Total_Cost_Rs"].sum(), 2),
            "Net_PnL_Rs": round(df_v["Net_PnL_Rs"].sum(), 2),
            "ITM_Net_PnL_Rs": round(df_v["ITM_Net_PnL_Rs"].sum(), 2),
            "OTM_Net_PnL_Rs": round(df_v["OTM_Net_PnL_Rs"].sum(), 2),
            "Max_Drawdown_Rs": max_dd,
        })

        # Also save individual trade-level CSV for each variant
        df_v.to_csv(REPORTS_DIR / f"Trades_{v_name}_{tag_lbl}_{today_str}.csv", index=False)

    comp_df = pd.DataFrame(rows)
    comp_csv = REPORTS_DIR / f"Microstructure_SL_Comparison_{tag_lbl}_{today_str}.csv"
    comp_df.to_csv(comp_csv, index=False)
    print(f"[CSV] Saved side-by-side comparison: {comp_csv}")
    print(comp_df.to_string(index=False))
    return comp_df


# ==========================================
# 6. STYLED EXCEL REPORT GENERATOR
# ==========================================
def generate_styled_excel(trades_list: list, filepath: Path, report_title: str, comp_df: pd.DataFrame = None):
    wb = Workbook()
    hdr_fill   = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
    sub_fill   = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    zebra_fill = PatternFill(start_color="F5F7FA", end_color="F5F7FA", fill_type="solid")
    win_fill   = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    loss_fill  = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")

    hdr_font   = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    title_font = Font(name="Calibri", size=14, bold=True, color="1B365D")
    bold_font  = Font(name="Calibri", size=10, bold=True, color="000000")
    reg_font   = Font(name="Calibri", size=10, bold=False, color="000000")

    thin_side   = Side(style="thin", color="D9D9D9")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    df = pd.DataFrame(trades_list)

    ws1 = wb.active
    ws1.title = "1_Executive_Summary"
    ws1.views.sheetView[0].showGridLines = True
    ws1["A1"] = report_title
    ws1["A1"].font = title_font
    ws1["A2"] = f"Official DhanHQ NSE Data | Strict Daily Mode: {DAILY_CAP_MODE} (Rs {CAPITAL_PER_TRADE:,.0f}/slot) | Exact Lot Size + NSE Brokerage & Taxes"
    ws1["A2"].font = Font(name="Calibri", size=10, italic=True, color="595959")

    if df.empty:
        ws1["A4"] = "No trades triggered during this period."
        wb.save(filepath)
        return

    headers_kpi = ["Strike Strategy", "Total Trades", "Winning Trades", "Win Rate %", "Gross P&L (Rs)", "Brokerage & Taxes (Rs)", "Net P&L (Rs)", "Avg Net P&L / Trade (Rs)"]
    ws1.append([])
    ws1.append(headers_kpi)
    for col_idx in range(1, len(headers_kpi) + 1):
        c = ws1.cell(row=4, column=col_idx)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", vertical="center")

    tot_trades = len(df)
    wins_rec   = int((df["Net_PnL_Rs"] > 0).sum())
    win_rate   = round((wins_rec / tot_trades) * 100.0, 2)
    gross_rec  = round(df["Gross_PnL_Rs"].sum(), 2)
    cost_rec   = round(df["Total_Cost_Rs"].sum(), 2)
    net_rec    = round(df["Net_PnL_Rs"].sum(), 2)
    avg_rec    = round(df["Net_PnL_Rs"].mean(), 2)

    itm_wins = int((df["ITM_Net_PnL_Rs"] > 0).sum())
    atm_wins = int((df["ATM_Net_PnL_Rs"] > 0).sum())
    otm_wins = int((df["OTM_Net_PnL_Rs"] > 0).sum())

    summary_rows = [
        ["ATM (0.50 Delta — Primary)", tot_trades, wins_rec, win_rate, gross_rec, cost_rec, net_rec, avg_rec],
        ["All ITM (0.70 Delta)", tot_trades, itm_wins, round(itm_wins / tot_trades * 100, 2), "-", "-", round(df["ITM_Net_PnL_Rs"].sum(), 2), round(df["ITM_Net_PnL_Rs"].mean(), 2)],
        ["All ATM (0.50 Delta)", tot_trades, atm_wins, round(atm_wins / tot_trades * 100, 2), "-", "-", round(df["ATM_Net_PnL_Rs"].sum(), 2), round(df["ATM_Net_PnL_Rs"].mean(), 2)],
        ["All OTM (0.30 Delta)", tot_trades, otm_wins, round(otm_wins / tot_trades * 100, 2), "-", "-", round(df["OTM_Net_PnL_Rs"].sum(), 2), round(df["OTM_Net_PnL_Rs"].mean(), 2)],
    ]

    for r_i, r_data in enumerate(summary_rows, start=5):
        ws1.append(r_data)
        for c_i in range(1, len(headers_kpi) + 1):
            cell = ws1.cell(row=r_i, column=c_i)
            cell.font = bold_font if r_i == 5 else reg_font
            cell.border = cell_border
            if r_i == 5:
                cell.fill = sub_fill
            if isinstance(cell.value, (int, float)) and c_i >= 5:
                cell.number_format = "#,##0.00"

    ws1.append([])
    ws1.append(["Setup Type", "Trades", "Wins", "Win Rate %", "Net P&L (Rs)", "Avg Net P&L (Rs)"])
    for c_i in range(1, 7):
        c = ws1.cell(row=10, column=c_i)
        c.fill = hdr_fill
        c.font = hdr_font

    for idx_s, (stp, grp) in enumerate(df.groupby("Setup"), start=11):
        w_s = int((grp["Net_PnL_Rs"] > 0).sum())
        ws1.append([stp, len(grp), w_s, round(w_s / len(grp) * 100, 2), round(grp["Net_PnL_Rs"].sum(), 2), round(grp["Net_PnL_Rs"].mean(), 2)])
        for c_i in range(1, 7):
            cell = ws1.cell(row=idx_s, column=c_i)
            cell.font = reg_font
            cell.border = cell_border
            if c_i in (5, 6):
                cell.number_format = "#,##0.00"

    ws2 = wb.create_sheet("2_Symbol_Performance")
    ws2.views.sheetView[0].showGridLines = True
    sym_grp = df.groupby(["Symbol", "Tier", "Rec_Strike"]).agg(
        Trades=("Net_PnL_Rs", "count"),
        Wins=("Net_PnL_Rs", lambda x: int((x > 0).sum())),
        Gross_PnL_Rs=("Gross_PnL_Rs", "sum"),
        Total_Cost_Rs=("Total_Cost_Rs", "sum"),
        Net_PnL_Rs=("Net_PnL_Rs", "sum"),
        ITM_Net_Rs=("ITM_Net_PnL_Rs", "sum"),
        ATM_Net_Rs=("ATM_Net_PnL_Rs", "sum"),
        OTM_Net_Rs=("OTM_Net_PnL_Rs", "sum"),
    ).reset_index().sort_values("Net_PnL_Rs", ascending=False)
    sym_grp["Win_Rate_%"] = (sym_grp["Wins"] / sym_grp["Trades"] * 100).round(2)

    cols_s2 = list(sym_grp.columns)
    ws2.append(cols_s2)
    for c_i in range(1, len(cols_s2) + 1):
        c = ws2.cell(row=1, column=c_i)
        c.fill = hdr_fill
        c.font = hdr_font

    for r_idx, row_vals in enumerate(sym_grp.itertuples(index=False), start=2):
        ws2.append(list(row_vals))
        for c_i in range(1, len(cols_s2) + 1):
            cell = ws2.cell(row=r_idx, column=c_i)
            cell.font = reg_font
            cell.border = cell_border
            if r_idx % 2 == 1:
                cell.fill = zebra_fill
            if isinstance(cell.value, float):
                cell.number_format = "#,##0.00"

    ws3 = wb.create_sheet("3_All_Paper_Trades")
    ws3.views.sheetView[0].showGridLines = True
    cols_s3 = list(df.columns)
    ws3.append(cols_s3)
    for c_i in range(1, len(cols_s3) + 1):
        c = ws3.cell(row=1, column=c_i)
        c.fill = hdr_fill
        c.font = hdr_font

    net_col_idx = cols_s3.index("Net_PnL_Rs") + 1
    for r_idx, row_vals in enumerate(df.itertuples(index=False), start=2):
        ws3.append(list(row_vals))
        is_win = row_vals[net_col_idx - 1] > 0
        for c_i in range(1, len(cols_s3) + 1):
            cell = ws3.cell(row=r_idx, column=c_i)
            cell.font = reg_font
            cell.border = cell_border
            if c_i == net_col_idx:
                cell.fill = win_fill if is_win else loss_fill
                cell.font = bold_font
            elif r_idx % 2 == 1:
                cell.fill = zebra_fill
            if isinstance(cell.value, float):
                cell.number_format = "#,##0.00"

    ws4 = wb.create_sheet("4_Monthly_Breakdown")
    ws4.views.sheetView[0].showGridLines = True
    df["Month"] = df["Date"].astype(str).str.slice(0, 7)
    m_grp = df.groupby("Month").agg(
        Trading_Days=("Date", "nunique"),
        Trades=("Net_PnL_Rs", "count"),
        Wins=("Net_PnL_Rs", lambda x: int((x > 0).sum())),
        Avg_Daily_Cap=("Capital_Used", lambda x: round(x.sum() / max(df.loc[x.index, "Date"].nunique(), 1), 2)),
        Gross_PnL_Rs=("Gross_PnL_Rs", "sum"),
        Total_Cost_Rs=("Total_Cost_Rs", "sum"),
        Net_ATM_Rs=("Net_PnL_Rs", "sum"),
        Net_ITM_Rs=("ITM_Net_PnL_Rs", "sum"),
        Net_OTM_Rs=("OTM_Net_PnL_Rs", "sum"),
    ).reset_index().sort_values("Month")
    m_grp["Win_Rate_%"] = (m_grp["Wins"] / m_grp["Trades"] * 100).round(2)

    cols_s4 = list(m_grp.columns)
    ws4.append(cols_s4)
    for c_i in range(1, len(cols_s4) + 1):
        c = ws4.cell(row=1, column=c_i)
        c.fill = hdr_fill
        c.font = hdr_font

    for r_idx, row_vals in enumerate(m_grp.itertuples(index=False), start=2):
        ws4.append(list(row_vals))
        for c_i in range(1, len(cols_s4) + 1):
            cell = ws4.cell(row=r_idx, column=c_i)
            cell.font = reg_font
            cell.border = cell_border
            if r_idx % 2 == 1:
                cell.fill = zebra_fill
            if isinstance(cell.value, float):
                cell.number_format = "#,##0.00"

    sheets_to_format = [ws1, ws2, ws3, ws4]

    # --- TAB 5: MICROSTRUCTURE SL COMPARISON ---
    if comp_df is not None and not comp_df.empty:
        ws5 = wb.create_sheet("5_Microstructure_Comparison")
        ws5.views.sheetView[0].showGridLines = True
        cols_s5 = list(comp_df.columns)
        ws5.append(cols_s5)
        for c_i in range(1, len(cols_s5) + 1):
            c = ws5.cell(row=1, column=c_i)
            c.fill = hdr_fill
            c.font = hdr_font
        for r_idx, row_vals in enumerate(comp_df.itertuples(index=False), start=2):
            ws5.append(list(row_vals))
            for c_i in range(1, len(cols_s5) + 1):
                cell = ws5.cell(row=r_idx, column=c_i)
                cell.font = bold_font if r_idx == 2 else reg_font
                cell.border = cell_border
                if isinstance(cell.value, float):
                    cell.number_format = "#,##0.00"
        sheets_to_format.append(ws5)

    for ws in sheets_to_format:
        ws.freeze_panes = "A2" if ws != ws1 else "A5"
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                val_str = str(cell.value or "")
                if len(val_str) > max_len:
                    max_len = len(val_str)
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 34)

    wb.save(filepath)
    print(f"[EXCEL] Saved report: {filepath}")


# ==========================================
# 7. TELEGRAM & STATE HELPERS
# ==========================================
def send_telegram(msg: str):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("[TG SKIPPED - NO TOKEN]", msg)
        return
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TG_CHAT_ID, "text": msg, "parse_mode": "HTML"}, timeout=15)
    except Exception as e:
        print(f"[TG ERROR] {e}")


def load_paper_state(today_str: str) -> dict:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text())
            if data.get("date") == today_str:
                data.setdefault("sent_keys", [])
                return data
        except Exception:
            pass
    return {"date": today_str, "sent_keys": []}


def save_paper_state(state: dict):
    STATE_FILE.write_text(json.dumps(state, indent=2))


# ==========================================
# 8. MAIN ENTRYPOINT (DHANHQ LIVE / 1Y & 60D BACKTEST / TEST)
# ==========================================
def build_nifty_regime_df(inst_map: dict, days_back: int) -> pd.DataFrame:
    if not USE_NIFTY_REGIME or "NIFTY" not in inst_map:
        return pd.DataFrame()
    df_n = fetch_dhan_intraday_5m(inst_map["NIFTY"], days_back=days_back)
    if df_n.empty:
        return pd.DataFrame()
    df_n = prepare_symbol_df(df_n)
    df_n["nifty_bull"] = (df_n["close"] > df_n["vwap"]) | (df_n["st_dir"] == -1)
    df_n["nifty_bear"] = (df_n["close"] < df_n["vwap"]) | (df_n["st_dir"] == 1)
    return df_n[["datetime", "nifty_bull", "nifty_bear"]].sort_values("datetime").reset_index(drop=True)


def main():
    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    print(f"[{now_ist.strftime('%Y-%m-%d %H:%M:%S IST')}] Running DhanHQ Official Paper Trader (Mode={RUN_MODE})...")

    if not DHAN_ACCESS_TOKEN or not DHAN_CLIENT_ID:
        print("[ERROR] Missing DHAN_CLIENT_ID or DHAN_ACCESS_TOKEN in GitHub Secrets!")
        return

    inst_map = load_dhan_instrument_map(WATCHLIST)

    if RUN_MODE == "test":
        sample_df = fetch_dhan_intraday_5m(inst_map["NIFTY"], days_back=5)
        oc_sample = fetch_live_dhan_option_chain(inst_map["NIFTY"], "CE")
        send_telegram("\n".join([
            "🧪 <b>DhanHQ Official Paper Trader — TEST OK</b>",
            f"📡 <b>DhanHQ 5m Feed:</b> {'✅ Connected (' + str(len(sample_df)) + ' bars)' if not sample_df.empty else '❌ Token Expired'}",
            f"⛓ <b>Live Option Chain:</b> {'✅ Connected (ATM Strike: ' + str(oc_sample.get('ATM', {}).get('strike')) + ' @ ₹' + str(oc_sample.get('ATM', {}).get('ltp')) + ')' if oc_sample else '⚠️ Market Closed / Unavailable'}",
            f"📋 <b>Watchlist:</b> {len(inst_map)}/{len(WATCHLIST)} Official NSE Symbols Mapped",
            f"💰 <b>Capital Cap:</b> Strict Daily Mode ({DAILY_CAP_MODE}) @ ₹{CAPITAL_PER_TRADE:,.0f}",
        ]))
        return

    if RUN_MODE in ("backtest60d", "backtest1y"):
        days_req = 365 if RUN_MODE == "backtest1y" else 60
        tag_lbl  = "1Y" if RUN_MODE == "backtest1y" else "60D"
        nifty_reg = build_nifty_regime_df(inst_map, days_req)

        variants = ["BASELINE", "MICRO_FILTER_ONLY", "MICRO_TIGHT_SL"]
        raw_by_variant = {v: [] for v in variants}

       def _bt_worker(item):
            s_name, s_info = item
            time.sleep(0.25)
            try:
                df_s = fetch_dhan_intraday_5m(s_info, days_back=days_req)
                if df_s.empty:
                    if s_name in ("NIFTY", "RELIANCE"):
                        print(f"[DEBUG] {s_name}: 0 bars fetched from DhanHQ")
                    return {v: [] for v in variants}
                prep_df = prepare_symbol_df(df_s)
                if s_name == "NIFTY":
                    print(f"[DEBUG] NIFTY fetched {len(df_s)} bars, prepared {len(prep_df)} rows")
                if len(prep_df) < 40:
                    return {v: [] for v in variants}
                if nifty_reg is not None and not nifty_reg.empty and s_name != "NIFTY":
                    prep_df = pd.merge_asof(prep_df, nifty_reg[["datetime", "nifty_bull", "nifty_bear"]], on="datetime", direction="backward")
                else:
                    prep_df["nifty_bull"] = True
                    prep_df["nifty_bear"] = True

                res = {}
                for v in variants:
                    res[v] = run_symbol_simulation(
                        s_name, df_s, s_info, target_date=None, nifty_regime_df=nifty_reg, prepared_df=prep_df, micro_mode=v
                    )
                return res
            except Exception as e:
                print(f"[WORKER ERROR] {s_name}: {type(e).__name__}: {e}")
                return {v: [] for v in variants}

        done_cnt = 0
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(_bt_worker, kv) for kv in inst_map.items()]
            for fut in as_completed(futures):
                done_cnt += 1
                sym_res = fut.result()
                for v in variants:
                    raw_by_variant[v].extend(sym_res[v])
                if done_cnt % 25 == 0 or done_cnt == len(inst_map):
                    print(f"[PROGRESS {tag_lbl}] Simulated {done_cnt}/{len(inst_map)} symbols (Baseline raw: {len(raw_by_variant['BASELINE'])})...")

        capped_by_variant = {v: apply_strict_daily_cap(raw_by_variant[v], DAILY_CAP_MODE) for v in variants}
        comp_df = build_variant_comparison_csv(capped_by_variant, tag_lbl, today_str)

        # Pick best performing variant by Net P&L for the primary Excel tabs, while keeping Tab 5 as full comparison
        best_v = comp_df.sort_values("Net_PnL_Rs", ascending=False).iloc[0]["Variant"] if not comp_df.empty else "BASELINE"
        all_trades = capped_by_variant.get(best_v, capped_by_variant["BASELINE"])
        out_xlsx = REPORTS_DIR / f"Dhan_Backtest_{tag_lbl}_Options_PnL_{today_str}.xlsx"
        generate_styled_excel(
            all_trades,
            out_xlsx,
            f"DhanHQ {tag_lbl} Options Backtest — Best: {best_v} ({DAILY_CAP_MODE}) — {today_str}",
            comp_df=comp_df,
        )

        tg_lines = [
            f"📊 <b>DhanHQ {tag_lbl} Microstructure SL A/B/C Comparison ({DAILY_CAP_MODE})</b>",
        ]
        for _, r in comp_df.iterrows():
            tg_lines.append(
                f"• <b>{r['Variant']}:</b> {int(r['Total_Trades'])} trades | Win {r['Win_Rate_%']:.1f}% | SL Hit {r['SL_Hit_Rate_%']:.1f}% (Avg SL ₹{r['Avg_Loss_on_SL_Rs']:,.0f}) | Net <b>₹{r['Net_PnL_Rs']:,.0f}</b>"
            )
        tg_lines.append(f"📁 <b>CSV Saved:</b> <code>reports/Microstructure_SL_Comparison_{tag_lbl}_{today_str}.csv</code>")
        send_telegram("\n".join(tg_lines))
        return

    # LIVE PAPER TRADING MODE (Uses MICRO_TIGHT_SL once validated, or change micro_mode="BASELINE")
    if now_ist.weekday() >= 5:
        print("Weekend detected. Skipping live paper scan.")
        return

    state = load_paper_state(today_str)
    today_date = now_ist.date()
    nifty_reg_live = build_nifty_regime_df(inst_map, 5)
    todays_trades = []
    live_oc_cache = {}

    for sym, info in inst_map.items():
        df_s = fetch_dhan_intraday_5m(info, days_back=5)
        if df_s.empty:
            continue
        t_list = run_symbol_simulation(
            sym, df_s, info, target_date=today_date, live_oc_cache=live_oc_cache, nifty_regime_df=nifty_reg_live, micro_mode="MICRO_TIGHT_SL"
        )
        todays_trades.extend(t_list)
        time.sleep(0.22)

    todays_trades = apply_strict_daily_cap(todays_trades, DAILY_CAP_MODE)

    for tr in todays_trades:
        key = f"{today_str}_{tr['Symbol']}_{tr['Side']}_{tr['Entry_Time']}_{tr['Exit_Time']}"
        if key not in state["sent_keys"]:
            state["sent_keys"].append(key)
            icon = "🟢" if tr["Net_PnL_Rs"] > 0 else "🔴"
            send_telegram("\n".join([
                f"{icon} <b>DHAN PAPER TRADE CLOSED — {tr['Symbol']} {tr['Side']}</b> [{tr['Setup']} | {tr['Variant']}]",
                f"🎯 <b>Strike:</b> {tr['Rec_Strike']} {tr['Strike_Price']} | <b>Qty:</b> {tr['Qty']} (Lot: {tr['Lot_Size']})",
                f"⏱ <b>Time:</b> {tr['Entry_Time']} → {tr['Exit_Time']} ({tr['Exit_Reason']})",
                f"💵 <b>Option:</b> ₹{tr['Opt_Entry']} → ₹{tr['Opt_Exit']} | <b>Charges:</b> ₹{tr['Total_Cost_Rs']}",
                f"💰 <b>Net P&L:</b> ₹{tr['Net_PnL_Rs']:+,.2f} ({tr['Net_ROI_%']:+.1f}%)",
            ]))

    daily_xlsx = REPORTS_DIR / f"Dhan_Paper_PnL_{today_str}.xlsx"
    generate_styled_excel(todays_trades, daily_xlsx, f"DhanHQ Daily Paper Trading Options P&L ({DAILY_CAP_MODE}) — {today_str}")
    save_paper_state(state)
    print(f"[DHAN LIVE PAPER] Completed. Today's closed paper trades: {len(todays_trades)}")


if __name__ == "__main__":
    main()
