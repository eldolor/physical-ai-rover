# Depth-camera orchestrator handoff, 2026-12-23

From session_01JbXvZpJdyFDHHkoDsbho3B (lineage 3 of 8), idle with nothing claimable in the cloud.

## Standing orders

* 2026-12-20, the user: one worker. Approval to proceed with anything I recommend; ask the user only about spending money.
* 2026-12-20, the user: no overlap allow for 3.252.D. D waits until 3.335.C lands (it also conflicts with 3.373.F on `sim/mock_robot.py`). G and J follow D.
* 2026-12-21, the user: no OAK-D Lite is in hand until the replacement Rover (late January). Every live-camera arm (B, F, I) waits for it.
* 2026-12-23, the orchestrator under the user's approval: the band hold (3.252.H) stays off by default. Turning it on, for a run or by default, or any Rover motion with it, needs its own approval after the rule changes in H's "What H would need" and an H2 re-run. H2's live half is not queued: H2 already failed in process.

## Workers

None. 3.252.H is on dev at ad8cb94e3 (bookkeeping 0ab8c59a5); its worker session_01JbXvZqPsmQCbNLfVXnaUNE is archived. Slots 0 until a step is claimable.

Next, when each frees: 3.252.M once the desktop answers the December 21 request on the November 29 frames and the board's depthai; 3.252.D once 3.335.C and 3.373.F release `robot/server.py` and `sim/mock_robot.py`.

## Questions open

None.

## Quota

2026-12-23 18:17 UTC: five_hour allowed, no overage, no seven_day entry (half the standing count at most: one worker). Next-day wake: 2026-12-24 10:23 Pacific, in this session.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-20 | session_01JbXvZphzfV2XRwTyzZK6AR, then session_01JbXvZrp9Ye1CJN6nMmxtx9 | session_01JbXvZqDRyJBsHM2oWZYhZS | 3.252.E | sonnet | 3 h | 12-20 | 12-22 18:03 | done, bar met | 5d437d8e4 | archived |
| 2026-12-22 | session_01JbXvZrp9Ye1CJN6nMmxtx9, then session_01JbXvZpDB4iQrghsxTJieLM | session_01JbXvZpHWkbPf84AMrpsJGw | 3.252.K | sonnet | 2 h | 12-22 18:04 | 12-22 19:23 | done | 3528a02d5 | archived |
| 2026-12-22 | session_01JbXvZpDB4iQrghsxTJieLM | session_01JbXvZsXMn9cERegJzFFCou | 3.252.L | claude-opus-5-5 | 4 h | 12-22 19:24 | 12-22 22:18 | L1 met, L2 and L3 FAILED | 7cf096aae | archived |
| 2026-12-22 | session_01JbXvZpJdyFDHHkoDsbho3B | session_01JbXvZqPsmQCbNLfVXnaUNE | 3.252.H, 3.408.A | claude-opus-5-5 | 5 h | 12-22 22:23 | 12-23 20:57 | H1 split, H2 FAILED, H3-H5 met; 3.408.A triage | ad8cb94e3, dfccebc17 | second opinion agreed with three record conditions; waited about 16 h on 3.408.B (twin-ux, 9bb73e3b0); archived |

## Learned

* Messages to a worker can sit about 3 h in its queue; repeat nothing, and expect answers out of order.
* A UI test that fails on clean dev may depend on the container's fonts: 3.408 found Inter in some containers. Find the cause; never change fonts to pass.
* The bookkeeping subagent's edit to a section file needs a claim in it: claim the step from the subagent's worktree, push, release.
* "Parked" is no state word for the board; a `rover` in the Waits column makes it read `waits`.
