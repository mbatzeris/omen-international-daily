"""Quarterly equity-index futures roll: use the next contract 8 days before expiry."""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_market as market  # noqa: E402


class RollRule(unittest.TestCase):
    def test_contract_last_week_before_expiry_is_rejected(self):
        with self.assertRaisesRegex(market.MarketDataError, 'roll date'):
            market.contract_spec('ES', {'symbol': 'ESZ26.CME', 'last_trade': '2026-12-18'},
                                 date(2026, 12, 11))
        with self.assertRaisesRegex(market.MarketDataError, 'roll date'):
            market.contract_spec('NQ', {'symbol': 'NQZ26.CME', 'last_trade': '2026-12-18'},
                                 date(2026, 12, 17))

    def test_contract_allowed_until_the_roll_date(self):
        spec = market.contract_spec('ES', {'symbol': 'ESH27.CME', 'last_trade': '2027-03-19'},
                                    date(2027, 3, 11))
        self.assertEqual(spec['symbol'], 'ESH27.CME')

    def test_configured_index_contracts_are_the_next_quarter(self):
        cfg = json.loads((ROOT / 'assets/market-futures.json').read_text(encoding='utf-8'))['contracts']
        self.assertEqual(cfg['ES'], {'symbol': 'ESH27.CME', 'last_trade': '2027-03-19'})
        self.assertEqual(cfg['NQ'], {'symbol': 'NQH27.CME', 'last_trade': '2027-03-19'})
        self.assertEqual(cfg['YM'], {'symbol': 'YMH27.CBT', 'last_trade': '2027-03-19'})


if __name__ == '__main__':
    unittest.main()
