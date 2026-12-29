"""Offline editorial regressions; all candidate writes use a temporary copy."""
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import NamedTuple
from unittest.mock import patch

import write_daily

ISSUE = '2026-11-25'
SOURCE = Path(__file__).resolve().parents[1] / 'outputs' / ISSUE / f'daily-{ISSUE}.json'
HEADLINE = '{market:us-spx} — μεικτή εικόνα στη Wall Street'


class EditorResult(NamedTuple):
    status: int
    stdout: str
    stderr: str
    prompt: str
    candidate: dict | None = None


def condition_name(condition):
    declaration = condition['declaration']
    if write_daily.mentions(declaration, condition['names']):
        return declaration
    return condition['names'][0]


def declare(payload, reading):
    """Append one administrative line naming every Π9 trigger with {news:none}."""
    safe = [condition_name(c) for c in write_daily.cause_conditions(payload)]
    if safe:
        tail = ' και ο κλάδος τεχνολογίας' if any('nvidia' in s.lower() for s in safe) else ''
        reading += ('\nΟι κινήσεις ελέγχθηκαν: ' + ', '.join(dict.fromkeys(safe)) + tail + ' {news:none}')
    return reading


class DailyEditorGateTests(unittest.TestCase):
    def setUp(self):
        self.raw_payload = SOURCE.read_bytes()
        self.payload = json.loads(self.raw_payload)
        self.draft = dict(
            headline=HEADLINE, reading='Οι δείκτες δεν κινήθηκαν μαζί.\n{news:none}',
            us_head='Απώλειες για την τεχνολογία',
            us_paras=['Ο Nasdaq {market:us-nasdaq} υποχώρησε.', 'Ο Dow {market:us-dow} ενισχύθηκε.'],
            eu_head='Η Ευρώπη έκλεισε χαμηλότερα', eu_para='Ο Euro STOXX 50 {market:eu-stoxx} υποχώρησε.',
            comm_head='Άνοδος στο πετρέλαιο', comm_para='Οι τιμές του αργού κινήθηκαν ανοδικά.',
            overnight='Χωρίς σημαντικές νυχτερινές κινήσεις.',
        )

    def test_unsupported_absence_of_news_is_not_an_editorial_fallback(self):
        for phrase in ('Δεν προκύπτει συγκεκριμένη είδηση.', 'Η κίνηση έγινε χωρίς συγκεκριμένη είδηση.'):
            with self.subTest(phrase=phrase):
                result = self.run_editor({'reading': phrase})
                self.assertEqual(result.status, 1)
                self.assertIn('news review', result.stderr)

    def test_attribution_dodge_wording_is_rejected_before_render(self):
        for phrase in ('Η υποχώρηση δεν αποδίδεται σε συγκεκριμένο καταλύτη.',
                       'Η άνοδος δεν ενεργοποιείται από κάποια ανακοίνωση.'):
            with self.subTest(phrase=phrase):
                result = self.run_editor({'reading': phrase})
                self.assertEqual(result.status, 1)
                self.assertIn('attribution-dodge', result.stderr)

    def test_contribution_wording_is_a_style_warning_not_a_blocking_gate(self):
        for phrase in ('Η βιομηχανία συνέβαλε περισσότερο στην άνοδο.',
                       'Η συμβολή της τεχνολογίας ήταν καθοριστική.'):
            with self.subTest(phrase=phrase):
                result = self.run_editor({'reading': phrase})
                self.assertEqual(result.status, 0, result.stderr)
                rendered = json.loads(result.stdout)
                self.assertIn(phrase, rendered['reading'])

    def test_strict_release_editorial_replay_checks_candidate_against_frozen_facts(self):
        result = self.run_editor(dry=False)
        candidate = result.candidate
        assert candidate is not None
        raw = json.dumps(dict(self.draft, reading=declare(self.payload, self.draft['reading'])))
        write_daily.check_release_editorial(raw, self.payload, candidate)
        for changed in (dict(candidate, headline='Αλλαγμένος τίτλος'), dict(candidate, watch=[])):
            with self.assertRaisesRegex(ValueError, 'does not match'):
                write_daily.check_release_editorial(raw, self.payload, changed)

    def test_targeted_correction_persists_the_full_strictly_validated_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / ISSUE
            folder.mkdir()
            (folder / SOURCE.name).write_bytes(self.raw_payload)
            original = dict(self.draft, reading=declare(self.payload, self.draft['reading']),
                            eu_para='Η Ευρώπη υποχώρησε.')
            corrected_eu = 'Ο Euro STOXX 50 {market:eu-stoxx} υποχώρησε.'
            responses = [json.dumps(original, ensure_ascii=False),
                         json.dumps({'eu_para': corrected_eu}, ensure_ascii=False)]
            stderr = io.StringIO()
            with (patch.object(write_daily, 'OUT', Path(tmp)),
                  patch.object(write_daily, 'call_astra', side_effect=responses),
                  redirect_stdout(io.StringIO()), redirect_stderr(stderr)):
                status = write_daily.main(['--issue', ISSUE])
            self.assertEqual(status, 0, stderr.getvalue())
            review = folder / 'editor-review'
            accepted = (review / 'editor-response.txt').read_text(encoding='utf-8')
            parsed = write_daily.parse_prose(accepted)
            self.assertIn('headline', parsed)
            self.assertEqual(parsed['eu_para'], corrected_eu)
            self.assertEqual(parsed['headline'], original['headline'])
            candidate = json.loads((review / SOURCE.name).read_text())
            write_daily.check_release_editorial(accepted, self.payload, candidate)

    def test_pdf_gate_still_rejects_forbidden_prose_with_a_valid_headline(self):
        result = self.run_editor({'eu_para': 'Αγοράστε τον δείκτη, όπως έδειξε ο DAX {market:eu-dax}.'}, dry=False)
        self.assertEqual(result.status, 1)
        self.assertIn('REVIEW FAILED', result.stderr)

    def run_editor(self, changes=None, *, dry=True, inputs=None, use_changed_payload=False):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / ISSUE
            folder.mkdir()
            frozen = folder / SOURCE.name
            initial = json.dumps(self.payload).encode() if use_changed_payload else self.raw_payload
            frozen.write_bytes(initial)
            if inputs is not None:
                (folder / 'inputs.json').write_text(json.dumps(inputs), encoding='utf-8')
            stdout, stderr = io.StringIO(), io.StringIO()
            args = ['--issue', ISSUE] + (['--dry'] if dry else [])
            merged = self.draft | (changes or {})
            if '{news:' not in merged.get('reading', ''):
                merged['reading'] += '\n{news:none}'
            merged['reading'] = declare(self.payload, merged['reading'])
            model = json.dumps(merged, ensure_ascii=False)
            with (patch.object(write_daily, 'OUT', Path(tmp)),
                  patch.object(write_daily, 'call_astra', return_value=model) as astra,
                  redirect_stdout(stdout), redirect_stderr(stderr)):
                result = write_daily.main(args)
            self.last_stdout = stdout.getvalue()
            self.last_stderr = stderr.getvalue()
            self.assertEqual(frozen.read_bytes(), initial)
            self.assertFalse((folder / f'omen-daily-{ISSUE}.pdf').exists())
            candidate = folder / 'editor-review'
            if not dry and result == 0:
                receipt = json.loads((candidate / 'receipt.json').read_text())
                self.assertEqual(receipt['status'], 'review_only')
                self.assertEqual(receipt['editor_requested'], ['gpt-6.2-sol', 'openai-codex', 'high'])
                self.assertEqual(receipt['source_payload_sha256'], hashlib.sha256(initial).hexdigest())
                self.assertEqual(receipt['pdf_gate'], 'passed')
                self.assertTrue((candidate / f'omen-daily-{ISSUE}.pdf').is_file())
                for name, digest in receipt['hashes'].items():
                    self.assertEqual(hashlib.sha256((candidate / name).read_bytes()).hexdigest(), digest)
                rendered = json.loads((candidate / SOURCE.name).read_text())
            else:
                self.assertFalse(candidate.exists())
                rendered = None
            return EditorResult(result, stdout.getvalue(), stderr.getvalue(), astra.call_args.args[0], rendered)

    def test_headline_without_measurement_is_rejected_even_with_an_index_name(self):
        result = self.run_editor(
            {'headline': 'Ο S&P 500 έκλεισε χαμηλότερα με μεικτή εικόνα στη Wall Street'})
        self.assertEqual(result.status, 1)
        self.assertIn('headline', result.stderr)

    def test_single_dated_market_reference_renders_to_real_review_pdf(self):
        result = self.run_editor(dry=False)
        self.assertEqual(result.status, 0, result.stderr)
        candidate = result.candidate
        assert candidate is not None
        self.assertEqual(candidate['headline'], 'Ο S&P 500 υποχώρησε κατά 0,50% — μεικτή εικόνα στη Wall Street')
        self.assertEqual(candidate['watch'], self.payload['watch'])
        self.assertIn('{market:us-spx}', result.prompt)

    def test_body_references_render_direction_and_preserve_numbered_index_names(self):
        result = self.run_editor({'us_paras': [
            '{market:us-dow}\nΟ S&P 500 κινήθηκε χαμηλότερα.',
            'Η εικόνα δεν ήταν ενιαία, με τον Nasdaq {market:us-nasdaq} χαμηλότερα.']})
        self.assertEqual(result.status, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['us_paras'][0],
                         'Ο Dow Jones ενισχύθηκε κατά 0,85%. Ο S&P 500 κινήθηκε χαμηλότερα.')

    def test_raw_numbers_are_rejected_not_silently_sanitized(self):
        for claim in ('Ο S&P 500 ενισχύθηκε κατά +0,50%.', 'Ο Dow Jones υποχώρησε κατά 1,48%.',
                      'Ο S&P 500 έκλεισε στις 90,6 μονάδες.', 'Η κίνηση καταγράφηκε στις 25/11.'):
            with self.subTest(claim=claim):
                result = self.run_editor({'reading': claim}, dry=True)
                self.assertEqual(result.status, 1)
                self.assertIn('standalone reference', result.stderr)
                self.assertNotIn('sanitized_measurements', result.stderr)
                self.assertFalse(hasattr(write_daily, 'sanitize_measurements'))
                self.assertFalse(hasattr(write_daily, 'decode_with_sanitize'))

    def test_facts_cannot_be_relabelled_wrapped_or_moved_to_another_section(self):
        for field, text in (('reading', 'Ο Dow έχασε {market:us-spx}.'),
                            ('eu_para', '{market:us-dow}'),
                            ('reading', '{market:asia-kospi}')):
            with self.subTest(field=field, text=text):
                result = self.run_editor({field: text})
                self.assertEqual(result.status, 1)
                self.assertIn(field, result.stderr)

    def test_stale_index_group_cannot_supply_headline(self):
        self.payload['index_rows'][0][0] = 'ΗΠΑ · ΚΛΕΙΣΙΜΟ 23/11'
        result = self.run_editor(use_changed_payload=True)
        self.assertEqual(result.status, 1)
        self.assertNotIn('{market:us-spx}:', result.prompt)

    def test_headline_checks_rendered_length_and_exactly_one_market_claim(self):
        for text in ('{market:us-spx} — Τριγμοί',
                     f'{HEADLINE}, αλλά οι δείκτες της Ευρώπης έκλεισαν επίσης χαμηλότερα',
                     f'{HEADLINE} και {{market:us-dow}}',
                     '{market:us-spx} — πτώση δύο τοις εκατό στον Dow'):
            with self.subTest(text=text):
                result = self.run_editor({'headline': text})
                self.assertEqual(result.status, 1)
                self.assertIn('headline', result.stderr)

    def test_false_intraday_low_is_not_editorial_evidence(self):
        result = self.run_editor({'reading': 'Ο δείκτης σημείωσε χαμηλό συνεδρίασης.'}, dry=False)
        self.assertEqual(result.status, 1)
        self.assertIn('reading', result.stderr)
        self.assertNotIn('7.138,93', result.prompt)

    def test_dated_event_is_attributed_and_heading_overrides_never_enter_prompt(self):
        inputs = dict(event='Η εταιρεία δημοσίευσε τα αποτελέσματά της', event_source='Reuters, 24/11/2026',
                      us_head='UNSOURCED US HEADING', eu_head='UNSOURCED EU HEADING',
                      comm_head='UNSOURCED COMMODITIES HEADING')
        result = self.run_editor({'reading': '{event}\nΟι δείκτες δεν κινήθηκαν μαζί.'}, inputs=inputs)
        self.assertEqual(result.status, 0, result.stderr)
        self.assertIn('Reuters (24/11/2026)', result.prompt)
        self.assertNotIn('UNSOURCED', result.prompt)
        self.assertIn('Σύμφωνα με Reuters (24/11/2026):', json.loads(result.stdout)['reading'])

    def test_undated_stale_or_invalid_event_is_not_evidence(self):
        for source in ('', 'Reuters', 'Reuters, 25/11/2026', 'Reuters, 31/11/2026', '24/11/2026'):
            with self.subTest(source=source):
                inputs = dict(event='ΜΗ ΤΕΚΜΗΡΙΩΜΕΝΟ ΓΕΓΟΝΟΣ', event_source=source)
                result = self.run_editor(inputs=inputs)
                self.assertEqual(result.status, 0, result.stderr)
                self.assertNotIn(inputs['event'], result.prompt)
                self.assertEqual(self.run_editor({'reading': '{event}'}, inputs=inputs).status, 1)

    def test_dated_event_cannot_supply_unbound_numbers_or_lows(self):
        for event in ('Η εταιρεία ανακοίνωσε κέρδη 42 εκατ. ευρώ', 'Η μετοχή βρέθηκε στο χαμηλό ημέρας'):
            with self.subTest(event=event):
                inputs = dict(event=event, event_source='Reuters, 2026-11-24')
                result = self.run_editor({'reading': '{event}'}, inputs=inputs)
                self.assertEqual(result.status, 1)
                self.assertNotIn(event, result.prompt)


HOLIDAY = '2026-11-27'


def holiday_payload() -> dict:
    """Venue-dated packet: column labels read only 'Κλείσιμο', yet the table is populated."""
    return {
        'issue_date': HOLIDAY, 'report_date': '2026-11-25',
        'cash_dates': {'us': '2026-11-25', 'eu': '2026-11-26'},
        'hero': {'third_value': '−3,91%', 'third_label': 'NVIDIA'},
        'watch': [['Nvidia:', ' κλείσιμο 149,30 $· χαμηλό συνεδρίασης 141,17 $.'],
                  ['S&P 500:', ' κλείσιμο 7.182,78 μονάδες· χαμηλό συνεδρίασης 6.970,11 μονάδες.']],
        'index_rows': [
            ['ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 25/11', '', '', ''],
            ['S&P 500', '7.182,78', '−0,25%', '—'],
            ['Nasdaq Composite', '23.585,80', '−0,62%', '—'],
            ['Dow Jones', '50.182,95', '+0,33%', '—'],
            ['VIX', '28,29', '+7,32%', '—'],
            ['ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ 26/11', '', '', ''],
            ['Euro STOXX 50', '6.014,74', '+2,04%', '+3,86%'],
            ['DAX', '25.215,52', '+2,08%', '—'],
            ['CAC 40', '8.108,74', '+1,61%', '—'],
            ['FTSE 100', '10.609,30', '+1,75%', '—'],
        ],
        'sectors_us': [['Materials', 2.07], ['Energy', 0.74], ['Technology', -0.83]],
        'sector_us_caption': 'Κλάδοι S&P 500 — μεταβολή ημέρας 25/11',
        'spx_day_low': {'value': 6970.11, 'prior_close': 7200.78,
                        'pct': (6970.11 / 7200.78 - 1) * 100},
        'comm_close_label': 'Κλείσιμο', 'comm_prev_label': 'Προηγ.',
        'comm_rows': [
            ['ΠΕΤΡΕΛΑΙΟ · ΣΥΜΒΟΛΑΙΑ ($/ΒΑΡΕΛΙ)', '', '', ''],
            ['Brent (BZF27)', '94,61 (25/11)', '91,40 (24/11)', '+3,51%'],
            ['WTI (CLF27)', '83,68 (25/11)', '82,05 (24/11)', '+1,99%'],
            ['ΠΟΛΥΤΙΜΑ ΜΕΤΑΛΛΑ ($/ΟΥΓΓΙΑ)', '', '', ''],
            ['Χρυσός (GCG27)', '3.564,60 (25/11)', '3.591,10 (24/11)', '−0,74%'],
            ['Ασήμι (SIH27)', '40,54 (25/11)', '41,25 (24/11)', '−1,73%'],
            ['ΣΥΝΑΛΛΑΓΜΑ', '', '', ''],
            ['EUR/USD', '1,0970 (26/11)', '1,0962 (25/11)', '+0,07%'],
            ['USD/JPY', '159,21 (26/11)', '159,26 (25/11)', '−0,03%'],
            ['ΑΠΟΔΟΣΕΙΣ ΑΜΕΡΙΚΑΝΟΥ ΔΗΜΟΣΙΟΥ', '', '', ''],
            ['2ετές', '4,63% (24/11)', '4,63% (23/11)', '0 μ.β.'],
            ['10ετές', '4,91% (24/11)', '4,92% (23/11)', '−1 μ.β.'],
            ['30ετές', '5,30% (24/11)', '5,29% (23/11)', '+1 μ.β.'],
        ],
    }


class HolidayCommodityGateTests(unittest.TestCase):
    """2026-11-27 regression: the commodities section denied a table that was in the pack."""

    def setUp(self):
        self.payload = holiday_payload()
        self.moves = write_daily.market_moves(self.payload)
        self.draft = dict(
            headline=HEADLINE,
            reading=('Η συνεδρίαση δεν ήταν ενιαία.\n{market:us-spx-low}\nΟι κλάδοι κινήθηκαν μεικτά.\n'
                     'Το Brent κινήθηκε ανοδικά {news:none}\nΟ Euro STOXX 50, η Nvidia, ο κλάδος τεχνολογίας '
                     'και τα υλικά κινήθηκαν {news:none}'),
            us_head='Μεικτή εικόνα', us_paras=['Ο Dow {market:us-dow} ενισχύθηκε.',
                                              'Ο Nasdaq {market:us-nasdaq} υποχώρησε.'],
            eu_head='Άνοδος στην Ευρώπη', eu_para='Ο DAX {market:eu-dax} ενισχύθηκε.',
            comm_head='Άνοδος στο πετρέλαιο',
            comm_para='Η ενότητα κινήθηκε μεικτά.\n{market:comm-brent}',
            overnight='Χωρίς σημαντικές νυχτερινές κινήσεις.')

    def decode(self, **changes):
        prose = dict(self.draft, **changes)
        prose['reading'] = declare(self.payload, prose['reading'])
        packet = {'items': [], 'feeds': [{'name': 'Fixture', 'status': 'ok'}]}
        return write_daily.decode_editorial(json.dumps(prose, ensure_ascii=False), self.moves, '',
                                            self.payload, packet=packet)

    def test_holiday_label_still_feeds_brent_and_wti_to_the_editor_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / HOLIDAY
            folder.mkdir()
            (folder / f'daily-{HOLIDAY}.json').write_text(json.dumps(self.payload, ensure_ascii=False),
                                                          encoding='utf-8')
            stdout, stderr = io.StringIO(), io.StringIO()
            declared = dict(self.draft, reading=declare(self.payload, self.draft['reading']))
            with (patch.object(write_daily, 'OUT', Path(tmp)),
                  patch.object(write_daily, 'call_astra', return_value=json.dumps(declared)) as astra,
                  redirect_stdout(stdout), redirect_stderr(stderr)):
                status = write_daily.main(['--issue', HOLIDAY, '--dry'])
        self.assertEqual(status, 0, stderr.getvalue())
        prompt = astra.call_args.args[0]
        self.assertIn('Brent (BZF27): κλείσιμο 94,61', prompt)
        self.assertIn('ημέρα +3,51%', prompt)
        self.assertIn('WTI (CLF27)', prompt)
        self.assertIn('{market:comm-brent}: Το Brent έκλεισε στα 94,61 $ (+3,51%)', prompt)
        self.assertIn('Technology (κλάδος S&P 500): ημέρα −0,83%', prompt)
        self.assertIn('Nvidia: κλείσιμο 149,30', prompt)
        self.assertIn('{market:us-spx-low}: Ο S&P 500 σημείωσε χαμηλό ημέρας', prompt)
        labelled = dict(self.payload, comm_close_label='Κλείσιμο 24/11', comm_prev_label='Προηγ. 23/11')
        self.assertIn('Brent (BZF27)', write_daily.facts_from(labelled, write_daily.market_moves(labelled)))

    def test_commodity_absence_claim_is_rejected_when_rows_exist(self):
        for field, text in (('comm_head', 'Εμπορεύματα: χωρίς στοιχεία τιμών στο πακέτο'),
                            ('comm_para', 'Το πακέτο δεν περιέχει τιμές ή μεταβολές για πετρέλαιο.')):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, 'missing data'):
                    self.decode(**{field: text})

    def test_day_low_is_mandatory_in_the_reading_above_two_percent(self):
        with self.assertRaisesRegex(ValueError, 'Π3'):
            self.decode(reading='Η συνεδρίαση δεν ήταν ενιαία.\n{news:none}')
        rendered = self.decode()['reading']
        self.assertIn('6.970,11', rendered)
        self.assertIn('3,20%', rendered)

    def test_signless_or_contradictory_commodity_heading_is_rejected(self):
        for head in ('Η εικόνα στα εμπορεύματα', 'Πτώση στο πετρέλαιο',
                     'Πτώση στο πετρέλαιο, άνοδος στα μέταλλα'):
            with self.subTest(head=head):
                with self.assertRaisesRegex(ValueError, 'direction'):
                    self.decode(comm_head=head)
        self.decode(comm_head='Άνοδος στο πετρέλαιο, πτώση στα μέταλλα')

    def test_commodity_body_must_quantify_brent(self):
        with self.assertRaisesRegex(ValueError, 'Brent'):
            self.decode(comm_para='Η ενότητα κινήθηκε μεικτά.')

    def test_named_stock_requires_sector_comparison(self):
        with self.assertRaisesRegex(ValueError, 'Π8'):
            self.decode(us_paras=['Η Nvidia υποχώρησε αισθητά.', 'Ο Nasdaq υποχώρησε.'])
        rendered = self.decode(us_paras=['Η Nvidia {market:us-nvda} υποχώρησε περισσότερο από τον κλάδο τεχνολογίας.',
                                         'Ο Nasdaq {market:us-nasdaq} υποχώρησε.'])
        self.assertIn('κλάδο τεχνολογίας', rendered['us_paras'][0])

    def test_small_swing_does_not_require_a_day_low_reference(self):
        payload = dict(self.payload, spx_day_low={'value': 7_150.0, 'prior_close': 7_200.78, 'pct': -0.7})
        prose = dict(self.draft, reading=declare(payload, 'Η συνεδρίαση δεν ήταν ενιαία.\n{news:none}'))
        write_daily.decode_editorial(json.dumps(prose, ensure_ascii=False),
                                     write_daily.market_moves(payload), '', payload,
                                     packet={'items': [], 'feeds': [{'name': 'Fixture', 'status': 'ok'}]})


class NewsCauseGateTests(unittest.TestCase):
    """Π9: big oil/yield moves need a sourced cause from the news packet."""

    PACKET = {'items': [{'id': 'rigzone-1', 'feed': 'Rigzone', 'athens': '01/12 23:07',
                         'title': 'Oil Surges as Middle East Risks Intensify'}],
              'feeds': [{'name': 'Rigzone', 'status': 'ok'}]}

    @staticmethod
    def payload(brent='+4,81%', ten='+13 μ.β.'):
        return {'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'], ['Brent', '94,79 $ (01/12)', '90,44 $ (28/11)', brent]],
                'rates_rows': [['ΑΠΟΔΟΣΕΙΣ'], ['10ετές', '5,06% (01/12)', '4,93% (27/11)', ten]]}

    HEAD = '{market:us-spx} — ήρεμη συνεδρίαση'
    MOVES = {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,81%'}

    @classmethod
    def prose(cls, reading='Η συνεδρίαση κύλησε ήρεμα.\n{news:none}'):
        prose = {field: 'Περιγραφή χωρίς μέτρηση.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline=cls.HEAD, reading=reading,
                     us_paras=['Πρώτη παράγραφος.', 'Δεύτερη παράγραφος.'])
        return prose

    def test_large_moves_without_a_news_code_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Π9'):
            write_daily.check_cause(self.prose(), self.payload(), self.PACKET)

    def test_sourced_cause_passes_and_renders_the_attribution(self):
        reading = ('Το Brent ανέβηκε μετά τις επιθέσεις στον Κόλπο {news:rigzone-1}\n'
                   'Οι αποδόσεις του δεκαετούς ακολούθησαν την ίδια αιτία {news:rigzone-1}')
        write_daily.check_cause(self.prose(reading), self.payload(), self.PACKET)
        text = write_daily.render_editorial(self.prose(reading), self.MOVES, '', write_daily.news_refs(self.PACKET))
        self.assertIn('(Rigzone, 01/12 23:07)', text['reading'])

    def test_empty_packet_requires_the_declared_source_check(self):
        empty = {'items': [], 'feeds': [{'name': 'Rigzone', 'status': 'ok'}]}
        silent = self.prose()
        silent['reading'] = 'Οι πηγές ελέγχθηκαν.'
        with self.assertRaisesRegex(ValueError, 'Π9'):
            write_daily.check_cause(silent, self.payload(), empty)
        prose = self.prose('Το Brent και οι αποδόσεις του δεκαετούς κινήθηκαν {news:none}')
        write_daily.check_cause(prose, self.payload(), empty)
        text = write_daily.render_editorial(prose, self.MOVES, '', write_daily.news_refs(empty),
                                            conditions=write_daily.cause_conditions(self.payload()))
        self.assertNotIn('δεν εντοπίστηκε', text['reading'])
        self.assertNotIn('Έλεγχος πηγών', text['reading'])
        self.assertEqual(text['reading'], 'Το Brent και οι αποδόσεις του δεκαετούς κινήθηκαν.')

    def test_moves_below_the_thresholds_need_no_cause(self):
        write_daily.check_cause(self.prose('Η συνεδρίαση κύλησε ήρεμα {news:rigzone-1}'),
                               self.payload('+1,20%', '+3 μ.β.'), self.PACKET)

    def test_inline_greek_cause_renders_short_attribution(self):
        reading = 'Το Brent ανέβηκε μετά τις επιθέσεις κοντά στα Στενά του Ορμούζ {news:rigzone-1}'
        write_daily.check_cause(self.prose(reading), self.payload(ten='+1 μ.β.'), self.PACKET)
        text = write_daily.render_editorial(self.prose(reading), self.MOVES, '', write_daily.news_refs(self.PACKET))
        self.assertEqual(text['reading'],
                         'Το Brent ανέβηκε μετά τις επιθέσεις κοντά στα Στενά του Ορμούζ (Rigzone, 01/12 23:07).')

    def test_inline_unknown_news_code_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'unknown news reference'):
            write_daily.render_editorial(self.prose('Αιτία από αλλού {news:cnbc-9}'), self.MOVES, '',
                                         write_daily.news_refs(self.PACKET))

    def test_inline_cause_still_cannot_type_numbers(self):
        with self.assertRaisesRegex(ValueError, 'standalone reference'):
            write_daily.render_editorial(self.prose('Το Brent ανέβηκε 5% λόγω Ορμούζ {news:rigzone-1}'),
                                         self.MOVES, '', write_daily.news_refs(self.PACKET))

    def test_defensive_grouping_is_allowed_wording(self):
        self.assertTrue(write_daily.qualitative('Οι αμυντικοί κλάδοι οδήγησαν την αγορά', 'us_paras'))

    def test_empty_packet_never_invents_a_news_sentence(self):
        refs = write_daily.news_refs({'items': [], 'feeds': []})
        self.assertEqual(set(refs), {'{news:none}'})


class InlineMarketCodeTests(unittest.TestCase):
    HEAD = '{market:us-spx} — ήρεμη συνεδρίαση'
    MOVES = {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,81%'}
    SHORTS = {'{market:us-spx}': '+0,81%', '{market:us-nasdaq}': '−0,45%', '{market:eu-dax}': '+1,19%',
              '{market:comm-brent}': '+4,81%'}

    @classmethod
    def prose(cls, reading='Η συνεδρίαση κύλησε ήρεμα.\n{news:none}'):
        prose = {field: 'Περιγραφή χωρίς μέτρηση.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline=cls.HEAD, reading=reading,
                     us_paras=['Πρώτη παράγραφος.', 'Δεύτερη παράγραφος.'])
        return prose

    def render(self, prose):
        return write_daily.render_editorial(prose, self.MOVES, '', shorts=self.SHORTS)

    def test_inline_index_code_renders_short_change(self):
        text = self.render(self.prose('Ο Nasdaq {market:us-nasdaq} υποχώρησε με την τεχνολογία.'))
        self.assertEqual(text['reading'], 'Ο Nasdaq (−0,45%) υποχώρησε με την τεχνολογία.')

    def test_inline_code_must_follow_its_instrument_name(self):
        with self.assertRaisesRegex(ValueError, 'follow its instrument'):
            self.render(self.prose('Ο DAX {market:us-spx} ανέβηκε.'))

    def test_inline_direction_must_match_the_sign(self):
        with self.assertRaisesRegex(ValueError, 'contradicts the frozen sign'):
            self.render(self.prose('Ο Nasdaq {market:us-nasdaq} ενισχύθηκε με την τεχνολογία.'))

    def test_inline_code_respects_the_section_region(self):
        prose = self.prose()
        prose['us_paras'] = ['Οι δείκτες κινήθηκαν μεικτά με τον DAX {market:eu-dax} ανοδικά.', 'Δεύτερη παράγραφος.']
        with self.assertRaisesRegex(ValueError, 'outside its section'):
            self.render(prose)

    def test_standalone_code_still_renders_the_full_clause(self):
        text = self.render(self.prose('{market:us-spx}'))
        self.assertEqual(text['reading'], 'Ο S&P 500 ενισχύθηκε κατά 0,81%.')


class SectorNvidiaEconCodeTests(unittest.TestCase):
    def payload(self, caption_day='03/12'):
        return {'report_date': '2026-12-03', 'cash_dates': {'us': '2026-12-03', 'eu': '2026-12-03'},
                'sectors_us': [['Technology', 2.28], ['Health Care', -1.37]],
                'sector_us_caption': f'Κλάδοι S&P 500 — μεταβολή ημέρας {caption_day}',
                'hero': {'third_label': 'NVIDIA', 'third_value': '−3,16%'},
                'econ': [['ΗΠΑ · 01/12', '', '', '', '', ''],
                         ['Θέσεις εργασίας JOLTS', 'Οκτ. 2026', '7,53', '7,44', '7,74', 'εκατ.']]}

    def test_sector_codes_exist_only_for_the_captioned_session(self):
        codes = write_daily.sector_moves(self.payload())
        self.assertIn('{market:sec-us-health-care}', codes)
        self.assertIn('υγεία', codes['{market:sec-us-health-care}'])
        self.assertEqual(write_daily.sector_moves(self.payload('02/12')), {})

    def test_econ_code_renders_actual_against_consensus(self):
        prose = {field: 'Περιγραφή.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     reading='{econ:jolts}', us_paras=['Πρώτη.', 'Δεύτερη.'])
        text = write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,81%'},
                                            '', econ=write_daily.econ_moves(self.payload()))
        self.assertEqual(text['reading'], '7,74 εκατ. έναντι εκτίμησης 7,44 (προηγ. 7,53).')

    def test_unknown_econ_code_is_rejected(self):
        prose = {field: 'Περιγραφή.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading='{econ:gdp}',
                     us_paras=['Πρώτη.', 'Δεύτερη.'])
        with self.assertRaisesRegex(ValueError, 'unknown econ reference'):
            write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,81%'},
                                         '', econ={})

    def test_nvidia_inline_code_uses_the_hero_value(self):
        prose = {field: 'Περιγραφή.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     reading='Η Nvidia {market:us-nvda} υποχώρησε μετά την ακρόαση.',
                     us_paras=['Πρώτη.', 'Δεύτερη.'])
        text = write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,81%'},
                                            '', shorts={'{market:us-nvda}': '−3,16%'})
        self.assertEqual(text['reading'], 'Η Nvidia (−3,16%) υποχώρησε μετά την ακρόαση.')


class ExtendedCauseThresholdTests(unittest.TestCase):
    """Π9 covers indices, the hero stock and the widest sector, not only oil and yields."""

    PACKET = {'items': [{'id': 'rigzone-1', 'feed': 'Rigzone', 'athens': '01/12 23:07',
                         'title': 'Oil Surges as Middle East Risks Intensify'}],
              'feeds': [{'name': 'Rigzone', 'status': 'ok'}]}

    @staticmethod
    def prose(reading='Η συνεδρίαση κύλησε ήρεμα.\n{news:none}'):
        prose = {field: 'Περιγραφή χωρίς μέτρηση.' for field in write_daily.TEXT_FIELDS}
        prose.update(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading=reading,
                     us_paras=['Πρώτη παράγραφος.', 'Δεύτερη παράγραφος.'])
        return prose

    def test_nvidia_hero_move_above_three_percent_needs_a_source(self):
        payload = {'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'], ['Brent', '1 $', '1 $', '+0,10%']],
                   'hero': {'third_label': 'NVIDIA', 'third_value': '−3,16%'}}
        with self.assertRaisesRegex(ValueError, 'μετοχή hero'):
            write_daily.check_cause(self.prose(), payload, self.PACKET)

    def test_index_move_above_one_percent_needs_a_source(self):
        payload = {'index_rows': [['Euro STOXX 50', '6.100,00', '+1,19%', '+7,00%']],
                   'comm_rows': []}
        with self.assertRaisesRegex(ValueError, 'δείκτης'):
            write_daily.check_cause(self.prose(), payload, self.PACKET)

    def test_reading_must_cite_or_declare_a_news_check(self):
        payload = {'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'], ['Brent', '1 $', '1 $', '+0,10%']]}
        with self.assertRaisesRegex(ValueError, 'reading must cite'):
            write_daily.check_cause(self.prose('Οι δείκτες δεν κινήθηκαν μαζί.'), payload, {})


class ForwardEventsFactsTest(unittest.TestCase):
    def test_forward_block_keeps_only_the_issue_day(self):
        payload = {'issue_date': '2026-12-04', 'forward_rows': [
            ['Παρ. 04/12', '15:30', 'ΗΠΑ', 'Έκθεση απασχόλησης'],
            ['Τετ. 09/12', '21:00', 'ΗΠΑ', 'Απόφαση Fed']]}
        block = write_daily.forward_block(payload)
        self.assertIn('Έκθεση απασχόλησης', block)
        self.assertNotIn('Απόφαση Fed', block)

    def test_forward_block_defaults_when_nothing_is_scheduled(self):
        self.assertEqual(write_daily.forward_block({'issue_date': '2026-12-04'}),
                         'Κανένα προγραμματισμένο γεγονός.')


class OvernightCodeTests(unittest.TestCase):
    """R1: futures and Asia carry codes with their quote time, never in session paragraphs."""

    PAYLOAD = {'overnight': [
        {'code': 'fut-nq', 'label': 'Nasdaq 100', 'pct': -2.19, 'time': '07:29', 'status': 'live', 'age_min': 20},
        {'code': 'asia-kospi', 'label': 'Kospi', 'pct': -3.93, 'time': '07:19', 'status': 'live', 'age_min': 30}]}
    SHORTS = {'{market:fut-nq}': '−2,19%', '{market:asia-kospi}': '−3,93%'}

    def test_full_clause_carries_the_quote_time(self):
        moves = write_daily.overnight_moves(self.PAYLOAD)
        self.assertEqual(moves['{market:fut-nq}'], 'Τα συμβόλαια του Nasdaq 100 υποχωρούσαν κατά 2,19% (07:29)')
        self.assertEqual(moves['{market:asia-kospi}'], 'Ο Kospi υποχωρούσε κατά 3,93% (07:19)')

    def test_stale_or_missing_quotes_get_no_code(self):
        stale = {'overnight': [dict(self.PAYLOAD['overnight'][0], age_min=181)]}
        self.assertEqual(write_daily.overnight_moves(stale), {})
        self.assertEqual(write_daily.overnight_shorts(stale), {})
        self.assertEqual(write_daily.overnight_moves({'overnight': [{'code': 'fut-nq', 'pct': None}]}), {})

    def test_overnight_code_is_rejected_in_session_paragraphs(self):
        for field in ('us_paras', 'eu_para', 'comm_para'):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, 'outside its section'):
                    write_daily.inline_market('Ο Nasdaq {market:fut-nq} υποχώρησε.', field, 'us', self.SHORTS)

    def test_overnight_field_accepts_only_futures_and_asia(self):
        text = write_daily.inline_market('Ο Kospi {market:asia-kospi} υποχώρησε.', 'overnight', 'overnight', self.SHORTS)
        self.assertEqual(text, 'Ο Kospi (−3,93%) υποχώρησε.')
        with self.assertRaisesRegex(ValueError, 'futures/Asia'):
            write_daily.inline_market('Ο Nasdaq {market:us-nasdaq} υποχώρησε.', 'overnight', 'overnight',
                                      self.SHORTS | {'{market:us-nasdaq}': '+0,34%'})


class FreeHeadlineTests(unittest.TestCase):
    MOVES = {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'}
    SHORTS = {'{market:fut-nq}': '−2,19%', '{market:us-spx}': '+0,06%', '{market:sec-us-technology}': '+1,84%'}

    def test_free_sentence_renders_an_inline_overnight_code(self):
        rendered = write_daily.render_headline(
            'Τεχνητή νοημοσύνη υπό πίεση: τα futures του Nasdaq 100 {market:fut-nq} μετά το OpenAI',
            self.MOVES, self.SHORTS)
        self.assertIn('(−2,19%)', rendered)
        self.assertTrue(8 <= len(rendered.split()) <= 14)

    def test_sector_codes_and_more_than_two_codes_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'not allowed'):
            write_daily.render_headline('Η τεχνολογία οδήγησε την αγορά μετά την ανακοίνωση '
                                        '{market:sec-us-technology} της εταιρείας', self.MOVES, self.SHORTS)
        with self.assertRaisesRegex(ValueError, 'one or two'):
            write_daily.render_headline('Ο S&P 500 {market:us-spx}, ο Nasdaq {market:us-nasdaq} και τα '
                                        'futures του Nasdaq 100 {market:fut-nq} κινήθηκαν αντίθετα σήμερα',
                                        self.MOVES, self.SHORTS | {'{market:us-nasdaq}': '+0,34%'})

    def test_free_sentence_respects_the_word_bounds(self):
        with self.assertRaisesRegex(ValueError, '8–14'):
            write_daily.render_headline('Futures {market:fut-nq} πτώση', self.MOVES, self.SHORTS)

    def test_legacy_form_still_passes(self):
        self.assertEqual(write_daily.render_headline('{market:us-spx} — ήρεμη συνεδρίαση', self.MOVES),
                         'Ο S&P 500 ενισχύθηκε κατά 0,06% — ήρεμη συνεδρίαση')


class PerMoveCauseTests(unittest.TestCase):
    """R2: each triggered move needs its own line naming the instrument and a news code."""

    PAYLOAD = {'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'], ['Brent', '94,79 $ (01/12)', '90,44 $ (28/11)', '+4,81%']],
               'rates_rows': [['ΑΠΟΔΟΣΕΙΣ'], ['10ετές', '5,06% (01/12)', '4,93% (27/11)', '+1 μ.β.']],
               'sectors_us': [['Technology', 1.84], ['Communication Services', -1.75]],
               'overnight': [{'code': 'fut-nq', 'label': 'Nasdaq 100', 'pct': -2.19, 'time': '07:29',
                              'status': 'live', 'age_min': 20},
                             {'code': 'asia-kospi', 'label': 'Kospi', 'pct': -3.93, 'time': '07:19',
                              'status': 'live', 'age_min': 30}]}
    PACKET = {'items': [{'id': 'bbg-8', 'feed': 'Bloomberg Markets', 'athens': '04/12 00:25',
                         'title': 'Stocks Slide as OpenAI Report Revives Payoff Fears'}],
              'feeds': [{'name': 'Bloomberg Markets', 'status': 'ok'}]}

    def prose(self, reading):
        return dict(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                    reading=reading, us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'],
                    eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.', comm_head='Άνοδος στο πετρέλαιο',
                    comm_para='Το Brent ανέβηκε.', overnight='Χωρίς σημαντικές νυχτερινές κινήσεις.')

    def test_oil_cause_alone_leaves_the_other_moves_unexplained(self):
        reading = 'Το Brent ανέβηκε μετά την είδηση {news:bbg-8}'
        with self.assertRaisesRegex(ValueError, 'futures ≥1%'):
            write_daily.check_cause(self.prose(reading), self.PAYLOAD, self.PACKET)

    def test_each_condition_needs_its_own_line(self):
        reading = ('Το Brent ανέβηκε μετά την είδηση {news:bbg-8}\n'
                   'Τα futures του Nasdaq 100 υποχώρησαν {news:bbg-8}\n'
                   'Ο Kospi υποχώρησε {news:bbg-8}\n'
                   'Η τεχνολογία ενισχύθηκε {news:bbg-8}')
        with self.assertRaisesRegex(ValueError, 'επικοινωνίες'):
            write_daily.check_cause(self.prose(reading), self.PAYLOAD, self.PACKET)

    def test_declaration_is_recorded_in_the_audit(self):
        reading = ('Το Brent ανέβηκε {news:bbg-8}\nΤα futures υποχώρησαν {news:bbg-8}\n'
                   'Ο Kospi υποχώρησε {news:bbg-8}\n'
                   'Η τεχνολογία και οι επικοινωνίες κινήθηκαν χωρίς δημοσιευμένη αιτία {news:none}')
        audit = {}
        write_daily.check_cause(self.prose(reading), self.PAYLOAD, self.PACKET, audit)
        self.assertTrue(any('τεχνολογ' in label for label in audit['news_none_for']))
        self.assertTrue(any('επικοινωνί' in label for label in audit['news_none_for']))


class GoldAndDeclarationTests(unittest.TestCase):
    PACKET = {'items': [{'id': 'bbg-5', 'feed': 'Bloomberg Markets', 'athens': '04/12 00:05',
                         'title': 'Gold Falls With Tech Stocks After Bitcoin Rout'}],
              'feeds': [{'name': 'Bloomberg Markets', 'status': 'ok'}]}

    def payload(self):
        return {'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'], ['Χρυσός', '4.100,00 $ (03/12)', '4.000,00 $ (02/12)', '+2,48%']]}

    def prose(self, reading):
        return dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading=reading, us_head='ΗΠΑ',
                    us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.',
                    comm_head='Άνοδος στο πετρέλαιο', comm_para='Το Brent ανέβηκε.',
                    overnight='Χωρίς σημαντικές νυχτερινές κινήσεις.')

    def test_gold_above_two_percent_needs_its_own_cause(self):
        with self.assertRaisesRegex(ValueError, 'χρυσός ≥2%'):
            write_daily.check_cause(self.prose('Οι αγορές κινήθηκαν ήρεμα {news:bbg-5}'), self.payload(),
                                    self.PACKET)

    def test_inline_declaration_is_silent_in_the_text(self):
        reading = ('Ο χρυσός κινήθηκε μεικτά μετά την είδηση {news:bbg-5}\n'
                   'Ο χρυσός ενισχύθηκε {news:none}')
        prose = self.prose(reading)
        write_daily.check_cause(prose, self.payload(), self.PACKET)
        text = write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'},
                                            '', write_daily.news_refs(self.PACKET),
                                            conditions=write_daily.cause_conditions(self.payload()))
        self.assertIn('Ο χρυσός ενισχύθηκε', text['reading'])
        self.assertNotIn('δεν εντοπίστηκε', text['reading'])
        self.assertNotIn('χωρίς σαφή αιτία', text['reading'])

    def test_absence_wording_is_rejected_even_with_none_declaration(self):
        payload = {'report_date': '2026-12-03', 'issue_date': '2026-12-04', 'index_rows': [],
                   'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'], ['Χρυσός', '4.100,00 $', '4.000,00 $', '+2,48%']]}
        reading = ('Ο χρυσός ενισχύθηκε χωρίς σαφή αιτία {news:none}')
        with self.assertRaisesRegex(ValueError, 'absence wording'):
            write_daily.decode_editorial(json.dumps(self.prose(reading), ensure_ascii=False),
                                         {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'},
                                         '', payload, packet=self.PACKET)

    def test_writer_supplied_missing_cause_sentence_is_never_printed(self):
        reading = ('Ο χρυσός κινήθηκε ανοδικά. Για τις κινήσεις των υλικών δεν '
                   'εντοπίστηκε δημοσιευμένη αιτία στις πηγές μας.')
        text = write_daily.render_editorial(self.prose(reading),
                                            {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'}, '',
                                            write_daily.news_refs(self.PACKET),
                                            conditions=write_daily.cause_conditions(self.payload()))
        self.assertNotIn('δεν εντοπίστηκε', text['reading'])
        self.assertNotIn('δημοσιευμένη αιτία', text['reading'])
        self.assertEqual(text['reading'], 'Ο χρυσός κινήθηκε ανοδικά.')


class SectorStemTests(unittest.TestCase):
    def test_genitive_sector_name_passes_the_identity_gate(self):
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading='Η άνοδος των υλικών '
                     '{market:sec-us-materials} ξεχώρισε.', us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'],
                     eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.', comm_head='Άνοδος στο πετρέλαιο',
                     comm_para='Το Brent ανέβηκε.', overnight='Χωρίς σημαντικές νυχτερινές κινήσεις.')
        text = write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'},
                                            '', shorts={'{market:sec-us-materials}': '+1,20%'})
        self.assertIn('(+1,20%)', text['reading'])


class RegionScopedCauseTests(unittest.TestCase):
    """R11/R12: causes only count in the fields of their region; the reading carries the top move."""

    PACKET = {'items': [{'id': 'bbg-8', 'feed': 'Bloomberg Markets', 'athens': '04/12 00:25',
                         'title': 'Stocks Slide as OpenAI Report Revives Payoff Fears'}],
              'feeds': [{'name': 'Bloomberg Markets', 'status': 'ok'}]}

    def payload(self):
        return {'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'], ['Brent', '94,79 $ (01/12)', '90,44 $ (28/11)', '+4,81%']],
                'sectors_us': [['Technology', 1.84]],
                'sectors_eu': [['Τεχνολογία', 1.86], ['Βιομηχανία', 1.57]],
                'overnight': [{'code': 'fut-nq', 'label': 'Nasdaq 100', 'pct': -2.19, 'time': '07:29',
                               'status': 'live', 'age_min': 20}]}

    def prose(self, reading, us=None, eu=None):
        return dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading=reading, us_head='ΗΠΑ',
                    us_paras=us or ['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη',
                    eu_para=eu or 'Σταθερή εικόνα.', comm_head='Άνοδος στο πετρέλαιο',
                    comm_para='Το Brent ανέβηκε.', overnight='Χωρίς σημαντικές νυχτερινές κινήσεις.')

    def test_eu_sector_cannot_be_covered_by_a_us_paragraph(self):
        reading = ('Το Brent ανέβηκε {news:bbg-8}\nΤα futures του Nasdaq υποχώρησαν {news:bbg-8}\n'
                   'Η τεχνολογία ενισχύθηκε {news:bbg-8}')
        us = ['Η βιομηχανία {market:sec-us-industrials} και η τεχνολογία κινήθηκαν ανοδικά {news:bbg-8}',
              'Δεύτερη.']
        eu = 'Η τεχνολογία ενισχύθηκε {news:bbg-8}'
        with self.assertRaisesRegex(ValueError, 'Ευρώπη · βιομηχανία'):
            write_daily.check_cause(self.prose(reading, us, eu), self.payload(), self.PACKET)

    def test_declaration_counts_only_on_its_own_line(self):
        reading = ('Το Brent ανέβηκε {news:bbg-8}\nΤα futures υποχώρησαν {news:bbg-8}\n'
                   'Η τεχνολογία ενισχύθηκε {news:bbg-8}\n')
        us = ['Η βιομηχανία κινήθηκε ανοδικά.', '{news:none}']
        eu = 'Η τεχνολογία ενισχύθηκε {news:bbg-8}'
        with self.assertRaisesRegex(ValueError, 'βιομηχανία'):
            write_daily.check_cause(self.prose(reading, us, eu), self.payload(), self.PACKET)

    def test_reading_must_state_the_overnight_cause(self):
        reading = ('Το Brent ανέβηκε {news:bbg-8}\n'
                   'Η τεχνολογία ενισχύθηκε {news:bbg-8}\n'
                   'Η βιομηχανία ενισχύθηκε {news:bbg-8}')
        prose = self.prose(reading, ['Πρώτη {news:bbg-8}', 'Δεύτερη.'],
                           'Η τεχνολογία ενισχύθηκε {news:bbg-8}')
        prose['overnight'] = 'Τα futures του Nasdaq υποχώρησαν {news:bbg-8}'
        with self.assertRaisesRegex(ValueError, 'R12'):
            write_daily.check_cause(prose, self.payload(), self.PACKET)


class GoldConditionTests(unittest.TestCase):
    """R17: contract-tagged rows must still create the gold / Brent conditions."""

    def payload(self, gold='+2,48%', brent='−2,51%'):
        return {'comm_rows': [['ΕΜΠΟΡΕΥΜΑΤΑ'],
                              ['Brent (BZG27)', '92,94 (03/12)', '95,33 (02/12)', brent],
                              ['Χρυσός (GCG27)', '3.770,90 (03/12)', '3.679,50 (02/12)', gold]]}

    def prose(self, reading):
        return dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading=reading, us_head='ΗΠΑ',
                    us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.',
                    comm_head='Εμπορεύματα', comm_para='Η εικόνα.', overnight='Χωρίς κινήσεις.')

    def test_tagged_gold_and_brent_rows_create_their_conditions(self):
        labels = [c['label'] for c in write_daily.cause_conditions(self.payload())]
        self.assertIn('χρυσός ≥2%', labels)
        self.assertIn('Brent ≥2%', labels)
        labels = [c['label'] for c in write_daily.cause_conditions(self.payload(gold='+1,00%', brent='−1,00%'))]
        self.assertNotIn('χρυσός ≥2%', labels)
        self.assertNotIn('Brent ≥2%', labels)

    def test_gold_without_a_cause_line_is_rejected(self):
        packet = {'items': [{'id': 'bbg-5', 'feed': 'Bloomberg Markets', 'athens': '04/12 01:49',
                             'title': 'Gold Drops With Stocks'}], 'feeds': []}
        with self.assertRaisesRegex(ValueError, 'χρυσός ≥2%'):
            write_daily.check_cause(self.prose('Το πετρέλαιο υποχώρησε {news:bbg-5}'), self.payload(), packet)


class SentenceCompletionTests(unittest.TestCase):
    """R18: the code closes a complete sentence; no split sentences or trailing commas."""

    def prose(self, reading):
        return dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading=reading, us_head='ΗΠΑ',
                    us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.',
                    comm_head='Εμπορεύματα', comm_para='Η εικόνα.', overnight='Χωρίς κινήσεις.')

    def test_trailing_comma_before_a_code_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'complete the sentence'):
            write_daily.check_cause(self.prose('Ο χρυσός κινήθηκε ανοδικά, {news:none}'),
                                    {'comm_rows': []}, {'items': [], 'feeds': []})

    def test_a_continuation_line_after_a_code_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'complete the sentence'):
            write_daily.check_cause(self.prose('Οι ασφάλειες υποχώρησαν αισθητά {news:none}\n'
                                               'παρά την ήπια άνοδο των δεικτών.'),
                                    {'comm_rows': []}, {'items': [], 'feeds': []})


class NumberGateTests(unittest.TestCase):
    """R14: session paragraphs must carry inline market codes."""

    def payload(self):
        return {'report_date': '2026-12-03', 'issue_date': '2026-12-04',
                'index_rows': [['ΗΠΑ · ΚΛΕΙΣΙΜΟ 03/12', '', '', ''],
                               ['S&P 500', '7.405,98', '+0,06%', '+8,19%'],
                               ['Nasdaq Composite', '24.773,02', '+0,34%', '+6,59%'],
                               ['Dow Jones', '51.156,87', '−0,20%', '+6,44%'],
                               ['ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ 03/12', '', '', ''],
                               ['Euro STOXX 50', '6.221,01', '+0,17%', '+7,42%']],
                'comm_rows': [], 'rates_rows': []}

    def prose(self, us, eu):
        return dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading='Ήρεμη συνεδρίαση {news:none}',
                    us_head='ΗΠΑ', us_paras=us, eu_head='Ευρώπη', eu_para=eu,
                    comm_head='Εμπορεύματα', comm_para='Σταθερή εικόνα.',
                    overnight='Χωρίς σημαντικές νυχτερινές κινήσεις.')

    def test_us_needs_two_codes_and_eu_one(self):
        payload = self.payload()
        moves = write_daily.market_moves(payload)
        event = ''
        news = write_daily.news_refs({'items': [], 'feeds': []})
        with self.assertRaisesRegex(ValueError, 'two inline market codes'):
            write_daily.decode_editorial(json.dumps(self.prose(
                ['Ο Nasdaq {market:us-nasdaq} ενισχύθηκε.', 'Ο Dow κινήθηκε χαμηλότερα.'],
                'Ο Euro STOXX {market:eu-stoxx} ενισχύθηκε.'), ensure_ascii=False), moves, event, payload, news,
                {'items': [], 'feeds': []})
        with self.assertRaisesRegex(ValueError, 'one inline market code'):
            write_daily.decode_editorial(json.dumps(self.prose(
                ['Ο Nasdaq {market:us-nasdaq} ενισχύθηκε.', 'Ο Dow {market:us-dow} κινήθηκε χαμηλότερα.'],
                'Οι δείκτες κινήθηκαν ήρεμα.'), ensure_ascii=False), moves, event, payload, news,
                {'items': [], 'feeds': []})
        text = write_daily.decode_editorial(json.dumps(self.prose(
            ['Ο Nasdaq {market:us-nasdaq} ενισχύθηκε.', 'Ο Dow {market:us-dow} κινήθηκε χαμηλότερα.'],
            'Ο Euro STOXX {market:eu-stoxx} ενισχύθηκε.'), ensure_ascii=False), moves, event, payload, news,
            {'items': [], 'feeds': []})
        self.assertIn('(+0,34%)', text['us_paras'][0])

    def test_named_nvidia_needs_its_code(self):
        payload = self.payload()
        payload['hero'] = {'third_label': 'NVIDIA', 'third_value': '−0,76%'}
        moves = write_daily.market_moves(payload)
        news = write_daily.news_refs({'items': [], 'feeds': []})
        prose = self.prose(['Η Nvidia υποχώρησε έναντι της τεχνολογίας, όπως και ο Nasdaq '
                            '{market:us-nasdaq} και ο Dow {market:us-dow}.',
                            'Δεύτερη παράγραφος.'], 'Ο Euro STOXX {market:eu-stoxx} ενισχύθηκε.')
        with self.assertRaisesRegex(ValueError, 'us-nvda'):
            write_daily.decode_editorial(json.dumps(prose, ensure_ascii=False), moves, '', payload, news,
                                         {'items': [], 'feeds': []})


class InlineAttributionTests(unittest.TestCase):
    """R19: each source sits next to the claim it supports, not all at the end of the sentence."""

    PACKET = {'items': [{'id': 'bbg-8', 'feed': 'Bloomberg Markets', 'athens': '04/12 00:25',
                         'title': 'Stocks Slide as OpenAI Report Revives Payoff Fears'},
                        {'id': 'rigzone-9', 'feed': 'Rigzone', 'athens': '03/12 23:37',
                         'title': 'Oil Falls as Traders Take Profits'}],
              'feeds': []}

    def test_two_claims_keep_their_own_sources(self):
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     reading='Ο Kospi υποχώρησε {news:bbg-8}, ενώ το Brent πιέστηκε {news:rigzone-9}.',
                     us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη',
                     eu_para='Σταθερή εικόνα.', comm_head='Εμπορεύματα', comm_para='Η εικόνα.',
                     overnight='Χωρίς κινήσεις.')
        text = write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'},
                                            '', write_daily.news_refs(self.PACKET))
        self.assertEqual(text['reading'],
                         'Ο Kospi υποχώρησε (Bloomberg Markets, 04/12 00:25), ενώ το Brent πιέστηκε '
                         '(Rigzone, 03/12 23:37).')


class DeclarationPunctuationTests(unittest.TestCase):
    def test_a_declaration_line_keeps_its_full_stop(self):
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     reading='Ο χρυσός κινήθηκε ανοδικά {news:none}', us_head='ΗΠΑ',
                     us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.',
                     comm_head='Εμπορεύματα', comm_para='Η εικόνα.', overnight='Χωρίς κινήσεις.')
        payload = {'comm_rows': [['Χρυσός (GCG27)', '1', '1', '+2,48%']]}
        text = write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'},
                                            '', write_daily.news_refs({'items': [], 'feeds': []}),
                                            conditions=write_daily.cause_conditions(payload))
        self.assertEqual(text['reading'], 'Ο χρυσός κινήθηκε ανοδικά.')
        self.assertNotIn('δημοσιευμένη αιτία', text['reading'])


class LoneDeclarationTests(unittest.TestCase):
    def test_a_lone_declaration_never_renders_a_stray_full_stop(self):
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     reading='Η συνεδρίαση κύλησε ήρεμα {news:bbg-8}.\\n{news:none}',
                     us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη',
                     eu_para='Σταθερή εικόνα.', comm_head='Εμπορεύματα', comm_para='Η εικόνα.',
                     overnight='Χωρίς κινήσεις.')
        packet = {'items': [{'id': 'bbg-8', 'feed': 'Bloomberg Markets', 'athens': '07/12 00:12',
                             'title': 'Stocks Slide'}], 'feeds': []}
        text = write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'},
                                            '', write_daily.news_refs(packet))
        self.assertNotIn('. .', text['reading'])
        self.assertTrue(text['reading'].endswith('.'))


class VixExemptionTests(unittest.TestCase):
    """Owner decision 07/12: the VIX is exempt from Π9 and from «χωρίς αιτία» declarations."""

    def payload(self, vix='+17,39%'):
        return {'index_rows': [['ΗΠΑ · ΚΛΕΙΣΙΜΟ 04/12', '', '', ''],
                               ['VIX', '21,67', vix, '—']]}

    def test_a_large_vix_move_creates_no_condition(self):
        labels = [c['label'] for c in write_daily.cause_conditions(self.payload())]
        self.assertFalse(any('VIX' in label for label in labels))

    def test_a_vix_declaration_is_not_collected_as_unmatched(self):
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     reading='Ο VIX ενισχύθηκε απότομα {news:none}', us_head='ΗΠΑ',
                     us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.',
                     comm_head='Εμπορεύματα', comm_para='Η εικόνα.', overnight='Χωρίς κινήσεις.')
        audit = {}
        write_daily.check_cause(prose, self.payload(), {'items': [], 'feeds': []}, audit)
        self.assertEqual(audit.get('news_none_unmatched'), [])


class VixOnlyTests(unittest.TestCase):
    def test_a_line_naming_vix_and_another_instrument_is_not_exempt(self):
        self.assertFalse(write_daily.vix_only('Ο VIX και ο χρυσός κινήθηκαν αντίθετα'))
        self.assertTrue(write_daily.vix_only('Ο VIX ενισχύθηκε απότομα'))


class NoKeywordAutoCiteTests(unittest.TestCase):
    """R21 v2: a covering keyword never auto-cites and never mutates the draft."""

    PACKET = {'items': [{'id': 'bbg-5', 'feed': 'Bloomberg Markets', 'athens': '04/12 01:49',
                         'title': 'Gold Drops With Stocks After Bitcoin Rout'}], 'feeds': []}

    def prose(self):
        return dict(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                    reading='Η συνεδρίαση κύλησε ήρεμα {news:bbg-5}', us_head='ΗΠΑ',
                    us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.',
                    comm_head='Εμπορεύματα', comm_para='Ο χρυσός κινήθηκε ανοδικά {news:none}',
                    overnight='Χωρίς κινήσεις.')

    def payload(self):
        return {'comm_rows': [['Χρυσός (GCG27)', '1', '1', '+2,48%']]}

    def test_a_covering_item_does_not_replace_none_on_the_same_line(self):
        prose, audit = self.prose(), {}
        before = dict(prose)
        write_daily.check_cause(prose, self.payload(), self.PACKET, audit)
        self.assertEqual(prose, before)
        self.assertIn('{news:none}', prose['comm_para'])
        self.assertNotIn('{news:bbg-5}', prose['comm_para'])
        self.assertNotIn('cited_from_covering', audit)
        self.assertIn('χρυσός ≥2%', audit['news_none_for'])

    def test_failed_news_review_rejects_a_no_source_declaration(self):
        packet = {'items': self.PACKET['items'],
                  'feeds': [{'name': 'Bloomberg Markets', 'status': 'error'}],
                  'status': 'failed'}
        with self.assertRaisesRegex(ValueError, 'news review'):
            write_daily.check_cause(self.prose(), self.payload(), packet)


class SectorCodeGateTests(unittest.TestCase):
    def payload(self):
        return {'sectors_eu': [['Τεχνολογία', 1.86]]}

    def prose(self, eu):
        return dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading='Ήρεμη συνεδρίαση {news:none}',
                    us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη', eu_para=eu,
                    comm_head='Εμπορεύματα', comm_para='Η εικόνα.', overnight='Χωρίς κινήσεις.')

    def test_a_named_eu_sector_needs_its_code(self):
        with self.assertRaisesRegex(ValueError, 'without its'):
            write_daily.check_sector_codes(self.prose('Η ευρωπαϊκή τεχνολογία ενισχύθηκε αισθητά.'),
                                           self.payload())
        write_daily.check_sector_codes(
            self.prose('Η ευρωπαϊκή τεχνολογία {market:sec-eu-technology} ενισχύθηκε αισθητά.'),
            self.payload())

    def test_the_fallback_does_not_excuse_missing_code_on_absence_wording(self):
        with self.assertRaisesRegex(ValueError, 'without its'):
            write_daily.check_sector_codes(
                self.prose('Για τις κινήσεις της τεχνολογίας δεν εντοπίστηκε δημοσιευμένη αιτία '
                           'στις πηγές μας.'), self.payload())


class AttributionRepeatTests(unittest.TestCase):
    def test_a_repeated_source_becomes_op(self):
        packet = {'items': [{'id': 'bbg-5', 'feed': 'Bloomberg Markets', 'athens': '04/12 01:49',
                             'title': 'Gold Drops'}], 'feeds': []}
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     reading='Ο χρυσός κινήθηκε {news:bbg-5}. Το ασήμι ακολούθησε {news:bbg-5}.',
                     us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη',
                     eu_para='Σταθερή εικόνα.', comm_head='Εμπορεύματα', comm_para='Η εικόνα.',
                     overnight='Χωρίς κινήσεις.')
        text = write_daily.render_editorial(prose, {'{market:us-spx}': 'Ο S&P 500 ενισχύθηκε κατά 0,06%'},
                                            '', write_daily.news_refs(packet))
        self.assertIn('(Bloomberg Markets, 04/12 01:49)', text['reading'])
        self.assertIn('(ό.π.)', text['reading'])


class HolidayV2FitsAlreadyDeclaredNoneTests(unittest.TestCase):
    """No keyword auto-cite changes: presence of a matching word stays writer's choice."""

    def test_a_matching_keyword_never_rewrites_none(self):
        packet = {'items': [{'id': 'rz-1', 'feed': 'Rigzone', 'athens': '07/12 01:00',
                             'title': 'Oil slides on inventory build'}], 'feeds': []}
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση',
                     reading='Η συνεδρίαση κύλησε ήρεμα {news:none}', us_head='ΗΠΑ',
                     us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη', eu_para='Σταθερή εικόνα.',
                     comm_head='Εμπορεύματα', comm_para='Το Brent κινήθηκε {news:none}',
                     overnight='Χωρίς κινήσεις.')
        payload = {'comm_rows': [['Brent', '94,79 $', '90,44 $', '+4,81%']]}
        write_daily.check_cause(prose, payload, packet)
        self.assertIn('{news:none}', prose['comm_para'])
        self.assertNotIn('{news:rz-1}', prose['comm_para'])


class SectorCollisionTests(unittest.TestCase):
    """Review #3: «βασικοί πόροι»/«τράπεζες» must not match «βασικοί δείκτες»/«Τράπεζα». """

    def test_basic_indices_do_not_demand_the_basic_resources_code(self):
        payload = {'sectors_eu': [['Βασικοί πόροι', 1.6]]}
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading='Ήρεμη συνεδρίαση {news:none}',
                     us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη',
                     eu_para='Παρά την ήπια άνοδο των βασικών δεικτών της περιοχής.', comm_head='Εμπορεύματα',
                     comm_para='Η εικόνα.', overnight='Χωρίς κινήσεις.')
        write_daily.check_sector_codes(prose, payload)

    def test_the_bank_of_england_is_not_the_banks_sector(self):
        payload = {'sectors_eu': [['Τράπεζες', -1.6]]}
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading='Ήρεμη συνεδρίαση {news:none}',
                     us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη',
                     eu_para='Η Τράπεζα της Αγγλίας μίλησε για τον πληθωρισμό.', comm_head='Εμπορεύματα',
                     comm_para='Η εικόνα.', overnight='Χωρίς κινήσεις.')
        write_daily.check_sector_codes(prose, payload)

    def test_the_code_must_accompany_the_naming_sentence(self):
        payload = {'sectors_eu': [['Τεχνολογία', 1.86]]}
        prose = dict(headline='{market:us-spx} — ήρεμη συνεδρίαση', reading='Ήρεμη συνεδρίαση {news:none}',
                     us_head='ΗΠΑ', us_paras=['Πρώτη.', 'Δεύτερη.'], eu_head='Ευρώπη',
                     eu_para=('Η τεχνολογία ενισχύθηκε. Ο κλάδος τεχνολογίας έκλεισε ανοδικά '
                              '{market:sec-eu-technology}.'), comm_head='Εμπορεύματα',
                     comm_para='Η εικόνα.', overnight='Χωρίς κινήσεις.')
        with self.assertRaisesRegex(ValueError, 'same or previous'):
            write_daily.check_sector_codes(prose, payload)
