"""Renderer conformance tests against the approved 26/11 edition.

Colours, hero geometry and the tile rhythm are copied from
assets/ermis-kit-2026-11-26/omen-international-daily-2026-11-26.pdf, so these
tests pin the measured offsets rather than the code that produced them.
"""
import json
import tempfile
import unittest
from pathlib import Path

import pymupdf

from build_omen_daily import build, escape_amp

ROOT = Path(__file__).resolve().parents[1]
ISSUE = '2026-11-25'
M = 18 * 72 / 25.4
R = 595.2756 - M
RED, GREEN, INK, MID, MUTED, GOLD_D = 0xB83030, 0x2A7A50, 0x1A2535, 0x445066, 0x6B7A8D, 0x9C7A2B
DAY_LOW = {'value': 6970.11, 'prior_close': 7182.78, 'pct': -2.96}


def spans(page):
    return [s for b in page.get_text('dict')['blocks'] for line in b.get('lines', [])
            for s in line['spans'] if s['text'].strip()]


def text_of(page):
    return ''.join(page.get_text().split())


def tiles(page):
    return sorted((d['rect'] for d in page.get_drawings() if d.get('fill')
                   and tuple(round(v * 255) for v in d['fill']) == (245, 242, 235)
                   and 155 < d['rect'].width < 170 and abs(d['rect'].height - 61) < 0.5),
                  key=lambda r: (round(r.y0, 1), r.x0))


def inside(page, rect):
    return [s for s in spans(page) if rect.x0 <= s['bbox'][0] <= rect.x1
            and rect.y0 <= s['bbox'][1] <= rect.y1]


class RendererConformanceTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / 'outputs' / ISSUE / f'daily-{ISSUE}.json').read_text())
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.pdf = Path(self.temp.name) / 'render.pdf'

    def render(self, data=None):
        build(escape_amp(json.loads(json.dumps(data or self.data))), self.pdf)
        return pymupdf.open(self.pdf)

    # ------------------------------------------------------------- hero
    def test_hero_move_and_caption_share_the_same_left_edge(self):
        with self.render() as doc:
            page = doc[0]
            found = spans(page)
            value = next(s for s in found if s['text'].strip() == self.data['hero']['value'])
            move = next(s for s in found if s['text'].strip() == self.data['hero']['day'])
            caption = next(s for s in found if abs(s['size'] - 6.0) < 0.01
                           and value['bbox'][1] < s['bbox'][1] < value['bbox'][3])
            self.assertAlmostEqual(value['size'], 38, delta=0.01)
            self.assertAlmostEqual(move['bbox'][0], caption['bbox'][0], delta=0.05)
            self.assertAlmostEqual(move['bbox'][1] - value['bbox'][1], 4.24, delta=0.15)

    def test_hero_metrics_use_direction_colours_not_ink(self):
        with self.render() as doc:
            found = spans(doc[0])
            move = next(s for s in found if s['text'].strip() == self.data['hero']['day'])
            ytd = next(s for s in found if s['text'].strip() == self.data['hero']['ytd'])
            self.assertEqual(move['color'], RED)
            self.assertEqual(ytd['color'], GREEN)
            self.assertAlmostEqual(ytd['bbox'][2], R, delta=0.05)

    def test_third_hero_metric_is_the_spx_day_low_when_supplied(self):
        data = dict(self.data, spx_day_low=dict(DAY_LOW))
        with self.render(data) as doc:
            page = doc[0]
            third = next(s for s in spans(page) if s['text'].strip() == '−2,96%')
            self.assertAlmostEqual(third['size'], 12, delta=0.01)
            self.assertEqual(third['color'], RED)
            self.assertAlmostEqual(third['bbox'][2], R - 84, delta=0.2)
            self.assertIn('ΧΑΜΗΛΟΗΜΕΡΑΣ', text_of(page))

    def test_third_hero_metric_falls_back_to_the_payload_value(self):
        with self.render() as doc:
            page = doc[0]
            third = next(s for s in spans(page)
                         if s['text'].strip() == self.data['hero']['third_value'])
            self.assertEqual(third['color'], RED)
            self.assertAlmostEqual(third['bbox'][2], R - 84, delta=0.2)

    def test_day_low_falls_back_to_value_and_prior_close(self):
        data = dict(self.data, spx_day_low={'value': 6970.11, 'prior_close': 7182.78})
        with self.render(data) as doc:
            self.assertIn('−2,96%', [s['text'].strip() for s in spans(doc[0])])

    def test_shallow_day_low_never_shows_the_low_tile(self):
        # Π3: a low only 0,07% above the prior close is not an intraday event.
        data = dict(self.data, spx_day_low={'value': 7210.0, 'prior_close': 7205.0})
        with self.render(data) as doc:
            page = doc[0]
            texts = [s['text'].strip() for s in spans(page)]
            self.assertNotIn('ΧΑΜΗΛΟΗΜΕΡΑΣ', text_of(page))
            self.assertIn(self.data['hero']['third_value'], texts)

    # ------------------------------------------------------------ tiles
    def test_tile_note_rhythm_matches_the_reference(self):
        with self.render() as doc:
            page = doc[0]
            tile = tiles(page)[0]
            rows = inside(page, tile)
            label = next(s for s in rows if abs(s['size'] - 6.3) < 0.01)
            value = next(s for s in rows if abs(s['size'] - 11.5) < 0.01)
            note = next(s for s in rows if abs(s['size'] - 7.0) < 0.01)
            self.assertAlmostEqual(label['bbox'][1] - tile.y0, 7.19, delta=0.1)
            self.assertAlmostEqual(value['bbox'][1] - tile.y0, 17.36, delta=0.1)
            self.assertAlmostEqual(note['bbox'][1] - tile.y0, 33.22, delta=0.15)
            self.assertAlmostEqual(note['bbox'][1] - value['bbox'][3], 1.95, delta=0.15)

    def test_tile_change_colour_follows_the_sign_not_the_payload_label(self):
        data = json.loads(json.dumps(self.data))
        data['tiles'][3].update(change='+7,32%', colour='red')
        with self.render(data) as doc:
            page = doc[0]
            tile = next(t for t in tiles(page) if page.get_textbox(t).startswith('VIX'))
            change = next(s for s in inside(page, tile) if s['text'].strip() == '+7,32%')
            self.assertEqual(change['color'], GREEN)
            rules = [d for d in page.get_drawings() if d.get('color') and d['rect'].height < 0.05
                     and abs(d['rect'].y0 - tile.y0) < 0.05
                     and abs(d['rect'].x0 - tile.x0) < 0.05 and abs(d['rect'].x1 - tile.x1) < 0.05]
            self.assertEqual(rules, [])

    # ----------------------------------------------------------- tables
    def test_signed_table_cells_are_coloured_and_figures_stay_ink(self):
        with self.render() as doc:
            pages = [spans(page) for page in doc]
            index_page = next(found for found in pages
                              if any(s['text'].strip() == 'Δείκτες μετοχών' for s in found))
            comm_page = next(found for found in pages
                             if any('ΠΕΤΡΕΛΑΙΟ · ΣΥΜΒΟΛΑΙΑ' in s['text'] for s in found))
            def colour(found, value, floor=0):
                return next(s['color'] for s in found
                            if s['text'].strip() == value and s['bbox'][1] > floor)
            self.assertEqual(colour(index_page, self.data['index_rows'][1][1]), INK)
            self.assertEqual(colour(index_page, self.data['index_rows'][1][2]), RED)
            self.assertEqual(colour(index_page, self.data['index_rows'][1][3]), GREEN)
            self.assertEqual(colour(comm_page, '−2,45%'), RED)
            self.assertEqual(colour(comm_page, '+2,27%'), GREEN)
            self.assertEqual(colour(comm_page, '−1 μ.β.'), INK)

    def test_negative_bar_labels_sit_past_the_bar_outer_end(self):
        with self.render() as doc:
            page = doc[1]
            found = spans(page)
            zero = next(d['rect'] for d in page.get_drawings() if d.get('fill')
                        and tuple(round(v * 255) for v in d['fill']) == (107, 122, 141)
                        and d['rect'].width < 1.2 and d['rect'].height > 100)
            label = next(s for s in found if s['text'].strip() == '−3,26%')
            bar = next(d['rect'] for d in page.get_drawings() if d.get('fill')
                       and tuple(round(v * 255) for v in d['fill']) == (184, 48, 48)
                       and abs(d['rect'].x0 - label['bbox'][2] - 5) < 0.3)
            self.assertLess(bar.x0, zero.x0)
            self.assertAlmostEqual(bar.x0 - label['bbox'][2], 5, delta=0.2)

    def test_zero_line_is_muted_not_the_hairline_rule(self):
        with self.render() as doc:
            page = doc[1]
            fills = {tuple(round(v * 255) for v in d['fill']) for d in page.get_drawings()
                     if d.get('fill') and d['rect'].width < 1.2 and d['rect'].height > 100}
            self.assertIn((107, 122, 141), fills)
            self.assertNotIn((221, 216, 206), fills)

    def test_chart_caption_number_is_gold(self):
        with self.render() as doc:
            for page, prefix in ((doc[1], 'Διάγραμμα 1'), (doc[2], 'Διάγραμμα 2')):
                span = next(s for s in spans(page) if s['text'].strip() == prefix)
                self.assertEqual(span['color'], GOLD_D)
                self.assertAlmostEqual(span['size'], 8, delta=0.01)

    def test_economic_heading_appears_only_with_rows(self):
        with self.render() as doc:
            self.assertIn('ΟΙΚΟΝΟΜΙΚΑΣΤΟΙΧΕΙΑ', ''.join(text_of(page) for page in doc))
        data = dict(self.data, econ=[], econ_source='')
        with self.render(data) as doc:
            self.assertNotIn('ΟΙΚΟΝΟΜΙΚΑΣΤΟΙΧΕΙΑ', ''.join(text_of(page) for page in doc))

    # ------------------------------------------------------------ metadata
    def test_pdf_title_carries_the_issue_date(self):
        with self.render() as doc:
            self.assertEqual(doc.metadata['title'],
                             'Omen Finance · Διεθνείς Αγορές · 25/11/2026')


if __name__ == '__main__':
    unittest.main()
