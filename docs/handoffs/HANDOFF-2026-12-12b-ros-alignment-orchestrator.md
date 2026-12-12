# Handoff 2026-12-12b: cloud orchestrator (ros-alignment scope)

From session_01JbXvZq2g49hwuCMKmBUUSL at 188K tokens, lineage 0 of 8. The user asked for a fresh
orchestrator and starts it. No record owed; no claim held by the orchestrator.

## Standing orders

* 2026-12-12, the user: "bring the number of workers down to 0 after 3.335.b gets done. And
  let's talk about it before you start another unit of work." After 3.335.B lands, slots 0; no
  step starts until you and the user have talked it through. Written in the scope file.
* 2026-12-12, the user: "Hold 3.307.C for now". Do not ask about it until the user raises it.
* 2026-12-12, the user: MuJoCo work waits on recalibrating the replacement Rover (late January
  2027; run-book 3.331: about 8.9 h of runs, about 26 h of the user's time with charging).
* 2026-12-05, the user: one cloud worker at a time.
* Rover work runs only in the Rover and missions desktop sessions. Do not brief it here.

## Workers

* session_01JbXvZszvUgcaChe5aqSdKh: 3.335.B (the demo recorder and its export in the simulator),
  opus, started 2026-12-12 18:59 UTC, estimate 6 h, first in the push queue. Risky (writes
  recorded data, robot server): Thermos required. Answered: pyarrow goes in an optional
  `requirements-demos.txt`; the parquet round trip skips without it, and the worker runs it once
  with pyarrow and records that run. Its rows must keep 3.373's scan, depth and odometry shapes.
  On its report: check the branch, then "push to dev", bookkeeping, archive it, slots to 0.

## Questions open

None. 3.307.C is held by the user.

## Quota

12-12 22:16 UTC: five_hour `allowed`; seven_day not shown. No timed wake scheduled.

## Ledger

| 12-12 | ...pkHpmTVak | ...sYH6Tyd4MM66YucC8 | 3.175.I | opus | 6 h | 14:43 | 18:57 | done: I1, I4 FAILED; record only, `4e28f0f4f` | about 7 h |
| 12-12 | ...q2g49hwuC | ...szvUgcaChe5aqSdKh | 3.335.B | opus | 6 h | 18:59 | | running | |

## Learned

* 3.175.I's rule was always on and worse than a same-base control on three measures; like E and
  F, only its record shipped. Its code stays on `plan/3.175-i-place-history` for 3.175.J.
* The bars of 3.175 were written against B-fix; dev has moved since (seed 23 -> 48). A same-base
  control run is what made the verdict clear. Ask for one when a base has moved.
* `plan/3.175-i-record` is queued for the desktop to delete.
