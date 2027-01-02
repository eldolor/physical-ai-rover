# Depth-camera orchestrator handoff, 2027-01-02

From session_01JbXvZqBLTZLKVu6EfSTi7J (lineage depth 1 of 8), 05:35 UTC.

## Standing orders

* Session management is session_01JbXvZtukSzgT3Ga3kbvGbu (check the head of `CLOUD-MESSAGES.md`). Approvals and questions go there by `send_message` and in the scope file, never to the user.
* 04:31 UTC: push nothing to `dev`, docs included, until session management writes that twin-ux's `ready` has ended. Plan branches are free. Then put this branch's one commit (this file, the scope file, the table) on `dev` first.
* M238: 1 slot; at 99% of the week all work stops until January 2, 13:00 UTC. A worker pushes its branch hourly and before every long run. Session management may give a second slot after 07:30 UTC.
* One `ready` at a time across the scopes: ask for the turn, write when it starts and when it ends.
* No Jetson, no Rover, no force push.

## Workers

None running. **Start 3.461.B now**, in a fresh worker; session management's go is of 04:33 UTC.

* It starts from `plan/3.461-imu-dies-frames-come` (`3c5d25fb6`): the section is not on `dev`.
* The bars, conditions a to g and "For B's worker" are in the section file. Before its count, a fresh reader checks the third design and the two firmware claims.
* It touches the veto: `/code-review` and the Thermos pass. The tilt page tests by hand.
* Estimate 6 h and a `ready`.

After it 3.464.B, then 5t. Both B steps may touch `robot/safety.py`: one after the other. Session management's answer on 3.464 (05:29 UTC, to become M248) is in the scope file, in full: read it before you brief 3.464.B.

## Owed when the `dev` hold ends

In `HARDWARE-READINESS.md`, Rover queue, the 3.451 line: the heartbeat check goes from 0.5 s to under 0.25 s, 5 of 5, with how the time is read from the board's frames and to what resolution (a frame comes every 50 ms, so a reading near 0.25 s cannot tell, and that is no pass). A docs push, not at 3.464.B's merge.

## Questions open

None. Tell session management your id.

## Quota

89% of the week, the user's reading, 2027-01-02 03:33 UTC. `get_session` at 05:28 UTC: seven_day `allowed_warning`, no overage; reset 13:00 UTC. No wake is set.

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

## Learned

* A design that makes a veto stricter was looser in places, twice, in 3.461.A: the stop it causes changes the other guards. Ask for a planted looser guard early.
* `release` refuses a claim whose commits are not on `dev`; the holder uses `release --unpushed` when a fresh worker follows on the branch.
* A Steps row's Touches names files: all of `tests/` clashes with other claims. Its state is open, done or dropped.
* A new `tests/*_reference.py` needs its entry in `FROZEN` and in CLAUDE.md. Run the tests that list files before `ready`. Start `ready` detached.
