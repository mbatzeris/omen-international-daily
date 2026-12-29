"""Single no-send scheduled wrapper for the v2 shadow slots.

Before the checkpointed runner freezes anything, the wrapper classifies the
issue day with `daily_calendar.international_issue_day`; all-closed days and
days with an unknown calendar are held before any calendar copy or network
access.  On an eligible day it copies the reviewed calendar from the
production review tree into the isolated v2 root as a regular file (never a
symlink), then runs the runner's `--shadow` mode with explicit scheduler
provenance.  No cron is installed and nothing is sent or live-sealed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

import daily_v2_calendar_prefetch as calendar_prefetch
import daily_v2_checkpoint as checkpoint
import daily_v2_runner as runner
import daily_v2_shadow as shadow

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_DEFAULT = Path('/home/hermes/projects/international-markets-release-review')


def _inside(path: Path, root: Path) -> bool:
    return path.resolve(strict=False).is_relative_to(root.resolve())


def copy_reviewed_calendar(production_root: Path, v2_root: Path, issue: str) -> tuple[Path, str]:
    production = Path(production_root).resolve()
    v2 = Path(v2_root).resolve()
    if production == v2 or production in v2.parents or v2 in production.parents:
        raise ValueError('v2 root must be isolated from the production tree')
    source = production / 'work' / 'review-inputs' / str(issue) / 'calendar.json'
    if source.is_symlink() or not source.is_file():
        raise ValueError('reviewed calendar must be a regular non-symlink file')
    if not _inside(source, production):
        raise ValueError('reviewed calendar resolves outside production')
    destination = v2 / 'work' / 'review-inputs' / str(issue) / 'calendar.json'
    if destination.is_symlink():
        raise ValueError('isolated calendar destination must not be a symlink')
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.parent.is_symlink() or not _inside(destination, v2):
        raise ValueError('isolated calendar destination escapes v2 root')
    data = source.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    fd, temp = tempfile.mkstemp(dir=destination.parent, prefix='.calendar-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, destination)
        os.chmod(destination, 0o444)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass
    if destination.is_symlink() or not destination.is_file():
        raise ValueError('copied reviewed calendar is not a regular file')
    if hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
        raise ValueError('copied reviewed calendar hash mismatch')
    return destination, digest


def cached_independent_ff_calendar(v2_root: Path, issue: str) -> tuple[Path, str]:
    """Load the validated prefetched FF cache; never perform a late fetch."""
    return calendar_prefetch.load_cached_calendar(Path(v2_root), issue)


def _production_calendar(production_root: Path, issue: str) -> Path:
    production = Path(production_root).resolve()
    return production / 'work' / 'review-inputs' / str(issue) / 'calendar.json'


def run_wrapper(*, now: datetime | None = None, production_root: Path = PRODUCTION_DEFAULT,
                v2_root: Path = ROOT, scheduled: bool | None = None,
                shadow_mode: bool = True) -> dict:
    """Copy the reviewed calendar then execute the shadow runner (no send)."""
    if scheduled is None:
        scheduled = now is None
    moment = checkpoint.now_athens(now)
    issue = moment.date()
    try:
        checkpoint.validate_window(moment)
    except checkpoint.CheckpointError as exc:
        return {'status': checkpoint.STATUS_HELD, 'issue': issue.isoformat(),
                'reason': 'outside_window', 'detail': str(exc), 'no_send': True,
                'manual_replay': not scheduled}
    slot = checkpoint.slot_for(moment)
    if slot is None:
        return {'status': checkpoint.STATUS_HELD, 'issue': issue.isoformat(),
                'reason': 'outside_slot', 'no_send': True,
                'manual_replay': not scheduled}
    if scheduled and shadow_mode:
        day_status = shadow.issue_day_status(issue)
        if day_status == shadow.ISSUE_UNKNOWN:
            return {'status': checkpoint.STATUS_HELD, 'issue': issue.isoformat(),
                    'slot': slot, 'reason': 'calendar_unknown',
                    'calendar_status': day_status, 'no_send': True,
                    'manual_replay': False, 'ledger_eligible': False,
                    'eligible': False, 'genuine': False, 'delivered': False,
                    'calendar_copy': None}
        if day_status == shadow.ISSUE_CLOSED:
            return {'status': checkpoint.STATUS_HELD, 'issue': issue.isoformat(),
                    'slot': slot, 'reason': 'market_closed',
                    'calendar_status': day_status, 'no_send': True,
                    'manual_replay': False, 'ledger_eligible': False,
                    'eligible': False, 'genuine': False, 'delivered': False,
                    'calendar_copy': None}
    if scheduled and shadow_mode:
        completed = shadow.completed_status(Path(v2_root))
        if completed:
            return {'status': checkpoint.STATUS_VERIFIED, 'issue': issue.isoformat(),
                    'slot': slot, 'completed': True, 'ten_consecutive': True,
                    'completed_as_of': completed['completed_as_of'],
                    'reason': 'shadow_completed_10_days', 'no_send': True,
                    'manual_replay': False, 'ledger_eligible': False,
                    'genuine': False, 'delivered': False, 'calendar_copy': None}
    calendar_origin = 'production_copy'
    cache_problem = None
    try:
        production = Path(production_root).resolve()
        v2 = Path(v2_root).resolve()
        if production == v2 or production in v2.parents or v2 in production.parents:
            raise ValueError('v2 root must be isolated from the production tree')
        source = _production_calendar(production, issue.isoformat())
        if source.is_symlink():
            raise ValueError('reviewed calendar must be a regular non-symlink file')
        if source.exists() and not source.is_file():
            raise ValueError('reviewed calendar must be a regular non-symlink file')
        if source.is_file():
            destination, digest = copy_reviewed_calendar(production, v2, issue.isoformat())
        else:
            # No production calendar.  At 08:40 never fetch or backdate: only
            # reuse the independently prefetched, validated v2 cache.
            calendar_origin = 'v2_ff_cache'
            try:
                destination, digest = cached_independent_ff_calendar(v2, issue.isoformat())
            except FileNotFoundError as exc:
                cache_problem = 'calendar_cache_missing'
                raise ValueError(f'no validated prefetched v2 FF cache: {exc}') from exc
            except Exception as exc:
                cache_problem = 'calendar_cache_invalid'
                raise ValueError(f'prefetched v2 FF cache is invalid: {exc}') from exc
    except Exception as exc:
        reason = cache_problem or 'calendar_copy_failed'
        return {'status': checkpoint.STATUS_HELD, 'issue': issue.isoformat(),
                'reason': f'{reason}: {" ".join(str(exc).split())[:200]}',
                'no_send': True, 'manual_replay': not scheduled}
    provenance = runner.SCHEDULED_PROVENANCE if scheduled else None
    # When now is None (the scheduled path without --now), pass None through:
    # the runner uses its live completion clock.
    result = runner.run_scheduled(
        now, root=Path(v2_root), shadow_mode=shadow_mode, provenance=provenance,
        scheduled=scheduled)
    result = dict(result)
    result.update({'no_send': True, 'calendar_copy': str(destination),
                   'calendar_sha256': digest, 'calendar_origin': calendar_origin,
                   'manual_replay': bool(result.get('manual_replay', not scheduled)),
                   'provenance': provenance or 'manual_replay'})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--production-root', type=Path, default=PRODUCTION_DEFAULT)
    parser.add_argument('--v2-root', type=Path, default=ROOT)
    parser.add_argument('--now', help='offline/manual replay only (never ledger-eligible)')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    now = datetime.fromisoformat(args.now) if args.now else None
    if now is not None and now.tzinfo is None:
        now = now.replace(tzinfo=checkpoint.ATHENS)
    # The wrapper is the scheduler when invoked without --now.  Supplying
    # --now explicitly makes this a manual replay, never ledger-eligible.
    scheduled = now is None
    result = run_wrapper(now=now, production_root=args.production_root,
                         v2_root=args.v2_root, scheduled=scheduled,
                         shadow_mode=True)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        print(f"SHADOW {result.get('issue')} · {result.get('status')} · "
              f"slot={result.get('slot')} · {result.get('reason') or 'ok'} · no-send")
    if 'MEDIA:' in json.dumps(result):
        return 1
    return 0 if (result.get('status') == checkpoint.STATUS_VERIFIED
                 and not result.get('manual_replay')) else 1


if __name__ == '__main__':
    raise SystemExit(main())
