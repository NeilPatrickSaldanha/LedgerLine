"""Manual test cases for approval/fix_form.py. Run with: python test_fix_form.py"""

from approval.fix_form import validate_fix_form

# A form where every box is fine.
GOOD_FORM = {
    "vendor": "Acme Corp",
    "date": "2026-01-15",
    "amount": "150.00",
    "tax": "19.50",
    "currency": "cad",
    "category": "software",
}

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


def with_change(field_name, new_text):
    # A copy of the good form with one box changed.
    form = dict(GOOD_FORM)
    form[field_name] = new_text
    return form


# Test 1: a valid form gives clean values and no errors (currency uppercased).
show_result(
    1, "Valid form",
    validate_fix_form(GOOD_FORM),
    ({"vendor": "Acme Corp", "date": "2026-01-15", "amount": "150.00",
      "tax": "19.50", "currency": "CAD", "category": "software"}, {}),
)

# Test 2: a bad date.
clean, errors = validate_fix_form(with_change("date", "2026-13-45"))
show_result(2, "Bad date", errors, {"date": "Date must look like 2026-01-31."})

# Test 3: a negative amount.
clean, errors = validate_fix_form(with_change("amount", "-5"))
show_result(3, "Negative amount", errors,
            {"amount": "Amount must be a number greater than zero, like 150.00."})

# Test 4: text in the amount.
clean, errors = validate_fix_form(with_change("amount", "abc"))
show_result(4, "Text in amount", errors,
            {"amount": "Amount must be a number greater than zero, like 150.00."})

# Test 5: a blank tax is allowed and means unknown.
clean, errors = validate_fix_form(with_change("tax", "  "))
show_result(5, "Blank tax is allowed", (clean["tax"], errors), (None, {}))

# Test 6: a currency that is not 3 letters.
clean, errors = validate_fix_form(with_change("currency", "CA1"))
show_result(6, "Bad currency", errors, {"currency": "Currency must be exactly 3 letters, like CAD."})

# Test 7: a category that is not in the list.
clean, errors = validate_fix_form(with_change("category", "snacks"))
show_result(7, "Category not in list", errors, {"category": "Pick a category from the list."})

# Test 8: an empty vendor.
clean, errors = validate_fix_form(with_change("vendor", "   "))
show_result(8, "Empty vendor", errors, {"vendor": "Vendor cannot be empty."})

# Test 9: zero amount is not allowed.
clean, errors = validate_fix_form(with_change("amount", "0"))
show_result(9, "Zero amount", errors,
            {"amount": "Amount must be a number greater than zero, like 150.00."})

# Test 10: zero tax is allowed.
clean, errors = validate_fix_form(with_change("tax", "0"))
show_result(10, "Zero tax is allowed", (clean["tax"], errors), ("0.00", {}))

# Test 11: negative tax is not allowed.
clean, errors = validate_fix_form(with_change("tax", "-1"))
show_result(11, "Negative tax", errors,
            {"tax": "Tax must be a number that is 0 or more, or leave it blank."})

print(f"{passed_count} of {total_count} passed")
