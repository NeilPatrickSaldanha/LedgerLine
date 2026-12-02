# LedgerLine

A local-first invoice and receipt processor that extracts fields with an LLM, checks them with code, and asks a human to approve.

## Why

Typing invoice data into a ledger by hand is slow and easy to get wrong. An LLM can read the invoice for you, but it can be wrong and still sound completely sure. LedgerLine uses the model to read, uses plain code to check its work, and keeps a person in charge of anything doubtful.

## How it works

```mermaid
flowchart TD
    A["PDF dropped into inbox/"] --> B["Watcher<br/>waits until the file is fully written"]
    B --> H{"Same file already<br/>in the ledger?"}
    H -- yes --> D["duplicates/ folder<br/>no extraction, no API cost"]
    H -- no --> C["Text extraction<br/>pdfplumber for digital PDFs<br/>GPT-4o vision for scans and photos"]
    C --> E["LLM extraction<br/>fields with confidence<br/>and a quote from the source"]
    E --> F["Code checks"]
    F -- all pass --> G["Auto-approved"]
    F -- any fail --> P["Pending"]
    P --> U["Approval page<br/>Approve, Fix, Decline"]
    G --> L[("SQLite ledger<br/>and audit log")]
    U --> L
```

**The design rule: the model estimates, code decides, a human confirms.**

## Safety layers

An invoice is only auto-approved if it passes every one of these:

- **Confidence threshold:** every key field must be at least 85% sure (a guessed currency is held unless there is clear evidence).
- **Quote check:** each field must come with a quote that really appears in the PDF text, and the value must match the quote.
- **Math check:** subtotal + tax must equal the amount.
- **Own name:** the vendor can't be your own business name.
- **New vendor:** the first invoice from a vendor is always held.
- **Ambiguous dates:** a date like 03/04/26 (day/month or month/day?) is held.
- **Scans and photos:** these always go to a human.
- **Duplicates:** the same file dropped twice is caught by its hash.
- **Audit log:** every human action (approve, fix, decline) is logged.

## Screenshots

![Pending page](docs/images/pending.png)
*The pending page: one card per invoice, with the reasons it was held.*

![History page](docs/images/history.png)
*The history page: every approve, fix and decline, newest first.*

## Results

**21 synthetic documents, partly used while building. This is not accuracy on real invoices.** The test PDFs are not in this repo.

How many fields the model got right (from `evals/report.txt`):

| Field | Correct |
|---|---|
| vendor | 21 of 21 |
| date | 21 of 21 |
| amount | 21 of 21 |
| tax | 20 of 21 |
| currency | 20 of 21 |
| Documents with every field correct | 19 of 21 |

What the checks did with each document:

| Outcome | Documents |
|---|---|
| All fields right, would auto-approve (good) | 9 |
| All fields right, held for a human (safe) | 10 |
| A field was wrong, and the checks held it (caught) | 2 |
| A field was wrong, and it would still auto-approve (MISSED) | 0 |

This eval assumes every vendor is already known. In real use a new vendor is always held, so fewer invoices would auto-approve.

Deliberate errors: take invoices that would auto-approve, change one field on purpose, and see if the checks hold it (from `evals/injection_report.txt`, 9 base documents):

| Deliberate error | Tried | Caught | Missed |
|---|---|---|---|
| amount_value_only | 9 | 9 | 0 |
| amount_fake | 9 | 9 | 0 |
| amount_swapped_to_subtotal | 9 | 9 | 0 |
| vendor_value_changed | 9 | 9 | 0 |
| vendor_is_customer | 9 | 9 | 0 |
| tax_fake | 9 | 9 | 0 |
| date_shifted | 9 | 9 | 0 |
| currency_swapped | 8 | 8 | 0 |

## Quick start

Run these from the project folder. Built and tested on Python 3.14.

```
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
cp .env.example .env
```

Open `.env` and put your OpenAI key after `OPENAI_API_KEY=`.

Then use three terminals (activate the venv in each):

```
# Terminal 1: the approval page, at http://127.0.0.1:8000/pending
python3 -m uvicorn approval.app:app --reload

# Terminal 2: the watcher
python3 watcher.py

# Terminal 3: drop a PDF into the inbox
cp path/to/your-invoice.pdf inbox/
```

The first invoice from any vendor is held, so your first PDFs will show up on the pending page.

## Run the tests

These make no API calls.

```
python3 test_gate.py
python3 test_ledger.py
python3 test_auto_rules.py
python3 test_fix_form.py
python3 test_file_access.py
python3 test_eval_compare.py
python3 test_inject.py
```

## Known limitations

Wrong-but-real dates are not caught by the automatic checks. If the model picks a date that really appears on the page but is the wrong one (for example the due date instead of the issue date), the quote and the value agree, so the checks pass. Only a human review catches this.

- Only exact duplicate files are caught. A re-saved or re-scanned copy is a different file.
- Invoices with no subtotal line always need a human.
- PDFs only. Image files (a plain .jpg or .png) are not accepted yet.
- Single user, runs locally. There is no login.
- The eval set is small and synthetic.

## Project structure

```
LedgerLine/
├── watcher.py          watches inbox/ and starts the pipeline
├── pipeline.py         one file through: hash, text, LLM, checks, save, move
├── config.py           settings: auto-approve switch, own business name, time zone
├── approval/
│   ├── app.py          the web app (pending, fix, history, file view)
│   ├── ui.py           shared page layout and styles
│   ├── gate.py         confidence threshold gate
│   ├── auto_rules.py   the extra checks for auto-approval
│   ├── decide.py       gate + checks -> auto-approved or pending
│   ├── fix_form.py     checks what you type on the Fix page
│   └── files.py        safe lookup of a stored PDF
├── extraction/         PDF to text (pdfplumber, GPT-4o vision for scans)
├── llm/                the LLM call and the field models
├── db/                 SQLite ledger code (ledger.db is created on first run)
├── evals/              answer key, compare and corruption functions, reports
├── docs/               HOW_IT_WORKS.md and screenshots
├── run_evals.py        scores the pipeline against the answer key
├── test_*.py           the tests
├── try_one.py          runs one PDF stage by stage, for inspection
└── seed_demo.py        adds fake pending invoices to the ledger
```

## More detail

See [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

## Roadmap

Phase 2: a read-only SQL chat agent over the ledger, built with MCP.
