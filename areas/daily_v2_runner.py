"""v2 scheduled daily runner with durable freeze, slot dedupe and stage resume.

Schedule (Europe/Athens, international issue days):
  08:40  collect once and freeze the immutable snapshot/reviewed inputs
  08:55, 09:15, 09:45, 10:15  retry/resume only the first unfinished stage
  10:45  publication cutoff (enforced with a monotonic + wall-clock budget,
         including at rehearsal completion)

`--shadow` runs this same checkpointed pipeline in an isolated shadow state
directory, never seals live or sends, and credits the shadow ledger only on a
genuine verified rehearsal.  `--shadow-streak` validates the 10-consecutive
eligible-issue-day ledger (all-closed days and weekends skipped, missing
eligible days break, unknown calendar held, manual replays never credit).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import daily_data_pull as data
import daily_dispatch as dispatch
import daily_v2_checkpoint as checkpoint
import daily_v2_shadow as shadow
from daily_deadline import Budget, DeadlineReached, FINAL_RESERVE, PUBLICATION_CUTOFF
from daily_v2_numbers import verify_payload_file

ROOT = Path(__file__).resolve().parents[1]
STALE_SNAPSHOT = timedelta(minutes=20)
PYTHON = '.venv-daily/bin/python'
SCHEDULED_PROVENANCE = 'scheduler-v2'


def _python_for(env_root: Path) -> str:
    candidate = Path(env_root) / PYTHON
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return sys.executable


def _manual_state_root(env_root: Path, issue: date, shadow_mode: bool) -> Path:
    base = (shadow.shadow_state_root(env_root) if shadow_mode
            else Path(env_root) / 'work' / 'daily-v2-replay')
    run_id = f'{datetime.now(checkpoint.ATHENS):%Y%m%dT%H%M%S}-{os.getpid()}-{uuid.uuid4().hex[:8]}'
    return base / 'manual-replay' / str(issue) / run_id


def _clock_fn(now, clock) -> Callable[[], datetime]:
    if clock is not None:
        return lambda: checkpoint.now_athens(clock())
    if callable(now):
        return lambda: checkpoint.now_athens(now())
    if now is not None:
        fixed = checkpoint.now_athens(now)
        return lambda: fixed
    return lambda: datetime.now(checkpoint.ATHENS)


def _stale(now: datetime, started_at: str | None) -> bool:
    if not isinstance(started_at, str):
        return True
    try:
        started = datetime.fromisoformat(started_at)
    except ValueError:
        return True
    if started.utcoffset() is None:
        return True
    return now - started.astimezone(checkpoint.ATHENS) > STALE_SNAPSHOT


def _cutoff_dt(issue: date) -> datetime:
    return datetime.combine(issue, PUBLICATION_CUTOFF, checkpoint.ATHENS)


def _past_cutoff(issue: date, moment: datetime) -> bool:
    return checkpoint.now_athens(moment) >= _cutoff_dt(issue)


def _hold_reasons(issue: date, snap: dict, calendar_file: Path) -> list[str]:
    import daily_attempt
    try:
        return list(daily_attempt.hold_reasons(issue, snap, calendar_file))
    except (KeyError, TypeError, ValueError) as exc:
        return [f'Invalid snapshot evidence: {exc}']


def _result(cp: checkpoint.Checkpoint | None, state_root: Path, issue: date, slot: str | None,
            *, status: str, stage: str, reason: str | None, duplicate: bool = False,
            **extra) -> dict:
    state = cp.state if cp is not None else {}
    delivered = False
    verified = state.get('verified')
    if cp is not None and verified and isinstance(verified, dict) and verified.get('attempt_dir'):
        try:
            attempt = cp.dir / verified['attempt_dir']
            delivered = dispatch.delivery_status(attempt) == checkpoint.STATUS_DELIVERED
        except (OSError, ValueError, TypeError):
            delivered = False
    payload = {
        'schema': checkpoint.SCHEMA,
        'issue': issue.isoformat(),
        'slot': slot,
        'status': status,
        'stage': stage,
        'reason': reason,
        'duplicate': duplicate,
        'verified': verified,
        'delivered': delivered,
        'checkpoint': str(cp.dir) if cp is not None else str(checkpoint.checkpoint_dir(state_root, issue)),
    }
    if cp is not None:
        if cp.state.get('mode') == 'shadow':
            payload['shadow'] = True
            payload['ledger_eligible'] = cp.state.get('provenance') != 'manual_replay'
        if cp.state.get('provenance') == 'manual_replay':
            payload.update(manual_replay=True, ledger_eligible=False, genuine=False)
    payload.update(extra)
    if status == checkpoint.STATUS_DELIVERED:
        payload['delivered'] = True
    return payload


def _write_result(state_root: Path, issue: date, slot: str | None, result: dict) -> None:
    key = (slot or 'unscheduled').replace(':', '')
    directory = checkpoint.checkpoint_dir(state_root, issue) / 'results'
    try:
        checkpoint.atomic_write(directory / f'{key}.json',
                                (json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
                                 + '\n').encode('utf-8'))
    except OSError:
        pass


def _record_slot(cp: checkpoint.Checkpoint, slot: str, result: dict, now: datetime) -> None:
    cp.state.setdefault('slots', {})[slot] = {
        'status': result['status'],
        'stage': result['stage'],
        'reason': result.get('reason'),
        'finished_at': checkpoint.now_athens(now).isoformat(),
    }
    cp.save()
    _write_result(cp.root, cp.issue, slot, result)


def _fail(cp: checkpoint.Checkpoint, stage: str, reason: str, slot: str, now: datetime) -> dict:
    cp.mark_stage(stage, 'failed', slot=slot, now=now, reason=reason)
    cp.mark_overall(checkpoint.STATUS_HELD, stage=stage, reason=reason, now=now)
    result = _result(cp, cp.root, cp.issue, slot, status=checkpoint.STATUS_HELD,
                     stage=stage, reason=reason)
    _record_slot(cp, slot, result, now)
    return result


def _freeze_snapshot(cp: checkpoint.Checkpoint, issue: date, now: datetime, env_root: Path,
                     settings: dict, slot: str, *, shadow_mode: bool = False) -> dict | None:
    """Collect and freeze once at 08:40; failed/partial collections never freeze."""
    prepared = env_root / 'work' / 'review-inputs' / str(issue)
    snapshot_out = cp.dir / 'market-data' if shadow_mode else env_root / 'outputs' / 'market-data'
    try:
        snap_path, snap = data.collect(now, snapshot_out, settings['contracts'])
        snap_bytes = Path(snap_path).read_bytes()
    except (OSError, KeyError, TypeError, ValueError) as exc:
        return _fail(cp, 'freeze', f'collection_failed: {" ".join(str(exc).split())[:240]}',
                     slot, now)
    calendar_src = prepared / 'calendar.json'
    calendar_bytes = calendar_src.read_bytes() if calendar_src.is_file() else None
    extras = {}
    for name in ('econ', 'forward', 'dxy'):
        source = prepared / f'{name}.json'
        if source.is_file():
            extras[name] = source.read_bytes()
    reasons = _hold_reasons(issue, snap, calendar_src)
    status = snap.get('status')
    if status is not None and status != 'ok':
        reasons.append(f'collection_incomplete: snapshot status {status}')
    if _stale(now, snap.get('started_at')):
        reasons.append(f'Το στιγμιότυπο είναι παλιότερο από 20 λεπτά ({snap.get("started_at")}).')
    if reasons:
        # Keep the rejected bytes only as an audit failure, never in the
        # frozen manifest; a retry therefore cannot accept them as input.
        reason = '; '.join(reasons)
        sha = checkpoint.digest(snap_bytes)
        try:
            checkpoint.atomic_write(cp.dir / 'failed-snapshots' / f'{slot.replace(":", "")}-{sha[:12]}.json',
                                    snap_bytes)
            cp.state.setdefault('freeze_failures', []).append({
                'slot': slot, 'at': checkpoint.now_athens(now).isoformat(),
                'started_at': snap.get('started_at'), 'sha256': sha,
                'status': status, 'reason': reason})
        except OSError:
            pass
        return _fail(cp, 'freeze', reason, slot, now)
    snap_sha = cp.add_frozen('snapshot.json', snap_bytes)
    cp.state['snapshot'] = {'name': Path(snap_path).name,
                            'started_at': snap.get('started_at'),
                            'sha256': snap_sha}
    cp.add_frozen('inputs/inputs.json',
                  (json.dumps({'contracts': settings['contracts']}, ensure_ascii=False,
                              indent=2) + '\n').encode('utf-8'))
    if calendar_bytes is not None:
        cp.add_frozen('inputs/calendar.json', calendar_bytes)
    for name, extra_bytes in extras.items():
        cp.add_frozen(f'inputs/{name}.json', extra_bytes)
    cp.mark_stage('freeze', 'done', slot=slot, now=now, outcome='frozen',
                  snapshot=cp.state['snapshot'])
    cp.state['status'] = checkpoint.RUNNING
    cp.save()
    return None


def _stage_build(cp: checkpoint.Checkpoint, issue: date, now: datetime, env_root: Path,
                 slot: str) -> dict | None:
    attempt = int(cp.stage('build').get('attempts', 0)) + 1
    staging = cp.dir / 'staging' / f'build-{slot.replace(":", "")}-{attempt}'
    staging.mkdir(parents=True, exist_ok=True)
    command = [_python_for(env_root), '-B', str(env_root / 'areas' / 'make_daily.py'),
               '--collector-snapshot', str(cp.frozen_path('snapshot.json')),
               '--issue', str(issue),
               '--inputs', str(cp.frozen_path('inputs/inputs.json')),
               '--out-dir', str(staging)]
    try:
        run = subprocess.run(command, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return _fail(cp, 'build', 'market_build_timeout', slot, now)
    except OSError as exc:
        return _fail(cp, 'build', f'market_build_failed: {exc}', slot, now)
    payload = staging / f'daily-{issue}.json'
    evidence = staging / f'market-evidence-{issue}.json'
    if run.returncode != 0 or not payload.is_file() or not evidence.is_file():
        detail = ' '.join(line for line in (run.stderr or '').splitlines()
                          if 'Warning' not in line and '_prepare_regular_market_times' not in line)
        if not detail:
            detail = (run.stderr or '').strip()[-240:] or 'incomplete build'
        reason = ('market_build_failed: ' + detail[:240]) if run.returncode != 0 else (
            'market_build_incomplete: ' + detail[:240])
        return _fail(cp, 'build', reason, slot, now)
    try:
        payload_sha = cp.add_frozen(f'inputs/{payload.name}', payload.read_bytes())
        evidence_sha = cp.add_frozen(f'inputs/{evidence.name}', evidence.read_bytes())
    except checkpoint.CheckpointError as exc:
        return _fail(cp, 'build', f'build_artifact_conflict: {exc}', slot, now)
    cp.mark_stage('build', 'done', slot=slot, now=now,
                  artifacts={'payload': {'path': f'inputs/{payload.name}', 'sha256': payload_sha},
                             'evidence': {'path': f'inputs/{evidence.name}', 'sha256': evidence_sha}})
    return None


def _stage_news(cp: checkpoint.Checkpoint, issue: date, now: datetime, slot: str) -> dict | None:
    attempt = int(cp.stage('news').get('attempts', 0)) + 1
    staging = cp.dir / 'staging' / f'news-{slot.replace(":", "")}-{attempt}'
    staging.mkdir(parents=True, exist_ok=True)
    try:
        from daily_news import collect as collect_news
        packet = collect_news(str(issue), staging)
    except Exception as exc:  # noqa: BLE001 - a named failure, never an empty packet
        return _fail(cp, 'news', f'news_failed: {" ".join(str(exc).split())[:240]}', slot, now)
    news_file = staging / 'news.json'
    if not isinstance(packet, dict):
        if news_file.is_file():
            try:
                packet = json.loads(news_file.read_bytes())
            except (ValueError, UnicodeError) as exc:
                return _fail(cp, 'news', f'news_invalid_packet: {exc}', slot, now)
        else:
            return _fail(cp, 'news', 'news_missing_packet', slot, now)
    status = packet.get('status')
    if status is None:
        feeds = packet.get('feeds') or []
        bad = [f for f in feeds if isinstance(f, dict) and f.get('status') != 'ok']
        good = [f for f in feeds if isinstance(f, dict) and f.get('status') == 'ok']
        status = 'ok' if not bad else ('partial' if good else 'failed')
    if status != 'ok':
        if status == 'failed':
            return _fail(cp, 'news', 'news_failed: all feeds failed', slot, now)
        return _fail(cp, 'news', f'news_{status}: incomplete feed coverage', slot, now)
    if not news_file.is_file():
        try:
            checkpoint.atomic_write(news_file, (json.dumps(packet, ensure_ascii=False, indent=2)
                                                + '\n').encode('utf-8'))
        except OSError as exc:
            return _fail(cp, 'news', f'news_write_failed: {exc}', slot, now)
    try:
        cp.add_frozen('inputs/news.json', news_file.read_bytes())
        raw = staging / 'news'
        if raw.is_dir():
            for path in sorted(raw.rglob('*')):
                if path.is_symlink():
                    return _fail(cp, 'news', f'news_symlink_rejected: {path.name}', slot, now)
                if path.is_file():
                    cp.add_frozen(f'inputs/news/{path.relative_to(raw).as_posix()}',
                                  path.read_bytes())
    except (OSError, checkpoint.CheckpointError) as exc:
        return _fail(cp, 'news', f'news_artifact_conflict: {exc}', slot, now)
    items = packet.get('items') or []
    outcome = 'empty' if not items else 'items'
    cp.mark_stage('news', 'done', slot=slot, now=now, outcome=outcome,
                  packet_status=status, items=len(items),
                  feeds=len(packet.get('feeds') or []))
    return None


def _stage_numbers(cp: checkpoint.Checkpoint, issue: date, now: datetime, slot: str) -> dict | None:
    payload = cp.frozen_path(f'inputs/daily-{issue}.json')
    evidence = cp.frozen_path(f'inputs/market-evidence-{issue}.json')
    target = cp.frozen_path('inputs/morning-numbers.json')
    try:
        result = verify_payload_file(evidence, payload, target)
    except Exception as exc:  # noqa: BLE001 - hook failure must hold, never write
        return _fail(cp, 'numbers', f'morning_numbers_failed: {" ".join(str(exc).split())[:240]}',
                     slot, now)
    if result['status'] in ('unavailable', 'skipped'):
        cp.mark_stage('numbers', 'skipped', slot=slot, now=now, outcome=result['status'],
                      reason=result.get('reason'))
        return None
    if result['status'] != 'verified':
        detail = '; '.join(result.get('mismatches') or [])[:240]
        return _fail(cp, 'numbers', f'morning_numbers_mismatch: {detail}', slot, now)
    try:
        sha = cp.record_frozen('inputs/morning-numbers.json')
    except checkpoint.CheckpointError as exc:
        return _fail(cp, 'numbers', f'morning_numbers_artifact: {exc}', slot, now)
    cp.mark_stage('numbers', 'done', slot=slot, now=now, outcome='verified',
                  artifacts={'package': {'path': 'inputs/morning-numbers.json', 'sha256': sha}})
    return None


def _fresh_attempt_dir(cp: checkpoint.Checkpoint, slot: str) -> Path:
    parent = cp.dir / 'attempts' / slot.replace(':', '') / 'rehearsal'
    base, index = parent / str(cp.issue), 2
    while base.exists():
        base = parent.with_name(f'{parent.name}-{index}') / str(cp.issue)
        index += 1
    return base


def _deadline_reason(issue: date, moment: datetime, exc: Exception | None = None) -> str:
    if _past_cutoff(issue, moment):
        return 'cutoff_reached'
    return f'deadline_reached: {exc}' if exc is not None else 'deadline_reached'


def _shadow_genuine_record(cp: checkpoint.Checkpoint, issue: date, out: Path,
                           slot: str, started_local: datetime, finished_now: datetime,
                           media: bool, session: str, receipt_sha: str,
                           *, scheduled: bool) -> tuple[dict | None, str | None]:
    """Verify all genuine-shadow invariants without sealing/delivering."""
    issue_str = issue.isoformat()
    checks = {key: False for key in shadow.REQUIRED_CHECKS}
    links: list[str] = []
    inputs_dir = cp.dir / 'inputs'
    if inputs_dir.is_dir():
        links = [p.relative_to(inputs_dir).as_posix() for p in sorted(inputs_dir.rglob('*'))
                 if p.is_symlink()]
    calendar = cp.frozen_path('inputs/calendar.json')
    frozen = cp.state.get('frozen', {})
    input_hashes = {key: sha for key, sha in frozen.items() if key.startswith('inputs/')}
    calendar_sha = input_hashes.get('inputs/calendar.json')
    calendar_ok = (calendar.is_file() and not calendar.is_symlink()
                   and calendar_sha == shadow.file_digest(calendar))
    try:
        cp.verify_frozen()
        frozen_ok = True
    except checkpoint.CheckpointError:
        frozen_ok = False
    receipts = []
    for receipt_path in cp.dir.rglob('release-receipt.json'):
        try:
            receipts.append(json.loads(receipt_path.read_bytes()))
        except (OSError, ValueError):
            pass
    live_receipt = any(isinstance(r, dict) and r.get('status') in
                       ('live_verified', checkpoint.STATUS_VERIFIED,
                        checkpoint.STATUS_DELIVERED) for r in receipts)
    rehearsal_receipt = out / 'release-receipt.json'
    try:
        receipt_status = json.loads(rehearsal_receipt.read_bytes()).get('status')
    except (OSError, ValueError):
        receipt_status = None
    delivered = any(cp.dir.rglob('delivery-receipt.json'))
    try:
        dispatch._snapshot(out, issue_str, session, live=False)
        hashes_ok = True
    except (dispatch.ReleaseBlocked, OSError, ValueError, KeyError, TypeError):
        hashes_ok = False
    checks.update({
        'inputs_copied': bool(input_hashes) and frozen_ok,
        'inputs_immutable': frozen_ok and calendar_ok,
        'calendar_copied_regular': calendar_ok,
        'no_symlinks': not links,
        'no_media': not media,
        'no_live_receipt': not live_receipt,
        'no_delivered': not delivered,
        'hashes_verified': frozen_ok and hashes_ok,
        'rehearsal_passed': hashes_ok and receipt_status == 'rehearsal',
        'scheduled_slot': (scheduled and checkpoint.slot_for(started_local) == slot
                           and started_local.date() == issue and slot in shadow.SLOTS),
        'issue_day_matches_clock': (started_local.date() == issue
                                    and finished_now.date() == issue),
        'within_cutoff': (_cutoff_dt(issue) > started_local
                          and _cutoff_dt(issue) > finished_now),
    })
    required = shadow.REQUIRED_CHECKS if scheduled else tuple(
        key for key in shadow.REQUIRED_CHECKS if key != 'scheduled_slot')
    failed = [key for key in required if not checks.get(key)]
    if failed or not calendar_sha:
        return None, 'shadow_verification_failed: ' + ', '.join(failed or ['calendar_hash'])
    try:
        rel_dir = out.relative_to(cp.dir).as_posix()
    except ValueError:
        return None, 'shadow_verification_failed: attempt path escaped checkpoint'
    record = {
        'schema': shadow.SHADOW_SCHEMA,
        'issue': issue_str,
        'eligible': bool(scheduled and shadow.eligible_weekday(issue)),
        'provenance': 'scheduled_shadow' if scheduled else 'manual_replay',
        'manual_replay': not scheduled,
        'slot': slot,
        'started_at': started_local.isoformat(),
        'completed_at': finished_now.isoformat(),
        'recorded_at': finished_now.isoformat(),
        'status': checkpoint.STATUS_VERIFIED,
        'genuine': bool(scheduled),
        'false_pass': False,
        'sealed_live': False,
        'delivered': False,
        'media_emitted': media,
        'symlinks': links,
        'checks': checks,
        'inputs_manifest_sha256': shadow.manifest_digest(input_hashes),
        'input_hashes': input_hashes,
        'calendar_sha256': calendar_sha,
        'receipt_sha256': receipt_sha,
        'attempt_dir': rel_dir,
        'session': session,
        'reason': None,
    }
    return record, None


def _stage_rehearsal(cp: checkpoint.Checkpoint, issue: date, started_local: datetime,
                     clock: Callable[[], datetime], env_root: Path, slot: str,
                     budget: Budget, *, shadow_mode: bool = False,
                     scheduled: bool = False) -> dict:
    payload = cp.frozen_path(f'inputs/daily-{issue}.json')
    evidence = cp.frozen_path(f'inputs/market-evidence-{issue}.json')
    calendar = cp.frozen_path('inputs/calendar.json')
    entry_now = clock()
    try:
        budget.require()
    except DeadlineReached as exc:
        return _fail(cp, 'rehearsal', _deadline_reason(issue, entry_now, exc), slot, entry_now)
    slot_dir = cp.dir / 'attempts' / slot.replace(':', '')
    slot_dir.mkdir(parents=True, exist_ok=True)
    out = _fresh_attempt_dir(cp, slot)
    notes = {
        'snapshot': cp.state.get('snapshot', {}).get('name'),
        'snapshot_at': cp.state.get('snapshot', {}).get('started_at'),
        'snapshot_sha256': cp.state.get('snapshot', {}).get('sha256'),
        'checkpoint': str(cp.dir),
        'shadow': bool(shadow_mode),
    }
    from daily_attempt import Progress
    progress = Progress(slot_dir, budget)
    try:
        progress.enter('rehearsal', reserve=FINAL_RESERVE)
    except DeadlineReached as exc:
        return _fail(cp, 'rehearsal', _deadline_reason(issue, clock(), exc), slot, clock())
    captured = io.StringIO()
    try:
        from daily_rehearsal import run as rehearsal_run
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            rehearsal_run(payload, evidence, calendar, out, extra_notes=notes, progress=progress)
    except DeadlineReached as exc:
        moment = clock()
        return _fail(cp, 'rehearsal', _deadline_reason(issue, moment, exc), slot, moment)
    except Exception as exc:  # noqa: BLE001 - keep a named held stage
        moment = clock()
        if _past_cutoff(issue, moment):
            return _fail(cp, 'rehearsal', 'cutoff_reached', slot, moment)
        return _fail(cp, 'rehearsal',
                     f'rehearsal_failed: {" ".join(str(exc).split())[:240]}', slot, moment)
    log_text = captured.getvalue()
    try:
        (slot_dir / f'rehearsal-{slot.replace(":", "")}.log').write_text(log_text, encoding='utf-8')
    except OSError:
        pass
    # Completion time is the real clock, not the attempt's start time.
    finished_now = clock()
    if _past_cutoff(issue, finished_now):
        return _fail(cp, 'rehearsal', 'cutoff_reached', slot, finished_now)
    try:
        budget.require()
    except DeadlineReached as exc:
        return _fail(cp, 'rehearsal', _deadline_reason(issue, finished_now, exc), slot, finished_now)
    try:
        market = json.loads((out / 'market.json').read_bytes())
        session = market['session']
        if not isinstance(session, str):
            raise ValueError('invalid session')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return _fail(cp, 'rehearsal', f'rehearsal_result_invalid: {exc}', slot, finished_now)
    if shadow_mode:
        media = any('MEDIA:' in line for line in log_text.splitlines())
        rehearsal_receipt = out / 'release-receipt.json'
        try:
            receipt_sha = shadow.file_digest(rehearsal_receipt)
        except OSError as exc:
            return _fail(cp, 'rehearsal', f'shadow_receipt_missing: {exc}', slot, finished_now)
        record, why = _shadow_genuine_record(
            cp, issue, out, slot, started_local, finished_now, media, session, receipt_sha,
            scheduled=scheduled)
        if record is None:
            return _fail(cp, 'rehearsal', why or 'shadow_verification_failed', slot, finished_now)
        if scheduled:
            try:
                stored = shadow.append_genuine(env_root, record)
            except (shadow.ShadowError, OSError, ValueError) as exc:
                return _fail(cp, 'rehearsal', f'shadow_ledger_failed: {exc}', slot, finished_now)
        else:
            stored = record
        rel_dir = record['attempt_dir']
        verified = {'attempt_dir': rel_dir, 'receipt_sha256': receipt_sha,
                    'session': session, 'status': checkpoint.STATUS_VERIFIED,
                    'delivered': False, 'shadow': True,
                    'verified_at': finished_now.isoformat()}
        cp.mark_stage('rehearsal', 'done', slot=slot, now=finished_now,
                      outcome='shadow_verified' if scheduled else 'shadow_manual_replay',
                      attempt_dir=rel_dir,
                      receipt_sha256=receipt_sha, session=session)
        cp.mark_overall(checkpoint.STATUS_VERIFIED, stage='rehearsal', reason=None,
                        now=finished_now, verified=verified, shadow_record=stored)
        result = _result(cp, cp.root, issue, slot, status=checkpoint.STATUS_VERIFIED,
                         stage='rehearsal', reason=None, shadow=True,
                         genuine=bool(scheduled),
                         manual_replay=not scheduled,
                         ledger_eligible=bool(scheduled))
        _record_slot(cp, slot, result, finished_now)
        return result
    try:
        receipt = dispatch.record_verified(out, issue.isoformat(), session, finished_now, notes=notes)
    except (dispatch.ReleaseBlocked, OSError, ValueError, KeyError, TypeError) as exc:
        return _fail(cp, 'rehearsal',
                     f'verification_failed: {" ".join(str(exc).split())[:240]}',
                     slot, finished_now)
    try:
        rel_dir = out.relative_to(cp.dir).as_posix()
        receipt_sha = checkpoint.digest(receipt.read_bytes())
    except (OSError, ValueError) as exc:
        return _fail(cp, 'rehearsal', f'verified_receipt_unreadable: {exc}', slot, finished_now)
    verified = {'attempt_dir': rel_dir, 'receipt_sha256': receipt_sha,
                'session': session, 'status': checkpoint.STATUS_VERIFIED,
                'delivered': False, 'verified_at': finished_now.isoformat()}
    cp.mark_stage('rehearsal', 'done', slot=slot, now=finished_now, outcome='verified',
                  attempt_dir=rel_dir, receipt_sha256=receipt_sha, session=session)
    cp.mark_overall(checkpoint.STATUS_VERIFIED, stage='rehearsal', reason=None,
                    now=finished_now, verified=verified)
    result = _result(cp, cp.root, issue, slot, status=checkpoint.STATUS_VERIFIED,
                     stage='rehearsal', reason=None)
    _record_slot(cp, slot, result, finished_now)
    return result


def _verify_stage_artifacts(cp: checkpoint.Checkpoint, stage: str) -> None:
    """Frozen hashes already cover stage outputs, so only presence is checked."""
    if stage == 'build':
        for name in (f'daily-{cp.issue}.json', f'market-evidence-{cp.issue}.json'):
            path = cp.frozen_path(f'inputs/{name}')
            if not path.is_file():
                raise checkpoint.CheckpointError(f'build artifact missing: inputs/{name}')


def _shadow_result_from_existing(state_root: Path, issue: date, slot: str,
                                 record: dict) -> dict:
    verified = {'attempt_dir': record.get('attempt_dir'),
                'receipt_sha256': record.get('receipt_sha256'),
                'session': record.get('session'), 'status': checkpoint.STATUS_VERIFIED,
                'delivered': False, 'shadow': True,
                'verified_at': record.get('completed_at')}
    result = _result(None, state_root, issue, slot, status=checkpoint.STATUS_VERIFIED,
                     stage='rehearsal', reason=None, duplicate=True,
                     already_verified=True, shadow=True, genuine=True,
                     manual_replay=False, ledger_eligible=True)
    result['verified'] = verified
    _write_result(state_root, issue, slot, result)
    return result


def _run_locked(env_root: Path, state_root: Path, issue: date, started_local: datetime,
                slot: str, clock: Callable[[], datetime], budget: Budget,
                shadow_mode: bool, scheduled: bool = False) -> dict:
    if shadow_mode and scheduled:
        record = shadow.genuine_for_issue(env_root, issue)
        if record is not None:
            return _shadow_result_from_existing(state_root, issue, slot, record)
    if not checkpoint.Checkpoint.exists(state_root, issue):
        if slot != checkpoint.FREEZE_SLOT:
            result = _result(None, state_root, issue, slot, status=checkpoint.STATUS_HELD,
                             stage='freeze', reason='checkpoint_missing',
                             **({} if scheduled else {'manual_replay': True,
                                                      'ledger_eligible': False,
                                                      'genuine': False}))
            _write_result(state_root, issue, slot, result)
            return result
        cp = checkpoint.Checkpoint.create(state_root, issue, started_local)
        if shadow_mode:
            cp.state['mode'] = 'shadow'
        if not scheduled:
            cp.state['provenance'] = 'manual_replay'
        cp.save()
    else:
        try:
            cp = checkpoint.Checkpoint.load(state_root, issue)
        except checkpoint.CheckpointError as exc:
            result = _result(None, state_root, issue, slot, status=checkpoint.STATUS_HELD,
                             stage='checkpoint', reason=f'checkpoint_corrupt: {exc}')
            _write_result(state_root, issue, slot, result)
            return result
        if shadow_mode and cp.state.get('mode') != 'shadow':
            cp.state['mode'] = 'shadow'
            cp.save()
    try:
        cp.verify_frozen()
    except checkpoint.CheckpointError as exc:
        now = clock()
        reason = f'checkpoint_corrupt: {exc}'
        cp.mark_overall(checkpoint.STATUS_HELD, stage='checkpoint', reason=reason, now=now)
        result = _result(cp, state_root, issue, slot, status=checkpoint.STATUS_HELD,
                         stage='checkpoint', reason=reason)
        _record_slot(cp, slot, result, now)
        return result
    prior = cp.state.get('slots', {}).get(slot)
    if isinstance(prior, dict):
        return _result(cp, state_root, issue, slot,
                       status=prior.get('status', checkpoint.STATUS_HELD),
                       stage=prior.get('stage', cp.state.get('stage', 'start')),
                       reason=prior.get('reason'), duplicate=True,
                       already_recorded=True,
                       **( {'shadow': True} if shadow_mode else {}))
    if cp.state.get('status') in (checkpoint.STATUS_VERIFIED, checkpoint.STATUS_DELIVERED) \
            and cp.first_pending() is None:
        status = cp.state['status']
        verified = cp.state.get('verified') or {}
        if isinstance(verified, dict) and verified.get('attempt_dir'):
            receipt = cp.dir / verified['attempt_dir'] / 'release-receipt.json'
            try:
                receipt_ok = (receipt.is_file() and not receipt.is_symlink()
                              and checkpoint.file_digest(receipt) == verified.get('receipt_sha256'))
            except OSError:
                receipt_ok = False
            if not receipt_ok:
                now = clock()
                reason = 'checkpoint_corrupt: verified receipt is missing or changed'
                cp.mark_overall(checkpoint.STATUS_HELD, stage='checkpoint', reason=reason, now=now)
                result = _result(cp, state_root, issue, slot, status=checkpoint.STATUS_HELD,
                                 stage='checkpoint', reason=reason)
                _record_slot(cp, slot, result, now)
                return result
        if shadow_mode and scheduled:
            stored = cp.state.get('shadow_record')
            if not isinstance(stored, dict) or not shadow.record_is_genuine(stored):
                now = clock()
                reason = 'shadow_ledger_missing_record'
                return _fail(cp, 'rehearsal', reason, slot, now)
            try:
                shadow.append_genuine(env_root, stored)
            except (shadow.ShadowError, OSError, ValueError) as exc:
                now = clock()
                return _fail(cp, 'rehearsal', f'shadow_ledger_failed: {exc}', slot, now)
        now = clock()
        result = _result(cp, state_root, issue, slot, status=status, stage='rehearsal',
                         reason=None, duplicate=True, already_verified=True,
                         **({'shadow': True, 'genuine': scheduled,
                             'manual_replay': not scheduled,
                             'ledger_eligible': bool(shadow_mode and scheduled)}
                            if shadow_mode else {}))
        _record_slot(cp, slot, result, now)
        return result
    for stage in checkpoint.STAGES:
        info = cp.stage(stage)
        if info.get('status') in ('done', 'skipped'):
            try:
                _verify_stage_artifacts(cp, stage)
            except checkpoint.CheckpointError as exc:
                return _fail(cp, 'checkpoint', f'checkpoint_corrupt: {exc}', slot, clock())
            continue
        now = clock()
        try:
            budget.require()
        except DeadlineReached as exc:
            return _fail(cp, stage, _deadline_reason(issue, now, exc), slot, now)
        if stage == 'freeze':
            # A failed freeze never published frozen bytes; the next slot
            # retries collection rather than accepting the rejected snapshot.
            try:
                settings = json.loads((env_root / 'assets' / 'market-futures.json').read_bytes())
            except (OSError, ValueError) as exc:
                return _fail(cp, 'freeze', f'configuration_failed: {exc}', slot, now)
            held = _freeze_snapshot(cp, issue, now, env_root, settings, slot,
                                    shadow_mode=shadow_mode)
            if held is not None:
                return held
            continue
        if stage == 'build':
            held = _stage_build(cp, issue, now, env_root, slot)
        elif stage == 'news':
            held = _stage_news(cp, issue, now, slot)
        elif stage == 'numbers':
            held = _stage_numbers(cp, issue, now, slot)
        elif stage == 'rehearsal':
            return _stage_rehearsal(cp, issue, started_local, clock, env_root, slot,
                                    budget, shadow_mode=shadow_mode, scheduled=scheduled)
        else:  # pragma: no cover - guarded by STAGES
            raise checkpoint.CheckpointError(f'unknown stage: {stage}')
        if held is not None:
            return held
    if cp.state.get('status') != checkpoint.STATUS_VERIFIED:
        now = clock()
        cp.mark_overall(checkpoint.STATUS_VERIFIED, stage='rehearsal', reason=None, now=now)
    result = _result(cp, state_root, issue, slot,
                     status=cp.state.get('status', checkpoint.STATUS_VERIFIED),
                     stage='rehearsal', reason=None,
                     **( {'shadow': True} if shadow_mode else {}))
    _record_slot(cp, slot, result, clock())
    return result


def run_scheduled(now=None, *, root: Path | None = None, clock=None,
                  monotonic: Callable[[], float] | None = None,
                  shadow_mode: bool = False, provenance: str | None = None,
                  scheduled: bool = False) -> dict:
    """Run the slot for `now`; returns a held/verified result, never sends.

    `scheduled` mode requires explicit scheduler provenance (the wrapper or
    scheduler passes provenance=SCHEDULED_PROVENANCE); everything else is an
    isolated manual replay, never ledger-eligible and never touching real state.
    """
    env_root = Path(root) if root is not None else Path(ROOT)
    is_scheduled = bool(scheduled or provenance == SCHEDULED_PROVENANCE)
    clock_fn = _clock_fn(now, clock)
    mono_fn = monotonic if monotonic is not None else time.monotonic
    try:
        local = clock_fn()
    except Exception as exc:  # noqa: BLE001
        raise checkpoint.CheckpointError(str(exc)) from exc
    issue = local.date()
    state_root = (shadow.shadow_state_root(env_root) if shadow_mode else env_root) \
        if is_scheduled else _manual_state_root(env_root, issue, shadow_mode)
    mode_flags = {}
    if shadow_mode:
        mode_flags['shadow'] = True
    if not is_scheduled:
        mode_flags.update(manual_replay=True, ledger_eligible=False, genuine=False)
    elif shadow_mode:
        mode_flags['ledger_eligible'] = True
    try:
        checkpoint.validate_window(local)
    except checkpoint.CheckpointError as exc:
        reason = 'outside_window' if str(exc) != 'weekend' else 'weekend'
        result = _result(None, state_root, issue, checkpoint.slot_for(local),
                         status=checkpoint.STATUS_HELD, stage='start', reason=reason,
                         detail=str(exc), **mode_flags)
        _write_result(state_root, issue, checkpoint.slot_for(local), result)
        return result
    slot = checkpoint.slot_for(local)
    if slot is None:
        result = _result(None, state_root, issue, None, status=checkpoint.STATUS_HELD,
                         stage='start', reason='outside_slot',
                         allowed_slots=list(checkpoint.SLOTS), **mode_flags)
        _write_result(state_root, issue, None, result)
        return result
    if shadow_mode and is_scheduled:
        day_status = shadow.issue_day_status(issue)
        if day_status != shadow.ISSUE_ELIGIBLE:
            reason = ('market_closed' if day_status == shadow.ISSUE_CLOSED
                      else 'calendar_unknown')
            flags: dict = dict(mode_flags)
            flags.update(ledger_eligible=False, eligible=False, genuine=False,
                         calendar_status=day_status)
            result = _result(None, state_root, issue, slot,
                             status=checkpoint.STATUS_HELD, stage='schedule',
                             reason=reason, **flags)
            _write_result(state_root, issue, slot, result)
            return result
        completed = shadow.completed_status(env_root)
        if completed:
            flags = dict(mode_flags)
            flags.update(ledger_eligible=False, completed=True,
                         ten_consecutive=True, already_completed=True)
            result = _result(None, state_root, issue, slot,
                             status=checkpoint.STATUS_VERIFIED, stage='completed',
                             reason='shadow_completed_10_days', duplicate=True,
                             completed_as_of=completed['completed_as_of'], **flags)
            _write_result(state_root, issue, slot, result)
            return result
    try:
        budget = Budget.for_window(local, now=clock_fn, monotonic=mono_fn)
    except DeadlineReached as exc:
        result = _result(None, state_root, issue, slot, status=checkpoint.STATUS_HELD,
                         stage='start', reason='outside_window', detail=str(exc), **mode_flags)
        _write_result(state_root, issue, slot, result)
        return result
    try:
        with checkpoint.IssueLock(checkpoint.checkpoint_dir(state_root, issue)):
            result = _run_locked(env_root, state_root, issue, local, slot, clock_fn,
                                 budget, shadow_mode, scheduled=is_scheduled)
    except checkpoint.LockBusy:
        result = _result(None, state_root, issue, slot, status=checkpoint.STATUS_HELD,
                         stage='lock', reason='locked', **mode_flags)
        _write_result(state_root, issue, slot, result)
    for key, value in mode_flags.items():
        if key == 'shadow':
            result.setdefault('shadow', True)
        elif key == 'ledger_eligible' and is_scheduled and shadow_mode:
            result.setdefault('ledger_eligible', True)
        elif key in ('manual_replay', 'genuine') or not is_scheduled:
            result.setdefault(key, value)
    return result


def scheduled_main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--now', help='timezone-aware ISO time (offline/manual replay only)')
    parser.add_argument('--root', type=Path, help='repository root override')
    parser.add_argument('--scheduled', action='store_true',
                        help='explicit scheduler provenance required for scheduled mode')
    parser.add_argument('--shadow', action='store_true',
                        help='run the same checkpointed pipeline in no-seal/no-send shadow mode')
    parser.add_argument('--shadow-streak', action='store_true',
                        help='validate the 10-consecutive eligible-issue-day shadow ledger')
    parser.add_argument('--as-of', help='streak reference date YYYY-MM-DD')
    parser.add_argument('--json', action='store_true', help='print the result object as JSON')
    args = parser.parse_args(argv)
    if args.shadow_streak:
        status = shadow.streak_status(args.root, as_of=args.as_of)
        if args.json:
            print(json.dumps(status, ensure_ascii=False, sort_keys=True))
        else:
            print(f"SHADOW STREAK {status['streak']}/10 · "
                  f"ten_consecutive={status['ten_consecutive']} · "
                  f"missing={','.join(status.get('missing', [])) or '—'} · "
                  f"{','.join(status['days'][-10:]) if status['days'] else '—'}")
        return 0 if status['ten_consecutive'] else 1
    now = datetime.fromisoformat(args.now) if args.now else None
    if now is not None and now.tzinfo is None:
        now = now.replace(tzinfo=checkpoint.ATHENS)
    # --now is always manual/replay; only an explicit scheduler invocation
    # without a fixed replay clock is scheduled.
    is_scheduled = bool(args.scheduled and args.now is None)
    result = run_scheduled(now, root=args.root, shadow_mode=args.shadow,
                           provenance=SCHEDULED_PROVENANCE if is_scheduled else None,
                           scheduled=is_scheduled)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        title = f"Διεθνείς Αγορές · {result['issue'][8:10]}/{result['issue'][5:7]}"
        prefix = 'SHADOW ' if args.shadow else ('MANUAL ' if not is_scheduled else '')
        if result['status'] == checkpoint.STATUS_VERIFIED:
            print(f"{prefix}{title} — Επαληθευμένη έκδοση (χωρίς αποστολή) · {result['slot']}.")
        elif result['status'] == checkpoint.STATUS_DELIVERED:
            print(f"{prefix}{title} — Παραδόθηκε · {result['slot']}.")
        else:
            print(f"{prefix}{title} — Δημοσίευση σε αναμονή [{result['stage']}] "
                  f"{result.get('reason') or ''} ({result.get('slot') or '—'}).")
    if args.shadow:
        return 0 if result['status'] == checkpoint.STATUS_VERIFIED \
            and not result.get('manual_replay') else 1
    return 0


if __name__ == '__main__':
    raise SystemExit(scheduled_main())
