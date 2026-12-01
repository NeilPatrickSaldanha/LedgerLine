"""Strict extra rules an invoice must pass to be auto-approved (after the gate)."""

from decimal import Decimal, InvalidOperation

from config import OWN_BUSINESS_NAMES
from db.ledger import DB_PATH, vendor_was_approved

# Fields whose source_quote must be found in the PDF text.
QUOTE_FIELDS = ["vendor", "date", "amount", "tax", "currency", "subtotal"]

# Fields whose value must also appear inside their quote.
NUMBER_FIELDS = ["amount", "tax", "subtotal"]


def squash(text):
    # Collapse all runs of spaces/newlines into one space and lowercase it,
    # so layout and capitalization do not matter when comparing.
    return " ".join(text.split()).lower()


def check_auto_rules(extraction, text, source, db_path=DB_PATH):
    """Run every auto-approve rule. Returns (ok, reasons).

    reasons is a list of plain-English strings, one per failed rule.
    All rules run, so the list holds every problem, not just the first.
    """
    reasons = []

    # Rule a: only digital PDFs can be auto-approved.
    if source != "digital":
        reasons.append("Scan or photo: always needs a human check")

    # Rule b: every quote must really appear in the PDF text.
    squashed_text = squash(text)
    for field_name in QUOTE_FIELDS:
        field = getattr(extraction, field_name)
        label = field_name.capitalize()

        # A missing field has no quote to check.
        if field.status == "missing":
            continue

        # The model must have given a quote.
        quote = field.source_quote
        if quote is None or quote.strip() == "":
            reasons.append(f"{label}: no quote from the PDF text")
            continue

        # The quote must be found in the PDF text.
        if squash(quote) not in squashed_text:
            reasons.append(f"{label}: quote not found in the PDF text")
            continue

        # For money fields, the value must appear inside the quote
        # (commas in the quote are ignored, like "1,234.56").
        if field_name in NUMBER_FIELDS:
            quote_no_commas = quote.replace(",", "")
            if field.value is None or str(field.value) not in quote_no_commas:
                reasons.append(f"{label}: value does not match its quote")

    # Rule c: subtotal + tax must equal amount.
    if extraction.subtotal.status == "missing" or extraction.subtotal.value is None:
        reasons.append("No subtotal to check the math")
    else:
        try:
            subtotal = Decimal(extraction.subtotal.value)
            tax = Decimal(extraction.tax.value)
            amount = Decimal(extraction.amount.value)
            if subtotal + tax != amount:
                reasons.append("Math does not add up: subtotal + tax is not the amount")
        except (InvalidOperation, TypeError):
            reasons.append("Could not check the math")

    # Rule d: the vendor must not be the customer's own business.
    vendor_value = extraction.vendor.value
    if vendor_value is not None:
        vendor_lower = vendor_value.lower()
        for own_name in OWN_BUSINESS_NAMES:
            own_lower = own_name.lower()
            if vendor_lower == own_lower or own_lower in vendor_lower:
                reasons.append("Vendor looks like your own business name")
                break

    # Rule e: a human must have approved this vendor before.
    if not vendor_was_approved(vendor_value, db_path):
        reasons.append("New vendor: first invoice always needs a human check")

    ok = len(reasons) == 0
    return (ok, reasons)
