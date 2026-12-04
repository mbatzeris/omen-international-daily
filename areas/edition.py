"""Edition date logic for the Omen Institutional Market Report.

One Report Date drives every derived date: prior session, week-to-date base,
prior-month curve date and the year-end baselines used for YTD.  Nothing in the
pipeline may hardcode an edition date.
"""
from __future__ import annotations

import datetime as dt


class EditionError(ValueError):
    """The requested Report Date cannot describe a completed trading session."""


def parse_report_date(value: str, today: dt.date | None = None) -> dt.date:
    try:
        day = dt.date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise EditionError(f'invalid Report Date {value!r}; expected YYYY-MM-DD') from exc
    today = today or dt.datetime.now(dt.timezone.utc).date()
    if day > today:
        raise EditionError(f'Report Date {day} is in the future')
    if day.weekday() > 4:
        raise EditionError(f'Report Date {day} is a weekend; a completed weekday session is required')
    return day


def prior_session(day: dt.date) -> dt.date:
    """Previous weekday (holidays are proven later by the actual bars)."""
    probe = day - dt.timedelta(days=1)
    while probe.weekday() > 4:
        probe -= dt.timedelta(days=1)
    return probe


def prior_friday(day: dt.date) -> dt.date:
    """Week-to-date base: the Friday before the report week."""
    offset = (day.weekday() + 3) % 7 or 7
    return day - dt.timedelta(days=offset)


def prior_month(day: dt.date, days: int = 30) -> dt.date:
    """Curve comparison date, 25-35 days earlier, on a weekday."""
    probe = day - dt.timedelta(days=days)
    while probe.weekday() > 4:
        probe -= dt.timedelta(days=1)
    return probe


def year_end_baseline(day: dt.date, symbol: str) -> dt.date:
    """Last trading close of the previous year; Xetra names settle on 12-30."""
    year = day.year - 1
    return dt.date(year, 12, 30) if symbol.endswith('.DE') else dt.date(year, 12, 31)


def week_sessions(day: dt.date) -> list[dt.date]:
    """Trading weekdays from the Monday of the report week up to the Report Date."""
    monday = day - dt.timedelta(days=day.weekday())
    return [monday + dt.timedelta(days=i) for i in range(day.weekday() + 1)]
