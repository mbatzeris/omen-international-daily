#!/usr/bin/env python3
"""Local market-data utility. yfinance and FRED only; never renders or sends."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, time, timedelta, timezone
import io
import json
from math import isfinite
from pathlib import Path
import re
import tempfile
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import daily_market as market
from make_daily import CASH_CAL, FRED_RATES, RATES_CAL, treasury_url

ROOT = Path(__file__).resolve().parents[1]
TREASURY_COLUMNS = {'3M': '3 Mo', '2Y': '2 Yr', '5Y': '5 Yr', '10Y': '10 Yr', '30Y': '30 Yr'}
FRED = ('BAMLC0A0CM', 'BAMLH0A0HYM2', 'BAMLHE00EHYIOAS')
FRED_HOST = 'https://fred.stlouisfed.org'


def completed(calendar, at):
    day = at.astimezone(market.ATHENS).date()
    sessions = market.schedule(calendar, day - timedelta(days=21), day)
    return sorted(d for d, entry in sessions.items()
                  if entry['market_close'] <= at and not market.no_daily_reference(calendar, d))[-2:]


def holiday_context(at):
    """Today's or the previous weekday's closure, with venue-specific reasons."""
    issue = at.astimezone(market.ATHENS).date()
    prior = issue - timedelta(days=1)
    while prior.weekday() >= 5:
        prior -= timedelta(days=1)
    labels = {}
    for calendar in ('NYSE', RATES_CAL, *sorted(set(market.FUTURE_CAL.values()))):
        candidates = [issue] if issue.weekday() < 5 else []
        candidates.append(prior)
        found = None
        for probe in candidates:
            sessions = market.schedule(calendar, probe, probe)
            if sessions and not market.no_daily_reference(calendar, probe.isoformat()):
                continue
            status = 'no_settlement' if sessions else 'closed'
            found = (probe.isoformat(), status)
            break
        if found is None:
            continue
        day, status = found
        eligible = [value for value in completed(calendar, at) if value < day]
        labels[calendar] = {'date': day, 'status': status,
                            'reference_date': eligible[-1] if eligible else None}
    return labels


def futures(inputs, as_of, *, issue=None):
    quotes, missing = {}, {}
    for root, calendar in market.FUTURE_CAL.items():
        effective = issue if (issue is not None and root in market.US_FUTURES) else as_of
        try:
            cfg = market.resolve_contract(root, inputs.get(root), effective)
            quotes[cfg['symbol']] = calendar
        except ValueError as exc:
            missing[root] = str(exc)
    return quotes, missing


def fx_ny_bars(symbol, dates, at=None):
    """16:00 New York hourly observations and identity for an FX pair."""
    import yfinance as yf
    if symbol not in market.FX_ALIASES:
        raise ValueError(f'unsupported FX symbol: {symbol!r}')
    if not dates:
        return {}, {}
    first, last = market.iso_day(min(dates)), market.iso_day(max(dates))
    ticker = yf.Ticker(symbol)
    bars = ticker.history(start=first.isoformat(),
                          end=str(last + timedelta(days=2)), interval='1h',
                          auto_adjust=False, repair=False, actions=False,
                          timeout=8, raise_errors=True)
    meta = ticker.history_metadata
    if (meta.get('symbol') not in market.FX_ALIASES[symbol]
            or meta.get('instrumentType') != 'CURRENCY'
            or meta.get('dataGranularity') not in {'1h', '60m'}):
        raise ValueError(f'unexpected Yahoo {symbol} hourly identity')
    if bars.empty or getattr(bars.index, 'tz', None) is None:
        raise ValueError(f'Yahoo {symbol} furnished no timezone-aware hourly bars')
    observed = {}
    for day in dates:
        start, end = market.ny_1600_window(day)
        if at is not None and end > market.timestamp(at):
            continue
        matching = bars.loc[bars.index == start]
        if len(matching) != 1:
            continue
        try:
            close = market.price(float(matching['Close'].iloc[0]))
        except (KeyError, TypeError, ValueError):
            continue
        observed[day] = {'close': close,
                         'bar_started_at': start.astimezone(market.ATHENS).isoformat(),
                         'bar_ended_at': end.astimezone(market.ATHENS).isoformat()}
    return observed, meta


def fx_close(symbol, dates, at=None):
    """16:00 New York hourly close for an FX pair on each expected session date.

    Yahoo's daily FX bar aggregates from 00:00 UTC, so its 'close' is the level
    at the START of the UTC day, not the US session close (verified 2026-12-02:
    USD/JPY daily 159.61 vs 160.71 at the 16:00 ET hour, intraday high 160.90).
    The edition reports a session close, so take the one-hour bar starting at
    15:00 New York and ending at 16:00 New York. Equity early-close days do not
    move this cut.
    """
    observed, _ = fx_ny_bars(symbol, dates, at=at)
    return {day: row['close'] for day, row in observed.items()}


def fetch_fx_ny(symbol, dates, record, at=None):
    """Use the verified 16:00 New York hourly instrument directly."""
    try:
        observed, meta = fx_ny_bars(symbol, dates, at=at)
        missing = sorted(set(dates) - observed.keys())
        record.update(observations=observed, missing=missing, fx_cut=market.FX_NY_CUT,
                      vendor_symbol=meta['symbol'], timezone=meta.get('exchangeTimezoneName'))
        if missing:
            record['error'] = (f'exact {symbol} bar ending at 16:00 New York unavailable: '
                               + ', '.join(missing))
        else:
            record['status'] = 'ok'
    except Exception as exc:  # identity/transport failures become a dated hold
        record['error'] = str(exc)[:240]
    return record


def fetch_jpy_ny(dates, record, at=None):
    """Compatibility wrapper for the USD/JPY 16:00 New York cut."""
    return fetch_fx_ny('JPY=X', dates, record, at=at)


CBOE_VIX_CSV = 'https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv'

# Yahoo occasionally leaves a daily bar empty for the covered session (seen
# 2026-12-15 on five cash indices). CNBC's exchange-sourced quote carries the
# previous session close; it is used only for these symbols, only when the
# quote's own timestamp binds the value to the expected session.
CNBC_CASH_FALLBACK = {
    '^GSPC': (('.SPX',), 'S&P 500'),
    '^IXIC': (('.IXIC',), 'NASDAQ COMPOSITE'),
    '^DJI': (('.DJI',), 'DOW JONES'),
    '^GDAXI': (('.GDAXI',), 'DAX'),
    '^FTSE': (('.FTSE',), 'FTSE 100'),
    '^STOXX': (('.STOXX',), 'STOXX EUROPE 600'),
    '^FCHI': (('.FCHI', '.CAC'), 'CAC 40'),
    '^STOXX50E': (('.STOXX50E',), 'STOXX 50'),
    '^HSI': (('.HSI',), 'HANG SENG'),
    '^KS11': (('.KS11',), 'KOSPI'),
    '^N225': (('.N225',), 'NIKKEI 225'),
}
CNBC_QUOTE = ('https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol'
              '?symbols={}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json&events=1')


def _cnbc_number(text):
    try:
        return market.price(float(str(text).replace(',', '').strip()))
    except (TypeError, ValueError):
        return None


def _cnbc_quotes(cnbc_symbols: list[str]) -> dict:
    """One batched plain-urllib call; CNBC's edge answers code 1 to some TLS fingerprints."""
    import urllib.request
    request = urllib.request.Request(CNBC_QUOTE.format('|'.join(cnbc_symbols)), headers={
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 '
                      '(KHTML, like Gecko) Chrome/124 Safari/537.36',
        'Accept': 'application/json'})
    with urllib.request.urlopen(request, timeout=15) as response:
        rows = json.loads(response.read()).get('FormattedQuoteResult', {}).get('FormattedQuote', [])
    if isinstance(rows, dict):
        rows = [rows]
    return {r.get('symbol'): r for r in rows if isinstance(r, dict)}


def cnbc_previous_close(symbol: str, missing: list[str], dates: list[str], at,
                        quotes: dict | None = None):
    """Fill a missing Yahoo session close from CNBC's exchange-sourced quote.

    Two bound cases only:
    * the quote's own timestamp is the missing session -> use `last`;
    * the quote's timestamp is the collection day -> `previous_day_closing`
      is the last completed session before it.
    Anything else is rejected; no price is inferred.
    """
    if at is None or symbol not in CNBC_CASH_FALLBACK:
        return {}
    symbols, token = CNBC_CASH_FALLBACK[symbol]
    if quotes is None:
        import time as _time
        quotes = {}
        for attempt in range(5):
            try:
                quotes = _cnbc_quotes(list(symbols))
            except (OSError, ValueError, KeyError):
                quotes = {}
            if quotes:
                break
            _time.sleep(2.0)
    row = None
    for cnbc_symbol in symbols:
        candidate = quotes.get(cnbc_symbol)
        if (candidate and candidate.get('code') == 0 and candidate.get('source') == 'Exchange'
                and token.lower() in str(candidate.get('name', '')).lower()):
            row = candidate
            break
    if row is None:
        return {}
    try:
        quote_time = datetime.fromisoformat(str(row['last_time']).replace('Z', '+00:00'))
    except (KeyError, ValueError):
        return {}
    if quote_time.utcoffset() is None:
        return {}
    local_day = quote_time.date()
    collection_day = at.astimezone(quote_time.tzinfo).date()
    before = [x for x in dates if x < collection_day.isoformat()]
    previous_session = max(before) if before else None
    calendar = CASH_CAL.get(symbol)
    filled = {}
    for day in missing:
        expected = date.fromisoformat(day)
        if local_day == expected:
            # A quote timestamp on the session date proves the session only
            # after that venue's actual (possibly early) scheduled close.
            if calendar is None:
                continue
            try:
                hours, _ = market.session_dates(calendar, day)
            except market.MarketDataError:
                continue
            close = hours['market_close'] + (timedelta(minutes=10) if symbol == '^HSI' else timedelta())
            if quote_time.astimezone(timezone.utc) < close:
                continue
            value = _cnbc_number(row.get('last'))
            field = 'last'
        elif collection_day == local_day and day == previous_session and expected < local_day:
            value = _cnbc_number(row.get('previous_day_closing'))
            field = 'previous_day_closing'
        else:
            continue
        if value is not None:
            filled[day] = {'close': value, 'provider': 'CNBC', 'symbol': row.get('symbol'),
                           'field': field, 'quote_time': row.get('last_time')}
    return filled


YAHOO_META_URL = 'https://query1.finance.yahoo.com/v8/finance/chart/{}?range=5d&interval=1d'


def yahoo_meta_close(symbol, missing, dates, at, meta=None):
    """Fill a missing session close from Yahoo's own quote metadata.

    Some Xetra ETFs keep returning null daily bars while the chart metadata
    still carries the exchange-timestamped last price (regularMarketPrice) and
    its change against the previous close. Only bound values are used: the
    quote timestamp must fall on the most recent expected session and after
    its local close, and the previous close is derived only when the implied
    percentage change matches the reported one.
    """
    if not missing or len(dates) != 2 or at is None or not meta:
        return {}
    if meta.get('symbol') != symbol:
        return {}
    if meta.get('instrumentType') not in ('ETF', 'EQUITY', 'MUTUALFUND'):
        return {}
    try:
        tzinfo = ZoneInfo(meta['exchangeTimezoneName'])
        raw_time = meta['regularMarketTime']
        if isinstance(raw_time, datetime):
            quote_time = raw_time if raw_time.tzinfo else raw_time.replace(tzinfo=tzinfo)
            quote_time = quote_time.astimezone(tzinfo)
        else:
            quote_time = datetime.fromtimestamp(int(raw_time), tzinfo)
        price = market.price(float(meta['regularMarketPrice']))
    except (KeyError, ValueError, TypeError):
        return {}
    last_day, prev_day = dates[-1], dates[-2]
    if quote_time.date().isoformat() != last_day:
        return {}
    if quote_time > at.astimezone(quote_time.tzinfo):
        return {}
    calendar = CASH_CAL.get(symbol)
    if calendar is not None:
        try:
            hours, prior = market.session_dates(calendar, last_day)
            if prior != prev_day:
                return {}
            close_floor = hours['market_close'].astimezone(quote_time.tzinfo).time()
            close_at = hours['market_close']
        except market.MarketDataError:
            return {}
    else:
        close_floor = time(17, 30) if str(meta.get('exchangeName', '')).upper() in (
            'GER', 'XETRA', 'FRA') else time(16, 0)
        close_at = None
    if quote_time.time() < close_floor or (
            close_at is not None and quote_time.astimezone(timezone.utc) < close_at):
        return {}
    filled = {}
    if last_day in missing:
        filled[last_day] = {
            'close': price, 'provider': 'Yahoo', 'symbol': symbol,
            'field': 'regularMarketPrice', 'quote_time': quote_time.isoformat()}
    change = meta.get('fulldayChange')
    if change is None:
        change = meta.get('regularMarketChange')
    pct = meta.get('regularMarketChangePercent')
    if prev_day in missing and change is not None and pct is not None:
        try:
            change_value = float(change)
            pct_value = float(pct)
            previous = market.price(price - change_value)
            implied = (price / previous - 1.0) * 100.0
            consistent = isfinite(pct_value) and abs(implied - pct_value) <= 0.05
        except (TypeError, ValueError, ZeroDivisionError):
            previous = None
            consistent = False
        if previous is not None and previous > 0 and consistent:
            filled[prev_day] = {
                'close': previous, 'provider': 'Yahoo', 'symbol': symbol,
                'field': 'regularMarketPrice-change', 'quote_time': quote_time.isoformat()}
    return filled


def fetch_cboe_vix(dates):
    """Official VIX closes from CBOE's history CSV (DATE MM/DD/YYYY)."""
    from curl_cffi import requests
    body = requests.get(CBOE_VIX_CSV, impersonate='chrome', http_version='v1', timeout=30).text
    import csv as _csv
    import io as _io
    rows = {}
    for row in _csv.DictReader(_io.StringIO(body)):
        try:
            day = datetime.strptime(row['DATE'].strip(), '%m/%d/%Y').date().isoformat()
        except (KeyError, ValueError):
            continue
        if day in dates:
            try:
                rows[day] = {'open': float(row['OPEN']), 'high': float(row['HIGH']),
                             'low': float(row['LOW']), 'close': float(row['CLOSE'])}
            except (KeyError, ValueError):
                continue
    return rows


def fetch_yahoo(symbol, calendar, dates, *, at=None):
    import yfinance as yf
    from yfinance.exceptions import YFException
    record = {'source': market.yahoo_source(symbol), 'calendar': calendar,
              'expected': dates, 'observations': {}, 'status': 'missing', 'missing': dates}
    if len(dates) != 2:
        return record | {'error': 'two completed sessions required'}
    if symbol in market.FX_ALIASES:
        return fetch_fx_ny(symbol, dates, record, at)
    start, end = dates[0], str(market.iso_day(dates[-1]) + timedelta(days=1))
    exact = [(d, str(market.iso_day(d) + timedelta(days=1))) for d in dates]
    windows = [(start, end), (str(market.iso_day(start) - timedelta(days=4)),
                             str(market.iso_day(end) + timedelta(days=1)))]
    # Keep dates fixed even when Yahoo's multi-day window dropped a valid bar.
    for first, last in windows + exact:
        if (first, last) in exact and first not in record['missing']:
            continue
        try:
            ticker = yf.Ticker(symbol)
            bars = ticker.history(start=first, end=last, interval='1d', auto_adjust=False,
                                  repair=False, actions=False, timeout=8, raise_errors=True)
            meta = ticker.history_metadata
            currency = meta.get('instrumentType') == 'CURRENCY'
            if meta.get('symbol') != symbol or (calendar in market.FUTURE_CAL.values()
                                                and meta.get('instrumentType') != 'FUTURE'):
                raise ValueError('provider symbol or instrument type mismatch')
            record['_quote_meta'] = {k: meta.get(k) for k in (
                'symbol', 'instrumentType', 'exchangeName', 'exchangeTimezoneName',
                'regularMarketTime', 'regularMarketPrice', 'fulldayChange',
                'regularMarketChange', 'regularMarketChangePercent')}
            obs = {}
            for stamp, row in bars.iterrows():
                day = stamp.date().isoformat()
                if day not in dates:
                    continue
                if day in obs:
                    raise ValueError(f'duplicate Yahoo bar for {day}')
                try:
                    # Yahoo's FX daily bars frequently carry inconsistent
                    # Open/High/Low (Close above High by pips). The edition
                    # consumes only FX closes, so store close-only there.
                    if currency:
                        bar = {'close': market.price(float(row['Close']))}
                    else:
                        bar = {k.lower(): market.price(float(row[k])) for k in ('Open', 'High', 'Low', 'Close')}
                        if not bar['low'] <= min(bar['open'], bar['close']) <= max(bar['open'], bar['close']) <= bar['high']:
                            raise ValueError(f'inconsistent OHLC on {day}')
                except (TypeError, ValueError, KeyError):
                    continue
                obs[day] = bar
            if currency:
                # Replace the 00:00-UTC daily close with the 16:00 New York
                # hourly close; a missing session close stays missing (hold).
                session_close = fx_close(symbol, dates)
                for day in list(obs):
                    if day in session_close:
                        obs[day] = {'close': session_close[day]}
                    else:
                        del obs[day]
            found = obs | record['observations']
            record.update(observations=found, missing=sorted(set(dates) - found.keys()))
            if not record['missing']:
                record.update(status='ok', timezone=meta.get('exchangeTimezoneName'))
                record.pop('error', None)
                break
        except (YFException, ValueError, OSError, KeyError, TypeError) as exc:
            record['error'] = str(exc)[:240]
    return record


def parse_fred(body, series, start, end):
    reader = csv.DictReader(io.StringIO(body))
    cols = set(reader.fieldnames or ())
    key = 'observation_date' if 'observation_date' in cols else 'DATE'
    if key not in cols or not series <= cols:
        raise ValueError('unexpected FRED CSV header')
    result = {name: {} for name in sorted(series)}
    seen = set()
    for row in reader:
        day = str(market.iso_day(row[key]))
        if not start <= day <= end:
            continue
        if day in seen:
            raise ValueError(f'duplicate FRED observation date {day}')
        seen.add(day)
        for name in series:
            val = (row[name] or '').strip()
            if val not in ('', '.') and isfinite(num := float(val)):
                result[name][day] = num
    return result


def parse_fred_text(body, name, start, end):
    from bs4 import BeautifulSoup
    if body.lstrip().startswith('<'):
        html = BeautifulSoup(body, 'html.parser')
        table = []
        for tr in html.select('table tr'):
            cells = [c.get_text(strip=True) for c in tr.find_all(['th', 'td'], recursive=False)]
            if len(cells) == 2:
                table.append(' '.join(cells))
        extra = html.select_one('#extra-rows')
        if extra:
            table.extend(extra.get_text().splitlines())
        body = '\n'.join(table) if table else html.get_text('\n')
    pairs = re.findall(r'(?m)^\s*#?(\d{4}-\d\d-\d\d)[ \t|]+([+\-]?\d+(?:\.\d+)?)[ \t]*$', body)
    text = 'observation_date,' + name + '\n' + '\n'.join(f'{d},{v}' for d, v in pairs)
    return parse_fred(text, {name}, start, end)[name]


def fetch_treasury(start, end, required):
    """Official Daily Treasury Par Yield Curve Rates (same-day publication)."""
    from curl_cffi import requests

    url = treasury_url(start[:4])
    response = requests.get(url, impersonate='chrome', http_version='v1', timeout=15)
    response.raise_for_status()
    rows = {}
    for row in csv.DictReader(io.StringIO(response.text)):
        try:
            day = datetime.strptime(row['Date'], '%m/%d/%Y').date().isoformat()
        except (KeyError, ValueError):
            continue
        if not start <= day <= end:
            continue
        if day in rows:
            raise ValueError(f'duplicate Treasury row for {day}')
        try:
            rows[day] = {tenor: float(row[column]) for tenor, column in TREASURY_COLUMNS.items()}
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f'unexpected Treasury CSV row on {day}') from exc
    missing_curve = {tenor: [d for d in required if tenor not in rows.get(d, {})]
                     for tenor in TREASURY_COLUMNS}
    return {'source': url, 'rows': rows,
            'missing_curve': {t: dates for t, dates in missing_curve.items() if dates}}


def fetch_fred(start, end):
    from curl_cffi import requests

    observations = {name: {} for name in FRED}
    urls, faults = [], []

    def get(url):
        response = requests.get(url, impersonate='chrome', http_version='v1', timeout=9)
        response.raise_for_status()
        if not response.url.startswith(FRED_HOST + '/'):
            raise ValueError('FRED response left its source host')
        return response.text

    # FRED supplies the credit spreads only; the yield curve comes from the
    # official Treasury CSV (same-day publication, no FRED lag).
    query = urlencode({'id': ','.join(FRED), 'cosd': start, 'coed': end}, safe=',')
    csv_url = f'{FRED_HOST}/graph/fredgraph.csv?{query}'
    try:
        observations.update(parse_fred(get(csv_url), set(FRED), start, end))
        urls.append(csv_url)
    except (ValueError, OSError) as exc:
        faults.append(f'CSV spreads: {exc}')

    def text_series(name):
        url = f'{FRED_HOST}/data/{name}.txt'
        try:
            return name, parse_fred_text(get(url), name, start, end), url, None
        except (ValueError, OSError) as exc:
            return name, {}, url, str(exc)

    needs = [name for name, rows in observations.items() if not rows]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for name, rows, url, error in pool.map(text_series, needs):
            if error:
                faults.append(f'{name}: {error}')
            elif rows:
                urls.append(url)
                observations[name] = rows | observations[name]
    return observations, urls, '; '.join(faults)[:1500] or None


def load_early_prices(path, issue_day):
    """Read-only load of a verified pre-06:30 early-prices package for the report."""
    from early_prices import load_early_prices as _load
    return _load(path, issue_day)


def _early_prices_block(at, early_prices):
    from early_prices import verify_early_package
    issue = at.astimezone(market.ATHENS).date().isoformat()
    if early_prices is None:
        return {'status': 'not_acquired'}
    if isinstance(early_prices, (str, Path)):
        package = load_early_prices(early_prices, issue)
    elif isinstance(early_prices, dict):
        package = verify_early_package(early_prices, issue)
    else:
        raise ValueError('early prices must be a package mapping or path')
    return {'status': 'verified', 'issue_day': package['issue_day'],
            'available_at': package['available_at'],
            'early_prices': package['early_prices'],
            'numbers': package}


def collect(at, out, contracts, *, symbols=None, early_prices=None, include_live=True):
    at = at.astimezone(market.ATHENS)
    day = at.date()
    early_block = _early_prices_block(at, early_prices)
    # Contracts must be the ones front on the covered session, not on the
    # collection day: a contract that expires today would otherwise block a
    # morning edition that reports yesterday's close.
    reference = completed('NYSE', at)[-1]
    target, missing_contracts = futures(contracts, market.iso_day(reference), issue=day)
    symbols = (CASH_CAL if symbols is None else symbols) | target
    expected = {cal: completed(cal, at) for cal in sorted(set(symbols.values()) | {RATES_CAL})}
    rate_dates = expected[RATES_CAL]
    start = str(day - timedelta(days=25))
    with ThreadPoolExecutor(max_workers=7) as pool:
        treasury_task = pool.submit(fetch_treasury, start, str(day), rate_dates)
        fred_task = pool.submit(fetch_fred, start, str(day))
        def fetch(symbol):
            return fetch_yahoo(symbol, symbols[symbol], expected[symbols[symbol]], at=at)

        yahoo = dict(zip(symbols, pool.map(fetch, symbols)))
        # Sequential, after the parallel Yahoo pass: the CNBC endpoint rate-limits
        # concurrent hits, so only the symbols Yahoo left short are filled here.
        import time as _stdlib_time
        pending = [s for s, r in yahoo.items()
                   if r.get('missing') and s in CNBC_CASH_FALLBACK]
        # Xetra ETFs: Yahoo leaves the daily bars null while the chart metadata
        # still has the timestamped session close; fill from that metadata only.
        pending_meta = [s for s, r in yahoo.items()
                        if r.get('missing') and s not in CNBC_CASH_FALLBACK]
        for symbol in pending_meta:
            record = yahoo[symbol]
            dates = record.get('expected') or []
            filled = yahoo_meta_close(symbol, record['missing'], dates, at,
                                      meta=record.get('_quote_meta'))
            for missing_day, fallback in filled.items():
                record['observations'][missing_day] = {'close': fallback.pop('close')}
                record.setdefault('fallback', {})[missing_day] = fallback
            if filled:
                record['missing'] = sorted(set(dates) - record['observations'].keys())
                if not record['missing']:
                    record.update(status='ok')
                    record.pop('error', None)
        for symbol in pending:
            record = yahoo[symbol]
            dates = record.get('expected') or []
            # One symbol at a time: CNBC's batched response returns code 1 for
            # some composite indices even while the single-symbol quote works.
            filled = cnbc_previous_close(symbol, record['missing'], dates, at)
            for missing_day, fallback in filled.items():
                record['observations'][missing_day] = {'close': fallback.pop('close')}
                record.setdefault('fallback', {})[missing_day] = fallback
            record['missing'] = sorted(set(dates) - record['observations'].keys())
            if not record['missing']:
                record.update(status='ok')
                record.pop('error', None)
            _stdlib_time.sleep(0.8)
        for record in yahoo.values():
            record.pop('_quote_meta', None)
        treasury, treasury_error = None, None
        try:
            treasury = treasury_task.result()
        except (OSError, ValueError) as exc:
            treasury_error = str(exc)[:240]
        series, urls, fred_error = fred_task.result()
    vix_source = 'Yahoo'
    if '^VIX' in symbols:
        try:
            cboe = fetch_cboe_vix(expected[CASH_CAL['^VIX']])
        except Exception:  # noqa: BLE001 - the official CSV is a fallback, never a blocker
            cboe = {}
        record = yahoo['^VIX']
        filled = False
        for session_day, bar in cboe.items():
            if session_day not in record['observations']:
                record['observations'][session_day] = bar
                filled = True
        record['missing'] = sorted(set(expected[CASH_CAL['^VIX']]) - set(record['observations']))
        if not record['missing']:
            record['status'] = 'ok'
        if filled:
            record['fill_source'] = 'CBOE'
            vix_source = 'CBOE'
    if treasury is None:
        treasury = {'source': treasury_url(day.isoformat()[:4]), 'rows': {},
                    'missing_curve': {t: list(rate_dates) for t in TREASURY_COLUMNS}}
    missing_rates = treasury['missing_curve']
    missing_yahoo = [s for s, row in yahoo.items() if row['status'] != 'ok']
    missing_spreads = [s for s in FRED if not series.get(s)]
    # Live Asia indices and US futures at collection time (snapshot only; the
    # edition shows them with their quote times or omits them honestly). Before
    # 06:30 the early-prices path explicitly disables this live probe: prior
    # session closes must not depend on live Asian quotes.
    from make_daily import _snapshots
    if include_live:
        live, live_omissions = _snapshots(day.isoformat(), contracts, at.astimezone(market.ATHENS))
    else:
        live, live_omissions = None, None
    status = 'partial' if (missing_yahoo or missing_rates or missing_spreads or missing_contracts) else 'ok'
    report = {'schema': 1, 'role': 'local_market_input_only', 'status': status, 'started_at': at.isoformat(),
              'finished_at': datetime.now(market.ATHENS).isoformat(), 'yahoo': yahoo,
              'missing_yahoo': missing_yahoo, 'missing_contracts': missing_contracts,
              'vix_source': vix_source,
              'holiday_context': holiday_context(at),
              'early_prices': early_block,
              'live': live, 'live_omissions': live_omissions,
              'treasury': {'source': treasury['source'], 'rows': treasury['rows'],
                           'curve_dates': rate_dates, 'missing_curve': missing_rates,
                           'error': treasury_error},
              'fred': {'sources': urls, 'missing_spreads': missing_spreads,
                       'series': series, 'error': fred_error}}
    folder = out / str(day)
    folder.mkdir(parents=True, exist_ok=True)
    # Publish only a complete JSON file and never replace an earlier attempt.
    with tempfile.TemporaryDirectory(dir=folder, prefix='.stage-') as stage:
        staged = Path(stage) / 'snapshot.json'
        staged.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        path = folder / (at.strftime('%H%M%S-%f') + '.json')
        path.hardlink_to(staged)
    return path, report


def chat_summary(report):
    status = 'Ελλιπής συλλογή' if report['status'] == 'partial' else 'Η συλλογή ολοκληρώθηκε'
    issue = datetime.fromisoformat(report['started_at']).strftime('%d/%m')
    missing = report['missing_yahoo']
    lines = [f'Διεθνείς Αγορές · Δεδομένα {issue} — {status}',
             f'Yahoo Finance: {len(report["yahoo"]) - len(missing)}/{len(report["yahoo"])} σύμβολα με τις απαιτούμενες τιμές.']
    if missing:
        lines.append('Λείπουν: ' + ', '.join(missing) + '.')
    if report['missing_contracts']:
        lines.append('Χωρίς επαληθευμένο συμβόλαιο: ' + ', '.join(sorted(report['missing_contracts'])) + '.')
    treasury = report['treasury']
    missing_dates = sorted({d for dates in treasury['missing_curve'].values() for d in dates})
    if missing_dates:
        dates = ', '.join(market.iso_day(day).strftime('%d/%m') for day in missing_dates)
        lines.append('Treasury (ημερήσια καμπύλη): λείπει η καμπύλη για ' + dates + '.')
    else:
        lines.append('Treasury: η απαιτούμενη καμπύλη αποδόσεων είναι διαθέσιμη.')
    fred = report['fred']
    if fred['missing_spreads']:
        lines.append('FRED: μη διαθέσιμες σειρές περιθωρίων: ' + ', '.join(fred['missing_spreads']) + '.')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'outputs' / 'market-data')
    parser.add_argument('--contracts', type=Path, default=ROOT / 'assets' / 'market-futures.json')
    parser.add_argument('--chat-summary', action='store_true', help='deliver the local result status, not a report')
    parser.add_argument('--early-prices', type=Path,
                        help='read-only pre-06:30 verified early-prices package (validated)')
    args = parser.parse_args()
    config = json.loads(args.contracts.read_text(encoding='utf-8')) if args.contracts.is_file() else {}
    path, report = collect(datetime.now(market.ATHENS), args.out, config.get('contracts', {}),
                           early_prices=args.early_prices)
    if args.chat_summary:
        # Delivery of an incomplete snapshot's status is successful; the JSON
        # remains partial. The direct data CLI keeps the non-zero partial exit.
        print(chat_summary(report), flush=True)
        return 0
    print(f'{report["status"]}: {path}', flush=True)
    return 0 if report['status'] == 'ok' else 1


if __name__ == '__main__':
    raise SystemExit(main())
