# Roadmap

What is next and what it waits on, across every engineering plan. This file
and the project site's roadmap page share one shape: where Rover is heading,
then each piece of work grouped by what it waits on (in development, the
Rover, a trigger, a rework after a failed test, deferred), then by area.
The site says it in plain words; this file names the plan sections.

As of 2026-12-10. The record is the plan files: `python tools/plan_section.py
board` lists every open step and its state. Update this file when a step
changes group, and the site's page from it. 3.362 (a category tag per
section, then grouped views) is the step that would generate it.

## The plans

| Plan | Where | State |
|---|---|---|
| The project plan (ROS alignment, retitled 2026-11-15) | `PLAN-ros-alignment.md`; one file per 3.N section in `ros-alignment/` | Governing since 2026-09-25. Every new step is a 3.N section, including the three below |
| Body-agnostic (Y steps) | `PLAN-body-agnostic.md`, run as 3.265 on | Y1 to Y8 largely landed; a second body is not scheduled |
| Physics simulator (MuJoCo, the engine comparison) | 3.329, 3.331 to 3.356 | The R1 engine sweeps were stopped by the user on 2026-12-06; calibration (3.329.D, E) waits on the Rover |
| Rover find missions | 3.370 (the backlog, in order), with 3.357, 3.358, 3.359, 3.363, 3.364 | Planned 12-06 to 12-10 from the Rover's runs |

Closed plans, kept as dated history: AR guidance, AWS cost redesign, brain
relocation, guarded verbs, mapping (superseded in part), microduck
transplants, onboard perception, sim hardening, teleop robot.

The Rover goes back on 2026-12-12; the replacement is due late January 2027.
Until then only the "In development" group below can move, plus the
simulator halves of steps that end on the Rover.

## Where Rover is heading

| Capability | State | Sections |
|---|---|---|
| Safe motion in a real home | Built in the simulator; checks on the Rover under way | 3.140, 3.236, 3.247, 3.248, 3.252, 3.358 |
| Finding what you ask for | Partly built; the rest waits on the Rover | 3.91, 3.176, 3.308, 3.353, 3.370 |
| Knowing the house over time | Planned; measured on the Rover | 3.50, 3.160, 3.360 |
| Learning from people | Recorder in development | 3.335, 3.112 |
| Running on its own | Waits on the Rover | 3.156, 3.158, 3.163 |
| Honest records | In development | 3.174, 3.357, 3.359, 3.361, 3.363 |
| A simulator that matches the robot | Engine comparison stopped; calibration waits on the Rover | 3.329, 3.332 |
| Everything on the robot's own computer | In development | 3.135, 3.136, 3.137, 3.366, 3.367 |
| The phone app | In development; then on the Rover | 3.288, 3.335.C, 3.371 |
| Beyond one robot | Not scheduled | `PLAN-body-agnostic.md` |

## In development now

Free or claimed on the board; none needs the Rover.

| Area | Work | Sections |
|---|---|---|
| Simulators | The engine comparison, round 1 (stopped 12-06; restarts only on the user's word) | 3.332.R1, 3.337.P/F/G, 3.338.E, 3.340.C/D, 3.343.A, 3.344.A, 3.345.A, 3.347.C |
| Simulators | Recording what a person drives | 3.335.B |
| Simulators | The doormat edge on the simulated nav2 stack | 3.230.D-live |
| Simulators | A course of low hazards: the find passes 50-70 cm gaps | 3.358.A, then B to E |
| Safety and motion | A durable log of every safety stop | 3.361.A to C |
| Safety and motion | Back up when the lidar sees clear floor behind | 3.248.C (its simulator half) |
| Safety and motion | The dock return gives up a vetoed goal | 3.260.J |
| Search and perception | Combining answers over time | 3.91.C |
| Search and perception | The search question every Nth free tick | 3.308.C |
| Search and perception | Localisation over long sessions: the scorer | 3.360.A |
| Search and perception | The Rover's missions kept as walks | 3.357.A, 3.363.A |
| Search and perception | The mission backlog, in its order | 3.370 |
| Hardware | Steady state and latencies on the Jetson | 3.136.B, 3.136.C |
| Hardware | The chaos soak, 40+ faults | 3.135.D |
| Hardware | On the charger with no dip | 3.137.D |
| Hardware | The search-decision record on the board | 3.342.B |
| Phone app | A joystick on the Drive tab | 3.335.C |

## Waiting on the Rover

| Area | Work | Sections |
|---|---|---|
| Simulators | Calibrating MuJoCo against the Rover | 3.329.D, 3.329.E |
| Simulators | The speed ramp on the real chassis | 3.261.B |
| Safety and motion | The live checks, in stages | 3.140.B to 3.140.J |
| Safety and motion | Measured braking | 3.236.B |
| Safety and motion | The tilt guard on the real body | 3.247.B, 3.276.B |
| Safety and motion | Low obstacles and overhangs | 3.263.B, 3.290.A |
| Safety and motion | The doormat edge | 3.230.E |
| Safety and motion | Predicted movers | 3.234.B4, 3.234.D |
| Safety and motion | Stairs and drops | 3.159.C, 3.244 |
| Safety and motion | Phantom close-range depth hazards | 3.252.B, 3.252.C |
| Safety and motion | The hazard course on the Rover | 3.358.F |
| Search and perception | Small on-board models on the Rover's camera | 3.80.U |
| Search and perception | The camera as a stream | 3.90.C, 3.90.D |
| Search and perception | Floor obstacles from the camera | 3.231.A, B, D |
| Search and perception | Sightings from real perception | 3.157.C |
| Search and perception | When to ask the cloud, refitted | 3.187.F |
| Search and perception | Teaching the on-board model to steer | 3.206.E, 3.206.R |
| Search and perception | Where to look next, on real maps | 3.235.A, 3.112.2 |
| Search and perception | Room knowledge in a real house | 3.116.D, 3.190.E |
| Search and perception | Remembering things that move | 3.175.D |
| Search and perception | A watch list of valuables | 3.178.C, G, H |
| Search and perception | A planning model for the search | 3.307.D |
| Search and perception | Localisation soak | 3.360.B to E |
| Search and perception | Mission frames on the Rover | 3.357.C, 3.363.B |
| Hardware | Dock and recharge | 3.156.C, 3.156.F |
| Hardware | Full autonomy, accepted | 3.158.C, 3.163.C |
| Hardware | Real missions, recorded and reviewed | 3.174.C |
| Hardware | Memory and endurance on the car | 3.81.F, 3.136.D, 3.136.E |
| Hardware | The safety-stop log on the Rover | 3.361.D |
| Phone app | A D-pad press pauses the mission | 3.288.C |
| Phone app | Naming rooms, re-map now | 3.160.C, 3.50.D4b |
| Phone app | Demonstration drives and a first learning trial | 3.335.D, 3.335.E |

## Planned, waiting on a trigger

| Area | Work | Waits on | Sections |
|---|---|---|---|
| Simulators | MuJoCo as the gym for contact skills | the calibration | simulator ARCHITECTURE, "Two simulators, two jobs" |
| Simulators | The contact work re-judged on MuJoCo | the calibration | 3.329.F |
| Simulators | The chaos and soak run | the desktop's exclusive lock | 3.202.C |
| Safety and motion | Speed set by clearance | measured braking | 3.236.C |
| Search and perception | The 8 s arrival deadline re-checked | 500+ real calls | 3.56 |
| Search and perception | A crop around the candidate | the frame-size results | 3.308.D |
| Phone app | The redesign's last stage | the go-ahead to deploy | 3.132.5 |

## Tried, failed, being reworked

| Area | Work | Result | Sections |
|---|---|---|---|
| Safety and motion | The tilt guard on rugs, carpet and tile | stopped at 10 of 10 crossings (C4 not met) | 3.315.C, 3.353.D |
| Safety and motion | Out of corners on the real body | not met on the Rover | 3.248.B, 3.253.B, 3.256.B |
| Safety and motion | Drop zones from the depth camera | failed on real frames; off | 3.249.B |
| Search and perception | Exploring on lidar alone, and on three sensors | failed; nothing shipped | 3.228.C, 3.237.D |
| Search and perception | Room labels | 46 of 90, bar 95% | 3.70 |
| Search and perception | The on-board model on full-size frames | A1-A3 failed | 3.308.C, 3.308.E |
| Search and perception | Finds on the Jetson | 10 of 19 against 39 of 40 in the simulator | 3.143, 3.342 |
| Search and perception | A cloud room guess | failed; nothing ships | 3.190 |
| Search and perception | The house tour's goal 6 | 0 of 3 | 3.57 |

## Deferred

| Area | Work | Comes back when | Sections |
|---|---|---|---|
| Simulators | World models | enough logged Rover drives, and MuJoCo calibrated | "Two simulators, two jobs" |
| Search and perception | More training for the room ranker | the Rover's own data exists | 3.119 |
| Search and perception | Explaining the detector's mistakes | mistakes on the Rover's frames | 3.74 |
| Hardware | Further memory trims | the mission memory check shows a shortfall | 3.81.D |
