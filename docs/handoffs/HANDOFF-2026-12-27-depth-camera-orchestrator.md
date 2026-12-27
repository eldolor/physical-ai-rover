# Depth-camera orchestrator handoff, 2026-12-27

From session_01JbXvZqZXSptZT4zzKBfHzC (lineage depth 2), at about 215K tokens. The successor lands at depth 3. No record is owed.

## Standing orders

* M81, 2026-12-26: 5g next, a new section (safety), brain only: the gap in the mission start in `control/brain_server.py`. A test red on dev's code first, through the real route; then the bars, with a second opinion, to session management before any counted run. M81 lists what they hold. `/code-review` and Thermos.
* M81: tell session management when 5g is on dev; twin-ux's 3.399.R waits for it.
* M78, 2026-12-26: this work lands on `dev` only; the Jetson keeps its revision.
* M77, 2026-12-26: count 1. Sonnet for reviewers and mechanical steps.
* M76, 2026-12-26, the user: nothing goes to the user from an orchestrator or a worker. Reports and questions go in the scope file.
* M71, 2026-12-26: a MERGED-STATE line goes in a docs-only push after the landing.
* M67, 2026-12-26: the user is away until January 1; nobody is at the desktop, the Jetson or the Rover.
* M55, 2026-12-26: nothing of 3.435 before the user's review.
* 2026-12-21, the user: no OAK-D Lite until the replacement Rover (late January). 3.252.B, C, F, H and I wait for it.
* 3.431 stays off until the Rover measures the phantoms' spread and the heading error (M40, M56).

## Workers

None. 3.434.F's worker is archived. Start 5g in a fresh session.

## Questions open

None.

## Quota

2026-12-27 01:28 UTC: `get_session` shows no `rate_limit_info`; at 23:48 UTC five_hour was `allowed`. No `seven_day` entry. The week resets 2027-01-02 13:00 UTC (M77). No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZpDuTfWQEutpoYXmH1 | 3.437 | sonnet | 1.5 h | 14:25 | 16:20 | met | 0bb6d7a27 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZtSHTEetGacMpHs3SH | 3.252.N | opus | 3 h | 14:36 | 17:21 | five bars met, synthetic frames | c99f418d8 | archived |
| 2026-12-26 | session_01JbXvZruXWDcGCgRGmsESrb | session_01JbXvZsSxs9oz1NErQxqDyi | 3.434.A, C, D | opus | 2.5 h | 14:20 | 18:03 | met | 6cf82b45a | archived |
| 2026-12-26 | session_01JbXvZsrSk7nX5cwyvSU9qr | session_01JbXvZqRnMrUgybwQJptkCo | 3.434.B, E | opus | 3 h | 18:05 | 21:53 | met | 4e3a00b51 | archived |
| 2026-12-26 | session_01JbXvZqZXSptZT4zzKBfHzC | session_01JbXvZqWqU9AB6Yww6ZRte9 | 3.434.F | opus | 5 h from 22:16 | 21:58 | 01:26 | nine bars met | a76ba0a4f | archived |

## Learned

* For 5g: `building` is cleared, then `runner` is set, with awaits between; F's `refuse_the_built()` already guards a shutdown there. 3.434's "Open" names the instant before `nogo_starting += 1`. `tests/test_restart_mid_mission_3434.py` holds a start at the pose and at the record's opening; reuse that.
* Have the second reviewer take each new product line out and run the tests: that found F's core wiring untested.
* Put a new step's row on the worker's branch: it claims the section, commits the row (state `open`), claims the step, then `release --unpushed` the section.
* A clean merge of `origin/dev` with an unchanged diff reuses the recorded gate pass: fetch, merge and push in one go.
