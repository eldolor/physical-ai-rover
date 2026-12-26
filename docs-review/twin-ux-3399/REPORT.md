# Twin UX review: standard mode and Engineer mode

## 1. What was reviewed

- Commit: `origin/dev` `aade0c22c` (2026-12-21), exported to a scratch folder. No repo file was changed.
- Run: two local simulator stacks (robot server and autopilot) on 127.0.0.1, one open and one with a dummy access code. House `starter_house`, simulator in real time, searches on the free rule-based policy. No paid call was made and no real robot was contacted.
- Primary view: Playwright's "iPhone 14 Pro Max" profile (430x740, touch, scale 3). WebKit is not installed here, so the profile ran in Chromium 156. Nothing was downloaded. Secondary view: 390x664.
- Every tab was opened in both modes, both sizes, light and dark. All screenshot names below are in `shots/`.
- Stubbed replies: battery levels, and the vision service's answers in the full-screen camera views.

Not checked:

- The real iPhone browser's own bars, zoom and Safari rendering differences.
- The real camera, camera and motion permission prompts, sound.
- A real robot, its Wi-Fi, its battery, or its real shutdown.
- A finished survey, map goals, room names and no-go zones. The plain simulator has no navigation stack, so a survey cannot start there.
- A real recorded walk, "Let the autopilot drive" on a walk, the tilt alert, and the Lab console.

### Does each screen look good and fit on the iPhone 14 Pro Max?

No screen scrolls sideways at either size. No visible button or field on the idle tabs is under 44 px. The accessibility checker (axe) found no violations on the idle tabs in either mode or theme. The problems are length, order and wording.

| Screen | Page length in screens | Verdict | Screenshot |
|---|---|---|---|
| Standard Home, idle | 1.0 | Fits and looks good. The header is too tall. | `14pm-std-home-light` |
| Standard Home, finished | 1.6 | Clear answer at the top. The next Start button is off screen. | `mission-std-found` |
| Standard Drive | 1.9 | Does not fit. Controls fill the screen, and the camera and map are below it. | `14pm-std-drive-light` |
| Standard Record | 1.2 | Nearly fits. Start is cut by the tab bar. | `14pm-std-record-light` |
| Standard Settings | 2.7 | Too long: 8 panels. | `14pm-std-settings-light-full` |
| Engineer Home, idle | 1.6 | Usable but crowded. | `14pm-eng-home-light` |
| Engineer Home, finished | 2.3 | Poor. The reason and the log are off screen. | `mission-eng-end-full` |
| Engineer Drive | 2.0 | Same problem as standard. | `14pm-eng-drive-light-full` |
| Engineer Record | 1.4 | Start is off screen under long help text. | `14pm-eng-record-light-full` |
| Engineer Settings | 2.9 | Too long. Copy debug info is almost 3 screens down. | `14pm-eng-settings-light-full` |
| Full-screen camera, light theme | 1.0 | Fits, but the instruction is hard to read. | `fs-robot-light-theme` |
| Full-screen camera, dark theme | 1.0 | Fits and looks good. | `fs-robot-dark-theme` |
| First-run card | 1.0 | Fits and looks good. The error wording is wrong. | `firstrun-1-14pm` |

At 390x664 the same verdicts hold. Settings reaches 3.1 screens in standard mode and 3.3 in Engineer mode.

### Tasks, standard mode

| Task | Taps | Scrolls | Result |
|---|---|---|---|
| First connect, robot and autopilot | 2, plus up to 4 fields | 0 | Works. Already being reduced. |
| Find an object, from Home | 1 | 0 | Works. Found in 0:43. |
| Start the next search after one ends | 1 | 1 | Start sits at y 915; the tab bar starts at y 678. |
| Survey | 3 | 0 | Refused in this simulator, in engineers' words. |
| Drive and see the robot move | 2 | 1 each way | Cannot be done on one screen. |
| Stop, from any tab | 1 | 0 | Works. Keep it. |
| Read what happened | 0 | 0 | Good first line. |
| Schedule a search | 3, plus 1 field | 1 | Works, but is under Settings. |
| Shut down | 3 | 1 | Works, with a confirm step. |

## 2. Standard mode

### Home

1. Say when the robot is stuck.
   - Observed: the search card read "Searching for the sofa, 1 room looked at so far" for 3 minutes 40 seconds. The robot had driven 0.0 m, and safety had refused about 170 of its moves by 3:13 (the server's count was 187, about 17 of them from before this search) (`stuck-std-home`, `stuck-std-stopped`). I had left the robot facing a wall, so this is an awkward start, but the page gave no hint.
   - Change: when the robot has not moved for about 20 seconds during a search, the card says "The robot can't move. Something is in the way. Tap Stop, then drive it clear."
   - Effort: medium. Trade-off: waiting, charging and going home need to be excluded so it does not cry wolf.

2. Do not say "Ready" when a search cannot start.
   - Observed: with a wrong code, the card says "Ready, name something and tap Start" while Start is disabled. The line below reads "Missing or invalid x-app-secret header" (`wrongcode-home`). After Shut down, the card still says "Ready" and Start is enabled, under a banner that says to switch the Rover off (`shutdown-home`).
   - Change: one source of truth for the card. If Start is off, the card says why and offers one button that fixes it, such as "Open Settings".
   - Effort: small to medium.

3. Keep the search card when contact is lost.
   - Observed: when the connection dropped mid-search, the card vanished. What remained was a faded Stop, "Autopilot unreachable at 127.0.0.1:18761" and "Start comes back on its own" (`lost-mid-home`). Tapping STOP said "Stop didn't reach the robot: Failed to fetch" (`lost-mid-stop`). It recovered by itself.
   - Change: keep the last known state: "Lost contact 12 s ago. It was searching for the unicorn and may still be moving." After a failed STOP, say what to do: "Go to the robot and switch it off if it is still moving."
   - Effort: small. STOP itself does not change.

4. Put the next search above the last report.
   - Observed: after a search, the report, dock note, picture and two buttons push Start to y 915 on the Pro Max and y 898 at 390 px. The "Found it" toast covers the picture of the thing found (`mission-std-end`). An ended result also stays after a reload with no time on it, so "Stopped by a fault" looks current (`std-failed`).
   - Change: order Home as result line, picture, search box, then a closed "How the search went". Drop the toast when Home is already showing the result. Add "10 min ago".
   - Effort: small. Trade-off: the report takes one more tap.

5. Correct or drop two misleading facts in the report.
   - Observed: two stopped searches that drove 0.0 m both said "Floor seen 100%" (`stopped-home`, `stuck-std-stopped`). FEATURES.md says the page avoids a percentage because the autopilot cannot count floor its map has not reached.
   - Change: remove the percentage. Also move "Steps" and "It never needed the cloud" into Details.
   - Effort: small.

6. Replace the refusal text for Survey.
   - Observed: "The explore policy needs nav2: this robot server's world cannot take goals (run it with WORLD_MODE=ros and the ROS container up)" (`survey-start`).
   - Change: "This robot can't survey yet. Its navigation isn't running." Better, disable Survey with that line when the robot cannot do it. Pass server text through only in Engineer mode.
   - Effort: small. The same fix covers "x-app-secret" and "Failed to fetch".

7. Shorten the standing text.
   - Observed: a three-line paragraph shows above the box at every visit, even during a search. "Find an object" and "Survey the house" are hidden in a dropdown.
   - Change: show the paragraph once, at the first start. Make Find and Survey two buttons, as the Schedules form already does.
   - Effort: small.

### All tabs: the header

8. Cut the header to one line.
   - Observed: it is 125 px tall on Home and Drive. "Edge test off: the robot stops at small dips" shows on every tab and pushes the Theme button to its own row. "living room searched" appears before any search has run (`firstrun-5-after`). The robot's status word also changes by tab: Connected on Home, Ready on Record, nothing on Settings.
   - Change: keep the name and one robot status on every tab. Move Theme to Settings. Drop the rooms line. In standard mode, show the edge-test line only while a test is on or paused, and keep the existing toast when one ends.
   - Effort: small. Trade-off: the "off" line was added on purpose in 3.390, after a restart silently dropped a test. Only an engineer needs that, so keep it in Engineer mode. This needs an amendment to 3.390's third criterion.

### Drive

9. Make "Safety: OK" tell the truth, and show refusals in words.
   - Observed: "Safety: OK" shows in green while disconnected (`dead-std-drive`) and right after 12 refused moves (`drive-blocked`). The log says "#13 hallway → FORWARD [SAFETY VETO]", and the STOP bar covers part of it.
   - Change: remove the line and the log in standard mode. Show one message beside the control: "Can't go forward. Something is too close." Clear it when the robot moves again.
   - Effort: small to medium. Trade-off: the log is useful, so keep it in Engineer mode.

10. Keep one STOP in one place on Drive.
    - Observed: while moving, a second STOP bar appears over the lower part of the page (`drive-after-forward`). Home also shows two during a search.
    - Change: on Drive, always show the full-width STOP bar and remove the one in the control pad. It should send the same stop calls and never be harder to reach than today.
    - Effort: small. Trade-off: people used to the middle STOP must relearn it. The bar on every tab is a recorded safety decision (3.132), so the bar is the one to keep.

11. Label or remove the readouts under the view.
    - Observed: a row of colored blocks has no label. The map caption reads "51/130 cells seen (39%) · 30cm cells ·" with a stray dot at the end. "What the robot read" says "Read by: nothing (no analysis ran on this picture)" and "Then it did: FORWARD" (`mission-std-drive-scrolled`).
    - Change: put distance on the camera picture. Remove the map caption and "What the robot read" from standard mode, or show only "It sees: red backpack".
    - Effort: small.

### Record

12. Fix the unreadable instruction in light theme.
    - Observed: in the full-screen view, "Turn left" is near-black on dark glass (`fs-robot-light-theme`). I calculate contrast from about 1.1:1 over a dark scene to 4.5:1 over a white one. Large text needs 3:1. Dark theme is fine (`fs-robot-dark-theme`).
    - Change: always use the light text color in the full-screen view.
    - Effort: small. This is a one-line kind of bug.

13. Lead with the thing the tab is for, and get Start on screen.
    - Observed: the tab is called Record, its title is "Guide me to…", and its default is Robot view. Start sits at y 665, under the tab bar. The decorative picture takes about 160 px. "How guidance works" explains the arrow and edge glow, but appears before Robot view too, which uses three columns (`record-start-novision`).
    - Change: standard mode shows Guide me only, named "Guide me", with the text box and Start at the top. Move Robot view, Record this walk and Let the autopilot drive to Engineer mode. Drop the picture and the "How it works" button.
    - Effort: medium. Trade-off: 3.132 made Robot view the default so that recording takes no extra tap. That serves the engineer, so keep it as Engineer mode's default.

14. Say what it costs, and why it failed.
    - Observed: the price warning is hidden in "Requirements & cost". The session allows 120 paid calls, about a minute, shown only as an unlabeled bar. With the vision service down, the screen says "No answer from the robot" and "Failed to fetch", but the robot is not involved (`record-robotview`).
    - Change: put one line under Start: "Each second uses a paid check. Stops after about a minute." On failure: "Can't reach the vision service. Check Settings."
    - Effort: small.

### Settings

15. Order Settings by use, and move robot actions out.
    - Observed: 8 panels, 2.7 screens. Schedules is a job for the robot. Shut down is a daily action whose button starts at y 670, right at the tab bar. "Check health" gives "robot: ok (unknown) · brain: ok (unknown)" (`health-std`).
    - Change: move Schedules to Home, below the search box. Keep Settings to: Connection, Shut down, Share setup, Theme, Engineer mode. Move System health, Vision service and Debug into Engineer mode or the new Advanced section. Run the health check on connect and speak up only when something is wrong.
    - Effort: medium. Trade-off: Copy debug info must stay reachable when things break, so offer it as a link on error messages.

16. Fix the Schedules switch.
    - Observed: with no schedules, a disabled button reads "Schedules are off, tap to turn them on". Saving the first schedule turned schedules on without saying so.
    - Change: hide the switch until a schedule exists. After Save, say "Saved. Next search: today at 9:00."
    - Effort: small.

## 3. Engineer mode

### Home

1. Put the outcome and the reason at the top.
   - Observed: after a failed drill, the first screen shows "Board health: No metrics logger", then time and distance tiles. The reason, "brain loop hung: tick exceeded 3.0s", appears in a short toast, then in the "Why" row (`eng-failed`, `eng-failed-full`). After a finished search, "Why" is at y 1275 and the log at y 1411. The plain result card is hidden in this mode.
   - Change: show one line first: outcome, reason, step, policy, mission id. Give it a link that jumps to the log.
   - Effort: small.

2. Show the policy that ran, not only the one selected.
   - Observed: the picker read "Explore policy" while the search ran on `frontier`. The page had fallen back because the simulator takes no navigation goals (`stuck-eng-home`). A toast said so once at the start. No row names the running policy.
   - Change: add the policy and any fallback to the line in item 1. While a mission runs, make the picker show the running policy.
   - Effort: small.

3. Make a stuck robot obvious.
   - Observed: about 170 refusals showed as one row, "Last refusal: SAFETY VETO · brain · 0.6s ago". There was no count, no distance driven and no mention of the cause. The server already returns both a count since it started and the cause, "a corner would come within 1.1cm < 1.3cm".
   - Change: extend that row: "170 this mission, last: right turn, corner at 1.1 cm". Also hide a refusal from an earlier mission. After the drill, the row showed one from 95 seconds before.
   - Effort: small.

4. Separate run settings from readouts, and hide empty rows.
   - Observed: 5 pickers and switches, then 14 readouts, all in one panel. When idle, most rows show a dash. The Policy picker is at y 733, below the fold, and its label is cut off as "Explore policy · free, nav2 front".
   - Change: a closed "Run options" row that reads "explore · normal mission" and opens the pickers. Show rows only when they have a value. Put the drills and "What the drills prove" together at the bottom.
   - Effort: medium. Trade-off: one more tap to change a policy, but no scroll.

5. Move the model and wording pickers beside the policy.
   - Observed: choosing the vision policy shows "Pick the model & wording", which leaves Home and opens Record (`eng-pickers`). The way back is up to the user.
   - Change: show the two pickers under Run options on Home. Use the same saved values on Record.
   - Effort: medium.

6. Use plain button names.
   - Observed: a button is labeled "GET /mission/last-seen". Below it are "target_object", "no room_hint" and "names_read: 0".
   - Change: keep the button's plain name in both modes. Show raw fields only in the answer.
   - Effort: small.

### Drive

7. Move the simulator and source controls into one closed "Details" section.
   - Observed: Random house, frame source, depth, odometry and map ids are spread through 2 screens. The opening text explains the design ("a SLAM map of your hallway at R5") rather than the readings.
   - Change: remove that text. Keep the camera, map and controls on top. Group the raw values below, with the action log.
   - Effort: small.

### Record

8. Cut the help text.
   - Observed: Start is at y 830. Model, Record this walk and Drive via brain each carry 3 to 5 lines, with file names such as PLAN-teleop-robot.md (`14pm-eng-record-light-full`).
   - Change: one short line each. Move the rest to the docs. Put the target box and Start at the top.
   - Effort: small.

### Settings

9. Make Copy debug info enough to diagnose with.
   - Observed: it copies the page address, the browser, the time and the browser's last 20 errors. It has no app version, robot or autopilot health, mode, policy, mission id, last refusal or mission log. It is at y 2013. When the clipboard is blocked, it says the text went to the browser console, which a phone does not show.
   - Change: include those fields, and leave out access codes, maps and pictures. Offer it from the outcome line in item 1. If copying fails, show the text in a box to select.
   - Effort: small to medium. Trade-off: the target and room names say something about the home, so list what is included before it is shared.

10. Show health without asking.
    - Observed: the check needs a tap at y 1146 on Settings. Its answer was "ok (unknown)" for both halves; the unknown part is not explained. I believe it is the software revision, which my exported copy did not have.
    - Change: one health line at the top of Home that covers robot, autopilot, navigation and board, and opens for detail. Merge it with Board health.
    - Effort: medium. Trade-off: keep the list of what counts as unhealthy in `control/health.py`, as the project requires.

11. Put the Engineer mode switch where it is easy to undo.
    - Observed: it is at y 1805 in Engineer mode, so leaving takes a tab tap and more than two screens of scrolling. Nothing else on the page names the current mode.
    - Change: show an "Engineer" tag in the header that opens the switch.
    - Effort: small.

## 4. Already being fixed, and the gaps

Known and not counted above: one address, one access code and one Connect; masked codes; the first-run card closing by itself; the false "Connected" on Vision service; the Drive view and controls together; joystick only, with the D-pad as fallback. I read the plan for 3.398. The Drive and joystick work I know only from the brief.

Gaps I would add to those plans:

- First-run wording. "Type it below" shows under the field, not above it (`firstrun-2-needs-code`). A wrong code says "Couldn't reach the robot at that address" on the card, while a toast says the code was refused (`firstrun-3-wrong-code`). Repeated tries stack the toast.
- Wrong code outside Settings. The plan's tests cover the two status lines. Home and the toasts also need to say "wrong access code" in plain words.
- The same false status is in the header. On Record, the green "Ready" only means the address box is not empty. It stayed green with everything down (`dead-std-record`).
- Words that name the old controls. The battery reserve banner says to drive "with the arrows" (`battery-reserve`), and so does the stairs message. "D-pad" appears in several others. They must change with the joystick.
- What the buttons did that a joystick does not: exact 15, 45 and 90 degree turns. Say whether Engineer mode keeps them. Also decide where the five camera buttons go; they take about 110 px and show only eye and arrow icons.
- Landscape. At 814x380, Drive shows only part of the controls, and the pad's STOP touches the tab bar (`landscape-drive`). Give the joint view a landscape layout with STOP fully visible.
- The first-run card closed by itself in my run after the autopilot connected, so I did not reproduce that fault. I did not try the robot's own address as the vision service, so I did not reproduce the false "Connected" either.

## 5. The five to do first

1. Tell the person when the robot is stuck, refused or out of contact (standard 1, 3 and 9; Engineer 3). A robot that is not moving while the page says "Searching" or "Safety: OK" costs the most trust.
2. Make Home's card agree with Start in every state, and stop showing server error text in standard mode (standard 2 and 6). It is small work and covers the most confusing dead ends.
3. Put the outcome, reason and running policy on one line at the top in Engineer mode, and make Copy debug info carry them (Engineer 1, 2 and 9). It turns diagnosis from a scroll into a glance.
4. Reorder Home after a search and cut the header (standard 4 and 8). It gets the next search back on screen and helps every tab.
5. Fix the light-theme instruction in the full-screen camera view (standard 12). It is a small fix to the one screen that is read at arm's length.
