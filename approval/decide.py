"""Final decision: gate first, then the strict auto-approve rules."""

from approval.auto_rules import check_auto_rules
from approval.gate import check_gate, explain_problems
from config import AUTO_APPROVE_ENABLED
from db.ledger import DB_PATH


def decide(extraction, text, source, db_path=DB_PATH, assume_known_vendor=False):
    """Returns (status, problem_fields, reasons).

    status is "auto_approved" or "pending".
    assume_known_vendor=True skips the known-vendor rule (used by the evals).
    """
    # Step 1: the confidence gate. If it holds the invoice, we are done.
    gate_status, problem_fields = check_gate(extraction, text)
    if gate_status == "pending":
        gate_reasons = explain_problems(extraction, text, problem_fields)
        return ("pending", problem_fields, gate_reasons)

    # Step 2: the master switch. If off, a human sees everything.
    if not AUTO_APPROVE_ENABLED:
        return ("pending", [], ["Auto-approve is switched off"])

    # Step 3: the strict auto-approve rules.
    ok, rule_reasons = check_auto_rules(
        extraction, text, source, db_path, assume_known_vendor=assume_known_vendor
    )
    if ok:
        return ("auto_approved", [], [])
    return ("pending", [], rule_reasons)
