# The first nightly's two failures, run again (3.396.B, December 22, 2026)

Simulated-board numbers from the desktop, under the exclusive desktop lock
(`--priority normal`). The night ran `b682af1d5` and failed
`test_5_turns_are_unbiased_and_within_the_measured_band[90]` (mean of ten
-2.133 degrees against 2.0) and `test_a_plan_may_keep_the_short_start_window`
(0.833 s against 0.8 s).

Each failing test ran 10 times alone, then each test file once in the order
pytest collects it, at two commits:

* `night-*`: `b682af1d5`, the night's commit.
* `dev-*`: `eda85b5b3`, which adds 3.397's fake-board change (`sim/fake_esp32.py`).

Files:

* `*-alone-T1.jsonl`: every `turn_errors()` call of the turn test, alone. `errs`
  is each turn's error in degrees, `mean` the mean of ten.
* `*-alone-T2.jsonl`: every `carry_out_verb()` the stall test made, alone, and
  how long it took.
* `*-module-*.jsonl`: the same, for the whole file in its order.
* `*-load.txt`: the load after each run.
* `triagelog.py.txt`, `run.sh.txt`: the pytest plugin that logged the values
  (it wraps the two helpers and changes no test) and the runner.

The results and what they mean are in 3.25 ("The nightly of December 22,
2026"), 3.353 ("H. Log") and 3.396 (B's record).
