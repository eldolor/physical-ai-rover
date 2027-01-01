# 3.460.C: the design, before any code

January 1, 2027, robot-memory (session_01JbXvZrwLe37oPfmhduuqA8), for session
management's yes (M214, M216, M217, M218). Nothing here is built. It moves into 3.460's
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

## What I ask

1. Yes to this design, so C's code can start after B lands.
2. X = 72%, to show to the user.
3. Yes or no to 3.460.F as its own row.
