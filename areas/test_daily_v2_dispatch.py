"""Offline contracts for separate verified / held / delivered statuses."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import daily_dispatch as dispatch

ATHENS = ZoneInfo('Europe/Athens')
ISSUE, SESSION = '2026-11-25', '2026-11-24'
NOW = datetime(2026, 11, 25, 8, 43, tzinfo=ATHENS)


def fixture(root: Path) -> Path:
    root = root / ISSUE
    editor = root / 'editor-review'
    editor.mkdir(parents=True)

    def dump(path, value):
        path.write_text(json.dumps(value), encoding='utf-8')

    facts = {'issue_date': ISSUE, 'report_date': SESSION}
    first = root / f'daily-{ISSUE}.json'
    dump(first, facts)
    dump(root / 'market.json', {
        'issue': ISSUE, 'session': SESSION,
        'rates': {'sources': ['https://home.treasury.gov/resource-center/data-chart-center/'
                              'interest-rates/daily-treasury-rates.csv/2026/'
                              'all?type=daily_treasury_yield_curve']}})
    dump(root / 'calendar.json', {'issue': ISSUE, 'session': SESSION})
    dump(editor / first.name, facts)
    (editor / 'editor-response.txt').write_text('response', encoding='utf-8')
    (editor / 'editor-prompt.txt').write_text('prompt', encoding='utf-8')
    pdf = editor / f'omen-daily-{ISSUE}.pdf'
    pdf.write_bytes(b'%PDF-1.4 fictitious review artifact')
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(editor.iterdir())}
    dump(editor / 'receipt.json', {
        'status': 'review_only', 'issue': ISSUE, 'session': SESSION,
        'editor_requested': dispatch.EDITOR, 'pdf_gate': 'passed',
        'source_payload_sha256': hashlib.sha256(first.read_bytes()).hexdigest(),
        'hashes': hashes})
    return root


class V2DispatchStatusTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = fixture(Path(self._tmp.name))

    def test_missing_receipt_is_held(self):
        self.assertEqual(dispatch.delivery_status(self.root), dispatch.STATUS_HELD)

    def test_rehearsal_is_not_verified_and_cannot_be_delivered(self):
        dispatch.record_release(self.root, ISSUE, SESSION, NOW, live=False)
        self.assertEqual(dispatch.delivery_status(self.root), dispatch.STATUS_HELD)
        with self.assertRaises(dispatch.ReleaseBlocked):
            dispatch.record_delivery(self.root, NOW, {'message_id': 'msg-1'})
        self.assertFalse((self.root / dispatch.DELIVERY_RECEIPT).exists())

    def test_verified_is_distinct_from_delivered_and_not_sendable_legacy(self):
        dispatch.record_release(self.root, ISSUE, SESSION, NOW, live=False)
        dispatch.record_verified(self.root, ISSUE, SESSION, NOW, notes={'checkpoint': 'fict'})
        receipt = json.loads((self.root / dispatch.RECEIPT).read_bytes())
        self.assertEqual(receipt['status'], dispatch.STATUS_VERIFIED)
        self.assertEqual(dispatch.delivery_status(self.root), dispatch.STATUS_VERIFIED)
        self.assertFalse((self.root / dispatch.DELIVERY_RECEIPT).exists())
        with self.assertRaises(dispatch.ReleaseBlocked):
            dispatch.delivery_message(self.root, NOW)
        # Explicit acknowledgment is mandatory.
        for bad in ({}, {'other': 'x'}, {'message_id': ''}):
            with self.subTest(ack=bad), self.assertRaises(dispatch.ReleaseBlocked):
                dispatch.record_delivery(self.root, NOW, bad)
        self.assertEqual(dispatch.delivery_status(self.root), dispatch.STATUS_VERIFIED)
        target = dispatch.record_delivery(self.root, NOW, {'message_id': 'tg-123'})
        delivery = json.loads(target.read_bytes())
        self.assertEqual((delivery['status'], delivery['issue'], delivery['session']),
                         (dispatch.STATUS_DELIVERED, ISSUE, SESSION))
        self.assertEqual(delivery['acknowledgment'], {'message_id': 'tg-123'})
        self.assertEqual(dispatch.delivery_status(self.root), dispatch.STATUS_DELIVERED)

    def test_verified_receipt_cannot_be_overwritten_by_foreign_status(self):
        dispatch.record_release(self.root, ISSUE, SESSION, NOW, live=False)
        dispatch.record_verified(self.root, ISSUE, SESSION, NOW)
        path = self.root / dispatch.RECEIPT
        before = path.read_bytes()
        # Same verified content is idempotent, not rewritten.
        again = dispatch.record_verified(self.root, ISSUE, SESSION, NOW)
        self.assertEqual(again.read_bytes(), before)
        path.chmod(0o644)
        data = json.loads(path.read_bytes())
        data['status'] = 'live_verified'
        path.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(dispatch.ReleaseBlocked):
            dispatch.record_verified(self.root, ISSUE, SESSION, NOW)

    def test_changed_bytes_cannot_be_marked_delivered(self):
        dispatch.record_release(self.root, ISSUE, SESSION, NOW, live=False)
        dispatch.record_verified(self.root, ISSUE, SESSION, NOW)
        pdf = self.root / 'editor-review' / f'omen-daily-{ISSUE}.pdf'
        pdf.write_bytes(pdf.read_bytes() + b'changed')
        with self.assertRaises(dispatch.ReleaseBlocked):
            dispatch.record_delivery(self.root, NOW, {'message_id': 'tg-123'})
        self.assertFalse((self.root / dispatch.DELIVERY_RECEIPT).exists())
        self.assertEqual(dispatch.delivery_status(self.root), dispatch.STATUS_VERIFIED)

    def test_delivery_cannot_be_recorded_twice(self):
        dispatch.record_release(self.root, ISSUE, SESSION, NOW, live=False)
        dispatch.record_verified(self.root, ISSUE, SESSION, NOW)
        dispatch.record_delivery(self.root, NOW, {'message_id': 'tg-1'})
        with self.assertRaises(dispatch.ReleaseBlocked):
            dispatch.record_delivery(self.root, NOW, {'message_id': 'tg-2'})
        self.assertEqual(dispatch.delivery_status(self.root), dispatch.STATUS_DELIVERED)

    def test_verified_outside_window_is_held(self):
        dispatch.record_release(self.root, ISSUE, SESSION, NOW, live=False)
        late = datetime(2026, 11, 25, 10, 45, 1, tzinfo=ATHENS)
        with self.assertRaises(dispatch.ReleaseBlocked):
            dispatch.record_verified(self.root, ISSUE, SESSION, late)
        receipt = json.loads((self.root / dispatch.RECEIPT).read_bytes())
        self.assertEqual(receipt['status'], 'rehearsal')
        self.assertEqual(dispatch.delivery_status(self.root), dispatch.STATUS_HELD)

    def test_forged_verified_label_without_receipt_is_not_deliverable(self):
        (self.root / dispatch.RECEIPT).write_text(
            json.dumps({'schema': 1, 'status': dispatch.STATUS_VERIFIED,
                        'issue': ISSUE, 'session': SESSION,
                        'verified_at': NOW.isoformat(), 'sha256': {}}), encoding='utf-8')
        with self.assertRaises(dispatch.ReleaseBlocked):
            dispatch.record_delivery(self.root, NOW, {'message_id': 'forged'})
        self.assertFalse((self.root / dispatch.DELIVERY_RECEIPT).exists())


if __name__ == '__main__':
    unittest.main()
