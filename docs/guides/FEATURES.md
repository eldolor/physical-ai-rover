# Features -- what's in the app and how it works

A feature-by-feature reference for `web-twin/index.html`, the mobile-first
web app that is this project's one real UI. Written against the repo as
of `01054a0`, which lands the teleop work described in
`PLAN-teleop-robot.md`. Where `README.md` explains *why* something was
built and `CLAUDE.md` tracks *status*, this file explains *how each
button actually works* -- which process it talks to, which route, and
what comes back.

> **Sections 2 and 3 rewritten 2026-09-25** for the ROS alignment
> (`PLAN-ros-alignment.md`): the Camera tab is gone, and the Sim tab lost its
> hardcoded map, its cell-shaped readouts, the JS local brain and the JS
> Vision Autopilot, and gained R0-R2's turn step, sized turns, spin and
> blocked readouts, and a self-reconnecting brain link. The rest of the
> document predates that and is unchanged.
>
> **Updated 2026-09-28** against the working tree on `dev`: section 0 (the
> process table, who serves the page, the local brain removed), 1's shared
> mechanics and 1.2.a (capture size, models), 1.2.b (storage), 3 (tap-to-goal
> and the routes behind each readout), 4 (robot URL, brain secret), 5 (the
> safety table) and 6 (the current AWS topology; the ECS layout is now
> history). Section 1's other detail is still as of `01054a0`.

The app has four tabs (3.132 Stage 3): **Home** (Find or Survey, the
mission card, results), **Drive** (camera, depth, map, joystick), **Record**
(Guide me, Robot view and recorded walks; it was the Guide tab) and
**Settings** (it was the header's gear). Home and Drive are the old Sim
tab's two halves; section 3 still describes them together. This doc covers
them all, then the AWS deployment they run against, in the most detail for
Record's two modes since that's where a phone actually exercises the
brain/control loop against real pixels.

**On every tab (3.132 Stage 3):**
- **The STOP bar** sits above the tab bar while anything moves: a mission,
  Drive via brain, or anyone holding the robot by the robot server's
  `/health` (`authority_holder`). It also shows while the line under a Start
  says to tap STOP, because a search may be running (3.399.T). One tap sends the robot's `/stop`, as the
  D-pad's STOP does (a person's Stop, 3.84's latch), then
  `POST /mission/stop` if a mission runs. It tries the robot also when the page
  shows it as not connected; with no robot address, only the mission's stop goes. Home's Stop also
  reaches the robot this way, and so do Record's Stop and Close on a walk that the
  autopilot drives, as "Drive via brain" below says (3.399.R). After any of these that reaches the robot, scheduled
  runs stay held until the next Start that gets a command accepted by the robot, also over a
  restart of either server. `/health` is read while the robot is connected and the
  page is visible: every 500 ms in Engineer mode on Home and Drive, every 2 s otherwise.
- **The header is one line** (3.399.E, at most 64 px at 430 and 390 px):
  the name, the robot's mode once its `/health` names it (Simulator, Phone
  camera or Rover; Engineer mode: `sim mode`, `teleop mode`, `hardware
  mode`), and one robot status, the same on every tab: Connected,
  Connecting, Not answering, Shut down, Powering off or Not connected. A
  tap on Not connected opens Settings. Theme is on Settings; whether the
  vision service answered is said on Record.
- **The edge test's line** sits under the header on every tab: in standard
  mode only while a test is on or paused, with a toast when one ends;
  Engineer mode also shows it off (3.399 decision 4, after 3.390).
- **A saved tab from before** opens where it moved: `guide` on Record,
  `sim` and `autonomous` on Home. A first visit opens Home.
- **The first run (Stage 3B; one step since 3.398).** A device with no robot
  saved and no setup link opens Home on one card in place of its panels: the
  robot's address, its access code, Connect. One tap connects the robot and
  its autopilot (section 4, "Connection"), and the card closes by itself,
  with no refresh. An autopilot that does not answer within 5 s, or refuses
  the code, is said in one line and does not keep the person out. A robot
  that refuses the code keeps the card and says so; one that refuses the
  load's own connect with a 401 keeps its address in the card and asks for
  the code. A page served by a robot with no code connects by itself and
  shows no card. The card fills the Settings tab's own fields, so Settings
  shows and changes what it saved; a robot that never connects saves neither
  its address nor its code, and the card shows again next time.

---

## 0. The moving parts, once, so the rest of this doc doesn't repeat itself

**Three different surfaces in this app answer "does this work" for three
different layers of the system, not one "does the robot work" question
asked three times.** It's tempting to read the digital twin as existing
purely to emulate the robot, which makes Sim, Guide me, and Robot view
look redundant with each other -- they aren't, and none of them is
actually emulating the robot in the literal sense (that's still blocked
on buying hardware, Phase 11):

- **Sim tab** proves the *control logic* -- mission memory, the safety
  veto, the failure budgets, `MissionRunner`'s failsafes -- against a
  free, deterministic grid world, because this project is
  simulation-first by design: nothing here gets validated against real
  hardware first. It's also the only place `control/drills.py`'s fault
  injection is safe to run at all -- nobody deliberately kills the vision
  link or hangs the brain loop on a real robot to prove the failsafe
  fires.
- **Guide me has nothing to do with the robot.** It's a phone-as-sensor,
  human-as-actuator feature that exists because the sim structurally
  can't answer one question: can the vision *model* read a real room?
  `MockRobot`'s camera renders a flat-shaded raycaster, not real pixels
  (`PLAN-sim-hardening.md`'s point that every "the simulation works"
  result so far is a statement about synthetic geometry, not rooms).
  Guide me answers that with real photographs, and is a genuinely useful
  standalone feature in its own right -- point your phone, find your
  keys.
- **Robot view** is the same real-pixel test as Guide me, but asks "what
  would the robot do" instead of "where should the person go" -- the
  cheapest go/no-go gate for the navigation *policy* before spending
  money on hardware.

So: Sim validates the software that will eventually run the robot; Guide
me and Robot view validate the vision model that software depends on, on
real pixels the sim can never produce. All three matter, and they're
testing different things, not the same thing three ways.

Four backend processes this UI can talk to, all HTTP, all optionally
behind `x-app-secret`:

| Process | Port (local) | What it is | Code |
|---|---|---|---|
| **robot server** | `:8000` | Safety layer + watchdog + one `RobotInterface` backend (sim / teleop / eventually hardware) | `robot/server.py` |
| **brain server** | `:8001` | The autonomy loop (`MissionRunner`) as a service -- start/stop/observe a mission over HTTP | `control/brain_server.py` |
| **vision-analyze service** | (cloud only) | Calls Amazon Bedrock for every vision question -- scene description, navigation, AR guidance | `service/vision_analyze/app.py`, run in AWS Lambda by `service/lambda/vision_handler.py` |
| **walks service** | (cloud only) | Lists/views/scores/deletes recorded walks in the S3 bucket; serves the `/admin` console's API | `control/admin_server.py` + `control/walk_store.py`, run in Lambda by `service/lambda/walks_handler.py`; not reachable from the twin UI |

The twin (`web-twin/index.html` + `app.js` and its ES modules in
`web-twin/js/`) is a browser client of the
first three. It never talks to a simulator or a robot backend directly --
everything it does goes over HTTP to `robot/server.py` and/or
`control/brain_server.py`, the same way a Pi's own client eventually will.
Locally `robot/server.py` also *serves* the page (`GET /`), so "load the
app" and "have a robot connection" can be the same request; deployed, the
page comes from CloudFront's static bucket and the robot is a separate
URL (section 6).

**One brain:** `control/brain_server.py` running the Python mission loop
(`brain/agent.py` policies, `brain/vision_agent.py` for the vision policy,
`brain/tiered.py` for the tiered one). It is the Sim tab's Remote brain
panel and Robot view's "Drive via brain" switch. *(Until 2026-09-25 there
was a second, JS "Local brain" in the page; it was deleted with the ROS
alignment.)*

---

## 1. Record tab (the Guide tab until 3.132 Stage 3)

Two modes, picked with the **Guide me / Robot view** toggle
(`btn-mode-guide` / `btn-mode-robot`, `state.guidanceMode`). Robot view,
the recording mode, is the default on a device with no saved choice
(3.132 Stage 3); Guide me is the tab's secondary entry. Both modes
share almost everything -- the full-screen camera takeover, the ~500ms
capture-and-call loop, the found-streak-to-pause logic, the call-budget
meter, the countdown ring, the corner brackets and capture scanline --
because both are really "point the phone at a room and repeat one vision
call on a timer" with a different prompt, a different response schema,
and a different renderer. `PLAN-ar-guidance.md` is the from-scratch spec
and redesign history for this tab; this section is what it does today.

**Shared mechanics, both modes:**

- Requires a secure context (`https://` or `localhost`) -- `getUserMedia`
  is blocked otherwise. The first-run start error explains this rather
  than failing silently.
- `<video autoplay playsinline muted>` sourced from
  `getUserMedia({video:{facingMode:"environment"}})`, full-screen
  (`#guide-fullscreen`, CSS `position:fixed`, not the real Fullscreen
  API -- iOS Safari's `requestFullscreen()` support for arbitrary
  elements is unreliable).
- Every capture downscales to a 1280px long edge before upload
  (`CAPTURE_MAX_DIM` in `app.js`; it was 960, which never engaged on a
  640px camera stream -- the comment above the constant has why 1280).
  The walk recorder saves the same bytes the cloud was sent, so a replay
  asks the model exactly what the live call did.
- Loop cadence: `GUIDANCE_THROTTLE_MS` / `ROBOT_THROTTLE_MS` = **500ms**.
  `/guidance` and `/navigate` both run on Claude Opus 5.5 since 3.382
  (`/navigate` with a model picker); a call takes about 1.7-2.1 s (3.382,
  the Converse call alone), so the overlapping calls below are what keep
  the cadence near 500ms. On a
  consecutive error the delay backs off exponentially, capped at 30s, and
  resets to the base rate the moment a call succeeds. The backoff
  *replaces* the tick already scheduled at the base rate rather than
  adding a second one -- otherwise a failing endpoint keeps being hit
  every 500ms while the backoff sits unused.
- **Calls overlap** -- up to `GUIDANCE_MAX_IN_FLIGHT` = **2** at once.
  The throttle above is the gap between *dispatches*; the round trip used
  to be added on top, so the real cadence was throttle + latency (~3s once
  `/navigate` moved to Opus 4.5, not the 500ms the constant suggests). The
  next tick is scheduled at dispatch instead of when the call returns,
  which is the whole mechanism -- it decouples the two, so a decision
  arrives every ~500ms, each still describing a frame from one round trip
  ago. **This raises throughput, not freshness**: no answer is newer than
  it was before, there are simply more of them, which is what a person
  walking can actually use (they integrate across several). A robot
  executing each one would be worse off, which is why "Drive via brain"
  pins itself to 1 -- see section 1.2.c. Two rather than more is measured,
  not guessed: `control/walk_replay.py` records that at 8 concurrent
  workers "Bedrock throttled 10 of 22 frames", and Bedrock quota is
  account-and-region scoped, so this contends with everything else running
  in the account -- including production.
- **An answer that has been overtaken is discarded, not drawn.** Latency
  varies per call, so with two in flight seq 7 can land after seq 9. Every
  dispatch takes a sequence number and only renders if it is newer than
  the last one drawn (`guidanceLastRenderedSeq`); a stale answer is still
  *saved* when the walk is being recorded (section 1.2.b), because the
  frame and the reply it got belong together regardless of arrival order.
- **A call cannot outlive the session that made it.** The sequence number
  above only orders calls *within* a run, and both it and `guidanceRunning`
  reset on Stop -- so a call still in flight when you stopped used to clear
  both checks in the *next* session, flash its answer over the new camera
  view, and then set `guidanceLastRenderedSeq` to its own higher number,
  silently suppressing the new run's first several real decisions. Every
  dispatch now also carries the run it belongs to (`guidanceEpoch`, bumped
  on Stop) and is dropped on return if that run is over -- before it can
  touch the overlay, the error streak, or the frame recorder.
- **The call budget is reserved at dispatch, not counted on success.** A
  call that has been sent has been paid for whether or not its answer is
  fresh enough to render, and counting on completion would let the loop
  dispatch past the cap while calls were still outstanding.
- A capture is skipped (no call made) if the phone's orientation sensor
  reports it's been essentially still since the last tick
  (`GUIDANCE_STILL_SKIP_DEG_PER_SEC`), up to `GUIDANCE_MAX_CONSECUTIVE_SKIPS`
  in a row -- saves a paid call when nothing in frame could have changed.
- A hard call cap per session (`GUIDANCE_MAX_CALLS` / `ROBOT_MAX_CALLS` =
  **120**) auto-pauses with a "Resume searching" button, so a
  forgotten-running tab can't burn money unbounded. At the 500ms dispatch
  rate that is about a minute -- and since calls began overlapping it
  really is about a minute, where the old serial loop took several. The
  number of paid calls is unchanged; the budget is just spent faster.
- Backgrounding the browser tab (`visibilitychange`) pauses the timer;
  foregrounding resumes it. The camera stream itself is only released on
  Stop or navigating away (`track.stop()` on every track).
- A wake lock (`requestGuidanceWakeLock`) keeps the screen on while
  active, released on Stop.
- Rotating the phone re-syncs overlay positions immediately rather than
  waiting for the next tick (`resize`/`orientationchange` listeners).

### 1.1 Guide me -- steer a person to an object

**Question answered:** "where is `{target_object}`, relative to where
I'm standing, and how do I get closer?" The *person* is the actuator;
nothing in the app moves anything.

**Backend:** `POST /guidance` on the vision-analyze service
(`service/vision_analyze/app.py:231` -> `describe_image_bytes_guidance()`
in `vision_core.py`, model `amazon.nova-lite-v1:0` by default). Never
touches `robot/server.py` at all -- this mode has no robot connection
requirement and works with only the "Cloud endpoint settings" filled in.

**Request:** `{image_base64, media_type, target_object}` -- the same
shape `/navigate` and `/analyze` take (`_decode_image()` is shared
server-side), which is what lets "Robot view" be a mode toggle here
rather than a second implementation.

**Response schema** (`GUIDANCE_PROMPT_TEMPLATE`):
```json
{
  "target_visible": true | false,
  "position": "far_left" | "left" | "center" | "right" | "far_right" | "not_visible",
  "proximity": "near" | "medium" | "far" | "unknown",
  "guidance": "short human-readable instruction",
  "bounding_box": {x_min, y_min, x_max, y_max} | null
}
```
`bounding_box` is normalized 0.0-1.0 against the *full captured frame*,
requested only when the model is confident (`_validate_bounding_box()`
rejects malformed ones server-side, falling back to `null`).

**What's on screen:**
- **Not found / searching:** a directional chevron pans the reticle
  toward `position`'s zone; a screen-edge glow brightens on the side to
  turn toward (intensity scaled by how far off-center); chevron pulse
  speed scales with `proximity`. While `target_visible` is `false`
  entirely, a fixed **search-sweep** convention takes over instead (right
  for ~5 ticks, then down for ~5 ticks, repeating) -- the model has zero
  positional information in this state, so this is a UI convention to
  encourage full-room coverage, not a model-informed suggestion.
- **Found:** a bounding-box outline (DOM/SVG, not canvas, so it glides
  via CSS `transition` rather than snapping), smoothed 55%-toward-the-new-
  estimate each tick (`smoothGuidanceBox()`) to damp per-tick LLM
  localization jitter, mapped from normalized coordinates to on-screen
  pixels accounting for `object-fit:cover`'s crop (`mapNormalizedBoxToScreen()`).
  If the model doesn't return a confident box on a "found" tick, a
  generic centered pulse shows instead of a guessed rectangle.
- **Found gate** (`isGuidanceFound()`): `proximity === "near"` (any
  position), OR `proximity === "medium" && position === "center"` (added
  after real-device testing showed a dead-centered object sometimes
  scored "medium" and never advanced).
- Bottom caption pill: small icon + the model's own `guidance` text --
  de-emphasized on purpose; the visual cues (chevron/glow/pulse/outline)
  are the primary channel, confirmed with the user during the redesign.
- **Feedback:** directional Web Audio tones (panned left/right,
  works on iOS Safari, muteable) and `navigator.vibrate()` patterns
  (Android Chrome only -- Apple has never implemented the Vibration API
  in Safari; this is a platform limit, not a bug, and audio is the real
  cross-platform channel).
- **Auto-pause:** once found holds for `GUIDANCE_FOUND_STREAK_TO_PAUSE`
  (1) consecutive tick, polling stops entirely -- no reason to keep
  paying for calls once the answer stopped changing. "Resume searching"
  restarts the loop without restarting the session.
- First tap of Start (per page load) shows a dismissible onboarding card
  explaining chevron/glow/pulse/outline *before* the camera permission
  prompt fires.

**Cost:** a real Bedrock vision call every ~2.2s effective cycle (500ms
throttle + Opus 5.5's ~1.7s median, 2.8s at most, on 20 frames in 3.382;
it was ~1.7s on Nova Lite). The lost-target grace, 3 ticks, is about 7s
now (about 5s on Nova Lite). Never auto-starts.

**Never touches** `RobotInterface`, `robot/server.py`, or `control/`.
Same phone-as-sensor / human-as-actuator design as the rest of the twin's
non-robot features -- see `PLAN-ar-guidance.md` section 1.

### 1.2 Robot view -- what would the robot do, from here

**Question answered:** "if this frame came from the robot's camera right
now, what move would it make?" **Nothing executes.** This is a
read-only preview -- proof the vision *policy* works on real room pixels
rather than the grid-world sim's flat-shaded raycaster render, which
`PLAN-sim-hardening.md` 3.5 flags as the thing the sim can't tell you.

Robot view actually has **three distinct behaviors**, stacked as switches
next to the target-object field, only visible in this mode:

```
Guide tab -> Robot view
  |
  +-- (default) one-off /navigate preview -- nothing persists
  +-- "Record this walk"  -- saves each frame+reply to the brain, for replay
  +-- "Drive via brain"   -- runs a REAL MissionRunner mission, live
```
The last two are gated on `state.brainConnected` (Settings' brain
connection must be live) and are **mutually exclusive** -- checking one
unchecks the other, enforced both directions in the checkbox handlers.

#### 1.2.a Default: one-off `/navigate` preview

**Backend:** `POST /navigate` on the vision-analyze service
(`describe_image_bytes_navigate()`, Claude Opus 5.5 by default since
3.382, and any
model on the service's allow-list via the model picker). Exactly
the same request/response plumbing as Guide me (`callGuidanceEndpoint()`
picks the route: `state.guidanceMode === "robot" ? "/navigate" : "/guidance"`),
different prompt and schema.

**Response schema** (`NAVIGATE_PROMPT_TEMPLATE`):
```json
{
  "target_visible": true | false,
  "target_direction": "left" | "center" | "right" | "not_visible",
  "target_reached": true | false,
  "obstacle_ahead": true | false,
  "room_guess": "short room-type label, or \"unclear\"",
  "action": "FORWARD" | "LEFT" | "RIGHT" | "REVERSE" | "STOP",
  "distance_estimate": "within_one_step" | "a_few_steps" | "far" | "unknown",
  "path_ahead": "open_floor" | "blocked" | "unclear",
  "reasoning": "one short sentence"
}
```
`room_guess` is what feeds room-level step memory -- the client sends
`searched_rooms` and the server answers with a room label, which
`brain/agent.py:MissionAgent.step()` backfills into `frame["room"]`
(`AGENT-HARNESS.md` section 10).

**`distance_estimate` is only asked for under the `default-with-distance`
prompt variant, and is `"unknown"` everywhere else** -- including on a
parse failure, since a caller may veto a move on it and an unrecognised
value has to fail towards "do not act on this". It is an *ordinal*
judgement (how many robot moves of clearance), not a distance: a single
monocular frame cannot give metric depth, so asking for centimetres would
invite a confident guess with no error bar. **It is not calibrated and
should not drive anything** -- measured over 80 frames from five recorded
walks it reports `within_one_step` on 60% and `far` on 5%, which is not
what walking across a house looks like. See `CLAUDE.md`'s Stage 0 notes
for the full measurement and section 5 for the veto that stays off
because of it.

**`path_ahead` is the fourth attempt at the same question, asked about a
different region, and is only populated under the `center-third-path`
variant** (`"unclear"` everywhere else, parse failures included, on the
same fail-towards-inaction contract). The three wordings before it and
`distance_estimate` all failed the same way: "is there an obstacle ahead"
is a question about the whole frame, and indoors the honest answer is
almost always yes. This one asks what is in the bottom half of the centre
third -- the patch of ground the next step actually crosses -- and asks it
*descriptively* (`open_floor` / `blocked` / `unclear`, "what is there")
rather than *evaluatively* ("does that count as an obstacle"). Under this
variant `obstacle_ahead` is a restatement of `path_ahead == "blocked"`,
which is what lets the existing scorer measure the new question unchanged;
the parser deliberately does **not** derive one from the other, because
manufacturing that agreement would hide the disagreement worth seeing.
**Measured 2026-09-02 and it does not work** -- the collision rate is
unchanged and the two models answer it 40% alike against a 35% chance rate,
disagreeing about the threshold rather than about the picture. It stays
served so the negative result can be re-run. Note the corpus it was measured
on was found to be invalid in the same pass (targets on raised furniture,
camera at standing height) -- see `CLAUDE.md`'s Stage 0 notes, which is also
the reason this field is not wired to anything.
The frame is split into three vertical thirds (left/center/right) as the
frame of reference for both `target_direction` and the model's own
reasoning about what's in front of it. **`action` only ever means
"movement"; arrival is `target_reached`, a separate field** -- deliberate,
so a `STOP` caused by an obstacle can never be confused with a `STOP`
caused by success (the empty/fallback schema also defaults `action` to
`STOP`, which is exactly why this split matters: a parse failure must
never look like arrival).

**What's on screen:**
- A persistent three-zone HUD frame (left/center/right brackets) stays up
  for the whole session -- it's the mode's visual identity, not a
  per-tick result, so it's the one thing `hideAllGuidanceOverlays()`
  deliberately does *not* clear each tick.
- The zone matching `target_direction` highlights when `target_visible`
  is true; nothing highlights on `not_visible` or an unrecognized value
  (a lit zone must always mean the model actually reported that zone).
- A chevron shows the `action` itself (up/left/right/down), colored
  green for `FORWARD`, neutral otherwise; suppressed entirely on `STOP`
  or arrival, since a directional arrow for "no direction" would be
  actively misleading.
- **Arrival is its own badge state** (`REACHED`), never the raw `STOP`
  action -- rendered only from `target_reached`, exactly to avoid the
  "was that success or a wall?" confusion the schema was designed to
  prevent.
- A telemetry readout (`TGT`/`ACT`/`VIS`/`OBS`/`SEQ`, plus `STA: REACHED`
  on arrival) and an `OBSTACLE AHEAD` banner when `obstacle_ahead` is
  true. **The code line is Engineer mode's (3.132 Stage 3B):** in
  operator mode the readout says only what an ending or a fault needs, in
  words ("Looked in: hall, kitchen. 42 m² mapped.", an arrival not
  confirmed, no answer this time), the pan readout is hidden, and the
  action badge and the screen-reader announcement say the move in words
  ("Turn right", "Found it"). The badge and Guide me's caption are light
  ink on a near-opaque dark pill in both themes (3.399.B): at least 4.5:1
  over a black and over a white scene.
- **No audio/haptic cues in this mode** -- they encode `proximity`, a
  field `/navigate` doesn't return.
- **No auto-pause on a single arrival tick** -- Robot view pauses only
  after `ROBOT_REACHED_STREAK_TO_PAUSE` (2) consecutive `target_reached`
  ticks, both to avoid pausing on one noisy read and because (unlike
  Guide) the run is meant to be a continuous decision readout, not a
  one-shot "you found it."
- Put the phone on a wheeled rig at ~10-13cm, not held in the hand
  (1.2.b has the recipe). A chest-height view isn't the robot's
  view, and the whole point of this mode is testing the vision policy on
  the actual geometry it will see.

This sub-mode never writes anything and never touches `robot/server.py`
or `control/` -- it's the cheapest, fastest go/no-go signal for "does the
vision model navigate real rooms," which is Stage 0 of the build plan
(`docs/plans/ROADMAP.md`, "Stages before hardware day").

#### 1.2.b "Record this walk"

**How to record a Stage 0 walk** (moved from CLAUDE.md section 5, 2026-12-21):

* Put the phone on a wheeled rig at floor height, about 10-13 cm, lens
  forward and level. Push it with a broom handle; never hand-hold it.
* Lock landscape orientation.
* Put the rig height in the walk's note
  (`PUT /recording/walks/{walk}/meta`).
* `/navigate` runs Claude Opus 5.5 (since 3.382). Trust a walk's recorded `model_id`
  over any prose.

Saves every captured frame plus its `/navigate` reply to the **brain
service** (not the vision service, and not a browser download -- 60
download prompts on a phone isn't a workflow). Requires the brain
connected in Settings; `brain.allow_recording` gates it server-side too.

**Flow:**
1. Start -> `beginWalkRecording()` generates a walk name from the target
   + timestamp (`newWalkName()`).
2. Each tick's frame+reply -> `POST {brainUrl}/recording/frame`
   (`control/recording_routes.py`, mounted by the brain), fire-and-forget (`recordWalkFrame()`)
   -- a failed save must never interrupt the walk or delay the next
   `/navigate` call. A running saved/failed counter renders under the
   switch. **The frame's `seq` is allocated when the vision call is
   dispatched, not when the save resolves.** That matters because calls
   overlap: numbering from the saved/failed counters let two frames read
   the same value before either save returned, and
   `control/brain_server.py` writes `frame-{seq:04d}.jpg` with
   `write_bytes()` -- a silent overwrite, while `walk.jsonl` still gained
   a row for each. Measured against the defect, every other frame was
   lost. Dispatch order is also capture order, which is the order
   `sim/replay_robot.py` replays a walk in.
3. The frames go to a `control/walk_store.py` backend: a local
   `recordings/` directory by default (`brain.recording_backend: local`),
   or the S3 bucket from `cloudformation/recordings-s3.yaml`
   (`RECORDING_BACKEND=s3`) -- the same storage the `/admin` console's walks
   Lambda lists/views/deletes from later. *(This was an EFS volume until
   `PLAN-aws-cost-redesign.md` Stage 1 moved the walks to S3; the volume
   was destroyed with the VPC on 2026-09-05.)*
4. Stop -> the walk name and save count show in a toast, with the exact
   replay command:
   `python -m tests.demo_replay_mission recordings/<walk> "<target>"`.

**Why it exists:** a phone walk through a real house is the only real-
pixel material this project has produced. Recorded, it becomes
`sim/replay_robot.py`'s input -- an `open-loop` body made of photographs
that lets `brain/vision_agent.py`'s `VisionAgent` be run, repeatedly and
for free (no re-walking the house), against the exact same frames while
a prompt is iterated on. It captures the same `/navigate` reply this
sub-mode already produces, alongside each frame, so a recorded walk
carries "what the model said at each step" too.

**Under Drive via brain (3.90 E) the brain records instead.** The page
sends the walk's name with `/mission/start` (`record_walk`) and uploads
each frame once, to the robot server; the brain drains every frame the
robot received and files it, marked `perceived` or not, with the decision
taken on it. The count under the switch is the brain's (`status.recording`),
and frames the brain fell too far behind to read are counted, never
dropped silently. Up to 5,000 frames a walk (20 minutes at 4 fps).

**Not the same thing as "Drive via brain" below** -- recording still
does a one-off `/navigate` call per frame and just also saves it;
driving via brain replaces that call entirely with a live mission tick.
That's also why the two toggles are mutually exclusive.

#### 1.2.c "Drive via brain" -- closes the loop for real (PLAN-teleop-robot.md, Phase T3)

This is the one that actually exercises `control/brain_server.py`'s real
`MissionRunner` -- mission memory, the failure budget, the timeouts, the
whole B0-B3 stack -- from a live phone camera instead of a recorded walk
or a drill. Before this existed, nothing in the codebase read a live
camera through `MissionRunner`; a phone walk proved the vision *model*
could read a room but proved nothing about the *brain*. After it, a
phone is one working instance of "live camera" and a PiCar will be
another -- the same config-change promise `PLAN-brain-relocation.md`
already made for the robot side now holds for the brain side too.

Drive via brain's start is canceled if the robot's or the autopilot's address
changes, or on a STOP, before it is sent (3.399.P).

A start can also be answered late (3.399.Q). If you tapped STOP or Close
meanwhile, the page stops the search on the autopilot that took the start.
If that stop fails, the page says the search may still be running there. If the
page is on another autopilot by then, it says where the search started, and the
walk does not begin. With no answer in 65 s, Start comes back and the line
under it says that a search may be running and that STOP stops the robot. The
line says the same when the connection drops while the start is out (3.399.T).
If only the robot's address changed meanwhile, the page stops that search, says
why, and the walk does not begin. After Close, Start says that it waits for the
autopilot's answer.

Record's Stop and Close both end the walk. The STOP bar stops the robot. On a walk
that the autopilot drives, the two buttons are a Stop for the robot too (3.399.R):

- Record's Stop counts as a Stop at any time in such a walk.
- Close counts from the tap on Start on, while the walk's search starts or runs. If
  the search has just ended by itself and the page has not read that yet, Close
  still counts. Later, Close only closes.
- After either has counted and reached the robot, scheduled runs wait for the next
  Start that gets a command accepted by the robot, also over a restart of either server.

On any other walk (Guide me, or Robot view without the autopilot) the two buttons
end your own walk and send the robot nothing, also while another page's search
drives it. Tap STOP to stop the robot. The bar shows over the full screen too, as long as the
page is connected to the autopilot or the robot and so knows that something drives.

If a Stop came after the Start, from this phone or another one, the robot
refuses the Start when it arrives, and the page says so (3.399.R). Tap Start
again to go. The page says the same if the robot restarted in between. A Start
right after your own Stop goes at the first tap. It waits up to 4 s for the
robot to answer that Stop. If the autopilot is older than this and a Stop holds,
the page says to update the autopilot. You can still drive by hand.

**Topology (before vs. after):**

```
Before -- two paths that never touch:

Guide/Robot view (phone camera)      Sim tab, Remote brain (no camera)
    |                                    |
    v                                    v
  POST /navigate (vision-analyze)      POST /mission/start
    |                                    |
    v                                    v
  HUD renders the reply.               control/brain_server.py -> MissionRunner
  Nothing moves, no mission exists.      |
                                          v
                                        RemoteRobot -> robot/server.py -> MockRobot

After -- Robot view is a third SOURCE for the one real mission loop:

Guide tab, Robot view, "Drive via brain"
    |
    | POST /teleop/frame  (new)
    v
robot/server.py  (mode: teleop)  --  sim/teleop_robot.py's TeleopRobot
    ^                                        |
    | GET /frame (existing, unmodified)      | get_camera_frame() returns
    |                                        | the last pushed frame
control/brain_server.py -> MissionRunner -> VisionAgent -> vision_fn_for()
    |                                                            |
    v                                                            v
 GET /mission/status  -->  Robot view HUD                service/vision_analyze
 (polled at the same 500ms cadence)                       (Bedrock, unchanged)
```

**The person holding the phone is the motor.** `TeleopRobot`'s
`drive_forward`/`turn_left`/etc. don't move anything -- they log what the
model decided, the same honest no-op `ReplayRobot`'s pan methods already
are. The next frame is whatever you actually photograph after reading
the instruction and walking, which is what makes this **closed-loop**
where a recorded-walk replay is open-loop (a `LEFT` at frame 12 can't
change what frame 13 shows in a replay; here, it can).

**The camera as a stream (3.90 E).** Frames leave on their own timer at
the rate chosen under the policy (2, 4 or 8 a second; default 4), apart
from the 500 ms status poll, with one upload in flight: a slow network
skips frames, it never queues them, so the brain always decides on the
newest. The HUD's `FPS` row shows the rate delivered, the share of ticks
skipped, and the share of frames the brain never perceived. With the
tiered policy, "Combine frames" (off, 2 of 3, 3 of 5) makes a
`candidate_sighting` need k detections among the last n frames perception
took instead of two in a row; the `VOTE` row shows its tally. It is a
switch for comparing walks, not an adopted setting (3.90 C decides on the
Rover's frames).

**On Start**, when the switch is on:
1. A pre-flight check: `GET {serverUrl}/health` must report
   `mode: "teleop"` -- if the robot server URL still points at a plain
   `mode: sim` twin, this fails loudly here with a clear message rather
   than 404-ing silently on the first frame push.
2. `POST {brainUrl}/mission/start` with `{policy: "vision", target_object}`.
   `control/brain_server.py`'s runner factory (`brain_server.py:151`)
   resolves `policy: "vision"` into a real `vision_fn` bound to the
   configured `vision_url` (`brain/navigate.py`'s `vision_fn_for()`),
   which is what actually calls `/navigate` on the vision-analyze
   service on the brain's behalf, per tick.
3. The choice is **latched** into `state.guidanceViaBrain` at Start (not
   re-read from the toggle every tick) -- so Stop knows whether *this*
   session actually started a mission even if the toggle or brain
   connection changes mid-walk.

**Each tick** (`driveViaBrainStep()`, replacing `callGuidanceEndpoint()`):
1. `POST {serverUrl}/teleop/frame` with the captured JPEG
   (`robot/server.py:244` -> `TeleopRobot.push_frame()`, secret-gated
   like every other robot route). This bumps an internal sequence number
   and notifies anyone blocked waiting on a fresher frame.
2. Independently, `MissionRunner`'s own tick loop (running inside
   `control/brain_server.py` as an asyncio background task, per B2/B3.3)
   calls `RemoteRobot.get_camera_frame()` -> `GET {serverUrl}/frame` ->
   `TeleopRobot.get_camera_frame()`, which returns whatever frame was
   most recently pushed (a **staleness check**, not a block -- see below),
   feeds it through `vision_fn_for()` to `/navigate`, and applies
   `VisionAgent`'s decision (trust the model's action unless the mission
   is over) the same way it would for a recorded walk or the sim.
3. The page polls `GET {brainUrl}/mission/status` and reshapes it
   (`missionStatusToRobotResult()`) into the same
   `{action, reasoning, target_reached, ...}` shape a raw `/navigate`
   reply has, so every existing renderer
   (`renderRobotOverlay`/`renderRobotStatus`/`renderRobotTelemetry`/
   `announceRobot`) and the found-streak-to-pause logic keep working
   unmodified regardless of which of the three sub-modes produced the
   result.
4. `renderRobotTelemetry` shows two extra rows here that raw `/navigate`
   never had -- `OUT` (the mission's `outcome`) and `VF`
   (`vision_failures`, so a live B3.2 failure budget counting up is
   visible) -- and marks `VIS`/`OBS` as `N/A` rather than a false
   `CLEAR`/`NO`, since a mission status is a *decision*, not the
   per-frame zone/obstacle reading that produced it.
5. A mission ending any way other than found/room_reached -- stopped,
   failed, max_steps, a live stall, a live vision-failure budget hit --
   surfaces through the exact same error path a lost `/navigate`
   connection would, and stops the tick loop the same way arrival does.
   **Except `arrived_unconfirmed`** (3.53): the robot stopped at what the
   local tier took for the target and the cloud could not confirm it. That
   is an outcome, not a lost link -- the caption says what was and was not
   checked, the telemetry shows `STA UNCONFIRMED` and `LATE <state>` in
   yellow, and when the brain's late check lands (it asks once the cloud is
   back) the caption, telemetry and a toast say what the cloud answered.
   **`CLD`** (3.56, asked by the user): the same Cloud line as the Remote
   brain panel -- `unreachable since ...` in yellow, `reachable` in green,
   `last seen ... at ...` uncoloured when the answer is old.

**Stop** -> `POST {brainUrl}/mission/stop` (fire-and-forget, since
`stopGuidance()` isn't async), which stops both the mission loop and the
robot -- `MissionRunner`'s stop path is enforced at the robot gate, not
just in the loop, so a tick already in flight can't get a move out after
stop.

**What actually makes this a real failsafe demo, not just a preview:**
- **Standing still (or pointing the phone at the ceiling)** and not
  submitting a new frame: within `stall_timeout_s` (default 15s) the
  mission ends `failed` with a stall message in the log -- a genuine
  failsafe firing, no drill involved.
- **Pointing the phone somewhere the model can't parse a scene** exercises
  B3.2's vision-failure budget (default 3 chances) the same way a drill
  would, but for real.
- **Backgrounding the tab**: the mission is a service call, not page
  state (B4's proof), so it's still running when you come back.

**`TeleopRobot`, precisely** (`sim/teleop_robot.py`, a fourth
`RobotInterface` backend alongside `sim`/`hardware`/`replay`):
- `push_frame(image_base64, media_type)` -- not part of `RobotInterface`;
  called only by `robot/server.py`'s `/teleop/frame` route. Stores the
  frame, bumps a sequence number, records *when* it arrived.
- `get_camera_frame()` -- **a staleness check, not a wait.** Originally
  built as a blocking wait for a frame strictly newer than the last one
  *that specific caller* had seen -- a real bug shipped that way: the
  "last returned" cursor was shared across every caller of `GET /frame`,
  so Settings' own passive reachability check could "consume" the
  current frame and leave the *next* caller (an active mission's tick)
  blocking for the full 15s and then failing, even with a healthy phone
  actively streaming. Fixed the same day, against the live deployment:
  it now tracks *when a frame was last pushed*, returns it immediately if
  within `stall_timeout_s`, or raises `TeleopStall` immediately otherwise
  -- never blocks, matching every other backend's cheap/idempotent read.
- `drive_forward`/`reverse`/`turn_left`/`turn_right`/`look_*` -- log-only
  acks, no position tracked.
- `get_distance()` -- always `999.0` (`NO_SENSOR_CM`), the same "honestly
  no distance sensor here" constant `ReplayRobot` uses, so `robot/safety.py`
  never blocks a move against this backend.
- `TeleopStall` (a `RuntimeError`) needs no special handling in
  `control/mission_runner.py` -- it surfaces from `agent.step()` straight
  into `MissionRunner.tick()`'s existing catch-all, which already stops
  the robot and ends the mission `failed` with the exception's own
  message in the log. One known rough edge, not yet fixed: `robot/server.py`'s
  `/frame` route doesn't catch `TeleopStall` specially, so a live stall
  currently surfaces to the brain as a generic "HTTP 500" rather than a
  named 503 -- functionally correct (the mission does stop), just a
  less legible log line than it could be.

**Config:** `config/robot.yaml`'s `mode: teleop` (a sibling of `sim`, not
a stand-in for `hardware`) plus a `teleop:` block (`stall_timeout_s`,
default 15.0 -- documented as needing to stay under `brain.tick_timeout_s`,
though the staleness-check fix above made that no longer load-bearing,
since a stale read now fails instantly instead of occupying wall-clock
time inside the call).

**What this doesn't solve:** room-level step memory (a photograph still
carries no room label -- a teleop mission can revisit an already-searched
room; only the step cap stops it, same limitation as every vision-policy
mission today). Motion realism is not a concern here since nothing
physically moves under this mode anyway.

---

## 2. Camera tab -- removed 2026-09-25

Kept as a numbered section so the rest of this document's numbers stay put.
It was one panel -- take a photo, get a description -- calling `/describe`
with `/analyze` as a fallback, and the user asked for it to go: Guide's
"Guide me" does the same job live. **Both routes are still deployed and
tested** in `service/vision_analyze/`; nothing in the twin calls them.

---

## 3. Home and Drive tabs -- the robot, and the brain that drives it

Until 3.132 Stage 3 these were one tab, Sim. **Home** holds the Remote
brain panel below (Find or Survey, Start or Stop) and, in operator mode,
**the mission card**: one sentence naming the mission's state, target and
progress ("Searching for the red backpack -- 2 rooms looked at so far.",
"Found the red backpack."), coloured by 3.70 E6's ending styles. **It never
says Ready while Start is off (3.399.B):** when something stops a start it
says what, in this order, with an orange edge: the robot was shut down from
this page ("To search again, restart the Rover", true whether its
computer is off or still answering); the robot or the
autopilot did not accept the access code; the robot or the autopilot cannot
be reached; no autopilot is connected; a survey on a robot whose navigation
isn't running (its `GET /world/goal` answers 501). For a code or an
unreachable half it has one button, **Open Settings**. An unreachable robot
turns Start off too, since this phone's STOP could not reach it. While it
connects it says "Connecting..." (also over an earlier wrong code's
words while a new Connect runs). A robot that was off when the page opened
is connected as soon as it answers the page's battery check (every 15 s while
silent, at most one try every 5 s). Go check is off whenever Start is, and a
Start waiting out a person's hold ("Waiting for your last move to finish")
stays tappable to cancel, whatever else happens meanwhile. If the page is
connected to another autopilot before the Start is sent, the Start is
canceled and the page says so ("Start canceled."); it goes to neither
autopilot (3.399.M). If you tap STOP after the Start is sent and the autopilot
takes it later, the robot refuses it and stays still (3.399.R). With an older
robot or autopilot the page stops that search again (3.399.Q), and the robot may
move for a moment before that stop lands. With no answer in 65 s, or if the
connection drops, Start comes back and a line under it says that a search may be
running and that STOP stops the robot (3.399.T). The line under Start that said the same
is Engineer mode's now. In standard mode a server's or the browser's own
error words ("Failed to fetch", a header name, a route, an environment
variable) are put in plain words by `strings.js`'s `plain()` ("no answer
came back", "the access code was refused", "the robot's navigation isn't
running"), each pattern anchored to the message it is for. A safety refusal
keeps its meaning ("something is too close in front", "a corner is too close
to turn"); plain text passes as it is. Engineer mode shows them as they came.
**Stuck and out of contact (3.399.C).** While a search runs, the card says
when the robot is stuck: its odometry (`GET /odometry`, read with each frame, and sooner once the card says so)
has not changed by 2 cm or 2 degrees for 20 s ("The robot hasn't moved for
22 s: something is too close in front. Tap Stop, then drive it clear on the
Drive tab."). The reason is named when the robot's count of safety vetoes
(`/health`'s `refusal_counts`) rose meanwhile, or the autopilot is in its
back-off after refused moves ("something in front keeps stopping it");
otherwise it says it may be caught on something. It is not said while the mission waits for a person, for
nav2 to start, on the dock, on the way home, on an open ask, on a route hold
or with a cloud check in flight; the mission's own cooldown after refused moves
counts as stuck. It clears within a second of the robot moving, a little later over a slow link. When contact drops
mid-search the card stays: "Lost contact with the autopilot 12 s ago. It was
searching for the unicorn, and the robot may still be moving. Tap STOP to stop
the robot.", or the same for the robot, or for both, with the seconds
counting up; the STOP bar stays. A STOP that fails says to go to the robot and
switch it off if it is still moving. A tap on any Stop that gets no answer says so
within 4 s, also when the page still shows the robot as connected. If the answer
comes later, those words go and the page says that the robot has stopped. "Stopped
— and so is the robot." shows only once the robot has answered (3.399.R). If the robot
answered and the autopilot did not, the page says that. If the robot did not take the
Stop and the autopilot's own stop failed too, one message says both, also when the
autopilot fails while the message about the robot already shows (3.399.U). If that
message has gone, the autopilot's failure has a message of its own. The exception is a later
tap that asked the autopilot again. A first tap's message that comes after it leaves
the old failure out, and says that the search may still be running until the autopilot answers
the later tap. If the first tap's message already shows, and the autopilot fails the first
tap only after the later one, that failure has a message of its own beside it. If the first tap's
autopilot had failed before the later tap, and the robot takes the first Stop while the first
message shows and no later tap is answered yet, the old failure is said again until one is. Under it,
**the trip home** (3.156.E): once the mission has decided its end, one line
says the return to the dock in plain words ("Going back to the dock.",
"Back on the dock.", "Couldn't get back to the dock -- the way back was
blocked.", "Didn't go back to the dock -- it can't plan a route on this
robot.") or its charge ("Charging on the dock (11.23 of 11.8 volts), then it
carries on."); it is hidden while the brain is unreachable. Also under the
card, **the local VLM line** (3.152.A): while a tiered mission runs with its
local VLM held down, operator mode says "The robot's own check of what it
sees is restarting. Until it is back, the robot asks the cloud when it can
(each cloud check costs a little)."; it goes when the VLM is back, the
mission ends or the brain is unreachable (the Local VLM row, below, is
Engineer mode's). Engineer mode's
**Return** row says the same with the raw state and reason, and where the
dock came from: `saved_map` (a reloaded map's own dock) or `start` (the
mission's start pose). Screenshots: `docs/evaluations/twin-3.156e-*.png`. With
`find_prior_source: cloud` (3.190), a find also shows **the likeliest room**
for its target: "Likeliest for the refrigerator: the kitchen (asked online)."
(or "remembered from an earlier search" for a cached answer), or why there is
no guess ("no rooms are named on the map", "it couldn't ask online"). It is a
likelihood the goal choice weighs with distance, not a promised order.
Screenshots: `evaluations/room-prior-3190/live/twin-3190d-*.png`. The
telemetry rows are Engineer mode's, except "Where it looked", shown once
an ending has one. **Engineer mode's result line (3.399.D)** is the panel's
first thing, inside the first screen at phone size: the outcome and why
("cancelled (stop) -- mission loop cancelled", "failed -- brain loop hung:
...", "running -- hallway, facing ?, ...", the reason held to two lines),
then the policy the autopilot reports, with the picker's choice beside it
when they differ ("frontier (picker: explore)" after the no-goals fallback),
the step and its limit, the mission id, and the robot's refusals this
mission (vetoes and faults off `/health`'s `refusal_counts` since this page's
Start or the mission's first status; a page that joined a running search
says "while this page watched"). Its two buttons jump to the brain log and
copy the debug info. It hides with no mission and with the autopilot lost. **Drive** holds Manual control and What the robot
senses. The watchdog row draws a robot at rest (fired, nothing running)
neutral and a fired watchdog during a mission amber (3.164: the robot
server says whether a mission is live, and a brain that hung mid-mission
stays amber with the words until the next Start; Last refusal keeps the
last Stop, veto or fault, not the watchdog's record); only a safety veto
takes the alarm colour (3.86).

**Two views (3.132 Stage 2A).** By default the page speaks to a person at
home: the brain is "the Autopilot", outcomes and who is driving are said in
plain words ("Stopped -- you pressed Stop", "the autopilot"), and the
engineering detail is hidden. Settings' **Engineer mode** shows it all, in
the words this section uses: the policies, drills, tier rows, step, last
action, vision fails, turns, why, watchdog and last refusal, the brain log,
the raw depth, odometry, house and frame-source readouts, Random house,
and Guide's model, prompt, frame-rate and frame-vote pickers. Every toast's
words live in `web-twin/strings.js`, in both voices.

Everything here talks to `robot/server.py` or `control/brain_server.py` over
HTTP. **The page knows nothing about the house**: no copy of the layout, no
room boundaries, no compass tables, no renderer -- every panel reads a route
the robot serves, which is what lets the same tab show the grid-world sim
today and a real robot with a SLAM map later. (Until 2026-09-25 it carried a
hardcoded copy of the starter house for a top-down view, which drew a
finished map at mission start; N1's discovered map replaced it.)

### Manual control

- **One screen** (3.398.B): the camera view, the depth strip, a small map
  around the robot over the view's corner, the control and STOP all fit above
  the tab bar on a phone, upright or on its side. The view takes the height
  the controls leave. A battery or tilt banner lies over the top of the view (3.458.B), so
  the control and STOP do not move when a banner or the page's STOP
  bar comes up. The battery banner is one line there; its whole text is on the other tabs. On its side, they stand at the top beside the control and stay there when you scroll; the Look buttons still move there when one comes. Turning the phone ends a held press; press again to drive. On its side, the control stays at the right while the rest
  scrolls. The picture and
  the map follow a held drive. The look, tilt and turn buttons, the log and
  the full map are below.
- **Joystick, or the buttons** (the user, 2026-12-21): the everyday view has
  the joystick and no switch. The arrow buttons take its place by themselves
  only where it cannot drive (a robot set up to drive through ROS, a body
  with no wheels, no answer about the wheels), with a line saying why, and never while a finger is on the
  control. Losing the connection leaves the same control on screen, off.
  Engineer mode has a Buttons / Joystick switch, remembered on the device, and
  the turn sizes; an older saved choice does nothing outside it.
  **STOP stands at the left of both** and keeps its place when the two change (3.458.C). It is no longer in the middle of the
  arrows: Turn left is there now, so a tap in the old place turns the robot.
- **D-pad** (the arrow buttons) -- `POST /action` / `POST /stop`, each through `robot/safety.py`'s
  collar on the server, so a person driving over Wi-Fi gets the same
  collision protection an AI decision does. Every command names its driver
  (`x-driver: twin-dpad`), and M4's authority order means a tap preempts a
  running mission -- which pauses ("Paused: you are driving") and carries on
  about a second after the person lets go; only STOP ends it (3.288.B),
  on the trip home and the charger too (3.288.E).
  **Press and hold to drive** (3.219): FORWARD, REVERSE, LEFT and RIGHT
  drive for as long as they are held (past 0.3 s) and stop on release, like
  Waveshare's own page; a quick tap is still one step. A hold is the
  robot's standing wheel command (`POST /wheels`, the same arbitration and
  safety, re-vetted 20 times a second), re-sent every 0.25 s; lifting the
  finger, sliding it off the button, locking the phone, leaving the tab or
  pressing STOP stops the wheels, and a lost network stops them on the
  robot's 1 s watchdog.
  **The joystick** (3.335.C): drag the
  knob: up drives forward, left turns left, and anything between drives a
  curve, faster the further out, up to the buttons' own top speeds. Letting
  go, STOP, the knob back in the middle, locking the phone or leaving the
  tab stops the wheels; a finger that slides off the pad keeps driving
  until it lifts. It is the same wheel command as a held button (the same
  arbitration and safety), sent up to 10 times a second as the knob moves,
  and a demonstration recording keeps every one of them. Like a held
  button, it ends a map goal the robot was driving to, so the robot never
  sets off again by itself once the person lets go.
  **Hold a look button to keep panning** (3.220.B): look-left and
  look-right held past 0.3 s turn the camera 10 degrees at a time (one step
  at a time, at most one per 0.15 s) until released or at 90 degrees; a tap
  is still one look. While the camera points off the robot's heading, the
  camera view shows **Camera turned N° left/right**, from the angle the
  robot measured, never the one asked for; the D-pad never re-centres it.
  **Tilt up and down** (3.220.C): the eye-and-arrow buttons under the look
  buttons tilt the camera 5 degrees a tap, or keep tilting while held, up
  to 30 degrees up or down; holding a look button keeps the tilt, while a
  tap of any look button levels it (the robot's own peeks need a level
  camera). The badge adds "tilted N° up/down".
- **Quick taps** (3.399.AD): the page keeps two taps open to the robot at a
  time: turns, moves, looks, tilts and map goals. A third one tapped before
  either is answered is not sent, now or later, so that the robot never works
  off a row of old taps and STOP never waits behind them. The line over the
  camera view says so for 3 seconds: "Still waiting on your last taps. That
  tap wasn't sent." Engineer mode names it: "LEFT 90° not sent: 2 commands are
  still open." A tap with no answer from the robot for 90 seconds is given up,
  and the page says that the robot may still have done it. Hold the button to keep going (3.219). With `ROBOT_DRIVE=ros` a held
  arrow is one tap, and a new tap ends the move before it, as it did before the
  cap. So six quick taps of 15° turned the robot 34° to 38° and not 90° (simulator).
  All of this ran in Chromium only: WebKit (Safari) and a real phone are owed.
- **Turn step (15° / 45° / 90°)** -- how far LEFT and RIGHT turn, sent as
  `/action`'s `angle`. Since R0 the pose is continuous, so this is how a phone
  reaches a heading that is not a compass point. Remembered across reloads;
  defaults to 90, what every tap sent before.
- **What was refused, in words** (3.399.C): a line over the top of the
  camera view says the last refused move and why ("Can't go forward:
  something is too close in front.", "Can't turn left: the autopilot or
  another phone is driving it."). It clears when the robot moves: a move of
  this page carried out, or its odometry changing under any driver; a
  refused camera turn clears on the camera's next turn. When the robot stops
  answering, the same line says how long ago it last answered and to switch
  it off if it is still moving. It promises the watchdog's self-stop only
  when this page knows of nothing that can still command the robot (with a
  search running it says the autopilot may still be driving it), and names
  no seconds it never read. A robot this page switched off is not said lost.
  STOP stays on. Engineer mode shows the server's own text there.
- **Action log and Safety line** (Engineer mode's since 3.399.C) -- each move, its angle for turns
  (`RIGHT 45°`), and why a refused one was refused (SAFETY VETO, PREEMPTED,
  WATCHDOG, STOPPED -- a Stop overtook the press after it was sent --, NO
  WHEEL FEEDBACK, ROS DOWN, and, for the brain, STOPPED BY A PERSON; a reason
  the twin does not know is shown by its own name). The Safety line flashes
  VETOED only for a safety veto (or a server too old to name its refusals),
  never for a preemption, a Stop or a fault (3.86). Since 3.399.C it stays
  VETOED (REFUSED for a fault or a Stop) until the robot moves, and reads
  "not connected", "not answering" or, after this page's power-off, "switched off" without a robot: it never says a green
  OK then.
- **Demonstration recording** (3.335.B; no button yet) -- with
  `DEMO_RECORD=1` (or `demo.record: true`) the robot server keeps what a
  person drives as training data for imitation learning. A person's first
  D-pad move opens an episode; 10 s without a person's command ends it.
  Five times a second it keeps the camera frame, the scan, the depth
  reduction, odometry, pose when there is one, and every command since the
  last sample with the answer the robot gave it: executed, clamped or
  refused, with the reason. If the brain was driving just before, its last
  10 s head the episode, so a takeover keeps the robot's approach and the
  person's correction together. Episodes go to `recordings/demos/`
  (`DEMO_DIR`), one directory each. They stay on the machine that recorded
  them, except that the board's backup of `recordings/` copies them to the
  user's own private bucket (3.380). It only watches: the D-pad, Stop and the safety veto behave the same
  with it on. Below 2,000 MB free it does not record.
  `python tools/demo_export.py --out DATASET --root recordings/demos` turns
  episodes into a LeRobot dataset on the desktop (`pip install -r
  requirements-demos.txt` first). The Record switch on the twin is not built.

### Remote brain

`POST {brainUrl}/mission/start`, then this panel only *observes*: it polls
`GET /mission/status`, and the mission survives the tab closing (B4).

- **Start** is the panel's primary (blue) button and becomes a red **Stop**
  while a mission runs. It is greyed only when the brain is unreachable, and
  the page then says so and **retries every 5 seconds on its own** -- a
  restarted brain used to leave Start dead until Connect was pressed in
  Settings. While connected and idle, the same 5 s ping reads
  `/mission/status`, so a mission started from another phone or the API
  shows here within one period (3.132 F1); a Drive via brain walk from
  this page is left to its own loop.
- **A Stop goes as your finger lands (3.399.AB).** Every STOP, Home's and Record's Stop,
  and Close over a walk that Drive via brain drives act on the press, not the lift,
  also while other fingers are on the screen, resting, driving or scrolling. After a
  STOP nothing drives until the finger on the joystick or the D-pad has lifted and
  pressed again. One press sends one Stop. A finger that lands on a Stop by mistake
  can't slide off it: if it goes on to scroll, the page says "Your finger was on STOP, so
  that was taken as a Stop." The browser gives a button a finger that lands just beside it
  (up to 8 px in Chromium), so that is a Stop too. Start still waits for the lift. A
  keyboard and a screen reader stop as before. On an iPhone whose browser doesn't
  say which finger a click came from, a screen reader's click within 1 s of a finger's
  Stop is dropped; that finger's Stop has just gone.
- **"Waiting..." and another phone's search (3.399.AC).** While your Start waits for the
  robot, another phone may start a search. The button then says Stop, and a tap stops that search and
  cancels your Start. With no search running, a tap on "Waiting..." only cancels, at once.
- **A tap just after a Stop has gone (3.399.AA).** A search can end while your
  finger is on its way to Stop. For 2 s after the button changes, a tap there is
  taken as a Stop, never as a new start, and the page says so: "STOP was here a
  moment ago, so that tap was taken as a Stop. Tap again if you didn't mean it."
  "Go check", Record's Start and the place where the STOP bar was do the same. When the robot
  took your Stop and the autopilot did not, the page says both, and Stop stays
  for as long as that message shows. A tap meant to cancel a Start that has just
  given up starts nothing either: "That start had already ended. Tap Start again."
  The page doesn't take back a Stop it has sent. One sent with contact lost can
  arrive late, and then it ends whatever search runs by that time, a newer one
  too. If the page says that a Stop failed, tap STOP again or go to the robot.
- **Start after driving (3.132 F2).** A person's claim on the robot (a
  D-pad press here, for the watchdog's lapse after it ends, or a map goal
  while it drives) outranks the brain, so a Start right after driving into
  place used to end at once, "D-pad took over". Start now waits for the
  robot server's `authority_holder` to clear, reading `/health` every
  300 ms and saying "Waiting for your last move to finish..." on the
  button; a STOP or a second tap cancels it, and a claim still held after
  10 s starts nothing ("Someone is still driving the robot"). Ranks are
  unchanged. Only a brain that does not answer (or a 502/503/504 from the
  tunnel's proxy) counts as lost; one that answers with an error stays
  connected so the error is shown.
- **Job picker** (3.70 S5) -- **Find an object** (the target box, policy
  and drill pickers below) or **Survey the house**: no target, explore's
  frontier loop over nav2 (`WORLD_MODE=ros`) until no reachable frontier is
  left, naming rooms as it goes. For a survey the target box, policy and
  drill pickers hide and a hint says the brain's cap on room-name calls
  (its `/health` `room_label_max_calls`; free in the simulator, a paid
  cloud call each on the car once that is built). While a survey runs the
  outcome reads **Surveying the house**, **Rooms named** lists the rooms
  and `7 of 60 room-name calls` (yellow at the cap, red when nothing can
  name rooms), and its Exhausted ending reads **Survey done -- every
  reachable part mapped**. A survey started from another phone sets the
  picker. The D-pad still takes over (M4).
- **A find asked in plain words** (3.176.C) -- the Find box takes a
  sentence ("find my small black wallet, probably in the kitchen"). A
  moment after typing stops, the line under it says what the robot will
  look for ("I'll look for **small black wallet**, starting in **the
  kitchen**. How it looks: black, small."), and any words it did not use.
  **Search everywhere** drops the room. Start sends exactly what the line
  shows, and stays off until the line has caught up with an edit, when no
  single thing was named ("find it in the kitchen"), when the box is empty,
  or when the brain does not answer (the line says which). The room only
  orders where explore looks first (so it is sent only with the explore
  or tiered policy; with the others the line says it is not used); it
  never ends a search by itself. A
  plain target ("backpack") starts exactly as before. A brain older than
  the sentence reader gets the words as typed, and the line says so.
- **Where did you last see it?** (3.175.C) -- under the Find box, a tap asks
  the robot where it last saw the thing in the box, from what it already
  remembers: nothing moves. The answer says where ("Last seen: **red
  backpack**, in **the hall**, 2 h ago."), with the picture it kept, and
  says so plainly when the robot looked there since and did not see it,
  has never seen it on this map, or remembers nothing yet. The place is the
  one a search would go to first. **Go check** starts an ordinary search for
  it, as Start would for that name typed alone (with no room). Answered from the robot's own disk (never
  uploaded); on the car it covers things once searched for (only the target
  is named on real frames).
- **Policy picker** -- the free rule-based explorer (`brain/agent.py`, which
  since the ROS alignment explores by the WORLD's pose in metres and builds
  its scene from the depth grid -- no grid cells), the **vision policy** (one
  paid `/navigate` call per step), or the **tiered policy** (below). The two
  paid ones state the model and wording they will ask with before anything
  is spent, and validate both at start. **Explore policy** (free): nav2's
  frontier search (`brain/explore.py`, `WORLD_MODE=ros`). Explore is the
  default for Find since 3.364, and the picker is Engineer mode's only: an
  operator's Find runs explore, or a policy this phone saved earlier.
- **Ask me at each goal** (3.88 A) -- shown for the explore policy and a
  survey. Explore then pauses at each goal choice: the candidates it may
  send are drawn on the map as numbered yellow circles (1, ringed bold, is
  its own pick; a dashed ring is unseen floor rather than an unmapped edge)
  and the map's readout counts down to its own pick (60 s). A tap on a
  circle sends that pick (`POST /mission/explore/pick`) and the robot goes
  there; a tap anywhere else sends nothing -- while explore asks, the map is
  not tap-to-goal. Every choice is recorded for learning (3.88). Stop and
  the D-pad still end the mission, as always.
- **Drill picker** -- `control/drills.py`, off unless `brain.allow_drills`:
  vision errors, vision hangs, or a hung brain loop, each ending with the
  robot stopped.
- **Telemetry** -- outcome, step, last action, vision failures, rooms, the
  model's (or tier's) reason, the robot watchdog, who is driving, the last
  refusal. **End states** (3.70): a mission ends **Found** (green),
  **Exhausted -- nowhere reachable left to look** or **Out of budget --
  time limit of 120 s reached** (or the battery floor; yellow), or
  **Cancelled -- Stop pressed / D-pad took over** (uncoloured); never as an
  error toast. **Where it looked** shows the rooms entered and how much floor
  the robot's map holds, in square metres -- not a percentage: the brain
  cannot count floor its map has not reached (3.70 E4).
  `blocked` is yellow, `failed` red. An `arrived_unconfirmed` ending (3.47) shows in yellow with a
  warning toast that says the identity was not checked, then the late
  check's state (`will ask again when the cloud is back`, then what the
  cloud said, 3.53). **Cloud** (3.56): whether the vision service answers
  its `/health` -- `unknown (not checked yet)`, `reachable` in green, or
  `unreachable since Oct 9, 09:02:11` in yellow; looked at every 15 s while a
  cloud mission runs. An answer older than two looks reads `last seen
  reachable at ...`, uncoloured (nothing looks between cloud missions); a
  dash for a brain without a vision service. Three
  R-phase additions:
  - **Last action names a sized turn** -- `LEFT 23°` is a correction onto a
    measured bearing (R1); a bare `LEFT` is a turn nothing sized.
  - **Turns** -- `98 of 120 steps, 0 reversed the one before`, and **SPINNING
    IN PLACE** in red when most steps were turns in one direction. Reversals
    alone read a spin as success; the share is the other half (the runner
    owns the rule).
  - **Outcome `blocked`** -- the mission stopped itself after five FORWARDs in
    a row were refused (`brain.stuck_after`), rather than pushing into a wall
    until its budget ran out. Going around is route planning -- nav2, R6.
    A rule-based search shut in on every side can end the same way after a set
    time with nothing gained (`brain.boxed_in_s`, off by default), and its
    reason says so.

**The tiered policy** (`brain/tiered.py` over `brain/perceive.py`) puts a local
perception tier in front of the vision policy; the paid `/navigate` call goes
out only on `mission_start`, `candidate_sighting` or `cold_search`. Against
the **simulator no model runs**: the brain sees the frame is a render and
reads `frame["detections"]` -- the simulator's own report of what its
geometry shows (1.12: no detector on a rendered wall) -- through
`FrameReportedPipeline`, and the hint and the Models line say **sim ground
truth**. Against a real camera (Guide -> Robot view -> Drive via brain) the
YOLOE detector and CLIP scorer run in the brain process. Its readouts,
present only under this policy:

- **Perception** -- `detected` / `absent` / `unavailable`, with label and
  bearing; every frame carries `synthesised`, true in the sim.
- **CLIP margin** -- the margin over the best distractor (real cameras only).
- **Models** -- what is actually perceiving: `sim ground truth`, or the
  detector and encoder by name.
- **Deliberation** -- cloud calls *and* frames, the number the architecture
  is judged on; paid steps are marked `[cloud: <trigger>]` in the log.
- **Corroboration** -- §1.11a's verdict, **reported and not enforced**.
- **Cloud pacing / in flight** -- which rule is pacing the cloud, and what
  the robot does while a call is outstanding.
- **Local VLM** (3.152.A; Engineer mode, on Home beside the Cloud row) --
  whether the mission has its local VLM, the model on the robot that
  answers the tier's questions before the paid cloud is asked
  (`status.tier.stats.local_vlm`): `up` in green; `down since 09:02:11:
  questions go as with no local tier; /health probed 3 times` in yellow,
  from the first question that found it absent until its free `/health`
  answers ready again (the brain probes it; nothing is sent to it
  meanwhile); `off (no tier_local_vlm_url)` when none is configured;
  `unwatched (no /health probe: an absent VLM is asked every question)`
  when nothing can probe it. Drawn only while the mission runs -- an ended
  mission's state is its last, and nothing probes after it -- so an idle
  brain, a mission under another policy and a brain older than 3.152 all
  show a dash. In operator mode the row is hidden and a `down` VLM is the
  one plain line under the mission card (above); the other states say
  nothing there. Screenshots:
  `docs/evaluations/local-vlm-3152/twin-{operator,engineer}-down-390.png`.

A turn the tier chooses from a measured bearing turns **by** that bearing
(R1); a search turn goes out at 45° so consecutive views overlap under the
camera's 60-66° field (R1b).

### What the robot read (3.275)

Under the Drive tab's camera frame, a box says what the brain read from the
last frame it analysed, with that frame's own small picture beside the words:
how old it is, which tier read it (on-board object finder, on-board language
model, cloud), what it saw and how sure, the low things it is steering around,
what it said and what it then did. It refreshes every 2 s, goes dim and says
"Out of date" past 10 s, and says "Not analysing" with the reason when no brain
is connected or no search is running. If the robot does not answer within 8 s it
says so and clears; a picture that could not be checked is said to be so
(Engineer mode adds why). Read-only;
nothing moves.

### What the robot senses

Every readout here is a route the robot serves:

- **Camera** -- `GET /frame`'s pixels, rendered server-side by
  `sim/renderer.py` (the JS raycaster was deleted 2026-09-25). The
  **frame source** line says `server`, or `none` if a backend sends no
  pixels -- never a picture the page invented.
- **Depth strip** (M2/M3) -- `GET /depth`: eight zones, the path zones the
  collar reads outlined, and the clearance it compares.
- **Odometry** -- `GET /odometry`: path length and heading, continuous
  since R0.
- **World map** (N1) -- `GET /world/map`, discovered as the robot drives:
  free, wall and never-seen in three tones, with the robot drawn at
  `GET /world/pose`.
- **SLAM error** (R5) -- under `WORLD_MODE=ros`, `GET /world/error` gives
  how far SLAM's pose and odometry alone are from the simulator's truth;
  the truth is drawn as an outlined ghost and both errors are printed
  under the map.

**Tap-to-goal** (R6). When the map is a SLAM map (`WORLD_MODE=ros`), tapping
it sends `POST /world/goal` with the tapped point in the house frame
(`x_m`, `y_m`); nav2 plans and drives, and its commands still pass
`collision_monitor` and `robot/safety.py`. `GET /world/goal` is polled to
draw the goal and its state. A person's STOP ends it (since 2026-10-02:
the server cancels it and holds nav2 at zero until it is over; the brain's
stop spares it), and a person's D-pad move (forward, reverse or a turn;
not a camera pan) ends it too, under either drive (3.97, the user
2026-10-24) -- tap the goal again to resume. **A goal tapped here is a
person driving** (the user, 2026-10-05, handoff 3b): the tap goes out as
`x-driver: twin-dpad`, so during a mission it takes the robot and the
mission pauses until the goal is over, as on a D-pad press (3.288.B). A goal sent with no driver
named (a program's) is still an autonomous one (`ros`,
`PLAN-ros-alignment.md` 3.23), refused `preempted` while a mission holds
the robot. A goal the server does refuse (`accepted: false`) shows its
reason in a toast rather than "Sending the robot there". A world with no
nav2 answers 501, and the map is simply not tappable.

**Random house** (3.72). Under the map, a "Random house" button and a
`house:` readout. One tap and the robot server puts the simulated robot in a
random one of the 100 ProcTHOR houses the search sweeps use (3.66, 3.69) --
in place, without a restart -- at that house's start, with the map unknown
again; the page redraws it at once and toasts "Now in procthor:val:N". The
button is off until the robot server is connected and while a brain mission
runs. The server refuses (and changes nothing) while anyone drives, and
under anything but the plain simulator: a real robot, a phone, a replay,
`drive: ros`. Run as a service on the Jetson, the starting house is still
`SIM_MAP`'s (unset: `starter_house`).

**Re-map now** (3.50.D4b). Under a SLAM map, a "Re-map now" button: a
person's request (`twin-dpad`) to `POST /world/remap`, which asks the bridge
to map the reloaded map again from where the robot is (3.50.D4; the result
is saved at the mission's end as that map's next version). The robot server
does not pass the bridge's `slam.state` on, so the page cannot tell in
advance that a re-map would be taken: the button is offered on any SLAM map
while connected. A re-map can cancel a live goal (the brain's too), so it takes
two taps: the first turns it into "Tap again to re-map" for 4 s (a double-tap
counts as one). The toast says
what the server answered -- "Re-mapping from here: goals wait until the map is
ready again, and a goal still driving may be cancelled", or "Not re-mapped:" with the
bridge's reason for a 409 (not localising on a saved map, already
re-mapping), the button kept. A world without SLAM (501) takes the button
away for that connection. One request at a time: the button reads "Asking..."
until the server answers; after 20 s without an answer a warning says the re-map
may have started (the answer is still shown if it comes), and after 60 s the
page stops waiting and frees the button. After a
reconnect to another server the old request's answer is ignored. Phone
screenshots: `docs/evaluations/twin-3.50-D4b-remap.png` and
`twin-3.50-D4b-remap-armed.png`.

**Name rooms** (3.160). Under a SLAM map with the autopilot connected, a
"Name rooms" button opens a list of the house's rooms -- the map cut into
rooms, outlined and numbered on the map -- with the names a person gave
them. Type a name into a room's row and press Enter; a room the last survey
labelled offers its label as a one-tap suggestion. "Join..." then another
room makes one room of two; "Split..." then a line dragged across it on the
map makes two. After the robot re-maps, a named room whose floor is gone is
listed "wasn't found" with "Place it". The names are kept by the brain on
the robot's own disk with the saved map (copied only to your private
backup, 3.380), and from then on
every room the robot reads is called by the person's name: a survey asks
the cloud nothing about a named room. With no saved map yet the panel says
"Survey first". Screenshots: `docs/evaluations/twin-3.160-*.png`.

**No-go zones** (3.161). Under a SLAM map with the autopilot connected, a
"No-go zones" button opens a small panel: **Draw**, then drag a rectangle on
the map (a cable nest, a pet's bowl, a rug the robot gets stuck on); **Wall**,
then drag a line the robot must not cross; **Done**. Tap a zone on the map and
**Delete zone** removes it. Zones are kept with the saved map on the robot's
own disk (copied only to your private backup), shown on the Drive map in their own colour, and do
not expire. Autonomy never plans into one: explore picks no goal in it, nav2
never routes through it, and a goal tapped inside one is refused, as is one within
0.125 m of its edge ("That's in or too close to a no-go zone"). A zone is not a safety stop: the D-pad still drives the robot
into one, and a robot that finds itself inside one (placed there, or after a
re-map) is let out first -- the zone shows dashed, "paused", until the robot
is 0.30 m clear. With no saved map the panel says "Survey first".
Screenshots: `docs/evaluations/twin-3.161-*.png`.

**Stairs** (3.243). In the same panel, **Stairs**, then drag a rectangle over
the stairs, then **Done**. A stairs zone is everything a no-go zone is, plus
a hard stop: the robot server refuses any move (the arrows, the brain, nav2)
that would bring the chassis within 0.15 m of it, judged on where the map
says the robot is. It is drawn orange and hatched, and never paused. The
robot server keeps it on its own disk with the saved map, so it holds after a
restart or a power cycle as soon as the robot knows where it is on that map.
If the robot isn't sure where it is, it won't drive toward the stairs within
1 m. If it doesn't know where it is yet, or is on another map, a line under
the map says so plainly. It is not a replacement for the depth camera's drop
check, which still runs. Screenshots: `docs/evaluations/twin-3.243-*.png`.

**Schedules** (3.163.B; Settings, and one line on Home). The robot can find
something or check the house on its own at set times, from its dock. Add a
schedule (Find something with what to find, or Check the house; a time, 9:00
unless changed; the days, every day unless changed) and Save: the first one
turns schedules on. One tap on the switch turns them all off. Each schedule
says how its last run went, or what it is waiting for. A run starts only from
the dock, with the battery above Low, nobody driving the robot, no Stop
pressed and no other search running; otherwise it waits up to ten minutes and
is then skipped, and the twin says why in plain words. A schedule never lifts
a Stop. After a person's Stop that reaches the robot, schedules are held until
the next Start that gets a command accepted by the robot, also over a restart of
either server. A Start that gets none does not end it. Schedules wait for such a
Start too after the first start of this code, and when the robot's record that no
Stop is owed is missing or damaged. A run that falls due while they are held
may be skipped at once. A scheduled run is an ordinary search: Stop ends it, and it goes home.
Home's card says the next run ("Next: check the house tomorrow at 9:00"), that
schedules are off, or why the last run was skipped. Kept on the robot, never
uploaded. On a real robot schedules stay off until the unattended checks pass
(3.158.D), on the user's word; the panel says so. Screenshots:
`docs/evaluations/twin-3.163-*.png`.

**How the search went** (3.359). When a find or a survey ends, a debrief
card shows under the search box, closed: one tap on **Details** opens it
(3.399.E, so the next search's box and Start stay on the first screen; the
standing paragraph above the box is hidden while an ended search's result shows). In both
voices: time taken, distance
driven, floor seen (or steps), and cloud checks with their cost (measured
from the tokens the cloud reported, `~` where estimated, "price unknown" for
a model with no price). Its lines say how close the robot came -- the best
score its own camera check gave the target, with the models' names, the
step and the time; on the simulator, plainly that the simulator said what
was in view and there is no camera score -- the funnel from pictures looked
at to a confirmed find, the first glimpse, why the cloud was asked and how
often it agreed with the robot's camera; a survey adds the rooms named,
when 90% of the floor it would see had been seen, and what it noticed.
Open, it also shows the closest calls (each sighting that did not become the
find, with its picture, score and what stopped it), the last 12 cloud
checks (step, why, what the robot's camera said, what the cloud said,
whether the robot did what it said), where the time went as a bar, and a
survey's floor-seen curve. Engineer mode adds latencies, the model priced
and the agreement table. The debrief is also saved beside the report
(`GET /mission/reports/{id}`'s `debrief`) for reading a past mission back;
the card itself shows the mission that just ended.

**Board health** (3.366, Engineer mode). Under the mission card, a card
that opens to the robot's hardware and software readings: temperatures,
power, CPU, GPU and fan, memory, each service's CPU and memory, the wheel
loop, the motor board, lidar, camera and depth ages, the battery, and the
brain's tick and the mission's cloud calls. Each row shows the value now
and its low-to-high span for the mission or survey running and for today.
Its closed line names the warmest temperature, the power drawn, the memory
free and the run's high. It refreshes every 2 s during a mission or survey
and every 10 s otherwise; a reading more than 5 s old is marked STALE. The
numbers come from `picar-metrics` on the robot (`tools/jetson/hw_metrics.py`),
which keeps every row on the robot and the high and low water marks per
mission, per survey and per day. Operator mode does not show it.

**The board now** (3.387, the Board health tab's Now button). One click reads the board's newest reading: `picar-metrics` posts it every 30 seconds through the walks API, with the rover's own token, so it needs no tunnel and is at most about 30 seconds old. Tiles show tj, VDD_IN power, memory available, swap, CPU busy and clock, GPU load, the fan, the throttle state, the 1-minute load and the robot's, brain's and ROS's memory; every other temperature, rail and process is listed below them. A value that breaks one of the rules below (tj at 80 C or above, memory under 500 MB, any throttling) is marked, and each rule says whether the reading passes. Beside the button, the reading's age; past 90 seconds it reads "stale", and with none stored, "No snapshot". Nothing refreshes on its own.

**The board over time** (3.367, the Lab console's Board health tab). The
same metrics after the robot has backed them up: for a window of 7 to 90
days, tiles for the hottest temperature, the peak and mean power, the
lowest free memory, the robot's and brain's peak memory, late wheel ticks,
throttling and how many missions ran; a chart of one chosen metric with a
bar from low to high for each day, week, or mission and survey, and a dot
at its mean; flags raised by fixed rules (memory under 500 MB, a late
wheel tick, any throttling, tj at 80 C or above, a service's memory 20%
over its week before), each naming where its threshold came from; and a
table of the periods, newest first, where a name opens every metric's
marks. Summary shows a written analysis of that period against the one
before it: if one is saved it is shown at once; if not, the page asks
before writing one, since each is one paid model call, and saves it so
the period is never paid for twice.
Missions show their outcome; a period rebuilt from logs kept before the
logger ran (3.367.E: the nine finds of 2026-12-09, from their reports and
the motor board's frame logs) reads "rebuilt", or "part rebuilt" when a
day holds both. The chart can also show the board link's round trip, the
gap between board lines, wheel commands answered, stale-route stops and
failed sends. "Times in" shows every clock time in UTC, US Central,
Eastern or Pacific, or the browser's own zone, and is remembered; days
and weeks stay UTC days.
Refresh says "Refreshing…" while it reads and then when it last updated.

**Backups** (3.380.L, the Lab console's Backups tab). Each rover's backups
in S3 and how to restore one. It needs the owner's admin secret
(`FLEET_ADMIN_SECRET`), typed into the tab; the page keeps it only until a
reload and sends it only in its own header, and the walks secret is refused
there. The rovers list shows every rover ever enrolled: active, revoked, or
enrolled and never posted, with its last snapshot day, when it last sent a
file, what waits to go, what S3 refused, what is archived, its board label
and its last error. The Jetson's row links to Board health. Pick a rover to
see its kept days, oldest first, each with its files, size, archived and
forgotten counts and git revision; a day that cannot be read is listed and
offers nothing. Pick a day to see its files, 200 at a time with More, by
path prefix or archived only, and its restore command: `sudo python3 -m
tools.jetson.restore --snapshot <day>`, with `--archived` to bring back
files the board freed, `--admin --rover <rover>` for another rover's board,
or `--to <dir>` to check into an empty directory without sudo. Copy puts it
on the clipboard. The restore runs on the board, from the service worktree
with the services stopped, as `tools/jetson/README.md` section 6 says; the
page never runs one. Archived means kept in S3 and not on the board: freed
there 30 days after it was stored, or skipped at a restore by its root's
rules. Enrol makes a rover's token and shows it once; enrolling an active
rover again, or revoking one, needs its id typed. Forget erases a file or a
directory from every snapshot of the rover: it shows a dry run's count
first and needs the rover and the path typed, and it cannot be undone.
Under a rover's days, "Uploads and storage" shows what reached S3 each UTC
day for the last 30 days, newest first, one bar a day scaled to the
largest, so a day that sent far more than usual stands out; then what the
rover holds in S3 now: the bytes its kept days name, the bytes none names
(freed once 7 days old), the freed bytes S3 keeps 90 more days, and the
bytes by storage class. The retention pass measures it every 6 hours. If
the stored usage could not be read, a line above them says when it was
rebuilt and names the kept copy of the old bytes. A
picked day opens with "By root": each root's files and size that day and
its change from the kept day before (files added, changed and removed, and
the bytes).
"Over time" draws one strip per metric chosen under Metrics (several at
once, remembered in the browser), every strip over the same days, weeks
or missions so a rise in one lines up with the others: a measurement as a
low-to-high bar with its mean, a count (late wheel ticks, failed sends) as
a plain bar. "Checks" lists every rule (memory available at or above
500 MB, no late wheel ticks, no throttling, tj under 80 C, no service's
memory up 20% in a week) with its source, the worst value in the window
and Passed, Failed or No data, then where any failed. Today's day and a
running mission read "so far": the logger posts them every 10 minutes
(3.367.G); summaries are written by Claude Opus 5.5 (3.367.I).

**What it saw** (3.162).
After a mission ends, Home shows the picture the robot judged to be the
target, under the one-sentence card and above the search box, at most
120 px tall (3.399.E): one tap opens it full size and says
whether the identity was confirmed. No box is drawn on that picture: the
report's `box` is `null` today, because perception's report does not expose it.
"What it saw" lists each thing it placed on the map, with a small picture
and the room (a person's room names where given); a tap opens the picture.
"Delete these pictures" (two taps) removes that mission's pictures from the
robot. The robot keeps the pictures (a mission at most 1 MB, the last 50
missions). They come to the phone only through the autopilot's secret-guarded
link, and the robot's backup copies them to your own private bucket (3.380),
nowhere else. Deleting them here does not delete that
copy at once: it goes with the last kept snapshot that names it, up to 12
months later. Screenshots: `docs/evaluations/twin-3.162-*.png`.

R2's `/wheels`, `/scan` and `/world/truth` are served but not drawn; they
exist for the ROS nodes (R4) and for `/world/error` (R5).

**One brain drives at a time**: the brain server answers a second
`/mission/start` with 409, and M4's authority order ranks the D-pad above
any mission.

---

## 4. Settings tab

- **Theme** (3.371) -- its own panel on Settings (the header's until
  3.399.E) and a button on the Lab console, cycles System (the phone's or computer's own setting),
  Light and Dark; the choice is kept in this browser and shared by the twin
  and the Lab on the deployed site. The phone's top bar follows it.
- **Lab console** (3.371, Engineer mode, the deployed site) -- under
  Engineering: opens the Lab (recorded walks, metrics, evaluations, board
  health) in a new tab. A twin a robot server serves does not show it.
- **Connection** (3.398) -- one robot address, one access code, one Connect,
  and a status line each for the robot and the autopilot. One tap connects
  both, and a reload reconnects both.
  - The robot's address fills in by itself only when `robot/server.py` served
    the page (it injects `<meta name="picar-robot-origin">`, 3.203). The
    deployed page, which CloudFront serves, has no marker: type the tunnel or
    tailnet address (`https://<domain>`). An address typed with no `http://`
    gets one.
  - A public or tailnet address typed with no scheme is taken as `https://`.
  - The autopilot's address is guessed from the robot's: the same host's
    `:8001`, or `/brain` when the robot's address has no port (the tunnel,
    the tailnet). Its code is the robot's.
  - **A code goes only to the host it was entered for.** The autopilot gets
    the robot's code only on the robot's own host, and never over `http` when
    the robot is on `https`. The vision service never gets it. Changing an
    address to another host clears the code saved for the old one and says
    so; a code typed since is kept.
  - Codes are masked, with Show beside each; leaving the tab masks them again.
- **Advanced**, under Connection (closed; open in Engineer mode):
  - **Autopilot** -- its own address and code, for one that does not run
    beside the robot. Whatever is typed here, or came in a setup link, is
    kept: Connect uses it and never replaces it with the guess. Emptying a
    field goes back to the robot's.
  - **Vision service** -- the vision service's base URL and secret, shared by
    Guide's two modes. Each feature appends its own route (`/navigate`,
    `/guidance`) via `deriveServiceUrl()`. The deployed service answers a
    browser only from its own origin, so a page the robot serves fills in
    nothing and says Guide me and Robot view need the cloud-hosted page. Its
    Connect reads `/health` and says "Not the vision service" when the robot,
    the autopilot or the walks service answered. Record's own line, beside
    "Guide me to", says Ready only when the service last answered (it asks
    each time the tab opens); the header keeps the robot's status (3.399.E).
  - **System health** -- one line for the robot and the autopilot.
- **Share setup** -- a QR code encoding all of the above (URLs + secrets)
  so a second phone can be configured with no typing. Explicitly flagged
  in the UI: anyone who scans or photographs it gets the same access.
- **Engineering** -- the **Engineer mode** switch (3.132 Stage 2A; it was
  "show developer readouts", and keeps that setting): shows how the robot
  works inside -- policies, logs, raw readouts, drills, setup recipes,
  exact API call counts and the pan-speed meter -- in its engineers' words.
  Off (the default) is the everyday view, in plain words (section 3).
  Applies at once, no reload, and opens Advanced under Connection.
- **Debug / support** -- **Copy debug info** (3.399.D; also on Engineer
  mode's result line) copies one JSON block for a bug report: the twin's
  version (its `v/<VERSION>-<sha12>` prefix, or "unversioned" when the robot
  serves the page), both servers' health by the Settings check's verdict
  list with their version and revision, the robot's mode and the page's
  (standard or Engineer), the mission (outcome, reason, the policy that ran
  and the picker's, step, mission id, target, this mission's refusals), the
  last refusal, the autopilot's log (the last 50 lines this page collected;
  each status carries 20) and the browser's last 20 errors. Never an access
  code (every code the page holds is replaced by "[access code]"), a map or a
  picture (fields are picked one by one; a data URL or a long base64 run is
  removed), nor a host name or address: each server and the page are named
  only as "this machine", "local network" or "tunnel", and every URL in the
  text, errors included, loses its address, query and fragment. A bare
  address (an IP, a name with a port, a `.local` or tunnel name) becomes
  "[address]", and an `x-app-secret` header's value and any `secret=`,
  `code=`, `token=` or `key=` value are removed. A server that does not answer within 4 s is named under
  `timed_out` and the copy goes on without it. A second tap while it gathers
  does nothing. The panel says what is included before the tap. Where the
  browser allows, the clipboard is written in the tap itself; when it
  refuses, the text is shown in a box, selected, to copy by hand (a phone
  has no console).

All fields except the debug/onboarding flags persist in `localStorage`
(wrapped in try/catch -- private browsing can throw) so a re-opened PWA
doesn't start from a blank state.

**Endpoint mismatch notices.** Each of the three URL fields above shows a
note when the host it points at is not the host that served the page --
"Robot commands and frames go to **X**, not **Y**, which served this
page." It is not an error: a tunnel or a proxy is a legitimate reason for
them to differ, and local dev routinely splits the twin (:8000) from the
service (:8080), so the note says what will be called rather than
claiming anything is broken. `file://` and same-host are silent.

This exists because **that persistence is exactly the hazard**. A saved
URL outlives the page that saved it, so opening a second deployment on a
phone that has used the first leaves the new page calling the old
service. The first version covered only the vision field, because a 401
was the visible symptom -- and a 401 reads as a wrong secret rather than
a call to the wrong place. The brain field then sent a walk recorded on
one deployment to another deployment's volume, and the robot field can do
the same for the D-pad. One saved endpoint following someone between
deployments is the shape; which field it happens to be is incidental,
so all three are covered.

**Environment banner.** When the server that served the page reports a
non-empty `env_label` on `/health`, the twin renders a sticky
orange banner ("LAB ENVIRONMENT"), puts a coloured rule along the top of
the tab bar, and prefixes the browser tab title. The `/admin` console does
the same for itself. Three things worth knowing about how it decides:

- **The page asks the server that served it**, via a relative `/health`,
  rather than pattern-matching its own hostname -- a CloudFront domain can
  change, and the twin is also opened straight off an NLB, off localhost,
  and off a file server in tests. The one thing always true is that
  `robot/server.py` served this HTML.
- **Production sets no label, so nothing renders.** The same image is
  therefore safe in every environment, and a warning that is always on
  never gets the chance to become invisible.
- **It fails silent.** A page that cannot reach its own origin has bigger
  problems than a missing badge, so "no banner" is both the healthy
  production state and the safe failure state.

The label comes from an `ENV_LABEL` environment variable on
`robot/server.py` and `control/admin_server.py`, set by the `EnvLabel`
CloudFormation parameter (section 6). It is unauthenticated on purpose:
`/health` already is, and someone has to know which environment they are
looking at *before* typing a secret, which is precisely when the
confusion happens. The value is a label, not a credential.

---

## 5. Safety and failsafes (cross-cutting, not a tab)

Applies to every mode above that moves anything (D-pad, Remote brain,
Drive via brain, a tapped nav2 goal) -- Guide me and Robot view's
default/recording sub-modes move nothing, so none of this applies to
them.

| Guard | Where | Catches |
|---|---|---|
| **Safety veto** (`robot/safety.py`) | Every `/action` call, on the server | A move that would collide, regardless of who/what requested it |
| **Wheel-velocity vetting** (`SafetyController.vet_wheel_velocity()`) | `POST /wheels`, re-vetted every period of `robot/server.py`'s 20 Hz wheel loop | Forward or reverse speed toward something inside `min_distance_cm` (zeroed; ahead is the path cone plus the swept corridor, astern the rear cone plus the corridor); rotation is scaled down only when a pivot would swing the chassis into something (`pivot_scale()`, 3.19), so turning away from a wall is always allowed |
| **nav2 `collision_monitor`** | The ROS container, between `twist_mux` and the wheels (`WORLD_MODE=ros` / `drive: ros` only) | A nav2 command approaching an obstacle -- slowed on approach, then still vetted by `robot/safety.py`, which runs last (`PLAN-ros-alignment.md` 3.15) |
| **B3.1 watchdog** | `robot/server.py`, async polling loop | Motors left running because the client (any client) went quiet past `watchdog_timeout_s` (1.0 s in `config/robot.yaml`) |
| **B3.2 vision guard** | `control/mission_runner.py`'s `_guarded_vision` | A vision call that times out or fails repeatedly (timeout + `max_vision_failures` budget) |
| **B3.3 dead-man** | `control/brain_server.py`'s `mission_loop` | A tick that starts and never returns -- the watchdog can't see this; a brain that's alive but stuck |
| **T1 stall** (teleop only) | `TeleopRobot.get_camera_frame()` | No fresh frame pushed within `stall_timeout_s` -- surfaces through B3.3's catch-all, no new handling needed |

The last four end the same way: the robot is told to stop. (The first
three refuse or reduce one command and leave the rest alone.) B3.2/B3.3 are the
two that can't be triggered by pressing anything on real hardware, which
is why `control/drills.py`'s fault picker exists in the Sim tab -- and
why the live phone walk in section 1.2.c is the closest thing to
provoking them for real without a drill.

### 5.0 The battery banner (3.137.B)

The robot server owns the pack's reading and the battery ladder
(`robot/battery_ladder.py`, `PLAN-ros-alignment.md` 3.137); the twin shows
its level at the top of every tab, from `GET /battery`, read every 5 s
(every second once at Reserve):

* **Battery low: charge it soon** -- "A new search can't start until
  it's charged." A Start tapped then is refused, and the toast says the
  battery is low (or, for a low reading being checked again at rest, to try
  again in a moment).
* **Battery reserve: shutting down in N s** -- the countdown to the robot's
  own power-off; the autopilot has stopped, and a person can still drive
  slowly with the D-pad to the charger.
* **Powered off: unplug the battery** -- the robot's last word. It stays
  on screen after the robot stops answering, and after a reload, until the
  same robot answers again with a settled reading at another level.

Engineer mode adds the volts, the levels and, at Power-off, why and the
shutdown steps. Screenshots: `docs/evaluations/battery-3137B-*-live-2026-11-02.png`.

**Shut down (3.170).** The Rover's power button cuts the Jetson with no clean
shutdown, so Settings has a **Shut down** button that needs only the robot, not
the brain. It asks first, naming any search it would end. Then the banner says
how far it got, on every tab and across a reload:

* **Don't switch the Rover off yet** -- it is stopping and saving, or its
  computer is powering off. The page keeps checking (every second).
* **Almost off: wait N s** -- the robot's computer has stopped answering, as
  expected; the page gives it `settle_s` more.
* **The robot's computer is off. Now switch off the Rover** -- it finished and
  stayed quiet. The phone cannot see the power, and a lost connection looks the
  same, so the light on the robot's computer has the last word.

On the board this needs 3.137.C: its stack runs in simulator mode, whose
power-off was the stub until `picar-stack.service` set a real `systemctl
poweroff` (allowed to the stack's user alone by a polkit rule).
* **Can't tell if the robot has shut down** -- the connection dropped before the
  power-off began.
* **The robot couldn't power itself off** -- it stopped and saved its work, but
  it is still on, and the button is a hard cut.
* **Stopped. Now press the power button** -- this robot can't switch its own
  power off (the simulator, or the board running in simulator mode), so it is
  still on; it has stopped and saved its work.
* **The robot has stopped answering** -- after that, once it goes quiet (two
  missed reads): most likely off, and the light has the last word (3.232).

A connected robot that stops answering reads **Not answering** in the header
and in Settings, with when it last answered, until it answers again (3.232).

The route refuses without the robot's access code; a robot with no access code
set refuses it outright wherever it could really power off.

### 5.1 The vision proximity veto -- deleted

`brain/agent.py` once had a `vision_proximity_veto` that stopped a
`FORWARD` when the model's `distance_estimate` said `within_one_step`, on
a backend with no distance sensor. Nothing outside the tests could turn
it on, and the model's distance claims are uncalibrated, so it was
deleted (`PLAN-ros-alignment.md` 3.64, the user, 2026-10-09). The lidar is
the obstacle sensor; on `ReplayRobot` and `TeleopRobot` nothing stops a
`FORWARD` but the person driving.

## 6. Deployment -- what runs in AWS, and what runs on a laptop

*Rewritten 2026-09-28. This section described an ECS / NLB / ALB layout
until then; those stacks were deleted on 2026-09-05 -- see 6.1.*

Two CloudFormation stacks are live: **`serverless`**
(`cloudformation/serverless.yaml`) and **`recordings-s3`**
(`cloudformation/recordings-s3.yaml`, the walks bucket). There is no VPC,
no load balancer and no container in AWS. **The robot server and the brain
are not deployed at all**: they run on a laptop (the brain's real home is
the Pi, B5) and the deployed page reaches them through a tunnel.

```
   phone browser
     |                          \
     | https://<dist>.cloudfront.net     \  https://<ngrok domain>
     v                                     v
  CloudFront distribution            ngrok (one static domain)
   |-- default: S3 static bucket          |
   |     index.html, app.js, manifest,    v
   |     icons, /admin, /metrics     service/tunnel/proxy.py (laptop)
   |                                   |-- /brain/* -> control/brain_server.py :8001
   '-- /analyze /describe /navigate    '-- else    -> robot/server.py :8000
       /navigate/* /guidance /health
       /stats /metrics/* /recording/*
             |
       API Gateway HTTP API (credentials-role integrations)
             |-- vision Lambda  (service/vision_analyze/app.py) -> Amazon Bedrock
             '-- walks Lambda   (control/admin_server.py + recording routes)
                                  -> S3 walks bucket (recordings-s3)
```

| Piece | Code | Deployed by |
|---|---|---|
| The twin's files and the `/admin` / `/metrics` consoles | `web-twin/`, `control/admin.html`, `control/metrics.html` | `bash service/static/sync.sh <static-bucket> <distribution-id>`, uploading exactly `service/static/assets.json`; both values are outputs of the `vision-picar-serverless` stack |
| Vision (`/analyze`, `/describe`, `/navigate`, `/navigate/models`, `/guidance`, `/health`) | `service/vision_analyze/`, wrapped by `service/lambda/vision_handler.py` | `service/lambda/build.sh`, then the `serverless` stack |
| Walks (`/recording/*`, `/stats`, `/metrics/*`; the Lab console's Evaluations tab reads `/recording/evaluations*`, 3.330) | `control/admin_server.py`, `control/recording_routes.py`, `control/walk_store.py`, `control/evaluation_shelf.py`, wrapped by `service/lambda/walks_handler.py` | same |
| Robot server and brain | `robot/server.py`, `control/brain_server.py` | not deployed: `bash service/tunnel/run.sh`, then `ngrok start picar` |

**Why the functions sit behind API Gateway rather than a Function URL:**
on this account Lambda resource-based policies do not grant invocation, so
the gateway invokes with an assumed credentials role. `serverless.yaml`'s
header and `PLAN-aws-cost-redesign.md` section 6 have the measurement --
read them before "simplifying" it.

**Why CloudFront:** `getUserMedia` (Guide me and every live-camera Robot
view sub-mode) requires a secure context, and the default
`*.cloudfront.net` domain gives HTTPS with no certificate to manage. The
tunnel is HTTPS for the same reason: an HTTPS page may not call an
`http://` robot.

**The tunnel** (`service/tunnel/`, `CLAUDE.md` section 6 has the traps):
one ngrok domain serves both local processes, split by path, because the
free plan allows one endpoint per domain. Settings then wants
`https://<domain>` for the robot and `https://<domain>/brain` for the brain.
`run.sh` sets `APP_SHARED_SECRET` from `~/.vision-picar-local-secrets`,
which matters: the tunnel puts both servers on the public internet. The
twin sends `ngrok-skip-browser-warning` to ngrok hostnames only, or ngrok's
free tier answers `fetch()` with an HTML interstitial.

**Parity check.** A `web-twin/` change is not shipped until it is synced.
Wait for `sync.sh`'s invalidation to complete. Since 3.310 the twin is
published under `v/<VERSION>-<sha12>/` and the root page points at it with
a `<base>`: `curl -s https://<dist>/ | grep '<base href'` names this
commit's prefix, then
`curl -s https://<dist>/<prefix>/app.js | diff - <(git show HEAD:web-twin/app.js)`,
and the same for every `js/<name>.js` (a module that fails to load stops
the whole page). The root `/app.js` is a pre-3.310 leftover, kept for pages
open across that switch: it no longer changes, so do not compare it.

**Secrets:** three, never assumed to match. `VisionSharedSecret` and
`WalksSharedSecret` are `serverless` stack parameters (deliberately
different: deleting walks is a different privilege from asking the model a
question); the local robot and brain share `LOCAL_SECRET`. In the twin's
Settings they are `visionSecret`, `brainSecret` and `serverSecret`. (Keeping
the robot's and brain's secrets separate in the page was a bug fixed live
during teleop testing: the twin had been sending the robot's secret as the
brain's too, which 401s the instant they differ.) `EnvLabel` is a
`serverless` stack parameter too, becoming `ENV_LABEL` on both functions.

**Models called, per route** (`service/vision_analyze/vision_core.py`):
`/analyze` and `/describe` -> Claude Opus 5.5 since 3.382 (`BEDROCK_ANALYZE_MODEL_ID`, `BEDROCK_MODEL_ID`; Sonnet 4.5 before, which Bedrock now refuses); `/navigate`
-> **Claude Opus 5.5** by default since 3.382 (`BEDROCK_NAVIGATE_MODEL_ID`,
and the stack's `NavigateModelId` parameter, which must be kept in step with
the code default), with any model on the allow-list selectable per request
from the picker, Opus 4.5 included as the previous default; `/guidance` ->
Claude Opus 5.5 too (`BEDROCK_GUIDANCE_MODEL_ID`; Amazon Nova Lite until
3.382). Both send effort `low`. The user moved both on 2026-12-15, when AWS
listed Opus 4.5 as legacy; Opus 4.5 had been chosen for `/navigate` by
replaying one walk through every invokable model (`docs/archive/CLAUDE-2026-10-06.md`).

### 6.1 History: the ECS layout (deleted 2026-09-05)

Until 2026-09-05 everything ran on ECS Fargate behind one NLB, one internal
ALB and one CloudFront distribution, with path-based `ListenerRule`s
(`service.yaml`, `twin.yaml`, `brain.yaml`, `admin.yaml`,
`teleop-robot.yaml`, `teleop-brain.yaml`, walks on EFS via
`recordings.yaml`). `PLAN-aws-cost-redesign.md` has why it went (~$159/month
of fixed cost, most of it the VPC) and what replaced it. The templates are
still in `cloudformation/` and describe nothing that is running; this
section's previous text, including the `EnvLabel` stack-drift note, is in
`git log -p -- FEATURES.md`.


---

## 7. Where to look next

- **`PLAN-ar-guidance.md`** -- Guide me's full build history: every
  redesign, bug, and UX decision, in order, with dates.
- **`PLAN-teleop-robot.md`** -- Robot view's "Drive via brain" build
  history, including the two real bugs found and fixed against the live
  AWS deployment on 2026-08-28.
- **`AGENT-HARNESS.md`** -- the mission tick's internals: seams,
  concurrency model, status contract, invariants. Read before changing
  anything in `control/`.
- **`CLAUDE.md`** section 7 -- the phase -> UI-action -> expected-result
  table this doc's Guide/Sim sections expand on.
