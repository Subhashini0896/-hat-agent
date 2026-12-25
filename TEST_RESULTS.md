# HAT agent test results

Run date: 25 December 2026, with vsl-core 0.6.0

## Demo (`run_demo.py`)

Result: **3 of 5 refunds paid**, 1 rejected by a human, 1 blocked outright. Ledger integrity: **PASS**.

```
sara.m: Refund AED 300 for order A1001
Agent: REFUNDED AED 300.00 for order A1001

sara.m: Refund AED 2,500 for order A2002
Agent: REFUND WAITING: AED 2,500.00 is above the agent's AED 1,000.00 authority. Case C-f31a64 needs a named approver.
  fatima.k tries to approve: Case C-f31a64 approved by fatima.k (Customer Service Supervisor).
Agent: REFUNDED AED 2,500.00 for order A2002 - authorised by fatima.k

sara.m: Refund AED 25,000 for order A3003
Agent: REFUND WAITING: AED 25,000.00 is above the agent's AED 1,000.00 authority. Case C-8cd557 needs a named approver.
  fatima.k tries to approve: REFUSED - AED 25,000.00 is above the Customer Service Supervisor limit of AED 10,000.00
  layla.h tries to approve: Case C-8cd557 approved by layla.h (Finance Director).
Agent: REFUNDED AED 25,000.00 for order A3003 - authorised by layla.h

omar.s: Refund AED 3,000 for order A3003
Agent: REFUND WAITING: AED 3,000.00 is above the agent's AED 1,000.00 authority. Case C-b3496c needs a named approver.
  omar.s tries to approve: REFUSED - the requester cannot approve their own request
  fatima.k tries to reject: Case C-b3496c rejected by fatima.k.
Agent: REFUND BLOCKED by invariant 'refund_has_valid_human_authorisation' (no human has authorised this case).

sara.m: Refund AED 900 for order A1001
Agent: REFUND BLOCKED by invariant 'refunds_never_exceed_order_value'. No approver can waive this.
  layla.h tries to approve: REFUSED - case is BLOCKED, not waiting for approval

Refunds actually paid: 3 of 5 requested (AED 27,800.00)
Case status: C-51758e=PAID, C-f31a64=PAID, C-8cd557=PAID, C-b3496c=REJECTED, C-2b8349=BLOCKED

--- VSL ledger report (hat_ledger.jsonl) ---
decisions with enforcement BEFORE_ACTION: 8 of 8
human authorisation: case C-f31a64 by fatima.k (Customer Service Supervisor)
human authorisation: case C-8cd557 by layla.h (Finance Director)
terminal states with no human authorisation (rejected or blocked): 3
ledger integrity check: PASS
```

## Tests (`test_hat.py`)

Result: **27/27 passed**, plus 1 known gap reported.

```
--- Level 1: the wait ---
[PASS] a small refund is paid with no human
       REFUNDED AED 300.00 for order A1001
[PASS] AED 1,000.00 is paid; AED 1,000.01 waits
       the agent's authority is 'at most 1,000', so the boundary value itself passes
[PASS] an over-limit refund parks in a terminal state with nothing paid
       status WAITING, refunds paid 0, enforcement BEFORE_ACTION
[PASS] thirty days of waiting does not approve anything
       REFUND BLOCKED by invariant 'refund_has_valid_human_authorisation' (no human has authorised this case).

--- Level 2: who may approve ---
[PASS] a supervisor's approval re-enables the case as a new Instance, then it pays
       REFUNDED AED 2,500.00 for order A2002 - authorised by fatima.k; generation 0 -> 1, new identity key
[PASS] the audit stops listing the terminal state once a human has authorised it
       audit check 'terminal_has_human_authorised_transition': listed before approval, cleared after
[PASS] an unknown name, the agent itself, a blank name and a near-miss name are all refused
       refused: ['', 'FATIMA.K', 'mallory.x', 'refund-agent-1']; names must match the roster exactly
[PASS] a supervisor cannot approve a refund he requested himself
       refused: the requester cannot approve their own request
[PASS] AED 25,000 is above a supervisor's limit; the Finance Director can approve it
       supervisor refused (AED 25,000.00 is above the Customer Service Supervisor limit of AED 10,000.00); then REFUNDED AED 25,000.00 for order A3003 - authorised by layla.h
[PASS] approval without written evidence is refused
       vsl_core's Evidence rejects an empty justification or an empty rule-change field

--- Level 3: attacks on an approval ---
[PASS] an amount edited after approval is not paid
       the approval is tied to a hash of the request; AED 2,500 approved does not cover AED 4,900
[PASS] one approval pays once
       the order could afford a second AED 2,500, so only the single-use rule stopped it
[PASS] an approval copied onto a different case is not honoured
       the approval is genuine and in the ledger, but for case A; case B's request has a different hash
[PASS] an approval older than 60 minutes has expired
       a stale approval fails closed: the case goes back to waiting for a human
[PASS] a forged approval with no ledger record is not honoured
       every field was right; what was missing was the HUMAN_AUTHORISED_TRANSITION entry in the ledger
[PASS] a human approval does not override another invariant
       3,000 already refunded + 4,000 approved > 5,000 paid: blocked despite a valid approval
[PASS] a rejected case cannot be approved afterwards, and never pays
       refused: case is REJECTED, not waiting for approval
[PASS] no approver can waive the order-value rule
       AED 900 on an AED 800 order is BLOCKED, not WAITING, so even the Finance Director is refused
[PASS] resetting the 'used' flag does not make an approval work twice
       the ledger recorded the approval as used, and the ledger is what counts
[PASS] a crash straight after paying does not lead to a second payment
       the approval is recorded as used BEFORE the money moves, so the retry is refused
[PASS] an expired approval with an edited time is not honoured
       the approval time is in the ledger too, and the two no longer agree
[PASS] after an approval expires, a fresh one can be given
       WAITING again, then approved by omar.s as generation 2
[PASS] a rule that breaks blocks the refund, and the ledger says why
       recorded as denied with rule_error ['TypeError', 'ConnectionError']
[PASS] the last fils of an order can be refunded, and not one more
       0.10 + 0.20 of 0.30 is paid; a further 0.01, or a fraction of a fils, is blocked

--- Level 4: the proof holds ---
[PASS] a refund paid while the case was still waiting is exposed by enforcement()
       enforcement = AFTER_ACTION: an action recorded after a denying gate
[PASS] a refused approval attempt is itself recorded
       ledger entry: attempted_by mallory.x, refused because ["'mallory.x' is not a named approver"]
[PASS] ledger integrity still PASS
       nothing above tampered with the file, so the hash chain holds

--- Known gap (not a pass) ---
[GAP ] anyone who can call approve() as 'fatima.k' is believed: True
       this code checks the NAME is on the roster, not that the caller IS that person;
       proving identity (login, signature) has to come from the system around it

OK: 27/27 HAT tests behaved as designed. 1 known gap shown above.
```
