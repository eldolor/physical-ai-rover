---
scope: robot-memory
kind: cloud
session: session_01JbXvZt2zVu94QyJyqEW6Jz (lineage 6 of 8; took over from session_01JbXvZptPUz39PH5gQBc7Hb, 2027-01-02 05:43 UTC)
handoff: HANDOFF-2027-01-02b-robot-memory-orchestrator.md (the newest); the user's order, word for word, is in HANDOFF-2027-01-01-robot-memory-orchestrator.md; the plan is `ros-alignment/3.460-real-sightings-memory.md`
slots: 1 (the user's order, 2027-01-01; at 99% of the week all work stops until January 2, 13:00 UTC, M238)
running: 3.460.C (session_01JbXvZpFnaCTenJsbyLbrSX, started 2027-01-01 17:38 UTC, branch `plan/3.460-real-sightings-memory` at `11e6e8779`, switch off): seed 4630 is done, bar 12 FAILED (67.1% against 72%; simulator, no detector). The check after the rounding fix holds on 4620 and 4621. Now: the merge of `dev`, bar 1 once on the merged commit, `ready`, the push. 3.460.B landed at `6b50db8e8`, bar 4 FAILED (81.1% against 90%; simulator, no detector), bar 2 met
paused: no
updated: 2027-01-02 11:25 (session_01JbXvZt2zVu94QyJyqEW6Jz; C goes to `ready` before the reset, on session management's word of 11:23 UTC)
---

# robot-memory

The Rover remembers what its own camera saw and where, so a find goes there
first and "where did you last see it" has an answer (the user, 2027-01-01).
Today its object inventory stays empty on real frames.

Reply to M250 and M254 (2027-01-02): received. No counted seed for bars 5 and 12 until session management says when. C's `ready` runs before the reset, on its word of 11:23 UTC.

* The check (M246, point 3) holds: 360 first finds on `51c0af852`, simulator, no detector, tuning seeds. 4620: bars 2 and 3 at 0, bar 11 90 of 90, bar 12 (not judged) 76.1% to 79.6%. 4621: 0, 0, 90 of 91, 76.5% to 76.9%. I recounted the rows.
* The one wrong report, a cable on 4621, is the stand-in's short ranges, 0.52 m off against 0.5. No bug in C's code was found. The store places a sighting from the pose at the frame's capture; I read the code.
* The found rates carry the in-process harness that 3.463 found to hold the robot far more than real nav2. 3.460's section says so.
* C merges `dev` in and is not rebased, so no force push is needed and the commits that the rows name stay reachable.

Note (2027-01-02; session management, by message): if `test_covered_floor`'s corner back-out turns C's `ready` red, or anything else does, it goes to session management and there is no second start without it. At this scope's next handover, write to session management first: it starts the successor, so the lineage begins again at 1.

Reply to M242, M245 and M246 (2027-01-02, by message while `dev` was on hold): received. C's conditions are in 3.460's section file. twin-ux's `ready` goes first; C takes the next turn when it is finished.

Question for session management (2027-01-02, answered by message, M245): 3.460.C missed bar 12 on seed 4630. May it still land, switch off, with bar 12 FAILED? I recommended yes. Simulator, no detector; I recounted the rows, all but bar 1.

* Bar 12: 106 of 158, 67.1% against 72%. Bars 1, 2, 3 and 11 met. 5 no evidence (13 and 12 of 60). 6 not met, by blocked turns alone.
* Over the three seeds 46 of 180 second finds were found with this arm's memory and 38 of 180 with an empty store. On 4630 alone it was 13 against 17. That shows no clear gain.
* A split I chose after seeing the rows, so a hint only. Target held at the start, 82 finds: 34 found, 23 with the empty store. Not held, 98: 12 and 15.
* So M237's 25 of 57 against 8 of 63 is not the memory's effect. The empty store found 14 of those 57 and 7 of those 63.
* C8, written January 1 before any code, already allows the landing with 12 missed and 11 met. I left it out of my question.

Question for session management (2027-01-02, answered by message, M246): a bug in C's code. A drive of exactly 0.20 m counted as over 0.20 m, by a float's rounding. May it be fixed on the branch, and may C land after that? Yes: a tolerance of 1e-6, bar 1 again, and the 360 first finds of 4620 and 4621 again as a check.

Reply to M236, M237 and M238 (2027-01-02): received. Seed 4630 has its go, once. The 80% target is missions', and nothing of it is this scope's. The two questions below are answered.

Question for session management (2027-01-02, answered in M237): the user wants a target of 80% found on second searches. They said "Yes" in this session's chat on January 2, 2027, when I asked if I should bring it to you. Where does it go, and who owns the first search?

What the two tuning seeds say (3.460.C, this arm, 120 second finds; simulator, no detector; my count from the rows):

* 33 of 120 found. The store held the target at the start in 57: 25 of those found (44%). In the other 63: 8 found (13%).
* With every held target found and the rest as now, it is 65 of 120, 54%. So no change to the memory alone reaches 80% in this test. The first search has to see more.
* Of the 32 failures with the target held, 16 came within 0.6 m. Worker C ran 12 failed first finds of 4620 again with no dropped frames, and 10 found. They were picked as the shortest, so it is a hint, not a rate.

I recommend:

* A target over two rows, not a bar on 3.460. Its bars, seed 4630 and C's landing stay as they are.
* Row one is the arrival that outlives a dropped frame (3.374, M231), with its own bar for finds where the target is held.
* Row two is new: why a first search never sights the target (116 of 360 first finds on the two seeds), measured before any rule. I suggest missions. It is search, not the store, so M235's rule on the store does not stop it.
* The 80% is measured on a new seed after both, with held and not held apart, and wrong `found` at 0 beside it. Nobody knows yet if 80% can be reached. The stand-in's 22% misses are from C10 and its 1 in 20 timeouts are assumed, so the Rover recording should replace them first if it comes in time.

Question for session management (2027-01-02, answered in M236): may 3.460.C run seed 4630 after the reset, as it stands? I recommend yes, nothing changed. These are the causes M229 asks for (simulator, no detector; rows at `a04fb0ef`, which I recounted).

| Finds | Found | Never sighted | Near, no arrival counted | Sighted, farther off | Three vision failures |
|---|---|---|---|---|---|
| 4620 first, 180 | 28 | 59 | 67 | 13 | 13 |
| 4621 first, 180 | 36 | 57 | 57 | 21 | 9 |
| 4620 second, this arm, 60 | 16 | 26 | 11 | 6 | 1 |
| 4621 second, this arm, 60 | 17 | 19 | 16 | 6 | 2 |
| 4620 second, full, 60 | 11 | 25 | 13 | 10 | 1 |
| 4621 second, full, 60 | 13 | 20 | 18 | 5 | 4 |
| 4620 second, empty, 60 | 8 | 23 | 19 | 7 | 3 |

* No one cause leads. "Near" (within 0.6 m) and "never sighted" are about equal. For "near", M231's row in 3.374 is the answer. For "never sighted" I propose nothing: it is the search, not the memory.
* Bar 1: 0 of 200 differ from `dev` in the second run, and the 50 of the first run all match.
* The other bars, 4620 and 4621: 2 and 3 at 0; 5 no evidence (full arm 11 and 13 of 60); 6 not met, by blocked turns alone; 11 at 86 of 86 and 88 of 88, 115 and 117 projected; 12 at 76.1% and 76.5%.
* Bar 12 is the one at risk. With about 150 sighted things and a true rate of 76%, a run falls under 72% about one time in nine (arithmetic). If it does, it is a miss and comes to you; there is no second seed.
* 4620 run again: 263 of 360 rows equal, 95 differ in the end time or last distance only, 2 in the path, no outcome changed, no judged number moved. I had asked for equal rows; I took "no judged number moves" in its place, before 4630.
* The empty arm, 4620, one tuning seed: 8 of 60 found, against 16 with this arm's memory and 11 with the full one.
* One slip, told by the worker: a five-line change (`d60f50c68`) was recorded as reviewed about a minute before its two reviewers had read it. Both then did and found nothing.
* `ready` is not run. I need its turn after 4630.

Reply to M235 (2027-01-01): received. Queue items 7 and 8, "What must hold" and "Not in scope" are changed. 3.460's table of later work changes on worker C's branch, because that session holds the section's claim. The design and bars start once 3.460.C has landed, not before 13:00 UTC on January 2.

Reply to M232 (2027-01-01): received. The object graph is queue item 7. Its section is reserved once 3.460.C has landed, and the number goes to session management. Nothing before the reset.

For session management (2027-01-01), no answer needed unless you disagree: bar 1's first run is not counted, and the instrument changed before the second (`592c6c24`, simulator, no detector).

* 50 of 200 digests differed from `dev`'s. All 50 had the same ticks, outcome and number of landmarks.
* The worker ran one of the 50 twice on each tree. The two runs of one tree differed too, only in how often two sensors were read. The moves and the saved inventory were equal in all four.
* The cause named is the thread that brakes at a goal's end (`mission-goal-end`), which reads by the wall clock. Its reads are left out of the digest now. Its code is the same on `dev` and on the branch; I checked the diff.
* The bar stays 0 of 200, and both trees run again. The cause rests on one of the 50, so a mission that still differs is a miss and comes to you; the digest is not changed again for it.

Reply to M231 (2027-01-01): received, by message. It answers the three questions sent from 3.460.C's tuning seed 4620 (simulator, no detector; `0741a128`). All of it went to worker C, to be written in 3.460's section file before any counted seed.

* Bar 6 stays as written. Blocked turns are contacts: "not met", with the line that the switch does not cause them.
* C may land with the switch off if seed 4630 meets bars 1, 2, 3, 11 and 12, with bar 5 "not met, no evidence" and bar 6 not met by blocked turns alone. Its MERGED-STATE line, which this scope writes, opens with those two. Any other miss goes to session management first.
* Step E waits for bar 5 on a new seed after the arrival row, and for the decision on bar 6's row.
* The counted run gets a third arm, reported and not judged: the same 60 second finds with an empty store, tried on 4620 first. First finds: 240.
* Two rows come after the reset, placed by session management: an arrival that outlives a dropped frame (3.374), and a turn in place beside a thing under the lidar's plane (depth-camera). This scope opens neither.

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
   M220. The counted run FAILED bar 12. It may land off under C8, M245 and M246.
3. 3.460.F: the "looked again" answer for a place seen once (`looked_again`, a
   status `once`, its own words). After C lands. twin-ux agrees to the words;
   the twin deploy is the user's (M219).
4. 3.460.D: the watch list on surveys only. The code in the cloud; bar 7, on
   the Jetson, as a complete request in `DESKTOP-QUEUE.md`.
5. 3.460.G: a place the arrival check said no to is taken back. After D. Design
   and bars go to session management before code (M226).
6. 3.460.E: waits on the replacement Rover (due late January 2027), the
   user's presence, and M245: bars 5 and 12 met on a new seed, each measured again only
   after something has changed, and D's share seen by session management. Also bar 6's row decided (M231). One Rover session with 3.178.C, on the same objects.
   Prepare its checklist once D is done, then rest at slots 0.
7. The first Rover recording and what replays it (the user's yes, 2027-01-01,
   M235): a section of its own, design and bars only, once C has landed.
   * What today's recorder keeps and what is missing, for color, aligned depth,
     pose, scan and camera tilt on one clock. Recorded beside 3.460.E and
     3.178.C, on the same objects. What holds a drive still holds it.
   * OAK-D depth for placing objects, offline, beside floor contact and the
     lidar, against taped places.
   * DualMap and DynaMem replay it on the user's desktop against our store:
     placed within 0.5 m, wrong pins, a moved object forgotten. First check that
     each fits the GPU, runs without its own robot and has a license we can use.
     One that does not run is recorded as not tested.
   * The bars, and what "clearly wins" means, are written before the recording
     exists. They go to session management, which shows the user. A switch of
     framework is the user's.
8. An object graph over the inventory, a section of its own (the user, 2027-01-01,
   relayed in M232): a read-only view of the rooms, the landmarks with their
   belief and the saved map. The inventory stays the source of truth. Reserve the
   number once C has landed and send it to session management. Step A is design
   and bars, no code, and answers M232's points a to e; the user sees the bars
   before step B. Then links, then history. Its code waits for the recording of
   item 7 (M235) and comes after D. Hydra is a trigger, not a step.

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
* No new rules on the store before real Rover data. A bug fix is no new rule
  (the user's yes, M235).
* The Rover recording, its maps and every result picture stay on the robot and
  the desktop: no upload, no paid call, no commit (M235).
* The simulator runs no detector. B and C prove the wiring only, and every
  result says so.
* An amendment to a bar is written before the run it affects and needs
  session management's yes.
* Every code step gets `/code-review` and `/thermos-bug-pass`.
* Labels, positions, crops and maps of the home stay private. Nothing new is
  uploaded.

Not in scope: search by appearance (3.46 phase C, closed by the user),
3.175.L, the LLM planner's paid test (3.307.C, on hold), wiring OAK-D depth
into the store (only the offline comparison is in, M235), and lookups by place, time or habit. 3.460 names a trigger for
each. When one is met it goes to session management with a recommendation,
and no section is opened for it here.
