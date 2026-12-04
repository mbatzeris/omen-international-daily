#!/usr/bin/env python3
"""Feed health for the news packet: last N issues, per-feed status and yield.

Reads every ``news.json`` under ``work/review-inputs`` (and ``outputs`` if a
packet lives there), newest issues first, and prints a markdown table. With
``--write`` it also replaces the ``<!-- news-health -->`` block inside
``review/2026-12-ANALYST-UPGRADE.md`` so the PR carries the evidence.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / 'review' / '2026-12-ANALYST-UPGRADE.md'
MARKER = '<!-- news-health -->'


def packets(limit: int) -> list[tuple[str, dict]]:
    found = []
    for base in (ROOT / 'work' / 'review-inputs', ROOT / 'outputs'):
        if not base.exists():
            continue
        for path in base.glob('*/news.json'):
            issue = path.parent.name
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', issue):
                continue
            try:
                packet = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if packet.get('items') is None:
                continue
            found.append((issue, packet))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return found[:limit]


def table(limit: int) -> str:
    data = packets(limit)
    if not data:
        return '_No news packets found._'
    feeds = defaultdict(lambda: {'issues': 0, 'ok': 0, 'parsed': 0, 'kept': 0, 'low': 0,
                                 'newest': '', 'oldest': ''})
    for _issue, packet in data:
        kept = defaultdict(int)
        stamps = defaultdict(list)
        for item in packet.get('items', []):
            kept[item['feed']] += 1
            stamps[item['feed']].append(item.get('athens', ''))
        for entry in packet.get('feeds', []):
            row = feeds[entry['name']]
            row['issues'] += 1
            row['ok'] += entry.get('status') == 'ok'
            row['parsed'] += int(entry.get('items') or 0)
            row['kept'] += kept[entry['name']]
            row['low'] += 1 if (entry.get('status') == 'ok' and kept[entry['name']] < 3) else 0
            if stamps[entry['name']]:
                row['newest'] = max(row['newest'], max(stamps[entry['name']]))
                row['oldest'] = min(row['oldest'] or '99', min(stamps[entry['name']]))
    lines = ['| Ροή | Εκδόσεις | ok | Parsed | Kept | <3 items | Νεότερο | Παλαιότερο |',
             '|---|---|---|---|---|---|---|---|']
    for name, row in sorted(feeds.items()):
        lines.append(f"| {name} | {row['issues']} | {row['ok']} | {row['parsed']} | {row['kept']} | "
                     f"{row['low']} | {row['newest'] or '—'} | {row['oldest'] or '—'} |")
    return '\n'.join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=10)
    ap.add_argument('--write', action='store_true')
    a = ap.parse_args(argv)
    body = table(a.limit)
    print(body)
    if a.write:
        REVIEW.parent.mkdir(parents=True, exist_ok=True)
        text = REVIEW.read_text(encoding='utf-8') if REVIEW.exists() else '# Analyst upgrade\n'
        block = f'{MARKER}\n{body}\n'
        if MARKER in text:
            text = re.sub(re.escape(MARKER) + r'.*?(?=\n## |\Z)', block, text, flags=re.S)
        else:
            text = text.rstrip() + '\n\n## Υγεία ροών ειδήσεων\n' + block + '\n'
        REVIEW.write_text(text, encoding='utf-8')
        print(f'wrote {REVIEW}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
