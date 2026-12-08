import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from zoneinfo import ZoneInfo

import daily_attempt

NOW = datetime(2026, 12, 8, 8, 40, tzinfo=ZoneInfo('Europe/Athens'))
ISSUE = NOW.date()
CONTRACTS = [{'symbol': 'FICT-FUT', 'exchange': 'FICT'}]  # fictitious


def _snap(now, **overrides):
    snap = {
        'started_at': (now - timedelta(minutes=5)).isoformat(),
        'missing_yahoo': [],
        'missing_contracts': [],
        'treasury': {'missing_curve': {}, 'known_curve': {}},
    }
    snap.update(overrides)
    return snap


class StubCollector:
    def __init__(self, overrides=()):
        self.calls = 0
        self.overrides = list(overrides)

    def __call__(self, now, out_dir, contracts):
        assert contracts == CONTRACTS
        self.calls += 1
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        extra = self.overrides.pop(0) if self.overrides else {}
        snap = _snap(now, **extra)
        path = out_dir / f'snap-{self.calls}-{now:%H%M%S%f}.json'
        path.write_text(json.dumps(snap), encoding='utf-8')
        return path, snap


def _prep(root, calendar=True, extras=('econ', 'forward', 'dxy')):
    bundle = root / 'work/review-inputs' / str(ISSUE)
    bundle.mkdir(parents=True)
    if calendar:
        (bundle / 'calendar.json').write_bytes(b'{"fict": "calendar"}')
    (bundle / 'inputs.json').write_text(json.dumps({'contracts': [{'symbol': 'OLD'}]}), encoding='utf-8')
    for name in extras:
        (bundle / f'{name}.json').write_bytes(json.dumps({'fict': name}).encode())
    (bundle / 'news.json').write_bytes(b'{"items": ["FICT-OLD"], "feeds": []}')
    (bundle / f'daily-{ISSUE}.json').write_bytes(b'{"fict": "old-payload"}')
    (bundle / f'market-evidence-{ISSUE}.json').write_bytes(b'{"fict": "old-evidence"}')
    return bundle


class IsolationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'assets').mkdir()
        (self.root / 'assets/market-futures.json').write_text(
            json.dumps({'contracts': CONTRACTS, 'extra': 'FICT'}), encoding='utf-8')
        (self.root / 'outputs/market-data').mkdir(parents=True)
        (self.root / 'work/review-inputs').mkdir(parents=True)
        (self.root / 'work/edition-attempts').mkdir(parents=True)
        self.rehearsals = []
        self.builds = []
        self.news = []
        self.fail_news = False
        self.partial_exit = None

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, collector):
        def fake_run(argv, **kw):
            self.builds.append(argv)
            inputs = Path(argv[argv.index('--inputs') + 1])
            out = Path(argv[argv.index('--out-dir') + 1])
            snapshot = json.loads(Path(argv[argv.index('--collector-snapshot') + 1]).read_bytes())
            payload = out / f'daily-{ISSUE}.json'
            evidence = out / f'market-evidence-{ISSUE}.json'
            if payload.exists() or evidence.exists():
                return mock.Mock(returncode=1, stderr='MARKET COLLECTION HELD: candidate output already exists; use a new directory')
            if self.partial_exit is not None:
                evidence.write_text(json.dumps({'fict': 'partial'}), encoding='utf-8')
                return mock.Mock(returncode=self.partial_exit, stderr='FICT partial', stdout='')
            payload.write_text(json.dumps({'fict': 'payload', 'snap': snapshot['started_at']}), encoding='utf-8')
            evidence.write_text(json.dumps({'fict': 'evidence', 'inputs': str(inputs)}), encoding='utf-8')
            return mock.Mock(returncode=0, stderr='', stdout='')

        def fake_news(issue, folder):
            self.news.append(Path(folder))
            if self.fail_news:
                raise RuntimeError('FICT news down')
            (Path(folder) / 'news.json').write_bytes(b'{"items": ["FICT-NEW"], "feeds": []}')

        def fake_rehearsal(payload, evidence, calendar, out, extra_notes=None):
            snapshot = {p.name: p.read_bytes() for p in Path(payload).parent.iterdir()}
            self.rehearsals.append(dict(payload=Path(payload), evidence=Path(evidence),
                                        calendar=Path(calendar), out=Path(out),
                                        notes=extra_notes, parent=dict(snapshot)))
            assert Path(payload).is_file()
            assert Path(evidence).is_file()
            assert Path(calendar).is_file()

        with (mock.patch.object(daily_attempt, 'ROOT', self.root),
              mock.patch.object(daily_attempt, 'datetime', wraps=datetime) as clock,
              redirect_stdout(io.StringIO()) as output,
              mock.patch.object(daily_attempt.time, 'sleep'),
              mock.patch.object(daily_attempt.data, 'collect', collector),
              mock.patch.object(daily_attempt.dispatch, '_curve_only_treasury'),
              mock.patch('subprocess.run', fake_run),
              mock.patch('daily_news.collect', fake_news),
              mock.patch('daily_rehearsal.run', fake_rehearsal)):
            clock.now.return_value = NOW
            self.assertEqual(daily_attempt.main(), 0)
            self.assertNotIn('MEDIA:', output.getvalue())
            return output.getvalue()

    def test_populated_prep_duplicate_runs(self):
        prep = _prep(self.root)
        before = {p.name: p.read_bytes() for p in prep.iterdir()}
        collector = StubCollector()
        self._run(collector)
        self._run(collector)
        self.assertEqual(len(self.rehearsals), 2)
        first, second = self.rehearsals
        self.assertNotEqual(first['out'], second['out'])
        self.assertEqual(first['out'].name, str(ISSUE))
        self.assertFalse(first['out'].is_relative_to(prep))
        self.assertFalse(first['out'].exists())
        self.assertNotEqual(first['payload'], second['payload'])
        self.assertEqual(first['parent']['news.json'], b'{"items": ["FICT-NEW"], "feeds": []}')
        self.assertEqual(first['calendar'].parent, first['payload'].parent)
        for name in ('calendar.json', 'econ.json', 'forward.json', 'dxy.json'):
            self.assertEqual(first['parent'][name], before[name])
        for args, rehearsal in zip(self.builds, self.rehearsals, strict=True):
            snapshot = Path(args[args.index('--collector-snapshot') + 1])
            self.assertEqual(rehearsal['notes']['snapshot'], snapshot.name)
            self.assertEqual(rehearsal['notes']['snapshot_sha256'], sha256(snapshot.read_bytes()).hexdigest())
            self.assertEqual(rehearsal['notes']['snapshot_at'], json.loads(snapshot.read_bytes())['started_at'])
        self.assertNotEqual(first['notes']['snapshot'], second['notes']['snapshot'])
        after = {p.name: p.read_bytes() for p in prep.iterdir()}
        self.assertEqual(before, after)
        payload = json.loads(first['payload'].read_bytes())
        self.assertEqual(payload['fict'], 'payload')
        inputs = json.loads(first['evidence'].read_bytes())['inputs']
        self.assertEqual(json.loads(Path(inputs).read_bytes())['contracts'], CONTRACTS)

    def test_absent_optional_extras(self):
        _prep(self.root, extras=())
        self._run(StubCollector())
        self.assertEqual(len(self.rehearsals), 1)
        parent = self.rehearsals[0]['parent']
        for name in ('econ', 'forward', 'dxy'):
            self.assertNotIn(f'{name}.json', parent)

    def test_missing_calendar_holds(self):
        _prep(self.root, calendar=False)
        self._run(StubCollector())
        self.assertEqual(self.builds, [])
        self.assertEqual(self.rehearsals, [])

    def test_stale_initial_holds(self):
        _prep(self.root)
        self._run(StubCollector([{'started_at': (NOW - timedelta(minutes=45)).isoformat()}]))
        self.assertEqual(self.builds, [])
        self.assertEqual(self.rehearsals, [])

    def test_stale_retry_holds(self):
        _prep(self.root)
        collector = StubCollector([{'missing_yahoo': ['^GSPC']},
                                   {'started_at': (NOW - timedelta(minutes=45)).isoformat()}])
        output = self._run(collector)
        self.assertEqual(collector.calls, 2)
        self.assertEqual(self.builds, [])
        self.assertEqual(self.rehearsals, [])
        self.assertIn('παλιότερο από 20 λεπτά', output)

    def test_successful_retry_builds_from_the_second_snapshot(self):
        _prep(self.root)
        collector = StubCollector([{'missing_yahoo': ['^GSPC']}, {'started_at': NOW.isoformat()}])
        self._run(collector)
        self.assertEqual(collector.calls, 2)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(len(self.rehearsals), 1)
        self.assertEqual(self.rehearsals[0]['notes']['snapshot_at'], NOW.isoformat())
        self.assertEqual(json.loads(self.rehearsals[0]['payload'].read_bytes())['snap'], NOW.isoformat())

    def test_partial_freeze_new_directory_next_attempt(self):
        prep = _prep(self.root)
        before = {p.name: p.read_bytes() for p in prep.iterdir()}
        self.partial_exit = 1
        collector = StubCollector()
        self._run(collector)
        self.assertEqual(self.rehearsals, [])
        first_build = self.builds[0]
        first_folder = Path(first_build[first_build.index('--out-dir') + 1])
        self.partial_exit = None
        self._run(collector)
        self.assertEqual(len(self.rehearsals), 1)
        self.assertNotEqual(first_build[first_build.index('--out-dir') + 1],
                            self.builds[1][self.builds[1].index('--out-dir') + 1])
        self.assertEqual(json.loads((first_folder / f'market-evidence-{ISSUE}.json').read_bytes()),
                         {'fict': 'partial'})
        self.assertFalse((first_folder / f'daily-{ISSUE}.json').exists())
        self.assertEqual(before, {p.name: p.read_bytes() for p in prep.iterdir()})

    def test_success_exit_without_both_files_holds(self):
        _prep(self.root)
        self.partial_exit = 0
        output = self._run(StubCollector())
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(self.rehearsals, [])
        self.assertEqual(self.news, [])
        self.assertIn('δεν χτίστηκε πλήρως', output)

    def test_failed_news_not_reusing_prep(self):
        prep = _prep(self.root)
        before = (prep / 'news.json').read_bytes()
        self.fail_news = True
        self._run(StubCollector())
        self.assertEqual(len(self.rehearsals), 1)
        fresh = self.rehearsals[0]['payload'].parent
        self.assertFalse((fresh / 'news.json').exists())
        self.assertEqual((prep / 'news.json').read_bytes(), before)
        self.assertEqual(self.news[0].name, str(ISSUE))


if __name__ == '__main__':
    unittest.main()
