#!/bin/sh
set -eu
umask 077
cd /home/hermes/projects/omen-international-v2
PY=/home/hermes/projects/international-markets-release-review/.venv-daily/bin/python
if "$PY" -B -c 'import sys; sys.path.insert(0, "areas"); import daily_v2_shadow as shadow; raise SystemExit(0 if shadow.completed_status(".") else 1)' >/dev/null 2>&1; then
  printf '%s\n' '{"status":"skipped","reason":"shadow_completed_10_days","no_sends":true}'
  exit 0
fi
exec "$PY" -B areas/daily_v2_early_prices.py "$@"
