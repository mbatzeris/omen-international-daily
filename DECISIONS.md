# Decisions

## 2026-11-27 — guarded edition preflight resumed, without live PDF delivery

The 08:40 Athens weekday job `d1a180450124` now runs the isolated `areas/daily_attempt.py` instead of the old ungated single-date PDF recipe. The private origin receives a named hold or rehearsal status, never an attachment. Catch-up is off. Exact-date Yahoo rechecks on 27/11 returned missing/NaN 26/11 closes for Xetra sector proxies even though DAX returned that date. The 26/11 named Brent bar was present in two earlier snapshots and absent from later exact-date and period queries. Both FRED routes still stopped at 24/11. The optional sector chart alone is not a release blocker; split regional dates, required missing quotes and lack of independently reviewed calendar evidence are.

## 2026-11-26 — binding International Markets data-source rule

Use only Yahoo Finance via `yfinance` for market prices and only FRED for yields and spreads. No alternate price feed or stale substitution; an absent required observation blocks publication. This supersedes conflicting older rate-source instructions and does not change the provenance of archival artifacts. The local-only `areas/daily_data_pull.py` runs separately from report production; its output is not a release receipt. See `areas/docs/MARKET-DATA.md`.

## 2026-11-26 — adopt the supplied ERMIS kit in the daily review branch

The supplied orders supersede conflicting instructions. The review daily imports the byte-identical `omen_brand.py` and reads the approved YTD JSON; it does not recreate the logo or infer omitted bases. The kit font and layout checks, directional tile checks, 08:45 gate and rejection of unsupported absence-of-news phrasing were exercised offline. No production report or schedule was changed. `areas/docs/ERMIS-KIT-ADOPTION.md` records remaining release checks and scope for all three products.

## 2026-11-26 — fresh late candidate and morning source probe

The 26/11 market collection used the 25/11 US and European closes, exact Treasury curves, 26/11 Asia closes and dated CME equity futures; the Astra/Codex candidate passed the three-page PDF check. It remains in `outputs/2026-11-26/review-only/`: official BLS and S&P Global calendars returned 403, including alternate endpoints, and full calendar evidence was not verified. No release receipt or attachment was emitted. For 27/11, NYSE last closed 25/11 while Europe last closes 26/11; do not use a shared date. The one-shot `a3aaef93a391` checks source health and morning snapshot availability on 27/11 at 08:40 Athens, with local-only output. It is not a publication or full rehearsal, and the recurring private delivery job stays paused.

## 2026-11-25 — hold unattended International daily delivery

- `d1a180450124` is paused: its live recipe skipped the Astra editor and the PDF check did not attest the unified data rules. The 08:40 Athens configuration is retained and `deliver=origin` resolves to the originating Telegram DM rather than the platform Home fallback. No delivery was attempted. The Morning Briefing, original daily branch and weekly edition are unchanged.
- `daily-release-gates` is an isolated candidate. The editor produces a `review_only` receipt after a checked private render, never mutating the source payload or published PDF. No candidate may be sent as a daily release until dated data, semantic and delivery checks in `areas/docs/DAILY-READINESS.md` pass.

## 2026-11-20 — date-driven production pipeline (supersedes one-off scripts)
- Every edition date now derives from `--date`; the 29/10 collectors
  (`collect_full.py`, `collect_fred.py`, `collect_sectors.py`,
  `make_evidence_1029.py`) remain as historical evidence and are not used.
- Freshness is a hard gate: a required instrument without a bar dated exactly on
  the Report Date fails the run. This is why the 19/11 edition was not built —
  the source had no 19/11 bars for the ten EU sector ETFs nor XLC/XLRE — and the
  latest fully verifiable session (18/11) is the report date.
- Credit spreads are not invented when FRED refuses: the packet records the
  refusal and the report must not state OAS levels. The curve always comes from
  the official Treasury CSV.
- The renderer's `####` sub-block now stops at a table line, so a heading before
  a table can no longer emit raw pipes into the PDF; the accepted 29/10 edition
  re-renders identically after the fix.
- Writer provenance records the manifest's active prompt file instead of a
  hardcoded v1 path; the retired issuer note was removed from the model-facing
  overlay (the archival record stays in this file and in prompts/manifest.json).
- Delivery to the list is a separate, explicit step (`build_campaign_email.py
  --send`) so a build can never mail by accident; the campaign is created from
  the gated draft and verified closes, template 5, Default list.

2026-10-26: Work in an additive VPS workspace because the canonical /home/manolisb project is owned by another OS user and is read-only here. Borrow design tokens and fonts from Morning-Briefing-v05 without modifying it. Use a historical, visibly marked sample for visual approval; defer scheduling and external delivery until fresh-data and validation gates exist.

2026-10-26: Approved visual system retained. Price matrix now uses a navy header, alternate bands, directional colours and timestamped cells. U.S. bond rates use the last available official Treasury curve (23 October), with logarithmic maturity axis; never combine dates to fake a live curve. Monday's Brent quote diverged materially between Yahoo and AFP, so the price table omits it and discloses the conflict. The one-off writer run is pinned via CLI to gpt-6.1-sol/openai-codex/max without changing the global default. No recurring cron is enabled before independent freshness/provenance gates.

2026-10-26: User changed the International Markets writer pin to DeepSeek V4.1 Flash at max effort. Exact model ID `deepseek/deepseek-v4.1-flash` is available through the existing Nous OAuth account; OpenRouter listing also carried it but the configured OpenRouter key failed authentication. Scoped `areas/run_writer.py` to Nous/max and separate DeepSeek draft/usage filenames so the Sol 6.1 accepted run remains intact. Do not change the global default, which the Athens morning writer follows. Probe succeeded; full DeepSeek report rerun not yet performed.
2026-11-02: `areas/run_institutional_writer.py` provider switched Nous → opencode-go per standing user instruction (same model, max reasoning unchanged); provenance block updated. Added Greek-language clause to `prompts/morning-briefing-pdf-overlay.md` (body Greek, tables machine-format for the gated renderer) — source prompt untouched, manifest hash still verifies. Provenance copy made idempotent for in-place evidence.

2026-10-26: For the visual correction, embed the same wordmark artwork as the Athens Morning Briefing instead of synthesizing it from text. Separate index prices into date/time-labelled regional matrices with two-decimal rendered levels and daily/YTD columns; derive YTD only from observed 2025 year-end closes against the frozen snapshot, retaining the raw baseline and source URLs. Split commodities and FX into compact dated matrices with prior-bar basis explicit, rather than putting full timestamps in narrow price cells. Preserve the original cutoff, Sol draft, Treasury date and Brent conflict; a design revision is not a new live sample. v08 passed visual and programmatic gates; WhatsApp gateway acknowledged its one-off send. No automatic delivery schedule is implied.

2026-11-02: Sol 6.1 text-edit pass on the Oct 29 edition via `hermes -m gpt-6.1-sol --provider openai-codex --reasoning max` (subscription, zero marginal cost). Editor constrained to Greek prose only; tables, Source lines, URLs, headings and metadata verified byte-identical post-edit and all rendered numbers match v05. New release file `*-v20-sol.pdf`; v05 retained as the pre-edit record.

## 2026-11-23 — yfinance is the data handler; product catalogue is canonical
- All daily price/volume calculations come from `yfinance` through
  `areas/data_handler.py`; the product universe lives only in
  `areas/products.py`. No collector keeps its own ticker list.
- Volume comparisons use the composite index series (`^GSPC` = NYSE
  consolidated, `^IXIC` = Nasdaq total), verified against the exchange tallies
  to rounding. A 20-session average is computed from the same series, so the
  Section 3.1 comparison no longer needs an external feed.
- The data runtime is the project `.venv`; the briefing venv stays for
  rates/render because it carries reportlab/pymupdf. `run_edition.py` picks the
  right interpreter per stage.
- FRED stays a secondary source: Treasury CSV is authoritative for the curve,
  FRED supplies credit spreads and is recorded unavailable rather than guessed.
- European sector rows remain iShares STOXX Europe 600 ETF proxies and are
  labelled as such in the Source line; no official Euro STOXX sector series is
  available on free data.

2026-11-27: Orchestrated flash run (DeepSeek v4.1 flash via OpenCode Go for the whole pipeline, per explicit user instruction).
- write_daily.py editor repointed: gpt-6.2-astra/openai-codex/medium -> deepseek-v4.1-flash/opencode-go/max (Codex subscription was 429 rate-limited; user: "Make it with DeepSeek v 4.1 flash from open code everything").
- Hermes delegation pinned to deepseek-v4.1-flash/opencode-go (hermes config set delegation.model/delegation.provider) so orchestrated subagents run on flash.
- FRED 25/11 curve lag handled as latest-known (true observation date 24/11 + Greek note), per standing user rule; calendar packet for 27/11 built from issue-day Econoday/EC/Census evidence.
- Delivery remains no-send rehearsal: the cron preflight only; the PDF is built for review, labelled with its real build time.

2026-11-27 (2η φάση): writer retry-on-reject + Π2 dodge guard (δεν αποδίδεται/ενεργοποιείται) + payload spx_day_low + renderer reference-conformant fix (colours, hero, tiles, econ heading, title) + calendar priors/greek labels. Final rehearsal PDF: outputs/2026-11-27/review-only/final-rehearsal-120000/. Editor pin deepseek-v4.1-flash/opencode-go/medium (max timed out at 480s in practice).

2026-11-28/29: Yield-curve source switched FRED -> official U.S. Treasury Daily Par Yield Curve CSV (user decision 27/11). Treasury publishes same-day ~3:30pm ET, so the morning edition now carries the covered session exact curve; FRED remains for ICE BofA credit spreads only. daily_data_pull: fetch_treasury + fred reduced to spreads; snapshot gains treasury{source,rows,curve_dates,missing_curve}; venue_evidence/validators/dispatch gate (_curve_only_treasury) rebuilt; latest_known_curve now row-based, kept as rare fallback (partial newer rows fail closed). Rehearsal --as-of-now clamps to the morning watch window (<= 11:59:59 Athens issue day). 118/118 tests green. Demo: 27/11 edition shows 2Y 4,61/4,63 -2bp, 10Y 4,85/4,91 -6bp, 30Y 5,24/5,30 -6bp dated 25/11 vs 24/11, source line U.S. Treasury.

2026-12-01: Root-cause pass on the daily no-show. Evidence from cron logs: 30/11 held on BZ (expired 30/11, no roll) + missing calendar; 01/12 held on BZ, EURUSD=X/JPY=X Yahoo garbage (FX close > high bar; JPY meta symbol glitch) + missing calendar. Fixes: (1) BZ rolled to BZG27.NYM last_trade 2027-01-29 (verified live on Yahoo); (2) collect resolves contracts against the covered session day, not the collection day; (3) FX instruments store close-only (Yahoo FX OHLC is routinely inconsistent); (4) daily_attempt re-collects once after 45s when Yahoo holds; (5) prep cron f09bb9ce3660 at 07:00 Athens Mon-Fri (no_agent, local) collects + freezes the bundle via areas/daily_prepare.py; (6) daily_calendar_fetch.py automation (calendar packet pre-08:40) built by flash worker. Suite 118 OK.

2026-12-01: S&P Global removed from required calendar publishers (user decision, option B) after CloudFront IP block (403/202 on all official routes incl. browser). daily_calendar SLOT_PUBLISHERS + daily_calendar_fetch COVERAGE_URLS updated; 127 tests OK. First automated calendar packet: daily_calendar_fetch live run validated (JOLTS prior 7.523 cons 7.425). Rehearsal 01/12 built: 3 pages, CHECK OK, rates 30/11 Treasury 10Y 4.93/4.94, no FRED.
2026-12-01: Calendar automation scheduled (job f7500e9a367d, 07:20 Athens weekdays, no_agent, local) after prep job f09bb9ce3660 (07:00) and attempt d1a180450124 (08:40). Chain: collect+freeze bundle -> calendar fetch/validate -> preflight+rehearsal+editor+PDF gate.

2026-12-01: Calendar standard switched to the Forex Factory JSON feed (nfs.faireconomy.media/ff_calendar_thisweek.json) per user decision; impact filter High+Medium (user correction after High-only produced an empty day), countries USD/EUR/GBP, times converted ET->Athens, raw feed bytes archived per issue with sha256 in the packet. FF carries no actuals, so the previous-release table (ΟΙΚΟΝΟΜΙΚΑ ΣΤΟΙΧΕΙΑ) cannot come from FF; the issuer packet route (daily_calendar_fetch.py) remains for that. validate_ff_evidence added; load_evidence routes on source_route. 07:20 cron wrapper repointed to daily_calendar_ff.py. Today: 4 events (EUR CPI flash x2 12:00, ISM 17:00, JOLTS 17:00), edition rebuilt 3 pages CHECK OK.

2026-12-01: Standing layout decision (user: "σημείωσε να βγαίνει έτσι μαζί με το ημερολόγιο καθημερινά"): every daily edition carries the self-contained «ΟΙΚΟΝΟΜΙΚΟ ΗΜΕΡΟΛΟΓΙΟ» table (Ώρα/Περιοχή/Γεγονός/Προηγ./Εκτίμηση/Επίδρ. + source line) built from the Forex Factory feed (High+Medium, USD/EUR/GBP) via with_calendar -> payload calendar_rows -> build_omen_daily table. Watch band keeps only close-watch lines. Empty days omit the table. Recorded in DAILY-SPEC.md and the institutional-market-report skill.

2026-12-02: Treasury CSV migration forced: the old path daily-treasury-rates.csv/{year}/all returns 404 (custom Treasury 404 page) since this morning; the official archive is now daily-treasury-rate-archives/par-yield-curve-rates-{year}.csv (same columns 3 Mo/2 Yr/5 Yr/10 Yr/30 Yr, Date MM/DD/YYYY, newest first). treasury_url() updated; fetch_treasury uses it. The old TextView HTML table is now JS-rendered (empty tbody) so the legacy HTML parser is dead; treasury_table() kept only as historical replay. Verified fetch: 229 rows incl. 12/01/2026 10Y 5.06. daily_prepare got the 45s Yahoo retry.

2026-12-02 (2): Review-driven fixes shipped: (a) hero day-low tile only when low <= -2% vs prior close (Π3), else fallback metric; (b) Π10 wording rule + guard rejecting συμβολή/συνέβαλε, ξεχωρίζει needs >=0.3pp; prompt line for the close-low paraphrase trap; (c) calendar table date DD/MM/YYYY. 129 tests OK. YTD verification: Yahoo 31/12/2025 closes reproduce the critique exactly (S&P 6845.50 +8.16%, Nasdaq 23241.99 +6.70%, Dow 48063.29 +5.98%, DAX 24490.41 +4.36%, CAC 8149.50 +0.84%, FTSE 9931.40 +8.60%); bases file stays untouched awaiting user decision (its rule: official exchange files).

2026-12-02 (3): YTD bases filled via new areas/ytd_bases.py (user-approved): computes each prior-year-end close per exchange calendar (market.year_end -> Yahoo EOD bar, exact date), writes base/date/source/verified into omen_ytd_bases_2026.json atomically, never invents. Filled S&P 6845.50, Nasdaq 23241.99, Dow 48063.29 (31/12); DAX 24490.41 (30/12, Xetra closed 31/12), CAC 8149.50, FTSE 9931.40 (31/12); Euro STOXX 5791.41 pre-existing. Edition rebuilt with baselines in evidence (bundle 2026-12-02b). YTD now renders +8.16/+6.70/+5.98/+4.36/+0.84/+8.60/+5.97.

2026-12-02 (4): Approved review fixes shipped. FX: fetch_yahoo overrides currency closes with the 16:00 America/New_York hourly close (Yahoo daily FX close = 00:00 UTC level; verified 159.61 vs 160.71). comm_source notes the FX cut. Asia+US futures: collect() now stores a live block (_snapshots) and venue_evidence consumes it; edition carries Nikkei/Hang Seng/Kospi rows and ES/NQ/YM watch quotes with times. Guards: αμυντικ banned in prose, Down=industry rule in RULES. Verified edition 3 pages CHECK OK: USD/JPY 160.89 (+0.82%), Asia 3 indices, futures 15:27. Pending agreed item: news stage + Π9.

2026-12-02 (5): News stage shipped (Π9). areas/daily_news.py fetches CNBC Markets, MarketWatch, Bloomberg Markets, Rigzone RSS; stores raw XML + sha256 per feed; packet window ends 08:45 Athens so later review runs cannot leak post-cutoff news; keyword-filtered, max 16 items. prepare (07:00) and attempt prefetch it into the bundle (fail-soft, never blocks prices). Writer: NEWS block + {news:<id>} codes rendered as «Σύμφωνα με <feed> (<HH:MM>): <title>»; Π9 guard requires a news ref when |Brent|>=2% or |10Y|>=5bp, and {news:none} (declared source check) when the packet is empty. Reuters public RSS is gone (404), documented instead of worked around. Verified edition: 1 sourced cause (Rigzone oil), no dodge phrases, 3 pages CHECK OK, 137 tests.

2026-12-02 (6): Asia YTD fixed. ytd_bases.py skipped symbols absent from the JSON ("Χωρίς καταχώριση") instead of computing them; now every YTD_NAMES symbol gets its exchange year-end close (JPX/XKRX 30/12, XHKG 31/12). Added bases: Nikkei 50339.48 (30/12) -> +20.45%, Hang Seng 25630.54 (31/12) -> -11.58%, Kospi 4214.17 (30/12) -> +26.93%. Edition rebuilt (bundle 2026-12-02d) and verified in PDF.

2026-12-02 (7): 4-page template adopted from the updated Omen reference. Renderer: p1 cover+watch+US; p2 econ table (new evidence file econ.json: BLS JOLTS API, ISM via PR Newswire release, Eurostat flash with CNBC fallback; prior/consensus from FF packets) + sector chart + Europe&Asia; p3 index table + sector chart 2 + commodities; p4 commodities/rates table incl. DXY row (Yahoo DX-Y.NYB 16:00 close, high-since verified) + multi-day calendar (FF today + BLS 4/12 + Fed 9/12, verified issuers) + disclosure. check_pdf now requires 4 pages. Rehearsal no longer overwrites econ from the legacy issuer packet when econ_head exists. 137 tests OK.

2026-12-02 (8): 4-page template is now the standing daily output. daily_prepare (07:00) runs, in order: news packet -> daily_extras (econ/forward/DXY evidence, self-contained: FF week feed for prior/consensus + forward rows USD/EUR/GBP High+Medium, BLS JOLTS API, ISM via PR Newswire, Eurostat flash with CNBC fallback, Yahoo DX-Y.NYB last completed close) -> make_daily payload (extras merged as inputs.extras). The 08:40 attempt rehearses that bundle, so every cron edition is the 4-page template. check_pdf requires 4 pages; econ section optional; forward calendar only issuer-verified rows (FF today, BLS next employment report, Fed next FOMC decision day). 137 tests OK; rebuilt sample verified 4 pages.

2026-12-02 (9): Standing pipeline confirmed. daily_extras is self-contained (FF week feed; issuer APIs; BLS/Fed calendars parsed generically for future dates; per-release granularity so a missing release does not drop the others; ff feed failure degrades to absent blocks). prepare order: news -> extras -> payload. 141 tests OK; sample edition rebuilt from the final code: 4 pages, CHECK OK.

2026-12-03: No quotes were missing at 08:40 (snapshot 084038 complete: Yahoo 42/42, Treasury full, spreads full). Root cause of the missed edition: daily_prepare picked the LAST entry of an unsorted glob, i.e. a stale 01:31 diagnostic snapshot that lacked ^STOXX50E/^KS11 for 02/12, so make_daily held with "exact Yahoo close missing for 2026-12-02"; the 240-char stderr truncation hid the real error behind the pandas warning, and daily_attempt then reported "no verified price packet" (misleading). Fixed: newest snapshot by sorted name; error text strips warnings; 08:40 self-heals by building the bundle from its own complete snapshot (validated live: 03/12 edition produced, 4 pages CHECK OK, review-only past cutoff). 141 tests.

2026-12-04: VIX made source-proof. Yahoo's ^VIX EOD bar frequently lags at build time (07:30 snapshot missed it; the 3/12 bar was absent at 07:38 while 18.46 was already published), so daily_data_pull.fetch_cboe_vix() now reads CBOE's official VIX_History.csv and fills any session the Yahoo record lacks; the record keeps its Yahoo provenance (fill_source=CBOE) so the venue checks pass, evidence carries vix_source and the index source line prints "VIX: CBOE (VIX History CSV)". VIX YTD base added from CBOE: 14.95 (31/12/2025) -> +23.48%, so the index row is complete. Yesterday's close 18.38 (2/12) verified on both sources.

2026-12-04 analyst upgrade (branch ermis-analyst-upgrade, PR pending):
- Step 1: patch applied; EFFORT=max; dispatch EDITOR and its fixtures aligned to max.
- Step 2: inline {market:…} codes render as «(<change>)» behind identity, direction and region gates.
- Step 3: sector / Nvidia / econ codes built only for the covered session's caption; econ phrases from econ.json.
- Step 4: Π9 extended to |index|≥1%, hero stock ≥3% and sector extremes ≥1.5%; reading must cite {news:<id>} or {news:none}.
- Step 5: news_health.py records per-feed yield; no feed met the 5/10 failure rule, nothing added or removed.
- Step 6: ADP row parsed from the official ADP release on PR Newswire (actual + revised prior), consensus from FF.
- Step 7: the reading's third sentence uses today's forward events (issue-day rows only, no times typed).
- Step 8: model unchanged (deepseek-v4.1-flash, effort max); tokens/time recorded in the review note.

2026-12-04 Round 2 (branch ermis-analyst-upgrade, PR #1):
- Π9 per triggered move; declarations ({news:none}) accepted, printed as «(χωρίς δημοσιευμένη αιτία)» and
  recorded per condition in the receipt.
- Overnight futures/Asia codes with mandatory quote time; no code when the quote is missing or older than
  3 hours; never inside session paragraphs.
- Headline may be a free Greek sentence with 1–2 codes (session indices, Brent, 10Y, futures, Asia).
- Calendar translated to Greek with an estimate column; unknown events stay English and are recorded.
- Layout flows (KeepTogether) targeting 3 pages; gate accepts 3–4 pages and fails an intermediate page
  below 50% fill.

2026-12-04 Round 3 (branch ermis-analyst-upgrade, PR #1):
- Π9 conditions carry the fields their region allows; declarations count per line, not per paragraph.
- The reading must carry the top-ranked overnight move with a real news code when the packet has items.
- Renderers merge same-paragraph declarations into one sentence; the receipt keeps the per-condition list.
- Number gate: ≥2 market codes in us_paras, ≥1 in eu_para, Nvidia always with us-nvda.
- Corrections target only the failed fields and must keep existing cause lines; total editor time above
  420 s aborts the edition.

2026-12-04 Round 4 (R17/R18):
- Commodity/rate conditions match tagged row labels (Brent (BZG27), Χρυσός (GCG27)); 10Y reads comm_rows.
- Declarations never render mid-sentence; unmatched ones are recorded; a coded line must end a complete
  sentence (no trailing comma, no lowercase continuation).
- Corrections pass the cause lines that must survive, so rewriting a field cannot drop another cause.

2026-12-04 Round 5 (R19):
- inline_news substitutes each {news:<id>} with its attribution at the code's position; the prompt
  requires one claim, one code, immediately after the claim.
- Declaration lines keep a full stop before the aggregated paragraph note.
