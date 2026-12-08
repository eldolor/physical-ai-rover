# Handoff 2026-12-08: physics-sim orchestrator

From session_01JbXvZphWtb1gY2bq5kg5Yv (user-started, lineage 0 of 8; took over 12-07 ~11:00 UTC from
session_01JbXvZtVHY5AUihjwi6rEaE). Handing over at 17:50 UTC 12-08: context 257K (over the 250K start limit).

## The user's orders in force
* All of `HANDOFF-2026-12-06g` "The user's orders in force" and 12-07b's main fast-forward note.
* **3.329.D runs now, over WiFi on the stock firmware** (the user, 2026-12-07, pop-up): only the board's serial RX
  is dead; WiFi drives it (3.217); no fork flash; D2 pivots at stock precision, re-run on the replacement board.
* **The Rover is returned Sat 2026-12-12** (the user, 2026-12-08); attended runs Tue 12-08 to Fri 12-11; anything
  not run is NOT RUN for the replacement board (late January). DESKTOP-QUEUE's top entries hold the order.
* **Two simulators, two jobs** (recorded 12-07 at the user's request; `docs/simulator/ARCHITECTURE.md` section of
  that name, `docs/policy/ARCHITECTURE.md`): the grid the navigation/decision gym; MuJoCo the contact simulator now
  and the contact-skill gym once 3.329.E trusts a condition. Not 100% MuJoCo. World models deferred; the soonest
  use is a learned residual on MuJoCo if E flags conditions its parameter fit cannot fix (I offered to write that
  trigger into 3.329.E's follow-ups; the user has not answered).

## Workers
None of mine. The desktop (local) holds claim/3.329.D (12-08, attended runs this week, tilt record mode after
3.353.D's T3 failed). The board also shows 3.329.E, F, J as claimed (no claim branches seen: check with
`plan_section.py board` before briefing).

## Data landed
3.352 (dev `5c532361e`, fit-only D on hardwood, WiFi, stock): D2 ~42 deg per 90 commanded (lidar ratio
0.44-0.47; hand check 90.1); D1 stops 0.09-0.10 m at 0.4-0.5 m/s; D7 mass 2.903 kg (the model has 4.02 kg);
C4 FAILED, fit-only. Records `evaluations/mujoco-3329/rover/results/20261206-07/runs.csv`. Told the user.

## Next steps
1. Brief 3.329.E's fit-only part in a fresh worker on 3.352's data once its claim is free (or coordinate with
   the holder): the mass correction and track_scrub/pivot fit first; judging waits on held-out runs (D8).
2. When the desktop's attended runs land (12-08 to 12-11), brief E proper.
3. Owed: the Rover's put-back before it ships (desktop's job, queued).
4. CLAUDE.md is over SOFT (38,149): trim when convenient (procedure in `tools/claude_md_budget.py`).

## Done 12-07/12-08 (dev)
ORCHESTRATORS row `38f60d3c`; queue 3.329.D over WiFi `826c5070`; CLAUDE.md board line `0eda0a33`; CLAUDE.md
trim `6175d8d7`; specs two simulators `da7a2fc3`; queue two-evening order `d47ab132`. Artifact "MuJoCo for the
Rover" updated (section 5, status table).

## Quota
17:45 UTC 12-08: five_hour `allowed`, no overage; seven_day not shown.

## Learned
* A step with `rover` Waits cannot be claimed from the cloud; the decision goes to DESKTOP-QUEUE and the attended
  session writes it into the section's Log.
* 3.331.G's tilt record mode is on dev (`robot/tilt_guard.py`) although its row still reads "waits on review".
