"""Xetra ETF closes fall back to Yahoo's timestamped quote metadata, bound to the session."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_data_pull as pull  # noqa: E402

BERLIN = ZoneInfo('Europe/Berlin')
AT = datetime(2026, 12, 23, 8, 30, tzinfo=ZoneInfo('Europe/Athens'))
META = {'symbol': 'EXV3.DE', 'instrumentType': 'ETF', 'exchangeName': 'GER',
        'exchangeTimezoneName': 'Europe/Berlin',
        'regularMarketTime': datetime(2026, 12, 22, 17, 36, tzinfo=BERLIN),
        'regularMarketPrice': 92.09, 'fulldayChange': -1.45,
        'regularMarketChangePercent': -1.55}
DATES = ['2026-12-21', '2026-12-22']


class YahooMetaClose(unittest.TestCase):
    def test_fills_both_sessions_from_bound_metadata(self):
        filled = pull.yahoo_meta_close('EXV3.DE', DATES, DATES, AT, meta=META)
        self.assertEqual(filled['2026-12-22']['close'], 92.09)
        self.assertEqual(filled['2026-12-21']['close'], 93.54)
        self.assertEqual(filled['2026-12-22']['provider'], 'Yahoo')

    def test_rejects_a_quote_from_another_day(self):
        meta = dict(META, regularMarketTime=datetime(2026, 12, 21, 17, 36, tzinfo=BERLIN))
        self.assertEqual(pull.yahoo_meta_close('EXV3.DE', DATES, DATES, AT, meta=meta), {})

    def test_rejects_an_intraday_timestamp(self):
        meta = dict(META, regularMarketTime=datetime(2026, 12, 22, 15, 0, tzinfo=BERLIN))
        self.assertEqual(pull.yahoo_meta_close('EXV3.DE', DATES, DATES, AT, meta=meta), {})

    def test_rejects_inconsistent_change(self):
        meta = dict(META, regularMarketChangePercent=5.0)
        filled = pull.yahoo_meta_close('EXV3.DE', DATES, DATES, AT, meta=meta)
        self.assertIn('2026-12-22', filled)
        self.assertNotIn('2026-12-21', filled)

    def test_ignores_non_fund_instruments(self):
        meta = dict(META, instrumentType='CURRENCY')
        self.assertEqual(pull.yahoo_meta_close('EXV3.DE', DATES, DATES, AT, meta=meta), {})


if __name__ == '__main__':
    unittest.main()
