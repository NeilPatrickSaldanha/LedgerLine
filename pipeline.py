"""The full pipeline for one file: text -> LLM fields -> decision -> database."""

import logging
import os
import shutil
import time

from dotenv import load_dotenv

# Load the API key from .env (the .env value wins over the terminal).
load_dotenv(override=True)

from approval.decide import decide
from db.ledger import init_db, insert_invoice
from extraction.extract import extract_text
from llm.extract_invoice import extract_invoice

logger = logging.getLogger(__name__)

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
PROCESSED_DIR = os.path.join(PROJECT_ROOT, "processed")
FAILED_DIR = os.path.join(PROJECT_ROOT, "failed")

# Make sure the database tables exist before the first file arrives.
init_db()


def move_file(path, folder):
    # Move the file into the folder, creating the folder if needed.
    os.makedirs(folder, exist_ok=True)
    name = os.path.basename(path)
    target = os.path.join(folder, name)

    # If that name is taken, add a timestamp so nothing is overwritten.
    if os.path.exists(target):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        base, ext = os.path.splitext(name)
        target = os.path.join(folder, f"{base}-{stamp}{ext}")

    shutil.move(path, target)


def process_file(path):
    """Run one file through the whole pipeline. Never raises."""
    name = os.path.basename(path)

    # Hidden files (like .DS_Store) are ignored completely.
    if name.startswith("."):
        return

    try:
        # Anything that is not a PDF is a warning and goes to failed/.
        if not name.lower().endswith(".pdf"):
            logger.warning("Not a PDF, moving to failed/: %s", name)
            move_file(path, FAILED_DIR)
            return

        # Step 1: get the text out of the PDF.
        result = extract_text(path)
        text = result["text"]
        source = result["source"]

        # Step 2: ask the LLM for the fields.
        extraction = extract_invoice(text, source)

        # Step 3: decide auto-approve or human review.
        status, problem_fields, reasons = decide(extraction, text, source)

        # Step 4: save the row.
        insert_invoice(
            extraction,
            name,
            source,
            status,
            problem_fields=problem_fields,
            problem_reasons=reasons,
        )

        # Step 5: file is done, move it to processed/.
        move_file(path, PROCESSED_DIR)

        # One summary line.
        if status == "auto_approved":
            print(f"{name}: AUTO-APPROVED")
        else:
            print(f"{name}: HUMAN REVIEW - " + "; ".join(reasons))

    except Exception:
        # Something broke: log it, park the file in failed/, keep going.
        logger.exception("Failed to process %s", name)
        try:
            move_file(path, FAILED_DIR)
        except Exception:
            logger.exception("Could not move %s to failed/", name)
