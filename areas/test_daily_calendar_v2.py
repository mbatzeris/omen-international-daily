"""Canonical deterministic dated calendar: reviewed watch -> forward_rows."""
import unittest
from unittest.mock import patch
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_extras  # noqa: E402
import daily_rehearsal as rehearsal  # noqa: E402


def event(name, country, when, *, impact='High', prior=None, consensus=None, ident=None):
    row = {
        'id': ident or f'ff-{country}-{name}',
        'slot': 'watch.US' if country == 'USD' else 'watch.EU',
        'impact': impact, 'country': country, 'name': name,
        'period': '', 'unit': '', 'athens_at': when,
        'source': {'publisher': 'Forex Factory'},
    }
    if prior is not None:
        row['prior'] = {'value': prior}
    if consensus is not None:
        row['consensus'] = {'value': consensus}
    return row


def checked(events):
    return {
        'issue_date': '2026-12-23',
        'coverage': {'watch.US': {'status': 'reviewed'}, 'watch.EU': {'status': 'reviewed'}},
        'watch': events, 'previous': [],
    }


class CanonicalCalendarTests(unittest.TestCase):
    def test_23_dec_pce_gdp_and_jpy_cny_chf_are_canonical_and_deterministic(self):
        events = [
            event('Core PCE Price Index m/m', 'USD', '2026-12-23T15:30:00+02:00',
                  prior='0.3%', consensus='0.2%', ident='pce'),
            event('Final GDP q/q', 'USD', '2026-12-23T15:30:00+02:00',
                  prior='4.3%', consensus='4.3%', ident='gdp'),
            event('BOJ Gov Ueda Speaks', 'JPY', '2026-12-24T03:05:00+02:00', ident='boj'),
            event('China Loan Prime Rate', 'CNY', '2026-12-24T04:00:00+02:00',
                  prior='3.0%', consensus='3.0%', ident='lpr'),
            event('SNB Policy Rate', 'CHF', '2026-12-24T10:30:00+02:00',
                  prior='0.0%', consensus='0.0%', ident='snb'),
        ]
        payload = {'issue_date': '2026-12-23', 'watch': [], 'forward_rows': []}
        first = rehearsal.with_calendar(payload, checked(events))
        second = rehearsal.with_calendar(payload, checked(list(reversed(events))))
        self.assertEqual(first['forward_rows'], second['forward_rows'])
        self.assertEqual(first['calendar_rows'], second['calendar_rows'])
        rows = first['forward_rows']
        self.assertEqual([row[1] for row in rows], ['15:30', '15:30', '03:05', '04:00', '10:30'])
        self.assertEqual([row[2] for row in rows], ['ΗΠΑ', 'ΗΠΑ', 'Ιαπωνία', 'Κίνα', 'Ελβετία'])
        titles = [row[3] for row in rows]
        self.assertIn('Δείκτης τιμών PCE, βασικός, μηνιαίος', titles)
        self.assertIn('ΑΕΠ, τελικό, τριμηνιαίο', titles)
        self.assertIn('BOJ Gov Ueda Speaks', titles)
        self.assertEqual(rows[0][0], 'Τετ. 23/12')
        self.assertEqual(rows[2][0], 'Πέμ. 24/12')
        self.assertEqual(rows[0][4], '0,2%')
        self.assertEqual(first['calendar_status'], 'events')
        self.assertIn('Forex Factory', first['forward_source'])

    def test_existing_verified_events_are_preserved_without_live_fetch(self):
        payload = {
            'issue_date': '2026-12-23', 'watch': [],
            'forward_rows': [['Παρ. 08/01', '15:30', 'ΗΠΑ', 'Έκθεση απασχόλησης', '—']],
            'forward_source': 'Πηγές: U.S. Bureau of Labor Statistics.',
        }
        original = [list(row) for row in payload['forward_rows']]
        events = [event('Core PCE Price Index m/m', 'USD', '2026-12-23T15:30:00+02:00',
                        prior='0.3%', consensus='0.2%')]
        with patch.object(daily_extras, 'fetch', side_effect=AssertionError('live fetch used')), \
                patch.object(daily_extras, 'next_employment_report',
                             side_effect=AssertionError('live fetch used')), \
                patch.object(daily_extras, 'next_fomc_decision',
                             side_effect=AssertionError('live fetch used')):
            edition = rehearsal.with_calendar(payload, checked(events))
        rows = edition['forward_rows']
        titles = [row[3] for row in rows]
        self.assertIn('Δείκτης τιμών PCE, βασικός, μηνιαίος', titles)
        self.assertIn('Έκθεση απασχόλησης', titles)
        self.assertEqual(rows[-1][0], 'Παρ. 08/01')
        self.assertIn('U.S. Bureau of Labor Statistics', edition['forward_source'])
        self.assertIn('Forex Factory', edition['forward_source'])
        self.assertEqual(payload['forward_rows'], original)

    def test_empty_reviewed_calendar_is_marked_verified_empty_not_unavailable(self):
        payload = {'issue_date': '2026-12-23', 'watch': []}
        edition = rehearsal.with_calendar(payload, checked([]))
        self.assertEqual(edition['calendar_status'], 'empty_verified')
        self.assertFalse(edition.get('forward_rows'))
        unreviewed = checked([])
        unreviewed['coverage']['watch.EU'] = {'status': 'unavailable'}
        edition = rehearsal.with_calendar(payload, unreviewed)
        self.assertEqual(edition['calendar_status'], 'unavailable')


if __name__ == '__main__':
    unittest.main()
