"""CNBC previous-close fallback: bound to the session by the quote's own timestamp."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daily_data_pull as pull  # noqa: E402

ATHENS = ZoneInfo('Europe/Athens')
AT = datetime(2026, 12, 16, 9, 30, tzinfo=ATHENS)


class FakeResponse:
    def __init__(self, rows):
        self._rows = rows

    def raise_for_status(self):
        return None

    def json(self):
        return {'FormattedQuoteResult': {'FormattedQuote': self._rows}}


def row(**kw):
    base = {'symbol': '.FCHI', 'code': 0, 'name': 'CAC 40 Index', 'source': 'Exchange',
            'last': '8,067.15', 'last_time': '2026-12-16T10:08:30.000+0100',
            'previous_day_closing': '8,124.02'}
    base.update(kw)
    return base


class BoundFallback(unittest.TestCase):
    def fill(self, rows, symbol='^FCHI', missing=('2026-12-15',), dates=('2026-12-14', '2026-12-15'),
             at=AT):
        quotes = {r['symbol']: r for r in rows}
        with mock.patch('time.sleep'), mock.patch.object(pull, '_cnbc_quotes', return_value=quotes):
            return pull.cnbc_previous_close(symbol, list(missing), list(dates), at)

    def test_collection_day_quote_fills_the_previous_session_close(self):
        out = self.fill([row()])
        self.assertEqual(out['2026-12-15'], {
            'close': 8124.02, 'provider': 'CNBC', 'symbol': '.FCHI',
            'field': 'previous_day_closing', 'quote_time': '2026-12-16T10:08:30.000+0100'})

    def test_quote_dated_on_the_missing_session_uses_last(self):
        out = self.fill([row(last_time='2026-12-15T17:35:00.000+0100', last='8,124.02')])
        self.assertEqual(out['2026-12-15']['field'], 'last')
        self.assertEqual(out['2026-12-15']['close'], 8124.02)

    def test_previous_close_still_covers_yesterday_when_today_already_closed(self):
        out = self.fill([row(**{'symbol': '.N225', 'name': 'Nikkei 225 Index',
                                'last_time': '2026-12-16T15:45:03.000+0900',
                                'previous_day_closing': '58,198.21'})],
                        symbol='^N225', dates=('2026-12-15', '2026-12-16'))
        self.assertEqual(out['2026-12-15']['field'], 'previous_day_closing')
        self.assertEqual(out['2026-12-15']['close'], 58198.21)

    def test_previous_close_only_covers_the_latest_expected_session(self):
        out = self.fill([row()], missing=('2026-12-12', '2026-12-15'))
        self.assertEqual(set(out), {'2026-12-15'})

    def test_code_one_or_wrong_instrument_is_rejected(self):
        self.assertEqual(self.fill([row(code=1)]), {})
        self.assertEqual(self.fill([row(name='Euro STOXX 50 Index')]), {})
        self.assertEqual(self.fill([row(source='CNBC Quote Cache')]), {})
        self.assertEqual(self.fill([row(**{'last_time': 'garbage'})]), {})

    def test_unbound_date_is_rejected(self):
        out = self.fill([row(last_time='2026-12-14T17:35:00.000+0100')])
        self.assertEqual(out, {})

    def test_symbol_must_be_a_cash_index(self):
        self.assertEqual(self.fill([row(symbol='.GSPC')], symbol='NVDA'), {})
        self.assertEqual(self.fill([row(symbol='.GSPC')], symbol='EURUSD=X'), {})


if __name__ == '__main__':
    unittest.main()
