"""Product catalogue and yfinance handler: maths, fail-closed rules, volume profile."""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

import unittest as _unittest

try:  # this module runs under the project venv (yfinance + pandas)
    import pandas as pd
    import yfinance  # noqa: F401
except ImportError as exc:  # pragma: no cover
    raise _unittest.SkipTest(f'data-layer tests need the project venv: {exc}')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'areas'))
import products as P  # noqa: E402
from data_handler import MarketData, FredClient  # noqa: E402


def frame(rows):
    """rows: list of (iso date, close, volume) -> DataFrame shaped like yfinance."""
    idx = pd.to_datetime([r[0] for r in rows])
    return pd.DataFrame({'Close': [r[1] for r in rows],
                         'Adj Close': [r[1] for r in rows],
                         'Volume': [r[2] if len(r) > 2 else 0 for r in rows]}, index=idx)


class CatalogueTests(unittest.TestCase):
    def test_groups_and_counts(self):
        self.assertEqual(len(P.INDICES), 6)
        self.assertEqual(len(P.COMMODITIES), 4)
        self.assertEqual(len(P.FX), 3)
        self.assertEqual(len(P.US_SECTORS), 11)
        self.assertEqual(len(P.EU_SECTORS), 10)
        self.assertEqual(len(P.PRODUCTS), 35)
        self.assertEqual(len(P.REQUIRED), 35)

    def test_symbols_unique_and_groups_resolvable(self):
        self.assertEqual(len(set(P.PRODUCTS)), len(P.PRODUCTS))
        for group, items in P.GROUPS.items():
            for product in items:
                self.assertEqual(product.group, group)
                self.assertIn(product.symbol, P.REQUIRED)

    def test_xetra_names_use_the_30_december_baseline(self):
        for product in P.EU_SECTORS:
            self.assertEqual(product.baseline, 'xetra')
        self.assertEqual(P.PRODUCTS['^GDAXI'].baseline, 'xetra')
        self.assertEqual(P.PRODUCTS['^GSPC'].baseline, 'calendar')

    def test_volume_proxies_and_fred_catalogue(self):
        self.assertEqual(P.VOLUME_PROXIES['NYSE'], '^GSPC')
        self.assertEqual(P.VOLUME_PROXIES['NASDAQ'], '^IXIC')
        for series in ('BAMLC0A0CM', 'BAMLH0A0HYM2'):
            self.assertIn(series, P.FRED_SERIES)


class HandlerMathTests(unittest.TestCase):
    def setUp(self):
        self.handler = MarketData(loader=lambda symbols, start, end: {})

    def test_daily_weekly_and_ytd_from_dated_baselines(self):
        f = frame([('2025-12-31', 100.0, 1), ('2026-11-13', 110.0, 1),
                   ('2026-11-19', 120.0, 1), ('2026-11-20', 121.2, 1)])
        row = self.handler.build_symbol('^GSPC', dt.date(2026, 11, 20), f)
        self.assertAlmostEqual(row['daily_pct'], 1.0, places=2)
        self.assertAlmostEqual(row['wtd_pct'], 10.18, places=2)
        self.assertAlmostEqual(row['ytd_pct'], 21.2, places=2)
        self.assertEqual(row['baseline']['bar_date'], '2025-12-31')
        self.assertEqual([p['date'] for p in row['week_series']][-1], '2026-11-20')

    def test_missing_report_bar_fails_closed(self):
        f = frame([('2025-12-31', 100.0, 1), ('2026-11-19', 120.0, 1)])
        with self.assertRaises(RuntimeError):
            self.handler.build_symbol('^GSPC', dt.date(2026, 11, 20), f)

    def test_null_close_is_not_a_bar(self):
        f = pd.DataFrame({'Close': [100.0, None], 'Adj Close': [100.0, None], 'Volume': [1, 1]},
                         index=pd.to_datetime(['2026-11-19', '2026-11-20']))
        with self.assertRaises(RuntimeError):
            self.handler.build_symbol('^GSPC', dt.date(2026, 11, 20), f)

    def test_volume_profile_uses_twenty_sessions_and_skips_missing(self):
        days = pd.bdate_range('2026-10-26', '2026-11-20')[-20:]
        rows = [(d.date().isoformat(), 100.0, 1000) for d in days]
        rows[-1] = (rows[-1][0], 100.0, 1500)
        loader = lambda symbols, start, end: {'^GSPC': frame(rows)}  # noqa: E731
        cache = Path(tempfile.mkdtemp())/'bars.json'
        profile = MarketData(loader=loader, cache=cache).volume_profile('NYSE', dt.date(2026, 11, 20))
        self.assertTrue(profile['available'])
        self.assertEqual(profile['sessions'], 20)
        self.assertEqual(profile['volume'], 1500)
        self.assertAlmostEqual(profile['average_20d'], 1025)
        self.assertAlmostEqual(profile['vs_average_pct'], 46.3, places=1)

    def test_volume_profile_refuses_thin_history(self):
        rows = [('2026-11-19', 100.0, 1000), ('2026-11-20', 100.0, 1500)]
        loader = lambda symbols, start, end: {'^GSPC': frame(rows)}  # noqa: E731
        cache = Path(tempfile.mkdtemp())/'bars.json'
        profile = MarketData(loader=loader, cache=cache).volume_profile('NYSE', dt.date(2026, 11, 20))
        self.assertFalse(profile['available'])
        self.assertIn('sessions', profile['reason'])


class FredTests(unittest.TestCase):
    def test_parse_and_latest_observation(self):
        client = FredClient(cache=Path('/tmp/fred-test-cache'))
        rows = {'2026-11-18': 0.93, '2026-11-19': 0.94}
        client.series = lambda series, refresh=False: (rows, None)
        latest = client.latest('BAMLC0A0CM', on_or_before=dt.date(2026, 11, 20))
        self.assertTrue(latest['available'])
        self.assertEqual((latest['date'], latest['value']), ('2026-11-19', 0.94))

    def test_unavailable_series_is_reported_not_invented(self):
        client = FredClient(cache=Path('/tmp/fred-test-cache'))
        client.series = lambda series, refresh=False: (None, 'TimeoutError: blocked')
        latest = client.latest('BAMLC0A0CM')
        self.assertFalse(latest['available'])
        self.assertIn('TimeoutError', latest['reason'])


if __name__ == '__main__':
    unittest.main()
