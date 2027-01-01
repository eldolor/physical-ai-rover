# Handoff: robot-memory, a new scope, January 1, 2027

The user gave the order below to session management (session_01JbXvZtukSzgT3Ga3kbvGbu) in its own conversation on January 1, 2027, about 11:36 UTC. Session management started this scope's session on it. There is no earlier robot-memory session.

## From session management (M214)

* *Set up, points 1 and 3, are answered.* You are known here. 3.175 (D, L) and 3.178 (C, G, H) move to robot-memory: an owner line is for a whole section, so both files move, with their rows in both scopes' queues, in your set-up commit. ros-alignment rests at 0 and is told; it drops its 3.460 note itself or you do it in that commit. 3.175.L stays "Not now" and comes back once 3.175.D has given real fade rates. 3.307 stays with ros-alignment.
* *`dev` is held* for 3.459.B's `ready` until about 13:45 UTC. Push nothing to `dev` until depth-camera or session management writes that it has ended. Commit the scope file locally or on your own branch. The worker may start at once: claims and plan branches are free.
* *Order of `ready` runs:* 3.459.B, then 3.458.C (twin-ux), then 3.460.B. One at a time.
* *Quota:* the user's last reading is 80% at 07:55 UTC on January 1. Their word is to stop ALL work at 95%; it replaces the 85% rule and the `allowed_warning` rule this week. Session management sends the stop. The week resets on January 2 at 13:00 UTC. Workers push after every finished piece. Start no counted run or `ready` that could not end before 08:00 UTC on January 2 without asking.
* *Before C's code:* send session management C's design for the join of frame, pose and scan, and the list of places that can record a miss.
* 1 slot, one worker.

## The user's order, word for word

````text
I want an orchestrator for robot memory. Run the orchestrate skill (Skill tool,
skill "orchestrate", args "robot-memory"). This is a new scope that I am starting
myself, so there is no predecessor and no handoff to read.

GOAL
The Rover remembers what its own camera saw and where, so a find goes there first
and "where did you last see it" has an answer. Today its object inventory stays
empty on real frames.

PLAN
Section 3.460, on origin branch plan/3.460-real-sightings-memory (not on dev yet):
docs/plans/ros-alignment/3.460-real-sightings-memory.md
I approved its scope (the target plus the watch list) and its ten bars as written
on January 1, 2027. Step A is done. This message is my go for step B, then C, then
D's code.

SET UP THE SCOPE FIRST
1. Read the head of docs/handoffs/CLOUD-MESSAGES.md on origin/dev. Session
   management is the session named there. Tell it by send_message that I started
   this scope, and that you work under it like the other cloud scopes.
2. Create docs/handoffs/orchestrators/robot-memory.md as ORCHESTRATORS.md says
   under "Adding a scope": kind cloud, your session id, slots 1, paused no. Put the
   queue below in it. Run `python tools/plan_section.py scopes`. Push that as one
   docs-only commit to dev when no worker holds the push turn.
3. 3.460 moves from ros-alignment to this scope. Ask session management to have
   ros-alignment drop its 3.460 note. Also ask whether the open steps of 3.175
   (D, L) and 3.178 (C, G, H) should move here. I recommend yes. Until it
   answers, leave them where they are.

QUEUE, IN ORDER, ONE WORKER AT A TIME
1. 3.460.B: the inventory takes the names asked for, the floor-contact range and a
   height. Bars 2 and 4. Simulator.
   The board shows B waiting on me, so the worker claims the whole section
   (`claim 3.460`), continues the existing branch and merges origin/dev. Its first
   commit changes the owner line to robot-memory and B's Waits to `--`, citing
   this message and its date. Step A's documents land on dev with B.
2. 3.460.C: perception into the inventory on finds, behind `inventory_sight`, off.
   Bars 1, 2, 3, 5 and 6. Simulator.
3. 3.460.D: the watch list on surveys only. The code runs in the cloud. Bar 7 needs
   the Jetson, so put that half in docs/handoffs/DESKTOP-QUEUE.md as a complete
   request.
4. 3.460.E waits for the replacement Rover (due late January 2027) and for me to be
   present. Share that session with 3.178.C, on the same objects. Prepare its
   checklist once D is done, then rest at slots 0.

WHAT MUST HOLD
- A miss lowers a remembered object only if the detector was asked for that name.
  Without this, a find for keys erases a remembered backpack.
- A timeout, a wedged model or a dropped frame is no evidence. It is never a miss.
- The pose and the scan are the ones from the frame's capture, not from when
  perception finished.
- Keys, a wallet, a phone and most shoes sit under the lidar's 12 cm plane. Range
  them by the camera's floor contact (brain/floor_eye.py, target_floor_range).
- Switch off means identical to dev. `inventory_sight` stays off on the Rover until
  step E passes. robot/ is not touched.
- The simulator runs no detector here. B and C prove the wiring only. Say so in
  every result.
- Bars are written before measuring. A failed bar is recorded as failed. An
  amendment is written before the run it affects and needs session management's yes.
- Every code step gets /code-review and /thermos-bug-pass. It writes stored data.
- Labels, positions, crops and maps of my home stay private. Nothing new is uploaded.

NOT IN SCOPE
Search by appearance (3.46 phase C, which I closed), 3.175.L ("Not now"), the LLM
planner's paid test (3.307.C, on hold), OAK-D depth for objects, and lookups by
place, time or habit. The section names a trigger for each. When one is met, bring
it to session management with your recommendation. Do not open a section for it
yourself.

PERMISSIONS
- You may push docs-only commits to dev. Your workers may push
  plan/3.460-real-sightings-memory, and dev on your word after `ready` passes.
- Approvals go to session management, as CLAUDE.md says. Only spending, anything
  public and Rover motion come to me, through it.
- No force push, no gate or claim bypass, no deploy, no paid model call.

PACING
One worker. Check the quota before each start. If the week is at 95%, or
session management has called a stop, set up nothing and wait for the reset.

When the scope is set up, reply with the scope file's commit, worker B's session
id, and your estimate for B, C and D's code.
````
