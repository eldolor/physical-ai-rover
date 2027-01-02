---
kind: engineering
domain: twin
status: current
verified: 2026-12-02
parent: docs/twin/ARCHITECTURE.md
---

# Web twin -- engineering

How the web twin is built, served, deployed and tested today. The what and
the why are in the [architecture spec](../../twin/ARCHITECTURE.md). This
document is true only until the implementation changes, and it is updated
in the same commit as the code. For a button-by-button walkthrough, see
`FEATURES.md` (sections 1, 3 and 4 were checked against the code on
2026-10-02; see Known gaps for where they drift).

## Implementation

| File | What it is |
|---|---|
| `web-twin/index.html` | Markup only, no `<style>` (3.132 Stage 1): it links `ui.css` then `twin.css`. Four tab pages (3.132 Stage 3): `data-tab="home"` (the Remote brain panel and `#mission-card`), `"drive"` (Manual control and What the robot senses), `"record"` (the old Guide panel) and `"settings"`. The tab bar carries all four; the Settings button keeps the old gear's id, `#btn-settings`. Element ids did not change when panels moved. `#stop-bar` (`#btn-stop-bar`) is fixed just above the tab bar (z 11, `bottom: var(--tab-bar-h, ...)`: `syncTabBarHeight()`, first in `sizeFpvCanvas()`, sets `--tab-bar-h` from `.tab-bar`'s `getBoundingClientRect().height`, safe-area padding included, on load, on a resize and when the `.tab-bar` ResizeObserver fires, because the tab bar's height follows the system font, 3.408.B; fallback 62 px plus the inset) and shown only while something moves, or while a start's line says to tap STOP (3.399.T); `body.stop-bar-on` makes room for it. The header (3.399.E) is one row on every tab, at most 64 px: `h1`, `#header-mode` (the robot's mode once `/health` names it, hidden otherwise) and `#header-conn-dot`, the robot's one status; Theme (`#theme-toggle`) is its own panel on Settings, and `#tilt-record-line` sits under the header. Layout notes follow the table. |
| `web-shared/ui.css` | The project's design tokens and shared components (3.132 Stage 1), served at `/ui.css` by `robot/server.py` (no-cache) and published under the key `ui.css`. Tokens: colour (dark in `:root`, light under `prefers-color-scheme: light`, matching `:root:not([data-theme="dark"])`, and the same light values again under `:root[data-theme="light"]` for a person who chose Light (3.371; `tests/test_ui_theme_3371.py` fails if the two blocks differ)), `--target` (44 px), spacing, radius and motion. `--media-*` colours are drawn over the camera feed and do not change with the theme. `.ui-dark` shares `:root`'s dark block (one selector list, `ui.css:20`, so the two cannot differ) for things over the video or permanently dark (the Guide viewfinder, `#guide-fullscreen`); derived tokens such as `--focus-ring` are recomputed inside it. Literals appear only in custom-property declarations. Components: panel, section label, buttons, fields (min `--target`; a `select` with `.select-input` or `.text-input` drops the engine's own appearance, takes the fields' look, and draws its arrow as two `background-image` gradients in `--text-dim`, with 34 px kept clear for it and an ellipsis on a long label, 3.399.O: WebKit's own was 51 px tall. Give every `select` one of the two classes, and never set the `background` shorthand on one, which drops the arrow), the connection status, disclosure (min `--target`), toasts and the switch (a 46 x 44 hit box; track and knob drawn by `::before`/`::after`), and `.theme-toggle` (3.371; min `--target` since 3.385.H). The theme control is `web-twin/js/theme.js` (3.371), a classic script in both pages' heads (the twin's by a relative `src` (js/theme.js), through the robot server's existing `/js/{name}` route, published `versioned`; the Lab's as `/theme.js` from `admin_server.py`, carried in the walks zip, published at the root): it sets `data-theme` from `localStorage` `vp_theme` (`light` or `dark`; anything else is System) before first paint, then `#theme-toggle` in the header cycles System, Light, Dark, saves the choice (one key for the twin and the Lab on one origin) and fires `vp-theme`, on which `app.js` repaints the camera placeholder (drawn from the tokens); a forced theme also sets the `theme-color` metas to its `--bg` (System puts back their own media pair). The key is shared only where the two pages share an origin (the deployed site, not two local ports). One file for both pages (the pages carry no inline script; `tests/test_ui_theme_3371.py`). Other canvases that read tokens take the new colours on their next draw. One global rule ends every animation and transition under `prefers-reduced-motion: reduce`. |
| `web-twin/twin.css` | The twin's own rules, every colour a `var()` from `ui.css` (`tests/test_ui_tokens.py`), served at `/twin.css` and published as `twin.css`. Accent tints are `ui.css` tokens (`--tint-<accent>-<alpha>`, plain `rgba()` with light values where used outside `.ui-dark`, and `--primary-on-surface`), not `color-mix()`, which Safari before 16.2 and Chrome before 111 drop whole. The map keeps its own `--map-*` palette in both themes (N1). |
| `web-twin/strings.js` | The page's words in two voices (3.132 Stage 2A), loaded before `app.js`, served at `/strings.js` (no-cache) and published as `strings.js`. `op` (the default) is for a person at home; `eng` is Engineer mode, today's wording; a key missing from `eng` falls back to `op`. `window.twinStrings.t(key, vars)` fills `{name}` placeholders; text a server sent only enters through a placeholder. Its `{why}` goes through `plain(text)` (3.399.B; also `app.js`'s `plain`): in `op`, each `PLAIN` pattern is anchored to the one message it is for (the servers' wrong-code detail, the brain's nav2 refusal, the browser's network and abort errors, a gateway's 502-504, `robot/safety.py`'s blocked and clamped-turn refusals, `shutting_down`) and gives its `plain.*` words; what is left goes to `plain.other` only if it carries a header name, a route, an environment variable, or a stack trace or code (`RAW`); plain text passes, and Engineer mode passes everything as it came. The table between its markers is strict JSON so `tests/test_twin_strings.py` reads it without a browser: no `showToast()` passes a literal, every key asked for exists, and no `op` string has a deny-list hit (`evaluations/ux-3132/measure.py` JARGON). |
| `web-twin/app.js` | The entry module (`<script type="module">`, since 3.132 Stage 2B), with no build step: the imports, then one IIFE holding everything not yet moved into `web-twin/js/`. Sections are marked by `// ---------- <name> ----------` banners, listed below. It exports nothing. | 3.371: `#lab-link` in Settings (Engineer mode, `.eng-only`) opens the Lab console at `/lab` (published at the root, `tests/test_static_assets.py`), on the deployed site only: a page with the robot server's `picar-robot-origin` marker hides it, because a robot-served twin cannot know where a Lab runs (through the tunnel `/lab` is the robot's; locally 8002 may be the simulated body).
| `web-twin/js/*.js` | The twin's ES modules (3.132 Stage 2B), code moved out of `app.js` verbatim. A module's top level only declares (function declarations, and `const`/`let` reading only its own file and no page API), or computes on its own values with no page API (3.132 amendment 10: `qr.js` fills its Galois-field tables); every statement that does something stays in `app.js`, in its original order; no module imports `app.js`; no file assigns a name it imports. Served by `robot/server.py` at `/js/{name}` (a plain `*.js` file name in the folder, looked up per request, never through a symlink out of it, no-cache) and published as `js/<name>`, listed in `assets.json` before `index.html` (which preloads them; CloudFront caches a 403) and `app.js` (upload order; an old page loads `app.js` as a classic script) and preloaded by `index.html` (`modulepreload`). |
| `web-twin/manifest.json`, `web-twin/icons/` | PWA manifest and the three home-screen icons |
| `web-twin/README.md` | How to run, reach, deploy and test the page |
| `service/static/assets.json` | Every file published to the static bucket, with its S3 key, content type and cache policy (`none` = `no-cache, must-revalidate`, `day` = `public, max-age=86400`, as `service/static/sync.sh` writes them). It also lists the admin and metrics consoles. |
| `service/static/sync.sh` | Uploads exactly that list with `put-object` (never `aws s3 sync`), then invalidates `/*`. Since 3.310 (`service/static/release.py`) the twin goes under `v/<VERSION>-<sha12>/` and the root `index.html` -- the twin's own with `<base href="/v/<prefix>/">` -- is put last, so a deploy flips atomically and an open page keeps its own files. The twin must therefore keep every reference relative and have no `#` link (the base would resolve it to another page); the Lab console has `#` tabs and stays at the root |
| `robot/server.py` | Serves the page locally: `GET /`, `/app.js`, `/strings.js`, `/ui.css`, `/twin.css`, `/js/{name}`, `/manifest.json`, `/icons/*.png`. The page, the scripts and the stylesheets all send `Cache-Control: no-cache`. `GET /` is not a plain file: it injects the `picar-robot-origin` marker (3.203, below) and answers an `HTMLResponse`, so locally the page and its script are revalidated together. |

**`index.html` layout notes:** Layering: the toast stack (z 260) is above Guide's fullscreen (200) and the onboarding sheet (150), and never takes a tap. The URL and secret fields carry `autocapitalize`/`autocorrect`/`spellcheck` off (3.76 O: iOS capitalised a hand-typed secret). The env banner bleeds by exactly `.wrap`'s padding and sticks below the top inset; the Robot-view HUD sits below the top bar's inset, and in portrait the action badge never comes within 100 px of centre (the chevron) and clears the telemetry column where the screen is tall enough (on a short phone it covers the last telemetry rows instead: the chevron wins, `twin.css`). The badge and Guide me's caption sit on `--media-glass-text` and set their own ink (`--media-ink-solid`, the line under the verb `--media-ink-soft`): `color` inherits as the body's computed value, so without its own the light theme's near-black reached the camera view (3.399.B).

**`app.js` sections, in file order:** tester error capture (registered
first) · `applyStaticIcons()`'s call · robot server client (`apiGet`, `apiPost`,
`sendAction`, `tunnelHeaders`) · vision URL helper (`deriveServiceUrl`,
endpoint mismatch notes) · the camera-panned badge (3.220.B) · M2 depth grid ·
odometry · N1 world model (map, pose, SLAM error, tap-to-goal) · 3.88 A
(a person picks explore's goal) · action execution · 3.219 press and hold ·
3.335.C joystick · R0 turn step · connection · one Connect (3.398: `connectAll()`, `followRobot()`,
`guessBrainUrl()`, `dropMovedCode()`, `maskCodes()`) · the first run
(`showFirstRun()`, `firstRunDone()`, `firstRunRobotRefused()`; Stage 3B) · rendering · S2 camera frame and frame source · environment
banner · the battery ladder (3.137.B) · Shut down (3.170) · schedules (3.163.B)
· a robot that stops answering (3.232) · controls · remote brain
(`brainApi`, polling, start and stop) · "Where did you last see it?" (3.175.C)
· the trip home (3.156.E) · the likeliest room (3.190.D) · why Start is off
(3.399.B: `startBlock()` is the one answer the card and Start both read --
shut down, a refused code or an unreachable robot, then the autopilot's, then
a survey `probeSurvey()` found impossible (`GET /world/goal` 501, asked once a
connection); `renderStartState()` redraws both when a connect starts and ends, a
robot goes quiet or a shutdown, from the page's first `updateBrainControls()`
on; Go check's button and handler read `startBlocked()` too; a Start waiting
out a person's hold is never turned off by it, and `.is-waiting` keeps its
busy button tappable. `robotHeard(true)` connects a robot that is not
connected (off at load), not over a Connect in flight nor a refused code, at
most every `ROBOT_RETRY_MS`, as `connect({auto})`: it writes no
"Reconnecting", and a try nothing answered leaves the last Connect's words; one
the robot answered says what it said) · stuck, refused and out of contact
(3.399.C: `trackStill()` keeps where the robot last moved from each odometry
read and each status, `stillExcused()` the seven states it stands still on
purpose (not a cooldown: that is the mission's retry, stuck), `stuckView()`
says it after `STUCK_AFTER_MS` with odometry and a status (3.399.J) younger
than `ODOMETRY_FRESH_MS` (an unusable reading is no move until the last usable
one is that old or the search is another, 3.399.J),
naming a refusal when `/health`'s `refusal_counts.safety_distance` rose
(`noteVetoes()`, `state.vetoAt`) within `VETO_SLACK_MS` before its last move, or
the autopilot's status shows its back-off (`cooling_down_s`, or
`stuck_episodes` above the mission's start), with `state.lastVeto` the words
when there are any (the count, because the watchdog's record replaces
`last_refusal` once the moves stop; the back-off, because the brain's own
safety check refuses most of its moves before they reach the robot);
`lostView()` keeps the card while a search runs with the autopilot lost
(`markBrainLost()` leaves `brainMissionRunning`) or the robot quiet (a robot
this page never reached counts only with the autopilot, and STOP then says
it reached nothing), from `state.lastRunStatus`, `brainHeardAt` and
`robotHeardAt`, redrawn each second; `noteRefusal()` takes every
`logEntry()`'s verb, reason and the server's detail into `state.driveRefusal`,
cleared by a move carried out (a held press's summary only for a refusal from
before the press; a camera refusal by the camera's next success) or
`refusalClearedByMotion()` (from the first odometry asked after the
refusal); review fixes: `drive.lost` promises the self-stop only with no
search running and a `watchdog_timeout_s` read (`drive.lostDriven`,
`drive.lostNoLapse` otherwise), `shutdownCurrent()` silences the lost line
and the "not answering" reading, a brain URL change drops
`brainMissionRunning` and `lastRunStatus` (a start drops the latter), and a
robot connect resets `vetoSeen`, `vetoAt` and `lastVeto`, and
`renderDriveNote()` draws `#drive-note` and Engineer mode's Safety line from
it, never a green OK without a robot that answers. `refusalWhy()` gives a
refusal's words, and for `stopped` reads who made the stop from how the robot
server's sentence begins (`stoppedKey()`, 3.462: a person, the watchdog, else
"the robot was stopped first", which an older server's sentence gets too); 3.399.J: `refreshOdometry()` redraws the card when the reading
that lands ends the stuck words, and `readWhileStuck()` asks for the next one
soon after each answer while `renderMissionCard()` last said stuck
(`state.stuckSaid`), Home is the open tab, the page is seen, it is not
Engineer mode (which has no such card) and the search runs: one read out at a time
(`readBeside()`), none after a failed read until the next frame's. That read is the only request here: a STOP sends what it
did) ·
Engineer mode's result line (3.399.D: `renderResultLine()` draws
`#eng-result` from `resultLine(state.lastBrainStatus)` on every status, every
robot `/health` (`noteVetoes()`), a brain loss and a failed connect, by
`textContent` only; the policy is `status.policy`, the picker's
`state.brainPolicy` named beside it when they differ and the job is a find;
`refusalTotal()` sums `refusal_counts` of kind veto and fault (`refusalKind()`),
`trackRefusals()` takes one baseline per `mission_id` -- the total just before
this page's `POST /mission/start` (`state.preStartRefusals`), else the total
at its first running status -- with scope "this mission" when this page saw
the start or the autopilot idle since connecting (`state.brainSawIdle`), and
"while this page watched" otherwise or after a robot reconnect (its count
restarts); the ended count freezes in `final`. `keepBrainLog()` joins each
status's 20-line `log_tail` onto `state.brainLogKept` at their overlap, up to
`LOG_KEPT` lines of one mission; another id, a known one gone null included,
or with no id a status running after one that was not, starts it afresh) ·
Copy debug info (3.399.D: `debugInfoText()`
reads both `/health`s fresh through `probeHealth()` and the verdict list of
`robotProblem()`/`brainProblem()`, and `GET /mission/status`, at once, each
given up after `DEBUG_READ_MS` (named in `timed_out`); a status answered after
`brainPollGen` moved on is dropped, not kept. It picks each field by name and
names each server and the page by `addressKind()` (debuglog.js: "this
machine", "local network" or "tunnel"), never an address; `scrubDebug()` then
replaces every code `heldCodes()` finds
(the four code fields, `state.serverSecret`/`brainSecret`, any localStorage
key with "secret"; under 3 characters skipped, as they would blank words),
and `scrubSecrets()` names every URL's address by kind and drops its query
and fragment, makes a bare address (IPv4, bracketed IPv6, name:port, `.local`,
`.lan`, `.ts.net`, ngrok) "[address]", and an `x-app-secret` value and any `secret=`, `code=`,
`token=` or `key=` value; data URLs and base64 runs of 200 or more go.
`copyDebugInfo()` runs one copy at a time and says when it cannot gather; with `ClipboardItem` it writes the
clipboard in the tap, its text a promise, else `writeText()`, and refused it
fills and selects a `.debug-text` box) · the mission
card (`missionCardText()`; its words in `#mission-card-text`, its one fix
`#btn-card-fix`) · what the last mission saw
(3.162; `renderMissionCard()` follows it, before P2) · P2 tier readouts · M5 health line · brain liveness · the STOP bar
(`somethingMoves()`, `aLineSaysStop()`, `updateStopBar()`, `stopEverything()`; the Start's wait for a person's claim, `waitForPersonHold()`, `personHolder()`, `dpadLapseLeftMs()`, F2, sits at its end) · cloud endpoint
check · walk recording · `/navigate` model and prompt pickers · Guide camera
loop (both modes, Drive via brain, overlays, audio, budget) · tabs · init · restore session · setup
sharing · debug capture · magic-link prefill.

**Moved into `web-twin/js/` (3.132 Stage 2B), in the order moved:**
`qr.js` (the QR encoder: `qrEncode`, `qrRenderToCanvas`) · `icons.js` (the
inline SVG set: `ICON`, `applyStaticIcons()`; the call stays in `app.js`) · `prefs.js` (the persisted
preferences: `PREF`, `prefGet`, `prefSet`) · `ui.js` (the shared UI helpers:
`escapeHtml`, `setEmptyState`, `clearEmptyState`, `LOG_EMPTY`, `showToast`,
`setButtonBusy`) · `debuglog.js` (the error-capture buffer: `DEBUG_LOG_KEY`,
`pushDebugLog`; its two listeners stay first in `app.js`) · `history.js` (the
recent search targets: `renderTargetHistory`, `saveTargetToHistory`; init's
call stays in `app.js`) · `state.js` (the twin state: `state`, with
`MIN_DISTANCE_CM_FALLBACK`; a `const` object the rest changes by property; `brainPolicy` starts `"explore"` since 3.364, and init sets `#brain-policy` from it, saved or not) · `connstatus.js` (the
connection readouts: `setConnStatus`, `setVoicedConnStatus`, and since Stage 3B
`redrawVoicedStatus()`; the `voicedStatus` registry is the module's own again,
`tests/test_twin_modules.py`). Written as modules from the start, not moved: `request.js`
(3.176.C, the Find box's reading: `createFindReader`, `findStartFields`,
`renderFindReading`; `app.js` makes the reader and hands it `brainApi`) and `last_seen.js` (3.175.C, "Where did you last see it?", under the Find box on Home).

**The alerts on Drive** (3.458.B): in the page's flow a banner moved the pad by its height, under a finger. So while Drive is
open `placeAlerts()` (from `switchTab()`) keeps `#tilt-alert`, `#battery-banner` and `#tilt-record-line` in `#drive-over`, over the
camera view and inside its box. With the phone on its side, where `.drive-controls` is fixed and nothing can move it, the alert and the battery
banner stand in `#drive-top`, sticky in the page beside the control, so they stay on the screen when it scrolls; it ends above the STOP bar's row
and scrolls past that, and `--drive-top-h` keeps `#drive-note` under it (`sizeFpvCanvas()` calls
`placeAlerts()` too, for a turned phone). The Look buttons are in the page there, so an alert still moves them. It puts them back at the top on the other tabs. There the battery banner is its title alone, or with a shutdown's words (`data-shutdown`), which say whether the Rover may be
switched off. `#drive-note` is in the same column, under the tilt alert, so upright no alert lies on lost contact (in a folded view the column has to be scrolled to it, by touch too: there every part takes a finger, and the note may fill the box while no battery banner is up (3.458.C); on its side and scrolled, a part can lie under `#drive-top`,
3.458.B's open point); upright it and a shutdown take at most half of the view's box less 9 px, but at least 29 and 44 px, and scroll past that; on its side the note may take the whole box, and a shutdown all of `#drive-top`. The tilt alert is first and gives way first, with Clear in its place; a folded view stays 48 px
high for it. The column sticks to the top of the screen while the view is on it. Only the environment
banner still comes in above the pad: a `MutationObserver` runs `relayoutCanvases()` in the same task, the view gives up its
height (`envBannerRoom()`), and `body.pad-on-screen` (an `IntersectionObserver` on `#drive-controls`) turns the browser's scroll
anchoring off while the pad shows. A new thing above the pad must lie over the view or be given up by it in the same way:
`evaluations/moving-pad-3458/hold.py` judges every frame, and `tests/test_ui_pad_keeps_its_place_3458.py` runs part of it.

**One STOP for both controls** (3.458.C). `#btn-stop` is the first child of `#drive-controls`, a grid of two columns: STOP, and 200 px for
`#joystick-wrap` or `.dpad`, whichever `applyDriveView()` shows. STOP's foot is 40 px above theirs. In Standard mode, and where the view does not fill, the controls
are 200 px high with either (`CONTROLS_H` in `app.js` is that and the 8 px under them, as `twin.css` has it); Engineer mode's arrows take 168 px where the picture is shown and the view fills, and there the foot is fixed.
Under a folded view the block keeps its height in Engineer mode too, with the arrows at its top: a view at its lowest (48 px) has nothing to take up the 32 px. So `sizeFpvCanvas()` measures with `fills` on and `folded` off, and again once it knows better; the
picture shown for that moment would scroll the alerts back to their top, so it puts back what they were scrolled to.
`sizeFpvCanvas()` judges whether the view fills with the taller control, so a swap does not change the answer. The handlers are as before: `landOn()` and
`clickOn()` with `driveStop()`. `evaluations/moving-pad-3458/one_place.py` is the judge, and `tests/test_ui_one_stop_3458.py` runs part of it.
The alerts' column goes back to its top when a tilt alert comes or says something else (`data-kind` on `#tilt-alert`).

**The tilt guard's banner** (3.247 D4): `#tilt-alert`, sticky at the top
of every tab but Drive, where it lies over the view (`twin.css` `.tilt-alert`, `--accent-alert`), filled by
`renderTiltState()` from `/health`'s `tilt` on the same poll as the stairs
line: `backing` and `holding` (front or rear) in both voices, with
`#btn-tilt-clear` (`POST /safety/tilt/clear` as `twin-dpad`) shown only
while `holding` (backing, Stop ends it first); `unusable`
said without a button; `no_imu` only in Engineer mode. 3.331.G: with
`tilt.record` true the banner says the guard is recording (`tilt.recording`,
the would-be count and the hard limit) when nothing else is shown --
`tilt.recordingNoImu` instead with `no_imu`, in both voices, as nothing
trips then, with no tag after it; `tilt.recordingSuspended` with
`record_active` false (the drop guard stale: it trips as always), and
`tilt.recordingSuspendedTag` after another state's text -- and adds
`tilt.recordingTag` after any other state's text (`data-record="1"`). An unanswered poll
keeps the last state shown. `tests/test_ui_tilt.py` (red first);
`docs/evaluations/twin-3.247-tilt.png`, `docs/evaluations/twin-3.331G-recording.png`,
`docs/evaluations/twin-3.331G-recording-suspended.png`.

**The tilt guard's record line** (3.390): the banner says record mode only
while it is on, so on 2026-12-10 a restart that dropped it showed nothing.
`#tilt-record-line` (`role="status"`, under the header since 3.399.E, so on
every tab; `twin.css` `.tilt-record-line`; standard mode hides `data-record="off"`
by CSS, 3.399 decision 4; on Drive it lies over the view, 3.458.B) is filled by
`renderTiltRecord()`, called at the end of `renderTiltState()` and from
`renderWatchdog()`'s disconnected branch: while connected and `/health`
carries `tilt` it shows `tilt.line.on`, `tilt.line.suspended` (with
`record_suspended`) or `tilt.line.off` (`tilt.line.offRefused` with
`record_refused`, the engineer voice naming it), `data-record` `on`,
`suspended` or `off`, the first two with the warn edge. Hidden when not
connected or with no `tilt` (an older server). When `record` goes from true
to false, or `tilt` leaves a connected server's `/health` after recording,
a `warn` toast says `tilt.line.ended`. `connect()` clears `tiltStatus` and
the last record state, so switching servers raises no toast. The text is
rewritten only when it changes (a live region). An unanswered poll keeps
the line. `tests/test_ui_tilt.py` `test_a_restart_that_drops_record_mode_shows_off`
(red first, 3.390) and `test_off_is_shown_from_the_first_poll_and_no_tilt_shows_nothing`;
`evaluations/tilt-record-390/twin-3.390-record-{on,suspended,off}.png`.

**The header and Home after a search** (3.399.E). `renderHeaderConnStatus()`
names the robot on every tab, Settings included (connected, connecting, not
answering, shut down or powering off, not connected), through
`paintConnDot()`; `renderRecordVisionStatus()` paints Record's own
`#record-vision-dot` with what was the header's Record branch (Setup needed,
Checking, Ready only after the service answered, Not reachable, No cloud
answers), a tap opening Settings when it needs setup. `renderHeaderMode()`
writes only a mode (`mode.sim`, `mode.teleop`, `mode.hardware`; Engineer
mode's `mode.other` for any other), never a connection word, and hides when
the robot is not connected or its mode is not known. The rooms line
(`#mission-summary`) is gone. Home's order: the result (`#eng-result` or
`#mission-card`), Board health, the found picture (`#saw`; its image at most
120 px tall, the viewer shows it whole), then the job and the search box,
then "How the search went" (`#debrief`) and the trip home
(`#mission-return`). The debrief opens with its button
(`setDebriefOpen()` sets `data-open`; closed, CSS hides its tiles and lines
with `#debrief-more`). `renderBrainStatus()` sets `search-ended` on
`#home-mission-panel` once a mission has ended (not running, outcome not
idle), which hides the standing paragraphs (`.mission-lede`); a lost
autopilot (`markBrainLost()`), another autopilot's address and a start the
autopilot took (`startBrainMissionWith()`) clear it.
`tests/test_ui_twin_home_3399.py` (red first).

Opening a tab fades it in (`tab-in`, 0.19 s) and moves nothing: until 3.399.O
it also slid up 6 px, which held Start under the tab bar in WebKit while it
ran. `#tab-drive` has no animation. At 390x664 in Engineer mode after a
search the search box ends 7.6 px above the tab bar in WebKit and 15.4 px in
Chromium (desktop, simulator); `.board-health-summary` sets `--lh-tight`,
since WebKit wraps its line to two rows. A row added above the box has to fit
in that. `tests/test_ui_select_3399.py`.

## Interfaces

**Calls to the robot server** (`state.serverUrl`; `x-app-secret` from the
robot secret; `tunnelHeaders()` adds `ngrok-skip-browser-warning: 1` only
for hosts matching `NGROK_HOST`):

| Route | Used by | Notes |
|---|---|---|
| `POST /action` | D-pad, look buttons | `x-driver: twin-dpad`; body `{action, angle?}`, where `angle` is the turn step, or a camera step (3.220.B-C: the tilt buttons `btn-tilt-up` / `btn-tilt-down` send `TILT_STEP` +5 / -5, one per tap -- `manualAction("TILT_UP"|"TILT_DOWN")` maps the tap to it -- and hold as the look buttons do, to +/-30, or until the robot's answer stops moving (it clamped: its limits are its own); a refused tilt hold keeps its release click swallowed (only a look's falls back to the plain look); `CAMERA_HOLD` holds each held button's verb, step, answer key and limit. A held look sends `LOOK_STEP` -10 / +10: a press of look-left or look-right held past `HOLD_START_MS` goes through 3.219's hold -- the same `holdPress()` / `holdEnd(why)` and every way a hold ends -- with `hold.look` set: `lookHoldLoop()` posts one step, waits for its answer, fetches and renders a frame, and waits out the rest of `LOOK_HOLD_STEP_MS`, so at most one step is in flight and at most one per 150 ms; an answer whose goal (`goal_pan_deg`, or `goal_tilt_deg` for a tilt) is at its limit, a refusal, a `pan: null` (a body that cannot step, or a step not sent: logged with its reason, and the release's click then sends the plain look) or a failure (logged and toasted as the drive hold's) ends the hold; each step's frame is checked against the hold's generation, so a stale loop never ends a newer press; ending it sends nothing (no wheels to zero) but a frame -- at once, or, with a step still out, by the loop once it lands; the click after it sends no verb; look-center stays a tap) |
| `GET /frame` `pan_deg` | every frame (3.220.B) | `fetchFrame()` keeps a finite `pan_deg` as `panDeg` (else null) and `renderPanBadge()` shows `#pan-badge` over the camera view (`camera.pannedLeft` / `camera.pannedRight`, whole degrees; 3.220.C: a finite `tilt_deg` too, `camera.tiltedUp` / `Down`, or `camera.andTilted*` after the pan, joined by a comma) while a magnitude is at least `PAN_BADGE_MIN_DEG` (3, the robot's settled tolerance), hidden otherwise, with no `pan_deg`, when a frame fetch fails (a robot whose pan is unknown refuses the frame) and on disconnect; the robot reports the measured angle, never a commanded one. Nothing in the badge or the D-pad centres the camera; only Look-center (`LOOK_CENTER`) does. `tests/test_ui_pan_tilt.py`; screenshot `evaluations/pan-tilt-3220/3220-pan-badge-390.png` |
| `GET /wheels`, `POST /wheels` | a held D-pad press (3.219) | A press of FORWARD, REVERSE, LEFT or RIGHT held past `HOLD_START_MS` drives; a shorter one is a tap (its click, one `/action` verb, as before). The hold is the robot's standing command: `holdBegin()` reads `wheel_radius_m` / `track_width_m` from `GET /wheels` once per connection (`holdGeometry()`, dropped by `setControlsEnabled()`; none, or `usable: false`, and the press stays a tap, asked again next press) and posts `{left_rad_s, right_rad_s}` with `x-driver: twin-dpad` at once and every `HOLD_REFRESH_MS`, at the verbs' own speeds (`HOLD_STRAIGHT_M_S`, `HOLD_TURN_RAD_S`). The server arbitrates it as `/action` (M4), vets it, re-vets it every wheel-loop period and zeroes it on the watchdog: no route of the twin's own. Every post goes through one promise chain (`holdEnqueue()`), with at most one refresh waiting (`hold.pending`: over a slow tunnel a refresh is skipped, never queued stale), so the release's zero (`{0, 0}`: from the holder it stops the wheels, from anyone else it is ignored) never overtakes a drive post. `holdEnd(why)` ends it on pointerup, pointercancel, pointerleave (the pointer's implicit touch capture is released on pointerdown from `e.target`, often the button's icon, so a finger sliding off leaves), `visibilitychange` to hidden and `pagehide` (each also sends a `keepalive` zero outside the chain, since hidden comes first on a close or a lock; best effort cross-origin, where it needs a preflight), window `blur`, a tab switch, a disconnect, a click while still driving, and STOP (`manualAction("STOP")` ends the hold before its `/stop`; a drive post still in flight is chased by a second `/stop`). A refused post (`executed: false`) or a failed one ends the hold and is logged (`<ACTION> (held)`); every end but STOP queues the zero, a refused or HTTP-error one too (a refusal need not have zeroed the last command); a clamp is logged once as a safety veto and flashes the Safety line. A finished hold logs `<ACTION> held N s`. The click on the button whose press drove (`hold.swallowBtn`, cleared by the next pointerdown) sends no verb, however long after the hold ended the finger lifts (a STOP mid-hold, then a late lift); keyboard activation (`detail` 0) is always a tap. The hold counts in `state.dpadInFlight` (3.132 F2). `.dpad button` is `touch-action: none`, `user-select: none`, `-webkit-touch-callout: none`, with no context menu; a held button has class `holding`. Under `drive: ros` (`/health`'s `drive.mode`, or a first refusal `not_the_actuator`, remembered for the connection) a press stays a tap: its verb goes through the ROS chain. `tests/test_ui_dpad_hold.py` |
| `POST /wheels` | the joystick (3.335.C) | 3.219's hold with a command that changes while held: `joyPress()` has the pad capture the pointer (`setPointerCapture`), so a finger dragged off it keeps the knob on the rim and keeps driving, and only then sets `hold.action` to `JOYSTICK` and `hold.btn` to the pad; a pointer it cannot capture never drives, since the pad has no slide-off end. The knob's offset in the pad's radius, clipped to the rim, is (x right, y up); inside `JOY_DEADZONE` nothing is posted. Leaving it calls `joyBegin()` (the hold's generation, `state.dpadInFlight`, class `holding`, a first post and the `HOLD_REFRESH_MS` refresh). `joySpeeds()` maps y to `HOLD_STRAIGHT_M_S` and -x to `HOLD_TURN_RAD_S` (a left turn positive, 3.219's signs; reversing keeps the turn's sign) and scales both wheels down so neither exceeds the faster verb's wheel rate. `holdPost()` takes a function body (`joyBody()`), read when the post goes out, so a queued post carries the newest command. A knob move posts at once when the last post is `JOY_MOVE_MS` old, else on one timer at that age; the refresh skips when a post went out within `JOY_MOVE_MS`: at most 10 posts a second. 3.399.K: the limit holds by send time. `joyPost()` and `joySend()` (the body function, run when the post goes out) cancel that timer, since any post carries the newest command; `joySend()` stamps `joy.lastPostAt` when the post is sent, not when it is queued; a drive that would go out inside `JOY_MOVE_MS` of the last post (a deadzone zero queued behind a slow answer, the knob out again by then) is not sent and waits on the timer (`joyPostSoon()`, which `joyBegin()` uses too, so a release and a new press inside 100 ms wait out the rest); the wait is rounded up. So a refresh tick that ran late no longer posts beside the move's timer (7 to 9 ms apart under load before), and a post sent late behind a slow answer is not followed by the next inside 100 ms. Zeros (the deadzone, the release, STOP) are stops and are never held back, so a knob rocked through the deadzone can send a drive and a zero inside 100 ms. Back in the deadzone while held: one zero (`joy.idle`), then nothing until it leaves again. Every other end is `holdEnd(why)`'s, unchanged (pointerup, pointercancel, `lostpointercapture`, hidden, pagehide, blur, tab, disconnect, STOP); `holdEnd()` springs the knob back (`joyReset()`). Its STOP is `#btn-stop`, which both controls share (3.458.C). `updateJoystick()` (while the joystick is shown: on `setControlsEnabled()` and each `/health`; and on a `not_the_actuator` refusal and the switch to it, so a person on the buttons pays no extra `GET /wheels`) disables the pad with `#joystick-reason` while disconnected (`joystick.offline`), under `drive: ros` (`holdRefusedHere()`, `joystick.rosDrive`) and for a body with no wheel geometry (`joystick.noWheels`), ending a joystick hold. Which control is on screen (3.398.B): `wantedDriveView()` is Engineer mode's switch (`.drive-mode-btn`, `setDriveControls()`, `PREF.driveControls`, written only by a tap on it), and for an operator the joystick unless `joy.standIn` says it cannot drive (`joystick.rosDrive` or `joystick.noWheels`; `#dpad-reason` says so). `standIn` survives a lost connection and is cleared for another robot; a robot that answered with no geometry is asked again every `GEOMETRY_AGAIN_MS`, and a read that failed is `joystick.asking`, not a missing geometry. `applyDriveView()` makes the change, never while a pointer is down on `#drive-controls` (`driveFingers`) or a hold is on; `body.drive-joystick` hides the D-pad and the turn step. `driveWith()` names the control for the battery and stairs messages. `.joystick` is `touch-action: none`, `user-select: none`, `-webkit-touch-callout: none`, with no context menu. `tests/test_ui_joystick_3335.py` |
| `POST /stop` | STOP, and the STOP bar (3.132 Stage 3) | `x-driver: twin-dpad`. The STOP bar sends it through `manualAction("STOP")` and, if a mission runs, `POST /mission/stop` to the brain at the same time (`stopEverything()`: neither waits on the other), and ends Drive via brain's own loop; with the robot's link marked down it posts the same `/stop` itself (`stopRobotToo()`, 3.399.R); with no robot address, only the mission stop goes. Also ends any nav2 goal: the server cancels it after `robot.stop()`, on a background thread (the safety domain's rule, decided by the user 2026-10-02 and built the same day). Nothing in the page changed for it; to resume, tap the goal again. |
| `GET /frame` | Sim camera | `image_base64` drawn as-is; no pixels sets the frame source to `none` |
| `GET /depth` | Sim readouts | The twin does not call `GET /distance`. The depth strip draws the server's zones and outlines the `path` zones it reports |
| `GET /odometry` | odometry line, beside each frame; again soon after each answer while the card says stuck (3.399.J) | "no encoders on this backend — pacing falls back to frame count" when unusable; "not reported" when the route is missing |
| `GET /world/map`, `GET /world/pose`, `GET /world/error` | the map | Tri-state cells at the server's size. Under SLAM, the truth is drawn as a ghost and the errors are printed. |
| `POST /sim/house/random`, `GET /health` `sim_map` | "Random house" under the map, and `house:` beside it | 3.72. Off until connected, while a brain mission runs, and while a swap is in flight. After a swap the page fetches a frame at once -- the map, depth and camera are re-read only with a frame -- so it draws the new house without anyone driving. A refusal is 409 `{reason, detail}` (`detail` may nest): `houseRefusedWords()` (3.292) words `not_sim`, `driving`, `mission` and `no_other_house` itself (`strings.js` `house.refused.*`), any other reason shows the server's sentence, and the toast never shows JSON. |
| `POST /world/remap` | "Re-map now" under the map (3.50.D4b) | Offered only on a SLAM map (`isSlamMap()`) while `state.connected`, set by `updateRemapButton()` from `renderMap()` and `setControlsEnabled()` -- so a failed connect hides it; a server that dies while the page is idle does not (3.232's "Not answering" changes only the header and Settings: the D-pad stays live too). Two taps: the first arms it for `REMAP_ARM_MS` (4 s, "Tap again to re-map"), and one sooner than `REMAP_MIN_GAP_MS` (400 ms: a double-tap, a bounce) does not count, since a re-map can cancel a live goal. `remapNow()` posts `{}` with `x-driver: twin-dpad`; `state.remapAsk` (`{url, ctl}`, compared by identity) holds the button at "Asking..." until that request settles, so one request at a time; past `REMAP_SLOW_MS` (20 s) a warning says it may have started, and past `REMAP_GIVE_UP_MS` (60 s) the fetch is aborted (`apiPost`'s optional `signal`) and the button freed -- an error answer already being read keeps its status, a 2xx whose body is cut off reads as no answer (the toast says it may have started); the bridge is not told, so it may still be re-mapping (its 409 says so). A request acts on its answer only while it is still `state.remapAsk`. Answers: 200 "Re-mapping from here" (and a driving goal may be cancelled); 409 a warning with the bridge's reason, the button kept (the page cannot see `slam.state`, so a refusal is how it learns the bridge is not localising on a saved map); 501/404 sets `state.remapUnsupported` and the button goes. `connect()` resets the flags; a request asked of another URL is aborted and released (a warning says it may have started there), and its answer dropped, one asked of the same URL is kept. Known limits: two spellings of one server (`localhost`, `127.0.0.1`) count as two; an answer landing after the 20 s warning is shown beside it. `tests/test_ui_remap.py` |
| `GET /world/goal`, `POST /world/goal` | tap-to-goal | `{x_m, y_m}` in the house frame; only when the map is SLAM's; `accepted: false` shows the reason (an error toast with the server's `detail`), except a start-up hold: `nav2_starting` and `slam_not_ready` (3.127) are an information toast from `strings.js` `goal.hold.<reason>` (Engineer: "nav2 is not active yet (still starting up) -- try again in a few seconds", "SLAM is not ready yet (starting, checking a saved map, or re-mapping) ..."; operator: "The robot's navigation is still starting ...", "The robot's map isn't ready yet ..."), never the bridge's 503 text; since 3.133 the bridge names `nav2_starting` only during a start, so neither voice's words for it contain "restart" (3.134, `tests/test_twin_strings.py`); only this route answers them, so `last_refusal` never carries them. 3.105.B: a tap refused `nav2_stuck` is a warning toast, `goal.nav2Stuck` (Engineer: "nav2 stuck: not active while SLAM was ready -- restart the ROS container"; operator: "The robot's navigation never started -- it needs a restart."). `onMapTap()` sends it with `x-driver: twin-dpad` (handoff 3b, 2026-10-05), so `world_goal_set()` arbitrates the tap as a person: during a mission it is accepted and the brain's next command is refused `preempted`. `tests/test_ui.py` pins the header. |
| `GET /health` | watchdog readout (3.164: `watchdog.mission_live`, `watchdog.trip` amber), driver and last refusal (3.164: `last_stop_reason`; a server without `watchdog` keeps `last_refusal`), `min_distance_cm`, Drive via brain pre-flight (`mode` must be `teleop`), the STOP bar (`authority_holder`) and the header's mode (`mode`, 3.132 Stage 3) | polled while connected and the page is visible: every `WATCHDOG_POLL_MS` (500 ms) in Engineer mode on Home, where its rows show, and on Drive, and every `WATCHDOG_SLOW_TICKS`-th tick (2 s) elsewhere, for the STOP bar (Sim only before 3.132 Stage 3). A fired watchdog with no mission running reads "at rest", uncoloured; during a mission, `warn`. A refusal's reason is named by `refusalLabel()`: `REFUSAL_LABEL` (`safety_distance` SAFETY VETO, `preempted`, `unreachable` NOT SENT, `rejected`, `watchdog`; labelled since 3.86: `stopped` STOPPED, `person_stop` STOPPED BY A PERSON, `no_feedback` NO WHEEL FEEDBACK, `ros_unavailable` ROS DOWN; the battery ladder's `battery_reserve` BATTERY RESERVE, `battery_poweroff` POWERING OFF and `battery_check` BATTERY CHECK, 3.137; and `shutting_down` SHUTTING DOWN, 3.170), an unknown reason by its own name in words (underscores as spaces, upper-cased), and VETOED only when no reason came (an old server). A D-pad press the robot server answers refused flashes the Safety line's VETOED (for `SAFETY_FLASH_MS`) only when `refusalKind()` is `veto`: `safety_distance` or no reason, drawn at once (`renderTelemetry()`) and cleared by one timer, not when the next frame lands. Colour by `refusalKind()`: `veto` (a safety veto: `alert`; each kind's class is `REFUSAL_KIND_CLASS`, the same name on the action log's line and on the readout), `calm` (`stopped`, `person_stop`, `preempted`: no colour), `watchdog` (the alarm colour every refusal had before 3.86, no flash: the robot server records it after any silence past `watchdog_timeout_s`, every mission's end too, under the last driver's name; only a server older than 3.164 shows it, because since 3.164 the watchdog row tells a hung brain from a finished mission), `fault` (everything else -- `no_feedback`, `ros_unavailable`, NOT SENT, REJECTED, an unknown reason: `warn`, the warning colour); a press that failed in `manualAction()`'s catch (NOT SENT: never reached the server; REJECTED: the server answered an HTTP error) never flashes |
| `GET /battery` | the battery banner (3.137.B), on every tab (on Drive its title, over the view, 3.458.B) | `level` (`ok`, `low`, `reserve`, `poweroff`), `v`, `usable` and `ladder`; the page reads `ladder`'s `poweroff_in_s`, `levels_v`, `checking`, `samples`, `reserve_speed`, `poweroff_why`, `shutdown` and `request` (the rest, `reserve_s`, `checks`, `sags`, `poweroff_cmd`, it ignores). Its own timer chain from `connect()` (`restartBatteryPoll()`; also when the page is shown again), one request at a time (a generation counter re-reads for a new server), bounded at `BATTERY_FETCH_TIMEOUT_MS` (3 s) by the page's own timer, not the request's (`readBattery()`, 3.232.B): a request to a host that went away mid-request may never settle even once aborted (an iPhone, live), and waiting on it froze the chain, so past the limit it is a miss and whatever it does later is dropped; answered or not is decided when the headers arrive, and a body not in by the same deadline is an answer with no reading; requests left unsettled are counted per server and past `BATTERY_ABANDONED_MAX` (2) a read is a miss without asking, so a dead host cannot hold every connection to the robot; each is forgotten after `BATTERY_ABANDONED_FORGET_MS` (20 s) settled or not, so a robot that comes back is asked again; `restartBatteryPoll()` cancels the read in flight; `BATTERY_FETCH_TIMEOUT_STUB_MS` (2 s) while a stub shutdown is current, so its card turns in about 5 s of the robot going quiet (two 2 s misses and the 1 s re-read; only the stub: quiet after `powering_off` starts the count to safe); every `BATTERY_POLL_OK_MS` (5 s) at `ok` and Low, `BATTERY_POLL_NEAR_MS` (1 s) at Reserve and Power-off, while a shutdown is current and for the re-read after a first miss, `BATTERY_POLL_UNANSWERED_MS` (15 s) with nothing shown and no answer; none while the page is hidden. `renderBattery()` fills `#battery-banner` (sticky, `data-level` picks the colour: `--accent-warn` edge at Low, `--accent-alert` edge at Reserve, filled at Power-off) from `strings.js` `battery.*`: "Battery low: charge it soon"; "Battery reserve: shutting down in N s" (N = `poweroff_in_s` less the time since the read, re-drawn each second); "Powered off: unplug the battery". Engineer mode adds `#battery-detail` (the volts, the levels, a check at rest) and the ladder's own words (the refusal reasons, why, the power-off's steps; rc None reads `failed`). Only a change of level is announced (`#battery-announce`, sr-only), never the countdown. **What outlives silence:** a level survives missed reads; Low unconfirmed for `BATTERY_STALE_MS` (15 s) is dropped; a Reserve whose countdown has run out becomes Power-off when a read goes unanswered (a reply is taken as it says; the ladder powers off at its end regardless); Reserve with no countdown is dropped like Low; Power-off is remembered per server URL in `vp_battery_poweroff` (`PREF.batteryPoweroff`) across reloads and cleared only by that server answering another level with `samples >= 2`. A reply with no known `level` (a server before 3.137, an error) is no reading. **Liveness (3.232):** the same chain says whether the robot answers at all. Any reply from the robot server is an answer, whatever its status (a 401, a plain-text 500); a gateway's 502-504, a tunnel's HTML 404 (ngrok's offline page; ngrok's error header is not readable cross-origin) or no reply is a miss. One miss re-reads in 1 s (`state.robotMisses`); `ROBOT_QUIET_MISSES` (2) set `state.robotQuiet` while connected or a shutdown is current, and `renderRobotQuiet()` shows "Not answering" in `#connection-status` (when it last answered, from `state.robotHeardAt`, with the date when not today) and in the header (`.conn-dot.quiet`, `--accent-alert`), polled every 5 s until an answer puts Connected back. A Connect in progress reads Connecting, and `connect()` owns the Settings badge while it runs. Counters reset when the server URL changes. **After this page's own power-off (3.137.C):** quiet after `powering_off` is grey, not an alarm (`shutDownBadge()`): "Powering off" through the settle, "Shut down" once the banner says safe, in Settings and the header, connected or not (after a reload with the board off, `connect()` has failed); `renderShutdown()` repaints it when the settle runs out (`paintedBadge`), and a quiet robot that answers again on a page that is not connected reconnects by itself (`connect({silent: true})`). `tests/test_ui.py` ("3.137.B"), `tests/test_ui_shutdown.py` (3.232, 3.137.C) |
| `POST /power/shutdown` | Settings' Shut down (3.170), operator mode too; a robot-server route that needs no brain | After `#shutdown-confirm`, which names a live mission (`state.brainTarget`, or `health.watchdog.mission_live` when the brain is out of reach). Opening it scrolls the whole question into view above the tab bar and, when shown, the STOP bar (3.399.O: `scrollIntoView` `nearest`, no smooth scroll, `scroll-margin-bottom` from `--tab-bar-h`); a question already in view does not move the page. The scroll can put Yes or Cancel where Shut down was, so both ignore a tap within 600 ms and 40 px of the opening tap (a double tap's second); a STOP bar that appears after the question is open does not scroll it again. `shutdownSend()`: one request, 10 s bound; also a best-effort `POST /mission/stop` to the brain, not waited on. A 4xx is worded in `#shutdown-error` by `shutdownRefusedWords()` (and 3.292's 409 `server_restarting`: "The robot is restarting. Try again in a moment.") and leaves the button usable (the robot server answers 401 for a missing or wrong `x-app-secret`, 403 `shutdown_no_secret` when no `APP_SHARED_SECRET` is set where power-off is configured, 403 `shutdown_not_a_person` when the driver is not a person: `robot/server.py`); no answer or a tunnel's 5xx is left to the next reading. Afterwards `ladder.request` on the `GET /battery` chain (1 s) drives `renderShutdown()` in `#battery-banner` (`data-shutdown`: `stopping`, `powering`, `settling`, `safe`, `unknown`, `failed`, `stub`, and 3.232's `gone`: a stub whose robot went quiet by the liveness rule, two misses; a `failed` stays `failed`, since its robot is running), the state kept per server URL in `vp_shutdown` across reloads. Only quiet **after** `powering_off`, past `settle_s`, says safe, and it names the light: the phone cannot see the power. `tests/test_ui_shutdown.py` |
| `POST /teleop/frame` | Drive via brain | `{image_base64, media_type}`, primed once before `/mission/start`, then (3.90 E) on its own timer, `startFramePush()`, at `state.streamFps` (Settings: 2 / 4 / 8, pref `vp_stream_fps`, default 4) apart from the 500 ms status poll: one upload in flight, a tick that finds it still going skips its frame (newest wins, never a queue). Stops with Stop, the run's epoch, or the mission's end. The HUD's `FPS` row: delivered rate / set rate, ticks skipped, and the share of frames the brain never perceived (`tier.stats.frames_skipped`) |

**Calls to the brain** (`state.brainUrl`; the brain's own secret via
`brainAuthHeaders()`):

| Route | Used by | Notes |
|---|---|---|
| `GET /health` | connect, recording pre-check (`recording_allowed`; and before a Drive-via-brain walk with Record on, `records_streams`, 3.90 E), tier availability (`perception_available`), the survey hint's call cap (`room_label_max_calls`, 3.70 S5: null = no cap, absent = an older brain) | |
| `POST /mission/start` | Remote brain Start | A 409 `battery_low: ...` (3.137) is worded by `batteryStartWords()`: `mission.batteryLow`, or `mission.batteryCheck` for a low reading being read again at rest (Engineer mode: the brain's reason; Drive via brain's start error too). Find: `{target_object, room_hint?, request?, fault, policy, model_id?, prompt_variant?}` -- since 3.176.C the first three are the parse's reading shown under the box (`findStartFields()`): `request` (the sentence) and `room_hint` only when the reading differs from the words typed, so a plain target sends the body sent before 3.176.C, its typed case kept; an empty box or a null target sends nothing (Start off). The model fields are sent only for `vision` or `tiered`, and only when picked. Survey (3.70 S5): `{job: "survey", policy: "explore"}`, no target, no drill. |
| `POST /mission/start` | Drive via brain | `{target_object, policy: state.drivePolicy, model_id, prompt_variant}`, plus (3.90 E) `frame_vote` ("Combine frames", pref `vp_frame_vote`, sent only for `tiered` and when not off; the HUD's `VOTE` row shows `tier.stats.vote`) and `record_walk` when Record this walk is on: the brain records the stream itself (`control/stream_recorder.py`) and the page posts no `/recording/frame`; `status.recording` drives the saved count |
| `GET /mission/status` | panel poll (`BRAIN_POLL_MS`); the idle liveness ping (`BRAIN_LIVENESS_MS`, 3.132 F1: a running answer starts the panel poll, except while this page starts or stops a mission or walks Drive via brain; a 401 there is not a lost brain and is said nowhere, a known limit); the first-run card's check of the access code; each Drive-via-brain tick; the ended mission's report poll (`REPORT_POLLS`); the late-check watcher | `status.survey` draws the Rooms named row (`renderSurveyRow()`, 3.70 S5): the rooms named, the calls against the cap, then a note -- since 3.127 `source_error` (a source that refused for good) reads "room naming stopped: <reason>", its first `SOURCE_ERROR_CHARS` (100) characters (by code point) as text, in `alert`; `no_source` alone "nothing can name rooms here" (`alert`); `capped` (`warn`). `tests/test_ui_hold_labels.py`. `status.tier.stats.local_vlm` (3.152) draws the Local VLM row (`renderLocalVlm()`, only while the mission runs -- an ended one's state is stale; Engineer mode: `up` in `safe`, `down since` a time with its probe count in `warn`, `unwatched`, `off`; a status without it is a dash) and, in operator mode while a mission runs with it `down`, `#mission-local-down` under the mission card (`card.localDown`, plain words; hidden when the brain is lost). `tests/test_ui_local_vlm.py`. `status.return` and `status.charge` (3.156.E, D6) draw the trip home (`renderReturn()`, from `renderBrainStatus()`; `returnView()` decides): a `charging` charge while the mission runs wins (`return.charging`, the volts and `resume_v`); else a `return` in `RETURN_STATES` (`returning`, `docked`, `failed`, `cancelled`, `skipped`). Operator mode: `#mission-return` under the card (`data-state` the state, coloured from `ui.css`'s accent tokens in `twin.css`), the reason in plain words by `returnWhyKey()` -- the reason's head before any `:`, any `nav2_*` as `nav2`, an unknown one `other` (`return.why.*`). Engineer mode: the Return row `#brain-tel-return`, `<state>: <raw reason> · dock: <status.dock.source>` (`saved_map` / `start`), docked in `safe`, failed in `warn`. No return (none yet, a resumed mission, whose `return` the runner clears) is a hidden line and a dash; the brain lost hides both (`renderMissionCard()` calls `renderReturn(null)`, review). `tests/test_ui_dock.py`; screenshots `docs/evaluations/twin-3.156e-*.png`. `status.room_prior` (3.190.D; present only with `find_prior_source` on) draws the likeliest room for a find's target (`renderRoomPrior()`, from `renderBrainStatus()`; `roomPriorView()` decides), operator mode only: `#mission-prior` under the card, `data-source` the source. A `cloud`, `cache` or `shipped` prior that `acts` names its highest type -- two only on an exact tie (`prior.both`), in the types' order (kitchen, living room, bedroom, bathroom), since the goal choice weighs the rates with distance and promises no order past the top -- in `prior.<source>`, a likelihood and never a promised order (3.190.D's live find: the kitchen top, the first goal a dining-room frontier); the same words once the mission has ended; a flat one (`prior_is_informative`'s rule, mirrored: top < 2 x max(lowest, 0.01)) says no room stands out (`prior.flat`, `data-source="flat"`; `prior.flatDone` and `prior.noneDone`, the past tense, once the mission has ended). A `none` says why in plain words by `priorWhyKey()`: no room-label layer (`layer`), no service, unreachable, timeout, `http <code>`, `error:` or a target cooled after a failure (its cause's words; a cause of "cache not written" reads `other`), a reply that is not a prior or was cut (`reply`), anything else (`other`). Hidden: no `room_prior` (the key off), a job other than find, a cause the person cannot act on (`PRIOR_QUIET`: not a find, no explore search, another goal policy, no target), a prior that does not `act`, and the brain lost (`renderRoomPrior(null)`). Read from status only: the line costs no request. `tests/test_ui_room_prior.py`; live screenshots `evaluations/room-prior-3190/live/twin-3190d-*.png`. 3.105.B: a running mission whose `status.explore.goal_refused` is `nav2_starting` (its last goal held on nav2's start) and an ended one whose `end_code` is `nav2_stuck` are named by `navText()` / `navHeld()` / `navStuck()`, never ROS DOWN: the Mission row reads `state.navStarting` / `state.nav2Stuck` in `warn` (Engineer: "nav2 starting -- goals held", "failed -- nav2 stuck"), the mission card `card.navStarting` / `state.nav2Stuck` (`data-state` `warn`; operator words say navigation, not nav2); a status without the fields reads as before. `tests/test_ui_nav2_stuck.py`; screenshots `evaluations/nav2-gate-3105/3105b-*.png`. Reshaped by `missionStatusToRobotResult()` for the Guide overlay. An ended `exhausted`, `out_of_budget` or `cancelled` status becomes `{action: null, endState, endText, reasoning}` (the end state's words and where it looked) -- never the error branch's `ERR LINK` -- with an `STA` row (`#robot-tel-end`: EXHAUSTED and OUT OF BUDGET in `v-warn`, CANCELLED uncoloured) and `RMS`/`MAP` rows (rooms entered, floor mapped in m²; the report's `coverage` share is never shown: the architecture spec's "Where it looked" decision has why, 3.70 E4/E5 the numbers) (3.70 E6). An `arrived_unconfirmed` status becomes `{action: null, unconfirmed: true, reasoning}`, not an error (3.53); `action: null` keeps a recorded walk's frame scored like an error frame. After that ending -- or on connecting to a brain whose last mission ended that way -- `watchLateConfirmation()` polls every `LATE_POLL_MS` (one request in flight at a time) until `late_confirmation` is final -- redrawing the Cloud row on every poll (3.56 follow-up: nothing else reads status once the mission ends) -- then redraws the panel (and the Guide HUD under Drive via brain) and shows one toast. A second null `late_confirmation` means the check is off and ends the watch; `LATE_MAX_ERRORS` (5) failed polls in a row end it too. A new mission -- from the panel or from Drive via brain -- stops it, and a watch token makes an answer that was in flight across the stop draw nothing. A Drive-via-brain start the brain refuses resumes it -- only if a watch was running when the start began -- from a fresh status (`resumeLateConfirmation()`, tied to the watch token so a newer start makes that answer stale; a resume still in flight counts as watching, so the next refused start takes it over; anything that stops the watch clears that claim), since the brain keeps the check: a verdict that landed while the start was out is shown at once (`showLateVerdict()`, which never toasts the same verdict twice), a waiting one is watched |
| `POST /mission/request/parse` | the Find box (3.176.C), `web-twin/js/request.js` | `{text}`, `PARSE_DEBOUNCE_MS` (250 ms) after the last keystroke in `#brain-target`, on connecting, and on switching back to Find; never for a survey. Each read is numbered and only the newest text's answer is drawn; Start is off from a keystroke until that text's answer is drawn. `#find-reading` shows the target, the room (with `#btn-find-drop-room`, "Search everywhere", which drops it from the start), the colours and size, and the words read past (`unused`); Engineer mode words it by field name and adds `names_read`. Only FastAPI's own 404 (`detail` "Not Found") is a brain built before 3.176.B: the line says so and Start sends the words as typed. No answer, a tunnel's 404 page, a reply that is not a reading or another error keeps Start off with the reason, and is read again `PARSE_RETRY_MS` (3 s) later, at most `PARSE_RETRIES` (3) times, and on the next edit, connect or switch back to Find. No read is sent without a connected brain. `room_hint` is sent only for `explore` and `tiered` (`findRoomUsed()`: only a search that explores reads one; `tiered` does when the brain's `tier_search` is `explore`, which the page cannot see, so the brain's status says); for the others the line says the room is not used. "Search everywhere" holds across a re-read of the same words. While a find runs that this page did not start (the API), the field shows its target from `/mission/status` (`showRunningTarget()`, 3.201): never while the field has focus, never once a person has typed in it since this page last started a mission (`brainTargetTyped`), never for a find this page started (`brainRunIsOurs`, cleared when the poll sees no mission; the field may hold the sentence), never for a survey. `tests/test_ui_target_field.py`. The recent-targets history keeps the thing (`target_object`), not the sentence: the Guide's boxes share it and read no sentences. Rules on the brain, no model, no paid call, nothing moves. `tests/test_ui_request.py`; screenshots `docs/evaluations/twin-3.176c-*.png` |
| `POST /mission/start`, both rows above (3.399.R) | either Start | plus `stop_mark` and `own_stops` when the page holds a mark and the brain's `/health` said `stop_mark: true` (`postStart()`) |
| `POST /mission/stop` | Stop; Drive via brain's Close; a start taken after a STOP (3.399.Q, `stopLateStart()`) | the last two go to the autopilot that took the start, not the page's current one, and once more with the tap's code after a 401 (3.399.T, `stopStartsSearch()`) |
| `POST /mission/explore/pick` | a tap on a numbered goal while explore asks (3.88 A) | `{choice, candidate}`. While `status.explore.ask` is open (`setBrainAsk()`, from the panel poll; cleared when the poll stops) `drawAsk()` draws its candidates on the map in `--map-ask` -- numbered, the brain's own pick first and ringed bold, a view gap ringed dashed -- and the readout says "explore asks" with the seconds to the rule's pick. `onMapTap()` then sends only this: a tap within a candidate's circle is a pick, any other tap a toast and nothing sent -- never `POST /world/goal`, which outranks the brain and would be a takeover (the user, 2026-10-20). A 409 (the choice ended) is a warning toast. The Remote brain panel's "Ask me at each goal" switch (`#brain-ask`, Engineer mode's (`eng-only`), shown for `policy: explore` -- now an option of the policy picker -- and a survey) adds `explore_ask: true` to the start. `tests/test_ui_goal_tap.py` |
| `GET /mission/rooms`, `POST /mission/rooms/names` | "Name rooms" under the Drive map (3.160) | Shown on a SLAM map with the brain connected (`updateRoomsButton()`). `GET /mission/rooms` answers the map's room cut (`cut`, per cell), the stored rooms that own cells (`owner`, per cell), one row per room (`key` `s<n>` a person's stored room, `c<n>` an unnamed cut room, its centre, `suggestion` from the current or last mission's labels) and the stored rooms a re-map left `unplaced`; `closed` says why nothing can be named ("Survey first" with no saved map). `renderRooms()` lists the rows: a name is typed into its row (Enter saves: 2 taps), a suggestion is one tap; Join... then the other room (its row or the map), Split... then a drag across it on the map (`roomsSplitStart/Move/End`, `#world-map.splitting` stops page scrolling), Place it for an unplaced room; a mode that needs the map scrolls it into view (`roomsMode()`). `drawRooms()` outlines the rooms in `--accent-primary`, tints the selected one, and labels each at its centre. `cut` and `owner` arrive run-length coded (`roomsUnrun()`). Every edit is `POST /mission/rooms/names {frame_id, cut_hash, rev, op, room, other?, name?, line?, index?}`: the cut and the names' revision the person saw, so the map's own version moving while the robot drives refuses nothing, and an edit from a second phone on an older list does (409, a warning toast, the rooms reloaded). When the map's version moves the editor fetches the rooms again (at most every 5 s, never mid-edit); an edit tapped while one is saving is a toast, not lost silently. While the editor is open a map tap is about rooms only, never a goal. Names live on the robot's disk; nothing here uploads them, but a board's backup (3.380) copies them, so the panel's line says both (3.399.L). `tests/test_ui_room_names.py` |
| `GET /mission/nogo`, `POST /mission/nogo`, the robot's `GET /world/nogo`; `POST /world/goal`'s `no_go_zone` | "No-go zones" under the Drive map (3.161 D6) | Offered on a SLAM map with the brain connected (`updateNogoButton()`, which also reloads the zones at most every 10 s, never mid-drag or mid-edit). The zones are drawn whenever the robot is on a saved map, in `--map-nogo` (filled at half strength, outlined), before the goal, the asks and the pose so the robot's own marks lie over them; a zone the robot server's `GET /world/nogo` lists under `bridge.suspended` is drawn faint and dashed and the panel says it is paused. A zone in the brain's `dock_conflicts` (3.161.B part 2: it covers the robot's dock, so it is not in force) is drawn the same way and `#nogo-dock` says so ("A zone covers the robot's dock, so the robot ignores it. Delete it, or draw it clear of the dock."); an add the brain refuses for covering the dock is the 409 toast with the brain's words (`nogo_store.DOCK_REFUSED`). The panel: Draw (a drag on the map draws a rectangle, saved as the drag ends: `POST /mission/nogo {frame_id, rev, op: "add", zone: {x0, y0, x1, y1}}`), Wall (a drag draws a line: `{op: "add", line: [[x, y], [x, y]]}`, which the brain makes 0.10 m wide), Done; a tap on a zone picks it and "Delete zone" removes it (`{op: "delete", zone_id}`). Draw is Draw, drag (saved at its end), Done; delete is the zone, Delete (2). A shape under 0.20 m a side (a line under 0.20 m) is a toast and sends nothing; an edit tapped while one is saving is a toast. `closed` ("Survey first: zones are kept with the saved map.") with no saved map hides the tools. While the panel is open a map tap is about zones only, never a goal; a drag in a mode sets `#world-map.drawing` (no page scroll). A person's goal tap refused `no_go_zone` is worded `goal.noGo` ("That's in or too close to a no-go zone -- the robot won't go there on its own."; 3.199 refuses a goal within 0.125 m of a zone's edge as well as inside it, and 3.201 reworded it to say both). 3.243: **Stairs** draws a rectangle like Draw, sent with `kind: "stairs"` (toast `nogo.stairsSaved`), and a stairs zone is drawn in `--map-stairs` (orange, `web-shared/ui.css`), filled at 0.35 and hatched, never dashed: a bridge suspension (`nogoPausedIds()`) and the paused line leave stairs out, because the robot server still refuses motion into one. `#stairs-state`, under the map and outside the panel, is fed by `renderWatchdog()`'s `/health` poll (every tab, no brain needed): `/health`'s `stairs.state` `no_pose`, `not_current`, `stale`, `lost` or `unplaced`, or `damaged`, shows `stairs.state.<state>` in plain words, and a failed poll after stairs were seen shows `stairs.state.unknown`; `armed` and `none` hide it (`tests/test_ui_stairs.py`, screenshots `docs/evaluations/twin-3.243-*.png`). Zones live on the robot's disk; nothing here uploads them, but a board's backup (3.380) copies them. Buttons are shown and hidden by `style.display` (a button's own display rule beats `[hidden]`). `tests/test_ui_no_go.py`; screenshots `docs/evaluations/twin-3.161-*.png` |
| `GET /schedules`, `PUT /schedules` | Settings' Schedules and Home's `#mission-schedule` (3.163.B), operator mode too | `loadSchedules()` on connect and at most every 20 s from the brain poll; a 404 (an older brain) hides the panel, and so does a 200 the renders cannot read (`schedShaped()`: a `schedules` list of rows with `days` and `at`, a `next` with `at` and `in_s`, `runs`/`waiting` lists; 3.314: such an answer was kept, and the render threw inside the mission card on every brain poll); once a list is shown, such a reload keeps it and says the load failed, and a save answered so keeps it and says the save failed. The master switch is one tap (`#sched-master`, `aria-pressed`); Add opens `#sched-form` (Find or Check the house, the target for a find, a time defaulting to 9:00, the days defaulting to every day); the first schedule saved turns schedules on; each row says its last end or what it waits on, in `sched.why.*` words; `#sched-not-here` when `allowed` is false. Home's line: "Schedules are off.", the last run's skip in plain words, or the next run from `next.in_s`. `tests/test_ui_schedule.py` |
| `GET /mission/reports`, `GET /mission/reports/{id}`, `GET /mission/reports/{id}/found.jpg` and `/thumbs/{n}.jpg`, `DELETE /mission/reports/{id}` | "What it saw" on Home, under the mission card (3.162) | Read when a mission ends (`loadSaw()`, keyed by `sawKey()`; asked again at most every 3 s for 2 min until the newest report is this mission's, `sawMatches()`; numbered requests, the newest wins). The newest report's judged frame shows on the card (`#saw-found`; one tap opens `#saw-viewer` with its box drawn from `found.box`, fractions of the image, and says whether it was confirmed); "What it saw (n)" lists each placed thing with its thumbnail and room (`openSawList()`; a tap opens its picture); "Delete these pictures" takes two taps within 4 s. Images are fetched with the brain's secret (`brainAuthHeaders`) and shown as blob URLs, revoked when the report changes. A brain without these routes (404) leaves the section hidden. The store behind them is `brain/what_i_saw.py`; the routes' wiring into `control/brain_server.py` and the end-of-mission hook are 3.162.C. `tests/test_ui_what_i_saw.py` |
| `GET /mission/status`'s `debrief`, `GET /mission/reports/{id}`'s `debrief` and `/mission/reports/{id}/debrief/{n}.jpg` | "How the search went" on Home, under the search box and closed (3.359; 3.399.E), `web-twin/js/debrief.js` | `renderDebrief()` from `renderMissionCard()`: the ended status's `debrief`; hidden while a mission runs or with none (a brain restarted since reads idle; the saved copy is the report route's, not drawn here yet). Redrawn only when the debrief's id and headline or the voice change (`state.debriefKey`). `debriefView(d, t, esc, engineer)` makes the four tiles, the lines (peak or "sim ground truth", funnel, first glimpse, cloud checks by trigger in plain words -- `debrief.trigger.*`, the name in Engineer mode -- agreement, a survey's rooms, 90% time and things) and the details (closest calls, the last 12 ledger rows, the time bar, `curveSvg`'s coverage line, notes); server text only through `escapeHtml` or `t`'s placeholders. `#debrief-toggle` opens `#debrief-more` and fetches the cited frames with the brain's secret (`sawImage`), each shown once it loads. Bar colours are `ui.css` tokens. `tests/test_ui_debrief_3359.py` |
| `GET /brain/metrics` | "Board health" on Home, under the mission card, Engineer mode only (3.366.D, the user 2026-12-09), `web-twin/js/board_health.js` | `pollBoardHealth()` on a 500 ms timer asks while a brain is connected, Engineer mode is on and the page is visible: every `BOARD_MISSION_MS` (2 s) while a mission or survey runs, `BOARD_IDLE_MS` (10 s) otherwise, at once when a mission starts (`boardHealthSoon()`), one request at a time; a 404 (a brain without the route) hides the card and waits `BOARD_MISSING_MS` (60 s). `boardHealthView(m, t, esc)` makes the summary (the warmest zone, `VDD_IN`, memory available, the run's high; `STALE n s` first when `stale`) and the groups (temperatures, power, CPU/GPU/fan, memory, services, robot, brain and mission, other) of rows: the metric, now, and low-to-high spans for the mission or survey (only while one runs) and today. A `<details>` element, closed by default; `data-state` `none` / `stale` / `live`. Server text only through `escapeHtml` or `t`'s placeholders. `tests/test_ui_board_health_3366.py` |
| `GET /mission/last-seen?name=`, and the answer's `/mission/reports/{id}/thumbs/{n}.jpg` | "Where did you last see it?" under the Find box on Home (3.175.C), `web-twin/js/last_seen.js` | `#btn-last-seen` shows for a find with a brain connected and no mission running; a tap asks for the Find box's target: the reading's `target` once it is of the words in the box, the words as typed from a brain that reads no sentences ("old") or when the read failed ("error"), which the brain asks as given and, not seen, by the sentence's target (3.175.G); while the read is pending, or names no single thing, the button is off. Each ask is numbered and only the newest is drawn; an edit of the box, a mission starting and another brain each clear the answer. `#last-seen` words it plainly ("Last seen: <name>, in <room>, <ago>."; the report's room, else the head row's; one in label form (lower case, underscores: a mission's label) reads "the living room", anything else (3.160's person-given name) as given; doubtful, not seen and no memory each in their words; Engineer mode adds `status`, `source`, `frame_id`, the place and the report's id) with the thumbnail fetched with the brain's secret as a blob URL (revoked when it changes). "Go check" (`#btn-last-seen-go`) is an ordinary find for the answered `name` (the brain's reading of the words) through Start's own path (`startBrainMissionWith`): `{target_object: name, fault, policy}`, the body Start sends for that name typed alone (no `room_hint` or `request`). It is off, and its handler refuses, whenever `startBlocked()` turns Start off (3.399.B). Only FastAPI's own 404 (`detail` "Not Found") is a brain built before 3.175.C ("needs an update", no toast); any other failure says so and may be asked again. Read-only on the brain: nothing moves. `tests/test_ui_last_seen.py`; screenshots `docs/evaluations/twin-3.175c-*.png` |
| `GET /mission/reading?have=<picture_id>` | "What the robot read" under Drive's camera frame (3.275), `web-twin/js/reading.js`, `#reading` | Polled every 2 s while the Drive tab shows, the page is visible and a brain is connected, and at once on opening Drive; each poll numbered, only the newest drawn. Says plainly "Not analysing" with its reason (no brain connected: no request is made; no mission: `state` none), "first frame not read yet", an old brain (FastAPI's own 404), or an error. A reading shows its age and words (what read it, the candidates with P, the floor camera's boxes, the hazards steered around, what the policy said and did; Engineer adds detector confidence, box, seq and step); past the brain's `stale` it is dimmed and says "Out of date"; an ended mission's last reading says so. The thumbnail comes in the same answer (`image_jpeg_base64`, drawn as a data URL), so words and picture are never of two frames; the page names the picture it holds in `have` and it is not sent again. A poll with no answer in 8 s is aborted and is an error: the words and picture are dropped, and the next tick asks again; an answer not refreshed for 8 s (the tab or page was away) is dropped before asking again, at once on the page becoming visible; a poll still out at that moment is aborted and the panel says it could not get the reading; connecting to or losing a brain aborts and clears. A frame whose analysis was unavailable says "Couldn't check this picture" (the reason in Engineer mode); a detection with no candidate list (plain explore's sight) says the label and P. `tests/test_ui_reading.py`; screenshots `evaluations/readout-3275/` |
| `POST /recording/frame`, `POST /recording/finish` | Record this walk, except under Drive via brain (3.90 E: the brain records the stream) | Schemas in the recordings engineering spec |

`brainGone(e)` counts only no-response and 502/503/504 as "lost". Any
other status means a brain answered.

**Calls to the vision service** (`cfg-url`, via
`deriveServiceUrl(url, route)`, which strips a pasted `/analyze`,
`/describe`, `/navigate` or `/guidance` suffix):

| Route | Used by |
|---|---|
| `POST /navigate` | Robot view. Body `{image_base64, media_type, target_object, model_id?, prompt_variant?}`. |
| `POST /guidance` | Guide me |
| `GET /navigate/models` | the model and prompt pickers; the prompt picker hides when only one wording is offered |
| `GET /health` | Settings connection check, plus a same-origin comparison. `isVisionHealth()` (3.398) wants `env_label` and none of `mode`, `robot_url`, `recording_dir`, `identity`, which mark the robot's, the brain's and the walks service's answers |

The page also fetches a relative `GET <page dir>/health` for the
environment banner (`env_label`). Deployed, that is the vision service's
`/health`, which returns `env_label` since 3.64.

**Same origin is a robot only when it says so (3.203).** `robot/server.py`
serves `index.html` with `<meta name="picar-robot-origin">` injected; the
prefill section sets `#cfg-server-url` to `location.origin` only when that
marker exists. A static host has none, so a first-run page connects, and
polls `/frame` and `/battery`, nothing. Pinned by
`tests/test_ui_first_run_polls.py`.

**One Connect (3.398).** `connectAll()` is Settings' Connect, the first-run
card's, and the load's. It runs `connect()` and `connectBrain()` together,
waits up to `BRAIN_ANSWER_MS` for the brain, and tells both results in one
toast; a brain already connected at the same address and code is left alone.
- `followRobot()` fills the brain's address and code from the robot's while
  they are automatic: the address while empty or equal to `brainAutoUrl`
  (`vp_brain_url_auto`; `""` once a person or a setup link set one), the code
  while empty or `brainCodeAuto` (`vp_brain_code_auto`). An address or code
  saved before 3.398 counts as automatic only if it is exactly the guess or
  the robot's code.
- `mayCarryCode(from, to)`: the same hostname, and never `https` to `http`.
  `codeHome` keeps the address each code belongs to; `dropMovedCode()` clears
  one whose address moved, on the field's change and again before a request.
  `tidyAddress()` adds a missing scheme: without it `fetch()` reads the
  address as a path on the page's own server. `http://` only for a host
  `isNearbyHost()` knows (loopback, private-range and link-local IPs, `.local`,
  a name with no dot, as `URL` reads them); `https://` for the rest, port or
  not.
- **An autopilot that shuts down mid-search (3.399.V).** It ends its search
  first, and a status it is serving then carries that end: `cancelled`,
  `cancelled_by: "stop"` as for a person's Stop, and `end_via:
  "loop_cancelled"`. `endedByShutdown()` reads `end_via`, so the card, the toast
  (`state.cancelledShutdown`) and the dock line under the card
  (`return.why.shutdown`) say the autopilot shut down. With no such read the page finds the
  autopilot lost, and the card says so (`lostView()`).
- **Which shutdown, and on the way back (3.399.X).** `shutdownOf(via, words)`
  names the one that shut down: `loop_cancelled` is the autopilot, and "server-shutdown
  pressed Stop" in the autopilot's words is the robot server
  (`state.cancelledRobotShutdown`, `return.why.robotShutdown`), which an older
  autopilot quotes too. "... pressed Stop on the search" is a person's tap that the
  shutdown wrote its name over, and stays theirs. `returnWhy()` reads `return.via` for a trip home that a
  Stop ended: its `reason` is "stop" for a person's and for a shutdown. An
  autopilot that sends no `via`, or one the page does not know, names nobody ("it was told to stop"). A charge
  that any stop ends leaves "Back on the dock.".
- **An answer that is cut off.** `brainApi()` counts a `GET` answered 200 as no
  answer when it breaks off (3.399.V), or when a proxy ends it cleanly and the
  body is empty or a JSON text that does not parse (3.399.X): a loss, not
  "nothing runs". A body that is not JSON at all is an answer.
- **Another autopilot's address (3.399.L).** An answer the last autopilot
  still owes lands after the change and must draw nothing. `connectBrain()`
  calls `letGoOfBrain()` when the address changes: it stops the panel poll
  and the late-check watch, retires the report poll, and frees the one-poll
  slot (`brainPollInFlight`), so a poll never answered does not hold up the
  next autopilot's. The liveness ping, Start and Stop keep the address they
  asked (`asked`) and change no search or connection state after a change; a
  Stop's outcome and a refused Start are still said, and a Start it took late
  is said as its own (`mission.startedElsewhere`). `pollBrainOnce()` waits for
  the robot's frame before it tells an ending, and tells none if the address
  changed or this page started another search meanwhile (`reportToken`). A search the last autopilot runs
  goes on unwatched by this page.
- **A Start that still waits (3.399.M).** `letGoOfBrain()` also counts the
  turn (`brainTurn`). `startBrainMissionWith()` keeps the count at the tap;
  `waitForPersonHold()` reads it at each poll, and it is read once more after
  `findPolicy()`, with no await between that check and the POST. A changed
  count cancels the Start (`mission.startCancelled`), also when the page has
  turned back since; a reconnect to the same address counts no turn.
- **Drive via brain's start (3.399.P).** `startGuidanceInner()` keeps three
  counts at the tap: `brainTurn`, `robotTurn` (`connect()` moves it when the
  robot's address changes, never on a reconnect to the same one) and
  `personStops`. It reads them after each wait (the camera, the robot's
  `/health`, the first frame, the brain's `/health`), with no await between
  the last read and the POST. A changed count cancels the start: the camera
  and the full screen go back through `stopGuidance()`, the page says
  `mission.startCancelled`, and no `/mission/start` or `/mission/stop` goes
  out. The cancel comes when the wait it is in ends. Plain Robot view and
  Guide me do not read the counts.
- **Home's button after a turn (3.399.P).** `letGoOfBrain()` frees Home's
  button and drops what a Start or Stop still out had claimed
  (`brainStartStopBusy`, `startWaiting`, `findStarting`, `brainStartOut`).
  Each Start and Stop ends through `freeHomeButton(turn)`, which does nothing
  after a turn, so a late answer leaves the next autopilot's button and its
  Start alone, also when the page has turned back since. The answer is still
  said, and a Start taken by the autopilot the page is back on is polled at once.
- **A start answered late (3.399.Q).** Home's Start and Drive via brain's both
  post through `postStart()`, which keeps the autopilot's address and code
  (`brainNow()`) and `personStops` as they were at the POST. When the start is
  taken and a STOP was tapped since, `stopLateStart()` sends that autopilot a
  `/mission/stop`, wherever the page has turned since, and no search is shown.
  If that autopilot took a later start from this page (`lastTaken`), it reads the
  status first, for `LATE_STATUS_WAIT_MS` (500 ms) at most, and sends none while
  the later one's `mission_id` runs. A request to the start's autopilot carries
  the tap's code, or the present code if the page is still on that address
  (`brainAuthHeaders()`). The words
  promise STOP only while the page is on the robot it had at the start. A stop refused, or not answered in `LATE_STOP_WAIT_MS` (8 s),
  is said as `mission.lateStopFailed`, once. Where both servers keep the Stop
  mark, a start that meets the robot server after the STOP is refused there
  (3.399.R), so this stop is for the start that was taken before it.
  * Drive via brain checks again after the brain's `/health`, its last wait
    before the walk (`takenForNothing()`). Close while the start is out counts
    as a STOP. With another address and no STOP the walk does not begin and the
    page says `mission.startedElsewhere`; away and back goes on.
  * `stopGuidance()` sends its stop to `guidanceBrain`, the autopilot of that
    walk's start.
  * Each Start waits `START_ANSWER_MS` (65 s: twice the longest recorded
    cold model load, 31.1 s, 3.33; Home's since 3.399.T). Then it is given back
    with `mission.startNoAnswer` on its line (`startLines`: `#guide-start-error`,
    `#brain-start-error`). The request is not ended: a late yes changes only that
    line (`mission.startTakenLate`), or sends the stop if a STOP or Close was
    tapped.
- **The rest of a start's late answer (3.399.T).**
  * Drive via brain's start taken after only the robot's address changed
    (`robotMoved()`): the walk does not begin, that autopilot gets one stop, and
    the page says `mission.robotMoved` or `mission.robotMovedStopFailed`. An
    address changed and changed back goes on. Home's Start does not read it.
  * A start that ends in a network error, a 502, a 504 or a 503 with no reason
    may have been taken (`startLost()`), so the line says
    `mission.startNoAnswer`, also after a Close. The page sends no stop of its
    own then. A 503 with a reason is the autopilot's refusal.
  * `sayStartLost()` adds a toast when the line is not in sight. After a turn to
    another autopilot the words name the last one
    (`mission.startNoAnswerElsewhere`), and while the next one's Start is out
    Home's are a toast alone. A line still up is worded again when either address
    changes (`redrawStartLines()`), so it is true about what STOP reaches. Home's line goes at the next tap, or once the page
    shows that autopilot's search running (`updateBrainControls()`). Record's line
    goes then too, unless Record's own start or walk is under way.
  * A line whose words say "Tap STOP to stop the robot" brings the STOP bar up
    with it, though nothing is seen to move: `drawStartLine()`, the one place a
    start's words are written, notes it (`saysStop`), and `aLineSaysStop()`
    holds the bar while that line is up as written. A refusal's words and
    `mission.stopThere` say no such thing. A tap leaves the bar up: the start
    may still be taken. The line is scrolled clear of the bar (`twin.css`
    `scroll-margin-bottom`) when it is written, and when a redraw changes its
    words; a redraw in the same words, as each connect retry makes, moves
    nothing.
  * After Close with the start still out, Record's Start says
    `mission.waitAnswer` until the answer or the limit (`guidanceStartOut`).
  * A stop to a start's autopilot answered 401 goes there once more with the
    code of the tap (`tapCode`).
- **Which Stops a Start has seen (3.399.R).** The robot server's Stop mark is in
  the [safety engineering](../safety/ENGINEERING.md).
  * The page keeps one mark for the robot's address (`hearMark()`), from every
    `/health` it reads, each `/stop`'s answer and a refused start's. In one run
    it takes only a higher count. It takes another run's mark only from a
    request sent after it took the present one, so a late answer of an earlier
    run changes nothing. A `/health` with no mark drops it.
  * Each tap on a Stop has one ID (`stopTap()`), also when it sends two
    requests: the second `/stop` behind a held drive carries it too. Home's
    Stop, and Record's Stop and Close, also send the robot's `/stop`
    (`stopRobotToo()`), at once and beside `/mission/stop`. Neither waits for the
    other. They try the robot also with its link marked down, which one failed
    connect does. The page's own calls of `stopBrainMission()` and
    `stopGuidance()` send the robot nothing.
  * On Record that is a tap of a walk that the autopilot drives, or is about to:
    from the Start's tap with Drive via brain on (`walkStartsVia`), so also while
    the camera still loads, when nothing is asked of the autopilot.
  * The STOP bar tells the robot whenever it is up and a robot address is set
    (session management's M97): with the link up through `manualAction("STOP")`,
    with it marked down by the same `stopRobotToo()`, with `x-stop-ends: search`
    only if the tap also asks the autopilot.
  * Every Stop control says how its tap went through one function, `sayStop()`,
    whatever the link is marked (M101). It says one thing about both servers. The
    order: the robot's failure (`drive.stopLost`, `stop.refused`), or
    `stop.noAnswer` after `STOP_SAY_MS` (3 s); else the autopilot's own failure,
    which `stopBrainMission()` and `stopGuidance()` say. A failure of the robot's
    part waits that long at most for the autopilot's.
  * If both failed by then (M104), the autopilot's own message goes, and the robot's
    ends with it (`stop.autopilotFailed`), so what to do is the robot's part: switch
    it off. If a silent robot then takes the Stop, the autopilot's own message comes
    back beside `stop.answeredLate`. An autopilot that fails later than that,
    while the robot's message shows, is joined in the same way (3.399.U), so "hasn't
    answered" does not stand beside its failure. Once the message has gone, or a later
    tap has asked the autopilot again, the autopilot's own stands as it is, and the
    message is not changed. Words joined that late, whose message has gone, do not come
    back when the robot takes the Stop; a late refusal says both again. Once a later tap has asked the autopilot
    again (`tap.search`), a failure of the first tap's autopilot part from before its message is neither joined nor said
    again, but for one case: the robot takes the first Stop while the message still shows and every later
    tap's autopilot part is out. The autopilot's own words then come back until one of those is answered. While every later tap's autopilot part is out, the first tap's message ends
    with `stop.autopilotToo`; at the first answer to one of those
    taps its words change in place, and it speaks of the robot alone. A STOP on Drive asks only the robot, so it changes none of this.
  * "Stopped, and so is the robot" (`mission.stopped`) waits for the robot's
    answer. Where the robot was not asked, or a late start is stopped again and
    the robot answered no Stop since, it is `mission.searchStopped`.
  * The words only report. The request is left to run, so a late one still stops
    and counts. Its answer takes "no answer" away. `stop.answeredLate` follows with
    no autopilot asked, or one whose own failure was said, else the words of a prompt
    answer. A late refusal replaces
    them with `stop.refused`. A request lost after that says nothing new. A 502, 503
    or 504 is a tunnel's, so it is a Stop that was lost, not one the robot refused.
  * An autopilot that is silent for `STOP_SAY_MS` over a robot that answered is said
    too (`stop.autopilotSilent`; `stop.autopilotSilentAlone` with no robot address).
    Over a robot that failed or is silent, the robot's message ends with the
    autopilot's part: `mission.searchStopped`, or `stop.autopilotToo` until it
    answers. Not on a walk whose autopilot answered in time: the walk's own line is
    that part. If the robot takes the Stop first, the words are those
    of a silent autopilot over a robot that answered.
  * `stop.nothingReached` is for a page that could ask nothing, or whose robot
    failed with its link marked down, no autopilot connected and none asked.
  * `startTap()` copies the mark and the IDs before the Start's first wait: Home's
    Start and "Go check" (`startBrainMissionWith()`), and Drive via brain's.
  * The Start then waits for the answers to those Stops (`ownStopsAnswered()`),
    `OWN_STOP_WAIT_MS` (4 s) from the tap at most, and is canceled with
    `mission.stopNotHeard` after that. A failed request counts as answered. Home's
    button says `mission.waitStop` meanwhile, and its tap cancels. A request that
    hangs holds up each Start until the browser ends it, or a reload.
  * A refusal is worded by its `refused` (`mission.refused.*`,
    `startRefusedWords()`). A page with no robot address holds no mark, so its
    `no_mark` asks for that address (`mission.refused.no_robot`). The page takes the mark in it and reads `/health` at
    once, so the next tap goes.
  * An older brain takes no mark. Under a person's Stop on a robot that keeps
    marks no start could go, so the page asks that brain's `/health` once more
    and then says `mission.autopilotOld`, with nothing sent
    (`autopilotTooOld()`, 3 s at most for that read). A 422 to a Start that
    carried the mark may mean an autopilot put back to an older version, so the
    page reads its `/health` again. The next tap then goes without the mark.
  * A Close latches nothing once the page has read that the walk's search ended
    (`walkSearchOver`), from that walk's own autopilot and no other. Tapped after
    the end and before that read, it still sends the robot's `/stop` and latches,
    so schedules wait for the next Start. Asking first would delay a real Stop.
    Record's Stop always sends it: only Close is also the way out of the screen.
  * Known limit: with the page and the autopilot set to two different robots,
    every Start is refused as `restarted`, and Home's Stop stops the page's robot
    beside the autopilot's search, as the STOP bar does. The page cannot tell
    another robot from the same one at a new address, and a Stop too many is the
    safe side. Record's Stop and Close do the same.
- **A tap meant as a Stop starts nothing (3.399.AA).** A press that began within
  `STOP_MEANT_MS` (2,000 ms) of a Stop's end is that Stop. The rule only ever turns a
  start into a Stop. The one thing it drops is the repeats of a held key.
  * `web-twin/js/press.js` holds the rule with no page in it. `createPresses()` keeps each
    pointer's press, and the key's, from the window's own `pointerdown` or first
    `keydown` in the capture phase: a busy button takes no pointer. `of(click)` gives the
    press a click came from, once. A press ends with its click (a held key's at its
    `keyup`), a `pointercancel`, a hidden page, or 1,000 ms after it lifted. An event time
    that is missing, 0 or later than the page's clock is replaced by the handler's.
    `createClock()` counts from when a Stop went, or from when a hidden page shows again.
  * Two clocks. `searchClock` starts when Home's or Record's button goes from Stop,
    "Stopping..." or "Waiting..." to anything else (`homeShows()`,
    `updateGuidanceButton()`), and when Close goes. Home's Start, "Go check", Record's
    Start and "Got it, start" ask it (`takenAsStop()`). `barClock` starts each time the STOP bar
    goes, and holds in the place its button had (`meantForBar()`): two capture listeners
    at the window take the press there from whatever lies there now, the map included.
    The tabs, `#drive-controls` and any control that is a Stop are left alone, and
    so is a press from before the bar came up. While the camera view closes, the
    place is read before the bar moves (`barWasAt`).
  * A Stop that the autopilot did not take stands (`stand()`) for `TOAST_LONG_MS`, as
    long as the message about it: the button stays a Stop and the STOP bar stays, and
    both ask that autopilot again, also once contact with it is lost. A later Stop
    taken there ends it (`stopTaken`, by address), and so does another autopilot's
    address (`forgetStops()`), which ends the clocks too. A busy button keeps its words.
  * Such a press does what the Stop did (`was.stop`) and says so (`stop.wasHere`). After
    a "Waiting..." nothing is sent (`stop.waitOver`).
  * With the robot's answer in and the autopilot's Stop failed, the autopilot's own message is
    rewritten in place (`robotOnlyWords()`): `stop.robotOnly`, then
    `stop.robotOnlyEnded` once a status says that nothing runs.
- **A Stop goes on the press (3.399.AB).** `landOn(id, act)` calls a Stop control's `act`
  on its `pointerdown` (main button only) and its `touchstart`; `clickOn(id, act)` is its
  click. `act` returns "stop", "cancel" (Home's "Waiting...") or null: the control is no Stop
  now, and the click does what it does.
  * `press.acted` marks a press that has acted, and only once `fetch()` has returned for every request its
    Stop means to send (`stopsMeant`, counted by each function that sends a Stop, against `stopsHanded`). The window's
    click listener then drops that press's one click, wherever it lands, before 3.399.AA's rule. After a fault
    the press keeps `retry` instead: the Stop goes again as the finger lifts or the browser takes it for a scroll,
    and at the click if that fails too. A second finger has no click. If the half that went has ended the
    search by then, `was()` says what the Stop was, and all of it goes again.
  * A touch whose Stop dropped reads (`press.dropped`, 3.399.AD) has its default prevented, so it scrolls nothing and has no click. One that is to go again after a fault keeps both. Chromium
    frees no place for up to 100 ms after a touch that may still become a scroll, and the Stop waits for one.
  * `touchstart` is there for a finger that lands while another one scrolls the page: Chromium gives it no
    pointer events. press.js takes a `touchstart` and a `pointerdown` within `SAME_MS` and `SAME_PX` for one press, by the events' own times.
    A press known by its touch alone is kept under "t" and the touch's identifier.
  * A press that acted and ends in `pointercancel` was a scroll: `stop.slid` says it was a Stop.
  * Close acts on the press only over a Drive via brain walk, or one about to be; else at the click.
  * `holdEnd("stop")` marks the press of every finger still on a control that moves the robot or its camera (`[data-hold]`: the D-pad's arrows, look, tilt and the map;
    `presses.down()`), so that the click it may make as it lifts moves nothing.
  * The STOP bar is turned off after its Stops have gone, not before, so that a fault leaves it on.
- **A search that runs comes before a start that waits (3.399.AC).** `homeStop()` asks for a search or a
  standing Stop first, and then for `startWaiting`. `drawStartWait()` makes the button say Stop while a status
  shows a search under "Waiting...", and "Waiting..." again after it. Every person's Stop goes through `personStopped()`,
  which ends the wait at once (`endStartWait`) and not when `/health` answers. A start that ends
  while a Stop is out leaves "Stopping..." to that Stop (`homeStopOut`).
- **A Stop waits for no request of the page's own (3.399.AD).** Over HTTP/1.1 the browser keeps 6 connections to one
  address, and a seventh request waits for one of them. Two rules keep a place for the Stop.
  * *The cap.* At most `TAPS_OPEN` requests from taps are open to the robot: a turn, a move, a look, a tilt
    (`manualAction()`) and a map goal (`onMapTap()`). `taps.take(url)` gives a place or null, and a tap without one is
    never sent. The place is free once the answer is in, not once the frame is. It is counted by the robot's
    address, since the browser's places are: a reconnect to the same robot does not start at 0. A held press, a held look, the
    joystick and every zero are not under the cap.
  * *Given up.* A tap, or a held look's step, with no answer after `TAP_ANSWER_MS` ends its request
    (`answeredOrGivenUp()`), by the page's own timer, since an iPhone may never settle a request that was ended (3.232.B): its places in the browser and under the cap are free, and a Start waits for it no longer. The
    robot may have carried it out, so `sayNoAnswer()` never says "not sent": a toast, and `no_answer` in the log.
    Without it two taps on a dead link would shut the arrows until the browser gives up.
  * `tapNotSent()` says it for `TAP_NOTE_MS` in Drive's line, in the calm color, with one entry in the log
    (`over_cap`) and no toast. A map goal has a toast too: Drive's line is off the screen from the map. In `renderDriveNote()` lost contact comes before it. A refusal that stood there comes
    back after it, and a new one takes the line at once.
  * *The room.* Every request to either server goes through `net.send()` (`web-twin/js/net.js`), which counts what is open to
    each origin until its body is in. The vision service's calls have an address of their own and stay outside. A `/stop` or
    `/mission/stop` that is handed over with more than `STOP_ROOM` others open drops every read to that origin, after
    its own `fetch()` was called. A request that its caller ends counts no longer, whether the browser settles it or not. A fault in the counting cannot lose a Stop, and a fault at one read leaves the
    others dropped. `holdEnd()` makes the same room for the zero of a held press when it ends.
  * *A tap makes room too*, and a held look's step, if more than `TAP_ROOM` others are open (`ROOM_FOR`). Else it waits in the browser
    behind slow reads. A Stop would then free both at once on two connections, and the tap could reach the robot
    second and turn it.
  * A dropped read is asked again once every request that made room is answered, or `READ_AGAIN_MS` after the last, `READS_AGAIN` at
    a time. One that has no answer for `READ_AGAIN_MS` more makes way for the next. Its caller waits on and sees a slower read. The caller's own limit or abort ends it for good.
    The limits of `/battery` and of the watchdog's `/health` stand still while it waits (`waits`), so that a drop is never said as a silence of the robot's. If the
    status was told before the drop and the second one differs, the read fails.
  * `stopLateStart()`'s status read is never dropped (`keep`): it decides whether that Stop goes at all.
  * A held look's step waits for the step before it, also over two holds (`lookStep()`). A hold that ends before it sent one
    is said as not sent (`tap.lookWaits`). So 2 taps, 1 hold post or look step
    and 1 re-map can be open at a Stop. `/stop` is the fifth and `/mission/stop` the sixth.
  * For a test, a `picar:open-requests` event on the document is answered with the count (`detail.open`).
- **A held press's post waits for no slow read (3.399.AE).** The press posts `/wheels` every 250 ms and the robot stops 1 s
  after the last one (B3.1). Reads of 3 s once took all six places, and the post waited in the browser.
  * *One place stays free.* `net.js` hands a read to the browser only while fewer than `PLACES_FOR_READS` requests are open to
    its address, posts counted. Else it waits in the list where a dropped read waits (`askWaiting()`), first come, first
    served. A post never waits there, nor does a read with `keep`. The page cannot tell HTTP/1.1 from HTTP/2, so it does so over both.
  * *Its room.* A `/wheels` post makes room as a tap does (`ROOM_FOR`).
  * *The status poll* of `pollBrainOnce()` goes beside the five (`beside`) and counts for the others. While a press is held it
    waits for a place like the rest, and before them (`first`): the sixth place is the press's. `app.js` says which at each
    asking; `net.js` knows of no press.
  * *Three more reads* go beside them: the wheels' size (`holdGeometry()`), since a press posts nothing until it is in;
    `findPolicy()`'s `/world/goal`, whose 2 s are not for the list; and `driveViaBrainStep()`'s status, with the poll's rule
    (`statusPlace()`). `probeSurvey()` and `autopilotTooOld()` wait like any read, with their limits running: a known limit (M189).
  * *Who waits before whom:* the status poll, then `/health` and `/battery` as they came (`early`), then the rest as they came. A
    status poll that was dropped waits at the front, and no longer goes beside the five.
  * *A Stop comes first.* While its room is held no read goes: not one that waits, not a new one, not the poll. Only `keep` does.
  * *Requests that never end* could keep the reads out for good. If a read waited and none could go for `READS_STUCK_MS`, they go
    until fewer than `PLACES_FOR_READS` are open again. The time runs on when the read that waited is given up.
  * The limits of `/battery`, of the watchdog's `/health` and of every `apiGet()` stand still while they wait, for `LIMIT_STANDS_MS` at the
    most, and are whole again as the read goes. So a wait is no silence of the robot's, and lost contact is still said in time.
  * *A room made later* ends no Stop's hold: it is over once every request that made room is answered, or `READ_AGAIN_MS` after the last.
  * *One frame for a watched search.* `watchFrameOnce()` has one `/frame` out, with `DRIVE_FRAME_MS` to answer. A poll that
    finds one out wants another, which goes when that one is in. The poll that sees the ending asks for a frame of its own
    (`showWatchFrame()`): the one that is out may be from before it. A running search's poll waits for no frame, so a page that connects to one starts its poll at once.
- **After an ending (3.399.M).** Home's Start, and Drive via brain's since
  3.399.P, moves `reportToken` on only once it is taken, so a refused one leaves an ending that still waits for its frame to
  be told; an ending whose frame lands while a Start is out waits for that
  answer (`brainStartOut`, dropped at a change of address). The panel poll goes on after the telling (`brainLastLook`) until a
  status asked for since says that nothing runs: a search started elsewhere
  during the wait stays watched. An error in that last look ends the poll and
  is not said.
- `connectBrain()` also reads `/mission/status`, because the brain's `/health`
  is open and answers a wrong code; a 401 sets `state.brainRefused` and the
  liveness loop stops asking. The loop retries the last address tried, never
  a half-typed field. `brainConnectGen` drops an attempt a later one replaced.
- At load the brain is tried when one was saved, when a tap once tried the
  guess (`vp_brain_url_auto`), after a setup link naming a robot, and on a
  first run.
- `connect()` has the same guard (`connectGen`): a slow answer or failure for
  an address since replaced changes nothing. An autopilot that answers after
  the wait replaces the "didn't answer" toast (`correctNoBrainToast()`).
- `checkVision()` keeps its last answer in `visionCheck`; opening Record asks
  again, and its header says Ready only on that answer. A failed Connect on
  the first-run card raises no toast (the card's own line says it), and
  `showToast()` replaces a toast that has the same words.
- A page the robot serves (`robotServesThisPage()`) derives no vision URL and
  shows `#vision-cloud-note`. Pinned by `tests/test_ui_one_connect.py`.

**Magic-link query parameters:** `secret` (vision), `robotSecret`,
`brainSecret`, `visionUrl`, `serverUrl`, `brainUrl`. They are read once
at load by the prefill section. **A link that moves a service to another
origin without that service's own secret drops the secret saved for it**
(and says so in a warning toast); a link to the same origin keeps it.
Before 3.76 the saved secret stayed and the load-time auto-connect sent
it to whatever host the link named.

**Persisted preferences** (in `localStorage`): through `PREF` (`web-twin/js/prefs.js`),
`vp_server_url`, `vp_brain_url`, `vp_brain_url_auto` and
`vp_brain_code_auto` (3.398), `vp_cfg_server_secret` (robot secret),
`vp_vision_url`, `vp_cfg_secret` (vision secret), `vp_active_tab`,
`vp_guide_muted`, `vp_guide_onboarded`, `vp_guide_rotate_dismissed`,
`vp_debug_readouts`, `vp_record_walk`, `vp_drive_via_brain`,
`vp_drive_policy`, `vp_turn_step_deg`, `vp_navigate_model_id`,
`vp_navigate_prompt_variant`, `vp_brain_policy`, `vp_battery_poweroff` (3.137.B: the robot URL whose battery last read Power-off, or empty), `vp_stream_fps` and `vp_frame_vote` (3.90 E, Drive via brain), `vp_shutdown` (3.170: a shutdown under way, JSON). The secret keys in
`PREF` are also read and written by literal name, in the prefill section
and the Settings secret inputs; so is the brain secret
`vp_cfg_brain_secret`. Outside `PREF`: `guidanceMode` (`guide` or
`robot`, unprefixed, set by `setGuidanceMode()`), `vp_debug_log` and
`vp_target_history`. `PREF` reads and writes go through try/catch
helpers (`prefGet()` and its siblings); the prefill section's direct
writes sit inside its own try block.

**Default endpoints when no saved value exists:** robot = the page's
origin when the page is a robot's (the `picar-robot-origin` marker, 3.203), else empty. Vision = `:8080` on localhost, otherwise the page's host. Brain =
the page's host on `:8001`. A saved value always wins. The vision default
is right only for a page served from CloudFront (vision = the site). On a
laptop running `service/tunnel/run.sh`, :8080 is the tunnel proxy, not
the vision service, and the proxy forwards vision only under `/vision`:
set the vision URL by hand to `http://127.0.0.1:8080/vision` for a page
loaded locally, or `https://<domain>/vision` for a page loaded through
the tunnel (the table in the cloud-vision engineering spec, "Port 8080 is
shared with the tunnel proxy").

## Parameters and configuration

| Constant | Value | Unit | Where | Why |
|---|---|---|---|---|
| `GUIDANCE_THROTTLE_MS`, `ROBOT_THROTTLE_MS` | 500 | ms | Guide loop | Gap between dispatches |
| `GUIDANCE_MAX_IN_FLIGHT` | 2 (1 under Drive via brain) | calls | `guidanceStep()` | At 8 concurrent replay workers Bedrock throttled 10 of 22 frames; a mission must decide from the current frame. `guidanceStep()` also returns at once while the run is paused (3.53): a tick scheduled before the pause used to dispatch anyway and reset the caption to "Deciding...". Stop zeroes the count and bumps `guidanceEpoch`; a call from an earlier epoch never decrements it (3.64), and coming back to a hidden page reschedules even with calls in flight; nothing reschedules while the page is hidden. Since 3.76: Start checks the epoch after each of its awaits (a Close mid-start starts nothing, and a mission the brain had just started is stopped); the Drive-via-brain mode is the one latched at Start; an older call's failure is not drawn over a newer answer; "Deciding..." shows only until the run's first answer. The Sim panel keeps polling through a status error and a failed Stop (3.76) |
| `LATE_POLL_MS` | 3000 | ms | `watchLateConfirmation()` | The brain probes the cloud every 15 s (3.53); slower than the mission poll on purpose |
| `--accent-warn` | `#F2C94C` (dark theme, `:root`); `#845300` (light theme, `web-shared/ui.css`) | colour | `.warn`, `.v-warn`, `.toast.warn` | 3.53: neither success nor failure -- `arrived_unconfirmed`; 3.70: Exhausted, Out of budget and `blocked` too |
| Error backoff | `min(30000, base * 2^streak)` | ms | Guide loop | Replaces the scheduled tick rather than adding to it; the first success after failures replaces it back with the base throttle (3.64) |
| `GUIDANCE_MAX_CALLS`, `ROBOT_MAX_CALLS` | 120 | calls / session | Guide loop | Caps a forgotten tab's spend; reserved at dispatch. Not applied under Drive via brain (3.76), where a tick is a frame push and the brain caps its own calls; the budget then reads "N steps" |
| `WALK_NAME_MAX` | 64 | characters | `newWalkName()` | The brain's `WALK_NAME` limit. Walk naming (the cut-to-fit rule, the `metrics` prefix) is the [recordings spec's](../recordings/ENGINEERING.md) |
| `CAPTURE_MAX_DIM` | 1280 | px, long edge | capture | 960 never engaged on a 640 px stream. The recorder saves the same bytes. |
| `GUIDANCE_STILL_SKIP_DEG_PER_SEC` / `GUIDANCE_MAX_CONSECUTIVE_SKIPS` | 3 / 3 | deg/s / ticks | capture | Skip a paid call while the phone is still |
| `GUIDANCE_FOUND_STREAK_TO_PAUSE` / `ROBOT_REACHED_STREAK_TO_PAUSE` | 1 / 2 | answers | pause logic | Robot view ends a run silently, so it takes one extra confirmation |
| `BRAIN_POLL_MS` | 700 | ms | Remote brain panel | |
| `BRAIN_LIVENESS_MS` | 5000 | ms | reconnect loop | A restarted brain used to leave Start dead |
| `WATCHDOG_POLL_MS` | 500 | ms | `/health` poll | |
| `TURN_STEPS_DEG` | 15, 45, 90 (default 90) | deg | D-pad turn step | 90 is what every tap sent before R0 |
| `MIN_DISTANCE_CM_FALLBACK` | 20 | cm | depth readout | Used only until `/health` supplies the server's value |
| `BRAIN_ANSWER_MS` | 5000 | ms | one Connect (3.398) | How long the tap waits for the brain before it lets the person in |
| `VISION_ANSWER_MS` | 8000 | ms | `checkVision()` (3.398) | A `/health` with no answer by then reads Not reachable |
| `QR_REVEAL_MS` | 60000 | ms | setup code | The QR is the secrets |
| `DEBUG_LOG_MAX` | 20 | entries | `web-twin/js/debuglog.js` | "Copy debug info" |
| `DEBUG_READ_MS` | 4000 | ms | `debugInfoText()` (3.399.D review) | Each read of Copy debug info (both `/health`s and the status) is given up after this; the copy names what timed out |
| `LOG_KEPT` | 50 | lines | `keepBrainLog()` (3.399.D) | The autopilot's log this page keeps of one mission, all of it in Copy debug info; each status's tail is 20 (`LOG_TAIL_LINES`) |
| `NGROK_HOST` | `(^\|\.)ngrok(-free)?\.(app\|dev\|io)$` | regex | `tunnelHeaders()` | Header only for tunnel hosts |
| `DRIVER_DPAD` | `twin-dpad` | | `sendAction()` | M4 priority |
| `HOLD_START_MS` | 300 | ms | D-pad hold (3.219) | A press longer than this drives; shorter is a tap |
| `CAMERA_HOLD` steps and limits, `LOOK_HOLD_STEP_MS` | look -10 / +10 to 90, tilt +5 / -5 to 30; 150 | deg, ms | look and tilt hold (3.220.B-C) | A held look's step, its pace (at most ~6.7 gimbal commands a second, inside the 20 Hz the board's Wi-Fi route held in 3.217) and where it ends |
| `PAN_BADGE_MIN_DEG` | 3 | deg | the panned badge (3.220.B) | The robot's own settled tolerance (`PAN_SETTLED_DEG`) |
| `HOLD_REFRESH_MS` | 250 | ms | D-pad hold | Re-posts the standing command, inside the 1 s watchdog |
| `JOY_DEADZONE` | 0.15 | of the pad's radius | joystick (3.335.C) | Inside it nothing is posted; back in it while held, one zero |
| `GEOMETRY_AGAIN_MS` | 5000 | ms | the stand-in buttons (3.398.B) | A robot that answered with no wheel geometry, or did not answer, is asked again after this |
| `GEOMETRY_ANSWER_MS` | 3000 | ms | `holdGeometry()` (3.398.B) | A `GET /wheels` with no answer by then is a failed read: the buttons stand in |
| `DRIVE_VIEW_MS` | 400 | ms | `followDrive()` (3.398.B) | A held drive reads `GET /frame` (and the depth, map and pose with it) at most this often, one at a time, and once more when it ends |
| `DRIVE_FRAME_MS` / `SIDE_ANSWER_MS` | 8000 / 15000 | ms | `followDrive()`, `showWatchFrame()` (3.399.AE), `readBeside()` (3.398.B) | A followed frame, and a depth, odometry or world read, given up after this. `readBeside()` keeps one of each out and repeats one asked for meanwhile; `viewSource()` (connection and house) and the frame's own number drop a late answer |
| `--tab-bar-h` | the tab bar's bounding height | px | `syncTabBarHeight()` (3.408.B) | Where `.stop-bar` sits (its `bottom`): 62, 63 or 64 px of tab bar with the system font, and 4 px more in landscape; `tests/test_ui_drive_view_3398.py::test_stop_bar_sits_on_the_tab_bar_in_any_font` |
| `STOP_BAR_ROW` / `VIEW_GAP` | 68 / 26 | px | `fpvHeightLeft()` (3.398.B) | Kept for the STOP bar, up or not and in both layouts, and for the depth strip, when the camera view takes the height left above the tab bar |
| `STOP_MEANT_MS` / `PRESS_KEPT_MS` | 2000 / 1000 | ms | `web-twin/js/press.js` (3.399.AA) | How long after a Stop went a press is still meant for it (a choice, not a measurement of a person); how long after it lifted a press still waits for its click |
| `SAME_MS` / `SAME_PX` | 50 / 1 | ms / px | `web-twin/js/press.js` (3.399.AB) | How far apart a `touchstart` and a `pointerdown` may be and still be one finger's (0 and 0 in Chromium, 20 of 20) |
| `TAPS_OPEN` | 2 | requests | `web-twin/js/net.js` (3.399.AD) | The most taps open to one robot. Six quick taps of 15 degrees all run with it (20 of 20, simulator, cloud container) |
| `STOP_ROOM` | 4 | requests | `web-twin/js/net.js` (3.399.AD) | With more than so many open to its address, a Stop drops the reads: it is then the fifth of the browser's 6 at the most |
| `TAP_ROOM` | 5 | requests | `web-twin/js/net.js` (3.399.AD) | With more than so many others open to the robot, a tap drops the reads: all 6 places are taken then |
| `READ_AGAIN_MS` / `READS_AGAIN` | 1000 / 2 | ms / reads | `web-twin/js/net.js` (3.399.AD) | How long a dropped read waits for the Stop's answer at the most, and how many are asked again at a time (choices) |
| `PLACES_FOR_READS` | 5 | requests | `web-twin/js/net.js` (3.399.AE) | A read goes only while fewer than so many are open to its address, so one of the browser's 6 places is free for a held press's post |
| `READS_STUCK_MS` | 5000 | ms | `web-twin/js/net.js` (3.399.AE) | If no read could go for so long though one waited, they go all the same (a choice, longer than reads of 3 s take to end one by one) |
| `LIMIT_STANDS_MS` | 1000 | ms | `web-twin/js/net.js` (3.399.AE) | The most that a limit of the caller's stands still while its read waits (a choice) |
| `TAP_ANSWER_MS` | 90000 | ms | `answeredOrGivenUp()` (3.399.AD) | A tap or a held look's step with no answer by then is given up. Longer than the longest that the robot server should take, 77 s by its code with a verb's corrections estimated: two REVERSEs that line up first (35 s each), behind one verb of the autopilot's (7 s). The parts are in 3.399's file. A change to `VERB_MAX_S`, `LINE_UP_TRIES` or `SETTLE_PASSES` changes the sum |
| `TAP_NOTE_MS` | 3000 | ms | `tapNotSent()` (3.399.AD) | How long the page says that a tap was not sent (a choice) |
| `VIEW_FULL_H` / `VIEW_MIN_H` / `VIEW_SLACK` | 125 / 90 / 100 | px | `sizeFpvCanvas()` (3.398.B) | Under the first, `drive-tight` takes the header to one line; under the second, `drive-tighter` takes it away with the environment banner's padding, and then the view folds. Up to the third to spare, the view's box fills it (`.fills`), so the control ends at the STOP bar's row; with more, the control follows the whole picture, and the Look and tilt buttons still end above the STOP bar's row (3.458.C: 100, it was 120). Both are judged without the environment banner, whose height the view gives up, so the control stays put (3.458.B); the STOP bar's row under it is left empty. While the pad is held (`joy.pin`, from `joyPress()` to `joyReset()`) it stays where it was pressed: the view takes up what changes above it, `shiftPad()` the rest, and `keepPadStill()` checks before every move and on a scroll, because the knob's place is the command. An orientation change ends a held pad or drive button (`phoneTurned()`) |
| `INSET_M` | 4 | m | `drawMapInset()` (3.398.B) | Width of the map around the robot drawn over the camera view's corner |
| `STUCK_AFTER_MS` / `STILL_M` / `STILL_DEG` | 20000 / 0.02 / 2 | ms / m / deg | `stuckView()` (3.399.C) | A running search whose odometry has not changed by `STILL_M` of path or `STILL_DEG` of heading for this long is said stuck; the same two say a refused move's robot has moved |
| `ODOMETRY_FRESH_MS` | 3000 | ms | `stuckView()` (3.399.C) | An odometry read older than this says nothing about now; the contact-lost card speaks instead |
| `STUCK_READ_MS` / `STUCK_READ_SLOW_MS` | 10 / 250 | ms | `readWhileStuck()` (3.399.J) | The wait after each `GET /odometry` answer while the card says stuck, never less than that read took (a frame's own read may still follow at once): the first for `STUCK_QUICK_FOR_MS`, else the second. About 60 and 4 reads a second against a local simulator, 0.94 ms of the robot server's CPU each (cloud container; not measured on the Jetson) |
| `STUCK_QUICK_FOR_MS` / `STUCK_RETRY_SOON_MS` | 5000 / 500 | ms | `readWhileStuck()` (3.399.J) | How long the quick reads last, from when the autopilot's cooldown has the second left to run (the robot may move then), or from the words where there is no cooldown |
| `VETO_SLACK_MS` | 10000 | ms | `stuckView()` (3.399.C) | A veto this long before the robot's last move still names the reason: a refused FORWARD's back-off REVERSE (3.31) is that last move |
| `ROBOT_RETRY_MS` | 5000 | ms | `robotHeard()` (3.399.B) | The least time between two connects of a robot that answers the battery check but is not connected (off when the page loaded) |
| `JOY_MOVE_MS` | 100 | ms | joystick (3.335.C) | A knob move is posted within this; at most one post per this, counted when each is sent (3.399.K), so 10 a second |
| `HOLD_STRAIGHT_M_S` / `HOLD_TURN_RAD_S` | 0.30 / 1.2 | m/s / rad/s (body) | D-pad hold | A FORWARD verb at speed 50; the turn verb's rate |

There is no server-side configuration. The page reads everything from the
servers at run time.

## Procedures

**Run locally** (from the repo root):

```bash
uvicorn robot.server:app --port 8000
uvicorn control.brain_server:app --port 8001
# open http://127.0.0.1:8000/  ; Settings -> Connect finds the brain on :8001
```

Restarting the robot server resets the robot's pose; there is no reset
route. The camera features need HTTPS or localhost, and a plain
`http://<lan-ip>` fails the secure-context check.

**Reach a laptop stack from a phone, and deploy the page.** Both
procedures are operations', and the canonical copies are in the
[operations engineering spec](../operations/ENGINEERING.md#procedures):
"Run the local half for the deployed twin" (the tunnel) and "Publish the
twin and consoles" (`service/static/sync.sh`, the invalidation, and the
parity check). They are not repeated here. What is the twin's own:

- **Settings after the tunnel is up:** robot `https://<domain>` and the
  local secret, then Connect (the brain is found at `/brain`, 3.398). The vision URL
  depends on where the page was loaded from: the site itself for a page
  from CloudFront; `https://<domain>/vision` for a page loaded through the
  tunnel (the deployed site directly is cross-origin there, and the
  serverless stack answers no preflight, so every call fails as "Load
  failed"). The vision secret is the deployed vision service's in every
  case: the proxy forwards it unchanged. The page sends `ngrok-skip-browser-warning`
  only to hosts matching `NGROK_HOST`; a tunnel on any other provider's
  domain gets the interstitial HTML and fails with a JSON parse error.
- **Publishing a page change:** the change is not shipped until the
  deployed root page's `<base>` names this commit's prefix and the
  prefix's `app.js`, and every `js/<name>.js`, matches `HEAD`. The stack's `SiteUrl` output already
  carries the scheme and the trailing slash, so the deployed script is
  `<SiteUrl>v/<VERSION>-<sha12>/app.js` (3.310; the root `app.js` no longer
  changes). A diff after the invalidation reports `Completed`
  means the wrong commit was synced.

**Add a file the page references.** Add it to `service/static/assets.json`
(key = the relative URL path, an explicit type and a cache policy), and
add a server route in `robot/server.py` for local runs.
`tests/test_static_assets.py` fails until both pages' references are
published. A module `app.js` imports needs no route (`/js/{name}` serves
the folder) but does need its `assets.json` entry, as
`application/javascript` with cache `none`: `tests/test_twin_modules.py`
follows the imports from `app.js` and fails until it is there. A module
that 404s stops the whole module graph, so the deployed page would be dead.

**Add a readout.** Read a server route. Render three states: a value,
"not reported by this server" on 404, and an explicit "none". Add a UI
test at 390 px and watch it fail against the bug first.

**Run the UI tests:**

```bash
python -m playwright install chromium      # once
pytest tests/test_ui.py tests/test_ui_admin.py tests/test_ui_pipeline.py tests/test_frame_source.py -v
```

Run them in module order, not only with `-k`. A timing test in
`tests/test_ui_pipeline.py` passed alone and failed beside its
neighbours.

## Verification

| Test | Collected | What it pins |
|---|---|---|
| `tests/test_ui_pan_tilt.py` | 13 | 3.220.B, against a live robot server at 390 px, the pan read from its `GET /frame`: the badge's state matches every frame the page renders (shown at -90 with "90° left", hidden at 0) and a D-pad move leaves the pan alone; a tap sends one LOOK verb; a held look sends nine `LOOK_STEP -10` steps at >= 145 ms apart, stops at -90 and ends the hold there, and the click after it sends no verb; release, pointercancel, sliding off, the page hidden and the tab closed each leave the pan still within 300 ms (measured 18-29 ms); from its reviews: a body that cannot step logs why and its release still looks, and a refused frame hides the badge; 3.220.C: a tilt tap is one `TILT_STEP 5` and the badge says "tilted 5° up", a held look keeps the tilt, a look tap levels it, look-center hides the badge; a held tilt-down sends six -5 steps >= 145 ms apart and ends at -30; a released tilt stops within 300 ms. `UI_SHOTS` keeps the screenshots |
| `tests/test_ui_dpad_hold.py` | 20 | 3.219, against a live robot server at 390 px, wheels read from its `GET /wheels`: a held FORWARD posts `/wheels` as `twin-dpad` every 250 ms, each answered `executed`, and covers >= 0.40 m in 2 s; a held LEFT turns >= 60 degrees; a hold into a wall is stopped by `safety_distance`; release, pointercancel, sliding off (mouse and touch), the page hidden, the tab closed and STOP each zero the wheels within 300 ms and keep them zero; a dropped network within 1.5 s (the watchdog); no drive post after STOP; a tap still sends one verb and no `/wheels`, the click after a hold none; the phone CSS and no context menu; review: a lift 2 s after STOP sends no verb, a `drive: ros` refusal never steps and later presses are taps, an HTTP-error post still zeroes the wheels, hiding sends a `keepalive` zero; `UI_SHOTS` keeps the screenshot |
| `tests/test_ui_drive_view_3398.py` | 90 | 3.398.B, against a live robot server at 390x664, 430x740 and 814x380: the camera view, the map inset, the control and STOP above the tab bar at once with no sideways scroll, also under a battery banner; the picture and the inset change during a held turn, read one at a time and only while driving; an operator has the joystick and no switch whatever was saved; Engineer mode keeps the switch, the buttons and the turn sizes; the buttons stand in under `drive: ros` and with no wheel geometry, say why, drive, and give way again; a lost connection never flips the control, nor does a change under a finger; STOP clear of the tab bar in landscape in both voices; the battery message names the control, and no operator text says D-pad; second review: the buttons stand in when `GET /wheels` fails or never answers; at four sizes and every banner, STOP bar up and down, no control covered at its edges, none moved, nothing in the bar's row; a press during the last read followed, one side read of each out, a hung frame given up, a late frame or another robot's pose not drawn, a reconnect not held up by a hung read; no inset once disconnected, no arrow with no heading; banners or a scroll under a held pad change neither its place nor the command; turning the phone ends a hold; a same-address reconnect with no wheels answer does not, another address does; a late frame recorded once; no NaN in the odometry line; 3.408.B: the STOP bar's bottom meets the tab bar's top, and nothing sits in its row, at four sizes with the tab label as served, in DejaVu Sans and at Inter's 14 px line (a 64 px bar), and a style added after load with no resize reaching the bar through the `.tab-bar` observer alone |
| `tests/test_ui_joystick_3335.py` | 27 | 3.335.C, against a live robot server at 390 px, wheels read from its `GET /wheels`: full forward covers >= 0.40 m in 2 s through the vetting route, full left turns >= 60 degrees left, half forward asks half the rate, a 45-degree arc travels and turns left, the worst knob angle is held to the faster verb's wheel rate, inside the deadzone nothing is posted; a knob move is posted within 150 ms, at most 10 posts a second; release, pointercancel, back in the deadzone, the page hidden, the tab closed, a tab switch, the pad's STOP and the STOP bar each zero the wheels within 300 ms, a dropped network within 1.5 s; dragging off the pad keeps driving; off under `drive: ros`, with no wheel geometry and disconnected; the switch survives a reload; with `DEMO_RECORD=1` every post is recorded once; a touch drag drives and stops; the phone CSS; review: a pointer the pad cannot capture never drives; `UI_SHOTS` keeps the screenshot |
| `tests/test_ui.py` | 175 | At `PHONE = 390x844`: 3.215.B: the health line and `control/health.py` agree on every body of `tests/health_cases.py`; ROS down under `drive: ros` named by half in Engineer mode, and in plain words by default. 3.70 E6: each end state on the panel in its own words and class (Found `safe`, Exhausted and Out of budget `warn`, Cancelled none; never an error toast), Where it looked for those that report it, a report that lands after the ending, a pre-3.70 `preempted` read as Cancelled by the D-pad, and on the Guide tab as an outcome with an `STA` row, not `ERR LINK`; the Cloud row on the Guide HUD (`CLD`, live and stale) and on the panel while a parked arrival waits; the panel's Cloud row -- unknown, `unreachable since` in the warn colour, `reachable` in the safe colour, an hour-old answer as `last seen ... at` uncoloured (by the brain's `age_s`), and never "reachable" from a brain that sends no `cloud` (3.56); `arrived_unconfirmed` as a warning on the panel (class, toast, the late answer landing, also on a page that connects after the ending; the watch stopped by a Guide start and by a dead brain, and resumed after a refused one) and on the Guide tab (an outcome, not `ERR LINK`, and the caption holds past the next tick) (3.53); the page loads with no script error; the model picker populates and is readable; endpoint notices; secret and reachability errors; recording refuses without a brain; no double walk on a double tap; the env banner; the policy pickers and hints for vision and tiered; the depth strip (zones, path, blind and unmeasurable states, the missing route); the turn step sent and remembered; driver and refusal readouts; the health line (ok, unhealthy, a robot against a wall still ok); spin and sized turns; brain auto-reconnect; tier readouts and "not enforced" corroboration; the Arrival row (a refusal in the alert colour with the cloud's reason, an arrival with its range and the cloud's confirmation, nothing before a judgement, readable at 390 px); the cloud check's cross-origin diagnosis; the ngrok header only to tunnel hosts; odometry; the pacing row; the map at server size, unknown cells, the SLAM ghost, tap-to-goal only on SLAM; 3.64: no endpoint notice for a default derived from this page, a brain URL that answers 404 is not called unreachable, a brain 500 is the brain's error and a bare 403 a proxy's |
| `tests/test_ui_pipeline.py` | 9 | Against a real threaded stub: calls overlap, concurrency is capped, an overtaken answer is not drawn, overlapping frames get distinct sequence numbers, a previous session's answer never reaches the next; 3.64: the cap holds after Stop mid-call, coming back to the page mid-call keeps the loop going, the first success after an outage resumes the normal pace, a recovery while hidden does not restart the loop |
| `tests/test_ui_tokens.py` | 6 | 3.132 Stage 1: `twin.css` holds no colour literal and `ui.css` holds them only in tokens (named colours included; the check is re-run on planted literals); no `color-mix()` in the sheets, and the Lab sheet and metrics charts draw in tokens. The 4.5:1 check on the active Guide-me and Robot-view buttons is `tests/test_ui_active_mode.py` (2 tests; red first: 1.39:1 dark, 1.02:1 light before). |
| `tests/test_twin_health.py` | 2 | 3.215.B: the health line's two constants equal `control/health.py`'s; `tests/health_cases.py`'s table (16 robot bodies, 10 brain) provokes every problem at least once (at least 12 robot and 8 brain bodies). No browser. |
| `tests/test_twin_strings.py` | 5 | 3.132 Stage 2A: every toast's words come from `strings.js`; the operator voice is plain; every key exists in both voices. Reads every twin script (`tests/twin_sources.py`). No browser. |
| `tests/test_twin_modules.py` | 21 | 3.132 Stage 2B: every module `app.js` reaches (imports and re-exports; no dynamic `import()`) is published as JavaScript with cache `none`, lives in `web-twin/js/` and is reached; `assets.json` uploads each module before what loads it, then `index.html`, then `app.js`; `index.html` preloads exactly those modules; imports are relative; no module imports `app.js`; no file assigns a name it imports; the robot server serves each module, and only the folder, at the root and under the teleop prefix. Each check is re-run on a planted violation. |
| `tests/test_ui_modules.py` | 6 | 3.132 Stage 2B: the page's own `window` properties are exactly `twinStrings` in both voices (and a planted global shows); every module imports in a module Web Worker, with no page (and planted page, storage and TDZ reads fail there); "Show setup code" draws the QR (qr.js, called nowhere else in the suite); an uncaught error reaches the debug buffer and Copy debug info reads it (debuglog.js); saved search targets fill the datalist at load (history.js). |
| `tests/test_ui_operator_words.py` | 7 | Each ending's toast and Mission row in operator mode carry no jargon (red first: `arrived_unconfirmed` raw, a failure echoing "(B3.2)"). |
| `tests/test_ui_stage3.py` | 19 | 3.132 Stage 3A: four tabs in order, each owning its panels, and every saved tab name opening where it moved; the STOP bar hidden while nothing moves, on all four tabs while a mission runs or another driver holds the robot, one tap sending the robot's `/stop` then `POST /mission/stop` (both, also when that robot cannot be reached: 3.399.R); the mission card one plain sentence in every state; the header's mode in both voices on every tab; an idle robot's watchdog neutral, a fired one during a mission `warn` (red first, on the Stage 2B page) |
| `tests/test_ui_one_connect.py` | 49 | 3.398, against a live robot server and brain that need a code: one tap connects both; a wrong code said on both lines and not retried; the autopilot down, found again after a reload; one that never answers not holding the tap; a custom address or code, saved or from a link, used and kept; the robot's code never sent to an autopilot elsewhere, a new robot address or the vision service; an address with no scheme; the notice not moving Connect; the first-run card closing with no reload; only the vision service's `/health` reading as connected; Record's header Ready only when it does; repeated tries not stacking toasts; codes masked; `/brain` on a page with no port; review: a late answer or failure for an old address changing nothing, a late autopilot correcting the toast, a vision service that never answers said within 8 s; `http://` added only for a nearby host; an overtaken Connect not closing the first-run card |
| `tests/test_ui_stage3b.py` | 19 | 3.132 Stage 3B: the first-run card (the robot step on a first visit to a page served elsewhere, one field and one tap, the autopilot guessed for a LAN and a tunnel address, a wrong address, a robot with no code needing no tap and a connected autopilot giving the ordinary Home (3.398), a saved robot or a setup link never showing it, a brain connecting first, a robot or autopilot refusing the code); F1 against a live robot and brain (a mission started through the API shown within 6 s, this page's own Drive via brain walk not adopted); F2 against the live stack (a Start 0.3 s after FORWARD waits and the mission is still running 3 s on; a STOP cancels a waiting Start) and stubbed holders (a map goal waited out, a hold past 10 s starting nothing); the Guide fullscreen's codes only in Engineer mode. Red first, on the Stage 3A page and on the page before the reviews |
| `tests/test_ui_engineer_mode.py` | 3 | Operator mode hides every `.eng-only` element and shows the `.op-only` wording; Engineer mode, flipped live, shows them all in the old words and back again; the setting keeps `vp_debug_readouts`. |
| `tests/test_frame_source.py` | 3 | The readout says `server` for a real frame, and `none` (with nothing drawn) for a frame with no pixels |
| `tests/test_static_assets.py` | 19 | Every file both pages and the manifest reference is published; keys mirror paths; `admin` stays extensionless; pages and scripts are no-cache; `sync.sh` reads the same manifest; the twin's references are versioned and the Lab's at the root (3.310) |
| `tests/test_ui_versioned_prefix.py` | 1 | 3.310: the twin as published (prefix plus `<base>`d root page) loads at 390 px with every asset 200 from its prefix |
| `tests/test_ui_admin.py` | 16 | The admin console at phone width (recordings domain) |
| `tests/test_ui_shutdown_words_3399.py` | 34 | 3.399.X, the same live servers, the autopilot put on the way back or on the charger by `tests/homing_brain.py`: a shutdown of the autopilot or of the robot server is not said to be a person's Stop, a person's Stop stays theirs, the D-pad only pauses, an older autopilot's words, and a status a proxy cuts off cleanly |
| `tests/test_ui_twin_stuck_3399.py` | 89 | 3.399.C, against a live simulator robot server and autopilot with a dummy code: a search whose every FORWARD safety refuses (`SIM_DEPTH_PHANTOM=1,20,20`) is said stuck within 25 s of its last move, with the reason; held odometry is said stuck and clears when it moves; none of the seven excused states says it over 30 s; the card stays when the autopilot (killed, so it says nothing), the robot or both are lost mid-search, with seconds that count up and the STOP bar; a STOP bar tap sends in each the requests the page before C sent; a failed Stop and a STOP that reaches neither say to switch the robot off; Drive says a real and four answered refusals in words, clears on a move and on another driver's; Engineer mode's Safety line never says OK unconnected, not answering or after a refusal; Drive says when the robot stops answering and STOP stays on; a STOP bar tap that reaches nothing (a robot never reached, the autopilot lost) sends nothing and says so. All 19 fail on the page before C. The review's 7 (fixes 1 to 6) each failed before its fix; a strict xfail records that a robot backing off 2 cm between refusals is never said stuck (3.399.W). 3.399.J's 12: the words go within 1 s of an odometry reading that shows a move, on four pages whose robots move just after a read; the quicker reads go one at a time, about 4 a second in a cooldown and after 5 s, and stop on another tab, a hidden page, a failed read, a move and the search's end; the recorded searches (`evaluations/twin-ux-3399/J/`, 6 runs of 10) have 11 false reports in 7 chances before J and 0 in 14 after; a robot whose answers take 0.4 s is not read back to back; a gap of 1 s in the odometry leaves the words up, one of over 3 s does not, and a new search in the gap is not said stuck; Engineer mode, which has no such card, reads no quicker, and a status that hangs lets the words go after 3 s. The first two failed on the page before J, the others, but the recorded searches, on J before the review that asked for them. 3.399.L's 9: a status, start, stop, failed stop, frame, report, late check or failed ping of the last autopilot, held back until the page has turned to another, changes nothing of the new one's, and a poll the last one never answers does not hold up the new one's; each failed on the page before L. The review's 2: an ending waiting for the frame ends no newer search on the same autopilot (failed on the page before L), and is still told when contact is lost meanwhile. 3.399.M's 10: a Start that waits goes to no other autopilot, and an ending met by a refused Start is told and leaves no idle poll. 3.399.P's 25: Drive via brain's start, held in each of its four waits, goes to no other robot or autopilot and is canceled by a STOP, with the camera and the screen put back; its refused start leaves an ending said; a Start or Stop never answered leaves the next autopilot's button working, and its late answer leaves that button alone, also after away and back; 3.399.V: a search the autopilot ended as it shut down says so, a status cut off as it dies is contact lost, a person's own Stop still reads as theirs |
| `tests/test_ui_stop_mark_3399.py` | 3.399.R, on live servers: a start held at the page's network past a Stop, from Home (find, survey) and Drive via brain, is refused and the true pose stays; every Stop control; a restart of the robot server; the first tap after one's own Stop; older servers; each request of a Stop failing or held; the STOP bar with the robot's link marked down (M97); each Stop control with neither server answering, and the words giving way to a late answer (M101); an autopilot that fails after the page has spoken, a second tap whose stop is still out, the bar where both its autopilot stops fail, and the bar over a phone's own walk with one server connected (3.399.U) |
| `tests/test_ui_stop_press_3399.py` | 87 | 3.399.AB and 3.399.AC, on the same servers, judged by the requests sent: each Stop control by finger and mouse before the lift, by keyboard and script, a press that scrolls, a second finger while the first scrolls, a planted fault before a request has gone, and what is no Stop; a tap on Stop and on "Waiting..." while a start waits and another phone searches. The touches go through Chromium's own protocol, so it does not run in WebKit |
| `tests/test_ui_stop_queue_3399.py` | 97 | 3.399.AD, on servers of its own (`tests/stop_queue.py`), each request timed by the browser's own record and by the server: Stops behind eight taps, map goals, a held press, slow reads, a re-map that hangs, and all of them at once; what may still go after a Stop; the cap, its words and their place in Drive's line; reads dropped and asked again; one address for both servers over HTTP/1.1 and HTTP/2; planted faults; what a tap does with and without the cap. Chromium |
| `tests/test_ui_slow_reads_3399.py` | 45 | 3.399.AE, on the same servers, every read held at the server: a held press refreshes behind reads of 1 to 3 s, a watched search has at most two frames out and its ending is told, a press that is not refreshed still ends by the watchdog, lost contact is still said. Chromium |
| `tests/test_ui_net_3399.py` | 38 | 3.399.AD, 3.399.AE: `web-twin/js/net.js` alone with a made-up `fetch()`, and that `app.js` calls none of its own to the two servers |
| `tests/test_ui_second_tap_3399.py` | 111 | 3.399.AA, on the same servers: presses timed by the page's own clock on Home's, Record's and "Go check"'s buttons and in the STOP bar's place, just after a search ends, across its end, by keyboard, two at once and two in a row; a Stop the autopilot missed; a wanted Start 2.1 s later, on a fresh page and after driving; `web-twin/js/press.js` alone with a made-up clock. Not run in WebKit |
| `tests/test_ui_drive_via_brain_3399.py` | 59 | 3.399.Q, on the same servers and helpers: a start held at the page's network and answered late. Taken after another address: said, and no frame, walk read or stop goes to the new autopilot. Never answered: Start comes back at the limit (the page's timer shortened, its value asserted), and a second tap meets the real autopilot's refusal. Taken after a STOP or Close: stopped within 1 s where it was taken; a stop refused or unanswered is said once; a status read that hangs before the late stop holds it under 1 s; a code changed for that address goes with the stops, and never to another one; and one end-to-end run on the simulator's true pose. 3.399.T's 37: a start for a robot the page has left, a lost or late answer on both tabs, Home's limit, a stop refused for its code, and the STOP bar that comes with a line saying to tap STOP, clear of the line and of Start at 390x844 and 390x664, gone with the line, and none for a refusal; connect retries do not pull a scrolled page back, and Record's line goes once its search is seen |
| `tests/test_ui_twin_home_3399.py` | 37 | 3.399.E: after a found, failed and out-of-time search (the status, debrief and found picture by the page's network over the simulator robot), standard and Engineer mode, 430x740 and 390x664, light and dark, the search box and Start lie under the header and over the tab bar unscrolled, the result and picture above them, the debrief after them and closed; the same after a live search ended by Stop; the header at most 64 px with one robot status, the same on all four tabs, connected, not answering and not connected; Theme on Settings, no rooms line; Record's vision words on Record; the edge test's line under the header, off shown only in Engineer mode |
| `tests/test_ui_select_3399.py` | 4 | 3.399.O: every `select` of the twin, light and dark, has no engine appearance, its arrow, room for it and the background, border and corners of a field; every `select` in `index.html` and `lab.html` has a field class; opening a tab moves no control on its first frame. The three that load the page fail before 3.399.O |
| `tests/test_ui_twin_engineer_3399.py` | 29 | 3.399.D, against a live simulator robot server and autopilot with a dummy code, Engineer mode: the result line is inside the first screen at 430x740 and 390x664 for a running search, a stopped one, a failed one (the brain-loop-hang drill) and a found one (its status by the page's network), with the outcome, the reason, the policy the autopilot reports (the no-goals fallback reads "frontier (picker: explore)"; a status saying vision reads vision), the step and the mission id; the refusal count is this mission's (planted counts, one refused during the start; and live, after driving into a wall), a page that joined a running search says "while this page watched"; Log jumps to the brain log; Copy debug info carries the version, both healths and revisions, the modes, the mission, the last refusal and the last 50 log lines (one 80-line tail, and 20-line tails sliding over 80 more), and none of a planted code, map, picture, data URL or base64 run; a refused clipboard shows the text selected, from Settings and from the line; standard mode copies the same in plain words. All 19 fail on the page before D; the review's 7 (the copy names servers and the page by kind only; scrubs URL queries, header and key= values it does not hold; gives up on a silent server after 4 s and copies once for two taps; writes a ClipboardItem in the tap; an ended Start leaves no baseline for a joined mission; null ids do not merge two missions' logs; a copy answered after a Stop keeps the watched log) fail on the page before the review's fixes; the second review's 3 (bare addresses scrubbed, a stack's line and the browser's version kept; a copy that cannot be gathered says so and the next tap copies; a Start before the first status keeps its baseline) fail on `c30de1992` |
| `tests/test_ui_twin_status_3399.py` | 22 | 3.399.B, against a live simulator robot server and autopilot with a dummy code: Home's card says Ready only when Start is on; a wrong code (both, either), an unreachable robot or autopilot, a shut-down robot each turn Start off and say why on the card, with Open Settings where Settings can mend it; a running find and a failed Stop say nothing in server words; a Stop that reached neither server leaves the search running, and one more tap ends it and sends no start (judged by the requests); a strict xfail holds 3.399.AA's fault: after a Stop that only the robot took, the second tap starts a new search; Survey on a robot whose world takes no goals is off before a tap (Engineer mode keeps the raw reason); `plain()` maps server text in standard mode only; the camera view's words are at least 4.5:1 over black and white scenes at 430x740 and 390x664, light and dark; review: a robot off at load is connected when it comes up, a Start waiting out a hold can still be cancelled when the robot goes quiet, a Connect says Connecting over the last code's refusal, real safety refusals keep their meaning and plain text that only looks like a pattern passes |
| `tests/test_review_376o.py` | 13 | 3.76 O: a toast is seen over Guide's fullscreen; the env banner does not scroll the page sideways; the URL and secret fields are sent as typed; the Robot-view countdown keeps its time under reduced motion; the action badge clears the telemetry in portrait; Resume searching stays readable under hover; each keyframes name is defined once; the safety readout is set like the others; round 1: the badge, with its target line, stays above the chevron at 320x568, 360x640, 375x553 and 390x844, and VETOED reads red |
| `tests/test_ui_review_376d.py` | 10 | 3.76 batch D: a setup link moving a service does not carry its saved secret (robot, brain), and one to the same address keeps it; Close while Start awaits starts nothing; an older failure is not drawn over a newer answer; the Sim panel keeps watching after a status error and after a failed Stop; a long model and prompt give a walk name the brain accepts; a walk whose saves are in flight at Stop is still finished, after its frames; a STOP that never reached the robot says so |

**Engineer mode and the tests (3.132 Stage 2A).** `.eng-only` elements are hidden unless `body.debug-readouts` (Settings' Engineer mode, saved as `vp_debug_readouts`); `.op-only` wording is hidden inside it. Both rules are `!important`, over the inline `display` the script toggles, which still decides inside Engineer mode. Texts the script writes call `t()` and are written again on a switch (`revoice()`): the record and Drive-via-brain subtitles, the brain panel's controls and hints, the last brain status and driver (only while still current: losing the brain clears them), and every connection status drawn through `setVoicedConnStatus()`, which keeps the function that draws it (a plain `setConnStatus()` on the same element drops it; `revoice()` re-registers each one it replays, so every switch changes the voice, not only the first). The robot server going quiet clears the cached driver reading, as losing the brain clears its status. Operator mode never starts a drill or explore's pick pause (`fault: "none"`, no `explore_ask`), and a saved paid policy is said beside Start (`#brain-cost-hint`, `cost.vision` / `cost.tiered`) and in the Drive-via-brain subtitle -- the pickers are Engineer mode's (both reviewers). `app.js` reads `window.twinStrings` after its error capture, with a stand-in that shows keys, so a `strings.js` that failed to load costs the words, never the D-pad or STOP. `tests/test_ui.py`'s `open_twin()` opens in Engineer mode by default -- the view and wording the suite was written against -- and the operator view's tests pass `engineer=False`.

The UI tests skip without Chromium. A green run without a browser has
tested nothing here.

**Checklist for a change to the page:** the UI tests run in module order
with a browser; a phone-size screenshot is part of the evidence
(`CLAUDE.md` section 7); new assets are in the manifest; a colour is a `ui.css` token, never a
literal in `twin.css`; the page is checked in both themes
(`evaluations/ux-3132/measure.py`); the deployed `app.js`, `ui.css` and
`twin.css` match `HEAD` after the sync.

## Known gaps

- **The battery banner (3.137.B):** at Low it is hidden under Guide's fullscreen (Reserve and Power-off float above it, z-index 250); Power-off is remembered for one robot URL only (another robot's power-off, or the same robot under another address, replaces or misses it); and its countdown is the server's `poweroff_in_s`, which in the simulator runs on the sim's clock: re-read each second, so it can step by more than one between reads. A Reserve the page last saw before the robot went quiet stays on screen, counting down, until its countdown ends (then Power-off) -- a page that lost only the network says the same. Polls `/battery` on its own timer although the Sim tab's `/health` poll carries the same `battery` block.
- **The environment banner shows on the CloudFront deployment only when
  the stack is labelled.** `renderEnvBanner()` fetches a relative
  `/health`. Under CloudFront that route goes to the vision function,
  whose `/health` returns `env_label` since 3.64 (the stack's `EnvLabel`
  parameter, `service/vision_analyze/app.py`); an empty label draws no
  banner, and 3.64's deploy record has `EnvLabel` unset on the stack.
  Whether it is set on the live stack is unchecked.
- **The health verdict is duplicated, and held in step by tests**
  (3.215.B). The servers publish fields, not a verdict, so `robotProblem()`
  and `brainProblem()` repeat `control/health.py`'s rules: a watchdog poll
  older than `WATCHDOG_POLL_SLACK` (10) intervals; under `drive.mode: ros`,
  `drive.ros_up` false (handoff 4e), worded by half -- the bridge not
  answering, or the wheel plugin's posts stopped; a running mission with
  no tick past `tick_timeout_s + TICK_SLACK_S` (1 s, 3.76 N1). The problems'
  words are `strings.js`'s `health.*` keys, in both voices (Engineer mode
  says what the command says), and a change of voice re-words the line on
  screen from the last check's answers (`lastHealthProbe`, through
  `revoice()`); "unreachable", "ok" and the half's name are still literals. They had drifted until 2026-11-23 (5 of 26 bodies
  judged differently). Now `tests/test_ui.py` puts `tests/health_cases.py`'s
  bodies through the command and the page (0 disagreements), and
  `tests/test_twin_health.py` pins the page's two constants to the
  command's. A rule added to `control/health.py` with no body added to
  that table is still not caught.
- **`missionStatusToRobotResult()` hardcodes `obstacle_ahead: false`,**
  and that value is recorded into teleop walks (see the recordings spec).
- **Leftovers of the deleted local brain:** `DRIVER_LOCAL_BRAIN` is still
  defined, and comments still mention the Vision Autopilot.
- **`FEATURES.md` drift:** line 526's diagram says the status is polled "at
  the same 500ms cadence" (true per Guide tick under Drive via brain; the
  Sim panel polls at 700 ms).
- **The vision connection check misdiagnoses a working cross-origin
  setup.** `checkVision()` treats any URL failing `sameOrigin()` as
  "Reachable, but blocked by the browser ... publishes no CORS headers",
  without looking at the reply's headers. That is true of the deployed
  vision service and false of a local one (`ALLOWED_ORIGINS`) and of the
  tunnel's `/vision` route (`service/tunnel/proxy.py` answers the
  preflight and adds the headers), both of which work from a
  cross-origin page.
- **The endpoint mismatch notice is suppressed whenever the page's own
  host is `localhost` or `127.0.0.1`** (`hostDiffersFromPage()`), so a
  locally loaded page pointed at another deployment gets no notice. It is
  also suppressed for a field still holding the default init derived from
  this page's host (`derivedEndpoints`: the brain on `:8001`, vision on
  the bare hostname, `:8080` on localhost; 3.64).
- **The S1 contract button is not built.**
