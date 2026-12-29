"""Scheduled International Markets collection and review; never dispatch a PDF."""
import json
from hashlib import sha256
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import mkdtemp

import daily_calendar as cal
import daily_data_pull as data
import daily_dispatch as dispatch
from daily_deadline import (Budget, DeadlineReached, FINAL_RESERVE, PUBLICATION_CUTOFF,
                            WINDOW_START, run_worker)
from make_daily import EU_SECT, latest_known_curve

ROOT = data.ROOT
VENUES = ('XNYS', 'XNAS', 'SX5E', 'XETR', 'XPAR', 'XLON')
STALE_SNAPSHOT = timedelta(minutes=20)

RETRY_WAIT = 45
RETRY_COLLECTION_FLOOR = 15
HOLD_MESSAGES = {
    'outside_window': f'εκτός παραθύρου {WINDOW_START:%H:%M}–{PUBLICATION_CUTOFF:%H:%M} Αθήνας',
    'cutoff_reached': f'έληξε το παράθυρο στις {PUBLICATION_CUTOFF:%H:%M} Αθήνας',
    'insufficient_time': 'δεν απομένει αρκετός χρόνος για το βήμα και τους ελέγχους',
    'stage_timeout': 'το βήμα ξεπέρασε τον διαθέσιμο χρόνο',
    'required_inputs_unavailable': 'λείπουν απαιτούμενα επαληθευμένα στοιχεία',
    'market_build_failed': 'δεν ολοκληρώθηκε το επαληθευμένο πακέτο τιμών',
    'validation_failed': 'απέτυχε ο έλεγχος του βήματος',
    'worker_failed': 'η διεργασία προελέγχου τερματίστηκε με σφάλμα',
    'worker_result_missing': 'ο προέλεγχος δεν έγραψε επαληθεύσιμο αποτέλεσμα',
}


def _store(path: Path, value: dict) -> None:
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


class Progress:
    def __init__(self, attempt: Path, budget: Budget):
        self.path = attempt / 'attempt-progress.json'
        self.budget = budget
        self.stage = 'start'
        self.clock = budget.monotonic
        self.stage_started = self.clock()
        self.timings = []

    def report(self, status: str, reason: str | None = None) -> None:
        now = self.clock()
        _store(self.path, {'status': status, 'stage': self.stage, 'reason': reason,
                           'stage_started_monotonic': self.stage_started,
                           'remaining_s': round(self.budget.remaining(), 3),
                           'timings_seconds': self.timings + [
                               {'stage': self.stage, 'seconds': round(now - self.stage_started, 3)}]})

    def enter(self, stage: str, *, minimum: float = 0, reserve: float = 0) -> None:
        now = self.clock()
        self.timings.append({'stage': self.stage, 'seconds': round(now - self.stage_started, 3)})
        self.stage, self.stage_started = stage, now
        self.report('running')
        self.budget.require(minimum, reserve=reserve)


def _new_attempt() -> Path:
    work = ROOT / 'work/edition-attempts'
    work.mkdir(parents=True, exist_ok=True)
    return Path(mkdtemp(prefix='review-', dir=work))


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


def main(*, attempt: Path | None = None, progress: Progress | None = None) -> int:
    """Run the preflight in-process. The scheduled CLI always supplies a supervisor."""
    now = datetime.now(cal.ATHENS)
    issue = now.date()
    title = f'Διεθνείς Αγορές · {issue:%d/%m}'
    if issue.weekday() >= 5:
        return 0
    try:
        if progress:
            progress.enter('setup', reserve=FINAL_RESERVE)
        settings = json.loads((ROOT / 'assets/market-futures.json').read_text(encoding='utf-8'))
        # Step 1: one private attempt parent per invocation; prep is read-only.
        attempt = attempt if attempt is not None else _new_attempt()
        bundle = attempt / 'inputs' / str(issue)
        prepared = ROOT / 'work/review-inputs' / str(issue)
        calendar = prepared / 'calendar.json'
        if progress:
            progress.enter('market_collection', reserve=FINAL_RESERVE)
        snap_path, snap = data.collect(now, ROOT / 'outputs/market-data', settings['contracts'])
        reasons = hold_reasons(issue, snap, calendar)
        if snapshot_is_stale(datetime.now(cal.ATHENS), snap['started_at']):
            reasons.append(f'Το στιγμιότυπο είναι παλιότερο από 20 λεπτά ({snap["started_at"]}).')
        if any('Yahoo Finance' in r for r in reasons):
            # One bounded retry: Yahoo occasionally serves a bad FX bar or a
            # wrong metadata record on the first request of the morning.
            if progress:
                progress.enter('market_retry_wait', minimum=RETRY_WAIT + RETRY_COLLECTION_FLOOR,
                               reserve=FINAL_RESERVE)
            time.sleep(RETRY_WAIT)
            now = datetime.now(cal.ATHENS)
            if progress:
                progress.enter('market_retry', minimum=RETRY_COLLECTION_FLOOR, reserve=FINAL_RESERVE)
            snap_path, snap = data.collect(now, ROOT / 'outputs/market-data', settings['contracts'])
            reasons = hold_reasons(issue, snap, calendar)
            if snapshot_is_stale(datetime.now(cal.ATHENS), snap['started_at']):
                reasons.append(f'Το στιγμιότυπο είναι παλιότερο από 20 λεπτά ({snap["started_at"]}).')
        if not reasons:
            # Stage a private copy of the staged prep inputs; never fall back
            # to a prepared payload, market evidence or news packet.
            if progress:
                progress.enter('staging', reserve=FINAL_RESERVE)
            bundle.mkdir(parents=True)
            shutil.copyfile(calendar, bundle / 'calendar.json')
            (bundle / 'inputs.json').write_text(json.dumps({'contracts': settings['contracts']},
                                                           ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            for name in ('econ', 'forward', 'dxy'):
                source = prepared / f'{name}.json'
                if source.is_file():
                    shutil.copyfile(source, bundle / f'{name}.json')
            if progress:
                progress.enter('market_build', reserve=FINAL_RESERVE)
            timeout = 300 if progress is None else progress.budget.timeout(300, reserve=FINAL_RESERVE)
            run = subprocess.run([str(ROOT / '.venv-daily/bin/python'), '-B', str(ROOT / 'areas/make_daily.py'),
                                  '--collector-snapshot', str(snap_path), '--issue', str(issue),
                                  '--inputs', str(bundle / 'inputs.json'), '--out-dir', str(bundle)],
                                 capture_output=True, text=True, timeout=timeout)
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
            if progress:
                progress.report('hold', 'market_build_failed' if progress.stage == 'market_build'
                                else 'required_inputs_unavailable')
            return 0
        from daily_rehearsal import run

        if progress:
            progress.enter('news', reserve=FINAL_RESERVE)
        try:
            from daily_news import collect as collect_news
            collect_news(str(issue), bundle)
        except Exception as exc:  # noqa: BLE001 - a news failure is declared, never invented
            print(f'news packet unavailable: {" ".join(str(exc).split())[:200]}')
        if progress:
            progress.enter('rehearsal_validation', reserve=FINAL_RESERVE)
        dispatch._curve_only_treasury(json.loads(evidence.read_bytes()))
        snapshot_note = {'snapshot': snap_path.name, 'snapshot_at': snap['started_at'],
                         'snapshot_sha256': sha256(snap_path.read_bytes()).hexdigest()}
        # Morning-numbers hook: build from frozen evidence, verify the payload,
        # and only then write the package(s).  Missing sibling module is
        # reported as unavailable, never treated as a verified package.
        from daily_v2_numbers import verify_payload_file as numbers_hook
        numbers_result = numbers_hook(
            evidence, payload,
            [ROOT / 'work/morning-numbers' / f'{issue}.json', bundle / 'morning-numbers.json'])
        if numbers_result.get('status') == 'failed':
            raise ValueError('morning numbers: ' + '; '.join(numbers_result.get('mismatches', [])[:6]))
        run(payload, evidence, bundle / 'calendar.json', attempt / 'rehearsal' / str(issue),
            extra_notes=snapshot_note, **({'progress': progress} if progress else {}))
        if progress:
            progress.budget.require()
            progress.report('rehearsal_passed')
        print(f'{title} — Ο έλεγχος έκδοσης ολοκληρώθηκε χωρίς αποστολή PDF.')
    except DeadlineReached:
        if progress:
            progress.report('hold', 'insufficient_time')
        else:
            raise
    except subprocess.TimeoutExpired:
        if progress:
            progress.report('hold', 'stage_timeout')
        print(f'{title} — Δημοσίευση σε αναμονή: υπέρβαση χρόνου υποδιεργασίας.')
    except (KeyError, OSError, TypeError, ValueError) as exc:
        reason = ' '.join(str(exc).split()).replace('MEDIA:', '')[:320]
        print(f'{title} — Δημοσίευση σε αναμονή. {reason}')
        if progress:
            progress.report('hold', 'validation_failed')
    return 0


def release_after_rehearsal(attempt: Path, issue: date, now: datetime) -> str | None:
    """Upgrade a passed rehearsal to a live release; None when sealing is refused."""
    out = attempt / 'rehearsal' / str(issue)
    try:
        session = json.loads((out / 'market.json').read_bytes())['session']
        prior = json.loads((out / 'release-receipt.json').read_bytes())
        notes = dict(prior.get('notes') or {})
        notes['attempt_id'] = attempt.name
        dispatch.record_release(out, issue.isoformat(), session, now, live=True, notes=notes)
        return dispatch.delivery_message(out, now)
    except (dispatch.ReleaseBlocked, OSError, ValueError, KeyError, TypeError) as exc:
        reason = ' '.join(str(exc).split()).replace('MEDIA:', '')[:200]
        print(f'Δεν σφραγίστηκε για αποστολή: {reason}')
        return None


def scheduled_main(*, now=None, monotonic=None) -> int:
    now = now if now is not None else lambda: datetime.now(cal.ATHENS)
    monotonic = monotonic if monotonic is not None else time.monotonic
    mono_start = monotonic()
    started = now().astimezone(cal.ATHENS)
    if started.weekday() >= 5:
        return 0
    attempt = _new_attempt()
    budget = None
    override = None
    try:
        budget = Budget.for_window(started, now=now, monotonic=lambda: mono_start)
        budget = Budget(budget.cutoff, budget.ends, now=now, monotonic=monotonic)
    except DeadlineReached:
        override = 'outside_window'
    if budget is not None:
        command = [sys.executable, '-B', '-u', str(Path(__file__).resolve()), '--attempt-worker',
                   str(attempt), budget.cutoff.isoformat(), str(budget.ends)]
        try:
            with (attempt / 'worker.log').open('xb') as log:
                if run_worker(command, budget, log) != 0:
                    override = 'worker_failed'
        except DeadlineReached:
            override = 'cutoff_reached'
        except OSError:
            override = 'worker_failed'
    try:
        state = json.loads((attempt / 'attempt-progress.json').read_bytes())
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    finished_mono = monotonic()
    last_start = state.pop('stage_started_monotonic', None)
    if state.get('status') == 'running' and last_start is not None and state.get('timings_seconds'):
        # A killed worker could not record the duration of its final stage.
        state['timings_seconds'][-1]['seconds'] = round(max(0, finished_mono - last_start), 3)
    if override or state.get('status') not in {'hold', 'rehearsal_passed'}:
        state.update(status='hold', reason=override or 'worker_result_missing')
    _store(attempt / 'attempt-result.json', state | {
        'schema': 1, 'attempt_id': attempt.name, 'issue': started.date().isoformat(),
        'stage': state.get('stage', 'start'), 'timings_seconds': state.get('timings_seconds', []),
        'elapsed_s': round(finished_mono - mono_start, 3),
        'remaining_s': round(budget.remaining(), 3) if budget else 0,
        'started_at': started.isoformat(), 'finished_at': now().isoformat(),
        'cutoff': budget.cutoff.isoformat() if budget else
        datetime.combine(started.date(), PUBLICATION_CUTOFF, cal.ATHENS).isoformat(),
    })
    title = f'Διεθνείς Αγορές · {started:%d/%m}'
    if state['status'] == 'rehearsal_passed':
        message = release_after_rehearsal(attempt, started.date(), now())
        if message:
            print(message)
        else:
            print(f'{title} — Ο έλεγχος πέρασε αλλά η έκδοση δεν σφραγίστηκε για αποστολή.')
    else:
        print(f'{title} — Δημοσίευση σε αναμονή: {HOLD_MESSAGES[state["reason"]]} '
              f'[{state.get("stage", "start")}] ({attempt.name}).')
    return 0


def _worker(path: str, cutoff: str, ends: str) -> int:
    attempt = Path(path).resolve(strict=True)
    if attempt.parent != (ROOT / 'work/edition-attempts').resolve() or not attempt.name.startswith('review-'):
        raise ValueError('invalid scheduled attempt directory')
    budget = Budget(datetime.fromisoformat(cutoff), float(ends),
                    now=lambda: datetime.now(cal.ATHENS), monotonic=time.monotonic)
    return main(attempt=attempt, progress=Progress(attempt, budget))


def run_v2_scheduled(now=None, *, root=None) -> dict:
    """Expose the v2 checkpointed runner from the legacy entry module."""
    from daily_v2_runner import run_scheduled
    return run_scheduled(now, root=root)


if __name__ == '__main__':
    if len(sys.argv) == 1:
        raise SystemExit(scheduled_main())
    if len(sys.argv) == 5 and sys.argv[1] == '--attempt-worker':
        raise SystemExit(_worker(*sys.argv[2:]))
    if sys.argv[1] == '--v2-scheduled':
        from daily_v2_runner import scheduled_main as v2_scheduled_main
        raise SystemExit(v2_scheduled_main(sys.argv[2:]))
    raise SystemExit('unexpected arguments')
