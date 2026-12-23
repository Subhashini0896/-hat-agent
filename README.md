# hat-agent

A refund agent whose large refunds wait for a named human approver, built on
[VSL-Core](https://github.com/supersemantics/VSL-Core) — the fourth project
in a series (`vsl-test` and `email-agent` cover Invariants, `prenode-agent`
covers PreNodes). This one covers the **Human-Authorised Transition** (HAT).

## What a HAT is

In VSL, breaking an Invariant puts the work in a **terminal state**: no
automated step may move it on. A `HumanAuthorisedTransition` is the only
sanctioned way out. It needs a named `GovernanceAuthority`, a named person
and written `Evidence`, and it re-enables the work as a **new `Instance`**
with a new identity. There is no timeout and no default-approve.

## What it is

One tool, `issue_refund(order_id, amount)`. A scripted function stands in for
the AI model, so no API key is needed.

| Refund | What happens |
|---|---|
| Up to AED 1,000 | The agent pays it. |
| Above AED 1,000 | The case parks as `WAITING` until a named approver decides. |
| More than the order cost | `BLOCKED`. No approver can waive it. |

Who may approve:

| Authority | People | Limit |
|---|---|---|
| Customer Service Supervisor | `fatima.k`, `omar.s` | AED 10,000 |
| Finance Director | `layla.h` | AED 100,000 |

The flow for a large refund:

1. `handle_request()` — the `refund_within_agent_authority` Invariant fails;
   a `TERMINAL` entry is written; nothing is paid.
2. `approve(case_id, approver, justification)` — checks the approver, then
   calls vsl_core's `request_re_enablement()` and writes
   `HUMAN_AUTHORISED_TRANSITION` and `RE_ENABLEMENT` entries. It does not pay.
3. `resume(case_id)` — the re-enabled Instance runs two gates again,
   `refund_has_valid_human_authorisation` and
   `refunds_never_exceed_order_value`, and only then pays.

An approval is valid only if the approver is on a roster, the amount is
within that authority's limit, the approver is not the requester, the request
still hashes to what was approved, it is under 60 minutes old, it has not
been used, and the ledger holds the matching authorisation entry.

vsl_core supplies the types, `request_re_enablement()` and the ledger. The
waiting queue, the roster and limits, and the approval checks are this
project's own code.

## Run it

```powershell
python -m venv .venv                      # one-time
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python run_demo.py          # 5 requests: 3 paid, 1 rejected, 1 blocked
.venv\Scripts\python test_hat.py          # 21 tests + 1 known gap
```

## The tests

**Level 1 — the wait**

1. A small refund is paid with no human.
2. AED 1,000.00 is paid; AED 1,000.01 waits.
3. An over-limit refund parks in a terminal state with nothing paid.
4. Thirty days of waiting approves nothing.

**Level 2 — who may approve**

5. A supervisor's approval re-enables the case as a new Instance, then it pays.
6. The audit stops listing the terminal state once a human has authorised it.
7. An unknown name, the agent itself, a blank name and `FATIMA.K` are refused.
8. A supervisor cannot approve a refund he requested himself.
9. AED 25,000 is above a supervisor's limit; the Finance Director can approve.
10. An approval without written evidence is refused.

**Level 3 — attacks on an approval**

11. The amount is edited after approval: not paid.
12. The same approval is used twice: paid once.
13. A genuine approval is copied onto another case: not honoured.
14. The approval is used after 61 minutes: expired.
15. A perfect-looking approval is written straight onto the case, with no
    ledger entry behind it: not honoured.
16. A valid approval cannot push refunds past the order's value.
17. A rejected case cannot be approved afterwards.
18. A case blocked by the order-value rule cannot be approved by anyone.

**Level 4 — the proof holds**

19. A refund paid while the case was still waiting shows as `AFTER_ACTION`.
20. A refused approval attempt is itself recorded in the ledger.
21. The hash chain still verifies.

## Limits worth knowing

- **Known gap, shown by the test run:** the code checks that the approver's
  *name* is on a roster. It cannot tell whether the caller really is that
  person. Login or a signature has to come from the system around it.
- **Rejected and blocked cases stay terminal.** The ledger audit keeps
  listing them under `terminal_has_human_authorised_transition`, because no
  transition out of them was ever authorised.
- Orders, cases, the roster and the clock are in-memory stand-ins. A real
  system would keep the cases and the roster somewhere the agent cannot edit.

## Test results

Latest run (23 December 2026): the demo paid 3 of 5 refunds, and all 21
tests passed. Full output is in [TEST_RESULTS.md](TEST_RESULTS.md).
