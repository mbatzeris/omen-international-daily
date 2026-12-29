"""No-send scheduled shadow wrapper: regular calendar copy and provenance."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import daily_calendar
import daily_calendar_ff as ff
import daily_v2_calendar_prefetch as prefetch
import daily_v2_checkpoint as checkpoint
import daily_v2_runner as runner
import daily_v2_shadow as shadow
import daily_v2_shadow_wrapper as wrapper

ATHENS = ZoneInfo('Europe/Athens')
CALENDAR_FIRST = date(2025, 11, 20)
CALENDAR_LAST = date(2026, 12, 31)
CALENDAR_CLOSED = {date(2026, 1, 1)}


def fake_calendar(day: date) -> bool:
    if not CALENDAR_FIRST <= day <= CALENDAR_LAST:
        raise daily_calendar.CalendarError(f'calendar date outside supported range: {day}')
    return day.weekday() < 5 and day not in CALENDAR_CLOSED


ISSUE = '2026-12-08'
TEN_DAYS = ('2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11',
            '2026-12-14', '2026-12-15', '2026-12-16', '2026-12-17', '2026-12-18')


def genuine_record(issue: str) -> dict:
    started = datetime.fromisoformat(f'{issue}T08:40:00+02:00')
    return {
        'schema': shadow.SHADOW_SCHEMA,
        'issue': issue,
        'eligible': True,
        'provenance': 'scheduled_shadow',
        'manual_replay': False,
        'slot': '08:40',
        'started_at': started.isoformat(),
        'completed_at': (started.replace(minute=55)).isoformat(),
        'recorded_at': (started.replace(minute=55)).isoformat(),
        'status': checkpoint.STATUS_VERIFIED,
        'genuine': True,
        'false_pass': False,
        'sealed_live': False,
        'delivered': False,
        'media_emitted': False,
        'symlinks': [],
        'checks': {key: True for key in shadow.REQUIRED_CHECKS},
        'inputs_manifest_sha256': 'a' * 64,
        'input_hashes': {'inputs/calendar.json': 'b' * 64},
        'calendar_sha256': 'b' * 64,
        'receipt_sha256': 'c' * 64,
        'attempt_dir': 'attempts/2026-12-23',
        'session': 'shadow',
        'reason': None,
    }


class ShadowWrapperTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.production = self.root / 'production'
        self.v2 = self.root / 'isolated-v2'
        calendar = self.production / 'work/review-inputs' / ISSUE / 'calendar.json'
        calendar.parent.mkdir(parents=True)
        calendar.write_text('{"reviewed": true}', encoding='utf-8')
        (self.v2 / 'assets').mkdir(parents=True)
        (self.v2 / 'assets/market-futures.json').write_text('{"contracts": []}',
                                                             encoding='utf-8')
        self._calendar = mock.patch('daily_calendar.international_issue_day',
                                    side_effect=fake_calendar, create=True)
        self._calendar.start()
        self.addCleanup(self._calendar.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def test_copies_reviewed_calendar_as_regular_file_not_symlink(self):
        destination, digest = wrapper.copy_reviewed_calendar(
            self.production, self.v2, ISSUE)
        self.assertTrue(destination.is_file())
        self.assertFalse(destination.is_symlink())
        self.assertEqual(destination.read_bytes(), b'{"reviewed": true}')
        self.assertEqual(len(digest), 64)
        self.assertTrue((self.production / 'work/review-inputs' / ISSUE /
                         'calendar.json').is_file())

    def test_rejects_symlink_source_or_destination_and_nonisolated_root(self):
        source = self.production / 'work/review-inputs' / ISSUE / 'calendar.json'
        real = self.production / 'real-calendar.json'
        real.write_bytes(source.read_bytes())
        source.unlink()
        source.symlink_to(real)
        with self.assertRaises(ValueError):
            wrapper.copy_reviewed_calendar(self.production, self.v2, ISSUE)
        source.unlink()
        source.write_bytes(b'{"reviewed": true}')
        with self.assertRaises(ValueError):
            wrapper.copy_reviewed_calendar(self.production, self.production, ISSUE)
        destination = self.v2 / 'work/review-inputs' / ISSUE / 'calendar.json'
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.symlink_to(real)
        with self.assertRaises(ValueError):
            wrapper.copy_reviewed_calendar(self.production, self.v2, ISSUE)

    def test_scheduled_wrapper_uses_explicit_scheduler_provenance(self):
        now = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)
        captured = {}

        def fake_run(*args, **kwargs):
            captured['args'] = args
            captured['kwargs'] = kwargs
            self.assertTrue((self.v2 / 'work/review-inputs' / ISSUE /
                             'calendar.json').is_file())
            self.assertFalse((self.v2 / 'work/review-inputs' / ISSUE /
                              'calendar.json').is_symlink())
            return {'status': 'verified', 'issue': ISSUE, 'slot': '08:40'}

        with mock.patch.object(runner, 'run_scheduled', side_effect=fake_run):
            result = wrapper.run_wrapper(now=now, production_root=self.production,
                                         v2_root=self.v2, scheduled=True)
        self.assertEqual(captured['kwargs']['shadow_mode'], True)
        self.assertEqual(captured['kwargs']['provenance'], runner.SCHEDULED_PROVENANCE)
        self.assertEqual(captured['kwargs']['scheduled'], True)
        self.assertEqual(captured['kwargs']['root'], self.v2)
        self.assertTrue(result['no_send'])
        self.assertTrue(result['calendar_copy'].endswith('calendar.json'))

    def test_manual_now_wrapper_is_not_scheduled_provenance(self):
        now = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)
        captured = {}

        def fake_run(*args, **kwargs):
            captured.update(kwargs)
            return {'status': 'verified', 'issue': ISSUE, 'slot': '08:40'}

        with mock.patch.object(runner, 'run_scheduled', side_effect=fake_run):
            result = wrapper.run_wrapper(now=now, production_root=self.production,
                                         v2_root=self.v2, scheduled=False)
        self.assertIsNone(captured['provenance'])
        self.assertFalse(captured['scheduled'])
        self.assertTrue(result['manual_replay'])
        with mock.patch.object(runner, 'run_scheduled', side_effect=fake_run), \
             mock.patch('builtins.print'):
            code = wrapper.main(['--now', now.isoformat(),
                                 '--production-root', str(self.production),
                                 '--v2-root', str(self.v2)])
        self.assertEqual(code, 1)
        self.assertIsNone(captured['provenance'])
        self.assertFalse(captured['scheduled'])

    def test_all_closed_day_skips_before_calendar_copy_and_runner(self):
        closed = datetime(2026, 1, 1, 8, 40, tzinfo=ATHENS)
        production_calendar = (self.production / 'work/review-inputs/2026-01-01/calendar.json')
        production_calendar.parent.mkdir(parents=True)
        production_calendar.write_text('{"reviewed": true}', encoding='utf-8')
        with mock.patch.object(runner, 'run_scheduled') as run:
            result = wrapper.run_wrapper(now=closed, production_root=self.production,
                                         v2_root=self.v2, scheduled=True)
        self.assertEqual((result['status'], result['reason']), ('held', 'market_closed'))
        self.assertEqual(result['calendar_status'], 'closed')
        self.assertFalse(result['ledger_eligible'])
        self.assertFalse(result['genuine'])
        self.assertTrue(result['no_send'])
        self.assertIsNone(result['calendar_copy'])
        run.assert_not_called()
        self.assertFalse((self.v2 / 'work/review-inputs/2026-01-01/calendar.json').exists())

    def test_unknown_calendar_holds_before_calendar_copy_and_runner(self):
        now = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)
        with mock.patch('daily_calendar.international_issue_day',
                        side_effect=daily_calendar.CalendarError('outside supported table'),
                        create=True), \
             mock.patch.object(runner, 'run_scheduled') as run:
            result = wrapper.run_wrapper(now=now, production_root=self.production,
                                         v2_root=self.v2, scheduled=True)
        self.assertEqual((result['status'], result['reason']),
                         ('held', 'calendar_unknown'))
        self.assertEqual(result['calendar_status'], 'unknown')
        self.assertFalse(result['ledger_eligible'])
        self.assertFalse(result['genuine'])
        run.assert_not_called()
        self.assertFalse((self.v2 / 'work/review-inputs' / ISSUE / 'calendar.json').exists())
        self.assertEqual(shadow.load_ledger(self.v2)['records'], [])

    def test_outside_shadow_slot_does_not_copy_or_call_runner(self):
        with mock.patch.object(runner, 'run_scheduled') as run:
            result = wrapper.run_wrapper(
                now=datetime(2026, 12, 8, 9, 0, tzinfo=ATHENS),
                production_root=self.production, v2_root=self.v2, scheduled=True)
        self.assertEqual((result['status'], result['reason']), ('held', 'outside_slot'))
        run.assert_not_called()
        self.assertFalse((self.v2 / 'work/review-inputs' / ISSUE / 'calendar.json').exists())

    def test_scheduled_main_without_now_passes_none_to_runner(self):
        fixed = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)
        with mock.patch.object(wrapper.checkpoint, 'now_athens', return_value=fixed), \
             mock.patch.object(runner, 'run_scheduled',
                               return_value={'status': 'verified', 'issue': ISSUE,
                                             'slot': '08:40'}) as run, \
             contextlib.redirect_stdout(io.StringIO()):
            code = wrapper.main(['--production-root', str(self.production),
                                 '--v2-root', str(self.v2), '--json'])
        self.assertEqual(code, 0)
        self.assertIsNone(run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs['provenance'], runner.SCHEDULED_PROVENANCE)
        self.assertTrue(run.call_args.kwargs['scheduled'])
        self.assertTrue((self.v2 / 'work/review-inputs' / ISSUE / 'calendar.json').is_file())

    def _complete_ledger(self):
        for day in TEN_DAYS:
            shadow.append_genuine(self.v2, genuine_record(day))
        info = shadow.completed_status(self.v2)
        self.assertTrue(info)
        self.assertEqual(info['completed_as_of'], TEN_DAYS[-1])
        return info

    def test_ten_genuine_days_persist_completion_and_stop_future_runs(self):
        self._complete_ledger()
        before = shadow.ledger_path(self.v2).read_bytes()
        future = datetime(2026, 12, 21, 8, 40, tzinfo=ATHENS)
        result = runner.run_scheduled(future, root=self.v2, shadow_mode=True,
                                      provenance=runner.SCHEDULED_PROVENANCE,
                                      scheduled=True)
        self.assertEqual(result['status'], checkpoint.STATUS_VERIFIED)
        self.assertEqual((result['stage'], result['reason']),
                         ('completed', 'shadow_completed_10_days'))
        self.assertTrue(result['completed'])
        self.assertFalse(result['ledger_eligible'])
        self.assertEqual(shadow.ledger_path(self.v2).read_bytes(), before)
        self.assertFalse(checkpoint.Checkpoint.exists(
            shadow.shadow_state_root(self.v2), date(2026, 12, 21)))
        # A later as-of date does not reset the persisted completion.
        status = shadow.streak_status(self.v2, as_of='2027-01-15')
        self.assertTrue(status['ten_consecutive'])
        self.assertTrue(status['completed'])
        self.assertEqual(status['streak'], 10)
        # Future execution is refused without adding ledger entries.
        with self.assertRaises(shadow.ShadowError):
            shadow.append_genuine(self.v2, genuine_record('2026-12-21'))
        self.assertEqual(len(shadow.load_ledger(self.v2)['records']), 10)

    def test_wrapper_stops_before_calendar_copy_after_completion(self):
        self._complete_ledger()
        future = datetime(2026, 12, 21, 8, 40, tzinfo=ATHENS)
        future_calendar = (self.production / 'work/review-inputs/2026-12-21/calendar.json')
        future_calendar.parent.mkdir(parents=True)
        future_calendar.write_text('{"reviewed": true}', encoding='utf-8')
        with mock.patch.object(runner, 'run_scheduled') as run:
            result = wrapper.run_wrapper(now=future, production_root=self.production,
                                         v2_root=self.v2, scheduled=True)
        self.assertEqual((result['status'], result['reason']),
                         ('verified', 'shadow_completed_10_days'))
        self.assertTrue(result['completed'])
        run.assert_not_called()
        self.assertFalse((self.v2 / 'work/review-inputs/2026-12-21/calendar.json').exists())

    def test_missing_production_calendar_without_cache_holds_without_late_fetch(self):
        now = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)
        source = self.production / 'work/review-inputs' / ISSUE / 'calendar.json'
        source.unlink()
        with mock.patch.object(ff, 'fetch_feed',
                               side_effect=AssertionError('late fetch forbidden')) as fetch, \
                mock.patch.object(runner, 'run_scheduled') as run:
            result = wrapper.run_wrapper(now=now, production_root=self.production,
                                         v2_root=self.v2, scheduled=True)
        self.assertEqual(result['status'], 'held')
        self.assertTrue(result['reason'].startswith('calendar_cache_missing:'))
        fetch.assert_not_called()
        run.assert_not_called()
        self.assertFalse((self.v2 / 'work/review-inputs' / ISSUE / 'calendar.json').exists())

    def test_prefetched_cache_reused_at_0840_and_retry_without_fetch(self):
        issue = '2027-01-04'
        state = {'now': datetime(2027, 1, 4, 7, 35, tzinfo=ATHENS)}
        raw = json.dumps([{
            'title': 'TEST private offline FF fixture', 'country': 'USD',
            'date': '2027-01-04T08:30:00-05:00', 'impact': 'High',
            'forecast': '1.0%', 'previous': '0.9%'}]).encode('utf-8')

        def fetch_feed():
            state['now'] = datetime(2027, 1, 4, 7, 35, 42, tzinfo=ATHENS)
            return raw, ff.FEED

        with mock.patch('daily_calendar.international_issue_day',
                        side_effect=lambda day: day.weekday() < 5):
            cached = prefetch.run(root=self.v2, production_root=self.production,
                                  clock=lambda: state['now'], fetch_feed=fetch_feed)
            self.assertEqual(cached['status'], 'prefetched')
            with mock.patch.object(ff, 'fetch_feed',
                                   side_effect=AssertionError('must reuse cache')) as fetch, \
                    mock.patch.object(runner, 'run_scheduled',
                                      return_value={'status': 'verified', 'issue': issue,
                                                    'slot': '08:40'}) as run:
                first = wrapper.run_wrapper(now=datetime(2027, 1, 4, 8, 40, tzinfo=ATHENS),
                                            production_root=self.production,
                                            v2_root=self.v2, scheduled=True)
                second = wrapper.run_wrapper(now=datetime(2027, 1, 4, 8, 55, tzinfo=ATHENS),
                                             production_root=self.production,
                                             v2_root=self.v2, scheduled=True)
        self.assertEqual(first['status'], 'verified')
        self.assertEqual(first['calendar_origin'], 'v2_ff_cache')
        self.assertEqual(second['status'], 'verified')
        self.assertEqual(second['calendar_origin'], 'v2_ff_cache')
        fetch.assert_not_called()
        self.assertEqual(run.call_count, 2)
        destination = self.v2 / 'work/review-inputs' / issue / 'calendar.json'
        self.assertTrue(destination.is_file())
        self.assertFalse(destination.is_symlink())
        packet = json.loads(destination.read_text(encoding='utf-8'))
        self.assertEqual(packet['issue_date'], issue)
        self.assertEqual(cached['calendar_sha256'],
                         __import__('hashlib').sha256(destination.read_bytes()).hexdigest())
        checked = daily_calendar.load_evidence(date.fromisoformat(issue), destination)
        self.assertEqual(checked['watch'][0]['name'], 'TEST private offline FF fixture')

    def test_existing_production_calendar_does_not_use_cache_or_fetch(self):
        now = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)
        with mock.patch.object(wrapper, 'cached_independent_ff_calendar',
                               side_effect=AssertionError('cache must not be read')), \
                mock.patch.object(ff, 'fetch_feed',
                                  side_effect=AssertionError('fetch must not run')), \
                mock.patch.object(runner, 'run_scheduled',
                                  return_value={'status': 'verified', 'issue': ISSUE,
                                                'slot': '08:40'}):
            result = wrapper.run_wrapper(now=now, production_root=self.production,
                                         v2_root=self.v2, scheduled=True)
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(result['calendar_origin'], 'production_copy')

    def test_invalid_cached_calendar_holds_without_late_fetch(self):
        now = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)
        source = self.production / 'work/review-inputs' / ISSUE / 'calendar.json'
        source.unlink()
        destination = self.v2 / 'work/review-inputs' / ISSUE / 'calendar.json'
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b'{"reviewed": true}')
        with mock.patch.object(ff, 'fetch_feed',
                               side_effect=AssertionError('late fetch forbidden')), \
                mock.patch.object(runner, 'run_scheduled') as run:
            result = wrapper.run_wrapper(now=now, production_root=self.production,
                                         v2_root=self.v2, scheduled=True)
        self.assertEqual(result['status'], 'held')
        self.assertTrue(result['reason'].startswith('calendar_cache_invalid:'))
        run.assert_not_called()
        self.assertEqual(destination.read_bytes(), b'{"reviewed": true}')

    def test_thin_shell_launcher_is_executable_and_targets_isolated_v2(self):
        script = Path(__file__).resolve().parent / 'daily-v2-shadow-launcher.sh'
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK))
        text = script.read_text(encoding='utf-8')
        self.assertIn('cd /home/hermes/projects/omen-international-v2\n', text)
        self.assertIn('exec /home/hermes/projects/international-markets-release-review/'
                      '.venv-daily/bin/python -B areas/daily_v2_shadow_wrapper.py --json\n',
                      text)
        subprocess.run(['sh', '-n', str(script)], check=True)


if __name__ == '__main__':
    unittest.main()
