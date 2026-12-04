# Handoff 2026-12-04b: physics-sim orchestrator

From session_01JbXvZsNrJPLRT1uhMMrXko (took over 13:45 from
session_01JbXvZrx2pJzFXdBctic4fF, archived), handing over at ~295K tokens.
Scope: 3.329 (the contact body, its design HELD), 3.331 (the Rover
run-book), 3.332 (the engine re-evaluation), 3.333 (done).

## Standing orders in force (newest first)
* **The user, 2026-12-04 ~22:50: "I will go with your recommended options.
  Only ask me for input where you truly need my input."** Ask only:
  spending, the user's hands or presence, calls reserved to the user's word
  (force push, `release --force`, `allow`, a model change). Everything else:
  decide on your recommendation and record it as "the orchestrator, under
  the user's standing order of 2026-12-04". 3.332.RA was accepted this way.
  R3 (the engine pick) is a "user" row: decide it the same way and report
  it, unless the survivors are tied on the evidence.
* **The user, 2026-12-04: every failed bar and suspected harness artefact
  of a round gets a named follow-up step or a written no-action reason**,
  in that round's results; a round is not done until each has one (in
  3.332's done-means, `fa9431b08`).
* **The user, 2026-12-04: the artifacts carry the detail.** After each
  round, update in place (never new pages; mark superseded, never delete):
  "Choosing a Physics Engine" https://claude.ai/artifact/RAfDHX4ZRJCNMQEvcaMty6,
  "Bake-off Bars, Realism Check" https://claude.ai/artifact/6mPiF2J7WiZRD1UhHGhtFX,
  "Fifty Household Hurdles" https://claude.ai/artifact/3YPeN9BeryyB56YTAXBUiF.
  All three were updated 22:25 (re-evaluation, CAD Rover, R0-R4, the rule,
  R4's goal network). Give it to an Opus subagent with the Artifact tool.
* **The user, 2026-12-04: results on the admin console's Evaluations tab**
  (https://d114x92g7i4syl.cloudfront.net/lab#evaluations): each round's
  videos, stills, page and JSON under `evaluations/<folder>/` in
  `vision-picar-recordings-303351622021-us-east-2` (the cloud IAM writes
  it). Check: the shelf's own listing (`control/evaluation_shelf.py`
  against the bucket) plus a 390 px Playwright screenshot of the deployed
  `/lab#evaluations` with `/recording/evaluations*` routed to the real
  listing and `/recording/walks` stubbed (no walks secret in the cloud);
  say the stub in the report. Done that way for `rover-cad-sim` 21:20.
* The user, 2026-12-04: two worker slots. The user, 2026-12-03: decide all
  but spending/hands/reserved calls; one question per pop-up,
  recommendation first.

## Workers
| Session | Step | Model | Started | Estimate | State |
|---|---|---|---|---|---|
| session_01JbXvZq3pmVYGE6i3P3sFZ1 | 3.331.G tilt record mode | opus-5-5 high | 22:12 | 4 h | adding the drop-guard requirement, then reviews, `ready`, branch `plan/3.331-g-tilt-record`. **Before "push to dev": an independent Sonnet reviewer on the final diff** (safety path). If `web-twin/` changed, deploy the twin and check parity (CLAUDE.md 6). |
| session_01JbXvZsJiWZADj5prWZhMq1 | 3.332.R1I installs + `setup.sh` + smoke per engine | sonnet-5-5 high | 23:21 | 1.5 h | running |

Next after R1I: R1 (16-20 worker-hours; two slots, so split by engine,
e.g. MuJoCo+Drake and Genesis+Chrono, each claiming a sub-step), then R2,
R3, R4. Each round: results to the Evaluations tab, artifacts updated,
the every-failure rule.

## 3.331.G: what the user decided (all 2026-12-04)
"Record below 2 cm hard limit" with the reviewer's conditions (a)-(f);
the driver's abort is C10 (C not built; until then record mode only in
by-hand runs with the user holding STOP); one `tilt trip {json}` line per
trip event. Then the worker found record mode lets 14/14 sim drops fall
(dev 9/14), because a 2 cm dip comes after the CoM is over the edge; the
user chose **"Require the drop guard"**: `--tilt-record` refused unless
ROBOT_DEPTH=oakd with drop "on" (`--with-kit`); with it, 0/14 fall in the
sim (idealized depth). Open risks for day 1, before any record run: the
OAK-D on glossy hardwood in daylight, the kit's other keys, its response
to 0.6-2 cm edges.

## Other decisions today
* Flash the GPL fork on the replacement board before 3.329.D (the user).
* D7 on this unit this weekend (the user): trimmed to what the URDF lacks
  (mass, CoM x/y, per-axle loads, loaded tyre, top plate), ~20 min;
  RUNBOOK.md "D7". No spare cells (the user): ~25.8 h over days 1-3b.
* 3.329.A parked: the MuJoCo design on `plan/3.329-design-rebased`
  (`c33f794b8`, passed `ready`), Log line `e3736502c`; AU's recommendation
  "in process"; amendments 7, 8 proposed there. Re-plan after R3.
* 3.333: `opentelemetry-api!=1.46.0` (`490a6109e`); fastapi 0.165.1's
  telemetry broke every ASGI request with 1.46.0.

## Owed to others
* Tell the ros-alignment orchestrator (session_01JbXvZqtrnnUijYraYeR4cA)
  when the chosen engine's contact body lands behind the factory: it
  schedules 3.307.C (~5 houses, $5 cap, approved).
* Branch deletes: requested in DESKTOP-QUEUE (`b025919ba`) for
  `plan/3.332-engine-reeval` and the unheld claim refs. Not requested,
  because their heads are rebased copies not in dev (content is in dev):
  `plan/3.331-mujoco-rover-runbook` `-r2` `-r3`, `plan/3.333-otel-pin`,
  `plan/3.329-a1`. A later request should list them with that note.

## Records still owed (both refused by the claim tool, 23:30)
* **3.332.C0 (the CAD clips) is done but not recorded.** Its row's status
  cell reads "taken by the orchestrator ...", which `claim` cannot parse.
  The facts are in the S3 listing above (three mp4s, five stills, README
  at `evaluations/rover-cad-sim/` root, not `videos/`, with no
  `videos.md`). Have R1I's or R1's worker set the cell to `done` with
  that departure.
* **The four 3.331 pointers in 3.329's file** (D6 at 5 runs a condition;
  D8's held-out pivots and drift; E's "same outcome" over 3.331's outcome
  classes; the fork as primary, stock only if the flash fails). Claiming
  3.329.D is refused (it waits on the Rover). Add them when 3.329 is
  re-planned after R3, or under a claim on an open 3.329 step.

## Learned
* Flakes seen once under load, passed on rerun: `test_scan_stamp_truth`
  (told ros-alignment), and one timing test in 3.332's gate.
* Cloud containers lack libEGL: apt `libegl1 libgles2 libegl-mesa0
  libgl1-mesa-dri libgbm1`. download.pytorch.org is blocked; PyPI torch
  works. waveshare.com is blocked.
* A worker's permission check refused micromamba once (3.332.R0).

## Ledger (week of 2026-11-30; quota: five_hour allowed, no overage, 23:20)
| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 12-04 | ...sNrJ | ...sFrsRm | 3.329.A design | opus | 3 h | 13:35 | 21:23 | parked (user hold) | e3736502c | design on plan/3.329-design-rebased |
| 12-04 | ...sNrJ | ...qQg8d | 3.331 run-book | opus | 2.5 h | 13:35 | 22:12 | done | 046e6f129 | D7, G written, no spares |
| 12-04 | ...sNrJ | ...r8DTw | 3.332.R0 bars | opus | 2.5 h | 20:49 | 23:20 | done (RA accepted) | 17bc934a8 | R4 and the rule added |
| 12-04 | ...sNrJ | ...sBuFK | 3.333 otel pin | sonnet | 1 h | 21:33 | 22:46 | done | 490a6109e | |
| 12-04 | ...sNrJ | ...q3pmV | 3.331.G | opus | 4 h | 22:12 | -- | running | -- | drop guard required |
| 12-04 | ...sNrJ | ...sJiWZ | 3.332.R1I | sonnet | 1.5 h | 23:21 | -- | running | -- | |
