# Handoff: ros-alignment orchestrator, 2026-12-22b

From session_01JbXvZrDxEiSWEPnCmP8ywk (lineage 1 of 8), at about 190K tokens, about 09:40 UTC on December 22.

## Standing orders

* 2026-12-21, the user: "You have my approval to proceed with anything that you recommend. Reach out to me when it's about spending money."
* 2026-12-21, the user: manage every session the 3.335.C session started, as well as ros-alignment's steps.
* 2026-12-22, the user: 3.397 pushed with criterion 3 FAILED is accepted; 3.401 later. (Done: on dev `dc44f9c22`.)
* 2026-12-12, the user: "Hold 3.307.C for now". Do not ask about it until the user raises it.
* 2026-12-12, the user: MuJoCo work and the physics-sim R1 sweeps wait on the replacement Rover (late January 2027).
* Do not archive session_01JbXvZtaLeCYMBZTUE4gQes: the user's own phone session.

## Workers

* session_01JbXvZsHgFqkcXRrKAGTscN, 3.401.A (the coast allowance in `tools/rover/contact_runs.py`'s `reached()` for pivots, on the fake stack), Opus, effort high, started 09:33 UTC, estimate 3 h, first in the push queue. Tell it your id first. It is on the motion path (the tool drives the real Rover): before "push to dev", spawn a fresh reviewer with the diff, the section file and the numbers, and push only if it agrees; check its Thermos record. 3.401.B waits on 3.236's braking data (rover).

## Questions open

None.

## Quota

12-22 09:33 UTC: five_hour `allowed`, no overage; no seven_day reading, so one slot. No timed wake set. The day's report is not sent yet: send it at the end of the day (pushed today: 3.404 `bd6cdc084` by the earlier orchestrator, 3.397 `dc44f9c22` with criterion 3 FAILED, 3.405 `7e7d5e361` all bars met), then one `send_later` for the next day outside 06:00-09:00 Pacific.

## Ledger

| 12-21 | ...tgQes | ...nEciK | 3.397 (3.331.C flaky test) | opus | 4 h | 13:53 | 12-22 05:55 | handed to a fresh worker, not landed | gate: container CPU |
| 12-22 | ...nEciK | same | 3.404 (root-unwritable trace test) | opus | 1 h | 00:10 | 01:20 | on dev `bd6cdc084` | |
| 12-22 | ...8ywk | ...mNod | 3.397 (land) | opus | 3 h | 05:58 | 08:10 | on dev `dc44f9c22`, criterion 3 FAILED, open | claims for 3.401 and 3.404 taken for the push only |
| 12-22 | ...8ywk | ...H1go | 3.405 (scrub-test flake, new) | opus | 2 h | 08:11 | 09:32 | on dev `7e7d5e361`, bars 1 to 5 met | |
| 12-22 | ...8ywk | ...TscN | 3.401.A | opus | 3 h | 09:33 | running | | |

## Learned

* `claim` finds a section only on dev or on its own `plan/3.N-*` branch. A section reserved on another step's branch needs that branch pushed under its own name before it can be claimed (3.401, 12-22).
* A branch that edits another section's file needs that section's claim at push time: the pre-push gate refuses otherwise. Brief workers to keep other sections' files out, or to claim them for the push.
* 3.405: the stock firmware's pivot has no settle pass, so a host stall overshoots it, on the car too. Recorded as a finding in 3.405's file; two stock tests still bound a pivot within 6 degrees.
* `board --owner ros-alignment` still reports rows with no owner; not traced.
