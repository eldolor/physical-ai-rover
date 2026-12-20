# 3.385 test fixes after the joint board suite (December 19, 2026)

The four test defects from `../diagnosis/NOTES.md`, fixed test-first. No product code changed. The plan's record is `docs/plans/ros-alignment/3.385-jetpack-72.md`, "Test fixes after the joint suite (December 19)".

## (a) The dead-route test

Change: the loop accepts either refusal (`advance()` raises, or the reader zeroed `_cmd` and `stale_zeroed` grew), then requires a new speed is refused. Refusal bar 0.45 s (proposed); the heartbeat judged on the board's setpoint log.

Desktop, December 19 (the desktop):

* 20 of 20 passed alone, 20:30 Central (counts only; the log was not kept).
* `dead-route/desktop-module.log`: `tests/test_board_http.py` in order, 3 runs, 24 passed each.
* `dead-route/desktop-failfirst.log`: both refusals disabled locally (not committed), 3 of 3 red, "a dead route never refused motion". With only `submit()`'s refusal disabled the test is also red ("DID NOT RAISE" on the new speed), as it should be: that refusal is what refuses a new speed. With only the reader's route check disabled, 3 of 3 passed. As committed, 3 of 3 passed.
* `dead-route/desktop-readerfirst.log` with `dead-route/readerfirst385.py`: the reader forced to win the race. The old test 5 of 5 red with the suite's message, the new test 5 of 5 passed.

Jetson runs: held until the bar is agreed.
