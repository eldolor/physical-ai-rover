# 3.385.E criterion 9 and 3.385.G: the second joint board suite on the Jazzy image (the Jetson, 15 W, JetPack 7.2.1)

Written 09:04 Central, December 20, 2026, before the run. Weekly usage 13% at the start (all models; 09:02 Central). The desktop's planned reboot is done: it came up at 09:00:33 Central.

## The bar (cited, unchanged)

From "The second joint board suite on the Jazzy image: its bar" (`docs/plans/ros-alignment/3.385-jetpack-72.md`, written December 20 before the run):

* How: serial `pytest tests/ -q -rs` as 3.33 ran it, on the Jetson at 15 W, desktop off (multi-user.target), `picar-stack` and `picar-ngrok` stopped, the local VLM as found, `PICAR_ROS_IMAGE=vision-picar-ros:plan-3.385-jazzy`, from a fresh checkout of `origin/dev` at the commit that carries the four fixes.
* The bar: 0 failed, 0 errors, every skip named.
* A fail stays FAILED. Nothing is rerun to pass; a failure may be rerun alone afterward only as diagnosis, recorded as such.

MET means E's criterion 9 is met and G's suite is met. Otherwise both stay FAILED on it.

## The setup

* The commit: `b673f8f52644f77715c9c36017487f0faa1e2f76`, `origin/dev` on the desktop after `git fetch` at 09:02 Central. It carries the four test fixes: (a) `9909a48ee`, `b0d463721`, `a69d50fc7`, `1a791ca76`; (b) `005d2de5a`, `04628e82a`; (c) `ee8406a77`, `04628e82a`, `3e8bf1442`, `1a791ca76`, `b673f8f52`; (d) `dc80cbbcf` and `a747085cc`.
* The checkout: a fresh one at `~/bench-385EG2/repo` on the board, from a git bundle made on the desktop (`refs/eg-bundle/dev` at the commit, a temporary ref deleted after the bundle was written; 306 MB). Set up as the bar says, the same as the first joint run:
  * `git init`, `remote.origin.url` the bundle file, `remote.origin.fetch` `+refs/heads/*:refs/remotes/origin/*`.
  * `refs/remotes/origin/dev` fetched from the bundle at the commit; `refs/remotes/origin/HEAD` a symbolic ref to it.
  * A local identity: `user.name` "vision-picar bench", `user.email` "bench@localhost".
  * HEAD detached at `origin/dev`; `git status` clean.
* Linked in, the same 24 links as `~/bench-385EG/repo`: the board's `.venv`, the YOLOE and two MobileCLIP weight files, and 20 bench walks under `recordings/`. `~/vision-picar` and `~/vision-picar-service` are not touched. Python 3.12.3 and OpenCV 4.11.0 in the `.venv`.
* The image: `suite.sh` exports `PICAR_ROS_IMAGE=vision-picar-ros:plan-3.385-jazzy` (`1a8fd4c62c9f`), checks the tag exists before the run, and logs every container start with `docker events` to `docker-events.log`.
* The board as found (09:02 Central): 15 W; `graphical.target`, gdm active; `picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active and enabled; `picar-local-vlm` inactive and disabled; no container; `:latest` and `:dev-5dc263141dda` at `1b6eefda80e3`, `plan-3.385-jazzy` at `1a8fd4c62c9f`; no pytest; load 0.12; MemAvailable 6,010 MB.
* The conditions: `multi-user.target` during the run and `graphical.target` after; `picar-stack` and `picar-ngrok` stopped and put back as found; `picar-metrics` and `picar-backup` left running; the VLM left inactive and disabled.
* The board lock: a `board_lock.py hold` from the desktop (09:02 Central, max 9 h), and the script's own `board_lock_check.sh` keeper under that token.
* The command: `suite.sh` here (a copy of `EG/suite/suite.sh`; only the folders changed), started with nohup. Nothing else runs on the board during the run; I check its log tail every 20 to 30 minutes.

## Results

Run 09:04:46 to 14:53:52 Central, December 20 (20,946 s). Logs from the board: `pytest.log`, `series.log`, `docker-events.log`.

* The board at the start (`series.log`): 15 W; desktop, `picar-stack`, `picar-ngrok` and the VLM inactive; no leftover container; image `plan-3.385-jazzy` at `1a8fd4c62c9f`; MemAvailable 6,487 MB.
* Serial `pytest tests/ -q -rs`, rc 0: 10,662 passed, 0 failed, 0 errors, 189 skipped, 5 xfailed, 28,704 warnings in 20,927 s (5 h 48 min 47 s).
* Containers: one start in the run, from `vision-picar-ros:plan-3.385-jazzy` (`docker-events.log`).
* Skips: 189 in 127 `SKIPPED` lines, every line with its reason. The same reasons as the first joint run plus one: `tests/test_ui_joystick_3335.py`, "UI_SHOTS=<dir> keeps the screenshot", an opt-in screenshot test that came to `dev` after `c0128cea1`. The first joint run had 188.
* During the run: the desktop restarted twice for its BIOS work (back 10:59:29 Central). The run was started with nohup on the board and did not depend on the desktop; the board stayed up throughout. My checks from the desktop were read-only (`kill -0` on the pytest pid, log tails, `uptime`).

Verdict: MET. 0 failed, 0 errors, every skip named. E's criterion 9 is met and G's suite is met.

## The board after the run

Torn down 14:53:54 by the script's exit trap. Checked from the desktop at 15:03 Central: `graphical.target`; `picar-stack` and `picar-ngrok` active; the VLM inactive; no container; `:latest` and `:dev-5dc263141dda` at `1b6eefda80e3`, `plan-3.385-jazzy` at `1a8fd4c62c9f`; MemAvailable 6,041 MB; the board lock free. As found. The checkout `~/bench-385EG2` stays on the board until F's cleanup, which is asked first.
