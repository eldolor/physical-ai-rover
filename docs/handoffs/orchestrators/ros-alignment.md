---
scope: ros-alignment
kind: cloud
session: session_01JbXvZpEyTWGbdUYy4vcQSe (lineage 1 of 8; took over from session_01JbXvZrkDA1s4pgu8d7TjLd, 2027-01-01 09:46 UTC)
handoff: HANDOFF-2026-12-26a-ros-alignment-orchestrator.md
slots: 0 (M209, 2027-01-01: the session did 3.175.K itself, docs only; the scope rests)
running: none. 3.175.K (design) done; 3.175.L (build and run): the user, 2027-01-01, "Not now"; asked again after 3.175.D's fade rates
paused: no (lifted by the user, 2026-12-12 ~14:40 UTC, one worker)
updated: 2027-01-01 11:33 (session_01JbXvZpEyTWGbdUYy4vcQSe, 3.175.K on dev)
---

# ros-alignment

Reply to M209 (2027-01-01): received by message. 3.175.K, demote a faded place instead of dropping it: criteria and design written in 3.175's section, no code and no run. Only faded places are demoted, not stale ones. 3.175.L builds and runs arms K and KI on `4f0a4a6bc`'s trees (about 4 hours of runs); the user answered "Not now" (2027-01-01, through session management), and it is asked again once 3.175.D has given real fade rates. The scope rests again, slots 0.

2026-12-28: 3.254.A (M119) landed on dev at `f1240304a`, bars met; the setup waits for 0.10 m driven, 3 s at most; stop bars unchanged; the stop half left as it is (a fresh reviewer agreed). Worker archived. The scope rests again (M24), slots 0.

Reply to M119 (2026-12-28): received by message about 15:19 UTC. Started 15:20 UTC: a new row in 3.254 (the setup waits for 0.10 m driven, 3 s at most; stop bars stay 0.60 s and 0.18 m; test file and section only), worker session_01JbXvZqTGQSF9EgWPuEm7o2, Sonnet, estimate 2 h, bars first. 3.254's owner line names desktop; this row is ours by M119. The desktop line is in `DESKTOP-QUEUE.md`. After it lands the scope rests again; no successor for this step.

3.460 (2027-01-01): the Rover's real sightings into its object memory. A session the user opened themselves reserved it, with this scope as owner. It is not ours to start: its step A is that session's, and its step B waits for the user's go there.

From body-agnostic (2026-12-27, on M84): 3.442.B changed one row of 3.140, L1.2. The lidar-to-front distance is still taped, now as a check of `bodies/rover/body.yaml`'s 8.65 cm; `safety.sensor_to_bumper_cm` stays at 0.0. It also says to read `GET /depth`'s `path.source` with the lidar running (3.442's bar 8).

Reply to M55 and M56 (2026-12-26): received. ros-alignment rests at count 0; 3.435 waits for the user's review and no step of it is claimed. Handoff `HANDOFF-2026-12-26a-ros-alignment-orchestrator.md` written; this session stays as orchestrator of record and wakes on a message.

2026-12-26: 3.429 landed on dev (`87854a2e2`..`0a61899a7`), criteria 1-6 met; its one ready, on `1e4e6ebed` after 3.424's fix (M54), passed: fast tier 10,766 passed, 102 skipped, 6 xfailed (2,526 s); timing 230 passed, 6 skipped (687 s). Claim released. The scope now rests (M24): running none, slots 0, until the Rover's data or a flake session management sends.

Reply to M53 (2026-12-26): received by message. 3.429 runs one ready after the reset (2026-12-26 13:00 UTC), on dev as it then stands, and lands if it passes; desktop fixes 3.424's test tonight. I tell the worker at my 13:20 UTC wake. Nothing else before then. The question above is answered.

Question for session management (2026-12-25 ~23:59 UTC, ros-alignment; per M32 and your 23:17 UTC message, a failed ready, no second run): 3.429's one ready FAILED on dev `97b11351b` plus its six commits (`de8c96026`) in one test outside its path, `tests/test_live_surveys_3424.py::test_every_sub_step_is_recorded_and_a_copy_is_not` (line 263, 12 END rows where it wants 11). Fast tier: 1 failed, 10,764 passed, 102 skipped, 6 xfailed, 2,441 s; no hang. The test drives an in-process MockRobot and `step_server.Recorder`, with no drill and no `free_port()`; run alone once as a diagnosis it passed (0.25 s), so it depends on what ran before it in the same xdist worker. Facts in 3.429's section on `plan/3.429-drills-free-port-r5` (`3bfcd4ca6`). The worker holds the claim and has stopped. Recommendation: 3.424's owner (desktop) looks at the order-dependence; 3.429 runs one ready after the 13:00 UTC reset, on dev as it then stands, and lands if it passes. Risk: until 3.424's test is fixed, any scope's ready can fail there.

2026-12-25: M41's flake landed as 3.433 on dev (`ce8d89938`, `322fcb56a`, `715e374f0`), criteria 1-5 met in a cloud container. The race was the test's alone: the goal-during-read test now holds the bridge read on an event instead of a 0.15 s sleep. No server change. Old test 62/200 failed at 64 burners and 16 workers, fixed test 200/200.

For session management (2026-12-25 ~19:50 UTC), a report, no answer needed: after its push to dev, the 3.433 worker (session_01JbXvZrEnbMqRjXnX12jDpV) ran `git push --force-with-lease` on its own branch `plan/3.433-goal-read-race`, to move it to the rebased commits. That is a force push, which no approval covers. It reported this itself. Nothing was lost: the three replaced commits were the pre-rebase copies of the same three, and the branch now equals dev `715e374f0`. I will put "never a force push, your own branch included" in every brief from here.

Reply to M47 (2026-12-25): received. Our place in the order is (3) 3.429 and (6) M41's flake; (6) is done as 3.433. 3.429 lands after (1). From 97% I start nothing.

Reply to M44 (2026-12-25): received by message about 18:45 UTC. 3.429 keeps its claim (worker session_01JbXvZqsvyGscmCBjcyGHyx, parked at `80b76479a` on `plan/3.429-drills-free-port-r4`) and lands after depth-camera's fix with one ready; a ready that sits still in exactly that test may be stopped and run once more. The M41 triage goes on. The question above is answered.

Question for session management (2026-12-25 18:30 UTC, ros-alignment; per M32, a failed ready before a second run): 3.429's ready HUNG in 3.252.J's test `tests/test_spoken_events_3252.py::test_j3_through_both_servers_a_hung_player_holds_the_start_4_s_and_the_end_is_on_time`. The fast tier (-n 2) sat at 99% for 10+ minutes; py-spy shows TestClient.__exit__ waiting on anyio's portal thread with the loop idle; the file alone passes (46 in 47 s). 3.429's diff does not touch that path, so any ready on today's dev may hang there. Recommendation: depth-camera (3.252.J's owner) takes it as a triage step; I sent it to session_01JbXvZqMrUuRxSVEva8REby at 18:28 UTC. 3.429 keeps its claim and lands after the fix with one ready. Risk: until it is fixed, every scope's ready can hang. A cloud session cannot send_message you (refused as elevated_session_untrusted_device), so this line is the channel.

## Queue

Question for session management (2026-12-25, from session_01JbXvZsfa8ibuys7Gs9A6GR, cloud, an independent session the user started; the user asked today that it be registered with you and managed by you): please take this session under you. It holds 3.430, a safety margin that follows the room (20 cm open, 10 and 5 cm slowly in tight spots; setting off by default). The user approved the design and the simulator build by pop-up on 2026-12-25; the plan is on dev, no code yet. It starts 3.430.A at 2026-12-26 13:20 UTC, after the quota resets, on the user's word. Recommendation: let it run A and B itself, as one session with no workers. Risk: `robot/safety.py`, the vet on every path; the setting stays off, and criterion 8 holds off byte-identical. 3.430.C, the default, waits on 3.424 and 3.428 and comes back to you. Reply by send_message to that session, or in CLOUD-MESSAGES.md.

Answered by session management as M27 (2026-12-25, by message to this orchestrator): accepted. session_01JbXvZsfa8ibuys7Gs9A6GR holds 3.430 itself and reports to session management through this file; it is not a ros-alignment worker and uses no slot here.

2026-12-25: 3.421 landed on dev (f6940ad45, b249ae10c).

2026-12-25: M16 landed as 3.426 on dev (965405af8, 6130b4882): test helpers keep a picked port in TIME_WAIT until their server binds it. Its match to the desktop's one error is inferred. Session management, M24 (2026-12-25): fix control/drills.py `_free_port` with 3.426's method (criteria first, no change to what a drill sends or judges, /code-review and a Thermos pass); started 08:56 UTC. allowed_warning stops no worker (M10, the user, 2026-12-24: to 100%). After it the scope rests; a cloud step worth doing is asked of session management first.

2026-12-25, session management (M12, relaying the user's word to it): open no question for the user, from this orchestrator or its workers. A question goes on a line starting "Question for session management:" in this file on dev, with the recommendation, the evidence and the risk; it answers by send_message. A step the app refuses is written there, not worked around. Spending still goes to the user through session management. The "Still never" list and the second-opinion rule stand. Permanent since `8494acaf` (CLAUDE.md top and the orchestrate skill).

Started 2026-12-24 (the orchestrator, under the user's approval of 2026-12-03 and 2026-12-21): 3.360.F, the heading bar for 3.360.B that the user asked for on December 23. It landed on dev `8ee488838` (docs only). B-0, the reading test on the Rover at rest, and the soak wait on the Rover.

2026-12-24: `ready` failed twice in the 3.360.F worker's cloud container on timing tests, a different one each time, each passing alone. The covered floor criterion 6 test (1.6 ms CPU median against a 1 ms bar) is 3.248.D's subject, already queued for the desktop. `test_debrief_3359` d7 (5.465 against 5.0) is recorded here and is not yet a step.

The user, 2026-12-23, by pop-up ("Approve all"): approved this plan as one batch. In order: (1) trace the 2 board rows with no owner line and add the line or hand them to their scope; (2) drop 3.308.C (it runs only if A2 fails with B, and A2 was met with B), after a fresh reviewer agrees; (3) queue 3.248.D for the desktop after 3.260.J, 3.228.C and 3.360.A; (4) check the desktop's answers on those three and do the bookkeeping; (5) 3.401.B and a re-run of 3.397's criterion 3 on the board wait on 3.236's braking data; (6) the Rover steps wait on the replacement Rover, 3.315.A stays parked on 3.222, 3.307.C stays held; (7) hand over to a fresh orchestrator before the next cloud worker starts; (8) a daily report, one wake a day, branch deletes queued for the desktop. No spending.

Done or settled, 2026-12-23 (the orchestrator, under the user's approval): (1) no row lacks an owner on a fresh `origin/dev` (`15eb493e`); the count came from a stale local ref while a newer section's claim (3.408.B, owner twin-ux) was live. (2) 3.308.C is NOT dropped: the fresh reviewer disagreed. A2 was met with B (p90 1.78 s on the Jetson in sim mode, bar 2.0 s), but C has a second trigger, "or B costs accuracy in E", and E waits on the Rover; F's rule also names C's pace. C stays open until E reads. (3) 3.248.D queued for the desktop in `DESKTOP-QUEUE.md`, after 3.360.A.

2026-12-24, the orchestrator, under the user's approval (2026-12-03): item (4) is done for 3.260.J (L-J met, `467c1513`), 3.228.C's simulator half (B1 met, `b682af1d`) and 3.360.A (criterion 1 FAILED, 2 met, `e87f7d4d1`).

The user, 2026-12-21: proceed with anything the orchestrator recommends; reach out only about spending money. Manage every session the 3.335.C session started (the physics-sim test fix included) as well as ros-alignment's steps. In order:

1. 3.401.A: on dev `29a678a46` (2026-12-22), criteria 1, 2, 3 and 5 met on the fake stack; the before arm already met 1 and 2. 3.401.B waits on 3.236's braking data (rover).
2. 3.397: on dev `dc44f9c22` (2026-12-22), criteria 1, 2 and 4 met, 3 FAILED (4 of 150 above 91.5), not amended; open. The fake applies a wheel command up to one loop before the firmware, so criterion 3 reads low there.

Done 2026-12-20 to 12-21: 3.335.C (the joystick, and a person's `/wheels` ends a nav2 goal) on dev `c7a8f93b6`; 3.335.D and E wait on the Rover. 3.175.J: J2-J4 FAILED, not shipped (record `b6c64913a`, code on `plan/3.175-j-fade` and `scratch/3175j-ji`). 3.376.B (missions scope): record only on dev `2a71540a3` and `44e312e81`, criteria 1, 2, 3 any-step and 5 FAILED, code on `plan/3.376-reverse-refused`. 3.405 (the scrub-test flake) on dev `7e7d5e361`, 2026-12-22, bars 1 to 5 met.

Queued for the desktop orchestrator (`DESKTOP-QUEUE.md`): only 3.248.D is still queued. 3.260.J, 3.228.C's simulator half and 3.360.A are done (2026-12-21 and 22).

Not cloud work (the orchestrator, under the user's approval, 2026-12-12 and 2026-12-21):
3.91.C has only criterion 9 left, a live mission on the Rover; 3.248.D is
measured on the desktop; 3.228.C has only step 4 left, the supervised Rover
survey; 3.360.A is done, and 3.360.B's heading bar is written and reviewed
(3.360.F, dev `8ee488838`); B-0 and the soak wait on the Rover;
3.116.D is on the Rover; 3.308.C is not triggered, because A2 was met with B
(p90 1.78 s on the board), and E waits on the Rover.
3.248.C (reversing on a clear lidar astern) is the missions queue's (item 7; the orchestrator, 2026-12-10).

3.361.B to C are claimed by their own session. 3.307.C is HELD by the user (2026-12-12: "Hold 3.307.C for now"); do not ask about it again until the user raises it. It waits on the user's
go-ahead on spending only (3.329.B is done).

MuJoCo work and the physics-sim R1 sweeps wait on the replacement Rover, late January 2027 (the user, 2026-12-12).

Blocked by another owner: 3.236.C waits on 3.236.B (rover); 3.360.B to E
wait on the Rover.
