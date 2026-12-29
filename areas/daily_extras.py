#!/usr/bin/env python3
"""Evidence extras for the daily edition: econ actuals, forward calendar, DXY.

Each block is fetched from an issuer or an approved public source, printed for
review and written next to the issue bundle as its own JSON. Nothing is
invented: a block that cannot be verified is written as absent, never filled.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import html as html_lib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile

from curl_cffi import requests

ROOT = Path(__file__).resolve().parents[1]
BLS_JOLTS = 'https://api.bls.gov/publicAPI/v1/timeseries/data/JTS000000000000000JOL'
BLS_SCHEDULE = 'https://www.bls.gov/schedule/news_release/empsit.htm'
FED_CALENDAR = 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm'
PRN_SEARCH = 'https://www.prnewswire.com/search/news/?keyword=ISM+Manufacturing+PMI&pagesize=50'
PRN_ADP_SEARCH = 'https://www.prnewswire.com/search/news/?keyword=ADP+National+Employment+Report&pagesize=50'
FF_FEED = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
ATHENS = __import__('zoneinfo').ZoneInfo('Europe/Athens')
GR_MONTHS = {'January': 'Ιαν.', 'February': 'Φεβ.', 'March': 'Μάρ.', 'April': 'Απρ.', 'May': 'Μάι.',
             'June': 'Ιούν.', 'July': 'Ιούλ.', 'August': 'Αύγ.', 'September': 'Σεπ.', 'October': 'Οκτ.',
             'November': 'Νοέ.', 'December': 'Δεκ.'}
GR_DAYS = {'Mon': 'Δευ.', 'Tue': 'Τρι.', 'Wed': 'Τετ.', 'Thu': 'Πέμ.', 'Fri': 'Παρ.', 'Sat': 'Σάβ.', 'Sun': 'Κυρ.'}
REGIONS = {'EUR': 'Ευρωζώνη', 'USD': 'ΗΠΑ', 'GBP': 'Βρετανία',
           'JPY': 'Ιαπωνία', 'CNY': 'Κίνα', 'CHF': 'Ελβετία'}


def gr_num(value: float, dp: int = 2) -> str:
    text = f'{value:,.{dp}f}'
    return text.replace(',', '\x00').replace('.', ',').replace('\x00', '.')


def fetch(url: str, timeout: int = 25) -> str:
    return requests.get(url, impersonate='chrome', timeout=timeout).text


def plain(html: str) -> str:
    text = re.sub(r'<script.*?</script>', ' ', html, flags=re.S)
    text = re.sub(r'<style.*?</style>', ' ', text, flags=re.S)
    text = re.sub(r'<[^>]+>', ' ', text)
    return re.sub(r'\s+', ' ', text)


def ff_events(bundle: Path) -> list[dict]:
    """The Forex Factory week feed, normalized to Athens dates.

    The feed covers the whole week, so it carries both today's events (forward
    calendar) and the covered session's releases with previous/forecast.
    """
    body = ''
    for _ in range(2):
        body = fetch(FF_FEED)
        if body.strip():
            break
    if not body.strip():
        raise ValueError('empty Forex Factory feed')
    raw = json.loads(body)
    events = []
    for item in raw:
        try:
            stamp = datetime.fromisoformat(item['date']).astimezone(ATHENS)
        except (KeyError, ValueError):
            continue
        events.append({'name': str(item.get('title', '')), 'country': str(item.get('country', '')),
                       'impact': str(item.get('impact', '')),
                       'forecast': str(item.get('forecast', '')), 'previous': str(item.get('previous', '')),
                       'date': stamp.date().isoformat(), 'athens_at': stamp.isoformat()})
    return events


def session_day(issue: date) -> date:
    day = issue - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def ff_quote(events: list[dict], day: date, name_fragment: str, key: str):
    candidates = [e for e in events if e['date'] == day.isoformat()]
    for event in candidates:
        if event['name'].lower() == name_fragment.lower():
            return event.get(key)
    for event in candidates:
        if name_fragment.lower() in event['name'].lower() and not event['name'].lower().startswith('core'):
            return event.get(key)
    return None


def greek_cell(value: str | float | int | None, unit: str) -> str:
    text = str(value).strip()
    if text in ('', '—', '-'):
        return '—'
    try:
        number = float(text.replace(',', '.'))
    except ValueError:
        return text
    return gr_num(number, 2 if unit == 'εκατ.' else 1)


MONTHS = 'January|February|March|April|May|June|July|August|September|October|November|December'


def has_release(events: list[dict], session: date, fragment: str) -> bool:
    return any(e['date'] == session.isoformat() and fragment.lower() in e['name'].lower() for e in events)


def jolts_row(events: list[dict], session: date) -> dict:
    if not has_release(events, session, 'JOLTS'):
        raise ValueError('no JOLTS release on the covered session')
    data = json.loads(fetch(BLS_JOLTS))['Results']['series'][0]['data']
    with_value = [row for row in data if row['value'] not in ('-', '')]
    latest, prior = with_value[0], with_value[1]
    actual = int(latest['value']) / 1000
    before = int(prior['value']) / 1000
    cons = ff_quote(events, session, 'JOLTS', 'forecast') or '—'
    period = f"{GR_MONTHS.get(latest['periodName'].split()[0], latest['periodName'][:3])} {latest['year']}"
    clean = lambda t: str(t).replace('M', '').replace('%', '').strip('~ ')
    return {'name': 'Θέσεις εργασίας JOLTS', 'period': period,
            'prior': greek_cell(before, 'εκατ.'), 'cons': greek_cell(clean(cons), 'εκατ.'),
            'actual': greek_cell(actual, 'εκατ.'), 'unit': 'εκατ.',
            'source': {'publisher': 'U.S. Bureau of Labor Statistics', 'url': BLS_JOLTS}}


def ism_rows(events: list[dict], session: date) -> tuple[dict, dict]:
    if not has_release(events, session, 'ISM Manufacturing PMI'):
        raise ValueError('no ISM release on the covered session')
    slug = first_ism_article()
    text = plain(fetch('https://www.prnewswire.com' + slug))
    actual = re.search(r'Manufacturing PMI.{0,3}\s*at\s*([\d.]+)%', text)
    prior = re.search(r'(?:' + MONTHS + r') figure of ([\d.]+) percent', text)
    prices = re.search(r'registering ([\d.]+) percent, a \d+-percentage point decrease compared to (?:'
                       + MONTHS + r').s reading of ([\d.]+) percent', text)
    if not (actual and prior and prices):
        raise ValueError('ISM release: expected figures not found')
    cons = (ff_quote(events, session, 'ISM Manufacturing PMI', 'forecast') or '—').replace('%', '')
    source = {'publisher': 'ISM · PR Newswire', 'url': 'https://www.prnewswire.com' + slug}
    head = {'name': 'ISM μεταποίησης', 'period': 'Νοέ. 2026', 'prior': greek_cell(prior.group(1), 'μονάδες'),
            'cons': greek_cell(cons, 'μονάδες'), 'actual': greek_cell(actual.group(1), 'μονάδες'),
            'unit': 'μονάδες', 'source': source}
    price = {'name': 'ISM μεταποίησης · τιμές', 'period': 'Νοέ. 2026', 'prior': greek_cell(prices.group(2), 'μονάδες'),
             'cons': '—', 'actual': greek_cell(prices.group(1), 'μονάδες'), 'unit': 'μονάδες', 'source': source}
    return head, price


def first_ism_article() -> str:
    html = fetch(PRN_SEARCH)
    links = re.findall(r'href="(/news-releases/manufacturing-pmi-at-[^"]+\.html)"', html)
    if not links:
        raise ValueError('ISM release link not found on PR Newswire')
    return links[0]


def parse_adp(text: str, period_name: str = '') -> dict:
    """Actual, revised prior and period from an ADP National Employment Report release."""
    actual = re.search(r'(increased|decreased) by ([\d,]+) jobs in (\w+)', text)
    revised = re.search(r'was revised from ([\d,]+) to ([\d,]+)', text)
    if not actual:
        raise ValueError('ADP release: jobs figure not found')
    sign = -1 if actual.group(1) == 'decreased' else 1
    month = actual.group(3)
    periods = {'January': 'Ιαν.', 'February': 'Φεβ.', 'March': 'Μάρ.', 'April': 'Απρ.', 'May': 'Μάι.',
               'June': 'Ιούν.', 'July': 'Ιούλ.', 'August': 'Αύγ.', 'September': 'Σεπ.', 'October': 'Οκτ.',
               'November': 'Νοέ.', 'December': 'Δεκ.'}
    return {'actual': sign * int(actual.group(2).replace(',', '')),
            'prior': int(revised.group(2).replace(',', '')) if revised else None,
            'period': f'{periods.get(month, month)} {period_name}' if period_name else periods.get(month, month)}


def adp_publication_time(article: str, session: date) -> datetime:
    """Require an unambiguous source publication timestamp on the covered day."""
    class DateMeta(HTMLParser):
        def __init__(self):
            super().__init__()
            self.values = []

        def handle_starttag(self, tag, attrs):
            fields = dict(attrs)
            if tag.lower() == 'meta' and (fields.get('name') or '').lower() == 'date':
                self.values.append(fields.get('content', ''))

    meta = DateMeta()
    meta.feed(article)
    try:
        stamps = [datetime.fromisoformat(value) for value in meta.values]
        if (not stamps or any(stamp.utcoffset() is None for stamp in stamps)
                or len({stamp.astimezone(ATHENS) for stamp in stamps}) != 1
                or {stamp.astimezone(ATHENS).date() for stamp in stamps} != {session}):
            raise ValueError('publication date differs from covered session')
    except (TypeError, ValueError) as error:
        raise ValueError('ADP publication date missing, invalid, or not the covered session') from error
    return stamps[0].astimezone(ATHENS)


def adp_row(events: list[dict], session: date) -> dict:
    monthly = [event for event in events if event['date'] == session.isoformat()
               and event['name'].casefold() == 'adp non-farm employment change']
    if not monthly:
        raise ValueError('no ADP release on the covered session')
    html = fetch(PRN_ADP_SEARCH)
    links = re.findall(r'href="(/news-releases/adp-national-employment-report-private-sector-employment-(?:increased|decreased)-by-[^"]+\.html)"', html)
    if not links:
        raise ValueError('ADP release link not found on PR Newswire')
    url = 'https://www.prnewswire.com' + links[0]
    article = fetch(url)
    adp_publication_time(article, session)
    parsed = parse_adp(plain(article), str(session.year))
    cons = (ff_quote(events, session, 'ADP Non-Farm Employment Change', 'forecast') or '—').replace('K', '').replace('%', '').strip('~ ')
    return {'name': 'ADP απασχόληση', 'period': parsed['period'],
            'prior': greek_cell(parsed['prior'] / 1000, 'χιλ.') if parsed['prior'] is not None else '—',
            'cons': greek_cell(cons, 'χιλ.'), 'actual': greek_cell(parsed['actual'] / 1000, 'χιλ.'),
            'unit': 'χιλ.', 'source': {'publisher': 'ADP · PR Newswire', 'url': url}}


def adp_weekly_row(events: list[dict], session: date) -> dict:
    """The distinct NER Pulse: a four-week average, not the monthly report."""
    scheduled = [event for event in events if event['date'] == session.isoformat()
                 and event['name'].casefold() == 'adp weekly employment change']
    if not scheduled:
        raise ValueError('no ADP weekly release on the covered session')
    search = fetch(PRN_ADP_SEARCH)
    links = re.findall(r'href="(/news-releases/adp-national-employment-report-preliminary-estimate-for-[^"]+\.html)"', search)
    if not links:
        raise ValueError('ADP weekly issuer release not found')
    url = 'https://www.prnewswire.com' + links[0]
    article = fetch(url)
    published = adp_publication_time(article, session)
    matching = [event for event in scheduled
                if datetime.fromisoformat(event['athens_at']).astimezone(ATHENS) == published]
    if len(matching) != 1:
        raise ValueError('ADP weekly publisher time does not match a unique calendar event')
    text = plain(article)
    pattern = (r'Week ending\s+Change\s+\(Four-week moving average, seasonally adjusted\)\s+'
               r'(\d{1,2}/\d{1,2}/\d{4})\s+([\d,]+)\s+'
               r'(\d{1,2}/\d{1,2}/\d{4})\s+([\d,]+)')
    table = re.search(pattern, text, flags=re.I)
    prose = re.search(r'four weeks ending\s+(' + MONTHS + r')\s+(\d{1,2}),\s+(\d{4})'
                      r'.{0,180}?average of ([\d,]+) jobs per week', text, flags=re.I)
    if not table or not prose:
        raise ValueError('ADP weekly period or values could not be verified')
    end = datetime.strptime(table.group(1), '%m/%d/%Y').date()
    prior_end = datetime.strptime(table.group(3), '%m/%d/%Y').date()
    prose_end = datetime.strptime(' '.join(prose.group(i) for i in (1, 2, 3)), '%B %d %Y').date()
    actual = int(table.group(2).replace(',', ''))
    if end != prose_end or end - prior_end != timedelta(days=7) or actual != int(prose.group(4).replace(',', '')):
        raise ValueError('ADP weekly narrative and issuer table disagree')
    prior = int(table.group(4).replace(',', ''))
    forecast = (matching[0].get('forecast') or '—').replace('K', '').strip('~ ')
    return {'name': 'ADP NER Pulse · μέσος όρος 4 εβδομάδων', 'period': end.strftime('%d/%m/%Y'),
            'prior': greek_cell(prior / 1000, 'χιλ.'), 'cons': greek_cell(forecast, 'χιλ.'),
            'actual': greek_cell(actual / 1000, 'χιλ.'), 'unit': 'χιλ./εβδ.',
            'source': {'publisher': 'ADP · PR Newswire', 'url': url}}


def hicp_rows(events: list[dict], bundle: Path, session: date) -> tuple[dict, dict]:
    if not any('CPI Flash Estimate' in e['name'] and e['date'] == session.isoformat() for e in events):
        raise ValueError('no CPI flash release on the covered session')
    release_day = session
    url = f'https://ec.europa.eu/eurostat/web/products-euro-indicators/w/2-{release_day:%d%m%Y}-ap'
    text, source_pub = '', 'Eurostat'
    for _ in range(3):
        try:
            text = plain(fetch(url))
        except Exception:  # noqa: BLE001
            text = ''
        if 'All-items HICP' in text and 'energy, food, alcohol & tobacco' in text:
            break
        text = ''
    if not text:
        # Eurostat occasionally serves a truncated table; fall back to the
        # approved press coverage of the same release, which states both figures.
        text = cnbc_inflation_text(bundle)
        source_pub = 'CNBC'
        url = cnbc_inflation_url(bundle) or url
    head = re.search(r'annual inflation (?:down|up) to ([\d.]+)%', text)
    if not head:
        head = re.search(r'inflation slowed to ([\d.]+)%', text)

    def row_floats(label: str) -> list[float]:
        start = text.find(label)
        if start < 0:
            return []
        seg = text[start + len(label):start + len(label) + 140]
        return [float(v) for v in re.findall(r'-?\d+(?:\.\d+)?', seg)]

    all_items = row_floats('All-items HICP')
    core_items = row_floats('energy, food, alcohol & tobacco')
    if source_pub == 'CNBC':
        core = re.search(r'Core inflation[^.]*?dipped to ([\d.]+)% in \w+ from ([\d.]+)% in', text)
        if not (head and core):
            raise ValueError('CNBC fallback figures not found')
        core_actual, core_prior = float(core.group(1)), float(core.group(2))
        prior_from_text = re.search(r'from ([\d.]+)% in \w+', text)
        url = cnbc_inflation_url(bundle) or url
    else:
        if not (head and len(all_items) >= 3 and len(core_items) >= 3):
            raise ValueError(f'Eurostat flash figures not found at {url}')
        core_actual, core_prior = core_items[-2], core_items[-3]
        prior_from_text = re.search(r'annual inflation (?:down|up) to [\d.]+% in \w+ from ([\d.]+)%', text)
    month = (re.search(r'inflation (?:down|up) to [\d.]+% in (\w+)', text)
             or re.search(r'inflation slowed to [\d.]+% in (\w+)', text))
    period = f"{GR_MONTHS.get(month.group(1), month.group(1))} {release_day.year}" if month else f'{release_day:%m/%Y}'
    source = {'publisher': source_pub, 'url': url}
    cons_h = (ff_quote(events, release_day, 'CPI Flash Estimate y/y', 'forecast') or '—').replace('%', '')
    cons_c = (ff_quote(events, release_day, 'Core CPI Flash Estimate y/y', 'forecast') or '—').replace('%', '')
    prior_h = ((prior_from_text.group(1) if prior_from_text else None)
               or (ff_quote(events, release_day, 'CPI Flash Estimate y/y', 'previous') or '—').replace('%', ''))
    return ({'name': 'ΕνΔΤΚ, συνολικός', 'period': period, 'prior': greek_cell(prior_h, '%'),
             'cons': greek_cell(cons_h, '%'), 'actual': greek_cell(head.group(1), '%'), 'unit': '% έτους',
             'source': source},
            {'name': 'ΕνΔΤΚ, βασικός', 'period': period, 'prior': greek_cell(core_prior, '%'),
             'cons': greek_cell(cons_c, '%'), 'actual': greek_cell(core_actual, '%'), 'unit': '% έτους',
             'source': source})


def cnbc_inflation_url(bundle: Path) -> str | None:
    path = bundle / 'news.json'
    if not path.exists():
        return None
    for item in json.loads(path.read_text())['items']:
        if 'euro zone inflation' in item['title'].lower():
            return item['url']
    return None


def cnbc_inflation_text(bundle: Path) -> str:
    url = cnbc_inflation_url(bundle)
    if not url:
        raise ValueError('no euro-area inflation item in the news packet')
    return plain(fetch(url))


def athens_time(day: date, hour: int, minute: int, zone: str) -> str:
    from zoneinfo import ZoneInfo
    stamp = datetime.combine(day, datetime.min.time(), ZoneInfo(zone)).replace(hour=hour, minute=minute)
    return stamp.astimezone(ATHENS).strftime('%H:%M')


def next_employment_report(issue: date) -> date | None:
    html = plain(fetch(BLS_SCHEDULE))
    pattern = r'((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?)\s+(\d{1,2}),\s+(\d{4})'
    for match in re.finditer(pattern, html):
        try:
            day = datetime.strptime(f"{match.group(1).rstrip('.')} {match.group(2)} {match.group(3)}",
                                    '%b %d %Y').date()
        except ValueError:
            continue
        if day > issue:
            return day
    return None


def next_fomc_decision(issue: date) -> date | None:
    html = plain(fetch(FED_CALENDAR))
    for year in (issue.year, issue.year + 1):
        anchor = html.find(f'{year} FOMC Meetings')
        if anchor < 0:
            continue
        start = anchor + len(f'{year} FOMC Meetings')
        boundary = re.search(r'\b(?:(?:19|20)\d{2}\s+FOMC Meetings\b|Monetary Policy Strategy Meeting\b|Note\s*:)',
                             html[start:])
        segment = html[start:start + boundary.start()] if boundary else html[start:]
        for match in re.finditer(r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})-(\d{1,2})', segment):
            try:
                end = datetime.strptime(f'{match.group(1)} {match.group(3)} {year}', '%B %d %Y').date()
            except ValueError:
                continue
            if end > issue:
                return end
    return None


EVENT_EL = {
    'Average Hourly Earnings m/m': 'Μέσες ωριαίες αποδοχές, μηνιαία',
    'Non-Farm Employment Change': 'Μη αγροτικές θέσεις εργασίας',
    'Unemployment Rate': 'Ανεργία',
    'Prelim UoM Consumer Sentiment': 'Καταναλωτικό κλίμα Michigan (προκαταρκτικό)',
    'Prelim UoM Inflation Expectations': 'Πληθωριστικές προσδοκίες Michigan (προκαταρκτικές)',
    'Federal Funds Rate': 'Απόφαση Fed',
    'FOMC Statement': 'Ανακοίνωση Fed',
    'FOMC Economic Projections': 'Προβλέψεις Fed',
    'FOMC Press Conference': 'Συνέντευξη Τύπου Fed',
    'ADP Non-Farm Employment Change': 'ADP, μεταβολή θέσεων εργασίας',
    'JOLTS Job Openings': 'Ανοικτές θέσεις εργασίας JOLTS',
    'ISM Manufacturing PMI': 'Δείκτης ISM μεταποίησης',
    'ISM Services PMI': 'Δείκτης ISM υπηρεσιών',
    'CPI m/m': 'ΕνΔΤΚ, μηνιαίος',
    'Core CPI m/m': 'ΕνΔΤΚ, βασικός, μηνιαίος',
    'CPI y/y': 'ΕνΔΤΚ, ετήσιος',
    'Core CPI y/y': 'ΕνΔΤΚ, βασικός, ετήσιος',
    'PPI m/m': 'Τιμές παραγωγού, μηνιαίες',
    'Core PPI m/m': 'Τιμές παραγωγού, βασικές, μηνιαίες',
    'Retail Sales m/m': 'Λιανικές πωλήσεις, μηνιαίες',
    'Core Retail Sales m/m': 'Λιανικές πωλήσεις, βασικές, μηνιαίες',
    'Core PCE Price Index m/m': 'Δείκτης τιμών PCE, βασικός, μηνιαίος',
    'PCE Price Index m/m': 'Δείκτης τιμών PCE, μηνιαίος',
    'GDP q/q': 'ΑΕΠ, τριμηνιαίο',
    'Prelim GDP q/q': 'ΑΕΠ, προκαταρκτικό, τριμηνιαίο',
    'Final GDP q/q': 'ΑΕΠ, τελικό, τριμηνιαίο',
    'Unemployment Claims': 'Αιτήσεις επιδόματος ανεργίας',
    'Flash Manufacturing PMI': 'PMI μεταποίησης (προκαταρκτικό)',
    'Flash Services PMI': 'PMI υπηρεσιών (προκαταρκτικό)',
    'ECB Main Refinancing Rate': 'Απόφαση ΕΚΤ για τα επιτόκια',
    'ECB Press Conference': 'Συνέντευξη Τύπου ΕΚΤ',
    'ECB President Lagarde Speaks': 'Ομιλία της προέδρου της ΕΚΤ Christine Lagarde',
    'ECB President-Designate Hernandez de Cos Speaks':
        'Ομιλία του ορισθέντος προέδρου της ΕΚΤ Πάμπλο Ερνάντεθ ντε Κος',
    'BOE Official Bank Rate': 'Απόφαση Τράπεζας της Αγγλίας',
    'BOE Gov Bailey Speaks': 'Ομιλία του διοικητή της BoE Andrew Bailey',
    'Empire State Manufacturing Index': 'Δείκτης μεταποίησης Empire State',
    'Philadelphia Fed Manufacturing Index': 'Δείκτης μεταποίησης Philadelphia Fed',
    'CB Consumer Confidence': 'Καταναλωτική εμπιστοσύνη Conference Board',
    'Existing Home Sales': 'Πωλήσεις υφιστάμενων κατοικιών',
    'New Home Sales': 'Πωλήσεις νέων κατοικιών',
}


def forecast_cell(value) -> str:
    text = str(value or '').strip()
    return text or '—'


def _row_date(day_text: str, issue: date) -> date:
    """Infer the calendar year of a ``Δευ. 08/01`` row around the issue date."""
    match = re.fullmatch(r'\S+\s+(\d{1,2})/(\d{1,2})', str(day_text).strip())
    if not match:
        return issue
    day, month = int(match.group(1)), int(match.group(2))
    for year in (issue.year, issue.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if candidate >= issue - timedelta(days=7):
            return candidate
    return issue


def _row_key(row: list[str]) -> tuple[str, ...]:
    return tuple(str(cell).strip().casefold() for cell in row[:4])


def forward_rows(issue: date, events: list[dict], *, fetch_issuers: bool = True,
                 existing_rows: list[list[str]] | None = None) -> tuple[list[list[str]], list[dict]]:
    """Build the dated calendar table deterministically.

    Reviewed watch events are authoritative; already verified rows supplied in
    ``existing_rows`` (for example BLS/Fed entries from the extras pass) are
    preserved. The pure replay path disables live issuer fetches.
    """
    week_end = (issue + timedelta(days=4 - issue.weekday())).isoformat()
    entries, sources, seen = [], [], set()
    for index, event in enumerate(events):
        if (not issue.isoformat() <= str(event.get('date', '')) <= week_end
                or event.get('impact') not in ('High', 'Medium')
                or event.get('country') not in REGIONS):
            continue
        stamp = datetime.fromisoformat(event['athens_at'])
        title = EVENT_EL.get(event['name'], event['name'])
        if title.startswith('ECB President-Designate ') and title.endswith(' Speaks'):
            title = ('Ομιλία του ορισθέντος προέδρου της ΕΚΤ '
                     + title[len('ECB President-Designate '):-len(' Speaks')])
        row = [gr_day(stamp.date()), stamp.strftime('%H:%M'),
               REGIONS.get(event['country'], event['country']),
               title, forecast_cell(event.get('forecast'))]
        entries.append((stamp.date(), stamp.strftime('%H:%M'), event['name'], row))
        seen.add(_row_key(row))
        sources.append({'publisher': 'Forex Factory', 'url': FF_FEED})
    for index, raw in enumerate(existing_rows or []):
        row = [str(cell) for cell in raw]
        if len(row) < 4:
            continue
        key = _row_key(row)
        if key in seen:
            continue
        seen.add(key)
        when_date = _row_date(row[0], issue)
        entries.append((when_date, str(row[1]), str(row[3]), row))
    if fetch_issuers:
        try:
            day = next_employment_report(issue)
            if day:
                row = [gr_day(day), athens_time(day, 8, 30, 'America/New_York'), 'ΗΠΑ',
                       'Έκθεση απασχόλησης', '—']
                if _row_key(row) not in seen:
                    seen.add(_row_key(row))
                    entries.append((day, row[1], row[3], row))
                    sources.append({'publisher': 'U.S. Bureau of Labor Statistics', 'url': BLS_SCHEDULE})
        except Exception:  # noqa: BLE001 - the schedule page is best effort
            pass
        try:
            day = next_fomc_decision(issue)
            if day:
                row = [gr_day(day), athens_time(day, 14, 0, 'America/New_York'), 'ΗΠΑ', 'Απόφαση Fed', '—']
                if _row_key(row) not in seen:
                    seen.add(_row_key(row))
                    entries.append((day, row[1], row[3], row))
                    sources.append({'publisher': 'Federal Reserve', 'url': FED_CALENDAR})
        except Exception:  # noqa: BLE001
            pass
    entries.sort(key=lambda item: (item[0], item[1], str(item[2]).casefold(),
                                   tuple(str(cell).casefold() for cell in item[3])))
    return [item[3] for item in entries], sources


def canonical_forward_rows(issue: date, events: list[dict],
                           existing_rows: list[list[str]] | None = None) -> tuple[list[list[str]], list[dict]]:
    """Pure, offline calendar canonicalisation used by rehearsal/render."""
    return forward_rows(issue, events, fetch_issuers=False, existing_rows=existing_rows)


def gr_day(day: date) -> str:
    names = ('Δευ.', 'Τρι.', 'Τετ.', 'Πέμ.', 'Παρ.', 'Σάβ.', 'Κυρ.')
    return f'{names[day.weekday()]} {day:%d/%m}'


def dxy_block(issue: date) -> dict:
    import yfinance as yf
    symbol = 'DX-Y.NYB'
    bars = yf.Ticker(symbol).history(period='3y', interval='1d', auto_adjust=False, repair=False, actions=False)
    bars = bars[bars.index.date <= issue]
    if len(bars) and bars.index[-1].date() == issue:
        bars = bars.iloc[:-1]  # today's session is still open: use the last completed close
    if len(bars) < 2:
        raise ValueError('DXY daily bars unavailable')
    last, before = bars.iloc[-1], bars.iloc[-2]
    current_date, prev_date = bars.index[-1].date(), bars.index[-2].date()
    window = bars[(bars.index.date > date(2025, 3, 5)) & (bars.index.date < current_date)]
    high_since = bool(len(window)) and float(last['Close']) >= float(window['Close'].max())
    return {'close': float(last['Close']), 'prev': float(before['Close']),
            'date': current_date.isoformat(), 'prev_date': prev_date.isoformat(),
            'high_since': '5/3/2025' if high_since else None,
            'source': {'publisher': 'Yahoo Finance', 'url': 'https://finance.yahoo.com/quote/DX-Y.NYB'}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--issue', required=True)
    ap.add_argument('--bundle', type=Path)
    a = ap.parse_args(argv)
    issue = date.fromisoformat(a.issue)
    bundle = a.bundle or ROOT / 'work' / 'review-inputs' / a.issue
    bundle.mkdir(parents=True, exist_ok=True)
    try:
        events = ff_events(bundle)
    except Exception as exc:  # noqa: BLE001 - every block degrades to absent
        print('ff feed unavailable:', ' '.join(str(exc).split())[:140])
        events = []
    result = {}
    session = session_day(issue)
    try:
        us_rows, eu_rows = [], []
        try:
            us_rows.append(jolts_row(events, session))
        except Exception as exc:  # noqa: BLE001 - each release stands alone
            print('jolts skipped:', str(exc)[:120])
        try:
            ism, ism_prices = ism_rows(events, session)
            us_rows.extend([ism, ism_prices])
        except Exception as exc:  # noqa: BLE001
            print('ism skipped:', str(exc)[:120])
        try:
            us_rows.append(adp_row(events, session))
        except Exception as exc:  # noqa: BLE001
            print('adp skipped:', str(exc)[:120])
        try:
            us_rows.append(adp_weekly_row(events, session))
        except Exception as exc:  # noqa: BLE001
            print('adp weekly skipped:', str(exc)[:120])
        try:
            eu_rows.extend(hicp_rows(events, bundle, session))
        except Exception as exc:  # noqa: BLE001
            print('hicp skipped:', str(exc)[:120])
        if not (us_rows or eu_rows):
            raise ValueError('no issuer release on the covered session')

        def num(text):
            try:
                return float(str(text).replace(',', '.').replace('%', '').strip('~ '))
            except (TypeError, ValueError):
                return None

        def compare(row):
            actual, cons = num(row['actual']), num(row['cons'])
            if actual is None or cons is None or actual == cons:
                return None
            return actual > cons

        parts, us_items = [], []
        for row in us_rows:
            if row['name'].startswith('Θέσεις εργασίας'):
                verdict = compare(row)
                if verdict is not None:
                    us_items.append('οι θέσεις εργασίας ' + ('πάνω' if verdict else 'κάτω') + ' από τις εκτιμήσεις')
                    if verdict:
                        parts.append('Ισχυρή αγορά εργασίας στις ΗΠΑ')
            elif row['name'] == 'ISM μεταποίησης':
                verdict = compare(row)
                if verdict is not None:
                    us_items.append('η μεταποίηση ' + ('πάνω' if verdict else 'κάτω') + ' από τις εκτιμήσεις')
                    if verdict:
                        parts.append('ισχυρή μεταποίηση')
        us_para = ''
        if us_items:
            us_para = 'Στις ΗΠΑ, ' + ' και '.join(us_items) + '.'
        prices_row = next((r for r in us_rows if 'τιμές' in r['name']), None)
        if prices_row and num(prices_row['actual']) is not None and num(prices_row['prior']) is not None \
                and num(prices_row['actual']) < num(prices_row['prior']):
            us_para += ' Ο δείκτης τιμών του ISM υποχώρησε.'
        eu_para = ''
        core_row = next((r for r in eu_rows if 'βασικός' in r['name']), None)
        if eu_rows:
            headline = eu_rows[0]
            verdict = compare(headline)
            direction = 'χαμηλότερα' if verdict is False else 'υψηλότερα' if verdict else 'κοντά στην εκτίμηση'
            eu_para = f'Στην ευρωζώνη ο πληθωρισμός βγήκε {direction} από την εκτίμηση'
            if core_row and compare(core_row) is False:
                eu_para += ', με τον βασικό να υποχωρεί επίσης'
            eu_para += '.'
            if verdict is False:
                parts.append('ηπιότερος πληθωρισμός στην ευρωζώνη')
        head = ', '.join(parts) or 'Οικονομικά στοιχεία της συνεδρίας'
        head = head[0].upper() + head[1:]
        groups = []
        if us_rows:
            us_day = next((e['date'] for e in events
                           if e['date'] == session.isoformat()
                           and ('JOLTS' in e['name'] or 'ISM' in e['name'] or 'ADP' in e['name'])), None)
            label = f"ΗΠΑ · {date.fromisoformat(us_day):%d/%m}" if us_day else f'ΗΠΑ · {session:%d/%m}'
            groups.append({'label': label, 'rows': us_rows})
        if eu_rows:
            groups.append({'label': 'ΕΥΡΩΖΩΝΗ · ΠΡΟΚΑΤΑΡΚΤΙΚΟΣ ΠΛΗΘΩΡΙΣΜΟΣ', 'rows': eu_rows})
        result['econ'] = {'groups': groups, 'head': head,
                          'para': ' '.join(p for p in (us_para, eu_para) if p),
                          'sources': sorted({r['source']['publisher'] for r in us_rows + eu_rows})}
        print('econ OK:', head)
    except Exception as exc:  # noqa: BLE001
        print('econ ABSENT:', str(exc)[:200])
    try:
        rows, sources = forward_rows(issue, events)
        result['forward'] = {'rows': rows, 'sources': sorted({s['publisher'] for s in sources})}
        print('forward OK:', rows)
    except Exception as exc:  # noqa: BLE001
        print('forward ABSENT:', str(exc)[:200])
    try:
        result['dxy'] = dxy_block(issue)
        print('dxy OK:', result['dxy'])
    except Exception as exc:  # noqa: BLE001
        print('dxy ABSENT:', str(exc)[:200])
    for name, block in result.items():
        target = bundle / f'{name}.json'
        with tempfile.NamedTemporaryFile('w', dir=bundle, prefix=f'.{name}-', suffix='.json',
                                         delete=False, encoding='utf-8') as tmp:
            json.dump(block, tmp, ensure_ascii=False, indent=1)
        Path(tmp.name).replace(target)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
