"""v2 editorial phase regressions: structured brief, verified citations, aggregation.

Every test is offline and uses synthetic payloads or a temporary attempt copy.
"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import write_daily

ISSUE = '2026-11-25'
SOURCE = (Path(__file__).resolve().parents[1] / 'outputs' / ISSUE / f'daily-{ISSUE}.json')


def fixture_payload():
    return json.loads(SOURCE.read_text(encoding='utf-8'))


def declared_reading(payload: dict, reading: str) -> str:
    """Append one neutral administrative line naming every Π9 trigger with {news:none}."""
    names = []
    for condition in write_daily.cause_conditions(payload):
        if write_daily.mentions(condition['declaration'], condition['names']):
            name = condition['declaration']
        else:
            name = condition['names'][0]
        names.append(name)
    if names:
        tail = ' και ο κλάδος τεχνολογίας' if any('nvidia' in n.lower() for n in names) else ''
        reading += ('\nΟι κινήσεις ελέγχθηκαν: ' + ', '.join(dict.fromkeys(names)) + tail +
                    ' {news:none}')
    return reading


def fixture_draft(payload: dict) -> dict:
    selection = write_daily.overnight_selection(payload)
    rows = selection['required'] or selection['observed']
    overnight = '\n'.join(f'{{market:{row["code"]}}}' for row in rows)
    return {
        'headline': '{market:us-spx} — μεικτή εικόνα στη Wall Street',
        'reading': declared_reading(payload, 'Οι δείκτες δεν κινήθηκαν μαζί.\n{news:none}'),
        'us_head': 'Απώλειες για την τεχνολογία',
        'us_paras': ['Ο Nasdaq {market:us-nasdaq} υποχώρησε.',
                     'Ο Dow {market:us-dow} ενισχύθηκε.'],
        'eu_head': 'Η Ευρώπη έκλεισε χαμηλότερα',
        'eu_para': 'Ο Euro STOXX 50 {market:eu-stoxx} υποχώρησε.',
        'comm_head': 'Άνοδος στο πετρέλαιο',
        'comm_para': 'Οι τιμές του αργού κινήθηκαν ανοδικά.',
        'overnight': overnight,
    }


def payload(*, gold='+0,50%', brent='+0,50%', extra_forward=None):
    data = {
        'issue_date': '2026-12-04', 'report_date': '2026-12-03',
        'cash_dates': {'us': '2026-12-03', 'eu': '2026-12-03'},
        'hero': {'third_label': 'VIX', 'third_value': '—'},
        'watch': [], 'index_rows': [
            ['ΗΠΑ · ΚΛΕΙΣΙΜΟ 03/12', '', '', ''],
            ['S&P 500', '7.400,00', '+0,50%', '—'],
            ['Nasdaq Composite', '24.700,00', '−0,40%', '—'],
            ['Dow Jones', '51.000,00', '+0,20%', '—'],
            ['ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ 03/12', '', '', ''],
            ['Euro STOXX 50', '6.200,00', '−0,30%', '—'],
        ],
        'comm_rows': [
            ['ΕΜΠΟΡΕΥΜΑΤΑ', '', '', ''],
            ['Brent (BZG27)', '94,00 $ (03/12)', '93,50 $ (02/12)', brent],
            ['Χρυσός (GCG27)', '4.100,00 $ (03/12)', '4.000,00 $ (02/12)', gold],
        ],
        'sectors_us': [], 'sectors_eu': [], 'econ': [],
        'forward_rows': extra_forward or [],
    }
    return data


def moves(p):
    return write_daily.market_moves(p)


def draft(**changes):
    out = {
        'headline': '{market:us-spx} — ήρεμη συνεδρίαση',
        'reading': 'Οι δείκτες κινήθηκαν μεικτά.\n{news:none}',
        'us_head': 'Μεικτή εικόνα',
        'us_paras': ['Ο Nasdaq {market:us-nasdaq} υποχώρησε.',
                     'Ο Dow {market:us-dow} ενισχύθηκε.'],
        'eu_head': 'Η Ευρώπη ήρεμη',
        'eu_para': 'Ο Euro STOXX 50 {market:eu-stoxx} υποχώρησε.',
        'comm_head': 'Ήπια άνοδος στο πετρέλαιο',
        'comm_para': 'Το Brent {market:comm-brent} ενισχύθηκε.',
        'overnight': '',
    }
    out.update(changes)
    return out


PACKET_OK = {'items': [], 'feeds': [{'name': 'Fixture', 'status': 'ok'}], 'status': 'ok'}
PACKET_NEWS = {
    'items': [{'id': 'bbg-1', 'feed': 'Bloomberg Markets', 'athens': '04/12 00:25',
               'title': 'Stocks slide after risk appetite fades',
               'excerpt': 'Equities retreated in a broad session.'}],
    'feeds': [{'name': 'Bloomberg Markets', 'status': 'ok'}], 'status': 'ok',
}


class StructuredBriefTests(unittest.TestCase):
    def test_brief_is_derived_from_frozen_facts_and_verified_news_only(self):
        p = payload(gold='+2,50%', extra_forward=[
            ['Παρ. 04/12', '15:30', 'ΗΠΑ', 'Έκθεση απασχόλησης'],
            ['Παρ. 11/12', '21:00', 'ΗΠΑ', 'Απόφαση Fed']])
        packet = {'items': [
            {'id': 'bbg-1', 'feed': 'Bloomberg Markets', 'athens': '04/12 00:25',
             'title': 'Gold rises on haven demand', 'excerpt': 'Bullion advanced.'},
            {'id': 'blank-1', 'feed': 'Rigzone', 'athens': '04/12 00:30', 'title': ''},
            {'id': 'unverified-1', 'feed': 'Rigzone', 'athens': '04/12 00:31',
             'title': 'Oil steady'},
        ], 'feeds': [{'name': 'Rigzone', 'status': 'ok'}], 'status': 'ok'}
        brief = write_daily.editorial_brief(p, moves(p), packet)
        self.assertEqual(brief['issue_date'], '2026-12-04')
        self.assertEqual(brief['sessions'], {'US': '2026-12-03', 'Europe': '2026-12-03'})
        labels = [item['condition'] for item in brief['triggered_moves']]
        self.assertIn('χρυσός ≥2%', labels)
        gold = next(item for item in brief['triggered_moves'] if item['condition'] == 'χρυσός ≥2%')
        self.assertIn('comm_para', gold['allowed_fields'])
        self.assertEqual([item['id'] for item in brief['verified_news']],
                         ['bbg-1', 'unverified-1'])
        self.assertNotIn('blank-1', [item['id'] for item in brief['verified_news']])
        self.assertEqual(brief['news_review']['successful'], True)
        self.assertEqual([event['event'] for event in brief['scheduled_events']],
                         ['Έκθεση απασχόλησης'])
        self.assertIn('{market:us-spx}', [item['code'] for item in brief['market_moves']])
        self.assertTrue(brief['mandatory_factual_gates'])
        self.assertTrue(brief['style_only_rules'])
        rendered = write_daily.format_editorial_brief(brief)
        self.assertIn('"verified_news"', rendered)
        self.assertIn('bbg-1', rendered)
        self.assertNotIn('blank-1', rendered)


class GateIsolationTests(unittest.TestCase):
    def test_measurement_rejection_is_not_silently_sanitized(self):
        p = payload()
        original = draft(reading='Η συνεδρίαση κύλησε ήρεμα κατά 1,2%.\n{news:none}',
                         eu_para='Η Ευρώπη κινήθηκε ήρεμα.')
        snapshot = json.loads(json.dumps(original))
        with self.assertRaises(write_daily.EditorialValidationError) as caught:
            write_daily.decode_prose(original, moves(p), '', p, packet=PACKET_OK)
        self.assertEqual(original, snapshot)
        self.assertIn('reading', caught.exception.errors)
        self.assertIn('eu_para', caught.exception.errors)
        self.assertFalse(hasattr(write_daily, 'sanitize_measurements'))
        self.assertFalse(hasattr(write_daily, 'decode_with_sanitize'))

    def test_multiple_field_errors_are_aggregated_in_one_error(self):
        p = payload()
        bad = draft(
            reading='Η συνεδρίαση κύλησε ήρεμα κατά 1,2%.\n{news:none}',
            eu_para='Η Ευρώπη κινήθηκε ήρεμα.',
            us_paras=['Ο Nasdaq {market:us-nasdaq} υποχώρησε χωρίς αιτία.\n'
                      'Ο Dow {market:us-dow} ενισχύθηκε.', 'Δεύτερη παράγραφος.'],
            comm_head='Πτώση στο πετρέλαιο')
        text, errors, warnings = write_daily.validate_editorial(
            bad, moves(p), '', p, packet=PACKET_OK)
        self.assertIsNone(text)
        for field in ('reading', 'eu_para', 'us_paras', 'comm_head'):
            self.assertIn(field, errors)
        message = str(write_daily.EditorialValidationError(errors))
        for field in ('reading', 'eu_para', 'us_paras', 'comm_head'):
            self.assertIn(field, message)

    def test_style_only_wording_is_warned_but_does_not_block(self):
        p = payload()
        prose = draft(reading='Η βιομηχανία συνέβαλε περισσότερο στην άνοδο.\n{news:none}')
        audit = {}
        text = write_daily.decode_prose(prose, moves(p), '', p, packet=PACKET_OK, audit=audit)
        self.assertIn('συνέβαλε', text['reading'])
        self.assertIn('reading', audit.get('style_warnings', {}))

    def test_no_keyword_auto_cite_and_no_draft_mutation(self):
        p = payload(gold='+2,50%')
        packet = {'items': [{'id': 'bbg-gold', 'feed': 'Bloomberg Markets',
                             'athens': '04/12 00:25', 'title': 'Gold rises on haven demand'}],
                  'feeds': [{'name': 'Bloomberg Markets', 'status': 'ok'}], 'status': 'ok'}
        prose = draft(reading='Η συνεδρίαση κύλησε ήρεμα {news:none}',
                      comm_para='Ο χρυσός κινήθηκε ανοδικά {news:none}')
        snapshot = json.loads(json.dumps(prose))
        audit = {}
        write_daily.check_cause(prose, p, packet, audit)
        self.assertEqual(prose, snapshot)
        self.assertNotIn('{news:bbg-gold}', prose['comm_para'])
        self.assertNotIn('cited_from_covering', audit)

    def test_unknown_or_unverified_citations_are_rejected(self):
        p = payload()
        packet = {'items': [
            {'id': 'bbg-1', 'feed': 'Bloomberg Markets', 'athens': '04/12 00:25',
             'title': 'Stocks slide'},
            {'id': 'blank-1', 'feed': 'Rigzone', 'athens': '04/12 00:26', 'title': ''},
        ], 'feeds': [{'name': 'Bloomberg Markets', 'status': 'ok'}], 'status': 'ok'}
        for code in ('ghost-1', 'blank-1'):
            with self.subTest(code=code):
                bad = draft(reading=f'Η συνεδρίαση κύλησε ήρεμα {{news:{code}}}')
                with self.assertRaisesRegex(ValueError, 'unknown news reference'):
                    write_daily.decode_prose(bad, moves(p), '', p, packet=packet)

    def test_valid_verified_citation_renders_attribution(self):
        p = payload()
        packet = PACKET_NEWS
        prose = draft(reading='Η συνεδρίαση κύλησε ήρεμα {news:bbg-1}')
        text = write_daily.decode_prose(prose, moves(p), '', p, packet=packet)
        self.assertIn('(Bloomberg Markets, 04/12 00:25)', text['reading'])


class NoSourceReviewTests(unittest.TestCase):
    def test_no_source_move_is_allowed_silently_after_successful_review(self):
        p = payload(gold='+2,50%')
        prose = draft(reading='Η συνεδρίαση κύλησε ήρεμα {news:none}',
                      comm_para=('Το Brent {market:comm-brent} ενισχύθηκε.\n'
                                 'Ο χρυσός κινήθηκε ανοδικά {news:none}'))
        audit = {}
        text = write_daily.decode_prose(prose, moves(p), '', p, packet=PACKET_NEWS, audit=audit)
        self.assertIn('Ο χρυσός κινήθηκε ανοδικά', text['comm_para'])
        self.assertNotIn('{news:none}', text['comm_para'])
        for phrase in ('δεν εντοπίστηκε', 'δεν βρέθηκε', 'χωρίς αιτία', 'δημοσιευμένη αιτία'):
            self.assertNotIn(phrase, text['comm_para'])
            self.assertNotIn(phrase, text['reading'])
        self.assertIn('χρυσός ≥2%', audit['news_none_for'])

    def test_no_source_declaration_is_rejected_when_news_review_failed(self):
        p = payload(gold='+2,50%')
        failed = {'items': PACKET_NEWS['items'],
                  'feeds': [{'name': 'Bloomberg Markets', 'status': 'error'}],
                  'status': 'failed'}
        prose = draft(reading='Η συνεδρίαση κύλησε ήρεμα {news:none}',
                      comm_para=('Το Brent {market:comm-brent} ενισχύθηκε.\n'
                                 'Ο χρυσός κινήθηκε ανοδικά {news:none}'))
        with self.assertRaisesRegex(ValueError, 'news review'):
            write_daily.decode_prose(prose, moves(p), '', p, packet=failed)
        partial = dict(failed, status='partial')
        with self.assertRaisesRegex(ValueError, 'news review'):
            write_daily.decode_prose(prose, moves(p), '', p, packet=partial)

    def test_absence_wording_is_always_rejected(self):
        p = payload()
        for phrase in ('Δεν εντοπίστηκε δημοσιευμένη αιτία.', 'Η κίνηση έγινε χωρίς αιτία.',
                       'Η κίνηση έγινε χωρίς σαφή αιτία.', 'Δεν προκύπτει συγκεκριμένη είδηση.'):
            with self.subTest(phrase=phrase):
                bad = draft(reading=f'{phrase}\n{{news:none}}')
                with self.assertRaisesRegex(ValueError, 'absence wording'):
                    write_daily.decode_prose(bad, moves(p), '', p, packet=PACKET_OK)


class CorrectionTests(unittest.TestCase):
    @staticmethod
    def _folder(tmp: str, p: dict) -> Path:
        folder = Path(tmp) / ISSUE
        folder.mkdir()
        (folder / f'daily-{ISSUE}.json').write_text(
            json.dumps(p, ensure_ascii=False), encoding='utf-8')
        return folder

    def test_bounded_targeted_correction_merges_only_failed_fields(self):
        p = fixture_payload()
        valid = fixture_draft(p)
        bad = dict(valid, reading=declared_reading(
            p, 'Η συνεδρίαση κύλησε ήρεμα κατά 1,2%.\n{news:none}'),
            eu_para='Η Ευρώπη κινήθηκε ήρεμα.')
        corrected = dict(valid, headline='ΠΑΡΑΒΙΑΣΜΕΝΟΣ ΤΙΤΛΟΣ')
        responses = [json.dumps(bad, ensure_ascii=False),
                     json.dumps(corrected, ensure_ascii=False)]
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, p)
            with (patch.object(write_daily, 'OUT', Path(tmp)),
                  patch.object(write_daily, 'call_astra', side_effect=responses) as astra,
                  redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
                status = write_daily.main(['--issue', ISSUE])
            self.assertEqual(status, 0)
            self.assertEqual(astra.call_count, 2)
            prompt = astra.call_args_list[-1].args[0]
            self.assertIn('ΔΙΟΡΘΩΣΗ ΑΠΑΡΑΙΤΗΤΗ (στοχευμένη)', prompt)
            self.assertIn('Διόρθωσε ΜΟΝΟ τα πεδία: eu_para, reading', prompt)
            self.assertNotIn('Διόρθωσε ΜΟΝΟ τα πεδία: comm_para', prompt)
            review = folder / 'editor-review'
            accepted_raw = (review / 'editor-response.txt').read_text(encoding='utf-8')
            accepted = json.loads(accepted_raw)
            self.assertEqual(accepted['eu_para'], valid['eu_para'])
            self.assertEqual(accepted['headline'], valid['headline'])
            candidate = json.loads((review / f'daily-{ISSUE}.json').read_text())
            self.assertIn('S&P 500', candidate['headline'])
            self.assertNotIn('ΠΑΡΑΒΙΑΣΜΕΝΟΣ', candidate['headline'])
            receipt = json.loads((review / 'receipt.json').read_text())
            self.assertEqual(receipt['correction_rounds'], 1)
            self.assertEqual(receipt['editor_requested'], ['gpt-6.2-sol', 'openai-codex', 'high'])
            self.assertTrue((review / 'editor-attempt1.txt').is_file())
            self.assertTrue((review / 'editor-attempt2.txt').is_file())
            self.assertTrue((review / 'editor-correction.txt').is_file())

    def test_correction_is_bounded_without_nested_full_rewrites(self):
        p = fixture_payload()
        bad = dict(fixture_draft(p), reading=declared_reading(
            p, 'Η συνεδρίαση κύλησε ήρεμα κατά 1,2%.\n{news:none}'))
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, p)
            with (patch.object(write_daily, 'OUT', Path(tmp)),
                  patch.object(write_daily, 'call_astra', return_value=json.dumps(bad)) as astra,
                  redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
                status = write_daily.main(['--issue', ISSUE])
            self.assertEqual(status, 1)
            self.assertEqual(astra.call_count, 1 + write_daily.MAX_CORRECTION_ROUNDS)
            self.assertFalse((folder / 'editor-review').exists())
            failed = folder / 'editor-failed'
            self.assertTrue((failed / 'editor-response.txt').is_file())
            self.assertTrue((failed / 'editor-prompt.txt').is_file())
            self.assertTrue((failed / 'editor-error.txt').is_file())
            for call in astra.call_args_list[1:]:
                prompt = call.args[0]
                self.assertIn('Διόρθωσε ΜΟΝΟ τα πεδία: reading.', prompt)
                self.assertNotIn('Διόρθωσε ΜΟΝΟ τα πεδία: us_paras', prompt)
                self.assertNotIn('ΔΙΟΡΘΩΣΗ ΑΠΑΡΑΙΤΗΤΗ: η απάντησή σου δεν περιείχε', prompt)

    def test_prompt_contains_structured_brief_and_sole_sol_writer(self):
        p = payload()
        good = draft()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / '2026-12-04'
            folder.mkdir()
            (folder / 'daily-2026-12-04.json').write_text(
                json.dumps(p, ensure_ascii=False), encoding='utf-8')
            with (patch.object(write_daily, 'OUT', Path(tmp)),
                  patch.object(write_daily, 'call_astra', return_value=json.dumps(good)) as astra,
                  redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
                status = write_daily.main(['--issue', '2026-12-04', '--dry'])
            self.assertEqual(status, 0)
            prompt = astra.call_args.args[0]
            self.assertIn('ΔΟΜΗΜΕΝΟ ΣΥΝΤΑΚΤΙΚΟ ΠΛΑΙΣΙΟ', prompt)
            self.assertIn('"triggered_moves"', prompt)
            self.assertIn('"verified_news"', prompt)
            self.assertIn('"news_review"', prompt)

    def test_call_astra_uses_only_sol_6_2_high(self):
        self.assertEqual((write_daily.MODEL, write_daily.PROVIDER, write_daily.EFFORT),
                         ('gpt-6.2-sol', 'openai-codex', 'high'))
        completed = Mock()
        completed.stdout = '{}'
        with patch.object(write_daily.subprocess, 'run', return_value=completed) as run:
            write_daily.call_astra('PROMPT')
        self.assertEqual(run.call_args.args[0], [
            'hermes', '-z', 'PROMPT', '-m', 'gpt-6.2-sol', '--provider', 'openai-codex',
            '--reasoning', 'high'])
        self.assertEqual(run.call_args.kwargs['timeout'], 3600)


if __name__ == '__main__':
    unittest.main()
