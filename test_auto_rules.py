"""Manual test cases for approval/auto_rules.py. Run with: python test_auto_rules.py"""

import os
import tempfile

from approval.auto_rules import check_auto_rules, parse_money_text
from decimal import Decimal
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
                    amount_quote="$113.00", tax="13.00", subtotal=None, date_quote="2026-01-15",
                    date_value="2026-01-15", currency="USD", currency_quote="USD"):
    # Build a fake extraction. By default every rule passes.
    if subtotal is None:
        subtotal = field("100.00", "$100.00")
    return InvoiceExtraction(
        vendor=field(vendor, vendor_quote),
        date=field(date_value, date_quote),
        amount=field(amount, amount_quote),
        tax=field(tax, "$13.00"),
        currency=field(currency, currency_quote),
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

# Test 14: a brand new vendor passes when assume_known_vendor is True.
show_result(14, "assume_known_vendor skips the known-vendor rule",
            check_auto_rules(make_extraction(vendor="Brand New LLC", vendor_quote="Brand New LLC"),
                             new_text, "digital", temp_db, assume_known_vendor=True),
            (True, []))

# Date ambiguity tests. The invoice text and the date quote both use the
# written date; the stored date value stays the same.
AMBIGUOUS_REASON = "Date is ambiguous: could be day/month or month/day"


def run_date_test(date_text, date_value):
    # Put the date as written into the text, quote it, and run the rules.
    # date_value is the YYYY-MM-DD the model would have extracted from it.
    date_invoice_text = TEXT.replace("2026-01-15", date_text)
    return check_auto_rules(
        make_extraction(date_quote=date_text, date_value=date_value), date_invoice_text, "digital", temp_db
    )


# Test 15: 03/04/26 could be March 4 or April 3, so it fails.
show_result(15, "Ambiguous date 03/04/26", run_date_test("03/04/26", "2026-03-04"), (False, [AMBIGUOUS_REASON]))

# Test 16: the first number is above 12, so it must be the day.
show_result(16, "Date 26/02/2026 is fine", run_date_test("26/02/2026", "2026-02-26"), (True, []))

# Test 17: year first is not ambiguous.
show_result(17, "Date 2026-03-04 is fine", run_date_test("2026-03-04", "2026-03-04"), (True, []))

# Test 18: both numbers are the same, so either reading gives the same date.
show_result(18, "Date 06/06/26 is fine", run_date_test("06/06/26", "2026-06-06"), (True, []))

# Test 19: a written-out month is not ambiguous.
show_result(19, "Date March 14, 2026 is fine", run_date_test("March 14, 2026", "2026-03-14"), (True, []))

# Test 20: other separators and single-digit numbers are caught too.
show_result(20, "Ambiguous date 3.4.2026 (dots)", run_date_test("3.4.2026", "2026-04-03"), (False, [AMBIGUOUS_REASON]))
# (This layout is not in the list of readable date formats, so the date
# also "could not be read" and a person checks it either way.)
show_result(21, "Ambiguous date 03-04-26 (dashes)", run_date_test("03-04-26", "2026-03-04"),
            (False, [AMBIGUOUS_REASON, "Date: could not read the date in its quote"]))

# Test 22: a first number of 13 or more can only be a day.
show_result(22, "Date 13/04/26 is fine", run_date_test("13/04/26", "2026-04-13"), (True, []))

# Value-agrees-with-quote tests. assume_known_vendor=True keeps the
# known-vendor rule out of the way so only the new rules are tested.
def run_agree_test(extraction, invoice_text=TEXT):
    return check_auto_rules(extraction, invoice_text, "digital", temp_db, assume_known_vendor=True)


# Test 23: the vendor was changed but the old quote is still there.
show_result(23, "Vendor changed, old quote kept",
            run_agree_test(make_extraction(vendor="Beta Corp", vendor_quote="Acme Corp")),
            (False, ["Vendor: value does not match its quote"]))

# Test 24: a vendor that differs only by punctuation passes.
show_result(24, "Vendor with different punctuation",
            run_agree_test(make_extraction(vendor="ACME, Corp.", vendor_quote="Acme Corp")),
            (True, []))

# Test 25: the currency was swapped but the quote still says USD.
show_result(25, "Currency swapped, verified",
            run_agree_test(make_extraction(currency="CAD", currency_quote="USD")),
            (False, ["Currency: value does not match its quote"]))

# Test 26: "Canadian dollars" is a known way to write CAD.
canadian_text = TEXT.replace("USD", "Canadian dollars")
show_result(26, "Canadian dollars quote for CAD",
            run_agree_test(make_extraction(currency="CAD", currency_quote="Canadian dollars"), canadian_text),
            (True, []))

# Test 27: the date was shifted but the quote still shows the old date.
show_result(27, "Date shifted",
            run_agree_test(make_extraction(date_value="2026-02-14")),
            (False, ["Date: value does not match its quote"]))

# Test 28: a label in front of the date is fine.
label_text = TEXT.replace("2026-01-15", "Date: March 14, 2026")
show_result(28, "Date: March 14, 2026 for 2026-03-14",
            run_agree_test(make_extraction(date_quote="Date: March 14, 2026", date_value="2026-03-14"), label_text),
            (True, []))

# Test 29: day.month.year with dots.
dots_text = TEXT.replace("2026-01-15", "27.05.2026")
show_result(29, "27.05.2026 for 2026-05-27",
            run_agree_test(make_extraction(date_quote="27.05.2026", date_value="2026-05-27"), dots_text),
            (True, []))

# Test 30: a quote with no readable date in it.
spring_text = TEXT.replace("2026-01-15", "sometime in spring")
show_result(30, "Unreadable date quote",
            run_agree_test(make_extraction(date_quote="sometime in spring"), spring_text),
            (False, ["Date: could not read the date in its quote"]))

# Test 31: a guessed currency (interpretation) is left to the gate, not this rule.
guessed = make_extraction(currency="CAD", currency_quote="USD")
guessed.currency.status = "interpretation"
show_result(31, "Guessed currency is not checked against its quote",
            run_agree_test(guessed), (True, []))

# Money format tests: reading a number out of text.
show_result(32, "parse_money_text reads $1,234.56", parse_money_text("$1,234.56"), Decimal("1234.56"))
show_result(33, "parse_money_text reads TOTAL 115.78", parse_money_text("TOTAL 115.78"), Decimal("115.78"))
show_result(34, "parse_money_text reads 1 416,00 (European, with euro sign)", parse_money_text("1 416,00 \u20ac"), Decimal("1416.00"))
show_result(35, "parse_money_text reads 1.416,00 (European)", parse_money_text("1.416,00"), Decimal("1416.00"))
show_result(36, "parse_money_text with no number gives None", parse_money_text("Total due"), None)

# Through the rules: a big amount with a thousands comma passes.
big_text = "Acme Corp\nInvoice date: 2026-01-15\nSubtotal: $1,000.00\nTax: $234.56\nTotal: $1,234.56 USD\n"
big = make_extraction(amount="1234.56", amount_quote="$1,234.56", tax="234.56",
                      subtotal=field("1000.00", "$1,000.00"))
big.tax.source_quote = "$234.56"
show_result(37, "Quote $1,234.56 matches value 1234.56", run_agree_test(big, big_text), (True, []))

# Through the rules: an amount quote with no number in it fails.
no_number_text = TEXT.replace("Total: $113.00 USD", "Total due 113.00 USD")
show_result(38, "Amount quote with no number fails",
            run_agree_test(make_extraction(amount_quote="Total due"), no_number_text),
            (False, ["Amount: value does not match its quote"]))

# A quote with a rate before the amount: the amount is still found.
rate_text = TEXT.replace("Tax: $13.00", "TVA 20 % 13,00")
rate_extraction = make_extraction()
rate_extraction.tax.source_quote = "TVA 20 % 13,00"
show_result(39, "Quote 'TVA 20 % 13,00' matches tax 13.00", run_agree_test(rate_extraction, rate_text), (True, []))

print(f"{passed_count} of {total_count} passed")
