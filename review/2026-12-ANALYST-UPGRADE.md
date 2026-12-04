# Analyst upgrade — σημειώσεις εκτέλεσης (branch `ermis-analyst-upgrade`)

Βάση: `mbatzeris/omen-international-daily` `main` @ `82d16ee`. Όλη η δουλειά σε branch· **καμία
αλλαγή στο main, κανένα merge, καμία αποστολή** (email/WhatsApp/dispatch/cron/listmonk).

## 1. Tests

| Σημείο | Εντολή | Αποτέλεσμα |
|---|---|---|
| Baseline (πριν το patch) | `unittest discover -s areas -p 'test_daily*.py'` | **141 OK** (skipped=1) |
| Μετά Βήμα 1 | ίδια | 147 OK |
| Μετά Βήμα 2 | ίδια | 152 OK |
| Μετά Βήμα 3 | ίδια | 156 OK |
| Μετά Βήμα 4 | ίδια | 159 OK |
| Μετά Βήμα 6 | ίδια | 161 OK |
| Μετά Βήμα 7 | ίδια | **163 OK** (skipped=1) |
| Πλήρες, μετά Βήμα 7 | `-p 'test_*.py'` | 201 tests, **2 errors — προϋπάρχοντα** (βλ. §5) |

Το venv: χρησιμοποιήθηκε το `.venv-daily` του project (`/home/hermes/projects/international-markets-release-review/.venv-daily`).
Το venv του morning-briefing **δεν** έχει τις βιβλιοθήκες (curl_cffi, pandas-market-calendars,
reportlab, PyMuPDF) — το baseline εκεί έδωσε 128 tests με 30 errors, όλα import errors, όχι
λογικά σφάλματα.

## 2. Τι άλλαξε, βήμα-βήμα

- **Βήμα 1:** εφαρμόστηκε το patch (`git am`) + ευθυγράμμιση `daily_dispatch.EDITOR` και των
  fixtures σε `max` (το patch άλλαξε το `EFFORT` του writer αλλά όχι τον έλεγχο απόδειξης).
- **Βήμα 2:** inline `{market:…}` μέσα σε πρόταση → «(<μεταβολή>)», με πύλες ταυτότητας
  (όνομα μέσου στις 9 προηγούμενες λέξεις), κατεύθυνσης (ρήμα vs πρόσημο) και περιοχής.
- **Βήμα 3:** κωδικοί κλάδων `{market:sec-us-…}` / `{market:sec-eu-…}` (μόνο με τη λεζάντα της
  συνεδρίασης), `{market:us-nvda}` από το hero, `{econ:<slug>}` από το `econ.json` της δέσμης.
- **Βήμα 4:** Π9 επεκτάθηκε: |δείκτης| ≥ 1%, |μετοχή hero| ≥ 3%, |άκρος κλάδος| ≥ 1,5%· η
  «ανάγνωση» περιέχει πάντα `{news:<id>}` ή `{news:none}` (το `{news:none}` με items σημειώνεται
  στην απόδειξη ως `news_none_with_items` — βλ. §6).
- **Βήμα 5:** `areas/news_health.py` — πίνακας υγείας ροών (βλ. §3). Καμία ροή δεν έπιασε τον
  κανόνα αποτυχίας (status ≠ ok ή <3 items σε ≥5/10 εκδόσεις)· **δεν προστέθηκε/αφαιρέθηκε ροή**.
- **Βήμα 6:** `adp_row()` από την επίσημη ανακοίνωση ADP (PR Newswire): actual + αναθεωρημένο
  προηγούμενο· consensus από το FF feed. Fail-soft (χωρίς πηγή → χωρίς γραμμή).
- **Βήμα 7:** η τρίτη πρόταση της «ανάγνωσης» παίρνει τα ΓΕΓΟΝΟΤΑ ΤΗΣ ΗΜΕΡΑΣ (μόνο της ημέρας
  έκδοσης, χωρίς ώρες στο κείμενο).
- **Βήμα 8:** μοντέλο αμετάβλητο (`deepseek-v4.1-flash`, `EFFORT='max'`). Μετρήσεις: βλ. §4.

## 3. Υγεία ροών ειδήσεων

<!-- news-health -->
| Ροή | Εκδόσεις | ok | Parsed | Kept | <3 items | Νεότερο | Παλαιότερο |
|---|---|---|---|---|---|---|---|
| Bloomberg Markets | 3 | 3 | 60 | 25 | 1 | 04/12 08:09 | 01/12 23:45 |
| CNBC Markets | 3 | 3 | 90 | 4 | 2 | 04/12 08:03 | 01/12 07:07 |
| MarketWatch | 3 | 3 | 30 | 6 | 2 | 04/12 04:34 | 02/12 23:40 |
| Rigzone | 3 | 3 | 60 | 5 | 2 | 02/12 23:00 | 01/12 17:54 |

Σημείωση: υπάρχουν μόνο 3 πακέτα `news.json` (η ροή ειδήσεων ξεκίνησε 02/12)· ο κανόνας 5/10 δεν
μπορεί να ενεργοποιηθεί ακόμη. Το Βήμα 1 διεύρυνε τις λέξεις-κλειδιά και τα όρια ανά ροή, που
αναμένεται να αυξήσει το «Kept» — θα φανεί στα επόμενα πακέτα.

## 4. Μετρήσεις Βήματος 8

- **Έκδοση A — deepseek-v4.1-flash / opencode-go / max:** μία κλήση, **859 s**, χωρίς δεύτερη
  προσπάθεια (`ΔΙΟΡΘΩΣΗ ΑΠΑΡΑΙΤΗΤΗ` όχι στο prompt), `CHECK OK`.
- Πρώτη απόπειρα με το όριο των 480 s του transport: `TimeoutExpired` στις 480 s, κανένα artifact.
  Δηλαδή το `max` ξεπερνά το όριο και δεν χωρά στο παράθυρο 08:40–08:45.
- **Αλλαγή μοντέλου (οδηγία Μανώλη, 04/12):** editor = **Sol 6.2**, δηλ. `gpt-6.2-sol` /
  `openai-codex` / `high`. Απόκλιση από το Βήμα 8 του σχεδίου («δεν αλλάζεις μοντέλο»), ρητή οδηγία
  ιδιοκτήτη· το pin ενημερώθηκε και στο branch και στην παραγωγή (DECISIONS 04/12).
- **Έκδοση B — gpt-6.2-sol / openai-codex / high:** **177,8 s** συνολικά, με **μία διόρθωση** (η
  πρώτη απάντηση απορρίφθηκε στην ίδια πύλη ταυτότητας `us_paras` — ο κανόνας έπιασε και τους δύο
  συντάκτες), `CHECK OK`. Το `high` του Sol χωρά άνετα στο παράθυρο, σε αντίθεση με το `max` του
  DeepSeek.
- Tokens: δεν εκτίθενται από το transport (`hermes -z`); καταγράφεται χρόνος και αριθμός κλήσεων.

## 5. Προϋπάρχοντα σφάλματα (όχι από αυτό το branch)

Στο base `82d16ee`:

```
ERROR: test_real_accepted_edition_renders_tables_not_pipe_text (test_institutional_pdf)
ERROR: test_renders_nine_section_synthetic_preview_with_brand_and_charts (test_institutional_pdf)
Ran 179 tests — FAILED (errors=2, skipped=1)
```

Είναι η παλιά institutional ροή (26/10) και αποτυγχάνουν πανομοιότυπα και στο `main`.

## 6. Λίστα ελέγχου Βήματος 10 (εκδόσεις 04/12: A = DeepSeek, B = Sol)

- [x] `news.json`: ≥1 item για το κλείσιμο της Wall Street (bbg-8 «Stocks Slide as OpenAI Report
  Revives Payoff Fears: Markets Wrap», 04/12 00:25).
- [x] `editor-prompt.txt`: NEWS block με περιλήψεις (16 γραμμές με excerpt).
- [x] PDF: ελληνική πρόταση αιτίας με πηγή σε παρένθεση — A: «…Περσικό Κόλπο (Bloomberg Markets,
  04/12 01:02)» = bbg-6 «Latest Oil Market News…» (ample supplies vs Gulf)· B: «…πίεσαν τις τιμές
  του πετρελαίου (Rigzone, 03/12 23:37)» = rigzone-9 «Oil Falls as Traders Take Profits» (US
  inventories, thin trading). Και τα δύο excerpts επαληθεύτηκαν αυτούσια.
- [x] PDF: καμία «δεν συμφωνεί»/«αντίφαση» (και στις δύο εκδόσεις).
- [x] PDF: κανένας αγγλικός τίτλος μέσα σε ελληνικό κείμενο (και στις δύο).
- [x] PDF: ≥3 αριθμοί inline στα κείμενα ΗΠΑ/Ευρώπης (A: 8 σε ΗΠΑ/Ευρώπη από 20 συνολικά· B: 6 από 12).
- [x] `check_pdf.py`: `CHECK OK · 4 pages · no overflow · no overlap · disclosure present` (και στις δύο).

Artifacts: `review/2026-12-04/` (A) και `review/2026-12-04-sol/` (B) — PDF, prompt, response,
receipt, news.json.

## 6β. A/B συντάκτη (ίδια δεδομένα, ίδιο prompt)

| | A — deepseek-v4.1-flash / max | B — gpt-6.2-sol / high |
|---|---|---|
| Χρόνος | 859 s (1 κλήση) | 178 s (2 κλήσεις, μία διόρθωση) |
| Inline αριθμοί | 20 | 12 |
| Πηγή αιτίας | bbg-6 (προσφορά vs Κόλπος) | rigzone-9 (αποθέματα, υποτονική συναλλαγή) |
| Σελίδες / gate | 4 / OK | 4 / OK |
| Αγγλικοί τίτλοι, «αντίφαση» | 0, 0 | 0, 0 |

Και οι δύο πέρασαν την πύλη ταυτότητας μόνο μετά από διόρθωση — ο κανόνας «όνομα μέσου πριν από
τον κωδικό» είναι το σημείο τριβής και για τους δύο συντάκτες.

## 7. Τι δεν ολοκληρώθηκε / εκκρεμότητες

- Το όριο των 480 s του transport (`call_astra`) δεν επαρκεί για `max` effort (TimeoutExpired στο
  πρώτο run). Με Sol 6.2 `high` ο χρόνος έπεσε στα 178 s — δεν χρειάστηκε αλλαγή του ορίου.
- Οι ροές επιστρέφουν περιορισμένο βάθος (~8–24 h): 16 items συνολικά στο πακέτο 04/12. Το κλείσιμο
  της Wall Street υπάρχει (bbg-8), αλλά πιο παλιά περιστατικά μπορεί να λείπουν· ο κανόνας 5/10 της
  υγείας ροών θα κριθεί στα επόμενα πακέτα.
- Push του branch και PR για review — **χωρίς merge**, όπως ορίζει το σχέδιο.
