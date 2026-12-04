"""Pinned institutional writer; prompt assembly is immutable and auditable."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(Path(__file__).resolve().parent))
from assemble_prompt import assemble, verified_source


def prepare(report_date,evidence_path,outdir,root=ROOT):
    evidence_path=Path(evidence_path)
    packet=json.loads(evidence_path.read_text(encoding='utf-8'))
    if packet.get('status')!='verified_close':
        raise ValueError('Research packet must assert verified_close; an intraday or sparse snapshot cannot satisfy this prompt')
    if packet.get('report_date')!=report_date:
        raise ValueError('Research packet date does not match the Report Date')
    sources=packet.get('sources') or []
    if len(sources)<2 or any(not item.get('url','').startswith('https://') or not item.get('retrieved_utc') for item in sources):
        raise ValueError('Research packet needs at least two dated source records')
    if not str(packet.get('research_notes','')).strip():
        raise ValueError('Research packet has no evidence notes')
    text=assemble(report_date,evidence_path.read_text(encoding='utf-8'),root)
    outdir=Path(outdir)
    outdir.mkdir(parents=True,exist_ok=True)
    prompt_path=outdir/'writer-prompt-v1.txt'
    prompt_path.write_text(text,encoding='utf-8')
    if evidence_path.resolve()!=Path(outdir/'research-evidence.json').resolve():
        shutil.copyfile(evidence_path,outdir/'research-evidence.json')
    source=verified_source(root)
    manifest=json.loads((Path(root)/'prompts/manifest.json').read_text(encoding='utf-8'))
    (outdir/'prompt-provenance.json').write_text(json.dumps({
        'source_file':f"prompts/{manifest['active_prompt']}",
        'source_sha256':hashlib.sha256(source.encode('utf-8')).hexdigest(),
        'overlay_file':'prompts/morning-briefing-pdf-overlay.md',
        'evidence_sha256':hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
        'assembled_sha256':hashlib.sha256(text.encode('utf-8')).hexdigest(),
        'report_date':report_date,'writer_model':'deepseek/deepseek-v4.1-flash',
        'provider':'opencode-go','reasoning':'max',
    },ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return prompt_path


def run(report_date,evidence_path,outdir,root=ROOT):
    prompt_path=prepare(report_date,evidence_path,outdir,root)
    outdir=Path(outdir)
    cmd=['hermes','-m','deepseek/deepseek-v4.1-flash','--provider','opencode-go',
         '--reasoning','max','-z',prompt_path.read_text(encoding='utf-8'),
         '--usage-file',str(outdir/'writer-usage.json')]
    result=subprocess.run(cmd,text=True,capture_output=True,timeout=1200,cwd=str(root))
    (outdir/'writer-stderr.txt').write_text(result.stderr,encoding='utf-8')
    if result.returncode:
        raise RuntimeError('Writer failed: inspect writer-stderr.txt')
    if not result.stdout.strip().startswith('# Omen Finance') or 'DXA Capital' in result.stdout:
        raise ValueError('Output did not use the approved Omen Finance issuer; held for review')
    draft=outdir/'report-draft.md'
    draft.write_text(result.stdout,encoding='utf-8')
    pdf=outdir/f'institutional-markets-{report_date}.pdf'
    builder=Path(root)/'areas/build_institutional_pdf.py'
    checked=subprocess.run([sys.executable,str(builder),str(draft),str(pdf)],
                           text=True,capture_output=True,timeout=120,cwd=str(root))
    (outdir/'renderer-log.txt').write_text(checked.stdout+'\n'+checked.stderr,encoding='utf-8')
    if checked.returncode: raise ValueError('Draft failed institutional PDF gates; inspect renderer-log.txt')
    return pdf


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true',help='Verify immutable WhatsApp prompt and exit')
    parser.add_argument('--date',help='Completed Report Date YYYY-MM-DD')
    parser.add_argument('--evidence',type=Path,help='Saved, verified-close research JSON')
    parser.add_argument('--outdir',type=Path,help='Dated audit/output directory')
    parser.add_argument('--run',action='store_true',help='Execute pinned writer and gated PDF build; default is prepare-only')
    args=parser.parse_args()
    if args.check and not (args.date or args.evidence or args.outdir or args.run):
        print('Source prompt verified:',hashlib.sha256(verified_source().encode()).hexdigest()); return
    if not (args.date and args.evidence and args.outdir):
        parser.error('require --date --evidence --outdir (and optionally --run)')
    result=run(args.date,args.evidence,args.outdir) if args.run else prepare(args.date,args.evidence,args.outdir)
    print(result)

if __name__=='__main__': main()
