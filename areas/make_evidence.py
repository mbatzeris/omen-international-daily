"""Assemble the research-evidence packet from collected, verified observations.

Usage: make_evidence.py --date YYYY-MM-DD [--outdir DIR] [--econ FILE]

Reads <outdir>/market-observations.json and <outdir>/rates-observations.json,
optionally a verified economic-calendar JSON file, and writes
<outdir>/research-evidence.json with status verified_close.  Every number that
appears in the report tables is carried here; a missing block refuses the run.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edition as E  # noqa: E402

REQUIRED_BLOCKS = ('indices', 'extra_indices', 'commodities', 'fx', 'us_sectors', 'eu_sectors')


def line_numbers(title: str, block: dict) -> list[str]:
    first = next(iter(block.values()))
    lines = [f'{title} (close {first["report"]["bar_date"]}):']
    for symbol, row in block.items():
        lines.append(
            f'  {row["name"]}: close {row["report"]["close"]} {row["currency"]}; '
            f'daily {row["daily_pct"]}%; WTD {row["wtd_pct"]}%; YTD {row["ytd_pct"]}% '
            f'(baseline {row["baseline"]["bar_date"]} {row["baseline"]["close"]})')
    return lines


def week_series_lines(title: str, block: dict) -> list[str]:
    """Daily closes for every session of the report week, for the chart-data sections."""
    lines = []
    for symbol, row in block.items():
        series = row.get('week_series') or []
        if not series:
            continue
        pairs = '; '.join(f'{point["date"]} {point["close"]}' for point in series)
        lines.append(f'  {row["name"]} ({symbol}) week-to-date daily closes: {pairs}')
    if lines:
        lines.insert(0, f'DAILY CLOSES FOR THE REPORT WEEK ({title}):')
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--date', required=True)
    ap.add_argument('--outdir', type=Path)
    ap.add_argument('--econ', type=Path, help='verified economic-calendar JSON')
    ap.add_argument('--news', type=Path, help='dated, quoted news evidence JSON')
    ap.add_argument('--internals', type=Path, help='verified breadth/volume/credit JSON')
    args = ap.parse_args(argv)
    report = E.parse_report_date(args.date)
    outdir = args.outdir or Path('/home/hermes/projects/international-markets-daily/outputs') / report.isoformat()

    market = json.loads((outdir / 'market-observations.json').read_text(encoding='utf-8'))
    rates = json.loads((outdir / 'rates-observations.json').read_text(encoding='utf-8'))
    for block in REQUIRED_BLOCKS:
        if not market.get(block):
            print(f'REFUSED: market block {block} is empty', file=sys.stderr)
            return 1
    if market.get('errors'):
        print(f'REFUSED: collection errors {sorted(market["errors"])}', file=sys.stderr)
        return 1

    notes = [f'REPORT DATE {report} ({report.strftime("%A")}); completed close, no intraday quotes in tables.']
    for block in REQUIRED_BLOCKS:
        notes.extend(line_numbers(block.replace('_', ' ').title(), market[block]))
    for block in ('indices', 'extra_indices'):
        notes.extend(week_series_lines(block.replace('_', ' ').title(), market[block]))
    if market.get('eu_sectors'):
        notes.append('EU SECTOR BASIS: the ten European sector rows are iShares STOXX Europe 600 '
                     'sector UCITS ETF price-return proxies quoted on Xetra (.DE), not Euro STOXX '
                     'sector indices; the Source line must state the proxy basis explicitly.')
    notes.append(f'CURVE (Treasury daily par yields): report {rates["curve"]["report"]["date"]} '
                 f'3M {rates["curve"]["report"]["values"]["3M"]} / 2Y {rates["curve"]["report"]["values"]["2Y"]} / '
                 f'5Y {rates["curve"]["report"]["values"]["5Y"]} / 10Y {rates["curve"]["report"]["values"]["10Y"]} / '
                 f'30Y {rates["curve"]["report"]["values"]["30Y"]}; prior {rates["curve"]["prior_month"]["date"]} '
                 f'3M {rates["curve"]["prior_month"]["values"]["3M"]} / 2Y {rates["curve"]["prior_month"]["values"]["2Y"]} / '
                 f'5Y {rates["curve"]["prior_month"]["values"]["5Y"]} / 10Y {rates["curve"]["prior_month"]["values"]["10Y"]} / '
                 f'30Y {rates["curve"]["prior_month"]["values"]["30Y"]}.')
    notes.append(f'10Y-2Y spread: {rates["spread_10y_2y_bp"]["report"]} bp on {report}, '
                 f'{rates["spread_10y_2y_bp"]["prior_month"]} bp on {rates["curve"]["prior_month"]["date"]}.')
    credit = rates.get('credit') or {}
    credit_idx = len(notes)
    if credit.get('available'):
        notes.append(f'Credit: {credit["label"]} spread {credit["value"]} on {credit["date"]} ({credit["source"]}).')
    else:
        notes.append('CREDIT SPREADS UNAVAILABLE: ' + str(credit.get('reason'))
                     + '. Do not state IG/HY spread levels; if credit is discussed, use only the '
                       'verified direction of LQD/HYG ETF closes and label it as ETF basis, not a spread.')

    if args.econ:
        econ = json.loads(args.econ.read_text(encoding='utf-8'))
        rows = econ.get('rows') or []
        if not rows:
            print('REFUSED: economic file has no rows', file=sys.stderr)
            return 1
        notes.append(f'ECONOMIC RELEASES on {report} (each with an official or dated source URL in the file):')
        for row in rows:
            notes.append(f'  {row["event"]} | period {row["period"]} | previous {row["previous"]} | '
                         f'consensus {row["consensus"]} | actual {row["actual"]} | {row["unit"]} | {row["source"]}')
        econ_sources = econ.get('sources') or []
    else:
        notes.append(f'ECONOMIC CALENDAR: no verified release rows were supplied for {report}; '
                     'the edition must state that no major verified release was available and must not invent consensus.')
        econ_sources = []

    if args.news:
        news = json.loads(args.news.read_text(encoding='utf-8'))
        entries = news.get('entries') or []
        if len(entries) < 4:
            print('REFUSED: fewer than four dated news entries', file=sys.stderr)
            return 1
        notes.append(f'NEWS EVIDENCE (dated, quoted; use only these facts for insight cards):')
        for entry in entries:
            notes.append(f'  [{entry["id"]}] {entry["source"]} · {entry["timestamp"]} · {entry["url"]}')
            notes.append(f'    {entry["claim"]}')
            notes.append(f'    QUOTE: {entry["quote"]}')

    internals_sources = []
    if args.internals:
        block = json.loads(args.internals.read_text(encoding='utf-8'))
        if block.get('report_date') != report.isoformat():
            print('REFUSED: internals file is not dated on the Report Date', file=sys.stderr)
            return 1
        venues = block.get('venues') or []
        if not venues:
            print('REFUSED: internals file carries no venue rows', file=sys.stderr)
            return 1
        notes.append(f'MARKET INTERNALS on {report} (venue tallies as published):')
        for venue in venues:
            ratio = (venue['advances'] / venue['declines']) if venue.get('declines') else None
            notes.append(
                f"  {venue['venue']}: issues {venue['issues']}; advances {venue['advances']}; "
                f"declines {venue['declines']}; unchanged {venue['unchanged']}; "
                f"A/D ratio {round(ratio, 2) if ratio else 'n/a'}; new highs {venue['new_highs']}; "
                f"new lows {venue['new_lows']}; total volume {venue['volume_total']} "
                f"(prior session {venue['volume_prior_session']} on {venue['prior_session']}, "
                f"week ago {venue['volume_week_ago']} on {venue['week_ago']}).")
        credit_block = block.get('credit') or {}
        if credit_block.get('ig') and credit_block.get('hy'):
            ig, hy = credit_block['ig'], credit_block['hy']
            notes[credit_idx] = (
                f"CREDIT SPREADS (ICE BofA option-adjusted, official series; latest published date "
                f"{ig['date']}, one session behind the Report Date): IG {ig['value']}% on {ig['date']} vs "
                f"{ig['prior_week']}% on {ig['prior_week_date']} and {ig['prior_month']}% on "
                f"{ig['prior_month_date']}; HY {hy['value']}% on {hy['date']} vs {hy['prior_week']}% on "
                f"{hy['prior_week_date']} and {hy['prior_month']}% on {hy['prior_month_date']}. "
                f"State the print date with the level; never describe these as the {report} close.")
        notes.append('VOLUME CAVEAT: only the prior-session and week-ago comparisons above are verified; '
                     'no 20-day average volume is supplied, so the edition must not assert a 20-day comparison.')
        internals_sources = block.get('sources') or []

    volumes = market.get('volumes') or {}
    measured = {v: p for v, p in volumes.items() if p.get('available')}
    if measured:
        notes.append(f'VOLUME (consolidated share volume, measured from the composite index series):')
        for venue, profile in measured.items():
            notes.append(f"  {venue}: {profile['volume']} on {profile['date']} vs 20-session average "
                         f"{profile['average_20d']} ({profile['vs_average_pct']:+}%), "
                         f"{profile['sessions']} sessions {profile['first_session']} to {profile['last_session']}.")
        if 'VOLUME CAVEAT' in ' '.join(notes):
            notes = [n for n in notes if not n.startswith('VOLUME CAVEAT')]
    else:
        notes.append('VOLUME: no 20-session average could be measured; state volume levels only against '
                     'the prior session and never assert a 20-day comparison.')

    sources = []
    for block in REQUIRED_BLOCKS:
        for row in market[block].values():
            sources.append({'url': row['source'], 'retrieved_utc': market['retrieved_utc']})
    for entry in rates['source']:
        sources.append({'url': entry['url'], 'retrieved_utc': entry['retrieved_utc']})
    sources.extend(econ_sources)
    if args.news:
        sources.extend({'url': e['url'], 'retrieved_utc': e['retrieved_utc']} for e in news['entries'])
    sources.extend(internals_sources)
    unique = {s['url']: s for s in sources if s['url'].startswith('https://')}

    packet = {
        'report_date': report.isoformat(),
        'status': 'verified_close',
        'research_notes': '\n'.join(notes),
        'sources': list(unique.values()),
        'derived': market.get('derived'),
    }
    path = outdir / 'research-evidence.json'
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=1), encoding='utf-8')
    print(path)
    print('sources:', len(unique), '| notes chars:', len(packet['research_notes']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
