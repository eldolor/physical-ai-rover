# Depth-camera orchestrator handoff, 2026-12-26 (c)

From session_01JbXvZsrSk7nX5cwyvSU9qr (lineage depth 0), at 242K tokens. The successor lands at depth 1. No record is owed.

## Standing orders

* M78, 2026-12-26: yes to 3.434.F, one worker, on `dev` only; the Jetson keeps its revision. Its bars, with a second opinion, go to session management in the scope file before the first counted run. M78 in `CLOUD-MESSAGES.md` lists what they must hold: copy it whole into the brief.
* M77, 2026-12-26: count 1. Sonnet for reviewers and mechanical steps. Finished branches of one scope land on one `ready`.
* M76, 2026-12-26, the user: nothing goes to the user from an orchestrator or a worker, no report, push notification or pop-up. Reports and questions go in the scope file; session management asks the user.
* M71, 2026-12-26: a MERGED-STATE line goes in a docs-only push after the landing, never on the branch.
* M67, 2026-12-26: the user is away until January 1; nobody is at the desktop, the Jetson or the Rover.
* M55, 2026-12-26: nothing of 3.435 before the user's review.
* 2026-12-21, the user: no OAK-D Lite until the replacement Rover (late January). 3.252.B, C, F, H and I wait for it.
* 3.431 stays off until the Rover measures the phantoms' spread and the heading error (M40, M56).

## Workers

None running. All claims of this scope are released. Start 3.434.F first: a new row in 3.434's Steps table, a fresh worker, estimate 3 h. Touches: `control/brain_server.py`, `control/mission_runner.py`, `service/tunnel/run.sh`, their tests, the mission spec. Evidence: 3.434.B's log and "Open" in the section file; harness `evaluations/restart-after-end-3434/` (its `mid` runs).

## Questions open

None.

## Quota

2026-12-26 21:53 UTC: five_hour `allowed`; no `seven_day` entry shows. The week resets 2027-01-02 13:00 UTC (M77). No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZpDuTfWQEutpoYXmH1 | 3.437 | sonnet | 1.5 h | 14:25 | 16:20 | met | 0bb6d7a27 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZtSHTEetGacMpHs3SH | 3.252.N | opus | 3 h | 14:36 | 17:21 | five bars met, synthetic frames | c99f418d8 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZsSxs9oz1NErQxqDyi | 3.434.A, C, D | opus | 2.5 h | 14:20 | 18:03 | met | 6cf82b45a | archived |
| 2026-12-26 | session_01JbXvZsrSk7nX5cwyvSU9qr | session_01JbXvZqRnMrUgybwQJptkCo | 3.434.B, E | opus | 3 h | 18:05 | 21:53 | met | 4e3a00b51 | archived |

## Learned

* After a push loses the race, a clean merge of `origin/dev` with an unchanged diff reuses the recorded gate pass: fetch, merge and push in one go.
* A worker's load script left busy processes running through a `ready`; have it check with `ps` before the gate.
* A mechanical step batched with a code step of the same section saves a whole `ready`.
