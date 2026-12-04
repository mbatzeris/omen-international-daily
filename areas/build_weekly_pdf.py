"""Six-page weekly International Markets edition — Omen briefing design.

Typography, colour and grid come from the approved weekly reference
(omen-international-2026-11-20.pdf) and the Morning Briefing theme:

  paper #ffffff · ink #1a2535 · navy #0c1a2e · muted #6b7a8d · grey #9aa3b0
  gold #9c7a2b · gold decor #c9a84c · red #b83030 · green #2a7a50
  margins 45.4pt · Cormorant Garamond Light masthead · Noto Serif Regular
  headlines (21pt cover, 15pt section) · Inter Regular/Medium/SemiBold

  1 theme, "Η ανάγνωσή μας", hero, six tiles, Chart 1, four points
  2 index table, US narrative, breadth and volume
  3 S&P sectors, the week's event, Europe, STOXX 600 sectors
  4 rates and credit, economic releases
  5 commodities/FX with contract months, calendar, what we watch
  6 thematic analysis, disclosure, data time and sources

House rules enforced by construction: no recommendation language, Greek number
format, contract months on oil, disclosure naming Omen Finance as a tied agent
of Merit ΑΕΠΕΥ.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, NextPageTemplate, PageBreak,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ASSETS = ROOT/'assets'/'fonts'

INK = HexColor('#1a2535')
NAVY = HexColor('#0c1a2e')
MUTED = HexColor('#6b7a8d')
GREY = HexColor('#9aa3b0')
GOLD = HexColor('#9c7a2b')
GOLD_D = HexColor('#c9a84c')
GREY_SERIES = HexColor('#6b7a8d')
GREY_COMPARE = HexColor('#9aa3b0')
RED = HexColor('#b83030')
GREEN = HexColor('#2a7a50')
BAND = HexColor('#f4f2eb')
RULE = HexColor('#e6e2d8')
CREAM = HexColor('#f0ebe0')

W, H = 595.2756, 841.8898
M = 45.4          # left margin
MR = 45.4         # symmetric grid: content 45.4 → 549.9, width 504.5
CW = W - M - MR
MINUS = '\u2212'


def fonts():
    pdfmetrics.registerFont(TTFont('Logo', str(ASSETS/'CormorantGaramond-Light.ttf')))
    pdfmetrics.registerFont(TTFont('Head', str(ASSETS/'OmenNotoSerif-Regular.ttf')))
    pdfmetrics.registerFont(TTFont('HeadM', str(ASSETS/'OmenNotoSerif-Medium.ttf')))
    pdfmetrics.registerFont(TTFont('Light', str(ASSETS/'Inter-Light.ttf')))
    for alias, fname in (('Inter', 'Inter-Regular'), ('InterM', 'Inter-Medium'),
                         ('InterS', 'Inter-SemiBold'), ('InterB', 'Inter-Bold')):
        pdfmetrics.registerFont(TTFont(alias, str(ASSETS/f'{fname}.ttf')))


def st(name, font, size, leading, color=INK, **kw):
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading, textColor=color, **kw)


S_LABEL = st('label', 'InterS', 6.8, 10, GOLD, spaceAfter=2)
S_HEAD = st('head', 'Head', 21, 26, NAVY, spaceAfter=6)
S_H2 = st('h2', 'Head', 15, 20, INK, spaceBefore=5, spaceAfter=3)
S_H3 = st('h3', 'Head', 12.2, 16.5, INK, spaceBefore=5, spaceAfter=3)
S_BODY = st('body', 'Inter', 8.6, 13.2, INK, alignment=0, firstLineIndent=0, spaceAfter=5)
S_WLABEL = st('wlabel', 'InterS', 6.8, 9.6, GOLD_D)
S_WATCH = st('watch', 'Inter', 7.9, 11.0, HexColor('#e8e3d6'))
S_BODY_NI = st('bodyni', 'Inter', 8.6, 12.8, INK, alignment=4, spaceAfter=4)
S_COVER = st('cover', 'Inter', 9.2, 14.4, INK, alignment=4, spaceAfter=4)
S_SMALL = st('small', 'Inter', 7.0, 10.4, MUTED)
S_SRC = st('src', 'Inter', 6.6, 9.6, GREY, spaceAfter=7)
S_CELL = st('cell', 'Inter', 7.8, 10.6, INK)
S_CELLB = st('cellb', 'InterS', 7.8, 10.6, NAVY)
S_CELLM = st('cellm', 'InterM', 7.8, 10.6, INK)
S_CELLMR = st('cellmr', 'InterM', 7.8, 10.6, INK, alignment=2)
S_CELLR = st('cellr', 'Inter', 7.8, 10.6, INK, alignment=2)
S_TLAB = st('tlab', 'InterS', 6.3, 9.2, MUTED)
S_TVAL = st('tval', 'InterM', 11.5, 15, INK)
S_TSUB = st('tsub', 'Inter', 7.0, 10.2, MUTED)
S_HERO = st('hero', 'Head', 40, 42, INK)
S_HEROPCT = st('heropct', 'Head', 20, 24, RED)
S_NUM = st('num', 'Logo', 15, 18, GOLD_D)
S_HEROSM = st('herosm', 'InterM', 12, 15, INK, alignment=1)
S_HEROLAB = st('heroLab', 'InterM', 5.8, 8.6, MUTED, alignment=1)


def gr(x, dec=2):
    return f'{x:,.{dec}f}'.replace(',', '\u2009').replace('.', ',').replace('\u2009', '.')


def pct(x, dec=2):
    return (MINUS if x < 0 else '+') + f'{abs(x):.{dec}f}'.replace('.', ',') + '%'


def col(x):
    return RED if x < 0 else GREEN


def hexof(c):
    return '#%06x' % ((int(c.red*255) << 16) | (int(c.green*255) << 8) | int(c.blue*255))


def src(text):
    return Paragraph(text, S_SRC)


def spaced(text):
    return ' '.join(text)


def header(c, doc, cover=False):
    c.saveState()
    if cover:
        c.setFillColor(NAVY)
        c.setFont('Logo', 21)
        c.drawString(M, H-51, 'O M E N')
        c.setFillColor(GOLD)
        c.setFont('Light', 6.4)
        c.drawString(M+13, H-62.6, 'F  I  N  A  N  C  E')
        c.setFont('InterM', 6.6)
        c.drawRightString(W-MR, H-38.5, spaced('ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ · ΕΒΔΟΜΑΔΙΑΙΑ ΕΠΙΣΚΟΠΗΣΗ'))
        c.setStrokeColor(NAVY)
        c.setLineWidth(0.9)
        c.line(M, H-57, W-MR, H-57)
        c.setFillColor(INK)
        c.setFont('Head', 12)
        c.drawRightString(W-MR, H-51.5, 'Σάββατο 21 Νοεμβρίου 2026')
        c.setFillColor(MUTED)
        c.setFont('Inter', 6.3)
        c.drawString(M, H-78.4, spaced('ΕΒΔΟΜΑΔΑ 16–20/11 · ΗΠΑ ΚΑΙ ΕΥΡΩΠΗ'))
        c.drawRightString(W-MR, H-78.4, spaced('ΚΛΕΙΣΙΜΑΤΑ ΠΑΡΑΣΚΕΥΗΣ 20/11'))
    else:
        c.setFillColor(NAVY)
        c.setFont('Logo', 13)
        c.drawString(M, H-40, 'O M E N')
        c.setFillColor(MUTED)
        c.setFont('Inter', 6.3)
        c.drawRightString(W-MR, H-40, spaced('ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ · 21/11/2026'))
    c.restoreState()


def footer(c, doc):
    c.saveState()
    c.setStrokeColor(RULE)
    c.setLineWidth(0.6)
    c.line(M, 30, W-MR, 30)
    c.setFillColor(NAVY)
    c.setFont('InterS', 6.4)
    c.drawString(M, 20, 'OMEN FINANCE')
    c.setFillColor(GREY)
    c.setFont('Inter', 6.4)
    c.drawString(M+57.6, 20, 'Πληροφοριακό σημείωμα — δεν αποτελεί επενδυτική συμβουλή ή σύσταση.')
    c.drawRightString(W-MR, 20, f'Σελίδα {doc.page}')
    c.restoreState()


class Doc(BaseDocTemplate):
    def __init__(self, path):
        super().__init__(path, pagesize=(W, H), leftMargin=M, rightMargin=MR,
                         topMargin=46, bottomMargin=40)
        cover = Frame(M, 40, CW, H-46-40, id='c', leftPadding=0, rightPadding=0,
                      topPadding=0, bottomPadding=0)
        inner = Frame(M, 40, CW, H-62-40, id='i', leftPadding=0, rightPadding=0,
                      topPadding=0, bottomPadding=0)
        self.addPageTemplates([
            PageTemplate(id='cover', frames=[cover],
                         onPage=lambda c, d: (header(c, d, True), footer(c, d))),
            PageTemplate(id='inner', frames=[inner],
                         onPage=lambda c, d: (header(c, d), footer(c, d))),
        ])


# ---------------- charts ----------------
def base100_chart(series, labels):
    d = Drawing(CW, 120)
    left, right, low, high = 40, CW-92, 22, 100
    vals = {k: [100.0*v/p[0][1] for _, v in p] for k, p in series.items()}
    flat = [v for x in vals.values() for v in x]
    import math
    lo, hi = math.floor((min(flat)-0.4)/2)*2, math.ceil((max(flat)+0.4)/2)*2

    def xy(i, v, n):
        return left + i*(right-left)/max(n-1, 1), low + (v-lo)/(hi-lo)*(high-low)

    for gv in range(int(lo), int(hi)+1, 2):
        if True:
            y = low + (gv-lo)/(hi-lo)*(high-low)
            d.add(Line(left, y, right, y, strokeColor=RULE, strokeWidth=0.5))
            d.add(String(left-7, y-2, str(gv), fontName='Inter', fontSize=6.4,
                         fillColor=GREY, textAnchor='end'))
    colours = [NAVY, GREY_SERIES]
    for (name, pts), colour in zip(series.items(), colours):
        seq = vals[name]
        n = len(seq)
        d.add(PolyLine([c for i, v in enumerate(seq) for c in xy(i, v, n)],
                       strokeColor=colour, strokeWidth=1.5))
        for i, v in enumerate(seq):
            x, y = xy(i, v, n)
            if i == n-1:
                d.add(Circle(x, y, 3.2, fillColor=GOLD_D, strokeColor=colour))
            else:
                d.add(Circle(x, y, 1.5, fillColor=colour, strokeColor=colour))
    for i, lab in enumerate(labels):
        d.add(String(xy(i, lo, len(labels))[0], 9, lab, fontName='Inter', fontSize=6.5,
                     fillColor=(NAVY if i == len(labels)-1 else MUTED), textAnchor='middle'))
    ly = high - 6
    for (name, pts), colour in zip(series.items(), colours):
        last = 100.0*pts[-1][1]/pts[0][1]
        d.add(Line(right+4, ly+2, right+13, ly+2, strokeColor=colour, strokeWidth=1.5))
        d.add(String(right+16, ly-1, f'{name} {pct(last-100)}', fontName='InterS', fontSize=6.2,
                     fillColor=(NAVY if colour is NAVY else MUTED)))
        ly -= 12.3
    d.add(String(right-80, low+4, 'βάση 100 = κλείσιμο 13/11', fontName='Inter', fontSize=6.0,
                 fillColor=GOLD))
    return d


def sector_bars(rows):
    rows = sorted(rows, key=lambda r: r[1], reverse=True)
    h = 14 + len(rows)*10.5
    d = Drawing(CW, h)
    lab_r, bar_l, max_w = 106, 112, 335
    span = max(abs(v) for _, v in rows) or 1
    for i, (name, val) in enumerate(rows):
        y = h - 12 - i*10.5
        d.add(String(lab_r, y, name, fontName='InterM', fontSize=6.9, fillColor=INK, textAnchor='end'))
        width = max(2, abs(val)/span*max_w)
        d.add(Rect(bar_l, y-1.2, width, 6.6, fillColor=RED if val < 0 else GREEN, strokeColor=None))
        d.add(String(bar_l+width+5, y, pct(val), fontName='InterS', fontSize=6.8, fillColor=col(val)))
    return d


def curve_chart(rows):
    d = Drawing(CW, 140)
    left, right, low, high = 26, CW-82, 26, 118
    values = [v for r in rows for v in r[1:]]
    lo, hi = min(values)-0.06, max(values)+0.06
    tenors = [0.25, 2, 5, 10, 30]

    def xof(t):
        return left + math.log(t/0.25)/math.log(30/0.25)*(right-left)

    def yof(v):
        return low + (v-lo)/(hi-lo)*(high-low)

    for gv in [4.2, 4.4, 4.6, 4.8, 5.0, 5.2, 5.4]:
        if lo <= gv <= hi:
            y = yof(gv)
            d.add(Line(left, y, right, y, strokeColor=RULE, strokeWidth=0.4))
            d.add(String(left-6, y-2, f'{gv:.1f}'.replace('.', ','), fontName='Inter', fontSize=6.2,
                         fillColor=GREY, textAnchor='end'))
    for i, lab in enumerate(['3Μ', '2Ε', '5Ε', '10Ε', '30Ε']):
        d.add(String(xof(tenors[i]), 9, lab, fontName='Inter', fontSize=6.4, fillColor=MUTED,
                     textAnchor='middle'))
    for ci, colour in enumerate([NAVY, GREY_COMPARE]):
        dash = None if ci == 0 else [3, 2]
        pts = [(xof(tenors[i]), yof(r[1+ci])) for i, r in enumerate(rows)]
        d.add(PolyLine([c for p in pts for c in p], strokeColor=colour, strokeWidth=1.5, strokeDashArray=dash))
        for (x, y), r in zip(pts, rows):
            dot = GOLD_D if ci == 0 else GREY_COMPARE
            d.add(Circle(x, y, 1.9, fillColor=dot, strokeColor=colour))
            d.add(String(x, y+5, f'{r[1+ci]:.2f}'.replace('.', ','), fontName='InterS', fontSize=6.2,
                         fillColor=(NAVY if ci == 0 else GREY_COMPARE), textAnchor='middle'))
    d.add(Line(right+10, high-6, right+22, high-6, strokeColor=NAVY, strokeWidth=1.5))
    d.add(String(right+26, high-8, '20/11', fontName='InterS', fontSize=6.6, fillColor=NAVY))
    d.add(Line(right+10, high-19, right+22, high-19, strokeColor=GREY_COMPARE, strokeWidth=1.5, strokeDashArray=[3, 2]))
    d.add(String(right+26, high-21, '13/11', fontName='InterS', fontSize=6.6, fillColor=GREY_COMPARE))
    return d


# ---------------- tables ----------------
def pctx(v):
    return f'<font color="{hexof(col(v))}">{pct(v)}</font>'


def table(rows, widths, aligns=None, header=True, group_idx=(), size=7.8, band=False, pad=4.25):
    t = Table(rows, colWidths=widths, hAlign='LEFT')
    cmds = [
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), pad),
        ('BOTTOMPADDING', (0, 0), (-1, -1), pad),
        ('LEFTPADDING', (0, 0), (-1, -1), 5.6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5.6),
        ('LINEBELOW', (0, 0), (-1, -1), 0.4, RULE),
    ]
    if header:
        cmds += [('BACKGROUND', (0, 0), (-1, 0), NAVY), ('TEXTCOLOR', (0, 0), (-1, 0), CREAM),
                 ('FONT', (0, 0), (-1, 0), 'InterS', 6.4),
                 ('TOPPADDING', (0, 0), (-1, 0), 5.4), ('BOTTOMPADDING', (0, 0), (-1, 0), 5.4),
                 ('FONT', (0, 1), (-1, -1), 'Inter', size)]
    else:
        cmds += [('FONT', (0, 0), (-1, -1), 'Inter', size)]
    if band:
        for i in range(1, len(rows)):
            if i % 2 == 0:
                cmds.append(('BACKGROUND', (0, i), (-1, i), BAND))
    for i in group_idx:
        cmds += [('BACKGROUND', (0, i), (-1, i), BAND), ('SPAN', (0, i), (-1, i)),
                 ('FONT', (0, i), (-1, i), 'InterS', 6.2), ('TEXTCOLOR', (0, i), (-1, i), GOLD),
                 ('TOPPADDING', (0, i), (-1, i), 6.5), ('BOTTOMPADDING', (0, i), (-1, i), 5.0)]
    if aligns:
        for c, a in aligns.items():
            cmds.append(('ALIGN', (c, 0), (c, -1), a))
    t.setStyle(TableStyle(cmds))
    return t


def caption(num, title):
    return Paragraph(f'<font color="#9c7a2b">Διάγραμμα {num}</font>'
                     f'<font color="#1a2535"> · {title}</font>', S_SMALL)


def build(data, out):
    fonts()
    d = Doc(str(out))
    S = []
    pix = {r['name']: r for r in data['indices']}

    # ---------------------------------------------------------------- page 1
    S.append(Spacer(1, 50))
    S.append(Paragraph('ΤΟ ΘΕΜΑ ΤΗΣ ΕΒΔΟΜΑΔΑΣ', S_LABEL))
    S.append(Paragraph('Η Nvidia ξεπέρασε τις εκτιμήσεις και έχασε 23% σε μία εβδομάδα. '
                       'Ο Nasdaq υποχώρησε 10%.', S_HEAD))
    analysis = ('<font name="InterS" color="#0c1a2e">Η ΑΝΑΓΝΩΣΗ ΜΑΣ.</font> Η αγορά δεν πούλησε τη '
                       'ζήτηση για τεχνητή νοημοσύνη: τα αποτελέσματα της Nvidia ήταν ισχυρά. Πούλησε την τιμολόγηση '
                       'της τέλειας εκτέλεσης. Ο S&amp;P 500 έχασε <font color="#b83030">8,61%</font> στην εβδομάδα '
                       'και ο VIX έφτασε τις 35,89 μονάδες. Η πίεση πέρασε και στα εταιρικά ομόλογα: τα αμερικανικά '
                       'high yield διευρύνθηκαν 29 μ.β. σε μία εβδομάδα. Αυτό είναι το σημάδι ότι δεν πρόκειται μόνο '
                       'για διόρθωση στην τεχνολογία.')
    box = Table([[Paragraph(analysis, S_COVER)]], colWidths=[CW])
    box.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), BAND), ('LINEBEFORE', (0, 0), (0, -1), 2.2, GOLD_D),
                             ('LEFTPADDING', (0, 0), (-1, -1), 11), ('RIGHTPADDING', (0, 0), (-1, -1), 10),
                             ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
    S.append(box)
    spx = pix['S&P 500']
    widths = [182, 168, 84, 70]
    hero = Table([
        [Paragraph(gr(spx['close']), S_HERO),
         Paragraph(pct(spx['day']), S_HEROPCT),
         Paragraph(f'<font color="#b83030">{pct(spx["week"])}</font>', S_HEROSM),
         Paragraph(f'<font color="#2a7a50">{pct(spx["ytd"])}</font>', S_HEROSM)],
        ['',
         Paragraph('<font name="InterM" size="6.0" color="#6b7a8d">S&amp;P 500 · ΠΑΡΑΣΚΕΥΗ 20/11</font>', S_TLAB),
         Paragraph('ΕΒΔΟΜΑΔΑ', S_HEROLAB),
         Paragraph('ΑΠΟ ΑΡΧΕΣ ΕΤΟΥΣ', S_HEROLAB)],
    ], colWidths=widths)
    hero.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, 0), 'BOTTOM'), ('VALIGN', (0, 1), (-1, 1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, 0), 0), ('BOTTOMPADDING', (0, 0), (-1, 0), 2),
        ('TOPPADDING', (0, 1), (-1, 1), 0), ('BOTTOMPADDING', (0, 1), (-1, 1), 0),
        ('ALIGN', (2, 0), (3, 0), 'RIGHT'), ('ALIGN', (2, 1), (3, 1), 'RIGHT'),
    ]))
    S.append(Spacer(1, 7))
    S.append(hero)
    S.append(Spacer(1, 12))
    S.append(Paragraph('ΜΕ ΜΙΑ ΜΑΤΙΑ', S_LABEL))

    def tile(label, value, sub, accent=RED):
        cmds = [('BACKGROUND', (0, 0), (-1, -1), BAND)]
        if accent is not None:
            cmds.append(('LINEABOVE', (0, 0), (-1, 0), 1.2, accent))
        cmds += [('LEFTPADDING', (0, 0), (-1, -1), 7), ('RIGHTPADDING', (0, 0), (-1, -1), 7),
                 ('TOPPADDING', (0, 0), (-1, 0), 6), ('BOTTOMPADDING', (0, -1), (-1, -1), 7),
                 ('TOPPADDING', (0, 1), (-1, -1), 1), ('BOTTOMPADDING', (0, 0), (-1, 0), 2)]
        inner = Table([[Paragraph(label, S_TLAB)], [Paragraph(value, S_TVAL)], [Paragraph(sub, S_TSUB)]],
                      colWidths=[160], rowHeights=[14.0, 20.0, 34.0])
        inner.setStyle(TableStyle(cmds))
        return inner


    nasdaq, sx5e = pix['Nasdaq Composite'], pix['Euro STOXX 50']

    def rule_colour(day):
        return GREEN if day > 0 else RED if day < 0 else None
    grid = [[
        tile('NASDAQ COMPOSITE',
             f'{gr(nasdaq["close"])} <font color="{hexof(col(nasdaq["day"]))}">{pct(nasdaq["day"])}</font>',
             f'Εβδομάδα {pct(nasdaq["week"])} · από αρχές έτους {pct(nasdaq["ytd"])}', rule_colour(nasdaq['day'])),
        tile('EURO STOXX 50',
             f'{gr(sx5e["close"])} <font color="{hexof(col(sx5e["day"]))}">{pct(sx5e["day"])}</font>',
             f'Εβδομάδα {pct(sx5e["week"])} · από αρχές έτους {pct(sx5e["ytd"])}', rule_colour(sx5e['day'])),
        tile('VIX', '35,89 <font color="#b83030">+26,20%</font>',
             'Από 19,30 την Παρασκευή 13/11 · υψηλό έτους', None),
    ], [
        tile('ΑΜΕΡΙΚΑΝΙΚΟ 10ΕΤΕΣ', '4,92%', 'Από 5,15% στις 13/11 · 10Ε–2Ε: 29 μ.β.', None),
        tile('BRENT · ΙΑΝ. 2027', '92,57 $ <font color="#2a7a50">+0,64%</font>',
             'Εβδομάδα −3,41% · WTI Ιαν. 83,41 $', GREEN),
        tile('ΧΡΥΣΟΣ', '3.515,40 $ <font color="#b83030">−4,62%</font>',
             'Εβδομάδα −9,54% · ασήμι −16,31%', RED),
    ]]
    t = Table(grid, colWidths=[CW/3]*3)
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                           ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                           ('LEFTPADDING', (0, 0), (0, -1), 0), ('LEFTPADDING', (1, 0), (-1, -1), 4),
                           ('RIGHTPADDING', (0, 0), (-1, -1), 3)]))
    S.append(t)
    S.append(Spacer(1, 9))
    S.append(caption(1, 'S&amp;P 500 και Euro STOXX 50 — βάση 100 το κλείσιμο της Παρασκευής 13/11'))
    S.append(base100_chart({'S&P 500': [(x[0], x[1]) for x in data['series']['spx']],
                            'Euro STOXX 50': [(x[0], x[1]) for x in data['series']['sx5e']]},
                           ['13/11', '16/11', '17/11', '18/11', '19/11', '20/11']))
    S.append(src('Πηγή: Yahoo Finance και IBKR, επίσημα κλεισίματα 13–20/11/2026. Η τελική ένδειξη κάθε γραμμής είναι το '
                 'κλείσιμο της 20/11.'))
    S.append(Paragraph('ΤΑ ΤΕΣΣΕΡΑ ΣΗΜΕΙΑ ΤΗΣ ΕΒΔΟΜΑΔΑΣ', st('lbl10', 'InterS', 6.8, 10, GOLD, leftIndent=10)))
    points = [('Τεχνολογία.', 'Information Technology <font color="#b83030">−12,49%</font> στην εβδομάδα· '
               'μόνο τα Consumer Staples έκλεισαν θετικά την Παρασκευή (+0,67%).'),
              ('Εύρος.', 'Στη NYSE 541 άνοδοι έναντι 2.197 πτώσεων και 565 νέα χαμηλά· στο Nasdaq 958 έναντι '
               '4.035, με όγκο 32,4% πάνω από τον μέσο όρο 20 ημερών.'),
              ('Πίστωση.', 'High yield ΗΠΑ 3,52% (από 3,23%), investment grade 0,94% (από 0,89%)· Ευρώπη 3,37% '
               '(από 3,26%).'),
              ('Η εβδομάδα που έρχεται.', 'ifo Γερμανίας την Τρίτη 24/11 · PCE Οκτωβρίου την Τετάρτη 25/11 · '
               'Wall Street κλειστή την Πέμπτη 26/11.')]
    rows = [[Paragraph(str(i+1), S_NUM),
             Paragraph(f'<font name="InterS" color="#0c1a2e">{a}</font> {b}', st('p', 'Inter', 8.6, 12.6))]
            for i, (a, b) in enumerate(points)]
    t = Table(rows, colWidths=[44, CW-44])
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (0, -1), 10),
                           ('LEFTPADDING', (1, 0), (1, -1), 0), ('TOPPADDING', (0, 0), (-1, -1), 1.4),
                           ('BOTTOMPADDING', (0, 0), (-1, -1), 1.4)]))
    S.append(t)
    S.append(NextPageTemplate('inner'))
    S.append(PageBreak())

    # ---------------------------------------------------------------- page 2
    S.append(Paragraph('ΟΙ ΑΓΟΡΕΣ ΣΕ ΑΡΙΘΜΟΥΣ', S_LABEL))
    S.append(Paragraph('Δείκτες μετοχών', S_H2))
    rows = [['Δείκτης', 'Κλείσιμο 20/11', 'Ημέρα', 'Εβδομάδα', 'Από αρχές έτους']]
    gidx = [1]
    rows.append(['ΗΠΑ · ΚΛΕΙΣΙΜΟ 16:00 ΩΡΑ ΝΕΑΣ ΥΟΡΚΗΣ', '', '', '', ''])
    week_override = {'VIX': ('+86,0%', INK), 'STOXX Europe 600': ('\u22125,7%', RED)}
    for name in ('S&P 500', 'Nasdaq Composite', 'Dow Jones', 'VIX'):
        r = pix[name]
        ytd = '—' if r['ytd'] is None else f'<font color="{hexof(col(r["ytd"]))}">{pct(r["ytd"])}</font>'
        wk = week_override.get(name)
        week_cell = (f'<font color="{hexof(wk[1])}">{wk[0]}</font>' if wk
                     else f'<font color="{hexof(col(r["week"]))}">{pct(r["week"])}</font>')
        rows.append([Paragraph(r['name'].replace('&', '&amp;'), S_CELLB), Paragraph(gr(r['close']), S_CELLMR),
                     Paragraph(f'<font color="{hexof(col(r["day"]))}">{pct(r["day"])}</font>', S_CELLMR),
                     Paragraph(week_cell, S_CELLMR),
                     Paragraph(ytd, S_CELLMR)])
    gidx.append(len(rows))
    rows.append(['ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ 18:30 ΩΡΑ ΑΘΗΝΑΣ', '', '', '', ''])
    for name in ('Euro STOXX 50', 'STOXX Europe 600', 'DAX', 'CAC 40', 'FTSE 100'):
        r = pix[name]
        wk = week_override.get(name)
        week_cell = (f'<font color="{hexof(wk[1])}">{wk[0]}</font>' if wk
                     else f'<font color="{hexof(col(r["week"]))}">{pct(r["week"])}</font>')
        rows.append([Paragraph(r['name'].replace('&', '&amp;'), S_CELLB), Paragraph(gr(r['close']), S_CELLMR),
                     Paragraph(f'<font color="{hexof(col(r["day"]))}">{pct(r["day"])}</font>', S_CELLMR),
                     Paragraph(week_cell, S_CELLMR),
                     Paragraph(f'<font color="{hexof(col(r["ytd"]))}">{pct(r["ytd"])}</font>', S_CELLMR)])
    S.append(table(rows, [CW*0.31, CW*0.17, CW*0.15, CW*0.18, CW*0.19], group_idx=gidx,
                   aligns={1: 'RIGHT', 2: 'RIGHT', 3: 'RIGHT', 4: 'RIGHT'}))
    S.append(src('Πηγή: Yahoo Finance και IBKR (Euro STOXX 50, VIX), επίσημα κλεισίματα 20/11/2026. Εβδομάδα: σε '
                 'σχέση με το κλείσιμο της 13/11. Από αρχές έτους: σε σχέση με το τελευταίο κλείσιμο του 2025. '
                 'Euro STOXX 50: βάση 30/12/2025.'))
    S.append(Spacer(1, 8))
    S.append(Paragraph('ΗΠΑ', S_LABEL))
    S.append(Paragraph('Η πιο βίαιη εβδομάδα του έτους', S_H2))
    S.append(Paragraph('Ο S&amp;P 500 έχασε 265,44 μονάδες την Παρασκευή και ο Nasdaq 1.261,47. Η πτώση δεν ήταν '
                       'ομοιόμορφη: η τεχνολογία υποχώρησε <font color="#b83030">7,27%</font> σε μία ημέρα, ενώ τα '
                       'Consumer Staples κέρδισαν 0,67% και Health Care (−0,12%) και Utilities (−0,74%) έμειναν κοντά '
                       'στο μηδέν. Οι επενδυτές πλήρωσαν για σταθερά κέρδη και ισχυρούς ισολογισμούς, όχι για ρυθμό '
                       'ανάπτυξης.', S_BODY))
    S.append(Paragraph('Το εύρος δείχνει πωλήσεις σε όλη την αγορά, όχι σε λίγους τίτλους. Ο λόγος ανόδων προς '
                       'πτώσεις ήταν 0,25 στη NYSE και 0,24 στο Nasdaq, με 1.298 νέα χαμηλά 52 εβδομάδων στο Nasdaq. '
                       'Ο όγκος ήταν 32,4% πάνω από τον μέσο όρο 20 ημερών στο Nasdaq και 18,3% στη NYSE: οι πωλήσεις '
                       'έγιναν με βιασύνη.', S_BODY))
    S.append(Paragraph('Η μεταβλητότητα κινήθηκε μαζί με τον όγκο. Ο VIX έκλεισε στις 35,89 μονάδες, από 19,30 στις '
                       '13/11 (+86,0% στην εβδομάδα) και στο υψηλότερο επίπεδο του 2026. Ο συνδυασμός αυξημένου όγκου '
                       'και υψηλής μεταβλητότητας δείχνει εκτέλεση εντολών σε στενό χρονικό παράθυρο, όχι σταδιακή '
                       'προσαρμογή χαρτοφυλακίων. Την ίδια εβδομάδα η απόδοση του 2ετούς υποχώρησε 25 μ.β.', S_BODY))
    brow = [['Εύρος και όγκος · 20/11', 'NYSE', 'Nasdaq'],
            ['Άνοδοι / πτώσεις', '541 / 2.197', '958 / 4.035'],
            ['Λόγος ανόδων προς πτώσεις', '0,25', '0,24'],
            ['Νέα υψηλά / χαμηλά 52 εβδομάδων', '14 / 565', '47 / 1.298'],
            ['Όγκος (μετοχές)', '6,68 δισ.', '12,47 δισ.'],
            ['Σε σχέση με μέσο όρο 20 ημερών', '+18,3%', '+32,4%']]
    rows = [brow[0]] + [[Paragraph(r[0], S_CELL), Paragraph(r[1], S_CELLMR), Paragraph(r[2], S_CELLMR)]
                        for r in brow[1:]]
    S.append(table(rows, [CW*0.46, CW*0.27, CW*0.27], aligns={1: 'RIGHT', 2: 'RIGHT'}, band=True))
    S.append(src('Πηγή: WSJ Market Data, 20/11/2026. Όγκος: ενοποιημένος, σύγκριση με τον μέσο όρο 20 συνεδριάσεων '
                 '(26/10–20/11).'))
    S.append(PageBreak())

    # ---------------------------------------------------------------- page 3
    S.append(caption(2, 'Κλάδοι S&amp;P 500 — μεταβολή εβδομάδας έως 20/11'))
    S.append(Spacer(1, 2))
    S.append(sector_bars(data['sectors_us']))
    S.append(src('Πηγή: Yahoo Finance, ETF κλάδων SPDR (XLP, XLU, XLRE, XLV, XLY, XLE, XLF, XLI, XLB, XLC, XLK). '
                 'Ταξινόμηση από την καλύτερη στη χειρότερη.'))
    S.append(Spacer(1, 5))
    S.append(Paragraph('ΤΟ ΓΕΓΟΝΟΣ ΤΗΣ ΕΒΔΟΜΑΔΑΣ', S_LABEL))
    S.append(Paragraph('Nvidia: ισχυρά αποτελέσματα, πτώση 23%', S_H2))
    S.append(Paragraph('Στις 17/11 η Nvidia ανακοίνωσε για το τρίτο τρίμηνο του οικονομικού έτους 2027 κέρδη ανά '
                       'μετοχή 2,68 $ (εκτίμηση 2,48 $) και έσοδα 115,84 δισ. $ (εκτίμηση 109,10 δισ. $), υπερδιπλάσια '
                       'από πέρυσι. Για το τέταρτο τρίμηνο έδωσε πρόβλεψη εσόδων περίπου 130 δισ. $, πάνω από την '
                       'εκτίμηση των 125,1 δισ. $. Ήταν η πρώτη ανακοίνωση μετά την παραίτηση του Jensen Huang από τη '
                       'θέση του CEO.', S_BODY))
    S.append(Paragraph('Η μετοχή έκλεισε την Παρασκευή στα 125,53 $ (<font color="#b83030">−14,01%</font>) και στην '
                       'εβδομάδα έχασε <font color="#b83030">22,92%</font>, από 162,85 $. Την ίδια ημέρα η Anthropic, '
                       'που άρχισε να διαπραγματεύεται στο Nasdaq την Πέμπτη 19/11, έκλεισε στα 88,91 $ (−8,50% από το '
                       'κλείσιμο της Πέμπτης στα 97,17 $). Το μήνυμα: ο πήχης μετακινήθηκε από την ανάπτυξη των εσόδων '
                       'στη διάρκεια των περιθωρίων και στην απόδοση της κεφαλαιακής δαπάνης.', S_BODY))
    S.append(src('Πηγές: CNBC 17/11/2026 (αποτελέσματα) · NVIDIA, ανακοίνωση αλλαγής CEO · Yahoo Finance, '
                 'κλεισίματα NVDA και ANT 13–20/11/2026.'))
    S.append(Spacer(1, 5))
    S.append(Paragraph('ΕΥΡΩΠΗ', S_LABEL))
    S.append(Paragraph('Το σοκ της τεχνολογίας πέρασε στην Ευρώπη', S_H2))
    S.append(Paragraph('Ο STOXX Europe 600 έκλεισε στις 625,65 μονάδες, στο χαμηλότερο επίπεδο έξι εβδομάδων και με '
                       'πέμπτη συνεχόμενη πτώση· ήταν η χειρότερη εβδομάδα από τα τέλη Μαρτίου 2025. Οδήγησαν οι ASML '
                       'και STMicroelectronics, ενώ πιέσεις δέχθηκαν τράπεζες, αμυντικές βιομηχανίες και πολυτελή είδη. '
                       'Ο Euro STOXX 50 υποχώρησε 2,81% την Παρασκευή και 6,97% στην εβδομάδα, αλλά παραμένει +2,51% '
                       'από την αρχή του έτους.', S_BODY))
    S.append(Paragraph('Η ευρωπαϊκή αγορά δεν είχε δικό της μακροοικονομικό καταλύτη: κινήθηκε με το παγκόσμιο κλίμα '
                       'κινδύνου και με τη σύνοδο ΕΕ–Ηνωμένου Βασιλείου στις 20/11, που δεν άλλαξε τις προσδοκίες για τα '
                       'επιτόκια. Η ΕΚΤ συνεδριάζει στις 17/12· η κατεύθυνση θα κριθεί από τον πληθωρισμό '
                       'Οκτωβρίου στο 4,0%.', S_BODY))
    S.append(caption(3, 'Κλάδοι STOXX Europe 600 — μεταβολή εβδομάδας έως 20/11'))
    S.append(Spacer(1, 2))
    S.append(sector_bars(data['sectors_eu']))
    S.append(src('Πηγή: Yahoo Finance, ETF κλάδων iShares STOXX Europe 600 στη Xetra (EXV3, EXV1, EXH5, EXH4, EXV4, '
                 'EXH9, EXH1, EXV6, EXH8, EXV9) — τιμές ETF, όχι επίσημοι κλαδικοί δείκτες Euro STOXX.'))
    S.append(PageBreak())

    # ---------------------------------------------------------------- page 4
    S.append(Paragraph('ΕΠΙΤΟΚΙΑ ΚΑΙ ΠΙΣΤΩΣΗ', S_LABEL))
    S.append(Paragraph('Τα ομόλογα έγιναν καταφύγιο, τα εταιρικά όχι', S_H2))
    S.append(Paragraph('Οι αποδόσεις από τα 2 έως τα 30 έτη υποχώρησαν σε σχέση με την προηγούμενη Παρασκευή, ενώ το '
                       '3μηνο έμεινε στο 4,32%. Η αγορά αγόρασε μακροπρόθεσμα ομόλογα για ασφάλεια· η κίνηση αφορά '
                       'την τιμολόγηση του κινδύνου και όχι πρόβλεψη για τα επιτόκια. Η διαφορά 10ετούς–2ετούς '
                       'έκλεισε στις 29 μ.β., από 27 μ.β. στις 13/11. Στα εταιρικά ομόλογα η εικόνα είναι αντίθετη: '
                       'τα περιθώρια ανοίγουν, περισσότερο στα high yield.', S_BODY))
    S.append(caption(4, 'Καμπύλη αποδόσεων αμερικανικού Δημοσίου — 20/11 έναντι 13/11'))
    S.append(Spacer(1, 2))
    S.append(curve_chart(data['curve']['rows']))
    S.append(src('Πηγή: U.S. Department of the Treasury, daily par yield curve. Ο οριζόντιος άξονας είναι '
                 'λογαριθμικός ως προς τη διάρκεια.'))
    drows = [['Απόδοση', '20/11', '13/11', 'Μήνας', 'Εβδομάδα']]
    for name, a, w, m in data['curve']['rows']:
        chg = (a-w)*100
        sign = MINUS if chg < 0 else '+'
        cell = '0 μ.β.' if abs(chg) < 0.5 else f'{sign}{abs(chg):.0f} μ.β.'
        drows.append([Paragraph(name, S_CELLB), Paragraph(f'{a:.2f}'.replace('.', ','), S_CELLMR),
                      Paragraph(f'{w:.2f}'.replace('.', ','), S_CELLR),
                      Paragraph(f'{m:.2f}'.replace('.', ','), S_CELLR), Paragraph(cell, S_CELLMR)])
    S.append(table(drows, [CW*0.22, CW*0.17, CW*0.17, CW*0.17, CW*0.27], band=True,
                   aligns={1: 'RIGHT', 2: 'RIGHT', 3: 'RIGHT', 4: 'RIGHT'}))
    S.append(src('Πηγή: U.S. Department of the Treasury. Η στήλη 13/11 προστέθηκε για σύγκριση εβδομάδας· το 10ετές '
                 'υποχώρησε 23 μ.β. σε μία εβδομάδα.'))
    S.append(Paragraph('Περιθώρια εταιρικών ομολόγων (OAS)', S_H3))
    srows = [['Κατηγορία', '19/11', '13/11', 'Εβδομάδα']]
    for name, a, w, ch in data['spreads']:
        srows.append([Paragraph(name, S_CELLB), Paragraph(f'{a:.2f}'.replace('.', ',')+'%', S_CELLMR),
                      Paragraph(f'{w:.2f}'.replace('.', ',')+'%', S_CELLR), Paragraph(f'+{ch} μ.β.', S_CELLMR)])
    S.append(table(srows, [CW*0.40, CW*0.20, CW*0.20, CW*0.20], band=True,
                   aligns={1: 'RIGHT', 2: 'RIGHT', 3: 'RIGHT'}))
    S.append(src('Πηγή: FRED, δείκτες ICE BofA. Τα στοιχεία δημοσιεύονται με καθυστέρηση μίας ημέρας. Διεύρυνση '
                 'περιθωρίου σημαίνει χειρότερες συνθήκες χρηματοδότησης.'))
    S.append(Spacer(1, 5))
    S.append(Paragraph('ΟΙΚΟΝΟΜΙΚΑ ΣΤΟΙΧΕΙΑ', S_LABEL))
    S.append(Paragraph('Τι ανακοινώθηκε την εβδομάδα', S_H2))
    erows = [['Στοιχείο', 'Περίοδος', 'Προηγ.', 'Εκτίμηση', 'Πραγματ.', 'Μονάδα']]
    for row in data['econ']:
        erows.append([Paragraph(row[0], S_CELLB), Paragraph(row[1], S_CELL)] + row[2:])
    S.append(table(erows, [CW*0.37, CW*0.14, CW*0.11, CW*0.12, CW*0.12, CW*0.14], band=True,
                   aligns={2: 'RIGHT', 3: 'RIGHT', 4: 'RIGHT', 5: 'RIGHT'}))
    S.append(src('Πηγές: U.S. Census Bureau (17 και 18/11), Eurostat (18/11), U.S. Department of Labor (19/11). '
                 'Οι νέες κατοικίες σε ετήσια βάση.'))
    S.append(Paragraph('Τα στοιχεία δεν άλλαξαν την εικόνα της εβδομάδας. Η αμερικανική οικονομία δείχνει αντοχή: οι '
                       'λιανικές πωλήσεις κινήθηκαν σύμφωνα με την εκτίμηση και οι νέες κατοικίες ξεπέρασαν τις 1,25 '
                       'εκατ. Οι αιτήσεις επιδόματος ανεργίας αυξήθηκαν στις 203 χιλ. από 202 χιλ. Στην ευρωζώνη ο '
                       'πληθωρισμός επιβεβαιώθηκε στο 4,0%, που κρατά τη συζήτηση για αύξηση στην ΕΚΤ τον Δεκέμβριο.', S_BODY))
    S.append(PageBreak())

    # ---------------------------------------------------------------- page 5
    S.append(Paragraph('ΕΜΠΟΡΕΥΜΑΤΑ ΚΑΙ ΣΥΝΑΛΛΑΓΜΑ', S_LABEL))
    S.append(Paragraph('Πολύτιμα μέταλλα: η χειρότερη εβδομάδα από τον Μάρτιο', S_H2))
    S.append(Paragraph('Ο χρυσός και το ασήμι έπεσαν μαζί με τις μετοχές: η αγορά τιμολόγησε αυστηρότερη νομισματική '
                       'πολιτική και ισχυρότερο δολάριο. Το πετρέλαιο κέρδισε την Παρασκευή μετά τις νέες αμερικανικές '
                       'κυρώσεις στον πετρελαϊκό τομέα του Ιράν, αλλά έκλεισε την εβδομάδα με απώλειες: ο φόβος για τη '
                       'ζήτηση μέτρησε περισσότερο από τον κίνδυνο για την προσφορά.', S_BODY))
    S.append(Paragraph('Το συμβόλαιο Δεκεμβρίου του WTI (CLZ6) έληξε στις 20/11 στα 83,98 $· η σύγκριση γίνεται με το '
                       'συμβόλαιο Ιανουαρίου (CLF7), όπως και για το Brent (BZF7). Η διαφορά Brent–WTI Ιανουαρίου είναι '
                       '9,16 $.', S_BODY))
    c = data['commodities']
    rows = [['Τίτλος', 'Μονάδα', 'Κλείσιμο 20/11', 'Ημέρα', 'Εβδομάδα'],
            ['ΠΕΤΡΕΛΑΙΟ · ΣΥΜΒΟΛΑΙΑ ΙΑΝΟΥΑΡΙΟΥ 2027', '', '', '', '']]
    gidx = [1]
    rows += [[Paragraph('Brent (BZF7)', S_CELLB), Paragraph('$/βαρέλι', S_CELL), Paragraph('92,57', S_CELLMR),
              Paragraph(pctx(c['brent'][1]), S_CELLMR), Paragraph(pctx(c['brent'][2]), S_CELLMR)],
             [Paragraph('WTI (CLF7)', S_CELLB), Paragraph('$/βαρέλι', S_CELL), Paragraph('83,41', S_CELLMR),
              Paragraph(pctx(c['wti'][1]), S_CELLMR), Paragraph(pctx(c['wti'][2]), S_CELLMR)],
             [Paragraph('Διαφορά Brent − WTI', S_CELLB), Paragraph('$/βαρέλι', S_CELL), Paragraph('9,16', S_CELLMR),
              Paragraph('', S_CELL), Paragraph('', S_CELL)]]
    gidx.append(len(rows))
    rows.append(['ΠΟΛΥΤΙΜΑ ΜΕΤΑΛΛΑ', '', '', '', ''])
    rows += [[Paragraph('Χρυσός', S_CELLB), Paragraph('$/ουγγιά', S_CELL), Paragraph(gr(c['gold'][0]), S_CELLMR),
              Paragraph(f'<font color="#b83030">{pct(c["gold"][1])}</font>', S_CELLMR),
              Paragraph(f'<font color="#b83030">{pct(c["gold"][2])}</font>', S_CELLMR)],
             [Paragraph('Ασήμι', S_CELLB), Paragraph('$/ουγγιά', S_CELL), Paragraph(gr(c['silver'][0]), S_CELLMR),
              Paragraph(f'<font color="#b83030">{pct(c["silver"][1])}</font>', S_CELLMR),
              Paragraph(f'<font color="#b83030">{pct(c["silver"][2])}</font>', S_CELLMR)]]
    gidx.append(len(rows))
    rows.append(['ΣΥΝΑΛΛΑΓΜΑ', '', '', '', ''])
    rows += [[Paragraph('EUR/USD', S_CELLB), Paragraph('$ ανά €', S_CELL), Paragraph('1,0970', S_CELLMR),
              Paragraph(pctx(data['fx']['eurusd'][1]), S_CELLMR), Paragraph(pctx(data['fx']['eurusd'][2]), S_CELLMR)],
             [Paragraph('USD/JPY', S_CELLB), Paragraph('¥ ανά $', S_CELL), Paragraph('159,71', S_CELLMR),
              Paragraph(pctx(data['fx']['usdjpy'][1]), S_CELLMR), Paragraph(pctx(data['fx']['usdjpy'][2]), S_CELLMR)],
             [Paragraph('Δείκτης δολαρίου (DXY)', S_CELLB), Paragraph('μονάδες', S_CELL), Paragraph('103,81', S_CELLMR),
              Paragraph(pctx(data['fx']['dxy'][1]), S_CELLMR),
              Paragraph(pctx(data['fx']['dxy'][2]), S_CELLMR)]]
    S.append(table(rows, [CW*0.36, CW*0.16, CW*0.17, CW*0.15, CW*0.16], group_idx=gidx,
                   aligns={2: 'RIGHT', 3: 'RIGHT', 4: 'RIGHT'}))
    S.append(src('Πηγή: Yahoo Finance (BZF27, CLF27, μέταλλα, συνάλλαγμα), κλείσιμο 20/11/2026· εβδομάδα σε σχέση με '
                 '13/11. Το WTI Δεκεμβρίου (CLZ6) έληξε στις 20/11 στα 83,98 $.'))
    S.append(Paragraph('Στο συνάλλαγμα, ο δείκτης δολαρίου έκλεισε στις 103,81 μονάδες (+0,39% στην εβδομάδα) και το '
                       'EUR/USD στο 1,0970 (−0,73%), με το USD/JPY σχεδόν αμετάβλητο στις 159,71. Η κίνηση είναι συμβατή '
                       'με την τιμολόγηση αυστηρότερης πολιτικής στις ΗΠΑ και όχι με επιδείνωση των ευρωπαϊκών '
                       'θεμελιωδών.', S_BODY))
    S.append(Spacer(1, 5))
    S.append(Paragraph('ΗΜΕΡΟΛΟΓΙΟ', S_LABEL))
    S.append(Paragraph('Η εβδομάδα 23–27/11', S_H2))
    cal = [['Ημερομηνία', 'Γεγονός', 'Τι περιμένει η αγορά']]
    for a, b, ctext in [('Τρ. 24/11 · 10:00', 'ifo Γερμανίας, Νοέμβριος',
                         'Εκτίμηση 90,1 από 90,2. Πρώτη μέτρηση κλίματος μετά τις πωλήσεις στην τεχνολογία.'),
                        ('Τετ. 25/11 · 15:30', 'PCE ΗΠΑ, Οκτώβριος',
                         'Βασικός PCE 3,2–3,3% ετήσια, από 3,1%. Τελευταία μέτρηση πληθωρισμού πριν από τη Fed του Δεκεμβρίου.'),
                        ('Πέ. 26/11', 'Thanksgiving', 'Οι αμερικανικές αγορές κλειστές.'),
                        ('Πα. 27/11', 'Wall Street', 'Μειωμένο ωράριο, κλείσιμο 20:00 ώρα Αθήνας.')]:
        cal.append([Paragraph(a, S_CELL), Paragraph(b, S_CELLB), Paragraph(ctext, S_CELL)])
    S.append(table(cal, [CW*0.20, CW*0.26, CW*0.54], band=True))
    S.append(src('Ώρες Αθήνας. Πηγές: ifo Institute, BEA, NYSE (ωράριο αργιών). Οι εκτιμήσεις είναι μέσοι όροι αναλυτών.'))
    WATCH = [
        ('Περιθώρια high yield.', 'Αν η εβδομαδιαία διεύρυνση συνεχιστεί πάνω από 10 μ.β. για δεύτερη εβδομάδα, η '
         'πίεση μεταφέρεται από τις μετοχές στη χρηματοδότηση. Τιμές αναφοράς: 3,52% (ΗΠΑ) και 3,37% (Ευρώπη) στις 19/11.'),
        ('PCE 25/11.', 'Αν ο βασικός δείκτης βγει πάνω από 3,3%, η Fed δύσκολα θα δικαιολογήσει μείωση επιτοκίων τον '
         'Δεκέμβριο. '
         'Αν βγει κάτω από 3,1%, επανέρχεται το σενάριο μείωσης επιτοκίων, που ευνοεί τα μακροπρόθεσμα '
         'ομόλογα.'),
        ('VIX.', 'Αν κρατηθεί πάνω από 30 για τρεις συνεδριάσεις, οι συνθήκες ρευστότητας παραμένουν τεταμένες· '
         'τιμή αναφοράς 35,89.'),
        ('Ισοτιμία.', 'Το EUR/USD έκλεισε στο 1,0970. Αν κινηθεί κάτω από 1,09, οι εισαγωγικές πιέσεις στην ευρωζώνη '
         'αυξάνονται και ο πληθωρισμός του 4,0% γίνεται δυσκολότερος για την ΕΚΤ.'),
    ]
    panel = [[Paragraph('ΤΙ ΠΑΡΑΚΟΛΟΥΘΟΥΜΕ', S_WLABEL)]]
    for title, text in WATCH:
        panel.append([Paragraph(f'<font name="InterS" color="#e0c070">{title}</font> '
                                f'<font color="#e8e3d6">{text}</font>', S_WATCH)])
    wt = Table(panel, colWidths=[CW - 20])
    wt.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), NAVY),
                            ('LEFTPADDING', (0, 0), (-1, -1), 10), ('RIGHTPADDING', (0, 0), (-1, -1), 10),
                            ('TOPPADDING', (0, 0), (-1, -1), 8), ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                            ('TOPPADDING', (0, 0), (-1, 0), 10), ('BOTTOMPADDING', (0, -1), (-1, -1), 10)]))
    S.append(Spacer(1, 12))
    S.append(KeepTogether([wt]))
    S.append(Spacer(1, 16))

    # ---------------------------------------------------------------- page 6
    S.append(Paragraph('ΘΕΜΑΤΙΚΗ ΑΝΑΛΥΣΗ', S_LABEL))
    S.append(Paragraph('Από την κεφαλαιακή δαπάνη στην απόδοση του κεφαλαίου', S_HEAD))
    S.append(Paragraph('Ως τώρα, η ζήτηση για επεξεργαστές, cloud και μοντέλα αρκούσε για να δικαιολογήσει σχεδόν κάθε '
                       'αποτίμηση. Η εβδομάδα δείχνει ότι η αγορά ζητά πλέον μετρήσιμη απόδοση: πόση από τη δαπάνη θα '
                       'γίνει λειτουργικό κέρδος και ελεύθερη ταμειακή ροή. Για αυτό μια ισχυρή ανακοίνωση όπως της '
                       'Nvidia μπορεί να φέρει πτώση αντί για άνοδο.', S_BODY))
    S.append(Paragraph('Τι στηρίζει την εικόνα', S_H3))
    S.append(Paragraph('Η ζήτηση για inference, η υιοθέτηση από επιχειρήσεις και τα κρατικά προγράμματα τεχνητής '
                       'νοημοσύνης συνεχίζουν να αυξάνονται. Τα έσοδα της Nvidia υπερδιπλασιάστηκαν σε ένα έτος και η '
                       'διοίκηση αύξησε την πρόβλεψη ανάπτυξης για το οικονομικό έτος 2028 στο 75% από 70% (τηλεδιάσκεψη '
                       'αποτελεσμάτων, 17/11/2026· CNBC).', S_BODY))
    S.append(Paragraph('Τι την επιβαρύνει', S_H3))
    S.append(Paragraph('Η ένταση κεφαλαίου, η επάρκεια ενέργειας, η ρύθμιση και η συγκέντρωση των εσόδων σε λίγους '
                       'προμηθευτές. Όταν η αποτίμηση προεξοφλεί την παραγωγικότητα πριν αυτή εμφανιστεί στα περιθώρια, '
                       'μια καλή ανακοίνωση μπορεί να λειτουργήσει ως αφορμή για ρευστοποιήσεις.', S_BODY))
    S.append(Paragraph('Η διάκριση που βλέπουμε', S_H3))
    S.append(Paragraph('Εταιρείες με ελεύθερη ταμειακή ροή και συμβατική ισχύ τιμολόγησης διαφέρουν πλέον από '
                       'εταιρείες που τιμολογούνται μόνο για την έκθεσή τους στην τεχνητή νοημοσύνη. Η εβδομάδα το '
                       'έδειξε: η τεχνολογία έχασε 12,49% και τα Consumer Staples μόλις 2,05%.', S_BODY))
    S.append(Spacer(1, 10))
    disc = ('<b>Σημαντική γνωστοποίηση.</b> Το παρόν έχει αποκλειστικά ενημερωτικό χαρακτήρα και δεν αποτελεί '
            'επενδυτική συμβουλή, επενδυτική έρευνα ή σύσταση αγοράς ή πώλησης χρηματοπιστωτικών μέσων. Δεν λαμβάνει '
            'υπόψη τους επενδυτικούς στόχους, την οικονομική κατάσταση ή το επενδυτικό προφίλ του παραλήπτη. Οι '
            'αποδόσεις του παρελθόντος δεν αποτελούν ένδειξη μελλοντικών αποδόσεων. Οι επενδύσεις ενέχουν κινδύνους, '
            'συμπεριλαμβανομένης της απώλειας κεφαλαίου, και οι επενδύσεις σε ξένο νόμισμα επηρεάζονται από τη '
            'συναλλαγματική ισοτιμία. Οι απόψεις αντικατοπτρίζουν την εκτίμηση της Omen Finance κατά την ημερομηνία '
            'σύνταξης και μπορεί να αλλάξουν χωρίς ειδοποίηση. Η Omen Finance ενεργεί ως συνδεδεμένος αντιπρόσωπος '
            'της Merit ΑΕΠΕΥ. Η αναδιανομή επιτρέπεται μόνο αυτούσια.')
    box = Table([[Paragraph(disc, st('disc', 'Inter', 6.4, 9.4, MUTED))]], colWidths=[CW])
    box.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), BAND), ('LINEBEFORE', (0, 0), (0, -1), 2.2, GOLD_D),
                             ('LEFTPADDING', (0, 0), (-1, -1), 9), ('RIGHTPADDING', (0, 0), (-1, -1), 9),
                             ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
    S.append(box)
    S.append(Spacer(1, 9))
    S.append(Paragraph('Χρόνος δεδομένων: κλεισίματα Παρασκευής 20/11/2026· περιθώρια ομολόγων 19/11. Σύνταξη: '
                       'Σάββατο 21/11/2026.', S_SMALL))
    S.append(Paragraph('Πηγές: Yahoo Finance και IBKR (τιμές, συμβόλαια), WSJ Market Data (εύρος, όγκος), U.S. Department '
                       'of the Treasury (αποδόσεις), FRED/ICE BofA (περιθώρια), BEA, U.S. Census Bureau, U.S. Department '
                       'of Labor, Eurostat, ifo Institute, ΕΚΤ. Ειδήσεις: CNBC, Financial Times, GOV.UK, U.S. Treasury.', S_SMALL))

    d.build(S)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--date', default='2026-11-20')
    ap.add_argument('--data', type=Path)
    ap.add_argument('--out', type=Path)
    args = ap.parse_args(argv)
    data = json.loads((args.data or ROOT/'outputs'/args.date/f'weekly-{args.date}.json').read_text(encoding='utf-8'))
    out = args.out or ROOT/'outputs'/args.date/f'international-weekly-{args.date}.pdf'
    print(build(data, out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
