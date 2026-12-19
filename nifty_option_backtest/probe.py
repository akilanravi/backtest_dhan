"""Print what Dhan really answers for several forms of the option-history request. Read only."""
import json
import time

import requests

import dhan_data as dd

BASE = {"exchangeSegment": "NSE_FNO", "interval": "1", "securityId": 13, "instrument": "OPTIDX", "expiryFlag": "WEEK",
        "expiryCode": 1, "strike": "ATM", "drvOptionType": "CALL",
        "requiredData": ["open", "high", "low", "close", "volume", "strike", "spot"], "fromDate": "2026-11-09", "toDate": "2026-11-20"}
CASES = {"base": {}, "code 0": {"expiryCode": 0}, "code 2": {"expiryCode": 2}, "month": {"expiryFlag": "MONTH"},
         "with iv,oi": {"requiredData": ["open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot"]},
         "oi no iv": {"requiredData": dd.COLS}, "interval int": {"interval": 1}, "5 min": {"interval": "5"},
         "id text": {"securityId": "13"}, "segment IDX_I": {"exchangeSegment": "IDX_I"},
         "Aug 2025": {"fromDate": "2025-08-01", "toDate": "2025-08-28"}, "Mar 2022": {"fromDate": "2022-03-01", "toDate": "2022-03-28"},
         "ATM+10": {"strike": "ATM+10"}, "ATM-10 put": {"strike": "ATM-10", "drvOptionType": "PUT"}}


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
