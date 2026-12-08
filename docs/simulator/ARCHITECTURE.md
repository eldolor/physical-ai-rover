---
kind: architecture
domain: simulator
status: current
verified: 2026-12-04
---

# Simulator -- architecture

The simulator is a stand-in for the house and for the robot's body. Every
decision-making, safety and ROS feature in this project was built and
measured against it before any hardware existed. This document says what
the simulator is responsible for, what it deliberately is not, and the
decisions that shaped it. Read it before you trust a result produced in
simulation, or before you add a realism feature. The modules, constants
and commands are in the
[engineering spec](../engineering/simulator/ENGINEERING.md).

## Purpose

The project is simulation-first, and since 2026-09-25 it is also
data-first. A phase is done when acceptance metrics, written down before the
run, are measured through the real mission path and pinned in a test
(`CLAUDE.md` section 7). The simulator is what makes that possible without a
car. It supplies three things:

- **A body.** A backend of the robot's body contract (see
  docs/body/ARCHITECTURE.md) that drives, turns, pans a camera and senses.
  The brain, the robot server, the safety layer and the ROS container talk
  to it through the same interfaces they will use on hardware. A mission
  that succeeds here has exercised the code path the car will run.
- **A house.** Walls, doors, rooms and solid objects, including objects
  that move. The world domain's sim backend maps this house by casting
  rays from wherever the robot stands (docs/world/ARCHITECTURE.md).
- **Ground truth.** Where the robot really is and what is really there.
  Acceptance sweeps judge safety and arrival against this truth. No
  decision may ever read it.

Without the simulator, no phase from R0 onward could have been closed. The
safety fixes of 3.18-3.19 were found and proved here, and so were nav2's
results on a scaled house. The motor-board fake that lets the real serial
backend run with no board also needs a sim body to turn.

## Components and boundaries

```text
            body contract (in-process)          world contract (in-process)
                     |                                    |
        +------------v-------------+         +-------------v-----------+
        |  simulated body          |         |  world domain's sim map |
        |  wheel-velocity primitive|         |  (owned by world)       |
        |  verbs, camera, depth,   |         +-------------+-----------+
        |  scan, distance, odometry|                       |
        +------------+-------------+                       |
                     | reads and moves                     | reads
        +------------v-----------------------------------v-+
        |  the world: house layout, continuous pose,        |
        |  solid objects, movers, sim clock                 |
        +------------+--------------------------------------+
                     | one geometry
        +------------v-------------+     +----------------------------+
        |  the raycaster           |     |  map library (named houses,|
        |  picture, collision,     |     |  mover scenarios)          |
        |  ranges, visible extent  |     +----------------------------+
        +--------------------------+
```

| Part | Owns | May not |
|---|---|---|
| The world | The house layout, the robot's continuous pose, the objects and their positions, the movers, and the sim clock | Decide anything. It moves the robot only as far as the body asks and the geometry allows |
| The raycaster | The single geometry that draws the camera frame, stops a move, and answers every range query | Keep a second collision model. Two models are how a robot drives through a wall it can see |
| The simulated body | Turning wheel commands into motion, the discrete verbs as wrappers over that one path, and every sensor reading | Bypass the safety layer for a guarded verb, or report what the body achieved as what it was commanded |
| Sensor noise model | Opt-in noise, dropout and range limits on distance readings | Be on by default |
| Movers | People and pets as solid objects that walk a closed path on the sim clock; opt-in disc movers that walk at the robot (3.234.A) | Ever move closer to the robot than the keep-out allows, but for the opt-in disc movers, which stop short of contact |
| Map library | The named houses and their mover scenarios | Be chosen by decision code. The backend factory picks the house a body stands in; judges (sweeps and live suites) pick their own |

Three boundaries carry the weight:

1. **Nothing in the brain or the control service imports the simulator.**
   The backend factory is the only place that picks it. Tests enforce this
   (`CLAUDE.md` section 2). A code path that reaches the simulator directly
   would make the hardware swap a rewrite.
2. **The simulator never runs a real detector on its own pictures.** Its
   frames are flat-shaded renders. It reports synthesised detections, taken
   from the same geometry the picture is drawn from and marked as
   synthesised (`PLAN-onboard-perception.md` 1.12).
3. **Ground truth is read only by judges.** The truth readouts and the
   object listing exist for sweeps, live tests and the twin's error
   display. No policy or safety check reads them.

The fake motor board (motor-board domain) and the world domain's map
backend are built on this simulator, and each is owned by its own domain.

**Under the fake motor board the simulator is not in the robot server's
process** (`PLAN-ros-alignment.md` 3.36). The physics, the house and the
fake board run as one program, and the sensors are cast from its published
state by one or more others; the robot server opens the board's serial
line and reads the sensors from outside itself, as it will on the car. Two
reasons: the configuration that rehearses the car should hold only the
car's code in the robot server's process, and on the Jetson the simulator
in that process starved the 20 Hz safety loop. Sensor readings that cross
the boundary carry their age, and one older than a stated bound reads as
no reading, so a dead sensor program fails safe. Under `mode: sim` the
simulator stays in-process.

## Decisions

### A grid-world raycaster, and no second simulator

**Decision.** The house is a grid of cells (wall, floor, door) with a 2D
raycaster. A physics simulator was not adopted, and Gazebo was
rejected again when ROS 2 arrived.

**Alternatives rejected.** Gazebo and similar physics simulators. The
ROS plan rejected Gazebo because "a second one is a second thing to
disagree with the first" (`PLAN-ros-alignment.md` section 1). The ROS
container instead drives this simulator through the same robot-server
wheel route the car will use.

**Trade-off.** It is fast, deterministic and in-process, so thousands of
missions run in a sweep. Walls are axis-aligned, the world is 2D apart
from one height per object (below or above the lidar's plane, 3.74) and
a floor that can drop or rise (stair cells 3.159, bumps 3.247), and
nothing has mass or friction, but for the opt-in slip against a low thing
(3.263) and the chassis' tilt on its sprung wheels with an IMU reading
(3.247) (`PLAN-ros-alignment.md` section 4).

**Reversed for contact** by the decision below (3.329, approved in
principle by the user 2026-12-04): the grid stays the navigation
simulator; contact gets a second body.

### Contact physics in a second body: MuJoCo beside the grid (3.329)

**Status: approved by the user 2026-12-04; in process behind
`RobotInterface` (3.329.AU, 2026-12-06).** Built: B and C (2026-12-07);
calibration against the Rover is 3.329.D, then E.

**Decision.** The grid stays the simulator for navigation: the
1,000-house sweeps, the frozen references, every pinned sweep and the
camera picture. Contact gets a second body, built on MuJoCo
(`mode: mujoco`, one more backend behind `robot/factory.py`):
* braking and slip on a floor;
* a skid-steer pivot's scrub;
* an edge that holds or is crossed;
* shag;
* the chassis on its springs;
* the balance board as a free body that rocks.

The body builds each house from the same map modules, so the two cannot
disagree about a layout. Collision, the scan, the depth grid, the
distance and contact all come from MuJoCo's own geometry, by ray and by
contact. Ground truth for safety is its contacts against obstacles,
never the readings the veto uses. It passes the body contract, holds no
ROS and changes nothing in `robot/safety.py`. A result from it counts
as evidence only in a condition that 3.329.E trusts against the Rover.

**Why reversed.** Each force-carried problem the Rover has hit is, in the
grid, a hand-written rule on a `[PLACEHOLDER]`, and several of those
rules carry failed bars:
* slip against a low thing (3.263);
* a step that holds a slow push (3.230);
* the sprung chassis (3.247);
* the speed ramp (3.261);
* step edges (3.315);
* braking (3.44).

The grid cannot pose the balance board at all: a deck that rises over
the top plate while its fulcrum stays under the lidar's plane (3.290). A
physics engine produces these from mass, friction and contact, with
constants the attended Rover session (3.329.D) can measure.

**Alternatives rejected.**
* Keeping one simulator and fitting the rules offline (3.73's premise,
  superseded).
* Moving the navigation sweeps onto the physics body: a separate
  decision, not taken.
* Drake and Chrono: in 3.329.A1's bake-off they were 9x and 17x short
  of the real-time bar.
* Genesis: it failed the board and the speed bars in round 2.
* Isaac Sim: it needs an RTX-class GPU, and its extra is the picture,
  which 3.246 showed does not reproduce the Rover's failures.
* Gazebo: rejected twice, as above.

MuJoCo (round 2: elliptic cone, `impratio` 10, 1 ms, `implicitfast`)
was the only engine to meet every bake-off bar
(`evaluations/mujoco-3329/engines/RESULTS.md`).

**Trade-off.** "A second thing to disagree with the first" is now true
on purpose. 3.329.F turns each disagreement between the two into a
recorded finding, with the Rover's data deciding where D measured it.
The physics body is slower than the grid, so it is used for contact
scenes and missions, not thousand-house sweeps. Its contact constants
are placeholders until 3.329.D. Its camera frame is still the grid's
picture of the body's pose, with no tilt and no contact scenes. MuJoCo
is an optional install (`requirements-mujoco.txt`), and the suite runs
without it. The design is 3.329's section A.

### Two simulators, two jobs; MuJoCo becomes the gym for contact skills once calibrated (2026-12-07)

**Decision (2026-12-07: the user asked for this record; the grid staying
is 3.329's decision of 2026-12-04).** Neither simulator replaces the other.
* **The grid is the navigation and decision gym.** It runs a mission in
  about a second, poses 1,000 imported houses, and carries the frozen
  references and every pinned sweep. The learned decisions train and are
  judged here (`docs/policy/ARCHITECTURE.md`): when to call the cloud,
  which frontier next (the room-feature ranker, 3.125), where to search
  first. None of their rewards depend on contact physics.
* **MuJoCo is the contact simulator now, and the contact-skill gym after
  calibration.** Today it judges the contact sections (3.329.F) and sends
  braking and scrub constants back to the grid (3.329.E5). Once 3.329.E
  has fitted it to the Rover's runs (D) and judged it on held-out runs, it
  becomes where narrow contact skills are learned:
  * crossing rug and mat edges at the right speed;
  * backing out of a high-centre;
  * speed by clearance (3.236.C);
  * the balance board.
  Each is learned only in a condition E trusts. Each gets its own section
  with bars written before training, and is judged on the Rover.

**Why MuJoCo is not the gym yet,** though training is its main use in
robotics:
1. What this project learns today is decisions, and the grid scores them
   about 10x to 100x faster than MuJoCo (real-time factor 11.7, 3.329.B-2).
2. The driving is deliberately not learned. The board's wheel loop, nav2
   and `robot/safety.py` keep path following and the veto (3.65; rule 4).
   A contact skill proposes a speed or a manoeuvre, and the safety layer
   still vets every move.
3. Its constants are `[PLACEHOLDER]`s until D. The sim-to-real gap is
   unmeasured, and the early signs disagree with the Rover:
   * the model's scan sees the balance board 15 of 15 times, the real
     scan saw nothing (3.290, 3.329.C2);
   * the engines high-centre at a 6 mm edge the Rover crossed 7 of 7
     times (3.230).
   A policy trained now would learn the model's errors.
4. Its camera is the grid's picture (3.246 closed realism), so no policy
   that acts on what the camera sees trains there.

**Why not 100% MuJoCo.**
* The 1,000-house sweeps would cost days in place of hours.
* The frozen references would have to be re-derived.
* No navigation result the project has depends on contact. Where contact
  does matter, E5 carries MuJoCo's fitted constants into the grid.

**A learned world model** stays deferred: it needs far more Rover logs
than exist (3.329's alternatives). It is revisited when logged drives
accumulate (3.335's demonstrations, D's frame logs) and after E has
measured MuJoCo against the Rover.

### One geometry for the picture, collision and every range

**Decision.** Collision, the distance reading, the depth grid, the lidar
scan, the discovered map and synthesised detections all cast rays through
the same geometry that draws the camera frame.

**Alternative rejected.** A separate collision model for the mover. A
robot could then drive through a wall the camera shows.

**Trade-off.** Any change to the ray geometry moves every sensor at once.
That is why the picture is pinned by a golden image and the ranges by
sweeps. One deliberate exception: the scan the safety layer reads is cast
more exactly than the picture and the map, which keep the cast their tests
are pinned to (`PLAN-ros-alignment.md` 3.18). Both still read the same
house.
A second, under the MuJoCo body (3.329, above): its collision, scan,
depth grid and distance come from MuJoCo's geometry, but its discovered
map and camera picture still come from the grid house it was built from.
A contact scene or a board that has moved is then in the scan and not in
the map or the picture. That is recorded as a limit, not hidden.

### Continuous pose and wheel velocities as the primitive (R0)

**Decision.** The pose is continuous (position and heading as real
numbers). The body's primitive is a left and right wheel angular velocity,
integrated with differential-drive kinematics. The discrete verbs are thin
wrappers over it, and they still mean one cell forward or the angle asked.

**Alternatives rejected.** Integer cells and cardinal headings, because
nav2 cannot drive them and a target off a cardinal direction could never be
centred. A body twist as the primitive was also rejected: on the car,
`diff_drive_controller` owns the twist-to-wheels conversion, so a sim that
took a twist would leave that conversion and its chassis constants
untested until hardware day (`PLAN-ros-alignment.md` 3.1).

**Trade-off.** The verbs keep their old extent, so every step budget,
recorded demo and safety threshold stays comparable. The verb speed is
chosen to keep the verbs' old timing, not taken from the motor's rated
speed.

### Synthesised detections, not a detector on renders (1.12)

**Decision.** The sim reports detections from geometry. A detection is
reported at the bearing of the part of the object the camera can see, and
not at all when the object is hidden (3.32).

**Alternatives rejected.** The sim taking no part in perception testing.
Making the renderer realistic enough for a real detector.

**Trade-off.** The sim tests the consumers of perception: triggers,
steering, arrival and arbitration. It never tests the detector. Any claim
about detection accuracy must come from real frames. Arrival has two
halves since 2026-10-02: the sim tests the DISTANCE half (the lidar), but
the IDENTITY half -- a cloud call on the arrival frame -- is faked from the
sim's own ground truth in every sweep, and on a live sim mission it is a
real model looking at a raycaster render. Neither says how often the real
model confirms a real target (see Open questions).

### Objects are solid to everything that senses or moves (3.9)

**Decision.** Decided by the user on 2026-09-26: "objects must be treated
as solid to emulate the real world". The camera still draws objects as
billboards.

**Alternative rejected.** Objects as labels on floor cells. The robot drove
onto its target and then searched for it.

**Trade-off.** No measurable cost to arrival. The 3.9 re-measurement read
98.3% at both 90% and 80% detection, against 98.6% and 98.4% before.

### Some objects are lower than the lidar (3.74)

**Decision.** An object may carry a height. One lower than the lidar's
plane stays solid to the body, so driving onto it is a contact, but the
scan, the map built from it and the camera's level depth row do not see
it. Only the depth camera's floor band does, a body-fixed near-field block
with its own minimum range. A sock, a cable or a shoe is what a real
lidar misses, and a floor band that could not fail in the sim would be
untested. Heights go by label, so a moved object keeps its height. Only
`complex_house_hazards` has any by default (an opt-in scatter lays low
things in any house, 3.237.A), so every other house senses exactly what
it did before.

**Alternative rejected.** Full 3D geometry. One threshold (above or below
the plane) is all the safety question needs, and it keeps the raycaster.

**Trade-off.** Elevation inside the band is not modelled: a 1 cm cable
and a 10 cm shoe read the same, where a real depth camera may lose the
cable in the floor. Part B's on-car criteria measure that.

### Realism is opt-in and off by default

**Decision.** Real time, sensor noise and dropout (S4, S5), encoder drift
(R5) and movers (3.30) are each switched on explicitly. With all of them
off, the simulator is exact and instantaneous.

**Alternative rejected.** Realism on by default. Every pinned trace and
step count would then be a statistical statement, and the unit suite would
pay for sleeps it does not need.

**Trade-off.** A default run is flatter than reality. A phase that depends
on noise or drift must say so in its criteria and switch it on.

### Movers hop on a sim clock and never close the gap (3.30)

**Decision.** A mover is a solid object that hops cell to cell around a
closed path on the simulator's own clock. It never hops closer to the robot
than a keep-out beyond the chassis' turning circle. It may step past at the
same distance, or move away.

**Alternatives rejected.** Continuous movers by default, which need a
moving disc in the ray caster. 3.234.A added them opt-in: a disc that
walks at the robot and stops short of contact, so a sweep can test the
veto against something that closes the gap. The first keep-out rule, "wait whenever the next
cell is inside the keep-out", deadlocked a person against a waiting robot
in a doorway.

**Trade-off.** Responsibility is clean: the robot can only come closer than
the stop line by its own motion, which is what the ground-truth metric
measures. The cost is that the sim cannot show a pet darting at the robot.

### Houses at real proportions are added, not substituted

**Decision.** The starter house, with doors one cell wide, stays the
default that most tests were measured on. A scaled house with 0.90 m doors (R6) and
the user's own first floor (from the appraisal sketch) are added beside it.

**Alternative rejected.** Rescaling the starter house, which would have
re-tuned every test written against it.

**Trade-off.** Results must name their house. nav2, the R1 sweeps and the
live ROS chain suite are judged in the scaled house, because the starter
house's doors leave the UGV Rover too little margin
(`PLAN-ros-alignment.md` 3.21, 3.24; the numbers are in the engineering
spec).

### Many houses come from ProcTHOR's floor plans, not a second simulator (3.66)

**Decision.** ProcTHOR-10K's 1,000 `val` houses (AI2, Apache-2.0) are
taken as floor plans only (rooms, walls, doors and what stands on the
floor) and rasterised into the same `GridWorld`, selected by name like
any other house. A sweep can run in hundreds of layouts
nobody tuned a policy to.

**Alternatives rejected.** Running AI2-THOR, Habitat or Gazebo itself:
each is a second simulator to disagree with the first (the decision
above). Drawing more houses by hand: each carries its author's habits, which is what the sweep is meant to escape.

**Trade-off.** The houses are generated, not real: rooms are rectangles
on a 2.1 m lattice, walls have no thickness in the source and are a cell
thick here, and objects on surfaces are dropped. They widen the policy's
test set; they are not a stand-in for the user's house or for real
images.

### The renderer is Python, and it is the vision policy's real input (S2)

**Decision.** The raycaster was ported from the twin's JavaScript into
Python, so the sim body returns a real image like every other backend.
The JavaScript copy was deleted on 2026-09-25.

**Trade-off.** The render is the model's input on this backend, so it is
lit like a room, not themed like the UI. Whether that makes a vision run
discriminate between models is unmeasured (`sim/renderer.py`'s fidelity
note).

## Contracts

| Neighbour | Direction | Category | Ownership |
|---|---|---|---|
| Body contract (docs/body/ARCHITECTURE.md) | Robot server and in-process missions call the simulated body | In-process interface | The body contract is owned by the body domain. The simulator implements it in full, including wheel state and scan |
| World domain's sim backend | Reads the simulator's world | In-process, shared state | The simulator owns the world state. The world backend only reads it and builds its discovered map |
| Robot server (control-api) | Calls the body. Its wheel loop advances sim time, and its idle ticks let movers walk while the robot waits. Publishes the name of the house that was built | In-process under `mode: sim`; under the fake motor board, separate programs: the board's serial line, and HTTP for sensors and truth (3.36) | The server owns time pacing. The simulator owns what happens in that time, and a built house carries its own name |
| Sim-only routes (object listing, moving furniture) | The twin and tests call the robot server, which calls the world | HTTP/JSON at the server, in-process here | Served by control-api. A backend with no house answers "not implemented". Ground truth: no decision may read it |
| ROS container (ros domain) | Its hardware plugin posts wheel velocities to the robot server, which integrates them here | HTTP at the wall, then in-process | ROS never touches the simulator directly |
| Fake motor board (motor-board domain) | Wraps a sim body and turns its wheels from the serial protocol | In-process | Owned by motor-board |
| Acceptance sweeps and live tests | Read ground truth and the house name | In-process or HTTP | Judges only |

## Failure modes and resilience targets

| Failure | What the simulator does | Target (the commitment) |
|---|---|---|
| A sim result is read as a statement about real rooms | The renderer carries a fidelity note. Detections are marked synthesised. The plans list what the sim cannot show (`PLAN-sim-hardening.md` section 7, `PLAN-ros-alignment.md` section 4) | No claim about detector accuracy, VLM accuracy on photographs, slip, lidar on glass, or stopping distance is ever made from sim data; from the MuJoCo body (3.329), slip and stopping distance only in a condition 3.329.E trusts |
| The robot's body ends up inside a wall or object | Moves are checked against the chassis outline along the way, not only at the end. Pivots stop where a corner would touch | 0 contacts and 0 penetration in the ground-truth sweeps of 3.18, 3.19 and 3.30 |
| The safety layer lets the robot get too close | Not the simulator's job to prevent. Its job is to measure it honestly on ground truth | Sweeps judge travel-to-contact on truth, never on the readings the veto uses. Accepted bar: 0 runs under 18 cm (3.18, 3.30) |
| The picture changes silently | A golden image pins the picture | Any render change fails the suite until re-blessed after a person looks at it |
| A realism feature changes default behaviour | Every feature is off by default | With features off, pinned traces and output are identical to the pre-change code (3.30 criterion 4) |
| A sensor read sees half-updated objects | Object updates are atomic to readers | Concurrent readers see either the old table or the new one |
| A mover and a waiting robot block each other | The mover may step past at the same distance | No deadlock in the 3.30 nav2 runs |
| A live test runs in the wrong house | The robot server reports the house that was actually built, for every body standing in a sim house (the fake motor board included), never what the environment says now | A live suite refuses to judge a lap in a house it was not written for |
| An unknown house or mover scenario is named | Start-up refuses with the valid names | Never a silent fallback to another house |

## Open questions

- **Closed 2026-10-24: a sim frame's arrival is confirmed from geometry**
  (the user; `PLAN-ros-alignment.md` 3.98). The nearest object at the
  frame's centre must be the target; `sim_arrival_confirm: cloud` keeps the
  paid call on the render. The policy domain owns the rule.

- **Low obstacles.** Answered by 3.74 part A (objects with a height, a
  floor band in the sim's depth grid). Open: whether flat things (a cable)
  should be invisible to the simulated band, as they may be to the real
  one; decide on the car's numbers (3.74 B3).
- **Wheel slip.** Not modelled in general in the grid, because the coefficient is
  unknown (the MuJoCo body of 3.329 models it, approved in principle); it lands at R8 calibration on the car. One opt-in exception
  (3.263, opt-in): a translation held by a low thing counts all
  of the commanded travel on the encoders, the worst case of the Rover's
  tracks on shag carpet against a balance board. A wall or a tall thing
  still stops the encoders.
- **Sim time vs ROS time.** The sim uses wall-clock pacing. A ROS clock
  publisher would make regression runs deterministic and is not needed yet
  (question 4).
- **The home's interior.** The outside walls are measured. The interior
  walls, doorways and the staircase are inferred and marked provisional
  until the user corrects them.
- **Does the lit renderer help a vision run?** Unmeasured until the next
  paid closed-loop run (`CLAUDE.md` section 5, Stage 1).
