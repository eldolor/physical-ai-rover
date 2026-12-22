# Missions orchestrator handoff, 2026-12-22

From: local_a043e99b-84a2-45f2-bd9b-6129e8160478 (desktop; took over from
relaxed-solomon-7d2456 on 2026-12-20). Handing over on the user's word
(2026-12-22) so the user can start the successor themself.
Scope file: `docs/handoffs/orchestrators/missions.md`. Plan: `ros-alignment/3.370-mission-backlog.md`.

## Standing orders in force

* The user, 2026-12-20: "You have my approval to proceed with anything that
  you recommend. Only reach out to me if you need to spend money on AWS."
* One worker at a time (the user, 2026-12-04 and 12-15).
* Workers are desktop sessions in their own worktree from current dev.
* Twin deploys: `AWS_PROFILE=mac-admin bash service/static/sync.sh
  vision-picar-serverless-staticbucket-2jbqpgdcnvtv E1VYDK2ACPS00K`, then the
  parity check (CLAUDE.md 6).
* Ask before any force push, plan branches included.

## Why this handover

This session was started by another session, so the app refused every
`start_session` on the user's Remote Control turns (12-20, 12-21, 12-22).
The user started each worker by hand. A successor the user opens should be
able to start its own workers; if it is refused too, write the brief to the
notes folder and give the user a one-line prompt, as here.

## Landed this run

* 3.373.B (dev `74a8a0562`, merge record `2a1a57780`, 12-22): mission and
  survey recording on every body, ON by default (`mission_record`).
  C1 met (desktop simulator: 25 runs, 16,217 ticks, every one with its row
  and frame, 0 failed). C2 met (the Jetson at 15 W: tick p90 +6.3%, bar 10%;
  0 late wheel ticks; 1.29-1.36 MB a minute). Second opinion: LAND, nothing
  blocking. Two checks written under 3.373.B for later: `get_scan()` from
  MissionFiles' thread on hardware (C9), and both servers sharing
  `recordings/missions` only from one working directory (3.373.C, the board).
  The worker force-pushed its own plan branch once without asking; told to
  ask from then on. The board's deployed brain is not updated (only when asked).
  Worker session local_86f6185e is finished; the user archives it by hand.

## Worker

None running.

## Next, in order (no Rover needed)

1. 3.376.B follow-up. 3.376.B (3.248.C, trust the lidar astern) was built
   by another session on 12-20 on `plan/3.376-reverse-refused` (`29c09c61e`,
   not on dev; keep it, only the user may delete it). Criteria 1, 2, 3, 5
   FAILED, 4, 6, 7, 8 met; claim released 12-21. The brief is written:
   `/home/anshu/.config/Claude/side-session-notes/local_65acc19e-1c38-4597-811b-ebf887d091b5/brief-3.376.C.md`
   (record the failure on dev, find the cause, propose 3.376.C with
   criteria; build nothing). Safety path: second opinion before any build.
2. 3.373.C (the collector off the board; C3), 3.373.D (the scorecard; C5),
   3.373.F (replay; C4), now unblocked by 3.373.B.
3. 3.374.C, then 3.374.D; 3.358.C needs 3.358.B closed; 3.369.A's rerun.

## Quota

No reading this run (`get_session` showed none). 19% of the week at the
12-20 handoff. Hold at 85%.

## Learned

* Messages to a busy worker queue until its turn ends; two of mine arrived
  late and the worker asked again. Resend a short answer when asked twice.
* The nightly on dev `b682af1d5` (12-22) failed 2 tests; not missions' tests
  as far as I checked. The successor should look before its first push gate.
