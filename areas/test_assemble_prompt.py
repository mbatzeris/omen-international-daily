"""Prompt provenance and reusable assembly gates."""
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('institutional_assembler',ROOT/'areas/assemble_prompt.py')
mod=importlib.util.module_from_spec(spec)
if spec.loader: spec.loader.exec_module(mod)

class PromptContractTests(unittest.TestCase):
    def test_whatsapp_source_is_fixed(self):
        original=mod.verified_source(ROOT)
        manifest=json.loads((ROOT/'prompts/manifest.json').read_text())
        self.assertEqual(original,(ROOT/'prompts'/manifest['active_prompt']).read_text())
        self.assertIn('Table 2.1: Major Equity Indices',original)
        self.assertIn('Section 9: Concluding Outlook',original)
        self.assertIn('Senior Market Analyst at Omen Finance',original)
        self.assertNotIn('DXA Capital',original)
        archived=(ROOT/'prompts/institutional-market-report-v1.md').read_text()
        self.assertIn('Senior Market Analyst at DXA Capital',archived)

    def test_source_change_requires_new_version(self):
        with tempfile.TemporaryDirectory(dir='/home/hermes/.hermes/cache/scratch') as temp:
            root=Path(temp)
            shutil.copytree(ROOT/'prompts',root/'prompts')
            manifest=json.loads((root/'prompts/manifest.json').read_text())
            source=root/'prompts'/manifest['active_prompt']
            source.write_text(source.read_text()+'\nmodified')
            with self.assertRaisesRegex(ValueError,'hash'): mod.verified_source(root)

    def test_assembly_keeps_source_verbatim_before_layout(self):
        source=mod.verified_source(ROOT)
        assembled=mod.assemble('2026-10-23','EVIDENCE TEST ONLY',ROOT)
        self.assertTrue(assembled.startswith(source))
        self.assertIn('EVIDENCE TEST ONLY',assembled)
        self.assertIn('Morning Briefing PDF presentation overlay',assembled)
        self.assertIn('2026-10-23',assembled)
        with self.assertRaisesRegex(ValueError,'evidence'): mod.assemble('2026-10-23','',ROOT)

if __name__=='__main__': unittest.main()
