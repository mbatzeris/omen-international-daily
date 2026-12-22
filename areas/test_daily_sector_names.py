"""The owner's standing glossary: Consumer Discretionary is always «Κυκλικά Καταναλωτικά Αγαθά»."""
import re
import unittest

from write_daily import SECTOR_EL, SECTOR_GEN, SECTOR_STEMS, SECTOR_WORDS, sector_moves


class ConsumerDiscretionaryGlossary(unittest.TestCase):
    def test_english_sector_name_maps_to_the_owner_term(self):
        self.assertEqual(SECTOR_EL['Consumer Discretionary'], 'κυκλικά καταναλωτικά αγαθά')

    def test_genitive_and_stem_cover_the_new_term(self):
        subject = 'κυκλικά καταναλωτικά αγαθά'
        self.assertEqual(SECTOR_GEN[subject], 'των κυκλικών καταναλωτικών αγαθών')
        stem = SECTOR_STEMS[subject]
        for phrase in ('κυκλικών καταναλωτικών αγαθών', 'κυκλικά καταναλωτικά αγαθά',
                       'κυκλική καταναλωτική αγορά'):
            self.assertTrue(re.search(stem, phrase), phrase)
        self.assertIn('discretionary', SECTOR_WORDS[subject][0])

    def test_generated_sector_clause_uses_the_owner_term_in_genitive(self):
        payload = {
            'report_date': '2026-12-10',
            'cash_dates': {'us': '2026-12-09', 'eu': '2026-12-09'},
            'sector_us_caption': 'S&P 500 · 09/12',
            'sector_eu_caption': 'STOXX Europe 600 · 09/12',
            'sectors_us': [('Consumer Discretionary', -0.41)],
            'sectors_eu': [],
        }
        clause = sector_moves(payload)['{market:sec-us-consumer-discretionary}']
        self.assertIn('Ο κλάδος των κυκλικών καταναλωτικών αγαθών του S&P 500', clause)
        self.assertNotIn('διακριτικ', clause)


if __name__ == '__main__':
    unittest.main()
