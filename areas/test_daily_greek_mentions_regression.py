import unittest

from write_daily import INLINE_NAMES, SECTOR_STEMS, fold, mentions, satisfied_cause_lines


class GreekMentionsRegressionTest(unittest.TestCase):
    def test_sector_stem_energy_and_silver(self):
        cases = [
            ("Ο κλάδος της ενέργειας ενισχύθηκε", "ενέργεια", True),
            ("Η ενέργεια ενισχύθηκε", "ενέργεια", True),
            ("Οι ενέργειες της διοίκησης", "ενέργεια", False),
            ("Η τιμή του ασημιού ανέβηκε", "comm-silver", True),
        ]
        for text, key, expected in cases:
            with self.subTest(text=text, key=key):
                names = (SECTOR_STEMS["ενέργεια"],) if key == "ενέργεια" else INLINE_NAMES[key]
                self.assertEqual(mentions(text, names), expected)

    def test_contracts_and_maturities(self):
        for key in ("fut-es", "fut-nq", "fut-ym"):
            with self.subTest(key=key):
                self.assertTrue(mentions("Τα συμβόλαια διαπραγματεύονται", INLINE_NAMES[key]))
        for key, text in (("comm-2y", "Το 2ετές ομόλογο"),
                          ("comm-10y", "Το 10ετές ομόλογο"),
                          ("comm-30y", "Το 30ετές ομόλογο")):
            with self.subTest(key=key):
                self.assertTrue(mentions(text, INLINE_NAMES[key]))
        self.assertFalse(mentions("Το 12ετές ομόλογο", INLINE_NAMES["comm-2y"]))
        self.assertFalse(mentions("Το 110ετές ομόλογο", INLINE_NAMES["comm-10y"]))

    def test_commercial_banks_positive(self):
        for text in ("Ο τραπεζικός κλάδος ενισχύθηκε", "Άνοδος των τραπεζών"):
            with self.subTest(text=text):
                self.assertTrue(mentions(text, (SECTOR_STEMS["τράπεζες"],)))

    def test_central_banks_negative(self):
        for text in ("Η Τράπεζα της Αγγλίας", "Η Ευρωπαϊκή Κεντρική Τράπεζα",
                     "Οι κεντρικές τράπεζες συνεδρίασαν", "αποφάσεις των κεντρικών τραπεζών"):
            with self.subTest(text=text):
                self.assertFalse(mentions(text, (SECTOR_STEMS["τράπεζες"],)))

    def test_central_and_commercial_same_sentence(self):
        text = "Η Ευρωπαϊκή Κεντρική Τράπεζα και οι τράπεζες συνεδρίασαν"
        self.assertTrue(mentions(text, (SECTOR_STEMS["τράπεζες"],)))

    def test_configured_patterns_are_folded(self):
        patterns = [p for values in INLINE_NAMES.values() for p in values]
        patterns += list(SECTOR_STEMS.values())
        for pattern in patterns:
            with self.subTest(pattern=pattern):
                self.assertEqual(pattern, fold(pattern))

    def test_correction_preserves_cited_sector_cause(self):
        line = "Η ενέργεια ενισχύθηκε λόγω της ζήτησης. {news:item-1}"
        payload = {'sectors_us': [('Energy', 2.0)]}
        prose = {'us_paras': [line]}
        self.assertIn(line, satisfied_cause_lines(prose, payload))


if __name__ == "__main__":
    unittest.main()
