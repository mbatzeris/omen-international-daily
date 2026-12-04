"""Offline renderer gates against saved observations, no synthetic rates."""
import importlib.util
import json
import tempfile
import unittest
import pymupdf
from pathlib import Path

ROOT=Path('/home/hermes/projects/international-markets-daily')
spec=importlib.util.spec_from_file_location('renderer',ROOT/'areas/build_report.py')
mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

class RendererTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t=json.loads((ROOT/'outputs/2026-10-26/treasury-evidence.json').read_text())['latest_row']
        cls.rows=[['Λήξη','23/10/2026']]+[[n,cls.t[k].replace('.',',')+'%'] for n,k in
             [('3μηνο ΗΠΑ','3 Mo'),('6μηνο ΗΠΑ','6 Mo'),('1ετές ΗΠΑ','1 Yr'),
              ('2ετές ΗΠΑ','2 Yr'),('3ετές ΗΠΑ','3 Yr'),('5ετές ΗΠΑ','5 Yr'),
              ('7ετές ΗΠΑ','7 Yr'),('10ετές ΗΠΑ','10 Yr'),
              ('20ετές ΗΠΑ','20 Yr'),('30ετές ΗΠΑ','30 Yr')]]
    def test_curve_has_observed_tenors(self):
        drawing,date,count=mod.yield_curve(self.rows)
        self.assertEqual(count,10); self.assertEqual(date,'23/10/2026')
        self.assertEqual(drawing.width,mod.CW)
    def test_curve_rejects_missing_date(self):
        bad=[r[:] for r in self.rows]; bad[0][1]='latest'
        with self.assertRaisesRegex(ValueError,'date'): mod.yield_curve(bad)
    def test_curve_rejects_ambiguous_rate(self):
        bad=[r[:] for r in self.rows]; bad[1][1]='4,22% (26/10: 4,21%)'
        with self.assertRaisesRegex(ValueError,'rate'): mod.yield_curve(bad)
    def test_curve_rejects_missing_key_tenor(self):
        bad=[r for r in self.rows if r[0]!='10ετές ΗΠΑ']
        with self.assertRaisesRegex(ValueError,'require'): mod.yield_curve(bad)
    def test_index_level_two_decimals_from_real_quote(self):
        x=json.loads((ROOT/'outputs/2026-10-26/price-evidence.json').read_text())
        value=x['records']['^GSPC']['latest']['close']
        self.assertEqual(mod.format_index_level(value),'7.623,68')
        self.assertEqual(mod.format_index_level('52.215,1602'),'52.215,16')
    def test_index_table_four_columns_ytd_and_no_timestamp_cells(self):
        source=(ROOT/'outputs/2026-10-26/report-draft.md').read_text()
        sections=[]
        for line in source.splitlines():
            if line.startswith('## 2.'): sections=[]
            elif line.startswith('## 3.'): break
            else: sections.append(line)
        rows=next(value[1:] for kind,value in mod.blocks(sections) if kind=='table')
        ytd=json.loads((ROOT/'outputs/2026-10-26/ytd-evidence.json').read_text())
        tables=mod.index_price_sections(rows,ytd)
        self.assertEqual(len(tables),3)
        self.assertTrue(all(t._ncols==4 for _,t in tables))
        text=' '.join(str(cell.text) for _,t in tables for row in t._cellvalues for cell in row)
        self.assertNotIn('11:38:25',text)
        self.assertIn('25.416,31',text)
        self.assertIn('+11,37%',text)
    def test_cross_asset_tables_separate_times_from_prices(self):
        source=(ROOT/'outputs/2026-10-26/report-draft.md').read_text()
        sections=[]
        for line in source.splitlines():
            if line.startswith('## 5.'): sections=[]
            elif line.startswith('## 6.'): break
            else: sections.append(line)
        rows=next(value[1:] for kind,value in mod.blocks(sections) if kind=='table')
        tables=mod.cross_asset_price_sections(rows)
        self.assertEqual(len(tables),2)
        self.assertTrue(all(t._ncols==3 for _,t in tables))
        body=' '.join(str(cell.text) for _,t in tables for row in t._cellvalues for cell in row)
        self.assertIn('101,16',body)
        self.assertIn('1,1198',body)
        self.assertNotIn('11:43:24',body)
        self.assertIn('έναντι προηγούμενης μπάρας',tables[0][0])

    def test_full_pdf_has_logo_and_rounded_index_levels(self):
        with tempfile.TemporaryDirectory(dir='/home/hermes/.hermes/cache/scratch') as temp:
            out=Path(temp)/'probe.pdf'
            mod.build(ROOT/'outputs/2026-10-26/report-draft.md',out)
            pdf=pymupdf.open(out)
            body=' '.join(p.get_text() for p in pdf)
            self.assertGreaterEqual(len(pdf),4)
            self.assertIn('O M E N',body)
            self.assertIn('FINANCE',body)
            self.assertIn('7.623,68',body)
            self.assertIn('+11,37%',body)
            self.assertNotIn('7.623,6802',body)
    def test_masthead_uses_reference_wordmark_artwork(self):
        mark=mod.wordmark_flowable()
        text=' '.join(str(cell.text) if hasattr(cell,'text') else '' for row in mark._cellvalues for cell in row)
        flat=text+' '+str(mark._cellvalues)
        self.assertIn('O M E N',flat)
        self.assertIn('FINANCE',flat)

if __name__=='__main__': unittest.main()
