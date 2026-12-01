"""Structured invoice field extraction via OpenAI structured outputs."""

import logging
import os
import re
from typing import Literal

from openai import OpenAI
from pydantic import BaseModel

logger = logging.getLogger(__name__)

EXTRACTION_MODEL = "gpt-4o-2024-08-06"

Status = Literal["verified", "interpretation", "missing"]

Category = Literal[
    "software",
    "utilities",
    "telecom",
    "professional services",
    "repairs & maintenance",
    "printing & marketing",
    "meals & dining",
    "office supplies",
    "travel",
    "other",
]

# Fields subject to human approval before being written downstream. `category`
# is deliberately excluded — it's a best-effort classification, not a value
# that needs sign-off.
APPROVAL_GATED_FIELDS = ("vendor", "date", "amount", "tax", "currency")


class FieldValue(BaseModel):
    value: str | None
    confidence: float
    status: Status
    # NEW: the exact words copied from the invoice text, character for character
    # (e.g. "$494.38"). It is "" when the field is missing. No default value,
    # because OpenAI structured outputs needs every field to be required.
    source_quote: str


class CategoryFieldValue(BaseModel):
    value: Category | None
    confidence: float
    status: Status


class InvoiceExtraction(BaseModel):
    vendor: FieldValue
    date: FieldValue
    amount: FieldValue
    tax: FieldValue
    currency: FieldValue
    category: CategoryFieldValue
    # NEW: the amount before tax. Status is "missing" if the invoice has no
    # subtotal line. It is not approval-gated and is not saved in the database.
    subtotal: FieldValue


_SYSTEM_PROMPT = """You are an invoice data extraction assistant. You will be given the raw \
text of an invoice and must extract seven fields: vendor, date, amount, tax, currency, category, \
and subtotal.

For each field, return:
- value: the extracted value as a string, or null if it cannot be determined
- confidence: a float between 0.0 and 1.0 reflecting how confident you are in the value
- status: one of
  - "verified": the value is explicitly and unambiguously present in the text
  - "interpretation": the value had to be inferred, normalized, or reconstructed \
(e.g. category is not stated but implied by vendor/line items, or a date format was ambiguous)
  - "missing": the field could not be determined from the text at all (value should be null \
and confidence should be 0.0)
- source_quote: the exact words you copied from the invoice text for this field (see rules below)

Rules for source_quote (category does not have one):
- source_quote must be copied from the invoice text exactly, character for character. Never \
retype, reformat, or fix it.
- Keep it short: just the value and its label if needed (e.g. "Total: $494.38").
- Use "" (an empty string) when the field is missing.

Guidelines:
- vendor: the company or person who issued the invoice / is being paid. If the vendor name in \
the text has letter-spacing or is split into individual characters/words (e.g. "A C M E", \
"A-C-M-E", "Ac me Corp" from an OCR artifact), join it back into the normal form (e.g. "ACME") \
and mark status as "interpretation" since you altered the raw text. If the name appears normally \
spaced already, use status "verified".
- date: the invoice date (not due date unless invoice date is absent), normalized to YYYY-MM-DD \
if possible; if normalization is uncertain, still provide your best value but mark status as \
"interpretation".
- amount: the total amount due/payable, as a plain number string (no currency symbols).
- tax: the tax amount, as a plain number string. Only use "0" with status "verified" when the \
document EXPLICITLY states that there is no tax, zero tax, or that it is tax-exempt (e.g. "Tax: \
$0.00", "No tax", "Tax exempt", "0% tax"). Never infer "0" merely because the total equals the \
subtotal, or because no tax line appears near the total, or by subtracting visible amounts — \
that is an inference, not an explicit statement. If tax is not explicitly stated one way or \
another, use status "missing" (value null, confidence 0.0), even if you suspect there is no tax.
- currency: the ISO 4217 currency code (e.g. "CAD", "USD", "EUR"). Use status "verified" if the \
code or an unambiguous symbol/name tied to one currency (e.g. "CAD$", "C$", "US Dollars") is \
printed on the document. Use status "interpretation" if you inferred it from context (e.g. a \
bare "$" plus a Canadian vendor address, or the language/locale of the document) rather than an \
explicit code or unambiguous symbol. Use status "missing" if there is no basis to determine it.
- subtotal: the amount before tax. If the invoice does not show a subtotal, mark it "missing".
- category: pick EXACTLY ONE label from this fixed list — no other value is allowed: \
"software", "utilities", "telecom", "professional services", "repairs & maintenance", \
"printing & marketing", "meals & dining", "office supplies", "travel", "other". If nothing on \
the list clearly fits, use "other". This is almost always an inference from context, so it is \
usually "interpretation" unless the document explicitly states one of these exact category \
names verbatim.

Be conservative with confidence: only use high confidence (>0.9) for values that are explicit \
and unambiguous in the text.
"""

_VISION_CAVEAT = """ IMPORTANT: This text was produced by OCR/vision-based extraction from a scanned or photographed \
document, not extracted directly from a digital PDF. It may contain misreads: garbled characters, \
merged or dropped digits, misrecognized punctuation, or misaligned columns (especially in \
numbers, dates, and currency symbols). Treat the text with appropriate skepticism:
- Lower your confidence scores across the board relative to what you'd assign for clean digital \
text, especially for numeric fields (amount, tax, date) where a single misread digit changes \
the value.
- If a value looks internally inconsistent (e.g. amount doesn't match a visible subtotal + tax, \
or a date is malformed), still provide your best-guess value but mark it as "interpretation" \
and lower confidence rather than "verified".
- Only use "verified" status when the OCR text is clean and unambiguous for that specific field.
"""


# NEW: subtotal is included so the confidence/missing guard also checks it.
_FIELD_NAMES = ("vendor", "date", "amount", "tax", "currency", "category", "subtotal")

INTERPRETATION_CONFIDENCE_CAP = 0.9

_TAX_KEYWORDS = ("tax", "hst", "gst", "exempt", "registered")
_TAX_KEYWORD_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(keyword) for keyword in _TAX_KEYWORDS) + r")\b",
    re.IGNORECASE,
)


def _enforce_confidence_rules(extraction: InvoiceExtraction) -> InvoiceExtraction:
    """Enforce confidence/value invariants the model isn't guaranteed to follow.

    - status "missing" => value None, confidence 0.0
    - status "interpretation" => confidence capped at INTERPRETATION_CONFIDENCE_CAP
    - confidence always clamped to [0.0, 1.0]

    Logs a warning for each field it has to correct.
    """
    for name in _FIELD_NAMES:
        field: FieldValue = getattr(extraction, name)

        # NEW: category has no source_quote, so only check the quote on the other fields.
        has_leftover_quote = False
        if name != "category" and field.source_quote != "":
            has_leftover_quote = True

        # NEW: a missing field with a leftover quote also counts as a problem.
        if field.status == "missing" and (
            field.value is not None or field.confidence != 0.0 or has_leftover_quote
        ):
            logger.warning(
                "Field %r has status 'missing' but value=%r confidence=%r; forcing value=None confidence=0.0",
                name,
                field.value,
                field.confidence,
            )
            field.value = None
            field.confidence = 0.0
            # NEW: a missing field has nothing to quote, so clear the quote too.
            if name != "category":
                field.source_quote = ""

        if field.status == "interpretation" and field.confidence > INTERPRETATION_CONFIDENCE_CAP:
            logger.warning(
                "Field %r has status 'interpretation' with confidence=%r exceeding cap %r; clamping",
                name,
                field.confidence,
                INTERPRETATION_CONFIDENCE_CAP,
            )
            field.confidence = INTERPRETATION_CONFIDENCE_CAP

        clamped = min(1.0, max(0.0, field.confidence))
        if clamped != field.confidence:
            logger.warning(
                "Field %r confidence=%r out of [0.0, 1.0]; clamping to %r",
                name,
                field.confidence,
                clamped,
            )
            field.confidence = clamped

    return extraction


def _guard_unsubstantiated_zero_tax(extraction: InvoiceExtraction, text: str) -> InvoiceExtraction:
    """Distrust a "0" tax value with no textual anchor, regardless of status.

    If tax.value == "0" but none of the tax-related keywords appear anywhere
    in the source text as whole words, the model likely inferred zero tax
    rather than reading an explicit statement. Downgrade to missing.
    """
    tax = extraction.tax
    if tax.value == "0" and not _TAX_KEYWORD_PATTERN.search(text):
        logger.warning(
            "tax field is '0' (status=%r) but no tax-related keyword %r found in source text; "
            "downgrading to missing",
            tax.status,
            _TAX_KEYWORDS,
        )
        tax.status = "missing"
        tax.value = None
        tax.confidence = 0.0

    return extraction


def extract_invoice(text: str, source: Literal["digital", "vision"], client: OpenAI | None = None) -> InvoiceExtraction:
    """Extract structured invoice fields from raw text.

    `text` and `source` are the output of the M2 text-extraction module
    ({"text": ..., "source": "digital"|"vision"}).

    Returns a validated InvoiceExtraction with per-field confidence and status.
    """
    system_prompt = _SYSTEM_PROMPT
    if source == "vision":
        system_prompt += _VISION_CAVEAT

    client = client or OpenAI(api_key=os.environ["OPENAI_API_KEY"])

    completion = client.chat.completions.parse(
        model=EXTRACTION_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Invoice text:\n\n{text}"},
        ],
        response_format=InvoiceExtraction,
        temperature=0,
    )

    message = completion.choices[0].message
    if message.refusal:
        raise ValueError(f"Model refused extraction: {message.refusal}")

    parsed = _guard_unsubstantiated_zero_tax(message.parsed, text)
    return _enforce_confidence_rules(parsed)
