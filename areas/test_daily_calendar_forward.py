"""The reviewed calendar packet must feed the PDF's forward_rows (no silent calendar loss)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_rehearsal as rehearsal  # noqa: E402


class CalendarForward(unittest.TestCase):
    def test_with_calendar_fills_forward_rows_from_watch_events(self):
        payload = {'watch': [], 'issue_date': '2026-12-23'}
        checked = {
            'issue_date': '2026-12-23',
            'coverage': {'watch.US': {'status': 'reviewed'}, 'watch.EU': {'status': 'reviewed'}},
            'watch': [{
                'id': 'ff-1', 'name': 'Core PCE Price Index m/m', 'country': 'USD',
                'impact': 'High', 'period': '', 'unit': '',
                'prior': {'value': '0.3'}, 'consensus': {'value': '0.2'},
                'athens_at': '2026-12-23T15:30:00+02:00',
                'source': {'publisher': 'Forex Factory'},
            }],
            'previous': [],
        }
        edition = rehearsal.with_calendar(payload, checked)
        self.assertTrue(edition['forward_rows'])
        row = edition['forward_rows'][0]
        self.assertEqual(row[1], '15:30')
        self.assertEqual(row[2], 'ΗΠΑ')
        self.assertIn('PCE', row[3])
        self.assertEqual(row[4], '0,2')
        self.assertIn('Forex Factory', edition['forward_source'])


if __name__ == '__main__':
    unittest.main()
