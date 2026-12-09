# Handoff 2026-12-09: desktop orchestrator, and the Rover session split off

From local_b05461a3 (desktop orchestrator since 2026-12-06). **The user split the work on 2026-12-09:** a new
**Rover session** does all Rover calibration and fix work; the **desktop orchestrator** (this session, cleared and
reloaded) manages workers and the queue and no longer runs Rover steps itself. This file briefs both.

## Standing orders in force (the user)

* Ask the user only about spending, their hands or presence, or calls reserved to their word: one pop-up each
  (AskUserQuestion), recommendation first. Workers never ask the user.
* Never: a force push, `PICAR_CLAIM_BYPASS`, `PICAR_SKIP_GATE`, `release --force`, `allow`. Do NOT approve the
  `confirm_repository_trust` card.
* A second opinion before any safety or motion change. No unattended motion.
* Clearing a `rover` (or `user`) Waits cell needs the user's explicit yes by pop-up, with them present; the auto-mode
  classifier blocks it otherwise. Record their word in the section's file.
* `python` is not on PATH: use `/home/anshu/vision-picar/.venv/bin/python`. The Rover helper is
  `python -m tools.rover.test_day` (`board [--with-kit] [--tilt-record] [--attended]`, `putback [--keep-code]`).
* Never commit raw logs or maps. The user is not too keen on fiddly hand measurements (2026-12-08: the tape-measure
  check was "too tedious"); plan Rover work that needs few hands.

## The Rover, right now

* **Returned Sat 2026-12-12** (the user); test days through Fri 12-11; replacement late January 2027. Before the
  return: `test_day putback`, then remove our kit (Jetson, mounts, cables) with the user.
* This unit's board: serial RX dead, so commands go over Wi-Fi HTTP (`robot/board_http.py`, about 2.3 % drops); TX
  feedback (T:1001 frames, IMU) works over serial.
* The board (Jetson `picar-jetson`) is in **sim mode**, `picar-stack` running, the board lock FREE, at about dev
  `b2fe9f29` (a find session's putback). The Rover is on its charger.
* **A reminder fires 2026-12-09 18:00 CST** (scheduled task `rover-edge-rug-reminder-1209`) telling the user to
  message the Rover session "ready".

## Landed 12-08 (dev)

* **3.353.H** `7f590877f` (stall timer: +0.9 s bound per verb) and **3.353.F** `8087851ec` (route-health gate,
  `route_gate`). Neither seen on a healthy Rover run yet: watch "verb stalled" lines (3.353.B's gym count was 7) and
  `/mission/status` `route_hold.holds` on a healthy route (above 0 there: set `route_gate` off).
* **3.353.D** (tilt trip raised to 2.0/1.8/1.6/1.5 cm): T3 FAILED at every value (stairwell falls, edge overrun); the
  trip stays 0.6 cm. The user chose **record mode** (`--tilt-record`, 3.331.G) for attended runs instead: dips between
  the 0.6 cm trip and the 2.0 cm hard limit are logged, not acted on. Never combined with `--attended`.
* **3.247.B** `68846366b` + `9fac26784`: `IMU_AXES_MEASURED = True` (robot/attitude.py), which record mode requires.
  Hand tilts 12-08 against a phone level: nose down 6.6 vs 6 deg (met), left up 6.2 vs 5 deg (0.2 past the 1 deg
  bar; the user's call to mark measured). Code review + Thermos + second opinion all agreed. **Owed:** the gyro's sign
  while moving was never observed (both reviewers' low finding). A 10 s nose rock, stack stopped, closes it:
  `scratchpad/rock.sh` from the old session is gone after a clear; the check is `tools.rover.board_compare --port
  /dev/picar-board --seconds 12` under sudo on the board (stack stopped, under `board_lock.py run`), then correlate
  d(pitch)/dt from the accelerometer (pitch = atan2(ax, hypot(ay, az)), nose up +) with the gyro: robot/attitude.py
  line ~138 expects pitch_rate = -gy/16.4, roll_rate = +gx/16.4 (deg/s). Correlation near +1 = right.
* Two find missions 12-08 evening (session clever-pasteur-4a458e, 3.353.J territory): tiered spun RIGHT 49 times
  without exploring (cancelled at step 52); an explore run in the gym, cancelled, 3 "tilt holding" refusals. Logs on
  the desktop: `~/picar-rover-3329/20261209-m1-tunnel.log`, `~/picar-rover-3329/20261209-m3-explore-gym-tunnel.log`.

## The Rover session's queue (in order; the user present for every motion)

1. **3.247.B gyro rock** (above): claim 3.247.B (Waits now `--`), record the result in
   `docs/plans/ros-alignment/3.247-tilt-guard.md`.
2. **Load record mode:** `test_day board --with-kit --tilt-record`.
3. **3.329.D, slimmed for tonight** (claim 3.329.D; Waits `--`). The full day-3a run-book
   (`evaluations/mujoco-3329/rover/RUNBOOK.md` section 8: cameras, markers, calipers, about 7 h) does not suit the
   user; offered and not yet confirmed: **C5 at a rug edge** (5 forward + 5 reversing, square, 0.2 m/s; record
   would-be trips with IMU traces) then **E0 at the doormat** (20 presses, section 7) battery allowing (floor 11.2 V at
   rest). Confirm the slimmed set with the user by pop-up first. Everything not run is recorded NOT RUN. Results under
   `evaluations/mujoco-3329/rover/results/`.
4. Then, if days remain: the find missions' spin (with the find session's owner), 3.248.C, 3.353.I/J, the weight
   (bathroom scale, 2 minutes) for 3.247's T1-T4.
5. Before Sat: `putback`, kit off.

## The orchestrator's queue

* `docs/handoffs/DESKTOP-QUEUE.md` "Open requests"; `ORCHESTRATORS.md` row.
* Worker policy: one worker at a time (the user, 12-04); every other worker stays paused until the user says.
* Later, not urgent: config keys for `route_gate` and `tier_spin_guard_measured` once 3.335 releases
  `config/robot.yaml` / `brain_config.py`; a `route_outage` entry in the twin's drill picker (a web-twin change, then
  deploy); 3.353.I (track_scrub, needs a second opinion).
* The orchestrator does not take the board lock while the Rover session works; it asks the Rover session first.
