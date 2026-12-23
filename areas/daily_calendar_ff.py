"""Forex Factory JSON calendar (High + Medium impact) — the standard calendar source.

Feed contract (official FF feed served from their CDN, verified live):
  https://nfs.faireconomy.media/ff_calendar_thisweek.json
  fields: title, country, date (ISO-8601 with -05:00 ET offset), impact
          (High/Medium/Low), forecast, previous.  No `actual` field exists.
Raw bytes are archived per issue; the packet carries the feed's verbatim
values only and is validated by daily_calendar.validate_ff_evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import daily_calendar as calendar

ROOT = Path(__file__).resolve().parents[1]
ATHENS = ZoneInfo('Europe/Athens')
FEED = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
COUNTRIES = ('USD', 'EUR', 'GBP', 'JPY', 'CNY', 'CHF')
IMPACT = ('High', 'Medium')


def _unit(text: str) -> str:
    text = (text or '').strip()
    for suffix in ('%', 'M', 'B', 'K'):
        if text.endswith(suffix):
            return suffix
    return '—'


def fetch_feed() -> tuple[bytes, str]:
    from curl_cffi import requests
    response = requests.get(FEED, impersonate='chrome', http_version='v1', timeout=15)
    response.raise_for_status()
    if not response.text.lstrip().startswith('['):
        raise ValueError('Forex Factory feed did not return a JSON array')
    json.loads(response.text)  # fail closed on malformed bytes
    return response.text.encode('utf-8'), response.url


def build_packet(issue: date, raw: bytes, fetched_at: datetime, url: str = FEED) -> dict:
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError('Forex Factory feed is not a list')
    digest = hashlib.sha256(raw).hexdigest()
    events = []
    for row in rows:
        if not isinstance(row, dict) or row.get('impact') not in IMPACT:
            continue
        if row.get('country') not in COUNTRIES:
            continue
        try:
            when = datetime.fromisoformat(row['date']).astimezone(ATHENS)
        except (KeyError, ValueError):
            continue
        week_end = issue + timedelta(days=4 - issue.weekday())
        if not issue <= when.date() <= week_end:
            continue
        title = ' '.join(str(row.get('title') or '').split())
        if not title:
            continue
        slot = 'watch.US' if row['country'] == 'USD' else 'watch.EU'
        event = {
            'id': f"ff-{when:%Y%m%d%H%M}-{row['country'].lower()}-{len(events)}",
            'slot': slot, 'impact': row['impact'], 'country': row['country'],
            'name': title, 'period': '', 'unit': _unit(row.get('forecast') or row.get('previous')),
            'source': {'publisher': 'Forex Factory', 'url': url, 'date': issue.isoformat(),
                       'checked_at': fetched_at.isoformat(timespec='seconds'),
                       'excerpt': json.dumps(row, ensure_ascii=False, sort_keys=True)},
            'source_at': row['date'], 'athens_at': when.isoformat(),
            'released': when <= fetched_at,
        }
        if row.get('previous'):
            event['prior'] = {'value': str(row['previous']), 'source': event['source']}
        if row.get('forecast'):
            event['consensus'] = {'value': str(row['forecast']), 'source': event['source']}
        events.append(event)
    events.sort(key=lambda e: e['athens_at'])
    coverage = {}
    for slot in ('watch.US', 'watch.EU'):
        coverage[slot] = {'status': 'reviewed', 'date': issue.isoformat(),
                          'sources': [{'publisher': 'Forex Factory', 'url': url,
                                       'date': issue.isoformat(), 'checked_at': fetched_at.isoformat(timespec='seconds'),
                                       'excerpt': f'feed sha256 {digest} · {len(rows)} rows'}]}
    return {'source_route': 'forex_factory', 'issue_date': issue.isoformat(),
            'feed_sha256': digest, 'coverage': coverage, 'events': events,
            'lead': events[0]['id'] if events else None, 'rationales': []}


def write_packet(issue: date, packet: dict) -> Path:
    bundle = ROOT / 'work/review-inputs' / str(issue)
    sources = bundle / 'sources'
    sources.mkdir(parents=True, exist_ok=True)
    (sources / f'ff-calendar-{issue}.json').write_bytes(json.dumps(packet, ensure_ascii=False, indent=2).encode('utf-8') + b'\n')
    target = bundle / 'calendar.json'
    with tempfile.NamedTemporaryFile('w', dir=bundle, delete=False, encoding='utf-8') as stage:
        json.dump(packet, stage, ensure_ascii=False, indent=2)
        stage.write('\n')
        staged = Path(stage.name)
    staged.replace(target)
    return target


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--issue', help='issue day YYYY-MM-DD (default: today Athens)')
    parser.add_argument('--dry', action='store_true', help='validate and report without writing')
    opts = parser.parse_args(argv)
    now = datetime.now(ATHENS)
    issue = date.fromisoformat(opts.issue) if opts.issue else now.date()
    label = f'Ημερολόγιο Forex Factory {issue:%d/%m}'
    if issue.weekday() >= 5:
        return 0
    try:
        raw, url = fetch_feed()
        packet = build_packet(issue, raw, now, url)
        calendar.validate_ff_evidence(issue, packet, as_of=now)
        count = len(packet['events'])
        if opts.dry:
            print(f'{label}: ΕΓΚΥΡΟ — {count} high/medium συμβάντα (feed {packet["feed_sha256"][:12]}).')
            return 0
        path = write_packet(issue, packet)
        print(f'{label}: γράφτηκε ({count} high/medium συμβάντα) — {path}')
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f'{label}: ΚΡΑΤΗΣΗ — {" ".join(str(exc).split())[:300]}')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
