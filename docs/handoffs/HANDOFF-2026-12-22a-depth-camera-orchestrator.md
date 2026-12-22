# Depth-camera orchestrator handoff, 2026-12-22a

From session_01JbXvZrp9Ye1CJN6nMmxtx9 (handed over at about 195K tokens).

## Standing orders

* 2026-12-20, the user: one worker. Approval to proceed with anything I recommend; ask the user only about spending money.
* 2026-12-20, the user: no overlap allow for 3.252.D; D waits until 3.335.C lands. G and J follow D.
* 2026-12-21, the user: "start executing the steps that can be done in the cloud". Order: K, then L, then H. Do not worry about the website.
* 2026-12-21, the user: no OAK-D Lite is in hand until the replacement Rover (late January). Every live-camera arm (F, B, I) waits for it.
* Rule 8: one session per section; every open step here is 3.252's, so steps run one at a time.

## Workers

* session_01JbXvZpHWkbPf84AMrpsJGw, 3.252.K, Sonnet, branch `plan/3.252-stereo-filter-flags`, started 2026-12-22 18:04 UTC, estimate 2 h. Not told "push to dev". K1 runs on the repo's pinned depthai (or the latest 2.x) and names the version, because the board's version is still unanswered in `DESKTOP-QUEUE.md`.
* Next: L (claude-opus-5-5, about 4 h): `replay_glare.py`, the crop, wedge and mirror rules on synthetic frames. L3 is a safety bar: a rule that hides a real lip in any frame fails. `/code-review` and the Thermos pass. Then H (claude-opus-5-5): the veto change; both reviews, ground truth, a second opinion before it lands. M (desktop) waits for L and the desktop's answer.

## Questions open

None.

## Quota

2026-12-22 18:03 UTC: five_hour allowed, no overage, no seven_day entry. No next-day wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-20 | session_01JbXvZphzfV2XRwTyzZK6AR, then session_01JbXvZrp9Ye1CJN6nMmxtx9 | session_01JbXvZqDRyJBsHM2oWZYhZS | 3.252.E | sonnet | 3 h | 12-20 | 12-22 18:03 | done, bar met (48 tests) | 5d437d8e4 | sent back once (frame matching); two `ready` runs died on resume or a 30 min limit; archived |
| 2026-12-22 | session_01JbXvZrp9Ye1CJN6nMmxtx9 | session_01JbXvZpHWkbPf84AMrpsJGw | 3.252.K | sonnet | 2 h | 12-22 18:04 | open | | | |

## Learned

* Workers must run `ready` as a tracked background task with a 2 h limit: a foreground command stops at 10 min and a background one at 30 min by default; the suite takes about 30 min.
* 3.403: both locks need a priority; workers set PICAR_LOCK_PRIORITY=normal.
* The 3.396 root-only test failure is fixed on dev at bd6cdc084 (3.404).
* E's frame matching assumes the real depthai streams share getSequenceNum; only a fake tests it. F checks it on the board.
* Cloud branch deletes for E are queued in `DESKTOP-QUEUE.md`, 2026-12-22.
