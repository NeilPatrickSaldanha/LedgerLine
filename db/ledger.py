import logging
import sqlite3
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from llm.extract_invoice import APPROVAL_GATED_FIELDS, InvoiceExtraction

DB_PATH = Path(__file__).parent / "ledger.db"

_ALL_FIELD_NAMES = ("vendor", "date", "amount", "tax", "currency", "category")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
    ledger_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file         TEXT NOT NULL,
    extraction_source   TEXT NOT NULL CHECK (extraction_source IN ('digital', 'vision')),
    status              TEXT NOT NULL,
    vendor              TEXT,
    invoice_date        TEXT,
    amount_cents        INTEGER,
    tax_cents           INTEGER,
    currency            TEXT,
    category            TEXT,
    min_confidence      REAL NOT NULL,
    problem_fields      TEXT NOT NULL DEFAULT '',
    problem_reasons     TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS field_confidence (
    ledger_id   INTEGER NOT NULL,
    field_name  TEXT NOT NULL,
    value       TEXT,
    confidence  REAL NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('verified', 'interpretation', 'missing')),
    PRIMARY KEY (ledger_id, field_name),
    FOREIGN KEY (ledger_id) REFERENCES ledger (ledger_id)
);

CREATE TABLE IF NOT EXISTS action_log (
    log_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ledger_id   INTEGER NOT NULL,
    action      TEXT NOT NULL CHECK (action IN ('approved', 'rejected')),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (ledger_id) REFERENCES ledger (ledger_id)
);
"""


def get_connection(db_path: Path | str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path | str = DB_PATH) -> None:
    """Create the ledger and field_confidence tables if they don't exist."""
    conn = get_connection(db_path)
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()


def to_cents(value: str | None) -> int | None:
    """Convert a decimal amount string (e.g. "247.50", "1,234.56") to integer cents.

    Uses Decimal throughout to avoid float rounding error. Returns None for
    None input or a value that can't be parsed as a decimal number.
    """
    if value is None:
        return None

    cleaned = value.replace(",", "").strip()
    if not cleaned:
        return None

    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        logging.warning("to_cents could not parse value: %r", value)
        return None

    cents = (amount * 100).to_integral_value(rounding=ROUND_HALF_UP)
    return int(cents)


def insert_invoice(
    extraction: InvoiceExtraction,
    source_file: str,
    extraction_source: str,
    status: str,
    db_path: Path | str = DB_PATH,
    problem_fields: list[str] | None = None,
    problem_reasons: list[str] | None = None,
) -> int:
    """Write the ledger row and all field_confidence rows in one transaction.

    min_confidence is computed from the five approval-gated fields only
    (vendor, date, amount, tax, currency) — category is excluded.

    problem_fields is the list of field names the approval gate flagged
    (e.g. ["amount", "tax"]). It is saved as comma-separated text. If it's
    None or empty, an empty string is saved.

    problem_reasons is the matching list of plain-English reasons (e.g.
    ["Tax: not found on the document"]). It is saved one reason per line.
    If it's None or empty, an empty string is saved.

    Returns the new ledger_id.
    """
    # Turn the list of problem field names into comma-separated text.
    if problem_fields is None:
        problem_fields_text = ""
    else:
        problem_fields_text = ",".join(problem_fields)

    # Turn the list of reasons into text, one reason per line.
    if problem_reasons is None:
        problem_reasons_text = ""
    else:
        problem_reasons_text = "\n".join(problem_reasons)
    # Find the lowest confidence among the fields that need human approval.
    # category is not in APPROVAL_GATED_FIELDS, so it does not affect this.
    min_confidence = None
    for field_name in APPROVAL_GATED_FIELDS:
        field = getattr(extraction, field_name)
        if min_confidence is None or field.confidence < min_confidence:
            min_confidence = field.confidence

    # Pull out the plain values we need for the ledger row.
    vendor = extraction.vendor.value
    invoice_date = extraction.date.value
    amount_cents = to_cents(extraction.amount.value)
    tax_cents = to_cents(extraction.tax.value)
    currency = extraction.currency.value
    category = extraction.category.value

    conn = get_connection(db_path)
    try:
        # Everything inside this "with conn:" block is one transaction.
        with conn:
            # Insert the main ledger row first, so we get a ledger_id.
            cursor = conn.execute(
                """
                INSERT INTO ledger (
                    source_file, extraction_source, status,
                    vendor, invoice_date, amount_cents, tax_cents, currency, category,
                    min_confidence, problem_fields, problem_reasons
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_file,
                    extraction_source,
                    status,
                    vendor,
                    invoice_date,
                    amount_cents,
                    tax_cents,
                    currency,
                    category,
                    min_confidence,
                    problem_fields_text,
                    problem_reasons_text,
                ),
            )
            ledger_id = cursor.lastrowid

            # Insert one field_confidence row per field, one at a time.
            for field_name in _ALL_FIELD_NAMES:
                field = getattr(extraction, field_name)
                conn.execute(
                    """
                    INSERT INTO field_confidence (ledger_id, field_name, value, confidence, status)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (ledger_id, field_name, field.value, field.confidence, field.status),
                )

        return ledger_id
    finally:
        conn.close()


def totals_by_vendor(db_path: Path | str = DB_PATH) -> list[sqlite3.Row]:
    """Total amount_cents per vendor, grouped by currency."""
    conn = get_connection(db_path)
    try:
        return conn.execute(
            """
            SELECT vendor, currency, SUM(amount_cents) AS total_cents, COUNT(*) AS invoice_count
            FROM ledger
            WHERE vendor IS NOT NULL AND currency IS NOT NULL
              AND status IN ('auto_approved', 'approved')
            GROUP BY vendor, currency
            ORDER BY vendor, currency
            """
        ).fetchall()
    finally:
        conn.close()


def totals_by_month(db_path: Path | str = DB_PATH) -> list[sqlite3.Row]:
    """Total amount_cents per month (YYYY-MM, from invoice_date), grouped by currency."""
    conn = get_connection(db_path)
    try:
        return conn.execute(
            """
            SELECT substr(invoice_date, 1, 7) AS month, currency,
                   SUM(amount_cents) AS total_cents, COUNT(*) AS invoice_count
            FROM ledger
            WHERE invoice_date IS NOT NULL AND currency IS NOT NULL
              AND status IN ('auto_approved', 'approved')
            GROUP BY month, currency
            ORDER BY month, currency
            """
        ).fetchall()
    finally:
        conn.close()


def totals_by_category(db_path: Path | str = DB_PATH) -> list[sqlite3.Row]:
    """Total amount_cents per category, grouped by currency."""
    conn = get_connection(db_path)
    try:
        return conn.execute(
            """
            SELECT category, currency, SUM(amount_cents) AS total_cents, COUNT(*) AS invoice_count
            FROM ledger
            WHERE category IS NOT NULL AND currency IS NOT NULL
              AND status IN ('auto_approved', 'approved')
            GROUP BY category, currency
            ORDER BY category, currency
            """
        ).fetchall()
    finally:
        conn.close()


def unknown_tax_count(db_path: Path | str = DB_PATH) -> int:
    """Count of ledger rows where tax could not be determined (tax_cents IS NULL)."""
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT COUNT(*) AS count FROM ledger WHERE tax_cents IS NULL").fetchone()
        return row["count"]
    finally:
        conn.close()


def get_pending_invoices(db_path: Path | str = DB_PATH) -> list[dict]:
    """Get every ledger row with status 'pending', oldest first.

    Each invoice is returned as a plain dict. It has all the ledger
    columns, plus a "fields" key holding a dict keyed by field name, where
    each value is another dict with "value", "confidence", and "status".
    """
    conn = get_connection(db_path)
    try:
        # Get all the pending ledger rows, oldest first (the ones that have
        # been waiting the longest show up first).
        ledger_rows = conn.execute(
            "SELECT * FROM ledger WHERE status = ? ORDER BY created_at ASC, ledger_id ASC",
            ("pending",),
        ).fetchall()

        invoices = []

        # For each pending invoice, also load its field_confidence rows.
        for ledger_row in ledger_rows:
            invoice = dict(ledger_row)

            field_rows = conn.execute(
                "SELECT field_name, value, confidence, status FROM field_confidence WHERE ledger_id = ?",
                (ledger_row["ledger_id"],),
            ).fetchall()

            fields = {}
            for field_row in field_rows:
                fields[field_row["field_name"]] = {
                    "value": field_row["value"],
                    "confidence": field_row["confidence"],
                    "status": field_row["status"],
                }

            invoice["fields"] = fields
            invoices.append(invoice)

        return invoices
    finally:
        conn.close()


def _set_status_and_log(ledger_id: int, new_status: str, db_path: Path | str) -> bool:
    """Move a pending invoice to new_status and log it, in one transaction.

    Only touches the row if it is still 'pending'. Returns True if a row
    changed, False if the invoice was already handled (or doesn't exist).
    """
    conn = get_connection(db_path)
    try:
        # Everything inside this "with conn:" block is one transaction.
        with conn:
            cursor = conn.execute(
                "UPDATE ledger SET status = ? WHERE ledger_id = ? AND status = 'pending'",
                (new_status, ledger_id),
            )

            # If nothing changed, the invoice was already approved or
            # rejected, so don't write a log line.
            if cursor.rowcount == 0:
                return False

            conn.execute(
                "INSERT INTO action_log (ledger_id, action) VALUES (?, ?)",
                (ledger_id, new_status),
            )
            return True
    finally:
        conn.close()


def approve_invoice(ledger_id: int, db_path: Path | str = DB_PATH) -> bool:
    """Approve a pending invoice. Returns True if it changed, otherwise False."""
    return _set_status_and_log(ledger_id, "approved", db_path)


def decline_invoice(ledger_id: int, db_path: Path | str = DB_PATH) -> bool:
    """Reject a pending invoice. The row is kept, never deleted.

    Returns True if it changed, otherwise False.
    """
    return _set_status_and_log(ledger_id, "rejected", db_path)


def get_last_action(db_path: Path | str = DB_PATH) -> dict | None:
    """Get the newest approve/decline action, or None if there are none yet.

    Returns a dict with vendor, amount_cents, currency, action, created_at.
    """
    conn = get_connection(db_path)
    try:
        # Step 1: the newest line in the action log.
        log_row = conn.execute(
            "SELECT ledger_id, action, created_at FROM action_log ORDER BY log_id DESC LIMIT 1"
        ).fetchone()

        if log_row is None:
            return None

        # Step 2: look up that invoice's details in the ledger.
        ledger_row = conn.execute(
            "SELECT vendor, amount_cents, currency FROM ledger WHERE ledger_id = ?",
            (log_row["ledger_id"],),
        ).fetchone()

        return {
            "vendor": ledger_row["vendor"],
            "amount_cents": ledger_row["amount_cents"],
            "currency": ledger_row["currency"],
            "action": log_row["action"],
            "created_at": log_row["created_at"],
        }
    finally:
        conn.close()


def get_action_history(db_path: Path | str = DB_PATH) -> list[dict]:
    """Get every approve/decline action, newest first.

    Each action is a dict with log_id, ledger_id, vendor, amount_cents,
    currency, action, created_at. Returns an empty list if there are none.
    """
    conn = get_connection(db_path)
    try:
        # Step 1: every line in the action log, newest first.
        log_rows = conn.execute(
            "SELECT log_id, ledger_id, action, created_at FROM action_log ORDER BY log_id DESC"
        ).fetchall()

        history = []

        # Step 2: for each action, look up that invoice's details.
        for log_row in log_rows:
            ledger_row = conn.execute(
                "SELECT vendor, amount_cents, currency FROM ledger WHERE ledger_id = ?",
                (log_row["ledger_id"],),
            ).fetchone()

            history.append(
                {
                    "log_id": log_row["log_id"],
                    "ledger_id": log_row["ledger_id"],
                    "vendor": ledger_row["vendor"],
                    "amount_cents": ledger_row["amount_cents"],
                    "currency": ledger_row["currency"],
                    "action": log_row["action"],
                    "created_at": log_row["created_at"],
                }
            )

        return history
    finally:
        conn.close()


def vendor_was_approved(vendor: str | None, db_path: Path | str = DB_PATH) -> bool:
    """True only if a human has approved an invoice from this vendor before.

    Vendor names are compared ignoring upper/lower case and extra spaces at
    the ends. Rows with status 'auto_approved' do NOT count.
    """
    # No vendor name means there is nothing to look up.
    if vendor is None:
        return False

    # Clean up the name the same way for the search.
    cleaned = vendor.strip().lower()
    if cleaned == "":
        return False

    conn = get_connection(db_path)
    try:
        # Look for any ledger row from this vendor that a human approved.
        row = conn.execute(
            "SELECT COUNT(*) AS count FROM ledger WHERE lower(trim(vendor)) = ? AND status = 'approved'",
            (cleaned,),
        ).fetchone()
        return row["count"] > 0
    finally:
        conn.close()
