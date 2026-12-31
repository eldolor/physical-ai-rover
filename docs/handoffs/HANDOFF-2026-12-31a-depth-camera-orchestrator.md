# Depth-camera orchestrator handoff, 2026-12-31a

From session_01JbXvZpkTExUVcinWZ2bwjF (lineage depth 1 of 8), at about 245K tokens. The successor is at depth 2.

## Standing orders

* M174 and M177: count 1. 3.455 (5n) to its landing, then 5o on session management's word, then 3.448.B. At 85% of the week no worker starts.
* M179 with M177: every bar was met, so 3.455 lands with no further word, if on the merge `robot/server.py` and `robot/ros_drive.py` equal `95377c129`, the count's tests and 3.447.C's pass, and `ready` passes whole. The section says that the count does not cover the two sections together.
* One `ready` at a time in the project. Tell session management and body-agnostic (session_01JbXvZpfXpiQR6Xsnjng1ex) when it starts, and when `dev` is free.
* A new row's design and bars go to session management before any code, its sha before a count. No bar, limit or script changes after the first counted row (M131). A miss goes to session management.
* Reviews once per change, on Sonnet. A fix made after the reviews gets its own reader before a count.
* M113, M118, M173: `dev` only, nothing on the Jetson or the Rover, no force push, nobody touches `main`, `VERSION` or tags.

## Workers

* session_01JbXvZsjXGEr2YjzGdCymK4: 3.455.A, branch `plan/3.455-watchdog-cuts-waiting-verb` at `9c81f0ee9`, counted code `95377c129`. The count ran once, 325 runs, eight bars met; I judged the rows again and they agree. Left: merge `dev`, both sections' tests, `ready`, landing.
* After it lands: MERGED-STATE's line, the Steps row, the queue, the branch in DESKTOP-QUEUE.md. Tell session management; it tells twin-ux of the `why.stopped` row.

## Questions open

None.

## Quota

The user's reading, 2026-12-31 00:35 UTC: 67% of the week; reset January 2, 13:00 UTC. My last, 01:45 UTC: five_hour `allowed`, no `seven_day` entry. No wake is set.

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
| 2026-12-31 | session_01JbXvZpkTExUVcinWZ2bwjF, then its successor | session_01JbXvZsjXGEr2YjzGdCymK4 | 3.455.A | the session's | 2 h + 2.5 h | 00:37 | -- | eight bars met; landing | -- | running |

## Learned

* The section said 315 runs, a wrong sum; the table and `bars.py` asked for 325 before the first row. M176 to M179 may repeat 315.
* `ready` whole takes up to 2.5 hours in a cloud container (body-agnostic, 2026-12-31; 3.454's took 1 h 54 min). A background command is cut at 2 hours, which ended 3.447.C's first `ready` with no failed test. The worker starts it detached (PARALLEL-SESSIONS rule 13).
* 5o's two gaps are in 3.454's section, "Found beside it, not part of this step".
