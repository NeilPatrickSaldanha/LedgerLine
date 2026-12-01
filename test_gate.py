"""Manual test cases for approval/gate.py. Run with: python test_gate.py"""

from llm.extract_invoice import CategoryFieldValue, FieldValue, InvoiceExtraction
from approval.gate import check_gate, explain_problems


def good_field(value):
    # A field that was read directly from the document with high confidence.
    # source_quote is "" because these tests do not check quotes.
    return FieldValue(value=value, confidence=0.95, status="verified", source_quote="")


def good_category():
    return CategoryFieldValue(value="software", confidence=0.95, status="verified")


def label_for_result(result):
    # Turn a gate result tuple into a short readable label.
    status = result[0]
    problem_fields = result[1]

    if status == "auto_approved":
        return "AUTO-APPROVED"

    # status must be "pending" here, so list which fields need review.
    field_list = ", ".join(problem_fields)
    return f"HUMAN REVIEW ({field_list})"


# Keep a running count of how many tests passed, out of how many ran.
passed_count = 0
total_count = 0


def show_result(test_number, description, result, expected):
    global passed_count, total_count

    total_count += 1
    expected_label = label_for_result(expected)
    got_label = label_for_result(result)
    line = f"Test {test_number} | {description} | expected: {expected_label} | got: {got_label}"

    if result == expected:
        passed_count += 1
        print(line + " | PASS")
    else:
        print(line + " | FAIL")


# Test 1: everything good, currency is USD and verified -> auto_approved
extraction_1 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_1 = check_gate(extraction_1, "Acme Corp invoice, total 100.00 USD")
show_result(1, "All fields good, currency USD printed", result_1, ("auto_approved", []))


# Test 2: amount confidence is 0.80, below threshold -> pending on amount
extraction_2 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=FieldValue(value="100.00", confidence=0.80, status="verified", source_quote=""),
    tax=good_field("13.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_2 = check_gate(extraction_2, "Acme Corp invoice")
show_result(2, "Amount confidence is 0.80", result_2, ("pending", ["amount"]))


# Test 3: tax is missing -> pending on tax
extraction_3 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_3 = check_gate(extraction_3, "Acme Corp invoice")
show_result(3, "Tax is missing", result_3, ("pending", ["tax"]))


# Test 4: category is weak (0.3) but category is not a gated field -> auto_approved
extraction_4 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=good_field("USD"),
    category=CategoryFieldValue(value="other", confidence=0.3, status="interpretation"),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_4 = check_gate(extraction_4, "Acme Corp invoice")
show_result(4, "Category confidence is low (not gated)", result_4, ("auto_approved", []))


# Test 5: CAD currency guessed, text has Canadian tax clues and no US clues -> auto_approved
extraction_5 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=FieldValue(value="CAD", confidence=0.6, status="interpretation", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_5 = check_gate(extraction_5, "HST Reg. 776012 8841 RT0001")
show_result(5, "CAD guessed, Canadian tax number in text", result_5, ("auto_approved", []))


# Test 6: CAD currency guessed, text has US clues -> pending on currency
extraction_6 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=FieldValue(value="CAD", confidence=0.6, status="interpretation", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_6 = check_gate(extraction_6, "Austin, TX 78702, USA")
show_result(6, "CAD guessed, US address in text", result_6, ("pending", ["currency"]))


# Test 7: CAD currency guessed, no tax or location clues at all -> pending on currency
extraction_7 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=FieldValue(value="CAD", confidence=0.6, status="interpretation", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_7 = check_gate(extraction_7, "Invoice for consulting services, total due 100.00")
show_result(7, "CAD guessed, no clues in text", result_7, ("pending", ["currency"]))


# Test 8: USD currency guessed (not CAD), low confidence -> pending on currency
extraction_8 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=FieldValue(value="USD", confidence=0.6, status="interpretation", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_8 = check_gate(extraction_8, "Invoice for consulting services")
show_result(8, "USD guessed, low confidence", result_8, ("pending", ["currency"]))


# Test 9: two problems at once, date missing and amount weak -> pending on both,
# in the order the gated fields are listed (date before amount)
extraction_9 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
    amount=FieldValue(value="100.00", confidence=0.7, status="verified", source_quote=""),
    tax=good_field("13.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_9 = check_gate(extraction_9, "Acme Corp invoice")
show_result(9, "Date missing and amount weak", result_9, ("pending", ["date", "amount"]))


# Test 10: amount confidence is exactly 0.85, which passes the threshold -> auto_approved
extraction_10 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=FieldValue(value="100.00", confidence=0.85, status="verified", source_quote=""),
    tax=good_field("13.00"),
    currency=good_field("USD"),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_10 = check_gate(extraction_10, "Acme Corp invoice")
show_result(10, "Amount confidence is exactly 0.85", result_10, ("auto_approved", []))


# Test 11: USD currency guessed, high confidence (0.9) -> still pending on currency
extraction_11 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=FieldValue(value="USD", confidence=0.9, status="interpretation", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_11 = check_gate(extraction_11, "Invoice for consulting services")
show_result(11, "USD guessed, high confidence (0.9)", result_11, ("pending", ["currency"]))


# Test 12: USD currency printed on the document (verified), high confidence -> auto_approved
extraction_12 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=FieldValue(value="USD", confidence=0.95, status="verified", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_12 = check_gate(extraction_12, "Invoice for consulting services")
show_result(12, "USD printed, high confidence", result_12, ("auto_approved", []))


# Test 13: CAD currency guessed, good evidence, but confidence too low (0.2) -> pending
extraction_13 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=FieldValue(value="CAD", confidence=0.2, status="interpretation", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_13 = check_gate(extraction_13, "HST Reg. 776012 8841 RT0001")
show_result(13, "CAD guessed at 0.2, tax number in text", result_13, ("pending", ["currency"]))


# Test 14: CAD currency guessed, good evidence, confidence exactly at the floor (0.5) -> auto_approved
extraction_14 = InvoiceExtraction(
    vendor=good_field("Acme Corp"),
    date=good_field("2026-01-15"),
    amount=good_field("100.00"),
    tax=good_field("13.00"),
    currency=FieldValue(value="CAD", confidence=0.5, status="interpretation", source_quote=""),
    category=good_category(),
    # subtotal is not part of this test, so it is marked missing.
    subtotal=FieldValue(value=None, confidence=0.0, status="missing", source_quote=""),
)
result_14 = check_gate(extraction_14, "HST Reg. 776012 8841 RT0001")
show_result(14, "CAD guessed at 0.5, tax number in text", result_14, ("auto_approved", []))


def show_reasons(test_number, description, reasons, expected):
    global passed_count, total_count

    total_count += 1
    line = f"Test {test_number} | {description} | expected: {expected} | got: {reasons}"

    if reasons == expected:
        passed_count += 1
        print(line + " | PASS")
    else:
        print(line + " | FAIL")


# Test 15: missing tax (reuses extraction_3 from Test 3)
reasons_15 = explain_problems(extraction_3, "Acme Corp invoice", ["tax"])
show_reasons(15, "Reason for missing tax", reasons_15, ["Tax: not found on the document"])


# Test 16: amount at 0.80 (reuses extraction_2 from Test 2)
reasons_16 = explain_problems(extraction_2, "Acme Corp invoice", ["amount"])
show_reasons(16, "Reason for amount at 0.80", reasons_16, ["Amount: only 80% sure (needs 85%)"])


# Test 17: CAD guessed with a US address (reuses extraction_6 from Test 6)
reasons_17 = explain_problems(extraction_6, "Austin, TX 78702, USA", ["currency"])
show_reasons(
    17,
    "Reason for CAD guessed, US text",
    reasons_17,
    ["Currency: guessed CAD, but the text looks American"],
)


# Test 18: CAD guessed with no clues at all (reuses extraction_7 from Test 7)
reasons_18 = explain_problems(
    extraction_7, "Invoice for consulting services, total due 100.00", ["currency"]
)
show_reasons(
    18,
    "Reason for CAD guessed, no clues",
    reasons_18,
    ["Currency: guessed CAD, no Canadian tax number found"],
)


# Test 19: USD guessed (reuses extraction_11 from Test 11)
reasons_19 = explain_problems(extraction_11, "Invoice for consulting services", ["currency"])
show_reasons(
    19,
    "Reason for USD guessed",
    reasons_19,
    ["Currency: guessed USD, not printed on the document"],
)


# Test 20: two problems keep the same order as problem_fields
# (reuses extraction_9 from Test 9: date missing, amount at 0.7)
reasons_20 = explain_problems(extraction_9, "Acme Corp invoice", ["date", "amount"])
show_reasons(
    20,
    "Reasons for date missing and amount weak",
    reasons_20,
    ["Date: not found on the document", "Amount: only 70% sure (needs 85%)"],
)


# Print a summary line at the end.
print(f"{passed_count} of {total_count} passed")
