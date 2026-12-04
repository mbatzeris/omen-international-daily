"""Market-internals evidence: breadth/volume/credit must reach the packet and be dated."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'areas'))
import make_evidence as ME  # noqa: E402

DATE = '2026-11-20'


def _market():
    row = {
        'name': 'X', 'currency': 'USD',
        'report': {'bar_date': DATE, 'close': 100.0},
        'baseline': {'bar_date': '2025-12-31', 'close': 90.0},
        'daily_pct': 1.0, 'wtd_pct': 2.0, 'ytd_pct': 11.1,
        'source': 'https://example.com/chart',
    }
    blocks = {block: {block: row} for block in ME.REQUIRED_BLOCKS}
    blocks['report_date'] = DATE
    blocks['retrieved_utc'] = '2026-11-20T21:30:00+00:00'
    blocks['errors'] = {}
    blocks['derived'] = {}
    return blocks


def _rates():
    return {
        'curve': {'report': {'date': DATE, 'values': {k: 4.0 for k in ('3M', '2Y', '5Y', '10Y', '30Y')}},
                  'prior_month': {'date': '2026-10-21', 'values': {k: 4.2 for k in ('3M', '2Y', '5Y', '10Y', '30Y')}}},
        'spread_10y_2y_bp': {'report': 0.0, 'prior_month': -20.0},
        'credit': {'available': False, 'reason': 'FRED refused the request'},
        'source': [{'url': 'https://home.treasury.gov/curve', 'retrieved_utc': '2026-11-20T21:30:00+00:00'}],
    }


def _internals(report_date=DATE):
    return {
        'report_date': report_date,
        'venues': [{'venue': 'NYSE', 'issues': 2784, 'advances': 541, 'declines': 2197, 'unchanged': 46,
                    'new_highs': 14, 'new_lows': 565, 'volume_total': 6679682684,
                    'volume_prior_session': 5692805027, 'prior_session': '2026-11-19',
                    'volume_week_ago': 4372999256, 'week_ago': '2026-11-13'}],
        'credit': {
            'ig': {'value': 0.94, 'date': '2026-11-19', 'prior_week': 0.89, 'prior_week_date': '2026-11-13',
                   'prior_month': 0.87, 'prior_month_date': '2026-10-20'},
            'hy': {'value': 3.52, 'date': '2026-11-19', 'prior_week': 3.23, 'prior_week_date': '2026-11-13',
                   'prior_month': 3.33, 'prior_month_date': '2026-10-20'},
        },
        'sources': [{'url': 'https://www.wsj.com/market-data/stocks/marketsdiary',
                     'retrieved_utc': '2026-11-21T06:00:00+00:00'}],
    }


class InternalsTests(unittest.TestCase):
    def _run(self, internals):
        tmp = Path(tempfile.mkdtemp())
        (tmp/'market-observations.json').write_text(json.dumps(_market()), encoding='utf-8')
        (tmp/'rates-observations.json').write_text(json.dumps(_rates()), encoding='utf-8')
        (tmp/'internals.json').write_text(json.dumps(internals), encoding='utf-8')
        code = ME.main(['--date', DATE, '--outdir', str(tmp), '--internals', str(tmp/'internals.json')])
        return code, tmp

    def test_breadth_volume_and_credit_reach_the_packet(self):
        code, tmp = self._run(_internals())
        self.assertEqual(code, 0)
        packet = json.loads((tmp/'research-evidence.json').read_text(encoding='utf-8'))
        notes = packet['research_notes']
        self.assertIn('MARKET INTERNALS', notes)
        self.assertIn('advances 541', notes)
        self.assertIn('6679682684', notes)
        # the FRED-unavailable placeholder is replaced by the official dated spread block
        self.assertNotIn('CREDIT SPREADS UNAVAILABLE', notes)
        self.assertIn('IG 0.94% on 2026-11-19', notes)
        self.assertIn('HY 3.52% on 2026-11-19', notes)
        self.assertIn('VOLUME CAVEAT', notes)
        urls = {s['url'] for s in packet['sources']}
        self.assertIn('https://www.wsj.com/market-data/stocks/marketsdiary', urls)

    def test_internals_for_another_date_are_refused(self):
        code, tmp = self._run(_internals('2026-11-19'))
        self.assertEqual(code, 1)
        self.assertFalse((tmp/'research-evidence.json').exists())


if __name__ == '__main__':
    unittest.main()
