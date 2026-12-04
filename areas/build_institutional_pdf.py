"""Render a complete, sourced nine-section institutional Markdown report as Omen PDF.

CLI: python areas/build_institutional_pdf.py INPUT.md OUTPUT.pdf
This is a presentation/structural gate, not a market-data retrieval or independent
verification service. Upstream must audit provider observations and source URLs.
Required metadata: Report Date (ISO), Sessions Covered, Publication Cutoff,
Primary Catalyst. Sections use ``## 1. ...`` through ``## 9. ...``; required
chart/table subsection titles follow the canonical prompt. Every table/chart
must be followed immediately (ignoring blank lines) by a non-placeholder
``Source: ...`` line. Table 2.1 additionally requires Prior Year Close,
Baseline Date and Observation Date columns for auditable YTD and close gates.
Chart observations require explicit dates. No fallback values are generated.
"""
import argparse
import calendar
import math
import re
import sys
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape
from pathlib import Path

from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import BaseDocTemplate, CondPageBreak, Frame, Image, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
FONTS = Path('/home/manolisb/Projects/Reports/Morning-Briefing-v05/fonts')
for name, filename in [('LitR', 'Literata-Regular.ttf'), ('LitB', 'Literata-Bold.ttf'),
                       ('IntR', 'Inter-Regular.ttf'), ('IntB', 'Inter-Bold.ttf')]:
    pdfmetrics.registerFont(TTFont(name, str(FONTS / filename)))
pdfmetrics.registerFontFamily('IntR', normal='IntR', bold='IntB')
pdfmetrics.registerFontFamily('LitR', normal='LitR', bold='LitB')
BG, INK, NAVY = map(HexColor, ('#FAF7F1', '#1B2740', '#1E3A5F'))
GOLD, MUTED, GRID = map(HexColor, ('#A8841F', '#5A5A5A', '#E5DECF'))
SERIES_GREY = HexColor('#6B7A8D')
COMPARE_GREY = HexColor('#9AA3B0')
BAND, GREEN, RED = map(HexColor, ('#EFE8D8', '#1D7A4C', '#B3372F'))
WHITE = HexColor('#FFFFFF')
W, H = A4
M, CW = 40, W - 80
INDEX_NAMES = ('S&P 500', 'NASDAQ Composite', 'Dow Jones Industrial', 'DAX (Germany)', 'CAC 40 (France)', 'FTSE 100 (UK)')
US_SECTORS = ('Energy', 'Materials', 'Industrials', 'Consumer Discretionary', 'Consumer Staples', 'Health Care', 'Financials', 'Information Technology', 'Communication Services', 'Utilities', 'Real Estate')
EU_SECTORS = ('Technology', 'Banks', 'Insurance', 'Industrials', 'Health Care', 'Utilities', 'Energy', 'Basic Resources', 'Retail', 'Travel & Leisure')
TENORS = ('3\u039c', '2\u0395', '5\u0395', '10\u0395', '30\u0395')
MATURITY = (0.25, 2, 5, 10, 30)
REQUIRED = {2: ('Table 2.1',), 3: ('3.2 Chart Data', '3.3 Chart Data'),
            4: ('4.2 Chart Data', '4.3 Chart Data'), 5: ('Table 5.1', 'Table 5.2'),
            6: ('6.2 Chart Data',), 7: ('7.2 Table Data',)}


def style(name, font, size, leading, color=INK, **kwargs):
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading, textColor=color, **kwargs)


KICK = style('kicker', 'IntB', 7.4, 11, GOLD)
HEAD = style('heading', 'LitB', 21, 28)
SECTION = style('section', 'LitB', 14, 20, NAVY)
SUB = style('subheading', 'LitB', 10.5, 15, NAVY)
BODY = style('body', 'IntR', 8.3, 13.5, spaceAfter=7)
COVER_BODY = style('coverbody', 'IntR', 8.0, 12.7, spaceAfter=6)
CALLOUT = style('callout', 'LitB', 12.5, 17.5, color=NAVY)
SOURCE = style('source', 'IntR', 6.8, 10, MUTED, spaceAfter=10)


def rich(text):
    escaped = escape(text.strip())
    escaped = re.sub(r'\[([^\]]+)\]\((https?://[^\s)]+)\)', r'<link href="\2" color="#1E3A5F"><u>\1</u></link>', escaped)
    return re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', escaped)


def require_text(value, context):
    if not value or re.search(r'(?i)\b(?:N/?A|TBD|unknown|placeholder|null|none)\b|\[e\.g\.', value):
        raise ValueError(f'{context}: missing or placeholder value')
    return value.strip()


def day(value, context):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value.strip()):
        raise ValueError(f'{context}: expected ISO date YYYY-MM-DD')
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f'{context}: invalid date') from exc


def number(value, context, percent=False):
    raw = require_text(value, context).replace(',', '').replace('−', '-').replace('–', '-')
    if percent:
        if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?%', raw):
            raise ValueError(f'{context}: expected a percent')
        raw = raw[:-1]
    elif not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', raw):
        raise ValueError(f'{context}: expected a number')
    try:
        n = Decimal(raw)
        if not n.is_finite():
            raise ValueError(f'{context}: non-finite number')
        return n
    except InvalidOperation as exc:
        raise ValueError(f'{context}: invalid number') from exc


def parse_table(lines, start, context):
    rows = []
    i = start
    while i < len(lines) and lines[i].strip().startswith('|'):
        raw = lines[i].strip().strip('|')
        cells = [v.strip() for v in raw.split('|')]
        if not all(re.fullmatch(r':?-{3,}:?', c) for c in cells):
            rows.append(cells)
        i += 1
    if len(rows) < 2 or len(set(map(len, rows))) != 1 or len(set(rows[0])) != len(rows[0]):
        raise ValueError(f'{context}: missing, ragged or duplicate-header table')
    for row in rows:
        for value in row:
            require_text(value, context + ' cell')
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines) or not lines[i].strip().startswith('Source:'):
        raise ValueError(f'{context}: source line required immediately after table')
    source = require_text(lines[i].split(':', 1)[1], context + ' source')
    if source.startswith('[') or source.lower().startswith(('e.g.', 'example')):
        raise ValueError(f'{context}: placeholder source')
    return rows, 'Source: ' + source, i + 1


META_ALIASES = {
    'Ημερομηνία αναφοράς': 'Report Date',
    'Ημερομηνία Αναφοράς': 'Report Date',
    'Συνεδριάσεις': 'Sessions Covered',
    'Συνεδριάσεις που καλύπτονται': 'Sessions Covered',
    'Συνεδρίαση που καλύπτεται': 'Sessions Covered',
    'Συνεδρίαση': 'Sessions Covered',
    'Αποκοπή δημοσίευσης': 'Publication Cutoff',
    'Cut-off δημοσίευσης': 'Publication Cutoff',
    'Cutoff δημοσίευσης': 'Publication Cutoff',
    'Ώρα αποκοπής': 'Publication Cutoff',
    'Κύριος καταλύτης': 'Primary Catalyst',
}

_GREEK_WEEKDAYS = ('Δευτέρα', 'Τρίτη', 'Τετάρτη', 'Πέμπτη', 'Παρασκευή', 'Σάββατο', 'Κυριακή')
_ENGLISH_WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


def _iso_dates(value: str) -> str:
    """Rewrite dd/mm/yyyy (and dd-mm-yyyy) tokens as ISO while keeping the rest."""
    # Day ranges first: "16–20/11/2026" -> "2026-11-16 – 2026-11-20".
    value = re.sub(
        r'\b(\d{1,2})\s*[–-]\s*(\d{1,2})/(\d{1,2})/(\d{4})\b',
        lambda m: (f"{m.group(4)}-{int(m.group(3)):02d}-{int(m.group(1)):02d} – "
                   f"{m.group(4)}-{int(m.group(3)):02d}-{int(m.group(2)):02d}"),
        value)

    def swap(match):
        day_, month_, year_ = match.group(1), match.group(2), match.group(3)
        return f'{year_}-{int(month_):02d}-{int(day_):02d}'
    return re.sub(r'\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b', swap, value)


def normalize_meta(raw: dict) -> dict:
    """Accept Greek or emphasised metadata labels and non-ISO dates."""
    meta = {}
    for key, value in raw.items():
        key = key.strip().strip('*').strip().rstrip(':').strip()
        key = META_ALIASES.get(key, key)
        value = value.strip().strip('*').strip()
        for weekday in _GREEK_WEEKDAYS + _ENGLISH_WEEKDAYS:
            if value.startswith(weekday):
                value = value[len(weekday):].lstrip(' ,')
        value = _iso_dates(value)
        value = re.sub(r'^[,\s]*(?:' + '|'.join(_GREEK_WEEKDAYS + _ENGLISH_WEEKDAYS) + r')\s*$', '', value)
        value = re.sub(r',\s*(?:' + '|'.join(_GREEK_WEEKDAYS + _ENGLISH_WEEKDAYS) + r')\s*$', '', value)
        meta[key] = value
    return meta


def parse(text):
    lines = text.splitlines()
    # Models often bold a table label; the renderer needs the subsection heading.
    lines = [re.sub(r'^\*\*((?:Table|Πίνακας|ΠΙΝΑΚΑΣ|Διάγραμμα|ΔΙΑΓΡΑΜΜΑ)\s+[\d.]+.*?)\*\*\s*$', r'### \1', line) for line in lines]
    lines = [re.sub(r'^### (Πίνακας|ΠΙΝΑΚΑΣ)\b', '### Table', line) for line in lines]
    lines = [re.sub(r'^### (Διάγραμμα|ΔΙΑΓΡΑΜΜΑ)\b', '### Chart', line) for line in lines]
    if not lines or not lines[0].startswith('# '):
        raise ValueError('Missing report title')
    title = require_text(lines[0][2:], 'title')
    meta = {}
    for line in lines[1:]:
        if line.startswith('## '):
            if meta:
                break
            continue
        clean = line.replace('**', '').strip()
        if ': ' in clean:
            key, value = clean.split(': ', 1)
            meta[key] = require_text(value, key)
    meta = normalize_meta(meta)
    for key in ('Report Date', 'Sessions Covered', 'Publication Cutoff', 'Primary Catalyst'):
        if key not in meta:
            raise ValueError(f'Missing metadata: {key}')
    report_date = day(meta['Report Date'], 'Report Date')
    if report_date.weekday() > 4:
        raise ValueError('Report Date must be a weekday completed session')
    sessions_ok = re.search(r'\b(?:close|completed)\b', meta['Sessions Covered'], re.I) \
        or re.search(r'κλείσιμο|ολοκληρωμέν', meta['Sessions Covered'], re.I)
    if not sessions_ok or report_date.isoformat() not in meta['Sessions Covered']:
        raise ValueError('Sessions Covered must identify completed report-date closes')
    cutoff_dates = re.findall(r'\d{4}-\d{2}-\d{2}', meta['Publication Cutoff'])
    if not cutoff_dates or max(cutoff_dates) < report_date.isoformat():
        raise ValueError('Publication Cutoff must be dated on or after the Report Date')
    sections = []
    for line in lines[1:]:
        match = re.match(r'^## (\d+)\.\s+(.+)$', line)
        if match:
            sections.append({'num': int(match[1]), 'title': require_text(match[2], 'section title'), 'lines': []})
        elif sections:
            sections[-1]['lines'].append(line)
    if [s['num'] for s in sections] != list(range(1, 10)):
        raise ValueError('Expected nine numbered sections in order')
    tables = {}
    for section in sections:
        current = ''
        content = section['lines']
        i = 0
        section_tables = 0
        while i < len(content):
            line = content[i].strip()
            if line.startswith('### '):
                current = line[4:].strip()
            elif line.startswith('|'):
                if not current:
                    raise ValueError(f'Section {section["num"]}: table needs subsection heading')
                key = (section['num'], current)
                if key in tables:
                    raise ValueError(f'Duplicate table: {current}')
                rows, source, i = parse_table(content, i, current)
                tables[key] = (rows, source)
                section_tables += 1
                continue
            i += 1
        if section['num'] != 2 and not any(x.strip() and not x.strip().startswith(('#', '|', 'Source:', '- ')) for x in content):
            raise ValueError(f'Section {section["num"]}: narrative required')
        # Every section attributes its numbers, including a forward-looking outlook.
        if not any('Source:' in x for x in content):
            raise ValueError(f'Section {section["num"]}: source line required')
    for section_num, terms in REQUIRED.items():
        for term in terms:
            matches = [key for key in tables if key[0] == section_num and key[1].startswith(term)]
            if len(matches) != 1:
                raise ValueError(f'Section {section_num}: requires exactly one {term} table')
    return title, meta, report_date, sections, tables


def table_named(tables, section, prefix):
    return next(v for (n, title), v in tables.items() if n == section and title.startswith(prefix))


def columns(rows, required, context):
    missing = set(required) - set(rows[0])
    if missing:
        raise ValueError(f'{context}: missing columns {sorted(missing)}')
    return [{h: val for h, val in zip(rows[0], row)} for row in rows[1:]]


def validate_indices(rows, report_date):
    friday = report_date.weekday() == 4
    headers = ['Asset', 'Current Price', 'Daily Change (%)', 'YTD Performance (%)', 'Prior Year Close', 'Baseline Date', 'Observation Date']
    if friday:
        headers.append('Weekly Change (%)')
    elif 'Weekly Change (%)' in rows[0]:
        raise ValueError('Weekly index column is Friday-only')
    records = columns(rows, headers, 'Table 2.1')
    if [r['Asset'] for r in records] != list(INDEX_NAMES):
        raise ValueError('Table 2.1: exactly six canonical indices in order required')
    for r in records:
        name = r['Asset']
        level = number(r['Current Price'], name + ' close')
        baseline = number(r['Prior Year Close'], name + ' baseline')
        if baseline <= 0 or level <= 0:
            raise ValueError(name + ': non-positive close/baseline')
        observed = day(r['Observation Date'], name + ' observation')
        if observed != report_date:
            raise ValueError(name + ': mixed/stale close date')
        baseline_date = day(r['Baseline Date'], name + ' baseline date')
        if baseline_date.year != report_date.year - 1 or baseline_date.month != 12 or baseline_date.day < 27 or baseline_date.weekday() > 4:
            raise ValueError(name + ': baseline must be a prior-year final trading close')
        number(r['Daily Change (%)'], name + ' daily', True)
        if friday:
            number(r['Weekly Change (%)'], name + ' weekly', True)
        ytd = number(r['YTD Performance (%)'], name + ' YTD', True)
        computed = ((level / baseline - 1) * 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        if computed != ytd.quantize(Decimal('.01'), rounding=ROUND_HALF_UP):
            raise ValueError(name + ': YTD inconsistent with supplied baseline/current close')
    return records


def validate_series(rows, report_date, label):
    records = columns(rows, ('Date', 'Close', 'Observation Date'), label)
    dates = [day(r['Date'], label + ' date') for r in records]
    expected = [report_date - timedelta(days=n) for n in range(report_date.weekday(), -1, -1)]
    if dates != expected:
        raise ValueError(label + ': missing or non-chronological weekday closes')
    for r in records:
        if day(r['Observation Date'], label) != report_date or number(r['Close'], label + ' close') <= 0:
            raise ValueError(label + ': mixed date or invalid close')
    return records


def validate_sectors(rows, report_date, expected, label):
    records = columns(rows, ('Sector', 'Weekly Change (%)', 'Observation Date'), label)
    if len(records) != len(expected) or set(r['Sector'] for r in records) != set(expected):
        raise ValueError(label + f': require exactly {len(expected)} unique named sectors')
    for r in records:
        if day(r['Observation Date'], label) != report_date:
            raise ValueError(label + ': mixed observation dates')
        number(r['Weekly Change (%)'], label + ' return', True)
    return records


def validate_curve(rows, report_date):
    if len(rows[0]) != 3 or rows[0][0] != 'Maturity':
        raise ValueError('Yield curve: maturity and exactly two dated yield columns required')
    dates = []
    for header in rows[0][1:]:
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) Yield \(%\)', header)
        if not match:
            raise ValueError('Yield curve: two fully dated percent headers required')
        dates.append(day(match[1], 'Yield curve header'))
    if dates[0] != report_date or not 25 <= (dates[0] - dates[1]).days <= 35:
        raise ValueError('Yield curve: report date and roughly one month prior required')
    if len(rows) != 6 or [r[0] for r in rows[1:]] != list(TENORS):
        raise ValueError('Yield curve: exactly 3M/2Y/5Y/10Y/30Y required')
    for row in rows[1:]:
        for val in row[1:]:
            number(val, 'Yield curve ' + row[0], True)
    return dates


def validate_cross(rows, report_date, label):
    fields = ['Asset', 'Unit', 'Close', 'Daily Change (%)', 'Observation Date']
    if report_date.weekday() == 4:
        fields.append('Weekly Change (%)')
    elif 'Weekly Change (%)' in rows[0]:
        raise ValueError(label + ': weekly column is Friday-only')
    records = columns(rows, fields, label)
    if len(records) < 1 or len(set(r['Asset'] for r in records)) != len(records):
        raise ValueError(label + ': empty or duplicate asset roster')
    for r in records:
        if day(r['Observation Date'], label) != report_date:
            raise ValueError(label + ': mixed close date')
        number(r['Close'], label + ' close')
        number(r['Daily Change (%)'], label + ' daily', True)
        if report_date.weekday() == 4:
            number(r['Weekly Change (%)'], label + ' weekly', True)
    return records


def validate(tables, sections, report_date):
    result = {'indices': validate_indices(table_named(tables, 2, 'Table 2.1')[0], report_date)}
    for region, section, series_key, sector_key, sectors in (
        ('us', 3, '3.2 Chart Data', '3.3 Chart Data', US_SECTORS),
        ('eu', 4, '4.2 Chart Data', '4.3 Chart Data', EU_SECTORS)):
        result[region + '_series'] = validate_series(table_named(tables, section, series_key)[0], report_date, series_key)
        result[region + '_sectors'] = validate_sectors(table_named(tables, section, sector_key)[0], report_date, sectors, sector_key)
        content = '\n'.join(sections[section - 1]['lines'])
        if not all(re.search(r'(?m)^#### Insight ' + str(i) + r'\b', content) for i in range(1, 5)):
            raise ValueError(f'Section {section}: four distinct insight cards required')
    for key in ('Table 5.1', 'Table 5.2'):
        validate_cross(table_named(tables, 5, key)[0], report_date, key)
    result['curve_dates'] = validate_curve(table_named(tables, 6, '6.2 Chart Data')[0], report_date)
    macro = table_named(tables, 7, '7.2 Table Data')[0]
    columns(macro, ('Event', 'Period', 'Previous', 'Consensus Expected', 'Actual', 'Unit', 'Source'), 'Economic indicators')
    return result


def chrome(c, doc):
    c.saveState()
    c.setFillColor(BG)
    c.rect(0, 0, W, H, fill=1, stroke=0)
    c.setStrokeColor(GRID)
    c.line(M, 46, W-M, 46)
    c.setFillColor(MUTED)
    c.setFont('IntR', 6.4)
    c.drawString(M, 34, 'Omen Finance · Institutional Market Report · dated closes')
    c.drawString(M, 23, 'Sources and comparison basis appear with each table/chart · Not investment advice')
    c.drawRightString(W-M, 34, f'Page {doc.page}')
    c.setFillColor(GOLD)
    c.setFont('IntB', 7)
    if doc.page > 1:
        c.drawRightString(W-M, H-27, 'INSTITUTIONAL MARKETS')
    c.restoreState()


def gr_cell(value):
    """Render machine-format numbers with Greek separators and a typographic minus."""
    text = value.strip()
    if not re.fullmatch(r'[+\-\u2212]?\d[\d.,]*(%|\s?\u03bc\.\u03b2\.)?', text):
        return value
    sign = ''
    if text[0] in '+-\u2212':
        sign = '\u2212' if text[0] in '-\u2212' else '+'
        text = text[1:]
    suffix = ''
    m = re.search(r'(%|\s?\u03bc\.\u03b2\.)$', text)
    if m:
        suffix, text = m.group(1), text[:m.start()]
    if ',' in text and '.' in text:              # 7,237.17 -> 7.237,17
        text = text.replace(',', '@').replace('.', ',').replace('@', '.')
    elif ',' in text:                            # 5,608,530 English thousands
        if re.fullmatch(r'\d{1,3}(,\d{3})+', text):
            text = text.replace(',', '.')
    elif '.' in text:                            # 4.37 machine decimal
        if re.fullmatch(r'\d+(\.\d{1,4})?', text):
            text = text.replace('.', ',')
    return sign + text + suffix


def matrix(rows, widths=None):
    count = len(rows[0]); widths = widths or [CW / count] * count
    cells = []
    for j, row in enumerate(rows):
        formatted = []
        for i, value in enumerate(row):
            value = gr_cell(value) if isinstance(value, str) else value
            negative = value.startswith(('-', '−', '–')) and '%' in value
            positive = value.startswith('+') and '%' in value
            col = WHITE if j == 0 else RED if negative else GREEN if positive else INK
            ps = style(f'cell{j}_{i}', 'IntB' if j == 0 or i == 0 else 'IntR', 6.8 if count > 5 else 7.4, 10, col,
                       alignment=TA_RIGHT if i and (re.match(r'^[+−–-]?[\d,.]', value) or value.endswith('%')) else 0)
            formatted.append(Paragraph(rich(value), ps))
        cells.append(formatted)
    t = Table(cells, colWidths=widths, repeatRows=1, hAlign='LEFT')
    t.setStyle(TableStyle([('BACKGROUND', (0,0), (-1,0), NAVY),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [WHITE, HexColor('#F6F1E6')]),
        ('LINEBELOW', (0,0), (-1,0), 1.4, GOLD), ('LINEBELOW', (0,1), (-1,-1), .4, GRID),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'), ('LEFTPADDING', (0,0), (-1,-1), 7),
        ('RIGHTPADDING', (0,0), (-1,-1), 7), ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6)]))
    return t


def index_groups(records, report_date, source):
    parts = []
    for label, group in [('U.S.', records[:3]), ('Europe', records[3:])]:
        rows = [['Index', 'Close', 'Daily %'] + (['Weekly %'] if report_date.weekday() == 4 else []) + ['YTD %']]
        for r in group:
            level = number(r['Current Price'], 'index level').quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
            rows.append([r['Asset'], f'{level:,.2f}', r['Daily Change (%)']] + ([r['Weekly Change (%)']] if report_date.weekday() == 4 else []) + [r['YTD Performance (%)']])
        widths = ([171, 107, 77, 77, CW-432] if report_date.weekday() == 4 else [183, 124, 100, CW-407])
        parts.append(KeepTogether([Paragraph(f'{label.upper()} · {report_date.isoformat()} · completed session close', KICK),
                                   matrix(rows, widths),
                                   Paragraph(rich(source + ' · YTD: prior-year final trading close; baseline and current quote validated.'), SOURCE)]))
        parts.append(Spacer(1, 8))
    return parts


def gr_num(value, dp=2):
    text = f'{value:,.{dp}f}'
    return text.replace(',', '\u00a7').replace('.', ',').replace('\u00a7', '.')


def line_chart(rows, label, series=None, colour=None):
    colour = colour or NAVY
    if series and len(series) >= 3:
        rows = [['Date', 'Close']] + [[d, f'{c:.2f}'] for d, c in series]
    values = [float(number(r[1], label)) for r in rows[1:]]
    d = Drawing(CW, 147)
    left, right, low, high = 56, CW-24, 32, 125
    minimum, maximum = min(values), max(values)
    span = maximum-minimum or 1
    points = []
    for i, (row, val) in enumerate(zip(rows[1:], values)):
        x = left + i * (right-left) / max(len(values)-1, 1)
        y = low + (val-minimum) / span * (high-low)
        points.append((x,y))
        d.add(Circle(x,y,3.4 if i==len(values)-1 else 2.6, fillColor=GOLD if i==len(values)-1 else colour, strokeColor=colour))
        d.add(String(x, 13, row[0][8:10]+'/'+row[0][5:7], fontName='IntR', fontSize=7, textAnchor='middle', fillColor=INK))
        label_y = y - 12 if (i == 0 and val == maximum) else y + 8
        d.add(String(x, label_y, gr_num(val), fontName='IntB', fontSize=6.8, textAnchor='middle', fillColor=NAVY))
    for a,b in zip(points, points[1:]):
        d.add(Line(*a,*b,strokeColor=colour,strokeWidth=2))
    d.add(String(CW-10, 135, 'Close · index points', fontName='IntR', fontSize=7, textAnchor='end', fillColor=MUTED))
    return d


def sector_chart(rows):
    d = Drawing(CW, 21 + 11*20)
    mid = 330
    d.add(Line(mid, 8, mid, 229, strokeColor=GRID))
    values = [float(number(row[1], 'sector', True)) for row in rows[1:]]
    scale = 120 / (max(map(abs, values)) or 1)
    for i, (row,val) in enumerate(zip(rows[1:], values)):
        y = 217 - i*20
        d.add(String(4, y, row[0], fontName='IntR', fontSize=7, fillColor=INK))
        width = max(2, abs(val)*scale)
        d.add(Rect(mid if val >= 0 else mid-width,y-1,width,9,fillColor=GREEN if val>=0 else RED,strokeColor=None))
        d.add(String(CW-10,y,gr_cell(row[1]),fontName='IntB',fontSize=7,textAnchor='end',fillColor=GREEN if val>=0 else RED))
    return d


def curve_chart(rows, dates):
    a = [float(number(row[1], 'curve', True)) for row in rows[1:]]
    b = [float(number(row[2], 'curve', True)) for row in rows[1:]]
    low = min(a+b)-.15; high = max(a+b)+.15
    d = Drawing(CW, 182)
    left,right,bottom,top=42,CW-22,32,146
    def xy(maturity,val):
        return (left + math.log(maturity/.25)/math.log(30/.25)*(right-left), bottom+(val-low)/(high-low)*(top-bottom))
    for vals,col,dash in ((b,COMPARE_GREY,[3,2]),(a,NAVY,None)):
        pts = [xy(m,v) for m,v in zip(MATURITY,vals)]
        for p,q in zip(pts,pts[1:]):
            d.add(Line(*p,*q,strokeColor=col,strokeWidth=2,strokeDashArray=dash))
        for p,val in zip(pts,vals):
            d.add(Circle(*p,2.6,fillColor=(GOLD if col is NAVY else COMPARE_GREY),strokeColor=col))
            d.add(String(p[0],p[1]+(8 if col is COMPARE_GREY else -12),gr_num(val)+'%',fontName='IntB',fontSize=6.5,textAnchor='middle',fillColor=(COMPARE_GREY if col is COMPARE_GREY else NAVY)))
    for tenor,maturity in zip(TENORS,MATURITY):
        d.add(String(xy(maturity,low)[0],14,tenor,fontName='IntB',fontSize=7,textAnchor='middle',fillColor=INK))
    d.add(String(0,166,'Yield (%) · logarithmic maturity axis',fontName='IntR',fontSize=7,fillColor=MUTED))
    d.add(String(0,178,'\u039a\u03b1\u03bc\u03c0\u03cd\u03bb\u03b7 \u03b1\u03c0\u03bf\u03b4\u03cc\u03c3\u03b5\u03c9\u03bd \u2014 \u03c3\u03cd\u03b3\u03ba\u03c1\u03b9\u03c3\u03b7 \u03bc\u03b5 '+dates[1].isoformat(),fontName='IntB',fontSize=7,fillColor=MUTED))
    d.add(Rect(0,153,9,3,fillColor=NAVY,strokeColor=None))
    d.add(String(13,150,dates[0].isoformat(),fontName='IntB',fontSize=6.5,fillColor=NAVY))
    d.add(Rect(86,153,9,3,fillColor=COMPARE_GREY,strokeColor=None))
    d.add(String(99,150,dates[1].isoformat(),fontName='IntB',fontSize=6.5,fillColor=COMPARE_GREY))
    return d


def render_table(section, title, rows, source, validated, report_date, trailing=None):
    if section == 2 and title.startswith('Table 2.1'):
        return index_groups(validated['indices'], report_date, source)
    if section in (3,4) and 'Chart Data' in title:
        flow = line_chart(rows, title, (trailing or {}).get(section), SERIES_GREY if section == 4 else NAVY) if '.2 ' in title else sector_chart(rows)
        unit = 'daily closes · index points' if '.2 ' in title else 'week-to-date return (%)'
        return [KeepTogether([flow, Paragraph(rich(source + ' · ' + unit + ' · observed ' + report_date.isoformat()),SOURCE)])]
    if section == 6 and title.startswith('6.2 Chart Data'):
        return [KeepTogether([curve_chart(rows, validated['curve_dates']), Paragraph(rich(source + ' · Closing yield (%) · two observed dates; logarithmic tenor spacing.'), SOURCE)])]
    if section == 7 and title.startswith('7.2 Table Data'):
        return [KeepTogether([matrix(rows, [105, 72, 64, 80, 64, 54, CW - 439]), Paragraph(rich(source), SOURCE)])]
    if section == 5:
        public = [[c for c in rows[0] if c != 'Observation Date']]
        public += [[val for h,val in zip(rows[0],r) if h != 'Observation Date'] for r in rows[1:]]
        widths = [120, 78, 82, 100, CW - 380] if len(public[0]) == 5 else [140, 95, 105, CW - 340]
        return [KeepTogether([Paragraph(f'{report_date.isoformat()} · completed close · daily vs prior close',KICK),
                              matrix(public, widths),
                              Paragraph(rich(source + ' · observation ' + report_date.isoformat()),SOURCE)])]
    return [matrix(rows), Paragraph(rich(source), SOURCE)]


def build(input_path, output_path, series_path=None):
    """Validate the entire Markdown before writing any PDF. Never fetch/fill data."""
    input_path, output_path = Path(input_path), Path(output_path)
    title, meta, report_date, sections, tables = parse(input_path.read_text(encoding='utf-8'))
    validated = validate(tables, sections, report_date)
    # Table sources exist structurally; content remains researcher's responsibility.
    logo = ROOT / 'resources/omen-wordmark-athens.png'
    if not logo.is_file():
        raise ValueError('Missing approved Omen wordmark')
    mast = Table([[Image(str(logo),width=80,height=38), Paragraph('INSTITUTIONAL MARKETS',style('mast','IntB',8,13,NAVY,alignment=TA_RIGHT))]],colWidths=[100,CW-100])
    mast.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LINEBELOW',(0,0),(-1,-1),1,GOLD),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0)]))
    trailing = {}
    if series_path:
        import json as _json
        obs = _json.loads(Path(series_path).read_text())
        for sec, key in ((3, ('indices', '^GSPC')), (4, ('extra_indices', '^STOXX50E'))):
            bars = obs.get(key[0], {}).get(key[1], {}).get('bars', {})
            dates = sorted(d for d in bars if d <= report_date.isoformat())[-5:]
            if len(dates) >= 3:
                trailing[sec] = [(d, float(bars[d]['close'])) for d in dates]
    story = [mast,Spacer(1,29),Paragraph('INSTITUTIONAL REPORT · '+report_date.isoformat()+' · \u03ad\u03ba\u03b4\u03bf\u03c3\u03b7 '+max(re.findall(r'\d{4}-\d{2}-\d{2}', meta['Publication Cutoff'])),KICK),
             Paragraph(rich(title),HEAD),Spacer(1,12)]
    context = [f'Report date: {report_date.isoformat()}',meta['Sessions Covered'],
               'Publication cutoff: '+meta['Publication Cutoff']]
    story.extend(Paragraph(rich(c),BODY) for c in context)
    callout = Table([[Paragraph('PRIMARY CATALYST',KICK)], [Paragraph(rich(meta['Primary Catalyst']),CALLOUT)]],colWidths=[CW])
    callout.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),BAND),('LINEBEFORE',(0,0),(0,-1),3,NAVY),
        ('LEFTPADDING',(0,0),(-1,-1),13),('RIGHTPADDING',(0,0),(-1,-1),13),('TOPPADDING',(0,0),(-1,-1),10),('BOTTOMPADDING',(0,0),(-1,-1),9)]))
    story += [Spacer(1,13),callout,Spacer(1,14)]
    for line in sections[0]['lines']:
        line=line.strip()
        if line.startswith('### '):
            story.append(Paragraph(rich(line[4:]),SUB))
        elif line.startswith('- '):
            story.append(Paragraph('• '+rich(line[2:]),COVER_BODY))
        elif line:
            story.append(Paragraph(rich(line),SOURCE if line.startswith('Source:') else COVER_BODY))
    story.append(PageBreak())
    for section in sections[1:]:
        n=section['num']
        if n == 8:
            story.append(CondPageBreak(120))
        heading=[Paragraph(f'SECTION {n:02d} · {report_date.isoformat()}',KICK),
                 Paragraph(rich(section['title']),SECTION),
                 Table([['']],colWidths=[CW],style=TableStyle([('LINEBELOW',(0,0),(-1,-1),.7,GOLD)])),Spacer(1,8)]
        story.append(KeepTogether(heading))
        lines=section['lines']; i=0; current=''
        while i<len(lines):
            line=lines[i].strip()
            if line.startswith('### '):
                current=line[4:].strip()
                need = 280 if (current.startswith('3.3') or current.startswith('4.3')) else 210 if (current.startswith('3.2') or current.startswith('4.2') or current.startswith('6.2')) else 220 if current.startswith('Table 2.1') else 180 if current.startswith('7.2') else 170 if (current.startswith('Table 5.1') or current.startswith('Table 5.2')) else 55
                nxt = next((x.strip() for x in lines[i+1:] if x.strip()), '')
                if nxt.startswith('#### '):
                    need = max(need, 190)  # keep a subsection heading with its first card
                elif nxt.startswith('|'):
                    start = next(k for k in range(i+1, len(lines)) if lines[k].strip().startswith('|'))
                    count = 0
                    while start + count < len(lines) and lines[start + count].strip().startswith('|'):
                        count += 1
                    need = max(need, count*18 + 62)  # keep the heading with its table
                story.append(CondPageBreak(need))
                story.append(KeepTogether([Paragraph(rich(current),SUB),Spacer(1,5)]))
            elif line.startswith('#### '):
                current=line[5:].strip()
                block=[Paragraph(rich(current),KICK)]
                j=i+1
                while j<len(lines):
                    nxt=lines[j].strip()
                    if nxt.startswith(('#### ','### ','|')):
                        break
                    if nxt:
                        block.append(Paragraph(rich(nxt),SOURCE if nxt.startswith('Source:') else BODY))
                    j+=1
                story.append(KeepTogether(block))
                i=j
                continue
            elif line.startswith('|'):
                rows,source,i=parse_table(lines,i,current)
                if len(rows) <= 8:
                    story.append(CondPageBreak(len(rows)*18 + 46))
                story.extend(render_table(n,current,rows,source,validated,report_date,trailing))
                continue
            elif line.startswith('- '):
                story.append(Paragraph('• '+rich(line[2:]),BODY))
            elif line:
                story.append(Paragraph(rich(line),SOURCE if (line.startswith('Source:') or current.startswith('Σημείωση')) else BODY))
            i+=1
        if n<9:
            story.append(Spacer(1,14))
    # Atomic publish: failed layout must not leave a partial output at requested path.
    output_path.parent.mkdir(parents=True,exist_ok=True)
    scratch = output_path.with_name(output_path.name + '.building')
    try:
        doc=BaseDocTemplate(str(scratch),pagesize=A4,leftMargin=M,rightMargin=M,
                            topMargin=42,bottomMargin=58,title='Omen Finance · '+title,
                            author='Omen Finance')
        doc.addPageTemplates(PageTemplate(id='all',frames=[Frame(M,58,CW,H-100,id='main')],onPage=chrome))
        doc.build(story)
        scratch.replace(output_path)
    finally:
        scratch.unlink(missing_ok=True)
    return output_path


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--series',type=Path,default=None,
                        help='market-observations.json for a trailing 5-session chart when the report week holds one session')
    args=parser.parse_args(argv)
    try:
        print(build(args.input,args.output,args.series))
        return 0
    except (ValueError,FileNotFoundError,OSError) as exc:
        print(f'Validation/render failed: {exc}',file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
