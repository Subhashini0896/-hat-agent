"""Demo: five refund requests and the human decisions that follow them."""

import os

# Fresh ledger per demo run, deleted BEFORE importing agent (the import
# opens the ledger file). A real system would never delete its ledger.
if os.path.exists("hat_ledger.jsonl"):
    os.remove("hat_ledger.jsonl")

from agent import (  # noqa: E402
    CASES,
    LEDGER_PATH,
    REFUNDS,
    ApprovalRefused,
    approve,
    handle_request,
    ledger,
    reject,
    resume,
)


def ask(message, requested_by):
    print(f"\n{requested_by}: {message}")
    case_id, result = handle_request(message, requested_by)
    print(f"Agent: {result}")
    return case_id


def human(action, *args):
    """Run approve() or reject() and show what the system said."""
    try:
        print(f"  {args[1]} tries to {action.__name__}: {action(*args)}")
        return True
    except ApprovalRefused as refused:
        print(f"  {args[1]} tries to {action.__name__}: REFUSED - {refused}")
        return False


# 1. Small refund: inside the agent's own authority. No human involved.
ask("Refund AED 300 for order A1001", "sara.m")

# 2. AED 2,500: above the agent's limit. It waits; a supervisor approves.
case = ask("Refund AED 2,500 for order A2002", "sara.m")
human(approve, case, "fatima.k", "Item arrived damaged; photos on the ticket.")
print(f"Agent: {resume(case)}")

# 3. AED 25,000: above the supervisor's limit too. The supervisor is
#    refused; the Finance Director can approve.
case = ask("Refund AED 25,000 for order A3003", "sara.m")
human(approve, case, "fatima.k", "Whole shipment recalled by the manufacturer.")
human(approve, case, "layla.h", "Whole shipment recalled by the manufacturer.")
print(f"Agent: {resume(case)}")

# 4. A supervisor asks for a refund and tries to approve it himself. Refused;
#    a second supervisor then rejects it, and it never pays.
case = ask("Refund AED 3,000 for order A3003", "omar.s")
human(approve, case, "omar.s", "Trust me.")
human(reject, case, "fatima.k", "No fault found with the goods.")
print(f"Agent: {resume(case)}")

# 5. More than the order cost. No approver can waive this one.
case = ask("Refund AED 900 for order A1001", "sara.m")
human(approve, case, "layla.h", "Goodwill gesture.")

print(f"\nRefunds actually paid: {len(REFUNDS)} of 5 requested "
      f"(AED {sum(r['amount'] for r in REFUNDS):,.2f})")
print("Case status: " + ", ".join(f"{c['case_id']}={c['status']}" for c in CASES.values()))

print("\n--- VSL ledger report (" + LEDGER_PATH + ") ---")
verdicts = ledger.enforcement_by_decision()
print(f"decisions with enforcement BEFORE_ACTION: "
      f"{sum(v.value == 'BEFORE_ACTION' for v in verdicts.values())} of {len(verdicts)}")
for entry in ledger.store.all_entries():
    if entry.entry_type.value == "HUMAN_AUTHORISED_TRANSITION":
        p = entry.payload
        print(f"human authorisation: case {p['case_id']} by {p['authorised_by']} ({p['authority']})")
open_terminals = ledger.audit().violations.get("terminal_has_human_authorised_transition", [])
print(f"terminal states with no human authorisation (rejected or blocked): {len(open_terminals)}")
print(f"ledger integrity check: {'PASS' if ledger.verify_integrity() else 'FAIL'}")
