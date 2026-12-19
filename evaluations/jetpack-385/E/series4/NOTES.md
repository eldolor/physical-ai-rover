# 3.385.E fourth series: criterion 9, the board suite, rerun after 3.385.H (the Jetson, 15 W, JetPack 7.2.1)

Written 18:55 Central, December 18, 2026, before the run. Weekly usage 88% at the start (87% at 18:50 by the coordinator).

* The commit: `243e0ec9e` (3.385.H's fix of the 14 UI tests, with its review nits), fetched from a bundle into `~/bench-385E/repo3` on the board and checked out detached. The board's `.venv`, the weights and the bench walks stay linked in as in the third series. `~/vision-picar` and `~/vision-picar-service` are not touched.
* Playwright's Chromium is already on the board (`~/.cache/ms-playwright`: chromium-1259, chromium_headless_shell-1259, ffmpeg-1013, installed in the third series with the user's yes). No download.
* The conditions, the same as the third series: 15 W; `multi-user.target` during the run and `graphical.target` after; `picar-stack` and `picar-ngrok` stopped and put back as found (both active before); `picar-metrics` and `picar-backup` left running; `picar-local-vlm` stays disabled; no listener on the stack's ports and no container at the start; the board lock held for the whole run (the script's own `board_lock_check.sh` keeper, tied to the script's pid).
* The command: serial `.venv/bin/python -m pytest tests/ -q -rs` from `~/bench-385E/repo3`, as 3.33 ran it (`-rs` only names the skips), started with nohup. Script: `suite4.sh` here, a copy of the third series' `suite3.sh` with only the output folder changed.
* Stop rules (the coordinator's brief): let the run finish while under 20 tests fail, so the record is complete; stop early only if the failure count makes the verdict certain and the failures are real. If weekly usage reaches 95%, SIGINT the run, put the board back and record where it stopped.

## The bar (cited, unchanged)

Criterion 9 (`3.385-jetpack-72.md`, Criteria): "the suite passes on the board, as 3.33 ran it."

| Criterion | Measured by | Bar |
|---|---|---|
| 9, the suite | `pytest tests/ -q` from the board's `.venv`, as 3.33 ran it (no live stack up) | 0 failed, 0 errors; every skip listed and named. |

## Results

### Criterion 9, the suite: FAILED (the Jetson, 15 W, 18:55:13 December 18 to 00:33:27 December 19 Central)

The run started 18:55:13 at `243e0ec9e`: 15 W, the desktop off, `picar-stack` and `picar-ngrok` stopped, `picar-local-vlm` inactive, no listener, no container, MemAvailable 5,936 MB. It ran to the end with no stop.

Bar: 0 failed, 0 errors. Measured: 11 failed, 0 errors, 10,534 passed, 187 skipped, 5 xfailed, of 10,737 run. 5 h 37 min 56 s (20,276.6 s). Exit 1.

3.385.H's fix holds on the board. Every Playwright UI test passed, the 14 that failed in the third series included, and no skip names a browser.

The 11 failures, with the cause read from each traceback. Then I reran them alone on the board (00:41 Central, under the lock, the services up; `rerun-alone.log`). 6 failed again and 5 passed alone.

Fail alone too (6):

* `test_covered_floor.py::test_criterion_6_the_update_is_cheap`: median update 1.59 ms against the test's 1.0 ms bar. A desktop-speed bar on the board's CPU.
* `test_engine_reeval_protocol.py::test_j4_zeta_comes_from_the_engines_pivot_record`: read 0.25 after the record was rewritten with 0.3. `protocol.py` re-reads only on a new `st_mtime_ns`; the two writes land in one coarse kernel timestamp tick on the board (kernel 6.8.12-tegra; the desktop runs 7.0), so the stamp does not change. My reading, not proven: the test, or the cache key, assumes fine timestamps.
* `test_stairs_guard.py::test_a_put_is_never_undone_by_a_refresh_that_read_the_file_before`: zones 0, expected 1. The test's PUT thread is joined for 0.2 s only, and the second `refresh()` takes the refresh lock before that thread runs. A thread race in the test that the slower board loses.
* `test_video_track_3331.py::test_end_to_end_a_rendered_stop_run_through_track_rover_sync_and_numbers`: "no rest before and after the run in the video". The board's `.venv` has OpenCV 4.11.0 and the desktop's has no `cv2`, so this test skips on the desktop and has never run in the push gate. Its cause is not established.
* `test_plan_categories_3362.py::test_two_sections_landing_in_categories_rebase_to_a_fresh_index`: `git rebase` refused, "Committer identity unknown". The board's checkout has no git identity.
* `test_rover_test_day.py::test_tilt_record_never_goes_through_key`: "no such revision 'origin/dev' here". The bundle checkout has no `origin/dev`.

Pass alone (5), so they fail only in the long serial run on the board:

* `test_plan_gate_3320.py::test_criterion_1_ready_s_pass_survives_another_section_landing`: the same "Committer identity unknown" as above (not in the rerun; same cause).
* `test_goal_policy_rooms.py::test_a_mission_frees_its_house_before_the_next`: `gc.get_freeze_count()` 375, expected 0. An earlier test left objects frozen.
* `test_pipeline_release.py::test_pipeline_for_waits_for_a_frame_still_in_perception`: an event not set within 5 s.
* `test_room_prior_start.py::test_a_failed_call_starts_the_mission_with_no_prior[5xx-http 502]`: source `cache`, expected `none`. The start gave up before the 502 came back and the late answer was cached.
* `test_ros_down_3385e.py::test_the_runner_ends_failed_naming_ros_within_two_reads`: 92 live threads against the test's 50. Threads left by earlier tests.

None of the 11 points at JetPack 7.2.1's drivers or the GPU. Three come from the bench checkout's git setup, one from a desktop-speed bar, two from races and timestamp granularity, four from state or load late in a 5.6 h serial run, and one is open (OpenCV). They are still failures against the bar as written.

The skips, 187, all of 3.33's kind: optional engines (MuJoCo 34+, Chrono 10, Drake 3, Genesis 1), live stacks or services not up (ROS bridge 15, R4 stack 13, robot server 8, docker 6, the drive-ros window 1, foxglove 1), tools not installed (ffmpeg 14, pyarrow 3), 3.370's 25 deferred to a 5 cm re-measure, backend allowances (6 and 5), root needed (3), the firmware checkout (2), the recordings (1), `UI_SHOTS` (1), and two rule notes. None is a browser skip.

The board after the run (00:42 Central): 15 W; `picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active and enabled; `picar-local-vlm` inactive and disabled; `graphical.target` and the desktop active; no container; no pytest; the lock FREE. `~/bench-385E/repo3` is at `243e0ec9e`.

Logs: `suite/pytest.log`, `suite/series.log`, `suite4.out`, `suite4.sh`, `rerun-alone.log` (the hostname redacted).

Ended 00:45 Central, December 19; weekly usage 90%.
