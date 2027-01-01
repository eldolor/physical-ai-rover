# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain_config.py

Reads the `brain:` block out of config/robot.yaml.

Deliberately not robot/factory.py's load_config(): importing that module
would drag the robot runtime (and, through it, the simulator) into the
brain process. The brain is an HTTP client of the robot and nothing more
-- see PLAN-brain-relocation.md's definition of done, item 3. The two
processes share one config *file* without sharing a code path.
"""

import math
import os
import re
from pathlib import Path

import yaml

_DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "robot.yaml"

DEFAULTS = {
    # Where the robot runtime is. This single key is the entire difference
    # between "brain on the Pi" and "brain on the MacBook".
    "robot_url": "http://127.0.0.1:8000",
    # Cloud vision service. Unused until Phase S2b ports the vision policy
    # into Python; carried here so the brain has one place to look for it.
    "vision_url": "",
    # Where WORLD state comes from -- `GET /world/pose` and `/world/map`
    # (`PLAN-mapping.md` N1). Empty means "the same place the robot is",
    # which is true today: `robot/server.py` serves both halves, so a brain
    # pointed at a robot needs no second URL.
    #
    # **It is a separate key because it is going to diverge.** The world's
    # routes are the ones `PLAN-ros-alignment.md` R5 moves behind the SLAM
    # bridge: at that point `slam_toolbox` answers the pose and the map from
    # its own container while the body still answers from the robot runtime,
    # and the only change on this side is this string. That is the test of
    # whether the ROS wall was drawn in the right place -- see
    # `control/remote_world.py`, which contains no hint that ROS exists.
    "world_url": "",
    # Which model answers /navigate for a mission that doesn't name one.
    # Empty means "no preference": the request omits model_id entirely and
    # the vision service applies its own default. This exists for the
    # headless case -- once B5 puts the brain on the Pi, a mission can start
    # with no twin in the loop to pick a model, and pinning one in config is
    # then the only way to say which. A POST /mission/start model_id
    # overrides it. Never guess a Bedrock model id here: the allow-list lives
    # in the vision service (GET /navigate/models) and is validated there.
    "navigate_model_id": "",
    # Which wording of the /navigate prompt a mission runs when it doesn't
    # name one. Same contract as navigate_model_id above, for the other lever:
    # empty means "no preference", the request omits prompt_variant, and the
    # vision service applies its own DEFAULT_PROMPT_VARIANT. Never guess a
    # name here either -- the allow-list lives in the vision service (GET
    # /navigate/models publishes it as `prompts`) and is validated there.
    "navigate_prompt_variant": "",
    # ---- policy: "tiered" (PLAN-onboard-perception.md 4.10, phase P2) ----
    # Which weights the local detector loads, and which CLIP encoder scores
    # the crops. Empty means brain/perceive.py's own defaults
    # (DEFAULT_DETECTOR, yoloe-11s-seg.pt since P23; DEFAULT_CLIP, RN50),
    # which is where the reasoning for each choice is written down --
    # 4.3.1 measured the detector on-chip and 4.9 chose the encoder. These
    # exist so a candidate model can be swapped WITHOUT editing code, which
    # is 4.7's promotion rule in its cheapest form: the name the twin shows
    # changes with it, and that is the experiment loop made watchable (6.3).
    "perception_detector": "",
    "perception_clip_model": "",
    # HISTORY: the CLIP margin used to be the gate (DEFAULT_MATCH_MARGIN,
    # 0.05, found ~2x too high on the 2026-09-07 corpus: true positives
    # banded at +0.016..+0.034). The gate is now the probability below;
    # `perception_match_margin` survives only as an override for sweeps.
    #
    # Exposed rather than lowered, deliberately. The corpus it was measured
    # on is the invalid standing-height one, and the negative column
    # overlaps -- so the number to ship is not yet known, and the way to
    # learn it is to vary this on a rig walk and read the margins off the
    # panel. Changing the default on that evidence would be the
    # NavigateModelId mistake again.
    # The gate: P(target | crop, texts). 0 means brain/perceive.py's
    # DEFAULT_MATCH_PROBABILITY (0.8), measured across two rig walks.
    "perception_match_probability": 0.0,
    # Override: threshold the raw CLIP margin instead. 0 means "use the
    # probability". Kept for sweeping the raw number on a new corpus -- it
    # is NOT comparable across target strings, which is why it stopped
    # being the gate.
    "perception_match_margin": 0.0,
    # Which of 4.2's crop paths a tiered mission takes: "auto" (the target's
    # COCO word decides -- 4.2's own rule), "label_gate" or "low_confidence".
    # The first valid rig walk measured "auto" losing 11 of 18 true positives
    # because YOLO relabels a close-up bottle as a `vase`; see
    # brain/perceive.py's CROP_PATHS note.
    "perception_crop_path": "",
    # 4.2's class-agnostic crop source, unioned with the detector's boxes.
    # Measured on the three-walk corpus: detector alone 86% recall, floor
    # mask alone 59%, BOTH 94% -- it is worse alone and better together.
    # Off by default because it is a third model per frame and 2.9's budget
    # says segmentation must not run at the detector's rate on the real part.
    "perception_floor_mask": False,
    # 6.1's hysteresis, in frames. 1 reproduces the naive trigger count
    # (2.8x); 2 is the measured 4.1x. Not tuning -- see brain/tiered.py.
    "tier_consecutive_frames": 2,
    # 3.90 A: the span in seconds that run must also cover when frames carry
    # capture stamps (the car's camera, the phone): today's two frames at the
    # 0.25 s tick. 0: counted only. Unstamped (sim) frames are counted only.
    "tier_sighting_span_s": 0.25,
    # 3.90 E: "combine frames" -- "off", "2of3" or "3of5". Off: today's
    # consecutive rule. A switch for comparing walks, not adopted.
    "tier_frame_vote": "off",
    # How many consecutive `absent` frames before asking the cloud whether
    # the target is even in this room. brain/tiered.py's own note says this
    # number is a guess and is the first thing to tune against a real walk.
    "tier_cold_search_after": 6,
    # 3.80.P (the user, 2026-10-17, option a): the same pace when a local VLM
    # tier is configured -- its questions are free and the board affords one
    # on every free frame (perception p90 171 ms, MemAvailable min 823 MB);
    # a cloud-only mission keeps tier_cold_search_after.
    "tier_local_cold_search_after": 1,
    # Phase C: centimetres of new ground before the cloud looks again.
    # 0 disables, and is the shipped setting until Phase D measures one.
    "tier_cold_search_after_cm": 0.0,
    # Phase A: dispatch the deliberation call rather than blocking on it.
    "tier_async_cloud": True,
    "tier_hold_goal": True,
    "tier_steer_on_sight": True,
    # P25 / P7c item 2. Dead-reckon the bearing to an anchored sighting on
    # frames the detector misses, instead of falling back to a cloud goal
    # several seconds old. **OFF by default**: it changes what the robot
    # does on every blind frame and no walk has yet shown it helps -- the
    # measurement that the PROBLEM is real (median_command_run == 1 on three
    # of six rig walks) is not evidence that this is the cure. Turn it on,
    # walk it, and read walk_eval's median_command_run.
    "tier_hold_bearing": False,
    # Metres of travel after which an anchor is dropped. A monocular
    # sighting carries no range, so what is held is a DIRECTION -- exact
    # under rotation, wrong under translation -- which makes the bound a
    # distance rather than a timeout.
    "tier_hold_bearing_max_m": 1.0,
    # Where to ship one metrics row per mission. Empty disables the
    # shipper entirely, which is what keeps every test and every laptop
    # run from POSTing anywhere.
    "metrics_url": "",
    "metrics_secret": "",
    "tier_spin_guard_after": 8,
    # 2.4's staleness trigger: call out if nothing else has in this many
    # frames. 0 disables the floor. Without it a robot that can see its
    # target continuously stops deliberating entirely -- and arrival is the
    # cloud's call, so the mission never ends. See brain/tiered.py.
    "tier_stale_after": 8,
    # A hard cap on paid deliberation calls per mission, the same shape as
    # Robot view's 120-call cap. 0 means "no cap" -- the time limit still bounds
    # the mission, and under this policy most steps cost nothing, so the
    # step budget is a poor proxy for the bill.
    "tier_max_calls": 0,
    # 1.11a's corroboration bar -- **reported, never enforced.** The local
    # probability at or above which the on-board tier is taken to agree with
    # a sighting the cloud has already claimed. It gates nothing today: the
    # verdict is computed, counted and published so the next rig walks
    # measure the amendment live, and 1.11a asks for two searches on
    # out-of-vocabulary targets before any behaviour changes. Named here
    # rather than compiled in because 1.11a asks for exactly the treatment
    # DEFAULT_MATCH_PROBABILITY got.
    "tier_corroboration_bar": 0.5,
    # 3.80.C -- the local VLM tier at arrival (service/local_vlm, on the
    # Jetson at :8005). Empty: off, the cloud alone confirms identity.
    # A score <= no_below refuses, >= 0.5 confirms; max_unable undecided
    # answers in one arrival hand it to the cloud (the user, 2026-10-14).
    "tier_local_vlm_url": "",
    "tier_local_no_below": 0.1,
    # 3.94.D: the tiered policy's behavior tree -- the order of what may be
    # reordered, and its numbers (`TIER_TREE_DEFAULTS`, today's values).
    # The hard rules (who-to-ask's guards, when-to-ask's head, the arrival)
    # are not settings: a key naming them is refused.
    "tier_tree": {},
    "tier_local_max_unable": 2,
    "tier_local_timeout_s": 3.0,
    # 3.152: how often a local VLM held down is probed (its free /health).
    "tier_local_probe_s": 5.0,
    "tier_local_band_low": 0.5,
    # 3.80.F (the user, 2026-10-16): with the local tier on, a search
    # trigger's question is followed by the direction question (left, right
    # or forward), whose answer the policy holds as it holds the cloud's.
    # Off (3.80.D: the local tier gives no direction) because its criterion
    # F4 failed: Qwen VE answered `forward` on 10 of 10 frames.
    "tier_local_direction": False,
    # 3.308.B: the local VLM is sent an area-preserving 640x480 copy of a
    # larger frame (391 image tokens, not the Rover's 480); YOLOE + CLIP and
    # the box fractions stay on the full frame. Off: A at 480 tokens failed
    # P7 and P8 on the board, B2 measures this. TIER_LOCAL_FRAME_640 overrides.
    "tier_local_frame_640": False,
    # 3.80.F: YOLOE + CLIP steer toward a best crop in the uncertain band.
    # On since criterion F5 (2026-10-16: the target in view on 26 of 27 such
    # real frames); it cannot act in the simulator, whose perception has no
    # such crops.
    "tier_steer_on_candidate": True,
    # 3.91.C (the user, 2026-10-23): a "no" about a DETECTED candidate is
    # remembered -- not steered at, not asked about -- until it changes:
    # with odometry, moved `reject_move_m` or turned `reject_turn_deg`;
    # without (a phone), lost for 3 frames and found again, or
    # `reject_hold_s`. A local no counts only with perception's box inside
    # `no_box_range` of the frame; outside, it asks the cloud once a
    # candidate run (the tiers' order). brain/tiered.py has the why.
    "tier_remember_no": True,
    "tier_reject_hold_s": 20.0,
    "tier_reject_move_m": 0.5,
    "tier_reject_turn_deg": 30.0,
    "tier_no_box_range": [0.15, 0.95],
    # 3.80.G (the user, 2026-10-16): who chooses where a tiered mission
    # searches. `cloud`: the cloud's direction, as before. `explore`:
    # explore's nav2 goals (needs nav2, as the explore policy does), the
    # tiers deciding identity and the last approach.
    "tier_search": "cloud",
    # 3.98 (the user, 2026-10-24): how a tiered mission confirms its arrival
    # when the frames are the simulator's. `geometry`: from the sim's own
    # ground truth (brain/arrival.py `geometry_identity`), no paid call.
    # `cloud`: one real call on the render, as before -- for a run that means
    # to test the cloud (Stage 1's lit renderer). Real frames always ask.
    "sim_arrival_confirm": "geometry",
    # 3.227: where a plain explore find's sightings come from. `auto`: the
    # simulator's detections on a simulated camera (dev's behaviour), on-board
    # perception (brain/explore_sight.py) on any other. `perception`: on-board
    # perception everywhere (the simulator's through FrameReportedPipeline).
    "explore_sight": "auto",
    # 3.239: floor hazards steer explore and nav2 (brain/hazards.py; 3.237's
    # list and gate). `off` (default) | `depth` (the floor band's points the
    # lidar sees past) | `camera` (hazard classes in the pan-tilt frames:
    # YOLOE on a real camera, the frame's detections in the simulator) |
    # `both`. Steers only: the veto stays robot/safety.py's.
    "explore_hazards": "off",
    # 3.239: the pan-tilt camera's geometry for a hazard's floor-contact
    # range (brain/floor_eye.py). [PLACEHOLDER]s from the xacro until
    # 3.231.A's tape: the lens height and its place ahead of the centre, the
    # mount's pitch below level at commanded tilt 0 (`camera_pitch`), the
    # horizontal field; boxes past max_range_m or under confidence mark nothing.
    "hazard_camera_height_m": 0.210,
    "hazard_camera_ahead_m": 0.039,
    "hazard_camera_mount_pitch_deg": 15.0,
    "hazard_camera_hfov_deg": 66.0,
    "hazard_camera_max_range_m": 1.8,
    "hazard_camera_confidence": 0.3,
    # 3.244: stairs or a drop seen by the local tier (brain/stairs.py): a
    # second layer, never the guard. `off` (default) | `on`. On, the floor
    # eye's YOLOE call also carries the stairs prompts (the simulator's
    # frames, their own detections); a sighting marks a strip of hazard
    # zones (provisional, then confirmed by a second look or the local VLM)
    # and slows the Rover: the navigator's speed cap where served, else a
    # stop and a hold. Explore only (plain, or a tiered search by explore).
    "stairs_watch": "off",
    # 3.249: the depth camera's drop evidence (a `drop` block in evidence
    # mode: ROBOT_DEPTH_DROP=evidence on the car, SIM_DROP=evidence in the
    # simulator) steers explore and nav2 as hazards (source "drop"), each
    # confirmed from a second spot. `on` (default) | `off`. Inert unless that
    # block is published; steers only (the veto is the drop guard's).
    "explore_drops": "on",
    # 3.263: stuck with the wheels turning (the wheel odometry claims travel
    # the SLAM pose does not show) marks a felt obstacle ahead of the bumper
    # that explore and nav2 plan around, and the goal is not sent straight
    # across it again while it is fresh. `on` (default) | `off`. Steers only.
    "explore_felt": "on",
    # 3.365: a target under the lidar's plane ranged by the camera's floor
    # contact (the box's bottom edge), sightings pinned to one estimate, and
    # arrival judged on that range. `off` (default until 3.365's criteria are
    # all met) | `on`.
    "explore_floor_range": "off",
    # 3.374.B: arrival on a target at or under the lidar's height (B2-B5:
    # bottom-edge arrival, lidar and camera agreeing, close-in holding and
    # stepping small, a per-frame arrival line). `off` | `on`.
    "arrival_low_target": "off",
    # 3.230.C: driven and held -- the robot server reports a delivered
    # setpoint whose wheels do not turn (a low step's lip) -- ends the goal at
    # once and marks a felt obstacle; explore's own held straight moves too.
    # `off` (default until 3.230.C's criteria are all met) | `on`. Steers only.
    "explore_held": "off",
    # 3.230.C: with `explore_held` on, a hold facing open floor gets one
    # bounded push at verb speed 50 (0.30 m/s, 0.30 m) before it is marked.
    # `off` (default; turning it on is the user's call, on C8, C9 and E2).
    "explore_climb": "off",
    # 3.230.D: with `explore_held` on, a held mark gets the reach of a turning
    # chassis and is saved with the map as a zone the robot made. `off`
    # (default until 3.230.D7 and E1) | `on`. Steers only.
    "explore_held_keep": "off",
    "stairs_confidence": 0.15,
    "stairs_slow_cap_m_s": 0.10,
    "stairs_slow_s": 10.0,
    "stairs_hold_s": 2.0,
    "stairs_provisional_ttl_s": 60.0,
    "stairs_confirmed_ttl_s": 3600.0,
    "stairs_confirm_s": 15.0,
    "stairs_verb_speed": 20,
    "stairs_vlm_confirm": False,
    # 3.70 E4 (decided by the user 2026-10-11): a mission's budget is a time
    # limit and a battery floor; the step count is only a backstop derived
    # from the limit (control/mission_runner.py's derived_max_steps()).
    # Set by the user 2026-10-12: 1200 s, because six recorded 900 s explore
    # runs of home_first_floor were all still searching; 10.5 V (3.5 V a cell
    # on the Rover's 3S pack) until a discharge curve is measured on the car.
    # Both are re-measured on the Rover. 0 switches either off.
    "mission_time_limit_s": 1200.0,
    "battery_floor_v": 10.5,
    # 3.156.B (D2): after an end that is not a person's or a fault's, drive
    # back to the dock (the start pose); a goal not taken for return_wait_s
    # (nav2's hold never clears) skips the return.
    "return_to_dock": True,
    "return_wait_s": 30.0,
    # 3.163.B: schedules (control/scheduler.py), kept in schedule_dir (the
    # brain never uploads it; the board's backup of recordings/ copies it to
    # the private bucket, 3.380). Only a simulated robot runs them unless
    # schedules_on_robot is true, which stays false until 3.158.D is met, on the user's word.
    "schedules_on_robot": False,
    "schedule_dir": "recordings/schedules",
    "schedule_find_policy": "tiered",
    "schedule_survey_policy": "explore",
    # 3.156.D: a battery end goes home, charges to resume_v (a placeholder
    # until 3.137.E) and resumes; the limit is paused on the charger, under
    # mission_wall_limit_s. Off: nothing sees a charger before the Rover.
    "recharge_resume": False,
    "resume_v": 11.8,
    # 3.178: a few named valuables noticed on every mission beside the
    # target (brain/watch_list.py; at most 8; [] switches it off). Read only
    # by the inventory report's `watch` block; the car's perception is not
    # prompted with it until 3.178 B4-B6 are met on the desktop and board.
    "watch_list": ["keys", "wallet", "phone", "glasses", "remote"],
    # 3.204.B: leave a detection unplaced when its lidar range gate straddles
    # a depth edge (brain/inventory.py `straddles_edge`, EDGE_GAP_M) instead
    # of ranging it by the nearer edge. OFF: dev's ranging rule is the
    # user's (2026-11-17); only the user's word turns it on.
    "inventory_edge_gate": False,
    # 3.460.C: what the on-board detector sees on a find goes into the object
    # inventory (`MissionRunner(inventory_sight=...)`): off | on. OFF until
    # 3.460.E passes on the Rover: off is the path before 3.460, unread.
    "inventory_sight": "off",
    "mission_wall_limit_s": 14400.0,
    "charge_stall_s": 300.0,
    # A `vision` mission's paid /navigate calls (one per step), counted per
    # call sent; reaching it ends `out_of_budget`. The user's call 2026-10-12:
    # 120, what the 120-step cap allowed before 3.70. `tiered` has its own
    # (tier_max_calls). 0 = no cap.
    "vision_max_calls": 120,
    # 3.70 S1: a survey's own time limit -- 30 min, proposed in the plan as
    # twice 3.45's 900 s cap; a survey maps the whole house.
    "survey_time_limit_s": 1800.0,
    # 3.70 S2: a survey asks for a room's name every `SPACING_M` of walking
    # and on coming through a doorway ("spacing", amendment 1), or once per
    # room of the map's shape ("rooms": fewer calls, worse labels), at most
    # `room_label_max_calls` times (on the car each is a paid cloud call;
    # reaching it leaves the rest unlabelled, never ends the survey). The
    # cap is `spacing`'s 9-survey median (29) x 2, rounded up to the most
    # any of 100 ProcTHOR surveys asked (60) (brain/room_labels.py,
    # tests/survey_sweep.py). 0 = no cap.
    "room_label_mode": "spacing",
    "room_label_max_calls": 60,
    # 3.70.S8: find doorways before cutting the map into rooms
    # (`room_labels.segment_doors`), for asking and labelling alike. Off
    # until S8's bars D1-D4 are met on its three sweeps (the section file).
    "room_label_doors": False,
    # Who names a survey's rooms (3.70 S2): "frame" -- the frame's own `room`,
    # which only the simulator's frames carry (free; on the car nothing is
    # asked) -- or "cloud", the vision service's /room, one paid call an ask.
    # Each ask runs inside the mission's tick, so its timeout is held to half
    # of tick_timeout_s.
    "room_label_source": "frame",
    "room_label_timeout_s": 15.0,
    # 3.116.B: a FIND mission names rooms as a survey does, for
    # explore_goal_policy "rooms"'s room prior only: "off" (today's), "frame"
    # (the simulator's own `room`, free) or "cloud" (/room, one paid call an
    # ask). At most `find_room_label_max_calls` asks a mission (3.116.A: a
    # median of 5, p90 13 on 583 houses; 0 = no cap). Same timeout as a
    # survey's.
    "find_room_labels": "off",
    "find_room_label_max_calls": 20,
    # 3.190.C: a find's room prior from the cloud, once at its start, for a
    # target the shipped prior lacks: "off" (dev's) or "cloud" (/room-prior,
    # one paid call, cached on disk by model and target). The start waits at
    # most `find_prior_timeout_s`; a late reply is cached, not applied.
    "find_prior_source": "off",
    "find_prior_timeout_s": 4.0,
    # 3.307.B2: the deliberation tier (brain/planner.py) in front of explore's
    # goal choice, at triggers only: "off" (dev's) or "mock" (a rule over the
    # payload, no model call). A cloud model is 3.307.C, after the user's
    # spending OK. An explore search only; none under ask mode.
    "planner": "off",
    # End a mission `blocked` after this many FORWARDs in a row refused by
    # the safety layer (control/mission_runner.py's BLOCKED). 0 disables.
    # Five because a policy that is merely unlucky gets one or two refusals
    # and then turns; the first watched R1 run spent nineteen on one jamb.
    "stuck_after": 5,
    # 3.432: end a mission `blocked` after this many seconds in which the
    # robot's own path length grew under 5 cm while the safety layer refused
    # its moves (control/mission_runner.py's BOXED_IN_GAIN_M), under a policy
    # that says `ends_boxed_in` (frontier). Waits on purpose are not counted.
    # 0 = off, the default for every policy: at 120 s it ended 1 of 46
    # searches with a person about that had more to gain (session management,
    # M52, 2026-12-25). A longer line is a step of its own.
    "boxed_in_s": 0.0,
    # The same number as config/robot.yaml's safety.min_distance_cm (5 since 3.370, 2026-12-10)
    # since S5; this default only applies when the yaml omits the key.
    "min_distance_cm": 5.0,
    "request_timeout_s": 10.0,
    # B3.2 -- the AWS link failsafe.
    "vision_timeout_s": 20.0,
    "max_vision_failures": 3,
    # 3.53 -- after an `arrived_unconfirmed` ending, probe the vision
    # service's free /health this often, for at most this long, and ask the
    # identity question once when it answers (control/reconfirm.py). A
    # window of 0 turns it off.
    "reconfirm_probe_s": 15.0,
    "reconfirm_window_s": 600.0,
    # 3.56 -- the arrival confirmation's own deadline (clamped to vision_timeout_s),
    # and how often the brain looks at the vision service's free /health
    # while a cloud-policy mission runs, for `status.cloud` (0 = off).
    "arrival_confirm_timeout_s": 8.0,
    "cloud_probe_s": 15.0,
    # 3.65 phase 2 -- how explore picks its next goal: "rule" (3.45/3.69's
    # hand-written order), "learned" (brain/explore_goal_weights.json) or
    # "network" (that plus a small network, brain/explore_goal_net.json); 3.96:
    # "rooms" (seven room features more, brain/explore_goal_rooms.json), the
    # default since 3.125 (the user, 2026-10-31).
    "explore_goal_policy": "rooms",
    # 3.88 A -- ask mode: explore pauses at each goal choice for a person's
    # pick among the candidates the rules allow (POST /mission/explore/pick),
    # takes the rule's pick after explore_ask_timeout_s, and records every
    # choice to <explore_choice_dir>/<mission id>.jsonl. Off by default; a
    # mission start may turn it on for itself (`explore_ask`).
    "explore_ask": False,
    "explore_ask_timeout_s": 60.0,
    "explore_choice_dir": "recordings/explore-choices",
    # 3.99: every mission's end, one line each -- whether a person stepped in
    # (a Stop, a D-pad takeover) and what the mission was doing then -- in
    # <intervention_dir>/interventions.jsonl. The brain never uploads it; the
    # board's backup of recordings/ copies it to the private bucket (3.380).
    # `python -m control.intervention_report` reports interventions per hour.
    "intervention_dir": "recordings/interventions",
    # 3.373.B: every mission and survey recorded like a walk (its frames, a
    # row per tick, the trace and meta.json) under <mission_record_dir>/<id>/,
    # on this machine's disk; a mission start may turn it off for itself
    # (`record: false`). Below mission_record_floor_mb of free disk the
    # recording stops and the mission goes on. Never in Git. The board's
    # backup of recordings/ copies it to the private bucket (3.380), and the
    # collector sends it there on request (tools/rover/mission_collect.py).
    "mission_record": "on",
    "mission_record_dir": "recordings/missions",
    "mission_record_floor_mb": 1024.0,
    # Replaying a recorded walk (control/walk_replay.py) is a different
    # question from a live mission's vision call, and it wants a different
    # deadline. A mission is impatient on purpose -- there is a robot
    # standing in a room with its motors live, which is the whole reason
    # B3.2's budget above is short. A replay has no robot, and it is the
    # burstiest caller in the project: several frames in flight at once
    # against one vision task, on the slowest model in the allow-list.
    # Sharing the mission's 20s cost one 22-frame comparison 21 of its
    # frames to read timeouts, and the scorer reported a number anyway.
    "replay_timeout_s": 60.0,
    # B3.3 -- the hung-loop failsafe, plus the loop's own pacing.
    "tick_timeout_s": 30.0,
    "tick_interval_s": 0.0,
    # Failsafe drills (control/drills.py) -- fault injection so B3.2 and
    # B3.3 can be demonstrated from the twin rather than only asserted in
    # tests. Their shortened deadlines exist so a demo takes seconds; the
    # guard being exercised is the same one.
    "allow_drills": True,
    # Recording a Robot-view walk to disk, for replay through the harness
    # (sim/replay_robot.py). Same reasoning as allow_drills: useful on a
    # LAN, not something an internet-reachable brain should accept.
    "allow_recording": True,
    "recording_dir": "recordings",
    # Which control/walk_store.py backend holds the walks: "local" (a
    # directory -- what a developer running the servers gets, and what the
    # EFS mount was) or "s3" (a bucket, which needs no VPC and is why the
    # deployed services can leave one). "local" stays the default so a
    # checkout with no AWS at all still records.
    "recording_backend": "local",
    "recording_bucket": "",
    "recording_prefix": "recordings",
    # When this brain can't record locally (allow_recording: false, e.g.
    # teleop-brain has no EFS mount), forward POST /recording/frame to a
    # peer brain that can, instead of just rejecting it. Empty means "just
    # reject with 403" -- the old, still-default behavior. See
    # PLAN-teleop-robot.md's "Recording proxy" section for why this is
    # safe to proxy when mission control is not: record_frame() touches no
    # robot/runner state at all, it is pure storage.
    "recording_proxy_url": "",
    "recording_proxy_secret": "",
    "recording_proxy_timeout_s": 10.0,
    "drill_vision_timeout_s": 2.0,
    "drill_tick_timeout_s": 3.0,
    # 3.46: where a mission's object inventory goes when it ends
    # (control/inventory_store.py). Always a local file under
    # `inventory_dir`; also s3://<inventory_bucket>/<inventory_prefix>/
    # <robot>/ when a bucket is set (decided by the user 2026-10-07). Empty
    # by default so a checkout with no AWS uploads nothing; the bucket name
    # is per deployment, so it arrives as INVENTORY_BUCKET.
    "inventory_dir": "recordings/inventory",
    "inventory_bucket": "",
    "inventory_prefix": "inventory",
}


# 3.94.D: the tree's settings. The names match brain/tiered.py's rungs and
# events, and ARRIVAL_CENTRE_DEG brain/arrival.py's (`tests/test_tier_tree.py`
# checks); kept here, not imported, because the walks Lambda carries only
# control/.
# 3.239: what feeds the hazard list (`explore_hazards`); the sources each names.
EXPLORE_HAZARDS = ("off", "depth", "camera", "both")
# 3.307.B2: brain/planner.py's MODES (a test pins the two equal; not imported,
# so the walks Lambda's config load does not import the planner).
PLANNER_MODES = ("off", "mock")
HAZARD_SOURCES = {"off": (), "depth": ("floor_band",), "camera": ("camera",),
                  "both": ("camera", "floor_band")}
# 3.244: the stairs watch (`stairs_watch`).
STAIRS_WATCH = ("off", "on")
# 3.249: drop evidence as hazards (`explore_drops`).
EXPLORE_DROPS = ("off", "on")
# 3.263: felt obstacles (`explore_felt`).
EXPLORE_FELT = ("off", "on")
# 3.365: the floor-contact range of a low target (`explore_floor_range`).
EXPLORE_FLOOR_RANGE = ("off", "on")
# 3.460.C: real sightings into the object inventory on finds.
INVENTORY_SIGHT = ("off", "on")
# 3.374.B: arrival on a low target (`arrival_low_target`).
ARRIVAL_LOW_TARGET = ("off", "on")
# 3.230.C: driven and held (`explore_held`).
EXPLORE_HELD = ("off", "on")
EXPLORE_CLIMB = ("off", "on")
EXPLORE_HELD_KEEP = ("off", "on")

TIER_TREE_RUNGS = ("steer", "located", "reckoned", "candidate", "held", "scan")
TIER_TREE_REQUIRED_RUNGS = ("steer", "located", "scan")
TIER_TREE_ABSENT_EVENTS = ("band", "oov", "cold_frames", "cold_metres")
TIER_TREE_DEFAULTS = {
    "what_rungs": list(TIER_TREE_RUNGS),
    "absent_events": list(TIER_TREE_ABSENT_EVENTS),
    "steer_band_deg": 3.0,
    "scan_turn_deg": 45,
    "min_turn_deg": 5,
    "max_turn_deg": 90,
    "local_yes_at": 0.5,
}
# The arrival counts a target centred within this many degrees, and it is a
# hard rule (3.80.O): a steering band wider than it would stop turning toward
# a target the arrival never counts as centred (review of 3.94.D).
ARRIVAL_CENTRE_DEG = 3.0
# explore steers with the module's band and turn bounds (brain/explore.py);
# under `tier_search: explore` the tier must use the same, one band a mission.
_EXPLORE_SHARED = ("steer_band_deg", "min_turn_deg", "max_turn_deg")


def _number(tree: dict, key: str, low: float, high: float, low_open=False,
            whole=False) -> float:
    v = tree[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"brain.tier_tree.{key} must be a number; got {v!r}")
    if whole and v != int(v):
        raise ValueError(f"brain.tier_tree.{key} must be a whole number of degrees; got {v}")
    if v > high or v < low or (low_open and v == low):
        bound = f"({low}, {high}]" if low_open else f"[{low}, {high}]"
        raise ValueError(f"brain.tier_tree.{key} must be in {bound}; got {v}")
    return int(v) if whole else v


def tier_tree_config(value, local_no_below: float, tier_search: str = "cloud") -> dict:
    """The validated tree settings: today's defaults, overlaid by `value`."""
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValueError(f"brain.tier_tree must be a mapping; got {value!r}")
    unknown = set(value) - set(TIER_TREE_DEFAULTS)
    if unknown:
        raise ValueError(f"Unknown keys in brain.tier_tree: {sorted(unknown)} (the order of "
                         "who-to-ask, the head of when-to-ask and the arrival are hard rules, "
                         "not settings)")
    tree = {**TIER_TREE_DEFAULTS, **value}
    for key, names in (("what_rungs", TIER_TREE_RUNGS), ("absent_events", TIER_TREE_ABSENT_EVENTS)):
        order = tree[key]
        if not isinstance(order, list) or not all(isinstance(n, str) for n in order):
            raise ValueError(f"brain.tier_tree.{key} must be a list of names; got {order!r}")
        bad = [n for n in order if n not in names]
        if bad:
            raise ValueError(f"brain.tier_tree.{key}: unknown {bad}; the names are {list(names)}")
        if len(set(order)) != len(order):
            raise ValueError(f"brain.tier_tree.{key} names one twice: {order}")
        tree[key] = list(order)
    if not tree["what_rungs"] or tree["what_rungs"][-1] != "scan":
        raise ValueError("brain.tier_tree.what_rungs must end with 'scan', the rung that always "
                         f"chooses; got {tree['what_rungs']}")
    missing = [n for n in TIER_TREE_REQUIRED_RUNGS if n not in tree["what_rungs"]]
    if missing:
        # A located yes is spent and held on every frame whether or not its
        # rung runs; without the rung the hold would drive on it unsteered.
        raise ValueError(f"brain.tier_tree.what_rungs must keep {missing}; only "
                         "reckoned, candidate and held may be left out")
    _number(tree, "steer_band_deg", 0, ARRIVAL_CENTRE_DEG, low_open=True)
    lo = tree["min_turn_deg"] = _number(tree, "min_turn_deg", 1, 90, whole=True)
    hi = tree["max_turn_deg"] = _number(tree, "max_turn_deg", 5, 90, whole=True)  # room for a scan
    if lo > hi:
        raise ValueError(f"brain.tier_tree.min_turn_deg ({lo}) must be <= max_turn_deg ({hi})")
    tree["scan_turn_deg"] = _number(tree, "scan_turn_deg", max(5, lo), hi, whole=True)
    _number(tree, "local_yes_at", local_no_below, 1, low_open=True)
    if tier_search == "explore":
        moved = [k for k in _EXPLORE_SHARED if tree[k] != TIER_TREE_DEFAULTS[k]]
        if moved:
            raise ValueError(f"brain.tier_tree.{moved} must keep their defaults under "
                             "tier_search: explore, whose own steering uses them")
    return tree


def load_allowed_origins(config_path=None) -> list:
    """The CORS origins the brain answers (Y19 S3): the yaml's
    `server.allowed_origins`, the SAME list robot/server.py reads, because
    both servers are called by the same twin. Outside the `brain:` block on
    purpose, so that block's strict key check is unchanged. Absent means
    `["*"]`; require_secret() is the access control, CORS only keeps other
    sites' pages out.

    3.267 item 3: parsed by config/schema.py's `allowed_origins()`, the robot
    server's own parser, so a malformed list fails both servers with the same
    `ConfigError` (a ValueError). Imported here, lazily: no import-time
    cycle with schema's lazy `load(brain=True)` edge back to this module
    (tests/test_layering.py). Since 3.417 the walks service calls it too
    (`control/admin_server.create_app`), and the walks Lambda ships
    `config/__init__.py` and `config/schema.py` for it."""
    from config import schema     # lazy: see the docstring

    path = Path(config_path) if config_path else _DEFAULT_CONFIG
    with open(path) as f:
        data = yaml.safe_load(f)
    return schema.allowed_origins(data, path=path)


def load_brain_config(config_path=None) -> dict:
    path = Path(config_path) if config_path else _DEFAULT_CONFIG
    with open(path) as f:
        config = yaml.safe_load(f) or {}
    brain = config.get("brain") or {}
    unknown = set(brain) - set(DEFAULTS)
    if unknown:
        # Silently ignoring a typo'd key here would mean silently running
        # with the default -- e.g. a robot_url pointing at localhost when
        # the Pi is across the room.
        raise ValueError(f"Unknown keys in config brain block: {sorted(unknown)}")
    merged = {**DEFAULTS, **brain}

    # ROBOT_URL / VISION_URL override the yaml -- a deployed image stays generic
    # (one ECR image, per-environment values from ECS task env vars) instead
    # of needing a config/robot.yaml baked per deployment target. Unset by
    # default, so local dev and the test suite are unaffected.
    if os.environ.get("ROBOT_URL"):
        merged["robot_url"] = os.environ["ROBOT_URL"]
    if os.environ.get("VISION_URL"):
        merged["vision_url"] = os.environ["VISION_URL"]
    if "LOCAL_VLM_URL" in os.environ:
        merged["tier_local_vlm_url"] = os.environ["LOCAL_VLM_URL"].strip()
    if os.environ.get("RECHARGE_RESUME", "").strip():      # 3.156.D's live run
        merged["recharge_resume"] = os.environ["RECHARGE_RESUME"].strip() == "1"
    if os.environ.get("TIER_SEARCH", "").strip():
        merged["tier_search"] = os.environ["TIER_SEARCH"].strip()
    if os.environ.get("EXPLORE_SIGHT", "").strip():
        merged["explore_sight"] = os.environ["EXPLORE_SIGHT"].strip()
    if os.environ.get("EXPLORE_HAZARDS", "").strip():
        merged["explore_hazards"] = os.environ["EXPLORE_HAZARDS"].strip().lower()
    if os.environ.get("STAIRS_WATCH", "").strip():
        merged["stairs_watch"] = os.environ["STAIRS_WATCH"].strip().lower()
    if os.environ.get("EXPLORE_DROPS", "").strip():
        merged["explore_drops"] = os.environ["EXPLORE_DROPS"].strip().lower()
    if os.environ.get("EXPLORE_FELT", "").strip():
        merged["explore_felt"] = os.environ["EXPLORE_FELT"].strip().lower()
    if os.environ.get("EXPLORE_FLOOR_RANGE", "").strip():
        merged["explore_floor_range"] = os.environ["EXPLORE_FLOOR_RANGE"].strip().lower()
    if os.environ.get("INVENTORY_SIGHT", "").strip():      # 3.460.C's live run
        merged["inventory_sight"] = os.environ["INVENTORY_SIGHT"].strip().lower()
    if os.environ.get("EXPLORE_HELD", "").strip():
        merged["explore_held"] = os.environ["EXPLORE_HELD"].strip().lower()
    if os.environ.get("ARRIVAL_LOW_TARGET", "").strip():
        merged["arrival_low_target"] = os.environ["ARRIVAL_LOW_TARGET"].strip().lower()
    if os.environ.get("EXPLORE_CLIMB", "").strip():
        merged["explore_climb"] = os.environ["EXPLORE_CLIMB"].strip().lower()
    if os.environ.get("EXPLORE_HELD_KEEP", "").strip():
        merged["explore_held_keep"] = os.environ["EXPLORE_HELD_KEEP"].strip().lower()
    if os.environ.get("SIM_ARRIVAL_CONFIRM", "").strip():
        merged["sim_arrival_confirm"] = os.environ["SIM_ARRIVAL_CONFIRM"].strip()
    # 3.80.F: the criterion-2 arms switch these per stack.
    for key, env in (("tier_local_direction", "TIER_LOCAL_DIRECTION"),
                     ("tier_local_frame_640", "TIER_LOCAL_FRAME_640"),
                     ("tier_steer_on_candidate", "TIER_STEER_ON_CANDIDATE")):
        if os.environ.get(env, "").strip():
            value = os.environ[env].strip().lower()
            if value not in ("true", "false", "1", "0"):
                raise ValueError(f"{env} must be true or false; got {os.environ[env]!r}")
            merged[key] = value in ("true", "1")
    # 3.80.P: the board's pace arms set the question pace per run.
    for key, env in (("tier_cold_search_after", "TIER_COLD_SEARCH_AFTER"),
                     ("tier_local_cold_search_after", "TIER_LOCAL_COLD_SEARCH_AFTER")):
        if os.environ.get(env, "").strip():
            raw = os.environ[env].strip()
            if not re.fullmatch(r"[0-9]+", raw) or int(raw) < 1:
                raise ValueError(f"{env} must be a whole number >= 1; got {raw!r}")
            merged[key] = int(raw)
    for key in ("tier_cold_search_after", "tier_local_cold_search_after"):
        pace = merged[key]
        # A whole number, as an int or a float like 6.0 (which TieredVision
        # has always read through int()).
        if (isinstance(pace, bool) or not isinstance(pace, (int, float))
                or not math.isfinite(pace) or pace != int(pace) or pace < 1):
            raise ValueError(f"brain.{key} must be a whole number >= 1; got {pace!r}")
        merged[key] = int(pace)
    if os.environ.get("NAVIGATE_MODEL_ID"):
        merged["navigate_model_id"] = os.environ["NAVIGATE_MODEL_ID"]
    if os.environ.get("NAVIGATE_PROMPT_VARIANT"):
        merged["navigate_prompt_variant"] = os.environ["NAVIGATE_PROMPT_VARIANT"]
    # 3.65 phase 2: the live runs (tests/demo_explore.py) switch explore's
    # goal choice per stack without editing this yaml; validated below.
    if os.environ.get("EXPLORE_GOAL_POLICY"):
        merged["explore_goal_policy"] = os.environ["EXPLORE_GOAL_POLICY"]
    # 3.116.B: the same, for a find mission's own room labels.
    if os.environ.get("FIND_ROOM_LABELS"):
        merged["find_room_labels"] = os.environ["FIND_ROOM_LABELS"]
    # 3.190.C: the same, for a find's cloud room prior.
    if os.environ.get("FIND_PRIOR_SOURCE"):
        merged["find_prior_source"] = os.environ["FIND_PRIOR_SOURCE"]
    # 3.307.B2: the same, for the planner (a live run without editing the yaml).
    if os.environ.get("PLANNER", "").strip():
        merged["planner"] = os.environ["PLANNER"].strip().lower()
    # 3.88 A: the same, for ask mode and where its choices are written.
    if os.environ.get("EXPLORE_ASK"):
        raw = os.environ["EXPLORE_ASK"].strip().lower()
        if raw not in ("0", "1", "true", "false"):
            raise ValueError(f"EXPLORE_ASK must be 0/1/true/false; got {raw!r}")
        merged["explore_ask"] = raw in ("1", "true")
    if os.environ.get("EXPLORE_CHOICE_DIR"):
        merged["explore_choice_dir"] = os.environ["EXPLORE_CHOICE_DIR"]
    if os.environ.get("INTERVENTION_DIR"):
        merged["intervention_dir"] = os.environ["INTERVENTION_DIR"]
    # 3.373.B: the same, for mission recording and where it goes.
    if os.environ.get("MISSION_RECORD", "").strip():
        merged["mission_record"] = os.environ["MISSION_RECORD"].strip()
    if os.environ.get("MISSION_RECORD_DIR"):
        merged["mission_record_dir"] = os.environ["MISSION_RECORD_DIR"]
    # Same idea, for a brain deployment whose robot has no EFS-backed
    # recordings volume mounted (cloudformation/teleop-brain.yaml) --
    # without this, a recorded frame would silently land on the container's
    # own ephemeral disk instead of the shared volume admin_server.py reads,
    # rather than failing loudly the way an unmounted volume should.
    if os.environ.get("ALLOW_RECORDING"):
        merged["allow_recording"] = os.environ["ALLOW_RECORDING"].lower() in ("1", "true", "yes")
    # Where to forward a recording frame this brain can't store itself.
    # RECORDING_PROXY_SECRET is that peer's own APP_SHARED_SECRET, not this
    # brain's -- same "each deployment gets its own generated secret"
    # pattern brain_server.py's ROBOT_SHARED_SECRET/VISION_SHARED_SECRET
    # already use for the robot and vision services.
    if os.environ.get("RECORDING_PROXY_URL"):
        merged["recording_proxy_url"] = os.environ["RECORDING_PROXY_URL"]
    if os.environ.get("RECORDING_PROXY_SECRET"):
        merged["recording_proxy_secret"] = os.environ["RECORDING_PROXY_SECRET"]
    # Same one-generic-image rule as ROBOT_URL above: the bucket name is a
    # per-deployment value, so it arrives as a task env var rather than
    # being baked into config/robot.yaml.
    if os.environ.get("RECORDING_BACKEND"):
        merged["recording_backend"] = os.environ["RECORDING_BACKEND"].strip().lower()
    if os.environ.get("RECORDING_BUCKET"):
        merged["recording_bucket"] = os.environ["RECORDING_BUCKET"]
    # 3.55: set-but-empty means "no bucket" (local only), not "unset":
    # the opt-out is what keeps a list of what is in the house off S3, so
    # it must win over a bucket in config/robot.yaml too.
    if "INVENTORY_BUCKET" in os.environ:
        merged["inventory_bucket"] = os.environ["INVENTORY_BUCKET"].strip()
    if os.environ.get("INVENTORY_DIR"):
        merged["inventory_dir"] = os.environ["INVENTORY_DIR"]
    if os.environ.get("SCHEDULE_DIR"):
        merged["schedule_dir"] = os.environ["SCHEDULE_DIR"]
    # Same one-generic-image rule: where to ship metrics is a property of
    # the deployment, not of the config file baked into an artifact.
    if os.environ.get("METRICS_URL"):
        merged["metrics_url"] = os.environ["METRICS_URL"].strip()
    if os.environ.get("METRICS_SECRET"):
        merged["metrics_secret"] = os.environ["METRICS_SECRET"].strip()
    if os.environ.get("RECORDING_PREFIX"):
        merged["recording_prefix"] = os.environ["RECORDING_PREFIX"]

    # 3.56. A confirmation deadline longer than B3.2's is clamped to it
    # (MissionRunner.confirm_timeout_s), never refused: config/robot.yaml
    # sets this key, so a refusal would make a deployment that lowers only
    # vision_timeout_s fail at load -- the walks Lambda's cold start.
    # 3.76 N1: 0 made every call time out (vision), or aborted every mission
    # on its first tick as a hung loop (tick) -- and clamped the
    # confirmation's deadline to 0 with it.
    for key in ("vision_timeout_s", "tick_timeout_s", "request_timeout_s",
                "drill_vision_timeout_s", "drill_tick_timeout_s"):
        value = merged[key]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0):
            raise ValueError(f"brain.{key} must be a number of seconds > 0; got {value!r}")
    # 3.432: 0 is off. A negative one, or .nan, would end a mission at its
    # tenth refusal.
    boxed = merged["boxed_in_s"]
    if (isinstance(boxed, bool) or not isinstance(boxed, (int, float))
            or not math.isfinite(boxed) or boxed < 0):
        raise ValueError(f"brain.boxed_in_s must be a number of seconds >= 0 (0 = off); got {boxed!r}")
    confirm_s = float(merged["arrival_confirm_timeout_s"])
    if not math.isfinite(confirm_s) or confirm_s <= 0:
        raise ValueError(f"brain.arrival_confirm_timeout_s must be > 0; got {confirm_s}")
    calls = merged["vision_max_calls"]
    if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
        raise ValueError(f"brain.vision_max_calls must be a whole number >= 0 "
                         f"(0 = no cap); got {calls!r}")
    no_below = float(merged["tier_local_no_below"])
    if not 0.0 <= no_below < 0.5:
        raise ValueError(f"brain.tier_local_no_below must be in [0, 0.5); got {no_below}")
    unable = merged["tier_local_max_unable"]
    if isinstance(unable, bool) or not isinstance(unable, int) or unable < 1:
        raise ValueError(f"brain.tier_local_max_unable must be a whole number >= 1; "
                         f"got {unable!r}")
    if merged["sim_arrival_confirm"] not in ("geometry", "cloud"):
        raise ValueError(f"brain.sim_arrival_confirm must be 'geometry' or 'cloud'; "
                         f"got {merged['sim_arrival_confirm']!r}")
    if merged["explore_sight"] not in ("auto", "perception"):
        raise ValueError(f"brain.explore_sight must be 'auto' or 'perception'; "
                         f"got {merged['explore_sight']!r}")
    if merged["planner"] is False:
        merged["planner"] = "off"              # YAML 1.1 reads a bare `off` as false
    if isinstance(merged["planner"], str):
        merged["planner"] = merged["planner"].strip().lower()
    if merged["planner"] not in PLANNER_MODES:
        raise ValueError(f"brain.planner must be one of {PLANNER_MODES}; got "
                         f"{merged['planner']!r} (a cloud model is 3.307.C)")
    if merged["explore_hazards"] is False:
        merged["explore_hazards"] = "off"      # YAML 1.1 reads a bare `off` as false
    if isinstance(merged["explore_hazards"], str):
        merged["explore_hazards"] = merged["explore_hazards"].strip().lower()
    if merged["explore_hazards"] not in EXPLORE_HAZARDS:
        raise ValueError(f"brain.explore_hazards must be one of {EXPLORE_HAZARDS}; "
                         f"got {merged['explore_hazards']!r}")
    for key, lo, hi in (("hazard_camera_height_m", 0.02, 1.0), ("hazard_camera_ahead_m", -0.5, 0.5),
                        ("hazard_camera_mount_pitch_deg", -45.0, 60.0),
                        ("hazard_camera_hfov_deg", 20.0, 170.0),
                        ("hazard_camera_max_range_m", 0.2, 5.0),
                        ("hazard_camera_confidence", 0.01, 0.99)):
        v = merged[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= float(v) <= hi:
            raise ValueError(f"brain.{key} must be a number in [{lo:g}, {hi:g}]; got {v!r}")
        merged[key] = float(v)
    # 3.244
    if merged["stairs_watch"] is False:
        merged["stairs_watch"] = "off"         # YAML 1.1 reads a bare `off` as false
    if merged["stairs_watch"] is True:
        merged["stairs_watch"] = "on"          # ... and a bare `on` as true
    if isinstance(merged["stairs_watch"], str):
        merged["stairs_watch"] = merged["stairs_watch"].strip().lower()
    if merged["stairs_watch"] not in STAIRS_WATCH:
        raise ValueError(f"brain.stairs_watch must be one of {STAIRS_WATCH}; "
                         f"got {merged['stairs_watch']!r}")
    # 3.249: YAML 1.1 reads a bare on/off as a bool.
    if isinstance(merged["explore_drops"], bool):
        merged["explore_drops"] = "on" if merged["explore_drops"] else "off"
    if isinstance(merged["explore_drops"], str):
        merged["explore_drops"] = merged["explore_drops"].strip().lower()
    if merged["explore_drops"] not in EXPLORE_DROPS:
        raise ValueError(f"brain.explore_drops must be one of {EXPLORE_DROPS}; "
                         f"got {merged['explore_drops']!r}")
    # 3.263: the same on/off reading.
    if isinstance(merged["explore_felt"], bool):
        merged["explore_felt"] = "on" if merged["explore_felt"] else "off"
    if isinstance(merged["explore_felt"], str):
        merged["explore_felt"] = merged["explore_felt"].strip().lower()
    if merged["explore_felt"] not in EXPLORE_FELT:
        raise ValueError(f"brain.explore_felt must be one of {EXPLORE_FELT}; "
                         f"got {merged['explore_felt']!r}")
    if isinstance(merged["explore_floor_range"], bool):
        merged["explore_floor_range"] = "on" if merged["explore_floor_range"] else "off"
    if isinstance(merged["explore_floor_range"], str):
        merged["explore_floor_range"] = merged["explore_floor_range"].strip().lower()
    if merged["explore_floor_range"] not in EXPLORE_FLOOR_RANGE:
        raise ValueError(f"brain.explore_floor_range must be one of {EXPLORE_FLOOR_RANGE}; "
                         f"got {merged['explore_floor_range']!r}")
    # 3.374.B: the same on/off reading.
    if isinstance(merged["arrival_low_target"], bool):
        merged["arrival_low_target"] = "on" if merged["arrival_low_target"] else "off"
    if isinstance(merged["arrival_low_target"], str):
        merged["arrival_low_target"] = merged["arrival_low_target"].strip().lower()
    if merged["arrival_low_target"] not in ARRIVAL_LOW_TARGET:
        raise ValueError(f"brain.arrival_low_target must be one of {ARRIVAL_LOW_TARGET}; "
                         f"got {merged['arrival_low_target']!r}")
    # 3.460.C: the same on/off reading.
    if isinstance(merged["inventory_sight"], bool):
        merged["inventory_sight"] = "on" if merged["inventory_sight"] else "off"
    if isinstance(merged["inventory_sight"], str):
        merged["inventory_sight"] = merged["inventory_sight"].strip().lower()
    if merged["inventory_sight"] not in INVENTORY_SIGHT:
        raise ValueError(f"brain.inventory_sight must be one of {INVENTORY_SIGHT}; "
                         f"got {merged['inventory_sight']!r}")
    # 3.230.C: the same on/off reading.
    if isinstance(merged["explore_held"], bool):
        merged["explore_held"] = "on" if merged["explore_held"] else "off"
    if isinstance(merged["explore_held"], str):
        merged["explore_held"] = merged["explore_held"].strip().lower()
    if merged["explore_held"] not in EXPLORE_HELD:
        raise ValueError(f"brain.explore_held must be one of {EXPLORE_HELD}; "
                         f"got {merged['explore_held']!r}")
    if isinstance(merged["explore_climb"], bool):
        merged["explore_climb"] = "on" if merged["explore_climb"] else "off"
    if isinstance(merged["explore_climb"], str):
        merged["explore_climb"] = merged["explore_climb"].strip().lower()
    if merged["explore_climb"] not in EXPLORE_CLIMB:
        raise ValueError(f"brain.explore_climb must be one of {EXPLORE_CLIMB}; "
                         f"got {merged['explore_climb']!r}")
    if isinstance(merged["explore_held_keep"], bool):
        merged["explore_held_keep"] = "on" if merged["explore_held_keep"] else "off"
    if isinstance(merged["explore_held_keep"], str):
        merged["explore_held_keep"] = merged["explore_held_keep"].strip().lower()
    if merged["explore_held_keep"] not in EXPLORE_HELD_KEEP:
        raise ValueError(f"brain.explore_held_keep must be one of {EXPLORE_HELD_KEEP}; "
                         f"got {merged['explore_held_keep']!r}")
    for key, lo, hi in (("stairs_confidence", 0.01, 0.99), ("stairs_slow_cap_m_s", 0.024, 0.5),
                        ("stairs_slow_s", 0.5, 120.0), ("stairs_hold_s", 0.0, 10.0),
                        ("stairs_provisional_ttl_s", 1.0, 3600.0),
                        ("stairs_confirmed_ttl_s", 1.0, 86400.0),
                        ("stairs_confirm_s", 0.1, 60.0), ("stairs_verb_speed", 1, 100)):
        v = merged[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= float(v) <= hi:
            raise ValueError(f"brain.{key} must be a number in [{lo:g}, {hi:g}]; got {v!r}")
        merged[key] = int(v) if key == "stairs_verb_speed" else float(v)
    if merged["stairs_confirmed_ttl_s"] < merged["stairs_provisional_ttl_s"]:
        raise ValueError("brain.stairs_confirmed_ttl_s must be at least stairs_provisional_ttl_s")
    if not isinstance(merged["stairs_vlm_confirm"], bool):
        raise ValueError(f"brain.stairs_vlm_confirm must be true or false; "
                         f"got {merged['stairs_vlm_confirm']!r}")
    if merged["tier_search"] not in ("cloud", "explore"):
        raise ValueError(f"brain.tier_search must be 'cloud' or 'explore'; "
                         f"got {merged['tier_search']!r}")
    band_low = float(merged["tier_local_band_low"])
    if not 0.0 < band_low < 0.8:
        raise ValueError(f"brain.tier_local_band_low must be in (0, 0.8), below the "
                         f"match gate; got {band_low}")
    if not isinstance(merged["tier_remember_no"], bool):
        raise ValueError(f"brain.tier_remember_no must be true or false; "
                         f"got {merged['tier_remember_no']!r}")
    for key in ("tier_reject_hold_s", "tier_reject_move_m", "tier_reject_turn_deg"):
        value = merged[key]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0):
            raise ValueError(f"brain.{key} must be a number > 0; got {value!r}")
    box = merged["tier_no_box_range"]
    if (not isinstance(box, (list, tuple)) or len(box) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box)
            or not 0.0 <= box[0] < box[1] <= 1.0):
        raise ValueError(f"brain.tier_no_box_range must be [low, high] with "
                         f"0 <= low < high <= 1; got {box!r}")
    if float(merged["tier_local_timeout_s"]) <= 0:
        raise ValueError(f"brain.tier_local_timeout_s must be > 0; "
                         f"got {merged['tier_local_timeout_s']}")
    probe = merged["tier_local_probe_s"]
    if (isinstance(probe, bool) or not isinstance(probe, (int, float))
            or not math.isfinite(probe) or probe <= 0):
        raise ValueError(f"brain.tier_local_probe_s must be a number > 0; got {probe!r}")
    calls = merged["room_label_max_calls"]
    if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
        raise ValueError(f"brain.room_label_max_calls must be a whole number >= 0 "
                         f"(0 = no cap); got {calls!r}")
    if merged["room_label_mode"] not in ("rooms", "spacing"):
        raise ValueError(f"brain.room_label_mode must be 'rooms' or 'spacing'; "
                         f"got {merged['room_label_mode']!r}")
    if not isinstance(merged["room_label_doors"], bool):
        raise ValueError(f"brain.room_label_doors must be true or false; "
                         f"got {merged['room_label_doors']!r}")
    if merged["room_label_source"] not in ("frame", "cloud"):
        raise ValueError(f"brain.room_label_source must be 'frame' or 'cloud'; "
                         f"got {merged['room_label_source']!r}")
    if merged["find_room_labels"] not in ("off", "frame", "cloud"):
        raise ValueError(f"brain.find_room_labels must be 'off', 'frame' or 'cloud'; "
                         f"got {merged['find_room_labels']!r}")
    if merged["find_room_labels"] != "off" and merged["explore_goal_policy"] != "rooms":
        raise ValueError("brain.find_room_labels feeds explore_goal_policy 'rooms' only; "
                         f"got {merged['explore_goal_policy']!r}")
    if merged["find_prior_source"] not in ("off", "cloud"):
        raise ValueError(f"brain.find_prior_source must be 'off' or 'cloud'; "
                         f"got {merged['find_prior_source']!r}")
    deadline = merged["find_prior_timeout_s"]
    if (isinstance(deadline, bool) or not isinstance(deadline, (int, float))
            or not 0 < deadline <= 30):
        raise ValueError(f"brain.find_prior_timeout_s must be a number of seconds in "
                         f"(0, 30]; got {deadline!r}")
    calls = merged["find_room_label_max_calls"]
    if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
        raise ValueError(f"brain.find_room_label_max_calls must be a whole number >= 0 "
                         f"(0 = no cap); got {calls!r}")
    # Above half of tick_timeout_s it is clamped at use, never refused here
    # (3.56's reason: a deployment that lowers only the tick's would fail).
    timeout = merged["room_label_timeout_s"]
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not 0 < timeout < float("inf")):
        raise ValueError(f"brain.room_label_timeout_s must be a number > 0; got {timeout!r}")
    limit = merged["survey_time_limit_s"]
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or limit < 0:
        raise ValueError(f"brain.survey_time_limit_s must be a number of seconds >= 0 "
                         f"(0 = off); got {limit!r}")
    if float(merged["cloud_probe_s"]) < 0:
        raise ValueError(f"brain.cloud_probe_s must be >= 0 (0 = off); "
                         f"got {merged['cloud_probe_s']}")
    if not isinstance(merged["return_to_dock"], bool):
        raise ValueError(f"brain.return_to_dock must be true or false; "
                         f"got {merged['return_to_dock']!r}")
    if not isinstance(merged["schedules_on_robot"], bool):
        raise ValueError(f"brain.schedules_on_robot must be true or false; "
                         f"got {merged['schedules_on_robot']!r}")
    # 3.322: a name only. Which policies exist is the registry's
    # (control/mission_policies.py), asked by the brain server when it starts;
    # this module is loaded by the walks Lambda, which ships no agents.
    for key in ("schedule_find_policy", "schedule_survey_policy"):
        name = merged[key]
        if not isinstance(name, str) or not name.strip() or name != name.strip():
            raise ValueError(f"brain.{key} must be a policy name (no spaces around it); "
                             f"got {name!r}")
    wait = merged["return_wait_s"]
    if (isinstance(wait, bool) or not isinstance(wait, (int, float))
            or not 0 < wait < float("inf")):
        raise ValueError(f"brain.return_wait_s must be a number > 0; got {wait!r}")
    if not isinstance(merged["inventory_edge_gate"], bool):
        raise ValueError(f"brain.inventory_edge_gate must be true or false; "
                         f"got {merged['inventory_edge_gate']!r}")
    if not isinstance(merged["recharge_resume"], bool):
        raise ValueError(f"brain.recharge_resume must be true or false; "
                         f"got {merged['recharge_resume']!r}")
    for key in ("resume_v", "mission_wall_limit_s", "charge_stall_s"):
        n = merged[key]
        if (isinstance(n, bool) or not isinstance(n, (int, float))
                or not 0 < n < float("inf")):
            raise ValueError(f"brain.{key} must be a number > 0; got {n!r}")
    if not isinstance(merged["explore_ask"], bool):
        raise ValueError(f"brain.explore_ask must be true or false; got {merged['explore_ask']!r}")
    ask_s = merged["explore_ask_timeout_s"]
    if (isinstance(ask_s, bool) or not isinstance(ask_s, (int, float))
            or not math.isfinite(ask_s) or ask_s <= 0):
        raise ValueError(f"brain.explore_ask_timeout_s must be a number of seconds > 0; "
                         f"got {ask_s!r}")
    if not str(merged["explore_choice_dir"] or "").strip():
        raise ValueError("brain.explore_choice_dir must name a directory")
    # The robot server's `record_switch()` reads the same words: on, off,
    # true, false, 1, 0 (YAML 1.1 reads a bare on/off as a boolean).
    raw = merged["mission_record"]
    word = raw if isinstance(raw, bool) else str(raw).strip().lower()
    if word in (True, "on", "true", "1"):
        merged["mission_record"] = "on"
    elif word in (False, "off", "false", "0"):
        merged["mission_record"] = "off"
    if merged["mission_record"] not in ("on", "off"):
        raise ValueError("brain.mission_record must be 'on' or 'off'; "
                         f"got {merged['mission_record']!r}")
    if not str(merged["mission_record_dir"] or "").strip():
        raise ValueError("brain.mission_record_dir must name a directory")
    floor = merged["mission_record_floor_mb"]
    if (isinstance(floor, bool) or not isinstance(floor, (int, float))
            or not math.isfinite(floor) or floor < 0):
        raise ValueError("brain.mission_record_floor_mb must be a number of MB >= 0; "
                         f"got {floor!r}")
    if merged["explore_goal_policy"] not in ("rule", "learned", "network", "rooms"):
        raise ValueError("brain.explore_goal_policy must be 'rule', 'learned', 'network' or "
                         f"'rooms'; got {merged['explore_goal_policy']!r}")
    merged["tier_tree"] = tier_tree_config(merged["tier_tree"], no_below, merged["tier_search"])
    merged["watch_list"] = _watch_list(merged["watch_list"])

    return merged


# 3.178: `brain.watch_list.normalise`'s rules, restated here because the
# walks Lambda ships control/ without brain/ (service/lambda/build.sh), and
# this module loads at its cold start. tests/test_watch_list.py pins that
# the two agree and that this module loads with `brain` unimportable.
WATCH_LIST_MAX_ITEMS = 8
WATCH_LIST_MAX_CHARS = 40


def _watch_list(items) -> list:
    if not isinstance(items, list):
        raise ValueError("brain.watch_list must be a list of names ([] switches it off); "
                         f"got {items!r}")
    out: list = []
    for raw in items:
        if not isinstance(raw, str) or not " ".join(raw.split()):
            raise ValueError(f"brain.watch_list entries must be non-empty strings; got {raw!r}")
        item = " ".join(raw.split()).lower()
        if len(item) > WATCH_LIST_MAX_CHARS:
            raise ValueError(f"brain.watch_list entry {item!r} is longer than {WATCH_LIST_MAX_CHARS}")
        if item not in out:
            out.append(item)
    if len(out) > WATCH_LIST_MAX_ITEMS:
        raise ValueError(f"brain.watch_list holds at most {WATCH_LIST_MAX_ITEMS} names; got {len(out)}")
    return out
