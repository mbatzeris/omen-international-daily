"""Offline tests for the edition extras: no network calls."""
import unittest
from datetime import date
from unittest.mock import patch

import daily_extras


def event(day, hour, country, impact, name):
    return {'name': name, 'country': country, 'impact': impact,
            'forecast': '', 'previous': '',
            'date': day.isoformat(), 'athens_at': f'{day.isoformat()}T{hour:02d}:00:00+02:00'}


class ExtrasTests(unittest.TestCase):
    def test_session_day_skips_the_weekend(self):
        self.assertEqual(daily_extras.session_day(date(2026, 12, 7)), date(2026, 12, 4))
        self.assertEqual(daily_extras.session_day(date(2026, 12, 3)), date(2026, 12, 2))

    def test_greek_cell_keeps_the_house_format(self):
        self.assertEqual(daily_extras.greek_cell(7.74, 'εκατ.'), '7,74')
        self.assertEqual(daily_extras.greek_cell('55.4', 'μονάδες'), '55,4')
        self.assertEqual(daily_extras.greek_cell('—', '%'), '—')

    def test_forward_rows_filter_regions_and_impact_and_sort(self):
        issue = date(2026, 12, 2)
        events = [
            event(issue, 2, 'AUD', 'High', 'GDP q/q'),
            event(issue, 10, 'EUR', 'High', 'ECB President Lagarde Speaks'),
            event(issue, 15, 'USD', 'Low', 'Some low event'),
            event(issue, 16, 'GBP', 'Medium', 'BoE speak'),
        ]
        with patch.object(daily_extras, 'next_employment_report', return_value=date(2026, 12, 4)), \
                patch.object(daily_extras, 'next_fomc_decision', return_value=date(2026, 12, 9)):
            rows, sources = daily_extras.forward_rows(issue, events)
        names = [row[3] for row in rows]
        self.assertNotIn('GDP q/q', names)
        self.assertIn('Ομιλία της προέδρου της ΕΚΤ Christine Lagarde', names)
        self.assertIn('BoE speak', names)  # unknown events stay in English
        self.assertIn('Έκθεση απασχόλησης', names)
        self.assertIn('Απόφαση Fed', names)
        stamps = [(int(r[0].split()[1][:2]), int(r[0].split()[1][3:]), r[1]) for r in rows]
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual({'Federal Reserve', 'Forex Factory', 'U.S. Bureau of Labor Statistics'},
                         {s['publisher'] for s in sources})

    def test_the_designate_speech_is_translated(self):
        issue = date(2026, 12, 7)
        events = [event(issue, 15, 'EUR', 'High', 'ECB President-Designate Hernandez de Cos Speaks'),
                  event(issue, 15, 'EUR', 'High', 'ECB President-Designate Someone Else Speaks')]
        with patch.object(daily_extras, 'next_employment_report', return_value=None), \
                patch.object(daily_extras, 'next_fomc_decision', return_value=None):
            rows, _ = daily_extras.forward_rows(issue, events)
        titles = [row[3] for row in rows]
        self.assertIn('Ομιλία του ορισθέντος προέδρου της ΕΚΤ Πάμπλο Ερνάντεθ ντε Κος', titles)
        self.assertIn('Ομιλία του ορισθέντος προέδρου της ΕΚΤ Someone Else', titles)

    def test_has_release_is_session_scoped(self):
        events = [event(date(2026, 12, 1), 17, 'USD', 'Medium', 'JOLTS Job Openings')]
        self.assertTrue(daily_extras.has_release(events, date(2026, 12, 1), 'JOLTS'))
        self.assertFalse(daily_extras.has_release(events, date(2026, 12, 2), 'JOLTS'))


if __name__ == '__main__':
    unittest.main()


class AdpRowTests(unittest.TestCase):
    SAMPLE = ('Private-sector employment increased by 76,000 jobs in November, according to the ADP National '
              'Employment Report. The October total number of jobs added was revised from 86,000 to 67,000.')

    def test_parse_reads_actual_prior_and_period(self):
        parsed = daily_extras.parse_adp(self.SAMPLE, '2026')
        self.assertEqual(parsed['actual'], 76000)
        self.assertEqual(parsed['prior'], 67000)
        self.assertEqual(parsed['period'], 'Νοέ. 2026')

    def test_adp_row_absent_when_the_source_is_missing(self):
        events = [event(date(2026, 12, 3), 15, 'USD', 'Low', 'ADP Weekly Employment Change')]
        with patch.object(daily_extras, 'fetch', side_effect=AssertionError('must not fetch')):
            with self.assertRaisesRegex(ValueError, 'no ADP release'):
                daily_extras.adp_row(events, date(2026, 12, 3))
