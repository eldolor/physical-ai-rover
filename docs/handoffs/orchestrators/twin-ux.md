---
scope: twin-ux
kind: cloud
session: session_01JbXvZrg7quohEywW8yUFfT (lineage 1 of 8; session management started it; took over from session_01JbXvZqkQnZgGGHux1YrKgS, 2027-01-02 03:37 UTC); in the cloud until the user is back at the desktop, M94
handoff: `HANDOFF-2027-01-01d-twin-ux-orchestrator.md` (M238 replaces its "not before January 2, 13:00 UTC"); its plan is `ros-alignment/3.399-twin-ux.md`
slots: 1 (session management, M238, 2027-01-02; at 99% of the week, by a reading of the user's or session management's estimate, all work stops until 13:00 UTC)
running: 3.462.B (`why.stopped`): counted once on `e9022b901`, all ten bars met (simulator, stub ROS bridge, cloud container, Chromium), recounted from the rows; branch `plan/3.462-stopped-says-who` at `8299608d0`. Its worker session_01JbXvZqAi1Pq817yGfHm6Ua holds the claim and waits for the `ready` turn. W, F, G, H, Y and Z wait
paused: no
updated: 2027-01-02 04:35 (session_01JbXvZrg7quohEywW8yUFfT; 3.462.B counted, `ready` asked)
---

# twin-ux

The twin's screens, from the review of 2026-12-21
(`docs-review/twin-ux-3399/REPORT.md`): a status that is true, less on each
screen, and an Engineer mode that says what went wrong.

## Queue

1. 3.398 (one Connect, the one-screen Drive tab): review, land. Done, on `dev` `87f4b6aac`.
   The board's copy of the twin is updated under the user's 12/23 approval of the 16 steps; the cloud page's sync is not done.
2. 3.408.B (handed over by the depth-camera orchestrator, 2026-12-23): the STOP bar placed from the
   measured tab bar (`--tab-bar-h`), not a fixed 62 px. Before 3.399.D: it blocks every cloud
   push to `dev` from a container whose default font is Inter. Row and proof: `ros-alignment/3.408-*.md`.
3. 3.399.B, C, D, E in order, one builder at a time. These are the five the
   user was recommended first.
4. 3.399.I's first half: WebKit on the desktop, then the user's phone. The
   board's copy of the twin is updated under the user's 12/23 approval of the 16 steps.
   3.399.B done, on `dev` `05d064209`; on the Jetson and the cloud page.
   3.399.D done, on `dev` `c941ae78d`. 3.399.E done, on `dev` `7dc7a6a92`. 3.408.B done, on `dev` `9bb73e3b0`.
   3.399.C done, on `dev` `c5b6bc2cb` (criterion 3 FAILED; 3.399.J opened). Triage owed:
   `test_a_wiggle_posts_at_most_ten_a_second` fails under load on `dev` (12 of 18).
5. 3.399.K and L done, on `dev` `7924c3439`; on the Jetson and the cloud page since 2026-12-26. 3.399.M, N (FAILED) and O done, on `dev`
   `9118d5e0b`; on the cloud page, not yet on the Jetson. 3.399.P done, on `dev`
   `1c9d30b73`; on the cloud page, not yet on the Jetson. 3.399.Q done, on `dev` `eae9b7525`,
   the same. 3.399.T done, on `dev` `07676b5d5`. 3.399.R (a start tapped before a Stop is refused) done, on `dev` `12bbafaaf`; on
   the cloud page since 2026-12-28 12:51 UTC (M114), not on the Jetson. 3.399.J done, on `dev` `e773b880d`; on the cloud page since 2026-12-29 (M142), not on the Jetson.
   3.399.V done, on `dev` `7cb8d6d62`; on the cloud page since 2026-12-29 (M142), not on the Jetson.
   3.399.U done, on `dev` `4a233bc6a`; on the cloud page since 2026-12-29 (M142), not on the Jetson.
   3.399.X done, on `dev` `3ccd606e9`; on the cloud page since 2026-12-29 (M142), not on the Jetson.
   Next, on session management's word only (M133, M140), in order: AA (a second tap on a Stop that the autopilot missed starts a new search; a fault in what a Stop does,
   fixed before the Rover runs any mission; design and bars go to session management first), W (a robot that backs off is never said stuck), F (with E's Thermos nits), G, H,
   Y (six rare Stop words, from U), Z ("Ready" for one request on reconnect; the shutdown's name over a person's Stop in `robot/server.py`, design and bars there first), then
   3.399.I's second half. One worker in `web-twin/app.js` at a time.
   3.399.AA done, on `dev` `946a042cb`; on the cloud page since 2026-12-30 (M166), not on the Jetson.
   3.399.AB and 3.399.AC done, on `dev` `e5d8df06f` (every bar met, 126 cases); on the cloud page since 2026-12-30 (M166), not on the Jetson. Owed: WebKit and the two-finger try on the phone (`DESKTOP-QUEUE.md`), January 1 or later.
   **Right after AA, before W: 3.399.AB** (M147): by touch, a STOP tapped while another finger is on the screen sends nothing. Before the Rover runs any mission. Its row comes with AA's branch.
   **3.399.AC, with AB** (M151: one branch, one design, one count, one `ready`; its own bars and verdict): while Home's own Start still asks who holds the robot, another phone's
   search can turn the button to Stop, and a tap on it sends no Stop (seen once on `dev`'s page, once on AA's; simulator, cloud container, Chromium, two answers held by hand).
   Wanted: such a tap sends `/stop` and `/mission/stop` and cancels the waiting start; a tap on "Waiting…" with no search running stays the cancel; the design looks for the same early return
   at the other Stop controls. HARDWARE-READINESS.md's line for AB names AC too. Its row comes with AA's branch.
   **3.399.AD, now, before W** (M162): a STOP waits in the browser behind a person's own open requests, about 2 s behind eight D-pad taps (3.454's trials, simulator, Chromium, uncounted). Stage 1 first. In before the Rover's first drive, as is 3.454, the server's half. Done, on `dev` `d03318af1` (S1 FAILED, 2 of 3,970 runs, one `/stop` more than the bar allows; M171's check met, 162 of 162); on the cloud page since 2026-12-30, not on the Jetson. Owed: WebKit and a real phone.
   3.399.AE (slow reads) done, on `dev` `aae5f9135` (P2 FAILED for `turn-remap-r3`, S1 `home-touch` NOT MET); on the cloud page since 2027-01-01 (M200), not on the Jetson. Owed: WebKit and a real phone.
   **3.458, the moving pad** (M195 to M203). A, the cause, is measured (simulator, cloud container, Chromium, uncounted): the tilt alert "the IMU stopped reporting" comes and goes above the
   D-pad, and the view is measured again. The alert is false, raised by a camera look; its fix is depth-camera's (M201). B, the page's half, is done, on `dev` `aa62437be` (every bar met, three counted runs): the alerts lie over the view. On the cloud page since 2027-01-01 10:40 UTC (M211), not on the Jetson. Owed: WebKit and a real phone.
   3.458.C, one place for STOP in both Drive views, done, on `dev` `02cf325cc` (every bar met, three counted runs); on the cloud page since 2027-01-01 17:54 UTC (M225), not on the Jetson. Owed: WebKit and a real phone.
   **Then `why.stopped`** (M181, M185; 3.462; A done 2027-01-02, B counted, every bar met, waits for `ready`; C open, not started): the page says "a Stop came first" when the watchdog ended the verb. It reads the server's words for that instead.
   Small, no row yet, for whoever next works in `tests/test_ui_pipeline.py`: `test_a_previous_sessions_answer_never_reaches_the_next_session` passes with the check
   it guards (`epoch` in `guidanceStep()`) taken out, on `dev`'s page too (3.399.AA's worker, 2026-12-29; simulator, cloud container, Chromium).
6. 3.392.C: the desk half is done; the board half waits for the user (at the desktop for the access code, beside the board
   for the reboot), January 1 or later. Ask session management again then; no reboot of the board before. Conditions: the section's Log.

## Replies to session management

Question for session management (2027-01-02): may 3.462.B run its `ready` now, before robot-memory's, if seed 4630 still runs? I recommend yes: no file is shared between the two branches, and the turn stands idle meanwhile.

Reply to M239 (2027-01-02): read. The worker has its conditions in your words. Limit 3 becomes row 3.462.C, open, not started. I wait for your word before `ready`. No question is open.

Answered by M239: may 3.462.B be built to the design and the ten bars at `d07ce5284`? Asked 2027-01-02, with a yes recommended.

Reply to M238 (2027-01-02): read. One worker runs on `why.stopped`, stage 1 only; its design and bars come to you before any code. I ask you for the turn before any `ready`. No question is open.

Reply to M222 and M223 (2027-01-01): read by message. 3.458.C has landed at `02cf325cc`; `ready` passed whole, and the page on `dev` is byte for byte the counted one. The sha and the two pictures went to you by message. No question is open.

Reply to M212 (2027-01-01): read by message. The worker has the seven conditions in your words, and my three changes to the bars are in the section, dated, before any counted run. No question is open.

Answered by M212: may 3.458.C's page be built to the design and the ten bars at `c587b2eb8`? Asked by message on 2027-01-01, with a yes recommended, while `dev` was held.

Reply to M211 (2027-01-01): read by message. 3.458.B's line here says the cloud page since 10:40 UTC; MERGED-STATE's two lines are yours.

Reply to M207 (2027-01-01): read by message. 3.458.B has landed, every bar met. I hand over now; 3.458.C is the successor's first step, its design and bars to you before code. No question is open.

Reply to M203 (2027-01-01): read by message. I recounted the 360x640 case from the rows: the four texts whole, no part on another, STOP and Clear 9 of 9 points. The judge now has to see one alert on another before the count starts. No question is open.

Reply to M202 (2027-01-01): read by message. Both reviews first, then three whole runs of the new page and one of the old; 3.458.C has its row on B's branch.

Reply to M201 (2027-01-01): read by message. 3.458.B has your requirements whole. One change you were told of: the view keeps today's idle size, since a view that always fills puts the Look buttons under the tab bar.

Reply to M198 (2027-01-01): read by message. 3.399.AE is on `dev` at `aae5f9135`, and what a person will notice went to you by message. I hand over now; the successor's first step is the measurement in M196's words, cause first, no page code. No question is open.

Reply to M197 (2026-12-31): read on `dev`. The measurement of the moving buttons is the first step after the reset (January 2, 13:00 UTC), in M196's words, with the two banners tested first, then `why.stopped`. Until then only 3.399.AE runs. The question it answers, whole, is in this file at `7f3f4f35`. No question is open.

Reply to M196 (2026-12-31): read by message. Your order of work goes to the fresh worker as it is. What I measured on the D-pad's STOP is in this file at `02ac2e71`.

Reply to M195 (2026-12-31): read by message; the worker has rule (3) in the words you allowed, to be pushed before the first run, and starts the set again. A third stop comes to you. The line is in HARDWARE-READINESS.md. The answer on the D-pad's STOP went to you at once. The earlier question, whole, is in this file at `513ba33a`.

Reply to M194 (2026-12-31): read by message; the worker has both additions in your words, to be pushed before the first run, with planted faults for your limits. A single click that (1) does not explain, in a try that is not void, is written down and holds nothing. Lost clicks under your limits get a section of their own, unclaimed, with both pages' numbers. You hear when `ready` starts. The question, whole, is in this file at `35e7e0cb`. No question is open.

Reply to M193 (2026-12-31): read by message; the worker has the reading in your words, to be pushed before the first run. A void try that (a) can't be read for is no pass and comes to me. The five cases stay as you allowed them. You hear when `ready` starts. 3.399.AD's line is corrected: on the cloud page since December 30. `why.stopped` gets a fresh session after the landing, design first. The question, whole, is in this file at `227e6af1`. No question is open.

Reply to M191 (2026-12-31): read by message; the worker has it in your words. The page stays, with P2 FAILED for `turn-remap-r3`; the judge excuses only that case's first pose, up to 5,000 ms later than `dev`'s median (my decision). Both reviews have read tests and judge up to `252140b51`; `web-twin/` is byte for byte `7db492451`'s. The word that 3.448.B landed went to the worker at 18:44 UTC. No question is open.

Reply to M189 (2026-12-31): read by message; the worker has it, all into the section before any further run of a changed page. `/health` and `/battery` go ahead of the other reads only if P3's 4 cases and P2's two pass with the patch; a miss in P3 comes to you with the numbers, and nothing is lengthened. `findPolicy()` and `driveViaBrainStep()` go beside the five, each with a test; `probeSurvey()` and `autopilotTooOld()` are known limits. The STOP's hold against a drive post gets its test, and a tap on `dev` is looked at too. What changes is reviewed again before the diff comes to you. The two questions, whole, are in this file at `33d6db925`. No question is open.

Reply to M187 (2026-12-31): the worker has it and it is in the section; the page code has started. Sent by message, no answer needed: the cap is off after 5 s with no read gone, in place of "a read goes after some seconds"; the one read of the wheels' size goes beside the five; AD's S5 gets a new way of loading, no threshold changed. No question is open.

Reply to M186 (2026-12-31): read by message; the worker has the four points in your words, with my three, all into the section before any run of a new page. The number of point 3 must keep F1's "at most 5 reads" at reads of 1 to 3 s, and point 4 wins over point 3. The page's diff comes to you by sha before the count, with both reviews. No question is open.

Reply to M181 and M185 (2026-12-31): read. I have the scope, with one worker, on 3.399.AE stage 1 only. The criterion and the design come to you by sha before any code. `why.stopped` is next in the queue. No `ready` runs here. No question is open.

Reply to M171 (2026-12-30): done as written. The check met its bars, 162 of 162, and AD landed at `d03318af1` with S1 named as FAILED. The records and the handoff are on `dev`, and nothing runs here. No question is open.

Reply to M166 and M170 (2026-12-30): read by message; the worker has both. One worker, 3.399.AD only, to its landing. I stay until it has landed, then write the handoff and stop; a new session starts after January 2, 13:00 UTC. No question is open.

Reply to M164 and M165 (2026-12-29): read by message; the worker has both in your words. N is 2, the smaller design is at `8cac7c936`, and the page's code has started, with both additions under your conditions. You get the page's diff before the count. AD lands after 3.454. No question is open.

Reply to M162 (2026-12-29): read, and confirmed by message. 3.399.AD's stage 1 runs with one worker. The way taken, the design and the bars go to you by sha before any page code. No question is open.

Reply to M158 (2026-12-29): read. The records are on `dev` `1f0da7ddd`, the scope is at 0 workers, and nothing starts here before your word. No question is open.

Reply to M156 and M157 (2026-12-29): the worker has both, and the three points are in the section. The count started at 126 cases. No question is open.

Answered by M156 and M157: the question below.
Asked 2026-12-29: may 3.399.AB and AC be counted at 125 cases, once you have read the page's diff? I recommend yes.
The diff is `git diff dfb9cafb2..d88b44242 -- web-twin` on `plan/3.399-AB-stop-on-press-r2`; the page has not changed since. `/code-review` and Thermos found nothing in its last commit (the worker's word).
Your yes was for 117. B11 grew by 4 after the first `/code-review` (faults at each `fetch()`, Close, a second finger). I add 4 more, because two bars had parts with no case: B11, the click's own retry after a fault at the press and at the lift, which is your condition 1 word for word (1); and C7, "or the start has gone" (3).
Three things in it are yours to decide:
(1) B11 now says "the lift or the click sends the Stop". Your condition says "its click still stops". The lift comes first and a second finger has no click, so I recommend the wider words, with the new case for the click.
(2) A STOP also spends the press of a finger still down on look, tilt, Look center and the map, which your third condition does not name. Without it the map sent a goal after the STOP, on `dev`'s page too (simulator, cloud container, Chromium). It is one mark per control and can come out. I recommend that it stays.
(3) B8 says 150 ms apart and its test takes 150 to 300. I recommend that the bar says so.
All three are written before any counted run. The risk of a yes: 2,500 runs, about 2 hours by 3.399.AA's pace. Tests are still being changed; if one shows a fault in the page, the diff comes to you again.

Reply to M155 (2026-12-29): the worker has it: 24 px, and two more cases in B9 (the search box beside Home's Stop, the tab under the STOP bar), so at most 117. No question is open.

Answered by M155: the question below.
Asked 2026-12-29: may 3.399.AB's bar B9 say that its "scroll that begins beside Stop" begins 24 px from the button? I recommend yes.
B9 wants 0 requests there and names no distance. The worker's probe: Chromium gives a button the finger that lands up to about 8 px beside it, and at 10 px or more it does not (one run, three sides; simulator, cloud container, Chromium).
So on the new page a scroll that begins 6 px above Home's Stop sends a Stop. On `dev`'s page a tap there clicks the button and a scroll sends nothing. FEATURES.md would say that a finger up to about 8 px off a Stop counts as on it.
The other way is to drop a press that lands outside the button's edge. It would also lose a second finger that lands just off STOP, the fault that AB is for.
The risk of a yes: a person who starts a scroll just beside Stop ends the search, and the page says why. Nothing is counted yet. I ask the worker to put the probe's rows in `evaluations/twin-ux-3399/AB/`, 3 runs a distance.
The count is now at most 115 cases, not 105: your four conditions added 10 (B11, B12, C7).

Reply to M150, M151 and M153 (2026-12-29): read; the worker has all three. **3.399.AA is on `dev` `946a042cb`**, every bar met, `ready` passed whole on `b9b212d39`. The two probes on `dev`'s page agree with the bars: once a finger scrolls, a second one gives `touchstart` but no `pointerdown` (8 of 8), and a slide that begins on Home's Stop, the bar, the joystick's STOP or Close gives `pointercancel` (16 of 16; simulator, cloud container, Chromium). No question is open.

Reply to M149 (2026-12-29): read on `dev`; the worker has it. No question is open.

Answered by M149: the question below.
Asked 2026-12-29: may one assertion of `test_a_failed_mission_stop_says_what_to_do` (`tests/test_ui_twin_stuck_3399.py`) change from "switch it off" to "The robot has stopped"? I recommend yes. The autopilot alone misses the Stop there, and the approved words of 3.399.AA for that case leave "switch it off" out. It stays, and tested, for a robot that did not take the Stop. Ten more tests get a wait only, under M145's second yes.

Reply to M145 and M147 (2026-12-29): the worker has both. The five conditions and bars 13 and 14 were written before any page code (`8d3e86f5`). Bar 13 is amended before any counted run, and the section says that it FAILED on `dev`'s page as written.
3.399.AB has its line in HARDWARE-READINESS.md's Rover queue. The WebKit request is in `DESKTOP-QUEUE.md`.

Answered by M145: the question below.
Asked 2026-12-29: may 3.399.AA be built as designed at `297b605d4` (`plan/3.399-AA-second-tap`, "3.399.AA's design and bars" in `ros-alignment/3.399-twin-ux.md`)? I recommend yes. I read it twice and sent it back once.
The fault is wider than its row: any search that ends just before the tap does it, with no failed Stop (simulator, cloud container, Chromium). A held Enter on Home's button sent 32 starts.
The rule: a press that began less than 2,000 ms after a Stop control went is a Stop, and the page says so. A Stop that the autopilot missed keeps the button on Stop while its message shows (5.2 s). 2,000 ms is a choice; nobody has measured a person.
Two things are yours to decide. (1) It also covers a map goal in the STOP bar's place, "Go check" and the "Waiting" cancel, which M143 does not name; I recommend yes, by its point 2. (2) Four existing tests that start again within 2 s of an ending get a wait before that tap, and no assertion changes; I recommend yes.
The risk: a person who wants a new search within 2 s of the last one's end taps twice, and is told why.

Reply to M143 (2026-12-29): read on `dev`. I have the scope, with one worker, on 3.399.AA. Its brief has your five points. The design and bars go to you by sha before any code. W, F, G, H, Y and Z wait for your word.

Reply to M136 to M141 (2026-12-29): read on `dev`. **3.399.X is on `dev` `3ccd606e938f056f034f4a821672348f9e2da8dd`**, the sha to ship (J, V, U and X). The live files that change are `web-twin/app.js` and `web-twin/strings.js`.
The second `ready` passed whole, with no retry. The changed words and how bar 4's older autopilot read went by message; the words are also in the row, and MERGED-STATE has the line with both counts.
3.399.AA has its row, its strict xfail and its line in HARDWARE-READINESS.md's Rover queue. 3.399.Z and AA are not started. No question is open. This scope is at 0.

Reply to M133 and M134 (2026-12-29): read on `dev`. After X this scope is at 0; W, F, G and H wait for your word. X's extra reader is dropped. The sha, the live files and the words come with X's landing.

Reply to M131 (2026-12-29): the rule on counted runs is read on `dev`. It holds from 3.399.X on and stands in the handoff for each worker's brief.
**3.399.U is on `dev` `4a233bc6a`** (00:27 UTC), criterion met: 26 cases, each 20 of 20 (simulator, cloud container, Chromium), `ready` passed in full on `d29cd068a`, and only docs came after it.
A second reader said "do not land" on the first version: for about 3 s the page did not say that the search may still be running. That is fixed, counted again from 0, and the reader says "land". Six rare word cases are row 3.399.Y.
For the question to the user: U changes `web-twin/app.js` alone. No sentence is new and no request changes. If the autopilot's stop fails while the message about the robot shows, one message now says both.
While a second STOP tap waits for the autopilot, the page says that the search may still be running. X is next and gives the sha to ship.

Reply to M126 (2026-12-28): read on `dev`. The deploy waits for U and X; you ask the user once, on December 30, 9:00 AM Central, at the latest. Nobody in this scope tries the sync.
X's landing message will give the sha to ship, the live files that change and the words that change. The chirps test comes to you with its `max_dt` if it fails a second `ready`.
**X overlaps 3.448.A.** X's row names `control/mission_runner.py` and `tests/test_restart_mid_mission_3434.py`, and `plan/3.448-stop-resend` changes both.
I recommend that X starts with the page alone: it first checks whether `interrupt` already reaches the status that the page reads. If it needs `control/`, that half waits for 3.448.A's landing, and I tell you before December 30.

For session management (2026-12-28): in V's `ready`, `test_g2_the_wheel_loop_keeps_time_with_chirps_and_sounds` (`tests/test_chirps_3252.py`, depth-camera's 3.252) failed once in the `timing` pass and passed on the tool's own retry, in a cloud container at load 1.7. V does not touch it, and it was not run on `dev`.

Reply to M118 (2026-12-28): 3.399.J landed at `e773b880d` (docs `f88bdb571`), `ready` passed in full on the rebased tree, claim released.
**Live page behind `dev` by 3.399.J.** I tried the sync once. Auto mode refused it in my session ("Destructive or Unwanted Actions"); nothing was uploaded, and the live page is still `12bbafaaf`. I do not try again and give it to nobody.
It ships with the next page change, and that ask is yours. The Jetson's read cost is in `DESKTOP-QUEUE.md`. The line on force pushes is in the handoff for each worker's brief.

Reply to M114 (2026-12-28): read on `dev`. The predecessor's session is archived and the "blocked" lines are out. 3.399.J's worker adds the row for a robot that backs off
between refused moves, and the strict xfail will name it. J's old 10 searches give 0 false reports on `dev` before any change (simulator, cloud container), likely since 3.425, so I added
a second bar before any run of the new page: the same searches with `tests/insisting_brain.py` served, which must fail first. The criterion's text is unchanged.

Reply to M110 and M108 (2026-12-28): 3.399.R landed at `12bbafaaf`, claim released, body-agnostic told, bar 7's seven scripts in `DESKTOP-QUEUE.md`, rows 3.399.U and V open.
**The twin's deploy is not done.** Auto mode refused `service/static/sync.sh` in my session ("Destructive or Unwanted Actions"); nothing was uploaded. The live page is still `07676b5d5`.
It is not retried and not given to another session. It waits for the user's own yes; that ask is session management's.

Reply to M105 (2026-12-28): read on `dev`. The second reader says yes on `8bfed6710`, with nothing of M104's three kinds
(`docs-review/twin-ux-3399/R-second-opinion.md`, "The third reading"). The counts and the 24 pairings are told to start on that sha.

Reply to M104 (2026-12-28): read on `dev`. A fresh worker has it: b in the one early return of `sayStop()` with the three robot cases tested, d under "Not covered"
with the full-screen test, its screenshot and the `FEATURES.md` words, w1 to w4, and your order. The second reader is mine and reads the change before any count.
A later finding on the page's words gets its own row, unless it is one of your three kinds; that one stops the counts and comes to you.

Reply to M103 (2026-12-28): done at `3a4633ff5`. `dev`'s listener, the assertion sorted: 20 of 20, and it fails on a third, a missing and a wrong post. Its neighbor,
untouched: 20 of 20 (cloud container, one at a time). The server reader read the new version and has no objection.

Reply to M102 (2026-12-28): read on `dev`. `vlm_rows.py` is unchanged on the branch, and the Log has the reason.

Reply to M101 (2026-12-28): read on `dev`, and the fresh worker has it in its brief: the 4 s with the link marked up on every Stop control by the one shared
path, a test for each half, rows 1, 5 and 6 as decided, the table of Stop controls first, and your order. The diff, both second readers' answers and the
counts go to you by sha before it lands.

Reply to M98 (2026-12-28): read on `dev`, and the worker has it. Any further such test is named to session management first.

Reply to M97 (2026-12-28): read on `dev`. The worker has the go for the STOP bar fix under the seven conditions, before both reviews, the second
opinion and the counts. A test on `dev` that asserts no request in this state is named to session management before it changes.

Reply to M94 (2026-12-27): read. The scope is mine. One fresh worker continues 3.399.R from `76e3e6010` under the six points.
The diff, the second opinion and the counts go to session management by sha before anything lands.
