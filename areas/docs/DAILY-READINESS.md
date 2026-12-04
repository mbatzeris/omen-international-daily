# International Markets daily — readiness review

**Decision:** The three-page edition is not ready for unattended PDF delivery.
The 08:40 job runs a guarded collection and edition preflight, confirms the
blocking reason in the original private chat, and can rehearse a reviewed
bundle without sending. The old single-date publishing recipe is retired.
The Morning Briefing and six-page weekly edition are not changed.
The controlling requirements are the user's unified rules of 25/11/2026, not
an older instruction in DAILY-SPEC.md or the historic institutional workflow.

## What to copy from Athens (and what not to copy)

| Control | Athens production | International daily |
|---|---|---|
| Single versioned run contract | `templates/full-run-prompt.md` separates collection, sources, editor, render, gates and delivery | The scheduled prompt pointed at `make_daily.py` then a PDF check, skipping `write_daily.py` entirely. |
| Dated, frozen evidence | Exact-session facts, saved news quotes, editor locks and a final provenance check | Old daily input stores free-text event/watch lines; revision now protects the base payload during composition but does not independently authenticate those lines. |
| Fixed design and independent checks | Four-page Athens layout, 11 PDF checks and a separate zero-overlap result | Keep the three-page International design, not the Athens sections. Candidate gate verifies fixed cover grid in the rendered vectors/text, expected page sections/order, full legal block and forbidden text along with existing margins/overlaps. |
| Delivery from validated bytes | Dated artifacts plus receipt; resume re-checks the underlying evidence | Editor now renders privately, records hashes after check, and exposes only a review artifact, not a sendable release. |

No new scheduler, duplicated macro writer, Athens breadth/levels machinery,
card, email or recipient list is required. DeepSeek via OpenCode Go is an
optional independent technical reviewer, never the production editor. The
International editor is `gpt-6.2-astra` via `openai-codex`, `medium`.

## What is enforced in this branch

- Six distinct populated cards in a fixed 3×2 grid. The PDF gate itself checks
  six aligned painted boxes, horizontal gutters and numeric text in each box;
  a raster preview was visually checked. The design is not certified as
  pixel-identical to the supplied reference (notably the masthead lockup and
  secondary hero colours).
- Three pages, required section order, full final-page disclosure, expanded
  A9 scan; truly empty optional announcements are removed. Stale or incomplete
  European sector data drops the entire chart rather than mixing sessions.
- An OAS prior date across an unverified business-day gap is not substituted;
  the latest dated value can print on its own. This is deliberately conservative
  on holidays until the series publication calendar is verified.
- Strict editor response shape, fixed route and role, no issue-day watch material
  in its fact sheet, isolated render, nonzero status on any failed gate, no
  canonical overwrite. The review receipt lists requested model settings and
  hashes; it is not a data-validation or delivery receipt.

## Must pass before release

1. **Dated market and research evidence.** Enforce A1 against publisher dates,
   Athens time and market holidays/early closes; route actuals only to their
   covered session. Verify today's timestamped futures, Hang Seng/Kospi and
   the Nikkei close from the relevant source (not a dated daily bar that can be
   live). Bind the previous date of every table row to its header, recompute
   YTD independently against the official baseline and enforce exact-session
   freshness on required rows. A front-month ticker (`BZ=F`, `CL=F`) is not
   evidence of matching expiry; take both observations from the same named
   contract. Keep DXY out unless its timestamps reconcile.
2. **Semantic review before rendering.** Check direction and date per claim,
   qualifying move rationale and source, duplicate data between prose and tables,
   and event placement. Token membership alone cannot stop a valid number from
   being applied to another instrument or with the wrong sign. A sample editor
   replay passing the PDF gate does not make archived market/event inputs verified.
3. **Release and delivery.** Wire one versioned runbook to require all prior
   checks, actual editor output and artifact hashes. Rehearse one normal morning,
   one holiday/early close and one missing-required-data run without sending.
   Only after those pass, route to the verified originating private chat, not the
   Telegram Home fallback. Verify a scheduled run and delivery receipt; never
   resume by sending a pre-existing dated PDF without rechecking its evidence.

## No-send rehearsal and live cutoff

`areas/daily_attempt.py` reruns the approved market-data collection for the
morning preflight. If dates, required rates or market observations are not
eligible, it reports a named hold rather than emitting an attachment. The
Xetra sector chart alone is optional. A reviewed same-day bundle may be staged
in `work/review-inputs/YYYY-MM-DD` for a no-send rehearsal. This job does not
assemble reviewed macro/news evidence or authorize live PDF release.

**Approved calendar source for daily execution:** Use Econoday Global for US/EU event discovery and Econoday for pre-release consensus; keep official publishers authoritative for times, figures and revisions. This is an operating instruction for calendar research, not a claim of an active API feed. The current validator still couples metric sources to the official event issuer; before automating, add and test separate Econoday-only provenance for `consensus` without weakening official-source checks for `prior` or `actual`. Confirm automated access, retention and PDF reuse rights, then run no-send trials on a normal week and a holiday week. Until then, keep the existing preflight and release gates unchanged.

`areas/daily_rehearsal.py --payload <market-payload> --market <market-evidence> --calendar <reviewed-calendar> --out <new-dir/YYYY-MM-DD>` validates frozen prices/dates, adds the checked calendar, runs Astra medium through Codex and the actual three-page render and PDF gate, then writes a rehearsal receipt that dispatch refuses. The CLI does not fetch, authenticate or invent calendar evidence. Rehearsal test inputs are explicitly synthetic. For split US/EU closes, use `areas/make_daily.py --collector-snapshot <frozen-json> --issue <YYYY-MM-DD> --inputs assets/market-futures.json --out-dir <new-review-dir>` rather than the legacy `--date` route. The venue-dated path validates holiday labels, date pairs and pricing for each row. It makes a review-only market candidate, not qualified macro, a live futures snapshot, or permission to dispatch.

The 27/11 Thanksgiving case passed the three-page PDF geometry and date-label tests with synthetic inputs. A real same-morning rebuild from the frozen pull stopped at the missing FRED 25/11 curve before writing a market candidate. The independent calendar packet was also absent. No PDF was issued, and this is not a passing live rehearsal.

Build the isolated Python 3.12 `.venv-daily` with `uv pip install --python .venv-daily/bin/python -r areas/requirements-daily.txt`. Do not alter the sibling or Morning Briefing runtime. Run the daily tests with `.venv-daily/bin/python -W ignore::DeprecationWarning -m unittest discover -s areas -p 'test_daily*.py'`. In the archived review path only, the official Treasury monthly table was an exact-date fallback after the CSV, before FRED. The current scheduled preflight uses only FRED for the curve. A real VPS run recovered the 23/11 and 24/11 curves via curl-cffi after plain HTTPS timed out; 25/11 was not yet present. Fed H.15 stopped at 23/11 at the time of the probe. Do not relax or silently substitute an older Treasury curve.

A cold review-only rerun for the 24/11 session now produces a matching frozen market payload and evidence pair through that fallback. It was run after the delivery cutoff with diagnostic contract settings, not at 08:40, and is not dispatchable. The private Telegram origin is retained and selected on the paused job. Use it only after the approved runner is deployed and passes a real no-send publication-window run. Do not route to bare `telegram` or the list. Thanksgiving collection has not yet been exercised at 08:40 with live data; separately verify exact yield curves, official CME expiry dates, timestamped Asia and futures quotes, and authenticated calendar coverage. A checked snapshot or replay cannot clear those prerequisites.

## Reproduce this review

```sh
PY=/home/hermes/projects/morning-briefing/.venv/bin/python
PYTHONDONTWRITEBYTECODE=1 "$PY" -m unittest discover -s areas -p test_daily_release.py -v
PYTHONDONTWRITEBYTECODE=1 "$PY" areas/write_daily.py --issue 2026-11-25
```

The second command uses the real codex route on archived inputs and creates a
non-overwriting `outputs/2026-11-25/editor-review/`. It does **not** fetch current
market data or dispatch a message. The full legacy suite already has two
institutional yield-curve-format errors at the baseline; they are not daily
regressions and are not covered up by the targeted test result.
