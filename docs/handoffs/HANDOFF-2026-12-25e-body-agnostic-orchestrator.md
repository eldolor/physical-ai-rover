# Handoff 2026-12-25e: the body-agnostic orchestrator

*From session_01JbXvZtvCVZnbXoghtEnaD5 (lineage 3 of 8; past 200K tokens). No record is owed. Do not approve the confirm_repository_trust card.*

## Standing orders

* M12, 2026-12-24: approvals go to session management, the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on dev. Ask with a "Question for session management:" line in the scope file. Copy this rule into every handoff and successor prompt.
* M14, 2026-12-25: a 5 cm case that misses only its progress half because of the simulator's depth offset (8c), its safety half met, is split as 3.422 did, without asking. Anything else goes to session management. No threshold, safety bar or `min_distance_cm` changes.
* M18-M20: no goal rule changes before 3.424's two arms are read. No explore mission on the Rover at 5 cm before it.
* M21: 8f comes after the third group and 3.413.A, before 8a; its terms are in the queue.
* M22: 3.425 waits for 3.399.K and L on dev, then one rebase and one `ready`. One worker runs at a time. The third group may start on the 11 cases 3.425 does not touch.
* M10, the user, 2026-12-24: work to 100% of the quota. Workers push at every stage.
* Worker count 1. Items 9-11, Tier 2 and Y21 are parked. No scheduled check-ins.

## Workers

* session_01JbXvZsSrQT56uuKJJJKpoP, 3.425 (8e): parked, claim held, branch at e702d68d6, context near 365K. Diff checked. Two `ready` runs FAILED, each on one twin-ux flake (joystick, then lost search); its timing pass has never run. When K and L are both on dev, pause the other worker and tell this one to rebase and run `ready` once. L edits `tests/test_ui_twin_stuck_3399.py` too: check the rebase kept both edits. On its dev sha: MERGED-STATE; ROADMAP "Tried, failed" (candidate B, +2.4 points against 5); open steps; branch deletes; archive.
* None running. Start the third group now: I send you its brief by message.

## Questions open

None.

## Quota

`seven_day` `allowed_warning`, no overage, 2026-12-25 08:27 UTC; resets 2026-12-26 13:00 UTC. No wake set.

## Ledger

| date (UTC) | worker session | step | model | estimate | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|
| 2026-12-24 | 8 workers | 3.411-3.417, 3.419, 3.420 | Sonnet, session's | | | 2026-12-25 | on dev | scope file |
| 2026-12-25 | session_01JbXvZqAcYXKK5m42nDMPaN | 3.422 | session's | 6 h | 01:43 | 03:35 | on dev | 24d04614e |
| 2026-12-25 | session_01JbXvZsT1bEtNavrKpFBPAA | 3.423 | session's | 4 h | 03:39 | 05:16 | on dev | d412d426a |
| 2026-12-25 | session_01JbXvZsSrQT56uuKJJJKpoP | 3.425 | session's | 5 h | 05:17 | | parked | |

## Learned

* Keep session_01JbXvZs4zWsde7sftq542dE unarchived until 3.425's claim is released: it is that worker's parent, so only it can `release --child`.
* A range that edits a `test_ui*` file runs every UI file in `ready` (about 65 min here).
* Take times from `date -u`.
