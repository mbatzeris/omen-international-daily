# Morning Briefing PDF presentation overlay — International Markets

## Language
The finished report is written in native business Greek (high-register modern δημοτική; standard Greek financial-market terminology): Greek body prose with Greek number style (7.720,39; −0,30%; μ.β.; dates 29/10). Inside markdown data tables ONLY, use machine-readable renderer format instead (7720.39; -0.30%; +12.78%; ISO dates 2026-10-29) exactly as the gated renderer requires — the PDF layer renders Greek typography. Tickers/sources stay in English. No provider names (Yahoo, FRED, Bloomberg, CME, Reuters) in body text or tables — only in `Source:` lines. Section headings must still start with `## 1.` … `## 9.` numerals so the gated renderer validates.

This is **not** the research prompt. The active user-approved source is `institutional-market-report-v2.md`; the original WhatsApp message is preserved separately as archived `v1`. This overlay controls layout, validation and publication only. Never silently weaken or delete source requirements. If a required observation is unavailable, stop the run and report the gap; do not fill a cell with `N/A`, a placeholder, an old price or an invented value.

## House style
- A4 portrait; use the approved Athens Morning Briefing's Omen Finance wordmark artwork, navy/cream/gold palette, serif headings and sans-serif numerals, generous margins and unobtrusive page chrome. Use the existing `resources/omen-wordmark-athens.png` reference crop until an original vector asset is available. This overlay changes presentation, **not** the source prompt.
- Cover: report date, session(s) covered, publication cutoff and primary market catalyst; short opening thesis in a shaded callout, followed by 3–4 takeaway cards. The page footer includes report identity, observation policy and page number.
- Interior: numbered section kicker + readable title + hairline; keep each heading together. Use alternate pale rows, navy table heads, right-aligned figures, directional colour plus sign, and a source/cutoff line immediately below **each** table/chart. Never encode direction in colour alone. A chart is labelled with source, units, observation date and comparison basis.

## Fixed nine-section mapping
1. Opening Bell: thesis and 3–4 takeaways on the cover; no decorative numbers.
2. Core assets: the six exact indices in Table 2.1. Group U.S. and Europe under dated close/session labels. Show price to two decimal places, daily change and YTD to two decimal places, and a weekly-change column **only on Fridays**. Do not put a full timestamp in every cell; group common times above the table and preserve exact source times in the audit packet. Derive YTD from the last trading close of the prior calendar year, checking the frozen current quote and its source. Never mix intraday prices with closing prices in a table labelled a market close.
3. U.S.: approximately 250-word analysis; breadth and volume in a compact evidence strip, S&P daily closes as a weekday series, all 11 GICS sectors in a diverging horizontal chart, then four distinct sourced insight cards with event/implication.
4. Europe: approximately 250-word analysis; Euro STOXX 50 weekday close series, all 10 requested sector returns, then four Europe-specific sourced insight cards.
5. Commodities and FX: two short, separately sourced tables (5.1 and 5.2), with unit, close, daily move and Friday weekly move when applicable; group observation date/time and explain the comparison basis. The source prompt does not enumerate every row in these two tables, so require a source-backed asset roster in the research packet rather than guessing extra required instruments.
6. Treasury/Fed: one dual-date curve with exactly 3M, 2Y, 5Y, 10Y and 30Y for the Report Date and one month prior; use a logarithmic maturity axis or equivalent readable short-end spacing, label both dated lines and the source. Add observed 10–2 spread and sourced IG/HY spread narrative. Include a dot plot only when a new FOMC dot plot was released in that report week; otherwise omit it without an empty placeholder.
7. Economic indicators: compact table with event, period, previous, consensus, actual, unit and source; no unverified consensus or blank cells.
8. Strategist's Edge: one structural theme; distinguish measured market size from a scenario or estimate and cite the dated source.
9. Outlook: forward-looking conditions and next-session watch points; separate scenarios from known facts.

## Publication gates
- The Report Date is an actually completed session; every price in a close table is a dated close. Friday triggers the full weekly review and weekly columns; other days do not. If the data is still intraday, issue neither a "close" report nor a falsely complete PDF.
- Every specified row, sector count, chart series, insight and required table must be complete and independently source-auditable. A source line with a plausible provider name is not proof of access; store retrieval URLs, timestamps, raw observations and any conflicting readings. Fail closed on gaps.
- Extract PDF text and inspect every rendered page (cover, all price matrices, both region charts, curve, last page). Verify headings, row counts, two-place index display, no clipped blocks or missing glyphs, and live hyperlink targets before release.
- **Issuer:** the finished report carries the Omen Finance name and the approved wordmark. Never print another issuer name or imply any relationship with one.
