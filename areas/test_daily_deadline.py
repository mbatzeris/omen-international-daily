"""Offline contracts for the scheduled, no-send 08:45 deadline."""
import json

import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import daily_attempt

ATHENS = ZoneInfo('Europe/Athens')
START = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)


class WindowAcceptance(unittest.TestCase):
    def test_run_started_after_cutoff_never_launches_worker(self):
        late = datetime(2026, 12, 8, 10, 50, tzinfo=ATHENS)
        with (tempfile.TemporaryDirectory() as temp,
              patch.object(daily_attempt, 'ROOT', Path(temp)),
              patch.object(daily_attempt, 'run_worker', create=True) as run):
            result = daily_attempt.scheduled_main(now=lambda: late,
                                                  monotonic=lambda: 0)
            self.assertEqual(result, 0)
            run.assert_not_called()
            receipts = list(Path(temp).glob('work/edition-attempts/*/attempt-result.json'))
            self.assertEqual(len(receipts), 1)
            result = json.loads(receipts[0].read_bytes())
            self.assertEqual((result['status'], result['stage'], result['reason']),
                             ('hold', 'start', 'outside_window'))

    def test_scheduled_supervisor_uses_remaining_window_not_300_seconds(self):
        now = START + timedelta(minutes=4, seconds=42)
        with (tempfile.TemporaryDirectory() as temp,
              patch.object(daily_attempt, 'ROOT', Path(temp)),
              patch.object(daily_attempt, 'run_worker', create=True) as run):
            run.return_value = 7  # worker process failure, not an authoring success
            self.assertEqual(daily_attempt.scheduled_main(now=lambda: now, monotonic=lambda: 4), 0)
            self.assertEqual(run.call_count, 1)
            self.assertAlmostEqual(run.call_args.args[1].remaining(), 7218)
            result_path, = Path(temp).glob('work/edition-attempts/*/attempt-result.json')
            result = json.loads(result_path.read_bytes())
            self.assertEqual((result['status'], result['reason']), ('hold', 'worker_failed'))

    def test_supervisor_names_news_when_its_worker_stalls(self):
        from daily_deadline import run_worker
        now = datetime(2026, 12, 8, 10, 44, 59, 350000, tzinfo=ATHENS)

        def stalled_news(command, budget, log):
            attempt = Path(command[-3])
            progress = attempt / 'attempt-progress.json'
            code = ('from pathlib import Path; import time; '
                    f'Path({str(progress)!r}).write_text({json.dumps({"status": "running", "stage": "news"})!r}); '
                    'time.sleep(9)')
            return run_worker([sys.executable, '-c', code], budget, log)

        with (tempfile.TemporaryDirectory() as temp,
              patch.object(daily_attempt, 'ROOT', Path(temp)),
              patch.object(daily_attempt, 'run_worker', stalled_news)):
            daily_attempt.scheduled_main(now=lambda: now, monotonic=time.monotonic)
            result, = Path(temp).glob('work/edition-attempts/*/attempt-result.json')
            state = json.loads(result.read_bytes())
            self.assertEqual((state['status'], state['stage'], state['reason']),
                             ('hold', 'news', 'cutoff_reached'))
            self.assertFalse(list(Path(temp).rglob('release-receipt.json')))


class RetryAdmission(unittest.TestCase):
    def test_yahoo_retry_wait_is_skipped_when_it_cannot_fit(self):
        from daily_deadline import Budget
        now = datetime(2026, 12, 8, 10, 44, tzinfo=ATHENS)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'assets').mkdir()
            (root / 'assets/market-futures.json').write_text('{"contracts": {}}')
            budget = Budget.for_window(now, now=lambda: now, monotonic=lambda: 0)
            progress = daily_attempt.Progress(root, budget)
            with (patch.object(daily_attempt, 'ROOT', root),
                  patch.object(daily_attempt, 'datetime', wraps=datetime) as clock,
                  patch.object(daily_attempt.time, 'sleep') as sleep,
                  patch.object(daily_attempt.data, 'collect', return_value=(root / 'snapshot.json', {
                      'started_at': now.isoformat(), 'missing_yahoo': ['^GSPC'],
                      'missing_contracts': {}, 'treasury': {'missing_curve': {}},
                  })) as collect):
                clock.now.return_value = now
                daily_attempt.main(attempt=root, progress=progress)
            sleep.assert_not_called()
            collect.assert_called_once()
            result = json.loads(progress.path.read_bytes())
            self.assertEqual((result['status'], result['stage'], result['reason']),
                             ('hold', 'market_retry_wait', 'insufficient_time'))


class BudgetTests(unittest.TestCase):
    def test_moving_wall_clock_back_never_adds_time_and_forward_is_respected(self):
        from daily_deadline import Budget, DeadlineReached
        clock = [START, 10]
        budget = Budget(START + timedelta(minutes=5), 310,
                        now=lambda: clock[0], monotonic=lambda: clock[1])
        clock[:] = [START - timedelta(minutes=2), 290]
        self.assertAlmostEqual(budget.remaining(), 20)
        clock[0] = START + timedelta(minutes=5)
        self.assertEqual(budget.remaining(), 0)
        with self.assertRaises(DeadlineReached):
            budget.require()

    def test_admission_checks_whether_work_and_final_reserve_fit(self):
        from daily_deadline import Budget, DeadlineReached
        start = START + timedelta(minutes=4)
        budget = Budget(start + timedelta(minutes=1), 100, now=lambda: start, monotonic=lambda: 0)
        self.assertEqual(budget.timeout(480, reserve=20), 40)
        with self.assertRaises(DeadlineReached):
            budget.require(45, reserve=20)

    def test_watchdog_stops_local_descendant_that_would_write_after_cutoff(self):
        from daily_deadline import Budget, DeadlineReached, run_worker
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            marker = root / 'should-not-exist'
            child_started = root / 'child-started'
            child = f'from pathlib import Path; import time; Path({str(child_started)!r}).touch(); time.sleep(1); Path({str(marker)!r}).touch()'
            worker = f'import sys, subprocess, time; subprocess.Popen([sys.executable,"-c",{child!r}]); time.sleep(10)'
            clock = time.monotonic
            budget = Budget(START + timedelta(minutes=5), clock() + .65,
                            now=lambda: START, monotonic=clock)
            started = clock()
            with self.assertRaises(DeadlineReached), (root / 'worker.log').open('wb') as log:
                run_worker([sys.executable, '-c', worker], budget, log)
            self.assertLess(clock() - started, 1.5)
            self.assertTrue(child_started.is_file(), 'the test must actually start the descendant')
            time.sleep(1.05)
            self.assertFalse(marker.exists())


if __name__ == '__main__':
    unittest.main()
