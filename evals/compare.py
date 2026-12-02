"""Pure functions that compare an expected answer with what the model got.

No file reading, no database, no API. Money is always compared in cents
using Decimal, never floats.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def text_to_cents(text):
    # Turn text like "494.38" or "1,234.5" into integer cents, or None if it
    # is not a number.
    if text is None:
        return None
    cleaned = str(text).replace(",", "").strip()
    if cleaned == "":
        return None
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    return int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))


def clean_name(name):
    # Lowercase, keep only letters, digits and spaces, collapse extra spaces.
    kept = ""
    for character in str(name).lower():
        if character.isalnum():
            kept += character
        else:
            kept += " "
    return " ".join(kept.split())


def same_vendor(expected, got):
    # True if the cleaned names are equal, or one contains the other.
    if got is None:
        return False
    expected_clean = clean_name(expected)
    got_clean = clean_name(got)
    if expected_clean == "" or got_clean == "":
        return False
    if expected_clean == got_clean:
        return True
    if expected_clean in got_clean or got_clean in expected_clean:
        return True
    return False


def same_amount(expected_text, got_cents):
    # Compare the expected amount text with the model's amount in cents.
    expected_cents = text_to_cents(expected_text)
    if expected_cents is None or got_cents is None:
        return False
    return expected_cents == got_cents


def same_tax(expected_text, got_value):
    # A blank expected tax means "unknown": the model must say None.
    # Otherwise compare in cents ("0" means 0 cents).
    if expected_text is None or expected_text.strip() == "":
        return got_value is None

    if got_value is None:
        return False
    expected_cents = text_to_cents(expected_text)
    got_cents = text_to_cents(got_value)
    if expected_cents is None or got_cents is None:
        return False
    return expected_cents == got_cents


def same_currency(expected, got):
    # Exact match after uppercasing.
    if got is None:
        return False
    return str(expected).strip().upper() == str(got).strip().upper()


def swap_day_and_month(date_text):
    # "2026-04-02" -> "2026-02-04". Returns None if it cannot be swapped
    # (not three parts, not numbers, or the day is not a valid month).
    parts = str(date_text).split("-")
    if len(parts) != 3:
        return None

    year = parts[0]
    month = parts[1]
    day = parts[2]
    if not day.isdigit():
        return None
    if int(day) < 1:
        return None
    if int(day) > 12:
        return None
    return f"{year}-{day}-{month}"


def same_date(expected, got, ambiguous):
    # Exact match. If the date is ambiguous, the day/month swapped version
    # is accepted too.
    if got is None:
        return False
    if expected == got:
        return True
    if ambiguous:
        swapped = swap_day_and_month(expected)
        if swapped is not None and swapped == got:
            return True
    return False
