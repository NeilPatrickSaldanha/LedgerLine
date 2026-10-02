"""Manual test cases for db/ledger.py. Run with: python test_ledger.py

Uses a temporary database file so the real ledger.db is never touched.
"""

import os
import sqlite3
import tempfile

from db.ledger import (
    init_db,
    insert_invoice,
    to_cents,
    totals_by_vendor,
    unknown_tax_count,
)
from llm.extract_invoice import CategoryFieldValue, FieldValue, InvoiceExtraction


def good_field(value):
    # A field that was read directly from the document with high confidence.
    return FieldValue(value=value, confidence=0.95, status="verified")


def good_category():
    return CategoryFieldValue(value="software", confidence=0.95, status="verified")


# Keep a running count of how many checks passed, out of how many ran.
passed_count = 0
total_count = 0


def show_check(check_number, description, passed):
    global passed_count, total_count

    total_count += 1
    line = f"Check {check_number} | {description}"

    if passed:
        passed_count += 1
        print(line + " | PASS")
    else:
        print(line + " | FAIL")


# Make a temporary database file. This is thrown away at the end, so the
# real ledger.db is never touched.
db_fd, db_path = tempfile.mkstemp(suffix=".db")
os.close(db_fd)
init_db(db_path)


# Check 1: to_cents converts amounts correctly.
check_1_passed = True
if to_cents("247.50") != 24750:
    check_1_passed = False
if to_cents("1,234.56") != 123456:
    check_1_passed = False
if to_cents(None) is not None:
    check_1_passed = False
if to_cents("abc") is not None:
    check_1_passed = False
if to_cents("0.1") + to_cents("0.2") != 30:
    check_1_passed = False
show_check(1, "to_cents converts amounts correctly", check_1_passed)


# Build the three invoices described in the task.
halden_extraction = InvoiceExtraction(
    vendor=good_field("Halden & Pryce Studio"),
    date=good_field("2026-01-10"),
    amount=good_field("1234.56"),
    tax=FieldValue(value=None, confidence=0.0, status="missing"),
    currency=good_field("USD"),
    category=good_category(),
)

kowalczyk_extraction = InvoiceExtraction(
    vendor=good_field("Kowalczyk"),
    date=good_field("2026-02-05"),
    amount=good_field("387.50"),
    tax=good_field("0"),
    currency=good_field("CAD"),
    category=good_category(),
)

harbour_grill_extraction = InvoiceExtraction(
    vendor=good_field("Harbour Grill"),
    date=good_field("2026-03-01"),
    amount=good_field("161.14"),
    tax=good_field("18.54"),
    currency=good_field("CAD"),
    category=good_category(),
)

insert_invoice(halden_extraction, "halden.pdf", "digital", "pending", db_path)
insert_invoice(kowalczyk_extraction, "kowalczyk.pdf", "digital", "auto_approved", db_path)
insert_invoice(harbour_grill_extraction, "harbour_grill.pdf", "digital", "auto_approved", db_path)


# Check 2: totals_by_vendor only counts approved invoices, so the pending
# Halden invoice should not show up at all.
vendor_rows = totals_by_vendor(db_path)
vendor_names = []
for row in vendor_rows:
    vendor_names.append(row["vendor"])

check_2_passed = sorted(vendor_names) == ["Harbour Grill", "Kowalczyk"]
show_check(2, "totals_by_vendor skips the pending invoice", check_2_passed)


# Check 3: unknown_tax_count counts the one invoice with missing tax.
check_3_passed = unknown_tax_count(db_path) == 1
show_check(3, "unknown_tax_count finds the missing tax", check_3_passed)


# Check 4: field_confidence has one row per field, for every invoice:
# 3 invoices x 6 fields each = 18 rows.
conn = sqlite3.connect(db_path)
field_confidence_count = conn.execute("SELECT COUNT(*) FROM field_confidence").fetchone()[0]
conn.close()

check_4_passed = field_confidence_count == 18
show_check(4, "field_confidence has 18 rows (3 invoices x 6 fields)", check_4_passed)


# Check 5: totals are grouped by currency, and the totals themselves are
# right: Kowalczyk is 387.50 CAD, Harbour Grill is 161.14 CAD.
vendor_totals = {}
for row in vendor_rows:
    vendor_totals[(row["vendor"], row["currency"])] = row["total_cents"]

expected_totals = {
    ("Kowalczyk", "CAD"): 38750,
    ("Harbour Grill", "CAD"): 16114,
}
check_5_passed = vendor_totals == expected_totals
show_check(5, "totals are grouped by currency", check_5_passed)


# Check 6: rollback. Build an invoice with a bad field status (skipping
# validation with model_construct) so the field_confidence insert fails.
# The whole transaction should undo itself, including the ledger row.
bad_vendor_field = FieldValue.model_construct(value="Bad Vendor", confidence=0.9, status="bogus")

bad_extraction = InvoiceExtraction(
    vendor=bad_vendor_field,
    date=good_field("2026-04-01"),
    amount=good_field("100.00"),
    tax=good_field("10.00"),
    currency=good_field("USD"),
    category=good_category(),
)

rollback_source_file = "rollback_test.pdf"
insert_raised_an_error = False
try:
    insert_invoice(bad_extraction, rollback_source_file, "digital", "pending", db_path)
except Exception:
    insert_raised_an_error = True

conn = sqlite3.connect(db_path)
rollback_row_count = conn.execute(
    "SELECT COUNT(*) FROM ledger WHERE source_file = ?", (rollback_source_file,)
).fetchone()[0]
conn.close()

check_6_passed = insert_raised_an_error and rollback_row_count == 0
show_check(6, "Rollback leaves no half-written invoice", check_6_passed)


# Clean up the temporary database file.
os.remove(db_path)


# Print a summary line at the end.
print(f"{passed_count} of {total_count} passed")
