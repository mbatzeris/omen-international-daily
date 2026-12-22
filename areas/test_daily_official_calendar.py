"""Synthetic official calendar boundary and chronological ordering tests."""
import unittest
from datetime import date
from unittest.mock import patch
import daily_extras as d


class OfficialFedCalendarTests(unittest.TestCase):
    def test_strategy_meeting_is_not_a_fomc_decision(self):
        html = ('2027 FOMC Meetings October 26-27 Monetary Policy Strategy Meeting November 16-17 '
                'Note: A two-day meeting is scheduled for January 25-26, 2028.')
        with patch.object(d, 'fetch', return_value=html):
            self.assertIsNone(d.next_fomc_decision(date(2027, 10, 27)))

    def test_forward_calendar_sorts_across_year_boundary(self):
        event = {'date':'2026-12-09', 'impact':'High', 'country':'USD',
                 'athens_at':'2026-12-09T21:00:00+02:00', 'name':'FOMC Statement', 'forecast':''}
        with patch.object(d, 'next_employment_report', return_value=date(2027, 1, 8)), \
             patch.object(d, 'next_fomc_decision', return_value=date(2027, 1, 27)):
            rows, _sources = d.forward_rows(date(2026, 12, 9), [event])
        self.assertEqual([row[0].split()[-1] for row in rows], ['09/12', '08/01', '27/01'])

    def test_prior_year_section_cannot_be_read_as_current_year(self):
        html = '2026 FOMC Meetings December 8-9 2025 FOMC Meetings December 9-10'
        with patch.object(d, 'fetch', return_value=html):
            self.assertIsNone(d.next_fomc_decision(date(2026, 12, 9)))


if __name__ == '__main__':
    unittest.main()
