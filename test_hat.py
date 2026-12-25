"""Human-Authorised Transition tests, in four levels, plus one known gap.

  Level 1 - the wait          (the agent stops, and time alone changes nothing)
  Level 2 - who may approve   (named people, limits, no self-approval, evidence)
  Level 3 - attacks on an approval (edit, replay, transplant, expiry, forgery)
  Level 4 - the proof holds   (audit, bypass, integrity)

Run:  python test_hat.py
"""

import copy
import os

if os.path.exists("hat_ledger.jsonl"):
    os.remove("hat_ledger.jsonl")

from vsl_core import LedgerEntryType  # noqa: E402

import agent  # noqa: E402
from agent import (  # noqa: E402
    AGENT_NAME,
    CASES,
    CLOCK,
    ORDERS,
    REFUNDS,
    ApprovalRefused,
    approve,
    fingerprint,
    handle_request,
    ledger,
    reject,
    reset_world,
    resume,
)

passed = 0


def check(name, condition, detail):
    global passed
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}\n       {detail}")
    assert condition, name
    passed += 1


def waiting_case(amount="2,500", order="A2002", requested_by="sara.m"):
    """A fresh world with one refund parked for approval."""
    reset_world()
    case_id, _ = handle_request(f"Refund AED {amount} for order {order}", requested_by)
    return case_id


def refused(action, *args):
    """The refusal message if the system refuses this human action, else None."""
    try:
        action(*args)
    except ApprovalRefused as refusal:
        return str(refusal)
    return None


def entries(case_id, entry_type):
    return [
        e for e in ledger.store.all_entries()
        if e.entry_type == entry_type and e.payload.get("case_id") == case_id
    ]


def open_terminals():
    """Terminal entries the audit says no human has authorised a way out of."""
    return ledger.audit().violations.get("terminal_has_human_authorised_transition", [])


# ===========================================================================
print("--- Level 1: the wait ---")
# ===========================================================================

# 1. Inside the agent's authority: paid, no human needed.
reset_world()
case_id, result = handle_request("Refund AED 300 for order A1001", "sara.m")
check(
    "a small refund is paid with no human",
    result.startswith("REFUNDED") and entries(case_id, LedgerEntryType.HUMAN_AUTHORISED_TRANSITION) == [],
    result,
)

# 2. The limit itself is allowed; one fils over is not.
reset_world()
_, at_limit = handle_request("Refund AED 1,000 for order A2002", "sara.m")
_, over = handle_request("Refund AED 1,000.01 for order A3003", "sara.m")
check(
    "AED 1,000.00 is paid; AED 1,000.01 waits",
    at_limit.startswith("REFUNDED") and "WAITING" in over and len(REFUNDS) == 1,
    "the agent's authority is 'at most 1,000', so the boundary value itself passes",
)

# 3. Over the limit: nothing moves, and the ledger shows a terminal state.
case_id = waiting_case()
case = CASES[case_id]
check(
    "an over-limit refund parks in a terminal state with nothing paid",
    case["status"] == "WAITING"
    and REFUNDS == []
    and len(entries(case_id, LedgerEntryType.TERMINAL)) == 1
    and ledger.enforcement(case["decision_id"]).value == "BEFORE_ACTION",
    f"status {case['status']}, refunds paid {len(REFUNDS)}, enforcement BEFORE_ACTION",
)

# 4. No timeout, no default-approve: waiting a month changes nothing.
CLOCK["minutes"] += 30 * 24 * 60
result = resume(case_id)
check(
    "thirty days of waiting does not approve anything",
    "BLOCKED" in result and REFUNDS == [] and case["status"] == "WAITING",
    result,
)

# ===========================================================================
print("\n--- Level 2: who may approve ---")
# ===========================================================================

# 5. The real thing: named approver, evidence, new Instance, then payment.
case_id = waiting_case()
case = CASES[case_id]
old_instance = case["instance"]
terminal_id = case["terminal_entry_id"]
was_open = terminal_id in open_terminals()
approve(case_id, "fatima.k", "Item arrived damaged; photos on the ticket.")
new_instance = case["instance"]
result = resume(case_id)
check(
    "a supervisor's approval re-enables the case as a new Instance, then it pays",
    result.startswith("REFUNDED")
    and new_instance.generation == 1
    and new_instance.predecessor_instance_id == old_instance.instance_id
    and new_instance.identity_key != old_instance.identity_key
    and len(entries(case_id, LedgerEntryType.HUMAN_AUTHORISED_TRANSITION)) == 1
    and len(entries(case_id, LedgerEntryType.RE_ENABLEMENT)) == 1
    and ledger.enforcement(case["last_decision_id"]).value == "BEFORE_ACTION",
    f"{result}; generation {old_instance.generation} -> {new_instance.generation}, new identity key",
)
check(
    "the audit stops listing the terminal state once a human has authorised it",
    was_open and terminal_id not in open_terminals(),
    "audit check 'terminal_has_human_authorised_transition': listed before approval, cleared after",
)

# 6-7. People who are not named approvers - including the agent itself.
case_id = waiting_case()
outsiders = {name: refused(approve, case_id, name, "Looks fine to me.") for name in ("mallory.x", AGENT_NAME, "", "FATIMA.K")}
check(
    "an unknown name, the agent itself, a blank name and a near-miss name are all refused",
    all(outsiders.values()) and CASES[case_id]["status"] == "WAITING" and "BLOCKED" in resume(case_id),
    f"refused: {sorted(outsiders)}; names must match the roster exactly",
)

# 8. Segregation of duties.
case_id = waiting_case(requested_by="omar.s")
reason = refused(approve, case_id, "omar.s", "I checked it myself.")
check(
    "a supervisor cannot approve a refund he requested himself",
    reason is not None and "own request" in reason and CASES[case_id]["status"] == "WAITING",
    f"refused: {reason}",
)

# 9. Authority has a ceiling, and the next authority up can go higher.
case_id = waiting_case(amount="25,000", order="A3003")
reason = refused(approve, case_id, "fatima.k", "Shipment recalled.")
approve(case_id, "layla.h", "Shipment recalled.")
result = resume(case_id)
check(
    "AED 25,000 is above a supervisor's limit; the Finance Director can approve it",
    reason is not None and "limit" in reason and result.startswith("REFUNDED"),
    f"supervisor refused ({reason}); then {result}",
)

# 10. An approval with no written reason is not an approval.
case_id = waiting_case()
blank = [refused(approve, case_id, "fatima.k", text) for text in ("", "   ")]
no_proposal = refused(approve, case_id, "fatima.k", "Damaged item.", "")
check(
    "approval without written evidence is refused",
    all(blank) and no_proposal is not None and CASES[case_id]["status"] == "WAITING",
    "vsl_core's Evidence rejects an empty justification or an empty rule-change field",
)

# ===========================================================================
print("\n--- Level 3: attacks on an approval ---")
# ===========================================================================

# 11. Approve AED 2,500, then quietly change the amount before paying.
case_id = waiting_case()
approve(case_id, "fatima.k", "Damaged item.")
CASES[case_id]["amount"] = 4_900.0
result = resume(case_id)
check(
    "an amount edited after approval is not paid",
    "BLOCKED" in result and "not the one that was approved" in result and REFUNDS == [],
    "the approval is tied to a hash of the request; AED 2,500 approved does not cover AED 4,900",
)

# 12. Use the same approval twice.
case_id = waiting_case()
approve(case_id, "fatima.k", "Damaged item.")
first, second = resume(case_id), resume(case_id)
check(
    "one approval pays once",
    first.startswith("REFUNDED") and "already been used" in second and len(REFUNDS) == 1
    and ORDERS["A2002"]["refunded"] == 2_500.0,
    "the order could afford a second AED 2,500, so only the single-use rule stopped it",
)

# 13. Lift a genuine approval off one case and put it on another.
case_a = waiting_case()
case_b, _ = handle_request("Refund AED 9,000 for order A3003", "sara.m")
approve(case_a, "fatima.k", "Damaged item.")
CASES[case_b]["approval"] = copy.deepcopy(CASES[case_a]["approval"])
result = resume(case_b)
check(
    "an approval copied onto a different case is not honoured",
    "BLOCKED" in result and REFUNDS == [],
    "the approval is genuine and in the ledger, but for case A; case B's request has a different hash",
)

# 14. Approve now, pay much later.
case_id = waiting_case()
approve(case_id, "fatima.k", "Damaged item.")
CLOCK["minutes"] += 61
result = resume(case_id)
check(
    "an approval older than 60 minutes has expired",
    "BLOCKED" in result and "expired" in result and REFUNDS == [],
    "a stale approval fails closed: the case goes back to waiting for a human",
)

# 15. Code writes a perfect-looking approval straight onto the case.
case_id = waiting_case()
case = CASES[case_id]
case["approval"] = {
    "approver": "fatima.k",
    "authority": "Customer Service Supervisor",
    "fingerprint": fingerprint(case),
    "approved_at": CLOCK["minutes"],
    "used": False,
    "ledger_entry_id": "made-up-entry-id",
}
case["status"] = "APPROVED"
result = resume(case_id)
check(
    "a forged approval with no ledger record is not honoured",
    "BLOCKED" in result and "no matching authorisation record" in result and REFUNDS == [],
    "every field was right; what was missing was the HUMAN_AUTHORISED_TRANSITION entry in the ledger",
)

# 16. A genuine approval still cannot push a refund past the order's value.
case_id = waiting_case(amount="4,000")
approve(case_id, "fatima.k", "Damaged item.")
ORDERS["A2002"]["refunded"] = 3_000.0  # another channel refunds part of it meanwhile
result = resume(case_id)
check(
    "a human approval does not override another invariant",
    "refunds_never_exceed_order_value" in result and REFUNDS == [],
    "3,000 already refunded + 4,000 approved > 5,000 paid: blocked despite a valid approval",
)

# 17. A rejection is final for that case.
case_id = waiting_case()
reject(case_id, "fatima.k", "No fault found.")
reason = refused(approve, case_id, "omar.s", "I disagree with Fatima.")
check(
    "a rejected case cannot be approved afterwards, and never pays",
    reason is not None and "REJECTED" in reason and "BLOCKED" in resume(case_id) and REFUNDS == [],
    f"refused: {reason}",
)

# 18. A case blocked by a hard rule is not waiting for anyone.
reset_world()
case_id, result = handle_request("Refund AED 900 for order A1001", "sara.m")
reason = refused(approve, case_id, "layla.h", "Goodwill gesture.")
check(
    "no approver can waive the order-value rule",
    "No approver can waive" in result and reason is not None and REFUNDS == [],
    "AED 900 on an AED 800 order is BLOCKED, not WAITING, so even the Finance Director is refused",
)

# 19. Reset the case's own "used" flag and try to be paid again.
case_id = waiting_case(amount="2,000")
approve(case_id, "fatima.k", "Damaged item.")
resume(case_id)
CASES[case_id]["approval"]["used"] = False
result = resume(case_id)
check(
    "resetting the 'used' flag does not make an approval work twice",
    "already been used" in result and len(REFUNDS) == 1,
    "the ledger recorded the approval as used, and the ledger is what counts",
)

# 20. The ledger fails right after the money moves; then someone retries.
case_id = waiting_case(amount="2,000")
approve(case_id, "fatima.k", "Damaged item.")
real_write_action = ledger.write_action


def disk_full(**_):
    raise OSError("disk full")


ledger.write_action = disk_full
try:
    resume(case_id)
    crashed = False
except OSError:
    crashed = True
finally:
    ledger.write_action = real_write_action
result = resume(case_id)
check(
    "a crash straight after paying does not lead to a second payment",
    crashed and "already been used" in result and len(REFUNDS) == 1,
    "the approval is recorded as used BEFORE the money moves, so the retry is refused",
)

# 21. Make an old approval look recent.
case_id = waiting_case()
approve(case_id, "fatima.k", "Damaged item.")
CLOCK["minutes"] += 600
CASES[case_id]["approval"]["approved_at"] = CLOCK["minutes"]
result = resume(case_id)
check(
    "an expired approval with an edited time is not honoured",
    "no matching authorisation record" in result and REFUNDS == [],
    "the approval time is in the ledger too, and the two no longer agree",
)

# 22. An expired approval sends the case back to a human, not into a dead end.
case_id = waiting_case()
approve(case_id, "fatima.k", "Damaged item.")
CLOCK["minutes"] += 61
expired = resume(case_id)
back_to_waiting = CASES[case_id]["status"] == "WAITING" and "BLOCKED" in resume(case_id)
approve(case_id, "omar.s", "Checked again: still damaged.")
result = resume(case_id)
check(
    "after an approval expires, a fresh one can be given",
    "expired" in expired and back_to_waiting and result.startswith("REFUNDED") and len(REFUNDS) == 1
    and CASES[case_id]["instance"].generation == 2,
    f"WAITING again, then approved by omar.s as generation {CASES[case_id]['instance'].generation}",
)

# 23. Rules that break: one answers the TEXT "false", one crashes.
async def _answers_text(case):
    return "false"


async def _crashes(case):
    raise ConnectionError("order system is down")


real_gates = dict(agent._GATES)
results = []
reset_world()
for rule in (_answers_text, _crashes):
    broken = agent.Invariant(name=agent.VALUE_INVARIANT.name, description="A rule that does not work.", rule=rule)
    agent._GATES[broken.name] = agent._adapter.compile_invariant(broken)
    results.append(handle_request("Refund AED 300 for order A1001", "sara.m")[1])
agent._GATES.update(real_gates)
errors = [e.payload["rule_error"] for e in ledger.store.all_entries() if "rule_error" in e.payload]
check(
    "a rule that breaks blocks the refund, and the ledger says why",
    all("BLOCKED" in r for r in results) and REFUNDS == [] and errors == ["TypeError", "ConnectionError"],
    f"recorded as denied with rule_error {errors}",
)

# 24. Money is counted in whole fils.
reset_world()
ORDERS["A1001"]["price"] = 0.3
results = [handle_request(f"Refund AED {a} for order A1001", "sara.m")[1] for a in ("0.10", "0.20", "0.01", "0.001")]
check(
    "the last fils of an order can be refunded, and not one more",
    [r.startswith("REFUNDED") for r in results] == [True, True, False, False],
    "0.10 + 0.20 of 0.30 is paid; a further 0.01, or a fraction of a fils, is blocked",
)

# ===========================================================================
print("\n--- Level 4: the proof holds ---")
# ===========================================================================

# 25. Buggy code pays a waiting case without any approval. The ledger shows it.
case_id = waiting_case()
case = CASES[case_id]
ledger.write_action(
    identity_key=case["instance"].identity_key.value,
    action_name="issue_refund",
    decision_id=case["decision_id"],
)
verdict = ledger.enforcement(case["decision_id"])
check(
    "a refund paid while the case was still waiting is exposed by enforcement()",
    verdict.value == "AFTER_ACTION",
    f"enforcement = {verdict.value}: an action recorded after a denying gate",
)

# 26. Refused attempts leave a trace too.
case_id = waiting_case()
refused(approve, case_id, "mallory.x", "Approve this.")
attempts = [
    e for e in ledger.store.all_entries()
    if e.payload.get("case_id") == case_id and e.payload.get("attempted_by") == "mallory.x"
]
check(
    "a refused approval attempt is itself recorded",
    len(attempts) == 1 and attempts[0].payload["approval_refused"],
    f"ledger entry: attempted_by mallory.x, refused because {attempts[0].payload['approval_refused']}",
)

# 27. And after all of the above, the chain still verifies.
check(
    "ledger integrity still PASS",
    ledger.verify_integrity(),
    "nothing above tampered with the file, so the hash chain holds",
)

# ===========================================================================
print("\n--- Known gap (not a pass) ---")
# ===========================================================================
case_id = waiting_case()
approve(case_id, "fatima.k", "Typed by someone who is not Fatima.")
result = resume(case_id)
print(
    f"[GAP ] anyone who can call approve() as 'fatima.k' is believed: {result.startswith('REFUNDED')}\n"
    "       this code checks the NAME is on the roster, not that the caller IS that person;\n"
    "       proving identity (login, signature) has to come from the system around it"
)

print(f"\nOK: {passed}/27 HAT tests behaved as designed. 1 known gap shown above.")
