#!/bin/sh
# Standalone no-send v2 calendar prefetch launcher (parent schedules 07:35/08:15 Athens).
set -eu
umask 077
cd /home/hermes/projects/omen-international-v2
exec /home/hermes/projects/international-markets-release-review/.venv-daily/bin/python -B areas/daily_v2_calendar_prefetch.py --json
