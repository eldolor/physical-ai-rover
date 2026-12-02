# Spec review: twin (3.303.E, 2026-12-02)

Scope: `docs/twin/ARCHITECTURE.md` (636 lines) and
`docs/engineering/twin/ENGINEERING.md` (358 lines, 74.7 KB). Read-only; no
spec was edited by this review. Written to a new file because
`docs-review/SPEC-REVIEW.md` holds an earlier review.

**Depth.** The architecture spec was read in full. The engineering spec was
read in full only through line 125 (Implementation and the two Interfaces
tables); lines 126-358 were sized and grepped, not read sentence by sentence.
Anything about those lines is UNCONFIRMED.

## 1. Summary

The architecture spec is clean on WHAT+WHY: decisions each carry a rejected
alternative, and the numbers it states (the 3 s cadence is marked dated) are dated or commitments. The engineering spec supplies HOW but in
cells of 1-6 KB that read as run-on prose, which hides which sentence is a
constant, a decision or a test pointer. Most important defect: the
Interfaces tables are unreadable as tables (12 rows over 1.5 KB; `GET
/mission/status` is 6 KB, `GET /battery` 4 KB), so a reader cannot find a
constant or the route's contract.

## 2. Linter results

`python tools/spec_lint.py --strict`: 0 errors, 0 warnings.

## 3. HOW in architecture specs

Nothing needing a move. Checked, kept as legitimate:
- ARCHITECTURE.md:225 "about 3 s ... (dated; not re-measured)": a dated
  measurement inside a rejected-alternative reason, not tuning.
- :313-321 "cap on room-name calls": names the cap without a number.
- Module names appear only as pointers (`tests/test_frame_source.py:121`,
  plan files). `control/health.py` at :620 is a pointer in an open question.
- :89-94 "since 2026-10-05 ... handoff 3b": history of a decision, fine.
Minor nit (S): :112-114 lists what was deleted (JS frontier explorer, raycaster);
that is the decision's context, keep.

## 4. Restatement and HOW-detail in the engineering spec

- ENGINEERING.md:22 (`index.html` row, 1.2 KB): z-index values, 100 px
  clearance and iOS autocapitalise history are tuning/history stacked in one
  cell. Split into a short row plus "Layout notes" bullets (M).
- :88, :90 (`POST /action`, `/wheels`, 1.6 KB and 2.7 KB): the hold state
  machine is told as one sentence. A procedure with ends-of-hold listed:
  turn into a bullet list under the table (M).
- :100 (`GET /battery`, 4.1 KB) and :112 (`GET /mission/status`, 6 KB): each
  holds several features (poll, liveness, shutdown card; survey row, local VLM,
  return, room prior, late confirmation). Split by feature into subsections
  with the route row kept to one line (L).
- Rationale as decision: :100 "a request to a host that went away
  mid-request may never settle ... an iPhone, live" is a tuning reason, stays.
  :112 "it read 97% against a true 28% live" duplicates ARCHITECTURE.md:326-329
  (the E4 failure); keep one pointer, not the numbers twice (S).

## 5. Verification

Checked by `grep` against code (all matched the spec):
- Constants: `PAN_BADGE_MIN_DEG` 3 (app.js:348), `REMAP_ARM_MS` 4000 / `MIN_GAP`
  400 / `SLOW` 20000 / `GIVE_UP` 60000 (812-815), `HOLD_START_MS` 300,
  `LOOK_HOLD_STEP_MS` 150 (1933, 1948), `BATTERY_*` 5000 / 1000 / 15000 /
  3000 / 2000 / 15000 / 2 / 20000 (2819-2920), `ROBOT_QUIET_MISSES` 2,
  `SOURCE_ERROR_CHARS` 100, `WATCHDOG_POLL_MS` 500, `WATCHDOG_SLOW_TICKS` 4,
  `LATE_MAX_ERRORS` 5, `PARSE_DEBOUNCE_MS` 250, `PARSE_RETRY_MS` 3000,
  `PARSE_RETRIES` 3 (request.js:12-16). Look step +/-10 and tilt +/-5, limits
  90 and 30 (app.js:1943-1945).
- Routes exist: `/safety/tilt/clear`, `/power/shutdown`, `/world/remap`,
  `/world/nogo`, `/sim/house/random`, `/teleop/frame` (robot/server.py), and
  `/schedules` (control/brain_server.py:2499).
- `ui.css:20` is the shared `:root,` selector list the spec cites.
- All test files named in lines 1-125 exist.
- Dead-code claim (this section, 3.303.D): `fetchDistance()` removed; the
  ENG row now says the twin does not call `GET /distance`, which the robot
  server still serves (server.py:2748).

Mismatches:
- ENGINEERING.md:5 `verified: 2026-10-02` while the body describes work to
  2026-12-01 (3.247, 3.292). Known and deliberate (3.298 "not earned"); do not
  bump without a full read. UNCONFIRMED whether lines 126-358 still match.
- ENGINEERING.md:15-16 says FEATURES.md sections 1, 3, 4 were checked on
  2026-10-02: UNCONFIRMED, not re-checked here.

## 6. Pair, boundary, coverage, duplication

- Pair: every decision in ARCHITECTURE.md with a built part (tilt guard,
  battery ladder, shutdown, hold-to-drive, liveness, plain-words find) has an
  Interfaces row in ENGINEERING.md. "Rooms prior" and "Last seen" both have
  rows (:112, :120). No contradiction found in the sections read.
- ARCHITECTURE.md:618-623 says the health line re-implements `control/health.py`'s
  verdict; boundary owner is operations. Fine and already an open question.
- Duplication: the E4 coverage failure appears in both specs (see 4).
- Coverage: not checked beyond `web-twin/` files named in the table; `web-twin/js/`
  modules listed at :54-68 were not each opened (UNCONFIRMED complete).

## 7. Fix list (most misleading first)

1. Split `GET /mission/status` and `GET /battery` rows into subsections by
   feature (L).
2. Move the hold state machine (`/action`, `/wheels`) into a bulleted list
   under the table (M).
3. Trim `index.html` and `ui.css` rows; move layout and token notes to bullets (M).
4. Drop the duplicated 97% / 28% coverage figures from :112; point at
   ARCHITECTURE.md and 3.70 (S).
5. Read lines 126-358 and re-earn `verified:` (L, deliberate, not this step).

## 8. Checked and found correct

Constants and routes listed in section 5; spec_lint clean; the architecture
spec's decision/rejected structure; all test-file pointers in lines 1-125.
