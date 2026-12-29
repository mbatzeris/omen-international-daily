#!/usr/bin/env python3
"""Pre-send gate for an Omen daily edition.

    python areas/check_pdf.py outputs/2026-11-25/omen-daily-2026-11-25.pdf [--payload daily.json]

Exits non-zero and lists every violation; a clean run prints one line.
Structural checks: three/four pages, no forbidden strings, disclosure, escaped
ampersands, no span outside the horizontal/vertical frame, no overlapping spans.
When a payload JSON is supplied (or a sibling ``daily-<issue>.json`` exists), the
rendered PDF is also validated semantically against it: sections, prose, market
numbers, tiles/hero, chart values, calendar events, sources, dates, and the
absence of a false 'no scheduled events' claim.
"""
from __future__ import annotations

import html
import json
import re
import sys
import unicodedata
from pathlib import Path

from build_omen_daily import has_calendar_events, sanitize_payload_text
from make_daily import DISCLOSURE
from omen_brand import tile_bar_color
try:
    import overnight as overnight_rule
except ImportError:  # imported as part of the areas package in some replays
    from . import overnight as overnight_rule

FORBIDDEN = ('http', '#', '**', '|', '---', '_', 'Section', 'Insight', 'Chart Data', 'Table Data',
             'Primary Catalyst', 'Report date', 'Publication cutoff', 'Institutional', 'front month',
             'retrieved', 'observed', 'completed session close', 'validated',
             'baseline and current quote', 'επικυρωμένο δείγμα', 'δεν αποδίδεται', 'δεν ενεργοποιείται',
             'σύσταση', 'συστήνουμε', 'τιμή-στόχος', 'περιθώριο ανόδου', 'σημείο εισόδου',
             'αγοράστε', 'πουλήστε', 'θέση μας', 'αντίσταση', 'στήριξη', 'στόχος', 'κλειδί', 'stop',
             'δεν εντοπίστηκε', 'δεν βρέθηκε', 'δημοσιευμένη αιτία')
REQUIRED = (('ΤΟ ΘΕΜΑ ΤΗΣ ΗΜΕΡΑΣ', 'Η ΑΝΑΓΝΩΣΗ ΜΑΣ.', 'ΜΕ ΜΙΑ ΜΑΤΙΑ', 'ΤΙ ΠΑΡΑΚΟΛΟΥΘΟΥΜΕ ΣΗΜΕΡΑ', 'ΗΠΑ'),
            ('OPTIONAL:ΟΙΚΟΝΟΜΙΚΑ ΣΤΟΙΧΕΙΑ', 'Διάγραμμα 1', 'ΕΥΡΩΠΗ ΚΑΙ ΑΣΙΑ'),
            ('ΟΙ ΑΓΟΡΕΣ ΣΕ ΑΡΙΘΜΟΥΣ', 'Δείκτες μετοχών', 'ΕΜΠΟΡΕΥΜΑΤΑ, ΣΥΝΑΛΛΑΓΜΑ, ΟΜΟΛΟΓΑ'),
            ('Σημαντική γνωστοποίηση.',))
FOOTER = 'Πληροφοριακό σημείωμα — δεν αποτελεί επενδυτική συμβουλή ή σύσταση.'
FALSE_EMPTY = ('δεν εχει προγραμματιστει', 'δεν υπαρχει προγραμματισμενο γεγονος',
               'δεν υπαρχουν προγραμματισμενα γεγονοτα', 'κανενα προγραμματισμενο γεγονος',
               'no scheduled event', 'no scheduled events', 'no events scheduled')


def section_order_failures(text: str, page_count: int) -> list[str]:
    """All sections present and in document order; flowing pages may shift them."""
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
        return [f'{page_count}-page edition: required sections missing or out of order {missing}']
    return []


def folded(text):
    text = ''.join(c for c in unicodedata.normalize('NFD', text.casefold()) if not unicodedata.combining(c))
    return ' '.join(text.split())


def forbidden(text):
    clean = folded(text).replace(folded('αναβάθμισαν τη σύστασή τους'), '')
    hits = [w for w in FORBIDDEN if re.search(r'(?<!\w)' + re.escape(folded(w)) + r'(?!\w)', clean)
            if w not in ('http', '#', '**', '|', '---', '_')] + [w for w in ('http', '#', '**', '|', '---', '_') if w in clean]
    if overnight_rule.night_absence_phrase(text):
        hits.append('no-significant-overnight-moves phrase')
    return hits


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


def vertical_failures(doc, pymupdf) -> list[str]:
    """Body text must stay inside the vertical frame; header/footer furniture is separate."""
    fails = []
    for index, page in enumerate(doc):
        height = page.rect.height
        top = 96.6 if index == 0 else 65.4
        bottom = height - 51.0
        spans = [(pymupdf.Rect(s['bbox']), s['text']) for b in page.get_text('dict')['blocks']
                 for line in b.get('lines', []) for s in line['spans'] if s['text'].strip()]
        for rect, text in spans:
            if rect.y0 < -0.5 or rect.y1 > height + 0.5:
                fails.append(f'p{index + 1} vertical page overflow: {text[:24]!r} '
                             f'y={rect.y0:.1f}..{rect.y1:.1f}')
                continue
            if rect.y1 <= top + 0.25 or rect.y0 >= bottom - 0.25:
                continue  # header / footer furniture
            if rect.y0 < top - 1.0 or rect.y1 > bottom + 1.0:
                fails.append(f'p{index + 1} vertical frame overflow: {text[:24]!r} '
                             f'y={rect.y0:.1f}..{rect.y1:.1f}')
        for drawing in page.get_drawings():
            rect = drawing['rect']
            if rect.width >= page.rect.width - 1 and rect.height >= height - 1:
                continue  # full-page paper background
            if rect.y0 < -0.5 or rect.y1 > height + 0.5:
                fails.append(f'p{index + 1} vertical drawing overflow: y={rect.y0:.1f}..{rect.y1:.1f}')
    return fails


# ---------------------------------------------------------------- semantic payload


def _norm(value) -> str:
    text = html.unescape(str(value))
    return ' '.join(text.replace('\u00a0', ' ').split())


def _compact(value) -> str:
    return re.sub(r'\s+', '', _norm(value))


def discover_payload(pdf: Path) -> Path | None:
    match = re.search(r'omen-daily-(\d{4}-\d{2}-\d{2})\.pdf$', pdf.name)
    candidates = []
    if match:
        candidates.append(pdf.parent / f'daily-{match.group(1)}.json')
    if not match:
        candidates.extend(sorted(pdf.parent.glob('daily-*.json')))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _pct_text(value) -> str:
    number = float(value)
    if abs(number) < 0.005:
        return '0,00%'
    return f"{'−' if number < 0 else '+'}{abs(number):.2f}%".replace('.', ',')


def cover_kicker_failures(payload: dict) -> list[str]:
    """Semantic cover check: mixed regional venue dates must appear on the cover.

    A payload/PDF pair can be mutually consistent yet still print a misleading
    cover such as «ΕΥΡΩΠΗ 23/12» when European rows are dated both 23/12 and
    24/12. This gate checks the frozen venue_dates independently of the PDF.
    """
    kicker = _norm(payload.get('kicker') or '')
    venue_dates = payload.get('venue_dates')
    if not kicker or not isinstance(venue_dates, dict):
        return []
    fails = []
    groups = {
        'ΗΠΑ': ('^GSPC', '^IXIC', '^DJI', '^VIX'),
        'ΕΥΡΩΠΗ': ('^STOXX50E', '^GDAXI', '^FCHI', '^FTSE'),
    }
    segments = [seg.strip() for seg in kicker.split('·')]
    for region, symbols in groups.items():
        expected = set()
        for symbol in symbols:
            row = venue_dates.get(symbol)
            raw_date = row.get('date') if isinstance(row, dict) else None
            if isinstance(raw_date, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw_date):
                expected.add(f'{raw_date[8:10]}/{raw_date[5:7]}')
        if not expected:
            continue
        segment = next((seg for seg in segments if seg.startswith(region + ' ')), '')
        present = set(re.findall(r'\b\d{2}/\d{2}\b', segment))
        missing = sorted(expected - present)
        if not segment:
            fails.append(f'cover kicker missing {region} regional date')
        elif missing:
            fails.append(
                f'cover kicker {region} omits venue date(s) {", ".join(missing)}: {segment!r}')
    return fails


def semantic_failures(doc, payload: dict) -> list[str]:
    """Check the rendered PDF against the frozen payload's semantic content."""
    fails = []
    payload = sanitize_payload_text(payload)
    pages = [' '.join(page.get_text().split()) for page in doc]
    text = '\n'.join(page.get_text() for page in doc)
    full = _norm(text)
    compact = _compact(text)

    def present(token) -> bool:
        value = _norm(token)
        if not value or value in ('—', '–', '-'):
            return True
        if value in full:
            return True
        squeezed = _compact(value)
        return len(squeezed) >= 2 and squeezed in compact

    def require(label: str, token) -> None:
        if token is None:
            return
        if isinstance(token, str) and not token.strip():
            return
        if not present(token):
            fails.append(f'payload mismatch: {label} missing from PDF: {_norm(token)[:70]!r}')

    def require_row(label: str, row) -> None:
        if not isinstance(row, (list, tuple)):
            return
        for column, cell in enumerate(row):
            if _norm(cell):
                require(f'{label}[{column}]', cell)

    # Dates and issue metadata
    issue = payload.get('issue_date')
    if isinstance(issue, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', issue):
        year, month, day = issue.split('-')
        greek_date = f'{day}/{month}/{year}'
        compact_header = _compact(f'ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ · ΗΜΕΡΗΣΙΑ · {greek_date}')
        if compact_header not in compact:
            fails.append(f'date mismatch: issue header {greek_date} missing from PDF')
        for page_index, page_text in enumerate(pages[1:], 2):
            if compact_header not in _compact(page_text):
                fails.append(f'date mismatch: issue header {greek_date} missing from p{page_index}')
        title = _norm(doc.metadata.get('title', ''))
        if greek_date not in title:
            fails.append(f'date mismatch: PDF title lacks issue date {greek_date}')
    require('compile_line', payload.get('compile_line'))
    require('kicker', payload.get('kicker'))
    for message in cover_kicker_failures(payload):
        fails.append(message)
    require('masthead_date', payload.get('masthead_date'))
    require('data_line', payload.get('data_line'))

    # Sections and prose
    for field in ('theme_label', 'headline', 'us_head', 'eu_head', 'comm_head'):
        require(field, payload.get(field))
    reading = payload.get('reading') or []
    for pair in reading if isinstance(reading, list) else []:
        if isinstance(pair, (list, tuple)):
            for part in pair[:2]:
                require('reading', part)
        elif isinstance(pair, str):
            require('reading', pair)
    for field in ('us_paras', 'eu_para', 'asia_para', 'comm_para', 'econ_para', 'overnight'):
        value = payload.get(field)
        if isinstance(value, list):
            for index, para in enumerate(value):
                require(f'{field}[{index}]', para)
        elif isinstance(value, str):
            require(field, value)
    overnight_text = _norm(payload.get('overnight') or '')
    for index, mover in enumerate(payload.get('overnight_movers') or []):
        if not isinstance(mover, dict):
            continue
        label = _norm(mover.get('label') or '')
        if label:
            require(f'overnight_movers[{index}].label', label)
            if overnight_text.count(label) != 1:
                fails.append(f'overnight required mover {label} must appear once in overnight text')
        try:
            magnitude = f'{abs(float(mover.get("pct"))):.2f}'.replace('.', ',') + '%'
        except (TypeError, ValueError):
            magnitude = ''
        if magnitude:
            require(f'overnight_movers[{index}].pct', magnitude)
            if magnitude not in overnight_text:
                fails.append(f'overnight required mover {label} missing measurement {magnitude}')
    if payload.get('econ'):
        require('econ_section', 'ΟΙΚΟΝΟΜΙΚΑ ΣΤΟΙΧΕΙΑ')
        require('econ_head', payload.get('econ_head'))
    if payload.get('sectors_us'):
        require('sectors_us_section', 'Διάγραμμα 1')
    if payload.get('sectors_eu'):
        require('sectors_eu_section', 'Διάγραμμα 2')

    # Market numbers: index and commodities/FX/rates tables
    for index, row in enumerate(payload.get('index_rows') or []):
        require_row(f'index_rows[{index}]', row)
    for index, row in enumerate(payload.get('comm_rows') or []):
        require_row(f'comm_rows[{index}]', row)
    for label in ('comm_close_label', 'comm_prev_label'):
        require(label, payload.get(label))

    # Hero
    hero = payload.get('hero') or {}
    if isinstance(hero, dict):
        for key in ('value', 'day', 'label', 'ytd'):
            require(f'hero.{key}', hero.get(key))
        third, third_label = hero.get('third_value', '—'), hero.get('third_label', '')
        low = payload.get('spx_day_low')
        if isinstance(low, dict) and low:
            pct = low.get('pct')
            if pct in (None, ''):
                value, prior = low.get('value'), low.get('prior_close')
                if value not in (None, '') and prior not in (None, '', 0):
                    pct = (float(value) / float(prior) - 1) * 100
            try:
                if pct not in (None, '') and float(pct) <= -2:
                    third, third_label = _pct_text(pct), 'ΧΑΜΗΛΟ ΗΜΕΡΑΣ'
            except (TypeError, ValueError):
                pass
        require('hero.third', third)
        require('hero.third_label', third_label)

    # Tiles
    for index, tile in enumerate(payload.get('tiles') or []):
        if isinstance(tile, dict):
            for key in ('label', 'value', 'change', 'note'):
                require(f'tiles[{index}].{key}', tile.get(key))

    # Economic actuals table
    for index, row in enumerate(payload.get('econ') or []):
        require_row(f'econ[{index}]', row)

    # Sector charts
    for field in ('sectors_us', 'sectors_eu'):
        for index, item in enumerate(payload.get(field) or []):
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                require(f'{field}[{index}].name', item[0])
                try:
                    require(f'{field}[{index}].pct', _pct_text(item[1]))
                except (TypeError, ValueError):
                    require(f'{field}[{index}].pct', item[1])
    require('sector_us_caption', payload.get('sector_us_caption') if payload.get('sectors_us') else '')
    require('sector_eu_caption', payload.get('sector_eu_caption') if payload.get('sectors_eu') else '')

    # Watch band
    for index, item in enumerate(payload.get('watch') or []):
        if isinstance(item, (list, tuple)):
            for column, cell in enumerate(item[:2]):
                require(f'watch[{index}][{column}]', cell)

    # Sources
    for field in ('index_source', 'comm_source', 'data_line'):
        require(field, payload.get(field))
    if payload.get('econ'):
        require('econ_source', payload.get('econ_source'))
    if payload.get('sectors_us'):
        require('sector_us_source', payload.get('sector_us_source'))
    if payload.get('sectors_eu'):
        require('sector_eu_source', payload.get('sector_eu_source'))

    # Calendar: canonical forward rows or reviewed fallback rows
    forward_rows = payload.get('forward_rows') or []
    calendar_rows = payload.get('calendar_rows') or []
    calendar_status = payload.get('calendar_status')
    has_events = bool(forward_rows or calendar_rows)
    if has_events or calendar_status in ('empty_verified', 'unavailable'):
        require('calendar_section', 'ΗΜΕΡΟΛΟΓΙΟ')
        calendar_at = _norm(text).find('ΗΜΕΡΟΛΟΓΙΟ')
        disclosure_at = _norm(text).find('Σημαντική γνωστοποίηση.')
        if calendar_at >= 0 and disclosure_at >= 0 and calendar_at > disclosure_at:
            fails.append('calendar section appears after the disclosure')
    if forward_rows:
        require('forward_source', payload.get('forward_source'))
        for index, row in enumerate(forward_rows):
            require_row(f'forward_rows[{index}]', row)
    elif calendar_rows:
        require('calendar_source', payload.get('calendar_source'))
        for index, row in enumerate(calendar_rows):
            require_row(f'calendar_rows[{index}]', row)
    clean = folded(text)
    false_empty = [phrase for phrase in FALSE_EMPTY if folded(phrase) in clean]
    if has_events and false_empty:
        fails.append(f'false empty calendar claim despite reviewed events: {false_empty}')
    if not has_events and calendar_status in ('empty_verified', 'unavailable'):
        if calendar_status == 'empty_verified':
            if not present('Κανένα προγραμματισμένο γεγονός.'):
                fails.append('verified empty calendar must say there are no scheduled events')
        else:
            if not any(term in clean for term in ('δεν ειναι διαθεσιμο', 'μη διαθεσιμο')):
                fails.append('unavailable calendar must state that the calendar is unavailable')
            if false_empty:
                fails.append(f'false empty calendar claim despite unavailable sources: {false_empty}')

    return fails


def main(argv=None):
    import pymupdf
    args = list(argv if argv is not None else sys.argv[1:])
    payload_arg = None
    if '--payload' in args:
        index = args.index('--payload')
        if index + 1 >= len(args):
            print('usage: check_pdf.py <pdf> [--payload <daily.json>]')
            return 2
        payload_arg = Path(args[index + 1])
        del args[index:index + 2]
    if not args:
        print('usage: check_pdf.py <pdf> [--payload <daily.json>]')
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
    if len(pages) >= 3:
        fails.extend(section_order_failures(text, len(pages)))
    fails.extend(vertical_failures(doc, pymupdf))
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

    payload_path = payload_arg or discover_payload(pdf)
    semantic_checked = False
    if payload_path is not None:
        try:
            payload = json.loads(payload_path.read_text(encoding='utf-8'))
            if not isinstance(payload, dict):
                raise ValueError('payload JSON must be an object')
        except (OSError, ValueError) as exc:
            fails.append(f'payload unreadable: {payload_path}: {exc}')
        else:
            semantic_checked = True
            fails.extend(semantic_failures(doc, payload))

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
    semantic_note = ' · semantic payload OK' if semantic_checked else ''
    print(f'CHECK OK · {doc.page_count} pages · no overflow · no overlap · disclosure present · {fill_note}{semantic_note}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
