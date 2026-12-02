"""Manual test cases for evals/compare.py. Run with: python test_eval_compare.py"""

from evals.compare import same_amount, same_currency, same_date, same_tax, same_vendor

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


# Vendor tests.
show_result(1, "Vendor identical", same_vendor("Acme Corp", "Acme Corp"), True)
show_result(2, "Vendor different punctuation and case",
            same_vendor("D. Kowalczyk Handyman & Prop. Svc", "d kowalczyk handyman prop svc"), True)
show_result(3, "Vendor one contains the other",
            same_vendor("Northfield Analytics Inc.", "Northfield Analytics"), True)
show_result(4, "Vendor different company", same_vendor("Acme Corp", "Beta Corp"), False)
show_result(5, "Vendor missing (None)", same_vendor("Acme Corp", None), False)

# Amount tests (expected text vs model cents).
show_result(6, "Amount equal", same_amount("494.38", 49438), True)
show_result(7, "Amount off by one cent", same_amount("494.38", 49439), False)
show_result(8, "Amount written without decimals", same_amount("387.5", 38750), True)
show_result(9, "Amount missing (None)", same_amount("494.38", None), False)

# Tax tests.
show_result(10, "Tax blank expected, model None", same_tax("", None), True)
show_result(11, "Tax blank expected, model gave a number", same_tax("", "0"), False)
show_result(12, "Tax 0 expected, model 0", same_tax("0", "0"), True)
show_result(13, "Tax 0 expected, model None", same_tax("0", None), False)
show_result(14, "Tax 0 expected, model 0.00", same_tax("0", "0.00"), True)
show_result(15, "Tax equal in cents", same_tax("56.88", "56.88"), True)
show_result(16, "Tax off by one cent", same_tax("56.88", "56.87"), False)

# Currency tests.
show_result(17, "Currency equal", same_currency("CAD", "CAD"), True)
show_result(18, "Currency lowercase from model", same_currency("CAD", "cad"), True)
show_result(19, "Currency different", same_currency("CAD", "USD"), False)

# Date tests.
show_result(20, "Date exact", same_date("2026-03-14", "2026-03-14", False), True)
show_result(21, "Date swapped but not ambiguous", same_date("2026-04-02", "2026-02-04", False), False)
show_result(22, "Date swapped and ambiguous", same_date("2026-04-02", "2026-02-04", True), True)
show_result(23, "Date wrong even when ambiguous", same_date("2026-04-02", "2026-05-06", True), False)
show_result(24, "Date cannot be swapped (day 14)", same_date("2026-03-14", "2026-14-03", True), False)
show_result(25, "Date missing (None)", same_date("2026-03-14", None, True), False)

print(f"{passed_count} of {total_count} passed")
