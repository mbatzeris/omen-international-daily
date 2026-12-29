"""Deterministic overnight move selection (A3).

Pure-stdlib helpers shared by the market-payload builder and the editorial
writer.  Selection happens from the frozen, measured rows before Sol writes:
Asia |move| >= 1%, ES/YM >= 0.5%, NQ >= 0.6%.  Missing, non-numeric or stale
observations are never turned into a quiet-session conclusion.
"""
from __future__ import annotations

import math
import re
from unicodedata import combining, normalize

THRESHOLDS = {
    'fut-es': 0.5,
    'fut-nq': 0.6,
    'fut-ym': 0.5,
    'asia-nikkei': 1.0,
    'asia-kospi': 1.0,
    'asia-hsi': 1.0,
}
CODES = ('fut-es', 'fut-nq', 'fut-ym', 'asia-nikkei', 'asia-kospi', 'asia-hsi')
ASIA_LABELS = {'Nikkei 225': 'asia-nikkei', 'Kospi': 'asia-kospi', 'Hang Seng': 'asia-hsi'}
MAX_AGE = 180  # minutes; older rows are not current overnight observations
PERCENT_CELL = re.compile(r'([+\u2212-])([0-9]+,[0-9]{2})%')

# Wording that claims there was nothing notable to report.  Kept as a folded
# pattern so every gate/renderer rejects both the retired phrase and variants.
_NIGHT_ADJ = (r'(?:σημαντικ\w*|αξιοσημειωτ\w*|ιδιαιτερ\w*|ουσιωδ\w*|μεγαλ\w*|'
              r'αισθητ\w*|σοβαρ\w*|αμελητ\w*|μικρ\w*|ηπι\w*|ησυχ\w*|ηρεμ\w*)')
NIGHT_ABSENCE = re.compile(
    r'(?:\bχωρισ\s+(?:(?:καμια|κανενα|καποια|τις|τη|τα|την|τον)\s+)*'
    + rf'(?:{_NIGHT_ADJ}\s+)*'
    r'(?:(?:νυχτεριν\w*|μεταμεσημβριν\w*|πρωιν\w*)\s+)?'
    r'(?:κινησ|μεταβολ|διακυμανσ)\w*\b'
    r'|\b(?:δεν\s+)?(?:υπηρξαν|υπαρχουν|σημειωθηκαν|καταγραφηκαν|εγιναν|υπαρχει|σημειωθηκε|καταγραφηκε)\s+'
    + rf'(?:(?:καμια|καποια|{_NIGHT_ADJ})\s+)*'
    r'(?:(?:νυχτεριν\w*|μεταμεσημβριν\w*)\s+)?'
    r'(?:κινησ|μεταβολ|διακυμανσ)\w*\b'
    r'|\bκαμια\s+(?:(?:σημαντικ\w*|αξιοσημειωτ\w*|ουσιωδ\w*|αισθητ\w*)\s+)?'
    r'(?:(?:νυχτεριν\w*|μεταμεσημβριν\w*)\s+)?'
    r'(?:κινησ|μεταβολ|διακυμανσ)\w*\b'
    r'|\bno\s+(?:significant\s+|notable\s+)?(?:overnight\s+)?'
    r'(?:moves?|movements?|changes?)\b)')
QUIET_CLAIM = re.compile(
    r'\b(?:ηρεμ\w*|ησυχ\w*|νεκρ\w*|σταθερ\w*\s+(?:νυχτα|αγορα)|'
    r'quiet|calm|unchanged)\b')


def fold(text: str) -> str:
    text = str(text).lower().replace('ς', 'σ')
    return ''.join(ch for ch in normalize('NFD', text) if not combining(ch))


def night_absence_phrase(text: str) -> bool:
    return bool(NIGHT_ABSENCE.search(fold(text)))


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _percent_cell(cell) -> float | None:
    match = PERCENT_CELL.fullmatch(str(cell or '').strip())
    if not match:
        return None
    value = float(match.group(2).replace(',', '.'))
    return -value if match.group(1) in '\u2212-' else value


def _number_cell(cell) -> float | None:
    text = str(cell or '').strip()
    if not text or text in ('—', '–', '-'):
        return None
    cleaned = text.replace('.', '').replace(',', '.')
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _fresh(row: dict) -> bool:
    # A closed Asian session's final close is a real measured value for the
    # issue day even when a late replay collects hours later; only live quotes
    # have a quote-age freshness limit.
    if row.get('status') == 'closed' and str(row.get('code') or '').startswith('asia-'):
        return True
    age = row.get('age_min', 0)
    try:
        return abs(float(age or 0)) <= MAX_AGE
    except (TypeError, ValueError):
        return False


def _rows_from_payload(payload: dict) -> list[dict]:
    """Normalize real measured overnight rows, including closed Asia closes.

    New payloads carry Asia closes in ``overnight``.  Legacy frozen payloads
    kept them only in ``index_rows``; that deterministic fallback lets tests
    and replays read the same measured facts without inventing a time.
    """
    rows: dict[str, dict] = {}
    raw = payload.get('overnight')
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            code = str(item.get('code') or '')
            if code not in THRESHOLDS:
                continue
            pct = _number(item.get('pct'))
            if pct is None or not _fresh(item):
                continue
            row = {
                'code': code,
                'label': str(item.get('label') or ''),
                'pct': pct,
                'time': item.get('time'),
                'status': item.get('status') if item.get('status') in ('live', 'closed') else 'live',
                'age_min': item.get('age_min', 0),
            }
            if item.get('value') is not None:
                value = _number(item.get('value'))
                if value is not None:
                    row['value'] = value
            if item.get('prev') is not None:
                prev = _number(item.get('prev'))
                if prev is not None:
                    row['prev'] = prev
            rows[code] = row
    for row in payload.get('index_rows') or []:
        if not isinstance(row, (list, tuple)) or len(row) < 3 or not row[1]:
            continue
        name = re.sub(r'\s*\([0-9]{2}/[0-9]{2}\)\s*$', '', str(row[0])).strip()
        code = ASIA_LABELS.get(name)
        if not code or code in rows:
            continue
        pct = _percent_cell(row[2])
        if pct is None:
            continue
        entry = {
            'code': code,
            'label': name,
            'pct': pct,
            'time': None,
            'status': 'closed',
            'age_min': 0,
            'from_index_rows': True,
        }
        value = _number_cell(row[1])
        if value is not None:
            entry['value'] = value
        rows[code] = entry
    return [rows[code] for code in CODES if code in rows]


def select(payload: dict) -> dict:
    """Return the deterministic observed/required overnight selection."""
    observed = _rows_from_payload(payload or {})
    required = [dict(row, threshold=THRESHOLDS[row['code']]) for row in observed
                if abs(row['pct']) >= THRESHOLDS[row['code']]]
    required.sort(key=lambda row: (-abs(row['pct']), CODES.index(row['code'])))
    missing = [code for code in CODES if code not in {row['code'] for row in observed}]
    return {
        'observed': observed,
        'required': required,
        'missing': missing,
        'thresholds': dict(THRESHOLDS),
    }
