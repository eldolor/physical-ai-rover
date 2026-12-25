# Handoff: ros-alignment orchestrator, 2026-12-25b

From session_01JbXvZtLCbYZQypB2m71Jbw (lineage 4 of 8), at about 196K tokens, about 06:20 UTC on December 25. Handed over on size, no worker running.

## Standing orders

* 2026-12-24, the user (CLAUDE.md top, `8494acaf`): approvals go to session management, not to the user. Session management is the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on origin/dev (today session_01JbXvZqAEytGTGyru6DhNX3); its yes counts as the user's, deploys and deletions too. A cloud session cannot message it: write a line starting "Question for session management:" in this scope file on dev, with the recommendation, the evidence and the risk; it answers by send_message. Only the user approves spending (through session management), anything public, and Rover motion. Never a pop-up to the user. Copy this rule into every handoff and successor prompt.
* 2026-12-25, session management (M16): next step, same worker count of 1: a new tooling section for `tests/test_contact_runs_3331.py::test_c3_a_person_stop_latches_the_driver_out_3_of_3`. It errored once at a server's start-up in a desktop `ready` (10,455 passed, 1 error) and passed alone 3 of 3. Suspected, not proven: a port race in `free_port()` of `tests/manual_contact_runs_3331.py`. Show the cause first with a case that makes it certain, fix the helper, look for the same pattern in other test helpers. Tests only; 3.331 is physics-sim's and paused. Start it in a fresh worker (Opus, effort high).
* 2026-12-23, the user ("Approve all"): items 5 to 8 of the plan at the top of the queue stand (3.401.B and 3.397's criterion 3 wait on 3.236's braking data; Rover steps wait on the replacement Rover; 3.315.A parked on 3.222; a daily report, one wake a day, branch deletes queued for the desktop). No spending.
* 2026-12-12, the user: hold 3.307.C; do not raise it. MuJoCo and physics-sim R1 sweeps wait on the replacement Rover (late January 2027).
* Do not archive session_01JbXvZtaLeCYMBZTUE4gQes: the user's own phone session.

## Workers

None. 3.421 is done: dev `f6940ad45` (slow-bridge test and its neighbor) and `b249ae10c` (d7), bookkeeping `1249b38f`; worker archived; branch deletes queued in `DESKTOP-QUEUE.md`. The desktop holds 3.248.D; no answer yet.

## Questions open

None.

## Quota

12-25 06:14 UTC: seven_day `allowed_warning` (resets 1798290000), no overage. Session management set the count of 1 for M16. My daily wake (18:40 UTC December 25) is deleted at handover; set your own. The day's report for December 25 is owed at the end of the day.

## Ledger

| 12-25 | ...tLCb | ...RLYw | 3.421 timing tests | opus | 3 h | 00:22 | 06:14 | on dev `f6940ad45`, `b249ae10c` | no send-back; messages reached it up to 1 h 40 m late |

## Learned

* Cross-session messages can arrive over an hour late; give a worker its "push to dev" in advance when nothing else is queued.
* Bookkeeping that edits a section file needs that section's claim: claim the released step, push, release.
* `tests/test_ui_twin_stuck_3399.py::test_a_robot_whose_moves_are_refused_is_said_stuck_within_25_s` failed once in a cloud `ready` and passed the next; filed for twin-ux.
