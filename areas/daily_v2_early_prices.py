#!/usr/bin/env python3
"""Scheduled pre-06:30 early-prices CLI for the v2 daily (no sends, no inputs needed).

Runs the real collection path directly for the current issue day:

    daily_data_pull.collect(at, ..., include_live=False)  ->  market snapshot
    early_prices.build_from_snapshot(snapshot, issue)     ->  verified package

It is self-contained: no prerequisite snapshot/evidence file is needed. It collects
real prior-session closing prices with live Asian quotes disabled, isolates every
attempt in a private directory under ``work/early-prices/<issue-day>/attempts/``,
holds an exclusive per-issue-day file lock, and writes outputs with atomic
non-overwrite links. Scheduled runs before the cutoff produce a verified package;
duplicate runs return the existing verified package untouched. A failed attempt
may be retried later the same day; other days never retry an old day's attempt.
Days when every covered US/Europe/Asia venue is closed are skipped before any
network collection or attempt directory; an unknown calendar is an explicit
non-success hold, also before network access.
No message, email, webhook, scheduler or delivery call is made.

CLI:
  python areas/daily_v2_early_prices.py [--root DIR] [--contracts FILE]
                                        [--as-of ISO]

Exit codes: 0 verified, already verified, or skipped (all venues closed);
1 failed/held attempt (retryable same day) or unknown-calendar hold;
2 cutoff/usage refusal; 3 another run holds the issue-day lock.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import uuid
from zoneinfo import ZoneInfo

import daily_data_pull as pull
import daily_v2_shadow as shadow
import early_prices as ep

ROOT = Path(__file__).resolve().parents[1]
ATHENS = ZoneInfo('Europe/Athens')
UTC = timezone.utc
DEFAULT_ROOT = ROOT / 'work' / 'early-prices'
DEFAULT_CONTRACTS = ROOT / 'assets' / 'market-futures.json'
LOCK_NAME = '.lock'


def _as_of(value):
    if value is None:
        return datetime.now(ATHENS)
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ep.EarlyPricesError(f'--as-of: invalid timestamp {value!r}') from exc
    if stamp.utcoffset() is None:
        raise ep.EarlyPricesError('--as-of: timestamp must be timezone-aware')
    return stamp.astimezone(ATHENS)


def _load_contracts(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise ep.EarlyPricesError(f'contracts: cannot read {path}: {exc}') from exc
    contracts = data.get('contracts') if isinstance(data, dict) else None
    if not isinstance(contracts, dict) or not contracts:
        raise ep.EarlyPricesError('contracts: missing contracts mapping')
    return contracts


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _private_dir(path):
    path = Path(path)
    if path.is_symlink():
        raise ep.EarlyPricesError(f'private output path must not be a symlink: {path}')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def _write_exclusive_atomic(path, data: bytes):
    """Write bytes via private temp + atomic hard link; never replace an existing file."""
    path = Path(path)
    _private_dir(path.parent)
    temp = path.parent / f'.tmp-{path.name}-{uuid.uuid4().hex}'
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temp, path)  # atomic and fails if destination already exists
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass
    return path


def _write_json_exclusive(path, payload):
    return _write_exclusive_atomic(
        path, (json.dumps(payload, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))


def _acquire_lock(path):
    _private_dir(Path(path).parent)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    os.ftruncate(fd, 0)
    os.write(fd, f'{os.getpid()}\n'.encode('ascii'))
    return fd


def _release_lock(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _existing_verified(issue_dir, issue):
    attempts = Path(issue_dir) / 'attempts'
    if not attempts.is_dir():
        return None
    for candidate in sorted(attempts.glob('*/early-prices.json'), reverse=True):
        try:
            ep.load_early_prices(candidate, issue)
        except (ep.EarlyPricesError, OSError, ValueError):
            continue
        return candidate
    return None


def _new_attempt_dir(issue_dir):
    attempts = _private_dir(Path(issue_dir) / 'attempts')
    while True:
        name = (datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')
                + f'-{os.getpid()}-{uuid.uuid4().hex[:8]}')
        path = attempts / name
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            continue
        os.chmod(path, 0o700)
        return path


def run(root=DEFAULT_ROOT, contracts_path=DEFAULT_CONTRACTS, as_of=None):
    """Run one scheduled attempt; return (exit_code, summary_dict)."""
    root = Path(root)
    issue_time = _as_of(as_of)
    issue = issue_time.date()
    ep.require_before_cutoff(issue_time, issue, 'as_of')
    day_status = shadow.issue_day_status(issue)
    if day_status == shadow.ISSUE_CLOSED:
        return 0, {'status': 'skipped', 'reason': 'market_closed',
                   'issue_day': issue.isoformat(), 'attempted': False,
                   'no_sends': True, 'calendar_status': day_status}
    if day_status != shadow.ISSUE_ELIGIBLE:
        return 1, {'status': 'held', 'reason': 'calendar_unknown',
                   'issue_day': issue.isoformat(), 'attempted': False,
                   'no_sends': True, 'calendar_status': day_status}
    contracts = _load_contracts(contracts_path)
    issue_dir = root / issue.isoformat()
    lock_path = issue_dir / LOCK_NAME
    lock_fd = _acquire_lock(lock_path)
    if lock_fd is None:
        return 3, {'status': 'locked', 'issue_day': issue.isoformat(),
                   'reason': 'another early-prices run holds the issue-day lock'}
    try:
        existing = _existing_verified(issue_dir, issue)
        if existing is not None:
            return 0, {'status': 'already_verified', 'issue_day': issue.isoformat(),
                       'package': str(existing), 'attempted': False}
        attempt_dir = _new_attempt_dir(issue_dir)
        receipt = {'schema': 1, 'role': 'private_early_prices_attempt',
                   'issue_day': issue.isoformat(), 'as_of': issue_time.isoformat(),
                   'started_at': datetime.now(UTC).isoformat(),
                   'attempt_dir': attempt_dir.name, 'no_sends': True,
                   'live_quotes': False}
        snapshot_path = None
        snapshot_sha = None
        package_path = None
        try:
            old_umask = os.umask(0o077)
            try:
                snapshot_path, snapshot_report = pull.collect(
                    issue_time, attempt_dir / 'market-data', contracts,
                    include_live=False)
            finally:
                os.umask(old_umask)
            snapshot_path = Path(snapshot_path)
            os.chmod(snapshot_path, 0o600)
            for parent in (snapshot_path.parent, snapshot_path.parent.parent):
                if parent != attempt_dir and parent.is_dir():
                    os.chmod(parent, 0o700)
            snapshot_sha = _sha256(snapshot_path)
            snapshot = json.loads(snapshot_path.read_text(encoding='utf-8'))
            package = ep.build_from_snapshot(
                snapshot, issue, contracts, snapshot_sha256=snapshot_sha,
                snapshot_name=snapshot_path.name)
            if package.get('early_prices', {}).get('snapshot_sha256') != snapshot_sha:
                raise ep.EarlyPricesError('early prices snapshot digest mismatch')
            ep.verify_early_package(package, issue)
            package_path = _write_json_exclusive(
                attempt_dir / 'early-prices.json', package)
            receipt.update(
                status='verified', finished_at=datetime.now(UTC).isoformat(),
                snapshot=str(snapshot_path.relative_to(issue_dir)),
                snapshot_sha256=snapshot_sha,
                snapshot_status=snapshot_report.get('status'),
                early_prices=str(package_path.relative_to(issue_dir)),
                early_prices_sha256=_sha256(package_path),
                available_at=package['available_at'])
            _write_json_exclusive(attempt_dir / 'run.json', receipt)
            return 0, {'status': 'verified', 'issue_day': issue.isoformat(),
                       'attempt_dir': str(attempt_dir), 'package': str(package_path),
                       'snapshot': str(snapshot_path), 'no_sends': True}
        except Exception as exc:  # noqa: BLE001 - every attempt records a private failure
            receipt.update(
                status='failed', finished_at=datetime.now(UTC).isoformat(),
                reason=str(exc)[:500], snapshot_sha256=snapshot_sha,
                snapshot=(str(snapshot_path.relative_to(issue_dir))
                          if snapshot_path is not None else None))
            try:
                _write_json_exclusive(attempt_dir / 'run.json', receipt)
            except OSError:
                pass
            return 1, {'status': 'failed', 'issue_day': issue.isoformat(),
                       'attempt_dir': str(attempt_dir),
                       'reason': str(exc)[:500], 'retryable_same_day': True,
                       'no_sends': True}
    finally:
        _release_lock(lock_fd)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description='Pre-06:30 scheduled early-prices run (collect + verify; no sends).')
    parser.add_argument('--root', type=Path, default=DEFAULT_ROOT,
                        help='private isolated output root (default work/early-prices)')
    parser.add_argument('--contracts', type=Path, default=DEFAULT_CONTRACTS,
                        help='contracts mapping JSON (default assets/market-futures.json)')
    parser.add_argument('--as-of', help='timezone-aware run time (default now Athens)')
    args = parser.parse_args(argv)
    try:
        code, summary = run(args.root, args.contracts, args.as_of)
    except (ep.EarlyPricesError, ValueError, OSError) as exc:
        print(json.dumps({'status': 'refused', 'reason': str(exc)[:500],
                          'no_sends': True}, ensure_ascii=False))
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
