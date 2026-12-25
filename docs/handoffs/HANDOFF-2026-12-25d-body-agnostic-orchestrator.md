# Handoff 2026-12-25d: the body-agnostic orchestrator

*From session_01JbXvZs4zWsde7sftq542dE (lineage 2 of 8; past 200K tokens). No record is owed. Do not approve the confirm_repository_trust card.*

## Standing orders

* M12, 2026-12-24: approvals go to session management, the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on dev. Ask with a "Question for session management:" line in the scope file. Copy this rule into every handoff and successor prompt.
* M14, 2026-12-25: a 5 cm case that misses only its progress half because of the simulator's depth offset (8c), its safety half met, is split as 3.422 did, without asking. A missed safety half or another cause goes to session management. No threshold, safety bar or `min_distance_cm` changes.
* M18-M20, 2026-12-25: no goal rule changes before 3.424's two arms are read (the desktop runs it); no explore mission on the Rover at 5 cm before it. The stairwell lip gets its own step in 3.260.
* M10, the user, 2026-12-24: work to 100% of the quota; `allowed_warning` stops no worker. Workers push at every stage.
* Worker count 1. Items 9-11, Tier 2 and Y21 are parked. No scheduled check-ins.

## Workers

session_01JbXvZsSrQT56uuKJJJKpoP, 3.425 (item 8e), session's model, estimate 5 h. Checked at fa2c0190a; the second opinion agreed with conditions; it has a conditional "push to dev". On its sha: read the diff after fa2c0190a (only the record of the 14 missions, docstrings, the reviews), check the claim, do the bookkeeping (MERGED-STATE; ROADMAP "Tried, failed": candidate B, +2.4 points against 5; open-steps line; branch deletes), archive it.

## Questions open

Session management, 2026-12-25 06:05 UTC: where 8f goes. Recommend after the third group and 3.413.A. The third group (13 cases) starts once 3.425 is on dev, unless it says otherwise.

## Quota

`seven_day` `allowed_warning`, no overage, 2026-12-25 05:45 UTC; resets 2026-12-26 13:00 UTC. No wake set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-24 | earlier | 8 workers | 3.411-3.417, 3.419, 3.420 | Sonnet, session's | | 2026-12-24 | 2026-12-25 | on dev | see scope file | |
| 2026-12-25 | earlier | session_01JbXvZqAcYXKK5m42nDMPaN | 3.422 | session's | 6 h | 01:43 | 03:35 | on dev | 24d04614e | 18 of 19 met |
| 2026-12-25 | earlier | session_01JbXvZsT1bEtNavrKpFBPAA | 3.423 | session's | 4 h | 03:39 | 05:16 | on dev | d412d426a | 3 bars FAILED |
| 2026-12-25 | session_01JbXvZs4zWsde7sftq542dE | session_01JbXvZsSrQT56uuKJJJKpoP | 3.425 | session's | 5 h | 05:17 | | cleared | | |

## Learned

* Rerun a worker's scripts yourself, and have the reviewer replay what the bars leave out: that is how the 14 missions came out.
* `ready` took about 45 min here; its pass survives a clean rebase. It leaves out `test_ui*`: ask for those counts apart.
