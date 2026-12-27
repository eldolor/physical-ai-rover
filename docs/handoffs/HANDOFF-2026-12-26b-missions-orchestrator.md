# Handoff: missions orchestrator, 2026-12-26 (b)

From `local_2408d715-d266-4dbc-8d61-c39d58e340e2` (desktop), over its context limit.

## Standing orders

* Session management is `local_896d9289-8dae-4c64-bbf9-aeefc00549d1` (M64). Reports and questions
  go there by `SendMessage`; nothing goes to the user (M76). They are away until January 1 (M67).
* One worker (M77). No paid call before the user's yes on its cost.
* No run beside anyone's `ready`. Runs stop by 12:45 AM Central.
* twin-ux (`local_6132fa8b-b561-4bc2-b09b-da8b6679f646`) has the desktop from 6:40 PM Central for
  about 70 minutes: 3.399.Q's counted runs, then its `ready`. Write to it first; it answers when that ends.

## 3.374.C: blocks 1 to 5 ran, F2 and F3 FAILED

Branch `plan/3.374-centre-band` at `8588ce00f`, no worker, claim released. Desktop simulator, base
`6e651461f` against fix `44dfed1ca`. I recounted the rows. Its section has each block's entry.

* **Met:** F0, F4, F5, and block 1's control. The base side is whole: 593 missions, 83 with a held
  turn, 8 capped (5 surveys, `A0-tall`, `A3-graze`, `A3-low`).
* **Block 5** (houses, surveys, A2-low, A2-graze; 428 missions, 0 errored): the five capped surveys
  all end `exhausted`, with 7 held turns each against about 39,900.
* **F2 FAILED: 8 clean missions differ**, 7 in A2-graze and 1 in A2-low. In all 8 the `path` is the
  same on both sides. What differs is `end_target_m`, by 0.8 to 3.9 cm, and in one mission the
  contacts. Six are `found`, two `out_of_budget`. A2-graze had no control, so nobody knows whether
  two base runs differ there too. That is a guess to test, not a finding.
* **F3 FAILED: 2 finds and 1 room lost.** A2 graze `procthor:val:4` 21.5 15.5 210, and
  `procthor:val:5` 3.5 15.5 240 (it ends 0.151 m from the target, `exhausted`). Survey 431's living
  room: 98.8% to 93.8%, bar 95%. Each had held turns on the base, so the fix may have cost them.
* The rows: `evaluations/arrival-3374/results/pair/failed-block5.jsonl`, `compare-block5.json`.

**Next, my recommendation to session management (its answer goes to you):** both stay FAILED as
written. Blocks 6 to 10 wait. One fresh Sonnet worker diagnoses, with uncounted rows in a folder of
their own, never over the counted ones:

1. A2-graze a second time on the base (about 12 min): do the same fields move with no fix?
2. The two lost finds, three times on each side, with the trace: which held turn ends the approach,
   and what the base did next that found the target.
3. Survey 431: which labels change, read from the rows first.
4. Write what would refute each reading before running it. Then a second opinion. A changed fix
   needs new rows on the fix side only; the base side stays good if `pair.py` does not change.

Keep as they are: worktrees `pair-base-3374`, `pair-fix-3374`, `pair-f4-3374` (`528d78772`, F4's), and
`agent-a5d1f8369fe78c747`, which holds the untracked void rows of block 1's first attempt.
`pair.py` is frozen: a change to it makes every base row unusable.
Whichever of 3.374.C and 3.413.A lands second runs `test_the_5_cm_numbers_are_the_recorded_ones` again.

## Then, in order

* **3.373.F part 2**, parked, `plan/3.373-replay-other` (`f87fe88d0`), no claim. Open: a second reader
  for the bars; whether the course may move explore outside `robot/safety.py` (the last two of us
  lean to yes, with contacts never compared between the policies); one explore mission timed before a go;
  both reviews; the vision replay's cost. `ReplaySafety` replays a held FACE as a refusal, and older
  explore records lack the odometry the fix reads before a turn (read, not run).
* **3.369.J** (bars to session management first; amendment 3 has its limits), then **3.373.G** (the
  walks Lambda before the Lab page; its row has the order).

## Questions open

One, with session management: the diagnosis above before any more blocks.

## Quota

Weekly 21% at 6:39 PM Central, December 26; it resets January 2, 7:00 AM Central.

## Learned

* A harness needs one real mission through it before a counted run. Two reviews missed that
  `pair.py` failed every mission before its first tick, and that it read those rows as good.
* Block times: 1 took 1 h 52 min (the five capped surveys), 2 to 4 with F4 57 min of run time,
  5 took 34 min. The estimates in the section are high for the arms.
* The app refuses `start_session` here, so workers are background agents. A successor cannot resume
  them, and a worker's claim is its orchestrator's: release it before the handoff.
* Worker rules, for reuse: `missions-worker-rules.md` in the session notes folder of
  `local_ee67dd84-9ec1-450f-af8c-491538e46e14`, outside the repo. Its orchestrator id is old.
