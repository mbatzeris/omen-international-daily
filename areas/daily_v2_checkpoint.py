"""Durable, immutable checkpoints for the v2 scheduled daily pipeline.

The 08:40 Athens run freezes one market snapshot and the reviewed inputs into an
issue-scoped directory.  Later slots (08:55, 09:15, 09:45, 10:15) only resume
the first unfinished stage against those exact bytes.  A file lock serialises
concurrent invocations for one issue, and slot records make repeated calls in
one slot idempotent.

Nothing in this module writes outside the repository work directory, sends a
message or seals a live release.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import tempfile
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

SCHEMA = 2
ATHENS = ZoneInfo('Europe/Athens')
FREEZE_SLOT = '08:40'
RETRY_SLOTS = ('08:55', '09:15', '09:45', '10:15')
SLOTS = (FREEZE_SLOT, *RETRY_SLOTS)
WINDOW_START = time(8, 40)
PUBLICATION_CUTOFF = time(10, 45)

STAGES = ('freeze', 'build', 'news', 'numbers', 'rehearsal')
STATUS_VERIFIED = 'verified'
STATUS_HELD = 'held'
STATUS_DELIVERED = 'delivered'
RUNNING = 'running'


class CheckpointError(ValueError):
    """A checkpoint cannot be trusted or a run is outside its contract."""


class LockBusy(CheckpointError):
    """Another process already holds this issue's checkpoint lock."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    return digest(path.read_bytes())


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path: Path, data: bytes) -> None:
    """Durably replace a mutable state file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        _fsync_dir(path.parent)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def write_immutable(path: Path, data: bytes) -> str:
    """Create an immutable file once; identical existing bytes are accepted."""
    path.parent.mkdir(parents=True, exist_ok=True)
    target = digest(data)
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not path.is_file():
            raise CheckpointError(f'not a regular immutable file: {path.name}')
        if file_digest(path) != target:
            raise CheckpointError(f'immutable file differs: {path.name}')
        return target
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, path)
            _fsync_dir(path.parent)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or file_digest(path) != target:
                raise CheckpointError(f'immutable file differs: {path.name}')
        try:
            os.chmod(path, 0o444)
        except OSError:
            pass
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass
    return target


def now_athens(now: datetime | None = None) -> datetime:
    moment = now if now is not None else datetime.now(ATHENS)
    if not isinstance(moment, datetime) or moment.utcoffset() is None:
        raise CheckpointError('clock must be a timezone-aware datetime')
    return moment.astimezone(ATHENS)


def slot_for(now: datetime) -> str | None:
    local = now_athens(now)
    key = local.strftime('%H:%M')
    return key if key in SLOTS else None


def validate_window(now: datetime) -> datetime:
    local = now_athens(now)
    if local.weekday() >= 5:
        raise CheckpointError('weekend')
    moment = local.timetz().replace(tzinfo=None)
    if moment < WINDOW_START:
        raise CheckpointError('too_early')
    if moment > PUBLICATION_CUTOFF:
        raise CheckpointError('too_late')
    return local


def checkpoint_dir(root: Path, issue: date | str) -> Path:
    return Path(root) / 'work' / 'daily-v2' / str(issue)


class IssueLock:
    """Non-blocking exclusive lock scoped to one issue checkpoint."""

    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'lock'
        self._handle = None

    def __enter__(self) -> 'IssueLock':
        self._handle = self.path.open('a+b')
        try:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._handle.close()
            self._handle = None
            raise LockBusy('checkpoint lock is already held') from exc
        return self

    def __exit__(self, *_exc) -> None:
        if self._handle is not None:
            try:
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
            finally:
                self._handle.close()
                self._handle = None


class Checkpoint:
    """Issue-scoped durable state plus immutable frozen inputs."""

    def __init__(self, root: Path, issue: date, state: dict):
        self.root = Path(root)
        self.issue = issue
        self.dir = checkpoint_dir(self.root, issue)
        self.manifest = self.dir / 'checkpoint.json'
        self.state = state

    @classmethod
    def path(cls, root: Path, issue: date | str) -> Path:
        return checkpoint_dir(root, issue) / 'checkpoint.json'

    @classmethod
    def exists(cls, root: Path, issue: date | str) -> bool:
        return cls.path(root, issue).is_file()

    @classmethod
    def create(cls, root: Path, issue: date, now: datetime) -> 'Checkpoint':
        directory = checkpoint_dir(root, issue)
        if (directory / 'checkpoint.json').exists():
            raise CheckpointError('checkpoint already exists')
        directory.mkdir(parents=True, exist_ok=True)
        state = {
            'schema': SCHEMA,
            'issue': issue.isoformat(),
            'created_at': now_athens(now).isoformat(),
            'updated_at': now_athens(now).isoformat(),
            'status': RUNNING,
            'stage': 'freeze',
            'reason': None,
            'stages': {name: {'status': 'pending', 'attempts': 0} for name in STAGES},
            'slots': {},
            'frozen': {},
            'snapshot': {},
            'verified': None,
        }
        checkpoint = cls(Path(root), issue, state)
        checkpoint.save()
        return checkpoint

    @classmethod
    def load(cls, root: Path, issue: date) -> 'Checkpoint':
        manifest = cls.path(root, issue)
        try:
            state = json.loads(manifest.read_bytes())
        except (OSError, ValueError, UnicodeError) as exc:
            raise CheckpointError('checkpoint manifest is missing or unreadable') from exc
        if not isinstance(state, dict) or state.get('schema') != SCHEMA:
            raise CheckpointError('unexpected checkpoint schema')
        if state.get('issue') != issue.isoformat():
            raise CheckpointError('checkpoint issue mismatch')
        return cls(Path(root), issue, state)

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        raw = (json.dumps(self.state, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode('utf-8')
        atomic_write(self.manifest, raw)

    def _inside(self, relpath: str) -> Path:
        if not isinstance(relpath, str) or not relpath or relpath.startswith('/'):
            raise CheckpointError('invalid frozen path')
        path = (self.dir / relpath).resolve(strict=False)
        if not path.is_relative_to(self.dir.resolve()):
            raise CheckpointError(f'frozen path escapes checkpoint: {relpath}')
        return path

    def add_frozen(self, relpath: str, data: bytes) -> str:
        path = self._inside(relpath)
        sha = write_immutable(path, data)
        self.state.setdefault('frozen', {})[relpath] = sha
        self.save()
        return sha

    def record_frozen(self, relpath: str) -> str:
        """Record an existing regular file (e.g. written by write_package)."""
        path = self._inside(relpath)
        if path.is_symlink() or not path.is_file():
            raise CheckpointError(f'not a regular file: {relpath}')
        sha = file_digest(path)
        try:
            os.chmod(path, 0o444)
        except OSError:
            pass
        self.state.setdefault('frozen', {})[relpath] = sha
        self.save()
        return sha

    def frozen_path(self, relpath: str) -> Path:
        return self._inside(relpath)

    def verify_frozen(self) -> None:
        frozen = self.state.get('frozen')
        if not isinstance(frozen, dict):
            raise CheckpointError('checkpoint frozen manifest is missing')
        for relpath, expected in frozen.items():
            path = self._inside(relpath)
            if path.is_symlink() or not path.is_file():
                raise CheckpointError(f'frozen input missing: {relpath}')
            if file_digest(path) != expected:
                raise CheckpointError(f'frozen input changed: {relpath}')

    def stage(self, name: str) -> dict:
        stages = self.state.setdefault('stages', {})
        return stages.setdefault(name, {'status': 'pending', 'attempts': 0})

    def mark_stage(self, name: str, status: str, *, slot: str, now: datetime,
                   reason: str | None = None, **extra) -> None:
        stage = self.stage(name)
        stage.update({'status': status, 'slot': slot, 'updated_at': now_athens(now).isoformat()})
        stage['attempts'] = int(stage.get('attempts', 0)) + 1
        if reason is None:
            stage.pop('reason', None)
        else:
            stage['reason'] = reason
        stage.update(extra)
        self.state['stage'] = name
        self.state['updated_at'] = now_athens(now).isoformat()
        self.save()

    def mark_overall(self, status: str, *, stage: str, reason: str | None,
                     now: datetime, **extra) -> None:
        self.state.update({'status': status, 'stage': stage, 'reason': reason,
                           'updated_at': now_athens(now).isoformat()})
        if status == STATUS_VERIFIED:
            self.state['verified_at'] = now_athens(now).isoformat()
        self.state.update(extra)
        self.save()
        write_status(self, status, stage=stage, reason=reason, now=now)

    def first_pending(self) -> str | None:
        for name in STAGES:
            if self.stage(name).get('status') not in ('done', 'skipped'):
                return name
        return None


def status_path(checkpoint: Checkpoint) -> Path:
    return checkpoint.dir / 'status.json'


def write_status(checkpoint: Checkpoint, status: str, *, stage: str,
                 reason: str | None, now: datetime, **extra) -> dict:
    payload = {
        'schema': SCHEMA,
        'issue': checkpoint.issue.isoformat(),
        'status': status,
        'stage': stage,
        'reason': reason,
        'updated_at': now_athens(now).isoformat(),
        'verified': checkpoint.state.get('verified'),
        'delivered': bool(extra.pop('delivered', False)),
    }
    payload.update(extra)
    atomic_write(status_path(checkpoint), (json.dumps(payload, ensure_ascii=False, indent=2,
                                                      sort_keys=True) + '\n').encode('utf-8'))
    return payload
