"""Early prices: verified closes strictly before 06:30 Athens, never a late capture."""
import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import early_prices as ep  # noqa: E402
import morning_numbers as mn  # noqa: E402
import test_daily_morning_numbers as fx  # noqa: E402

REAL_23 = Path('/home/hermes/projects/international-markets-numbers-package/work/'
               'edition-attempts/review-y6lrj7h7/inputs/2026-12-23')
REAL_23_SNAPSHOT = Path('/home/hermes/projects/international-markets-release-review/'
                        'outputs/market-data/2026-12-23/084006-350023.json')
REAL_03_EARLY = Path('/home/hermes/projects/international-markets-release-review/'
                     'outputs/market-data/2026-12-03/013118-729975.json')


def synthetic_package():
    evidence = copy.deepcopy(fx.evidence())
    evidence['collected_at'] = '2026-12-17T05:00:00+02:00'
    snap = {'schema': 1, 'role': 'local_market_input_only', 'status': 'ok',
            'started_at': '2026-12-17T05:00:00+02:00',
            'finished_at': '2026-12-17T05:00:05+02:00'}
    with patch('make_daily.venue_evidence', return_value=evidence):
        package = ep.build_from_snapshot(snap, '2026-12-17',
                                         {'BZ': {'symbol': 'BZG27.NYM', 'last_trade': '2026-12-30'}},
                                         snapshot_sha256='a' * 64, snapshot_name='snap.json')
    return package, evidence, snap


class EarlyPricesTests(unittest.TestCase):
    def test_verified_pre_cutoff_snapshot_builds_available_package(self):
        package, evidence, snap = synthetic_package()
        ep.verify_early_package(package, '2026-12-17')
        self.assertEqual(package['early_prices']['status'], 'verified')
        self.assertEqual(package['early_prices']['source'], 'market_data_snapshot')
        self.assertEqual(package['early_prices']['cutoff_athens'],
                         '2026-12-17T06:30:00+02:00')
        self.assertEqual(package['available_at'], '2026-12-17T03:00:00+00:00')
        # The consumer availability gate accepts it strictly before 06:30.
        self.assertIs(
            mn.verify_for_consumer(package, issue_day='2026-12-17',
                                   before='2026-12-17T06:30:00+02:00'), package)
        with tempfile.TemporaryDirectory() as temp:
            out = ep.write_early_package(package, Path(temp) / 'early.json', '2026-12-17')
            self.assertEqual(ep.load_early_prices(out, '2026-12-17')['early_prices']['status'],
                             'verified')
            with self.assertRaisesRegex(ep.EarlyPricesError, 'protected'):
                ep.write_early_package(package, Path.home() / 'projects' / 'morning-briefing' /
                                       'early-prices.json', '2026-12-17')

    def test_pre_cutoff_evidence_path_also_verified(self):
        evidence = copy.deepcopy(fx.evidence())
        evidence['collected_at'] = '2026-12-17T05:59:59+02:00'
        package = ep.build_from_evidence(evidence, '2026-12-17')
        self.assertEqual(package['early_prices']['source'], 'market_evidence')
        ep.verify_early_package(package, '2026-12-17')

    def test_cutoff_is_strict_and_uses_timestamps_not_filenames(self):
        evidence = copy.deepcopy(fx.evidence())
        for stamp, message in [
            ('2026-12-17T06:30:00+02:00', 'not early'),
            ('2026-12-17T06:30:01+02:00', 'not early'),
            ('2026-12-16T23:00:00+02:00', 'not on issue day'),  # wrong issue day
            ('2026-12-17T05:00:00', 'no timezone'),
        ]:
            with self.subTest(stamp=stamp):
                evidence['collected_at'] = stamp
                with self.assertRaisesRegex(ep.EarlyPricesError, message):
                    ep.build_from_evidence(evidence, '2026-12-17')
        # Snapshot finished after the cutoff is refused even if started before it.
        snap = {'schema': 1, 'role': 'local_market_input_only',
                'started_at': '2026-12-17T05:59:00+02:00',
                'finished_at': '2026-12-17T06:30:00+02:00'}
        with self.assertRaisesRegex(ep.EarlyPricesError, 'finished_at.*not early'):
            ep.build_from_snapshot(snap, '2026-12-17', {})

    def test_verified_package_cannot_be_tampered_into_late_or_unverified(self):
        package, _, _ = synthetic_package()
        mutations = [
            lambda p: p['early_prices'].update(status='partial'),
            lambda p: p['early_prices'].update(acquired_at='2026-12-17T06:30:00+02:00'),
            lambda p: p['early_prices'].update(finished_at='2026-12-17T06:31:00+02:00'),
            lambda p: p['early_prices'].update(source='other'),
            lambda p: p['early_prices'].update(snapshot_sha256='bad'),
            lambda p: p['early_prices'].update(issue_day='2026-12-18'),
            lambda p: p.pop('early_prices'),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                broken = copy.deepcopy(package)
                mutate(broken)
                with self.assertRaises(ep.EarlyPricesError):
                    ep.verify_early_package(broken, '2026-12-17')

    def test_real_archived_23_dec_captures_and_evidence_are_never_early(self):
        if not (REAL_23 / 'market-evidence-2026-12-23.json').is_file() or \
                not REAL_23_SNAPSHOT.is_file():
            self.skipTest('local 23/12 archive unavailable')
        evidence = json.loads((REAL_23 / 'market-evidence-2026-12-23.json').read_text())
        with self.assertRaisesRegex(ep.EarlyPricesError, 'not early.*06:30'):
            ep.build_from_evidence(evidence, '2026-12-23')
        snapshot = json.loads(REAL_23_SNAPSHOT.read_text())
        with self.assertRaisesRegex(ep.EarlyPricesError, 'not early.*06:30'):
            ep.build_from_snapshot(snapshot, '2026-12-23', {})
        # CLI refuses offline and never writes a package for the 08:40 capture.
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'early.json'
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = ep.main(['--snapshot', str(REAL_23_SNAPSHOT), '--date', '2026-12-23',
                                '--out', str(out)])
            self.assertEqual(code, 1)
            record = json.loads(buf.getvalue())
            self.assertEqual(record['status'], 'held')
            self.assertIn('not early', record['reason'])
            self.assertFalse(out.exists())

    def test_real_archived_03_dec_0131_is_before_cutoff_but_incomplete(self):
        if not REAL_03_EARLY.is_file():
            self.skipTest('local 03/12 archive unavailable')
        snapshot = json.loads(REAL_03_EARLY.read_text())
        # Timestamp is genuinely pre-06:30; missing ^STOXX50E makes verified prices impossible.
        with self.assertRaisesRegex(ep.EarlyPricesError, 'STOXX50E'):
            ep.build_from_snapshot(snapshot, '2026-12-03',
                                   json.loads((Path(__file__).resolve().parents[1] /
                                               'assets' / 'market-futures.json')
                                              .read_text())['contracts'])
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'early.json'
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = ep.main(['--snapshot', str(REAL_03_EARLY), '--date', '2026-12-03',
                                '--out', str(out)])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(buf.getvalue())['status'], 'held')
            self.assertFalse(out.exists())
        # The capture was before the cutoff, not late: prove the gate itself passed.
        self.assertEqual(ep.require_before_cutoff(snapshot['started_at'], '2026-12-03',
                                                  'snapshot.started_at').hour, 1)

    def test_cli_offline_roundtrip_on_synthetic_pre_cutoff_evidence(self):
        evidence = copy.deepcopy(fx.evidence())
        evidence['collected_at'] = '2026-12-17T05:00:00+02:00'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ev = root / 'evidence.json'
            out = root / 'early-prices.json'
            ev.write_text(json.dumps(evidence), encoding='utf-8')
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = ep.main(['--evidence', str(ev), '--date', '2026-12-17',
                                '--out', str(out)])
            self.assertEqual(code, 0)
            summary = json.loads(buf.getvalue())
            self.assertEqual(summary['status'], 'verified')
            loaded = ep.load_early_prices(out, '2026-12-17')
            self.assertEqual(loaded['early_prices']['source'], 'market_evidence')


if __name__ == '__main__':
    unittest.main()
