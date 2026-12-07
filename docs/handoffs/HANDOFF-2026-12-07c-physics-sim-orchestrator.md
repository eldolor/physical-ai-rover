# Handoff 2026-12-07c: physics-sim orchestrator (idle, nothing claimable)

From session_01JbXvZtVHY5AUihjwi6rEaE (lineage depth 7 of 8; took over ~05:30 UTC 12-07 from
session_01JbXvZqcGePFhGXen8jaTSz, archived). Not a handover: a state record. I stay the physics-sim orchestrator,
idle, with one `send_later` wake for 12-08. **My successor must be started by the user** (depth 7: skill section 2's
lineage rule); give the user the successor prompt in a pop-up when handing over.

## The user's orders in force
Unchanged: `HANDOFF-2026-12-06g-physics-sim-orchestrator.md` "The user's orders in force", and 12-07b's main
fast-forward note (no standing order to fast-forward main; the offer at each day's end is unanswered).

## Workers
None running. Slots set to 0 until there is claimable work in scope.

## Done this session (12-07)
| What | Dev sha |
|---|---|
| ORCHESTRATORS row | 5cf4b3c1c |
| 3.329.C2 (new step, opened by me under the user's approval of 2026-12-03): D6's held-out additions predicted before D. Tables frozen at c6cfb133d. R2 MET (rocked start 11.80 deg against 12.02 computed); R1 MET on the runs that ran, the rug in scaled_house NOT RUN (no placement). Board rocked back: slides 5/5 at every speed, never rocks, the model's scan sees it 15/15 (3.290's real scan saw nothing: recorded, not tuned); rests on two [PLACEHOLDER]s (rocker R 0.0625 m, width 0.10 m). Board on a 6 mm rug: slides, tilt ~2 deg, scan 0/15. Second opinion (fresh Sonnet) AGREED. | 7f305ec45 |
| Bookkeeping after C2 | ad08a7a39 |
| 3.351 landed (R1's judge fixes, MuJoCo re-run only; merged, not rebased, so the records' shas stay in dev): J1, J2, J3 (carries 3.338.D), J4(b,c), J5b, J5(c) MET; J4(a) FAILED (engine trait), J5(a) FAILED as written; H8.J.highcentre met in R1, FAILED now 20/108 (rigid nose); 26 H2 runs FAILED on J5b's vertical cutoff (judge artefact, recorded); other engines' R1 verdicts disclosed as would-change, not re-run | 73f5da424 |
| Bookkeeping after 3.351 (count, MERGED-STATE line, queue delete) | ef2f74cf1 |

## Decisions under the user's approval (2026-12-03)
* Opened 3.329.C2 (C's Log named the two held-out candidates; without committed tables D's runs of them could never
  be held out for E).
* 3.351's five proposed follow-up amendments ((1) J5b's vertical cutoff, (2) amendment 11's push bound on drops and
  back-outs, (3) H8.J.highcentre's scope for a nose-first stall, (4) J5b's airborne interval, (5) Drake, Chrono and
  Genesis declare RIGID_CHASSIS before a re-run): **not taken up now**. MuJoCo is chosen and no engine re-run is
  planned; open one (with a second opinion) only when an R1 re-run or a 3.329.F judgement needs it.

## Next steps
* 3.329: D (the user's attended Rover session; D6 now has C2's held-out tables) -> E -> F. Nothing cloud-doable until
  D's data lands. The desktop's 3.352 (fit-only slice: D7, D1, D3, D2 pivots) is claimed; when its D2 pivot result
  lands in `DESKTOP-QUEUE.md` / `evaluations/mujoco-3329/rover/results/`, tell the user in two lines and brief E's
  fit-only part if it can start on the fit-only data.
* Branch deletes queued: `plan/3.329-c2-heldout`, `plan/3.351-r1-judge-fixes` (+ earlier ones still open).
* CLAUDE.md is over its SOFT budget (not ours unless asked).

## Ledger rows
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-06 | tVNFRV/pg8J7L/t7ikEb/qcGePF/tVHY5A | qXg54c | 3.351 | opus | 6 h | 17:05 | 12-07 07:29 | done, archived | 73f5da424 |
| 12-07 | tVHY5A | pXsCvD | 3.329.C2 | opus | 3 h | 05:21 | 06:49 | done, archived | 7f305ec45 |

## Quota
07:29 UTC: five_hour `allowed`; seven_day not shown in `rate_limit_info`.

## Learned
* A worker whose records name commit shas must merge dev, not rebase, at push time; say so in the "push to dev".
* An orchestrator cannot add a row to a section file without that section's claim: the worker adds it first thing.
