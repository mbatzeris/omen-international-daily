"""Canonical morning numbers package shared by the Greek and international editions.

Built from the international market evidence (Yahoo Finance cash closes, U.S. Treasury
yields, dated futures contracts). One strictly complete, verified JSON package per issue
day; both editions must print these numbers and nothing else.

Schema 2 is deliberately stricter than the earlier draft package:
* every required index, the 10Y rate, both FX pairs and the required dated contracts
  (BZ/CL/GC/SI) must be present with finite, dated observations — nothing is skipped;
* instruments carry stable IDs independent of display labels, and payload tiles are bound
  by stable ID (or an explicit caller binding), never inferred from Greek labels;
* `build()` refuses incomplete/unverified evidence, and `verify_package()` is a verified
  gate that re-checks structure, dates, provenance, arithmetic and the verification block;
* availability is explicit: `verify_for_consumer(..., before=...)` refuses a package that
  was collected after the consumer's cutoff (e.g. an 08:40 package cannot feed a 06:30 run).

CLI:
  python areas/morning_numbers.py --evidence EVIDENCE --out PACKAGE
  python areas/morning_numbers.py --evidence EVIDENCE --check-payload PAYLOAD \
      [--tile-ids JSON] [--before ISO]
  python areas/morning_numbers.py --verify PACKAGE [--issue YYYY-MM-DD] [--before ISO]

API:
  build(evidence) -> dict
  verify_package(package) -> None (raises ValueError)
  verify_for_consumer(package, *, issue_day, before) -> dict
  verify_payload(payload, package, *, tile_ids=None) -> list[str]
  write_package(package, path), load_package(path)
"""
import argparse
import json
import math
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SCHEMA = 2
ATHENS = ZoneInfo('Europe/Athens')
INDEX_IDS = {
    '^GSPC': 'spx', '^IXIC': 'ndx', '^DJI': 'dji', '^VIX': 'vix',
    '^STOXX50E': 'sx5e', '^GDAXI': 'dax', '^FCHI': 'cac', '^FTSE': 'ftse',
}
INDEX_NAMES = {
    '^GSPC': 'S&P 500', '^IXIC': 'Nasdaq Composite', '^DJI': 'Dow Jones',
    '^STOXX50E': 'Euro STOXX 50', '^GDAXI': 'DAX', '^FCHI': 'CAC 40',
    '^FTSE': 'FTSE 100', '^VIX': 'VIX',
}
US_INDICES = frozenset({'^GSPC', '^IXIC', '^DJI', '^VIX'})
EU_INDICES = frozenset({'^STOXX50E', '^GDAXI', '^FCHI', '^FTSE'})
RATES_ID = 'us-10y'
FX_IDS = {'EURUSD=X': 'eur-usd', 'JPY=X': 'usd-jpy'}
FX_NAMES = {'EURUSD=X': 'EUR/USD', 'JPY=X': 'USD/JPY'}
REQUIRED_CONTRACTS = ('BZ', 'CL', 'GC', 'SI')
OPTIONAL_CONTRACTS = ('ES', 'NQ', 'YM')
CONTRACT_IDS = {'BZ': 'bz', 'CL': 'cl', 'GC': 'gc', 'SI': 'si',
                'ES': 'es', 'NQ': 'nq', 'YM': 'ym'}
CONTRACT_SUFFIX = {'BZ': 'NYM', 'CL': 'NYM', 'GC': 'CMX', 'SI': 'CMX',
                   'ES': 'CME', 'NQ': 'CME', 'YM': 'CBT'}
MONTH_CODES = 'FGHJKMNQUVXZ'
FX_CUT = 'ny_1600'
VERIFIED_EVIDENCE_STATUSES = frozenset({'verified_close', 'review_only'})
INDEX_CALENDARS = {'^GSPC': 'NYSE', '^IXIC': 'NASDAQ', '^DJI': 'NYSE',
                   '^VIX': 'CBOE_Index_Options', '^STOXX50E': 'EUREX',
                   '^GDAXI': 'XETR', '^FCHI': 'XPAR', '^FTSE': 'LSE'}
FX_CALENDAR = 'FOREX'
RATES_CALENDAR = 'SIFMA_US'
CONTRACT_CALENDARS = {'BZ': 'CMEGlobex_CL', 'CL': 'CMEGlobex_CL',
                      'GC': 'CMEGlobex_GC', 'SI': 'CMEGlobex_SI',
                      'ES': 'CME Globex Equity', 'NQ': 'CME Globex Equity',
                      'YM': 'CME Globex Equity'}
CHECKS = ('indices', 'rates', 'fx', 'contracts', 'dates', 'provenance', 'arithmetic')

HERO_ID = 'spx'
# Stable output IDs checked by verify_payload. A payload hero/tile identifies itself
# with `"id": <stable id>`; otherwise the caller supplies tile_ids mapping stable id ->
# tile label or zero-based position for legacy archived payloads. Package code never
# knows Greek display labels.
HERO_TARGET = ('index', '^GSPC')
TILE_TARGETS = {
    'nasdaq-composite': ('index', '^IXIC'),
    'dow-jones': ('index', '^DJI'),
    'euro-stoxx-50': ('index', '^STOXX50E'),
    'vix': ('index', '^VIX'),
    'us-10y': ('rate', '10Y'),
}

_ISO_DAY = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_CONTRACT = re.compile(r'^([A-Z]{1,3})([FGHJKMNQUVXZ])([0-9]{2})\.([A-Z]+)$')


def _iso_day(value, label):
    if not isinstance(value, str) or not _ISO_DAY.fullmatch(value):
        raise ValueError(f'morning numbers: {label}: expected YYYY-MM-DD')
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f'morning numbers: {label}: invalid date {value!r}') from exc


def _timestamp(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'morning numbers: {label}: missing timezone-aware timestamp')
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError(f'morning numbers: {label}: invalid timestamp {value!r}') from exc
    if stamp.utcoffset() is None:
        raise ValueError(f'morning numbers: {label}: timestamp has no timezone')
    return stamp.astimezone(timezone.utc)


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'morning numbers: {label}: missing or non-numeric')
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f'morning numbers: {label}: not a positive finite number')
    return number


def _source(value, label):
    if not isinstance(value, str) or not value.startswith('https://') or len(value) < 10:
        raise ValueError(f'morning numbers: {label}: missing https source provenance')
    return value


def gnum(value, dp=2):
    text = f'{value:,.{dp}f}'
    return text.replace(',', 'X').replace('.', ',').replace('X', '.')


def gpct(value, dp=2):
    sign = '+' if value >= 0 else '−'
    return f'{sign}{gnum(abs(value), dp)}%'


def _pct(close, prev):
    return round((close / prev - 1) * 100, 2)


def _bp(close, prev):
    return round((close - prev) * 100, 0)


def _calendar_pair(calendar, at):
    """Expected latest two daily-reference sessions at the collection instant."""
    try:
        import daily_market as market
    except ImportError:
        return None
    day = at.astimezone(market.ATHENS).date()
    try:
        sessions = market.schedule(calendar, day - timedelta(days=21), day)
    except market.MarketDataError as exc:
        raise ValueError(f'morning numbers: venue calendar unavailable: {exc}') from exc
    complete = sorted(d for d, hours in sessions.items()
                      if hours['market_close'] <= at
                      and not market.no_daily_reference(calendar, d))
    if len(complete) < 2:
        raise ValueError(f'morning numbers: insufficient completed sessions on {calendar}')
    return complete[-2], complete[-1]


def _expected_venue_dates(at):
    """Per-venue (prior, current) dates for index/FX/contract/rates rows."""
    fields = [('index', symbol, _calendar_pair(calendar, at))
              for symbol, calendar in INDEX_CALENDARS.items()]
    fields += [('fx', symbol, _calendar_pair(FX_CALENDAR, at))
               for symbol in FX_IDS]
    fields += [('contract', root, _calendar_pair(calendar, at))
               for root, calendar in CONTRACT_CALENDARS.items()]
    fields.append(('rates', '10Y', _calendar_pair(RATES_CALENDAR, at)))
    if any(pair is None for _, _, pair in fields):
        return None
    return {(kind, key): {'prev_date': pair[0], 'date': pair[1]}
            for kind, key, pair in fields}


def _required_index(evidence, symbol, allowed_dates, session_day, expected=None):
    session = evidence.get('session')
    if not isinstance(session, dict):
        raise ValueError('morning numbers: evidence missing session')
    item = session.get(symbol)
    if not isinstance(item, dict):
        raise ValueError(f'morning numbers: {symbol}: required observation missing')
    label = f'{symbol}'
    day = _iso_day(item.get('date'), f'{label}.date').isoformat()
    prev_day = _iso_day(item.get('prev_date'), f'{label}.prev_date').isoformat()
    if symbol in US_INDICES and day != session_day:
        raise ValueError(f'morning numbers: {label}: US session date {day} != {session_day}')
    if day not in allowed_dates:
        raise ValueError(f'morning numbers: {label}: observation date {day} is not a '
                         f'covered session ({", ".join(sorted(allowed_dates))})')
    if expected is not None:
        venue = expected.get(('index', symbol))
        if venue is None or day != venue['date']:
            raise ValueError(f'morning numbers: {label}: venue date {day} does not match '
                             'its exchange calendar ' + (venue['date'] if venue else 'missing'))
    if prev_day >= day:
        raise ValueError(f'morning numbers: {label}.prev_date {prev_day} not before {day}')
    if item.get('fallback') is not None:
        if not isinstance(item['fallback'], dict) or not item['fallback']:
            raise ValueError(f'morning numbers: {label}.fallback: invalid provenance')
    close = _number(item.get('close'), f'{label}.close')
    prev = _number(item.get('prev'), f'{label}.prev')
    source = _source(item.get('source'), f'{label}.source')
    entry = {'id': INDEX_IDS[symbol], 'symbol': symbol, 'name': INDEX_NAMES[symbol],
             'close': close, 'prev': prev, 'change_pct': _pct(close, prev),
             'date': day, 'prev_date': prev_day, 'source': source}
    if item.get('fallback') is not None:
        entry['fallback'] = item['fallback']
    if symbol == '^VIX' and evidence.get('vix_source') is not None:
        if not isinstance(evidence['vix_source'], str) or not evidence['vix_source']:
            raise ValueError('morning numbers: vix_source: invalid provenance')
        entry['fill_source'] = evidence['vix_source']
    return entry


def _required_rates(evidence, allowed_dates, session_day, expected=None):
    rates = evidence.get('rates')
    if not isinstance(rates, dict):
        raise ValueError('morning numbers: evidence missing rates')
    close = rates.get('close')
    prev = rates.get('prev')
    if not isinstance(close, dict) or '10Y' not in close:
        raise ValueError('morning numbers: rates.close.10Y: required value missing')
    if not isinstance(prev, dict) or '10Y' not in prev:
        raise ValueError('morning numbers: rates.prev.10Y: required value missing')
    ten_y = _number(close.get('10Y'), 'rates.close.10Y')
    ten_prev = _number(prev.get('10Y'), 'rates.prev.10Y')
    day = _iso_day(rates.get('date'), 'rates.date').isoformat()
    prev_day = _iso_day(rates.get('prev_date'), 'rates.prev_date').isoformat()
    session_date = rates.get('session_date', rates.get('date'))
    session_label = _iso_day(session_date, 'rates.session_date').isoformat()
    raw_latest = rates.get('latest_known', False)
    if type(raw_latest) is not bool:
        raise ValueError('morning numbers: rates.latest_known: expected boolean')
    latest_known = raw_latest
    rate_venue = expected.get(('rates', '10Y')) if expected is not None else None
    if rate_venue is not None:
        if session_label != rate_venue['date']:
            raise ValueError('morning numbers: rates.session_date does not match the '
                             f'SIFMA calendar session {rate_venue["date"]}')
        if latest_known:
            if day >= session_label:
                raise ValueError('morning numbers: latest_known curve must predate session day')
        elif day != rate_venue['date'] or prev_day != rate_venue['prev_date']:
            raise ValueError('morning numbers: rates dates do not match the SIFMA calendar')
    elif session_label != session_day:
        raise ValueError(f'morning numbers: rates.session_date {session_label} != issue '
                         f'session day {session_day}')
    if latest_known:
        close_date = _iso_day(rates.get('close_date', day), 'rates.close_date').isoformat()
        if close_date != day:
            raise ValueError('morning numbers: rates.close_date disagrees with rates.date')
        if day >= session_label:
            raise ValueError('morning numbers: latest_known curve must predate session day')
    elif rate_venue is None and day not in allowed_dates:
        raise ValueError(f'morning numbers: rates.date {day} is not a covered session')
    if prev_day >= day:
        raise ValueError('morning numbers: rates.prev_date not before rates.date')
    sources = rates.get('sources')
    if not isinstance(sources, list) or not sources:
        raise ValueError('morning numbers: rates.sources: required provenance missing')
    for index, source in enumerate(sources):
        _source(source, f'rates.sources[{index}]')
    entry = {'id': RATES_ID, 'tenor': '10Y', 'date': day, 'prev_date': prev_day,
             'session_date': session_label, 'close_date': day,
             'latest_known': latest_known, 'ten_y': ten_y, 'ten_y_prev': ten_prev,
             'change_bp': _bp(ten_y, ten_prev), 'source': sources[0]}
    if rates.get('calendar') is not None:
        if not isinstance(rates['calendar'], str) or not rates['calendar']:
            raise ValueError('morning numbers: rates.calendar: invalid calendar')
        entry['calendar'] = rates['calendar']
    return entry


def _required_fx(evidence, symbol, allowed_dates, expected=None):
    session = evidence.get('session')
    if not isinstance(session, dict):
        raise ValueError('morning numbers: evidence missing session')
    item = session.get(symbol)
    if not isinstance(item, dict):
        raise ValueError(f'morning numbers: {symbol}: required FX observation missing')
    day = _iso_day(item.get('date'), f'{symbol}.date').isoformat()
    prev_day = _iso_day(item.get('prev_date'), f'{symbol}.prev_date').isoformat()
    if day not in allowed_dates:
        raise ValueError(f'morning numbers: {symbol}: observation date {day} is not a '
                         'covered session')
    if expected is not None:
        venue = expected.get(('fx', symbol))
        if venue is None or day != venue['date']:
            raise ValueError(f'morning numbers: {symbol}: venue date {day} does not match '
                             f'FOREX calendar {venue["date"] if venue else "missing"}')
    if prev_day >= day:
        raise ValueError(f'morning numbers: {symbol}: prev_date {prev_day} not before {day}')
    close = _number(item.get('close'), f'{symbol}.close')
    prev = _number(item.get('prev'), f'{symbol}.prev')
    source = _source(item.get('source'), f'{symbol}.source')
    entry = {'id': FX_IDS[symbol], 'symbol': symbol, 'name': FX_NAMES[symbol],
             'close': close, 'prev': prev, 'change_pct': _pct(close, prev),
             'date': day, 'prev_date': prev_day, 'source': source}
    if symbol == 'JPY=X' and item.get('fx_cut') != FX_CUT:
        raise ValueError(f'morning numbers: {symbol}.fx_cut: expected {FX_CUT}')
    if 'fx_cut' in item:
        if item['fx_cut'] != FX_CUT:
            raise ValueError(f'morning numbers: {symbol}.fx_cut: expected {FX_CUT}')
        entry['fx_cut'] = FX_CUT
    return entry


def _contract(root, cfg, session, issue_day, session_day, required, expected=None):
    label = f'contracts.{root}'
    if not isinstance(cfg, dict):
        raise ValueError(f'morning numbers: {label}: required contract configuration missing')
    symbol = cfg.get('symbol')
    if not isinstance(symbol, str):
        raise ValueError(f'morning numbers: {label}.symbol: missing name')
    match = _CONTRACT.fullmatch(symbol)
    if match is None or match.group(1) != root or match.group(4) != CONTRACT_SUFFIX[root]:
        raise ValueError(f'morning numbers: {label}.symbol: unsupported contract {symbol!r}')
    month = MONTH_CODES.index(match.group(2)) + 1
    year = 2000 + int(match.group(3))
    maturity = cfg.get('maturity')
    expected_maturity = f'{year:04d}-{month:02d}'
    if maturity != expected_maturity:
        raise ValueError(f'morning numbers: {label}.maturity: {maturity!r} != {expected_maturity!r}')
    last_trade = _iso_day(cfg.get('last_trade'), f'{label}.last_trade')
    month_start = date(year, month, 1)
    month_end = date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1)
    if not (month_start - timedelta(days=80) <= last_trade <= month_end
            and last_trade > _iso_day(session_day, 'session_day')):
        raise ValueError(f'morning numbers: {label}.last_trade: {last_trade} inconsistent '
                         f'with {maturity} or session day {session_day}')
    item = session.get(root) if isinstance(session, dict) else None
    if required or item is not None:
        if not isinstance(item, dict):
            raise ValueError(f'morning numbers: {label}: required session observation missing')
        observed = item.get('contract')
        if (not isinstance(observed, dict) or observed.get('symbol') != symbol
                or observed.get('maturity') != maturity
                or observed.get('last_trade') != cfg.get('last_trade')):
            raise ValueError(f'morning numbers: {label}: session contract does not match '
                             'configured contract')
        if expected is not None:
            venue = expected.get(('contract', root))
            if (venue is None or item.get('date') != venue['date']
                    or item.get('prev_date') != venue['prev_date']):
                raise ValueError(f'morning numbers: {label}: session dates do not match '
                                 'the exchange calendar')
    return {'id': CONTRACT_IDS[root], 'root': root, 'symbol': symbol,
            'maturity': maturity, 'last_trade': last_trade.isoformat()}


def build(evidence: dict, generated_at: str | None = None) -> dict:
    """Build a strictly complete verified package; raise on any missing required data."""
    if not isinstance(evidence, dict):
        raise ValueError('morning numbers: evidence must be an object')
    status = evidence.get('status')
    if status not in VERIFIED_EVIDENCE_STATUSES:
        raise ValueError(f'morning numbers: evidence status {status!r} is not verified')
    if evidence.get('venue_dated') is not True:
        raise ValueError('morning numbers: evidence must be venue-dated')
    issue_day = _iso_day(evidence.get('issue_day'), 'issue_day').isoformat()
    session_day = _iso_day(evidence.get('session_day'), 'session_day').isoformat()
    if session_day >= issue_day:
        raise ValueError('morning numbers: session_day must precede issue_day')
    eu_day = evidence.get('eu_day')
    allowed_dates = {session_day}
    if eu_day is not None:
        eu_day = _iso_day(eu_day, 'eu_day').isoformat()
        if eu_day >= issue_day:
            raise ValueError('morning numbers: eu_day must precede issue_day')
        allowed_dates.add(eu_day)
    collected_at = evidence.get('collected_at')
    collected = _timestamp(collected_at, 'collected_at').astimezone(timezone.utc)
    if collected.astimezone(ATHENS).date().isoformat() != issue_day:
        raise ValueError('morning numbers: collected_at is not on issue_day')
    expected = _expected_venue_dates(collected)
    if expected is not None:
        if session_day != expected[('index', '^GSPC')]['date']:
            raise ValueError('morning numbers: session_day does not match the NYSE calendar')
        if eu_day is not None and eu_day != expected[('index', '^STOXX50E')]['date']:
            raise ValueError('morning numbers: eu_day does not match the EUREX calendar')
        allowed_dates |= {v['date'] for (kind, _), v in expected.items()
                          if kind in ('index', 'fx')}

    session = evidence.get('session')
    indices = {symbol: _required_index(evidence, symbol, allowed_dates, session_day, expected)
               for symbol in INDEX_IDS}
    rates = _required_rates(evidence, allowed_dates, session_day, expected)
    fx = {symbol: _required_fx(evidence, symbol, allowed_dates, expected) for symbol in FX_IDS}
    contracts_cfg = evidence.get('contracts')
    if not isinstance(contracts_cfg, dict):
        raise ValueError('morning numbers: evidence missing contracts')
    contracts = {}
    for root in REQUIRED_CONTRACTS:
        if root not in contracts_cfg:
            raise ValueError(f'morning numbers: contracts.{root}: required contract missing')
        contracts[root] = _contract(root, contracts_cfg[root], session, issue_day,
                                    session_day, required=True, expected=expected)
    for root in OPTIONAL_CONTRACTS:
        if root in contracts_cfg:
            contracts[root] = _contract(root, contracts_cfg[root], session, issue_day,
                                        session_day, required=False, expected=expected)
    unknown = set(contracts_cfg) - set(REQUIRED_CONTRACTS) - set(OPTIONAL_CONTRACTS)
    if unknown:
        raise ValueError('morning numbers: unsupported contracts: ' + ', '.join(sorted(unknown)))

    generated = generated_at or datetime.now(timezone.utc).isoformat()
    _timestamp(generated, 'generated_at')
    package = {
        'schema': SCHEMA, 'issue_day': issue_day, 'session_day': session_day,
        'eu_day': eu_day,
        'collected_at': collected.isoformat(),
        'available_at': collected.isoformat(),
        'generated_at': generated,
        'source': 'international market evidence (Yahoo Finance / U.S. Treasury)',
        'verification': {'status': 'verified', 'evidence_status': status,
                         'required': 'complete', 'checks': list(CHECKS)},
        'indices': indices, 'rates': rates, 'fx': fx, 'contracts': contracts,
    }
    verify_package(package)
    return package


def _verify_index(symbol, item, allowed_dates, session_day, expected=None):
    if not isinstance(item, dict):
        raise ValueError(f'morning numbers: index {symbol}: missing')
    if item.get('id') != INDEX_IDS[symbol] or item.get('symbol') != symbol:
        raise ValueError(f'morning numbers: index {symbol}: stable ID/symbol mismatch')
    if item.get('name') != INDEX_NAMES[symbol]:
        raise ValueError(f'morning numbers: index {symbol}: name mismatch')
    day = _iso_day(item.get('date'), f'{symbol}.date').isoformat()
    prev_day = _iso_day(item.get('prev_date'), f'{symbol}.prev_date').isoformat()
    if symbol in US_INDICES and day != session_day:
        raise ValueError(f'morning numbers: index {symbol}: US date {day} != {session_day}')
    if day not in allowed_dates:
        raise ValueError(f'morning numbers: index {symbol}: date {day} not covered')
    if expected is not None:
        venue = expected.get(('index', symbol))
        if venue is None or day != venue['date']:
            raise ValueError(f'morning numbers: index {symbol}: venue date does not match '
                             'its exchange calendar')
    if prev_day >= day:
        raise ValueError(f'morning numbers: index {symbol}: prev_date not earlier')
    close = _number(item.get('close'), f'{symbol}.close')
    prev = _number(item.get('prev'), f'{symbol}.prev')
    _source(item.get('source'), f'{symbol}.source')
    if item.get('change_pct') != _pct(close, prev):
        raise ValueError(f'morning numbers: index {symbol}: change_pct mismatch')
    if 'fallback' in item and (not isinstance(item['fallback'], dict) or not item['fallback']):
        raise ValueError(f'morning numbers: index {symbol}: invalid fallback provenance')


def verify_package(package: dict) -> None:
    """Verified gate: raise unless the package is complete, dated and self-consistent."""
    if not isinstance(package, dict) or package.get('schema') != SCHEMA:
        raise ValueError('morning numbers: unexpected schema')
    if package.get('schema') == SCHEMA and package.get('source') != (
            'international market evidence (Yahoo Finance / U.S. Treasury)'):
        raise ValueError('morning numbers: unexpected package source')
    issue_day = _iso_day(package.get('issue_day'), 'issue_day').isoformat()
    session_day = _iso_day(package.get('session_day'), 'session_day').isoformat()
    if session_day >= issue_day:
        raise ValueError('morning numbers: session_day must precede issue_day')
    eu_day = package.get('eu_day')
    allowed_dates = {session_day}
    if eu_day is not None:
        eu_day = _iso_day(eu_day, 'eu_day').isoformat()
        if eu_day >= issue_day:
            raise ValueError('morning numbers: eu_day must precede issue_day')
        allowed_dates.add(eu_day)
    collected = _timestamp(package.get('collected_at'), 'collected_at')
    available = _timestamp(package.get('available_at'), 'available_at')
    if available != collected:
        raise ValueError('morning numbers: available_at must equal collected_at')
    if available.astimezone(ATHENS).date().isoformat() != issue_day:
        raise ValueError('morning numbers: available_at is not on issue_day')
    _timestamp(package.get('generated_at'), 'generated_at')
    expected = _expected_venue_dates(collected)
    if expected is not None:
        if session_day != expected[('index', '^GSPC')]['date']:
            raise ValueError('morning numbers: session_day does not match the NYSE calendar')
        if eu_day is not None and eu_day != expected[('index', '^STOXX50E')]['date']:
            raise ValueError('morning numbers: eu_day does not match the EUREX calendar')
        allowed_dates |= {v['date'] for (kind, _), v in expected.items()
                          if kind in ('index', 'fx')}
    verification = package.get('verification')
    if (not isinstance(verification, dict) or verification.get('status') != 'verified'
            or verification.get('required') != 'complete'
            or verification.get('evidence_status') not in VERIFIED_EVIDENCE_STATUSES
            or verification.get('checks') != list(CHECKS)):
        raise ValueError('morning numbers: package is not verified')

    indices = package.get('indices')
    if not isinstance(indices, dict) or set(indices) != set(INDEX_IDS):
        raise ValueError('morning numbers: required indices incomplete')
    for symbol in INDEX_IDS:
        _verify_index(symbol, indices[symbol], allowed_dates, session_day, expected)

    rates = package.get('rates')
    if not isinstance(rates, dict):
        raise ValueError('morning numbers: rates missing')
    if rates.get('id') != RATES_ID or rates.get('tenor') != '10Y':
        raise ValueError('morning numbers: rates stable ID/tenor mismatch')
    day = _iso_day(rates.get('date'), 'rates.date').isoformat()
    prev_day = _iso_day(rates.get('prev_date'), 'rates.prev_date').isoformat()
    if prev_day >= day:
        raise ValueError('morning numbers: rates.prev_date not earlier')
    session_date = _iso_day(rates.get('session_date'), 'rates.session_date').isoformat()
    rate_venue = expected.get(('rates', '10Y')) if expected is not None else None
    if rate_venue is not None:
        if session_date != rate_venue['date']:
            raise ValueError('morning numbers: rates.session_date does not match SIFMA')
        if rates.get('latest_known') is not True:
            if day != rate_venue['date'] or prev_day != rate_venue['prev_date']:
                raise ValueError('morning numbers: rates dates do not match SIFMA')
    elif session_date != session_day:
        raise ValueError('morning numbers: rates.session_date != session_day')
    ten_y = _number(rates.get('ten_y'), 'rates.ten_y')
    ten_prev = _number(rates.get('ten_y_prev'), 'rates.ten_y_prev')
    if rates.get('change_bp') != _bp(ten_y, ten_prev):
        raise ValueError('morning numbers: rates.change_bp mismatch')
    latest_known = rates.get('latest_known')
    if type(latest_known) is not bool:
        raise ValueError('morning numbers: rates.latest_known missing')
    close_date = _iso_day(rates.get('close_date'), 'rates.close_date').isoformat()
    if close_date != day:
        raise ValueError('morning numbers: rates.close_date mismatch')
    if latest_known:
        if day >= session_date:
            raise ValueError('morning numbers: latest_known curve must predate session day')
    elif rate_venue is None and day not in allowed_dates:
        raise ValueError('morning numbers: rates.date not covered')
    _source(rates.get('source'), 'rates.source')

    fx = package.get('fx')
    if not isinstance(fx, dict) or set(fx) != set(FX_IDS):
        raise ValueError('morning numbers: required FX incomplete')
    for symbol in FX_IDS:
        item = fx[symbol]
        if not isinstance(item, dict):
            raise ValueError(f'morning numbers: FX {symbol}: missing')
        if item.get('id') != FX_IDS[symbol] or item.get('symbol') != symbol:
            raise ValueError(f'morning numbers: FX {symbol}: stable ID/symbol mismatch')
        if item.get('name') != FX_NAMES[symbol]:
            raise ValueError(f'morning numbers: FX {symbol}: name mismatch')
        fx_day = _iso_day(item.get('date'), f'{symbol}.date').isoformat()
        fx_prev = _iso_day(item.get('prev_date'), f'{symbol}.prev_date').isoformat()
        if fx_day not in allowed_dates or fx_prev >= fx_day:
            raise ValueError(f'morning numbers: FX {symbol}: invalid dates')
        if expected is not None and (expected.get(('fx', symbol)) is None
                                     or fx_day != expected[('fx', symbol)]['date']):
            raise ValueError(f'morning numbers: FX {symbol}: venue date does not match FOREX')
        close = _number(item.get('close'), f'{symbol}.close')
        prev = _number(item.get('prev'), f'{symbol}.prev')
        _source(item.get('source'), f'{symbol}.source')
        if item.get('change_pct') != _pct(close, prev):
            raise ValueError(f'morning numbers: FX {symbol}: change_pct mismatch')
        if symbol == 'JPY=X' and item.get('fx_cut') != FX_CUT:
            raise ValueError(f'morning numbers: FX {symbol}: fx_cut mismatch')
        if 'fx_cut' in item and item['fx_cut'] != FX_CUT:
            raise ValueError(f'morning numbers: FX {symbol}: fx_cut mismatch')

    contracts = package.get('contracts')
    if not isinstance(contracts, dict):
        raise ValueError('morning numbers: contracts missing')
    if not set(REQUIRED_CONTRACTS) <= set(contracts):
        raise ValueError('morning numbers: required contracts incomplete')
    if not set(contracts) <= set(REQUIRED_CONTRACTS) | set(OPTIONAL_CONTRACTS):
        raise ValueError('morning numbers: unsupported contracts present')
    for root, item in contracts.items():
        if not isinstance(item, dict):
            raise ValueError(f'morning numbers: contract {root}: missing')
        if item.get('id') != CONTRACT_IDS[root] or item.get('root') != root:
            raise ValueError(f'morning numbers: contract {root}: stable ID/root mismatch')
        match = _CONTRACT.fullmatch(str(item.get('symbol')))
        if (match is None or match.group(1) != root
                or match.group(4) != CONTRACT_SUFFIX[root]):
            raise ValueError(f'morning numbers: contract {root}: unsupported symbol')
        month = MONTH_CODES.index(match.group(2)) + 1
        year = 2000 + int(match.group(3))
        if item.get('maturity') != f'{year:04d}-{month:02d}':
            raise ValueError(f'morning numbers: contract {root}: maturity mismatch')
        last = _iso_day(item.get('last_trade'), f'contracts.{root}.last_trade')
        month_start = date(year, month, 1)
        month_end = date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1)
        if not (month_start - timedelta(days=80) <= last <= month_end
                and last > _iso_day(session_day, 'session_day')):
            raise ValueError(f'morning numbers: contract {root}: inconsistent last_trade')


def verify_for_consumer(package: dict, *, issue_day: str, before: str | datetime) -> dict:
    """Availability gate: verified package for the same issue, collected by `before`."""
    verify_package(package)
    if package.get('issue_day') != issue_day:
        raise ValueError(f'morning numbers: package issue_day {package.get("issue_day")!r} '
                         f'!= {issue_day!r}')
    cutoff = before if isinstance(before, datetime) else _timestamp(
        before.replace('Z', '+00:00') if isinstance(before, str) else before, 'before')
    if cutoff.utcoffset() is None:
        raise ValueError('morning numbers: before must be timezone-aware')
    if _timestamp(package['available_at'], 'available_at') > cutoff.astimezone(timezone.utc):
        raise ValueError('morning numbers: package was collected after the consumer cutoff')
    return package


def write_package(package: dict, path: Path) -> Path:
    verify_package(package)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(package, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(temp, path)
    return path


def load_package(path: Path) -> dict:
    package = json.loads(Path(path).read_text(encoding='utf-8'))
    verify_package(package)
    return package


def _pct_text_matches(text, pct_value):
    if not isinstance(text, str):
        return False
    if text == gpct(pct_value):
        return True
    # A tiny negative move rounds to −0,00% in the renderer while the numeric
    # package value is zero; accept either zero sign, not a different value.
    if pct_value == 0 and text in ('+0,00%', '−0,00%', '-0,00%'):
        return True
    return False


def _tile_positions(payload, tile_ids):
    tiles = payload.get('tiles')
    if not isinstance(tiles, list):
        return {}, 'tiles: missing or not a list'
    positions = {}
    problem = None
    for index, tile in enumerate(tiles):
        if isinstance(tile, dict) and isinstance(tile.get('id'), str):
            sid = tile['id']
            if sid in positions:
                problem = f'tile {sid}: duplicate stable ID'
            positions[sid] = index
    if tile_ids:
        for sid, selector in tile_ids.items():
            if sid in positions:
                continue
            if isinstance(selector, int) and not isinstance(selector, bool) and 0 <= selector < len(tiles):
                positions[sid] = selector
            elif isinstance(selector, str):
                found = [i for i, tile in enumerate(tiles)
                         if isinstance(tile, dict) and tile.get('label') == selector]
                if len(found) == 1:
                    positions[sid] = found[0]
                elif len(found) > 1:
                    problem = problem or f'tile {sid}: ambiguous label binding'
            else:
                problem = problem or f'tile {sid}: invalid binding'
    return positions, problem


def verify_payload(payload: dict, package: dict, *, tile_ids=None) -> list[str]:
    """Return mismatches between a built payload and the verified number package.

    Every required output is checked; a missing hero or required tile is a mismatch,
    never silently skipped. Tiles are matched by stable ID (`tile['id']`) or by the
    explicit `tile_ids` mapping stable id -> label/position (never by package-side
    display labels). This function verifies the package gate first and raises
    ValueError if the package itself is not verified.
    """
    verify_package(package)
    out = []
    if not isinstance(payload, dict):
        return ['payload: missing or not an object']
    indices = package['indices']
    rates = package['rates']

    def check_index(label, value, change, symbol):
        row = indices.get(symbol)
        if row is None:
            out.append(f'{label}: missing in package')
            return
        expected = gnum(row['close'])
        if value not in (expected, expected + '%'):
            out.append(f'{label}: value {value!r} != {expected!r}')
        if change and not _pct_text_matches(change, row['change_pct']):
            out.append(f'{label}: change {change!r} != {gpct(row["change_pct"])!r}')

    tiles = payload.get('tiles') if isinstance(payload.get('tiles'), list) else []
    has_stable_ids = any(isinstance(tile, dict) and isinstance(tile.get('id'), str)
                         for tile in tiles)
    stable_mode = has_stable_ids
    if not has_stable_ids and not tile_ids:
        # Legacy archived payloads predate stable tile IDs (from make_daily). Their
        # tile roster is the fixed canonical generator order, independent of display
        # labels; fresh/partially-ID'd payloads must carry stable IDs.
        legacy_positions = {sid: index for index, sid in enumerate(TILE_TARGETS)}
    else:
        legacy_positions = {}
    hero = payload.get('hero')
    if not isinstance(hero, dict):
        out.append('hero: missing')
    else:
        if 'id' in hero and hero.get('id') != HERO_ID:
            out.append(f'hero: stable id {hero.get("id")!r} != {HERO_ID!r}')
        elif stable_mode and hero.get('id') != HERO_ID:
            out.append(f'hero: missing stable id {HERO_ID!r}')
        if not isinstance(hero.get('value'), str):
            out.append('hero: missing value')
        if not isinstance(hero.get('day'), str) or not hero.get('day'):
            out.append('hero: missing day change')
        else:
            check_index('hero', hero.get('value'), hero.get('day'), '^GSPC')

    positions, problem = _tile_positions(payload, tile_ids)
    if problem:
        out.append(problem)
    if legacy_positions:
        positions = {**legacy_positions, **positions}
    for sid, (kind, ident) in TILE_TARGETS.items():
        if sid not in positions:
            out.append(f'tile {sid}: missing (no stable id or explicit binding)')
            continue
        index = positions[sid]
        if not (0 <= index < len(tiles)) or not isinstance(tiles[index], dict):
            out.append(f'tile {sid}: invalid tile')
            continue
        tile = tiles[index]
        label = f'tile {sid}'
        if kind == 'index':
            row = indices.get(ident)
            expected_value = gnum(row['close'])
            if tile.get('value') not in (expected_value, expected_value + '%'):
                out.append(f'{label}: value {tile.get("value")!r} != {expected_value!r}')
            change = tile.get('change')
            if change and not _pct_text_matches(change, row['change_pct']):
                out.append(f'{label}: change {change!r} != {gpct(row["change_pct"])!r}')
        else:
            expected_value = gnum(rates['ten_y']) + '%'
            if tile.get('value') != expected_value:
                out.append(f'{label}: value {tile.get("value")!r} != {expected_value!r}')
            if tile.get('change', '') != '':
                out.append(f'{label}: unexpected 10Y change {tile.get("change")!r}')
    return out


def _parse_before(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError(f'morning numbers: invalid --before timestamp {value!r}') from exc


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Build or verify the morning numbers package.')
    parser.add_argument('--evidence', help='international market-evidence JSON')
    parser.add_argument('--verify', help='verify an existing package JSON')
    parser.add_argument('--out', help='write the built package atomically to this path')
    parser.add_argument('--check-payload', help='payload JSON to check against the package')
    parser.add_argument('--tile-ids', help='JSON mapping stable tile id -> label or position')
    parser.add_argument('--issue', help='issue date for the availability check')
    parser.add_argument('--before', help='ISO consumption cutoff for the availability gate')
    args = parser.parse_args(argv)
    try:
        if args.verify and args.evidence:
            raise ValueError('use either --evidence or --verify, not both')
        if args.verify:
            package = load_package(Path(args.verify))
        elif args.evidence:
            package = build(json.loads(Path(args.evidence).read_text(encoding='utf-8')))
        else:
            raise ValueError('--evidence or --verify is required')
        if args.before:
            verify_for_consumer(package, issue_day=args.issue or package['issue_day'],
                                before=_parse_before(args.before))
        elif args.issue and package.get('issue_day') != args.issue:
            raise ValueError('morning numbers: package issue_day mismatch')
        if args.out:
            write_package(package, Path(args.out))
        if args.check_payload:
            tile_ids = json.loads(args.tile_ids) if args.tile_ids else None
            payload = json.loads(Path(args.check_payload).read_text(encoding='utf-8'))
            mismatches = verify_payload(payload, package, tile_ids=tile_ids)
            if mismatches:
                print('\n'.join(mismatches))
                return 2
        if not args.out and not args.check_payload and args.evidence:
            print(json.dumps(package, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f'morning numbers: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
