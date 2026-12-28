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

# The second reading, of the fixes (December 28, 2026)

Two fresh readers on Sonnet read `dcb754c33..d51a41b56` in a cloud container, one the servers,
one the page. The stage 3 test was read at `3a4633ff5` (M103). Neither had a view of mine. **Both
say yes: ready for the counted runs.** No server code changed since `dcb754c33`.

Rows 1, 2, 3, 4, 6, 8 and 9: each fix taken out by hand or run on the old page, and its test failed on
its assertion. Row 9's survey and own-Stop cases are guards. Row 5 is M102's. Row 7 was read. Row 10:
`--expect 999` gave NOT WHOLE. `tests/test_stop_mark_3399.py`: 52 passed.

| # | Left | Shown | Decision |
|---|---|---|---|
| b | The autopilot's stop fails within 3 s and the robot refuses the tap, or is silent or lost: only the autopilot's words show (`web-twin/app.js` 298). They say to tap STOP again or to switch the robot off. That the robot did not take the tap is never said | read | Asked of session management. I recommend the fix: M101 has no exception |
| d | Record's Stop or Close, of a walk that the autopilot does not drive, sends the robot nothing while another page's search drives. The STOP bar stays up. `dev` does the same | Close run, Stop read | Asked. I recommend to accept it, under "Not covered" and in `FEATURES.md` |
| a | An old Stop's late words can come over something started since | read | Accepted: they are true of their tap |
| c | A late autopilot failure beside the robot's older "may still be running" | read | Accepted: the two agree |
| w1 | Safety `ENGINEERING.md` 1007 promises the latch after any Record's Stop | read | Words, with d |
| w2 | `FEATURES.md` 41 and 538 do not agree on Record's Stop | read | Words |
| w3 | A start with no mark is not only "an older page or a script": a page sends none before it has a mark, or to a brain without `stop_mark` (safety `ENGINEERING.md` 1020, `ARCHITECTURE.md` 410) | read | Words |
| w4 | "Not covered" names a Stop that the robot never got only with the start's answer lost. With the answer not lost, and the Stop from another phone, a delayed start is accepted too | read | Words |

The toast is due at 3.0 s and its tests allow 4.0 s. Five runs side by side could miss that by load. It is
still a miss, and goes to session management with its values.

Not checked by either: the counted runs, `pairs.py`, `stops.py`, ROS, a real phone, WebKit.

# The third reading, of M104's change (December 28, 2026)

One fresh reader on Sonnet read `3a4633ff5..8bfed6710` in a cloud container, without a view of mine. **It says yes: ready
for the counted runs.** No false "stopped", no Stop unsent, no Start accepted that should be refused. The diff changes no request.

`tests/test_ui_stop_mark_3399.py` on `8bfed6710`: 165 passed, 0 failed, 520 s, 3 workers (simulator, Chromium). Taken out by hand, 25 cases each:

| Taken out | Failed |
|---|---|
| The two messages joined | 18, on the words or the number of messages |
| `askedAgain()` | 3: the first tap's failure said again after a second tap |
| The autopilot's own words coming back | 2 |
| `askedAgain()` counting any later tap | 1: a STOP on Drive silences the failure |

`tap.both` or something of its size is needed: a STOP on Drive asks only the robot, and must not count as a tap that asked the autopilot.

Left, for a row of its own (M104, M105):

| # | Left | Shown |
|---|---|---|
| x1 | The autopilot fails between 3 and 4 s over a robot that refused or is silent: two messages, the first now stale ("hasn't answered"), and "tap STOP again" beside "switch it off" (`web-twin/app.js` 299) | run |
| x2 | The autopilot fails, and a second tap on Home's Stop at 2.9 s hangs: the search is not mentioned for about 3 s (`web-twin/app.js` 306) | run |
| x3 | `FEATURES.md` 796 "one message says both" leaves out the later-tap exception; the twin's `ENGINEERING.md` has it | read |
| x4 | No test: an autopilot that fails between 3 and 4 s; a STOP bar tap where the mission's and the walk's stops both fail; the bar over a phone's own walk with only one server connected | read |

Not checked by it: the tests on the old sha, w1 to w4 one by one, the rest of the suite, `stops.py`, a real phone.
