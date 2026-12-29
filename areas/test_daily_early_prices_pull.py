"""daily_data_pull read-only integration of a verified pre-06:30 early-prices package."""
import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_data_pull as pull  # noqa: E402
import early_prices as ep  # noqa: E402
import test_daily_early_prices as epfx  # noqa: E402


class PullEarlyPricesTests(unittest.TestCase):
    def setUp(self):
        self.package, _, _ = epfx.synthetic_package()
        self.at = datetime(2026, 12, 17, 7, 30, tzinfo=pull.market.ATHENS)

    def test_collect_default_is_not_acquired(self):
        self.assertEqual(pull._early_prices_block(self.at, None), {'status': 'not_acquired'})

    def test_matching_package_is_included_with_verified_numbers(self):
        block = pull._early_prices_block(self.at, self.package)
        self.assertEqual(block['status'], 'verified')
        self.assertEqual(block['issue_day'], '2026-12-17')
        self.assertEqual(block['early_prices']['source'], 'market_data_snapshot')
        self.assertEqual(block['numbers']['indices']['^GSPC']['close'], 6974.08)
        with tempfile.TemporaryDirectory() as temp:
            path = ep.write_early_package(self.package, Path(temp) / 'early.json', '2026-12-17')
            from_path = pull._early_prices_block(self.at, path)
            self.assertEqual(from_path['status'], 'verified')

    def test_package_for_another_issue_day_or_tampered_is_refused(self):
        other = datetime(2026, 12, 18, 7, 30, tzinfo=pull.market.ATHENS)
        with self.assertRaises(ep.EarlyPricesError):
            pull._early_prices_block(other, self.package)
        broken = copy.deepcopy(self.package)
        broken['available_at'] = '2026-12-17T07:00:00+02:00'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'broken.json'
            path.write_text(json.dumps(broken), encoding='utf-8')
            with self.assertRaises(ep.EarlyPricesError):
                pull._early_prices_block(self.at, path)

    def test_collect_refuses_wrong_issue_package_before_any_fetch(self):
        other = datetime(2026, 12, 18, 7, 30, tzinfo=pull.market.ATHENS)
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ep.EarlyPricesError):
                pull.collect(other, Path(temp), {}, symbols={'^GSPC': 'NYSE'},
                             early_prices=self.package)
            self.assertEqual(list(Path(temp).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
