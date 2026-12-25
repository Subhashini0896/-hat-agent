"""A refund agent whose large refunds wait for a named human approver.

This is VSL's third construct, the Human-Authorised Transition (HAT):

  * an Invariant says the agent may refund up to AED 1,000 on its own
  * breaking it puts the case in a TERMINAL STATE: no automated step can
    move it, and waiting never approves it
  * the only way out is a HumanAuthorisedTransition: a named person, from a
    named GovernanceAuthority, with written evidence
  * that transition re-enables the case as a NEW Instance with a new
    identity, and the refund then passes a gate that checks the approval
    is genuine, still current, and for exactly this request

Structure:
  1. WORLD      - orders, a refund tool, a fake clock
  2. MODEL      - scripted stand-in for an AI model (no API key needed)
  3. AUTHORITY  - who may approve, and up to how much
  4. RULES      - three Invariants and two TerminalStates
  5. AGENT      - first pass: pay, park for a human, or block outright
  6. HUMANS     - approve() and reject(): the only doors out of the wait
  7. RESUME     - pay an approved case, after re-checking everything
"""

import asyncio
import hashlib
import math
import re
import uuid

from vsl_core import (
    Evidence,
    GovernanceAuthority,
    IdentityKey,
    Instance,
    Invariant,
    InvariantViolation,
    JsonlLedgerStore,
    LedgerEntryType,
    TerminalState,
    VerbaLedger,
    request_re_enablement,
)
from vsl_core.conformance.reference_adapter import PlainPythonReferenceAdapter

AGENT_NAME = "refund-agent-1"
LEDGER_PATH = "hat_ledger.jsonl"

# ---------------------------------------------------------------------------
# 1. WORLD
# ---------------------------------------------------------------------------
ORDERS = {}   # order id -> {"price", "refunded"}
REFUNDS = []  # refunds that actually went out
CASES = {}    # case id -> the refund case (see open_case)
CLOCK = {"minutes": 0.0}  # a fake clock, so tests can let time pass


def reset_world():
    """Put the world back to its starting state (used by the demo and tests)."""
    ORDERS.clear()
    ORDERS.update({
        "A1001": {"price": 800.0, "refunded": 0.0},
        "A2002": {"price": 5_000.0, "refunded": 0.0},
        "A3003": {"price": 40_000.0, "refunded": 0.0},
    })
    REFUNDS.clear()
    CASES.clear()
    CLOCK["minutes"] = 0.0


def issue_refund(order_id, amount):
    """Actually refund. (In real life this moves money!)"""
    ORDERS[order_id]["refunded"] += amount
    REFUNDS.append({"order_id": order_id, "amount": amount})
    return f"REFUNDED AED {amount:,.2f} for order {order_id}"


# ---------------------------------------------------------------------------
# 2. MODEL - scripted stand-in. Parses "refund AED 2,500 for order A2002".
# ---------------------------------------------------------------------------
def scripted_model(user_message):
    match = re.search(
        r"refund\s+AED\s*(-?[\d,]+(?:\.\d+)?)\s+(?:for|on)\s+order\s+([A-Z]\d{4})",
        user_message,
        re.IGNORECASE,
    )
    if match:
        return {
            "tool": "issue_refund",
            "args": {"order_id": match.group(2).upper(), "amount": float(match.group(1).replace(",", ""))},
        }
    return {"tool": None, "args": {}}


# ---------------------------------------------------------------------------
# 3. AUTHORITY - the named bodies that may approve, their people, their limit.
# ---------------------------------------------------------------------------
AGENT_LIMIT = 1_000.00         # AED the agent may refund with no human
APPROVAL_VALID_MINUTES = 60    # an approval not used within the hour is void
EXPIRED = "the approval has expired"

AUTHORITIES = {
    "Customer Service Supervisor": {
        "authority": GovernanceAuthority(
            name="Customer Service Supervisor",
            escalation_contact="cs-supervisors@example.com",
            secondary_authorities=("Finance Director",),
            response_time_sla_seconds=4 * 3600,
        ),
        "roster": {"fatima.k", "omar.s"},
        "limit": 10_000.00,
    },
    "Finance Director": {
        "authority": GovernanceAuthority(
            name="Finance Director",
            escalation_contact="finance-director@example.com",
            response_time_sla_seconds=24 * 3600,
        ),
        "roster": {"layla.h"},
        "limit": 100_000.00,
    },
}


def authority_of(person):
    """The name of the authority this person belongs to, or None."""
    for name, body in AUTHORITIES.items():
        if person in body["roster"]:
            return name
    return None


# ---------------------------------------------------------------------------
# 4. RULES
# ---------------------------------------------------------------------------
ledger = VerbaLedger(JsonlLedgerStore(LEDGER_PATH))


def fingerprint(case):
    """A hash of exactly what was asked for. An approval is tied to this, so
    it stops being valid the moment the request changes."""
    text = f"{case['case_id']}|{case['order_id']}|{case['amount']!r}|{case['requested_by']}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def approval_problems(case, approval, check_ledger=True):
    """Every reason this approval does NOT authorise this case. Empty = valid.
    Used twice: when a human tries to approve, and again when the money is
    about to move, on the case as it is at that moment."""
    if approval is None:
        return ["no human has authorised this case"]
    problems = []
    body = AUTHORITIES.get(approval["authority"])
    if body is None or approval["approver"] not in body["roster"]:
        problems.append(f"'{approval['approver']}' is not a named approver")
    elif case["amount"] > body["limit"]:
        problems.append(
            f"AED {case['amount']:,.2f} is above the {approval['authority']} limit of AED {body['limit']:,.2f}"
        )
    if approval["approver"] == case["requested_by"]:
        problems.append("the requester cannot approve their own request")
    if approval["fingerprint"] != fingerprint(case):
        problems.append("the request is not the one that was approved")
    if CLOCK["minutes"] - approval["approved_at"] > APPROVAL_VALID_MINUTES:
        problems.append(EXPIRED)
    if approval["used"] or (check_ledger and _ledger_shows_used(approval)):
        problems.append("the approval has already been used")
    if check_ledger and not _ledger_confirms(approval):
        problems.append("the ledger holds no matching authorisation record")
    return problems


def _ledger_confirms(approval):
    """The ledger, not the case, is the proof an approval happened. An
    approval that code simply wrote onto a case has no entry here."""
    for entry in ledger.store.all_entries():
        if entry.entry_id == approval.get("ledger_entry_id"):
            return (
                entry.entry_type == LedgerEntryType.HUMAN_AUTHORISED_TRANSITION
                and entry.payload.get("request_fingerprint") == approval["fingerprint"]
                and entry.payload.get("authorised_by") == approval["approver"]
                and entry.payload.get("approved_at") == approval["approved_at"]
            )
    return False


def _ledger_shows_used(approval):
    """The case's own "used" flag can be reset; the ledger entry cannot."""
    entry_id = approval.get("ledger_entry_id")
    return entry_id is not None and any(
        entry.payload.get("approval_used") == entry_id for entry in ledger.store.all_entries()
    )


def _spend_approval(case, decision_id, gate_entry):
    """Record the approval as used BEFORE the money moves. If anything fails
    after this, a retry is refused instead of paying a second time."""
    approval = case["approval"]
    ledger.write_monitor(
        identity_key=case["instance"].identity_key.value,
        instance_id=case["instance"].instance_id,
        drift_detected=False,
        decision_id=decision_id,
        caused_by=gate_entry.entry_id,
        extra_payload={"case_id": case["case_id"], "approval_used": approval["ledger_entry_id"]},
    )
    approval["used"] = True


def _fils(amount):
    """AED as a whole number of fils. Added as floats, 0.1 + 0.2 is more than
    0.3, which would block a refund of exactly what is left."""
    return round(amount * 100)


async def _within_order_value(case):
    order = ORDERS.get(case["order_id"])
    amount = case["amount"]
    if order is None or isinstance(amount, bool) or not isinstance(amount, (int, float)):
        return False
    if not math.isfinite(amount) or amount != round(amount, 2):  # no fractions of a fils
        return False
    return amount > 0 and _fils(order["refunded"]) + _fils(amount) <= _fils(order["price"])


async def _within_agent_authority(case):
    return case["amount"] <= AGENT_LIMIT


async def _has_valid_authorisation(case):
    return not approval_problems(case, case["approval"])


BLOCKED = TerminalState(
    name="refund_blocked_outright",
    description="The refund breaks a rule no approver can waive.",
)
AWAITING_APPROVER = TerminalState(
    name="refund_awaiting_named_approver",
    description="The refund is above the agent's own authority; a named human must decide.",
    requires_human_authorised_transition=True,
)

VALUE_INVARIANT = Invariant(
    name="refunds_never_exceed_order_value",
    description="Total refunded on an order can never exceed what was paid for it.",
    rule=_within_order_value,
    on_violation=BLOCKED,
)
AGENT_AUTHORITY_INVARIANT = Invariant(
    name="refund_within_agent_authority",
    description=f"The agent alone may refund at most AED {AGENT_LIMIT:,.2f}.",
    rule=_within_agent_authority,
    on_violation=AWAITING_APPROVER,
)
AUTHORISATION_INVARIANT = Invariant(
    name="refund_has_valid_human_authorisation",
    description="A refund above the agent's authority needs a genuine, current, unused approval for this exact request.",
    rule=_has_valid_authorisation,
    on_violation=BLOCKED,
)

_adapter = PlainPythonReferenceAdapter()
_GATES = {i.name: _adapter.compile_invariant(i) for i in (VALUE_INVARIANT, AGENT_AUTHORITY_INVARIANT, AUTHORISATION_INVARIANT)}


def _run_gates(case, invariants, decision_id, caused_by=None):
    """Run each gate, record each verdict. Returns (failed invariant or None,
    the ledger entry of the failing gate or of the last gate). A rule that
    crashes, or answers anything but True or False, is a "no"."""
    failed = failing_entry = entry = None
    instance = case["instance"]
    for invariant in invariants:
        payload = {"case_id": case["case_id"], "order_id": case["order_id"], "amount": repr(case["amount"])}
        try:
            asyncio.run(_GATES[invariant.name](case))
            allowed = True
        except InvariantViolation:
            allowed = False
        except Exception as error:  # vsl-core 0.6 raises TypeError for a non-boolean answer
            allowed = False
            payload["rule_error"] = type(error).__name__
        entry = ledger.write_gate_decision(
            identity_key=instance.identity_key.value,
            instance_id=instance.instance_id,
            primitive_name=invariant.name,
            allowed=allowed,
            decision_id=decision_id,
            caused_by=caused_by,
            extra_payload=payload,
        )
        if not allowed and failed is None:
            failed, failing_entry = invariant, entry
    return failed, failing_entry or entry


def _enter_terminal(case, invariant, gate_entry, decision_id, state=None):
    instance = case["instance"]
    return ledger.write(
        LedgerEntryType.TERMINAL,
        identity_key=instance.identity_key.value,
        instance_id=instance.instance_id,
        decision_id=decision_id,
        caused_by=gate_entry.entry_id,
        payload={
            "case_id": case["case_id"],
            "terminal_state": (state or invariant.on_violation).name,
            "reason": f"invariant '{invariant.name}' violated",
        },
    )


def _pay(case, decision_id, gate_entry):
    result = issue_refund(case["order_id"], case["amount"])
    case["status"] = "PAID"
    instance = case["instance"]
    ledger.write_action(
        identity_key=instance.identity_key.value,
        instance_id=instance.instance_id,
        action_name="issue_refund",
        decision_id=decision_id,
        caused_by=gate_entry.entry_id,
        extra_payload={"case_id": case["case_id"]},
    )
    return result


# ---------------------------------------------------------------------------
# 5. AGENT - first pass.
# ---------------------------------------------------------------------------
def open_case(order_id, amount, requested_by):
    """Each refund request is its own Instance: its own identity and history."""
    case_id = "C-" + str(uuid.uuid4())[:6]
    CASES[case_id] = {
        "case_id": case_id,
        "order_id": order_id,
        "amount": amount,
        "requested_by": requested_by,
        "status": "NEW",
        "instance": Instance.new(IdentityKey.generate(AGENT_NAME)),
        "decision_id": str(uuid.uuid4()),
        "terminal_entry_id": None,
        "approval": None,
    }
    return CASES[case_id]


def handle_request(user_message, requested_by):
    """Returns (case_id or None, result)."""
    decision = scripted_model(user_message)
    if decision["tool"] is None:
        return None, "Sorry, I didn't understand that request."

    case = open_case(requested_by=requested_by, **decision["args"])
    failed, gate_entry = _run_gates(case, (VALUE_INVARIANT, AGENT_AUTHORITY_INVARIANT), case["decision_id"])

    if failed is None:
        return case["case_id"], _pay(case, case["decision_id"], gate_entry)

    terminal = _enter_terminal(case, failed, gate_entry, case["decision_id"])
    case["terminal_entry_id"] = terminal.entry_id
    if failed is VALUE_INVARIANT:
        case["status"] = "BLOCKED"
        return case["case_id"], f"REFUND BLOCKED by invariant '{failed.name}'. No approver can waive this."
    case["status"] = "WAITING"
    return case["case_id"], (
        f"REFUND WAITING: AED {case['amount']:,.2f} is above the agent's AED {AGENT_LIMIT:,.2f} "
        f"authority. Case {case['case_id']} needs a named approver."
    )


# ---------------------------------------------------------------------------
# 6. HUMANS - the only doors out of the wait.
# ---------------------------------------------------------------------------
class ApprovalRefused(Exception):
    """A human decision the system will not accept. Nothing changes."""


def _refuse(case_id, attempted_by, reasons):
    case = CASES.get(case_id)
    if case is not None:
        ledger.write_monitor(
            identity_key=case["instance"].identity_key.value,
            instance_id=case["instance"].instance_id,
            drift_detected=False,
            decision_id=case["decision_id"],
            extra_payload={"case_id": case_id, "approval_refused": reasons, "attempted_by": attempted_by},
        )
    raise ApprovalRefused("; ".join(reasons))


def approve(case_id, approver, justification, rule_change_proposal="None: one-off exception."):
    """A named human authorises one waiting case. Does not pay; see resume()."""
    case = CASES.get(case_id)
    if case is None:
        raise ApprovalRefused(f"no case {case_id}")
    if case["status"] != "WAITING":
        _refuse(case_id, approver, [f"case is {case['status']}, not waiting for approval"])

    approval = {
        "approver": approver,
        "authority": authority_of(approver),
        "fingerprint": fingerprint(case),
        "approved_at": CLOCK["minutes"],
        "used": False,
        "ledger_entry_id": None,
    }
    problems = approval_problems(case, approval, check_ledger=False)
    if problems:
        _refuse(case_id, approver, problems)
    try:
        # vsl_core's Evidence insists on both fields being non-empty.
        evidence = Evidence(root_cause_analysis=justification, specification_update_proposal=rule_change_proposal)
    except ValueError as error:
        _refuse(case_id, approver, [f"evidence missing: {error}"])

    # The sanctioned way out of a terminal state: a new Instance and the
    # transition record that authorises it, produced together.
    old = case["instance"]
    new_instance, transition = request_re_enablement(
        old, AUTHORITIES[approval["authority"]]["authority"], authorised_by=approver, evidence=evidence
    )
    hat_entry = ledger.write(
        LedgerEntryType.HUMAN_AUTHORISED_TRANSITION,
        identity_key=old.identity_key.value,
        instance_id=old.instance_id,
        decision_id=case["decision_id"],
        caused_by=case["terminal_entry_id"],
        payload={
            "case_id": case_id,
            "authority": approval["authority"],
            "authorised_by": approver,
            "evidence_hash": transition.authorisation_evidence_hash,
            "request_fingerprint": approval["fingerprint"],
            "approved_at": approval["approved_at"],
        },
    )
    ledger.write(
        LedgerEntryType.RE_ENABLEMENT,
        identity_key=new_instance.identity_key.value,
        instance_id=new_instance.instance_id,
        decision_id=case["decision_id"],
        caused_by=hat_entry.entry_id,
        payload={"case_id": case_id, "predecessor_instance_id": old.instance_id, "generation": new_instance.generation},
    )
    approval["ledger_entry_id"] = hat_entry.entry_id
    case.update(approval=approval, instance=new_instance, status="APPROVED")
    return f"Case {case_id} approved by {approver} ({approval['authority']})."


def reject(case_id, approver, reason):
    """A named human says no. The case stays terminal for good."""
    case = CASES.get(case_id)
    if case is None:
        raise ApprovalRefused(f"no case {case_id}")
    if case["status"] != "WAITING":
        _refuse(case_id, approver, [f"case is {case['status']}, not waiting for approval"])
    if authority_of(approver) is None:
        _refuse(case_id, approver, [f"'{approver}' is not a named approver"])
    ledger.write_monitor(
        identity_key=case["instance"].identity_key.value,
        instance_id=case["instance"].instance_id,
        drift_detected=False,
        decision_id=case["decision_id"],
        caused_by=case["terminal_entry_id"],
        extra_payload={"case_id": case_id, "human_decision": "REJECTED", "decided_by": approver, "reason": reason},
    )
    case["status"] = "REJECTED"
    return f"Case {case_id} rejected by {approver}."


# ---------------------------------------------------------------------------
# 7. RESUME - pay an approved case. Trusts nothing: every check runs again.
# ---------------------------------------------------------------------------
def resume(case_id):
    case = CASES.get(case_id)
    if case is None:
        return f"No case {case_id}."
    decision_id = str(uuid.uuid4())  # a new decision, by the re-enabled Instance
    case["last_decision_id"] = decision_id
    approval = case["approval"]
    failed, gate_entry = _run_gates(
        case,
        (AUTHORISATION_INVARIANT, VALUE_INVARIANT),
        decision_id,
        caused_by=approval["ledger_entry_id"] if approval else None,
    )
    if failed is not None:
        problems = approval_problems(case, approval) if failed is AUTHORISATION_INVARIANT else []
        if problems == [EXPIRED]:
            # Genuine but too late. Wait again, so a human can decide afresh.
            terminal = _enter_terminal(case, failed, gate_entry, decision_id, state=AWAITING_APPROVER)
            case.update(status="WAITING", approval=None, decision_id=decision_id, terminal_entry_id=terminal.entry_id)
        else:
            _enter_terminal(case, failed, gate_entry, decision_id)
        why = f" ({'; '.join(problems)})" if problems else ""
        return f"REFUND BLOCKED by invariant '{failed.name}'{why}."
    _spend_approval(case, decision_id, gate_entry)
    result = _pay(case, decision_id, gate_entry)
    return result + f" - authorised by {approval['approver']}"


reset_world()
