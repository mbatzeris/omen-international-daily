"""Dated market observations; no fixture or fallback prices in the feed adapter.

Runtime: yfinance 1.8+ and pandas-market-calendars 5.6.1 (with dependencies).
Calendars declare the expected dates independently of the feed. They are not
proof of a print. In particular FX uses the FOREX session-date convention; a
provider holiday/no-print is a hold, not permission to skip to an older bar.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from math import isfinite
import re
from zoneinfo import ZoneInfo

ATHENS = ZoneInfo('Europe/Athens')
NEW_YORK = ZoneInfo('America/New_York')
JPY_ALIASES = frozenset({'JPY=X', 'USDJPY=X'})
JPY_NY_CUT = 'ny_1600'
US_FUTURES = {'ES': 'S&P 500', 'NQ': 'Nasdaq 100', 'YM': 'Dow Jones'}
# Yahoo .NYM BZ is NYMEX Last Day Financial Brent, not ICE Brent.
# The NYMEX energy calendar supplies session dates; the CME notice supplies
# the separate no-settlement override. BZ is not used for live watch timing.
FUTURE_CAL = {'BZ': 'CMEGlobex_CL', 'CL': 'CMEGlobex_CL', 'GC': 'CMEGlobex_GC',
              'SI': 'CMEGlobex_SI', **{k: 'CME Globex Equity' for k in US_FUTURES}}
SUFFIX = dict(BZ='NYM', CL='NYM', GC='CMX', SI='CMX', ES='CME', NQ='CME', YM='CBT')
MONTH_CODES = 'FGHJKMNQUVXZ'
MAX_QUOTE_AGE = timedelta(minutes=30)
# Globex can trade even without a normal daily settlement reference. Keep the
# market hours for live quotes, and exclude only verified no-settlement dates.
# CME Group: Thanksgiving Day Holiday 11/26/2026 Settlement Times.
_CME_NO_SETTLEMENT = {'2026-11-26'}
_CME_CALENDARS = set(FUTURE_CAL.values())


def no_daily_reference(calendar, day):
    return calendar in _CME_CALENDARS and day in _CME_NO_SETTLEMENT


class MarketDataError(ValueError):
    """A candidate must not be written from these observations."""


def iso_day(text):
    if not isinstance(text, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', text):
        raise MarketDataError(f'expected YYYY-MM-DD: {text!r}')
    return date.fromisoformat(text)


def timestamp(value):
    if isinstance(value, int) and not isinstance(value, bool):
        value = datetime.fromtimestamp(value, timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise MarketDataError('missing timezone-aware provider timestamp')
    return value.astimezone(timezone.utc)


def jpy_ny_window(session):
    """USD/JPY report cut: the bar ending at 16:00 New York on the session date.

    DST transitions are resolved by ZoneInfo for the exact session date.
    """
    end = datetime.combine(iso_day(session), time(16, 0), NEW_YORK).astimezone(timezone.utc)
    return end - timedelta(hours=1), end


def price(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
        raise MarketDataError(f'missing or invalid price: {value!r}')
    return float(value)


def _month_days(year, month):
    import calendar as _calendar
    return [date(year, month, day) for day in range(1, _calendar.monthrange(year, month)[1] + 1)]


def _business_days_before(day, count):
    current = day
    seen = 0
    while seen < count:
        current -= timedelta(days=1)
        if current.weekday() < 5:
            seen += 1
    return current


def contract_expiry(root, year, month):
    """Last-trade date by contract rule (delivery month -> date)."""
    if root in US_FUTURES:
        import calendar as _calendar
        weeks = _calendar.monthcalendar(year, month)
        fridays = [week[4] for week in weeks if week[4]]
        return date(year, month, fridays[2])
    prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
    if root == 'BZ':
        days = [d for d in _month_days(prev_year, prev_month) if d.weekday() < 5]
        return days[-1]
    if root == 'CL':
        return _business_days_before(date(prev_year, prev_month, 25), 3)
    if root in ('GC', 'SI'):
        days = [d for d in _month_days(year, month) if d.weekday() < 5]
        return days[-3]
    raise MarketDataError(f'{root}: no expiry rule')


def auto_contract(root, as_of):
    """Pick the first contract whose last trade is beyond the roll point."""
    roll_days = 8 if root in US_FUTURES else 0
    active = {'GC': (2, 4, 6, 8, 10, 12), 'SI': (3, 5, 7, 9, 12)}.get(root)
    year, month = as_of.year, as_of.month
    for _ in range(30):
        eligible = (month in (3, 6, 9, 12)) if root in US_FUTURES else (
            active is None or month in active)
        if eligible:
            last = contract_expiry(root, year, month)
            if (last - as_of).days >= max(roll_days, 1):
                return {'symbol': f'{root}{MONTH_CODES[month - 1]}{year % 100:02d}.{SUFFIX[root]}',
                        'maturity': f'{year}-{month:02d}', 'last_trade': str(last)}
        month += 1
        if month > 12:
            year, month = year + 1, 1
    raise MarketDataError(f'{root}: no future contract found after {as_of}')


def resolve_contract(root, configured, as_of):
    """Configured contract if still valid, otherwise the automatic next contract.

    A missing configuration is still an error: auto-roll only replaces a named
    contract that has reached its expiry or roll date.
    """
    if not isinstance(configured, dict) or not configured.get('symbol'):
        return contract_spec(root, configured, as_of)
    try:
        return contract_spec(root, configured, as_of)
    except MarketDataError as exc:
        if 'expired on/before' in str(exc) or 'roll date reached' in str(exc):
            return auto_contract(root, as_of)
        raise


def contract_spec(root, cfg, as_of):
    """Validate a runner-selected Yahoo symbol; no alias resolution or auto-roll."""
    if not isinstance(cfg, dict) or not isinstance(cfg.get('symbol'), str):
        raise MarketDataError(f'{root}: missing dated contract configuration')
    symbol = cfg['symbol']
    m = re.fullmatch(rf'{root}([{MONTH_CODES}])([0-9]{{2}})\.{SUFFIX[root]}', symbol)
    if m is None:
        raise MarketDataError(f'{root}: expected named {root} month/year contract, got {symbol!r}')
    last_trade = iso_day(cfg.get('last_trade'))
    maturity = date(2000 + int(m[2]), MONTH_CODES.index(m[1]) + 1, 1)
    # On the last trading date this adapter does not know the exact expiry time.
    earliest = maturity - timedelta(days=70 if root == 'BZ' else 32 if root == 'CL' else 0)
    if not earliest <= last_trade <= maturity.replace(day=28) + timedelta(days=3) or last_trade <= as_of:
        raise MarketDataError(f'{symbol}: expired on/before {as_of} or inconsistent last-trade date')
    if root in US_FUTURES and (last_trade - as_of).days < 8:
        raise MarketDataError(f'{symbol}: roll date reached (8 days before {last_trade}); '
                              'configure the next quarterly contract')
    return {'symbol': symbol, 'maturity': maturity.strftime('%Y-%m'), 'last_trade': str(last_trade)}


@lru_cache(maxsize=256)
def schedule(calendar, start, end):
    try:
        import pandas_market_calendars as pmc
    except ImportError as exc:
        raise MarketDataError('install pandas-market-calendars==5.6.1 in the data runtime') from exc
    cal = pmc.get_calendar(calendar)
    # KRX no longer has a lunch recess; the underlying XKRX calendar retains
    # historical break columns. Cash pair/date checks depend only on the close.
    columns = ['market_open', 'market_close'] if calendar == 'XKRX' else None
    frame = cal.schedule(start, end, market_times=columns)
    return {str(idx.date()): {col: ts.to_pydatetime() for col, ts in row.items() if ts == ts}
            for idx, row in frame.iterrows()}


def calendar_version():
    import pandas_market_calendars as pmc
    return pmc.__version__


def session_dates(calendar, day):
    sessions = schedule(calendar, iso_day(day) - timedelta(days=21), day)
    if day not in sessions or len(sessions) < 2:
        raise MarketDataError(f'{calendar}: no scheduled session or predecessor for {day}')
    return sessions[day], sorted(sessions)[-2]


def year_end(calendar, day):
    end = date(iso_day(day).year - 1, 12, 31)
    sessions = schedule(calendar, end - timedelta(days=21), end)
    if not sessions:
        raise MarketDataError(f'{calendar}: no prior year-end session for {day}')
    return max(sessions)


def exact(series, day):
    matches = [v for d, v in series if d == day]
    if len(matches) != 1:
        raise MarketDataError(f'need exactly one bar on {day}, got {len(matches)}')
    return price(matches[0])


def pair(symbol, calendar, bars, day, cutoff, lows=(), baseline_day=None):
    try:
        hours, prior = session_dates(calendar, day)
        if cutoff < hours['market_close']:
            raise MarketDataError(f'{day} is not closed (scheduled {hours["market_close"].isoformat()})')
        cur = exact(bars, day)
        result = {'symbol': symbol, 'source': yahoo_source(symbol), 'calendar': calendar,
                  'date': day, 'prev_date': prior, 'close': cur, 'prev': exact(bars, prior)}
        if baseline_day:
            result.update(baseline_date=baseline_day, baseline_close=exact(bars, baseline_day))
        try:
            low = exact(lows, day)
            if low <= cur:
                result['low'] = low
        except MarketDataError:
            pass
        return result
    except MarketDataError as exc:
        raise MarketDataError(f'{symbol}: {exc}') from exc


def yahoo_source(symbol):
    from urllib.parse import quote
    return f'https://finance.yahoo.com/quote/{quote(symbol, safe="")}/history/'


def yahoo_daily(symbol, start, end):
    import yfinance as yf
    t = yf.Ticker(symbol)
    frame = t.history(start=start, end=end, interval='1d', auto_adjust=False, repair=False,
                      actions=False, timeout=8)
    if frame.empty or t.history_metadata.get('symbol') != symbol:
        return [], []
    if re.fullmatch(r'[A-Z]+[FGHJKMNQUVXZ][0-9]{2}\.[A-Z]+', symbol):
        if t.history_metadata.get('instrumentType') != 'FUTURE':
            return [], []
    # Datetimes are exchange-local as returned by this adapter, not Athens or UTC.
    def column(name):
        return [(str(i.date()), float(v)) for i, v in frame[name].items() if isfinite(v)] if name in frame else []
    return column('Close'), column('Low')


def closes(tickers, start, end):
    def fetch(symbol):
        try:
            return symbol, *yahoo_daily(symbol, start, end)
        except Exception:
            # Required callers report a named, dated missing print; optional ones omit it.
            return symbol, [], []
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(fetch, tickers))
    return {s: bars for s, bars, _ in rows}, {s: lows for s, _, lows in rows}


def yahoo_quote(symbol):
    import yfinance as yf
    t = yf.Ticker(symbol)
    frame = t.history(period='1d', interval='5m', auto_adjust=False, repair=False, timeout=8)
    m = t.history_metadata
    if frame.empty or m.get('symbol') != symbol:
        raise MarketDataError(f'{symbol}: missing/mismatched intraday feed')
    return {'symbol': m.get('symbol'), 'type': m.get('instrumentType'),
            'time': timestamp(m.get('regularMarketTime')).isoformat(),
            'value': price(m.get('regularMarketPrice'))}


def trading(hours, t):
    return (hours['market_open'] <= t < hours['market_close'] and
            not (hours.get('break_start', t) <= t < hours.get('break_end', t)))


def snapshot(symbol, calendar, issue, cutoff, quote, bars, *, future=False):
    """Use provider quote time, never a synthetic timestamp or daily bar as a live quote."""
    seen = timestamp(quote['time'])
    value = price(quote['value'])
    if (quote['symbol'] != symbol or quote['type'] != ('FUTURE' if future else 'INDEX') or
            seen > cutoff or str(seen.astimezone(ATHENS).date()) != issue):
        raise MarketDataError(f'{symbol}: quote identity/time is not valid for issue {issue}')
    hours, prior = session_dates(calendar, issue)
    if future and no_daily_reference(calendar, prior):
        _, prior = session_dates(calendar, prior)
    # HKEX closing auction may run up to 10 minutes after continuous trading.
    closed = hours['market_close'] + (timedelta(minutes=10) if symbol == '^HSI' else timedelta())
    if not future and cutoff >= closed and seen >= hours['market_close']:
        final = exact(bars, issue)
        if abs(value - final) > 0.011:
            raise MarketDataError(f'{symbol}: timed close differs from final daily close')
        status, value = 'closed', final
    elif cutoff - seen <= MAX_QUOTE_AGE and trading(hours, seen) and trading(hours, cutoff):
        status = 'live'
    else:
        raise MarketDataError(f'{symbol}: no fresh in-session quote or timestamped close')
    return {'symbol': symbol, 'calendar': calendar, 'date': issue, 'prev_date': prior,
            'prev': exact(bars, prior), 'value': value, 'status': status,
            'quote': quote, 'source': yahoo_source(symbol)}
