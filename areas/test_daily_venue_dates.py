"""Venue-dated closes, early closes, non-settlement days and stale-data guards."""
import contextlib
import copy
import hashlib
import io
import json
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch
import unittest

from pandas import DataFrame, to_datetime

import build_omen_daily
import check_pdf
import daily_calendar_ff as ff
import daily_data_pull as pull
import daily_market as market
import daily_rehearsal as rehearsal
import make_daily as daily
import morning_numbers as numbers
import pymupdf
import write_daily

CONTRACTS = json.loads((Path(__file__).resolve().parents[1] /
                        'assets/market-futures.json').read_text(encoding='utf-8'))['contracts']


def fixture(issue, contracts=CONTRACTS):
    """Synthetic observation rows on each symbol's own actual completed pair."""
    at = datetime.fromisoformat(issue + 'T08:40:00+02:00').astimezone(market.ATHENS)
    day = daily._two_completed('NYSE', at)[1]
    cfg = daily._contracts({'contracts': contracts}, market.iso_day(day), at.date())
    yahoo = {}
    specs = [(t, t, daily.CASH_CAL[t]) for t in daily.CASH_CAL]
    specs += [(t, cfg[t]['symbol'], market.FUTURE_CAL[t]) for t, _ in daily.COMM]
    for t, symbol, calendar in specs:
        prior, current = pull.completed(calendar, at)
        rows = {prior: {'close': 100.0, 'low': 99.0},
                current: {'close': 101.0, 'low': 99.0}}
        yahoo[symbol] = {'source': market.yahoo_source(symbol), 'calendar': calendar,
                         'observations': rows}
        if t in ('JPY=X', 'EURUSD=X'):
            yahoo[symbol].update(fx_cut=market.FX_NY_CUT, vendor_symbol=symbol)
            for d, row in rows.items():
                start, end = market.ny_1600_window(d)
                row.update(bar_started_at=start.isoformat(), bar_ended_at=end.isoformat())
    rates = pull.completed(daily.RATES_CAL, at)
    treasury = {'source': daily.treasury_url('2026'),
                'rows': {d: {t: 4.0 for t in daily.FRED_RATES} for d in rates},
                'missing_curve': {}}
    return at, cfg, {'started_at': at.isoformat(), 'yahoo': yahoo, 'treasury': treasury}


class VenueDateTests(unittest.TestCase):
    def build(self, issue):
        at, cfg, snap = fixture(issue)
        evidence = daily.venue_evidence(at, cfg, snap)
        payload = daily.build_payload(evidence, {})
        daily.validate_market_data(payload, evidence)
        return evidence, payload

    def test_christmas_2026_uses_each_venues_actual_last_close(self):
        evidence, payload = self.build('2026-12-25')
        session = evidence['session']
        self.assertEqual(evidence['session_day'], '2026-12-24')
        self.assertEqual(evidence['eu_day'], '2026-12-23')
        self.assertEqual((session['^GDAXI']['date'], session['^GDAXI']['prev_date']),
                         ('2026-12-23', '2026-12-22'))
        self.assertEqual((session['^STOXX50E']['date'], session['^STOXX50E']['prev_date']),
                         ('2026-12-23', '2026-12-22'))
        self.assertEqual((session['^FCHI']['date'], session['^FCHI']['prev_date']),
                         ('2026-12-24', '2026-12-23'))
        self.assertEqual((session['^FTSE']['date'], session['^FTSE']['prev_date']),
                         ('2026-12-24', '2026-12-23'))
        self.assertEqual((session['^GSPC']['date'], session['^GSPC']['prev_date']),
                         ('2026-12-24', '2026-12-23'))
        self.assertEqual((evidence['rates']['date'], evidence['rates']['prev_date']),
                         ('2026-12-24', '2026-12-23'))
        self.assertIn('ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 24/12', [row[0] for row in payload['index_rows']])
        self.assertIn('ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ', [row[0] for row in payload['index_rows']])
        names = [row[0] for row in payload['index_rows']]
        self.assertIn('DAX (23/12)', names)
        self.assertIn('CAC 40 (24/12)', names)
        self.assertIn('23/12', payload['data_line'])
        self.assertIn('24/12', payload['data_line'])
        self.assertIn('αφορούν τις αναγραφόμενες συνεδριάσεις', payload['data_line'])
        # Renderer/editor contracts must still recognise every dated EU label.
        moves = write_daily.market_moves(payload)
        for code in ('{market:eu-stoxx}', '{market:eu-dax}',
                     '{market:eu-cac}', '{market:eu-ftse}'):
            self.assertIn(code, moves)
        # A row claiming another venue's date cannot pass validation.
        broken = copy.deepcopy(evidence)
        broken['session']['^FCHI']['date'] = '2026-12-23'
        with self.assertRaisesRegex(ValueError, r'\^FCHI'):
            daily.validate_market_data(payload, broken)
        broken = copy.deepcopy(evidence)
        broken['session']['^FCHI']['prev_date'] = '2026-12-22'
        with self.assertRaisesRegex(ValueError, r'\^FCHI'):
            daily.validate_market_data(payload, broken)
        tampered = copy.deepcopy(payload)
        next(row for row in tampered['index_rows'] if row[0] == 'CAC 40 (24/12)')[0] = 'CAC 40'
        with self.assertRaises(ValueError):
            daily.validate_market_data(tampered, evidence)

    def test_monday_after_christmas_records_friday_closure_not_stale_zero(self):
        evidence, payload = self.build('2026-12-28')
        self.assertEqual(evidence['session_day'], '2026-12-24')
        holidays = evidence['holidays']
        self.assertEqual(holidays['NYSE'], {'date': '2026-12-25', 'status': 'closed',
                                            'reference_date': '2026-12-24'})
        self.assertEqual(holidays['SIFMA_US']['status'], 'closed')
        self.assertEqual(holidays['CME Globex Equity']['status'], 'closed')
        self.assertIn('ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 24/12', [row[0] for row in payload['index_rows']])
        self.assertIn('Ομόλογα ΗΠΑ: αργία 25/12', payload['comm_source'])
        self.assertNotIn('CME: χωρίς ημερήσιο διακανονισμό 25/12', payload['comm_source'])
        dates = {row['date'] for t, row in evidence['session'].items()
                 if t not in ('EURUSD=X', 'JPY=X')}
        self.assertNotIn('2026-12-25', dates)
        # FOREX has fixed Christmas Day / New Year's Day closures: its latest
        # completed pair is 23/12 and 24/12, not a bar on a closed holiday.
        self.assertEqual((evidence['session']['EURUSD=X']['date'],
                          evidence['session']['EURUSD=X']['prev_date']),
                         ('2026-12-24', '2026-12-23'))
        self.assertEqual((evidence['session']['JPY=X']['date'],
                          evidence['session']['JPY=X']['prev_date']),
                         ('2026-12-24', '2026-12-23'))
        dates = {row['date'] for row in evidence['session'].values()}
        self.assertNotIn('2026-12-25', dates)

    def test_2027_january_4_mixed_venues_and_absent_ytd(self):
        evidence, payload = self.build('2027-01-04')
        self.assertEqual(evidence['session_day'], '2026-12-31')
        self.assertEqual(evidence['eu_day'], '2026-12-30')
        self.assertEqual(evidence['session']['^STOXX50E']['date'], '2026-12-30')
        self.assertEqual(evidence['session']['^GDAXI']['date'], '2026-12-30')
        self.assertEqual(evidence['session']['^FCHI']['date'], '2026-12-31')
        self.assertEqual(evidence['session']['^FTSE']['date'], '2026-12-31')
        self.assertEqual(evidence['rates']['date'], '2026-12-31')
        self.assertEqual(evidence['holidays']['NYSE']['date'], '2027-01-01')
        self.assertIn('ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 31/12', [row[0] for row in payload['index_rows']])
        self.assertEqual(payload['hero']['ytd'], '—')
        self.assertEqual({row[3] for row in payload['index_rows'] if row[1]}, {'—'})
        package = numbers.build(evidence)
        self.assertEqual(package['indices']['^FCHI']['date'], '2026-12-31')
        self.assertEqual(package['indices']['^GDAXI']['date'], '2026-12-30')
        self.assertEqual(package['rates']['date'], '2026-12-31')

    def test_veterans_day_rates_have_their_own_completed_sifma_session(self):
        evidence, payload = self.build('2026-11-12')
        self.assertEqual(evidence['session_day'], '2026-11-11')
        self.assertEqual((evidence['rates']['date'], evidence['rates']['prev_date'],
                          evidence['rates']['session_date']),
                         ('2026-11-10', '2026-11-09', '2026-11-10'))
        package = numbers.build(evidence)
        self.assertEqual(package['rates']['date'], '2026-11-10')
        self.assertEqual(package['rates']['session_date'], '2026-11-10')
        # A later NYSE date must not silently relabel the bond session.
        broken = copy.deepcopy(evidence)
        broken['rates']['date'] = '2026-11-11'
        with self.assertRaisesRegex(ValueError, 'Treasury'):
            daily.validate_market_data(payload, broken)


class NonSettlementTests(unittest.TestCase):
    def test_cme_no_settlement_dates_2026_and_2027(self):
        for day in ('2026-11-26', '2027-01-18', '2027-02-15', '2027-03-26', '2027-05-31',
                    '2027-06-18', '2027-07-05', '2027-09-06', '2027-11-25', '2027-12-24'):
            with self.subTest(day=day):
                self.assertTrue(market.no_daily_reference('CME Globex Equity', day))
                self.assertTrue(market.no_daily_reference('CMEGlobex_CL', day))
        for day in ('2026-11-27', '2027-11-26', '2026-12-24'):
            with self.subTest(day=day):
                self.assertFalse(market.no_daily_reference('CME Globex Equity', day))
        # Juneteenth is a third Friday: equity expiry shifts to Thursday.
        self.assertEqual(market.contract_expiry('ES', 2026, 6), date(2026, 6, 18))
        self.assertEqual(market.contract_expiry('ES', 2027, 6), date(2027, 6, 17))
        with self.assertRaisesRegex(market.MarketDataError, 'holiday boundary'):
            market.contract_spec('ES', {'symbol': 'ESM26.CME', 'last_trade': '2026-06-19'},
                                 date(2026, 5, 20))

    def test_mlk_2027_completed_skips_no_settlement_and_prior_watch(self):
        at = datetime(2027, 1, 19, 8, 40, tzinfo=market.ATHENS)
        self.assertEqual(pull.completed('CME Globex Equity', at),
                         ['2027-01-14', '2027-01-15'])
        earlier = datetime(2027, 1, 19, 8, 40, tzinfo=market.ATHENS)
        hours, prior = market.session_dates('CME Globex Equity',
                                             earlier.date().isoformat())
        self.assertEqual(prior, '2027-01-15')
        self.assertEqual(hours['market_close'].date(), date(2027, 1, 19))
        quote = {'symbol': 'ESH27.CME', 'type': 'FUTURE',
                 'time': '2027-01-19T06:30:00+00:00', 'value': 7200.0}
        bars = [('2027-01-14', 7100.0), ('2027-01-15', 7150.0), ('2027-01-18', 7190.0)]
        row = market.snapshot('ESH27.CME', 'CME Globex Equity', '2027-01-19',
                              at, quote, bars, future=True)
        self.assertEqual((row['date'], row['prev_date'], row['prev'], row['status']),
                         ('2027-01-19', '2027-01-15', 7150.0, 'live'))
        holidays = pull.holiday_context(at)
        self.assertEqual(holidays['CME Globex Equity']['status'], 'no_settlement')
        self.assertEqual(holidays['CME Globex Equity']['reference_date'], '2027-01-15')
        # A no-settlement day is not a daily close reference for a contract.
        with self.assertRaisesRegex(ValueError, 'no daily settlement'):
            market.pair('GCG27.CMX', 'CMEGlobex_GC', [('2027-01-15', 100.0), ('2027-01-18', 101.0)],
                        '2027-01-18', datetime(2027, 1, 19, 8, 40, tzinfo=market.ATHENS))


class EarlyCloseFxTests(unittest.TestCase):
    def fetch_fx(self, symbol, stamps, values, at):
        bars = DataFrame({'Close': values}, index=to_datetime(stamps, utc=True))
        with patch('yfinance.Ticker') as yf:
            ticker = yf.return_value
            ticker.history.return_value = bars
            ticker.history_metadata = {'symbol': symbol, 'instrumentType': 'CURRENCY',
                                       'dataGranularity': '1h', 'exchangeTimezoneName': 'UTC'}
            return pull.fetch_yahoo(symbol, 'FOREX', ['2026-11-26', '2026-11-27'], at=at)

    def test_equity_early_close_does_not_move_fx_1600_new_york(self):
        at = datetime(2026, 11, 28, 8, 40, tzinfo=market.ATHENS)
        # 2026-11-27 13:00 ET (18:00 UTC) is the early NYSE close; the FX cut is 15:00 ET
        # (20:00 UTC) -> 16:00 ET. The 18:00 bar must not be chosen.
        row = self.fetch_fx('EURUSD=X', ['2026-11-26 20:00', '2026-11-27 18:00',
                                         '2026-11-27 20:00'], [1.10, 1.20, 1.30], at)
        self.assertEqual(row['status'], 'ok')
        self.assertEqual(row['fx_cut'], 'ny_1600')
        self.assertEqual(row['observations']['2026-11-26']['close'], 1.10)
        self.assertEqual(row['observations']['2026-11-27']['close'], 1.30)
        self.assertEqual(row['observations']['2026-11-27']['bar_started_at'],
                         '2026-11-27T22:00:00+02:00')
        self.assertEqual(row['observations']['2026-11-27']['bar_ended_at'],
                         '2026-11-27T23:00:00+02:00')
        # Only the 13:00 ET early-close bar is present: hold, never relabel it as 16:00.
        missing = self.fetch_fx('EURUSD=X', ['2026-11-26 20:00', '2026-11-27 18:00'],
                                [1.10, 1.20], at)
        self.assertEqual(missing['status'], 'missing')
        self.assertIn('2026-11-27', missing['missing'])
        self.assertNotIn('2026-11-27', missing['observations'])

    def test_cnbc_early_close_quote_must_postdate_actual_close(self):
        base = {'symbol': '.SPX', 'code': 0, 'name': 'S&P 500', 'source': 'Exchange',
                'last': '6,900.00', 'previous_day_closing': '6,850.00'}
        at = datetime(2026, 11, 27, 21, 0, tzinfo=market.ATHENS)
        missing, dates = ['2026-11-27'], ['2026-11-25', '2026-11-27']
        early = base | {'last_time': '2026-11-27T12:55:00.000-0500'}
        self.assertEqual(pull.cnbc_previous_close('^GSPC', missing, dates, at,
                                                  quotes={'.SPX': early}), {})
        closed = base | {'last_time': '2026-11-27T13:05:00.000-0500'}
        filled = pull.cnbc_previous_close('^GSPC', missing, dates, at,
                                          quotes={'.SPX': closed})
        self.assertEqual(filled['2026-11-27']['close'], 6900.0)
        self.assertEqual(filled['2026-11-27']['field'], 'last')

    def test_yahoo_metadata_early_close_and_no_false_zero(self):
        meta = {'symbol': 'XLB', 'instrumentType': 'ETF', 'exchangeName': 'NYSEARCA',
                'exchangeTimezoneName': 'America/New_York',
                'regularMarketTime': datetime(2026, 11, 27, 13, 5,
                                              tzinfo=market.NEW_YORK),
                'regularMarketPrice': 90.0, 'fulldayChange': -1.0,
                'regularMarketChangePercent': -1.0989}
        at = datetime(2026, 11, 28, 8, 40, tzinfo=market.ATHENS)
        filled = pull.yahoo_meta_close('XLB', ['2026-11-25', '2026-11-27'],
                                       ['2026-11-25', '2026-11-27'], at, meta=meta)
        self.assertEqual(filled['2026-11-27']['close'], 90.0)
        self.assertAlmostEqual(filled['2026-11-25']['close'], 91.0)
        # A zero change without a reported percentage must not create a 0.00% prior close.
        no_pct = dict(meta, regularMarketChangePercent=None)
        partial = pull.yahoo_meta_close('XLB', ['2026-11-25', '2026-11-27'],
                                        ['2026-11-25', '2026-11-27'], at, meta=no_pct)
        self.assertIn('2026-11-27', partial)
        self.assertNotIn('2026-11-25', partial)
        # Before the actual 13:00 ET early close the quote is intraday, not a close.
        before = dict(meta, regularMarketTime=datetime(2026, 11, 27, 12, 55,
                                                       tzinfo=market.NEW_YORK))
        self.assertEqual(pull.yahoo_meta_close('XLB', ['2026-11-25', '2026-11-27'],
                                               ['2026-11-25', '2026-11-27'], at, meta=before), {})

class RealArchiveTests(unittest.TestCase):
    SNAP = Path('/home/hermes/projects/international-markets-numbers-package/outputs/'
                'market-data/2026-12-23/084006-438676.json')

    def test_real_22_dec_snapshot_rebuilds_dated_payload_and_numbers(self):
        if not self.SNAP.is_file():
            self.skipTest('local 23/12 archive unavailable')
        snap = json.loads(self.SNAP.read_text(encoding='utf-8'))
        at = market.timestamp(snap['started_at'])
        evidence = daily.venue_evidence(at, CONTRACTS, snap)
        self.assertEqual((evidence['session_day'], evidence['eu_day']),
                         ('2026-12-22', '2026-12-22'))
        payload = daily.build_payload(evidence, {})
        daily.validate_market_data(payload, evidence)
        package = numbers.build(evidence)
        numbers.verify_package(package)
        self.assertEqual(package['indices']['^GSPC']['close'], 7318.06982421875)
        self.assertEqual(package['indices']['^GDAXI']['close'], 25939.9296875)
        self.assertEqual(package['rates']['date'], '2026-12-22')
        # 22/12 close and 21/12 prior are different dates and distinct values.
        self.assertNotEqual(evidence['session']['^GSPC']['close'],
                            evidence['session']['^GSPC']['prev'])


class PrivateOfflineTestFixturePDF(unittest.TestCase):
    """Private offline TEST fixture (synthetic values), never an edition/archive."""

    LABELS = {
        '2026-12-25': ('ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 24/12', 'ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ',
                       'Euro STOXX 50 (23/12)', 'DAX (23/12)',
                       'CAC 40 (24/12)', 'FTSE 100 (24/12)'),
        '2027-01-04': ('ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 31/12', 'ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ',
                       'Euro STOXX 50 (30/12)', 'DAX (30/12)',
                       'CAC 40 (31/12)', 'FTSE 100 (31/12)'),
    }

    def test_genuine_renderer_and_semantic_pdf_checks_on_mixed_dated_fixture(self):
        for issue, labels in self.LABELS.items():
            with self.subTest(issue=issue), tempfile.TemporaryDirectory(
                    prefix=f'private-offline-TEST-mixed-eu-{issue}-') as tmp:
                root = Path(tmp) / f'TEST-fixture-{issue}'
                root.mkdir()
                (root / 'PRIVATE-OFFLINE-TEST-FIXTURE.txt').write_text(
                    'Synthetic private offline renderer/PDF test fixture. Not an edition, '
                    'not an archive input, not a market claim.\n', encoding='utf-8')
                at, cfg, snapshot = fixture(issue)
                evidence = daily.venue_evidence(at, cfg, snapshot)
                payload = daily.build_payload(evidence, {})
                daily.validate_market_data(payload, evidence)
                payload_path = root / f'TEST-daily-{issue}.json'
                payload_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                        encoding='utf-8')
                pdf = root / f'TEST-omen-daily-{issue}.pdf'
                build_omen_daily.build(build_omen_daily.escape_amp(payload), pdf)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    status = check_pdf.main([str(pdf), '--payload', str(payload_path)])
                self.assertEqual(status, 0, out.getvalue())
                self.assertIn('CHECK OK', out.getvalue())
                self.assertIn('semantic payload OK', out.getvalue())
                with pymupdf.open(pdf) as doc:
                    self.assertGreaterEqual(len(doc), 3)
                    text = ' '.join(' '.join(page.get_text().split()) for page in doc)
                for label in labels:
                    self.assertIn(label, text)
                # A changed dated label is rejected by the semantic PDF gate.
                tampered = copy.deepcopy(payload)
                next(row for row in tampered['index_rows']
                     if row[0] == labels[2])[0] = 'Euro STOXX 50 (99/99)'
                tampered_path = root / f'TEST-tampered-{issue}.json'
                tampered_path.write_text(json.dumps(tampered, ensure_ascii=False),
                                         encoding='utf-8')
                with contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    bad_status = check_pdf.main([str(pdf), '--payload', str(tampered_path)])
                self.assertNotEqual(bad_status, 0)


class MixedVenueRehearsalTests(unittest.TestCase):
    """Full rehearsal on private offline TEST fixture through genuine renderer/gate."""

    def test_mixed_holiday_venue_dated_rehearsal_reaches_real_pdf_and_semantic_gate(self):
        issue = '2026-12-25'
        at, cfg, snapshot = fixture(issue)
        evidence = daily.venue_evidence(at, cfg, snapshot)
        payload = daily.build_payload(evidence, {})
        daily.validate_market_data(payload, evidence)
        raw = json.dumps([{
            'title': 'TEST private offline fixture event', 'country': 'USD',
            'date': '2026-12-25T08:30:00-05:00', 'impact': 'High',
            'forecast': '1.0%', 'previous': '0.9%'}]).encode('utf-8')
        packet = ff.build_packet(date.fromisoformat(issue), raw,
                                 datetime.fromisoformat(issue + 'T08:40:00+02:00'))
        response = {
            'headline': '{market:us-spx} — μεικτή εικόνα',
            'reading': 'Οι δείκτες δεν κινήθηκαν μαζί.\n{news:none}',
            'us_head': 'ΗΠΑ',
            'us_paras': ['Ο S&P 500 {market:us-spx} και ο Nasdaq {market:us-nasdaq}.',
                         'Ο Dow {market:us-dow} κινήθηκε.'],
            'eu_head': 'Ευρώπη',
            'eu_para': 'Ο DAX {market:eu-dax} και ο Euro STOXX 50 {market:eu-stoxx}.',
            'comm_head': 'Εμπορεύματα σε άνοδο',
            'comm_para': 'Το Brent {market:comm-brent}.',
            'overnight': '\n'.join(
                f'{{market:{row["code"]}}}'
                for row in (write_daily.overnight_selection(payload)['required']
                            or write_daily.overnight_selection(payload)['observed'])),
        }
        def pick(condition):
            return (condition['declaration']
                    if write_daily.mentions(condition['declaration'], condition['names'])
                    else condition['names'][0])
        safe = [pick(c) for c in write_daily.cause_conditions(payload)]
        if safe:
            response['reading'] += ('\nΟι κινήσεις ελέγχθηκαν: '
                                    + ', '.join(dict.fromkeys(safe)) + ' {news:none}')
        with tempfile.TemporaryDirectory(
                prefix='private-offline-TEST-rehearsal-mixed-eu-') as tmp:
            root = Path(tmp)
            (root / 'PRIVATE-OFFLINE-TEST-FIXTURE.txt').write_text(
                'Synthetic private offline rehearsal TEST fixture.\n', encoding='utf-8')
            folder = root / issue
            folder.mkdir()
            payload_file = folder / f'daily-{issue}.json'
            payload_file.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            evidence['payload_sha256'] = hashlib.sha256(payload_file.read_bytes()).hexdigest()
            market_file = folder / f'market-evidence-{issue}.json'
            market_file.write_text(json.dumps(evidence, ensure_ascii=False), encoding='utf-8')
            calendar_file = folder / 'calendar.json'
            calendar_file.write_text(json.dumps(packet, ensure_ascii=False), encoding='utf-8')
            out = root / 'rehearsal' / issue
            with patch.object(write_daily, 'call_astra', return_value=json.dumps(response)):
                receipt_path = rehearsal.run(payload_file, market_file, calendar_file, out)
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertEqual(receipt['status'], 'rehearsal')
            review = out / 'editor-review'
            pdf = review / f'omen-daily-{issue}.pdf'
            self.assertTrue(pdf.is_file())
            with pymupdf.open(pdf) as doc:
                text = ' '.join(' '.join(page.get_text().split()) for page in doc)
            for label in ('Euro STOXX 50 (23/12)', 'DAX (23/12)',
                          'CAC 40 (24/12)', 'FTSE 100 (24/12)',
                          'ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 24/12'):
                self.assertIn(label, text)
            out_check = io.StringIO()
            with contextlib.redirect_stdout(out_check):
                status = check_pdf.main([str(pdf), '--payload',
                                         str(review / f'daily-{issue}.json')])
            self.assertEqual(status, 0, out_check.getvalue())
            self.assertIn('semantic payload OK', out_check.getvalue())


if __name__ == '__main__':
    unittest.main()
