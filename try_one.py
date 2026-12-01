# PURPOSE: This is a learning/inspection tool. It runs one PDF through
# text extraction -> LLM extraction -> gate and prints what each stage
# produced, so I can compare it with the real document. It does NOT save
# anything. The real pipeline (watcher -> process_file -> database) comes in M6.

import os
import sys

from dotenv import load_dotenv

# Make sure Python can find our own folders (extraction, llm, approval)
# even if this script is run from somewhere other than the project root.
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Load the API key from the .env file. override=True means the .env value
# wins over anything already set in the terminal.
load_dotenv(override=True)

from extraction.extract import extract_text
from llm.extract_invoice import extract_invoice
from approval.decide import decide

# The six fields we print in stage 2, in a fixed order.
# NEW: subtotal is added to the list so it prints as its own line too.
FIELD_NAMES = ["vendor", "date", "amount", "tax", "currency", "category", "subtotal"]


def main():
    # The PDF path must be given on the command line. If not, show how to
    # use the script and stop.
    if len(sys.argv) < 2:
        print('Usage: python3 try_one.py "path/to/file.pdf"')
        return

    pdf_path = sys.argv[1]

    # ---------------------------------------------------------------
    # Stage 1: pull the raw text out of the PDF.
    # ---------------------------------------------------------------
    print("=== STAGE 1: TEXT ===")
    result = extract_text(pdf_path)
    text = result["text"]
    source = result["source"]

    # "digital" means the PDF had real text; "vision" means it was scanned
    # and an image model had to read it.
    print("source:", source)
    print("characters:", len(text))
    print("--- full text ---")
    print(text)
    print("--- end of text ---")
    input("Press Enter for next stage...")

    # ---------------------------------------------------------------
    # Stage 2: ask the LLM to pull out the six fields.
    # ---------------------------------------------------------------
    print("=== STAGE 2: LLM FIELDS ===")
    extraction = extract_invoice(text, source)

    # NEW: print one line per field in the format:
    # field | value | confidence | status | quote
    # Category has no source_quote, so its quote column shows "(none)".
    for field_name in FIELD_NAMES:
        field = getattr(extraction, field_name)
        if field_name == "category":
            quote = "(none)"
        else:
            quote = field.source_quote
        print(field_name, "|", field.value, "|", field.confidence, "|", field.status, "|", quote)
    input("Press Enter for next stage...")

    # ---------------------------------------------------------------
    # Stage 3: run the approval gate and show the decision.
    # ---------------------------------------------------------------
    print("=== STAGE 3: GATE ===")
    # decide() runs the gate and then the strict auto-approve rules.
    status, problem_fields, reasons = decide(extraction, text, source)

    # "auto_approved" means nothing needs a human; anything else is held.
    if status == "auto_approved":
        print("AUTO-APPROVED")
    else:
        print("HUMAN REVIEW")
        for reason in reasons:
            print("  -", reason)


main()
