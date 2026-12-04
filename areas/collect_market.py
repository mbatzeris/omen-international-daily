"""Collect verified market observations for one Report Date (yfinance handler).

Usage: collect_market.py --date YYYY-MM-DD [--outdir DIR]

Thin CLI over ``data_handler.MarketData``: the product catalogue lives in
``products.py``, the pricing/volume maths in ``data_handler.py``. Writes
<outdir>/market-observations.json with raw closes, per-symbol source URL,
retrieval time, daily/week-to-date/YTD changes, the week series, the baseline
dates used and the consolidated volume profile.

Fails closed (exit 1) if any required instrument lacks a bar dated exactly on
the Report Date — a stale or missing bar is never silently carried forward.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edition as E  # noqa: E402
import products as P  # noqa: E402
from data_handler import MarketData  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--date', required=True)
    ap.add_argument('--outdir', type=Path)
    args = ap.parse_args(argv)
    report = E.parse_report_date(args.date)
    outdir = args.outdir or Path('/home/hermes/projects/international-markets-daily/outputs') / report.isoformat()
    outdir.mkdir(parents=True, exist_ok=True)

    payload = MarketData().observations(report)

    for symbol in P.REQUIRED:
        row = next((g[symbol] for g in (payload[grp] for grp in P.GROUPS) if symbol in g), None)
        if row:
            print(f'{symbol:10s} {row["report"]["close"]:>14} daily {row["daily_pct"]}', flush=True)
        else:
            print(f'{symbol:10s} FAIL {payload["errors"].get(symbol)}', file=sys.stderr, flush=True)
    for venue, profile in payload.get('volumes', {}).items():
        if profile.get('available'):
            print(f'{venue:10s} volume {profile["volume"]:,} vs 20d avg {profile["average_20d"]:,} '
                  f'({profile["vs_average_pct"]:+.1f}%)', flush=True)

    path = outdir / 'market-observations.json'
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
    print(path)
    if payload['errors']:
        print('INCOMPLETE: ' + ', '.join(sorted(payload['errors'])), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
