# Depth-camera orchestrator handoff, 2026-12-22b

From session_01JbXvZpDB4iQrghsxTJieLM (handed over at about 195K tokens).

## Standing orders

* 2026-12-20, the user: one worker. Approval to proceed with anything I recommend; ask the user only about spending money.
* 2026-12-20, the user: no overlap allow for 3.252.D; D waits until 3.335.C lands. G and J follow D.
* 2026-12-21, the user: "start executing the steps that can be done in the cloud". Order: K, then L, then H. Do not worry about the website.
* 2026-12-21, the user: no OAK-D Lite is in hand until the replacement Rover (late January). Every live-camera arm (F, B, I) waits for it.
* Rule 8: one session per section; every open step here is 3.252's, so steps run one at a time.

## Workers

* None running. 3.252.L is on dev at 7cf096aae; its worker session_01JbXvZsXMn9cERegJzFFCou is archived.
* Next: H (claude-opus-5-5, effort high, about 5 h): the veto passes a floor-band thing that keeps its range while the body drives, travel confirmed by lidar or pose. A change to `robot/safety.py`: simulator first, judged on ground truth, `/code-review` and the Thermos pass, and a second opinion before it lands. H2 needs a session with the ROS image (amendment 3's live stack), so split H2 to the desktop queue if the cloud worker cannot run it.
* M (desktop) waits for the desktop's answer on the saved November 29 frames. M runs L-wedge for M1; L-crop goes as a record only; M2 does not run (L-mirror failed L2 and L3). M writes the .npz loader.

## Questions open

None.

## Quota

2026-12-22 22:18 UTC: five_hour allowed, no overage, no seven_day entry (so at most half the standing count: one worker). No next-day wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-20 | session_01JbXvZphzfV2XRwTyzZK6AR, then session_01JbXvZrp9Ye1CJN6nMmxtx9 | session_01JbXvZqDRyJBsHM2oWZYhZS | 3.252.E | sonnet | 3 h | 12-20 | 12-22 18:03 | done, bar met (48 tests) | 5d437d8e4 | sent back once; archived |
| 2026-12-22 | session_01JbXvZrp9Ye1CJN6nMmxtx9, then session_01JbXvZpDB4iQrghsxTJieLM | session_01JbXvZpHWkbPf84AMrpsJGw | 3.252.K | sonnet | 2 h | 12-22 18:04 | 12-22 19:23 | done, K1 read on 2.33.0.0, K2 met | 3528a02d5 | archived |
| 2026-12-22 | session_01JbXvZpDB4iQrghsxTJieLM | session_01JbXvZsXMn9cERegJzFFCou | 3.252.L | claude-opus-5-5 | 4 h | 12-22 19:24 | 12-22 22:18 | done: L1 met, L2 FAILED, L3 FAILED by L-mirror | 7cf096aae | second opinion agreed; sent back once (four gaps); archived |

## Learned

* Workers must run `ready` as a tracked background task with a 2 h limit; the suite takes about 30 min.
* The pre-push hook refuses an orchestrator's edit to a section file while a worker holds a claim in it; send that line to the worker.
* The board's depthai version and the November 29 frames are still unanswered in `DESKTOP-QUEUE.md` (December 21 request).
* Closing a step with failed bars needs a second opinion; a Sonnet reviewer given the branch and the rules, not my view, found four real gaps on L.
* `tests/test_demo_recorder.py::test_shutdown_ends_the_open_episode` failed once under `ready` and passes alone on dev; watch for a repeat.
