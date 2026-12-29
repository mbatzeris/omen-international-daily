"""Offline daily render regressions; archived PDF and data are never rewritten."""
import json
import tempfile
import unittest
from pathlib import Path

from build_omen_daily import build, escape_amp
from check_pdf import main as check
from unittest.mock import patch
import write_daily


ROOT = Path(__file__).resolve().parents[1]
ISSUE = '2026-11-25'


class DailyReleaseTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / 'outputs' / ISSUE / f'daily-{ISSUE}.json').read_text())
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.pdf = Path(self.temp.name) / 'candidate.pdf'

    def render(self):
        build(escape_amp(self.data), self.pdf)
        return check([str(self.pdf)])

    def draft(self):
        reading = 'Οι δείκτες δεν κινήθηκαν μαζί.\n{news:none}'
        def pick(c):
            return c['declaration'] if write_daily.mentions(c['declaration'], c['names']) else c['names'][0]
        safe = [pick(c) for c in write_daily.cause_conditions(self.data)]
        if safe:
            reading += '\nΟι κινήσεις ελέγχθηκαν: ' + ', '.join(dict.fromkeys(safe)) + ' {news:none}'
        selection = write_daily.overnight_selection(self.data)
        rows = selection['required'] or selection['observed']
        return dict(headline='{market:us-spx} — μεικτή εικόνα στη Wall Street', reading=reading,
                    us_head='Απώλειες για την τεχνολογία', us_paras=['Ο Nasdaq {market:us-nasdaq} υποχώρησε.',
                                                                'Ο Dow {market:us-dow} ενισχύθηκε.'],
                    eu_head='Η Ευρώπη έκλεισε χαμηλότερα', eu_para='Ο Euro STOXX 50 {market:eu-stoxx} υποχώρησε.',
                    comm_head='Άνοδος στο πετρέλαιο', comm_para='Οι τιμές του αργού κινήθηκαν ανοδικά.',
                    overnight='\n'.join(f'{{market:{row["code"]}}}' for row in rows))

    def editor_run(self, prose):
        folder = Path(self.temp.name) / ISSUE
        folder.mkdir()
        payload = folder / f'daily-{ISSUE}.json'
        payload.write_text(json.dumps(self.data, ensure_ascii=False))
        initial = payload.read_bytes()
        with patch.object(write_daily, 'OUT', Path(self.temp.name)), patch.object(
                write_daily, 'call_astra', return_value=json.dumps(prose, ensure_ascii=False)):
            result = write_daily.main(['--issue', ISSUE])
        self.assertEqual(initial, payload.read_bytes(), 'editor must not modify immutable facts')
        return result, folder

    def test_editor_accepts_separate_dated_attempt_directory(self):
        folder = Path(self.temp.name) / 'isolated' / ISSUE
        folder.mkdir(parents=True)
        (folder / f'daily-{ISSUE}.json').write_text(json.dumps(self.data), encoding='utf-8')
        with patch.object(write_daily, 'OUT', Path(self.temp.name) / 'canonical'), patch.object(
                write_daily, 'call_astra', return_value=json.dumps(self.draft())):
            result = write_daily.main(['--issue', ISSUE, '--attempt-dir', str(folder)])
        self.assertEqual(result, 0)
        self.assertTrue((folder / 'editor-review' / 'receipt.json').is_file())
        self.assertFalse((Path(self.temp.name) / 'canonical').exists())

    def test_editor_preserves_payload_and_writes_checked_review_artifact(self):
        result, folder = self.editor_run(self.draft())
        self.assertEqual(result, 0)
        receipt = json.loads((folder / 'editor-review' / 'receipt.json').read_text())
        self.assertEqual(receipt['status'], 'review_only')
        self.assertTrue((folder / 'editor-review' / f'omen-daily-{ISSUE}.pdf').is_file())
        self.assertFalse((folder / f'omen-daily-{ISSUE}.pdf').exists())

    def test_failed_editor_gate_produces_no_review_artifact(self):
        result, folder = self.editor_run(dict(self.draft(), eu_para='Αγοράστε τον δείκτη.'))
        self.assertNotEqual(result, 0)
        self.assertFalse((folder / 'editor-review').exists())

    def test_invalid_editor_shape_produces_no_review_artifact(self):
        result, folder = self.editor_run(dict(self.draft(), us_paras='λάθος σχήμα'))
        self.assertNotEqual(result, 0)
        self.assertFalse((folder / 'editor-review').exists())

    def test_missing_one_european_sector_drops_the_whole_chart(self):
        import make_daily as market
        session = '2026-11-24'
        def fake_feed(tickers, *args):
            data = {symbol: [('2026-11-20', 98.0), ('2026-11-23', 100.0), (session, 101.0)]
                    for symbol in tickers}
            data[next(reversed(market.EU_SECT))].pop()
            return data, {}
        with patch.object(market, 'closes', side_effect=fake_feed):
            _, sectors, dates, _, _ = market.load_session(session)
        self.assertEqual((sectors, dates), ({}, []))

    def test_missing_prior_oas_does_not_compare_across_the_gap(self):
        import make_daily as market
        with patch.object(market, 'fred', return_value=[('2026-11-19', 3.52), ('2026-11-23', 3.63)]):
            spacings = market.oas('2026-11-24')
        self.assertIsNotNone(spacings)
        assert spacings is not None
        self.assertEqual(spacings['hy'], ('2026-11-23', 3.63))
        self.assertIsNone(spacings['hy_prev'])

    def test_five_tiles_are_not_a_valid_daily_layout(self):
        self.data['tiles'].pop()
        with self.assertRaisesRegex(ValueError, 'six'):
            self.render()
        self.assertFalse(self.pdf.exists())

    def test_pdf_gate_rejects_recommendation_outside_legal_block(self):
        self.data['eu_para'] = 'Αγοράστε τον δείκτη στην αυριανή συνεδρίαση.'
        self.assertEqual(self.render(), 1)

    def test_partial_disclosure_is_not_enough(self):
        self.data['disclosure'] = 'Σημαντική γνωστοποίηση. Η Omen Finance ενεργεί ως συνδεδεμένος αντιπρόσωπος της Merit ΑΕΠΕΥ.'
        self.assertEqual(self.render(), 1)

    def test_cover_cannot_pass_with_an_empty_visual_tile(self):
        self.assertEqual(self.render(), 0)
        import pymupdf
        with pymupdf.open(self.pdf) as doc:
            first = doc[0]
            tile = next(d['rect'] for d in first.get_drawings()
                        if d['fill'] and 155 < d['rect'].width < 170 and 60 < d['rect'].height < 62)
            first.add_redact_annot(tile + (3, 3, -3, -3), fill=False)
            first.apply_redactions(graphics=0)
            edited = self.pdf.with_name('empty-tile.pdf')
            doc.save(edited)
        self.assertNotEqual(check([str(edited)]), 0)

    def test_morning_briefing_brand_tokens_in_rendered_pdf(self):
        import pymupdf
        self.assertEqual(self.render(), 0)
        with pymupdf.open(self.pdf) as doc:
            def spans(page):
                return [s for b in page.get_text('dict')['blocks'] for line in b.get('lines', [])
                        for s in line['spans']]

            from reportlab.lib.units import mm
            for page in doc:
                names = [font[3].split('+')[-1] for font in page.get_fonts()]
                self.assertIn('CormorantGaramondLight-Medium', names)
                footer = next(s for s in spans(page) if s['text'] == 'OMEN FINANCE')
                self.assertAlmostEqual(footer['size'], 6.4, delta=0.05)
                self.assertEqual(footer['color'], 0x0C1A2E)
            first = spans(doc[0])
            logo = next(s for s in first if ''.join(s['text'].split()) == 'OMEN')
            finance = [s for s in first if s['font'] == 'Inter-Light' and 62 < s['bbox'][1] < 63]
            self.assertEqual(''.join(s['text'].strip() for s in finance), 'FINANCE')
            self.assertEqual({s['color'] for s in finance}, {0x9C7A2B})
            self.assertAlmostEqual(logo['bbox'][0], 18 * mm, delta=0.05)
            for top, end, width, rgb in ((15 * mm + 18.2, logo['bbox'][2], 0.8, (201, 168, 76)),
                                         (15 * mm + 33, doc[0].rect.width - 18 * mm, 1.1, (12, 26, 46))):
                rule = next(d for d in doc[0].get_drawings() if abs(d['rect'].y0 - top) < 0.05
                            and d['rect'].height == 0)
                self.assertAlmostEqual(rule['rect'].x1, end, delta=0.05)
                self.assertAlmostEqual(rule['width'], width, delta=0.05)
                self.assertEqual(tuple(round(c * 255) for c in rule['color']), rgb)
            self.assertNotIn('F I N A N C E', doc[1].get_text())
            tile_fills = sorted((d['rect'] for d in doc[0].get_drawings() if d.get('fill')
                                 and tuple(round(c * 255) for c in d['fill']) == (245, 242, 235)
                                 and 155 < d['rect'].width < 170), key=lambda r: (round(r.y0, 1), r.x0))
            self.assertEqual(len(tile_fills), 6)
            self.assertAlmostEqual(tile_fills[1].x0 - tile_fills[0].x1, 5, delta=0.1)
            self.assertAlmostEqual(tile_fills[3].y0 - tile_fills[0].y1, 5, delta=0.1)

    def test_pdf_gate_rejects_navy_rule_on_a_level_tile(self):
        import pymupdf
        self.assertEqual(self.render(), 0)
        edited = self.pdf.with_name('vix-navy-rule.pdf')
        with pymupdf.open(self.pdf) as doc:
            first = doc[0]
            tile = next(d['rect'] for d in first.get_drawings() if d.get('fill')
                        and 155 < d['rect'].width < 170 and 60 < d['rect'].height < 62
                        and first.get_textbox(d['rect']).startswith('VIX\n'))
            first.draw_line(tile.tl, tile.tr, color=(12/255, 26/255, 46/255), width=1.6)
            doc.save(edited)
        self.assertNotEqual(check([str(edited)]), 0)

    def test_wrong_layout_section_is_rejected_even_with_three_pages(self):
        self.data['theme_label'] = 'ΓΕΝΙΚΗ ΕΙΚΟΝΑ'
        self.assertEqual(self.render(), 1)

    def test_three_pages_and_full_disclosure_without_optional_chart_or_announcements(self):
        self.data.update(sectors_eu=[], econ=[], econ_source='')
        self.assertEqual(self.render(), 0)
        import pymupdf
        with pymupdf.open(self.pdf) as doc:
            self.assertNotIn('Στοιχείο', doc[1].get_text())
            self.assertNotIn('Διάγραμμα 2', doc[2].get_text())
