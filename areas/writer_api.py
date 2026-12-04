"""Writer transport over the OpenCode Go inference API (no nested CLI).

The nested `hermes` CLI can lose the gateway mid-turn and return an unknown
outcome; this path talks to the documented OpenAI-compatible inference endpoint
directly, streams nothing, and writes the answer atomically.

Usage: writer_api.py --date YYYY-MM-DD [--outdir DIR] [--prompt FILE]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = 'https://opencode.ai/inference/go/openai/v1/chat/completions'
MODEL = 'deepseek-v4.1-flash'
SESSION = 'omen-institutional-markets'


def api_key() -> str:
    env = Path(os.path.expanduser('~/.hermes/.env'))
    for line in env.read_text(encoding='utf-8').splitlines():
        if line.startswith('OPENCODE_GO_API_KEY='):
            return line.split('=', 1)[1].strip().strip('"').strip("'")
    raise SystemExit('OPENCODE_GO_API_KEY missing from ~/.hermes/.env')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--date', required=True)
    ap.add_argument('--outdir', type=Path)
    ap.add_argument('--prompt', type=Path)
    ap.add_argument('--max-tokens', type=int, default=120000)
    args = ap.parse_args(argv)
    outdir = args.outdir or ROOT/'outputs'/args.date
    prompt_path = args.prompt or outdir/'writer-prompt-v1.txt'
    prompt = prompt_path.read_text(encoding='utf-8')

    payload = {
        'model': MODEL,
        'messages': [{'role': 'user', 'content': prompt}],
        'temperature': 0.3,
        'max_tokens': args.max_tokens,
        'reasoning_effort': 'max',
    }
    headers = {
        'Authorization': f'Bearer {api_key()}',
        'Content-Type': 'application/json',
        'x-opencode-session': SESSION,
        'User-Agent': 'Hermes-Agent',
    }
    started = time.time()
    last = None
    for attempt in range(3):
        try:
            response = requests.post(ENDPOINT, headers=headers, json=payload, timeout=1800)
            response.raise_for_status()
            data = response.json()
            break
        except Exception as exc:  # noqa: BLE001 - retried then surfaced
            last = exc
            time.sleep(5 * (attempt + 1))
    else:
        print(f'writer API failed: {last}', file=sys.stderr)
        return 1

    choice = data['choices'][0]
    if choice.get('finish_reason') not in ('stop', 'length'):
        print(f'unexpected finish_reason {choice.get("finish_reason")}', file=sys.stderr)
        return 1
    if choice['finish_reason'] == 'length':
        print('output truncated by max_tokens', file=sys.stderr)
        return 1
    text = (choice['message'].get('content') or '').strip()
    if not text.startswith('# Omen Finance') or 'DXA Capital' in text:
        print('answer failed the issuer preflight; held for review', file=sys.stderr)
        (outdir/'report-rejected.md').write_text(text, encoding='utf-8')
        return 1

    draft = outdir/'report-draft.md'
    scratch = draft.with_name(draft.name + '.building')
    scratch.write_text(text + '\n', encoding='utf-8')
    scratch.replace(draft)
    usage = {'response_id': data.get('id'), 'model': data.get('model'),
             'finish_reason': choice['finish_reason'],
             'usage': data.get('usage'), 'elapsed_s': round(time.time() - started, 1),
             'endpoint': ENDPOINT, 'reasoning_effort': 'max'}
    (outdir/'writer-usage.json').write_text(json.dumps(usage, indent=2), encoding='utf-8')
    print(json.dumps(usage))
    print(draft)
    return 0


if __name__ == '__main__':
    sys.exit(main())
