"""Synthetic regression for independently coded sentences in one paragraph."""
import unittest
import write_daily


class MixedSentenceRegression(unittest.TestCase):
    def test_market_and_news_in_separate_sentences_on_one_line(self):
        prose = {field: 'Περιγραφή χωρίς μέτρηση.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     us_paras=['Πρώτη παράγραφος.', 'Δεύτερη παράγραφος.'],
                     comm_para=('Το Brent {market:comm-brent} ενισχύθηκε. '
                                'Η προσφορά πιέστηκε {news:fixture-1}.'))
        moves = {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,81%'}
        news = {'{news:fixture-1}': 'Σύμφωνα με Fixture (01/12 12:00): Synthetic source.'}
        shorts = {'{market:comm-brent}': '+4,81%'}
        rendered = write_daily.render_editorial(prose, moves, '', news, shorts)
        self.assertEqual(rendered['comm_para'],
                         'Το Brent (+4,81%) ενισχύθηκε. Η προσφορά πιέστηκε (Fixture, 01/12 12:00).')


    @staticmethod
    def render_body(text):
        prose = {field: 'Περιγραφή.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     us_paras=['Πρώτη.', 'Δεύτερη.'], comm_para=text)
        return write_daily.render_editorial(
            prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,81%'}, '',
            {'{news:fixture-1}': 'Σύμφωνα με Fixture (01/12 12:00): Synthetic source.'},
            {'{market:comm-brent}': '+4,81%', '{market:us-spx}': '+0,81%'})['comm_para']

    def test_unrelated_later_sentence_does_not_cover_brent_cause(self):
        prose = {field: 'Περιγραφή.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline='Ήρεμη συνεδρίαση',
                     reading='Η συνεδρίαση κύλησε ήρεμα {news:fixture-1}',
                     us_paras=['Πρώτη.', 'Δεύτερη.'],
                     comm_para=('Το Brent {market:comm-brent} ενισχύθηκε. '
                                'Η κεντρική τράπεζα ανακοίνωσε απόφαση {news:fixture-1}.'))
        payload = {'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'],
                                 ['Brent', '94,79 $', '90,44 $', '+4,81%']]}
        packet = {'items': [{'id': 'fixture-1', 'title': 'Central bank decision'}]}
        with self.assertRaisesRegex(ValueError, 'Π9: cause required'):
            write_daily.check_cause(prose, payload, packet)

    def test_unknown_news_still_fails(self):
        with self.assertRaisesRegex(ValueError, 'unknown news reference'):
            self.render_body('Το Brent {market:comm-brent} ενισχύθηκε. Αιτία {news:missing}.')

    def test_unverified_number_still_fails(self):
        with self.assertRaisesRegex(ValueError, 'standalone reference'):
            self.render_body('Το Brent {market:comm-brent} ενισχύθηκε. Η τιμή ανέβηκε 4% {news:fixture-1}.')

    def test_wrong_region_still_fails(self):
        with self.assertRaisesRegex(ValueError, 'outside its section'):
            self.render_body('Ο S&P 500 {market:us-spx} ενισχύθηκε. Αιτία {news:fixture-1}.')

    def test_same_sentence_mixed_codes_still_hold(self):
        with self.assertRaises(ValueError):
            self.render_body('Το Brent {market:comm-brent} ενισχύθηκε λόγω προσφοράς {news:fixture-1}.')

    def test_mixed_source_and_none_with_market_renders_without_the_meta_sentence(self):
        rendered = self.render_body('Το Brent {market:comm-brent} ενισχύθηκε. '
                                    'Για το πετρέλαιο δεν εντοπίστηκε αιτία {news:none}. '
                                    'Η τράπεζα ανακοίνωσε απόφαση {news:fixture-1}.')
        self.assertIn('Το Brent (+4,81%) ενισχύθηκε.', rendered)
        self.assertIn('Η τράπεζα ανακοίνωσε απόφαση (Fixture, 01/12 12:00).', rendered)
        self.assertNotIn('δεν εντοπίστηκε', rendered)

    def test_news_before_market_keeps_source_on_its_claim(self):
        result = self.render_body('Η προσφορά επηρεάστηκε {news:fixture-1}. '
                                  'Το Brent {market:comm-brent} ενισχύθηκε.')
        self.assertEqual(result, 'Η προσφορά επηρεάστηκε (Fixture, 01/12 12:00). '
                                 'Το Brent (+4,81%) ενισχύθηκε.')

    def test_repeated_source_is_attributed_once_per_paragraph(self):
        result = self.render_body('Το Brent {market:comm-brent} ενισχύθηκε. '
                                  'Η προσφορά πιέστηκε {news:fixture-1}. '
                                  'Η αγορά αντέδρασε {news:fixture-1}.')
        self.assertEqual(result.count('(Fixture, 01/12 12:00)'), 1)
        self.assertIn('(ό.π.)', result)


if __name__ == '__main__':
    unittest.main()
