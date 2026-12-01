# Handoff 2026-12-01: the desktop orchestrator, fresh context

Written by the outgoing desktop orchestrator (2026-12-01, ~09:15 CST) for a
fresh session in the same role. Read with CLAUDE.md,
`docs/guides/PARALLEL-SESSIONS.md`,
`HANDOFF-2026-11-30-desktop-orchestrator.md` (the protocol) and
`DESKTOP-QUEUE.md` (requests; its "Cloud orchestrator now" line names the
cloud orchestrator, today `session_01JbXvZtFYJGwZHveCfeUJDa`).

## Standing authority (the user, 2026-11-30)

* All Jetson/Rover work is the desktop orchestrator's: choose, brief, run,
  record, close. The cloud keeps the rest.
* Act on your own recommendations without asking. Still ask before:
  * any AWS spend;
  * force pushes;
  * `PICAR_SKIP_GATE`, `PICAR_CLAIM_BYPASS` or `release --force`;
  * power pulls;
  * any Rover motion without the user beside it.
* Do NOT accept the trust card.
* Workers: Sonnet, medium effort, at most 4 at once. Never two fast tiers at
  once on the desktop.

## Desktop facts

* Python: `/home/anshu/vision-picar/.venv/bin/python` (plain `python` is not
  on PATH). Never use the main checkout `~/vision-picar`, which is shared and
  stale.
* Work in the session's own worktree. A hook blocks writes to another
  worktree's files. `.claude/worktrees/d4-board` (detached at origin/dev)
  holds the board tools for read and run only: `tools/rover/test_day.py`,
  `tools/jetson/board_lock.py`, `evaluations/battery-3137/drain_live.py`.
* `board_lock.py run` executes its command locally: wrap board commands in
  `ssh picar-jetson ...`.
* Board secrets: `~/.vision-picar-local-secrets` on the board, variable
  `LOCAL_SECRET` (header `x-app-secret`). `/health` needs none.
* `start_session` is refused on Remote Control turns. Use a background Agent
  (`isolation: worktree`), or give the user a one-line opener for a session
  they open from mobile.
* `ready` needs a clean worktree, and it waits behind an exclusive desktop
  lock.
* Known timing flakes under load (re-run alone):
  * `test_board_http`'s heartbeat tests;
  * `test_ros_silent_stop`;
  * `test_speed_limit_3250` c2;
  * `test_covered_floor` criterion 6 (now marked timing).
* Every board result goes into `docs/evaluations/BOARD-BENCH.md` (memory
  "board test results log").

## Power

The Jetson runs on the Rover's UPS / battery board, with the charger plugged
in (the user, 2026-12-01). The pack charges while the full stack runs. Full
is 12.2 V at rest (the user). Unplugged, it lasts about 1.7 h parked to the
10.0 V power-off (3.137.E run 1). For long unattended runs, check the
motor board's voltage read-only:
`curl -s 'http://192.168.86.42/js?json={"T":130}'`, which returns `v` in
centivolts.

## State at handover

* **Board:** sim mode at `629284a9`, put back after the Rover evening
  (`test_day putback` done).
  * After-boot check passed: units active, `/health` 200, saved JSON parses.
  * Finding: the drain boot's journal ends at 21:17, 9 min before the 21:26
    brownout. Unsynced journal is lost on a power cut. Note this in 3.137
    (not yet written).
* **Running: 3.136.C board run 4** (P6 day 2), `run.py lat --label lat-run4`
  under `systemd-run --user` on the desktop. It holds the board lock and the
  exclusive desktop lock. The worker that launched it belonged to the
  previous context and is gone after a clear.
  * When it ends (`board_lock.py status` and `desktop_lock.py status` show it
    free): find the run directory under
    `evaluations/jetson-perf-3136/board/lat-run4-*`.
  * Then `claim 3.136.C`, record it exactly as run 3 was recorded (the
    section file's run block and step row, BOARD-BENCH's trend row and Runs
    entry), `ready`, push, release.
  * If run 4 is valid and P6 meets its bars, P6's criterion 2 (two valid days)
    is met. P7 was 2.14 s against 2.0 s in run 3.
  * Recorded 2026-12-01: run 4 VALID; P6 met (criterion 2 MET for P6); P7 p90 1.98 s met (one 4.87 s outlier), but run 3 failed, so P7 is 1 of 2 and stays open.
* **On dev from the last two days:**
  * 3.256: a person's REVERSE lines up first, and autonomy backs out in legs
    (the user's decisions D1 and D2).
  * 3.263: the felt obstacle (slip from wheel odometry against the SLAM pose,
    a mark, no re-send).
  * 3.137.E run 1: the drain to brownout, recalibrated to 12.2 V full.
    * Proposed levels 10.42 / 10.23 / 10.0 V; config is NOT changed.
    * 18 min / 1.5 V margin from 10.0 V to brownout.
    * The 35E cell upgrade is noted, not ordered (8 A is ~2.3C, under
      Waveshare's 4C).
  * The pan-tilt read-back retest: it still fails. The user is asking
    Waveshare (ticket 265905) for a replacement product.
* **This file** was committed on branch `claude/laughing-wilson-b0b773` and
  not pushed (the push gate waits behind run 4's exclusive lock). Push it to
  dev once the lock is free.

## What the Rover evening (2026-11-30) showed

All of it was on thick shag carpet, then near a balance board; the logs are
in `evaluations/rover-2026-12-01/` and the 3.263 excerpt.

* **The OAK-D floor band (`ROBOT_DEPTH=oakd`)** gave about 2,300 false
  "obstacle at 10-20 cm" clamps, plus `drop_unseen` in open floor. The
  surveys barely moved. This links to 3.252's failed L4.
* **Explore's depth hazards ("known low things")** refused turns, some of
  them inside the chassis.
* **The tilt guard (trip 0.6 cm, `robot/tilt_guard.py` `TRIP_DROP_M`)**
  false-tripped on carpet: front 0.63 cm on a stop, rear 0.89 cm reversing.
* **Lidar-only plus camera hazards** let it explore freely. Use this config
  on the Rover until the above are fixed:
  `test_day board --key BATTERY_RESERVE_MAX_S=5400 --key ROBOT_CAMERA_TILT_DEG=-15 --key EXPLORE_HAZARDS=camera`
  (no `--with-kit`), then `putback`.
* **A low board under the lidar, with track slip,** made explore re-send the
  same goal. Fixed in sim by 3.263; its Rover test is 3.263.B.
* **The corner escape (3.253.B / 3.256.B)** was never fairly tested: the
  guards above stopped it first.

## Next, in order

Board steps run one at a time. No motion unattended.

1. Record run 4 (above), and push this file.
2. A new section: the local-VLM latency (P7 arrival-to-verdict p90 2.14 s
   against 2.0 s, local-tier verdicts; P8 1.97 s against 1.5 s). Investigate
   it on the board.
3. A new section: late wheel-loop ticks under full load (3.136.B run 8: 4
   late, max 105.9 ms; 3.136.C run 3: 0 in 100k). Then re-run 3.136.B.
4. 3.135.D chaos soak, overnight (soaks may run unattended).
5. Sim/desktop sections, alongside the board work:
   * (a) the tilt guard on carpet (a limit, or ignore the dip while braking);
   * (b) the OAK-D floor band's false near-field clamps.
6. With the user present (evenings):
   * 3.137.D: 10 charger unplug/plug cycles (count to 5 each way).
   * On hard floor, lidar-only config: the corner retests (3.253.B, 3.256.B)
     and the felt obstacle (3.263.B: the balance board, carpet and hard
     floor).
   * The tilt guard.
   * Surveys from the dock.
   * Later, a full-charge drain during a real search, which decides the
     battery upgrade.
7. The Rover's return window closes on Dec 8.

## Working with the user at the Rover

One plain step at a time. No clock-timed sequences: they were confusing.
Say what is safe to leave unattended. Push a phone notification only for
things they must act on.
