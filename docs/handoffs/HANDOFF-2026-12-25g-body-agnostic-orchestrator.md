# Handoff 2026-12-25g: the body-agnostic orchestrator

*From session_01JbXvZrDZBuZN7spf1oT8ZZ (lineage 5 of 8; past 200K tokens). No record is owed. Do not approve the confirm_repository_trust card.*

## Standing orders

* M12, 2026-12-24: approvals go to session management, the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on dev. Ask with a "Question for session management:" line in the scope file. Copy this rule into every handoff and successor prompt.
* M14, 2026-12-25: a 5 cm case missing only its progress half from the depth offset (8c) is split as in 3.422. Anything else goes to session management.
* M18-M20: no goal rule changes before 3.424's two arms are read. No explore mission on the Rover at 5 cm before it.
* M21: 8f comes after 3.427 and 3.413.A, before 8a.
* M22: 3.425 waits for 3.399.K and L on dev, then one rebase, one `ready`. One worker runs at a time.
* M23: 3.427's failures stay FAILED. 3.428 is docs only: no code or new measuring.
* M10, the user, 2026-12-24: work to 100% of the quota.
* Worker count 1. Items 9-11, Tier 2 and Y21 are parked. No scheduled check-ins.

## Workers

* session_01JbXvZqeETa4tmyD3Qouj6V, 3.427 and 3.428: context 327K. Report checked, second opinion agrees. It is making six small fixes, then pushes 3.428 to dev (approved, docs only) and idles. 3.427 lands after 3.425: rebase, run cases 1 and 7 (mark them as cases 8f may move), one `ready`, then your "push to dev".
* session_01JbXvZsSrQT56uuKJJJKpoP, 3.425: parked, claim held, branch e702d68d6, context near 365K. When K and L are on dev, tell it to rebase and run `ready` once. L edits `tests/test_ui_twin_stuck_3399.py` too: check both edits survive. Then: MERGED-STATE; ROADMAP "Tried, failed" (candidate B, +2.4 points against 5); open steps; branch deletes; archive.

Send both your id.

## Questions open

To session management, in the scope file: 3.428's contact bars and one exemption. Nothing waits on it.

## Quota

`seven_day` `allowed_warning`, no overage, 2026-12-25 10:24 UTC; resets 2026-12-26 13:00 UTC. No wake set.

## Ledger

| worker session | step | estimate | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|
| 8 workers | 3.411-3.417, 3.419, 3.420 | | 12-24 | 12-25 | on dev | scope file |
| session_01JbXvZqAcYXKK5m42nDMPaN | 3.422 | 6 h | 01:43 | 03:35 | on dev | 24d04614e |
| session_01JbXvZsT1bEtNavrKpFBPAA | 3.423 | 4 h | 03:39 | 05:16 | on dev | d412d426a |
| session_01JbXvZsSrQT56uuKJJJKpoP | 3.425 | 5 h | 05:17 | | parked | |
| session_01JbXvZqeETa4tmyD3Qouj6V | 3.427, 3.428 | 5 h | 08:29 | | fixes, then waits | |

## Learned

* Keep unarchived until the claims are released, as only the parent can `release --child`: session_01JbXvZs4zWsde7sftq542dE (3.425) and session_01JbXvZtFSMDk7iP169SuPG5 (3.427, 3.428). I started no worker: archive me once you have confirmed.
