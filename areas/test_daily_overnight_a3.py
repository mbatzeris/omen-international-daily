"""A3 overnight selection, quiet-day measured picture, and render gates."""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

import check_pdf
import make_daily
import overnight
import write_daily

PACKET_OK = {'items': [], 'feeds': [{'name': 'Fixture', 'status': 'ok'}], 'status': 'ok'}

# Private archived inputs are never tracked in this repo. Point the archive
# environment variables at an ignored/private directory; tests skip when absent.
_ATTEMPTS_ROOT = Path(os.environ.get(
    'OMEN_A3_ARCHIVE_ROOT',
    '/home/hermes/projects/international-markets-release-review/work/edition-attempts'))
_A4_28_ARCHIVE = Path(os.environ.get(
    'OMEN_A4_ARCHIVE_DIR',
    str(Path(__file__).resolve().parent.parent / 'work' / 'archives' / 'a4-dec28')))
ARCHIVES = {
    '14': _ATTEMPTS_ROOT / 'review-xbmb3qqo/inputs/2026-12-14',
    '21': _ATTEMPTS_ROOT / 'review-nyif7g_g/inputs/2026-12-21',
    '22': _ATTEMPTS_ROOT / 'review-4oqy8nc5/inputs/2026-12-22',
    '23': _ATTEMPTS_ROOT / 'review-0pm02n4p/inputs/2026-12-23',
    '28': _A4_28_ARCHIVE,
}


def row(code, label, pct, *, status='live', time='08:30', age_min=10):
    return {'code': code, 'label': label, 'value': 100.0, 'prev': 100.0,
            'pct': pct, 'time': time, 'status': status, 'age_min': age_min}


def base_payload(overnight_rows):
    # A normal weekday keeps A3 gate tests independent of A4's post-holiday
    # headline freshness rule (which is covered in test_daily_a4_freshness.py).
    return {
        'issue_date': '2026-12-04', 'report_date': '2026-12-03',
        'cash_dates': {'us': '2026-12-03', 'eu': '2026-12-03'},
        'index_rows': [
            ['ΗΠΑ · ΚΛΕΙΣΙΜΟ 03/12', '', '', ''],
            ['S&P 500', '7.430,93', '+0,10%', '+1,00%'],
            ['Nasdaq Composite', '25.000,00', '+0,10%', '+1,00%'],
            ['Dow Jones', '50.000,00', '+0,10%', '+1,00%'],
            ['VIX', '17,00', '+0,10%', '—'],
            ['ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ 03/12', '', '', ''],
            ['Euro STOXX 50', '6.000,00', '+0,10%', '+1,00%'],
        ],
        'comm_rows': [
            ['ΕΜΠΟΡΕΥΜΑΤΑ', '', '', ''],
            ['Brent (BZG27)', '94,00 $ (03/12)', '93,50 $ (02/12)', '+0,10%'],
        ],
        'sectors_us': [], 'sectors_eu': [], 'econ': [],
        'overnight': overnight_rows,
    }


def prose(overnight_text):
    return {
        'headline': '{market:us-spx} — μεικτή εικόνα στη Wall Street',
        'reading': 'Οι δείκτες κινήθηκαν μεικτά.\n{news:none}',
        'us_head': 'ΗΠΑ',
        'us_paras': ['Ο S&P 500 {market:us-spx} κινήθηκε μεικτά.',
                     'Ο Nasdaq {market:us-nasdaq} κινήθηκε μεικτά.'],
        'eu_head': 'Ευρώπη',
        'eu_para': 'Ο Euro STOXX 50 {market:eu-stoxx} κινήθηκε μεικτά.',
        'comm_head': 'Ήπια άνοδος στο πετρέλαιο',
        'comm_para': 'Το Brent {market:comm-brent} κινήθηκε ελαφρώς ανοδικά.',
        'overnight': overnight_text,
    }


def decode(payload, overnight_text):
    return write_daily.decode_prose(
        prose(overnight_text), write_daily.market_moves(payload), '', payload, packet=PACKET_OK)


class OvernightThresholdTests(unittest.TestCase):
    def required_codes(self, rows):
        return write_daily.overnight_selection({'overnight': rows})['required_codes']

    def test_asia_es_ym_nq_threshold_boundaries_are_inclusive(self):
        for code, label, threshold in (
                ('asia-nikkei', 'Nikkei 225', 1.0),
                ('asia-kospi', 'Kospi', 1.0),
                ('asia-hsi', 'Hang Seng', 1.0),
                ('fut-es', 'S&P 500', 0.5),
                ('fut-ym', 'Dow Jones', 0.5),
                ('fut-nq', 'Nasdaq 100', 0.6)):
            with self.subTest(code=code):
                self.assertEqual(self.required_codes([row(code, label, threshold)]), [code])
                self.assertEqual(self.required_codes([row(code, label, -threshold)]), [code])
                below = round(threshold - 0.01, 2)
                self.assertEqual(self.required_codes([row(code, label, below)]), [])
                self.assertEqual(self.required_codes([row(code, label, -below)]), [])

    def test_missing_or_stale_live_quotes_are_not_zero_and_not_inferred(self):
        rows = [{'code': 'fut-es', 'label': 'S&P 500', 'pct': None, 'time': '08:30',
                 'status': 'live', 'age_min': 10},
                {'code': 'fut-nq', 'label': 'Nasdaq 100', 'pct': 0.7, 'time': '07:00',
                 'status': 'live', 'age_min': 181}]
        selection = write_daily.overnight_selection({'overnight': rows})
        self.assertEqual(selection['observed'], [])
        self.assertEqual(selection['required'], [])
        self.assertEqual(selection['picture'], '')

    def test_closed_asian_final_close_stays_valid_for_a_late_replay(self):
        rows = [row('asia-nikkei', 'Nikkei 225', 1.94, status='closed',
                    time='08:45', age_min=321.1)]
        selection = write_daily.overnight_selection({'overnight': rows})
        self.assertEqual(selection['required_codes'], ['asia-nikkei'])

    def test_prewrite_payload_carries_the_selected_movers(self):
        payload = base_payload([
            row('fut-es', 'S&P 500', -0.35),
            row('fut-nq', 'Nasdaq 100', -0.73),
            row('fut-ym', 'Dow Jones', -0.11),
            row('asia-hsi', 'Hang Seng', -1.18, time='08:25', age_min=15),
        ])
        payload['overnight_movers'] = write_daily.overnight_selection(payload)['required']
        self.assertEqual([r['code'] for r in payload['overnight_movers']],
                         ['asia-hsi', 'fut-nq'])
        brief = write_daily.editorial_brief(payload, write_daily.market_moves(payload), PACKET_OK)
        self.assertEqual(brief['overnight_selection']['required_codes'],
                         ['asia-hsi', 'fut-nq'])
        self.assertIn('Hang Seng', brief['overnight_selection']['picture'])
        self.assertIn('Nasdaq 100', brief['overnight_selection']['picture'])


class OvernightRenderTests(unittest.TestCase):
    def payload(self):
        return base_payload([
            row('fut-es', 'S&P 500', -0.35),
            row('fut-nq', 'Nasdaq 100', -0.73),
            row('fut-ym', 'Dow Jones', -0.11),
            row('asia-hsi', 'Hang Seng', -1.18, time='08:25', age_min=15),
        ])

    def test_required_movers_render_once_with_their_measurements(self):
        text = decode(self.payload(), (
            'Ο Hang Seng {market:asia-hsi} υποχώρησε, ενώ τα συμβόλαια του '
            'Nasdaq 100 {market:fut-nq} υποχωρούσαν.'))
        rendered = text['overnight']
        self.assertEqual(rendered.count('Hang Seng'), 1)
        self.assertEqual(rendered.count('Nasdaq 100'), 1)
        self.assertIn('−1,18%', rendered)
        self.assertIn('−0,73%', rendered)
        self.assertNotIn('Χωρίς', rendered)

    def test_missing_required_mover_is_rejected_for_overnight_correction(self):
        with self.assertRaisesRegex(ValueError, r'overnight.*Nasdaq 100'):
            decode(self.payload(), 'Ο Hang Seng {market:asia-hsi} υποχώρησε.')

    def test_duplicate_required_mover_is_rejected(self):
        with self.assertRaisesRegex(ValueError, r'overnight.*Nasdaq 100.*once'):
            decode(self.payload(), '{market:asia-hsi}\n{market:fut-nq}\n{market:fut-nq}')

    def test_quiet_day_requires_actual_measured_picture(self):
        quiet = base_payload([
            row('fut-es', 'S&P 500', -0.13),
            row('fut-nq', 'Nasdaq 100', -0.34),
            row('fut-ym', 'Dow Jones', 0.08),
        ])
        with self.assertRaisesRegex(ValueError, 'overnight.*measured overnight picture'):
            decode(quiet, '')
        with self.assertRaisesRegex(ValueError, 'absence wording'):
            decode(quiet, 'Χωρίς σημαντικές νυχτερινές κινήσεις.')
        text = decode(quiet, 'Τα συμβόλαια του S&P 500 {market:fut-es} υποχωρούσαν '
                              'και τα συμβόλαια του Nasdaq 100 {market:fut-nq} υποχωρούσαν.')
        self.assertIn('−0,13%', text['overnight'])
        self.assertIn('−0,34%', text['overnight'])

    def test_missing_observations_never_infer_a_quiet_session(self):
        empty = base_payload([])
        text = decode(empty, '')
        self.assertEqual(text['overnight'], '')
        with self.assertRaisesRegex(ValueError, 'absence wording'):
            decode(empty, 'Χωρίς σημαντικές νυχτερινές κινήσεις.')
        with self.assertRaisesRegex(ValueError, 'do not infer a quiet session'):
            decode(empty, 'Η νύχτα κύλησε ήρεμα.')

    def test_retired_phrase_and_variants_are_rejected_everywhere(self):
        variants = ('Χωρίς σημαντικές νυχτερινές κινήσεις.',
                    'Χωρίς αξιοσημείωτες νυχτερινές κινήσεις.',
                    'Χωρίς κινήσεις.',
                    'Δεν σημειώθηκαν σημαντικές νυχτερινές κινήσεις.',
                    'Καμία σημαντική νυχτερινή κίνηση.',
                    'No significant overnight moves.')
        for phrase in variants:
            with self.subTest(phrase=phrase):
                self.assertTrue(overnight.night_absence_phrase(phrase))
                with self.assertRaisesRegex(ValueError, 'absence wording'):
                    write_daily.qualitative(phrase, 'overnight')
                self.assertTrue(check_pdf.forbidden(phrase))
        self.assertNotIn('Χωρίς σημαντικές νυχτερινές κινήσεις', write_daily.RULES)
        self.assertNotIn('Χωρίς σημαντικές νυχτερινές κινήσεις', write_daily.PROMPT)

    def test_selection_does_not_change_p9_cause_gates_or_auto_cite(self):
        payload = self.payload()
        conditions = [c['label'] for c in write_daily.cause_conditions(payload)]
        # The required movers are below the separate P9 thresholds (futures 1%, Asia 2%).
        self.assertFalse(any('futures' in label or 'Ασία' in label for label in conditions))
        audit = {}
        write_daily.decode_prose(prose('{market:fut-nq}\n{market:asia-hsi}'),
                                 write_daily.market_moves(payload), '', payload,
                                 packet={'items': [{'id': 'bbg-1', 'feed': 'Bloomberg Markets',
                                                    'athens': '28/12 07:00',
                                                    'title': 'Stocks lower'}],
                                         'feeds': [{'name': 'Bloomberg Markets', 'status': 'ok'}]},
                                 audit=audit)
        self.assertEqual(audit.get('conditions'), conditions)
        self.assertNotIn('cited_from_covering', audit)

    def test_sol_writer_configuration_is_unchanged(self):
        self.assertEqual((write_daily.MODEL, write_daily.PROVIDER, write_daily.EFFORT),
                         ('gpt-6.2-sol', 'openai-codex', 'high'))


class ArchivedOvernightTests(unittest.TestCase):
    def build(self, day):
        root = ARCHIVES[day]
        if not root.is_dir() or not (root / f'market-evidence-2026-12-{day}.json').is_file():
            self.skipTest(f'archived {day}/12 inputs unavailable in this tree')
        date = f'2026-12-{day}'
        evidence = json.loads((root / f'market-evidence-{date}.json').read_text(encoding='utf-8'))
        inputs_path = root / 'inputs.json'
        inputs = json.loads(inputs_path.read_text(encoding='utf-8')) if inputs_path.is_file() else {}
        payload = make_daily.build_payload(evidence, inputs)
        return payload, write_daily.overnight_selection(payload)

    def test_archived_14_21_22_23_28_selection(self):
        expectations = {
            '14': ['asia-nikkei', 'asia-kospi'],
            '21': ['asia-kospi', 'asia-nikkei', 'fut-nq'],
            '22': ['asia-kospi', 'fut-nq'],
            '23': [],
            '28': ['asia-hsi', 'fut-nq'],
        }
        for day, required in expectations.items():
            with self.subTest(day=day):
                payload, selection = self.build(day)
                self.assertEqual(selection['required_codes'], required)
                self.assertEqual([m['code'] for m in payload['overnight_movers']], required)
                self.assertEqual(selection['observed_codes'],
                                 [r['code'] for r in payload['overnight']])
        _, day28 = self.build('28')
        self.assertIn('Hang Seng', day28['picture'])
        self.assertIn('Nasdaq 100', day28['picture'])
        _, day23 = self.build('23')
        self.assertEqual(day23['required'], [])
        self.assertIn('0,13%', day23['picture'])
        self.assertIn('0,34%', day23['picture'])

    def test_legacy_frozen_payload_reads_closed_asia_from_index_rows(self):
        root = ARCHIVES['22']
        path = root / 'daily-2026-12-22.json'
        if not path.is_file():
            self.skipTest('archived 22/12 payload unavailable in this tree')
        payload = json.loads(path.read_text(encoding='utf-8'))
        selection = write_daily.overnight_selection(payload)
        self.assertEqual(selection['required_codes'], ['asia-kospi', 'fut-nq'])

    def test_archived_23_old_phrase_fails_and_measured_draft_renders(self):
        payload, selection = self.build('23')
        with self.assertRaisesRegex(ValueError, 'absence wording'):
            decode(payload, 'Χωρίς σημαντικές νυχτερινές κινήσεις.')
        markers = '\n'.join(f'{{market:{row["code"]}}}' for row in selection['observed'])
        # Full daily payload has other sections; gate-level check is enough here.
        rendered = write_daily.overnight_moves(payload)
        self.assertTrue(all(m in rendered for m in markers.splitlines()))
        self.assertNotIn('Χωρίς', selection['picture'])


if __name__ == '__main__':
    unittest.main()
