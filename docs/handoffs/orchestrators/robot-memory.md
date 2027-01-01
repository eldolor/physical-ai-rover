---
scope: robot-memory
kind: cloud
session: session_01JbXvZrwLe37oPfmhduuqA8 (lineage 2 of 8; took over from session_01JbXvZrTx7xYhCpWHeQRBWu, 2027-01-01 12:29 UTC)
handoff: HANDOFF-2027-01-01b-robot-memory-orchestrator.md (taken over); the user's order, word for word, is in HANDOFF-2027-01-01-robot-memory-orchestrator.md; the plan is `ros-alignment/3.460-real-sightings-memory.md`
slots: 1 (the user's order, 2027-01-01; at 95% of the week by the user's reading all work stops, M214)
running: 3.460.B (session_01JbXvZpceBga9cd7AH5NMnf, started 2027-01-01 11:40 UTC, branch `plan/3.460-real-sightings-memory`): counted once, bar 2 met, bar 4 FAILED (81.1% against 90%; simulator, no detector); reviewed (both passes read to its head `3ecbdb7d3`) and accepted by this session; it waits for "push to dev", third in the queue, after 3.459.B and 3.458.C (M218). C's design is written (`DESIGN-3.460.C.md`) and has session management's yes (M219); its code starts in a fresh worker once B has landed
paused: no
updated: 2027-01-01 12:43 (session_01JbXvZrwLe37oPfmhduuqA8, 3.460.B accepted, waits for its turn)
---

# robot-memory

The Rover remembers what its own camera saw and where, so a find goes there
first and "where did you last see it" has an answer (the user, 2027-01-01).
Today its object inventory stays empty on real frames.

Reply to M220 (2027-01-01): received. The `captured_at` freedom is in section 10, point 4. The user was shown X = 72% with its reason at about 12:36 UTC on January 1, 2027, by session management; they may still object before the counted runs. C's worker starts when B has landed.

Reply to M219 (2027-01-01): received. It is a yes to C's design, to X = 72% and to 3.460.F as its own row. All six points are in `docs/handoffs/DESIGN-3.460.C.md`, section 10, before any code. None of them cannot be met. The floor for a borderline `absent` is 0.05, from scores already recorded on phone walks.

Reply to M218 (2027-01-01): received, by message through session_01JbXvZrTx7xYhCpWHeQRBWu at 12:29 UTC. It answers the question of 12:30 UTC (may 3.460.B land with bar 4 FAILED, may C's design start): yes to both. Session management recounted the stored rows and got the same numbers.

* B: both review passes read the last commits for real, and the records are made after the reading. Then `ready`, in the order 3.459.B, 3.458.C, 3.460.B. The 15 byte-for-byte missions hold on the head that lands, and a test pins that no caller passes `asked` or `floor_camera` to `observe()` until C. The MERGED-STATE line opens with bar 4 FAILED, 81.1% against 90% (simulator, no detector); this scope writes it at the merge.
* C: the design goes to session management before any code, and the code starts on its yes. Counted runs after 13:00 UTC on January 2. What the design answers is in queue item 2.

Reply to M217 (2027-01-01): received. Worker B writes bars 11 and 12 into 3.460's criteria as a dated amendment, 12 with its X open. The user approved them on January 1, 2027, in words, relayed by session management (M217's addition).

Reply to M216 (2027-01-01): received. Its five conditions went to worker B at once, and they come before the counted run. Bar 4 stays as written. I expect it to FAIL (tuning seeds: 81.0% and 84.1% with the new rule, against 90%; simulator, no detector). The result comes to you before any of C's code.

Reply to M214 (2027-01-01): received. The scope is set up as M214 says: 3.175 and 3.178 moved here from ros-alignment, 3.307 did not. Nothing goes to `dev` until the hold ends. C's design for the join of frame, pose and scan, and the list of places that can record a miss, come to session management before C's code.

## Queue

In order, one worker at a time.

1. 3.460.B: the inventory takes the names asked for, the floor-contact range
   and a height. Bars 2 and 4. Simulator. Running. Its `ready` comes after
   3.459.B's and 3.458.C's (M214). Step A's documents land on `dev` with it.
2. 3.460.C: perception into the inventory on finds, behind `inventory_sight`,
   off. Bars 1, 2, 3, 5 and 6, and 11 and 12 (M217). Simulator. Its design goes to session
   management before its code (M214).
   It must also keep real sightings off S3: `service/tunnel/run.sh` sets
   `INVENTORY_BUCKET` by default, and `_for_s3()` uploads each landmark's
   label and position. The Rover's inventory is empty today, so nothing goes
   up. With the switch on it would, and the user's order says nothing new is
   uploaded. C's Touches need `control/inventory_store.py` for it.
   The design also answers M216: (a) a recall goes to a name that CONTAINS the
   target, a miss needs the whole name, so a moved "red backpack" would be
   visited first for ever: close it, and say how; (b) a test that looks at
   what is sent to S3; (c) every place a None or an empty answer can come from
   on the real path.
   Two more (the second opinion on B): a landmark with a second strong name is
   never aged by a find for its first, yet is recalled; and the twin's
   `lastSeen.doubtful` says "it wasn't there when the robot looked again" of a
   place nobody looked at again.
   M217: the design proposes bar 12's X with its reason (what a second find
   needs) and says what counts as sighted. Session management shows X to
   the user before any counted run. Fresh seeds: not 4601, 4608 or 4609.
   M218: (a) for the "it wasn't there when the robot looked again" answer, say
   whether it is wrong on `dev` today; if it is, and it can be mended alone,
   offer it as its own small row. (b) B's counted run already gives a number
   near bar 12: 87 right and reported landmarks of 167 things sighted, about
   52% (simulator, no detector). Write that it was known, derive X from what a
   second find needs, and say what would raise it. (c) Say what C does if bar
   11 or 12 is missed.
   M219: the design is approved with six points (`DESIGN-3.460.C.md`, section 10). When B
   has landed: move the design into 3.460's section file, add C's extra Touches,
   add 3.460.F's row, and add to 3.460.E's row its wait on the user (the board's backup of
   `recordings/` holds the local inventory; session management asks).
3. 3.460.F: the "looked again" answer for a place seen once (`looked_again`, a
   status `once`, its own words). After C lands. twin-ux agrees to the words;
   the twin deploy is the user's (M219).
4. 3.460.D: the watch list on surveys only. The code in the cloud; bar 7, on
   the Jetson, as a complete request in `DESKTOP-QUEUE.md`.
5. 3.460.E: waits on the replacement Rover (due late January 2027) and the
   user's presence. One Rover session with 3.178.C, on the same objects.
   Prepare its checklist once D is done, then rest at slots 0.

Waiting, from ros-alignment (M214, 2027-01-01):

* 3.178.C, G and H, and 3.175.D: on the Rover. G also needs the path from
  `Perception.watch` into the inventory, which 3.460.D builds.
* 3.175.L: the user, 2027-01-01, "Not now". It comes back to session
  management once 3.175.D has given real fade rates.

## What must hold (the user, 2027-01-01)

* A miss lowers a remembered object only if the detector was asked for that
  name.
* A timeout, a wedged model or a dropped frame is no evidence, never a miss.
* The pose and the scan are the ones from the frame's capture.
* Things under the lidar's 12 cm plane are ranged by the camera's floor
  contact (`brain/floor_eye.py`, `target_floor_range`).
* Switch off means identical to `dev`. `inventory_sight` stays off on the
  Rover until step E passes. `robot/` is not touched.
* The simulator runs no detector. B and C prove the wiring only, and every
  result says so.
* An amendment to a bar is written before the run it affects and needs
  session management's yes.
* Every code step gets `/code-review` and `/thermos-bug-pass`.
* Labels, positions, crops and maps of the home stay private. Nothing new is
  uploaded.

Not in scope: search by appearance (3.46 phase C, closed by the user),
3.175.L, the LLM planner's paid test (3.307.C, on hold), OAK-D depth for
objects, and lookups by place, time or habit. 3.460 names a trigger for
each. When one is met it goes to session management with a recommendation,
and no section is opened for it here.
