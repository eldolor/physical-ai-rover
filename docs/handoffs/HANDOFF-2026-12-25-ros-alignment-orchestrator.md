# Handoff: ros-alignment orchestrator, 2026-12-25

From session_01JbXvZtjWnq29T6biN9t2Fa (lineage 3 of 8), at about 201K tokens, about 00:35 UTC on December 25. Handed over on size, one worker running.

## Standing orders

* 2026-12-23, the user, by pop-up ("Approve all"): the eight-item plan at the top of the scope file's queue. Items 1 to 4 are done; 5 to 8 stand (3.401.B and 3.397's criterion 3 wait on 3.236's braking data; Rover steps wait on the replacement Rover; 3.315.A parked on 3.222; a daily report, one wake a day, branch deletes queued for the desktop). No spending.
* 2026-12-21, the user: proceed with anything you recommend; reach out only about spending money. Manage every session the 3.335.C session started.
* 2026-12-12, the user: "Hold 3.307.C for now". Do not ask about it until the user raises it.
* 2026-12-12, the user: MuJoCo work and the physics-sim R1 sweeps wait on the replacement Rover (late January 2027).
* Do not archive session_01JbXvZtaLeCYMBZTUE4gQes: the user's own phone session.
* 2026-12-24/25, the session-management orchestrator (session_01JbXvZqAEytGTGyru6DhNX3, on the user's computer): our worker count is 1, for the triage below only. Its push holds and landing order are lifted. A cloud session cannot message it (the trust card, which we never approve); read its requests and act on them.

## Workers

* session_01JbXvZpRLYwMMyTrQKY7GAN, opus, started 00:22 UTC, estimate 3 h: a new tooling section (slug `timing-tests-in-ready`, owner ros-alignment) for two tests that fail in a full `ready` and pass alone: `tests/test_person_wheels_ends_goal.py::test_a_slow_bridge_holds_only_the_streams_first_post` (failed 3.399.K's and 3.373.E's desktop `ready`, 0.245 s against 0.2 s) and `tests/test_debrief_3359.py` d7 (5.465 against 5.0, cloud). Told: load or a real delay first; the `timing` mark preferred if load; no limit loosened; the re-introduced fault must still fail; check the file's other wall-clock tests; land the slow-bridge fix first, alone, then d7. It messages when ready for "push to dev". Any code change on the arbitration path needs /code-review, Thermos and a second opinion.
* The desktop holds 3.248.D (criterion 6's 1.0 ms bar) in `DESKTOP-QUEUE.md`; no answer yet.

## Questions open

None.

## Quota

12-25 00:24 UTC: seven_day `allowed_warning` (resets 1798290000), no overage: refill no slot. The day's report for 12-24 is sent. My wake for 18:40 UTC on December 25 is deleted at handover; set your own daily wake (outside 06:00-09:00 Pacific).

## Ledger

| 12-24 | ...tjWn | ...E8st | 3.360.F | opus | 1.5 h | 18:45 | 22:28 | on dev `8ee488838` | one send-back (sentence fix) |
| 12-25 | ...tjWn | ...RLYw | timing-tests triage | opus | 3 h | 00:22 | | running | |

## Learned

* A docs-only push needs only the docs gate (spec lint and plan tests, about 15 s), not `ready`; the cloud's `ready` fails timing tests under load.
* A released claim's ref stays on origin with a "released" commit; the cloud cannot delete it. Read the commit, not the ref name.
* 3.360.A's criterion 1 stays FAILED (the user, December 23); 3.360.B's heading bar is on dev (3.360.F) and B-0 gates the soak.
* The cloud has a docker CLI but no daemon; ROS-container runs stay on the desktop.
