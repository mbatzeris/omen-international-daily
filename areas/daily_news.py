#!/usr/bin/env python3
"""News evidence for the daily international edition.

Collects the approved public feeds (CNBC Markets, MarketWatch, Bloomberg
Markets, Rigzone), stores the raw bytes and their sha256 per feed, and writes
a timestamped packet for the covered session. Items are evidence, never
editorial claims: the writer cites them by id ({news:<id>}) and the renderer
turns each into an attributed sentence. Nothing is invented; a feed that fails
is declared in the packet, and an empty packet is written as empty.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
import html
import json
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from curl_cffi import requests

ROOT = Path(__file__).resolve().parents[1]
ATHENS = ZoneInfo('Europe/Athens')
FEEDS = {
    'CNBC Markets': 'https://www.cnbc.com/id/20910258/device/rss/rss.html',
    'MarketWatch': 'https://feeds.content.dowjones.io/public/rss/mw_topstories',
    'Bloomberg Markets': 'https://feeds.bloomberg.com/markets/news.rss',
    'Rigzone': 'https://www.rigzone.com/news/rss/rigzone_latest.aspx',
}
SLUGS = {'CNBC Markets': 'cnbc', 'MarketWatch': 'mw', 'Bloomberg Markets': 'bbg', 'Rigzone': 'rigzone'}
# A market-relevant item must touch one of the edition's beats.
KEYWORDS = re.compile(
    r'\b(?:oil|brent|crude|opec|hormuz|houthi|red sea|tanker|treasur\w*|yield\w*|fed|federal reserve|powell|'
    r'rate cut|rate hike|rate decision|inflation|cpi|ecb|lagarde|boe|nvidia|semiconductor\w*|chip\w*|'
    r'stocks?|equit\w*|futures|dollar|euro|yen|gold|tariff\w*|nikkei|kospi|hang seng|china|japan|korea|'
    r'wall street|s&p|nasdaq|dow|rall\w*|sell-?off|slump\w*|surg\w*|tumbl\w*|'
    r'jobs?|payrolls?|adp|jolts|ism|pmi|employment|unemployment|jobless|gdp|pce|retail sales|'
    r'earnings|guidance|outlook|forecast|revenue|testimony|hearing|senate|congress|lawmakers?|'
    r'export\w*|sanction\w*|iran|bond\w*|hike\w*|stoxx|dax|ftse|cac|europe\w*|asia\w*)\b',
    re.I)
PER_FEED, MAX_ITEMS = 7, 24
TAGS = re.compile(r'<[^>]+>')
SPACES = re.compile(r'\s+')


def clean(text: str | None, limit: int = 280) -> str:
    text = html.unescape(TAGS.sub(' ', text or ''))
    return SPACES.sub(' ', text).strip()[:limit]


def parse_feed(name: str, body: bytes, fetched_at: datetime) -> list[dict]:
    root = ET.fromstring(body)
    out = []
    for item in root.iter('item'):
        title = clean(item.findtext('title'), 220)
        link = (item.findtext('link') or '').strip()
        stamp = item.findtext('pubDate')
        if not (title and link):
            continue
        try:
            published = parsedate_to_datetime(stamp) if stamp else fetched_at
        except (TypeError, ValueError):
            published = fetched_at
        if published.tzinfo is None:
            published = published.replace(tzinfo=ZoneInfo('UTC'))
        out.append({'feed': name, 'title': title, 'url': link,
                    'published': published.isoformat(),
                    'athens': published.astimezone(ATHENS).strftime('%d/%m %H:%M'),
                    'excerpt': clean(item.findtext('description'), 280)})
    return out


def window_start_for(window_end: datetime) -> datetime:
    """Six hours before the last completed NYSE close (U2).

    Monday editions start on Friday 17:00 Athens, so the Friday close, the
    payrolls and the weekend wraps stay in the packet; holidays follow the
    exchange calendar instead of a fixed 30-hour lookback.
    """
    from daily_data_pull import completed
    sessions = completed('NYSE', window_end)
    session_day = sessions[-1] if isinstance(sessions[-1], date) else date.fromisoformat(str(sessions[-1]))
    close = datetime.combine(session_day, time(16, 0), tzinfo=ZoneInfo('America/New_York'))
    return close.astimezone(ATHENS) - timedelta(hours=6)


def collect(issue: str, out_dir: Path, hours: int = 30, until_now: bool = False) -> dict:
    day = date.fromisoformat(issue)
    fetched_at = datetime.now(ATHENS)
    # The cron stamps its edition at 08:45 Athens: by default the window ends
    # there, so a later review run cannot leak post-cutoff news into the draft.
    window_end = fetched_at if until_now else min(fetched_at, datetime.combine(day, datetime.min.time(), ATHENS).replace(hour=8, minute=45))
    window_start = window_start_for(window_end)
    span_hours = (window_end - window_start).total_seconds() / 3600
    limit = max(MAX_ITEMS, int(-(-MAX_ITEMS * span_hours // 30)))
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / 'news'
    raw_dir.mkdir(exist_ok=True)
    feeds, items = [], []
    for name, url in FEEDS.items():
        slug = SLUGS[name]
        entry: dict = {'name': name, 'url': url, 'slug': slug, 'fetched_at': fetched_at.isoformat()}
        try:
            r = requests.get(url, impersonate='chrome', http_version='v1', timeout=15)
            body = r.content
            entry.update(status='ok' if r.status_code == 200 else 'http_error', http=r.status_code,
                         bytes=len(body), sha256=sha256(body).hexdigest())
            if r.status_code == 200:
                (raw_dir / f'{slug}.xml').write_bytes(body)
                parsed = parse_feed(name, body, fetched_at)
                entry['items'] = len(parsed)
                items.extend(parsed)
            else:
                entry['items'] = 0
        except Exception as exc:  # noqa: BLE001 - each feed fails independently
            entry.update(status='error', http=None, bytes=0, sha256=None, items=0,
                         error=f'{type(exc).__name__}: {exc}'[:200])
        feeds.append(entry)
    # Newest-first with a per-feed cap: morning Asia headlines must not crowd out the
    # previous evening's US close wrap, and one busy feed must not fill the packet.
    seen, kept, per_feed = set(), [], {}
    for item in sorted(items, key=lambda i: i['published'], reverse=True):
        published = datetime.fromisoformat(item['published']).astimezone(ATHENS)
        if not (window_start <= published <= window_end):
            continue
        if not KEYWORDS.search(f'{item["title"]} {item["excerpt"]}'):
            continue
        key = SPACES.sub(' ', item['title'].casefold())
        if key in seen or per_feed.get(item['feed'], 0) >= PER_FEED:
            continue
        seen.add(key)
        per_feed[item['feed']] = per_feed.get(item['feed'], 0) + 1
        kept.append(item)
        if len(kept) == limit:
            break
    for n, item in enumerate(kept, 1):
        item['id'] = f'{SLUGS[item["feed"]]}-{n}'
    ok = [f for f in feeds if f['status'] == 'ok']
    packet = {'schema': 1, 'issue': day.isoformat(), 'fetched_at': fetched_at.isoformat(),
              'window': {'start': window_start.isoformat(), 'hours': round(span_hours, 1),
                         'end': fetched_at.isoformat()},
              'feeds': feeds, 'items': kept,
              'status': 'ok' if ok and len(ok) == len(feeds) else ('partial' if ok else 'failed')}
    target = out_dir / 'news.json'
    with tempfile.NamedTemporaryFile('w', dir=out_dir, prefix='.news-', suffix='.json',
                                     delete=False, encoding='utf-8') as tmp:
        json.dump(packet, tmp, ensure_ascii=False, indent=1)
    Path(tmp.name).replace(target)
    return packet


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--issue', required=True)
    ap.add_argument('--out', type=Path, help='packet directory (default work/review-inputs/<issue>)')
    ap.add_argument('--hours', type=int, default=30)
    ap.add_argument('--until-now', action='store_true')
    ap.add_argument('--dry', action='store_true')
    a = ap.parse_args(argv)
    if date.fromisoformat(a.issue).isoformat() != a.issue:
        ap.error('--issue must be YYYY-MM-DD')
    out = a.out or ROOT / 'work' / 'review-inputs' / a.issue
    packet = collect(a.issue, out, a.hours, a.until_now)
    names = ', '.join(f"{f['name']}: {f['status']} ({f['items']})" for f in packet['feeds'])
    print(f"Ειδήσεις {a.issue} — {len(packet['items'])} σχετικά items · {names}")
    for item in packet['items'][:6]:
        print(f"  {item['id']} · {item['feed']} · {item['athens']} · {item['title'][:90]}")
    return 0 if packet['items'] or packet['status'] != 'failed' else 2


if __name__ == '__main__':
    sys.exit(main())
