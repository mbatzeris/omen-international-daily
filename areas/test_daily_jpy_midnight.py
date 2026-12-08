"""A USD/JPY reference must come from the hour ending at Athens midnight."""
import unittest
from datetime import datetime
from unittest.mock import patch

from pandas import DataFrame, to_datetime

import daily_data_pull as pull


class YenMidnight(unittest.TestCase):
    def fetch(self, dates, stamps, values, *, symbol='USDJPY=X', instrument='CURRENCY', at=None):
        bars = DataFrame({'Close': values}, index=to_datetime(stamps, utc=True))
        with patch('yfinance.Ticker') as yf:
            ticker = yf.return_value
            ticker.history.return_value = bars
            ticker.history_metadata = {'symbol': symbol, 'instrumentType': instrument,
                                       'dataGranularity': '1h'}
            record = pull.fetch_yahoo('JPY=X', 'FOREX', dates, at=at)
        self.assertEqual(ticker.history.call_args.kwargs['interval'], '1h')
        return record

    def test_alias_and_midnight_winter_bar_not_the_earlier_new_york_cut(self):
        dates = ['2026-12-04', '2026-12-07']
        row = self.fetch(dates, ['2026-12-04 20:00', '2026-12-04 21:00',
                                 '2026-12-07 20:00', '2026-12-07 21:00', '2026-12-07 22:00'],
                         [151.0, 152.0, 153.0, 154.0, 155.0])
        self.assertEqual(row['status'], 'ok')
        self.assertEqual(row['fx_cut'], 'athens_midnight')
        self.assertEqual(row['vendor_symbol'], 'USDJPY=X')
        self.assertEqual(row['source'], pull.market.yahoo_source('JPY=X'))
        self.assertEqual(row['observations'][dates[0]]['close'], 152.0)
        self.assertEqual(row['observations'][dates[1]], {'close': 154.0,
                         'bar_started_at': '2026-12-07T23:00:00+02:00',
                         'bar_ended_at': '2026-12-08T00:00:00+02:00'})

    def test_athens_summer_cut_and_missing_exact_friday_bar(self):
        dates = ['2026-07-10', '2026-07-13']
        row = self.fetch(dates, ['2026-07-10 19:00', '2026-07-13 20:00', '2026-07-13 21:00'],
                         [151.0, 152.0, 153.0], symbol='JPY=X')
        self.assertEqual(row['status'], 'missing')
        self.assertEqual(row['missing'], dates[:1])
        self.assertEqual(row['observations'][dates[1]]['bar_ended_at'], '2026-07-14T00:00:00+03:00')
        self.assertEqual(row['observations'][dates[1]]['close'], 152.0)

    def test_unrelated_pair_or_wrong_instrument_type_is_not_a_fallback(self):
        dates = ['2026-12-04', '2026-12-07']
        for symbol, instrument in [('EURJPY=X', 'CURRENCY'), ('USDJPY=X', 'ETF')]:
            with self.subTest(symbol=symbol, instrument=instrument):
                row = self.fetch(dates, ['2026-12-04 21:00', '2026-12-07 21:00'], [151.0, 152.0],
                                 symbol=symbol, instrument=instrument)
                self.assertEqual(row['observations'], {})
                self.assertEqual(row['missing'], dates)
                self.assertIn('identity', row['error'])

    def test_duplicate_exact_hour_is_not_used(self):
        dates = ['2026-12-04', '2026-12-07']
        row = self.fetch(dates, ['2026-12-04 21:00', '2026-12-04 21:00', '2026-12-07 21:00'],
                         [151.0, 152.0, 153.0])
        self.assertEqual(row['missing'], dates[:1])
        self.assertNotIn(dates[0], row['observations'])

    def test_even_an_available_bar_cannot_be_used_before_it_finishes(self):
        dates = ['2026-12-04', '2026-12-07']
        at = datetime.fromisoformat('2026-12-07T23:59:00+02:00')
        row = self.fetch(dates, ['2026-12-04 21:00', '2026-12-07 21:00'], [152.0, 154.0], at=at)
        self.assertEqual(row['missing'], dates[1:])
        self.assertNotIn(dates[1], row['observations'])


if __name__ == '__main__':
    unittest.main()
