"""Shadow mode through the checkpointed runner + strict 10-day ledger tests."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import daily_calendar
import daily_v2_checkpoint as cpmod
import daily_v2_runner as runner
import daily_v2_shadow as shadow
from test_daily_v2_checkpoint import Fixture, ISSUE, SLOTS

ATHENS = ZoneInfo('Europe/Athens')
CALENDAR_FIRST = date(2025, 11, 20)
CALENDAR_LAST = date(2026, 12, 31)
CALENDAR_CLOSED = {date(2026, 1, 1)}


def fake_calendar(day: date) -> bool:
    """Deterministic stand-in for daily_calendar.international_issue_day."""
    if not CALENDAR_FIRST <= day <= CALENDAR_LAST:
        raise daily_calendar.CalendarError(f'calendar date outside supported range: {day}')
    return day.weekday() < 5 and day not in CALENDAR_CLOSED


def genuine_record(issue: str, slot: str = '08:40') -> dict:
    started = datetime.fromisoformat(f'{issue}T{slot}:00').replace(tzinfo=ATHENS)
    completed = started + timedelta(seconds=30)
    return {
        'schema': shadow.SHADOW_SCHEMA,
        'issue': issue,
        'eligible': True,
        'provenance': 'scheduled_shadow',
        'manual_replay': False,
        'slot': slot,
        'started_at': started.isoformat(),
        'completed_at': completed.isoformat(),
        'recorded_at': completed.isoformat(),
        'status': cpmod.STATUS_VERIFIED,
        'genuine': True,
        'false_pass': False,
        'sealed_live': False,
        'delivered': False,
        'media_emitted': False,
        'symlinks': [],
        'checks': {key: True for key in shadow.REQUIRED_CHECKS},
        'inputs_manifest_sha256': 'a' * 64,
        'calendar_sha256': 'c' * 64,
        'receipt_sha256': 'b' * 64,
        'reason': None,
    }


class ShadowModeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.fx = Fixture(self.root)
        self._calendar = mock.patch('daily_calendar.international_issue_day',
                                    side_effect=fake_calendar, create=True)
        self._calendar.start()
        self.addCleanup(self._calendar.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def test_shadow_mode_owns_immutable_inputs_and_never_seals_live(self):
        reviewed = self.root / 'reviewed-calendar.json'
        reviewed.write_text('{"reviewed": true}', encoding='utf-8')
        calendar = self.root / 'work/review-inputs' / ISSUE / 'calendar.json'
        calendar.unlink()
        calendar.symlink_to(reviewed)
        result = self.fx.run('08:40', shadow=True)
        self.assertEqual(result['status'], 'verified')
        self.assertTrue(result.get('shadow'))
        self.assertTrue(result.get('genuine'))
        self.assertFalse(result['delivered'])
        self.assertEqual(self.fx.rehearsal_calls, 1)
        self.assertEqual(self.fx.record_verified_calls, 0)
        state_root = shadow.shadow_state_root(self.root)
        checkpoint = cpmod.Checkpoint.load(state_root, date.fromisoformat(ISSUE))
        copied = checkpoint.frozen_path('inputs/calendar.json')
        self.assertTrue(copied.is_file())
        self.assertFalse(copied.is_symlink())
        self.assertEqual(copied.read_bytes(), reviewed.read_bytes())
        self.assertEqual(list((self.root / 'outputs/market-data').rglob('*')), [])
        for path in (checkpoint.dir / 'inputs').rglob('*'):
            self.assertFalse(path.is_symlink(), path)
        receipts = [json.loads(p.read_bytes()) for p in
                    checkpoint.dir.rglob('release-receipt.json')]
        self.assertEqual([r['status'] for r in receipts], ['rehearsal'])
        self.assertEqual(list(checkpoint.dir.rglob('delivery-receipt.json')), [])
        record = shadow.genuine_for_issue(self.root, ISSUE)
        self.assertIsNotNone(record)
        self.assertTrue(shadow.record_is_genuine(record))
        self.assertEqual(record['provenance'], 'scheduled_shadow')
        self.assertFalse(record['manual_replay'])
        self.assertEqual(len(shadow.load_ledger(self.root)['records']), 1)

    def test_shadow_retry_does_not_make_a_second_rehearsal_call(self):
        first = self.fx.run('08:40', shadow=True)
        self.assertEqual(first['status'], 'verified')
        self.assertEqual(self.fx.rehearsal_calls, 1)
        for slot in ('08:40', '08:55', '09:15'):
            again = self.fx.run(slot, shadow=True)
            self.assertEqual(again['status'], 'verified')
            self.assertTrue(again['duplicate'] or again['already_verified'])
            self.assertEqual(self.fx.rehearsal_calls, 1)
            self.assertEqual(self.fx.record_verified_calls, 0)
        self.assertEqual(len(shadow.load_ledger(self.root)['records']), 1)

    def test_failed_shadow_is_not_ledgered_and_retry_resumes_only_rehearsal(self):
        self.fx.rehearsal_media = True
        first = self.fx.run('08:40', shadow=True)
        self.assertEqual((first['status'], first['stage']), ('held', 'rehearsal'))
        self.assertIn('no_media', first['reason'])
        self.assertEqual(self.fx.rehearsal_calls, 1)
        self.assertEqual((self.fx.collect_calls, self.fx.build_calls, self.fx.news_calls),
                         (1, 1, 1))
        self.assertEqual(shadow.load_ledger(self.root)['records'], [])
        self.assertIsNone(shadow.genuine_for_issue(self.root, ISSUE))
        self.fx.rehearsal_media = False
        second = self.fx.run('08:55', shadow=True)
        self.assertEqual(second['status'], 'verified')
        self.assertEqual((self.fx.collect_calls, self.fx.build_calls, self.fx.news_calls,
                          self.fx.rehearsal_calls), (1, 1, 1, 2))
        self.assertEqual(len(shadow.load_ledger(self.root)['records']), 1)

    def test_live_verified_receipt_from_shadow_is_rejected_and_unledgered(self):
        self.fx.rehearsal_receipt_status = 'live_verified'
        result = self.fx.run('08:40', shadow=True)
        self.assertEqual(result['status'], 'held')
        self.assertIn('no_live_receipt', result['reason'])
        self.assertEqual(self.fx.record_verified_calls, 0)
        self.assertEqual(shadow.load_ledger(self.root)['records'], [])

    def test_shadow_all_closed_day_and_weekend_get_no_model_call_or_credit(self):
        closed = datetime(2026, 1, 1, 8, 40, tzinfo=ATHENS)
        with self.fx.environment():
            result = runner.run_scheduled(closed, root=self.root, shadow_mode=True,
                                          provenance=runner.SCHEDULED_PROVENANCE, scheduled=True)
        self.assertEqual((result['status'], result['reason']),
                         ('held', 'market_closed'))
        self.assertEqual(result['calendar_status'], 'closed')
        self.assertFalse(result['ledger_eligible'])
        self.assertFalse(result['genuine'])
        self.assertEqual(self.fx.collect_calls, 0)
        self.assertEqual(self.fx.rehearsal_calls, 0)
        self.assertFalse(cpmod.Checkpoint.exists(
            shadow.shadow_state_root(self.root), date(2026, 1, 1)))
        weekend = datetime(2026, 12, 26, 8, 40, tzinfo=ATHENS)
        with self.fx.environment():
            result = runner.run_scheduled(weekend, root=self.root, shadow_mode=True,
                                          provenance=runner.SCHEDULED_PROVENANCE, scheduled=True)
        self.assertEqual((result['status'], result['reason']), ('held', 'weekend'))
        self.assertEqual(self.fx.collect_calls, 0)
        self.assertEqual(self.fx.rehearsal_calls, 0)
        self.assertEqual(shadow.load_ledger(self.root)['records'], [])
        # Christmas is an international issue day (Asian venues trade), unlike 1 Jan.
        self.assertTrue(shadow.eligible_weekday(date(2026, 12, 25)))
        self.assertFalse(shadow.eligible_weekday(date(2026, 1, 1)))

    def test_unknown_calendar_is_explicit_hold_before_network_and_no_credit(self):
        with mock.patch('daily_calendar.international_issue_day',
                        side_effect=daily_calendar.CalendarError('outside supported table'),
                        create=True):
            self.assertEqual(shadow.issue_day_status(date(2026, 12, 8)),
                             shadow.ISSUE_UNKNOWN)
            self.assertFalse(shadow.eligible_weekday(date(2026, 12, 8)))
            with self.fx.environment():
                result = runner.run_scheduled(
                    datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS), root=self.root,
                    shadow_mode=True, provenance=runner.SCHEDULED_PROVENANCE,
                    scheduled=True)
        self.assertEqual((result['status'], result['reason']),
                         ('held', 'calendar_unknown'))
        self.assertEqual(result['calendar_status'], 'unknown')
        self.assertFalse(result['ledger_eligible'])
        self.assertFalse(result['genuine'])
        self.assertEqual(self.fx.collect_calls, 0)
        self.assertEqual(self.fx.build_calls, 0)
        self.assertEqual(self.fx.rehearsal_calls, 0)
        self.assertEqual(shadow.load_ledger(self.root)['records'], [])
        self.assertFalse(cpmod.Checkpoint.exists(
            shadow.shadow_state_root(self.root), date(2026, 12, 8)))

    def test_manual_shadow_now_is_ineligible_and_isolated(self):
        result = self.fx.run('08:40', shadow=True, scheduled=False)
        self.assertEqual(result['status'], 'verified')
        self.assertTrue(result['manual_replay'])
        self.assertFalse(result['ledger_eligible'])
        self.assertFalse(result['genuine'])
        self.assertIn('manual-replay', result['checkpoint'])
        self.assertEqual(shadow.load_ledger(self.root)['records'], [])
        self.assertIsNone(shadow.genuine_for_issue(self.root, ISSUE))
        self.assertFalse(cpmod.Checkpoint.exists(
            shadow.shadow_state_root(self.root), date.fromisoformat(ISSUE)))
        self.assertFalse((self.root / 'work' / 'daily-v2' / ISSUE / 'checkpoint.json').exists())
        cp = cpmod.Checkpoint.load(
            Path(result['checkpoint']).parents[2], date.fromisoformat(ISSUE))
        self.assertEqual(cp.state.get('provenance'), 'manual_replay')
        self.assertEqual(self.fx.rehearsal_calls, 1)
        self.assertEqual(self.fx.record_verified_calls, 0)
        record = cp.state.get('shadow_record')
        self.assertFalse(shadow.record_is_genuine(record))

    def test_single_cli_shadow_mode_requires_scheduler_provenance(self):
        code, output = self.fx.cli(['--shadow', '--now', SLOTS['08:40'].isoformat(), '--json'])
        self.assertEqual(code, 1)
        result = json.loads(output)
        self.assertTrue(result['manual_replay'])
        self.assertFalse(result['ledger_eligible'])
        self.assertFalse(result['genuine'])
        self.assertEqual(self.fx.rehearsal_calls, 1)
        self.assertEqual(self.fx.record_verified_calls, 0)
        self.assertEqual(shadow.load_ledger(self.root)['records'], [])
        self.assertNotIn('MEDIA:', output)
        with mock.patch.object(runner, '_clock_fn', return_value=lambda: SLOTS['08:40']):
            code, output = self.fx.cli(['--shadow', '--scheduled', '--json'])
        self.assertEqual(code, 0)
        result = json.loads(output)
        self.assertEqual(result['status'], 'verified')
        self.assertTrue(result['genuine'])
        self.assertFalse(result['manual_replay'])
        self.assertTrue(result['ledger_eligible'])
        self.assertEqual(len(shadow.load_ledger(self.root)['records']), 1)
        self.assertEqual(self.fx.rehearsal_calls, 2)
        self.assertEqual(self.fx.record_verified_calls, 0)
        with mock.patch.object(runner, '_clock_fn', return_value=lambda: SLOTS['08:55']):
            code, output = self.fx.cli(['--shadow', '--scheduled', '--json'])
        self.assertEqual(code, 0)
        again = json.loads(output)
        self.assertTrue(again['duplicate'])
        self.assertEqual(self.fx.rehearsal_calls, 2)
        with mock.patch.object(runner, '_clock_fn',
                               return_value=lambda: datetime(2026, 12, 8, 10, 46, tzinfo=ATHENS)):
            code, output = self.fx.cli(['--shadow', '--scheduled', '--json'])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output)['status'], 'held')
        self.assertNotIn('MEDIA:', output)


class ShadowLedgerTests(unittest.TestCase):
    def setUp(self):
        self._calendar = mock.patch('daily_calendar.international_issue_day',
                                    side_effect=fake_calendar, create=True)
        self._calendar.start()
        self.addCleanup(self._calendar.stop)

    def test_ten_genuine_weekdays_and_holiday_gap_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            days = []
            day = date(2025, 12, 22)
            while len(days) < 10:
                if shadow.eligible_weekday(day):
                    days.append(day.isoformat())
                day += timedelta(days=1)
            self.assertEqual(len(days), 10)
            self.assertNotIn('2026-01-01', days)  # all venues closed, not a missing day
            self.assertIn('2026-01-02', days)
            for issue in days:
                shadow.append_genuine(root, genuine_record(issue))
            status = shadow.streak_status(root, as_of=days[-1])
            self.assertEqual(status['streak'], 10)
            self.assertTrue(status['ten_consecutive'])
            self.assertEqual(status['missing'], [])
            self.assertEqual(status['expected'], days)
            self.assertEqual(len(shadow.load_ledger(root)['records']), 10)

    def test_missing_eligible_weekday_breaks_and_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            days = [date(2026, 12, 7) + timedelta(days=n) for n in range(14)]
            weekdays = [d.isoformat() for d in days if shadow.eligible_weekday(d)][:10]
            for issue in weekdays:
                if issue != weekdays[4]:
                    shadow.append_genuine(root, genuine_record(issue))
            status = shadow.streak_status(root, as_of=weekdays[-1])
            self.assertEqual(status['streak'], 5)
            self.assertFalse(status['ten_consecutive'])
            self.assertEqual(status['status'], 'held')
            self.assertIn(weekdays[4], status['missing'])
            self.assertEqual(status['expected'], weekdays)

    def test_no_manual_replay_or_forged_credit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manual = genuine_record('2026-12-08')
            manual['provenance'] = 'manual_replay'
            manual['manual_replay'] = True
            self.assertFalse(shadow.record_is_genuine(manual))
            with self.assertRaises(shadow.ShadowError):
                shadow.append_genuine(root, manual)
            wrong_day = genuine_record('2026-12-08')
            wrong_day['issue'] = '2026-12-09'  # timestamps still on 08/12
            self.assertFalse(shadow.record_is_genuine(wrong_day))
            holiday = genuine_record('2026-01-01')
            self.assertFalse(shadow.record_is_genuine(holiday))
            with mock.patch('daily_calendar.international_issue_day',
                            side_effect=daily_calendar.CalendarError('outside table'),
                            create=True):
                self.assertFalse(shadow.record_is_genuine(genuine_record('2026-12-08')))
            forged = genuine_record('2026-12-08')
            forged['checks'] = {}
            self.assertFalse(shadow.record_is_genuine(forged))
            label_only = {'issue': '2026-12-08', 'status': 'verified', 'genuine': True}
            self.assertFalse(shadow.record_is_genuine(label_only))
            self.assertEqual(shadow.load_ledger(root)['records'], [])
            # Duplicate attempts cannot add a second credit for one date.
            first = shadow.append_genuine(root, genuine_record('2026-12-08'))
            second = shadow.append_genuine(root, genuine_record('2026-12-08'))
            self.assertEqual(first, second)
            self.assertEqual(len(shadow.load_ledger(root)['records']), 1)
            self.assertEqual(shadow.consecutive_verified_streak([manual], as_of='2026-12-08'), 0)
            self.assertEqual(shadow.streak_status(root, as_of='2026-12-08')['streak'], 1)

    def test_shadow_streak_cli_requires_ten_consecutive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            days = [date(2026, 12, 7) + timedelta(days=n) for n in range(12)]
            weekdays = [d.isoformat() for d in days if shadow.eligible_weekday(d)][:10]
            for issue in weekdays[:-1]:
                shadow.append_genuine(root, genuine_record(issue))
            import contextlib
            import io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = runner.scheduled_main(['--shadow-streak', '--root', str(root),
                                              '--as-of', weekdays[-1], '--json'])
            self.assertEqual(code, 1)
            payload = json.loads(buf.getvalue())
            self.assertFalse(payload['ten_consecutive'])
            self.assertEqual(payload['missing'], [weekdays[-1]])
            shadow.append_genuine(root, genuine_record(weekdays[-1]))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = runner.scheduled_main(['--shadow-streak', '--root', str(root),
                                              '--as-of', weekdays[-1], '--json'])
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload['ten_consecutive'])
            self.assertEqual(payload['streak'], 10)

    def test_unknown_calendar_explicit_hold_and_history_scan_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # Supported history begins at 2025-11-20; scanning stops before it.
            self.assertEqual(shadow.last_eligible_days(date(2025, 11, 21)),
                             ['2025-11-20', '2025-11-21'])
            short = shadow.streak_status(root, as_of='2025-11-21')
            self.assertEqual((short['status'], short['reason']),
                             ('held', 'calendar_history_insufficient'))
            self.assertFalse(short['ten_consecutive'])
            self.assertEqual(shadow.last_eligible_days(date(2027, 1, 15)), [])
            with mock.patch('daily_calendar.international_issue_day',
                            side_effect=daily_calendar.CalendarError('outside table'),
                            create=True):
                unknown = shadow.streak_status(root, as_of='2027-01-15')
            self.assertEqual((unknown['status'], unknown['reason']),
                             ('held', 'calendar_unknown'))
            self.assertFalse(unknown['ten_consecutive'])
            self.assertEqual(unknown['streak'], 0)
            self.assertEqual(unknown['expected'], [])
            self.assertEqual(unknown['missing'], [])


if __name__ == '__main__':
    unittest.main()
