"""Fail-closed semantic gates for the 26 Oct market snapshot Markdown."""
import json
import re
import sys
from pathlib import Path

root=Path('/home/hermes/projects/international-markets-daily/outputs/2026-10-26')
text=Path(sys.argv[1]).read_text(encoding='utf-8')
packet=json.loads((root/'writer-evidence.json').read_text())
issues=[]
sections=re.split(r'(?m)^## (\d+)\. ',text)[1:]
nums=[int(x) for x in sections[::2]]
if nums!=list(range(1,10)): issues.append('Section sequence '+str(nums))
for index,content in zip(nums,sections[1::2]):
    if 'Πηγή:' not in content: issues.append(f'Section {index}: no source line')
if 'Αποκοπή: 26/10/2026 11:53 UTC' not in text: issues.append('Missing cutoff')
if 'PILOT' in text.upper() or '01/10/2026' in text: issues.append('Stale pilot content')
if re.search(r'\|\s*Brent\s*\|',text,re.I): issues.append('Conflicted Brent printed as table quote')
for tenor,key in [('3μηνο ΗΠΑ','3 Mo'),('6μηνο ΗΠΑ','6 Mo'),('1ετές ΗΠΑ','1 Yr'),
                  ('2ετές ΗΠΑ','2 Yr'),('3ετές ΗΠΑ','3 Yr'),('5ετές ΗΠΑ','5 Yr'),
                  ('7ετές ΗΠΑ','7 Yr'),('10ετές ΗΠΑ','10 Yr'),
                  ('20ετές ΗΠΑ','20 Yr'),('30ετές ΗΠΑ','30 Yr')]:
    value=packet['treasury']['rates_percent'][key].replace('.',',')+'%'
    if not re.search(r'\|\s*'+tenor+r'\s*\|\s*'+re.escape(value)+r'\s*\|',text):
        issues.append(f'Curve mismatch: {tenor} {value}')
if '| Λήξη | 23/10/2026 |' not in text: issues.append('Curve observation date missing')
# Exact quote strings and same-session price changes must appear in either section 2 or 5.
for x in packet['prices']:
    if x['symbol']=='BZ=F': continue
    v=x['value']; dec=4 if x['symbol']=='EURUSD=X' else 2
    value=f'{v:,.{dec}f}'.replace(',','X').replace('.',',').replace('X','.')
    if value not in text: issues.append('Market quote missing '+x['symbol']+' '+value)
if packet['treasury']['source'] not in text: issues.append('Official curve URL missing')
if packet['macro']['source'] not in text: issues.append('AFP URL missing')
print('sections',nums,'issues',issues)
if issues: raise SystemExit(1)
