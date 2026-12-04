"""Design-only PDF from historical Markdown; no collection, live validation or delivery.
Usage: python build_pilot.py source.md output.pdf
"""
import re
import sys
from pathlib import Path
from html import escape
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether
from reportlab.graphics.shapes import Drawing, Rect, Line, String

FONT=Path('/home/manolisb/Projects/Reports/Morning-Briefing-v05/fonts')
for n,f in [('LitR','Literata-Regular.ttf'),('LitB','Literata-Bold.ttf'),('IntR','Inter-Regular.ttf'),('IntB','Inter-Bold.ttf')]:
    pdfmetrics.registerFont(TTFont(n,str(FONT/f)))
pdfmetrics.registerFontFamily('IntR',normal='IntR',bold='IntB')
pdfmetrics.registerFontFamily('LitR',normal='LitR',bold='LitB')
BG=HexColor('#FAF7F1'); INK=HexColor('#1B2740'); NAVY=HexColor('#1E3A5F')
GOLD=HexColor('#A8841F'); MUTED=HexColor('#5A5A5A'); GRID=HexColor('#E5DECF')
BAND=HexColor('#EFE8D8'); GREEN=HexColor('#1D7A4C'); RED=HexColor('#B3372F')
W,H=A4; M=40; CW=W-2*M
S=lambda n,f,z,l,c=INK,**kw: ParagraphStyle(n,fontName=f,fontSize=z,leading=l,textColor=c,**kw)
kick=S('k','IntB',7.5,11,GOLD,spaceAfter=3)
head=S('h','LitB',21,29,spaceAfter=8)
sect=S('s','LitB',12.5,18,NAVY,spaceAfter=6)
body=S('b','IntR',8.2,13.7,spaceAfter=7)
small=S('sm','IntR',7,10.5,MUTED,spaceAfter=4)
srcstyle=S('src','IntR',6.5,9.5,MUTED,spaceAfter=9)
cell=S('c','IntR',7.1,10.5)
cellh=S('ch','IntB',7.1,10.5,NAVY)

def rich(x):
    return re.sub(r'\*\*(.*?)\*\*',r'<b>\1</b>',escape(x.strip()))

def blocks(lines):
    result=[]; rows=[]
    def flush():
        nonlocal rows
        if rows: result.append(('table',rows)); rows=[]
    for line in lines:
        t=line.strip()
        if t.startswith('|'):
            if not re.fullmatch(r'[|\s:\-]+',t): rows.append([v.strip() for v in t.strip('|').split('|')])
            continue
        flush()
        if t and t!='---': result.append(('source' if t.startswith('Πηγή:') else 'text',t))
    flush(); return result

def table(rows):
    n=max(map(len,rows)); widths={5:[90,75,95,95,CW-355],4:[110,117,110,CW-337],3:[155,175,CW-330]}.get(n,[CW/n]*n)
    data=[[Paragraph(rich(row[i]) if i<len(row) else '',cellh if j==0 else cell) for i in range(n)] for j,row in enumerate(rows)]
    t=Table(data,colWidths=widths,repeatRows=1,hAlign='LEFT')
    t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),BAND),('ROWBACKGROUNDS',(0,1),(-1,-1),[BG,HexColor('#F3EEE5')]),
                           ('LINEBELOW',(0,0),(-1,0),.8,GOLD),('LINEBELOW',(0,1),(-1,-1),.35,GRID),
                           ('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),
                           ('RIGHTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),5),
                           ('BOTTOMPADDING',(0,0),(-1,-1),5)]))
    return t

def performance_chart(indices):
    """Historical daily index changes parsed from the Markdown table."""
    values=[]
    for row in indices:
        if len(row)<3: continue
        m=re.search(r'([+–-]?\d+,\d+)%',row[2])
        if m:
            values.append((row[0],float(m.group(1).replace('–','-').replace(',','.')),row[2]))
    if not values: return None
    height=26+len(values)*21
    d=Drawing(CW,height); mid=275; d.add(Line(mid,7,mid,height-7,strokeColor=GRID,strokeWidth=1))
    scale=190/max(abs(v) for _,v,_ in values)
    for j,(label,value,shown) in enumerate(values):
        y=height-22-j*21
        d.add(String(5,y,label,fontName='IntR',fontSize=7.4,fillColor=INK))
        width=max(2,abs(value)*scale)
        d.add(Rect(mid if value>=0 else mid-width,y-1,width,9,fillColor=GREEN if value>=0 else RED,strokeColor=None))
        d.add(String(CW-4,y,shown,fontName='IntB',fontSize=7.4,textAnchor='end',fillColor=GREEN if value>=0 else RED))
    return d

def chrome(c,d):
    c.saveState(); c.setFillColor(BG); c.rect(0,0,W,H,stroke=0,fill=1)
    c.setStrokeColor(GRID); c.line(M,46,W-M,46)
    c.setFillColor(MUTED); c.setFont('IntR',6.4)
    c.drawString(M,34,'OMEN FINANCE · Διεθνείς Αγορές · ΙΣΤΟΡΙΚΟ ΔΕΙΓΜΑ')
    c.drawRightString(W-M,34,f'Σελίδα {d.page} · 01/10/2026')
    c.drawString(M,23,'Δείγμα σχεδιασμού — όχι τρέχουσες τιμές, σύσταση ή επενδυτική συμβουλή.')
    c.setFillColor(GOLD); c.setFont('IntB',7); c.drawRightString(W-M,H-27,'PILOT · ΟΧΙ ΓΙΑ ΔΙΑΝΟΜΗ')
    c.restoreState()

def build(inp,out):
    lines=inp.read_text(encoding='utf-8').splitlines()
    title=next((x[2:] for x in lines if x.startswith('# ')), 'Ημερήσια Επισκόπηση Αγορών')
    edition=next((x.strip('*') for x in lines if x.startswith('**') and '2026' in x),'01/10/2026')
    sections=[]
    for line in lines:
        if line.startswith('## '): sections.append([re.sub(r'^\d+\.\s*','',line[3:]),[]])
        elif sections: sections[-1][1].append(line)
    if not sections: raise ValueError('No sections in Markdown')
    summary=next((v for k,v in blocks(sections[0][1]) if k=='text'),'')
    indices=next((v[1:] for k,v in blocks(sections[1][1]) if k=='table'),[]) if len(sections)>1 else []
    mast=Table([[Paragraph('O M E N<br/><font color="#A8841F" size="8">F I N A N C E</font>',S('brand','LitR',18,20)),
                 Paragraph('Δ Ι Ε Θ Ν Ε Ι Σ  Α Γ Ο Ρ Ε Σ<br/>'+rich(edition),S('ed','IntR',8,14,alignment=TA_RIGHT))]],colWidths=[170,CW-170])
    mast.setStyle(TableStyle([('LINEBELOW',(0,0),(-1,-1),1,INK),('VALIGN',(0,0),(-1,-1),'BOTTOM'),
                              ('BOTTOMPADDING',(0,0),(-1,-1),10),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0)]))
    story=[mast,Spacer(1,14),Paragraph('ΙΣΤΟΡΙΚΟ ΔΕΙΓΜΑ ΣΧΕΔΙΑΣΜΟΥ · 01/10/2026',kick),Paragraph(rich(title),head)]
    def box(text):
        t=Table([[Paragraph(text,body)]],colWidths=[CW]); t.setStyle(TableStyle([
            ('BACKGROUND',(0,0),(-1,-1),BAND),('LINEBEFORE',(0,0),(0,0),4,NAVY),
            ('LEFTPADDING',(0,0),(-1,-1),12),('RIGHTPADDING',(0,0),(-1,-1),12),
            ('TOPPADDING',(0,0),(-1,-1),10),('BOTTOMPADDING',(0,0),(-1,-1),5)])); return t
    story += [box('ΣΧΕΔΙΑΣΤΙΚΟ PILOT. Ιστορικό κείμενο 01/10/2026· καμία τιμή δεν ελέγχθηκε εκ νέου ως σημερινή.'),
              Spacer(1,14),Paragraph('ΤΟ ΕΝΑ ΜΕΓΑΛΟ ΘΕΜΑ',kick),Paragraph(rich(sections[0][0]),sect),box(rich(summary)),
              Spacer(1,14),Paragraph('ΒΑΡΟΜΕΤΡΟ · ΚΛΕΙΣΙΜΑ 30/09/2026',kick)]
    tiles=[]
    for row in indices[:6]:
        if len(row)<3: continue
        col=GREEN if row[2].startswith('+') else RED if row[2].startswith(('–','-')) else NAVY
        tiles.append([Paragraph(rich(row[0]),small),Paragraph(rich(row[1]),S('v','LitB',12,17)),
                      Paragraph(rich(row[2]),S('delta','IntB',8,12,col))])
    if tiles:
        while len(tiles)<6: tiles.append([])
        grid=Table([tiles[:3],tiles[3:6]],colWidths=[CW/3]*3)
        grid.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),BAND),('INNERGRID',(0,0),(-1,-1),.5,GRID),
                                  ('BOX',(0,0),(-1,-1),.5,GRID),('VALIGN',(0,0),(-1,-1),'TOP'),
                                  ('TOPPADDING',(0,0),(-1,-1),9),('BOTTOMPADDING',(0,0),(-1,-1),9)]))
        story += [grid,Spacer(1,7),Paragraph('Ιστορικές τιμές από το αρχειοθετημένο κείμενο· όχι live στοιχεία.',srcstyle)]
    chart=performance_chart(indices)
    if chart:
        story += [Spacer(1,12),Paragraph('ΔΙΑΓΡΑΜΜΑ 1 · ΗΜΕΡΗΣΙΑ ΜΕΤΑΒΟΛΗ ΔΕΙΚΤΩΝ 30/09',kick),chart,
                  Paragraph('Πηγή: ο ιστορικός πίνακας της αναφοράς 01/10/2026· όχι σημερινή συνεδρίαση.',srcstyle)]
    story.append(PageBreak())
    for i,(label,content) in enumerate(sections,1):
        story.append(KeepTogether([Paragraph(f'ΕΝΟΤΗΤΑ {i:02d} · ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ',kick),Paragraph(rich(label),sect),
                  Table([['']],colWidths=[CW],style=TableStyle([('LINEBELOW',(0,0),(-1,-1),.7,GOLD)])),Spacer(1,7)]))
        for typ,item in blocks(content):
            story.append(table(item) if typ=='table' else Paragraph(rich(item),srcstyle if typ=='source' else body))
            if typ=='table': story.append(Spacer(1,8))
        story.append(Spacer(1,10))
    out.parent.mkdir(parents=True,exist_ok=True)
    doc=BaseDocTemplate(str(out),pagesize=A4,leftMargin=M,rightMargin=M,topMargin=40,bottomMargin=58,
                        title='Omen Finance · Διεθνείς Αγορές · ιστορικό pilot',author='Omen Finance')
    doc.addPageTemplates(PageTemplate(id='all',frames=[Frame(M,58,CW,H-98,id='main')],onPage=chrome))
    doc.build(story); print(out)

if __name__=='__main__':
    build(Path(sys.argv[1]),Path(sys.argv[2]))
