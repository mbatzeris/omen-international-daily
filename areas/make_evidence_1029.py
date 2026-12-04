"""Assemble research-evidence.json for Report Date 2026-10-29 from verified observations."""
import json
from pathlib import Path

OUTDIR = Path("/home/hermes/projects/international-markets-daily/outputs/2026-10-29")
obs = json.loads((OUTDIR / "market-observations.json").read_text(encoding="utf-8"))
sec = json.loads((OUTDIR / "sector-week.json").read_text(encoding="utf-8"))
y = obs["yahoo"]

def px(s):
    return y[s]["report"]["close"], y[s].get("daily_pct"), y[s].get("ytd_pct"), y[s]["year_end"]["close"]

notes = []
notes.append("REPORT DATE 2026-10-29 (Thursday; US close + European close Oct 29; not a Friday, no weekly columns in close tables).")
notes.append("CLOSE VERIFICATION (Yahoo Finance chart API 1d bars, bar_date == 2026-10-29 for every symbol; retrieved 2026-11-02):")
for s in ["^GSPC", "^IXIC", "^DJI", "^GDAXI", "^FCHI", "^FTSE", "^STOXX50E", "^STOXX",
          "BZ=F", "CL=F", "GC=F", "SI=F", "DX-Y.NYB", "EURUSD=X", "JPY=X"]:
    c, d, ytd, ye = px(s)
    notes.append(f"  {s} {y[s]['name']}: close {c:.4f} on bar {y[s]['report']['bar_date']}, daily {d:+.2f}%, YTD {ytd:+.2f}% off YE {ye:.2f} ({y[s]['year_end']['bar_date']}).")
notes.append("US INDEX WEEK BARS (Mon-Thu): SPX " + ", ".join(f"{b['date']} {b['close']:.2f}" for b in y["^GSPC"]["week_bars"]))
notes.append("EURO STOXX 50 WEEK BARS (Mon-Thu): " + ", ".join(f"{b['date']} {b['close']:.2f}" for b in y["^STOXX50E"]["week_bars"]))
notes.append("YAHOO YIELD CLOSES Oct 29: TNX %.3f (%.2f%% d), FVX %.3f, TYX %.3f, IRX %.3f."
             % (y["^TNX"]["report"]["close"], y["^TNX"].get("daily_pct") or 0,
                y["^FVX"]["report"]["close"], y["^TYX"]["report"]["close"], y["^IRX"]["report"]["close"]))
notes.append("US SECTOR WTD (Fri 10-23 adj-close base -> Thu 10-29, SPDR price-return proxies, Yahoo adj closes): " +
             ", ".join(f"{s} {sec['symbols'][s]['wtd_pct']:+.2f}%" for s in
                       ["XLE", "XLB", "XLI", "XLY", "XLP", "XLV", "XLF", "XLK", "XLC", "XLU", "XLRE"]))
notes.append("EU SECTOR WTD (Fri 10-23 -> Thu 10-29, iShares STOXX 600 sector UCITS ETF .DE price-return proxies): " +
             "Technology EXV3.DE %+.2f%%, Banks EXV1.DE %+.2f%%, Insurance EXH5.DE %+.2f%%, Industrials EXH4.DE %+.2f%%, "
             "Health Care EXV4.DE %+.2f%%, Utilities EXH9.DE %+.2f%%, Energy EXH1.DE %+.2f%%, Basic Resources EXV6.DE %+.2f%%, "
             "Retail EXH8.DE %+.2f%%, Travel & Leisure EXV9.DE %+.2f%%."
             % tuple(sec["symbols"][s]["wtd_pct"] for s in
                     ["EXV3.DE", "EXV1.DE", "EXH5.DE", "EXH4.DE", "EXV4.DE", "EXH9.DE",
                      "EXH1.DE", "EXV6.DE", "EXH8.DE", "EXV9.DE"]))
notes.append("FRED OBSERVATIONS (verified via fred.stlouisfed.org CSV 2026-11-02; raw re-archive pending, values: "
             "DGS3MO 4.18, DGS2 4.61, DGS5 4.78, DGS10 4.98, DGS30 5.32, T10Y2Y 0.37, IG OAS BAMLC0A0CM 0.89, "
             "HY BAMLH0A0HYM2 3.26 — all obs_date 2026-10-29; prior-month 2026-09-29 values to be archived with raw. "
             "DEXUSEU/DEXJPUS last published 2026-10-23 (1.1199 / 156.87); FX closes use Yahoo Oct 29 (EUR/USD 1.1156, USD/JPY 157.83).")
notes.append("US NARRATIVE (Oct 29): Alphabet -13% worst day since 2004 IPO on revenue miss + AI-capex fears (~$500B cap wiped), "
             "Microsoft up on Azure; S&P -0.30% to 7720.39, Nasdaq -1.38% to 26184.72, Dow -0.25% (~52342.56); "
             "breadth POSITIVE underneath (NYSE 1914 adv/782 dec, Nasdaq 2481/2316 — WSJ Markets Diary); "
             "consolidated volume ~17.79B shares (+3.3% d/d, +4.2% vs 18-session avg). "
             "Only 3 of 11 sectors fell on the day (Comm Svcs worst); WTD Comm Svcs -4.08% worst, Industrials +3.35% best.")
notes.append("US INSIGHTS: (1) Earnings: Alphabet GOOGL -12-13%, JPM cut PT $425->$375 (kept OW), MS also cut; AMZN Q3 due after close Oct 29 "
             "(guide $197-202B, AWS margin ~37.3% consensus). (2) Econ catalyst: Q3 GDP advance +3.4% ann. (BEA, vs ~3.2% cons, Q2 +2.2%); "
             "Sept PCE due Fri Oct 30 (markets awaiting); jobless claims 194k (prev 195k rev, exp ~198k). (3) Analyst/credit: JPM/MS GOOGL cuts; "
             "HY OAS 3.26% widening into month-end risk-off (Nuveen/CCLA). (4) Policy: FOMC Oct 27-28 HELD 3.75-4.00% (IORB 3.90% eff Oct 29), "
             "first hold of Warsh chairmanship, 2 dissents; NO dot plot (SEP only Mar/Jun/Sep/Dec).")
notes.append("EUROPE (Oct 29): STOXX 600 649.11 +0.77% (7-wk high); DAX 26039.68 +1.31%, CAC 7970.00 +1.05%, FTSE 10722.10 +0.26%, "
             "SX5E 6207.07 +0.64%. Drivers: ECB hold + earnings beats (Shell record high, TotalEnergies Q3 profit doubled to $9.1B, Airbus +2.3%, "
             "Aixtron +8.5%, Renault ~+7%) vs US AI gloom; chemicals +~1%, oil&gas +~0.9% led, banks -0.2% lagged (BBVA -2.6%, VW -1.7% early on losses). "
             "EUR/USD ~1.11-1.115 (Yahoo 1.1156; intraday low 1.1105, 17-mo low); ECB held deposit 2.50%/refi 2.65% with Dec-hike bias; "
             "Fed 3.75-4.00% hold — parallel caution, markets price >77% Fed to 4.25% and >80% ECB to 2.75% in Dec.")
notes.append("EU INSIGHTS: (1) Earnings: VW 9M (sharp op losses, ~EUR315B sales guide), STMicro Q3 pre-open, Carlsberg Q3 rev +5% (FY op-profit 4-6% kept). "
             "(2) Upcoming Oct 30: Eurozone flash Q3 GDP (cons 0.1% q/q), Italy Q3 GDP, EZ Sep unemployment (cons 6.4%), Germany Oct prelim CPI (cons 3.3% y/y). "
             "(3) Analyst/credit: Fitch cut France outlook to negative (debt dynamics; OAT spreads the Fass for ECB caution). "
             "(4) Policy: ECB hold + Dec-hike bias; Lagarde to step down Feb 7 2027; UK Budget no surprises.")
notes.append("COMMODITIES/FX (Oct 29): WTI $102.00 (-0.76%), Brent $114.88 (-0.38%, settled -$0.44); Gold $4031.40 (-0.50%); "
             "Silver $52.19 (-2.37%, ~6-mo closing low); DXY 102.04 (-0.15%); EUR/USD 1.1156 (+0.23%); USD/JPY 157.83 (-0.10%). "
             "Narrative: oil eased on diplomacy hopes offsetting supply risk; gold/silver punished by higher long-end yields + firm dollar; "
             "euro soft on ECB-Fed parallel-hold divergence pricing.")
notes.append("TREASURY/CREDIT (Oct 29): 10Y fell ~7bp to 4.98-4.99% post-FOMC hold; 2Y 4.61%; 30Y 5.32%; 10Y-2Y ~37-38bp, flatter as long end rallied. "
             "IG OAS 0.89% / HY 3.26% — widening from tight levels into month-end risk-off (orderly, not stress). No FOMC dot plot this meeting.")
notes.append("ECON TABLE (released through Oct 29): US Q3 GDP advance +3.4% ann. (prev Q2 +2.2%; cons ~3.2%; src BEA); "
             "US initial claims wk end Oct 24: 194k (prev 195k rev; cons ~198k; src DOL); FOMC hold 3.75-4.00% Oct 28 (src Fed); "
             "ECB hold deposit 2.50% Oct 29 (src ECB). Upcoming: Sept PCE Oct 30, NFP, EZ flash GDP/CPI Oct 30.")
notes.append("THEME CANDIDATE: AI monetization stress test — $1T+ global AI investment in 2026 (Goldman Sachs); hyperscaler capex crossed above cash flow (Q3-26); "
             "cap-weighted indices fell on Alphabet while breadth stayed positive and Europe rose on earnings — market repricing capex-to-cash conversion, not GDP. "
             "Watch megacap prints (AI revenue vs capex), chip orders (SOX proxy), power/memory bottlenecks. Position for earnings dispersion, not index direction.")

packet = {
    "report_date": "2026-10-29",
    "status": "verified_close",
    "research_notes": "\n".join(notes),
    "sources": [
        {"url": "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?range=2y&interval=1d",
         "retrieved_utc": "2026-11-02T12:40:00Z"},
        {"url": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10",
         "retrieved_utc": "2026-11-02T12:30:00Z"},
        {"url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm",
         "retrieved_utc": "2026-11-02T13:00:00Z"},
        {"url": "https://www.bea.gov/news/2026/gdp-advance-estimate-3rd-quarter-2026",
         "retrieved_utc": "2026-11-02T13:00:00Z"},
        {"url": "https://www.globalbankingandfinance.com/european-shares-inch-up-ahead-ecb-earnings-remain-focus/",
         "retrieved_utc": "2026-11-02T13:00:00Z"},
        {"url": "https://www.cnbc.com/2026/10/29/alphabet-google-microsoft-msft-shares-today-earnings.html",
         "retrieved_utc": "2026-11-02T13:00:00Z"},
    ],
}
(OUTDIR / "research-evidence.json").write_text(json.dumps(packet, ensure_ascii=False, indent=1), encoding="utf-8")
print("wrote research-evidence.json", len("\n".join(notes)), "chars")
