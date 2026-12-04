"""Structural checks must pass on the accepted edition and reject obvious gaps."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'areas'))
import run_edition as R  # noqa: E402

MARKDOWN = ROOT/'outputs/2026-10-29/report-2026-10-29-sol.md'
PDF = ROOT/'outputs/2026-10-29/institutional-markets-2026-10-29-v20-sol.pdf'


class CheckTests(unittest.TestCase):
    def test_accepted_edition_passes_all_structural_checks(self):
        if not MARKDOWN.exists() or not PDF.exists():
            self.skipTest('accepted edition not present on this host')
        result = R.structural_checks(MARKDOWN, PDF)
        self.assertEqual(result['problems'], [])
        self.assertEqual(result['sections'], 9)
        self.assertGreaterEqual(result['tables'], 6)
        self.assertGreaterEqual(result['source_lines'], 10)

    def test_missing_section_is_reported(self):
        if not MARKDOWN.exists() or not PDF.exists():
            self.skipTest('accepted edition not present on this host')
        import tempfile
        text = MARKDOWN.read_text(encoding='utf-8')
        cut = text.replace('## 9.', '## X.', 1)
        with tempfile.NamedTemporaryFile('w', suffix='.md', delete=False, encoding='utf-8') as handle:
            handle.write(cut)
            broken = Path(handle.name)
        try:
            result = R.structural_checks(broken, PDF)
            self.assertTrue(any('sections' in p for p in result['problems']), result)
        finally:
            broken.unlink(missing_ok=True)


if __name__ == '__main__':
    unittest.main()
