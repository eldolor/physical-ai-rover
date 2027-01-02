---
kind: engineering
domain: motor-board
status: current
verified: 2026-11-28
parent: docs/motor-board/ARCHITECTURE.md
---

# Motor board -- engineering

This is how the Rover's motor board, its firmware fork, the serial backend
and the fake board are built today. The what and the why are in the
[architecture spec](../../motor-board/ARCHITECTURE.md). The protocol below
was read from the firmware source: `waveshareteam/ugv_base_ros`, directory
ROS_Driver, at commit `2e7df97`. `sim/fake_esp32.py` is the executable
record of that reading, with each rule citing its firmware function.

`HARDWARE-BOM.md` section 4.2 describes a *different* board, the General
Driver (`ugv_base_general`). That board was open-loop in mainType 2 and had
no odometers. Its correction 5 applies to that board only. Do not use its
command table for the Rover.

## Implementation

| File | What it does |
|---|---|
| `robot/hardware_robot.py` | `HardwareRobot(port, sensors=None, baud=115200, track_scrub=1.0, lidar=None, camera=None, command_url=None, gimbal=False, camera_tilt_deg=None, body=None, frame_log=None, set_up_refresh=True)`, a `RobotInterface` backend. 3.451: on the first frame, and on one more than `BOOT_SILENCE_S` after the last, the reader sends `T:136`, the lamps as last asked and the open-loop tilt again (`_restore_set_up()`; a frame that shows a reboot gets the whole `_set_up()` instead, never both); on the serial line it also sends `T:136` and `T:132` every `SET_UP_REFRESH_S` while frames are fresh (`_refresh_if_due()`, `set_up_refresh`). Neither takes `_write_lock` nor sends a wheel command; the lamps go under `_lights_lock`. 3.239: `camera_tilt_deg` (gimbal off only, within `TILT_LIMITS_DEG`, whole degrees; with the gimbal on it raises) is 3.231's open-loop tilt: the set-up (and a reboot's) sends one `T:133` X 0, Y tilt and never `T:4`; frames carry `pan_deg` 0, `tilt_deg` the commanded tilt and `tilt_source: "commanded"` only once that send went out (a refused send is tried again at the next frame read, and until then the frame has no tilt). With `gimbal` (3.220) the set-up also sends `T:4 cmd 2` (the gimbal module type, RAM only) and a centring `T:133`; each look sends one `T:133` (pan +/-`LOOK_PAN_DEG` or 0, clamped to `PAN_LIMIT_DEG`, tilt `LOOK_TILT_DEG` clamped to `TILT_LIMITS_DEG`, whole degrees) under `_write_lock`, whatever the feedback says; with the wheels at rest it then waits until the camera is settled or faulted (at most `PAN_SETTLE_TIMEOUT_S` + `FEEDBACK_STALE_S`), never while they turn (the server holds `motion_lock` over a verb). It answers `pan` (None if the line refused the command), `goal_pan_deg`, the measured `pan_deg`/`tilt_deg`, `settled`, `fault`, and a `gimbal_unmeasured` reason with no measured angle. The reader keeps `pan`/`tilt` from each frame (times `PAN_SIGN`), and re-sends `T:4` when fresh frames have carried no angle for `GIMBAL_MODULE_RESEND_S` (a reboot the odometers did not show). `gimbal_status()` (and `feedback_status()['gimbal']`) give the measured angle only from a frame within `FEEDBACK_STALE_S` and with no fault, else `None`; a fresh measured pan not within `PAN_SETTLED_DEG` of the goal after `PAN_SETTLE_TIMEOUT_S` is a fault until a goal is reached or a new one sent (the tilt is reported, not judged). `get_camera_frame()` overwrites the frame's `pan_deg`/`tilt_deg` with the measured ones, and raises when the pan is unknown (a 503 at `/frame`): every consumer reads a missing pan as dead ahead. 3.220.C: every look verb and the set-up send tilt `LOOK_TILT_DEG` (level: the brain's peeks assume it); a pan step (`look_step`) keeps the tilt goal; `tilt_step(degrees)` adds to the last tilt goal (the tilt is never judged, so no measured offset is folded in), clamps to `TILT_LIMITS_DEG`, and re-sends the pan goal as it stands without touching its judgement (goal time, reached, fault) -- with no pan goal it sends nothing. Y is sent and read times `TILT_SIGN`. At rest a tilt step waits up to `TILT_SETTLE_WAIT_S` for the measured tilt, and a look up to that long after the pan settles (never a fault). `look_step(degrees)` (3.220.B) adds to the last goal while it stands, else (a faulted goal, or none) to the measured pan, read and written under the same locks as the command, clamped to `PAN_LIMIT_DEG`, then waits as a look does. Off, the looks (and `look_step`, where `sensors` has it, else the contract's "cannot") go to `sensors` as before. With `command_url` (3.217) `_send()` hands every command to `robot/board_http.py` instead of writing the port, and `_zero_if_stale()` also zeroes a standing command when that route is stale; everything else in this row is unchanged. It opens the tty with `open_serial(port, baud)` (3.238; its `read_only` option, 3.238.C, is the D500 lidar's `O_RDONLY` open in `robot/lidar_ld19.py`), which never waits on the line: `O_NONBLOCK` open, one `TCSANOW` `tcsetattr` (the baud, `cfmakeraw`'s flags, 8N1, `CREAD | CLOCAL`, no `IXON`/`IXOFF`/`CRTSCTS`), then `tcflush(TCIOFLUSH)` (the echo backlog and bytes read at the old baud), a read-back that raises `OSError` if the speed, `CS8` or raw mode did not take, then `O_NONBLOCK` cleared; a baud with no `termios` constant raises `ValueError` (it fell back to 115200 before). `CLOCAL` means a carrier drop never hangs the line up: 3.76 B3's end-of-file is a USB unplug (the board's UART has no DCD); `tty.setraw()`'s `TCSAFLUSH` waited for good on a port left at 9600 with echo on after a boot. It then starts a `select()`-polling reader thread, which parses only `T:1001` frames and drops (counts, with the last reason for `/health`) bad lines: not JSON, or a `T:1001` frame with a missing or non-finite speed (3.76 B2); a line that is JSON but not an object, or not `T:1001`, is ignored and not counted. It ends, zeroing any standing command, on a read error or an empty read from a hung-up line (3.76 B3). It sends its set-up (`T:136`, `T:131`) at start and again after a detected reboot. It turns wheel commands into `T:1`; deciding a command and writing it are one step under `_write_lock` (with `advance()`'s re-send, `stop()` and `_run()`'s stop check), so the board's last command is always `_cmd` (3.76 B1). A zero-degree pivot sends nothing (B6). It estimates each wheel's travel: a trapezoidal speed integral, clamped by `_anchor()`, with `_absorb_reboot()` and `_track_board_clock()` for the fork; the host-minus-board offset keeps its minimum but may rise by `CLOCK_DRIFT_MAX` (200 ppm) of board time, so a slow crystal does not age every frame with uptime (3.76 B7). The cost: the least-delayed frame is forgotten within tens of seconds (about 25 s at 5 ms of jitter), so a sustained rise in host latency reads as a younger frame by that latency, milliseconds against `EXTRAPOLATE_MAX_S`. `verb_plan()` and `verb_done()` let `SafetyController.run_verb()` carry verbs out on the wall clock. The scan is `lidar`'s when one is given (3.42) and the frame `camera`'s (3.90 A); otherwise camera, lidar, depth and (with `gimbal` off) pan are delegated to `sensors`; with none, they answer the interface's unusable defaults (`get_camera_frame()` raises). 3.331.B: with `frame_log` (a `FrameLog`, which it then owns: a failed start and `close()`, last of all, close it) the reader puts one `rx` row per line read (the bytes, the chunk's arrival `mono`/`wall`, `frame` true when `frames` counted it), and a serial `_send()` one `tx` row (`mono` just before the write, `written` after it, `id`, a copy of `cmd`, `ok`), the write, its id and its row under one leaf lock (`_log_lock`) so the log's order is the wire's although the reader's sends take no `_write_lock` (with the log on, the reader's and the wheel loop's writes to the tty are serialised by it; with it off, each is one `os.write` of a whole line on the raw fd and nothing orders them); under `command_url` the sender logs its own rows. An `rx` row is put after its line is handled, so a command the line caused (a reboot's set-up, a `T:4` resend) precedes it in the file; `mono` orders them. |
| `robot/board_http.py` | 3.217, a stopgap for a board whose serial receive is dead: `HttpCommandSender(base_url, timeout_s=0.10)`. `submit()` never waits on the network. One thread sends `GET /js?json=<command>`, one at a time, on a kept-alive connection. Wheel commands (`T:1`) are one slot, newest wins. A light command (`T:132`, 3.252.D) is one too: it replaces a light still queued, in its place and with its queue time (`gone` `coalesced`), so a flood of lights never drops the heartbeat's set-up from the queue; a light that failed goes back only when no newer light waits, and a light never goes twice in a row ahead of a waiting speed, so it holds a speed back by one request at most (`tests/test_lights_audio_3252.py`). A light tried `LIGHT_TRIES` (2) times unanswered, speeds between or not, is dropped (`gone` `light_unanswered`, `lights_dropped` and `last_error` in `status()`, a WARNING line). A queued light never ages the route; one on the wire ages it from when it left. A request nobody answered ages the route from when it left until any request is answered (`_dead_since`), so a dead route reads stale under lights, and after its only light is dropped, while a live one is never held by a light (the second-opinion review: unbounded, 55 of 60 speeds were refused over 3 s). `flush()` waits on what is pending, lights included, never on `_dead_since`. A dropped light leaves a probe behind: the repeats of the newest wheel command, or, when no wheel command was ever issued, a zero (its own `tx` row), so a route that comes back reads alive again. A speed is judged at send time by the route's age (`_age_locked()`, `_dead_since` included), not only its own queue time, and a repeat of a non-zero speed on a route older than `COMMAND_STALE_S` goes as a zero (`expired`); without that, the repeats after a dropped light sent a speed at route ages up to 0.53 s (Thermos). A live route is held by a light only after two unanswered tries, until the probe is answered. `status()`'s `newest_light` is the newest light's fate (`queued`, `delivered`, `dropped`, including one pushed out of a full set-up queue; None before any). A waiting stop is sent first, then set-up commands in their order, then a speed; a speed that waited longer than `COMMAND_STALE_S` is sent as a zero (`expired`). A request that fails or times out is abandoned, the connection dropped, and the newest wheel command sent again (a set-up command is retried, unless the board answered with a non-200 status: then it is dropped and counted). A connection the board closed while idle is retried once on a new one and is not a failure. After any failure the newest wheel command is sent `REASSERT_SENDS` more times, `REASSERT_PERIOD_S` apart. With a command undelivered for `COMMAND_STALE_S`, `submit()` refuses a non-zero wheel command (returns False) and queues a zero in its place. `status()` is what `/health` shows (3.353.F: with `last_delivered_age_s`, the seconds since the board last answered any command 200 or since the sender started, and `last_failed_age_s`, since a request last failed or None; the brain's route-health gate reads a route as down only when its latest attempt failed); `flush(settled=True)` lets `close()` wait for the last stop and its repeats, 0.3 s at most. Any exception in the sender is a failure with its reason kept, never the end of the thread. 3.331.B: with `on_event` (the frame log's `put`) it hands over, under its own lock, a `tx` row per `submit()` (the queue time, `refused` with the zero queued in its place and the command asked for in `requested`), a `dl` row per request (the carried command's `id` and own queue time `queued`, `sent` before the request, `answered` after the reply or the failure, `status`, `error`, `kind`, `expired`, `repeat`: the command was delivered before this request) and a `gone` row per command that will never be sent (`coalesced` with the replacing `id`, `queue_full`, `refused_by_board`, `closed` for what is still queued when `close()` returns, for a request still in flight then that fails and is put back after it, and for a command submitted after `close()`); a hook that raises is ignored; with no hook, `submit()` builds no row. Commands are copied into rows. Each pending command carries a `_Tag` (`id`, `queued`, `delivered`, `expired`, `ended`): a repeat (`again`) carries the newest command's tag, so its rows keep that id and its `expired`, as do the retries of an expired zero; a delivered command (a failed repeat put back) never gets a `gone`, and no command gets two. Nothing else in this row changed. |
| `robot/frame_log.py` | 3.331.B: `FrameLog(directory, max_bytes=2048 MB, queue_max=4096)` opens `frames-<UTC start>-<pid>[-n].jsonl` (`"x"` mode: never appends to another run's file) and starts one daemon thread `frame-log`. `put(row)` (the producers': the reader, `_send()`, the web sender) takes a `seq` and queues with `put_nowait` under one lock, so the file's order is the seq's; a full queue drops and counts (`dropped`), a row after `close()` began is counted in `after_close`; it never raises and never formats. The writer serialises (`bytes` decoded with `backslashreplace`) and writes each row with one unbuffered binary write (a short write is an error), so a full disk fails that row's own write, `rows` never counts a row the file lacks, and nothing is left in a buffer to land later; the `cap` line after an error starts on a new line only when part of the failed row reached the file (`ShortWrite`), so no blank line stops a JSONL reader. At `max_bytes` less 1 KiB it writes one `cap` row, logs one WARNING and writes nothing more (later rows counted in `capped`); a write error (a full disk) stops it the same way with `error` set. `close(timeout_s=2.0)` lets the writer drain and close the file. `status()` is `{path, rows, dropped, capped, after_close, queued, bytes, max_bytes, error}`. Each server start opens its own file, so the cap is per start, not a total: the run-book's directory is cleared by hand between days. `from_env()` returns None for an unset or blank `ROBOT_FRAME_LOG`, else a log there (`ROBOT_FRAME_LOG_MAX_MB`, default 2048); a directory it cannot make or write, or a bad cap, raises, so the robot server does not start. |
| `tools/rover/contact_runs.py` | 3.331.C: the scripted driver of the attended contact session (3.329.D), an HTTP client of the robot server and nothing more (rule 4). `load_conditions(path)` reads `evaluations/mujoco-3329/rover/conditions.yaml` (`version: 1`; a list under `edge`, `approach`, `approach_deg`, `angle_deg`, `w`, `v`, `speed` or `distance_m` is a grid, expanded in the order written; each type's keys checked, positive and finite) into `Condition`s labelled as the run-book names runs (`D1 HW 0.30`); `select(block, heldout)` drops `fitted_only` conditions at the held-out edge and marks every run there held out. `Server` sends `x-driver: brain` and the secret, answers None on a failed GET and posts only `POST_ROUTES` (`/wheels`, `/action`, `/stop`, `/autonomy/resume`; anything else raises); a non-2xx answer is `executed: false`, reason `http_<status>` (a 401 from a stale secret is a refusal, never a success). `Driver.gate()` refuses a run while a person's stop is latched, the tilt guard is backing or holding, the battery reads under `battery_floor_v`, `/wheels` or `/scan` is unusable, or the frame log is absent, not growing, capped or failed. `Driver.drive()` runs one condition: the straight types (`stop`, `drift`, `edge`, `short`) post both wheels at v / 0.040 m (negative for `reverse`) every `POST_PERIOD_S` and stop at the distance by `/odometry`'s `distance_m`; `pivot` posts -w, +w and stops at the wheel angle ((right - left) travel / 0.172 m, from `/wheels` positions; not `track_scrub`, the quantity D2 measures), or by time (angle x 0.172 / 2v) when `/health` says stock firmware (amendment 1); `press` posts `/action FORWARD` on a thread at `press_plan()`'s duration (moves = max(1, round(speed/100 x 2.0 x duration)) of the body's `verbs.step_m`, cut at `VERB_MAX_S` (7 s, `robot/interface.py`'s, compared on the plan's own seconds), refused if that is not the condition's `travel_m`; a press the server cut at that cap is flagged `verb_max_cut` in the run row) and polls beside it. A rule's crossing predicted inside the next tick is waited for, then `/stop`: timed from when each reading was answered (a pivot's positions by `/wheels`, a straight run's distance by `/odometry`), on the clock as it reads after the GETs; `at_stop`, the speeds, rest and the hold window use the same answer times (the first rehearsal stopped a 90 degree pivot at 88.6 degrees, timing it from before the `/wheels` GET). A fork pivot aims short of its angle by the coast between the stop's send and the wheels' rest (3.401): `pivot_coast_s` in conditions.yaml, seconds at the commanded rate 2 w r / track, `pivot_lead()` in radians. `pivot_coast()` reads the run's `/health`: under `mode` "hardware" with a `sim_map` (the fake board) its `fake` figure, under "hardware" with none (the Rover) its `board` figure, unset until 3.401.B (no allowance); any other mode (sim, mujoco, teleop: the source is the mode) or an unread `/health` ("unknown", and the row flagged) gets none; the fake answers a stop when it arrives, up to one 10 ms loop before the firmware, so its coast is not the board's. The run row records `pivot_coast_s`, `pivot_coast_source` and `pivot_lead_deg`; a lead not under the target is refused (`refused:coast`) before the first post, and `load_conditions()` refuses a figure outside 0 to `PIVOT_COAST_MAX_S` (0.1 s). Each tick (20 Hz) polls `/odometry` and `/wheels`, `/health` at 2 Hz, one `/scan` at 10 Hz (the whole scan logged on `whole_scan` runs), each GET with a 0.15 s timeout, and re-posts `/wheels` between the GETs when due, so a slow answer never stretches the gap toward the watchdog. `fork_firmware` is re-read from `/health` before each run once frames have been read. A run ends `held` (`held()`: over the last `HOLD_S` the wheels' mean travel under `HOLD_RATIO` of the applied setpoints', `robot/hold_run.py`'s constants; or `/health` `wheel_hold.holds` rising), `cap` (1.2 x nominal + 1 s), `stopped_short` (the vet's answer zero), `tripped`, `person_stop` or `refused:<reason>` (a refusal, or the latch or a trip read in `/health`), `would_trip_abort` (record mode: `tilt.would_trips` up by 3 within the run), `refused:bad_applied` (an answer it cannot read), `link_lost` (3 failed posts) or `done`; every way out, Ctrl-C included, sends `/stop` first (up to `STOP_TRIES` times until it executes, else flagged `stop_failed`), then waits up to `REST_WAIT_S` for rest (both wheels under 0.005 m/s over 0.15 s; Ctrl-C there marks the run `interrupted`). The `run` row carries the monotonic `t_start`, `t_onset` (a wheel 2 mm from its start), `t_stop_sent`, `t_rest`, `at_stop` (the last poll carried to the send on the measured speeds), every `/wheels` answer's `applied` and `clamped`, `slowed` with a `flag` when the vet applied less than nominal (flags accumulate: a failed stop, a press call not returned), `travel_m`, `wheel_stop_m`, `wheel_angle_deg`, the battery at rest, `fork_firmware` and `track_scrub`. `run_block()` prompts per run (Enter, `s`, `c`, `n`, `q`), gates, counts down 3 s, drives; after a person's stop it asks until the user types `yes`, then posts `/autonomy/resume` (or `q` ends the block, no resume); every run id carries the block's start and a random tag, so a redo or a block started again into the same appended log never shares one; after a trip it waits for the guard to read clear and never clears it (under `--auto`, 60 s, then the block ends); a run skipped by the user or at the gate leaves a `skipped` row; after a condition's runs, however the last ended, it prints the wheel CV (stop distance, pivot angle) and offers one re-run of the condition at the block's end over 15 %. `RunLog` flushes every row as written. `--auto`, `--return` (drive back what the run drove, at 0.2 m/s or w 2.5), `--once` and `--first-run` are refused unless `/health` names a simulator house. SIGTERM is handled as Ctrl-C, and `main()` puts SIGINT's default handler back before the block, so a driver started with SIGINT ignored (a `nohup ... &` job) still takes the stop path on Ctrl-C (3.393). |
| `sim/fake_esp32.py` | `FakeEsp32Http(board, delay_s=0.0)` (3.217) is the board's web route on a local port: `GET /js?json=` into the same `_handle()` the pty feeds, with a reply delay, `lose_next(n, hang_s)` (requests the board never sees), `late_next(n, late_s, behind=None)` (requests the board acts on late, after the host gave up; with `behind`, a predicate on a command (3.257), held until the board has handled a command it accepts and then applied before any later request, at most `HOLD_MAX_S` 5 s; a request also lost is only lost, one held when `refuse()` runs never lands, and a second `late_next` while one is held raises) and `refuse()`. `FakeEsp32(body, main_type=2, drop_rate=0.0, seed=0, firmware=None, millis_at_boot=0, battery_v=None, drain_v_per_s=None, module_type=None)`. Since 3.220 it models the gimbal (`gimbal_module.h`): `T:133`/`T:134` clamp X to -180..180 and Y to -30..90 and map to servo ticks with Arduino's long `map()` (whole degrees), in any module type; `T:135` holds where the servos are; `T:137` steady mode; `T:4` sets the module type in RAM, `T:900` also saves it, and a reboot restores the saved one (`module_type`, else `SIM_BOARD_MODULE`, default 0 as this Rover's board). The servos travel at `GIMBAL_DEG_PER_S` (270, the ST3215's no-load speed) and survive a board reboot; the `1001` frame carries `pan`/`tilt` from their positions only in module type 2. Once a gimbal command has arrived it sets the body's camera pan (`world.pan`, in 90-degree units) from the pan servo every loop; before, the body server's `/look` still sets it. It opens a pty (`.path`) and runs a firmware loop thread that turns `body`'s wheels through `set_wheel_velocity()` and `advance()`: the body's wheels run at the old speed up to the moment a wheel command (`T:0`, `T:1`, `T:11`, `T:13`), a `reboot()` or the heartbeat's stop changes them, then at the new one (3.397; set at the next loop and integrated over its whole interval, a stop wiped out the travel before it arrived). This is up to one loop (`BOARD_LOOP_S`, about 2 mm at 0.2 m/s) earlier than the firmware, which reads serial once per `loop()`: the fake's wheels answer a stop sooner than the board's. It keeps integer encoder counts and measures speeds from count deltas. It sends rate-limited `1001` frames, runs the heartbeat, and has `reboot()`. Its wire is lossy (`drop_rate`) and loses only whole lines. `sent_truth` records the body's wheel travel at each frame actually sent, which is what tests judge against. `setpoint_log` (3.257) records every setpoint transition as `(seq, monotonic time, (left, right), cause)`, cause the command that made it (`T:0`, `T:1`, `T:13`), `heartbeat` or `boot` (a reboot); a set to the same value is no transition; a `deque` of at most `SETPOINT_LOG_MAX` (10,000), so tests judge the order of what the board did, not a sample; `setpoint_history()` copies it under the board's lock. |
| `robot/factory.py` | `mode: hardware`. With `SIM_MOTOR_BOARD=fake` (`PLAN-ros-alignment.md` 3.36), it builds `SimBodyClient(SIM_BODY_URL, SIM_SENSORS_URL)`, then `HardwareRobot(client.board_path, sensors=client, track_scrub=1.0, gimbal=...)` (the gimbal on unless `ROBOT_GIMBAL` says off, 3.220): the board and its body are in `sim/body_server.py`'s process, and the robot server opens the board's pty as a serial device, as it opens the real one on the car. Without both URLs it raises. `build_fake_body(config)` (`MockRobot` in the `SIM_MAP` house, then `FakeEsp32(body)`) is what the body program calls. Otherwise it builds `HardwareRobot(ROBOT_SERIAL or hardware.serial_port, track_scrub=...)`, and raises if neither is set. Both branches add the lidar (`ROBOT_LIDAR`) and camera (`ROBOT_CAMERA`) drivers when configured. Both pass `frame_log=frame_log.from_env()` when it is set (3.331.B; unset, the keyword is left out, as the other optional devices are), opened after every other setting is read (the gimbal's included), so nothing that can raise runs between it and the body that owns it. The real-board branch passes `ROBOT_COMMAND_URL` (or `hardware.command_url`) as `command_url` when set (3.217), and `gimbal` only when `ROBOT_GIMBAL` or `hardware.gimbal` turns it on (3.220), and `camera_tilt_deg` from `ROBOT_CAMERA_TILT_DEG` (or `hardware.camera_tilt_deg`; up positive, so down is negative) when set (3.239). |
| `firmware/ugv_base_ros/0001-feedback-fine-odometers-and-board-time.patch` | Our GPL-3.0 fork. It adds 13 lines inside `baseInfoFeedback()` (`ROS_Driver/ugv_advance.h`) and removes none. |
| `firmware/ugv_base_ros/build.sh` | Compiles a checkout, stock or patched, with `arduino-cli`. Compile only. |
| `firmware/ugv_base_ros/README.md` | How to apply, build, dump and restore the firmware. |
| `robot/safety.py` | `SafetyController.run_verb()` and `_settle()` carry out and settle wall-clock verbs. Owned by the safety domain; listed here because `HardwareRobot.verb_plan()` turns the settle pass on. A correction runs through `run_verb()` and is vetted like a move: since 2026-10-02 `reverse_clearance()` answers `(0.0, "astern_not_observed")` on a body whose wheels report but whose scan is unusable, so a correction that would back up ends `clamped` ("settle refused") on `HardwareRobot` with no `sensors`, and so does one that would go forward, because every FORWARD is refused there too (`get_distance()` is 0.0). The rule for a body with no sensors is the safety domain's, specified once in the [safety engineering spec](../safety/ENGINEERING.md) (Known gaps). Over the fake board the sim body supplies the scan (`sensors=body`), so the settle behaves as recorded below. |

## Interfaces

### Serial link

The link is newline-delimited JSON at 115200 baud, 8N1, raw. The host sets that itself at every open (`open_serial()`, 3.238), whatever state the port was left in: after a boot `/dev/ttyTHS1` is at 9600 with echo on, and a draining `tcsetattr` there never returned. The board
writes compact JSON (ArduinoJson). The host writes `json.dumps()` output,
which has spaces; the firmware accepts either.

**Commands the host sends:**

| Command | When | Meaning |
|---|---|---|
| `{"T":136,"cmd":200}` | At start, after a reboot, on the first frame and on one after 1.0 s of silence, and once a second on serial (3.451) | Heartbeat: zero the wheel speeds after 200 ms without a `T:1` or `T:11`. It sets the delay and does not feed the heartbeat (`uart_ctrl.h` at `2e7df97`) |
| `{"T":131,"cmd":1}` | At start, and after a reboot | Continuous feedback on (already the stock boot default) |
| `{"T":1,"L":<m/s>,"R":<m/s>}` | Every wheel command; re-sent by `advance()` while non-zero | Closed-loop wheel surface speeds, `rad/s x WHEEL_RADIUS_M`, rounded to 5 places. The host scales both speeds by one factor into the board's +/-`BOARD_MAX_WHEEL_M_S` (2.0) first, keeping their ratio, because the firmware drops an out-of-range `T:1` and keeps the OLD setpoint running (handoff 4j). A non-finite command is sent as a stop (3.76 M1: `NaN` compared false against the window and reached the board, which dropped it the same way). |

**The web route (3.217, a stopgap).** With `ROBOT_COMMAND_URL` set the
same three commands go out as `GET http://<board>/js?json=<compact JSON,
URL-quoted>` and nothing is written to the serial line; the feedback frame
is still read from it. The board's reply body is read and ignored. Measured
on the Rover's board from the Jetson over the house Wi-Fi, 2026-11-25
(`T:130` at 20 Hz, 2,600 requests): p50 24 ms, p90 36-39 ms, p99 73-116 ms,
6 unanswered in 1 s. **`T:405` on that route returns the Wi-Fi password in
clear: never log its reply.**

**Other commands the fake models** (the host never sends these):

| Command | Behaviour in the fake |
|---|---|
| `T:0` | `setGoalSpeed(0, 0)`, as the firmware does (`uart_ctrl.h`). Bus-servo torque is not modelled. |
| `T:11` | Raw PWM +/-255: turns the PID off and feeds the heartbeat. |
| `T:13` | `{X, Z}` twist. Does NOT feed the heartbeat. |
| `T:130` | One frame now, subject to the rate limit. |
| `T:142` | Feedback interval in ms. |
| `T:900` | `{main}` selects a mainType. |

### Feedback frame `T:1001` (board to host)

| Key | Type | Meaning |
|---|---|---|
| `L`, `R` | float m/s | MEASURED wheel speeds: whole encoder edges per board loop, times `pi x WHEEL_D / pulses`, divided by dt |
| `ax ay az gx gy gz mx my mz` | int | The ICM-20948's RAW readings (no angles: the General Driver's `r`/`p`/`y` are not in this firmware). Accel /8192 per g, gyro /16.4 per deg/s (3.26, Waveshare's ROS node; to confirm on the car). Since 3.247 the host reads `ax..gz` into pitch and roll (`robot/attitude.py`, `get_attitude()`); a frame whose IMU keys are missing or not numbers keeps its wheels and drops its attitude (`imu_dropped`, `last_imu_drop`). The fake writes `MockRobot.imu_raw()`, the simulated chassis' gravity and acceleration in the board's axes; the magnetometer stays zero. The board's axis orientation on the Rover is `IMU_AXES`, a `[PLACEHOLDER]` until 3.247.B |
| `odl`, `odr` | int, cm | Each wheel's travel since boot, `(long)(en_odom * 100)`, truncated toward zero. So 0 means (-1, 1) cm. |
| `v` | int, 1/100 V | Pack voltage. Read by `HardwareRobot.get_battery()` (3.70 E4); outside 6-30 V (`BATTERY_PLAUSIBLE_V`: a board on USB, a failed INA219 read) it is no reading, never a battery below the floor (3.76 K1). The fake sends 1200 unless given a drain: `FakeEsp32(battery_v=, drain_v_per_s=)` or `SIM_BATTERY_V` / `SIM_BATTERY_DRAIN_V_PER_S`, a straight line in wall time from power-up (a reboot does not recharge it). Since 3.137 (`sim/battery.py`) also `SIM_BATTERY_REFRESH_S` (the real board's 10 s refresh: the value repeats until then; 0, the default, measures every frame) and `SIM_BATTERY_SAG_V` / `SIM_BATTERY_SAG_S` (a sag for that long after a non-zero `T:1` from rest, while the setpoint is non-zero). |
| `odlt`, `odrt` | int, 0.1 mm | **Fork only.** `(long)(en_odom * 10000)`. One encoder edge is 0.38 mm. |
| `ms` | unsigned long, ms | **Fork only.** `last_feedback_time`, the board's `millis()` when the frame was built. Zero at boot; wraps at 2^32. |
| `pan`, `tilt` | float, deg | **Module type 2 only** (3.220): `panAngleCompute(pos)` = (pos - 2047) x 360 / 4095 and `tiltAngleCompute()` = (2047 - pos) x 360 / 4095, from the positions `getGimbalFeedback()` reads off the servo bus every loop. A servo that stops answering keeps its last position here. |

Frames are sent at most once every 50 ms (`feedbackFlowExtraDelay`, set by
`T:142`), whether streamed or requested with `T:130`.

**Frame size** (measured on the fake): stock 125 bytes and the fork 160
bytes. At 20 Hz, the fork uses about 28% of the link.

### mainType constants (`movtion_module.h` `mm_settings()`)

| mainType | Robot | `WHEEL_D` (m) | pulses/rev | `TRACK_WIDTH` (m) |
|---|---|---|---|---|
| 1 | RaspRover | 0.0800 | 2100 | 0.125 |
| 2 | **UGV Rover** (ours) | 0.0800 | 660 | 0.172 |
| 3 | UGV Beast | 0.0523 | 1092 | 0.141 |

The host never sends `T:900`. It assumes mainType 2, the Rover's stock
setting. The 660 is 11 lines x 2 (half quadrature) x 30:1.

### What the backend reports

The shapes are owned by the body contract.

- **`get_wheel_state()`** gives `position_rad` from the estimated travel,
  carried forward up to `EXTRAPOLATE_MAX_S` (3.397: on the fork, on the speed
  the odometers moved over the last frame interval while the speed holds,
  `CARRY_AGREE_M_S`, `CARRY_STEADY_M_S` and `CARRY_MIN_DT_S`, else on the board's `L`/`R`;
  stock frames on `L`/`R`). Its `velocity_rad_s` is the
  last *commanded* speed, not a measured one. It also gives `counts` (from
  the estimate, at 660/rev), `wheel_radius_m`, `track_width_m` and
  `counts_per_rev`. `usable` turns true at the first frame and goes false again, with `awaiting_feedback: true`, when no frame has arrived for `FEEDBACK_STALE_S` (3.34).
- **`get_attitude()`** (3.247) gives pitch and roll from the frames' IMU while frames are fresh, `age_s` since the last frame. The IMU's rate is the frame rate (20 Hz at `feedbackFlowExtraDelay` 50 ms): the tilt guard's reaction time starts there. `feedback_status()` adds `imu_frames`, `imu_dropped`, `last_imu_drop`.
- **`feedback_status()`** (3.451) adds `set_up_resends`, the set-ups sent after a silence (the first frame's is not counted), and `set_up_refresh`, whether the once-a-second refresh is on: description, never a verdict.
- **`feedback_status()`** (3.331.B) adds `frame_log_dropped` (0 with no log) and `frame_log`: None, or the log's `status()`.
- **`get_odometry()`** gives `distance_m`, the body path: the change in the
  wheels' average, so a pivot adds nothing. Its `heading_deg` comes from
  the wheel difference, clockwise, measured from where the process started.
- **`verb_plan()`** returns `{kind, left_rad_s, right_rad_s, target,
  wall_clock: True, settle, [moves]}`. `settle` is true only while fork
  frames are arriving.

## Parameters and configuration

| Key or constant | Default | Unit | Where read | Why this value |
|---|---|---|---|---|
| `mode` / `ROBOT_MODE` | `sim` | -- | `robot/factory.py` | `hardware` selects this backend. |
| `ROBOT_SERIAL` or `hardware.serial_port` | none (required) | path | `robot/factory.py` | Not in the shipped yaml. Use a udev symlink on the car, never `/dev/ttyUSB0` by enumeration order. |
| `SIM_MOTOR_BOARD` | unset | -- | `robot/factory.py`, `service/tunnel/run.sh` | `fake` runs the backend over `sim/fake_esp32.py` on a pty, in the body program (3.36). |
| `SIM_BODY_URL`, `SIM_SENSORS_URL` | none (required with `fake`); `run.sh` defaults `:8002` and `:8003,:8004` | URL | `robot/factory.py`, `sim/body_client.py` | The body program (board, physics, truth) and the sensor programs (first: the safety bundle; last: full scans and frames). Simulator detail: [simulator engineering](../simulator/ENGINEERING.md). |
| `SIM_BOARD_FIRMWARE` | `stock` | -- | `sim/fake_esp32.py`, in the body program | `fork` adds `odlt`, `odrt` and `ms`. It re-runs any suite over the fork. |
| `SIM_BOARD_SILENT_S` | 0 | s | `sim/fake_esp32.py` (`silent_until`), in the body program | The fake board sends no feedback frame for this long after power-up, to reproduce the start-up race a ROS container started first must ride out (handoff 2a; `tests/test_startup_race.py`). |
| `WHEEL_RADIUS_M`, `TRACK_WIDTH_M`, `COUNTS_PER_REV` | 0.040, 0.172, 660 | m, m, edges/rev | `robot/hardware_robot.py` | What the backend converts with: mainType 2's `WHEEL_D` / 2, `TRACK_WIDTH` and pulses (table above). The physical facts, their sources and every other copy are in the [platform engineering spec](../platform/ENGINEERING.md); `tests/test_wall_linters.py` and `tests/test_ros_driver_board.py` pin the copies equal. |
| `FEEDBACK_STALE_S` | 0.25 | s | `robot/hardware_robot.py` | 3.34: no frame for this long and the wheels and odometry answer "unusable", a standing command is zeroed by this process, and a non-zero command or a verb raises `WheelFeedbackLost`. Five feedback intervals, below the server's 1.0 s watchdog, so it acts first. It watches board-to-host; the heartbeat watches host-to-board, so the two are not ordered. |
| `TRACK_SCRUB` env, else the unit's `bodies/rover/calibration/<unit>.yaml` `track_scrub` (Y7, 3.277; was `hardware.track_scrub`) | 1.0 | ratio | `robot/factory.py` (`real_board_body()`) | Skid steer's effective track over the geometric one. `[PLACEHOLDER]` until measured on the Rover. Pinned to 1.0 for the fake board (its sim body does not scrub). The ROS container reads the same `TRACK_SCRUB` env and NOT the unit file: a measured scrub must be exported as `TRACK_SCRUB` too, or `drive: ros` turns with another track (3.277 review, open). |
| `ROBOT_COMMAND_URL` or `hardware.command_url` | unset | URL | `robot/factory.py` | 3.217: `http://<IP address>[:<port>]` and nothing else (no path, query or credentials, and no host name: resolving one is not bounded by the timeout; anything else raises). Set, commands go over the board's web route; unset, the serial line. Not in the shipped yaml. Not read under `SIM_MOTOR_BOARD=fake`. |
| `ROBOT_FRAME_LOG` | unset | directory | `robot/frame_log.py` (`robot/factory.py`) | 3.331.B: unset or blank, no log and no thread; set, the frame log goes there (made if missing). Both hardware branches, the fake board's too. An absolute path on the board (the run-book). |
| `ROBOT_FRAME_LOG_MAX_MB` | 2048 | MB | `robot/frame_log.py` | 3.331.B: the file's cap. A day's log at the web route's 60 rows a second is about 1.5 GB in 8 h at ~200 bytes a row (`rx` rows are ~350). |
| `QUEUE_MAX` | 4096 | rows | `robot/frame_log.py` | About a minute of the web route (rx, tx, dl at 20 Hz each): a disk stall shorter than that drops nothing. |
| `COMMAND_TIMEOUT_S` | 0.10 | s | `robot/board_http.py` | One request's patience (per socket operation, not a total). Half the 200 ms heartbeat, so one lost request and its retry fit inside it; above the measured p99 of 73-80 ms on 60 s runs (116 ms on one 10 s run). |
| `COMMAND_STALE_S` | 0.25 | s | `robot/board_http.py` | A command undelivered this long and non-zero wheel commands are refused: the same five periods as `FEEDBACK_STALE_S`, for the other direction. |
| `REASSERT_SENDS`, `REASSERT_PERIOD_S` | 3, 0.05 | count, s | `robot/board_http.py` | After a failure the newest wheel command is repeated, because the board may act late on a request the host gave up on. |
| `RETRY_PAUSE_S`, `SETUP_QUEUE_MAX` | 0.02, 32 | s, count | `robot/board_http.py` | A refused connection fails at once: the pause keeps the retry loop off a core. The set-up is two commands (three with a light on, after a reboot); queued lights take one slot (3.252.D); the cap only bounds a route that never comes up. |
| `HEARTBEAT_MS` | 200 | ms | `robot/hardware_robot.py` | 3.216: four 50 ms wheel periods. The longest gap between sends while moving was 52 ms in every kill-sweep run. A dead robot server's last setpoint runs at most this long, and `robot/safety.py`'s `BOARD_HEARTBEAT_S` copies it into the stop distance. Not ordered against the 1.0 s watchdog, which watches the brain (1500, until 3.216). The firmware default is 3000. |
| `BOOT_SILENCE_S` | 1.0 | s | `robot/hardware_robot.py` | 3.451: a frame after more silence than this gets the set-up again. The firmware's `setup()` waits 1.2 s and 0.5 s unconditionally before its first frame, so every real reboot is at least 1.7 s (read from the source, not timed on a board). |
| `SET_UP_REFRESH_S` | 1.0 | s | `robot/hardware_robot.py` | 3.451: the heartbeat and the lamps again on the serial line, which never answers. At most 60 bytes a second. Never under twice `HEARTBEAT_MS` (pinned). |
| `ROBOT_SET_UP_REFRESH` | on | on/off | `robot/factory.py` | 3.451: `off` turns the refresh off, for a board that fails the Rover's check (`HARDWARE-READINESS.md`, Rover queue). Env only; anything else refuses the start. The set-up after a silence stays on. |
| `ROBOT_GIMBAL` or `hardware.gimbal` | off on a real board, on under `SIM_MOTOR_BOARD=fake` | on/off | `robot/factory.py` | 3.220: the robot server drives the pan-tilt. Not in the shipped yaml (it belongs to 3.140.B's open step). Off on the real board while the board cannot read the servos (3.220 criterion 6 not met; 3.223): on, every frame is refused and the web command route times out. Anything but on/off raises. |
| `LOOK_PAN_DEG`, `PAN_LIMIT_DEG` | 90, 90 | deg | `robot/hardware_robot.py` | A look's pan, as the simulator's `PAN_ANGLE_RAD`, and the most any command asks: the URDF's `pan_limit`, set by the camera cable. Clear by eye at +/-90 on the board (3.220 criterion 6). |
| `LOOK_TILT_DEG`, `TILT_LIMITS_DEG` | 0, (-30, +30) | deg | `robot/hardware_robot.py` | A look holds the camera level; -30 is the firmware's own floor; +30 and -30 clear by eye on the board (3.220 criterion 6). |
| `PAN_SIGN` | +1 | -- | `robot/hardware_robot.py` | The firmware's +X is clockwise (right): watched on the board, 3.220 criterion 6 (2026-11-26), for commands; the read side waits on 3.223. |
| `TILT_SIGN`, `TILT_SETTLE_WAIT_S` | +1, 0.3 | --, s | `robot/hardware_robot.py` | 3.220.C: the firmware's +Y is up (watched on the board for commands, 3.220 criterion 6; reads wait on 3.223); how long a look at rest waits for the tilt, which is reported and never judged (its offset on the real board is unmeasured). |
| `PAN_SETTLED_DEG`, `PAN_SETTLE_TIMEOUT_S` | 3.0, 1.5 | deg, s | `robot/hardware_robot.py` | Measured within 3 deg of the goal is reached (the command is whole degrees). Not reached in 1.5 s is a fault: a 90-degree swing takes about 0.35 s at the servo's top speed; the rest is the web route's retries. |
| `REBOOT_JUMP_M` | 0.03 | m | `robot/hardware_robot.py` | On stock firmware, a reboot needs both odometers near zero AND the estimate this far outside their bucket. A rule on the distance alone fired falsely in 1 of 6 runs (3.25). |
| `EXTRAPOLATE_MAX_S` | 0.10 | s | `robot/hardware_robot.py` | Two feedback intervals. Without carry-forward, a FORWARD overshot to 30.6-32.8 cm (3.25). |
| `CARRY_AGREE_M_S`, `CARRY_STEADY_M_S`, `CARRY_MIN_DT_S` | 0.06, 0.02, 0.03 | m/s, m/s, s | `robot/hardware_robot.py` | 3.397: `L`/`R` count the edges of one ~10 ms loop (0.038 m/s an edge at 0.20 m/s), so carrying them put a 90-degree pivot up to 3.6 deg off at the stop's send on the fakes; the fork's odometers over a frame interval give the speed to about 0.004 m/s. That average is carried only while the speed holds: the same sign as `L`/`R` over this interval and the one before, within 0.06 of `L`/`R` (a steady 0.202 m/s wheel read as low as 0.150 on the fakes, 0.052 off), within 0.02 of the interval before (a gentler ramp is carried at most about 1 mm off), and over 30 ms to `EXTRAPOLATE_MAX_S`. Otherwise `L`/`R`, a stop and a start included. |
| `TENTH_MM`, `CM`, `MILLIS_WRAP` | 1e-4, 0.01, 2^32 | m, m, ms | `robot/hardware_robot.py` | Units. Millimetres left the at-rest estimate up to 1.26 degrees out (3.29). |
| `move_m` (body.yaml `verbs.step_m`), `MOVES_PER_SECOND_AT_FULL_SPEED` | 0.30, 2.0 | m, 1/s | `HardwareRobot` (per instance, from its description since Y8, 3.278) | A verb means what it means on `MockRobot`. |
| Turn rate in `verb_plan()` | 1.2 | rad/s (body) | `robot/hardware_robot.py` | The same as `robot/ros_drive.py`'s `TURN_RATE_RAD_S`. |
| `SETTLE_TOLERANCE_DEG`, `SETTLE_TOLERANCE_M` | 0.5, 0.003 | deg, m | `robot/safety.py` | The ROS path's tolerances (3.29). |
| `SETTLE_TURN_RAD_S`, `SETTLE_LINEAR_M_S` | 0.1, 0.02 | rad/s, m/s | `robot/safety.py` | A stop arriving 10 ms late then costs 0.06 deg or 0.2 mm. |
| `SETTLE_WAIT_S`, `SETTLE_PASSES` | 0.15, 3 | s, count | `robot/safety.py` | Lets the wheels stop and three 50 ms frames arrive. |
| `BOARD_LOOP_S` | 0.01 | s | `sim/fake_esp32.py` | The firmware's `loop()` runs at about 100 Hz. Real timing is unmeasured. |
| `DEFAULT_FEEDBACK_INTERVAL_MS`, `DEFAULT_HEARTBEAT_MS` | 50, 3000 | ms | `sim/fake_esp32.py` | `ugv_config.h`. |
| `NO_LOAD_WHEEL_M_S` | 1.3 | m/s | `sim/fake_esp32.py` | Full PWM for `T:11` only: the Rover's rated top speed, assumed. |
| `OUT_BUFFER_BYTES` | 4096 | bytes | `sim/fake_esp32.py` | A USB bridge's buffer. Unread lines are lost whole, and the firmware loop never blocks. |
| `POST_PERIOD_S`, `TICK_S`, `HEALTH_PERIOD_S`, `SCAN_PERIOD_S` | 0.2, 0.05, 0.5, 0.1 | s | `tools/rover/contact_runs.py` | 3.331.C, the run-book's section 5: `/wheels` re-posted five times inside the 1.0 s watchdog; the wheels polled at the board's 20 Hz; `/health` at 2 Hz; `/scan` at the D500's 10 Hz. |
| `CAP_FACTOR`, `CAP_PAD_S` | 1.2, 1.0 | --, s | `tools/rover/contact_runs.py` | The run-book's cap: a run whose odometry stopped cannot leave its lane (1.7 m at 0.5 m/s, 2.6 m for a drift run, inside 3.0 m and its 1.5 m run-out). |
| `REST_M_S`, `REST_WINDOW_S`, `ONSET_M` | 0.005, 0.15, 0.002 | m/s, s, m | `tools/rover/contact_runs.py` | Rest is both wheels under 5 mm/s over three frames (the run-book); onset a wheel 2 mm off its start. |
| `LOOP_TIMEOUT_S`, `STOP_TRIES` | 0.15, 3 | s, count | `tools/rover/contact_runs.py` | A GET inside a run on localhost, kept far under the 0.2 s posting period; `/stop` resent until it executes. |
| `WOULD_TRIP_ABORT` | 3 | count | `tools/rover/contact_runs.py` | 3.331.C10 (3.331.G's driver half): the third would-be trip within a run stops it. |
| `pivot_coast_s` (conditions.yaml) | fake 0.0017, board unset | s | `tools/rover/contact_runs.py` | 3.401.A: the fake's median coast in 3.401's before arm (rest less the board at the stop's send, 150 loaded `D2 HW 90deg w5` pivots, the frame log's odometers) over w 5's commanded rate; the board's is 3.401.B's, from 3.236's braking data. `PIVOT_COAST_MAX_S` 0.1 s bounds it. |
| `battery_floor_v` (conditions.yaml) | 11.2 | V | `tools/rover/contact_runs.py` | `[PLACEHOLDER]` until 3.137.E: 3.73's "above 50 %" read off 3.137's curve, with margin. |
| `build.sh` pins | esp32 core 3.2.1, INA219_WE 1.3.8, plus nine other libraries | -- | `firmware/ugv_base_ros/build.sh` | Stock `2e7df97` does not compile against INA219_WE 1.4 (renamed constants) or esp32 3.3 (the ESP-NOW callback type changed). |

## Procedures

**Run the whole stack over the fake board** (3.36: the board, its body and
the body's sensors are separate programs; `service/tunnel/run.sh` starts
them before the robot server, on ports 8002-8004, and `restart.sh` stops
them too and checks the body program's git revision):

```bash
SIM_MOTOR_BOARD=fake ROBOT_MODE=hardware WORLD_MODE=ros bash service/tunnel/run.sh
SIM_MOTOR_BOARD=fake SIM_BOARD_FIRMWARE=fork ROBOT_MODE=hardware WORLD_MODE=ros bash service/tunnel/run.sh
```

By hand, the order is the body (`uvicorn sim.body_server:app --port 8002`),
the sensors (`uvicorn sim.sensor_server:app --port 8003`, again on 8004),
all with the same `SIM_BODY_SHM`, then the robot server with
`SIM_BODY_URL=http://127.0.0.1:8002` and
`SIM_SENSORS_URL=http://127.0.0.1:8003,http://127.0.0.1:8004`. The robot
server waits up to 30 s for both to answer `/health`. `WORLD_MODE=sim` is
refused with a remote body; use `ros` or `none`.

`/health` answers as usual, and its `sim_map` names the house the sim body
stands in (since 2026-10-02; it was `null` under the fake board, which made
the live ROS suites skip). `GET /wheels` turns `usable: true` within one
feedback interval. With `drive: ros` added (`ROBOT_DRIVE=ros`), R4's live
chain suite runs over the serial line (3.16 criterion 5); start the ROS
container only after `/wheels` reports `usable: true` (the start-up order in
the [ros engineering spec](../ros/ENGINEERING.md)).

**Build the fork** (compile only; about 1 GB of toolchain on first run):

```bash
git clone https://github.com/waveshareteam/ugv_base_ros && cd ugv_base_ros && git checkout 2e7df97
git apply /path/to/vision-picar/firmware/ugv_base_ros/0001-feedback-fine-odometers-and-board-time.patch
bash /path/to/vision-picar/firmware/ugv_base_ros/build.sh .
```

- **Success:** `build/*.bin`. The recorded size is 1,223,030 bytes, 93% of
  the app partition and 236 bytes over stock.
- **Missing toolchain:** `arduino-cli` is found on `PATH`, in `ARDUINO_CLI`,
  or at `~/.local/bin/arduino-cli`.
- **Unpinned libraries:** errors naming `PG_320`, `BRNG_16` or
  `BIT_MODE_9`, or an ESP-NOW callback type, mean the build ran without the
  pins.

**Flash.** This happens on hardware day, after the arrival checks in
`JETSON-BOM.md` 9.5. **UNCONFIRMED: not run.** The commands are
`arduino-cli`'s and esptool's documented ones, with the core `build.sh` pins
(esp32 3.2.1, which carries its own esptool). Stop the robot server and
Waveshare's `ugv_jetson` app first, so nothing else holds the port.

1. Dump the stock image: `esptool.py --port <port> read_flash 0 ALL
   stock-ugv_base_ros.bin`. Keep it off the car.
2. Upload the build from the checkout `build.sh` compiled:

   ```bash
   CLI="${ARDUINO_CLI:-$HOME/.local/bin/arduino-cli}"
   "$CLI" upload --fqbn esp32:esp32:esp32 --port <port> --input-dir <checkout>/build
   ```

   Board: "ESP32 Dev Module" (`esp32:esp32:esp32`). Expected: esptool's
   `Connecting...`, `Chip is ESP32-D0WD...`, `Writing at 0x...` lines,
   `Hash of data verified.` for each region, then `Hard resetting via RTS
   pin...`.
3. Confirm the fork's keys with the heartbeat check below: frames now carry
   `odlt`, `odrt` and `ms`.
4. To restore: `esptool.py --port <port> write_flash 0 stock-ugv_base_ros.bin`,
   or Waveshare's ESP32 Download Tool with their published image.

| Symptom | Meaning |
|---|---|
| `A fatal error occurred: Failed to connect to ESP32: No serial data received` | The port is held (the robot server, `ugv_jetson`), the wrong port, or the board did not enter its bootloader: hold BOOT while the upload starts. |
| `Permission denied` / `could not open port` | Not in `dialout`, or the udev rule is missing (below). |
| `Hash of data verified` missing, or a `MD5 of file does not match` error | A bad write. Upload again before power-cycling; restore the dump if it repeats. |
| `Error during Upload: ... no such file` | `--input-dir` does not point at `build.sh`'s `<checkout>/build`. |

**A stable device name (udev).** Skip this if the kit wires the Jetson's
header UART (`/dev/ttyTHS1` is already stable). For the board's USB bridge,
fill the values from the car, never from a guess: the board and the lidar
can both be CP210x, so `idVendor` and `idProduct` alone may match both, and
the `serial` attribute is what tells them apart.

```bash
udevadm info -a -n /dev/ttyUSB0 | grep -E 'idVendor|idProduct|serial' | head
```

`/etc/udev/rules.d/99-picar-motor-board.rules` (the values are to be filled
from that output on the car):

```text
SUBSYSTEM=="tty", ATTRS{idVendor}=="<vid>", ATTRS{idProduct}=="<pid>", ATTRS{serial}=="<serial>", SYMLINK+="picar-motor-board", GROUP="dialout", MODE="0660"
```

```bash
sudo udevadm control --reload-rules && sudo udevadm trigger
ls -l /dev/picar-motor-board          # -> ttyUSB<n>
```

`ROBOT_SERIAL=/dev/picar-motor-board` from then on. A
`/dev/serial/by-id/` path is an acceptable alternative.

**On first contact with the real board: the heartbeat, with the robot
server STOPPED.** The server cannot do this check: with no sensors it
refuses every FORWARD and clamps a standing forward `/wheels` to zero
(safety domain). Talk to the board directly instead. Wheels off the floor.
pyserial is installed alongside esptool (`pip install pyserial` otherwise).
UNCONFIRMED: not run against a board.

```python
import json, serial, time
s = serial.Serial("/dev/picar-motor-board", 115200, timeout=0.1)  # opening may reset the board
def send(c): s.write((json.dumps(c) + "\n").encode())
def frames(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        line = s.readline().decode(errors="replace").strip()
        if '"T":1001' in line:
            f = json.loads(line); print(round(time.monotonic() - t0, 2), f["L"], f["R"], f["odl"], f["odr"], f.get("ms"))
send({"T": 136, "cmd": 200}); send({"T": 131, "cmd": 1})
t0 = time.monotonic()
for _ in range(20):                      # 2 s at 0.1 m/s, re-sent every 0.1 s (under the 0.2 s heartbeat)
    send({"T": 1, "L": 0.1, "R": 0.1}); frames(0.1)
print("--- stopped sending T:1 ---")
frames(2.5)
send({"T": 1, "L": 0, "R": 0}); s.close()
```

Expected:

- `T:1001` lines about every 50 ms, carrying `L`, `R`, `odl`, `odr` (plus
  `odlt`, `odrt`, `ms` once flashed with the fork).
- While sending, `L` and `R` near 0.1 and the odometers climbing.
- After "stopped sending", `L` and `R` still near 0.1 until about 0.2 s
  later, then 0 (3.216's heartbeat): the board's heartbeat (`T:136`) stopped the wheels on its
  own. That is the check.
- If the wheels never stop, the heartbeat is not being honoured: do not run
  the car. If the wheels stutter WHILE sending (stops between re-sends), the
  firmware's loop does not check the heartbeat often enough for 200 ms:
  3.216.D, do not run the car until it is settled. If they stop at about 3 s, the `T:136` was lost and the firmware
  default applied.
- **Do not send `T:0` to stop the wheels.** It also drops the pan-tilt's
  torque and does not latch ([architecture](../../motor-board/ARCHITECTURE.md) D3). A `T:1` of zero
  stops them.

**The refresh does not hold the wheels on** (3.451, before the first drive).
On the serial route, wheels off the floor, the robot server STOPPED: freezing
or killing the server would stop the refresh too, and test nothing. This runs
the driver with no wheel loop, so the one speed is never sent again while the
reader goes on refreshing. The refresh is forced to every 0.05 s: at its own
1 s it would mostly miss the 0.2 s that matters. Run on the fake board only.

```python
import time
import robot.hardware_robot as hr
hr.SET_UP_REFRESH_S = 0.05
robot = hr.HardwareRobot("/dev/picar-motor-board")      # serial: no command_url
sent, send = [], robot._send
robot._send = lambda c: (sent.append(c), send(c))[1]
time.sleep(3.0)                          # opening may reset the board
send({"T": 142, "cmd": 10})              # a frame every 10 ms, not 50, for this check only
time.sleep(0.5)
w = 0.1 / robot.wheel_radius_m
for run in range(5):
    del sent[:]; robot.set_wheel_velocity(w, w); t0 = time.monotonic(); turned, took = False, None
    while time.monotonic() - t0 < 2.0:
        time.sleep(0.01)
        fast = max(abs(v) for v in robot._speed) > 0.01
        if fast: turned, took = True, None             # moving again: an earlier zero was a stray one
        elif turned and took is None: took = round(time.monotonic() - t0, 2)
    got = list(sent)
    ok = turned and sum(c["T"] == 1 for c in got) == 1 and any(c["T"] == 136 for c in got)
    print(run, took, "s" if ok else "s VOID: never turned, no refresh, or the host sent a stop")
    robot.stop(); time.sleep(1.0)
send({"T": 142, "cmd": 50})
robot.close()
```

It passes if five runs, none void, each read under 0.25 s (3.464, session
management's M248; it was 0.5 s). The page posts every 0.25 s, so a slower
heartbeat never stops the robot between two posts. The time is the host's, from
the speed sent to the first frame whose `L` and `R` read 0 and stay 0 to the
end of the 2 s, so the wheels' coasting is in it. Its resolution is one frame
and 0.01 s: about 0.02 s here. At the usual 50 ms a frame it cannot tell: a fake
board whose drive ends at about 0.205 s read 0.22 to 0.26 s, and at 10 ms 0.21 to 0.22 s
(5 runs each, January 2, 2027). A reading of 0.25 s or more is no pass, also
when only the coasting or a late frame can be the reason. A void run is run
again: feedback lost for 0.25 s makes the host itself stop the wheels. `None` means
the wheels never stopped:
`T:136` feeds the heartbeat. Set `ROBOT_SET_UP_REFRESH=off` and keep it
off until that is explained.

**Odometry over a measured metre.** The same session, on the floor, with a
tape along a straight line and the robot server still stopped. UNCONFIRMED:
not run.

1. Mark the chassis' front edge against the tape and note the last frame's
   `odl` and `odr` (and `odlt`, `odrt` on the fork).
2. Send `{"T":1,"L":0.1,"R":0.1}` every 0.2 s for 10 s (about 1 m), then
   zero, and wait for `L` and `R` to read 0.
3. Note the frame's odometers again, and measure the front edge's travel on
   the tape.

Compare each odometer's change with the tape, not with what was commanded:
the board's speed loop and the stop's slip are not the odometry. A ratio
that is consistently off 1.0 on both wheels means `WHEEL_D` is off for this
unit; a difference between the wheels on a straight run is a hardware-day
calibration item. Record both numbers against `PLAN-ros-alignment.md`'s
hardware-day entry; the bars are not yet written.

**Then start the robot server** with no world, because a board with no sim
body has no house to map, and the shipped `world.mode: sim` refuses it at
start-up:

```bash
ROBOT_MODE=hardware ROBOT_SERIAL=/dev/picar-motor-board WORLD_MODE=none uvicorn robot.server:app --port 8000
```

`GET /wheels` should turn `usable: true` within one feedback interval, and
turns run (FORWARD and REVERSE are refused until a lidar is configured: `ROBOT_LIDAR`, 3.42).
**Free the port** first: the stock `ugv_jetson` app must be disabled, or it
holds the port (3.26).

**Failure signatures:**

| Symptom | Meaning |
|---|---|
| Start-up `ValueError: mode: hardware needs ROBOT_SERIAL` | Set the port, or `SIM_MOTOR_BOARD=fake`. |
| Start-up `ValueError: SIM_MOTOR_BOARD=fake runs the simulated body as separate programs` | The URLs are unset: start `sim/body_server.py` and `sim/sensor_server.py` and set `SIM_BODY_URL` / `SIM_SENSORS_URL`, or use `service/tunnel/run.sh` (3.36). |
| Start-up `RuntimeError: no sim/body_server.py at ...` (or `sim/sensor_server.py`) | `SimBodyClient` waited 30 s for that program's `/health`: it is not running or is on another port. A sensor program that itself dies with `no simulated body state ...` waited 30 s for the body's shared memory: start the body first, with the same `SIM_BODY_SHM`. |
| Start-up `ValueError: world mode 'sim' needs the grid-world robot` | A real board with the shipped `world.mode: sim`. Add `WORLD_MODE=none`. |
| A FORWARD blocked with `Blocked FORWARD: distance=0.0cm < min=...cm (distance_sensor)`, or a standing forward `/wheels` answered `forward clamped: 0.0cm <= ...cm (distance_sensor)` | The real board with no sensors: `get_distance()` is 0.0, which reads as an obstacle at the bumper. Expected with no lidar configured (`ROBOT_LIDAR`, 3.42); turns are refused too (`scan_unusable`, 3.274; safety domain). |
| A REVERSE blocked with `rear clearance=0.0cm ... (astern_not_observed)`, or a settle ending "settle refused" | The real board with no lidar scan yet: the safety layer will not back up blind, and a straight correction either way is refused (safety domain). Expected with no lidar configured (`ROBOT_LIDAR`, 3.42). |
| `PermissionError` / EACCES on open | The user is not in `dialout`, or the udev rule is missing. |
| `get_wheel_state()` stays `usable: false` | No `1001` frames are arriving: wrong port or baud, feedback off, or another process holds the port. |
| `board_reboots` climbing | Brownouts. Check the pack and the motor stall current. |
| `set_up_resends` climbing with `board_reboots` still | Frames stopped for over 1.0 s and came back (3.451): a reboot that the clock and the odometers did not show, or a line that lost frames. Check the pack, then the serial line. |

**Rehearse the contact session's driver on the fakes** (3.331.C), under the
desktop lock, shared:

```bash
python tools/desktop_lock.py shared --why 3.331.C -- python tests/manual_contact_runs_3331.py all --firmware fork
python tools/desktop_lock.py shared --why 3.331.C -- python tests/manual_contact_runs_3331.py all --firmware stock
python tools/desktop_lock.py shared --why 3.331.C -- python tests/manual_contact_runs_3331.py first
```

Each starts the body, two sensor programs, the fake D500 and the robot
server (`ROBOT_DRIVE=direct`, `WORLD_MODE=none`, the frame log on) in
`scaled_house` (its start faces 5.8 m of open floor east) and runs every
block's conditions once (`all`) or each block's first run (`first`) with
`--auto --return`; `summary.json` under `--out` has the outcomes and times.
On the day the driver runs on the Jetson as `tools/rover/README.md` says.

## Verification

Counts are from `pytest --collect-only`, 2026-11-22.

| Test file | Tests | What it pins |
|---|---|---|
| `tests/test_board_speed_clamp.py` | 2 | Handoff 4j: an over-fast command (3.2 m/s) reaches the fake board scaled into +/-2.0 with its ratio kept, not dropped. |
| `tests/test_board_http.py` | 24 | 3.217, commands over the fake's web route, feedback over its pty: a 1 m drive with no command on the pty; `stop()` returns in under 20 ms and lands within 150 ms under 30 ms replies (200 stops); the board ends on the last command issued (1,000 seeded interleavings); a refused route raises `WheelFeedbackLost` within 0.35 s, never traps a stop, and the board's heartbeat stops the wheels; a route that returns drives again; one lost request does not trip the 200 ms heartbeat (20 runs); `set_wheel_velocity()` p99 under 2 ms; `/health`'s description; the factory's switch; the URL's shape. From its reviews: a speed the board acts on late is stopped by the repeated stop, not the heartbeat; an unanswered set-up command cannot hold a stop or let a speed past; a speed that waited out a dead route is sent as a stop; an idle-closed connection is not a failure; a failed constructor leaves no thread. |
| `tests/test_missed_reboot_3451.py` | 15 | 3.451: a reboot nobody saw gets the heartbeat and the lamps back on both firmwares and both routes; a set-up lost while the board boots goes again, the tilt too; a seen reboot gets one set-up; a silence that was no reboot starts no wheel and undoes no look; the refresh alone; its pin against the heartbeat; a dead wheel loop still stops under it; its switch; none on the web route; a person's lamps are not undone by it. |
| `tests/test_pan_tilt.py` | 30 | 3.220: the fake's gimbal rules (clamps and whole-degree `map()`, the angle in feedback only in module type 2, `T:4` RAM-only against `T:900` saved, travel at the servo's speed, `T:135`, the web face); every host command within +/-90 deg and tilt 0; the set-up's module type and centring; off is exactly as before; at rest the frame's `pan_deg` within 1.0 deg of the servo; while moving `settled: false`; a look at rest returns settled, one while the wheels turn returns at once; a board not reporting the angle gives no frame (never pan 0) and a missed reboot gets `T:4` again; a lost Wi-Fi command never reads as reached, faults within 1.75 s and recovers when the route returns; a look never changes a wheel command; the twin's `LOOK_*` through the robot server reach -90 +/- 1 deg within 1.0 s; the factory switch is off on a real board unless set; 3.220.B-C: steps inside the limits, from the measured angle after a fault, an angle required, a pan step keeps the tilt and every look levels it, a tilt never moves the pan nor hides its fault, the frame's measured tilt. |
| `tests/test_close_idempotent.py` | 5 | 3.318: `HardwareRobot.close()` and `Ld19Lidar.close()` run once; a second call neither raises nor touches the closed fd (a reused fd number is not closed), the fd reads -1 after the first, and an error closing the lidar or camera never skips the rest (the web route's flush included); a concurrent second close waits for the first. `tests/test_robot_contract.py` runs close-twice on every backend that has a `close()`. |
| `tests/test_fake_esp32.py` | 11 | R7's criteria on the ROS Driver fake: `T:1` closed loop and its +/-2.0 guard, `T:13`, `T:11` turning the PID off, `T:130` and `T:131`, the heartbeat in every mode, wheels over the wire, a severed host stopped by the board's own heartbeat. |
| `tests/test_fake_loop_order_3397.py` | 10 | 3.397's fix 2: a stop through the handler takes effect when it arrives; the heartbeat's stop drives from the loop that fires it; a reboot leaves the counters at zero; a closed board moves nothing; a new board zeroes a leftover command; a body step that raises never costs a command, a reboot or a close (`advance_errors`); a wait on the lock is not read as speed; the travel of a start and stop inside one loop, and of a stop at any phase of one, is the speed times the time to 0.1 mm. |
| `tests/test_carry_speed_3397.py` | 17 | 3.397's fix 1: fork frames carried on the odometers' speed while the speed holds, each guard on its own case; stock and reboots on `L`/`R`. |
| `tests/test_ros_driver_board.py` | 24 | 3.25: frame keys, cm odometers truncated toward zero, integer edges, measured speeds, at most one frame per 50 ms, `T:142`, `T:900`, 660 in one place, the anchor bound and its mutation, reboot absorption with no false reboot, set-up re-sent, a clear FORWARD within `STOCK_STRAIGHT_BAR_CM` (1.34). Stock turns within +/-1 deg is a NON-STRICT XFAIL with a guard: the mean of ten within 2.0, none past 6. |
| `tests/test_firmware_fork.py` | 21 | 3.28 and 3.29: the patch adds only three keys inside `baseInfoFeedback()`; it applies to `2e7df97` and compiles (both skip unless `PICAR_FIRMWARE_SRC` names a checkout, and the compile also needs `arduino-cli`); the fork's keys and units; the board clock and its wrap; frame size; the 0.1 mm bound; reboots on the board clock; partial keys read as stock; fork straights and turns. |
| `tests/test_settle_pass.py` | 8 | 3.29: fork turns within +/-1 deg, a FORWARD is a cell on either firmware, an overshoot corrected when clear, a correction toward furniture clamped, a `stop()` during the settle ends it. |
| `tests/test_frame_log_3331.py` | 39 | 3.331.B: unset or blank opens nothing and starts no thread; an unmakeable directory or a bad cap refuses to start; one file per start; a failed start closes the log. Serial: every line read once (`frame` = `frames`), every command `_send()` was given once in order with `mono <= written`, a garbage line kept as read. Web route: every `tx` id ends in exactly one 200 `dl` or `gone`, after its `tx`; `queued <= sent < answered`, `answered - sent >= 0.03` under 30 ms replies (B6); a failed request is followed by a delivered one; a refused speed logged as the zero sent. A full queue drops, counts and leaves seq gaps; a writer hung for good never blocks a producer; 500 ms writer stalls while driving leave the feedback fresh and drop nothing; the cap writes one `cap` line and one WARNING; a full disk stops the writer without raising; `/health`'s fields. From the reviews: a bad gimbal setting leaves no log open; a delivered command is never also `gone` when its repeat fails; what is queued or in flight at close is `gone`, once; repeats and retries of an expired speed say so, and `repeat` marks the requests after a delivery; a refused speed keeps `requested`; a logged command is a copy; a row after close is counted apart from the cap; a write error leaves no blank line, and a partial row is ended before the cap line; a command after close is `gone`. B7 (`timing`): a fixed single-threaded command sequence with the log on and off writes identical bytes to the fake board's port, and its web face handles identical commands, repeats collapsed. The 10-minute and stall runs through the robot server are `tests/manual_frame_log_3331.py` (numbers in the section file). |
| `tests/test_contact_runs_3331.py` | 72 | 3.331.C. On a stub server and a simulated clock: the conditions are the run-book's blocks (per-block and per-condition run counts, the held-out edge), a bad condition refused, the press plan is the server's verb plan (one 0.30 m move at speed 17, 33, 50; E0's creep one move cut at the server's 7 s `VERB_MAX_S`, 0.21 m, the constant pinned equal); C2 (the module posts only the four routes and imports no backend; a whole block calls only those, as `brain`); C5 (the odometry frozen: the cap ends each straight type at 1.2 x nominal + 1 s; a pivot whose angle never grows too); each type ends by its rule; stock pivots by time; C8 (wheels held end the run 0.75-1.2 s after the hold, three types and a pivot; Ctrl-C sends `/stop` and logs the run; `main()` exits 130 after `/stop`); C9 (every answer's `applied` and `clamped` kept, a slowed run flagged, an unslowed one not); a veto ends the run `stopped_short`; C10 (the third would-be trip stops edge, stop and press runs, off record mode not read); a person's stop waits for `yes` and resumes once (or `q`, no resume); a trip waits for Clear and never clears; the gate's refusals; the rehearsal flags refused off the fakes; the 15 % warning's re-run; from the reviews: a non-2xx answer a refusal, run ids unique across a redo and a restarted block, the CV row after a skipped last run, a gate skip logged, a pivot's stop odometry not carried forward, the firmware read per run, a press with speed 0 refused at load, an unreadable `applied` refused, a failed stop retried then flagged, Ctrl-C in the rest wait, an uncleared trip under `--auto`, the stop rule's crossing and `at_send()` timed by each reading's answer; 3.401.A: the coast one figure in conditions.yaml with the board's unset, a pivot aiming its lead short (a straight run and a lead outside [0, target) refused), the lead at the commanded rate, the fake's figure only on the fake board and the board's only on a hardware body with no house (none on any other mode or an unread `/health`, which is flagged), a driven pivot recording its lead and resting at its aim on both sources, stock pivots by time taking none, a lead not under the target refused before any post, a bad figure refused at load. On the fakes (`tests/manual_contact_runs_3331.py`'s `FakeStack`): every run type to its end on the fork (C1's sample) and stock pivots by time; C3 3 of 3; C6 (the run's frames found by its times; the stop's zero within 0.2 s of its send); C8 3 of 3 on `complex_house_hazards`' low step (no floor band, as on the day) and Ctrl-C's stop from a real driver process; C4 3 of 3 (`timing`). |
| `tests/test_robot_contract.py` | (the `hardware` backend) | `HardwareRobot` over the fake passes the backend-agnostic body contract. |
| `tests/test_guarded_verbs.py` | (hardware cases) | 3.22's guarded verbs over the fake board. |

Recorded numbers:

| Measure | Stock (3.25) | Fork, 0.1 mm (3.29) |
|---|---|---|
| Worst wheel-travel error, 30 s stop-go, 5% lines lost | 1.02 cm (1.63 in the zero bucket); speed integral alone 9.57 | 0.047 cm, 0/1028 over the bar |
| Clear turns within +/-1 deg (120) | 60/120 and 51/120 in two identical runs; worst 4.6-5.2 | 120/120 with the settle, worst 0.84; 118/120 without |
| Median turn time | 0.66 s | 0.82 s |
| Clear FORWARD, 30 cm | 117-119 of 120 within 1.0 cm, worst 1.13 | worst 0.13 cm over ten |
| Reboot mid-drive | 8/8 detected, at most 1 cm move | 8/8 from `ms`, at most 0.058 cm move |

R7's heartbeat drill (3.16, criterion 4, `tests/test_fake_esp32.py`): a
host severed mid-motion, and the board's own heartbeat stopped the wheels
1.5 s later, within one loop.

Checklist for a change:

- Run `pytest tests/test_fake_esp32.py tests/test_ros_driver_board.py
  tests/test_firmware_fork.py tests/test_settle_pass.py
  tests/test_robot_contract.py`.
- Run them again with `SIM_BOARD_FIRMWARE=fork`.
- Judge accuracy on `FakeEsp32.sent_truth` or on the body's truth, never on
  what the host reports about itself.
- A change to the patch must keep `odl` and `odr` untouched, and must
  re-record the compile size here.

## Known gaps

- **The contact driver is rehearsed on the fakes only** (3.331.C). Its hold
  abort, rest and onset thresholds read `/wheels` positions; on stock
  firmware they move in the backend's integrated estimate, unmeasured on a
  real board. A FORWARD press cannot be shorter than one 0.30 m move, so
  the board's 0.05 and 0.10 m presses are `/wheels` runs (`short`).

- **Not flashed; no real board yet.** Every number above is against the
  fake.
- **The board never reads the gimbal servos** (3.220 criterion 6,
  2026-11-26). `T:133` moves them and `T:4 cmd 2` adds `pan`/`tilt` to
  `1001`, but they read -180/+180 (servo position 0, never updated), the
  loop slows to ~219 ms and the web route times out. So `gimbal` stays off
  on the Rover: with it on, every frame is refused (no measured pan) and
  the wheels' command route goes down. The signs, the limits by eye and
  the lidar's self box with the camera panned are proven there; 3.223
  takes up the reads. Separately, once reads work: a servo that stops
  answering mid-run keeps its last position (firmware), which is caught
  only when a later goal is not reached.
- **The web route is unproven on the board** (3.217). Its tests are
  against the fake. Not known: whether an HTTP `T:1` feeds the board's
  heartbeat, whether the board's unanswered requests are lost on the way
  (as the fake models) or a busy board, and the rate with motors and lidar
  running. A request the host abandoned can still be acted on late: the
  stop is repeated three times, 50 ms apart, so a stale speed that lands
  after it runs for about one period (the heartbeat, 200 ms, is the bound
  if the repeats are lost too). A stop issued while another request is on
  the wire waits for it: at most `COMMAND_TIMEOUT_S` (0.10 s) longer than
  over serial.
  `service/tunnel/run.sh` and the fake-board programs (3.36) do not carry
  the route, so no live simulator run uses it.
- **`T:0`'s servo half is not modelled.** The firmware's `T:0` is
  `emergencyStopProcessing()` (`st.EnableTorque(254, 0)`, every bus servo,
  the pan-tilt included) then `setGoalSpeed(0, 0)` (`uart_ctrl.h` at
  `2e7df97`; settled 2026-10-18, 3.76 M2.8). The fake does the wheel half.
  The host never sends it.
- **The fake's limits.** Its PID is ideal: no `THRESHOLD_PWM` deadband, no
  dynamics. Its IMU fields are zero and its voltage is constant unless given a drain. Its loop
  and feedback timing are assumed.
- **No straight driving without a lidar.** On the car with no lidar configured and no sensors,
  every FORWARD is refused (`get_distance()` 0.0) and every REVERSE too
  (`astern_not_observed`), so no straight verb runs and no straight
  correction either; since 3.274 turns are refused as well (the car
  expects a scan), so nothing moves. The rule is the safety
  domain's ([safety engineering](../safety/ENGINEERING.md), Known gaps).
- **Stock turns miss the +/-1 degree bar.** Stock frames carry no
  timestamp, so arrival jitter limits heading. On the car, heading wants the
  gyro (`gz`) or SLAM.
- **Not reported by the backend:** the measured wheel speed in
  `velocity_rad_s` (it reports the commanded one) and the IMU. The battery
  voltage is reported since 3.70 (`get_battery()`); the fake's drain is a
  straight line, not a pack's discharge curve, and no sag under load.
- **Two hardware-day measurements:** `wheel_separation_multiplier` (the
  skid-steer effective track) and the real device path (`/dev/ttyTHS1`
  versus USB).
