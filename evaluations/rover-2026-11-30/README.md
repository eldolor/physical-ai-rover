# D-4 on the Rover, 2026-11-30 (board `62209dc2`)

Numbers and logs only, no map. Results are recorded in 3.247, 3.248, 3.249 and 3.228's files.

* `d4-results.md`: the session's running notes (every number, as taken).
* `tilt0b.log`, `tilt0b-2.log`: `/health` `tilt` every 0.5 s (t, state, front_drop_cm, rear_drop_cm,
  baseline pitch, baseline roll, trips). The first log is the two hand passes that showed nothing; the second
  is the stack-up pass (nose down at 55-71 s, left up at 88-103 s).
* `raw_tilt.log`: the raw serial frames once a second, stack stopped (ax, ay, az; |a|; gx, gy, gz).
* Left on the board, not copied (it went off first): `~/d4-mon.jsonl` (robot `/health` and brain
  `/mission/status` every 1 s), `~/.vision-picar-tunnel.log`, `~/b1-*.npz`, `~/b1-all.log`.
