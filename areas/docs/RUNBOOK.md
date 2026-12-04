# Runbook — one edition, one command

## Prerequisites
- Project venv is not self-contained for PDF work: use
  `/home/hermes/projects/morning-briefing/.venv/bin/python` (reportlab, pymupdf).
- The market data layer needs the project venv: `python3 -m venv .venv &&
  .venv/bin/pip install yfinance pandas`. `run_edition.py` uses it for the
  collect stage automatically.
- Secrets stay in `~/.hermes/.env` (`LISTMONK_MCP_*` for delivery only).
- Never edit the frozen canonical tree at
  `/home/manolisb/Projects/Reports/international-markets-daily`.

## Build an edition
```bash
cd ~/projects/international-markets-daily
PY=/home/hermes/projects/morning-briefing/.venv/bin/python

# 1. Prepare only: collect, verify freshness, build evidence + writer prompt
$PY areas/run_edition.py --date YYYY-MM-DD \
    --econ outputs/YYYY-MM-DD/econ-releases.json \
    --news outputs/YYYY-MM-DD/news-evidence.json

# 2. Full run: writer + gated PDF + structural checks
$PY areas/run_edition.py --date YYYY-MM-DD --econ ... --news ... --run

# 3. Re-run checks on an existing draft/PDF
$PY areas/run_edition.py --date YYYY-MM-DD --checks-only

# 4. Freshness watchdog (exit 2 when the latest completed session has no edition)
$PY areas/run_edition.py --watchdog
```

## What each stage guarantees
- `collect_market.py`: every required instrument must carry a bar dated exactly
  on the Report Date; daily/WTD/YTD derive from that bar and the dated baselines
  (prior session, prior Friday, previous year-end, Xetra 30/12). Missing bar →
  nonzero exit, no evidence packet.
- `collect_rates.py`: official Treasury CSV rows for the Report Date and a
  25–35-day-earlier comparison date; computes the 10Y–2Y spread. FRED credit
  series are attempted once and recorded as unavailable rather than invented.
- `make_evidence.py`: refuses an empty block, a collection error, or missing
  econ/news evidence; every table number is carried in `research_notes`.
- `run_institutional_writer.py`: prompt hash verified, evidence must assert
  `verified_close`, writes provenance (active prompt file, evidence hash).
- `writer_api.py`: sends the assembled prompt to the pinned model over the
  OpenCode Go inference endpoint (reasoning max), archives the response id and
  usage, and refuses an answer that does not open with `# Omen Finance`. The
  nested `hermes` CLI is not used for the writer: it can lose the gateway
  mid-turn and report an unknown outcome with no draft.
- `build_institutional_pdf.py`: validates tables arithmetically and publishes
  atomically; a failed layout never leaves a partial PDF at the final path.
- `run_edition.py --checks-only`: nine sections, ≥6 tables, ≥10 `Source:` lines,
  no provider names in body prose, no mixed-script lookalikes, no raw pipes in
  the PDF, 4–14 pages, six named indices present, thousands-separated index
  levels.

## Delivery to the list
```bash
$PY areas/build_campaign_email.py --date YYYY-MM-DD --build   # draft campaign
$PY areas/build_campaign_email.py --date YYYY-MM-DD --send    # hand to the list
```
The script uploads `institutional-markets-<date>.pdf` under the contract name,
verifies the public size, composes the Greek email from the gated draft and the
verified closes, then creates the campaign on template 5 / Default list.
`--dry-run` writes the HTML locally and performs no network write.

## Failure policy
Any stage failure stops the run with a nonzero exit and a named cause. Never
fill a missing observation with `N/A`, a stale price, or a placeholder; never
mix intraday quotes into a table labelled a close; never resend an edition that
already exists.
