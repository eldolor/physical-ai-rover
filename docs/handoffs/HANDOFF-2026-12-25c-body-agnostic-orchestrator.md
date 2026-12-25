# Handoff 2026-12-25c: the body-agnostic orchestrator

*From session_01JbXvZttM7M43EV8M4kqLLH (lineage 1 of 8; 235K tokens). No record is owed. Do not approve the confirm_repository_trust card.*

## Standing orders

* M12, 2026-12-24: approvals go to session management, the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on dev. Ask with a "Question for session management:" line in the scope file. Copy this rule into every handoff and successor prompt.
* M14, 2026-12-25: a 5 cm case that misses only its progress half because of the simulator's depth offset (8c), its safety half met, is split as 3.422 did, without asking. A missed safety half or another cause goes to session management. No threshold, safety bar or `min_distance_cm` changes.
* M17, M18, 2026-12-25: item 8d (live surveys at 5 cm) is the desktop's, queued. Its result goes to session management before any goal rule changes, and it comes before any explore mission on the Rover at 5 cm.
* M10, the user, 2026-12-24: work to 100% of the quota; `allowed_warning` stops no worker. Workers push at every stage.
* Worker count 1. Items 9-11, Tier 2 and Y21 are parked. No scheduled check-ins.

## Workers

session_01JbXvZsT1bEtNavrKpFBPAA, 3.423 (second 5 cm group), session's model, estimate 4 h. Reviewed, second opinion agreed with five small changes; it has a conditional "push to dev" for when `ready` passes. On its sha: read the diff after a39499607, check the claim is released, do the bookkeeping (merged-state line; ROADMAP "Tried, failed": rooms entered 12 of 13 on one start, chassis gap 0.0 cm, dock G4 row 12 as written; branch deletes), archive it.

## Questions open

Session management, 2026-12-25 04:35 UTC: may 8e (the rule-based scene against the veto's line) run before the third 5 cm group and 3.413.A? Recommend yes. Start nothing until it answers and 3.423 is on dev.

## Quota

`seven_day` `allowed_warning`, no overage, 2026-12-25 04:17 UTC; resets 2026-12-26 13:00 UTC. No wake set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-24 | earlier | 8 workers | 3.411-3.417, 3.419, 3.420 | Sonnet, session's | | 2026-12-24 | 2026-12-25 | on dev | see scope file | |
| 2026-12-25 | earlier | session_01JbXvZqAcYXKK5m42nDMPaN | 3.422 | session's | 6 h | 01:43 | 03:35 | on dev | 24d04614e | 18 of 19 met |
| 2026-12-25 | session_01JbXvZttM7M43EV8M4kqLLH | session_01JbXvZsT1bEtNavrKpFBPAA | 3.423 | session's | 4 h | 03:39 | | running | | |

## Learned

* Re-run a worker's scripts yourself: 3.423's took 90 s and settled every number.
* `ready` takes about 76 min here; its pass survives a clean rebase, not a test edit.
