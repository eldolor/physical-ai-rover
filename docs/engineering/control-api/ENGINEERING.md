---
kind: engineering
domain: control-api
status: current
verified: 2026-12-02
parent: docs/control-api/ARCHITECTURE.md
---

# Control API (the robot server) -- engineering

How the robot server is built today. What it is responsible for and why it
is a separate process behind plain HTTP is in the
[architecture spec](../../control-api/ARCHITECTURE.md). The vet,
arbitration and watchdog rules it hosts are specified in
[safety engineering](../safety/ENGINEERING.md). This document is true only
until the implementation changes.

## Implementation

| Where | What |
|---|---|
| `robot/server.py` | `create_app(config_path=None)` builds one FastAPI app with its own body (`robot.factory.get_robot`), world (`world.factory.get_world`), `SafetyController`, state dict and three asyncio tasks (`watchdog_loop`, `wheel_loop`, `battery_loop`) started in the lifespan, whose shutdown stops and closes the body first (3.268, "Shutdown" below). The module-level `app = create_app(os.environ.get("ROBOT_CONFIG_PATH"))` is what `uvicorn robot.server:app` serves |
| `robot/identity.py` | `log_identity()` logs one warning-level line at start-up (`<service> starting -- version=... git=... executable=... config=...`) and returns the dict `/health` serves as `identity`. Revision from `GIT_REVISION`, else `git rev-parse --short HEAD`, else `unknown`. `version` is the release tag in the repo's `VERSION` file (3.310), `unknown` when absent or malformed. Y18 (3.309): `configure_logging()`, and the mission trace -- `MISSION_HEADER` (`x-mission-id`), `set_mission_id()` / `clear_mission_id(only=)` / `current_mission_id()` / `mission_headers()`, `MissionTraceMiddleware` (both servers' and the local VLM's), `MissionFilter` (the operations spec has the whole) |
| `robot/ros_drive.py` | Under `drive: ros`, the body is a `RosDriveRobot`. The server detects it by `drives_by_velocity`, names each verb's driver with `robot.driving_as(driver)`, and builds `fallback_safety` over `robot.inner`. Its `stop()` returns once the wrapped body has stopped and zeroes the ROS inputs on a background thread, so neither `/stop` nor the watchdog ever waits on the bridge ([body engineering](../body/ENGINEERING.md), "The ROS drive stop") |
| `web-twin/` | `web-twin/index.html`, `web-twin/app.js`, `web-twin/strings.js`, `web-twin/js/*.js`, the stylesheets (`ui.css`, `twin.css`), `web-twin/manifest.json` and `web-twin/icons/`, served from the same origin (deployed copies come from S3/CloudFront; see [twin](../twin/ENGINEERING.md)) |

Concurrency: route handlers are sync and run on the threadpool (except
`/autonomy/heartbeat` and `/autonomy/mission-closed`, `async` on the event
loop: nothing in them waits); the watchdog and wheel loops run on the event
loop, and the battery loop does its read in a thread (`asyncio.to_thread`). `motion_lock` (a `threading.Lock`) serialises everything
that moves the body. Direct-mode verbs hold it for their whole duration and
set `state["verb_active"]`. The wheel loop takes it with
`acquire(blocking=False)` and skips the tick if a verb holds it. `/stop`
does not take it: it calls `robot.stop()`, whose `stop_count` the verb loop
checks every period (a stop landing inside one period can be overwritten:
[body engineering](../body/ENGINEERING.md), Known gaps). Under `drive: ros`
the normal verb path does not hold the lock, because its own motion arrives
back as `POST /wheels`, which needs it. The ROS-down fallback (a person's
verb on `fallback_safety`) does hold it and sets `verb_active`, exactly as
direct drive does. The watchdog calls `robot.stop()` synchronously on the
event loop; every body's `stop()` must therefore return without waiting on
the network, which `RosDriveRobot` has done since 2026-10-02.

## Interfaces

All routes take the `ROUTE_PREFIX` prefix. "Secret" means `require_secret`
applies: 401 `Missing or invalid x-app-secret header.` when
`APP_SHARED_SECRET` is set and `x-app-secret` differs.

### Motion

| Route | Secret | Request | Response |
|---|---|---|---|
| `POST /action` | yes | `{"action", "speed": 50, "duration": 0.5, "angle": 90}`, header `x-driver` | `{"executed": true, "result", "driver"}`; refusal `{"executed": false, "reason", "detail"}` (200); 400 on an unknown action. On the ROS fallback `result` gains `"via": "direct-fallback"` |
| `POST /wheels` | yes | `{"left_rad_s", "right_rad_s"}`, `x-driver` | `{"executed": true, "driver", "applied": {...}, "clamped": reason or null}`. In direct drive a zero is never arbitrated and claims nothing: from the holder it zeroes the wheels, from anyone else it gives `{"executed": true, "ignored": true, ...}`. Under ROS drive only `ros` may post, unarbitrated, and a zero is not special; refusals as above (`not_the_actuator` under ROS drive for any driver but `ros`; `unsupported` on a body without motors)  A non-finite speed (JSON's `NaN`, `Infinity`; also `/action`'s `duration`) is a 422 before the body sees it, its input left out of the reply (3.76 M1: on the car the board was sent NaN and kept its last setpoint). |
| `POST /stop` | yes | `x-driver` (its rank decides the latch and whether a goal ends; never refused); `x-stop-tap` (3.399.R: the tap's ID, 8 to 64 of `A-Z a-z 0-9 _ -`; one ID counts once; `none`: nobody tapped, so it latches and is not counted); `x-stop-ends: search` (the tap also goes to the brain's `/mission/stop`) | `{"executed": true, "result", "driver", "stop_mark"}`. A `POST /action {"action": "STOP"}`, from anyone, is answered by this route too (3.76 K1: through the verb path a person's latched nothing and ended no goal, and the brain's could be refused). Never arbitrated; feeds the watchdog; claims nothing; then, unless the driver is the brain, ends any nav2 goal from a background thread, holding `ros` wheel commands at zero until nav2 reports it over ([safety engineering](../safety/ENGINEERING.md), "Stop ends a nav2 goal") |
| `POST /safety/tilt/clear` | yes | `x-driver` (a person's rank only: else 403 `tilt_clear_not_a_person`) | `{"cleared", "was", "tilt"}`: 3.247, clears a `holding` tilt guard back to `watching`; 3.373.I: a clear that took is a `tilt_clear` row in the open mission's `robot.jsonl`; `cleared: false` from any other state (while `backing`, a person's Stop ends the back-off first) ([safety engineering](../safety/ENGINEERING.md), "The tilt guard") |
| `POST /power/shutdown` | **stricter** (3.170) | `x-driver` (a person's rank only: else 403 `shutdown_not_a_person`) | `{"started", "request"}`: a person's Stop, then 3.137's power-off, once; a repeat answers `started: false`. While the server's own shutdown signal is being handled (3.268) it is 409 `server_restarting`. With no `APP_SHARED_SECRET` it is 403 `shutdown_no_secret` wherever a power-off command is set, and served only on the stub. `request` is `/battery`'s `ladder.request` ([safety engineering](../safety/ENGINEERING.md), "A person's shutdown") |
| `POST /autonomy/resume` | yes | `x-driver` (logged); optional `{"lift", "mark": {"run", "count"}, "stops": [IDs], "start_id"}` (3.399.R) | `{"resumed", "driver", "stopped_by", "mission_id", "stop_mark"}`: lifts a person's Stop's latch (3.84); sent by the brain only when a mission starts ([safety engineering](../safety/ENGINEERING.md)). `mission_id` (3.171) numbers an autonomy driver's Start, else null. While a person's shutdown runs (3.170) it lifts nothing and answers `resumed: false`. 3.399.R: a refusal is a 200 with `resumed: false` and `refused`: `stopped_since`, `restarted`, `no_mark` or `voided`; it changes nothing. The same `start_id` twice gives the first answer |
| `POST /autonomy/resume {"lift": false}` | yes | `x-driver` | 3.163.B, a schedule's start: lifts no latch. Under one, or with a person's Stop still owed (3.448.B; `stopped_by` then reads `an earlier Stop`), it opens no mission and answers `{"resumed": false, "refused": "person_stop", "stopped_by", "mission_id": null, "stop_mark"}`, read and decided in one locked step; otherwise as above. `/health` carries `autonomy_latch` (`{by, lapsed}` or null) |
| `POST /autonomy/mission-closed` | yes (checked on the event loop) | `{"mission_id"}`, `x-driver` | `{"closed", "driver"}`: 3.171, the brain's mission is over: closes that Start's mission, only if still open and this driver's. Reports only ([safety engineering](../safety/ENGINEERING.md)) |
| `POST /autonomy/heartbeat` | yes (checked on the event loop) | `x-driver`, `x-lease-id` | `{"driver", "lease_s", "lapsed"}`: 3.145, a brain's navigator says it is alive; a nav2 goal it sends holds a lease that lapses `watchdog_timeout_s` after the last beat. Not arbitrated, moves nothing. `lapsed` tells a thawed brain its goal was ended |
| `DELETE /autonomy/heartbeat` | yes (event loop) | `x-driver`, `x-lease-id` | `{"driver", "released", "retired"}`: 3.145, the navigator's mission ended: no more beats, and a lease it holds is released (3.452: the goal is ended in this request, no latch, no lapse counted). `retired`: this server took a goal of that id, and none of its goals can be live that this release does not end, so no cancel is needed; the same on every repeat |
| `POST /autonomy/relatch` | yes | `{"by", "start_id"}` (the ID optional, 3.399.R), `x-driver` (logged) | `{"latched", "driver"}`: puts back a latch `resume` lifted for a start that was then refused (3.76 K2). Only latches; a latch set since is kept. With a `start_id` it undoes that start alone, as `/autonomy/void` |
| `POST /autonomy/void` | yes | `{"start_id"}`, `x-driver` | `{"undone", "latched", "driver"}`: 3.399.R, the brain got no answer to that start's resume. Closes its mission and puts back the latch it lifted, if no start was accepted and no Stop counted since. An ID not met yet is kept, and its resume is refused `voided`. Twice is as once ([safety engineering](../safety/ENGINEERING.md)) |

The brain passes a page's mark on (3.399.R): its `POST /mission/start` takes
`stop_mark` (`{run, count}`) and `own_stops` (IDs), its `/health` says
`stop_mark: true`, and a refused start answers `{detail, refused, stop_mark}`
([mission engineering](../mission/ENGINEERING.md)).

Actions: `FORWARD`, `REVERSE`, `LEFT`, `RIGHT`, `STOP`, `LOOK_LEFT`,
`LOOK_RIGHT`, `LOOK_CENTER`.

### Body sensing (all secret, all GET)

| Route | Returns |
|---|---|
| `/distance` | `{"distance_cm"}` |
| `/frame` | the body's frame dict; **503** with the body's message if it raises |
| `/depth` | the depth grid plus `path`: `{"indices", "clearance_cm", "source", "blocked", "veto_cm", "veto_source", "min_distance_cm", "sensor_to_bumper_cm"}` |
| `/body` | 3.277 (Y7): the body's description, `robot.body.BodyDescription.to_dict()`: `name`, `footprint` (`length_m`, `width_m`, `polygon_m`), `rotation_centre_m`, `drive` (`kind`, `max_v_m_s`, `diff`), `sensors[]` (`kind`, `name`, `mount`), `actuators[]` (the gimbal's `pan_deg`, `tilt_deg`), `verbs` (`supported`, `step_m`), `cone_width_cm`, `calibration` (`unit`, `lidar_yaw_deg`, `track_scrub`, `lidar_self_box_cm`, `sources`). Built once at the server's start; read by `RemoteRobot.describe()` |
| `/odometry` | `{"usable", "distance_m", "heading_deg"}` |
| `/wheels` | the wheel state (read by `picar_sim_hardware`) |
| `/battery` | `{"usable", "v", "at_rest", "level", "ladder"}` -- the motor board's pack voltage (3.70 E4; read by the brain against `battery_floor_v`); `usable: false`, `v: null` on a body with no board. 3.225: `at_rest` is whether no wheel turned for `BATTERY_REST_S` (0.5 s) before the reading was polled, the ladder's own test, carried inside the reading it describes (null before any poll); the brain's trip-home budget measures drain only between readings at rest. 3.137: `level` is the battery ladder's (`ok`, `low`, `reserve`, `poweroff`) and `ladder` its detail (levels, the check in progress, `poweroff_in_s` under Reserve, `samples`, `reserve_speed`, the power-off's steps, `request`); the same block is `/health`'s `battery`. Moving routes refuse `battery_reserve` (autonomy), `battery_poweroff` (everyone) and `battery_check` (autonomy, a moment) -- [safety engineering](../safety/ENGINEERING.md). ALB patterns in the kept `twin.yaml`/`teleop-robot.yaml` |
| `/scan?max_range_m=` | the scan plus `stamp_unix`: the time the request was handled, read before the scan is taken, not the capture time (3.42 / 3.76 A4: fixing it is open) |

### World (all secret)

| Route | Returns |
|---|---|
| `GET /world/pose`, `GET /world/map` | pass-through of `get_pose()` / `get_map()` |
| `POST /sim/house/random` | 3.72: the plain in-process sim only -- puts the robot in a random one of the first `RANDOM_HOUSES` (100) usable ProcTHOR houses, in place (through `robot.factory.plain_sim_house_swapper`, 3.266, so `server.py` imports no `sim.*`: `MockRobot.load_house`, `MockWorld.load_house`: motors stopped, odometry zeroed, map unknown again); returns `sim_map`, `previous`. 409 `not_sim` under any other backend, 409 `no_other_house` when no usable house other than the current one exists (3.279; `PlainSimHouseSwapper.pick` raises `NoOtherHouse`, was a 500 `IndexError`), 409 `driving` while a driver holds the robot or a verb runs, 409 `mission` for `MISSION_QUIET_S` (30 s) after the brain or nav2 last drove; never a caller-supplied name. The one reset route, and narrow on purpose |
| `GET /world/truth` | pass-through; `usable: false` off the sim. No decision may read it |
| `GET /world/error` | `{"usable", "source", "position_error_m", "heading_error_deg", "odom_position_error_m", "odom_heading_error_deg", "truth"}` |
| `POST /world/goal` | `{"x_m", "y_m"}`, headers `x-driver` and `x-lease-id` -> the world's `set_goal()`, or `{"accepted": false, "executed": false, "reason": "preempted", ...}`. Arbitrated as driver `ros`, or as the person its `x-driver` names (handoff 3b). One whose lease id was released is refused `mission_ended` (3.452). A brain's post that the bridge never answered clearly is refused `ros_unavailable`, and whatever goal it left is ended (3.452.B). A brain navigator's accepted goal gains `leased` (3.145; [safety engineering](../safety/ENGINEERING.md)). A non-finite coordinate is a 422 (3.76 M1). |
| `GET` / `DELETE /world/goal` | `get_goal()` / `cancel_goal()`. Since 3.245 the GET adds `"vetoed": {"for_s", "age_s", "n", "source"}` while its goal is active and the safety is stopping nav2's twists outright (`safety_distance` for driver `ros` with the vetted command zero: a twist only slowed or scaled, a pivot near a wall, does not count; since 3.260 one whose translation was zeroed at a confirmed drop edge (`forward`/`reverse clamped ... (drop_edge)`) counts even when its turn passes, and since 3.260.D one zeroed at a wall (`depth_grid`, `scan_footprint`, `floor_band`) too, `counts_as_halt()` (a turn clamp alone, `drop_seen` and `drop_unseen` still do not; `source` names the translation clause's tag, the edge first); one run with no gap over `VETO_GAP_S` = 1.0 s, `robot/veto_run.py`), and nothing otherwise. A goal sent (`POST`) or cancelled (`DELETE`) starts the run afresh. Read-only: it vetoes nothing. Explore gives a goal up on it (`VETO_STALL_S`, [policy engineering](../policy/ENGINEERING.md)). Since 3.230.C the GET also adds `"held": {"verdict", "for_s", "age_s", "setpoint_m_s", "wheel_m", "delivered", "clearance_cm", "clearance_source"}` while its goal is active and the wheel loop's hold run (`robot/hold_run.py`, [safety engineering](../safety/ENGINEERING.md) "The hold run") has a live run whose last held sample is at most `REPORT_GAP_S` old: `verdict` `traction` (delivered) or `not_delivered`, and only when the run's driver is `ros` (a person's D-pad or the tilt guard's back-off pushing a lip is not the goal's hold; `/health` still counts it). Reset by the same POST and DELETE. Read-only. |
| `POST /world/remap` | 3.50.D4: a person's "re-map now" (`RosWorld.remap()` -> the bridge's `POST /slam/remap`, its `x-driver` passed as `by`). Not arbitrated: nothing moves. The bridge's reply when it starts; **409** with the bridge's reason unless it is localising on a reloaded map; **501** on a world without SLAM; **503** `ros_unavailable` as `GET /world/goal`. |
| `PUT /world/hazards` | 3.239: the brain's live floor hazards `{spots: [{x_m, y_m, r_m, ttl_s}], map_id}` (house frame; at most 64, 0 < r_m <= 0.5, 0 < ttl_s <= 600, else 422), the whole set replacing the last, kept in `HazardSpots` (`robot/wedge_watch.py`) with the SLAM session. Sent at once, and with every wedge mark, as one `set_keepout` beside the live wedge spots of the same session, less any disc over the robot's centre -- except a spot that carries `core_m` (3.230.D, a held mark's half-size; 0 < `core_m` < `r_m`, else 422), which over the robot is drawn at the robot's distance less `INSIDE_CLEAR_M` (0.08 m) and left out only when that is under its core (`robot/wedge_watch.py` `drawn_r()`; the bridge still receives `{x_m, y_m, r_m, ttl_s}`). `{"accepted": true, "hazards": n, "wedges": n}`; refused `{"accepted": false, "reason"}` when `map_id` is not the robot's session or the bridge failed; 501 for a world with no `set_keepout`. Steers only: behind `require_secret` like every `/world/*` route; it moves nothing and so is not arbitrated (no `x-driver` rank, no lease) and never reaches `robot/safety.py` -- it writes keepout discs into nav2's planner, and every move nav2 then makes is vetted as before. `DELETE /world/keepout` empties it too. |
| `PUT /world/speed_limit` | 3.250 (3.244's interface): `{cap_m_s, ttl_s, reason}` (both finite and > 0, ttl at most 600 s, else 422; reason cut to 80 characters) holds autonomy's chassis speed at or under `cap_m_s` for `ttl_s`. `{"accepted": true, "cap_m_s", "ttl_s"}`; `{"accepted": false, "reason": "below_min"}` under 0.024 m/s (the motors' and nav2's floor, 0.02 m/s, rounded up to a whole verb step). A re-send replaces it and restarts its clock; it lapses on silence; `DELETE /world/keepout` ends it; a person's Stop does not. Behind `require_secret`; it moves nothing, so it is not arbitrated. Applied in `robot/safety.py` only, to the brain's, `teleop`'s, a local brain's and `ros`'s moves, never a person's or the tilt guard's back-off (the safety spec's "The speed cap"). |
| `GET /world/speed_limit` | 3.250: `{cap_m_s (null when none), left_s, reason, sets, clears}`. |
| `DELETE /world/keepout` | 3.76 K5.3: empties the server's `SpotBook` (and, since 3.250, ends the speed cap) and, when it held a live spot, sends the bridge an empty set. `{"cleared": n, "sent": bool, "detail"?}`; `{"cleared": 0, "sent": false}` with nothing marked or on a world with no keepout. The brain calls it at every mission end, after its own goal |
| `PUT /world/nogo`, `GET /world/nogo` | 3.161: a person's no-go zones for one saved map, kept as a copy and sent on to the bridge (`RosWorld.set_zones`); a person's goal inside one, or within `world/nogo.py GOAL_CLEAR_M` (0.125 m, 3.199: the bridge's grown mask reaches 0.121 m) of one, is refused `no_go_zone` (D5) before arbitration. `/health`'s `nogo` block (`frame_id`, `zones`, `sent`) is description only (`control/health.py`). Never read by `robot/safety.py`: a zone is not a veto, and the D-pad is never refused for one. **Except `kind: "stairs"` (3.243)**: the set's stairs zones are first written to `<ROBOT_STAIRS_DIR>/<frame_id>.json` (default `recordings/stairs`; removed when the set holds none; **507** if it cannot be written, and nothing is changed) and handed to the stairs guard, a veto on every path ([safety engineering](../safety/ENGINEERING.md), `stairs_clearance`). `GET /world/nogo` and `/health` carry its `stairs` block: `{state: none|armed|stale|lost|unplaced|no_pose|not_current, frame_id, zones, damaged, stored_maps, pose_age_s, margin_m, reach_m}` (description only; `pose_age_s` is null when no pose was ever placed, and when the last was placed from a pose older than the wheel history, which counts `stale`: 3.251). Full table: `docs/engineering/world/ENGINEERING.md`. |

Goal routes answer **501** on a world without `set_goal` (anything but
`WORLD_MODE=ros`).

### Teleop, sim-only, static

| Route | Secret | Behaviour |
|---|---|---|
| `POST /teleop/frame` | yes | `{"image_base64" (at most 4 MB as base64, 3.90 E), "media_type"}` -> `{"received": true, "seq"}`; **400** if the body has no `push_frame` |
| `GET /teleop/frames?after=<seq>` | yes | 3.90 E: the teleop body's kept frames (the last 16) newer than `seq`, oldest first -> `{"frames", "latest_seq", "lost", "reset", "boot_id"}`. For the brain's walk recorder; decisions read `/frame`. `latest_only=true` answers `{"latest_seq", "boot_id"}` without frames (the start's probe). Each frame's `metadata.boot_id` names the body's life, so a decision is never joined across a restart. `lost` counts frames that fell out of the buffer; `reset` and `boot_id` say the robot server restarted. **400** if the body keeps no frames |
| `GET /sim/objects` | yes | `{"sim_time_s", "objects": [{"x", "y", "name", "mover"}]}`; **501** with no simulated house (searched through `.inner` up to 3 levels) |
| `POST /sim/battery` | yes | 3.163.B: `{"v"}` (0-30) sets the simulated pack (`SimBattery.set_v`), answers `{"v"}`; **404** on a robot with no simulated pack. A harness's injected Low |
| `POST /sim/objects/move` | yes | `{"src": [x, y], "dst": [x, y]}`; 422 if not pairs, 409 if the move is illegal. Both sim routes answer with `GridWorld.describe_objects()`; under the fake board (3.36) they are forwarded to the body program's own `/sim/objects` routes through `RemoteGrid` |
| `GET /`, `/app.js`, `/ui.css`, `/twin.css`, `/strings.js`, `/js/<name>.js`, `/manifest.json`, `/icons/icon-192.png`, `/icons/icon-512.png`, `/icons/apple-touch-icon.png` | no | the twin. `/`, `app.js`, the stylesheets, `strings.js` and the modules are served `Cache-Control: no-cache`; `/js/` answers 404 for any name that is not a plain `*.js` file in `web-twin/js/` |

### `GET /health` (no secret)

`status`, `seconds_since_last_command`, `drive` (`mode`,
`verbs_through_ros`, `wheel_posts_from_ros`, `ros_up`, `bridge_up`,
`ros_post_age_s`), `watchdog_timeout_s`,
`wheel_loop` (`moving_ticks`, `late_ticks`, `max_dt_s`, `period_s`),
`wheel_hold` (3.230.C: the hold run's `holds`, `not_delivered`,
`no_feedback` counts and its `last` record; description, never a verdict),
`motor_board` (the body's `feedback_status()`, or null for a body without
a board: `fresh`, `age_s`, `stale_after_s`, `frames`, `board_reboots`,
`stale_zeroed`, `frames_dropped`, `last_drop`, `fork_firmware`, `track_scrub`, `link_error`; 3.34),
`goal_lease` (`owner`, `lapses`, `last_lapse`, `lease_s`; 3.145), `nav2_hold` (`held`, `why`, `held_s`: nav2 held at zero while a goal is ended; description, never a verdict; 3.452.B), `tilt` (the tilt guard's `status()`, 3.247), `lidar` and `camera` (the body's
`lidar_status()` / `camera_status()`, or null; 3.42, 3.90 A), `battery` (`/battery`'s `ladder` block; 3.137),
`autonomy_latch`, `stop_mark` (`{run, count}`, 3.399.R: persons' Stops counted in this run, read in one step with the latch), `stop_owed` and `stop_file` (`ok`, `failed`, `off`; 3.448.B: a person's Stop that holds schedules, and the file that keeps it; description, never a verdict), `nogo`, `min_distance_cm`, `mode`, `sim_map`, `identity`,
`seconds_since_watchdog_poll`, `watchdog_poll_interval_s`, `driver`,
`authority_holder`, `refusal_counts`, `last_refusal` (with `seconds_ago`),
`last_stop_reason` and `watchdog` (3.164; [safety engineering](../safety/ENGINEERING.md)),
`env_label`. **Never a 500 for a non-finite number** (3.251): FastAPI encodes
with `allow_nan=False`, so `health()` returns `finite_answer("/health", ...)`
(`robot/server.py` `finite_for_json()`): every `inf`/`nan` in any block is
answered as null (numpy's float32/float16 too), and the server warns once per
process for each path, list indices folded to `[]`
(`/health: non-finite value at <path> answered as null (3.251)`) so the source
is still seen. `GET /world/nogo` and `POST /safety/tilt/clear` are answered the
same way. Found on the Rover
(2026-11-30): the stairs guard's `pose_age_s: inf` made every `/health` a 500
and the twin went dark. `sim_map` is `robot.world.map_name`, the name
`sim/maps/__init__.py`'s `build_world()` stamps on the house it built, read
through the wrappers' attribute forwarding. It names that house for any body
standing in one: `mode: sim`, and `mode: hardware` with
`SIM_MOTOR_BOARD=fake` (3.33's G4 configuration; since 3.36 the house is in
`sim/body_server.py`'s process and `robot.world` is `sim/body_client.py`'s
`RemoteGrid`, which reports the name the body program's `/health` gave). It is null when no sim
house stands behind the body (`mode: teleop`, a real board). Changing
`SIM_MAP` after start-up does not change it. Until 2026-10-02 it re-read
`SIM_MAP` and only under `mode: sim`, so under the fake board it was null and
the live ROS suites skipped (`docs-review/SPEC-REVIEW.md` finding 2).
`control/health.py` marks the robot UNHEALTHY when
`seconds_since_watchdog_poll > watchdog_poll_interval_s x 10`, and under
`drive.mode: ros` when `drive.ros_up` is false; every other field is
description.

### Control loops

| Loop | Period | Each period |
|---|---|---|
| `watchdog_loop` | `WATCHDOG_POLL_INTERVAL_S` | Stamp `watchdog_polled_at`; unless this wake came more than three periods late (skipped once, never twice running), end a lapsed or released goal lease (`lease_lapsed()`, 3.145) and record a hung brain (`note_hang()`, 3.164); then skip while `verb_active`; if `now - last_command_at > watchdog_timeout_s`, call `robot.stop()` and record a `watchdog` refusal once per silence |
| `wheel_loop` | `WHEEL_LOOP_INTERVAL_S` | If the lock is free and the wheels are usable: zero command -> `pass_time(dt)` (sim movers); otherwise count the tick (late past twice the period), `vet_wheel_velocity()`, apply the vetted speeds if they differ (never over a `/stop` that landed meanwhile: `stop_count`, 3.76 A2), record a `safety_distance` refusal once per command, feed the hold run (3.230.C: the vetted translation and this period's wheel reading; a zero command idles it), then `advance(dt)`. An exception is logged and the loop goes on |
| `battery_loop` | `BATTERY_POLL_S` | 3.137: `battery_poll(force=True)` in a thread: read the pack, feed `BatteryLadder.observe()`, act on what it answers ([safety engineering](../safety/ENGINEERING.md), "The battery ladder"). While it runs, the moving routes do not poll |

The periods and the late-tick rule are safety parameters, listed in
[safety engineering](../safety/ENGINEERING.md).

### Shutdown (3.268)

A graceful shutdown commands a stop. Before 3.268 the lifespan only cancelled the loops,
and SIGTERM stopped the wheels only by silence: the board's heartbeat, 282-378 ms after
the signal over 20 runs at `2c3bcf11`.

* **At the signal.** In the lifespan's start-up, on the main thread, `install_signal_stop()`
  chains a handler in front of the server's own handlers for `SHUTDOWN_SIGNALS` (SIGTERM,
  SIGINT); under uvicorn, that is `handle_exit`.
  * It is installed only over a Python handler: a signal left at `SIG_DFL` or `SIG_IGN` is
    left alone, and so is a lifespan run off the main thread (TestClient's portal).
  * The handler only sets an Event and then calls the handler it replaced, so SIGINT and a
    second SIGTERM behave as before.
  * A thread started at start-up waits on the Event and runs `signal_stop()`. That is 3.170's
    shutdown minus the power-off: `batt["requested"]` (by `DRIVER_SHUTDOWN`,
    `server-shutdown`, unless a person's shutdown set it), then the `/stop` route's function
    as a person's Stop. Its `last_stop_reason` keeps `person_stop` with that driver; the
    detail reads `the robot server is shutting down (signal N)`. A nav2 goal's end is
    started on its own thread; the lifespan's `finally` waits for it (step 3, 3.324).
  * It runs on a thread because the handler runs on the event-loop thread, which may hold
    `goal_gen_lock`, the body's write lock or threading's own lock.
* **Why at the signal.** uvicorn reaches the lifespan's shutdown only after its 0.1 s tick
  and a fixed 0.1 s sleep, so a stop there landed 173-199 ms after the signal.
* **The window.** Until the socket closes, moves are refused as in a person's shutdown
  ([safety engineering](../safety/ENGINEERING.md), "A shutdown signal"). A stop always
  answers.
* **The lifespan's `finally`.**
  1. `uninstall_signal_stop()` puts the replaced handlers back (only where ours is still
     installed) and waits up to `SIGNAL_STOP_WAIT_S` (1 s) for a signal stop already in
     flight.
  2. `shutdown_stop()` calls `robot.stop()`, then `close()`, each guarded. The `close()` is
     the body's own, or under `drive: ros` the wrapped body's (`robot.inner`); a body with
     none is only stopped.

     Before `close()`, the writers still running are waited for; each wait that runs out is
     logged:
     * within one `SHUTDOWN_DRAIN_S` (1 s): a body verb counted in `body_verbs` (under
       `drive: ros` it holds no lock), then `motion_lock`, which covers a direct verb or pan
       (it ends on the stop) and a `/wheels` write;
     * `battery_lock` on its own `SHUTDOWN_DRAIN_S`: a poll, whose CHECK writes a stop.

     Both locks are then kept, so no poll or move starts again against the closed body (a
     poll's thread outlives its cancelled loop). A closed body is not reused; a body with no
     `close()` returns before taking them. Under uvicorn the requests are already drained by then; a `/stop` in flight in an
     app stopped in process is not waited for. A power-off that is asked for or running keeps
     the body open (the ladder at Power-off, a person's request, or `poweroff_calls`; 3.137,
     3.170): it stops the wheels itself, and the process exit closes the body. If the signal's
     stop is still running past `SIGNAL_STOP_WAIT_S`, `close()` is skipped (logged) and the
     process exit closes the body. The whole `finally` is synchronous on purpose: while it
     runs, no loop can touch the body.
  3. **A nav2 goal's end (3.324).** Right after `shutdown_stop()`'s `robot.stop()` (also when
     it raised), before the drain, `start_shutdown_goal_end()` makes sure the Stop's
     goal-ending loop (`_end_goal_after_stop`) runs: the one already running (the signal's
     Stop, or a person's Stop just before), else 3.97's `begin_goal_end()`, only while a goal
     is pending or active and skipped under `drive: ros` with ROS down. Its goal read is a
     bridge request, so it runs on its own thread. After `close()`,
     `wait_shutdown_goal_end()` waits until that loop has seen nav2 report the goal neither
     pending nor active (`goal_stop["over"]`) or a newer loop superseded it, at most
     `SHUTDOWN_GOAL_WAIT_S` (1 s, no longer than `SIGNAL_STOP_WAIT_S`) from the wait's own
     start, so a drain that ran long does not use it up (review). Past
     that it logs and goes on; the daemon threads die with the process. The wheels never wait
     on the bridge: the cancel comes after the stop.
  4. Then the loops are cancelled.

  So a shutdown that arrives without a signal still stops. Neither call takes `motion_lock`,
  so a direct verb holding it ends on the `stop_count` change (3.22) and does not delay the
  shutdown.
* **Launchers.**
  * `service/tunnel/run.sh` starts `python -m robot.locked_serve uvicorn robot.server:app`;
    uvicorn runs in that process. `run.sh`'s cleanup sends SIGTERM, and systemd's
    `picar-stack` runs `run.sh`.
  * The evaluation harnesses run plain `python -m uvicorn`.
  * `--workers` is used nowhere.
  * The drill below covers both launchers.

`last_command_at` is fed by `/action` (at the start and again at the end of
a direct verb), `/stop`, and `/wheels` (an actuator post under ROS drive, or
an accepted non-zero direct command; a zero direct command never feeds it).
Sensing reads never feed it.

### Wedge watch (3.68)

nav2 never sees a refusal, so a plan the safety layer will not drive is
kept until the goal times out. `robot/wedge_watch.py`'s `WedgeWatch` is fed
every `/wheels` post from driver `ros`, under `motion_lock`, with the
command and `vet_wheel_velocity()`'s reason. `HOLD_S` (3.0 s) of forward
commands clamped by the safety layer, with no forward command executed
between and no silence over `GAP_S` (1.0 s), is a wedge; it re-arms for
another `HOLD_S`. A clamp whose reason is `*_not_observed` (3.144: the lidar
stalled, nothing seen ahead) is neither a clamp nor progress: the run is left
as it stands. On a wedge the server starts a thread (`mark_wedge`, so
the 20 Hz post never waits) that, only while `goal_in_progress()` and on a
world with `set_keepout`, reads the pose and adds a disc of the body's
`spot_r_m(footprint, ahead)` (3.316: the ahead less the half-length less `SPOT_GAP_M` 0.02 m,
down to the cm: 0.15 m for every body at its own ahead) centred the body's `spot_ahead_m(footprint)`
ahead (3.325: the half-length + `SPOT_GAP_M` + `SPOT_REACH_M` 0.15 m, up to the cm: 0.30 m on the
Rover, 0.33 m on `tests/fixtures/bodies/large`; with it no body is too long for a spot, where
3.316's fixed 0.30 m left one longer than ~0.54 m with none) -- clear of the chassis' own nose and
corners (`tests/test_body_outline_3325.py`, every fixture body) -- to `SpotBook` (`SPOT_TTL_S`
300 s, at most `MAX_SPOTS` 8), then sends the whole live set through
`RosWorld.set_keepout` to the bridge's `POST /nav/keepout`. Since 3.83 a
spot within two radii (`SpotBook.dedupe_m`, 0.30 m on the Rover; 3.83's `SPOT_DEDUPE_M` until 3.325) of a live one sends nothing (3.68 had
re-marked one spot up to 30 times), a spot the bridge did not take
(an error, or `accepted: false`) is undone (`drop_last` restores the book
as it was, including a spot the add trimmed), so the next wedge there can
still mark it, and a new SLAM session (`map_id`, read with the pose the spot
is placed on; a restarted bridge has no spots) starts the book empty.
`set_keepout(spots, map_id=...)` sends nothing when the bridge is already
on another session (the spots would be converted on the wrong anchor). `RosWorld.set_keepout` converts on the
bridge's current session's anchor and names that session; a bridge on
another one answers 409, read as `accepted: false` (as `set_goal`, 3.76
H1-12). It logs one
`keepout: marked ...` warning a mark, or `keepout: not marked (...)` on a
failure, including a reply with `accepted: false`. Marks from one server
are sent one at a time (`spot_lock` is held across the post), so a slow
bridge cannot receive an older set after a newer one. It moves nothing and
changes no vetting. A mission's end clears the book (`DELETE /world/keepout`,
3.76 K5.3): the book is emptied whatever the bridge answers, a lost clear is mended by
the next mark's whole-set post, or else lasts until the bridge's 300 s
expiry, as before; `mark_wedge` re-reads
`goal_in_progress()` under `spot_lock`, so a mark whose pose was read as the
mission's goal ended is dropped rather than outliving the clear. nav2's global costmap lists the `KeepoutFilter` since
3.83 (`nav2.yaml`); backing out of a wedge is the brain's (explore's
`STALL_S` cut).

## Parameters and configuration

| Key / variable | Default | Read | Why / effect |
|---|---|---|---|
| `safety.*`, `WATCHDOG_POLL_INTERVAL_S`, `WHEEL_LOOP_INTERVAL_S`, `ROS_SILENCE_S` | see safety | `create_app` | Canonical values and reasons in [safety engineering](../safety/ENGINEERING.md), Parameters. This server reads them, passes the `safety.*` keys to `SafetyController`, and publishes `min_distance_cm`, `watchdog_timeout_s`, `watchdog_poll_interval_s` and the wheel loop's `period_s` on `/health` |
| `server.allowed_origins` | `["*"]` | `create_app` | CORS origins; methods `GET`, `POST`, `OPTIONS`; all headers. The brain reads the same list (Y19 S3, 3.267) through the same parser, `config/schema.allowed_origins()` (3.267 item 3): a malformed list stops both servers with the same `ConfigError`. An origin with spaces around it is refused by both (3.273) |
| `mode` / `ROBOT_MODE`, `drive.*` / `ROBOT_DRIVE`, `SIM_MAP`, ... | | `robot/factory.py` | Body selection: see [body engineering](../body/ENGINEERING.md) |
| `world.mode` / `WORLD_MODE` | `sim` in yaml; `none` in code | `world/factory.py` | See [world engineering](../world/ENGINEERING.md) |
| `APP_SHARED_SECRET` | unset (gate inert) | `require_secret`, and passed to the ROS wrapper | Shared secret, compared with `hmac.compare_digest` (Y19 S1, 3.267): `_secret_matches()`: a non-ASCII secret is admitted in either form a client sends it (Starlette decodes a header as latin-1): a browser's fetch, one latin-1 byte a character (the decoded text is the secret), or curl/httpx's UTF-8 (the header's latin-1 bytes are the secret's UTF-8); both compares always run (3.267 open work 6); `require_shutdown_secret` the same. Set but blank (whitespace only) or with no UTF-8 bytes (a lone surrogate, set after start), both gates admit no one, a 401, never the same spaces nor a 500 (`_gate_closed()`); `create_app()` refuses a secret with no UTF-8 bytes before any backend is built (`robot/secret_gate.refuse_unusable_secret()`, which also warns once on a blank one; 3.267 open work 8). A blank secret still counts as none for `refuse_open_hardware()`. **`mode: hardware` refuses to start without it** (`refuse_open_hardware()`, `RuntimeError` before any backend is built; Y19 S2). **The brain refuses a non-loopback bind without it** (`refuse_open_lan()`, first in `create_app()`; the bind is read from uvicorn's `--host`/`UVICORN_HOST`; 3.285) |
| `PICAR_INSECURE` | unset | `refuse_open_hardware()`, `refuse_open_lan()` | Exactly `1` lets `mode: hardware` (or the brain on a non-loopback bind) start with no secret, every route open, and logs a warning. Anything else is not the opt-out. The suite's fake-board fixture (`SimPrograms`) sets it |
| `ROUTE_PREFIX` | `""` | `create_app` | Prepended to every route |
| `ROBOT_CONFIG_PATH` | unset | module `app` | Alternate `config/robot.yaml` (set but empty is unset, 3.273); used by `tests/test_watchdog_integration.py`. The brain's module-level `app` honours it by the same rule since 3.267 item 3. `create_app` loads it once through `config/schema.py` (3.269) and hands the one `RobotConfig` to both factories: an unknown key or an out-of-range safety number fails the start, and no default for what it reads is written in `robot/server.py` |
| `ENV_LABEL` | `""` | `/health` | Environment banner in the twin |
| `GIT_REVISION` | unset | `robot/identity.py` | Build revision in images without `.git` |
| `PICAR_LOG_LEVEL` | INFO (Y18; unset was "logging left as found" before 3.309) | `configure_logging()` in `robot/identity.py`, called by both `create_app`s | One stderr handler on the root logger, always, at that level, lines `<epoch> <LEVEL> <logger> mission=<id> <message>`, the `httpx` logger held at WARNING or above, a value that is not a level warns and is INFO; `tests/demo_explore.stack()` sets INFO for the brain and WARNING for the robot server (3.45). The operations spec has the line and the mission trace |
| `LOG_FORMAT` | text | `configure_logging()` | Y18: `json`, one JSON object a line (`t`, `level`, `logger`, `msg`, `mission_id`) |

## Procedures

**Run it locally:**

```bash
uvicorn robot.server:app --port 8000
curl -s localhost:8000/health | python -m json.tool | head
curl -s -X POST localhost:8000/action -H 'x-driver: twin-dpad' \
     -H 'content-type: application/json' -d '{"action": "FORWARD"}'
```

Expected: the log's first line is
`vision-picar robot server starting -- version=<VERSION> git=<rev> ...`; `/health` shows
`"mode": "sim"`, `"sim_map": "starter_house"`, `"drive": {"mode": "direct", ...}`;
the FORWARD answers `{"executed": true, ...}` or, against a wall,
`{"executed": false, "reason": "safety_distance", ...}`.

**With the brain and the twin:** start `uvicorn control.brain_server:app
--port 8001` too, open `http://127.0.0.1:8000/`, and set both URLs in
Settings. `bash service/tunnel/run.sh` starts the robot (8000), the brain
(8001, `ROUTE_PREFIX=/brain`) and the fan-out proxy (8080) for the deployed
twin; it reads `APP_SHARED_SECRET` from `~/.vision-picar-local-secrets`
(see [operations](../operations/ENGINEERING.md)).

**Under ROS drive:** `ROBOT_DRIVE=ros uvicorn robot.server:app --port 8000`
with the container running (`service/slam/README.md`). `/health`'s
`drive.ros_up` turns true at the actuator's first `/wheels` post. Another
session may already own ports 8000/8090; take your own ports, ROS domain and
container from `eval "$(python tools/plan_section.py env)"`
(`docs/guides/PARALLEL-SESSIONS.md`).

**Reset the robot:** restart the server. There is no reset route on any
body but the plain in-process simulator, whose `POST /sim/house/random`
(above) puts it in another house.

**Failure signatures:**

| Symptom | Meaning |
|---|---|
| 401 on every route but `/` and `/health` | `APP_SHARED_SECRET` set; the client is not sending `x-app-secret` |
| 503 on `/frame`, other routes fine | The camera, not the server: a stalled teleop phone, or no camera driver on hardware |
| 400 on `/teleop/frame` | Not `mode: teleop` |
| 501 on `/world/goal` or `/sim/objects` | Not a ROS world, or not a sim body |
| `ValueError` at start-up about world mode `sim` | A body with no sim house (`mode: teleop`, or `mode: hardware` on a real board) under the shipped `world.mode: sim`; set `WORLD_MODE=none`. With `SIM_MOTOR_BOARD=fake` the message names `SIM_BODY_URL`: the house is in another process (`PLAN-ros-alignment.md` 3.36), so `MockWorld` cannot cast over it; use `WORLD_MODE=ros` or `none` |
| `ValueError` at start-up: `SIM_MOTOR_BOARD=fake runs the simulated body as separate programs` | `SIM_BODY_URL` / `SIM_SENSORS_URL` unset. Start `sim/body_server.py` and `sim/sensor_server.py` first, or use `service/tunnel/run.sh`, which does (3.36; [simulator engineering](../simulator/ENGINEERING.md)) |
| `RuntimeError: no sim/body_server.py at ...` (or `sim/sensor_server.py`) at start-up | The robot server waited 30 s for that program's `/health` |
| FORWARD vetoed everywhere under the fake board, the scan `usable: false` | The sensor programs' safety bundle is older than `SENSOR_STALE_S` (0.15 s): the first program in `SIM_SENSORS_URL` is dead or overloaded. Fail-safe by design (3.36) |
| `/health` `sim_map` null where a live suite expects a house | No sim house behind the body. The live ROS suites skip on it; a skip is not a pass |
| `seconds_since_watchdog_poll` growing | The watchdog task is dead; restart the server |
| `wheel_loop.late_ticks` > 0 | The event loop was starved while the wheels turned. A sync route's plain return value is encoded (`jsonable_encoder`) on the event loop, so a large reply returns a response built in the route (3.87: `/world/map`, 131-218 ms a fetch on the Jetson before; its body is now `map_json()`, the same bytes encoded in slices, and since 3.123 an unchanged map is a 304 on its ETag) |
| `/action` or `/wheels` refused `no_feedback`; `motor_board.fresh` false | The motor board has not reported for `stale_after_s`. `link_error` set: the serial line is gone. Null, with `age_s` growing: the board hears commands and no longer reports. Nothing moves until frames return |

## Verification

| Test (collected) | What it proves |
|---|---|
| `tests/test_auth_gate.py` | Y19 (3.267): both gates compare in constant time, a hardware robot refuses to start open, the brain's CORS from config, Bedrock's IAM scope, `run.sh`'s secrets-file mode |
| `tests/test_server.py` (24) | Routes, 400 on unknown action, the secret gate (protected routes 401, `/health` and `/` open), CORS headers, `ROUTE_PREFIX`, teleop push/pull and 503 on a stall, sensing does not feed the watchdog, the twin's script |
| `tests/test_shutdown_goal_wait.py` (8) | 3.324: under the stub bridge with its cancel slowed to 0.2 s, a shutdown with a live goal, with SIGTERM and with no signal, has reached the bridge's cancel when the lifespan returns (both red at `816533e8`); `timing`: a `close()` slower than the bound does not use up the wait (red with the bound timed from the goal end's start); with no goal it does not wait; a hung cancel and a hung goal read hold the shutdown at most `SHUTDOWN_GOAL_WAIT_S` + 0.5 s; the bound is no longer than `SIGNAL_STOP_WAIT_S`; the body's stop is recorded before the cancel |
| `tests/test_shutdown_stops.py` (19) | 3.268: through the real app, a shutdown stops then closes the body (red at `2c3bcf11`); a stop or close that raises does not stop the shutdown; a wrapper's `inner` is closed; a verb holding `motion_lock` ends on the stop. On the main thread: a SIGTERM stops the wheels at once and still reaches the replaced handler; inside the window a brain, a person and a verb are refused (a person `shutting_down`), ROS's post is held at zero, and `/stop` answers; SIGINT and a second SIGTERM reach the replaced handler, with one stop; a failing stop still lets it through; `SIG_DFL` and a portal thread are left alone; a person's Shut down inside the window is a 409 `server_restarting`; a running power-off keeps the body open; a signal stop slower than its wait is never closed under. Live (the drill, both launchers): the board's zero is a command (`T:1`), not the heartbeat; `timing`: max <= 100 ms over 5 runs |
| `tests/test_watchdog_integration.py` (6) | The watchdog and its liveness against a live `uvicorn` subprocess, `sim.realtime`, and the health command against it |
| `tests/test_authority.py` (13), `tests/test_wheels_command.py` (8), `tests/test_goal_arbitration.py` (12), `tests/test_ros_fallback.py` (10), `tests/test_stop_cancels_goal.py` (13) | Arbitration, `/wheels`, goals and the ROS fallback through a real app |
| `tests/test_health.py` (25) | `control/health.py`'s verdict rules over `/health`, including ROS down under `drive: ros` (handoff 4e); `room_label_source` described, never judged (3.70 S2); `stop_owed` and `stop_file` described, never judged (3.448.C) |
| `tests/test_health_sim_map.py` (4) | `sim_map` names the house built, for `mode: sim` and `mode: hardware` with the fake board; null for teleop; unchanged by a later `SIM_MAP` |
| `tests/test_health_nonfinite.py` (5) | 3.251: through the real app, a pose older than the stairs guard's wheel history (red on `dev` `e1eda9a7`: a 500) -- `/health` and `GET /world/nogo` answer 200 with `stairs.state: "stale"` and `pose_age_s: null`; the guard still counts it stale (`_good_at` stays -inf) and reads a finite age once a fresh pose places it; `inf`/`nan` planted in four blocks (battery, tilt, lidar with nested lists, camera) read null through the app's encoder, each field warned once (indices folded); numpy float32/float16 non-finite read null; `POST /safety/tilt/clear` never a 500; `finite_for_json()` leaves every other value as it was |
| `tests/test_ros_drive.py` (28) | Among the ROS wrapper's tests, a stop that returns in under 0.1 s against a hung bridge ([body engineering](../body/ENGINEERING.md)) |
| `tests/test_r2_routes.py`, `tests/test_ros_goals.py` | `/wheels`, `/scan`, `/world/truth`, goal conversion |
| `tests/test_bridge_keepalive.py` (7) | The bridge polls this server over kept-open connections (3.24 G1) |
| `tests/test_http_rate_live.py` | Live HTTP rate: a bare app holds 200 Hz at p99 1.6-4 ms over the Docker hop; this server's 20-34 ms p99 tail is the simulator sharing the process (3.17). Skips without the stack |
| `tests/test_serverless_routes.py`, `tests/test_static_assets.py` | The deployed vision and walks Lambda routes, and the static files the S3/CloudFront pages reference. **Not this server's routes**: the deployed twin reaches them through `service/tunnel/`'s proxy, which forwards every path except `/brain/...` and `/vision/...` to this server (`tests/test_tunnel_proxy.py`) |
| `tests/test_ui.py` | The twin in a real browser against this server's routes, including the ngrok header the tunnel needs. Skips without `playwright install chromium` |
| `tests/test_ros_containment.py` | No `rclpy` outside `service/slam/` |

Change checklist for a new route: put it under `/world/` if it is about the
house; protect it with `require_secret` unless a load balancer must reach
it; answer an unsupported body or world by name (400/501/`unsupported`); add
the 404 rule to `RemoteRobot`/`RemoteWorld`. If the deployed twin calls
it, no route list needs editing (`service/tunnel/proxy.py` forwards every
path to this server except `/brain`, `/brain/...`, `/vision` and
`/vision/...`, which a robot route must therefore never use); cover the twin's use of it in
`tests/test_ui.py`.

## Known gaps

- **3.324: a nav2 goal may still outlive a restart when the bridge is slow.** The lifespan
  waits at most `SHUTDOWN_GOAL_WAIT_S` (1 s) for the goal's end; a bridge that does not answer
  in that time leaves the cancel to a daemon thread the exit kills. A SIGKILL or a power cut
  waits for nothing. And a goal read that fails once in a shutdown with no goal-ending loop
  running reads as no goal (`goal_in_progress()`'s None): no loop starts, nothing is retried
  (the Stop's own loop retries; this read does not). (3.268 left the end unwaited, and a
  shutdown with no signal started none.)
- **3.268: a person's Shut down inside a signal's 100-200 ms exit window is refused** with
  409 `server_restarting`. The twin says "The robot is restarting. Try again in a moment." (3.292) and clears its
  banner. The server is exiting; a power-off started then would be cut off part-way, or
  have the body closed under it.

- **CORS omits `DELETE` and `PUT`**, so a cross-origin browser cannot cancel
  a goal with `DELETE /world/goal`, nor call `DELETE /world/keepout`,
  `DELETE /autonomy/heartbeat` or `PUT /world/nogo`. The twin calls none of
  them on this server today; the brain does, server to server, where CORS
  does not apply.
- **No reset route**, deliberately, but for the sim-only
  `POST /sim/house/random` (3.72, narrow on purpose); a test needing a fresh
  robot builds a fresh app.
- **Unnamed and teleop drivers under ROS drive** were refused until
  2026-10-05; each now drives on its rank's ROS input (`ros_input_for()`).
  The closed gap is recorded once, in
  [safety engineering](../safety/ENGINEERING.md), Known gaps.
