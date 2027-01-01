---
scope: desktop
kind: desktop
session: local_a5b6a0a8-b112-4dc9-b5fb-ddf9828d24e4 (the user started it; took over from local_a6a7883f-8e65-472e-a930-749672f929ff, 2027-01-01 22:55 UTC)
handoff: HANDOFF-2027-01-01-desktop-orchestrator.md
slots: 0 (2026-12-27, session management)
running: none
paused: no
updated: 2027-01-01 22:55 (local_a5b6a0a8-b112-4dc9-b5fb-ddf9828d24e4, took over)
---

# desktop

## Queue

The user, 2026-12-13 (quota): this week only 3.342.B ran (on dev `90339ee31`, 2026-12-14); 3.230.D-live, 3.377.A, 3.379.A and 3.378.A are parked until the replacement Rover arrives.

3.380.E, December 21: criteria 6, 7, 10 (isolation, on AWS) and 16 are recorded (`2f71718d9`), claim released. Open: `IfMatch` (a `fleet_retention` line that rewrites a pointer), item 7 (3.385's), a second real rover.

3.230.D-wire (`ea4eb087e`) and D-live (`0c04290f7`) done December 21, all 4 D-live conditions met (simulator on the desktop); claims released. 3.377.A done (`ec2b0c9c6`): the cause is a queue plus a shared GPU; its fix, 3.377.B, is not started while the local VLM is off. 3.379.A closed on 3.272's record. 3.378.A stays parked. 3.260.J done (`467c15130`, L-J met, simulator on the desktop). 3.228.C desktop half done (`b682af1d5`, B1 met at the bar, 8 of 10; step 4 on the Rover owed). Seen there, not yet a step: an escape REVERSE ran past `RemoteRobot`'s 10 s timeout (nook 8). 3.360.A done (`e87f7d4d1`, simulator on the desktop): criterion 1 FAILED on the tape half (7 of 14 checks over the 1 degree heading bar, from the ±1 degree reading noise; the jump half met, 3 of 3), criterion 2 met; 3.360.B-E wait on the Rover. The user confirmed to me on December 23 that criterion 1 stays FAILED, with no amendment and no re-run; before the Rover run, 3.360.B gets a heading bar a person can read, written down first and given a second opinion. 3.387.D done (`5255a83d0`, 4,805 old versions against 6,000, S3 read 2026-12-23 16:45 UTC). 3.380.E IfMatch line still open (9 daily passes, 12-15 to 12-23, none shown to rewrite a pointer). 3.410 done (`cfd6928f8`, simulator on the desktop): one 7 s budget per brain request; second opinion LAND; criterion 4 stays FAILED (2 of 5 nooks docked in the first batch); paired repeat 9 of 10 docked against 8 of 10 on `dev`'s code. The walks Lambda is live from `529c10baf` (2026-12-24, the user's yes in my chat).

3.418.A done (`b96a327f4`, simulator on the desktop): `wedged()` is also true under 20 cm ahead with under 2 cm of turn room. Criteria 1 to 6 and 8 met, 7 INCOMPLETE (19 of 20 valid live trips), landed with it on a second opinion and session management's yes. 3.417's walks Lambda is live from `a7a503e78` (2026-12-24 21:38 UTC). 3.252.M is recorded as not run (`03e9b298e`).

3.424 done (`c6e560607`, simulator on the desktop, item 8d). At the 5 cm stop, five surveys: 10, 11, 9, 6 and 10 of 13 rooms, laundry and pantry 3 of 5, so L1 FAILED; 0 contacts, 0 falls, docked 5 of 5, so L2 and L3 are met. At the 20 cm stop, three surveys: 13, 13, 13. Kept for the next arm: `~/picar-traces-3424/`, the image `vision-picar-ros:plan-3.424`, the volumes `picar-maps-3172e` and `picar-maps-3424`.

3.248.D done (`419e3b135`: 0.611 ms quiet, bar kept at 1.0 ms). 3.396.F: two nights read, no verdict, the step waits for a night with a wall-clock failure. 3.428's bar 4 run (simulator on the desktop): 13 of 13 rooms in five of five, 0 contacts, docked 4 of 5, so FAILED on L3 (M49); the table is in 3.424's section, the rows go to `dev` with 3.428's branch (M50). Claim 3.424 is held until they are on that branch.

For body-agnostic, 3.260.K (M51's list, from `run-20261225-122218`, survey 1 of 3.428's bar 4): on `dev` since `30796287a`, `evaluations/live-surveys-5cm-3424/lip-stalls-3428.jsonl` and the last part of 3.424's section. Simulator; reviewed against the raw logs. In short:
* The brain's reading astern is logged. At the 9 of 13 stalls whose REVERSE was refused (it needs 19.5 cm) it was 25.6 cm once, else 17.0 to 17.5 (`scan_footprint` 3 times, `drop_unseen_astern` 5 times). Ahead it read 5.0 or 2.5 cm (`drop_edge`). So `_creep_ends()` never asked for a creep back. 8 of the 9 refusals were the brain's own check and never reached the server.
* CORRECTED 2026-12-26: on the trip home three short reverses ran, 11.5, 7.8 and 8.1 cm. They are `brain/dock.py`'s `_back_off()` at speed 20 for 0.75 s, not creeps (speed 5). Each time nav2 drove 7.8 to 8.3 cm back to the lip. So a speed-20 reverse had room and alone did not free the robot, 3 of 3; no creep back was tried in this run. nav2's planned path is not in any of the run's files, so whether it crossed the stairwell cannot be told.
* After 12 of 12 escapes nav2 turned the robot back toward the stairwell, whatever the goal. `explore_drops` was on but held nothing: it takes evidence-mode blocks only, and 0 of 2,435 were. nav2 had one keepout there, from 1,594.6 s.

Landed 2026-12-26 at `30796287a` on one `ready` (fast 10,830, UI 906, timing 231, no failures): the privacy text (what the board's backup and the collector copy), 3.387's `timing` mark, 3.335's recorder test, 3.424's lip and pivot records. 3.396.I (the nightly's guards) landed before it, at `4955e14c1`. 3.380.E's IfMatch line waits for the user's first real forget.

Daily nightly triage (this scope's from December 27, 2026; handed over by the nightly triage session on December 26). Once a day at about 6:15 AM Central:

* Read `~/.local/state/vision-picar/nightly-latest.txt`. A PASS needs nothing. December 27's result goes to session management either way (3.396.J needs it); after that only a FAIL or a missing report does. Nothing goes to the user (M76).
* For each new failure: claim the owning section and write the method there first. Then 10 runs alone and its file once, under `desktop_lock.py exclusive --priority normal`, at `origin/dev`. Record the overshoot or the failing value beside earlier nights, push, release the claim. Label every number desktop simulator.
* Already owned, not triaged again: the slow-bridge test and `test_debrief_3359`'s d7 (3.421); `test_silent_stop_trace_3396`'s order and `test_ros_silent_stop` (this scope); the stuck-card test and `test_debug_info_has_no_code_map_or_picture` (3.399.L); the joystick wiggle test (3.399.K).
* The reminder lives in the orchestrator's session only and ends with it, or after 30 days: a successor sets it again.

Landed 2026-12-27 at `4caa52553` (`ready`: fast 11,022, timing 234, no failures): 3.396.J's two test edits. E4 is dropped, no verdict.

Report to session management (January 1, 2027): this session was down from December 28 to today; the five nights are read in 3.396. 3.396.J's bar 4 is MET. December 28's failure was line 85, the setup, no stop bar (M119's request is done). The nightly has timed out three nights running, so 1,533 to 2,027 tests a night have not run.

Reply to M228 (January 1, 2027):

* Landed at `b386cd7e8`: the nightly's limit, 24,000 s, and the serial order test. `ready` passed before a clean rebase over the CLAUDE.md trim: fast 11,991, timing 251, no failures. A Sonnet review found no bug.
* The unit is installed again and read back: `TimeoutStartSec` 33,600, next run January 2, 1:00 AM Central, enabled. `RuntimeMaxSec` is not in the unit; the script puts it on the run itself, limit plus 120 s (24,120).
* The test (desktop simulator): 20 of 20 alone under the exclusive lock. Red when a log row is dropped, when two rows are swapped, and when a command is given and never written.
* `/tmp` at 1:20 PM: 36 MB of 7.5 GB, 1%. At 12:36 PM it was 53 MB, and its largest folders were `pytest-of-anshu` 19 MB and `claude-1000` 11 MB; the other three were 20 KB or less. No quota tool is installed, so I have no number for the quota. I look once more before 1:00 AM.
* My size: 267K tokens, over 200K. The new handoff is `HANDOFF-2027-01-01-desktop-orchestrator.md`.

Sessions on the desktop (January 1, 2027, 12:36 PM Central). Only two are alive: this one and the weekly CLAUDE.md trim, which has since landed (`10d0f0308`). The rest are stopped. I match claims by section, not by session, so I name none for the stopped ones; `claim/` on origin holds about 80 names, most of them released and waiting for deletion.

| Session | Last active | Folder | Unlanded work in its folder |
|---|---|---|---|
| Session management handoff (`896d9289`) | December 27 | angry-kapitsa-676d76 | none; the app says it waits for input |
| Orchestrator (twin-ux) (`0aee4420`) | December 27 | musing-davinci-980aef | none there; see twin-3399R below |
| Orchestrator (twin-ux) (`6132fa8b`) | December 27 | wonderful-lehmann-16e71c | none |
| Orchestrator (missions) (`1d3ee1cd`) | December 27 | sad-hofstadter-37fdc8 | none there; 3.444's branch is on origin |
| Missions orchestrator handoff (`2408d715`) | December 26 | suspicious-khayyam-58deab | none |
| Nightly failure triage (`3b3eede6`) | December 26 | jolly-almeida-889576 | none; its job is mine |
| Communication rules consolidation (`a7789851`) | December 26 | main checkout | see below |
| Orchestrator session management handoff (`ee67dd84`) | December 26 | main checkout | see below |
| Orchestrator (digital twin UI) (`a15de51b`) | December 26 | main checkout | see below |
| Orchestrator (jetson-firmware-update) (`79d80b16`) | December 24 | epic-almeida-1818d2 | none |
| Questions (`174b0e18`) | December 23 | modest-haibt-2629de | none; its commits are on `main` |

The old twin-ux folder, `twin-3399R` on `plan/3.399-R-stop-mark-r3`, looked at only:
* 11 changed files, not committed, all under `evaluations/`: `dock-3156/live.py`, `dock-3156e/live.py`, `jetson-fmea-3135/fmea.py`, `jetson-perf-3136/lat.py`, `mission-start-gap-3443/run.py`, `person-stop-384/live_check.py`, `restart-after-end-3434/run.py`, `resume-3156/live.py`, `schedule-3163/week.py`, `start-reads-3445/run.py`, `ux-3132/measure.py`. Each differs from `dev`'s copy, by 1 to 21 lines added.
* 11 commits not on `dev`, from `a4e5f0e25` to `76e3e6010`. 3.399.R landed from a later branch.

Commits that are on no remote: `plan/3.392-tailnet-board` (5, with the phone hand drive's rows), `archive/3.137-battery-ladder-amend3` (16), `plan/3.399-R-stop-mark-r2` (1), `land-3399K` (6, five of them on `dev` as the same change), `plan/3.399-O-shutdown-confirm` (2, both on `dev` as the same change).

Not committed elsewhere: 64 files in `agent-a84b49fe9beadbf9f` and 1 folder in `agent-a5d1f8369fe78c747`, both 3.374's results; 14 paths in the main checkout, two of them edits to the orchestrate skill already staged.

Answered by M230 (January 1, 2027): the user starts my successor after January 2, 13:00 UTC, in a new desktop session, with this prompt: `Run the orchestrate skill (Skill tool, skill "orchestrate", args "desktop"). Take over from local_a6a7883f-8e65-472e-a930-749672f929ff: read docs/handoffs/HANDOFF-2027-01-01-desktop-orchestrator.md first; confirm to it by send_message.` Until it confirms I look at `/tmp` before 1:00 AM and watch the nightly, nothing else. The successor's order of work is M230's point 2.

Taken over January 1, 2027, 4:55 PM Central, by local_a5b6a0a8-b112-4dc9-b5fb-ddf9828d24e4. The daily nightly reminder is set again. Until January 2, 7:00 AM Central this scope only looks at `/tmp` at 12:15 AM and checks that the 1:00 AM nightly starts. `/tmp` at 4:52 PM: 35 MB of 7.5 GB, 1%.

Next: (1) the January 2 nightly, the first with the 24,000 s limit. (2) A second run of 3.428's bar 4 when session management sends a build; keep `plan/3.424-arm-3428` (never merge it: it carries 3.428's product code), the image `vision-picar-ros:plan-3.424`, the volumes `picar-maps-3172e` and `picar-maps-3424`, and `~/picar-traces-3424/`. The Lab page check is with the user; session management carries it.

3.396.H done (`cfdc02046`): the trace's file is named from one clock reading; the "stays on the robot" lines are corrected.

Approvals (the user, 2026-12-24, top of CLAUDE.md): questions go to session management, not to the user. Every successor copies this rule into its handoff.

Running; no workers until the user asks, then one at a time (the user,
2026-12-09). Rover work belongs to the Rover session: ask it before taking
the board lock.

3. 3.378.A (free; late wheel-loop ticks under the steady load), board lock; opened 2026-12-12 from 3.136.B, evidence only. Parked.

Done 2026-12-12: 3.136.B (`8f556ce0e`, P8 FAILED, now 3.377) and 3.136.C (`c16d8d040`, on runs 3-4 with no further run; P7 FAILED, now 3.379). The user, 2026-12-12: no next worker yet.

Waiting on the replacement Rover (due late January 2027), though the board shows them free: 3.137.D (the 10 plug/unplug cycles need the Rover's charger, UPS and pack) and 3.135.D (battery cycles).

Blocked by another owner: 3.136.D, 3.136.E and 3.136.R wait on the Rover;
3.202.C waits on the exclusive lock.
