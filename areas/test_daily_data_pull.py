from datetime import date, datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import daily_data_pull as pull


class DataPullTests(unittest.TestCase):
    def test_forex_reference_calendar_excludes_fixed_christmas_and_new_year(self):
        for holiday in ('2025-12-25', '2026-01-01', '2026-12-25', '2027-01-01'):
            self.assertNotIn(holiday, pull.market.schedule('FOREX', holiday, holiday))
            self.assertTrue(pull.market.no_daily_reference('FOREX', holiday))
        # 25/12 issue: latest completed pair skips Christmas, keeping 24/12 and 23/12.
        at = datetime(2026, 12, 25, 8, 40, tzinfo=pull.market.ATHENS)
        self.assertEqual(pull.completed('FOREX', at), ['2026-12-23', '2026-12-24'])
        # 28/12 issue: the Christmas closure is already behind us; no Friday fallback.
        at = datetime(2026, 12, 28, 8, 40, tzinfo=pull.market.ATHENS)
        self.assertEqual(pull.completed('FOREX', at), ['2026-12-23', '2026-12-24'])
        # 4/1/2027 issue: New Year's Day is excluded, not treated as a Monday gap.
        at = datetime(2027, 1, 4, 8, 40, tzinfo=pull.market.ATHENS)
        self.assertEqual(pull.completed('FOREX', at), ['2026-12-30', '2026-12-31'])
        # The closure is fixed to the calendar date, not an ordinary weekday.
        self.assertFalse(pull.market.no_daily_reference('FOREX', '2026-12-24'))
        self.assertFalse(pull.market.no_daily_reference('FOREX', '2026-12-28'))
        # Another calendar is untouched.
        self.assertIn('2026-12-24', pull.market.schedule('NYSE', '2026-12-24', '2026-12-24'))

    def test_yahoo_exact_day_retry_recovers_one_missing_close(self):
        from pandas import DataFrame, DatetimeIndex
        first, second = '2026-11-25', '2026-11-26'
        f = lambda day, level: DataFrame({k: [level] for k in ('Open', 'High', 'Low', 'Close')},
                                         index=DatetimeIndex([day]))
        with patch('yfinance.Ticker') as yf:
            t = yf.return_value
            t.history_metadata = {'symbol': 'EXV3.DE', 'instrumentType': 'ETF'}
            t.history.side_effect = lambda **kw: f(second, 87.) if kw['start'] == second else f(first, 85.)
            row = pull.fetch_yahoo('EXV3.DE', 'XETR', [first, second])
        self.assertEqual(row['status'], 'ok')
        self.assertEqual({d: a['close'] for d, a in row['observations'].items()}, {first: 85., second: 87.})

    def test_thanksgiving_does_not_excuse_the_missing_november_25_fred_print(self):
        at = datetime(2026, 11, 27, 8, 40, tzinfo=pull.market.ATHENS)
        plan = pull.holiday_context(at)
        self.assertEqual(plan['NYSE']['date'], '2026-11-26')
        self.assertEqual(plan['NYSE']['reference_date'], '2026-11-25')
        self.assertEqual(plan['SIFMA_US']['reference_date'], '2026-11-25')
        self.assertEqual(plan['CME Globex Equity']['status'], 'no_settlement')
        self.assertNotIn('ICE', plan)
        self.assertNotIn('XETR', plan)

    def test_fred_text_endpoint_html_does_not_read_unrelated_page_dates(self):
        html = ('<html><p>2026-11-26 8.01</p><table><tr><th>2026-11-23</th>'
                '<td>4.92</td></tr></table><div id="extra-rows">\n#2026-11-24| 4.91\n</div></html>')
        self.assertEqual(pull.parse_fred_text(html, 'DGS10', '2026-11-23', '2026-11-26'),
                         {'2026-11-23': 4.92, '2026-11-24': 4.91})

    def test_fred_preserves_dates_and_refuses_missing_or_duplicate_values(self):
        rows = 'observation_date,DGS10,BAMLC0A0CM\n2026-11-24,4.91,0.94\n2026-11-25,,.\n'
        result = pull.parse_fred(rows, {'DGS10', 'BAMLC0A0CM'}, '2026-11-24', '2026-11-25')
        self.assertEqual(result, {'DGS10': {'2026-11-24': 4.91}, 'BAMLC0A0CM': {'2026-11-24': .94}})
        with self.assertRaises(ValueError):
            pull.parse_fred(rows + '2026-11-24,4.81,0.95\n', {'DGS10'}, '2026-11-24', '2026-11-25')

    def test_open_venue_session_is_not_returned_as_a_close(self):
        at = datetime(2026, 11, 27, 7, 30, tzinfo=pull.market.ATHENS)
        self.assertEqual(pull.completed('NYSE', at), ['2026-11-24', '2026-11-25'])
        self.assertEqual(pull.completed('XETR', at), ['2026-11-25', '2026-11-26'])

    def test_thanksgiving_cme_halt_is_not_a_completed_daily_reference(self):
        at = datetime(2026, 11, 27, 7, 30, tzinfo=pull.market.ATHENS)
        self.assertEqual(pull.completed('CME Globex Equity', at), ['2026-11-24', '2026-11-25'])
        quote = {'symbol': 'ESZ26.CME', 'type': 'FUTURE', 'time': at.isoformat(), 'value': 7170.0}
        bars = [('2026-11-25', 7200.0), ('2026-11-26', 7205.0)]
        row = pull.market.snapshot('ESZ26.CME', 'CME Globex Equity', '2026-11-27', at, quote, bars, future=True)
        self.assertEqual((row['status'], row['date'], row['prev_date'], row['prev']),
                         ('live', '2026-11-27', '2026-11-25', 7200.0))

    def test_chat_status_names_missing_treasury_date_without_claiming_report_release(self):
        data = {'status': 'partial', 'started_at': '2026-11-27T07:30:00+02:00',
                'yahoo': {'^GSPC': {}}, 'missing_yahoo': [], 'missing_contracts': {},
                'treasury': {'missing_curve': {'10Y': ['2026-11-25']}},
                'fred': {'missing_spreads': []}}
        msg = pull.chat_summary(data)
        self.assertIn('Ελλιπής συλλογή', msg)
        self.assertIn('Treasury (ημερήσια καμπύλη): λείπει η καμπύλη για 25/11', msg)
        self.assertNotIn('MEDIA:', msg)

    def test_partial_snapshot_saved_without_reusing_yesterdays_close(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(pull, 'fetch_yahoo', return_value={'status': 'missing', 'missing': ['2026-11-25'], 'observations': {}}), \
                patch.object(pull, 'fetch_fred', return_value=({'BAMLC0A0CM': {'2026-11-24': 0.94}}, [], 'missing series')), \
                patch.object(pull, 'fetch_treasury', return_value={'source': 'https://home.treasury.gov/daily-treasury-rates.csv',
                                                                  'rows': {}, 'missing_curve': {'10Y': ['2026-11-25']}}):
            at = datetime(2026, 11, 26, 7, 30, tzinfo=pull.market.ATHENS)
            path, report = pull.collect(at, Path(tmp), {}, symbols={'^GSPC': 'NYSE'})
            self.assertEqual(report['status'], 'partial')
            self.assertEqual(report['yahoo']['^GSPC']['observations'], {})
            self.assertNotIn('2026-11-25', report['treasury']['rows'])
            self.assertTrue(path.is_file())
            self.assertEqual(path.parent.name, '2026-11-26')

    def test_only_dated_named_contracts_are_collected(self):
        inputs = {'CL':{'symbol':'CLF27.NYM','last_trade':'2026-12-21'},
                  'BZ':{'symbol':'BZ=F','last_trade':'2026-11-30'}}
        targets, issues = pull.futures(inputs, date(2026, 11, 27))
        self.assertEqual(targets, {'CLF27.NYM':pull.market.FUTURE_CAL['CL']})
        self.assertIn('BZ', issues)
