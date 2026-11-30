# Handoff 2026-11-30 (b): the cloud orchestrator, to a fresh session

*Written by cloud orchestrator session_01JbXvZrmbW1yn8PNRX4PdSc at ~06:40 UTC
(context ~330K, past the 300K line). It did NOT accept the trust card; the
fresh one must not either. Read the orchestrate skill, CLAUDE.md's top rule,
`HANDOFF-2026-11-30-orchestrator.md` (standing instructions, messaging rules,
the desktop orchestrator), then this file.*

## First things

1. Replace `docs/handoffs/DESKTOP-QUEUE.md`'s "Cloud orchestrator now" line
   with your own session id (the desktop orchestrator,
   session_01JbXvZqm1FfidTCUogP5jLN, reports there; you cannot message it,
   nor any desktop session: write to the queue and ask the user to paste).
2. No cloud worker is running (3.254 landed `1f7d21f9`, 09:13 UTC).

## Running

* **3.254 ROS-silent stop** -- session_01JbXvZsGy6X1NW7CX3mzAL8 (cloud). A
  standing `ros` command drives on ~0.95 s / 0.29 m after ROS dies, until the
  1 s watchdog; ROS_SILENCE_S (0.5 s) zeroes nothing. Briefed to stop it at
  ROS_SILENCE_S without collapsing the failsafes (B3.1 stays), and to STOP and
  report if the 1 s window was deliberate (then a user decision). Also fixes
  `test_ros_fallback` criterion 1's race. Reports before pushing.
* **Desktop queue** (DESKTOP-QUEUE.md): D-3 (3.249.C, S5 over nav2) marked
  start now; D-7 (3.252 explore over nav2 with phantoms); D-5 (delete eleven
  stale origin branches, after Rover/live runs); D-6 (board put-back when the
  user powers the Jetson on). D-2's remaining items go in the next Rover
  session.

## Done today (all on dev; MERGED-STATE lines written)

3.246.B `a8fe07f6` (photoreal stage 1 no-go), 3.248.A `5db21762`, 3.249.A
`92e4a2de`, 3.251 `948eb5b4` (/health 500), 3.252.A `5f5d1234` (near-field
phantoms), 3.253.A `9f72ee34` (corner reverse under real lidar timing),
3.250.A `23c29e04` (speed cap). 3.247's steps table fixed. D-1 cleanup done.
D-4 Rover run recorded (`b935620c`, `evaluations/rover-2026-11-30/`).

## Waiting on the user

* **The board**: Jetson off since ~03:06 UTC (brown-out at ~10.8 V; battery
  ladder levels are placeholders: recommend 3.137.E before battery runs).
  At next power-on, D-6: put-back, and recommend bundling current `dev`
  (all of today's Rover fixes) as the board's brain -- the user's go.
* **Next Rover session** (CLAUDE.md 3b Rover list): 3.248.B + 3.253.B
  (corner, with the board log lines 3.253 asks for), 3.252.B (N-B, no
  motion), then test session 2's items 1, 2, 4, 5, 6. 3.249.B (B1) FAILED;
  D6 (evidence mode) stays off.
* **Decisions deferred to the user with that session's data** (ask one at a
  time then): 3.253 D1 (a person's REVERSE with nothing known clear behind)
  and D2 (short covered lanes after a nudged run-in).
* From the earlier handoff, still open: 3.232.B phone re-check; 3.229's two
  questions; delete the Hugging Face token; archive the old orchestrator
  session_01JbXvZpeQ7RiW9hJsEc7q6w and the D-1 desktop session by hand.

## Open cloud-doable follow-ups (not started)

* 3.250.B: a detection-injection harness + one live mission (half a day; the
  live part needs the desktop's ROS image).
* 3.252.C waits on 3.252.B's board data; 3.249's S2 shortfall (unscoped).
* CLAUDE.md is over SOFT (38,2xx / 38,000): the weekly trim is due
  (`tools/claude_md_budget.py` docstring).

## Since (12:00-13:05 UTC)

* D-6 done: the board is back at `591d348e`, sim mode (NOT today's dev; a code update is the user's call). 3.80.E leftovers and D-4's board logs copied to the desktop (uncommitted).
* D-5: 6 merged branches deleted; the six pre-rebase copies (3.249, 3.253, 3.250) were checked line by line and are safe to delete (queue note `6275ab42`); waiting on the desktop to act.
* D-3 done: 3.249.C S5 MET (`62cf0e12`). Follow-up candidate: cancel a nav2 goal when a drop zone lands on its path. D-7 next on the desktop.

## Division of work (the user to the desktop orchestrator, ~13:50 UTC; relayed by it)

"I want you to manage all jetson/rover related work." The desktop
orchestrator now chooses, briefs, runs and closes every step that needs the
Jetson or the Rover (3.136.*, 3.137.*, 3.140.*, 3.135.E, 3.116.D, 3.80.U,
3.81.D/F, 3.90.C-D, 3.112.2, 3.50.D4b, the 3.248.B/3.249.B/3.252.B/3.253.B
Rover steps, D-2, put-backs, board image and brain updates). The cloud
orchestrator stops queuing board or Rover work; it keeps code fixes and
non-board steps, and leaves a queue note when a fix lands that a board step
needs. The desktop orchestrator reports each board step's start and result.
(Relayed by session message, not seen from the user directly: confirm with
the user if a case is unclear.) D-5 done 13:47 UTC (all twelve branches
deleted). D-7 runs as the desktop orchestrator's background agent.

## Evening (to ~18:15 UTC) -- read this last

**Running cloud workers (message each your id first):**
* **3.255 timing-tests gate** -- session_01JbXvZqKwsRSoTumkSNxK1a. Accepted,
  told "push to dev" (18:12). On landing: MERGED-STATE line (a `timing`
  marker, 133 tests in `tests/timing_tests.py`, run serially under the
  exclusive desktop lock after the fast tier, one logged retry; +6% idle gate
  time), archive it, then tell the 3.250 C2 worker to rebase.
* **3.250 C2 flake fix** -- session_01JbXvZq9qQneGwo9WC995Ef. Root cause: the
  sim steps speed, the tilt estimate false-trips, `/wheels` answers
  `{executed: false, reason: tilt}` with no `applied`; tests-only fix plus C3's
  early bound. Backed up on origin `fix-3250-flake-tilt-applied` (`be911602`),
  holds claim/3.250; two `ready` runs failed on unrelated load flakes. Tell it
  to rebase onto 3.255, run `ready` once, push if green.

**Merged since the morning:** `8caba500` (covered-floor c6 times thread CPU);
D-7's 3.252 live P arm (`33f9ea46`, L4 FAILED at the floor-band veto); J-1
3.136.B run 8 INVALID (late wheel ticks; the desktop opened sections for late
ticks and local-VLM latency).

**The user's answers (~18:15 UTC):**
1. Hand over to a fresh cloud orchestrator now (this file).
2. Board code: update the board to current `dev` (desktop orchestrator,
   after its board sections) -- queued in DESKTOP-QUEUE.
3. Battery: 3.137.E before any further battery run -- queued.
4. Old origin branches with work not on `dev` (~12: plan/3.50-map-persistence,
   3.80-tiered-identity, 3.83-costmap-overlay, 3.146-ros-death-stop,
   3.147-*-2/-3, 3.239-rover-hazard-kit(+-2), claude/fervent-brown-kzq854,
   claude/new-session-*, docs/3.207-f-env, 3.226-twin-live-telemetry): a
   Sonnet cloud worker lists each one's unmerged commits and whether `dev`
   has the same change; then ask the user per branch, one question at a time.
   NOT started.

**Open follow-ups to start (cloud):**
* `test_board_http::test_a_speed_the_host_gave_up_on_does_not_outlive_the_stop_after_it`
  (3.255 criterion 1): the fake board records setpoint transitions, the test
  asserts on the record.
* Sim honesty: `sim/chassis_tilt.py` steps speed while the real board ramps
  (false tilt trips in sim); its own section, re-run `tests/tilt_sweep.py`
  first (3.247's bars rest on it).
* The 13 micro-benchmarks to `time.thread_time()` (3.255 follow-up b).
* The branch review above.
* 3.249.C's candidate: cancel a nav2 goal when a drop zone lands on its path.
* CLAUDE.md is over SOFT (~38,2xx / 38,000): the weekly trim, unless the
  desktop's "Weekly CLAUDE.md trim" session (local_f6d91f24) already did it.
