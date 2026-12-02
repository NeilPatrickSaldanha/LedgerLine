# PURPOSE: score the real pipeline code against known-correct answers.
# Usage: python3 run_evals.py <pdf_folder> [--reuse]
#        python3 run_evals.py --inject   (corrupt saved results on purpose; no API calls)
#
# It does NOT touch the real database, inbox/, processed/ or failed/.
# (It deliberately does not import pipeline.py, which opens the database.)
# --reuse skips every API call and re-scores the saved evals/results.json.

import csv
import json
import os
import sys
import time

from dotenv import load_dotenv

# Make sure Python can find our own folders even if run from elsewhere.
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Load the API key from .env (the .env value wins over the terminal).
load_dotenv(override=True)

from approval.decide import decide
from db.ledger import to_cents
from evals.inject import INJECTIONS
from evals.compare import same_amount, same_currency, same_date, same_tax, same_vendor
from extraction.extract import extract_text
from llm.extract_invoice import EXTRACTION_MODEL, InvoiceExtraction, extract_invoice

ANSWERS_PATH = os.path.join(PROJECT_ROOT, "evals", "answers.csv")
RESULTS_PATH = os.path.join(PROJECT_ROOT, "evals", "results.json")
REPORT_PATH = os.path.join(PROJECT_ROOT, "evals", "report.txt")
INJECTION_REPORT_PATH = os.path.join(PROJECT_ROOT, "evals", "injection_report.txt")

# The five fields that are scored, in report order.
SCORED_FIELDS = ["vendor", "date", "amount", "tax", "currency"]


def read_answers():
    # Read evals/answers.csv into a list of row dicts, sorted by file name.
    rows = []
    with open(ANSWERS_PATH, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            rows.append(row)
    rows.sort(key=lambda row: row["file"])
    return rows


def run_one_doc(pdf_path):
    # Run one PDF through the real pipeline code (no saving, no moving).
    # Returns a result dict with everything we want to keep.
    text_result = extract_text(pdf_path)
    text = text_result["text"]
    source = text_result["source"]

    extraction = extract_invoice(text, source)
    status, problem_fields, reasons = decide(extraction, text, source, assume_known_vendor=True)

    return {
        "text": text,
        "source": source,
        "extraction": extraction.model_dump(),
        "status": status,
        "problem_fields": problem_fields,
        "reasons": reasons,
        "error": None,
    }


def rerun_decide(saved):
    # For --reuse: rebuild the extraction object from the saved dict and run
    # decide again, so rule changes show up without any API call.
    extraction = InvoiceExtraction.model_validate(saved["extraction"])
    status, problem_fields, reasons = decide(
        extraction, saved["text"], saved["source"], assume_known_vendor=True
    )
    saved["status"] = status
    saved["problem_fields"] = problem_fields
    saved["reasons"] = reasons
    return saved


def score_doc(row, result):
    # Compare the five fields with the expected answers.
    # Returns the list of field names that are wrong.
    extraction = InvoiceExtraction.model_validate(result["extraction"])
    notes = row.get("notes") or ""
    ambiguous = notes.startswith("AMBIGUOUS_DATE")

    # Amount is compared in cents, using the amount the model extracted.
    got_cents = to_cents(extraction.amount.value)

    wrong = []
    if not same_vendor(row["vendor"], extraction.vendor.value):
        wrong.append("vendor")
    if not same_date(row["date"], extraction.date.value, ambiguous):
        wrong.append("date")
    if not same_amount(row["amount"], got_cents):
        wrong.append("amount")
    if not same_tax(row["tax"], extraction.tax.value):
        wrong.append("tax")
    if not same_currency(row["currency"], extraction.currency.value):
        wrong.append("currency")
    return wrong


def pick_bucket(wrong_fields, status):
    # good: all right and would auto-approve.   safe: all right but held.
    # caught: something wrong and held.         MISSED: something wrong and
    # would auto-approve (the dangerous one).
    if len(wrong_fields) == 0:
        if status == "auto_approved":
            return "good"
        return "safe"
    if status == "auto_approved":
        return "MISSED"
    return "caught"


def run_injection_test():
    # Take saved extractions that are correct and would auto-approve, corrupt
    # ONE field on purpose, and check that the decision becomes HELD.
    # Reads evals/results.json only. No API calls, no database.
    if not os.path.isfile(RESULTS_PATH):
        print("No evals/results.json yet. Run python3 run_evals.py <pdf_folder> first.")
        return

    with open(RESULTS_PATH, encoding="utf-8") as f:
        saved_results = json.load(f)

    # Step 1: pick the base docs: digital, no error, and auto-approved when
    # NOT corrupted, so a held result can only come from the corruption.
    base_docs = []
    for file_name in sorted(saved_results.keys()):
        result = saved_results[file_name]
        if result.get("error"):
            continue
        if result["source"] != "digital":
            continue
        extraction = InvoiceExtraction.model_validate(result["extraction"])
        status, problem_fields, reasons = decide(
            extraction, result["text"], result["source"], assume_known_vendor=True
        )
        if status == "auto_approved":
            base_docs.append({"file": file_name, "extraction": extraction, "text": result["text"], "source": result["source"]})

    # Step 2: run every injection on every base doc.
    stats = {}
    caught_reasons = {}
    missed_list = []
    for injection_name, injection_function in INJECTIONS:
        stats[injection_name] = {"tried": 0, "caught": 0, "missed": 0}
        caught_reasons[injection_name] = {}

    for doc in base_docs:
        for injection_name, injection_function in INJECTIONS:
            corrupted = injection_function(doc["extraction"], doc["text"])
            if corrupted is None:
                continue

            stats[injection_name]["tried"] += 1
            status, problem_fields, reasons = decide(
                corrupted, doc["text"], doc["source"], assume_known_vendor=True
            )

            if status == "auto_approved":
                # The corruption slipped through: a gap in the safety checks.
                stats[injection_name]["missed"] += 1
                missed_list.append(f"{doc['file']}  +  {injection_name}")
            else:
                stats[injection_name]["caught"] += 1
                for reason in reasons:
                    if reason in caught_reasons[injection_name]:
                        caught_reasons[injection_name][reason] += 1
                    else:
                        caught_reasons[injection_name][reason] = 1

    # Step 3: build the report.
    lines = []
    lines.append("INJECTION REPORT")
    lines.append("")
    lines.append(f"Base docs used (digital and auto-approved when not corrupted): {len(base_docs)}")
    lines.append("")

    header = "injection".ljust(30) + "tried".ljust(8) + "caught".ljust(8) + "missed"
    lines.append(header)
    lines.append("-" * len(header))
    for injection_name, injection_function in INJECTIONS:
        row = stats[injection_name]
        lines.append(
            injection_name.ljust(30) + str(row["tried"]).ljust(8) + str(row["caught"]).ljust(8) + str(row["missed"])
        )
    lines.append("")

    lines.append("MISSED COMBINATIONS (corrupted but still would auto-approve)")
    if len(missed_list) == 0:
        lines.append("  (none)")
    for item in missed_list:
        lines.append(f"  {item}")
    lines.append("")

    lines.append("REASONS THAT CAUGHT EACH INJECTION")
    for injection_name, injection_function in INJECTIONS:
        lines.append(f"  {injection_name}:")
        reason_counts = caught_reasons[injection_name]
        if len(reason_counts) == 0:
            lines.append("    (nothing caught it)")
        sorted_reasons = sorted(reason_counts.items(), key=lambda pair: pair[1], reverse=True)
        for reason, count in sorted_reasons:
            lines.append(f"    {count} x {reason}")

    # Step 4: print it and save it with a timestamp.
    for line in lines:
        print(line)

    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(INJECTION_REPORT_PATH, "w", encoding="utf-8") as f:
        f.write(f"Run at: {stamp}\n\n")
        for line in lines:
            f.write(line + "\n")


def main():
    # Read the command line: a folder, and an optional --reuse flag.
    args = []
    reuse = False
    inject = False
    for arg in sys.argv[1:]:
        if arg == "--reuse":
            reuse = True
        elif arg == "--inject":
            inject = True
        else:
            args.append(arg)

    # --inject only reads the saved results, so no folder is needed.
    if inject:
        run_injection_test()
        return

    if len(args) < 1:
        print("Usage: python3 run_evals.py <pdf_folder> [--reuse | --inject]")
        return
    pdf_folder = args[0]

    rows = read_answers()

    # With --reuse, load the saved results. Otherwise start empty.
    saved_results = {}
    if reuse:
        with open(RESULTS_PATH, encoding="utf-8") as f:
            saved_results = json.load(f)

    # ---------------------------------------------------------------
    # Step 1: get a result for every doc.
    # ---------------------------------------------------------------
    results = {}
    for row in rows:
        file_name = row["file"]
        pdf_path = os.path.join(pdf_folder, file_name)

        if reuse:
            # No API calls: use the saved result and just re-run decide.
            if file_name not in saved_results:
                results[file_name] = {"error": "no saved result"}
            elif saved_results[file_name].get("error"):
                results[file_name] = saved_results[file_name]
            else:
                try:
                    results[file_name] = rerun_decide(saved_results[file_name])
                except Exception as error:
                    results[file_name] = {"error": f"{type(error).__name__}: {error}"}
            print(f"reused {file_name}")
            continue

        if not os.path.isfile(pdf_path):
            results[file_name] = {"error": "MISSING FILE"}
            print(f"MISSING FILE {file_name}")
            continue

        try:
            results[file_name] = run_one_doc(pdf_path)
            print(f"done {file_name}")
        except Exception as error:
            results[file_name] = {"error": f"{type(error).__name__}: {error}"}
            print(f"ERROR {file_name}: {error}")

    # Save everything so --reuse can score again for free.
    if not reuse:
        with open(RESULTS_PATH, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)

    # ---------------------------------------------------------------
    # Step 2: score every doc.
    # ---------------------------------------------------------------
    scored = []
    for row in rows:
        file_name = row["file"]
        result = results[file_name]

        entry = {"file": file_name, "row": row, "result": result}
        if result.get("error"):
            entry["wrong"] = []
            entry["bucket"] = "error"
            entry["final"] = "-"
            entry["source"] = "-"
        else:
            wrong = score_doc(row, result)
            entry["wrong"] = wrong
            entry["source"] = result["source"]
            if result["status"] == "auto_approved":
                entry["final"] = "WOULD AUTO-APPROVE"
            else:
                entry["final"] = "HELD"
            entry["bucket"] = pick_bucket(wrong, result["status"])
        scored.append(entry)

    # ---------------------------------------------------------------
    # Step 3: build the report as a list of lines.
    # ---------------------------------------------------------------
    lines = []
    lines.append("EVAL REPORT")
    lines.append("")

    # The table, one line per doc.
    header = "doc".ljust(52) + "source".ljust(9) + "wrong fields".ljust(26) + "final status".ljust(20) + "bucket"
    lines.append(header)
    lines.append("-" * len(header))
    for entry in scored:
        if len(entry["wrong"]) == 0:
            wrong_text = "-"
        else:
            wrong_text = ", ".join(entry["wrong"])
        if entry["bucket"] == "error":
            wrong_text = entry["result"]["error"][:24]
        lines.append(
            entry["file"][:50].ljust(52)
            + entry["source"].ljust(9)
            + wrong_text.ljust(26)
            + entry["final"].ljust(20)
            + entry["bucket"]
        )
    lines.append("")

    # Summary part 1: correct fields per field name, and fully correct docs.
    ok_docs = []
    for entry in scored:
        if entry["bucket"] != "error":
            ok_docs.append(entry)

    lines.append("CORRECT FIELDS")
    for field_name in SCORED_FIELDS:
        correct = 0
        for entry in ok_docs:
            if field_name not in entry["wrong"]:
                correct += 1
        lines.append(f"  {field_name}: {correct} of {len(ok_docs)}")

    fully_correct = 0
    for entry in ok_docs:
        if len(entry["wrong"]) == 0:
            fully_correct += 1
    lines.append(f"  fully correct docs: {fully_correct} of {len(ok_docs)}")
    lines.append("")

    # Summary part 2: counts per bucket, with the MISSED docs named.
    lines.append("BUCKETS")
    for bucket in ["good", "safe", "caught", "MISSED", "error"]:
        count = 0
        for entry in scored:
            if entry["bucket"] == bucket:
                count += 1
        lines.append(f"  {bucket}: {count}")
    for entry in scored:
        if entry["bucket"] == "MISSED":
            lines.append(f"  MISSED -> {entry['file']} (wrong: {', '.join(entry['wrong'])})")
    lines.append("")

    # Summary part 3: the most common hold reasons.
    reason_counts = {}
    for entry in ok_docs:
        if entry["result"]["status"] != "auto_approved":
            for reason in entry["result"]["reasons"]:
                if reason in reason_counts:
                    reason_counts[reason] += 1
                else:
                    reason_counts[reason] = 1
    sorted_reasons = sorted(reason_counts.items(), key=lambda pair: pair[1], reverse=True)
    lines.append("MOST COMMON HOLD REASONS")
    if len(sorted_reasons) == 0:
        lines.append("  (none)")
    shown = 0
    for reason, count in sorted_reasons:
        if shown >= 10:
            break
        lines.append(f"  {count} x {reason}")
        shown += 1
    lines.append("")

    # Summary part 4: the ambiguous-date docs.
    lines.append("AMBIGUOUS DATES")
    ambiguous_found = False
    for entry in ok_docs:
        notes = entry["row"].get("notes") or ""
        if notes.startswith("AMBIGUOUS_DATE"):
            ambiguous_found = True
            date_field = entry["result"]["extraction"]["date"]
            if entry["result"]["status"] == "auto_approved":
                held_text = "not held"
            else:
                held_text = "held"
            lines.append(
                f"  {entry['file']}: model date {date_field['value']}, status {date_field['status']}, "
                f"confidence {date_field['confidence']}, {held_text}"
            )
    if not ambiguous_found:
        lines.append("  (none)")

    # ---------------------------------------------------------------
    # Step 4: print the report and save it with a timestamp and model name.
    # ---------------------------------------------------------------
    print("")
    for line in lines:
        print(line)

    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write(f"Run at: {stamp}\n")
        f.write(f"Model: {EXTRACTION_MODEL}\n")
        if reuse:
            f.write("Mode: --reuse (saved results, no API calls)\n")
        f.write("\n")
        for line in lines:
            f.write(line + "\n")


# Only run when started from the command line, not when imported.
if __name__ == "__main__":
    main()
