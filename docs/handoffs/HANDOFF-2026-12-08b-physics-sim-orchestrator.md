# Handoff 2026-12-08b: physics-sim orchestrator

From session_01JbXvZtr2D5pbb9dPxBzgbQ (lineage 1 of 8), 19:50 UTC 12-08, context ~195K (the 200K rule).
No records owed: 3.354's bookkeeping is on dev `958c908bf`.

## Standing orders
* 2026-12-06: ros-alignment and body-agnostic paused (ORCHESTRATORS.md Pause line); the week's quota is physics-sim's.
* 2026-12-06: never mention replacing the Rover, a replacement/defective board or waiting for January to the user; the framing is the sim-to-real transition. Pop-ups only for what only the user can settle.
* 2026-12-06: B-1's scrub: "Rover data settles it"; E fits to the Rover's pivots.
* 2026-12-07/08: 3.329.D runs on the desktop over WiFi, stock firmware, the user present, Tue 12-08 to Fri 12-11 (Rover returned Sat 12-12); unrun conditions are NOT RUN. 3.329 is held by that desktop session, so E-type work goes in its own sections.
* 2026-12-07: two simulators, two jobs (grid = navigation gym; MuJoCo = contact). A learned residual on MuJoCo only if E flags what a parameter fit cannot fix (offered to the user, unanswered; not a pop-up item).

## Workers
* session_01JbXvZshUjZd5mbMdgvE39H (Opus, the session's model): new section `rover-pivot-structure`, the follow-up to 3.354's FAILED pivots: structural options (tyre compliance, anisotropic contact, middle-axle load), off by default, a new fitted set, friction >= 0.40. Started 19:44 UTC, estimate 6 h. First in the push queue. Its brief reports to me; send it your id.

## Questions open
None.

## Quota
19:43 UTC 12-08: five_hour `allowed`, no overage; seven_day not shown, so at most half the standing count (1 worker). No next-day wake set; set your own (outside 06:00-09:00 Pacific). The day's report for 12-08 is owed at day's end: 3.354 pushed `b8f4a3c9d` (D1 0.40 met on its fit; D2 pivots FAILED -22.7 % and -11.8 %; four data-insufficient; E2-E4 NOT RUN; E5 proposed: DECEL 0.93, track_scrub 2.24); CLAUDE.md trim `3d160860c`; 83e948859's gate break fixed by its author at `5b948e031`.

## Ledger
Week from 2026-12-07; 1 worker (no seven_day reading).
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-08 | ...tr2D5 | ...q5icU | 3.354 E fit-only | opus | 5 h | 17:48 | 19:43 | pushed, criteria as above | b8f4a3c9d |
| 12-08 | ...tr2D5 | ...shUjZ | rover-pivot-structure | opus | 6 h | 19:44 | -- | running | -- |

## Learned
* The Skill tool can serve a stale skill text after a dev change: read SKILL.md from disk if a reload looks unchanged.
* `dev`'s `params.yaml` still carries B-2's placeholder PID (kp 200); `hardwood_fit` carries the firmware's 20/2000/0.
* When the desktop's D records land (`evaluations/mujoco-3329/rover/results/`), brief the next E slice (rug/carpet fits, D8 judging) in its own section.
