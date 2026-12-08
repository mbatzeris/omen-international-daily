"""Scheduled International Markets collection and review; never dispatch a PDF."""
import json
from hashlib import sha256
import shutil
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import mkdtemp

import daily_calendar as cal
import daily_data_pull as data
import daily_dispatch as dispatch
from make_daily import EU_SECT, latest_known_curve

ROOT = data.ROOT
VENUES = ('XNYS', 'XNAS', 'SX5E', 'XETR', 'XPAR', 'XLON')
STALE_SNAPSHOT = timedelta(minutes=20)


def snapshot_is_stale(now: datetime, started_at: str, limit: timedelta = STALE_SNAPSHOT) -> bool:
    """U1: a snapshot older than 20 minutes cannot seed the 08:40 edition."""
    return now - datetime.fromisoformat(started_at) > limit


def session_note(issue: date) -> str:
    plan = cal.select_sessions(issue)
    covered = {v: plan.completed[v].day for v in VENUES}
    if len(set(covered.values())) > 1:
        return f"Κλεισίματα αναφοράς: ΗΠΑ {covered['XNYS']:%d/%m}, Ευρώπη {covered['SX5E']:%d/%m}."
    return ''


def hold_reasons(issue: date, snap: dict, calendar: Path) -> list[str]:
    """Report named blockers without treating optional Xetra ETFs as required."""
    reasons = []
    if missing := sorted(set(snap['missing_yahoo']) - EU_SECT.keys()):
        reasons.append('Yahoo Finance: λείπουν απαιτούμενες τιμές για ' + ', '.join(missing) + '.')
    if contracts := sorted(snap['missing_contracts']):
        reasons.append('Λείπουν επαληθευμένα συμβόλαια: ' + ', '.join(contracts) + '.')
    if days := sorted({d for gaps in snap['treasury']['missing_curve'].values() for d in gaps}):
        if latest_known_curve(snap['treasury']) is None:
            labels = ', '.join(date.fromisoformat(d).strftime('%d/%m') for d in days)
            reasons.append(f'Treasury: λείπουν απαιτούμενες αποδόσεις για {labels}.')
    if not calendar.is_file():
        reasons.append('Δεν υπάρχει επαληθευμένο οικονομικό ημερολόγιο της έκδοσης.')
    return reasons


def main() -> int:
    now = datetime.now(cal.ATHENS)
    issue = now.date()
    title = f'Διεθνείς Αγορές · {issue:%d/%m}'
    if issue.weekday() >= 5:
        return 0
    try:
        settings = json.loads((ROOT / 'assets/market-futures.json').read_text(encoding='utf-8'))
        # Step 1: one private attempt parent per invocation; prep is read-only.
        work = ROOT / 'work/edition-attempts'
        work.mkdir(parents=True, exist_ok=True)
        attempt = Path(mkdtemp(prefix='review-', dir=work))
        bundle = attempt / 'inputs' / str(issue)
        prepared = ROOT / 'work/review-inputs' / str(issue)
        calendar = prepared / 'calendar.json'
        snap_path, snap = data.collect(now, ROOT / 'outputs/market-data', settings['contracts'])
        reasons = hold_reasons(issue, snap, calendar)
        if snapshot_is_stale(datetime.now(cal.ATHENS), snap['started_at']):
            reasons.append(f'Το στιγμιότυπο είναι παλιότερο από 20 λεπτά ({snap["started_at"]}).')
        if any('Yahoo Finance' in r for r in reasons):
            # One bounded retry: Yahoo occasionally serves a bad FX bar or a
            # wrong metadata record on the first request of the morning.
            time.sleep(45)
            now = datetime.now(cal.ATHENS)
            snap_path, snap = data.collect(now, ROOT / 'outputs/market-data', settings['contracts'])
            reasons = hold_reasons(issue, snap, calendar)
            if snapshot_is_stale(datetime.now(cal.ATHENS), snap['started_at']):
                reasons.append(f'Το στιγμιότυπο είναι παλιότερο από 20 λεπτά ({snap["started_at"]}).')
        if not reasons:
            # Stage a private copy of the staged prep inputs; never fall back
            # to a prepared payload, market evidence or news packet.
            bundle.mkdir(parents=True)
            shutil.copyfile(calendar, bundle / 'calendar.json')
            (bundle / 'inputs.json').write_text(json.dumps({'contracts': settings['contracts']},
                                                           ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            for name in ('econ', 'forward', 'dxy'):
                source = prepared / f'{name}.json'
                if source.is_file():
                    shutil.copyfile(source, bundle / f'{name}.json')
            import subprocess
            run = subprocess.run([str(ROOT / '.venv-daily/bin/python'), '-B', str(ROOT / 'areas/make_daily.py'),
                                  '--collector-snapshot', str(snap_path), '--issue', str(issue),
                                  '--inputs', str(bundle / 'inputs.json'), '--out-dir', str(bundle)],
                                 capture_output=True, text=True, timeout=300)
            payload = bundle / f'daily-{issue}.json'
            evidence = bundle / f'market-evidence-{issue}.json'
            if run.returncode != 0:
                detail = ' '.join(line for line in run.stderr.splitlines()
                                  if 'Warning' not in line and '_prepare_regular_market_times' not in line)
                reasons.append('Το πακέτο τιμών δεν χτίστηκε από το snapshot του 08:40: ' + detail[:200])
            elif not payload.is_file() or not evidence.is_file():
                reasons.append('Το πακέτο τιμών δεν χτίστηκε πλήρως από το snapshot του 08:40.')
            else:
                print(f'{title} — Το πακέτο τιμών χτίστηκε επιτόπου από το snapshot των 08:40.')
        if reasons:
            note = session_note(issue)
            print('\n'.join([f'{title} — Δεν εκδόθηκε PDF', *([note] if note else []),
                             *('• ' + text for text in reasons)]))
            return 0
        from daily_rehearsal import run

        try:
            from daily_news import collect as collect_news
            collect_news(str(issue), bundle)
        except Exception as exc:  # noqa: BLE001 - a news failure is declared, never invented
            print(f'news packet unavailable: {" ".join(str(exc).split())[:200]}')
        dispatch._curve_only_treasury(json.loads(evidence.read_bytes()))
        snapshot_note = {'snapshot': snap_path.name, 'snapshot_at': snap['started_at'],
                         'snapshot_sha256': sha256(snap_path.read_bytes()).hexdigest()}
        run(payload, evidence, bundle / 'calendar.json', attempt / 'rehearsal' / str(issue),
            extra_notes=snapshot_note)
        print(f'{title} — Ο έλεγχος έκδοσης ολοκληρώθηκε χωρίς αποστολή PDF.')
    except (KeyError, OSError, TypeError, ValueError) as exc:
        reason = ' '.join(str(exc).split()).replace('MEDIA:', '')[:320]
        print(f'{title} — Δημοσίευση σε αναμονή. {reason}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
