"""Build (and optionally send) the listmonk campaign for an institutional report.

Usage:
  build_campaign_email.py --date YYYY-MM-DD [--build] [--send] [--dry-run]

Reads outputs/<date>/report-draft.md (headline/thesis/takeaways) and
market-observations.json (verified closes), uploads the edition PDF under the
contract filename, composes the Greek email, creates a draft campaign on
template 5 / Default list, then optionally hands it to the list.

No number is written by hand: prices come from the observations file, prose
from the gated draft.  --dry-run writes the HTML locally and stops before any
network write.
"""
from __future__ import annotations

import argparse
import html as htmlmod
import importlib.util
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LISTMONK = Path('/home/hermes/projects/listmonk')
sys.path.insert(0, str(LISTMONK/'areas/scripts'))
spec = importlib.util.spec_from_file_location('build_campaign', LISTMONK/'areas/scripts/build_campaign.py')
bc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bc)

TEMPLATE_ID = 5
LIST_ID = 1
NAVY, GOLD, CREAM, BODY, MUTED = '#0C1A2E', '#C9A84C', '#F5F2EB', '#445066', '#6B7A8D'


def gr(value: float, decimals: int = 2) -> str:
    text = f'{value:,.{decimals}f}'
    return text.replace(',', 'X').replace('.', ',').replace('X', '.')


def section(md: str, number: int) -> list[str]:
    out, inside = [], False
    for line in md.splitlines():
        if re.match(rf'^## {number}\.', line):
            inside = True
            continue
        if inside and re.match(r'^## \d\.', line):
            break
        if inside:
            out.append(line)
    return out


def first_paragraph(lines: list[str]) -> str:
    buff = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(('###', '|', 'Source:', '#')):
            if buff:
                break
            continue
        if stripped:
            buff.append(stripped)
        elif buff:
            break
    return ' '.join(buff)


def takeaways(lines: list[str], limit: int = 4) -> list[str]:
    items, capture = [], False
    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith(('### key takeaways', '### βασικά')):
            capture = True
            continue
        if capture:
            if stripped.startswith('###') or stripped.startswith('Source:'):
                break
            if stripped.startswith(('- ', '•', '●')):
                items.append(stripped.lstrip('-•● ').strip())
    return items[:limit]


def clean(text: str) -> str:
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    text = re.sub(r'<[^>]+>', '', text)
    return htmlmod.escape(text.strip())


def body_html(day: str, thesis: str, points: list[str], heroes: list[tuple[str, str, str]], pdf_url: str) -> str:
    cards = ''.join(
        f'<td width="33%" valign="top" style="padding:8px 10px;border-left:1px solid #ddd8ce;">'
        f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:10px;letter-spacing:1px;color:{MUTED};">{label}</div>'
        f'<div style="font-family:Georgia,serif;font-size:20px;color:{NAVY};padding-top:3px;">{value}</div>'
        f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:11px;color:{BODY};">{delta}</div></td>'
        for label, value, delta in heroes)
    bullets = ''.join(
        f'<tr><td style="padding:6px 0 6px 14px;font-family:Georgia,serif;font-size:14px;line-height:21px;color:{BODY};">'
        f'<span style="color:{GOLD};">▪</span> {htmlmod.escape(p)}</td></tr>' for p in points)
    return f'''<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{CREAM}">
<tr><td align="center" style="padding:26px 12px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" bgcolor="#ffffff" style="max-width:600px;">
<tr><td style="padding:22px 24px 10px 24px;">
<div style="font-family:Arial,Helvetica,sans-serif;font-size:10px;letter-spacing:2px;color:{GOLD};">OMEN FINANCE · ΘΕΣΜΙΚΗ ΕΚΘΕΣΗ ΑΓΟΡΩΝ</div>
<div style="font-family:Georgia,serif;font-size:26px;line-height:32px;color:{NAVY};padding-top:8px;">Διεθνείς αγορές, {day}</div>
<div style="height:2px;background:{GOLD};margin-top:12px;"></div>
</td></tr>
<tr><td style="padding:6px 24px 0 24px;font-family:Georgia,serif;font-size:15px;line-height:23px;color:{BODY};">{clean(thesis)}</td></tr>
<tr><td style="padding:16px 14px 4px 14px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>{cards}</tr></table></td></tr>
<tr><td style="padding:10px 24px 0 24px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{bullets}</table></td></tr>
<tr><td align="center" style="padding:20px 24px 6px 24px;">
<a href="{pdf_url}" style="display:inline-block;background:{NAVY};color:#ffffff;text-decoration:none;font-family:Arial,Helvetica,sans-serif;font-size:13px;letter-spacing:1px;padding:13px 26px;">ΔΙΑΒΑΣΤΕ ΤΗΝ ΠΛΗΡΗ ΕΚΘΕΣΗ (PDF)</a></td></tr>
<tr><td style="padding:14px 24px 22px 24px;font-family:Arial,Helvetica,sans-serif;font-size:10px;line-height:16px;color:{MUTED};">
Κλεισίματα {day}; οι τιμές είναι από τα επίσημα αρχεία κλεισίματος και δεν αποτελούν σύσταση ή πρόβλεψη.
Η παρούσα ενημέρωση έχει πληροφοριακό χαρακτήρα.</td></tr>
</table></td></tr></table>'''


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--date', required=True)
    ap.add_argument('--build', action='store_true')
    ap.add_argument('--send', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args(argv)
    day = args.date
    outdir = ROOT/'outputs'/day
    draft = outdir/'report-draft.md'
    pdf = outdir/f'institutional-markets-{day}.pdf'
    if not draft.exists() or not pdf.exists():
        print(f'missing draft/pdf in {outdir}', file=sys.stderr)
        return 1
    md = draft.read_text(encoding='utf-8')
    obs = json.loads((outdir/'market-observations.json').read_text(encoding='utf-8'))

    def row(block: str, symbol: str) -> dict:
        return obs[block][symbol]

    spx, ndx = row('indices', '^GSPC'), row('indices', '^IXIC')
    heroes = [
        ('S&P 500', gr(spx['report']['close']), f"{spx['daily_pct']:+.2f}% · YTD {spx['ytd_pct']:+.2f}%"),
        ('NASDAQ', gr(ndx['report']['close']), f"{ndx['daily_pct']:+.2f}% · YTD {ndx['ytd_pct']:+.2f}%"),
        ('10ετές ΗΠΑ', f"{json.loads((outdir/'rates-observations.json').read_text())['curve']['report']['values']['10Y']:.2f}%".replace('.', ','),
         f"10-2: {json.loads((outdir/'rates-observations.json').read_text())['spread_10y_2y_bp']['report']:.0f} μ.β."),
    ]
    thesis = first_paragraph(section(md, 1))
    points = takeaways(section(md, 1)) or [
        f"S&P 500 {gr(spx['report']['close'])} ({spx['daily_pct']:+.2f}%)",
        f"NASDAQ {gr(ndx['report']['close'])} ({ndx['daily_pct']:+.2f}%)",
    ]

    pdf_name = f'institutional-markets-{day}.pdf'
    if args.dry_run:
        local = outdir/'email-preview.html'
        local.write_text(body_html(day, thesis, points, heroes, f'https://MEDIA_URL/{pdf_name}'), encoding='utf-8')
        print(local)
        return 0

    cfg = bc.creds()
    root_url = None
    code, lists = bc.api_json(cfg, 'GET', '/api/lists')
    if code == '200':
        root_url = None
    have = bc.existing_media(cfg)
    if pdf_name in have:
        bc.api_json(cfg, 'DELETE', f"/api/media/{have[pdf_name]['id']}")
    data = bc.upload(cfg, str(pdf), pdf_name)
    pdf_url = data['url']
    size = bc.remote_size(pdf_url)
    if size != pdf.stat().st_size:
        print(f'media size mismatch: {size} != {pdf.stat().st_size}', file=sys.stderr)
        return 1
    print('media ok', pdf_url, size)

    content = body_html(day, thesis, points, heroes, pdf_url)
    (outdir/'campaign-body.html').write_text(content, encoding='utf-8')
    left = content.count('MEDIA_URL') + content.count('{{')
    if left:
        print(f'{left} placeholders left', file=sys.stderr)
        return 1
    if not args.build and not args.send:
        print('body ready; pass --build to create the draft')
        return 0

    subject = f"Θεσμική Έκθεση Αγορών · {day[8:10]}/{day[5:7]} · S&P 500 {gr(spx['report']['close'])} ({spx['daily_pct']:+.2f}%)"
    payload = {
        'name': f'Θεσμική Έκθεση Αγορών · {day[8:10]}/{day[5:7]}',
        'subject': subject,
        'from_email': 'Omen Finance <newsletter@omenfinance.com>',
        'type': 'regular', 'content_type': 'html', 'body': content,
        'template_id': TEMPLATE_ID, 'messenger': 'email', 'archive': True,
        'lists': [LIST_ID], 'headers': [],
    }
    code, created = bc.api_json(cfg, 'POST', '/api/campaigns', payload, timeout=120)
    if code != '200':
        print(f'create failed {code}: {created}', file=sys.stderr)
        return 1
    cid = created['data']['id']
    checks = bc.preview_checks(cfg, cid)
    print('campaign', cid, checks)
    if checks.get('leftover_tpl') or checks.get('leftover_media') or not checks.get('open_pixel'):
        print('preview failed', file=sys.stderr)
        return 1
    (outdir/'campaign-run.json').write_text(json.dumps(
        {'campaign_id': cid, 'subject': subject, 'pdf_url': pdf_url, 'checks': checks}, indent=2), encoding='utf-8')

    if not args.send:
        print('draft created; not sent')
        return 0
    code, _ = bc.api(cfg, 'PUT', f'/api/campaigns/{cid}/status', {'status': 'running'}, timeout=120)
    if code != '200':
        print(f'send failed {code}', file=sys.stderr)
        return 1
    code, after = bc.api_json(cfg, 'GET', f'/api/campaigns/{cid}')
    status = (after.get('data') or {}).get('status')
    print('status after handoff:', status)
    return 0 if status in ('running', 'finished') else 1


if __name__ == '__main__':
    sys.exit(main())
