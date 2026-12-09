"""End-to-end FX evidence and source-label contract; synthetic quotes only."""
import copy
from datetime import datetime, time, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

import daily_data_pull as data
import make_daily as daily
import test_daily_holiday_edition as holiday


class YenNewYorkContract(unittest.TestCase):
    def test_exact_new_york_windows_and_label_are_bound_to_evidence(self):
        at, contracts, snap = holiday.HolidayEditionTests().fixture()
        record = snap['yahoo']['JPY=X']
        record.update(fx_cut='ny_1600', vendor_symbol='USDJPY=X')
        for day, row in record['observations'].items():
            end = datetime.combine(datetime.fromisoformat(day).date(), time(16), ZoneInfo('America/New_York'))
            row.update(bar_started_at=(end - timedelta(hours=1)).isoformat(), bar_ended_at=end.isoformat())
        evidence = daily.venue_evidence(at, contracts, snap)
        payload = daily.build_payload(evidence, {})
        self.assertIn('FX 16:00 Νέας Υόρκης', payload['comm_source'])
        self.assertNotIn('00:00 Αθήνας', payload['comm_source'])
        try:
            daily.validate_market_data(payload, evidence)
        except ValueError as exc:
            self.fail(f'valid 16:00 New York evidence rejected: {exc}')
        tampered = copy.deepcopy(evidence)
        tampered['session']['JPY=X']['fx_cut'] = 'athens_midnight'
        with self.assertRaisesRegex(ValueError, 'cutoff evidence'):
            daily.validate_market_data(payload, tampered)
        tampered = copy.deepcopy(evidence)
        del tampered['session']['JPY=X']['fx_cut']
        with self.assertRaisesRegex(ValueError, 'cutoff evidence'):
            daily.validate_market_data(payload, tampered)
        tampered = copy.deepcopy(evidence)
        window = next(iter(tampered['session']['JPY=X']['fx_windows'].values()))
        window['bar_ended_at'] = (datetime.fromisoformat(window['bar_ended_at']) + timedelta(hours=1)).isoformat()
        with self.assertRaisesRegex(ValueError, 'wrong.*bar'):
            daily.validate_market_data(payload, tampered)
        bad_label = payload | {'comm_source': payload['comm_source'].replace('FX 16:00 Νέας Υόρκης', 'FX 00:00 Αθήνας')}
        with self.assertRaisesRegex(ValueError, 'displayed.*cutoff'):
            daily.validate_market_data(bad_label, evidence)


if __name__ == '__main__':
    unittest.main()
