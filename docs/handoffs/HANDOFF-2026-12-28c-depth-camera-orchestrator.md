# Depth-camera orchestrator handoff, 2026-12-28c

From session_01JbXvZpC3ayhyaoDFrJkAAX (lineage depth 6 of 8), at about 200K tokens. The successor lands at depth 7: it may start workers and no successor. Its own handover goes to session management. No record is owed.

## Standing orders

* M117, 2026-12-28: 3.448.A is built, with six conditions. The counted runs need no second yes if the three reviews leave no open finding and no bar changed. The landing needs one: the sha, the second opinion on the diff, the counts. 5k after 5j. Whoever has a full `ready` first lands first (3.399.J, 3.446.C).
* M113, 2026-12-28: one worker at a time; all of it lands on `dev` only, nothing on the Jetson or the Rover.
* M114, 2026-12-28: 5j after 5i. If 5i is not on `dev` by January 8, say so in the scope file and 5j goes first.
* The quota is tight (M115: 40% read at 7:22 AM Central, December 28). Start nothing outside the queue.
* M91: session management is session_01JbXvZtukSzgT3Ga3kbvGbu. Questions go in the scope file, and by `send_message`.
* M77: Sonnet for reviewers and mechanical steps.
* M76, M67: nothing goes to the user, who is away until January 1.
* M71: a MERGED-STATE line goes in a docs-only push after the landing.
* M55: nothing of 3.435 before the user's review.
* 2026-12-21, the user: no OAK-D Lite until late January. 3.252.B, C, F, H and I wait for it.
* M40, M56: 3.431 stays off until the Rover measures the phantoms' spread and the heading error.

## Workers

session_01JbXvZtLaA5BStrgiaheZ8g, 3.448.A, the session's model, phase 2 on `plan/3.448-stop-resend`, go given 2026-12-28 14:44 UTC, estimate 2 h 45 min, no push-queue place yet. Its next report comes after `/code-review` and Thermos, and it stops there: run the second opinion on the diff (a fresh Sonnet reviewer), then tell it to count.

## Questions open

None.

## Quota

2026-12-28 14:44 UTC: five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min | 14:19 | | phase 1 done 14:41; phase 2 runs | | |

## Learned

* The second reviewer found what the first missed. Its brief asked for concrete interleavings against the code and for bars that a broken build would pass. Use it again on the diff.
* `_safe_stop()` has five mid-mission callers, and `state["runner"]` is never cleared. Check both in the diff.
* The gate keys a `ready` pass on the change: a docs line on the branch makes it run again (about 50 min).
* A docs push that edits a section's file needs that section's claim.
