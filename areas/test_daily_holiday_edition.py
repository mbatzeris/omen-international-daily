"""Holiday edition regression with synthetic prices; no source or send calls."""
from datetime import datetime
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from build_omen_daily import build, escape_amp
from check_pdf import main as check_pdf

import daily_data_pull as data
import make_daily as daily
import write_daily as editor


class HolidayEditionTests(unittest.TestCase):
    def fixture(self):
        at = datetime(2026, 11, 27, 8, 25, tzinfo=data.market.ATHENS)
        contracts = {'BZ': {'symbol': 'BZF27.NYM', 'last_trade': '2026-11-30'},
                     'CL': {'symbol': 'CLF27.NYM', 'last_trade': '2026-12-21'},
                     'GC': {'symbol': 'GCG27.CMX', 'last_trade': '2027-02-24'},
                     'SI': {'symbol': 'SIH27.CMX', 'last_trade': '2027-03-29'},
                     'ES': {'symbol': 'ESZ26.CME', 'last_trade': '2026-12-18'},
                     'NQ': {'symbol': 'NQZ26.CME', 'last_trade': '2026-12-18'},
                     'YM': {'symbol': 'YMZ26.CBT', 'last_trade': '2026-12-18'}}
        futures, _ = data.futures(contracts, at.date())
        symbols = daily.CASH_CAL | futures
        quotes = {}
        for symbol, calendar in symbols.items():
            rows = {d: {'close': float(100+i), 'low': 99.} for i, d in enumerate(data.completed(calendar, at))}
            quotes[symbol] = {'source': data.market.yahoo_source(symbol), 'calendar': calendar, 'observations': rows}
        yen = quotes['JPY=X']
        yen.update(fx_cut=data.market.JPY_NY_CUT, vendor_symbol='JPY=X')
        for day, row in yen['observations'].items():
            start, end = data.market.jpy_ny_window(day)
            row.update(bar_started_at=start.isoformat(), bar_ended_at=end.isoformat())
        dates = data.completed(daily.RATES_CAL, at)
        treasury = {'source': daily.treasury_url('2026'),
                    'rows': {d: dict.fromkeys(daily.FRED_RATES, 4.0) for d in dates},
                    'missing_curve': {}}
        return at, contracts, {'started_at': at.isoformat(), 'yahoo': quotes, 'treasury': treasury}

    def test_cash_futures_yields_and_fx_are_dated_independently(self):
        at, contracts, snap = self.fixture()
        evidence = daily.venue_evidence(at, contracts, snap)
        payload = daily.build_payload(evidence, {})
        daily.validate_market_data(payload, evidence)
        self.assertIn('ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 25/11', [r[0] for r in payload['index_rows']])
        self.assertIn('ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ 26/11', [r[0] for r in payload['index_rows']])
        self.assertIn('ΑΡΓΙΑ ΗΠΑ 26/11', payload['kicker'])
        rows = {r[0]: r[1] for r in payload['comm_rows']}
        self.assertTrue(rows['Brent (BZF27)'].endswith('(25/11)'))
        self.assertTrue(rows['WTI (CLF27)'].endswith('(25/11)'))
        self.assertTrue(rows['10ετές'].endswith('(25/11)'))
        self.assertIn('{market:eu-dax}', editor.market_moves(payload))
        with TemporaryDirectory() as folder:
            pdf = Path(folder) / 'layout-test.pdf'
            build(escape_amp(payload), pdf)
            self.assertEqual(check_pdf([str(pdf)]), 0)
            with pymupdf.open(pdf) as doc:
                self.assertIn('ΑΡΓΙΑΗΠΑ26/11', ''.join(doc[0].get_text().split()))
                self.assertIn('ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ 26/11',
                              ' '.join(' '.join(page.get_text().split()) for page in doc))
                self.assertIn('χωρίς ημερήσιο διακανονισμό 26/11',
                              ' '.join(' '.join(page.get_text().split()) for page in doc))
                self.assertIn('FX 16:00 Νέας Υόρκης',
                              ' '.join(' '.join(page.get_text().split()) for page in doc))
        payload['index_rows'][0][0] = 'ΗΠΑ · ΚΛΕΙΣΙΜΟ 26/11'
        with self.assertRaises(ValueError):
            daily.validate_market_data(payload, evidence)

    def test_open_session_gap_is_not_backfilled_in_holiday_mode(self):
        at, contracts, snap = self.fixture()
        del snap['treasury']['rows']['2026-11-25']['10Y']
        with self.assertRaisesRegex(ValueError, 'Treasury.*2026-11-25'):
            daily.venue_evidence(at, contracts, snap)
        at, contracts, snap = self.fixture()
        del snap['yahoo']['BZF27.NYM']['observations']['2026-11-25']
        with self.assertRaisesRegex(ValueError, 'BZF27.NYM.*2026-11-25'):
            daily.venue_evidence(at, contracts, snap)

    def test_nymex_brent_is_not_the_ice_contract(self):
        at, _, _ = self.fixture()
        calendar = data.market.FUTURE_CAL['BZ']
        self.assertEqual(data.completed(calendar, at), ['2026-11-24', '2026-11-25'])
        self.assertFalse(data.market.no_daily_reference('ICE', '2026-11-26'))

    def test_yen_cutoff_disclosure_and_dates_follow_frozen_evidence(self):
        at, contracts, snap = self.fixture()
        record = snap['yahoo']['JPY=X']
        record.update(fx_cut=data.market.JPY_NY_CUT, vendor_symbol='USDJPY=X')
        for day, row in record['observations'].items():
            start, end = data.market.jpy_ny_window(day)
            row.update(bar_started_at=start.isoformat(), bar_ended_at=end.isoformat())
        evidence = daily.venue_evidence(at, contracts, snap)
        payload = daily.build_payload(evidence, {})
        self.assertIn('FX 16:00 Νέας Υόρκης', payload['comm_source'])
        daily.validate_market_data(payload, evidence)
        without_label = payload | {'comm_source': payload['comm_source'].replace('FX 16:00 Νέας Υόρκης', '')}
        with self.assertRaisesRegex(ValueError, 'displayed USD/JPY cutoff'):
            daily.validate_market_data(without_label, evidence)
        window = evidence['session']['JPY=X']['fx_windows']['2026-11-26']
        window['bar_ended_at'] = '2026-11-27T00:00:00+02:00'
        with self.assertRaisesRegex(ValueError, 'wrong New York 16:00 bar'):
            daily.validate_market_data(payload, evidence)
