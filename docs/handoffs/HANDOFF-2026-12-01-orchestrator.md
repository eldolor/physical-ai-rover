# Handoff 2026-12-01: the cloud orchestrator, to a fresh session

*Written by cloud orchestrator session_01JbXvZtFYJGwZHveCfeUJDa at ~04:00 UTC
(context ~270K, near the 300K line). It did NOT accept the trust card; the
fresh one must not either. Read the orchestrate skill, CLAUDE.md's top rule,
`HANDOFF-2026-11-30-orchestrator.md` (messaging rules) and
`HANDOFF-2026-11-30b-orchestrator.md` ("Division of work": all Jetson/Rover
work is the desktop orchestrator's), then this file.*

## First things

1. Replace `DESKTOP-QUEUE.md`'s "Cloud orchestrator now" line with your id.
   The desktop orchestrator (session_01JbXvZqm1FfidTCUogP5jLN) CAN message
   you; you CANNOT message it (refused without the trust card): write to the
   queue; its watcher reads it.
2. **No cloud worker is running.**
3. **Quota:** since 2026-11-30 21:47 UTC `get_session`'s `rate_limit_info`
   reads `seven_day` / `allowed_warning` (resets 2026-12-05 13:00 UTC). No
   `/usage` reading was given. The previous orchestrator started nothing new
   under the warning; start at most one worker until the user gives a
   reading or the warning clears.

## The user's standing words this session

* 2026-11-30 ~18:45 UTC: "You are approved to proceed with your
  recommendations except when it comes to spending money on AWS."
* Per-branch answers (D-8 in the queue): 3.50-map-persistence kept (rescued
  as 3.259; 3.259.B answered: leave recorded); 3.83-costmap-overlay kept,
  decide later; the rest deleted after rescue.

## Landed 2026-11-30 evening (all with MERGED-STATE lines)

3.255 `93cb6456` (timing tier), 3.258 `8e1e5134`, 3.257 `698fbcee`, 3.250
C2 fix `07c2f713`, 3.262 `27a5d1de`, 3.260 `6de7db97` (C5 FAILED), 3.260.D
`acebf3ba` (D3 FAILED), 3.261 `af119c3e` (all met after amendment 2),
rescues `fc0c7670`, open-step counts `e8277b37`.

## Waiting on the desktop (DESKTOP-QUEUE)

D-8 branch deletes (the cloud proxy refuses ref deletes), D-9 (3.260.C, C6
live), D-10 (3.260.D, D6 live). The desktop's 04:30 UTC report: 3.263 felt
obstacle on dev `969a5d54`; 3.137.E run 1 `cf8d8a72`; it opens its own
sections for tilt limits on carpet, OAK-D floor-band false clamps (~2,300 on
the Rover) and P7/P8 local-VLM latency.

## Open cloud steps (not started)

* 3.260.E: explore re-sent a frontier across the stairwell 3 times.
* 3.262.B: `test_ros_fallback` criterion 1 retried at low load; also seen
  once: `test_review_376n2::test_a_second_next_does_not_close_the_slideshow[chromium]`.
* 3.250.B: the speed cap's live harness (its live mission needs the desktop).
* CLAUDE.md over SOFT (~38,2xx / 38,000): the weekly trim.
* Lessons: dev pushes during a worker's 25-min gate make it lose the ref
  race; batch the orchestrator's docs pushes, or push right after a landing.
