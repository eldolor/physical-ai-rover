# Depth-camera orchestrator handoff, 2026-12-26 (d)

From session_01JbXvZqHLN4eizLMxEuiUgw (lineage depth 1), at about 200K tokens. The successor lands at depth 2. No record is owed.

## Standing orders

* M79, 2026-12-26: 3.434.F's nine bars approved as at `d4ded89d2`. If bar 1, 2 or 3 fails, the worker stops and reports before any design change. The second reviewer reads the final diff again, beside `/code-review` and Thermos: can a new thread keep the brain alive, or send a `/stop` after the hooks are done?
* M78, 2026-12-26: 3.434.F lands on `dev` only; the Jetson keeps its revision.
* M77, 2026-12-26: count 1. Sonnet for reviewers and mechanical steps. Finished branches of one scope land on one `ready`.
* M76, 2026-12-26, the user: nothing goes to the user from an orchestrator or a worker. Reports and questions go in the scope file.
* M71, 2026-12-26: a MERGED-STATE line goes in a docs-only push after the landing, never on the branch.
* M67, 2026-12-26: the user is away until January 1; nobody is at the desktop, the Jetson or the Rover.
* M55, 2026-12-26: nothing of 3.435 before the user's review.
* 2026-12-21, the user: no OAK-D Lite until the replacement Rover (late January). 3.252.B, C, F, H and I wait for it.
* 3.431 stays off until the Rover measures the phantoms' spread and the heading error (M40, M56).

## Workers

session_01JbXvZqWqU9AB6Yww6ZRte9, 3.434.F, branch `plan/3.434-restart-mid-mission`, claim held: making its before runs. It sends its sha before `ready`; run the second reviewer then (Sonnet, fresh). After that `ready`, then "push to dev". Nothing else waits in the push queue.

## Questions open

For session management, 22:22 UTC, in the scope file: the `mid-both` line of bar 4. Recommended yes, with "no intervention" kept and a small fix. The worker has not been told; it waits only for that cell's after runs. Pass the answer on.

## Quota

2026-12-26 22:18 UTC: five_hour `allowed`; no `seven_day` entry shows. The week resets 2027-01-02 13:00 UTC (M77). No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZpDuTfWQEutpoYXmH1 | 3.437 | sonnet | 1.5 h | 14:25 | 16:20 | met | 0bb6d7a27 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZtSHTEetGacMpHs3SH | 3.252.N | opus | 3 h | 14:36 | 17:21 | five bars met, synthetic frames | c99f418d8 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZsSxs9oz1NErQxqDyi | 3.434.A, C, D | opus | 2.5 h | 14:20 | 18:03 | met | 6cf82b45a | archived |
| 2026-12-26 | session_01JbXvZsrSk7nX5cwyvSU9qr | session_01JbXvZqRnMrUgybwQJptkCo | 3.434.B, E | opus | 3 h | 18:05 | 21:53 | met | 4e3a00b51 | archived |
| 2026-12-26 | session_01JbXvZqHLN4eizLMxEuiUgw | session_01JbXvZqWqU9AB6Yww6ZRte9 | 3.434.F | opus | 5 h from 22:16 | 21:58 | | running | | bars at d4ded89d2 |

## Learned

* A new step's row cannot be pushed to `dev` by an orchestrator with no claim: the worker claims the section, commits the row on its branch (state `open`), claims the step, then `release --unpushed` the section.
* A clean merge of `origin/dev` with an unchanged diff reuses the recorded gate pass: after a lost race, fetch, merge and push in one go.
* Have a worker check with `ps` for busy processes it left before the gate.
