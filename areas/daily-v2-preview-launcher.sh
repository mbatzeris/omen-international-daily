#!/bin/sh
set -eu
umask 077
cd /home/hermes/projects/omen-international-v2
exec /home/hermes/projects/international-markets-release-review/.venv-daily/bin/python -B areas/daily_v2_preview_wrapper.py
