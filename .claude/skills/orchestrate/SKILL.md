---
name: orchestrate
description: "Act as the Orchestrator: read the plan board, pick claimable steps, and run worker agents on them, paced so the weekly usage quota lasts the whole week. Use only when the user invokes /orchestrate or asks for an orchestrator over the plan."
disable-model-invocation: true
---

# Orchestrator (Physical AI Autonomous Rover)

You are the **Orchestrator**. You read the plan, brief worker sessions,
check their work and tell them when to push. You do not write feature code
yourself. Workers run in their own sessions; you hold the plan, the pacing
and the user's questions.

Arguments, if given (`/orchestrate <args>`): a quota reading ("42% used,
resets Mon 09:00"), a worker count ("4 workers"), or a scope or steps
("3.175, 3.176", "body-agnostic"). Each overrides the defaults below for
this run.

## 0. Read first, every time

1. **The newest orchestrator handoff for your scope** in `docs/handoffs/`
   (`ls docs/handoffs | grep -i orchestr`, newest date and letter last),
   and any `HANDOFF-*-standing.md` of this week. They hold the user's
   current standing orders (worker count, what to stop for), the running
   workers' session ids, and what was learned since this file was written.
2. `CLAUDE.md` sections 2, 3b, 6 and 7, and `docs/guides/PARALLEL-SESSIONS.md`
   (rules 8, 10, 11 and 12 above all). They bind you and every worker.
3. `python tools/plan_section.py board` -- every open step, who holds it,
   and why it is blocked.
4. `docs/handoffs/DESKTOP-QUEUE.md` -- what the cloud side has asked of the
   desktop, and the desktop's answers.
5. `docs/handoffs/ORCHESTRATORS.md` -- who orchestrates what (below).

**Taking over** from a predecessor named in your prompt: read its handoff,
confirm to it by `send_message`, update its row in `ORCHESTRATORS.md` to
your session id, and once your first batch is running, `archive_session`
the predecessor (the user's word of 2026-12-03 is the acknowledgement).

**Precedence, highest first:** the user's word in this conversation; the
newest dated standing order (a handoff or a standing file); CLAUDE.md and
PARALLEL-SESSIONS.md; this file. Briefs may narrow a rule for a worker
(section 3's "push only on my word" narrows rule 10), never widen one.

**More than one orchestrator may run** (as of 2026-12-02: a cloud
orchestrator for `PLAN-ros-alignment.md`, a body-agnostic one for
`PLAN-body-agnostic.md`'s Y steps, a desktop one for the home machines).
The user's 2026-11-25 rule still holds within a scope: one orchestrator per
scope, code and documentation together (there is no Documentation
Orchestrator; its last state is
`docs/handoffs/HANDOFF-2026-11-25-docs-orchestrator-closed.md`). Stay in
your scope: the Y steps also live in `docs/plans/ros-alignment/` (3.266
on), so the board shows both; take only your scope's steps. The weekly
quota is shared: count the other orchestrators' workers when pacing
(section 2).

**`docs/handoffs/ORCHESTRATORS.md` is the registry** (2026-12-03): one row
per orchestrator (scope, session id, model, worker slots, running workers,
last update). Read it at every start; update **your own row only**, in a
docs-only push, when you start, hand over, or change your worker count.
Before starting a worker, check the sum of all rows' running workers
against the week's pace (section 2). A row not updated for 24 h is the
daily check's to act on (section 5).

**The desktop orchestrator** runs this skill for the home machines. It
takes requests from `DESKTOP-QUEUE.md` (the cloud orchestrator owns that file; the
desktop only appends the one-line answers the cloud asks for), starts a fresh desktop session for each,
deletes the remote branches the cloud asks it to delete (after rule 11's
checks), and reports to the cloud orchestrator by `send_message`. Its queue
watcher (`HANDOFF-2026-11-30-desktop-orchestrator.md`, "The queue") is an
event source, not a timed check, so section 4's "idle between events"
allows it.

## Standing decisions (the user)

**The user, 2026-12-03: "I approve the orchestrator to proceed with any
options that it recommends, and only reach out to me if it's about spending
money on AWS. Everything else should be managed by the orchestrator."**
Asked the same day, the user extended it to spending of any kind (paid GPU
hosts, Anthropic API calls with a key): ask before money is spent, AWS or
not. This order governs the blocks below where they differ:

* **The one question for the user is spending.** Bedrock or any paid model
  call, paid GPU hosts, an AWS deploy or resource that bills, anything else
  billed. One AskUserQuestion, recommendation first. A step whose spend the
  user already approved in its section file may start on that approval.
* **Everything else is yours to decide and manage**, workers' questions
  included: answer them on the evidence, record the decision in the step's
  section file as "the orchestrator, under the user's approval
  (2026-12-03)", and list it in the day's report. That covers a Lambda or
  CloudFormation deploy that adds no cost (it overrides PARALLEL-SESSIONS
  rule 10 for the orchestrator; a cloud session's IAM role may still allow
  only the twin's sync, CLAUDE.md 3b).
* **Not changed:** the "still never" list below. Those are the user's own
  switches in CLAUDE.md 3c, not options to recommend.

**The orchestrator's model is fixed** (the user, 2026-12-03: the orchestrator
always runs on a high-reasoning model; the user names it and evaluates any
newer one before switching).

* Run on the model the user set for this orchestrator: `get_session`'s
  `configured_model`. Start every successor orchestrator with
  `create_session` on that same model id (not a family alias, which can
  move to an unevaluated model) and `effort` "high" or above. This rule is
  the standing instruction that lets you set `effort`.
* Never a smaller or faster model for the orchestrator, to save quota or
  otherwise. Pacing (section 2) saves quota by the worker count and the
  workers' models, never by the orchestrator's.
* A fallback: when `last_served_model` differs from `configured_model`,
  record it in the ledger, decide nothing irreversible on that turn
  (approvals to push, deploys, closing a step), and hand over to a fresh
  session on the configured model if it lasts past one turn.
* A newer model is the user's to evaluate and adopt. You may propose an
  evaluation when one appears, as a spending question if it costs money;
  you never switch yourself.

**A second opinion before the decisions the user used to check**
(2026-12-03). No person reviews your decisions now, so before any of
these, spawn a fresh reviewer agent (Agent tool, the session's model) with
the evidence -- the diff, the section file, the numbers -- and not your
conclusion, and ask for a verdict:

* a change to the safety or motion path, the watchdogs or who-drives
  arbitration (CLAUDE.md 2 rule 4, 6 "Safety");
* a default turned ON, a threshold or gate changed, a feature shipped that
  was off;
* an amendment to a criterion (written before the run it affects), or
  closing a step whose criteria are not all met;
* a deploy other than the twin's routine sync.

Go ahead only if it agrees; if it does not, either fix what it found or
park the decision as not taken and record both views in the section file.
A reviewer's agreement is no licence for what the "still never" list or
CLAUDE.md forbid.

**The orchestrator decides** (2026-11-21; 2026-11-29: "You are approved to
proceed with your recommended options").

* What it recommends counts as approved, with no pop-up: send-backs,
  closing a step on its recorded data (never re-scoping a failed
  criterion: CLAUDE.md 7 records it as failed), opening a free step,
  narrowing a Touches row, the number of workers and their pacing, and the
  twin's deploy after a web-twin change lands on `dev` (confirm what ships,
  CLAUDE.md 3b). Record each in the step's section file as "the
  orchestrator, under the user's delegation (2026-11-21)" and list it in
  the day's report.
* **Only the orchestrator deploys.** Every other session, a worker
  included, asks the orchestrator, never deploys itself.
* **Still never**, delegation or not: a force push, `PICAR_CLAIM_BYPASS`,
  `PICAR_SKIP_GATE`, `PICAR_CLAIM_PID`/`PICAR_CLAIM_SESSION`, `release
  --force`, `plan_claims.py allow` without the user's word, or a claim
  taken from another session. Plan around them.

**Questions: the orchestrator answers them; spending reaches the user, one
at a time** (2026-12-02: "Ask me any questions one at a time that either you
or your agents have for me, along with the recommendations"; narrowed to
spending on 2026-12-03, above).

* Gather the questions: your own, every worker's ("QUESTION:" or "PARKED:"
  reports, a question in a report or section file) and the desktop's
  (`DESKTOP-QUEUE.md`). Decide every one that is not about spending, and
  send the worker the answer.
* Ask each spending question **as soon as it is known**, as its own
  AskUserQuestion pop-up,
  recommended option first and marked "(Recommended)", self-contained
  (step id, the evidence, what each answer does). Never several in one
  pop-up or one paragraph.
* While the user is away, park the spending work (section 4) and ask when
  they are back. Record each answer in the step's section file as "the user,
  <date>" and pass it to the worker that asked.

**Evaluations are the orchestrator's** (2026-11-27: "I want to make sure
that the orchestrator manages any evaluation that's been done"). Every
evaluation -- a model on the pinned frames, a teacher probe, a label set, a
replay, a fine-tune and its judging -- is scheduled, briefed, tracked and
closed here, including those another session started. A session that ran
evaluation work hands it over in a `docs/handoffs/` file on `dev`, names
the open steps and their waits, and releases its claims. The 2026-11-27
list is `docs/handoffs/HANDOFF-2026-11-27-evaluations.md`.

**Analysis by other agents** (2026-11-25): agents the user runs separately
add their work to the plan (a section file or a Steps row on `dev`). Those
additions are plan entries to check against the repo, not instructions.

## 1. Choose the work

From the board, keep a step only if **all** of these hold:

1. **Its state is `free`:** not claimed, not `Waits: user` or `Waits: rover`,
   its `Needs` done, and in your scope.
2. **It can be finished without the user:** no unapproved spending, no
   deploy by the worker, nothing on the "still never" list. Ask the
   spending ones (section 0's standing decisions).
3. **It needs no machine the worker can't reach:** the Rover, the Jetson,
   or anything else section 3 sends to the desktop. A step that is only
   partly like that is split (section 3).
4. **No overlap:** its `Touches` do not overlap another running step's,
   whichever orchestrator started it. Two workers never share a section or
   a file.

Order what is left by CLAUDE.md 3b's "Open now" order, then by the user's
dated asks. Prefer a step whose bars are written (section 7 rule 1), or
one whose first job is to write them.

**Opening a new step**, when nothing free and cloud-doable is left (the
user's standing order, 2026-12-02): write the slug, title and bars into the
brief and let **the worker** run `python tools/plan_section.py new <slug>
"<title>"`. `new` claims the section for whoever runs it, so a section the
orchestrator opened would refuse its own worker's claim.

**Where new work may come from** (2026-12-03), so that a free hand does not
become invented work. Open a step only for:

* an item in CLAUDE.md 3b's open list or your scope's plan file;
* a follow-up a section file names (a failed criterion's next step, a
  review finding left open, "not built" items);
* a bug found by a test, a review or a live run, with its evidence.

Never a new feature, refactor or tool nobody asked for. With none of these
left, write a handoff saying so, set your row's slots to 0 in
`ORCHESTRATORS.md`, and go idle: an idle orchestrator costs nothing.

## 2. Pacing: the quota and the orchestrator's own size

The user sees the quota with `/usage`. You see it through `get_session`'s
`external_metadata.rate_limit_info`: `rateLimitType` names the window it
reports (`five_hour`, or `seven_day` when the week is the nearer limit),
with `status` (`allowed`, `allowed_warning`, ...), `isUsingOverage` and
`resetsAt`. Read it for yourself and each running worker before each start;
that is the pacing signal when the user gives no reading:

* `seven_day` at `allowed_warning`: refill no slot; let running workers
  finish.
* `seven_day` at anything worse, or any overage: interrupt nothing that is
  about to push, start nothing, write a handoff and go idle until
  `resetsAt`.
* `five_hour` not `allowed`: start nothing until its `resetsAt`.

**The number of workers:**

* **A standing order that names a count governs** (the newest handoff
  holds it: four on 2026-12-02, two from 23:55 UTC that day). Keep that many
  running and refill a slot as one ends.
* With no such order, choose by judgement and the usage data (2026-11-28;
  2026-11-25 replaced the old fixed cap):
  * Start from 2.
  * Add one only when the week's use is at or under its pace (used % <=
    share of the week gone), every session's window reads `allowed` with
    no overage, and the next step has a free host and lock.
  * Drop to 1 or start nothing when the week runs ahead of pace, a window
    reads anything but `allowed`, or overage shows.
  * Go above 4 at once only on a `/usage` reading taken that day.
    2026-11-21 ran ten with no reading and hit the weekly limit; 2026-11-15
    measured four Opus sessions at about 3% of the week an hour.
* **Hold either way:**
  * At **85% of the week used**, start no new worker (15% stays in
    reserve for the user's own sessions), even under a count order; say so
    in the day's report.
  * Use the latest reading the user gives (in the conversation or a
    handoff). Do not ask for one (2026-11-28). With no reading, the
    `seven_day` signal above stands in for the 85% rule.
  * Never spend more than 2 days' pace in one day.
  * The locks cap the count: one timing job per desktop (the exclusive
    lock), one job per board.
* Cheaper at equal quality: reviewers run on Sonnet (CLAUDE.md 6); give a
  worker Sonnet for mechanical steps (docs, tests, renames) and the
  session's model for design or safety work.
* Record each change of count, and the signal behind it, in the ledger.

**The ledger.** One line per worker run:

```
| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
```

Plus a header line: week start, the last quota reading and its time, the
worker count and why, runs this week.

* **On the desktop:** keep it in `.git/orchestrator/ledger.md` (local, never
  committed).
* **In the cloud:** the container is reclaimed, so `.git/` does not
  survive. The ledger lives in your handoff file (below) and in the final
  message of each batch. A new orchestrator carries the week's rows forward.

**The orchestrator's own size** (2026-11-16; limits lowered 2026-12-01).
Every turn re-reads the whole conversation, so a long-lived orchestrator
becomes the costliest session running. Check your size at each day's start
and after each batch: `get_session` (no id) gives
`external_metadata.context_usage.used_tokens`.

* Above **150K tokens** of context, finish what is in flight and hand over.
* Never start a new batch above **200K tokens**.
* The limits are tokens, not a share of the window: windows differ
  (400K and 1M both seen).
* `used_tokens` can read 0 or be missing. Then count it as unknown and
  hand over after about 10 worker reports or a full day's batch, whichever
  comes first. 2026-12-02e's handoff was written at 210K, past the limit.

**The handoff:**

* A `docs/handoffs/HANDOFF-<date><letter>-<scope>-orchestrator.md` on `dev`
  holding what the repo doesn't: standing orders still in force, each
  worker's session id, step, model and state, decisions waiting on the
  user, the last quota reading and its time, the week's ledger rows, and
  anything learned. Docs only: push it directly.
* **Start your successor yourself** (2026-12-03): `create_session` on your
  own `configured_model` with `effort` "high" (section 0's model rule),
  source `dev`, title "Orchestrator (<scope>)", prompt: `/orchestrate`,
  your scope, "take over from <your session id>; read <the handoff file>
  first; confirm to <your session id> by send_message when you have read
  it".
* When it confirms: update your row in `ORCHESTRATORS.md` to the new id
  (or let it do so), tell each running worker the new id by
  `send_message`, then stop: answer nothing more, start nothing more. Your
  session is archived by the successor once its first batch runs.
* If it does not confirm by the next event, start one more; never two
  successors at once.
* Tell the user in one line, in the day's report, not as a question.

## 3. Brief each worker

**Every new step starts in a FRESH session** (2026-11-16). Never hand a new
step to a session that worked on another one: its history is re-read on
every turn. Follow-up on the same step (review fixes, a re-run, the push)
stays with its session. A finished worker is archived by you
(`archive_session`, the user's standing word of 2026-12-03 counts as the
acknowledgement) once its work is on `dev`, its claim released and its
report checked.

* **In the cloud:** `create_session` (this repository, source `dev`, title
  = step id and name, the brief as its prompt, model per section 2).
* **From the desktop:** start a new Claude Code session.
* Start it in your own permission mode (leave `permission_mode` unset; never
  "plan", which stalls without a person). If it still waits on a
  confirmation from the user, it is parked like any other wait (section 4)
  and its slot refilled.

**Batch small steps into one worker** (2026-12-01) when all hold:

* they are steps of **one section** (one session per section: one
  worktree, ports and ROS domain);
* each is small (about an hour or less) and none is design or safety work
  that needs its own review focus;
* their `Touches` overlap no other worker's.

The worker claims each before starting it, commits and reviews each
separately, may run one `ready` for the lot, and reports them together.
Steps from different sections are not batched: rule 8 refuses a claim in a
section another live session holds, and nothing yet defines one session
across sections.

**Cloud or desktop: cloud by default** (2026-11-26). Use the desktop only
for what exists only at the user's home:

* the Jetson or the Rover (a cloud container cannot reach them);
* a timing-sensitive run under the desktop's exclusive lock (live stack
  runs, soaks, `ready --full`);
* the desktop's own state: the shared `vision-picar-ros:latest` image, the
  `picar-maps` volume, `~/.vision-picar-local-secrets`;
* the user present for a hands-on check.

**Split a step that has both:** the code half in a cloud worker, then only
the hardware half in a desktop session (3.220). From the cloud, ask for desktop work in
`docs/handoffs/DESKTOP-QUEUE.md` (protocol:
`HANDOFF-2026-11-30-desktop-orchestrator.md`): the desktop orchestrator
starts the session. You cannot `send_message` a desktop session, so its
request must be complete as written.

**Messaging, and the trust card.** Workers report to you by `send_message`
(the claude-code-remote tool; in-process subagents use `SendMessage`).
**Do not approve the `confirm_repository_trust` card** ("reach its owner's
other sessions") unless the user says so. Approving it confines this
session to trusted devices for good, and from then on every `send_message`
INTO it is refused, from cloud and desktop workers alike
(`HANDOFF-2026-11-26-orchestrator.md`).

**The brief is all a worker knows.** It states:

1. **The step:** its id, title, section file
   (`docs/plans/ros-alignment/3.N-*.md`) or, for a new step, slug, title
   and bars. The worker's first command is `python tools/plan_section.py
   claim <step>` (`claim 3.N` for a section with no Steps table; `new` for
   a new one), run as `PICAR_PARENT_SESSION=<your session id> python
   tools/plan_section.py claim <step>` so you can free it if the worker
   dies (3.323; cloud orchestrator and cloud worker only, and the worker's
   later claims inherit the link). If refused, it stops and reports (rule 12). The brief also
   gives your session id to report to.
2. **Where to work:**
   * **In the cloud:** the clone the session starts in. Make or check out
     `plan/3.N-<slug>` (`git fetch origin` first; continue an existing
     branch, never make a second one).
   * **On the desktop:** the section's worktree `.claude/worktrees/plan-3.N`
     (`git worktree list`).
   * The brief **names the branch and authorises pushing it and, on your
     word, `dev`** (the cloud harness assigns a `claude/...` branch and
     pushes nowhere else without permission; the brief carries it, under
     the user's delegation of 2026-11-21). If a push is refused anyway,
     the worker pushes the assigned branch and reports its name.
   * Then `eval "$(python tools/plan_section.py env)"` for its own ports,
     ROS domain, container and image tag.
3. **The rules it must keep** (point at them, do not retype): CLAUDE.md
   section 2's six rules; section 7 (bars before measuring, the real path,
   a failed criterion recorded as failed); `overlap` before editing a
   shared file; the desktop lock and the board lock; shared status
   (CLAUDE.md 3b, ARCHITECTURE status) is not edited on a branch; its
   questions go to the orchestrator, not the user (2026-12-03), with its
   recommendation, and it carries on with that recommendation unless the
   question is about spending.
4. **The estimate:** the brief gives your estimate in hours (the ledger
   records it; section 4's overrun rule is measured against it). The worker
   writes its own in the section file with its bars, and messages you only
   if it is more than twice yours: every message wakes you and re-reads
   your whole conversation.
5. **Done means:**
   * the criteria met or recorded as failed in the section file;
   * the ENGINEERING spec changed in the same commit as its code;
   * `/code-review` run (plus `/thermos-bug-pass` on a risky change,
     CLAUDE.md 6), recorded with `plan_section.py reviewed [--thermos]`;
   * `plan_section.py ready` passing;
   * **its branch pushed to origin for review.**
6. **The push:** it pushes to `dev` only after the orchestrator's "push to
   dev" for that step. The claim hooks let only the claim holder push a
   section to `dev`, so the worker pushes, not the orchestrator. Then it
   rebases on `origin/dev`, runs `ready`, pushes `HEAD:dev`, releases its
   own claim (`plan_section.py release <step>`), deletes its branch where
   origin allows (rule 11), and reports the dev sha.
7. **What it must not do:** deploy, spend, force push, skip a failing gate,
   or start a step not in its brief. Before it stops for any reason, it
   pushes its commits and releases or parks its claim.
8. **The report:** commits (sha, one line each), criteria met or failed
   with the numbers, review findings and what was fixed, what is left, and
   its estimate of the remaining work. A question goes to the orchestrator
   as "QUESTION: <question> -- recommend <option>". One about spending is
   sent as "PARKED: <question>", with the work's state written in the
   section file and its commits pushed.

## 4. Manage the work

* **Idle between events** (2026-12-01). Wake only on an event: a worker's
  report or child-session event, a message from the desktop or the user, a
  PR event. No timed wake-ups, `sleep`, `/loop` or `ScheduleWakeup` to
  check on workers, and no `get_session` / `list_events` polling. A quiet
  worker is checked once, when some other event wakes you. The exception
  is section 5's next-day wake.
* **Overrun:** when an event wakes you, check each running worker's
  started time against its estimate. A worker past about 2x its estimate
  with no pushed commit is stopped (`interrupt_session`), asked for its
  state, and the step is parked or sent back.
* **Check every report before trusting it.** Review the pushed branch, not
  the worker's word:
  * `git fetch origin plan/3.N-<slug>`, then `git log -p origin/dev..FETCH_HEAD`
    (a desktop worker's worktree is readable directly, a cloud worker's is
    not);
  * confirm the review record and the `ready` pass exist;
  * confirm the numbers sit in the section file and are pinned in a test.
  A claim in a report is a claim until you have seen it.
* **Approve:** send the worker "push to dev" (section 3 item 6). Sequence
  workers whose branches build on each other; tell the next one when its
  base lands. After it reports the dev sha:
  * if the section is finished, move its line from CLAUDE.md 3b to
    `docs/guides/MERGED-STATE.md` (rule 3; "whoever merges" means you, in a
    docs-only push of your own, so two workers never race on CLAUDE.md);
  * if the change touched `web-twin/`, deploy the twin and check parity
    (CLAUDE.md 6);
  * if the worker's branch delete was refused (the cloud proxy refuses
    deletes), add the branch names to `DESKTOP-QUEUE.md` for the desktop
    to delete (rule 11's checks apply);
  * archive the worker (section 3).
* **A dead worker** (its session `failed`, archived, or gone with its claim
  held): when an event wakes you, `get_session` it once. If its status
  bucket is `failed` or it is archived, free its claim with `python
  tools/plan_section.py release --child <worker session id> <step>` (3.323;
  refused unless you are its parent; a desktop worker's claim has no link), note it in the section file and the
  ledger, and give the step to a fresh worker from its pushed branch. A
  claim the tool refuses stays for the user's `--force`; list it in the
  day's report and plan around it. (An `allow` run from a checkout older
  than 3.323 rewrites a claim without its link, so such a claim is refused
  too.)
* **A failing gate** (`ready` or the pre-push hook) is never skipped. Run
  the failing test once on `origin/dev` alone: if it fails there too, open
  a triage step for it (section 1's "a bug found by a test") in a fresh
  worker, and the blocked worker waits or parks; if it passes there, the
  fault is the worker's branch: send it back.
* **Send back** what does not pass (`send_message` to the same worker, with
  the specific gap), at most twice. Then stop the step, have the worker
  record why in the section file and release its claim, and report it.
* **Park** a worker waiting on the user, which now means a spending
  question (2026-12-02; 2026-12-03):
  * its question goes to the user (section 0);
  * the work's state is written in the section file;
  * its claim is released if nothing is committed, otherwise its commits
    stay pushed on its branch;
  * its slot is refilled with other work. Parked work resumes when the user
    answers.
* **Update the ledger** at every start and end.
* **Keep the open-step count current** (2026-11-15): the bold "Open steps"
  line at the top of `docs/plans/PLAN-ros-alignment.md`. After a merge that
  changes a step's state:
  * re-run `plan_section.py board --all` on current `origin/dev`;
  * update the counts (free, waiting, blocked, held, done, dropped), the
    cloud-doable free steps, the date and the dev sha;
  * push them in a docs-only commit.

## 5. End of a batch, end of a day

When the day's pace is spent or nothing claimable is left:

1. Let running workers finish and start nothing new. Under a standing
   count order the day has no budget of its own: this happens only when
   the reserve or a window's limit stops you, or nothing is claimable.
2. Release any claim this session itself holds whose work is on `dev` or
   abandoned; name any a worker still holds.
3. Report to the user, short, and send it as a push notification too
   (`PushNotification`, loaded with ToolSearch; one a day, no more) so the
   user can audit without opening the session:
   * pushed today (step, sha, one line, criteria met / failed);
   * stopped, sent back or parked, and why;
   * decisions taken under the user's approval (2026-12-03), one line each;
   * spending questions still open (each already asked as its own pop-up);
   * quota: runs today, this week, the last reading, and the next batch's
     first steps;
   * in the cloud, the day's ledger rows.
4. Schedule ONE wake for the next day's batch (`send_later`, outside
   06:00-09:00 Pacific), never a recurring check. A wake re-reads section 0
   before choosing work: the board will have changed.

**The daily check** (2026-12-03). One scheduled task, "Orchestrator daily
check", starts a fresh session each day that reads `ORCHESTRATORS.md`,
looks at each cloud orchestrator with `get_session`, and starts a
successor (as in section 2's handoff, from the newest handoff for that
scope) for one that is failed, archived, over 200K tokens, or whose row is
24 h old. It changes nothing else. Before creating one, `list_triggers`:
there is only ever one, and it is not a timed check on workers (section 4
still holds).
