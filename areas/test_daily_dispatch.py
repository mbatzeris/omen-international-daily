"""Delivery-boundary tests; no network, model call or message dispatch."""
import hashlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from daily_dispatch import ReleaseBlocked, record_release, delivery_message

ROOT = Path(__file__).resolve().parents[1]
ISSUE, SESSION = '2026-11-25', '2026-11-24'
ATHENS = ZoneInfo('Europe/Athens')
NOW = datetime(2026, 11, 25, 8, 43, tzinfo=ATHENS)
ARCHIVE = ROOT / 'outputs' / ISSUE / f'omen-daily-{ISSUE}.pdf'


class DispatchGate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / ISSUE
        editor = self.root / 'editor-review'
        editor.mkdir(parents=True)
        self.pdf = editor / f'omen-daily-{ISSUE}.pdf'
        self.pdf.write_bytes(ARCHIVE.read_bytes())
        def dump(path, data):
            path.write_text(json.dumps(data), encoding='utf-8')
        facts = {'issue_date': ISSUE, 'report_date': SESSION}
        first = self.root / f'daily-{ISSUE}.json'
        dump(first, facts)
        dump(self.root / 'market.json', {'issue': ISSUE, 'session': SESSION, 'rates': {
            'sources': ['https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
                        'daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve']}})
        dump(self.root / 'calendar.json', {'issue': ISSUE, 'session': SESSION})
        dump(editor / first.name, facts)
        (editor / 'editor-response.txt').write_text('example', encoding='utf-8')
        (editor / 'editor-prompt.txt').write_text('example', encoding='utf-8')
        dump(editor / 'receipt.json', {'status': 'review_only', 'issue': ISSUE,
             'session': SESSION, 'editor_requested': ['gpt-6.2-sol', 'openai-codex', 'high'],
             'pdf_gate': 'passed', 'source_payload_sha256': hashlib.sha256(first.read_bytes()).hexdigest(),
             'hashes': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in editor.iterdir()}})

    def test_non_boolean_live_flag_is_rejected(self):
        for flag in (1, 'false'):
            with self.subTest(flag=flag), self.assertRaises(ReleaseBlocked):
                record_release(self.root, ISSUE, SESSION, NOW, live=flag)  # type: ignore[arg-type]
            self.assertFalse((self.root / 'release-receipt.json').exists())

    def test_cannot_seal_before_or_after_publication_window(self):
        for stamp in (NOW.replace(minute=39, second=59), NOW.replace(hour=10, minute=45, second=1)):
            with self.subTest(stamp=stamp), self.assertRaises(ReleaseBlocked):
                record_release(self.root, ISSUE, SESSION, stamp, live=True)
            self.assertFalse((self.root / 'release-receipt.json').exists())

    def test_changed_editor_answer_before_sealing_is_rejected(self):
        (self.root / 'editor-review' / 'editor-response.txt').write_text('changed', encoding='utf-8')
        with self.assertRaises(ReleaseBlocked):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)
        self.assertFalse((self.root / 'release-receipt.json').exists())

    def test_verified_release_has_one_attachment(self):
        record_release(self.root, ISSUE, SESSION, NOW, live=True)
        message = delivery_message(self.root, NOW)
        self.assertEqual(message.count('MEDIA:'), 1)
        self.assertIn(f'MEDIA:{self.pdf.resolve()}', message)

    def test_existing_release_cannot_be_overwritten(self):
        record_release(self.root, ISSUE, SESSION, NOW, live=True)
        with self.assertRaises(ReleaseBlocked):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)

    def test_rehearsal_cannot_send_even_with_identical_pdf(self):
        record_release(self.root, ISSUE, SESSION, NOW, live=False)
        with self.assertRaises(ReleaseBlocked):
            delivery_message(self.root, NOW)

    def test_prior_issue_cannot_send(self):
        record_release(self.root, ISSUE, SESSION, NOW, live=True)
        with self.assertRaises(ReleaseBlocked):
            delivery_message(self.root, NOW.replace(day=26))

    def test_after_cutoff_cannot_send(self):
        record_release(self.root, ISSUE, SESSION, NOW, live=True)
        with self.assertRaises(ReleaseBlocked):
            delivery_message(self.root, NOW.replace(hour=10, minute=45, second=1))

    def test_valid_receipt_cannot_send_changed_bytes(self):
        record_release(self.root, ISSUE, SESSION, NOW, live=True)
        with self.pdf.open('ab') as f:
            f.write(b'changed')
        with self.assertRaises(ReleaseBlocked):
            delivery_message(self.root, NOW)

    def test_missing_market_evidence_blocks_even_a_passed_editor(self):
        (self.root / 'market.json').unlink()
        with self.assertRaises(ReleaseBlocked):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)
        self.assertFalse((self.root / 'release-receipt.json').exists())

    def test_live_release_refuses_non_treasury_rates(self):
        path = self.root / 'market.json'
        evidence = json.loads(path.read_text(encoding='utf-8'))
        evidence['rates']['sources'].append('https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10')
        path.write_text(json.dumps(evidence), encoding='utf-8')
        with self.assertRaisesRegex(ReleaseBlocked, 'Treasury'):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)
        self.assertFalse((self.root / 'release-receipt.json').exists())
        record_release(self.root, ISSUE, SESSION, NOW, live=False)

    def test_symlinked_evidence_is_rejected(self):
        market = self.root / 'market.json'
        src = self.root / 'elsewhere.json'
        market.rename(src)
        market.symlink_to(src)
        with self.assertRaises(ReleaseBlocked):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)

    def test_rehearsal_can_be_upgraded_to_a_live_release(self):
        record_release(self.root, ISSUE, SESSION, NOW, live=False)
        record_release(self.root, ISSUE, SESSION, NOW, live=True)
        message = delivery_message(self.root, NOW)
        self.assertEqual(message.count('MEDIA:'), 1)

    def test_foreign_receipt_file_is_never_replaced(self):
        (self.root / 'release-receipt.json').write_text('{"status": "live_verified"}', encoding='utf-8')
        with self.assertRaises(ReleaseBlocked):
            record_release(self.root, ISSUE, SESSION, NOW, live=True)
