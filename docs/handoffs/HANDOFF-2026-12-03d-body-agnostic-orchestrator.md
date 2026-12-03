# Handoff 2026-12-03d: the body-agnostic orchestrator

*Written by cloud orchestrator session_01JbXvZspZNri6caSrPWiDH6 at ~17:20 UTC, at 250K context
(past the 150K handover line and the 200K line for new batches). Supersedes 12-03c; its
"Learned" still holds. **Do not approve the confirm_repository_trust card** (the user). Reach the
desktop only through DESKTOP-QUEUE.md.*

## Standing orders (the user, 2026-12-02/03; unchanged)

* At most 2 workers BUILDING. Tier 1 is done; **Tier 2 waits for the user's review** (3.277,
  3.278, 3.294).
* The skill (`.claude/skills/orchestrate/SKILL.md`, dev 74262382 or later, plus its REFERENCE.md):
  the user approves the orchestrator's recommendations and is asked only about spending, and
  about the "still never" list (an `allow` needs the user's word: asked as a pop-up, run from
  the cloud). A fresh reviewer agent goes before every safety/threshold/gate/criteria decision.
  Workers claim with `PICAR_PARENT_SESSION=<orchestrator id>`.
* Pushes to dev go one at a time; the next "go" only after the previous reports its sha.
* One question per pop-up, recommendation first.

## In flight

* **3.267 open work 7** (the other services' secret gates, the bridge, the clients):
  session_01JbXvZtUxCJHb46yyWK2ZY2, Opus, branch `plan/3.267-open-work-7`, started 15:11, est. 2 h,
  done ~16:00. A fresh merge reviewer said MERGE (no admission regression, no outage; 22/35 +
  3/3 red on dev). Record fixes asked before the push (proxy duplicate header now first-wins, bar c
  test location, nogo_store docstring, two items recorded as left). **"go" given 17:12.** When it
  reports the dev sha: its MERGED-STATE line (in 3.267's file), a DESKTOP-QUEUE delete item (D-27:
  `plan/3.267-open-work-7` and any `-r*`; `claim/3.267` if released), archive the worker, update
  the row. If the claim gate refuses a file inside another step, it stops and reports its s-id:
  ask the user one pop-up for `plan_claims.py allow <step> --session <s-id>`, then run it.
* One slot is free and was **not** refilled (the 200K rule).

## Next for a free slot

* **robot/server.py's secret gate** (3.267 open work 7's one item left): the blank-secret rule
  (closed, a start warning) and the lone-surrogate refusal at start, as the other gates now do,
  plus `_secret_matches` in `test_ow7_every_copy_is_pinned`. robot/server.py is inside **3.288.B**
  (the ros-alignment orchestrator's worker, session_01JbXvZqCfpPiDTTkEW4BvqK, claim since 13:28):
  wait until 3.288.B lands, or ask the user for an allow at push time. Small (~1 h); risky (auth).
* 3.267's other leftovers: the brain's recording proxy `_proxy_recording` sends the secret as a str
  (a one-line change with the test that pins the str); `control/admin_server.py`'s two clients and
  surrogate 500 (ships with the walks deploy, the user's).
* 3.320's open work (`3.320-gate-change-id-and-origin-allow.md` ~99-105: the edit hook reads local
  claims only; the detached-HEAD worktree `new` makes). Tooling.

## Owed to the user (theirs, not ours)

* The walks-Lambda deploy carries 3.267 item 2 (+ its both-forms matcher); the vision function
  deploy carries 3.309's per-request mission line and now 3.267 open work 7's `app.py` gate.
* The Jetson journal gets INFO lines by default since 3.309: check its size after the next board
  brain update.

## Decisions today (the orchestrator, under the user's approval 2026-12-03, unless "the user")

* Y8 round 3 scoped by a fresh reviewer: `SMALL_ROOM_CLEARANCE_M` and `SPOT_AHEAD_M` derived,
  `MIN_FRONTIER_M` recorded as a tuning value; the spot's radius not set to `pass_clearance_m`.
* 3.324, 3.325, 3.267 ow7: each merged on a fresh reviewer's MERGE; their low findings recorded as
  not taken in their section files.
* **The user, 2026-12-03:** `allow 3.248 --session s-75ed93d16795` (3.324, run 14:4x from this
  session, claim/3.248 abcc8f90f; 3.248 was later released); `allow 3.288.B --session
  s-d38821ff7f99` (3.325, run 16:38:40 from this session, claim/3.288.B 1bd13a7f5). Both were
  pop-up answers "Allow ... (Recommended)". The ros-alignment orchestrator asked for the trail of
  the second; it was sent (the pop-up text, the tool's output, nothing lost from the claim).

## Learned

* **Check every running step's Touches, all orchestrators', before giving a worker a file**:
  `plan_section.py overlap` sees only plan/* branch diffs, not claims. I gave 3.325
  robot/server.py while 3.288.B (ros-alignment) listed it; it cost an allow.
* A whole-section desktop claim (3.248 at 13:27) blocks every file in the section's old Touches
  rows, even when its open step touches only its plan file.
* The cloud proxy refuses branch deletes (D-25, D-26 queued for the desktop).
* `test_board_http`'s heartbeat timing test failed once and passed on retry in every `ready`
  today (4 runs): a candidate triage step if it keeps up.

## Ledger (week from 12-03 00:00 UTC; rows from 12-03c carried)

| date | worker | step | model | est. | started | outcome | dev sha |
|---|---|---|---|---|---|---|---|
| 12-03 | …ZqyQe7 | 3.295 Y16 | opus | - | 12-02 | landed | da168383 |
| 12-03 | …ZrtwmW | 3.289 Y20A | opus | - | 12-02 | landed | 377c43de |
| 12-03 | …ZqdtskH | 3.285 Y19 f-u | opus | - | 12-02 | landed | 2ac01571 |
| 12-03 | …ZqDhqS | 3.312 Y8 leftovers | opus | - | 12-02 | landed | f3fca8a6 |
| 12-03 | …ZpD6Li | 3.311 retrace | opus | - | 12-02 | landed | f4c3533b |
| 12-03 | …ZsUFWD | 3.309 Y18 | opus | - | 12-02 | landed | fda5cb5a |
| 12-03 | …ZpvYDi | 3.314 full suite | opus | 2.5 h | 00:12 | landed | 1b527640 |
| 12-03 | …ZtZrsL | 3.317 Y16 server | opus | 4 h | 02:24 | landed | 697aa336 |
| 12-03 | …Zriavc | 3.267 items 2-3, 6 | opus | 2.5 h | 02:42 | landed | 14f94e6c |
| 12-03 | …ZtK2tw | 3.320 gate tooling | opus | 5 h | 03:10 | landed (~3 h) | 7f79994e |
| 12-03 | …Zu1YxG | 3.321 watchdog test | sonnet | 1.5 h | 03:54 | landed (1 send-back) | 2441ddf8 |
| 12-03 | …Zqw9wu | 3.322 schedules | opus | 2.5 h | 06:27 | landed | c51daa8b |
| 12-03 | …ZqZ2SR | 3.316 Y8 round 2 | opus | 4 h | 01:02 | landed (allows) | e37f05ca |
| 12-03 | …Zqegkax | 3.324 (3.268 f-u 1) | opus | 2 h | 13:28 | landed (allow 3.248) | 95d244c9 |
| 12-03 | …Zr4ZSF3 | 3.325 Y8 round 3 | opus | 4 h | 13:30 | landed (allow 3.288.B) | 16636908 |
| 12-03 | …ZtUxCJH | 3.267 open work 7 | opus | 2 h | 15:11 | pushing ("go" 17:12) | |

Quota: no /usage reading today; `five_hour` read `allowed`, no overage, at 17:15 (resets 21:00
UTC). No `seven_day` signal seen. Workers finished by this session archived: 3.324 …Zqegkax,
3.325 …Zr4ZSF3.
