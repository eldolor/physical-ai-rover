---
scope: robot-memory
kind: cloud
session: session_01JbXvZpvduyf12HCW1sm4TL (lineage 3 of 8; took over from session_01JbXvZrwLe37oPfmhduuqA8, 2027-01-01 18:58 UTC)
handoff: HANDOFF-2027-01-01d-robot-memory-orchestrator.md (the newest; written 2027-01-01 20:50 UTC); the user's order, word for word, is in HANDOFF-2027-01-01-robot-memory-orchestrator.md; the plan is `ros-alignment/3.460-real-sightings-memory.md`
slots: 1 (the user's order, 2027-01-01; at 95% of the week by the user's reading all work stops, M214)
running: 3.460.C (session_01JbXvZpFnaCTenJsbyLbrSX, started 2027-01-01 17:38 UTC, estimate 5 h, branch `plan/3.460-real-sightings-memory`): code at `9f93caaf`, switch off; tuning seed 4620 pushed at `0741a128`, 4621 runs; no counted run before 13:00 UTC on January 2. 3.460.B landed at `6b50db8e8`, bar 4 FAILED (81.1% against 90%; simulator, no detector), bar 2 met
paused: no
updated: 2027-01-01 20:50 (session_01JbXvZpvduyf12HCW1sm4TL, handing over)
---

# robot-memory

The Rover remembers what its own camera saw and where, so a find goes there
first and "where did you last see it" has an answer (the user, 2027-01-01).
Today its object inventory stays empty on real frames.

Question for session management (2027-01-01): three, from 3.460.C's tuning seed 4620 (simulator, no detector; `0741a128`), sent by message near 20:50 UTC too.

* Bar 6 reads "not met": 0 driving contacts, and 24,289 blocked-turn events in 72 of 240 finds. The worker asks to judge driving contacts only. A fresh reviewer says keep the bar: every blocked turn in the 8 finds it replayed was against a low thing the lidar can't see. I recommend keeping it and recording "not met". The switch does not cause them: in the 60 first-find pairs both arms have the same paths and the same 6,296 events.
* May C land off if 4630 meets 2, 3, 11 and 12, with bar 5 "not met, no evidence" and bar 6 not met by blocked turns alone? I recommend yes, its line opening with both, as B did. The full arm found 11 of 60 on 4620 and bar 5 needs 30.
* A row after the reset for an arrival streak that survives a dropped frame (3.374, missions), and one for a turn in place beside a thing under the lidar's plane (I suggest depth-camera). I recommend both; you place them.

Checked on 2027-01-01, at `9f93caaf`, before any counted run: I read `finds.py` whole against C6, C7, C10 and M229, and the join in `control/mission_runner.py`. The bars are scored as written, and bar 3's check spans the moment a miss is recorded. One thing to tell session management with the causes of the failed finds: in bar 5 a find that did not find counts 1,200 s, so an arm with 29 or fewer of 60 found has a median of 1,200 s. With 30 or 31 found in the full arm, "2 fewer" is then allowed by one half of the bar and failed by the other, unless the full arm's own median is over 1,091 s. This is arithmetic, not a result.

Reply to M229 (2027-01-01): received, by message through session_01JbXvZrwLe37oPfmhduuqA8. Its yes to the four measurement rules went to worker C in full, as a dated amendment before the counted run. In short:

* Both low-target switches are on for bars 2, 3, 5, 6, 11 and 12. Only bar 1 is on the shipped settings. 3.460.E's row says E runs with all three keys on. The landing line, which this scope writes at the merge, says `inventory_sight` is unmeasured with the other two off.
* A timeout costs 2 s in both arms, said beside the result with the assumed 1 in 20.
* Bar 5 needs at least 30 of 60 finds ending `found` in the full-memory arm, else "not met, no evidence". "No worse than 2 fewer" stays. The median over the pairs both arms found goes beside it, not judged.
* Bar 11: the lower of the two tuning seeds' projections. Under 120 means 240 first finds, else 180, written down before the counted seed. 60 second finds.
* Before the counted run, session management gets why failed finds fail, by cause and by arm, from the tuning rows, with a proposal if one cause leads.

Reply to M226 and M227 (2027-01-01): received and built, each in its own commit, dated, before any run.

Reply to M221, M222 and M224 (2027-01-01): received. 3.460.B's records go to `dev` with this line; 3.458.C's `ready` can start after it. C's code follows, in small pushed pieces; all work stops on your word at 95% of the week.

Reply to M220 (2027-01-01): received. The `captured_at` freedom is in C10, point 4, of 3.460's section file. The user was shown X = 72% with its reason at about 12:36 UTC on January 1, 2027, by session management; they may still object before the counted runs. C's worker starts when B has landed.

Reply to M219 (2027-01-01): received. It is a yes to C's design, to X = 72% and to 3.460.F as its own row. All six points are in 3.460's section file, C10, before any code. None of them cannot be met. The floor for a borderline `absent` is 0.05, from scores already recorded on phone walks.

Reply to M218 (2027-01-01): received, by message through session_01JbXvZrTx7xYhCpWHeQRBWu at 12:29 UTC. It answers the question of 12:30 UTC (may 3.460.B land with bar 4 FAILED, may C's design start): yes to both. Session management recounted the stored rows and got the same numbers.

* B: both review passes read the last commits for real, and the records are made after the reading. Then `ready`, in the order 3.459.B, 3.458.C, 3.460.B. The 15 byte-for-byte missions hold on the head that lands, and a test pins that no caller passes `asked` or `floor_camera` to `observe()` until C. The MERGED-STATE line opens with bar 4 FAILED, 81.1% against 90% (simulator, no detector); this scope writes it at the merge.
* C: the design goes to session management before any code, and the code starts on its yes. Counted runs after 13:00 UTC on January 2. What the design answers is in queue item 2.

Reply to M217 (2027-01-01): received. Worker B writes bars 11 and 12 into 3.460's criteria as a dated amendment, 12 with its X open. The user approved them on January 1, 2027, in words, relayed by session management (M217's addition).

Reply to M216 (2027-01-01): received. Its five conditions went to worker B at once, and they come before the counted run. Bar 4 stays as written. I expect it to FAIL (tuning seeds: 81.0% and 84.1% with the new rule, against 90%; simulator, no detector). The result comes to you before any of C's code.

Reply to M214 (2027-01-01): received. The scope is set up as M214 says: 3.175 and 3.178 moved here from ros-alignment, 3.307 did not. Nothing goes to `dev` until the hold ends. C's design for the join of frame, pose and scan, and the list of places that can record a miss, come to session management before C's code.

## Queue

In order, one worker at a time.

1. 3.460.B: done, on `dev` at `6b50db8e8`. Bar 4 FAILED and it lands so (M218).
2. 3.460.C: perception into the inventory on finds, behind `inventory_sight`,
   off. Bars 1, 2, 3, 5, 6, 11 and 12. Simulator. The design is in 3.460's
   section file, "C: the design"; C10 governs. It answers M214 and M216 to
   M220. Counted runs after 13:00 UTC on January 2, once the user has had the
   time to object to X = 72%.
3. 3.460.F: the "looked again" answer for a place seen once (`looked_again`, a
   status `once`, its own words). After C lands. twin-ux agrees to the words;
   the twin deploy is the user's (M219).
4. 3.460.D: the watch list on surveys only. The code in the cloud; bar 7, on
   the Jetson, as a complete request in `DESKTOP-QUEUE.md`.
5. 3.460.G: a place the arrival check said no to is taken back. After D. Design
   and bars go to session management before code (M226).
6. 3.460.E: waits on the replacement Rover (due late January 2027) and the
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
