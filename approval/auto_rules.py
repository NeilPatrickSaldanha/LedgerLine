"""Strict extra rules an invoice must pass to be auto-approved (after the gate)."""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from config import OWN_BUSINESS_NAMES
from db.ledger import DB_PATH, vendor_was_approved

# Fields whose source_quote must be found in the PDF text.
QUOTE_FIELDS = ["vendor", "date", "amount", "tax", "currency", "subtotal"]

# Fields whose value must also appear inside their quote.
NUMBER_FIELDS = ["amount", "tax", "subtotal"]


# An all-numeric date with the year LAST, like 03/04/26 or 3.4.2026.
# The (?<!\d) and (?!\d) parts stop it matching inside a longer number, so a
# year-first date like 2026-03-04 is never matched.
NUMERIC_DATE_PATTERN = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})(?!\d)")


def date_is_ambiguous(quote):
    # True if the quote holds a numeric date that could be day/month or
    # month/day: both of the first two numbers are 1 to 12 and they differ.
    for match in NUMERIC_DATE_PATTERN.finditer(quote):
        first = int(match.group(1))
        second = int(match.group(2))
        if first >= 1 and first <= 12 and second >= 1 and second <= 12 and first != second:
            return True
    return False


# The date layouts we know how to read from a quote.
DATE_FORMATS = [
    "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y",
    "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%d/%m/%y", "%m/%d/%y", "%d.%m.%Y",
]

# Other ways a currency code can be written in a quote (all lowercase).
CURRENCY_ALIASES = {
    "CAD": ["canadian dollar"],
    "USD": ["us dollar", "u.s. dollar", "united states dollar"],
    "EUR": ["euro", "\u20ac"],
}


def clean_name(name):
    # Lowercase, turn punctuation into spaces, collapse extra spaces.
    kept = ""
    for character in name.lower():
        if character.isalnum():
            kept += character
        else:
            kept += " "
    return " ".join(kept.split())


def read_dates(quote):
    # Try to read the quote as a date. The quote may have a label like
    # "Date: March 14, 2026", so try the whole quote and then every run of
    # 1 to 4 consecutive words. Returns a list of YYYY-MM-DD texts, one for
    # every successful read.
    pieces = [quote.strip()]
    words = quote.split()
    for start in range(len(words)):
        for length in range(1, 5):
            if start + length <= len(words):
                pieces.append(" ".join(words[start:start + length]))

    found = []
    for piece in pieces:
        for date_format in DATE_FORMATS:
            try:
                parsed = datetime.strptime(piece, date_format)
                found.append(parsed.strftime("%Y-%m-%d"))
            except ValueError:
                pass
    return found


def quote_is_in_text(field, squashed_text):
    # True if the field has a quote and that quote really appears in the text.
    # (Missing or invented quotes are already reported by rule b.)
    if field.status == "missing":
        return False
    if field.source_quote is None or field.source_quote.strip() == "":
        return False
    return squash(field.source_quote) in squashed_text


# A run of text that looks like a number: starts and ends with a digit and
# may hold digits, spaces, commas and dots in between (like "1 416,00").
NUMBER_RUN_PATTERN = re.compile(r"\d[\d ,.]*\d|\d")


def parse_money_text(text):
    """Read the number-like part of some text as a Decimal, or None.

    Handles "1,234.56", "115.78", "1 416,00" and "1.416,00". If a comma is
    followed by exactly 2 digits at the end, that comma is the decimal point
    (European style) and the dots are thousands separators. Otherwise the
    commas are thousands separators.
    """
    # Find the number-like part. No digits means nothing to read.
    match = NUMBER_RUN_PATTERN.search(text)
    if match is None:
        return None

    # Remove the spaces (they separate thousands, like "1 416").
    number_text = match.group(0).replace(" ", "")

    # Decide which character is the decimal point.
    if "," in number_text:
        last_comma = number_text.rfind(",")
        after_comma = number_text[last_comma + 1:]
        if len(after_comma) == 2 and after_comma.isdigit():
            # European style: the last comma is the decimal point. Remove the
            # dots and any other commas that came before it.
            before_comma = number_text[:last_comma].replace(".", "").replace(",", "")
            number_text = before_comma + "." + after_comma
        else:
            number_text = number_text.replace(",", "")

    try:
        return Decimal(number_text)
    except InvalidOperation:
        return None


def quote_has_number(quote, value):
    # True if some number in the quote equals the value. Every number-like
    # part is tried, because a quote like "TVA 20 % 236,00 EUR" has a rate
    # before the amount.
    try:
        wanted = Decimal(value)
    except (InvalidOperation, TypeError):
        return False

    for run in NUMBER_RUN_PATTERN.findall(quote):
        parsed = parse_money_text(run)
        if parsed is not None and parsed == wanted:
            return True
    return False


def squash(text):
    # Collapse all runs of spaces/newlines into one space and lowercase it,
    # so layout and capitalization do not matter when comparing.
    return " ".join(text.split()).lower()


def check_auto_rules(extraction, text, source, db_path=DB_PATH, assume_known_vendor=False):
    """Run every auto-approve rule. Returns (ok, reasons).

    reasons is a list of plain-English strings, one per failed rule.
    All rules run, so the list holds every problem, not just the first.

    assume_known_vendor=True treats the known-vendor rule as passed and reads
    no database (used by the evals, where no vendor history exists).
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

        # For money fields, the number in the quote must equal the value.
        # The quote is read as a number, so "$1,234.56" and "1 416,00 EUR"
        # both work.
        if field_name in NUMBER_FIELDS:
            if field.value is None or not quote_has_number(quote, field.value):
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

    # Rule e: a human must have approved this vendor before. When
    # assume_known_vendor is True this rule is skipped and the database is
    # never read.
    if not assume_known_vendor:
        if not vendor_was_approved(vendor_value, db_path):
            reasons.append("New vendor: first invoice always needs a human check")

    # Rule f: a date like 03/04/26 could be read two ways, so a human must
    # check it. Only the date's own quote is looked at, and a missing date
    # has no quote to check.
    date_field = extraction.date
    if date_field.status != "missing" and date_field.source_quote:
        if date_is_ambiguous(date_field.source_quote):
            reasons.append("Date is ambiguous: could be day/month or month/day")

    # Rule g: the vendor value must agree with its quote. Both are cleaned
    # (lowercase, no punctuation) and one must contain the other.
    vendor_field = extraction.vendor
    if quote_is_in_text(vendor_field, squashed_text) and vendor_field.value is not None:
        value_clean = clean_name(vendor_field.value)
        quote_clean = clean_name(vendor_field.source_quote)
        agrees = False
        if value_clean != "" and quote_clean != "":
            if value_clean in quote_clean or quote_clean in value_clean:
                agrees = True
        if not agrees:
            reasons.append("Vendor: value does not match its quote")

    # Rule h: a currency that was read directly (status "verified") must
    # appear in its quote, or be written as a known alias like "canadian dollar".
    # A guessed currency ("interpretation") is left to the gate rules.
    currency_field = extraction.currency
    if currency_field.status == "verified" and quote_is_in_text(currency_field, squashed_text):
        code = str(currency_field.value).upper()
        quote_lower = currency_field.source_quote.lower()
        agrees = False
        if code.lower() in quote_lower:
            agrees = True
        if code in CURRENCY_ALIASES:
            for alias in CURRENCY_ALIASES[code]:
                if alias in quote_lower:
                    agrees = True
        if not agrees:
            reasons.append("Currency: value does not match its quote")

    # Rule i: the date value must be the date written in its quote.
    date_field_for_match = extraction.date
    if quote_is_in_text(date_field_for_match, squashed_text) and date_field_for_match.value is not None:
        dates_read = read_dates(date_field_for_match.source_quote)
        if len(dates_read) == 0:
            reasons.append("Date: could not read the date in its quote")
        elif date_field_for_match.value not in dates_read:
            reasons.append("Date: value does not match its quote")

    ok = len(reasons) == 0
    return (ok, reasons)
