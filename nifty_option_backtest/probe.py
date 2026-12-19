"""Print what Dhan really answers for several forms of the option-history request. Read only."""
import json
import time

import requests

import dhan_data as dd

BASE = {"exchangeSegment": "NSE_FNO", "interval": "1", "securityId": 13, "instrument": "OPTIDX", "expiryFlag": "WEEK",
        "expiryCode": 1, "strike": "ATM", "drvOptionType": "CALL",
        "requiredData": ["open", "high", "low", "close", "volume", "strike", "spot"], "fromDate": "2026-11-09", "toDate": "2026-11-20"}
def day(a, b=None, **k):
    return {"fromDate": a, "toDate": b or a, **k}


CASES = {"one day": day("2026-12-16"), "two days": day("2026-12-16", "2026-12-17"), "three days": day("2026-12-15", "2026-12-17"),
         "put two days": day("2025-08-05", "2025-08-06", drvOptionType="PUT", strike="ATM-4")}


def shape(x):
    if isinstance(x, dict):
        return {k: shape(v) for k, v in x.items()}
    if isinstance(x, list):
        return f"list[{len(x)}] first={x[:2]} last={x[-1:]}"
    return x


def main():
    r = requests.get("https://api.dhan.co/v2/profile", headers=dd.headers(), timeout=30)
    p = r.json() if r.ok else {}
    print("PROFILE", r.status_code, {k: p.get(k) for k in ("tokenValidity", "dataPlan", "dataValidity")})
    for name, change in CASES.items():
        r = requests.post(dd.API + "rollingoption", json={**BASE, **change}, headers=dd.headers(), timeout=90)
        try:
            body = json.dumps(shape(r.json()))
            got = (r.json().get("data") or {}).get("ce" if {**BASE, **change}["drvOptionType"] == "CALL" else "pe") or {}
            days = dd.pd.to_datetime(got.get("timestamp") or [], unit="s", utc=True).tz_convert("Asia/Kolkata")
            print(name, "candles by date:", dd.pd.Series(days.strftime("%Y-%m-%d")).value_counts().to_dict())
        except ValueError:
            body = r.text
        print(f"CASE {name}: HTTP {r.status_code} {body[:900]}", flush=True)
        time.sleep(.5)


if __name__ == "__main__":
    main()
