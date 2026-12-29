"""Exercise the whole review path without network or message dispatch."""
import hashlib
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import daily_rehearsal as rehearsal
import write_daily
from daily_dispatch import ReleaseBlocked, delivery_message
from daily_attempt import Progress
from daily_deadline import Budget, DeadlineReached
from test_daily_calendar import packet, pce, select_sessions, day
import test_daily_market as fixtures


class DailyRehearsal(unittest.TestCase):
    def case(self, issue='2026-11-25', *, damage=False, event=True, scheduled=None):
        # Reuse the offline provider fixtures, then exercise actual validators/rendering.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market_case = fixtures.DailyMarketTests()
            session = '2026-11-24'
            source_issue = fixtures.ISSUE
            payload, market = market_case.candidate()
            covered = select_sessions(day(issue)).completed['XNYS'].day.isoformat()
            if covered != session:
                self.assertEqual(issue, '2026-11-27')
                with self.assertRaisesRegex(ValueError, 'regional sessions differ'):
                    rehearsal.common_session(day(issue))
                return
            dated = root / source_issue
            dated.mkdir()
            p = dated / f'daily-{source_issue}.json'
            p.write_text(json.dumps(payload), encoding='utf-8')
            market['payload_sha256'] = hashlib.sha256(p.read_bytes()).hexdigest()
            if damage:
                payload['index_rows'][1][1] = '1.000,00'
                p.write_text(json.dumps(payload), encoding='utf-8')
            m = dated / f'market-evidence-{source_issue}.json'
            m.write_text(json.dumps(market), encoding='utf-8')
            research = packet(source_issue)
            if event:
                research.update(lead='pce', events=[pce()])
            cal = dated / 'reviewed-calendar.json'
            cal.write_text(json.dumps(research), encoding='utf-8')
            out = root / 'rehearsal' / source_issue
            response = dict(headline='{market:us-spx} — μεικτή εικόνα στη Wall Street',
                            reading='Οι δείκτες δεν κινήθηκαν μαζί.\n{news:none}', us_head='Η εικόνα στις ΗΠΑ',
                            us_paras=['Οι κλάδοι κινήθηκαν μεικτά, με τον Nasdaq {market:us-nasdaq} χαμηλότερα.',
                                      'Ο Dow {market:us-dow} ενισχύθηκε.'],
                            eu_head='Η εικόνα στην Ευρώπη', eu_para='Ο DAX {market:eu-dax} κινήθηκε ανοδικά.',
                            comm_head='Η εικόνα στα εμπορεύματα', comm_para='Το πετρέλαιο κινήθηκε ανοδικά.',
                            overnight='\n'.join(
                                f'{{market:{row["code"]}}}'
                                for row in (write_daily.overnight_selection(payload)['required']
                                            or write_daily.overnight_selection(payload)['observed'])))
            def pick(c):
                return (c['declaration'] if write_daily.mentions(c['declaration'], c['names'])
                        else c['names'][0])
            safe = [pick(c) for c in write_daily.cause_conditions(payload)]
            if safe:
                tail = ' και ο κλάδος τεχνολογίας' if any('nvidia' in s.lower() for s in safe) else ''
                response['reading'] += ('\nΟι κινήσεις ελέγχθηκαν: ' + ', '.join(dict.fromkeys(safe))
                                        + tail + ' {news:none}')
            clock = [100.0]
            now = datetime.fromisoformat(issue + 'T08:40:00+02:00')
            # Keep a five-minute admission budget here: these tests exercise the
            # tight-deadline behaviour, not the wider publication window.
            budget = Budget(now + timedelta(minutes=5), clock[0] + 300,
                            now=lambda: now + timedelta(seconds=clock[0] - 100),
                            monotonic=lambda: clock[0])
            progress = Progress(root, budget) if scheduled else None
            if scheduled == 'slow_pdf':
                assert progress is not None
                with (patch.object(write_daily, 'call_astra', return_value=json.dumps(response)),
                      patch.object(write_daily.subprocess, 'run', side_effect=subprocess.TimeoutExpired('render', 1)) as render,
                      self.assertRaises(subprocess.TimeoutExpired)):
                    rehearsal.run(p, m, cal, out, progress=progress)
                self.assertEqual(progress.stage, 'pdf_render')
                self.assertEqual(render.call_args.kwargs['timeout'], 295)
                self.assertFalse((out / 'release-receipt.json').exists())
                return
            if scheduled == 'slow_editor':
                assert progress is not None

                def return_bad_draft(prompt, *, timeout):
                    clock[0] += 270
                    return '{}'

                with (patch.object(write_daily, 'call_astra', side_effect=return_bad_draft) as editor,
                      self.assertRaises(DeadlineReached)):
                    rehearsal.run(p, m, cal, out, progress=progress)
                self.assertEqual(progress.stage, 'editor_correction')
                editor.assert_called_once()
                self.assertFalse((out / 'release-receipt.json').exists())
                return
            with patch.object(write_daily, 'call_astra', return_value=json.dumps(response)) as editor:
                if damage:
                    with self.assertRaisesRegex(ValueError, 'hash'):
                        rehearsal.run(p, m, cal, out)
                    editor.assert_not_called()
                    self.assertFalse(out.exists())
                    return
                receipt = rehearsal.run(p, m, cal, out, progress=progress)
                if progress:
                    self.assertEqual(editor.call_args.kwargs['timeout'], 280)
                    self.assertEqual(progress.stage, 'rehearsal_seal')
            self.assertEqual(json.loads(receipt.read_text())['status'], 'rehearsal')
            self.assertEqual(json.loads(p.read_text()), payload)
            if event:
                material = json.loads((out / p.name).read_text())
                rows = material['calendar_rows']
                self.assertTrue(any('Personal Income and Outlays' in row[2] for row in rows))
                self.assertTrue(any(row[0] == '15:30' for row in rows))
                self.assertEqual(material['calendar_source'], 'BEA')
            with self.assertRaisesRegex(ReleaseBlocked, 'not a verified live release'):
                delivery_message(out, fixtures.CUTOFF)

    def test_normal_day_review_through_real_pdf_gate_and_sealed_rehearsal(self):
        self.case()

    def test_mixed_thanksgiving_sessions_never_pass_as_a_common_close(self):
        self.case(issue='2026-11-27')

    def test_tampered_required_market_data_holds_before_editor_or_render(self):
        self.case(damage=True)

    def test_scheduled_budget_reaches_real_pdf_checks_but_seals_only_a_rehearsal(self):
        self.case(scheduled='pass')

    def test_slow_scheduled_renderer_does_not_seal(self):
        self.case(scheduled='slow_pdf')

    def test_scheduled_editor_does_not_attempt_a_correction_with_only_30_seconds_left(self):
        self.case(scheduled='slow_editor')
