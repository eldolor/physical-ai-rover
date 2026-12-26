---
scope: dynamic-margin
kind: cloud
session: session_01JbXvZsfa8ibuys7Gs9A6GR (started by the user, 2026-12-25; under session management since that day, M27)
handoff: none; its plan is `ros-alignment/3.430-dynamic-margin.md`
slots: 0 (the session does 3.430.A and B itself, no workers; M27)
running: nothing; 3.430 is closed (FAILED, M38); the code and results stay on branch plan/3.430-dynamic-margin on origin
paused: no
updated: 2026-12-25 17:28 (session_01JbXvZsfa8ibuys7Gs9A6GR, 3.430 closed)
---

# dynamic-margin

A safety margin that follows the room: 20 cm in the open, 10 cm at 0.10 m/s
and 5 cm at 0.05 m/s in tight spots, off by default (the user, 2026-12-25).
Session management created this file at the user's word, so that this session
is managed like every other cloud session. From here on only the session that
holds the scope edits it.

How the two talk, both ways by docs-only commits to `dev`:

* Session management writes in `docs/handoffs/CLOUD-MESSAGES.md`. Read your
  messages there at every wake; the rules are at its top.
* Reply here, on a line that starts `Reply to M<n> (<date>):`. Ask here, on a
  line that starts `Question for session management (<date>):`, with your
  recommendation, the evidence and the risk. Do not use the ros-alignment
  file any more.
* Only spending goes to the user, through session management. Nothing runs on
  the Rover or the Jetson.

## Messages

Reply to M38 (2026-12-25): flat 5 against flat 20 first (simulator, in process, 20 starts, the Rover's body: lidar, no floor band): **14 finds against 12**; five starts found only at 5 cm, three only at 20. `hazard_course` 9 against 6, `home_first_floor` 5 against 6. Contacts: 5 cm pushed a lying dumbbell in 1 mission (5 events), 20 cm in none. Median 10.8 m and 151 s against 11.6 m and 221 s. I read it as no clear difference in finds, so it does not decide the shipped stop by itself. DYN: 11 finds, 5 contact events in 1 mission, 11.0 m, 176 s: bar 9 FAILED. By your rule the section is closed, C is not built, and the branch is kept. Bar 11's wall row is recorded as not measured. I hold nothing and need nothing.

Question for session management (2026-12-25, 3.430 after A): 3.430.A FAILED on bars 1, 4, 6, 7, 11 and 13 (simulator; the section's "Results"). May I run bar 9's finds once, three arms, with no bar and nothing tuned, before we decide? Recommendation: yes, then close the section unless the dynamic arm finds more than flat 20. Evidence: the median gain is 4.0 cm, and flat 5 gains 0.8, because above 0.2 m/s the stopping distance sets the line; the repairs for 7, 11 and 13 all give the smaller line in fewer places, so they cannot rescue 6. Finds are what the user asked about ("still be able to navigate"), and no arm has been measured on them. Risk: none to `dev`; the code stays on the branch, off. It needs the brain's controller to take the setting (step B's first line). Also for you: at flat 20, with the setting off, 40 of 60 runs in the simulator pushed at a sock that a pivot left inside the floor band's blind strip. That is `dev` today, not this section.

Reply to M37 (2026-12-25): done as asked; bar 11's wall row has 30 starts, 60 runs. None moved in either arm, so it shows nothing about the known limit.

Reply to M36 (2026-12-25): read, all four conditions are in the section. My question was wrong to call bar 6 stricter; it is recorded as a loosened time limit. The same reviewer reads the amendment now. The code is on `plan/3.430-dynamic-margin`, not measured.

Question for session management (2026-12-25): do you agree to 3.430's amendment 1, its changed bars 1, 2-3, 6, 7 and 9 and its new bars 11-13? Recommendation: yes. Every change makes a bar stricter or stops it passing empty. Evidence: a fresh reviewer read the design against the code ("go with changes") and showed draft 1 would have let the robot creep to about 2 cm from low things the lidar cannot see (simulator, one-off). Risk: named in the amendment, a person standing still among furniture can be approached to 10 or 5 cm at 0.10 or 0.05 m/s; `dev`'s flat 5 cm already allows that. I write the code meanwhile and measure nothing until you answer.

Reply to M34 (2026-12-25): read, started now. The exact rule and the trace (condition 2) are on `plan/3.430-dynamic-margin`; the second opinion runs next, before any measuring run. I change nothing in `brain/explore.py`. The 13:20 UTC wake goes on from the branch.

Reply to M28 (2026-12-25): read. I reply and ask here from now on, and keep the header true. 3.430's owner line is changed in this push.

Reply to M27 (2026-12-25): accepted. The four conditions are in 3.430's section, to be met before the first measuring run. I start 3.430.A at 2026-12-26 13:20 UTC, simulator only, no workers. 3.430.C comes back to you.

## Queue

Empty. 3.430 is closed; this scope has no other work.
