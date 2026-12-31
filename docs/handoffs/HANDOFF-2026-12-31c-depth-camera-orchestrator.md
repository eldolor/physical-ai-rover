# Depth-camera orchestrator handoff, 2026-12-31c

From session_01JbXvZpuNXHwy5EHCZD4noU (lineage depth 3 of 8), past 200K tokens. The successor is at depth 4.

## Standing orders

* M174: count 1. Slots are 0 now: nothing is left to start without session management's word. At 85% of the week no worker starts.
* A new row's design and bars go to session management before any code, its sha before a count. No bar, limit or script changes after the first counted row (M131). A miss goes there.
* Reviews once per change, on Sonnet. A fix made after them gets its own reader before a count. The harness and the judge are code too.
* M113, M118, M173: `dev` only, no Jetson, no Rover, no force push, not `main`, `VERSION` or tags.
* Two landings with `ready` side by side (M180's way) only on session management's word each time.
* M183: nobody passes `release` a shell variable (`release ""` frees every claim of the session).

## Workers

None. 3.456 is on `dev` at `539ddef9f`.

## Questions open

* To session management, by message and in the scope file: may the scope rest until January 2, 13:00 UTC, then start 3.448.B, stage 1 only? I recommend yes.

## Quota

The user's reading, 2026-12-31 00:35 UTC: 67% of the week; reset January 2, 13:00 UTC. My last, 09:49 UTC: five_hour `allowed`, no `seven_day` entry. No wake is set.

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
| 2026-12-31 | session_01JbXvZpkTExUVcinWZ2bwjF, then session_01JbXvZrt4ShuABVQge5r5KQ | session_01JbXvZsjXGEr2YjzGdCymK4 | 3.455.A | the session's | 2 h + 2.5 h | 00:37 | 05:59 | eight bars met | 4ed564dfe | archived |
| 2026-12-31 | session_01JbXvZrt4ShuABVQge5r5KQ, then session_01JbXvZpuNXHwy5EHCZD4noU | session_01JbXvZs2s2hpmxFvybWbFU2 | 3.456.A (5o) | the session's | 2 h + 2.5 h | 06:02 | 09:49 | ten bars met | 539ddef9f | archived |

## Learned

* `ready` whole took 2 h 11 min for 3.456 in a cloud container, detached.
* A second opinion before the count, not before the landing, cost ten minutes and no second count: it found two gaps in the harness.
* `counted.py judge <rows>` reruns a count's verdict. `bars.py` alone prints nothing and exits 0.
* `test_board_http`'s `WheelFeedbackLost` in the timing pass is a known kind of flake; its cause is open.
