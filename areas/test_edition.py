"""Edition date derivation and freshness-gate regression (offline)."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edition as E


class EditionTests(unittest.TestCase):
    def test_weekend_and_future_rejected(self):
        with self.assertRaises(E.EditionError):
            E.parse_report_date('2026-11-21', today=dt.date(2026, 11, 21))
        with self.assertRaises(E.EditionError):
            E.parse_report_date('2026-11-25', today=dt.date(2026, 11, 19))

    def test_derived_dates_for_wednesday(self):
        day = dt.date(2026, 11, 18)
        self.assertEqual(E.prior_session(day), dt.date(2026, 11, 17))
        self.assertEqual(E.prior_friday(day), dt.date(2026, 11, 13))
        self.assertEqual(E.prior_month(day), dt.date(2026, 10, 19))
        self.assertEqual([d.isoformat() for d in E.week_sessions(day)],
                         ['2026-11-16', '2026-11-17', '2026-11-18'])

    def test_monday_derived_dates(self):
        day = dt.date(2026, 11, 16)
        self.assertEqual(E.prior_session(day), dt.date(2026, 11, 13))
        self.assertEqual(E.prior_friday(day), dt.date(2026, 11, 13))
        self.assertEqual([d.isoformat() for d in E.week_sessions(day)], ['2026-11-16'])

    def test_friday_base_is_previous_week(self):
        self.assertEqual(E.prior_friday(dt.date(2026, 11, 13)), dt.date(2026, 11, 6))

    def test_year_end_baseline_per_market(self):
        day = dt.date(2026, 11, 18)
        self.assertEqual(E.year_end_baseline(day, '^GSPC'), dt.date(2025, 12, 31))
        self.assertEqual(E.year_end_baseline(day, 'EXV3.DE'), dt.date(2025, 12, 30))

    def test_prior_month_lands_on_weekday(self):
        derived = E.prior_month(dt.date(2026, 11, 16))
        self.assertLess(derived.weekday(), 5)
        self.assertTrue(25 <= (dt.date(2026, 11, 16) - derived).days <= 35, derived)


if __name__ == '__main__':
    unittest.main()
