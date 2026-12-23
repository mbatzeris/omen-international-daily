"""Clock and POSIX worker boundary for the scheduled no-send preflight."""
import math
import os
import signal
import subprocess
from datetime import datetime, time, timedelta, timezone
from typing import Callable, IO
from zoneinfo import ZoneInfo

ATHENS = ZoneInfo('Europe/Athens')
FINAL_RESERVE = 20  # Admission margin, not an observed latency guarantee.
# Collection still starts at 08:40; the owner extended the publication window by
# two hours on 2026-12-10 so a correction no longer collides with a 5-minute edge.
WINDOW_START = time(8, 40)
PUBLICATION_CUTOFF = time(10, 45)


class DeadlineReached(RuntimeError):
    """Raised when a scheduled deadline has been reached."""


def _ensure_aware(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ValueError("datetime must be timezone-aware")
    return moment.astimezone(timezone.utc)


def _finite(value: float) -> float:
    if not isinstance(value, (int, float)):
        raise TypeError("expected a real number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("expected a finite number")
    return value


class Budget:
    def __init__(self, cutoff: datetime, ends: float, *, now: Callable[[], datetime], monotonic: Callable[[], float]):
        self.cutoff = _ensure_aware(cutoff).astimezone(ATHENS)
        self.ends = _finite(ends)
        self._now = now
        self.monotonic = monotonic

    def _mono(self) -> float:
        return _finite(self.monotonic())

    def _now_utc(self) -> datetime:
        return _ensure_aware(self._now())

    def remaining(self) -> float:
        mono_left = self.ends - self._mono()
        wall_left = (self.cutoff.astimezone(timezone.utc) - self._now_utc()).total_seconds()
        return max(0.0, min(mono_left, wall_left))

    @classmethod
    def for_window(cls, started: datetime, *, now: Callable[[], datetime], monotonic: Callable[[], float]) -> "Budget":
        started_utc = _ensure_aware(started)
        local = started_utc.astimezone(ATHENS)
        if local.weekday() >= 5:
            raise DeadlineReached("weekend")
        cutoff_local = datetime.combine(local.date(), PUBLICATION_CUTOFF, ATHENS)
        earliest = datetime.combine(local.date(), WINDOW_START, ATHENS)
        if local < earliest:
            raise DeadlineReached("too early")
        if local >= cutoff_local:
            raise DeadlineReached("too late")
        cutoff_utc = cutoff_local.astimezone(timezone.utc)
        wall_left = (cutoff_utc - started_utc).total_seconds()
        ends = _finite(monotonic()) + wall_left
        return cls(cutoff_utc, ends, now=now, monotonic=monotonic)

    def require(self, seconds: float = 0, *, reserve: float = 0) -> None:
        seconds = _finite(seconds)
        reserve = _finite(reserve)
        if seconds < 0 or reserve < 0:
            raise ValueError("seconds and reserve must be non-negative")
        if self.remaining() <= seconds + reserve:
            raise DeadlineReached("deadline reached")

    def timeout(self, cap: float, *, reserve: float = 0) -> float:
        cap = _finite(cap)
        reserve = _finite(reserve)
        if cap <= 0 or reserve < 0:
            raise ValueError("cap must be positive and reserve non-negative")
        room = self.remaining() - reserve
        if room <= 0:
            raise DeadlineReached("no room")
        return min(cap, room)


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _reap(proc: subprocess.Popen) -> None:
    try:
        proc.wait(timeout=0.25)
    except subprocess.TimeoutExpired:
        pass


def run_worker(command, budget: Budget, log: IO) -> int:
    budget.require()
    proc = subprocess.Popen(
        command,
        start_new_session=True,
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    try:
        while True:
            try:
                rc = proc.wait(timeout=budget.timeout(0.25))
                break
            except subprocess.TimeoutExpired:
                continue
    except BaseException:
        _kill_group(proc.pid)
        _reap(proc)
        raise
    # A worker exit at the boundary is not an on-time completion.
    budget.require()
    return rc
