"""FRED + Yahoo full collector for the 2026-10-29 edition.
Yahoo chart API for closes; FRED CSV (no key) for DGS/T10Y2Y/credit/FX.
Writes outputs/2026-10-29/market-observations.json with raw payloads, URLs, UTC times.
Fail-closed: required symbols / FRED series missing -> nonzero exit.
"""
import datetime as dt
import json, sys
from pathlib import Path
from urllib.parse import quote
import requests

OUT = Path("/home/hermes/projects/international-markets-daily/outputs/2026-10-29/market-observations.json")
REPORT_DATE = "2026-10-29"
PRIOR_MONTH = "2026-09-29"
YE = "2025-12-31"

YAHOO_SYMBOLS = {
    "^GSPC": "S&P 500", "^IXIC": "Nasdaq Composite", "^DJI": "Dow Jones",
    "^GDAXI": "DAX", "^FCHI": "CAC 40", "^FTSE": "FTSE 100",
    "^STOXX50E": "Euro STOXX 50", "^STOXX": "STOXX 600",
    "BZ=F": "Brent futures", "CL=F": "WTI futures",
    "GC=F": "Gold futures", "SI=F": "Silver futures",
    "DX-Y.NYB": "Dollar index", "EURUSD=X": "EUR/USD", "JPY=X": "USD/JPY",
    "^TNX": "US 10Y yield (Yahoo)", "^FVX": "US 5Y (Yahoo)", "^TYX": "US 30Y (Yahoo)", "^IRX": "US 3M (Yahoo)",
    "XLB": "Materials", "XLC": "Communication", "XLE": "Energy", "XLF": "Financials",
    "XLI": "Industrials", "XLK": "Technology", "XLP": "Staples", "XLRE": "Real Estate",
    "XLU": "Utilities", "XLV": "Health Care", "XLY": "Discr.",
}
FRED_SERIES = ["DGS3MO", "DGS2", "DGS5", "DGS10", "DGS30", "T10Y2Y",
               "BAMLC0A0CM", "BAMLH0A0HYM2", "DEXUSEU", "DEXJPUS"]

def yahoo(symbol):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe="") + "?range=2y&interval=1d"
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; market-report-research/1.0)"}, timeout=30)
    r.raise_for_status()
    raw = r.json()
    res = raw["chart"]["result"][0]
    closes, ts = res["indicators"]["quote"][0]["close"], res["timestamp"]
    bars = []
    for t, v in zip(ts, closes):
        if v is None:
            continue
        d = dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat()
        # Yahoo daily bars carry exchange date; keep last bar per date
        bars.append((d, float(v), dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()))
    by_date = {}
    for d, v, t in bars:
        by_date[d] = (v, t)
    def at(day):
        cands = [(d, by_date[d]) for d in sorted(by_date) if d <= day]
        if not cands:
            return None, None, None
        return cands[-1][0], cands[-1][1][0], cands[-1][1][1]
    out = {"symbol": symbol, "name": YAHOO_SYMBOLS[symbol], "source": url,
           "exchange_timezone": res["meta"].get("exchangeTimezoneName")}
    for label, day in (("report", REPORT_DATE), ("prior_day", "2026-10-28"),
                       ("prior_month", PRIOR_MONTH), ("year_end", YE)):
        d, v, t = at(day)
        out[label] = {"bar_date": d, "close": v, "bar_time_utc": t}
    if out["report"]["close"] and out["prior_day"]["close"]:
        out["daily_pct"] = round((out["report"]["close"] / out["prior_day"]["close"] - 1) * 100, 2)
    if out["report"]["close"] and out["year_end"]["close"]:
        out["ytd_pct"] = round((out["report"]["close"] / out["year_end"]["close"] - 1) * 100, 2)
    # week-to-date closes Mon 2026-10-26 .. Thu 2026-10-29
    week = []
    for d in ["2026-10-26", "2026-10-27", "2026-10-28", "2026-10-29"]:
        bd, v, t = at(d)
        week.append({"date": d, "bar_date": bd, "close": v})
    out["week_bars"] = week
    return out

def fred(series):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    lines = r.text.strip().splitlines()
    obs = {}
    for ln in lines[1:]:
        parts = ln.split(",")
        if len(parts) >= 2 and parts[1] not in ("", "."):
            try:
                obs[parts[0]] = float(parts[1])
            except ValueError:
                pass
    def at(day):
        cands = [(d, v) for d, v in obs.items() if d <= day]
        if not cands:
            return None, None
        cands.sort()
        return cands[-1]
    rd, rv = at(REPORT_DATE)
    md, mv = at(PRIOR_MONTH)
    return {"series": series, "source": url,
            "report": {"obs_date": rd, "value": rv},
            "prior_month": {"obs_date": md, "value": mv}}

def main():
    run = {"retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
           "report_date": REPORT_DATE, "yahoo": {}, "fred": {}, "errors": {}}
    for sym in YAHOO_SYMBOLS:
        try:
            run["yahoo"][sym] = yahoo(sym)
            print(sym, "OK", run["yahoo"][sym]["report"], file=sys.stderr)
        except Exception as e:
            run["errors"][sym] = f"{type(e).__name__}: {e}"
            print(sym, "FAIL", e, file=sys.stderr)
    for s in FRED_SERIES:
        try:
            run["fred"][s] = fred(s)
            print(s, "OK", run["fred"][s]["report"], file=sys.stderr)
        except Exception as e:
            run["errors"][s] = f"{type(e).__name__}: {e}"
            print(s, "FAIL", e, file=sys.stderr)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    print(str(OUT))
    required_y = ["^GSPC", "^IXIC", "^DJI", "^GDAXI", "^FCHI", "^FTSE",
                  "^STOXX50E", "BZ=F", "CL=F", "GC=F", "EURUSD=X", "DX-Y.NYB"]
    missing = [x for x in required_y
               if x not in run["yahoo"] or not run["yahoo"][x]["report"]["close"]
               or run["yahoo"][x]["report"]["bar_date"] != REPORT_DATE]
    required_f = ["DGS3MO", "DGS2", "DGS5", "DGS10", "DGS30", "T10Y2Y", "BAMLC0A0CM", "BAMLH0A0HYM2"]
    missing += [x for x in required_f
                if x not in run["fred"] or not run["fred"][x]["report"]["value"]
                or run["fred"][x]["report"]["obs_date"] != REPORT_DATE]
    if missing:
        print("MISSING/UNVERIFIED: " + ", ".join(missing), file=sys.stderr)
        raise SystemExit(1)

if __name__ == "__main__":
    main()
