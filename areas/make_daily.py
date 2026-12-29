#!/usr/bin/env python3
"""Collect a dated International Markets payload and market evidence (review only).

Run with yfinance and pandas-market-calendars==5.6.1 in the data runtime.
Pass named Yahoo futures contracts and publisher-checked last-trade dates in
inputs['contracts']; required roots BZ/CL/GC/SI, optional ES/NQ/YM for today.
No report rendering, writer, release or delivery is performed here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor

if __package__:
    from . import daily_market as market
    from . import overnight as overnight_rule
    from . import daily_freshness as freshness
else:
    import daily_market as market
    import overnight as overnight_rule
    import daily_freshness as freshness

MarketDataError = market.MarketDataError
closes = market.closes
HERO_ID = 'spx'
TILE_IDS = ('nasdaq-composite', 'dow-jones', 'euro-stoxx-50', 'vix', 'us-10y', 'brent')

INDICES = [('^GSPC', 'S&P 500'), ('^IXIC', 'Nasdaq Composite'), ('^DJI', 'Dow Jones'),
           ('^VIX', 'VIX'), ('^STOXX50E', 'Euro STOXX 50'), ('^GDAXI', 'DAX'),
           ('^FCHI', 'CAC 40'), ('^FTSE', 'FTSE 100')]
ASIA = [('^N225', 'Nikkei 225'), ('^HSI', 'Hang Seng'), ('^KS11', 'Kospi')]
OVERNIGHT_CODES = {'ES': 'fut-es', 'NQ': 'fut-nq', 'YM': 'fut-ym',
                   '^N225': 'asia-nikkei', '^KS11': 'asia-kospi', '^HSI': 'asia-hsi'}
OVERNIGHT_MAX_AGE = 180  # minutes; older snapshots get no code (R1)
COMM = [('BZ', 'Brent'), ('CL', 'WTI'), ('GC', 'Χρυσός'), ('SI', 'Ασήμι')]
FX = [('EURUSD=X', 'EUR/USD', 4), ('JPY=X', 'USD/JPY', 2)]
US_SECT = {'XLB': 'Materials', 'XLC': 'Communication Services', 'XLE': 'Energy', 'XLF': 'Financials',
           'XLI': 'Industrials', 'XLK': 'Technology', 'XLP': 'Consumer Staples', 'XLRE': 'Real Estate',
           'XLU': 'Utilities', 'XLV': 'Health Care', 'XLY': 'Consumer Discretionary'}
EU_SECT = {'EXV3.DE': 'Τεχνολογία', 'EXV1.DE': 'Τράπεζες', 'EXH5.DE': 'Ασφάλειες', 'EXH4.DE': 'Βιομηχανία',
           'EXV4.DE': 'Υγεία', 'EXH9.DE': 'Κοινής ωφέλειας', 'EXH1.DE': 'Ενέργεια',
           'EXV6.DE': 'Βασικοί πόροι', 'EXH8.DE': 'Λιανική', 'EXV9.DE': 'Ταξίδια και αναψυχή'}


# ---------------------------------------------------------------- formatting
def n(v, dp=2):
    txt = f'{v:,.{dp}f}'
    return txt.replace(',', '\u00a7').replace('.', ',').replace('\u00a7', '.')


def p(v):
    sign = '\u2212' if v < 0 else '+'
    return f'{sign}{abs(v):.2f}%'.replace('.', ',')


def pct(cur, prev):
    return (cur / prev - 1) * 100


# ---------------------------------------------------------------- data layer
CASH_CAL = dict.fromkeys(US_SECT, 'NYSE') | dict.fromkeys(EU_SECT, 'XETR') | {
    '^GSPC': 'NYSE', '^IXIC': 'NASDAQ', '^DJI': 'NYSE', '^VIX': 'CBOE_Index_Options',
    '^STOXX50E': 'EUREX', '^GDAXI': 'XETR', '^FCHI': 'XPAR', '^FTSE': 'LSE',
    '^N225': 'JPX', '^HSI': 'XHKG', '^KS11': 'XKRX',
    'EURUSD=X': 'FOREX', 'JPY=X': 'FOREX', 'NVDA': 'NASDAQ',
}
YTD_FILE = Path(__file__).resolve().parents[1] / 'assets/ermis-kit-2026-11-26/omen_ytd_bases_2026.json'
YTD_NAMES = {t: name for t, name in INDICES + ASIA}


def approved_ytd(day, issue=None):
    issue_day = market.iso_day(issue if issue is not None else day)
    if issue_day.year != 2026:
        # The approved file is explicitly 2026-only. Never carry its 2025
        # year-end bases into another year; print '—' until a new file exists.
        return {}
    bases = json.loads(YTD_FILE.read_text(encoding='utf-8'))
    approved = {}
    for symbol, name in YTD_NAMES.items():
        entry = bases.get(name)
        if entry is None or entry['base'] is None:
            continue
        if entry.get('verified') is not True or entry['date'] != market.year_end(CASH_CAL[symbol], issue_day.isoformat()):
            raise MarketDataError(f'{name}: unverified or wrong-year YTD baseline in {YTD_FILE.name}')
        approved[symbol] = {'baseline_close': market.price(entry['base']), 'baseline_date': entry['date']}
    return approved


def ytd_display(symbol, row, bases):
    base = bases.get(symbol)
    return p(pct(row['close'], base['baseline_close'])) if base else '—'


def check_ytd_cell(symbol, row, actual, bases, label):
    if symbol == '^VIX':
        if actual != '—':
            raise MarketDataError(f'{label}: VIX year-to-date is not published; expected —')
        return
    base = bases.get(symbol)
    if base:
        expected = _return(row['close'], base['baseline_close'])
        _cell(actual, expected, label, percent=True, signed=True)
    elif actual != '—':
        raise MarketDataError(f'{label}: missing approved YTD baseline; expected —')
CASH_REQUIRED = [t for t, _ in INDICES] + list(US_SECT) + [t for t, *_ in FX] + ['NVDA']
RATES_CAL = 'SIFMA_US'
RATES_KEYS = {'3M': '3 Mo', '2Y': '2 Yr', '5Y': '5 Yr', '10Y': '10 Yr', '30Y': '30 Yr'}
FRED_RATES = {'3M': 'DGS3MO', '2Y': 'DGS2', '5Y': 'DGS5', '10Y': 'DGS10', '30Y': 'DGS30'}
FRED_RATES_URL = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=' + ','.join(FRED_RATES.values())


def latest_known_curve(treasury: dict, required: str | None = None) -> dict | None:
    """Return the uniform last-known Treasury curve when only the latest required print lags.

    Covered exactly when the missing required dates fall on the most recent required
    session alone and every tenor shares the latest complete row D (D earlier than
    that session) plus the row immediately before D. Returns None when the lag is
    not covered, so callers keep failing closed; a gap is never bridged.
    """
    if not isinstance(treasury, dict):
        return None
    dates = treasury.get('curve_dates')
    if not isinstance(dates, list) or not dates or not all(isinstance(d, str) for d in dates):
        return None
    if required is None:
        required = dates[-1]
    if required != dates[-1]:
        return None
    try:
        session = market.iso_day(required)
    except MarketDataError:
        return None
    gaps = treasury.get('missing_curve')
    if not isinstance(gaps, dict) or not all(isinstance(v, list) for v in gaps.values()):
        return None
    missing = {d for values in gaps.values() for d in values}
    if not missing or not missing <= {required}:
        return None
    rows = treasury.get('rows')
    if not isinstance(rows, dict):
        return None
    full = {d for d, row in rows.items()
            if isinstance(d, str) and isinstance(row, dict) and set(FRED_RATES) <= row.keys()
            and all(isinstance(v, (int, float)) for v in row.values())}
    if not full:
        return None
    known = max(full)
    # A newer partial row (any tenor missing) is not a uniform lag: fail closed.
    if any(isinstance(d, str) and d > known for d in rows):
        return None
    try:
        if not market.iso_day(known) < session:
            return None
    except MarketDataError:
        return None
    older = sorted(d for d in full if d < known)
    if not older:
        return None
    prior = older[-1]
    return {'date': known, 'prev_date': prior,
            'close': {tenor: rows[known][tenor] for tenor in FRED_RATES},
            'prev': {tenor: rows[prior][tenor] for tenor in FRED_RATES}}


def rates_note_text(day):
    """Plain-text Greek footnote for a last-known yield curve (no '|': check_pdf gate)."""
    return (f'Αποδόσεις δημοσίου ΗΠΑ: τελευταία γνωστή τιμή {short_day(day)} από το U.S. Treasury '
            f'(καθυστέρηση δημοσίευσης).')


def cash_pairs(day, cutoff, *, with_baselines):
    tickers = CASH_REQUIRED + list(EU_SECT)
    # Use separate intervals so Yahoo doesn't return ~11 months' worth of bars for every ETF.
    start = str(market.iso_day(day) - timedelta(days=21))
    end = str(market.iso_day(day) + timedelta(days=1))
    # Calendar first: a current-session partial daily bar is not a close.
    for t in CASH_REQUIRED:
        hours, _ = market.session_dates(CASH_CAL[t], day)
        if cutoff < hours['market_close']:
            raise MarketDataError(f'{t}: {day} is not closed')
    data, lows = closes(tickers, start, end)
    basis = approved_ytd(day) if with_baselines else {}

    def select(t):
        row = market.pair(t, CASH_CAL[t], data.get(t, ()), day, cutoff,
                          lows.get(t, ()) if t in ('NVDA', '^GSPC') else ())
        return row | basis.get(t, {})

    session = {t: select(t) for t in CASH_REQUIRED}
    try:
        eu = {t: select(t) for t in EU_SECT}
    except MarketDataError:
        eu = {}  # Whole chart is omitted; never bridge a gap.
    return session, eu


def load_session(day: str, issue: str | None = None):
    """Cash-only compatibility helper. Not a candidate collector or release gate."""
    session, eu = cash_pairs(day, now_athens(), with_baselines=False)
    return session, eu, [day] if eu else [], {}, {}


def treasury_url(year):
    # Treasury moved the CSV to the archive path (verified 2026-12-02).
    return ('https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
            f'daily-treasury-rate-archives/par-yield-curve-rates-{year}.csv')


def csv_rows(url):
    import csv
    from urllib.request import urlopen
    with urlopen(url, timeout=8) as f:
        return list(csv.DictReader(f.read().decode('utf-8-sig').splitlines()))


def monthly_treasury_url(day):
    return ('https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView'
            f'?type=daily_treasury_yield_curve&field_tdr_date_value_month={day[:4]}{day[5:7]}')


def treasury_table(url):
    from bs4 import BeautifulSoup
    from curl_cffi import requests
    response = requests.get(url, impersonate='chrome', http_version='v1', timeout=15)
    response.raise_for_status()
    doc = BeautifulSoup(response.content, 'html.parser')
    # The Treasury table contains non-curve columns, including another 30 YR.
    # Bind to its nominal par curve column IDs, not column positions or casing.
    columns = {'Date': 'tdr-date', '3 Mo': 'bc-3month', '2 Yr': 'bc-2year',
               '5 Yr': 'bc-5year', '10 Yr': 'bc-10year', '30 Yr': 'bc-30year'}
    tables = []
    for table in doc.find_all('table'):
        rows = []
        for row in table.select('tbody tr'):
            values = {label: row.select(f'td[headers~="view-field-{ident}-table-column"]')
                      for label, ident in columns.items()}
            if all(len(cells) == 1 for cells in values.values()):
                rows.append({label: cells[0].get_text(' ', strip=True) for label, cells in values.items()})
        if rows:
            tables.append(rows)
    if len(tables) != 1:
        raise MarketDataError('no unique public Treasury table')
    return tables[0]


def treasury(day, prior):
    """Require both official dates; never substitute an older observation."""
    def get(rows, key_col, keys, date_keys):
        selected = []
        for key in date_keys:
            matches = [row for row in rows if row.get(key_col) == key]
            if len(matches) != 1:
                raise MarketDataError(f'no unique yield curve for {key}')
            curve = {tenor: float(matches[0][col]) for tenor, col in keys.items()}
            if not all(Decimal(str(v)).is_finite() for v in curve.values()):
                raise MarketDataError(f'non-finite yield curve for {key}')
            selected.append(curve)
        return selected

    urls = [treasury_url(year) for year in sorted({day[:4], prior[:4]})]
    try:
        rows = [row for url in urls for row in csv_rows(url)]
        dates = [market.iso_day(d).strftime('%m/%d/%Y') for d in (day, prior)]
        cur, prev = get(rows, 'Date', RATES_KEYS, dates)
        source = urls
    except (OSError, KeyError, TypeError, ValueError):
        monthly = sorted({monthly_treasury_url(d) for d in (day, prior)})
        try:
            rows = [row for url in monthly for row in treasury_table(url)]
            dates = [market.iso_day(d).strftime('%m/%d/%Y') for d in (day, prior)]
            cur, prev = get(rows, 'Date', RATES_KEYS, dates)
            source = monthly
        except (OSError, KeyError, TypeError, ValueError) as table_error:
            try:
                cur, prev = get(csv_rows(FRED_RATES_URL), 'observation_date', FRED_RATES, (day, prior))
                source = [FRED_RATES_URL]
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise MarketDataError(f'Treasury/Fed H.15: exact curve missing on {day} or {prior}: '
                                      f'Treasury table {table_error}; FRED {exc}') from exc
    return {'calendar': RATES_CAL, 'date': day, 'prev_date': prior,
            'close': cur, 'prev': prev, 'sources': source}


def fred(series_id: str):
    import csv, io, urllib.request
    url = f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}'
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=8) as response:
        raw = response.read().decode('utf-8', 'replace')
    out = []
    for rec in csv.DictReader(io.StringIO(raw)):
        val = rec.get(series_id) or ''
        if val not in ('', '.'):
            out.append((rec.get('observation_date') or rec['DATE'], float(val)))
    return out


def oas(day: str):
    try:
        ig = fred('BAMLC0A0CM')
        hy = fred('BAMLH0A0HYM2')
    except Exception:
        return None
    def latest(series):
        past = [r for r in series if r[0] <= day]
        return past[-1] if past else None
    ig_now, hy_now = latest(ig), latest(hy)
    if not ig_now or not hy_now:
        return None
    def prev(series, d):
        # If a weekday is missing, do not bridge it without publisher evidence
        # that there was no scheduled print that day (including holidays).
        target = date.fromisoformat(d) - timedelta(days=1)
        while target.weekday() >= 5:
            target -= timedelta(days=1)
        return next((r for r in series if r[0] == target.isoformat()), None)
    return {'ig': ig_now, 'ig_prev': prev(ig, ig_now[0]), 'hy': hy_now, 'hy_prev': prev(hy, hy_now[0])}


# ---------------------------------------------------------------- composition
def close_watch(label, close, low, unit):
    text = f' κλείσιμο {n(close)}{unit}'
    if low is not None:
        text += f'· χαμηλό συνεδρίασης {n(low)}{unit}'
    return [label, text + '.']


def snapshot_watch(label, obs):
    when = market.timestamp(obs['quote']['time']).astimezone(market.ATHENS).strftime('%H:%M')
    display = ('Κλείσιμο' if obs['status'] == 'closed' else 'Ενδοσυνεδριακά')
    return [label + ':', f' {display} {n(obs["value"])} ({p(pct(obs["value"], obs["prev"]))}) · '
                         f'{when} Αθήνας, Yahoo Finance.']


def _two_completed(calendar, cutoff):
    from daily_data_pull import completed
    pair = completed(calendar, cutoff)
    if len(pair) != 2:
        raise MarketDataError(f'{calendar}: two completed daily-reference sessions required')
    return pair[-2], pair[-1]


def venue_evidence(at, contracts, snapshot, *, snapshots=None, omissions=None):
    """Build review evidence from exact eligible observations, not from provider latest rows."""
    from daily_data_pull import holiday_context
    from daily_dispatch import _curve_only_treasury

    cutoff = market.timestamp(at).astimezone(market.ATHENS)
    issue = cutoff.date().isoformat()
    if market.timestamp(snapshot['started_at']) != market.timestamp(cutoff):
        raise MarketDataError('snapshot clock must match the edition attempt')
    prior_day, day = _two_completed('NYSE', cutoff)
    prior_eu, eu_day = _two_completed('EUREX', cutoff)
    if day >= issue or eu_day >= issue:
        raise MarketDataError('morning edition cannot use an issue-day cash close')
    cfg = _contracts({'contracts': contracts}, market.iso_day(day), cutoff.date())
    bases = approved_ytd(day, issue)

    def row(t):
        symbol = cfg[t]['symbol'] if t in cfg else t
        calendar = market.FUTURE_CAL[t] if t in cfg else CASH_CAL[t]
        prior, current = _two_completed(calendar, cutoff)
        record = snapshot['yahoo'].get(symbol, {})
        if record.get('source') != market.yahoo_source(symbol) or record.get('calendar') != calendar:
            raise MarketDataError(f'{symbol}: missing Yahoo Finance provenance or wrong calendar')
        observations = record['observations']
        if prior not in observations or current not in observations:
            missing = ', '.join(d for d in (prior, current) if d not in observations)
            raise MarketDataError(f'{symbol}: exact Yahoo close missing for {missing}')
        item = {'symbol': symbol, 'source': record['source'], 'calendar': calendar,
                'date': current, 'prev_date': prior, 'close': market.price(observations[current]['close']),
                'prev': market.price(observations[prior]['close'])} | bases.get(t, {})
        if record.get('fallback'):
            used = {d: v for d, v in record['fallback'].items() if d in (prior, current)}
            if used:
                item['fallback'] = used
        if 'fx_cut' in record:
            item.update(fx_cut=record['fx_cut'], vendor_symbol=record.get('vendor_symbol'),
                        fx_windows={d: {k: observations[d].get(k) for k in ('bar_started_at', 'bar_ended_at')}
                                    for d in (prior, current)})
            if 'hourly_evidence_sha256' in record:
                item['hourly_evidence_sha256'] = record['hourly_evidence_sha256']
        if t in cfg:
            item['contract'] = cfg[t]
        if t in ('^GSPC', 'NVDA') and 'low' in observations[current]:
            item['low'] = market.price(observations[current]['low'])
        return item

    session = {t: row(t) for t in CASH_REQUIRED + list(dict(COMM))}
    try:
        eu = {t: row(t) for t in EU_SECT}
    except MarketDataError:
        eu = {}
    prior, current = _two_completed(RATES_CAL, cutoff)
    treasury = snapshot['treasury']
    rows = treasury['rows']
    rates = {'calendar': RATES_CAL, 'date': current, 'prev_date': prior,
             'session_date': current, 'sources': [treasury['source']]}
    _curve_only_treasury({'rates': rates})

    def curve(day):
        return {tenor: rows[day][tenor] for tenor in FRED_RATES}

    try:
        rates['close'] = curve(current)
    except KeyError as exc:
        known = latest_known_curve(treasury, current)
        if known is None:
            raise MarketDataError(f'Treasury: required yield curve missing for {current}') from exc
        # Uniform publication lag: keep the true observation date, never the session.
        rates.update(close=known['close'], date=known['date'], close_date=known['date'],
                     prev=known['prev'], prev_date=known['prev_date'],
                     latest_known=True, session_date=current)
    else:
        try:
            rates['prev'] = curve(prior)
        except KeyError as exc:
            raise MarketDataError(f'Treasury: required yield curve missing for {prior}') from exc
        rates['close_date'] = current
    absent = {t: 'no verified morning snapshot' for t in (*dict(ASIA), *market.US_FUTURES)}
    live = snapshot.get('live')
    if snapshots is None:
        snapshots = live if isinstance(live, dict) else {}
        stored = snapshot.get('live_omissions')
        if omissions is None and isinstance(stored, dict):
            omissions = stored
    venue_dates = {t: {'date': item['date'], 'prev_date': item['prev_date']}
                   for t, item in session.items()}
    venue_dates['RATES'] = {'date': rates['date'], 'prev_date': rates['prev_date'],
                            'session_date': rates['session_date']}
    return {'schema': 1, 'status': 'review_only', 'session_day': day, 'issue_day': issue,
            'collected_at': cutoff.isoformat(), 'calendar_version': market.calendar_version(),
            'venue_dated': True, 'eu_day': eu_day, 'holidays': holiday_context(cutoff),
            'session': session, 'eu_sectors': eu, 'contracts': cfg, 'rates': rates,
            'venue_dates': venue_dates,
            'vix_source': snapshot.get('vix_source'),
            'oas': None, 'snapshots': snapshots, 'snapshot_omissions': absent if omissions is None else omissions}


def _index_labels(evidence):
    """Per-venue group headers/row names; mixed venue dates are stated on each row."""
    session = evidence['session']
    day = short_day(evidence['session_day'])
    eu_day = short_day(evidence.get('eu_day', evidence['session_day']))
    us_symbols = ('^GSPC', '^IXIC', '^DJI', '^VIX')
    eu_symbols = ('^STOXX50E', '^GDAXI', '^FCHI', '^FTSE')
    names = dict(INDICES)

    def dates(symbols):
        return {t: session[t].get('date', evidence['session_day']) for t in symbols}

    us_dates, eu_dates = dates(us_symbols), dates(eu_symbols)
    us_uniform = len(set(us_dates.values())) == 1
    eu_uniform = len(set(eu_dates.values())) == 1
    closed = evidence.get('holidays', {}).get('NYSE')
    us_header = 'ΗΠΑ · ΤΕΛ. ΚΛΕΙΣΙΜΟ' if closed else 'ΗΠΑ · ΚΛΕΙΣΙΜΟ'
    if us_uniform:
        us_header += ' ' + short_day(next(iter(us_dates.values())))
    eu_header = 'ΕΥΡΩΠΗ · ΚΛΕΙΣΙΜΟ'
    if eu_uniform:
        eu_header += ' ' + short_day(next(iter(eu_dates.values())))
    us_names = {t: names[t] + ('' if us_uniform else f' ({short_day(us_dates[t])})')
                for t in us_symbols}
    eu_names = {t: names[t] + ('' if eu_uniform else f' ({short_day(eu_dates[t])})')
                for t in eu_symbols}

    def cover_dates(rows):
        ordered = sorted(set(rows.values()))
        return '+'.join(short_day(item) for item in ordered)

    kicker = f'ΗΠΑ {cover_dates(us_dates)} · ΕΥΡΩΠΗ {cover_dates(eu_dates)}'
    if closed:
        kicker += ' · ΑΡΓΙΑ ΗΠΑ ' + short_day(closed['date'])
    return us_header, eu_header, kicker, us_names, eu_names


def _cash_labels(evidence):
    return _index_labels(evidence)[:3]


def _price_with_date(cell, day):
    return f'{cell} ({short_day(day)})'


def build_payload(evidence, inputs):
    extras = inputs.get('extras') or {}
    dxy = extras.get('dxy')
    day, issue = evidence['session_day'], evidence['issue_day']
    cutoff = market.timestamp(evidence['collected_at']).astimezone(market.ATHENS)
    session, eu = evidence['session'], evidence['eu_sectors']
    snapshots, rates, oas_data = evidence['snapshots'], evidence['rates'], evidence['oas']
    venue_dated = evidence.get('venue_dated') is True
    eu_day = evidence.get('eu_day', day)
    us_group, eu_group, dated_kicker, us_names, eu_names = _index_labels(evidence)
    i = lambda t: session[t]['close']
    d = lambda t: pct(session[t]['close'], session[t]['prev'])
    bases = approved_ytd(day, issue)
    ytd = lambda t: '—' if t == '^VIX' else ytd_display(t, session[t], bases)
    tag = lambda t: session[t]['contract']['symbol'].split('.')[0]
    ndq, spx, dji, nvda_pct = d('^IXIC'), d('^GSPC'), d('^DJI'), d('NVDA')

    us = {US_SECT[k]: pct(v['close'], v['prev']) for k, v in session.items() if k in US_SECT}
    fb_symbols = [t for t, item in session.items() if item.get('fallback')]
    us_sorted = sorted(us.items(), key=lambda kv: -kv[1])
    eu_moves = sorted(((EU_SECT[k], pct(v['close'], v['prev'])) for k, v in eu.items()), key=lambda kv: -kv[1])

    if ndq <= -1.0 and dji > 0:
        headline = (f'Η τεχνολογία γύρισε πίσω: Nasdaq {p(ndq)} και Dow {p(dji)}, '
                    f'με τον S&P 500 {p(spx)}.')
    elif ndq >= 1.0 and spx > 0:
        headline = f'Η τεχνολογία οδήγησε: Nasdaq {p(ndq)} και S&P 500 {p(spx)}.'
    else:
        headline = f'Μεικτή συνεδρίαση: S&P 500 {p(spx)}, Nasdaq {p(ndq)}, Dow {p(dji)}.'

    best, worst = us_sorted[0], us_sorted[-1]
    credit = ''
    if oas_data and oas_data['hy_prev'] and oas_data['hy'][0] == day:
        delta = (oas_data['hy'][1] - oas_data['hy_prev'][1]) * 100
        d_txt = f"{oas_data['hy'][0][8:10]}/{oas_data['hy'][0][5:7]}"
        prev_txt = f"{oas_data['hy_prev'][0][8:10]}/{oas_data['hy_prev'][0][5:7]}"
        if abs(delta) < 0.5:
            credit = (f"Τα περιθώρια high yield διαμορφώθηκαν στο {n(oas_data['hy'][1])}% ({d_txt}), "
                      f"αμετάβλητα έναντι {n(oas_data['hy_prev'][1])}% ({prev_txt}).")
        else:
            verb = 'διευρύνθηκαν' if delta > 0 else 'στένεψαν'
            credit = (f"Τα περιθώρια high yield {verb} {n(abs(delta), 0)} μ.β. στο "
                      f"{n(oas_data['hy'][1])}% ({d_txt}), από {n(oas_data['hy_prev'][1])}% ({prev_txt}).")
    reading = (f"Η συνεδρίαση δεν ήταν ενιαία: {best[0]} {p(best[1])} και {worst[0]} {p(worst[1])}. "
               f"Ο Nasdaq έκλεισε {p(ndq)} και ο Dow {p(dji)}, δηλαδή η κίνηση ήταν περιστροφή μεταξύ τομέων "
               f"και όχι γενική μεταβολή κινδύνου. {credit}").strip()

    rows = [[us_group, '', '', '']]
    for t in ('^GSPC', '^IXIC', '^DJI', '^VIX'):
        rows.append([us_names[t], n(i(t)), p(d(t)), ytd(t)])
    rows.append([eu_group, '', '', ''])
    for t in ('^STOXX50E', '^GDAXI', '^FCHI', '^FTSE'):
        rows.append([eu_names[t], n(i(t)), p(d(t)), ytd(t)])
    groups = [0, 5]
    asia_cov = freshness.asia_coverage(snapshots, issue, cutoff)
    asia_items = asia_cov['items']
    asia_closed = asia_cov['closed']
    asia_live = asia_cov['live']
    if asia_closed:
        groups.append(len(rows))
        rows.append(['ΑΣΙΑ · ΚΛΕΙΣΙΜΟ ' + short_day(issue), '', '', ''])
        rows += [[item['name'], n(item['value']), p(item['pct']),
                  ytd_display(item['symbol'], {'close': item['value']}, bases)]
                 for item in asia_closed]

    comm_rows = [['ΠΕΤΡΕΛΑΙΟ · ΣΥΜΒΟΛΑΙΑ ($/ΒΑΡΕΛΙ)', '', '', '']]
    for t, name in COMM[:2]:
        comm_rows.append([f'{name} ({tag(t)})', n(i(t)), n(session[t]['prev']), p(d(t))])
    comm_rows.append(['ΠΟΛΥΤΙΜΑ ΜΕΤΑΛΛΑ ($/ΟΥΓΓΙΑ)', '', '', ''])
    for t, name in COMM[2:]:
        comm_rows.append([f'{name} ({tag(t)})', n(i(t)), n(session[t]['prev']), p(d(t))])
    comm_rows.append(['ΣΥΝΑΛΛΑΓΜΑ', '', '', ''])
    for t, name, dp in FX:
        v = session[t]
        comm_rows.append([name, n(v['close'], dp), n(v['prev'], dp), p(pct(v['close'], v['prev']))])
    if dxy:
        comm_rows.append(['Δείκτης δολαρίου DXY', n(dxy['close']), n(dxy['prev']),
                          p(pct(dxy['close'], dxy['prev']))])
    comm_rows.append(['ΑΠΟΔΟΣΕΙΣ ΑΜΕΡΙΚΑΝΟΥ ΔΗΜΟΣΙΟΥ', '', '', ''])
    rep, pri = rates['close'], rates['prev']
    for tenor, key in (('2ετές', '2Y'), ('10ετές', '10Y'), ('30ετές', '30Y')):
        chg = (rep[key] - pri[key]) * 100
        cell = '0 μ.β.' if abs(chg) < 0.5 else f'{"\u2212" if chg < 0 else "+"}{abs(chg):.0f} μ.β.'
        comm_rows.append([tenor, f'{n(rep[key])}%', f'{n(pri[key])}%', cell])
    cgroups = [0, 3, 6, 10] if dxy else [0, 3, 6, 9]
    if venue_dated:
        quotes = [(session[t]['date'], session[t]['prev_date']) for t, _ in COMM]
        quotes += [(session[t]['date'], session[t]['prev_date']) for t, *_ in FX]
        if dxy:
            quotes += [(dxy['date'], dxy['prev_date'])]
        quotes += [(rates['date'], rates['prev_date'])] * 3
        for row, (current, prior) in zip((r for r in comm_rows if r[1]), quotes, strict=True):
            row[1] = _price_with_date(row[1], current)
            row[2] = _price_with_date(row[2], prior)
    if oas_data:
        cgroups.append(len(comm_rows))
        comm_rows.append(['ΠΕΡΙΘΩΡΙΑ ΕΤΑΙΡΙΚΩΝ ΟΜΟΛΟΓΩΝ (OAS)', '', '', ''])
        for label, key in (('ΗΠΑ · επενδυτικής βαθμίδας', 'ig'), ('ΗΠΑ · high yield', 'hy')):
            now, before = oas_data[key], oas_data[key + '_prev']
            chg = (now[1] - before[1]) * 100 if before else None
            cell = ('—' if chg is None else '0 μ.β.' if abs(chg) < 0.5 else
                    f'{"\u2212" if chg < 0 else "+"}{abs(chg):.0f} μ.β.')
            comm_rows.append([label, f'{n(now[1])}% ({now[0][8:10]}/{now[0][5:7]})',
                              f'{n(before[1])}% ({before[0][8:10]}/{before[0][5:7]})' if before else '—', cell])

    spx_level = i('^GSPC')
    spx_day_low = {}
    if 'low' in session['^GSPC']:
        low, prior_close = session['^GSPC']['low'], session['^GSPC']['prev']
        spx_day_low = {'value': low, 'prior_close': prior_close,
                       'pct': pct(low, prior_close)}
    watch = [snapshot_watch(item['name'], snapshots[item['symbol']]) for item in asia_live]
    watch += [snapshot_watch(f'{name} ({tag})', snapshots[t])
              for t, name in market.US_FUTURES.items() if t in snapshots
              for tag in [snapshots[t]['symbol'].split('.')[0]]]
    watch += [close_watch('Nvidia:', i('NVDA'), session['NVDA'].get('low'), ' $'),
              close_watch('S&P 500:', spx_level, session['^GSPC'].get('low'), ' μονάδες')]

    overnight = []
    quote_names = dict(ASIA) | market.US_FUTURES
    valid_asia = {item['symbol'] for item in asia_items}
    for ticker, code in OVERNIGHT_CODES.items():
        obs = snapshots.get(ticker)
        if (not obs or obs.get('status') not in ('live', 'closed')
                or obs.get('value') is None or obs.get('prev') is None):
            continue
        if ticker in freshness.ASIA_BY_SYMBOL and ticker not in valid_asia:
            continue
        quoted = market.timestamp(obs['quote']['time']).astimezone(market.ATHENS)
        age = max(0.0, (cutoff - quoted).total_seconds() / 60)
        if ticker not in quote_names:
            continue
        overnight.append({'code': code, 'label': quote_names[ticker],
                          'value': obs['value'], 'prev': obs['prev'],
                          'pct': round(pct(obs['value'], obs['prev']), 2),
                          'time': quoted.strftime('%H:%M'), 'status': obs['status'],
                          'age_min': round(age, 1)})
    # Deterministic pre-writing selection (A3): Asia >=1%, ES/YM >=0.5%, NQ >=0.6%.
    overnight_movers = overnight_rule.select({'overnight': overnight})['required']

    econ = inputs.get('econ', [])
    econ_block = extras.get('econ')
    econ_groups = []
    if econ_block:
        econ = []
        for group in econ_block['groups']:
            econ_groups.append(len(econ))
            econ.append([group['label'], '', '', '', '', ''])
            econ.extend([[r['name'], r['period'], r['prior'], r['cons'], r['actual'], r['unit']]
                         for r in group['rows']])
    dxy = extras.get('dxy')
    forward = extras.get('forward') or {}
    payload = {
        'issue_date': issue, 'report_date': day, 'compile_time': cutoff.strftime('%H:%M'),
        'masthead_date': gr_date(market.iso_day(issue)),
        'kicker': 'ΣΥΝΕΔΡΙΑΣΗ ' + upper_gr(gr_weekday(datetime.fromisoformat(day + 'T00:00'))) +
                  ' ' + day[8:10] + '/' + day[5:7] + ' · ΗΠΑ ΚΑΙ ΕΥΡΩΠΗ',
        'compile_line': f'ΣΥΝΤΑΞΗ {cutoff.strftime("%H:%M")} ΩΡΑ ΑΘΗΝΑΣ',
        'theme_label': 'ΤΟ ΘΕΜΑ ΤΗΣ ΗΜΕΡΑΣ',
        'headline': headline,
        'reading': [['Η ΑΝΑΓΝΩΣΗ ΜΑΣ.', reading]],
        'hero': {'id': 'spx', 'value': n(spx_level), 'day': p(spx), 'day_colour': 'green' if spx >= 0 else 'red',
                 'label': 'S&P 500 · ' + upper_gr(gr_weekday(datetime.fromisoformat(day + 'T00:00'))) + ' ' + day[8:10] + '/' + day[5:7],
                 'ytd': ytd('^GSPC'), 'third_value': p(nvda_pct),
                 'third_label': 'NVIDIA'},
        'tiles': [
            {'id': 'nasdaq-composite', 'label': 'NASDAQ COMPOSITE', 'value': n(i('^IXIC')), 'change': p(ndq),
             'colour': 'green' if ndq >= 0 else 'red',
             'note': f'Nvidia {p(nvda_pct)} · {best[0]} {p(best[1])}',
             'rule': 'green' if ndq >= 0 else 'red'},
            {'id': 'dow-jones', 'label': 'DOW JONES', 'value': n(i('^DJI')), 'change': p(d('^DJI')),
             'colour': 'green' if d('^DJI') >= 0 else 'red',
             'note': f'Από αρχές έτους {ytd("^DJI")}',
             'rule': 'green' if d('^DJI') >= 0 else 'red'},
            {'id': 'euro-stoxx-50', 'label': 'EURO STOXX 50', 'value': n(i('^STOXX50E')), 'change': p(d('^STOXX50E')),
             'colour': 'green' if d('^STOXX50E') >= 0 else 'red',
             'note': f'Από αρχές έτους {ytd("^STOXX50E")} · DAX {p(d("^GDAXI"))}',
             'rule': 'green' if d('^STOXX50E') >= 0 else 'red'},
            {'id': 'vix', 'label': 'VIX', 'value': n(i('^VIX')), 'change': p(d('^VIX')),
             'colour': 'green' if d('^VIX') <= 0 else 'red',
             'note': f'Από {n(session["^VIX"]["prev"])} στις {session["^VIX"]["prev_date"][8:10]}/{session["^VIX"]["prev_date"][5:7]}',
             'rule': None},
            {'id': 'us-10y', 'label': 'ΑΜΕΡΙΚΑΝΙΚΟ 10ΕΤΕΣ', 'value': f'{n(rep["10Y"])}%', 'change': '', 'colour': '',
             'note': f'Από {n(pri["10Y"])}% · 10Ε–2Ε: {n((rep["10Y"] - rep["2Y"]) * 100, 0)} μ.β.', 'rule': None},
            {'id': 'brent', 'label': f'BRENT · {tag("BZ")}', 'value': f'{n(i("BZ"))} $', 'change': p(d('BZ')),
             'colour': 'green' if d('BZ') >= 0 else 'red',
             'note': f'WTI ({tag("CL")}) {n(i("CL"))} $ ({p(d("CL"))})',
             'rule': 'green' if d('BZ') >= 0 else 'red'},
        ],
        'watch': watch,
        'overnight': overnight,
        'overnight_movers': [{'code': row['code'], 'label': row['label'], 'pct': row['pct'],
                             'time': row.get('time'), 'status': row.get('status'),
                             'age_min': row.get('age_min', 0),
                             'threshold': row.get('threshold')}
                            for row in overnight_movers],
        'us_head': 'Οι δείκτες της Wall Street',
        'us_paras': [
            f'Ο S&P 500 έκλεισε στις {n(spx_level)} μονάδες ({p(spx)}), ο Nasdaq στις {n(i("^IXIC"))} ({p(ndq)}) '
            f'και ο Dow στις {n(i("^DJI"))} ({p(dji)}). Ο VIX έκλεισε στις {n(i("^VIX"))} μονάδες ({p(d("^VIX"))}).',
            f'Η κίνηση ήταν περιστροφή: {best[0]} {p(best[1])} και {worst[0]} {p(worst[1])}. '
            f'Στη σύνθεση της ημέρας, {", ".join(f"{k} {p(v)}" for k, v in us_sorted[1:4])}.'],
        'sectors_us': [[k, round(v, 2)] for k, v in us_sorted],
        'sectors_eu': [[k, round(v, 2)] for k, v in eu_moves],
        'index_rows': rows, 'index_groups': groups,
        'index_source': 'Yahoo Finance (κλεισίματα)' +
                        ((' · Κλεισίματα που έλειπαν από το Yahoo: CNBC (προηγούμενο κλείσιμο, '
                          'πηγή χρηματιστηρίου) για ' + ', '.join(fb_symbols)) if fb_symbols else '') +
                        ('· VIX: CBOE (VIX History CSV)' if evidence.get('vix_source') == 'CBOE' else '') +
                        '. Από αρχές έτους: επίσημη βάση μόνο όπου έχει εγκριθεί. '
                        'Η παύλα δηλώνει ότι δεν υπάρχει ακόμη εγκεκριμένη βάση.',
        'eu_head': f'Η συνεδρίαση στην Ευρώπη: Euro STOXX 50 {p(d("^STOXX50E"))}',
        'eu_para': f'Ο Euro STOXX 50 έκλεισε στις {n(i("^STOXX50E"))} μονάδες ({p(d("^STOXX50E"))}) και ο DAX '
                   f'στις {n(i("^GDAXI"))} ({p(d("^GDAXI"))}). Ο CAC 40 έκλεισε {p(d("^FCHI"))} και ο FTSE 100 '
                   f'{p(d("^FTSE"))}.',
        'econ': econ, 'econ_groups': econ_groups,
        'econ_head': (econ_block or {}).get('head', ''),
        'econ_para': (econ_block or {}).get('para', ''),
        'econ_source': ('Πηγές: ' + ' · '.join(econ_block['sources']) + '.') if econ_block else inputs.get('econ_source', ''),
        'forward_rows': forward.get('rows', []),
        'forward_source': ('Πηγές: ' + ' · '.join(forward['sources']) + '.') if forward.get('rows') else '',
        'comm_head': 'Η συνεδρίαση σε πετρέλαιο και μέταλλα',
        'comm_para': f'Το Brent έκλεισε στα {n(i("BZ"))} $ ({p(d("BZ"))}) και το WTI στα {n(i("CL"))} $ '
                     f'({p(d("CL"))}). Ο χρυσός έκλεισε στα {n(i("GC"))} $ ({p(d("GC"))}) και το ασήμι '
                     f'στα {n(i("SI"))} $ ({p(d("SI"))}).',
        'comm_rows': comm_rows, 'comm_groups': cgroups,
        'comm_close_label': 'Κλείσιμο ' + day[8:10] + '/' + day[5:7],
        'comm_prev_label': 'Προηγ. ' + short_day(rates['prev_date']),
        'comm_source': 'Yahoo Finance (συμβόλαια, συνάλλαγμα· FX 16:00 Νέας Υόρκης), ' +
                       ('Fed H.15 μέσω FRED (αποδόσεις).' if rates['sources'] == [FRED_RATES_URL]
                        else 'U.S. Treasury (αποδόσεις).') + (' FRED/ICE BofA (περιθώρια).' if oas_data else ''),
        'rates_note': rates_note_text(rates['date']) if rates.get('latest_known') is True else '',
        'spx_day_low': spx_day_low,
        'disclosure': DISCLOSURE,
        'data_line': f'Χρόνος δεδομένων: κλεισίματα {day[8:10]}/{day[5:7]}/{day[:4]}.',
        'sector_us_caption': f'Κλάδοι S&P 500 — μεταβολή ημέρας {day[8:10]}/{day[5:7]}',
        'sector_eu_caption': f'Κλάδοι STOXX Europe 600 — μεταβολή {day[8:10]}/{day[5:7]}' if eu else '',
        'sector_us_source': 'Yahoo Finance, ETF κλάδων SPDR. Ταξινόμηση από την καλύτερη στη χειρότερη.',
        'sector_eu_source': 'Yahoo Finance, ETF κλάδων iShares STOXX Europe 600 (Xetra). Τα ETF είναι προσέγγιση '
                            'των κλαδικών δεικτών.',
        'asia_present': bool(asia_closed),
        'asia_items': asia_items,
        'asia_para': freshness.asia_paragraph(asia_items),
    }
    if venue_dated:
        payload['cash_dates'] = {'us': day, 'eu': eu_day}
        payload['venue_dates'] = {
            t: {'date': row['date'], 'prev_date': row['prev_date']}
            for t, row in session.items()}
        payload['venue_dates']['RATES'] = {
            'date': rates['date'], 'prev_date': rates['prev_date'],
            'session_date': rates.get('session_date', rates['date'])}
        payload['kicker'] = dated_kicker + ((' · ΑΣΙΑ ' + short_day(issue)) if asia_items else '')
        payload['comm_close_label'], payload['comm_prev_label'] = 'Κλείσιμο', 'Προηγ.'
        fx_label = 'FX 16:00 Νέας Υόρκης'
        payload['comm_source'] = f'Yahoo Finance (συμβόλαια, συνάλλαγμα· {fx_label}) · U.S. Treasury (αποδόσεις).'
        if dxy:
            payload['comm_source'] += (' DXY: Yahoo Finance' +
                                       (f', υψηλό από {dxy["high_since"]}' if dxy.get('high_since') else '') + '.')
        notes = evidence['holidays']
        if 'SIFMA_US' in notes:
            payload['comm_source'] += ' Ομόλογα ΗΠΑ: αργία ' + short_day(notes['SIFMA_US']['date']) + '.'
        if notes.get('CME Globex Equity', {}).get('status') == 'no_settlement':
            payload['comm_source'] += ' CME: χωρίς ημερήσιο διακανονισμό ' + short_day(notes['CME Globex Equity']['date']) + '.'

        def date_summary(symbols):
            by_date = {}
            for t in symbols:
                by_date.setdefault(session[t]['date'], []).append(dict(INDICES)[t])
            if len(by_date) == 1:
                return short_day(next(iter(by_date)))
            return ', '.join(f'{short_day(d)}: {"/".join(names)}'
                             for d, names in sorted(by_date.items()))

        payload['data_line'] = (f'Κλεισίματα: ΗΠΑ {date_summary(("^GSPC", "^IXIC", "^DJI", "^VIX"))} · '
                                f'Ευρώπη {date_summary(("^STOXX50E", "^GDAXI", "^FCHI", "^FTSE"))}.')
        if asia_items:
            payload['data_line'] += ' ' + freshness.asia_data_note(asia_items, issue)
        if any(t in snapshots and snapshots[t]['status'] == 'live' for t in market.US_FUTURES):
            payload['data_line'] += ' Futures: τιμή και ώρα λήψης στη ζώνη παρακολούθησης.'
        payload['data_line'] += ' Οι μεταβολές αφορούν τις αναγραφόμενες συνεδριάσεις.'
        eu_sector_day = next(iter(eu.values()))['date'] if eu else eu_day
        payload['sector_eu_caption'] = (f'Κλάδοι STOXX Europe 600 — μεταβολή '
                                        f'{short_day(eu_sector_day)}' if eu else '')
    half_note = freshness.half_day_note(payload)
    if half_note:
        payload['data_line'] += ' ' + half_note
    payload['half_days'] = freshness.half_days(payload)
    fresh_assessment = freshness.assess_payload(payload)
    if fresh_assessment['holiday_gap']:
        fresh_lead = freshness.fresh_headline(payload)
        if fresh_lead:
            payload['headline'] = fresh_lead
    payload['freshness'] = freshness.payload_summary(payload)
    return payload


def upper_gr(text):
    """Greek uppercase without accents (ΣΥΝΕΔΡΙΑΣΗ ΤΡΙΤΗ, not ΤΡΊΤΗ)."""
    table = str.maketrans('άέήίόύώϊϋΐΰ', 'αεηιουωιυιυ')
    return text.translate(table).upper()


def now_athens():
    return datetime.now(market.ATHENS)


def short_day(day):
    return market.iso_day(day).strftime('%d/%m')


def gr_weekday(dt):
    return ('Δευτέρα', 'Τρίτη', 'Τετάρτη', 'Πέμπτη', 'Παρασκευή', 'Σάββατο', 'Κυριακή')[dt.weekday()]


def gr_date(dt):
    months = ('Ιανουαρίου', 'Φεβρουαρίου', 'Μαρτίου', 'Απριλίου', 'Μαΐου', 'Ιουνίου', 'Ιουλίου',
              'Αυγούστου', 'Σεπτεμβρίου', 'Οκτωβρίου', 'Νοεμβρίου', 'Δεκεμβρίου')
    return f'{gr_weekday(dt)} {dt.day} {months[dt.month - 1]} {dt.year}'


DISCLOSURE = ('Σημαντική γνωστοποίηση. Το παρόν έχει αποκλειστικά ενημερωτικό χαρακτήρα και δεν αποτελεί '
              'επενδυτική συμβουλή, επενδυτική έρευνα ή σύσταση αγοράς ή πώλησης χρηματοπιστωτικών μέσων. Δεν '
              'λαμβάνει υπόψη τους επενδυτικούς στόχους, την οικονομική κατάσταση ή το επενδυτικό προφίλ του '
              'παραλήπτη. Οι αποδόσεις του παρελθόντος δεν αποτελούν ένδειξη μελλοντικών αποδόσεων. Οι επενδύσεις '
              'ενέχουν κινδύνους, συμπεριλαμβανομένης της απώλειας κεφαλαίου, και οι επενδύσεις σε ξένο νόμισμα '
              'επηρεάζονται από τη συναλλαγματική ισοτιμία. Οι απόψεις αντικατοπτρίζουν την εκτίμηση της Omen '
              'Finance κατά την ημερομηνία σύνταξης και μπορεί να αλλάξουν χωρίς ειδοποίηση. Η Omen Finance ενεργεί '
              'ως συνδεδεμένος αντιπρόσωπος της Merit ΑΕΠΕΥ. Η αναδιανομή επιτρέπεται μόνο αυτούσια.')


def _contracts(inputs, day, issue):
    configured = inputs.get('contracts', {})
    if not isinstance(configured, dict) or set(configured) - set(market.FUTURE_CAL):
        raise MarketDataError('contracts must be a mapping keyed by BZ/CL/GC/SI or ES/NQ/YM')
    return {t: market.resolve_contract(t, configured.get(t), day) for t, _ in COMM} | {
        t: market.resolve_contract(t, configured[t], issue)
        for t in market.US_FUTURES if t in configured}


def _snapshots(issue, contracts, cutoff):
    entries = [(t, t, CASH_CAL[t]) for t, _ in ASIA] + [
        (t, contracts[t]['symbol'], market.FUTURE_CAL[t]) for t in market.US_FUTURES if t in contracts]
    missing = {t: 'no named contract configured' for t in market.US_FUTURES if t not in contracts}
    if cutoff.astimezone(market.ATHENS).date() != market.iso_day(issue):
        return {}, {t: 'historical issue; no same-day live snapshot' for t in (*dict(ASIA), *market.US_FUTURES)}
    data, _ = closes([s for _, s, _ in entries], str(market.iso_day(issue) - timedelta(days=21)),
                     str(market.iso_day(issue) + timedelta(days=1)))

    def fetch(entry):
        t, symbol, calendar = entry
        try:
            # Capture after fetching the quote; do not treat fetch time as quote time.
            quote = market.yahoo_quote(symbol)
            checked = now_athens().astimezone(market.timezone.utc)
            return t, market.snapshot(symbol, calendar, issue, checked, quote,
                                      data.get(symbol, ()), future=t in market.US_FUTURES), None
        except (OSError, KeyError, TypeError, ValueError) as exc:
            return t, None, str(exc)

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(fetch, entries))
    missing.update({t: error for t, obs, error in rows if obs is None})
    return {t: obs for t, obs, _ in rows if obs is not None}, missing


def _validate_dates(evidence):
    day, issue = evidence['session_day'], evidence['issue_day']
    cutoff = market.timestamp(evidence['collected_at'])
    if not market.iso_day(day) <= market.iso_day(issue) <= cutoff.astimezone(market.ATHENS).date():
        raise MarketDataError('expected session day <= issue day <= Athens collection day')
    if evidence['schema'] != 1 or evidence['calendar_version'] != market.calendar_version():
        raise MarketDataError('market evidence schema or calendar version mismatch')
    contracts = _contracts(evidence, market.iso_day(day), market.iso_day(issue))
    session, eu = evidence['session'], evidence['eu_sectors']
    if set(session) != set(CASH_REQUIRED) | dict(COMM).keys() or (eu and set(eu) != set(EU_SECT)):
        raise MarketDataError('incomplete or unexpected market row set')
    bases = approved_ytd(day, issue)
    venue_dated = evidence.get('venue_dated') is True
    if venue_dated:
        from daily_data_pull import completed, holiday_context
        from daily_dispatch import _curve_only_treasury

        def eligible(calendar):
            pair = completed(calendar, cutoff)
            if len(pair) != 2:
                raise MarketDataError(f'{calendar}: two completed daily-reference sessions required')
            return pair[-2], pair[-1]

        if (issue != cutoff.astimezone(market.ATHENS).date().isoformat() or day >= issue
                or day != eligible('NYSE')[-1]
                or evidence.get('eu_day') != eligible('EUREX')[-1]
                or evidence.get('holidays') != holiday_context(cutoff)):
            raise MarketDataError('regional or holiday dates do not match calendars')
        _curve_only_treasury(evidence)

    def expected_pair(calendar):
        if venue_dated:
            prior, current = eligible(calendar)
        else:
            current = day
            _, prior = market.session_dates(calendar, day)
        return current, prior

    for t, row in (session | eu).items():
        cfg = contracts.get(t)
        calendar = market.FUTURE_CAL[t] if cfg else CASH_CAL[t]
        current, prior = expected_pair(calendar)
        hours, _ = market.session_dates(calendar, current)
        symbol = cfg['symbol'] if cfg else t
        if (row['calendar'], row['date'], row['prev_date'], row['symbol'], row.get('contract'), row['source']) != (
                calendar, current, prior, symbol, cfg, market.yahoo_source(symbol)) or cutoff < hours['market_close']:
            raise MarketDataError(f'{t}: observation date/calendar/contract mismatch')
        if venue_dated and t == 'JPY=X' and 'fx_cut' not in row:
            raise MarketDataError(f'{t}: missing USD/JPY cutoff evidence')
        if 'fx_cut' in row:
            windows = row.get('fx_windows')
            if (not venue_dated or t not in market.FX_ALIASES or row['fx_cut'] != market.FX_NY_CUT
                    or row.get('vendor_symbol') not in market.FX_ALIASES[t]
                    or not isinstance(windows, dict) or set(windows) != {current, prior}):
                raise MarketDataError(f'{t}: invalid USD/JPY cutoff evidence')
            for observed_day, window in windows.items():
                expected = market.ny_1600_window(observed_day)
                if (not isinstance(window, dict)
                        or (market.timestamp(window.get('bar_started_at')), market.timestamp(window.get('bar_ended_at'))) != expected
                        or expected[1] > cutoff):
                    raise MarketDataError(f'{t}: wrong New York 16:00 bar for {observed_day}')
        market.price(row['close'])
        market.price(row['prev'])
        if {k: row[k] for k in ('baseline_close', 'baseline_date') if k in row} != bases.get(t, {}):
            raise MarketDataError(f'{t}: wrong or unapproved YTD baseline')
        if 'low' in row and (t not in ('^GSPC', 'NVDA') or market.price(row['low']) > row['close']):
            raise MarketDataError(f'{t}: invalid low')
    rates = evidence['rates']
    current, prior = expected_pair(RATES_CAL)
    hours, _ = market.session_dates(RATES_CAL, current)
    sources = [treasury_url(y) for y in sorted({day[:4], prior[:4]})]
    monthly = sorted({monthly_treasury_url(d) for d in (day, prior)})
    latest_known = rates.get('latest_known') is True if isinstance(rates, dict) else False
    if latest_known:
        # A uniform Treasury lag publishes the true observation date, never the session.
        dated = (rates.get('session_date'), rates.get('date'), rates.get('close_date'))
        try:
            observed, before = market.iso_day(dated[1]), market.iso_day(rates.get('prev_date'))
            dated_ok = (venue_dated and dated[0] == current and dated[1] == dated[2]
                        and before < observed < market.iso_day(current))
        except (MarketDataError, TypeError):
            dated_ok = False
        if (rates.get('calendar') != RATES_CAL or not dated_ok
                or (not venue_dated and rates.get('sources') not in ([FRED_RATES_URL], sources, monthly))):
            raise MarketDataError('Treasury curve date/calendar/source mismatch')
    elif ((rates['calendar'], rates['date'], rates['prev_date']) != (RATES_CAL, current, prior)
            or rates.get('session_date', current) != current
            or rates.get('close_date', current) != current
            or (not venue_dated and rates['sources'] not in ([FRED_RATES_URL], sources, monthly))):
        raise MarketDataError('Treasury curve date/calendar/source mismatch')
    if cutoff < hours['market_close']:
        raise MarketDataError('Treasury curve date/calendar/source mismatch')
    for side in ('close', 'prev'):
        if set(rates[side]) != set(RATES_KEYS) or not all(_decimal(v).is_finite() for v in rates[side].values()):
            raise MarketDataError('incomplete Treasury curve')
    if not venue_dated:
        for t in dict(COMM).keys() | {t for t, *_ in FX}:
            if session[t]['prev_date'] != prior:
                raise MarketDataError(f'{t}: previous session {session[t]["prev_date"]} cannot share table header {prior}')
    snapshots, missing = evidence['snapshots'], evidence['snapshot_omissions']
    if set(snapshots) & set(missing) or set(snapshots) | set(missing) != dict(ASIA).keys() | market.US_FUTURES.keys():
        raise MarketDataError('unknown or unaccounted-for current-day observation')
    for t, row in snapshots.items():
        future = t in market.US_FUTURES
        symbol = contracts[t]['symbol'] if future else t
        calendar = market.FUTURE_CAL[t] if future else CASH_CAL[t]
        expected = market.snapshot(symbol, calendar, issue, cutoff, row['quote'],
                                   [(row['prev_date'], row['prev']), (row['date'], row['value'])], future=future)
        if issue != str(cutoff.astimezone(market.ATHENS).date()) or row != expected:
            raise MarketDataError(f'{t}: invalid current-day snapshot')


def _decimal(value):
    return Decimal(str(value))


def _return(current, previous):
    c, p = _decimal(current), _decimal(previous)
    return (c - p) * 100 / p


def _cell(actual, expected, field, *, dp=2, percent=False, signed=False, unit=''):
    """Parse the actual rendered payload cell, not the builder's intermediate percentages."""
    if isinstance(actual, str):
        pattern = (r'([+−-])' if signed else r'([−-]?)') + r'([0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)'
        if dp:
            pattern += rf'(,[0-9]{{{dp}}})'
        suffix = ('%' if percent else '') + unit
        match = re.fullmatch(pattern + re.escape(suffix), actual)
        if not match:
            raise MarketDataError(f'{field}: malformed display value {actual!r}')
        sign, whole, *fraction = match.groups()
        actual = ('-' if sign in ('−', '-') else '') + whole.replace('.', '') + ''.join(fraction).replace(',', '.')
    elif isinstance(actual, bool) or not isinstance(actual, (int, float)):
        raise MarketDataError(f'{field}: invalid numeric display {actual!r}')
    value = _decimal(actual)
    tolerance = Decimal('0.02') if percent or signed else Decimal(5).scaleb(-dp - 1)
    if not value.is_finite() or abs(value - _decimal(expected)) > tolerance:
        raise MarketDataError(f'{field}: displayed {value}, expected {expected}')
    # Magnitude tolerance is not permission to print a move in the wrong direction.
    if signed and value and expected and (value > 0) != (expected > 0):
        raise MarketDataError(f'{field}: wrong sign')


def _shown_change(actual, row, field):
    _cell(actual, _return(row['close'], row['prev']), field, percent=True, signed=True)


def _table(payload, key, expected, groups):
    rows = payload[key + '_rows']
    if (payload[key + '_groups'] != list(groups) or len(rows) != len(expected) or
            any(len(row) != 4 or row[0] != name for row, name in zip(rows, expected)) or
            any(rows[idx][1:] != ['', '', ''] for idx in groups)):
        raise MarketDataError(f'{key}: missing, unexpected or mislabeled table rows/groups')
    return {row[0]: row[1:] for idx, row in enumerate(rows) if idx not in groups}


def _validate_display(payload, evidence):
    day, issue = evidence['session_day'], evidence['issue_day']
    session, eu, rates = evidence['session'], evidence['eu_sectors'], evidence['rates']
    snapshots, oas_data = evidence['snapshots'], evidence['oas']
    cutoff = market.timestamp(evidence['collected_at']).astimezone(market.ATHENS)
    venue_dated = evidence.get('venue_dated') is True
    us, europe, kicker, us_names, eu_names = _index_labels(evidence)
    columns = ('Κλείσιμο', 'Προηγ.') if venue_dated else (
        'Κλείσιμο ' + short_day(day), 'Προηγ. ' + short_day(rates['prev_date']))
    if (payload['issue_date'], payload['report_date'], payload['comm_close_label'], payload['comm_prev_label']) != (
            issue, day, *columns):
        raise MarketDataError('display dates do not match evidence')
    if ('USD/JPY 00:00 Αθήνας' in payload['comm_source'] or
            (session['JPY=X'].get('fx_cut') == market.JPY_NY_CUT and
             'FX 16:00 Νέας Υόρκης' not in payload['comm_source'])):
        raise MarketDataError('displayed USD/JPY cutoff does not match evidence')
    asia_cov = freshness.asia_coverage(snapshots, issue, cutoff)
    asia_items = asia_cov['items']
    asia = [(item['symbol'], item['name']) for item in asia_cov['closed']]
    if 'asia_items' in payload:
        if payload.get('asia_items') != asia_items:
            raise MarketDataError('Asia observations do not match validated same-day snapshots')
    elif asia_items:
        raise MarketDataError('Asia observations do not match validated same-day snapshots')
    expected_asia_para = freshness.asia_paragraph(asia_items)
    if payload.get('asia_para') != expected_asia_para and (asia_items or payload.get('asia_para')):
        raise MarketDataError('Asia paragraph does not match validated observations')
    if venue_dated and payload.get('cash_dates') != {'us': day, 'eu': evidence['eu_day']}:
        raise MarketDataError('display regional dates or holiday do not match evidence')
    if venue_dated:
        expected_venue_dates = {
            t: {'date': row['date'], 'prev_date': row['prev_date']}
            for t, row in session.items()}
        expected_venue_dates['RATES'] = {
            'date': rates['date'], 'prev_date': rates['prev_date'],
            'session_date': rates.get('session_date', rates['date'])}
        if (('venue_dates' in evidence or 'venue_dates' in payload)
                and payload.get('venue_dates') != expected_venue_dates):
            raise MarketDataError('display venue dates do not match evidence')
    if venue_dated and payload.get('kicker') != kicker + ((' · ΑΣΙΑ ' + short_day(issue)) if asia_items else ''):
        raise MarketDataError('display regional dates or holiday do not match evidence')
    if payload['asia_present'] is not bool(asia):
        raise MarketDataError('incorrect Asia presence flag')
    expected_half = freshness.half_days(payload)
    if 'half_days' in payload:
        if payload.get('half_days') != expected_half:
            raise MarketDataError('half-day annotations do not match the exchange calendar')
        half_note = freshness.half_day_note(payload)
        if half_note and half_note not in payload.get('data_line', ''):
            raise MarketDataError('half-day annotation missing from data line')
    names = [us, *[us_names[x[0]] for x in INDICES[:4]], europe,
             *[eu_names[x[0]] for x in INDICES[4:]]]
    if asia:
        names += ['ΑΣΙΑ · ΚΛΕΙΣΙΜΟ ' + short_day(issue), *[x[1] for x in asia]]
    table = _table(payload, 'index', names, (0, 5, 10) if asia else (0, 5))
    bases = approved_ytd(day, issue)
    index_labels = {**us_names, **eu_names}
    for t, name in INDICES + asia:
        row = session.get(t) or (snapshots[t] | {'close': snapshots[t]['value']})
        label = index_labels.get(t, name)
        level, move, ytd = table[label]
        _cell(level, row['close'], label)
        _shown_change(move, row, label + ' daily')
        check_ytd_cell(t, row, ytd, bases, label + ' YTD')

    contracts = {t: session[t]['symbol'].split('.')[0] for t, _ in COMM}
    products = [(t, f'{name} ({contracts[t]})', 2) for t, name in COMM] + FX
    labels = [name for _, name, _ in products]
    tenors = [('2ετές', '2Y'), ('10ετές', '10Y'), ('30ετές', '30Y')]
    has_dxy = any(row and row[0] == 'Δείκτης δολαρίου DXY' for row in payload['comm_rows'])
    names = ['ΠΕΤΡΕΛΑΙΟ · ΣΥΜΒΟΛΑΙΑ ($/ΒΑΡΕΛΙ)', *labels[:2], 'ΠΟΛΥΤΙΜΑ ΜΕΤΑΛΛΑ ($/ΟΥΓΓΙΑ)',
             *labels[2:4], 'ΣΥΝΑΛΛΑΓΜΑ', *labels[4:]]
    if has_dxy:
        names.append('Δείκτης δολαρίου DXY')
    names += ['ΑΠΟΔΟΣΕΙΣ ΑΜΕΡΙΚΑΝΟΥ ΔΗΜΟΣΙΟΥ', *[name for name, _ in tenors]]
    groups = [0, 3, 6, 10] if has_dxy else [0, 3, 6, 9]
    credit = [('ΗΠΑ · επενδυτικής βαθμίδας', 'ig'), ('ΗΠΑ · high yield', 'hy')]
    if oas_data:
        names += ['ΠΕΡΙΘΩΡΙΑ ΕΤΑΙΡΙΚΩΝ ΟΜΟΛΟΓΩΝ (OAS)', *[name for name, _ in credit]]
        groups.append(len(names) - 3)
    table = _table(payload, 'comm', names, groups)

    def date_unit(row, key):
        return _price_with_date('', row[key]) if venue_dated else ''

    for t, name, dp in products:
        level, prior, move = table[name]
        row = session[t]
        _cell(level, row['close'], name, dp=dp, unit=date_unit(row, 'date'))
        _cell(prior, row['prev'], name + ' previous', dp=dp, unit=date_unit(row, 'prev_date'))
        _shown_change(move, row, name + ' daily')

    def basis_points(cell, curr, prev, name):
        delta = (_decimal(curr) - _decimal(prev)) * 100
        if delta == 0 and cell != '0 μ.β.':
            raise MarketDataError(f'{name}: expected zero basis points')
        _cell(cell, delta, name, dp=0, unit=' μ.β.') if delta == 0 else _bp(cell, delta, name)

    for name, t in tenors:
        level, prior, move = table[name]
        _cell(level, rates['close'][t], name, percent=True, unit=date_unit(rates, 'date'))
        _cell(prior, rates['prev'][t], name + ' previous', percent=True, unit=date_unit(rates, 'prev_date'))
        basis_points(move, rates['close'][t], rates['prev'][t], name)
    if oas_data:
        for name, t in credit:
            level, prior, move = table[name]
            now, before = oas_data[t], oas_data[t + '_prev']
            if not market.iso_day(now[0]) <= market.iso_day(day):
                raise MarketDataError(f'{name}: spread observed after session')
            _cell(level, now[1], name, percent=True, unit=f' ({short_day(now[0])})')
            if before:
                d = market.iso_day(now[0]) - timedelta(days=1)
                while d.weekday() >= 5:
                    d -= timedelta(days=1)
                if before[0] != str(d):
                    raise MarketDataError(f'{name}: spread previous date gap')
                _cell(prior, before[1], name, percent=True, unit=f' ({short_day(before[0])})')
                basis_points(move, now[1], before[1], name)
            elif prior != '—' or move != '—':
                raise MarketDataError(f'{name}: unexpected spread comparison')

    for key, names, data in (('sectors_us', US_SECT, session), ('sectors_eu', EU_SECT if eu else {}, eu)):
        shown = payload[key]
        if len(shown) != len(names) or {name for name, _ in shown} != set(names.values()):
            raise MarketDataError(f'{key}: incomplete or stale sector chart')
        by_name = {name: data[t] for t, name in names.items()}
        for name, value in shown:
            row = by_name[name]
            _cell(value, _return(row['close'], row['prev']), name, signed=True)
    _validate_cover(payload, session, rates, contracts, snapshots, bases)


def _bp(cell, delta, field):
    if not isinstance(cell, str) or not re.fullmatch(r'(?:0|[+−][1-9][0-9]*) μ\.β\.', cell):
        raise MarketDataError(f'{field}: invalid basis-point cell')
    if abs(_decimal(cell.split()[0].replace('−', '-')) - delta) > Decimal('0.5'):
        raise MarketDataError(f'{field}: incorrect basis-point move')


def _validate_cover(payload, session, rates, tags, snapshots, bases):
    if rates.get('latest_known') is True:
        if payload.get('rates_note') != rates_note_text(rates['date']):
            raise MarketDataError('latest-known yield curve note missing or incorrect')
    elif payload.get('rates_note') not in (None, ''):
        raise MarketDataError('unexpected latest-known yield curve note')
    hero = payload['hero']
    tiles = payload['tiles']
    has_stable_ids = any('id' in tile for tile in tiles)
    if 'id' in hero and hero.get('id') != HERO_ID:
        raise MarketDataError('cover hero stable id mismatch')
    if has_stable_ids and hero.get('id') != HERO_ID:
        raise MarketDataError('cover hero stable id mismatch')
    spx, nvda = session['^GSPC'], session['NVDA']
    _cell(hero['value'], spx['close'], 'hero S&P level')
    _shown_change(hero['day'], spx, 'hero S&P daily')
    check_ytd_cell('^GSPC', spx, hero['ytd'], bases, 'hero S&P YTD')
    _shown_change(hero['third_value'], nvda, 'hero Nvidia daily')
    tile_specs = [('nasdaq-composite', 'NASDAQ COMPOSITE', '^IXIC'),
                  ('dow-jones', 'DOW JONES', '^DJI'),
                  ('euro-stoxx-50', 'EURO STOXX 50', '^STOXX50E'),
                  ('vix', 'VIX', '^VIX'),
                  ('us-10y', 'ΑΜΕΡΙΚΑΝΙΚΟ 10ΕΤΕΣ', None),
                  ('brent', f'BRENT · {tags["BZ"]}', 'BZ')]
    tiles = payload['tiles']
    if ([tile['label'] for tile in tiles] != [label for _, label, _ in tile_specs]
            or (has_stable_ids and [tile.get('id') for tile in tiles]
                != [sid for sid, _, _ in tile_specs])):
        raise MarketDataError('cover tile identities/order mismatch')
    if has_stable_ids and [tile.get('id') for tile in tiles] != list(TILE_IDS):
        raise MarketDataError('cover tile identities/order mismatch')
    for tile, (sid, label, t) in zip(tiles, tile_specs):
        if 'id' in tile and tile['id'] != sid:
            raise MarketDataError('cover tile identities/order mismatch')
        if t:
            row = session[t]
            _cell(tile['value'], row['close'], label, unit=' $' if t == 'BZ' else '')
            _shown_change(tile['change'], row, label + ' daily')
        else:
            _cell(tile['value'], rates['close']['10Y'], label, percent=True)
            if tile['change'] != '':
                raise MarketDataError('unexpected 10Y tile change')

    def parts(text, pattern, field):
        match = re.fullmatch(pattern, text)
        if not match:
            raise MarketDataError(f'{field}: malformed display note')
        return match.groups()

    sector_moves = {name: _return(session[t]['close'], session[t]['prev']) for t, name in US_SECT.items()}
    first, v1, s2, v2 = parts(tiles[0]['note'], r'(.+) ([^ ]+%) · (.+) ([^ ]+%)', 'sector note')
    if first == 'Nvidia':
        _cell(v1, _return(session['NVDA']['close'], session['NVDA']['prev']), 'Nvidia note', percent=True, signed=True)
    elif sector_moves[first] != max(sector_moves.values()):
        raise MarketDataError('incorrect sector extreme in cover note')
    else:
        _cell(v1, sector_moves[first], first, percent=True, signed=True)
    if sector_moves[s2] != max(sector_moves.values()):
        raise MarketDataError('incorrect sector leading move in cover note')
    _cell(v2, sector_moves[s2], s2, percent=True, signed=True)
    (dow,) = parts(tiles[1]['note'], r'Από αρχές έτους (.+)', 'Dow note')
    sx, dax = parts(tiles[2]['note'], r'Από αρχές έτους (.+) · DAX (.+)', 'Europe note')
    for t, value in (('^DJI', dow), ('^STOXX50E', sx)):
        row = session[t]
        check_ytd_cell(t, row, value, bases, t + ' tile YTD')
    _shown_change(dax, session['^GDAXI'], 'tile DAX daily')
    (vix,) = parts(tiles[3]['note'], rf'Από (.+) στις {short_day(session["^VIX"]["prev_date"])}', 'VIX note')
    _cell(vix, session['^VIX']['prev'], 'VIX tile previous')
    prev, spread = parts(tiles[4]['note'], r'Από (.+%) · 10Ε–2Ε: (.+) μ\.β\.', '10Y note')
    _cell(prev, rates['prev']['10Y'], 'tile previous 10Y', percent=True)
    delta = (_decimal(rates['close']['10Y']) - _decimal(rates['close']['2Y'])) * 100
    _cell(spread, delta, 'tile 10Y–2Y spread', dp=0)
    wti, move = parts(tiles[5]['note'], rf'WTI \({tags["CL"]}\) (.+) \$ \((.+)\)', 'WTI note')
    _cell(wti, session['CL']['close'], 'tile WTI')
    _shown_change(move, session['CL'], 'tile WTI daily')

    watch = list(payload['watch'])
    accepted_live = {item['symbol'] for item in payload.get('asia_items') or []
                     if item.get('status') == 'live'}
    for t, name in ASIA + list(market.US_FUTURES.items()):
        row = snapshots.get(t)
        if not row or row['status'] != 'live':
            continue
        if t in freshness.ASIA_BY_SYMBOL and t not in accepted_live:
            continue
        label, body = watch.pop(0)
        expected = name + (f' ({row["symbol"].split(".")[0]})' if t in market.US_FUTURES else '') + ':'
        when = market.timestamp(row['quote']['time']).astimezone(market.ATHENS).strftime('%H:%M')
        if label != expected:
            raise MarketDataError('unexpected watch asset')
        level, move = parts(body, rf' Ενδοσυνεδριακά (.+) \((.+)\) · {when} Αθήνας, Yahoo Finance\.', label)
        _cell(level, row['value'], label)
        _cell(move, _return(row['value'], row['prev']), label, percent=True, signed=True)
    for (label, body), (expected, row, unit) in zip(watch, [('Nvidia:', nvda, ' $'), ('S&P 500:', spx, ' μονάδες')], strict=True):
        if label != expected:
            raise MarketDataError('unexpected close watch asset')
        pat = rf' κλείσιμο (.+){re.escape(unit)}'
        if 'low' in row:
            pat += rf'· χαμηλό συνεδρίασης (.+){re.escape(unit)}'
        values = parts(body, pat + r'\.', label)
        _cell(values[0], row['close'], label + ' close')
        if 'low' in row:
            _cell(values[1], row['low'], label + ' low')


def validate_market_data(payload: dict, evidence: dict) -> None:
    """Fail closed on mismatched observations or displayed market numbers.

    Accepts the decoded JSON pair. Does not fetch the network, attest macro or
    editorial claims, or authorize release. Use the collection runtime's calendar.
    """
    try:
        _validate_dates(evidence)
        _validate_display(payload, evidence)
    except (IndexError, KeyError, TypeError, AttributeError, InvalidOperation) as exc:
        raise MarketDataError(f'malformed market payload/evidence: {exc}') from exc


def collect_candidate(session_day: str, issue_day: str, inputs: dict, output_dir: Path) -> tuple[Path, Path]:
    """Fetch, validate and freeze a market-only review candidate; never overwrite.

    Inputs require ``contracts[root] = {'symbol': ..., 'last_trade': 'YYYY-MM-DD'}``
    selected from the publisher's contract calendar. Optional ``econ`` and
    ``econ_source`` are editorial inputs, not attested as market data. Free-text
    watch overrides are intentionally not consumed by this market collector.
    """
    day, issue = market.iso_day(session_day), market.iso_day(issue_day)
    cutoff = now_athens()
    if not day <= issue <= cutoff.date() or not isinstance(inputs, dict):
        raise MarketDataError('pass inputs as a dict and satisfy session <= issue <= Athens today')
    folder = Path(output_dir).resolve()
    canonical = (Path(__file__).resolve().parents[1] / 'outputs').resolve()
    if folder.is_relative_to(canonical):
        raise MarketDataError('collect outside the canonical outputs tree')
    payload_path = folder / f'daily-{issue_day}.json'
    evidence_path = folder / f'market-evidence-{issue_day}.json'
    if payload_path.exists() or evidence_path.exists():
        raise FileExistsError('candidate output already exists; use a new directory')

    contracts = _contracts(inputs, day, issue)
    session, eu = cash_pairs(session_day, cutoff, with_baselines=True)
    symbols = [contracts[t]['symbol'] for t, _ in COMM]
    bars, _ = closes(symbols, str(day - timedelta(days=21)), str(day + timedelta(days=1)))
    for t, _ in COMM:
        cfg = contracts[t]
        symbol = cfg['symbol']
        session[t] = market.pair(symbol, market.FUTURE_CAL[t], bars.get(symbol, ()), session_day, cutoff)
        session[t]['contract'] = cfg
    hours, prior = market.session_dates(RATES_CAL, session_day)
    if cutoff < hours['market_close']:
        raise MarketDataError(f'Treasury: {session_day} is not closed')
    rates = treasury(session_day, prior)
    spreads = oas(session_day)
    snapshots, omissions = _snapshots(issue_day, contracts, cutoff)
    evidence = {'schema': 1, 'status': 'review_only', 'session_day': session_day,
                'issue_day': issue_day, 'collected_at': now_athens().isoformat(),
                'calendar_version': market.calendar_version(), 'contracts': contracts,
                'session': session, 'eu_sectors': eu, 'rates': rates, 'oas': spreads,
                'snapshots': snapshots, 'snapshot_omissions': omissions}
    return freeze_market_candidate(evidence, inputs, folder)


def freeze_market_candidate(evidence, inputs, folder):
    issue = evidence['issue_day']
    folder = folder.resolve()
    if folder.is_relative_to((Path(__file__).resolve().parents[1] / 'outputs').resolve()):
        raise MarketDataError('collect outside the canonical outputs tree')
    payload_path = folder / f'daily-{issue}.json'
    evidence_path = folder / f'market-evidence-{issue}.json'
    if payload_path.exists() or evidence_path.exists():
        raise FileExistsError('candidate output already exists; use a new directory')
    payload = build_payload(evidence, inputs)
    validate_market_data(payload, evidence)
    payload_bytes = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
    evidence['payload_sha256'] = hashlib.sha256(payload_bytes).hexdigest()
    evidence_bytes = json.dumps(evidence, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.market-stage-', dir=folder) as temp:
        staged = Path(temp)
        (staged / evidence_path.name).write_bytes(evidence_bytes)
        (staged / payload_path.name).write_bytes(payload_bytes)
        # Expose payload last, with no overwrite even on concurrent invocation.
        os.link(staged / evidence_path.name, evidence_path)
        try:
            os.link(staged / payload_path.name, payload_path)
        except OSError:
            evidence_path.unlink()
            raise
    return payload_path, evidence_path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument('--date', help='legacy common session (YYYY-MM-DD)')
    source.add_argument('--collector-snapshot', type=Path, help='frozen venue-dated yfinance/FRED snapshot (review only)')
    ap.add_argument('--issue', required=True, help='issue day in Athens (YYYY-MM-DD)')
    ap.add_argument('--inputs', type=Path, required=True)
    ap.add_argument('--out-dir', type=Path, required=True, help='candidate directory outside canonical outputs')
    args = ap.parse_args(argv)
    try:
        inputs = json.loads(args.inputs.read_text(encoding='utf-8'))
        extras = {}
        for name in ('econ', 'forward', 'dxy'):
            path = args.inputs.parent / f'{name}.json'
            if path.exists():
                extras[name] = json.loads(path.read_text(encoding='utf-8'))
        if extras:
            inputs['extras'] = extras
        if args.collector_snapshot:
            snapshot = json.loads(args.collector_snapshot.read_bytes())
            at = market.timestamp(snapshot['started_at'])
            if at.astimezone(market.ATHENS).date().isoformat() != args.issue:
                raise MarketDataError('snapshot date does not match issue')
            evidence = venue_evidence(at, inputs['contracts'], snapshot)
            paths = freeze_market_candidate(evidence, inputs, args.out_dir)
        else:
            paths = collect_candidate(args.date, args.issue, inputs, args.out_dir)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        print(f'MARKET COLLECTION HELD: {exc}', file=sys.stderr)
        return 1
    print(*paths, sep='\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
