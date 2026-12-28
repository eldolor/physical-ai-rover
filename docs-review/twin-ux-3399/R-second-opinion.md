# 3.399.R: the second opinion on the diff (December 28, 2026)

Two fresh reviewers on Sonnet read `079428645..dcb754c33` in a cloud container, one
the servers, one the page and the edited tests. Each had the bars and the diff, and no
view of mine. Both said "fix first". The head since, `8b2451f05`, adds only the Log.
The decisions are the twin-ux orchestrator's. I read findings 1, 5, 6 and 8 in the code.

No order of events was found in which the new server code loses a person's Stop, outside
"Not covered". 734 targeted server tests passed. Every edited test was compared with its
version on `dev`: no change that A9, M94, M97 or M98 does not name.

## To fix before the counts

| # | Finding | Decision |
|---|---|---|
| 1 | `web-twin/app.js` `stopWalkTapped()`: Record's **Stop** sends the robot nothing once the walk's search has ended elsewhere. Proven: no `/stop`, the mark unchanged, a start with the earlier mark got 200. A3 exempts only Close | Stop posts the tap's `/stop` whenever the autopilot drives this walk. Only Close keeps the `walkSearchOver` exemption. The flag is set only by a status from this walk's own autopilot (`guidanceBrain`) |
| 2 | Stop or Close while the camera's video still loads sends the robot nothing: `guidanceViaBrain` is set after that wait. By reading | A walk tapped with Drive via brain on is "starting" from its tap (`tapVia`), so both count. Test both |
| 3 | `test_ui_stop_mark_3399.py`, A6's late answer: it passes with the fault present. The held `/health` is aborted by its own 3 s limit before it is let go. Proven by taking the `ask.n > stopMark.since` guard out | Hold a read that has no limit, or let it go within 3 s. Show that it fails without the guard |
| 4 | Four server claims have no test. Each fault was put in and `test_stop_mark_3399.py` still passed 46 | One test each, seen to fail with its fault: the compare and the lift in one hold of the lock (a `/stop` waits); a voided start's mission is closed; a refused start leaves a `watchdog_trip` that is set; an undo puts a person's Stop back over a later lapse |
| 5 | `evaluations/jetson-fmea-3135/vlm_rows.py` (463, 525, 527) starts after its own Stop with no mark, so it now gets 409. The twelfth script of bar 7 | As in `fmea.py`: the mark from its Stop's reply, sent with the start. Check for a claim first. Add it to the row's files and the Log |
| 6 | The STOP bar with the link marked down, the robot not reached, the autopilot answering: the only words are "Stopped — and so is the robot." That tap was not counted, so a delayed start would be taken | The person reads the robot's part too: `drive.stopLost`, or `stop.noAnswer` after 3 s. "Not covered" promises it, and M97's condition 4 wants the words true. The assertion in `test_the_autopilots_stop_waits_for_no_robot_and_the_bar_comes_back[search]` is this branch's own, so it may change |
| 7 | `docs/safety/ARCHITECTURE.md` 407: "however late" has no exception. The mission spec sends "the shutdown's void got no answer" to a "Not covered" list that does not hold it | Name the start with no mark. Add the brain killed while a void is out to the list, in plain words |
| 8 | With the link still marked **up** and both requests hanging, the STOP bar says nothing after 6 s. Proven. `FEATURES.md` 782 says "within 4 s" | Asked of session management. Until it answers, build 1 to 7 |
| 9 | No test that Drive via brain's mark and IDs are fixed at the tap (bar 6), none of A4 for a survey | Add both |
| 10 | `count.py` would call a run whole if a test had gone missing | It takes the expected number of tests and says NOT WHOLE on any other |

## Bar 10, decided

Every new test that fails on the old code runs there 3 of 3, with its assertion written
down, not only the tests of the fault. The Log's table lists them; the new tests of this
page join it. A test that passes on the old code is listed as a guard.

## Not checked by either

`pairs.py`, the counted runs, ROS, a real phone, WebKit, a real server's header limit.
