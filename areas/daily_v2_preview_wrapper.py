"""Private Telegram preview around the scheduled v2 shadow wrapper.

The shadow pipeline remains the only producer and remains no-live/no-send.
This wrapper only turns a genuine, scheduled, same-day verified shadow entry
(ledger record + rehearsal receipt + PDF hash re-verified here) into one
explicit private preview per issue day, after atomically copying the PDF to
``outputs/<issue>/v2-preview/``.  Success prints exactly the Greek caption and
one ``MEDIA:`` line; every other outcome prints nothing and keeps diagnostics
in a private log under ``work/daily-v2-preview/``.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import io
import json
import os
import tempfile
import traceback
import uuid
from datetime import date, datetime
from pathlib import Path

import daily_dispatch as dispatch
import daily_v2_checkpoint as checkpoint
import daily_v2_shadow as shadow
import daily_v2_shadow_wrapper as shadow_wrapper

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_DEFAULT = shadow_wrapper.PRODUCTION_DEFAULT
PREVIEW_DIR = 'v2-preview'
STATE_DIR = Path('work') / 'daily-v2-preview'
CAPTION_TEMPLATE = 'OMEN V2 · Δοκιμαστική έκδοση · {day}'


class PreviewRejected(ValueError):
    """The ledger, receipt or PDF could not be verified for preview."""


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_digest(path: Path) -> str:
    return _digest(Path(path).read_bytes())


def _private_dir(path: Path) -> Path:
    path = Path(path)
    if path.is_symlink():
        raise PreviewRejected('private preview directory must not be a symlink')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def state_root(root: Path) -> Path:
    return Path(root) / STATE_DIR


def lock_path(root: Path, issue: str) -> Path:
    return state_root(root) / 'locks' / f'{issue}.lock'


def marker_path(root: Path, issue: str) -> Path:
    return state_root(root) / 'emitted' / f'{issue}.json'


def preview_pdf_path(root: Path, issue: str) -> Path:
    return Path(root) / 'outputs' / issue / PREVIEW_DIR / f'omen-daily-{issue}.pdf'


def caption_for(issue_day: date) -> str:
    return CAPTION_TEMPLATE.format(day=issue_day.strftime('%d/%m'))


def _current_time() -> datetime:
    """Live scheduled clock; there is deliberately no CLI clock override."""
    return checkpoint.now_athens(None)


class _Diagnostics:
    """Append-only private diagnostics for one invocation (never stdout)."""

    def __init__(self, root: Path, issue: str):
        directory = _private_dir(state_root(root) / 'logs')
        stamp = datetime.now().astimezone().strftime('%Y%m%dT%H%M%S')
        name = f'{issue}-{stamp}-{os.getpid()}-{uuid.uuid4().hex[:8]}.log'
        self.path = directory / name
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self._handle = os.fdopen(fd, 'w', encoding='utf-8')

    def write(self, text: str) -> None:
        if self._handle is not None:
            self._handle.write(text if text.endswith('\n') else text + '\n')
            self._handle.flush()

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._handle.flush()
                os.fsync(self._handle.fileno())
            finally:
                self._handle.close()
                self._handle = None


def _acquire_lock(path: Path) -> int | None:
    _private_dir(path.parent)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    os.ftruncate(fd, 0)
    os.write(fd, f'{os.getpid()}\n'.encode('ascii'))
    return fd


def _release_lock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _regular_file(path: Path, base: Path) -> Path:
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise PreviewRejected(f'not a regular file: {path.name}')
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(Path(base).resolve()):
        raise PreviewRejected(f'path escapes its directory: {path.name}')
    if resolved != path.absolute():
        raise PreviewRejected(f'path contains a symlink: {path.name}')
    return path


def _read_regular(path: Path, base: Path) -> bytes:
    return _regular_file(path, base).read_bytes()


def verify_ledger_and_artifacts(root: Path, issue: str) -> tuple[dict, Path, dict, Path, str]:
    """Re-verify the genuine ledger record, rehearsal receipt and PDF hash.

    Returns ``(record, attempt_dir, receipt, pdf_path, pdf_sha256)`` or raises
    PreviewRejected.  Nothing here trusts the shadow result flags alone.
    """
    record = shadow.genuine_for_issue(root, issue)
    if record is None or not shadow.record_is_genuine(record):
        raise PreviewRejected('no genuine scheduled-shadow ledger record for issue')
    if record.get('issue') != issue:
        raise PreviewRejected('ledger issue mismatch')
    if record.get('provenance') != 'scheduled_shadow' or record.get('manual_replay') is not False:
        raise PreviewRejected('ledger record is not a scheduled shadow')
    if (record.get('sealed_live') is not False or record.get('delivered') is not False
            or record.get('media_emitted') is not False):
        raise PreviewRejected('ledger record is not no-live/no-send')

    state = checkpoint.checkpoint_dir(shadow.shadow_state_root(root), issue)
    rel = record.get('attempt_dir')
    if not isinstance(rel, str) or not rel or rel.startswith('/'):
        raise PreviewRejected('ledger attempt directory is invalid')
    attempt = state / rel
    try:
        resolved_attempt = attempt.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise PreviewRejected('ledger attempt directory is missing') from exc
    if resolved_attempt != attempt.absolute() or not resolved_attempt.is_dir():
        raise PreviewRejected('ledger attempt directory is not a regular directory')
    if not resolved_attempt.is_relative_to(state.resolve(strict=True)):
        raise PreviewRejected('ledger attempt directory escapes the shadow state')
    if resolved_attempt.name != issue:
        raise PreviewRejected('ledger attempt directory is not keyed to the issue')

    receipt_path = attempt / 'release-receipt.json'
    receipt_raw = _read_regular(receipt_path, attempt)
    if _digest(receipt_raw) != record.get('receipt_sha256'):
        raise PreviewRejected('ledger receipt hash mismatch')
    try:
        receipt = json.loads(receipt_raw)
    except (ValueError, UnicodeError) as exc:
        raise PreviewRejected('rehearsal receipt is unreadable') from exc
    if not isinstance(receipt, dict):
        raise PreviewRejected('rehearsal receipt is not an object')
    if (receipt.get('schema') != 1 or receipt.get('status') != 'rehearsal'
            or receipt.get('issue') != issue or receipt.get('session') != record.get('session')):
        raise PreviewRejected('rehearsal receipt identity or status mismatch')
    try:
        verified_at = datetime.fromisoformat(receipt['verified_at'])
    except (KeyError, TypeError, ValueError) as exc:
        raise PreviewRejected('rehearsal receipt time is invalid') from exc
    if verified_at.utcoffset() is None:
        raise PreviewRejected('rehearsal receipt time is timezone-naive')
    verified_at = verified_at.astimezone(checkpoint.ATHENS)
    if (verified_at.date().isoformat() != issue
            or not (checkpoint.WINDOW_START <= verified_at.timetz().replace(tzinfo=None)
                    < checkpoint.PUBLICATION_CUTOFF)):
        raise PreviewRejected('rehearsal receipt is outside the issue window')

    hashes = receipt.get('sha256')
    if not isinstance(hashes, dict) or not hashes:
        raise PreviewRejected('rehearsal receipt has no artifact hashes')
    pdf_key = f'editor-review/omen-daily-{issue}.pdf'
    if pdf_key not in hashes:
        raise PreviewRejected('rehearsal receipt does not declare the PDF')
    pdf_path = _regular_file(attempt / pdf_key, attempt)
    pdf_bytes = pdf_path.read_bytes()
    pdf_sha = _digest(pdf_bytes)
    if pdf_sha != hashes.get(pdf_key):
        raise PreviewRejected('PDF hash differs from rehearsal receipt')
    if not pdf_bytes.startswith(b'%PDF-'):
        raise PreviewRejected('preview artifact is not a PDF')
    try:
        computed = dispatch._snapshot(attempt, issue, record['session'], live=False)
    except (dispatch.ReleaseBlocked, OSError, ValueError, KeyError, TypeError) as exc:
        raise PreviewRejected(f'rehearsal receipt verification failed: {exc}') from exc
    if computed != hashes:
        raise PreviewRejected('rehearsal receipt hashes differ from verified attempt')
    return record, attempt, receipt, pdf_path, pdf_sha


def _publish_pdf(root: Path, issue: str, source_pdf: Path, pdf_sha: str) -> Path:
    destination = preview_pdf_path(root, issue)
    directory = destination.parent
    if directory.is_symlink() or any(part.is_symlink() for part in
                                     (Path(root) / 'outputs', Path(root) / 'outputs' / issue)):
        raise PreviewRejected('preview output path contains a symlink')
    _private_dir(directory)
    if destination.is_symlink() or destination.exists():
        if destination.is_symlink() or not destination.is_file():
            raise PreviewRejected('existing preview artifact is not a regular file')
        if _file_digest(destination) != pdf_sha:
            raise PreviewRejected('existing preview artifact differs from verified PDF')
        return destination
    data = source_pdf.read_bytes()
    if _digest(data) != pdf_sha:
        raise PreviewRejected('source PDF changed during copy')
    fd, temp_name = tempfile.mkstemp(dir=directory, prefix='.preview-')
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, destination)
        except FileExistsError:
            if destination.is_symlink() or not destination.is_file() \
                    or _file_digest(destination) != pdf_sha:
                raise PreviewRejected('existing preview artifact differs from verified PDF')
        else:
            try:
                dir_fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        os.chmod(destination, 0o600)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    if destination.is_symlink() or not destination.is_file() \
            or _file_digest(destination) != pdf_sha:
        raise PreviewRejected('copied PDF hash mismatch')
    return destination


def _write_marker(root: Path, issue: str, record: dict, pdf_destination: Path,
                  pdf_sha: str, moment: datetime) -> bool:
    """Create the one-per-day marker exclusively; False if it already existed."""
    path = marker_path(root, issue)
    _private_dir(path.parent)
    payload = {
        'schema': 1,
        'issue': issue,
        'pdf': pdf_destination.relative_to(Path(root)).as_posix(),
        'pdf_sha256': pdf_sha,
        'receipt_sha256': record['receipt_sha256'],
        'shadow_completed_at': record.get('completed_at'),
        'emitted_at': moment.isoformat(),
    }
    raw = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode('utf-8')
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix='.emitted-')
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, path)
        except FileExistsError:
            return False
        os.chmod(path, 0o600)
        return True
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def run_preview(*, root: Path = ROOT, production_root: Path = PRODUCTION_DEFAULT,
                shadow_runner=None, clock=_current_time) -> dict:
    """Run the scheduled shadow wrapper and at most one preview for this issue."""
    root = Path(root)
    issue = 'unknown'
    diagnostics: _Diagnostics | None = None
    lock_fd: int | None = None
    try:
        moment = checkpoint.now_athens(clock())
        issue_day = moment.date()
        issue = issue_day.isoformat()
        diagnostics = _Diagnostics(root, issue)
        diagnostics.write(f'invocation at {moment.isoformat()}')
        lock_fd = _acquire_lock(lock_path(root, issue))
        if lock_fd is None:
            diagnostics.write('held: another preview invocation holds the issue lock')
            return {'status': 'held', 'reason': 'locked', 'emitted': False, 'issue': issue}
        if marker_path(root, issue).exists():
            diagnostics.write('skipped: preview already emitted for issue')
            return {'status': 'skipped', 'reason': 'already_emitted', 'emitted': False,
                    'issue': issue}
        try:
            checkpoint.validate_window(moment)
        except checkpoint.CheckpointError as exc:
            diagnostics.write(f'held: outside window: {exc}')
            return {'status': 'held', 'reason': 'outside_window', 'emitted': False,
                    'issue': issue}
        if moment.timetz().replace(tzinfo=None) >= checkpoint.PUBLICATION_CUTOFF:
            diagnostics.write('held: cutoff reached')
            return {'status': 'held', 'reason': 'cutoff_reached', 'emitted': False,
                    'issue': issue}
        if not shadow.eligible_weekday(issue_day):
            diagnostics.write('held: not an eligible weekday')
            return {'status': 'held', 'reason': 'not_an_eligible_weekday', 'emitted': False,
                    'issue': issue}

        runner = shadow_runner or shadow_wrapper.run_wrapper
        captured = io.StringIO()
        try:
            with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
                result = runner(now=None, production_root=Path(production_root),
                                v2_root=root, scheduled=True, shadow_mode=True)
        except Exception:  # noqa: BLE001 - diagnostics are private, stdout stays empty
            diagnostics.write('shadow wrapper failed:\n' + traceback.format_exc())
            return {'status': 'held', 'reason': 'shadow_failed', 'emitted': False,
                    'issue': issue}
        if captured.getvalue():
            diagnostics.write('shadow output:\n' + captured.getvalue())
        diagnostics.write('shadow result: ' + json.dumps(result, ensure_ascii=False,
                                                          sort_keys=True, default=str))
        if not isinstance(result, dict):
            diagnostics.write('held: shadow result is not an object')
            return {'status': 'held', 'reason': 'invalid_shadow_result', 'emitted': False,
                    'issue': issue}
        if result.get('status') != checkpoint.STATUS_VERIFIED:
            diagnostics.write('held: shadow did not verify')
            return {'status': 'held', 'reason': 'shadow_not_verified', 'emitted': False,
                    'issue': issue}
        if result.get('issue') != issue:
            diagnostics.write('held: shadow result issue mismatch')
            return {'status': 'held', 'reason': 'shadow_issue_mismatch', 'emitted': False,
                    'issue': issue}
        if result.get('manual_replay') is not False or result.get('no_send') is not True:
            diagnostics.write('held: shadow result is not scheduled no-send')
            return {'status': 'held', 'reason': 'shadow_not_scheduled', 'emitted': False,
                    'issue': issue}
        if result.get('reason') not in (None, 'shadow_completed_10_days'):
            diagnostics.write(f'held: shadow reason {result.get("reason")!r}')
            return {'status': 'held', 'reason': 'shadow_held', 'emitted': False,
                    'issue': issue}

        try:
            record, attempt, receipt, pdf_source, pdf_sha = verify_ledger_and_artifacts(root, issue)
        except PreviewRejected as exc:
            diagnostics.write(f'held: {exc}')
            return {'status': 'held', 'reason': str(exc), 'emitted': False, 'issue': issue}
        verified = result.get('verified')
        if isinstance(verified, dict) and verified.get('attempt_dir') \
                and verified.get('attempt_dir') != record.get('attempt_dir'):
            diagnostics.write('held: shadow result attempt differs from ledger')
            return {'status': 'held', 'reason': 'attempt_mismatch', 'emitted': False,
                    'issue': issue}
        if verified is not None and not isinstance(verified, dict):
            diagnostics.write('held: shadow result verified field is invalid')
            return {'status': 'held', 'reason': 'attempt_mismatch', 'emitted': False,
                    'issue': issue}

        try:
            destination = _publish_pdf(root, issue, pdf_source, pdf_sha)
            if not _write_marker(root, issue, record, destination, pdf_sha, moment):
                diagnostics.write('skipped: marker created concurrently')
                return {'status': 'skipped', 'reason': 'already_emitted', 'emitted': False,
                        'issue': issue}
        except (PreviewRejected, OSError, ValueError) as exc:
            diagnostics.write(f'held: preview publication failed: {exc}')
            return {'status': 'held', 'reason': 'preview_publish_failed', 'emitted': False,
                    'issue': issue}
        absolute = destination.resolve(strict=True)
        if not absolute.is_relative_to(root.resolve()) or not absolute.is_file():
            diagnostics.write('held: copied PDF escaped outputs')
            return {'status': 'held', 'reason': 'preview_path_invalid', 'emitted': False,
                    'issue': issue}
        caption = caption_for(issue_day)
        diagnostics.write(f'emitted: {absolute} sha256={pdf_sha}')
        return {'status': 'emitted', 'emitted': True, 'issue': issue,
                'caption': caption, 'media': f'MEDIA:{absolute}',
                'lines': [caption, f'MEDIA:{absolute}'],
                'pdf': str(absolute), 'pdf_sha256': pdf_sha,
                'receipt_sha256': record['receipt_sha256'],
                'diagnostics': str(diagnostics.path)}
    except Exception:  # noqa: BLE001 - never leak diagnostics or break stdout contract
        if diagnostics is not None:
            diagnostics.write('unexpected failure:\n' + traceback.format_exc())
        return {'status': 'held', 'reason': 'internal_error', 'emitted': False,
                'issue': issue}
    finally:
        if lock_fd is not None:
            _release_lock(lock_fd)
        if diagnostics is not None:
            diagnostics.close()


def main(argv=None) -> int:
    del argv  # no CLI clock/root overrides: production invocation only
    result = run_preview()
    if result.get('emitted') is True:
        lines = result.get('lines') or []
        if len(lines) == 2 and result.get('pdf'):
            print(lines[0])
            print(lines[1])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
