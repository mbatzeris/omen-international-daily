"""No-send integration rehearsal for the daily International Markets report.

Input: a frozen market candidate and a separately reviewed calendar packet.
This entry point has no live mode and cannot authorize distribution.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
from datetime import date, datetime, time
from pathlib import Path

import daily_calendar as calendar
import daily_data_pull as market_data
import daily_dispatch as dispatch
import daily_extras
from make_daily import validate_market_data
import write_daily as editor


def common_session(issue: date) -> str:
    plan = calendar.select_sessions(issue)
    days = {plan.completed[venue].day for venue in ('XNYS', 'XNAS', 'SX5E', 'XETR', 'XPAR', 'XLON')}
    if len(days) != 1:
        raise ValueError('regional sessions differ; renderer requires separate dated sections before release')
    return next(iter(days)).isoformat()


def save(path: Path, obj: dict) -> None:
    with path.open('x', encoding='utf-8') as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2, allow_nan=False)


def metric(event: dict, key: str) -> str:
    val = event.get(key, {}).get('value')
    return val.replace('.', ',').replace('-', '−') if val is not None else '—'


REGIONS = {'USD': 'ΗΠΑ', 'EUR': 'ΕΥΡΩΖΩΝΗ', 'GBP': 'ΒΡΕΤΑΝΙΑ',
           'JPY': 'ΙΑΠΩΝΙΑ', 'CNY': 'ΚΙΝΑ', 'CHF': 'ΕΛΒΕΤΙΑ'}
IMPACTS = {'High': 'Υψηλή', 'Medium': 'Μεσαία'}


def _source_publishers(line: str) -> list[str]:
    text = str(line or '').strip()
    if text.startswith('Πηγές:'):
        text = text[len('Πηγές:'):].strip()
    return [part.strip() for part in text.rstrip('.').split('·') if part.strip()]


def with_calendar(payload: dict, checked: dict) -> dict:
    for event in checked['watch'] + checked['previous']:
        if any(c in val for val in (event['name'], event['period'], event['unit']) for c in '<>\n\r'):
            raise ValueError('calendar label contains invalid markup')
    watch = []
    if checked['coverage']['watch.US']['status'] == 'market_closed':
        watch.append(['Wall Street:', ' Κλειστή σήμερα σύμφωνα με το επίσημο ημερολόγιο του NYSE.'])
    # Self-contained calendar table: one chronological row per reviewed watch event.
    watch_events = sorted(checked['watch'], key=lambda event: (
        datetime.fromisoformat(event['athens_at']), str(event.get('name', '')).casefold(),
        str(event.get('id', ''))))
    calendar_rows = [[f"{datetime.fromisoformat(event['athens_at']):%H:%M}",
                      REGIONS.get(event.get('country', ''), '—'), event['name'],
                      metric(event, 'prior'), metric(event, 'consensus'),
                      IMPACTS.get(event.get('impact', ''), '—')]
                     for event in watch_events]
    calendar_source = ' · '.join(dict.fromkeys(event['source']['publisher']
                                               for event in watch_events))
    previous = checked['previous']
    rows = [[event['name'], event['period'], metric(event, 'prior'), metric(event, 'consensus'),
             metric(event, 'actual'), event['unit']] for event in previous]
    sources = dict.fromkeys(f"{event['source']['publisher']}, {datetime.fromisoformat(event['athens_at']):%d/%m}"
                            for event in previous)
    issue = date.fromisoformat(checked['issue_date'])
    edition = payload | {'watch': watch + payload['watch'],
                         'calendar_rows': calendar_rows,
                         'calendar_date': issue.strftime('%d/%m/%Y'),
                         'calendar_source': calendar_source or payload.get('calendar_source', '')}
    # One canonical deterministic dated calendar: reviewed watch events are
    # canonical; verified extras rows already in the payload are preserved
    # without contacting any live issuer during rehearsal/render.
    events = [{'name': event['name'], 'country': event.get('country', ''),
               'impact': event.get('impact', ''),
               'forecast': metric(event, 'consensus'),
               'previous': metric(event, 'prior'),
               'date': datetime.fromisoformat(event['athens_at']).date().isoformat(),
               'athens_at': event['athens_at']} for event in watch_events]
    existing_rows = payload.get('forward_rows') or []
    fwd_rows, fwd_sources = daily_extras.canonical_forward_rows(issue, events, existing_rows)
    if fwd_rows:
        edition['forward_rows'] = fwd_rows
        publishers = _source_publishers(payload.get('forward_source', ''))
        for source in fwd_sources:
            if source['publisher'] not in publishers:
                publishers.append(source['publisher'])
        if publishers:
            edition['forward_source'] = 'Πηγές: ' + ' · '.join(publishers) + '.'
    coverage = checked.get('coverage') or {}
    sourced = all(coverage.get(slot, {}).get('status') in ('reviewed', 'market_closed')
                  for slot in ('watch.US', 'watch.EU'))
    if fwd_rows or calendar_rows:
        edition['calendar_status'] = 'events'
    elif sourced:
        edition['calendar_status'] = 'empty_verified'
    else:
        edition['calendar_status'] = 'unavailable'
    # The issuer "previous" packet only replaces econ rows when the payload has
    # no verified econ evidence of its own (daily_extras econ.json).
    if rows and not payload.get('econ_head'):
        edition['econ'] = rows
        edition['econ_source'] = ' · '.join(sources)
    return edition


def run(payload_file: Path, market_file: Path, calendar_file: Path, out: Path, *,
        as_of: datetime | None = None, extra_notes: dict | None = None, progress=None) -> Path:
    frozen = payload_file.read_bytes()
    payload = json.loads(frozen)
    issue = date.fromisoformat(payload['issue_date'])
    if as_of is not None:
        # Review-only clock: never later than the morning watch window end, so
        # late reviews validate the packet as it stood before the first watch
        # release. The sealed receipt still records the real verified_at.
        ceiling = datetime.combine(issue, time(11, 59, 59), calendar.ATHENS)
        as_of = min(as_of, ceiling)
        if as_of.astimezone(calendar.ATHENS).date() != issue:
            as_of = ceiling
    evidence = json.loads(market_file.read_bytes())
    if evidence.get('venue_dated') is True:
        # Venue-dated evidence carries each row's own completed session. Check it
        # against the same per-venue calendars used by the data layer (an
        # exchange holiday such as Eurex 24/12 differs from the benchmark
        # calendar), not against one regional plan or common_session fallback.
        at_raw = evidence.get('collected_at')
        at = (datetime.fromisoformat(at_raw).astimezone(calendar.ATHENS)
              if at_raw else datetime.combine(issue, time(8, 40), calendar.ATHENS))
        venues = {'^GSPC': 'NYSE', '^IXIC': 'NASDAQ', '^STOXX50E': 'EUREX',
                  '^GDAXI': 'XETR', '^FCHI': 'XPAR', '^FTSE': 'LSE'}
        expected = {}
        for symbol, calendar_name in venues.items():
            found = market_data.completed(calendar_name, at)
            if len(found) != 2:
                raise ValueError(f'{symbol}: independent venue calendar lacks two completed sessions')
            expected[symbol] = found
        session = expected['^GSPC'][-1]
        for symbol, found in expected.items():
            row = evidence['session'].get(symbol)
            if not isinstance(row, dict) or row.get('date') != found[-1] or row.get('prev_date') != found[-2]:
                raise ValueError(f'{symbol}: market evidence disagrees with independent calendar (venue-dated)')
    else:
        session = common_session(issue)
    if out.name != issue.isoformat() or payload['report_date'] != session:
        raise ValueError('attempt issue/covered session mismatch')
    if hashlib.sha256(frozen).hexdigest() != evidence.get('payload_sha256'):
        raise ValueError('market evidence does not match the frozen payload hash')
    validate_market_data(payload, evidence)
    checked = calendar.load_evidence(issue, calendar_file, as_of=as_of)
    edition = with_calendar(payload, checked)
    out = out.resolve()
    if out.is_relative_to((editor.ROOT / 'outputs').resolve()):
        raise ValueError('rehearse outside the canonical outputs tree')
    out.mkdir(parents=True, exist_ok=False)
    save(out / payload_file.name, edition)
    save(out / 'market.json', evidence | {'issue': issue.isoformat(), 'session': session})
    save(out / 'calendar.json', checked | {'issue': issue.isoformat(), 'session': session})
    news_src = payload_file.parent / 'news.json'
    packet = json.loads(news_src.read_bytes()) if news_src.exists() else {'items': [], 'feeds': []}
    save(out / 'news.json', packet | {'issue': issue.isoformat(), 'session': session})
    editor_err = io.StringIO()
    with contextlib.redirect_stderr(editor_err):
        args = ['--issue', issue.isoformat(), '--attempt-dir', str(out)]
        status = editor.main(args) if progress is None else editor.main(args, progress=progress)
    if status:
        raise ValueError('editor or rendered PDF failed: ' + editor_err.getvalue().strip()[-240:])
    review = out / 'editor-review'
    if progress is not None:
        progress.enter('editorial_replay')
    editor.check_release_editorial((review / 'editor-response.txt').read_text(encoding='utf-8'),
                                   edition, json.loads((review / payload_file.name).read_bytes()),
                                   news=editor.news_refs(packet), packet=packet)
    notes = dict(extra_notes or {})
    if as_of is not None:
        notes['review_late'] = True
    if progress is not None:
        progress.enter('rehearsal_seal')
    return dispatch.record_release(out, issue.isoformat(), session, datetime.now(calendar.ATHENS),
                                   live=False, notes=notes or None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('payload', 'market', 'calendar', 'out'):
        parser.add_argument(f'--{option}', type=Path, required=True)
    parser.add_argument('--as-of-now', action='store_true',
                        help='review-only: validate calendar checks against the current time '
                             'instead of the 08:40 edition cutoff (never used by the cron)')
    opts = parser.parse_args()
    try:
        review_at = datetime.now(calendar.ATHENS) if opts.as_of_now else None
        print(run(opts.payload, opts.market, opts.calendar, opts.out, as_of=review_at))
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f'REHEARSAL HELD: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
