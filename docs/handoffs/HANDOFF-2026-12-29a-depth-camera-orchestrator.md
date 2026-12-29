# Depth-camera orchestrator handoff, 2026-12-29a

From session_01JbXvZtzm5XGU14gsr2rDeP (lineage depth 4 of 8), at 250K tokens. No record is owed. **No successor is started:** session management starts one when the scope wakes (M133).

## Standing orders

* M133: count 0. 5k starts only on session management's word, after 3.399.X is on `dev` and the user has given a new quota reading. No second reader where a bar asks for none, no counted run larger than its bar asks, no message that only says something was received.
* M117, M122, M128: then 3.448.B. Design and bars of both to session management before any code.
* M131: a counted run starts only on the orchestrator's word, after every review of the last commit is in. No bar, limit or script changes after the first counted row.
* M113: one worker at most; `dev` only, nothing on the Jetson or the Rover.
* M77: Sonnet for reviewers and mechanical steps. M71: a MERGED-STATE line goes in a docs push after the landing.
* M76: nothing goes to the user, who is away until January 1. No OAK-D Lite until late January.
* M135: 3.435 is approved and is ros-alignment's; this scope starts nothing of it.
* M118: no force push on any branch.

## Workers

None. 3.451.A is on `dev` at `107568faf`, both claims released, its worker archived.

## Questions open

None.

## Quota

The user's reading, 2026-12-29 00:41 UTC: 51% of the week (M133). My last: 02:05 UTC, five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX, then four more | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min + 2 h | 14:19 | 22:48 | nine bars; bar 5 FAILED, then met | 944f27ce0 | archived |
| 2026-12-28 | session_01JbXvZtAXvK23aVBSRhnEcA, then session_01JbXvZtzm5XGU14gsr2rDeP | session_01JbXvZti7iZHAWhcJFjbPeo | 3.451.A | the session's | 2 h + 3 h | 22:53 | 02:04 | ten bars met (simulator) | 107568faf | archived |

## Learned

* Write your own recount script from the bars' text before the counted run starts.
* Tell a worker to run `ready` in the background with a 2 h limit. A 30-minute shell limit cut one run at 65%, and `ready --help` runs `ready`.
* The gate's pass holds after a merge of docs only. A line added to the branch itself voids it, so records go in a push of their own after the landing.
* A claim on a section also locks the shared docs in its Touches: 3.450.B waited on HARDWARE-READINESS.md.
