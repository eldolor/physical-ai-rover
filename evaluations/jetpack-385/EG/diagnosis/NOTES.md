# 3.385.E/G joint board suite: diagnosis of the 13 failures (December 19, 2026)

Diagnosis only. The suite (`../suite/`) FAILED with 13 failures and stays FAILED. Nothing here reruns the suite or changes a verdict. No product code or test was edited. The board checkout used is `~/bench-385EG/repo` at `c0128cea1` with `origin/dev` at HEAD, the same one the suite ran from.

Conditions for every board run below: the Jetson, 15 W, JetPack 7.2.1, services as found (`picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active, `picar-local-vlm` inactive, the desktop session up). The suite ran with the stack stopped and `multi-user.target`, so these runs are not the suite's exact conditions. "Loaded" means 6 `bash -c 'while :; do :; done'` loops, one per core, started by the script and killed by pid afterward (load average 5-8). `stress-ng` is not installed and nothing was installed. Each run is a fresh pytest process with `-m ""`.

Instrumentation: two observation-only pytest plugins loaded with `-p` from a scratch folder (`diag385.py`, `diaglab.py`, copied here). They wrap methods to record times and call the originals unchanged. No repo file was touched.

## Where each failure sat in the suite

The desktop's `--collect-only` at `c0128cea1` gives 10,838 ids. The F positions in `../suite/pytest.log` map onto it exactly: test 389 `test_ui_lab`, 516 `test_ui_room_names`, 1051-1057, 1085, 1086 and 1109 the ten `test_bash_guard` rows, 1480 `test_board_http`. The room-names failure's captured log is stamped 12:43:06 Central. The test before the dead-route test is `test_a_port_that_is_not_a_tty_leaves_no_sender_thread`, after the module's other 22 tests. The 13:42 `--collect-only` (14 s, one core) ran at about 12%, before test 1480; the dead-route failure reproduces with no such job beside it (below), so it is not needed to explain it.

## 1. `test_board_http.py::test_a_dead_route_refuses_motion_and_the_heartbeat_stops_the_wheels`

Verdict: the test. Motion was never allowed on a dead route.

The mechanism, from the code. After `face.refuse()`, two parts of the product refuse motion once the route is stale (`COMMAND_STALE_S`, 0.25 s after the oldest undelivered command):

* `advance()` re-sends the standing speed, `HttpCommandSender.submit()` refuses it, and `set_wheel_velocity()` raises `WheelFeedbackLost`.
* The reader thread's `_zero_if_stale()` (3.34) sees `self._http.stale()`, sets `_cmd` to zero and queues a zero. `advance()` then has nothing to send and raises nothing.

The test waits only for the first. When the reader wins, it fails with "a dead route never refused motion". 3.296 found the same race in the sibling test `test_a_route_that_comes_back_drives_again` (11 of 100 there) and fixed that test; this test kept the old pattern.

The runs (the Jetson, 15 W, 18:22:57 to 18:28:28 Central; `board-dead-route/`):

| Set | Runs | Failed | Raise after the cut, passing runs (min / median / max) | Reader zeroed first |
|---|---|---|---|---|
| Idle, as asked | 10 | 0 | 0.341 / 0.342 / 0.343 s | 0 |
| Loaded, as asked | 10 | 1 | 0.303 / 0.338 / 0.350 s | 1 |
| Loaded, extra | 40 | 3 | 0.253 / 0.340 / 0.350 s | 3 |
| Idle, extra | 40 | 1 | 0.341 / 0.342 / 0.343 s | 1 |

5 of 100 failed, each with the suite's exact message. In all 5 the plugin shows the same thing: `stale_zero_s` 0.337-0.342 s after the cut, `stale_zeroed` 1, the sender's `refused` 0, `_cmd` (0, 0) afterward. The raise times are taken inside `set_wheel_velocity` from just before `refuse()`; the test's own clock starts after `refuse()` returns, so its numbers are a little smaller.

What the body did, in every one of the 100 runs, from the fake board's setpoint log:

* The last command delivered landed 0.4-5.2 ms after the cut: the one already in flight. No command reached the board after it.
* The board's own heartbeat zeroed the setpoint 0.202-0.214 s after the cut (median 0.202 idle, 0.206 loaded), about 200 ms after that last delivery, as the firmware does.
* Between the cut and the stale point (about 0.34 s), `submit()` accepted the re-sent standing speed by design; none of it was delivered.

So the safety question: no. On a dead route no command was delivered, the host refused or zeroed the standing speed in every run (by one path or the other), and the board stopped itself within 214 ms. The failure is which of the two refusals came first on a 50 ms grid against a 0.1 s reader poll. Both land about 0.34 s after the cut, so the order is a coin. Nothing points at JetPack 7.2.1: 3.262 recorded this test failing 1 of 100 on another machine under load. I did not run a desktop comparison here; the desktop lock was held exclusive by another session's timing pass.

A second weakness in the same test: the latency bar `raised[0] < COMMAND_STALE_S + COMMAND_TIMEOUT_S` (0.35 s) sits about 8-10 ms above the typical 0.34 s refusal. Two passing loaded runs read 0.350 s on my clock.

Next step: change the test, not the code. End the loop when `advance()` raises or when `robot._cmd == (0.0, 0.0)` with `stale_zeroed` grown, then require that a NEW speed is refused (`set_wheel_velocity` raises), as 3.296 did for the sibling. Keep the heartbeat and `robot.stop()` assertions. Measure the refusal time from whichever path came first, and give its bar the 50 ms grid plus the 0.1 s reader poll, or judge the time on the board's heartbeat instead. Proof: 100 idle and 100 loaded runs on the Jetson with 0 failures, and red first with `submit()`'s refusal and `_zero_if_stale()`'s route check both disabled (not committed).

## 2. `test_bash_guard.py::test_a_rule_breaking_command_is_refused`, 10 rows

Verdict: the test is wrong; the guard does what its rule says.

The rule, as 3.150 wrote it (`docs/plans/ros-alignment/3.150-bash-guard.md`, Criteria): refuse a `docker build` tagging `vision-picar-ros:latest` "unless the directory the build runs in (the hook's `cwd`, then any `cd` earlier in the same command) has HEAD at `origin/dev`'s commit and no changes, tracked or untracked, under `service/slam/`". Its criterion 2 lists "a `:latest` build from a clean `origin/dev` checkout" among the commands that must pass. The guard's docstring says the same: "`vision-picar-ros:latest` built from anything but a clean `origin/dev` checkout". CLAUDE.md's "never rebuild `:latest` from a branch" allows exactly this case.

`check_docker()` takes the build context (`service/slam` or `.`), joins it to the hook's `cwd`, and asks `clean_dev_checkout()`. That returns `''` (allowed) when `git rev-parse HEAD` equals `git rev-parse origin/dev` and `git status --porcelain -- :/service/slam` is empty.

The test's `run_hook()` defaults `cwd` to `ROOT`, the checkout the suite runs from. The ten `REFUSED` docker-build rows therefore pass only when that checkout is not a clean `origin/dev`. On the desktop the worktrees sit on branches ahead of `origin/dev`, so they always deny there. The board checkout was detached at `origin/dev` and clean, so the guard correctly allowed all ten. The test's own `test_latest_from_a_clean_origin_dev_checkout_passes` pins that allowed case with a temp checkout, which contradicts the `REFUSED` rows whenever `ROOT` is clean dev.

Confirmed on the desktop, 18:23 Central (`guard-desktop.log`): a scratch clone detached at `origin/dev` `c0128cea1`, clean. `pytest tests/test_bash_guard.py`: 10 failed, 200 passed, the same 10 rows. With `refs/remotes/origin/dev` moved to `HEAD~1`: 210 passed. A direct `bash_guard.hook()` call from the clone returns nothing (allow) for both `docker build -t vision-picar-ros:latest service/slam` and `... .`; `clean_dev_checkout('<clone>/service/slam')` returns `''`.

Next step: run the docker-build rows from a checkout that is not clean dev, independent of where the suite runs. Either move them to a test that uses the existing `checkout` fixture with one commit ahead (as `test_latest_from_a_branch_is_refused` does), or pass `cwd=str(tmp_path)` for them (no checkout there, so the guard denies). Proof: the file passes in a scratch clone detached at `origin/dev` (today 10 failed) and on a branch worktree, both on the desktop; red first by pointing those rows back at `ROOT` in the clean clone.

## 3. The two UI failures

### `test_ui_room_names.py::test_the_editors_states_meet_3132s_bars`

Verdict: the test. The cause is established.

The suite's log cut the dict after M5. M2, M3 and M5 were empty and M4 was not wide (390 = 390), so by elimination the failing bar had to be M7, `JS_MOVING`: any animation or transition running at that instant with a duration over 10 ms.

The board reproduced it with the full dict (`board-ui/`, the Jetson, 15 W, 18:30:15 to 18:36:32 Central, `-vv`): 4 of 10 failed idle and 3 of 10 loaded. Every one reads `'M7': [{'name': 'toast-out', 'target': 'div.toast.ok.leaving'}]`. `_open()` connects the robot and the brain, and each shows an "ok" toast (`app.js` lines 2543 and 6204). `showToast()` in `web-twin/js/ui.js` adds `leaving` 3,200 ms after it appears, and `toast-out` runs 0.2 s. On the board the three `_bars()` passes (each runs axe) take long enough that the "split" measurement often lands inside that 0.2 s exit. The page is not broken; a one-shot exit animation was caught mid-flight.

On the desktop, 18:26-18:28 Central, it passed 5 of 5 alone and 2 of 2 in its module (5 passed each), so the desktop never lands in the window. The earlier board rerun after the suite (5 passed) was luck at about 40%.

Next step: before each `_bars()`, wait until `#toast-stack` holds no toast (a `wait_for_function`, timeout 6 s), so M7 still catches any continuous animation. Proof: 20 idle and 20 loaded runs on the Jetson with 0 failures (today 7 of 20 failed). Red first: call `_bars()` 3.25 s after the brain connects, without the wait, and see M7 name `toast-out`.

### `test_ui_lab.py::test_a_video_plays_in_place_from_a_fresh_link`

Verdict: the test's fixed 1,500 ms wait is the mechanism; why the board missed it in the suite is not established.

The flow: Play mints a link to `/health?obj=...`, which is JSON, so the `<video>` errors and `control/evaluations.js` mints one fresh link. The test waits a fixed 1,500 ms and wants two link requests. In the suite only the first had come.

The board did not reproduce it (`board-ui/`, `board-lab/`): 0 of 20 failed in the UI series, and 0 of 20 with a plugin that timestamps each link request (18:40:18 Central onward). The second request came 52-72 ms after the first idle (10 runs) and 83-132 ms loaded (10 runs), more than ten times inside 1,500 ms. On the desktop, 5 of 5 alone and 2 of 2 in its module passed. The board's own module run after the suite passed 26 of 26.

What differs in the suite is position: it was test 389, after about 380 UI tests in the same session-scoped browser. I did not test that and do not claim it. A first plugin attempt broke the test (my wrapper took Playwright's `request` as the handler); those 20 runs are discarded, not counted, and their logs are not kept.

Next step: replace the fixed wait with a poll on `asked` (`page.wait_for_function` or `expect.poll` until two requests, timeout 5 s), then hold 1,500 ms more and assert it is still exactly two, so the "once, never in a loop" half is kept. Proof: the test passes in a full `tests/test_ui*.py` run on the Jetson in suite order, and red first with the app's `reminted` guard removed (it must then see more than two).

## The board afterward (18:43 Central)

15 W; `picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active; `picar-local-vlm` inactive; the desktop session active; no container; no busy loop and no pytest left; `~/bench-385EG/repo` at `c0128cea1`, `origin/dev` `c0128cea1`, `git status` clean. The scratch folder `~/bench-385EG/diag` I made is removed. The board lock is FREE; each of the three runs took it with `board_lock.py run` and released it at exit. Nothing was stopped or restarted.

## Files here

* `diag385.py`, `diaglab.py`: the observation plugins. `board_runs.sh`, `board_ui.sh`, `board_lab.sh`: the board scripts.
* `board-dead-route/`: `runs.log`, per-set `*.jsonl` (one row per run: raise time, stale-zero time, sender counts, the board's setpoints after the cut), the five failing runs' logs and one passing one, the lock's output.
* `guard-desktop.log`: the scratch-clone run.
* `desktop-ui/`: the desktop UI reruns.
* `board-ui/`: the board UI series, every failing log, one lab log, the lock's output.
* `board-lab/`: the lab link timings.
* Hostnames and lock tokens are redacted.
