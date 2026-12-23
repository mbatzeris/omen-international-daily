"""A corrected editor run must seal — and its correction artifacts must be verified."""
import hashlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from daily_dispatch import ReleaseBlocked, record_release

ISSUE, SESSION = '2026-12-09', '2026-12-08'
ATHENS = ZoneInfo('Europe/Athens')
NOW = datetime(2026, 12, 9, 8, 43, tzinfo=ATHENS)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CorrectedEditorReceipt(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / ISSUE
        editor = self.root / 'editor-review'
        editor.mkdir(parents=True)
        facts = {'issue_date': ISSUE, 'report_date': SESSION}
        first = self.root / f'daily-{ISSUE}.json'
        first.write_text(json.dumps(facts), encoding='utf-8')
        (self.root / 'market.json').write_text(json.dumps({'issue': ISSUE, 'session': SESSION, 'rates': {
            'sources': ['https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
                        'daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve']}}), encoding='utf-8')
        (self.root / 'calendar.json').write_text(json.dumps({'issue': ISSUE, 'session': SESSION}), encoding='utf-8')
        (editor / first.name).write_text(json.dumps(facts), encoding='utf-8')
        (editor / f'omen-daily-{ISSUE}.pdf').write_bytes(b'%PDF-1.4 synthetic')
        (editor / 'editor-prompt.txt').write_text('prompt', encoding='utf-8')
        (editor / 'editor-response.txt').write_text('response', encoding='utf-8')
        (editor / 'editor-attempt1.txt').write_text('first', encoding='utf-8')
        (editor / 'editor-correction.txt').write_text('correction', encoding='utf-8')
        self.editor = editor
        self.declared = {path.name: _sha(path) for path in editor.iterdir()}
        (editor / 'receipt.json').write_text(json.dumps({
            'status': 'review_only', 'issue': ISSUE, 'session': SESSION,
            'editor_requested': ['gpt-6.2-sol', 'openai-codex', 'high'], 'pdf_gate': 'passed',
            'source_payload_sha256': _sha(first), 'hashes': self.declared}), encoding='utf-8')

    def test_correction_artifacts_are_sealed_and_verified(self):
        receipt = record_release(self.root, ISSUE, SESSION, NOW, live=True)
        sealed = json.loads(receipt.read_bytes())
        for name in ('editor-attempt1.txt', 'editor-correction.txt'):
            self.assertEqual(sealed['sha256'][f'editor-review/{name}'], self.declared[name])

    def test_tampered_correction_artifact_blocks_release(self):
        (self.editor / 'editor-correction.txt').write_text('tampered', encoding='utf-8')
        with self.assertRaises(ReleaseBlocked):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)
        self.assertFalse((self.root / 'release-receipt.json').exists())

    def test_declared_hash_outside_the_editor_directory_is_rejected(self):
        receipt = json.loads((self.editor / 'receipt.json').read_bytes())
        receipt['hashes']['../market.json'] = _sha(self.root / 'market.json')
        (self.editor / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
        with self.assertRaises(ReleaseBlocked):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)

    def test_missing_mandatory_artifact_still_blocks(self):
        receipt = json.loads((self.editor / 'receipt.json').read_bytes())
        receipt['hashes'].pop('editor-response.txt')
        (self.editor / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
        with self.assertRaises(ReleaseBlocked):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)


if __name__ == '__main__':
    unittest.main()
