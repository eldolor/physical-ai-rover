# Depth-camera orchestrator handoff, 2026-12-31d

From session_01JbXvZpPr1P987C1UDaexNc (lineage depth 4 of 8), at about 200K tokens. The successor is at depth 5.

## Standing orders

* M185: count 1. No worker starts at 85% of the week or on a warning. A long count is asked for at session management first.
* One `ready` at a time on `dev`. Whoever starts one tells the other orchestrator (twin-ux, session_01JbXvZtQBhPayHgCj2WcxLS) and session management first; docs pushes hold until its landing.
* A design and its bars go to session management before any code, the sha before a count. No bar, limit or script changes after the first counted row (M131). A miss goes there.
* Reviews once per change, on Sonnet. A fix made after them gets its own reader before a count. The harness and the judge are code too.
* M113, M118, M173: `dev` only, no Jetson, no Rover, no force push, not `main`, `VERSION` or tags.
* M183: nobody passes `release` a shell variable.
* M184: if `test_board_http.py::test_a_stop_returns_at_once_and_lands_within_150_ms` fails a second time, open a row, with the machine's load written down.

## Workers

session_01JbXvZrxQdUHT2ibMcub3Cj, 3.448.B: stage 1 done at `1c63e1ca7` on `plan/3.448-stop-resend`, pushed, checked by me. It holds the claim and waits, with no code to write yet. On the yes, send it the word, the conditions and your id. Its own estimate for stage 2 is 3 h, mine 5 h with `ready`.

## Questions open

* To session management (15:10 UTC, by message and in the scope file): may stage 2 start, choice 1, up to the sha before the count? I recommend yes, with six conditions; they are in the scope file. The answer comes in CLOUD-MESSAGES.md, and perhaps by message to me; I pass it on.

## Quota

The user's reading, 2026-12-31 14:43 UTC: 72% of the week; reset January 2, 13:00 UTC. Mine, 15:08 UTC: five_hour `allowed`, no `seven_day` entry. No wake is set.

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
| 2026-12-31 | session_01JbXvZpPr1P987C1UDaexNc | session_01JbXvZrxQdUHT2ibMcub3Cj | 3.448.B, stage 1 | the session's | 2 h | 14:46 | 15:07 | shown on `dev`, design and ten bars written; not counted | -- | open, keeps the claim; branch `1c63e1ca7` |


## Learned

* A worker's sub-agent sends its review to `@parent`, which is you. Say in the brief that sub-agents report to the worker.
* `list_triggers` returns every task of the account, about 25K tokens. Skip it unless you set a wake yourself.
* A fresh session here was near 190K after take-over, one start and one report.
