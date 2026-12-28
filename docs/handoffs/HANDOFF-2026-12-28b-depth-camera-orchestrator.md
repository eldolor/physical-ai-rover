# Depth-camera orchestrator handoff, 2026-12-28b

From session_01JbXvZtEZ1hJn9j1iZRuD8g (lineage depth 5), at about 205K tokens. The successor lands at depth 6 and may still start workers and one successor (depth 7), which may not. No record is owed.

## Standing orders

* M113, 2026-12-28: one worker at a time. Next is 5i, a new section: section, design and bars first, and the design to session management before any code. `overlap` before the first edit: twin-ux holds 3.399 (3.399.J runs) and may touch the same server files.
* M114, 2026-12-28: 5j, a missed board reboot, after 5i. If 5i is not on `dev` by January 8, say so in the scope file and 5j goes first.
* M115, 2026-12-28 (to missions): the user read 40% of the week at 7:22 AM Central; that pace empties it about a day early. Start nothing outside the queue.
* M91, 2026-12-27: session management is session_01JbXvZtukSzgT3Ga3kbvGbu. Questions and reports go in the scope file; `send_message` reaches it too.
* M113, M78: this work lands on `dev` only; nothing goes to the Jetson or the Rover.
* M77, 2026-12-26: Sonnet for reviewers and mechanical steps.
* M76, 2026-12-26, the user: nothing goes to the user from an orchestrator or a worker.
* M71, 2026-12-26: a MERGED-STATE line goes in a docs-only push after the landing.
* M67, 2026-12-26: the user is away until January 1.
* M55, 2026-12-26: nothing of 3.435 before the user's review.
* 2026-12-21, the user: no OAK-D Lite until the replacement Rover (late January). 3.252.B, C, F, H and I wait for it.
* 3.431 stays off until the Rover measures the phantoms' spread and the heading error (M40, M56).

## Workers

None. 3.252.O is on `dev`, its worker archived.

## Questions open

None.

## Quota

2026-12-28 14:16 UTC: five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

The week's earlier rows are in HANDOFF-2026-12-28-depth-camera-orchestrator.md; copy them only for a week's report.

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived; 47 min of it held behind 3.447.B |

## Learned

* For 5i: 3.445's section, lines 99 to 140, has the three faults: the table's first row, and "Open" bullets 3 and 4.
* 3.447.B (`49048d67f`) changed `robot/safety.py`: `_line_v()` replaces `_capped_bar_v()`. The safety ENGINEERING.md changed too.
* No await may sit between the last `refuse_the_built()` and `state["runner"] = runner` in `launch()`.
* The gate keys a `ready` pass on the change. Any edit to the branch, a docs line too, makes it run again (about 50 min): push the code first, then the `ready` result as a docs push.
* A docs push that edits a section's file needs that section's claim: claim, push, release.
