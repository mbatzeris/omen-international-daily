"""Fill the approved YTD baselines from Yahoo Finance prior-year-end closes.

The JSON file is the only source the edition reads (approved_ytd). This script
computes each missing base as the exact year-end session close per the symbol's
exchange calendar, records the true date and marks it verified. It never
invents a value: a symbol without an exact year-end bar is reported and left
untouched.

Usage: .venv-daily/bin/python -B areas/ytd_bases.py [--dry]
"""
from __future__ import annotations

import argparse
import json
import tempfile
from datetime import date, timedelta
from pathlib import Path

import daily_market as market
from make_daily import CASH_CAL, YTD_FILE, YTD_NAMES

ROOT = Path(__file__).resolve().parents[1]


def year_end_close(symbol: str, target: str) -> tuple[float, str] | None:
    import yfinance as yf
    day = date.fromisoformat(target)
    start = day - timedelta(days=10)
    end = day + timedelta(days=1)
    bars = yf.Ticker(symbol).history(start=str(start), end=str(end), interval='1d',
                                     auto_adjust=False, repair=False, actions=False)
    match = [(stamp, row) for stamp, row in bars.iterrows() if stamp.date() == day]
    if len(match) != 1:
        return None
    return float(match[0][1]['Close']), target


def today_close(symbol: str) -> float | None:
    import yfinance as yf
    bars = yf.Ticker(symbol).history(period='5d', interval='1d', auto_adjust=False,
                                     repair=False, actions=False)
    return float(bars['Close'].iloc[-1]) if len(bars) else None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry', action='store_true', help='report without writing')
    opts = parser.parse_args(argv)
    issue = date.today()
    bases = json.loads(YTD_FILE.read_text(encoding='utf-8'))
    changed, skipped = 0, []
    for symbol, name in YTD_NAMES.items():
        entry = bases.get(name) or {}
        if entry.get('verified') is True and entry.get('base') is not None:
            continue
        target = market.year_end(CASH_CAL[symbol], issue.isoformat())
        target_iso = target if isinstance(target, str) else target.isoformat()
        if symbol == '^VIX':
            from daily_data_pull import fetch_cboe_vix
            rows = fetch_cboe_vix({target_iso})
            found = (rows[target_iso]['close'], target_iso) if target_iso in rows else None
        else:
            found = year_end_close(symbol, target)
        if found is None:
            skipped.append(f'{name}: δεν υπάρχει bar για {target}')
            continue
        close, stamp = found
        current = today_close(symbol)
        ytd = f'{(current / close - 1) * 100:+.2f}%' if current else '—'
        print(f'{name}: base {close:.2f} ({stamp}) -> YTD {ytd}')
        if not opts.dry:
            bases[name] = {'date': stamp, 'base': close,
                           'source': 'Yahoo Finance EOD (ytd_bases.py)', 'verified': True}
            changed += 1
    if not opts.dry and changed:
        with tempfile.NamedTemporaryFile('w', dir=YTD_FILE.parent, delete=False, encoding='utf-8') as stage:
            json.dump(bases, stage, ensure_ascii=False, indent=2)
            stage.write('\n')
            staged = Path(stage.name)
        staged.replace(YTD_FILE)
    print(f"{'DRY: ' if opts.dry else ''}{changed} βάσεις {'θα γραφτούν' if opts.dry else 'γράφτηκαν'}; "
          f"εκκρεμούν {len(skipped)}" + ('' if not skipped else ': ' + '; '.join(skipped)))
    return 0 if not skipped else 1


if __name__ == '__main__':
    raise SystemExit(main())
