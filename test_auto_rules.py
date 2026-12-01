"""Manual test cases for approval/auto_rules.py. Run with: python test_auto_rules.py"""

import os
import tempfile

from approval.auto_rules import check_auto_rules
from db.ledger import init_db, insert_invoice
from llm.extract_invoice import CategoryFieldValue, FieldValue, InvoiceExtraction

# A small fake invoice text that the good extraction quotes from.
TEXT = """Acme Corp
Invoice date: 2026-01-15
Subtotal: $100.00
Tax: $13.00
Total: $113.00 USD
"""


def field(value, quote):
    # A verified field with a quote.
    return FieldValue(value=value, confidence=0.95, status="verified", source_quote=quote)


def missing_field():
    # A field that was not found on the invoice.
    return FieldValue(value=None, confidence=0.0, status="missing", source_quote="")


def make_extraction(vendor="Acme Corp", vendor_quote="Acme Corp", amount="113.00",
                    amount_quote="$113.00", tax="13.00", subtotal=None):
    # Build a fake extraction. By default every rule passes.
    if subtotal is None:
        subtotal = field("100.00", "$100.00")
    return InvoiceExtraction(
        vendor=field(vendor, vendor_quote),
        date=field("2026-01-15", "2026-01-15"),
        amount=field(amount, amount_quote),
        tax=field(tax, "$13.00"),
        currency=field("USD", "USD"),
        category=CategoryFieldValue(value="software", confidence=0.95, status="verified"),
        subtotal=subtotal,
    )


# Make a temporary database (not the real one) with Acme Corp already
# approved by a human, and "Auto Only Co" only auto-approved.
temp_dir = tempfile.mkdtemp()
temp_db = os.path.join(temp_dir, "test_ledger.db")
init_db(temp_db)
insert_invoice(make_extraction(), "old.pdf", "digital", "approved", db_path=temp_db)
insert_invoice(
    make_extraction(vendor="Auto Only Co", vendor_quote="Acme Corp"),
    "old2.pdf", "digital", "auto_approved", db_path=temp_db,
)

passed_count = 0
total_count = 0


def show_result(test_number, description, result, expected):
    global passed_count, total_count

    total_count += 1
    line = f"Test {test_number} | {description} | expected: {expected} | got: {result}"
    if result == expected:
        passed_count += 1
        print(line + " | PASS")
    else:
        print(line + " | FAIL")


# Test 1: everything passes.
show_result(1, "All rules pass",
            check_auto_rules(make_extraction(), TEXT, "digital", temp_db), (True, []))

# Test 2: a scan always needs a human.
show_result(2, "Scan source",
            check_auto_rules(make_extraction(), TEXT, "vision", temp_db),
            (False, ["Scan or photo: always needs a human check"]))

# Test 3: the vendor quote is not in the PDF text.
show_result(3, "Quote missing from text",
            check_auto_rules(make_extraction(vendor_quote="Zed Corp"), TEXT, "digital", temp_db),
            (False, ["Vendor: quote not found in the PDF text"]))

# Test 4: quote matches despite different spacing and capitals.
show_result(4, "Quote matches ignoring spaces and case",
            check_auto_rules(make_extraction(vendor_quote="acme   CORP"), TEXT, "digital", temp_db),
            (True, []))

# Test 5: the math is wrong (100 + 13 is not 120). Quote is in the text, so
# only the math rule fails.
wrong_text = TEXT.replace("$113.00", "$120.00")
show_result(5, "Math wrong",
            check_auto_rules(make_extraction(amount="120.00", amount_quote="$120.00"),
                             wrong_text, "digital", temp_db),
            (False, ["Math does not add up: subtotal + tax is not the amount"]))

# Test 6: no subtotal on the invoice.
show_result(6, "Subtotal missing",
            check_auto_rules(make_extraction(subtotal=missing_field()), TEXT, "digital", temp_db),
            (False, ["No subtotal to check the math"]))

# Test 7: the value is not parseable as a number.
show_result(7, "Unparseable value",
            check_auto_rules(make_extraction(tax="abc"), TEXT, "digital", temp_db),
            (False, ["Tax: value does not match its quote", "Could not check the math"]))

# Test 8: the vendor is the customer's own business (and a new vendor).
own_text = TEXT.replace("Acme Corp", "Harbourline Dental Studio Ltd")
show_result(8, "Own business name",
            check_auto_rules(make_extraction(vendor="Harbourline Dental Studio Ltd",
                                             vendor_quote="Harbourline Dental Studio Ltd"),
                             own_text, "digital", temp_db),
            (False, ["Vendor looks like your own business name",
                     "New vendor: first invoice always needs a human check"]))

# Test 9: a vendor we have never seen.
new_text = TEXT.replace("Acme Corp", "Brand New LLC")
show_result(9, "New vendor",
            check_auto_rules(make_extraction(vendor="Brand New LLC", vendor_quote="Brand New LLC"),
                             new_text, "digital", temp_db),
            (False, ["New vendor: first invoice always needs a human check"]))

# Test 10: known vendor, different case and spaces, still passes.
show_result(10, "Known vendor (case and spaces ignored)",
            check_auto_rules(make_extraction(vendor="  ACME corp "), TEXT, "digital", temp_db),
            (True, []))

# Test 11: a vendor with only an auto_approved row does not count as known.
auto_text = TEXT.replace("Acme Corp", "Auto Only Co")
show_result(11, "Vendor with only auto_approved history is new",
            check_auto_rules(make_extraction(vendor="Auto Only Co", vendor_quote="Auto Only Co"),
                             auto_text, "digital", temp_db),
            (False, ["New vendor: first invoice always needs a human check"]))

# Test 12: the amount value (999.99) is not inside its quote ($113.00).
show_result(12, "Amount value does not match its quote",
            check_auto_rules(make_extraction(amount="999.99"), TEXT, "digital", temp_db),
            (False, ["Amount: value does not match its quote",
                     "Math does not add up: subtotal + tax is not the amount"]))

# Test 13: an empty quote on a non-missing field fails.
show_result(13, "Empty quote",
            check_auto_rules(make_extraction(vendor_quote=""), TEXT, "digital", temp_db),
            (False, ["Vendor: no quote from the PDF text"]))

print(f"{passed_count} of {total_count} passed")
