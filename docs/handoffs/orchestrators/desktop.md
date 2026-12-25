---
scope: desktop
kind: desktop
session: local_a6a7883f-8e65-472e-a930-749672f929ff
handoff: HANDOFF-2026-12-18-desktop-orchestrator.md
slots: 1 (2026-12-24, by the session that manages the orchestrators)
running: none until the quota reset (December 26, 7:00 AM Central)
paused: no
updated: 2026-12-25 20:54
---

# desktop

## Queue

The user, 2026-12-13 (quota): this week only 3.342.B ran (on dev `90339ee31`, 2026-12-14); 3.230.D-live, 3.377.A, 3.379.A and 3.378.A are parked until the replacement Rover arrives.

3.380.E, December 21: criteria 6, 7, 10 (isolation, on AWS) and 16 are recorded (`2f71718d9`), claim released. Open: `IfMatch` (a `fleet_retention` line that rewrites a pointer), item 7 (3.385's), a second real rover.

3.230.D-wire (`ea4eb087e`) and D-live (`0c04290f7`) done December 21, all 4 D-live conditions met (simulator on the desktop); claims released. 3.377.A done (`ec2b0c9c6`): the cause is a queue plus a shared GPU; its fix, 3.377.B, is not started while the local VLM is off. 3.379.A closed on 3.272's record. 3.378.A stays parked. 3.260.J done (`467c15130`, L-J met, simulator on the desktop). 3.228.C desktop half done (`b682af1d5`, B1 met at the bar, 8 of 10; step 4 on the Rover owed). Seen there, not yet a step: an escape REVERSE ran past `RemoteRobot`'s 10 s timeout (nook 8). 3.360.A done (`e87f7d4d1`, simulator on the desktop): criterion 1 FAILED on the tape half (7 of 14 checks over the 1 degree heading bar, from the ±1 degree reading noise; the jump half met, 3 of 3), criterion 2 met; 3.360.B-E wait on the Rover. The user confirmed to me on December 23 that criterion 1 stays FAILED, with no amendment and no re-run; before the Rover run, 3.360.B gets a heading bar a person can read, written down first and given a second opinion. 3.387.D done (`5255a83d0`, 4,805 old versions against 6,000, S3 read 2026-12-23 16:45 UTC). 3.380.E IfMatch line still open (9 daily passes, 12-15 to 12-23, none shown to rewrite a pointer). 3.410 done (`cfd6928f8`, simulator on the desktop): one 7 s budget per brain request; second opinion LAND; criterion 4 stays FAILED (2 of 5 nooks docked in the first batch); paired repeat 9 of 10 docked against 8 of 10 on `dev`'s code. The walks Lambda is live from `529c10baf` (2026-12-24, the user's yes in my chat).

3.418.A done (`b96a327f4`, simulator on the desktop): `wedged()` is also true under 20 cm ahead with under 2 cm of turn room. Criteria 1 to 6 and 8 met, 7 INCOMPLETE (19 of 20 valid live trips), landed with it on a second opinion and session management's yes. 3.417's walks Lambda is live from `a7a503e78` (2026-12-24 21:38 UTC). 3.252.M is recorded as not run (`03e9b298e`).

3.424 done (`c6e560607`, simulator on the desktop, item 8d). At the 5 cm stop, five surveys: 10, 11, 9, 6 and 10 of 13 rooms, laundry and pantry 3 of 5, so L1 FAILED; 0 contacts, 0 falls, docked 5 of 5, so L2 and L3 are met. At the 20 cm stop, three surveys: 13, 13, 13. Kept for the next arm: `~/picar-traces-3424/`, the image `vision-picar-ros:plan-3.424`, the volumes `picar-maps-3172e` and `picar-maps-3424`.

3.248.D done (`419e3b135`: 0.611 ms quiet, bar kept at 1.0 ms). 3.396.F: two nights read, no verdict, the step waits for a night with a wall-clock failure. 3.428's bar 4 run (simulator on the desktop): 13 of 13 rooms in five of five, 0 contacts, docked 4 of 5, so FAILED on L3 (M49); the table is in 3.424's section, the rows go to `dev` with 3.428's branch (M50). Claim 3.424 is held until they are on that branch.

Paused until the reset (session management, `local_ee67dd84-9ec1-450f-af8c-491538e46e14`, 2026-12-25). Then: (1) two doc lines: `control/nogo_store.py` says no-go zones are never uploaded, but the board's backup copies them; `PRIVACY-AND-SECURITY.md` leaves out 3.373.C's collector. (2) A second run of 3.428's bar 4 when session management sends a build; keep `plan/3.424-arm-3428` (never merge it: it carries 3.428's product code), the image `vision-picar-ros:plan-3.424`, the volumes `picar-maps-3172e` and `picar-maps-3424`, and `~/picar-traces-3424/`. (3) 3.260.K when it is ordered. The Lab page check is with the user; session management carries it.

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
