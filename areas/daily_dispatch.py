"""Seal an already-verified daily report and recheck its bytes before delivery.

This boundary verifies identity and integrity, not market-data semantics. Only
call record_release after running evidence, editor and PDF checks in-process.
The tests use rehearsals to exercise the boundary without sending any message.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import date, datetime, time
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from daily_deadline import PUBLICATION_CUTOFF, WINDOW_START

ATHENS = ZoneInfo('Europe/Athens')
EDITOR = ['gpt-6.2-sol', 'openai-codex', 'high']
RECEIPT = 'release-receipt.json'


class ReleaseBlocked(ValueError):
    """Never attach a PDF on this path."""


def _read(root: Path, name: str) -> bytes:
    path = root / name
    try:
        if path.resolve(strict=True) != path or not path.is_file():
            raise ReleaseBlocked(f'not a regular attempt artifact: {name}')
        return path.read_bytes()
    except (OSError, RuntimeError) as error:
        raise ReleaseBlocked(f'artifact unavailable: {name}') from error


def _object(raw: bytes, name: str) -> dict:
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise ReleaseBlocked(f'invalid JSON: {name}') from error
    if not isinstance(value, dict):
        raise ReleaseBlocked(f'expected a JSON object: {name}')
    return value


def _root(root: Path) -> Path:
    root = root.absolute()
    if root.resolve() != root or any(c in str(root) for c in '\r\n'):
        raise ReleaseBlocked('invalid attempt directory')
    return root


def _clock(now: datetime) -> datetime:
    if now.utcoffset() is None:
        raise ReleaseBlocked('publication clock is missing its timezone')
    return now.astimezone(ATHENS)


def _window(issue: str, now: datetime) -> None:
    if (now.date().isoformat() != issue or now.weekday() >= 5
            or not WINDOW_START <= now.time() <= PUBLICATION_CUTOFF):
        raise ReleaseBlocked('outside the live publication window in Athens')


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _curve_only_treasury(evidence: dict) -> None:
    rates = evidence.get('rates')
    sources = rates.get('sources') if isinstance(rates, dict) else None
    try:
        if isinstance(sources, list) and sources and all(isinstance(url, str) and url.isascii() for url in sources):
            if all((parts.scheme, parts.netloc) == ('https', 'home.treasury.gov')
                   and parts.path.startswith('/resource-center/data-chart-center/interest-rates/')
                   for parts in map(urlsplit, sources)):
                return
    except ValueError:
        pass
    raise ReleaseBlocked('live yield curve requires the official Treasury CSV source')


def _snapshot(root: Path, issue: str, session: str, *, live: bool) -> dict[str, str]:
    try:
        if date.fromisoformat(issue).isoformat() != issue or date.fromisoformat(session).isoformat() != session or session >= issue:
            raise ValueError('date order')
    except (TypeError, ValueError) as error:
        raise ReleaseBlocked('invalid edition and covered-session dates') from error
    if root.name != issue:
        raise ReleaseBlocked('attempt path is not keyed to the issue')
    fact = f'daily-{issue}.json'
    files = [fact, 'market.json', 'calendar.json']
    internal = [fact, f'omen-daily-{issue}.pdf', 'editor-prompt.txt', 'editor-response.txt']
    editor_receipt = 'editor-review/receipt.json'
    names = [*files, editor_receipt, *(f'editor-review/{name}' for name in internal)]
    data = {name: _read(root, name) for name in names}
    hashes = {name: _digest(raw) for name, raw in data.items()}
    for name in (fact, f'editor-review/{fact}'):
        value = _object(data[name], name)
        if (value.get('issue_date'), value.get('report_date')) != (issue, session):
            raise ReleaseBlocked(f'issue/session mismatch: {name}')
    for name in ('market.json', 'calendar.json'):
        value = _object(data[name], name)
        if (value.get('issue'), value.get('session')) != (issue, session):
            raise ReleaseBlocked(f'issue/session mismatch: {name}')
        if live and name == 'market.json':
            _curve_only_treasury(value)
    edited = _object(data[editor_receipt], editor_receipt)
    declared = edited.get('hashes')
    if not isinstance(declared, dict) or not set(internal) <= set(declared):
        raise ReleaseBlocked('editor receipt does not declare the mandatory artifacts')
    verified = {}
    for name, digest in declared.items():
        parts = PurePosixPath(name).parts if isinstance(name, str) else ()
        if len(parts) != 1 or parts[0] in ('', '.', '..') or not isinstance(digest, str):
            raise ReleaseBlocked(f'editor receipt declares an invalid artifact: {name!r}')
        raw = _read(root, f'editor-review/{name}')
        if _digest(raw) != digest:
            raise ReleaseBlocked(f'editor receipt hash differs: {name}')
        verified[f'editor-review/{name}'] = digest
    if (edited.get('status') != 'review_only' or edited.get('pdf_gate') != 'passed'
            or edited.get('editor_requested') != EDITOR
            or edited.get('source_payload_sha256') != hashes[fact]
            or (edited.get('issue'), edited.get('session')) != (issue, session)):
        raise ReleaseBlocked('editor or PDF receipt does not match the attempt')
    return hashes | verified


def record_release(root: Path, issue: str, session: str, now: datetime, *, live: bool,
                   notes: dict | None = None) -> Path:
    """Seal checked files without replacing any existing receipt."""
    if not isinstance(live, bool):
        raise ReleaseBlocked('release mode must be an explicit boolean')
    root, stamp = _root(root), _clock(now)
    if live:
        _window(issue, stamp)
    hashes = _snapshot(root, issue, session, live=live)
    receipt = root / RECEIPT
    result = {'schema': 1, 'status': 'live_verified' if live else 'rehearsal',
              'issue': issue, 'session': session, 'verified_at': stamp.isoformat(), 'sha256': hashes}
    if notes:
        result['notes'] = notes
    path = None
    try:
        existing = root / RECEIPT
        if existing.exists():
            # A rehearsal may be upgraded to a live release only when it seals the
            # same issue, session and bytes; a live or foreign receipt is final.
            prior = _object(existing.read_bytes(), RECEIPT)
            if (not live or prior.get('status') != 'rehearsal' or prior.get('issue') != issue
                    or prior.get('session') != session or prior.get('sha256') != hashes):
                raise ReleaseBlocked('release receipt could not be created without overwriting')
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as staging:
            path = Path(staging.name)
            staging.write((json.dumps(result, indent=2, sort_keys=True) + '\n').encode('utf-8'))
            staging.flush()
            os.fsync(staging.fileno())
        if existing.exists():
            os.replace(path, receipt)
        else:
            os.link(path, receipt)
    except OSError as error:
        raise ReleaseBlocked('release receipt could not be created without overwriting') from error
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
    return receipt


def delivery_message(root: Path, now: datetime) -> str:
    """Return the only attachable message; a gate failure yields no MEDIA line."""
    root, stamp = _root(root), _clock(now)
    receipt = _object(_read(root, RECEIPT), RECEIPT)
    if receipt.get('schema') != 1 or receipt.get('status') != 'live_verified':
        raise ReleaseBlocked('not a verified live release')
    issue, session = receipt.get('issue'), receipt.get('session')
    if not isinstance(issue, str) or not isinstance(session, str):
        raise ReleaseBlocked('missing edition or covered-session date')
    _window(issue, stamp)
    try:
        verified = _clock(datetime.fromisoformat(receipt['verified_at']))
    except (KeyError, TypeError, ValueError) as error:
        raise ReleaseBlocked('invalid release verification time') from error
    _window(issue, verified)
    if verified > stamp or _snapshot(root, issue, session, live=True) != receipt.get('sha256'):
        raise ReleaseBlocked('release receipt and current bytes differ')
    pdf = root / 'editor-review' / f'omen-daily-{issue}.pdf'
    return f'Διεθνείς Αγορές · Ημερήσια Ενημέρωση · {issue[8:10]}/{issue[5:7]}\nMEDIA:{pdf}'


# --- v2 status boundary ---------------------------------------------------
# These add a verified -> delivered lifecycle without changing the legacy
# live_verified/rehearsal receipt semantics above.  Verification never
# delivers; delivery needs an explicit acknowledgment from the caller.
STATUS_VERIFIED = 'verified'
STATUS_HELD = 'held'
STATUS_DELIVERED = 'delivered'
DELIVERY_RECEIPT = 'delivery-receipt.json'


def _write_receipt(root: Path, result: dict, *, upgrade_from_rehearsal: bool) -> Path:
    receipt = root / RECEIPT
    staging = None
    try:
        existing = root / RECEIPT
        if existing.exists():
            prior = _object(existing.read_bytes(), RECEIPT)
            same_content = (prior.get('issue') == result['issue']
                            and prior.get('session') == result['session']
                            and prior.get('sha256') == result['sha256'])
            if same_content and prior.get('status') == result['status']:
                return existing
            if not (upgrade_from_rehearsal and prior.get('status') == 'rehearsal'
                    and same_content):
                raise ReleaseBlocked('release receipt could not be created without overwriting')
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as handle:
            staging = Path(handle.name)
            handle.write((json.dumps(result, indent=2, sort_keys=True) + '\n').encode('utf-8'))
            handle.flush()
            os.fsync(handle.fileno())
        if existing.exists():
            os.replace(staging, receipt)
        else:
            os.link(staging, receipt)
    except OSError as error:
        raise ReleaseBlocked('release receipt could not be created without overwriting') from error
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)
    return receipt


def record_verified(root: Path, issue: str, session: str, now: datetime, *,
                    notes: dict | None = None) -> Path:
    """Seal verified (never live/delivered) bytes after all gates passed."""
    root, stamp = _root(root), _clock(now)
    _window(issue, stamp)
    hashes = _snapshot(root, issue, session, live=True)
    result = {'schema': 1, 'status': STATUS_VERIFIED, 'issue': issue,
              'session': session, 'verified_at': stamp.isoformat(), 'sha256': hashes}
    if notes:
        result['notes'] = notes
    return _write_receipt(root, result, upgrade_from_rehearsal=True)


def record_delivery(root: Path, now: datetime, ack: dict) -> Path:
    """Record an explicit delivery acknowledgment for a verified edition."""
    root, stamp = _root(root), _clock(now)
    if not isinstance(ack, dict) or not ack or not any(
            isinstance(v, (str, int, float, bool)) and v not in ('', False) for v in ack.values()):
        raise ReleaseBlocked('delivery requires an explicit acknowledgment')
    if not ack.get('message_id') and not ack.get('acknowledgment') and not ack.get('confirmed'):
        raise ReleaseBlocked('delivery acknowledgment needs a message_id or confirmation')
    receipt = _object(_read(root, RECEIPT), RECEIPT)
    if receipt.get('status') != STATUS_VERIFIED or receipt.get('schema') != 1:
        raise ReleaseBlocked('only a verified edition can be marked delivered')
    issue, session = receipt.get('issue'), receipt.get('session')
    if not isinstance(issue, str) or not isinstance(session, str):
        raise ReleaseBlocked('missing edition or covered-session date')
    _window(issue, stamp)
    try:
        verified = _clock(datetime.fromisoformat(receipt['verified_at']))
    except (KeyError, TypeError, ValueError) as error:
        raise ReleaseBlocked('invalid verification time') from error
    if verified > stamp:
        raise ReleaseBlocked('delivery precedes verification')
    if _snapshot(root, issue, session, live=True) != receipt.get('sha256'):
        raise ReleaseBlocked('release receipt and current bytes differ')
    target = root / DELIVERY_RECEIPT
    if target.exists():
        raise ReleaseBlocked('delivery receipt already exists')
    result = {'schema': 1, 'status': STATUS_DELIVERED, 'issue': issue,
              'session': session, 'verified_at': verified.isoformat(),
              'delivered_at': stamp.isoformat(), 'sha256': receipt.get('sha256'),
              'acknowledgment': ack}
    fd, temp = tempfile.mkstemp(dir=root, prefix='.delivery-')
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write((json.dumps(result, indent=2, sort_keys=True) + '\n').encode('utf-8'))
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp, target)
        except FileExistsError as error:
            raise ReleaseBlocked('delivery receipt already exists') from error
    except OSError as error:
        raise ReleaseBlocked('delivery receipt could not be created') from error
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass
    return target


def delivery_status(root: Path) -> str:
    """Return held/verified/delivered for a v2 attempt directory."""
    root = _root(root)
    try:
        receipt = _object(_read(root, RECEIPT), RECEIPT)
    except ReleaseBlocked:
        return STATUS_HELD
    if receipt.get('status') == STATUS_DELIVERED:
        return STATUS_DELIVERED
    if receipt.get('status') not in (STATUS_VERIFIED, 'live_verified'):
        return STATUS_HELD
    target = root / DELIVERY_RECEIPT
    if not target.exists():
        return STATUS_VERIFIED
    try:
        delivery = _object(_read(root, DELIVERY_RECEIPT), DELIVERY_RECEIPT)
        ack = delivery.get('acknowledgment')
        if (delivery.get('schema') != 1 or delivery.get('status') != STATUS_DELIVERED
                or delivery.get('issue') != receipt.get('issue')
                or delivery.get('session') != receipt.get('session')
                or delivery.get('sha256') != receipt.get('sha256')
                or not isinstance(ack, dict) or not ack):
            return STATUS_VERIFIED
    except ReleaseBlocked:
        return STATUS_VERIFIED
    return STATUS_DELIVERED
