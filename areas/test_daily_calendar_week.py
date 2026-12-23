"""Week-ahead Forex Factory calendar: rest of week, all regions, today's releases kept."""
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_calendar as calendar  # noqa: E402
import daily_calendar_ff as ff  # noqa: E402

ATHENS = ZoneInfo('Europe/Athens')


def row(title, country, day, hour, impact='High'):
    return {'title': title, 'country': country, 'impact': impact,
            'date': datetime(day.year, day.month, day.day, hour, 30, tzinfo=ATHENS).isoformat(),
            'forecast': '1.0%', 'previous': '0.9%'}


class WeekCalendar(unittest.TestCase):
    def setUp(self):
        self.issue = date(2026, 12, 22)  # Tuesday
        self.now = datetime(2026, 12, 22, 8, 40, tzinfo=ATHENS)

    def test_keeps_rest_of_week_and_marks_today_released(self):
        import json
        raw = json.dumps([
            row('PCE', 'USD', date(2026, 12, 23), 15),
            row('BOJ', 'JPY', date(2026, 12, 22), 5),      # today, already released
            row('SNB', 'CHF', date(2026, 12, 24), 10),
            row('Old Monday', 'USD', date(2026, 12, 21), 15),
            row('Next Monday', 'USD', date(2026, 12, 28), 15),
        ]).encode()
        packet = ff.build_packet(self.issue, raw, self.now)
        names = [e['name'] for e in packet['events']]
        self.assertEqual(names, ['BOJ', 'PCE', 'SNB'])
        by_name = {e['name']: e for e in packet['events']}
        self.assertTrue(by_name['BOJ']['released'])
        self.assertFalse(by_name['PCE']['released'])
        calendar.validate_ff_evidence(self.issue, packet, as_of=self.now)


if __name__ == '__main__':
    unittest.main()
