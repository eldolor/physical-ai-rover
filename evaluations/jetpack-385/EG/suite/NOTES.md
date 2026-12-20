# 3.385.E criterion 9 and 3.385.G: the joint board suite on the Jazzy image (the Jetson, 15 W, JetPack 7.2.1)

Written 12:14 Central, December 19, 2026, before the run. Weekly usage 5% at the start (all models; 12:11 Central).

## The bar (cited, unchanged)

Criterion 9 (`3.385-jetpack-72.md`, Criteria): "the suite passes on the board, as 3.33 ran it." The amendment to criterion 9 (the user, December 19): the board suite runs ONCE, serial `pytest tests/ -q -rs` as 3.33 ran it, desktop off, 15 W, on the Jazzy image, from a checkout of `dev` that has both the fixes and G. That one run is judged for E's criterion 9 and G's suite at the same time. If it fails, E and G both stay FAILED on it; it is not rerun to pass.

| Criterion | Measured by | Bar |
|---|---|---|
| 9, the suite (E), and G's suite | `pytest tests/ -q -rs` from the board's `.venv`, serial, no live stack up | 0 failed, 0 errors; every skip listed and named. |

Individual failures may be rerun alone after the run ends, as diagnosis only, recorded as such. They never change the verdict.

## The setup

* The commit: `c0128cea1ea6b94cdf9e5f2408212e307fff413e`, `origin/dev` on the desktop at 12:11 Central. It has the 11's fixes (`1e2803c91`, `c0128cea1`) and G (`0cda50523`).
* The checkout: a fresh one at `~/bench-385EG/repo` on the board, from a git bundle made on the desktop (`refs/eg-bundle/dev` pointing at the commit, a temporary ref deleted after the bundle was written). What I set, so the checkout has what a normal clone has:
  * `git init`, `remote.origin.url` the bundle file, `remote.origin.fetch` `+refs/heads/*:refs/remotes/origin/*`.
  * `refs/remotes/origin/dev` fetched from the bundle at the commit; `refs/remotes/origin/HEAD` a symbolic ref to it.
  * A local identity: `user.name` "vision-picar bench", `user.email` "bench@localhost".
  * HEAD detached at `origin/dev`, as the fourth series and G ran (detached); `git status` clean.
* Linked in, the same 24 links as `~/bench-385G/repo`: the board's `.venv`, the YOLOE and MobileCLIP weights, and 21 bench walks under `recordings/`. `~/vision-picar` and `~/vision-picar-service` are not touched. OpenCV 4.11.0 and Python 3.12.3 in the `.venv`.
* The image. Every test in `tests/` that starts a ROS container reads one variable: `tests/test_urdf.py` line 44, `IMAGE = os.environ.get("PICAR_ROS_IMAGE", "vision-picar-ros")`, used by its `urdf` fixture (`docker run --rm -v ... $IMAGE`, no bridge needed) and its live fixture (which skips without a bridge). The other docker users in `tests/` exec into a running container (`test_brain_view_live`, `test_http_rate_live`, `test_ros_chain_live`) and skip with no stack up, or use fakes. `tests/demo_explore.py` reads `ROS_IMAGE` but is not collected (no `test_` prefix). The script exports `PICAR_ROS_IMAGE=vision-picar-ros:plan-3.385-jazzy` (`1a8fd4c62c9f`, built in G's board stage), checks the tag exists before the run, and logs every container start with `docker events` to `docker-events.log`, so the log shows which image each container came from.
* The conditions, as the fourth series: 15 W; `multi-user.target` during the run and `graphical.target` after; `picar-stack` and `picar-ngrok` stopped and put back as found (both active before); `picar-metrics` and `picar-backup` left running; `picar-local-vlm` inactive and disabled, left so; no listener on the stack's ports and no container at the start.
* The board lock: a `board_lock.py hold` from the desktop (12:12 Central, max 9 h), and the script's own `board_lock_check.sh` keeper under that token, which takes over if the hold ends first.
* The command: `suite.sh` here (a copy of E's `suite4.sh`; only the folders, the image variable and the events log changed), started with nohup.
* Playwright's Chromium is on the board from the third series. No download.

## Results

### The suite: FAILED (the Jetson, 15 W, 12:14:20 to 18:00:57 Central, December 19)

The run started 12:14:20 at `c0128cea1` (`origin/dev` `c0128cea1` in the checkout): 15 W, the desktop off, `picar-stack` and `picar-ngrok` stopped, `picar-local-vlm` inactive, no listener, no container, the Jazzy image present (`sha256:1a8fd4c62c9f`), MemAvailable 6,310 MB. It ran to the end with no stop.

Bar: 0 failed, 0 errors. Measured: 13 failed, 0 errors, 10,563 passed, 188 skipped, 5 xfailed. pytest's own time 20,752 s (5 h 45 min 52 s); 20,797 s in the script. Exit 1.

The Jazzy image, proven: `docker-events.log` holds one container start in the whole run, `image=vision-picar-ros:plan-3.385-jazzy` (the `urdf` fixture of `tests/test_urdf.py`). Its geometry tests passed on that image; the live half skipped with no bridge (15).

One thing I did during the run that I should not have: at about 13:42 I ran `pytest --collect-only` in the checkout on the board for 14 s to map failures to names (the run was near 12%). The 13 failures' ordering puts the two UI failures and the ten `test_bash_guard` failures before it; `test_board_http` ran a few minutes after it.

### The 13 failures, each from its traceback

* `test_bash_guard.py::test_a_rule_breaking_command_is_refused`, 10 cases, every `docker build` onto `vision-picar-ros:latest` with the repo as its context (`-t`, `--tag`, `--tag=`, `-t` joined, the bare name, `buildx`, two tags, `--context x`, `-H`, `-qt`). The hook answered nothing where the test wants "deny". Cause, proven: `tools/bash_guard.py`'s `clean_dev_checkout()` allows a `:latest` build from a clean checkout at `origin/dev`, and the test runs the hook with the repo itself as the context. The bench checkout is exactly that: HEAD equal to `origin/dev`, nothing changed, the setup this run asked for. The fourth series had no `origin/dev`, so the guard refused there for another reason ("not in a checkout with an origin/dev"). The desktop's worktrees sit on branches ahead of `origin/dev`, so the gate never sees it. A test defect: the test assumes the checkout is not a clean `dev`.
* `test_ui_lab.py::test_a_video_plays_in_place_from_a_fresh_link[chromium]`: after Play, the test waits a fixed 1,500 ms for the player's error to ask for a fresh link; only the first request had come (`asked` held 1 of 2). Likely cause: a fixed wait the board's Chromium did not meet at that point in the run. Not proven.
* `test_ui_room_names.py::test_the_editors_states_meet_3132s_bars[chromium]`: the "split" state broke one of 3.132's bars. pytest cut the dict short, and the bars it shows (M2-M5) are clean, so the failing bar is not in the log. Cause not established.
* `test_board_http.py::test_a_dead_route_refuses_motion_and_the_heartbeat_stops_the_wheels`: after the fake board's HTTP route was cut, no `WheelFeedbackLost` came within the test's 1.0 s window. Likely cause: a wall-clock window the board missed under the serial run's load. Not proven.

### Reruns after the run, diagnosis only (18:01 to 18:05 Central, under the lock, the services up; `rerun-alone.log`)

* The three non-guard failures together alone: 3 passed. Each module whole: `test_ui_lab.py` 26 passed, `test_ui_room_names.py` 5 passed, `test_board_http.py` 24 passed.
* `test_bash_guard.py` with `origin/dev` at HEAD, as in the run: 10 failed, 200 passed, the same 10. With `refs/remotes/origin/dev` moved to `HEAD~1`: 210 passed. Then put back at `c0128cea1`; `git status` clean.

These change nothing in the verdict.

### The skips, 188, every one named

Optional engines and tools: MuJoCo 34 plus 2 (`requirements-mujoco.txt`; one more for its venv, one for `import mujoco`), Chrono 10, Drake 3, Genesis 1, ffmpeg 13 plus 1, pyarrow 2 plus 1. Live stacks not up: the ROS bridge 15, the R4 stack 13, the robot server 8, docker with the local secret 6, the foxglove bridge 1, the `drive: ros` silence window 1. 3.370's re-measure at 5 cm: 56 (25 by line, 31 by module). Backend allowances: no odometry 6, nothing to close 5. Root needed: 2 plus 1. The firmware checkout 2. The labelled walks 1. Rule notes: `ultralytics` installed 1, `service/slam/` exists 1. `UI_SHOTS` 1. 3.248 criterion 6, a desktop bar skipped on the Jetson 1 (3.385.E fix11's new skip). No skip names a browser. All are 3.33's kinds, as in the fourth series, plus fix11's one.

### Verdict

E criterion 9: FAILED. G's suite: FAILED. One run, judged for both, per the amendment; not rerun to pass. None of the 13 points at JetPack 7.2.1, the GPU or the Jazzy image: ten are one test defect that a clean `dev` checkout exposes, three are timing or UI failures that pass alone and in their modules on the board.

### The board after the run (18:05 Central)

15 W; `graphical.target` and the desktop active (the script put it back at 18:00:59); `picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active and enabled; `picar-local-vlm` inactive and disabled, as found; no container; `:latest` and `:dev-5dc263141dda` unchanged (`1b6eefda80e3`), `plan-3.385-jazzy` unchanged (`1a8fd4c62c9f`); no pytest; the lock FREE (released 18:05:51). `~/bench-385EG` (the checkout and its bundle) is left on the board.

Logs: `pytest.log`, `series.log`, `suite.out`, `docker-events.log`, `rerun-alone.log`, `suite.sh`.

Ended 18:07 Central, December 19; weekly usage 6% (all models).
