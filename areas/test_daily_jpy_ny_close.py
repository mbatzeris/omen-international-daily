"""Offline USD/JPY New York cut tests. Prices here are synthetic."""
import unittest
from datetime import datetime
from unittest.mock import patch

from pandas import DataFrame, to_datetime
import daily_data_pull as pull


class YenNyClose(unittest.TestCase):
    def fetch(self, dates, stamps, values, *, symbol='USDJPY=X', instrument='CURRENCY',
              interval='1h', aware=True, at=None):
        bars = DataFrame({'Close': values}, index=to_datetime(stamps, utc=aware))
        with patch('yfinance.Ticker') as yf:
            ticker = yf.return_value
            ticker.history.return_value = bars
            ticker.history_metadata = {'symbol': symbol, 'instrumentType': instrument,
                                       'dataGranularity': interval}
            record = pull.fetch_yahoo('JPY=X', 'FOREX', dates, at=at)
        self.assertEqual(ticker.history.call_args.kwargs['interval'], '1h')
        return record

    def test_winter_exact_hour_and_both_verified_aliases(self):
        dates = ['2026-12-04', '2026-12-07']
        for symbol in ('JPY=X', 'USDJPY=X'):
            with self.subTest(symbol=symbol):
                row = self.fetch(dates, ['2026-12-04 20:00', '2026-12-04 21:00',
                                         '2026-12-07 20:00', '2026-12-07 21:00'],
                                 [151.0, 152.0, 153.0, 154.0], symbol=symbol)
                self.assertEqual(row['status'], 'ok')
                self.assertEqual(row['fx_cut'], 'ny_1600')
                self.assertEqual(row['vendor_symbol'], symbol)
                self.assertEqual(row['source'], pull.market.yahoo_source('JPY=X'))
                self.assertEqual(row['observations'][dates[0]], {'close': 151.0,
                    'bar_started_at': '2026-12-04T22:00:00+02:00',
                    'bar_ended_at': '2026-12-04T23:00:00+02:00'})
                self.assertEqual(row['observations'][dates[1]]['close'], 153.0)

    def test_summer_cut_is_still_16_new_york(self):
        dates = ['2026-07-10', '2026-07-13']
        row = self.fetch(dates, ['2026-07-10 19:00', '2026-07-10 20:00',
                                 '2026-07-13 19:00', '2026-07-13 20:00'],
                         [151.0, 152.0, 153.0, 154.0])
        self.assertEqual(row['status'], 'ok')
        self.assertEqual(row['observations'][dates[0]]['bar_ended_at'], '2026-07-10T23:00:00+03:00')
        self.assertEqual(row['observations'][dates[1]]['close'], 153.0)

    def test_transition_friday_exact_ny_bar_without_athens_midnight(self):
        dates = ['2026-10-29', '2026-10-30']
        row = self.fetch(dates, ['2026-10-29 19:00', '2026-10-30 19:00'], [151.0, 152.0])
        self.assertEqual(row['status'], 'ok')
        self.assertEqual(row['observations'][dates[1]], {'close': 152.0,
            'bar_started_at': '2026-10-30T21:00:00+02:00',
            'bar_ended_at': '2026-10-30T22:00:00+02:00'})

    def test_no_fallback_when_only_midnight_bar_exists(self):
        dates = ['2026-12-04', '2026-12-07']
        row = self.fetch(dates, ['2026-12-04 21:00', '2026-12-07 20:00'], [151.0, 152.0])
        self.assertEqual(row['status'], 'missing')
        self.assertEqual(row['missing'], dates[:1])
        self.assertNotIn(dates[0], row['observations'])

    def test_duplicate_and_wrong_metadata_are_rejected(self):
        dates = ['2026-12-04', '2026-12-07']
        row = self.fetch(dates, ['2026-12-04 20:00', '2026-12-04 20:00', '2026-12-07 20:00'],
                         [151.0, 152.0, 153.0])
        self.assertEqual(row['missing'], dates[:1])
        for symbol, instrument in [('EURJPY=X', 'CURRENCY'), ('USDJPY=X', 'ETF')]:
            with self.subTest(symbol=symbol, instrument=instrument):
                row = self.fetch(dates, ['2026-12-04 20:00', '2026-12-07 20:00'], [151.0, 152.0],
                                 symbol=symbol, instrument=instrument)
                self.assertEqual(row['observations'], {})
                self.assertIn('identity', row['error'])

    def test_incomplete_bar_rejected(self):
        dates = ['2026-12-04', '2026-12-07']
        at = datetime.fromisoformat('2026-12-07T20:59:00+00:00')
        row = self.fetch(dates, ['2026-12-04 20:00', '2026-12-07 20:00'], [152.0, 154.0], at=at)
        self.assertEqual(row['missing'], dates[1:])
        self.assertNotIn(dates[1], row['observations'])

    def test_naive_timestamps_and_wrong_interval_are_rejected(self):
        dates = ['2026-12-04', '2026-12-07']
        stamps = ['2026-12-04 20:00', '2026-12-07 20:00']
        for args in ({'aware': False}, {'interval': '1d'}):
            with self.subTest(args=args):
                row = self.fetch(dates, stamps, [152.0, 154.0], **args)
                self.assertEqual(row['status'], 'missing')
                self.assertEqual(row['observations'], {})


if __name__ == '__main__':
    unittest.main()
