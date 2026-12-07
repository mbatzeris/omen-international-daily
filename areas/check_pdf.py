#!/usr/bin/env python3
"""Pre-send gate for an Omen daily edition.

    python areas/check_pdf.py outputs/2026-11-25/omen-daily-2026-11-25.pdf

Exits non-zero and lists every violation; a clean run prints one line.
Checks: three pages, no forbidden strings, disclosure, escaped ampersands,
no span outside the frame, no overlapping spans.
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

from make_daily import DISCLOSURE
from omen_brand import tile_bar_color

FORBIDDEN = ('http', '#', '**', '|', '---', '_', 'Section', 'Insight', 'Chart Data', 'Table Data',
             'Primary Catalyst', 'Report date', 'Publication cutoff', 'Institutional', 'front month',
             'retrieved', 'observed', 'completed session close', 'validated',
             'baseline and current quote', 'επικυρωμένο δείγμα', 'δεν αποδίδεται', 'δεν ενεργοποιείται',
             'σύσταση', 'συστήνουμε', 'τιμή-στόχος', 'περιθώριο ανόδου', 'σημείο εισόδου',
             'αγοράστε', 'πουλήστε', 'θέση μας', 'αντίσταση', 'στήριξη', 'στόχος', 'κλειδί', 'stop')
REQUIRED = (('ΤΟ ΘΕΜΑ ΤΗΣ ΗΜΕΡΑΣ', 'Η ΑΝΑΓΝΩΣΗ ΜΑΣ.', 'ΜΕ ΜΙΑ ΜΑΤΙΑ', 'ΤΙ ΠΑΡΑΚΟΛΟΥΘΟΥΜΕ ΣΗΜΕΡΑ', 'ΗΠΑ'),
            ('OPTIONAL:ΟΙΚΟΝΟΜΙΚΑ ΣΤΟΙΧΕΙΑ', 'Διάγραμμα 1', 'ΕΥΡΩΠΗ ΚΑΙ ΑΣΙΑ'),
            ('ΟΙ ΑΓΟΡΕΣ ΣΕ ΑΡΙΘΜΟΥΣ', 'Δείκτες μετοχών', 'ΕΜΠΟΡΕΥΜΑΤΑ, ΣΥΝΑΛΛΑΓΜΑ, ΟΜΟΛΟΓΑ'),
            ('Σημαντική γνωστοποίηση.',))
FOOTER = 'Πληροφοριακό σημείωμα — δεν αποτελεί επενδυτική συμβουλή ή σύσταση.'


def folded(text):
    text = ''.join(c for c in unicodedata.normalize('NFD', text.casefold()) if not unicodedata.combining(c))
    return ' '.join(text.split())


def forbidden(text):
    clean = folded(text).replace(folded('αναβάθμισαν τη σύστασή τους'), '')
    return [w for w in FORBIDDEN if re.search(r'(?<!\w)' + re.escape(folded(w)) + r'(?!\w)', clean)
            if w not in ('http', '#', '**', '|', '---', '_')] + [w for w in ('http', '#', '**', '|', '---', '_') if w in clean]


def check_tiles(page):
    beige = (245 / 255, 242 / 255, 235 / 255)
    tiles = sorted((d['rect'] for d in page.get_drawings() if d.get('fill')
                    and all(abs(a - b) < 0.002 for a, b in zip(d['fill'], beige))
                    and 155 < d['rect'].width < 170 and abs(d['rect'].height - 61) < 0.5),
                   key=lambda r: (round(r.y0, 1), r.x0))
    if len(tiles) != 6:
        return False
    top, bottom = tiles[:3], tiles[3:]
    gaps = [row[i + 1].x0 - row[i].x1 for row in (top, bottom) for i in (0, 1)]
    aligned = (all(abs(a.x0 - b.x0) < 0.5 and abs(a.x1 - b.x1) < 0.5 for a, b in zip(top, bottom))
               and all(abs(r.y0 - row[0].y0) < 0.5 for row in (top, bottom) for r in row)
               and all(abs(g - 5) < 0.5 for g in gaps) and abs(bottom[0].y0 - top[0].y1 - 5) < 0.5)
    if not aligned:
        return False
    lines = [d for d in page.get_drawings() if d.get('color') and d['rect'].height < 0.05]
    for tile in tiles:
        rows = page.get_textbox(tile).splitlines()
        if len(rows) < 2 or not re.search(r'\d', rows[1]):
            return False
        kind = 'level' if rows[0].startswith(('VIX', 'ΑΜΕΡΙΚΑΝΙΚΟ 10ΕΤΕΣ')) else 'price'
        move = re.search(r'([+−-]?[0-9]+,[0-9]+)%$', rows[1].strip())
        change = float(move[1].replace('−', '-').replace(',', '.')) if move else 0
        expected = tile_bar_color(kind, change)
        rules = [tuple(round(v * 255) for v in d['color']) for d in lines
                 if abs(d['rect'].y0 - tile.y0) < 0.05 and abs(d['rect'].x0 - tile.x0) < 0.05
                 and abs(d['rect'].x1 - tile.x1) < 0.05]
        if rules != ([] if expected is None else [tuple(round(v * 255) for v in expected.rgb())]):
            return False
    return True



def fill_ratio(page, index, pymupdf):
    """Share of the body frame the page actually fills (R8): text and drawings inside the band."""
    height = page.rect.height
    top = 96.6 if index == 0 else 65.4
    bottom = height - 51.0
    spans = [pymupdf.Rect(s['bbox']) for b in page.get_text('dict')['blocks']
             for l in b.get('lines', []) for s in l['spans'] if s['text'].strip()]
    boxes = [r for r in spans if r.y0 >= top - 1 and r.y1 <= bottom + 1]
    boxes += [d['rect'] for d in page.get_drawings()
              if d['rect'].y0 >= top - 1 and d['rect'].y1 <= bottom + 1]
    if not boxes:
        return 0.0
    used = max(r.y1 for r in boxes) - top
    return max(0.0, min(1.0, used / (bottom - top)))


def main(argv=None):
    import pymupdf
    args = (argv if argv is not None else sys.argv[1:])
    if not args:
        print('usage: check_pdf.py <pdf>')
        return 2
    pdf = Path(args[0])
    doc = pymupdf.open(pdf)
    text = '\n'.join(pg.get_text() for pg in doc)
    fails = []
    if doc.page_count not in (3, 4):
        fails.append(f'page count {doc.page_count} not in 3–4')
    fills = [fill_ratio(pg, i, pymupdf) for i, pg in enumerate(doc)]
    for i, ratio in enumerate(fills[:-1], 1):
        if ratio < 0.5:
            fails.append(f'p{i} only {ratio:.0%} full')
    if not doc.page_count or not check_tiles(doc[0]):
        fails.append('cover requires six populated and aligned tiles (3 × 2) with correct directional rules')
    pages = [' '.join(pg.get_text().split()) for pg in doc]
    if not pages or DISCLOSURE not in pages[-1]:
        fails.append('full final-page disclosure missing')
    if len(pages) == len(REQUIRED):
        for i, (page, expected) in enumerate(zip(doc, REQUIRED), 1):
            lines = [' '.join(line.split()) for line in page.get_text().splitlines()]
            def at_heading(j, label):
                line = lines[j]
                if label == 'ΤΙ ΠΑΡΑΚΟΛΟΥΘΟΥΜΕ ΣΗΜΕΡΑ':
                    return any(' '.join(lines[j:j + n]) == label for n in (1, 2, 3))
                return line == label or (label != 'ΗΠΑ' and line.startswith(label + ' '))

            positions = []
            for label in expected:
                optional = label.startswith('OPTIONAL:')
                name = label.split(':', 1)[1] if optional else label
                pos = next((j for j in range(len(lines)) if at_heading(j, name)), -1)
                if pos >= 0 or not optional:
                    positions.append(pos)
            if not positions or min(positions) < 0 or positions != sorted(positions):
                fails.append(f'p{i} required sections missing or out of order')
    elif len(pages) == 3:
        lines = [' '.join(line.split()) for line in text.splitlines()]
        positions, missing = [], []
        for label in (name for group in REQUIRED for name in group):
            optional = label.startswith('OPTIONAL:')
            name = label.split(':', 1)[1] if optional else label
            def found(j, name=name):
                if name == 'ΤΙ ΠΑΡΑΚΟΛΟΥΘΟΥΜΕ ΣΗΜΕΡΑ':
                    return any(' '.join(lines[j:j + n]) == name for n in (1, 2, 3))
                return lines[j] == name or (name != 'ΗΠΑ' and lines[j].startswith(name + ' '))
            pos = next((j for j in range(len(lines)) if found(j)), -1)
            if pos < 0 and not optional:
                missing.append(name)
            elif pos >= 0:
                positions.append(pos)
        if missing or positions != sorted(positions):
            fails.append(f'3-page edition: required sections missing or out of order {missing}')
    body = ' '.join(page.replace(FOOTER, '', 1) for page in pages)
    if DISCLOSURE in pages[-1]:
        body = body.replace(DISCLOSURE, '', 1)
    hits = forbidden(body)
    if hits:
        fails.append(f'forbidden text: {hits}')
    if 'S&P;' in text:
        fails.append('unescaped ampersand in a label')
    if '—' not in text and 'μ.β.' not in text:
        fails.append('suspiciously empty numbering')
    for i, pg in enumerate(doc, 1):
        spans = [(pymupdf.Rect(s['bbox']), s['text']) for b in pg.get_text('dict')['blocks']
                 for l in b.get('lines', []) for s in l['spans'] if s['text'].strip()]
        if not any(re.fullmatch(r'(?:[^+]+\+)?CormorantGaramond.*-Medium', f[3]) for f in pg.get_fonts()):
            fails.append(f'p{i} missing Cormorant Garamond Medium')
        for r, t in spans:
            if r.x1 > 551.5 or r.x0 < 44.5:
                fails.append(f'p{i} overflow: {t[:28]!r} x={r.x0:.1f}..{r.x1:.1f}')
        for a in range(len(spans)):
            for b in range(a + 1, len(spans)):
                it = spans[a][0] & spans[b][0]
                if not it.is_empty and it.get_area() > 0.4 * min(spans[a][0].get_area(),
                                                                 spans[b][0].get_area()):
                    fails.append(f'p{i} overlap: {spans[a][1][:20]!r} / {spans[b][1][:20]!r}')
    if fails:
        print('CHECK FAILED')
        for f in fails[:20]:
            print(' -', f)
        return 1
    fill_note = ' · '.join(f'p{i + 1} {r:.0%}' for i, r in enumerate(fills))
    print(f'CHECK OK · {doc.page_count} pages · no overflow · no overlap · disclosure present · {fill_note}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
