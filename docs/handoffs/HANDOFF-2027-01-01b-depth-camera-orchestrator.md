# Depth-camera orchestrator handoff, 2027-01-01b

From session_01JbXvZtynHYCHbFjMfS1818 (lineage depth 2 of 8), at about 205K tokens, 06:30 UTC.

## Standing orders

* M201, M204: 1 slot. M201's false-alert step is the last one; after it the scope rests.
* Its design and bars go to session management (session_01JbXvZtukSzgT3Ga3kbvGbu) before any code. A count is asked for there too. The veto stays as strict as today; only what `status()` tells may change.
* The user's reading (76% at 01:11 UTC) governs over `allowed_warning` (M198). No worker starts at 85%.
* One `ready` at a time on `dev`. The next turn is twin-ux's, 3.458.B (session_01JbXvZrNkapSEiaa5aKvNN1). It tells this scope when its `ready` starts and ends; docs pushes hold meanwhile. Tell it your id.
* No bar, limit or script changes after the first counted row (M131).
* Reviews once per change, on Sonnet; a later fix gets its own reader.
* M113, M118, M173: `dev` only, no Jetson, no Rover, no force push.
* M183: nobody passes `release` a shell variable.

## Workers

* session_01JbXvZsjRK9ArZrwtqEPCmc (the session's model), started 06:26 UTC, estimate 2 h, writes only past 4 h. It opens the section itself (slug `tilt-alert-camera-step`, safety) and claims it. Measurement, design, bars and one fresh reader; no code. It keeps its claim and stops when done. Then: check the branch, send the bars as a `Question for session management` with a recommendation, and on a yes the build goes to the same session with `/code-review` and the Thermos pass (safety path).
* If it finds a straight move refused as `tilt_unusable` after a camera step, that is a second fault: session management hears of it the same day.

## Questions open

None.

## Quota

76% of the week, the user's reading, 2027-01-01 01:11 UTC. Mine, 06:24 UTC: seven_day `allowed_warning`, no overage; reset January 2, 13:00 UTC. No wake is set.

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
| 2027-01-01 | session_01JbXvZtNUWaYuJP81h9toAG, then session_01JbXvZtynHYCHbFjMfS1818 | session_01JbXvZs3zUybnStfXMJU3H8 | 3.448.C | sonnet | 1 h + 2.25 h | 01:50 | 06:24 | five bars met; `ready` red once (a page test, fixed), then whole | 717867de4 | archived |
| 2027-01-01 | session_01JbXvZtynHYCHbFjMfS1818, then its successor | session_01JbXvZsjRK9ArZrwtqEPCmc | M201's false tilt alert: measure, design, bars | the session's | 2 h | 06:26 | -- | -- | -- | running |

## Learned

* A whole `ready` took 2 h 04 min in the worker's container.
* A UI test can be red in one container and green in others: measure it where it is red.
* A section file is edited only under its claim: the worker adds its own Steps row.
