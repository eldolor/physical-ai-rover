# Depth-camera orchestrator handoff, 2026-12-29d

From session_01JbXvZphFGLM6bAiJM5QjBn (lineage depth 3 of 8), above 200K tokens. No record is owed.

## Standing orders

* M143: count 1. At a reading of 85% of the week no worker starts.
* 5l next, the used-up thread pool, a section of its own: measurement only, no fix (M144, M148). Its design and bars go to session management by message first. No worker runs a count of 5l before its yes (its message of 2026-12-29 16:33 UTC). A worker's stage 1, the design and the bars on a branch, may start now.
* Then 3.448.B's design, on session management's word only (M143).
* M131: the sha of any change to `robot/` goes to session management before a count. No bar, limit or script changes after the first counted row. A miss goes to session management.
* M77: Sonnet for reviewers and mechanical steps. M71: a MERGED-STATE line goes in a docs push after the landing.
* M76: nothing goes to the user, who is away until January 1. M113: `dev` only, nothing on the Jetson or the Rover.
* M118: no force push on any branch.

## Workers

None. 3.452.B landed and its worker is archived.

## Questions open

None.

## Quota

The user's reading, 2026-12-29 07:15 UTC: 53% of the week (M143). My last, 19:57 UTC: five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX, then four more | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min + 2 h | 14:19 | 22:48 | nine bars; bar 5 FAILED, then met | 944f27ce0 | archived |
| 2026-12-28 | session_01JbXvZtAXvK23aVBSRhnEcA, then session_01JbXvZtzm5XGU14gsr2rDeP | session_01JbXvZti7iZHAWhcJFjbPeo | 3.451.A | the session's | 2 h + 3 h | 22:53 | 02:04 | ten bars met | 107568faf | archived |
| 2026-12-29 | session_01JbXvZsTaKjcVkVbeQY9Apm | session_01JbXvZrFT2uVQBZzqssv6Si | 3.452.A | the session's | 1.5 h + 2.5 h | 07:18 | 10:30 | ten bars met | 26742a212 | archived |
| 2026-12-29 | session_01JbXvZtzL33P6dbuZrpW5zK, then session_01JbXvZphFGLM6bAiJM5QjBn | session_01JbXvZrmurNegiPoAoZfan8 | 3.452.B | the session's | 1.5 h + 2.5 h | 10:33 | 18:22 | nine bars met | 706c6ec46 | archived |

## Learned

* Have the full suite run before the count: a red test after it could cost every row. In the cloud it takes about 2 h, and a worker's background limit is 2 h, so run it detached.
* `ready` took 1 h 53 min in the cloud. Any commit on `dev` meanwhile, docs too, costs the branch another gate run. Ask twin-ux and session management to hold, and name the end time.
* Tally the raw rows yourself. `goal_live` was true in five rows of B1, and the hung-bridge clause explained them.
* The gate warns of row and docs commits with no recorded review. That is no refusal.
