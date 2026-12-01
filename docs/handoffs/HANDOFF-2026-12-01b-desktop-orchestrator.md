# Handoff 2026-12-01b: the desktop orchestrator, to a fresh context

Written by the desktop orchestrator at ~222K context (2026-12-01 ~13:05 CST).
Read with `HANDOFF-2026-12-01-desktop-orchestrator.md` (role, facts, the
"Next, in order" list), CLAUDE.md, `docs/guides/PARALLEL-SESSIONS.md`,
`.claude/skills/orchestrate/SKILL.md` and `DESKTOP-QUEUE.md`.

## Authority (the user, 2026-12-01)

* "Use the /orchestrate skill ... You are approved to proceed with your
  recommendations unless it's about spending money."
* "Start however many agents you need and feel free to select the best model
  for the job."
* Still asked: AWS or any spend, force pushes, gate/claim bypasses (the user
  approved one bypass today, 3.236.A's Waits cell, `e2746539`, by a direct
  answer, not by the queue's relay: ask the user directly each time), power
  pulls, Rover motion without the user beside it. Do NOT accept the trust card.

## Done today (all on `dev`)

* 3.136.C board run 4 (lat-run4): VALID, recorded `1dd60dc8`. P6 criterion 2
  MET (runs 3+4). P7 p90 1.983 s met by 17 ms (one 4.871 s outlier); run 3
  failed at 2.14 s, so P7 is 1 of 2 and stays open.
* D-13, 3.230.A2 (`dea4cff5`, `d206844f`): A1, A2 met. The held forwards were
  explore's 0.03 m/s creep (held 5 of 6); speed-50 forwards crossed 7 of 7;
  H1 (delivered and held); collision_monitor "slowdown 50%" inside 4 of 5.
* 3.236.A's Waits cell fixed to `--` under the user's bypass (`e2746539`).
* D-8 branch deletes: plan/3.260-e-drop-stall-setaside(-r),
  plan/3.264-claude-md-trim, plan/3.262-load-flakes-b,
  plan/3.230-mat-edge-stuck, plan/3.260-f-retry-aside(-r).
* New load flake seen in `ready`: `test_failsafes::
  test_a_healthy_mission_is_not_killed_by_the_deadman` (passed alone).

## In flight at handover (background subagents of the old context)

If they were stopped by the /clear, check what each left (claims, branches,
worktrees under `.claude/worktrees/agent-*`, the desktop and board locks)
before re-briefing; do not redo pushed work.

* **3.272 (new): the local-VLM verdict latency on the board.** Opened by the
  worker; it held the EXCLUSIVE desktop lock and the board lock for a "P7
  breakdown" measurement from ~12:45 CST. Board must be left as found
  (`/health` 200, picar-stack/picar-ngrok active, the local VLM as found).
* **D-9..D-11 (3.260.C, 3.260.D6, 3.260.E5 incl. F5):** C6 MET, committed
  locally `d346f0a3` (not pushed): drop_edge stretches 3.42 s/69, 4.75 s/72,
  2.25 s/46 refusals; 3 veto_stalls; S5 met; 10,314 cells; load 0.54. D6 and
  E5 were queued behind 3.272's exclusive lock (~16 min each). Image
  `vision-picar-ros:plan-3.260` built; container `picar-ros-3260`.
* **D-12 (3.236.A criterion 6):** worker started ~13:00 CST; image under the
  shared lock, live runs after 3.260's.

## Next, in order

1. Collect the three reports (or recover them), relay to the cloud
   orchestrator, check each diff on `dev`.
2. The handoff's list from item 3: late wheel-loop ticks under full load (a
   new section), then re-run 3.136.B; the 3.135.D overnight chaos soak; the
   sim sections for the tilt guard on carpet and the OAK-D floor band's false
   near-field clamps (their Rover logs are on the board, not on `dev`).
3. P7's second passing day (3.136.C) once 3.272 says what the tail is.
4. Evenings with the user: 3.137.D charger cycles; 3.253.B, 3.256.B, 3.263.B
   on hard floor (lidar-only config); the tilt guard; surveys from the dock.
   Return window closes 2026-12-08.

The ledger is `.git/orchestrator/ledger.md`.

## The Rover: exchange, and tonight's session (the user, 2026-12-01 ~15:40 CST)

* **The user starts the Amazon return this weekend (2026-12-05/06) as an
  EXCHANGE for the same kit.** Rover-dependent steps stay as they are and wait
  for the replacement (firmware flash, udev names, xacro measurements, the
  drain under load, 3.140.B-J). Waveshare follow-up for 265625 stays HELD.
* **Tonight's Rover session runs in a fresh session** (the user present, one
  plain step at a time, STOP bar in hand; no clock-timed sequences). Order,
  most valuable first while this unit is still here:
  0. Setup, nothing moving: `python -m tools.rover.test_day board --key
     BATTERY_RESERVE_MAX_S=5400 --key ROBOT_CAMERA_TILT_DEG=-15 --key
     EXPLORE_HAZARDS=camera` (lidar-only plus camera hazards; no
     `--with-kit`; no OAK-D floor band, no depth hazards).
  1. Hard floor, the corner escape (3.248.B with 3.253.B and 3.256.B): the
     user drives into a corner/nook with the D-pad (nose in >= 40 cm, turned
     10-45 deg), lets go; the brain lines up and backs out along its track; one
     D-pad REVERSE must not turn.
  2. The felt obstacle (3.263.B): the balance board under the lidar, hard floor
     then carpet; explore marks it after slip and does not re-send the goal.
  3. Surveys from the dock (2 x 600 s explore): metres, rooms, every stop and
     refusal and why, whether it gets home.
  4. If time: 3.137.D, 10 charger unplug/plug cycles (count to 5 each way) with
     the full stack running.
  5. 3.252.B (N-B, no motion) if time.
  6. Put back: `test_day putback`; the board back to sim mode.
  Before it ships: remove our kit (Jetson, mounts, cables); its firmware was
  never flashed (stock). The tilt guard on carpet waits for the sim fix.

## State at the /clear (~16:40 CST)

* **3.260 D-9..D-11: DONE** on `dev` (`3bd5c012` C6 MET, `21f7332e` D6 coverage
  0.5057 FAILED vs 0.517, `fa4f105c` E5/F5 MET with a load caveat); claims
  released, worktree removed; reported to the cloud orchestrator.
* **3.272.A (board latency): finished, NOT yet on `dev` at the clear.** Five
  commits (`7c446203`..`95d2662b`) in
  `.claude/worktrees/agent-a3f8accaf1888aa42`, its `ready` running. Finding:
  P7's tail is the arrival queued behind its own frame's sighting (wait
  1.87-2.05 s + confirm 0.78 s); criterion 1 FAILED as written; 3.272.B's
  design and bars written. If not on `dev`: rebase, `ready`, push from that
  worktree. Board left free; verify `/health` 200 and units active.
* **D-12 (3.236.A): not run.** Worktree `.claude/worktrees/agent-a0e0bdde935616cb3`
  (branch `d12-3236a`), uncommitted untested `evaluations/scan-stamp-3236/live.py`
  and `ros_scan_probe.py`; a queued shared-lock image build may still run.
* **Claims held by the old context's session (`s-c4e0e7`):** `claim/3.272`
  and `claim/3.236.A`. If the fresh context's session cannot release them, ask
  the user for `release --force` (theirs alone), then re-claim.
* Next board item when free: 3.178.B's B5 and B6 (p90 and MemAvailable on the
  Jetson), from the cloud orchestrator.
