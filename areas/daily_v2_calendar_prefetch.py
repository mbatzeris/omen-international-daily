#!/usr/bin/env python3
"""Prefetch a validated same-day Forex Factory calendar into the isolated v2 cache.

Scheduled 07:35 / 08:15 Athens helper for the v2 daily.  It is no-send and
only writes inside the v2 tree's private ``work/review-inputs/<issue>/`` cache.
It skips closed/completed issue days and leaves a production reviewed calendar
untouched.  Otherwise it fetches the approved FF feed and timestamps the packet
with the wall clock *after* the response has arrived; validation keeps the
normal 08:40 edition cutoff, so a slow response crossing the cutoff is held,
never backdated and never cached.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import daily_calendar as reviewed_calendar
import daily_calendar_ff as ff
import daily_v2_shadow as shadow

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_DEFAULT = Path('/home/hermes/projects/international-markets-release-review')
ATHENS = ZoneInfo('Europe/Athens')
CUTOFF_TIME = time(8, 40)


class PrefetchError(ValueError):
    """The prefetched calendar could not be trusted or cached."""


def _wall_now() -> datetime:
    """Live wall clock.  There is deliberately no backdating CLI override."""
    return datetime.now(ATHENS)


def _clock(clock) -> datetime:
    moment = clock()
    if not isinstance(moment, datetime) or moment.utcoffset() is None:
        raise PrefetchError('clock must return a timezone-aware datetime')
    return moment.astimezone(ATHENS)


def issue_cutoff(issue_day: date) -> datetime:
    return datetime.combine(issue_day, CUTOFF_TIME, ATHENS)


def calendar_path(root: Path, issue: date | str) -> Path:
    return Path(root) / 'work' / 'review-inputs' / str(issue) / 'calendar.json'


def source_path(root: Path, issue: date | str) -> Path:
    return (Path(root) / 'work' / 'review-inputs' / str(issue) / 'sources'
            / f'ff-calendar-{issue}.json')


def _inside(path: Path, root: Path) -> bool:
    return Path(path).resolve(strict=False).is_relative_to(Path(root).resolve())


def _validate_packet(issue_day: date, data: bytes, label: str) -> tuple[dict, str]:
    try:
        packet = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PrefetchError(f'{label}: not valid JSON') from exc
    try:
        reviewed_calendar.validate_ff_evidence(issue_day, packet)
    except (TypeError, KeyError, ValueError) as exc:
        raise PrefetchError(f'{label}: {exc}') from exc
    return packet, hashlib.sha256(data).hexdigest()


def _load_cached(root: Path, issue_day: date):
    v2 = Path(root).resolve()
    path = calendar_path(v2, issue_day)
    if path.is_symlink():
        raise PrefetchError('cached v2 FF calendar must not be a symlink')
    if not path.exists():
        raise FileNotFoundError(f'no validated v2 FF cache for {issue_day.isoformat()}')
    if not path.is_file() or not _inside(path, v2):
        raise PrefetchError('cached v2 FF calendar is not a regular file inside v2')
    data = path.read_bytes()
    packet, digest = _validate_packet(issue_day, data, 'cached v2 FF calendar')
    return path, digest, packet, data


def load_cached_calendar(root: Path, issue: date | str) -> tuple[Path, str]:
    """Return a validated immutable cache path for the 08:40 wrapper.

    Only an existing, regular, non-symlink v2 cache validated by the normal
    FF gate is accepted.  This function never fetches anything.
    """
    path, digest, _packet, _data = _load_cached(Path(root), date.fromisoformat(str(issue)))
    return path, digest


def _immutable_write(path: Path, data: bytes) -> str:
    """Create one read-only cache file; never replace different existing bytes."""
    path = Path(path)
    if path.is_symlink():
        raise PrefetchError(f'cache destination must not be a symlink: {path.name}')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink():
        raise PrefetchError('cache directory must not be a symlink')
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    digest = hashlib.sha256(data).hexdigest()
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}-')
    staged = Path(temp)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(staged, 0o444)
        try:
            os.link(staged, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file():
                raise PrefetchError(f'immutable cache conflict: {path.name}')
            if path.read_bytes() != data:
                raise PrefetchError(f'immutable cache differs: {path.name}')
    finally:
        try:
            staged.unlink()
        except FileNotFoundError:
            pass
    if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
        raise PrefetchError(f'immutable cache verification failed: {path.name}')
    return digest


def _write_cache(root: Path, issue_day: date, data: bytes) -> tuple[Path, str]:
    v2 = Path(root).resolve()
    destination = calendar_path(v2, issue_day)
    source = source_path(v2, issue_day)
    if not _inside(destination, v2) or not _inside(source, v2):
        raise PrefetchError('cache destination escapes the isolated v2 root')
    _immutable_write(source, data)
    _immutable_write(destination, data)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    return destination, digest


def _held(reason: str, **fields) -> dict:
    return {'status': 'held', 'reason': reason, 'no_send': True, **fields}


def _skipped(reason: str, **fields) -> dict:
    return {'status': 'skipped', 'reason': reason, 'no_send': True, **fields}


def run(*, root: Path = ROOT, production_root: Path = PRODUCTION_DEFAULT,
        clock=None, fetch_feed=None) -> dict:
    """Fetch and cache one validated same-day FF packet, or hold/skip."""
    wall = clock or _wall_now
    try:
        started = _clock(wall)
    except Exception as exc:
        return _held(f'clock_invalid: {exc}')
    issue = started.date()
    common = {'issue': issue.isoformat(), 'started_at': started.isoformat()}

    try:
        production = Path(production_root).resolve()
        v2 = Path(root).resolve()
    except OSError as exc:
        return _held(f'root_invalid: {exc}', **common)
    if production == v2 or production in v2.parents or v2 in production.parents:
        return _held('roots_not_isolated', **common)

    if issue.weekday() >= 5:
        return _skipped('weekend', **common)
    day_status = shadow.issue_day_status(issue)
    if day_status == shadow.ISSUE_CLOSED:
        return _skipped('market_closed', calendar_status=day_status, **common)
    if day_status != shadow.ISSUE_ELIGIBLE:
        return _held('calendar_unknown', calendar_status=day_status, **common)
    try:
        completed = shadow.completed_status(v2)
    except Exception as exc:
        return _held(f'shadow_state_invalid: {exc}', **common)
    if completed:
        return _skipped('shadow_completed_10_days', completed_as_of=completed.get('completed_as_of'),
                        **common)

    production_calendar = production / 'work' / 'review-inputs' / str(issue) / 'calendar.json'
    if production_calendar.exists() or production_calendar.is_symlink():
        return _skipped('production_calendar_present', **common)

    try:
        cached_path, cached_digest, cached_packet, _data = _load_cached(v2, issue)
    except FileNotFoundError:
        cached_path = None
    except Exception as exc:
        return _held(f'calendar_cache_invalid: {exc}', **common)
    if cached_path is not None:
        checked = cached_packet.get('coverage', {}).get('watch.US', {}).get('sources', [{}])[0].get('checked_at')
        return {'status': 'cached', 'reason': 'calendar_already_cached',
                'calendar_path': str(cached_path), 'calendar_sha256': cached_digest,
                'checked_at': checked, 'no_send': True, **common}

    cutoff = issue_cutoff(issue)
    if started >= cutoff:
        return _held('late_fetch_refused', cutoff=cutoff.isoformat(), **common)

    fetcher = fetch_feed or ff.fetch_feed
    try:
        result = fetcher()
        # The timestamp is the wall clock AFTER the response, never the start.
        completed_at = _clock(wall)
        if not (isinstance(result, tuple) and len(result) == 2):
            raise PrefetchError('Forex Factory fetch must return (raw_bytes, url)')
        raw, url = result
        if isinstance(raw, str):
            raw = raw.encode('utf-8')
        if not isinstance(raw, (bytes, bytearray)):
            raise PrefetchError('Forex Factory feed bytes are invalid')
        raw = bytes(raw)
        try:
            rows = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError) as exc:
            raise PrefetchError('Forex Factory feed is not valid JSON') from exc
        if not isinstance(rows, list) or not rows:
            raise PrefetchError('empty Forex Factory feed; refusing a false empty calendar')
        week_end = issue + timedelta(days=4 - issue.weekday())
        in_week = False
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                when = datetime.fromisoformat(row['date']).astimezone(ATHENS)
            except (KeyError, TypeError, ValueError):
                continue
            if issue <= when.date() <= week_end:
                in_week = True
                break
        if not in_week:
            raise PrefetchError('Forex Factory feed has no rows for the issue week; refusing a false empty calendar')
        packet = ff.build_packet(issue, raw, completed_at, url)
        # Normal edition gate: cutoff is 08:40 Athens; completion after it is
        # rejected rather than backdated to started_at.
        checked = reviewed_calendar.validate_ff_evidence(issue, packet)
        data = (json.dumps(packet, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        destination, digest = _write_cache(v2, issue, data)
        return {'status': 'prefetched', 'reason': None,
                'calendar_path': str(destination), 'calendar_sha256': digest,
                'checked_at': checked['coverage']['watch.US']['sources'][0]['checked_at'],
                'feed_sha256': packet['feed_sha256'], 'no_send': True, **common}
    except Exception as exc:
        return _held(f'calendar_fetch_failed: {" ".join(str(exc).split())[:300]}',
                     **common)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--production-root', type=Path, default=PRODUCTION_DEFAULT)
    parser.add_argument('--json', action='store_true')
    opts = parser.parse_args(argv)
    result = run(root=opts.root, production_root=opts.production_root)
    if opts.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        print(f"CALENDAR {result.get('issue', '?')} · {result.get('status')} · "
              f"{result.get('reason') or 'ok'} · no-send")
    return 0 if result.get('status') in ('prefetched', 'cached', 'skipped') else 1


if __name__ == '__main__':
    raise SystemExit(main())
