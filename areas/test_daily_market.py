"""Synthetic data only at provider boundaries; never used by the collector itself."""
import copy
from contextlib import ExitStack
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import make_daily as daily

DAY = '2026-11-24'
ISSUE = '2026-11-25'
CUTOFF = datetime(2026, 11, 25, 7, 0, tzinfo=timezone.utc)
CONTRACTS = {
    'BZ': {'symbol': 'BZF27.NYM', 'last_trade': '2026-11-30'},
    'CL': {'symbol': 'CLF27.NYM', 'last_trade': '2026-12-21'},
    'GC': {'symbol': 'GCG27.CMX', 'last_trade': '2027-02-24'},
    'SI': {'symbol': 'SIH27.CMX', 'last_trade': '2027-03-29'},
    'ES': {'symbol': 'ESZ26.CME', 'last_trade': '2026-12-18'},
}


class DailyMarketTests(unittest.TestCase):
    def candidate(self, *, drop=None, quote_updates=None, rates_missing=False, cutoff=CUTOFF,
                  day=DAY, issue=ISSUE, with_lows=False):
        contracts = copy.deepcopy(CONTRACTS)
        assets = {cfg['symbol']: root for root, cfg in contracts.items()}
        bars = {
            '^N225': [('2026-11-20', 90.), (DAY, 100.), (ISSUE, 105.)],  # JPX holiday on Nov 23
            '^HSI': [('2026-11-23', 90.), (DAY, 100.), (ISSUE, 105.)],
            '^KS11': [('2026-11-23', 90.), (DAY, 100.), (ISSUE, 105.)],
        }
        quotes = {
            '^N225': ('2026-11-25T06:45:00+00:00', 105.),
            '^HSI': ('2026-11-25T06:55:00+00:00', 104.),
            '^KS11': ('2026-11-24T06:45:00+00:00', 105.),
            'ESZ26.CME': ('2026-11-25T06:55:00+00:00', 102.),
        }
        quotes.update(quote_updates or {})

        def fake_daily(symbol, start, end):
            data = bars.get(symbol, [('2025-12-30', 80.), ('2025-12-31', 80.),
                                     ('2026-11-20', 90.), ('2026-11-23', 100.), (DAY, 101.)])
            lows = [(DAY, 98.)] if with_lows else []
            return [r for r in data if start <= r[0] < end and (symbol, r[0]) != drop], lows

        def fake_quote(symbol):
            time, value = quotes[symbol]
            return {'symbol': symbol, 'time': time, 'value': value,
                    'type': 'FUTURE' if symbol in assets else 'INDEX'}

        def fake_csv(url):
            if url != daily.FRED_RATES_URL:
                raise TimeoutError('fixture Treasury failure')
            return [{'observation_date': date, **dict.fromkeys(daily.FRED_RATES.values(), level)}
                    for date, level in ((DAY, 4.12), ('2026-11-23', 4.11))
                    if not (rates_missing and date == DAY)]

        with ExitStack() as stack:
            out = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(patch.object(daily.market, 'yahoo_daily', side_effect=fake_daily))
            stack.enter_context(patch.object(daily.market, 'yahoo_quote', side_effect=fake_quote))
            stack.enter_context(patch.object(daily, 'csv_rows', side_effect=fake_csv))
            stack.enter_context(patch.object(daily, 'treasury_table', side_effect=TimeoutError('fixture HTML failure')))
            stack.enter_context(patch.object(daily, 'now_athens', return_value=cutoff))
            stack.enter_context(patch.object(daily, 'fred', side_effect=TimeoutError))
            try:
                payload_path, evidence_path = daily.collect_candidate(day, issue, {'contracts': contracts}, out)
            except ValueError:
                self.assertEqual(list(out.iterdir()), [])
                raise
            payload_bytes = payload_path.read_bytes()
            evidence = json.loads(evidence_path.read_text())
            self.assertEqual(hashlib.sha256(payload_bytes).hexdigest(), evidence['payload_sha256'])
            with self.assertRaises(FileExistsError):
                daily.collect_candidate(day, issue, {'contracts': contracts}, out)
            return json.loads(payload_bytes), evidence

    def test_fixture_freezes_exact_pairs_with_closed_vs_live(self):
        payload, evidence = self.candidate()
        daily.validate_market_data(payload, evidence)
        self.assertEqual(evidence['session']['^STOXX50E']['baseline_date'], '2025-12-30')
        # The 2025 year-end bases are now approved (ytd_bases.py), so the S&P
        # baseline is present and the hero carries its YTD figure.
        self.assertEqual(evidence['session']['^GSPC']['baseline_date'], '2025-12-31')
        self.assertEqual(evidence['session']['^GSPC']['baseline_close'], 6845.5)
        self.assertEqual(evidence['session']['^STOXX50E']['baseline_close'], 5791.41)
        self.assertNotEqual(payload['hero']['ytd'], '—')
        self.assertEqual(evidence['session']['BZ']['symbol'], 'BZF27.NYM')
        self.assertEqual(evidence['snapshots']['^N225']['status'], 'closed')
        self.assertEqual(evidence['snapshots']['^HSI']['status'], 'live')
        self.assertIn('^KS11', evidence['snapshot_omissions'])
        self.assertEqual(evidence['snapshots']['ES']['status'], 'live')
        self.assertIn('Nikkei 225', [row[0] for row in payload['index_rows']])
        self.assertNotIn('Hang Seng', [row[0] for row in payload['index_rows']])
        self.assertIn('Hang Seng:', [row[0] for row in payload['watch']])
        self.assertIn('S&P 500 (ESZ26):', [row[0] for row in payload['watch']])
        self.assertNotIn('χαμηλό', str(payload['watch']))

    def venue_snapshot(self, *, lag=True):
        """Venue-dated 2026-11-27 snapshot: US close 25/11, Europe 26/11, Treasury through 24/11."""
        import daily_data_pull as pull

        at = datetime(2026, 11, 27, 9, 32, tzinfo=daily.market.ATHENS)
        contracts = copy.deepcopy(CONTRACTS)
        futures, _ = pull.futures(contracts, at.date())
        yahoo = {}
        for symbol, calendar in (daily.CASH_CAL | futures).items():
            rows = {d: {'close': 100.0 + i, 'low': 99.0}
                    for i, d in enumerate(pull.completed(calendar, at))}
            yahoo[symbol] = {'source': daily.market.yahoo_source(symbol), 'calendar': calendar,
                             'observations': rows}
        yen = yahoo['JPY=X']
        yen.update(fx_cut=daily.market.JPY_NY_CUT, vendor_symbol='JPY=X')
        for day, row in yen['observations'].items():
            start, end = daily.market.jpy_ny_window(day)
            row.update(bar_started_at=start.isoformat(), bar_ended_at=end.isoformat())
        dates = pull.completed(daily.RATES_CAL, at)
        rows = ({'2026-11-23': {t: 4.0 for t in daily.FRED_RATES},
                 '2026-11-24': {t: 4.1 for t in daily.FRED_RATES}} if lag else
                {d: {t: 4.0 + i / 10 for t in daily.FRED_RATES} for i, d in enumerate(dates)})
        missing_curve = {t: [dates[-1]] for t in daily.FRED_RATES} if lag else {}
        treasury = {'source': daily.treasury_url('2026'), 'curve_dates': dates,
                    'missing_curve': missing_curve, 'rows': rows}
        return at, contracts, {'started_at': at.isoformat(), 'yahoo': yahoo, 'treasury': treasury}

    def test_uniform_fred_lag_publishes_last_known_true_date_and_greek_note(self):
        at, contracts, snap = self.venue_snapshot()
        evidence = daily.venue_evidence(at, contracts, snap)
        rates = evidence['rates']
        self.assertIs(rates['latest_known'], True)
        self.assertEqual((rates['date'], rates['close_date'], rates['prev_date'], rates['session_date']),
                         ('2026-11-24', '2026-11-24', '2026-11-23', '2026-11-25'))
        payload = daily.build_payload(evidence, {})
        self.assertEqual(payload['rates_note'],
                         'Αποδόσεις δημοσίου ΗΠΑ: τελευταία γνωστή τιμή 24/11 από το U.S. Treasury '
                         '(καθυστέρηση δημοσίευσης).')
        rows = {row[0]: row[1:] for row in payload['comm_rows'] if row[1]}
        self.assertEqual(rows['10ετές'][:2], ['4,10% (24/11)', '4,00% (23/11)'])
        daily.validate_market_data(payload, evidence)
        payload['rates_note'] = ''
        with self.assertRaisesRegex(ValueError, 'latest-known yield curve note'):
            daily.validate_market_data(payload, evidence)

    def test_complete_curve_carries_no_latest_known_note(self):
        at, contracts, snap = self.venue_snapshot(lag=False)
        evidence = daily.venue_evidence(at, contracts, snap)
        self.assertNotIn('latest_known', evidence['rates'])
        payload = daily.build_payload(evidence, {})
        self.assertEqual(payload['rates_note'], '')
        rows = {row[0]: row[1:] for row in payload['comm_rows'] if row[1]}
        self.assertTrue(rows['10ετές'][0].endswith('(25/11)'))
        daily.validate_market_data(payload, evidence)
        payload['rates_note'] = 'Αποδόσεις δημοσίου ΗΠΑ: τελευταία γνωστή τιμή 24/11 από το U.S. Treasury.'
        with self.assertRaisesRegex(ValueError, 'unexpected latest-known yield curve note'):
            daily.validate_market_data(payload, evidence)

    def test_divergent_tenor_latest_dates_still_fail_closed(self):
        at, contracts, snap = self.venue_snapshot()
        del snap['treasury']['rows']['2026-11-24']['10Y']
        with self.assertRaisesRegex(ValueError, r'Treasury: required yield curve missing for 2026-11-25'):
            daily.venue_evidence(at, contracts, snap)

    def test_frozen_2026_11_27_snapshot_reports_uniform_fred_lag(self):
        root = Path(__file__).resolve().parents[1]
        folder = root / 'outputs/market-data/2026-11-27'
        contracts = json.loads((root / 'assets/market-futures.json').read_text(encoding='utf-8'))['contracts']
        evidence = None
        for candidate in sorted(folder.glob('*.json'), reverse=True):
            snap = json.loads(candidate.read_text(encoding='utf-8'))
            if 'treasury' not in snap or not snap['treasury'].get('rows'):
                continue
            try:
                evidence = daily.venue_evidence(daily.market.timestamp(snap['started_at']), contracts, snap)
            except daily.MarketDataError:
                # Older snapshots are tied to an earlier contract map (BZF27 era).
                continue
            break
        if evidence is None:
            self.skipTest('no treasury-shaped frozen 2026-11-27 snapshot compatible with the current contract map')
        if evidence['rates'].get('latest_known'):
            self.assertEqual(evidence['rates']['close_date'], '2026-11-24')
        daily.validate_market_data(daily.build_payload(evidence, {}), evidence)

    def test_historical_issue_and_missing_final_asia_bar_never_relabel_old_close(self):
        payload, evidence = self.candidate(cutoff=datetime(2026, 11, 26, 7, tzinfo=timezone.utc))
        self.assertFalse(evidence['snapshots'])
        self.assertFalse(payload['asia_present'])
        payload, evidence = self.candidate(drop=('^N225', ISSUE))
        self.assertFalse(payload['asia_present'])
        self.assertIn('^N225', evidence['snapshot_omissions'])

    def test_missing_prior_bar_holds_even_if_older_bar_exists(self):
        with self.assertRaisesRegex(ValueError, r'\^GSPC.*2026-11-23'):
            self.candidate(drop=('^GSPC', '2026-11-23'))

    def test_official_monthly_treasury_table_recovers_exact_dates_when_csv_fails(self):
        from unittest.mock import patch
        columns = ('tdr-date', 'tc-30year', 'bc-3month', 'bc-2year', 'bc-5year', 'bc-10year', 'bc-30year')
        def row(values):
            return '<tr>' + ''.join(f'<td headers="view-field-{key}-table-column">{val}</td>'
                                    for key, val in zip(columns, values.split())) + '</tr>'
        html = ('<table><tbody>' + row('11/23/2026 N/A 4.37 4.63 4.74 4.92 5.29')
                + row('11/24/2026 N/A 4.36 4.63 4.69 4.91 5.30') + '</tbody></table>')
        with (patch.object(daily, 'csv_rows', side_effect=TimeoutError),
              patch('curl_cffi.requests.get') as response):
            response.return_value.content = html.encode()
            curve = daily.treasury(DAY, '2026-11-23')
            self.assertEqual(curve['close']['10Y'], 4.91)
            self.assertEqual(curve['prev']['10Y'], 4.92)
            self.assertIn('field_tdr_date_value_month=202611', curve['sources'][0])
            with self.assertRaisesRegex(ValueError, 'exact curve missing'):
                daily.treasury(ISSUE, DAY)

    def test_missing_required_commodity_or_rates_holds(self):
        with self.assertRaisesRegex(ValueError, r'BZF27\.NYM.*2026-11-24'):
            self.candidate(drop=('BZF27.NYM', DAY))
        with self.assertRaisesRegex(ValueError, r'exact curve missing on 2026-11-24'):
            self.candidate(rates_missing=True)

    def test_prior_date_mismatch_cannot_share_table_header(self):
        # After Thanksgiving, NYSE/SIFMA's previous date is Wednesday while
        # the futures and FX calendars include the Thursday session.
        payload, evidence = self.candidate()
        evidence['session']['CL']['prev_date'] = '2026-11-20'
        with self.assertRaisesRegex(ValueError, 'CL: observation date/calendar/contract mismatch'):
            daily.validate_market_data(payload, evidence)
        payload['comm_prev_label'] = 'Προηγ. 20/11'
        _, evidence = self.candidate()
        with self.assertRaisesRegex(ValueError, 'display dates'):
            daily.validate_market_data(payload, evidence)

    def test_rollover_alias_expiry_and_mismatched_symbol_are_rejected(self):
        for symbol, last_trade in [('BZ=F', '2026-11-30'), ('BZV26.NYM', '2026-08-28')]:
            with self.assertRaises(ValueError):
                daily.market.contract_spec('BZ', {'symbol': symbol, 'last_trade': last_trade},
                                           daily.market.iso_day(DAY))
        payload, evidence = self.candidate()
        evidence['session']['BZ']['symbol'] = 'BZG27.NYM'
        with self.assertRaisesRegex(ValueError, 'BZ: observation date/calendar/contract mismatch'):
            daily.validate_market_data(payload, evidence)

    def test_ytd_and_actual_display_values_are_independently_checked(self):
        payload, evidence = self.candidate()
        payload['index_rows'][1][3] = '+26,25%'  # Provider-supplied base cannot override a null.
        with self.assertRaisesRegex(ValueError, 'S&P 500 YTD'):
            daily.validate_market_data(payload, evidence)
        payload, evidence = self.candidate()
        payload['index_rows'][1][1] = '100,00'
        with self.assertRaisesRegex(ValueError, 'S&P 500: displayed'):
            daily.validate_market_data(payload, evidence)

    def test_official_ytd_base_overrules_vendor_bar_and_calculates_1_78(self):
        _, evidence = self.candidate()
        evidence['session']['^STOXX50E']['close'] = 5894.46
        payload = daily.build_payload(evidence, {})
        daily.validate_market_data(payload, evidence)
        self.assertEqual(next(r[3] for r in payload['index_rows'] if r[0]=='Euro STOXX 50'), '+1,78%')
        evidence['session']['^STOXX50E']['baseline_close'] = 5796.0
        with self.assertRaisesRegex(ValueError, 'YTD baseline'):
            daily.validate_market_data(payload, evidence)

    def test_stale_future_quote_and_one_missing_eu_sector_are_omitted(self):
        payload, evidence = self.candidate(drop=('EXV3.DE', DAY),
                                           quote_updates={'ESZ26.CME': ('2026-11-25T06:20:00+00:00', 102.)})
        self.assertEqual(payload['sectors_eu'], [])
        self.assertIn('ES', evidence['snapshot_omissions'])
        self.assertNotIn('ESZ26', str(payload['watch']))

    def test_early_close_is_calendar_not_weekday_or_provider_assumption(self):
        m = daily.market
        friday = '2026-11-27'
        quotes = [(ISSUE, 100.), (friday, 101.)]
        with self.assertRaisesRegex(ValueError, 'is not closed'):
            m.pair('^GSPC', 'NYSE', quotes, friday, datetime(2026, 11, 27, 17, 59, tzinfo=timezone.utc))
        row = m.pair('^GSPC', 'NYSE', quotes, friday, datetime(2026, 11, 27, 18, 1, tzinfo=timezone.utc))
        self.assertEqual(row['prev_date'], ISSUE)

    def test_runner_requires_named_contract_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            with self.assertRaisesRegex(ValueError, 'contract'):
                daily.collect_candidate(DAY, ISSUE, {}, out)
            self.assertEqual(list(out.iterdir()), [])

    def test_no_low_does_not_turn_the_close_into_a_low(self):
        self.assertEqual(daily.close_watch('Nvidia:', 120.0, None, ' $'),
                         ['Nvidia:', ' κλείσιμο 120,00 $.'])
        self.assertNotIn('αν χάσει', daily.close_watch('Nvidia:', 120, 115, ' $')[1])
