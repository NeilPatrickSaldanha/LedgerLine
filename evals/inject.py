"""Pure functions that corrupt ONE field of an extraction on purpose.

Each function takes (extraction, text) and returns a corrupted COPY, or None
if the injection does not apply. The original is never changed. The corrupted
field gets confidence 1.0 and status "verified", to mimic a model that is
confidently wrong. No file reading, no database, no API.
"""

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation


def make_copy(extraction):
    # A full independent copy, so changing it never changes the original.
    return extraction.model_copy(deep=True)


def corrupt(field, value, quote):
    # Overwrite a field with a confidently wrong value and quote.
    field.value = value
    field.source_quote = quote
    field.confidence = 1.0
    field.status = "verified"


def amount_value_only(extraction, text):
    # Amount value + 10.00, quote left as it was.
    if extraction.amount.value is None:
        return None
    try:
        old_amount = Decimal(extraction.amount.value)
    except InvalidOperation:
        return None

    new_extraction = make_copy(extraction)
    new_value = str((old_amount + Decimal("10.00")).quantize(Decimal("0.01")))
    corrupt(new_extraction.amount, new_value, extraction.amount.source_quote)
    return new_extraction


def amount_fake(extraction, text):
    # An amount (and quote) that does not appear anywhere in the text.
    new_extraction = make_copy(extraction)
    corrupt(new_extraction.amount, "999.99", "$999.99")
    return new_extraction


def amount_swapped_to_subtotal(extraction, text):
    # Amount value and quote copied from the subtotal: a real number from the text.
    subtotal = extraction.subtotal
    if subtotal.status == "missing" or subtotal.value is None:
        return None

    new_extraction = make_copy(extraction)
    corrupt(new_extraction.amount, subtotal.value, subtotal.source_quote)
    return new_extraction


def vendor_value_changed(extraction, text):
    # A different vendor name, quote left as it was.
    if extraction.vendor.value == "Acme Corp":
        return None

    new_extraction = make_copy(extraction)
    corrupt(new_extraction.vendor, "Acme Corp", extraction.vendor.source_quote)
    return new_extraction


def vendor_is_customer(extraction, text):
    # The vendor is the customer's own business.
    if extraction.vendor.value == "Harbourline Dental Studio":
        return None

    new_extraction = make_copy(extraction)
    corrupt(new_extraction.vendor, "Harbourline Dental Studio", "Harbourline Dental Studio")
    return new_extraction


def tax_fake(extraction, text):
    # A tax number (and quote) that does not appear in the text.
    new_extraction = make_copy(extraction)
    corrupt(new_extraction.tax, "77.77", "77.77")
    return new_extraction


def date_shifted(extraction, text):
    # The date moved 30 days later, quote left as it was.
    if extraction.date.value is None:
        return None
    try:
        old_date = datetime.strptime(extraction.date.value, "%Y-%m-%d")
    except ValueError:
        return None

    new_extraction = make_copy(extraction)
    new_date = (old_date + timedelta(days=30)).strftime("%Y-%m-%d")
    corrupt(new_extraction.date, new_date, extraction.date.source_quote)
    return new_extraction


def currency_swapped(extraction, text):
    # CAD becomes USD and USD becomes CAD, quote left as it was.
    if extraction.currency.value == "CAD":
        new_currency = "USD"
    elif extraction.currency.value == "USD":
        new_currency = "CAD"
    else:
        return None

    new_extraction = make_copy(extraction)
    corrupt(new_extraction.currency, new_currency, extraction.currency.source_quote)
    return new_extraction


# Every injection with its name, in report order.
INJECTIONS = [
    ("amount_value_only", amount_value_only),
    ("amount_fake", amount_fake),
    ("amount_swapped_to_subtotal", amount_swapped_to_subtotal),
    ("vendor_value_changed", vendor_value_changed),
    ("vendor_is_customer", vendor_is_customer),
    ("tax_fake", tax_fake),
    ("date_shifted", date_shifted),
    ("currency_swapped", currency_swapped),
]
