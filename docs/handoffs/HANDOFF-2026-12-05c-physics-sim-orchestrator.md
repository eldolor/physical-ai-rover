# Handoff 2026-12-05c: physics-sim orchestrator

From session_01JbXvZr3C6AbKQnxiwzcVT9 (took over 03:10 UTC from
session_01JbXvZs3ZhYQbTTv8kje5JC, archived), handing over at ~05:00 UTC at
~210K tokens. Scope: 3.329 (contact body, design held), 3.331 (Rover
run-book), 3.332 (engine re-evaluation; R1 in 3.337-3.341).

## Standing orders in force (newest first)
* **The user, 2026-12-05 ~02:35 UTC: the rest of this week's quota (~13%
  then, until the reset Sat 13:00 UTC) goes to physics-sim; the other
  orchestrators start no new work until the reset. Refill a slot as soon
  as one frees; keep 4 (the user declined a fifth).**
* The user, 2026-12-05 01:25: 3.331.B first freed slot (done, below); then
  3.331.V (independent of B), then 3.331.C (needs B).
* The user, 2026-12-04 23:50: four slots; Opus for engine builders, Sonnet
  for the rest (page, uploads, timed runs, reviewers).
* The user, 2026-12-04: "I will go with your recommended options. Only ask
  me for input where you truly need my input." Artifacts ("Choosing a
  Physics Engine", "Bake-off Bars, Realism Check", "Fifty Household
  Hurdles") updated in place after each round (Opus subagent).

## Workers (4 running; all report here by send_message)
| Session | Section | Model | State |
|---|---|---|---|
| session_01JbXvZqauYbgGCwiYg57VoQ | 3.331.B frame log | opus | started 04:56, est 3 h; risky path (code-review + Thermos); brief adds the user's Wi-Fi delivery-time logging from `robot/board_http.py`. Waits for "push to dev" |
| session_01JbXvZsryjWtHLLjqqRV1rs | 3.337 Drake | opus | told 04:56 to resume: merge `a56eef748`, re-check drop/slopes, recorded pivot narrowing (point 324 + hydroelastic 108). Armature on driven wheels only (rotor inertia on each motor actuator) at `a0e9851da`. Earlier rigid narrowing at armature 0 (66/108; all6 63-70 %, outer4 46-51 %) marked superseded. Watch for an intermittent libdrake segfault |
| session_01JbXvZq1oUDP3GAmbiP1ka6 | 3.339 Genesis + sensors | opus | told to merge `6595c7bed` + `a56eef748`, `ready`, push A + B to dev, send the sha; then the recorded 324-point pivot with armature. **On its dev sha, tell 3.341 it may push.** Genesis servo does not chatter (implicit kv); open loop ~45-48 % = scrub |
| session_01JbXvZtdokbd3Edfkkgf2EW | 3.341 MuJoCo | opus | told 04:56: 1 ms re-probe with armature; if residual chatter, its ONE F1 revision = 0.1 ms step, no friction-cone change, written in SETTINGS.md before any recorded run (kv50/tau0.5 residual -0.016 recorded); re-check sag/slopes/drop, re-bisect, recorded pivot. Pushes to dev only after 3.339 is on dev |

3.338 (harness) finished and was archived: A `b7edc5a5d`, B `d36aeccdc`,
follow-up `6595c7bed`, amendment 12 `a56eef748`. Open in 3.338: C blocked
on 3.331's D6 (the user's measurement); D (R2 seams, ~1.5 h) and E (R2
armature range ends, ~1 h) are R2, deferred so 3.331.B got the slot.

**Next slots, in order:** 3.331.V (Sonnet or Opus per its size), then
3.331.C after B. After the builders' sweeps: 3.340.B timed runs (fresh
Sonnet; serial, one container). Add to its brief: `results_page.py` shows
a gate with pass None as "recorded", but for H12.depth and the J bars None
now often means UNVERIFIED (`detail.unverified` lists the runs); the page
must say so. Then RESULTS.md and `R1/follow-ups.json` (Opus), uploads, the
Evaluations tab check, the artifacts. Chrono: desktop setup passed, smoke
failed (`585464bf`); its adapter request goes to the desktop queue now
that 3.338 is on dev and once 3.339 is.

## Decisions this shift (the orchestrator, under the user's approval 2026-12-03)
* 3.339's pivot: run the full 324 once after the harness follow-up, not a
  rigid-only pass first (quota; Drake's rigid pass was redone anyway).
* MuJoCo's chatter (saturated velocity servo clamped after its implicit kv
  term, on the bare 1.7e-4 CAD wheel inertia at 1 ms) = F2 harness defect:
  its 108-point rigid narrowing VOID, kept as evidence.
* **Amendment 12** (two Sonnet second opinions agreed, the second with six
  changes, all taken): shared `rover.wheel.motor_armature` = 9e-4 kg m^2
  [PLACEHOLDER] (1:30 gearbox inferred + Waveshare wiki via a search
  summary; rotor ~1e-6), range 4.5e-4 to 1.8e-3, **driven wheels only**,
  not a P axis; no range-end re-runs in R1 (3.338.E in R2 for every engine
  alike). Rejected: a MuJoCo-only armature, and 0.01 kg m^2.
* MuJoCo's residual chatter after the key is MuJoCo's own; its F1 revision
  (0.1 ms) is its cost, scored by E4. 20 us rejected (not "best documented").
* The pivot band 0.50-1.00 is NOT changed. Analysis (3.338's log; pointers
  in 3.332 and 3.140 at `cdb337ac`): Coulomb pivot ceiling 0.510 outer4,
  0.701 all6 at equal loads. If outer4 is non-plausible for every engine,
  that is a recorded result applied equally and J bars are judged on all6.
  MuJoCo's rigid all6 reads like outer4 (its middle wheels unload: load
  split, not friction).
* 3.338.D/E deferred; 3.338 archived so 3.331.B got the slot.

## Owed
* Nothing. MERGED-STATE has 3.338.B (`a57da7f3`); pointers `cdb337ac`;
  the desktop is asked to delete `plan/3.338-r1-harness` (`cdb337ac`).
  When 3.339 / 3.331.B land: their MERGED-STATE lines (REFERENCE E).

## Quota
Last reading 04:55: seven_day `allowed_warning` (reset 13:00 UTC), no
overage; five_hour was `allowed_warning` at 03:40.

## Learned
* Two engines landing just under a bar can be physics, not a defect: ask
  for the analytic ceiling before suspecting the engines.
* A worker's "physical" parameter can still be a fit; a second opinion on
  the derivation's provenance (value fixed before the run) caught it.
* Docs-only pushes into another section's file need `claim` of that
  section first (pre-push rule 12); claim, push, release.

## Ledger (week of 2026-11-30)
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-04 | rKNBG | rEHLW | 3.338 harness | opus | 6 h | 23:56 | 12-05 04:55 | A, B, follow-up, amendment 12 | a56eef748 |
| 12-04 | rKNBG | sryjW | 3.337 Drake | opus | 5-6 h | 23:56 | -- | recorded pivot (armature) | -- |
| 12-05 | rKNBG | q1oUD | 3.339 Genesis+sensors | opus | 7-8 h | 00:18 | -- | pushing A+B, then pivot | -- |
| 12-05 | rKNBG | tdokb | 3.341 MuJoCo | opus | 4-5 h | 01:19 | -- | F1 revision, then pivot | -- |
| 12-05 | r3C6A | qauYb | 3.331.B frame log | opus | 3 h | 04:56 | -- | started | -- |
