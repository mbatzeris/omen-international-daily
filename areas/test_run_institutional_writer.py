"""The future institutional writer must use the immutable WhatsApp prompt."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('institutional_writer',ROOT/'areas/run_institutional_writer.py')
mod=importlib.util.module_from_spec(spec)
if spec.loader: spec.loader.exec_module(mod)

class InstitutionalWriterTests(unittest.TestCase):
    def test_prepare_archives_exact_prompt_and_evidence_identity(self):
        with tempfile.TemporaryDirectory(dir='/home/hermes/.hermes/cache/scratch') as tmp:
            base=Path(tmp)
            packet=base/'evidence.json'
            packet.write_text(json.dumps({'report_date':'2026-10-23','status':'verified_close',
               'sources':[{'url':'https://example.com/a','retrieved_utc':'2026-10-24T00:00:00Z'},
                          {'url':'https://example.org/b','retrieved_utc':'2026-10-24T00:01:00Z'}],
               'research_notes':'TEST PACKET, NOT MARKET DATA'}))
            prompt_path=mod.prepare('2026-10-23',packet,base/'run',ROOT)
            text=prompt_path.read_text()
            active=json.loads((ROOT/'prompts/manifest.json').read_text())['active_prompt']
            source=(ROOT/'prompts'/active).read_text()
            self.assertTrue(text.startswith(source))
            self.assertNotIn('DXA Capital',text)
            self.assertIn('TEST PACKET, NOT MARKET DATA',text)
            self.assertIn('Omen Finance',text)
            manifest=json.loads((base/'run/prompt-provenance.json').read_text())
            self.assertEqual(manifest['source_sha256'],json.loads((ROOT/'prompts/manifest.json').read_text())['sha256'])
            self.assertEqual(manifest['source_file'],'prompts/institutional-market-report-v2.md')

    def test_prepare_rejects_old_incomplete_snapshot(self):
        old=ROOT/'outputs/2026-10-26/writer-evidence.json'
        with tempfile.TemporaryDirectory(dir='/home/hermes/.hermes/cache/scratch') as tmp:
            with self.assertRaisesRegex(ValueError,'verified_close'):
                mod.prepare('2026-10-26',old,Path(tmp),ROOT)

if __name__=='__main__': unittest.main()
