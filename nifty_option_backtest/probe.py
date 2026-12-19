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


CASES = {"same day": day("2026-11-10"), "next day": day("2026-11-10", "2026-11-11"),
         "all fields": day("2026-11-10", requiredData=["open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot"]),
         "text ids": day("2026-11-10", securityId="13", expiryCode="1"), "expiry-day put": day("2026-11-10", drvOptionType="PUT"),
         "ATM-10": day("2026-11-10", strike="ATM-10"), "ATM+10": day("2026-11-10", strike="ATM+10"),
         "latest": day("2026-12-18"), "holiday": day("2026-11-08"), "2025": day("2025-08-05"), "2024": day("2024-06-04"),
         "2023": day("2023-08-03"), "Jan 2022": day("2022-01-06"), "Dec 2021": day("2021-12-23")}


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
        except ValueError:
            body = r.text
        print(f"CASE {name}: HTTP {r.status_code} {body[:900]}", flush=True)
        time.sleep(.5)


if __name__ == "__main__":
    main()
