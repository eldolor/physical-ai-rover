# Handoff 2026-12-04b: cloud orchestrator (ros-alignment scope)

From session_01JbXvZrixzjLJ63U3enMgcc at ~270K tokens (over the 250K limit), 2026-12-04 ~11:45 UTC. Read the
orchestrate skill (origin/dev), CLAUDE.md and this file. `HANDOFF-2026-12-04a-...` is history.

## Standing orders in force

* **ONE cloud worker at a time** (the user, 2026-12-04 ~00:40 UTC).
* The user, 2026-12-03: proceed on the orchestrator's recommendations; ask only spending, the user's hands or
  presence, or a call reserved to the user (`allow`, `release --force`, a model change). One AskUserQuestion per
  question, recommendation first; push notification first. Workers never ask the user.
* Never approve the trust card. Never a force push (a rebased branch is re-pushed under `-rN`).
* Size limits 200K (hand over) / 250K (no new batch).

## Running

| worker | step | model | started | est | state |
|---|---|---|---|---|---|
| session_01JbXvZraupCv5pcEivkSD9W | 3.305.F `ready` runs the sweep pins when `brain/explore.py`, `frontier.py` or `room_labels.py` change | sonnet | 03:06 | 2 h (+1 h) | branch `plan/3.305-f-sweep-pins-gate` (b2efd7ff7 bars, 1c81d8fd5 change); bars a, b, c, e met; (d) a real `ready` on a branch touching explore.py being re-run; then /code-review, `ready`, report. It sat idle 03:14-11:32 waiting on its own timer; nudged at 11:32, moving again. |

**3.305.F needs a second opinion before "push to dev"** (a gate change): fresh Sonnet reviewer with the diff and the
section file's F bars, not your conclusion. On merge: bookkeeping by subagent (claim 3.305 for the section-file row
yourself if the subagent cannot; see Learned), archive the worker, slots to 0 (nothing else cloud-doable).

## Decisions today (the user)

* `allow 3.308.A --session s-3a97f5` (yes): 3.307.B2's `planner: "off"` yaml line inside 3.308.A's claim.
* 3.307.C real-call spend: "Not now" (03:10), then (11:40) **a smaller run after the MuJoCo body lands
  (3.329.B): ~5 houses on that simulator, $5 cap**, to see whether a real model beats the rule before spending more.
  Recorded in its row (depends on 3.307.B2, 3.329.B). The user is evaluating simulators (3.329: MuJoCo chosen in A1)
  and plans to lean on them; a physics simulator does not replace C (it measures goal choice, not contact).

## Landed under this id (12-04)

| step | dev sha | note |
|---|---|---|
| 3.307.B2 | 8739b5fe9 | planner key off; W2's every-mission call clause FAILED (115/118), rest met; second opinion MERGE WITH NOTE; live pair + driven check queued for the desktop |

Records done: `4ef5216e2` (MERGED-STATE, CLAUDE.md 3b, open-step count, queue request), `61d8b6e60` (row done),
3.307.C rows. Worker archived.

## Session cleanup (the user asked, 11:40)

Archived 10 finished ros-alignment desktop workers (11-23 to 11-27: 3.224/3.225, 3.222, 3.221, 3.140, 3.216, 3.136.B,
3.207, 3.205.B, the Jetson ROS rebuild, 3.211.C). Each record showed `unarchived_epoch` 5-9: the desktop app seems to
reopen bridge sessions, so they may come back. Checked back to 11-16: all else archived. A Sonnet subagent of mine
was paging before 11-16 when I handed over; if its result did not reach a handoff, re-run that check. Not mine and
left open: Y16 (body-agnostic), desktop sessions, the user's own app sessions.

## Desktop

DESKTOP-QUEUE top request (03:10 UTC): 3.307.B2's live pair + driven ground-truth check; deletes of
`plan/3.307-b2-wire-planner{,-r2}`. Earlier: 3.288.G's G5 live run.

## Quota

five_hour `allowed`, no overage (11:40 UTC). No weekly reading.

## Ledger (cloud, this id)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-04 | ...teHGmtF -> ...rixzjLJ | ...sLhpz5D | 3.307.B2 | opus | 4 h (5 h own) | 01:35 | 03:02 | W2 clause FAILED, rest met | 8739b5fe9 |
| 12-04 | ...rixzjLJ | ...raupCv5 | 3.305.F | sonnet | 2 h | 03:06 | -- | running (stalled 8 h, resumed) | |

## Learned

* A bookkeeping subagent runs in the orchestrator's own working tree: never commit there while one runs. The
  pre-push hook refuses section-file edits without a claim: claim the section (`claim 3.N`), push, `release`.
  Check a subagent's "done" against the file (it reported a row marked done that was not).
* A worker that says "I'll check in N minutes" goes idle and waits forever; briefs should say "never wait on a
  timer; keep working or report".
* `release --child` works only for the worker's parent: workers started by a predecessor cannot be freed by you.
