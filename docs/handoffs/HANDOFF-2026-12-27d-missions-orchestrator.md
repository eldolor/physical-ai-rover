# Handoff: missions orchestrator, December 27, 2026 (d)

*From `local_1d3ee1cd-8d82-4a38-b8b9-d43ff4ee9bb2`, at 238K tokens. Every number is the
desktop simulator's unless it says otherwise.*

## Standing orders

* Questions and results go to session management by SendMessage, nothing to the user (M76). One worker (M77). No
  paid model call. No Rover motion. Nothing goes to the Jetson from this work.
* Everything heavy stops by 12:45 AM Central. twin-ux (`local_0aee4420-38ac-4b05-85f5-e22653e42473`) is the other
  desktop user and has the desktop now. Ask it for a turn before a counted run, and never run beside a `ready`.
* The user is away until January 1.

## State

**3.444** (branch `plan/3.444-held-turn-unused`, `331b54d4f`, pushed, not on `dev`). It judges 3.374.C's unchanged fix
`44dfed1ca` against base `6e651461f`. The branch also carries all of 3.374.C's records.

| Bar | Verdict | Number |
|---|---|---|
| N1, finds | met | 100 held missions, 7 lost, 5 gained, 31 to 29; d + 1.96 SE = 0.088 against 0.10 |
| N2, scope | met | 55 of 55 identical |
| N3, surveys | met | 18 judged, nothing lost; the 14 capped on the base all end `exhausted` on the fix |

**3.374.C.** F2 and F3 FAILED (December 26). Blocks 8 and 9 (December 27): C7 met (19 of 55), **G2 FAILED** (16 missions
with a wrong arrival, at most 9; the older arm rerun has 10). C9 was not run. Nothing landed.

G2's two arms both ran on the fix and differ in `explore_floor_range`. So nothing has measured the fix's own wrong
arrivals. That is the next step.

## Next: 3.444.C, the last test of the fix

Not started: no step row, no bars, no code. Session management's terms (December 27), in its words:

> Choice 1, once, and it is the last. F2, F3 and G2 stay FAILED whatever it says, and `explore_floor_range` stays off by
> default. A miss closes the fix for good: 3.374.C is recorded as not landed and its claim is released.
>
> 1. The deciding comparison is the base against the unchanged fix with the keys as dev ships them, floor range off (A2).
>    A3 does not decide. Run it only if it costs little, and report it as such.
> 2. The bar is on missions with a wrong arrival, paired by start. Say before any run how large a rise it can detect with
>    the number of starts you choose, and take enough of them. 55 is probably too few with about 10 events. Use starts that
>    no 3.374 or 3.444 run has used, as far as the houses allow. Longer than 1.5 hours is fine if that is what a clear
>    answer costs.
> 3. A second bar: no look-alike becomes a wrong find. A third: finds of the real target in the same missions, with
>    3.444's form of margin.
> 4. The base repeats itself on a sample first, identical but for wall time, as in N2. No reading of the results before
>    every run is in.
> 5. The bars, the start list and the harness hash come to me by sha, with a fresh reader's answer, before any counted run.
>
> If all are met: C9, then landing under the four conditions I sent this morning, with G2's FAILED line added to what the
> section and MERGED-STATE say. If C9 fails, nothing lands.

The four conditions: (1) C7, G2 and C9 met, which G2's failure has replaced with the line above; (2) a fresh Sonnet reader,
given the diff, the section and the numbers but not my conclusion, agrees that landing is right, asked in particular about
N1's lost finds and the contacts (580 to 620); (3) `/code-review` and the Thermos pass recorded for the merged branch, and
`ready` passes; (4) the section and MERGED-STATE say plainly: F2, F3 and G2 FAILED; N1 met at 0.088 against 0.10, 31 finds
to 29, which does not rule out a small loss; contacts 580 to 620, not explained; the 14 capped surveys that now end
`exhausted`. Then send session management the sha: it releases 8a for body-agnostic.

**Settle first with session management: "as dev ships them" and "A2" are not the same.** `dev` ships
`arrival_low_target` off and `explore_floor_range` off, which is A0. A2 has `arrival_low_target` on. A0 has almost no
events on this target (B's rows: 2 wrong arrivals and 1 find in 55), so it cannot size a bar. My proposal: A2 decides, as
session management named it, and A0 is reported or left out. Say so in the message with the bars.

**A draft to start from. It is mine, nobody has read it, and nothing is decided:**

* **Only missions with a held turn can differ.** N2 showed that for A2-graze. So the fix runs the held ones, and a sample
  of the others must be identical on the fix, look-alike placed.
* **L1, wrong arrivals.** The first 200 base missions with a held turn, in list order, capped ones included. Leaving them
  out would hide the fix's risk: the base stands still there, and the fix goes on and can reach the look-alike.
  `d = (starts with a wrong arrival on the fix only - on the base only) / 200`, met when `d + 1.96 SE < 0.08`.
* Its pass chance, exact, computed the way 3.444's N1 table is, by the share of missions that flip:

  | Flip | no true rise | 5 points | 8 points | 10 points |
  |---|---|---|---|---|
  | 10% | 94.5% | 30.9% | 4.4% | 0.4% |
  | 12% | 90.5% | 26.4% | 3.7% | 0.5% |
  | 20% | 71.7% | 16.5% | 2.8% | 0.6% |

  With N1's own form (100 missions, 0.10) a true 8-point rise passes 11% of the time at a 12% flip rate.
* **L2, no wrong find.** The identity check here is the simulator's geometry, which never errs. So L2 can hardly fail, and
  the section must say that.
* **L3, finds,** N1's form and margin over the uncapped missions of the same 200.
* **What is known:** in the A2 look-alike rerun (on the fix) 24 of 55 missions had a held turn, and 8 of the 10 with a
  wrong arrival are among them. Against B's rows, which are older code without the fix, 1 of the 24 changed. That is a
  hint, not a result.
* **Time (my estimate, four workers):** 570 base missions at 1.4 worker-minutes each is about 3.3 hours if 35% have a held
  turn; the fix 1.2 hours; the repeat 20 minutes. About 5 hours, in pieces.
* **Starts:** 511 of 3.444's list of 900 were never run. New ones come from the same picker with new salts, less every
  start in 3.374's and 3.444's `results/`. The houses repeat; the look-alike's cell is seeded by the house, so two starts
  of one house share it.
* **The harness is a new file.** `unused.py`, `pair.py` and `diagnose.py` stay frozen: 3.444's rows are marked with their
  hashes. Hold the end thread still, as 3.444 does. `judge` reads `arrived_wrong` as a count of frames; the bar needs
  missions.

## Trees and claims

* Run from `.claude/worktrees/agent-a28400a590f2800af` (3.444's branch). Keep `pair-base-3374`, `pair-fix-3374`,
  `pair-f4-3374` (nobody edits them), `agent-a5d1f8369fe78c747` and `agent-a84b49fe9beadbf9f` (untracked rows).
* I release the claims 3.444 and 3.374.C with this handoff. Claim both before any work.
* C9: `live.py ... --arm A3` from the fix's tree, exclusive lock, image `vision-picar-ros:plan-3.424`. The stack sets no
  vision URL, so it makes no paid call.
* body-agnostic's 3.446.B changes the simulator's distances and may land first. The two run trees stay on their commits.
  If 3.374.C lands after it, the pins are ours to move. Whichever of 3.374.C and 3.413.A lands second runs
  `test_the_5_cm_numbers_are_the_recorded_ones` again.
* The branch merged with `dev` without a conflict on December 27. Run-time code: `brain/explore.py` only.

## Then, in order

* **3.373.F part 2**, parked, `plan/3.373-replay-other` (`f87fe88d0`), no claim; `HANDOFF-2026-12-26b-missions-orchestrator.md`,
  "Then, in order", has what is open.
* **3.369.J** (bars to session management first), then **3.373.G** (the walks Lambda before the Lab page). Write to twin-ux
  before anything touches `robot/server.py`, `control/brain_server.py`, `control/remote_robot.py` or `web-twin/`: 3.399.R
  edits them. I told it that G does not start before December 28.

## Open

* Questions: the A0 or A2 one above.
* `local_80cda37a` and `local_2408d715`, the earlier missions sessions, are not archived. Session management has the second.

## Quota

Weekly 28% at 11:10 AM Central, December 27. It resets January 2, 7:00 AM Central.

## Learned

* 3.444's worker estimated 35 minutes for the base surveys. They took 86, because 14 of them ran to the cap.
* Read what both arms of a guard have in common before calling it a guard of a change. G2 never tested the fix.
* The harness prints every mission to stderr. Send both streams to a file, or the whole list lands in your context.
