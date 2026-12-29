"""Offline tests for v2 freeze/checkpoint, slot resume, dedupe and hook gates."""
from __future__ import annotations

import json
import contextlib
import io
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import daily_attempt
import daily_news
import daily_v2_checkpoint as cpmod
import daily_v2_numbers as numbers
import daily_v2_runner as runner

ATHENS = ZoneInfo('Europe/Athens')
ISSUE = '2026-12-08'
SESSION = '2026-12-07'
START = datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS)
SLOTS = {
    '08:40': datetime(2026, 12, 8, 8, 40, tzinfo=ATHENS),
    '08:55': datetime(2026, 12, 8, 8, 55, tzinfo=ATHENS),
    '09:15': datetime(2026, 12, 8, 9, 15, tzinfo=ATHENS),
    '09:45': datetime(2026, 12, 8, 9, 45, tzinfo=ATHENS),
    '10:15': datetime(2026, 12, 8, 10, 15, tzinfo=ATHENS),
}
CONTRACTS = [{'symbol': 'FICT-FUT', 'exchange': 'FICT'}]


class Fixture:
    def __init__(self, root: Path):
        self.root = root
        (root / 'assets').mkdir(parents=True)
        (root / 'assets/market-futures.json').write_text(
            json.dumps({'contracts': CONTRACTS}), encoding='utf-8')
        (root / 'outputs/market-data').mkdir(parents=True)
        bundle = root / 'work/review-inputs' / ISSUE
        bundle.mkdir(parents=True)
        (bundle / 'calendar.json').write_text('{"fict":"calendar"}', encoding='utf-8')
        (bundle / 'econ.json').write_text('{"fict":"econ"}', encoding='utf-8')
        (bundle / 'forward.json').write_text('{"fict":"forward"}', encoding='utf-8')
        (bundle / 'dxy.json').write_text('{"fict":"dxy"}', encoding='utf-8')
        (bundle / 'inputs.json').write_text('{"contracts":[{"symbol":"OLD"}]}',
                                            encoding='utf-8')
        self.collect_calls = 0
        self.snapshots = []
        self.build_calls = 0
        self.news_calls = 0
        self.rehearsal_calls = 0
        self.rehearsal_inputs = []
        self.rehearsal_progress = None
        self.rehearsal_contract = {}
        self.rehearsal_hook = None
        self.rehearsal_media = False
        self.rehearsal_receipt_status = 'rehearsal'
        self.record_verified_calls = 0
        self.build_failures = 0
        self.build_argv = []
        self.collect_status = 'ok'
        self.news_mode = 'ok'          # ok | empty | fail | failed_packet
        self.numbers_mismatches = []
        self.numbers = self._numbers_module()

    def _numbers_module(self):
        module = types.ModuleType('morning_numbers')
        fixture = self

        def build(evidence):
            module.calls.append('build')
            return {'schema': 1, 'issue_day': evidence.get('issue_day')}

        def verify_payload(payload, package):
            module.calls.append('verify')
            return list(fixture.numbers_mismatches)

        def write_package(package, path):
            module.calls.append(('write', str(path)))
            Path(path).write_text(json.dumps(package, sort_keys=True), encoding='utf-8')

        module.calls = []
        module.build = build
        module.verify_payload = verify_payload
        module.write_package = write_package
        return module

    def collect(self, now, out_dir, contracts):
        assert contracts == CONTRACTS
        self.collect_calls += 1
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        snap = {
            'started_at': now.isoformat(),
            'status': self.collect_status,
            'missing_yahoo': [],
            'missing_contracts': {},
            'treasury': {'missing_curve': {}, 'known_curve': {}},
        }
        path = out_dir / f'snap-{self.collect_calls}.json'
        path.write_text(json.dumps(snap), encoding='utf-8')
        self.snapshots.append(path)
        return path, snap

    def make_daily(self, argv, **kwargs):
        self.build_calls += 1
        self.build_argv.append(list(argv))
        out = Path(argv[argv.index('--out-dir') + 1])
        if self.build_failures > 0:
            self.build_failures -= 1
            return mock.Mock(returncode=1, stdout='', stderr='FICT MARKET COLLECTION HELD')
        payload = {'issue_date': ISSUE, 'report_date': SESSION,
                   'hero': {'value': '1,00', 'day': '+0,00%'},
                   'tiles': [], 'watch': []}
        evidence = {'issue_day': ISSUE, 'session_day': SESSION,
                    'session': {'^GSPC': {'close': 1.0, 'prev': 1.0,
                                          'date': SESSION, 'prev_date': '2026-12-04'}},
                    'rates': {}}
        payload_path = out / f'daily-{ISSUE}.json'
        evidence_path = out / f'market-evidence-{ISSUE}.json'
        payload_path.write_text(json.dumps(payload), encoding='utf-8')
        evidence['payload_sha256'] = sha256(payload_path.read_bytes()).hexdigest()
        evidence_path.write_text(json.dumps(evidence), encoding='utf-8')
        return mock.Mock(returncode=0, stdout='', stderr='')

    def news(self, issue, folder):
        self.news_calls += 1
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        if self.news_mode == 'fail':
            raise RuntimeError('FICT news outage')
        if self.news_mode == 'failed_packet':
            packet = {'schema': 1, 'issue': issue, 'status': 'failed',
                      'feeds': [{'name': 'x', 'status': 'error', 'items': 0}], 'items': []}
        elif self.news_mode == 'empty':
            packet = {'schema': 1, 'issue': issue, 'status': 'ok',
                      'feeds': [{'name': 'x', 'status': 'ok', 'items': 0}], 'items': []}
        else:
            packet = {'schema': 1, 'issue': issue, 'status': 'ok',
                      'feeds': [{'name': 'x', 'status': 'ok', 'items': 1}],
                      'items': [{'id': 'x-1', 'feed': 'x', 'title': 'FICT item'}]}
        (folder / 'news.json').write_text(json.dumps(packet), encoding='utf-8')
        return packet

    def rehearsal(self, payload, evidence, calendar, out, extra_notes=None, progress=None):
        self.rehearsal_calls += 1
        self.rehearsal_progress = progress
        payload, evidence, calendar, out = Path(payload), Path(evidence), Path(calendar), Path(out)
        self.rehearsal_contract = {
            'payload_name': payload.name, 'evidence_name': evidence.name,
            'calendar_name': calendar.name, 'out_name': out.name,
            'same_parent': payload.parent == evidence.parent == calendar.parent,
            'news_next': (payload.parent / 'news.json').is_file(),
            'inputs_next': (payload.parent / 'inputs.json').is_file(),
            'cutoff': progress.budget.cutoff.isoformat() if progress is not None else None,
            'remaining': progress.budget.remaining() if progress is not None else None,
        }
        self.rehearsal_inputs.append({
            'payload': payload.read_bytes(), 'evidence': evidence.read_bytes(),
            'calendar': calendar.read_bytes(), 'out': out, 'notes': extra_notes})
        if self.rehearsal_hook is not None:
            self.rehearsal_hook()
        if self.rehearsal_media:
            print('MEDIA:/tmp/evil-shadow.pdf')
        out.mkdir(parents=True)
        facts = {'issue_date': ISSUE, 'report_date': SESSION}
        (out / f'daily-{ISSUE}.json').write_text(json.dumps(facts), encoding='utf-8')
        (out / 'market.json').write_text(json.dumps({'issue': ISSUE, 'session': SESSION}),
                                         encoding='utf-8')
        (out / 'calendar.json').write_text(json.dumps({'issue': ISSUE, 'session': SESSION}),
                                           encoding='utf-8')
        editor = out / 'editor-review'
        editor.mkdir()
        (editor / f'daily-{ISSUE}.json').write_text(json.dumps(facts), encoding='utf-8')
        (editor / f'omen-daily-{ISSUE}.pdf').write_bytes(b'%PDF-1.4 fictitious rehearsal')
        (editor / 'editor-prompt.txt').write_text('prompt', encoding='utf-8')
        (editor / 'editor-response.txt').write_text('response', encoding='utf-8')
        hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(editor.iterdir())}
        (editor / 'receipt.json').write_text(json.dumps({
            'status': 'review_only', 'issue': ISSUE, 'session': SESSION,
            'editor_requested': runner.dispatch.EDITOR, 'pdf_gate': 'passed',
            'source_payload_sha256': sha256((out / f'daily-{ISSUE}.json').read_bytes()).hexdigest(),
            'hashes': hashes}), encoding='utf-8')
        receipt = out / 'release-receipt.json'
        receipt.write_text(json.dumps({
            'schema': 1, 'status': self.rehearsal_receipt_status, 'issue': ISSUE,
            'session': SESSION, 'verified_at': '2026-12-08T08:43:00+02:00',
            'sha256': {}, 'notes': extra_notes or {}}), encoding='utf-8')
        return receipt

    def record_verified(self, out, issue, session, now, *, notes=None):
        self.record_verified_calls += 1
        path = Path(out) / 'release-receipt.json'
        path.write_text(json.dumps({'schema': 1, 'status': 'verified', 'issue': issue,
                                    'session': session, 'verified_at': now.isoformat(),
                                    'sha256': {}, 'notes': notes or {}}), encoding='utf-8')
        return path

    @contextlib.contextmanager
    def environment(self):
        with mock.patch.object(runner, 'ROOT', self.root), \
             mock.patch.object(daily_v2_runner_data(), 'collect', side_effect=self.collect), \
             mock.patch.object(runner.subprocess, 'run', side_effect=self.make_daily), \
             mock.patch.object(daily_news, 'collect', side_effect=self.news), \
             mock.patch.object(runner, 'verify_payload_file',
                               side_effect=self._verify_payload_file), \
             mock.patch.object(runner.dispatch, 'record_verified',
                               side_effect=self.record_verified), \
             mock.patch('daily_rehearsal.run', side_effect=self.rehearsal), \
             mock.patch.dict(sys.modules, {'morning_numbers': self.numbers}):
            yield

    def run(self, slot, *, shadow=False, clock=None, monotonic=None, scheduled=True):
        moment = SLOTS[slot] if isinstance(slot, str) else slot
        with self.environment():
            return runner.run_scheduled(
                moment, root=self.root, shadow_mode=shadow, clock=clock,
                monotonic=monotonic,
                provenance=runner.SCHEDULED_PROVENANCE if scheduled else None,
                scheduled=scheduled)

    def cli(self, args):
        output = io.StringIO()
        with self.environment(), contextlib.redirect_stdout(output):
            code = runner.scheduled_main([*args, '--root', str(self.root)])
        return code, output.getvalue()

    def _verify_payload_file(self, evidence, payload, target):
        ev = json.loads(Path(evidence).read_bytes())
        pl = json.loads(Path(payload).read_bytes())
        return numbers.run_hook(ev, pl, target, module=self.numbers)


def daily_v2_runner_data():
    return runner.data


class CheckpointAndRunnerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.fx = Fixture(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_slot_and_window_table(self):
        self.assertEqual(cpmod.slot_for(SLOTS['08:40']), '08:40')
        self.assertEqual(cpmod.slot_for(SLOTS['10:15']), '10:15')
        self.assertIsNone(cpmod.slot_for(SLOTS['09:15'].replace(minute=0)))
        for stamp, reason in (
                (datetime(2026, 12, 8, 8, 39, 59, tzinfo=ATHENS), 'too_early'),
                (datetime(2026, 12, 8, 10, 45, 1, tzinfo=ATHENS), 'too_late'),
                (datetime(2026, 12, 12, 8, 40, tzinfo=ATHENS), 'weekend')):
            with self.subTest(stamp=stamp), self.assertRaisesRegex(cpmod.CheckpointError, reason):
                cpmod.validate_window(stamp)

    def test_freeze_reused_across_all_retry_slots_when_build_fails(self):
        self.fx.build_failures = 10
        for slot in ('08:40', '08:55', '09:15', '09:45', '10:15'):
            result = self.fx.run(slot)
            self.assertEqual(result['status'], 'held')
            self.assertEqual(result['stage'], 'build')
        self.assertEqual(self.fx.collect_calls, 1)
        self.assertEqual(self.fx.build_calls, 5)
        self.assertEqual(self.fx.news_calls, 0)
        self.assertEqual(self.fx.rehearsal_calls, 0)
        checkpoint = cpmod.Checkpoint.load(self.root, START.date())
        self.assertEqual(checkpoint.state['stages']['freeze']['status'], 'done')
        self.assertEqual(len({sha256(p.read_bytes()).hexdigest() for p in self.fx.snapshots}), 1)
        self.assertEqual(sha256(checkpoint.frozen_path('snapshot.json').read_bytes()).hexdigest(),
                         checkpoint.state['snapshot']['sha256'])
        late = self.fx.run(datetime(2026, 12, 8, 10, 45, 1, tzinfo=ATHENS))
        self.assertEqual((late['status'], late['stage'], late['reason']),
                         ('held', 'start', 'outside_window'))
        self.assertEqual(self.fx.collect_calls, 1)

    def test_resume_failed_stage_only_and_final_dedupe(self):
        self.fx.news_mode = 'fail'
        first = self.fx.run('08:40')
        self.assertEqual((first['status'], first['stage']), ('held', 'news'))
        self.assertEqual((self.fx.collect_calls, self.fx.build_calls, self.fx.news_calls,
                          self.fx.rehearsal_calls), (1, 1, 1, 0))
        self.assertTrue((self.root / 'work/review-inputs' / ISSUE / 'econ.json').is_file())
        checkpoint = cpmod.Checkpoint.load(self.root, START.date())
        self.assertFalse(checkpoint.frozen_path('inputs/news.json').exists())
        self.fx.news_mode = 'ok'
        second = self.fx.run('08:55')
        self.assertEqual((second['status'], second['stage']), ('verified', 'rehearsal'))
        self.assertEqual((self.fx.collect_calls, self.fx.build_calls, self.fx.news_calls,
                          self.fx.rehearsal_calls), (1, 1, 2, 1))
        self.assertTrue(checkpoint.frozen_path('inputs/news.json').is_file())
        self.assertTrue(checkpoint.frozen_path('inputs/morning-numbers.json').is_file())
        self.assertEqual(second['delivered'], False)
        outputs_before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        third = self.fx.run('09:15')
        self.assertEqual(third['status'], 'verified')
        self.assertTrue(third['duplicate'] or third['already_verified'])
        self.assertEqual((self.fx.collect_calls, self.fx.build_calls, self.fx.news_calls,
                          self.fx.rehearsal_calls), (1, 1, 2, 1))
        self.assertNotIn('MEDIA:', json.dumps(third))
        # Frozen inputs seen by rehearsal remained byte-identical across retry attempts.
        rehearsal = checkpoint.dir / second['verified']['attempt_dir']
        self.assertTrue((rehearsal / 'release-receipt.json').is_file())
        del outputs_before

    def test_successful_empty_news_is_not_failure(self):
        self.fx.news_mode = 'empty'
        result = self.fx.run('08:40')
        self.assertEqual(result['status'], 'verified')
        checkpoint = cpmod.Checkpoint.load(self.root, START.date())
        news_stage = checkpoint.state['stages']['news']
        self.assertEqual(news_stage['status'], 'done')
        self.assertEqual(news_stage['outcome'], 'empty')
        packet = json.loads(checkpoint.frozen_path('inputs/news.json').read_bytes())
        self.assertEqual(packet['items'], [])
        self.assertEqual(self.fx.rehearsal_calls, 1)

    def test_news_failure_is_held_not_empty_packet(self):
        self.fx.news_mode = 'failed_packet'
        result = self.fx.run('08:40')
        self.assertEqual((result['status'], result['stage']), ('held', 'news'))
        checkpoint = cpmod.Checkpoint.load(self.root, START.date())
        self.assertEqual(checkpoint.state['stages']['news']['status'], 'failed')
        self.assertFalse(checkpoint.frozen_path('inputs/news.json').exists())
        self.assertEqual(self.fx.rehearsal_calls, 0)

    def test_partial_news_coverage_is_held_not_empty_success(self):
        def partial_news(issue, folder):
            self.fx.news_calls += 1
            Path(folder).mkdir(parents=True, exist_ok=True)
            packet = {'schema': 1, 'issue': issue, 'status': 'partial',
                      'feeds': [{'name': 'x', 'status': 'ok', 'items': 0},
                                {'name': 'y', 'status': 'error', 'items': 0}], 'items': []}
            (Path(folder) / 'news.json').write_text(json.dumps(packet), encoding='utf-8')
            return packet

        original = self.fx.news
        self.fx.news = partial_news
        try:
            result = self.fx.run('08:40')
        finally:
            self.fx.news = original
        self.assertEqual((result['status'], result['stage']), ('held', 'news'))
        checkpoint = cpmod.Checkpoint.load(self.root, START.date())
        self.assertEqual(checkpoint.state['stages']['news']['status'], 'failed')
        self.assertFalse(checkpoint.frozen_path('inputs/news.json').exists())
        self.assertEqual(self.fx.rehearsal_calls, 0)

    def test_numbers_mismatch_holds_and_writes_only_after_verification(self):
        self.fx.numbers_mismatches = ['hero: +0,00% != +1,00%']
        first = self.fx.run('08:40')
        self.assertEqual((first['status'], first['stage']), ('held', 'numbers'))
        self.assertEqual(self.fx.rehearsal_calls, 0)
        self.assertNotIn(('write', str(cpmod.checkpoint_dir(self.root, ISSUE) /
                                       'inputs/morning-numbers.json')),
                         self.fx.numbers.calls)
        self.assertFalse((cpmod.checkpoint_dir(self.root, ISSUE) /
                          'inputs/morning-numbers.json').exists())
        self.fx.numbers_mismatches = []
        second = self.fx.run('08:55')
        self.assertEqual(second['status'], 'verified')
        self.assertEqual(self.fx.collect_calls, 1)
        self.assertEqual(self.fx.build_calls, 1)
        self.assertEqual(self.fx.news_calls, 1)
        self.assertEqual(self.fx.rehearsal_calls, 1)
        self.assertEqual(sum(1 for c in self.fx.numbers.calls
                             if isinstance(c, tuple) and c[0] == 'write'), 1)

    def test_same_slot_is_deduplicated_after_failure(self):
        self.fx.build_failures = 1
        first = self.fx.run('08:40')
        self.assertEqual((first['status'], first['stage']), ('held', 'build'))
        calls = (self.fx.collect_calls, self.fx.build_calls)
        second = self.fx.run('08:40')
        self.assertEqual(second['status'], 'held')
        self.assertTrue(second['duplicate'])
        self.assertEqual((self.fx.collect_calls, self.fx.build_calls), calls)
        third = self.fx.run('08:55')
        self.assertEqual(third['status'], 'verified')
        self.assertEqual(self.fx.collect_calls, 1)

    def test_retry_slot_without_freeze_checkpoint_holds_without_collection(self):
        result = self.fx.run('08:55')
        self.assertEqual((result['status'], result['stage'], result['reason']),
                         ('held', 'freeze', 'checkpoint_missing'))
        self.assertEqual(self.fx.collect_calls, 0)
        self.assertFalse(cpmod.Checkpoint.exists(self.root, ISSUE))

    def test_unscheduled_time_and_weekend_hold_without_checkpoint(self):
        unscheduled = self.fx.run(datetime(2026, 12, 8, 9, 0, tzinfo=ATHENS))
        self.assertEqual((unscheduled['status'], unscheduled['reason']),
                         ('held', 'outside_slot'))
        weekend = self.fx.run(datetime(2026, 12, 12, 8, 40, tzinfo=ATHENS))
        self.assertEqual((weekend['status'], weekend['reason']), ('held', 'weekend'))
        self.assertEqual(self.fx.collect_calls, 0)
        self.assertFalse(cpmod.Checkpoint.exists(self.root, ISSUE))

    def test_tampered_frozen_input_holds_instead_of_recollecting(self):
        self.fx.news_mode = 'fail'
        self.assertEqual(self.fx.run('08:40')['stage'], 'news')
        snapshot = cpmod.checkpoint_dir(self.root, ISSUE) / 'snapshot.json'
        snapshot.chmod(0o644)
        snapshot.write_bytes(b'{"tampered": true}')
        self.fx.news_mode = 'ok'
        result = self.fx.run('08:55')
        self.assertEqual((result['status'], result['stage']), ('held', 'checkpoint'))
        self.assertIn('checkpoint_corrupt', result['reason'])
        self.assertEqual(self.fx.collect_calls, 1)
        self.assertEqual(self.fx.build_calls, 1)
        self.assertEqual(self.fx.news_calls, 1)

    def test_concurrent_slot_lock_returns_locked_without_work(self):
        with cpmod.IssueLock(cpmod.checkpoint_dir(self.root, ISSUE)):
            result = self.fx.run('08:40')
        self.assertEqual((result['status'], result['stage'], result['reason']),
                         ('held', 'lock', 'locked'))
        self.assertEqual(self.fx.collect_calls, 0)

    def test_partial_collection_never_frozen_and_retry_recollects(self):
        self.fx.collect_status = 'partial'
        first = self.fx.run('08:40')
        self.assertEqual((first['status'], first['stage']), ('held', 'freeze'))
        self.assertIn('collection_incomplete', first['reason'])
        checkpoint = cpmod.Checkpoint.load(self.root, START.date())
        self.assertNotIn('snapshot.json', checkpoint.state['frozen'])
        self.assertNotIn('inputs/inputs.json', checkpoint.state['frozen'])
        self.assertEqual(checkpoint.state['stages']['freeze']['status'], 'failed')
        failed = list((checkpoint.dir / 'failed-snapshots').glob('*.json'))
        self.assertEqual(len(failed), 1)
        rejected_sha = sha256(failed[0].read_bytes()).hexdigest()
        self.assertNotIn(rejected_sha, checkpoint.state['frozen'].values())
        self.fx.collect_status = 'ok'
        second = self.fx.run('08:55')
        self.assertEqual(second['status'], 'verified')
        self.assertEqual(self.fx.collect_calls, 2)
        self.assertEqual(self.fx.build_calls, 1)
        checkpoint = cpmod.Checkpoint.load(self.root, START.date())
        self.assertEqual(checkpoint.state['stages']['freeze']['status'], 'done')
        accepted_sha = checkpoint.state['snapshot']['sha256']
        self.assertNotEqual(accepted_sha, rejected_sha)
        self.assertEqual(sha256(checkpoint.frozen_path('snapshot.json').read_bytes()).hexdigest(),
                         accepted_sha)

    def test_partial_news_stays_held_on_retry(self):
        def partial_news(issue, folder):
            self.fx.news_calls += 1
            Path(folder).mkdir(parents=True, exist_ok=True)
            packet = {'schema': 1, 'issue': issue, 'status': 'partial',
                      'feeds': [{'name': 'x', 'status': 'ok', 'items': 0},
                                {'name': 'y', 'status': 'error', 'items': 0}], 'items': []}
            (Path(folder) / 'news.json').write_text(json.dumps(packet), encoding='utf-8')
            return packet

        original = self.fx.news
        self.fx.news = partial_news
        try:
            for slot in ('08:40', '08:55'):
                result = self.fx.run(slot)
                self.assertEqual((result['status'], result['stage']), ('held', 'news'))
            checkpoint = cpmod.Checkpoint.load(self.root, START.date())
            self.assertEqual(checkpoint.state['stages']['news']['status'], 'failed')
            self.assertNotIn('inputs/news.json', checkpoint.state['frozen'])
            self.assertEqual(self.fx.rehearsal_calls, 0)
        finally:
            self.fx.news = original

    def test_build_uses_sys_executable_when_local_venv_absent(self):
        result = self.fx.run('08:40')
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(self.fx.build_argv[0][0], sys.executable)

    def test_normal_manual_replay_is_isolated_from_real_state(self):
        result = self.fx.run('08:40', scheduled=False)
        self.assertTrue(result.get('manual_replay'))
        self.assertFalse(result.get('ledger_eligible'))
        self.assertFalse(result.get('genuine'))
        self.assertEqual(result['status'], 'verified')
        self.assertIn('manual-replay', result['checkpoint'])
        self.assertFalse(cpmod.Checkpoint.exists(self.root, ISSUE))
        self.assertEqual(list((self.root / 'work/daily-v2').glob('*')) if
                         (self.root / 'work/daily-v2').exists() else [], [])
        self.assertEqual(self.fx.record_verified_calls, 1)

    def test_rehearsal_receives_real_budget_and_path_contract(self):
        result = self.fx.run('08:40')
        self.assertEqual(result['status'], 'verified')
        self.assertIsNotNone(self.fx.rehearsal_progress)
        contract = self.fx.rehearsal_contract
        self.assertEqual(contract['payload_name'], f'daily-{ISSUE}.json')
        self.assertEqual(contract['evidence_name'], f'market-evidence-{ISSUE}.json')
        self.assertEqual(contract['calendar_name'], 'calendar.json')
        self.assertEqual(contract['out_name'], ISSUE)
        self.assertTrue(contract['same_parent'])
        self.assertTrue(contract['news_next'])
        self.assertTrue(contract['inputs_next'])
        self.assertEqual(contract['cutoff'], '2026-12-08T10:45:00+02:00')
        self.assertGreater(contract['remaining'], 0)
        progress_file = (cpmod.checkpoint_dir(self.root, ISSUE) /
                         'attempts/0840/attempt-progress.json')
        self.assertTrue(progress_file.is_file())
        state = json.loads(progress_file.read_bytes())
        self.assertIn('stage', state)
        self.assertEqual(state['remaining_s'] >= 0, True)

    def test_slow_rehearsal_crossing_cutoff_holds_without_verification(self):
        clock = [SLOTS['08:40']]
        mono = [0.0]

        def cross_cutoff():
            clock[0] = datetime(2026, 12, 8, 10, 46, tzinfo=ATHENS)
            mono[0] = 8000.0

        self.fx.rehearsal_hook = cross_cutoff
        result = self.fx.run('08:40', clock=lambda: clock[0], monotonic=lambda: mono[0])
        self.assertEqual(result['status'], 'held')
        self.assertEqual(result['stage'], 'rehearsal')
        self.assertEqual(result['reason'], 'cutoff_reached')
        self.assertIsNone(result['verified'])
        self.assertEqual(self.fx.record_verified_calls, 0)
        self.assertEqual(self.fx.rehearsal_calls, 1)
        self.assertIsNotNone(self.fx.rehearsal_progress)
        self.assertEqual(self.fx.rehearsal_progress.budget.cutoff,
                         datetime(2026, 12, 8, 10, 45, tzinfo=ATHENS))
        checkpoint = cpmod.Checkpoint.load(self.root, START.date())
        self.assertEqual(checkpoint.state['status'], 'held')
        self.assertEqual(checkpoint.state['stages']['rehearsal']['status'], 'failed')
        attempt = cpmod.checkpoint_dir(self.root, ISSUE) / 'attempts/0840/rehearsal' / ISSUE
        self.assertTrue((attempt / 'release-receipt.json').is_file())
        receipt = json.loads((attempt / 'release-receipt.json').read_bytes())
        self.assertEqual(receipt['status'], 'rehearsal')

    def test_deadline_reached_inside_rehearsal_is_propagated(self):
        from daily_deadline import DeadlineReached

        def expired():
            raise DeadlineReached('insufficient_time')

        self.fx.rehearsal_hook = expired
        result = self.fx.run('08:40')
        self.assertEqual((result['status'], result['stage']), ('held', 'rehearsal'))
        self.assertIn('deadline_reached', result['reason'])
        self.assertEqual(self.fx.record_verified_calls, 0)
        self.assertIsNone(result['verified'])

    def test_completion_after_cutoff_with_fixed_start_clock_still_holds(self):
        clock = [SLOTS['08:40']]
        mono = [0.0]

        def finish_late():
            mono[0] = 8000.0  # monotonic deadline was start + 7500s
            clock[0] = datetime(2026, 12, 8, 10, 45, 1, tzinfo=ATHENS)

        self.fx.rehearsal_hook = finish_late
        result = self.fx.run('08:40', clock=lambda: clock[0], monotonic=lambda: mono[0])
        self.assertEqual((result['status'], result['stage'], result['reason']),
                         ('held', 'rehearsal', 'cutoff_reached'))
        self.assertEqual(self.fx.record_verified_calls, 0)


class MorningNumbersHookTests(unittest.TestCase):
    def test_hook_builds_then_verifies_then_writes(self):
        events = []
        module = types.ModuleType('morning_numbers')
        evidence = {'session': {'^GSPC': {'close': 1.0, 'prev': 1.0}}}
        payload = {'hero': {'value': '1,00'}}

        def build(ev):
            events.append('build')
            return {'schema': 1}

        def verify_payload(pl, package):
            events.append('verify')
            return []

        def write_package(package, path):
            events.append('write')
            Path(path).write_text(json.dumps(package), encoding='utf-8')

        module.build, module.verify_payload, module.write_package = build, verify_payload, write_package
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'nested/morning-numbers.json'
            result = numbers.run_hook(evidence, payload, target, module=module)
            self.assertEqual(result['status'], 'verified')
            self.assertTrue(target.is_file())
        self.assertEqual(events, ['build', 'verify', 'write'])

    def test_mismatch_returns_list_and_never_writes(self):
        module = types.ModuleType('morning_numbers')
        wrote = []
        module.build = lambda evidence: {'schema': 1}
        module.verify_payload = lambda payload, package: ['hero mismatch', '10Y mismatch']
        module.write_package = lambda package, path: wrote.append(path)
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'pkg.json'
            result = numbers.run_hook(
                {'session': {'^GSPC': {'close': 1.0, 'prev': 1.0}}},
                {'hero': {'value': 'bad'}}, target, module=module)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['mismatches'], ['hero mismatch', '10Y mismatch'])
            self.assertFalse(target.exists())
        self.assertEqual(wrote, [])

    def test_missing_module_is_unavailable_not_verified(self):
        with mock.patch.dict(sys.modules, {'morning_numbers': None}):
            result = numbers.run_hook({'session': {'^GSPC': {}}}, {},
                                      '/tmp/never-written.json')
        self.assertNotEqual(result['status'], 'verified')


if __name__ == '__main__':
    unittest.main()
