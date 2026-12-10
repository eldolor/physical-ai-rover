# 2026-12-09: the evening's runs rebuilt as metrics rollups (3.367.E)

Before `picar-metrics` (3.366) ran, nine `running shoes` finds ran on the Rover in hardware mode, 20:06-20:51 CST on 2026-12-09 (02:06-02:51 UTC on 12-10), and a hand-started `tegrastats` log ran 21:07-22:57 CST. `tools/jetson/hw_backfill.py` rebuilds them in 3.366's rollup format, each marked `source: "reconstructed"` with a `provenance` naming its inputs by sha256. Times below are CST.

What exists and what does not:
* Per mission, from the brain's `report.json` (outcome, job, end) and the robot server's frame logs (`robot/frame_log.py`, all four files, each mission 100% covered): wheel commands sent, stops sent in place of a wheel command because the command route was stale, deliveries that ended in an error, command round trip (sent to answered), and the gap between lines read off the board.
* No hardware sample during any mission, except one reading by hand at 20:51:26 (`spot.json`, from `BOARD-BENCH.md`), in the last mission.
* The 21:07-22:57 stretch as day part 900 of UTC day 20261210 (`metrics-hw-day/20261210.p900.json`): temperatures, rails, CPU and GPU load, swap, and RAM used as `mem.ram_used` (not the logger's `mem.available`).

| Mission (start) | End | Outcome | Wheel cmds | Stale-route stops | Delivery errors | RTT mean / max (ms) | Board line gap max (ms) |
|---|---|---|---|---|---|---|---|
| 20:06:35 | 20:08:54 | cancelled | 3,984 | 0 | 3 | 27.6 / 118.1 | 75.0 |
| 20:13:54 | 20:16:08 | cancelled | 3,018 | 0 | 12 | 25.7 / 132.6 | 75.6 |
| 20:16:41 | 20:17:16 | cancelled | 712 | 0 | 3 | 22.9 / 107.7 | 78.0 |
| 20:28:05 | 20:30:24 | cancelled | 3,906 | 18 | 30 | 45.0 / 162.9 | 74.8 |
| 20:36:05 | 20:37:26 | cancelled | 2,124 | 45 | 52 | 46.8 / 220.5 | 70.0 |
| 20:38:00 | 20:39:56 | cancelled | 3,127 | 30 | 63 | 44.5 / 189.5 | 91.3 |
| 20:40:16 | 20:41:05 | cancelled | 994 | 0 | 24 | 43.7 / 180.8 | 69.1 |
| 20:41:13 | 20:42:21 | cancelled | 1,533 | 24 | 45 | 47.0 / 200.3 | 79.6 |
| 20:43:55 | 20:51:33 | cancelled | 13,898 | 198 | 173 | 46.3 / 200.1 | 80.4 |

The 21:07-22:57 stretch (6,461 rows, the stack up after the runs): tj 48.3-51.6 C (mean 50.0), `VDD_IN` 4,443-7,599 mW (mean 4,896), CPU busy mean of cores 0-91% (mean 16%), GPU load 0-23%, RAM used 1,917-6,673 MB, swap used 236-1,371 MB.

Checks (3.367 criterion 6): every count above equals an `awk` count of the same window in the same files; the day part's tj low and high equal the log's own min and max; a re-run writes byte-identical files; every file passes the route's `HwRollup` model.

Reproduce (the inputs are copies off the board, not committed: the frame logs are 90 MB):

    python -m tools.jetson.hw_backfill --missions <what-i-saw copies> \
        --frames frames-20261210T020241Z-89944.jsonl frames-20261210T022617Z-3932.jsonl \
                 frames-20261210T023132Z-8598.jsonl frames-20261210T024316Z-16410.jsonl \
        --tegrastats tegrastats-20261209T210746.log --spot spot.json --out .
