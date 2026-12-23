"""Section order is enforced by document order, not by fixed page numbers."""
import unittest

import check_pdf

ORDER = ['ΤΟ ΘΕΜΑ ΤΗΣ ΗΜΕΡΑΣ', 'Η ΑΝΑΓΝΩΣΗ ΜΑΣ.', 'ΜΕ ΜΙΑ ΜΑΤΙΑ',
         'ΤΙ ΠΑΡΑΚΟΛΟΥΘΟΥΜΕ ΣΗΜΕΡΑ', 'ΗΠΑ', 'ΟΙΚΟΝΟΜΙΚΑ ΣΤΟΙΧΕΙΑ',
         'Διάγραμμα 1 · Κλάδοι S&P 500', 'ΕΥΡΩΠΗ ΚΑΙ ΑΣΙΑ', 'ΟΙ ΑΓΟΡΕΣ ΣΕ ΑΡΙΘΜΟΥΣ',
         'Δείκτες μετοχών', 'ΕΜΠΟΡΕΥΜΑΤΑ, ΣΥΝΑΛΛΑΓΜΑ, ΟΜΟΛΟΓΑ', 'Σημαντική γνωστοποίηση.']


class SectionOrderTests(unittest.TestCase):
    def test_complete_document_in_order_passes_on_any_page_count(self):
        for count in (3, 4):
            self.assertEqual(check_pdf.section_order_failures('\n'.join(ORDER), count), [])

    def test_missing_section_is_named(self):
        text = '\n'.join(label for label in ORDER if label != 'Δείκτες μετοχών')
        fails = check_pdf.section_order_failures(text, 4)
        self.assertEqual(len(fails), 1)
        self.assertIn('Δείκτες μετοχών', fails[0])

    def test_out_of_order_sections_are_rejected(self):
        text = '\n'.join(ORDER[:8] + [ORDER[9], ORDER[8]] + ORDER[10:])
        fails = check_pdf.section_order_failures(text, 4)
        self.assertEqual(len(fails), 1)

    def test_optional_economic_block_may_be_absent(self):
        text = '\n'.join(label for label in ORDER if label != 'ΟΙΚΟΝΟΜΙΚΑ ΣΤΟΙΧΕΙΑ')
        self.assertEqual(check_pdf.section_order_failures(text, 3), [])


if __name__ == '__main__':
    unittest.main()
