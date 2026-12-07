"""News packet tests: parse, window, dedupe, per-feed receipts; no network."""
import json
import unittest
from datetime import date, datetime, timedelta
from email.utils import format_datetime
from hashlib import sha256
from pathlib import Path
import tempfile
from unittest.mock import patch
from zoneinfo import ZoneInfo

import daily_news

ATHENS = ZoneInfo('Europe/Athens')
def feed_xml(hours_ago: float = 2, stale_hours: float = 3) -> bytes:
    recent = format_datetime(datetime.now(ZoneInfo('UTC')) - timedelta(hours=hours_ago))
    older = format_datetime(datetime.now(ZoneInfo('UTC')) - timedelta(hours=stale_hours))
    return f"""<?xml version="1.0"?><rss><channel>
<item><title>Oil Surges as Middle East Risks Intensify</title><link>https://ex.com/a</link>
<pubDate>{recent}</pubDate><description>&lt;p&gt;Brent jumps 4.8%.&lt;/p&gt;</description></item>
<item><title>Celebrity wedding photos</title><link>https://ex.com/b</link>
<pubDate>{older}</pubDate><description>Not market news.</description></item>
</channel></rss>""".encode()


class NewsPacketTests(unittest.TestCase):
    def test_parse_keeps_items_and_cleans_html(self):
        items = daily_news.parse_feed('Rigzone', feed_xml(), datetime(2026, 12, 2, 5, 0, tzinfo=ATHENS))
        self.assertEqual(len(items), 2)
        oil = next(i for i in items if 'Oil' in i['title'])
        self.assertEqual(oil['excerpt'], 'Brent jumps 4.8%.')
        self.assertEqual(oil['feed'], 'Rigzone')
        self.assertTrue(oil['url'].startswith('https://ex.com/'))

    def test_collect_writes_packet_raw_bytes_and_hashes_with_partial_feeds(self):
        class Resp:
            def __init__(self, status, body):
                self.status_code, self.content = status, body

        def fake_get(url, **kwargs):
            if 'rigzone' in url:
                return Resp(200, feed_xml())
            if 'cnbc' in url:
                return Resp(500, b'error')
            raise RuntimeError('timeout')

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(daily_news.requests, 'get', side_effect=fake_get):
            out = Path(tmp)
            packet = daily_news.collect('2026-12-02', out, until_now=True)
            statuses = {f['name']: f['status'] for f in packet['feeds']}
            self.assertEqual(statuses['Rigzone'], 'ok')
            self.assertEqual(statuses['CNBC Markets'], 'http_error')
            self.assertEqual(statuses['MarketWatch'], 'error')
            self.assertEqual(packet['status'], 'partial')
            self.assertEqual((out / 'news' / 'rigzone.xml').read_bytes(), feed_xml())
            rig = next(f for f in packet['feeds'] if f['name'] == 'Rigzone')
            self.assertEqual(rig['sha256'], sha256(feed_xml()).hexdigest())
            packet_items = json.loads((out / 'news.json').read_text())['items']
            self.assertEqual([i['id'] for i in packet_items], ['rigzone-1'])
            self.assertIn('Oil', packet_items[0]['title'])

    def test_items_outside_the_cutoff_window_are_excluded(self):
        stale = b"""<?xml version="1.0"?><rss><channel>
<item><title>Fed cuts rates</title><link>https://ex.com/c</link>
<pubDate>Mon, 23 Nov 2026 10:00:00 GMT</pubDate><description>old</description></item>
</channel></rss>"""

        class Resp:
            status_code, content = 200, stale

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(daily_news.requests, 'get', return_value=Resp()):
            packet = daily_news.collect('2026-12-02', Path(tmp))
            self.assertEqual(packet['items'], [])
            self.assertEqual(packet['status'], 'ok')


    def test_keywords_cover_jobs_earnings_and_hearings(self):
        for title in ('ADP private payrolls miss estimates', 'Salesforce shares sink on weak guidance',
                      'Huang faces Senate hearing over chips', 'European shares rally as argenx soars'):
            self.assertTrue(daily_news.KEYWORDS.search(title), title)

    def test_one_feed_cannot_fill_the_packet(self):
        now = datetime.now(ZoneInfo('UTC'))
        many = ''.join(f"<item><title>Stocks headline {n}</title><link>https://ex.com/{n}</link>"
                       f"<pubDate>{format_datetime(now - timedelta(minutes=n))}</pubDate></item>" for n in range(20))
        body = f'<?xml version="1.0"?><rss><channel>{many}</channel></rss>'.encode()

        class Resp:
            status_code, content = 200, body
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(daily_news.requests, 'get', return_value=Resp()):
            packet = daily_news.collect(date.today().isoformat(), Path(tmp), until_now=True)
        per_feed = {}
        for item in packet['items']:
            per_feed[item['feed']] = per_feed.get(item['feed'], 0) + 1
        self.assertTrue(per_feed and max(per_feed.values()) <= daily_news.PER_FEED)


if __name__ == '__main__':
    unittest.main()
