# Handoff 2026-12-12: cloud orchestrator (ros-alignment scope)

From session_01JbXvZpkHpmTVakzA1EyLke at 201.5K tokens, lineage 7 of 8, so the user starts the
successor. No worker running, no claim held, no record owed.

## Standing orders

* 2026-12-12 ~14:40 UTC, the user: "You get one agent". The 12-06 pause on this scope is lifted;
  slots 1. Start the worker on your first turn. This order is newer than the skill's "no weekly
  reading, half your slots" rule, so run the one slot.
* 2026-12-09, the user (relayed by another session): the "Write as me" rules, now in CLAUDE.md.
  Outward text (posts, PRs, public docs) has no clock times and nothing about the Rover's board.
* 2026-12-07, the user: no scheduled check-ins while paused. A paused scope waits for the user's word.
* 2026-12-05, the user: one cloud worker at a time.
* Rover work runs only in the Rover and missions desktop sessions (CLAUDE.md 3c). Do not brief it here.

## Workers

* session_01JbXvZsYH6Tyd4MM66YucC8: 3.175.I, opus, started 2026-12-12 14:43 UTC, estimate 6 h,
  first in the push queue. The user said "Start the 3.91.C worker from here"; 3.91.C has only a
  Rover run left, so the slot went to 3.175.I, the first cloud step in the queue. Thermos is required
  (it writes the stored inventory). Its `mission_runner.py` edit may meet 3.373.B's.

## Questions open

* 3.307.C (about 5 houses on the MuJoCo body, $5 cap) waits only on the user's yes to spend. Ask
  it as one pop-up when the queue above is done. Recommendation: run it.

## Quota

12-12 14:40 UTC: five_hour `allowed`; seven_day not shown (the week reset about 12-12 13:00 UTC).
No timed wake is scheduled.

## Ledger

| 12-12 | ...pkHpmTVak | ...sYH6Tyd4MM66YucC8 | 3.175.I | opus | 6 h | 14:43 | | running | |

## Learned

* The board reads only `dev`. A Touches cell with prose reads unknown or conflicts.
* `send_message` cannot reach a `local_` desktop id. DESKTOP-QUEUE.md is the only route.
* A `/clear` drops this session to about 102K but keeps lineage 7, so its next handover still
  needs the user. A session the user starts is lineage 0 and hands over on its own.
