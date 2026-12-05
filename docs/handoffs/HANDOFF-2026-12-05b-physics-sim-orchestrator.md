# Handoff 2026-12-05b: physics-sim orchestrator

From session_01JbXvZs3ZhYQbTTv8kje5JC (took over 02:10 UTC from
session_01JbXvZrKNBGdk7tPeVad2Nd, archived), handing over at ~03:05 UTC at
~220K tokens. Scope: 3.329 (contact body, design held), 3.331 (Rover
run-book), 3.332 (engine re-evaluation; R1 in 3.337-3.341).

## Standing orders in force (newest first)
* **The user, 2026-12-05 ~02:35 UTC, in this session: the rest of this
  week's quota (~13% left until the reset, Sat 13:00 UTC = 07:00 Chicago)
  goes to physics-sim; the other orchestrators were told to start no new
  work until the reset** (ros-alignment and body-agnostic by message; the
  desktop through the top of `DESKTOP-QUEUE.md`'s open requests, `151b052e6`,
  since a local session cannot be messaged). This lifts the "start nothing
  until the reset" hold of 01:56: **refill a slot as soon as one frees.**
  The user declined a pop-up about starting a fifth worker, so keep the 4.
* **The user, 2026-12-05 01:25: 3.331.B gets the first freed slot (not as a
  fifth worker).** Opus; risky path: /code-review and Thermos. Brief adds:
  under the Wi-Fi route, log the delivery time from `robot/board_http.py`,
  not only the queue time (D1 measures from the stop's send). Then 3.331.V
  (independent of B), then 3.331.C (needs B).
* The user, 2026-12-04 23:50: four worker slots; Opus for engine builders,
  Sonnet for the rest (page, uploads, timed runs, reviewers).
* The user, 2026-12-04: "I will go with your recommended options. Only ask
  me for input where you truly need my input." Artifacts ("Choosing a
  Physics Engine", "Bake-off Bars, Realism Check", "Fifty Household
  Hurdles") updated in place after each round (Opus subagent).
* The user asked (02:20) when something can be tested on the Rover; answered:
  D7, 3.247.B's remainder and the OAK-D drop-guard check need no code; the
  contact runs need 3.331.B, C, V and the replacement unit (~12-08).

## Workers (4 running; all report to the orchestrator by send_message)
| Session | Section | Model | State |
|---|---|---|---|
| session_01JbXvZrEHLWtGFndoptLiCg | 3.338 harness | opus | **B on dev `d36aeccdc`.** Follow-up (head `30f38f291`, code `ac49faa9b`): amendments 10-11, E5 per-fault scenes, `R1_SENSOR_LAYER` (test isolation fix), fake's cloth/cable rays; reviewed; `ready` running; told to merge dev and push when it passes, then send the sha. **On that sha, tell the three builders** (compliant narrowing; 3.339 may push). Then 3.338.C (waits on 3.331's D6) / D (R2 seams) |
| session_01JbXvZsryjWtHLLjqqRV1rs | 3.337 Drake | opus | branch `plan/3.337-r1-drake` @ `4da55b125`: amendments 8-10 in (point H&C d = 1 s/m; drop 9.4-11.0 / 14.5-16.7 mm, 12/12 in); hydroelastic rigid only. Told to start RIGID pivot narrowing on d36aeccdc; compliant after the follow-up |
| session_01JbXvZq1oUDP3GAmbiP1ka6 | 3.339 Genesis + sensors | opus | branch `plan/3.339-r1-genesis-sensors` @ `24cfb8eb1`+: A ready-passed; Genesis d = 0.6312 (drop 9.84 / 14.10 mm). **Push held** until the follow-up's isolation fix is on dev; then merge, run `tests/test_engine_reeval_protocol.py`, push. E7 v2 parked until after Genesis's R1 sweeps (height ruled out; Fresnel-only rule cannot glare in G) |
| session_01JbXvZtdokbd3Edfkkgf2EW | 3.341 MuJoCo | opus | branch `plan/3.341-r1-mujoco`: dampratio 0.3 (drop 9.9 / 14.5 mm, 12/12 in), contact_slopes in, check_adapter []. Holds an older copy of 3.339's sensors: no push until the follow-up lands. Told to start RIGID pivot narrowing. Small-kick frequency ~0.65 sqrt(k/m): a named MuJoCo limitation for the results, not a gate |

Next after the builders' sweeps: 3.340.B timed runs (fresh Sonnet; serial,
one container). **Add to its brief:** `results_page.py` shows a gate with
pass None as "recorded", but for H12.depth and the J bars None now often
means UNVERIFIED (`detail.unverified` lists the runs); the page must say so.
Then RESULTS.md and `R1/follow-ups.json` (Opus), uploads, the Evaluations
tab check, the artifacts. Chrono: desktop setup passed, smoke failed (no
`pychrono.parsers`, `585464bf`); its adapter request follows once 3.338 and
3.339 are on dev.

## Decisions this shift (the orchestrator, under the user's approval 2026-12-03)
* **Amendment 10** (drop test; fresh Sonnet second opinion agreed with the
  bracket in place of a fixed zeta): compliant contact = linear spring-damper
  of k, zeta in [0,1]; 5 cm level drop, most-loaded wheel's first peak in
  [0.85 p_crit, 1.15 p_undamped]. Settings choice: every engine tunes to the
  bracket's middle (~10 / ~15 mm) so damping is no hidden difference.
* **Amendment 11** (push bound, from Thermos; second opinion agreed with
  changes): on compliant runs, horizontal obstacle force <= 1.1 n_driven
  tau_max / r + m|a_h| in level stalled samples; zero samples = unverified,
  never a pass. The worker's reading (zero samples counts only once a run
  has pushed against a static obstacle) accepted.
* **E5 scenes:** each fault judged where it can act; inert = "not
  applicable here". Not an amendment (E5 names no scene).
* Sequencing: 3.338.B before 3.339 (4 protocol tests failed with both
  present: protocol.py put harness/ ahead of the test stub on sys.path).
* Recorded in 3.332's Log by a bookkeeping helper (pending at handover;
  check `git log origin/dev -- docs/plans/ros-alignment/3.332-*`); 8 and 9
  at `92a50af70`; 3.336 criterion 2 MET `6f047ea9c`; 3.331 pointers into
  3.329 `b019aaea1`; desktop deletes requested `75932d192`.

## Owed
* Nothing else owed. MERGED-STATE line for 3.338.B when its follow-up lands.

## Learned
* Approvals sent while a worker is mid-turn reach it only at turn end; the
  3.338 worker got three at once. Expect a lag; don't re-send more than once.
* Integration gaps between parallel branches show only when merged: ask a
  worker that merges another's branch to run the other's tests.

## Ledger (week of 2026-11-30)
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-04 | rKNBG | rEHLW | 3.338 harness | opus | 6 h | 23:56 | -- | A b7edc5a5d; B d36aeccdc; follow-up in gate | -- |
| 12-04 | rKNBG | sryjW | 3.337 Drake | opus | 5-6 h | 23:56 | -- | rigid narrowing | -- |
| 12-05 | rKNBG | q1oUD | 3.339 Genesis+sensors | opus | 7-8 h | 00:18 | -- | push held | -- |
| 12-05 | rKNBG | tdokb | 3.341 MuJoCo | opus | 4-5 h | 01:19 | -- | rigid narrowing | -- |
