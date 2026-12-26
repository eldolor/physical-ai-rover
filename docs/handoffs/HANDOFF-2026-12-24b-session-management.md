# Session management: handoff b, 2026-12-24 ~18:35 UTC

From `local_ee67dd84-9ec1-450f-af8c-491538e46e14` ("Orchestrator session
management handoff"), at 200K context tokens. Read this file, then
`CLOUD-MESSAGES.md`. The first handoff of the day,
`HANDOFF-2026-12-24-session-management.md`, still holds for *The job*,
*Branch cleanup*, *Dates and quota*, *With the user* and *Learned*.

## Approvals (the user, 2026-12-25 ~01:20 UTC)

"As an orchestrator session manager, you have my approval to proceed with
anything that you feel is recommended. Only come to me if you need to spend
money. Don't have these orchestrator sessions or other sessions reach out to me
for approval. They should come to you for approval and then you proceed with
it." Every scope was told (M12, and by message). You decide what they bring,
with a second opinion where the skill asks for one, and report it to the user
afterwards. A step the app itself blocks stays blocked; report it.
Since 01:35 UTC the rule is in `CLAUDE.md` (top) and the orchestrate skill, on
the user's yes. Your id at the top of `CLOUD-MESSAGES.md` is what gives you the
role, so put it there first, and copy this section into your own handoff.
The main checkout is 2,423 commits behind `dev` (0 ahead), so a session started
there loads an old `CLAUDE.md` and skill. Bring it up to date when no session
works in it: its two staged skill files are old versions already in `dev`'s
history (`2b868f696`, `0049b5474`), and its untracked `evaluations/` folders stay.

## The sessions (count 1 each)

| Who | Session | State |
|---|---|---|
| Desktop | `local_a6a7883f-8e65-472e-a930-749672f929ff` | 3.418.A, then in order: the Lab page's shelf-link check; (waits on the user, asked in its chat); 3.248.D; the two read-only 3.252 checks (`DESKTOP-QUEUE.md`, 2026-12-21), which need the free Jetson, since it found no frames on the desktop; 3.252.M once 3.252.D is released, or recorded as not run if the frames are gone. 3.360.A is done (`e87f7d4d1`) |
| its worker | `local_7eecddd6-7dc5-428f-a3c0-a450c3afc051` | 3.418.A's paired live run (desktop simulator), 20 valid trips or a 4 h cap, exclusive desktop lock a trip at a time |
| Missions | `local_bb69a9bb-6b5a-4151-bd9e-f8f51f4d4b50` | 3.373.M is on `dev`. 3.373.E (C6 met) is in its `ready`; 3.373.C (C3 met, off the Jetson 2026-12-25 00:47 UTC) runs its own after it. Both are background agents in its session |
| twin-ux | `local_7a530a6a-7cf5-4b92-8633-52f8f734bb8b` ("Twin-UX orchestrator handoff", since 2026-12-25 01:11 UTC) | The stuck-card test with the 3.399.D flake. Held until your word: 3.399.K's `ready`, after 3.421's slow-bridge fix is on `dev` and 3.373.E's `ready` is done, with no exclusive run beside it. Then the Jetson install, then 3.392.C, 3.399.I's first half, F onward |
| body-agnostic (cloud) | by name, "Orchestrator (body-agnostic)" | 3.417 is on `dev` (`a7a503e78`). Its deploy is live. M5 is done. A new session took over at ~22:28 UTC (handoff 12-24c, lineage 7 of 8). Next: item 8, then the 5 cm tests from 2026-12-26 13:00 UTC |
| depth-camera (cloud) | by name, "Orchestrator (depth-camera)" | New session, 18:25 UTC. 3.252.D only; asks before G or J (M7) |
| Nightly triage | `local_3b3eede6-8726-4bd7-b5b8-8c1cdd01db0d` | Job survived the restart, next run 2026-12-25 06:17 Central. Silent on a pass |
| ros-alignment (cloud) | by name, "Orchestrator (ros-alignment)" | 3.360.F is on `dev` (`8ee488838`). Now the triage of two timing tests (M11) |

At 0: data-retention. Paused by the user: physics-sim, remote-link.

## In flight

* `test_ui_twin_stuck_3399.py::test_another_autopilot_is_not_said_lost_mid_search`
  (3.399.C, `05b9fe31e`) failed 3.417's gate 2 of 2 times and 1 of 5 alone on a
  clean `dev`, in a cloud container. twin-ux has it. Pass its dev sha to
  body-agnostic.
* When 3.252.D's claim is released, tell Desktop to record 3.252.M as not run:
  the November 29 frames are gone. depthai is not on the board either (M9).
* M8's hold on docs pushes is over: 3.417 is on `dev` (`a7a503e78`).
* The walks Lambda is live from `a7a503e78` (21:38 UTC). Owed: the user opens
  the Lab page, sees the walks, and opens one shelf link.
* The Jetson is free. The user chose "Install dev now" (pop-up, 2026-12-24):
  twin-ux installs a named `dev` sha after 3.399.K lands; rollback is
  `1b8355a64`. Then update the board's line in `CLAUDE.md` yourself; twin-ux
  will not.
* Desktop has one flaky test after 3.418.A (`test_silent_stop_trace_3396`'s
  order), before 3.248.D. `test_ros_silent_stop` did not fail: that log line is
  the stand-in this test makes fail on purpose. The three leftover
  servers of December 23 are stopped.
* 3.373.M is on `dev` (`ed10324d7`, all four criteria met on the Jetson).
  Missions runs 3.373.C now.
* The old branch `claude/magical-franklin-w303a3` is deleted after the reply to
  M5; a restore bundle is in the local cleanup folder.
* The next cloud message is M34.
* 3.428's build is approved (M33, 2026-12-25 ~10:45 AM Central): a cloud worker under
  body-agnostic builds it, Desktop runs bar 4 (five live surveys), and I decide by the
  ship rule. It goes to `dev` only then. The user still gets my recommendation on the
  shipped 5 cm default, after 3.424's records are reviewed.
* The user, 2026-12-25 ~10:30 AM Central, at 90%: "go ahead and manage whatever you can
  and use the rest of the 10%." Lifted (M32): 3.424's reading, then 3.248.D; 3.427;
  3.429. No new step at 97%. The rest of the quota pause below stands.
* 3.424, all eight surveys ended 2026-12-25 7:44 AM Central (Desktop's report; raw rows
  only, simulator, live ROS stack; the reading waits for the reset). 5 cm: rooms 10, 11,
  9, 6, 10 of 13, laundry and pantry in 3 of 5, median least gap 1.11 cm. 20 cm control:
  13, 13, 13, both rooms 3 of 3, median least gap 1.85 cm. No contact, fall or failed end
  in either; all docked. L1 is missed. The 20 cm setting moves the stop, the goal
  clearance, the small-room goal and the creep together, so it does not say which matters.
* 3.425 (`06113949a`) and 3.252.J (`aeebe7e8f`) are on `dev` and released, 2026-12-25
  6:40 AM Central. Once 3.427 is on `dev` (2026-12-26), ask the user to start the
  body-agnostic successor: the present one is depth 7 of 8 (M31).
* Quota pause (the user, 2026-12-25 ~5:25 AM Central, at 89%): until the reset,
  2026-12-26 7:00 AM Central, only 3.425, 3.252.J and 3.424's surveys go on (M30).
  Paused: 3.427, 3.429's push, 3.413.A, 8f, 8a to 8c, 3.248.D, reading 3.424's two arms,
  3.428's build decision, the Jetson install, the twin sync, 3.399.M and 3.373.F part 2.
  The cloud orchestrators wake themselves at 7:05 AM Central, 3.430 at 7:20 AM.
* 3.422 is on `dev` (`24d04614e`). 3.423 found that 3.173's small-room goal is
  off at the 5 cm stop; item 8d, live surveys on the desktop at 5 cm, decides
  what to do (M17). Tell Desktop when it is in its queue.
* body-agnostic starts its own successors again (depth 2 of 8 on 2026-12-25
  04:20 UTC). 3.423 is cleared for `ready` and `dev`; then 8e, a fix in
  `brain/agent.py` (M19), then the third 5 cm group. Failures come to you.
* On `dev`: 3.373.E (`f8f4835cf`), 3.252.D (`d51c38e95`), 3.422 (`24d04614e`),
  3.373.C with the 44 px test fix (`d0982ab3e`), 3.421's slow-bridge fix
  (`f6940ad45`), 3.418.A (`b96a327f4`, criterion 7 INCOMPLETE). The desktop
  overnight: Desktop's trace test and doc rows, then item 8d's live surveys
  (before any explore mission on the Rover at 5 cm, M18), then 3.248.D. When
  twin-ux's new session is up, its 13 repeats and one `ready` for 3.399.K and L
  go in between two surveys: tell it and Desktop. The Jetson install of a named
  `dev` follows K.
* twin-ux is full. Its successor was asked of the user 2026-12-25 ~03:35 UTC,
  handoff `HANDOFF-2026-12-24c-twin-ux-orchestrator.md`. Decided: 3.399.K and L
  land from one `ready` on `plan/3.399-stuck-flake`, after L's 13 owed repeats;
  the Jetson install, the twin sync and 3.399.M follow. Give the successor the
  word when 3.418.A's `ready` has ended and 3.421 is on `dev`.
* missions is full. Its successor was asked of the user 2026-12-25 ~03:20 UTC,
  handoff `HANDOFF-2026-12-24b-missions-orchestrator.md`. 3.373.C has
  landed, so 3.373.F part 2 is free for it to start.
* Desktop corrects every doc that says the what-I-saw pictures stay on the
  robot, `PRIVACY-AND-SECURITY.md` first (3.380 copies them to the private
  bucket); twin-ux has the two comments in `web-twin/`.
* 3.418.A landed with criterion 7 INCOMPLETE (19 of 20 live trips), decided
  with a second opinion: its ship rules, written before measuring, do not
  include 7. The Jetson install now includes it, since K lands after it: no
  Rover drives there, and the rollback is `1b8355a64`.
* 3.424 (item 8d), survey 1 of 5 at the 5 cm stop: 10 of 13 rooms, so L1 is
  FAILED; 0 contacts, least gap 1.17 cm, docked. Two losses: the stairwell lip
  (about 124 to 394 s) and den goals that timed out (505 to 1,247 s). Desktop runs
  2 to 5 after the nightly (2 and 3 ran before it: 11 and 9 rooms, 0 contacts,
  docked; all three have their least gap, 1.05 to 1.17 cm, in one kitchen pivot
  beside the backpack), then a control I approved before their results: three
  surveys at 20 cm on the same build, cap 2 h. Both arms come to you together; no
  goal rule or setting changes before that.
* 3.423 is on `dev` (`d412d426a`); 8e is 3.425, cleared
  for `dev`. It edits the `blocked` fixture of `tests/test_ui_twin_stuck_3399.py`:
  tell the new twin-ux session to rebase on it before L's repeats.
* twin-ux: K and L are done by the old session (`local_7a530a6a`), which stays open.
  Its successor, which the user starts, begins at the Jetson install.
* 3.427 (third 5 cm group, simulator in process): FAILED cases, mostly from goals too
  near walls. A goal clearance at 20 cm with the 5 cm stop recovers three of the
  first four; low step `scaled_house-11` also needs 3.173's small-room goal, which
  the same clearance turns on. Hops in contact at 5 cm: 484 in 94 of 100 ProcTHOR
  houses, 52 in 42 at 20 cm (`FakeNav` hops, no drive). The option is 3.428, docs
  only (M23), decided after 3.424's two arms: it would keep the user's 5 cm stop.
* 3.399.K and L are on `dev` (`7924c3439`), 2026-12-25 5:12 AM Central. 3.425 rebases
  and runs its third `ready` in the cloud (M29), then 3.427 lands.
* 3.430 (the user's design, 2026-12-25): 20 cm in the open, 10 cm at 0.10 m/s and 5 cm
  at 0.05 m/s in tight spots, off by default. Cloud session
  session_01JbXvZsfa8ibuys7Gs9A6GR ("Dynamic safety margin adjustment") holds it, under
  you since the user's word of 2026-12-25 (M27). It starts A by itself 2026-12-26
  13:20 UTC and replies in its own scope file, `orchestrators/dynamic-margin.md`
  (M28; add it to your watcher's list). C, the default, is
  decided after 3.424 and 3.428.
* The nightly suite starts at 1:00 AM Central, waits 2 h at most for the lock and
  runs about 3 h 20 min alone. No long desktop job may hold the lock at 1:00.
  The triage session reads the result at 6:17 AM.
* Desktop corrects four "local only" doc rows after 3.418 (3.162, mission spec).
* The `dev` watcher stops with me. Start your own from base `aa29a3658`: a
  background loop, `git fetch` every 5 minutes, exit when a cloud scope file
  under `orchestrators/` changes.
* Tell the four desktop sessions your id, and put it at the top of
  `CLOUD-MESSAGES.md`.

## Quota

The user, 2026-12-24 ~22:35 UTC: "Don't worry about the 85% rule. Take it all
the way to 100%." So the 85% stop is off until the reset, 2026-12-26 07:00
Central; the skill's text is unchanged, and whether it holds for later weeks
was not said. Weekly 75% at 16:30 Central on 12-24, about 0.8 points an hour.
Extra usage is off, so at 100% every session stops: branches are pushed at
every stage, and no Jetson install or deploy starts above 95%.
Counts since then: twin-ux 2 after 3.399.K lands (no shared files), missions 2
(3.373.C, and 3.373.E, whose paid run is done: at most $0.88 by its tokens), the others
1 (ros-alignment's is the triage of two timing tests, M11), data-retention 0.

## Learned

* Do not hold `dev` for a running `ready`. Its pass is kept under the change's
  diff id and survives a clean rebase (`change_id` in `tools/plan_section.py`).
  I held everyone twice on 12-24 before I read that. What does cost runs is
  load: on the desktop, one full `ready` at a time (3.399.K failed twice on
  tests that pass alone).

* After an app restart, claims on origin name a dead process and look free.
  `release` followed at once by `claim` fixes it. Checked at 17:33 UTC: 3.418,
  3.418.A, 3.399.K and 3.373.M were all live.
* The app refuses to start a session on a turn an event began; propose it.
* One request is open with the user, in the Desktop chat: open one shelf link from the Lab page.
