"""Independent calendar gate for the 08:40 Athens international edition.

The schedule selects dates to request, not proof that quotes were published.
Exchange sessions come from the installed offline ``exchange_calendars``
package, whose coverage rolls forward with the clock. Venue-specific known
exceptions and conservative close checkpoints are applied on top; unsupported
dates fail explicitly instead of assuming weekdays.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


ATHENS = ZoneInfo('Europe/Athens')
UTC = timezone.utc
DAY = timedelta(days=1)


class CalendarError(ValueError):
    """Missing or inconsistent calendar/evidence; the edition must not proceed."""


MARKET_SOURCES = MappingProxyType({
    'XNYS': ('https://www.nyse.com/trade/hours-calendars',
             'https://www.nyse.com/publicdocs/ICE_NYSE_2025_Yearly_Trading_Calendar.pdf'),
    'XNAS': ('https://www.nasdaq.com/market-activity/stock-market-holiday-schedule',),
    'SX5E': ('https://www.stoxx.com/res-dissemination',
             'https://www.stoxx.com/document/Resources/Data_Vendor_Codes/vendor_codes_sheet.csv'),
    'XETR': ('https://www.cashmarket.deutsche-boerse.com/cash-en/trading/trading-calendar-and-trading-hours',
             'https://www.cashmarket.deutsche-boerse.com/resource/blob/5673886/22764993c4b1617c5f465186066344e6/data/Final%20trading%20session%202026.pdf'),
    'XPAR': ('https://www.euronext.com/en/trading/trading-hours-holidays',),
    'XLON': ('https://www.londonstockexchange.com/en/resources/markets-products/business-days',),
    'XTKS': ('https://www.jpx.co.jp/english/corporate/about-jpx/calendar/index.html',
             'https://www.jpx.co.jp/english/equities/trading/domestic/01.html'),
    'XHKG': ('https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2025/ce_SEHK_CT_075_2025.pdf',
             'https://www.hkex.com.hk/Global/Exchange/FAQ/Securities-Market/Trading?sc_lang=en',
             'https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2024/ce_SEHK_CT_063_2024.pdf'),
    'XKRX': ('https://global.krx.co.kr/contents/GLB/01/0109/0109000000/guide_to_trading_in_the_korean_stock_market.pdf',
             'https://www.stoxx.com/document/Resources/Methodology/Dissemination/Realtime_Data/dissemination_calendar_2026.csv',
             'https://en.yna.co.kr/view/AEN20261105002700320'),  # reporting KRX's CSAT notice
})

# Oldest date kept for historical replays. Later support is bounded by the
# installed exchange calendars' rolling offline range; never by weekday rule.
_FIRST = date(2025, 11, 20)
# Cash-session venue -> installed exchange_calendars calendar name. SX5E is the
# STOXX benchmark calculation calendar, represented by XPAR with its known open
# dates below; the installed package has no separate STOXX calendar.
_CALENDARS = {
    'XNYS': 'XNYS', 'XNAS': 'XNAS', 'SX5E': 'XPAR', 'XETR': 'XETR',
    'XPAR': 'XPAR', 'XLON': 'XLON', 'XTKS': 'XTKS', 'XHKG': 'XHKG',
    'XKRX': 'XKRX',
}
# Regular closing time in the venue timezone, used only to recognise an early
# close from the installed calendar's scheduled close.
_REGULAR_CLOSE = {
    'XNYS': '16:00', 'XNAS': '16:00', 'XETR': '17:30', 'XPAR': '17:30',
    'XLON': '16:30', 'XTKS': '15:30', 'XHKG': '16:00', 'XKRX': '15:30',
}
# Known venue exceptions that the installed calendars do not encode. SX5E
# stays open on these month-days (e.g. 2026-05-01, 2026-12-24, 2026-12-31);
# XKRX was closed on Constitution Day 2026-07-17 in the published schedule.
_OPEN_EXCEPTIONS = frozenset({
    ('SX5E', '05-01'), ('SX5E', '12-24'), ('SX5E', '12-31'),
})
_CLOSED_EXCEPTIONS = frozenset({('XKRX', date(2026, 7, 17))})
# Core cash / benchmark window, not futures, extended trading or publication.
# For closing auctions use a conservative checkpoint rather than claiming the
# exact uncrossing. The Paris half-day checkpoint uses the end of the local day
# because a common exact auction time is not used here. London half day: closing
# process starts 12:30. HKEX time is the end of its random uncrossing window.
_HOURS = {
    'XNYS': ('America/New_York', '16:00'), 'XNAS': ('America/New_York', '16:00'),
    'SX5E': ('Europe/Berlin', '18:00'), 'XETR': ('Europe/Berlin', '18:00'),
    'XPAR': ('Europe/Paris', '18:00'), 'XLON': ('Europe/London', '17:00'),
    'XTKS': ('Asia/Tokyo', '15:30'), 'XHKG': ('Asia/Hong_Kong', '16:10'),
    'XKRX': ('Asia/Seoul', '15:30'),
}
# Conservative early-close checkpoints matching the historical table. Venues
# absent here use the calendar's own scheduled close time. SX5E is handled
# separately: its benchmark calendar has no early-close checkpoint.
_EARLY_CHECKPOINT = {
    'XNYS': '13:00', 'XNAS': '13:00', 'XETR': '15:00',
    'XPAR': '23:59:59.999999', 'XLON': '13:00', 'XHKG': '12:10',
}
_LATE = {
    ('XKRX', date(2026, 11, 19)): '16:30',  # College Scholastic Ability Test
    ('XETR', date(2026, 5, 14)): '20:00',
    ('XETR', date(2026, 5, 25)): '20:00',
    ('XETR', date(2026, 6, 4)): '20:00',
}


@dataclass(frozen=True)
class Session:
    venue: str
    day: date  # exchange-local trading date
    close_athens: datetime  # scheduled close checkpoint, see _HOURS
    shortened: bool


@dataclass(frozen=True)
class SessionPlan:
    issue_date: date
    cutoff: datetime
    current: Mapping[str, Session | None]
    completed: Mapping[str, Session]
    comparison: Mapping[str, Session]


def _exchange_calendar(venue: str):
    """Return the installed offline calendar for a venue, or fail explicitly."""
    name = _CALENDARS[venue]
    try:
        from exchange_calendars import get_calendar
    except Exception as exc:
        raise CalendarError('exchange_calendars is unavailable offline') from exc
    try:
        return get_calendar(name)
    except Exception as exc:
        raise CalendarError(f'{venue}: exchange calendar {name} unavailable: {exc}') from exc


def _checked_calendar(venue: str, day: date):
    calendar = _exchange_calendar(venue)
    first = max(_FIRST, calendar.first_session.date())
    last = calendar.last_session.date()
    if not first <= day <= last:
        raise CalendarError(f'{venue}: calendar date outside {first}..{last}: {day!r}')
    return calendar


def market_session(venue: str, day: date) -> Session | None:
    """Return a scheduled session, or None only for a verified closed date."""
    if venue not in _HOURS:
        raise CalendarError(f'unknown venue: {venue!r}')
    if type(day) is not date:
        raise CalendarError(f'{venue}: calendar date must be a date: {day!r}')
    calendar = _checked_calendar(venue, day)
    if day.weekday() >= 5:
        return None
    if (venue, day) in _CLOSED_EXCEPTIONS:
        is_open = False
    elif (venue, day.strftime('%m-%d')) in _OPEN_EXCEPTIONS:
        is_open = True
    else:
        try:
            is_open = bool(calendar.is_session(day))
        except Exception as exc:
            raise CalendarError(f'{venue}: exchange calendar has no session for {day}: {exc}') from exc
    if not is_open:
        return None
    tz, regular_end = _HOURS[venue]
    zone = ZoneInfo(tz)
    end, shortened = regular_end, False
    if venue != 'SX5E':
        try:
            actual = calendar.session_close(day).tz_convert(zone)
        except Exception as exc:
            raise CalendarError(f'{venue}: exchange calendar has no close for {day}: {exc}') from exc
        if actual.time() < time.fromisoformat(_REGULAR_CLOSE[venue]):
            shortened = True
            end = _EARLY_CHECKPOINT.get(venue, actual.strftime('%H:%M'))
    if not shortened:
        end = _LATE.get((venue, day), end)
    close = datetime.combine(day, time.fromisoformat(end), zone)
    return Session(venue, day, close.astimezone(ATHENS), shortened)


def international_issue_day(day: date) -> bool:
    """True when any covered US/Europe/Asia cash venue has a session that weekday."""
    if type(day) is not date:
        raise CalendarError('issue day must be a date')
    if day.weekday() >= 5:
        for venue in _HOURS:
            _checked_calendar(venue, day)
        return False
    return any(market_session(venue, day) is not None for venue in _HOURS)


def select_sessions(issue_date: date, *, as_of: datetime | None = None) -> SessionPlan:
    """Select independent latest and prior completed sessions, never quote-led.

    Default to the edition clock, 08:40 Athens. Explicit aware as_of is useful
    for close-boundary tests or a separately authorized late review; it must
    refer to the same Athens issue date. A current Asia session whose close is
    still ahead is not completed. The previous print is not a current close.
    """
    if type(issue_date) is not date:
        raise CalendarError('issue_date must be a date')
    if as_of is None:
        cutoff = datetime.combine(issue_date, time(8, 40), ATHENS)
    elif isinstance(as_of, datetime) and as_of.utcoffset() is not None:
        cutoff = as_of.astimezone(UTC).astimezone(ATHENS)
        if cutoff.date() != issue_date:
            raise CalendarError('as_of must fall on the Athens issue date')
    else:
        raise CalendarError('as_of must be timezone-aware')
    current = {venue: market_session(venue, issue_date) for venue in _HOURS}
    latest, previous = {}, {}
    for venue, session in current.items():
        found = []
        probe = issue_date
        while len(found) < 2:
            if session and session.close_athens.astimezone(UTC) <= cutoff.astimezone(UTC):
                found.append(session)
                if len(found) == 2:
                    break
            probe -= DAY
            session = market_session(venue, probe)
        latest[venue], previous[venue] = found
    return SessionPlan(issue_date, cutoff, MappingProxyType(current),
                       MappingProxyType(latest), MappingProxyType(previous))


# Discovery paths for manual review/probes. Inclusion does NOT mean an
# automatic parser or comprehensive release/consensus coverage exists.
SOURCE_PATHS = MappingProxyType({
    'BEA': ('https://www.bea.gov/news/schedule/full', 'https://apps.bea.gov/API/signup/release_dates.json'),
    'BLS': ('https://www.bls.gov/schedule/',),
    'Fed': ('https://www.federalreserve.gov/newsevents/calendar.htm',),
    'DOL': ('https://oui.doleta.gov/unemploy/claims.asp',),
    'Conference Board': ('https://www.conference-board.org/topics/consumer-confidence',),
    'Eurostat': ('https://ec.europa.eu/eurostat/web/main/news/release-calendar',),
    'ECB': ('https://www.ecb.europa.eu/press/calendars/weekly/html/index.en.html',),
    'ifo': ('https://www.ifo.de/en/survey/ifo-business-climate-index-germany',),
    'S&P Global': ('https://www.pmi.spglobal.com/',),
    'Census': ('https://www.census.gov/economic-indicators/',),
    'European Commission': ('https://economy-finance.ec.europa.eu/economic-forecast-and-surveys/business-and-consumer-surveys_en',),
})
_US = ('BEA', 'BLS', 'Fed', 'DOL', 'Conference Board', 'Census')
_EU = ('Eurostat', 'ECB', 'ifo', 'European Commission')
SLOT_PUBLISHERS = MappingProxyType({'watch.US': _US, 'watch.EU': _EU,
                                    'previous.US': _US, 'previous.EU': _EU})
# Allow other article/release paths on the dedicated official sites, but not
# arbitrary content on the shared europa.eu domain. Exact hosts, not suffixes.
_SOURCE_LOCATIONS = {
    'BEA': {'www.bea.gov': '/', 'apps.bea.gov': '/API/signup/release_dates.json'},
    'BLS': {'www.bls.gov': '/'},
    'Fed': {'www.federalreserve.gov': '/'},
    'DOL': {'oui.doleta.gov': '/', 'www.dol.gov': '/'},
    'Conference Board': {'www.conference-board.org': '/'},
    'Eurostat': {'ec.europa.eu': '/eurostat/'},
    'ECB': {'www.ecb.europa.eu': '/'},
    'ifo': {'www.ifo.de': '/'},
    'S&P Global': {'www.pmi.spglobal.com': '/', 'www.spglobal.com': '/'},
    'Census': {'www.census.gov': '/'},
    'European Commission': {'economy-finance.ec.europa.eu': '/',
                            'ec.europa.eu': '/economy_finance/db_indicators/surveys/documents/calendar/'},
}
# Consensus-only provenance: pre-release expectations are aggregated, not
# published by the issuing agency. Prior and actual stay bound to the official
# issuer; only `consensus` may cite these approved locations.
CONSENSUS_SOURCES = MappingProxyType({'Econoday': {'global.econoday.com': '/'}})
_NY = ZoneInfo('America/New_York')
_PUBLISHER_ZONES = {**dict.fromkeys(('BEA', 'BLS', 'Fed', 'DOL', 'Conference Board', 'Census'), _NY),
                    'Eurostat': ZoneInfo('Europe/Luxembourg'),
                    'ECB': ZoneInfo('Europe/Berlin'), 'ifo': ZoneInfo('Europe/Berlin'),
                    'European Commission': ZoneInfo('Europe/Brussels')}
_ISO_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?'
                       r'(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])')
_DECIMAL = re.compile(r'[+-]?[0-9]+(?:\.[0-9]+)?')


def _record(data, required, optional, label):
    if not isinstance(data, dict) or not required <= data.keys() or data.keys() - required - optional:
        raise CalendarError(f'{label}: missing or unexpected fields')
    return data


def _list(data, label):
    if not isinstance(data, list):
        raise CalendarError(f'{label}: expected an array')
    return data


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise CalendarError(f'{label}: expected nonempty text')
    return value


def _date(value, label):
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise CalendarError(f'{label}: expected YYYY-MM-DD')


def _instant(value, label):
    if isinstance(value, str) and _ISO_TIME.fullmatch(value) and not value.endswith('-00:00'):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    raise CalendarError(f'{label}: expected ISO date/time with explicit UTC offset')


def _athens_time(value, label):
    instant = _instant(value, label)
    local = instant.astimezone(ATHENS)
    if instant.utcoffset() != local.utcoffset():
        raise CalendarError(f'{label}: not the Europe/Athens offset at that instant')
    return local


def bea_release_time(schedule: dict, series: str, release_date: date) -> datetime:
    """Parse a named series from a saved BEA release_dates.json, without fetching.

    The requested date is BEA's US Eastern date. Return the exact Athens time
    only for a unique match; missing/malformed/ambiguous means unconfirmed, not
    'no release'. This schedule does not certify period, prior or consensus.
    """
    label = f'BEA {series!r} {release_date}'
    _text(series, 'BEA series')
    if type(release_date) is not date or not isinstance(schedule, dict):
        raise CalendarError(f'{label}: invalid schedule or date')
    row = schedule.get(series)
    if not isinstance(row, dict):
        raise CalendarError(f'{label}: missing series')
    instants = (_instant(raw, label).astimezone(UTC)
                for raw in _list(row.get('release_dates'), label))
    found = {t for t in instants if t.astimezone(_NY).date() == release_date}
    if len(found) != 1:
        raise CalendarError(f'{label}: no unique scheduled time')
    return found.pop().astimezone(ATHENS)


def _source(data, plan, locations, label):
    _record(data, {'publisher', 'url', 'date', 'checked_at', 'excerpt'}, set(), label)
    publisher = _text(data['publisher'], f'{label} publisher')
    raw = _text(data['url'], f'{label} URL')
    try:
        if any(c.isspace() for c in raw) or '\\' in raw:
            raise ValueError
        url = urlsplit(raw)
        path = url.path
        prefix = locations.get(publisher, {}).get(url.netloc.lower())
        if (url.scheme != 'https' or not prefix or not path.startswith(prefix)
                or (not prefix.endswith('/') and path != prefix)
                or any(c in path.lower() for c in ('%2f', '%2e', '%5c'))
                or any(part in ('.', '..') for part in path.split('/'))):
            raise ValueError
    except ValueError as exc:
        raise CalendarError(f'{label}: URL is not on an allowed official publisher path') from exc
    _text(data['excerpt'], f'{label} excerpt')
    checked = _instant(data['checked_at'], f'{label} checked_at').astimezone(UTC)
    if checked > plan.cutoff.astimezone(UTC):
        raise CalendarError(f'{label}: checked after the edition cutoff')
    return publisher, _date(data['date'], f'{label} date'), checked


def _has_text(excerpt, phrase):
    return ' '.join(phrase.casefold().split()) in ' '.join(excerpt.casefold().split())


def _event(row, plan, slot_dates, coverage):
    label = 'event'
    _record(row, {'id', 'slot', 'name', 'period', 'unit', 'source_at', 'athens_at', 'source'},
            {'prior', 'consensus', 'actual'}, label)
    for field in ('id', 'slot', 'name', 'period', 'unit'):
        _text(row[field], f'{label} {field}')
    label = f'event {row["id"]}'
    slot = row['slot']
    if slot not in coverage or coverage[slot]['status'] != 'reviewed':
        status = coverage.get(slot, {}).get('status', 'unknown')
        raise CalendarError(f'{label}: slot {slot} is {status}, not reviewed')
    when = _athens_time(row['athens_at'], label)
    official_time = _instant(row['source_at'], f'{label} source time')
    if when.astimezone(UTC) != official_time.astimezone(UTC) or when.date() != slot_dates[slot]:
        raise CalendarError(f'{label}: official and Athens times or slot date do not match')
    _, region = slot.split('.')
    if region == 'US':
        ny_day = when.astimezone(_NY).date()
        if ny_day != slot_dates[slot] or market_session('XNYS', ny_day) is None:
            raise CalendarError(f'{label}: US event belongs to a different or closed New York session')
    publisher, source_day, _ = _source(row['source'], plan, _SOURCE_LOCATIONS, label)
    zone = _PUBLISHER_ZONES.get(publisher, official_time.tzinfo)
    if publisher not in SLOT_PUBLISHERS[slot] or source_day != when.astimezone(zone).date():
        raise CalendarError(f'{label}: wrong publisher or source date for slot')
    if not _has_text(row['source']['excerpt'], row['name']):
        raise CalendarError(f'{label}: event name absent from the source excerpt')
    watch = slot.startswith('watch.')
    event_utc = when.astimezone(UTC)
    if watch:
        if 'actual' in row or event_utc <= plan.cutoff.astimezone(UTC):
            raise CalendarError(f'{label}: watch requires a scheduled release, not a past print or actual')
    elif 'actual' not in row or event_utc > plan.cutoff.astimezone(UTC):
        raise CalendarError(f'{label}: previous slot requires an already released actual')
    for field in ('prior', 'consensus', 'actual'):
        if field not in row:
            continue
        metric_label = f'{label} {field}'
        metric = _record(row[field], {'value', 'source'}, set(), metric_label)
        val = _text(metric['value'], metric_label)
        if not _DECIMAL.fullmatch(val):
            raise CalendarError(f'{metric_label}: expected a finite decimal string')
        # Prior and actual must come from the issuing agency; a pre-release
        # consensus may also come from an approved consensus-only source.
        locations = (_SOURCE_LOCATIONS if field != 'consensus'
                     else {**_SOURCE_LOCATIONS, **CONSENSUS_SOURCES})
        who, dated, checked = _source(metric['source'], plan, locations, metric_label)
        allowed = {publisher} | (set(CONSENSUS_SOURCES) if field == 'consensus' else set())
        if (who not in allowed or dated > source_day or dated > checked.astimezone(zone).date()
                or (field == 'actual' and (dated != source_day or checked < event_utc))
                or (field == 'consensus' and checked >= event_utc)):
            raise CalendarError(f'{metric_label}: wrong issuer, date or observation time')
        # Numeric token, not a matching substring (3.2 is not 13.2 or 3.25).
        local_value = re.escape(val).replace(r'\.', '[.,]').replace(r'\-', '[-−]')
        if not re.search(r'(?<![\d.,+−-])' + local_value + r'(?!\d|[.,]\d)', metric['source']['excerpt']):
            raise CalendarError(f'{metric_label}: number absent from source excerpt')


def validate_evidence(issue_date: date, packet: dict, *, as_of: datetime | None = None,
                      optional_slots=(), required_rationale: Mapping[str, str] | None = None,
                      rationale_sources: Mapping[str, tuple[str, ...]] | None = None) -> dict:
    """Gate a trusted reviewer/upstream verifier's JSON-shaped packet.

    Required: issue_date, coverage, events, rationales. Optional: lead (event
    id). Coverage is dated by Athens issue day (watch) / regional completed
    session day before the issue date (previous); even a late review does not
    move issue-day events to previous. Each reviewed slot needs an issue-day source
    check for EVERY publisher in SLOT_PUBLISHERS. Omit watch.US on a NYSE
    closure; this gate derives market_closed, not a claim about releases.
    Optional slots must be approved OUTSIDE the packet; send status unavailable
    with date and reason and no rows. Never read this as a verified empty day.

    Each source has publisher, HTTPS url, date, checked_at, excerpt. For a
    calendar check `date` means the checked agenda date, for an event the
    publisher's local release date, for a metric/rationale its source date.
    `source_at` is an offset-aware transcription of the actual publisher
    time; `athens_at` is that same instant expressed in Athens. Prior/consensus
    are optional only when not used (both required for lead); actual is
    required for previous. Consensus must be confirmed BEFORE release. Prior
    and actual must cite the issuing agency; consensus may instead cite an
    approved consensus-only source (CONSENSUS_SOURCES, Econoday) because the
    issuer does not publish expectations.
    `required_rationale` maps qualifying symbols to venue IDs from parent
    market checks. Extra official rationale publishers can be explicitly
    approved by parent (publisher -> tuple of exact official HTTPS URLs).

    This does not fetch or authenticate the excerpts, infer meaning from them,
    or claim global coverage. Review the source bytes, release/series, date,
    time, revisions, consensus methodology and causal attribution upstream;
    a valid URL alone or unaudited generated packet is NOT evidence. Return a
    detached JSON-ready record, or raise CalendarError; no send permission.
    """
    plan = select_sessions(issue_date, as_of=as_of)
    if issue_date.weekday() >= 5:
        raise CalendarError('no daily issue on a weekend')
    _record(packet, {'issue_date', 'coverage', 'events', 'rationales'}, {'lead'}, 'evidence')
    if _date(packet['issue_date'], 'evidence issue_date') != issue_date:
        raise CalendarError('evidence issue_date does not match edition')
    allowed_omissions = set(optional_slots)
    if allowed_omissions - SLOT_PUBLISHERS.keys():
        raise CalendarError('optional_slots: unknown slot')
    closed = plan.current['XNYS'] is None
    prior_issue = {v: (plan.comparison[v] if s.day == issue_date else s)
                   for v, s in plan.completed.items()}
    slot_dates = {'watch.US': issue_date, 'watch.EU': issue_date,
                  'previous.US': prior_issue['XNYS'].day, 'previous.EU': prior_issue['SX5E'].day}
    required_slots = set(slot_dates) - ({'watch.US'} if closed else set())
    raw_coverage = _record(packet['coverage'], required_slots, set(), 'coverage')
    coverage = {}
    if closed:
        coverage['watch.US'] = {'status': 'market_closed', 'date': issue_date.isoformat(),
                                'source_url': MARKET_SOURCES['XNYS'][0]}
    for slot, entry in raw_coverage.items():
        label = f'coverage {slot}'
        _record(entry, {'status', 'date'}, {'sources', 'reason'}, label)
        if _date(entry['date'], label) != slot_dates[slot]:
            raise CalendarError(f'{label}: wrong scope date')
        if entry['status'] == 'unavailable' and slot in allowed_omissions:
            _record(entry, {'status', 'date', 'reason'}, set(), label)
            _text(entry['reason'], f'{label} omission reason')
        elif entry['status'] == 'reviewed':
            _record(entry, {'status', 'date', 'sources'}, set(), label)
            seen = set()
            for check in _list(entry['sources'], label):
                publisher, dated, checked = _source(check, plan, _SOURCE_LOCATIONS, label)
                if dated != slot_dates[slot] or checked.astimezone(ATHENS).date() != issue_date or publisher in seen:
                    raise CalendarError(f'{label}: stale, mismatched or duplicate publisher check')
                seen.add(publisher)
            if seen != set(SLOT_PUBLISHERS[slot]):
                raise CalendarError(f'{label}: incomplete official publisher set')
        else:
            raise CalendarError(f'{label}: not reviewed or not permitted unavailable')
        coverage[slot] = entry

    watch, previous, ids, releases = [], [], set(), set()
    for row in _list(packet['events'], 'events'):
        _event(row, plan, slot_dates, coverage)
        key = (row['source']['publisher'], row['name'].casefold(), row['period'].casefold(), row['unit'].casefold())
        if row['id'] in ids or key in releases:
            raise CalendarError(f'duplicate event: {row["id"]}')
        ids.add(row['id'])
        releases.add(key)
        (watch if row['slot'].startswith('watch.') else previous).append(row)
    lead = packet.get('lead')
    if watch:
        lead_row = next((r for r in watch if r['id'] == lead), None)
        if lead_row is None or not {'prior', 'consensus'} <= lead_row.keys():
            raise CalendarError('watch lead requires a named event with confirmed prior and consensus')
        watch.sort(key=lambda r: (r['id'] != lead, _athens_time(r['athens_at'], 'watch time').astimezone(UTC)))
    elif lead is not None:
        raise CalendarError('watch lead without a reviewed watch event')

    required = dict(required_rationale or {})
    rationale_locations = dict(_SOURCE_LOCATIONS)
    extra_urls = rationale_sources or {}
    if extra_urls.keys() & rationale_locations.keys():
        raise CalendarError('rationale_sources may not replace built-in publishers')
    rationales, rationale_symbols = _list(packet['rationales'], 'rationales'), set()
    for row in rationales:
        _record(row, {'symbol', 'venue', 'event', 'event_at', 'reason', 'source'}, set(), 'rationale')
        for field in ('symbol', 'venue', 'event', 'reason'):
            _text(row[field], f'rationale {field}')
        symbol, venue = row['symbol'], row['venue']
        label = f'rationale {symbol}'
        if venue not in plan.completed or (symbol in required and required[symbol] != venue) or symbol in rationale_symbols:
            raise CalendarError(f'{label}: wrong venue or duplicate rationale')
        when = _athens_time(row['event_at'], label)
        session = plan.completed[venue] if _HOURS[venue][0].startswith('Asia/') else prior_issue[venue]
        session_zone = ZoneInfo(_HOURS[venue][0])
        if when.astimezone(session_zone).date() != session.day or when.astimezone(UTC) > session.close_athens.astimezone(UTC):
            raise CalendarError(f'{label}: event must be on the covered venue day and not after its close')
        src, locations = row['source'], rationale_locations
        if isinstance(src, dict) and isinstance(src.get('publisher'), str) and isinstance(src.get('url'), str):
            if src['url'] in extra_urls.get(src['publisher'], ()):
                try:
                    url = urlsplit(src['url'])
                except ValueError as exc:
                    raise CalendarError(f'{label}: malformed rationale URL') from exc
                locations = rationale_locations | {src['publisher']: {url.netloc.lower(): url.path or '/'}}
            elif src['publisher'] in extra_urls:
                raise CalendarError(f'{label}: additional publisher URL not explicitly approved')
        _, dated, checked = _source(src, plan, locations, label)
        if not session.day <= dated <= checked.astimezone(session_zone).date() or checked < when.astimezone(UTC):
            raise CalendarError(f'{label}: incompatible dated source')
        if not _has_text(src['excerpt'], row['event']):
            raise CalendarError(f'{label}: named event absent from the source excerpt')
        rationale_symbols.add(symbol)
    if missing := required.keys() - rationale_symbols:
        raise CalendarError('required rationale missing: ' + ', '.join(sorted(missing)))
    return deepcopy({'issue_date': issue_date.isoformat(), 'cutoff': plan.cutoff.isoformat(),
                     'coverage': coverage, 'lead': lead, 'watch': watch, 'previous': previous,
                     'rationales': rationales})


def validate_ff_evidence(issue_date: date, packet: dict, *, as_of: datetime | None = None) -> dict:
    """Gate a Forex Factory high-impact packet (the standard calendar route).

    The feed is an aggregator: prior and forecast are its verbatim strings and
    no `actual` exists, so `previous` rows are never synthesized here. High
    impact only; countries USD/EUR/GBP; every timestamp converted to Athens
    and required to fall on the issue day.
    """
    plan = select_sessions(issue_date, as_of=as_of)
    if issue_date.weekday() >= 5:
        raise CalendarError('no daily issue on a weekend')
    if packet.get('source_route') != 'forex_factory':
        raise CalendarError('not a Forex Factory packet')
    if _date(packet.get('issue_date'), 'ff issue_date') != issue_date:
        raise CalendarError('ff evidence issue_date does not match edition')
    digest = packet.get('feed_sha256')
    if not isinstance(digest, str) or len(digest) != 64:
        raise CalendarError('ff packet without feed digest')
    coverage_raw = _record(packet.get('coverage'), {'watch.US', 'watch.EU'}, set(), 'ff coverage')
    coverage = {}
    for slot, entry in coverage_raw.items():
        label = f'ff coverage {slot}'
        _record(entry, {'status', 'date', 'sources'}, set(), label)
        if entry['status'] != 'reviewed' or _date(entry['date'], label) != issue_date:
            raise CalendarError(f'{label}: not reviewed for the issue day')
        for check in _list(entry['sources'], label):
            _record(check, {'publisher', 'url', 'date', 'checked_at', 'excerpt'}, set(), label)
            if check['publisher'] != 'Forex Factory':
                raise CalendarError(f'{label}: wrong publisher')
            parts = urlsplit(check['url'])
            if (parts.scheme, parts.netloc.lower()) not in {
                    ('https', 'nfs.faireconomy.media'), ('https', 'www.forexfactory.com')}:
                raise CalendarError(f'{label}: foreign feed URL')
            checked = _instant(check['checked_at'], f'{label} checked_at')
            if checked.astimezone(ATHENS).date() != issue_date:
                raise CalendarError(f'{label}: stale check')
            if checked > plan.cutoff.astimezone(UTC):
                raise CalendarError(f'{label}: checked after the edition cutoff')
            _text(check['excerpt'], f'{label} excerpt')
        coverage[slot] = entry
    events, ids = [], set()
    for row in _list(packet.get('events'), 'ff events'):
        _record(row, {'id', 'slot', 'impact', 'country', 'name', 'period', 'unit', 'source',
                      'source_at', 'athens_at'}, {'prior', 'consensus', 'released'}, 'ff event')
        if row['slot'] not in ('watch.US', 'watch.EU'):
            raise CalendarError('ff event: wrong slot')
        if row['impact'] not in ('High', 'Medium') or row['country'] not in (
                'USD', 'EUR', 'GBP', 'JPY', 'CNY', 'CHF'):
            raise CalendarError('ff event: only high/medium-impact USD/EUR/GBP/JPY/CNY/CHF rows are permitted')
        if row['id'] in ids:
            raise CalendarError('ff event: duplicate id')
        ids.add(row['id'])
        when = _athens_time(row['athens_at'], 'ff event athens_at')
        week_end = issue_date + timedelta(days=4 - issue_date.weekday())
        if not issue_date <= when.date() <= week_end:
            raise CalendarError('ff event: time outside the issue week')
        if 'released' in row and not isinstance(row['released'], bool):
            raise CalendarError('ff event: released must be a boolean')
        _text(row['name'], 'ff event name')
        src = row['source']
        _record(src, {'publisher', 'url', 'date', 'checked_at', 'excerpt'}, set(), 'ff event source')
        if src['publisher'] != 'Forex Factory':
            raise CalendarError('ff event: wrong publisher')
        parts = urlsplit(src['url'])
        if (parts.scheme, parts.netloc.lower()) not in {
                ('https', 'nfs.faireconomy.media'), ('https', 'www.forexfactory.com')}:
            raise CalendarError('ff event: foreign feed URL')
        for side in ('prior', 'consensus'):
            if side in row:
                _record(row[side], {'value'}, {'source'}, f'ff event {side}')
                _text(row[side]['value'], f'ff event {side} value')
        events.append(row)
    lead = packet.get('lead')
    if events:
        if lead not in ids:
            raise CalendarError('ff lead must name a listed event')
    elif lead is not None:
        raise CalendarError('ff lead without events')
    return deepcopy({'issue_date': issue_date.isoformat(), 'cutoff': plan.cutoff.isoformat(),
                     'coverage': coverage, 'lead': lead, 'watch': events,
                     'previous': [], 'rationales': []})


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CalendarError(f'duplicate evidence JSON key: {key}')
        result[key] = value
    return result


def load_evidence(issue_date: date, path: str | Path, **policy) -> dict:
    """Load a dated input file and validate it, without writes or network I/O."""
    try:
        packet = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=_unique_fields)
    except (OSError, ValueError) as exc:
        raise CalendarError(f'evidence {path}: {exc}') from exc
    if isinstance(packet, dict) and packet.get('source_route') == 'forex_factory':
        return validate_ff_evidence(issue_date, packet, **policy)
    return validate_evidence(issue_date, packet, **policy)
