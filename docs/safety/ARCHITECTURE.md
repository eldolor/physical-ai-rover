---
kind: architecture
domain: safety
status: current
verified: 2026-11-26
---

# Safety -- architecture

The safety domain decides what may move the wheels. It has three parts: a
local layer that vets every motion against what the robot's own sensors
see; an authority order that says who may drive when more than one party
wants to; and a watchdog that stops the motors when commands stop coming.
Read this for the rules and the reasons behind them. The
[engineering spec](../engineering/safety/ENGINEERING.md) has the margins,
the clearance sources, the refusal reasons and the ground-truth sweeps that
pin them.

## Purpose

Every party that can move this robot is fallible. A vision model guesses
distances it cannot measure. A person on a phone has a laggy picture. A ROS
planner can freeze, and once did (`PLAN-ros-alignment.md` 3.15). The safety
domain makes the robot safe regardless of which of them is driving. **The AI
sits at the bottom of the hierarchy**: it proposes, and the layer below
re-checks with its own sensors and can refuse.

Who depends on it: the robot server
([control-api](../control-api/ARCHITECTURE.md)), which hosts the
arbitration and the watchdog and runs every motion through the vet; the
brain ([mission](../mission/ARCHITECTURE.md)), which must react correctly
to each kind of refusal; and the ROS chain ([ros](../ros/ARCHITECTURE.md)),
whose wheel commands the vet re-checks. Without it, a confident model
decision drives into a wall, and two drivers fight over one robot.

## Components and boundaries

```text
  person (D-pad, curl)    brain mission     nav2 goal / ROS chain
          \                    |                    /
           +------ authority order (who may drive) +       <- robot server
                               |
                      the vet (may this move?)             <- local safety layer
              cone ahead | swept corridor | rear | pivot
                               |
                      the body (wheels, sensors)
                               |
                   watchdog: silence -> motors stop        <- robot server
                   board heartbeat: host silence -> stop   <- motor board
```

| Part | Owns | Boundary |
|---|---|---|
| **The vet** (`robot/safety.py`) | The only definition in the project of "the path", "clearance" and "may this move". It carries out guarded verbs itself | Talks only to the body contract. It knows nothing of drivers, HTTP or ROS |
| **The authority order** | Who holds the robot, and the ranks | Lives in the robot server. The rank table lives on the body contract because the brain may import that and little else |
| **The watchdog** | The deadman on command silence | Lives in the robot server process, not the brain |
| **The ROS-down fallback** | What happens to driving when the ROS chain stops responding | The robot server's decision. ROS cannot judge its own death |
| **Ground-truth instruments** | Judging whether the vet worked | Share no geometry code with the vet they judge |

Outside this domain, and in series with it: the brain's own failsafes
(vision timeout and failure budget, hung-tick detection, the halt gate,
in [mission](../mission/ARCHITECTURE.md)); ROS's `twist_mux` and
`collision_monitor` ([ros](../ros/ARCHITECTURE.md)); and the motor board's
heartbeat ([motor-board](../motor-board/ARCHITECTURE.md)).

## Decisions

### Safety is local, and it is the last word on every path

Every motion, from any driver and through any route, passes the vet on the
robot. That covers verbs, standing wheel commands, and the ROS chain's wheel
posts. A person on the D-pad gets the same collision protection as an AI
decision. **No exception for a body that cannot report its wheels** (3.34): a real
motor board before its first feedback, or with feedback gone stale, refuses
every non-zero command and verb `no_feedback`, so nothing moves on it
unvetted, and the blind-reverse rule never has to guess whether the body
moves. **Rejected:** trusting the brain's own check. The brain keeps one
as an early out, but the robot's check is authoritative, and both must be
able to veto. **Rejected:** relying on ROS's `collision_monitor` on the
navigation path. The two collars run in series with this layer last,
because this layer must keep working when ROS hangs
(`PLAN-ros-alignment.md` 3.15, 1.1).

### Re-check the sensor, never the AI's claim

The layer never takes a distance from a policy. Model-reported obstacle
fields disagree from about 0% to about 100% across models on the same frames
(CLAUDE.md section 3c), so on the car the range sensors decide.

### What the sensor could not see is neither clear nor blocked

A zone or beam that could not be measured never enters a distance
comparison. Read as a distance, every dropout would stop the robot. Read as
clear, the robot would drive into what the sensor missed. If nothing at all
observes the ground a forward move would cross, the move is refused; the
same holds astern for a body that really moves (below). A single scalar
sensor with no way to say "unmeasured" fails toward stop. Rotation was the
deliberate exception until 3.274: a body that carries a lidar now refuses a
turn nothing can see around too; one that carries none (a phone walk, a
replay) still turns (below, "Rejected, then reversed").
History: `PLAN-microduck-transplants.md` M3; `PLAN-ros-alignment.md` 3.18
part 2.

### The path is an angle from the body, not a share of the sensor

"Ahead" is the cone the chassis sweeps over one move, chosen by bearing
relative to the body. **Rejected:** the middle half of the sensor's columns.
On a 360-degree sensor that is the whole forward hemisphere, which vetoes
every corridor (`PLAN-onboard-perception.md` 5.1). **Rejected:** the
direction the camera points. A camera left panned by a preempted mission
once guarded a forward move with a cone looking sideways
(`PLAN-ros-alignment.md` 3.18).

### The chassis' swept corridor is checked too, in series with the cone

The cone is sized for one move, so close in it is narrower than the robot.
An obstacle off a front corner sits outside it. A second check looks at
everything beside and ahead of the chassis outline, placed relative to the
body, and asks whether anything lies in the strip the chassis will sweep.
Whichever check reads less decides.
**Rejected:** widening the cone. That refuses every narrow doorway.
**Rejected:** treating returns beside the body as blockers. A straight move
cannot close on them, and nav2's stop polygon froze the robot against a door
jamb for exactly that reason (`PLAN-ros-alignment.md` 3.15, 3.18).

### What lies under the lidar is checked by the depth camera's floor band (3.74)

The lidar sees one plane, 12 cm up. A sock, a cable or a shoe is under
it. The depth camera's near floor is a third check in series, on the same
footing as the corridor: each return is placed relative to the body and
counts only inside the strip the chassis will sweep, by the same rule as
the scan's. Forward only; the band sees neither the sides of a pivot nor
astern, and inside its minimum range it is blind: a creep after the band
stopped the robot can drive into what it can no longer see (an open
question below). **Rejected:** fusing with the lidar (a band return the scan
also holds is the scan's). A lidar point just outside the corridor could
excuse a low object just inside it, and under noise it fused almost
nothing (3.74 review). **Rejected:** letting a detector's
"hazard" veto motion. A camera can be wrong; recognition steers
(3.74 part C), measurement vetoes.

### A drop is a wall at the end of seen floor, and unseen floor is not clear (3.159)

The lidar and the cone see a stairwell as open space; the floor band looks
for things, not for missing floor. The depth camera's `drop` block says,
per column, how far floor runs and what ended it: an edge (the floor
falls away) or a thing. It is a fourth check in series. Because the camera
is blind under the bumper and astern, a frame alone cannot answer, so the
robot keeps a **floor memory** in its own dead-reckoned frame (odometry,
egocentric: body state), one per robot, shared by every controller over it.
A straight move may go only as far as remembered floor reaches along the
swept corridor; an edge, or floor never seen, is a wall. Reversing onto
floor the robot has not driven or seen is refused. A turn is refused when
a corner would swing onto a remembered edge; turning away never is. The
room before a drop is the full bar from it at every speed, a creep's
included: a creep may nose up to a sock, never to a stair. Where the
camera cannot see (the band from the bumper to its minimum range, floor
behind a wall) the memory's rules are inferences from geometry, judged
on ground truth (3.159.B). **Rejected:** the lidar's open space as
"clear" (it is 12 cm up). **Rejected:** a frame-only rule: under the
bumper nothing would ever be clear, or everything would. Whether the
Rover also needs IR cliff sensors is decided on its own stair edge
(3.159.C).

### A stairs zone a person marked is a hard stop, judged on the pose (3.243)

There are no cliff sensors, and the depth camera's drop block cannot see
glossy hardwood in daylight (the user, 2026-11-29). So a person marks the
stairs once on the saved map, and the robot server refuses any move whose
swept chassis would cross the zone grown by a margin (0.15 m). It is a
fifth reading in series, on every path: verbs, the D-pad, the brain and
nav2's twists. It never replaces the drop guard. The position is the world's
pose (allocentric, rule 2), carried forward by the wheels between reads.
**A pose that goes stale or is lost** grows the line to 1.0 m (plus 10% of
the wheels' travel since the last good pose). Motion toward a stairs zone
that near is refused, and motion away is not. **No pose since start, or
another map**, places nothing, so nothing is refused. That is never silent:
`/health` carries the state and the twin says it plainly. The zones are kept
on the robot server's own disk, per saved map, so the veto needs neither the
brain nor a mission after a restart. 3.161's areas and walls stay what they
were: no veto. **Rejected:** treating every zone as a veto. A person's zone
round a rug must not trap the D-pad, and 3.161 measured autonomy keeping
out of them. **Rejected:** refusing all motion with no pose. Every boot
before localisation would freeze the D-pad, and the twin's plain line is
the honest answer.

### Where the floor cannot be seen, a drop is what is seen below it (3.249)

On glossy floor in daylight the stereo camera returns no depth over much of
the near floor, so a guard that needs the floor seen refuses every move, and
it was switched off for attended runs (3.222). The evidence mode keeps a drop
guard on there by asking only for what a drop does show: a point seen below
the floor plane. Such a point was reached through the plane, so the floor is
missing where its ray crossed it, a place fixed by the pixel alone. Each
such place is a candidate edge that stops a straight move through it while
seen, and becomes a remembered edge once seen again from another spot (a lip
stays put, a reflection on a glossy floor moves with the camera). **Floor the
camera cannot see stays unknown and is never a veto by itself** (M3). This is
weaker than the floor memory (a lip with nothing visible below it is not
seen) and stronger than no guard; the user chooses it per run. The same evidence, confirmed the same way,
becomes no-go hazards that explore and nav2 plan around: steering, never the
veto. **Rejected:** "floor unseen = drop" (it refuses every move on glossy
floor). **Rejected:** a sensed drop written into a person's stairs zones (a
sensor writing a hard no-go into the person's file is the user's call).

### On the car the depth camera is read by the robot server, and a dead one is blind, never absent (3.222)

The OAK-D feeds two vetoes, so like the lidar it is read by the robot
server itself, not through ROS, and turned into the same two blocks the
simulator publishes: the safety layer cannot tell the car's band from the
simulator's. A camera that stops delivering publishes both blocks with
every zone unusable, never no block: no block would read as "this robot has
no drop sensor" and switch the floor memory off, while an unusable block
keeps it on, so the robot may drive only as far as floor it has already
seen and then stops. Its age counts against the clearances only while it is
fresh: a dead camera's readings are never compared, so its age must not
shrink the lidar's. **Rejected:** a depth cone over the whole field as a
fifth check; the lidar's corridor and the band already cover the strip the
chassis sweeps, and a second veto over the same space only adds false
stops.

### A turn is refused only when it closes on something

A rectangle's corners swing beyond its sides when it pivots, so rotation is
vetted. A turn that would bring a corner too close and is closing the gap is
slowed to what keeps the margin. A turn that opens the gap is never touched.
**Rejected:** exempting rotation. Under it, all 120 close pivots in the
sweep came within 1.0 cm of something or touched it. **Rejected:** blocking every turn near furniture, because a robot
pinned against a sofa must always be able to turn away
(`PLAN-ros-alignment.md` 3.19).

### Reversing is checked on every path

Decided by the user: backing up is vetted against the rear, for the D-pad's
reverse verb and a negative wheel command alike. A rule that covers one of
two ways to back up is not one (`PLAN-ros-alignment.md` 3.10).

### A body that cannot see astern does not reverse

**Decided by the user, 2026-10-02** (`docs-review/SPEC-REVIEW.md` finding
3). When nothing observes the ground behind the robot, and the body really
moves (it reports its own wheels), every way of backing up is refused: the
reverse verb, a standing reverse command, and a guarded verb's corrective
pass astern. This is "unobserved is not clear", applied astern exactly as it
already applied ahead. On the car it means: no reversing until its rear
sensing gives a usable scan. The lidar driver is built and its checks on
the real D500 were met as 3.140's L0.6 (2026-11-26). A body that moves nothing (a recorded walk), or whose motion
is a person who can see (a phone walk), keeps reversing, because its
reverse cannot hit anything the robot is responsible for. Turns were
allowed blind until 3.274 (below).

**Rejected, then reversed (3.274, 2026-12-01):** refusing turns too when
nothing can see. The argument was that a robot pinned against something
must always be able to turn away. 3.271 measured what it cost: with the scan
dropped mid-pivot the chassis touched on 518 of 600 runs, from 0.1 s blind,
because the scan is the only sensor that sees the ring a pivot sweeps. 3.274
measured the other side: of the starts pinned within 3 cm, as many turn away
once the scan is back (91 of 100) as with it never lost. So the freedom
blind turns bought was only the blind interval itself, which a robot that
cannot drive straight blind spends still anyway. A body that carries a lidar
(`scan_expected()`) now refuses every turn while its scan is unusable; a
phone walk or a replay, which has none, still turns.
**Rejected:** keeping blind reverse, the behaviour until this decision. It
backs the robot into whatever it cannot see; the rear is exactly where a
forward-facing robot has the least idea what is there.

**Trade-off accepted:** until rear sensing works on the car, it cannot back
out of a dead end, and a guarded move that overshoots forward cannot correct
itself backwards; it stops where it is. Since 3.274 a car whose lidar is out
does not turn either, a person's D-pad included: it is moved by hand until
the scan is back.

### The robot's own parts seen by its lidar are not obstacles ahead, and hide what is behind (3.218)

**Decided by the user, 2026-11-26** (`PLAN-ros-alignment.md` 3.218). The
Rover's lidar sees the pan-tilt mast right behind it, inside the chassis
outline, in every scan. A measured "self box" in the body frame names that
part. Returns inside it are not obstacles to a FORWARD move: the mast is
behind the lidar and moves with the body. Astern the mast means what it
is: the lidar cannot see behind the body, so with a self box set every
reverse is refused as `astern_occluded`, even in a scan that happened to
miss the mast -- the same rule as "A body that cannot see astern does not
reverse". **One exception, decided by the user 2026-11-26 (3.224): ground
the body itself just drove across.** It occupied that ground moments ago,
so a reverse may go back along its own recent track -- straight, within
3 cm of the line and 10 deg of the heading, no older than 120 s, at most
50 cm of track a back-out, slowly on the ROS path -- with the end of the
track treated as a wall. The accepted risk is something that moved in
behind since (a person, a pet). **Since 3.248 (the test day's corner,
2026-11-29), floor the chassis outline covered counts too**, and
the brain's REVERSE may line up on it first. A straight track is
not enough after a turn: a rear corner leaves the lane the body came in
by, so a robot that turned in a corner had no way out. The body's recent
track now also records the floor its outline lay wholly over (aged and
cleared like the track). A reverse may go straight back while its outline,
less a 2 cm tolerance, stays on that floor; 3.224's room still applies
wherever it is larger. When the brain's REVERSE is short of room
because the rear is unseen (no track, the track's end, or a return the
lidar sees in the corridor astern, such as a wall alongside), the robot
server first turns the body to the
nearest heading (at most 60 deg) whose covered floor and visible corridor
astern both give room: in practice it undoes the turn that brought it in.
The turn is vetted like any turn, then the reverse is vetted as before;
a refused or stopped turn refuses the reverse, and a drop or a stairs zone
astern never starts one. A
person's REVERSE never turned (the user, 2026-11-29) until 3.256, below;
the server keeps the last word, and the
brain's own check hands such a reverse to it rather than refusing first.
**Since 3.253 (the Rover, 2026-11-30), that judgement waits for a scan
taken after the turn.** On the car a scan is up to a tenth of a second old
and part of it is taken while the body turns, so a wall beside the body,
seen from headings it has just left, showed up in the corridor astern and
refused the reverse the line-up had just made room for (in the simulator
with the lidar's real timing, 6 of 24 corner escapes backed out, against
24 of 24 with an instant scan). Before the line-up looks for a heading,
and after each line-up turn, the server waits until the body has been
still briefly and its readings are younger than that stillness, at most
half a second, moving nothing; past that it judges what it has, which
refuses. A refused unseen-rear reverse now says what the track held (its
size, the best covered lane and its heading, the scan's age, the last time
it was dropped and why), so a run on the car shows which limit it met.
**Since 3.256 (the user's decisions D1 and D2, 2026-11-30), a person's
REVERSE lines up too, and autonomy's backs out in legs.** D1, "let it line
up first", reverses the 2026-11-29 rule: a person's D-pad REVERSE (a tap;
a held press is a standing wheel command and stays straight) short of room
astern turns onto the covered track exactly as the brain's does -- the same
fresh-scan wait, search and vets -- then backs out, one leg. D2, "back out
in legs": a D-pad run-in leaves short lanes with turns between, and in 8 of
24 simulated corners no lane cleared the bar by enough to be worth a turn.
The brain's REVERSE now backs out along the track in up to four legs: when
a leg stops at the end of its lane before the distance it asked for, it
lines up with the next part of the track and backs out again, each leg the
same REVERSE with every vet and the same bar at its end (20 cm, or the
creep's 3 cm). A leg may line up for less room than the first (4 cm above
the bar rather than 10). Every turn a line-up chooses keeps the outline,
less the same 2 cm tolerance, on covered floor at every degree it passes
(unchosen turns are judged by the pivot guard, as above): without that a leg's turn
swung a corner 3 cm outside floor the body had covered. The legs share one
verb's time (7 s), so the brain's request still ends inside its 10 s; a
later leg refused ends the escape with what was won. Nothing unseen
becomes clear: each leg only chains moves each of which was allowed before.
The brain's own safety check judges the scan with the same box,
read from the robot server; when it cannot read one it uses none, which
refuses more, never less. Turns are judged on what the lidar sees: the mast never
blocked one (a return inside the outline does not close under rotation),
and the blind arc behind it counts as clear beyond the mast.

**Rejected (3.248):** backing out along any covered floor in a straight
line only (the brief's first form). Measured, it frees nothing after a turn
of more than about 5 deg. Also rejected: the server following the recorded
path backwards arc by arc (more motion of its own than one turn needs), and
changing explore's escape (its rule is 3.245's).

**Rejected:** removing the mast's returns from the scan. The scan format
reads a missing return as clear, so the rear would read clear where it is
hidden: "unobserved is not clear" broken at the source, for every reader.
**Rejected (the user):** refusing turns near the unseen arc (search and
explore turn in place constantly); raising the lidar above the mast (no
blind arc, but parts and new measurements).

**Trade-off accepted:** a turn can swing a rear corner into something the
Rover never saw behind it. The box must lie wholly inside the outline,
with a margin, so it can never hide a thing at the body's edge;
it is a property of one car, measured on it, and unset everywhere else.

### A body whose scan stops does not go forward

**3.144, from the board's FMEA row F9 (2026-11-03).** The same rule ahead:
a body that really moves and has no usable scan -- the lidar stopped, or its
last revolution older than the driver's freshness bar -- refuses every
forward move, the verb, a standing command and a guarded verb's next period,
whatever the camera sees. Before it, forward was refused only when the
camera ALSO faced away, so with the lidar SIGSTOPped and the camera ahead the
board drove 101-105 cm on the depth cone alone: the cone cannot see the
chassis' corners, nor what lies under its view. A stopped move does not
restart when the scan returns; only a new command drives. Turns stopped
too in 3.274, for the reason above.

**Trade-off accepted:** a lidar that drops out for a moment stops the robot
for that moment, and a mission's FORWARD in it is refused.

### Stop at the line, and keep checking while moving

A move is re-vetted every control period and looks ahead. It may cover only
the room left before the line, so it slows and stops at the line instead of
being caught after crossing it. **Rejected:** vetting a verb once at its
start, which let a move allowed at 20 cm end past the wall
(`PLAN-ros-alignment.md` 3.22). **Rejected:** clamping only once the reading
is already under the line, which put one ROS-path move just under the bar
(3.24 G2). A move cut short is reported as executed, with the distance it
covered. A move that achieved almost nothing is reported as a refusal, so a
pinned robot ends its mission `blocked` rather than pushing forever.

### Who drives: stop, then a person, then one autonomous driver

```text
   stop  >  a person  >  one autonomous driver at a time
```

Ranks are by role, not by client. The five rules, each chosen because its
opposite is a real failure (`AGENT-HARNESS.md` 4.1):

1. **Stop is never arbitrated.** Anyone may stop the robot at any time.
   A stop zeroes the wheels, **and a person's stop ends any active
   navigation goal** (decided by the user 2026-10-02, built the same day;
   see below).
   A person's Stop also holds over every start tapped before it, however late
   that start arrives (3.399.R). The robot server counts the taps, and a start
   says which ones its page knew of. No clock is compared.
   The exception is a start that says nothing of Stops. It comes from an older page
   or a script, from a page that has not heard the robot server's count yet, or from
   one whose brain is too old to pass it on. It is refused only while a person's Stop still holds. Delayed past a
   Stop that a later start has lifted, or past a restart, it is taken. The safety
   engineering spec lists what else is not covered.
   For a schedule a person's Stop stands longer (3.448.B): until a person's search
   has begun after it (its first command was accepted). A restart does not forget that. If the robot server cannot
   tell, it takes a Stop as owed.
2. **Stop claims nothing.** Otherwise the loser of an arbitration takes the
   robot back by giving up.
3. **People share; autonomy is exclusive.** Two taps of a person pass. At
   the autonomous rank the holder keeps the robot until its claim lapses,
   so the brain and the ROS stack never interleave commands. This is the
   convention `twist_mux` encodes (`PLAN-ros-alignment.md` 3.10).
4. **Authority lapses on silence**, on the watchdog's own clock. There is no
   release call to forget, and one tap does not lock the brain out forever.
5. **An unnamed command ranks as a person.** The callers that do not name
   themselves are a person with curl, a script run by hand, or a test.

**A stop ends a navigation goal; it does not pause it.** Decided by the
user 2026-10-02 and built the same day. A stop also cancels any active goal, and
the cancel runs after the wheels are zeroed and off the stop's own path, so
a stop never waits on ROS. A person who wants the goal back sends it again.
**Rejected:** a stop that only pauses the goal, with a separate cancel
control. That keeps a goal resumable, but it means "stop" does not stop: the
planner keeps commanding and the robot drives on once the stop's hold ends,
which is the opposite of what the top of this order promises. **Trade-off:**
an interrupted goal is lost, and resuming it is one more action for a
person (`docs-review/SPEC-REVIEW-2.md` H1).

**A person's move ends a navigation goal too, under every drive.** Decided
by the user 2026-10-24 (`docs-review/SPEC-REVIEW-3.md` fix 11,
`PLAN-ros-alignment.md` 3.97). Under `drive: ros` a person's twist already
cancelled the goal (3.15); under `drive: direct` a person's verb won only
while it ran, and the planner drove on to the goal once their authority
lapsed. Now a person's FORWARD, REVERSE or turn ends the goal as a Stop
does, without a Stop's latch on the brain; panning the camera does not.
That holds for a goal sent before the move and still on its way to the planner
too (3.456), unless the planner's answer to a person's goal is lost; one sent
after the move is kept.
**Rejected:** nudge-and-resume (a person steers round something and the
goal carries on). It needs no re-tap, but the robot sets off by itself
after a release, changing one's mind takes a Stop, and nav2's progress
checker can abort a goal under a long, still take-over anyway, so "resume"
was never sure. **Trade-off:** a person who nudges the robot taps the goal
again.

**"Ended" means nav2 says so.** The goal lives in the planner, not in the
link to it, so a cancel that fails, or that reaches a goal the planner has
not yet accepted, ends nothing by itself. Until the planner reports the goal
over, the robot server holds the planner's wheel commands at zero and keeps
cancelling (`docs-review/SPEC-REVIEW-3.md` V2). **Rejected:** trusting the
one cancel, which let the robot drive on whenever the cancel failed.
**Trade-off:** while the link to ROS is down, a goal stopped before it went
down cannot be confirmed ended, so the planner stays held until a person
sends a new goal.

**An autonomous stop spares the goal.** Decided by the user 2026-10-03. A
stop from an autonomous driver other than the planner -- the brain -- still
zeroes the wheels, but does not end a goal. While a goal holds the robot
the brain cannot drive (3.23), so its stop can only be a loser's teardown:
a mission refused because of the goal stops the robot as it ends, and
before this rule that stop cancelled the goal that had refused it -- the
loser taking the robot back by giving up, which rule 2 exists to prevent
(`docs-review/SPEC-REVIEW-3.md` V1). **Rejected:** having the mission skip
its exit stop, which fixes one caller and leaves the rule false for every
other autonomous client; and letting only a person's stop end a goal,
which would stop the planner ending its own. **Trade-off:** the brain
cannot cancel a goal by stopping; it never holds the robot while one runs.

A navigation goal is an autonomous driver too. While one is pending or
active, every other autonomous command is refused, and a person is never
refused because of one (`PLAN-ros-alignment.md` 3.23). **Rejected:**
last-writer-wins, the arrangement before M4. The D-pad and a mission each
read the other's moves as the world changing under them.

### A refusal names its reason

A safety veto means "this move was unsafe; the next may be fine". A
preemption means "you are not driving; stop, do not retry". Those are
opposite responses, so every refusal carries a machine-readable reason, and
the brain branches on the reason rather than the prose (M4,
`AGENT-HARNESS.md` 4.2).

### The watchdog lives with the motors, not with the brain

The robot server stops the motors when no driving command has arrived
within the timeout. A sensing read is not a command. Otherwise a passive
observer polling the camera would hold the watchdog off for ever. A guarded
verb in progress is a busy driver, not a silent one. It is bounded and
re-vetted, and a stop still ends it. The watchdog depends on the brain
being a separate process, which is [control-api](../control-api/ARCHITECTURE.md)'s
decision ("The robot server and the brain are two processes"). The three
failsafes stay separate because each sees a failure the others cannot. The watchdog sees a dead link or a crashed caller. The brain's
vision budget sees a dead model service. Its hung-tick guard sees a brain
that is alive but stuck.

### When ROS dies, only a person drives

Under ROS drive, the robot server judges ROS alive from the actuator's own
regular wheel posts. **Rejected:** asking the container whether it is
healthy. The container can answer while the chain behind it no longer
reaches the wheels. The actuator's posts prove the end of the chain is
alive, but not every part before it: if another part of the container dies
while the actuator keeps posting, ROS still reads as alive (see Failure
modes). **So a failed send to the bridge counts too: it marks ROS down**,
and the fallback below applies. Decided by the user 2026-10-02 and built
the same day; ROS is up again once the bridge answers. **Rejected:** making the container exit when one of its nodes dies.
That is only a launch-file change, but it covers only deaths the launcher
sees, and a hung bridge is not one. **Rejected:** both together, which adds
the launch change for no case the bridge-failure rule misses on the
commanding path. **Trade-off:** a dead multiplexer or controller behind a
live bridge still reads as alive; its verbs achieve nothing and come back as
safety refusals, which fails toward stop (`docs-review/SPEC-REVIEW-2.md`
M2). While ROS is down, a person's verbs run through the
direct path, which uses the same vet, re-checked every period. Every
autonomous command is refused with a reason that ends the mission. Recovery
needs no restart (decided by the user, `PLAN-ros-alignment.md` 3.24 G3).
**Rejected:** refusing everyone, which leaves a person unable to move the
robot out of the way. **Rejected:** letting autonomy continue on the direct
path, which would give one mission two sets of motion semantics.

### The stopping distance follows the speed the move was asked at

A straight move needs room to stop, and that room grows with speed. A move
asked at a creep (3 cm/s) keeps a small margin, 3 cm. Any other move keeps
the larger of the old 20 cm floor and its stopping distance, so today's
speeds keep exactly 20 cm and a faster one keeps more
(`PLAN-ros-alignment.md` 3.44). **The margin follows the speed ASKED, not
the speed the vet slowed a move to:** every approach is slowed as the line
nears, and keying on that would let every move creep to 3 cm. A command that
stands keeps the line it was sent at until the next one, however often it is
checked again at its slowed speed (3.447). Only a verb
can be asked at a creep; the ROS planner's twists always keep the full
floor. **Rejected:** a fixed 20 cm for every speed, which left the robot
wedged at 19 cm with no move allowed (3.43's furnished-home stalls) and is
too little for a faster planner. **Rejected:** a pure stopping formula,
which would cut today's speeds to about 10 cm, a loosening nobody measured.
The sensor's age is counted once, where readings are aged, not again in
the stopping distance. Braking is a placeholder until it is measured on the
car.

### Judge safety on ground truth, never on the vet's own readings

A sweep measures the chassis rectangle against the house's real geometry,
written independently of the vet. **Rejected:** judging by sensor readings.
The "flaky 18.0 cm" of 3.17 was a reading, and the truth under it was a
camera looking sideways (`PLAN-ros-alignment.md` 3.18).

### A dip over an edge stops the robot, and a person clears it

(3.247) The Rover has no cliff sensor, the depth camera's drop guard is
blind on glossy floors in daylight, and stairs zones need a pose. The body's
own attitude is the last line: when a leading wheel drops below level the
robot server stops every motion, backs the robot straight away a short way,
and holds until a person clears it. It is not cleared by itself, because
nothing else on the robot sees the edge, so autonomy would drive back into
it. It is a last-ditch guard, not a cliff sensor: the simulator shows it
catching a straight edge only at very low speed, missing an outside corner
approached on the diagonal, and stopping for door thresholds and doormats
as well (`docs/plans/ros-alignment/3.247-tilt-guard.md`). Braking pitches
the chassis too, so for a moment after the commanded speed drops (or a
reverse is stopped) the end that dips may dip a little further before it
trips; a real edge met at a steady speed is judged as before
(`docs/plans/ros-alignment/3.276-tilt-brake.md`).

For the attended runs that measure how the Rover meets rug edges, shag and
a board (3.329.D), the guard can be started in a record mode (3.331.G, the
user's decision of 2026-12-04): a dip under a 2 cm hard limit is logged as a
would-be trip and the run goes on, so the edge's crossing is measured
rather than cut short; at 2 cm or more the guard trips exactly as always.
It is a test instrument, not a setting: one start of the robot server only,
asked for by name by the test-day tool, only with the depth camera's drop
guard armed (the user's decision of 2026-12-04, after the cost below),
never before the IMU's axes are measured on the car, and shown on the twin
and in every health line while it lasts. In the simulator a real drop edge
reaches 2 cm only after the centre of mass is over it, so record mode
protects nothing at a stair or a ledge; that is why it needs the drop
guard on and runs attended, beside no drop. If the depth camera stops
seeing mid-run, record mode pauses by itself and the tilt guard stops at
small dips again until it sees.

### The brain may slow autonomy, never a person, and never past a bar

(3.250) The brain can ask the robot server to hold the chassis under a
speed for a while (3.244: stairs ahead). It is applied inside the safety
layer, on the one speed path, so it adds no way to move; it only lowers a
speed, and every clearance bar stays the one the move was asked at, so a
slowed move never gets a smaller margin. It lapses on silence and ends with
the mission. It binds the brain and ROS's planner; **a person's D-pad does
not obey it**: a person outranks the brain, is watching, and may need to
drive away from the very edge the cap is about (the same line as 3.248's
line-up, which a person's reverse never makes). **Rejected:** a cap kept by
the brain alone (nav2 drives its goals at its own speed, out of the brain's
reach), and a second speed path beside the vet.

## Contracts

| Between | Direction | Category | Ownership |
|---|---|---|---|
| Vet -> body | vet reads sensors and writes the wheel command | in-process (body contract) | The body owns readings. Only vetted paths write motion |
| Robot server -> vet | server calls the vet for every motion | in-process | The server owns the authority state and the watchdog clock |
| Robot server -> any driver | refusal with a reason | HTTP/JSON | The server is authoritative. Clients branch on the reason |
| Brain -> robot server | the brain names itself as a driver | HTTP header | The rank table on the body contract is the single source |
| ROS chain -> robot server | the actuator posts wheel commands, vetted every period | HTTP/JSON | The ROS actuator is the only wheel writer under ROS drive |
| Motor board <- hardware body | a heartbeat the board enforces on its own | serial | A deadman independent of the host process |

## Failure modes and resilience targets

The numbers below are acceptance bars that phases were closed against. They
are commitments, not tuning.

| Failure | Response | Target |
|---|---|---|
| A move toward an obstacle, any heading, any driver | Slowed, then stopped at the line | After every move, travel-to-contact no more than **2 cm** inside the stopping floor (**18.0 cm** at today's floor). The gap never falls below the smaller of its starting value and **1.0 cm** (3.18, 3.22, 3.24 G2) |
| A move asked at a creep, toward something close | Allowed to the creep margin, then stopped | The true gap never falls below the smaller of its starting value and **2 cm**, on 1440 starts within 25 cm, on both the verb and the wheel-loop path, with an instantaneous and a lidar-timed scan (3.44) |
| A faster move (0.4-0.5 m/s) | Stopped at its own, larger line | The 18 cm and 1.0 cm bars above hold, and the robot stops further out than at today's speeds (3.44) |
| A pivot near furniture | A closing turn is slowed or stopped. A turn away proceeds | No corner within **1.0 cm**. At least 95% of turns with room complete (3.19) |
| Camera panned away, no scan | Forward refused (path not observed) | A panned camera never stops the robot later than a centred one (3.18) |
| Nothing sees astern, on a body that moves | Every reverse refused; turns allowed | The robot never backs into what it cannot see |
| Sensor dropout | The zone or beam is dropped from the comparison. A scalar sensor that drops out reads zero, which vetoes: it fails toward stop | Never read as clear |
| Link to the driver lost, or the caller crashes mid-command | The watchdog stops the motors. Under ROS drive, a silent ROS input is dropped sooner by the ROS chain's own input timeout ([ros](../ros/ARCHITECTURE.md)); the watchdog is the backstop for a silent actuator | Motors stop within one watchdog period of the last command, plus at most the watchdog's own wake-up interval |
| Brain alive but stuck, or the model service down | Brain-side failsafes end the mission ([mission](../mission/ARCHITECTURE.md)) | The robot stopped and the mission `failed` |
| A person takes over from a mission | The mission is refused `preempted` and ends | The person's command executes. The mission never retries |
| Two autonomous drivers at once | The second is refused | One autonomous writer at a time |
| ROS container dies under ROS drive | Autonomy refused. A person drives on the direct path | The mission ends within **3 s**. A person drives within **2 s**. ROS is back without a restart (3.24 G3) |
| Part of the container dies while the actuator lives (the bridge, or the velocity multiplexer or controller), under ROS drive | With the bridge gone, the first send that finds it dead is refused as ROS-unavailable and marks ROS down; from then a person drives on the direct path and autonomy is refused, until the bridge answers again. With the multiplexer or controller gone, ROS still reads as alive; a verb achieves nothing and comes back as a safety refusal | **Met for the bridge** (Decisions, "When ROS dies, only a person drives"; built 2026-10-02): a person can drive and autonomy is refused, as for a dead container. A dead multiplexer or controller behind a live bridge is left as is: it fails toward stop |
| A person's move while a navigation goal is active | The move runs and the goal is ended, under either drive, as a person's stop ends it but with no latch on the brain; a camera pan leaves the goal. A goal sent before the move that the planner does not have yet is not kept either (3.456) | **Met** in process (3.97, `tests/test_person_verb_ends_goal.py`; 3.456, `tests/test_fallback_battery_goal.py`; against a fake planner); live under `drive: ros` it is 3.15's bridge cancel |
| A stop while a navigation goal is active | The wheels stop and, for a person's stop, the goal is ended: the planner's wheel commands are held at zero until it reports the goal over, through a slow or failed cancel and a goal not yet accepted; a person can set a new one. The brain's stop leaves the goal running | **Met** (Decisions, "Who drives"; built 2026-10-02, completed 2026-10-03 after `docs-review/SPEC-REVIEW-3.md` V1-V2). The not-yet-accepted case is pinned against a fake planner only; the real bridge's side of it is unverified live |
| The robot server process dies | The board's heartbeat stops the motors. Nothing vets the move until then, so the stop distance the live veto keeps already holds the heartbeat's blind travel plus braking (3.216) | Motors stop within the heartbeat (0.2 s) of the last send, without the host. **Met** in the simulator on ground truth (3.216: kills mid-FORWARD and mid-REVERSE, 0.15-1.0 m/s; 70 of 117 ended pinned under the old 1.5 s heartbeat, none under 18 cm now). On the car, unmeasured: braking (6.9(d)), the firmware's own heartbeat timing and the server's send cadence under load (3.216.D). A pivot is not yet covered: a dead server leaves the board turning for up to 0.25 s |
| A person or pet crosses the path | Same vet, same bars | The static-obstacle bars above hold with something moving (3.30) |

## Open questions

- **The floor band's blind range** (3.74). A creep or a pivot can carry a
  low object into the range the depth camera cannot measure. Remembering
  the sighting is stateful safety across three controllers; refusing a
  forward creep whenever the band is fitted costs the creep escape.
  3.431 built the memory, off by default: one instance the robot server
  hands its two controllers, the brain's keeping none, points held in the
  body frame by odometry until the band sees that floor clear or the robot
  moves 70 cm away. Whether to turn it on waits on 3.431's bars and the
  car's numbers. Owner: the user.

- **Braking, and a faster planner.** The stopping distance now follows
  speed (Decisions, 3.44), but its braking rate is a placeholder until it
  is measured on the car, and raising the planner's speed also waits on
  the relayed scan's time stamp (`PLAN-ros-alignment.md` 6.9). Owner: the
  user, on hardware data.
- **Calibration on the real chassis.** The cone's chassis width and the
  corridor's side margin are hardware-day measurements (R8). The
  sensor-to-bumper offset is not one: it stays at zero (3.442).
- **Closed 2026-10-05: driver names under ROS drive.** The server maps
  drivers to ROS inputs by rank (a person on the people's input), so every
  driver it accepts can drive under ROS. Decided by the user on the
  recommendation (handoff 3a).
- **Closed 2026-10-05: a person's goal outranks the brain.** A goal that
  names a person is that person driving, arbitrated at their rank; one that
  names no one stays an autonomous `ros` goal (3.23). Handoff 3b.
- **Safety-loop timing on the car.** Answered on the Jetson against the
  fake motor board: zero late safety ticks under full perception, SLAM and
  nav2 load (`PLAN-ros-alignment.md` 3.33, met with 3.37). Still open with
  the real lidar driver and motor board in the process.
