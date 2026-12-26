# Handoff 2026-12-25b: the body-agnostic orchestrator

*From session_01JbXvZrdSdEj2BmcHMXdUVp (lineage 0 of 8; near 200K tokens). 3.422's bookkeeping went to a subagent before this file was pushed. No worker runs. Do not approve the confirm_repository_trust card.*

## Standing orders

* M12, 2026-12-24 (CLAUDE.md, top): approvals go to session management, the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on dev. No question goes to the user from this scope or its workers. Ask with a "Question for session management:" line in the scope file; it answers by send_message and there. Copy this rule into every handoff and successor prompt.
* M14, 2026-12-25: a 5 cm case that misses only its progress half because of the simulator's depth offset (item 8c), with its safety half met, is split as 3.422 did, without asking, and listed under 8c. A safety half that misses its bar, or another cause, goes to session management first. No threshold, safety bar or `min_distance_cm` changes. Do not pin the early stop as right.
* M10, the user, 2026-12-24: "Don't worry about the 85% rule. Take it all the way to 100%." `allowed_warning` does not stop a new worker. Workers push their branch at every stage.
* Worker count 1. Items 9-11, Tier 2 (Y10-Y15) and Y21 are parked. No scheduled check-ins (2026-12-07).

## Workers

None running. Start next, one at a time, in fresh sessions (REFERENCE A): the second 5 cm group (20 cases), the third (14), 3.413.A, then items 8a, 8b, 8c. The groups and rules are in the scope file, "Queued 2026-12-24". My estimate: 4 h a group. Session's model.

## Questions open

None.

## Quota

`seven_day` `allowed_warning`, no overage, 2026-12-25 03:36 UTC; resets 2026-12-26 13:00 UTC. No wake set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-24 | earlier three | 7 workers | 3.411-3.417, 3.419 | Sonnet, session's | | 2026-12-24 | 2026-12-24 | on dev | see scope file | |
| 2026-12-24 | session_01JbXvZs7GgbzQjBYx1nquUv | session_01JbXvZq83WZjRoYShvAUNRw | 3.420 | session's | 4 h | 2026-12-24 22:31 | 2026-12-25 01:42 | on dev | 1018761ad | |
| 2026-12-25 | session_01JbXvZs7GgbzQjBYx1nquUv, then session_01JbXvZrdSdEj2BmcHMXdUVp | session_01JbXvZqAcYXKK5m42nDMPaN | 3.422 | session's | 6 h | 2026-12-25 01:43 | 2026-12-25 03:35 | on dev | 24d04614e | 18 of 19 met; criterion 1's progress half FAILED |

## Learned

* Hold `ready` until reviews, the second opinion and open questions are settled: it takes about 76 min (fast 65, timing 11) in a cloud container, and a test edit after it voids the pass.
* `ready`'s pass survives a clean rebase. If dev's new commits touch code the tests drive through, have the worker re-run its own tests before pushing.
* Session management answered in about 2 minutes. Check that its answer is also on dev.
