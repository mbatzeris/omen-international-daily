from datetime import date
import json
from pathlib import Path
from unittest import TestCase

from daily_attempt import hold_reasons, session_note

TENORS = ('3M', '2Y', '5Y', '10Y', '30Y')


def lagging_snapshot(row_days=('2026-11-23', '2026-11-24')):
    """One-day Treasury publication lag on 25/11 for a 27/11 issue."""
    return {'missing_yahoo': [], 'missing_contracts': {},
            'treasury': {'curve_dates': ['2026-11-24', '2026-11-25'],
                         'missing_curve': {t: ['2026-11-25'] for t in TENORS},
                         'rows': {d: {t: 4.0 for t in TENORS} for d in row_days}}}


class ScheduledAttemptTests(TestCase):
    def test_uniform_latest_known_lag_does_not_hold(self):
        reasons = hold_reasons(date(2026, 11, 27), lagging_snapshot(), Path(__file__))
        self.assertEqual(reasons, [])

    def test_gap_older_than_the_lagging_session_still_holds(self):
        snap = lagging_snapshot(row_days=('2026-11-20', '2026-11-23'))
        snap['treasury']['missing_curve'] = {t: ['2026-11-24', '2026-11-25'] for t in TENORS}
        reasons = hold_reasons(date(2026, 11, 27), snap, Path(__file__))
        self.assertTrue(any('Treasury' in r and '24/11' in r and '25/11' in r for r in reasons))

    def test_divergent_tenor_dates_still_hold(self):
        snap = lagging_snapshot()
        del snap['treasury']['rows']['2026-11-24']['10Y']
        reasons = hold_reasons(date(2026, 11, 27), snap, Path(__file__))
        self.assertTrue(any('Treasury' in r and '25/11' in r for r in reasons))

    def test_snapshot_without_curve_dates_still_holds(self):
        snap = lagging_snapshot()
        del snap['treasury']['curve_dates']
        reasons = hold_reasons(date(2026, 11, 27), snap, Path(__file__))
        self.assertTrue(any('Treasury' in r and '25/11' in r for r in reasons))

    def test_frozen_2026_11_27_snapshot_does_not_hold_on_the_uniform_fred_lag(self):
        folder = Path(__file__).resolve().parents[1] / 'outputs/market-data/2026-11-27'
        snap = None
        for candidate in sorted(folder.glob('*.json'), reverse=True):
            probe = json.loads(candidate.read_text(encoding='utf-8'))
            if 'treasury' in probe:
                snap = probe
                break
        if snap is None:
            self.skipTest('no treasury-shaped frozen 2026-11-27 snapshot present')
        self.assertEqual(hold_reasons(date(2026, 11, 27), snap, Path(__file__)), [])

    def test_distinct_sessions_and_fred_missing_are_reported(self):
        snap = {'missing_yahoo': [], 'missing_contracts': {},
                'treasury': {'missing_curve': {'10Y': ['2026-11-25']}}}
        reasons = hold_reasons(date(2026, 11, 27), snap, Path('/nonexistent/calendar.json'))
        self.assertFalse(any('μακέτα' in r or 'Χωριστές συνεδριάσεις' in r for r in reasons))
        note = session_note(date(2026, 11, 27))
        self.assertIn('ΗΠΑ 25/11', note)
        self.assertIn('Ευρώπη 26/11', note)
        self.assertTrue(any('Treasury' in r and '25/11' in r for r in reasons))
        self.assertTrue(any('ημερολόγιο' in r for r in reasons))
        self.assertFalse(any('MEDIA:' in r for r in reasons))

    def test_optional_sector_is_not_an_independent_publication_blocker(self):
        snap = {'missing_yahoo': ['EXV3.DE', 'BZF27.NYM'], 'missing_contracts': {},
                'treasury': {'missing_curve': {}}}
        reasons = hold_reasons(date(2026, 11, 26), snap, Path(__file__))
        self.assertEqual(len(reasons), 1)
        self.assertIn('BZF27.NYM', reasons[0])
        self.assertNotIn('EXV3.DE', reasons[0])
