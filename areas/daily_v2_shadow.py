"""Strict shadow ledger and 10-consecutive eligible-issue-day tracking.

Shadow execution itself lives in the checkpointed runner (`daily_v2_runner.py
--shadow`) so there is one pipeline and one rehearsal/model call.  This module
only validates genuinely-observed scheduled-shadow records and keeps the
ledger.  Non-genuine attempts, manual replays, missing eligible issue days and
days whose international calendar is unknown never earn credit; days when
every covered US/Europe/Asia venue is closed (and weekends) are skipped by the
reviewed calendar rather than counted as missing days.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
from datetime import date, datetime
from pathlib import Path

import daily_v2_checkpoint as checkpoint

LEDGER_SCHEMA = 2
SHADOW_SCHEMA = 2
SLOTS = checkpoint.SLOTS
WINDOW_START = checkpoint.WINDOW_START
CUTOFF = checkpoint.PUBLICATION_CUTOFF
REQUIRED_CHECKS = (
    'inputs_copied', 'inputs_immutable', 'calendar_copied_regular', 'no_symlinks',
    'no_media', 'no_live_receipt', 'no_delivered', 'hashes_verified',
    'rehearsal_passed', 'scheduled_slot', 'issue_day_matches_clock', 'within_cutoff',
)


class ShadowError(ValueError):
    """Shadow ledger/preparation contract violated."""


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    return _digest(Path(path).read_bytes())


def manifest_digest(hashes: dict[str, str]) -> str:
    return _digest(json.dumps(hashes, sort_keys=True, ensure_ascii=False).encode('utf-8'))


ISSUE_ELIGIBLE = 'eligible'
ISSUE_CLOSED = 'closed'
ISSUE_UNKNOWN = 'unknown'


def issue_day_status(day: date) -> str:
    """Classify an issue day using daily_calendar.international_issue_day.

    Eligible only when the reviewed bounded calendar reports that at least one
    covered US/Europe/Asia venue has a scheduled session.  An all-closed
    weekday is 'closed'.  A missing, raising or non-boolean calendar result is
    'unknown' and is never silently treated as a weekday.
    """
    if isinstance(day, datetime) or not isinstance(day, date):
        return ISSUE_UNKNOWN
    try:
        import daily_calendar
        probe = getattr(daily_calendar, 'international_issue_day', None)
        if not callable(probe):
            return ISSUE_UNKNOWN
        result = probe(day)
    except Exception:  # noqa: BLE001 - missing/out-of-range calendar is explicit
        return ISSUE_UNKNOWN
    if result is True:
        return ISSUE_ELIGIBLE
    if result is False:
        return ISSUE_CLOSED
    return ISSUE_UNKNOWN


def eligible_weekday(day: date) -> bool:
    """Eligible = an international issue day (name kept for existing callers)."""
    return issue_day_status(day) == ISSUE_ELIGIBLE


def shadow_base(root: Path, issue: str | date) -> Path:
    return Path(root) / 'work' / 'daily-v2-shadow' / str(issue)


def shadow_state_root(root: Path) -> Path:
    return Path(root) / 'work' / 'daily-v2-shadow' / 'runner'


def ledger_path(root: Path) -> Path:
    return Path(root) / 'work' / 'daily-v2-shadow' / 'ledger.json'


def load_ledger(root: Path) -> dict:
    path = ledger_path(root)
    if not path.is_file():
        return {'schema': LEDGER_SCHEMA, 'records': []}
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ShadowError('shadow ledger is unreadable') from exc
    if isinstance(data, list):
        return {'schema': LEDGER_SCHEMA, 'records': data}
    if not isinstance(data, dict) or not isinstance(data.get('records'), list):
        raise ShadowError('shadow ledger has an unexpected shape')
    return data


def _completion_from_records(records: list[dict]) -> dict:
    days = consecutive_verified_days(records, as_of=records[-1]['issue'])
    if len(days) < 10:
        return {}
    return {'ten_consecutive': True, 'completed_as_of': days[-1],
            'completed_at': records[-1].get('completed_at') or records[-1].get('recorded_at'),
            'days': days[-10:], 'streak': len(days)}


def _completed_info(ledger: dict) -> dict:
    if not isinstance(ledger, dict):
        return {}
    records = ledger.get('records', [])
    flag = ledger.get('completed')
    if isinstance(flag, dict) and flag.get('ten_consecutive') is True:
        try:
            as_of = date.fromisoformat(flag.get('completed_as_of') or flag.get('as_of'))
        except (TypeError, ValueError):
            as_of = None
        if as_of is not None:
            days = consecutive_verified_days(records, as_of=as_of)
            if len(days) >= 10:
                return {'ten_consecutive': True, 'completed_as_of': days[-1],
                        'completed_at': flag.get('completed_at'),
                        'days': days[-10:], 'streak': len(days)}
    # Ledgers created before the flag existed still stop after 10 genuine days.
    if isinstance(records, list) and records and isinstance(records[-1], dict) \
            and record_is_genuine(records[-1]):
        derived = _completion_from_records(records)
        if derived:
            return {'ten_consecutive': True,
                    'completed_as_of': derived['completed_as_of'],
                    'completed_at': derived.get('completed_at'),
                    'days': derived['days'], 'streak': derived['streak']}
    return {}


def completed_status(root: Path) -> dict:
    try:
        ledger = load_ledger(root)
    except ShadowError:
        return {}
    return _completed_info(ledger)


def _append_ledger(root: Path, record: dict) -> None:
    root = Path(root)
    lock_path = root / 'work' / 'daily-v2-shadow' / 'ledger.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a+b') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            ledger = load_ledger(root)
            if _completed_info(ledger):
                raise ShadowError('shadow tracking already completed after 10 genuine days')
            ledger['schema'] = LEDGER_SCHEMA
            ledger.setdefault('records', []).append(record)
            completion = _completion_from_records(ledger['records'])
            if completion:
                ledger['completed'] = completion
            checkpoint.atomic_write(ledger_path(root),
                                    (json.dumps(ledger, ensure_ascii=False, indent=2,
                                                sort_keys=True) + '\n').encode('utf-8'))
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _aware(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.utcoffset() is None:
        return None
    return moment.astimezone(checkpoint.ATHENS)


def record_is_genuine(record: dict) -> bool:
    """Strict: only a scheduled, verified, no-send shadow attempt earns credit."""
    if not isinstance(record, dict):
        return False
    if (record.get('schema') != SHADOW_SCHEMA or record.get('status') != checkpoint.STATUS_VERIFIED
            or record.get('provenance') != 'scheduled_shadow' or record.get('manual_replay') is not False):
        return False
    if record.get('genuine') is not True or record.get('false_pass') is not False:
        return False
    if (record.get('eligible') is not True or record.get('sealed_live') is not False
            or record.get('delivered') is not False or record.get('media_emitted') is not False
            or record.get('symlinks')):
        return False
    issue = record.get('issue')
    try:
        issue_day = date.fromisoformat(issue)
    except (TypeError, ValueError):
        return False
    if issue_day_status(issue_day) != ISSUE_ELIGIBLE:
        return False
    if record.get('slot') not in SLOTS:
        return False
    started, completed = _aware(record.get('started_at')), _aware(record.get('completed_at'))
    if started is None or completed is None:
        return False
    if started.date() != issue_day or completed.date() != issue_day:
        return False
    if checkpoint.slot_for(started) != record.get('slot'):
        return False
    if not (WINDOW_START <= started.timetz().replace(tzinfo=None) < CUTOFF):
        return False
    if not (WINDOW_START <= completed.timetz().replace(tzinfo=None) < CUTOFF):
        return False
    for key in ('inputs_manifest_sha256', 'calendar_sha256', 'receipt_sha256'):
        value = record.get(key)
        if not isinstance(value, str) or len(value) != 64:
            return False
    checks = record.get('checks')
    if not isinstance(checks, dict) or not all(checks.get(key) is True
                                               for key in REQUIRED_CHECKS):
        return False
    return True


def genuine_for_issue(root: Path, issue: str | date) -> dict | None:
    records = load_ledger(root).get('records', [])
    for record in reversed(records):
        if isinstance(record, dict) and record.get('issue') == str(issue) \
                and record_is_genuine(record):
            return record
    return None


def append_genuine(root: Path, record: dict) -> dict:
    """Append only a genuine scheduled-shadow record; one credit per issue."""
    if not record_is_genuine(record):
        raise ShadowError('refusing to credit a non-genuine shadow result')
    existing = genuine_for_issue(root, record['issue'])
    if existing is not None:
        return existing
    _append_ledger(root, record)
    return record


def _normalized_records(records) -> dict[str, list[dict]]:
    if isinstance(records, dict):
        records = records.get('records', [])
    by_date: dict[str, list[dict]] = {}
    for record in records or []:
        if not isinstance(record, dict):
            continue
        issue = record.get('issue')
        if not isinstance(issue, str):
            continue
        try:
            day = date.fromisoformat(issue)
        except ValueError:
            continue
        by_date.setdefault(day.isoformat(), []).append(record)
    return by_date


def last_eligible_days(as_of: date, count: int = 10) -> list[str]:
    """Last eligible issue days up to as_of; stop at unsupported history."""
    if isinstance(as_of, datetime) or not isinstance(as_of, date):
        return []
    days: list[str] = []
    day = as_of
    for _ in range(4000):
        status = issue_day_status(day)
        if status == ISSUE_UNKNOWN:
            break
        if status == ISSUE_ELIGIBLE:
            days.append(day.isoformat())
            if len(days) == count:
                break
        day = date.fromordinal(day.toordinal() - 1)
    days.reverse()
    return days


def consecutive_verified_days(records, *, as_of: str | date | None = None) -> list[str]:
    """Chronological consecutive eligible issue days with genuine records."""
    by_date = _normalized_records(records)
    if as_of is None:
        if by_date:
            day = max(date.fromisoformat(d) for d in by_date)
        else:
            return []
    elif isinstance(as_of, str):
        day = date.fromisoformat(as_of)
    else:
        day = as_of
    days: list[str] = []
    for _ in range(4000):
        status = issue_day_status(day)
        if status == ISSUE_UNKNOWN:
            break
        if status == ISSUE_ELIGIBLE:
            entries = by_date.get(day.isoformat())
            if not entries or not all(record_is_genuine(entry) for entry in entries):
                break
            days.append(day.isoformat())
        day = date.fromordinal(day.toordinal() - 1)
    days.reverse()
    return days


def consecutive_verified_streak(records, *, as_of: str | date | None = None) -> int:
    return len(consecutive_verified_days(records, as_of=as_of))


def ten_consecutive_verified(records, *, as_of: str | date | None = None) -> bool:
    return consecutive_verified_streak(records, as_of=as_of) >= 10


def streak_status(root: Path | None = None, *, as_of: str | date | None = None) -> dict:
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    try:
        records = load_ledger(root).get('records', [])
    except ShadowError as exc:
        return {'status': 'held', 'reason': str(exc), 'streak': 0,
                'ten_consecutive': False, 'days': [], 'expected': [], 'missing': []}
    if as_of is None:
        valid_dates = []
        for record in records:
            if isinstance(record, dict):
                try:
                    valid_dates.append(date.fromisoformat(record.get('issue')))
                except (TypeError, ValueError):
                    pass
        as_of_day = max(valid_dates) if valid_dates else datetime.now(checkpoint.ATHENS).date()
    elif isinstance(as_of, str):
        as_of_day = date.fromisoformat(as_of)
    else:
        as_of_day = as_of
    ledger = load_ledger(root)
    completed = _completed_info(ledger)
    if completed:
        completed_day = date.fromisoformat(completed['completed_as_of'])
        return {'status': checkpoint.STATUS_VERIFIED, 'as_of': as_of_day.isoformat(),
                'streak': completed['streak'], 'ten_consecutive': True,
                'completed': True, 'completed_as_of': completed['completed_as_of'],
                'days': completed['days'],
                'expected': last_eligible_days(completed_day, 10), 'missing': [],
                'delivered': False, 'sealed_live': False}
    if issue_day_status(as_of_day) == ISSUE_UNKNOWN:
        return {'status': checkpoint.STATUS_HELD, 'reason': 'calendar_unknown',
                'as_of': as_of_day.isoformat(), 'streak': 0,
                'ten_consecutive': False, 'days': [], 'expected': [], 'missing': [],
                'completed': False, 'delivered': False, 'sealed_live': False}
    expected = last_eligible_days(as_of_day, 10)
    if len(expected) < 10:
        return {'status': checkpoint.STATUS_HELD, 'reason': 'calendar_history_insufficient',
                'as_of': as_of_day.isoformat(), 'streak': 0,
                'ten_consecutive': False, 'days': [], 'expected': expected,
                'missing': [], 'completed': False, 'delivered': False,
                'sealed_live': False}
    by_date = _normalized_records(records)
    missing = [day for day in expected
               if not by_date.get(day) or not all(record_is_genuine(r) for r in by_date[day])]
    days = consecutive_verified_days(records, as_of=as_of_day)
    ten = len(days) >= 10 and not missing
    return {'status': checkpoint.STATUS_VERIFIED if ten else checkpoint.STATUS_HELD,
            'as_of': as_of_day.isoformat(), 'streak': len(days),
            'ten_consecutive': ten, 'days': days, 'expected': expected,
            'missing': missing, 'completed': False,
            'delivered': False, 'sealed_live': False}
