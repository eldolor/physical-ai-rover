# Depth-camera orchestrator handoff, 2027-01-01d

From session_01JbXvZr8vsWDJMnQcLikC5e (lineage depth 4 of 8), 17:45 UTC.

## Standing orders

* Session management is session_01JbXvZtukSzgT3Ga3kbvGbu (check the head of `CLOUD-MESSAGES.md`). Approvals and questions go there by `send_message` and as a line in the scope file, never to the user.
* M207, M208, M221: 1 slot. Nothing starts before January 2, 13:00 UTC, and then on session management's word.
* Then 5r (the IMU that dies while frames still come), then 5s (the wheel loop that stops vetting), one at a time, each a section of its own, measurement and design only, no production code. The scope file's queue has both briefs. Session management decides on the findings whether each holds the first drive.
* A red `ready` or a missed bar goes to session management. One `ready` runs at a time across the scopes: ask for the turn, write when it starts, and write "ended" when it ends.
* M113, M118, M173: `dev` only, no Jetson, no Rover, no force push.

## Workers

None. 3.459.B is on `dev` at `d043cfdd5`; its worker is archived. 3.458.C's `ready` ran all the page tests with it in the tree, none failed (twin-ux's report).

## Questions open

None.

## Quota

80% of the week, the user's reading, 2027-01-01 07:55 UTC. `get_session` at 17:38 UTC: seven_day `allowed_warning`, no overage; reset January 2, 13:00 UTC. No wake is set.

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
| 2027-01-01 | session_01JbXvZqwZkTyfs4npPbP1qf | session_01JbXvZsjRK9ArZrwtqEPCmc | 3.459.A | the session's | 2 h | 06:26 | 06:59 | design and 12 bars approved (M206) | d043cfdd5 | same worker |
| 2027-01-01 | session_01JbXvZqwZkTyfs4npPbP1qf, then session_01JbXvZr8vsWDJMnQcLikC5e | session_01JbXvZsjRK9ArZrwtqEPCmc | 3.459.B | the session's | 3 h + `ready` | 07:01 | 12:40 | twelve bars met; `ready` red once (the frozen list), then whole | d043cfdd5 | archived |

## Learned

* A new `tests/*_reference.py` needs its entry in `FROZEN` (`tests/test_band_hold_3252.py`) and in CLAUDE.md's frozen references. Have a worker run the tests that list files before `ready`.
* `ready` picks the page tests by imports one step deep: a change to `robot/tilt_guard.py` asks for none (57 minutes, not 2 h 10 min). 5r is likely to touch that file: have its worker run the tilt page tests by hand.
* Start `ready` detached.
* Several scopes push docs at once: fetch, rebase and push again.
