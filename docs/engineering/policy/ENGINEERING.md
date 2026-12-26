---
kind: engineering
domain: policy
status: current
verified: 2026-10-02
parent: docs/policy/ARCHITECTURE.md
---

# Policy -- engineering

How the move-deciding code is built today. Why it is split this way -- one
scene schema, event-driven deliberation, arbitration by question, arrival by
lidar -- is in the [architecture spec](../../policy/ARCHITECTURE.md). This
file is true only until the code changes and is updated in the same commit.

## Implementation

| File | What it does |
|---|---|
| `brain/agent.py` | `ConstrainedAgent` (allowed actions, `step()`, `sensed_scene()`, the stuck-breaker), `MissionAgent` (memory, arrival review in `_review_scene()`, room backfill, world pose, frontier preference in `decide()`), `ObjectSearchAgent` (look-around on first entering a room), `StepResult`. |
| `brain/vision_agent.py` | `VisionAgent(MissionAgent)`: `decide()` skips the frontier logic and calls `ConstrainedAgent.decide()` on the model's `safest_direction`. |
| `brain/navigate.py` | `navigate_scene()` (one POST to `{vision_url}/navigate`), `to_scene()` (pure mapping), `vision_fn_for()` (binds target, URL, secret, model, wording; carries `set_searched_rooms`). |
| `brain/tree.py` | 3.94, on `py_trees` 2.6.0 since 3.95: the node kinds `Sequence` and `Fallback` (py_trees' `Sequence` and `Selector`, `memory=False`), `Condition` and `Action` (`Behaviour`), `Decorator` (py_trees ticks the child, then `after(bb, child_status)`); py_trees' statuses. Adds settings per node, `tick(bb)` (hands the blackboard to every node of the tree for that tick), `describe()`, `walk()`, `find()`. A node returning a non-status raises. |
| `brain/tiered.py` | `TieredVision` (a callable `vision_fn`), `TierStats`, `corroboration_for()`, `turn_for()`, `tiered_vision_fn_for()`. Trigger policy, free-frame stand-in with its precedence ladder, async dispatch with an epoch, sized turns, spin guard. |
| `brain/arrival.py` | `ArrivalCheck.observe(scene, robot)`, `arrived_scene()`, the readout states (`REFUSED` is set by the agent, never here: this module makes no calls). |
| `brain/goal_pose.py` | `OdomTracker` (integrates `get_odometry()` path length along heading), `GoalPose` (`sight()`, `bearing_from()`, `distance_from()`, `clear()`; `is_point`). |
| `brain/memory.py` | `MissionMemory` (visited/searched rooms, `Sighting` with a map-frame pose, `ActionRecord`, `is_complete()`, `summary()`, `as_context()`). |
| `brain/hazards.py` | 3.231.C1 / 3.237: `HazardList` (live low things in the house frame, merged, expired, capped, as no-go zones), `detection_points()` (the camera's hazard-class detections placed by bearing and range), `band_points()` (floor-band points the lidar sees past; none nearer the lens than `BAND_NEAR_CM`, 3.252), `HazardList.drop_where()` (3.252: removes live hazards and pending points by a predicate). Off unless `ExploreAgent.hazards` is set; see "Hazards as short-lived zones" below. 3.244: `add(..., ttl_s=)` gives a hazard its own life (a refresh keeps the longer, and a longer one bumps `rev` so nav2 hears it); the cap drops the one due to lapse first. 3.358.B: `CLASS_HALF_M`, `classes_for_target()`, `detection_sightings()`, `depth_ranged()`, `HazardList.add_sighting()` / `clear_of()` / `live_sized()`; see "Camera hazards as tracked objects" |
| `brain/lips.py` | 3.260.L: `edge_points()`, the drop's edge ahead of the robot out of the brain's own floor memory, one point every `STEP_M`, and the mark's constants. |
| `brain/felt.py` | 3.263: stuck with the wheels turning. `SlipWatch` (samples of the wheel odometry's path `distance_m` and the SLAM pose while a goal drives; `sample()` answers a verdict when, over a stretch of at least `SLIP_SPAN_S` inside the last `SLIP_WINDOW_S`, the wheels claim `SLIP_WHEEL_M` or more while the pose's net displacement is under `SLIP_RATIO` of the claim and under `SLIP_WORLD_MAX_M`, on `SLIP_CONFIRM` samples in a row, the heading within `SLIP_TURN_MAX_DEG` over the stretch; anything unusable, a new `map_id` or a wheel count that goes back starts it again), `slipped()` (the rule), `verb_slip()` (one straight move judged whole, from `SLIP_VERB_WHEEL_M`), `felt_point(pose, sign, ahead_m)` (the mark's centre `felt_ahead_m(length_m)` ahead of the pose, astern for a reverse; the length is the body's, from `GET /body` since Y8), `crosses()` (a segment against a grown square). Pure: no I/O; see "Felt obstacles" below |
| `brain/explore.py` | `ExploreAgent(MissionAgent)`, the `explore` policy over nav2 (3.31): frontier, view and approach goals through a `Navigator`; since 3.173.B, first in a survey's choice (at most every `SMALL_ROOM_S`, 5 s), a `small_room` goal into a region no goal stop reaches (since amendment 3, `_small_regions()`: in each piece of the map's cut, `room_labels.segment`, the free cells farther than `reach`'s own cell count at the goal clearance, 0.35 m on 5 cm cells, from every goal-clearance stop, split 8-connected; SLAM's cut puts small rooms in one piece with a bigger one) that the robot has not stood in (`_stood`, `STOOD_M` squares; a stood cell once inside a region (`_stood_in`) that a stop now reaches marks the regions near it, `_regions_near()`: within the reach radius through connected free floor, from the nearest free cell when the map has shifted under the point, as a sent goal marks the regions it tried), at its most open cell that keeps `ExploreAgent.small_room_m` (the body's `small_room_clearance_m`, 0.25 m on the Rover; 3.325) and that passes reach, the nearest room first whose cell the retry book allows (a failure or a place set aside waits as any goal's), each once (a goal refused `SMALL_ROOM_REFUSED`, 3, times is given up; since 3.172.E a `preempted` refusal, the mission's own hold, is sent again each choice uncounted for up to `SMALL_ROOM_HELD_S`, 10 s, `_small_held`, and only then counts one), a piece under `SMALL_ROOM_MIN_M2` (0.7 m2) never, looked around on arrival; a cut that finds nothing is not run again on the same `map_id`/`map_version`/`nogo_rev` (3.161: the zones' revision), and a cut that raises is logged once and skipped (`_small_room_goal()`); since 3.172 F5 a `recall` goal first (`recall_from()`, `_recall_goal()`): the runner's carried landmarks named as the target, belief at least `REPORT_BELIEF`, newest sighting first, then belief (3.175.B, the runner's order), at most `RECALL_MAX` (3), each one goal to reachable floor 0.35-0.6 m from it (`_band_point`) and a turn to face it on arrival, dropped once a goal to it is taken, reached or not (3.175.E measured one more try after an abort and did not ship it), except that a recall goal ended by a charge trip (`set_aside`) puts its place back first, after this mission's own sightings (none while `_last_seen` is kept) and before any frontier; a place with no reachable floor beside it on the map yet (`_band_point()` None) is kept and frontiers go first, and one refused `RECALL_REFUSED` (5) times in a row over at least `RECALL_REFUSED_S` (10 s) gives way (a refusal over `RECALL_REFUSED_GAP_S`, 3 s, after the last starts the row again) (events `recall_set`, `recall`, `recall_dropped`); since 3.70.M3 a find that was handed a recall (`_recalled`) -- since 3.205 any find on a carried map (`_carried_map`, set by `carried_map()`, which the runner calls when it carried at least one landmark saved on the pose's saved map, `inventory.seed()` > 0; a saved map whose chain carries none, or whose read failed, does not count -- a known limit; every find handed a recall is one) --, whose search would end `exhausted` while free floor of the map the camera has not seen remains (`_unseen_floor()`), searches once more instead (`resight`, event `resight`, a WAIT): every choice from then on reads the map with the free cells the camera has not seen made unknown (`_sight_map()`, `_sight_mask()`; cells within `SIGHT_KEEP_M`, 0.6 m, of the robot stay known; its `map_version` gains the seen set's size and the robot's cell, a versionless map stays versionless; the retry book's growth, `known`, still reads the map's own cells; a sight map that raises is logged and the map used as it is), so frontiers lead the camera there, and it then ends `exhausted` as before -- on a carried map the unseen floor is one view gap, looked at once from its middle, so without it a moved target's find gave up with most of the house unseen (3.70.M3: 10 of 20 found, with it 20 of 20; 3.205: the target's landmarks dropped from the inventory, no recall: 8 of 20 found, with it 20 of 20); a find on a map with nothing carried, and a survey, are unchanged (event `resight` carries `recalled`); since 3.192.B (amendment 3) a find (never a survey) keeps each place this mission saw the target (`_seen_at`, `_note_seen_at()`: one per retry radius, the latest), and when its search would end `exhausted` (after 3.70.M3's re-search) it first hands up to `RECALL_MAX` of them, latest first, each with reachable floor beside it now (`_reseen_places()`, `_band_point()`; none reachable spends no round), to the recall above (event `reseen`: `round`, `places`, and `kept_of`, how many places it chose from; a WAIT; a carried place not yet reached stays after them), at most `RESEEN_ROUNDS` (2) rounds, a second only on sightings made since the first or, since 3.210, on places the first left out (a round takes only the places it hands up off `_seen_at`, and the places it left out, `_left_out`, go first in the next, latest first, a sighting within the retry radius of one counting as it, then the rest latest first, so false places the first round looked at and saw again cannot crowd them out twice; at `RECALL_MAX` a round, later false sightings had crowded the one true place out, `procthor:val:44`); a place whose identity the cloud refused (`_note_refusal()`; with no sighting on record, a look-again goal's own place) is taken off both lists (a carried place stays), kept in `_refused_at` so a sighting there is never noted again, and never put back by a charge trip (`set_aside`); a mission that does not reach `exhausted` is unchanged (3.192 F1's losses all saw the target, lost it, and ran out); the retry rule (since 3.172 a place that failed twice is set aside for later missions on the same saved map, `RetryBook.set_aside`, for frontier, view and room goals but never an approach), the wedged/boxed escape (`_queue_escape()`, `_do_pending()`: REVERSE, CREEP, OPEN; since 3.172 a refused REVERSE with no creep to make and too little in front for 3.85's FORWARD makes one bounded creep forward, `NUDGE_S` 3.3 s at creep speed, about 10 cm, at most once per `NUDGE_PLACE_M` 0.30 m, through the same `check_and_execute`). Since 3.45 every decision is a record in `agent.events` and an INFO line `explore {json}`: `goal_sent` (kind, goal, and for a frontier its `rank`, `candidates`, `path_m`, `size_m`, `score`, `skipped`; since 3.77 every frontier, view or room goal also carries `choice_ms`, the wall time of the goal choice that sent it; since 3.172.D `set_aside_at`, at most `SET_ASIDE_LOGGED` (20) frontier or view candidates that choice skipped for a place carried set aside, absent when none; not on a goal an open question's answer sends), `goal_refused`, `goal_ended` (`state`, `seconds`, `moved_m`; `state` may be `stalled`, 3.83; `by: person` since 3.288.G for a goal a person's take-over ended), `escape` (`why`: wedged or boxed), `creep` (3.74: `way`, `executed`, `waited`, `piece` and `cut_by_time` (3.89), `nudge` (3.172), the safety layer's `forward` and `floor` readings just before, each `[cm, source]` off one depth grid, and `floor_blind`, the band zones reading unusable), `verb` (action, `executed`, `waited`, the refusal), `exhausted` (3.70 E1; `searched` before it); each with the SLAM `pose`. A verb refused for the mission's own goal (`OWN_GOAL_REFUSAL`) or for `ros` still holding the robot just after it (`OWN_GOAL_HOLDER`, 3.76 C5) waits; any other refusal ends the mission. A goal refused because a person holds the robot raises `Preempted` from the runner's gated navigator (3.76 C4); since 3.288.G a live goal the poll reads `canceled` -- explore's own cancels forget the goal first (`_cancel()`), so another hand's (a D-pad press ends nav2's goal, 3.97) -- is asked about before it is judged (`_ask_who_canceled()`: `_probe_authority()`, LOOK_CENTER): refused by a person (a MANUAL holder, or none named -- also `a nav2 goal is pending`, a goal not this mission's, as the runner reads it) the goal is set aside unjudged by `_set_aside_for_person()` -- no `goals_failed`, no retry failure, no `_wedged`, no escape, an approach's `_approach` cleared and a recall's place put back first (as `set_aside()`), `goal_ended` `by: person` -- and the `Preempted` goes up for the runner's pause (3.288.B); a probe that fails for any other reason (the link) is no answer and the end is judged as before; a goal someone else set replacing the mission's (`_goal_state()`, a tap-to-goal) is set aside the same way (`state: replaced`) before its `Preempted` is raised, so the resume after the pause does not read it again (it paused for good before); a press shorter than the robot server's lapse (1 s) that the next poll misses is judged as before (a known limit), and the probe, when accepted, holds the brain's authority for the lapse (G5 measures it live); a Stop's latch, a lapse, Reserve or an autonomous holder is raised with the goal kept; accepted, or the mission's own goal holding the robot (ignored by the probe), the end is judged as before (3.288.F live: the press's cancel read as a wedge queued an escape that ran first on the resume, 4.44 s to the next goal); one refused `person_stop` (a person pressed Stop; explore's goals carry `x-driver: brain` through `RemoteNavigator` since 3.84) raises `StoppedByPerson`, and the mission ends `cancelled` by that Stop. Since 3.76 E: a goal nav2 holds that is not the mission's own (`OWN_GOAL_TOLERANCE_M`, 0.05 m, shared with the runner) -- live or just finished -- raises `Preempted`, and `_verb`/`_cancel` cancel only the mission's own (a leftover before its first goal is still cancelled); a goal call that fails transiently is a wait, up to `BRIDGE_BLIPS_MAX` (40) in a row, and any other error still ends the mission -- a transport error or a 5xx from the robot server, unless its `x-bridge-retryable: false` header says its bridge refused it for a fault no wait mends, which raises `_setup_fault()` (3.82), or the robot server reports ROS's actuator silent (`x-ros-silent-s` on a failed goal read, `ros_silent_s` on a refused goal; one rule for both, `_ros_silent()`): at least `ROS_DOWN_END_S` (1.0 s) on `ROS_DOWN_CALLS` (2) failed goal calls in a row raises `RosDown`, and the runner ends the mission `failed` with `end_code` `ros_unavailable` (3.385.E G3: explore holds a goal and sends no `/action`, so 3.24's refusal never reached it and a killed container was waited on for the 40 blips). The two calls must be one unbroken outage: the second's silence covers the first's plus the wall time between them, less `ROS_DOWN_TOLERANCE_S` (1.0 s since the third review: reply latencies differ by more than 0.3 s on a loaded server), or the count starts again at 1 for the new outage (second review: two stalls minutes apart ended a healthy mission). One silent failure, a shorter silence, or a failure with the pulse alive is still 3.76's wait, and any answered call or other refusal starts the count again; a failure the robot server did not answer (no response, or one without its fault headers: a 502 or 504 from ngrok or a proxy) leaves the count as it is. `RosDown` keeps its detail as a string. A ROS that dies mid-mission ends it `failed` even if it comes back, as 3.24 G3 means. A mission's cancel is best effort and swallows its error, header and all; a goal the robot server refuses with `retryable: false`, or a map that is unusable with `retryable: false` (its bridge refuses the robot server: a 401 for mismatched secrets; 3.82), raises `_setup_fault()`, so the mission ends `failed` naming the status and `hint()`'s advice, where any other refusal or missing map still waits; a goal the robot server refuses `nav2_stuck` (3.105.B: the bridge saw nav2 inactive for `NAV2_STUCK_S`, 120 s, of SLAM-ready time) raises `Nav2Stuck`, which no place's retry counts, and the runner ends the mission `failed` with `end_code` `nav2_stuck` (before, a nav2 that never came up held explore to its time limit); `goal_refused` keeps the last refusal's reason (None once a goal is taken) for the twin; an approach already within standoff cancels a live goal; an approach that sends a goal does not (3.154: `_cancel(send=False)` checks the live goal is the mission's own and forgets it, and the new goal supersedes it at the bridge; if the approach is not delivered -- refused, a 503 hold, a failed call -- the old goal is cancelled at once, so it never drives on untracked). A goal with no house position (`RosWorld`'s `unanchored`: a new SLAM session not yet anchored) is never the mission's own -- its goals are sent on an anchored session whose anchor never changes -- so it is treated exactly as any goal that is not the mission's own (`_is_own` is False without `x_m`; 3.76 round 7, replacing rounds 3-6's special cases). Known consequence: before the mission's first goal, such a goal is a leftover and `_verb` cancels it, as it cancels a placed leftover; on `dev` before 3.76 H1 an unanchored session's goal read as no goal and was not cancelled. |
| `brain/explore_sight.py` | 3.227: `PerceptionSight`, plain explore's vision_fn on frames with no `detections`: the agent's `sensed_scene` (bound by the runner, `bind_base()`) plus one frame's `pipeline.perceive(frame).as_dict()` as `_perception`; `explore_sight_from = "perception"` tells the runner to build `ExploreAgent(sight_from="perception")`. `confirm_arrival()` answers undecided with `NO_IDENTITY_TIER` (no call), or, given `identity_fn` (the simulator's `geometry_identity`), a decided `tier: sim` verdict; `close()` closes the pipeline. |
| `brain/frontier.py` | `find_frontiers()`, `reachable()`, `RetryBook`, `camera_seen()`, `find_view_gaps()`: pure functions over `get_map()`'s grid (3.31). `RetryBook.fail(known=)` takes a count or a callable measured at the entry's own position; explore passes its map since 3.76, which turns on the early retry (`early_growth`, 25% more known cells around a failed place) that had never run. Since 3.77 the grid work is numpy and gives exactly the answers of the pure-Python version it replaced (frozen in `tests/frontier_reference.py`, compared by `tests/test_frontier_fast*.py`), where an order or a tie decides an answer, the old order is kept. `reach()` returns a `Reach` (the stops in BFS order, their path lengths, `steps` as a dict on demand); explore computes it once per goal choice and passes it to `find_frontiers(..., reach_map=)`, `find_view_gaps(..., reach_map=)` and the boxed-in check. Since 3.130 the map work is faster again with exactly 3.77's answers (dev's file frozen as `tests/frontier_dev.py`, compared by `tests/test_frontier_3130*.py`; board map work p90 -30 to -36%): `reach()`'s level step keeps each cell's first occurrence by a running minimum, not a sort; box dilations are windowed ORs built by doubling (equal to the old int16 running sums for r <= 90); the camera's rays in `find_view_gaps` walk 16 steps at a time and stop when blocked or once their pair has seen the patch; `_components` pairs touching runs by `searchsorted` and joins them by union to the lower root (the same labels). numpy only: scipy was measured at +22.6 MB in the brain on the board and not used. |
| `brain/choice_log.py` | 3.88 A: `GoalAsk` (one open goal choice at a time: `open()`, `pick()` from the brain's HTTP thread, `poll()` from the tick, `close()`, `end()`, `paused_s()`, `defer()` (3.288.B: a person's D-pad hold leaves the open question's timeout and paused time), `snapshot()`; one lock, nothing called out under it), `ChoiceLog` (one mission's JSON lines, each flushed and fsynced; the file made at the first record), `read_choices()` (skips a cut-off last line). |
| `brain/planner.py` | 3.307 (C8): the deliberation tier, at triggers only. `Planner.choose(now, memory, pose, candidates, blocked=, rooms_entered=)` returns the id of a current candidate its standing `Goal` (verb `search`, a place, the trigger, `why`) wants sent, or None for the rule's choice; never blocks (a call runs on an executor and is polled) and never raises on a model's failure. Triggers `mission_start`, `goal_achieved` (no candidate within `place_m`, 1.5 m, of the goal's place), `goal_impossible` (the place failed or was set aside), `stale` (`stale_s`, 90 s); `min_gap_s` (20 s) between calls, one in flight, `timeout_s` (8 s) a call, `fail_budget` (3) consecutive failures then `disabled: fail_budget`, `max_calls` (12) then `disabled: max_calls`; `close()` at the end, under a lock with `choose()`. `build_payload()` (text only, the keys pinned: `PAYLOAD_KEYS`, `CANDIDATE_KEYS`; rooms only from the robot's own map), `parse_reply()` (exactly `{"pick", "why"}`, an id offered in that call), `MockPlannerModel` (a rule over the payload; model faults `garbage`, `bad_id`, `raise` -- a hang and a slow reply are `SimExecutor` latencies, `inf` and past the deadline), `SimExecutor` (answers on the sim clock), `ThreadExecutor` (a daemon thread, timed on the clock it is given), `planner_for(mode)`. Imports no backend and no simulator. See "The planner in front of explore's goal choice" below |
| `brain/rooms.py` | `ROOM_FEATURES`, `identify_room()`. Tested, but nothing in the mission path calls it: sim frames carry a room label and real frames take the cloud's `room_guess`. |

**Which agent runs.** `control/mission_runner.py` (`MissionRunner.__init__`)
builds `ExploreAgent` for the `explore` policy and for a `tiered` mission
with `tier_search: explore` (3.80.G; that one runs
`ExploreAgent(sight_from="perception")`, below, "Explore drives a tiered
search"), else `VisionAgent` for `vision` and `tiered` (`VISION_POLICIES`) and
`ObjectSearchAgent` for `frontier`. An `explore` find's sightings come from the
frame's `detections` or, when its `vision_fn` is a `PerceptionSight` (3.227,
below, "Plain explore on real frames"), from perception. The difference
between `vision` and `tiered` is only which `vision_fn` is bound. How the
tiered `vision_fn` and its perception pipeline are built at mission start is
described once, in [mission](../mission/ENGINEERING.md) ("How a tiered
mission is built").

**One `ConstrainedAgent.step()`:** `get_camera_frame()` -> `vision_fn(frame)`
-> `_review_scene()` (arrival) -> `decide()`
-> `self.safety.check_and_execute(action, angle=turn_deg)` (a
`robot/safety.py` `SafetyController` over the gated body; `SafetyViolation`
means not executed, and so does a verb that came back `stopped_short` in
`SHORT_MOVES`, 3.34: it fell short, so five in a row is `stuck_after`) -> `StepResult`
appended to `history`.
`MissionAgent.step()` then backfills `frame["room"]` from
`_navigate.room_guess` when the frame says `unknown` (stripped and
lowercased, `unclear`/`unknown` dropped: free text, 3.76 L2), attaches the world pose
to the frame, and records observation, searched room and action in memory.

**Frontier `decide()`:** complete -> STOP; right after an executed turn ->
FORWARD; else peek right, left, centre with `get_distance()` against
`side_clearance_cm + VERB_MIN_MOVE_M*100`; with a usable pose, prefer the
first of FORWARD/RIGHT/LEFT whose lookahead bucket is unvisited, else the
first clear one; with no pose, the right-hand rule; boxed in -> the scene's
`safest_direction` through the stuck-breaker (three STOPs in a row -> RIGHT; never on a scene whose
`_navigate.target_reached` is true, the frame an arrival is found, 3.76 L2).
`sensed_scene()` says STOP when `forward_clearance()` is under
`forward_line_cm()` + `VERB_MIN_MOVE_M`: the safety layer's
`required_clearance_cm()` for the default-speed FORWARD `step()` sends, 19.5 cm
at the shipped 5 cm stop distance (3.425; `min_distance_cm` alone, 6 cm, asked
for FORWARDs the veto refused until the mission ended `blocked`).

**Tier free-frame precedence** (`TieredVision._local_scene()`). Since 3.94
it is a behavior tree (`brain/tree.py`; built by `_build_what_tree`, printed
by `describe_tree()`). It is ticked inside the who tree: every route that
answers a frame builds its scene through `_local_scene`.
* **The order of the tree** (the default; `tier_tree.what_rungs` sets it, 3.94.D).
  1. Take this frame's evidence: the local VLM's located yes is spent here
     even when a better rung wins, and the held goal is read.
  2. The rungs, a fallback, best evidence first:
     * the measured local bearing (`_rung_steer` -> `_steer_to`);
     * the local VLM's located yes (`_rung_located`);
     * the dead-reckoned bearing (`_rung_reckoned`, only if `hold_bearing`);
     * YOLOE + CLIP's uncertain candidate (`_rung_candidate`, only if
       `steer_on_candidate`);
     * the held goal (`_rung_held`; if `hold_goal`, or while a call is in
       flight);
     * `SCAN_ACTION` ("RIGHT").
  3. The spin guard, a decorator over the rungs, decided after they ran
     (py_trees ticks a decorator's child first). It replaces a turn with
     FORWARD once consecutive turning reaches `spin_guard_after * 90`
     degrees, the target is not detected (or its detected candidate is
     one a no or a probation holds, 3.91.C: `_masked`, `_on_probation()`),
     and the rung is not a bearing from this frame (`RUNGS_THIS_FRAME`).
  4. The turn's size: a bearing rung's own, else `SCAN_TURN_DEG`.
  5. The turn counted for the guard (`_note_action`). Since 3.353.C
     (the constructor's `spin_guard_measured`, on; no config key yet,
     because `config/robot.yaml` and `control/brain_config.py` were inside
     3.335's claim) a turn counts its commanded size only
     until the next frame's odometry reads it back (`_read_turn_back`):
     then it counts the change of `heading_deg` between the two frames,
     wrapped, rounded to 0.1 deg and capped at the commanded size (a
     heading that jumps on a backend restart must not fire the guard
     early), so a turn the body under-carries or never carries counts what
     it did. A turn with no usable heading at
     either end keeps its commanded size (`basis` "commanded (no odometry
     heading)", counted in `fallbacks`). The guard's number is
     `max(measured + pending, commanded / SPIN_GUARD_COMMANDED_CEILING)`
     (2.5): a body whose every turn is held still gets its FORWARD at
     1,800 deg commanded. Any non-turn, the guard firing and
     `reset_epoch()` (a mission's end) clear the counts (`_clear_turning`). The tier
     status carries `spin_guard` (`turned_deg`, `commanded_deg`,
     `bar_deg`, `basis`, `fallbacks`), and the guard's line names the
     basis. A cloud-answered turn is counted the same way but, as before,
     never replaced by the guard. On the Rover the odometry heading is the
     wheels' angle over `track * track_scrub`, so it shows the pivot scrub
     only once `track_scrub` is calibrated (3.353 C).
* **The reference.** `tests/tiered_reference.py` freezes the code the tree
  replaced. `tests/test_tier_tree.py` checks that the two make the same
  decision on 10,000 random states. A cloud turn is sized from the local
bearing when both agree on the side (`_annotate`), else it is a
`SCAN_TURN_DEG` search step. The tier never overrides the cloud's direction
on a call frame, but `MissionAgent._review_scene()` runs after the vision
step: on a synchronous call frame that satisfies arrival -- and whose arrival
the cloud then confirms, see "Arrival" below -- it rewrites the scene to
STOP and `found` (`arrived_scene()`), whatever the trigger's answer said.

**Arrival** (handoff 2026-10-02 1a). `MissionAgent._review_scene()` runs
`ArrivalCheck.observe()`; on `arrived` it calls `_confirm_identity(readout,
frame)`, which asks `arrival_confirm_fn(frame)` -- `MissionRunner` passes
`_guarded_confirm`, the policy's `confirm_arrival` under B3.2's
`vision_timeout_s`, a failure raising `VisionUnavailable` into the budget;
without a runner the agent falls back to `vision_fn.confirm_arrival`.
**3.98: in the simulator the cloud step is the sim's own geometry.**
With `sim_identity_fn` (the brain server sets it to `geometry_identity` on
the simulator's frames under `sim_arrival_confirm: geometry`),
`confirm_cloud()` first asks it (`sim_verdict()`): of the frame's `detections` within
`SIM_CONFIRM_CENTRE_DEG` (10 deg) of the centre, the nearest must be the
target (the label test `FrameReportedPipeline` uses). Its answer returns
`{"confirmed", "cloud_called": false, "tier": "sim"}` before the call cap
and the call itself (`MissionRunner._guarded_confirm` may still have waited
for a trigger's call in flight); the agent labels the step like any
confirmation (`identity_tier: sim`), and the metrics row carries
`sim_arrival_confirm`. A sim frame with no
`detections` is refused. It answers None on a frame that is not the
simulator's (`metadata.source`), which then goes to the cloud as below. A
local tier, when configured, still answers first; but a local-led arrival
(3.80.O, cloud-only) is answered by the geometry too, so a sim evaluation
that means to measure the cloud's verdict on such arrivals (3.80.O's blind
runs) sets `sim_arrival_confirm: cloud`. **3.91.D2:** where a held cloud
no would decide an arrival (`cloud_spoke()` "no", refused free, or "wait" at
a spent cap), `TieredVision.sim_over_held_no(frame)` asks the geometry
first, once, free, without starting the capped wait's clock;
`MissionRunner._guarded_confirm` returns its verdict (undecided if a Stop
landed first) and the agent's own path uses it the same way
(`brain.agent._held_no_route`). A wrong held no never overrules the sim's
ground truth at arrival; its steering mask still holds the robot off a
target the cloud wrongly refused, as on the car.
**3.143 (fix V, the user's option (a), 2026-11-03): a local no on a sim
frame is the geometry's to judge too.** With `sim_identity_fn` set:
`confirm_local()`'s no on a frame `geometry_identity` says has the target
in front becomes `{"confirmed": true, "tier": "sim", "local_overruled":
true}` (VE still asked, its `local_score` kept, `stats.local`
`no_overruled_sim` counted); a no the geometry agrees with, or cannot
judge, stays VE's own (`tier: local`). On a frame's question
(`_Question.sim`, `brain/arrival.py` `is_sim_frame()`), a local no about
perception's candidate does nothing of 3.91.C's (no memory, no re-hold of a
cloud no on its probation, no far-no end of probation, no escalation, no
`cannot_tell`) and does not reject a band crop (3.80.F): the simulator's
perception is its ground truth. `stats.local` `no` still counts VE's nos;
subtract `no_overruled_sim` for the ones that decided nothing. A local yes is
unchanged. Real frames, and `sim_arrival_confirm: cloud`, are untouched.
Why: VE judging the raycaster's render refused the true target in 5 of the
3.135 soak's 9 misses (`docs/plans/ros-alignment/3.143-soak-find-rate.md`).
Frames need their provenance: an unrendered `MockRobot` frame carries no
`metadata.source`, so a harness that wants either rule stamps it.

`TieredVision.confirm_arrival(frame)` makes one synchronous call to the
cloud (even under `async_cloud`) -- through `confirm_vision_fn` when one was
given (3.56: the brain's second client, built with the confirmation's
shorter HTTP deadline), else the triggers' `cloud_vision_fn`, resolved at
call time; `close()` drops `confirm_vision_fn`, so 3.53's late check (which
only runs after the runner has closed the policy) asks on the triggers'
client and B3.2's full deadline. Since 3.76 `close()` also marks the policy
closed, under the lock `_dispatch` takes: no trigger call is sent once it has
run, even from a frame that was in perception when Stop landed (the frame's
epoch, taken at its start, travels with the call), and no worker pool is
created again; a landed async answer annotated for its side effects is not
counted by the spin guard; a `candidate_sighting` held back by a call in
flight re-arms. Since 3.81.E `close()` also swaps the pipeline for a
released stand-in (`RELEASED_PIPELINE`, every frame `unavailable`) so the
ended mission's models can be freed; a frame already in perception finishes on
the old one. `confirm_arrival()` still works after `close()`, for 3.53;
`set_searched_rooms()` reaches both clients, and
`wait_inflight()` drains an async call still out so the runner can do that
on B3.2's timeout before the confirmation's own clock starts -- counts it in `cloud_calls`
and in `triggers["arrival_confirmation"]` (`TRIGGER_ARRIVAL`), and confirms
only on `_navigate.target_visible is True`; at `max_calls` it refuses
without calling. Not confirmed, or no confirmer on the policy: the readout
becomes `refused`, the scene is not rewritten, and `_identity_refused`
stops further calls until `observe()` stops returning `arrived`. A call
that raises gets the readout attached as `arrival_readout` and goes on to
B3.2; nothing is left on the agent. Whether the failure was the cloud being
unreachable is decided by `brain/navigate.py`'s `CloudUnavailable`, not
here (3.47; mission engineering). The
readout carries the verdict under `identity`, and every later refused frame
carries the refusing verdict too (`_refusal`), so the final status says why.
Since spec review 3 (fixes 8-10): `confirm_arrival()` first waits for an
async call still in flight and applies it (`_collect_inflight()`, whose take
of the landed call -- future, trigger, perception -- is one step under
`_collect_lock` since 3.56's follow-up, so a `wait_inflight()` thread the
runner abandoned and the tick thread can never both apply one answer; and
when the runner's wait times out it calls `abandon_inflight()`, which marks the call charged (it stays in `_inflight`, so the gate stays closed), so a call
B3.2 already counted is never collected and counted again), so one
call is in flight at a time; it returns the tier's `stats` after the call,
and on the frame that asked, the agent's `_label_confirmation()` sets the
scene's `_tier` to `cloud_called: true`, `trigger: "arrival_confirmation"`
and those stats -- so the log reads `[cloud: arrival_confirmation]` and a
mission that ends `found` publishes the call in `status.tier.stats` and its
metrics row. A refused frame's `_navigate.reasoning` is prefixed `arrival
refused -- <reason>`. A mission then ended `blocked` by `stuck_after` says it
stopped at an object the cloud did not confirm, not that the way was
obstructed (`MissionRunner.tick()`).

**Arrival through the local tier (3.80.C).** With `local_identity_fn` set
(the brain builds `brain/local_vlm.py`'s `LocalVLMClient` when
`tier_local_vlm_url` / `LOCAL_VLM_URL` is non-empty; empty, the default, is
everything above unchanged), `confirm_arrival()` is `confirm_local()` and,
only when that returns None, `confirm_cloud()` (the cloud call described
above). `confirm_local()` never raises: the client's `LocalVLMAbsent` (a
refused or dropped connection, a 503) or any other exception returns None,
so the cloud is asked on the same frame. A score >= `LOCAL_YES_AT` (0.5)
confirms; <= `local_no_below` (0.1) refuses, as the cloud's no does; a score
between, or status `unparsed`/`timeout`/`busy`/`error` (the client's own
timeout, `tier_local_timeout_s` + 2 s, comes back as `timeout`), is
`undecided`. The agent turns `undecided` into readout state `checking`
(`brain/arrival.py` `CHECKING`): not refused, asked again on the next
arrival frame. After `local_max_unable` (2) undecided answers,
`next_confirm_is_local()` is False and the next arrival frame goes to the
cloud. The agent calls the policy's `arrival_ended()` on every frame the
arrival rule does not hold; `LOCAL_RESET_FRAMES` (3) of them in a row reset
the count, fewer are the same arrival flickering. `abandon_local()` (the
runner gave up waiting) counts one unable answer, status `timeout`, and a
sequence number makes the abandoned call's late answer change nothing.
`escalations` counts arrival questions the cloud was asked after the local
tier's tries were spent. Verdicts carry `tier`
(`local`/`cloud`) and `local_called`; `_label_confirmation()` sets
`_tier.identity_tier`, keeps `cloud_called` only for a real cloud call, and
the runner's log line reads `[local: arrival_confirmation]`. `TierStats`
counts `local_calls`, `local` (`yes`, `no`, `absent`, `unable_<status>`,
`unable_band`, `unable_noscore`, `unable_runner_timeout`, `unable_not_started`: the abandoned call's thread never got as far as sending), `local_ms` and `escalations`. `close()` closes and drops the
client, so 3.53's late check is the cloud's. Since 3.272.B an arrival on
the frame of a sighting takes that sighting's score instead of a second VE
call, and a sighting on an arrival frame asks no box: [perception
engineering](../perception/ENGINEERING.md), "One VE answer per arrival frame".

**A local VLM held down while absent (3.152).** With `local_health_fn` set
(the brain passes the client's `healthy`, and `local_probe_s` from
`tier_local_probe_s`, 5 s), a `LocalVLMAbsent` from any of the three local
calls (a frame's question in `_ask_tiers`, the direction, the arrival's
`confirm_local`) is noted by `_note_local_error()` on whatever thread it
lands; any other exception, or a `timeout`/unable status, notes nothing
(the unable rule keeps a slow VE). The next frame applies it
(`_apply_local_flip()`, first thing in `__call__`), so no frame sees the
tier change under it: `_local_down` is set, `stats.local_vlm` reads `down`
with `since`, and a daemon thread (`_probe_local`, `local-vlm-probe`) calls
`local_health_fn` every `local_probe_s`, counting `probes` and
`checked_at`. While down, `local_identity_fn`, `local_sighting_fn`,
`local_direction_fn` and `local_cold_search_after` read None and
`steer_on_candidate` False (`_local_attr` properties over the configured
`_cfg_*` values), so every decision is the no-local-tier policy's: its
pace, its candidate steer, the cloud at arrival. The question that found
it absent is answered as before (the cloud about the same frame). The
first probe that returns True raises `_local_back_seen` and ends the
thread; the next frame clears `_local_down` and `stats.local_vlm` reads
`up`, and the unable counts start at 0. Every flip bumps `_local_gen`
twice, a seqlock's write: odd while `_local_down` changes, even after. A
frame's question stamps the generation it took its client in
(`_Question.local_gen`, on the frame's thread, which also applies the
flips); the direction and the arrival read their client with
`_local_read()` (generation, value, generation: an odd generation or one
that moved reads None, and the direction asks only its question's own
generation, so a flip since its question drops it). An
absence is noted only with the current generation, so a call from before
the last flip holds nothing, and none can be pending while down. Each
outage counts its own `probes`. `close()` sets `_closed`, then the probe's
stop under `_local_flip_lock`, so a flip racing it either returned or
started a probe that stop ends; it does not join the probe, whose
`/health` GET is bounded by the client's `PROBE_TIMEOUT` phases (0.2 s
connect + 0.5 s read + 0.05 s write + 0.05 s pool = `PROBE_TIMEOUT_S`,
0.8 s; httpx bounds each phase and the read per socket read, not the whole
request, so this holds for `/health`'s one small reply, not for a server
that dribbles it), and a probe that returns after `close()` records and
flips nothing. Probes start through `_start_probe()` (`_probe_thread`, a
seam for tests), which catches a start that fails (no memory for a thread),
logs it once until a start succeeds, puts it in `stats.local_vlm`
`probe_error` (cleared by a start) and leaves none; a frame that finds the
tier down with no probe alive starts one again. A frame's question re-reads its
client with `_local_read()` before asking (a frame another, abandoned one
overtook may have seen a flip), asks that client and stamps its
generation. Known limits: a frame held down by then asks nobody that frame
(a one-shot trigger is armed again); and
`close()` drops the clients outside the seqlock, so an arrival read just
before it may call a closed client; the mission has ended by then. Without
`local_health_fn` nothing is held (an absent VE is asked again every
question, as before 3.152). `stats.local_vlm` is `{"state": "off"}` with
no local tier configured, `{"state": "up", "since": None, "probes": 0}`
with one and a probe, `{"state": "unwatched"}` with one and no probe.

**Every frame's question through the local tier (3.80.D).** With
`local_sighting_fn` set (the brain sets it with `local_identity_fn`, to the
same client's `ask(frame, box=True)`), `_trigger_for()` adds two questions
and `__call__` puts every question to the local tier first:
* `uncertain_band` (`TRIGGER_BAND`): an absent frame whose best candidate's
  CLIP P is in [`local_band_low` (config `tier_local_band_low`, 0.5), the
  pipeline's `match_probability` (0.8)) on `consecutive_frames` frames in a
  row; asked once per run (`_band_asked`), armed again by any other frame.
* `out_of_vocabulary` (`TRIGGER_OOV`): `vocabulary.in_vocabulary` false and
  `_absent_streak >= consecutive_frames`; checked before `cold_search`.
* `_local_first()` is the sighting call unless `_frame_unable` has reached
  `local_max_unable`; then the question takes today's cloud path, counted in
  `frame_escalations["unable"]`, and the count starts again.
* `_ask_local_first()` asks nothing while the arrival's identity call is
  still out (`_local_inflight`, one the runner gave up on): the VLM would
  answer `busy`, counted unable, and two bought a paid call (3.76 K3); the
  question stays open, a one-shot trigger's edge armed again (`_rearm`, as
  for an unable answer). Otherwise it counts `local_triggers[trigger]` and runs
  `_ask_tiers()` on the async worker (`_dispatch(..., tier="local", job=...)`,
  so one question is in flight across both tiers; `_tier.in_flight_tier`
  says which) or inline. `_ask_tiers()` returns a `_LocalAnswer`, or -- the
  call raised (`LocalVLMAbsent` or any fault) -- counts
  `local_frame["absent"]` and `frame_escalations["absent"]` and returns the
  cloud's scene about the same frame (cloud counted with its trigger, under
  `_stats_lock`, cap checked; a Stop since dispatch returns None and pays
  nothing). A cloud scene lands as before and drops `_local_held`.

* **What the cloud said is kept (3.91 A).** Every cloud answer that
  lands, async (`_collect_inflight()`, whichever thread collects it; noted
  even if `_annotate` raises) or synchronous (`_annotate_noted()`, on the
  main path and the local-first path's cloud fallback), and every failed
  call, is summarised by `_note_cloud_answer()` into `_cloud_answers` under
  `_collect_lock`: `action` (the scene's `safest_direction`) and `reply`,
  the whole `_navigate` through `_json_safe()` (`CLOUD_TEXT_CHARS`,
  `CLOUD_FIELDS_KEPT`; `to_scene` adds the reply's own `reply_action`,
  `model_id` and, since 3.359, `usage` -- the service's token counts, for
  the mission's debrief -- there for this), the
  robot seq it was asked on (`_dispatch()`), `via_local_tier` when the cloud
  answered a local-first question; a failure as its type and HTTP status
  (`_http_status`), never its text. At most `CLOUD_ANSWERS_KEPT` (64) wait;
  older ones go, counted (`stats.cloud_answers_dropped`). Scenes never carry them: `take_cloud_answers()`
  hands each out once, to `MissionRunner._note_decision()` (a frame's first
  decision only, after its seq check -- on a body that has never numbered a
  frame they are dropped, there being no row or recorder) and to `_finish`
  before the end is visible (`final=True`: a call that landed but that no
  frame collected is noted with its verdict and NOT applied -- it runs on the
  Stop's thread before the motors stop -- and a later collect does not note
  it again; `unfiled_cloud_answers`). Known limit: a tick that has taken a
  landed call but not yet noted it when the Stop's take runs loses that note.
  `reset_epoch()` drops what was not taken. Read-only: nothing decides on it.
* `_apply_local()` (on landing; a different epoch is ignored): yes (>= `local_yes_at`,
  0.5, 3.94.D) and no (<= `local_no_below`) reset `_frame_unable` and the pacing counts
  as a landed cloud answer does. A yes whose reply has `box_frac` gives a
  bearing (`_bearing_of()`: box centre over the pipeline's `hfov_deg`, 66
  if none, plus the frame's pan, less the heading odometry measured since
  the question's `_Question.pose`), stored as a one-shot `_local_turn`
  (sized by `turn_for()`, or FORWARD inside `STEER_BAND_DEG`) and
  `_local_held = "FORWARD"`, which `_held_direction()` returns before the
  cloud's goal. A no drops both. Anything else is unable
  (`unable_<status>`, `unable_band`, `unable_noscore`): `_frame_unable` + 1
  and the question stays open -- the pacing counts are not reset, a
  candidate's edge and the band are armed again, a `mission_start` is
  asked again (`_retry_start`).
* `_local_scene()` precedence: perception's steer, then `_local_turn`
  (used once), then dead reckoning, then the held goal, then the scan; the
  spin guard skips a located turn. `_tier` adds `local_called` (the
  question asked this frame) and `local_landed` (`trigger`, `answer`,
  `score`, `bearing_deg`), and the reasoning reads `[reactive tier, local
  question: <trigger>]`.
* `TierStats` adds `local_triggers`, `local_frame`, `local_frame_calls` and
  `frame_escalations`; `cloud_calls` and `triggers` count only questions
  that reached the cloud, and `max_calls` caps only those. A local failure
  never reaches B3.2; a cloud failure after an escalation does.
* The local VLM serves one request at a time, so `confirm_local()`, on the
  local tier's turn only (`next_confirm_is_local()`), first waits for the
  LOCAL phase of a frame's question still out (`_Question.local_done`, set
  when the sighting call returns or fails) -- never for a cloud call it fell
  through to, and never applying its answer, which the tick thread does.
* A question due for the cloud is never `out_of_vocabulary` (it waits for
  `cold_search`), and an absent local tier hands an `out_of_vocabulary`
  question to the cloud only past cold_search's frame or distance bar
  (`_Question.cloud_ok`). With the call cap spent, `_local_first()` keeps
  the question local whatever the unable count. Any cloud answer resets
  `_frame_unable`, and so does a cloud failure that is not fatal (an
  explore search, `_count_cloud_error`): a cloud that gave no answer is no
  better than a spent cap (3.76 K3); `frame_escalations["unable"]` counts only a dispatch that
  went out. Per-frame latency is `local_frame_ms`, apart from the arrival's
  `local_ms`. The simulator's pipeline reads boxes in the render's 60 deg
  (`control/brain_server.py` `SIM_HFOV_DEG`).

**The local VLM's frame (3.308.B).** `tier_local_frame_640` (env
`TIER_LOCAL_FRAME_640`, **default false**) makes the client send the model an
area-preserving 640x480 copy of a larger frame (`brain/local_vlm.py`
`vlm_copy`); the policy, YOLOE + CLIP and `box_frac` keep the full frame. See
the perception spec.

**The local tiers steer (3.80.F).** Two additions, each off unless the
brain has a local tier (`local_identity_fn`):
* **The local VLM's direction** (`local_direction_fn`, the client's
  `direction`; config `tier_local_direction`, env `TIER_LOCAL_DIRECTION`,
  **default false**: criterion F4 failed, VE answered `forward` on every
  frame). On the worker, after a `SEARCH_TRIGGERS` question
  (`mission_start`, `cold_search`, `staleness`) whose sighting reply is not
  a yes, finished (`answered` or `unparsed`, not a `timeout`/`busy` still
  draining) and about a frame perception did not detect the target on,
  `_ask_direction()` asks the direction question about the same frame.
  `_Question.local_done` is set only after it, so an arrival check waits
  for the whole local phase. `_apply_direction()` on landing: a word holds
  `LEFT`/`RIGHT`/`FORWARD` in `_local_held` (`_local_held_why =
  "direction"`), closes the search question (the pacing counts reset,
  `_retry_start` cleared) and resets `_frame_unable`; an unable reply sets
  `_frame_unable` to one more than before the sighting answer (so a no plus
  an unable direction still escalates after `local_max_unable`); `absent`
  or `unsupported` (a service without the route: 404) change nothing. A
  later sighting no keeps a held direction (it drops only a located
  FORWARD); a yes drops it; a cloud answer drops either. Counted in
  `local_direction` (`left`, `right`, `forward`, `unable_<status>`,
  `absent`, `unsupported`) and `local_direction_ms`.
* **YOLOE + CLIP's uncertain candidate** (`steer_on_candidate`; config
  `tier_steer_on_candidate`, env `TIER_STEER_ON_CANDIDATE`, default true
  since F5). `_steer_to_candidate()`: an absent frame, camera centred, whose
  strongest crop (by probability: an absent `Perception` has no `best`) has
  P in [`local_band_low`, `match_probability`) and a bearing turns toward
  it as `_steer_to()` does (FORWARD within `STEER_BAND_DEG`). A local no
  about a frame that had such a crop (`_Question.band`) sets
  `_candidate_rejected` until the band run breaks. It never anchors dead
  reckoning and never feeds the arrival rule. Counted in
  `candidate_steers`. The simulator's pipeline has no sub-gate crops, so
  it never acts there.
* `_local_scene()` precedence is now: perception's steer, `_local_turn`,
  dead reckoning, the candidate, the held goal (the local VLM's, else the
  cloud's), the scan; the spin guard skips a candidate turn.

**A no about a candidate, remembered (3.91.C).** On by default
(`remember_no`; config `tier_remember_no`). `_track_candidate()` runs on
every frame before the trees: it numbers candidate runs (`_episode`: a run
of `detected` frames, broken by `REJECT_LOST_FRAMES` (3) `absent` ones;
`unavailable` frames and absent frames holding a crop at the band's P
(`_band_crop`) do not count), releases a remembered no whose
candidate changed, and sets `_masked` when this frame is `detected` while a
no is held.
* **What is remembered** (`_reject`; `_rejection` = by, episode, the
  landing frame's stamp and the body's pose as it lands): a decided local `no` about a frame
  perception called `detected` (`_Question.detected`) whose best box covered
  `no_box_range` (0.15-0.95) of the frame (`Perception.box_share`, from the
  pipeline's `image_size`; None, as in the simulator, counts), and a cloud
  `target_visible: false` about such a frame, by any trigger, sync or async
  (`_learn_from_cloud`, with the pose and episode of the dispatch,
  `_inflight_ask`). A no about a run that has already ended, or has 3
  absent frames behind it (a late answer), is not remembered, with or
  without odometry. A cloud reply the service could not parse
  (`_navigate.unparsed`, set by `to_scene` when `/navigate` sent `_raw`) is
  no answer. **The tiers' order** (`TIER_RANK`, the user, 2026-10-24:
  perception < local VLM < cloud; only `robot/safety.py` overrides them, and
  it stays outside the trees: `HARD_RULES`, `describe_hard_rules()`): each
  held no carries `rank`, the highest tier behind it (a local no replacing
  the cloud's probation keeps the cloud's rank); a local no is not
  remembered about a run the cloud said yes about (`_cloud_yes_episode`,
  cleared by a later cloud no about the run) nor over the cloud's own no.
  Outside `brain/tiered.py` the order reaches two readers: **explore**
  (`candidate_refused(scene)`, from `_tier.candidate_refused`: a frame whose
  detected candidate is held or on probation is no sighting and no close-in)
  and **the arrival** (`TieredVision.cloud_spoke()`, read by
  `MissionRunner._guarded_confirm` -- the agent's `vision_fn` is the runner's
  wrapper, so the agent's own check works only outside a runner: "no" while
  the cloud's OWN no about the run in view is held and this frame's
  perception shows it (not a no outliving its run with odometry, nor a local
  no renewed at the cloud's rank), and the arrival is refused without a
  call; then, the cap spent, "wait" while any cloud-ranked no is held (the
  arrival undecided until it is released: refusing would drop the place, and
  the local VLM may not overrule it -- but for at most `reject_hold_s` from
  the first wait on that no, since with odometry only a move or turn releases
  it and the wait holds the body still; then as with nothing held, the user's
  choice 2026-10-26: the local tier, except that an arrival the local VLM led,
  or one with no local VLM, goes to the spent cloud and is refused, as on
  `dev`) or None; "ask" for any other cloud-ranked no,
  after a cloud yes about this run, or during its probation, and the identity check is the cloud's alone, 3.80.O's path,
  offline ending `arrived_unconfirmed`; None with `remember_no` off or the cap
  spent, local first as before). The arrival's own cloud answer is
  remembered like any other (`confirm_cloud` -> `_learn_from_cloud`, about
  the perception, pose and run taken when it asked, and not at all once the
  mission moved on). A
  remembered no ends probation and settles a disagreement. The state is under `_reject_lock`:
  `wait_inflight()` can apply an answer on the runner's abandoned thread
  while a tick tracks the candidate.
* **While it is held,** a masked frame (`_remask`, again after an answer
  applied on the frame's own tick): no steer (`_rung_steer` says why; the
  uncertain-candidate rung is off too),
  no trigger and no count toward cold search, staleness or the frame vote
  (`_tr_rejected` clears the vote's window, `_who_no_trigger`), and the spin guard counts it as a
  frame without the target. The held goal or the scan drives; a dead-reckoned
  anchor is dropped.
* **Released** (`_release`, counted in `stats.releases`): with odometry,
  after `reject_move_m` (0.5) or `reject_turn_deg` (30) from the pose
  where the no landed (not the asked frame's: an approach during an async
  call would release it at once); without, when a new episode begins (`lost`) or after
  `reject_hold_s` (20 s: `_held_s`, on the frames' `captured_at` when the
  no and this frame are both stamped, else the monotonic clock, never one
  against the other: `timeout`); and by a yes of the no's rank or higher
  (`_on_yes(by, episode)`: a local yes lifts a local no, only a cloud claim
  lifts the cloud's; an outranked local yes steers nothing, its box
  included, even when perception saw nothing -- nothing then says the box is
  not the refused object). A yes about a run that has ended (a late or
  abandoned answer) lifts nothing, but still steers unless a higher tier's
  answer stands (with `remember_no` off, as on `dev`). A release other than a yes arms the candidate
  edge again.
* **Probation** (amendments 3-4): a release by `lost` or `timeout` sets
  `_probation`, with `_probation_by` the released no's rank -- the candidate is asked about as usual but not steered at
  (nor its band crops). It covers the candidate run it began in only (the
  user, 2026-10-24): lost again for 3 frames with no answer, it ends. A
  `timeout` while the candidate is already out of view puts its next run on
  probation instead (the run it comes back in). Also
  ended by a yes of its rank or higher (a local yes on the cloud's probation
  is a disagreement: the cloud is asked), by a local no about a box under
  `no_box_range`'s low end when the probation is the local tier's (the far
  view; a fabric-only no keeps it), by a new remembered no, or by the call
  cap when no tier that may lift it can answer (no local tier, an absent
  one, or the cloud's probation).
* **The disagreement question** (`TRIGGER_DISAGREE`, `_tr_disagree`, after
  the candidate edge; option (a), the user, 2026-10-24): a local no whose
  box was out of range (`cannot_tell`) leaves the steer alone and marks the
  run for the cloud (`_escalate_episode`), as does a local yes on the
  cloud's probation -- but a cannot-tell no ON the cloud's probation agrees
  with it and renews the cloud's no free (held at the cloud's rank, it
  outlives the object's next loss); once perception confirms the same run (any P that
  passed the gate; off with `remember_no`), the cloud
  is asked once per run and release (`_disagree_key` = the episode and
  `_release_gen`: a no released into the cloud's probation can be asked about
  again in the same run) -- never the local tier (`_who_choose_local`), counted in
  `frame_escalations["disagreement"]`, re-armed if a call is in flight. A
  failure it returns is never raised for B3.2 (sync or async): it counts in
  `stats.cloud_errors`, and an offline local-first mission searches on. A
  call that HANGS into the arrival is still charged by the runner's wait
  (`wait_inflight` under B3.2's timeout), as any call in flight is, and then
  not counted again.
* Readouts: `_tier.rejected` (by, episode, age) and `_tier.probation`;
  `stats.rejections`, `releases`, `cannot_tell`, `masked_frames` (none of
  them move with `remember_no` off). `/health` carries `tier_remember_no`;
  each mission's metrics row carries all five knobs.

**What the hysteresis does and does not gate.** `consecutive_frames` is
read only in `_trigger_for()`. `_steer_to()` returns a direction for any
frame whose `status` is `detected` with a bearing, with no streak, so one
detected frame steers. On a free frame the steer outranks the held cloud goal.
Under `async_cloud` (shipped) every frame's scene is a local one and a landed
cloud answer only replaces `_last_cloud_scene`. A cloud `not_visible`
therefore never overrides a local sighting by itself -- since 3.91.C it
is remembered, and the candidate is not steered at until it changes (above).
Synchronously, only the call
frame uses the cloud's direction. Checked 2026-10-02 with a fake pipeline and
a cloud that always answers `not_visible`: a lone `detected` frame after four
`absent` returned FORWARD with no trigger; in sync mode the
`candidate_sighting` frame returned the cloud's LEFT and the next free frame
was FORWARD again.

**Triggers** (`_trigger_for`): first frame -> `mission_start` (and seeds the
edge detector); `unavailable` -> nothing, clears the run; confirmed edge into
`detected` -> `candidate_sighting` (a sighting held back by a call in flight
fires once it lands, 3.76); every pacing count below runs from when the
last answer LANDED, not from when it was asked (3.76: a slow call used to
leave a bar already passed, and a second call went out back to back);
`absent` frames since then >= cold-search bar (a `detected` frame does not
reset the count), or
distance since last call >= `cold_search_after_cm` -> `cold_search`; frames
since last call >= `stale_after` -> `staleness`. `max_calls` caps the total,
the arrival confirmation included (its own key in `stats.triggers`,
`arrival_confirmation`; see "Arrival").

Since 3.94.B the triggers are a behavior tree (`_build_when_tree`,
printed by `describe_when_tree()`).
* **First,** the frame vote is tallied.
* **Then the first of these that fires:**
  * the opening question;
  * an `unavailable` frame (no trigger; it clears the runs);
  * the opening question again;
  * a frame of a rejected candidate (no trigger; 3.91.C);
  * this frame's evidence (the band run, the status run, the confirmed
    edge), followed by the events, in order:
    * local tracking;
    * `candidate_sighting`;
    * `disagreement` (3.91.C);
    * (no trigger) the absent edge, which only moves `_last_confirmed`;
    * for an `absent` frame, the absent count, then the band,
      out-of-vocabulary, and cold search by frames, then by metres;
    * `staleness`;
    * none.

`tests/tiered_reference.py` freezes the code it replaced, and
`tests/test_tier_tree.py` checks the two give the same trigger and state
on 10,000 random sequences of 1, 3 or 8 frames, with the dispatch path's changes
between frames.

**Who answers** (`__call__`, since 3.94.C a tree: `_build_who_tree`,
printed by `describe_who_tree()`).
* No trigger: no question (`_since_call` counts on).
* Otherwise an edge held back by a call in flight is re-armed, and the
  local tier is chosen unless it has been unable `local_max_unable` times
  in a row. Then the first of these answers:
  * the call cap (only with no local tier to ask);
  * one call at a time;
  * the mission ended (closed, or the epoch moved while the frame was in
    perception);
  * the local tier (`_ask_local_first`);
  * the cloud, sync or dispatched.

The plumbing stays in `TieredVision`: the worker, the epoch, `close()`'s
races and the stats.

**The tree from config (3.94.D).** `TieredVision(tree=...)` takes
`brain.tier_tree`. Its rungs and absent events are built in the configured
order, and its numbers replace the module constants inside the policy:
`self.steer_band_deg`, `self.scan_turn_deg`, `_turn_for`'s bounds and
`self.local_yes_at`. The module's `STEER_BAND_DEG`, `SCAN_TURN_DEG`,
`turn_for` and `LOCAL_YES_AT` stay the shared defaults. `TREE_DEFAULTS`
equals `control/brain_config.py`'s `TIER_TREE_DEFAULTS` (a test checks).

## Interfaces

**Scene** (every `vision_fn` returns this; `brain/vision.py` defined it):

| Key | Values |
|---|---|
| `obstacles_ahead` | list of str |
| `free_space` | `none` / `some` / `clear`, or `unknown` (a prompt variant that did not ask; every tier free frame) |
| `doorway_visible` | always False today |
| `important_objects` | list; this is what marks memory `found`. Under `vision` the target appears here only when the cloud answers `target_reached` (`brain/navigate.py` `to_scene()`) or `arrived_scene()` fires. Under `tiered` with `tier_async_cloud: true` (shipped) only `arrived_scene()` puts it here: `_collect_inflight()` stores a landed cloud scene in `_last_cloud_scene` and every returned scene is `_local_scene()`, with `important_objects: []` and `target_reached: False`. Synchronously, the call frame returns the annotated cloud scene, so its `target_reached` can end the mission too. Checked 2026-10-02 with a fake pipeline (always `absent`) and a cloud that always answers `target_reached` with the target named: over 20 frames and 5 calls, async put the target here on 0 frames, sync on 5 (every call frame). Under `frontier` `sensed_scene()` copies the frame's `objects_visible`, so the target is `found` on first sight |
| `safest_direction` | `FORWARD` `LEFT` `RIGHT` `REVERSE` `STOP` (`LOOK_*` from the explorer); anything else becomes STOP |
| `turn_deg` | optional int, the size of a LEFT/RIGHT; absent means the executor's default 90 |
| `_navigate` | `target_visible`, `target_direction` (`left`/`center`/`right`/`not_visible`/`unknown`), `target_reached`, `obstacle_ahead` (None = not asked), `room_guess`, `distance_estimate`, `reasoning` |
| `_perception` | `Perception.as_dict()` (perception domain) |
| `_tier` | `cloud_called`, `trigger`, `cloud_landed`, `models`, `corroboration`, `in_flight`, `in_flight_tier`, `local_called`, `local_landed`, `holding`, `rejected`, `probation`, `candidate_refused`, `vocabulary`, `pacing`, `stats` (`frames`, `cloud_calls`, `frames_per_call`, `triggers`, `perception`, `claims`, `corroborated`, `verdicts`, `cloud_ms`, `perception_ms`, and the rest of `TierStats.as_dict()`: `local_*`, `escalations`, `frame_escalations`, `rejections`, `releases`, `cannot_tell`, `masked_frames`, `cloud_errors`, `frames_skipped`, `vote`, ...; the sync call frame's `_tier` has no `in_flight*`, `local_*` or `rejected`/`probation` keys) |
| `_arrival` | `state` (`arrived`/`approaching`/`not_judged`/`refused`/`checking`), `streak`, `reason`, `bearing_deg`, `range_m`, `radius_m`, `source` (`perception`/`local`, on a judged frame), and on an arrival `identity` (`confirmed`, `cloud_called`, `reason`, `cloud_reasoning`; with the tiers, also `tier`, `local_called`, `local_status`, `local_score`, `undecided`, `verdict_s`). `observe()` checks detection before the scan, so a frame without a detection reads `approaching` ("target not detected") even with no scan; `not_judged` needs a detection plus a panned camera or an unusable scan, or a policy with no `_perception` at all |

**Frame keys the policy reads:** `image_base64`, `media_type`, `room`,
`objects_visible` (explorer), `detections` (sim only, via the perception
pipeline), `pan_deg`, `metadata.seq`, and `odometry` (attached by the
runner: `usable`, `distance_m`, `heading_deg`).

**Signatures:**
`vision_fn_for(target_object, vision_url=None, secret=None, timeout_s=60.0, client=None, model_id=None, prompt_variant=None)`;
`TieredVision(pipeline, cloud_vision_fn, *, consecutive_frames=2, sighting_span_s=0.25, frame_vote=None, cold_search_after=6, cold_search_after_cm=None, stale_after=8, max_calls=None, corroboration_bar=0.5, oov_cold_search_after=None, local_cold_search_after=None, async_cloud=False, hold_goal=True, steer_on_sight=True, spin_guard_after=8, spin_guard_measured=True, hold_bearing=False, hold_bearing_max_m=1.0, confirm_vision_fn=None, sim_identity_fn=None, local_identity_fn=None, local_no_below=0.1, local_max_unable=2, local_sighting_fn=None, local_band_low=0.5, local_direction_fn=None, steer_on_candidate=False, cloud_errors_fatal=True, tree=None, remember_no=True, reject_hold_s=20.0, reject_move_m=0.5, reject_turn_deg=30.0, no_box_range=(0.15, 0.95), local_health_fn=None, local_probe_s=5.0)`
with `close()`, `reset_epoch()`, `set_searched_rooms()`, `confirm_arrival(frame, local_ok=True) -> {confirmed, cloud_called, reason, cloud_reasoning, stats}` (3.80.C/O: `local_ok=False` skips the local VLM; `MissionRunner` calls its halves `confirm_local(frame, call_id=None)` and `confirm_cloud(frame, guarded=False)` itself, each with its own deadline; an undecided answer carries `undecided`);
`ArrivalCheck(radius_m=0.40, centre_deg=3.0, frames=2, clock=None, local_fresh_s=3.0, span_s=0.25)`;
`MissionAgent(robot, memory, side_clearance_cm=30.0, world=None, arrival_confirm_fn=None, **kwargs)` (the keywords go to `ConstrainedAgent(robot, min_distance_cm=20.0, vision_fn=None, max_consecutive_stops=3)`).

## Parameters and configuration

**Tier keys** (`brain:` block of `config/robot.yaml`, read by
`control/brain_config.py`, passed by `control/brain_server.py`
`_tiered_vision_fn()`):

| Key | Shipped | Unit | Why |
|---|---|---|---|
| `tier_consecutive_frames` | 2 | frames | 6.1: 1 frame gives 2.8x fewer calls than frames, 2 gives 4.1x, 3 gives 4.5x for a frame of lag |
| `tier_sighting_span_s` | 0.25 | seconds | 3.90 A: when frames carry `captured_at` (the car's camera stream, the phone), that run must also span this -- today's two frames at the 0.25 s tick -- so a faster camera does not shorten it (R1c). 0: counted only. Unstamped (sim) frames are counted only |
| `tier_frame_vote` | `off` | `off`, `2of3`, `3of5` | 3.90 E: `candidate_sighting` on k detected of the last n frames perception took, all inside n x 0.25 s when stamped, instead of `tier_consecutive_frames` in a row. A frame read twice (same seq) votes once. Per mission `frame_vote` on `/mission/start` overrides. A switch for comparing walks; adoption waits on 3.90 C's Rover data. Status: `tier.stats.vote`, and `frames_skipped` (gaps in the robot's frame seq: frames perception never took) |
| `tier_cold_search_after` | 6 | absent frames | measured 2026-09-12 with async on: 2, 3, 4 and 6 all covered 14 of 15 visible spans; 2 cost 41 more calls; env `TIER_COLD_SEARCH_AFTER` (3.80.P). A cloud-only mission's pace |
| `tier_local_cold_search_after` | 1 | absent frames | 3.80.P: the pace while the local VLM tier takes the question (its questions are free); a question the cloud answers -- the local tier absent, or unable `tier_local_max_unable` times -- still waits `tier_cold_search_after`'s bar (`TieredVision._cloud_cold_search_bar`), so a dead VLM never brings this pace to the paid cloud; the Jetson at pace 1: perception p90 171 ms, `MemAvailable` min 823 MB, 0 OOM; env `TIER_LOCAL_COLD_SEARCH_AFTER` |
| `tier_local_no_below` | 0.1 | local score, in [0, 0.5) | 3.80 (approved by the user 2026-10-14): a local identity score at or below this refuses the arrival as the cloud's no does; at or above `LOCAL_YES_AT` (0.5) confirms; between, or no score, is unable, and `tier_local_max_unable` of those in one arrival hand it to the cloud. Read by `control/brain_server.py` `_tiered_vision_fn()` as `local_no_below` (code default `DEFAULT_LOCAL_NO_BELOW`, `brain/tiered.py`; refused at load outside [0, 0.5)). Only matters with `tier_local_vlm_url` set; see "Arrival through the local tier" |
| `tier_cold_search_after_cm` | 0 (off) | cm | needs odometry; no real-pixels backend has it yet |
| `tier_async_cloud` | true | -- | 2026-09-12 (`evaluations/gpu/pacing/`): 14 of 15 spans looked at vs 12, 94 calls vs 100, worst latency 2 frames vs 4. The class default is False |
| `tier_hold_goal` | true | -- | Phase F: on five rig walks the per-frame scan outvoted the cloud 5:1 |
| `tier_steer_on_sight` | true | -- | Phase G: 28 RIGHT / 4 FORWARD on 37 locally-detected frames before it |
| `tier_spin_guard_after` | 8 | quarter turns (x 90 degrees) | 720 degrees; counted in degrees since R1c (84.5% -> 98.3-98.6% arrival at 90% detection, starter house, 2026-09-25) |
| `tier_tree` | `{}`: today's values (`TIER_TREE_DEFAULTS`) | a mapping | 3.94.D: `what_rungs` (the steering rungs' order; `scan` last; only `reckoned`, `candidate`, `held` may be left out), `absent_events` (the order of `band`, `oov`, `cold_frames`, `cold_metres`; any may be left out), `steer_band_deg` 3.0 (at most the arrival's `ARRIVAL_CENTRE_DEG`, or the robot stops turning toward a target the arrival never counts centred), `min_turn_deg` 5 and `max_turn_deg` 90 (whole, at most 90), `scan_turn_deg` 45 (whole, inside the bounds), `local_yes_at` 0.5 (frame questions only; the arrival keeps `LOCAL_YES_AT`). Under `tier_search: explore` the band and bounds keep their defaults, because explore steers with the module's. Validated in `load_brain_config`, and the policy checks its names itself. An unknown key is refused, including any naming who-to-ask's order, when-to-ask's head or the arrival. The metrics row carries it as one compact JSON string |
| `tier_remember_no` | true | -- | 3.91.C (the user, 2026-10-23): a no about a detected candidate is remembered; B6: perception steered at a bag Qwen refused on 54 of 54 frames. Replay (amendment 2-3): taupe walk reversals 16 -> 0 cloud only, steers after the first no 53 -> 0 |
| `tier_reject_hold_s` | 20.0 | s | without odometry, how long a no holds while the candidate stays in view; the proposal's number |
| `tier_reject_move_m` | 0.5 | m | with odometry, the travel that makes it a new candidate |
| `tier_reject_turn_deg` | 30.0 | degrees | with odometry, the turn that makes it a new candidate |
| `tier_no_box_range` | [0.15, 0.95] | share of the frame | a local no outside it cannot tell: B5's 1.0 m hold is 11%, fabric at 0.3 m 99% |
| `tier_hold_bearing` | false | -- | P25: off until an A/B shows it helps |
| `tier_hold_bearing_max_m` | 1.0 | m | a starting value, not derived |
| `tier_stale_after` | 8 | frames | 6.1's figure; contributed 5.7% of triggers there |
| `tier_max_calls` | 0 (no cap) | calls | `max_steps` bounds the mission |
| `tier_search` | `cloud` | -- | 3.80.G: `explore` = explore's nav2 goals choose where to search; env `TIER_SEARCH` |
| `explore_sight` | `auto` | -- | 3.227: a plain explore find's sightings; `auto` = the frame's detections on a simulated camera, `PerceptionSight` on any other; `perception` = `PerceptionSight` everywhere (`FrameReportedPipeline` in the simulator); env `EXPLORE_SIGHT` |
| `sim_arrival_confirm` | `geometry` | -- | 3.98 (the user, 2026-10-24): on the simulator's frames (`_frames_are_simulated()`), the arrival's cloud step is `brain/arrival.py` `geometry_identity()` (no call); `cloud` keeps the paid call. Real frames always ask; env `SIM_ARRIVAL_CONFIRM` |

`oov_cold_search_after` exists on `TieredVision` but has no config key.
`tier_corroboration_bar` is also passed to `TieredVision`; it changes no
decision, and its value and evidence are kept in one place,
[perception](../perception/ENGINEERING.md).

**Other `brain:` keys the policy's code reads.** Their rows of record, with
the reason for each value, are in [mission](../mission/ENGINEERING.md)'s
configuration table; this is what each does to the policy.

| Key | Default | Reader | Effect on the policy |
|---|---|---|---|
| `navigate_model_id`, `navigate_prompt_variant` | `""` (no preference) | `control/brain_server.py`'s runner factory, into `vision_fn_for(model_id=, prompt_variant=)` | the model and the wording every `/navigate` call of the mission asks for, the triggers' client and the arrival confirmation's alike. Empty: the field is left out of the request and the vision service's default applies. A start's `model_id` / `prompt_variant` overrides the key; either is checked against the service's allow-list before the mission starts (`_validate_navigate_choices()`). Env `NAVIGATE_MODEL_ID`, `NAVIGATE_PROMPT_VARIANT` |
| `arrival_confirm_timeout_s` | 8.0 s | `control/brain_server.py` (the HTTP timeout of `confirm_vision_fn`, the lower of it and `vision_timeout_s`); `MissionRunner` (the confirmation's deadline, clamped the same way) | how long the arrival's cloud identity call may take before it counts as a failure ("Arrival", above; 3.56) |
| `explore_choice_dir` | `recordings/explore-choices` | `control/brain_server.py`: `runner.choice_log = ChoiceLog(<dir>/<mission id>.jsonl)`, only for a mission with ask mode on | where `brain/choice_log.py` writes an asked mission's choices ("Explore asks a person", below). Must name a directory; env `EXPLORE_CHOICE_DIR` |

**Keys the policy's code does not read,** each owned by the spec named:
`max_vision_failures` (B3.2's budget, which the policy's raised cloud
failures spend), `find_room_label_max_calls`, `room_label_mode`,
`room_label_source`, `intervention_dir` and `inventory_edge_gate`:
[mission](../mission/ENGINEERING.md); `watch_list` (the mission's inventory
report; no policy reads it) and `perception_detector`:
[perception](../perception/ENGINEERING.md) (`watch_list`'s row is in
mission's table).

**Constants:**

| Constant | Value | Where | Why |
|---|---|---|---|
| `ALLOWED_ACTIONS` | 7 actions | `brain/agent.py` | the constrained set |
| `FRONTIER_LOOKAHEAD_M` | 0.30 | `brain/agent.py` | one nominal move |
| `DEFAULT_VISIT_BUCKET_M` | 0.30 | `brain/agent.py` | fallback when the map gives no `resolution_m` |
| `_PIVOT_DEG` | 90 | `brain/agent.py` | the prediction must match the default turn actually issued |
| `SCENE_CLEAR_CM` | 90 | `brain/agent.py` | descriptive "some" vs "clear" boundary; three sim cells |
| `max_consecutive_stops` | 3 | `ConstrainedAgent` | stuck-breaker |
| `side_clearance_cm` | 30.0 | `MissionAgent` | peek threshold (plus `VERB_MIN_MOVE_M` 0.01 m from `robot/safety.py`) |
| `DEFAULT_TIMEOUT_S` | 60.0 | `brain/navigate.py` | library default; a mission passes `vision_timeout_s` (20) |
| `DISTANCE_ESTIMATES` | 4 values | `brain/navigate.py` | mirrors the service's allow-list |
| `SCAN_ACTION` | `RIGHT` | `brain/tiered.py` | one direction makes oscillation obvious in logs |
| `CENTER_BAND_DEG` | 10.0 | `brain/tiered.py` | reporting vocabulary, matches `/navigate` |
| `STEER_BAND_DEG` | 3.0 | `brain/tiered.py` | R1b: all 28 blocked search runs had driven 5-6 degrees off the door line |
| `MIN_TURN_DEG`, `MAX_TURN_DEG` | 5, 90 | `brain/tiered.py` | floor stops a zero turn; ceiling re-measures behind targets |
| `SCAN_TURN_DEG` | 45 | `brain/tiered.py` | R1b: under the 60-degree sim and 66-degree camera field of view; 86% -> 100% of search starts found |
| `TierStats.MAX_SAMPLES` | 500 | `brain/tiered.py` | bounds the status payload. Since 3.76 a reservoir: a uniform sample of the whole mission (seeded), not its first 500; `n` and `max` are the true count and maximum |
| `ARRIVAL_RADIUS_M` | 0.40 | `brain/arrival.py` | the scan reads 0.465 m one move out and 0.165 m at the collar |
| `ARRIVAL_CENTRE_DEG` | 3.0 | `brain/arrival.py` | duplicates `STEER_BAND_DEG`; a test pins them equal |
| `ARRIVAL_FRAMES` | 2 | `brain/arrival.py` | one bad frame never ends a mission |
| `ARRIVAL_SPAN_S` | 0.25 s | `brain/arrival.py` | 3.90 A: with stamped frames the `ARRIVAL_FRAMES` run must also span this, at any frame rate. `run_spans()` (shared with the tier's `candidate_sighting`) allows `SPAN_SLACK_S` 0.05 s short of it, at most a fifth of the span: a 30 fps camera read at the 0.25 s tick gives stamps 0.217-0.283 s apart. A negative span (the wall clock stepped back) counts as unstamped |
| `ARRIVAL_BEAM_HALF_DEG` | 2 | `brain/arrival.py` | median of 5 beams; the first version used the nearest and declared `found` 95 cm out |
| `ARRIVAL_EDGE_M` | 0.10 | `brain/arrival.py` | 3.32: a jamb window is refused |

**Explore constants** (`brain/explore.py`, `brain/frontier.py`):

| Name | Value | Where | Why |
|---|---|---|---|
| `leave_clearance_m(min_distance_cm, length_m)` | half the body's footprint length (`GET /body`, Y8) + `min_distance_cm` = 0.1765 m at the shipped 5 cm stop distance (3.370; 4 map cells of 5 cm), 0.3265 m at 20 cm (7 cells) | `brain/explore.py`, passed as `clearance_m` to `find_frontiers()` and `find_view_gaps()` | 3.45: room to drive away from the goal at any heading. `evaluations/slam-345/goal_sweep.py`: 36% of chosen goals leavable at 0.22 m, 52% at 0.30 m, 98% at 0.3265 m; not re-measured at 0.1765 m |
| `VIEW_REUSE_DEG` | 30 deg (`CAMERA_FOV_DEG` / 2) | `brain/explore.py`, `_view_allowed()` | 3.180.A amendment 2: from a view goal's spot (within `retry.radius_m`) a new look is refused when it faces within this angle of the way that look faced, measured from the new goal or from that spot |
| `VIEW_BEARING_MIN_M` | 0.3 m | `brain/explore.py`, `_view_allowed()` | Amendment 2: a bearing whose target lies closer than this to its origin is not compared (its direction is noise); an earlier look whose own target was that close is left out of the direction test altogether |
| `VIEW_REUSE_BUDGET` | 4 | `brain/explore.py`, `_view_allowed()` | Amendment 2: reuses a mission may make; under A6's 6, and the most S7's three traced finds needed (1, 1, 4). "Each spot takes one" is counted around the NEW goal: two earlier view goals within `retry.radius_m` of it refuse it (even two first uses), and a chain of goals each within the radius of only the last is bounded by this budget alone. A reuse is counted when sent, so one nav2 aborts still spends it |
| `goal_clearance_m(footprint)` | the body's half-diagonal + `GOAL_MARGIN_M` (0.04 m), up to the cm: 0.22 m on the Rover (3.316: derived, was the constant `GOAL_CLEARANCE_M`) | `brain/frontier.py`; explore's approach band (`_band_point`) passes the body's (`GET /body`) | 3.31's default: the half-diagonal plus sized as a margin over nav2's old 0.12 m inflation; since 3.67's 0.35 m it sits inside the inflation band at a cost nav2 still plans to (about 149 of 252, below inscribed). Still what explore's approach band (`_band_point`) keeps; the boxed-in count and every goal's reach use `leave_clearance_m` (3.45 review), not this |
| `pass_clearance_m(footprint)` | the body's half-width + `PASS_MARGIN_M` (0.03 m), up to the cm: 0.15 m on the Rover (3.316: derived, was `PASS_CLEARANCE_M`) | `brain/frontier.py`; explore passes `ExploreAgent.pass_m` (its body's) as `pass_m` to every `reach`/`reachable`/`find_frontiers`/`find_view_gaps` call | room to pass through (the den's 0.6 m door). No default: `reach`/`reachable` take both clearances, `find_frontiers`/`find_view_gaps` their `clearance_m` and either a `reach_map` (which records its `pass_need`, refused for another pass clearance) or `pass_m` (a ValueError without); tests pass the Rover's from `tests/rover_geometry.py` (brain/ may not import robot.body). `tests/test_body_outline_3316.py` checks every call in `brain/`, `control/`, `robot/`, `world/` passes them |
| `small_room_clearance_m(footprint)` | the body's half-diagonal + `SMALL_ROOM_BODY_GAP_M` (0.01 m) + `SMALL_ROOM_MARGIN_M` (0.07 m), DOWN to the cm: 0.25 m on the Rover, 0.28 m on `tests/fixtures/bodies/large` (3.325: derived, was the constant `SMALL_ROOM_CLEARANCE_M`) | `brain/explore.py`; `ExploreAgent.small_room_m` passes it as `clearance_m` to `_small_room_goal()`'s reach | 3.173 A3: a centre that keeps the half-diagonal + 0.01 m touches nothing at any heading; B's 0.07 m margin was fitted to one house's laundry and pantry on SLAM's map (not a body fact). A body whose value is not below `leave_clearance_m` gets no small-room goal (`small_room_m` None, a WARNING once): such a goal could stand nowhere a goal stop cannot; nor, on a map whose cells give both the same whole-cell need (`reach` counts `ceil(clearance / res)`), is the cut run (a WARNING once, review). `SMALL_ROOMS` (True) switches the goal off, as the 3.173.B sweeps do. **At the shipped 5 cm stop distance the goal is off for every body** (3.423, `tests/test_body_outline_3325.py`): its clearance is over the half-diagonal + 0.07 m, the goal clearance the half-length + 0.05 m. The Rover needs a stop distance over 12.35 cm |
| `MIN_FRONTIER_M` | 0.25 m | `brain/frontier.py` `find_frontiers(min_size_m=)` | a frontier shorter (its cells x the resolution) is a sliver of unknown, not worth a goal. Not the body's (3.325): it measures an edge of the unseen, not a gap the body passes; whether the body fits through is `reach(..., pass_m)`'s question (3.316) |
| `GOAL_TIMEOUT_S` | 120 s | `brain/explore.py` | a goal nav2 never finishes is failed |
| `VETO_STALL_S` | 3.0 s | `brain/explore.py` | 3.245: a live goal whose `GET /world/goal` reply carries a `vetoed` run of at least `VETO_STALL_S` (the robot server's safety refusing nav2's twists, [control API](../control-api/ENGINEERING.md)), with no `STALL_M` of progress since the run began (`now - age_s - for_s`, never before the goal's own send) or the robot last moved, ends `stalled` at once and takes `STALL_S`'s path (cancel, wedge, escape); the event `veto_stall` and the stall's line name the refusal's source. A new run (its start moved by more than `VETO_RESTART_S` = 0.75 s) starts the check again; no `vetoed`, an unreadable `for_s` or an unusable pose decides nothing, so a server without it gives 3.83's behaviour exactly. The test day's Rover sat against a stair for 20 s per goal (3.239 finding 3). 3.260: nav2 pressing a confirmed drop edge while it turns now reads as `vetoed` (`source: drop_edge`), so such a goal also ends here, not at `STALL_S` (3.249.C: 20 s, 412 refusals). 3.260.D: and pressing a wall while it turns (`depth_grid`, `scan_footprint`, `floor_band`; 3.252 P: 39 presses of up to 20.7 s). |
| `EDGE_PRESS_S`, `EDGE_PRESS_ON_S`, `EDGE_RECENT_S`, `EDGE_RETRY_FROM_M`, `EDGE_RETRY_FROM_END` | **None (off)**, 1.0 s, 2.0 s, 1.0 m, False | `brain/explore.py`, `_note_edge_press()`, `_edge_set_aside()` | 3.260.E and 3.260.F, **off by default** (the orchestrator, approved by the user, 2026-12-01): its bar E3 FAILED in process (2 of 7 places it would set aside were reached later from another start; bar 5%) and a policy rule does not ship on a failed bar (3.237); `EDGE_PRESS_ON_S` is the value measured, set by the tests and the sweep's after and retry arms. When on: explore keeps each goal's latest `vetoed` report whose `source` is `drop_edge` (nav2 pressing a CONFIRMED drop edge, 3.260) and when it saw it; explore keeps the goal's `drop_edge` runs (`_note_edge_press`: each [start, end], the end its last refusal, the poll's time less `age_s`; a report starting within `VETO_RESTART_S` of a kept run is that run; the last `EDGE_RUNS_KEPT`, 8), and at the goal's end (on the clock then, not the tick's start) `_edge_press` takes the longest run whose own end is within `EDGE_RECENT_S`, counted from no earlier than the goal's send (a run left from the last goal is not this one's; later brushes never keep an old press fresh). A goal of `EDGE_KINDS` (frontier, view, small_room, room) that ends `stalled`, `aborted` or `timeout` (`EDGE_STATES`; a cancel or a lost goal is not the place's) while that press was at least `EDGE_PRESS_S` long and seen within `EDGE_RECENT_S` of the end is a **press**. 3.260.F (`EDGE_RETRY_FROM_M`, 1.0 m): a press sets its place aside only when an earlier press at the same place (within `RETRY_RADIUS_M`) was sent from a start (the goal's `from`) at least `EDGE_RETRY_FROM_M` from this goal's; an unknown start is never a different one. Until then the press is kept for the mission (`_edge_presses`, event `edge_pressed` with `from`) and the goal ends as with the rule off -- a first press says only that the route nav2 chose from that start meets the drop (E3: 2 of 7 places set aside at the first press were reached later by another route). Its bar F3 FAILED too (1 of the 1 place it set aside was reached later: the second start was where the first goal stalled, so the same route; measured from the first press's end is 3.260.G). 3.260.G (`EDGE_RETRY_FROM_END`): on, the start is measured from where an earlier press **ended** (the robot's pose at its goal's end, `_pose_cm`: to the centimetre, None when unusable; kept with the press as `end`) instead of where it set off; an unknown end is never a different one; False is F's rule. It **lands False** (3.260.G's bars, written first): in the paired sweep G removes F's one false set-aside (the re-send 0.30 m from the first press's end is kept, and a later goal reaches the place) but sets aside **no** place at all, so G2 and G3 are vacuous, not met. `EDGE_RETRY_FROM_M = None` is 3.260.E's rule, a place set aside at its first press (the sweep's after arm). A press that sets aside has its place set aside for the rest of the mission (`RetryBook.edge_set_aside`, event `edge_set_aside` with `presses` and `starts_apart_m` under F: `available()` refuses it for any goal but an approach, and `cooling()`/`next_ready_in()` do not wait on its entry), and the failure is charged as a place's (`again`: the room counted, not forgiven as a first wedge), then 3.83/3.85's path (escape) as before. The retry book's own entries are charged as before, so a target sighted near the place is still approached; the set-aside is not carried to later missions (one press is not worth three). The edge is sticky and nav2 already plans with the keepout discs, so the 30 s cooldown and the two further tries were spent on a known answer: 3.249.C sent one frontier three times to the same lip (92.8 s of goal for the two repeats). Not for an `approach`, `recall` or `leave_zone` goal (a sighted or remembered target keeps its three tries; a way out is not a place to see), not for `drop_seen`/`drop_unseen` or a wall (they clear by looking or turning); `goal_ended` carries `edge_press_s`, `edge_press_age_s`, `edge_from` (the goal's start, so the sweep shadows F's rule) and `edge_end` (the pose at the end, cm or None, for G's) when the goal saw one; `edge_set_aside` carries `from_end` under F or G. A path that avoids the drop is not chosen here: the bridge exposes no nav2 plan (rule 3). `None` turns the rule off (the sweep's before arm). |
| `WALL_RETRY_FROM_M`, `WALL_RETRY_ON_M`, `WALL_SOURCES`, `WALL_PRESS_S` | **None (off)**, 1.0 m, `depth_grid` / `scan_footprint` / `floor_band`, 1.0 s | `brain/explore.py` `_goal_ended()`, `_note_held()`; `brain/frontier.py` `RetryBook.fail(wall=)`, `note_wall_end()`, `spend_hold()` | 3.260.H: a goal of `EDGE_KINDS` (not a recall) that ends in `EDGE_STATES` **pressing a wall** -- through `_vetoed_stall` with a source of `WALL_SOURCES`, or with a wall run of `WALL_PRESS_S` whose last refusal is within `EDGE_RECENT_S` of the end (kept as `drop_edge` runs are, `wall_runs`) -- logs `wall_press` and `wall_end` (the pose at the end, cm) on `goal_ended`. With `WALL_RETRY_FROM_M` set, each such end is kept with its place, and a place whose charge reaches `RETRY_LIMIT` at a wall press is **held**, not dropped (`wall_held`): `available()` offers it once more, past its cooldown, only while the robot (`RetryBook.here`, set each tick; None when the pose is unusable) stands at least `WALL_RETRY_FROM_M` from every wall-press end kept there (an unknown end never qualifies); never to an approach. The send spends it (`goal_sent` `wall_retry`), and any later charge drops it. A held place is not waited on (`cooling()`). Any other way to the limit drops the place as before. D6: 32 goals to 11 places, all stalled at a phantom `floor_band` press from starts inside one 2 x 1 m patch, the mission `exhausted` at coverage 0.5057. None (off): the limit drops the place. **Landed off** (3.260.H: H3-H5 FAILED in process; a retry reached its place 9 of 199 times in clean depth, 0 of 115 under the phantom). |
| `STALL_S`, `STALL_M` | 20 s, 0.15 m | `brain/explore.py` | 3.83: a live goal during which the robot moved less than `STALL_M` over the last `STALL_S` ends `stalled` (cancelled), and is handled as a wedge: the escape backs out and choosing starts again. The window is anchored at the goal's start pose and moves on whenever the robot gets `STALL_M` from it; an unusable pose or an unreadable bridge decides nothing, and the window starts again when readings return. A stall's back-out is not charged to `MAX_ESCAPES` (`escapes_charged`), which only boxed-in and never-left escapes spend. Since 3.85 a stall after the robot got under way (`STUCK_MOVED_M` from the goal's start) is a retry failure of the goal's place at once; a never-left goal keeps 3.38's first-wedge forgiveness. An escape whose REVERSE the safety layer refuses with room ahead (`forward_clearance()` at least `FORWARD_GAIN_CM`, 5 cm, over the bar the safety layer vets a speed-50 FORWARD against, `required_clearance_cm()`) drives FORWARD once before the creep and the turn (3.83's breakfast pocket: 1.3 cm behind, about 30 cm ahead). An approach counts as made (`_approach`) only once nav2 took its goal, and a refused one clears the record (3.85: the pantry livelock). Beside 3.80.G's close-in (perception sightings only), within `_at_target()`'s band the two 3.85 changes defer to it as `dev` did before: an approach that stalls there after getting under way (`STUCK_MOVED_M`) is a plain failure (a retry failure, no escape: the escape backs and turns the robot away from the target; one that never left still backs out), and a refused approach send there stays on record (`_approach`), so close-in runs on the next frame rather than a goal re-sent on every frame. Under the dining table every goal had run its full 120 s (3.70 M5). Since 3.191 an approach that ends `succeeded` with the robot under `STUCK_MOVED_M` from where the goal started made no progress: within `_at_target()`'s band it stays on record (`_approach`), as a sighting inside the standoff already does, so the next frame takes that same path (close-in, 3.80.G, or in sight and unfound, 3.106; their bounds are unchanged); outside it, it is a retry failure of its sighting (cooled `RETRY_COOLDOWN_S`, dropped at `RETRY_LIMIT`). The face on arrival still runs either way. `_band_point` answers the robot's own cell when that cell's centre is in the band while the robot stands just outside `_at_target()`'s, so nav2 ends the goal at once in place; uncharged, 3.70.M2's unsurveyed k 19 sent it every other tick, 4,657 times in 1,200 s. An approach that moved and succeeded charges nothing |
| `SLIP_WINDOW_S`, `SLIP_SPAN_S`, `SLIP_WHEEL_M`, `SLIP_RATIO`, `SLIP_WORLD_MAX_M`, `SLIP_CONFIRM`, `SLIP_TURN_MAX_DEG`, `SLIP_VERB_WHEEL_M` | 4 s, 2.0 s, 0.20 m, 0.30, 0.12 m, 2, 45 deg, 0.20 m | `brain/felt.py` | 3.263: stuck with the wheels turning (above). Metres and seconds, never ticks (R1c). Set by amendment 1 against the synthetic level run (120,000 s, 0 verdicts) and the sweep's detection bar (median 5.0 s); the cap keeps a loop closure that cancels real travel from reading as slip, the confirm keeps one pose's jitter or one SLAM snap from deciding, the turn limit keeps a drive out and back from reading as slip |
| `felt_ahead_m(length_m)`, `FELT_MERGE_M`, `FELT_TTL_S`, `FELT_FRESH_S` | 0.2765 m, 0.20 m, 600 s, 120 s | `brain/felt.py` | 3.263: the mark's centre from the pose (half the body's length, from `GET /body` since Y8, + `FELT_HALF_M`, 0.15 m), the refresh radius, its life (`NAV_MAX_TTL_S`), and how long a goal that ended felt is not sent across it |
| `SUPPORT_M` | 0.5 m | `brain/explore.py` | 3.213.B: every sighting explore reads is kept, once a tick it is read (`_sighted`, added where `_sighting()` memoises its tick; ticks that return early on a queued verb read none), newest `SIGHTED_MAX` (1,000; a ProcTHOR find made at most 192), and an identity refusal drops those within the retry radius of the refused place (the place refused is the approach's when the robot stands at it, since a sighting withheld is still `_last_seen`). A place's support is the number of those within `SUPPORT_M` of it: ticks in sight, not distinct views, so a place the robot dwells in sight of gains weight every tick. A sighting more than `APPROACH_MOVED_M` from the last approach replaces a **live approach goal** -- by a goal sent, or by the cancel inside the standoff -- only if its place is strictly better supported than the live goal's own place (`_keeps_approach()`). Otherwise the tick waits on the live goal, as for a sighting that has not moved. The sighting is still `_last_seen` and noted (`_note_seen_at`). With no live approach goal nothing changes. 3.213.A: in the simulator a false sighting is a true detection the lidar ranged on a wall or furniture past or short of the target (median 3 m, rarely close). Such sightings replaced a good approach in 100-104 of 180 ProcTHOR finds, and a good place is seen again far more often than a false one (93-95% against 67-74%). On the broad sweep this rule gained 4 (rooms) and 7 (rule) finds and cut the p90 time to find by 31-33%, matching the ground-truth oracle |
| `MAX_ESCAPES` | 3 | `brain/explore.py` | escapes before a search may end while boxed in |
| `REVERSE_SHORT_M` | 0.075 m | `brain/explore.py` | 3.410: a queued REVERSE whose answer is a time cut with `backed_m` under this (`only_lined_up()`) spent its time lining up: it is asked for once more, before what was queued behind it (an escape's CREEP, a FACE). An escape's first CREEP back that only lined up is asked for once more the same way, so one escape can repeat twice, a tick each |
| `CREEP_SPEED`, `CREEP_PIECES`, `CREEP_ROOM_CM` | 5 (0.03 m/s), 3, 1.0 cm | `brain/explore.py` | 3.44: the escape creeps at creep speed, which the safety layer lets come to 3 cm (`CREEP_MARGIN_CM`), toward an end the full bar refuses. 3.89: a creep its time ran out on (`stopped_short: "timeout"` with the body's `VERB_MAX_TAG` in its reason: the `VERB_MAX_S` cap, not a direct-mode verb that ran out its periods) is followed by another the same way, up to `CREEP_PIECES` in all, while that end still has more than `CREEP_ROOM_CM` over the 3 cm line (a creep that reached the line just before the cut reads as cut too); one that reached the line, stalled or was refused is not, and a later piece never falls back to the other end (it would give back the gain). Under `drive: ros` nav2's collision_monitor halves a forward twist with something 13-33 cm ahead (`PolygonSlow`), so a forward creep from the bar takes two pieces. Each `creep` event carries `piece` and `cut_by_time` |
| `FACE_MIN_TURN_DEG` | 10 deg | `brain/explore.py` | 3.69 B: a turn to face the target that the pivot guard refuses is retried at half the angle down to this; then REVERSE, face, a guarded FORWARD, once, and the remembered sighting is let go |
| `LOOK_FROM_CANDIDATES` | 40 | `brain/frontier.py` | 3.69 D: places tried per unseen patch for one with a line of sight to it (facing its middle, else its nearest part); the old straight-line choice only if none has |

**Explore's switches and what each ships as** (2026-12-02: read against
`config/robot.yaml`, `control/brain_config.py` `DEFAULTS` and
`brain/explore.py`). A rule that failed its bar ships off (3.237); each is
described in its own section of this file.

| Switch | Ships | Where | Section |
|---|---|---|---|
| `tier_search` | `cloud` | brain key, env `TIER_SEARCH` | "Explore drives a tiered search" |
| `explore_hazards` | `off` (`depth` \| `camera` \| `both`), with the six `hazard_camera_*` keys (height 0.21 m, ahead of centre 0.039 m, 15 deg mount pitch, 66 deg field, 1.8 m range, confidence 0.3) | brain key, env `EXPLORE_HAZARDS` | "Hazards as short-lived zones" (3.239) |
| `stairs_watch` | `off`, with `stairs_confidence` 0.15, `stairs_slow_cap_m_s` 0.10, `stairs_slow_s` 10, `stairs_hold_s` 2, `stairs_provisional_ttl_s` 60, `stairs_confirmed_ttl_s` 3600, `stairs_confirm_s` 15, `stairs_verb_speed` 20, `stairs_vlm_confirm` false | brain key, env `STAIRS_WATCH` | "Stairs strips" (3.244; H1-H5 wait on house frames) |
| `explore_drops` | `on`, inert unless the body publishes a drop block in evidence mode | brain key, env `EXPLORE_DROPS` | "Drop zones" (3.249) |
| `explore_felt` | `on` | brain key, env `EXPLORE_FELT` | "Felt obstacles" (3.263) |
| `explore_lip_marks` | `off` | brain key, env `EXPLORE_LIP_MARKS` | "A lip the robot was refused at" (3.260.L) |
| `explore_floor_range` | `off` | brain key, env `EXPLORE_FLOOR_RANGE` | "Floor targets" (3.365) |
| `arrival_low_target` | `off` | brain key, env `ARRIVAL_LOW_TARGET` | "Arrival on a low target" (3.374.B) |
| `find_prior_source` | `off` (3.190: D, F FAILED, nothing ships) | brain key, env `FIND_PRIOR_SOURCE`; `find_prior_timeout_s` 4.0 | "A find's cloud room prior" |
| `planner` | `off` (`mock`; a cloud model is 3.307.C, the user's spending call) | brain key, env `PLANNER` | "The planner in front of explore's goal choice" (3.307.B2) |
| `explore_ask` | `False`, `explore_ask_timeout_s` 60 | brain key, env `EXPLORE_ASK` | "Explore asks a person" |
| `EDGE_PRESS_S` | `None` (3.260.E, E3 FAILED) | `brain/explore.py` constant, no key | the constants table above |
| `EDGE_RETRY_FROM_M` / `EDGE_RETRY_FROM_END` | 1.0 m / `False` (3.260.F, F3 FAILED; 3.260.G measures from the end of the first press) | `brain/explore.py` constants, no key | the constants table above |
| `WALL_RETRY_FROM_M` | `None` (3.260.H) | `brain/explore.py` constant, no key | the constants table above |
| `explore_goal_policy` | `rooms` | brain key | "Learned goal choice" and the rooms goal sections |
| `find_room_labels` | `off` (`off` \| `frame` \| `cloud`, paid; rooms policy only) | brain key | the room-label sections (3.160-3.190) |
| `tier_hold_bearing` | `false`, with `tier_hold_bearing_max_m` 1.0 | brain key | "Tiered" (a 1-in-3 detector needs a range-anchored goal) |

Open and not in the code: 3.230.C (traction-stuck detection and the bounded
climb, open, nothing shipped) and 3.230.D (a failed climb's keepout).
`explore_goal_policy` ships `rooms` (3.125), below.

**Explore's sighting rules (3.69).** A target detected on a PANNED frame is
a direction, not a place: `_glimpse()` queues `LOOK_CENTER` and a turn of
the body toward it, and the next centred frame decides (event `glimpse`).
A centred sighting takes its range from the lidar window at the bearing --
the median, unless the window is an edge (`ArrivalCheck._is_edge`: two
surfaces), when it takes the nearest return, which is short of the target,
never past it (3.69 C; with the nearest inside the approach band, `APPROACH_FAR_M`
+ 0.1 m, the median is taken if it is that close too, else no range at all). A view goal (`ViewGap.face`) turns toward the part of the
patch it was chosen to see. What the camera has seen (`ExploreAgent.seen`,
`_note_seen()`, and the status's `camera_seen_m2`) is kept as cell centres
on the first map's lattice, a later map placed on it by its origin's offset
rounded to whole cells -- not worked out from each map's origin, which a
SLAM map moves by fractions of a cell as it grows (3.76 L2: the same floor
was added again after every shift; a lattice at the house's 0 put centres
on cell borders for a half-cell origin).

**Explore drives a tiered search (3.80.G).** `brain.tier_search` (env
`TIER_SEARCH`, `cloud` | `explore`, default `cloud`). Under `explore` the
runner (`MissionRunner(tier_search=...)`, `self.explores`) builds
`ExploreAgent(sight_from="perception")` with the tiered `vision_fn`, and
the brain server builds the `RemoteNavigator` (refusing the start with no
nav2, and with no local tier: every question would be a cloud call whose
direction is unused) before any tier client exists. The tiered `vision_fn`
runs every step as before; its `safest_direction` is never executed, and
`cloud_errors_fatal=False` (a cloud failure on an escalated question is
logged and counted in `stats.cloud_errors`, not raised into B3.2).
* `_hits()` reads the step's scene (`self._scene`, set in `_choose`):
  `_perception` detected with a bearing (less its `pan_deg`, so the in-frame
  bearing, to which explore adds the camera's pan as for a detection), else
  the local VLM's located yes on the frame it landed
  (`_tier.local_landed.bearing_deg`, a body bearing, less the pan). Never
  `frame["detections"]`. The `frame` mode (the `explore` policy) is
  unchanged.
* `_close_in()`: with no goal live and a sighting within `_at_target()`
  (the 0.7 m band `_back_to_sighting` calls "here"), and the retry rule
  allowing it, turn by perception's bearing (`tiered.turn_for`, outside
  `STEER_BAND_DEG`) or FORWARD, through `_verb()`. Holds still while the
  arrival readout is arrived/checking/refused. A verb that waits on the
  mission's own goal is dropped (the next frame re-sizes it); a refused one
  counts toward `CLOSE_IN_REFUSED` (3 in a row: the sighting fails,
  REVERSE; any accepted goal starts the count again, 3.76 K3), and a
  refused turn over `FACE_MIN_TURN_DEG` queues explore's FACE.
* In the band with nothing to close in with (the `frame` mode: close-in is
  perception's), the target in sight and not found (3.106; the simulator's
  detector sees any part of an object, its found rule only the centre, so a
  table leg can hide one from the other: house `train:1395`): the
  `_in_sight_unfound` counts ticks in a row (`_in_sight_tick`) at one place
  (`_in_sight_at`, within `APPROACH_MOVED_M`): any tick between -- a queued
  look, a missed frame, a goal, close-in acting -- or a sighting elsewhere
  starts it again, and a give-up clears it. Not on the tick the scene names
  the target (`MissionMemory.names_target()`, the found rule's own match:
  found is recorded from that scene after `_choose`). The first faces it (`_back_to_sighting`); at
  `CLOSE_IN_REFUSED` the sighting is given up as close-in's is
  (`_give_up_sighting()`: one retry failure, forgotten, REVERSE). A WAIT
  passes no simulated time, so before this nothing ended it.
* `_note_refusal()`: an arrival REFUSED drops the place it was at
  (`RetryBook` failed to its limit), once per refusal, and explore searches
  on.
* Found only through `MissionAgent._review_scene` (the arrival rule and
  the identity verdict); the runner's status reports `tier_search`, the
  `explore` block, and no `last_turn_deg` from the tiers' scene.

**Plain explore on real frames (3.227).** `brain.explore_sight` (env
`EXPLORE_SIGHT`, `auto` | `perception`, default `auto`). The brain server
decides once, at a find's start (a survey has no target and is unchanged),
from frame provenance (`_frame_source()`; a probe that fails refuses the
start): under `auto` a simulated camera keeps the `frame` mode exactly (3.227 criterion 1: 21 of 21
houses identical); any other camera, and every camera under `perception`,
gets `PerceptionSight` (`brain/explore_sight.py`) as the `vision_fn`, so the
runner builds `ExploreAgent(sight_from="perception")` and everything above
-- `_hits()` on `_perception`, `_close_in()`, `_note_refusal()`, the arrival
rule -- runs as under a tiered search, with no tiers: no local VLM, no
cloud.
* Perception is `_perception_pipeline()`, the tiered policy's own build
  (`pipeline_for` and the `perception_*` keys): one copy per mission (a
  mission is tiered or explore), closed at `_finish`, on a discarded runner
  and on any start refused after it was built. A missing install is the
  start's 400 naming `requirements-perception.txt`, before any motion. In
  the simulator it is `FrameReportedPipeline` (1.12).
* It runs inside `_guarded_vision`, so a wedged model is a B3.2 failure.
* Identity: the policy has none. The arrival rule's readout with
  `identity.no_identity_tier` ends the mission `arrived_unconfirmed`
  ([mission](../mission/ENGINEERING.md)); never `found` on perception alone
  (3.47). In the simulator under `perception` with `sim_arrival_confirm:
  geometry`, `geometry_identity` decides, and found also still comes from
  the frame's `objects_visible` as in the `frame` mode.
* Measured (3.227 B, `evaluations/explore-sight-3227/`): on a real-camera
  stand-in (frames without `detections`/`objects_visible`), dev's explore
  saw nothing in 21 houses (21 `exhausted`); this ends 19
  `arrived_unconfirmed` at the target, 0 away, 0 `found`. Known limit: the
  arrival's 0.40 m centred rule is stricter than the sim's sighting range
  (`procthor:val:9` ended `exhausted` 0.67 m from the target where `frame`
  found it).

**The local box finishes the approach (3.80.O).** Under `tier_search:
explore` with a local tier, a target only the local VLM sees is approached,
closed in on and arrived at on its box; such an arrival is confirmed by the
cloud alone.
* `brain/tiered.py`: `located_local_bearing(scene)` / `local_said_no(scene)`
  read `_tier.local_landed` (the one reader). `set_local_track(on)` arms
  trigger `local_track` (`TRIGGER_TRACK`): every frame perception does not
  detect the target asks the local VLM (its frames do not grow the absent
  streak, so no paid cold search follows tracking at once), while
  `_local_first()` takes it
  (after `local_max_unable` unable answers the usual triggers run); its
  question is never handed to the cloud (`cloud_ok=False`), and the absent
  edge (`_last_confirmed`) still moves. `confirm_arrival(frame,
  local_ok=False)` and `confirm_cloud(frame, guarded=True)` count
  `stats.guarded`.
* `brain/arrival.py`: `ArrivalCheck(clock=...)` (explore with
  `sight_from="perception"` passes its clock; without one the rule reads
  perception alone). The bearing is perception's detection, else this
  frame's located local yes (a body bearing); a local "no" misses; a frame
  with neither, inside `LOCAL_FRESH_S` (3.0 s) of the streak's last counted
  frame and with a local frame in the streak, holds the last readout after
  re-reading the lidar at its bearing (a range past the radius or an edge
  ends the hold; not judged when panned). A local answer more than `LOCAL_FRESH_S` after
  the streak's last frame starts it again; the agent calls `refresh()`
  after every identity check, so a slow or hanging cloud does not restart
  the streak (3.47's `arrived_unconfirmed` still comes). The readout's
  `source` is `local` if any frame of the streak was.
* `brain/agent.py`: a `source: local` arrival calls the confirmer with
  `local_ok=False` (a confirmer without that keyword is not called: the
  arrival stays `checking`, unconfirmed). A local-led arrival within
  `LOCAL_REFUSED_RADIUS_M` (0.5 m) of one the cloud refused is refused again
  unpaid. `control/mission_runner.py`:
  `_guarded_confirm(frame, local_ok=False)` waits for a local question still
  in flight (`TieredVision.wait_local_free`, its local phase, within the
  step's deadline less the cloud guard or half of it; still out: undecided,
  asked next frame, never a cloud outage), returns unpaid and undecided if a
  Stop landed during any of its waits, and calls `TieredVision.cloud_only_confirmer()`
  (`confirm_cloud(guarded=True)`); 3.53's late check does the same for a
  stored `source: local` arrival. A confirmer without `local_ok` leaves a
  local arrival `checking` (unconfirmed), never refused.
* `brain/explore.py`: `_update_track()` (after each `_choose`) sets the
  tier's tracking through `local_track_fn` (the runner hands over
  `set_local_track`: the agent's `vision_fn` is the guarded wrapper) for
  `LOCAL_FRESH_S` after a located yes, and while standing within the
  approach band of a sighting only the local VLM made -- never while an
  arrival is arrived, checking or refused. A local-only yes more
  than `LOCAL_FACE_DEG` (15 deg) off centre, or off centre with no range, is
  faced first (`_glimpse`) and not ranged (`_sighting`); a fresh yes that is
  a sighting pre-empts a pending look-around; `_close_in()` turns by the
  landed yes's bearing when perception is silent; between answers, from the
  first yes, it WAITs at most `LOCAL_WAIT_MAX_S` (6 s) a stretch, near the
  target too (a ranged sighting restarts the stretch, so only an unranged
  park runs out). A landed yes counts as seen on every tick, an escape's
  included. Where a glimpse's turns were given up (refused, backed off),
  `_glimpse_spent` stops a local yes from starting them again until the
  robot has moved `APPROACH_MOVED_M` away (amendment 3).
  `_sighting()` and the pan (`_pan()`) are read once a tick.
* Evaluation only: `FrameReportedPipeline(target, blind=True)`
  (`SIM_PERCEPTION_BLIND=1` on the brain server) never reports the target.

**Explore's learned goal choice (3.65 phase 2).** `explore_goal_policy`
(`brain:` block; `rule` | `learned` | `network` | `rooms`, default `rooms` since 3.125; the
`EXPLORE_GOAL_POLICY` environment variable overrides it for live runs; validated by
`load_brain_config`) reaches `MissionRunner(explore_goal_policy=...)`, which
gives `ExploreAgent` a `goal_policy` from `brain/goal_policy.goal_policy_for`
(None for the rule). With one set, `_next_frontier` calls `_learned_goal`:
every frontier not reached twice and available in the retry book, and every
view gap `_view_allowed()` passes is pooled (3.180.A: not already looked at,
and not stood at to face the same way -- a spot one earlier view goal used
takes one more look, facing more than `VIEW_REUSE_DEG` from the way it faced
(from either origin), while the mission has reuses left of
`VIEW_REUSE_BUDGET`, so a target beside it is still looked at; the rule loop
asks the same function, and `view_reuses` counts such sends); `features()` gives
each ten values (path, turn, is-view, frontier size, view area, unknown and
camera-unseen shares within 1 m, retry failures, times reached, is-view x
goals sent), each scaled to about 0..1; `LinearGoalPolicy.best()` sends
the highest `w . f` (ties keep the rule's order). Turn is measured as the
FACE turn measures it (`atan2(dx, -dy)`). When nothing is allowed, the
boxed/cooling/searched logic runs as under the rule, with its skip counts.
The weights live in `brain/explore_goal_weights.json` with their feature
names, and loading refuses a mismatch. Training is
`evaluations/explore-365/train.py` (cross-entropy method: 24 samples, best
6 refit, 20 iterations, 40 training houses per iteration, selection every 4
on usable 100-199); `harness.py` adds metres (each succeeded goal's
true-floor path plus the verbs' odometer) and the reward, a crash scoring
-100 so it can never beat a miss. `tests/test_goal_policy.py` pins that
the rule written as weights sends the rule's goals. `network`
(amendment 2) is `NetGoalPolicy`: the same pool and features, scored
`w . f + MLP(f)` (MLP 10 -> 32 -> 32 -> 1, tanh) by a numpy forward pass
from `brain/explore_goal_net.json` (the linear weights plus each layer's
`W`, `b`). It is trained by PPO in `evaluations/explore-365/train_net.py`
(torch, trainer only): goals drawn from softmax(scores) while training,
each mission's advantage its reward against the mean of 8 rollouts of the
same house, the MLP's last layer starting at zero so training starts at the
linear policy.

`rooms` (3.96.C) is `RoomGoalPolicy`, 3.96's arm F-large: the same pool,
whose ten features `_pool` extends with seven room features
(`goal_policy.room_features`, `ROOM_FEATURES`) when the policy says
`rooms`. The map is resampled to 0.30 m (`coarse()`: occupied if any cell
is, free if half are; since 3.131 `_pool` hands its `goal_context()` down
through `extend(ctx=)` -> `room_features(ctx=)` -> `coarse(cells=)`, so the
map's cell list is converted to an array once a choice, not three times, with
exactly the old answers: frozen in `tests/room_features_reference.py`), cut
into rooms by `brain/room_labels.segment()`, and
each candidate gets its room's newness (never stood in, by
`ExploreAgent._trail`: one pose per 5 cm square, `TRAIL_M`, noted with the
room in `_note_room`), area, whether it is another room than the robot's,
the pool's share in that room, and -- only where the map carries a
`room_labels` layer -- the room type's prior for the target
(`_goal_types`; the prior is the training houses', in the weights file). A
find mission's map has no labels, so those three read 0 -- unless
`find_room_labels` is on (3.116.B): then the runner hands the agent
`goal_labels`, a find mission's own asked layer on the map coarsened to
0.30 m, which `_goal_types` reads when the map carries none (never written
into the map, so E3's room goals stay off). Every target in the prior has
one, the red backpack's nearly flat (0.16-0.23): 3.116.A measured asked
labels helping a real-object target (paired reward +0.091) and hurting the
backpack (-0.080), so a target whose prior does not single out a room
(`prior_is_informative`, `FLAT_PRIOR_RATIO` 2.0: only the backpack today, and
any target the prior does not name) gets no labels at all (amendment 7). Scored
`w . f + MLP(f)` (17 -> 32 -> 32 -> 1, tanh) in float32 exactly as the test
run's `evaluations/goal-learn-396/model.py` `score_np`, argmax with a
non-finite score last; parameters and prior in
`brain/explore_goal_rooms.json`, copied unchanged from the test run's
checkpoint (`tests/test_goal_policy_rooms.py` pins that, and the score).
`evaluations/goal-learn-396/wired.py` checks the flag's missions against the
harness's F-large with every label withheld, mission for mission. A whole
choice costs ~0.3 s p90 on the Jetson (3.96 criterion 6, failed: bar 0.1 s),
during which the robot stands still. Under ask mode the published
candidates carry all 17 features by name, so the choice log keeps them.
Known limits: the prior knows only the ten training targets and ProcTHOR's
four room types (since 3.185 a label the prior does not name reads as its
canonical type from the shared vocabulary, else as no type -- `type_known` 0,
prior 0, the case training saw -- and so does every label for a target the
prior does not name), and the trail
is never re-anchored, so after a loop closure or a fresh map an old point
can mark the wrong room as stood in.

**A person's no-go zones (3.161).** `ExploreAgent.zones` (house frame,
`world/nogo.py`; `[]` is off and leaves every choice as `dev`'s) is set by
`MissionRunner.set_nogo()` at the start, from the brain's store for the
pose's `frame_id`, and on each edit -- only the zones in force: one covering
the mission's dock is left out by the runner (3.161.B part 2, E4). In `_choose_next`, a robot whose centre
lies in a zone grown by `zone_grow_m` (the body's half-width to the cm, from `GET /body` since Y8: 0.12 m) is first sent out
(`_leave_zone`: the nearest place along the floor, on the map without the
zones, `LEAVE_GOAL_M` (0.35 m) clear of every zone, sent as kind
`leave_zone`); then every goal is chosen on `nogo.masked_map(m, zones,
CELL_NOGO, grow=zone_grow_m)` (cached per map version and zone set), so no
frontier, view gap, room or small-room goal lies in a zone grown by the
half-width and no reachable path crosses one. **A zone is a wall for reach
only (3.192, amending 3.161 D3):** what explore understands of the map reads
the choice's floor map, the map without the zones (`_floor(m)`):
frontiers' cells, pieces, middles and sizes (`_frontiers`: `find_frontiers`
on the floor map with a `Reach` that carries the masked map's reach and the
floor map's grid, so each goal cell is a masked-map stop; a frontier whose
cells all lie in grown zones is dropped), the small-room cut's `segment`,
`goal_context`/`goal_features`, the room policy's `extend` and
`_goal_types` (which hands the find's `goal_labels` source the floor map),
and `known_near` for the retry book. The small-room pick still ranks its
cells by clearance on the masked map (a zone's edge is not open floor). Read off the masked map, a zone cut frontiers and rooms and
changed every candidate's features near it, which lost finds where the
target was reachable outside every zone (3.161's Z5). View gaps, the room
goal's reach and the small-room candidates stay on the masked map; with no
zones the floor map is the map itself. `CELL_NOGO` (2) is neither
free, unknown nor occupied on the masked map: no stop or path lies in a zone
(frontiers themselves are read off the floor map, above), and no obstacle
clearance grows around it (nav2's keepout is lethal to the robot's centre and
is not inflated); marked occupied, the clearance grown round a zone would
close a doorway beside it to explore while nav2 still passes it. `_send` checks every goal whatever
chose it (an approach, a recall): one inside a grown zone is moved just out
of it along the nearest side (`moved_from_zone` on its event), or, with no
side clear, not sent (`goal_in_zone`, `zone_refusals`, and the place counts
as failed); a goal the robot server refuses `no_go_zone` counts as a failed place too. A mission that starts before its pose names a saved map asks for that map's zones once it does (`zone_source`, `MissionRunner._nogo_lookup`: read from the brain's store, then the zones in force are sent on to the robot server by `nogo_sink`). `status.explore.nogo` (`frame_id`, `zones`, `refused`, `leaves`, `dock_refused`)
appears only with zones in force or a zone the dock refused. A zone is never a safety veto: the verbs explore
runs itself (escapes, close-in) are not checked against it.

**Beside a zone (3.196).** `reach` walks 8-connected, and a diagonal step
needs only its two end cells free, so on the masked map it could pass a
zone's corner through a gap of no width (a door filled by a zone at
`procthor:val:15`: explore chose frontiers behind it that no navigator
reaches, 5 aborted goals). `_zone_map` therefore also runs
`nogo.close_pinches(masked, zones, CELL_NOGO)`: every 2 x 2 block whose
diagonal pair is free while each of the other two cells is a wall (read off
the map before masking, so a wall inside a zone stays a wall) or a cell
whose centre lies in a zone itself (not merely in its grown band), at least
one of them the latter, gets its free pair marked `CELL_NOGO` too, in one
pass (cached with the mask; `pinch_cells` counts them). A side that is only
the 0.12 m band is no pinch, because a navigator passes there (nav2's
keepout is lethal to the robot's centre only; `procthor:val:9`, where
closing it lost a find), and a pinch between walls alone is left as it was. And a goal within `NEAR_ZONE_M` (0.5 m) of a
zone that ends `aborted` or `rejected` with the robot unmoved
(`STUCK_MOVED_M`) is charged to its place at once (`_near_zone()`), not
forgiven as the first wedge; the escape still runs. With no zones neither
applies.

**Hazards as short-lived zones (3.231.C1, 3.237 amendment 2).**
`ExploreAgent.hazards` (`brain/hazards.py` `HazardList`; `None`, the
default, is off and nothing below runs) and `hazard_sources` (`"camera"`,
`"floor_band"`) feed, once a tick before the choice
(`_update_hazards()`), a list of low things in the house frame: the
camera's detections of `hazard_classes` (default `HAZARD_CLASSES`, the
sim's low labels; the mission's own target never counts), placed by
heading + pan + bearing and the detection's range; and the floor band's
range zones (this tick's grid, the one `_pan()` read) whose point the
lidar sees past, along the bearing from the lidar, by more than 5 cm + 5 %
of the range (a hinted scan, `SCAN_HINT_M` 2 m; the band's own `pan_deg`
added to each bearing), so not a wall, a tall thing or anything in front;
a beam with no return is unknown and explains the point; a band point is
marked only when a later tick's lands within `MERGE_M` of it inside
`CONFIRM_S` (3 s), since one reading off a pose, scan and grid read at
different instants can put a door jamb under the lidar. **3.252:** a band
zone nearer the lens than `BAND_NEAR_CM` (35 cm; `band_points(near_cm=)`)
marks nothing: on the Rover the OAK-D read things on open floor at 20-28 cm,
where its bottom image rows meet the floor, and they rode with the body, so a
robot standing still confirmed them and drove onto them (D-4). The veto
still reads the band from 20 cm. An `unusable` or
`no_target` zone, or a block whose `cols` disagrees with its zones, marks
nothing. A camera source on frames with no `detections` (3.227's
perception frames) marks nothing and says so once (`hazard_camera_blind`). A point inside a live hazard's zone refreshes it, and any other point is a new hazard (3.237 (a): refreshing within `MERGE_M`, 0.25 m, of zones 0.15 m each way dropped points no zone covered, and in arm 4 the camera's points absorbed the band's);
one unseen for `TTL_S` (300 s) expires, with or without a pose; at most
`CAP` (64). Each is a zone `HALF_M` (0.15 m) each way, id `hazard-<n>`,
beside a person's in `zones` (`set_zones()` keeps a person's as
`_user_zones` and adds the tick thread's last copy of the hazards', so the
runner's thread never touches the list; both threads compose `zones` under
`_zones_lock`), so everything above applies:
masked reach, no goal in one (`hazard_refusals`, event `goal_at_hazard`,
apart from `zone_refusals`), goals moved out. A hazard zone the robot
stands in (the band marks from 20 cm) is left off the mask and never sends
a `leave_zone` goal. A reading it cannot use marks nothing that tick and is
logged once (`hazard_error`). **The self box (3.252):** a body cannot overlap
a real obstacle, so a camera or band point more than `SELF_INSET_M` (3 cm)
inside the chassis outline at this tick's pose (`_chassis()`, `_point_gap()`)
is never marked (`hazards_inside`); and each tick, before marking, every live
camera or band hazard and pending point that deep under the outline is
dropped (`HazardList.drop_where()`, `hazards_swept`, event `hazards_swept`
with up to 16 `ids` and `n`; `rev` moves, so the zones and nav2's discs
follow). `_onto_hazard()` skips such a zone too, so a verb later in a tick,
after motion, is never refused by one. `SWEPT_SOURCES` is the camera, the
band and (3.263) a felt mark: a drop or stairs strip keeps its own rules (a pose
error at a lip must not drop it). The inset leaves a point at the bumper to the pose's
error. Known limits (both reviews, 3.252): a low thing first seen nearer than
35 cm (after a pivot, or at start) is not marked, so nav2 gets no disc for it
and only the veto's 20 cm bar stops a straight move onto it; and a pose error
over 3 cm that puts a real camera or band hazard under the outline drops it
until it is seen again. Each alternative left the D-4 phantoms standing. In
practice `hazards_inside` counts camera points: no band point survives the
near cut that close. Events: `hazard` (`source`, `label`, `x_m`,
`y_m`). Hazards steer only; the veto stays `robot/safety.py`'s. Since 3.239:
MissionRunner builds the list from the brain key `explore_hazards` (`off`,
the default, builds nothing; `depth` = `floor_band`, `camera`, `both`);
on a real camera `hazard_eye` (`brain/floor_eye.py`) supplies the camera's
detections (the frame's own `detections` otherwise); a new pose `map_id`
starts the list again (pending points too; `added` carries on; event
`hazards_reset`); and `_tell_nav()` posts the whole live set to the
navigator's `set_hazards()` as keepout discs (radius `hazards.keepout_r_m()`: the zone's `HALF_M` plus the body's `zone_grow_m`, 0.27 m on the Rover, derived since 3.312, each
with its time left) whenever the set changes and every `NAV_RESEND_S`
(30 s) while any is live, so a refreshed hazard's disc and one held back
over the robot reach nav2; none is posted for a list never used; a
refusal or exception is logged once (`hazard_nav_refused`) and changes
nothing else. The trip home marks no new hazards (explore does not tick). Since 3.237.E explore's own wheel
moves (`_verb`: the escape's REVERSE, CREEP, FORWARD and OPEN turns, FACE
turns to an unseen patch, and the back-offs a FACE queues) consult the hazards too; never the
moves toward the target (`_close_in`, a FACE to the target or its glimpse,
`gate=False`), since the floor band may list the target itself and a refused
FACE charges its sighting a retry failure (`_onto_hazard()`): the chassis (the
footprint rectangle centred on the pose, `_chassis()`) is swept along the
move, every `HAZARD_STEP_DEG` (5 deg) of a turn or `HAZARD_STEP_M` (2 cm) of
a straight move over its whole plan (whole steps of the body's `verbs.step_m`, 0.30 m, from `GET /body` since Y8,
at least one, 2 a second at full speed, as both bodies' `verb_plan` plans
them: a creep and a nudge also sweep 0.30 m, since the safety layer that
stops them short cannot see a low thing), and the move is refused when a hazard
zone's centre would come within its half-width + `HAZARD_MARGIN_M` (15 cm: a listed point can sit anywhere in the thing's zone, and at 3 cm `val:4`'s red case still reversed onto a sock listed 15 cm off)
of the outline (`_point_gap()`, negative inside) AND nearer than it is now,
so a robot touching one may still move away. A refusal is raised as a
`SafetyViolation`, so the escape's own fallbacks run unchanged (the other
side, smaller angles, 3.85's FORWARD when the front is open); counted in
`hazard_moves_refused`, event `hazard_move_refused` (`action`, `hazard`,
`gap_cm`, `now_cm`). A person's zones are not consulted here (see "No-go
zones": a zone is never a veto). With no hazard list nothing changes. Known
limits: nav2's own pivots toward a goal are nav2's (3.231.C2); a straight
move is swept over its whole plan, so a short creep is over-estimated on
purpose; each add or
expiry rebuilds the masked map (`_zones_rev`), unmeasured on the board; a
hazard that is the only way through a door walls it off while it lives
(no "no other way" fallback: for goal choice a hazard is a wall).

**Camera hazards as tracked objects (3.358.B).** Each class has a
half-extent prior (`hazards.CLASS_HALF_M`; `HAZARD_CLASSES` is its keys):
the sim's eight low labels at the old `HALF_M` square, and a gym's six
(dumbbell 0.15, kettlebell 0.12, weight plate 0.23, exercise ball 0.33, mat
edge 0.15, weight rack foot 0.20 m), priors until 3.357's frames measure
them. The target leaves a class when the class's words end the target's, the
last plural or not (`classes_for_target()`, `names_class()`: "blue running
shoes" drops `shoe`, "red toy car" drops `toy car` and keeps `toy`, "tennis
ball" keeps `exercise ball`); the stairs prompts follow the same rule. A camera
detection becomes a sighting (`detection_sightings()`): its place, a
covariance long along its ray (the detection's own `range_sigma_m`, else a
floor cast's, `cast_sigma_m()`: 1 deg of pitch from `CAST_HEIGHT_M` 0.21 m,
2.4 cm at 0.5 m, 27 cm at 1.8 m) and `BEARING_SIGMA_DEG` (2 deg) across it,
and its half-extent (the prior, or half its `width_m` when that is wider:
a box is narrow at the frame's edge or half hidden, so a width never
shrinks a zone).
Where this tick's grid has a `floor` band, `depth_ranged()` re-ranges a
detection from the OAK-D's column at its bearing when that range agrees with
the cast within 3 sigmas and `DEPTH_AGREE_MAX_M` (20 cm; the column's
range is its nearest thing) (`range_from: depth`, sigma 2 cm + 2 cm/m^2,
`hazards_depth_ranged`); a nearer return, a zone under `BAND_NEAR_CM`, or
`unusable` or `no_target` leaves the cast. `HazardList.add_sighting()`
refreshes an untracked square that holds it (band, drop, felt, stairs, which
keep `add()` and `HALF_M`; their `add()` never refreshes a camera zone, so
a drop inside one is its own hazard); else it joins the tracked hazard of
its label it is likeliest to be (Mahalanobis distance squared within `GATE_D2` 9.21, over both
covariances plus each half-extent halved, squared) and moves it by their
weights, so nearer sightings count for more, and its extent is the
widest seen; else it is new (`added`,
`added_labels` by `source:label`, `sightings`, `joined`). A tracked zone (`tracked: true`) is
its extent plus its worst-axis sigma (at most `UNCERT_CAP_M` 0.30 m); one
that moves or resizes by `MOVE_REID_M` (2 cm) takes a new id
(`hazard-<n>.<k>`) and moves `rev`, so a consumer caching zones by id (3.237's
sim planner) sees it. **The robot's own pose:** each tick, after the
sightings, `HazardList.clear_of()` works out each tracked zone's cut from
this pose: one that reaches the chassis is cut to gap / sqrt(2) (its corner
clears too; a place at or just inside the outline to `MIN_HALF_M`), unless
it is sure of its place (`SURE_SIGMA_M`, 5 cm), when it keeps its extent;
the cut goes as the robot leaves (`shrunk` counts hazard-ticks cut).
`_onto_hazard()` keeps a tracked zone at
`TRACKED_MARGIN_M` (3 cm, amendment 1), every other at
`HAZARD_MARGIN_M`; a new map carries `added_labels`, `sightings`, `joined`
and `shrunk` on with `added`; `_tell_nav()` posts each hazard's own half
(`live_sized()`) plus `zone_grow_m`, at most `HELD_MAX_R_M` (the robot
server refuses a post with a wider disc). `floor_eye` reports `width_m`
(the bottom corners' casts, `box_width_m()`) and `range_sigma_m` with each
box. Known limits: the sigmas and priors are stated, not measured; a far
sighting can join a near thing of its label on its ray; the filter has no
process noise, so a moved thing is followed slowly; on the course (3.358's sweep) no
detection has depth, so the depth range is checked by unit tests only.

**Stairs strips (3.244).** `ExploreAgent.stairs` (`brain/stairs.py`
`StairsWatch`; `None`, the default, is off) rides on the hazard list: in
`_update_hazards()` the eye is asked the hazard classes (if `camera` is a
source) plus `stairs_classes` in one call (the target's name left out), and
the stairs detections go to `StairsWatch.observe()`, which marks each strip's
points as hazards (source `stairs`), provisional for `provisional_ttl_s`,
confirmed for `confirmed_ttl_s` on a second look within `confirm_s` (from another spot or heading) or, with `stairs_vlm_confirm` on (default off), the
local VLM's yes. A new strip (`_stairs_seen()`, outside the hazards' `try`
so a `Preempted` is not read as a bad reading) opens the slow window
(`slow_s`) and asks the navigator's `set_speed_limit(cap_m_s, slow_s,
reason="stairs")`. Accepted: nothing else (event `stairs_slow` how `cap`);
each later `seen` or `confirmed` keeps the slow window open and asks the cap
again once half its window has gone, so it never lapses beside the flight.
Refused, unsupported or raising (said once): the mission's own goal is
cancelled (`_cancel()`) and `_stairs_hold()` returns WAIT for `hold_s` (event
`stairs_slow` how `hold`). The hold stops the robot and gives the VLM its
look; it never confirms (a confirming look comes from another spot). With no
cap served, or a renewal refused, a strip still in view brings the stop and
hold again once every `slow_s`; renewals count apart (`cap_renewed`,
`cap_renew_refused`). The VLM is asked once per strip while it is
provisional; its answer is read by `poll_vlm()` on later ticks, which also
asks for a strip refused one while another was out, if it is in this frame.
A new map resets the strips with the hazard list. nav2's discs carry at most
`NAV_MAX_TTL_S` (600 s, the robot server's `HAZARD_MAX_TTL_S`, pinned equal by
a test); a confirmed strip lives on through the 30 s resend. While
`slowed()`, explore's own FORWARD and REVERSE verbs (`_verb`) go no faster
than `verb_speed`. The strip's points are ordinary hazards from there on:
zones, the escape gate, and nav2's keepout discs. Events: `stairs` (`kind`
new or confirmed, `strip`, `x_m`, `y_m`, `points`), `stairs_slow`,
`stairs_vlm_asked`, `stairs_vlm`. MissionRunner builds it from
`stairs_watch` (and builds the hazard list for it, even with
`explore_hazards: off`); `off` builds nothing. Steers and slows; never a
veto.

**Drop zones (3.249).** With `explore_drops: on` (the default) the agent holds a
`DropConfirm` (`agent.drops`). Each tick with a usable pose
(`_update_drops`, before `_update_hazards`) it reads this tick's grid's
`drop` block; `drop_points()` turns each zone of an evidence-mode block
(`mode: evidence`, `ZONE_RANGE`, `kind: edge`, `below: true`) into a house
point (`distance_cm` from the lens, `origin_x_cm` ahead of the centre, on
the column's bearing plus `pan_deg`). A point is confirmed when evidence
lands within `DROP_LINK_M` (0.10 m) of a pending one first seen from a robot
position `DROP_BASE_M` (0.15 m) or more away (pending points forgotten after
`DROP_PENDING_S` 10 s, at most 512); a new `map_id` empties the pending set.
A confirmed point is added to the hazard list (made here if none yet) as
source `drop` with `ttl_s` `DROP_TTL_S` (3,600 s), event `hazard`
(`source: drop`). From there it is an ordinary hazard: a zone explore keeps
goals and its own moves out of, and a keepout disc `_tell_nav()` posts. A
block in any other mode marks nothing. Steers only; the veto is the drop
guard's evidence mode in the robot server.

**Floor targets (3.365).** With `explore_floor_range: on` the agent and its
`ArrivalCheck` hold the camera's floor-contact geometry (`floor_camera`, the
`hazard_camera_*` keys). A sighting's range is the floor contact's
(`_floor_range`: the simulator's detection carries `floor_range_m` when
`SIM_FLOOR_RANGE_SIGMA` is set; a real frame's comes from perception's `box`,
`image_size` and `tilt_deg` through `floor_eye.target_floor_range`, none
without a tilt or for the local VLM's boxless yes) when the lidar has none or
reads past it by more than `FLOOR_PAST_M` (0.30 m: the wall behind a target
under the lidar's plane); else the lidar's, as before. Floor-ranged sightings
are also kept in `_floor_sighted` (at most `PIN_WINDOW`, 200), and while any
exist an approach aims at `_pinned`: the median of those within `SUPPORT_M` of
the best-supported one (ties to the newest), and `_keeps_approach` counts its
support over them. A refused place leaves both lists. With none, or off, the
sighting itself, as before. Since 3.374.B (3.365's Thermos findings 1 and 3)
`_pinned` gives a sighting the lidar ranged more than `SUPPORT_M` from the pin
its own place (a moved target, a second one), and a floor-ranged sighting
older than `PIN_MAX_AGE_S` (60 s) no longer votes. `ArrivalCheck` takes the
floor contact as the range when every finite beam of its window lies past it
by more than `FLOOR_PAST_M`, and at least one beam returns (3.374.B, Thermos
finding 2: a window with no return never arrives on the camera alone by this
rule) (readout `range_from: floor`); a window half on a jamb stays an edge.
Measured in `evaluations/floor-target-3365/`; off until 3.365's criteria are
met.

**Arrival on a low target (3.374.B).** With `arrival_low_target: on`
MissionRunner sets the `ArrivalCheck`'s `floor_camera` (unless
`explore_floor_range` already has), its `low_target` and `mission_fn`, and the
agent's `low_target`; explore's pinning stays `explore_floor_range`'s. On a
perception frame `ArrivalCheck` then reads, in order: B3, returns within
`ARRIVAL_AGREE_M` (0.10 m) of the camera's floor range are the target, the
range their median, never an edge (`range_from: lidar+floor`); B2, a centred
box whose bottom is within `ARRIVAL_BOTTOM_PX` (2 px) of the frame's bottom
and whose `box_share` is at least `ARRIVAL_BOTTOM_SHARE` (0.02) counts as
within the radius when the bottom row's floor cast (known tilt only) is
(`range_from: bottom_edge`, the range that cast); then 3.365's floor stand-in;
else the lidar (`range_from: lidar`). The readout also carries `floor_m`.
Every call logs one INFO line, `arrival_frame {json}` with the mission, state,
reason, range, `range_from`, `floor_m`, bearing and streak (B5; logger
`brain.arrival`; a line that fails to write is dropped). In `_close_in` (B4),
a frame whose readout is `approaching` with a streak of 1 or more answers
`WAIT` (the next frame is judged from the same place), and a FORWARD whose
readout's `range_m` or `floor_m` is within `CLOSE_IN_NEAR_M` (0.6 m) is a
`CLOSE_IN_STEP_M` (8 cm) step at the verb's speed 50 (`duration` from
`verb_speed_m_s` and the body's `step_m`). The camera tilt for finds (B1) is
the robot server's `ROBOT_CAMERA_TILT_DEG`. Measured in
`evaluations/arrival-3374/` (A2: on, tilt -15, `SIM_DETECTION_BOX=on`).

**Felt obstacles (3.263).** With `explore_felt: on` (the default) the agent holds a
`SlipWatch` (`agent.felt`). Each tick a goal is live and its state readable,
after the goal poll, `_felt_stall()` reads the body's odometry
(`RobotInterface.get_odometry()`), the world's pose and the clock together
(`_odo_pose()`; the tick's own pose was read before the poll) and samples
the watch; it is reset at every send. A verdict marks a felt obstacle ahead
(`_mark_felt()`; nav2 does not reverse, `allow_reversing: false`) -- astern
when the body's wheels turn backwards at that moment (`_travel_sign()`,
`get_wheel_state()`: nav2's BackUp recovery; a body that cannot say is taken
as forward) -- puts
`felt` and `veto_why` ("felt: the wheels W m, the pose P m in S s") on the
goal and ends it `stalled` at once (checked after 3.245's veto rule
and before `STALL_S`). `_goal_ended()` then takes the wedged path with
`again` forced true (the place charged one retry failure however far the
robot got; an approach in the band backs out rather than counting a plain
failure), and records the goal and its mark in `_felt_goals`. Each of
explore's own FORWARD and REVERSE moves (an escape's, a creep, a nudge, a
back-off) is judged whole too (`_verb()` -> `_verb_felt()`, `verb_slip()`
on the odometry and pose before and after) and marks ahead or astern; that
judgement never raises. **The mark:** a hazard, source `felt`, label `felt`,
`FELT_TTL_S` (600 s), centred `felt_ahead_m()` (the body's half-length plus `HALF_M`)
from the pose, so its 0.30 m square starts at the bumper; a felt point
inside another source's hazard zone is held by that hazard, its life left
alone (a camera sock is not stretched to 600 s), and a felt point within
`FELT_MERGE_M` (0.20 m; 0.30 until the live run: a contact 0.23 m off the mark was snapped onto it five times) of a live felt mark refreshes that mark rather than
adding one (the holding hazard's centre is what `_felt_goals` keeps). The hazard list is made at the
first mark (with the pose's `map_id` as its frame) and published at once
(`_publish_hazards()`, the tail of `_update_hazards()`: explore's zones,
`_tell_nav()`'s keepout discs), so an escape move later in the same tick
consults it. From there it is an ordinary hazard: goal choice and reach treat
it as a wall, `_onto_hazard()` refuses an own straight move into it (so 3.85's
FORWARD after a refused REVERSE is not driven into what was felt), nav2 plans
round its disc. Two differences: `_onto_hazard()` never gates a **turn** on a
felt mark (its sideways extent is a guess, a pivot moves a front corner at
most 4.4 cm forward, and refusing turns would leave no way out when the
retrace refuses the REVERSE); and it is in `SWEPT_SOURCES`, so it is dropped
when the chassis later covers it -- the lidar's free is never taken as
clearing it, its plane passing over what was felt. **No re-send:** `_send()`
refuses a goal within the retry radius of one in `_felt_goals` whose
straight segment from the robot crosses that goal's mark (still live, under
`FELT_FRESH_S`, 120 s, old) grown by the chassis' half-width
(`_through_felt()`, `felt_mod.crosses()`): the place is charged a retry
failure, event `goal_through_felt`, `felt_resends_refused` -- but never
the failure that drops it: one short of the retry limit
(`_felt_charge_ok()`) the place only cools again from now, uncharged
(`_felt_cool()`), until the mark is no longer fresh. A
straight move is judged on the pose read just after it returns; a lagging
pose reads short, but a FORWARD reads as slip only when the pose shows under
30 % of the claim, and `RosWorld` reports a pose over 1 s old unusable. Events `felt`
(`x_m`, `y_m`, `new`, `way`, `during`: `goal` or the verb, and the verdict's
`wheel_m`, `world_m`, `span_s`). `felt_stats()` (`events`, `marks`,
`resends_refused`) is the mission status's `explore.felt` when on. Steers
only: `robot/safety.py` never reads a felt mark (pinned by a test).

**A lip the robot was refused at (3.260.L).** With `explore_lip_marks: on`
(`agent.lips_on`; **off by default in every mode**, M61: nothing is read,
marked or sent) a goal of the mission's own that ends other than `succeeded`
after a `drop_edge` run of at least `PRESS_S` (2 s, `_edge_press()`, last
refused within `EDGE_RECENT_S`) marks the edge inside `_goal_ended()`
(`_mark_lip()`). `lips.edge_points()` reads `drop_clearance()` once, so the
brain's own drop guard is at this pose (a guard that did not fold gives no
point), then takes its remembered samples in
the corridor ahead (and one 5 cm cell beside it), those chained to them at
`LIP_LINK_CM`, one every `STEP_M` (0.10 m), nearest first. No sample: nothing
is marked (event `lip_none`). **The mark** is a hazard, source and label
`lip`, half `LIP_HALF_M` (0.08 m; nav2's disc and explore's zone 0.20 m on
the Rover), `LIP_TTL_S` (600 s), at most `LIP_CAP` (32), added by
`HazardList.add_lip()`: a point within `LIP_SAME_M` (0.05 m) of a live lip
refreshes it; no other source's point refreshes a lip or is held by one, and a
lip never pushes out another source's hazard (a full list drops a lip first).
It is published at once (`_publish_hazards()`), so nav2 has the discs before
the next goal is chosen; each carries `core_m`, so one the robot stands in is
drawn shrunk, and the set is posted again when it has left (`_nav_from_lips`)
or moved 4 cm deeper. A disc over the dock or its staging point, or within
0.10 m (`CLEAR_TOL_M`) of one, is never sent (`lip_clear_of`, the runner's).
* A lip gates none of explore's own moves (`_onto_hazard()`): the drop guard does.
* **A goal inside a mark** is refused, not moved, and not charged (event
  `goal_at_lip`): the place, and an approach's sighting with it, is held in
  `RetryBook.lip_aside` (within `ASIDE_M`, 0.20 m)
  until no live mark covers the goal. An approach stops on a band cell outside
  the marks when there is one (`_band_point()`); a held sighting still takes
  the close-in, which sends no goal; a carried place whose cell is inside a
  mark is kept, not spent, and a held sighting does not block one.
* **No way round.** A goal nav2 ends `aborted` or `rejected`, the robot
  unmoved, no drop press, with a mark alive, queues its escape uncharged, at
  most `FREE_ESCAPES` (3) a mission; the place is charged as ever, and
  dropping the marks takes those charges back (`RetryBook.forgive()`). A set
  nav2 did not take is posted again after `REPOST_S` (5 s), an empty one too. Before an escape is charged as
  boxed in, and once nothing is left to try or cool, the marks are
  dropped, the held places with them, and the search goes on:
  `_let_go_lips()`, **once a mission** (event `lips_released`). So neither a
  held place nor a mark keeps a mission going more than once.
* **The trip home** (`brain/dock.py` `goal_failed`, set only when on): the
  marks stay. The first drop refusal of the trip at an edge not yet marked
  marks it; one with no edge remembered changes nothing; any other failed
  goal, a goal nav2 will not take, or a second refusal drops every mark, once
  a trip, and that try is not counted (`lips_go_home()`, `lips_home_failed()`).
  An edge is marked when a live lip is within `STEP_M` of its nearest point.
  `lips_home_step()` runs each step of the trip: the floor memory kept at the
  robot's pose, and the set posted when due (nothing is sent under the
  runner's lock).
`lip_stats()` (`marks`, `none`, `aside`, `released`, `free_escapes`) is the
status's `explore.lips` when on. A replay (`control/mission_replay.py`) does
not take the key: a mission recorded with it on replays as off. Steers only:
`robot/safety.py` never reads a mark.

**Driven and held (3.230.C).** With `explore_held: on` (`agent.held_on`;
off by default) the agent reads the robot server's `held` on each goal poll
(`_goal_state()`; [control API](../control-api/ENGINEERING.md)) into the
goal, and `_held_stall()` runs after 3.245's veto rule and before 3.263's
slip rule: a `held` whose `verdict` is `traction` and `delivered` true, with
a usable pose, marks a felt obstacle through `_mark_felt()` (ahead, astern
for a negative `setpoint_m_s`; the event `felt` carries `cause: "held"`,
`during: "goal"`, `for_s`, `setpoint_m_s`, `wheel_m`, `clearance_cm`,
`clearance_source`), puts `felt` and `veto_why` ("held: setpoint V m/s
delivered, the wheels W m in S s") on the goal and ends it `stalled` at once,
so the rest is 3.263's path exactly (wedged, `again`, `_felt_goals`, no
re-send across a fresh mark). Any other verdict (`not_delivered`, 3.230.A's
H2) is a fault: event `held_fault` and a WARNING once per goal,
`held_faults`, never a mark, the goal left to the other rules. Each of
explore's own FORWARD and REVERSE moves is judged too (`_verb()` ->
`_verb_held()`, never raises): a result whose `stopped_short` is `stalled`
(3.35 in direct mode and the simulator) or a refusal naming "the wheels did
not carry it out" (the ROS path, `_refuse_if_nothing_achieved()`), with the
clearance that way open past the bar below both just before the move
(`_held_way_open()`, in `_verb()`) and after it (shut either time, it is
the vet's or a passer-by's: C4 (ii)), marks ahead or astern (`by`:
`stalled` or `ros`). Neither a close-in's move (`gate=False`) nor a hold
whose mark would land within `APPROACH_STANDOFF_M` of the live approach or
sighting (`_held_at_target()`: a low target may be what holds it) is
judged, on a goal or an own move.
`held_events` counts verdicts acted on; `felt_stats()` adds `held` and
`held_faults` when on. The ROS-path bar is the one the safety layer vetted
the move at (`required_clearance_cm()` at the verb's own speed, creep or
not, never under `min_distance_cm`) plus `FORWARD_GAIN_CM`: at
`min_distance_cm` alone, two speed-100 verbs the vet stopped in
`tests/ros_verb_sweep.py`'s sweep read as holds (3.230.C, C4 (ii)).

**The bounded climb (3.230.C, `explore_climb`, off by default; needs
`explore_held`).** `agent.climb_on`. A forward traction hold -- a goal's
`held` or an own FORWARD that `_verb_held()` judged held -- is first offered
one climb when `_climb_ok()`: the pose usable, no climb queued within
`CLIMB_PLACE_M` (0.45 m) earlier in the mission (any outcome: at most one a
place), and `forward_clearance()` unbounded or at least the bar at the
climb's speed plus `CLIMB_LENGTH_M` (0.30 m). `_climb_queue()` records the
place (`_climbs`, event `climb_queued`). For a goal, `_held_stall()` puts
`climb` on it instead of a mark and ends it `stalled`; `_goal_ended()` then
queues `("CLIMB", target, kind, info)` alone (no wedge, no retry charge, no
escape yet) and returns. For an own move the item goes to the front of the
queue, unmarked. `_do_climb()` runs one `_verb("FORWARD", speed=CLIMB_SPEED
(50: 0.30 m/s), duration=CLIMB_DURATION_S (0.5: one 0.30 m verb step))` --
the hazard gate and `check_and_execute()` as any move (rule 4; the tilt
guard's per-period refusal included), `_verb_held()` silenced for it
(`_climbing`). It is pushed only from within `CLIMB_AT_M` (0.10 m) of where it was
queued and with `_climb_clear()` still true; else nothing is sent
(`executed` False). Crossed: executed, not `stalled`, the odometry's path
grew at least `CLIMB_CROSSED_M` (0.10 m) and the world's pose moved at
least half that when usable (wheels spinning on the lip are not a
crossing); event `climb` (`crossed`, `moved_m`, `stalled`). Otherwise a
felt mark at the lip (`during: climb`, `climbed: True`), and for a goal
the place charged one retry failure, `_wedged`, `_note_held()` and
`_room_failed()` as 3.263's felt goal is, `_felt_goals` keyed on the goal's
own point (an approach's standoff), then `_queue_escape("held")`. A queued climb counts as an
escape for the glimpse rule (`escaping`). The odometry cannot tell crossing
the lip from driving off it sideways (a nav turn while held): either frees
the robot, and only the first is a crossing.

**A held mark's reach, kept with the map (3.230.D, `agent.held_keep`, off;
needs `held_on`).** Off, a held mark is 3.230.C's exactly. On (`_keeping()`):
* `_mark_felt()` labels a held verdict's mark `hazards.HELD_LABEL` (a held
  verdict on a slip mark relabels it, `HazardList.relabel()`), and
  `_tell_nav()` posts such a mark at `_held_r_m()` =
  `hazards.held_keepout_r_m(body.footprint)` (0.321 m on the Rover: the
  mark's half-size 0.15 plus the chassis' circumscribed radius, the reach of
  a turning chassis, never past the server's 0.5 m; 3.230.C's returns were turns beside a 0.27 m disc) with
  `core_m` `HELD_CORE_M` (0.15), which the robot server draws smaller rather
  than leave out while the robot stands in it ([control API](../control-api/ENGINEERING.md),
  `PUT /world/hazards`). The held discs a post was made from inside are kept
  with the robot's distance then (`_nav_from_inside`), and `_publish_hazards()`
  posts again on the first tick the robot is farther than that radius
  from one of them (the whole disc replaces the shrunk one) or nearer than
  that distance less half `INSIDE_CLEAR_M` (a move deeper: the shrunk disc no
  longer clears the centre). The server's clearance is from the centre:
  nav2's planner plans the centre, and the keepout is on the global costmap
  only, which its controller does not check against the footprint. Every other hazard is posted as before.
* `_save_held()` saves each held mark (not one within `FELT_MERGE_M` of one
  saved this mission) through `held_sink(frame_id, add=[(x, y)], drop=[], reach_m=_held_r_m())`
  (the saved square's half-side is `reach_m` less the bridge's 0.05 m growth;
  `keep_held`'s default reach is the Rover's 0.321)
  for the saved map the pose's `frame_id` names: no sink, no `frame_id` or
  off saves nothing; a sink that raises is counted (`held_save_failed`,
  event `held_not_saved`, one WARNING a mission) and the mark still steers.
  Event `held_saved` (`added`, `capped`); `held_saved` counts new zones. The
  sink is `control/nogo_store.py` `NoGoStore.keep_held()` (a robot-made
  zone, [world engineering](../world/ENGINEERING.md)); the next mission on
  that map gets it back as a zone through 3.161's path (`set_zones()`, the
  robot server's copy, the bridge's `/nav/zones`).
* `_drop_covered_held()` (each tick, in `_update_hazards()`): a zone in this
  mission's set with `by: "robot"` whose centre the chassis covers (3.252's
  `_under_body()`) on two ticks running is dropped from the store through the sink, once
  (`held_zones_dropped`, event `held_zone_dropped`); this mission keeps it,
  as the runner's set and the bridge do. A failed drop is tried again after
  `NAV_RESEND_S`, warned once a mission.
The sink is wired by the brain service (`control/brain_server.py`) and the
key by `brain_config`/`MissionRunner`; the sink passes the saved dock, so a
mark over the dock's last leg is not saved (`keep_held(dock=)`); all owed while 3.263 fences those
files (`3.230-mat-edge-stuck.md`, D's results). Instrument:
`evaluations/mat-stall-3230/d_sweep.py`; tests: `tests/test_keepout_3230d.py`.

**A person's room names (3.160).** `brain/room_names.py` keeps the rooms a
person named on the twin, one file per saved map (`<ROOM_NAMES_DIR>/<frame_id>.json`,
default `recordings/room-names`, atomic and fsynced; local only), each room
as its cells on a fixed 0.10 m grid in the saved map's frame. `RoomLabeller`
reads them by the pose's `frame_id`: inside a named room it asks nothing
(no paid `/room` call), and `layer()` gives every floor cell of a named room
the person's name, per cell, over any model's label (`layer.person` lists
them; `status.person_named` too). Per cell, not per cut room: the cut merges
rooms across wide doorways, and naming by cut room (a cut room 60% inside a
stored room) kept 6 of 15 rooms of `scaled_house` after a re-map in 3.160.B's
test, against 15 of 15 per cell. The 60% overlap (`MATCH_FRACTION`) is kept only for the
editor (which stored room a cut room is); `placed()` asks instead that 40% of a
stored room's cells (`PLACED_FRACTION`) are still free floor (a stored room whose
floor the map no longer has is listed unplaced, never guessed onto a
neighbour). No `frame_id` (the simulator's own world, no saved map) or no
names: the labeller is exactly as before (`tests/test_room_names.py`).

A find with no labeller (`find_room_labels` off, or skipped for a flat
prior) reads the names too (3.160.D): under `explore_goal_policy: rooms` the
runner hands the agent `goal_labels` = `MissionRunner._name_labels`, the
person's named rooms only (`RoomLabeller._with_person` over an empty model
layer) on the same 0.30 m coarse map, cut again when the map, the `frame_id`
or the names (`rev`, each room's name and size) change. It asks nothing (no
frame, no `/room` call). The `frame_id` is the pose's; an unusable pose
(or a pose fetch that raises) keeps the one this mission last read, so a
SLAM dropout does not flap the types. No saved map, no named room or a store that raises: None, the
mission exactly as with no names; `status.room_labels.person_rooms` counts
the named rooms the last choice placed on the live map (absent at 0;
`tests/test_room_names_find.py`). Known limit, shared with the survey's
`layer()`: a named room `placed()` would list unplaced after a re-map is
still painted where its cells lie.

**Room types without case (3.183.B).** `RoomGoalPolicy.extend` lowers every
goal's room type (and strips its edge spaces, as `hint_matches` does) before the
hint and the prior read it, as `__init__` lowers the prior's keys: a person's room named "Kitchen" (3.160.D) reads as the prior's
"kitchen", where it read as no type before. A type the prior does not name still
reads as none. `tests/test_goal_policy_case_3183.py`.

**Synonym names (3.185).** After the hint is applied, a goal type that is not
itself a key of the target's prior is read through the shared vocabulary
(`_prior_type()` -> `brain/request.py` `canonical_room`, a whole-name lookup):
"Lounge" or "Den" reads as "living room", "Master Bedroom" as "bedroom", if the
prior names that type; otherwise none. The order keeps a name hint on the
room's own name at its 1.0. A name that only contains a room word ("Kids Den",
"Bathroom Closet") is not that room; the vocabulary is not edited here.
`tests/test_goal_policy_synonyms_3185.py`.

**A find's cloud room prior (3.190.C).** Behind `find_prior_source`
(`off`, the default, or `cloud`). The shipped prior knows ten targets; any
other target reads `{}` and every goal type reads as no type. With the key
on, `brain_server`'s start (`_room_prior_at_start`) asks once (the route's
request, reply and model: [cloud-vision](../cloud-vision/ENGINEERING.md),
"Interfaces", `POST /room-prior`), and only
when it can act: a find, explore choosing goals with the `rooms` policy, a
target (lower case) not in the shipped prior (`goal_policy.shipped_rooms_prior`),
and a room-label layer -- rooms a person named on the loaded saved map, or
the find's own asks (which, for a target the shipped prior lacks, 3.116
amendment 7 skips: so in practice the names). `brain/room_prior.py` holds
3.116.C's question and reply check, moved unchanged (the harness imports
them): one JSON object, exactly the four types, each in [0, 1]; anything else
is no prior. The cache (`ROOM_PRIOR_CACHE`, default
recordings/room-prior.json, git-ignored and made at run time) is keyed by model id then target
(lower case, single spaces), in `llm_prior.json`'s shape, so 3.116.C's file
can seed it; every reply the model gave is kept, parsed or not; a failed
call and a reply cut short (`stop` not `end_turn`/`stop_sequence`) are not.
Each reply is filed under the model that gave it, and the cache records that
model (`_served_model`) and is read under it (`MODEL_ID` until the service has answered once; the
service's own default is `ROOM_MODEL_ID`, in [cloud-vision](../cloud-vision/ENGINEERING.md),
"Parameters and configuration"), so a deployment on another model still
hits its own replies. The call (`prior_at_start`) runs on a daemon thread and
the start waits at most `find_prior_timeout_s` (4 s, the section's
proposal): a reply after the deadline is cached for the next find and never
reaches this mission, in the cache the call was made for (`prior_at_start`
names the path once at its start; 3.385.E fix11: a late reply once landed in
whichever cache `ROOM_PRIOR_CACHE` named when it came back); a start that finds a call for its target still running
waits on it rather than paying again (the cache is read again under the
lock before a call is claimed); a call paid for and not kept -- past its own
HTTP deadline (3 x the start's), a 5xx, a reply cut short or filtered, a
cache that cannot be written -- cools that target for `COOL_S` (an hour, in
memory; a refused connection does not); a cache that cannot be written
still gives this mission the reply. Known limit: after a redeploy to
another model, targets cached under the model last served are read from it
until some target misses and the new model answers. The shipped prior is
matched on the normalised target, and `shipped` rates are filed under the
key the policy reads (a known target typed with stray spaces is never paid
for). The
result is `status.room_prior` (`{source: shipped | cloud | cache | none,
why, rates, model_id, acts}`; `why` with `none`: "not a find", "no explore
search", "explore_goal_policy is not 'rooms'", "no target object", "target
too long to ask", "no room-label layer", "no vision service", "timeout",
"unreachable", "http <code>", "error: <type>", "reply cut (<stop>)",
"failed recently (<cause>): not asked again yet", "reply is not a prior" or
"cached reply is not a prior"; `acts` whether it reaches a goal choice; null
with the key off; the report holds it only with the key on, and the metrics
row's `config.room_prior` is `source` or `none (<why>)`; the mission spec's
status list does not name it yet: that file is another open step's, so the
field is described here), handed to `MissionRunner(room_prior=)`, which
for `cloud`, `cache` or `shipped` puts the rates where the shipped prior's would be,
in this mission's own `RoomGoalPolicy` object (`goal_policy_for` loads a new
one each mission; the shipped file is never written). The asks decision
(`find_room_labels`' flat-prior skip) stays on the shipped prior. A typed
hint is applied on top (`hinted_prior`: the hinted type 1.0, the others the
cloud's rates). Off: no call, `status.room_prior` null, the report and the
metrics row without the key -- `dev`'s mission (3.190.C criterion 8: 0 of
200 differ). `tests/test_room_prior.py`, `tests/test_room_prior_start.py`.

**The planner in front of explore's goal choice (3.307.B2).** Behind
`planner` (`off` | `mock`, `control/brain_config.py`, env `PLANNER`;
`brain_server` passes it as `MissionRunner(planner=)`). Off builds nothing
and the mission is `dev`'s (3.307.B2 W1: 118 of 118 sweep rows identical).
On, the runner builds `planner_for(mode)` for an explore search only --
none for a policy that does not explore, and none under ask mode, where a
person picks each goal (`status.planner.why_not` says which) -- with a
`ThreadExecutor` timed on the mission's own clock (the clock its deadlines
are read on; a sweep passes `planner_executor=SimExecutor(...)`, and the
drills `planner_fault=`), and hands it to `ExploreAgent(planner=)`. The
hook, `ExploreAgent._planner_goal()`, sits in `_choose_next()`'s pooled
branch after the small-room goal and in front of the goal policy (ask mode,
first, never reaches it). Under the rule it returns at once when
`Planner.wants_candidates(now)` is False (no live goal, no call in flight,
none due: `choose()` would change nothing), so the rule builds no pool it
does not use. Otherwise it computes the pool once (`_pool()`), turns it
into the planner's candidates (`_planner_candidates()`: ids `<choice>.<i>`,
the pool's features unscaled, room types from the robot's own map -- the
pool's own under a room policy, else typed with `hint_cells` kept as it was)
and asks `choose()` with `blocked` = a retry failure or a set-aside place
there. A named candidate is sent through `_send_pooled()` (its `goal_sent`
carries `planner: <id>`), so the retry book, zones, hazards, nav2 and the
robot server's safety are untouched. No planner goal: the goal policy
chooses over the same pool (as `_learned_goal()`, without computing it
again), or under the rule the pool's set-aside notes are dropped and the
rule's own loop runs, exactly as without a planner. An exception from the
planner is logged and the choice goes on. `planner_ms` keeps the wall time
the hook adds to each choice it ran on (`planner_cost()`). The runner closes the
planner in `_end()`, in the same locked step as the outcome (no answer is
applied after it). `status.planner` is null with the key off, else `{mode,
built, why_not}` and, when built, `PlannerStats.as_dict()` (`calls`,
`failures`, `no_opinion`, `stale_answers`, `dropped_triggers`, `goals`,
`ended`, `applied`, `disabled`), `active`, the live `goal` and `cost_ms`; a
reported end's report carries the same block only with the key on. The model
is the mock: a statement about the plumbing and the mock's rule, never a
language model (3.307 A8). `tests/test_planner.py`,
`tests/test_planner_wiring.py`, `evaluations/planner-3307-b2/`.

**A find's room hint (3.176).** A start's `room_hint` (`{"type": t}` or
`{"name": n}`, `brain/request.py` `check_hint`) reaches `ExploreAgent.room_hint`
and, at each choice, `RoomGoalPolicy.extend(..., hint=)`. `hinted_prior()`
reads it as the target's own prior with every goal type the hint names set to
1.0 -- a type hint matches a goal's type through the vocabulary
(`canonical_room`: a room labelled "den" is a living room), a name hint the
person's room of that name, both without case -- and every other rate
unchanged. No hint, or no goal in the hinted room: the prior object itself,
so a find without a hint scores exactly as before (3.176.B S6: 0 of 200
differ). It can only reorder goals that carry room types: with no room-label
layer (no names and `find_room_labels` off) or under another policy it does
nothing, and `status.room_hint` says why. It never changes the asks decision
(`find_room_labels`' flat-prior skip reads the target's own prior) and never
ends a search by itself; but a hinted order can still run explore's frontiers
out first (3.176.B S7: 3 of 400 hinted missions ended `exhausted` where the
unhinted one found). Known limit: goal types are cut to `room_type`, so a name
hint ending in a number ("Bedroom 2") matches every room of that stem. `ExploreAgent.hint_cells` counts
the labelled cells in the hinted room on the map the last choice was typed on
(`_goal_types`), never "absent": the map is discovered. The sentence a person
types is read by `brain/request.py` `parse()` (rules, no model: the target,
colour and size words, one room or none; 3.176.A's vocabulary; since 3.176.E
also polite and indirect openings, a greeting closed by a comma, a modal after
the thing, a room said before it, and "look ... for X"), served by the
brain's `POST /mission/request/parse` (mission spec);
`tests/test_request.py`.


**Explore asks a person (3.88 A).** With `explore_ask` on (brain config,
or a start's own `explore_ask`; policy `explore` only, a tiered search never asks and a start that
says so is refused), `MissionRunner` gives `ExploreAgent` a
`GoalAsk` (timeout `explore_ask_timeout_s`, 60 s) and a `choice_sink`. Then
`_choose_next` calls `_open_ask` where the rule or `_learned_goal` would
send: the same pool as 3.65 (`_pool()`, frontiers first in the rule's order,
then view gaps), published as `status.explore.ask` -- each candidate `{id:
"<choice>.<index>", kind, x_m, y_m, path_m, rank, features}` (features by
`GOAL_FEATURES` name, plus `ROOM_FEATURES` under the `rooms` policy, rounded to 4 places) -- with `default` the rule's pick (the
pool's first) or, under a learned policy, its `best()`. Nothing is sent and
the step is a WAIT; choice time (`choice_ms`) ends at the opening. Later ticks
reach `_answer_ask` from `_next_frontier`: a pick taken by
`GoalAsk.pick()` (`person`), or the default once `timeout_s` has passed
(`rule_timeout`), is sent by `_send_pooled` with `picked_by` and `pick` on
its `goal_sent` event, and once nav2's goal is accepted, recorded
(`_record_choice`: choice, step, pose, every candidate's features, default,
pick, by, `waited_s`; the runner adds `mission_id` and `house`) -- a record
is a choice carried out. A send refused before nav2 saw it is sent
again on later ticks, and each attempt re-checks the retry book; a pick no
longer available withdraws the choice. A tick that does not come back to the
choice withdraws it unrecorded (`ask_withdrawn`) if it acted (any result but
WAIT), ran a queued verb (`_do_pending` marks it) or left one queued, or
saw the target (`_sighting`); a plain wait elsewhere leaves it open with
its ids. While waiting, `_probe_authority()` centres the camera
every `ASK_PROBE_S` (1 s): it moves nothing, and a person's Stop latch or a
person holding the robot is refused by name and ends the mission as the
next goal would on `dev`; the mission's own goal holding the robot or a
veto is ignored. Events: `ask_opened`, `goal_picked`, `ask_withdrawn`.

Arrival reads the scan in the body frame using the robot's lidar offset
(`describe()`'s `lidar.x_m`: `GET /body` through `RemoteRobot`, read once per
check, Y8 3.278), as do the floor band's points (`hazards.band_points`), the
inventory's returns and the tiered policy's arrival-frame check (handed the
robot's `describe` with its scan reader); its value is in the canonical chassis table,
[platform](../platform/ENGINEERING.md) "Parameters and configuration".

## Procedures

**Run the policy suites** (free, no models, no network):

```bash
pytest tests/test_agent.py tests/test_mission_agent.py tests/test_object_search.py \
       tests/test_vision_policy.py tests/test_tiered.py tests/test_bearing_turns.py \
       tests/test_arrival.py tests/test_arrival_confirmation.py tests/test_goal_pose.py tests/test_memory.py tests/test_rooms.py -q
```

The sweeps in `tests/test_bearing_turns.py` and `tests/test_arrival.py`
run hundreds of in-process missions; expect them to dominate the time.

**Print the R1 A/B:** `python -m tests.demo_hold_bearing_ab` (about 50 s when recorded; 117 s on 2026-12-02, cloud box).
It builds the scaled house since handoff 5b -- it had been building the
starter house around the scaled-house coordinates `test_bearing_turns.py`
moved to in 3.32. **Recorded 2026-10-03**, 16 starts, 60 steps, cells closed
/ reversals: detector every frame, sized 6.36 / 0.2 (hold-bearing the
same), quarter turns -0.29 / 12.3; detector 1 frame in 3, sized 4.48 / 0.2,
with hold-bearing 4.95 / 0.2 (4.88 / 0.2 re-run 2026-12-02), quarter 0.69 / 8.2. R1's conclusion holds:
sized turns dominate, and dead-reckoning adds about half a cell only when
the detector misses frames; `tier_hold_bearing` stays off.

**Run the free explorer:** `python -m tests.demo_active_search`. It builds
`ObjectSearchAgent` with the world `world/factory.py` gives the robot (as
`robot/server.py` does) and `min_distance_cm=30`. Expected, starter house:
`FOUND: red backpack in the hallway, at step 60` -- the reference hunt
(`tests/data/frontier_trace_centred.json`, 61 steps). **Failure signatures:**
`NOT FOUND after 150 steps` with no `Blocked` lines means the agent got no
world (the right-hand rule wanders); a run of `Blocked LEFT ... (scan_footprint)`
lines means a refused turn is being chosen again (handoff 5a, fixed
2026-10-03; `tests/test_refused_turn_loop.py`).

**A refused move is not offered again until a move executes** (handoff 5a).
`MissionAgent.decide()` drops from its options any of FORWARD, LEFT, RIGHT
refused since the last executed movement (`_refused_since_last_move()`; a
STOP or a camera peek does not clear it). With nothing left it falls to the
boxed-in fallback (`ConstrainedAgent`'s stuck-breaker). Before this, the
side ray cleared a side at `side_clearance_cm` while the pivot guard (3.19)
refused the swept corner, and the agent chose the same refused LEFT 130
times in one demo run.

**Run a tiered mission over a recorded walk** (paid on every trigger, needs
`VISION_URL` and `pip install -r requirements-perception.txt`):
`python -m tests.demo_replay_mission <walk dir> "red backpack" --policy tiered`.
Expect the trigger beside each step and a calls-and-frames counter at the end.
**This caveat's canonical home is here; other specs link to it.** A replay
has no scan, so arrival is never judged, and under the shipped asynchronous
tier a landed cloud `target_reached` cannot end the mission either (see the
scene's `important_objects` row). The outcome is not a navigation result.

**Read a live mission** (`GET /mission/status`, mission domain):
`turns.spinning` true means mostly one-way turning with few reversals;
`tier.stats.frames_per_call` should sit well above 1 (6.1 measured 4-6x).
On a backend without a scan (teleop, replay), `arrival.state` reads
`approaching` ("target not detected") on frames with no detection, and
`not_judged` ("no range sensor") on frames with one. It never reads
`arrived` or `refused`. On a tiered mission with a scan, `refused` means the
lidar judged an arrival and the cloud did not confirm the target; `identity`
carries the cloud's reason, and the twin's Arrival row shows it in the
alert colour.

## Verification

| Test file (count 2026-12-02, `pytest --collect-only`) | What it pins, with recorded numbers |
|---|---|
| `tests/test_bearing_turns.py` (17) | Runs in the **scaled house** since 3.32 (`HOUSE = "scaled_house"`). R1: sized turns arrive from off-axis while quarter turns are the defect (relative bars). R1b: every search start sees the target within 12 steps and arrives. R1c: at 90% per-frame detection >= 95% of missions arrive. Spin guard counts degrees; stuck -> `blocked`; spin named a spin. **3.32 recorded only that these pass in the scaled house**; the numbers below are history |
| `tests/test_arrival.py` (14) | Uses `tests/test_bearing_turns.py`'s `_build()`, so the scaled house. **Recorded 2026-10-01 (PLAN 3.32, guarded verbs):** of missions that arrived, 69/69 (perfect detection), 689/689 (90%) and 677/689 = 98.3% (80%) end `found` (bar 95%); 0 false arrivals in 69 / 690 / 690; farthest `found` 0.51-0.52 m from the target's centre (bar 0.60 m, so 0.08 m of margin). **Re-measured 2026-10-02 with the arrival confirmation (handoff 1a) and a cloud that reports `target_visible`:** identical -- 69/69, 689/689, 677/689, 0 false, farthest 0.507/0.515/0.515 m. Also: not judged without scan, with a panned camera, or without local perception; two frames needed; range read at the bearing; edges refused |
| `tests/test_arrival_confirmation.py` (9) | Handoff 2026-10-02 1a, scaled house, cloud faked: the right object ends `found` after one `arrival_confirmation` call; a cloud that disagrees refuses the arrival (ends `blocked`, at most 2 confirmation calls); a false-positive run (absent, absent, detected...) cannot end `found` and the same run with an agreeing cloud does; the call is counted; at the call cap it refuses without calling. Spec review 3: under `async_cloud` the confirmation never overlaps a trigger call (peak concurrency 1 with a 0.2 s cloud); a `found` mission's `status.tier.stats` counts it; the paid step is logged `[cloud: arrival_confirmation]`; a refused mission's final `status.arrival` keeps `identity` and its end line does not say "obstructed" |
| `tests/test_sim_geometry_first.py` (8) | 3.91.D2, a started mission's `_guarded_confirm`: under a held cloud no the sim's geometry confirms the target and refuses another object, a spent cap's wait neither holds, pays nor starts its clock, a real frame keeps the free refusal, a Stop first leaves it undecided; the agent's own path routes the same way, a confirmer without `local_ok` included |
| `tests/test_sim_local_no.py` (9) | 3.143 fix V: a local no at a sim arrival on the target is the geometry's yes (VE asked, score kept, counted), on another object it stays VE's; a real frame's no is the local tier's; a local yes and an unable answer unchanged; an always-no local tier finds `home_first_floor`'s backpack in process; a frame no (3.91.C) and a band no (3.80.F) on a sim frame are not remembered, on a real frame they are |
| `tests/test_lip_marks_3260l.py` | 3.260.L: only a lip refreshes a lip, dedupe, the cap; the mark at a real lip in the simulator with a floor memory of the brain's own, posted before the next goal; no press, no edge or off marks nothing; no own move gated; the second post on leaving a disc; none over the dock; a goal inside a mark held aside uncharged, an approach's sighting too; the uncharged escape's limit; the one release before a boxed-in escape or the search's end, through `_choose_next()`; the trip home; the shipped config off |
| `tests/test_felt_3263.py` (31) | 3.263: `SlipWatch` (slip, driving, pivots, the span and the second sample, unusable inputs, a map change, a reboot, a SLAM snap, a turn about, the absolute cap, 10,000 synthetic level seconds with no verdict), `verb_slip`, `felt_point`, `crosses`; the simulator's slip (`slip_low`, a tall thing or slip off as before, the env); explore: a goal held by a board ends felt, marked, charged, published to zones and nav2; off marks nothing; no re-send across a fresh mark (charged up to one short of the limit, then cooled); a felt mark refuses a FORWARD, never a turn; a slipped FORWARD marks ahead; one board refreshes one mark; another source's hazard keeps its life; astern when the wheels turn back; the chassis sweeps a mark; the switch; the safety layer never reads a mark; the recorded runs (`evaluations/felt-3263/`). `tests/test_felt_sweep_3263.py` re-runs one paired start (SLOW_FILES); `tests/felt_sweep.py` is the instrument |
| `tests/test_near_field_3252.py` (37) | 3.252: N3d (pinned, FAILED as its bar reads): a sock or box first seen 15-40 cm past the bumper is stopped by the veto (no contact) but not marked until backed off to ~80 cm; a bad `SIM_DEPTH_PHANTOM` fails at start; a band zone nearer than `BAND_NEAR_CM` marks nothing; `drop_where()`; a camera or band hazard under the chassis swept and a point there never marked, a drop kept; `_onto_hazard()` skips a zone under the body but not a drop; `SIM_DEPTH_PHANTOM` parsed, off when unset, riding with the body into the veto; N3a: a sock approached from 1.0-1.5 m marked every time on clean depth (the veto stops 20.0 cm short), and with phantoms (the veto never lets it move) marked unless beyond the band's reach |
| `tests/test_refused_turn_loop.py` (3) | Handoff 5a, starter house: a refused turn is never chosen again from the same spot (was 130 times); with the world the active-search demo finds the backpack in 61 steps (the reference trace); with no world the boxed-in fallback runs instead of a refused LEFT alternating with STOP |
| `tests/test_tier_tree.py` (47) | 3.94: the tree module's statuses; on 10,000 seeded random states the tree's "what to do this frame" gives exactly the frozen code's scene and state (`tests/tiered_reference.py`), every rung exercised; "when to ask" (3.94.B) the same trigger and state on 10,000 random frame sequences, every trigger fired; "who to ask" (3.94.C) the same scene, state, stats and model calls through the whole `__call__` on 2,500 random runs of 1-10 frames (sync and async, local failures, cloud failures, the cap, calls in flight, a Stop mid-frame); `tier_tree` (3.94.D): the shipped yaml is today's values, seventeen bad trees refused at load (the arrival's band, the scan outside the bounds, a fractional turn, a required rung left out among them), explore's band and bounds kept, the band cap pinned to the arrival's, and order, numbers and `local_yes_at` each take effect; p90 under 1 ms a frame; `describe()` reads settings live; a ladder that chooses nothing raises |
| `tests/test_tier_remember_no.py` (86) | 3.91.C: a local no stops the steer and the questions about the candidate (off: 9 FORWARDs, staleness re-asks); released on a phone by 3 lost frames (not 2) or 20 s, with odometry by 0.5 m or 30 deg (not by time or loss), and by a yes; probation after a loss or time release until a yes, none after a move, ended by a spent cap; the box range (inclusive, unknown counts); the disagreement question once per candidate, the cloud's answer remembered, off without a local tier or with the bar off; a cloud no remembered sync and async; the taupe loop's shape (<= 1 reversal, <= 4 calls; off >= 5); the settings passed by the brain and bad ones refused; the review's fixes
(a yes arms nothing, a countable no settles a disagreement, a reset forgets it,
no hold timed across two clocks, a late no about an ended run, band frames
neither lost nor steered at, no disagreement with `remember_no` off, a far
no ends probation and a fabric-only one does not); review round 2 (a late
no while its run is being lost or, with odometry, after it ended; probation
ending with its run and with a dead local tier under a spent cap; an
unparsed cloud reply; the disagreement offline, sync and async; the hold
measured from the landing pose and stamp; masked frames out of the vote;
off counts nothing; `/health`); round 8 (with `remember_no` off a late
located yes still steers; a late yes under a higher tier's no steers nothing;
a spent cap with the cloud's no held waits, through the runner too); round 7 (a late yes about an ended run lifts
nothing, a far no ends only its own run's probation, the arrival refusal
reads this frame's perception, a spent cap asks the local tier); round 6 (a far no ends a local probation
with the cloud offline; only the cloud's own no about the run in view
refuses free; an arrival answer is about what was in view when asked); round 5 (through `MissionRunner`: the cloud
decides once it spoke, a held cloud no refuses free, nothing spoken asks the
local VLM first; `cloud_spoke` off with `remember_no` off and at a spent cap;
the arrival's cloud no remembered; a far bag both tiers refuse costs one call
on a phone; a sync cloud no marks its own frame refused); round 3 (a timeout while the bag is out of
view keeps probation for its return; probation reads false once its run is
lost); the tiers' order (a local yes does not lift the cloud's no nor steer
by its box, a cloud yes stands against a local no about its run, a local yes
on the cloud's probation asks the cloud, a local no keeps the cloud's rank,
the cap ends the cloud's probation, the order named in the hard rules) and
option (a) (a no that cannot tell asks the cloud at any P); review round 4
(an outranked track yes steers nothing, a cannot-tell no on the cloud's
probation still asks, a later cloud no ends its yes, a late yes escalates
only its own run, every scene says whether its candidate is refused, explore
neither sights nor closes in on one, the arrival is the cloud's once it
spoke -- `tests/test_local_arrival.py` -- and a new release frees the
question); review 2026-10-26 (with the cap spent an arrival waits on a held
cloud no at most `reject_hold_s` from its first wait, on the monotonic clock
whatever the stamps do, then the local tier; a new no restarts it).
`tests/test_tier_tree.py` compares the trees with C off |
| `tests/test_spin_guard_measured.py` (14) | 3.353.C: a 0.45 body (a `MockRobot` double: the sim has no pivot scrub) turns >= 700 deg before the guard, dev's count ~324; an exact body fires where it did; a held turn adds 0 and the 2.5 x ceiling still fires; a part-carried turn adds what it carried; no heading counts commanded exactly as dev and says so; the recorded sweep's numbers |
| `tests/test_tiered.py` (92) | triggers and hysteresis, call cap, staleness floor, async dispatch and epoch drop, an async failure reaching B3.2, landed verdicts shown once, local bearing beats a stale cloud goal, spin guard never overrides a sighting, timing on the worker |
| `tests/test_review_376k3.py` (5) | 3.76 K3: a failing cloud (not fatal, explore) hands a frame's question back to the local tier; no frame question goes out beside an arrival identity call still running, and it is asked once that ends (a candidate's edge too); close-in's refusals before an accepted goal do not count after it, and an estimate that flips still trips the bound |
| `tests/test_vision_policy.py` (39) | visible is not found; absent `obstacle_ahead` is `unknown`; room guess backfill and `searched_rooms`; the policy does not peek; replay missions |
| `tests/test_review_376l2.py` (6) | 3.76 L2: the same view on a shifted map origin adds no seen cells, and on a half-cell origin the seen centres map back to exactly the cells the camera saw; one room named two ways is one room, `unclear`/`unknown` none; the found frame is not turned away from; a room-label seed off the grid owns no floor; a Stop after the local identity check is undecided, not a refusal |
| `tests/test_agent.py`, `tests/test_mission_agent.py`, `tests/test_object_search.py` | constrained loop, frontier preference, look-around scan |
| `tests/test_goal_pose.py` (12), `tests/test_memory.py` (9), `tests/test_rooms.py` (7) | anchoring under rotation, honesty without range; memory completion; room matching |

**Starter-house history** (2026-09-25, before 3.32 moved the sweeps; kept
only so older plan entries can be read, not as today's record): R1 4.06 cells
closed / 0.6 reversals vs -1.23 / 4.8 for quarter turns; R1b 171 starts,
100% found / 100% arrive; R1c 98.3-98.6% arrival at 90% and 80% detection
over 690 missions each; 3.11 arrival 69/69, 676/678, 676/678, farthest
`found` 0.386 m. The R1 figure was re-measured in the scaled house on 2026-10-03 ("Print the R1 A/B" above). PLAN
3.5 records the demo's every-frame row falling from 4.06 to 3.69 once stuck
detection landed. That was also measured in the starter house.

**Checklist for a change:** measure through `MissionRunner` -> agent ->
`robot/safety.py` -> backend, never a harness that turns the robot itself;
pair any stability metric (reversals, `median_command_run`) with a progress
metric (distance closed, arrival); if a step size changes, re-check every
threshold counted in steps.

## Known gaps

- **3.307's planner (B2).** A goal is held by a fixed place, and a
  frontier's goal point moves as the map grows, so a goal usually ends
  `goal_achieved` after two or three sends when its region recentres, not
  when it is searched (Thermos on 3.307.B; carried to 3.307.C, where a real
  model's goals are measured). `close()` cannot cancel a call already sent
  (a paid call's cost, 3.307.C). With the mock on an unlabelled map the
  room arm never fires. The live-stack pair (uvicorn + nav2, key on and off)
  is owed: 3.307.B2 ran the brain's HTTP routes in process.

- **3.260.L's lip marks, off.** A mark closes a passage under about 43 cm
  beside a drop, and a false edge marks a place that is safe. What real OAK-D
  depth gives here is not known (the section says what is missing).
- **3.263's felt marks.** Only time (600 s) and the chassis covering the
  place clear a mark: the lidar passes over what was felt, and no floor-band
  clearing is built. A mark's sideways extent is a guess and can narrow a
  passage (3.263 run 2 lost two rooms so once). Slip during a pivot is
  not judged (a pivot adds no path), and the simulator models slip only on
  translation against a low cell.
- **3.91.C's cloud-only re-asks (criterion 7, failed on that arm).** On a
  phone a candidate lost for 3 frames is a new candidate, and perception's
  close-range blind spot loses the same bag that often: the taupe walk's
  replay re-asked the cloud 7 times (11 calls, bar 4). With the local tier
  first (3.80's order) it costs 2. A held cloud REVERSE stays the held goal
  while a no is held (the cloud's own search action).
- **3.91.C, open by the user's choice (2026-10-23):** with odometry a no is
  released only by moving or turning, so a robot that cannot (a refused
  pivot, a wedge) while facing the refused candidate asks nothing, not even
  staleness; the disagreement question is once per candidate run, so a far
  candidate lost and found again can be asked about again after each
  release. A held no does not stop arrival's rule (rule 4): a refused
  candidate centred inside the radius still gets the identity check -- since
  amendment 5 the cloud's, when the cloud has spoken about it. A cloud no
  held with odometry blocks the local VLM's box too (even with perception
  silent) until the body moves 0.5 m or turns 30 deg; option (a) costs one
  cloud call per candidate run and release, not per object (a far object
  flickering on a phone: 3 calls where `dev` made 0).

- **Explore's ask mode (3.88 A), kept as is after review:** the pool is
  frozen at the opening and sent up to `explore_ask_timeout_s` later with
  only the retry book re-checked, not the map (a mover or a SLAM shift in
  the meantime is nav2's abort and the retry rule, as for any goal); a pick
  the brain took can still be dropped unrecorded if the next tick acts first
  (a sighting), after the twin said it was taken; in process the timeout
  runs on sim time (live, on wall time); the pause is not bounded by the time
  limit, so an unattended ask mission runs up to 60 s longer per choice; a
  choice can offer dozens of candidates (61 in `home_first_floor`'s live
  check, mostly view gaps). Ask mode is for the plain `explore` policy (a
  find or a survey) only: a tiered search's questions would run on through
  a pause, and skipping them would hand its arrival the simulator's free
  scene (review round 2), so a tiered start with `explore_ask` is a 400.
- The room-level planner is not built; `MissionMemory.as_context()` feeds
  nothing.
- `tier_hold_bearing` is off; a 1-in-3 detector closes only ~1.6 cells and
  needs a range-anchored goal pose (R1, R1b).
- **Tiered phone walks end `max_steps` when they arrive** (P7e), by design:
  arrival needs the lidar, and a landed cloud `target_reached` is never
  applied ([architecture spec](../../policy/ARCHITECTURE.md), "The cloud
  confirms identity at arrival; the lidar decides distance").
- Arrival's panned-camera refusal reads `perception.pan_deg`, which is 0 for
  every sim frame: `sim/mock_robot.py`'s frame carries no `pan_deg`,
  `FrameReportedPipeline` builds `Perception` without one, and the sim's
  detection bearings are already camera-relative (`GridWorld.view_angle()`).
  So the refusal works on real frames only. Harmless today: `VisionAgent`
  never peeks and 3.20 centres the camera at mission start.
- **Local false positives steer.** One detected frame steers and the
  hysteresis gates only triggers (see "What the hysteresis does and does not
  gate"). Accepted by the 2026-10-02 decision; only `found` is guarded, at
  arrival.
- **A refused arrival leaves the robot parked.** The tier keeps steering at
  the object the cloud rejected, so the mission ends in front of it --
  `blocked` after 17-18 steps in both of `tests/test_arrival_confirmation.py`'s
  refused runs, having paid for one confirmation. Nothing turns the robot
  away from a rejected object.
