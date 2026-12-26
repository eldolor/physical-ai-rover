# The December 23 nightly's failure, run again (3.76 N1.1, December 23, 2026)

Desktop simulator numbers, under the exclusive desktop lock (`--priority
normal`), at `da8f36490` (it holds the night's `05077aa68`; nothing between
them touches the test or `robot/interface.py`). The night failed
`test_a_guarded_verb_on_the_wall_clock_stops_at_an_aged_line`: 0.573 cm past
the line against a 0.5 cm bar.

The test ran 10 times alone, then its file once in pytest's order.

* `alone.jsonl`, `module.jsonl`: every guarded verb the test made, its
  overshoot in cm (`body.true_m() - 0.30` right after `carry_out_verb`
  returns), its end and its wall time. In `module.jsonl` the `no_feedback` row
  at -30.0 is the next test's verb, which the plugin also caught; it is not an
  overshoot.
* `load.txt`: the load after each run. `rc.txt`: each run's exit code.
* `triagelog376.py.txt`, `run.sh.txt`: the pytest plugin (it wraps the helper
  and changes no test) and the runner.

The result is in 3.76 ("N1.1's guard test failed in the nightly").
