"""Spelled-out Greek instrument names must satisfy the inline-code identity gate."""
import unittest

import write_daily

HEAD = '{market:us-spx} — ήρεμη συνεδρίαση'
MOVES = {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,81%'}


class SpelledOutBondNameTests(unittest.TestCase):
    def prose(self, reading):
        prose = {field: 'Περιγραφή.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline=HEAD, reading=reading, us_paras=['Πρώτη.', 'Δεύτερη.'])
        return prose

    def test_genitive_dekateous_identifies_the_ten_year(self):
        text = write_daily.render_editorial(
            self.prose('Στην προηγούμενη συνεδρίαση είχε μειωθεί η απόδοση του αμερικανικού '
                       'δεκαετούς {market:comm-10y}.'),
            MOVES, '', shorts={'{market:comm-10y}': '−6 μ.β.'})
        self.assertIn('δεκαετούς (−6 μ.β.)', text['reading'])

    def test_spelled_out_two_and_thirty_year_names_are_recognised(self):
        for name, code in (('διετούς', 'comm-2y'), ('τριακονταετούς', 'comm-30y')):
            with self.subTest(name=name):
                text = write_daily.render_editorial(
                    self.prose(f'Η απόδοση του {name} {{market:{code}}} υποχώρησε.'),
                    MOVES, '', shorts={f'{{market:{code}}}': '−4 μ.β.'})
                self.assertIn(f'{name} (−4 μ.β.)', text['reading'])

    def test_unknown_instrument_still_fails(self):
        with self.assertRaisesRegex(ValueError, 'follow its instrument'):
            write_daily.render_editorial(
                self.prose('Ο DAX {market:comm-10y} υποχώρησε.'), MOVES, '',
                shorts={'{market:comm-10y}': '−6 μ.β.'})


if __name__ == '__main__':
    unittest.main()
