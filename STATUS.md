# Status

## 2026-12-22 — futures rollover is automatic
- `resolve_contract` rolls expired/near-expiry BZ/CL/GC/SI/ES/NQ/YM to the next active contract by rule; 22/12 resolves CL→CLG27, BZ→BZG27, GC→GCG27, SI→SIH27, ES/NQ/YM→H27. 300 daily tests green. Branch synced (2d37c8c).

## 2026-12-17 — index futures rolled to March
- Config ES/NQ/YM → ESH27/NQH27/YMH27; roll-date check (8 days) added; 295 daily tests green.

## 2026-12-16 — cash-index close fallback (CNBC) in place
- Yahoo had no 15/12 close for ^FCHI, ^STOXX50E, ^HSI, ^KS11, ^N225 (and later ^FTSE/^GDAXI); the 08:40 run held. Added session-bound CNBC fallback for the collected cash indices in `daily_data_pull.py`; live collections fill all; 292 daily tests green in both trees.

## 2026-12-14 — hold was a latency cap, not a content failure
- Attempt `review-fkha7ybr`: editor 212 s, correction 283.6 s, killed by the old 420 s rule at 08:48:42 despite the 10:45 cutoff. Per the owner, the per-call/total editor caps are removed entirely; the 10:45 window is the only limit. 285 daily tests green in both trees.

## 2026-12-11 — no absence-of-cause sentences in the PDF
- Removed the aggregated «δεν εντοπίστηκε δημοσιευμένη αιτία» line and the source-check note; writer-supplied variants are stripped at render, and `check_pdf` forbids them. 285 daily tests green in both trees.

## 2026-12-10 — sector glossary applied
- Consumer Discretionary now renders as «κυκλικά καταναλωτικά αγαθά» everywhere in Greek text; editor prompt updated, 284 daily tests green (production and inline trees).

## 2026-12-10 — publication window now 08:40–10:45
- Collection stays at 08:40; sealing/delivery is allowed until 10:45 (was 08:45). Normal runs are unaffected; the window only absorbs editor corrections. 281 daily tests green in both trees.
- Updated the deadline, dispatch window, hold messages and the tests that encoded the old five-minute boundary (tight-budget tests now build an explicit five-minute Budget so they still exercise admission logic).

## 2026-12-10 — 08:40 held on a spelled-out bond name
- The scheduled run built the package, called Sol, needed one correction and then failed the final decode at 08:43:39 (80 s before cutoff): the corrected draft wrote «η απόδοση του αμερικανικού δεκαετούς {market:comm-10y}», but the inline identity gate recognised only «10ετ…». It held with no PDF, as designed.
- Fixed: the ten-year name now accepts the spelled-out stem «δεκατ…»/«δεκαετ…»; a regression test reproduces the exact production error and passes. 280 daily tests green in both trees.

## 2026-12-09 — full morning simulation passed after fixing the four-page gate
- Ran the real worker (`daily_attempt.py --attempt-worker`) with a five-minute budget, real sources and the pinned Sol editor: 236.7 s, one correction, 4 pages, `CHECK OK`, `rehearsal_passed`, 63.6 s left. Sealing that same attempt with an 08:43 clock produced exactly one `MEDIA:` line and all receipt hashes verified.
- The first simulation exposed a real blocker: a corrected four-page draft was rejected by page-indexed section mapping. Fixed to document-order checking; 278 daily tests green in both trees.

## 2026-12-09 — delivery wired; today's issue blocked by editor quota
- Scheduled success now seals a live release and attaches the PDF; failures print a named hold with no attachment (274 daily tests, one skipped, in production).
- Today's late run prepared and verified fresh sources (news 19 items to 11:40, ADP NER Pulse 9.0k/16.5k for the week ending 21/11, 7 calendar rows, snapshot 11:40) and produced a 3-page edition that passed every gate; the first delivery attempt failed only on a copy-path bug in the one-off wrapper, not on the edition. The verified PDF was delivered manually with its receipt intact. The pinned editor was rate-limited until about 11:37 and no substitute was used.
- The 10:21 rehearsal failure `editor or PDF receipt does not match the attempt` was diagnosed: correction artifacts were declared by the editor receipt but not checked by the sealer. Fixed and covered by tests.

## 2026-12-09 — merged preflight deployed; today's edition held
- Owner approved deployment to the existing no-send preflight only. Installed and byte-verified merged main `751c032855e9543a68681e11c973ccb3a1572a38`; backup and rollback reference in `DECISIONS.md`.
- Production daily suite: 244 tests run, one skipped, no failures. Scheduler and wrappers unchanged; no report sent. A full run in the prescribed morning window remains unverified.
- Today's scheduled attempt failed on the pre-existing candidate-directory collision. A separate late review held on a newly reproduced mixed market/news sentence renderer defect; that defect is not fixed by this deployment. No late rehearsal is a live release.
- An isolated, uncommitted candidate under `/home/hermes/projects/international-markets-inline-review` passes the same recovered Sol draft in the decoder and 250 daily tests (two skipped). It has not been independently reviewed, merged or deployed, and does not demonstrate a full morning-window run.

## 2026-12-07 — production deployed the merged upgrade
- Merged PR #1 (32ea085) and copied the upgraded areas/ into this tree: 194 daily tests OK.
- The 08:40 job now always rebuilds from its own snapshot and refuses a snapshot older than 20 minutes;
  the receipt records snapshot name/time/sha256. News window starts six hours before the last NYSE close.
- 07/12 08:40 failure cause: editor typed a measurement in free prose and the old writer had no
  field-targeted correction (reproduced with the same payload).

## 2026-12-02 — standing 4-page template (Omen reference 02/12/2026)
- The daily edition is now the 4-page reference layout: p1 cover/watch/US · p2
  econ actuals + S&P sector chart + Europe&Asia · p3 index table + STOXX chart +
  commodities prose · p4 commodities/FX/rates table with DXY + multi-day
  calendar + disclosure. `check_pdf` requires 4 pages.
- `areas/daily_extras.py` (new) builds `econ.json`, `forward.json`, `dxy.json`
  in the issue bundle: JOLTS from the BLS API, ISM/ISM prices from the ISM
  release on PR Newswire, euro-area flash HICP from Eurostat (CNBC fallback),
  prior/consensus from the Forex Factory week feed, forward rows only for
  verified USD/EUR/GBP High+Medium events plus the BLS next employment report
  and the Fed's next FOMC decision day, and DXY from Yahoo's last completed
  close with the "highest since" claim verified against closes.
- `daily_prepare` (07:00) now runs news → extras → prices payload, so the 08:40
  attempt always rehearses the full template. Missing blocks degrade to absent
  (the econ section is optional in the gate); nothing is invented.
- 141 tests green.

## 2026-11-20 — productionisation: one-command, date-driven, gated pipeline
- New `areas/edition.py` derives every date from the Report Date (prior session,
  prior Friday, prior month, week sessions, year-end baselines per market).
- New collectors replace the frozen 29/10 scripts: `collect_market.py` (6 indices
  + Euro STOXX 50, 4 commodities, 3 FX, 11 US + 10 EU sector proxies; bar must be
  dated exactly on the Report Date; daily/WTD/YTD computed from dated baselines)
  and `collect_rates.py` (official Treasury CSV, dual-date curve, 10Y-2Y spread;
  FRED credit recorded as unavailable instead of invented).
- New `make_evidence.py` assembles the verified-close packet from observations,
  optional verified econ rows and dated news quotes, and refuses gaps.
- New `run_edition.py` orchestrates collect → rates → evidence → prompt → writer
  → render → structural checks, plus `--checks-only` and `--watchdog`.
- Test suite is green (23 tests): edition dates (6), renderer (9), PDF gates (3),
  writer provenance (2), prompt assembly (3). Fixed in this pass: overlay no
  longer injects the retired issuer note; writer provenance records the actual
  active prompt file; a `####` heading no longer swallows a following table into
  a paragraph (the synthetic renderer test was masking raw pipes).
- Verified: the accepted 29/10 edition re-renders byte-identically in text from
  its markdown after the renderer change (10 pages).
- Delivery script `areas/build_campaign_email.py` uploads the edition PDF under
  the contract name, composes the Greek email from the gated draft and verified
  closes, and creates/sends the listmonk campaign.
- Writer transport: the nested `hermes` CLI lost the gateway mid-turn on this
  host ("Gateway disconnected; turn outcome is unknown"), so the pipeline now
  calls `areas/writer_api.py` — the same pinned model (`deepseek-v4.1-flash`,
  reasoning max) over the documented OpenCode Go inference endpoint, with
  response id/usage archived. `run_edition.py --run` uses this path and then
  renders the PDF itself.
- Runbook: `areas/docs/RUNBOOK.md`.
- Data note: the 19/11 session is not yet complete at source level — Yahoo has no
  19/11 bars for any EU sector ETF nor for XLC/XLRE, so the collector correctly
  fails closed and the latest fully verifiable session remains 18/11.

2026-10-26: Historical design pilot delivered. User approved core design and requested stronger price tables, plotted yields, and a real dated edition with gpt-6.1-sol max. One-off five-page edition at outputs/2026-10-26/international-markets-2026-10-26-v06.pdf passed source, text, geometry, visual and five renderer tests; acceptance-v06.md has receipt. WhatsApp gateway accepted the PDF (message 3EB0FD2361B9462CB525AD); recipient readback unavailable. No international-markets cron is configured. Next: build and test repeatable morning freshness gates and only then schedule automated WhatsApp delivery.

Model update (same date): `areas/run_writer.py` now pins `deepseek/deepseek-v4.1-flash` via Nous at `--reasoning max`; route probe answered OK and usage showed the requested model/provider and reasoning tokens. The accepted v06 PDF is unchanged and was generated with Sol 6.1. The new writer has not produced a replacement full report. Global Hermes default remains gpt-6-sol.

Visual correction (same date): `outputs/2026-10-26/international-markets-2026-10-26-v08.pdf` is the current five-page one-off release. Its masthead uses the Athens wordmark artwork; index and cross-asset tables are region/asset-grouped with observation times outside price cells, all 10 index levels at two decimals and 10 source-derived 2025-year-end YTD percentages. Nine tests, semantic checks, geometry/text/link audits and rendered-page visual inspection passed (see `acceptance-v08.md`). Tailnet HTTP copy was byte-for-byte verified; WhatsApp gateway accepted attachment and link (message `3EB0C09C6854C04D57AA2A`), handset receipt not independently confirmed. It reuses the validated Sol draft and original 11:53 UTC cutoff, not a DeepSeek rewrite or fresh data. Next: build/test daily freshness gates before scheduling; no international-markets cron configured.

Masthead fix (same date): `outputs/2026-10-26/international-markets-2026-10-26-v09.pdf` replaces the raster wordmark crop with a vector text lockup (OMEN serif, gold rule, FINANCE), removing the white-box artifact on the cream page; duplicate top micro-label removed and right dateline shows the edition once. 9 tests, validator, and visual inspection of pages 1–5 passed (see `acceptance-v09.md`). Tailnet copy verified (200); WhatsApp gateway accepted (message `3EB0F96E05DA40F78877B5`), handset receipt not independently confirmed. Still the Sol draft at the 11:53 UTC cutoff, not a DeepSeek rewrite.

Friday edition (same date): `outputs/2026-10-23/international-markets-2026-10-23-v10.pdf` is a fresh 8-page weekly report for Report Date Friday 2026-10-23 (cutoff 2026-10-26T13:45Z), built from verified Oct 23 closes via the morning-briefing PDF path. All six index closes/YTD/daily/weekly recomputed and cross-checked against Yahoo chart API; Treasury curve checked against the official Treasury CSV; commodities futures checked; FX via ECB Frankfurter reference. EU sectors use documented iShares Xetra ETF proxies (STOXX sub-index history 404s on Yahoo — basis stated in source line, no invented prints). 9 renderer tests OK, 8-page text/link audit and visual inspection passed (see `acceptance-v10.md`). Tailnet copy verified (200, 74130 bytes); WhatsApp delivery follows the one-off pattern, no cron configured. Writer provider switch (2026-11-02): `areas/run_writer.py` now pins `deepseek/deepseek-v4.1-flash` via `opencode-go` (was `nous`); same model, `--reasoning max` unchanged. Route probe answered OK (usage confirms model deepseek-v4.1-flash, provider opencode-go). No full report regenerated on the new route; accepted PDFs unchanged.

Full FRED+Yahoo edition (2026-11-02): `outputs/2026-10-29/international-markets-2026-10-29-v05.pdf` is a fresh 9-page full-prompt edition for Report Date Thursday 2026-10-29 (cutoff 2026-10-29T23:30Z, no weekly columns), written in Greek by deepseek-v4.1-flash via opencode-go at max reasoning. All 6 index closes/YTD/daily, SPX+SX5E Mon–Thu series, 11 US + 10 EU sector WTD (SPDR/Xetra-ETF proxies, disclosed), commodities/FX, dual-date Treasury curve (archived `treasury-2026.csv`: Oct 4.18/4.61/4.78/4.98/5.32, Sep 4.25/4.89/5.06/5.26/5.59) and 6-row econ table verified against Yahoo bars, Treasury CSV and BEA/DOL pages (see `acceptance-v05.md`). Renderer gates, homoglyph scan (0 hits) and full visual inspection pass; only known minor curve label crowding remains. FRED CSV endpoints throttled this IP (python-requests blocked, curl rate-limited); DGS/credit values double-verified in-session and cross-checked to Treasury, raw FRED re-archive pending. Tailnet copy byte-identical (200, 100150 bytes). No cron configured.

Sol edit (2026-11-02): `outputs/2026-10-29/institutional-markets-2026-10-29-v20-sol.pdf` is the current release — same Oct 29 data as v05, Greek prose edited by gpt-6.1-sol via openai-codex subscription at max reasoning (cost included). Tables/sources/URLs/metadata byte-identical to the DeepSeek draft; all 192 rendered numeric tokens match v05. Renderer gates pass (test_renderer 9/9), mixed-script scan 0, cover/mid/last pages visually clean (see `acceptance-v20-sol.md`). Tailnet copy byte-identical (200, 102198 bytes). No cron configured.

## 2026-11-23 — yfinance data layer (product catalogue + handler)
- New `areas/products.py`: one canonical catalogue of the 35 priced products
  (6 indices + Euro STOXX 50, 4 commodities, 3 FX, 11 US SPDR sectors, 10
  iShares Xetra sector ETFs), each with currency, unit, baseline rule
  (`calendar` 31/12, `xetra` 30/12) and proxy note. `REQUIRED`,
  `VOLUME_PROXIES` and `FRED_SERIES` are derived from it — add a symbol once.
- New `areas/data_handler.py`: `MarketData` (yfinance batch download, per-symbol
  bar cache under `work/cache/bars.json`, close/adj-close, fail-closed
  `build_symbol`, `week_series`, `observations()` payload) and `FredClient`
  (official FRED CSV, disk cache, backoff, honest `available: false`).
- `collect_market.py` is now a thin CLI over the handler; the hand-rolled Yahoo
  chart requests are gone. Same output contract, so evidence/PDF stages are
  untouched.
- Volume: `^GSPC` carries NYSE consolidated share volume and `^IXIC` the Nasdaq
  total (both reproduce the exchange tallies), so the missing 20-day average is
  now measured, not asserted: 20/11 NYSE 6,679,680,000 vs 20-session average
  5,644,834,000 (+18.3%); NASDAQ 12,469,600,000 vs 9,421,424,500 (+32.4%).
- Regression proof: a fresh handler run for 20/11 reproduced all 35 symbols'
  closes, prior sessions, baselines, daily/WTD/YTD and week series with **zero
  differences** against the independently collected HTTP pack. Runtime for the
  full pack: ~4s (was ~4min).
- Evidence packet now carries: week-to-date daily closes for every index, the
  volume block with its 20-session average, breadth tallies, dated credit
  spreads (US IG/HY, Euro HY) and the EU proxy-basis statement.
- Tests: 11 new data-layer tests (catalogue, percentage maths on fixed frames,
  null-close and missing-bar refusal, volume average maths, FRED parse/unavailable);
  suite green — 28 in the PDF venv (data tests skip there), 11 in the project venv.
- Project venv: `.venv` (yfinance 1.8.0, pandas 3.1.1) is the data runtime;
  `run_edition.py` uses it for `collect_market.py` and keeps the briefing venv
  for rates/render. FRED CSV still times out from this IP, so credit prints are
  read from the series pages and recorded with their own dates.

## 2026-11-23 — 2026-11-20 edition published (Friday, weekly)
- `outputs/2026-11-20/institutional-markets-2026-11-20.pdf` — 9 pages, 9 sections,
  10 tables, 21 Source lines, 0 raw pipes, structural checks clean, full test suite
  green (28 tests, data-layer tests skipped in the PDF venv).
- Writer: deepseek-v4.1-flash via opencode-go, reasoning max, 470s, 47.3k completion
  tokens (36.6k reasoning), response `gw-2a5a3e22439a-415108f`. Two earlier attempts
  returned publication-hold memos before the packet carried breadth, volume (with the
  measured 20-session average), dated credit spreads, week series and the EU proxy note.
- Data: all closes/YTD from the yfinance handler; NYSE volume 6,679,680,000 (+18.3% vs
  20-session average 5,644,834,000), Nasdaq 12,469,600,000 (+32.4% vs 9,421,424,500);
  Treasury curve 20/11 vs 21/10 (10Y–2Y 29.0bp); ICE BofA IG 0.94% / HY 3.52% on 19/11,
  Euro HY 3.37% on 19/11.
- Render gate: the draft needed metadata-label/date-range normalisation and its tables
  were rebuilt from the verified observations (renderer contract: 6 canonical index
  names in order, Date/Close/Observation Date, Sector/Weekly/Observation Date,
  dated percent curve headers, Asset/Unit/Close/…, Event/Period/Previous/Consensus/
  Actual/Unit/Source). These normalisations are now handled in the renderer for
  metadata, bold table labels, date ranges and curve percent cells; table-schema
  pinning in the overlay is still to do (next edition should not need table rebuilds).
- Delivery: not sent to the list; no campaign built.

## 2026-11-23 — six-page weekly format (owner revision)
- New `areas/build_weekly_pdf.py` + `outputs/2026-11-20/weekly-2026-11-20.json` render the
  agreed 6-page briefing layout (theme, numbers, sectors/event, rates/credit, commodities/calendar,
  thematic + disclosure) on the Omen briefing design (Inter/NotoSerif/Cormorant).
- Corrections from the owner's notice applied: no recommendation language anywhere (only the
  negation in footer/disclosure), Merit ΑΕΠΥ disclosure with FX risk, chart base 100 from 13/11,
  Nvidia weekly −22.92%, Anthropic −8.50% vs 19/11 close, VIX 35.89 in the index table,
  Euro STOXX 50 added to the table, January crude contracts (BZF7/CLF7) with the December
  expiry noted, Brent−WTI 9.16, 13/11 column on the curve, sector chart titled STOXX Europe 600
  ETF proxies, forward-looking section tied to measurable thresholds.
- Output: `outputs/2026-11-20/international-weekly-2026-11-20.pdf` (6 pages, 69 KB).
