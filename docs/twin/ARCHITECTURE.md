---
kind: architecture
domain: twin
status: current
verified: 2026-11-22
---

# Web twin -- architecture

The web twin is the project's one user interface. It is a phone-first web
page, and it is a real HTTP client of the robot server, the brain service
and the cloud vision service. It holds no movement, safety, decision or
map logic of its own. It shows what those servers publish, and it lets a
person drive, start missions, walk a real house with the phone's camera,
and configure where everything lives. Read this for what the page may and
may not do, and why. Read the
[engineering spec](../engineering/twin/ENGINEERING.md) for files, routes,
constants and the test suite.

## Purpose

The page tests three different layers, and they are not the same question
asked three times:

- **Home and Drive** (one tab, Sim, until `3.132-ux-redesign.md` Stage 3)
  exercise the control software, against the simulator today and the car
  later: mission memory, the safety collar, the failsafes, driver
  arbitration, and the discovered map. Against the simulator they are also
  the only safe place to fire the failsafe drills.
- **Guide me** has nothing to do with the robot. A person is the actuator
  and the phone is the sensor. It answers the one question the simulator
  cannot: can the vision model read a real room?
- **Robot view** asks the same real-pixel question as Guide me, but in
  the robot's vocabulary: "what move would you make from here". It can
  also record the walk for later replay (the recordings domain). It can
  also drive a real brain mission closed-loop, with the person as the
  motor ("Drive via brain").

People depend on it to operate the system from a phone on any network.
Developers depend on it as a regression surface: every UI bug this project
shipped was found on a phone, not by the Python suite. Without it, the
brain and robot remain reachable only by command line, and the real-pixel
walks that the corpus is made of could not be recorded.

## Components and boundaries

```text
 +------------------------------- web twin (browser) --------------------------------+
 | battery and shutdown banner (every tab)                                           |
 | Home             | Drive               | Record              | Settings           |
 |  Find or Survey  |  joystick, STOP,    |  Guide me: steer a  |  robot, brain and  |
 |  Start or Stop   |  look               |   person            |  vision addresses  |
 |  mission card,   |  camera frame,      |  Robot view: the    |  and secrets,      |
 |  trip home,      |  depth strip,       |   robot's move      |  health, setup     |
 |  what it saw,    |  odometry, the map  |   + Record this walk|  code, schedules,  |
 |  next schedule   |  (goals, rooms,     |   + Drive via brain |  Shut down,        |
 |  (telemetry rows |  no-go zones,       |                     |  Engineer mode,    |
 |  in Engineer     |  re-map)            |                     |  debug             |
 |  mode)           |                     |                     |                    |
 | STOP bar (every tab, while anything moves)                                        |
 +------------------+---------------------+---------------------+--------------------+
        |                     |                      |                    |
        v                     v                      v                    v
  brain service          robot server         cloud vision service   robot server and
  (missions, what the    (body, safety,       (same origin when      brain service
  robot keeps)           world, battery)      deployed)
```

- **Home.** Starts and observes a mission running in the brain service:
  the job (find an object, or survey the house), Start or Stop, and one
  sentence that names the mission's state. Under it: the trip back to the
  dock, the picture the robot judged to be the target, and the next
  scheduled run. The telemetry rows are Engineer mode's.
- **Drive.** Manual control, readouts of what the robot senses, and the
  discovered map. On a saved map the map is also where a person sends a
  goal, names rooms, draws no-go zones and asks for a re-map.
- **Record.** Opens the phone camera full-screen and runs a timed loop of
  vision calls, drawing an overlay from each answer. It was the Guide tab
  until Stage 3.
- **Settings.** One robot address, one access code and one Connect for the
  robot and its brain; under Advanced, a separate brain or vision endpoint,
  their connection checks, the combined health line, a setup QR code that
  configures a second phone, schedules, the Shut down button, the
  Engineer mode switch, and a debug log.
- **On every tab.** The battery and shutdown banner at the top, and a STOP
  bar above the tab bar while anything moves. On Drive the banner is its
  title, over the camera view.

**Boundaries.** The page may not:

- **Move the robot except through the robot server's command routes.**
  Safety, arbitration and the watchdog all live on the server. Direct
  commands (the D-pad, look and stop) name the page as their driver, and
  since 2026-10-05 so does a goal tapped on the map: a person's tap is a
  person driving, and outranks a running mission (see "A person outranks
  the brain"; handoff 3b).
- **Decide anything a policy decides.** Missions run in the brain service
  and survive the tab closing.
- **Hold a copy of the house, the renderer, or any physical constant.**
  The map is the server's discovered map. The camera picture is the
  server's frame. The safety threshold it displays is read from the
  server.
- **Invent a verdict or a value.** It renders what a server reported. It
  says "not reported by this server" where a route is missing, and it
  draws nothing where there are no pixels, because blank and "no
  obstacles" must not look alike.
- **Talk to a simulator or a robot backend directly.**

## Decisions

### A thin client: no logic that a server already owns

**Decision.** The page carries rendering, input and configuration only.
On 2026-09-25 the ROS alignment deleted the in-page "local brain" (a JS
frontier explorer and a JS vision autopilot), the hardcoded copy of the
starter house, and the JS raycaster (`PLAN-ros-alignment.md` 3.2).

**Rejected.** Keeping the JS brain as a no-backend development path. Once
the twist multiplexer puts exactly one writer between any driver and the
wheels, a brain that dies with a browser tab cannot be that writer. Also
rejected: keeping the JS raycaster. It read a cell and a cardinal heading.
Under a continuous pose it drew a direction the robot was not facing, and
one call site fed that picture to the model (`tests/test_frame_source.py`
records the history).

**Trade-off.** The Sim tab now needs the brain service running to show
autonomy. The server's refusal of a second mission and the driver
priority order enforce "one brain at a time", where the page used to.

### Draw what the server publishes, and say so when it publishes nothing

**Decision.** Every readout comes from a route. Each one distinguishes
three states: a value, "this server does not report that", and "no
reading". Examples:

- The frame-source line says the server sent the frame, or that none
  came.
- Odometry says it has no encoders rather than showing zero.
- The depth strip outlines exactly the zones the server says the veto
  reads.
- The health line renders per-half answers using the verdict rule that
  belongs to the operations domain's health command.

**Rejected.** Computing a reading locally where the server's is missing,
or reducing the depth grid in the page. A second copy of a rule drifts,
and the page is the copy people believe.

### Phone-first, and tested in a real browser at phone width

**Decision.** The layout targets a phone viewport. The automated UI tests
drive the real page in a real browser at that width.

**Rejected.** DOM-only tests (jsdom). The two bugs that motivated the
suite were a model picker that never populated and one that rendered as a
40 px chevron. The second exists only under real layout. Each UI test is
confirmed red against its bug before it is trusted.

**Trade-off.** The UI tests skip without an installed browser, so a green
run on a fresh machine may have tested nothing here.

### A live camera with a 2D overlay, not WebXR

**Decision.** Camera access plus DOM and SVG overlays positioned over the
video.

**Rejected.** WebXR. Its support on iPhone was unsettled when this was
designed, and "AR-style" meant a directional arrow, not spatial anchoring
(`PLAN-ar-guidance.md` section 2).

**Consequence.** The page must be served from a secure origin (HTTPS or
localhost), and that drove the hosting decision below.

### Static hosting on the CDN, same origin as the vision service; the robot and brain through a tunnel

**Decision.** The deployed page is static files on a private bucket
behind the same CDN distribution that fronts the vision service. Vision
calls are same-origin and never preflighted. The robot and brain run on
the developer's machine. A single tunnel domain reaches them, split by
path (the operations domain owns the tunnel).

**Rejected:**

- **The page served by the robot server on ECS behind the shared load
  balancers.** This is how it ran until 2026-09-05. It was deleted with
  the VPC (`PLAN-aws-cost-redesign.md`).
- **Third-party static hosts,** which `PLAN-ar-guidance.md` section 2
  listed. Same-origin with the vision service is what makes vision calls
  work without CORS.
- **Opening CORS on the vision service.**

**Trade-off.** Locally the robot server still serves the page, so there
are two ways to load it. A saved endpoint can follow a person between
deployments. The page shows a notice whenever an endpoint's host differs
from the page's, except when the page itself was loaded from the
developer's own machine, where splitting the page and the services across
ports is the normal layout. It is a notice and not an error, because a
tunnel is a legitimate reason for them to differ.

### No content-hashed filenames: revalidate every load, and publish an explicit asset list

**Decision.** On the deployed site, pages and scripts are served
"revalidate every time". An explicit manifest lists every published file
with its type and cache policy. A test checks the manifest against what
the pages reference. Locally the robot server marks the page, the scripts and the
stylesheets "revalidate" too, so the decision's guarantee (page and
script never a version apart) holds on both.

**Rejected.** Hashed filenames. They need HTML templating and a build
step, for one page served to one household. Also rejected: a guessing
upload tool. The console's page has no extension, so a guessed type would
download it instead of rendering it.

**Why the test.** A file the page references but nobody published loads
the page with one feature silently dead. That has shipped five times.

### Throughput for a person, one-at-a-time for a robot

**Decision.** In Guide me and Robot view, vision calls overlap (a small
fixed number in flight), so a person walking gets a steady stream of
decisions. An answer overtaken by a newer one is discarded. An answer from
a previous session is discarded. Calls in flight count against the
paid-call budget, so overlap can never overshoot it. When a real mission
is driving (Drive via brain), the page allows one call in flight.

**Rejected.** A strictly serial loop. Its real cadence was the throttle
plus the model's latency, about 3 s on the model in use when this was
decided (dated; not re-measured on today's default). Also rejected:
unbounded overlap, which Bedrock throttles and which competes with
production for the account's quota.

**Trade-off.** Overlap raises throughput, not freshness. Each answer still
describes a frame one round trip old. A robot executing every answer
would be worse off, hence the single in-flight call under a mission.

### A person outranks the brain, and the page says who it is

**Decision.** Every command from the D-pad names the D-pad as its driver.
The server's priority order lets a tap pre-empt a mission (the safety
domain). The page shows who holds the robot and the last refusal with its
reason.

**Rejected.** Unnamed commands where the last writer wins.

**A tapped goal is a person driving too** (decided by the user 2026-10-05,
handoff 3b). The page names the D-pad as the driver of a goal tapped on the
map, so the server ranks it as a person: a tap during a mission takes the
robot, and the mission ends pre-empted, as a D-pad press does. A goal sent
by a program that names no one stays an autonomous navigation goal (the
safety domain's rule). The robot STOP button is not the same thing: it
holds the motors and claims no authority; the one thing it ends is a
navigation goal (decided by the user 2026-10-02), and a non-zero D-pad
movement cancels one too. To resume, a person sends the goal again. The
rule belongs to the [safety domain](../safety/ARCHITECTURE.md).

**Rejected.** Keeping the tap autonomous, refused while a mission holds
the robot: it contradicted the order this section exists for, and left a
person who had already said where the robot should go with no way to say
it except the D-pad.

**While explore asks, a tap on the map is a pick, never a goal** (the
user, 2026-10-20; `3.88-goal-tap-learning.md`). With "Ask me at each
goal" on, explore pauses at each choice and the page draws its candidates
on the map. A tap on one sends that pick to the brain. A tap anywhere
else sends nothing.

**Rejected.** Sending the tap as the person's own map goal. That goal
outranks the brain, so a correction would be a takeover and would end the
mission it was meant to teach.

### Two voices on one page, four tabs, and a STOP bar on all of them

**Decision** (`3.132-ux-redesign.md`, approved by the user 2026-10-31).
The page's first reader is a person at home with the robot, on a phone,
with no project knowledge. By default it speaks to them: the brain is
"the autopilot", an ending is a sentence, and the engineering detail is
hidden. Engineer mode, a switch in Settings, shows every readout in the
project's own words. Every string the page says exists in both voices in
one catalogue. The layout follows the tasks (Stage 3): Home to start and
watch a mission, Drive to drive by hand, Record for the camera walks,
Settings. While anything moves, a STOP bar is one tap away on every tab.

**Why the page and not a server.** Wording is the page's job. The servers
publish states and reasons by name, and the page chooses the words.

**Rejected:**

- **One page in the engineer's words.** This is what was built first. The
  review behind 3.132 found toasts printing raw outcome names, a HUD of
  fifteen three-letter codes, an idle robot's watchdog in alarm red, and a
  mission that could be watched only by scrolling past the D-pad.
- **A second page for operators.** One page keeps one set of calls and
  one set of tests. Engineer mode keeps every readout.
- **A framework and a build step.** The user's choice: plain scripts, and
  the deploy unchanged.
- **A STOP that does something new.** The bar calls only what a person's
  STOP already called, so arbitration, the person-Stop latch and the
  safety path are unchanged.
- **Changing the driver ranks so that a Start right after driving is not
  refused** (3.132 finding F2). A person's claim on the robot outlives
  their last press by the watchdog's period, so a Start pressed straight
  after driving into place ended at once, in the person's own name. The
  page now waits for the claim to clear and says so on the button. The
  ranks stay the safety domain's.

**Trade-off.** The UI suite was written against the engineer's wording,
so its tests open in Engineer mode unless they ask for the operator view.
Engineer mode's words fail the plain-language check on purpose.

### A mission's ending is an outcome, never an error; a survey is a job, not a policy

**Decision** (`3.70-survey-and-mission-ends.md`, the user 2026-10-11; S5
and E6). The brain decides how a mission ends and the page shows each
ending in its own words and style: Found in the success style, Exhausted
and Out of budget in the warning style, Cancelled uncoloured. An arrival
whose identity the cloud could not check is never shown as Found. No
ending is drawn as an error toast or a lost link.

A survey is offered beside Find as the other job, not as one more policy:
it is the brain's own frontier search with no target. Choosing it hides
the target, policy and drill controls, and states the brain's cap on
room-name calls before Start, because on the car each of those is a paid
call. While it runs the page names it a survey and lists the rooms named
against that cap. A survey started from another phone sets the picker.

"Where it looked" gives the rooms entered and the floor mapped as an
area.

**Rejected.** Showing the report's coverage as a share of the house. The
brain cannot count floor its map has not reached: part way through a live
search the estimate was 69 and 77 points above the truth (E4, recorded as
failed), and the page is the copy people believe.

**Failure mode.** When the cap is reached the row says so in the warning
style, and when nothing can name rooms it says so in the alarm style.

### The trip home is its own line; the outcome stands

**Decision** (`3.156-return-to-dock.md` D2, D6 and step E, 2026-11-12).
After a mission has decided its ending, the brain drives the robot back
to its dock. The brain decides the outcome first and the return never
changes it, so the page shows the return as a line of its own under the
mission's sentence: going back, back on the dock, could not get back,
stopped going back, or did not go back, the last three with the reason in
plain words. A mission that paused to charge says so, with the level it
waits for, and that it will carry on. Engineer mode shows the same state
with the brain's own reason, and where the dock's position came from: the
saved map's own dock, or only the place this mission started.

**Why the source is shown.** A dock taken from the mission's start is the
best one known, not a verified one (D1), and a return to it must not read
as a return to the charger.

**Rejected.** Folding the return into the outcome ("Found, and docked").
A find that succeeded and then could not get home would read as a failed
find, or a failed return would hide behind a green Found.

**Failure modes.** A return that was skipped says why (no route planner
on this robot, no known dock); it is never silent. A reason the page does
not know reads "something went wrong", not a raw name. When the brain is
unreachable the line is hidden, because the last status is no longer
news. A resumed mission shows no return, since the brain clears it.

### Nothing that appears on Drive moves the pad or a STOP

**Decision** (`3.458-moving-pad.md` step B, 2027-01-01). A banner above the
pad pushed it down while a person was tapping, and the next tap at STOP's old
place could be Move forward. On Drive the banners lie over the camera view and
inside it, so they cover no control and move none; what must stay in the page
above the pad is taken from the view's height. The price is part of the
picture while a banner is up (nearly all of it on a small phone that lost
contact under two alerts), a battery banner cut to its title there, and no
banner on the screen once the view is scrolled away. With the phone on its side
the pad and its STOP are pinned and stay, so there the alerts stand at the top
beside them and stay too. The Look buttons are in the page there, not pinned, so
an alert still moves them. One exception is open (3.458.C): on an upright screen
of 420 px or less the environment banner, which comes once, moves the pad.

### The battery level is the robot server's, and its last word stays on screen

**Decision** (`3.137-battery-ladder.md` step B, 2026-11-02). The robot
server reads the pack and owns the three levels; the brain is told and
obeys, and the page only shows. A banner at the top of every tab, with no
tap, says: battery low, and a new search cannot start; battery reserve,
with the countdown to the robot's own power-off, and that a person can
still drive slowly to the charger; powered off, unplug the battery. On
Drive only the first words of each are shown (the next decision). The
volts and the levels' thresholds are Engineer mode's. A Start refused at
Low is worded as a low battery, not as the brain's refusal code.

**Why "unplug the battery".** A software power-off leaves the motor board
draining unprotected cells (`HARDWARE-BOM.md` section 6), so the robot's
last instruction is the one thing only a person can do.

**Why it outlives the robot's answers.** Power-off is the moment the
robot stops answering, so the banner cannot depend on an answer. The
powered-off message stays through silence and a reload, and clears only
when the same robot answers again with a settled reading at another
level. A reserve countdown that runs out while the robot is quiet becomes
powered-off, because the robot powers off at its end regardless.

**Rejected:**

- **Judging the level in the page from the volts.** A second copy of the
  ladder would drift, and the ladder reads twice, at rest, exactly so
  that a sag under motor load is not taken for a flat pack.
- **A banner that follows the latest answer only.** The first build hid
  the level on one missed read and hid the powered-off message when the
  robot went quiet (found in review, fixed red first).
- **A readout in Settings or on one tab.** A person recording a walk or
  driving would not see it.

**Shutting down by hand** (`3.170-twin-shutdown-button.md`, the user
2026-11-08). The Rover's power button is a hard cut, so Settings has a
Shut down button that needs only the robot server. It asks first and
names any search it would end. The same banner then says how far the
shutdown got. The phone cannot see the power, and a dropped connection
looks the same as a finished shutdown, so even the best case tells the
person to wait for the light on the robot's computer. A shutdown asked by
a person is kept apart from the battery levels, so it is never read as a
flat pack.

**Rejected.** Saying "safe" on silence alone. Silence before the
power-off began proves nothing, and the page says it cannot tell.

### What the robot keeps about a home is edited from the page and kept on the robot

**Decision** (the user, 2026-11-06, from what a robot vacuum's app
offers; `3.160-rooms-named-on-twin.md`, `3.161-no-go-zones-on-twin.md`,
`3.162-what-i-saw.md`, `3.163-scheduled-missions.md`). The page is where
a person names rooms, draws no-go zones, sets schedules, and looks at
what a mission saw. The brain keeps all of it on the robot's own disk,
with the saved map where it belongs to one. The page holds none of it and
uploads none of it: the page gets a home's floor plan, routine and pictures
over the brain's authenticated routes, on the person's own phone. The one
other copy of what is under `recordings/` is the robot's backup, in the
user's own private bucket (3.380).

- **Room names and zones need a saved map.** Without one the page says
  "Survey first" and offers no tools.

  **Rejected.** Keeping them for one session: a name or a zone that
  silently disappears is worse than none.
- **A no-go zone is not a safety stop**, and the page says what it is.
  Autonomy never plans into one, and a goal tapped in or too close to one
  is refused with words that say so. The D-pad is not refused. A zone the
  robot is inside, or one over its dock, is drawn dashed and called
  paused or ignored, because the robot must be able to leave.
- **Stairs are the exception, and look it** (3.243). A stairs zone is a
  hard stop in the robot server, the D-pad included. It is drawn in its own
  colour, hatched, never dashed or paused. When the robot server
  cannot hold it as drawn (no pose yet, another map, a pose gone stale), a
  plain line under the map says so with the panel closed: a stairs zone is
  never off without the page saying it.

  **Rejected.** Drawing every stored zone as in force.
- **What it saw.** After a mission, Home shows the picture the robot
  judged to be the target and says whether its identity was confirmed;
  people trust what they can check (3.162). A person can delete a
  mission's pictures, in two taps.

  **Failure mode.** On real frames only the target is named, so on the
  car the list is the target's sightings until a namer for camera frames
  exists.
- **Schedules.** The page sets them and the brain runs them. Home says
  the next run, that schedules are off, or why the last run was skipped,
  in plain words. A schedule never lifts a person's Stop, and on a real
  robot schedules stay off until the unattended checks pass, on the
  user's word; the panel says so.
- **While an editor is open, a tap on the map is about rooms or zones
  only**, never a goal.

**Trade-off.** Edits from two phones are not merged. A room edit made
against an older list is refused and the rooms reloaded; the schedule
list is last write wins.

### Configuration lives on the device, and shares by QR, never through a third party

**Decision.** Endpoints, secrets and preferences persist in the browser's
storage. Every access is guarded, because private browsing can throw.
"Show setup code" draws a QR code of a magic link carrying the secrets.
The code is generated in-page, shown only on a tap, and hidden again
on a short timer or when the person leaves the tab.

**Rejected.** A QR web service or library CDN. Handing the secrets to a
third-party image API would leak them.

### One address and one code connect everything the person drives

**Decision** (the user, 2026-12-21, 3.398). The person gives the robot's
address and code once. The page derives the brain's from them, and keeps a
brain address or code the person gave separately. A code goes only to the
host it was entered for: the brain on the robot's own host may have the
robot's, the vision service never does, and an address that moves to another
host loses the code saved for the old one. Codes are masked on screen.

**Why.** The brain runs beside the robot and shares its secret in every
setup in use, so asking twice was the page making the person do its work.

**Trade-off.** A robot reached at a new hostname needs its code typed again.

### Tunnel workarounds are scoped to the tunnel

**Decision.** The header that skips the free tunnel's HTML interstitial
is sent only to that provider's hostnames.

**Rejected.** Sending it everywhere. It is a custom header, so it would
force a CORS preflight on the frequent health poll of every LAN
setup.

## Contracts

| Neighbour | Direction | Protocol | Ownership |
|---|---|---|---|
| Robot server | page calls server | HTTP/JSON, robot secret header, driver header on direct commands and on a goal tapped on the map | Server owns pose, map, frame, depth, odometry, safety, arbitration, the watchdog, the battery levels and the shutdown. The page renders them. |
| Brain service | page calls brain | HTTP/JSON, the brain's own secret | Brain owns the mission and its status, the return to the dock included. The page starts and stops it and polls the status. The brain owns recording when the page records, and it owns what the robot keeps about a home: room names, no-go zones, schedules and each mission's pictures. The page edits them through the brain and stores none. |
| Cloud vision service | page calls service | HTTP/JSON, vision secret, same origin when deployed | Service owns model ids, wordings and answer vocabularies. The pickers fill from it. |
| Static hosting and CDN | page is served from it | HTTPS | Operations owns the deploy. The asset manifest owns the file list. |
| Tunnel | page calls through it | HTTPS, one domain split by path | Operations owns it. The page only adds the interstitial header for tunnel hosts. |
| Recordings | the page writes frames and a finish marker through the brain URL, except when the brain's own stream recorder is the writer (Drive via brain) | HTTP/JSON | One writer per walk at a time, the page or the brain. Recordings owns storage and the walk name's rules. |

## Failure modes and resilience targets

| Failure | Behaviour | Target |
|---|---|---|
| The brain stops answering | Marks it lost, disables Start with the reason, retries on its own | A restarted brain reconnects without a person pressing Connect |
| The brain answers with an error | Stays connected and shows the error | "Answered badly" is never shown as "gone" |
| The brain refuses the code | Its line says so and it never reads as connected; the robot stays usable | A wrong code is never shown as a working connection (the brain's `/health` is open) |
| A secret is rejected by a different deployment | The error names the host it went to | A 401 is never misread as a wrong secret when the endpoint is wrong |
| The vision service is healthy but cross-origin | The connection check names the origin as the fault | "Load failed" always has a diagnosis. Not met precisely: the check flags EVERY cross-origin vision URL as publishing no cross-origin headers, including a local service and the tunnel's vision route, which do publish them and work. The diagnosis is right only for the deployed service. |
| The tab is backgrounded mid-mission | The mission continues in the brain, and the page catches up on return | Closing the page never stops or orphans a mission |
| A stale call returns after Stop or a newer answer | Dropped before it can touch the overlay or the recorder | No previous session's answer is ever drawn |
| A forgotten Guide session | Pauses at the per-session call cap | Unattended spend is bounded |
| A server older than a readout's route | "Not reported by this server" | Absence never reads as zero or clear |
| A frame with no pixels | Draws nothing and says so | The page never shows a picture it invented |
| Recording with no brain connected | A toast says recording is off | A walk is never silently unrecorded |
| The robot powers off, or stops answering at Reserve | The banner keeps the last level; a countdown that ends in silence becomes powered-off; it clears only on a settled reading from the same robot | The robot's last word is never lost to the silence it causes. Not met across addresses: it is remembered for one robot address, so the same robot reached another way misses it |
| A low-battery reading nobody confirms | Dropped after a few missed reads | A stale Low never blocks a person indefinitely |
| The robot goes quiet during a shutdown a person asked for | Before the power-off began: "can't tell". After: wait, then safe once the light is out | The page never says "safe" on silence alone |
| The return to the dock fails or is skipped | Its own line says so with the reason; the mission's outcome is unchanged | A failed trip home never recolours a successful find |
| The robot's local vision model is down during a mission | One plain line under the mission's sentence says it is restarting and that cloud checks cost a little; Engineer mode shows the state by name, and only while the mission runs (`3.152-local-vlm-down.md` criterion 8) | A paid fallback is never silent, and an ended mission's stale state is never shown |
| An insecure origin for the camera | The start error explains the secure-context rule | |
| A stale script after a deploy | No-cache plus a CDN invalidation | A redeploy never runs an old script against new HTML |

### The D-pad drives while held, through the standing command

**Decision.** A held D-pad button drives and a release stops, as the
vendor's own page does (the user, 2026-11-26; 3.219). The hold re-posts
the existing `/wheels` command as the D-pad driver, so the same
arbitration, safety vet and watchdog apply; no new movement route. A short
press stays one step (a tap), and so does any press on a backend with no
wheel geometry or under `drive: ros`.

**Rejected.** A new hold route, or a client-side timer of verbs: either
would be a second path round the server's veto.

### The Drive tab is one screen, with one control

**Decision** (the user, 2026-12-21; 3.398.B). An operator has the joystick
and no choice to make. The D-pad's buttons take its place by themselves only
where the joystick cannot drive (`drive: ros`, a body with no wheel geometry,
a robot that does not answer for its wheels), with the reason. The camera view, the map around the robot, the control and
STOP share one phone screen. Engineer mode keeps the choice. This replaces
3.335.C's default, which was the buttons.

**Why.** Two controls for one job asked a question nobody needed answered,
and pushed the camera view off the screen: a person drove without seeing.

**Trade-off.** A tap that moves the robot one exact step is Engineer mode's.

**Failure mode.** The control never changes under a finger, nor because the
connection dropped, so a hand on the phone always finds what it last saw. Short
of height, STOP and the control come first: the header goes, then the picture.
Nothing sits where the STOP bar comes up.
The control can change by itself, so STOP is one button beside either, at one
place: a tap meant for STOP never lands on a control that took its place (3.458.C).

### The camera's look and tilt hold the same way, and the page never says where it points

**Decision** (the user, 2026-11-26; `3.220-pan-tilt.md`). Holding a look
button keeps panning the camera and holding a tilt button keeps tilting
it, until release or the camera's limit; a tap is one small step. Every
way a press can end (release, a slide off the button, the page hidden,
the connection lost) ends the hold, as for the D-pad. The page shows the
camera's turn only from what the robot measured and reports, and hides
it when the robot reports none. It never re-centres the camera on its own.

**Why measured, not commanded.** The camera's angle decides what a vision
answer means. A badge drawn from the last command would say the camera
points somewhere the board never reached.

**Rejected.** A badge of the commanded angle.

**Failure mode.** A robot that reports no angle shows no badge, never a
guessed one.

### A tipped robot is stopped by the server, and the page shows it until a person clears it

**Decision** (`3.247-tilt-guard.md` D4, the user 2026-11-29). The robot
server stops the robot when its body tilts as it would at an edge, backs
away, and then holds. The page's part is to be never silent about it: a
banner says the guard has stopped the robot, with one control that
clears it, sent with a person's rank. A tilt sensor that has gone quiet
is shown too. A robot with no tilt sensor is said to be unguarded in
Engineer mode only.

**Why the person clears it.** Neither the lidar nor the brain can see the
edge, so once the robot has backed off and is level nothing but a person
knows whether it is safe to go on. Clearing by itself would let a search
drive at the same edge again.

**Rejected.** Clearing on its own once level (above), and showing the guard
only in Engineer mode, where an operator would see a robot that will not
move and no reason.

### A find can be asked in plain words, and the page shows what was understood before it starts

**Decision** (`3.176-plain-language-request.md`, the user 2026-11-12).
The Find box takes a sentence. The brain reads it into a target and an
optional room hint, and the page shows that reading before Start; Start
sends exactly what was shown. "Search everywhere" drops the hint. A hint
only orders where the search looks and never ends a search early. An
older brain that cannot read a sentence gets the words as typed, as
before.

**Why before Start.** A mistaken reading costs a drive, and only the
person can see that it is wrong. The page does not read the sentence
itself, because the reading is the brain's rule and has one owner.

A sentence from which no single target can be taken leaves Start off.

**Last seen** (`3.175-memory-when-things-move.md`). A person can ask where
the robot last saw a named thing without sending it anywhere. The answer
comes from what the brain already keeps, with a picture, and "Go check"
starts an ordinary find. The page asks only on a tap, says so for a brain
that lacks the route, and never shows an older question's reply
over a newer one.

**Room prior** (`3.190-prior-at-start.md`). When a find has a guess at
which kinds of room to look in first, the mission card says so and where
the guess came from. The line exists only when the brain has the prior
switched on, which it is not by default, and the guess costs a paid call
only then. The page shows what the brain reports and invents nothing.

### The page says when a server has stopped answering

**Decision** (`3.232-twin-liveness.md`, the user 2026-11-27). A robot that
was connected and stops answering reads "Not answering", and "Connected"
again when it answers. Any reply from the robot server counts as an
answer, an error status included; a gateway's error page, a tunnel's
error page or silence does not. One miss is not shown, because a dropped
request is not a dead robot. The check is the battery's poll, not a
second poll.

**Why.** "Connected" was set once and never re-checked, so a powered-off
robot still read as connected, and a person after a shutdown could not
tell whether it had finished. The shutdown card says what to do next
(press the power button, wait for the light) and turns to "stopped
answering" on the same rule.

An error status is not read as gone: a robot that answers
badly is not off ("Answered badly" is never shown as "gone", above).

**Failure mode.** A robot too slow to answer in time, repeatedly,
reads "Not answering" and corrects itself on its next answer.

## Open questions

- **The environment banner fires on the deployed twin only if the stack
  is labelled.** It asks the origin that served the page. Under the CDN
  that origin is the vision service, which reports an environment label
  since 3.64 (`3.64-older-review-bugs.md` B1), empty unless the stack sets
  one; 3.64's deploy left it unset. Whether the live stack has one is
  unchecked, and operations decides.
- **The health line re-implements the verdict rule** rather than reading
  a verdict, because the servers publish fields and not a verdict. It
  drifted from the command (`control/health.py`) once and was brought
  back in step (`3.215-review-faults.md` B); tests now put the same
  health answers through both and fail on any disagreement. Whether the
  servers should publish the verdict itself is open.
- **The dock is not drawn on the map.** `3.156-return-to-dock.md` D6
  names the dock "painted on the twin's map"; the page draws no dock
  mark, only the return's words. Whether the map should show it is the
  dock section's to decide.
- **The battery banner at Low is covered by the Record tab's full-screen
  camera.** Reserve and powered-off float above it. Whether Low should
  too is undecided (3.137.B's review recorded it).
- **The S1 "Check robot contract" button** is still owed
  (`PLAN-sim-hardening.md`, S1).
- **Press-and-hold under `drive: ros`.** A hold drives since 3.219 (see the
  decision above); under `drive: ros` a press is still one step, until
  the twist path takes the standing command.
