"""Manual test cases for db/ledger.py. Run with: python test_ledger.py

Uses a temporary database file so the real ledger.db is never touched.
"""

import os
import sqlite3
import tempfile

from db.ledger import (
    find_invoice_by_hash,
    fix_invoice,
    approve_invoice,
    decline_invoice,
    get_action_history,
    get_last_action,
    get_pending_invoices,
    get_stored_path,
    init_db,
    insert_invoice,
    to_cents,
    totals_by_vendor,
    unknown_tax_count,
)
from llm.extract_invoice import CategoryFieldValue, FieldValue, InvoiceExtraction


def good_field(value):
    # A field that was read directly from the document with high confidence.
    # source_quote is "" because these tests do not check quotes.
    return FieldValue(value=value, confidence=0.95, status="verified", source_quote="")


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
    tax=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)

kowalczyk_extraction = InvoiceExtraction(
    vendor=good_field("Kowalczyk"),
    date=good_field("2026-02-05"),
    amount=good_field("387.50"),
    tax=good_field("0"),
    currency=good_field("CAD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)

harbour_grill_extraction = InvoiceExtraction(
    vendor=good_field("Harbour Grill"),
    date=good_field("2026-03-01"),
    amount=good_field("161.14"),
    tax=good_field("18.54"),
    currency=good_field("CAD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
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
bad_vendor_field = FieldValue.model_construct(value="Bad Vendor", confidence=0.9, status="bogus", source_quote="")

bad_extraction = InvoiceExtraction(
    vendor=bad_vendor_field,
    date=good_field("2026-04-01"),
    amount=good_field("100.00"),
    tax=good_field("10.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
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


# Insert one more pending invoice, this time with problem_fields set, so we
# can check that problem_fields and get_pending_invoices work correctly.
problem_extraction = InvoiceExtraction(
    vendor=good_field("Problem Co"),
    date=good_field("2026-05-01"),
    amount=FieldValue(value="500.00", confidence=0.5, status="verified", source_quote=""),
    tax=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
insert_invoice(
    problem_extraction,
    "problem_test.pdf",
    "digital",
    "pending",
    db_path,
    problem_fields=["amount", "tax"],
)


# Check 7: problem_fields is saved as comma-separated text, and defaults to
# an empty string when no problem_fields list is given.
conn = sqlite3.connect(db_path)
problem_row = conn.execute(
    "SELECT problem_fields FROM ledger WHERE source_file = ?", ("problem_test.pdf",)
).fetchone()
halden_row = conn.execute(
    "SELECT problem_fields FROM ledger WHERE source_file = ?", ("halden.pdf",)
).fetchone()
conn.close()

check_7_passed = True
if problem_row[0] != "amount,tax":
    check_7_passed = False
if halden_row[0] != "":
    check_7_passed = False
show_check(7, "problem_fields is saved and read back correctly", check_7_passed)


# Check 7b: problem_reasons is saved one reason per line and comes back
# from get_pending_invoices. Older calls without it (like halden.pdf) save
# an empty string.
reasons_extraction = InvoiceExtraction(
    vendor=good_field("Reasons Co"),
    date=good_field("2026-05-02"),
    amount=FieldValue(value="60.00", confidence=0.8, status="verified", source_quote=""),
    tax=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
insert_invoice(
    reasons_extraction,
    "reasons_test.pdf",
    "digital",
    "pending",
    db_path,
    problem_fields=["amount", "tax"],
    problem_reasons=["Amount: only 80% sure (needs 85%)", "Tax: not found on the document"],
)

reasons_by_source_file = {}
for invoice in get_pending_invoices(db_path):
    reasons_by_source_file[invoice["source_file"]] = invoice["problem_reasons"]

check_7b_passed = True
if reasons_by_source_file.get("reasons_test.pdf") != (
    "Amount: only 80% sure (needs 85%)\nTax: not found on the document"
):
    check_7b_passed = False
if reasons_by_source_file.get("halden.pdf") != "":
    check_7b_passed = False
show_check("7b", "problem_reasons is saved and read back, old calls still work", check_7b_passed)


# Check 8: get_pending_invoices returns only the pending rows, and each one
# has a "fields" dict filled in with all six fields.
pending_invoices = get_pending_invoices(db_path)

pending_source_files = []
for invoice in pending_invoices:
    pending_source_files.append(invoice["source_file"])

expected_pending_source_files = ["halden.pdf", "problem_test.pdf", "reasons_test.pdf"]

check_8_passed = sorted(pending_source_files) == sorted(expected_pending_source_files)

expected_field_names = ["amount", "category", "currency", "date", "tax", "vendor"]
for invoice in pending_invoices:
    fields = invoice["fields"]
    if sorted(fields.keys()) != expected_field_names:
        check_8_passed = False
    for field_name in fields:
        field_info = fields[field_name]
        if "value" not in field_info:
            check_8_passed = False
        if "confidence" not in field_info:
            check_8_passed = False
        if "status" not in field_info:
            check_8_passed = False

show_check(8, "get_pending_invoices returns pending rows with fields filled in", check_8_passed)


# Check 9: get_pending_invoices returns the oldest pending invoice first.
# Insert two more pending invoices, one right after the other, and check
# that the one inserted first comes back first.
first_pending_extraction = InvoiceExtraction(
    vendor=good_field("First In Line"),
    date=good_field("2026-06-01"),
    amount=good_field("10.00"),
    tax=good_field("1.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
second_pending_extraction = InvoiceExtraction(
    vendor=good_field("Second In Line"),
    date=good_field("2026-06-02"),
    amount=good_field("20.00"),
    tax=good_field("2.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)

insert_invoice(first_pending_extraction, "order_test_first.pdf", "digital", "pending", db_path)
insert_invoice(second_pending_extraction, "order_test_second.pdf", "digital", "pending", db_path)

pending_invoices_for_order = get_pending_invoices(db_path)

# Find where each of our two test invoices landed in the returned list.
first_position = None
second_position = None
position = 0
for invoice in pending_invoices_for_order:
    if invoice["source_file"] == "order_test_first.pdf":
        first_position = position
    if invoice["source_file"] == "order_test_second.pdf":
        second_position = position
    position += 1

check_9_passed = True
if first_position is None or second_position is None:
    check_9_passed = False
elif first_position > second_position:
    check_9_passed = False
show_check(9, "get_pending_invoices returns oldest first", check_9_passed)


def get_status(ledger_id):
    # Read one invoice's status straight from the database.
    conn = sqlite3.connect(db_path)
    status = conn.execute("SELECT status FROM ledger WHERE ledger_id = ?", (ledger_id,)).fetchone()[0]
    conn.close()
    return status


def get_action_log_rows():
    # Read every action_log line as (ledger_id, action), oldest first.
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT ledger_id, action FROM action_log ORDER BY log_id").fetchall()
    conn.close()
    return rows


# Check 10: get_last_action returns None while the action log is empty.
check_10_passed = get_last_action(db_path) is None
show_check(10, "get_last_action returns None when the log is empty", check_10_passed)


# Two fresh pending invoices: one to approve, one to decline.
approve_me_extraction = InvoiceExtraction(
    vendor=good_field("Approve Me Ltd"),
    date=good_field("2026-07-01"),
    amount=good_field("50.00"),
    tax=good_field("5.00"),
    currency=good_field("CAD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
decline_me_extraction = InvoiceExtraction(
    vendor=good_field("Decline Me Ltd"),
    date=good_field("2026-07-02"),
    amount=good_field("75.00"),
    tax=good_field("7.50"),
    currency=good_field("CAD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
approve_me_id = insert_invoice(approve_me_extraction, "approve_me.pdf", "digital", "pending", db_path)
decline_me_id = insert_invoice(decline_me_extraction, "decline_me.pdf", "digital", "pending", db_path)


# Check 11: approving a pending invoice returns True, sets status to
# 'approved', and writes exactly 1 action_log line.
approve_result = approve_invoice(approve_me_id, db_path)
check_11_passed = True
if approve_result is not True:
    check_11_passed = False
if get_status(approve_me_id) != "approved":
    check_11_passed = False
if get_action_log_rows() != [(approve_me_id, "approved")]:
    check_11_passed = False
show_check(11, "approve_invoice approves a pending invoice and logs it", check_11_passed)


# Check 12: approving the same invoice again returns False, leaves the
# status alone, and adds no new log line.
approve_again_result = approve_invoice(approve_me_id, db_path)
check_12_passed = True
if approve_again_result is not False:
    check_12_passed = False
if get_status(approve_me_id) != "approved":
    check_12_passed = False
if len(get_action_log_rows()) != 1:
    check_12_passed = False
show_check(12, "approve_invoice twice does nothing the second time", check_12_passed)


# Check 13: declining a pending invoice returns True, sets status to
# 'rejected', and writes a 'rejected' log line. The row is not deleted.
decline_result = decline_invoice(decline_me_id, db_path)
check_13_passed = True
if decline_result is not True:
    check_13_passed = False
if get_status(decline_me_id) != "rejected":
    check_13_passed = False
if (decline_me_id, "rejected") not in get_action_log_rows():
    check_13_passed = False
show_check(13, "decline_invoice rejects a pending invoice and logs it", check_13_passed)


# Check 14: approving a rejected invoice returns False and it stays rejected.
approve_rejected_result = approve_invoice(decline_me_id, db_path)
check_14_passed = True
if approve_rejected_result is not False:
    check_14_passed = False
if get_status(decline_me_id) != "rejected":
    check_14_passed = False
if len(get_action_log_rows()) != 2:
    check_14_passed = False
show_check(14, "approve_invoice on a rejected invoice does nothing", check_14_passed)


# Check 15: get_last_action returns the newest action, which is the decline.
last_action = get_last_action(db_path)
check_15_passed = True
if last_action is None:
    check_15_passed = False
else:
    if last_action["vendor"] != "Decline Me Ltd":
        check_15_passed = False
    if last_action["amount_cents"] != 7500:
        check_15_passed = False
    if last_action["currency"] != "CAD":
        check_15_passed = False
    if last_action["action"] != "rejected":
        check_15_passed = False
    if not last_action["created_at"]:
        check_15_passed = False
show_check(15, "get_last_action returns the newest action", check_15_passed)


# Check 16: the approved invoice counts in totals_by_vendor, the rejected
# one does not.
vendor_names_after_actions = []
for row in totals_by_vendor(db_path):
    vendor_names_after_actions.append(row["vendor"])

check_16_passed = True
if "Approve Me Ltd" not in vendor_names_after_actions:
    check_16_passed = False
if "Decline Me Ltd" in vendor_names_after_actions:
    check_16_passed = False
show_check(16, "totals_by_vendor counts approved, skips rejected", check_16_passed)


# Clean up the temporary database file.
os.remove(db_path)


# For the history checks, start over with a second fresh database so the
# action log is empty again.
history_db_fd, history_db_path = tempfile.mkstemp(suffix=".db")
os.close(history_db_fd)
init_db(history_db_path)


# Check 17: get_action_history returns an empty list when the log is empty.
check_17_passed = get_action_history(history_db_path) == []
show_check(17, "get_action_history returns an empty list when the log is empty", check_17_passed)


# Approve one invoice, then decline another.
history_approve_id = insert_invoice(
    approve_me_extraction, "history_approve.pdf", "digital", "pending", history_db_path
)
history_decline_id = insert_invoice(
    decline_me_extraction, "history_decline.pdf", "digital", "pending", history_db_path
)
approve_invoice(history_approve_id, history_db_path)
decline_invoice(history_decline_id, history_db_path)


# Check 18: get_action_history returns both actions, newest first, so the
# decline comes before the approve.
action_history = get_action_history(history_db_path)
check_18_passed = True
if len(action_history) != 2:
    check_18_passed = False
else:
    newest = action_history[0]
    oldest = action_history[1]
    if newest["ledger_id"] != history_decline_id:
        check_18_passed = False
    if newest["vendor"] != "Decline Me Ltd" or newest["action"] != "rejected":
        check_18_passed = False
    if oldest["ledger_id"] != history_approve_id:
        check_18_passed = False
    if oldest["vendor"] != "Approve Me Ltd" or oldest["action"] != "approved":
        check_18_passed = False
show_check(18, "get_action_history returns 2 actions, newest first", check_18_passed)


# Check 19: a saved hash can be found again.
hash_ledger_id = insert_invoice(
    first_pending_extraction, "hash_me.pdf", "digital", "pending",
    db_path=history_db_path, file_hash="abc123",
)
found = find_invoice_by_hash("abc123", history_db_path)
check_19_passed = found == {"ledger_id": hash_ledger_id, "status": "pending"}
show_check(19, "find_invoice_by_hash finds a saved hash", check_19_passed)


# Check 20: an unknown hash returns None.
check_20_passed = find_invoice_by_hash("nope", history_db_path) is None
show_check(20, "find_invoice_by_hash returns None for an unknown hash", check_20_passed)


# Check 21: insert_invoice without a hash still works, and that row never
# matches a hash search (its hash is NULL).
no_hash_id = insert_invoice(
    first_pending_extraction, "no_hash.pdf", "digital", "pending", db_path=history_db_path
)
check_21_passed = no_hash_id > 0 and find_invoice_by_hash("", history_db_path) is None
show_check(21, "insert_invoice works without a hash; NULL hash never matches", check_21_passed)


# For the fix checks, use a third fresh database.
fix_db_fd, fix_db_path = tempfile.mkstemp(suffix=".db")
os.close(fix_db_fd)
init_db(fix_db_path)

# An invoice held because of its amount and tax, plus one other reason that
# is not about a single field.
fix_extraction = InvoiceExtraction(
    vendor=good_field("Acme"),
    date=good_field("2026-01-15"),
    amount=FieldValue(value="100.00", confidence=0.5, status="verified", source_quote=""),
    tax=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
    currency=good_field("USD"),
    category=good_category(),
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
fix_id = insert_invoice(
    fix_extraction, "fix_me.pdf", "digital", "pending", db_path=fix_db_path,
    problem_fields=["amount", "tax"],
    problem_reasons=["Amount: only 50% sure (needs 85%)", "Tax: not found on the document", "New vendor: first invoice always needs a human check"],
)

# The values the person typed: amount and vendor changed, the rest the same.
fix_values = {
    "vendor": "Beta", "date": "2026-01-15", "amount": "150.00",
    "tax": None, "currency": "USD", "category": "software",
}
fix_result = fix_invoice(fix_id, fix_values, fix_db_path)

# A small helper to read rows back from the fix database.
fix_conn = sqlite3.connect(fix_db_path)
fix_conn.row_factory = sqlite3.Row
ledger_row = fix_conn.execute("SELECT * FROM ledger WHERE ledger_id = ?", (fix_id,)).fetchone()
amount_conf_row = fix_conn.execute(
    "SELECT * FROM field_confidence WHERE ledger_id = ? AND field_name = 'amount'", (fix_id,)
).fetchone()
vendor_conf_row = fix_conn.execute(
    "SELECT * FROM field_confidence WHERE ledger_id = ? AND field_name = 'vendor'", (fix_id,)
).fetchone()


# Check 22: fix_invoice updates the ledger and field_confidence, and the
# invoice stays pending.
check_22_passed = True
if fix_result is not True:
    check_22_passed = False
if ledger_row["amount_cents"] != 15000 or ledger_row["vendor"] != "Beta":
    check_22_passed = False
if ledger_row["status"] != "pending":
    check_22_passed = False
if amount_conf_row["value"] != "150.00" or amount_conf_row["confidence"] != 1.0 or amount_conf_row["status"] != "verified":
    check_22_passed = False
if vendor_conf_row["value"] != "Beta" or vendor_conf_row["confidence"] != 1.0:
    check_22_passed = False
show_check(22, "fix_invoice updates ledger and field_confidence, stays pending", check_22_passed)


# Check 23: it logs one "fixed" row with old -> new for changed fields only.
log_rows = fix_conn.execute("SELECT * FROM action_log WHERE ledger_id = ?", (fix_id,)).fetchall()
check_23_passed = len(log_rows) == 1 and log_rows[0]["action"] == "fixed"
if check_23_passed:
    if log_rows[0]["details"] != "vendor: Acme -> Beta; amount: 100.00 -> 150.00":
        check_23_passed = False
show_check(23, "fix_invoice logs old -> new for changed fields only", check_23_passed)


# Check 24: the edited field is removed from problem_fields and its reason is
# removed; other reasons stay; min_confidence is recomputed.
check_24_passed = True
if ledger_row["problem_fields"] != "tax":
    check_24_passed = False
if ledger_row["problem_reasons"] != "Tax: not found on the document\nNew vendor: first invoice always needs a human check":
    check_24_passed = False
if ledger_row["min_confidence"] != 0.0:
    check_24_passed = False
show_check(24, "fix_invoice clears the edited field's problem and reason, keeps the rest", check_24_passed)


# Check 25: unchanged values return False and write no log row.
log_count_before = fix_conn.execute("SELECT COUNT(*) FROM action_log").fetchone()[0]
same_result = fix_invoice(fix_id, fix_values, fix_db_path)
log_count_after = fix_conn.execute("SELECT COUNT(*) FROM action_log").fetchone()[0]
check_25_passed = same_result is False and log_count_before == log_count_after
show_check(25, "fix_invoice with unchanged values returns False and logs nothing", check_25_passed)


# Check 26: a non-pending invoice is not changed and not logged.
approve_invoice(fix_id, fix_db_path)
log_count_before = fix_conn.execute("SELECT COUNT(*) FROM action_log").fetchone()[0]
late_values = dict(fix_values)
late_values["vendor"] = "Gamma"
late_result = fix_invoice(fix_id, late_values, fix_db_path)
log_count_after = fix_conn.execute("SELECT COUNT(*) FROM action_log").fetchone()[0]
vendor_now = fix_conn.execute("SELECT vendor FROM ledger WHERE ledger_id = ?", (fix_id,)).fetchone()[0]
check_26_passed = late_result is False and vendor_now == "Beta" and log_count_before == log_count_after
show_check(26, "fix_invoice ignores a non-pending invoice", check_26_passed)


# Check 27: get_action_history and get_last_action carry the details text.
fixed_entries = []
for entry in get_action_history(fix_db_path):
    if entry["action"] == "fixed":
        fixed_entries.append(entry)
check_27_passed = len(fixed_entries) == 1 and fixed_entries[0]["details"] == "vendor: Acme -> Beta; amount: 100.00 -> 150.00"
show_check(27, "action history includes the details text of a fix", check_27_passed)

fix_conn.close()
os.remove(fix_db_path)


# Check 28: stored_path is saved and can be read back.
stored_id = insert_invoice(
    first_pending_extraction, "stored.pdf", "digital", "pending",
    db_path=history_db_path, stored_path="processed/stored.pdf",
)
check_28_passed = get_stored_path(stored_id, history_db_path) == "processed/stored.pdf"
show_check(28, "stored_path is saved and read back", check_28_passed)


# Check 29: insert_invoice without stored_path still works (it reads back as None),
# and an unknown invoice id also gives None.
check_29_passed = get_stored_path(no_hash_id, history_db_path) is None and get_stored_path(9999, history_db_path) is None
show_check(29, "insert_invoice without stored_path works; unknown id gives None", check_29_passed)


# Clean up the second temporary database file.
os.remove(history_db_path)


# Print a summary line at the end.
print(f"{passed_count} of {total_count} passed")
