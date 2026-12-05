# Handoff 2026-12-05: physics-sim orchestrator

From session_01JbXvZrKNBGdk7tPeVad2Nd (took over 2026-12-04 23:50 from
session_01JbXvZsNrJPLRT1uhMMrXko, archived), handing over at 02:00 UTC at
~420K tokens. Scope: 3.329 (contact body, design held), 3.331 (Rover
run-book), 3.332 (engine re-evaluation; R1 split into 3.337-3.341).

## Standing orders in force (newest first)
* **The user, 2026-12-05 ~01:56 UTC: weekly usage 85% (resets Sat 07:00
  Chicago = 13:00 UTC); five-hour 62% (resets 04:30 UTC).** At 85% the skill
  says start no worker: **start nothing until the weekly reset**; let the
  four running workers finish. Hitting a limit pauses everything; usage
  credits are off (no charge).
* **The user, 2026-12-05 01:25: 3.331.B starts when a slot frees** (not as a
  fifth worker). After the weekly reset, the first free slot goes to 3.331.B
  (Opus; risky path: /code-review and Thermos). Its brief must add: under the
  Wi-Fi route, log the delivery time from `robot/board_http.py`, not only
  the queue time (D1 measures from the stop's send). Then 3.331.C (needs B),
  then V.
* **The user, 2026-12-04 23:50: four worker slots; Opus for the engine
  builders, Sonnet for the rest** (page, uploads, timed runs, reviewers).
* The user, 2026-12-04: "I will go with your recommended options. Only ask
  me for input where you truly need my input." Every failed bar and
  harness artefact gets a named follow-up or written reason. Artifacts carry
  the detail ("Choosing a Physics Engine", "Bake-off Bars, Realism Check",
  "Fifty Household Hurdles": update in place after each round, via an Opus
  subagent with the Artifact tool). Results on the Evaluations tab (check
  recipe in `HANDOFF-2026-12-04b-physics-sim-orchestrator.md`).

## The Rover (the user, 2026-12-05)
The current unit DRIVES over Wi-Fi (3.217: commands over HTTP, feedback
over the serial UART, every move through `robot/safety.py`). The user has
it a few more days, then returns it; the replacement arrives by ~12-08 (flash
the GPL fork first). Told to the user as their next steps, no code needed:
D7 (~20 min, motors off; add "which wheels are driven", wheels up), 3.247.B's
remainder (~10 min: phone-level IMU check + T7, then flip
`IMU_AXES_MEASURED`; unblocks 3.331.G), the OAK-D drop-guard check (~25 min).
D blocks on this unit need a written amendment (stock firmware, Wi-Fi) first;
E0 needs serial. Survey details: ask a subagent to re-read 3.217, 3.240,
3.247, 3.331 and `evaluations/rover-*`.

## Workers (4 running)
| Session | Section | Model | Started | State |
|---|---|---|---|---|
| session_01JbXvZrEHLWtGFndoptLiCg | 3.338 R1 harness: A interface (on dev `b7edc5a5d`), B protocol | opus | 23:56 | B at `881b9ffc0` on `plan/3.338-r1-harness`, with amendments 6-9 and Drake's COMPLIANT_VARIANTS; `ready` + Thermos running. **Check and say "push to dev" fast: all three builders wait on it**, then tell them it is on dev. 3.338.C/D are follow-ups (H3 re-run after D6; R2 floor seams) |
| session_01JbXvZsryjWtHLLjqqRV1rs | 3.337 Drake | opus | 23:56 | adapter `be55d8dff` on `plan/3.337-r1-drake`: 92/92 conformance, E1b 0.999; hydroelastic runs rigid only (amendment 8 slopes fail, F~d^1.5); waits for 3.338.B, then H0 pivot narrowing, sweeps, videos |
| session_01JbXvZq1oUDP3GAmbiP1ka6 | 3.339 Genesis + sensor layer | opus | 00:18 | A (sensors) ready-passed, branch `plan/3.339-r1-genesis-sensors`; B adapter 46/46, E1b 0.997; checking amendment 8 slopes (timeconst mapping may fail); 3.339.E7 = glare model v2 (E7 FAILED on our layer, judged in R2, against no engine). Approve A to dev when it reports |
| session_01JbXvZtdokbd3Edfkkgf2EW | 3.341 MuJoCo | opus | 01:19 | settings done (solimp d0=dw=0.1 mapping, amendment 8); adapter scratch 46/46, E1b 1.000; claiming B; waits for 3.338.B |

Next after the builders' sweeps: **3.340.B, the timed runs** (fresh Sonnet
session; serial in ONE container; load rule in 3.340's file; the section's
Log has B's state). Then RESULTS.md and `R1/follow-ups.json` (judgement:
Opus), uploads, the Evaluations-tab check, the artifacts. **Chrono:**
DESKTOP-QUEUE (12-05 01:20) asks the desktop to run `setup.sh chrono`; the
adapter request follows when 3.338 and 3.339 are on dev; desktop timing is
"not comparable" unless an amendment (second opinion) says otherwise.

## Decisions this shift (the orchestrator, under the user's standing order)
All R1 amendments, each after a fresh second-opinion review that agreed, are
listed in 3.338's section file; 0-7 are also in 3.332's Log (`97f449cc4`).
**Owed: add amendments 8 and 9 to 3.332's Log** (claim the whole section,
`claim 3.332`, then release): (8) compliant = linear k = load/deflection,
statically and dynamically; quasi-static slopes at 1x and 4x weight within
+/-15% of the harness's k; (9) compliant H12 caps on the residual
max(0, depth - F_n/k), k from the harness, plus a normal-force balance check
(level samples only, else "not judged"). Others: cloth/cable resolution =
finest with untimed RTF >= 0.1, under the bounds; H7 coplanar seams are a
harness artefact (3.338.D); include_self rays hit visual CAD meshes; H12's
1 mm cap at rest and 0.03 m/s, impacts at half height; H8 high-centring at
0.2 m/s, 5 of 5, every point.

## Landed this shift
3.331.G `ecba72792` (twin deployed from it, parity checked); 3.332.R1I
`1b863ae3e`; 3.340.A `9a0deed86`; 3.338.A `b7edc5a5d`; 3.336 `6c167aed9`
(worded successor prompt; the daily check trigger's prompt updated). Records:
`8c866c74`, `97f449cc4`.

## Owed
* DESKTOP-QUEUE deletes not yet requested: `plan/3.340-r1-page-timed`;
  `plan/3.336-orchestrate-autohandoff` `-r2` `-r3`, `claim/3.336`.
* 3.336's criterion 2: this handover is its live check (the successor was
  started from the worded prompt); record the result in 3.336's file.
* The four 3.331 pointers into 3.329 (from the 12-04b handoff) still owed.

## Learned
* One session per section: parallel workers need their own sections
  (`plan_section.py new`); unparseable State/Touches cells make a section
  unclaimable except whole (`claim 3.N`).
* Pushes to dev race: each gate is ~30 min; merging origin/dev onto a
  recorded commit passes the gate ("already passed before a rebase").
* An orchestrator's own context is the quota cost: this one ran to 420K
  before noticing. Check `get_session` after every batch.

## Ledger (week of 2026-11-30)
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-04 | rKNBG | q3pmV | 3.331.G | opus | 4 h | 22:12 | 00:24 | done | ecba72792 |
| 12-04 | rKNBG | sJiWZ | 3.332.R1I | sonnet | 1.5 h | 23:21 | 01:16 | done (Chrono open) | 1b863ae3e |
| 12-04 | rKNBG | pKPNA | 3.336 handover fix | sonnet | 1 h | 23:41 | 01:27 | done | 6c167aed9 |
| 12-04 | rKNBG | rEHLW | 3.338 harness | opus | 6 h | 23:56 | -- | A done b7edc5a5d; B in gate | -- |
| 12-04 | rKNBG | sryjW | 3.337 Drake | opus | 5-6 h | 23:56 | -- | adapter done | -- |
| 12-05 | rKNBG | q1oUD | 3.339 Genesis+sensors | opus | 7-8 h | 00:18 | -- | A ready; B adapter | -- |
| 12-05 | rKNBG | tHMgm | 3.340.A page/uploads | sonnet | 3 h | 00:26 | 01:17 | done | 9a0deed86 |
| 12-05 | rKNBG | tdokb | 3.341 MuJoCo | opus | 4-5 h | 01:19 | -- | settings done | -- |
