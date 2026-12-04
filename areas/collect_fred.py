"""FRED-only collector via curl subprocess (FRED blocks python-requests TLS)."""
import datetime as dt
import json, subprocess, time
from pathlib import Path

OUT = Path("/home/hermes/projects/international-markets-daily/outputs/2026-10-29/market-observations.json")
REPORT_DATE = "2026-10-29"
PRIOR_MONTH = "2026-09-29"
SERIES = ["DGS3MO", "DGS2", "DGS5", "DGS10", "DGS30", "T10Y2Y",
          "BAMLC0A0CM", "BAMLH0A0HYM2", "DEXUSEU", "DEXJPUS"]

def fetch(series):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
    p = subprocess.run(["curl", "-s", "--max-time", "50", "-A", "Mozilla/5.0", url],
                       capture_output=True, text=True, timeout=60)
    if p.returncode or not p.stdout.startswith("observation_date"):
        raise RuntimeError(f"curl exit={p.returncode} stderr={p.stderr[:120]} out={p.stdout[:120]}")
    obs = {}
    for ln in p.stdout.strip().splitlines()[1:]:
        parts = ln.split(",")
        if len(parts) >= 2 and parts[1] not in ("", "."):
            try:
                obs[parts[0]] = float(parts[1])
            except ValueError:
                pass
    def at(day):
        c = sorted((d, v) for d, v in obs.items() if d <= day)
        return ({"obs_date": c[-1][0], "value": c[-1][1]} if c else {"obs_date": None, "value": None})
    return {"series": series, "source": url,
            "report": at(REPORT_DATE), "prior_month": at(PRIOR_MONTH)}

base = json.loads(OUT.read_text(encoding="utf-8"))
base["retrieved_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
for s in SERIES:
    for attempt in (1, 2, 3):
        try:
            base["fred"][s] = fetch(s)
            base["errors"].pop(s, None)
            print(s, "OK", base["fred"][s]["report"], flush=True)
            break
        except Exception as e:
            print(s, f"attempt{attempt} FAIL", str(e)[:150], flush=True)
            time.sleep(5 * attempt)
    else:
        base["errors"][s] = "failed after retries"
    OUT.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
    time.sleep(2)
print("done")
