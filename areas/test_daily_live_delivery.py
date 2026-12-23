"""The scheduled path delivers only a sealed live release; never a bare rehearsal."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import daily_attempt
import daily_dispatch

ATHENS = ZoneInfo('Europe/Athens')
START = datetime(2026, 12, 9, 8, 40, tzinfo=ATHENS)
ISSUE, SESSION = '2026-12-09', '2026-12-08'


def rehearsal(tmp: Path) -> Path:
    attempt = tmp / 'work/edition-attempts' / 'review-fict'
    out = attempt / 'rehearsal' / ISSUE
    out.mkdir(parents=True)
    (out / 'market.json').write_text(json.dumps({'session': SESSION}), encoding='utf-8')
    (out / 'release-receipt.json').write_text(
        json.dumps({'status': 'rehearsal', 'notes': {'snapshot': 'snap-fict'}}), encoding='utf-8')
    return attempt


class SealingTests(unittest.TestCase):
    def test_passed_rehearsal_is_upgraded_and_returns_one_attachment(self):
        with tempfile.TemporaryDirectory() as temp:
            attempt = rehearsal(Path(temp))
            with (patch.object(daily_attempt.dispatch, 'record_release') as record,
                  patch.object(daily_attempt.dispatch, 'delivery_message',
                               return_value='Δοκιμή\nMEDIA:/tmp/fict.pdf')):
                message = daily_attempt.release_after_rehearsal(attempt, date(2026, 12, 9), START)
        self.assertEqual(message.count('MEDIA:'), 1)
        record.assert_called_once()
        args, kwargs = record.call_args
        self.assertEqual(args[1:3], (ISSUE, SESSION))
        self.assertIs(kwargs['live'], True)
        self.assertEqual(kwargs['notes'], {'snapshot': 'snap-fict', 'attempt_id': 'review-fict'})

    def test_refused_sealing_never_returns_an_attachment(self):
        with tempfile.TemporaryDirectory() as temp:
            attempt = rehearsal(Path(temp))
            output = io.StringIO()
            with (patch.object(daily_attempt.dispatch, 'record_release',
                               side_effect=daily_dispatch.ReleaseBlocked('outside the live publication window in Athens')),
                  redirect_stdout(output)):
                message = daily_attempt.release_after_rehearsal(attempt, date(2026, 12, 9), START)
        self.assertIsNone(message)
        self.assertNotIn('MEDIA:', output.getvalue())
        self.assertIn('Δεν σφραγίστηκε για αποστολή', output.getvalue())


class ScheduledOutputTests(unittest.TestCase):
    def _run(self, release_result):
        def worker(command, budget, log):
            attempt = Path(command[-3])
            (attempt / 'attempt-progress.json').write_text(
                json.dumps({'status': 'rehearsal_passed', 'stage': 'rehearsal_validation',
                            'timings_seconds': []}), encoding='utf-8')
            return 0

        output = io.StringIO()
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(daily_attempt, 'ROOT', Path(temp)), \
             patch.object(daily_attempt, 'run_worker', side_effect=worker), \
             patch.object(daily_attempt, 'release_after_rehearsal', return_value=release_result), \
             redirect_stdout(output):
            daily_attempt.scheduled_main(now=lambda: START, monotonic=lambda: 0)
        return output.getvalue()

    def test_success_with_live_seal_prints_exactly_one_attachment(self):
        output = self._run('Διεθνείς Αγορές · 09/12\nMEDIA:/tmp/fict.pdf')
        self.assertEqual(output.count('MEDIA:'), 1)

    def test_success_without_seal_prints_no_attachment(self):
        output = self._run(None)
        self.assertNotIn('MEDIA:', output)
        self.assertIn('δεν σφραγίστηκε για αποστολή', output)


if __name__ == '__main__':
    unittest.main()
