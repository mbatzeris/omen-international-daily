"""Synthetic TEST-ONLY input: never publish these values as market observations."""
import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
MODULE = HERE / "build_institutional_pdf.py"
INDICES = ("S&P 500", "NASDAQ Composite", "Dow Jones Industrial", "DAX (Germany)", "CAC 40 (France)", "FTSE 100 (UK)")
US_SECTORS = ("Energy", "Materials", "Industrials", "Consumer Discretionary", "Consumer Staples", "Health Care", "Financials", "Information Technology", "Communication Services", "Utilities", "Real Estate")
EU_SECTORS = ("Technology", "Banks", "Insurance", "Industrials", "Health Care", "Utilities", "Energy", "Basic Resources", "Retail", "Travel & Leisure")


def matrix(header, rows):
    return "\n".join(["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"] + ["| " + " | ".join(map(str, row)) + " |" for row in rows])


def fixture(friday=False):
    """Delimited, explicitly synthetic Markdown contract exercise, not a report."""
    day = "2026-10-23" if friday else "2026-10-22"
    week = "| Weekly Change (%) " if friday else ""
    index_head = ["Asset", "Current Price", "Daily Change (%)"] + (["Weekly Change (%)"] if friday else []) + ["YTD Performance (%)", "Prior Year Close", "Baseline Date", "Observation Date"]
    idx = [
        [name, str(1000 + n * 100 + .123), "+1.20%"] + (["+2.50%"] if friday else []) + ["+10.00%", str((1000 + n * 100 + .123)/1.1), "2025-12-31", day]
        for n, name in enumerate(INDICES)
    ]
    # Keep YTD consistent with independently stated baseline, not test-only rounding artifacts.
    for row in idx:
        row[-3] = f"{float(row[1]) / 1.1:.8f}"
    closes = [[f"2026-10-{d}", str(100 + d), day] for d in (19, 20, 21, 22, 23) if d <= int(day[-2:])]
    def source():
        return "Source: Synthetic fixture ONLY (non-market data); observed " + day + "; test://fixture"
    def data_chart(names):
        return matrix(["Sector", "Weekly Change (%)", "Observation Date"], [[n, f"{(i-5)*.32:+.2f}%", day] for i, n in enumerate(names)])
    def insight_cards():
        return "\n".join("#### Insight %d — %s\nSynthetic test event and implication. Source: Synthetic fixture ONLY; test://fixture" % (i, label) for i, label in enumerate(("Earnings", "Economic", "Analyst/Credit", "Policy/Geopolitical"), 1))
    cahead = ["Asset", "Unit", "Close", "Daily Change (%)"] + (["Weekly Change (%)"] if friday else []) + ["Observation Date"]
    def cross(name, unit):
        return [name, unit, "105.25", "+0.30%"] + (["+1.10%"] if friday else []) + [day]
    return f"""# Institutional Market Report — SYNTHETIC TEMPLATE PREVIEW / NOT FOR DISTRIBUTION
Report Date: {day}
Sessions Covered: {'2026-10-19 to ' if friday else ''}{day} completed closes
Publication Cutoff: {day} 22:00 UTC
Primary Catalyst: Synthetic test catalyst; not market research.

## 1. The Opening Bell: Executive Summary & Key Takeaways
Synthetic opening thesis: test data demonstrates only the renderer.
### Key Takeaways
- Synthetic insight one.
- Synthetic insight two.
- Synthetic insight three.
Source: Synthetic fixture ONLY; test://fixture

## 2. Core Asset Performance Data
### Table 2.1: Major Equity Indices
#### U.S. close — {day}
#### Europe close — {day}
{matrix(index_head, idx)}
{source()}

## 3. US Equity Markets Analysis
### 3.1 Narrative
Synthetic narrative. NYSE advancer/decliner: 3:2; NASDAQ: 4:3. Consolidated volume: 9 billion shares vs 20-day average 8 billion. Source: Synthetic fixture ONLY; test://fixture
### 3.2 Chart Data - S&P 500 Weekly Performance
{matrix(['Date', 'Close', 'Observation Date'], closes)}
{source()}
### 3.3 Chart Data - S&P 500 Sector Performance
{data_chart(US_SECTORS)}
{source()}
### 3.4 Actionable Insights
{insight_cards()}

## 4. European Equity Markets Analysis
### 4.1 Narrative
Synthetic regional narrative and policy comparison. Source: Synthetic fixture ONLY; test://fixture
### 4.2 Chart Data - Euro STOXX 50 Weekly Performance
{matrix(['Date', 'Close', 'Observation Date'], closes)}
{source()}
### 4.3 Chart Data - Euro STOXX Sector Performance
{data_chart(EU_SECTORS)}
{source()}
### 4.4 Actionable Insights
{insight_cards()}

## 5. Commodity & Currency Markets
### 5.1 Narrative
Synthetic cross-asset narrative. Source: Synthetic fixture ONLY; test://fixture
### Table 5.1: Commodity Performance
{matrix(cahead, [cross('WTI Crude', 'USD/bbl'), cross('Gold', 'USD/oz')])}
{source()}
### Table 5.2: Currency Performance
{matrix(cahead, [cross('DXY', 'index points'), cross('EUR/USD', 'USD per EUR')])}
{source()}

## 6. Treasury Markets & Federal Reserve Policy
### 6.1 Narrative
Synthetic curve and credit narrative. 10-2 spread: 20 basis points. IG and HY spreads are synthetic. Source: Synthetic fixture ONLY; test://fixture
### 6.2 Chart Data - U.S. Treasury Yield Curve
{matrix(['Maturity', f'{day} Yield (%)', '2026-09-23 Yield (%)'], [[k, f'{v:.2f}%', f'{v-.2:.2f}%'] for k,v in [('3M', 3.0),('2Y', 3.2),('5Y', 3.4),('10Y', 3.4),('30Y', 3.7)]])}
{source()}

## 7. Economic Indicators
### 7.1 Narrative
Synthetic economic interpretation. Source: Synthetic fixture ONLY; test://fixture
### 7.2 Table Data: Key Economic Indicators
{matrix(['Event', 'Period', 'Previous', 'Consensus Expected', 'Actual', 'Unit', 'Source'], [['Synthetic PMI', 'Oct 2026', '50.2', '50.5', '50.8', 'index', 'Synthetic fixture ONLY; test://fixture']])}
{source()}

## 8. The Strategist's Edge: Thematic Research Spotlight
Synthetic long-term theme, with no asserted market size. Source: Synthetic fixture ONLY; test://fixture

## 9. Concluding Outlook
Synthetic next-session watch points, not investment advice. Source: Synthetic fixture ONLY; test://fixture
"""


def load_renderer():
    spec = importlib.util.spec_from_file_location("build_institutional_pdf", MODULE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class InstitutionalPDFTests(unittest.TestCase):
    def test_renders_nine_section_synthetic_preview_with_brand_and_charts(self):
        with tempfile.TemporaryDirectory() as td:
            inp, out = Path(td)/"synthetic.md", Path(td)/"preview.pdf"
            inp.write_text(fixture(), encoding="utf-8")
            load_renderer().build(inp, out)
            doc = pymupdf.open(out)
            text = re.sub(r'\s+', ' ', "\n".join(p.get_text() for p in doc))
            self.assertTrue(all(abs(p.rect.width-595.276)<1 and abs(p.rect.height-841.89)<1 for p in doc))
            self.assertIn("Omen Finance", text)
            self.assertNotIn("DXA Capital", text)
            self.assertRegex(text, r'NOT FOR\s+DISTRIBUTION')
            self.assertIn("1000.123", text)
            for name in INDICES + US_SECTORS + EU_SECTORS:
                self.assertIn(name, text)
            self.assertIn("2026-09-23", text)
            self.assertIn("Synthetic fixture ONLY", text)
            self.assertTrue(all("Page " in p.get_text() for p in doc))

    def test_rejects_unsourced_outlook_without_writing_pdf(self):
        with tempfile.TemporaryDirectory() as td:
            inp, out = Path(td)/"bad.md", Path(td)/"never.pdf"
            inp.write_text(fixture().replace('Synthetic next-session watch points, not investment advice. Source: Synthetic fixture ONLY; test://fixture', 'Synthetic next-session watch points, not investment advice.'), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Section 9.*source'):
                load_renderer().build(inp, out)
            self.assertFalse(out.exists())

    def test_real_accepted_edition_renders_tables_not_pipe_text(self):
        """Regression on a real accepted edition: tables must never print as raw pipes."""
        source = HERE.parent / 'outputs/2026-10-29/report-2026-10-29-sol.md'
        if not source.exists():
            self.skipTest('accepted-edition markdown not present on this host')
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)/'real.pdf'
            load_renderer().build(source, out)
            doc = pymupdf.open(out)
            text = "\n".join(p.get_text() for p in doc)
            self.assertEqual(doc.page_count, 10)
            self.assertNotIn('|', text)
            self.assertIn('7,720.39', text)
            self.assertIn('4.98', text)


if __name__ == "__main__":
    unittest.main()
