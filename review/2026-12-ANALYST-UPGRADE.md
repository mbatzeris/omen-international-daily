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
- **Έκδοση B — gpt-6.2-sol / openai-codex / high:** **PENDING**
- Tokens: δεν εκτίθενται από το transport (`hermes -z`); καταγράφεται χρόνος και αριθμός κλήσεων.

## 5. Προϋπάρχοντα σφάλματα (όχι από αυτό το branch)

Στο base `82d16ee`:

```
ERROR: test_real_accepted_edition_renders_tables_not_pipe_text (test_institutional_pdf)
ERROR: test_renders_nine_section_synthetic_preview_with_brand_and_charts (test_institutional_pdf)
Ran 179 tests — FAILED (errors=2, skipped=1)
```

Είναι η παλιά institutional ροή (26/10) και αποτυγχάνουν πανομοιότυπα και στο `main`.

## 6. Λίστα ελέγχου Βήματος 10 (review έκδοση 2026-12-04)

- [ ] `news.json`: ≥1 item για το κλείσιμο της Wall Street της προηγούμενης συνεδρίασης.
- [ ] `editor-prompt.txt`: NEWS block με περιλήψεις.
- [ ] PDF: ελληνική πρόταση αιτίας με πηγή σε παρένθεση.
- [ ] PDF: καμία «δεν συμφωνεί»/«αντίφαση» χωρίς κοινή εξήγηση.
- [ ] PDF: κανένας αγγλικός τίτλος μέσα σε ελληνικό κείμενο.
- [ ] PDF: ≥3 αριθμοί inline στα κείμενα ΗΠΑ/Ευρώπης.
- [ ] `check_pdf.py`: CHECK OK.

Αποτελέσματα: **PENDING** (η δοκιμαστική έκδοση τρέχει· τα artifacts θα μπουν στο
`review/2026-12-04/`).

## 7. Τι δεν ολοκληρώθηκε

- (θα συμπληρωθεί μετά τη δοκιμαστική έκδοση)
