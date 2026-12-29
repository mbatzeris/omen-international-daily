"""Semantic PDF validation: sections, numbers, events, sources, dates, layout."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import pymupdf

import check_pdf
from build_omen_daily import build, escape_amp

ROOT = Path(__file__).resolve().parents[1]
ISSUE = '2026-11-25'
PCE_ROW = ['Τετ. 23/12', '15:30', 'ΗΠΑ', 'Δείκτης τιμών PCE, βασικός, μηνιαίος', '0,2%']
GDP_ROW = ['Τετ. 23/12', '15:30', 'ΗΠΑ', 'ΑΕΠ, τελικό, τριμηνιαίο', '4,3%']
BOJ_ROW = ['Πέμ. 24/12', '03:05', 'ΙΑΠΩΝΙΑ', 'BOJ Gov Ueda Speaks', '—']


class SemanticPdfTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / 'outputs' / ISSUE / f'daily-{ISSUE}.json').read_text())
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def calendar_data(self, *, events=True):
        data = json.loads(json.dumps(self.data))
        data.update({
            'issue_date': '2026-12-23', 'report_date': '2026-12-22',
            'masthead_date': 'Τετάρτη 23 Δεκεμβρίου 2026',
            'kicker': 'ΗΠΑ 22/12 · ΕΥΡΩΠΗ 22/12',
            'compile_line': 'ΣΥΝΤΑΞΗ 09:15 ΩΡΑ ΑΘΗΝΑΣ', 'compile_time': '09:15',
        })
        if events:
            data['forward_rows'] = [PCE_ROW, GDP_ROW, BOJ_ROW]
            data['forward_source'] = 'Πηγές: Forex Factory.'
            data['calendar_status'] = 'events'
        else:
            data['forward_rows'] = []
            data['calendar_rows'] = []
            data['forward_source'] = ''
        return data

    def render(self, data, name='omen-daily-2026-12-23.pdf', payload_name='daily-2026-12-23.json'):
        folder = self.folder / payload_name.replace('.json', '')
        folder.mkdir(parents=True, exist_ok=True)
        payload = folder / payload_name
        payload.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        pdf = folder / name
        build(escape_amp(data), pdf)
        return pdf, payload

    def check(self, pdf, *extra):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = check_pdf.main([str(pdf), *extra])
        return status, output.getvalue()

    def test_23_dec_pce_gdp_pdf_passes_semantic_gate_and_suppresses_false_empty(self):
        data = self.calendar_data(events=True)
        data['reading'] = [['Η ΑΝΑΓΝΩΣΗ ΜΑΣ.',
                            'Οι δείκτες κινήθηκαν μεικτά. Δεν έχει προγραμματιστεί κάποιο γεγονός για σήμερα.']]
        pdf, payload = self.render(data)
        with pymupdf.open(pdf) as doc:
            text = '\n'.join(' '.join(page.get_text().split()) for page in doc)
        self.assertIn('ΗΜΕΡΟΛΟΓΙΟ', text)
        self.assertIn('Δείκτης τιμών PCE, βασικός, μηνιαίος', text)
        self.assertIn('ΑΕΠ, τελικό, τριμηνιαίο', text)
        self.assertIn('03:05', text)
        self.assertIn('ΙΑΠΩΝΙΑ', text)
        self.assertNotIn('Δεν έχει προγραμματιστεί κάποιο γεγονός', text)
        status, output = self.check(pdf)  # sibling daily payload auto-discovered
        self.assertEqual(status, 0, output)
        self.assertIn('semantic payload OK', output)

    def test_old_pdf_without_calendar_section_fails_against_event_payload(self):
        data = self.calendar_data(events=False)
        pdf, _ = self.render(data)
        payload = self.folder / 'expected.json'
        payload.write_text(json.dumps(self.calendar_data(events=True), ensure_ascii=False),
                           encoding='utf-8')
        status, output = self.check(pdf, '--payload', str(payload))
        self.assertNotEqual(status, 0)
        self.assertIn('payload mismatch', output)
        with pymupdf.open(pdf) as doc:
            failures = check_pdf.semantic_failures(doc, json.loads(payload.read_text()))
        self.assertTrue(any('forward_rows[0]' in failure for failure in failures), failures)

    def test_market_number_and_source_mismatch_are_rejected(self):
        data = self.calendar_data(events=True)
        pdf, payload = self.render(data)
        tampered = json.loads(json.dumps(data))
        tampered['index_rows'][1][1] = '9.999,99'
        tampered_file = self.folder / 'tampered.json'
        tampered_file.write_text(json.dumps(tampered, ensure_ascii=False), encoding='utf-8')
        status, output = self.check(pdf, '--payload', str(tampered_file))
        self.assertNotEqual(status, 0)
        self.assertIn('index_rows[1][1]', output)
        tampered = json.loads(json.dumps(data))
        tampered['comm_source'] = 'BOGUS SOURCE'
        tampered_file.write_text(json.dumps(tampered, ensure_ascii=False), encoding='utf-8')
        status, output = self.check(pdf, '--payload', str(tampered_file))
        self.assertNotEqual(status, 0)
        self.assertIn('comm_source', output)

    def test_false_empty_claim_is_rejected_when_payload_has_events(self):
        data = self.calendar_data(events=False)
        data['reading'] = [['Η ΑΝΑΓΝΩΣΗ ΜΑΣ.', 'Δεν έχει προγραμματιστεί κάποιο γεγονός για σήμερα.']]
        pdf, _ = self.render(data)
        payload = self.folder / 'events.json'
        payload.write_text(json.dumps(self.calendar_data(events=True), ensure_ascii=False),
                           encoding='utf-8')
        status, output = self.check(pdf, '--payload', str(payload))
        self.assertNotEqual(status, 0)
        self.assertIn('false empty calendar claim', output)

    def test_vertical_body_overflow_is_rejected(self):
        pdf, _ = self.render(self.calendar_data(events=True))
        with pymupdf.open(pdf) as doc:
            page = doc[0]
            page.insert_text((60, 790), 'VERTICAL OVERFLOW', fontsize=8)
            edited = self.folder / 'vertical.pdf'
            doc.save(edited)
        status, output = self.check(edited)
        self.assertNotEqual(status, 0)
        self.assertIn('vertical frame overflow', output)

    def test_verified_empty_and_unavailable_calendar_messages(self):
        for status_value, phrase in (
                ('empty_verified', 'Κανένα προγραμματισμένο γεγονός.'),
                ('unavailable', 'Το ημερολόγιο δεν είναι διαθέσιμο από τις ελεγμένες πηγές.')):
            data = self.calendar_data(events=False)
            data['calendar_status'] = status_value
            pdf, _ = self.render(data, payload_name=f'daily-2026-12-23-{status_value}.json')
            with pymupdf.open(pdf) as doc:
                text = ' '.join(' '.join(page.get_text().split()) for page in doc)
            self.assertIn('ΗΜΕΡΟΛΟΓΙΟ', text)
            self.assertIn(phrase, text)
            payload = self.folder / f'expected-{status_value}.json'
            payload.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            status, output = self.check(pdf, '--payload', str(payload))
            self.assertEqual(status, 0, output)


if __name__ == '__main__':
    unittest.main()
