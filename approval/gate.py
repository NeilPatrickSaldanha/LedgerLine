"""Decides whether an extracted invoice can be auto-approved or needs human review."""

import re

from llm.extract_invoice import APPROVAL_GATED_FIELDS

# A field below this confidence is treated as a problem.
THRESHOLD = 0.85

# A guessed CAD currency also needs at least this much confidence to be
# auto-approved on evidence, even if the evidence itself looks good.
CURRENCY_EVIDENCE_FLOOR = 0.5


def has_canadian_evidence(text):
    # Check for HST, GST, or QST as whole words, case-insensitive.
    if re.search(r"\b(HST|GST|QST)\b", text, re.IGNORECASE):
        return True

    # Check for a tax registration number like RT0001.
    if re.search(r"\bRT\d{4}\b", text):
        return True

    return False


def has_us_evidence(text):
    # Check for "USA", case-insensitive.
    if re.search(r"\bUSA\b", text, re.IGNORECASE):
        return True

    # Check for "United States", case-insensitive.
    if re.search(r"\bUnited States\b", text, re.IGNORECASE):
        return True

    # Check for a state code + ZIP code pattern, like "TX 78702".
    if re.search(r"\b[A-Z]{2} \d{5}\b", text):
        return True

    return False


def check_gate(extraction, text):
    """Decide if an extraction can be auto-approved.

    Returns a tuple: (status, problem_fields).
    status is "auto_approved" if there are no problems, otherwise "pending".
    """
    problem_fields = []

    # Look at each field that needs human approval.
    for field_name in APPROVAL_GATED_FIELDS:
        field = getattr(extraction, field_name)

        # Special case: a currency that was guessed (not read directly from
        # the document) is a problem, unless it's CAD with supporting
        # Canadian evidence and no conflicting US evidence in the text.
        if field_name == "currency" and field.status == "interpretation":
            if (
                field.value == "CAD"
                and has_canadian_evidence(text)
                and not has_us_evidence(text)
                and field.confidence >= CURRENCY_EVIDENCE_FLOOR
            ):
                # Enough Canadian evidence, no US evidence, and confidence
                # is high enough: not a problem.
                continue
            else:
                # Not CAD, or not enough evidence, or conflicting US
                # evidence, or confidence too low: a problem.
                problem_fields.append(field_name)
                continue

        # Normal rule: missing fields or low confidence are problems.
        if field.status == "missing" or field.confidence < THRESHOLD:
            problem_fields.append(field_name)

    # If we found any problems, the invoice needs human review.
    if len(problem_fields) > 0:
        return ("pending", problem_fields)

    return ("auto_approved", [])


def percent_text(confidence):
    # Turn a confidence like 0.80 into the whole number 80.
    return round(confidence * 100)


def explain_problems(extraction, text, problem_fields):
    """Give a plain-English reason for each problem field.

    Returns a list of strings, one per field in problem_fields, in the
    same order. For example: "Currency: guessed USD, not printed on the document".
    """
    reasons = []

    for field_name in problem_fields:
        field = getattr(extraction, field_name)

        # A label like "Currency" from the field name "currency".
        label = field_name.capitalize()

        # First matching rule wins.
        if field.status == "missing":
            reason = f"{label}: not found on the document"
        elif field_name == "currency" and field.status == "interpretation" and field.value == "CAD":
            if has_us_evidence(text):
                reason = "Currency: guessed CAD, but the text looks American"
            elif not has_canadian_evidence(text):
                reason = "Currency: guessed CAD, no Canadian tax number found"
            else:
                # The evidence is fine, so the confidence must be below
                # CURRENCY_EVIDENCE_FLOOR.
                reason = f"Currency: only {percent_text(field.confidence)}% sure"
        elif field_name == "currency" and field.status == "interpretation":
            reason = f"Currency: guessed {field.value}, not printed on the document"
        else:
            reason = (
                f"{label}: only {percent_text(field.confidence)}% sure "
                f"(needs {percent_text(THRESHOLD)}%)"
            )

        reasons.append(reason)

    return reasons
