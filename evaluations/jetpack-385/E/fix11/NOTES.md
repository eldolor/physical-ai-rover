# 3.385.E: the fourth series' 11, fixed on the desktop (December 19, 2026)

Written December 19, 2026, on the desktop, at `d3143ce6c`. Criterion 9's amendment (the user's order, December 19): each of the 11 is named a code fix, a bench-setup fault or an out-of-date bar, and each code fix gets a test that fails before it. Nothing here touched the Jetson.

The 11 tracebacks are in `../series4/suite/pytest.log`.

## What is committed, and what waits

Three code fixes are committed: `brain/room_prior.py`, `evaluations/engine-reeval-3332/harness/protocol.py`, `evaluations/mujoco-3329/rover/video_track.py`, with the policy spec's line for the first.

Every test change waits. `tests/` lies inside step 3.387.A, which another live session claims (its Touches column names all of `tests/`), and the edit hook refused each test edit. The test changes are `tests.patch` here, made and run in a scratch copy of the tree (`git archive HEAD`). Applying it needs the user's `python3 tools/plan_claims.py allow 3.387.A --session <this session>`, or 3.387.A's release. Until then the three code fixes sit on this branch without their tests.

`polluters.py` and `slow_setup.py` stand in for what earlier tests leave behind in the long serial run; they wrap the real test functions. Run them by path, `--rootdir=.`.

## The 11

Python on the desktop: `.venv` 3.14.4. The board ran 3.12. Commands ran from the scratch tree with `TMPDIR=/var/tmp/b`, `-q -p no:randomly -p no:cacheprovider`. "Before" is `HEAD` (`d3143ce6c`); "after" is `HEAD` plus `tests.patch` plus the code fixes.

### 1-2. `test_plan_gate_3320` criterion 1, `test_plan_categories_3362` rebase: code fix, in the test

* Cause: the `plan` fixture's own commits go through `_git`, which sets an identity, but each test then runs a bare `git rebase` that commits with the host's identity. The board's bench checkout has none. The dependency is wrong: the test owns its repos.
* Fix (in `tests.patch`): the `plan` fixture sets `GIT_AUTHOR_*` and `GIT_COMMITTER_*` for the test. `test_plan_categories_3362` uses the same fixture, so one change covers both. The bench procedure needs nothing.
* Before, with no global identity (`env -u EMAIL GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1`): `AssertionError: Committer identity unknown`, both FAILED.
* After, the same environment: `3 passed` (with item 3).

### 3. `test_rover_test_day::test_tilt_record_never_goes_through_key`: code fix, in the test

* Cause: `main(["board", "--check", ...])` resolves `origin/dev` in the checkout before the `--key` refusal the test is about. A bundle checkout has no `origin/dev`. Two neighboring tests already stub `td.resolve`; this one did not.
* Fix (in `tests.patch`): the test stubs `td.resolve`.
* Before, in the scratch tree (its own `.git`, no `origin`): `Actual message: "no such revision 'origin/dev' here (git fetch origin first?)"`, FAILED. After: passed.

### 4. `test_covered_floor::test_criterion_6_the_update_is_cheap`: out-of-date bar on the board (a desktop bar)

* Where the bar came from: 3.248 criterion 6 reads "under 1 ms median on the desktop (the wheel loop's period is 50 ms); the Jetson's number is the Rover step's." Its owner's intent is a desktop cost check. The board's number belongs to 3.248's Rover step.
* Fix (in `tests.patch`): the test skips on `aarch64` with a named reason. The 1 ms bar is unchanged on the desktop. A duplicated `@pytest.mark.timing` line goes.
* Evidence: the board measured 1.59 ms (`../series4`). With `platform.machine()` forced to `aarch64` (a `sitecustomize`): `SKIPPED [1] ... 3.248 criterion 6 is a desktop bar (1 ms median); the Jetson's number is the Rover step's (3.385.E fix11)`.
* Surprise: the desktop itself failed it today, 1.64 ms median, and three bare runs read 1.55, 1.15 and 1.34 ms, at load 8.5 from other sessions. 3.248 recorded 0.525 ms. CPU time still stretches when the cores are shared. I did not change the desktop bar. It is a follow-up for 3.248's owner, outside 3.385.

### 5. `test_stairs_guard::test_a_put_is_never_undone_by_a_refresh_that_read_the_file_before`: code fix, in the test (a race)

* Cause: the PUT's thread blocks on the refresh lock until the first refresh ends. The test then ran the second refresh and asserted at once. When the PUT's thread is slow to run, it has not saved yet. The code is right.
* Fix (in `tests.patch`): the test keeps the thread and joins it (10 s) before the second refresh, and asserts it ended.
* Before, with the PUT's thread 0.3 s slow to reach the lock (`polluters.py::test_stairs_under_a_slow_save`): `assert (0 == 1)`, FAILED, the board's symptom. After: passed.

### 6. `test_engine_reeval_protocol::test_j4_zeta_comes_from_the_engines_pivot_record`: code fix, in the product

* Cause: `implied_zeta_for` cached the pivot record keyed on `st_mtime_ns`. Two writes inside one coarse timestamp tick (the board's 6.8 kernel) share it, so the second was never read. The test's `os.utime(f, ns=(1, 1))` did not help: the next write stamps the file with the time again.
* Fix: the cache is keyed on a SHA-256 of the content. The record is small and read once per `Recorder`.
* Test (in `tests.patch`): the rewrite keeps size, mtime and inode (`os.utime` back to the first stamp, sizes checked equal); only the content differs.
* Before (HEAD code, the new test): `assert 0.25 == 0.75 ± 7.5e-07`, FAILED. After: passed.

### 7. `test_video_track_3331::test_end_to_end_...`: code fix, in the product (the OpenCV run itself is checked only on the board)

* Cause, found by reading (the desktop has no `cv2`, and I did not install it): `rest_stretches` judged "at rest" from a two-point speed and yaw rate across +-0.15 s. Per-frame noise reads as motion and splits a rest under the 0.15 s minimum. The end-to-end clip rests 0.35 s. The review commit `ef7b50d3d` re-rendered the clip's Rover markers, so seed 11's frames changed after 3.331.V last recorded the test passing. A pure-numpy track with V5's noise (2.5 mm, heading sigma 0.5 degree) lost a rest in 24 of 200 seeds, and in 5 of 200 from the position noise alone.
* Fix: the rest test uses least-squares slopes over the window, for the yaw rate (unwrapped) and for a new `_rest_speed`. `_speed` stays as it was for the stop numbers. With the fix: 0 of 200 seeds lost a rest at sigma 0.5 degree, 1 of 200 at 0.6.
* Test (in `tests.patch`, no `cv2`): `test_a_rest_survives_the_readers_own_noise`, 100 seeds.
* Before (HEAD code, the new test): `AssertionError: 14 of 100 seeds lost a rest`, FAILED. After: passed; the module's other numpy tests pass (OpenCV ones skip).
* Not proven: that this was the board's exact failure. That is settled only by the board's suite run on the Jazzy image.

### 8. `test_goal_policy_rooms::test_a_mission_frees_its_house_before_the_next`: code fix, in the test (order dependence)

* Cause: the test compared `gc.get_freeze_count()`, a process-wide count, before and after the mission. `robot/server.py`'s lifespan freezes too, and a lifespan running in a leftover thread can do it mid-test. 375 frozen objects (small) fits a freeze from another thread while this thread's `gc.collect()` held most objects off the generation lists. That last part is my reading, not proven. I did not find which earlier test left the thread.
* Fix (in `tests.patch`): the test counts `train`'s own freezes (a spy on `train.gc`), the 3.113 claim it pins.
* Before, another thread freezing after the mission's collect (`polluters.py::test_goal_policy_with_another_thread_freezing`): `AssertionError: assert 217368 == 0`, FAILED. After: passed.

### 9. `test_pipeline_release::test_pipeline_for_waits_for_a_frame_still_in_perception`: code fix, in the test (a wall-clock bound)

* Cause: after the release the test gave the build 5 s. The build runs `_free_unused()`, a full `gc.collect()` over the process's heap; late in a 5.6 h serial run on the board, beside 92 live threads, it took longer. The event read `set` by the time the assertion was printed. The process-wide `_perceiving` set was also not reset, so a frame an earlier test left in perception would hold the build for `PERCEIVE_WAIT_S`. No earlier test does that today; the reset closes it.
* Fix (in `tests.patch`): the autouse fixture also resets `perceive._perceiving`; the build gets `PERCEIVE_WAIT_S - 5` (25 s), so a build that only came after the wait gave up still fails.
* Before, with a 6 s collect (`polluters.py::test_pipeline_with_a_slow_collect`): `assert False` from `built.wait(5)`, FAILED. After: passed.

### 10. `test_room_prior_start::test_a_failed_call_starts_the_mission_with_no_prior[5xx-http 502]`: code fix, in the product

* Cause: `prior_at_start` keyed its call on the cache path at the start, but a reply after the deadline was written with `path=None`, so `remember` resolved `ROOM_PRIOR_CACHE` when the reply landed. The `late` case's reply (3 s) landed during the next case's set-up (3.6 s on the board) and was cached as the `5xx` case's hit. After a test's teardown the same reply goes to the checkout's own `recordings/room-prior.json`; one of my "before" runs wrote that file, and I deleted it.
* Fix: `prior_at_start` names the path once at its start and uses it for the key, the reads and the late write. The policy spec says so.
* Test (in `tests.patch`): `test_room_prior.py::test_a_late_reply_lands_in_the_cache_its_call_was_made_for`. Before (HEAD code): `assert not True` (the second cache exists), FAILED. After: passed.
* The board's failure itself, reproduced: `[late-timeout]`, then `slow_setup.py` with a 1.9 s sleep, then `[5xx-http 502]`. Before: `At index 0 diff: 'cache' != 'none'`, FAILED (1.6 and 1.75 s did not hit the window). After: `3 passed`, twice, and no `recordings/room-prior.json`.

### 11. `test_ros_down_3385e::test_the_runner_ends_failed_naming_ros_within_two_reads`: code fix, in the test (order dependence)

* Cause: `threading.active_count() < 50` counted every live thread in the process. Alone, the test leaves 0 threads (measured). Late in the board's run 92 were alive from earlier tests. I did not identify each leaker; one example is the room-prior `late` case's daemon thread, which outlives its test by 2 s.
* Fix (in `tests.patch`): the test counts the threads that are new since its start; the bar stays 50.
* Before, after 60 parked threads (`polluters.py::test_ros_down_after_sixty_leaked_threads`): `assert 62 < 50`, FAILED. After: passed.

## Summary by class

* Code fix in the product (3): 6, 7, 10. Each has a new test that fails on HEAD's code.
* Code fix in the test, the product right (7): 1, 2, 3, 5, 8, 9, 11. Each fails on HEAD's test under a stand-in for the board's condition and passes after.
* Bench-setup fault (0): 1-3 looked like one, but the tests wrongly leaned on the checkout; they now carry their own identity and refs.
* Out-of-date bar on the board (1): 4, a desktop bar by its criterion's own words.

## The changed modules together

In the scratch tree (`HEAD`, `tests.patch`, the code fixes), the twelve test modules the fixes touch, under the shared desktop lock: `416 passed, 6 skipped` in 394.7 s (the skips are the OpenCV tests). `test_covered_floor`'s timing test passed in this run; the load had dropped.
