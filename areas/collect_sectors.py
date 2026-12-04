"""Fetch WTD bases (Fri 2026-10-23) + week closes for sector proxies via Yahoo (requests works for Yahoo)."""
import datetime as dt
import json
from pathlib import Path
from urllib.parse import quote
import requests

OUT = Path("/home/hermes/projects/international-markets-daily/outputs/2026-10-29/sector-week.json")
US = ["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
EU = ["EXV1", "EXV3", "EXH5", "EXH4", "EXV4", "EXH9", "EXH1", "EXV6", "EXH8", "EXV9"]

def fetch(symbol):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe="") + "?range=3mo&interval=1d"
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; market-report-research/1.0)"}, timeout=30)
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    adj = res["indicators"].get("adjclose", [{}])[0].get("adjclose")
    out = {"name": res["meta"].get("longName") or res["meta"].get("shortName"),
           "currency": res["meta"].get("currency"), "url": url, "bars": {}}
    for t, c, a in zip(res["timestamp"], q["close"],
                       adj if adj else [None] * len(q["close"])):
        if c is None:
            continue
        d = dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat()
        out["bars"][d] = {"close": round(float(c), 4),
                          "adj": round(float(a), 4) if a else None}
    return out

data = {"retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "symbols": {}}
for s in US + EU:
    try:
        data["symbols"][s] = fetch(s)
        b = data["symbols"][s]["bars"]
        base = b.get("2026-10-23", {}).get("adj") or b.get("2026-10-23", {}).get("close")
        last = b.get("2026-10-29", {}).get("adj") or b.get("2026-10-29", {}).get("close")
        wtd = round((last / base - 1) * 100, 2) if base and last else None
        print(s, "|", data["symbols"][s]["name"], "| 10-23:", base, "| 10-29:", last, "| WTD:", wtd, flush=True)
        data["symbols"][s]["wtd_pct"] = wtd
    except Exception as e:
        print(s, "FAIL", str(e)[:120], flush=True)
        data["symbols"][s] = {"error": str(e)[:200]}
OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
print("wrote", OUT)
