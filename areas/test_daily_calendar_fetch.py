"""Offline tests for the pre-08:40 calendar fetcher/publisher.

The HTTP layer is replaced by a fixture client. Each fixture mirrors the real
publisher markup that the parsers read, so the test exercises the same paths as
a live run without network access or a browser.
"""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import date, datetime, time
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import daily_calendar as calendar
import daily_calendar_fetch as fetch


ISSUE = date(2026, 12, 1)
NOW = datetime(2026, 12, 1, 7, 30, tzinfo=fetch.ATHENS)


BEA_HTML = """<html><body><table>
<tr><th>Year 2026</th><th></th><th>Release</th><th></th></tr>
<tr><td>December 2 8:30 AM</td><td>N ews</td>
    <td>GDP by County and Personal Income by County, 2025</td><td></td></tr>
<tr><td>December 23 8:30 AM</td><td>N ews</td>
    <td>Personal Income and Outlays, November 2026</td><td></td></tr>
</table></body></html>"""

BLS_DEC_HTML = """<html><body><table><tr>
<td id="d1130"><p class="day">30</p><p> </p></td>
<td id="d1201"><p class="day">1</p><p><strong>Job Openings and Labor Turnover Survey<br/></strong>
    October 2026<br/>10:00 AM</p></td>
<td id="d1202"><p class="day">2</p><p><strong>County Employment and Wages<br/></strong>
    Second Quarter 2026<br/>10:00 AM</p></td>
</tr></table></body></html>"""

BLS_NOV_HTML = """<html><body><table><tr>
<td id="d1127"><p class="day">27</p><p> </p></td>
<td id="d1130"><p class="day">30</p><p> </p></td>
</tr></table></body></html>"""

FED_DEC_HTML = """<html><body>
<p>December 2026</p>
<p>4:15 p.m.</p><p>H.15 - Selected Interest Rates</p>
<p>1, 2, 3, 4, 7, 8, 9, 10, 11, 14, 15, 16, 17, 18, 21, 22, 23, 24, 28, 29, 30, 31</p>
</body></html>"""

FED_NOV_HTML = """<html><body>
<p>November 2026</p>
<p>4:15 p.m.</p><p>H.15 - Selected Interest Rates</p>
<p>2, 3, 4, 5, 6, 9, 10, 12, 13, 16, 17, 18, 19, 20, 23, 24, 25, 27, 30</p>
</body></html>"""

DOL_HTML = """<html><body>
<p>November 25, 2026</p>
<p>Unemployment Insurance Weekly Claims Report</p>
</body></html>"""

CB_HTML = """<html><body>
<p>Updated: Tuesday, November 24, 2026</p>
<p>US Consumer Confidence Surged in November</p>
<p>The Conference Board Consumer Confidence Index rose by 11.4 points to 103.3 (1985=100) in November, up from 91.9 in October.</p>
</body></html>"""

SP_HTML = """<html><body>
<p>Latest PMI releases</p>
<p>December 01 2026 | 07:00 UTC</p><p>Freedom Holding Corp. Kazakhstan Manufacturing PMI</p>
<p>November 26 2026 | 09:00 UTC</p><p>Unicredit Bank Austria Manufacturing PMI</p>
</body></html>"""

CENSUS_HTML = """<html><body>
<p>Construction Spending (Construction Put in Place)</p>
<p>December 1, 2026</p>
<p>10:00 AM</p>
<p>October 2026</p>
<p>Advance Economic Indicators Report (International Trade, Retail, &amp; Wholesale)</p>
<p>November 27, 2026</p>
<p>8:30 AM</p>
<p>October 2026</p>
</body></html>"""

EUROSTAT_DEC_TEXT = """Release calendar
This week
30 November – 4 December 2026
Mon 30/11
Flash estimate inflation euro area, November 2026
30 November 2026
Data release
Tue 01/12
Unemployment, October 2026
01 December 2026
Data release
Industrial turnover, September 2026
01 December 2026
Data release
"""

EUROSTAT_NOV_TEXT = """Release calendar
This week
30 November – 4 December 2026
Mon 30/11
Flash estimate inflation euro area, November 2026
30 November 2026
Data release
Tue 01/12
Unemployment, October 2026
01 December 2026
Data release
"""

ECB_HTML = """<html><body><p>Weekly schedule</p>
<p>Monday, 30 November 2026</p>
<p>Event:</p><p>Securities holdings statistics (Dataset: SHSS)</p>
<p>Time:</p><p>10:00</p>
<p>Tuesday, 1 December 2026</p>
<p>Event:</p><p>TARGET balances statistics (Dataset: TGB)</p>
<p>Time:</p><p>10:00</p>
</body></html>"""

IFO_HTML = """<html><body>
<p>Previous Results</p>
<p>ifo Business Climate Rises (September 2026)</p>
<p>ifo Business Climate Index rose to 89.9 points in September, up from 88.8 points in August.</p>
<p>Upcoming Release Dates</p>
<p>17 December 2026 10:30 CET/CEST</p>
</body></html>"""

EC_HTML = """<html><body>
<p>Latest update: Press release business and consumer survey results (incl. ESI, EEI, EUI, sectoral CIs) - 29 October 2026.</p>
<p>Next update: Press release business and consumer survey results (incl. ESI, EEI, EUI, sectoral CIs) - 1 December 2026.</p>
<p>October 2026 : Economic Sentiment declines in both the EU and the euro area</p>
<p>In October 2026, the Economic Sentiment Indicator (ESI) declined for the second consecutive month in both the EU and the euro area, falling by 0.6 points to 96.9 in both areas.</p>
</body></html>"""

ECONODAY_WEEK_HTML = """<html><body><table>
<tr>
<td class="navwkday">Monday&nbsp;Nov&nbsp;30</td>
<td class="currentnavwkday">Tuesday&nbsp;Dec&nbsp;1</td>
<td class="navwkday">Wednesday&nbsp;Dec&nbsp;2</td>
<td class="navwkday">Thursday&nbsp;Dec&nbsp;3</td>
<td class="navwkday">Friday&nbsp;Dec&nbsp;4</td>
<td class="navwkday">Saturday&nbsp;Dec&nbsp;5</td>
</tr>
<tr>
<td class="events"></td>
<td class="events">
  <div class="econoevents" data-country="US">
    <img alt="USA"/><a href="byevent?fid=691584&amp;year=2026&amp;lid=0#top">US:JOLTS</a>
    <span class="consensus-img"><img alt="[Report]"/></span>
    <span class="evnt_dt"> 10:00 AM ET</span>
  </div>
  <div class="econoevents" data-country="EZ">
    <img alt="EU"/><a href="byevent?fid=682524&amp;year=2026&amp;lid=0#top">EZ:EC Economic Sentiment</a>
    <span class="consensus-img"><img alt="[Report]"/></span>
    <span class="evnt_dt"> 5:00 AM ET</span>
  </div>
</td>
<td class="events"></td>
<td class="events"></td>
<td class="events"></td>
<td class="eventsfri"></td>
</tr>
</table></body></html>"""

ECONODAY_JOLTS_HTML = """<html><body>
<p>Econoday Economic Report: United States : JOLTS</p>
<p>Released On 12/1/2026 10:00:00 AM For Oct, 2026</p>
<table>
<tr><th></th><th>Prior</th><th>Consensus</th><th>Consensus Range</th></tr>
<tr><td>Job Openings</td><td>7.523M</td><td>7.425M</td><td>7.200M to 7.560M</td></tr>
</table>
</body></html>"""

ECONODAY_ESI_HTML = """<html><body>
<p>Econoday Economic Report: Eurozone : EC Economic Sentiment</p>
<p>Released On 12/1/2026 5:00:00 AM For Nov, 2026</p>
<table>
<tr><th></th><th>Prior</th><th>Consensus</th><th>Consensus Range</th></tr>
<tr><td>Economic Sentiment</td><td>96.9</td><td>96.2</td><td>95.0 to 97.0</td></tr>
</table>
</body></html>"""

BLS_JOLTS_NR0_HTML = """<html><body>
<p>For release 10:00 a.m. (ET) Tuesday, November 3, 2026 USDL-26-1630</p>
<p>JOB OPENINGS AND LABOR TURNOVER — SEPTEMBER 2026</p>
<p>The number of job openings was little changed at 7.5 million in September.</p>
</body></html>"""

BLS_JOLTS_T01_HTML = """<html><body><table>
<tr><td>Industry and region</td><td>Levels (in thousands)</td><td>Rates</td></tr>
<tr><td>Sept. 2025</td><td>June 2026</td><td>July 2026</td><td>Aug. 2026</td>
    <td>Sept. 2026 ( p )</td><td>Change from: Aug. 2026 - Sept. 2026 ( p )</td>
    <td>Sept. 2025</td><td>June 2026</td><td>July 2026</td><td>Aug. 2026</td>
    <td>Sept. 2026 ( p )</td></tr>
<tr><td>Total</td><td>7,169</td><td>7,182</td><td>7,335</td><td>7,190</td><td>7,523</td>
    <td>333</td><td>4.3</td><td>4.3</td><td>4.4</td><td>4.3</td><td>4.5</td></tr>
</table></body></html>"""


EC_PDF_URL = ('https://ec.europa.eu/economy_finance/db_indicators/surveys/documents/calendar/'
              'Publication%20dates%202026.pdf')


def ec_calendar_pdf() -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), 'November 2)')
    page.insert_text((72, 90), '1 December 2026')
    page.insert_text((72, 108), '11h00')
    return document.tobytes()


def fixture_pages() -> dict[str, tuple[int, bytes]]:
    bls_dec = fetch.bls_url(ISSUE)
    bls_nov = fetch.bls_url(date(2026, 11, 30))
    fed_dec = fetch.fed_url(ISSUE)
    fed_nov = fetch.fed_url(date(2026, 11, 30))
    census = fetch.census_url(ISSUE)
    ecb = 'https://www.ecb.europa.eu/press/calendars/weekly/html/index.en.html'
    ifo = 'https://www.ifo.de/en/survey/ifo-business-climate-index-germany'
    ec = ('https://economy-finance.ec.europa.eu/economic-forecast-and-surveys/'
          'business-and-consumer-surveys/latest-business-and-consumer-surveys_en')
    return {
        'https://www.bea.gov/news/schedule/full': (200, BEA_HTML.encode()),
        bls_dec: (200, BLS_DEC_HTML.encode()),
        bls_nov: (200, BLS_NOV_HTML.encode()),
        fed_dec: (200, FED_DEC_HTML.encode()),
        fed_nov: (200, FED_NOV_HTML.encode()),
        'https://www.dol.gov/newsroom/releases/eta': (200, DOL_HTML.encode()),
        'https://www.conference-board.org/topics/consumer-confidence': (200, CB_HTML.encode()),
        'https://www.pmi.spglobal.com/': (200, SP_HTML.encode()),
        census: (200, CENSUS_HTML.encode()),
        ecb: (200, ECB_HTML.encode()),
        ifo: (200, IFO_HTML.encode()),
        ec: (200, EC_HTML.encode()),
        fetch.econoday_week_url(ISSUE): (200, ECONODAY_WEEK_HTML.encode()),
        'https://www.bls.gov/news.release/jolts.nr0.htm': (200, BLS_JOLTS_NR0_HTML.encode()),
        'https://www.bls.gov/news.release/jolts.t01.htm': (200, BLS_JOLTS_T01_HTML.encode()),
        'https://global.econoday.com/byevent?fid=691584&year=2026&lid=0': (
            200, ECONODAY_JOLTS_HTML.encode()),
        'https://global.econoday.com/byevent?fid=682524&year=2026&lid=0': (
            200, ECONODAY_ESI_HTML.encode()),
        EC_PDF_URL: (200, ec_calendar_pdf()),
    }


def render_pages() -> dict[str, tuple[int, bytes]]:
    return {
        fetch.eurostat_url(ISSUE): (200, EUROSTAT_DEC_TEXT.encode()),
        fetch.eurostat_url(date(2026, 11, 30)): (200, EUROSTAT_NOV_TEXT.encode()),
    }


class FakeClient(fetch.Client):
    """Serve dated fixtures instead of touching the network."""

    def __init__(self, pages, renders=None, *, now=NOW):
        self.pages = dict(pages)
        self.renders = dict(renders or {})
        self.now = now
        self.calls = []

    def _response(self, url, table):
        self.calls.append(url)
        status, body = table.get(url, (599, b'missing fixture'))
        return fetch.Response(url=url, final_url=url, status=status, body=body,
                              fetched_at=self.now,
                              error=None if status else 'fixture transport failure')

    def get(self, url):
        return self._response(url, self.pages)

    def render(self, url):
        return self._response(url, self.renders)


def build(client):
    return fetch.build_issue(ISSUE, client=client, now=client.now)


class CompletePacketTest(unittest.TestCase):
    def test_complete_packet_validates_and_writes_atomically(self):
        client = FakeClient(fixture_pages(), render_pages())
        build_result = build(client)
        checked = calendar.validate_evidence(ISSUE, build_result.packet)
        self.assertEqual(checked['lead'], 'ec_esi')
        self.assertEqual([row['id'] for row in checked['watch']], ['ec_esi', 'bls_jolts'])
        esi = next(row for row in checked['watch'] if row['id'] == 'ec_esi')
        self.assertEqual(esi['period'], 'November 2026')
        self.assertEqual(esi['athens_at'], '2026-12-01T12:00:00+02:00')
        self.assertEqual(esi['prior']['value'], '96.9')
        self.assertEqual(esi['consensus']['value'], '96.2')
        self.assertEqual(build_result.packet['coverage']['watch.US']['date'], '2026-12-01')
        self.assertEqual(build_result.packet['coverage']['previous.US']['date'], '2026-11-30')
        self.assertEqual(build_result.packet['coverage']['previous.EU']['date'], '2026-11-30')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = fetch.publish(ISSUE, build_result, checked, root=root, built_at=NOW)
            self.assertEqual(path, root / 'work/review-inputs/2026-12-01/calendar.json')
            self.assertTrue(path.is_file())
            self.assertTrue((path.parent / 'SOURCES.md').is_file())
            self.assertTrue((path.parent / 'sources/retrieval-receipts.json').is_file())
            self.assertTrue(list((path.parent / 'sources').glob('*.html')))
            self.assertFalse(list((path.parent).parent.glob('.stage-*')))
            reloaded = calendar.load_evidence(ISSUE, path)
            self.assertEqual(reloaded['lead'], 'ec_esi')
            jolts = next(row for row in reloaded['watch'] if row['id'] == 'bls_jolts')
            self.assertEqual(jolts['prior']['value'], '7.523')
            self.assertEqual(jolts['consensus']['value'], '7.425')
            self.assertEqual([row['id'] for row in reloaded['watch']], ['ec_esi', 'bls_jolts'])
            self.assertFalse(reloaded['previous'])

    def test_every_packet_excerpt_is_verbatim_in_the_saved_bytes(self):
        client = FakeClient(fixture_pages(), render_pages())
        result = build(client)
        table = {**client.pages, **client.renders}

        def check(record):
            body = table[record['url']][1]
            text = fetch.norm(fetch.extract_text(body, record['url']))
            self.assertIn(fetch.norm(record['excerpt']), text,
                          f'{record["publisher"]} excerpt is not a verbatim window')

        for entry in result.packet['coverage'].values():
            for source in entry['sources']:
                check(source)
        for row in result.packet['events']:
            check(row['source'])
            for field in ('prior', 'consensus', 'actual'):
                if field in row:
                    check(row[field]['source'])
        self.assertIn('Every excerpt is a verbatim', (fetch.render_sources(
            ISSUE, result.packet, calendar.validate_evidence(ISSUE, result.packet),
            result.receipts, result.notes, result.coverage_meta, NOW)))


class DryRunTest(unittest.TestCase):
    def test_dry_run_validates_without_writing(self):
        client = FakeClient(fixture_pages(), render_pages())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stdout = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
                code = fetch.main(['--issue', '2026-12-01', '--dry'], client=client,
                                  root=root, now=NOW)
            self.assertEqual(code, 0)
            self.assertIn('ΕΠΙΚΥΡΩΣΗ ΠΕΡΑΣΕ', stdout.getvalue())
            self.assertFalse(list(root.rglob('calendar.json')))
            self.assertFalse(list(root.rglob('SOURCES.md')))


class HoldTest(unittest.TestCase):
    def test_missing_required_publisher_holds_and_writes_nothing(self):
        pages = fixture_pages()
        pages[fetch.bls_url(ISSUE)] = (503, b'busy')
        client = FakeClient(pages, render_pages())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stderr = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                code = fetch.main(['--issue', '2026-12-01'], client=client, root=root, now=NOW)
            self.assertEqual(code, 1)
            message = stderr.getvalue()
            self.assertIn('ΚΡΑΤΗΣΗ', message)
            self.assertIn('BLS', message)
            self.assertIn('unreachable', message)
            self.assertFalse((root / 'work/review-inputs/2026-12-01/calendar.json').exists())
            self.assertFalse(list(root.rglob('calendar.json')))
            self.assertFalse(list(root.rglob('.stage-*')))

    def test_watch_release_past_at_fetch_time_holds(self):
        late = datetime(2026, 12, 1, 17, 5, tzinfo=fetch.ATHENS)
        client = FakeClient(fixture_pages(), render_pages(), now=late)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stderr = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                code = fetch.main(['--issue', '2026-12-01'], client=client, root=root, now=late)
            self.assertEqual(code, 1)
            message = stderr.getvalue()
            self.assertIn('already past', message)
            self.assertIn('bls_jolts', message)
            self.assertFalse(list(root.rglob('calendar.json')))
            self.assertFalse(list(root.rglob('.stage-*')))

    def test_publish_failure_leaves_no_packet_or_stage_directory(self):
        client = FakeClient(fixture_pages(), render_pages())
        result = build(client)
        checked = calendar.validate_evidence(ISSUE, result.packet)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(fetch, 'save_page', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    fetch.publish(ISSUE, result, checked, root=root, built_at=NOW)
            self.assertFalse(list(root.rglob('calendar.json')))
            self.assertFalse(list(root.rglob('.stage-*')))
            self.assertFalse(list(root.rglob('SOURCES.md')))


class ParserTest(unittest.TestCase):
    def test_bea_pio_table_and_next_release(self):
        html = """<html><body>
        <table>
        <tr><td>Personal Income and Related Measures [Percent change from preceding month]</td></tr>
        <tr><td></td><td>September</td><td>October</td></tr>
        <tr><td>PCE price index</td><td>0.5</td><td>0.3</td></tr>
        </table>
        <p>EMBARGOED UNTIL RELEASE AT 8:30 a.m. EST, Wednesday, November 25, 2026</p>
        <p>Next release: December 23, 2026, at 8:30 a.m. EST</p>
        </body></html>"""
        self.assertEqual(fetch.bea_pio_row(html),
                         {'prior': '0.5', 'actual': '0.3',
                          'months': ['September', 'October'],
                          'text': 'PCE price index 0.5 0.3'})
        meta = fetch.bea_release_meta(fetch.extract_text(html.encode()))
        self.assertEqual(meta['released'], date(2026, 11, 25))
        self.assertEqual(meta['next'], {'date': date(2026, 12, 23), 'time': time(8, 30)})

    def test_ec_esi_sentence_and_publication_time(self):
        november = ('In November 2026, the Economic Sentiment Indicator (ESI) eased further in '
                    'both the EU (-0.5 points to 96.0) and the euro area (-0.7 points to 95.8).')
        self.assertEqual(fetch.ec_esi_sentence(november),
                         {'period': 'November 2026', 'value': '95.8',
                          'text': 'In November 2026, the Economic Sentiment Indicator (ESI) eased '
                                  'further in both the EU (-0.5 points to 96.0) and the euro area '
                                  '(-0.7 points to 95.8).'})
        narrative = ('In October 2026, the Economic Sentiment Indicator (ESI) declined for the '
                     'second consecutive month in both the EU and the euro area, falling by 0.6 '
                     'points to 96.9 in both areas.')
        self.assertEqual(fetch.ec_esi_sentence(narrative)['value'], '96.9')
        pdf = ('November 2)\n27 November 2026\n11h00\nDecember\n07 January 2027\n11h00')
        publication = fetch.ec_publication(pdf, date(2026, 11, 27))
        self.assertEqual(publication, {'time': time(11, 0), 'period': 'November 2026'})
        self.assertEqual(fetch.ec_publication(pdf, date(2027, 1, 7)),
                         {'time': time(11, 0), 'period': 'December 2026'})
        self.assertIsNone(fetch.ec_publication_time(pdf, date(2026, 11, 28)))

    def test_signed_values_are_only_used_when_the_source_carries_the_sign(self):
        self.assertEqual(fetch.decimal_token('-1.9%'), '-1.9')
        self.assertEqual(fetch.decimal_token('1.9 percent below'), '1.9')
        self.assertEqual(fetch.decimal_token('7,523'), '7523')


if __name__ == '__main__':
    unittest.main()
