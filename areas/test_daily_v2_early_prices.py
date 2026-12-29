"""Offline tests for the scheduled v2 early-prices CLI (cutoff, lock, retries, no live)."""
import copy
import fcntl
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_calendar  # noqa: E402
import daily_data_pull as pull  # noqa: E402
import daily_v2_early_prices as cli  # noqa: E402
import early_prices as ep  # noqa: E402
import test_daily_early_prices as epfx  # noqa: E402

AS_OF = '2026-12-17T05:10:00+02:00'
CONTRACTS = Path(__file__).resolve().parents[1] / 'assets' / 'market-futures.json'
CALENDAR_FIRST = date(2025, 11, 20)
CALENDAR_LAST = date(2026, 12, 31)
CALENDAR_CLOSED = {date(2026, 1, 1)}


def fake_calendar(day: date) -> bool:
    if not CALENDAR_FIRST <= day <= CALENDAR_LAST:
        raise daily_calendar.CalendarError(f'calendar date outside supported range: {day}')
    return day.weekday() < 5 and day not in CALENDAR_CLOSED


def fake_collect(calls):
    def collect(at, out, contracts, *, symbols=None, early_prices=None, include_live=True):
        calls.append({'at': at.isoformat(), 'out': str(out),
                      'include_live': include_live, 'symbols': symbols})
        folder = Path(out) / at.date().isoformat()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = folder / 'snapshot.json'
        path.write_text(json.dumps({'schema': 1, 'role': 'local_market_input_only',
                                    'started_at': at.isoformat(),
                                    'finished_at': at.isoformat()}), encoding='utf-8')
        return path, {'status': 'ok', 'live': None}
    return collect


def fake_build(state, calls):
    def build(snapshot, issue, contracts, *, snapshot_sha256=None, snapshot_name=None):
        calls.append(issue.isoformat())
        if state.get('fail'):
            raise ep.EarlyPricesError('verified market prices unavailable: ^STOXX50E missing')
        package = copy.deepcopy(state['package'])
        package['early_prices']['snapshot_sha256'] = snapshot_sha256
        package['early_prices']['snapshot'] = snapshot_name
        return package
    return build


class ScheduledEarlyPricesTests(unittest.TestCase):
    def setUp(self):
        self._calendar = patch('daily_calendar.international_issue_day',
                               side_effect=fake_calendar, create=True)
        self._calendar.start()
        self.addCleanup(self._calendar.stop)

    def _state(self):
        package, _, _ = epfx.synthetic_package()
        return {'fail': False, 'package': package}

    def test_verified_run_is_private_complete_and_duplicate_does_not_recollect(self):
        state = self._state()
        collect_calls, build_calls = [], []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'private'
            with patch.object(pull, 'collect', side_effect=fake_collect(collect_calls)), \
                    patch.object(ep, 'build_from_snapshot', side_effect=fake_build(state, build_calls)):
                code, summary = cli.run(root, CONTRACTS, AS_OF)
                self.assertEqual(code, 0)
                self.assertEqual(summary['status'], 'verified')
                self.assertTrue(summary['package'].endswith('early-prices.json'))
                self.assertEqual(collect_calls[0]['include_live'], False)
                self.assertIsNone(collect_calls[0]['symbols'])
                attempts = list((root / '2026-12-17' / 'attempts').iterdir())
                self.assertEqual(len(attempts), 1)
                attempt = attempts[0]
                self.assertEqual(attempt.stat().st_mode & 0o777, 0o700)
                package_path = attempt / 'early-prices.json'
                snapshot_path = next((attempt / 'market-data').rglob('snapshot.json'))
                self.assertEqual(package_path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(snapshot_path.stat().st_mode & 0o777, 0o600)
                receipt = json.loads((attempt / 'run.json').read_text())
                self.assertEqual(receipt['status'], 'verified')
                self.assertTrue(receipt['no_sends'])
                self.assertFalse(receipt['live_quotes'])
                self.assertEqual(receipt['snapshot_sha256'],
                                 __import__('hashlib').sha256(snapshot_path.read_bytes()).hexdigest())
                package_bytes = package_path.read_bytes()
                snapshot_bytes = snapshot_path.read_bytes()

                code2, summary2 = cli.run(root, CONTRACTS, AS_OF)
                self.assertEqual(code2, 0)
                self.assertEqual(summary2['status'], 'already_verified')
                self.assertFalse(summary2['attempted'])
                self.assertEqual(len(collect_calls), 1)
                self.assertEqual(len(build_calls), 1)
                self.assertEqual(list((root / '2026-12-17' / 'attempts').iterdir()), [attempt])
                self.assertEqual(package_path.read_bytes(), package_bytes)
                self.assertEqual(snapshot_path.read_bytes(), snapshot_bytes)

    def test_retry_only_failed_same_day_and_new_day_does_not_touch_old_day(self):
        state = self._state()
        collect_calls, build_calls = [], []
        state['fail'] = True
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'private'
            with patch.object(pull, 'collect', side_effect=fake_collect(collect_calls)), \
                    patch.object(ep, 'build_from_snapshot', side_effect=fake_build(state, build_calls)):
                code, summary = cli.run(root, CONTRACTS, AS_OF)
                self.assertEqual(code, 1)
                self.assertEqual(summary['status'], 'failed')
                self.assertTrue(summary['retryable_same_day'])
                day17 = root / '2026-12-17' / 'attempts'
                self.assertEqual(len(list(day17.iterdir())), 1)
                failed_attempt = next(day17.iterdir())
                self.assertFalse((failed_attempt / 'early-prices.json').exists())
                failed_receipt = json.loads((failed_attempt / 'run.json').read_text())
                self.assertEqual(failed_receipt['status'], 'failed')
                self.assertIn('STOXX50E', failed_receipt['reason'])

                state['fail'] = False
                code2, summary2 = cli.run(root, CONTRACTS, AS_OF)
                self.assertEqual(code2, 0)
                self.assertEqual(summary2['status'], 'verified')
                self.assertEqual(len(list(day17.iterdir())), 2)
                self.assertEqual(len(collect_calls), 2)
                self.assertEqual(len(build_calls), 2)
                # Failed attempt stays isolated and was not overwritten.
                self.assertEqual(json.loads((failed_attempt / 'run.json').read_text())['status'],
                                 'failed')
                self.assertEqual(len(list(failed_attempt.iterdir())), 2)  # snapshot + run.json

                code3, summary3 = cli.run(root, CONTRACTS, AS_OF)
                self.assertEqual((code3, summary3['status']), (0, 'already_verified'))
                self.assertEqual(len(collect_calls), 2)

                # A later day gets its own issue folder; it never retries the old day.
                state['fail'] = True
                code4, summary4 = cli.run(root, CONTRACTS, '2026-12-18T05:10:00+02:00')
                self.assertEqual((code4, summary4['status']), (1, 'failed'))
                self.assertEqual(len(list(day17.iterdir())), 2)
                self.assertEqual(len(list((root / '2026-12-18' / 'attempts').iterdir())), 1)
                self.assertEqual(len(collect_calls), 3)

    def test_cutoff_strictly_rejects_at_or_after_0630_without_writing(self):
        for stamp in ('2026-12-17T06:30:00+02:00', '2026-12-17T06:30:01+02:00',
                      '2026-12-17T08:40:00+02:00'):
            with self.subTest(stamp=stamp), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / 'private'
                calls = []
                with patch.object(pull, 'collect', side_effect=fake_collect(calls)) as collect:
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        code = cli.main(['--root', str(root), '--as-of', stamp])
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(buf.getvalue())['status'], 'refused')
                self.assertIn('not early', json.loads(buf.getvalue())['reason'])
                self.assertFalse(root.exists())
                self.assertEqual(collect.call_count, 0)
                self.assertEqual(calls, [])

    def test_boundary_062959_is_accepted_before_cutoff(self):
        state = self._state()
        calls, builds = [], []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'private'
            with patch.object(pull, 'collect', side_effect=fake_collect(calls)), \
                    patch.object(ep, 'build_from_snapshot', side_effect=fake_build(state, builds)):
                code, summary = cli.run(root, CONTRACTS, '2026-12-17T06:29:59+02:00')
            self.assertEqual(code, 0)
            self.assertEqual(summary['status'], 'verified')

    def test_second_concurrent_run_is_locked_out(self):
        state = self._state()
        calls, builds = [], []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'private'
            issue_dir = root / '2026-12-17'
            issue_dir.mkdir(parents=True)
            lock = issue_dir / cli.LOCK_NAME
            fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with patch.object(pull, 'collect', side_effect=fake_collect(calls)), \
                        patch.object(ep, 'build_from_snapshot', side_effect=fake_build(state, builds)):
                    code, summary = cli.run(root, CONTRACTS, AS_OF)
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
            self.assertEqual(code, 3)
            self.assertEqual(summary['status'], 'locked')
            self.assertFalse((issue_dir / 'attempts').exists())
            self.assertEqual(calls, [])

    def test_no_dependency_on_live_asian_quotes_before_0630(self):
        # 1) collect(include_live=False) must never call make_daily._snapshots().
        at = datetime(2026, 11, 27, 5, 30, tzinfo=pull.market.ATHENS)
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(pull, 'fetch_yahoo', return_value={'status': 'missing',
                                                                'missing': ['2026-11-25'],
                                                                'observations': {}}), \
                patch.object(pull, 'fetch_fred', return_value=({'BAMLC0A0CM': {'2026-11-24': 0.94}},
                                                               [], 'fixture')), \
                patch.object(pull, 'fetch_treasury', return_value={
                    'source': 'https://home.treasury.gov/x.csv', 'rows': {},
                    'missing_curve': {'10Y': ['2026-11-25']}}), \
                patch('make_daily._snapshots', side_effect=AssertionError('live probe called')) as live:
            path, report = pull.collect(at, Path(temp), {}, symbols={'^GSPC': 'NYSE'},
                                        include_live=False)
            self.assertTrue(path.is_file())
        self.assertEqual(live.call_count, 0)
        self.assertIsNone(report['live'])
        self.assertIsNone(report['live_omissions'])

        # 2) venue_evidence accepts the resulting absent live block without any Asian quotes.
        import make_daily
        import test_daily_market as dm
        market_at, contracts, snapshot = dm.DailyMarketTests().venue_snapshot()
        snapshot = dict(snapshot, live=None, live_omissions=None)
        evidence = make_daily.venue_evidence(market_at, contracts, snapshot)
        self.assertEqual(evidence['snapshots'], {})
        self.assertEqual(set(evidence['snapshot_omissions']),
                         set(dict(make_daily.ASIA)) | set(make_daily.market.US_FUTURES))

    def test_all_closed_day_skips_before_network_and_writes_nothing(self):
        calls, builds = [], []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'private'
            with patch.object(pull, 'collect', side_effect=fake_collect(calls)) as collect, \
                    patch.object(ep, 'build_from_snapshot', side_effect=fake_build(self._state(), builds)):
                code, summary = cli.run(root, CONTRACTS, '2026-01-01T05:10:00+02:00')
            self.assertEqual(code, 0)
            self.assertEqual(summary['status'], 'skipped')
            self.assertEqual(summary['reason'], 'market_closed')
            self.assertEqual(summary['calendar_status'], 'closed')
            self.assertFalse(summary['attempted'])
            self.assertTrue(summary['no_sends'])
            self.assertEqual(collect.call_count, 0)
            self.assertEqual(calls, [])
            self.assertEqual(builds, [])
            self.assertFalse((root / '2026-01-01').exists())

    def test_unknown_calendar_is_held_before_network(self):
        calls, builds = [], []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'private'
            with patch('daily_calendar.international_issue_day',
                       side_effect=daily_calendar.CalendarError('outside supported table'),
                       create=True), \
                    patch.object(pull, 'collect', side_effect=fake_collect(calls)) as collect, \
                    patch.object(ep, 'build_from_snapshot', side_effect=fake_build(self._state(), builds)):
                code, summary = cli.run(root, CONTRACTS, '2027-01-15T05:10:00+02:00')
            self.assertEqual(code, 1)
            self.assertEqual(summary['status'], 'held')
            self.assertEqual(summary['reason'], 'calendar_unknown')
            self.assertEqual(summary['calendar_status'], 'unknown')
            self.assertFalse(summary['attempted'])
            self.assertTrue(summary['no_sends'])
            self.assertEqual(collect.call_count, 0)
            self.assertEqual(calls, [])
            self.assertEqual(builds, [])
            self.assertFalse((root / '2027-01-15').exists())

    def test_run_record_has_no_send_or_scheduler_imports(self):
        source = Path(cli.__file__).read_text(encoding='utf-8')
        for forbidden in ('smtplib', 'telegram', 'send_message', 'MEDIA:',
                          'daily_dispatch', 'write_daily'):
            self.assertNotIn(forbidden, source)


if __name__ == '__main__':
    unittest.main()
