"""Synthetic tests for the news window's recorded end time."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo
import daily_news

ATHENS = ZoneInfo('Europe/Athens')
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=ATHENS)


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


class NewsWindowReceiptTests(unittest.TestCase):
    def test_morning_cutoff_is_not_misreported_as_late_fetch_time(self):
        with tempfile.TemporaryDirectory() as d, \
             patch.object(daily_news, 'datetime', FixedDateTime), \
             patch.object(daily_news, 'FEEDS', {}), \
             patch.object(daily_news, 'window_start_for', return_value=NOW - timedelta(hours=18)):
            packet = daily_news.collect('2026-12-09', Path(d))
        self.assertEqual(packet['fetched_at'], NOW.isoformat())
        self.assertEqual(packet['window']['end'], NOW.replace(hour=8, minute=45).isoformat())

    def test_until_now_records_the_actual_fetch_time(self):
        with tempfile.TemporaryDirectory() as d, \
             patch.object(daily_news, 'datetime', FixedDateTime), \
             patch.object(daily_news, 'FEEDS', {}), \
             patch.object(daily_news, 'window_start_for', return_value=NOW - timedelta(hours=18)):
            packet = daily_news.collect('2026-12-09', Path(d), until_now=True)
        self.assertEqual(packet['window']['end'], NOW.isoformat())


if __name__ == '__main__':
    unittest.main()
