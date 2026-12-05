# Handoff 2026-12-05d: physics-sim orchestrator

From session_01JbXvZpVWKmZxHBU6iQYQYh (took over ~05:05 UTC from
session_01JbXvZr3C6AbKQnxiwzcVT9, archived), handing over at ~07:50 UTC at
~215K tokens. Scope: 3.329 (contact body, design held), 3.331 (Rover
run-book), 3.332 (engine re-evaluation; R1 in 3.337-3.341).

## Standing orders in force (newest first)
* **The user, 2026-12-05 ~02:35 UTC: the rest of this week's quota goes to
  physics-sim until the reset (Sat 2026-12-05 13:00 UTC); the other
  orchestrators start nothing new until then. Refill a slot as soon as one
  frees; keep 4 (a fifth declined).** This overrides the skill's "refill no
  slot at allowed_warning". After the reset the share reverts: re-read
  `ORCHESTRATORS.md` and the queue then.
* The user, 2026-12-05 01:25: slot order 3.331.B (done), 3.331.V (running),
  then 3.331.C (needs B: B is on dev, so C is next).
* The user, 2026-12-04 23:50: four slots; Opus for engine builders, Sonnet
  for the rest (page, uploads, timed runs, reviewers).
* The user, 2026-12-04: "I will go with your recommended options. Only ask
  me for input where you truly need my input." Artifacts ("Choosing a
  Physics Engine", "Bake-off Bars, Realism Check", "Fifty Household
  Hurdles") updated in place after each round (Opus subagent).

## Workers (4 running; all report here by send_message; tell each your id)
| Session | Step | Model | State |
|---|---|---|---|
| session_01JbXvZtwf3oYw2bi4wKRUwY | 3.331.V video reader | sonnet | started 07:20, est 4 h. Holds section 3.331, so it was also asked to mark 3.331.B's row done (dev 2b51fe7f4) and fix the history line ~612 on its branch. Waits for "push to dev" |
| session_01JbXvZtdokbd3Edfkkgf2EW | 3.341 MuJoCo + **3.338.F** | opus | 3.341: settings/adapter `efa465c65`, pivot `e2082db97` (122/324 plausible; all6 120/162) on dev; cheap checks (hash, e1, e1b, e5, e7, e8) running. **Given 3.338.F at 07:45** (amendment 13's run set in protocol.py + H4 angle fix + review amendment13_cost.py), est 4 h, risky path (code-review + Thermos). Pushes F to dev on your word. |
| session_01JbXvZsryjWtHLLjqqRV1rs | 3.337 Drake | opus | on dev: settings/adapter/pivot `47cc8089f` (default 174/324, hydroelastic 54/108), lens-link fix `a6df367bd`. Cheap checks running. Scene sweep HELD until 3.338.F is on dev |
| session_01JbXvZq1oUDP3GAmbiP1ka6 | 3.339 Genesis | opus | A+B on dev `16a5eda76`. Recorded 324-point pivot running since ~05:35, ~6 h. Told: no scene sweep until the rule; report plausible count + a sizing table (RTF sensors on vs physics only) |

## Amendment 13 (on dev `c0823c0f0`; 3.338's "Amendments to 3.332")
The full protocol is ~6,900 core-h (MuJoCo) / ~19,400 (Drake) per engine.
Amendment 13 (drafted by an Opus subagent, second opinion Sonnet: AGREE WITH
CHANGES, all five taken): a deterministic 16-point subset S per variant
(anchors per compliance + pair cover + farthest), committed with sha256
before the first scene run; tiers A (every plausible point: H0, H11, H8
high-centring, H9), B (J cases at S, full seeds), C (full protocol at
anchors), D (phase 1 at anchors, 0.2 m/s, 2 seeds); H3 conditions at
corners + centre. A J not met on S = "NOT MET on R1's subset"; elimination
waits for R2 (3.332.R1D row; R2's P = the plausible set). Engines with
|Pi| <= 16 get final J verdicts in R1; R3 never ranks on a pending J.
Cost at own RTF: MuJoCo 16 core-h (4 h on 4 cores), Drake point 36.5 (9 h),
Drake hydroelastic 137 (34 h), Genesis ~72 (sensors-on RTF estimated).
Drake's proposal "stop at the first point that meets a J" was rejected
(results-dependent run set).

**Next when 3.338.F lands:** check it (subset determinism, run counts vs
`amendment13_cost.py`, H4 0/45/90), approve to dev, then tell Drake,
MuJoCo and Genesis (after its pivot) to commit their subset files + sha256
in 3.338's log and start the sweeps (tiers A-D). Then 3.340.B timed runs
(fresh Sonnet, serial, one container); its brief adds: `results_page.py`
shows pass None as "recorded", but for H12.depth and J bars None often
means UNVERIFIED (`detail.unverified`), and the page must say so, plus
amendment 13's coverage on every bar. Then RESULTS.md and
`R1/follow-ups.json` (Opus), uploads, the Evaluations tab, the artifacts.
Chrono's adapter request goes to the desktop queue once 3.338.F is on dev.
**Next free slot:** 3.331.C (B on dev).

## Decisions this shift (the orchestrator, under the user's approval 2026-12-03)
* 3.341's F1 revision point (3): cloth/cable resolutions re-selected at
  0.1 ms by the unchanged section 5 rule = inside the one revision.
* 3.341's 4-slice pivot accepted with `pivot_slices.py check` (merge equals
  one protocol.main run).
* Drake's and MuJoCo's pivots accepted; outer4 under 50 % = the Coulomb
  ceiling (0.510), J judged on all6, as decided before.
* 3.331.B: second opinion (Sonnet) AGREE; one round: off-path row build
  gated, B7 pinned as two timing tests; fail-closed on an uncreatable log
  directory kept; the 2 s close join accepted. On dev `2b51fe7f4`.
* Amendment 13 (above) and step 3.338.F, given to the MuJoCo worker to keep
  four slots.
* 3.331.V started despite seven_day allowed_warning, on the user's 02:35
  order.

## Owed
* 3.331.B's row in 3.331's file: with 3.331.V's push (section held by V).
* Desktop queue has the delete request for `plan/3.331-b-frame-log`
  and `plan/3.341-r1-mujoco` (`2d70d0ed1`).
* MERGED-STATE lines when 3.337, 3.341 and 3.339.B/C finish (3.339.A and
  3.331.B are in).

## Quota
07:20: seven_day `allowed_warning` (reset 13:00 UTC), no overage.

## Learned
* A protocol written per point x condition x seed x phase can be
  infeasible by 1000x; ask every engine for a sizing table before the first
  scene sweep, and fix the reduction as one engine-neutral amendment.
* A docs push into a section another session holds is refused (rule 12):
  split it, or route the edit through the holder's branch.
* Subagents doing docs pushes collide with each other in one tree; use
  `isolation: "worktree"` for the second.

## Ledger (week of 2026-11-30)
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-04 | rKNBG | sryjW | 3.337 Drake | opus | 5-6 h | 23:56 | -- | pivot + lens fix on dev; sweeps held for 3.338.F | a6df367bd |
| 12-05 | rKNBG | q1oUD | 3.339 Genesis+sensors | opus | 7-8 h | 00:18 | -- | A+B on dev; pivot running | 16a5eda76 |
| 12-05 | rKNBG | tdokb | 3.341 MuJoCo | opus | 4-5 h | 01:19 | -- | settings, adapter, pivot on dev | e2082db97 |
| 12-05 | r3C6A | qauYb | 3.331.B frame log | opus | 3 h | 04:56 | 07:20 | B1-B7 met, second opinion AGREE | 2b51fe7f4 |
| 12-05 | pVWKm | twf3o | 3.331.V video reader | sonnet | 4 h | 07:20 | -- | started | -- |
| 12-05 | pVWKm | tdokb | 3.338.F run set | opus | 4 h | 07:45 | -- | started | -- |
