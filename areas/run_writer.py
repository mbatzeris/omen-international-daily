"""One pinned model pass; save exact stdout, stderr, usage for audit."""
import json
import subprocess
import sys
from pathlib import Path

root=Path('/home/hermes/projects/international-markets-daily')
out=root/'outputs/2026-10-26'
prompt=(root/'areas/writer_instructions.txt').read_text()+'\n'+(out/'writer-evidence.json').read_text()
(out/'writer-prompt-deepseek.txt').write_text(prompt)
cmd=['hermes','-m','deepseek/deepseek-v4.1-flash','--provider','opencode-go','--reasoning','max',
     '-z',prompt,'--usage-file',str(out/'writer-usage-deepseek.json')]
p=subprocess.run(cmd,text=True,capture_output=True,timeout=900,cwd=str(root))
(out/'writer-stderr-deepseek.txt').write_text(p.stderr)
if p.returncode: raise SystemExit('Pinned writer failed (exit %d); see writer-stderr-deepseek.txt'%p.returncode)
if not p.stdout.strip().startswith('# Omen Finance'):
    raise SystemExit('Pinned writer returned non-report text; held for review')
(out/'report-draft-deepseek.md').write_text(p.stdout,encoding='utf-8')
print('Wrote',out/'report-draft-deepseek.md','chars',len(p.stdout))
