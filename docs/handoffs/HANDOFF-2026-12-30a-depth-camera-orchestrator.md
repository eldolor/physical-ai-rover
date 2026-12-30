# Depth-camera orchestrator handoff, 2026-12-30a

From session_01JbXvZtVtFGpafq3ZrXUv6G (lineage depth 6 of 8), at 272K tokens. No successor is started: nothing runs before the reset, and M166 asks for no handover that is not needed. I start one when session management gives the word. It would be at depth 7, able to start workers but no successor. No record is owed.

## Standing orders

* M166: nothing starts before the reset, January 2, 13:00 UTC, and session management's word. Then the watchdog row (5n) and the row for two gaps (5o, M167), then 3.448.B. Count 1. At 85% of the week no worker starts.
* M166: reviews once per change, on Sonnet. Write to session management only for a question, a sha to read, a miss, a landing or a hold on `dev`.
* A new row's design and bars go to session management before any code, its sha before a count. No bar, limit or script changes after the first counted row (M131). A miss goes to session management.
* M76: nothing goes to the user, who is away until January 1. M113: `dev` only, nothing on the Jetson or the Rover. M118: no force push.

## Workers

None.

## Questions open

None.

## Quota

The user's reading, 2026-12-30 00:55 UTC: 64% of the week. My last, 04:49 UTC: five_hour `allowed`, no `seven_day` entry. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX, then four more | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min + 2 h | 14:19 | 22:48 | nine bars; bar 5 FAILED, then met | 944f27ce0 | archived |
| 2026-12-28 | session_01JbXvZtAXvK23aVBSRhnEcA, then session_01JbXvZtzm5XGU14gsr2rDeP | session_01JbXvZti7iZHAWhcJFjbPeo | 3.451.A | the session's | 2 h + 3 h | 22:53 | 02:04 | ten bars met | 107568faf | archived |
| 2026-12-29 | session_01JbXvZsTaKjcVkVbeQY9Apm | session_01JbXvZrFT2uVQBZzqssv6Si | 3.452.A | the session's | 1.5 h + 2.5 h | 07:18 | 10:30 | ten bars met | 26742a212 | archived |
| 2026-12-29 | session_01JbXvZtzL33P6dbuZrpW5zK, then session_01JbXvZphFGLM6bAiJM5QjBn | session_01JbXvZrmurNegiPoAoZfan8 | 3.452.B | the session's | 1.5 h + 2.5 h | 10:33 | 18:22 | nine bars met | 706c6ec46 | archived |
| 2026-12-29 | session_01JbXvZsVhZg2m786uE6ynic, then two more | session_01JbXvZtDhRmd3qKD15FhNPW | 3.453.A | the session's | 1.5 h + 3.5 h | 19:59 | 23:09 | seven bars met, bar 1 FAILED | 9a13fbabb | archived |
| 2026-12-29 | session_01JbXvZqMh49C2oDNfcHPCHh, then session_01JbXvZtVtFGpafq3ZrXUv6G | session_01JbXvZtt8TjtKd5LKZ2MzKN | 3.454.A | the session's | 2 h + 3 h | 21:15 | 04:49 (12-30) | six bars met, bars 4 and 7 FAILED; the turn check met | 09cf3eda7 | archived |

## Learned

* `ready` with the UI tests takes 1 h 54 min in a cloud container, without them 52 min. `dev` is held for all of it.
* A bar on one turn's angle needs more than 5 degrees: single 90 degree turns vary by about 2 (standard deviation, simulator).
* 5n's fix uncovers the `/wheels` fault, so 3.454's `/wheels` test runs first.
