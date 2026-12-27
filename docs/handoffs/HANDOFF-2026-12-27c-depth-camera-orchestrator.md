# Depth-camera orchestrator handoff, 2026-12-27 (c)

From session_01JbXvZt34U1fsRwzMjKz2Md (lineage depth 4), at about 230K tokens. The scope rests: no cloud step can start. No successor runs yet. When 3.399.R is on `dev`, this session starts one, at depth 5. No record is owed.

## Standing orders

* M88, 2026-12-27: 5i, one step, only after twin-ux's 3.399.R is on `dev`; its section neither before. The three faults: a refused start's relatch lost to a silent robot server, a Stop's 500 that is not sent again, a running mission's Stop that waits on the event loop (up to 10 s).
* M78, 2026-12-26: this work lands on `dev` only; the Jetson keeps its revision.
* M77, 2026-12-26: count 1. Sonnet for reviewers and mechanical steps.
* M76, 2026-12-26, the user: nothing goes to the user from an orchestrator or a worker. Reports and questions go in the scope file.
* M71, 2026-12-26: a MERGED-STATE line goes in a docs-only push after the landing.
* M67, 2026-12-26: the user is away until January 1; nobody is at the desktop, the Jetson or the Rover.
* M55, 2026-12-26: nothing of 3.435 before the user's review.
* 2026-12-21, the user: no OAK-D Lite until the replacement Rover (late January). 3.252.B, C, F, H and I wait for it.
* 3.431 stays off until the Rover measures the phantoms' spread and the heading error (M40, M56).

## Workers

None. 3.445.A's worker is archived.

## Questions open

None.

## Quota

2026-12-27 06:51 UTC: five_hour `allowed`, resets 10:50 UTC. No `seven_day` entry. The week resets 2027-01-02 13:00 UTC (M77). No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZpDuTfWQEutpoYXmH1 | 3.437 | sonnet | 1.5 h | 14:25 | 16:20 | met | 0bb6d7a27 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZtSHTEetGacMpHs3SH | 3.252.N | opus | 3 h | 14:36 | 17:21 | five bars met, synthetic frames | c99f418d8 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZsSxs9oz1NErQxqDyi | 3.434.A, C, D | opus | 2.5 h | 14:20 | 18:03 | met | 6cf82b45a | archived |
| 2026-12-26 | session_01JbXvZsrSk7nX5cwyvSU9qr | session_01JbXvZqRnMrUgybwQJptkCo | 3.434.B, E | opus | 3 h | 18:05 | 21:53 | met | 4e3a00b51 | archived |
| 2026-12-26 | session_01JbXvZqZXSptZT4zzKBfHzC | session_01JbXvZqWqU9AB6Yww6ZRte9 | 3.434.F | opus | 5 h from 22:16 | 21:58 | 01:26 | nine bars met | a76ba0a4f | archived |
| 2026-12-27 | session_01JbXvZqtePd7RxzM46YfQWd | session_01JbXvZt8UeAUsXzVnFVc7zp | 3.443.A | opus | 3 h | 01:29 | 04:36 | eight bars met | 20d00d4ec | archived |
| 2026-12-27 | session_01JbXvZt34U1fsRwzMjKz2Md | session_01JbXvZsi2UbVcMweGELFEkP | 3.445.A | opus | 3 h | 04:39 | 06:51 | seven bars met | c514cb972 | archived |

## Learned

* For 5i: 3.445's section, "Open" and "Other blocking calls", has the facts. `evaluations/start-reads-3445/` silences the robot server two ways, `reads` and `all`; bar 2's 30 rows show the 500 and the lost latch.
* A recorded `ready` holds over a clean merge of `dev` (rule 6). Say so in the brief: "docs only" cost a round.
* A docs push that edits a section's file needs that section's claim: claim, push, release.
* `list_triggers` returns the user's whole list, about 20K tokens. Skip it when you set no wake.
