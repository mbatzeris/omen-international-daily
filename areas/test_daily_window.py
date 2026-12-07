"""U1/U2 regressions: the 08:40 snapshot rule and the Monday news window."""
import unittest
from datetime import datetime, timedelta

import daily_attempt
import daily_news


class NewsWindowTests(unittest.TestCase):
    def test_monday_starts_on_friday_afternoon(self):
        start = daily_news.window_start_for(datetime.fromisoformat('2026-12-07T08:45:00+02:00'))
        self.assertEqual(start.isoformat(), '2026-12-04T17:00:00+02:00')

    def test_tuesday_starts_on_monday_afternoon(self):
        start = daily_news.window_start_for(datetime.fromisoformat('2026-12-08T08:45:00+02:00'))
        self.assertEqual(start.isoformat(), '2026-12-07T17:00:00+02:00')

    def test_a_market_holiday_uses_the_last_completed_session(self):
        start = daily_news.window_start_for(datetime.fromisoformat('2026-12-25T08:45:00+02:00'))
        self.assertEqual(start.isoformat(), '2026-12-24T17:00:00+02:00')


class SnapshotAgeTests(unittest.TestCase):
    NOW = datetime.fromisoformat('2026-12-07T08:40:30+02:00')

    def test_a_fresh_snapshot_is_accepted(self):
        self.assertFalse(daily_attempt.snapshot_is_stale(
            self.NOW, (self.NOW - timedelta(minutes=5)).isoformat()))

    def test_a_snapshot_older_than_twenty_minutes_is_stale(self):
        self.assertTrue(daily_attempt.snapshot_is_stale(
            self.NOW, (self.NOW - timedelta(minutes=25)).isoformat()))


if __name__ == '__main__':
    unittest.main()
