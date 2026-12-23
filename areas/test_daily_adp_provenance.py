"""Synthetic ADP source identity, publication-date and unit regressions."""
import unittest
from datetime import date
from unittest.mock import patch
import daily_extras as d


class ADPProvenanceTests(unittest.TestCase):
    SEARCH = '<a href="/news-releases/adp-national-employment-report-private-sector-employment-increased-by-76-000.html">source</a>'
    BODY = ('Private-sector employment increased by 76,000 jobs in November. '
            'The October total number of jobs added was revised from 86,000 to 67,000.')
    EVENT = {'date': '2026-12-08', 'name': 'ADP Non-Farm Employment Change', 'forecast': '75K'}

    def test_publication_must_match_the_covered_session(self):
        article = '<meta name="date" content="2026-12-02T13:15:00Z">' + self.BODY
        with patch.object(d, 'fetch', side_effect=[self.SEARCH, article]):
            with self.assertRaisesRegex(ValueError, 'publication date'):
                d.adp_row([self.EVENT], date(2026, 12, 8))

    def test_raw_job_counts_are_converted_to_thousands(self):
        article = '<meta name="date" content="2026-12-08T13:15:00Z">' + self.BODY
        with patch.object(d, 'fetch', side_effect=[self.SEARCH, article]):
            row = d.adp_row([self.EVENT], date(2026, 12, 8))
        self.assertEqual((row['prior'], row['actual'], row['unit']), ('67,0', '76,0', 'χιλ.'))
        self.assertEqual(row['cons'], '75,0')

    def test_weekly_release_uses_official_period_and_four_week_values(self):
        search = '<a href="/news-releases/adp-national-employment-report-preliminary-estimate-for-november-21-2026-123.html">source</a>'
        article = ('<meta name="date" content="2026-12-08T13:15:00Z">'
                   'For the four weeks ending November 21, 2026, U.S. private employers added '
                   'an average of 9,000 jobs per week. '
                   'Week ending Change (Four-week moving average, seasonally adjusted) '
                   '11/21/2026 9,000 11/14/2026 16,500 11/7/2026 21,000')
        events = [{'date':'2026-12-08', 'name':'ADP Weekly Employment Change',
                   'athens_at':'2026-12-08T15:15:00+02:00', 'forecast':''}]
        with patch.object(d, 'fetch', side_effect=[search, article]):
            row = d.adp_weekly_row(events, date(2026, 12, 8))
        self.assertEqual(row['period'], '21/11/2026')
        self.assertEqual((row['actual'], row['prior']), ('9,0', '16,5'))
        self.assertEqual(row['unit'], 'χιλ./εβδ.')
        self.assertIn('4 εβδομάδων', row['name'])

    def test_negative_monthly_print_keeps_its_sign(self):
        sample = ('Private-sector employment decreased by 33,000 jobs in November. '
                  'The October total was revised from 86,000 to 67,000.')
        parsed = d.parse_adp(sample, '2026')
        self.assertEqual(parsed['actual'], -33000)
        self.assertEqual(parsed['prior'], 67000)

    def test_weekly_name_variant_cannot_route_to_the_monthly_release(self):
        event = {'date': '2026-12-08', 'name': 'ADP Non-Farm Employment Change Weekly',
                 'athens_at': '2026-12-08T15:15:00+02:00', 'forecast': ''}
        with patch.object(d, 'fetch', side_effect=AssertionError('must not fetch')):
            with self.assertRaisesRegex(ValueError, 'no ADP'):
                d.adp_row([event], date(2026, 12, 8))

    def test_weekly_adp_event_cannot_trigger_monthly_release(self):
        event = {'date': '2026-12-08', 'name': 'ADP Weekly Employment Change', 'forecast': ''}
        with patch.object(d, 'fetch', side_effect=AssertionError('must not fetch')):
            with self.assertRaisesRegex(ValueError, 'no ADP'):
                d.adp_row([event], date(2026, 12, 8))


if __name__ == '__main__':
    unittest.main()
