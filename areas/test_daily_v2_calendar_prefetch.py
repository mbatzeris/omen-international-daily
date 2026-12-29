"""Tests for the v2 no-send FF calendar prefetch cache and launcher."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import daily_calendar_ff as ff
import daily_v2_calendar_prefetch as prefetch
import daily_v2_shadow as shadow

ATHENS = ZoneInfo('Europe/Athens')
ISSUE = '2026-12-08'


def raw_feed(issue=ISSUE, title='TEST private offline FF fixture'):
    return json.dumps([{
        'title': title, 'country': 'USD',
        'date': f'{issue}T08:30:00-05:00', 'impact': 'High',
        'forecast': '1.0%', 'previous': '0.9%'}]).encode('utf-8')


class CalendarPrefetchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / 'v2'
        self.production = self.base / 'production'
        self.root.mkdir()
        self.production.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, start, raw, *, completion=None, fetch=None):
        state = {'now': start}
        calls = []

        def clock():
            return state['now']

        def fetch_feed():
            calls.append('fetch')
            if completion is not None:
                state['now'] = completion
            return (raw if fetch is None else fetch), ff.FEED

        result = prefetch.run(root=self.root, production_root=self.production,
                              clock=clock, fetch_feed=fetch_feed)
        return result, calls, state

    def test_fetch_timestamps_after_response_and_caches_immutable_privately(self):
        start = datetime(2026, 12, 8, 7, 35, tzinfo=ATHENS)
        completion = datetime(2026, 12, 8, 7, 35, 42, tzinfo=ATHENS)
        result, calls, state = self._run(start, raw_feed(), completion=completion)
        self.assertEqual(result['status'], 'prefetched', result)
        self.assertEqual(calls, ['fetch'])
        self.assertEqual(result['started_at'], start.isoformat())
        self.assertEqual(result['checked_at'], '2026-12-08T07:35:42+02:00')
        self.assertNotEqual(result['checked_at'], start.isoformat())
        self.assertEqual(state['now'], completion)
        path = self.root / 'work/review-inputs' / ISSUE / 'calendar.json'
        source = self.root / 'work/review-inputs' / ISSUE / 'sources' / f'ff-calendar-{ISSUE}.json'
        self.assertTrue(path.is_file())
        self.assertFalse(path.is_symlink())
        self.assertTrue(source.is_file())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE(source.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        packet = json.loads(path.read_text(encoding='utf-8'))
        checked = packet['coverage']['watch.US']['sources'][0]['checked_at']
        self.assertEqual(checked, '2026-12-08T07:35:42+02:00')
        self.assertEqual(packet['source_route'], 'forex_factory')
        self.assertEqual(len(packet['events']), 1)
        self.assertEqual(path.read_bytes(), source.read_bytes())
        self.assertFalse((self.production / 'work').exists())
        cached_path, digest = prefetch.load_cached_calendar(self.root, ISSUE)
        self.assertEqual(cached_path, path)
        self.assertEqual(digest, result['calendar_sha256'])
        # Same day at 08:15: reuse the immutable cache, never fetch again.
        with mock.patch.object(ff, 'fetch_feed',
                               side_effect=AssertionError('cached prefetch must not fetch')):
            second = prefetch.run(
                root=self.root, production_root=self.production,
                clock=lambda: datetime(2026, 12, 8, 8, 15, tzinfo=ATHENS))
        self.assertEqual(second['status'], 'cached')
        self.assertEqual(second['reason'], 'calendar_already_cached')
        self.assertEqual(second['calendar_sha256'], result['calendar_sha256'])
        self.assertEqual(path.read_bytes(), source.read_bytes())

    def test_real_clock_crossing_0840_during_response_is_held_not_backdated(self):
        start = datetime(2026, 12, 8, 8, 39, 50, tzinfo=ATHENS)
        completion = datetime(2026, 12, 8, 8, 40, 1, tzinfo=ATHENS)
        result, calls, _state = self._run(start, raw_feed(), completion=completion)
        self.assertEqual(result['status'], 'held', result)
        self.assertIn('checked after the edition cutoff', result['reason'])
        self.assertEqual(calls, ['fetch'])
        self.assertEqual(result['started_at'], start.isoformat())
        self.assertFalse((self.root / 'work/review-inputs' / ISSUE / 'calendar.json').exists())
        self.assertFalse((self.root / 'work/review-inputs' / ISSUE / 'sources').exists())

    def test_start_at_or_after_cutoff_refuses_fetch(self):
        for at in (datetime(2026, 12, 8, 8, 40, 0, tzinfo=ATHENS),
                   datetime(2026, 12, 8, 8, 40, 1, tzinfo=ATHENS)):
            with self.subTest(at=at.isoformat()):
                result, calls, _state = self._run(at, raw_feed(), completion=at)
                self.assertEqual(result['status'], 'held')
                self.assertEqual(result['reason'], 'late_fetch_refused')
                self.assertEqual(calls, [])
                self.assertFalse((self.root / 'work/review-inputs' / ISSUE / 'calendar.json').exists())

    def test_empty_or_wrong_week_ff_feed_is_held_without_false_empty_cache(self):
        start = datetime(2026, 12, 8, 7, 35, tzinfo=ATHENS)
        wrong_week = json.dumps([{
            'title': 'TEST stale week row', 'country': 'USD',
            'date': '2026-12-01T08:30:00-05:00', 'impact': 'High',
            'forecast': '1.0%', 'previous': '0.9%'}]).encode('utf-8')
        for raw, phrase in ((b'[]', 'empty Forex Factory feed'),
                            (wrong_week, 'no rows for the issue week')):
            with self.subTest(phrase=phrase):
                result, calls, _state = self._run(start, raw, completion=start)
                self.assertEqual(result['status'], 'held')
                self.assertIn(phrase, result['reason'])
                self.assertEqual(calls, ['fetch'])
                self.assertFalse((self.root / 'work/review-inputs' / ISSUE / 'calendar.json').exists())

    def test_skip_closed_completed_unknown_and_production_present(self):
        start = datetime(2026, 12, 8, 7, 35, tzinfo=ATHENS)
        with mock.patch.object(ff, 'fetch_feed',
                               side_effect=AssertionError('skip must not fetch')):
            with mock.patch.object(prefetch.shadow, 'issue_day_status',
                                   return_value=shadow.ISSUE_CLOSED):
                closed = prefetch.run(root=self.root, production_root=self.production,
                                      clock=lambda: start)
            self.assertEqual((closed['status'], closed['reason']), ('skipped', 'market_closed'))
            with mock.patch.object(prefetch.shadow, 'issue_day_status',
                                   return_value=shadow.ISSUE_UNKNOWN):
                unknown = prefetch.run(root=self.root, production_root=self.production,
                                       clock=lambda: start)
            self.assertEqual((unknown['status'], unknown['reason']), ('held', 'calendar_unknown'))
            with mock.patch.object(prefetch.shadow, 'completed_status',
                                   return_value={'completed_as_of': '2026-12-05'}):
                completed = prefetch.run(root=self.root, production_root=self.production,
                                         clock=lambda: start)
            self.assertEqual((completed['status'], completed['reason']),
                             ('skipped', 'shadow_completed_10_days'))
            production_calendar = (self.production / 'work/review-inputs' / ISSUE
                                   / 'calendar.json')
            production_calendar.parent.mkdir(parents=True)
            production_calendar.write_bytes(b'{"reviewed": true}')
            present = prefetch.run(root=self.root, production_root=self.production,
                                   clock=lambda: start)
            self.assertEqual((present['status'], present['reason']),
                             ('skipped', 'production_calendar_present'))
            self.assertEqual(production_calendar.read_bytes(), b'{"reviewed": true}')
            self.assertFalse((self.root / 'work/review-inputs' / ISSUE / 'calendar.json').exists())

    def test_invalid_existing_cache_held_and_never_overwritten(self):
        destination = self.root / 'work/review-inputs' / ISSUE / 'calendar.json'
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b'{"reviewed": true}')
        start = datetime(2026, 12, 8, 7, 35, tzinfo=ATHENS)
        with mock.patch.object(ff, 'fetch_feed',
                               side_effect=AssertionError('invalid cache must not fetch')):
            result = prefetch.run(root=self.root, production_root=self.production,
                                  clock=lambda: start)
        self.assertEqual(result['status'], 'held')
        self.assertTrue(result['reason'].startswith('calendar_cache_invalid:'))
        self.assertEqual(destination.read_bytes(), b'{"reviewed": true}')

    def test_launcher_is_executable_standalone_v2_and_no_send(self):
        script = Path(__file__).resolve().parent / 'daily-v2-calendar-launcher.sh'
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK))
        text = script.read_text(encoding='utf-8')
        self.assertIn('cd /home/hermes/projects/omen-international-v2\n', text)
        self.assertIn('umask 077\n', text)
        self.assertIn('exec /home/hermes/projects/international-markets-release-review/'
                      '.venv-daily/bin/python -B areas/daily_v2_calendar_prefetch.py --json\n',
                      text)
        self.assertNotIn('international-markets-release-review/areas', text)
        subprocess.run(['sh', '-n', str(script)], check=True)
        # CLI exits zero on a skipped day and does not contact FF.
        today = datetime.now(ATHENS).date()
        production_calendar = (self.production / 'work/review-inputs' / str(today)
                               / 'calendar.json')
        production_calendar.parent.mkdir(parents=True)
        production_calendar.write_bytes(b'{"reviewed": true}')
        with mock.patch.object(ff, 'fetch_feed',
                               side_effect=AssertionError('CLI skip must not fetch')), \
                mock.patch('builtins.print'):
            code = prefetch.main(['--root', str(self.root),
                                  '--production-root', str(self.production), '--json'])
        self.assertEqual(code, 0)


if __name__ == '__main__':
    unittest.main()
