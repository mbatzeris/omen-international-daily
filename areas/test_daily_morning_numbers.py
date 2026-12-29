"""Synthetic fixtures only: morning numbers strict gate, stable IDs and availability."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import morning_numbers as mn  # noqa: E402

ISSUE = '2026-12-17'
SESSION = '2026-12-16'


def index(symbol, close, prev, name=None, *, day=SESSION, prev_day='2026-12-15'):
    return {'symbol': symbol, 'source': 'https://finance.yahoo.com/quote/%5EGSPC/history/',
            'calendar': 'NYSE', 'date': day, 'prev_date': prev_day,
            'close': close, 'prev': prev}


def evidence():
    session = {
        '^GSPC': index('^GSPC', 6974.08, 6893.46),
        '^IXIC': index('^IXIC', 23448.50, 23106.43),
        '^DJI': index('^DJI', 47916.42, 47709.80),
        '^VIX': index('^VIX', 23.77, 25.40),
        '^STOXX50E': index('^STOXX50E', 5948.72, 6008.10),
        '^GDAXI': index('^GDAXI', 24823.37, 25141.77),
        '^FCHI': index('^FCHI', 8012.95, 8124.25),
        '^FTSE': index('^FTSE', 10496.60, 10604.77),
        'EURUSD=X': index('EURUSD=X', 1.16, 1.15),
        'JPY=X': {**index('JPY=X', 160.20, 159.80), 'fx_cut': 'ny_1600',
                  'vendor_symbol': 'USDJPY=X'},
        'BZ': {**index('BZ', 86.18, 83.17), 'symbol': 'BZG27.NYM',
               'contract': {'symbol': 'BZG27.NYM', 'maturity': '2027-02', 'last_trade': '2027-01-29'}},
        'CL': {**index('CL', 78.34, 76.08), 'symbol': 'CLF27.NYM',
               'contract': {'symbol': 'CLF27.NYM', 'maturity': '2027-01', 'last_trade': '2026-12-21'}},
        'GC': {**index('GC', 3638.80, 3738.10), 'symbol': 'GCG27.CMX',
               'contract': {'symbol': 'GCG27.CMX', 'maturity': '2027-02', 'last_trade': '2027-02-24'}},
        'SI': {**index('SI', 41.77, 43.33), 'symbol': 'SIH27.CMX',
               'contract': {'symbol': 'SIH27.CMX', 'maturity': '2027-03', 'last_trade': '2027-03-29'}},
    }
    return {
        'schema': 1, 'status': 'review_only', 'venue_dated': True,
        'issue_day': ISSUE, 'session_day': SESSION, 'eu_day': SESSION,
        'collected_at': '2026-12-17T08:40:06+02:00',
        'session': session,
        'rates': {'calendar': 'SIFMA_US', 'date': SESSION, 'prev_date': '2026-12-15',
                  'sources': ['https://home.treasury.gov/resource-center/data-chart-center/'
                              'interest-rates/daily-treasury-rate-archives/par-yield-curve-rates-2026.csv'],
                  'close': {'3M': 4.39, '2Y': 4.71, '5Y': 4.73, '10Y': 4.90, '30Y': 5.30},
                  'prev': {'3M': 4.39, '2Y': 4.67, '5Y': 4.66, '10Y': 4.84, '30Y': 5.24}},
        'contracts': {
            'BZ': {'symbol': 'BZG27.NYM', 'maturity': '2027-02', 'last_trade': '2027-01-29'},
            'CL': {'symbol': 'CLF27.NYM', 'maturity': '2027-01', 'last_trade': '2026-12-21'},
            'GC': {'symbol': 'GCG27.CMX', 'maturity': '2027-02', 'last_trade': '2027-02-24'},
            'SI': {'symbol': 'SIH27.CMX', 'maturity': '2027-03', 'last_trade': '2027-03-29'},
            'ES': {'symbol': 'ESZ26.CME', 'maturity': '2026-12', 'last_trade': '2026-12-18'},
        },
    }


def payload():
    return {
        'hero': {'id': 'spx', 'value': '6.974,08', 'day': '+1,17%'},
        'tiles': [
            {'id': 'nasdaq-composite', 'label': 'ANY DISPLAY LABEL', 'value': '23.448,50', 'change': '+1,48%'},
            {'id': 'dow-jones', 'label': 'DOW', 'value': '47.916,42', 'change': '+0,43%'},
            {'id': 'euro-stoxx-50', 'label': 'SX5E', 'value': '5.948,72', 'change': '−0,99%'},
            {'id': 'vix', 'label': 'VIX', 'value': '23,77', 'change': '−6,42%'},
            {'id': 'us-10y', 'label': '10Y', 'value': '4,90%', 'change': ''},
            {'id': 'brent', 'label': 'BRENT', 'value': '86,18 $', 'change': '+3,62%'},
        ],
    }


class MorningNumbersTests(unittest.TestCase):
    def test_build_is_complete_with_stable_ids_and_arithmetic(self):
        package = mn.build(evidence(), generated_at='2026-12-17T08:40:07+00:00')
        self.assertEqual(package['schema'], 2)
        self.assertEqual(package['issue_day'], ISSUE)
        self.assertEqual(package['session_day'], SESSION)
        self.assertEqual(package['verification']['status'], 'verified')
        self.assertEqual(package['verification']['required'], 'complete')
        self.assertEqual(set(package['indices']), set(mn.INDEX_IDS))
        self.assertEqual(package['indices']['^GDAXI']['id'], 'dax')
        self.assertEqual(package['indices']['^GDAXI']['change_pct'], -1.27)
        self.assertEqual(package['rates']['id'], 'us-10y')
        self.assertEqual(package['rates']['change_bp'], 6.0)
        self.assertEqual(package['fx']['EURUSD=X']['id'], 'eur-usd')
        self.assertEqual(package['fx']['JPY=X']['fx_cut'], 'ny_1600')
        self.assertEqual(package['contracts']['BZ']['symbol'], 'BZG27.NYM')
        self.assertEqual(package['contracts']['ES']['id'], 'es')
        mn.verify_package(package)

    def test_required_data_is_strict_never_skipped(self):
        cases = [
            ('index', lambda e: e['session'].pop('^GDAXI'), '\\^GDAXI'),
            ('vix', lambda e: e['session'].pop('^VIX'), '\\^VIX'),
            ('rates', lambda e: e['rates']['close'].pop('10Y'), '10Y'),
            ('fx', lambda e: e['session'].pop('JPY=X'), 'JPY=X'),
            ('contract', lambda e: e['contracts'].pop('SI'), 'contracts.SI'),
            ('contract session', lambda e: e['session'].pop('BZ'), 'contracts.BZ'),
            ('source', lambda e: e['session']['^GSPC'].pop('source'), 'source'),
            ('status', lambda e: e.update(status='draft'), 'not verified'),
            ('venue dated', lambda e: e.update(venue_dated=False), 'venue-dated'),
            ('fx cut', lambda e: e['session']['JPY=X'].pop('fx_cut'), 'fx_cut'),
        ]
        for name, mutate, pattern in cases:
            with self.subTest(name=name):
                broken = evidence()
                mutate(broken)
                with self.assertRaisesRegex(ValueError, pattern):
                    mn.build(broken)

    def test_dates_and_holiday_venue_dates(self):
        broken = evidence()
        broken['session']['^GSPC']['date'] = '2026-12-15'
        with self.assertRaisesRegex(ValueError, 'US session date'):
            mn.build(broken)
        broken = evidence()
        broken['session']['^FTSE']['date'] = '2026-12-15'
        broken['session']['^GDAXI']['date'] = '2026-12-15'
        broken['session']['^FCHI']['date'] = '2026-12-15'
        broken['session']['^STOXX50E']['date'] = '2026-12-15'
        # Venue-dated holiday editions may cover EU at eu_day while NYSE is earlier.
        broken.update(session_day='2026-11-25', issue_day='2026-11-27',
                      collected_at='2026-11-27T08:40:06+02:00', eu_day='2026-11-26')
        for symbol in mn.INDEX_IDS:
            broken['session'][symbol]['date'] = ('2026-11-25' if symbol in mn.US_INDICES
                                                 else '2026-11-26')
            broken['session'][symbol]['prev_date'] = '2026-11-24'
        broken['session']['EURUSD=X']['date'] = '2026-11-26'
        broken['session']['EURUSD=X']['prev_date'] = '2026-11-25'
        broken['session']['JPY=X']['date'] = '2026-11-26'
        broken['session']['JPY=X']['prev_date'] = '2026-11-25'
        for root in ('BZ', 'CL', 'GC', 'SI'):
            broken['session'][root]['date'] = '2026-11-25'
            broken['session'][root]['prev_date'] = '2026-11-24'
        broken['rates'].update(date='2026-11-25', prev_date='2026-11-24', session_date='2026-11-25')
        # Contracts were valid on that issue day; keep last_trade after the session.
        package = mn.build(broken)
        self.assertEqual(package['eu_day'], '2026-11-26')
        self.assertEqual(package['indices']['^GDAXI']['date'], '2026-11-26')
        self.assertEqual(package['indices']['^GSPC']['date'], '2026-11-25')

    def test_collected_at_must_be_on_issue_day_and_aware(self):
        for value in ('2026-12-16T08:40:06+02:00', '2026-12-17T08:40:06', 'bad'):
            broken = evidence()
            broken['collected_at'] = value
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    mn.build(broken)

    def test_latest_known_rates_keep_true_observation_date(self):
        e = evidence()
        e['rates'].update(date='2026-12-15', prev_date='2026-12-14',
                          close_date='2026-12-15', session_date='2026-12-16',
                          latest_known=True)
        e['rates']['prev_date'] = '2026-12-14'
        package = mn.build(e)
        self.assertEqual(package['rates']['date'], '2026-12-15')
        self.assertEqual(package['rates']['session_date'], '2026-12-16')
        self.assertTrue(package['rates']['latest_known'])
        bad = evidence()
        bad['rates'].update(date='2026-12-16', latest_known=True)
        with self.assertRaisesRegex(ValueError, 'latest_known'):
            mn.build(bad)

    def test_verified_gate_rejects_tampering_and_old_schema(self):
        package = mn.build(evidence())
        mutations = [
            lambda p: p['indices']['^GSPC'].update(change_pct=9.99),
            lambda p: p['indices']['^GSPC'].update(close=9999.0),
            lambda p: p['indices']['^GSPC'].pop('source'),
            lambda p: p['indices'].pop('^VIX'),
            lambda p: p['indices']['^GSPC'].update(id='sp-500'),
            lambda p: p['verification'].update(status='partial'),
            lambda p: p['verification']['checks'].pop(),
            lambda p: p['rates'].update(change_bp=99.0),
            lambda p: p['rates'].update(id='ten-year'),
            lambda p: p['fx']['JPY=X'].update(change_pct=9.99),
            lambda p: p['contracts']['SI'].update(symbol='SIK27.CMX'),
            lambda p: p.update(schema=1),
            lambda p: p.update(available_at='2026-12-17T08:41:00+02:00'),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                tampered = copy.deepcopy(package)
                mutate(tampered)
                with self.assertRaises(ValueError):
                    mn.verify_package(tampered)
                with tempfile.TemporaryDirectory() as temp:
                    path = Path(temp) / 'pkg.json'
                    with self.assertRaises(ValueError):
                        mn.write_package(tampered, path)
                    self.assertFalse(path.exists())

    def test_roundtrip_and_load_gate(self):
        package = mn.build(evidence())
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'morning-numbers-2026-12-17.json'
            mn.write_package(package, path)
            self.assertEqual(mn.load_package(path)['issue_day'], ISSUE)
            tampered = json.loads(path.read_text(encoding='utf-8'))
            tampered['indices']['^GSPC']['close'] = 1.0
            path.write_text(json.dumps(tampered), encoding='utf-8')
            with self.assertRaises(ValueError):
                mn.load_package(path)

    def test_availability_gate_blocks_0840_package_for_0630_consumer(self):
        package = mn.build(evidence())  # collected 08:40 Athens
        with self.assertRaisesRegex(ValueError, 'after the consumer cutoff'):
            mn.verify_for_consumer(package, issue_day=ISSUE,
                                   before='2026-12-17T06:30:00+02:00')
        self.assertEqual(
            mn.verify_for_consumer(package, issue_day=ISSUE,
                                   before='2026-12-17T09:00:00+02:00')['issue_day'], ISSUE)
        with self.assertRaisesRegex(ValueError, 'issue_day'):
            mn.verify_for_consumer(package, issue_day='2026-12-18',
                                   before='2026-12-18T09:00:00+02:00')

    def test_payload_tiles_use_stable_ids_not_labels(self):
        package = mn.build(evidence())
        payload_obj = payload()
        self.assertEqual(mn.verify_payload(payload_obj, package), [])
        # Relabel every tile; stable identity and values still pass.
        for index, tile in enumerate(payload_obj['tiles']):
            tile['label'] = f'μετονομασμένη ετικέτα {index}'
        self.assertEqual(mn.verify_payload(payload_obj, package), [])
        # A tampered hero, tile value, or change is named.
        broken = payload()
        broken['hero']['day'] = '+1,37%'
        broken['tiles'][0]['value'] = '23.448,51'
        broken['tiles'][4]['change'] = '+9 μ.β.'
        problems = mn.verify_payload(broken, package)
        self.assertEqual(len(problems), 3)
        self.assertTrue(any('hero' in p for p in problems))
        self.assertTrue(any('nasdaq-composite' in p for p in problems))
        self.assertTrue(any('us-10y' in p for p in problems))

    def test_every_required_tile_is_checked_even_when_absent(self):
        package = mn.build(evidence())
        for sid in mn.TILE_TARGETS:
            broken = payload()
            broken['tiles'] = [t for t in broken['tiles'] if t.get('id') != sid]
            with self.subTest(sid=sid):
                problems = mn.verify_payload(broken, package)
                self.assertTrue(any(sid in p and 'missing' in p for p in problems), problems)
        broken = payload()
        broken['hero'] = {}
        self.assertTrue(any(p.startswith('hero') for p in mn.verify_payload(broken, package)))

    def test_payload_without_ids_uses_canonical_legacy_order_or_explicit_binding(self):
        package = mn.build(evidence())
        legacy = payload()
        for tile in legacy['tiles']:
            tile.pop('id')
        # Legacy archived payloads without IDs use the canonical make_daily roster order.
        self.assertEqual(mn.verify_payload(legacy, package), [])
        mapping = {'nasdaq-composite': 0, 'dow-jones': 1, 'euro-stoxx-50': 2,
                   'vix': 3, 'us-10y': 4}
        self.assertEqual(mn.verify_payload(legacy, package, tile_ids=mapping), [])
        # Once any stable ID exists, unmatched required tiles are not position-guessed.
        partial = payload()
        partial['tiles'][0].pop('id')
        self.assertTrue(any('missing' in p for p in mn.verify_payload(partial, package)))
        legacy['tiles'][1]['label'] = legacy['tiles'][0]['label']
        self.assertEqual(mn.verify_payload(legacy, package, tile_ids=mapping), [])
        ambiguous = {'nasdaq-composite': legacy['tiles'][0]['label'],
                     'dow-jones': legacy['tiles'][0]['label'],
                     'euro-stoxx-50': 2, 'vix': 3, 'us-10y': 4}
        self.assertTrue(any('ambiguous' in p for p in
                            mn.verify_payload(legacy, package, tile_ids=ambiguous)))

    def test_payload_fails_closed_on_unverified_package(self):
        package = mn.build(evidence())
        package['verification']['status'] = 'partial'
        with self.assertRaises(ValueError):
            mn.verify_payload(payload(), package)

    def test_stable_hero_id_and_negative_zero_change_are_checked(self):
        package = mn.build(evidence())
        broken = payload()
        broken['hero']['id'] = 'sp_500'
        self.assertTrue(any('hero: stable id' in p for p in mn.verify_payload(broken, package)))
        missing = payload()
        missing['hero'].pop('id')
        self.assertTrue(any('hero: missing stable id' in p for p in mn.verify_payload(missing, package)))
        # Tiny negative move rendered as −0,00% matches numeric zero, but 0,01% does not.
        zero = evidence()
        zero['session']['^GSPC'].update(prev=6974.08)  # close unchanged -> 0.00%
        zero['session']['^IXIC'].update(prev=zero['session']['^IXIC']['close'])
        zero_pkg = mn.build(zero)
        zero_payload = payload()
        zero_payload['hero']['day'] = '−0,00%'
        zero_payload['tiles'][0]['change'] = '+0,00%'
        self.assertEqual(mn.verify_payload(zero_payload, zero_pkg), [])
        zero_payload['tiles'][0]['change'] = '+0,01%'
        self.assertEqual(len(mn.verify_payload(zero_payload, zero_pkg)), 1)

    def test_cli_build_verify_and_check_payload(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ev = root / 'evidence.json'
            pkg = root / 'package.json'
            pay = root / 'payload.json'
            ev.write_text(json.dumps(evidence()), encoding='utf-8')
            pay.write_text(json.dumps(payload()), encoding='utf-8')
            self.assertEqual(mn.main(['--evidence', str(ev), '--out', str(pkg)]), 0)
            self.assertTrue(pkg.is_file())
            self.assertEqual(mn.main(['--verify', str(pkg)]), 0)
            self.assertEqual(mn.main(['--verify', str(pkg), '--check-payload', str(pay),
                                      '--before', '2026-12-17T09:00:00+02:00']), 0)
            self.assertEqual(mn.main(['--verify', str(pkg), '--before',
                                      '2026-12-17T06:30:00+02:00']), 2)
            broken = payload()
            broken['tiles'][4]['value'] = '4,99%'
            pay.write_text(json.dumps(broken), encoding='utf-8')
            self.assertEqual(mn.main(['--verify', str(pkg), '--check-payload', str(pay)]), 2)


class ProductionEvidenceTests(unittest.TestCase):
    """Real reviewed evidence and payload, when the private archive is available locally."""

    ROOT = Path('/home/hermes/projects/international-markets-release-review/work/'
                'edition-attempts/review-8nrb0ar1/inputs/2026-12-17')
    DEC23 = Path('/home/hermes/projects/international-markets-numbers-package/work/'
                 'edition-attempts/review-y6lrj7h7/inputs/2026-12-23')

    def test_17_12_evidence_verifies(self):
        evidence_path = self.ROOT / 'market-evidence-2026-12-17.json'
        if not evidence_path.is_file():
            self.skipTest('local review evidence unavailable')
        package = mn.build(json.loads(evidence_path.read_text(encoding='utf-8')))
        mn.verify_package(package)
        self.assertEqual(package['indices']['^GDAXI']['close'], 24823.369140625)
        self.assertEqual(package['indices']['^GDAXI']['change_pct'], -1.27)
        self.assertEqual(package['rates']['ten_y'], 4.90)
        self.assertEqual(package['fx']['JPY=X']['fx_cut'], 'ny_1600')
        payload_path = self.ROOT / 'daily-2026-12-17.json'
        if payload_path.is_file():
            payload_obj = json.loads(payload_path.read_text(encoding='utf-8'))
            bindings = {sid: i for i, sid in enumerate(mn.TILE_TARGETS)}
            # The archived payload predates stable tile IDs; bind explicitly by position
            # only for this compatibility fixture (layout order is not an identity claim).
            if all('id' not in tile for tile in payload_obj['tiles']):
                self.assertEqual(mn.verify_payload(payload_obj, package, tile_ids=bindings), [])

    def test_23_12_real_evidence_and_archived_payload_plus_fresh_ids(self):
        evidence_path = self.DEC23 / 'market-evidence-2026-12-23.json'
        if not evidence_path.is_file():
            self.skipTest('local 23/12 archive unavailable')
        import make_daily as daily
        evidence = json.loads(evidence_path.read_text(encoding='utf-8'))
        package = mn.build(evidence)
        mn.verify_package(package)
        self.assertEqual(package['indices']['^GSPC']['close'], 7318.06982421875)
        self.assertEqual(package['indices']['^GSPC']['change_pct'], -0.42)
        self.assertEqual(package['indices']['^STOXX50E']['date'], '2026-12-22')
        self.assertEqual(package['contracts']['CL']['symbol'], 'CLG27.NYM')

        # Actual archived payload (pre-stable-ID) checks with an explicit legacy binding.
        archived = json.loads((self.DEC23 / 'daily-2026-12-23.json').read_text(encoding='utf-8'))
        self.assertTrue(all('id' not in tile for tile in archived['tiles']))
        legacy = {sid: i for i, sid in enumerate(mn.TILE_TARGETS)}
        self.assertEqual(mn.verify_payload(archived, package, tile_ids=legacy), [])

        # Fresh payload from the same real evidence carries stable hero/tile IDs and
        # verifies with no label or position binding.
        fresh = daily.build_payload(evidence, {})
        self.assertEqual(fresh['hero']['id'], mn.HERO_ID)
        self.assertEqual([tile['id'] for tile in fresh['tiles']], list(daily.TILE_IDS))
        self.assertEqual(mn.verify_payload(fresh, package), [])
        daily.validate_market_data(fresh, evidence)


if __name__ == '__main__':
    unittest.main()
