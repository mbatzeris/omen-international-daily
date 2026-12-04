"""Deterministic pre-08:40 calendar packet builder for the daily edition.

Fetches the official publisher agendas, assembles the packet shape that
``daily_calendar.validate_evidence`` accepts, validates it, and only then
publishes ``work/review-inputs/<issue>/calendar.json`` together with the saved
source bytes and ``SOURCES.md``.

House rules enforced here:
- every URL is either a documented publisher entry point or a navigation
  parameter on that entry point; nothing is guessed;
- every excerpt is a verbatim, whitespace-normalised window of the saved bytes;
- every number is read from the issuer's own page (prior/actual) or from the
  approved consensus-only publisher (Econoday); the only transformation is an
  exact unit conversion (thousands to millions), declared in SOURCES.md;
- a scheduled watch release whose time has already passed at fetch time is a
  hold, not a row;
- a required coverage publisher that cannot be fetched is a hold;
- an event whose prior/actual/consensus cannot be verified is omitted and
  listed in SOURCES.md, never filled in.

The module has no writer, renderer or delivery path.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timezone
from pathlib import Path
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import daily_calendar as calendar


ROOT = Path(__file__).resolve().parents[1]
ATHENS = calendar.ATHENS
UTC = timezone.utc
NY = ZoneInfo('America/New_York')
BRUSSELS = ZoneInfo('Europe/Brussels')
LUXEMBOURG = ZoneInfo('Europe/Luxembourg')

MONTHS = {name: number for number, name in enumerate(
    ('January', 'February', 'March', 'April', 'May', 'June', 'July',
     'August', 'September', 'October', 'November', 'December'), 1)}
MONTH_NAMES = {number: name for name, number in MONTHS.items()}

REQUEST_TIMEOUT = 25
REQUEST_ATTEMPTS = 2
RENDER_TIMEOUT = 90
EXCERPT_LIMIT = 1200


@dataclass
class Response:
    url: str
    final_url: str
    status: int
    body: bytes
    fetched_at: datetime
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == 200 and bool(self.body)


@dataclass
class Page:
    """One retrieved publisher document plus its extraction."""

    key: str
    publisher: str
    url: str
    response: Response
    retrieval: str = 'curl_cffi chrome'
    _text: str | None = field(default=None, repr=False)

    def text(self) -> str:
        if self._text is None:
            self._text = extract_text(self.response.body, self.response.final_url)
        return self._text

    def html(self) -> str:
        body = self.response.body
        head = body[:512].lstrip().lower()
        if head.startswith(b'<!doctype') or head.startswith(b'<html') or b'<html' in head:
            return body.decode('utf-8', 'replace')
        return self.text()


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


class Client:
    """TLS-impersonating HTTP client and headless renderer.

    ``curl_cffi`` is used because several official publishers (BLS in
    particular) refuse a plain ``curl``/requests handshake. The renderer is
    needed for Eurostat, whose release calendar is a JavaScript application and
    whose JSON endpoint returns an empty body without the portlet state.
    """

    def __init__(self, *, timeout: int = REQUEST_TIMEOUT, attempts: int = REQUEST_ATTEMPTS):
        self.timeout = timeout
        self.attempts = attempts

    def get(self, url: str) -> Response:
        from curl_cffi import requests

        last: Exception | None = None
        for attempt in range(self.attempts + 1):
            try:
                response = requests.get(url, impersonate='chrome', timeout=self.timeout,
                                        allow_redirects=True,
                                        headers={'Accept-Language': 'en-GB,en;q=0.9'})
                result = Response(url=url, final_url=str(response.url), status=response.status_code,
                                  body=bytes(response.content), fetched_at=datetime.now(ATHENS))
                if response.status_code >= 500 and attempt < self.attempts:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return result
            except Exception as exc:  # curl_cffi raises several transport types
                last = exc
                if attempt < self.attempts:
                    time.sleep(1.5 * (attempt + 1))
                    continue
        return Response(url=url, final_url=url, status=0, body=b'',
                        fetched_at=datetime.now(ATHENS),
                        error=f'{type(last).__name__}: {last}' if last else 'unreachable')

    def render(self, url: str) -> Response:
        browser = shutil.which('chromium-browser') or shutil.which('chromium') or shutil.which('google-chrome')
        if not browser:
            return Response(url=url, final_url=url, status=0, body=b'',
                            fetched_at=datetime.now(ATHENS),
                            error='no headless browser available for the JS-rendered calendar')
        # Snap-confined chromium cannot write a profile under the workspace
        # scratch tree; /tmp is inside its AppArmor profile.
        profile = tempfile.mkdtemp(prefix='calendar-render-', dir='/tmp')
        try:
            command = [browser, '--headless=new', '--no-sandbox', '--disable-gpu',
                       '--disable-dev-shm-usage', '--hide-scrollbars', '--no-first-run',
                       f'--user-data-dir={profile}', '--virtual-time-budget=15000',
                       '--dump-dom', url]
            run = subprocess.run(command, capture_output=True, timeout=RENDER_TIMEOUT)
            body = run.stdout or b''
            if run.returncode != 0 or not body:
                detail = (run.stderr or b'').decode('utf-8', 'replace')
                detail = ' '.join(detail.split())[:240]
                return Response(url=url, final_url=url, status=0, body=b'',
                                fetched_at=datetime.now(ATHENS),
                                error=f'headless render failed ({run.returncode}): {detail}')
            return Response(url=url, final_url=url, status=200, body=body,
                            fetched_at=datetime.now(ATHENS))
        except (OSError, subprocess.SubprocessError) as exc:
            return Response(url=url, final_url=url, status=0, body=b'',
                            fetched_at=datetime.now(ATHENS),
                            error=f'headless render failed: {type(exc).__name__}: {exc}')
        finally:
            shutil.rmtree(profile, ignore_errors=True)


class Fetcher:
    """Fetches each URL once and keeps the archive/receipt ledger."""

    def __init__(self, client: Client, now: datetime):
        self.client = client
        self.now = now
        self.pages: dict[str, Page] = {}
        self.ordered: list[Page] = []
        self.receipts: list[dict] = []

    def page(self, key: str, url: str, *, publisher: str,
             render: bool = False) -> Page:
        if url in self.pages:
            return self.pages[url]
        response = self.client.render(url) if render else self.client.get(url)
        page = Page(key=key, publisher=publisher, url=url, response=response,
                    retrieval='headless chromium (rendered DOM)' if render else 'curl_cffi chrome')
        self.pages[url] = page
        self.ordered.append(page)
        self.receipts.append(receipt(page))
        return page


def receipt(page: Page) -> dict:
    response = page.response
    return {
        'id': page.key,
        'url': page.url,
        'final_url': response.final_url,
        'status': response.status,
        'bytes': len(response.body),
        'sha256': hashlib.sha256(response.body).hexdigest() if response.body else None,
        'fetched_utc': response.fetched_at.astimezone(UTC).isoformat(),
        'fetched_athens': response.fetched_at.isoformat(),
        'retrieval': page.retrieval,
        'error': response.error,
        'saved_as': None,
    }


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def norm(value: str) -> str:
    return ' '.join(str(value).split())


def extract_text(body: bytes, source: str = '') -> str:
    if not body:
        return ''
    if body[:4] == b'%PDF' or source.lower().endswith('.pdf'):
        try:
            import pymupdf
        except ImportError:  # pragma: no cover - the daily venv carries it
            return ''
        try:
            document = pymupdf.open(stream=body, filetype='pdf')
            return '\n'.join(page.get_text() for page in document)
        except Exception:
            return ''
    head = body[:512].lstrip().lower()
    if head.startswith(b'<!doctype') or head.startswith(b'<html') or b'<html' in head:
        soup = BeautifulSoup(body.decode('utf-8', 'replace'), 'lxml')
        for tag in soup(['script', 'style', 'noscript']):
            tag.decompose()
        return soup.get_text('\n')
    return body.decode('utf-8', 'replace')


def window(text: str, start: int, end: int) -> str:
    return norm(text[max(0, start):min(len(text), end)])[:EXCERPT_LIMIT]


def date_phrase(day: date) -> str:
    return f'{MONTH_NAMES[day.month]} {day.day}, {day.year}'


MONTH_LOOKUP = {**MONTHS, **{name[:3]: number for name, number in MONTHS.items()}}


def parse_month_day(value: str) -> tuple[int, int] | None:
    match = re.search(r'(January|February|March|April|May|June|July|August|'
                      r'September|October|November|December|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)'
                      r'\s+(\d{1,2})', value)
    if not match:
        return None
    return MONTH_LOOKUP[match.group(1)], int(match.group(2))


def parse_clock(value: str) -> dtime | None:
    match = re.search(r'(\d{1,2}):(\d{2})\s*([AP]M)?', value, re.I)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    meridiem = (match.group(3) or '').upper()
    if meridiem == 'PM' and hour != 12:
        hour += 12
    if meridiem == 'AM' and hour == 12:
        hour = 0
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return None
    return dtime(hour, minute)


def athens_datetime(day: date, clock: dtime, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, clock, zone)


def decimal_token(raw: str) -> str | None:
    """Return the first finite decimal in an issuer cell, dot-separated.

    Commas are thousands separators, not decimal separators, in these tables.
    The sign is retained when the cell carries one; a word-only direction is
    never converted into a sign.
    """
    if raw is None:
        return None
    text = str(raw).replace(',', '').replace('$', '').replace('%', '').replace('−', '-')
    match = re.search(r'[-+]?\d+(?:\.\d+)?', text)
    if not match:
        return None
    return match.group(0)


# ---------------------------------------------------------------------------
# Publisher pages and coverage excerpts
# ---------------------------------------------------------------------------


def month_name(number: int) -> str:
    return MONTH_NAMES[number].lower()


def bls_url(day: date) -> str:
    return f'https://www.bls.gov/schedule/{day.year}/{day.month:02d}_sched.htm'


def fed_url(day: date) -> str:
    return f'https://www.federalreserve.gov/newsevents/{day.year}-{month_name(day.month)}.htm'


def census_url(day: date) -> str:
    return f'https://www.census.gov/economic-indicators/calendar-listview-{day.year}.html'


def eurostat_url(day: date) -> str:
    stamp = datetime.combine(day, dtime(12, 0), LUXEMBOURG)
    millis = int(stamp.timestamp() * 1000)
    return ('https://ec.europa.eu/eurostat/web/main/news/release-calendar'
            f'?start={millis}&type=dayGridWeek')


COVERAGE_URLS = {
    'BEA': lambda day: 'https://www.bea.gov/news/schedule/full',
    'BLS': bls_url,
    'Fed': fed_url,
    'DOL': lambda day: 'https://www.dol.gov/newsroom/releases/eta',
    'Conference Board': lambda day: 'https://www.conference-board.org/topics/consumer-confidence',
    'Census': census_url,
    'Eurostat': eurostat_url,
    'ECB': lambda day: 'https://www.ecb.europa.eu/press/calendars/weekly/html/index.en.html',
    'ifo': lambda day: 'https://www.ifo.de/en/survey/ifo-business-climate-index-germany',
    'European Commission': lambda day: ('https://economy-finance.ec.europa.eu/economic-forecast-'
                                        'and-surveys/business-and-consumer-surveys/latest-business-'
                                        'and-consumer-surveys_en'),
}

RENDER_PUBLISHERS = {'Eurostat'}


def fetch_coverage(issue: date, plan: calendar.SessionPlan, fetcher: Fetcher) -> dict[tuple[str, date], Page]:
    pages: dict[tuple[str, date], Page] = {}
    required: dict[str, date] = {}
    if plan.current['XNYS'] is not None:
        required['watch.US'] = issue
    required['watch.EU'] = issue
    required['previous.US'] = plan.completed['XNYS'].day
    required['previous.EU'] = plan.completed['SX5E'].day
    for slot, day in required.items():
        for publisher in calendar.SLOT_PUBLISHERS[slot]:
            key = (publisher, day)
            if key in pages:
                continue
            url = COVERAGE_URLS[publisher](day)
            slug = re.sub(r'[^a-z0-9]+', '-', publisher.lower()).strip('-')
            pages[key] = fetcher.page(f'{slug}-agenda-{day:%Y%m%d}', url, publisher=publisher,
                                      render=publisher in RENDER_PUBLISHERS)
    return pages


def bea_rows(text: str) -> list[dict]:
    soup = BeautifulSoup(text, 'lxml')
    rows = []
    for tr in soup.select('table tr'):
        cells = [norm(cell.get_text(' ', strip=True)) for cell in tr.find_all(['th', 'td'], recursive=False)]
        if len(cells) < 3:
            continue
        match = re.match(r'(January|February|March|April|May|June|July|August|September|'
                         r'October|November|December)\s+(\d{1,2})\s+(\d{1,2}:\d{2}\s*[AP]M)', cells[0])
        title = cells[2]
        if not match or not title or title.casefold() in ('release', 'news'):
            continue
        rows.append({'month': MONTHS[match.group(1)], 'day': int(match.group(2)),
                     'time': match.group(3), 'title': title,
                     'text': norm(tr.get_text(' ', strip=True))})
    return rows


def nearest_row(rows: list[dict], wanted: date) -> dict | None:
    if not rows:
        return None
    exact = [row for row in rows if row['month'] == wanted.month and row['day'] == wanted.day]
    if exact:
        return exact[0]
    ordered = sorted(rows, key=lambda row: (row['month'], row['day']))
    forward = [row for row in ordered if (row['month'], row['day']) > (wanted.month, wanted.day)]
    return forward[0] if forward else ordered[-1]


def bls_month_cells(text: str) -> dict[tuple[int, int], str]:
    soup = BeautifulSoup(text, 'lxml')
    cells: dict[tuple[int, int], str] = {}
    for cell in soup.select('td[id]'):
        match = re.fullmatch(r'd(\d{2})(\d{2})', cell.get('id') or '')
        if not match:
            continue
        month, day = int(match.group(1)), int(match.group(2))
        own = norm(cell.get_text(' ', strip=True))
        if re.fullmatch(r'\d{1,2}', own):
            row = cell.find_parent('tr')
            own = norm((row or cell).get_text(' ', strip=True))
        cells[(month, day)] = own
    return cells


def bls_entries(text: str) -> list[dict]:
    soup = BeautifulSoup(text, 'lxml')
    entries = []
    for cell in soup.select('td[id]'):
        match = re.fullmatch(r'd(\d{2})(\d{2})', cell.get('id') or '')
        if not match:
            continue
        month, day = int(match.group(1)), int(match.group(2))
        for paragraph in cell.find_all('p'):
            strong = paragraph.find('strong')
            if strong is None:
                continue
            title = norm(strong.get_text(' ', strip=True))
            body = norm(paragraph.get_text(' ', strip=True))
            if not title or title not in body:
                continue
            rest = body[len(title):].strip()
            clock_match = re.search(r'(\d{1,2}:\d{2}\s*[AP]M)\s*$', rest, re.I)
            if not clock_match:
                continue
            period = rest[:clock_match.start()].strip()
            entries.append({'month': month, 'day': day, 'title': title, 'period': period,
                            'time': clock_match.group(1), 'text': norm(paragraph.get_text(' ', strip=True))})
    return entries


def census_entries(text: str) -> list[dict]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    entries = []
    for index, line in enumerate(lines):
        match = re.fullmatch(r'(January|February|March|April|May|June|July|August|September|'
                             r'October|November|December) (\d{1,2}), (\d{4})', line)
        if not match or index == 0 or index + 1 >= len(lines):
            continue
        clock = re.fullmatch(r'\d{1,2}:\d{2}\s*[AP]M', lines[index + 1])
        if not clock:
            continue
        period = lines[index + 2] if index + 2 < len(lines) else ''
        entries.append({'month': MONTHS[match.group(1)], 'day': int(match.group(2)),
                        'year': int(match.group(3)), 'title': lines[index - 1],
                        'time': lines[index + 1], 'period': period,
                        'text': norm(' '.join(lines[index - 1:index + 3]))})
    unique = {}
    for entry in entries:
        unique[(entry['title'], entry['month'], entry['day'], entry['time'])] = entry
    return list(unique.values())


def ecb_entries(text: str) -> list[dict]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    entries = []
    current: date | None = None
    index = 0
    while index < len(lines):
        line = norm(lines[index])
        header = re.fullmatch(r'(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), '
                              r'(\d{1,2}) (January|February|March|April|May|June|July|August|'
                              r'September|October|November|December) (\d{4})', line)
        if header:
            current = date(int(header.group(4)), MONTHS[header.group(3)], int(header.group(2)))
            index += 1
            continue
        if current and lines[index] == 'Event:' and index + 1 < len(lines):
            name = lines[index + 1]
            clock = None
            for probe in range(index + 2, min(index + 8, len(lines))):
                if lines[probe] == 'Time:' and probe + 1 < len(lines):
                    clock = lines[probe + 1]
                    break
                if lines[probe] in ('Event:', 'Board member:'):
                    break
            if clock:
                entries.append({'date': current, 'name': name, 'time': clock,
                                'text': norm(f'{current:%A}, {current.day} {MONTH_NAMES[current.month]} '
                                             f'{current.year} Event: {name} Time: {clock}')})
            index += 2
            continue
        index += 1
    return entries


def fed_day_row(text: str, day: date) -> tuple[str, bool]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if not re.fullmatch(r'\d{1,2}(?:,\s*\d{1,2})+', line):
            continue
        numbers = [int(value) for value in re.findall(r'\d{1,2}', line)]
        if day.day not in numbers:
            continue
        label = lines[index - 1] if index > 0 else ''
        clock = lines[index - 2] if index > 1 else ''
        return norm(f'{clock} {label} {line}'), True
    return norm(' '.join(lines[:40])), False


def dol_entry(text: str, day: date) -> tuple[str, bool]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    wanted = date_phrase(day)
    for index, line in enumerate(lines):
        if line == wanted:
            return norm(' '.join(lines[index:index + 2])), True
    for index, line in enumerate(lines):
        if re.fullmatch(r'(January|February|March|April|May|June|July|August|September|'
                        r'October|November|December) \d{1,2}, \d{4}', line):
            return norm(' '.join(lines[index:index + 2])), False
    return norm(' '.join(lines[:20])), False


def cb_entry(text: str, day: date) -> tuple[str, bool]:
    match = re.search(r'Updated:\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s*'
                      r'((?:January|February|March|April|May|June|July|August|September|October|'
                      r'November|December) \d{1,2}, \d{4})', text)
    if not match:
        return norm(text[:300]), False
    dated = datetime.strptime(match.group(1), '%B %d, %Y').date()
    start = match.start()
    return window(text, start, start + 420), dated == day


def sp_entry(text: str, day: date) -> tuple[str, bool]:
    matches = list(re.finditer(r'((?:January|February|March|April|May|June|July|August|September|'
                               r'October|November|December) \d{2} \d{4}) \| (\d{2}:\d{2}) UTC', text))
    if not matches:
        return norm(text[:300]), False
    for match in matches:
        dated = datetime.strptime(match.group(1), '%B %d %Y').date()
        if dated == day:
            return window(text, match.start(), match.start() + 320), True
    return window(text, matches[0].start(), matches[0].start() + 320), False


def ifo_entry(text: str, day: date) -> tuple[str, bool]:
    matches = list(re.finditer(r'(\d{1,2} (?:January|February|March|April|May|June|July|August|'
                               r'September|October|November|December) \d{4})\s+(\d{1,2}:\d{2})\s*(?:CET|CEST)',
                               text))
    if not matches:
        return norm(text[:300]), False
    for match in matches:
        dated = datetime.strptime(match.group(1), '%d %B %Y').date()
        if dated == day:
            return window(text, match.start() - 40, match.start() + 120), True
    return window(text, matches[0].start() - 40, matches[0].start() + 120), False


def ec_updates(text: str) -> dict:
    answer = {}
    for match in re.finditer(r'(Latest|Next) update:\s*(.*?)\s*-\s*'
                             r'(\d{1,2} (?:January|February|March|April|May|June|July|August|'
                             r'September|October|November|December) \d{4})\.', text):
        answer[match.group(1).lower()] = {
            'text': norm(match.group(0)),
            'label': norm(match.group(2)),
            'date': datetime.strptime(match.group(3), '%d %B %Y').date(),
            'start': match.start(),
        }
    return answer


def ec_entry(text: str, day: date) -> tuple[str, bool]:
    updates = ec_updates(text)
    for key in ('latest', 'next'):
        entry = updates.get(key)
        if entry and entry['date'] == day:
            return entry['text'], True
    entry = updates.get('latest') or updates.get('next')
    return (entry['text'] if entry else norm(text[:300])), False


def eurostat_entry(text: str, day: date) -> tuple[str, bool]:
    token = f'{day:%a} {day:%d/%m}'
    position = text.find(token)
    if position < 0:
        week = re.search(r'This week\s+\d{1,2}\s+\w+\s+[–-]\s+\d{1,2}\s+\w+\s+\d{4}', text)
        return (norm(week.group(0)) if week else norm(text[:300])), False
    return window(text, position - 24, position + 420), True


def coverage_excerpt(publisher: str, page: Page, day: date) -> tuple[str, bool]:
    text = page.text()
    if publisher == 'BEA':
        row = nearest_row(bea_rows(page.html()), day)
        if row is None:
            return '', False
        return row['text'], row['month'] == day.month and row['day'] == day.day
    if publisher == 'BLS':
        cells = bls_month_cells(page.html())
        cell = cells.get((day.month, day.day))
        if cell:
            return cell, True
        return norm(text[:300]), False
    if publisher == 'Fed':
        return fed_day_row(text, day)
    if publisher == 'DOL':
        return dol_entry(text, day)
    if publisher == 'Conference Board':
        return cb_entry(text, day)
    if publisher == 'S&P Global':
        return sp_entry(text, day)
    if publisher == 'Census':
        entries = [entry for entry in census_entries(text) if entry['year'] == day.year]
        for entry in entries:
            if entry['month'] == day.month and entry['day'] == day.day:
                return entry['text'], True
        if entries:
            ordered = sorted(entries, key=lambda entry: (entry['month'], entry['day']))
            forward = [entry for entry in ordered if (entry['month'], entry['day']) > (day.month, day.day)]
            return (forward[0] if forward else ordered[-1])['text'], False
        return norm(text[:300]), False
    if publisher == 'Eurostat':
        return eurostat_entry(text, day)
    if publisher == 'ECB':
        entries = ecb_entries(text)
        for entry in entries:
            if entry['date'] == day:
                return entry['text'], True
        return (entries[0]['text'] if entries else norm(text[:300])), False
    if publisher == 'ifo':
        return ifo_entry(text, day)
    if publisher == 'European Commission':
        return ec_entry(text, day)
    return norm(text[:300]), False


def source_record(publisher: str, url: str, day: date, checked_at: datetime,
                  excerpt: str) -> dict:
    cleaned = norm(excerpt)[:EXCERPT_LIMIT]
    if not cleaned:
        raise calendar.CalendarError(f'{publisher}: empty excerpt')
    # The gate's ISO instant grammar has second precision and no fractional
    # seconds; truncate only the display precision, never the instant's zone.
    return {'publisher': publisher, 'url': url, 'date': day.isoformat(),
            'checked_at': checked_at.replace(microsecond=0).isoformat(),
            'excerpt': cleaned}


def build_coverage(issue: date, plan: calendar.SessionPlan,
                   pages: Mapping[tuple[str, date], Page],
                   notes: list[str]) -> tuple[dict, dict]:
    coverage: dict[str, dict] = {}
    meta: dict[tuple[str, str], tuple[bool, str]] = {}
    required: dict[str, date] = {}
    if plan.current['XNYS'] is not None:
        required['watch.US'] = issue
    required['watch.EU'] = issue
    required['previous.US'] = plan.completed['XNYS'].day
    required['previous.EU'] = plan.completed['SX5E'].day
    for slot, day in required.items():
        sources = []
        for publisher in calendar.SLOT_PUBLISHERS[slot]:
            page = pages[(publisher, day)]
            if not page.response.ok:
                detail = page.response.error or f'HTTP {page.response.status}'
                if page.response.status in (202, 403):
                    detail += ' (publisher bot challenge/block)'
                raise calendar.CalendarError(
                    f'coverage {slot}: {publisher} unreachable for {day} ({detail}: {page.url})')
            excerpt, present = coverage_excerpt(publisher, page, day)
            if not excerpt:
                raise calendar.CalendarError(
                    f'coverage {slot}: {publisher} returned no usable text for {day} ({page.url})')
            sources.append(source_record(publisher, page.url, day, page.response.fetched_at, excerpt))
            meta[(slot, publisher)] = (present, page.key)
            if not present:
                notes.append(f'{slot}: {publisher} carries no {date_phrase(day)} entry; '
                             f'the excerpt is the nearest dated item from the same page.')
        coverage[slot] = {'status': 'reviewed', 'date': day.isoformat(), 'sources': sources}
    return coverage, meta


# ---------------------------------------------------------------------------
# Econoday (consensus-only publisher)
# ---------------------------------------------------------------------------


def econoday_week_url(issue: date) -> str:
    return (f'https://global.econoday.com/byweek?day={issue.day}&month={issue.month}'
            f'&year={issue.year}&lid=0')


def econoday_day_events(html: str, issue: date) -> list[dict]:
    soup = BeautifulSoup(html, 'lxml')
    header_row = None
    for row in soup.find_all('tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) >= 3 and any('navwkday' in (cell.get('class') or []) for cell in cells):
            header_row = row
            break
    if header_row is None:
        return []
    headers = []
    for cell in header_row.find_all('td', recursive=False):
        text = norm(cell.get_text(' ', strip=True))
        parsed = parse_month_day(text)
        if not parsed:
            continue
        month, day_number = parsed
        year = issue.year
        if month - issue.month > 6:
            year -= 1
        elif issue.month - month > 6:
            year += 1
        try:
            headers.append(date(year, month, day_number))
        except ValueError:
            continue
    events_row = header_row.find_next(lambda tag: tag.name == 'tr' and tag.find('td', class_='events'))
    if events_row is None:
        return []
    cells = events_row.find_all('td', recursive=False)
    answer = []
    for day_value, cell in zip(headers, cells):
        if day_value != issue:
            continue
        for item in cell.select('div.econoevents'):
            link = item.find('a', href=True)
            fid_match = re.search(r'byevent\?fid=(\d+)', link['href']) if link else None
            clock_span = item.select_one('span.evnt_dt')
            if not link or not fid_match or clock_span is None:
                continue
            name = norm(link.get_text(' ', strip=True))
            if not name:
                continue
            answer.append({
                'name': name,
                'country': item.get('data-country') or '',
                'fid': fid_match.group(1),
                'time': norm(clock_span.get_text(' ', strip=True)),
                'has_consensus': bool(item.select_one('span.consensus-img')),
            })
    return answer


def econoday_event_url(fid: str, issue: date) -> str:
    return f'https://global.econoday.com/byevent?fid={fid}&year={issue.year}&lid=0'


def econoday_event(html: str) -> dict:
    text = norm(BeautifulSoup(html, 'lxml').get_text(' ', strip=True))
    released = re.search(r'Released On (\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}):(\d{2}):(\d{2}) ([AP]M)'
                         r' For ([A-Z][a-z]{2}), (\d{4})', text)
    if not released:
        raise ValueError('Econoday page carries no Released On line')
    hour = int(released.group(4)) + (12 if released.group(7) == 'PM' and int(released.group(4)) != 12 else 0)
    if released.group(7) == 'AM' and hour == 12:
        hour = 0
    when = datetime(int(released.group(3)), int(released.group(1)), int(released.group(2)),
                    hour, int(released.group(5)), int(released.group(6)), tzinfo=NY)
    metrics = []
    soup = BeautifulSoup(html, 'lxml')
    for table in soup.find_all('table'):
        rows = table.find_all('tr')
        if not rows:
            continue
        header = [norm(cell.get_text(' ', strip=True)) for cell in rows[0].find_all(['th', 'td'])]
        if 'Prior' not in header:
            continue
        for row in rows[1:]:
            cells = [norm(cell.get_text(' ', strip=True)) for cell in row.find_all(['th', 'td'])]
            if len(cells) < 2:
                continue
            label = cells[0]
            values = dict(zip(header[1:], cells[1:]))
            metrics.append({'label': label, 'prior': values.get('Prior'),
                            'consensus': values.get('Consensus'),
                            'actual': values.get('Actual'),
                            'text': norm(row.get_text(' ', strip=True))})
        if metrics:
            break
    if not metrics:
        raise ValueError('Econoday page carries no Prior/Consensus table')
    return {'when': when, 'period': f'{released.group(8)} {released.group(9)}', 'metrics': metrics}


def pick_metric(metrics: Iterable[dict], labels: Iterable[str]) -> dict | None:
    labels = [label.casefold() for label in labels]
    for wanted in labels:
        for metric in metrics:
            if wanted in metric['label'].casefold():
                return metric
    return None


def fetch_econoday_day(issue: date, fetcher: Fetcher, notes: list[str]) -> dict:
    page = fetcher.page(f'econoday-week-{issue:%Y%m%d}', econoday_week_url(issue),
                        publisher='Econoday')
    if not page.response.ok:
        notes.append(f'Econoday {issue} agenda unavailable ({page.response.status}); '
                     'no watch consensus can be confirmed today.')
        return {'events': [], 'page': page}
    try:
        events = econoday_day_events(page.html(), issue)
    except (ValueError, TypeError) as exc:
        notes.append(f'Econoday {issue} agenda unparsable: {exc}')
        events = []
    return {'events': events, 'page': page}


def fetch_econoday_event(event: dict, issue: date, fetcher: Fetcher,
                         notes: list[str]) -> dict | None:
    page = fetcher.page(f'econoday-{event["fid"]}-{issue:%Y%m%d}',
                        econoday_event_url(event['fid'], issue), publisher='Econoday')
    if not page.response.ok:
        notes.append(f'Econoday event {event["name"]} ({event["fid"]}) unavailable '
                     f'({page.response.status}); the release is left without a consensus row.')
        return None
    try:
        parsed = econoday_event(page.html())
    except (ValueError, TypeError) as exc:
        notes.append(f'Econoday event {event["name"]} ({event["fid"]}) unparsable: {exc}')
        return None
    parsed['page'] = page
    return parsed


def consensus_record(metric: dict, parsed: dict, issue: date, event_clock: datetime) -> dict | None:
    raw = metric.get('consensus')
    value = decimal_token(raw) if raw else None
    if value is None:
        return None
    if abs((parsed['when'].astimezone(UTC) - event_clock.astimezone(UTC)).total_seconds()) > 60:
        return None
    return {'value': value, 'source': source_record(
        'Econoday', parsed['page'].url, issue, parsed['page'].response.fetched_at, metric['text'])}


# ---------------------------------------------------------------------------
# Event extractors
# ---------------------------------------------------------------------------


def bls_release_meta(text: str) -> dict:
    date_match = re.search(r'For release[^\n]*?(January|February|March|April|May|June|July|August|'
                           r'September|October|November|December)\s+(\d{1,2}),\s+(\d{4})', text)
    if not date_match:
        raise ValueError('BLS release page carries no For release date')
    released = date(int(date_match.group(3)), MONTHS[date_match.group(1)], int(date_match.group(2)))
    period_match = re.search(r'JOB OPENINGS AND LABOR TURNOVER[^\n]{0,8}'
                             r'(January|February|March|April|May|June|July|August|September|'
                             r'October|November|December)\s+(\d{4})', text, re.I)
    period = (f'{period_match.group(1)} {period_match.group(2)}' if period_match else '')
    return {'released': released, 'period': period}


def jolts_total_row(html: str) -> dict:
    soup = BeautifulSoup(html, 'lxml')
    for table in soup.find_all('table'):
        text = norm(table.get_text(' ', strip=True))
        if 'Levels (in thousands)' not in text:
            continue
        rows = [row for row in table.find_all('tr')]
        header_index = None
        month_count = 0
        for index, row in enumerate(rows):
            cells = [norm(cell.get_text(' ', strip=True)) for cell in row.find_all(['th', 'td'])]
            if not cells:
                continue
            month_cells = [cell for cell in cells if re.search(
                r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}', cell)]
            if month_cells and header_index is None:
                header_index = index
                change_index = next((position for position, cell in enumerate(cells)
                                     if 'Change' in cell), len(cells))
                month_count = min(len(month_cells), change_index)
        if header_index is None or month_count < 2:
            raise ValueError('JOLTS table has no month header')
        for row in rows[header_index + 1:]:
            cells = [norm(cell.get_text(' ', strip=True)) for cell in row.find_all(['th', 'td'])]
            if cells and cells[0].casefold() == 'total':
                numbers = [decimal_token(cell.replace(',', '')) for cell in cells[1:]]
                numbers = [value for value in numbers if value is not None]
                if len(numbers) < month_count:
                    raise ValueError('JOLTS Total row is shorter than its month header')
                latest = float(numbers[month_count - 1]) / 1000
                previous = float(numbers[month_count - 2]) / 1000
                return {'latest': f'{latest:.3f}', 'previous': f'{previous:.3f}',
                        'text': norm(row.get_text(' ', strip=True))}
    raise ValueError('JOLTS Table 1 not found')


def bea_release_meta(text: str) -> dict:
    release = re.search(r'EMBARGOED UNTIL RELEASE AT\s+\d{1,2}:\d{2}\s*[ap]\.m\.\s*(?:EST|EDT),\s*'
                        r'(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s*'
                        r'(January|February|March|April|May|June|July|August|September|October|'
                        r'November|December)\s+(\d{1,2}),\s+(\d{4})', text)
    if not release:
        raise ValueError('BEA release page carries no embargo date')
    released = date(int(release.group(3)), MONTHS[release.group(1)], int(release.group(2)))
    next_release = re.search(r'Next release:\s*(January|February|March|April|May|June|July|August|'
                             r'September|October|November|December)\s+(\d{1,2}),\s+(\d{4}),\s*at\s*'
                             r'(\d{1,2}):(\d{2})\s*([ap])\.m\.\s*(EST|EDT)', text)
    upcoming = None
    if next_release:
        hour = int(next_release.group(4)) % 12 + (12 if next_release.group(6).lower() == 'p' else 0)
        upcoming = {
            'date': date(int(next_release.group(3)), MONTHS[next_release.group(1)], int(next_release.group(2))),
            'time': dtime(hour, int(next_release.group(5))),
        }
    return {'released': released, 'next': upcoming}


def bea_pio_row(html: str) -> dict:
    soup = BeautifulSoup(html, 'lxml')
    for table in soup.find_all('table'):
        rows = table.find_all('tr')
        if len(rows) < 2:
            continue
        header, header_index = None, None
        for index, row in enumerate(rows):
            cells = [norm(cell.get_text(' ', strip=True)) for cell in row.find_all(['th', 'td'])]
            if sum(cell in MONTHS for cell in cells) >= 2:
                header, header_index = cells, index
                break
        if header is None or header_index is None:
            continue
        for row in rows[header_index + 1:]:
            cells = [norm(cell.get_text(' ', strip=True)) for cell in row.find_all(['th', 'td'])]
            if cells and cells[0].casefold() == 'pce price index':
                values = [decimal_token(cell) for cell in cells[1:3]]
                if len(values) < 2 or any(value is None for value in values):
                    raise ValueError('BEA PCE price index row is incomplete')
                return {'prior': values[0], 'actual': values[1],
                        'months': header[1:3], 'text': norm(row.get_text(' ', strip=True))}
    raise ValueError('BEA PCE price index row not found')


def bea_pio_url(period: str) -> str:
    match = re.fullmatch(r'(January|February|March|April|May|June|July|August|September|October|'
                         r'November|December)\s+(\d{4})', period)
    if not match:
        raise ValueError(f'BEA period is not a month: {period!r}')
    return (f'https://www.bea.gov/news/{match.group(2)}/personal-income-and-outlays-'
            f'{match.group(1).lower()}-{match.group(2)}')


def prior_period(period: str) -> str:
    match = re.fullmatch(r'(January|February|March|April|May|June|July|August|September|October|'
                         r'November|December)\s+(\d{4})', period)
    if not match:
        raise ValueError(f'period is not a month: {period!r}')
    month, year = MONTHS[match.group(1)], int(match.group(2))
    if month == 1:
        return f'December {year - 1}'
    return f'{MONTH_NAMES[month - 1]} {year}'


def ec_esi_sentence(text: str) -> dict | None:
    """Read the latest ESI print from the DG ECFIN survey page.

    The page uses two shapes: ``euro area (-0.7 points to 95.8)`` and the
    narrative ``falling by 0.6 points to 96.9 in both areas``. Both carry the
    euro-area value; no value is computed from the point change.
    """
    match = re.search(r'In ((?:January|February|March|April|May|June|July|August|September|October|'
                      r'November|December) \d{4}), the Economic Sentiment Indicator \(ESI\)(.*?)\.(?=\s|$)',
                      text)
    if not match:
        return None
    clause = match.group(2)
    value = None
    euro = re.search(r'euro area \([^)]*?\bto ([\d.]+)\)', clause)
    if euro:
        value = euro.group(1)
    else:
        both = re.search(r'\bto ([\d.]+) in both areas', clause)
        if both:
            value = both.group(1)
    if value is None:
        return None
    return {'period': match.group(1), 'value': value, 'text': norm(match.group(0))}


def ec_calendar_publication(target: date, fetcher: Fetcher) -> tuple[dict | None, Page | None]:
    """Find the DG ECFIN publication calendar that covers ``target``.

    The current year's PDF carries the early-January date of the next year, so
    try the issue year first and the previous year second.
    """
    for year in (target.year, target.year - 1):
        page = fetcher.page(
            f'ec-bcs-calendar-{year}',
            'https://ec.europa.eu/economy_finance/db_indicators/surveys/documents/calendar/'
            f'Publication%20dates%20{year}.pdf', publisher='European Commission')
        if not page.response.ok:
            continue
        found = ec_publication(page.text(), target)
        if found:
            return found, page
    return None, None


def ec_publication(pdf_text: str, target: date) -> dict | None:
    """Return the publication time and the survey month for ``target``.

    DG ECFIN's PDF lays each column out as a month label followed by the date
    and time (``November 2) 27 November 2026 11h00``). The label is the survey
    month, which can differ from the release month for the early-January
    release. Without a label the period is left unset rather than inferred.
    """
    lines = [line.strip() for line in pdf_text.splitlines() if line.strip()]
    months = ('January|February|March|April|May|June|July|August|September|October|November|December')
    found = []
    for index, line in enumerate(lines):
        match = re.fullmatch(r'(\d{1,2}) (' + months + r') (\d{4})', line)
        if not match:
            continue
        day = date(int(match.group(3)), MONTHS[match.group(2)], int(match.group(1)))
        if day != target:
            continue
        clock = None
        for following in lines[index + 1:index + 3]:
            clock_match = re.fullmatch(r'(\d{1,2})h(\d{2})', following)
            if clock_match:
                clock = dtime(int(clock_match.group(1)), int(clock_match.group(2)))
                break
        if clock is None:
            continue
        label = None
        for previous in range(index - 1, max(-1, index - 4), -1):
            label_match = re.match(r'(' + months + r')\b', lines[previous])
            if label_match:
                label = label_match.group(1)
                break
        if label is None:
            continue
        year = day.year - (1 if MONTHS[label] > day.month else 0)
        found.append({'time': clock, 'period': f'{label} {year}'})
    unique = {(item['time'], item['period']): item for item in found}
    return next(iter(unique.values())) if len(unique) == 1 else None


def ec_publication_time(pdf_text: str, target: date) -> dtime | None:
    publication = ec_publication(pdf_text, target)
    return publication['time'] if publication else None


# ---------------------------------------------------------------------------
# Event rows
# ---------------------------------------------------------------------------


def event_row(identifier: str, slot: str, name: str, period: str, unit: str,
              source_at: datetime, source: dict) -> dict:
    return {'id': identifier, 'slot': slot, 'name': name, 'period': period, 'unit': unit,
            'source_at': source_at.isoformat(),
            'athens_at': source_at.astimezone(ATHENS).isoformat(),
            'source': source}


def watch_jolts(issue: date, fetcher: Fetcher, coverage: Mapping[tuple[str, date], Page],
                econoday: dict, notes: list[str]) -> dict | None:
    page = coverage[('BLS', issue)]
    entry = next((item for item in bls_entries(page.html())
                  if item['month'] == issue.month and item['day'] == issue.day
                  and 'Job Openings and Labor Turnover Survey' in item['title']), None)
    if entry is None:
        return None
    clock = parse_clock(entry['time'])
    if clock is None:
        notes.append('watch.US: JOLTS entry carries no parsable time.')
        return None
    source_at = athens_datetime(issue, clock, NY)
    source = source_record('BLS', page.url, issue, page.response.fetched_at, entry['text'])

    release = fetcher.page(f'bls-jolts-release-{issue:%Y%m%d}',
                           'https://www.bls.gov/news.release/jolts.nr0.htm', publisher='BLS')
    table = fetcher.page(f'bls-jolts-table-{issue:%Y%m%d}',
                         'https://www.bls.gov/news.release/jolts.t01.htm', publisher='BLS')
    if not release.response.ok or not table.response.ok:
        notes.append('watch.US: JOLTS prior pages unavailable; row omitted.')
        return None
    try:
        meta = bls_release_meta(release.text())
        total = jolts_total_row(table.html())
    except (ValueError, KeyError, TypeError) as exc:
        notes.append(f'watch.US: JOLTS prior unparsable ({exc}); row omitted.')
        return None
    if meta['released'] >= issue:
        notes.append('watch.US: JOLTS prior page is not an earlier release; row omitted.')
        return None
    prior = {'value': total['latest'],
             'source': source_record('BLS', table.url, meta['released'],
                                     table.response.fetched_at, total['text'])}

    consensus = None
    for candidate in econoday['events']:
        if 'JOLTS' in candidate['name'].upper():
            parsed = fetch_econoday_event(candidate, issue, fetcher, notes)
            if parsed is None:
                continue
            metric = pick_metric(parsed['metrics'], ['Job Openings'])
            if metric is None:
                notes.append('watch.US: Econoday JOLTS page has no Job Openings line.')
                continue
            consensus = consensus_record(metric, parsed, issue, source_at)
            break
    row = event_row('bls_jolts', 'watch.US', entry['title'], entry['period'], 'million, job openings',
                    source_at, source)
    row['prior'] = prior
    if consensus:
        row['consensus'] = consensus
    else:
        notes.append('watch.US: JOLTS has no confirmable Econoday consensus; row kept without an estimate.')
    return row


def previous_jolts(prior_day: date, fetcher: Fetcher,
                   coverage: Mapping[tuple[str, date], Page], notes: list[str]) -> dict | None:
    page = coverage[('BLS', prior_day)]
    entry = next((item for item in bls_entries(page.html())
                  if item['month'] == prior_day.month and item['day'] == prior_day.day
                  and 'Job Openings and Labor Turnover Survey' in item['title']), None)
    if entry is None:
        return None
    clock = parse_clock(entry['time'])
    if clock is None:
        return None
    source_at = athens_datetime(prior_day, clock, NY)
    release = fetcher.page(f'bls-jolts-release-{prior_day:%Y%m%d}',
                           'https://www.bls.gov/news.release/jolts.nr0.htm', publisher='BLS')
    table = fetcher.page(f'bls-jolts-table-{prior_day:%Y%m%d}',
                         'https://www.bls.gov/news.release/jolts.t01.htm', publisher='BLS')
    if not release.response.ok or not table.response.ok:
        notes.append(f'previous.US: JOLTS pages for {prior_day} unavailable; row omitted.')
        return None
    try:
        meta = bls_release_meta(release.text())
        total = jolts_total_row(table.html())
    except (ValueError, KeyError, TypeError) as exc:
        notes.append(f'previous.US: JOLTS {prior_day} unparsable ({exc}); row omitted.')
        return None
    if meta['released'] != prior_day:
        notes.append(f'previous.US: JOLTS page date {meta["released"]} does not match {prior_day}; row omitted.')
        return None
    source = source_record('BLS', page.url, prior_day, page.response.fetched_at, entry['text'])
    row = event_row('bls_jolts', 'previous.US', entry['title'], entry['period'],
                    'million, job openings', source_at, source)
    row['prior'] = {'value': total['previous'],
                    'source': source_record('BLS', table.url, prior_day,
                                            table.response.fetched_at, total['text'])}
    row['actual'] = {'value': total['latest'],
                     'source': source_record('BLS', table.url, prior_day,
                                             table.response.fetched_at, total['text'])}
    return row


def watch_bea_pio(issue: date, fetcher: Fetcher, coverage: Mapping[tuple[str, date], Page],
                  econoday: dict, notes: list[str]) -> dict | None:
    page = coverage[('BEA', issue)]
    rows = [row for row in bea_rows(page.text())
            if row['month'] == issue.month and row['day'] == issue.day
            and row['title'].startswith('Personal Income and Outlays')]
    if not rows:
        return None
    row = rows[0]
    clock = parse_clock(row['time'])
    period_match = re.search(r',\s*((?:January|February|March|April|May|June|July|August|September|'
                             r'October|November|December) \d{4})\s*$', row['title'])
    if clock is None or not period_match:
        notes.append('watch.US: BEA Personal Income and Outlays row lacks a time or period; row omitted.')
        return None
    period = period_match.group(1)
    source_at = athens_datetime(issue, clock, NY)
    source = source_record('BEA', page.url, issue, page.response.fetched_at, row['text'])

    try:
        previous_url = bea_pio_url(prior_period(period))
    except ValueError as exc:
        notes.append(f'watch.US: {exc}; row omitted.')
        return None
    prior_page = fetcher.page(f'bea-pio-{prior_period(period).replace(" ", "-").lower()}',
                              previous_url, publisher='BEA')
    if not prior_page.response.ok:
        notes.append('watch.US: BEA prior PIO release page unavailable; row omitted.')
        return None
    try:
        meta = bea_release_meta(prior_page.text())
        pio = bea_pio_row(prior_page.html())
    except (ValueError, KeyError, TypeError) as exc:
        notes.append(f'watch.US: BEA prior PIO unparsable ({exc}); row omitted.')
        return None
    if meta['next'] is None or meta['next']['date'] != issue or meta['next']['time'] != clock:
        notes.append('watch.US: BEA prior release names a different next release; row omitted.')
        return None
    if pio['months'][-1] != prior_period(period).split()[0]:
        notes.append('watch.US: BEA PCE table vintage does not match the prior survey month; row omitted.')
        return None
    prior = {'value': pio['actual'],
             'source': source_record('BEA', prior_page.url, meta['released'],
                                     prior_page.response.fetched_at, pio['text'])}

    consensus = None
    for candidate in econoday['events']:
        if 'PERSONAL INCOME AND OUTLAYS' in candidate['name'].upper():
            parsed = fetch_econoday_event(candidate, issue, fetcher, notes)
            if parsed is None:
                continue
            metric = pick_metric(parsed['metrics'], ['PCE Price Index - M/M', 'PCE Price Index'])
            if metric is None:
                notes.append('watch.US: Econoday PIO page has no PCE price index line.')
                continue
            consensus = consensus_record(metric, parsed, issue, source_at)
            break
    answer = event_row('bea_pio', 'watch.US', row['title'].split(',')[0].strip(), period,
                       '% m/m, δείκτης τιμών PCE', source_at, source)
    answer['prior'] = prior
    if consensus:
        answer['consensus'] = consensus
    else:
        notes.append('watch.US: PIO has no confirmable Econoday consensus; row kept without an estimate.')
    return answer


def previous_bea_pio(prior_day: date, fetcher: Fetcher,
                     coverage: Mapping[tuple[str, date], Page], notes: list[str]) -> dict | None:
    page = coverage[('BEA', prior_day)]
    rows = [row for row in bea_rows(page.text())
            if row['month'] == prior_day.month and row['day'] == prior_day.day
            and row['title'].startswith('Personal Income and Outlays')]
    if not rows:
        return None
    row = rows[0]
    clock = parse_clock(row['time'])
    period_match = re.search(r',\s*((?:January|February|March|April|May|June|July|August|September|'
                             r'October|November|December) \d{4})\s*$', row['title'])
    if clock is None or not period_match:
        return None
    period = period_match.group(1)
    try:
        url = bea_pio_url(period)
    except ValueError:
        return None
    release = fetcher.page(f'bea-pio-{period.replace(" ", "-").lower()}', url, publisher='BEA')
    if not release.response.ok:
        notes.append(f'previous.US: BEA PIO release for {period} unavailable; row omitted.')
        return None
    try:
        meta = bea_release_meta(release.text())
        pio = bea_pio_row(release.html())
    except (ValueError, KeyError, TypeError) as exc:
        notes.append(f'previous.US: BEA PIO {period} unparsable ({exc}); row omitted.')
        return None
    if meta['released'] != prior_day:
        notes.append(f'previous.US: BEA PIO page date {meta["released"]} does not match {prior_day}; row omitted.')
        return None
    if pio['months'][-1] != period.split()[0]:
        notes.append(f'previous.US: BEA PIO {period} table vintage does not match its period; row omitted.')
        return None
    source_at = athens_datetime(prior_day, clock, NY)
    source = source_record('BEA', page.url, prior_day, page.response.fetched_at, row['text'])
    answer = event_row('bea_pio', 'previous.US', row['title'].split(',')[0].strip(), period,
                       '% m/m, δείκτης τιμών PCE', source_at, source)
    answer['prior'] = {'value': pio['prior'],
                       'source': source_record('BEA', release.url, prior_day,
                                               release.response.fetched_at, pio['text'])}
    answer['actual'] = {'value': pio['actual'],
                        'source': source_record('BEA', release.url, prior_day,
                                                release.response.fetched_at, pio['text'])}
    return answer


def watch_ec_esi(issue: date, fetcher: Fetcher,
                 coverage: Mapping[tuple[str, date], Page], econoday: dict,
                 notes: list[str]) -> dict | None:
    page = coverage[('European Commission', issue)]
    text = page.text()
    updates = ec_updates(text)
    upcoming = updates.get('next')
    if not upcoming or upcoming['date'] != issue:
        return None
    if 'business and consumer survey results' not in upcoming['label'].casefold():
        return None
    latest = updates.get('latest')
    sentence = ec_esi_sentence(text)
    if not latest or latest['date'] >= issue or sentence is None:
        notes.append('watch.EU: EC page has no earlier parsable ESI print; row omitted.')
        return None
    publication, _ = ec_calendar_publication(issue, fetcher)
    if publication is None:
        notes.append(f'watch.EU: EC publication calendar gives no unique time for {issue}; ESI row omitted.')
        return None
    if sentence['period'] == publication['period']:
        notes.append('watch.EU: the latest ESI print is already the event survey month; row omitted.')
        return None
    source_at = athens_datetime(issue, publication['time'], BRUSSELS)
    # Keep one contiguous window: the dated "Next update" line through the
    # latest ESI sentence. It carries both the agenda date and the event name,
    # without stitching two fragments together.
    body = norm(text)
    start = body.find(upcoming['text'])
    end = body.find(sentence['text'])
    if start < 0 or end < start:
        excerpt = sentence['text']
    else:
        excerpt = body[start:end + len(sentence['text'])]
    source = source_record('European Commission', page.url, issue,
                           page.response.fetched_at, excerpt)
    prior = {'value': sentence['value'],
             'source': source_record('European Commission', page.url, latest['date'],
                                     page.response.fetched_at, sentence['text'])}
    consensus = None
    for candidate in econoday['events']:
        upper = candidate['name'].upper()
        if 'ECONOMIC SENTIMENT' not in upper:
            continue
        if 'EC ' not in upper and candidate['country'] not in ('EZ', 'EU'):
            continue
        parsed = fetch_econoday_event(candidate, issue, fetcher, notes)
        if parsed is None:
            continue
        metric = pick_metric(parsed['metrics'], ['Economic Sentiment'])
        if metric is None:
            notes.append('watch.EU: Econoday EC sentiment page has no Economic Sentiment line.')
            continue
        consensus = consensus_record(metric, parsed, issue, source_at)
        break
    answer = event_row('ec_esi', 'watch.EU', 'Economic Sentiment Indicator',
                       publication['period'], 'index points', source_at, source)
    answer['prior'] = prior
    if consensus:
        answer['consensus'] = consensus
    else:
        notes.append('watch.EU: ESI has no confirmable Econoday consensus; row kept without an estimate.')
    return answer


def previous_ec_esi(prior_day: date, fetcher: Fetcher,
                    coverage: Mapping[tuple[str, date], Page], notes: list[str]) -> dict | None:
    page = coverage[('European Commission', prior_day)]
    text = page.text()
    updates = ec_updates(text)
    latest = updates.get('latest')
    if not latest or latest['date'] != prior_day:
        return None
    if 'business and consumer survey results' not in latest['label'].casefold():
        return None
    sentence = ec_esi_sentence(text)
    if sentence is None:
        notes.append(f'previous.EU: EC page carries no parsable ESI sentence for {prior_day}; row omitted.')
        return None
    publication, _ = ec_calendar_publication(prior_day, fetcher)
    if publication is None:
        notes.append(f'previous.EU: EC publication calendar gives no unique time for {prior_day}; row omitted.')
        return None
    clock = publication['time']
    source_at = athens_datetime(prior_day, clock, BRUSSELS)
    # The gate requires the event name inside the source excerpt. The release
    # sentence carries both the name and the print; the dated agenda line is
    # kept in the saved page and in SOURCES.md rather than concatenated into a
    # non-contiguous excerpt.
    source = source_record('European Commission', page.url, prior_day,
                           page.response.fetched_at, sentence['text'])
    answer = event_row('ec_esi', 'previous.EU', 'Economic Sentiment Indicator',
                       sentence['period'], 'index points', source_at, source)
    answer['actual'] = {'value': sentence['value'],
                        'source': source_record('European Commission', page.url, prior_day,
                                                page.response.fetched_at, sentence['text'])}
    return answer


def event_priority(identifier: str) -> int:
    return {'bea_pio': 10, 'ec_esi': 15, 'bls_jolts': 20}.get(identifier, 99)


def build_events(issue: date, plan: calendar.SessionPlan, fetcher: Fetcher,
                 coverage: Mapping[tuple[str, date], Page], econoday: dict,
                 now: datetime, notes: list[str]) -> list[dict]:
    events: list[dict] = []
    closed = plan.current['XNYS'] is None
    if not closed:
        for builder in (watch_bea_pio, watch_jolts):
            try:
                row = builder(issue, fetcher, coverage, econoday, notes)
            except (ValueError, KeyError, TypeError) as exc:
                notes.append(f'watch.US: {builder.__name__} failed: {exc}')
                row = None
            if row:
                events.append(row)
    try:
        row = watch_ec_esi(issue, fetcher, coverage, econoday, notes)
    except (ValueError, KeyError, TypeError) as exc:
        notes.append(f'watch.EU: watch_ec_esi failed: {exc}')
        row = None
    if row:
        events.append(row)
    for builder in (previous_bea_pio, previous_jolts):
        try:
            row = builder(plan.completed['XNYS'].day, fetcher, coverage, notes)
        except (ValueError, KeyError, TypeError) as exc:
            notes.append(f'previous.US: {builder.__name__} failed: {exc}')
            row = None
        if row:
            events.append(row)
    try:
        row = previous_ec_esi(plan.completed['SX5E'].day, fetcher, coverage, notes)
    except (ValueError, KeyError, TypeError) as exc:
        notes.append(f'previous.EU: previous_ec_esi failed: {exc}')
        row = None
    if row:
        events.append(row)

    # The edition clock is 08:40 Athens regardless of the review clock carried
    # by as_of. A release at or before it is already published and cannot be a
    # watch row. A release after it that is nevertheless past at fetch time
    # means the packet is being assembled too late: hold rather than present a
    # released print as upcoming.
    edition_cutoff = datetime.combine(issue, dtime(8, 40), ATHENS)
    kept = []
    for row in events:
        if not row['slot'].startswith('watch.'):
            kept.append(row)
            continue
        when = datetime.fromisoformat(row['athens_at'])
        if when <= edition_cutoff:
            notes.append(f'{row["id"]}: release {when:%H:%M} is at or before the 08:40 cutoff; '
                         'not a watch row.')
            continue
        if when <= now:
            raise calendar.CalendarError(
                f'watch event {row["id"]} was due at {when:%H:%M} Athens and is already past '
                f'at fetch time {now:%H:%M}; the edition must not present it as upcoming')
        kept.append(row)
    events = kept

    watch = [row for row in events if row['slot'].startswith('watch.')]
    qualified = [row for row in watch if 'prior' in row and 'consensus' in row]
    if watch and not qualified:
        notes.append('no watch row has both an issuer prior and a confirmed consensus; '
                     'watch rows were removed rather than completed by guesswork.')
        events = [row for row in events if not row['slot'].startswith('watch.')]
    return events


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


@dataclass
class Build:
    packet: dict
    receipts: list[dict]
    notes: list[str]
    pages: list[Page]
    coverage_meta: dict


def fetch_issue(issue: date, *, client: Client | None = None,
                now: datetime | None = None) -> dict:
    """Return the raw, validation-ready packet for ``issue``.

    It does not write anything. Missing required coverage raises CalendarError;
    an unverifiable event is omitted and recorded in the build notes.
    """
    return build_issue(issue, client=client, now=now).packet


def build_issue(issue: date, *, client: Client | None = None,
                now: datetime | None = None) -> Build:
    if type(issue) is not date:
        raise calendar.CalendarError('issue must be a date')
    if issue.weekday() >= 5:
        raise calendar.CalendarError('no daily issue on a weekend')
    now = (now or datetime.now(ATHENS)).astimezone(ATHENS)
    if now.date() != issue:
        raise calendar.CalendarError('fetch time must fall on the Athens issue date')
    # Shape the packet for the 08:40 edition clock, not for the wall clock at
    # which this replay happens to run. A late run therefore still holds at the
    # coverage cutoff instead of silently moving to a later session.
    plan = calendar.select_sessions(issue)
    fetcher = Fetcher(client or Client(), now)
    notes: list[str] = []
    pages = fetch_coverage(issue, plan, fetcher)
    coverage, coverage_meta = build_coverage(issue, plan, pages, notes)
    econoday = fetch_econoday_day(issue, fetcher, notes)
    events = build_events(issue, plan, fetcher, pages, econoday, now, notes)

    packet: dict = {'issue_date': issue.isoformat(), 'coverage': coverage,
                    'events': events, 'rationales': []}
    watch = [row for row in events if row['slot'].startswith('watch.')]
    if watch:
        lead = min((row for row in watch if 'prior' in row and 'consensus' in row),
                   key=lambda row: (event_priority(row['id']), row['athens_at']))
        packet['lead'] = lead['id']
    return Build(packet=packet, receipts=fetcher.receipts, notes=notes,
                 pages=fetcher.ordered, coverage_meta=coverage_meta)


# ---------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------


def issue_dir(issue: date, root: Path = ROOT) -> Path:
    return Path(root) / 'work' / 'review-inputs' / issue.isoformat()


def slug(value: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', value.lower()).strip('-') or 'source'


def save_page(stage: Path, page: Page, prefix: str) -> str:
    body = page.response.body
    if body[:4] == b'%PDF':
        extension, payload = 'pdf', body
    elif body.lstrip()[:1] == b'<':
        extension, payload = 'html', body
    else:
        extension, payload = 'txt', body
    base = f'{prefix}-{page.key}-{page.response.fetched_at:%Y%m%d-%H%M%S}'
    path = stage / 'sources' / f'{base}.{extension}'
    path.write_bytes(payload)
    if extension != 'txt':
        text = page.text()
        if text.strip():
            (stage / 'sources' / f'{base}.txt').write_text(text.rstrip() + '\n', encoding='utf-8')
    return str(path.relative_to(stage))


def render_sources(issue: date, packet: dict, checked: dict, receipts: list[dict],
                   notes: list[str], coverage_meta: dict, built_at: datetime) -> str:
    files = {receipt['id']: receipt['saved_as'] for receipt in receipts}
    lines = [
        f'# Sources — International Markets calendar packet, issue {issue.isoformat()}',
        '',
        f'Packet: `calendar.json`. Built at {built_at.isoformat()} and validated with '
        f'`daily_calendar.validate_evidence` against the {checked["cutoff"]} cutoff.',
        f'Watch rows: {len(checked["watch"])}; previous rows: {len(checked["previous"])}; '
        f'lead: {checked.get("lead") or "—"}.',
        '',
        'Every excerpt is a verbatim, whitespace-normalised window of the bytes saved under',
        '`sources/`. URLs are documented publisher entry points, with navigation parameters',
        'where the page requires them (Eurostat week, Econoday event id); every timestamp is',
        'the actual response time. Per-request receipts are in `sources/retrieval-receipts.json`.',
        '',
        '## Coverage checks',
        '',
        '| Slot | Date | Publisher | checked_at (Athens) | Evidence | Date string on page |',
        '|---|---|---|---|---|---|',
    ]
    for slot, entry in packet['coverage'].items():
        for source in entry['sources']:
            present, key = coverage_meta[(slot, source['publisher'])]
            evidence = files.get(key, '—')
            lines.append(f'| {slot} | {entry["date"]} | {source["publisher"]} | '
                         f'{source["checked_at"]} | {evidence} | {"yes" if present else "no"} |')
    lines += ['', '## Event rows', '',
              '| Event | Slot | Name | Period | Source time | Prior | Consensus | Actual |',
              '|---|---|---|---|---|---|---|---|']
    for row in checked['watch'] + checked['previous']:
        def metric(field):
            value = row.get(field, {}).get('value')
            return value if value is not None else '—'
        lines.append(f'| {row["id"]} | {row["slot"]} | {row["name"]} | {row["period"]} | '
                     f'{row["source_at"]} | {metric("prior")} | {metric("consensus")} | '
                     f'{metric("actual")} |')
    if not checked['watch'] and not checked['previous']:
        lines.append('| — | — | no qualifying event row | — | — | — | — | — |')
    if any(row['id'] == 'bls_jolts' for row in checked['watch'] + checked['previous']):
        lines += ['', '## Unit conversions', '',
                  '- `bls_jolts`: BLS Table 1 reports levels in thousands; the packet divides '
                  'the Total row by 1000 to millions (exact).']
    lines += ['', '## Not turned into rows', '']
    excluded = [note for note in notes if note]
    if excluded:
        lines += [f'- {note}' for note in excluded]
    else:
        lines.append('- None.')
    lines += ['', '## Fetch receipts', '', '| URL | Status | Bytes | File |', '|---|---|---|---|']
    for record in receipts:
        lines.append(f'| {record["url"]} | {record["status"]} | {record["bytes"]} | '
                     f'{record["saved_as"] or "—"} |')
    lines += ['', '## Re-validate', '',
              '```bash',
              f'.venv-daily/bin/python -B -c "import sys; sys.path.insert(0, \'areas\'); '
              f'import daily_calendar as c; from datetime import date; '
              f'print(c.load_evidence(date({issue.year},{issue.month},{issue.day}), '
              f'\'work/review-inputs/{issue}/calendar.json\'))"',
              '```', '']
    return '\n'.join(lines)


def publish(issue: date, build: Build, checked: dict, *, root: Path = ROOT,
            built_at: datetime | None = None) -> Path:
    built_at = built_at or datetime.now(ATHENS)
    bundle = issue_dir(issue, root)
    parent = bundle.parent
    parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=parent, prefix=f'.stage-{issue}-'))
    try:
        (stage / 'sources').mkdir()
        receipt_index = {record['id']: record for record in build.receipts}
        prefix = f'{issue:%Y%m%d}'
        for page in build.pages:
            saved = save_page(stage, page, prefix)
            if page.key in receipt_index:
                receipt_index[page.key]['saved_as'] = saved
        receipts_path = stage / 'sources' / 'retrieval-receipts.json'
        receipts_path.write_text(json.dumps({
            'issue_date': issue.isoformat(),
            'note': 'Every instant is UTC plus the Athens local time at capture. '
                    'Failed attempts are kept so the record shows what was refused.',
            'receipts': build.receipts,
        }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (stage / 'SOURCES.md').write_text(
            render_sources(issue, build.packet, checked, build.receipts, build.notes,
                           build.coverage_meta, built_at), encoding='utf-8')
        (stage / 'calendar.json').write_text(
            json.dumps(build.packet, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if not bundle.exists():
            os.replace(stage, bundle)
        else:
            (bundle / 'sources').mkdir(parents=True, exist_ok=True)
            for source in (stage / 'sources').iterdir():
                os.replace(source, bundle / 'sources' / source.name)
            os.replace(stage / 'SOURCES.md', bundle / 'SOURCES.md')
            os.replace(stage / 'calendar.json', bundle / 'calendar.json')
            shutil.rmtree(stage)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return bundle / 'calendar.json'


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None, *, client: Client | None = None,
         root: Path = ROOT, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or '').splitlines()[0])
    parser.add_argument('--issue', type=date.fromisoformat, default=None,
                        help='Athens issue date (default: today)')
    parser.add_argument('--dry', action='store_true',
                        help='fetch and validate but do not write the packet')
    options = parser.parse_args(argv)
    now = (now or datetime.now(ATHENS)).astimezone(ATHENS)
    issue = options.issue or now.date()
    label = f'Ημερολόγιο {issue:%d/%m}'
    if issue.weekday() >= 5:
        print(f'{label}: Σαββατοκύριακο — δεν εκδίδεται.')
        return 0
    try:
        build = build_issue(issue, client=client, now=now)
        # No as_of: the gate's edition cutoff is 08:40 Athens. A packet whose
        # checks were stamped later is a review artefact and must not be written.
        checked = calendar.validate_evidence(issue, build.packet)
    except (calendar.CalendarError, ValueError, OSError, KeyError, TypeError) as exc:
        detail = ' '.join(str(exc).split())[:600]
        print(f'{label}: ΚΡΑΤΗΣΗ — {detail}', file=sys.stderr)
        return 1
    if options.dry:
        print(f'{label}: πρόβα — ΕΠΙΚΥΡΩΣΗ ΠΕΡΑΣΕ · {len(checked["watch"])} watch, '
              f'{len(checked["previous"])} previous, δεν γράφτηκε.')
        return 0
    try:
        path = publish(issue, build, checked, root=root)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        detail = ' '.join(str(exc).split())[:300]
        print(f'{label}: ΚΡΑΤΗΣΗ — αποτυχία εγγραφής: {detail}', file=sys.stderr)
        return 1
    print(f'{label}: γράφτηκε {path} · {len(checked["watch"])} watch, '
          f'{len(checked["previous"])} previous.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
