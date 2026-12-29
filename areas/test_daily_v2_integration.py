"""Offline 23/12 archived integration: genuine gates/render, only Sol mocked."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import daily_dispatch as dispatch
import daily_v2_checkpoint as cpmod
import daily_v2_runner as runner
import write_daily
from daily_deadline import Budget

ATHENS = cpmod.ATHENS
ISSUE = date(2026, 12, 23)
ARCHIVE = Path(os.environ.get(
    'OMEN_A3_INTEGRATION_ARCHIVE',
    '/home/hermes/projects/international-markets-release-review/work/'
    'edition-attempts/review-0pm02n4p'))
INPUTS = ARCHIVE / 'inputs/2026-12-23'
RESPONSE = ARCHIVE / 'rehearsal/2026-12-23/editor-review/editor-response.txt'


class Archived2312Integration(unittest.TestCase):
    def test_archived_inputs_pass_real_validation_render_and_verification(self):
        if not INPUTS.is_dir() or not RESPONSE.is_file():
            self.skipTest('archived 23/12 inputs unavailable in this tree')
        now = datetime(2026, 12, 23, 8, 43, tzinfo=ATHENS)
        mono = [100.0]
        raw_response = RESPONSE.read_text(encoding='utf-8')
        self.assertTrue(raw_response.lstrip().startswith('{'))
        # The archived pre-A3 response still contains the retired phrase. Apply
        # the A3 overnight update using the archived payload's measured selection;
        # every other field and all gates/renderer paths stay genuine.
        frozen_payload = json.loads((INPUTS / 'daily-2026-12-23.json').read_text(encoding='utf-8'))
        selection = write_daily.overnight_selection(frozen_payload)
        rows = selection['required'] or selection['observed']
        updated = json.loads(raw_response)
        updated['overnight'] = '\n'.join(f'{{market:{row["code"]}}}' for row in rows)
        response = json.dumps(updated, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            checkpoint = cpmod.Checkpoint.create(root, ISSUE, now)
            for name in ('inputs.json', 'daily-2026-12-23.json',
                         'market-evidence-2026-12-23.json', 'calendar.json', 'news.json'):
                checkpoint.add_frozen(f'inputs/{name}', (INPUTS / name).read_bytes())
            raw = INPUTS / 'news'
            if raw.is_dir():
                for path in sorted(raw.rglob('*')):
                    if path.is_file():
                        checkpoint.add_frozen(
                            'inputs/news/' + path.relative_to(raw).as_posix(),
                            path.read_bytes())
            checkpoint.state['snapshot'] = {
                'name': 'archived-2026-12-23',
                'started_at': '2026-12-23T08:40:00+02:00',
                'sha256': checkpoint.state['frozen']['inputs/market-evidence-2026-12-23.json']}
            for stage in ('freeze', 'build', 'news'):
                checkpoint.state['stages'][stage] = {'status': 'done', 'attempts': 1}
            checkpoint.state['stages']['numbers'] = {
                'status': 'skipped', 'attempts': 1, 'outcome': 'unavailable'}
            checkpoint.save()
            budget = Budget(datetime(2026, 12, 23, 10, 45, tzinfo=ATHENS),
                            mono[0] + 7320, now=lambda: now,
                            monotonic=lambda: mono[0])
            with mock.patch.object(write_daily, 'call_astra',
                                   side_effect=lambda prompt, *, timeout=3600: response) as astra:
                result = runner._stage_rehearsal(
                    checkpoint, ISSUE, now, lambda: now, root, '08:40', budget,
                    shadow_mode=False)
            self.assertEqual(astra.call_count, 1)
            self.assertEqual(result['status'], 'verified')
            self.assertEqual(result['stage'], 'rehearsal')
            self.assertFalse(result['delivered'])
            self.assertEqual(checkpoint.state['status'], 'verified')
            attempt = checkpoint.dir / result['verified']['attempt_dir']
            self.assertEqual(attempt.name, '2026-12-23')
            self.assertEqual(attempt.parent.name, 'rehearsal')
            receipt = json.loads((attempt / 'editor-review/receipt.json').read_bytes())
            self.assertEqual(receipt['pdf_gate'], 'passed')
            self.assertEqual(receipt['issue'], '2026-12-23')
            self.assertEqual(receipt['session'], '2026-12-22')
            pdf = attempt / 'editor-review/omen-daily-2026-12-23.pdf'
            self.assertTrue(pdf.is_file())
            self.assertTrue(pdf.read_bytes().startswith(b'%PDF'))
            release = json.loads((attempt / 'release-receipt.json').read_bytes())
            self.assertEqual(release['status'], dispatch.STATUS_VERIFIED)
            self.assertNotIn('live_verified', json.dumps(release))
            self.assertFalse((attempt / 'delivery-receipt.json').exists())
            # Archived input bytes were never rewritten by the pipeline.
            for name, digest in checkpoint.state['frozen'].items():
                self.assertEqual(
                    cpmod.file_digest(checkpoint.frozen_path(name)), digest)


if __name__ == '__main__':
    unittest.main()
