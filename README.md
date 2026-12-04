# Omen Finance — Διεθνείς Αγορές · Ημερήσια Έκδοση

Daily four-page Greek markets edition for Omen Finance: US, European and Asian
sessions in one gated PDF, produced from verified closes only.

This repository is a **code-and-documentation mirror**; generated editions,
market snapshots and raw source captures are kept out of it.

## What a daily run does

1. **07:00 Athens — preparation** (`areas/daily_prepare.py`)
   - market snapshot: Yahoo Finance daily bars (exact session dates), official
     U.S. Treasury par-yield CSV, FRED credit spreads, live Asia/futures quotes
     for the watch band; VIX falls back to CBOE's official `VIX_History.csv`
     when Yahoo's bar lags;
   - news packet: CNBC Markets, MarketWatch, Bloomberg Markets, Rigzone RSS —
     raw bytes + sha256 per feed, window closed at 08:45 Athens;
   - edition extras: econ actuals (BLS API, ISM release via PR Newswire,
     Eurostat flash HICP with press fallback), forward calendar (Forex Factory
     High+Medium USD/EUR/GBP, BLS next employment report, Fed next FOMC day),
     DXY close.
2. **08:40 Athens — edition** (`areas/daily_attempt.py` → `areas/daily_rehearsal.py`)
   - holds if any required value is missing (fail-closed), and self-heals the
     price packet from its own complete snapshot if the 07:00 build failed;
   - writer: gated editorial JSON on the frozen fact sheet (no invented causes,
     no unsourced attribution, one number per section, news citations as
     `{news:<id>}` with feed provenance);
   - renderer: 4-page Omen layout (`areas/build_omen_daily.py`), checked by
     `areas/check_pdf.py` (page count, tiles, overflow, overlap, disclosure,
     forbidden wording);
   - a sealed receipt with SHA-256 for every artifact.

## The four pages

1. Cover: the day's topic, reading, hero, six tiles, watch panel, US section.
2. Economic releases table with prior/consensus/actual, S&P 500 sector chart,
   Europe & Asia.
3. Index table (US / Europe / Asia with YTD), STOXX Europe 600 sector chart,
   commodities/FX/yields narrative.
4. Commodities/FX/rates table (with DXY), multi-day calendar, disclosure.

## Data rules

- Yields: official U.S. Treasury daily par yield curve (not FRED).
- VIX: Yahoo, else CBOE history CSV; the source line says which.
- YTD: only approved year-end bases from `assets/…/omen_ytd_bases_2026.json`,
  filled by `areas/ytd_bases.py` from each exchange's true last session of the
  prior year (DAX and Euro STOXX close 30/12; US 31/12).
- Calendar: Forex Factory High+Medium only; forward rows only when an issuer
  confirms the event.
- Nothing is invented: a missing value stays missing and the edition holds.

## Running

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
python areas/daily_prepare.py                 # needs network access
python areas/daily_attempt.py
python -m unittest discover -s areas -p 'test_daily*.py'
```

Fonts and brand assets live in `assets/`; the PDF toolchain is ReportLab +
PyMuPDF (see `requirements.txt`).

## Layout

```
areas/        pipeline, renderer, gates and tests
assets/       fonts, brand kit, YTD bases, futures config
prompts/      approved writer prompts (hash-pinned)
PROJECT.md · STATUS.md · DECISIONS.md · areas/docs/DAILY-SPEC.md
```
