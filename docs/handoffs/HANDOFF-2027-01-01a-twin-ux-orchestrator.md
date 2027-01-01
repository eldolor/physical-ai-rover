# Handoff: twin-ux orchestrator, January 1, 2027 (a)

From `session_01JbXvZqjYwkofXcD3xSG2nR` (cloud, lineage 4 of 8), at about 225K tokens. No worker runs.

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Questions: a "Question for session management" line in the scope file on dev, and send_message. No force push, gate or claim bypass, release --force, allow, deploy, spending, Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* One slot. No worker starts at 85% of the week by the user's reading, which governs over the `allowed_warning` flag (M198).
* One `ready` on dev at a time. Tell session management when it starts; docs pushes hold until the landing. Plain `ready` runs the UI tests when `web-twin/` changed.
* A miss stands. No bar moves and nothing is counted again (M193). Reviews once per change, on Sonnet.

## Workers

None. 3.399.AE is on `dev` at `aae5f9135`; its worker is archived.

**Your first step (M198): start one fresh worker on the measurement of the moving pad**, in M195's and M196's words (`CLOUD-MESSAGES.md`). A new section, category `twin`, claimed first; about two hours, uncounted, the reading pushed before the runs, no page code.

* The cause first: which element changed size and what was scrolled at each shift. `#battery-banner` and `#tilt-alert` are tested first. If only the test's own scroll does it, with the shift seen, it says so and stops.
* A ready scene: 3.399.AE's `void_tries.py` cases. Tries with a click for Turn left that hit something else, of 20, new page / old: `h1-turns` 8/12, `bar-search` 9/12, `home-key` 6/14, `home-touch` 2/4, `goals` 0/0 (simulator, cloud container, Chromium). Most hit the camera view (pad down), some Look left (pad up).
* What the code says can move it: `ros-alignment/3.399-twin-ux.md`, "What can move the pad's own STOP".
* The report and a design in a few lines go to session management; page code waits for its word.

Then `why.stopped`. W, F, G, H, Y and Z wait.

## Questions open

None of ours. The deploy of 3.399.AE needs the user's own yes; session management asks.

## Quota

The user's reading: 76% at 01:11 UTC, January 1. Reset January 2, 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker | step | estimate | started | ended | outcome |
|---|---|---|---|---|---|---|---|
| 12-29 | five before me | two sessions | 3.399.AA to AD | -- | 12-29 07:17 | 12-30 12:23 | on `dev`, AD at `d03318af1`; AD's S1 FAILED |
| 12-31 | four | session_01JbXvZqvAR34516e8YAW5Ad | 3.399.AE | 3 h to the count, then 4 h | 14:45 | 01-01 01:44 | on `dev` `aae5f9135`; P2 `turn-remap-r3` FAILED, S1 `home-touch` NOT MET |

## Learned

* Recount from the rows with code of your own; it takes minutes.
