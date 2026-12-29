"""Automatic rollover: expired or near-expiry contracts move to the next listed month."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_market as market  # noqa: E402


class AutoRoll(unittest.TestCase):
    def test_cl_rolls_to_the_next_month_after_expiry(self):
        self.assertEqual(market.auto_contract('CL', date(2026, 12, 22))['symbol'], 'CLG27.NYM')
        self.assertEqual(market.auto_contract('CL', date(2026, 12, 22))['last_trade'], '2027-01-20')
        self.assertEqual(market.auto_contract('CL', date(2027, 1, 20))['symbol'], 'CLH27.NYM')

    def test_energy_expiries_follow_their_rules(self):
        self.assertEqual(market.contract_expiry('CL', 2027, 2), date(2027, 1, 20))
        # CME BZ ends two months prior: Feb 2027 is the 2nd-last London BD of Dec 2026.
        self.assertEqual(market.contract_expiry('BZ', 2027, 2), date(2026, 12, 30))
        self.assertEqual(market.auto_contract('BZ', date(2027, 2, 1))['symbol'], 'BZJ27.NYM')

    def test_metals_use_active_months_and_third_last_business_day(self):
        self.assertEqual(market.contract_expiry('GC', 2027, 2), date(2027, 2, 24))
        self.assertEqual(market.auto_contract('GC', date(2027, 2, 24))['symbol'], 'GCJ27.CMX')
        self.assertEqual(market.auto_contract('SI', date(2027, 3, 29))['symbol'], 'SIK27.CMX')

    def test_index_futures_keep_the_eight_day_roll(self):
        self.assertEqual(market.auto_contract('ES', date(2026, 12, 11))['symbol'], 'ESH27.CME')
        self.assertEqual(market.auto_contract('ES', date(2026, 12, 10))['symbol'], 'ESZ26.CME')

    def test_resolve_contract_falls_back_only_when_configured_is_invalid(self):
        stale = {'symbol': 'CLF27.NYM', 'last_trade': '2026-12-21'}
        self.assertEqual(market.resolve_contract('CL', stale, date(2026, 12, 22))['symbol'],
                         'CLG27.NYM')
        fresh = {'symbol': 'BZG27.NYM', 'last_trade': '2027-01-29'}
        self.assertEqual(market.resolve_contract('BZ', fresh, date(2026, 12, 22))['symbol'],
                         'BZG27.NYM')


if __name__ == '__main__':
    unittest.main()
