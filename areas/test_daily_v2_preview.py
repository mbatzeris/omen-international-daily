"""Offline tests for the private Telegram v2 preview wrapper and launcher."""
from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import daily_dispatch as dispatch
import daily_v2_checkpoint as checkpoint
import daily_v2_preview_wrapper as preview
import daily_v2_shadow as shadow

ATHENS = ZoneInfo('Europe/Athens')
ISSUE = '2026-12-08'
SESSION = '2026-12-07'
MOMENT = datetime(2026, 12, 8, 8, 45, tzinfo=ATHENS)
TEN_DAYS = ('2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11',
            '2026-12-14', '2026-12-15', '2026-12-16', '2026-12-17', '2026-12-18')
ARCHIVED_REHEARSAL = Path(
    '/home/hermes/projects/international-markets-release-review/'
    'outputs/2026-12-10/late-authorized-0939')


def build_attempt(root: Path, issue: str, session: str, moment: datetime,
                  pdf: bytes = b'%PDF-1.4\npreview fixture\n') -> tuple[Path, str]:
    cp_dir = checkpoint.checkpoint_dir(shadow.shadow_state_root(root), issue)
    attempt = cp_dir / 'attempts' / '0840' / 'rehearsal' / issue
    (attempt / 'editor-review').mkdir(parents=True)
    fact = {'issue_date': issue, 'report_date': session}
    (attempt / f'daily-{issue}.json').write_text(json.dumps(fact), encoding='utf-8')
    (attempt / 'market.json').write_text(
        json.dumps({'issue': issue, 'session': session}), encoding='utf-8')
    (attempt / 'calendar.json').write_text(
        json.dumps({'issue': issue, 'session': session}), encoding='utf-8')
    editor = attempt / 'editor-review'
    (editor / f'daily-{issue}.json').write_text(json.dumps(fact), encoding='utf-8')
    (editor / f'omen-daily-{issue}.pdf').write_bytes(pdf)
    (editor / 'editor-prompt.txt').write_text('prompt', encoding='utf-8')
    (editor / 'editor-response.txt').write_text('response', encoding='utf-8')
    editor_hashes = {p.name: sha256(p.read_bytes()).hexdigest()
                     for p in sorted(editor.iterdir()) if p.is_file()}
    (editor / 'receipt.json').write_text(json.dumps({
        'status': 'review_only', 'issue': issue, 'session': session,
        'editor_requested': dispatch.EDITOR, 'pdf_gate': 'passed',
        'source_payload_sha256': sha256((attempt / f'daily-{issue}.json').read_bytes()).hexdigest(),
        'hashes': editor_hashes,
    }), encoding='utf-8')
    hashes = dispatch._snapshot(attempt, issue, session, live=False)
    receipt = attempt / 'release-receipt.json'
    receipt.write_text(json.dumps({
        'schema': 1, 'status': 'rehearsal', 'issue': issue, 'session': session,
        'verified_at': moment.isoformat(), 'sha256': hashes,
    }), encoding='utf-8')
    return attempt, sha256(receipt.read_bytes()).hexdigest()


def genuine_record(issue: str, session: str = SESSION, *, receipt_sha256: str | None = None,
                   attempt_dir: str | None = None, slot: str = '08:40',
                   calendar_sha256: str | None = None) -> dict:
    started = datetime.fromisoformat(f'{issue}T{slot}:00').replace(tzinfo=ATHENS)
    completed = started + timedelta(minutes=3)
    return {
        'schema': shadow.SHADOW_SCHEMA,
        'issue': issue,
        'eligible': True,
        'provenance': 'scheduled_shadow',
        'manual_replay': False,
        'slot': slot,
        'started_at': started.isoformat(),
        'completed_at': completed.isoformat(),
        'recorded_at': completed.isoformat(),
        'status': checkpoint.STATUS_VERIFIED,
        'genuine': True,
        'false_pass': False,
        'sealed_live': False,
        'delivered': False,
        'media_emitted': False,
        'symlinks': [],
        'checks': {key: True for key in shadow.REQUIRED_CHECKS},
        'inputs_manifest_sha256': 'a' * 64,
        'input_hashes': {'inputs/calendar.json': calendar_sha256 or 'c' * 64},
        'calendar_sha256': calendar_sha256 or 'c' * 64,
        'receipt_sha256': receipt_sha256 or 'b' * 64,
        'attempt_dir': attempt_dir or f'attempts/0840/rehearsal/{issue}',
        'session': session,
        'reason': None,
    }


def verified_result(issue: str, attempt_dir: str | None = None) -> dict:
    result = {'status': 'verified', 'issue': issue, 'slot': '08:40', 'no_send': True,
              'manual_replay': False, 'genuine': True, 'ledger_eligible': True}
    if attempt_dir:
        result['verified'] = {'attempt_dir': attempt_dir}
    return result


class PreviewWrapperTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        # Keep tests deterministic across calendar-policy revisions.
        calendar_patch = mock.patch(
            'daily_calendar.international_issue_day',
            side_effect=lambda day: isinstance(day, date) and day.weekday() < 5,
            create=True)
        calendar_patch.start()
        self.addCleanup(calendar_patch.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def _install(self, issue: str = ISSUE, session: str = SESSION,
                 moment: datetime = MOMENT) -> tuple[Path, dict]:
        attempt, receipt_sha = build_attempt(self.root, issue, session, moment)
        calendar_sha = sha256((attempt / 'calendar.json').read_bytes()).hexdigest()
        record = genuine_record(
            issue, session, receipt_sha256=receipt_sha,
            attempt_dir=attempt.relative_to(
                checkpoint.checkpoint_dir(shadow.shadow_state_root(self.root), issue)).as_posix(),
            calendar_sha256=calendar_sha)
        shadow.append_genuine(self.root, record)
        return attempt, record

    def test_emits_exactly_once_after_verifying_genuine_shadow(self):
        attempt, record = self._install()
        calls = []

        def runner(**kwargs):
            calls.append(kwargs)
            return verified_result(ISSUE, record['attempt_dir'])

        result = preview.run_preview(root=self.root, shadow_runner=runner,
                                     clock=lambda: MOMENT)
        destination = preview.preview_pdf_path(self.root, ISSUE).resolve()
        self.assertTrue(result['emitted'])
        self.assertEqual(result['lines'], [
            'OMEN V2 · Δοκιμαστική έκδοση · 08/12',
            f'MEDIA:{destination}',
        ])
        self.assertEqual(destination.read_bytes(),
                         (attempt / 'editor-review' / f'omen-daily-{ISSUE}.pdf').read_bytes())
        self.assertTrue(result['pdf'].startswith(str(self.root.resolve())))
        pdf_sha = sha256((attempt / 'editor-review' /
                          f'omen-daily-{ISSUE}.pdf').read_bytes()).hexdigest()
        self.assertEqual(result['pdf_sha256'], pdf_sha)
        self.assertTrue(preview.marker_path(self.root, ISSUE).is_file())
        self.assertTrue(Path(result['diagnostics']).is_file())
        self.assertEqual(Path(result['diagnostics']).stat().st_mode & 0o777, 0o600)
        self.assertEqual(calls[0]['now'], None)
        self.assertTrue(calls[0]['scheduled'])
        self.assertTrue(calls[0]['shadow_mode'])
        self.assertEqual(calls[0]['v2_root'], self.root)
        # Retry in a later slot on the same day must not re-emit or recopy.
        before = destination.read_bytes()
        again = preview.run_preview(root=self.root, shadow_runner=runner,
                                    clock=lambda: MOMENT.replace(hour=9, minute=15))
        self.assertFalse(again['emitted'])
        self.assertEqual(again['reason'], 'already_emitted')
        self.assertEqual(destination.read_bytes(), before)

    def test_main_stdout_is_only_caption_and_media_when_emitted(self):
        result = {'emitted': True, 'pdf': '/abs/outputs/2026-12-08/v2-preview/x.pdf',
                  'lines': ['OMEN V2 · Δοκιμαστική έκδοση · 08/12',
                            'MEDIA:/abs/outputs/2026-12-08/v2-preview/x.pdf']}
        out = io.StringIO()
        with mock.patch.object(preview, 'run_preview', return_value=result), \
                contextlib.redirect_stdout(out):
            code = preview.main()
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(),
                         'OMEN V2 · Δοκιμαστική έκδοση · 08/12\n'
                         'MEDIA:/abs/outputs/2026-12-08/v2-preview/x.pdf\n')
        out = io.StringIO()
        with mock.patch.object(preview, 'run_preview',
                               return_value={'emitted': False, 'reason': 'held'}), \
                contextlib.redirect_stdout(out):
            code = preview.main()
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), '')

    def test_held_shadow_or_missing_record_emits_nothing(self):
        result = preview.run_preview(
            root=self.root, shadow_runner=lambda **k: {'status': 'held', 'issue': ISSUE,
                                                       'manual_replay': False},
            clock=lambda: MOMENT)
        self.assertFalse(result['emitted'])
        self.assertEqual(result['reason'], 'shadow_not_verified')
        self.assertFalse(preview.preview_pdf_path(self.root, ISSUE).exists())
        self.assertFalse(list((self.root / 'outputs').rglob('*'))
                         if (self.root / 'outputs').exists() else [])
        # A verified result without a genuine ledger record still emits nothing.
        result = preview.run_preview(root=self.root,
                                     shadow_runner=lambda **k: verified_result(ISSUE),
                                     clock=lambda: MOMENT)
        self.assertFalse(result['emitted'])
        self.assertIn('genuine', result['reason'])
        self.assertFalse(preview.preview_pdf_path(self.root, ISSUE).exists())

    def test_manual_record_cannot_credit_preview(self):
        attempt, _ = build_attempt(self.root, ISSUE, SESSION, MOMENT)
        manual = genuine_record(
            ISSUE, SESSION, receipt_sha256=sha256((attempt / 'release-receipt.json').read_bytes()).hexdigest(),
            attempt_dir='attempts/0840/rehearsal/2026-12-08')
        manual.update(provenance='manual_replay', manual_replay=True,
                      genuine=False, eligible=False)
        ledger = shadow.ledger_path(self.root)
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps({'schema': shadow.LEDGER_SCHEMA, 'records': [manual]}),
                          encoding='utf-8')
        result = preview.run_preview(
            root=self.root, shadow_runner=lambda **k: verified_result(ISSUE),
            clock=lambda: MOMENT)
        self.assertFalse(result['emitted'])
        self.assertFalse(preview.preview_pdf_path(self.root, ISSUE).exists())

    def test_tampered_receipt_or_pdf_or_editor_gate_emits_nothing(self):
        self._install()
        pdf = checkpoint.checkpoint_dir(
            shadow.shadow_state_root(self.root), ISSUE) / 'attempts/0840/rehearsal' / ISSUE \
            / 'editor-review' / f'omen-daily-{ISSUE}.pdf'
        original = pdf.read_bytes()
        pdf.write_bytes(original + b'tampered')
        result = preview.run_preview(
            root=self.root, shadow_runner=lambda **k: verified_result(ISSUE),
            clock=lambda: MOMENT)
        self.assertFalse(result['emitted'])
        self.assertIn('PDF hash', result['reason'])
        self.assertFalse(preview.preview_pdf_path(self.root, ISSUE).exists())

        with tempfile.TemporaryDirectory() as other:
            root = Path(other)
            attempt, receipt_sha = build_attempt(root, ISSUE, SESSION, MOMENT)
            cp_dir = checkpoint.checkpoint_dir(shadow.shadow_state_root(root), ISSUE)
            calendar_sha = sha256((attempt / 'calendar.json').read_bytes()).hexdigest()
            record = genuine_record(
                ISSUE, SESSION, receipt_sha256=receipt_sha,
                attempt_dir=attempt.relative_to(cp_dir).as_posix(),
                calendar_sha256=calendar_sha)
            shadow.append_genuine(root, record)
            receipt = attempt / 'release-receipt.json'
            receipt.write_text(receipt.read_text(encoding='utf-8').replace(
                '"rehearsal"', '"live_verified"'), encoding='utf-8')
            result = preview.run_preview(
                root=root, shadow_runner=lambda **k: verified_result(ISSUE),
                clock=lambda: MOMENT)
            self.assertFalse(result['emitted'])
            self.assertIn('receipt hash mismatch', result['reason'])
            self.assertFalse(preview.preview_pdf_path(root, ISSUE).exists())

    def test_cutoff_and_weekend_emit_nothing(self):
        self._install()
        at_cutoff = datetime(2026, 12, 8, 10, 45, tzinfo=ATHENS)
        result = preview.run_preview(
            root=self.root, shadow_runner=lambda **k: verified_result(ISSUE),
            clock=lambda: at_cutoff)
        self.assertFalse(result['emitted'])
        self.assertEqual(result['reason'], 'cutoff_reached')
        self.assertFalse(preview.preview_pdf_path(self.root, ISSUE).exists())
        with tempfile.TemporaryDirectory() as other:
            root = Path(other)
            weekend = datetime(2026, 12, 26, 8, 45, tzinfo=ATHENS)
            result = preview.run_preview(
                root=root, shadow_runner=lambda **k: verified_result('2026-12-26'),
                clock=lambda: weekend)
            self.assertFalse(result['emitted'])
            self.assertEqual(result['reason'], 'outside_window')

    def test_issue_lock_busy_emits_nothing(self):
        self._install()
        lock = preview.lock_path(self.root, ISSUE)
        preview._private_dir(lock.parent)
        fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = preview.run_preview(
                root=self.root, shadow_runner=lambda **k: verified_result(ISSUE),
                clock=lambda: MOMENT)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self.assertFalse(result['emitted'])
        self.assertEqual(result['reason'], 'locked')
        self.assertFalse(preview.preview_pdf_path(self.root, ISSUE).exists())

    def test_tenth_day_emits_once_and_completed_next_day_does_not(self):
        target = TEN_DAYS[-1]
        target_moment = datetime(2026, 12, 18, 8, 45, tzinfo=ATHENS)
        attempt, _ = build_attempt(self.root, target, '2026-12-17', target_moment)
        calendar_sha = sha256((attempt / 'calendar.json').read_bytes()).hexdigest()
        receipt_sha = sha256((attempt / 'release-receipt.json').read_bytes()).hexdigest()
        attempt_rel = attempt.relative_to(
            checkpoint.checkpoint_dir(shadow.shadow_state_root(self.root), target)).as_posix()
        for issue in TEN_DAYS:
            record = genuine_record(
                issue, '2026-12-17', receipt_sha256=receipt_sha if issue == target else 'b' * 64,
                attempt_dir=attempt_rel, calendar_sha256=calendar_sha)
            shadow.append_genuine(self.root, record)
        self.assertTrue(shadow.completed_status(self.root))
        result = preview.run_preview(
            root=self.root,
            shadow_runner=lambda **k: verified_result(target, attempt_rel),
            clock=lambda: target_moment)
        self.assertTrue(result['emitted'])
        self.assertEqual(result['lines'][0], 'OMEN V2 · Δοκιμαστική έκδοση · 18/12')
        # After the 10-day completion the wrapper reports a completed skip on
        # the next eligible day; there is no same-day genuine record to preview.
        next_day = datetime(2026, 12, 21, 8, 45, tzinfo=ATHENS)
        result = preview.run_preview(
            root=self.root,
            shadow_runner=lambda **k: {'status': 'verified', 'issue': '2026-12-21',
                                       'reason': 'shadow_completed_10_days',
                                       'completed': True, 'genuine': False,
                                       'manual_replay': False, 'no_send': True},
            clock=lambda: next_day)
        self.assertFalse(result['emitted'])
        self.assertFalse(preview.preview_pdf_path(self.root, '2026-12-21').exists())
        # Retrying the tenth day itself is deduplicated, not re-emitted.
        again = preview.run_preview(
            root=self.root,
            shadow_runner=lambda **k: verified_result(target, attempt_rel),
            clock=lambda: target_moment.replace(minute=55))
        self.assertFalse(again['emitted'])
        self.assertEqual(again['reason'], 'already_emitted')

    @unittest.skipUnless(ARCHIVED_REHEARSAL.is_dir(), 'archived rehearsal fixture absent')
    def test_real_archived_rehearsal_receipt_verifies_and_emits(self):
        issue, session = '2026-12-10', '2026-12-09'
        if shadow.completed_status(self.root) or not shadow.eligible_weekday(date.fromisoformat(issue)):
            self.skipTest('issue not eligible in fixture')
        cp_dir = checkpoint.checkpoint_dir(shadow.shadow_state_root(self.root), issue)
        attempt = cp_dir / 'attempts/0840/rehearsal' / issue
        shutil.copytree(ARCHIVED_REHEARSAL, attempt)
        receipt = json.loads((attempt / 'release-receipt.json').read_text(encoding='utf-8'))
        self.assertEqual((receipt['issue'], receipt['session'], receipt['status']),
                         (issue, session, 'rehearsal'))
        record = genuine_record(
            issue, session,
            receipt_sha256=sha256((attempt / 'release-receipt.json').read_bytes()).hexdigest(),
            attempt_dir=attempt.relative_to(cp_dir).as_posix(),
            calendar_sha256=sha256((attempt / 'calendar.json').read_bytes()).hexdigest())
        shadow.append_genuine(self.root, record)
        moment = datetime(2026, 12, 10, 9, 45, tzinfo=ATHENS)
        result = preview.run_preview(
            root=self.root,
            shadow_runner=lambda **k: verified_result(issue, record['attempt_dir']),
            clock=lambda: moment)
        self.assertTrue(result['emitted'], result)
        copied = preview.preview_pdf_path(self.root, issue)
        self.assertEqual(copied.read_bytes(),
                         (attempt / 'editor-review' / f'omen-daily-{issue}.pdf').read_bytes())
        self.assertEqual(result['lines'],
                         ['OMEN V2 · Δοκιμαστική έκδοση · 10/12',
                          f'MEDIA:{copied.resolve()}'])

    def test_thin_shell_launcher_is_executable_private_and_targets_v2(self):
        script = Path(__file__).resolve().parent / 'daily-v2-preview-launcher.sh'
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK))
        text = script.read_text(encoding='utf-8')
        self.assertIn('umask 077\n', text)
        self.assertIn('cd /home/hermes/projects/omen-international-v2\n', text)
        self.assertIn('exec /home/hermes/projects/international-markets-release-review/'
                      '.venv-daily/bin/python -B areas/daily_v2_preview_wrapper.py\n', text)
        subprocess.run(['sh', '-n', str(script)], check=True)


if __name__ == '__main__':
    unittest.main()
