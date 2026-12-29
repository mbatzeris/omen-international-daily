"""Early prices = verified market closes acquired before 06:30 Athens.

This is not an exchange holiday-hours list: it verifies that a real market snapshot
(or already-built evidence) contains complete, dated, source-checked closing prices
and was acquired strictly before the 06:30 Europe/Athens cutoff on the issue day.
A 07:00 or 08:40 capture is never labelled early, regardless of its filename.

The output is a morning_numbers schema-2 package with an ``early_prices``
provenance block. It is built read-only/offline from archived inputs; no network
fetch, scheduler, production or Athens write is performed.

CLI (offline):
  python areas/early_prices.py --snapshot SNAPSHOT.json --date YYYY-MM-DD \
      [--contracts assets/market-futures.json] [--out EARLY_PRICES.json]
  python areas/early_prices.py --evidence EVIDENCE.json --date YYYY-MM-DD \
      [--out EARLY_PRICES.json]

Exit codes: 0 verified package, 1 held (not early or incomplete), 2 usage/IO error.
When held, no output file is written and a JSON hold record is printed.

API:
  build_from_snapshot(snapshot, issue_day, contracts, *, snapshot_sha256=None,
                      snapshot_name=None) -> dict
  build_from_evidence(evidence, issue_day) -> dict
  verify_early_package(package, issue_day) -> dict
  load_early_prices(path, issue_day) -> dict
  EarlyPricesError
"""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import morning_numbers as numbers

ATHENS = ZoneInfo('Europe/Athens')
UTC = timezone.utc
CUTOFF_TIME = time(6, 30)
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTRACTS = ROOT / 'assets' / 'market-futures.json'
_PROTECTED_ROOTS = tuple(
    Path.home() / 'projects' / name for name in (
        'morning-briefing', 'morning-briefing-numbers-package',
        'international-markets-release-review', 'international-markets-daily'))


class EarlyPricesError(ValueError):
    """Early prices are unavailable, incomplete or not actually early."""


def _target_day(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise EarlyPricesError(f'date: expected YYYY-MM-DD, got {value!r}') from exc
    raise EarlyPricesError('date: expected a calendar date')


def _timestamp(value, label):
    if not isinstance(value, str) or not value.strip():
        raise EarlyPricesError(f'{label}: missing timezone-aware timestamp')
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise EarlyPricesError(f'{label}: invalid timestamp {value!r}') from exc
    if stamp.utcoffset() is None:
        raise EarlyPricesError(f'{label}: timestamp has no timezone')
    return stamp.astimezone(ATHENS)


def deadline_for(issue_day):
    return datetime.combine(_target_day(issue_day), CUTOFF_TIME, ATHENS)


def require_before_cutoff(value, issue_day, label):
    issue = _target_day(issue_day)
    local = _timestamp(value, label) if not isinstance(value, datetime) \
        else _aware(value, label).astimezone(ATHENS)
    deadline = deadline_for(issue)
    if local.date() != issue:
        raise EarlyPricesError(f'{label} {local.isoformat()} is not on issue day {issue}')
    if local >= deadline:
        raise EarlyPricesError(
            f'{label} {local.isoformat()} is not early: must be strictly before '
            f'{deadline.isoformat()}')
    return local


def _aware(value, label):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise EarlyPricesError(f'{label}: expected timezone-aware datetime')
    return value


def _check_snapshot_time(snapshot, issue):
    started_raw = snapshot.get('started_at')
    started = require_before_cutoff(started_raw, issue, 'snapshot.started_at')
    finished_raw = snapshot.get('finished_at')
    if finished_raw is not None:
        finished = require_before_cutoff(finished_raw, issue, 'snapshot.finished_at')
        if finished < started:
            raise EarlyPricesError('snapshot.finished_at precedes started_at')
    return started_raw, finished_raw


def _early_block(issue, started_at, finished_at, *, source, snapshot_sha256=None,
                 snapshot_name=None):
    acquired = _timestamp(started_at, 'acquired_at').astimezone(UTC).isoformat()
    finished = None
    if finished_at is not None:
        finished = _timestamp(finished_at, 'finished_at').astimezone(UTC).isoformat()
    return {
        'status': 'verified', 'issue_day': issue.isoformat(),
        'acquired_at': acquired, 'finished_at': finished,
        'cutoff_athens': deadline_for(issue).isoformat(),
        'source': source, 'snapshot_sha256': snapshot_sha256,
        'snapshot': snapshot_name,
    }


def _attach(package, block, issue):
    """Attach early-price provenance and re-run the consumer availability gate."""
    package = dict(package)
    package['early_prices'] = block
    numbers.verify_package(package)
    numbers.verify_for_consumer(package, issue_day=issue.isoformat(),
                                before=deadline_for(issue))
    return package


def build_from_snapshot(snapshot, issue_day, contracts, *, snapshot_sha256=None,
                        snapshot_name=None):
    """Validate a pre-06:30 market snapshot into a verified morning-numbers package."""
    issue = _target_day(issue_day)
    if not isinstance(snapshot, dict):
        raise EarlyPricesError('snapshot must be a JSON object')
    if snapshot.get('schema') != 1 or snapshot.get('role') != 'local_market_input_only':
        raise EarlyPricesError('snapshot schema/role mismatch')
    started_raw, finished_raw = _check_snapshot_time(snapshot, issue)
    if not isinstance(contracts, dict):
        raise EarlyPricesError('contracts must be an object keyed by root')
    try:
        from make_daily import venue_evidence
        evidence = venue_evidence(_timestamp(started_raw, 'snapshot.started_at'),
                                  contracts, snapshot)
    except EarlyPricesError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise EarlyPricesError(f'verified market prices unavailable: {exc}') from exc
    if evidence.get('issue_day') != issue.isoformat():
        raise EarlyPricesError('snapshot evidence issue_day mismatch')
    try:
        package = numbers.build(evidence)
    except ValueError as exc:
        raise EarlyPricesError(f'morning numbers unavailable: {exc}') from exc
    block = _early_block(issue, evidence['collected_at'], finished_raw,
                         source='market_data_snapshot', snapshot_sha256=snapshot_sha256,
                         snapshot_name=snapshot_name)
    package = _attach(package, block, issue)
    return package


def build_from_evidence(evidence_json, issue_day):
    """Validate already-built market evidence acquired before 06:30 on issue day."""
    issue = _target_day(issue_day)
    if not isinstance(evidence_json, dict):
        raise EarlyPricesError('evidence must be a JSON object')
    collected_raw = evidence_json.get('collected_at')
    require_before_cutoff(collected_raw, issue, 'evidence.collected_at')
    if evidence_json.get('issue_day') != issue.isoformat():
        raise EarlyPricesError(f'evidence issue_day {evidence_json.get("issue_day")!r} '
                               f'!= {issue.isoformat()}')
    try:
        package = numbers.build(evidence_json)
    except ValueError as exc:
        raise EarlyPricesError(f'verified market prices unavailable: {exc}') from exc
    block = _early_block(issue, package['collected_at'], None, source='market_evidence')
    return _attach(package, block, issue)


def verify_early_package(package, issue_day):
    """Verify an early-prices package and its pre-06:30 provenance."""
    issue = _target_day(issue_day)
    if not isinstance(package, dict):
        raise EarlyPricesError('early prices package must be an object')
    block = package.get('early_prices')
    if not isinstance(block, dict) or block.get('status') != 'verified':
        raise EarlyPricesError('early prices package is not marked verified')
    if block.get('issue_day') != issue.isoformat() or package.get('issue_day') != issue.isoformat():
        raise EarlyPricesError('early prices package issue_day mismatch')
    deadline = deadline_for(issue)
    if block.get('cutoff_athens') != deadline.isoformat():
        raise EarlyPricesError('early prices cutoff mismatch')
    acquired = require_before_cutoff(block.get('acquired_at'), issue, 'early_prices.acquired_at')
    available = _timestamp(package.get('available_at'), 'package.available_at')
    if available != acquired:
        raise EarlyPricesError('early prices acquired_at must equal package available_at')
    if _timestamp(package.get('available_at'), 'package.available_at') != acquired:
        raise EarlyPricesError('early prices available_at mismatch')
    if block.get('finished_at') is not None:
        finished = require_before_cutoff(block['finished_at'], issue, 'early_prices.finished_at')
        if finished < acquired:
            raise EarlyPricesError('early prices finished_at precedes acquired_at')
    if block.get('source') not in ('market_data_snapshot', 'market_evidence'):
        raise EarlyPricesError('early prices source is not supported')
    if block.get('source') == 'market_data_snapshot':
        digest = block.get('snapshot_sha256')
        if not isinstance(digest, str) or len(digest) != 64 or any(
                c not in '0123456789abcdef' for c in digest):
            raise EarlyPricesError('early prices snapshot_sha256 missing/invalid')
    numbers.verify_package(package)
    numbers.verify_for_consumer(package, issue_day=issue.isoformat(), before=deadline)
    return package


def load_early_prices(path, issue_day):
    try:
        package = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise EarlyPricesError(f'cannot read early prices package: {exc}') from exc
    return verify_early_package(package, issue_day)


def _safe_out(path):
    resolved = Path(path).expanduser().resolve()
    for root in _PROTECTED_ROOTS:
        try:
            if resolved.is_relative_to(root.resolve()):
                raise EarlyPricesError(f'--out refuses protected Athens/production path: {root}')
        except OSError:
            continue
    return resolved


def write_early_package(package, path, issue_day):
    verify_early_package(package, issue_day)
    out = _safe_out(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    temp = out.with_suffix(out.suffix + '.tmp')
    temp.write_text(json.dumps(package, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(temp, out)
    return out


def _load_contracts(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise EarlyPricesError(f'contracts: cannot read {path}: {exc}') from exc
    contracts = data.get('contracts') if isinstance(data, dict) else None
    if not isinstance(contracts, dict) or not contracts:
        raise EarlyPricesError('contracts: missing contracts mapping')
    return contracts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Verify early market closing prices before 06:30 Athens.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--snapshot', help='archived market-data snapshot JSON')
    source.add_argument('--evidence', help='archived market-evidence JSON')
    parser.add_argument('--date', required=True, help='issue day YYYY-MM-DD')
    parser.add_argument('--contracts', type=Path, default=DEFAULT_CONTRACTS,
                        help='contract configuration JSON (default assets/market-futures.json)')
    parser.add_argument('--out', type=Path, help='write verified early-prices package here')
    args = parser.parse_args(argv)
    try:
        issue = _target_day(args.date)
        if args.snapshot:
            raw = Path(args.snapshot).read_bytes()
            source = json.loads(raw)
            package = build_from_snapshot(
                source, issue, _load_contracts(args.contracts),
                snapshot_sha256=hashlib.sha256(raw).hexdigest(),
                snapshot_name=Path(args.snapshot).name)
        else:
            package = build_from_evidence(
                json.loads(Path(args.evidence).read_text(encoding='utf-8')), issue)
        verify_early_package(package, issue)
        if args.out:
            out = write_early_package(package, args.out, issue)
            print(json.dumps({'status': 'verified', 'issue_day': issue.isoformat(),
                              'available_at': package['available_at'], 'out': str(out)},
                             ensure_ascii=False))
        else:
            print(json.dumps(package, ensure_ascii=False, indent=2))
        return 0
    except (EarlyPricesError, ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({'status': 'held', 'issue_day': args.date, 'reason': str(exc)},
                         ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
