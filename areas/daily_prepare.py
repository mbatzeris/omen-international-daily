"""Pre-08:40 daily preparation: collect the market snapshot and freeze the
payload/evidence bundle for the issue day. Never renders, sends or rehearses.

Produces, when absent:
- outputs/market-data/<issue>/<stamp>.json            (fresh snapshot)
- work/review-inputs/<issue>/daily-<issue>.json       (frozen candidate)
- work/review-inputs/<issue>/market-evidence-<issue>.json
The calendar packet is built separately by daily_calendar_fetch.py.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import daily_calendar as calendar
import daily_data_pull as data
import daily_market as market

ROOT = data.ROOT
ATHENS = market.ATHENS


def roll_warnings(issue: date, contracts: dict) -> list[str]:
    """Warn when a contract expires within three days of the next covered session."""
    warnings = []
    for root, cfg in contracts.items():
        try:
            last = market.iso_day(cfg['last_trade'])
        except (KeyError, TypeError, ValueError):
            continue
        days = (last - issue).days
        if 0 <= days <= 3:
            warnings.append(f'{root}: το συμβόλαιο {cfg.get("symbol")} λήγει {last:%d/%m} — '
                            f'roll απαιτείται πριν την επόμενη έκδοση.')
    return warnings


def main() -> int:
    now = datetime.now(ATHENS)
    issue = now.date()
    title = f'Διεθνείς Αγορές · Προετοιμασία {issue:%d/%m}'
    if issue.weekday() >= 5:
        return 0
    try:
        settings = json.loads((ROOT / 'assets/market-futures.json').read_text(encoding='utf-8'))
        contracts = settings['contracts']
        warnings = roll_warnings(issue, contracts)
        _, snap = data.collect(now, ROOT / 'outputs/market-data', contracts)
        if snap['missing_yahoo']:
            # Yahoo FX occasionally fails one symbol transiently; one retry,
            # matching the 08:40 preflight policy.
            import time
            time.sleep(45)
            now = datetime.now(ATHENS)
            _, snap = data.collect(now, ROOT / 'outputs/market-data', contracts)
        if snap['status'] != 'ok' and snap['missing_yahoo']:
            print(f'{title} — Ελλιπή δεδομένα Yahoo: ' + ', '.join(snap['missing_yahoo']))
            return 0
        bundle = ROOT / 'work/review-inputs' / str(issue)
        bundle.mkdir(parents=True, exist_ok=True)
        payload = bundle / f'daily-{issue}.json'
        evidence = bundle / f'market-evidence-{issue}.json'
        # 1) News packet first: the econ evidence may fall back to press
        # coverage when an issuer page is truncated.
        try:
            from daily_news import collect as collect_news
            packet = collect_news(str(issue), bundle)
            news_note = f"{len(packet['items'])} σχετικά items ({packet['status']})"
        except Exception as exc:  # noqa: BLE001 - news never blocks the prices packet
            news_note = f'αποτυχία πακέτου ειδήσεων: {" ".join(str(exc).split())[:120]}'
        # 2) Evidence extras: econ actuals, forward calendar, DXY.
        try:
            from daily_extras import main as extras_main
            extras_main(['--issue', str(issue), '--bundle', str(bundle)])
            extras_note = ' · '.join(n for n in ('econ', 'forward', 'dxy') if (bundle / f'{n}.json').exists())
            extras_note = f'έτοιμα: {extras_note}' if extras_note else 'κανένα μπλοκ'
        except Exception as exc:  # noqa: BLE001 - extras never block the prices packet
            extras_note = f'αποτυχία: {" ".join(str(exc).split())[:140]}'
        # 3) Prices payload (reads the extras files as inputs['extras']).
        if not (payload.is_file() and evidence.is_file()):
            inputs = {'contracts': contracts}
            (bundle / 'inputs.json').write_text(
                json.dumps(inputs, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            import subprocess
            snapshots = sorted((ROOT / 'outputs/market-data' / str(issue)).glob('*.json'))
            if not snapshots:
                print(f'{title} — Δεν υπάρχει snapshot τιμών για σήμερα.')
                return 0
            snapshot = snapshots[-1]
            run = subprocess.run([str(ROOT / '.venv-daily/bin/python'), '-B', str(ROOT / 'areas/make_daily.py'),
                                  '--collector-snapshot', str(snapshot), '--issue', str(issue),
                                  '--inputs', str(bundle / 'inputs.json'), '--out-dir', str(bundle)],
                                 capture_output=True, text=True, timeout=300)
            if run.returncode != 0:
                detail = ' '.join(line for line in run.stderr.splitlines()
                                  if 'Warning' not in line and '_prepare_regular_market_times' not in line)
                print(f'{title} — Το πακέτο τιμών δεν ολοκληρώθηκε: ' + detail[:240])
                return 0
        missing = ' · '.join([f'Yahoo {len(snap["missing_yahoo"])}/{len(snap["yahoo"])}',
                              f'Treasury {snap["treasury"]["missing_curve"] or "πλήρης"}',
                              f'FRED spreads {snap["fred"]["missing_spreads"] or "πλήρεις"}'])
        calendar_file = bundle / 'calendar.json'
        lines = [f'{title} — Ολοκληρώθηκε ({missing}).',
                 f'Ημερολόγιο: {"επαληθευμένο" if calendar_file.is_file() else "ΛΕΙΠΕΙ — χρειάζεται πριν τις 08:40"}.',
                 f'Ειδήσεις: {news_note}.',
                 f'Στοιχεία έκδοσης: {extras_note}.',
                 *(f'• {w}' for w in warnings)]
        print('\n'.join(lines))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(f'{title} — Σφάλμα: {" ".join(str(exc).split())[:240]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
