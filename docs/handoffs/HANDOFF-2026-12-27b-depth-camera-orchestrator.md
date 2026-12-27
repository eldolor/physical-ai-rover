# Depth-camera orchestrator handoff, 2026-12-27 (b)

From session_01JbXvZqtePd7RxzM46YfQWd (lineage depth 3), at about 217K tokens. The successor lands at depth 4. No record is owed.

## Standing orders

* M86, 2026-12-27: 5h next, before twin-ux's 3.399.R: a new section (safety). A mission start's `read_dock()`, `set_nogo()` and `runner.start()` never ask the robot server on the event loop. Red on dev's code first, in each of the three cases; the bars, with a second opinion, to session management before any counted run. M86 lists what they hold. `/code-review` and Thermos.
* M81, M86: tell session management when 5h is on dev; 3.399.R waits for it.
* M78, 2026-12-26: this work lands on `dev` only; the Jetson keeps its revision.
* M77, 2026-12-26: count 1. Sonnet for reviewers and mechanical steps.
* M76, 2026-12-26, the user: nothing goes to the user from an orchestrator or a worker. Reports and questions go in the scope file.
* M71, 2026-12-26: a MERGED-STATE line goes in a docs-only push after the landing.
* M67, 2026-12-26: the user is away until January 1; nobody is at the desktop, the Jetson or the Rover.
* M55, 2026-12-26: nothing of 3.435 before the user's review.
* 2026-12-21, the user: no OAK-D Lite until the replacement Rover (late January). 3.252.B, C, F, H and I wait for it.
* 3.431 stays off until the Rover measures the phantoms' spread and the heading error (M40, M56).

## Workers

None. 3.443.A's worker is archived. Start 5h in a fresh session.

## Questions open

None.

## Quota

2026-12-27 04:36 UTC: five_hour `allowed`, resets 05:40 UTC. No `seven_day` entry. The week resets 2027-01-02 13:00 UTC (M77). No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZpDuTfWQEutpoYXmH1 | 3.437 | sonnet | 1.5 h | 14:25 | 16:20 | met | 0bb6d7a27 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZtSHTEetGacMpHs3SH | 3.252.N | opus | 3 h | 14:36 | 17:21 | five bars met, synthetic frames | c99f418d8 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZsSxs9oz1NErQxqDyi | 3.434.A, C, D | opus | 2.5 h | 14:20 | 18:03 | met | 6cf82b45a | archived |
| 2026-12-26 | session_01JbXvZsrSk7nX5cwyvSU9qr | session_01JbXvZqRnMrUgybwQJptkCo | 3.434.B, E | opus | 3 h | 18:05 | 21:53 | met | 4e3a00b51 | archived |
| 2026-12-26 | session_01JbXvZqZXSptZT4zzKBfHzC | session_01JbXvZqWqU9AB6Yww6ZRte9 | 3.434.F | opus | 5 h from 22:16 | 21:58 | 01:26 | nine bars met | a76ba0a4f | archived |
| 2026-12-27 | session_01JbXvZqtePd7RxzM46YfQWd | session_01JbXvZt8UeAUsXzVnFVc7zp | 3.443.A | opus | 3 h | 01:29 | 04:36 | eight bars met | 20d00d4ec | archived |

## Learned

* For 5h: 3.443's section, "Open", lists the three blocking reads with their lines at `32e40d24d`. Its harness (`evaluations/mission-start-gap-3443/`) holds a start at a chosen await, scores with `bars.py` and times dev against branch; reuse it.
* A fresh brain's scheduler reads the pose too, so a hold at the pose must pick the start's own read.
* A cloud `ready` takes about 70 min. One was cut by a 30 min tool limit, one by a container restart while the worker sat idle. Tell the worker to run it in the background with a long limit and wait on its process in the foreground, turn open; that run finished.
* I gave "push to dev" on condition that `ready` passes, after checking the branch while it ran. It saved a round.
