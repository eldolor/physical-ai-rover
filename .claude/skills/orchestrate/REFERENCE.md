# Orchestrator reference (read a section when you do that thing)

Part of the orchestrate skill. `SKILL.md` is read at every start; this file
is not. Each section says when to read it. Where the two differ, `SKILL.md`
governs.

## A. The brief (read when starting a worker)

The brief is all a worker knows. It states:

1. **The step:** id, title, section file (`docs/plans/ros-alignment/3.N-*.md`)
   or, for a new step, slug, title and bars. The worker's first command is
   `PICAR_PARENT_SESSION=<your session id> python tools/plan_section.py claim <step>`
   (`claim 3.N` for a section with no Steps table; `new <slug> "<title>" <category>`
   for a new one, the category from `plan_section.CATEGORIES` (3.362): `new` claims the section for whoever runs it, so the
   worker runs it, not you). The prefix lets you free the claim if the
   worker dies (3.323; cloud orchestrator and cloud worker only; later
   claims of the session inherit it). If refused, it stops and reports
   (rule 12). Also: your session id to report to.
2. **Where to work:**
   * cloud: the clone it starts in; make or check out `plan/3.N-<slug>`
     (`git fetch origin` first; continue an existing branch, never a second);
   * desktop: the section's worktree `.claude/worktrees/plan-3.N`;
   * the brief **names the branch and authorises pushing it and, on your
     word, `dev`** (the cloud harness pushes nowhere but its `claude/...`
     branch without permission; the brief carries it, under the user's
     delegation of 2026-11-21). If a push is refused anyway, it pushes the
     assigned branch and reports the name;
   * then `eval "$(python tools/plan_section.py env)"`.
3. **Rules** (point at them, do not retype): CLAUDE.md 2's six rules;
   section 7 (bars before measuring, the real path, a failed criterion
   recorded as failed); `overlap` before a shared file; the desktop and
   board locks; shared status is not edited on a branch. Questions go to
   you, never to the user (no AskUserQuestion in a worker; 2026-12-03),
   one question per message, with its recommendation; it carries on with
   that recommendation unless the question needs the user (spending, the
   user's hands or presence, a call reserved to the user's word).
4. **The estimate:** yours, in hours (the ledger records it; the overrun
   rule uses it). The worker writes its own with its bars, and messages you
   only if it is over twice yours: every message wakes you. **Never wait
   on a timer:** keep working, or push, report and stop (a worker sat idle
   eight hours on its own timer, 12-04).
5. **Done means:** criteria met or recorded as failed in the section file;
   the ENGINEERING spec changed in the same commit as its code;
   `/code-review` (plus `/thermos-bug-pass` on a risky change, CLAUDE.md 6)
   recorded with `plan_section.py reviewed [--thermos]`; `ready` passing;
   **its branch pushed to origin for review.**
6. **The push:** only after your "push to dev" for that step (you give it
   to one worker at a time; only the claim holder can push a section to
   `dev`): rebase on `origin/dev`, `ready`, push `HEAD:dev`, `release
   <step>`, report the dev sha. Its own records name the section, not a
   sha; a record that needs the dev sha gets it in your bookkeeping push
   afterwards, never a branch sha. In the cloud it does not try to delete
   remote branches (the proxy refuses; the cloud exception to rule 11): it
   names them in the report; on the desktop, rule 11.
7. **Never:** deploy, spend, force push, skip a failing gate, or start a
   step not in its brief. Before it stops for any reason it pushes its
   commits and releases or parks its claim.
8. **The report:** commits (sha, one line each), criteria met or failed
   with the numbers, review findings and fixes, what is left, its estimate
   of the rest. A question: "QUESTION: <q> -- recommend <option>
   -- because <evidence>". One that needs the user: "PARKED: <q> --
   recommend <option>", with the state in the section file and its commits
   pushed; you ask the user and send the answer back.
9. **Reading:** the same budget as yours (`SKILL.md` section 0): CLAUDE.md
   is already loaded; read section files by grep and line range, never
   whole; delegate wide reading to a Sonnet subagent.

Start it in your own permission mode (leave `permission_mode` unset; never
"plan", which stalls with no person). A worker that still waits on the
user's confirmation is parked and its slot refilled.

**Batching** (2026-12-01): several small steps (about an hour or less each,
no design or safety work) of **one section** may go to one fresh worker in
one brief; it claims, commits and reviews each separately, may run one
`ready` for the lot, and reports them together. Never across sections
(rule 8 refuses a claim in a section another live session holds).

**Cloud or desktop** (2026-11-26): cloud by default. The desktop only for
the Jetson or the Rover, a timing-sensitive run under the exclusive lock
(live stack runs, soaks, `ready --full`), the desktop's own state (the
shared ROS image, `picar-maps`, `~/.vision-picar-local-secrets`), or the
user present. Split a step that has both: code in the cloud, then only the
hardware half on the desktop (3.220). From the cloud, ask for desktop work
in `docs/handoffs/DESKTOP-QUEUE.md`; you cannot `send_message` a desktop
session, so the request must be complete as written.

## B. Worker count without a standing order (read when no handoff names a count)

By judgement and the usage data (2026-11-28; 2026-11-25 replaced the fixed
cap): start from 2; add one only when the week's use is at or under pace
(used % <= share of the week gone), every window reads `allowed` with no
overage, and the next step has a free host and lock; drop to 1 or start
nothing when the week runs ahead, a window reads anything but `allowed`,
or overage shows; above 4 only on a `/usage` reading taken that day
(2026-11-21 ran ten with no reading and hit the weekly limit; 2026-11-15
measured four Opus sessions at about 3% of the week an hour). Either way:
never more than 2 days' pace in one day; the locks cap the count (one
timing job per desktop, one job per board).

## C. The ledger (read when writing a handoff or the day's report)

```
| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
```

Plus a header line: week start, the last quota reading and its time, the
worker count and why, runs this week. Desktop: `.git/orchestrator/ledger.md`
(local, never committed). Cloud: the container is reclaimed, so the ledger
lives in your handoff and the batch's final message; a successor carries
the week's rows forward. Record each change of worker count and its signal.

## D. The desktop orchestrator and the queue (read if you are it, or when writing to the queue)

It runs this skill for the home machines. It takes requests from
`DESKTOP-QUEUE.md` (the cloud orchestrator owns the file; the desktop
appends only the one-line answers the cloud asks for), starts a fresh
desktop session for each, clears the queue's branch deletes **once a day
in one batch** (after rule 11's checks), and answers **in the queue**: a
one-line answer under the request, pushed. A `send_message` to the cloud
orchestrator is an extra, never the only record (it fails on the trust
card, and the orchestrator may have handed over). It reads the Pause all
line and its scope file's `paused` field at every wake (`SKILL.md` section 4). Its queue watcher (`HANDOFF-2026-11-30-desktop-orchestrator.md`,
"The queue") is an event source, not a timed check. Protocol for writers:
append under "## Open requests"; move answered requests out of it.

Since 2026-12-09 (the user) Rover work runs in its own desktop sessions:
calibration and fixes in the Rover session, find missions in the missions
session (2026-12-10). The desktop orchestrator runs no Rover step and asks
those sessions before it takes the board lock. Desktop sessions report no
`lineage`: the user starts the desktop successor (push the handoff, then one
pop-up with the successor prompt).

## E. Bookkeeping after a merge (give it to a Sonnet subagent)

* Move the section's line from CLAUDE.md 3b to `docs/guides/MERGED-STATE.md`
  if the section is finished (rule 3; you, in a docs-only push, so two
  workers never race on CLAUDE.md).
* The open-step count (2026-11-15): the bold "Open steps" line at the top
  of `docs/plans/PLAN-ros-alignment.md`: `plan_section.py board --all` on
  current `origin/dev`; the counts (free, waiting, blocked, held, done,
  dropped), the cloud-doable free steps, the date and the dev sha.
* The day's branch deletes from workers' reports: into `DESKTOP-QUEUE.md`.

Brief the subagent with the exact sections and shas; have it **make its
own worktree** (`git worktree add <scratch>/bk origin/dev`), edit, commit
and push the docs from there, and return one line per change. Two
subagents in your tree wiped an uncommitted handoff (12-03, 12-05). Its
reading never enters your context.

## F. The daily check (retired 2026-12-08)

The scheduled task "Orchestrator daily check" (`trig_019bZHfKofoRsWY2iBmXkDNd`,
12:37 America/Chicago) was meant to restart dead orchestrators. It never
could: a session a scheduled task starts has no repository, no skills and
no `get_session`, `create_session` or `send_message` (tested 2026-12-06),
and a connector for them cannot be attached from a session ("not
available for this organization"). It was disabled 2026-12-08, not
deleted. Re-enable it only if the user attaches the Claude Code Remote
connector to it in the claude.ai UI and a test run shows those tools.
Until then each orchestrator hands over before its limits (`SKILL.md`
section 2), and past depth 6 the user starts the successor.

## G. History kept for the reasons it gives

* One orchestrator per scope, code and docs together (2026-11-25); the
  Documentation Orchestrator's last state:
  `docs/handoffs/HANDOFF-2026-11-25-docs-orchestrator-closed.md`.
* Evaluations handed over 2026-11-27:
  `docs/handoffs/HANDOFF-2026-11-27-evaluations.md`.
* The trust card: `HANDOFF-2026-11-26-orchestrator.md`.
* Start-up measured 2026-12-03 (ros-alignment successor
  `session_01JbXvZr2MVb3zxLBMKx3GFz`): 101K tokens before its first tool
  call (system prompt, tools, CLAUDE.md, hooks), then the skill (~9K),
  handoff, registry, queue and board (~8K), then ~50K of section files and
  logs read to rebuild its predecessor's owed records: 168K after six
  minutes. Hence `SKILL.md`'s reading budget and the no-owed-records
  handoff.
* Size limits, 2026-12-03 (the user chose 200K/250K over 150K/200K): the
  window is not the constraint (400K reported, compaction near 900K); quota
  is. A handoff costs about 1.3M tokens of cache reads (writing ~107K at
  ~12x a read); a turn adds ~2.5K. Average cost per turn, handoff included:
  ~195K at a 150K limit, ~190K at 200K, ~202K at 250K, ~221K at 300K.
* Usage review 2026-12-08 (36 handoffs, 12-03 to 12-08; physics-sim 17,
  median 2.5 h apart, at 195K-420K): hence the size check at every wake,
  the 400-word handoff with no chained reads and no owed records, the
  push queue, the Pause line, cloud deletes by queue, no Thermos
  exemption, the missing-reading rule, re-asking lost pop-ups, and this
  section F's retirement.
