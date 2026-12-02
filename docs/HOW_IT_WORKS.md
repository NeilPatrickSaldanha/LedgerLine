# How LedgerLine works

Last updated: 2026-11-02
Status: M1-M4 done, M5 pieces 1-3 done (plus history page and held-field reasons), piece 4 (Fix) next.

## 1. What it does

LedgerLine reads invoice PDFs and pulls out six fields: vendor, date, amount, tax, currency, category.
A rule checker (the "gate") decides if an invoice is safe to accept automatically or needs a human.
Held invoices wait on a web page where a person clicks Approve or Decline.

## 2. The flow in one picture

```
file lands in inbox/
  -> watcher.py (InboxHandler)                       waits until the file stops growing, logs it
  -> extraction/extract.py (extract_text)            PDF -> raw text, "digital" or "vision"
  -> llm/extract_invoice.py (extract_invoice)        raw text -> 6 fields with confidence + status
  -> approval/gate.py (check_gate, explain_problems) "auto_approved" or "pending" + reasons
  -> db/ledger.py (insert_invoice)                   saves the row
  -> /pending page (approval/app.py)                 human sees held invoices
  -> Approve or Decline (approve_invoice / decline_invoice)
  -> action_log table                                one line per click
```

Important: each arrow is a separate function today. Nothing chains them yet (section 9).

## 3. File map

| File | Job (one line) | Milestone |
|---|---|---|
| `watcher.py` | Watches `inbox/`, waits for a new file to stop growing, logs it | M1 |
| `extraction/extract.py` | Gets text from a PDF; falls back to the vision API for scans | M2 |
| `llm/extract_invoice.py` | Asks the model for the 6 fields, then fixes rule-breaking answers | M3 |
| `db/ledger.py` | All SQL: tables, insert, totals, approve/decline, history | M4 (+M5) |
| `approval/gate.py` | Decides auto-approve vs. hold, and writes the reasons | M5 |
| `approval/app.py` | FastAPI web app: `/pending`, `/history`, approve/decline routes | M5 |
| `test_gate.py` | 20 checks for `check_gate` and `explain_problems` | M5 |
| `test_ledger.py` | 19 checks for `db/ledger.py`, on a temp database | M4 (+M5) |
| `seed_demo.py` | Puts 4 fake pending invoices into the real database | M5 |
| `.env` | Holds `OPENAI_API_KEY`. Never committed | M2 |
| `.gitignore` | Keeps `.env`, `*.db`, `.venv/`, `inbox/`, `processed/` out of git | M1 |
| `db/ledger.db` | The SQLite database file. Made by `init_db()` | M4 |

## 4. The database

| Table | One row means |
|---|---|
| `ledger` | One invoice: its fields, `status`, `problem_fields`, `problem_reasons` |
| `field_confidence` | One field of one invoice: value, confidence, status (6 rows per invoice) |
| `action_log` | One Approve or Decline click: which invoice, what action, when |

`status` is `auto_approved`, `pending`, `approved` or `rejected`. Only `auto_approved` and `approved` count in totals.

Three rules to remember:

| Rule | Why |
|---|---|
| Money is stored in cents (`16114`, not `161.14`) | Whole numbers have no rounding errors. `to_cents()` uses `Decimal` |
| `tax_cents` NULL means "unknown". `0` means "no tax" | Guessing 0 would hide a missing tax line |
| Nothing is ever deleted | Decline sets `status = 'rejected'`. The row stays |

## 5. Worked examples (today you call each function yourself)

### A. Clean digital invoice -> auto_approved

| Step | File and function | What happens | Result |
|---|---|---|---|
| 1 | `extract.py` `extract_text` | pdfplumber finds 50+ characters | `source = "digital"` |
| 2 | `extract_invoice.py` `extract_invoice` | Model returns all 6 fields, `verified`, ~0.95 | `InvoiceExtraction` |
| 3 | `gate.py` `check_gate` | Every gated field is `verified` and >= 0.85 | `("auto_approved", [])` |
| 4 | `ledger.py` `insert_invoice` | Saves 1 `ledger` row + 6 `field_confidence` rows | Counts in totals. Never on `/pending` |

### B. Tax never mentioned (like Halden & Pryce)

| Step | File and function | What happens | Result |
|---|---|---|---|
| 1 | `extract_invoice` (prompt) | Prompt says: no explicit tax statement -> `missing` | `tax = None, 0.0, "missing"` |
| 2 | `_guard_unsubstantiated_zero_tax` | If the model said `"0"` anyway and the text has no tax word, it is forced to `missing` | Safety net |
| 3 | `check_gate` | `status == "missing"` is a problem | `("pending", ["tax"])` |
| 4 | `explain_problems` | Rule 1: missing | `"Tax: not found on the document"` |
| 5 | `insert_invoice` | `tax_cents` is NULL, reasons saved | Row is `pending` |
| 6 | `app.py` `pending` | `build_field_cell` paints the tax cell light red, shows "unknown" | Reason shown in "Why held" |

### C. "Not HST registered" (like Kowalczyk)

| Step | File and function | What happens | Result |
|---|---|---|---|
| 1 | `extract_invoice` (prompt) | The text explicitly says there is no tax | `tax = "0", "verified"` |
| 2 | `_guard_unsubstantiated_zero_tax` | Text contains "HST" and "registered", so the guard does nothing | `"0"` is kept |
| 3 | `check_gate` | `verified` and high confidence | Passes |
| 4 | `insert_invoice` | `tax_cents = 0` | Real zero, not unknown |

Why it differs from B: in B the document is silent, so tax is unknown (NULL).
In C the document says "no tax", so tax is a known 0.

### D. No currency printed, billed in Canada

The model guesses CAD from context, so `currency.status = "interpretation"`.
`check_gate` has a special case for this. CAD passes only if all are true:
`has_canadian_evidence(text)` (finds HST, GST, QST or an `RT0001`-style number),
`not has_us_evidence(text)` (no "USA", "United States", or `TX 78702`-style ZIP),
and confidence >= `CURRENCY_EVIDENCE_FLOOR` (0.5).

| Case | `has_canadian_evidence` | `has_us_evidence` | Gate result | Reason saved |
|---|---|---|---|---|
| Vendor charges HST, conf 0.6 | True | False | Passes | none |
| No tax number at all | False | False | Held: `currency` | `"Currency: guessed CAD, no Canadian tax number found"` |
| US address in text | any | True | Held: `currency` | `"Currency: guessed CAD, but the text looks American"` |

Any other guessed currency (like USD) is always held: `"Currency: guessed USD, not printed on the document"`.

### E. Scanned photo

| Step | File and function | What happens | Result |
|---|---|---|---|
| 1 | `_extract_digital_text` | pdfplumber finds under 50 characters | Too little text |
| 2 | `_render_pdf_to_images` | pymupdf turns each page into a PNG at 200 DPI | Images |
| 3 | `_extract_via_vision` | Sends the images to `gpt-4o`, asks for the text | `source = "vision"` |
| 4 | `extract_invoice` | Adds `_VISION_CAVEAT` to the prompt: lower confidence, distrust digits | More `interpretation`, lower scores |
| 5 | `insert_invoice` | `extraction_source = "vision"` | Saved with the source |

### F. A human clicks Approve

| Step | File and function | What happens | Result |
|---|---|---|---|
| 1 | Browser | The form sends `POST /approve/7` | Request to the app |
| 2 | `app.py` `approve` | FastAPI turns `"7"` into the int `7` (not a number -> error 422) | Calls `approve_invoice(7)` |
| 3 | `ledger.py` `_set_status_and_log` | `UPDATE ledger SET status = 'approved' WHERE ledger_id = 7 AND status = 'pending'` | 1 row changed |
| 4 | same function | `INSERT INTO action_log (ledger_id, action)`, in the same transaction | Log line written |
| 5 | `app.py` `approve` | `RedirectResponse("/pending?msg=approved", 303)` | Green "Approved!" box |

Double-click: the second UPDATE finds no `pending` row, so `cursor.rowcount == 0`, no log line, redirect to `?msg=already_handled` (grey box).

## 6. Who decides what

| The model estimates | Code decides |
|---|---|
| Each field's `value` | `check_gate`: auto-approve or hold (`gate.py`) |
| `confidence` (0.0 to 1.0) | `explain_problems`: the reason text (`gate.py`) |
| `status`: verified / interpretation / missing | `_enforce_confidence_rules`: missing -> None and 0.0; interpretation capped at 0.9; clamp to 0-1 |
| `category` from a fixed list | `_guard_unsubstantiated_zero_tax`: "0" tax with no tax word -> missing |
| | `approve_invoice` / `decline_invoice`: only `pending` rows can change |

## 7. Key settings

| Setting | File | Value | Meaning |
|---|---|---|---|
| `THRESHOLD` | `approval/gate.py` | 0.85 | Below this, a field is held |
| `CURRENCY_EVIDENCE_FLOOR` | `approval/gate.py` | 0.5 | Minimum confidence for a guessed CAD |
| `INTERPRETATION_CONFIDENCE_CAP` | `llm/extract_invoice.py` | 0.9 | Max confidence for a guessed value |
| `MIN_TEXT_LENGTH` | `extraction/extract.py` | 50 | Fewer characters -> use vision |
| `RENDER_DPI` | `extraction/extract.py` | 200 | Image sharpness for vision |
| `X_TOLERANCE` (`x_tolerance`) | `extraction/extract.py` | 5 | How far apart letters can be and still join into one word |
| `temperature` | `llm/extract_invoice.py` | 0 | Same input -> (nearly) same answer |

## 8. How to run it

```bash
source .venv/bin/activate                      # use the project's Python and libraries
python -m uvicorn approval.app:app --reload    # web app at http://127.0.0.1:8000/pending
python test_gate.py                            # gate checks
python test_ledger.py                          # database checks (temp db, safe)
python seed_demo.py                            # 4 fake pending invoices into the real db
python watcher.py                              # watch inbox/ (only logs for now)
```

Schema changed (new column or table)? `rm db/ledger.db`, then restart. `CREATE TABLE IF NOT EXISTS` never adds columns
to an old table. Warning: this deletes every saved invoice.

## 9. Not built yet

| Missing | Milestone |
|---|---|
| Audit log of field edits (`action_log` only records Approve/Decline) | M7 |
| A page for the totals (`totals_by_vendor`, `_by_month`, `_by_category` have no page) | M7 |
| CSV export | M7 |
| Local timezone display (times show as raw UTC, like `2026-11-02T14:03:22.123Z`) | M7 |
| Login, and schema migrations (today: delete the db) | M7 |

## 9b. Automatic pipeline (built)

**Flow:** a PDF lands in `inbox/` -> `watcher.py` waits until the file stops growing -> `pipeline.process_file` runs `extract_text` -> `extract_invoice` -> `decide` -> `insert_invoice` -> the file moves to `processed/`. If anything breaks, the file moves to `failed/` and the watcher keeps running. Non-PDFs go to `failed/`; hidden files are ignored.

**Decision (`approval/decide.py`):** first the old gate (`check_gate`). If it passes, the 5 auto rules (`approval/auto_rules.py`) must all pass too, otherwise the invoice goes to the pending page with every reason listed:

1. **Digital only:** scans and photos always need a human.
2. **Source check:** vendor, date, amount, tax, currency and subtotal must each have a `source_quote` found in the PDF text (case and spacing ignored). For amount, tax and subtotal the value must also appear inside the quote.
3. **Math:** subtotal + tax must equal amount.
4. **Own name:** the vendor must not be your own business (`OWN_BUSINESS_NAMES`).
5. **Known vendor:** a human must have approved this vendor before. `auto_approved` rows do not count.

**Config switch (`config.py`):** `AUTO_APPROVE_ENABLED = False` sends everything to a human.

**Duplicate protection:** before any extraction, `process_file` computes the SHA-256 fingerprint of the file's bytes and saves it in `ledger.file_hash`. If the same fingerprint is already in the ledger, the new copy goes to `duplicates/`, no text extraction or API call happens, and no row is added. The summary line reads `DUPLICATE of #<id> (<status>)`. Only byte-identical files match; a re-scanned or re-saved PDF is a different file. Rows saved without a hash (older rows) never match.

**Look and feel:** all pages are built with `page()` in `approval/ui.py`. It adds the top bar (LedgerLine, Pending with a count badge, History), the message banner and all the CSS. To add a page, build your own HTML body (escape every database value) and return `page(title, active_tab, body_html, message)`. Colors are CSS variables at the top of `PAGE_STYLE`, so they change in one place. Times are stored in UTC and shown in `DISPLAY_TIMEZONE` (set in `config.py`) by `local_time()`.

**Fix page:** each pending card has a blue Fix button (`GET /fix/{id}`). The form shows vendor, date, amount, tax, currency and category with the current values (tax blank = unknown, category is a dropdown). Save (`POST /fix/{id}`) runs `validate_fix_form` (`approval/fix_form.py`); on errors the form comes back with the typed values and a red message under each bad box. On success `fix_invoice` (`db/ledger.py`) updates only the changed fields in one transaction: the ledger column and the `field_confidence` row (confidence 1.0, status verified), `min_confidence`, and it removes that field from `problem_fields` and its line from `problem_reasons`. It writes one `action_log` row with action `fixed` and details like `amount: 100.00 -> 150.00`. Fix never approves or rejects: the invoice stays pending and you still press Approve. Needs the `python-multipart` library (installed in the venv).

**Invoice links:** `process_file` works out the final path in `processed/` before saving the row and stores it (relative to the project root) in `ledger.stored_path`. Pending cards ("View invoice") and history vendor names link to `GET /file/{id}`, which opens the PDF in a new tab. The browser only sends an id; the server looks up the path and `resolve_invoice_file` (`approval/files.py`) refuses anything whose real path is not inside `processed/` (`../.env`, `/etc/passwd`, symlinks), showing a "File not found" page instead.

**Evals:** `python3 run_evals.py <pdf_folder>` runs every PDF listed in `evals/answers.csv` through `extract_text` -> `extract_invoice` -> `decide(..., assume_known_vendor=True)`. It never touches the real database, `inbox/`, `processed/` or `failed/`, and it costs API calls. It scores vendor, date, amount (in cents), tax and currency with the pure functions in `evals/compare.py`, then puts each doc in a bucket: **good** (all right, would auto-approve), **safe** (all right, held), **caught** (something wrong, held), **MISSED** (something wrong, would auto-approve: the dangerous one) or **error**. Results are saved to `evals/results.json` (git-ignored) and the report to `evals/report.txt`. `--reuse` skips the API and re-scores the saved results, so you can change rules for free. A notes cell starting with `AMBIGUOUS_DATE` also accepts the date with day and month swapped.

**Injection test:** `python3 run_evals.py --inject` proves the safety checks catch wrong values. It reads `evals/results.json` (no API calls), keeps only digital docs that would auto-approve as they are, and corrupts ONE field on purpose with `evals/inject.py` (confidence 1.0, status verified, like a confidently wrong model). If `decide` now holds the invoice, the corruption was **caught**; if it still auto-approves, it was **MISSED**, which is a gap in the rules. The report (counts per injection, every MISSED combination, and the reasons that caught each one) goes to the screen and `evals/injection_report.txt`. It only reports gaps; it never fixes them.

## 10. Glossary

| Term | Meaning |
|---|---|
| Route | A URL plus a function that answers it, like `@app.get("/pending")` |
| GET vs POST | GET reads a page. POST changes something (Approve uses POST) |
| Transaction | Several SQL steps that all happen or none do (`with conn:`) |
| NULL | SQL's "no value / unknown". Not the same as 0 or "" |
| Confidence | The model's own 0.0-1.0 guess of how sure it is |
| Gate | `check_gate`: the code rule that holds risky invoices |
| Escape | `html.escape()` turns `<` into `&lt;` so database text cannot run as HTML |
| Redirect | The server says "go to this other URL" (303 after a POST) |
| Stub | A fake stand-in for testing, like passing your own `client` to `extract_invoice` |
| venv | A private folder of Python and libraries just for this project (`.venv/`) |
