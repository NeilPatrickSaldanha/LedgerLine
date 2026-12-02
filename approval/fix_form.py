"""Checks the text a person typed into the Fix form."""

import typing
from datetime import datetime
from decimal import Decimal, InvalidOperation

from llm.extract_invoice import Category

# The fixed list of categories, taken from the Category type (not copied).
CATEGORY_LIST = list(typing.get_args(Category))


def read_number(text):
    # Turn typed text like "1,234.50" into a Decimal, or None if it is not a
    # plain number. Only digits, one dot and a leading minus are allowed, so
    # letters and things like "NaN" or "1e5" are rejected.
    cleaned = text.strip().replace(",", "")
    if cleaned == "":
        return None

    for character in cleaned:
        if character not in "0123456789.-":
            return None

    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def money_text(number):
    # A Decimal as text with two decimals, like "150.00".
    return str(number.quantize(Decimal("0.01")))


def validate_fix_form(form):
    """form is a dict of the submitted text. Returns (clean_values, errors).

    errors maps a field name to a fixed plain-English message.
    clean_values only has the fields that passed.
    """
    clean_values = {}
    errors = {}

    # vendor: must not be empty.
    vendor = form.get("vendor", "").strip()
    if vendor == "":
        errors["vendor"] = "Vendor cannot be empty."
    else:
        clean_values["vendor"] = vendor

    # date: must be a real date written as YYYY-MM-DD.
    date_text = form.get("date", "").strip()
    date_ok = False
    if len(date_text) == 10:
        try:
            datetime.strptime(date_text, "%Y-%m-%d")
            date_ok = True
        except ValueError:
            date_ok = False
    if date_ok:
        clean_values["date"] = date_text
    else:
        errors["date"] = "Date must look like 2026-01-31."

    # amount: a number greater than zero.
    amount = read_number(form.get("amount", ""))
    if amount is None or amount <= 0:
        errors["amount"] = "Amount must be a number greater than zero, like 150.00."
    else:
        clean_values["amount"] = money_text(amount)

    # tax: blank means unknown (None). Otherwise a number of 0 or more.
    tax_text = form.get("tax", "").strip()
    if tax_text == "":
        clean_values["tax"] = None
    else:
        tax = read_number(tax_text)
        if tax is None or tax < 0:
            errors["tax"] = "Tax must be a number that is 0 or more, or leave it blank."
        else:
            clean_values["tax"] = money_text(tax)

    # currency: exactly 3 letters, saved in uppercase.
    currency = form.get("currency", "").strip()
    if len(currency) == 3 and currency.isascii() and currency.isalpha():
        clean_values["currency"] = currency.upper()
    else:
        errors["currency"] = "Currency must be exactly 3 letters, like CAD."

    # category: must be one from the fixed list.
    category = form.get("category", "").strip()
    if category in CATEGORY_LIST:
        clean_values["category"] = category
    else:
        errors["category"] = "Pick a category from the list."

    return (clean_values, errors)
