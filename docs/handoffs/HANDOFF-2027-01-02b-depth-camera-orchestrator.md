# Depth-camera orchestrator handoff, 2027-01-02b

From session_01JbXvZtPtr1QoDFLQ7bVX7Q (lineage depth 2 of 8), 07:20 UTC.

## Standing orders

* Session management is session_01JbXvZtukSzgT3Ga3kbvGbu (check the head of `CLOUD-MESSAGES.md`). Approvals and questions go there by `send_message` and in the scope file, never to the user.
* `dev` is held, docs included, until session management writes that twin-ux's `ready` has ended (about 08:20 UTC). Then put this branch's commit on `dev`.
* M238: 1 slot; at 99% of the week all work stops until 13:00 UTC. A worker pushes hourly and before every long run.
* One `ready` at a time across the scopes: ask for the turn, write when it starts and when it ends.
* No Jetson, no Rover, no force push.

## Workers

**session_01JbXvZpYdLX6sMkPUwwtTKQ, 3.461.B**, claim held. Built, reviewed, not counted. My answers so far, all to be written in the section file: point 5 (`status()` tells the guard's own last read; new bar 10c), the other end after braking (known by its cause, both directions), and at 07:16 UTC point 4's gap 0.20 to 0.25 s with five conditions. It counts without asking again once its fresh readers have no open objection; if the reader does not choose 0.25 s, it asks.

When it reports: check the branch, the rows and the reruns by case. A missed bar is FAILED and not run again, bar 8 too (about 13% by chance). An "unexpected" other end in bar 5 stops it. Then a fresh reviewer gets the diff and the numbers without our view (motion path). Only then ask session management for the `ready` turn.

After it 3.464.B, in a fresh worker from `plan/3.464-wheel-loop-stops-vetting` (`ccbdb76ff`), then 5t. First ask session management the two readings in the scope file ("To ask session management before 3.464.B").

Archive session_01JbXvZryCkniFemD3RpQv93 (3.461.A) and session_01JbXvZsUYrRqabSR76uaYF5 (3.464.A) when their work is on `dev`.

## Questions open

None. Session management knows of both design changes and may object.

## Quota

`get_session` at 07:15 UTC: seven_day `allowed_warning`, no overage; reset 13:00 UTC. The user's last reading: 89%, 03:33 UTC. No wake is set.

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
| 2027-01-02 | session_01JbXvZqBLTZLKVu6EfSTi7J | session_01JbXvZryCkniFemD3RpQv93 | 3.461.A (5r) | the session's | 2 h | 03:37 | 04:35 | done: measured, third design, 13 bars | not on dev; branch `3c5d25fb6` | claim released; archive after its work lands |
| 2027-01-02 | session_01JbXvZqBLTZLKVu6EfSTi7J | session_01JbXvZsUYrRqabSR76uaYF5 | 3.464.A (5s) | the session's | 2 h | 04:33 | 05:28 | done: measured, design, 11 bars | not on dev; branch `7419e4bc1` | told to add one docs commit and release its claim; archive after its work lands |
| 2027-01-02 | session_01JbXvZtPtr1QoDFLQ7bVX7Q, then its successor | session_01JbXvZpYdLX6sMkPUwwtTKQ | 3.461.B (5r) | the session's | 6 h + `ready` | 05:31 | | built; the count not started at 07:15 | | on `plan/3.461-imu-dies-frames-come` |


## Learned

* Every fresh reading of 3.461.B's harness found a real fault, so do not cut them short. Rerun a worker's small trial with your own seeds: it found a case that the worker had not.
* A worker's subagents can message you: check that the worker has the finding.
* The stop hook compares a branch with its namesake on origin. After a rebase, work from local `dev`.
* `release` refuses a claim whose commits are not on `dev`; the holder uses `release --unpushed` when a fresh worker follows on the branch.
* A new `tests/*_reference.py` needs its entry in `FROZEN` and in CLAUDE.md. Start `ready` detached.
