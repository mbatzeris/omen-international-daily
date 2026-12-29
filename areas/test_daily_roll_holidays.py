"""Exchange-aware futures rolls: holidays boundaries and supported official sources."""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_market as market  # noqa: E402


class HolidayRollTests(unittest.TestCase):
    def test_cl_third_business_day_rule_uses_exchange_sessions_not_weekdays(self):
        # December 25 2026 is a CME holiday: the anchor is the last session before it
        # (24 Dec), and the third session before that is 21 Dec (naive weekday gives 22).
        self.assertEqual(market.contract_expiry('CL', 2027, 1), date(2026, 12, 21))
        # Normal case remains the third business day before the 25th.
        self.assertEqual(market.contract_expiry('CL', 2027, 2), date(2027, 1, 20))

    def test_metals_third_last_business_day_skips_thanksgiving_no_settlement(self):
        # Nov 26 2026 is a CME no-settlement holiday; the third last session is 25 Nov.
        self.assertEqual(market.contract_expiry('GC', 2026, 11), date(2026, 11, 25))
        self.assertEqual(market.contract_expiry('GC', 2027, 2), date(2027, 2, 24))
        self.assertEqual(market.contract_expiry('SI', 2027, 3), date(2027, 3, 29))

    def test_equity_index_expiry_moves_to_previous_session_on_good_friday(self):
        # April 2025: third Friday is Good Friday (CME Globex Equity closed) -> Thursday.
        self.assertEqual(market.contract_expiry('ES', 2025, 4), date(2025, 4, 17))
        self.assertEqual(market.contract_expiry('NQ', 2025, 4), date(2025, 4, 17))
        self.assertEqual(market.contract_expiry('YM', 2025, 4), date(2025, 4, 17))
        # A normal quarter is the third Friday.
        self.assertEqual(market.contract_expiry('ES', 2026, 12), date(2026, 12, 18))

    def test_brent_uses_two_month_prior_london_rule_with_holidays(self):
        # CME BZ (product 424): February = 2nd-last London business day two months
        # prior; other months = last London business day two months prior.
        self.assertEqual(market.contract_expiry('BZ', 2027, 2), date(2026, 12, 30))
        self.assertEqual(market.contract_expiry('BZ', 2027, 3), date(2027, 1, 29))
        self.assertEqual(market.contract_expiry('BZ', 2027, 4), date(2027, 2, 26))
        # UK spring bank holiday 2027-05-31: July 2027 ends Fri 2027-05-28, not Mon 31.
        self.assertEqual(market.contract_expiry('BZ', 2027, 7), date(2027, 5, 28))
        # The old one-month-prior rule would have returned 2027-01-29 for Feb 2027.
        self.assertNotEqual(market.contract_expiry('BZ', 2027, 2), date(2027, 1, 29))
        cfg = json.loads((Path(__file__).resolve().parents[1] /
                          'assets/market-futures.json').read_text(encoding='utf-8'))
        self.assertEqual(cfg['contracts']['BZ']['last_trade'], '2026-12-30')

    def test_configured_last_trade_on_holiday_is_rejected(self):
        # Thanksgiving 2026-11-26 is a CME no-settlement holiday, not a valid expiry.
        with self.assertRaisesRegex(market.MarketDataError, 'holiday boundary'):
            market.contract_spec('GC', {'symbol': 'GCX26.CMX', 'last_trade': '2026-11-26'},
                                 date(2026, 11, 20))
        # Early-close sessions (27 Nov 2026) are still valid exchange sessions.
        cfg = {'symbol': 'GCX26.CMX', 'last_trade': '2026-11-27'}
        self.assertEqual(market.contract_spec('GC', cfg, date(2026, 11, 20))['last_trade'],
                         '2026-11-27')
        # BZ uses London business days: UK spring bank holiday 2027-05-31 is rejected.
        with self.assertRaisesRegex(market.MarketDataError, 'holiday boundary'):
            market.contract_spec('BZ', {'symbol': 'BZN27.NYM', 'last_trade': '2027-05-31'},
                                 date(2027, 5, 20))
        self.assertEqual(
            market.contract_spec('BZ', {'symbol': 'BZG27.NYM', 'last_trade': '2026-12-30'},
                                 date(2026, 12, 23))['last_trade'], '2026-12-30')

    def test_every_supported_root_declares_an_official_https_source(self):
        self.assertEqual(set(market.ROLL_SOURCE_URLS), set(market.FUTURE_CAL))
        cfg = json.loads((Path(__file__).resolve().parents[1] / 'assets/market-futures.json')
                         .read_text(encoding='utf-8'))
        self.assertEqual(cfg['expiry_sources'], market.ROLL_SOURCE_URLS)
        for root, url in market.ROLL_SOURCE_URLS.items():
            with self.subTest(root=root):
                self.assertEqual(market.roll_source(root), url)
                parsed = __import__('urllib.parse', fromlist=['urlsplit']).urlsplit(url)
                self.assertEqual((parsed.scheme, parsed.netloc),
                                 ('https', 'www.cmegroup.com'))
        with self.assertRaisesRegex(market.MarketDataError, 'supported exchange'):
            market.roll_source('XX')
        with self.assertRaisesRegex(market.MarketDataError, 'supported exchange'):
            market.contract_expiry('XX', 2027, 1)

    def test_auto_roll_uses_shifted_holiday_expiry_for_new_contract(self):
        # March 2008: third Friday (21 Mar) is Good Friday, expiry shifts to Thu 20 Mar;
        # 8 days before is 12 Mar, so on 13 Mar the March contract has reached its roll date.
        self.assertEqual(market.contract_expiry('ES', 2008, 3), date(2008, 3, 20))
        self.assertEqual(market.auto_contract('ES', date(2008, 3, 12))['symbol'],
                         'ESH08.CME')
        self.assertEqual(market.auto_contract('ES', date(2008, 3, 13))['symbol'],
                         'ESM08.CME')
        self.assertEqual(market.auto_contract('CL', date(2026, 12, 18))['symbol'],
                         'CLF27.NYM')
        self.assertEqual(market.auto_contract('CL', date(2026, 12, 21))['symbol'],
                         'CLG27.NYM')


if __name__ == '__main__':
    unittest.main()
