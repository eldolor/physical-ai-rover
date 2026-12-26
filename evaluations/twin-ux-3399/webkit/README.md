# 3.399.N: the twin's changed screens in WebKit (desktop, simulator)

Criterion 13's engine half for B to E: **FAILED**. In Engineer mode at
390x664, after a search, the search box and Start run under the tab bar in
WebKit. axe, sideways scroll and 44 px are met on all 12 screens.

Every number here is from the desktop, the simulator and Playwright's WebKit,
unless it says Chromium. Run on December 26, 2026, at `dev` `02a9c856d`:
Playwright 1.64.1, WebKit 27.2, Chromium 156.0.8078.4. This is WebKit on
Linux. It is not Safari on an iPhone.

**3.399.O fixed it**: see "The fix" below. Everything above that section is N's
record, as measured before the fix.

## Test modules (desktop, simulator, WebKit)

Each module ran as its own pytest run, in file order, under the shared desktop
lock with other sessions' work beside it.

| Module (`tests/test_ui_`) | Tests | Body passed | Failed | Passed, teardown failed (Playwright) | Cannot run |
|---|---|---|---|---|---|
| `twin_status_3399` | 20 | 20 | 0 | 4 of the 20 | 0 |
| `twin_stuck_3399` | 38 | 37 | 0 | 11 of the 37 | 0 (1 expected failure) |
| `twin_engineer_3399` | 29 | 29 | 0 | 0 | 0 |
| `twin_home_3399` | 39 | 33 | 6 | 0 | 0 |
| `stage3` | 19 | 19 | 0 | 0 | 0 |
| `one_connect` | 49 | 48 | 0 | 0 | 1 |
| `tilt` | 9 | 9 | 0 | 0 | 0 |
| Total | 203 | 195 | 6 | 15 | 1 |

The expected failure is
`test_a_robot_that_backs_off_between_refusals_is_said_stuck`, marked so in
both engines. I don't count it as a pass.

I reran the 23 tests that did not pass clean, each alone, in WebKit and in
Chromium (`results/alone.json`). Chromium passed 22 and gave the 1 expected
failure. WebKit repeated the 6 failures and the 1 that cannot run. 10 of the
11 teardown failures in `twin_stuck_3399` and all 4 in `twin_status_3399`
repeated; 1 passed alone. I also ran the status, stuck, home, one_connect and
tilt modules twice in order, with the same counts.

### Teardown failures: Playwright's WebKit, not the page

The fixtures assert no `pageerror` at teardown. Playwright's WebKit raises one
for a `fetch` the page caught, when the request carries a header and the
server is gone: "... due to access control checks."

* `probe_pageerror.py`, a bare page: WebKit raised it with the header and not
  without. The page itself saw no error and no unhandled rejection. Chromium
  raised none.
* `teardown_messages.py`: 15 tests, 37 messages, all of that form, on
  `battery`, `frame`, `health`, `mission/status`, `mission/request/parse`,
  `schedules`, `world/map` and `world/error`.

The same message would also come from a real CORS fault, so I did not filter
it out. These modules cannot end clean in WebKit as written.

### Cannot run in WebKit

`one_connect::test_the_notice_never_moves_connect_from_under_the_tap` loads
the page as `vision-picar.test`, through Chromium's `--host-resolver-rules`.
WebKit has no such switch. With the name answered in the page's network
instead (`PICAR_HOSTMAP=1`), it passed.

## Screens (desktop, simulator, WebKit, 390x664, light and dark)

`screens.py`. Each screen had to show its own words. The check of the checks
planted a 20 px nameless button and a 900 px box: all three caught it.

| Screen | Controls checked | axe violations | scrollWidth / clientWidth | Under 44 px |
|---|---|---|---|---|
| Home, before a search | 9 | 0 | 390 / 390 | 0 |
| Home, searching | 9 | 0 | 390 / 390 | 0 |
| Home, found | 12 | 0 | 390 / 390 | 0 |
| Home, stopped | 10 | 0 | 390 / 390 | 0 |
| Stuck card | 9 | 0 | 390 / 390 | 0 |
| Autopilot out of contact | 9 | 0 | 390 / 390 | 0 |
| Both out of contact, STOP tapped | 9 | 0 | 390 / 390 | 0 |
| Drive, refused | 11 | 0 | 390 / 390 | 0 |
| Settings | 17 | 0 | 390 / 390 | 0 |
| Record | 14 | 0 | 390 / 390 | 0 |
| Engineer result line | 17 | 0 | 390 / 390 | 0 |
| Engineer debug info | 18 | 0 | 390 / 390 | 0 |

The numbers are the same in both themes. The light screenshots are beside
this file (`<screen>-light.png`, device scale 2).

## Findings (page, for a later step)

1. **Engineer Home at 390x664, after a search: the box and Start run under the
   tab bar.** The tab bar starts at 599 px. The box ends at 602.6 px once the
   page settles, and between 602.6 and 608.6 px when the test reads it. A
   person sees the bottom edge of the box and Start cut off and has to scroll.
   All 6 cases fail (found, failed, out of time; light and dark). Chromium
   passes, with the box ending at 586.6 px. Standard mode and 430x740 pass.
   Screenshot: `engineer-found-390x664-light.png` (its toasts are the test's
   own connect).
2. **The main cause is the job list (`select#brain-job`).** WebKit draws it
   with its own appearance, 51 px tall against Chromium's 44. With
   `appearance: none` set in the probe, the box ends at 595.6 px
   (`diag_home_layout.py`, `results/layout.*.json`). The board health row is
   also 8 px taller (70 against 62).
3. **The same native appearance shows in dark.** The job list has its own gray
   and, on several screens, squarer corners than the fields beside it. It is
   cosmetic. axe reports nothing.

## The fix: 3.399.O (desktop, simulator, December 26, 2026)

**The extra 6 px was the tab's opening slide.** `tab-in` moved the whole tab
from `translateY(6px)` to 0 in 0.19 s, and the test sometimes read the box
while it ran. `diag_tab_in.py` notes every frame: in WebKit the tab starts at a
shift of 6.0 px, and the box's end without the shift is 602.6 px on each frame
once Board health is drawn. One read caught `tab-in:running` with 0.1 px left
(`results/tab_in.webkit.before.json`). Chromium slides the same 6 px and had
the room for it.

Three CSS changes:

| Change | WebKit, px |
|---|---|
| `select` drops the engine's appearance; its arrow is two gradients in `--text-dim` | 51 to 44 tall |
| Board health's line height is `--lh-tight` (WebKit wraps it to two rows) | 70 to 65.8 tall |
| The tab fades in and no longer slides | 6 to 0 shift |

| Engineer Home, 390x664, after a search | Box ends before | Box ends after | Tab bar starts |
|---|---|---|---|
| WebKit | 602.6 to 608.6 | 591.4 | 599 |
| Chromium | 586.6 (592.6 with the slide) | 586.6 | 602 |

* N's 6 cases, ten runs each: 60 of 60 in WebKit and 60 of 60 in Chromium
  (`repeat_cases.py`, `results/repeat.*.json`).
* The 7 modules, 213 tests now (M added 10): Chromium 212 passed and the 1
  expected failure. WebKit 211 passed, the 1 expected failure and the 1 that
  cannot run (`results/o/`).
* WebKit had 16 teardown failures, all "due to access control checks". 15 are
  the count N had. The other is `one_connect::test_a_reload_reconnects_both`.
  Run alone 12 times, it ended that way 6 times on the new CSS and 4 times on
  the old, so it is not from this change.
* `screens.py`, 12 screens in both themes: 0 axe violations, 390 / 390, 0 under
  44 px, in both engines. The planted faults were caught.
* `selects.py`, the 8 lists of the twin and 9 of the Lab: 44 px tall, with the
  background, border, corners and font of a text field, in both engines and
  themes. The focused one keeps its ring. A list that is off is dimmed in both.

Screenshots, each WebKit light, WebKit dark, Chromium light, Chromium dark:
`after-engineer-found-390x664.png`, `after-selects-twin.png` and
`after-selects-lab.png` (every list with a long label planted, one focused;
the Lab's first three are off).

## Open

* The phone (3.399.I): the box has 7.6 px to spare in WebKit on Linux. Safari's
  fonts differ, so 1 and 3 need a look there.
* Not covered: the real clipboard. The tests and `screens.py` replace it, so
  Safari's `ClipboardItem` path never ran. The fake camera switches are
  dropped in WebKit, and no test in these 7 modules failed for it.

## Run it

```bash
eval "$(python tools/plan_section.py env)"
evaluations/twin-ux-3399/webkit/run_modules.sh tilt stage3   # PICAR_ENGINE=chromium to compare
python evaluations/twin-ux-3399/webkit/rerun_alone.py
python tools/desktop_lock.py shared --priority normal --why "3.399.N" -- \
    timeout 900 python evaluations/twin-ux-3399/webkit/screens.py
```

`results/*.webkit.json` holds each launch (browser, version, user agent,
dropped switches) and each test. `twin_engineer_3399.webkit.json` is from the
runner's first form, one `outcome` per test.
