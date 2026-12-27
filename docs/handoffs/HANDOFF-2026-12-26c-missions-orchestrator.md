# Handoff: missions orchestrator, 2026-12-26 (c)

From `local_80cda37a-6e25-40fb-9c56-207810ffa5f9` (desktop), over its context limit.

## Standing orders

* Session management is `local_896d9289-8dae-4c64-bbf9-aeefc00549d1`. Reports and questions go
  there by `SendMessage`; nothing goes to the user (M76). They are away until January 1.
* One worker (M77). No paid call before the user's yes on its cost.
* No run beside anyone's `ready`. Runs stop by 12:45 AM Central, for the nightly.
* twin-ux (`local_6132fa8b-b561-4bc2-b09b-da8b6679f646`) shares the desktop: ask before a run, and
  write when it ends. It has the desktop from 9:35 PM Central for about 70 minutes.

## 3.374.C: judged, F2 and F3 FAILED, not on `dev`

Branch `plan/3.374-centre-band` at `e29a9cfa1`, claim released, no worker. Desktop simulator, base
`6e651461f` against fix `44dfed1ca`. I recounted the rows.

* **Met:** F0, F1 (none of A3's 110 graze and low missions reaches the cap; 2 did), F4, F5, C2, C4
  (median 1.9 s), C5, G1, G3, G4. Not run: C7, G2 and C9 (blocks 8 to 10), which wait.
* **F2 FAILED:** 16 of 510 missions with no held turn differ, never in `path` or outcome.
* **F3 FAILED:** 2 finds (A2-graze) and 1 room (survey 431) lost, all in block 5.
* **The diagnosis** (uncounted, in the section). F2's first eight were the harness: `VettedNav`'s
  mission-end thread still drives the body while the row is read. Blocks 6 and 7's eight look the same
  and were not run again. The lost room was compared with an unfinished, capped base survey. The two lost finds
  part at a held turn, but no approach the base completed was given up.
* **Not settled:** whether the fix costs finds. On held missions the base finished (uncapped), it lost
  2 of A2-graze's 17 and gained 1 of A3-low's 12; the other arms and `houses` did not move. The third held
  turn charges the sighting a failure; the base charged nothing.

## Next: a NEW step that judges the same code on unused missions

Session management said yes (2026-12-26, evening), on these conditions. All of it goes in a new section,
pushed before any run. Fresh Sonnet worker. The section says it judges the same code because F2
measured the harness. 3.374.C stays FAILED on F2 and F3 with the cause of each and what is not settled, and
ROADMAP's "Tried, failed" lists it (owed).

* **Harness.** The end thread is held still from outside on both sides, as `diagnose.py --end still` does.
  `pair.py` and `results/pair/` stay as they are. First show, on a few missions, that holding it changes no tick
  before the mission's end. The harness fault gets a line in the section's "Open": other pairs may have read
  rows that way (3.374's follow-up names the files that use `VettedNav`).
* **N1, finds, A2-graze alone.** The base runs new starts until the first 100 uncapped missions with a held turn
  (about 325 missions, from 17 of 55). The salts, the order and this stopping rule are fixed in the section. No fix
  result is looked at before all 100 are in. The fix runs those 100. Met when d + 1.96 * SE < 0.10, with
  d = (lost - gained) / 100 and SE = sqrt(((lost + gained) / 100 - d^2) / 100).
  Pass chance (exact, my calculation) by the share of missions that flip:

  | Flip | no true loss | 5 points | 10 points |
  |---|---|---|---|
  | 10% | 87% | 38% | 5.8% |
  | 12% | 81% | 32% | 4.2% |
  | 20% | 63% | 22% | 3.2% |

  Session management asked for 5% at 10 points, or the figure written beside the bar: 5.8% goes beside it.
  My message to them said a 5-point loss passes about half the time; under this bound it is about a third.
* **Beside N1, no bar:** finds lost and gained by whether the sighting was charged a failure.
* **N2, scope.** 55 of the base missions with no held turn, picked by seed before the fix runs, are identical on
  the fix in every field but `wall_s`. 55 base missions run twice first and must be identical.
* **N3, surveys.** 100 unused ProcTHOR houses with low things; the fix runs every survey with a held turn. No
  uncapped base survey ends other than it did or loses over 0.01 of coverage; rooms lost minus gained is at most 1; the
  fix caps on no survey the base finished. Every capped base survey is listed with what the fix did there.
* A capped base mission is in none of the three; it is listed apart.
* **Before the first counted run:** a fresh Sonnet reader reads the bars as written, then session management gets
  a short message with the sha.
* **After:** if N1 fails, the fix does not land, and a version that charges nothing gets bars of its own. If all
  pass, landing with F2 and F3 recorded FAILED goes back to session management. Blocks 8 to 10 come then.
* **Cost (estimate, four workers):** N1 and N2 about 2 h, N3 about 1 h. A survey capped on the base takes 25 minutes.
* `usable()[300:]` in the sweep has 270 houses 3.374 has not used (the reviewer's count).

Keep: worktrees `pair-base-3374`, `pair-fix-3374`, `pair-f4-3374`; `agent-a5d1f8369fe78c747` (the void rows,
untracked) and `agent-a84b49fe9beadbf9f` (the diagnosis' full traces, untracked). `pair.py` stays frozen.
Whichever of 3.374.C and 3.413.A lands second runs `test_the_5_cm_numbers_are_the_recorded_ones` again.

## Then, in order

* **3.373.F part 2**, parked, `plan/3.373-replay-other` (`f87fe88d0`), no claim. What is open is in
  `HANDOFF-2026-12-26b-missions-orchestrator.md`, "Then, in order".
* **3.369.J** (bars to session management first), then **3.373.G** (the walks Lambda before the Lab page).

## Open

* Questions: none.
* `local_2408d715`, my predecessor, is not archived. The app refused session management and me ("it still has live
  work"). It is idle, with Remote Control on. Session management has it; do nothing.

## Quota

Weekly 23% at 8:52 PM Central, December 26; it resets January 2, 7:00 AM Central.

## Learned

* Pooling arms can hide a loss: of 38 held, uncapped missions in four arms the base found 1. A2-graze's base found 7 of 17.
* `pair.py control` compares only `houses`, `surveys` and `A2-low`; use `diagnose.py diff` for another set.
* A worker's claim on a branch just worked on needs `claim --accept-overlap`, once checked by hand.
* Worker brief of the diagnosis, for reuse: `3374C-diagnosis-brief.md` in session management's notes folder.
