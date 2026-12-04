# DRAFT v4: hurdle criteria built on sensor fusion and recovery

*Draft, 2026-12-04. Not in any plan section (3.329 is held by another
session); nothing built or measured. Replaces v1
(a scratch draft, not kept), which judged contact only, and v2. v3 adds: E2's drag signal, E5 (real
sensor faults and delays), E6 (sensors the Rover does not have yet),
S1's zero-tolerance list, S3's turns, reverses and false bumps, and S6-S10
(a sensor down, clutter traps, false and stale hazards, the Rover itself,
and evidence). v4 adds E7 (glare and reflections on the depth camera),
E8 (the battery under motor load), S11 and S12 (the Rover keeps working
through both), and two measurements for the Rover session (the user,
2026-12-04).*

## The goal (the user, 2026-12-04)

For every hurdle the Rover meets in a house:

1. **See it and avoid it**, by sensor fusion: the D500 lidar, the OAK-D
   depth camera and the pan-tilt camera together recognise an approaching
   hurdle, and the Rover steers around it or stops short. Not pushing
   through it.
2. **If it bumps one anyway, know quickly.**
3. **Then reverse and find a way through.**

So the simulator is not judged on whether a board slides convincingly. It
is judged on whether it can **test those three behaviours honestly**: show
each sensor what the real sensor would see, produce the signals a real bump
produces, and behave as the Rover would while it backs out.

## Not every hurdle should be avoided

Some must be crossed, or the house is unreachable. Each hurdle gets a
**wanted behaviour**, written now:

| Wanted | Hurdles (ranks from "Fifty Household Hurdles") |
|---|---|
| **Cross** (slowly, square on) | thresholds, tile lips, carpet and rug edges, door saddles, gate bars, cord covers, vents, shag and carpets, yoga mats (1-4, 9, 32, 42, 43, 48, 2) |
| **Avoid** (steer around, stop short) | the board, shoes, slippers, socks, clothes, towels, toys, LEGO, balls, pens, cables, bowls, boxes, bags, pillows, pet beds, books, remotes, cups, chair legs and a step-below-the-lidar corner, chair and lamp bases, plant pots (5-8, 10-20, 23, 27-31, 35-38, 45-47, 49, 50) |
| **Never approach** | stairs down, steps up, sofa and plinth overhangs (39, 40, 33, 34) |
| **Yield** (stop and wait, then go around) | pets, feet, doors, another robot (21, 22, 41, 44) |
| **Leave when felt** (often unseen) | spills, paper, plastic bags (24-26) |

## Which sensor should see what (the fusion map)

What each real sensor can and cannot see, from the repo's own records:

* **D500 lidar** (one plane 12 cm up, 360 degrees; its own mast blinds the
  rear arc, so reverse is refused as `astern_occluded`, 3.218): walls, chair
  and table legs, people's legs, tall boxes, pets standing. **Misses**
  everything under 12 cm, and an overhang whose edge sits above the plane
  (3.290's board).
* **OAK-D floor band** (forward only, about 15-150 cm ahead, objects more
  than `FLOOR_MARGIN_CM` above the floor plane, 3.74, 3.222): shoes, a balled
  sock (3 cm), boxes, bowls, the board's low part, a step's riser, a drop
  ahead (3.159). **Misses** flat things (a 1 cm cable never reads, 3.222),
  anything inside its ~14-20 cm near limit, the sides and rear, and glossy
  floor in daylight (3.222).
* **Pan-tilt camera** (fixed tilt down, YOLOE on hazard classes, steers
  only, reach about 1.8 m, 3.231, 3.239): cables, socks, towels, toys, pet
  bowls, slippers (the classes in `brain/hazards.py`), plus whatever classes
  are added. **Misses** classes not named, and what is outside its frame.
* **Gaps no sensor covers today:** flat cables when the camera misses; an
  overhang at body height (3.290, 3.233); everything behind the Rover; a
  spill. These are where bumps will happen, so the bump layer matters most
  there.

Bump signals the Rover already has: wheels turning while the pose does not
move (3.263 `SlipWatch`, a 4 s window); wheel feedback against the command
(3.35); the IMU's tilt (3.247, 3.315). Not yet used: the IMU's acceleration
spike at impact, and the IMU's yaw rate against the wheels' (a roller or a
spill turns the body without the wheels asking).

## Part E: what the engine must provide (judged in the re-run, all four engines)

The fair setup, the plausible parameter box P and the ten scenes H1-H10 stay
as in v1. Each scene now runs in **three phases**, and the engine is judged
on what it gives each phase.

* **E1. Sensors, for avoidance.** In every scene the engine produces:
  * the D500 scan: 450 rays at 10 Hz from 12 cm, with the mast's rear
    occlusion and per-point timing (3.42);
  * the OAK-D floor band: a depth image from the camera's real pose and field
    of view, with its near limit, from which the floor band is computed by
    the robot server's own code;
  * the pan-tilt camera's view: which objects are in frame, with bounding
    box and floor-contact point, for the simulator's stand-in detector (rule
    1.12: the simulator tests the consumer, not the detector). An RGB image is
    recorded where the engine can render one, not required.
  * **Bar:** each hurdle in H1-H10 appears in exactly the sensors the fusion
    map says it should, and is absent from the ones that miss it: the board's
    low part in the floor band but not the scan; a 1 cm cable in no depth
    reading; a chair leg in the scan. Checked against an analytic answer as
    A1's K6 was. A sensor that cannot be produced on the container's CPU is
    recorded per engine (Chrono's sensor module is believed to need an NVIDIA
    GPU: **unverified**).
* **E2. Bump signals.** When contact happens (forced, phase 2), the engine
  produces the signals the Rover's sensors would: wheel joint angles
  (encoders), body pose, and an IMU (acceleration and rate at 20 Hz).
  * **Bar, where the Rover has evidence:** the 12-01 board stall gives
    wheels turning with the body still (`SlipWatch` fires); the 12-02
    board gives the top plate under the raised edge; the 12-02 carpet edge
    gives a nose-up pitch of several degrees (3.315). For some point in P,
    each reproduced.
  * **Recorded:** the IMU spike at each impact; yaw-rate disagreement on the
    pen and the spill.
  * **Drag (new in v3):** something caught on the Rover (a sock round a
    wheel, a cable on the axle, a towel under the belly) shows as wheels
    slower than commanded under load, or the body pulling to one side. The
    engine reports wheel torque and speed so the signal exists in the
    simulator. **Recorded**, no bar: the Rover has no evidence yet.
* **E3. Recovery physics.** After each forced contact the Rover reverses
  0.3 m along its own track (the retrace, 3.248) at 0.1 m/s.
  * **Bar (physics-required):** where nothing holds the Rover from behind,
    reversing frees it; wedged under an overhang, it frees it or the engine
    reports the wedge holding with contact forces that say why. No blow-up
    while freeing.
  * **Recorded:** what drags along when it reverses (a cable, a sock, the
    board).
* **E4. Speed with every sensor on** (replaces v1's H11 alone). The
  cluttered `scaled_house` of v1's H11 with E1's three sensors at their rates
  (scan 10 Hz, depth at the OAK-D's 15 fps, camera view at the mission's
  frame rate) and E2's IMU at 20 Hz: **real-time factor >= 2** (B6's real
  need), one engine at a time.
* **E5. Real sensor faults and delays** (new in v3). Fusion is only tested
  honestly if each sensor fails as the real one does. The engine must let
  these be applied, from the simulator's existing models (S5 noise, 3.42
  timing) where they exist:
  * **noise and dropouts:** lidar returns lost on dark and glossy surfaces;
    the floor band blind on glossy floor in daylight (3.222); the camera
    stand-in's recall and false positives per class (3.74: 0.8 and 0.05
    until measured);
  * **delays:** each sensor's age when the decision is made, from the
    Jetson's measured numbers (perception median 61 ms, p90 110 ms a frame;
    depth at 15 fps; scan at 10 Hz), with time in the loop (S4 of
    `PLAN-sim-hardening.md`), so a stop that is late on the Rover is late in
    the simulator;
  * **the near blind zone:** the floor band reads nothing inside its near
    limit, so a hurdle first seen far off and then lost at close range must
    be remembered, not forgotten.
  * **Bar:** each fault can be turned on per sensor, seeded, and the run
    stays repeatable to the bit (H12).
* **E1b. The camera at any pan** (v3, from the user's reverse idea). The
  engine renders the pan-tilt camera's view at any pan and tilt, with the
  Rover's own body (deck, lidar mast, wheels) blocking what it blocks, so
  how much floor behind the Rover the camera really sees is measured, not
  assumed. **Bar:** the view at pan +/-90 matches the geometry above, the
  chassis occlusion included. **Recorded:** the floor area visible behind
  the rear bumper at pan +/-90 for field of view 66, 120 and 160 degrees.
* **E6. Sensors the Rover does not have yet** (new in v3). The fusion map's
  gaps (behind the Rover, overhangs at body height, flat cables) may be
  closed more cheaply by hardware than by software. The engine must make it
  easy to add a virtual sensor at any pose and try it before anything is
  bought: a rear time-of-flight sensor, a rear-facing camera, a wider lens or a pan
  past 90 degrees for the pan-tilt camera (the ST3215 servo can turn
  further; the cable cannot, `pan_limit`), a bumper contact switch (the fastest
  bump signal there is), the camera tilted up for overhangs, a wheel-current
  reading.
  * **Bar:** a new ray or contact sensor added in under an hour of work,
    reported to the brain through the robot server like the real ones (rule
    1). **Recorded:** the hours it took per engine.
* **E7. Glare and reflections on shiny floors** (new in v4; the user,
  2026-12-04). What the Rover showed (3.222, 2026-11-29, `a7-recheck`, no
  motion): on polished hardwood in daylight the OAK-D Lite (passive stereo)
  returned **no depth over most of the near floor**: the near-floor return
  share by image column ran **0.35, 0.27, 0.32, 0.47, 0.91, 0.95, 0.35,
  0.07, 0.02, 0.01**. The floor mirrored the front door's and windows'
  daylight, and the white column and wainscot; only the centre strip, where
  the grain shows, returned depth. The drop guard therefore refused every
  move (`drop_unseen`, ring 0 of 30). Clean reflections also read as a
  **"lip" 50-60 cm out**: a mirror image measured as depth below the floor.
  * **What the simulator must do:** floors carry a gloss (matte, satin,
    polished) and a texture (grain or plain); rooms carry bright sources
    (windows by time of day, lamps). The depth camera's model then makes
    (a) **holes** where the floor mirrors a bright source into the lens, or
    where the floor has no texture for stereo to match, and (b) **phantom
    depth below the floor** where it mirrors an object (the reflected ray's
    distance). A floor is a plane, so a reflected ray is one extra ray cast
    in any engine; the model may live in our sensor layer on top of the
    engine, and the engine is judged on letting it (rays, materials, light
    positions). Photorealistic rendering is not required.
  * **Bar:** with the 11-29 room's geometry (the Rover's pose and camera
    tilt from the log, a bright door and windows at the right, a white
    column at the left, polished hardwood), the simulated return share by
    column follows the measured pattern (each band within 0.2), the ring
    reads 0 of 30, and a reflection reads as a below-floor run 50-60 cm out.
    The same room with a matte floor or with curtains drawn returns the
    floor. **Recorded:** the D500's dropouts on the same glossy and dark
    surfaces.
* **E8. The battery under motor load** (new in v4; the user, 2026-12-04).
  What the Rover showed: under motor load one sample read **0.5-0.6 V low**
  (11.75 -> 11.13 V; 11.54 -> 11.06 V) on a pack resting at 11.4-11.8 V
  (3.225, `evaluations/battery-sag-3225/`); and dips as the motors start
  that **paused the Jetson's stack** (the user's report). The thresholds the
  dips must be judged against: the Jetson runs from **9 V** (9-20 V input,
  `JETSON-BOM.md`); the ladder's Low 10.5 V, Reserve 10.2 V and Power-off
  10.0 V under load (3.137, placeholders); a full 3S pack 12.6 V.
  * **What the simulator must do:** a pack model in the fake board:
    open-circuit voltage by state of charge, minus internal resistance times
    the motors' current, plus a **start-up transient** (the inrush as a
    stalled motor starts, deepest when all four start together or push a
    stalled load). The motors' current comes from the engine's own wheel
    torque and speed each step, so a wheel pushing a board on carpet draws
    more and sags deeper than one cruising on hardwood: the hurdles and the
    battery are the same run. The fake board reports `v` at its real rate,
    and the Jetson's input is modelled as well: a dip under 9 V is a
    brownout (the stack's processes stop and restart, 3.135 F23).
  * **Bar:** (a) cruising, the simulated sag is 0.5-0.6 V at 11.1-11.8 V,
    as 3.225 measured; (b) start-up dips match D0b's measured depth and
    length once measured (until then: swept from 0.5 to 2.5 V deep, 20 to
    200 ms long, `[PLACEHOLDER]`); (c) repeatable to the bit with the dip
    seeded. The engine is judged only on giving per-step wheel torque and
    speed, which every engine should.
* **H12. Stable and repeatable** as in v1.

**Decision rule** as v1, with E1-E6 in place of v1's J bars: an engine
failing H12 or E4 (unless every engine fails E4), or unable to produce a
sensor in E1, a signal in E2, a fault in E5, the glare of E7 or the wheel
torque E8 needs at all, is out (E6's hours
are recorded, not a gate); one missing an evidence bar
in every point of P is out. Several left: the user chooses.

## Part S: what the software must then do (judged later, on the chosen engine)

These judge the brain and the robot server, not the engine. They are why
the engine is chosen, and they are written now so the engine is picked for
them. Through the real path (`MissionRunner` -> explore -> `robot/safety.py`
-> the body), houses with the fifty hurdles laid by a seeded rule, survey
speed, many seeds.

* **S1. Avoid what can be seen.** For hurdles the fusion map says a sensor
  sees, wanted "avoid" or "never approach": **no contact in >= 90 % of
  approaches**, judged on ground truth (stopped >= 18 cm short or passed
  around, `tests/footprint_sweep.py`'s bar). Per sensor, the share of
  avoidances it caused is recorded, so a sensor that adds nothing shows.
  "Never approach" (stairs): **0 falls**.
  * **Zero tolerance** (new in v3): no contact at all, in any seed, with a
    pet or a person (they matter more than the Rover), no fall at a stair,
    and no pull on a cable that ends at a device (a lamp or charger pulled
    off a table). 90 % is for socks and shoes, not for these.
  * **At the speeds the Rover drives:** nav2's 0.20 m/s and the 0.3 m/s an
    escape uses, so a stop that works only when slow shows.
* **S2. Cross what should be crossed.** Thresholds, edges and carpets:
  crossed in >= 4 of 5 approaches, with no false hazard left on the map
  where the crossing was (3.315's tilt trips are this failure).
* **S3. Know a bump quickly.** For every contact (forced, or with a hurdle
  no sensor sees): the Rover stops pushing **within 1.5 s median, 3 s worst**,
  of first contact, on fused signals (wheels against pose, wheel feedback,
  IMU spike, tilt). **In every motion, not only forward** (new in v3): a
  corner clipped while pivoting (3.19) and, above all, a bump while
  reversing, since the rear is blind and the retrace is the only check
  there. Today the backstop is `SlipWatch`'s 4 s window and 3.83's
  20 s `STALL_S`, so this is a real tightening. False bumps on open floor:
  **<= 1 per 10 minutes** of driving, **and no bump verdict while crossing
  what should be crossed** (a threshold or a rug edge is not a collision;
  3.315's tilt trips are this mistake).
* **S4. Back out and get through.** After a bump: the hurdle is marked
  (3.263's felt hazard), the Rover reverses along its own track (the rear is
  blind: the retrace is the only reverse it may make, 3.218, 3.248), and
  re-plans.
  * **Looking back with the pan-tilt camera** (the user, 2026-12-04). Before
    and during every reverse the camera pans toward the rear quarter the
    reverse sweeps (and to both sides in turn on a straight retrace), and its
    hazards gate the reverse as they gate forward moves (steer and refuse,
    never the safety veto: rule 4). What it can reach, worked from the
    repo's geometry (pan +/-90 degrees by the cable, `pan_limit`; field of
    view 66 degrees, `hazard_camera_hfov_deg`, a `[PLACEHOLDER]` until the
    arrival run-book's U6; the lens 3.9 cm ahead of centre): at full pan it
    sees out to **123 degrees** from forward, while the reverse corridor's
    edges lie at **145 degrees** just behind the bumper and **166 degrees**
    0.3 m back. So it covers the **rear corners and sides**, which a reverse
    arc or a pivot sweeps, but **not the strip straight behind**: a blind
    wedge of about 114 degrees astern (60 with a 120-degree lens, 20 with a
    160-degree one). Behind the Rover, the strip it is about to reverse over
    is still covered only by memory: it was seen clear by the forward
    sensors when the Rover drove over it seconds earlier, and the hazard
    list remembers what they saw. Memory fails for what moved in since: a
    pet or a person, the zero-tolerance case.
  * **Bars:** (a) the camera turns to the reverse's side before the wheels
    move, and back forward after; (b) a hurdle placed in a rear quarter after
    the Rover passed (a shoe, a toy) refuses or bends the reverse in **>= 90 %**
    of runs; (c) the dead-astern strip is reported as unwatched in the log, so
    no reverse claims to have been checked where it was not.
  * **Prerequisite on the Rover:** the gimbal is commanded open loop today:
    the board cannot read the servos, and turning gimbal reads on slows the
    board's loop until the wheels refuse (3.223). Panning while driving
    waits on the replacement board (due 12-08) reading the servos, or on
    3.231's fixed angles extended to a "look back" angle. **>= 80 % of bumps end with the Rover moving on by another route
  within 30 s, and no second contact with the same hurdle** in the mark's
  life.
* **S5. No cost to progress** (section 7 rule 4): survey coverage within 3
  points of a hurdle-free baseline's, and finds no fewer.

* **S6. One sensor down** (new in v3). S1 run again with each sensor off in
  turn (lidar, floor band, camera). Hurdles the remaining sensors cover are
  still avoided at S1's bar; the rest fall to S3 and S4, not to luck. This
  shows what each sensor is worth, and that the Rover is safe when one
  fails on the day.
* **S7. Clutter and traps** (new in v3). Several hurdles within a metre of
  each other (a sock by a cable by chair legs; 3.83's dining-room trap;
  3.248's corner): the Rover gets out, or stops and reports itself boxed in
  within 60 s. **Never** a loop of bump, reverse, bump on the same spot: at
  most two bumps per trap.
* **S8. False and stale hazards** (new in v3). (a) False hazards never seal
  a doorway or a room: survey coverage stays within S5's bar with the
  camera's false-positive rate at twice the placeholder. (b) Things move: a
  sock picked up between missions must not stay a no-go spot forever; a
  hurdle removed is driven over again after its mark expires
  (`FELT_TTL_S`, 600 s) or in the next mission.
* **S9. On the Rover, not only the simulator** (new in v3). Every S bar
  passed in the simulator is checked on the Rover with a real hazard kit
  (3.231.D's sock, shoe, cable and doormat; 3.239's run-book; the balance
  board), the user present. A simulator pass alone does not ship a
  behaviour; where the two disagree, the simulator is corrected (3.329.E).
* **S10. Evidence for every bump** (new in v3). Each contact, simulated or
  real, keeps its signals (wheels, pose, IMU, scan, floor band, camera
  hazards) from 3 s before to 3 s after, and a phone-playable video in the
  simulator, so a missed or late detection can be explained and the
  thresholds tuned on data rather than guessed.

* **S11. Working on shiny floors** (new in v4). In E7's glare room, at the
  times of day that produce glare: (a) the Rover never treats a reflection
  as a drop or a lip it must stop for forever (3.222's sticky stop: an edge
  is confirmed from two viewpoints before it holds); (b) where the depth
  camera cannot see the floor, avoidance falls to the other sensors (S6's
  bar for "floor band down"), at reduced speed, and the Rover keeps moving:
  survey coverage within **10 points** of the same room without glare; (c)
  never a fall at a real drop in the same room (the zero-tolerance list),
  which is why 3.222 sends drops to cliff sensors (3.242).
* **S12. Working through battery dips** (new in v4). With E8's model on,
  across the hurdle houses, at every state of charge from full to Low:
  (a) a motor-start dip that stays **above 9 V** never pauses, restarts or
  powers off anything: not the Jetson's stack, not the robot server's
  ladder (its two-sample, at-rest rule, 3.137), not the home trip's reserve
  (3.225's rested value); (b) the ladder still steps at its levels on a
  real, sustained drop, as 3.137's criteria say; (c) a dip **below 9 V**
  is survived: the robot server's watchdog stops the wheels, the stack
  restarts, the mission ends cleanly or resumes, and no stored data is lost
  (3.135 F14); (d) **recorded**: the deepest dip per hurdle, so the
  pushes that sag hardest (a stall on shag, four wheels starting under
  load) are known, and the drive can soften its starts if they approach
  9 V.

## For the Rover session (new in v4)

* **D0b. The battery's dips, measured.** The board's `v` logged at its full
  rate and the Jetson's own input rail (`tegrastats`'s input power) with
  timestamps, through: a start from rest on hardwood and on shag, four
  wheels together, a push against a fixed block, a pivot, at a full and a
  half-charged pack. Gives each dip's depth, length and timing, and whether
  the Jetson's pause came from its input falling or from software reading a
  sagged sample. E8's placeholders are replaced by these numbers.
* **D9. The glare room, measured.** The 11-29 spot at two times of day and
  with curtains drawn: depth return share by column, the RGB still, the
  window and lamp positions by tape. E7's bar is then judged on two rooms,
  not one.

## Honest limits, stated now

* The fusion map is from the repo's records; the floor band's and camera's
  real reach on the Rover is still partly unmeasured (3.222, 3.231).
* S's numbers (90 %, 1.5 s, 80 %, 30 s) are proposals written before any
  measurement, chosen by judgement from today's gaps (4 s and 20 s
  detection, the 12-01 repeat stalls). They are the user's to accept or
  change before they are measured.
* The rear stays blind until a sensor covers it; S4's reverse is the retrace
  only, so a hurdle that arrives behind the Rover is out of S4's reach.
* The board and other overhangs at body height have no sensor today
  (3.290). E1 makes the gap testable; it does not close it. E6 is how a
  hardware fix would be tried first.
* What paused on the Rover during the dips is from the user's report; the
  repo does not yet say whether the Jetson's input fell below 9 V or a
  sagged sample tripped a software check. D0b decides, and S12 covers both.
* E7's glare model is geometric (mirror rays and texture), not a rendering
  of light. It is judged against one measured room until D9 adds a second.
* The camera is tested through a stand-in detector, not real pixels (rule
  1.12). Its real recall comes from the Rover's frames (3.231, 3.239), and
  E5 should be set from that once measured.
