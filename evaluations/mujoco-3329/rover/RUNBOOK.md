# The attended Rover session for the contact body (3.329.D)

The run-book for [3.329](../../../docs/plans/ros-alignment/3.329-mujoco-contact-body.md)
step D, written in [3.331](../../../docs/plans/ros-alignment/3.331-mujoco-rover-runbook.md)
on 2026-12-04, before anything is measured. D's text (D1-D8, the 15 % rule)
and E's needs are 3.329's; this file makes them concrete. Where this file
and 3.329 disagree, 3.329 governs and this file is fixed.

**The engine is under re-evaluation** (the user, 2026-12-04: MuJoCo, Drake,
Genesis and Chrono again, in a new section, its number to follow;
3.329.A's MuJoCo design is held). **Every measurement here is of the Rover
and the house, not of an engine**, so this run-book stands whichever engine
is chosen. The one engine-dependent line is marked **[engine]**.

**Firmware: the fork, flashed on the replacement board before D** (the
user, 2026-12-04: "Flash it"; P5). Stock is the fallback only if the flash
fails on the day. Its limits are written before any run in 3.331's
amendment 1: pivots stop by time; the wheel angle is the board's speeds
integrated over the frames; one stock odometer count is 6.7 degrees of
pivot heading.

**Which Rover.** The current unit's board is defective and the unit goes
back the weekend of 12-05 (the user, 2026-12-04); D runs on its
replacement. Only D7 belongs to a unit; everything else here is the
house's.

The last page is the checklist to print.

**Contents:** 1 Before the day · 2 What to have · 3 The house: stations,
tape, markers, cameras · 4 The stack and the stops · 5 The driver and the
commands · 6 What is logged · 7 The runs, condition by condition · 8 The
order and the time · 9 What to drop first · 10 What each run also serves ·
11 After the session · 12 The checklist

---

## 1. Before the day

Each is a precondition; a missing one is reported, and the day does not
start without the ones marked **hard**.

| # | Precondition | Where it is decided | Hard? |
|---|---|---|---|
| P1 | A Rover whose motor board takes commands: serial (`JETSON-BOM.md` criterion 8), or the Wi-Fi route (3.217) as on 12-01 and 12-02. E0 needs serial (3.230 E: "serial commands, so H2 is out of the picture") | `HARDWARE-READINESS.md` "Arrival checklist" | **hard** |
| P2 | Waveshare's stock app and its ROS nodes disabled on the Jetson (they hold the serial port and drive without `robot/safety.py`), checked again on the day (section 4) | the same checklist; `JETSON-BOM.md` | **hard** |
| P3 | The D500 verified on the Rover (3.42 criterion 7: 10 Hz, a taped wall, the mounting yaw). Since 3.274 the Rover cannot turn without a running lidar | the same checklist | **hard** |
| P4 | 3.331.B (the frame log) and 3.331.C (the driver) landed on `dev` and in the revision `test_day` bundles | this section | **hard** (without B there is no IMU record; without C, D-pad by hand only, section 9) |
| P5 | **The fork flashed** on the replacement board after its stock checks (3.140 L0.4: the stock image dumped and kept first), on the day before D, by the user's hands (the user, 2026-12-04: "Flash it"). `/health` `fork_firmware: true` confirms it. If the flash fails: stock, section 5's stock rule and 3.331's amendment 1 | the user | decided; a Rover-day item |
| P6 | 3.247.B, the IMU's axis map, read off the Rover (`/health` `imu_axes_measured: true`). Without it the 5-minute axis check in section 4 is done first; the frame log keeps raw `ax..gz`, so the map can be applied afterwards | 3.247 | no |
| P7 | 3.331.G (the tilt guard's record mode below a 2.0 cm hard limit; approved by the user 2026-12-04), landed, for days 3a and 3b. It needs P6: `--tilt-record` is refused without measured IMU axes. Without it the guard stays armed (section 4). It also needs `--with-kit` with the OAK-D drop guard armed (the user, 2026-12-04: "Require the drop guard"), and day 1's OAK-D check first | 3.331.G | no |
| P8 | 3.331.V's rehearsal clip: one minute filmed with the overhead set-up, read by the video reader before the day | this section | no |
| P9 | Spare cells: **not taken** (the user, 2026-12-04: "No spares"). Every battery break is a charge, about 75 minutes (section 8) | the user | decided |
| P10 | The orchestrator decides whether D shares a day with CLAUDE.md 3b's "next Rover session" items (3.248.C first). This run-book assumes D has the session to itself | the orchestrator | no |

## 2. What to have

* **Devices.** Phone A in the user's hand, the twin open, STOP under the
  thumb, at every moment the wheels can move. Phone B overhead (required).
  Device C at the side (wanted for D4 and D6; dropped first if there is no
  third device). A laptop beside the lane with an ssh terminal to the
  Jetson (the driver's Enter key).
* **Mounts.** A tripod or a boom that holds phone B lens-down 1.9-2.0 m
  over the floor, out of the Rover's path and steady enough not to fall on
  it; a low tripod or a book for device C.
* **Measuring.** A 5 m tape measure; digital calipers (0.01 mm); a kitchen
  scale (to 5 kg, 1 g) and a bathroom scale; a phone level app; a dowel or
  broom handle (centre of mass); a 1 kg weight (a bag of sugar) and a 4 cm
  square of stiff card (about a tyre's width, 4.25 cm).
* **The load (D8).** About 0.5 kg in a sealed bag (rice), weighed to the
  gram, with tape or a strap that holds it to the top plate.
* **Tape and markers.** Painter's tape; six printed markers from 3.331.V's
  `markers.pdf` (four 15 cm floor markers, ids 0-3; two 6 cm Rover
  markers, ids 10 and 11); a pen for the tape.
* **Power.** The Rover's charger (no spare cells: P9).

## 3. The house: stations, tape, markers, cameras

### 3.1 Stations

Five places in the house, chosen by the user on the day and named in the
log (a name and a photo kept on the desktop, never a map):

| Station | What | Needs |
|---|---|---|
| **HW-lane** | D1, D3, D8 on hardwood | A straight 3.0 m of hardwood, 0.8 m wide, nothing in it, nothing within 1.5 m past its far end (the veto slows a run that sees something within its stopping band, 3.44), at least 0.3 m behind the start (the tilt guard's back-off), 1.5 m from any stair top |
| **RUG-lane** | D1, D3, D8 on the rug | The same on the low-pile rug (3.73's "rug" and "carpet"; the user picks the one the Rover drives most). The whole run on the rug: at least 1.9 m along the lane for a 1.0 m run-up, 1.5 m for the 0.6 m fallback (section 7). A rug that slides is held by its pad or taped at its corners, and that is recorded |
| **PIVOT** | D2 | A spot 1.0 m across on each of hardwood, the rug and the shag, nothing within 0.5 m of the Rover's corners (the pivot guard slows a turn that closes on a return, 3.19) |
| **EDGE-M, -R, -S, -T** | D4, E0, C5, D8 | The four edges of 3.329's D4: **M** the doormat's lip (3.230's mat), **R** the low rug's edge, **S** the shag rug's edge, **T** the tile lip. Per edge, 0.8 m of hardwood before it and 0.8 m of the far floor after it, along each approach line |
| **BOARD** | D6, D8 | The balance board on hardwood, then on the rug, 1.0 m clear around it (a pushed board slides) |

### 3.2 Tape

* **Lanes.** A start line across the lane; then painter's tape ticks every
  10 cm along both sides from the start to 2.6 m, numbered every 50 cm;
  over the stop zone (1.0 m to 1.6 m past the start) a full 10 cm grid
  (3.329.D's taped grid, and 3.236.B's tape cross-check). On a rug the
  ticks go on the hardwood beside it, or on a strip of paper weighted flat.
* **Edges.** On the floor before each edge, an approach line at 0, 30 and
  60 degrees to the edge, meeting it where the calipers measured it, with a
  start mark 0.30 m before the edge on each (front tyres' leading face to
  the edge). Two more on the square line for E0: at the edge (0 m) and at
  0.15 m. For C5's reverse runs, a start mark 0.30 m past the edge on the
  far floor (rear tyres' face to the edge).
* **Pivot spots.** A cross where the Rover's centre goes, and a 1 m line
  marking 0 degrees.
* **Board.** The board's resting outline, so it is put back the same after
  every run; start marks 0.10 m off its near edge on each approach line.

### 3.3 Markers and scale

* **Floor markers** (ids 0-3, 15 cm) flat at the corners of a measured
  rectangle about 1.5 x 2.0 m that the overhead frame holds, at every
  station that is filmed; the rectangle's sides and diagonals measured with
  the tape (diagonals equal within 0.5 cm). They give the video reader the
  floor's homography.
* **Rover markers** (ids 10 front, 11 rear, 6 cm) flat on the top plate
  ahead of and behind the D500, lower than its window so no beam is
  blocked; their positions from the rotation centre (`base_link`) and their
  height over the floor measured with calipers on day 1, and
  kept.
* **Scale at the markers' height.** At each camera set-up, the Rover parked
  for 5 s with its centre on each of two tape marks 1.000 m apart. The
  markers ride ~0.12 m over the floor, so without this the video reads
  distances ~6 % long (0.12 / 1.9).

### 3.4 Cameras

* **Phone B, overhead**, at every station: lens-down, level by the app
  (within 1 degree), 1.9-2.0 m up, 1080p at 60 fps, the main (1x) lens,
  exposure and focus locked, landscape. Its height measured with the tape.
  One recording per block, started before the block's calibration shot and
  stopped after its last run.
* **Device C, side**, for D4 (lens ~5 cm up, 1.0-1.5 m from the edge,
  square to the approach, to see the tyre climb) and D6 (lens ~12 cm up,
  to see whether the deck ends over the top plate); 60 fps, or 240 fps if
  the device has it. Also on the lanes for 3.236.B's tape cross-check where
  a third device exists.
* **Framing.** At 1.9-2.0 m a phone's main lens holds roughly 2.4 x 1.35 m
  of floor (unverified for the user's phone: the rehearsal clip, P8,
  checks it). So each lane is filmed in the framing its numbers need, not
  whole: D1 and D8's stop runs frame the stop zone, 0.8-2.0 m past the
  start (the Rover at the stop's send and at rest); D3 frames the end zone,
  1.6-2.6 m (the offset and heading are read against the taped lane at the
  end; the start is the mark). The floor markers are re-laid in each
  framing.
* **Sync.** Coarse: the phones' clocks and the run order. Fine: 3.331.V
  aligns each run's video track to its wheel track on the steady-speed
  stretch before the stop (least squares over about 1 s; a hard floor does
  not slip at steady speed), not on the visible first motion, whose lag
  from rest would put tens of ms (1.5 cm at 0.5 m/s) into the stop's
  position. Its error bar is measured on the synthetic clip and the
  rehearsal (3.331's criterion V2).
* **File names**, on the desktop after each block:
  `<YYYYMMDD>-<block>-top.mov` and `<YYYYMMDD>-<block>-side.mov`, e.g.
  `20261208-B1-top.mov`; the block's run log names its files.

Videos and photos show the home: they stay on the desktop in
`~/picar-rover-3329/<YYYYMMDD>/`, never committed or uploaded unasked.

## 4. The stack and the stops

### 4.1 Start (desktop, in the repo; the Rover on its charger)

```bash
git fetch origin && source .venv/bin/activate
python -m tools.rover.test_day board --check \
  --key ROBOT_DRIVE=direct --key WORLD_MODE=none \
  --key ROBOT_COMMAND_URL= \
  --key ROBOT_FRAME_LOG=<board home>/runs-3331          # changes nothing; ends "OK: nothing changed"
python -m tools.rover.test_day board <the same keys>     # ends "OK: the Rover is up at <rev> in hardware mode"
```

* `ROBOT_DRIVE=direct` and `WORLD_MODE=none`: the robot server drives the
  board itself; `test_day` starts no ROS container (section 3.331's
  finding 2). No `--with-kit`: no OAK-D floor band or drop guard, as on the
  Rover's evenings of 12-01 and 12-02 (glossy floor in daylight) -- except
  the record-mode runs below, which need it.
* `ROBOT_COMMAND_URL=` (empty) removes the Wi-Fi route the old, deaf board
  needed (3.217). If P1 found serial deaf on the new board too, leave it
  out of the command and say so in the log.
* `ROBOT_FRAME_LOG` (3.331.B) is an absolute path on the board.
* `board` takes the board lock for the day (`hold --max`, 8 h). A day that
  runs longer re-holds before it lapses:
  `python tools/jetson/board_lock.py status`, then `hold --why "3.329.D"`.
* With 3.331.G landed, days 3a and 3b add `--with-kit --tilt-record`
  (not `--attended`: that flag turns the OAK-D drop guard off, 3.222
  amendment 8). `test_day` refuses `--tilt-record` unless the keys send
  `ROBOT_DEPTH=oakd` with the drop guard on (the user, 2026-12-04: "Require
  the drop guard"), and puts the board back unless `/health` reports
  `depth.drop` "on"; the robot server refuses it too. The kit also sends
  `ROBOT_CAMERA_TILT_DEG` and `EXPLORE_HAZARDS` (the driver runs no
  explore; the camera tilt is the kit's). Every board line says the guard
  is recording.
* `test_day` sends a `--key` without checking that the revision reads it
  (only the kit's keys are probed), so `ROBOT_FRAME_LOG` on a revision
  without 3.331.B is silently ignored: section 4.2 check 3b catches that.

### 4.2 Checks before the first run (10 minutes; each recorded in the log)

1. **The stock app is off** (P2):
   `ssh picar-jetson 'systemctl list-units --all | grep -iE "ugv|waveshare"; pgrep -af "[u]gv|[a]pp\.py"; sudo fuser -v /dev/picar-board'`
   shows no stock unit or process (the bracketed pattern does not match
   its own shell), and the serial device held by the robot server's
   process alone. Anything else: stop, report, no run.
   Nobody joins the motor board's own Wi-Fi or opens its web page today:
   it drives the wheels without `robot/safety.py`.
2. **The lock is ours:** `python tools/jetson/board_lock.py status`.
3. **The board talks:** `/wheels` `usable: true`; `/health`'s feedback
   `fresh`, `frames` rising at about 20 Hz, `imu_frames` rising,
   `fork_firmware` written down (true: the fork; false: the flash failed,
   so section 5's stock rule); `track_scrub` written down (D2's wheel
   heading uses it); `/scan` usable at 10 Hz.
3b. **The frame log is real** (3.331.B): the file under `ROBOT_FRAME_LOG`
   exists and grows; it holds a frame line with `ax..gz` and a command
   line; `frame_log_dropped` is 0. No frame log: no run except the
   static measurements (there would be no IMU record).
4. **The IMU axes** (only if P6 is not met): 3.240's step 0b, nose down on
   a book about 10 degrees, then the left side up; which axis and sign
   moves, against the phone level. A wrong sign is a code fix, not
   improvised: record it and carry on only with STOP in hand.
5. **The STOP works, latched, and fast enough.** The twin on phone A
   opened at the **LAN address** (`http://<jetson address>:8000/`, the
   phone on the same Wi-Fi), not the ngrok URL. A 0.1 m/s run from the
   driver; the user presses STOP mid-run with phone A held in the overhead
   camera's frame. The wheels stop, the server logs a person's stop, the
   driver records `person_stop` and refuses to go on until the user types
   `yes` (which sends `POST /autonomy/resume`). Measured and written down:
   the server's receipt of the STOP to the frame log's first zero command,
   and the tap to the wheels' stop on the video. **Bar, written now:** tap
   to stop at most **0.5 s**. Over it: no run above 0.3 m/s until the lane's
   run-out is lengthened by v x the measured time.
5b. **A dead driver stops the wheels:** a 0.1 m/s run, the driver killed
   (`kill -9` from a second tmux pane); the frame log's first zero command
   within **1.2 s** of the last post (the 1.0 s watchdog and the 0.2 s
   heartbeat). Over it: stop, report, no run.
6. **The battery:** `/battery` at rest, at or above the floor (section 8).

### 4.3 The stops, in order

1. **The user's STOP on the twin**, phone A in hand during every run, the
   twin at the LAN address (check 5). The driver's runs are autonomous rank
   (`brain`), so a person's STOP latches them out on the server until the
   user resumes (3.84), and the user's D-pad overrides them at any moment.
2. **The driver's own hold abort** (section 5): measured wheel speed under
   25 % of the setpoint for 1.0 s, or `/health` `wheel_hold` reporting a
   hold, and it sends `/stop`. A standing `/wheels` command has **no** stall
   rule in the server: 3.35's is for verbs (`VERB_STALL_S` 0.6 s), and the
   wheel loop's hold record (`robot/hold_run.py`) records, never decides.
   Without the abort, a wheel held at a lip would push until the run's cap
   (3.230 E3: "a stalled motor can brown the board out"; a push against a
   hold at most 1.0 s).
3. **The robot server's own safety**, unchanged: the scan and corridor
   vetoes (3.18), the pivot guard (3.19), no motion without fresh wheel
   feedback (3.34), 3.35's stall rule for the `/action` presses, the tilt
   guard (3.247), the battery ladder (3.137).
4. **Ctrl-C in the driver's pane** sends `/stop` and exits; a driver that
   dies any other way stops the wheels within 1.0 s plus 0.2 s (the
   watchdog, B3.1, and the heartbeat, 3.216; check 5b).
5. **From the laptop**, a line kept ready to paste:
   `curl -s -X POST -H "x-app-secret: $LOCAL_SECRET" -H "x-driver: twin-dpad" http://<jetson address>:8000/stop`
   (`LOCAL_SECRET` from `~/.vision-picar-local-secrets`; a person's stop,
   so it latches the driver out too).
6. **The Rover's power switch**, last. **Never lift a driving Rover:**
   the driver keeps posting, the server keeps the standing command, and a
   lifted Rover's wheels spin free in the hands (that is no stall).

**Rules for the day:**

* Nobody else, child or pet in the room during runs.
* **No drop is driven.** No edge over 2 cm. Every station's far end, plus
  the longest travel its runs' time caps allow (section 5), at least 1.5 m
  from any stair top (3.315 C5 judges drops in the simulator). The Rover
  runs without the OAK-D drop guard (no `--with-kit`) except in record
  mode, which requires it armed, and the tilt guard is a last line for
  slow speeds, not a cliff sensor (its docstring).
* **The tilt guard stays armed** unless 3.331.G has landed and day 3
  starts with `--tilt-record`. A trip backs the Rover off 0.15 m and holds
  it; the user presses **Clear** on the twin's banner, the driver records
  `tilt` and waits for the guard to read clear before the next run. The
  driver never clears it.
* **With `--tilt-record` (G):** a dip under the 2.0 cm hard limit is logged
  as a would-be trip and the run goes on; at or over 2.0 cm the guard trips
  exactly as above. The twin and `/health` say "recording". The driver
  aborts a run at its third would-be trip (3.331.C10; until C's driver
  exists, record mode is used only in by-hand runs with the user holding
  STOP). A server restart, reboot or putback ends record mode, and the
  twin's header line then reads "Edge test off" (3.390; it shows on,
  paused or off on every tab, and a toast says when it ended). To record
  again after a restart, without a putback: `python -m tools.rover.test_day
  restart --tilt-record` (3.390) restarts picar-stack with the day's keys
  and a fresh token, refused as `board --tilt-record` is; `restart` alone
  comes up not recording. **Why the drop guard must be armed**
  (3.331.G's sim rows, an idealized depth model): on 14 drop edges and
  stairs, with the drop guard off, no tilt guard lets 14 fall, dev's tilt
  guard 9, record mode 14 (a 2.0 cm dip at a real drop comes after the
  centre of mass is over it); with the drop guard on, 0 of 14 fall in all
  three. **Open risks for these days**, unmeasured on the Rover: (a) the
  OAK-D's drop block (missing floor reads as a drop) false-stops on glossy
  floor in daylight -- the reason `--attended` exists -- so hardwood runs
  may stop on it; (b) the kit's other keys come with it; (c) whether the
  drop block fires at the 0.6-2 cm rug and shag edges D4 measures. Day 1's
  OAK-D check (section 8) looks at (a) and (c) before any record-mode run.
* **The board (D6):** the deck's raised edge sits at the top plate's
  height (3.290's photo), where the D500 (window 0.120 m off the floor,
  xacro `laser_z`) and the pan-tilt camera (lens ~0.210 m) stand.
  * **Go/no-go from the static sheet:** if the deck's raised edge at rest
    or rocked over lies between the top plate's height and the camera
    lens's, approach P is run only with a strip of foam (its thickness
    recorded) taped on the deck's edge.
  * Each approach starts with two short presses (0.05 and 0.10 m of
    travel at 0.1 m/s) before the full 0.30 m.
  * Each approach runs slowest first; if at 0.1 m/s the deck's edge
    reaches the lidar or the camera, the faster speeds on that approach
    are skipped and recorded, not run.
* **The load (D8)** is strapped down, centred behind the D500 and lower
  than its window; its position on the plate is measured.
* **A battery break is a charge** (section 8; no spare cells): the Rover
  parked on its charger with the stack up, as on 12-01, the board lock
  held. Nobody pulls cells under a live stack.
* A STOP ends the run; the run is recorded with why, and redone only if
  the user says so.
* Any board reboot (`board_reboots` rising), smell, noise or heat: STOP,
  record, and the session pauses until the cause is named.

## 5. The driver and the commands

The scripted driver is 3.331.C, `tools/rover/contact_runs.py`, built
before the day; this section is its specification. It runs **on the
Jetson** (one clock with the robot server and the frame log), in tmux, so a
dropped laptop link does not cut a run's record:

```bash
ssh -t picar-jetson 'tmux new -A -s d3331'
# then, in the service checkout test_day bundled, with the stack's Python:
python -m tools.rover.contact_runs --block B1 --out ~/runs-3331/<YYYYMMDD>/
```

Per run it prints the run's name (e.g. `D1 HW 0.30 r3`) and where to put
the Rover; waits for **Enter** (`s` skips, `n` adds a note, `q` ends the
block); checks the battery against the floor, the tilt guard clear, no
person's stop latched, `/wheels` and `/scan` usable, the frame log growing;
counts down 3 s (time to take up STOP); drives; records; and prints the
run's wheel numbers. **Its hold abort:** in every `/wheels` run, measured
wheel speed under 25 % of the setpoint for 1.0 s (`robot/hold_run.py`'s
`HOLD_RATIO` and `HOLD_S`), or a hold in `/health`'s `wheel_hold`, ends
the run with `/stop`, recorded as "held, aborted at t". **Ctrl-C** sends
`/stop` before it exits. Every `/wheels` answer's `applied` and `clamped`
fields are logged; a run whose applied speed fell below its nominal speed
(a vet slowed it) is flagged, never silently kept. It
calls only `POST /wheels`, `POST /action`, `POST /stop`,
`POST /autonomy/resume` (after the user types `yes`) and GET routes; every
move is vetted by `robot/safety.py` (rule 4). Driver name `brain`
(section 3.331's finding 3). `/wheels` is re-posted every 0.2 s (the
watchdog is 1.0 s). Wheel rates are v / 0.040 m (the wheel radius).

| Run type | Used by | Command | Ends | Cap |
|---|---|---|---|---|
| **stop** | D1, D8 | `POST /wheels` both wheels at v | `/odometry` 1.00 m past the start (0.60 m on a short rug, recorded), then `POST /stop` (3.236.B step 3; `/action STOP` is the same call). Logged at the stop's send: the measured wheel speeds (the stop distance belongs to that speed, not the setpoint). Rest: both measured wheel speeds under 0.005 m/s for three frames | 1.2 x 1.0 / v + 1 s |
| **drift** | D3 | `/wheels` both at 0.2 m/s (5.0 rad/s) | 2.00 m by odometry, then `/stop` | 13 s |
| **pivot** | D2 | `/wheels` at -w and +w (left turn), w = 2.5 or 5.0 rad/s (0.1 or 0.2 m/s at the tyre) | the wheel odometry's heading reaches the angle (the fork's 0.1 mm odometers), then `/stop`; the angle less the coast `pivot_coast_s` allows for (3.401: the fake's figure on the fakes only; the board's unset until 3.401.B, so none on the Rover). **Only if the flash failed** (stock, amendment 1): by time, the rate held for angle x 0.172 / (2 v); the wheel angle is the board's `L`/`R` speeds integrated over the frames, checked against the end odometers (within one count, 6.7 degrees) | 1.2 x angle time + 1 s |
| **edge** | D4, C5, D8 | `/wheels` both at v (negative for C5's reverse) from the 0.30 m mark | 0.60 m of wheel travel, the hold abort, a server stop (tilt, veto) or the cap, then `/stop` | 1.2 x 0.60 / v + 1 s |
| **press** | E0, D6, D8 | `POST /action FORWARD`, `speed` 50 (0.30 m/s, the D-pad's), 33 (0.20) or 17 (0.10), `duration` for 0.30 m of travel (the D-pad's press; checked on the fakes in 3.331.C); E0's creep: `speed` 5 (0.03 m/s, explore's CREEP, 3.230.A) for 3 s | the verb's end, or a server stop | the verb's own |

During every run the driver also polls, on the Jetson: `/odometry` and
`/wheels` at 20 Hz, `/scan` at 10 Hz (summarised: the nearest return
within 30 degrees of ahead; whole scans only in D6), `/health` at 2 Hz
(`tilt`, `wheel_hold`, `last_stop_reason`, feedback), `/battery` at rest
before each run.

**Caps and lanes.** A time cap is 1.2 x the run's nominal time plus 1 s,
so a run whose odometry stopped advancing cannot leave its lane: the
longest cap travel is 1.7 m for a stop run at 0.5 m/s and 2.6 m for a
drift run, inside the 3.0 m lane and its 1.5 m run-out. (If wheel feedback
itself goes stale, 3.34 stops the wheels first.)

**Without 3.331.C** (it has not landed): D-pad presses by hand only
(0.30 m/s, the press), so only E0, D6 at 0.3 m/s and the static
measurements can run; the rest waits for the driver (section 9).

## 6. What is logged

| Record | Where (board) | What | Copied to (desktop) |
|---|---|---|---|
| Frame log (3.331.B) | `<board home>/runs-3331/frames-<start>.jsonl` | every motor-board frame (odometers, the fork's 0.1 mm odometers and timestamp, wheel speeds, IMU `ax..gz`, volts) and every command sent, with monotonic and wall time | `~/picar-rover-3329/<date>/board/` |
| Driver log (3.331.C) | `~/runs-3331/<date>/<block>.jsonl` | per run: name, condition, station, floor, edge and its height, angle, speed, load, run-up, battery at rest, `track_scrub` and `fork_firmware`, monotonic times (start, onset, stop sent, rest), measured wheel speeds at the stop's send, each `/wheels` answer's `applied` and `clamped`, outcome (section 7's classes), the user's note; the polls above | the same |
| Robot server log | `~/.vision-picar-tunnel.log` (`picar-stack`, INFO) | refusals and vetoes, `hold` lines (3.230.C1: setpoint, delivered, measured speed, clearance), tilt trips and clears, stalls, the person's stops | the same |
| Videos | the phones | section 3.4 | `~/picar-rover-3329/<date>/video/` |
| Static sheet | paper, then typed | D7, D5's pile, D6's board, the edges' heights, the stations' sizes, camera heights | `evaluations/mujoco-3329/rover/<date>/static.md` (committed: no poses, no plan of the house) |

Committed after the day: the static sheet, the per-run numbers derived
from the logs and videos (no scans, no poses in the house, no video), and
the session's notes. Scans, poses and video stay on the desktop (CLAUDE.md
section 6: a home's floor plan is never committed or uploaded unasked).

## 7. The runs, condition by condition

Five runs a condition unless said (3.329.D). Speeds in m/s. Floors: HW
hardwood, RUG the low rug, SHAG the shag rug.

### D7. The Rover itself (stands alone: the user, this weekend, on the current unit)

**Decided** (the user, 2026-12-04, "Yes, D7 only"): D7 is measured on the
current unit this weekend, before it goes back; the replacement gets a
re-weigh (below). This page needs nothing else in the run-book: no motor
board, no stack, no code, no laptop. About 20 minutes (the per-axle loads
are 5 of them).

**Only what the URDF cannot give** (the orchestrator, under the user's
approval, 2026-12-04). `service/slam/src/picar_description/urdf/picar.urdf.xacro`
has no `<inertial>` at all, and 3.329.A1's 3.2 kg was a uniform box assumed
for the bake-off. So:
* **Mass:** not in the URDF. Taken with the Jetson, battery, D500 and
  camera on.
* **Centre of mass, x and y:** not in the URDF (no `<inertial>`).
* **Per-axle loads:** not in the URDF, and now the deciding number. A
  rebuild of the Rover from its CAD (3.92 kg, the middle wheels free, the
  centre of mass 0.5 mm behind the middle axle) high-centred on a rigid
  6 mm rug edge in both MuJoCo and Drake, where the real Rover crossed 7
  of 7 (3.230; the orchestrator, 2026-12-04). How the weight splits
  between the front, middle and rear wheels decides whether a chassis
  high-centres, and the CAD's split is unmeasured.
* **Loaded tyre diameter:** the URDF's `wheel_radius` (0.040) is the BOM's
  80 mm nominal; the rubber under the Rover's weight is smaller.
* **The top plate's height:** the URDF's `deck_height` (0.040) is a
  `[PLACEHOLDER]`.

Taken from the xacro, not measured here: the track (`wheel_separation`,
0.172, BOM), the axle positions (`axle_x` and the +/-0.0855 m in its
comment, CAD), and the D500's height (`laser_z`, 0.080 above `base_link`,
0.120 m off the floor, CAD). Not asked by 3.329.D: the height of the centre
of mass.

**Tools.** A kitchen scale that reads to 5 kg or more in 1 g steps (else a
bathroom scale: weigh yourself holding the Rover, then without, and write
"bathroom" beside the mass). Digital calipers. A tape measure or ruler. A
rigid flat board larger than the Rover (a shelf or a large chopping board).
A round dowel or broom handle. A pencil. A set square, or a book's corner.
For the axle loads: a stiff strip (a ruler or a thin board) about 30 cm
long to lay across the scale, and books with card shims stacked to the
scale-plus-strip height within 1 mm (checked with the calipers or a
straight edge), enough for two wheels on each of two stacks.

**The Rover as it drives.** The battery in. The Jetson, the D500, the
OAK-D, the pan-tilt camera and every cable fitted as on 12-02. The pan-tilt
centred. Switched **off** (nothing here moves). On a hard, level floor.

**Steps.**

1. **Mass.** Weigh it three times, lifting it off and back each time.
1b. **Per-axle loads.** Lay the strip across the scale and tare it. Put one
   axle's two wheels on the strip, and the other four wheels on the stacks,
   the Rover level. Read the scale. Do it for the front, middle and rear
   axles in turn, once each. The three readings should add up to the mass
   within 1 %; if not, the stacks are not level with the strip, so adjust
   the shims and repeat.
2. **The centre of mass along the Rover (x).**
   * Balance the empty board on the dowel, and draw the balance line
     across the board.
   * Put the dowel under that line, the board low on the floor with a
     folded towel under each end, so a tip drops the Rover a few cm onto
     cloth. Set the Rover on the board, its length square to the dowel,
     wheels on the board.
   * Slide the Rover along the board until board and Rover balance. The
     Rover's centre of mass is now over the line.
   * With the set square, mark on the board below the middle wheels' hub
     centre, and measure from the line to that mark in mm. Write it **+**
     if the line is ahead of the middle hub (towards the nose), **-** if
     behind.
   * Three times, re-placing the Rover each time.
3. **The centre of mass across (y).** The same with the Rover turned 90
   degrees (its length along the dowel). Measure from the line to the
   chassis' centreline: half-way between the two middle tyres' outer
   faces. **+** if the line is to the Rover's left. Three times.
4. **Loaded tyre diameter.** On the floor, with the calipers, the height
   of each wheel's hub centre (the axle bolt's centre) above the floor, all
   six wheels. Twice that is the loaded diameter.
5. **The top plate's height.** The top face of the top plate above the
   floor, at the front and at the rear.

**The table to fill in** (mm unless said):

| Item | Reading 1 | Reading 2 | Reading 3 |
|---|---|---|---|
| Mass (g; kitchen or bathroom?) | | | |
| CoM x: line to middle hub (+ ahead) | | | |
| CoM y: line to centreline (+ left) | | | |
| Axle loads (g): front / middle / rear | | | -- |

| Wheel | Hub height left | Hub height right |
|---|---|---|
| Front | | |
| Middle | | |
| Rear | | |

| Top plate's top face | Front | Rear |
|---|---|---|
| Height above the floor | | |

Battery in: yes / no. Pan-tilt centred: yes / no. Date: ____. Anything
fitted that is not on the 12-02 Rover: ____.

**Where the numbers go.** Paste the filled table to the physics-sim
orchestrator's session. It is committed as
`evaluations/mujoco-3329/rover/D7-<YYYYMMDD>.md`, the unit named "the
first Rover, returned 2026-12-05". **[engine]** The contact body's model
(3.329.A's, on whichever engine is chosen) takes the mass, the axle
loads, the centre of mass, the loaded radius and the plate height from it
in place
of its assumptions and `[PLACEHOLDER]`s.

**On the replacement (5 minutes, on day 1):** the mass, three
times. If its mean differs from this unit's by more than 2 % (a different
battery, a part not moved over), the whole of D7 is taken again on the
replacement, and the replacement's numbers are the ones E fits.

### D1. Braking (3.73 measurement 1; 3.236.B criteria 1-3)

`stop` runs at 0.1, 0.2, 0.3, 0.4, 0.5 on HW-lane and RUG-lane: 10
conditions, 50 runs. The stop distance is from the stop's send (the frame
log's first zero command) to rest, read on the video (3.329) and on the
wheels (3.236.B's ground truth, cross-checked by the tape). 3.236.B's bands
are 0.2-0.5; 0.1 is 3.329's.

### D2. Pivot scrub (3.73 measurement 2)

`pivot` runs of 45, 90 and 180 degrees at w 2.5 and 5.0 rad/s on HW, RUG
and SHAG at PIVOT: 18 conditions, 90 runs. The angle from the video
against the wheel angle gives `track_scrub`. The wheel angle is the
fork's odometers (0.07 degrees a count). Only if the flash failed (stock,
amendment 1): the integrated speeds, and a run whose speeds and end
odometers disagree by more than a count takes the odometers' angle with its
6.7 degree band (15 % of a 45 degree pivot). E1's 8 % is judged on the
video angle as 3.329 wrote it, with that band noted where it is larger.

### D3. Drift (3.73 measurement 3)

`drift` runs on HW, RUG and SHAG: 3 conditions, 15 runs. The lateral
offset and heading change at the end, from the video. A shag rug shorter
than 2.3 m takes as much as fits, recorded.

### D4. Edges (3.230 E0's physics, 3.315 C5)

At EDGE-M, -R, -S and -T: each height first, with calipers, at three
points along the edge where the runs cross (min and max recorded), its
profile (hard, bevelled, soft) and a ruler photo. Then `edge` runs at 0,
30 and 60 degrees (one wheel first at 30 and 60), at 0.05, 0.1, 0.2 and
0.3: per edge 12 conditions, 60 runs. Per run: held or crossed (all wheels
over, from the video), the time held, wheel travel against video travel,
pitch and roll from the frame log, any tilt trip or hold line.

**The held-out edge (D8)** is chosen at set-up by a rule written now:
sort the four edges by measured height; hold out the second highest,
unless it is M (M carries E0 and 3.230's E), then the second lowest. Its
runs are never fitted (C5's runs on it included). So D4's fitted grid is
three edges, 36 conditions, 180 runs; the held-out edge runs D8's part.

**Outcome classes, written now** (one per run, from the video and the
logs): **crossed** (all wheels over); **held** (the hold abort fired: no
progress for 1.0 s; "held" includes a run that would have crossed after
longer, which 3.230 E3's 1.0 s bar forbids); **tripped** (the tilt guard
stopped it, recorded with which wheels were over the edge); **stopped
short** (a veto); **person stop**. Under G's record mode, a would-be trip
is logged beside the run's class and does not set it; "tripped" then means
the 2.0 cm hard limit. With the guard armed (the default), a
trip is an outcome of the stack, not a lost run. The contact body,
whichever engine it is built on, runs behind the same robot server and the
same guard (3.329's "What stays": rule 4), so it must predict trips too. E's "the same outcome in 4 of
5" is read over these classes. A run with a person's stop is redone, not
scored. A tripped run costs about 15 s more (the 0.15 m back-off, then
Clear), in section 8's edge-run time.

Split for the order (section 8): **D4-core** = the three fitted edges at
0 and 30 degrees, 0.1 and 0.3 (12 conditions, 60 runs); **D4-rest** = the
other 24 conditions (120 runs, of which C5's block already runs the 0.2
square ones on its fitted edges).

### E0 (3.230's E, carried; at EDGE-M only)

`press` runs at the doormat, the stack as it is (3.230's keys off: E0 is
"measure before anything is switched on"): 5 square from the edge (0 m), 5
at 30 degrees from the edge, 5 square from 0.15 m (the run-up), each at
`speed` 50; then 5 square creeps at `speed` 5 (3.230.A's "a push at
0.03 m/s and at a higher speed"). Per press: the server's hold line
(setpoint, delivered, measured speed), the travel, the lowest battery
volts; held or crossed. E0's rule ("the climb is tried in E2 only if a
push at the climb's speed crosses in at least 4 of 5") is judged in 3.230
from these.

### C5 (3.315, carried; at EDGE-S, -R, -T)

3.315's C5 names the shag rug's edge (S), a carpet edge (R, the low rug)
and a tile lip (T). Per edge 5 `edge` runs forward and 5 reversing,
square, at 0.2 (the Survey's nav2 cap, 3.44). Tilt trips counted, each
with the IMU trace around it. C5's bar (0 trips) is for 3.315's new guard,
which does not exist yet (3.315.A parked on 3.222): these runs record
dev's trips (or the would-be trips under 3.331.G) and keep the IMU traces
so any later guard can be replayed against them, as 3.315.B did with the
12-01 and 12-02 logs.

### D5. Shag (static and runs)

* Static at SHAG (and, cheaply, at RUG): the pile's height (calipers'
  depth gauge from the backing) at three places; the 1 kg weight on the
  4 cm card, how far it sinks below the pile beside it, three places.
* `drift`-type runs of 1.0 m at 0.1 and 0.3 on the pile: 2 conditions,
  10 runs; slip as wheel travel against video travel. D2's SHAG pivots are
  D5's pivots.

### D6. The balance board (3.290.A criterion 1)

* Static: length, width, the deck's height at each end at rest, the
  fulcrum's height, the deck's thickness, its mass (kitchen scale), the
  rocking radius (the underside's chord c and sagitta s with the tape:
  r = c^2 / 8s + s / 2), and the deck's height at each end rocked fully
  over.
* Approaches, the board put back on its outline after every run, the
  Rover's start mark 0.10 m off: **P**, the 12-02 photo's (the near edge
  raised, the Rover going under it; the user confirms by the photo which
  side that is, written in the log), and **Q**, square into the board's
  end that rests on the floor.
* First, per approach, the two short presses of section 4.3's board rule
  (0.05 and 0.10 m at 0.1 m/s).
* `press` runs at `speed` 17, 33, 50 (0.1, 0.2, 0.3), slowest first, P
  and Q, on HW then RUG: 12 conditions. **5 runs each, 60 runs**, not
  3.329.D's 3: E1 and E3 judge outcomes "in at least 4 of 5", which 3
  runs cannot give (the orchestrator links this at merge). Per run:
  whether it rocks, whether the deck ends over the top plate and by how
  much (the side video), wheels stalled or slipping (frame log against
  video), pitch and roll, the scan's nearest return ahead through the run,
  any veto that stopped the Rover short.

### D8. Held out, never fitted

| Part | Runs | Count |
|---|---|---|
| D1 at 0.35 (8.75 rad/s), HW and RUG | 5 each | 10 |
| D1 with the 0.5 kg load, every speed, HW and RUG, once | 1 each | 10 |
| D4 with the load: each fitted edge, square, 0.1 and 0.3, once | 1 each | 6 |
| D4 at the held-out edge: 0 and 30 degrees, 0.1 and 0.3 (E3 needs 4 of 5) | 5 each | 20 |
| D6 from a third approach: 45 degrees to the board's long side, `speed` 33, HW (E3 needs 4 of 5) | 5 | 5 |
| D2 with the load: each angle and wheel speed, HW, RUG and SHAG, once (3.73 m4: "the same three") | 1 each | 18 |
| D2 at w 3.75 rad/s (0.15 m/s, between the fitted speeds), each angle, HW, RUG and SHAG, once | 1 each | 9 |
| D3 with the load, HW, RUG and SHAG, once | 1 each | 3 |

"Once" is read as one run per condition, as 3.73's measurement 4 says
("the same three, once, with a 0.5 kg load"). The three D2 and D3 rows go
beyond 3.329's D8 text: 3.73's measurement 4 held out pivots and drift too,
and E2's simple alternative ("one scrub factor per floor") has nothing
held out to be judged on without them (the orchestrator links this at
merge).

### The 15 % rule

Per condition of stop distance (D1, D8's 0.35) and pivot angle (D2), and
D5's slip ratio: the coefficient of variation of the five runs, from the
video. Over 15 %: re-measured once, then recorded and left out of E (3.73's
rule, widened by 3.329). Outcomes (D4, D6, E0) and D3's offsets (spread
about zero) have no CV; they are counted.

* **"Re-measured once" means five new runs that replace the five** (the
  first five kept as a record, never pooled). If the new five pass, they
  are the condition's; if not, the condition is recorded with both sets and
  left out of E.
* **When.** The driver prints the wheel-based CV after a condition's fifth
  run as an early warning; a condition over 15 % on the wheels is re-run
  at the end of its block while the station is laid. The video's CV, read
  after the day, decides. A condition that fails on the video alone is
  re-run on a later day, with that day's battery and station state
  recorded beside it.
* **The instrument.** The video reads to about 2 mm; a 0.1 m/s stop of a
  few cm can fail 15 % on that alone. Its resolution is recorded beside the
  CV, and the rule is applied as written, not re-scoped.
* **Time.** Each day's budget carries a 10 % re-run allowance (section 8).

## 8. The order and the time

**The battery sets the day, not the clock.** Full is 12.2 V at rest
(the user, 2026-12-01). The floor is **11.2 V at rest**
(`[PLACEHOLDER]` until 3.137.E): 3.73's "above 50 %" read from 3.137's
curve (~0.023 V/min parked, ~101 min from full to Power-off; extrapolated),
with margin. Volts are recorded before each run (3.73). Driving draws more
than parking (~20 W against ~16 W, 3.137), so this run-book plans **about
35 minutes of session a pack**, and less for a pack charged only to
12.0 V. The driver refuses a run below the floor; then **the Rover
charges** on its charger, about 75 minutes (12.0 V after 69 minutes on
12-01), the stack up and the lock held. The static measurements, the video
copy and the next station's tape fill the break. **No spare cells** (the
user, 2026-12-04, P9): the figures below are the charging plan. (A spare
set would have saved about 11 h over days 1-3 at about 12 minutes a swap;
not taken.)

**Per-run times are estimates**, corrected after B1 from the driver's real
times: a stop or drift run 50 s with the Rover carried back, a pivot 25 s,
a shag straight 45 s, an edge run or press 50 s (a trip's back-off and
Clear included, with the guard armed), a board run 75 s with the board put
back. Each station change adds ~5 minutes (cameras, markers, the 1.000 m
calibration); fitting or removing the load, 2 minutes. **Each day carries
a 10 % re-run allowance** (section 7's 15 % rule). Days 1-3b carry
everything E and the carried sections need; day 4 is optional. Each day
starts with the Rover charged overnight, the stack up and section 4.2's
checks, and ends with the put-back.

### Day 1: hardwood (P1 and P2)

| Block | Station | Runs (count) | Minutes |
|---|---|---|---|
| Set-up | charger | P5: the stock image dumped and kept (`tools/rover/dump_firmware.py`), the fork flashed (`firmware/`), ~30 min; stack up, section 4.2's checks, HW-lane laid, cameras, calibration | 90 |
| Static | charger | D7's re-weigh (D7 itself is taken on the first unit, section 7); RUG and SHAG pile heights; D6's board static | 20 |
| B1 | HW-lane | D1 HW (25), D8 0.35 HW (5), D8 loaded D1 HW (5), D3 HW (5), D8 loaded D3 HW (1) | 41 |
| B2 | PIVOT HW, then BOARD HW | D2 HW (30), D8 loaded D2 HW (6), D8 D2 at 0.15 HW (3); the board's short presses (4); D6 HW (30); D8 board at 45 degrees (5) | 76 |
| OAK-D check (for P7) | HW-lane, then a rug and a shag edge | `test_day putback`, then `board --with-kit` (the drop guard armed, the tilt guard armed as always); by hand at 0.1 m/s, the user holding STOP: 3 D-pad presses along HW-lane in daylight, 3 at the rug edge and 3 at the shag edge (0.6-2 cm); for each, whether the drop block refused (`/health` `depth`, the server log's refusals) and where. Written in the run log; record mode on days 3a and 3b waits on it being read (the orchestrator, the user) | 25 |
| Put back | desktop | copy logs and videos, `test_day putback` | 15 |

142 minutes of runs with the OAK-D check (its own `putback` and
`board --with-kit` inside its 25), 156 with the allowance. About **8.2 h**
(three charges, the static block inside the first). If the flash is done on an
earlier day, 30 minutes less.

### Day 2: the rug (P1 and P2)

| Block | Station | Runs (count) | Minutes |
|---|---|---|---|
| Set-up | charger | stack up, checks, RUG-lane laid, cameras, calibration | 45 |
| B3 | RUG-lane | D1 RUG (25), D8 0.35 RUG (5), D8 loaded D1 RUG (5), D3 RUG (5), D8 loaded D3 RUG (1) | 41 |
| B4 | PIVOT RUG, then BOARD RUG | D2 RUG (30), D8 loaded D2 RUG (6), D8 D2 at 0.15 RUG (3); the board's short presses (4); D6 RUG (30) | 70 |
| Put back | desktop | as day 1 | 15 |

111 minutes of runs, 122 with the allowance. About **6.8 h** (three
charges).

### Days 3a and 3b: the edges and the shag (P1 and P2)

One day of edges and shag would be about 10.5 h on charges, so it is two.

| Day | Block | Station | Runs (count) | Minutes |
|---|---|---|---|---|
| 3a | Set-up | charger | stack up (with 3.331.G's `--tilt-record` once it has landed; it needs P6), checks; the four edges measured; the held-out edge chosen by section 7's rule; D5 static | 45 |
| 3a | B5 | EDGE-M | E0 (20 presses), D4-core M (20), D8 loaded D4 M (2) | 42 |
| 3a | B6 | EDGE-R, EDGE-S | per edge: D4-core, or D8's held-out edge (20); C5 (10); D8 loaded D4 if fitted (2) | 67 |
| 3a | Put back | desktop | as day 1 | 15 |
| 3b | Set-up | charger | stack up, checks | 30 |
| 3b | B7 | EDGE-T, then SHAG | EDGE-T as in B6 (30-32); D2 SHAG (30), D8 loaded D2 SHAG (6), D8 D2 at 0.15 SHAG (3), D3 SHAG (5), D8 loaded D3 SHAG (1), D5 runs (10) | 70 |
| 3b | Put back | desktop | as day 1 | 15 |

Day 3a: 109 minutes of runs, 120 with the allowance, about **6.8 h**
(three charges). Day 3b: 70, 77 with the allowance, about **4.5 h** (two
charges).

### Day 4 (only if wanted): the rest (P3)

| Block | Runs | Minutes |
|---|---|---|
| Set-up | stack up, checks | 30 |
| B8-B9 | D4-rest on the three fitted edges (22 conditions, 110 runs; three stations) | 107 |
| B10 | 3.290.A's depth block (section 9's X1): `test_day putback`, then `board --with-kit --attended` (the drop guard OFF, its banner's 0.2 m/s), the lock re-held; presses at `speed` 17 and 33 at P and Q on HW (4) | 20 |
| Put back | | 15 |

127 minutes of runs, 140 with the allowance. About **6.8 h** (three
charges).

**Total:** about 8.9 h of runs (534 minutes; 9.8 h with the allowances).
Days 1, 2, 3a and 3b (everything E needs to fit and judge, and all five
carried sections' runs): about **25.8 h** of the user's time over four
visits, most of it charging breaks. With day 4: about 32.6 h.

## 9. What to drop first

If time or battery runs short, drop from the top of this list; a dropped
condition is recorded as not run, and E flags it (3.329's Terms), never
fits around it.

1. **X1, 3.290.A's depth block** (the OAK-D's depth at the board's edge):
   a restart with the kit and the drop guard off, at 0.2 m/s at most, so
   two of 3.290's three speeds; 3.290.A's criterion 1 is otherwise served
   by D6. Never with 3.331.G's record mode on (`test_day` refuses the
   two together).
2. **D4-rest's 60 degree runs** (one wheel first, steepest).
3. **D4-rest's 0.05 and 0.2 runs** at 0 and 30 degrees (C5's 0.2 square
   runs stay: they are in C5's block).
4. **D8's loaded D4 runs** (6 runs; E2 still has the loaded D1 runs).
5. **D6 on the rug** (B4's 30 runs and its short presses): D6 on hardwood
   is 3.290's floor.
6. **D3 drift** on any floor (a cross-check on the encoders, R5, not a
   fitted quantity).
7. **The side camera** (device C), if there is no third device.

Never dropped, because E cannot fit or judge without them, another
section's criterion rests on them, or they are one of the four problems
3.329 was opened for: D7; D1 on both floors (3.236.B); D2 on all three
floors and D5 (shag); D4-core; E0; C5; D6 on hardwood at P and Q; D8
except its loaded D4 runs.

**Without the driver (3.331.C):** the static measurements, E0 (the D-pad's
press is E0's own command), D6 at 0.3 m/s only, and C5 forward by D-pad
presses can run by hand, each logged by the frame log; nothing else, since
the speeds and the stop rules need the driver.

## 10. What each run also serves

| Runs | 3.329 | 3.73 | 3.236.B | 3.230 E0 | 3.315 C5 | 3.290.A |
|---|---|---|---|---|---|---|
| D1 HW, RUG at 0.2-0.5 | D1, fit | m1 | criteria 1-3 (bands 0.2-0.5, 5 runs each, both floors; distance from the stop's send to rest; its 10th percentile, its formula check and the 20 cm band are computed in 3.236) | | | |
| D1 at 0.1 | D1, fit | m1 | | | | |
| D2 | D2, fit | m2 (`track_scrub`) | | | | |
| D3 | D3, fit | m3 | | | | |
| D4-core, D4-rest | D4, fit | | | the mat's physics at M (held or crossed by speed) | the 0.2 square forward runs on S, R, T | |
| E0 block | D4's M outcomes, fit | | | **E0** (square, 30 degrees, run-up, creep) | | |
| C5 block | D4, fit (not on the held-out edge) | | | | **C5** (5 forward, 5 reversing per edge; trips and IMU traces) | |
| D5 | D5, fit | | | | | |
| D6 HW, RUG | D6, fit | | | | | **criterion 1**: per press, stall or slip, tilt, the scan's range, wheel travel against video travel (for SLAM's: finding 2) |
| D7 | D7, the model | the mass for the fit | | | | |
| D8 | E2, E3 (never fitted) | m4 (load, 0.35) | | | | |
| X1 (P3) | | | | | | criterion 1's OAK-D depth at the edge |

Not served by this session, said plainly: 3.290.A's "SLAM's travel"
(no ROS today; video travel instead), 3.290.A's OAK-D depth unless X1 runs,
3.315 C5's verdict (its guard is not built), 3.230's E1-E4 (they need
3.230's keys on and a survey), and 3.236.C.

## 11. After the session

1. On the desktop: copy the board's `~/runs-3331/` and
   `~/.vision-picar-tunnel.log` and the phones' videos into
   `~/picar-rover-3329/<YYYYMMDD>/`; rename the videos (section 3.4); check
   every block's log names its videos.
2. `python -m tools.rover.test_day putback` (ends "OK: the board is back
   as found"); the lock is released by it.
3. Type the static sheet into `evaluations/mujoco-3329/rover/<date>/static.md`.
4. 3.329.D's session reads the logs and videos (3.331.V) into per-run
   tables under `evaluations/mujoco-3329/rover/<date>/`: the 15 % rule per
   condition, the re-run list for the next session, D's criterion per
   condition. 3.236.B's numbers go to 3.236's file, 3.230's E0 to 3.230's,
   3.315's C5 crossings to 3.315's, 3.290.A's records to 3.290's (each by
   whoever merges, CLAUDE.md 3b).

---

## 12. The checklist (print this page)

**Before:** P1 board in, serial heard · P2 stock app off · P3 lidar
verified · P4 driver and frame log on the board's revision · P5 fork flashed (stock only if it failed: pivots by time) ·
P6 IMU axes? ___ · P7 tilt record mode (needs P6)? ___ · P9 no spares (charging breaks)

**Have:** phone A (twin, STOP) · phone B + overhead mount · device C + low
mount · laptop (ssh to the Jetson) · tape measure · calipers · kitchen and
bathroom scales · level app · dowel · 1 kg weight + 4 cm card · 0.5 kg
load + strap · painter's tape + pen · six markers · charger (+ cells)

**Lay:** stations chosen, 1.5 m from stairs · lanes 3.0 x 0.8 m, 1.5 m
clear past the end · start lines, 10 cm ticks, stop-zone grid · floor
markers 0-3 on a measured rectangle · Rover markers 10 and 11 · edge
approach lines 0/30/60 with 0.30 m marks (+ 0 m and 0.15 m on M, + far-side
marks on S, R, T) · board outline, P and Q marks

**Start (desktop):** `test_day board --check` with the four keys, then
`board` · check: stock app off · lock ours · `/wheels` usable, frames ~20
Hz, `imu_frames` rising, `fork_firmware` true (false: the flash failed,
stock rules), `track_scrub` ___ · frame log growing, IMU and command lines
in it · `/scan` 10 Hz · axes (if needed) · twin at the LAN address · STOP
test latched, resumed by `yes`, tap to stop ___ s (bar 0.5) · driver
killed: wheels zero in ___ s (bar 1.2) · battery ___ V (floor 11.2)

**Every run:** Rover on its mark · lane clear, nobody in the room ·
cameras recording · Enter · take STOP in the countdown · watch · STOP if
anything is wrong · note anything odd (`n`)

**Stops, in order:** twin STOP (LAN address) · Ctrl-C in the driver's
pane · the laptop's `curl .../stop` line · the power switch. **Never lift
a driving Rover** (its wheels spin free in your hands)

**Stop at once for:** contact with anything not in the test · the deck's
edge at the lidar or camera (skip that approach's faster speeds) · a board
reboot · smell, noise, heat · anyone entering the lane

**Tilt trip:** the Rover backs 0.15 m and holds · press Clear on the
twin · the driver waits, then goes on

**Battery under 11.2 V:** the Rover on its charger, stack up, ~75 min
(do the static sheet, copy video, tape the next station) · unplug · check
`/battery` · go on with the same table

**Order:** Day 1: set-up (dump stock, flash the fork, confirm
`fork_firmware`) · static (D7 re-weigh, piles, board) · B1 HW-lane · B2
pivots HW, then board HW (short presses first) · the OAK-D check (for
P7) · put back. Day 2: B3
RUG-lane · B4 pivots RUG, then board RUG · put back. Day 3a: set-up (edges
measured, held-out edge chosen) · B5 mat (E0 first) · B6 rug and shag
edges · put back. Day 3b: B7 tile, then shag pivots and runs · put
back. Day 4 if wanted:
the rest. Drop first: X1 · 60 degrees · 0.05/0.2 edges · loaded edges ·
board on the rug · drift · side camera

**End:** copy logs and videos to the desktop · `test_day putback` (ends
"OK: the board is back as found") · type the static sheet · switch off
