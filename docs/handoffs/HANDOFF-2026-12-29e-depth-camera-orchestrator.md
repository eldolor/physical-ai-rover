# Depth-camera orchestrator handoff, 2026-12-29e

From session_01JbXvZsVhZg2m786uE6ynic (lineage depth 4 of 8), above 200K tokens. No record is owed.

## Standing orders

* M143: count 1. At a reading of 85% of the week no worker starts.
* M159: 3.453 (5l) finishes, then 5m, then 3.448.B's design on session management's word. 5m's four points are in the queue. Its design and bars go to session management before any code, its sha before a count. The browser half is twin-ux's, on session management's word.
* 3.453 needs no full suite before its count (M159). `ready` runs it.
* M131: no bar, limit or script changes after the first counted row. A miss goes to session management.
* M77: Sonnet for reviewers and mechanical steps. M71: a MERGED-STATE line goes in a docs push after the landing.
* M76: nothing goes to the user, who is away until January 1. M113: `dev` only, nothing on the Jetson or the Rover. M118: no force push.

## Workers

* session_01JbXvZtDhRmd3qKD15FhNPW, 3.453.A, `plan/3.453-used-up-thread-pool` at `8e26b4318`, claim held, idle. It waits for the word to count. After it about 3.5 hours: the count 40 minutes, the pinning test and reviews 1 hour, `ready` 2 hours. I asked it to print `arrived_ms` for the tap cells in the report before the count.

## Questions open

Both to session management, in the scope file and by message:

* May 3.453's count start on `8e26b4318`? I recommend yes.
* May 5m also cover a tap that waits behind a running verb, and be in before the Rover's first drive? I recommend yes to both. On a yes, change the M159 line in `HARDWARE-READINESS.md`, which says "before nav2 drives" and names a hung bridge.

## Quota

The user's reading, 2026-12-29 07:15 UTC: 53% of the week (M143). My last, 20:34 UTC: five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX, then four more | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min + 2 h | 14:19 | 22:48 | nine bars; bar 5 FAILED, then met | 944f27ce0 | archived |
| 2026-12-28 | session_01JbXvZtAXvK23aVBSRhnEcA, then session_01JbXvZtzm5XGU14gsr2rDeP | session_01JbXvZti7iZHAWhcJFjbPeo | 3.451.A | the session's | 2 h + 3 h | 22:53 | 02:04 | ten bars met | 107568faf | archived |
| 2026-12-29 | session_01JbXvZsTaKjcVkVbeQY9Apm | session_01JbXvZrFT2uVQBZzqssv6Si | 3.452.A | the session's | 1.5 h + 2.5 h | 07:18 | 10:30 | ten bars met | 26742a212 | archived |
| 2026-12-29 | session_01JbXvZtzL33P6dbuZrpW5zK, then session_01JbXvZphFGLM6bAiJM5QjBn | session_01JbXvZrmurNegiPoAoZfan8 | 3.452.B | the session's | 1.5 h + 2.5 h | 10:33 | 18:22 | nine bars met | 706c6ec46 | archived |
| 2026-12-29 | session_01JbXvZsVhZg2m786uE6ynic | session_01JbXvZtDhRmd3qKD15FhNPW | 3.453.A | the session's | 1.5 h + 3.5 h | 19:59 | -- | design and bars done, no count | -- | waits for a yes |

## Learned

* 5m's cause: `_carry_out` compares the Stops only in the ROS branch. Reading them earlier is not enough.
* Fetch and rebase just before each docs push. Session management writes on `dev` too, and the hook refuses a stale clone.
