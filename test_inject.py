"""Manual test cases for evals/inject.py. Run with: python test_inject.py"""

from evals.inject import INJECTIONS
from llm.extract_invoice import CategoryFieldValue, FieldValue, InvoiceExtraction

ALL_FIELDS = ["vendor", "date", "amount", "tax", "currency", "category", "subtotal"]

passed_count = 0
total_count = 0


def show_result(test_number, description, got, expected):
    global passed_count, total_count

    total_count += 1
    line = f"Test {test_number} | {description} | expected: {expected} | got: {got}"
    if got == expected:
        passed_count += 1
        print(line + " | PASS")
    else:
        print(line + " | FAIL")


def field(value, quote):
    # A good verified field with a quote.
    return FieldValue(value=value, confidence=0.9, status="verified", source_quote=quote)


def base_extraction(currency="CAD", subtotal_missing=False, date="2026-03-14"):
    # A normal extraction to corrupt.
    if subtotal_missing:
        subtotal = FieldValue(value=None, confidence=0.0, status="missing", source_quote="")
    else:
        subtotal = field("100.00", "$100.00")
    return InvoiceExtraction(
        vendor=field("Northfield Analytics Inc.", "Northfield Analytics Inc."),
        date=field(date, "March 14, 2026"),
        amount=field("113.00", "$113.00"),
        tax=field("13.00", "$13.00"),
        currency=field(currency, currency),
        category=CategoryFieldValue(value="software", confidence=0.9, status="verified"),
        subtotal=subtotal,
    )


def find_injection(name):
    # Look up an injection function by its name.
    for injection_name, function in INJECTIONS:
        if injection_name == name:
            return function
    return None


# What each injection must do: the one field it changes, the new value, the new quote.
EXPECTED = [
    ("amount_value_only", "amount", "123.00", "$113.00"),
    ("amount_fake", "amount", "999.99", "$999.99"),
    ("amount_swapped_to_subtotal", "amount", "100.00", "$100.00"),
    ("vendor_value_changed", "vendor", "Acme Corp", "Northfield Analytics Inc."),
    ("vendor_is_customer", "vendor", "Harbourline Dental Studio", "Harbourline Dental Studio"),
    ("tax_fake", "tax", "77.77", "77.77"),
    ("date_shifted", "date", "2026-04-13", "March 14, 2026"),
    ("currency_swapped", "currency", "USD", "CAD"),
]

test_number = 0
for name, changed_field, new_value, new_quote in EXPECTED:
    original = base_extraction()
    before = original.model_dump()
    function = find_injection(name)
    result = function(original, "some invoice text")

    # The corrupted field has the new value and quote, confidently verified.
    test_number += 1
    corrupted = getattr(result, changed_field)
    got = (corrupted.value, corrupted.source_quote, corrupted.confidence, corrupted.status)
    show_result(test_number, f"{name}: changes {changed_field}", got, (new_value, new_quote, 1.0, "verified"))

    # Every other field is exactly as before.
    test_number += 1
    others_same = True
    for other_name in ALL_FIELDS:
        if other_name != changed_field:
            if getattr(result, other_name).model_dump() != before[other_name]:
                others_same = False
    show_result(test_number, f"{name}: other fields unchanged", others_same, True)

    # The original object was not touched.
    test_number += 1
    show_result(test_number, f"{name}: original untouched", original.model_dump() == before, True)

# Cases where an injection does not apply and must return None.
test_number += 1
show_result(test_number, "amount_swapped_to_subtotal with no subtotal gives None",
            find_injection("amount_swapped_to_subtotal")(base_extraction(subtotal_missing=True), ""), None)

test_number += 1
show_result(test_number, "currency_swapped with EUR gives None",
            find_injection("currency_swapped")(base_extraction(currency="EUR"), ""), None)

test_number += 1
show_result(test_number, "date_shifted with an unreadable date gives None",
            find_injection("date_shifted")(base_extraction(date="not a date"), ""), None)

test_number += 1
acme = base_extraction()
acme.vendor.value = "Acme Corp"
show_result(test_number, "vendor_value_changed when vendor is already Acme Corp gives None",
            find_injection("vendor_value_changed")(acme, ""), None)

test_number += 1
no_amount = base_extraction()
no_amount.amount.value = None
show_result(test_number, "amount_value_only with no amount gives None",
            find_injection("amount_value_only")(no_amount, ""), None)

# CAD becomes USD and USD becomes CAD.
test_number += 1
usd_result = find_injection("currency_swapped")(base_extraction(currency="USD"), "")
show_result(test_number, "currency_swapped turns USD into CAD", usd_result.currency.value, "CAD")

print(f"{passed_count} of {total_count} passed")
