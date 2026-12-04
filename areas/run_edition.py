"""One-command production run for the Omen Institutional Market Report.

Usage:
  run_edition.py --date YYYY-MM-DD [--econ FILE] [--news FILE] [--run]
  run_edition.py --date YYYY-MM-DD --checks-only
  run_edition.py --watchdog

Stages: collect_market -> collect_rates -> make_evidence -> prompt -> writer ->
render -> structural checks.  Everything is derived from --date.  Any failed
stage stops the run with a nonzero exit and never leaves a half-built PDF at the
canonical path (the renderer publishes atomically).

Without --run it stops after the prompt and evidence packet (prepare-only).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import edition as E  # noqa: E402
import run_institutional_writer as W  # noqa: E402

PY = '/home/hermes/projects/morning-briefing/.venv/bin/python'
PROVIDERS = re.compile(r'\b(Yahoo|FRED|Bloomberg|Reuters|CME|Investing\.com)\b')


class StageError(RuntimeError):
    pass


def run(cmd: list[str], log: Path) -> None:
    result = subprocess.run(cmd, text=True, capture_output=True, cwd=str(ROOT))
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text((result.stdout or '') + (result.stderr or ''), encoding='utf-8')
    if result.returncode:
        raise StageError(f'{Path(cmd[1]).name if len(cmd) > 1 else cmd[0]} exited {result.returncode}; see {log}')


def structural_checks(markdown: Path, pdf: Path) -> dict:
    text = markdown.read_text(encoding='utf-8')
    sections = re.findall(r'^## (\d)\.', text, re.M)
    blocks = 0
    inside = False
    for line in text.splitlines():
        is_row = line.strip().startswith('|')
        if is_row and not inside:
            blocks += 1
        inside = is_row
    sources = [ln for ln in text.splitlines() if ln.startswith('Source:')]
    problems = []
    if sections != [str(i) for i in range(1, 10)]:
        problems.append(f'sections {sections} != 1..9')
    if blocks < 6:
        problems.append(f'only {blocks} markdown tables (need 6+)')
    if len(sources) < 10:
        problems.append(f'only {len(sources)} Source lines (need 10+)')
    leaks = [ln for ln in text.splitlines()
             if not ln.startswith('Source:') and PROVIDERS.search(ln)
             and not ln.startswith('|')]
    if leaks:
        problems.append(f'provider name in body prose: {leaks[:2]}')
    homoglyphs = re.findall(r'[\u0370-\u03ff][A-Za-z]', text)
    if homoglyphs:
        problems.append(f'mixed-script lookalikes: {homoglyphs[:5]}')

    import pymupdf
    doc = pymupdf.open(str(pdf))
    pdf_text = '\n'.join(page.get_text() for page in doc)
    flat = re.sub(r'\s+', ' ', pdf_text)
    if '|' in pdf_text:
        problems.append('raw markdown pipes rendered in PDF')
    if not 4 <= doc.page_count <= 14:
        problems.append(f'{doc.page_count} pages outside 4-14')
    for name in ('S&P 500', 'NASDAQ Composite', 'Dow Jones Industrial', 'DAX (Germany)',
                 'CAC 40 (France)', 'FTSE 100 (UK)'):
        if name not in flat:
            problems.append(f'index missing from PDF: {name}')
    if not re.search(r'\d{1,3},\d{3}\.\d{2}', flat):
        problems.append('no thousands-separated two-decimal index level in PDF')
    doc.close()
    return {'sections': len(sections), 'tables': blocks, 'source_lines': len(sources),
            'problems': problems}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--date')
    ap.add_argument('--econ', type=Path)
    ap.add_argument('--news', type=Path)
    ap.add_argument('--internals', type=Path)
    ap.add_argument('--run', action='store_true')
    ap.add_argument('--checks-only', action='store_true')
    ap.add_argument('--watchdog', action='store_true')
    args = ap.parse_args(argv)

    if args.watchdog:
        today = dt.datetime.now(dt.timezone.utc)
        probe = today.date() if today.hour >= 22 else E.prior_session(today.date())
        while probe.weekday() > 4:
            probe -= dt.timedelta(days=1)
        pdf = ROOT/'outputs'/probe.isoformat()/f'institutional-markets-{probe.isoformat()}.pdf'
        if pdf.exists():
            print(f'OK {probe}: {pdf}')
            return 0
        print(f'MISSING EDITION for completed session {probe}: {pdf}', file=sys.stderr)
        return 2

    if not args.date:
        ap.error('--date is required')
    report = E.parse_report_date(args.date)
    outdir = ROOT/'outputs'/report.isoformat()
    logs = outdir/'logs'
    outdir.mkdir(parents=True, exist_ok=True)
    draft = outdir/'report-draft.md'
    pdf = outdir/f'institutional-markets-{report.isoformat()}.pdf'

    if args.checks_only:
        result = structural_checks(draft, pdf)
        (outdir/'checks.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps(result, indent=2))
        return 1 if result['problems'] else 0

    try:
        market_python = ROOT/'.venv/bin/python'
        collect_py = str(market_python) if market_python.exists() else PY
        run([collect_py, str(HERE/'collect_market.py'), '--date', report.isoformat()], logs/'collect_market.log')
        run([PY, str(HERE/'collect_rates.py'), '--date', report.isoformat()], logs/'collect_rates.log')
        evidence_cmd = [PY, str(HERE/'make_evidence.py'), '--date', report.isoformat()]
        if args.econ:
            evidence_cmd += ['--econ', str(args.econ)]
        if args.news:
            evidence_cmd += ['--news', str(args.news)]
        if args.internals:
            evidence_cmd += ['--internals', str(args.internals)]
        run(evidence_cmd, logs/'evidence.log')
        W.prepare(report.isoformat(), outdir/'research-evidence.json', outdir, ROOT)
        print('prepared:', outdir/'writer-prompt-v1.txt')
        if not args.run:
            return 0
        run([PY, str(HERE/'writer_api.py'), '--date', report.isoformat()],
            logs/'writer.log')
        run([PY, str(HERE/'build_institutional_pdf.py'), str(draft), str(pdf)],
            logs/'renderer.log')
    except StageError as exc:
        print(f'EDITION FAILED: {exc}', file=sys.stderr)
        return 1

    result = structural_checks(draft, pdf)
    (outdir/'checks.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    if result['problems']:
        print('CHECKS FAILED: ' + '; '.join(result['problems']), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    print(pdf)
    return 0


if __name__ == '__main__':
    sys.exit(main())
