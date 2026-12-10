# Roadmap

What is next and what it waits on, across every engineering plan. This file
is two things. It is the status view, in the same shape as the project
site's roadmap page: where Rover is heading, then each piece of work grouped
by what it waits on (in development, the Rover, a trigger, a rework after a
failed test, deferred), then by area; the site says it in plain words and
this file names the plan sections. It is also the per-owner queue the
orchestrators read at start-up ("Next, per owner"). The Owner column names
the orchestrator scope (`docs/handoffs/ORCHESTRATORS.md`) or the missions
session; `(rover)` marks a row that waits on the Rover.

As of 2026-12-10. The record is the plan files: `python tools/plan_section.py
board` lists every open step and its state. Update this file when a step
changes group, and the site's page from it. 3.362 (a category tag per
section, then grouped views) is the step that would generate it.

## The plans

| Plan | Owner | Where | State |
|---|---|---|---|
| The project plan (ROS alignment, retitled 2026-11-15) | ros-alignment | `PLAN-ros-alignment.md`; one file per 3.N section in `ros-alignment/` | Governing since 2026-09-25. Every new step is a 3.N section, including the three below |
| Body-agnostic (Y steps) | body-agnostic | `PLAN-body-agnostic.md`, run as 3.265 on | Y1 to Y8 largely landed; a second body is not scheduled |
| Physics simulator (MuJoCo, the engine comparison) | physics-sim | 3.329, 3.331 to 3.356 | The R1 engine sweeps were stopped by the user on 2026-12-06; calibration (3.329.D, E) waits on the Rover |
| Rover find missions | missions | 3.370 (the backlog, in order), with 3.357, 3.358, 3.359, 3.363, 3.364 | Planned 12-06 to 12-10 from the Rover's runs |

Closed plans, kept as dated history: AR guidance, AWS cost redesign, brain
relocation, guarded verbs, mapping (superseded in part), microduck
transplants, onboard perception, sim hardening, teleop robot.

The Rover goes back on 2026-12-12; the replacement is due late January 2027.
Until then only the "In development" group below can move, plus the
simulator halves of steps that end on the Rover.

The shared ROS image: 3.211's check is met; the shared `:latest` and the
Jetson's (`0980b3b55900`) are from `dev` `c1b43d59` (D-30, 2026-12-04).

## Next, per owner

Each orchestrator edits only its own list below, in a docs-only push to
`dev`, when it starts, parks or lands a step. The board
(`plan_section.py board`) stays the record of state. The order here replaces
CLAUDE.md 3b's "Open now". Checked against the board 2026-12-10.

### missions

Running; plan-only until Sat 2026-12-12 06:00 Central (the user). Order from
`ros-alignment/3.370-mission-backlog.md`; 3.370 is claimed. No Rover until
the replacement (late January 2027), so every step is simulator or desk work.

1. Unblock and land: the stale 3.335 claim and 3.361 (another host) hold
   `config/robot.yaml`, `control/brain_config.py` and `tests/` (the user's
   allow, or a release); then 3.365, 3.368, 3.369 and 3.370 to `dev`.
2. Item 7, reversing refused (relate to 3.248.C; free to take after the
   claims clear).
3. Item 9, the turn ratio: 3.353.C (unknown on the board), then 3.353.I.
4. Item 29, simulator fidelity; then 3.358.A (free), then 3.369.A.
5. Before the replacement: recording design (22), then 3.368 (21), the
   scorecard (1) and the data store (32).

Blocked by another owner: 3.358.F and 3.357.C, 3.363.B wait on the Rover;
3.358.B to E wait on 3.358.A (own list).

### desktop

Running; no workers until the user asks, then one at a time (the user,
2026-12-09). Rover work belongs to the Rover session: ask it before taking
the board lock.

1. 3.136.B (free), board lock.
2. 3.136.C (free), board lock.
3. 3.137.D (free), board lock.
4. 3.342.B (free), board lock.
5. 3.135.D (free), board lock; ask the Rover session first while it works.
6. Then 3.230.D-live (free), under the exclusive desktop lock.

Blocked by another owner: 3.136.D, 3.136.E and 3.136.R wait on the Rover;
3.202.C waits on the exclusive lock.

### physics-sim

Paused until the weekly reset (2026-12-12 13:00 UTC), then one worker. The R1
engine sweeps stay stopped until the user says so.

1. 3.329.E (blocked by 3.329.D, the Rover's records): the next real step.
2. 3.329.F, after 3.329.E.
3. On the user's word only: the R1 sweeps 3.332.R1, 3.337.P/F/G, 3.338.E,
   3.340.C/D, 3.343.A, 3.344.A, 3.345.A, 3.347.C.

Blocked by another owner: 3.329.E waits on 3.329.D (rover); 3.329.F waits on
3.329.E.

### ros-alignment

Paused since 2026-12-06 (the user; until lifted). Steps to start when it
lifts, all free on the board:

1. 3.91.C, combining answers over time.
2. 3.260.J, the dock return gives up a vetoed goal.
3. 3.308.C, the search question every Nth free tick.
4. 3.360.A, the localisation scorer.
5. 3.248.C's simulator half (trust the lidar astern; shared with missions'
   item 7, agree who takes it first).

3.361.B to C are claimed by their own session. 3.307.C waits on the user's
go-ahead on spending only (3.329.B is done).

Blocked by another owner: 3.236.C waits on 3.236.B (rover); 3.360.B to E
wait on the Rover.

### body-agnostic

Paused since 2026-12-06 (the user). None open; a second body is not
scheduled.

## Where Rover is heading

| Capability | Owner | State | Sections |
|---|---|---|---|
| Safe motion in a real home | ros-alignment (rover) | Built in the simulator; checks on the Rover under way | 3.140, 3.236, 3.247, 3.248, 3.252, 3.358 |
| Finding what you ask for | ros-alignment, missions | Partly built; the rest waits on the Rover | 3.91, 3.176, 3.308, 3.353, 3.370 |
| Knowing the house over time | ros-alignment (rover) | Planned; measured on the Rover | 3.50, 3.160, 3.360 |
| Learning from people | ros-alignment | Recorder in development | 3.335, 3.112 |
| Running on its own | ros-alignment (rover) | Waits on the Rover | 3.156, 3.158, 3.163 |
| Honest records | ros-alignment, missions | In development | 3.174, 3.357, 3.359, 3.361, 3.363 |
| A simulator that matches the robot | physics-sim | Engine comparison stopped; calibration waits on the Rover | 3.329, 3.332 |
| Everything on the robot's own computer | desktop | In development | 3.135, 3.136, 3.137, 3.366, 3.367 |
| The phone app | ros-alignment | In development; then on the Rover | 3.288, 3.335.C, 3.371 |
| Beyond one robot | body-agnostic | Not scheduled | `PLAN-body-agnostic.md` |

## In development now

Free or claimed on the board; none needs the Rover.

| Area | Owner | Work | Sections |
|---|---|---|---|
| Simulators | physics-sim | The engine comparison, round 1 (stopped 12-06; restarts only on the user's word) | 3.332.R1, 3.337.P/F/G, 3.338.E, 3.340.C/D, 3.343.A, 3.344.A, 3.345.A, 3.347.C |
| Simulators | ros-alignment | Recording what a person drives | 3.335.B |
| Simulators | desktop | The doormat edge on the simulated nav2 stack | 3.230.D-live |
| Simulators | missions | A course of low hazards: the find passes 50-70 cm gaps | 3.358.A, then B to E |
| Safety and motion | ros-alignment | A durable log of every safety stop | 3.361.A to C |
| Safety and motion | ros-alignment | Back up when the lidar sees clear floor behind | 3.248.C (its simulator half) |
| Safety and motion | ros-alignment | The dock return gives up a vetoed goal | 3.260.J |
| Search and perception | ros-alignment | Combining answers over time | 3.91.C |
| Search and perception | ros-alignment | The search question every Nth free tick | 3.308.C |
| Search and perception | ros-alignment | Localisation over long sessions: the scorer | 3.360.A |
| Search and perception | missions | The Rover's missions kept as walks | 3.357.A, 3.363.A |
| Search and perception | missions | The mission backlog, in its order | 3.370 |
| Search and perception | missions | The cold search's spin guard, explore as Find's default, rover-1's turn ratio | 3.353.C, 3.353.E, 3.353.I |
| Hardware | desktop | Steady state and latencies on the Jetson | 3.136.B, 3.136.C |
| Hardware | desktop | The chaos soak, 40+ faults | 3.135.D |
| Hardware | desktop | On the charger with no dip | 3.137.D |
| Hardware | desktop | The Jetson's nav2 lag, measured before its image is rebuilt | 3.105.B |
| Hardware | desktop | The search-decision record on the board | 3.342.B |
| Phone app | ros-alignment | A joystick on the Drive tab | 3.335.C |

## Waiting on the Rover

| Area | Owner | Work | Sections |
|---|---|---|---|
| Simulators | physics-sim (rover) | Calibrating MuJoCo against the Rover | 3.329.D, 3.329.E |
| Simulators | ros-alignment (rover) | The speed ramp on the real chassis | 3.261.B |
| Safety and motion | ros-alignment (rover) | The live checks, in stages | 3.140.B to 3.140.J |
| Safety and motion | ros-alignment (rover) | Measured braking | 3.236.B |
| Safety and motion | ros-alignment (rover) | The tilt guard on the real body | 3.247.B, 3.276.B |
| Safety and motion | ros-alignment (rover) | Low obstacles and overhangs | 3.263.B, 3.290.A |
| Safety and motion | ros-alignment (rover) | The doormat edge | 3.230.E |
| Safety and motion | ros-alignment (rover) | Predicted movers (3.234: B2 next, then C) | 3.234.B2, 3.234.B4, 3.234.C, 3.234.D |
| Safety and motion | ros-alignment (rover) | Stairs and drops (the stairs watch is off; 3.244 H1-H5 wait on house frames) | 3.159.C, 3.244 |
| Safety and motion | ros-alignment (rover) | Phantom close-range depth hazards | 3.252.B, 3.252.C |
| Safety and motion | missions (rover) | The hazard course on the Rover | 3.358.F |
| Search and perception | ros-alignment (rover) | Small on-board models on the Rover's camera | 3.80.U |
| Search and perception | ros-alignment (rover) | The camera as a stream | 3.90.C, 3.90.D |
| Search and perception | ros-alignment (rover) | Floor obstacles from the camera | 3.231.A, B, D |
| Search and perception | ros-alignment (rover) | Sightings from real perception | 3.157.C |
| Search and perception | ros-alignment (rover) | When to ask the cloud, refitted | 3.187.F |
| Search and perception | ros-alignment (rover) | Teaching the on-board model to steer (3.206 amendment 4: B2's check, C the user's, D is 3.188.B) | 3.206.C, 3.206.E, 3.206.R |
| Search and perception | ros-alignment (rover) | Where to look next, on real maps | 3.235.A, 3.112.2 |
| Search and perception | ros-alignment (rover) | Room knowledge in a real house | 3.116.D, 3.190.E |
| Search and perception | ros-alignment (rover) | Remembering things that move | 3.175.D |
| Search and perception | ros-alignment (rover) | A watch list of valuables | 3.178.C, G, H |
| Search and perception | ros-alignment (rover) | A planning model for the search | 3.307.D |
| Search and perception | ros-alignment (rover) | Localisation soak | 3.360.B to E |
| Search and perception | missions (rover) | Mission frames on the Rover | 3.357.C, 3.363.B |
| Hardware | ros-alignment (rover) | Dock and recharge | 3.156.C, 3.156.F |
| Hardware | ros-alignment (rover) | Full autonomy, accepted | 3.158.C, 3.163.C |
| Hardware | ros-alignment (rover) | Real missions, recorded and reviewed | 3.174.C |
| Hardware | desktop (rover) | Memory and endurance on the car; revert the board's passwordless sudo when development ends | 3.81.F, 3.136.D, 3.136.E, 3.136.R |
| Hardware | ros-alignment (rover) | The safety-stop log on the Rover | 3.361.D |
| Search and perception | missions (rover) | Route-health gate, the 110 s outage, a gym find on the Rover | 3.353.G, 3.353.J |
| Phone app | ros-alignment (rover) | A D-pad press pauses the mission (3.288 B, D, E, G, H done) | 3.288.C |
| Phone app | ros-alignment (rover) | Naming rooms, re-map now | 3.160.C, 3.50.D4b |
| Phone app | ros-alignment (rover) | Demonstration drives and a first learning trial | 3.335.D, 3.335.E |

## Planned, waiting on a trigger

| Area | Owner | Work | Waits on | Sections |
|---|---|---|---|---|
| Simulators | physics-sim | MuJoCo as the gym for contact skills | the calibration | simulator ARCHITECTURE, "Two simulators, two jobs" |
| Simulators | physics-sim | The contact work re-judged on MuJoCo | the calibration | 3.329.F |
| Simulators | desktop | The chaos and soak run | the desktop's exclusive lock | 3.202.C |
| Safety and motion | ros-alignment (rover) | Speed set by clearance | measured braking | 3.236.C |
| Search and perception | ros-alignment | The 8 s arrival deadline re-checked | 500+ real calls | 3.56 |
| Search and perception | ros-alignment | A find in plain words (the model arm asks first; the user, 2026-11-12) | the user's yes for the model arm | 3.176 |
| Search and perception | ros-alignment | Real-call measurement of the planner, `POST /plan` (B2, B3 done: `planner` key, off) | the user's go-ahead on spending (3.329.B is done) | 3.307.C |
| Search and perception | ros-alignment | A crop around the candidate | the frame-size results | 3.308.D |
| Phone app | ros-alignment | The redesign's last stage | the go-ahead to deploy | 3.132.5 |

## Tried, failed, being reworked

| Area | Owner | Work | Result | Sections |
|---|---|---|---|---|
| Safety and motion | missions, ros-alignment (rover) | The tilt guard on rugs, carpet and tile | stopped at 10 of 10 crossings (C4 not met) | 3.315.C, 3.353.D (the Rover's rug and carpet crossings) |
| Safety and motion | ros-alignment | Out of corners on the real body | not met on the Rover | 3.248.B, 3.253.B, 3.256.B |
| Safety and motion | ros-alignment | Drop zones from the depth camera | failed on real frames; off | 3.249.B |
| Search and perception | ros-alignment | Exploring on lidar alone, and on three sensors | 3.228.C: C1 not met, C2 failed; lidar-only explore is not working (the user). 3.237: simulator half done, nothing ships, D waits on the Rover | 3.228.C, 3.237.D |
| Search and perception | ros-alignment | Room labels | 46 of 90, bar 95%; S6 to S9 failed; the door finder's wide tier is off (`room_label_doors`); S6J on the Jetson; S4, M1 to M3 wait on a saved map | 3.70 |
| Search and perception | ros-alignment | The on-board model on full-size frames | A1-A3 failed 12-04 (a 640x480 frame for the VLM) | 3.308.B, 3.308.C, 3.308.E |
| Search and perception | missions | Finds on the Jetson | 10 of 19 against 39 of 40 in the simulator; V3's slippers miss; the soak's brain record waits on a board run | 3.143, 3.342.B |
| Search and perception | ros-alignment | A cloud room guess | D, F failed; nothing ships (off by default); E waits on the Rover | 3.190 |
| Search and perception | ros-alignment | The house tour's goal 6 (garage exit) | 0 of 3 | 3.57, 3.67, 3.68 |

## Deferred

| Area | Owner | Work | Comes back when | Sections |
|---|---|---|---|---|
| Simulators | physics-sim | World models | enough logged Rover drives, and MuJoCo calibrated | "Two simulators, two jobs" |
| Search and perception | ros-alignment | A Stage 1 vision re-run on the lit renderer | not built; not scheduled | CLAUDE.md section 5 |
| Search and perception | ros-alignment | More training for the room ranker | the Rover's own data exists | 3.119 |
| Search and perception | ros-alignment | Explaining the detector's mistakes | mistakes on the Rover's frames | 3.74 |
| Hardware | ros-alignment | Further memory trims | the mission memory check shows a shortfall | 3.81.D |
