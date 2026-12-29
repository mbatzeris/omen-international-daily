"""A4 regressions: fresh post-holiday leads, dated prices, Asia close vs intraday."""
from __future__ import annotations

import copy
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path

import pymupdf

import build_omen_daily
import check_pdf
import daily_freshness as freshness
import daily_market as market
import make_daily as daily
import write_daily

ROOT = Path(__file__).resolve().parent.parent
# Recorded/private inputs are ignored by git. Tests read them from the archive
# env var (or the ignored local work/ archive) and skip when they are absent.
ARCHIVE = Path(os.environ.get(
    'OMEN_A4_ARCHIVE_DIR', str(ROOT / 'work' / 'archives' / 'a4-dec28')))


def load_archive():
    """Read the real archived 28/12/2026 V2 inputs from a private path."""
    evidence = json.loads((ARCHIVE / 'market-evidence-2026-12-28.json').read_text(encoding='utf-8'))
    payload = json.loads((ARCHIVE / 'daily-2026-12-28.json').read_text(encoding='utf-8'))
    inputs = json.loads((ARCHIVE / 'inputs.json').read_text(encoding='utf-8'))
    packet = json.loads((ARCHIVE / 'news.json').read_text(encoding='utf-8'))
    response = json.loads((ARCHIVE / 'editor-response.txt').read_text(encoding='utf-8'))
    return evidence, payload, inputs, packet, response


def corrected_dec28_response(response: dict, payload: dict) -> dict:
    """Recorded editorial corrections only: A3 overnight + A4 fresh lead/reading."""
    corrected = copy.deepcopy(response)
    corrected['headline'] = (
        'Τα futures Nasdaq 100 {market:fut-nq} και ο Hang Seng '
        '{market:asia-hsi} υποχωρούν')
    corrected['overnight'] = (
        'Ο Hang Seng {market:asia-hsi} υποχώρησε, ενώ τα συμβόλαια του '
        'Nasdaq 100 {market:fut-nq} υποχωρούσαν.')
    corrected['reading'] = (
        'Στη σημερινή συνεδρίαση, ο Hang Seng {market:asia-hsi} και τα futures του '
        'Nasdaq 100 {market:fut-nq} υποχωρούν με τιμές σε εξέλιξη, όχι κλείσιμο.\n'
        'Στα τελευταία ευρωπαϊκά κλεισίματα, ο Euro STOXX 50 {market:eu-stoxx} και ο '
        'DAX {market:eu-dax} είχαν κέρδη με ευρύτερη βάση στους κλάδους και ο CAC 40 '
        '{market:eu-cac} και ο FTSE 100 {market:eu-ftse} σημείωσαν μικρότερες μεταβολές.\n'
        'Η άνοδος του Euro STOXX 50 είχε ευρύτερη βάση στους κλάδους {news:none}.\n'
        'Με κενό το οικονομικό ημερολόγιο, η προσοχή στρέφεται στην έναρξη της Wall Street.')
    return corrected


def boundary_payload(issue, report, us_date, eu_date, rows, venue_dates=None):
    return {
        'issue_date': issue, 'report_date': report,
        'cash_dates': {'us': us_date, 'eu': eu_date},
        'index_rows': rows, 'overnight': [], 'asia_items': [],
        'venue_dates': venue_dates or {},
    }


US_EU_ROWS = [
    ['ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 24/12', '', '', ''],
    ['S&P 500', '7.430,93', '+0,71%', '—'],
    ['Nasdaq Composite', '25.187,15', '+0,63%', '—'],
    ['Dow Jones', '50.539,15', '+0,86%', '—'],
    ['ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ', '', '', ''],
    ['Euro STOXX 50 (23/12)', '6.241,50', '+1,11%', '—'],
    ['DAX (23/12)', '26.305,62', '+1,41%', '—'],
    ['CAC 40 (24/12)', '8.382,20', '+0,32%', '—'],
    ['FTSE 100 (24/12)', '10.938,00', '+0,28%', '—'],
]


class ArchivedDec28Tests(unittest.TestCase):
    def setUp(self):
        if not (ARCHIVE / 'market-evidence-2026-12-28.json').is_file():
            self.skipTest('private archived 28/12 inputs unavailable in this tree')
        self.evidence, self.archived, self.inputs, self.packet, self.response = load_archive()
        self.payload = daily.build_payload(self.evidence, self.inputs)

    def test_real_dec28_ranks_same_day_material_ahead_of_stale_closes(self):
        assessment = freshness.assess_payload(self.archived)
        self.assertTrue(assessment['holiday_gap'])
        self.assertEqual(assessment['session_dates'], {'us': '2026-12-24', 'eu': '2026-12-23'})
        self.assertEqual(assessment['fresh_codes'],
                         ['asia-hsi', 'fut-es', 'fut-nq', 'fut-ym'])
        # Every fresh same-day observation ranks ahead of every stale close.
        fresh_flags = [item['fresh'] for item in assessment['ranking']]
        self.assertEqual(fresh_flags, sorted(fresh_flags, reverse=True))
        self.assertEqual(assessment['ranking'][0]['code'], 'asia-hsi')  # -1.18%, 08:25
        self.assertEqual(assessment['ranking'][1]['code'], 'fut-nq')   # -0.73%, 08:30
        for item in assessment['ranking'][:4]:
            self.assertEqual(item['date'], '2026-12-28')
            self.assertIn('Ενδοσυνεδριακά', item['annotation'])
        # Stale regional closes keep their dates and half-day markers.
        stale = {item['code']: item for item in assessment['stale_closes']}
        self.assertEqual(stale['us-spx']['date'], '2026-12-24')
        self.assertIn('μισή συνεδρίαση', stale['us-spx']['annotation'])
        self.assertEqual(stale['eu-dax']['date'], '2026-12-23')
        self.assertEqual(stale['eu-cac']['date'], '2026-12-24')
        self.assertIn('μισή συνεδρίαση', stale['eu-cac']['annotation'])
        self.assertEqual(assessment['half_day_note'],
                         'Μισές συνεδριάσεις: ΗΠΑ 24/12, Γαλλία 24/12, Βρετανία 24/12.')

    def test_real_dec28_rebuild_has_fresh_headline_dated_prices_and_asia_intraday(self):
        payload = self.payload
        daily.validate_market_data(payload, self.evidence)
        self.assertTrue(payload['freshness']['holiday_gap'])
        self.assertIn('Ενδοσυνεδριακά:', payload['headline'])
        self.assertIn('ο Hang Seng', payload['headline'])
        self.assertIn('τα συμβόλαια του Nasdaq 100', payload['headline'])
        self.assertNotIn('το Hang Seng', payload['headline'])
        self.assertNotIn('Μεικτή συνεδρίαση', payload['headline'])
        self.assertIn('ΑΣΙΑ 28/12', payload['kicker'])
        self.assertIn('ΗΠΑ 24/12 · ΕΥΡΩΠΗ 23/12+24/12', payload['kicker'])
        self.assertIn('Ασία: ενδοσυνεδριακά 28/12 (ώρα λήψης 08:25).', payload['data_line'])
        self.assertIn('Μισές συνεδριάσεις: ΗΠΑ 24/12, Γαλλία 24/12, Βρετανία 24/12.',
                      payload['data_line'])
        self.assertIn('ΗΠΑ 24/12', payload['data_line'])
        self.assertIn('Ευρώπη 23/12: Euro STOXX 50/DAX, 24/12: CAC 40/FTSE 100.',
                      payload['data_line'])
        # Regional intraday/live Asia is real coverage, not a fabricated close.
        self.assertEqual(len(payload['asia_items']), 1)
        hsi = payload['asia_items'][0]
        self.assertEqual((hsi['symbol'], hsi['status'], hsi['verified_date']),
                         ('^HSI', 'live', '2026-12-28'))
        self.assertEqual(hsi['athens_time'], '08:25')
        self.assertTrue(hsi['early_session'])
        self.assertIn('ενδοσυνεδριακά', hsi['annotation'].casefold())
        self.assertIn('Hang Seng', payload['asia_para'])
        self.assertIn('08:25 Αθήνας, ενδοσυνεδριακά', payload['asia_para'])
        self.assertNotIn('κλείσιμο', payload['asia_para'])
        self.assertFalse(payload['asia_present'])  # no completed Asian close in archive
        # A3 deterministic selection is present on the same recorded payload.
        self.assertEqual([row['code'] for row in payload['overnight_movers']],
                         ['asia-hsi', 'fut-nq'])
        selection = write_daily.overnight_selection(payload)
        self.assertEqual(selection['required_codes'], ['asia-hsi', 'fut-nq'])
        self.assertIn('Hang Seng', selection['picture'])
        self.assertIn('Nasdaq 100', selection['picture'])

    def test_cover_mixed_eu_dates_and_semantic_gate_reject_bad_cover(self):
        self.assertIn('ΕΥΡΩΠΗ 23/12+24/12', self.payload['kicker'])
        self.assertNotIn('ΕΥΡΩΠΗ 23/12 ·', self.payload['kicker'])
        self.assertEqual(check_pdf.cover_kicker_failures(self.payload), [])
        bad = copy.deepcopy(self.payload)
        bad['kicker'] = bad['kicker'].replace('ΕΥΡΩΠΗ 23/12+24/12', 'ΕΥΡΩΠΗ 23/12')
        self.assertTrue(check_pdf.cover_kicker_failures(bad))
        self.assertIn('24/12', ' '.join(check_pdf.cover_kicker_failures(bad)))
        with self.assertRaisesRegex(ValueError, 'display regional dates'):
            daily.validate_market_data(bad, self.evidence)
        # The PDF semantic gate rejects a rendered misleading cover even when
        # payload and PDF agree with each other.
        corrected = corrected_dec28_response(self.response, self.payload)
        prose, errors, _ = write_daily.validate_editorial(
            corrected, write_daily.market_moves(self.payload), '', self.payload,
            packet=self.packet)
        self.assertEqual(errors, {})
        candidate = write_daily.candidate_payload(bad, prose)
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / 'bad-cover.pdf'
            payload_path = Path(folder) / 'daily-2026-12-28.json'
            payload_path.write_text(json.dumps(candidate, ensure_ascii=False), encoding='utf-8')
            build_omen_daily.build(build_omen_daily.escape_amp(candidate), pdf)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                status = check_pdf.main([str(pdf), '--payload', str(payload_path)])
            self.assertNotEqual(status, 0)
            self.assertIn('cover kicker ΕΥΡΩΠΗ omits venue date(s) 24/12', out.getvalue() + err.getvalue())

    def test_real_dec28_stale_editor_headline_is_rejected_and_fresh_one_passes(self):
        moves = write_daily.market_moves(self.payload)
        stale, errors, _ = write_daily.validate_editorial(
            self.response, moves, '', self.payload, packet=self.packet)
        self.assertIsNone(stale)
        self.assertIn('headline', errors)
        self.assertIn('newest intraday/Asian observation', ' '.join(errors['headline']))
        # Archived A3 retired phrase also fails the integrated gate.
        self.assertIn('overnight', errors)
        self.assertIn('absence', ' '.join(errors['overnight']))

        corrected = corrected_dec28_response(self.response, self.payload)
        prose, errors, _ = write_daily.validate_editorial(
            corrected, moves, '', self.payload, packet=self.packet)
        self.assertEqual(errors, {})
        self.assertIn('(−0,73%)', prose['headline'])
        self.assertIn('(−1,18%)', prose['headline'])
        self.assertIn('Τα futures Nasdaq 100', prose['headline'])
        self.assertEqual(prose['overnight'].count('Hang Seng'), 1)
        self.assertEqual(prose['overnight'].count('Nasdaq 100'), 1)
        self.assertNotIn('Χωρίς', prose['overnight'])

    def test_real_dec28_completed_asia_quote_is_dated_and_stale_quote_is_omitted(self):
        evidence = copy.deepcopy(self.evidence)
        evidence['snapshot_omissions'].pop('^N225', None)
        evidence['snapshots']['^N225'] = {
            'symbol': '^N225', 'calendar': 'JPX', 'date': '2026-12-28',
            'prev_date': '2026-12-25', 'prev': 39500.0, 'value': 40000.0,
            'status': 'closed',
            'quote': {'symbol': '^N225', 'type': 'INDEX',
                      'time': '2026-12-28T06:30:00+00:00', 'value': 40000.0},
            'source': market.yahoo_source('^N225'),
        }
        payload = daily.build_payload(evidence, self.inputs)
        daily.validate_market_data(payload, evidence)
        self.assertEqual([item['symbol'] for item in payload['asia_items']],
                         ['^N225', '^HSI'])
        self.assertTrue(payload['asia_present'])
        self.assertIn('Στην Ασία (κλείσιμο 28/12), ο Nikkei 225', payload['asia_para'])
        self.assertIn('ο Hang Seng', payload['asia_para'])
        self.assertIn('08:25 Αθήνας, ενδοσυνεδριακά', payload['asia_para'])
        self.assertIn('Nikkei 225', [row[0] for row in payload['index_rows']])
        self.assertIn(['ΑΣΙΑ · ΚΛΕΙΣΙΜΟ 28/12', '', '', ''],
                      payload['index_rows'])
        self.assertIn('Ασία: κλείσιμο 28/12 (ώρα λήψης 08:30)', payload['data_line'])
        self.assertIn('Ασία: ενδοσυνεδριακά 28/12 (ώρα λήψης 08:25)', payload['data_line'])

        # A stale quote from 24/12 is never substituted for 28/12.
        stale = copy.deepcopy(evidence)
        stale['snapshots']['^N225']['date'] = '2026-12-24'
        stale['snapshots']['^N225']['quote']['time'] = '2026-12-24T06:30:00+00:00'
        cutoff = market.timestamp(evidence['collected_at'])
        coverage = freshness.asia_coverage(stale['snapshots'], '2026-12-28', cutoff)
        self.assertEqual([item['symbol'] for item in coverage['items']], ['^HSI'])
        self.assertIn('stale snapshot date', coverage['omissions']['^N225'])
        self.assertFalse(any(item['verified_date'] == '2026-12-24'
                             for item in coverage['items']))
        # An aged intraday quote is omitted, not relabelled as a close.
        aged = copy.deepcopy(evidence)
        aged['snapshots']['^HSI']['quote']['time'] = '2026-12-28T05:45:00+00:00'
        aged_cov = freshness.asia_coverage(aged['snapshots'], '2026-12-28', cutoff)
        self.assertNotIn('^HSI', [item['symbol'] for item in aged_cov['items']])
        self.assertIn('stale', aged_cov['omissions']['^HSI'])

    def test_p9_cause_conditions_are_preserved_for_overnight_and_fresh_moves(self):
        conditions = write_daily.cause_conditions(self.payload)
        labels = [item['label'] for item in conditions]
        self.assertTrue(any('Euro STOXX 50' in label for label in labels))
        self.assertTrue(any('δείκτης ≥1%' in label for label in labels))
        raised = copy.deepcopy(self.payload)
        raised['overnight'] = raised['overnight'] + [
            {'code': 'fut-nq', 'label': 'Nasdaq 100', 'pct': -1.25, 'time': '08:30',
             'status': 'live', 'age_min': 10.0},
            {'code': 'asia-hsi', 'label': 'Hang Seng', 'pct': -2.25, 'time': '08:25',
             'status': 'live', 'age_min': 15.0},
        ]
        labels = [item['label'] for item in write_daily.cause_conditions(raised)]
        self.assertTrue(any(label.startswith('futures ≥1%') for label in labels))
        self.assertTrue(any(label.startswith('Ασία ≥2%') for label in labels))
        for condition in write_daily.cause_conditions(raised):
            if condition['label'].startswith(('futures ≥1%', 'Ασία ≥2%')):
                self.assertIn('headline', condition['fields'])
                self.assertIn('reading', condition['fields'])

    def test_real_dec28_integrated_pdf_layout_passes_with_fresh_headline_and_annotations(self):
        corrected = corrected_dec28_response(self.response, self.payload)
        # Only the two editorial conflicts were edited in the recorded response.
        changed = {key for key in corrected if corrected[key] != self.response.get(key)}
        self.assertEqual(changed, {'headline', 'overnight', 'reading'})
        prose, errors, _ = write_daily.validate_editorial(
            corrected, write_daily.market_moves(self.payload), '', self.payload,
            packet=self.packet)
        self.assertEqual(errors, {})
        self.assertIn('Στη σημερινή συνεδρίαση', prose['reading'])
        self.assertIn('με τιμές σε εξέλιξη, όχι κλείσιμο', prose['reading'])
        self.assertIn('Στα τελευταία ευρωπαϊκά κλεισίματα', prose['reading'])
        self.assertNotIn('Η Φρανκφούρτη είχε τα μεγαλύτερα κέρδη', prose['reading'])
        self.assertNotIn('το Hang Seng', prose['headline'])
        self.assertNotIn('το Hang Seng', prose['reading'])
        candidate = write_daily.candidate_payload(self.payload, prose)
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / 'omen-daily-2026-12-28.pdf'
            payload_path = Path(folder) / 'daily-2026-12-28.json'
            payload_path.write_text(json.dumps(candidate, ensure_ascii=False), encoding='utf-8')
            build_omen_daily.build(build_omen_daily.escape_amp(candidate), pdf)
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                status = check_pdf.main([str(pdf), '--payload', str(payload_path)])
            self.assertEqual(status, 0)
            with pymupdf.open(pdf) as doc:
                self.assertIn(len(doc), (3, 4))
                compact = ''.join(''.join(page.get_text().split()) for page in doc)
                spaced = ' '.join(' '.join(page.get_text().split()) for page in doc)
            self.assertIn('ΤαfuturesNasdaq100', compact)
            self.assertNotIn('τοHangSeng', compact)
            self.assertIn('HangSeng', compact)
            self.assertIn('ενδοσυνεδριακά', spaced)
            self.assertIn('Στη σημερινή συνεδρίαση', spaced)
            self.assertIn('Στα τελευταία ευρωπαϊκά κλεισίματα', spaced)
            self.assertIn('όχι κλείσιμο', spaced)
            self.assertNotIn('το Hang Seng', spaced)
            self.assertIn('Μισέςσυνεδριάσεις:ΗΠΑ24/12,Γαλλία24/12,Βρετανία24/12.', compact)
            self.assertIn('ΑΣΙΑ28/12', compact)
            self.assertNotIn('ΟDAX(+1,41%)κέρδισε', compact)
            self.assertNotIn('Χωρίςσημαντικέςνυχτερινέςκινήσεις', compact)
            # A3 required movers appear in the rendered PDF overnight text.
            self.assertIn('ΟHangSeng(−1,18%)υποχώρησε', compact)
            self.assertNotIn('Χωρίς', spaced)


class HolidayBoundaryTests(unittest.TestCase):
    def test_christmas_monday_is_holiday_gap_and_marks_shortened_sessions(self):
        venue_dates = {
            '^STOXX50E': {'date': '2026-12-23', 'prev_date': '2026-12-22'},
            '^GDAXI': {'date': '2026-12-23', 'prev_date': '2026-12-22'},
            '^FCHI': {'date': '2026-12-24', 'prev_date': '2026-12-23'},
            '^FTSE': {'date': '2026-12-24', 'prev_date': '2026-12-23'},
        }
        payload = boundary_payload('2026-12-28', '2026-12-24', '2026-12-24', '2026-12-23',
                                   US_EU_ROWS, venue_dates)
        gap = freshness.holiday_gap(payload)
        self.assertTrue(gap['is_gap'])
        self.assertTrue(gap['regions']['US']['holiday_between'])
        note = freshness.half_day_note(payload)
        self.assertEqual(note, 'Μισές συνεδριάσεις: ΗΠΑ 24/12, Γαλλία 24/12, Βρετανία 24/12.')
        # A stale close headline is rejected while fresh same-day material exists.
        payload['overnight'] = [
            {'code': 'asia-hsi', 'label': 'Hang Seng', 'pct': -1.18, 'time': '08:25',
             'status': 'live', 'age_min': 15.0}]
        with self.assertRaisesRegex(ValueError, 'newest intraday/Asian observation'):
            freshness.check_headline_freshness('{market:eu-dax} — ήρεμη συνεδρίαση', payload)
        freshness.check_headline_freshness(
            'Το Hang Seng {market:asia-hsi} υποχωρεί ενδοσυνεδριακά', payload)

    def test_christmas_day_without_fresh_material_dates_the_stale_lead(self):
        payload = boundary_payload('2026-12-25', '2026-12-24', '2026-12-24', '2026-12-23',
                                   US_EU_ROWS)
        self.assertTrue(freshness.holiday_gap(payload)['is_gap'])
        headline = freshness.fresh_headline(payload)
        self.assertIn('ΗΠΑ 24/12', headline)
        self.assertIn('Ευρώπη 23/12', headline)
        # No fresh material: the gate does not demand an impossible intraday code.
        freshness.check_headline_freshness('{market:us-spx} — μεικτή εικόνα', payload)

    def test_new_year_monday_marks_gallic_british_half_day_and_holiday_gap(self):
        venue_dates = {
            '^FCHI': {'date': '2026-12-31', 'prev_date': '2026-12-30'},
            '^FTSE': {'date': '2026-12-31', 'prev_date': '2026-12-30'},
            '^GDAXI': {'date': '2026-12-30', 'prev_date': '2026-12-29'},
        }
        rows = [
            ['ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ 31/12', '', '', ''],
            ['S&P 500', '7.000,00', '+0,10%', '—'],
            ['ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ', '', '', ''],
            ['Euro STOXX 50 (30/12)', '6.000,00', '+0,20%', '—'],
            ['DAX (30/12)', '25.000,00', '+0,30%', '—'],
            ['CAC 40 (31/12)', '8.000,00', '+0,05%', '—'],
            ['FTSE 100 (31/12)', '10.000,00', '+0,05%', '—'],
        ]
        payload = boundary_payload('2027-01-04', '2026-12-31', '2026-12-31', '2026-12-30',
                                   rows, venue_dates)
        gap = freshness.holiday_gap(payload)
        self.assertTrue(gap['is_gap'])
        self.assertTrue(gap['regions']['US']['holiday_between'])
        note = freshness.half_day_note(payload)
        self.assertIn('Γαλλία 31/12', note)
        self.assertIn('Βρετανία 31/12', note)
        self.assertNotIn('ΗΠΑ 31/12', note)

    def test_synthetic_asia_completed_close_vs_intraday_and_stale_omission(self):
        issue = '2026-12-28'
        cutoff = datetime(2026, 12, 28, 8, 40, tzinfo=market.ATHENS)
        snapshots = {
            '^N225': {
                'symbol': '^N225', 'calendar': 'JPX', 'date': issue,
                'prev_date': '2026-12-25', 'prev': 39500.0, 'value': 40000.0,
                'status': 'closed',
                'quote': {'symbol': '^N225', 'type': 'INDEX',
                          'time': '2026-12-28T06:30:00+00:00', 'value': 40000.0},
                'source': market.yahoo_source('^N225'),
            },
            '^HSI': {
                'symbol': '^HSI', 'calendar': 'XHKG', 'date': issue,
                'prev_date': '2026-12-24', 'prev': 22697.41, 'value': 22430.52,
                'status': 'live',
                'quote': {'symbol': '^HSI', 'type': 'INDEX',
                          'time': '2026-12-28T06:25:12+00:00', 'value': 22430.52},
                'source': market.yahoo_source('^HSI'),
            },
            '^KS11': {
                'symbol': '^KS11', 'calendar': 'XKRX', 'date': issue,
                'prev_date': '2026-12-24', 'prev': 4000.0, 'value': 3990.0,
                'status': 'live',
                'quote': {'symbol': '^KS11', 'type': 'INDEX',
                          'time': '2026-12-28T05:45:00+00:00', 'value': 3990.0},
                'source': market.yahoo_source('^KS11'),
            },
        }
        coverage = freshness.asia_coverage(snapshots, issue, cutoff)
        self.assertEqual([item['symbol'] for item in coverage['items']], ['^N225', '^HSI'])
        closed, live = coverage['closed'][0], coverage['live'][0]
        self.assertEqual((closed['status'], closed['verified_date']),
                         ('closed', '2026-12-28'))
        self.assertEqual((live['status'], live['verified_date'], live['athens_time']),
                         ('live', '2026-12-28', '08:25'))
        self.assertIn('ενδοσυνεδριακά', live['annotation'].casefold())
        self.assertIn('stale', coverage['omissions']['^KS11'])
        para = freshness.asia_paragraph(coverage['items'])
        self.assertIn('κλείσιμο 28/12', para)
        self.assertIn('08:25 Αθήνας, ενδοσυνεδριακά', para)
        # A stale completed quote is omitted, never substituted.
        stale = copy.deepcopy(snapshots)
        stale['^N225']['date'] = '2026-12-24'
        stale['^N225']['quote']['time'] = '2026-12-24T06:30:00+00:00'
        stale_cov = freshness.asia_coverage(stale, issue, cutoff)
        self.assertNotIn('^N225', [item['symbol'] for item in stale_cov['items']])
        self.assertIn('stale snapshot date', stale_cov['omissions']['^N225'])

    def test_normal_monday_is_not_a_holiday_gap_and_keeps_existing_lead(self):
        rows = [
            ['ΗΠΑ · ΚΛΕΙΣΙΜΟ 04/12', '', '', ''],
            ['S&P 500', '7.000,00', '+0,10%', '—'],
            ['ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ 04/12', '', '', ''],
            ['DAX', '25.000,00', '+0,30%', '—'],
        ]
        payload = boundary_payload('2026-12-07', '2026-12-04', '2026-12-04', '2026-12-04',
                                   rows)
        self.assertFalse(freshness.holiday_gap(payload)['is_gap'])
        self.assertIsNone(freshness.fresh_headline(payload))
        self.assertEqual(freshness.half_day_note(payload), '')
        self.assertEqual(freshness.assess_payload(payload)['fresh'], [])
        # Existing normal-day stale headline is untouched when there is no gap.
        freshness.check_headline_freshness('{market:us-spx} — ήρεμη συνεδρίαση', payload)


if __name__ == '__main__':
    unittest.main()
