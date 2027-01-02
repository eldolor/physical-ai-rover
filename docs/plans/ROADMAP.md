# Roadmap

Rover is an indoor robot that searches a house for an object you name. It is
a Waveshare UGV Rover carrying an NVIDIA Jetson Orin Nano: lidar, a depth
camera and a pan-tilt camera on the body; mapping, navigation and on-board
perception on the Jetson; and a cloud vision model asked only when the robot
needs it. `docs/ARCHITECTURE.md` is the system on one page.

This page says where the project is heading and what each piece of work
waits on. It has the same shape as the roadmap on the project site: where
Rover is heading, then the work grouped by what it waits on, then by area.
The site says it in plain words; this page also names the plan sections
(`3.N`), so you can follow any line to its design, criteria and measured
results in `docs/plans/ros-alignment/`.

As of 2026-12-10.

## How the project works

* **Simulation first.** Everything is built and proven with data in a
  simulator that drives the same API as the real robot, then checked on the
  robot. A line that says "in the simulator" is built and measured there;
  "on the Rover" is the check on the real body.
* **Done means measured.** Each step writes its pass/fail bar down before it
  is measured. A step that misses its bar is recorded as failed, not
  re-scoped, and is listed below under "Tried, failed, being reworked".
* **The Rover's schedule.** The first Rover goes back on 2026-12-12; its replacement is due in late January 2027. Until
  then only the "In development" work can move, plus the simulator halves
  of work that ends on the Rover.

## Where Rover is heading

| Capability | What it means | State | Sections |
|---|---|---|---|
| Safe motion in a real home | Never hit a person, pet, wall or step, on any path the robot can move by | Built in the simulator; checks on the Rover under way | 3.140, 3.236, 3.247, 3.248, 3.252, 3.358 |
| Finding what you ask for | Name an object; the robot searches until it can confirm it | Partly built; the rest waits on the Rover | 3.91, 3.176, 3.308, 3.353, 3.370 |
| Knowing the house over time | A map and room names that stay right across days | Planned; measured on the Rover | 3.50, 3.160, 3.360 |
| Learning from people | Record how a person drives, then learn from it | Recorder built in the simulator; the rest in development | 3.335, 3.112 |
| Running on its own | Docks, recharges and runs missions without a person | Waits on the Rover | 3.156, 3.158, 3.163 |
| Honest records | Every mission and every safety stop kept, so a result can be checked | In development | 3.174, 3.357, 3.359, 3.361, 3.363 |
| A simulator that matches the robot | A physics simulator calibrated against the real chassis | Engine comparison stopped; calibration waits on the Rover | 3.329, 3.332 |
| Everything on the robot's own computer | The whole stack on the Jetson, steady, on battery | In development | 3.135, 3.136, 3.137, 3.366, 3.367 |
| The phone app | Drive, search and watch from a phone | In development; then on the Rover | 3.288, 3.335.C, 3.371 |
| Beyond one robot | The same brain on another body | Not scheduled | `PLAN-body-agnostic.md` |

## In development now

None of this needs the Rover.

| Area | Work | Sections |
|---|---|---|
| Simulators | The doormat edge on the simulated navigation stack | 3.230.D-live |
| Simulators | A course of low hazards: the search passes 50-70 cm gaps | 3.358.A, then B to E |
| Simulators | The physics-engine comparison, round 1 (paused since 2026-12-06) | 3.332.R1, 3.337, 3.338.E, 3.340, 3.343 to 3.347 |
| Safety and motion | A durable log of every safety stop | 3.361.A to C |
| Search and perception | Combining answers over time | 3.91.C |
| Search and perception | Asking the search question every Nth step | 3.308.C |
| Search and perception | The Rover's missions kept as replayable walks | 3.357.A, 3.363.A |
| Search and perception | The search's spin guard, explore as the default search, the turn ratio | 3.353.C, 3.353.E, 3.353.I |
| Search and perception | The mission backlog from the Rover's first runs, in its order | 3.370 |
| Search and perception | Why a first search never sights its target, toward 80% of second searches found (33 of 120 now, in the simulator with no detector) | 3.463.B to D |
| Hardware | Steady state and latencies on the Jetson | 3.136.B, 3.136.C |
| Hardware | A chaos soak: 40+ injected faults | 3.135.D |
| Hardware | Running on the charger with no power dip | 3.137.D |
| Hardware | The search-decision record on the Jetson | 3.342.B |
| Phone app | A joystick on the Drive tab | 3.335.C |

## Waiting on the Rover

Built or designed; the next step is a measurement on the real robot.

| Area | Work | Sections |
|---|---|---|
| Simulators | Calibrating the physics simulator against the Rover | 3.329.D, 3.329.E |
| Simulators | The speed ramp on the real chassis | 3.261.B |
| Safety and motion | The live checks, in stages | 3.140.B to 3.140.J |
| Safety and motion | Measured braking | 3.236.B |
| Safety and motion | The tilt guard on the real body | 3.247.B, 3.276.B |
| Safety and motion | Low obstacles and overhangs | 3.263.B, 3.290.A |
| Safety and motion | The doormat edge | 3.230.E |
| Safety and motion | Predicting where people and pets will move | 3.234.B2, 3.234.B4, 3.234.C, 3.234.D |
| Safety and motion | Stairs and drops | 3.159.C, 3.244 |
| Safety and motion | False close-range hazards from the depth camera | 3.252.B, 3.252.C |
| Safety and motion | The low-hazard course on the Rover | 3.358.F |
| Search and perception | Small on-board models on the Rover's camera | 3.80.U |
| Search and perception | The camera as a stream | 3.90.C, 3.90.D |
| Search and perception | Floor obstacles from the camera | 3.231.A, B, D |
| Search and perception | Sightings from real perception | 3.157.C |
| Search and perception | When to ask the cloud, refitted on real calls | 3.187.F |
| Search and perception | Teaching the on-board model to steer | 3.206.C, 3.206.E, 3.206.R |
| Search and perception | Where to look next, on real maps | 3.235.A, 3.112.2 |
| Search and perception | Room knowledge in a real house | 3.116.D, 3.190.E |
| Search and perception | Remembering things that move | 3.175.D |
| Search and perception | A watch list of valuables | 3.178.C, G, H |
| Search and perception | A planning model for the search | 3.307.D |
| Search and perception | Localisation over a long soak | 3.360.B to E |
| Search and perception | Mission frames from the Rover | 3.357.C, 3.363.B |
| Search and perception | A route-health gate and a find in the gym on the Rover | 3.353.G, 3.353.J |
| Hardware | Dock and recharge | 3.156.C, 3.156.F |
| Hardware | Full autonomy, accepted | 3.158.C, 3.163.C |
| Hardware | Real missions, recorded and reviewed | 3.174.C |
| Hardware | Memory and endurance on the car | 3.81.F, 3.136.D, 3.136.E, 3.136.R |
| Hardware | The safety-stop log on the Rover | 3.361.D |
| Phone app | A D-pad press pauses the mission | 3.288.C |
| Phone app | Naming rooms; re-map now | 3.160.C, 3.50.D4b |
| Phone app | Demonstration drives and a first learning trial | 3.335.D, 3.335.E |

## Planned, waiting on a trigger

| Area | Work | Waits on | Sections |
|---|---|---|---|
| Simulators | The physics simulator as the training ground for contact skills | the calibration | simulator ARCHITECTURE, "Two simulators, two jobs" |
| Simulators | The contact work re-judged on the physics simulator | the calibration | 3.329.F |
| Simulators | The chaos and soak run | a quiet desktop for a timing-sensitive run | 3.202.C |
| Safety and motion | Speed set by clearance | measured braking | 3.236.C |
| Search and perception | The 8 s arrival deadline re-checked | 500+ real cloud calls | 3.56 |
| Search and perception | A find in plain words | a decision on the model it uses | 3.176 |
| Search and perception | A planning model measured on real calls | a decision on its spending | 3.307.C |
| Search and perception | A crop around the candidate | the frame-size results | 3.308.D |
| Search and perception | Trying a faded place late instead of dropping it | real fade rates from the Rover (3.175.D), then the go-ahead to build and run it in the simulator | 3.175.L |
| Phone app | The redesign's last stage | the go-ahead to deploy | 3.132.5 |
| Safety and motion | Rear corners that touch walls in turns, where the lidar mast blocks the view: real in the simulator | the Rover's own outline, measured | 3.376.F |

## Tried, failed, being reworked

| Area | Work | Result | Sections |
|---|---|---|---|
| Safety and motion | A Stop right after a start, counted 60 times | Failed in the simulator: 56 of 60, four starts never moved, so no Stop was judged. Met in a second count on the same code, 60 of 60, with servers of its own for each run (2026-12-28, dev `944f27ce0`). The cause of the four, a start from where the mission before had left the robot, is an inference; the corner is 3.449 | 3.448.A, 3.449 |
| Safety and motion | A person's move that runs after their STOP, counted 480 times | Failed two of eight bars in the simulator, one run each: 8.5 degrees to the left after a STOP (limit 8), and one tap that turned 95.1 degrees (limit 95). No older command moved the robot later than 1.1 ms after the STOP's answer. A separate check of 900 turns met its bars, no worse than `dev`, and the fix landed on that (2026-12-30, dev `09cf3eda7`) | 3.454.A |
| Safety and motion | A STOP that waits in the phone's browser behind the page's own requests, counted 3,970 times | One bar of the count failed in the simulator: in 2 runs the page sent one `/stop` more than the bar allows. The first STOP was in time in both. A separate check of 162 runs met its bars and showed one way that a second `/stop` is right and the test did not see it; which way the two failed runs went is not known. The fix landed on that (2026-12-30, dev `d03318af1`) | 3.399.AD |
| Safety and motion | A held press behind the page's own slow reads, counted 1,800 times | Two of 77 cases missed in the simulator. With robot reads of 3 s and a remap open, the first pose came 4.3 s later than before in 20 of 20 runs (limit 4). One case of the STOP had 3 void tries where 2 are allowed; its 20 runs passed. Every run on the new page passed its test. An uncounted set of 200 runs about the void tries held, and the fix went on with that (2026-12-31) | 3.399.AE |
| Safety and motion | Whether a hung ROS bridge uses up the robot server's threads | Bar 1 failed: 145 of 154 runs were what they were meant to be. With a hung or slow bridge at most 7 of 40 threads were in use; a bridge that refuses to connect was not measured (simulator, 2026-12-29, dev `9a13fbabb`) | 3.453.A |
| Search and perception | Remembering where a low thing stands, from the camera's floor contact | Bar 4 failed in the simulator, which runs no detector: 107 of 132 low things' places (81.1%) were within 0.5 m, limit 90% (2027-01-01, dev `6b50db8e8`). Nothing uses it yet; the next step keeps it off | 3.460.B |
| Safety and motion | The tilt guard on rugs, carpet and tile | Stopped at 10 of 10 crossings; the bar was not met | 3.315.C, 3.353.D |
| Safety and motion | Getting out of corners on the real body | Not met on the Rover | 3.248.B, 3.253.B, 3.256.B |
| Safety and motion | Back up when the lidar sees clear floor behind | Failed in the simulator (4 of 8 criteria); dropped 2026-12-22, not merged | 3.248.C, 3.376.B |
| Safety and motion | Drop zones from the depth camera | Failed on real frames; switched off | 3.249.B |
| Safety and motion | The trip home from tight nooks, after the one time budget per request | Failed in the simulator (2 of 5 nooks docked); the budget itself met its bars and landed | 3.410.A |
| Safety and motion | A standing forward command ending within 2 cm of the stop line at 5 cm | Failed in the simulator: stops 9.32-9.74 cm short (bar 8.5); the safety half met. Met since 3.446.C (2026-12-28, dev `97a37effe`): 6.48 to 6.56 cm short | 3.422 |
| Safety and motion | A survey's rooms and wall gaps at the 5 cm stop | Failed in the simulator, in process: 12 rooms against 13 on one of 3 starts, and a chassis gap of 0.0 cm at a goal on 3 of 3. Pantry and laundry were entered on all 3. Then failed live in the simulator: 10, 11, 9, 6 and 10 of 13 rooms, laundry and pantry 3 of 5 each, with 0 contacts and 5 of 5 docked. 3.428 is the change that answers it | 3.423, 3.424 |
| Safety and motion | Dock return, G4 row 12, against the old code | Failed as written in the simulator: 1.005 m against 1.035 m. The reaction time of 3.216.C explains it; the test runs against a second reference chosen after that run | 3.423 |
| Safety and motion | The escape checks on the default verb's line (19.5 cm) at the 5 cm stop | Failed in the simulator, in process: 169 of 292 poses freed against 162, +2.4 points (bar +5, p < 0.05; p = 0.065). Not shipped; the rest of the section landed | 3.425 |
| Safety and motion | Explore missions at the 5 cm stop | Failed in the simulator, in process, 7 of 13 cases: the network finds 194 of 200 houses (bar 196), the rooms sweep 96 and 97 of 100 (100), ProcTHOR 94 of 100 (99), the inventory 43 objects (44), a low-step survey 18.9 m^2 (23.85), the local arrival 0 of 20; the floor band shortens nothing in 16 ticks. Seven cases also put the chassis against a wall or object at a goal; no turn or drive did. Waits on 3.428; the floor band runs again after body-agnostic item 8f | 3.427 |
| Search and perception | A turn that ends with the body still, counted as held in explore's approach (3.374.C) | F1 met: none of 110 missions reaches the cap, 2 did. Failed in the simulator, in process, not merged: F2, 16 of 510 missions with no held turn differ (all eight run again were the harness, whose end thread still drove the body; the other eight look the same); F3, 2 finds and 1 room lost, the room against an unfinished survey. 3.444 judged the same code on 100 unused held missions: 31 finds to 29, its bar met, a small loss not ruled out. Then G2 failed: 16 of 55 look-alike missions with a wrong arrival, at most 9; both its arms ran on the fix and differ in `explore_floor_range`, so it counts against that key. One last test of the fix's own wrong arrivals is 3.444.C | 3.374.C |
| Search and perception | The inventory's precision on the pinned 4 missions, since 3.425 | Failed in the simulator, in process: 0.933 against 0.95, one bed placed at a door jamb. The 20-mission sweep holds the bar, 0.972. Waits on the Rover's scans (3.204.C), which decide the edge gate | 3.204.D |
| Search and perception | Approach goals the chassis can stand at, on the simulator's 30 cm map | Failed in the simulator, in process: with better places, finds rose by a net 3 of 200 at the 5 cm stop and 6 at the 20 cm stop (the bar is at most 2). Accepted: at 5 cm cells, SLAM's, the rule already keeps 22.5 cm, so the change would move nothing there | 3.439 |
| Search and perception | A boxed-in search ends early at 120 s and says why | Failed in the simulator, in process, at the 20 cm stop with a person about: 1 of 23 ended missions ended wrongly (bar 0), 177 rooms against 178 from that mission, and 1 of 22 that stayed within 0.5 m ran on (22 of 22 is the bar). The code landed with the rule off for every policy; 3.436 then found no line from 240 to 600 s | 3.432 |
| Safety and motion | A goal clearance of its own, live at the 5 cm stop | Not shipped. In the simulator on the live ROS stack, five surveys: 13 of 13 rooms in each, against 10, 11, 9, 6 and 10 without it, and 0 contacts. Failed: docked 4 of 5 (bar 5 of 5), and a median least gap of 1.24 cm against 1.62. In process, two bars failed by one approach goal. 3.260.K, which it waited on, closed without a build on December 26 | 3.428 |
| Search and perception | A survey's room labels at the 5 cm stop | Failed in the simulator, in process: `rooms` labels 12 rooms well (bar 22), `spacing` asks 39 times at the median and 49 at most (bars 34 and 46). One cause: explore's goal clearance fell from 2 map cells to 1. Not re-pinned; 3.428's code meets the bars | 3.413.A, 3.428 |
| Search and perception | Marking a refused stairwell lip so nav2 plans around it | Failed in the simulator, with nav2's own planner: 58 of 96 routes kept 14.5 cm clear of the drop (the bar is 90%). The count is low, at most 75, which fails too. The code is off `dev`, on `plan/3.260-k-lip-escape` | 3.260.L |
| Search and perception | Exploring on lidar alone, and on three sensors | Failed in the simulator; nothing shipped | 3.228.C, 3.237.D |
| Search and perception | The localisation scorer against the truth, with tape noise | Failed on the heading bar in the desktop simulator (7 of 14 checks); the dry run met its bar | 3.360.A |
| Search and perception | Room labels | 46 of 90 right against a 95% bar | 3.70 |
| Search and perception | The on-board model on full-size frames | Failed its three criteria | 3.308.B, 3.308.C, 3.308.E |
| Search and perception | Finds on the Jetson | 10 of 19, against 39 of 40 in the simulator | 3.143, 3.342 |
| Search and perception | A room guess from the cloud | Failed; nothing ships | 3.190 |
| Search and perception | The house tour's garage exit | 0 of 3 | 3.57, 3.67, 3.68 |
| Missions | What recording a mission costs each step | Failed on the desktop simulator (18.0% against 10%, 3 finds an arm); 12 more rounds bound the last change's share at 5.4%; met on the Jetson with perception running (+3.7%, twelve runs, 95% interval -4.7 to 12.6%) | 3.373.I, 3.373.J, 3.373.K |
| Missions | Replaying a recorded mission under its own policy | Failed: 73.5% of steps against 95% (desktop simulator, 20 finds). Tiered 99.97%; explore 0%, its inputs are not recorded | 3.373.F, 3.373.L |

## Deferred

| Area | Work | Comes back when | Sections |
|---|---|---|---|
| Simulators | World models | enough logged Rover drives, and the physics simulator calibrated | "Two simulators, two jobs" |
| Search and perception | A vision re-run on the lit renderer | not scheduled | "Stages before hardware day", stage 1 |
| Search and perception | More training for the room ranker | the Rover's own data exists | 3.119 |
| Search and perception | Explaining the detector's mistakes | mistakes on the Rover's frames | 3.74 |
| Hardware | Further memory trims | the mission memory check shows a shortfall | 3.81.D |

## The plans behind this

| Plan | Where | State |
|---|---|---|
| The project plan | `PLAN-ros-alignment.md`; one file per 3.N section in `ros-alignment/` | Governing since 2026-09-25; every new step is a 3.N section |
| Body-agnostic | `PLAN-body-agnostic.md` (3.265 on) | Largely landed; a second body is not scheduled |
| Physics simulator | 3.329, 3.331 to 3.356 | Engine comparison paused 2026-12-06; calibration waits on the Rover |
| Rover find missions | 3.370 (the backlog), with 3.357, 3.358, 3.359, 3.363, 3.364 | Planned 2026-12-06 to 12-10 from the Rover's first runs |

Closed plans, kept as dated history: AR guidance, AWS cost redesign, brain
relocation, guarded verbs, mapping (superseded in part), microduck
transplants, onboard perception, sim hardening, teleop robot.

## Stages before hardware day (moved from CLAUDE.md section 5, 2026-12-21)

Each stage was independently useful; stopping after any of them left the
project coherent. Their full narrative is in
`docs/archive/CLAUDE-2026-10-06.md`.

| Stage | State |
|---|---|
| 0. Validate on real photos (the go/no-go gate) | Rig walks exist (floor height, target on the floor, adjudicated `labels.json`). The 39-walk standing-height corpus was deleted 2026-09-07 as invalid. Next to record: two out-of-vocabulary searches plus one control under `policy: "tiered"`. |
| 1. The vision path in Python | Built (S1, S2, S2b). Outstanding: a vision mission re-run against the lit renderer, with cost and wall-clock recorded. |
| 2. The brain on the wire | Done (B0-B3). |
| 3. The simulator honest about safety | Done (S4 time in the loop, S5 sensor noise). |
| 4. The twin as an observer | Done (B4). Still owed against the car: B5. |
| 5. Harden | S7 (chaos and soak) not started. A memory-trend soak on the Jetson is open. |
| Hardware day | `HARDWARE-READINESS.md`'s arrival checklist, then `ROBOT_MODE=hardware ROBOT_SERIAL=/dev/picar-board` and the same measurements in the real house. |

**Not on the critical path:**
* The rule-based agent: keep it as the free, deterministic way to test
  safety and memory, but do not extend it.
* `control/manual_control.py`: skipped, because the twin's D-pad covers it.
* S6's Ackermann half is retired by the differential-drive chassis.

## Keeping this page current

The plan files are the record; `python tools/plan_section.py board` lists
every open step and its state. When a step moves between groups, this page
changes with it, then the site's page. Who is working on what, and in what
order, is not on this page: that is `docs/handoffs/ORCHESTRATORS.md`.
