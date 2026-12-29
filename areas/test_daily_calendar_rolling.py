"""Rolling exchange-calendar coverage for the international daily gate.

Offline unit tests: installed exchange calendars, no source fetches or sends.
"""
from datetime import date, datetime
import unittest
from unittest.mock import patch

from daily_calendar import (CalendarError, international_issue_day,
                            market_session, select_sessions)


def day(value):
    return date.fromisoformat(value)


class RollingCalendarTests(unittest.TestCase):
    def test_jan1_2027_all_cash_venues_closed_and_skipped(self):
        self.assertFalse(international_issue_day(day('2027-01-01')))
        for venue in ('XNYS', 'XNAS', 'SX5E', 'XETR', 'XPAR', 'XLON',
                      'XTKS', 'XHKG', 'XKRX'):
            self.assertIsNone(market_session(venue, day('2027-01-01')))
        plan = select_sessions(day('2027-01-01'))
        self.assertTrue(all(session is None for session in plan.current.values()))
        self.assertEqual(plan.completed['XNYS'].day, day('2026-12-31'))
        self.assertEqual(plan.completed['XETR'].day, day('2026-12-30'))

    def test_jan18_2027_mlk_closes_us_only_and_still_issues(self):
        self.assertIsNone(market_session('XNYS', day('2027-01-18')))
        self.assertIsNone(market_session('XNAS', day('2027-01-18')))
        self.assertIsNotNone(market_session('XLON', day('2027-01-18')))
        self.assertIsNotNone(market_session('XTKS', day('2027-01-18')))
        self.assertIsNotNone(market_session('XKRX', day('2027-01-18')))
        self.assertTrue(international_issue_day(day('2027-01-18')))
        plan = select_sessions(day('2027-01-19'))
        self.assertEqual(plan.completed['XNYS'].day, day('2027-01-15'))
        self.assertEqual(plan.comparison['XNYS'].day, day('2027-01-14'))
        self.assertEqual(plan.completed['XTKS'].day, day('2027-01-19'))

    def test_dec24_2026_early_closes_and_dec25_asia_only(self):
        expected_dec24 = {
            'XNYS': ('2026-12-24T20:00:00+02:00', True),
            'XNAS': ('2026-12-24T20:00:00+02:00', True),
            'SX5E': ('2026-12-24T19:00:00+02:00', False),
            'XPAR': ('2026-12-25T00:59:59.999999+02:00', True),
            'XLON': ('2026-12-24T15:00:00+02:00', True),
            'XTKS': ('2026-12-24T08:30:00+02:00', False),
            'XHKG': ('2026-12-24T06:10:00+02:00', True),
            'XKRX': ('2026-12-24T08:30:00+02:00', False),
        }
        self.assertIsNone(market_session('XETR', day('2026-12-24')))
        for venue, (close, shortened) in expected_dec24.items():
            with self.subTest(venue=venue):
                session = market_session(venue, day('2026-12-24'))
                self.assertIsNotNone(session)
                self.assertEqual(session.close_athens.isoformat(), close)
                self.assertEqual(session.shortened, shortened)
        self.assertTrue(international_issue_day(day('2026-12-24')))

        for venue in ('XNYS', 'XNAS', 'SX5E', 'XETR', 'XPAR', 'XLON', 'XHKG', 'XKRX'):
            self.assertIsNone(market_session(venue, day('2026-12-25')))
        tokyo = market_session('XTKS', day('2026-12-25'))
        self.assertIsNotNone(tokyo)
        self.assertEqual(tokyo.close_athens.isoformat(), '2026-12-25T08:30:00+02:00')
        self.assertFalse(tokyo.shortened)
        self.assertTrue(international_issue_day(day('2026-12-25')))

    def test_2027_early_closes_come_from_the_rolling_calendar(self):
        thanksgiving = market_session('XNYS', day('2027-11-26'))
        self.assertIsNotNone(thanksgiving)
        self.assertTrue(thanksgiving.shortened)
        self.assertEqual(thanksgiving.close_athens.isoformat(), '2027-11-26T20:00:00+02:00')
        hk_eve = market_session('XHKG', day('2027-02-05'))
        self.assertIsNotNone(hk_eve)
        self.assertTrue(hk_eve.shortened)
        self.assertEqual(hk_eve.close_athens.isoformat(), '2027-02-05T06:10:00+02:00')
        xetra_eve = market_session('XETR', day('2026-12-30'))
        self.assertIsNotNone(xetra_eve)
        self.assertTrue(xetra_eve.shortened)
        self.assertEqual(xetra_eve.close_athens.isoformat(), '2026-12-30T16:00:00+02:00')

    def test_uk_bank_holidays_skip_london_but_not_the_international_day(self):
        for holiday in ('2026-05-04', '2026-08-31', '2026-12-28'):
            with self.subTest(holiday=holiday):
                self.assertIsNone(market_session('XLON', day(holiday)))
                self.assertTrue(international_issue_day(day(holiday)))
        self.assertIsNotNone(market_session('XPAR', day('2026-05-04')))
        self.assertIsNotNone(market_session('XTKS', day('2026-08-31')))
        self.assertIsNone(market_session('XPAR', day('2026-12-25')))

    def test_asia_holidays_and_known_exceptions_are_preserved(self):
        for holiday in ('2026-02-17', '2026-02-18', '2026-02-19'):
            self.assertIsNone(market_session('XHKG', day(holiday)))
        self.assertIsNone(market_session('XTKS', day('2026-11-23')))
        self.assertIsNone(market_session('XKRX', day('2026-07-17')))  # known KRX exception
        self.assertIsNotNone(market_session('XKRX', day('2026-07-16')))
        self.assertTrue(international_issue_day(day('2026-07-17')))
        hk_eve = market_session('XHKG', day('2026-02-16'))
        self.assertIsNotNone(hk_eve)
        self.assertTrue(hk_eve.shortened)
        self.assertEqual(hk_eve.close_athens.isoformat(), '2026-02-16T06:10:00+02:00')
        csat = market_session('XKRX', day('2026-11-19'))
        self.assertIsNotNone(csat)
        self.assertFalse(csat.shortened)
        self.assertEqual(csat.close_athens.isoformat(), '2026-11-19T09:30:00+02:00')
        self.assertIsNotNone(market_session('XKRX', day('2026-11-18')))

    def test_select_sessions_rolls_into_2027(self):
        plan = select_sessions(day('2027-01-04'))
        self.assertEqual(plan.cutoff.isoformat(), '2027-01-04T08:40:00+02:00')
        for venue in ('XNYS', 'XNAS', 'SX5E', 'XPAR', 'XLON', 'XHKG'):
            self.assertEqual(plan.completed[venue].day, day('2026-12-31'))
        self.assertEqual(plan.completed['XETR'].day, day('2026-12-30'))
        self.assertEqual(plan.completed['XTKS'].day, day('2027-01-04'))
        self.assertEqual(plan.completed['XKRX'].day, day('2027-01-04'))
        self.assertEqual(plan.comparison['XNYS'].day, day('2026-12-30'))
        self.assertTrue(international_issue_day(day('2027-01-04')))

    def test_unsupported_dates_and_calendar_failure_fail_explicitly(self):
        far_future = day('2099-01-05')
        with self.assertRaises(CalendarError):
            market_session('XNYS', far_future)
        with self.assertRaises(CalendarError):
            select_sessions(far_future)
        with self.assertRaises(CalendarError):
            international_issue_day(far_future)
        with self.assertRaises(CalendarError):
            international_issue_day(day('2099-01-03'))
        with self.assertRaises(CalendarError):
            market_session('XNYS', day('2025-11-19'))
        with self.assertRaises(CalendarError):
            market_session('XNYS', datetime(2027, 1, 4, 12, 0))
        with self.assertRaises(CalendarError):
            international_issue_day(datetime(2027, 1, 4, 12, 0))
        with patch('exchange_calendars.get_calendar', side_effect=RuntimeError('offline missing')):
            with self.assertRaises(CalendarError):
                market_session('XNYS', day('2027-01-04'))
            with self.assertRaises(CalendarError):
                international_issue_day(day('2027-01-04'))
            with self.assertRaises(CalendarError):
                select_sessions(day('2027-01-04'))
        self.assertFalse(international_issue_day(day('2027-01-02')))  # Saturday


if __name__ == '__main__':
    unittest.main()
