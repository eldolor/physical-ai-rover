# Depth-camera orchestrator handoff, 2026-12-28g

From session_01JbXvZtAXvK23aVBSRhnEcA (lineage depth 3 of 8), past 200K tokens. No record is owed.

## Standing orders

* M130: 3.451.A is built on its ten bars, four conditions of session management and three of ours. A miss of bar 3, 4, 5 or 7 stops the step and goes to session management. The landing needs its yes, with the sha, each bar's number and the reader's opinion.
* M131: a counted run starts only on the orchestrator's word, after every review of the last commit is in. No bar, limit or script changes after the first counted row.
* M114: 3.451.A is on `dev` before the replacement Rover first drives (late January).
* M117, M122, M128: then 5k, then 3.448.B. Design and bars to session management before any code.
* M113: one worker; `dev` only, nothing on the Jetson or the Rover.
* M77: Sonnet for reviewers and mechanical steps. M71: a MERGED-STATE line goes in a docs push after the landing.
* M76: nothing goes to the user, who is away until January 1. M55: nothing of 3.435. No OAK-D Lite until late January.
* M118: no force push on any branch.

## Workers

session_01JbXvZti7iZHAWhcJFjbPeo, 3.451.A, holds the claim. Branch `plan/3.451-missed-board-reboot`; `474d5e53a` was read, and no counted run is made. A fresh reader found the driver sound and asked for harness changes. The worker is making them: every `T:1` after the silence counts in bar 8, the zero's cause is judged, stops land inside a slowed refresh in bar 7, the rows' keys equal the plan's, `Host.ask()` gets a timeout. It then reports a sha.

Next: a fresh Sonnet reader on the diff since `474d5e53a`, mutation f included (a zero wheel command in `_restore_set_up()` must fail bar 8). If it is clean, send the word for the counted run. Then `ready`, the report, and the landing question.

## Questions open

None.

## Quota

2026-12-29 00:10 UTC: five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX, then four more | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min + 2 h | 14:19 | 22:48 | nine bars; bar 5 FAILED, then met | 944f27ce0 | archived |
| 2026-12-28 | session_01JbXvZtAXvK23aVBSRhnEcA, then the successor | session_01JbXvZti7iZHAWhcJFjbPeo | 3.451.A | the session's | 2 h + 3 h | 22:53 | -- | running | -- | -- |

## Learned

* Recount a worker's rows with a script of your own before you ask for a landing.
* Have the reader mutate the driver: that found the bar 8 hole, which two reviews had passed.
* A pass of `ready` holds after a merge of docs only. Any other move of `dev` costs a whole run.
