"""A4: freshness ranking, dated regional prices and real Asian coverage.

This module is deliberately standalone: it reads the frozen evidence/payload
shapes used by the daily edition and never fetches or substitutes a quote.
It answers three editorial questions after a holiday:

* which observations are actually newest (same-day intraday/Asian closes rank
  ahead of pre-holiday US/EU closes, regardless of magnitude);
* which sessions were shortened (half-day annotations), and on which date each
  regional price belongs;
* whether an Asian snapshot is a verified completed close or a same-day
  intraday quote (time-stamped, never relabelled as a close).

The editorial hook uses :func:`check_headline_freshness` so a stale pre-holiday
close cannot become the lead when same-day material exists.  A ``freshness``
block is attached to the payload for the prompt/brief and PDF data line.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import re
from zoneinfo import ZoneInfo

if __package__:
    from . import daily_market as market
else:
    import daily_market as market

try:  # Offline exchange calendar for shortened sessions; fail soft if absent.
    import daily_calendar as daily_cal
except Exception:  # pragma: no cover - defensive import in minimal runtimes
    daily_cal = None

ATHENS = market.ATHENS
UTC = timezone.utc

ASIA_META = (
    ('^N225', 'Nikkei 225', 'JPX', 'XTKS', 'Asia/Tokyo', 'asia-nikkei'),
    ('^HSI', 'Hang Seng', 'XHKG', 'XHKG', 'Asia/Hong_Kong', 'asia-hsi'),
    ('^KS11', 'Kospi', 'XKRX', 'XKRX', 'Asia/Seoul', 'asia-kospi'),
)
ASIA_BY_SYMBOL = {row[0]: row for row in ASIA_META}

# Cash index/sector symbol -> venue code used by daily_calendar for shortened
# sessions.  Futures/FX deliberately have no cash early-close assumption here.
SYMBOL_VENUE = {
    '^GSPC': 'XNYS', '^IXIC': 'XNAS', '^DJI': 'XNYS', '^VIX': 'XNYS',
    '^STOXX50E': 'SX5E', '^GDAXI': 'XETR', '^FCHI': 'XPAR', '^FTSE': 'XLON',
    'NVDA': 'XNAS',
}
for _sector in ('XLB', 'XLC', 'XLE', 'XLF', 'XLI', 'XLK', 'XLP', 'XLRE',
                'XLU', 'XLV', 'XLY'):
    SYMBOL_VENUE[_sector] = 'XNYS'
for _sector in ('EXV3.DE', 'EXV1.DE', 'EXH5.DE', 'EXH4.DE', 'EXV4.DE',
                'EXH9.DE', 'EXH1.DE', 'EXV6.DE', 'EXH8.DE', 'EXV9.DE'):
    SYMBOL_VENUE[_sector] = 'XETR'

VENUE_REGION = {
    'XNYS': 'ΗΠΑ', 'XNAS': 'ΗΠΑ', 'XETR': 'Γερμανία', 'XPAR': 'Γαλλία',
    'XLON': 'Βρετανία', 'SX5E': 'Ευρώπη', 'XTKS': 'Ιαπωνία',
    'XHKG': 'Χονγκ Κονγκ', 'XKRX': 'Νότια Κορέα',
}
REGION_ORDER = {'ΗΠΑ': 0, 'Ευρώπη': 1, 'Γερμανία': 2, 'Γαλλία': 3, 'Βρετανία': 4,
                'Ιαπωνία': 5, 'Χονγκ Κονγκ': 6, 'Νότια Κορέα': 7}

INDEX_CODE = {
    'S&P 500': ('us-spx', 'ΗΠΑ'), 'Nasdaq Composite': ('us-nasdaq', 'ΗΠΑ'),
    'Dow Jones': ('us-dow', 'ΗΠΑ'), 'Euro STOXX 50': ('eu-stoxx', 'Ευρώπη'),
    'DAX': ('eu-dax', 'Ευρώπη'), 'CAC 40': ('eu-cac', 'Ευρώπη'),
    'FTSE 100': ('eu-ftse', 'Ευρώπη'), 'Nikkei 225': ('asia-nikkei', 'Ασία'),
    'Hang Seng': ('asia-hsi', 'Ασία'), 'Kospi': ('asia-kospi', 'Ασία'),
}
CODE_VENUE = {
    'us-spx': 'XNYS', 'us-nasdaq': 'XNAS', 'us-dow': 'XNYS',
    'eu-stoxx': 'SX5E', 'eu-dax': 'XETR', 'eu-cac': 'XPAR', 'eu-ftse': 'XLON',
}


def short_day(value) -> str:
    day = market.iso_day(value) if isinstance(value, str) else value
    return day.strftime('%d/%m')


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _pct(value, prev):
    if not (_num(value) and _num(prev)) or prev <= 0:
        return None
    return (value / prev - 1) * 100


def _pct_text(value: float) -> str:
    sign = '\u2212' if value < 0 else '+'
    return f'{sign}{abs(value):.2f}%'.replace('.', ',')


def _num_text(value: float, dp: int = 2) -> str:
    return f'{value:,.{dp}f}'.replace(',', '\u00a7').replace('.', ',').replace('\u00a7', '.')


def _local_zone(meta):
    return ZoneInfo(meta[4])


def _asia_reject(meta, reason: str) -> dict:
    return {'symbol': meta[0], 'name': meta[1], 'reason': reason}


def validate_asia_snapshot(meta, obs, issue: str, cutoff: datetime):
    """Validate one frozen Asian snapshot without substituting an older quote.

    Completed closes must be date-verified on the issue date at/after the
    exchange's scheduled close; intraday quotes must be same-day, fresh and
    inside the trading session at both quote and edition cutoff.
    """
    if not isinstance(obs, dict):
        return None, 'missing snapshot'
    symbol, name, calendar, _venue, _zone_name, code = meta
    status = obs.get('status')
    if status not in ('live', 'closed'):
        return None, f'unsupported status {status!r}'
    if obs.get('symbol') != symbol:
        return None, f'symbol mismatch {obs.get("symbol")!r}'
    try:
        value, prev = market.price(obs.get('value')), market.price(obs.get('prev'))
    except (market.MarketDataError, TypeError, ValueError) as exc:
        return None, f'invalid value/prev: {exc}'
    if str(obs.get('date')) != issue:
        return None, f'stale snapshot date {obs.get("date")!r}, expected {issue}'
    quote = obs.get('quote') if isinstance(obs.get('quote'), dict) else {}
    if quote.get('symbol') not in (None, symbol):
        return None, f'quote symbol mismatch {quote.get("symbol")!r}'
    try:
        qt = market.timestamp(quote.get('time'))
        cutoff_utc = market.timestamp(cutoff)
    except (market.MarketDataError, TypeError, ValueError) as exc:
        return None, f'missing quote/cutoff time: {exc}'
    if qt > cutoff_utc:
        return None, 'quote timestamp is after edition cutoff'
    local_date = qt.astimezone(_local_zone(meta)).date()
    issue_day = market.iso_day(issue)
    if local_date != issue_day:
        return None, f'quote local date {local_date} differs from issue {issue}'
    try:
        sessions = market.schedule(calendar, issue, issue)
    except Exception as exc:  # calendar unavailable -> fail closed, never guess
        return None, f'calendar unavailable: {exc}'
    hours = sessions.get(issue)
    if not hours:
        return None, f'{calendar} has no session on {issue}'
    try:
        close = hours['market_close']
        if close.tzinfo is None:
            close = close.replace(tzinfo=UTC)
        close = close.astimezone(UTC)
    except Exception as exc:
        return None, f'missing scheduled close: {exc}'
    if status == 'closed':
        if cutoff_utc < close:
            return None, 'closed snapshot before scheduled close'
        if qt < close:
            return None, 'close timestamp precedes scheduled close'
        annotation = f'Κλείσιμο {short_day(issue)}'
        early_session = False
    else:
        if cutoff_utc - qt > market.MAX_QUOTE_AGE:
            return None, 'intraday quote is stale for the issue cutoff'
        try:
            trading = market.trading(hours, qt) and market.trading(hours, cutoff_utc)
        except Exception:
            trading = False
        if not trading:
            return None, 'quote is outside the live session at quote/cutoff'
        annotation = 'Ενδοσυνεδριακά (συνεδρίαση σε εξέλιξη)'
        early_session = cutoff_utc < close
    pct = _pct(value, prev)
    if pct is None:
        return None, 'missing previous close'
    athens_time = qt.astimezone(ATHENS).strftime('%H:%M')
    return {
        'symbol': symbol, 'name': name, 'code': code, 'calendar': calendar,
        'date': issue, 'verified_date': local_date.isoformat(),
        'prev_date': obs.get('prev_date'), 'prev': prev, 'value': value,
        'pct': pct, 'status': status, 'quote_time': qt.isoformat(),
        'athens_time': athens_time,
        'age_min': round(max(0.0, (cutoff_utc - qt).total_seconds() / 60), 1),
        'early_session': bool(early_session), 'annotation': annotation,
        'source': obs.get('source'),
    }, None


def asia_coverage(snapshots, issue: str, cutoff: datetime) -> dict:
    """Return validated closed/intraday Asian observations and omissions.

    Order is the edition's fixed ASIA order.  A stale or mismatched snapshot is
    omitted (never promoted to a close or replaced by yesterday's quote).
    """
    snapshots = snapshots if isinstance(snapshots, dict) else {}
    items, omissions = [], {}
    for meta in ASIA_META:
        obs = snapshots.get(meta[0])
        if obs is None:
            continue
        item, reason = validate_asia_snapshot(meta, obs, issue, cutoff)
        if reason:
            omissions[meta[0]] = reason
        else:
            items.append(item)
    closed = [item for item in items if item['status'] == 'closed']
    live = [item for item in items if item['status'] == 'live']
    return {'items': items, 'closed': closed, 'live': live, 'omissions': omissions}


def asia_paragraph(items) -> str:
    """Greek paragraph covering completed and intraday Asian observations.

    Completed quotes carry their verified date; intraday quotes carry their
    Athens quote time and an explicit in-session annotation.  Empty when no
    verified Asian observation exists (never a failure note to the reader).
    """
    items = list(items or [])
    closed, live = [], []
    for item in items:
        (closed if item.get('status') == 'closed' else live).append(item)

    def clause(item):
        verb = 'ενισχύθηκε' if item['pct'] > 0 else 'υποχώρησε' if item['pct'] < 0 else 'κινήθηκε αμετάβλητα'
        return (f"ο {item['name']} {verb} {_pct_text(item['pct'])} "
                f"στις {_num_text(item['value'])}")

    parts = []
    if closed:
        day = closed[0].get('verified_date') or closed[0].get('date')
        body = ', '.join(clause(item) for item in closed[:-1])
        tail = clause(closed[-1])
        text = (f'{body} και {tail}' if body else tail)
        parts.append(f"Στην Ασία (κλείσιμο {short_day(day)}), {text}.")
    if live:
        chunks = []
        for item in live:
            text = clause(item)
            text += f" ({item['athens_time']} Αθήνας, ενδοσυνεδριακά)"
            chunks.append(text)
        body = ', '.join(chunks[:-1])
        tail = chunks[-1]
        text = f'{body} και {tail}' if body else tail
        parts.append(f"Στην Ασία, {text}.")
    return ' '.join(parts)


def asia_data_note(items, issue: str) -> str:
    """Short dated data-line note distinguishing completed and intraday Asia."""
    items = list(items or [])
    if not items:
        return ''
    notes = []
    closed = [i for i in items if i.get('status') == 'closed']
    live = [i for i in items if i.get('status') == 'live']
    if closed:
        shots = sorted({i.get('athens_time') for i in closed if i.get('athens_time')})
        suffix = f" (ώρα λήψης {'/'.join(shots)})" if shots and len(shots) <= 3 else ''
        notes.append(f'Ασία: κλείσιμο {short_day(closed[0].get("verified_date") or issue)}{suffix}')
    if live:
        shots = '/'.join(i['athens_time'] for i in live if i.get('athens_time'))
        note = f'Ασία: ενδοσυνεδριακά {short_day(issue)}'
        if shots:
            note += f' (ώρα λήψης {shots})'
        notes.append(note)
    return ' · '.join(notes) + '.'


def _session(venue: str, day: date):
    if daily_cal is None or not venue:
        return None
    try:
        return daily_cal.market_session(venue, day)
    except Exception:
        return None


def half_days(payload: dict) -> list[dict]:
    """List shortened (early-close) sessions shown by this payload, dated."""
    issue = payload.get('issue_date')
    venue_dates = payload.get('venue_dates') if isinstance(payload.get('venue_dates'), dict) else {}
    seen = set()
    out = []
    for symbol, row in venue_dates.items():
        if symbol == 'RATES' or not isinstance(row, dict):
            continue
        venue = SYMBOL_VENUE.get(symbol)
        raw_date = row.get('date')
        if not venue or not isinstance(raw_date, str):
            continue
        try:
            day = market.iso_day(raw_date)
        except market.MarketDataError:
            continue
        key = (venue, day.isoformat())
        if key in seen:
            continue
        seen.add(key)
        session = _session(venue, day)
        if session and session.shortened:
            out.append({'venue': venue, 'region': VENUE_REGION.get(venue, venue),
                        'date': day.isoformat(), 'short_date': short_day(day),
                        'label': f'{VENUE_REGION.get(venue, venue)} {short_day(day)}'})
    # Fallback for payloads carrying only cash_dates.
    cash_dates = payload.get('cash_dates') if isinstance(payload.get('cash_dates'), dict) else {}
    for venue, key in (('XNYS', 'us'), ('XPAR', 'eu')):
        raw_date = cash_dates.get(key)
        if not isinstance(raw_date, str):
            continue
        try:
            day = market.iso_day(raw_date)
        except market.MarketDataError:
            continue
        if (venue, day.isoformat()) in seen:
            continue
        session = _session(venue, day)
        if session and session.shortened:
            out.append({'venue': venue, 'region': VENUE_REGION[venue],
                        'date': day.isoformat(), 'short_date': short_day(day),
                        'label': f'{VENUE_REGION[venue]} {short_day(day)}'})
    return sorted(out, key=lambda row: (row['date'], REGION_ORDER.get(row['region'], 99)))


def half_day_note(payload: dict) -> str:
    rows = half_days(payload)
    if not rows:
        return ''
    grouped = {}
    for row in rows:
        grouped.setdefault(row['region'], set()).add(row['short_date'])
    labels = []
    for region in sorted(grouped, key=lambda name: REGION_ORDER.get(name, 99)):
        dates = '/'.join(sorted(grouped[region]))
        labels.append(f'{region} {dates}')
    return 'Μισές συνεδριάσεις: ' + ', '.join(labels) + '.'


def _venue_has_holiday_between(venue: str, start: date, end: date) -> bool:
    """True when a weekday between start and end is closed by the venue calendar."""
    probe = start + timedelta(days=1)
    while probe < end:
        if probe.weekday() < 5:
            if daily_cal is not None:
                if _session(venue, probe) is None:
                    return True
            else:
                return (end - start).days > 3
        probe += timedelta(days=1)
    return False


def holiday_gap(payload: dict) -> dict:
    """Whether the displayed session closes sit across a holiday gap."""
    issue_raw = payload.get('issue_date')
    if not isinstance(issue_raw, str):
        return {'is_gap': False, 'regions': {}}
    try:
        issue = market.iso_day(issue_raw)
    except market.MarketDataError:
        return {'is_gap': False, 'regions': {}}
    cash_dates = payload.get('cash_dates') if isinstance(payload.get('cash_dates'), dict) else {}
    report = payload.get('report_date')
    regions = {}
    venues = (('US', 'XNYS', cash_dates.get('us') or report),
              ('EU', 'XPAR', cash_dates.get('eu') or report))
    for name, venue, raw_date in venues:
        if not isinstance(raw_date, str):
            continue
        try:
            close = market.iso_day(raw_date)
        except market.MarketDataError:
            continue
        between = _venue_has_holiday_between(venue, close, issue) if close < issue else False
        issue_session = _session(venue, issue) if issue.weekday() < 5 else None
        issue_closed = issue.weekday() < 5 and daily_cal is not None and issue_session is None
        regions[name] = {'close': close.isoformat(), 'holiday_between': between,
                         'issue_closed': bool(issue_closed)}
    return {'is_gap': any(v['holiday_between'] or v['issue_closed'] for v in regions.values()),
            'regions': regions}


def _clock(issue: str, hhmm: str):
    try:
        hour, minute = (int(part) for part in hhmm.split(':', 1))
        return datetime.combine(market.iso_day(issue), time(hour, minute), ATHENS).astimezone(UTC)
    except Exception:
        return datetime.combine(market.iso_day(issue), time(0, 0), ATHENS).astimezone(UTC)


def _parse_index_rows(payload: dict, issue: str, half_day_dates: dict):
    """Extract regional close observations from the rendered index rows."""
    out = []
    region = None
    group_date = None
    for row in payload.get('index_rows') or []:
        if not isinstance(row, (list, tuple)) or len(row) < 4:
            continue
        raw_name = str(row[0] or '').strip()
        if not row[1]:
            region = None
            group_date = None
            match = re.match(r'^(ΗΠΑ|ΕΥΡΩΠΗ|ΑΣΙΑ)\b.*?(\d{2}/\d{2})?$', raw_name)
            if match:
                region = 'US' if match.group(1) == 'ΗΠΑ' else 'EU' if match.group(1) == 'ΕΥΡΩΠΗ' else 'ASIA'
                if match.group(2):
                    group_date = match.group(2)
            continue
        base = re.sub(r'\s*\(\d{2}/\d{2}\)$', '', raw_name).strip()
        label_date = re.search(r'\((\d{2}/\d{2})\)$', raw_name)
        code_region = INDEX_CODE.get(base)
        if not code_region:
            continue
        code, inferred_region = code_region
        if region and inferred_region == 'ΗΠΑ' and region != 'US':
            continue
        if region and inferred_region == 'Ευρώπη' and region != 'EU':
            continue
        if region and inferred_region == 'Ασία' and region != 'ASIA':
            continue
        pct_match = re.fullmatch(r'([+−-]?)([0-9]+,[0-9]{2}%)', str(row[2] or '').strip())
        if not pct_match:
            continue
        sign, magnitude = pct_match.groups()
        try:
            value = float(magnitude.replace('%', '').replace(',', '.'))
        except ValueError:
            continue
        pct = -value if sign == '−' else value if sign == '+' else 0.0
        display_day = (label_date.group(1) if label_date else group_date) or short_day(issue)
        try:
            day_iso = _date_from_display(display_day, issue)
        except ValueError:
            day_iso = issue
        session_short = ''
        venue = CODE_VENUE.get(code)
        if venue:
            try:
                session = _session(venue, market.iso_day(day_iso))
            except market.MarketDataError:
                session = None
            session_short = bool(session and session.shortened)
        annotation = f'κλείσιμο {display_day}'
        if session_short:
            annotation += ' (μισή συνεδρίαση)'
        out.append({'code': code, 'label': base, 'region': inferred_region,
                    'pct': pct, 'date': day_iso, 'display_date': display_day,
                    'kind': 'session_close', 'fresh': False,
                    'annotation': annotation})
    return out


def _date_from_display(display: str, issue: str) -> str:
    day_part, month_part = display.split('/', 1)
    issue_day = market.iso_day(issue)
    year = issue_day.year
    candidate = date(year, int(month_part), int(day_part))
    if candidate > issue_day:
        candidate = date(year - 1, int(month_part), int(day_part))
    return candidate.isoformat()


def _live_items(payload: dict, issue: str):
    """Read validated same-day live items already in the frozen payload."""
    out = []
    seen = set()
    for row in payload.get('overnight') or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get('code', ''))
        if code in seen or not (code.startswith('fut-') or code.startswith('asia-')):
            continue
        if row.get('status') != 'live' or not isinstance(row.get('pct'), (int, float)):
            continue
        age = row.get('age_min')
        if age is not None and abs(float(age)) > 180:
            continue
        when = str(row.get('time') or '')
        seen.add(code)
        out.append({'kind': 'intraday', 'code': code, 'label': str(row.get('label') or code),
                    'pct': float(row['pct']), 'date': issue, 'time': when,
                    'observation_at': _clock(issue, when).isoformat() if when else None,
                    'fresh': True, 'status': 'live',
                    'annotation': 'Ενδοσυνεδριακά (συνεδρίαση σε εξέλιξη)'})
    for item in payload.get('asia_items') or []:
        if not isinstance(item, dict) or item.get('status') != 'live':
            continue
        code = item.get('code')
        if not code or code in seen:
            continue
        if item.get('verified_date') != issue:
            continue
        seen.add(code)
        out.append({'kind': 'intraday', 'code': code, 'label': item.get('name', code),
                    'pct': float(item.get('pct', 0.0)), 'date': issue,
                    'time': item.get('athens_time'),
                    'observation_at': item.get('quote_time'),
                    'fresh': True, 'status': 'live',
                    'annotation': item.get('annotation') or 'Ενδοσυνεδριακά'})
    return out


def _closed_asia_items(payload: dict, issue: str):
    out = []
    for item in payload.get('asia_items') or []:
        if not isinstance(item, dict) or item.get('status') != 'closed':
            continue
        if item.get('verified_date') != issue:
            continue
        out.append({'kind': 'asia_close', 'code': item.get('code'),
                    'label': item.get('name', item.get('code')),
                    'pct': float(item.get('pct', 0.0)), 'date': issue,
                    'time': item.get('athens_time'),
                    'observation_at': item.get('quote_time'),
                    'fresh': True, 'status': 'closed',
                    'annotation': item.get('annotation') or f'Κλείσιμο {short_day(issue)}'})
    return out


def assess_payload(payload: dict) -> dict:
    """Rank fresh observations ahead of stale pre-holiday closes.

    Returns a JSON-friendly assessment used by the prompt, editorial gate and
    tests.  Nothing is synthesized: absent observations simply do not appear.
    """
    issue = payload.get('issue_date')
    if not isinstance(issue, str):
        return {'issue_date': None, 'holiday_gap': False, 'fresh': [], 'ranking': [],
                'fresh_codes': [], 'stale_closes': [], 'half_days': [],
                'half_day_note': '', 'asia_closed': [], 'asia_intraday': []}
    gap = holiday_gap(payload)
    half = half_days(payload)
    half_index = {(row['region'], row['date']): True for row in half}
    fresh = _live_items(payload, issue) + _closed_asia_items(payload, issue)
    stale = _parse_index_rows(payload, issue, half_index)
    # If a payload lacks venue_dates (e.g. archived pre-holiday payload), the
    # parsed display date still gives the dating and shortened-session marker.
    def fresh_key(item):
        obs = item.get('observation_at') or ''
        return (0, -abs(item['pct']), -_iso_sort(obs))

    def stale_key(item):
        return (1, -market.iso_day(item['date']).toordinal(), -abs(item['pct']))

    ranking = sorted(fresh, key=fresh_key) + sorted(stale, key=stale_key)
    fresh_codes = sorted({item['code'] for item in fresh if item.get('code')})
    asia_closed = [i for i in payload.get('asia_items') or []
                   if isinstance(i, dict) and i.get('status') == 'closed']
    asia_intraday = [i for i in payload.get('asia_items') or []
                     if isinstance(i, dict) and i.get('status') == 'live']
    return {
        'issue_date': issue,
        'report_date': payload.get('report_date'),
        'session_dates': {'us': (payload.get('cash_dates') or {}).get('us', payload.get('report_date')),
                          'eu': (payload.get('cash_dates') or {}).get('eu', payload.get('report_date'))},
        'holiday_gap': gap['is_gap'],
        'holiday_regions': gap['regions'],
        'fresh': fresh,
        'fresh_codes': fresh_codes,
        'stale_closes': stale,
        'ranking': ranking,
        'half_days': half,
        'half_day_note': half_day_note(payload),
        'asia_closed': asia_closed,
        'asia_intraday': asia_intraday,
    }


def _iso_sort(value: str) -> float:
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except Exception:
        return 0.0


def _headline_subject(item: dict) -> str:
    """Greek article/name for fallback headlines; Hang Seng is masculine."""
    code = str(item.get('code') or '')
    label = str(item.get('label') or code)
    if code.startswith('fut-'):
        return f'τα συμβόλαια του {label}'
    if code == 'asia-hsi':
        return 'ο Hang Seng'
    if code == 'asia-nikkei':
        return 'ο Nikkei 225'
    if code == 'asia-kospi':
        return 'ο Kospi'
    return label


def fresh_headline(payload: dict) -> str | None:
    """Deterministic fallback lead when the newest material is not a stale close."""
    assessment = assess_payload(payload)
    if not assessment.get('holiday_gap'):
        return None
    fresh = [item for item in assessment['ranking'] if item.get('fresh')]
    if fresh:
        chunks = []
        for item in fresh[:2]:
            when = f" ({item['time']} Αθήνας)" if item.get('time') else ''
            chunks.append(
                f"{_headline_subject(item)} {_pct_text(item['pct'])}{when}")
        lead = ' και '.join(chunks)
        if any(item['kind'] == 'intraday' for item in fresh[:2]):
            return f'Ενδοσυνεδριακά: {lead}.'
        return f'Κλείσιμο {short_day(assessment["issue_date"])}: {lead}.'
    stale = [item for item in assessment['ranking'] if not item.get('fresh')]
    if not stale:
        return None
    top = stale[0]
    dates = assessment['session_dates']
    dated = []
    if dates.get('us'):
        dated.append('ΗΠΑ ' + short_day(dates['us']))
    if dates.get('eu'):
        dated.append('Ευρώπη ' + short_day(dates['eu']))
    return (f"Τελευταία συνεδρίαση ({', '.join(dated)}): "
            f"{top['label']} {_pct_text(top['pct'])}.")


def check_headline_freshness(raw: str, payload: dict) -> None:
    """Reject a pre-holiday close as the lead when same-day material exists."""
    assessment = assess_payload(payload)
    if not assessment.get('holiday_gap') or not assessment.get('fresh'):
        return
    codes = re.findall(r'\{market:([a-z0-9-]+)\}', str(raw or ''))
    fresh = set(assessment['fresh_codes'])
    if not codes:
        raise ValueError('headline: name the newest same-day intraday/Asian move after the holiday gap')
    if codes[0] not in fresh:
        raise ValueError(
            'headline: lead with the newest intraday/Asian observation after the holiday gap, '
            f'not a stale close (fresh: {", ".join(sorted(fresh))})')
    if not any(code in fresh for code in codes):
        raise ValueError('headline: same-day material is missing from the lead')


def prompt_block(payload: dict) -> str:
    """Compact freshness/date facts for the editor prompt and brief."""
    assessment = assess_payload(payload)
    if not assessment.get('issue_date'):
        return ''
    lines = []
    if assessment.get('holiday_gap'):
        lines.append('ΚΕΝΟ ΑΡΓΙΑΣ: τα κλεισίματα ΗΠΑ/Ευρώπης είναι παλαιότερα από την ημέρα έκδοσης· '
                     'μην τα παρουσιάζεις ως σημερινή είδηση.')
    if assessment.get('fresh'):
        lines.append('ΝΕΟΤΕΡΑ (πρώτα στον τίτλο): ' + '; '.join(
            f"{item['label']} {_pct_text(item['pct'])}"
            + (f" ({item['time']} Αθήνας)" if item.get('time') else '')
            + f" — {item.get('annotation', '')}"
            for item in assessment['ranking'] if item.get('fresh')))
    if assessment.get('stale_closes'):
        lines.append('ΚΛΕΙΣΙΜΑΤΑ ΜΕ ΗΜΕΡΟΜΗΝΙΑ: ' + '; '.join(
            f"{item['label']} {item['display_date']} {_pct_text(item['pct'])}"
            for item in assessment['stale_closes'][:6]))
    if assessment.get('half_day_note'):
        lines.append(assessment['half_day_note'])
    if assessment.get('asia_closed') or assessment.get('asia_intraday'):
        lines.append('ΑΣΙΑ: ' + asia_paragraph(
            assessment['asia_closed'] + assessment['asia_intraday']))
    return '\n'.join(lines)


def brief_freshness(payload: dict) -> dict:
    """Small structured freshness record attached to the editorial brief."""
    assessment = assess_payload(payload)
    return {
        'holiday_gap': assessment.get('holiday_gap', False),
        'session_dates': assessment.get('session_dates'),
        'fresh': [{'code': i.get('code'), 'label': i.get('label'), 'kind': i.get('kind'),
                   'pct': round(i.get('pct', 0.0), 2), 'time': i.get('time'),
                   'annotation': i.get('annotation')}
                  for i in assessment.get('fresh', [])],
        'fresh_codes': assessment.get('fresh_codes', []),
        'stale_closes': [{'code': i.get('code'), 'label': i.get('label'),
                          'date': i.get('date'), 'pct': round(i.get('pct', 0.0), 2),
                          'annotation': i.get('annotation')}
                         for i in assessment.get('stale_closes', [])],
        'half_days': assessment.get('half_days', []),
        'half_day_note': assessment.get('half_day_note', ''),
        'asia_closed': len(assessment.get('asia_closed', [])),
        'asia_intraday': len(assessment.get('asia_intraday', [])),
    }


def payload_summary(payload: dict) -> dict:
    """Persistable subset attached to the frozen payload."""
    return brief_freshness(payload)
