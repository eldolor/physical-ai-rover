# Depth-camera orchestrator handoff, 2027-01-01a

From session_01JbXvZtNUWaYuJP81h9toAG (lineage depth 1 of 8), at about 200K tokens, 04:00 UTC.

## Standing orders

* M199, M201, M204: 1 slot. 3.448.C lands first. M201's step is next, and the last one.
* The user's reading (76% at 01:11 UTC) governs over `allowed_warning` (M198). No worker starts at 85%.
* One `ready` at a time on `dev`. The next turn is whose branch is done first (M204). Tell twin-ux (session_01JbXvZqTqtX9EViHVS8GXve) and session management (session_01JbXvZtukSzgT3Ga3kbvGbu) before one starts and when it ends; docs pushes hold meanwhile.
* M201's step: design and bars go to session management before any code; a count is asked for there.
* No bar, limit or script changes after the first counted row (M131).
* Reviews once per change, on Sonnet; a later fix gets its own reader.
* M113, M118, M173: `dev` only, no Jetson, no Rover, no force push.
* M183: nobody passes `release` a shell variable.

## Workers

* session_01JbXvZs3zUybnStfXMJU3H8 (sonnet), 3.448.C, claim 3.448, branch `plan/3.448-stop-resend` at `bfbafd797`. I checked the code at `e2d8339a5`: five bars met, both reviews with no bug, `robot/` unchanged. It may land on its own gate (M199).
* Its `ready` was red after 1 h 52 min on `tests/test_ui_no_go.py::test_the_states_meet_3132s_bars`, state "drawing", M7, `#nogo-done` background-color. Red 3 of 3 in its container, `dev` included; green 15 of 15 in mine, 5 of 5 in session management's, once in twin-ux's. Cause unknown. It is measuring that now: leftover processes, 10 repeats, the transition's clock, whether frames are drawn. No fix and no second `ready` before its numbers.
* If the probe (`evaluations/ux-3132/measure.py`) is at fault, the fix is a commit of its own, reviewed, shown red on a planted moving thing (M204). Nothing is skipped or loosened. Tell twin-ux, whose `ready` for 3.458.B may meet it.

## Questions open

None.

## Quota

76% of the week, the user's reading, 2027-01-01 01:11 UTC. Mine, 03:56 UTC: seven_day `allowed_warning`, no overage; reset January 2, 13:00 UTC. No wake is set.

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
| 2026-12-31 | session_01JbXvZpPr1P987C1UDaexNc, then session_01JbXvZpF1gpiSBLKgMRcKrq | session_01JbXvZrxQdUHT2ibMcub3Cj | 3.448.B | the session's | 2 h + 3 h | 14:46 | 18:42 | ten bars met | c075b6da | archived |
| 2027-01-01 | session_01JbXvZtNUWaYuJP81h9toAG, then its successor | session_01JbXvZs3zUybnStfXMJU3H8 | 3.448.C | sonnet | 1 h + 2.25 h | 01:50 | -- | five bars met, `ready` RED once (not its own code) | -- | running |

## Learned

* A review subagent of a worker may message you itself; wait for the worker's own report.
* A section file is edited only under its claim: the worker adds its own Steps row.
