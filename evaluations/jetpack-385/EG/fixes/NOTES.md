# 3.385 test fixes after the joint board suite (December 19, 2026)

The four test defects from `../diagnosis/NOTES.md`, fixed test-first. No product code changed. The plan's record is `docs/plans/ros-alignment/3.385-jetpack-72.md`, "Test fixes after the joint suite (December 19)".

## (a) The dead-route test

Change: the loop accepts either refusal (`advance()` raises, or the reader zeroed `_cmd` and `stale_zeroed` grew), then requires a new speed is refused. Refusal bar 0.45 s (proposed); the heartbeat judged on the board's setpoint log.

Desktop, December 19 (the desktop):

* 20 of 20 passed alone, 20:30 Central (counts only; the log was not kept).
* `dead-route/desktop-module.log`: `tests/test_board_http.py` in order, 3 runs, 24 passed each.
* `dead-route/desktop-failfirst.log`: both refusals disabled locally (not committed), 3 of 3 red, "a dead route never refused motion". With only `submit()`'s refusal disabled the test is also red ("DID NOT RAISE" on the new speed), as it should be: that refusal is what refuses a new speed. With only the reader's route check disabled, 3 of 3 passed. As committed, 3 of 3 passed.
* `dead-route/desktop-readerfirst.log` with `dead-route/readerfirst385.py`: the reader forced to win the race. The old test 5 of 5 red with the suite's message, the new test 5 of 5 passed.

Review: `/code-review` and the Thermos pass on `49d4bf1ed`; fixes in `5fbcca5ff` (heartbeat looked for after the last delivery, the new speed's refusal names the web route). `dead-route/desktop-after-review.log`: 10 of 10 and the reader-first probe 5 of 5 passed after them. The bar was agreed by a second reviewer before the board runs.

Jetson runs (the Jetson, 15 W, December 19, 20:41:54 to 20:52:50 Central; `dead-route/board/`, script `dead-route/board_runs.sh`, plugin `dead-route/fix385.py`): 200 of 200 passed. Idle 100: all by `advance()`, refusal 0.301-0.302 s, heartbeat gap 0.200-0.211 s. Loaded 100: 94 by `advance()`, 6 by the reader; refusal 0.251-0.307 s; gap 0.200-0.213 s. 0 refusals over 0.40 s, 0 gaps over 0.22 s. Refusal times start when `refuse()` returns (the test's origin); the diagnosis's started before it, about 40 ms earlier.

## (b) test_bash_guard's ten docker-build rows

Change: the ten `REFUSED` rows that run `docker build` onto `:latest` now run from a module-scoped checkout one commit ahead of `origin/dev` (`ahead_of_dev`), the branch case they describe. Every other row still runs from the suite's checkout. `tools/bash_guard.py` is unchanged; it follows 3.150's rule.

`bash-guard/desktop.log` (the desktop, December 19), a clone detached at `origin/dev` `904ca7a8d`, nothing under `service/slam` changed:

* red first, the old test (origin/dev's, the rows run from the clone itself): 10 failed, 200 passed, the same ten rows as the board suite;
* the fixed test copied in (HEAD still `origin/dev`): 210 passed;
* the fixed test in the branch worktree (`5fbcca5ff`, ahead of `origin/dev`): 210 passed.

## (c) Room names' M7

Change: M2-M5 as before; M7 waits for an empty `#toast-stack` (12 s) before it is measured. Review moved the wait from before every check to before M7 only, so toasts are still judged by M2-M5.

* `room-names/desktop.log`, `room-names/desktop-after-review.log` (the desktop): the probe red first 5 of 5 (M7 names `toast-out` when measured 3.25 s after the brain's toast appeared), clean after the wait; the fixed test 3 of 3 alone; the module 5 passed.
* `room-names/board/` (the Jetson, 15 W, 20:54:28 to 21:04:20 Central; script `room-names/board_runs.sh`): the probe 3 of 3 the same; the fixed test 20 of 20 idle and 20 of 20 loaded (load 2.9-8.0). The copied file's sha256 starts `eb3edfdcd1694128`, `b75f5c932`'s.

## (d) The Lab video test

Change: poll up to 5 s for the second link request, hold 1,500 ms, and want exactly two.

* `lab/desktop.log` (the desktop): `reminted` guard removed (not committed), 3 of 3 red; as committed 5 of 5 green, the module 26 passed.
* `lab/board-head/` (the Jetson, 15 W, December 20, 07:18:11 to 07:51:39 Central; script `lab/board_ui_head.sh`): a clean clone of `3a8486cb5`, every `tests/test_ui*.py` in order: 587 passed, 1 skipped, 0 failed. The Lab test at position 128, room names at 435.
* `lab/board-run1/` (the Jetson, 15 W, December 19, 21:05 to 21:38 Central; script `lab/board_ui_all.sh`): the two fixed UI files over `c0128cea1`, 587 passed, 1 skipped. My session ended before the script wrote its rc and end lines; the board checkout came back clean and the lock was released.
* The suite's position (389 of all `tests/`) is not repeated by a UI-only pass.

## The board afterward (December 20, 07:53 Central)

15 W; `graphical.target`; `picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active; `picar-local-vlm` inactive; no container; no busy loop and no pytest left; `~/bench-385EG/repo` at `c0128cea1`, clean. My scratch folders (`~/bench-385EG/fix`, `~/bench-385EG/fixd`, `fixd.bundle`) removed. The board lock FREE. Hostnames and lock tokens are redacted in the logs here.
