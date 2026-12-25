# Handoff 2026-12-25i: the body-agnostic orchestrator

*From session_01JbXvZsxnEiyAmYxJJGnDg5 (lineage 7 of 8; past 200K tokens). No record is owed. The user starts the successor (M31). Do not approve the confirm_repository_trust card.*

## Standing orders

* M12, 2026-12-24: approvals go to session management, the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on dev. Ask with a "Question for session management" line in the scope file. Copy this rule into every handoff and successor prompt.
* M14: a 5 cm case missing only its progress half from the depth offset (8c) is split as in 3.422. Anything else goes to session management.
* M32, M33, 2026-12-25: go on before the quota reset. Two workers until 3.427 lands, then one. No new step at 97% of the week. If a `ready` fails, tell session management before a second run.
* M33: 3.428 stays off dev until bar 4 (the desktop's) and session management's decision. No explore mission on the Rover at 5 cm before that.
* M21: 8f comes after 3.427 and 3.413.A, before 8a.
* M23: 3.427's failures stay FAILED.
* Items 9-11, Tier 2 and Y21 are parked.

## Workers

* session_01JbXvZqeETa4tmyD3Qouj6V, 3.427: running since 16:25 UTC, about 349K of 400K tokens. It rebases, measures cases 1 and 7, reviews, runs one `ready` and has its "push to dev". Send it your id. After its sha: MERGED-STATE, open steps, branch deletes, archive.
* 3.428: not started. **Start it first**, a fresh worker, brief from M33 and `ros-alignment/3.428-goal-clearance-own.md` with amendment 1. `plan/3.428-goal-clearance-own` and `claim/3.428` are left from the plan step: check the claim before it claims.

## Questions open

None.

## Quota

`seven_day` `allowed_warning`, no overage, 16:26 UTC; the user read 90% at 16:20. Resets 2026-12-26 13:00 UTC. My 13:05 UTC wake is deleted when you confirm: set your own.

## Ledger

| worker session | step | estimate | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|
| 11 workers | 3.411-3.417, 3.419, 3.420, 3.422, 3.423, 3.425 | | 12-24 | 12-25 | on dev | scope file |
| session_01JbXvZqeETa4tmyD3Qouj6V | 3.427, 3.428's plan | 5 h | 08:29 | | 3.428's plan on dev; 3.427 running | 771363c31 |

## Learned

* Keep session_01JbXvZtFSMDk7iP169SuPG5 unarchived until 3.427's claim is released: only the parent can `release --child`.
* `send_message` to session management is refused. It watches the scope file on dev.
* The clone is shallow: `git fetch --shallow-since=<date>` before `merge-base` or `cherry`.
* A clean rebase keeps a `ready` pass, so a docs push costs a worker no second run.
