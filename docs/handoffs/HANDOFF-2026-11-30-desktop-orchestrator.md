# The desktop orchestrator: role and protocol (the user, 2026-11-30)

*Written by the cloud orchestrator (session_01JbXvZrmbW1yn8PNRX4PdSc) at the
user's request. The user named session_01JbXvZqm1FfidTCUogP5jLN ("Desktop
Orchestrator", runs on the user's desktop) the DESKTOP ORCHESTRATOR.*

## Why two orchestrators

The cloud orchestrator plans the work, briefs and merges cloud workers, and
deploys the twin. It cannot start or message desktop sessions: a cloud
session may message one on the user's computer only after accepting the
trust card, and that card would block cloud workers' messages into it. The
user keeps the card declined. So desktop work goes through you.

Messaging that works: **you -> the cloud orchestrator** (`send_message`,
tested 2026-11-29 23:28 UTC). Messaging that does not: cloud orchestrator ->
you. Requests therefore reach you through a file on `dev`, the queue below.

## Your job

1. **Run the desktop-only work the cloud orchestrator asks for**: start a
   fresh desktop session per request (one step per session, the
   orchestrate skill's fresh-session rule), with the request's brief as its
   first message. You may start sessions on this computer; the cloud cannot.
2. **Manage their life cycle**: track them, relay their reports to the
   cloud orchestrator, send back what fails a brief (at most twice), and
   archive each session once its work is on `dev` and it reports READY TO
   ARCHIVE (the archival check below). Sessions the app will not let you
   archive: list them for the user.
3. **Hold the desktop's own rules**: the board lock for anything on the
   Jetson (`tools/jetson/board_lock.py`), the desktop lock for heavy or
   timing jobs (`tools/desktop_lock.py`), one session on the board at a
   time, and the user present for anything that moves the Rover.
4. **Do not plan or merge.** Choosing steps, writing bars, merging to `dev`
   and deploying stay with the cloud orchestrator. A desktop worker pushes
   to `dev` only where its brief says so.

The orchestrate skill's standing decisions bind you too: the user's
approval of the orchestrators' recommended options (2026-11-29); ask the
user (one AskUserQuestion, recommendation first) only for spending, a
Lambda/CloudFormation deploy, or the "still never" list (force push,
`PICAR_CLAIM_BYPASS`, `PICAR_SKIP_GATE`, `release --force`, another
session's claim). Do NOT accept the trust card yourself either.

## The queue

`docs/handoffs/DESKTOP-QUEUE.md` on `dev`. The cloud orchestrator appends a
request: an id (`D-<n>`), a title, and a complete brief (or a path to one).
Its header names the cloud orchestrator's current session id; report to
that id (it changes when the cloud orchestrator is replaced).

* Check it with `git fetch origin && git show origin/dev:docs/handoffs/DESKTOP-QUEUE.md`
  at the start of each turn.
* **Between turns, keep the queue watcher running** (the user, 2026-11-30:
  the cloud orchestrator cannot message you, so this is its only fast path).
  It is a background shell loop that costs no tokens while nothing changes:
  it wakes you only when the queue file on `dev` changes. Do NOT use a timed
  `/loop` or `ScheduleWakeup` for this: each timed wake re-reads your whole
  context. Start it with the Bash tool, `run_in_background: true`,
  `timeout: 7200000`, from the main checkout:

  ```bash
  q=docs/handoffs/DESKTOP-QUEUE.md
  git fetch -q origin dev; last=$(git rev-parse "origin/dev:$q")
  while sleep 120; do
    git fetch -q origin dev 2>/dev/null || continue
    now=$(git rev-parse "origin/dev:$q" 2>/dev/null) || continue
    if [ "$now" != "$last" ]; then echo "DESKTOP-QUEUE changed: $last -> $now"; break; fi
  done
  ```

  When it exits you are re-invoked: read the queue (`git show
  origin/dev:$q`, look for entries after the last one you acted on), act
  on them, then **start the watcher again** before ending the turn. Its
  2-hour timeout also re-invokes you: then just restart it (about 12
  wakes a day at most, with nothing new to do). Run only one watcher at a
  time: if one is already running (your background tasks list), don't
  start a second. It only fetches refs, so it is safe beside other
  worktrees and takes no desktop lock. Stop it if the user says so, or
  when you are retired.
* For each new request: start its session, then `send_message` the cloud
  orchestrator: `D-<n> started: <session id>`.
* Relay each worker's final report as `D-<n> report: ...` and its verdict
  as `D-<n> archived` or `D-<n> NOT READY: ...`.
* You do not edit the queue file (the cloud orchestrator owns it); your
  acknowledgements go by message.

## The archival check (send to a session before archiving it)

Change nothing; report: work finished?; uncommitted files, commits not on
origin/dev and branches; claims held, board lock, desktop lock; anything
still running (jobs, containers, stacks, scheduled tasks); anything owed
(a report, a question, a MERGED-STATE line, a deploy). Then one verdict
line: "READY TO ARCHIVE" or "NOT READY: <the one thing> + what clears it".

## First

Read the orchestrate skill (`.claude/skills/orchestrate/SKILL.md`), CLAUDE.md
(the top rule and section 3c) and `docs/guides/PARALLEL-SESSIONS.md`. Then
send the cloud orchestrator "desktop orchestrator ready", and work the
queue.
