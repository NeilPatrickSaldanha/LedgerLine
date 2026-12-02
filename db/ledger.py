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
    file_hash           TEXT,
    stored_path         TEXT,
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
    action      TEXT NOT NULL CHECK (action IN ('approved', 'rejected', 'fixed')),
    details     TEXT,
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
    file_hash: str | None = None,
    stored_path: str | None = None,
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
                    min_confidence, problem_fields, problem_reasons, file_hash, stored_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    file_hash,
                    stored_path,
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
            "SELECT ledger_id, action, details, created_at FROM action_log ORDER BY log_id DESC LIMIT 1"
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
            "details": log_row["details"],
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
            "SELECT log_id, ledger_id, action, details, created_at FROM action_log ORDER BY log_id DESC"
        ).fetchall()

        history = []

        # Step 2: for each action, look up that invoice's details.
        for log_row in log_rows:
            ledger_row = conn.execute(
                "SELECT vendor, amount_cents, currency, stored_path FROM ledger WHERE ledger_id = ?",
                (log_row["ledger_id"],),
            ).fetchone()

            history.append(
                {
                    "log_id": log_row["log_id"],
                    "ledger_id": log_row["ledger_id"],
                    "vendor": ledger_row["vendor"],
                    "amount_cents": ledger_row["amount_cents"],
                    "currency": ledger_row["currency"],
                    "stored_path": ledger_row["stored_path"],
                    "action": log_row["action"],
                    "details": log_row["details"],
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


def find_invoice_by_hash(file_hash: str | None, db_path: Path | str = DB_PATH) -> dict | None:
    """Find the first ledger row saved with this file hash.

    Returns a dict with ledger_id and status, or None if there is no match.
    Rows with a NULL hash never match.
    """
    # No hash means nothing to look up.
    if file_hash is None:
        return None

    conn = get_connection(db_path)
    try:
        # Oldest row first, so "first row" is the original copy.
        row = conn.execute(
            "SELECT ledger_id, status FROM ledger WHERE file_hash = ? ORDER BY ledger_id ASC LIMIT 1",
            (file_hash,),
        ).fetchone()

        if row is None:
            return None
        return {"ledger_id": row["ledger_id"], "status": row["status"]}
    finally:
        conn.close()


# The fields a human can correct, in the order they are logged.
EDITABLE_FIELDS = ("vendor", "date", "amount", "tax", "currency", "category")


def _cents_to_text(cents):
    # Turn integer cents into text like "100.00". None stays None.
    if cents is None:
        return None
    return f"{cents // 100}.{cents % 100:02d}"


def _show_for_log(value):
    # How a value looks in the log text. None is shown as "unknown".
    if value is None:
        return "unknown"
    return str(value)


def fix_invoice(ledger_id: int, new_values: dict, db_path: Path | str = DB_PATH) -> bool:
    """Correct values on a PENDING invoice. Does not approve or reject it.

    new_values has the keys vendor, date, amount, tax, currency, category
    (tax may be None for unknown). Only fields that really changed are
    updated. Everything happens in one transaction. Returns True if
    something was changed, False if the invoice is not pending or nothing
    changed (in both cases nothing is written).
    """
    conn = get_connection(db_path)
    try:
        # Everything inside this "with conn:" block is one transaction.
        with conn:
            # Step 1: load the invoice. It must still be pending.
            row = conn.execute("SELECT * FROM ledger WHERE ledger_id = ?", (ledger_id,)).fetchone()
            if row is None or row["status"] != "pending":
                return False

            # Step 2: the current values, in the same shape as new_values.
            # Money is compared as cents, so "100" and "100.00" are equal.
            current_cents = {"amount": row["amount_cents"], "tax": row["tax_cents"]}
            current_text = {
                "vendor": row["vendor"],
                "date": row["invoice_date"],
                "currency": row["currency"],
                "category": row["category"],
            }
            ledger_columns = {
                "vendor": "vendor",
                "date": "invoice_date",
                "currency": "currency",
                "category": "category",
            }

            # Step 3: find the fields that changed, and build the log text.
            changed_fields = []
            log_parts = []
            for field_name in EDITABLE_FIELDS:
                new_value = new_values[field_name]

                if field_name == "amount" or field_name == "tax":
                    old_shown = _cents_to_text(current_cents[field_name])
                    new_shown = _cents_to_text(to_cents(new_value))
                    is_changed = to_cents(new_value) != current_cents[field_name]
                else:
                    old_shown = current_text[field_name]
                    new_shown = new_value
                    is_changed = new_value != current_text[field_name]

                if is_changed:
                    changed_fields.append(field_name)
                    log_parts.append(f"{field_name}: {_show_for_log(old_shown)} -> {_show_for_log(new_shown)}")

            # Step 4: nothing changed means nothing is written, not even a log row.
            if len(changed_fields) == 0:
                return False

            # Step 5: update the ledger column and the field_confidence row
            # of each changed field. A human confirmed it, so confidence 1.0.
            for field_name in changed_fields:
                new_value = new_values[field_name]

                if field_name == "amount":
                    conn.execute("UPDATE ledger SET amount_cents = ? WHERE ledger_id = ?",
                                 (to_cents(new_value), ledger_id))
                elif field_name == "tax":
                    conn.execute("UPDATE ledger SET tax_cents = ? WHERE ledger_id = ?",
                                 (to_cents(new_value), ledger_id))
                else:
                    column = ledger_columns[field_name]
                    conn.execute(f"UPDATE ledger SET {column} = ? WHERE ledger_id = ?",
                                 (new_value, ledger_id))

                conn.execute(
                    "UPDATE field_confidence SET value = ?, confidence = 1.0, status = 'verified' "
                    "WHERE ledger_id = ? AND field_name = ?",
                    (new_value, ledger_id, field_name),
                )

            # Step 6: recompute min_confidence from the gated fields, the
            # same way insert_invoice does.
            min_confidence = None
            for field_name in APPROVAL_GATED_FIELDS:
                confidence_row = conn.execute(
                    "SELECT confidence FROM field_confidence WHERE ledger_id = ? AND field_name = ?",
                    (ledger_id, field_name),
                ).fetchone()
                if min_confidence is None or confidence_row["confidence"] < min_confidence:
                    min_confidence = confidence_row["confidence"]

            # Step 7: take the edited fields out of problem_fields (a
            # comma-separated list) and their lines out of problem_reasons
            # (one reason per line, starting with a label like "Amount:").
            old_problem_fields = []
            if row["problem_fields"] != "":
                old_problem_fields = row["problem_fields"].split(",")
            new_problem_fields = []
            for name in old_problem_fields:
                if name not in changed_fields:
                    new_problem_fields.append(name)

            old_reasons = []
            if row["problem_reasons"] != "":
                old_reasons = row["problem_reasons"].split("\n")
            new_reasons = []
            for reason in old_reasons:
                keep_reason = True
                for field_name in changed_fields:
                    if reason.startswith(field_name.capitalize() + ":"):
                        keep_reason = False
                if keep_reason:
                    new_reasons.append(reason)

            conn.execute(
                "UPDATE ledger SET min_confidence = ?, problem_fields = ?, problem_reasons = ? "
                "WHERE ledger_id = ?",
                (min_confidence, ",".join(new_problem_fields), "\n".join(new_reasons), ledger_id),
            )

            # Step 8: one log row saying what changed. The status is not touched.
            conn.execute(
                "INSERT INTO action_log (ledger_id, action, details) VALUES (?, 'fixed', ?)",
                (ledger_id, "; ".join(log_parts)),
            )

            return True
    finally:
        conn.close()


def get_stored_path(ledger_id: int, db_path: Path | str = DB_PATH) -> str | None:
    """The saved file path (relative to the project root) of one invoice.

    Returns None if the invoice does not exist or has no stored path.
    """
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT stored_path FROM ledger WHERE ledger_id = ?", (ledger_id,)).fetchone()
        if row is None:
            return None
        return row["stored_path"]
    finally:
        conn.close()
