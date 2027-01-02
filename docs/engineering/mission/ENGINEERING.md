---
kind: engineering
domain: mission
status: current
verified: 2026-11-22
parent: docs/mission/ARCHITECTURE.md
---

# Mission -- engineering

How the brain service is built today. The what and why -- two processes,
three separate failsafes, the halt gate, the outcome set -- are in the
[architecture spec](../../mission/ARCHITECTURE.md). This document is true
only until the code changes, and is updated in the same commit that changes
it. `AGENT-HARNESS.md` is the long-form walkthrough of the tick and its
threads; where it and this file disagree, check the code.

## Implementation

| File | What it does |
|---|---|
| `control/brain_server.py` | FastAPI app (`create_app()`, module-level `app`). One mission slot in a `state` dict, the asyncio `mission_loop()` that runs `runner.tick` on a worker thread under B3.3's deadline (awaited through `_tick_within`, never `asyncio.wait_for`: Python 3.10's, the Jetson's, swallows a cancel that lands as the tick ends, so a brain Stop was lost; 2026-11-01), start-time validation, the policy wiring (`vision_fn_for`, `_tiered_vision_fn`), and the health route. |
| `control/mission_runner.py` | `MissionRunner` (lifecycle, outcomes, status, B3.2), `_HaltGate` (a `RobotInterface` wrapper), `call_with_timeout()` (daemon-thread timeout), the outcome constants and `POLICIES` / `VISION_POLICIES` (the built-ins, copied from the registry at import; nothing in `control/` reads them since 3.317). |
| `control/mission_policies.py` | 3.295 (Y16): the `MissionPolicy` protocol, `BuiltinPolicy` (a policy from fields), the four built-ins (`BUILTINS`: `frontier`, `vision`, `tiered`, `explore`) and the registry (`register()`, refusing a taken name or a non-policy; `unregister()`, refusing a built-in; `names()`, `vision_policies()`, `policy_for()`, whose unknown-name `ValueError` is the runner's message from before; `schedule_policy(job, name)`, 3.322: a schedule's policy, a survey's refused without `runs_survey`). |
| `control/debrief.py` | 3.359: the end-of-mission debrief. `DebriefRecorder` (fed by the runner: steps, cloud answers, tick time, vision wall clock, odometry, coverage samples; bounded) and its `build()`, the debrief dict; `fit()` keeps it within `DEBRIEF_MAX_BYTES` (16,000). Imports `control/admin_prices.py` for prices. |
| `control/reconfirm.py` | 3.53: `Reconfirmer` (one late identity check for one finished runner, on a daemon thread: free `GET <vision_url>/health` probes, then ONE paid `runner.late_ask()`; bounded by `reconfirm_window_s` and two paid attempts; `cancel(reason)` records `dropped`) and `health_probe()`. 3.56: `CloudWatch` (`status.cloud`: `unknown` / `reachable` / `unreachable` since a time, from the same free probe, only while a cloud-policy mission runs). Never touches the robot. |
| `control/shutdown_stop.py` | 3.434.F: `ShutdownStop`, the `/stop` a brain sends at the signal that ends it. "A shutdown while a mission runs" below. |
| `control/stop_sent.py` | 3.448: `StopSent`, one `/stop` of the brain's: out, then answered or failed. "A Stop the robot server does not answer" below. |
| `control/brain_config.py` | `load_brain_config()`: reads only the `brain:` block of `config/robot.yaml`, merges it over `DEFAULTS`, applies env overrides, and raises `ValueError` on an unknown key. Deliberately does not import `robot/factory.py`. |
| `control/drills.py` | `FAULTS`, `apply()` (folds a fault into the runner kwargs), `RouteOutageRobot` (3.353.F's `route_outage`: from `ROUTE_OUTAGE_AFTER_S` (10 s) for `ROUTE_OUTAGE_S` (20 s) every verb comes back blocked "did not carry it out" after 0.8 s with nothing sent, and `get_health()`'s `last_delivered_age_s` grows; no twin picker entry), `TickHangRunner` (its own tick count, `_drill_ticks`: sharing the runner's `_ticks` skipped the first tick's camera centring and counted every tick twice, 3.76 N1), the stand-in vision functions. 3.268: the robot server's **SIGTERM drill**, not a mission fault, and so not in `FAULTS`. Run it with `python -m control.drills sigterm --runs N [--launcher uvicorn\|locked_serve] [--log F]`; `sigterm_drill()` / `sigterm_run()` are the same in code. It starts the body and sensor programs, then for each run a robot server under `ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake`. It drives by `POST /wheels`, sends SIGTERM, and reads the fake board's setpoint log (`GET /board/setpoints` on the body program, on the host's monotonic clock) for the first zero after the signal. Each run records `latency_ms`, its `cause` (`T:1` is a command, `heartbeat` the board's own stop) and its host. The bar is `SIGTERM_BAR_S` (0.1 s). Every program is a subprocess: the brain server imports this module. Each program's port comes from `control/ports.py` `free_port()`, kept from other programs for 60 s, and is picked just before that program starts: the sensor program's only once the body is healthy (3.429). |
| `control/ports.py` | 3.429: `free_port()`, a TCP port on 127.0.0.1 left in TIME_WAIT on the reserving side, so no other bind, port-0 pick or outgoing connection takes it before the drill's server binds it with `SO_REUSEADDR` (uvicorn sets it). The hold lasts as long as TIME_WAIT, 60 s. 3.426's method, moved from `tests/ports.py`, which re-exports it. Standard library only. |
| `control/remote_robot.py` | `RemoteRobot`, the body client; sends `x-driver: brain` (`DEFAULT_DRIVER`). Owned by the body domain; listed because the brain builds it. |
| `control/remote_world.py` | `RemoteWorld`, the world client. Owned by the world domain. |

**Which policy, and what it means (3.295, Y16).** `MissionRunner` looks
the `policy` name up in `control/mission_policies.py`'s registry
(`policy_for()`, kept as `runner.mission_policy`) and asks it, never the
name, every policy question the loop has: `needs_vision_fn` (refused
without one), `runs_survey` (a survey), `paid_call_per_step` (counted in
`budget.cloud_calls`, capped by `vision_max_calls`), `takes_tier_search`
(else `tier_search` is None), `explores(tier_search)` (explore's goal loop
and its navigator), `asks_by_goal` (ask mode), `ends_boxed_in` (3.432's
rule may end it), `agent_class(explores)` and
`explore_extras(vision_fn)` (`sight_from`, `local_track_fn`).
`control/mission_runner.py` holds no `policy ==` comparison
(`tests/test_policy_registry.py`, which also runs a mission under a toy
policy registered in the test). The answers below are the built-ins'.

**The brain server asks the same registry (3.317).** `POST /mission/start`'s
runner factory looks the policy up once, first (an unknown name is a 400
before any client is built), and decides from its answers, never its name:
`needs_vision_fn` builds the `/navigate` client and its checks (vision_url,
target, model and wording) and starts the cloud watch; `takes_tier_search`
reads `tier_search`, wraps the client in brain/tiered.py's tiers with its
arrival-confirm client, and allows `frame_vote`; `explores(tier_search)`
builds the nav2 navigator, the hazard eye, a find's room labels and its
room prior; `explores(None)` ("plain", explore's own goal loop rather than
a tiered search) gives explore's on-board sight (3.227) and the stairs VLM
confirmer, unless the policy also `needs_vision_fn` (its model client is
kept); `asks_by_goal` allows ask mode. `explores()` is asked with
`tier_search` None for a policy that takes none, as the runner asks it, and
`register()` refuses `takes_tier_search` without `needs_vision_fn` (the
tiers wrap the model client). Refusals name the policies
from the registry (`quoted()`), so the built-ins' texts are unchanged.
The cloud watch (its start and its `active`) reads the runner's resolved
`mission_policy`; `_policy_needs_cloud(name)` reads the live registry at
use for a runner a test hands in, false for an unknown name; the watch is
started on the same answer. `control/brain_server.py`
compares no policy name (`tests/test_server_policies.py`, which also runs a
paid toy policy and refuses an explore toy without nav2 through the route).
A schedule may name any registered policy (3.322):
`control/brain_config.py` checks only that `brain.schedule_find_policy` /
`schedule_survey_policy` are names (the walks Lambda loads it without the
agents the registry imports); `create_app` looks both up in the registry
before anything is built and refuses an unknown one as
`brain.<key>: Unknown policy: ... Known: ...`; and
`mission_policies.schedule_policy(job, name)` refuses a survey under a
policy without `runs_survey` where a survey schedule meets it: `PUT
/schedules` answers 422 (`schedule <id>: ...`) for an enabled schedule
while schedules are on (a disabled one, or all switched off, is saved, so
a person can stop one this brain cannot run), and a stored one's due time
is skipped `start_refused` with that detail before any start
(`tests/test_schedule_policies.py`). The name is known only if registered
before `create_app` runs: the module-level `app` is built when
`control.brain_server` is imported, so a policy for
`uvicorn control.brain_server:app` must be registered by code imported
before it (no loader hook exists yet).

**Agent selection.** `MissionRunner` builds `VisionAgent` for `policy` in
`VISION_POLICIES` (`"vision"`, `"tiered"`) and `ObjectSearchAgent` for
`"frontier"` (both in [policy](../policy/ENGINEERING.md)); `ExploreAgent`
for `"explore"`, and for `"tiered"` with `tier_search="explore"` (3.80.G,
`TIER_SEARCHES`; `self.explores` then also gates the navigator wrapper, its
end at `_finish`, and the status's `explore` block). With no
`vision_fn`, the frontier agent's own `sensed_scene()` is used. 3.227: an
`"explore"` mission whose `vision_fn` carries `explore_sight_from ==
"perception"` (`brain/explore_sight.py` `PerceptionSight`, built by the
brain server's `_explore_sight_fn()` for a find on a real camera, or under
`explore_sight: perception`) gets `sight_from="perception"`, and the runner
hands it the agent's `sensed_scene` (`bind_base()`) once the agent exists.
A tick whose arrival readout carries `identity.no_identity_tier` (that
policy's undecided identity: it has no tier) is kept as
`_untiered_arrival` and ends the mission `arrived_unconfirmed` after the
found check, with the arrival frame and no call made;
`late_confirmation_pending()` is False for it (no cloud to ask again, 3.53
never starts).

**Threads** (`AGENT-HARNESS.md` section 7):

| Thread | Runs |
|---|---|
| asyncio event loop | every HTTP handler and `mission_loop()` |
| worker (`asyncio.to_thread`) | one `runner.tick()`; also `make_runner` at start (it may make a blocking HTTP call) |
| daemon `vision-call` thread | one `vision_fn` call under `call_with_timeout()`; abandoned, never killed, on timeout. A tick that judges an arrival starts a second one for `confirm_arrival` |
| `tiered-cloud` worker | the tiered policy's async cloud call (policy domain); shut down by `runner._finish()` via `vision_fn.close()` |

`MissionRunner` guards state with an `RLock`, never held across
`robot.stop()`.

**What one `tick()` does, in order** (`control/mission_runner.py`):

1. On the first tick only: `self._gated.look_center()` (3.20), not counted.
2. `self.agent.step()`; the agent's vision call goes through
   `_guarded_vision()`, which pushes `searched_rooms` into the vision
   function if it has `set_searched_rooms`, attaches
   `frame["odometry"] = robot.get_odometry()` (failure ignored), and wraps the
   call in `call_with_timeout(..., vision_timeout_s)`, converting any error to
   `VisionUnavailable`. On an arrival the agent makes a second guarded call,
   `_guarded_confirm()` -- the policy's `confirm_arrival(frame)` under the same
   error mapping, so it counts against the same B3.2 budget
   ([policy engineering](../policy/ENGINEERING.md), "Arrival"). A policy with
   no `confirm_arrival` never confirms, and its arrivals never end `found`.
   Since 3.56 the confirmation has its own deadline,
   `confirm_timeout_s()` = min(`arrival_confirm_timeout_s` (8 s),
   `vision_timeout_s`); the brain builds the tier's `confirm_vision_fn` with
   that HTTP timeout, so a hang ends in httpx as `CloudUnavailable`. The
   runner's guard, `confirm_guard_s()`, sits a quarter of the deadline (at
   most 2 s) above it as a backstop; `call_with_timeout(on_start=...)` hands
   back the thread. The whole step shares ONE deadline, `vision_timeout_s`
   from its start, as before 3.56, so the arrival tick stays inside B3.3's
   tick deadline: first the policy's `wait_inflight()` (if it has one)
   drains an async trigger call still out, so a slow but healthy trigger is
   never charged to the confirmation's own clock (with the call cap spent it
   returns at once and `confirm_arrival()` refuses locally); then, if the
   last confirmation's thread is still alive, the next waits for it up to
   one guard, and still out starts no call and fails from
   `CloudUnavailable`; then, if the runner has stopped during those waits,
   an undecided verdict with no call (on every path since 3.76 K2: only a
   local-led arrival re-read it, so a Stop during them bought one); then the call,
   its guard cut to what is left. Each
   wait draws on what is left, and none is ever passed a zero timeout
   (which `call_with_timeout` would run unbounded). `late_ask()` (3.53)
   honours the same thread: while it is alive it raises `LateCallInFlight`
   at once with nothing sent (3.76 G1: it used to wait up to
   `vision_timeout_s`), and it registers its own call's thread.
   **3.80.C:** when the policy has `confirm_local` and `confirm_cloud` and a
   local tier is configured (`local_identity_fn`; without one, nothing here
   changes),
   `_guarded_confirm()` first calls `confirm_local(frame)`, before any
   `wait_inflight()` (a local answer needs no cloud call to land), with
   what is left of the step minus `confirm_guard_s()`, or half of what is
   left if that is more (a drill's short deadline). A verdict -- confirmed,
   refused or undecided -- is returned as is; a local call that outlives its
   share is the policy's `abandon_local()` verdict (undecided), never a
   cloud failure. None (no local tier, absent, or its tries spent) goes on
   to the steps above with `confirm_cloud` as the confirmation -- unless the
   runner has stopped meanwhile, which returns an undecided verdict with no call (3.76 L2: it read as a refusal). `late_ask()`
   is unchanged: the policy is closed by then, so it asks the cloud.
3. Exceptions: `MissionHalted` -> return False (stop landed mid-tick);
   `VisionUnavailable` -> `_handle_vision_failure()`. An arrival
   confirmation that raised carries that tick's readout as
   `arrival_readout` (set by the agent); the runner holds it in
   `_failed_arrival` for the current run of failures, cleared with the count
   by a tick that succeeds. On the budget's last failure the mission ends
   `arrived_unconfirmed` if `_failed_arrival` is set AND that last failure
   has `CloudUnavailable` (`brain/navigate.py`: a transport error, a 5xx, a
   408 or a 429, raised where the HTTP call is made; not a URL with no or a
   wrong scheme, `httpx.UnsupportedProtocol`, which is our configuration and
   a plain `RuntimeError` since 3.76) in its chain of
   explicit causes (`_caused_by()`, `__cause__` only). A readout is kept
   only when its confirmation itself failed that way; a confirmation that
   times out is attributed to the cloud, a trigger call that times out is
   not. The "vision failure" line is logged under the lock. `_finish()` then sets
   `status.arrival` to the readout with state `unconfirmed`, and refreshes
   `_tier.stats` from the policy's own counters (`_policy_stats()`, read
   outside the lock, never raising), in the same locked step as the outcome.
   A failure that lands after `stop()`/`abort()` returns at once: not
   counted, not logged, nothing written. Otherwise `failed`;
   `CameraUnavailable` (3.153: `_HaltGate.get_camera_frame()` wraps any
   error of the frame read but `MissionHalted`/`Preempted`, the original as
   `__cause__`; every policy reads its frame first, so the tick has taken no
   action) -> `_handle_camera_failure()`: under the lock count
   `camera_failures` and log `camera unavailable n/budget: <error>`, then
   `_safe_stop()` (as on a blind vision tick, a brain stop does not end an
   active nav2 goal), then `idle(CAMERA_RETRY_S)` (0.5 s: a read that fails
   at once cannot spend the budget in milliseconds); `max_camera_failures`
   (`DEFAULT_MAX_CAMERA_FAILURES`, 3) in a row end `failed` (`camera unavailable 3 times in a row: <error>`);
   one landing after `stop()`/`abort()` does nothing. A link failure
   (3.208, amendment 1: `_link_failure()` finds a `RobotUnreachable`,
   `WorldUnreachable` or `LinkLost` in the explicit-cause chain -- checked
   FIRST in the `VisionUnavailable`, `CameraUnavailable` and catch-all
   clauses, so a lost frame read or a lost scan inside the frontier's
   `vision_fn` is a link failure, while a frame read that got an answer (a
   503) stays the camera's and a cloud failure vision's; also in
   `_back_off()`'s catch-all, where the cooldown still follows) ->
   `_handle_link_failure()`: under the lock note any answers since last
   looked (`_note_link_answers()`: the robot's `LinkHealth.answered` moved,
   from any thread, so the silence restarts at `clock()` and time paused
   from then on, `_paused_s()`, is not silence), then `_count_link_failure()`:
   count `link_failures`, log `robot link n/20: <error> (no answer for <s>
   s)` (n over `link_max_failed_ticks`); `_safe_stop()`; then `failed` with
   `robot link failing: <n> ticks in a row with an unanswered request:
   <error>` at `link_max_failed_ticks` (`LINK_MAX_FAILED_TICKS`, 20), or
   `robot link lost: no answer for <s> s, <n> failed ticks in a row:
   <error>` once `n >= link_min_failed_ticks` (`LINK_MIN_FAILED_TICKS`, 3)
   AND the silence is at least `link_dead_s` (`LINK_DEAD_S`, 3.0 s); else
   `idle(LINK_RETRY_S)` (0.5 s). One landing after `stop()`/`abort()` does
   nothing. A `WorldUnreachable` counts only when `world.link` is the
   robot's (`_is_link_failure`); a world on its own server failing ends the
   mission as before. **Nothing is re-sent**: a failed tick records no step
   and the next decides again from fresh sensing; the first tick's
   `look_center()` (3.20) is marked done only once it returned, so a lost
   one is sent again next tick (an absolute pan, not a decided move).
   **No move from partial sensing**: `tick()` opens a tally for the step
   tick (`LinkHealth.begin_tick()`, a context variable: the tick's thread
   and the vision call, which `call_with_timeout` runs in a copy of the
   caller's context; closed in a `finally`, so the trip home and the charge
   wait are never gated, and a request lost on another thread -- a brain
   route, a closing mission -- is in no tick's tally), and
   `_HaltGate._guard()` (every movement and pan command) and
   `_GatedNavigator.set_goal()` call `_check_link()`, which raises
   `LinkLost` (`never_sent = True`; brain/explore.py drops such a goal from
   its attempts) once the tally is non-zero -- a read that code swallowed
   (`_guarded_vision`'s odometry, `robot/safety.py`'s `_has_wheels()`, the
   frontier's `_pose()`) included. A tick that completes with a non-zero
   tally (it moved nothing) is a link-failed tick too (`_link_tick_done()`
   counts it and, if the budget is spent, the mission ends after a find
   has had its say). A body with no `link` (in process) skips
   all of it. Any answer the server gave (an `executed: false` reason, 400,
   any other 4xx or 5xx) keeps its meaning. Every other robot
   error still ends the mission at once; `Preempted` ->
   `_finish_preempted()` (3.70 E5; since 3.288.B a person's take-over
   PAUSES the mission, below, where it used to end `cancelled` with
   `cancelled_by: "dpad"`);
   a `StoppedByPerson` (the robot server refused the brain `person_stop`: a
   person pressed Stop, the D-pad's included; 3.84) ends `cancelled` with
   `cancelled_by: "stop"` and `end_reason` `stopped by a person: <detail>`;
   otherwise a pause (`_hold()`),
   unless the refusal names an autonomous holder (`"<holder> is driving"`,
   or `"<holder> took over"` for a verb cut off under `drive: ros`, 3.76,
   holder `brain` or `ros`) -- then `failed`, an arbitration fault. A goal in
   progress (the phone's tap-to-goal) and a refusal naming no holder are a
   person's too and pause; anything else -> finish `failed` ("step failed: ...").
   **The pause (3.288.B, the user's option 2, 2026-12-02).** `_hold()` sets
   `_held` (`by`, `since` on the runner clock, the refusal's words), logs
   `paused: <by> is driving ...` and sends nothing -- no stop either: the
   person is driving. While `_held` is set, `_step_tick()` runs
   `_held_tick()` first, before the budget, the late dock and the cooldown
   (no time limit on a hold, nothing sent under the person's hand): it idles
   (<= 0.25 s) until `HOLD_PROBE_S` (0.5 s, runner clock) has passed, then
   probes with one `look_center()` through the halt gate under
   `call_with_timeout(PERSON_PROBE_S)` -- a camera verb, no wheel command and
   no goal. A `Preempted` goes back through `_finish_preempted()` (a person
   still holding: still paused; `StoppedByPerson`, the battery, a lapse or an
   autonomous holder end it as above), except `a nav2 goal is ...` when the
   goal in progress is this mission's own last accepted one
   (`_GatedNavigator.own_goal_live()`, read then, `cancel_own`'s test): it
   resumes; any other goal (a person's tap-to-goal) keeps it paused; no
   answer within `PERSON_PROBE_S` (`TimeoutError`) keeps it paused and asks
   again a probe on; a link failure is counted against the
   link's budget (3.208) with NO stop sent (the person is driving) and the
   pause holds; any other probe error ends the mission `failed`, as a step
   that raises does; a veto or an accepted probe resumes:
   `_close_hold_locked()` moves the hold to `_held_s` (and defers a pick's
   open question by it, `GoalAsk.defer`, so its timeout and its paused time
   leave the hold out and nothing is counted twice), `resumed: ... let go
   after N s` is logged and the tick runs the step at once, the policy
   deciding afresh from the robot's pose then (a completed mission, paused
   at its end, is decided again by `_complete()`). **After a hold since the
   confirmation (3.288.D).** A hold that opens while `memory.found` is set
   (at the end's probe, after the arrival's identity was confirmed) sets
   `_held_since_confirm` and `_rejudge_due`. On its release
   `_reopen_find()` sets the find aside when it was judged by the arrival
   rule (`_arrival` `arrived` with a confirmed identity, and the agent's
   `ArrivalCheck`): `memory.found` cleared, `ArrivalCheck.reset()`, `_arrival`
   `rejudging`, `re-judging the arrival ...` logged, and the step runs: the
   arrival rule (centred, the lidar under 0.40 m, two frames) is judged
   afresh from where the person left the robot and the search resumes until
   it holds. Its identity question then goes to `_reused_identity()`, never to
   a model: the confirmed verdict comes back (`tier: reused`, `reused_tier`
   the confirming tier, `cloud_called`/`local_called` false) where the
   re-arrival's house point (`_arrival_point_now()`: the agent's
   `_arrival_point` of `ArrivalCheck.last`, which is None once the streak
   has ended; the pose read bounded by `PLACE_READ_S`, 0.5 s) lies within
   `REJUDGE_PLACE_M` (0.5 m) of the point `_judged_confirm()` read before
   the confirmation's call and put on the confirmed verdict
   (`CONFIRMED_PLACE`). Farther, or with either point unknown (no usable
   pose; a verdict that bypassed `_judged_confirm`), nothing is asked either:
   the verdict is undecided and marked `REJUDGE_UNPLACED`, which the step
   puts in 3.227's untiered slot, so the mission ends `arrived_unconfirmed`
   with no late confirmation queued (a re-ask is the user's call). A
   mission that ended meanwhile reuses nothing. The frame a yes was given on
   (`_judged_frame`) stays the model's. A find no arrival rule judged (no
   local perception) ends as before; `held_since_confirm` is set by any
   hold that opens once `memory.found` is set. An end that lands in a
   hold (`_finish`) closes it first. The brain's battery floor and time
   limit are not checked while held; both run on the resumed tick before
   any move.
   The robot server's arbitration is unchanged: it refuses the brain until
   the person's authority lapses `watchdog_timeout_s` after their last
   command (M4), so that lapse is the resume's N. `_paused_s()` counts the
   holds (the time limit does not run while a person drives).
   Each person's end tells `_finish` how it came (`via`: `robot_stop` for
   `StoppedByPerson`, `preempted` with the holder as `by`; `stop()` passes
   `brain_stop`, or `loop_cancelled` when the brain server set
   `runner.loop_cancelled` because its loop was cancelled without a
   person's Stop -- no intervention), for 3.99's intervention line. A
   `stop()` on the way back to the dock keeps the decided outcome, so `end_via`
   stays null and `return.via` carries it (3.399.X); `return.reason` is
   "stop" for both.
4. Under the lock: bump `ticks`, reset `vision_failures` and `camera_failures`, `_link_tick_done()` (3.208: notes answers; `link_failures` resets only if no request went unanswered this tick, else the tick is counted as a link failure), record the action,
   the turn counters, and copy `_tier`, `_perception` and `_arrival` off the
   scene (held, not overwritten with None); `last_frame_seq` is read from
   `result.frame`'s `metadata.seq`, not from the scene.
5. Count consecutive refused FORWARDs (reset by any executed move).
6. Outside the lock: `found`/`room_reached` if `memory.is_complete()`,
   after `_hear_a_person()` (3.104): one `look_center()` through the halt
   gate under `call_with_timeout(PERSON_PROBE_S)` (2 s), because the
   arrival's confirmation sends no verb and a person's Stop, or a take-over
   still held, in that window is otherwise never heard. A person's refusal
   (`StoppedByPerson`, a `Preempted` naming a manual holder or none, or a
   goal in progress -- `GOAL_IN_PROGRESS` -- when this mission never had
   one accepted or lost its answer, `_GatedNavigator.sent_goal`: the phone's tap-to-goal) ends
   through `_finish_preempted()`; a veto, `MissionHalted`, a goal refusal
   (`a nav2 goal is pending/active`) when it did -- a refused send does not
   count -- an autonomous holder
   (`ros`'s lapsing authority included; logged) or any other error (logged)
   keeps the found;
   then `failed` if `_link_tick_done()` spent the link's budget (3.208), and
   on a tick that lost a read with budget left `_safe_stop()` and
   `idle(LINK_RETRY_S)`;
   a survey's room labeller looks (below); `exhausted` if the explore agent
   set `exhausted`; when the refused count reaches `stuck_after` (never on a
   tick that lost a read) the stuck rule of 3.31: `blocked` at once if the
   arrival's identity was refused, else one episode -- `_back_off()`, one
   guarded REVERSE and a wait of `retry_cooldown_s` (`RETRY_COOLDOWN_S`,
   30 s, `brain/frontier.py`; ticks in it move nothing) with the count reset
   -- and `blocked` on episode `retry_limit` (`RETRY_LIMIT`, 3); else, on a
   tick that lost no read, `_boxed_in()` (3.432, below); a WAIT step
   idles 0.25 s; then the budget check again; then
   `out_of_budget` if `len(agent.history) >= max_steps` (the step backstop).

**Boxed in (3.432).** `stuck_after` counts refused FORWARDs in a row and any
executed move, a STOP included, clears it, so a `frontier` robot closed in on
every side (three STOPs, a refused RIGHT, again) stood to its time limit.
`_boxed_in(result, mark)` ends it `blocked` after `boxed_in_s` in which the
body's own path length (`get_odometry()`'s `distance_m`) grew under
`BOXED_IN_GAIN_M` (0.05 m) and at least `BOXED_IN_REFUSED` (10) moves were
refused; the reason carries the seconds, the centimeters, the count and the
last refusal's words. A gain, or a path that shrank (a restarted robot
server), begins it again. The time is the mission clock's between judged
steps: `_step_tick()` takes `_still_mark` and only a judged step puts it back,
so a cooldown, a person's hold, a route hold and the charger leave none; a
WAIT step, one with `_tier["in_flight"]` and one the server refused with
`battery_check` are not judged; `_paused_s()` and
`_call_wait_s` (time inside `_guarded_vision()` and `_judged_confirm()`) are
taken off. `_return_tick()` never reaches it. The odometry is read only on a
refused step, the only one it can end on. A read that is lost leaves the count
as it was, since the path length only grows and the next read shows any gain;
a body that never has usable odometry (a phone walk) is never judged.
`load_brain_config()` refuses a `boxed_in_s` that is negative or not finite. It ships off
(`boxed_in_s: 0`) for every policy: at 120 s it ended a search a person stood
in the way of for 195 s and then left (3.432's bar 2, FAILED). No line up to 600 s was found for it either: with a
person about, one robot stood 1,070 s and then drove on (3.436). Switched on, it
runs only under a policy whose `ends_boxed_in` is true (`frontier`): for explore, live surveys stood longer
at one spot with refusals and then drove on (3.424), and for the model
policies no recorded mission shows it safe. It is a verdict on the search and
no failsafe: B3.1 to B3.3 are as they were.

**The budget (3.70 E4).** `_out_of_budget()` runs at the top of every tick
(before the cooldown wait and before any step, so a tick that starts past
the limit moves nothing) and again at the end. It ends the mission
`out_of_budget` when `self.clock() - start >= mission_time_limit_s` (the
mission's clock: sim time in process, `time.monotonic()` live), or when the
battery reads under `battery_floor_v` on `BATTERY_LOW_READINGS` (2)
consecutive low samples, read `BATTERY_CHECK_S` (0.5 s) apart on that clock.
A low read counts as a new sample only when its value differs from the last
one counted or `BATTERY_SAMPLE_S` (12 s) has passed since it (3.76 M2.7: the
Rover's board refreshes its reading every 10 s and repeats it between, so a
repeat inside that is the same sag read twice); any read at or over the
floor resets the count. **The confirming wait (3.302.B):** a tick that
begins with one low sample counted and not yet read again
(`_battery_confirm_wait()`, right after the top-of-tick budget check) takes
no step: it idles, at most 0.25 s a tick, until the next read is due
`BATTERY_CHECK_S` after the low one (due by `_battery_spent()`'s own test),
and takes that read in the same tick (brain_server's `tick_interval_s`
sleep between ticks would otherwise be added); the read ends the mission
or the tick steps as before. It sends the robot nothing; a nav2 goal
already accepted drives on under nav2 and the robot server's safety for
those <= 0.5 s, as through the cooldown. Without it the confirming read
waited out a whole step (a FORWARD is ~1.04 s on the hardware path), so a
crossing just after a read ended ~2.1 s on (3.302.A). One wait per low
sample (`_battery_reads`): a sag that recovers, an unreadable read or the
board's same sample repeated costs one wait of at most 0.5 s, never a
stall; a voltage flapping across the floor waits 0.5 s per new low sample.
Logged once per wait (`... reading it again before the next move`). A
moving reading (the fake board's drain) ends inside 2 s at any tick phase
(fake clock, 1.04 s steps: worst 1.59 s; with a 0.25 s `tick_interval_s`,
1.85 s); a value that holds ends 12-12.5 s after its first read.
A held mission (3.288.B) reads no battery; the resumed tick's check and
this wait both come before its first move.
`robot.get_battery()` with `usable: false`, or a read that raises, never
ends a mission (logged once). **The robot server's battery ladder (3.137)** ends
it too: a read whose `level` is `reserve` or `poweroff` ends it at once
(the server already applied two distinct samples), and a command refused
`battery_reserve` / `battery_poweroff` raises `BatteryReserve` (a
`Preempted`), which `_finish_preempted()` ends `out_of_budget` naming the
battery; a goal reply with either reason does the same. A FORWARD refused
`battery_check` (a low reading read again at rest) is not counted toward
`stuck_after`. `POST /mission/start` answers 409 `battery_low: ...` before it
lifts a person's Stop when the robot server's `level` is `low` or worse, or
a check at rest is open; when the ladder holds fewer than two samples (a
fresh robot server), a server older than 3.137 (no `level`), or this brain's
floor is set above the ladder's Low, it is judged on one reading under
`battery_floor_v`; an unreadable battery never refuses a start. `max_steps` defaults to
`derived_max_steps(mission_time_limit_s)` = limit / 0.5 s x 2 (120 with no
limit); an explicit `max_steps` overrides it. Under `policy: "vision"` only,
the check also ends it when `_cloud_calls` reaches `vision_max_calls`: one
paid `/navigate` call per step, counted in `_guarded_vision` per call sent,
failed ones included (a time limit is not a call limit; `tiered` has
`tier_max_calls`).

**The report (3.70 E3-E5).** For `exhausted`, `out_of_budget` and
`cancelled`, `_finish()` starts a daemon thread after `_safe_stop()` that
builds `status.report` (it reads the map, an HTTP call up to the world's
timeout when remote, and walks it) and then sets `runner.report_done` (set at
once for other outcomes). Never inline: the thread that sends a Stop's
`/stop` has the no-go zones to send next, and an end that is no Stop runs on the
event loop. `POST /mission/stop` waits up to 2 s for `report_done` so its answer
usually carries it, and not at all with its `/stop` unanswered (3.448). The report holds:
`rooms_entered` (the frames' rooms plus the explore agent's labelled rooms),
`goals_reached` (`[x_m, y_m, kind]`), `coverage` and `mapped_free_m2`
(`brain/mission_report.py map_coverage(m, zones)`; 3.161: with a person's
no-go zones only floor outside them counts, and `nogo_zones` gives how many: known free floor over free plus
walled-in unknown patches that border free floor -- an estimate on the map
alone, within 2 points of truth once a search is done and 20-77 points HIGH
part way through, so the twin shows `mapped_free_m2` instead), `map_id` and `map_version` (the map the mission ran on; no saved
version until 3.50). So a status read in the moment between the stop and
the report has `report: null`; the twin reads once more.

**A survey (3.70 S1-S2).** `job="survey"` (default `"find"`; `JOBS`) is a
mission with no target under `policy="explore"` only: `MissionRunner`
refuses a survey with a target or another policy, and an unknown job, with
`ValueError`. The explore agent runs unchanged -- with no target it never
sights one, so it never approaches, never asks the arrival confirmation and
never ends `found`; it ends `exhausted` (or out of budget, or cancelled).
Its budget is `survey_time_limit_s` (brain_server picks it for a survey).
A find mission owns one too when `find_room_labels` (3.116.B: `off` |
`frame` | `cloud`, `find_room_label_max_calls` 20) is on and explore
chooses its goals under `explore_goal_policy: rooms` (anything else is
refused: the config, the runner; brain_server builds none for another
search). It asks exactly as a survey does, but on the map coarsened to the
room policy's 0.30 m (`goal_policy.coarse`, made once per map version and
not at all once asking has ended), and its layer goes only to the agent's
`goal_labels` as (the coarse map it was cut on, the layer), looked up by
metres; it is cut again whenever the map or the answers change (an older
cut would leave a frontier goal on new floor untyped). An ask holds the tick as a
survey's does (3.116 amendment 5: measured on the car before `cloud`);
`room_labels()` stays None and status reports the asks as `room_labels`,
not `survey`. A target whose room prior is flat or missing
(`goal_policy.rooms_prior_informative`: highest rate under 2x the lowest,
floored at 0.01; on the shipped prior only the red backpack) asks nothing
(3.116 amendment 7): brain_server builds no source and records the mission
`find_room_labels: off`, the runner builds no labeller, and status reads
`room_labels: {"skipped": "flat_prior", "label_calls": 0}`.
A survey owns a `RoomLabeller` (`brain/room_labels.py`): once a tick, after
the step, the runner reads the pose (`world.get_pose()`) and the explore
agent's last map and calls `observe(map, pose, robot.get_camera_frame)`. It
asks `room_label_fn(frame)` -- a frame taken THEN, at that pose, never the
step's own frame, taken before its move -- only when the robot stands in
space no earlier ask covers, at most `room_label_max_calls` times; reaching
the cap sets `capped` and leaves the rest unlabelled (the survey goes on).
Coverage is by `room_label_mode`. Both start from a cut of the map into
rooms by its shape (a watershed of clearance split at necks under
`NECK_RATIO` 0.75 of the lower peak: doorways; since 3.118 the clearance is
a vectorised relaxation over only the cells that changed, and the watershed
a loop over flat lists, with exactly the old answers -- the frozen copy is
`tests/room_cut_reference.py`, compared by `tests/test_room_cut.py` and
`tests/test_room_cut_sweep.py`). `spacing`, the default --
whenever the robot is more than `SPACING_M` (2.0 m) from every earlier ask,
by walking distance over the cut where each step from one of its rooms into
another costs `DOOR_M` (3.0 m) more; each cell takes the answer of the ask
nearest it by that distance, so a doorway gets a fresh ask and labels stop
there, and an open plan is asked every 2 m with labels meeting halfway. An
answer labels at most `REACH_M` (6.0 m: its room and one doorway on) of
that distance, an `unclear` answer holds its space and names nothing, and a
seed whose cell is no longer floor starts from the nearest floor within
`SNAP_M` (0.3 m).
`rooms` -- once per room of the cut, asked only from wider than
`NECK_RATIO` inside the room (fewer calls; an open plan is one room).
**Tiered asks (3.70.S6, S2 amendment 2; built, not wired to a mission).** A
label source with `tiered = True` (`TieredRoomSource`) is called as
`ask(frame, escalate)` and returns `(name, tier)` or `(UNABLE, None)`:
tier 1 `FewShotRooms` (example embeddings per room, at most
`ROOM_CLIP_EXAMPLES` 20, oldest dropped; the nearest centroid by cosine
answers at `ROOM_CLIP_ACCEPT` 0.50 and `ROOM_CLIP_MARGIN` 0.01 over the
runner-up, and only with `ROOM_CLIP_MIN_ROOMS` 2 rooms known), tier 2 the
injected `local(frame)` -> `(name, probability)` at `ROOM_LOCAL_ACCEPT` 0.8
(None: down, unparsed or late), tier 3 the injected `cloud(frame)`, only
when `escalate`. A cloud answer, and a local one at its threshold, becomes
an example; a CLIP answer does not. `RoomLabeller._observe_tiered` sets
`escalate` after `local_max_unable` (`ROOM_LOCAL_MAX_UNABLE` 2) unable asks
in a row **in one room of the current cut, looked up by position** (a cut
numbers its rooms afresh; `unable_scope = "any"` counts anywhere, a swept
variant only). An unable ask is free: no call is counted (`label_calls`
counts paid calls, a failed one included via `cloud_sent`; `asks` and
`unable_asks` count the rest) and its seed is `unclear`.
**3.70.S7 (S2 amendment 3), `tier_rule` "s7", the default:** an unable
ask's seed (`_unable_ids`) holds its space in the layer but not for
asking: `_wants()` measures `spacing_m` from the other seeds only, and
waits `retry_m` (`ROOM_RETRY_M` 0.5 m) from the last unable ask, so the run
of unable asks in one room can reach `local_max_unable` (under "s6", S6's
measured rule, the `unclear` seed held 2 m and the cloud was almost never
due). A confident answer drops its cut room's unable seeds. The labeller
passes `held` -- the nearest confident, non-unable seed's name in the same
cut room (`_held()`) -- and the source treats a tier 1 or tier 2 answer
naming another room as a conflict: not taken, not taught (a tier 1
conflict still asks tier 2, which may agree for free); otherwise the cloud
is asked at once (`conflicted`, tally `conflict`); that cloud answer drops
the one local-tier seed (`_local_ids`) that gave `held`, if it names
another room (S7 amendment 1, A2). With no tier 2 (`local_fn` None), the
cloud is due on the first unable ask; `local_max_unable` and the retry
wait apply only when a tier 2 exists (A1). A conflict the cloud cannot
settle (a cut room left whole over two rooms, the held seed the cloud's own)
pays again only at the next ask point, which comes `spacing_m` from every
answer: no more than plain asking would. Seeds change
only through `_add_seed()`/`_drop_seeds()`, which bump `seeds_version`,
the key of the spacing cache and of `MissionRunner._goal_labels`' layer
cache (a length no longer identifies the list); a drop rebinds `seeds`,
never changes the list in place. On a tiered source, a `tier_rule` outside
`TIER_RULES` raises `ValueError` at the next observe.
The values are fitted and the chain measured in 3.70's S6 results and S7
(`evaluations/survey-370/s6_r1r2.py`, `tests/survey_sweep.py --tiers
[--rule=s6] [--salt=] [--warm] [--pessimistic]`);
no `brain_config` key or mission wiring exists until S6J has measured the
local tier on the board.
The default label source is `frame_room()`: the frame's `room`, which only a
simulated frame carries. A frame with no `room` key (a real camera) is
`NO_SOURCE`: nothing counted, and the labeller stops asking -- and fetching
frames -- for the rest of the mission (`status.survey.no_source`). With
`room_label_source: cloud` brain_server passes `room_label_fn_for()`
(`brain/navigate.py`): each ask is one call to the vision service's
`/room` (the contract: [cloud-vision](../cloud-vision/ENGINEERING.md),
"Interfaces"), its HTTP timeout `room_label_timeout_s` held to half of `tick_timeout_s` (the ask
runs inside the tick), bounded on the wall clock: the call runs on its own
thread and the tick waits that long at most (httpx's timeouts are per
phase and per gap between bytes); an abandoned call's answer is dropped,
and while it is still in flight an ask is `BUSY` (one paid call in
flight at most; nothing counted, the back-off untouched). A late refusal
from an abandoned call is dropped too: the next call finds it. An outage (`CloudUnavailable`, a call past its bound
included) and a 4xx other than 401/403/404 (400 a frame that did not
decode, 413, 422, a passing 409) raise into the back-off below, and three
such 4xx in a row (any other outcome resets the count) stop the asking; a
refusal no retry fixes -- 401/403, a `/room` not deployed (404), a bad
URL, a reply that is not JSON -- is
`SourceRefused`: the call stays counted, the labeller stops asking and
`status.survey.source_error` names it (the twin shows it as "room naming
stopped: <reason>" since 3.127). A frame
with no pixels is `NOT_HERE`. A cloud source with no `vision_url` refuses
the start (400). Every answer goes through `clean_room_name()` (lowercase,
single spaces, no leading article, "none"/"n/a"/"unknown" are `unclear`),
so one room has one spelling (3.76 L2). The ask runs after the step in the
same tick, so the runner asks only when the step left the label call's
timeout plus `LABEL_TICK_MARGIN_S` (2 s) of `tick_timeout_s` -- a drill's
shorter one too, so no paid ask runs under a drill (`_label_fits()`) --
checked by `observe`'s `fits` once an ask is due (after the pose and the
cut) and again after the frame; otherwise a later tick asks, and
`status.survey.skipped_for_time` counts asks that were due and skipped.
A `room` of "unknown" (off the sim's rooms; teleop and replay frames)
is `NOT_HERE`: nothing counted, asked again after `RETRY_S`. A source that
raises keeps its call counted (sent may be billed) and backs off `RETRY_S`
(10 s), doubling per failure in a row up to `RETRY_MAX_S` (300 s), so an
outage spends a few calls, not the cap. The cap is checked first (no cut,
no frame once reached), and `capped` is set on the ask that reaches it.
The map is re-cut at most every `RESEGMENT_S` (5 s, on the runner's clock)
-- a cut of a mapped house at 0.05 m takes 0.18-0.37 s on the Jetson at
15 W since 3.118 (1.45-2.77 s before it; 3.70 measured 0.2-0.9 s of pure
Python on the laptop), and a SLAM
map changes size and origin about once a second while exploring. Between
cuts a place is looked up by POSITION in the last cut's own grid (`_Cut`),
and floor that cut has not seen is never asked about until the next;
`spacing` mode's walking distances are kept with the cut they were
measured on and redone for a new cut or a new ask; since 3.120 that check
reads `_walk_dist()`, a relaxation over only the cells that changed with
exactly the old Dijkstra's distances (the frozen copy is
`tests/walk_reference.py`, compared by `tests/test_walk_dist.py` and
`tests/test_walk_dist_sweep.py`), while `layer()` keeps `_walk()` for which
ask reached a cell first. A call is
counted when sent. `_label_frame()` returns None once the mission has
stopped, and `alive` (`is_running`) is checked again after the frame, so a
stop landing during a cut or a frame read asks nobody. Any error in the
labeller (pose, frame, label source, cut) skips that step's label, logged
once -- never the survey. `MissionRunner.room_labels()` is the map's
`room_labels` block cut fresh from the world's current map (`{"names",
"cells"}`, the shape `brain/explore.py` reads for E3).

**The map a mission runs on** (3.70 M1). On its first usable pose
(`_note_map()`, from the inventory's frame path, so only a runner with an
inventory that reads camera frames names it: on frames with no detections
the pose is read for it at most every `SEED_EVERY_S`, with or without
`inventory_prior`, and the reads made only for the note stop once either the
mission clock or the wall clock passes `NOTE_GIVE_UP_S`, 120 s (an
`inventory_prior` not yet seeded keeps reading); a read that raises logs its
own warning once, never the inventory's) the runner records the map it STARTED on -- not revised if
SLAM restarts under the mission, like the inventory's seed -- as
`status.saved_map` = `{frame_id, map_id, reloaded}`: the saved map's
id (the pose's `frame_id`, the bridge's `map_id`; None in a world that keeps
no saved map), this session's `map_id`, and `reloaded` -- true only when the
pose carries the saved map's dock, which the bridge answers only on a matched
reload and `RosWorld` only on that map's own frame (3.156.E). False is a new
map: a first visit or a fall-back, under a new id (or, if `RosWorld`
dropped an unreadable dock, a reload read as new). One log line says which;
with no `frame_id`, "not on a saved map's frame".
None before a usable pose. The map the mission reads is the bridge's, cell
for cell: the brain adds none (3.50 criterion 12).

**Saved with the map** (3.70 S4). A survey whose labeller named at least one
room adds `room_labels` to its inventory report, the one local file keyed by
the saved map's `frame_id` (3.50.D5), so labels and landmarks are written in
one save under one map. The block (`room_labels.saved_block()`) is the
models' layer alone (`RoomLabeller.model_layer()`, on a cut of its own, never
the labeller's shared cache; a person's names stay in 3.160's store), cut on
the last map the labeller saw (`_label_seen`, kept each label tick with the
pose's `frame_id`) at the room policy's grid (`coarse()`, `ROOM_RES_M`
0.3 m: what a find's room goals read, and a cut of milliseconds, so no map
read or fine cut stretches the save past the next lookup's `PENDING_WAIT_S`).
It is saved only when that map's `frame_id` is the inventory's (a fresh map
mid-survey, or a detached inventory, saves none), the layer names a room,
and -- over a carried block -- the survey ended `exhausted` (one stopped or
out of time saw part of the house and keeps the earlier labels). The map,
the seeds and the inventory's frame are snapshotted under the lock at the
hand-off, so a late step cannot change them under the build. With no saved
report on the frame the inventory takes the seed pose's frame at once
(`Inventory.adopt()`), so a mission whose frames carry no detections (the
car's, until 3.76 E) still saves on its saved map.
The block carries that grid (`width`, `height`, `resolution_m`,
`origin_x_m`, `origin_y_m`, `map_version`), the seeds, `mode`, `frame_id`,
the survey's `mission_id`, `format` 1, and the cells run-length encoded
(`cells_rle`: `[value, count, ...]`). The brain server's sink is lazy
(`inventory_sink_lazy`): the runner hands `save_async` a callable, so the
cut runs on the save's thread, never on the event loop a Stop ends on, while
the save is counted pending from the hand-off (the next lookup waits for
it); an in-process sink gets the dict, built inline. A block that fails or
names nothing is logged and skipped, and a carried block then stays in the
report (its own `mission_id` says which survey it is). On the inventory's
seed the chain head's block is checked outside the lock (`read_saved()`:
format, grid at most `MAX_SAVED_CELLS` (1,000,000), numbers not bools or strings, seeds
`[x, y, name]`, every index within the names) and kept whole for this
mission's report (`_carry_labels()`, under the lock) when the inventory
took that same `frame_id` and the block names it; anything else is dropped,
logged. A survey's own replaces it at its end.
So a find carries a survey's labels on to the next head, a fall-back (a new
`frame_id`) or a detached inventory carries none, and `GET
/mission/inventory` shows the block. `_for_s3()` strips `room_labels` (a
floor plan; out of that upload until 3.50.D6). The board's backup copies the
local file, labels included (3.380). Nothing reads the carried labels for a
goal yet (M1-M2).

### How a tiered mission is built

This is the canonical description. The policy and perception specs link
here. The chooser between the sim stand-in and real models is
`control/brain_server.py` (`_tiered_vision_fn()`), not `brain/perceive.py`,
which only supplies both pipelines. `POST /mission/start` with `policy` `vision` or `tiered`, in
`control/brain_server.py`:

0. If the previous runner has not finished closing (`runner.finished`
   unset: `is_running()` is false before `_finish` closes the policy, which
   frees its perception models), wait for it, up to `PREVIOUS_CLOSE_WAIT_S`
   (10 s), then build anyway with a warning (3.81.E).
1. Refuse with 400 if `vision_url` is empty, or the `target_object` is missing, blank after stripping, or over `brain.navigate.MAX_TARGET_CHARS` (200; the service's refusal of both is in [cloud-vision](../cloud-vision/ENGINEERING.md), "Interfaces", `/navigate`), so a mission that started would fail every call (3.76 H2 round 3). `frontier` and `explore` keep their own rules (no length cap; explore refuses only a missing target).
2. Resolve `model_id` and `prompt_variant` (request, then config, then the
   service default). Check them once against `GET {vision_url}/navigate/models`
   (`_validate_navigate_choices()`). An unknown value is a 400. An unreachable
   endpoint is logged and tolerated.
3. Build the cloud step: `vision_fn_for(target_object, vision_url=...,
   secret=VISION_SHARED_SECRET, timeout_s=vision_timeout_s, model_id=...,
   prompt_variant=...)`. For `vision`, that is the whole `vision_fn`.
4. For `tiered`, call `_tiered_vision_fn(target, vision_fn, config,
   simulated=_frames_are_simulated(robot))`:
   - **The sim probe.** `_frames_are_simulated()` calls
     `robot.get_camera_frame()` once, at start, before the first tick. It is
     true only if that probe frame's `metadata.source == "sim"`, and any
     error answers false (assume a real camera).
   - **Simulated.** It wraps the cloud step in
     `tiered_vision_fn_for(..., pipeline=FrameReportedPipeline(target))`.
     No model is loaded.
   - **Real camera.** It builds `pipeline_for(target, **overrides)`
     (`_perception_pipeline(target, config, who)`, shared with plain
     explore since 3.227). A
     non-empty or non-zero `perception_*` key overrides the module default.
     `PerceptionUnavailable` becomes a 400 `The tiered policy cannot start:
     ...`, and any other exception from `pipeline_for()` becomes a 400 `The
     tiered policy could not load its perception models: ...` -- including a
     construction error that has nothing to do with models, such as a bad
     `perception_crop_path`. The pipeline is then wrapped the
     same way.
   - The `tier_*` keys become `TieredVision` keyword arguments. A 0
     `tier_cold_search_after_cm` or `tier_max_calls` becomes `None` (off).
5. `drills.apply(fault, kwargs, config)`, then `MissionRunner(**kwargs)` on
   a worker thread. An unknown `policy` is refused there (`ValueError` ->
   400).

The heavy imports happen in step 4, on the start path, so a missing install
is a refusal and never a B3.2 vision failure three ticks in.

**Plain explore's perception (3.227).** For `policy` `explore` with `job`
`find` and a target, after the navigator check: the probe frame's
`metadata.source` (`_frame_source()`, None when the read failed). If
`explore_sight` is `perception`, or the source was read and is not `sim`,
the `vision_fn`
is `_explore_sight_fn(target, config, simulated)` -- a `PerceptionSight`
over `FrameReportedPipeline` (simulated, with `geometry_identity` under
`sim_arrival_confirm: geometry`) or over `_perception_pipeline(target,
config, "explore policy")` (a 400 `The explore policy cannot start: ...`
naming the pip command when the install is missing). A probe that failed
(no frame, or not a dict) refuses the start with a 400 that says to try
again, in either mode, before any model loads (unlike the tiered policy's
"assume a real camera": a render must not reach a detector, and a real
camera must not run blind; reviews 2026-11-27). A simulated camera under
`auto`, and every survey, build nothing (dev's `sensed_scene`). Any
refusal after the build (room labels, the room prior, the runner) closes
it (`_close_quietly`).

### Terminal paths

Every terminal path is `_finish(outcome, note)`, which since 3.156 decides
first whether the robot goes home, then `_end(outcome, note)`: set
not-running (closing the gate), record the outcome (first one wins),
`_close_mission()` (3.171: the Start's `mission_id`, read when the runner is
built, sent to the robot server on a daemon thread, before the stop so a stop
that runs out its timeout cannot delay it; a lost final stop is then no false
watchdog trip), `_safe_stop()` (logs, never raises), `vision_fn.close()` if
present, then ship one metrics row if `metrics_url` is set (kept as
`_metrics_row`).

### Spoken lines (3.252.J)

The robot server picks the words (`robot/audio.py` `LINES`, the body
ENGINEERING spec); the runner names the event through
`self.robot.say(event, target=None)` and reads `sound_playing(id)`, both
`RobotInterface` methods with honest defaults (`no_audio`, False): only
`RemoteRobot` speaks (`POST /sound {"say", "target"}` and `GET /sound`,
each with its own deadline, `SAY_TIMEOUT_S` 2 s (above the server's 1 s
worst case for ending a chirp or an old line first, Thermos) and
`SOUND_POLL_TIMEOUT_S` 0.5 s, outside 3.208's link record, never raising:
`unreachable` on no answer, `no_audio` on a 4xx such as an older server's
422). Rule 5 holds: the brain reaches the speaker only as an HTTP client.

* **Start.** `_HaltGate` and `_GatedNavigator` take `before_motion`,
  the runner's `_start_line`. `_HaltGate._guard` calls it for the wheel
  moves (`WHEELS`: the four verbs and `set_wheel_velocity`; also through
  `verb_plan`), after the running and link checks, and checks running
  again after it; `_GatedNavigator.set_goal` calls it before a goal it
  would send (not one `goals_allowed` refuses). `_start_line` runs once a
  mission (`_start_said` under `_say_lock`): `say("start")`, and on `ok`
  with an `id` polls `sound_playing` every `SAY_POLL_S` (50 ms) until it
  ends, the mission stops, or `_start_wait_s()` passes: `SAY_START_WAIT_S`
  (4 s), at most `tick_timeout_s / 2 - SAY_CALL_MARGIN_S` (2.5 s), so
  B3.3's deadline is never at risk; a deadline under twice the margin (a
  drill's 3 s) skips the line, not even the say's own request is made
  (`reason: tick_deadline`; review). On
  `no_audio`, `busy`, an error or no answer it goes on at once and never
  asks again. The wait uses the wall clock (it waits on a real speaker).
  The line counts as said once asked, so a first move that is then refused
  (a veto, a person holding the D-pad) leaves the real first move without
  it (Thermos, written down, not changed: asking again on every refusal
  would repeat the line).
* **End.** `_end` calls `_say_end(outcome, battery)` after `_safe_stop()`
  and `_db_close()`, unless an `interrupt` came with the end (a person's
  Stop or D-pad ended the trip home or the charge: the decided outcome
  stands, silent; Thermos). `_end_event()`: `found` -> `found` (with
  `memory.target_object`), `blocked` -> `stuck`, `out_of_budget` with
  `battery` -> `low_battery`, anything else silent. `battery` is a
  `_finish`/`_end` keyword set by the battery's ends: the floor, the
  ladder's Reserve or power-off read by `_battery_spent`, the robot
  server's `BatteryReserve` refusal (`_finish_preempted`), and a return
  reserve whose reason starts `battery`. It rides in `_pending_end`, so a
  trip home keeps it and a resume after a charge drops it. The line is
  asked on a daemon thread (`mission-say`, `_say_thread`): on `busy` again
  every `SAY_RETRY_EVERY_S` (0.25 s) for at most `SAY_END_RETRY_S` (5 s),
  and no more once a newer mission has started (`superseded`: the class's
  `_say_gen`, counted in `start()`, against the runner's
  `_say_generation`; review); any other answer is final. The next
  mission's start line cuts an end line still playing (the body spec). With `return_to_dock` on the line plays as
  the mission ends, after the trip home.
* **Record.** `runner.speech` is `{"start": {event, before, ok, reason,
  waited_s} | None, "end": {event, ok, reason, tries} | None}`, in
  `status()` as `speech`; it holds no words. A start line that played
  adds one log line (`said the start line before <move> (waited N s)`).

### The route-health gate (3.353.F)

The board's Wi-Fi command route (3.217) can stop delivering while the robot
server still answers every `/action`: the verb moves nothing and comes back
blocked. After a step that came back not executed, the runner's next tick
(after the cooldown, before the step) reads the robot's `/health` once
(`robot.get_health()`, duck-typed: `RemoteRobot` has it; a body without it
is never gated) through `call_with_timeout` (`ROUTE_PROBE_TIMEOUT_S`, 2 s).
`route_down_age()` takes `motor_board.command.last_delivered_age_s`
(robot/board_http.py's `status()`; None for a serial board, the simulator
or an older server: no hold), and reads it as 0 unless the route's latest
attempt failed, within `ROUTE_FAIL_RECENT_S` (1 s) (`last_failed_age_s` at
or under both): an idle route under `drive: direct` sends nothing and ages
without fault, and a sender that stopped trying says nothing of the route
now, so a route back during a hold is not read down for good (review).
Under `drive: ros` the controller posts zeros at 20 Hz, so a dead route
fails every 0.1-0.2 s. Over `ROUTE_DOWN_S` (2.0 s) the mission
HOLDS (`_route_gate_holds()`): no step, no decision, no vision call; the
tick returns at once with `_last_tick_at` updated (B3.3 sees a live loop);
the hold's seconds are paused time (`_route_paused_s()` in `_paused_s()`);
`/health` is read again every `ROUTE_PROBE_S` (1 s). The route answering
again (or the read failing: the link's own budget, 3.208, judges a robot
server that does not answer) ends the hold and the step runs. A hold of
`ROUTE_HOLD_MAX_S` (300 s), or held time over the mission reaching
`ROUTE_HELD_TOTAL_MAX_S` (600 s: a route that flaps), ends the mission
`failed`, `end_code` `route_down`. Any end closes an open hold
(`_close_route_hold_locked()` in `_finish`). A hold opening zeroes
`_refused_forwards`: the refusals that armed it were the route's. A failed
or timed-out `/health` read ends a hold (the step decides, and the link's
budget judges a silent server); a timed-out read leaves its
`call_with_timeout` thread to finish on the client's own timeout. Switch: the constructor's `route_gate` (on); no config key
(3.335 held `config/robot.yaml` and `control/brain_config.py`). The
runner's own state: `_route_armed`, `_route_hold` (since, probe_at, age),
`_route_held_s`, `_route_holds`.

### Schedules (3.163.B)

`control/scheduler.py` decides when; the brain server checks and starts. A
`Scheduler` task on the brain's event loop ticks every `TICK_S` (10 s) on the
local wall clock (`SCHEDULE_CLOCK_FILE` adds an offset, for an accelerated
harness only). At each tick it first notes the dock (in the simulator only:
the first usable SLAM pose, used until a mission's `status.dock` is known; on
a robot the dock is only ever a mission's own), then for each schedule's due times since it
was saved (at most a day back): a due time already ended is passed; one older
than `GRACE_S` (600 s) ends `skipped` with the last reason it waited on
(`mission_running` recorded as `busy`), or `missed_down` if no tick saw it;
otherwise the checks run, in D3's order: `disabled`, `robot_unreachable` (no
`/health`, or a robot server with no `autonomy_latch`, which would lift a Stop
on our start), `not_allowed_here`, `mission_running`, `autonomy_lapsed` (3.145's lease lapsed: latched with no person's Stop), `person_stop_latched`,
`person_holding` (`authority_holder` ranked as a person), `ros_not_ready` (no
usable SLAM pose), `not_docked` (the pose further than `DOCK_TOL_M` or
`DOCK_TOL_DEG` from the dock), `battery_not_normal` (`battery_too_low()`). A due
time that passes them writes `firing` to `runs.jsonl`, fsynced, before
`launch(req, lift=False, started_by="schedule:<id>")`: the start
`POST /mission/start` uses, except that it calls `RemoteRobot.open_mission()`
(`POST /autonomy/resume {"lift": false}`) instead of `resume_autonomy()`, so a
Stop latched even between the check and the start is never lifted. A start
that then fails ends `skipped` (`person_stop_latched`, `battery_not_normal`,
`mission_running` or `start_refused`), never tried again. `started_by` rides in
status, 3.99's line and 3.162's report.

### The return to the dock (3.156.B)

`brain/dock.py` holds the trip; the runner holds when it runs.

**A stall on the way home (3.172 F2).** Under a live nav2 goal, `ReturnTrip`
counts `STUCK_S` (45 s) of travel under `STUCK_M` (5 cm) as a stall: translation
only, because a pivot that swings and is refused looks busy. It cancels its own
goal, backs off with the guarded REVERSE, and if that is refused queues one
bounded creep forward (`NUDGE_S`, the escape's), then sends the goal again.
A creep is made once per `STUCK_PLACE_M` (0.30 m). `STUCK_ROUNDS` (3) shifts that
leave the robot within that of where the stalls began end the return `failed`,
reason `no_motion`, at the next stall, instead of waiting out `RETURN_MAX_S`.
Since 3.260.J the robot server's `vetoed` on `GET /world/goal` is a stall too
(`_vetoed_stall`, explore's 3.245 rule): a run of refused nav2 twists whose
`for_s` is at least `VETO_STALL_S` (3 s), counted from no earlier than the
goal's send, with the robot under `STUCK_M` on since the run began or it last
moved (a run whose start moves by more than `VETO_RESTART_S`, 0.75 s, is a
new one), goes through the same cancel, back-off and `STUCK_ROUNDS` count at
once; `STUCK_S` stays the backstop when no `vetoed` is read. Under a correcting
goal it is given up to the judge, as a `_stalled` one. The values are copied
from `brain/explore.py` (no load-time import) and a test holds them equal. A
refusal because the just-cancelled goal still holds the robot is a wait
(`MAX_HOLDS` polls), not a person's preemption. Every move goes through the agent's `SafetyController`; a person's Stop, a preemption
or Reserve still propagates from the cancel and from each verb.

**A tight-spot start (3.228.B, F4).** `wedged(safety)` is true in two cases:
forward under the safety bar with no room to turn on the spot, or (3.418)
forward under `WEDGED_AHEAD_CM` (20 cm) with the turn room under
`CANNOT_TURN_CM` (2 cm), a body whose corners do not clear. The bar alone was
enough while it was 20 cm; at 5 (3.370) robots boxed in with 6-9 cm ahead no
longer escaped. A test holds `WEDGED_AHEAD_CM` within 1 cm of what the robot
server asks of a FORWARD at speed 50 (19.5 cm). No room to turn is
`turn_room_cm()` (the nearest scan return, the self box's own left out, less
the chassis' corner radius, 17.1 cm) under `TURN_MARGIN_CM` (10 cm; room for
a turn and a drive out to the side). Unknown readings are not wedged. The
trip's first step checks it once; wedged, and again when a goal ends
aborted with the robot moved under `UNMOVED_M` (0.15 m) since it was sent,
`ReturnTrip` backs out before the goal (`escapes` in its summary): up to
`ESCAPE_BACKS` (3) guarded REVERSEs at `NUDGE_SPEED` for `ESCAPE_BACK_S`
(3.3 s, ~10 cm each), while it stays wedged, ending at the first refusal. A
refused first one creeps forward once, only with less ahead than the safety
bar (3.418).
At creep speed because the robot server passes a REVERSE only along its
retrace track (3.224), and a nook entered to the 20 cm bar leaves ~10 cm of
it, which a REVERSE at `CREEP_SPEED` (a 20 cm bar) never uses. A wait on the
mission's own cancelled goal retries the same REVERSE (`MAX_HOLDS`). One
whose time ran out having backed out under `ESCAPE_SHORT_M` (0.05 m)
(`only_lined_up()`) spent it lining up: it is asked for again, uncounted, once
per escape (3.410). A stall's back-off does the same, once.
`MissionRunner._back_off()` does not: two REVERSEs in one tick could reach the
brain server's tick timeout, and its next episode goes on from that heading.
`ESCAPE_BACKS = 0` turns all of it off. The time reserve counts it:
`reserve_reason(..., is_wedged=)` adds `ESCAPE_RESERVE_S` (15 s) to the
trip when the time left is within that of `T_home` and `is_wedged()` (the
runner passes `wedged(agent.safety)`, asked only in that window) says so;
`last["escape_s"]` records it. Both of `wedged()`'s cases count here.
* **The dock** (`status.dock`, `{x_m, y_m, theta, source}`) is read from the
  world's pose at `start()` by `dock_from_pose()`: the pose's `dock` when it
  carries a readable one, `source: saved_map` (3.156.E: under `world: ros` on
  a matched reload, the saved map's `dock_pose`, the same point for every
  mission on that map); else the pose itself, `source: start`. None when the
  pose was not usable: the return is then `skipped`, `no_dock`, unless the
  dock is read late.
* **What a start asks** (3.445): `read_for_start()` makes the requests
  `start()` needs: the pose once more when none named a dock, the body
  (`_dock_clear_m()`) when zones are set, the odometry when the dock is still
  unknown and there is a navigator. `start()` calls it when nobody has, and asks
  nothing after it: a read that failed stays unread. The ticks ask for the
  body and the pose again (`_nogo_clear_retry()`, `_late_dock()`), never for
  that odometry, so then only a saved map's dock is taken late. The brain server calls it on a
  thread before its last look for a Stop, so none of these runs on its event
  loop. `set_nogo(..., ask=False)` uses the body's clearance as read so far; the
  brain calls it once more right before `start()`, with the store as it is then
  (not when its file cannot be read: the set read before stays), because a zone drawn while the start waits reaches no runner by its own route.
* **A dock read late** (3.194, `_late_dock`): with `return_to_dock` on, a
  navigator, and no dock at `start()`, `start()` logs it and keeps the wheel
  odometry (`robot.get_odometry()`, usable only); each search tick then reads
  the pose again, at most once a `LATE_DOCK_EVERY_S` (1 s, the mission's
  clock), and an end in `RETURNS` reads it once more (forced) in `_finish`
  before `_return_wanted` can answer `no_dock`. The forced read runs before
  the wheels stop, so it takes a `saved_map` dock only, with no odometry read.
  Every late pose read is bounded by `POSE_READ_S` (`call_with_timeout`), and
  each unforced try samples the odometry first, whether or not the pose is
  usable, so motion latches `_dock_moved` within a second of happening. A `saved_map` dock is
  taken whenever read. A `start` dock is taken only while the odometry says
  the robot has not moved since `start()` (under `LATE_DOCK_MOVED_M` 0.05 m of
  path and `LATE_DOCK_TURNED_DEG` 5 deg); odometry unread at either end, a path
  that shrank (a robot server restart) or any earlier read that showed motion
  (latched, `_dock_moved`) counts as moved (a move and a restart inside one
  try's second, or a robot carried with its wheels still, are not seen), because a start pose read after a
  move is not the dock. With the return off, a saved dock that becomes
  readable only later does not reach E2's no-go split (not covered). Taken: `status.dock`
  gains `late_s` (seconds after the start), a log line says how late and from
  which source, `HomeBudget` starts, and E4's no-go split runs again (and the
  robot server is sent the zones in force if they changed). Never read during
  the return, the charge or after the end; the pose read and the odometry run
  off the lock.
* **When** (`_return_wanted`, `RETURNS`): after `found`, `room_reached`,
  `exhausted`, `out_of_budget`, `arrived_unconfirmed` and `blocked`, with
  `return_to_dock` on (the constructor's default is off; the brain config's
  is on, passed by `control/brain_server.py`). Never after `cancelled`
  (`skipped`, `person`), `failed` (`fault`) or `out_of_budget` at the
  battery's Reserve or Power-off (`battery_reserve`); with no navigator
  (`no_nav2`). Off: `return` is None and the end is today's.
* **A navigator for a mission that does not explore** (3.156.E, D2): with
  `return_to_dock` on, `control/brain_server.py`'s `_return_navigator()`
  builds a `RemoteNavigator` for a mission with no explore search -- only
  with a robot server to ask (`world_url`, or a robot with a `base_url`: an
  in-process robot asks none, so offline mode dials nothing) -- and keeps it
  only if `available()` says the world takes goals. It never refuses a
  start: a world that cannot take goals, an unreachable server or a client
  that cannot be built gives none (the return `skipped`, `no_nav2`); a
  refused secret is also none, logged as a warning. Off builds none. The
  runner wraps it as `_GatedNavigator(goals_allowed=..., clears_keepout=False)`:
  the agent never holds it, a goal before the return phase answers
  `{"accepted": false, "reason": "not_returning"}`, and its end clears
  the robot server's keepout marks only if the trip home sent a goal. **One intended change, pinned**
  (`test_the_time_reserve_now_ends_a_mission_that_does_not_explore`): with a
  navigator home, D3's return reserve now ends such a mission early too, as
  it ends explore's. G4's in-process half (`evaluations/dock-3156e/`): with
  the return off, 20 seeded frontier missions end as `dev`'s (0 differ),
  and again at the 5 cm stop distance against the code before 3.156.E with
  3.216.C's reaction time (3.423, `evaluations/remeasure-5cm-3423/`: 0 of 20
  differ), four of them re-run in the suite.
* **How:** `_finish` stores the decided end in `_pending_end`, builds a
  `ReturnTrip` (the dock, the gated navigator, the agent's `SafetyController`,
  the world's pose and map, the clock and `idle`), logs `<outcome>: <note> --
  returning to the dock`, stops the wheels, cancels the search's own nav2
  goal (`cancel_own()`: the brain's stop spares it) and returns with the
  mission still running. Each `tick()` then runs one `_return_tick()` (before the budget:
  the return is the end's, bounded by the trip's own `RETURN_MAX_S`, 600 s)
  and returns `self._running`. The trip: a nav2 goal to a staging point
  `STAGING_M` (0.30 m) back along the dock's heading -- or the dock itself
  when the map has no `STAGING_CLEAR_M` (0.25 m) of known free space around
  it -- then a turn to face the dock, a creep on guarded FORWARDs, and a
  turn to the dock's heading. Every verb is `check_and_execute`. A goal
  that aborts is followed by one guarded REVERSE and the goal again (twice
  each for the staging point and the dock); three refused verbs at the
  staging point go to the dock itself; a refused goal is retried every
  `GOAL_RETRY_S` (1 s) for `return_wait_s` (30 s), then `skipped`,
  `no_nav2`. Docked: the pose within `DOCK_TOL_M` (0.10) and `DOCK_TOL_DEG`
  (10); else `failed` with the reason (`not_aligned`, `vetoed`,
  `nav2_<state>`, `timeout`); an approach that takes `3 * MAX_ACTIONS` steps,
  acting or not, ends `not_aligned` (review 1: it could loop with no verb).
  A goal under way is polled every `POLL_S` (0.5 s). Then `_end` with the
  decided outcome.
* **Whole-move verbs in the approach** (3.198). Under `drive: ros` a straight
  verb is whole 0.30 m moves (`robot/ros_drive.py` `moves_for`), so a creep
  cannot close a residual under half a move. nav2 ends a goal on its checker's
  circle (0.10 m), so before 3.198 the dock error was nav2's stop error at the
  staging point, mirrored past the dock. 3.195's ten live finds ended
  0.088-0.103 m past it.
  * **D1, no pivot cycle.** The creep's guard (the next move would overshoot
    by more than it closes, `abs(along) < 0.5 * _step_m`) sends it to `final`.
    If `final` then finds the error above `DOCK_TOL_M` and under half the last
    move, it never turns back to the dock: the turn and the skipped creep
    pivoted 180 degrees back and forth at one place until 40 verbs
    (3.195 c-1, 3.156.D run 2). It sends D2's goal instead. Once D2 is
    spent, it ends `not_aligned: <m> m, <deg> deg`.
  * **D2, a correcting goal.** `_fine()` sends one nav2 goal past the dock,
    on the line from the robot through it, by how far from its target nav2
    ended its last goal (`_nav_stop_m`, read after that goal's `succeeded`,
    at most `FINE_AIM_MAX_M` 0.20 m). nav2's checker then ends it on the
    dock, and the approach goes to `final`: the dock's heading, then the
    judge.
    * At most `FINE_TRIES` (2).
    * It is sent once a creep has moved more than `QUANTUM_EXCESS_M`
      (0.05 m) beyond what it asked (`_quantum_m`: the body's moves come
      whole) and the error is over `FINE_ABOVE_M` (0.05 m), even inside
      the tolerance. It is also D1's answer on any body.
    * The goal goes through the gated navigator like the trip's own. A
      refusal is retried every `GOAL_RETRY_S` (the brain's last verb holds
      the robot until it lapses). A person's refusal raises `Preempted`,
      which ends the return `cancelled`. A goal not taken within
      `return_wait_s` (or after that many refusals, for a clock that does
      not move) spends the correcting goals and goes to the judge on the
      pose as it is: docked inside the tolerance, else `failed`,
      `not_aligned: <m> m, <deg> deg` (the trip's log says the correcting
      goal was not taken). A goal that does not succeed goes to the judge,
      with no back-off beside the dock.
    * `status.return.fine_goals` counts the goals started, taken or not.
    * `_quantum_m` only says that the moves come whole. "Under half a
      move" is measured against the last creep's measured step
      (`_step_m`), because a move cut short (0.186 m in the sweep) is no
      guide to the next one's size.
    * A verb in the approach refused because the mission's own goal still
      holds the robot (`is_own_goal_refusal`) is a wait, as in `_move`: at
      most `MAX_HOLDS` polls, not counted as an action.
    * Known limits (Thermos):
      * The correcting goal's aim is not checked against the map, so an aim
        into the charger can cost two refusals or stalls.
      * A pose docked at 0.05-0.10 m that a correction leaves worse ends on
        the second try's judge; the best pose seen is not kept.
      * A SLAM jump of more than 5 cm between two creeps reads as whole
        moves, which costs one unneeded goal.
  * Continuous verbs (`exact_verbs`, the car under `drive: direct`) never
    set `_quantum_m` and close the residual with the creep, as before.
    Pinned: `tests/test_dock_quantised.py`. Sweep:
    `tests/dock_quantised_sweep.py`, records in `evaluations/dock-quantised-398/`.
* **Who still wins:** an end landing during the return (`stop()`, `abort()`)
  ends the return `cancelled` (by `stop`/`dpad`) or `failed` and the mission
  with the decided outcome and note. In `_return_tick`: `BatteryReserve` ->
  `failed`, `battery_reserve`; `AutonomyLapsed` -> `failed`;
  `StoppedByPerson` -> `cancelled`, `stop: ...`; a `Preempted` naming an
  autonomous holder -> `failed`, `error: preempted by an autonomous driver:
  ...`; another `Preempted` (a person's D-pad or tap-to-goal, or no holder
  named: `_person_holder()`) PAUSES the return (3.288.E, the user's option
  2): `_hold()` as in the search, nothing sent, the decided outcome
  untouched (3.288.D's re-judge does not run once an end is decided);
  `_return_tick()` then runs B's `_held_tick()` first, a refusal its probe
  hears going to `_phase_refused()` (a person still holding: still paused;
  anything else ends the return through `_refusal()` as above); on the
  release `_resume_return()` ends the trip's own goal if still live
  (`cancel_own`) and `ReturnTrip.resume(held_s)` starts the trip again from
  where the person left the robot: queued moves and the escape dropped,
  stall, refusal and approach counts cleared (`MAX_ACTIONS` counts from the
  resume, `_act0`), a goal to the current target (the staging point, or the
  dock once `direct`), `t0` moved on by the hold (`RETURN_MAX_S` leaves it
  out), the start's wedge check not run again (the goal goes first; an
  unmoved abort still backs out), what the person drove left out of
  `metres`, `holds` counted in `status.return`. A refusal `a nav2 goal is
  ...` while the goal in progress is the trip's own (`_own_goal_refusal()`,
  past `_approach`'s `MAX_HOLDS` wait) is no person, no hold:
  `cancel_own()` and `ReturnTrip.own_goal_cancelled()` (the wait starts
  again where the trip is, its approach and budgets kept), at most
  `OWN_CANCELS_MAX` (2) times, then the return `failed`, `own_goal_held:
  ...`. A `ros is driving` refusal past that wait is an autonomous holder,
  `failed`, as before 3.288.E. A phase ended
  by the hold's probe closes the hold in `_end()`.
  `MissionHalted` returns; any other error ->
  `failed`, `error: ...`. A person's end (a Stop) still writes its
  3.99 intervention line (`interrupt`): the line keeps the decided outcome,
  with `return: cancelled` and the person's `intervention`; an abort or a
  fault during the return sets `status.error` (`during the return: ...`).
* **The return reserve** (D3, `_return_reserve` in `_out_of_budget`, every
  tick, only with a dock and a navigator): `HomeBudget` keeps this mission's
  driving speed (metres over seconds of ticks that moved 1 cm or more, a
  gap between reads counting 10 s at most, a verb running up to 7 s; 0.10
  m/s before 30 s of driving, never under 0.05) and drain rate. Since 3.225
  the battery half reads the pack, not the motors' sag (a sag only lowers a
  reading). The runner passes `/battery`'s `at_rest` with each reading.
  A drain is measured within one kind of reading only -- at rest against
  at rest, moving against moving, never across, where the sag would read as
  drain: between the highest of that kind in the record's first 60 s
  (`REST_WINDOW_S`) and the highest in the 60 s before now (else its
  latest), 60 s or more apart (`DRAIN_SPAN_S`); of the kinds that have one,
  the rate whose later reading is the more recent; before any, the rate
  known before the last charge, else 0. `rested_v(t)` is the latest rested
  reading carried forward by that rate; with none at rest yet, the window's
  highest moving reading, unprojected (it errs low). A body that does not
  report `at_rest` uses every reading as one kind, its windows ending at
  its last distinct reading. 3.140's two first surveys ended at ~100 s on
  one sagged sample read as a 22 V/h drain by the old first-to-last rule.
  Known limit: 0.5 s of rest may leave a reading still recovering from a
  sag (measured on the Rover, 3.137.E). The runner's floor check and the
  robot server's ladder still read raw voltages. Within 0.5 m of the dock there is no reserve (`at_dock`): nothing to
  drive home, so a short limit is not ended at once. `T_home = 1.5 * L_home / v + 30 s`,
  `L_home` the path home on the brain's map (`reach` from the dock at the
  body's pass clearance, `frontier.pass_clearance_m` of `describe()`'s
  footprint, 0.15 m on the Rover: `MissionRunner._pass_m`, handed to
  `HomeBudget(dock, pass_m=)`, 3.316; recomputed after 0.5 m or 30 s; 1.5 x
  the straight line when the map does not connect them, or the body cannot
  be read). The search ends `out_of_budget`,
  `return reserve -- time: ...` when `T_home` exceeds the time left, or
  `-- battery: ...` when `rested_v - 1.5 * r * T_home` is under
  `battery_floor_v + 0.1`. `status.budget.home` carries the last prediction.
* `status.return`: `state` (`returning`, `docked`, `failed`, `cancelled`,
  `skipped`), `reason`, `after` (the decided outcome), `decided_at_s`,
  `phase`, `actions`, `reversals`, `metres`, `elapsed_s`, `goal_id`,
  `direct`.

### Recharge and resume (3.156.D, simulator only, off by default)

`recharge_resume` false is B's end exactly. On:
* **Only a battery end charges**: the floor or the reserve's `battery:`
  reason (`_want_charge()`). Time, calls, the step backstop and Reserve never
  do. The decided `out_of_budget` stays in `_pending_end` as the fallback;
  only reaching `resume_v` drops it.
* **At the dock** `_return_tick` starts a `brain/dock.py` `Charge`, unless
  the return did not dock (`not_docked`), `MAX_CHARGES` (3) are used, or under
  `RESUME_MIN_S` (120 s) of the limit is left (`no_time`).
* **While charging** `tick()` goes to `_charge_tick()`: the limit is paused
  (`_paused_s`), and only `mission_wall_limit_s` (a total) still runs. Leaves
  at `resume_v`, two distinct samples at or over it. Other ends: `no_charge`
  (no 0.05 V rise in `charge_stall_s`), `left_dock` (over 0.25 m),
  `wall_limit`.
* **A person.** Nothing moves while charging, so nothing would be refused:
  every 2 s (`CHARGE_PROBE_S`) a `LOOK_CENTER` under the brain's driver name
  is arbitrated like any brain command. A Stop's latch refuses it:
  `cancelled`, the decided end. A D-pad's hold (a person's `Preempted`)
  PAUSES the wait (3.288.E): B's `_held_tick()` runs first while held;
  on the release `Charge.held(span)` moves the stall clock on by the hold
  and the wait goes on; a `left_dock` after a hold in this wait does not end
  the mission: `_charge_rehome()` drives back (a new `ReturnTrip`,
  `_charge_wanted` set, `_charge_again` so the charge at the dock is the
  same cycle -- a drive back that fails keeps the cycle counted --,
  `status.charge.state` `returning`, `status.return.reason` cleared).
  Reserve heard by the hold's probe on the charger is no answer (the
  robot server's ladder refuses autonomy at Reserve whoever holds the
  robot): the hold stays open, its `detail` the Reserve words, and is asked
  again a probe on -- never an end of the charge; a pack on the dock charges
  past Reserve; otherwise `_reserve_hold_over()` -- bounded battery and
  pose reads, nothing sent, `Charge` untouched (its own record,
  `_reserve_hold`, reset with each hold) -- ends the charge `left_dock`
  (a usable pose more than `LEFT_DOCK_M` off) or `no_charge` (no rise of
  `CHARGE_RISE_V` in the charge's stall time since the hold first heard
  Reserve: off the contacts, or an unknown pose), as before 3.288.E --
  nothing charges there and autonomy is refused, so no drive back -- but
  only once the robot has stood within `RESERVE_STILL_M` (5 cm) for
  `RESERVE_STILL_S` (3 s) since a usable pose last showed it moving (an
  unknown pose never restarts that clock, and a move restarts the
  voltage's too: a sag recovering after the person's driving is no charge),
  so the end's stop does not land on a person still driving it (at Reserve
  the probe cannot tell). Known limits: a pose unusable for the whole time
  the person drives cannot show the motion, so the end (after the stall
  time with no rise) may still stop them; one such tick reads the probe,
  the battery and the pose, each bounded (2 s), so a robot server slow on
  all three takes up to 6 s, past a drill's 3 s `tick_timeout_s`. The
  battery read keeps the status's `battery_v` current in such a hold. Outside a Reserve hold
  the battery is not read during a hold (nothing moves). Drive-backs are not capped: each needs a
  person's hold. A hold on the charger
  is paused time once (`_held_charging_s`: the charge's seconds already are).
  `mission_wall_limit_s` still counts a hold (a total, charges and all).
  Reserve on the probe is ignored (on the charger it passes); other probe
  errors are logged.
* **Resuming** calls the agent's `set_aside()` (explore only: recharge needs
  a navigator), which forgets the goal in flight, the approach, what was
  pending and the ask, uncounted. Everything learned stays. The next goal is
  the drive back. `HomeBudget.recharged()` keeps the prior drain rate until a
  new 60 s span exists.
* `status.charge`: `state` (`charging`, `resumed`, `not_docked`, `no_time`,
  `no_charge`, `left_dock`, `wall_limit`, `cancelled`, `failed`), `reason`, `cycles`,
  `resume_v`, `v`, `from_v`, `charging_s`, and `history` (one row a completed
  charge: `from_v`, `to_v`, `seconds`, `at_s`, `after`).
* **The stand-in**: `SimBattery(charge_v_per_s)` (`SIM_BATTERY_CHARGE_V_PER_S`),
  rising only while `MockRobot` is at rest within `CHARGE_PAD_M` (0.30 m) of
  its start pose. The server has no new route; `robot/` is unchanged.

### Asking again after `arrived_unconfirmed` (3.53)

The failed confirmation's error also carries the frame (`arrival_frame`,
set by the agent beside `arrival_readout`); the runner holds it with the
readout and `_finish()` keeps it as `_arrival_frame`. When `mission_loop()`
ends on its own and `runner.late_confirmation_pending()`,
`start_reconfirm()` starts a `Reconfirmer` (`control/reconfirm.py`):

1. `late_update(state="waiting")`; then, every `reconfirm_probe_s` until
   `reconfirm_window_s` has passed, one `GET <vision_url>/health` (free; the
   vision service's existing route, timeout `min(3, reconfirm_probe_s)`).
2. On a 200, `runner.late_ask()`: it returns None without calling if the
   record is already final (checked under the lock), else the policy's
   `confirm_arrival(frame)` on the stored frame under
   `call_with_timeout(vision_timeout_s)`. `paid_calls` is counted in the
   same locked step as the check, so a cancel that lands while the call is
   out ships a record that includes it, and when that call returns the row
   is sent again with counters that include it; a cap refusal (decided
   locally, no I/O) takes the count back, on a final record too, and that
   record is re-sent; `_tier.stats` is refreshed from the policy afterwards. A raise
   is retried on a 200 no sooner than `reconfirm_window_s / 2` later (capped
   inside the window; a window that runs out after a failed call ends
   `failed`, not `expired`)
   (`/health` is shallow: it answers while Bedrock is down, so only a paid
   call sees that outage), at most two paid attempts, then `failed`. A
   call that outlives its guard (`TimeoutError`, "the late confirmation
   hung") is a failed attempt like any other (3.76 G1: it used to end the
   check at once, so a slow but working cloud lost its second attempt). It
   stays out on its abandoned thread and ends into its own box
   (`late_pending()`: `out`, then `value` or `error`); one that ends
   between the guard's look and `late_ask()`'s is used at once. The loop settles that
   first on every pass, before the deadline and without a probe: a value is
   the verdict (paid, never asked twice), an error (`LateCallFailed`, wherever it
   surfaces) is the reason if no attempt is left, never a second failed
   attempt. On the last attempt allowed the loop waits
   only while that call is out. A call that ends after a cancel made the
   record final re-sends it with that call's counters. While any
   confirmation is out (the mission's own, or a late one) `late_ask()`
   raises `LateCallInFlight` at once with nothing sent -- it never waits, so
   probes keep their pace and a cancel is seen at the next one -- and the
   loop asks again later; never two calls at once. A window that ends with
   a call still out after a probe answered is `failed`; with no probe ever
   answering it is `expired`. Not `_guarded_confirm()`, which maps the
   timeout away.
3. The verdict becomes `confirmed`, `refused` or `not_asked` (no call made:
   the policy's cap). The window running out is `expired`.

`late_update()` merges under the lock and never overwrites a final state
(the first answer wins, like the outcome); it returns None on a runner that
did not end `arrived_unconfirmed` with a frame. A final state logs one line
and re-sends `_metrics_row` with `stats.late_confirmation` (same `run_id`
and `finished_at`, so the same stored object). The re-sent row's counters
come from the policy at that moment (so they include the late call), and it
is sent only after every earlier send of the key has finished (the
original's `_metrics_thread`, then any earlier late row's
`_late_ship_thread`). Each late row is built, chained and queued in one
locked step from the record as it is then, so a row queued later is never
staler than one queued before it. A `POST /mission/start` whose
runner was built bumps `state["generation"]`, and once that runner has
started calls `cancel_reconfirm()` (3.443: a start refused or failing before
that leaves a check already waiting as it is), which records `dropped` before setting the cancel flag, so `late_ask()` refuses from that
moment. `POST /mission/stop` decides on the runner: it bumps the generation
only when the runner is still running; when the mission had already ended
it leaves a waiting check alone, and starts it itself if the loop was
cancelled in its post-tick sleep before it could. That Stop reads the
generation and claims the slot (`state["reconfirm"] = _CLAIMED`) before its
first await, so a second Stop cannot start another check beside it and a
Start meanwhile (which empties the slot and bumps the generation) leaves it
unable to start one for the old runner; `start_reconfirm()` also refuses
while the slot is held, and a claim still held when the handler raises is
released in a `finally`. After awaiting the old loop it clears
`state["task"]` only if that is still the task it awaited (3.61): a Start
during the await installed its own loop, which a later Stop must still be
able to cancel. Its closing `runner.stop()` is on the runner it captured,
which a Start can only follow once finished, so `_finish` returns without a
robot stop -- nothing reaches the new driver. `app.state.brain_state`
exposes this state, read-only, for tests. It starts the check after waiting for
`runner.finished` (set as `_finish`'s last act, which
`late_confirmation_pending()` also requires). A Stop that lands while the
runner is running marks it `operator_stopped`, and no later Stop starts a
check for it (the Guide tab sends Stop on every close; amendment 1). `mission_loop()` starts
a check only if its generation is still current. Both
`reconfirm_probe_s` and `reconfirm_window_s` must be positive, or it is
off. The outcome is never rewritten, `memory.found` stays false, and
nothing on this path calls the robot.

**`status.cloud` (3.56).** `create_app()` builds one `CloudWatch`
(`control/reconfirm.py`) when `vision_url` is set and `cloud_probe_s` > 0,
probing with `health_probe()` (timeout `min(3, cloud_probe_s)`). Its daemon
thread, started by the first `vision`/`tiered` start (idempotent) and
stopped on app shutdown, probes immediately and then every `cloud_probe_s`
while `state["runner"]` is running a `vision`/`tiered` mission, and
otherwise waits in 0.5 s steps without probing. `start_reconfirm()` wraps
its own probe in `cloud_watch.recording()`, so 3.53's late check feeds the
same record while no mission runs. `record(up)` sets `reachable` or
`unreachable`, moving `since` (wall-clock epoch seconds) only on a change;
a probe that raises is `unreachable`. `GET /mission/status` and the start
response carry `cloud: {state, since, checked_at, age_s, probes, probe_s}`
(`age_s` measured on the brain's monotonic clock -- a wall-clock step at boot once aged a fresh answer by hours, 3.76 G4 -- and `probe_s` the interval of whichever prober last answered, so the twin can tell an old answer
from a current one without comparing clocks; `state`
is `unknown` before the first probe), or `cloud: null` with no watch; so
does `POST /mission/stop`'s status (with a runner or idle), the last one the
twin draws before its poll stops. It is
not in `/health` (M5) and nothing reads it but the twin.

### Perception into the inventory (3.460.C, off by default)

`_sight_on` is set when `inventory_sight` is `on`, the runner keeps an
inventory, the job is a find and it has a target. Off, or for a survey, the
path is the one before it and no read is added.

1. **Ask.** `_HaltGate(on_ask=)` calls `_note_ask()` just before the robot is
   asked for a frame, so the moving rule knows when.
2. **Capture.** `_observe(frame)` runs `_hold_capture(frame)`: pose
   (which alone carries in what was remembered, `_seed_inventory`), scan, then
   odometry, held with the frame object in `self._capture`. Nothing is
   placed. A new frame replaces the held one. These reads run in a copied
   context with a link tally of their own (`_apart_from_the_tick`): one that
   goes unanswered is not the tick's lost link (3.208), and none raises.
3. **Join.** `_guarded_vision(frame)` takes the capture at entry, so it is
   spent whatever comes back. After the guarded call returns, `_join_sight()`
   reads `_perception` from the returned scene alone, never from the runner's
   or the tier's kept copies. The capture's frame must be this frame (`is`).
   `observe()` runs under `_lock`, and not once the mission has ended.

**A moving robot.** A served frame may be `FRAME_AGE_S` (0.5 s,
`robot/camera_stream.py` `DEFAULT_STALE_S`) old. `_moved_since()` adds up all
the turning (the body's and the camera pan's, together) and path between the
newest odometry read at least that long before the ask and the one read with the
capture. Each read keeps the pan of the frame it was read with. Over `SIGHT_TURNED_DEG` (5) or
`SIGHT_MOVED_M` (0.20 m), by more than a float's rounding (`SIGHT_ROUNDING`, 1e-6), the frame is `moving` and no evidence. So is one with
no read old enough, no usable odometry, or a path that shrank (a robot server
that started again). Reads come from the capture and from `_guarded_vision`'s
own, and only those since the one it measures from are kept. The report's
`sight_frames` counts every frame by what it came to; the table is in
`docs/engineering/perception/ENGINEERING.md`, "What counts as a look". **Known
gap:** odometry gives a net heading, so a turn and its way back wholly between
two reads does not show, and that frame is joined. The longest gap between two reads in the
tuning runs (seeds 4620 and 4621, 480 finds) was 3.61 s (simulator, no detector).

### A shutdown right after a mission's end (3.434.B)

uvicorn raises the SIGTERM again once its shutdown is done, and the process
dies there: no thread outlives it, daemon or not. So the brain's shutdown
(`_finish_ended_mission()`) waits for what an ended mission still writes, all
to one deadline, `END_SHUTDOWN_WAIT_S` (6 s) from its start: the end itself
(`finished`: its `/stop`, the saw, the debrief handed over), the saw's write,
the debrief (`debrief_done`), 3.99's intervention
line (`intervention_done`), the writer's queue, the mission record
(`MissionRecorder.finish_by()`) and the no-go keeper's thread (at most 2 s of
it). The last `END_WRITE_S` (1 s) is kept for the writer's queue and the
record's own last writes: every other wait, a map read included, ends before it.
What it gives up on is named in one warning. The
deadline covers the shutdown hooks only. uvicorn waits for open connections
before them, and that counts against the 8 s that `service/tunnel/run.sh`'s
cleanup waits before systemd kills what is left. `run.sh` limits that wait to
1 s (`--timeout-graceful-shutdown 1`), so the sum is 7.2 s: 0.2 s of uvicorn's
own, 1 s, and the hooks' 6 s. A request still unanswered after that 1 s, a
walk's frame upload included, is canceled. No other launcher passes a limit: a
brain started another way may wait on an open connection for as long as it
stays open.
The report (`mission-report`) is stored only inside the debrief, which waits
2 s for it, so nothing else waits for it here.

The hook holds the event loop on purpose, so no schedule can start a mission
while it waits.

### A Stop the robot server does not answer (3.448)

A request to a silent robot server hangs for `request_timeout_s` (10 s). A Stop
is answered within `STOP_ANSWER_S` (2.5 s) of its arrival, under the page's own
3 s, and holds nothing else up. An answered `/stop` whose no-go zones or report
are slow adds at most the report's 2 s.

* **On a running mission.** The loop's cancel handler starts the thread
  `mission-stop` (`end_off_loop()`), once a mission. In this order: `runner.stop()`
  (from its first step `_HaltGate` passes no move) with its `/stop`, the mission's
  record, then the no-go zones (3.161.B R-a) with the Stop's own generation. With
  no thread to be had, the event loop sends the `/stop`, and the no-go keeper the zones.
* **A cancel that is no Stop** (`operator_stopped` false: the app going down) keeps
  `runner.stop()` in the handler. A thread begun then can die with the process and
  its `/stop` with it (session management, M117).
* **With no mission.** `send_stop()` sends it on the thread `brain-stop`, or on the event
  loop with no thread to be had. No answer in time, or a refusal, is a 503 that says to
  tap Stop again.
* **`StopSent`** is one such `/stop`. `runner.end_stop` is that of the mission's end
  alone; a `/stop` in mid-mission writes nothing there. It is out from before the
  runner reads as over, and before any thread starts.
* **Sent again only by a person.** A Stop on a mission whose `/stop` failed sends one
  more. One still out is waited for, not doubled. One that was answered is left:
  `robot_answered` is `null`.
* **A start waits for it.** Handled late, an old `/stop` would end the new mission's
  move. So `launch()` waits up to `STOP_OUT_WAIT_S` (10 s) before it asks or lifts
  anything, then refuses with a 503 (a schedule's: `robot_unreachable`). A `/stop`
  never settled counts as out for 40 s (`GIVEN_UP_S`), so a fault cannot block
  starts for good.
* **Not waited for:** a `/stop` in mid-mission (a blind tick, a lost link) still out on the
  tick's thread when a Stop ends that mission. Handled late, it can end one move of the
  next mission, or a person's verb. It latches nothing. A start does wait for the
  end's own `/stop`, sent after it, so this needs the later one settled and the earlier
  one still out. The brain gives a request up after `request_timeout_s` (10 s in each of
  its parts). It was so before 3.448.
* **3.53's claim** waits for the end's last act in a task of its own (up to 5 s), so
  a slow close holds the Stop's answer no longer than its 2.5 s.

What stops the wheels meanwhile is the robot server's watchdog, or the motor
board's heartbeat if that server is frozen. The brain sends no second `/stop` by itself.

### A shutdown while a mission runs (3.434.F)

`control/shutdown_stop.py` `ShutdownStop`, one per brain. The hooks run only
after uvicorn's wait, so the `/stop` leaves at the signal instead, as the robot
server's own does (3.268). `install()`, in a startup hook, chains a SIGTERM and
SIGINT handler in front of uvicorn's; it sets an Event, and a waiting thread
calls `begin()`. An app stopped with no signal gets `begin()` from the hook.
`begin()` runs once and waits for nothing (3.448: with no thread to be had, its
`/stop` and the mission's end run on the thread that called it):

1. The brain counts as stopping: `launch()` answers 503, and no late
   confirmation (3.53) starts. `loop_cancelled` is set, so 3.99 logs no person's
   intervention.
2. The door is shut (`RemoteRobot.door`, a `MoveDoor`, shared with the
   navigators built for that robot). `_action()` and `RemoteNavigator.set_goal()`
   pass it right before the request, so no verb, look or goal leaves after this,
   wherever the tick was. A verb raises `MissionHalted`, which the tick takes as
   the mission being over; a goal answers `mission_ended`. A `/stop` and a
   goal's cancel do not pass it.
3. `robot.stop()` is sent directly, and `runner.stop()` ends the mission and
   sends its own. Two, because `_end()` sends none for a mission whose end has
   already begun, and a start in flight has no runner.
4. If moves were on the wire when the door shut, the `/stop` is repeated every
   `REPEAT_S` (0.1 s) until they are answered, and once after.

Each of these runs on a daemon thread of its own, because a `/stop` can block
for `request_timeout_s`. The hook then ends as in 3.434.B, to the same deadline.
It also waits for the direct stop and the repeats, for the mission's own nav2
goal to be canceled (`goal_done`), and puts back a person's Stop that a start in
flight had lifted. Once the hooks are done (`over`) no repeat is sent.

| Case | What is sent |
|---|---|
| No mission alive, none starting, no move on the wire | No `/stop`: it would end the verb of a person who is driving |
| Paused under a person's hand (3.288.B) | One `/stop`, the runner's own. It ends that person's verb, as a Stop on the brain does |
| A person drives while a move is unanswered | No more repeats, once `/health` names a driver of a person's rank. A read that fails or takes over `HOLDER_READ_S` (0.5 s) sends the repeat |
| SIGINT after SIGTERM | The `/stop`s at the first signal. uvicorn skips the hooks, so the record may be cut |

**Known limit: a move already on the wire.** The brain cannot call back a
request it has sent. If the robot server handles that move after the first
`/stop`, the wheels turn until the next repeat ends it: for 0.10 to 0.16 s in 10
simulator runs, against a bar of 0.3 s
(`docs/plans/ros-alignment/3.434-spoken-test-hang.md`, 3.434.F). A person who takes over between a repeat's read and the repeat loses
that verb.

**Known limit: a robot server that hangs.** What the hooks gave up on is still in
its queue, and it handles it when it wakes, after the brain is gone: several
`/stop`s (with a move in flight a repeat is given up on about every 1.6 s) and a
person's Stop being put back. Such a `/stop` ends the verb in hand, a person's or
a restarted brain's, and latches nothing. The Stop put back ends a restarted
brain's mission `cancelled`, by that person's Stop, at its next command; a nav2
goal already driving goes on until then. A start's `/autonomy/resume` that was
unanswered lifts the Stop when the server wakes, unless its void (3.399.R) was
handled first or is in that queue too. None of these moves the robot.

**A start and the Stop mark** (3.399.R; the mark is in the
[safety engineering](../safety/ENGINEERING.md)). `/health` says
`stop_mark: true`: this brain takes a page's mark. `/mission/start` takes
`stop_mark` (`{run, count}`) and `own_stops` (IDs), and passes them to
`resume_autonomy(mark, stops)`. The brain decides nothing about them.

* `RemoteRobot` gives each start an ID of its own (`start_id`), set before the
  request leaves. A refusal is `StartRefused`. No answer, a 5xx or a body that
  is no JSON is `StartUnanswered`. A 4xx was not run, so it is neither: the start
  is refused with a 503 that carries its words, and nothing is voided.
* Nothing starts then. The answer is `{detail, refused, stop_mark}`
  (`StartNotMade`): 409 for `stopped_since`, `restarted` and `no_mark`, 503 for
  `no_answer` and `waiting`. `detail` is a sentence that an older page can show.
* `ShutdownStop.ask()` holds the ID of an unanswered start before anyone hears
  of the failure, and its thread sends `/autonomy/void` every `VOID_EVERY_S`
  (1 s) until the robot server answers. A proxy's 404 or 5xx is no answer.
  Until then (`waiting`) every person's start gets the 503 `waiting`, and a
  schedule waits with `robot_unreachable`.
* The shutdown hook sends the void too, also for a resume still in flight. If it
  gets no answer by its deadline, asking every `HOOK_VOID_EVERY_S` (0.5 s,
  3.448) beside its wait for the reports, the brain ends without one, and the Stop that the start lifted
  stays lifted (the safety spec's "Not covered").
* The hook's put-back of a Stop not yet held is one relatch, given up after
  `HOOK_RELATCH_S` (2 s, or half of what is left), then the void to its deadline.
  With no thread to be had it is one void on the hook's own thread, sent only with
  the void's 3 s left.
* A put-back after an answered resume names the start, so it undoes that start
  alone. With no answer, or any failure, `ShutdownStop.hold_put_back()` holds
  the start's ID and sends the void as above (3.448). The robot server's marks
  decide: a Stop counted since, or a start accepted since, makes it change
  nothing. A robot client with no `void_start` or no ID sends it once, as before.
* A Stop on the search reaches the robot server and `/mission/stop` at once. If
  the robot server's refusal meets the mission first, `_stopped_by()` ends it in
  `/mission/stop`'s own words (`brain_stop`, "mission loop cancelled") and sets
  `operator_stopped`, so no late check follows.

**Both servers going down.** `run.sh` signals the robot server first, whose own
stop (3.268) latches autonomy as a person's does, under the name
`server-shutdown`. A mission that hears it first ends `cancelled`, `robot_stop`,
its note naming that stop, and logs no intervention (`_stopped_by()`). A
person's Stop that the brain heard first is one. Known limit (M82): the robot
server's `stop()` writes over an earlier latch, so a person's Stop that no brain command had
met by then reads as the server's and logs no intervention. Before 3.434.F it
logged one, under the server's name. The window is from that Stop to the brain's
next command: mostly one tick, and at most `vision_timeout_s` (20 s) while a tick
waits on the cloud. A running mission does not read the latch from `/health`.

### The end-of-mission debrief (3.359)

What a person reads after every find and survey
(`docs/plans/ros-alignment/3.359-mission-debrief.md`). `control/debrief.py`
`DebriefRecorder`, built in `start()` (`_db_begin`), is fed only through
`_db_call(name, ...)`, which times the call (`recorder_ms`), holds
`_db_lock` and swallows any error (logged once): a debrief never stops a
mission.

* **Feeds.** `_db_note_step(result)` after `_file_reading` on each completed
  step (the step's scene: `_perception`, `_tier`; and, under explore, a
  coverage sample from the agent's own `seen` and `_last_map`, no read);
  `_take_cloud_answers` hands every answer it takes (`cloud`); the recorder
  files them at the next `step()` so a call asked and answered on one frame
  pairs with that frame's dispatch, and judges `followed` against that
  step's action (the answer landed in its vision call). `_guarded_vision`
  hands the odometry the frame carries (distance driven: path length, no
  extra read) and the vision call's wall clock. `tick()` reads the tick's
  phase first (charging, returning, held, cooldown) and, after it, spends
  the time since the last tick into a bucket (`bucket_for`: driving,
  turning, navigating -- explore's WAIT --, waiting, blocked); `_end` spends
  the last tick's (`_db_close`, after the safe stop, no I/O, never raising) and marks a `found`, after which only
  late cloud answers are taken.
* **Episodes.** A run of consecutive steps whose `_perception` has a
  `match_probability`, or under the gate a `best_probability` (the
  strongest crop, perception spec), and is not `unavailable`. Each keeps its peak (P,
  step, time, label, bearing, box share and the frame's base64, a reference
  only), frames past the gate (`status` detected), the local VLM's yes/no
  landed on it and the cloud's answers (by `asked_seq`, else the open
  episode, else one closed within `LATE_ANSWER_STEPS`). Why one ended:
  `found`, `cloud_no`, `local_no`, `below_gate`, else `lost`. The best
  `KEEP_EPISODES` (4) by peak are kept, and the found one always (ranked
  first). The find is the episode open at a `found` end, else one closed
  within `LATE_ANSWER_STEPS`; an older sighting is not.
* **Pairing.** An answer pairs with the oldest dispatch of its trigger
  (`_tier.cloud_called` on the asking step); one with none keeps no step and
  enters no agreement count. A dispatch unmatched for `PENDING_STEPS` (30)
  steps is dropped. Visible, error and per-trigger counts run over every
  answer, past the ledger's cap too.
* **The build.** `_end` starts the `mission-debrief` thread (not a daemon:
  a restart straight after an end still saves it) after
  `_finish_saw`; it waits up to `DEBRIEF_REPORT_WAIT_S` (2 s) on
  `report_done` (the coverage), reads the counters under `_lock`
  (`_policy_stats()`, `arrival_verdicts`, the survey's labeller, explore's
  goals, the inventory's top 12), builds under `_db_lock`, sets
  `status.debrief` and calls `debrief_sink(debrief, frames)`;
  `debrief_done` is set either way. The brain server's sink decodes the
  frames and queues `ReportWriter.submit_debrief` behind the report's save;
  `ReportStore.attach_debrief` writes `debrief.json` and `debrief/<n>.jpg`
  (thumbnails) into the mission's directory, each file whole, refusing over
  `DEBRIEF_MAX_BYTES` (16,384); a report saved after it keeps them.
* **The dict.** `headline` (outcome, time, steps, `distance_m`, coverage,
  cloud calls, `cost`, `refused_moves`); `funnel` (null with no perception:
  frames, with a candidate, past the gate, local VLM asked and its answers,
  cloud asked and said visible, arrivals judged and confirmed, sightings,
  first-candidate and found times, `models` and `peak`); `near_misses` (the
  three best episodes other than the find) and `found`; `escalations`
  (calls, answered -- ledger rows plus cloud arrival verdicts -- and
  unanswered, `by_trigger`, local-to-cloud escalations, the local-vs-cloud
  `agreement` table keyed `local_yes/cloud_no` etc. on YOLOE + CLIP's gate
  at the asking frame, `followed`, latencies, and `ledger`, at most
  `MAX_LEDGER` (60) rows plus up to five arrival rows); `time` (`buckets_s`,
  their sum, `waiting_on_models_s` on the wall clock, holds); `survey` (the
  coverage curve `[at_s, camera_seen_m2, mapped_free_m2]` every 5 s,
  halved in resolution past 120 samples, when 90 % of the final camera-seen
  floor was reached, rooms named, label calls, goals, inventory).
* **Simulator honesty.** All frames `synthesised` (the simulator's
  `FrameReportedPipeline`): `funnel.source` is `sim ground truth`, with no
  `models`, `peak` null and no `peak_p` anywhere. Otherwise `models`.
* **Cost.** Calls whose reply carried `usage` (`brain/navigate.py` keeps
  it in `_navigate.usage` since 3.359) priced at `config/models.json`'s
  rates; the rest at `admin_prices.DEFAULT_TOKENS_IN/OUT`; no reply naming a
  model prices the route's configured model (`model_assumed`). `label`:
  `measured`, `estimate`, `price unknown` (no price: `usd` null) or `none`.

## Interfaces

### HTTP routes (`control/brain_server.py`)

Every route is prefixed with `ROUTE_PREFIX` (empty by default). All but
`/health` require `x-app-secret` when `APP_SHARED_SECRET` is set (401
otherwise; compared in constant time, Y19 S1; a non-ASCII secret in either
form, 3.267 open work 6). A blank (whitespace-only) secret admits no one, and
`create_app()` refuses a secret with no UTF-8 bytes (`refuse_unusable_secret()`,
after `refuse_open_lan()`; 3.267 open work 7). `RemoteRobot` and `RemoteWorld`
send the secret as UTF-8 bytes (httpx refuses a non-ASCII str header), as does
`_proxy_recording`'s forward to a peer brain since 3.267 open work 8. CORS allows the origins in
`config/robot.yaml`'s `server.allowed_origins` (`load_allowed_origins()`, the
robot server's list; `["*"]` as shipped and when absent; Y19 S3, 3.267). Since
3.267 item 3 it is parsed by `config/schema.allowed_origins()`, the robot
server's own parser, imported lazily (the walks Lambda imports
`brain_config` but never calls it, and ships no `config/schema.py`): a value
that is not a non-empty list of origins, an origin blank or with spaces around
it, a `server:` that is not a mapping or an unknown `server.` key is the same
`ConfigError` (a `ValueError`) at both servers' start, raised first in
`create_app()` (before `load_brain_config()`, so a file that is not a mapping is
the same `ConfigError` too). A `config_path` whose file has no `brain:` block
logs a warning: every brain key then runs at its code default. The module-level `app` loads
`ROBOT_CONFIG_PATH` when set and non-empty, else the shipped yaml: the robot
server's rule, so one launch's two servers read one file (3.267 item 3).

| Method, path | Body | Success | Errors |
|---|---|---|---|
| `POST /mission/start` | `MissionStartRequest` (below); first, after the 409 check and before the build, `robot().resume_autonomy()` (`POST /autonomy/resume` on the robot server) lifts a person's Stop's latch (3.84) -- one that is refused or gets no answer refuses the start (3.399.R, below); a start refused after it puts the latch back (`relatch_autonomy()`, 3.76 K2). The build slot (`state["building"]`) is held until the runner is in `state["runner"]`, or until a refused or failed start's runner is discarded (3.443), so a start meanwhile gets the 409 and 3.81.E's wait never reads an older runner. A start refused or failing after the build, in its awaits for the pose, the body (3.445), the no-go zones, the record or the runner's own last reads (`read_for_start()`, 3.445), ends as one in the build does: the runner discarded, a lifted Stop put back, a schedule's opened mission closed, the last mission's record back in `state`, its own record's `start_failed` saying which; the last mission's late confirmation (3.53) is dropped only once the new runner has started. None of the start's requests to the robot server runs on the event loop (3.445), so a silent one holds the start and never a Stop. Every wait that holds the slot is bounded (against a silent robot server at most 85 s before the cleanup, 3.445's table) but one, the disk the record is written to (3.443, M86): if it hangs, the start does not answer and every later start gets the 409 until the disk answers or the brain restarts; a Stop is still answered. First of all, with the slot held, a start waits up to `STOP_OUT_WAIT_S` (10 s) for a `/stop` of the brain's still out, and is refused with a 503 if it has no answer by then (3.448) | `{"started": true, "status": {...}}` | 409 `"A mission is already running."` (also while another start is not in place yet, 3.76 C2, 3.443); 409 `"Stopped while the mission was being set up."` when a Stop landed before the runner started (it is discarded, 3.443: also after the build); 400 config or validation error with its message (explore: an unreachable robot server or a refused secret is named as such, 3.76); 403 drill on a brain with drills off; 422 an unknown field or a bad type |
| `POST /mission/request/parse` | `RequestParseRequest` (`extra="forbid"`): `text` str, at most `MAX_REQUEST_CHARS` (500) | 3.176: `brain/request.py` `parse(text, names).to_dict()` -- `text`, `target` (null when no single object was named), `room_hint` (`{"type"}`, `{"name"}` or null), `attributes` (`colours`, `size`), `detector_prompts` (`[target]`, or `[]`), `unused` -- plus `names_read`. `names` are the room names a person gave the saved map the robot is on now (the pose's `frame_id`, `room_names.default_store()`); none with no saved map, and a store or pose that cannot be read gives none (logged), never an error. Rules only: no model, no paid call, nothing moves | 422 a bad body |
| `GET /mission/nogo` | none | 3.161 (D2): the zones on the saved map the robot is on now (the pose's `frame_id`): `{frame_id, closed: null, rev, zones, max: 30, unreadable, sent, dock_conflicts, dock_known}` (`sent`: the robot server's answer to the last send; `dock_conflicts`: 3.161.B part 2's E4, `[{id, reason}]` for each stored zone within the body's clearance (`world/nogo.py dock_clear_m()`: the footprint's circumscribed radius rounded up to the cm, 0.18 m on the Rover; the footprint from `describe()`, `GET /body`, since 3.312, read outside the send lock; a body that cannot be read leaves no zone out, as with no dock, warned once a failing streak; a running mission asks again at most every `DOCK_CLEAR_RETRY_S` (5 s) from its tick and splits its zones again once it can) of the trip home's last leg -- staging point to dock -- of the known dock: the saved map's (`pose["dock"]`), else the trip-home dock of the mission running on that map, never a finished mission's; while a mission runs on the map the list is its own `nogo_dock_refused`; such a zone is listed but not in force, and the file is never rewritten for it; a `stairs` zone is never listed or left out (3.243 D1: it stays in force, a hard stop in the robot server; an add of one covering a known dock is still refused)); `{frame_id: null, closed: "Survey first: zones are kept with the saved map.", zones: [], rev: 0}` with no saved map; a pose that cannot be read is `closed` with why, never a 500 | -- |
| `POST /mission/nogo` | `NoGoRequest`: `frame_id`, `op` (`add`, `delete`, `clear`), `rev` (the revision the person saw), `zone` `{x0, y0, x1, y1, kind}` (`kind` `area`, the default, or `stairs`, 3.243) or `line` `[[x, y], [x, y]]` (a wall, `world/nogo.py wall_from_line`), `zone_id` | 3.161: `control/nogo_store.py` (`<NOGO_DIR>/<frame_id>.json`, default `recordings/nogo`, atomic and fsynced, no expiry; a damaged file refuses every edit and is never overwritten) stores the edit, then the whole set goes to the running mission when it is on that map (`MissionRunner.set_nogo`, which leaves out a zone covering the mission's dock (`MissionRunner._nogo_dock()`: the trip home's `_dock` when the return can run -- on, with a navigator -- else the saved map's; only for zones on the saved map it was read on; read before the start by `read_dock(pose)` from the start's own pose read) -- logs it once and reports it in `status.explore.nogo.dock_refused`) and the zones in force to the robot server (`PUT /world/nogo`, `nogo_store.push`: only with a robot server to ask, never raises). A mission's start does the same before it can move; a mission that left zones out sends the stored set again (split for the saved dock only) however it ends -- on its own or aborted (the loop's end), or by a person's Stop (after the car's stop, before the Stop answers; 3.161.B R-a) -- never for a mission a later start superseded (its generation, checked under the one lock every send takes, with the store read under it too, so a newer edit is never undone), and a mission's own sends (a lookup, a late dock read) only while it runs; a keeper thread (3.161.B K2, started with the app, stopped at shutdown; it replaces R-f's single start-up attempt) keeps the robot server holding the set in force (one thread per app start, its own stop event, joined at shutdown): every `NOGO_KEEP_POLL_S` (2 s) it reads the pose and, for a saved map with zones stored, sends when that (SLAM session `map_id`, `frame_id`) has not yet taken a send, or when `GET /world/nogo` (`nogo_store.held`) shows the copy's frame, ids or corners differ, `sent` false, or the bridge holding fewer (`nogo_store.lacking`; an unreadable answer is no reason to send) -- so a brain that died mid-mission, a robot server or a bridge not up at start-up, a reload, a new container and a robot server restart all get the set; the set in force is the running mission's own set on that map (never the stored set over its reduced one), else the stored set split for the saved dock, decided (its dock too) and sent under the send lock, and nothing while a start is between its generation bump and its runner (`nogo_starting`, a count dropped in a `finally`, so a start that raises never holds it); nothing stored: no send (R-f), except an empty set to clear a copy still holding zones; a refused send (not accepted, or `sent: false`) or a pose unreadable while zones are stored for the last map it named (before any, for any map: `NoGoStore.any_zones`) backs off through `NOGO_BACKOFF_S` 1, 2, 4, 8, 16, 30 s (30 s for ever), one warning (`no-go zones not taken`) a failed attempt, at the cap a repeated reason at most every `NOGO_REPEAT_LOG_S` (60 s); a send never moves the robot. With no dock known nothing is left out. Answers as `GET` | **409** no saved map, another saved map ("reload"), a stale `rev`, a bad or 31st zone, an unknown id, an add covering a known dock (`nogo_store.DOCK_REFUSED`, the operator's words, shown as the twin's toast); **422** a wall that is not two points; **503** the pose unreadable, or (3.312) an add with a dock known and the robot's body unreadable (its size decides the clearance; not guessed) -- except a `stairs` zone, never left out for the dock, which is stored unjudged |
| `POST /mission/stop` | none; `?reason=` (3.373.I, optional: `CANCEL_REASONS`, any case) is kept for the mission's record and `status.cancel_reason` when this Stop ends the mission. Any other word is logged and dropped, never a 422 | `{"stopped": true, "robot_answered": true, "status": {...}}` -- cancels the loop task, which ends the mission on a thread (3.448, "A Stop the robot server does not answer"); with no mission ever run, stops the robot anyway and returns the idle status. `robot_answered`: `false` when the `/stop` it sent or waited for has no answer or was refused, `null` when it sent and waited for none | 503 `{"detail", "robot_answered": false}`: no mission ever run, and the robot server did not answer or refused (3.448) |
| `GET /mission/status` | none | `MissionRunner.status()` plus `fault`; before any mission `{"running": false, "outcome": "idle", "step": 0, "log_tail": [], "fault": "none"}` | -- |
| `POST /mission/explore/pick` | `GoalPickRequest` (`extra="forbid"`): `choice` int >= 1, `candidate` str 1-32 chars, as `status.explore.ask` publishes them (3.88 A) | `{"accepted": true, "choice", "candidate"}` -- `runner.pick_goal()` stores it under the runner's and the ask's locks; the next tick sends it to nav2 through the gated navigator. Never `/world/goal` | 409 with the reason, nothing sent: no mission, a mission that does not ask, a choice that is not the open one, an id not offered, a second pick, a pick at or after the timeout; 422 a bad body |
| `GET /schedules`, `PUT /schedules` | PUT: `{enabled, schedules: [{id, job, target, days, at, enabled}]}`, at most 10 (`control/scheduler.py` `validate()`, 422 naming the fault) | 3.163.B: `{enabled, schedules, runs (the last 10 ends), next ({id, job, target, at, in_s} or null), waiting ([{due, id, reason, detail}]), allowed (true, false or null), unreadable}`; a PUT answers the same after writing the file whole | 422 |
| `GET /mission/rooms` | none | 3.160: the saved map's room cut with a person's names over it (`rooms_view()`: `frame_id`, `closed`, `rooms`, plus the cut, `cut_hash` and `rev` an edit must name, the current or last mission's model labels as suggestions, and stored rooms a re-map left unplaced). Local only | -- (`closed` says why nothing can be named: "No map yet.", "Survey first: names are kept with the saved map.", or the map's read error; never a 500) |
| `POST /mission/rooms/names` | `RoomNamesRequest`: `frame_id`, `map_version`, `cut_hash` (preferred to `map_version`), `rev`, `op`, `room`/`other` (`c<n>` a cut's room or `s<n>` a stored one), `name`, `line`, `index` | 3.160: one edit through `room_names.default_store().edit()`, the whole view back as `GET /mission/rooms`. Reaches no robot server, bridge or nav2 | 409 no saved map, another saved map ("reload"), a cut or a map version that changed since it was drawn, or a refused edit (`NamesRefused`); 422 a room that is not `c<n>`/`s<n>`; 503 the map cannot be read |
| `GET /mission/inventory` | none | `{"inventory": null}` before any mission; else the current or last mission's object inventory (3.46; shape in the [perception engineering spec](../perception/ENGINEERING.md), "Inventory"). On mission end the report is also saved by `control/inventory_store.py` on a daemon thread | -- |
| `GET /mission/reports`, `GET /mission/reports/{id}` | none | 3.162: what each kept mission saw (`brain/what_i_saw.py`, the newest 50, on the robot's disk; what copies it off: `WHAT_I_SAW_DIR` below); one line each, or one report; 404 for none. `status.mission_id` is the name of this mission's report |
| `GET /mission/reports/{id}/found.jpg`, `/thumbs/{n}.jpg`, `/debrief/{n}.jpg` | none | 3.162: the frame the identity check judged, or a thing's thumbnail; 3.359: a frame the debrief cites (`n` 0-9); `image/jpeg`, `nosniff`; nothing else in the directory is served. `GET /mission/reports/{id}` carries the saved `debrief` (null for none) |
| `DELETE /mission/reports/{id}` | none | 3.162: every file of one report; `{"deleted": false}` for none; a delete that cannot finish is a 500 |
| `GET /mission/last-seen?name=` | `name`, the thing (lower-cased, whitespace one space; blank or over 80 characters a 422) | 3.175.C: where it was last seen, from what the brain already keeps (`brain/last_seen.py` `answer()`): `name` is asked as given, then (not seen) a sentence's target by `brain/request.py` `parse(name, [])` (3.176's rules, no room names, so no world) if it is whole words of the name (a hyphen or dash joins words) of 2+ letters; the heads are read in order, the next for a name not seen (or, after the head of a mission that never carried, only doubted): a running mission that carried the chain (`carry_seq` > 0) alone, with no wait; an ended mission that carried, its own inventory alone; any other (not carrying yet, running or ended) its own inventory, then the saved chain on its `frame_id`; each until its own save settles, as the runner says it (3.175.H: `inventory_save_state()` is `saved` or `failed` for the live report's `mission_id`; read after the pending-save wait; never inferred from the store; a runner that does not say, or raises, has not settled; a running mission never has); the exact words before the target across every head; within a name a never-carried mission head's `doubtful` yields to a place `seen` in a later head, while a carried head's `doubtful` stands; then, or once settled, or with no mission, `last_seen.saved_head()` (what the next find carries: a landed save that is not its map's head, and a failed save, are in it only as that head holds them), the newest saved report's `frame_id` and `InventoryStore.latest_for` on it -- and 3.162's kept reports. `status` `seen` / `doubtful` / `not_seen` / `no_memory`; `places`, the head's rows naming it (the found rule's match) at `REPORT_BELIEF` or above in `_recall_carried`'s order (newest `seen_seq`, then belief), so `place`, the first, is where a find would go first; `doubtful`, the best carried row when every one is under `REPORT_BELIEF` (looked at since and not seen); `when`, the newest kept report on that `frame_id` with a row naming it within `MERGE_M` of the place (`mission_id`, `ended`, `thumb`, `room` -- a person's room name where 3.160 has one), null when pruned; `frame_id`, `source` (`mission` or `saved`), `carry_seq`. Reads no pose, map, robot or bridge; nothing moves; local only | 422 a bad name; 503 a save still in flight (the route waits `PENDING_WAIT_S` for local inventory saves before listing) or a store that cannot be read; a blank or long name is refused before anything is read, and kept reports are read only as far as `when` needs |
| `GET /metrics` | none | 3.366.D: the board's hardware and software metrics for the twin's Board health card, read from the file `HW_METRICS_LATEST` names (`tools/jetson/hw_metrics.py`, unit `picar-metrics`, replaces it each second; this route only reads it, at most 1 MB): `now` (metric -> value), `units`, `mission` and `day` (each `id`, `job`, `start_wall`, `rows` and per metric `lo`, `hi`, `lo_at`, `hi_at`), `robot_error`, `brain_error`, plus `configured`, `stale` (`wall` more than `METRICS_STALE_S` = 5 s old, more than 1 s ahead, or not a number) and `age_s`, which the route sets over any the file carries. Unset or "": `{configured: false, stale: true, age_s: null}`; a missing, unreadable or non-object file: `configured: true, stale: true` and `error`. JSON's NaN reads as null. Behind the shared secret. Nothing moves | 401 without the secret where one is set |
| `GET /mission/reading?have=<picture_id>` | none; `have` the picture the caller holds | 3.275: what the last decided step's frame read (`brain/reading.py`): `state` `none` (no runner), `waiting` (running, no step yet), `reading`, `ended` (the last reading kept); `age_s`, `stale` past `STALE_S` (10 s), `has_image`, `picture_id` (new for each new picture, unique across runners) and, unless `have` names it, `image_jpeg_base64`; `reading`: `frame` (`seq`, `captured_at`, `tilt_deg`, `pan_deg`), `read_by` (`cloud` if a cloud call went or landed, else `local_vlm`, else `detector`, else `cloud` for a `vision` scene with no tiers, else `none`), `perception` (status, label, P and the detector's `candidates`: label, confidence, CLIP P, pixel box; from the policy's `_perception_this_frame`, taken only when the scene carries `_perception`), `tier` (trigger, local question and answer, in flight), `says` (the scene's reasoning), `hazard_boxes` (the floor eye's boxes of THIS frame, at most 24: label, confidence, bearing, `range_m` taken from the eye's `distance_m`, from the robot's centre; `FloorEye.last_read` keeps its last frame's boxes and they are dropped unless their `captured_at` is the frame's) and `hazards` (the whole list as the last explore step left it, up to `brain.hazards.CAP` = 64: id, label, source), `did` (action, executed, detail). Filed by `MissionRunner._file_reading` beside `_note_decision`, never raising. The frame's own JPEG (shrunk to 320 px) is kept with the reading and sent in the same answer, so words and pixels never pair across frames (a step number could not name the picture: explore repeats one across its WAIT ticks). Read-only, local, built `JSONResponse` (3.87): no robot, cloud or model call, nothing moves | |
| `GET /health` | none | liveness and configuration description; the verdict rules are the operations domain's | -- |
| `POST /recording/frame`, `POST /recording/finish` | mounted from `control/recording_routes.py` | owned by the recordings domain | -- |

**`MissionStartRequest`** (`extra="forbid"`):

| Field | Type, default | Notes |
|---|---|---|
| `target_object` | str, None | required for `vision`/`tiered`, where it must be non-blank and at most 200 characters (400 otherwise); no cap for `frontier`/`explore` |
| `target_room` | str, None | `frontier` only in practice; one of the two targets is required (`ValueError` -> 400). A blank `target_object` is no target (3.176: it would match every simulator label) |
| `room_hint` | dict, None | 3.176: `{"type": t}`, `t` one of `brain/request.py` `ROOM_TYPES` (the nine vocabulary types), or `{"name": n}`, a room named on the saved map loaded now; anything else is a 400 before anything is built (`check_hint`; a name hint with no saved map, or names that cannot be read, too). A find's only: refused for a survey. Not `target_room`: it orders explore's goals by the room policy's prior and never ends a mission (policy spec, "A find's room hint") |
| `request` | str, None; at most 500 (else 422) | 3.176: the sentence the find was asked in; `status.request` and the report keep it. Changes nothing the mission does |
| `mission` | str, None | free text; defaulted from the targets |
| `max_steps` | int, None | the step backstop; omitted, derived from the time limit (3.70 E4) |
| `mission_time_limit_s` | float, None; `0 < x <= 86400` (else 422) | this mission's time limit; omitted, the config's `mission_time_limit_s` (3.70 E4) |
| `job` | str, `"find"` | 3.70: `"survey"` takes no target and `policy: "explore"` only; its time limit is the config's `survey_time_limit_s`. Checked by `MissionRunner` (400) |
| `policy` | str, `"frontier"` | a plain `str` in the model, not a `Literal`. A value outside `POLICIES` (`frontier`, `vision`, `tiered`, `explore`) passes validation and is refused by `MissionRunner` with `Unknown policy: ...`, which is a **400**, not a 422 |
| `model_id`, `prompt_variant` | str, None | request, then config, then the vision service's default; checked once against `GET {vision_url}/navigate/models` |
| `frame_vote` | str, None | 3.90 E: the tiered policy's "combine frames" for this mission, `off`, `2of3` or `3of5` (`parse_frame_vote`), over the config's `tier_frame_vote`; any value but `off` needs `policy: "tiered"` (400 otherwise, and for an unknown name) |
| `record_walk` | str, None | 3.90 E: record this mission's frame stream as a walk of this name (the twin's "Record this walk"). 400 unless the name is 1-64 letters, digits, dot, dash or underscore (first a letter or digit) and not a metrics name, `brain.allow_recording` is on, no walk of that name exists, and the robot body keeps frames (teleop) and can be read at start |
| `explore_ask` | bool, None | 3.88 A: ask mode for this mission, over the config's `explore_ask`; plain `policy: "explore"` only (a find or a survey) -- `true` for any other policy, a tiered search included, is a 400, and the config's `true` leaves those unasked. With it on, `house` is the robot server's `/health` `sim_map` (`RemoteRobot.sim_map()`, None on the car) and the choices go to `<explore_choice_dir>/<mission id>.jsonl` (`runner.choice_log`, `runner.mission_id`); `metrics_config.explore_ask` records it |
| `stop_mark` | `{run, count}`, None | 3.399.R: the robot server's count of persons' Stops that the page held at the tap; passed on to `/autonomy/resume` as `mark`, never judged here |
| `own_stops` | list of IDs, empty | 3.399.R: the page's own Stops tapped before this Start, at most 64; passed on as `stops` |
| `fault` | str, `"none"` | a plain `str`. `drills.apply()` refuses a value outside `drills.FAULTS` (`none`, `vision_error`, `vision_hang`, `tick_hang`) with `Unknown fault: ...`, which is a **400**. It does so before the drills-off check, so an unknown fault is a 400 even when drills are off |

### `MissionRunner.status()` fields

`running`, `outcome`, `end_state` (3.70: one of the four end states, or
null), `end_reason`, `end_via` and `cancel_reason` (3.373.I: how a cancel reached
the brain and the reason given with it; null unless canceled), `end_code` (3.105.B: a fault ending's name as a field,
`nav2_stuck` when explore raised `Nav2Stuck` -- the robot server refused a
goal `nav2_stuck` -- and the mission ended `failed` with `end_reason`
`nav2_stuck: <detail>`; since 3.385.E G3, `ros_unavailable` when explore raised `RosDown` -- two goal calls of one unbroken outage failed while the robot server said ROS's actuator had been silent at least 1.0 s -- with `end_reason` `ros_unavailable: ROS is down: ...`; else null), `cancelled_by` (`stop`, `dpad` or null; since 3.288.B
`dpad` is only read from an older record, and since 3.288.E not from the
dock return either), `paused`
(3.288.B: `{by, reason: "you are driving", for_s, detail}` while a person
holds the robot and the mission waits, else null), `holds` (`{count,
held_s}`: every hold so far, the open one included), `held_since_confirm`
(3.288.D: a hold opened after the arrival's identity was confirmed), `report`
(above; null until built, and for other outcomes), `budget`
(`time_limit_s`, `elapsed_s`, `paused_s` -- 3.88 A: of the elapsed time,
how much was paused on a person's pick or, 3.288.B, under a person's D-pad
hold, which the time limit leaves out --
`battery_floor_v`, `battery_v`, `home` -- 3.156 D3's last prediction, null
with no dock --,
`cloud_calls`, `cloud_call_limit`; both null except under `vision`, and
the limit null with the cap off), `error`,
`policy`, `job` (3.70: `find` or `survey`), `started_by` (3.163.B: null for
a person's start, `schedule:<id>` for a schedule's), `survey` (null for `find`;
`{mode, label_calls, label_call_limit, capped, no_source, source_error,
skipped_for_time, rooms_named, person_named, seeds}`, each
seed `[x_m, y_m, name]`), `room_labels` (3.116.B: a find's own asks, in
`survey`'s shape; `{"skipped": "flat_prior", "label_calls": 0}` for a flat
prior; with `person_rooms`, 3.160.D, once a find with no labeller read rooms
a person named; null otherwise), `room_prior` (3.190.C: null with
`find_prior_source` off; else `{source, why, rates, model_id, acts}`, the
policy spec's "A find's cloud room prior"), `planner` (3.307.B2: null with
`planner` off; else `{mode, built, why_not}` and, once built, the planner's
counts, `active`, the live `goal` and `cost_ms`: the policy spec's "The
planner in front of explore's goal choice"; a reported end's report carries
it only with the key on), `mission_id` (3.162: the name
this mission's report is kept under), `request` and `room_hint` (3.176: null without
one; else `{hint, acts, why, cells}` -- `acts` false with `why` "no explore
search", "explore_goal_policy is not 'rooms'", "no room labels on a find" or
"no named rooms read on the saved map",
`cells` the labelled cells in the hinted room on the map the last choice was
typed on, null before one, 0 while none carries it; the report holds both
only when given), `mission`, `target_object`,
`target_room`, `step`, `max_steps`, `found`, `room_reached`, `complete`,
`last_action`, `turns` (`count`, `reversals`, `last_turn_deg`, `share`,
`spinning`), `last_reasoning`, `rooms_visited`, `rooms_searched`,
`vision_failures`, `camera_failures` (3.153), `link_failures` (3.208), `dock`, `return` and `charge` (3.156), `saved_map` (3.70 M1), `tier`, `perception`, `arrival`, `arrival_verdicts`,
`late_confirmation`, `last_frame_seq`, `ticks`, `seconds_since_last_tick`, `tick_rate_hz`,
`sighting`, `stuck_episodes` and `cooling_down_s` (3.31: the stuck rule's
episodes so far, and the seconds left of a cooldown or null), `route_hold`
(3.353.F: null until the first hold; then `holding`, `held_s` and
`route_age_s` of the open hold or null, `holds`, `total_held_s`), `tier_search`
(3.80.G: `cloud` or `explore` under `tiered`, else null), `inventory` (3.46:
the inventory's counts -- `frames`, `observations`, `unplaced`, `no_pose`,
`landmarks`, `reported`, `carried` -- or null with none; the list is `GET
/mission/inventory`), `explore` (null unless explore searches: `goals_sent`,
3.136.G's `sent` -- the last `SENT_IDS_KEPT` (64) accepted sends as
`[n, goal_id, kind]`, `n` the send's number, `goal_id` the bridge's id for
the goal it gave nav2 or null from an older bridge --, 3.136.B amendment 6's
`cancels` -- the last `CANCELS_KEPT` (64) cancels `_GatedNavigator` sent
(`cancel_goal()`, `cancel_own()`) as `[n, goal_id, wall time, taken]`, the
time taken just before it went out (no read goes before a cancel), `taken`
the bridge's `cancelled`, the entry kept only if the call returned
(`goal_end_done`: the gate closed -- `end()` ran and no goal or cancel is on
its way, so every cancel is recorded), `goal_id` that of the mission's last accepted goal
(null if its answer was lost); since 3.452 a mission's end that released
its lease is an entry too, `taken` true --, `goals_failed`, `last_event`, `camera_seen_m2`, `choice_ms`, and 3.88 A's
`asks`, `ask` -- the open choice, `{choice, candidates, default, picked,
waited_s, timeout_s, remaining_s}`, or null -- `choices`, the count
recorded, and, only with zones in force or left out, 3.161's `nogo`:
`{frame_id, zones, refused, leaves, dock_refused}`), `log_tail` (last
`LOG_TAIL_LINES` = 20). `GET /mission/status` adds `fault`, `cloud`
(3.56, above) and `recording` (3.90 E: this mission's stream recorder's
counts, null without `record_walk`; recordings spec). `tier`/`perception`
are null under any policy without a perception tier. `late_confirmation`
(3.53) is null except after an `arrived_unconfirmed` ending: `{state,
probes, paid_calls, reason, at, confirmed?}`, `state` one of `waiting`,
`confirmed`, `refused`, `failed`, `not_asked`, `expired`, `dropped`.
`AGENT-HARNESS.md` section 8 describes each. A decided arrival identity
(`arrival.identity`, confirmed or refused, not undecided) carries
`verdict_s` (3.80.E): seconds from the arrival's first identity question to
the verdict, across undecided frames, the clock restarting after
`ARRIVAL_GONE_FRAMES` (3) frames off the arrival rule (`brain/agent.py`).
`debrief` (3.359): the end-of-mission debrief, null until built (the
section above). `speech` (3.252.J): what the start and end lines got,
`runner.speech` (the section "Spoken lines"). `arrival_verdicts` lists the mission's decided identities, newest last, at
most `ARRIVAL_VERDICTS_KEPT` (50): `{n, tier, confirmed, verdict_s,
local_score, cloud_called}`, `n` counting from 1 past the cap.

**Outcome strings:** `idle`, `running`; the end states `found`,
`exhausted`, `out_of_budget`, `cancelled` (`END_STATES`); beside them
`room_reached`, `blocked`, `arrived_unconfirmed`, `failed`. 3.70 E1 retired
`searched`, `max_steps`, `stopped` and `preempted`: never written, and read
through `read_outcome(outcome, cancelled_by=None) -> (outcome,
cancelled_by)` (`stopped` -> `cancelled`/`stop`, `preempted` ->
`cancelled`/`dpad`). The twin and `brain_view.py` hold the same map.

### In-process

- `MissionRunner(robot, target_object=None, target_room=None, mission=None, max_steps=None, min_distance_cm=20.0, policy="frontier", vision_fn=None, vision_timeout_s=20.0, max_vision_failures=3, max_camera_failures=3, link_dead_s=3.0, link_max_failed_ticks=20, world=None, stuck_after=5, boxed_in_s=None, ..., inventory=True, detections_fn=None, watch_list=None, inventory_edge_gate=False, inventory_sight="off", mission_time_limit_s=None, battery_floor_v=None)` (3.70: with no time limit -- the in-process harnesses -- the backstop is 120 and no clock limit applies; the brain server always passes the config's) (3.46: the object inventory, recorded and reported only; `runner.inventory_sink` is set by the brain server like the metrics fields) (3.175.H: `inventory_save_state()` is `{state, mission_id, error}`: `none` until the end hands the report to the sink, `pending` set just before the sink is called, then `saved` or `failed` when `inventory_saved(mission_id, ok, error)` is called -- once, for that mission's pending save -- or `failed` when the sink raises; its own lock, never the tick lock. The brain server's sink passes `on_local=functools.partial(runner.inventory_saved, mission_id)` to `InventoryStore.save_async`, which calls it once when the local file settles, before the pending count drops; a callback that raises is logged, never the save's failure; S3 is not part of it. A sink that never reports, as the in-process harnesses' plain `store.save`, leaves `pending`) (3.178: `watch_list` None is the default five, `()` off; `inventory_report()` then carries `watch`, `brain.watch_list.watch_block()` over the report with the target excluded; no policy reads it);
  `start()`, `tick() -> bool`, `stop(reason)`, `abort(reason)`,
  `is_running()`, `status()`. `start()` on a used runner raises.
- `vision_fn(frame: dict) -> dict` -- the scene schema (policy domain).
  Optional attributes the runner uses if present: `set_searched_rooms(list)`,
  `close()`, and `confirm_arrival(frame)` (handoff 1a; called through
  `_guarded_confirm()` only when the agent judges an arrival).
- `_HaltGate.MOVEMENT`: `drive_forward`, `reverse`, `turn_left`,
  `turn_right`, `look_left`, `look_right`, `look_center`,
  `set_wheel_velocity`; plus `verb_plan()` (guarded) and `verb_done()` /
  `stop_count` (forwarded) since 3.32. Raises `MissionHalted`.
  `lidar_self_box_cm()` (3.229, 3.228 F1) passes the body's 3.218 self box
  through, None when the body has none: the agent's `SafetyController` (and
  `ReturnTrip`, built on `agent.safety`) reads it off the gate with
  `_body_self_box()`, so it judges the scan as the robot server does.
  Without it the brain read the Rover's mast as an obstacle at 0.0 cm and
  refused every escape and back-off. `vets_moves_on_server()` (3.228.B)
  passes the body's answer through (False when it has none): `RemoteRobot`
  says True, so the agent's controller hands an `astern_occluded` REVERSE to
  the robot server (`robot/safety.py`'s `defer_astern_occluded`).
- `_GatedNavigator` (3.76 C1-C4), what `explore` gets in place of the
  navigator: `set_goal` answers `{"accepted": false, "reason":
  "mission_ended"}` once the mission has ended, cancels a goal accepted
  while it ended, and raises `Preempted` when a goal is refused because a
  person (`DRIVER_MANUAL`) holds the robot; `cancel_goal` does nothing once
  ended (`{"cancelled": false, "reason": "mission_ended"}`, spelled as
  3.327/3.328's replies are since 3.302.B). `_finish` starts `end()` on a thread (`mission-goal-end`) before
  its stop. It releases the goal's lease first (3.452, `_end_own()`,
  `RemoteNavigator.stop_heartbeat()`: `RELEASE_TRIES` (3) tries of 0.2 s),
  which ends the goal in the robot server. Unless the answer says
  `retired: true` (an older robot server, one that took no goal of this
  mission or restarted since, or no answer), it cancels the
  mission's OWN goal, if nav2 still holds one within `OWN_GOAL_TOLERANCE_M`
  (0.05 m) of it -- the robot server spares a goal on the brain's stop. A
  goal answered after the end goes the same way. Then it closes the client
  once no goal is on its way. Whichever finishes last (`end()` or a goal still on its way) first
  clears, when the navigator has `clear_keepout` (`RemoteNavigator`:
  `DELETE /world/keepout`), the keepout marks the mission's wedges left
  (3.76 K5.3, the user 2026-10-21; a failure is logged, never raised).
  3.156.E: a return-only gate (`clears_keepout=False`) skips that clear
  unless it sent a goal itself (`sent_goal`),
  and its `goals_allowed` refuses goals outside the return phase
  (`not_returning`).
- The intervention line (3.99, `brain/intervention_log.py`): `_finish`
  builds one record per started mission under its lock
  (`_intervention_line()`: mission id, house, policy, job, target, start and
  end in UTC epoch seconds, `autonomous_s` = elapsed minus 3.88's pauses
  (and 3.288.B's holds), outcome, `end_via`, `person_picks`,
  `person_holds` and `held_s` (3.288.B: the D-pad holds that paused the
  mission, and their time), `held_since_confirm` (3.288.D), and `intervention` -- null unless the
  end is `cancelled`, and neither `loop_cancelled` nor the robot server's own
  stop as it goes down (3.434.F), then `kind` (=
  `cancelled_by`), `via`, `by`, `detail`, `at_s`, `step`, `last_action`,
  `explore_event`). The start and end are wall-clock; `autonomous_s` and
  `at_s` are the runner's clock, which in-process sweeps inject. After the
  robot's stop a thread (`mission-intervention`, `runner._intervention_writer`;
  the brain's shutdown waits for it, 3.434.B) adds
  `pose_after_stop` -- the world's pose, read on a daemon thread of its own
  and waited for at most `POSE_READ_S` (2 s), or null with `pose_note`
  `unusable[: reason]`, `read failed: ...` or `read timed out after 2 s` --
  appends the line to `runner.intervention_log` (an `InterventionLog`,
  3.88's durable `ChoiceLog` append; None writes nothing), keeps it as
  `runner.intervention`, and sets `runner.intervention_done` whatever
  happened. A mission never started, or a second end, writes nothing. Lines
  are in the order written (`ended_at` orders missions). The brain server
  builds ONE log in `create_app` (`<intervention_dir>/interventions.jsonl`)
  and hands it to every mission, so one lock covers every writer; it reads
  `house` (`RemoteRobot.sim_map()`, a `/health` GET) at every start, not
  only for ask mode. `python -m control.intervention_report [dir]` (default:
  `load_brain_config()`'s `intervention_dir`) prints the per-hour report
  (`brain/intervention_log.py`'s `summarise()`, `report()`).
- `discard()` does the same for a runner built and never started, and also closes its policy (perception models, the local VLM client); a start refused after the tiered policy was built, or whose vision drill replaced it, closes that policy too (3.80 rebase review, 2026-10-17).

## Parameters and configuration

The `brain:` block of `config/robot.yaml`, read by
`control/brain_config.py`. "Shipped" is the yaml value; "code" is
`DEFAULTS` (what a config without the key gets). Since 3.273 (Y3, D-6) the
yaml block is full and equal to `DEFAULTS` except where
`tests/test_config_parity.py` lists a difference by name with its reason
(today only `tick_interval_s`); numbers compare by value, so 1200 and 1200.0
are equal.

| Key | Shipped | Code | Unit | Read by | Why |
|---|---|---|---|---|---|
| `robot_url` | `http://127.0.0.1:8000` | same | URL | `default_robot_factory` | the one-line brain relocation |
| `world_url` | `""` | `""` | URL | `default_world_factory` | empty = the URL of the robot actually built; diverges if the world moves behind SLAM |
| `vision_url` | `""` | `""` | URL | start validation, `vision_fn_for` | required for `vision`/`tiered` |
| `navigate_model_id`, `navigate_prompt_variant` | `""` | `""` | -- | start | headless default; never guessed |
| `mission_time_limit_s` | 1200 | 1200.0 | s | runner | 3.70 E4: set by the user 2026-10-12 (900 s of explore never finished `home_first_floor`); re-measured on the Rover. Ends `out_of_budget`; the step backstop is derived from it. 0 = no limit. A start request may override it |
| `battery_floor_v` | 10.5 | 10.5 | V | runner | 3.70 E4: set by the user 2026-10-12 (3.5 V a cell, 3S) until a discharge curve is measured on the Rover. Under the fake board's 12.00 V. 0 = off |
| `survey_time_limit_s` | 1800 | 1800.0 | s | brain_server | 3.70 S1: a survey's time limit, proposed as twice 3.45's 900 s. 0 = no limit |
| `room_label_mode` | `spacing` | `spacing` | -- | runner | 3.70 S2: when a survey asks for a room's name -- every 2 m walked and through every doorway (`spacing`), or once per room of the map's shape (`rooms`) |
| `room_label_source` | `frame` | `frame` | -- | brain_server | 3.70 S2: who names a survey's rooms -- the frame's own `room` (the simulator's, free; on the car nothing is asked) or `cloud` (`/room`, one paid call an ask). Off by default until the user approves the cost |
| `find_room_labels` | `"off"` | `"off"` | -- | brain_server (`control/brain_config.py`, env `FIND_ROOM_LABELS`, which overrides the yaml) | 3.116.B: who names a find mission's rooms, for `explore_goal_policy: rooms` only: `off`, `frame` (the simulator's own `room`, free) or `cloud` (`/room`, one paid call an ask, at most `find_room_label_max_calls` 20 a mission). Refused at load unless one of the three, and unless `explore_goal_policy` is `rooms` when it is not `off`. Built only for a find whose explore search chooses goals and whose target's shipped prior is not flat (3.116 amendment 7). How a find uses the asks: the policy spec's room-labelled find |
| `find_prior_source` | `"off"` | `"off"` | -- | brain_server (`_room_prior_at_start()`; `control/brain_config.py`, env `FIND_PRIOR_SOURCE`, which overrides the yaml) | 3.190.C: a find's room prior from the cloud, once at its start, for a target the shipped prior lacks: `off` or `cloud` (`/room-prior`, one paid call, cached on disk). Refused at load unless one of the two. The start waits at most `find_prior_timeout_s` (4.0 s); a late reply is cached and never applied mid-mission. The routine is the policy spec's ("A find's cloud room prior") |
| `find_room_label_max_calls` | 20 | 20 | calls | brain_server (the runner's `room_label_max_calls` for a find that asks) | 3.116.B: asks per find mission (3.116.A: a median of 5, p90 13 on 583 houses). 0 = no cap; a negative or fractional value is refused at load. A find's metrics row records it, null when the mission asks nothing |
| `find_prior_timeout_s` | 4.0 | 4.0 | s | brain_server (`_room_prior_at_start()`) | 3.190.C: the longest a start waits for `/room-prior`. Refused at load unless a number in (0, 30]. The routine is the policy spec's ("A find's cloud room prior") |
| `planner` | `"off"` | `"off"` | -- | brain_server -> `MissionRunner(planner=)` (`control/brain_config.py`, env `PLANNER`, which overrides the yaml) | 3.307.B2: the deliberation tier in front of explore's goal choice (`brain/planner.py`): `off` or `mock` (a rule, no model call); a cloud model is 3.307.C. Refused at load unless one of the two; built for an explore search only, never under ask mode. The routine is the policy spec's ("The planner in front of explore's goal choice") |
| `explore_goal_policy` | `rooms` | `rooms` | -- | brain_server (`MissionRunner(explore_goal_policy=...)`, the room-prior gate), `load_brain_config` | 3.65 phase 2, 3.96; `rooms` the default since 3.125: how explore picks its next goal -- `rule`, `learned`, `network` or `rooms`; env `EXPLORE_GOAL_POLICY`. Refused at load unless one of the four. The chooser is the [policy spec](../policy/ENGINEERING.md)'s ("Explore's learned goal choice"); here it gates `find_room_labels`, a room hint and the room prior, which act under `rooms` only. The runner's own default is `rule` |
| `explore_sight` | `auto` | `auto` | -- | brain_server (`_explore_sight_fn()`) | 3.227: a plain explore find's sightings -- `auto` (the frame's detections on a simulated camera, on-board perception on any other) or `perception` (everywhere); env `EXPLORE_SIGHT`. Refused at load unless one of the two. The policy spec's `explore_sight` row |
| `explore_hazards` | `off` | `off` | -- | brain_server -> MissionRunner (`explore_hazards=`) | 3.239: floor hazards steer explore and nav2 (`brain/hazards.py`, 3.237's escape gate): `off` builds nothing; `depth` (the floor band), `camera` (on a real camera the brain server builds a `FloorEye`, refusing the start with a 400 when the camera cannot be read or perception is not installed; the simulator's frames carry their own detections), `both`. Env `EXPLORE_HAZARDS` (lower-cased); a YAML bare `off` (false) reads as `off`. MissionRunner owns the eye, closes it at the end or on a discard, and closes one a depth-only mission was handed |
| `hazard_camera_height_m`, `hazard_camera_ahead_m`, `hazard_camera_mount_pitch_deg`, `hazard_camera_hfov_deg`, `hazard_camera_max_range_m`, `hazard_camera_confidence` | 0.210, 0.039, 15.0, 66.0, 1.8, 0.3 | same | -- | brain_server (`make_floor_eye()`) | 3.239: the pan-tilt camera's geometry for the floor-contact range and YOLOE's gate; [PLACEHOLDER]s from the xacro until 3.231.A's tape; each refused at load outside its range |
| `explore_drops` | `on` | `on` | -- | brain_server -> MissionRunner (`explore_drops=`; the constructor's own default is `off`, so an in-process harness reads no extra grid) | 3.249: the depth camera's drop evidence (a `drop` block with `mode: evidence`) as hazards, source `drop`, each confirmed from a second spot (`brain/hazards.py` `DropConfirm`), living `DROP_TTL_S` (3,600 s); `on` gives the agent a `DropConfirm` and the hazard list is made at the first confirmed drop. Inert unless the block is published (`ROBOT_DEPTH_DROP=evidence`, `SIM_DROP=evidence`). Env `EXPLORE_DROPS` (lower-cased); YAML bare `on`/`off` read as such |
| `explore_floor_range` | `off` | `off` | -- | brain_server -> MissionRunner (`explore_floor_range=`, `floor_camera=` from `floor_eye.floor_camera_of(config)`; the constructor's default is `off`, and with no `floor_camera` it uses the `hazard_camera_*` defaults and logs so) | 3.365: a target under the lidar's plane ranged by the camera's floor contact, its sightings pinned to one estimate, its arrival judged on that range ("Floor targets", [policy engineering](../policy/ENGINEERING.md)). `on` sets the agent's and its `ArrivalCheck`'s `floor_camera`. Env `EXPLORE_FLOOR_RANGE` (lower-cased); YAML bare `on`/`off` read as such |
| `arrival_low_target` | `off` | `off` | -- | brain_server -> MissionRunner (`arrival_low_target=`; `floor_camera=` is built only when this, `explore_floor_range` or `inventory_sight` is on) | 3.374.B: arrival on a target at or under the lidar's height. `on` sets the `ArrivalCheck`'s `floor_camera` (when `explore_floor_range` has not), its `low_target` (B2 bottom-edge arrival, B3 lidar and camera agreeing, B5's `arrival_frame` line tagged with the mission) and the agent's `low_target` (B4: close-in holds on a frame that counts toward the streak, and steps 8 cm inside 0.6 m). Explore's pinning stays `explore_floor_range`'s ([policy engineering](../policy/ENGINEERING.md), "Arrival on a low target"). Env `ARRIVAL_LOW_TARGET` (lower-cased); YAML bare `on`/`off` read as such |
| `explore_felt` | `on` | `on` | -- | brain_server -> MissionRunner (`explore_felt=`; the constructor's own default is `off`, so an in-process harness is as it was) | 3.263: stuck with the wheels turning -- the odometry claims travel the SLAM pose does not show -- marks a felt obstacle (a hazard, source `felt`) ahead of the bumper that explore and nav2 plan round, ends the goal and backs out; the goal is not sent straight across a fresh mark again. `on` gives the agent a `brain/felt.py` `SlipWatch` and adds `explore.felt` (`events`, `marks`, `resends_refused`) to the status; the hazard list is made at the first mark. Env `EXPLORE_FELT` (lower-cased); YAML bare `on`/`off` read as such |
| `explore_held_keep` | `off` | `off` | -- | brain_server -> MissionRunner (`explore_held_keep=`; the constructor's own default is `off`) | 3.230.D: a held mark keeps the chassis' turning reach and is saved with the map as a robot-made zone ("A held mark's reach, kept with the map", [policy engineering](../policy/ENGINEERING.md)). Acts only with `explore_held` on: the runner sets the agent's `held_keep`, and at the start `_held_sink()` becomes the agent's `held_sink`: `NoGoStore.keep_held()` (`control/nogo_store.py`: per map, at most 30 zones, the oldest robot-made one dropped first, never a person's) with explore's own reach, the known dock (`_known_dock()`, the start's pose) and the body's clearance (`_body_clear_m()`). A dock known with a body that cannot be read saves nothing; a failed save is logged (event `held_not_saved`) and the mission goes on. The store only is written: this mission, the robot server and the bridge get the zones on the next send of the set. Env `EXPLORE_HELD_KEEP` (lower-cased); YAML bare `off`/`on` read as such; refused at load unless one of the two. Off until 3.230's D7 and E1 |
| `stairs_watch` | `off` | `off` | -- | brain_server -> MissionRunner (`stairs_watch=`, `stairs_settings=`, `stairs_vlm_fn=`) | 3.244: stairs seen by the local tier slow and mark (`brain/stairs.py`). `on` builds the floor eye on a real camera (the same 400s as `explore_hazards: camera`) with the stairs prompts, the hazard list and a `StairsWatch`; explore only. Env `STAIRS_WATCH` (lower-cased); YAML bare `off`/`on` read as such. MissionRunner closes the watch (its VLM worker and client) at the end or a discard, and closes a confirmer an `off` mission was handed |
| `stairs_confidence`, `stairs_slow_cap_m_s`, `stairs_slow_s`, `stairs_hold_s`, `stairs_provisional_ttl_s`, `stairs_confirmed_ttl_s`, `stairs_confirm_s`, `stairs_verb_speed`, `stairs_vlm_confirm` | 0.15, 0.10, 10.0, 2.0, 60.0, 3600.0, 15.0, 20, false | same | -- | brain_server (`eye_gates()`, `settings_from_config()`) | 3.244: the stairs prompts' YOLOE gate; the asked cap and its window; the hold when no cap is served; a strip's provisional and confirmed lives (confirmed >= provisional) and the second look's window; explore's own straight verbs' speed while slowed; `stairs_vlm_confirm` builds a local-VLM confirmer (only with `tier_local_vlm_url` set, and only for plain explore, since a tiered search's own local questions would meet a busy service and go to the cloud; never the cloud itself). The status's `explore.stairs` carries the watch's counts when it is on. Each refused at load outside its range |
| `sim_arrival_confirm` | `geometry` | `geometry` | -- | brain_server (`_tiered_vision_fn()`) | 3.98: how a tiered mission on the simulator's frames confirms its arrival -- `geometry` (the sim's ground truth, no paid call) or `cloud` (one real call); env `SIM_ARRIVAL_CONFIRM`. Refused at load unless one of the two. Real frames always ask. The policy spec's `sim_arrival_confirm` row |
| `room_label_timeout_s` | 15 | 15.0 | s | brain_server | 3.70 S2: the `/room` call's HTTP timeout, held to half of `tick_timeout_s` at use (not refused at load, 3.56's reason) |
| `room_label_max_calls` | 60 | 60 | calls | runner | 3.70 S2: asks per survey; `spacing`'s 9 sim surveys' median (29) x 2, rounded up to the most any of 100 ProcTHOR surveys asked (60). Each is a paid call on the car. Reaching it leaves the rest unlabelled. 0 = no cap. Published on the brain's `/health` (null for 0) so the phone states it before a survey (3.70 S5) |
| `vision_max_calls` | 120 | 120 | paid calls | runner | 3.70: the user's call 2026-10-12, what the 120-step cap allowed before 3.70; `vision` only. Ends `out_of_budget`. 0 = no cap; a negative or fractional value is refused at load |
| `stuck_after` | 5 | 5 | refused FORWARDs | runner | an unlucky policy gets 1-2 refusals then turns; the first watched R1 run spent 19 on one jamb |
| `boxed_in_s` | 0 | 0.0 | s | runner | 3.432: off by default (M52). Above 0: nothing gained (under 5 cm) for this long, 10 moves refused in it: `blocked`, `frontier` only. It was measured at 120 |
| `min_distance_cm` | 5.0 | 5.0 | cm | agent's brain-side pre-check | 5 since 2026-12-10 (3.370; was 20); matches `safety.min_distance_cm` (the same number since S5); 30 is one sim cell and vetoed ~half of legal moves with sensor noise on |
| `request_timeout_s` | 10.0 | 10.0 | s | robot and world clients, allow-list check | |
| `vision_timeout_s` | 20.0 | 20.0 | s | B3.2 per-call timeout | `load_brain_config()` refuses one that is not a finite number > 0, as it does `tick_timeout_s`, `request_timeout_s` and the two drill deadlines (3.76 N1: 0 timed out every call, or aborted every mission on its first tick); `arrival_confirm_timeout_s` must be finite too |
| `arrival_confirm_timeout_s` | 8.0 | 8.0 | s | brain_server (the confirmation client's HTTP timeout), runner (`confirm_timeout_s()`) | 3.56: the arrival confirmation's own deadline, used as min(this, `vision_timeout_s`): one longer than B3.2's is clamped at use, never refused (a deployment that lowers only `vision_timeout_s` must still load). Refused at load unless finite and > 0 |
| `cloud_probe_s` | 15.0 | 15.0 | s | `create_app` (`CloudWatch`) | 3.56: how often the vision service's free `/health` is probed while a `vision`/`tiered` mission runs, for `status.cloud`; the probe's timeout is min(3, this). 0 = no watch (`cloud: null`); a negative value is refused at load |
| `max_vision_failures` | 3 | 3 | calls | B3.2 budget | B3 plan's suggestion; three abandoned threads at most |
| `return_to_dock` | true | True (`MissionRunner`'s own: False) | -- | 3.156 D2: drive home after the end | the runner's own default is off so the in-process harnesses keep today's end; the brain config turns it on |
| `schedules_on_robot` | False | false | -- | 3.163.B: a robot server whose mode is not `sim` runs schedules only when true (`not_allowed_here`) | stays false until 3.158.D is met, on the user's word |
| `schedule_dir` | recordings/schedules | recordings/schedules | -- | 3.163.B: `schedules.json` and `runs.jsonl`, git-ignored. The brain never uploads them; the board's backup of `recordings/` copies them to the owner's private bucket (3.380) | `SCHEDULE_DIR` |
| `schedule_find_policy`, `schedule_survey_policy` | tiered, explore | tiered, explore | -- | 3.163.B: the policy a scheduled find or survey runs | a name at load; a registered policy at brain start; a survey's must take surveys, else its save 422s and its due time skips `start_refused` (3.322) |
| `return_wait_s` | 30.0 | 30.0 | s | 3.156 D2: a return goal nav2 never takes is `skipped` | refused at load unless a finite number > 0 |
| `watch_list` | keys, wallet, phone, glasses, remote | same | names | 3.178: the inventory report's `watch` block (`MissionRunner(watch_list=...)`) | at most 8, refused at load otherwise (`_watch_list()` restates `brain.watch_list.normalise`'s rules: the walks Lambda ships no `brain/`); `[]` off; not passed to the car's perception until 3.178 B4-B6 |
| `inventory_edge_gate` | False | false | -- | 3.204.B: the inventory leaves a detection whose range gate straddles a depth edge unplaced (`MissionRunner(inventory_edge_gate=...)`, `brain.inventory.EDGE_GAP_M`) | refused at load unless true or false; OFF: dev's ranging rule is the user's (2026-11-17), and only the user's word turns it on |
| `inventory_sight` | `off` | `off` | -- | 3.460.C: `on`, what the on-board detector sees on a find goes into the object inventory (`MissionRunner(inventory_sight=...)`; the `floor_camera` it is given is the inventory's too, and never turns explore's or arrival's floor range on) | refused at load unless `off` or `on`; env `INVENTORY_SIGHT` (lower-cased); a YAML bare `off`/`on` reads as such. OFF until 3.460.E passes on the Rover |
| `recharge_resume` | False | false | -- | 3.156 D7a: a battery end charges at the dock and resumes | off until the Rover; `RECHARGE_RESUME=1` |
| `resume_v` | 11.8 | 11.8 | V | 3.156 D7d: leave the charger | a placeholder until 3.137.E |
| `mission_wall_limit_s` | 14400 | 14400 | s | 3.156 D7d: the total a charged mission may last | the time limit is paused while charging; this is not |
| `charge_stall_s` | 300 | 300 | s | 3.156 D7d: no 0.05 V rise in this long is `no_charge` | |
| `max_camera_failures` | 3 | -- (constructor only) | ticks | 3.153: consecutive failed frame reads | one 503 in a VE kill's OOM squeeze ended a mission (3.152.B); a camera gone for three ticks still ends it |
| `link_dead_s` | 3.0 | -- (constructor only) | s (runner clock) | 3.208: no robot request answered this long, with 3 failed ticks in a row, ends `failed` | three times the 1 s watchdog (the motors are already stopped); far above a flaky link's gaps; under the 10 s request timeout |
| `link_max_failed_ticks` | 20 | -- (constructor only) | ticks | 3.208: consecutive link-failed ticks that end it whatever answered | a link answering reads but losing every POST never falls silent; 0.46^20 at K7's model |
| `reconfirm_probe_s` | 15.0 | 15.0 | s | `start_reconfirm` | 3.53: one free `/health` probe this often after an `arrived_unconfirmed` ending |
| `reconfirm_window_s` | 600.0 | 600.0 | s | `start_reconfirm` | 3.53: give up (`expired`) after this; 0 turns the late check off. Worst case 41 probes and 2 paid calls per arrival |
| `tick_timeout_s` | 30.0 | 30.0 | s | B3.3 dead-man | must stay above `teleop.stall_timeout_s` (15 s) so the specific teleop error fires first. **Not** above two `vision_timeout_s` (40 s): under a SYNCHRONOUS tier a tick that judges an arrival holds the vision call and the confirmation, each up to 20 s, so a slow pair is ended by B3.3 as "loop hung" rather than counted by B3.2. The shipped asynchronous tier has only the confirmation in the tick (review 3, fix 18; left as is, recorded) |
| `tick_interval_s` | 0.25 | 0.0 | s | `mission_loop` | pacing so a sim mission is watchable; 0 in code so tests stay fast; can be 0 on hardware |
| `allow_drills` | true | true | -- | `drills.apply` | off for any brain reachable beyond the LAN |
| `drill_vision_timeout_s` | 2.0 | 2.0 | s | vision drills | a demo in seconds, same guard |
| `drill_tick_timeout_s` | 3.0 | 3.0 | s | `tick_hang` drill | the hang lasts 3x this (`drills.OVERSHOOT`) |
| `metrics_url`, `metrics_secret` | `""` | `""` | -- | `_ship_metrics` | empty disables shipping |
| `allow_recording` | true | true | -- | brain_server (`record_walk` at start; the mounted recording routes, per request; `/health` `recording_allowed`, `records_streams`) | whether this brain stores recorded walks. Owned by the [recordings spec](../recordings/ENGINEERING.md), "Parameters and configuration" (env `ALLOW_RECORDING` there) |
| `recording_dir`, `recording_backend`, `recording_bucket`, `recording_prefix` | `recordings`, `local`, `""`, `recordings` | `recordings`, `local`, `""`, `recordings` | -- | `control/walk_store.py` `walk_store_from_config()` (built in `create_app`) | where recorded walks are kept. Owned by the [recordings spec](../recordings/ENGINEERING.md), "Parameters and configuration" (env overrides there) |
| `recording_proxy_url`, `recording_proxy_secret`, `recording_proxy_timeout_s` | `""`, `""`, 10.0 | `""`, `""`, 10.0 | URL, --, s | brain_server (`_proxy_recording`) | a brain that stores no walks forwards `/recording/*` to a peer that does. Owned by the [recordings spec](../recordings/ENGINEERING.md), "Parameters and configuration" (env overrides there) |
| `replay_timeout_s` | 60.0 | 60.0 | s | `control/admin_server.py` (a replay's `/navigate` call); no mission reads it | not the mission's `vision_timeout_s`. Owned by the [recordings spec](../recordings/ENGINEERING.md), "Parameters and configuration" |
| `explore_ask` | false | false | -- | brain_server | 3.88 A: explore pauses at each goal choice for a person's pick; env `EXPLORE_ASK` (0/1/true/false). A start's `explore_ask` overrides it |
| `explore_ask_timeout_s` | 60.0 | 60.0 | s | runner (`GoalAsk`) | 3.88 criterion 1: no pick in this long takes the rule's (`rule_timeout`). Must be > 0 |
| `explore_choice_dir` | `recordings/explore-choices` | same | path | brain_server | 3.88 A: one `<mission id>.jsonl` a mission asked in; env `EXPLORE_CHOICE_DIR`. `recordings/` is git-ignored |
| `intervention_dir` | `recordings/interventions` | same | path | brain_server | 3.99: `interventions.jsonl`, one line per mission end; env `INTERVENTION_DIR`. The brain never uploads it; the board's backup of `recordings/` copies it to the owner's private bucket (3.380). The suite points it at a temporary directory (`tests/conftest.py`) |
| `inventory_dir` | `recordings/inventory` | same | path | `control/inventory_store.py`, `control/brain_server.py` | 3.46: the local file every mission's object inventory is written to when it ends (labels and map positions, no images); env `INVENTORY_DIR` overrides the yaml (`control/brain_config.py`; empty is unset). Also `s3://<inventory_bucket>/<inventory_prefix>/<robot>/` when `inventory_bucket` / `INVENTORY_BUCKET` is set; the perception spec describes the store. The what-I-saw directory defaults beside it (next row) |
| `inventory_bucket`, `inventory_prefix` | `""`, `inventory` | `""`, `inventory` | name, key prefix | `control/inventory_store.py` `inventory_store_from_config()` | 3.46: with a bucket set every mission's inventory is also uploaded under `s3://<inventory_bucket>/<inventory_prefix>/<robot>/`; empty uploads nothing. Env `INVENTORY_BUCKET` wins when set at all: set but empty means no bucket (3.55), even over a bucket in the yaml. No env for the prefix. The [perception spec](../perception/ENGINEERING.md) ("Inventory") describes the store |
| `WHAT_I_SAW_DIR` (env; no yaml key) | `<inventory_dir's parent>/what-i-saw` (`recordings/what-i-saw`) | same | path | `control/brain_server.py` `_saw_store()` (made at first use, so an app that runs no mission starts no writer thread): the only reader (3.209.B) | 3.162: where each mission's what-it-saw report (`<dir>/<mission_id>/`) is kept: the newest 50, `STORE_MAX_BYTES` 50 MB. The brain uploads none of it. Two paths copy it to the owner's private bucket: the board's backup of `recordings/` (`tools/jetson/backup.py`, 3.380), and the desktop's collector, for a recorded mission's report (`tools/rover/mission_collect.py`, 3.373.C). The brain server's default follows `inventory_dir` (so `INVENTORY_DIR` moves both); `brain/what_i_saw.py` has no default of its own since 3.209.B: `ReportStore(directory)` needs its directory. `tests/test_what_i_saw.py` |

The `tier_*` and `perception_*` keys are passed straight through to the
policy and perception pipeline; see [policy](../policy/ENGINEERING.md) and
[perception](../perception/ENGINEERING.md). Recording keys belong to the
recordings domain.

**Environment variables.** `load_brain_config` lets these override the
yaml, after the merge over `DEFAULTS` and before the checks, so a bad value
is refused at load like a bad key:

| Variable | Key | How it is read |
|---|---|---|
| `ROBOT_URL`, `VISION_URL` | `robot_url`, `vision_url` | when non-empty |
| `NAVIGATE_MODEL_ID`, `NAVIGATE_PROMPT_VARIANT` | `navigate_model_id`, `navigate_prompt_variant` | when non-empty |
| `LOCAL_VLM_URL` | `tier_local_vlm_url` | when set at all, stripped: set but empty turns the local tier off |
| `TIER_SEARCH`, `SIM_ARRIVAL_CONFIRM` | `tier_search`, `sim_arrival_confirm` | when non-blank, stripped |
| `TIER_LOCAL_DIRECTION`, `TIER_STEER_ON_CANDIDATE` | the keys of those names | `true`/`false`/`1`/`0`; anything else is a `ValueError` |
| `TIER_COLD_SEARCH_AFTER`, `TIER_LOCAL_COLD_SEARCH_AFTER` | the keys of those names | a whole number >= 1; anything else is a `ValueError` |
| `RECHARGE_RESUME` | `recharge_resume` | when non-blank: `1` is on, anything else off |
| `EXPLORE_GOAL_POLICY`, `FIND_ROOM_LABELS`, `FIND_PRIOR_SOURCE` | the keys of those names | when non-empty |
| `EXPLORE_ASK` | `explore_ask` | `0`/`1`/`true`/`false`; anything else is a `ValueError` |
| `EXPLORE_CHOICE_DIR`, `INTERVENTION_DIR`, `INVENTORY_DIR`, `SCHEDULE_DIR` | the keys of those names | when non-empty |
| `ALLOW_RECORDING` | `allow_recording` | when non-empty: `1`, `true` or `yes` is on, anything else off |
| `RECORDING_BACKEND`, `RECORDING_BUCKET`, `RECORDING_PREFIX` | the keys of those names | when non-empty (the backend stripped and lower-cased) |
| `RECORDING_PROXY_URL`, `RECORDING_PROXY_SECRET` | the keys of those names | when non-empty |
| `INVENTORY_SIGHT` | `inventory_sight` | when non-empty, stripped and lower-cased (3.460.C) |
| `INVENTORY_BUCKET` | `inventory_bucket` | when set at all, stripped: set but empty means no bucket (3.55) |
| `METRICS_URL`, `METRICS_SECRET` | `metrics_url`, `metrics_secret` | when non-empty, stripped |

The `TIER_*` and `LOCAL_VLM_URL` rows belong to the [policy
spec](../policy/ENGINEERING.md), the `RECORDING_*` rows to
[recordings](../recordings/ENGINEERING.md). No other key has a variable.

The brain server reads its own: `ROBOT_CONFIG_PATH` (the config file, as the robot server reads it; 3.267); `APP_SHARED_SECRET` gates callers of the brain;
`ROBOT_SHARED_SECRET` and `VISION_SHARED_SECRET` gate the brain's own
outbound calls and default to `APP_SHARED_SECRET`; `WALKS_SHARED_SECRET` is
the metrics fallback secret; `ROUTE_PREFIX` prefixes every route (the tunnel
uses `/brain`); `WHAT_I_SAW_DIR` (the table above); `LOCAL_VLM_SECRET` (the
local VLM client's secret; unset, `APP_SHARED_SECRET` goes only to a service
on this machine) and `SIM_PERCEPTION_BLIND` (`1`: 3.80.O's evaluation
switch, the simulator's perception blind to the target), both the policy
spec's. Read elsewhere on a mission's path: `NOGO_DIR`
(`control/nogo_store.py`), `SCHEDULE_CLOCK_FILE` (`control/scheduler.py`),
`ROOM_NAMES_DIR` (`brain/room_names.py`), `ROOM_PRIOR_CACHE`
(`brain/room_prior.py`) and `PICAR_LOG_LEVEL` (`robot/identity.py`
`configure_logging()`).

**Constants:** `LOG_TAIL_LINES` 20; `SPIN_MIN_STEPS` 10,
`SPIN_TURN_SHARE` 0.75, `SPIN_MAX_REVERSAL_SHARE` 0.1 (the `turns.spinning`
readout only -- the first watched R1 run was 98 turns in 120 steps with 0
reversals); `drills.OVERSHOOT` 3.0.

## Procedures

**Run both halves locally:**

```bash
uvicorn robot.server:app --port 8000
uvicorn control.brain_server:app --port 8001
```

The brain logs an identity line first. A healthy start looks like:

```text
vision-picar brain server starting -- version=<VERSION> git=<short sha> executable=<path>/.venv/bin/python config=(default)
```

Then `curl -s localhost:8001/health` answers immediately, with no robot
call, and begins:

```text
{"status": "ok", "identity": {"service": "vision-picar brain server", "git_revision": "<short sha>", ...}, "robot_url": "http://127.0.0.1:8000", "mission_running": false, "seconds_since_last_tick": null, ...
```

`perception_available` is `true` only with `requirements-perception.txt`
installed. If another session owns 8000/8001, run the pair on other ports and
set `ROBOT_URL=http://127.0.0.1:<robot port>` for the brain.

**Start, watch, stop a mission:**

```bash
curl -s -X POST localhost:8001/mission/start -H 'content-type: application/json' \
     -d '{"target_object": "red backpack"}'          # {"started": true, "status": {"outcome": "running", ...}}
curl -s localhost:8001/mission/status                 # step, last_action, log_tail advancing
curl -s -X POST localhost:8001/mission/stop           # {"stopped": true, "status": {"outcome": "cancelled", "cancelled_by": "stop", ...}}
```

A frontier mission in the starter house ends `found` in 61 steps (the trace
pinned in `tests/data/frontier_trace_centred.json`, re-pinned 2026-09-28 when
the Rover chassis and guarded verbs changed it from 83), about 15 s at
`tick_interval_s` 0.25. A vision or tiered mission needs
`VISION_URL` set and spends money on every cloud call.

**Run a failsafe drill** (add `"fault"` to the start body):

| Fault | Expected | Log line |
|---|---|---|
| `vision_error` | no step completes; `failed` on the third failed call | `vision failure 1/3: vision call failed: drill: ...` ... `mission ended (failed): vision unavailable 3 times in a row` |
| `vision_hang` | each call times out at 2 s; `failed` after the third | `vision timed out after 2.0s` |
| `tick_hang` | one step, then `failed` after 3 s | `brain loop hung: tick exceeded 3.0s` |

Every drill must end with the robot stopped. On a brain with drills off, a
fault is a 403 naming `brain.allow_drills`.

**Failure signatures at start:**

| Response | Cause |
|---|---|
| 400 `The {policy} policy needs a vision service. Set brain.vision_url ...` (`vision` or `tiered`) | `vision_url` empty |
| 400 `... searches for an object -- /navigate takes a target_object` | room-only mission, or a blank target, under a cloud policy |
| 400 `... target_object is over 200 characters; the vision service refuses it` | an over-long target under `vision`/`tiered` |
| 400 `model_id 'x' is not offered by the vision service. Available: ...` | bad model; same shape for `prompt_variant` |
| 400 `The tiered policy cannot start: ... pip install -r requirements-perception.txt` | perception extras missing (perception domain) |
| 400 `Unknown policy: 'x'. Known: frontier, vision, tiered, explore` | bad `policy` value (a 400, not a 422) |
| 400 `Unknown fault: 'x'. Known drills: none, vision_error, vision_hang, tick_hang` | bad `fault` value |
| 400 `The tiered policy could not load its perception models: ...` | any other error building the pipeline: weights failed to load or download, or a bad `perception_*` value (e.g. an unknown `perception_crop_path`) |
| 422 naming `extra_forbidden` | an unknown field in the start body |
| 422 naming the type error, e.g. `int_parsing` (`max_steps: "abc"`) or `int_type` (`max_steps: [1]`) | a wrong type |
| `ValueError: Unknown keys in config brain block` at boot | a typo in `config/robot.yaml`'s `brain:` block |

**Demonstrate the HTTP boundary is invisible:** `python -m
tests.demo_brain_over_http` runs the same mission three ways (in process,
ASGI, a live socket) and prints the same step count for each.

## Verification

Run `pytest tests/test_mission_runner.py tests/test_brain_server.py
tests/test_failsafes.py tests/test_camera_centred_start.py
tests/test_mission_guarded_verbs.py -q`.

| Test file (count on 2026-11-22) | What it pins |
|---|---|
| `tests/test_mission_ends.py` (61) | 3.70 E1-E5: the four end states named, the retired names gone and read as the new ones, `end_state`/`end_reason` per outcome; Stop (and, before 3.288.B, a D-pad takeover) ends `cancelled` with `cancelled_by`, the wheels at zero within 0.5 s; the time limit ends `out_of_budget` within one tick, the derived backstop with a stuck clock, an explicit `max_steps`; the battery under its floor twice (not once) within 2 s, no reading never ends one; the fake board drains `v` and `HardwareRobot.get_battery()` reads it; the report (rooms, coverage, map); a labelled room never entered keeps a mission from ending `exhausted`; coverage within 2 points of truth at the end of a search |
| `tests/test_arrival_hears_stop.py` (15) | 3.104: a person's Stop latched while the arrival's confirmation waits (the cloud then says yes) ends `cancelled`/`stop` with a `stop`/`robot_stop` intervention line, a D-pad take-over there pauses the end, which is `found` once the person lets go without moving the robot (3.288.B; 3.288.D re-judges the arrival, no call); without a press `found`; a veto, an autonomous holder (review) and an unreachable robot server each keep `found` after one probe; a goal pending, active or lapsing keeps it when the mission sent one, and pauses the end (a person's tap; 3.288.B) when it never did -- the server's real refusal texts; a goal whose reply was lost counts as sent and one the server refused does not, end to end through `_GatedNavigator` |
| `tests/test_rejudge_3288d.py` (12), `tests/rejudge_sweep_3288d.py` | 3.288.D: a D-pad hold during the arrival's identity call; driven 180 degrees and up to 1 m away, the find is set aside and found again only back at the target, with no identity call after the hold; a hold that does not move it is `found` as before; the recorded 12+12 sweep (`evaluations/rejudge-3288d/`, `dev` red first) pinned; `held_since_confirm` false with no hold or a hold before the confirmation, true in the status and the intervention line after it; the place gate (0.5 m, either point unknown -> unplaced, the confirming tier kept on a second reuse, nothing reused once ended); a re-arrival away from the confirmed place ends `arrived_unconfirmed` with no call and no late confirmation; a find no arrival rule judged is not set aside |
| `tests/test_dock_pause_3288e.py` (21), `tests/dock_pause_sweep_3288e.py` | 3.288.E: a press on the trip home (at its first accepted goal, at its first goal send) pauses it -- 0 goals or verbs in the hold, `paused` on every held tick -- and the trip docks, the next goal < 2 s after the lapse; a press on the charger pauses the wait and the charge resumes, a robot left off the dock driven back and charged in the same cycle; Stop, Reserve (on the trip home) and an autonomous holder in a hold still end the phase, the brain's Stop too; a refused approach verb pauses and the trip starts again; `ReturnTrip.resume()`; a hold on the charger counted as paused time once; review: Reserve in a charger hold is no answer (the hold stays, the charge goes on), a probe-heard Stop closes the hold, the trip's own lingering goal is cancelled with no hold (twice, then `failed`), a failed drive back keeps the cycle, the person's driving is not the trip's metres; the recorded 21+21 and 6-run sweep (`evaluations/dock-pause-3288e/`, `dev` red first) |
| `tests/test_mission_pause_3288.py` (20), `tests/pause_sweep_3288.py`, `tests/press_wedge_sweep_3288g.py` | 3.288.B: a D-pad hold of 1, 8 and 300 s on three `scaled_house` surveys -- 0 wheel verbs or goals after the refusal that told the brain, `paused` on every held tick, `exhausted`, the next goal < 2 s after the lapse; the recorded 21+21 sweep (`evaluations/pause-3288/`) pinned; Stop during a hold `cancelled`/`stop`, an autonomous holder `failed`; through the real robot server a paused brain sends only LOOK_CENTER and the body does not move, then resumes within the lapse and a probe; 3.288.G: a goal a person's press canceled is set aside unjudged (no failure, wedge or escape, the place uncharged), one canceled with no person holding, or the mission's own goal at the probe, judged as before, an autonomous holder or a Stop raised with the goal kept; review: an approach's record cleared and a recall's place put back, a tap-to-goal's replacement paused once not for good, a probe with no answer judged as before, explore's holder pattern equal to the runner's; the recorded press sweep (`evaluations/press-wedge-3288g/`: dev 21 of 21 presses failures, 2 escapes; branch 0, 0) pinned |
| `tests/test_intervention_log.py` (22) | 3.99: one line per started mission; a brain Stop is `stop`/`brain_stop` with the step and a pose, a D-pad takeover `dpad`/`preempted` naming the driver, 3.84's latch `stop`/`robot_stop`; an autonomous preemption, an abort and a time limit carry no intervention; a second end and an unstarted mission write nothing; a failed pose read still writes the line, an unwritable log changes no outcome and skips no stop, the stop never waits on the pose; the report's counts, hours and rate (per policy), a cut last line skipped, no file "no missions recorded"; the config key and its env; the brain server writes the line for a stopped mission; review round 1: a loop cancelled without a person's Stop (in process and through the brain server's task) is none, the writer is no daemon, the pose says why it is missing, the report's default directory is the brain config's; round 2: a hung pose read holds the writer only `POSE_READ_S`, the brain server shares one log between missions |
| `tests/test_saved_map_mission.py` (16) | 3.70 M1: through `RosWorld` on a fake bridge and `MissionRunner`, a matched reload runs on the saved map's id, `reloaded`; a first visit on a new id, not reloaded; after the bridge's check, a fall-back is a new map and a match a reload; the note's own pose reads stop after `NOTE_GIVE_UP_S` on either clock, and a failed one is not an inventory warning; the live record (`evaluations/survey-370/M1/`) met every bar in both houses; a new session on the same saved map keeps its id; the map read is the bridge's cells only, both cases; an older bridge names no saved map; a dock on no saved frame is no reload; nothing is named before a usable pose; a runner with no store still names it |
| `tests/test_saved_rooms_s4.py` (17) | 3.70 S4: a survey's labels and inventory are one file on its `frame_id`, the labels cell for cell as the survey's model layer on the coarse grid; a map seen on another frame, a layer naming nothing (the carried block stays) and a detached survey save no labels; the lazy block is built off the caller's thread; a survey cut short keeps the earlier survey's labels; a first survey with no detections still saves on its frame; the live record (`evaluations/survey-370/S4/`) met every bar in both houses; the S3 copy has no label grid; a lazy sink builds the block on the save thread; a restart (a new store) returns labels and landmarks (id, label, position, belief, votes) as written, the next missions on the map carry the block on; a fall-back carries no label or landmark; a newer survey replaces the labels; a damaged block is not carried (landmarks still are); a failing block never costs the inventory; `rle`/`read_saved` refuse bad input |
| `tests/test_survey.py` (93) | 3.70 S1-S2: a survey needs no target and ends `exhausted`; never `found`, never a confirmation; refused with a target, under another policy, or an unknown job; the room labeller cuts a map at its door, asks once per room and never from the doorway, never past its cap (the survey still ends `exhausted`), keeps `unclear`, spaces asks in `spacing` mode, asks again through a doorway within the spacing and stops `spacing` labels at the doorway, lets an `unclear` hold its room, leaves rooms two doorways from any answer unlabelled, keeps (and does not re-ask beside) a seed whose cell turned occupied, and names the room a survey starts in; a label source or frame read that raises skips the label (the survey still ends `exhausted`); a frame with no room spends no call; no ask after a stop; the cap is checked before any cut; cuts are rate-limited on the labeller's clock; `room_labels()` is a full map layer cut from the map it is given; a boolean `survey_time_limit_s` is refused at load; a growing, shifting map is not re-cut every tick and still finds the robot's room by position; `spacing` never asks on floor its cached distances have not seen; no source is remembered (no more frames); an `unknown` frame spends nothing and waits; a failing source backs off; `capped` is set on the ask that reaches the cap; a stop after the frame never reaches the source; the cloud source asks `/room` with the frame and the secret, reads a reply naming no room as `unclear`, spends nothing on a frame with no pixels, reads 5xx/408/429 as an outage and a 401 as our fault, needs a URL, and a survey through a `/room` outage backs off and still ends `exhausted`; a refused secret or a 200 that is not JSON stops the asking with the reason on the status; one room has one spelling; a paid ask is skipped when the step, the frame read (checked again after it) or a drill's deadline left too little of the tick, and the skips are counted; a 400/413 backs off while 401/403/404 stop the asking; punctuation and an article's quotes are no second spelling, a bare article is `unclear`; a hung call gives the tick back on time; three frame refusals in a row stop the asking, a 422 is a frame refusal; no skip is counted when no ask was due; no second paid call while an abandoned one is in flight; refusals count in a row only; another 4xx backs off before it stops the asking; a busy source does not lengthen the back-off |
| `tests/test_survey_sweep.py` (8, slow) | 3.70 S1/S2 pinned: the 9 sim surveys end `exhausted` with coverage >= 95%; label calls and rooms labelled >= 95% no worse than recorded, per mode. At the 5 cm stop two bars are missed and are strict xfails waiting on 3.428 (3.413.A: `rooms` names 12 rooms well, bar 22; `spacing` asks 39 / 49 times, bars 34 / 46) |
| `tests/test_mission_runner.py` (32) | tick-driven equals blocking `run_mission()` step for step; outcomes and idempotent `_finish`; the gate refuses after stop; a stop landing mid-tick records no step; tiered readouts reach status and survive a scene with no tier; the tick keeps advancing while an async call is in flight |
| `tests/test_mission_start_gap_3443.py` (21) | 3.443: a start held at the pose, the no-go zones or the record. A second start gets the 409; a Stop refuses the first, nothing moves, its runner is discarded, a person's Stop is put back and the slot is free; a start that fails there the same; the last mission's record stays; a schedule's opened mission is closed; a shutdown at any line of a start finds it in flight |
| `tests/test_stop_resend_3448.py` (38) | 3.448 (each red without its part): a robot server that is silent or refuses, for a Stop on a mission, a Stop with none, the put-back of a refused start and the shutdown hook. The brain answers meanwhile, a start waits, the zones go back after, and a cancel that is no Stop keeps to the handler's thread |
| `tests/test_start_reads_3445.py` (17) | 3.445 (red first, 11 failed on `dev`): the start's own read of the body, the second pose or the odometry hangs: a Stop and a second start are answered, the start is refused after it, by a shutdown too; no read leaves the event loop; a start failing in those reads frees the slot; a zone drawn during the body's read or the last reads is in the mission's set and the one sent; `start()` never asks again for a read that failed; the recorded runs meet the section's bars |
| `tests/test_restart_mid_mission_3434.py` (41) | 3.434.F: a brain shut down while a mission runs. A real SIGTERM under uvicorn, with a request held open and with a start canceled. The `/stop` before every wait, no move or goal after it, the record whole and `cancelled` with no person's intervention; a start in flight refused and a person's Stop put back; no mission no `/stop`, a pause exactly one; the repeats, and none once a person drives or the hooks are done; every thread a daemon; the handler chained and put back; the waits under every launcher's limit |
| `tests/test_brain_server.py` (78) | **the import boundary, by mechanism:** a subprocess imports the brain app and lists `sys.modules`, so a forbidden import fails the suite and does not depend on review; two-hop mission completes; 409 on a second start; stop with no mission stops the car; secret gating; `ROUTE_PREFIX`; **the brain process loads no `sim`, and from `robot`/`world` only `robot.interface`, `robot.safety`, `robot.identity`, `world.interface`**; model and wording validation (refused at start, outage tolerated, one round trip); unknown field is 422; tiered start refusals and sim-vs-real perception choice; a survey's room source (3.70 S2): the frame's by default, the cloud's `/room` with the vision URL, secret and a timeout held to half the tick's, refused at start with no vision URL, never built for a find, reported on `/health`; a bad source or timeout refused at load |
| `tests/test_tick_within.py` (6) | the mission loop's tick await: a cancel landing as the tick ends is raised, not lost, and a tick failing in that turn is logged (red only on Python 3.10 with `wait_for`), a cancel mid-tick and a deadline cancel the wait, results and errors come back, and `brain_server` never calls `asyncio.wait_for` |
| `tests/test_dock_return.py` (28) | 3.156.B (C8's red-first): a return after `found`, a survey's end, `exhausted`, `out_of_budget`, `arrived_unconfirmed`, `blocked`, docked on the true pose; none after a person or a fault or at Reserve; `no_nav2` skipped with no straight-line verbs; off is today's end; a Stop / Reserve during the return keeps the outcome, a D-pad pauses it and the trip docks after (3.288.E); the time and battery reserves end the search early and dock; `HomeBudget`'s units; `exact_verbs`; the config's keys; review 1: the search goal cancelled at the switch, a Stop during the return an intervention, an abort visible, no reserve at the dock, an approach that cannot close ends; review 2: an autonomous takeover mid-return a fault, not a D-pad |
| `tests/test_dock_saved.py` (25) | 3.156.E D1/G2 (red first, 10 of 24 failed on `dev`; the 25th, the real bridge reply read by `RosWorld`, pins the field across the wall): the bridge's `/slam/pose` carries a matched reload's dock (the saved one, the origin when unreadable) and none on a fall-back, a fresh map or before ready; `RosWorld` converts it through the anchor (the car, the sim) and drops one on no saved frame or unreadable; `dock_from_pose` takes it as `saved_map`, else the start pose as `dev`; the runner records it |
| `tests/test_battery_sag_3225.py` (11) | 3.225 (red first, 4 failed on `dev`): 3.140's two surveys of 2026-11-26 replayed at their own `T_home` end on no battery reserve; a real 0.002 V/s drain under a 0.5 V sag on alternate readings still ends the search within 72 s of the true crossing and not early, and within 12 s when the sagged readings are marked not at rest; driving without a pause (readings not at rest) is not a drain until the pack is really there, and a real drain while driving still ends the search; a body that does not say windows on its last reading; the rested voltage is carried forward to the time asked; a fresh rate after a charge is measured, not inherited |
| `tests/test_dock_navigator.py` (18) | 3.156.E D2/G4 (red first, 6 failed on `dev`): a frontier mission goes home on a return-only navigator, no goal before the end, the agent never holds it, its end leaves the keepout marks (explore's still clears them), off holds none, no navigator `no_nav2`, the time reserve now ends it early; the brain server builds it only with the return on and a world that takes goals, starts anyway otherwise, warns on a refused secret, asks no server for an in-process robot; a return that sent goals clears its marks; G4's four pinned rows |
| `tests/test_resume_recharge.py` (28) | 3.156.D (red first): a battery end charges and resumes with what it kept; time never charges; `no_charge`, `left_dock`, `no_time`, the wall limit, a failed return, the fourth charge; a Stop while charging ends it, a D-pad pauses it (3.288.E); off is off; a never-charged `SimBattery` exact |
| `tests/test_camera_budget_3153.py` (6) | 3.153: one failed frame read mid-mission keeps the outcome (red before), the car stopped on that tick and the count reset; a camera never back ends `failed` after exactly 3 with no move; only consecutive failures count; any other robot error still ends at once; a Stop during a failed read is unchanged; a read failing at once waits `CAMERA_RETRY_S` between tries |
| `tests/test_action_budget_3208.py` (22) | 3.208 with amendment 1, over a real `RemoteRobot` and `RemoteWorld` (one `LinkHealth`) against an in-process robot server, faults in the client, the runner on a fake clock: one lost `POST /action` (before the server saw it, and after it ran) keeps `found` (red before: `step failed`), counted and reset, no decision's move reaching the server twice; the POST after a lost one is the stop; a dead link (every request reset) ends `robot link lost` within `LINK_DEAD_S` + one request timeout with no move after; a blackholed one after 3 failed ticks; reads answered and every POST lost ends `robot link failing` after exactly 20; only consecutive failures count; a 503 still ends at once; a lost scan inside vision and a lost frame land in `link_failures`, not vision's or the camera's; a swallowed lost odometry read sends no move that tick (fails without the gate); a Stop during a lost POST is unchanged; the clients' classification and shared link; the brain server shares the link only with a world on the robot's server; 5% loss on all requests and on `/action` still find; review fixes: a request lost on another thread never gates the mission, a lost first centring is sent again, completed ticks on blind sensing spend the budget, a world on its own server is not the robot link, paused time is not silence |
| `tests/test_route_gate_3353f.py` (10) | 3.353.F: `board_http`'s `last_delivered_age_s` (None, near 0, growing while every request is lost, back; `timing`); `route_down_age()` reads only a finite number where given; the 110 s outage (sweep's body, 3 starts) spends at most 2 steps held against dev's 50+, and the first step after it comes within `ROUTE_PROBE_S` + 0.5 s; a route that never returns ends `failed`/`route_down` after 300-302 s of hold; a hold makes no vision call, counts no failure, sends no verb, and every tick returns; the drill's client in and out of its window; a Stop during a hold closes it (paused time and `route_hold` stop moving); a flapping route ends on the total held; an idle route (no failure) is never down. Numbers: `evaluations/find-gym-3353/route_gate.py` |
| `tests/test_drills_free_port_3429.py` (3) | 3.429 (red first, 2 failed on `dev`): a stranger binding each port `_free_port()` returns takes the old helper's body port and the SIGTERM drill fails at start-up (`exited early`, uvicorn's `address already in use`); with `control/ports.py` it is refused on all three ports and one run is valid; `drills._free_port` and `tests.ports.free_port` are the one `control.ports.free_port` |
| `tests/test_failsafes.py` (15) | B3.2 budget and hang; one failure survivable; no movement after stop; B3.3 dead-man; every drill ends `failed` with the robot stopped; no-fault builds the ordinary mission; drills can be switched off |
| `tests/test_camera_centred_start.py` (11) | 3.20's four criteria: centred first decision under `frontier` and `vision` (tiered is not parametrised), no step or vision call spent, centred start unchanged against `tests/data/frontier_trace_centred.json`, a refused centring ends the mission like any refused move |
| `tests/test_mission_guarded_verbs.py` (3) | 3.32: a mission's verbs go through the safety layer's guarded plan; the gate forwards plan and stop count; a finished mission refuses a plan |
| `tests/test_bearing_turns.py` | `blocked` after `stuck_after` refusals `RETRY_LIMIT` times over (3.31: `stuck_episodes` 3, a back-off between), never on an arrival, switchable off, reset by progress |
| `tests/test_boxed_in_3432.py` | 3.432: boxed in ends `blocked` with the seconds and the last refusal; off by default, on in the config, `frontier` only; a gain, a restarted odometer and a body with no odometry; a pause, a held nav2 goal, a cloud answer owed, a slow model call, a cooldown, a person who moves on and a dock return never count |
| `tests/test_boxed_in_3436.py` | 3.436: the 360 design missions give no line from 240 to 600 s |
| `tests/test_arrival_reconfirm.py` (26) | 3.53: once the cloud is back, exactly one paid call on all 12 clear starts for a cloud that sees the target and one that does not; the outcome unchanged; no robot method called; free and bounded probing (`expired`); two paid attempts, half a window apart, then `failed`, and a server-side outage that clears in the window `confirmed`; a cancel never pays, also when it lands between the probe and the call; a cap refusal counts no paid call; a hung call is never doubled (a second attempt only once it has ended, 3.76 G1); only an unconfirmed arrival records anything; the metrics row re-sent, not added; through `brain_server`, a new mission drops it, a refused start and a Stop after the ending (also one in the loop's last sleep) do not; the brain's own loop asks |
| `tests/test_review_376g.py` (14) | 3.76 G1, G4: a late answer that outlived its guard is used once it lands (not paid twice, not held to the retry), also on the last attempt, in the window's last interval, and when it lands at the guard itself; its error landing during a probe is not counted twice, and the attempt then due is sent at once; a last call ending in an error ends the check with that error; a call ending after a cancel ships its cost; a call out all window with the cloud never up is `expired`; a confirmation still out delays the ask without ending the window or blocking a probe; a window that ends with nothing out is not "still in flight"; the cloud watch's `age_s` survives a wall-clock step |
| `tests/test_robot_contract.py` | `_HaltGate` passes the body conformance suite as a backend |
| `tests/test_wedged_bar_3418.py` (21), `tests/wedged_bar_sweep.py` | 3.418: the live let-go readings (4.5-8.7 cm ahead, no turn room) are wedged at the shipped 5 cm stop distance; past it only a body with under 2 cm of turn room is; an unobserved way ahead never is; `WEDGED_AHEAD_CM` stays within 1 cm of the server's for a usual FORWARD. The sweep: nooks, the ROS chain, open poses and ordinary missions, both bars |
| `tests/test_tight_home_3228.py` (16) | 3.228.B: an in-process body still refuses `astern_occluded`, a body the server re-vets gets that REVERSE, and only that (a short `retrace` and a forward refusal stay); only a plain True defers; the gate and `RemoteRobot` pass the answer; `wedged()` reads the bar and the turn room; a wedged start backs out at creep speed before the goal (`ESCAPE_BACKS` at most), an open one goes straight to it, an unmoved abort while wedged backs out, a refused escape REVERSE ends the escape, off means no check; the reserve counts the escape only when wedged and within `ESCAPE_RESERVE_S`; one sweep nook (`tests/tight_home_sweep.py`) fails before (`nav2_aborted`, the planner) and docks after, with no contact |
| `tests/test_brain_self_box_3229.py` (8) | 3.229: built through `MissionRunner` on the sim with the Rover's mast in every scan and its box reported, the brain's forward and reverse clearances equal the server's (274.5 cm `depth_grid`, 0.0 `astern_occluded`); explore's escape sends its FORWARD and its REVERSE is refused only as `astern_occluded`; the return's back-off likewise, and its nudge is sent; a body with no box is unchanged; the gate returns (or raises) the body's own answer, ungated, and an unreadable box is no box |
| `tests/test_review_376c.py` (13) | 3.76 batch C: Stop ends explore's own nav2 goal (not a person's), also one accepted as Stop lands on another thread; no goal after the end; a person at the D-pad ends explore; explore waits on `ros` just after its goal; "took over" parsed; one start at a time while building, and a Stop during the build means no start; unreachable or 401 robot named at start |
| `tests/test_review_376k2.py` (8) | 3.76 K2: a Stop during the arrival's waits (a trigger call still out, the last confirmation) sends no cloud confirmation; a start refused (400, 403) or stopped during its build leaves a person's Stop latched, a started one lifts it; a start during a stopped build's discard gets the 409; a late call ending at its guard after a cancel still ships its cost (a guard) |
| `tests/test_review_376n1.py` (14) | 3.76 N1: a guarded verb on the wall clock stops at an aged line (a guard); feedback lost on the verb's last read keeps a stopped or completed verb's outcome, and a short end reads `no_feedback`; the tick-hang drill centres the camera and counts each tick once; a deadline of 0 is refused; a tick inside its deadline is not a loop not turning; the ROS world follows the drive's bridge URL; an empty `TRACK_SCRUB` is unset |
| `tests/test_remote_robot.py` | an identical action sequence and step count in-process, over ASGI and over a live socket |
| `tests/test_offline_mode.py` (15) | 3.49, with every socket connect refused and the real HTTP cloud client: the robot server loads no cloud client (a subprocess's `sys.modules`, and every file under `robot/`); `frontier`/`explore` still `found`; tiered (sync, async) searches from out of sight and ends `found` on the sim's geometry (3.98, the brain's default) and, with the confirmation left to the cloud, `arrived_unconfirmed` at the target; `vision` fails without moving; no offline tiered run `failed`; a hanging cloud parks for at most budget x timeout + 1 s; the twin references no external host |

**Checklist for a change here:** a new movement method on `RobotInterface`
must be added to `_HaltGate.MOVEMENT`; a new sensing method, or a body
attribute `robot/safety.py` probes (`lidar_self_box_cm`, 3.229), must be passed
through explicitly (inheriting the interface's default would make every
mission report the sensor missing); a new terminal path must go through
`_finish()`; a new `brain:` key goes into `DEFAULTS` in the same commit as
the yaml, or the walks Lambda fails at cold start.

## Known gaps

- **The cloud-unreachable degraded mode** (`PLAN-onboard-perception.md` 2.5)
  is built only at arrival: an outage there ends `arrived_unconfirmed`
  (3.47) and is asked again when the cloud returns (3.53). Anywhere else a
  blown vision budget ends the mission `failed`.
- **The late check lives in memory** (3.53): a brain restart loses it, and
  the mission's metrics row then keeps `arrived_unconfirmed` with no late
  verdict.
- **No mission persistence** across a brain restart, one mission per brain,
  `MissionMemory` per mission (`AGENT-HARNESS.md` section 12).
- **B5 is half built:** `picar-stack` (robot server, brain and proxy via `service/tunnel/run.sh`) and `picar-ngrok` (`tools/jetson/systemd/`) start at boot on the Jetson and restart on failure, and `picar-local-vlm` does where it is enabled (off on JetPack 7.2.1); no unit starts the ROS container.
- **S7 (chaos and soak)** not run.
