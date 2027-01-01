# 3.460.C: the design, before any code

January 1, 2027, robot-memory (session_01JbXvZrwLe37oPfmhduuqA8). Session management said yes the
same day (M219), with six points. They are in section 10, and **section 10 governs where it
disagrees with what is above it**. Nothing here is built. It moves into 3.460's
section file once B has landed and released the claim. Line numbers are `dev`'s at `f68c2abc`.

## 1. The join of frame, pose and scan

1. **At capture.** `_HaltGate.get_camera_frame` already calls `_observe(frame)` before the
   agent sees the frame (`mission_runner.py:950`). With the switch on, `_observe` reads the
   pose and the scan there and holds one `Capture`: the frame object, pose, scan, lidar
   offset, step. It places nothing yet. A new frame replaces the held one.
2. **The answer.** `_guarded_vision` (`:3626`) gets that same frame object and returns its
   scene. The join is there, after the guarded call returns: the held capture's frame must be
   this frame (`is`), and the scene must carry `_perception`. Then the capture is spent,
   whatever happened.
3. **Never from the sticky copies.** `self._perception` (`:2353`) keeps the last answer, and
   `vision_fn._perception_this_frame` can be written by a thread the timeout gave up on. The
   join reads only the returned scene. A test tags every perception and checks the tag through
   the tiered policy, async cloud included.
4. **A moving robot.** A camera frame may be up to 0.5 s old when served
   (`camera_stream.DEFAULT_STALE_S`), and explore ticks while nav2 drives. So the pose read
   "at capture" can be late. I take the odometry rate since the last tick's read, times 0.5 s
   plus the read time. Over 5 degrees or 0.20 m, or with no usable odometry, the frame is no
   evidence. It is counted as `moving`. Both limits are mine, chosen to stay under `MERGE_M`
   (0.5 m) with the range error. Only E can show if they fit the real camera.
5. **The same picture twice** (equal `captured_at`) is joined once.

Explore and tiered finds both go through this one place. `frame["detections"]` is not read for
a find when the switch is on, so nothing is fed twice. Surveys stay as they are until D.

## 2. What counts as a look: every None and every empty answer

| What comes back | Where from | Evidence |
|---|---|---|
| no scene: timeout, wedged model, any raise | `_guarded_vision` | none |
| a late answer after the timeout | the abandoned thread | none; it never reaches the join |
| no `_perception` (vision policy, a drill's own function) | the scene | none |
| `unavailable`: models busy, bad image, detector or scorer raised, mission ended, sim frame with no detections | `perceive()` | none |
| `detected`, but no bearing (image width unreadable) | `_bearing` | none. Passed on as is, it would be skipped and the thing in view would take a miss |
| `detected`, `candidate_refused` | a VLM said no to it | none |
| `detected` | | a sighting, and no miss for anything (`asked` empty) |
| `absent`, no crop or best P under the gate | | a look: a miss for the target's name only |
| `absent` with a pan, pose or scan not usable | `observe()` | none, as today |
| any status after the mission ended | `_ended()` under the lock | none |

**Why a detected frame gives no miss.** `Perception` reports one best box. With two chairs in
view, the second chair would take a miss the detector did not earn.

**Three `absent` answers I cannot tell from a real look,** counted and left for E: a black or
covered picture; a small target crowded out by the crop cap (`max_crops` ranks by area); a
thing under the picture or too far to make out (B's point 4). Two looks from two places are
still needed before a miss counts.

**Names.** The sighting is stored under the target's own text, not the detector's label, and
`asked` is that same text. The two sides cannot differ.

## 3. A recalled place a find cannot age (M216 a, M218)

`_recall_carried` matches by "contains", and a miss needs the whole name and every strong
second name. So a find for "backpack" recalls "red backpack" first forever, and a landmark
that is both "keys" and "remote" is recalled for keys and never aged.

I do not pass those names as asked: the detector was not asked for them, and bar 2 says 0.
Instead a landmark keeps `not_found: {target: carry_seq}`. It is set when this find had two
`absent` looks at that place, by the miss rule's own geometry. Belief does not change. A
recall skips the landmark for that target until it is seen again (`seen_seq` is newer). "red
backpack" stays remembered, and a find for "red backpack" still goes there.
`last_seen.recall_order` takes the same rule, since a test pins the two together.

## 4. Nothing new uploaded (M216 b)

* A report fed by perception carries `sight: perception`. `InventoryStore._save` writes the
  local file and skips S3 for it. The test hands the store a fake S3 client with a bucket set,
  runs a find with the switch on, and looks at every `put_object`: there must be none. The
  same mission with the switch off must upload what `dev` uploads.
* Real sightings do not feed `_keep_looks`, so no new crops are kept.
* **One more path, already approved for other data.** The board's backup copies `recordings/`
  to the private bucket (`tools/jetson/backup.py`, 3.380), and the local inventory is in it.
  With the switch on, real labels and positions would go too. The switch is off on the Rover
  until E, so this needs an answer before E, not for C. I recommend asking the user then.

## 5. The switch, and what it touches

`inventory_sight: off | on` in `robot.yaml` and `brain_config.py`, off. Off takes today's
code path with no extra read. The floor camera goes to the inventory only. Explore's and
arrival's own switches decide theirs, and a test holds that.

On adds a pose, a scan and an odometry read per perceived frame. A failed one must not count
as a lost link (3.208) or raise into the tick. D measures the time on the Jetson (bar 7).

Touches to add to C's row: `brain/inventory.py`, `brain/last_seen.py`,
`control/inventory_store.py`, `docs/engineering/perception/ENGINEERING.md`. `robot/` and
`brain/tiered.py` are not touched.

## 6. Bar 12's X: I propose 72%

**Sighted:** at least one joined frame `detected` the thing. **Ends right:** a landmark of
that name, reported (belief 0.8), within 0.5 m. Counted in things, not landmarks.

**What was known.** B's counted run gives 87 right and reported landmarks for 167 things
sighted, about 52% (simulator, no detector). I saw it before I chose X.

**Where 72% comes from.** Bar 5 allows a second find a median of 1.10 times the full
memory's. 3.172's live finds (simulator, laptop) took a median of 133.5 s with a recall (8
finds) and 425 s without (11, three of them out of time). I mixed the two sets. The median stays within 1.10 times (147 s)
only when at least 71.8% of finds have a recall. At 52% it is 179 s. The sets are small, so
72% is a working number, not a precise one.

**The sample differs from B's.** B's robot wandered and was fed every low thing. C asks for
one name a mission and steers to it, so it should get more looks. I judge bar 12 on C's finds,
because those are what C feeds. B's wandering number goes beside it, not judged: it is closer
to what a survey (D) will give.

**What would raise it.** In B's run 43 of the 167 had no landmark, and 20
right landmarks were not reported, 19 of them seen from one place. So: a second look from
another place, and a look from inside the floor cast's 1.8 m. Both are driving changes and not
in C.

## 7. The measurement

* `MissionRunner`, explore, safety, `MockRobot`, B's three houses. The stand-in detector is B's
  error model behind `PerceptionSight`. One frame in 7 is `unavailable` and one in 20 times out.
* 180 first finds of a low thing (60 a house): bars 2, 3, 6, 11, 12. Bar 11 needs 100 reported
  landmarks. Fewer is not met.
* 60 second finds (20 a house), same target and start in both arms, this store against the
  simulator's full one: bars 5 and 6.
* 200 missions, switch off, against `dev`: bar 1.
* One find and its second find on the live stack through the brain's HTTP API, not judged.
* Tuning seeds 4620 and 4621. Counted seed 4630, once, after 13:00 UTC on January 2, and after
  the user has seen X.

## 8. If bar 11 or 12 is missed

It is recorded FAILED, and the switch stays off either way. No rule is tried on the counted
seed.

* **11 missed:** the store reports wrong places. D does not start. C lands only on session
  management's yes, as B did. The next rule gets its own amendment and fresh seeds.
* **12 missed, 11 met:** what it remembers is right, but too little. C may land off. D may
  start, because a survey gives more looks. E waits until session management has seen D's share.

## 9. "It wasn't there when the robot looked again"

Yes, it is wrong on `dev` today. One look gives a belief of 0.70, under the 0.8 a report needs.
`last_seen.answer()` calls that `doubtful`, and the twin says the robot looked again
(`strings.js:417`). I ran it on a head with one such row and got `doubtful`. It shows in the
simulator today. The Rover's store is empty, so it has not shown there.

It can be mended alone, after B lands (it shares `brain/inventory.py`). A carried one-look row
and a row really looked at again cannot be told apart from what is stored, so the row needs a
field, `looked_again`. Then a new status, `once`, and its own words: "It saw {name} once, in
{room}." I offer it as 3.460.F, one small step with a twin deploy. It needs the twin-ux
scope's agreement for `strings.js`. With the switch on this answer becomes common, so I would
land it before E.

## 10. M219's six points (amendment, January 1, 2027, before any code)

**1. A borderline `absent` is not a look.** The floor is 0.05. An `absent` counts as a look only
when it has no crop, or its `best_probability` is under 0.05. At or above that it is no evidence,
for a miss and for `not_found` alike. Chosen offline from scores already recorded on phone walks,
with the shipped detector and no floor mask. The files are `evaluations/inventory-346/heldout-live.json`
and `evaluations/gpu-yoloe/yoloe-11s-seg_none.json`. A false look is a record with `visible` true,
`status` absent, and `score` null or under the floor. A true look is the same with `visible` false.
C's worker adds the script and pins these counts in a test:

| Recorded scores | Looks at a thing in the frame that read `absent` | of those, still a look at floor 0.05 | True `absent` frames still a look |
|---|---|---|---|
| `heldout-live.json` (laptop, MPS) | 50 of 222 (22.5%) | 17 of 222 (7.7%) | 1,236 of 1,349 (91.6%) |
| `yoloe-11s-seg_none.json` (GPU host) | 72 of 323 (22.3%) | 19 of 323 (5.9%) | 851 of 909 (93.6%) |

A floor of 0.10 keeps 94.3% and 95.5% of the true looks, and lets through 21 and 27 false ones. I took 0.05
because a false miss forgets a thing that is there, and a lost true look only waits for the next
one. Of the false looks left, 16 and 18 have no crop at all, so no floor removes them. The two
files share 7 walks, so they are not independent. Phone walks are not the Rover's camera: E
checks the floor.

**2. The stand-in makes that error.** It replaces B's 10% random drop. A thing in view reads
`absent` 22% of the time. In the same view (within 0.5 m and 30 degrees) the last draw repeats
with probability 0.5, else it is drawn again. That gives 61% `absent` after an `absent`; the
walks gave 25 of 40 and 34 of 62. Two thirds of these carry a `best_probability` over the floor
(the walks: 33 of 50, 53 of 72). Reported beside the bars, as a count and a share: targets still in place that
a find lowered under `REPORT_BELIEF`, or marked `not_found`.

**3. The upload mark goes on the landmark.** `sight: perception` is set on a landmark when
perception first feeds it. It is saved, carried by `seed`, and kept when landmarks merge. A
report with one marked landmark, reported or candidate, is not uploaded at all. So once the chain
on a map holds one, its later reports stay local even with the switch off again. Tests: a find
with the switch on, then one with it off, and no `put_object` from either; the same with the
lazy (callable) report; and an older report in the fake S3 never becomes the head, since
`latest_for` reads local files only.

**4. The moving rule counts all the motion, not a mean rate.** A frame is evidence only when
the body has turned at most 5 degrees and moved at most 0.20 m since an odometry read at least
0.5 s before the frame was asked for. The brain keeps its last few reads for this. A burst
cannot hide, because the total holds it. The price is that frames taken on the drive are mostly lost, and
with long ticks a slow turn is lost too. The `moving` share is reported, and bar 12 feels it.
The simulator gets a planted case: a frame 0.5 s old and a 30 degree turn just before it. Wrong
places are counted with the rule and without.

*M220 (January 1, 2027) leaves one freedom here.* If the tuning seeds show that the `moving`
share is what holds bar 12 down, the motion may be read over the frame's real age, from its
`captured_at`, in place of the fixed 0.5 s. The two limits stay, the planted turn must still be
caught, and the choice is written here before the counted seed. One catch: `captured_at` is the
robot's clock, and the frame contract allows only differences between two stamps. An age
needs the brain on the same clock, so it holds on the board and must be refused elsewhere.

**5. Bar 5 keeps every pair,** the second finds whose first find remembered nothing included.

**6. `not_found` is bounded.** At most 8 targets a landmark, the oldest dropped first. It is
carried with the chain and stays local. In a merge the newer entry for a target wins, and an entry older than the
merged `seen_seq` goes. A sighting of the landmark clears it. One test for each of the four.

**Order (M219).** B lands. C's code. Counted runs after 13:00 UTC on January 2, with the user
having seen X = 72%. C lands. Then 3.460.F: twin-ux agrees to the words, and the deploy is the
user's. Then D. The backup question goes into 3.460.E's row as a wait on the user, whom session
management asks before E.
