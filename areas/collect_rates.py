"""Collect the official U.S. Treasury curve for the Report Date and one month prior.

Usage: collect_rates.py --date YYYY-MM-DD [--outdir DIR]

Primary source is the U.S. Treasury daily par-yield CSV (authoritative, no key).
FRED credit series are attempted once and recorded as unavailable if the host
refuses; nothing is interpolated or invented.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edition as E  # noqa: E402

TREASURY = ('https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
            'daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve'
            '&field_tdr_date_value={year}&page&_format=csv')
TENORS = {'3M': '3 Mo', '2Y': '2 Yr', '5Y': '5 Yr', '10Y': '10 Yr', '30Y': '30 Yr'}
FRED_CREDIT = {'IG': 'BAMLC0A0CM', 'HY': 'BAMLH0A0HYM2'}


def fetch_year(year: int) -> tuple[str, bytes]:
    url = TREASURY.format(year=year)
    request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; market-report/2.0)'})
    with urllib.request.urlopen(request, timeout=60) as response:
        return url, response.read()


def parse_csv(raw: bytes) -> dict[str, dict[str, float]]:
    rows: dict[str, dict[str, float]] = {}
    for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        stamp = row.get('Date', '').strip()
        try:
            day = dt.datetime.strptime(stamp, '%m/%d/%Y').date()
        except ValueError:
            continue
        values = {}
        for label, column in TENORS.items():
            cell = (row.get(column) or '').strip()
            if cell:
                values[label] = float(cell)
        if len(values) == len(TENORS):
            rows[day.isoformat()] = values
    return rows


def prior_month_row(rows: dict, target: dt.date, window: int = 12) -> tuple[str, dict]:
    """The curve row closest to the requested prior-month date (25-35 days out)."""
    eligible = sorted(d for d in rows if d <= target.isoformat())
    if not eligible:
        raise RuntimeError(f'no curve row on or before {target}')
    return eligible[-1], rows[eligible[-1]]


def try_credit() -> dict:
    for label, series in FRED_CREDIT.items():
        url = f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}'
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(request, timeout=25) as response:
                text = response.read().decode('utf-8', 'replace')
            line = [ln for ln in text.strip().splitlines() if ln and not ln.startswith('observation_date')][-1]
            stamp, value = line.split(',')[:2]
            return {'available': True, 'series': series, 'label': label,
                    'date': stamp, 'value': float(value), 'source': url}
        except Exception as exc:  # noqa: BLE001 - recorded, never replaced
            last = f'{label}: {type(exc).__name__}: {exc}'
    return {'available': False, 'reason': last,
            'note': 'FRED refused the request; credit spread levels are not asserted in the edition.'}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--date', required=True)
    ap.add_argument('--outdir', type=Path)
    args = ap.parse_args(argv)
    report = E.parse_report_date(args.date)
    outdir = args.outdir or Path('/home/hermes/projects/international-markets-daily/outputs') / report.isoformat()
    outdir.mkdir(parents=True, exist_ok=True)

    prior = E.prior_month(report)
    years = sorted({report.year, prior.year})
    rows, sources, digest = {}, [], hashlib.sha256()
    for year in years:
        url, raw = fetch_year(year)
        digest.update(raw)
        sources.append({'url': url, 'retrieved_utc': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')})
        rows.update(parse_csv(raw))

    if report.isoformat() not in rows:
        print(f'MISSING: no Treasury curve row for {report}', file=sys.stderr)
        return 1
    prior_day, prior_values = prior_month_row(rows, prior)
    report_values = rows[report.isoformat()]
    gap = (dt.date.fromisoformat(report.isoformat()) - dt.date.fromisoformat(prior_day)).days
    if not 25 <= gap <= 35:
        print(f'MISSING: prior curve row {prior_day} is {gap} days out (need 25-35)', file=sys.stderr)
        return 1

    payload = {
        'report_date': report.isoformat(),
        'retrieved_utc': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
        'source': sources,
        'csv_sha256': digest.hexdigest(),
        'curve': {
            'report': {'date': report.isoformat(), 'values': report_values},
            'prior_month': {'date': prior_day, 'values': prior_values,
                            'requested': prior.isoformat(), 'gap_days': gap},
        },
        'spread_10y_2y_bp': {
            'report': round((report_values['10Y'] - report_values['2Y']) * 100, 1),
            'prior_month': round((prior_values['10Y'] - prior_values['2Y']) * 100, 1),
        },
        'credit': try_credit(),
    }
    path = outdir / 'rates-observations.json'
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
    print(path)
    print('curve', report.isoformat(), report_values, '| prior', prior_day, prior_values)
    print('credit available:', payload['credit'].get('available'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
