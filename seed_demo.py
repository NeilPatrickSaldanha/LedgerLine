"""Insert a few fake pending invoices into the real ledger, for demo purposes.

Run with: python seed_demo.py
"""

from db.ledger import init_db, insert_invoice
from llm.extract_invoice import CategoryFieldValue, FieldValue, InvoiceExtraction


def good_field(value):
    # A field that was read directly from the document with high confidence.
    # source_quote is "" because these tests do not check quotes.
    return FieldValue(value=value, confidence=0.95, status="verified", source_quote="")


def good_category():
    return CategoryFieldValue(value="software", confidence=0.95, status="verified")


init_db()

inserted_count = 0

# Demo invoice 1: amount confidence is low (0.80).
extraction_1 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=FieldValue(value="100.00", confidence=0.80, status="verified", source_quote=""),
    tax=good_field("13.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
insert_invoice(
    extraction_1,
    "DEMO_low_amount_confidence.pdf",
    "digital",
    "pending",
    problem_fields=["amount"],
    problem_reasons=["Amount: only 80% sure (needs 85%)"],
)
inserted_count += 1

# Demo invoice 2: tax is missing.
extraction_2 = InvoiceExtraction(
    vendor=good_field("Beta LLC"),
    date=good_field("2026-02-10"),
    amount=good_field("200.00"),
    tax=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
insert_invoice(
    extraction_2,
    "DEMO_missing_tax.pdf",
    "digital",
    "pending",
    problem_fields=["tax"],
    problem_reasons=["Tax: not found on the document"],
)
inserted_count += 1

# Demo invoice 3: currency was guessed (USD) at high confidence.
extraction_3 = InvoiceExtraction(
    vendor=good_field("Gamma Inc"),
    date=good_field("2026-03-05"),
    amount=good_field("300.00"),
    tax=good_field("30.00"),
    currency=FieldValue(value="USD", confidence=0.9, status="interpretation", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
insert_invoice(
    extraction_3,
    "DEMO_guessed_currency.pdf",
    "digital",
    "pending",
    problem_fields=["currency"],
    problem_reasons=["Currency: guessed USD, not printed on the document"],
)
inserted_count += 1

# Demo invoice 4: vendor name has a script tag, to test HTML escaping.
extraction_4 = InvoiceExtraction(
    vendor=good_field("<script>alert(1)</script>"),
    date=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
    amount=FieldValue(value="400.00", confidence=0.5, status="verified", source_quote=""),
    tax=good_field("40.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
insert_invoice(
    extraction_4,
    "DEMO_escaping_test.pdf",
    "digital",
    "pending",
    problem_fields=["date", "amount"],
    problem_reasons=["Date: not found on the document", "Amount: only 50% sure (needs 85%)"],
)
inserted_count += 1

print(f"Inserted {inserted_count} demo invoices.")
