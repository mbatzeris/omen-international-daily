"""yfinance-based data handler for the Institutional Market Report.

Everything the daily calculations need comes through here:

* ``MarketData.observations(report_date)`` returns the same payload the PDF and
  evidence stages already consume (report close, prior session, prior Friday,
  year-end baseline, daily/WTD/YTD, week series, raw bars).
* ``MarketData.volume_profile(venue, report_date)`` computes consolidated
  volume for the session plus a 20-session average from the composite index
  series, which reproduces the exchange tallies.
* ``FredClient`` fetches official FRED series with an on-disk cache and honest
  unavailability (never an invented print).

The handler fails closed: a product without a bar dated exactly on the Report
Date is reported as an error and blocks publication.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import sys
import time
from pathlib import Path

import pandas as pd
import yfinance as yf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import edition as E  # noqa: E402
import products as P  # noqa: E402

ROOT = HERE.parent
CACHE = ROOT/'work'/'cache'
FRED_CACHE = CACHE/'fred'
UA = {'User-Agent': 'Mozilla/5.0 (compatible; market-report-research/3.0)'}


def _source_url(symbol: str) -> str:
    return 'https://finance.yahoo.com/quote/' + symbol.replace('^', '%5E')


def _clean(value):
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else round(f, 6)


class MarketData:
    """Batch price/volume access with an optional on-disk bar cache."""

    def __init__(self, cache: Path | None = None, ttl_hours: int = 6, loader=None):
        self.cache = Path(cache) if cache else CACHE/'bars.json'
        self.ttl = dt.timedelta(hours=ttl_hours)
        self.loader = loader or self._download

    # -- fetching ---------------------------------------------------------
    def _download(self, symbols: list[str], start: dt.date, end: dt.date) -> dict[str, pd.DataFrame]:
        frame = yf.download(
            tickers=list(symbols), start=start.isoformat(), end=(end + dt.timedelta(days=1)).isoformat(),
            progress=False, auto_adjust=False, group_by='ticker', threads=True, actions=False)
        out: dict[str, pd.DataFrame] = {}
        if frame is None or frame.empty:
            return out
        for symbol in symbols:
            try:
                sub = frame[symbol] if isinstance(frame.columns, pd.MultiIndex) else frame
            except KeyError:
                continue
            if sub is None or sub.empty:
                continue
            out[symbol] = sub.dropna(how='all')
        return out

    def history(self, symbols: list[str], start: dt.date, end: dt.date, use_cache: bool = True) -> dict[str, pd.DataFrame]:
        key = f'{start.isoformat()}..{end.isoformat()}'
        cached = {}
        if use_cache and self.cache.exists():
            try:
                blob = json.loads(self.cache.read_text(encoding='utf-8'))
                if (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(blob['fetched_utc'])) < self.ttl:
                    if blob.get('key') == key:
                        cached = {s: pd.DataFrame(v) for s, v in blob['frames'].items()}
            except (ValueError, KeyError):
                cached = {}

        missing = [s for s in symbols if s not in cached]
        frames = dict(cached)
        if missing:
            fetched = self.loader(missing, start, end)
            frames.update(fetched)
            try:
                self.cache.parent.mkdir(parents=True, exist_ok=True)
                records = {}
                for symbol, df in frames.items():
                    copy = df.copy()
                    copy.index = pd.to_datetime(copy.index)
                    copy.index.name = 'Date'
                    records[symbol] = copy.reset_index().assign(
                        Date=lambda d: d['Date'].astype(str)).to_dict('list')
                self.cache.write_text(json.dumps({
                    'fetched_utc': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                    'key': key,
                    'frames': records,
                }), encoding='utf-8')
            except (TypeError, ValueError, KeyError):
                pass
        return frames

    # -- per-symbol maths -------------------------------------------------
    @staticmethod
    def _bars(frame: pd.DataFrame) -> dict[str, dict]:
        bars: dict[str, dict] = {}
        for stamp, row in frame.iterrows():
            day = pd.Timestamp(stamp).date().isoformat()
            close = _clean(row.get('Close'))
            if close is None:
                continue
            adj = _clean(row.get('Adj Close'))
            bars[day] = {'close': close, 'adj': adj if adj is not None else close,
                         'volume': int(row['Volume']) if 'Volume' in row and pd.notna(row.get('Volume')) else None}
        return bars

    @staticmethod
    def _on_or_before(bars: dict, day: dt.date):
        eligible = [d for d in bars if d <= day.isoformat()]
        if not eligible:
            return None, None
        key = max(eligible)
        return key, bars[key]

    def build_symbol(self, symbol: str, report: dt.date, frame: pd.DataFrame) -> dict:
        product = P.PRODUCTS[symbol]
        bars = self._bars(frame)
        close_day, close_row = self._on_or_before(bars, report)
        if close_day != report.isoformat():
            raise RuntimeError(f'{symbol}: no bar dated {report}; latest is {close_day}')

        prior_day, prior_row = self._on_or_before(bars, E.prior_session(report))
        friday_day, friday_row = self._on_or_before(bars, E.prior_friday(report))
        base_day, base_row = self._on_or_before(bars, E.year_end_baseline(report, symbol))

        close = close_row['adj']
        prior = prior_row['adj'] if prior_row else None
        friday = friday_row['adj'] if friday_row else None
        baseline = base_row['adj'] if base_row else None

        week = []
        for session in E.week_sessions(report):
            day_key, row = self._on_or_before(bars, session)
            if day_key == session.isoformat() and row:
                week.append({'date': session.isoformat(), 'close': row['adj']})

        return {
            'symbol': symbol,
            'name': product.name,
            'currency': product.currency,
            'exchange_timezone': 'Europe/London' if product.baseline == 'xetra' else 'America/New_York',
            'source': _source_url(symbol),
            'report': {'bar_date': close_day, 'close': close},
            'prior_session': {'bar_date': prior_day, 'close': prior},
            'prior_friday': {'bar_date': friday_day, 'close': friday},
            'baseline': {'bar_date': base_day, 'close': baseline},
            'daily_pct': round((close / prior - 1) * 100, 2) if prior else None,
            'wtd_pct': round((close / friday - 1) * 100, 2) if friday else None,
            'ytd_pct': round((close / baseline - 1) * 100, 2) if baseline else None,
            'week_series': week,
            'bars': {d: v for d, v in bars.items() if d >= f'{report.year - 1}-12-01'},
        }

    # -- volume -----------------------------------------------------------
    def volume_profile(self, venue: str, report: dt.date, sessions: int = 20, min_sessions: int = 15) -> dict:
        proxy = P.VOLUME_PROXIES[venue]
        start = report - dt.timedelta(days=sessions * 2 + 20)
        frames = self.history([proxy], start, report)
        if proxy not in frames:
            return {'available': False, 'reason': f'{proxy}: no data returned'}
        bars = self._bars(frames[proxy])
        if report.isoformat() not in bars:
            return {'available': False, 'reason': f'{proxy}: no bar on {report}'}
        window = sorted(d for d in bars if d <= report.isoformat())[-sessions:]
        volumes = [bars[d]['volume'] for d in window if bars[d].get('volume')]
        if len(volumes) < min_sessions:
            return {'available': False, 'reason': f'{proxy}: only {len(volumes)} sessions with volume'}
        latest = bars[report.isoformat()]['volume']
        average = sum(volumes) / len(volumes)
        return {'available': True, 'venue': venue, 'proxy': proxy, 'date': report.isoformat(),
                'volume': latest, 'sessions': len(volumes), 'average_20d': round(average),
                'vs_average_pct': round((latest / average - 1) * 100, 1),
                'first_session': window[0], 'last_session': window[-1]}

    # -- payload ----------------------------------------------------------
    def observations(self, report: dt.date, start: dt.date | None = None) -> dict:
        symbols = P.REQUIRED
        start = start or dt.date(report.year - 1, 12, 1)
        frames = self.history(symbols, start, report)
        observations, errors = {}, {}
        for symbol in symbols:
            try:
                if symbol not in frames:
                    raise RuntimeError(f'{symbol}: no data returned')
                observations[symbol] = self.build_symbol(symbol, report, frames[symbol])
            except Exception as exc:  # noqa: BLE001 - reported per symbol
                errors[symbol] = str(exc)

        volumes = {}
        for venue in P.VOLUME_PROXIES:
            try:
                volumes[venue] = self.volume_profile(venue, report)
            except Exception as exc:  # noqa: BLE001
                volumes[venue] = {'available': False, 'reason': str(exc)}

        payload = {
            'report_date': report.isoformat(),
            'retrieved_utc': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
            'provider': f'yfinance {yf.__version__}',
            'derived': {
                'prior_session': E.prior_session(report).isoformat(),
                'prior_friday': E.prior_friday(report).isoformat(),
                'prior_month': E.prior_month(report).isoformat(),
                'week_sessions': [d.isoformat() for d in E.week_sessions(report)],
            },
            'volumes': volumes,
            'errors': errors,
        }
        for group in P.GROUPS:
            payload[group] = {s: observations[s] for s in P.symbols(group) if s in observations}
        return payload


class FredClient:
    """Official FRED series with disk cache, backoff and honest unavailability."""

    BASE = 'https://fred.stlouisfed.org/graph/fredgraph.csv'

    def __init__(self, cache: Path | None = None, timeout: int = 45, attempts: int = 3):
        self.cache = Path(cache) if cache else FRED_CACHE
        self.timeout = timeout
        self.attempts = attempts

    def _cached(self, series: str) -> dict[str, float] | None:
        path = self.cache/f'{series}.csv'
        if not path.exists():
            return None
        rows = {}
        for line in path.read_text(encoding='utf-8').splitlines()[1:]:
            parts = line.split(',')
            if len(parts) == 2 and parts[1] not in ('', '.'):
                rows[parts[0]] = float(parts[1])
        return rows or None

    def series(self, series: str, refresh: bool = False) -> tuple[dict[str, float] | None, str | None]:
        """Returns (observations, error). Observations map ISO date -> value."""
        if not refresh:
            cached = self._cached(series)
            if cached:
                return cached, None
        import requests
        last = None
        for attempt in range(self.attempts):
            try:
                response = requests.get(self.BASE, params={'id': series},
                                        headers={**UA, 'Accept': 'text/csv'}, timeout=self.timeout)
                response.raise_for_status()
                body = response.text.strip().splitlines()
                rows = {}
                for line in body[1:]:
                    parts = line.split(',')
                    if len(parts) == 2 and parts[1] not in ('', '.'):
                        rows[parts[0]] = float(parts[1])
                if not rows:
                    raise ValueError('empty series body')
                self.cache.mkdir(parents=True, exist_ok=True)
                (self.cache/f'{series}.csv').write_text('\n'.join(body) + '\n', encoding='utf-8')
                return rows, None
            except Exception as exc:  # noqa: BLE001 - retried, then reported
                last = exc
                if attempt + 1 < self.attempts:
                    time.sleep(4 * (attempt + 1))
        return None, f'{type(last).__name__}: {last}'

    def latest(self, series: str, on_or_before: dt.date | None = None, refresh: bool = False) -> dict:
        rows, error = self.series(series, refresh=refresh)
        if not rows:
            return {'available': False, 'reason': error, 'series': series}
        eligible = [d for d in rows if on_or_before is None or d <= on_or_before.isoformat()]
        if not eligible:
            return {'available': False, 'reason': f'no observation on or before {on_or_before}', 'series': series}
        day = max(eligible)
        return {'available': True, 'series': series, 'label': P.FRED_SERIES.get(series, series),
                'date': day, 'value': rows[day],
                'source': f'https://fred.stlouisfed.org/series/{series}'}


def build_payload(report: dt.date) -> dict:
    return MarketData().observations(report)


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='Print observations for a Report Date')
    ap.add_argument('--date', required=True)
    args = ap.parse_args()
    payload = build_payload(E.parse_report_date(args.date))
    print(json.dumps({k: v for k, v in payload.items() if k != 'indices'}, indent=1)[:1200])
    print('errors:', payload['errors'])
