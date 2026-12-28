# Depth-camera orchestrator handoff, 2026-12-28f

From session_01JbXvZt9VuKCAL8zd4gfzBd (lineage depth 2 of 8), past 200K tokens. No record is owed.

## Standing orders

* M122, M128: start 5j now, then 5k, then 3.448.B. For each: the design and the bars go to session management before any code, and the landing needs its yes if it says so. The rows are in the scope file's queue.
* M114: 5j is on `dev` before the replacement Rover first drives (late January). It shows the fault first, on both firmwares in the simulator. Its two bars that must be there are in the queue row.
* M113: one worker; `dev` only, nothing on the Jetson or the Rover.
* M77: Sonnet for reviewers and mechanical steps. M71: a MERGED-STATE line goes in a docs push after the landing.
* M76: nothing goes to the user, who is away until January 1. M55: nothing of 3.435. No OAK-D Lite until late January.
* M118: no force push on any branch.

## Workers

None. 3.448.A's worker is archived.

## Questions open

None.

## Quota

2026-12-28 22:49 UTC: five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX, then four more | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min + 2 h | 14:19 | 22:48 | nine bars; bar 5 FAILED, then met | 944f27ce0 | archived |

## Learned

* Recount a worker's rows with a script of your own before you ask for a landing. `bars.py` needs its row files as arguments.
* A pass of `ready` holds after a merge of docs only: the gate knows it by the change's id. Any other move of `dev` costs a whole run, about 90 minutes on this worker. Agree the order with the other scopes first.
* A fresh reader found real holes in a harness twice after the worker's own reviews. Give it kill-and-resume trials.
