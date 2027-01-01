# PLAN: agent orchestration. A scripted review, one best-of-three trial, fewer scopes

*Proposed January 1, 2027. Nothing is built and no step is claimed. It waits for the user's yes, one part at a time.*

The user asked which common orchestration patterns we use, and then for a plan for what came out of it. We use 10 of the 13 compared: prompt chaining, routing, parallel work in separate worktrees, orchestrator and workers, hierarchy, evaluator loop, review panel, shared task board, fresh context with handoffs, and approval gates. The list of 13 is our own pick. The three we lack are best of N, agent teams and scripted workflows. This plan adds the first as a trial and the third for reviews, leaves agent teams out, and trims the scopes.

| Part | What | Order | Why there |
|---|---|---|---|
| A | A scripted review | 1 | It closes a gap we have already hit |
| C | Close three empty scopes, and a rule for lone small steps | 2 | Docs, plus one small counting script under its own claim and review |
| B | One best-of-three trial | 3 | It costs the most quota, and uses A for its review |
| D | Agent teams | Not now | See below |

Nothing starts before the week resets on January 2, 2027, 13:00 UTC. Each part that is approved gets its own section number from `plan_section.py new`. The bars below move there unchanged, before any run.

## A. A scripted review

**Why.** Two gaps.

* On December 3, 2026, a worker recorded `reviewed` without running `/code-review` (`HANDOFF-2026-12-03e-body-agnostic-orchestrator.md`). `cmd_reviewed()` takes the session's word. The push gate warns about a missing record and cannot see a false one.
* The record is a file in `.git/plan-gate/` on the machine that wrote it. A cloud worker's record stays in its container, so its orchestrator has only the report to go by.

**What is built.**

1. `.claude/workflows/review-change.js`. Input: the range, the diff id of each code commit, and whether a path is in `RISKY_PREFIXES`. It starts the `/code-review` pass, and the Thermos pass when the change is risky, at the same time. One more agent then checks each finding that only one of them raised. All run on Sonnet, as now. Each returns findings in a fixed shape. If a reviewer dies or returns nothing, the result says `incomplete`.
2. `plan_section.py reviewed --from <result>`. A workflow script has no file or shell access, so it cannot write the record. The session saves the script's result and this command checks it: every code commit in the range is named by its diff id, and every required reviewer finished. It then writes `docs-review/records/<step>.md`, which goes to the branch. The orchestrator can read it there.
3. A `/review-change` skill that runs 1 and then 2. CLAUDE.md section 6, rule 6 of `PARALLEL-SESSIONS.md` and the orchestrator's brief name it.

The old `reviewed` stays during the trial and its records read `self-reported`.

**To settle first.** Can an agent inside a workflow run the `/code-review` skill? I have not tested it. If it cannot, the session runs `/code-review` itself, the script runs Thermos and the check, and A is worth less: the first gap is then only half closed.

**Before any run.** `THERMOS-BUG-PASS.md` holds the counts and the commits, and no list of the 18 bugs. So the list is rebuilt first, each bug with its commit and line, and today's two passes are run on those commits and their tokens counted. If the list cannot be rebuilt, A1 is replaced before the run.

**Bars.**

| # | Bar | Why this number |
|---|---|---|
| A1 | On the six commits of `THERMOS-BUG-PASS.md`, at least 17 of the 18 known bugs are found | `/code-review` alone found 17, both together 18 |
| A2 | With one reviewer stopped by hand, no record is written, 3 of 3 | The fault this exists for |
| A3 | A result for another commit, or with a commit missing, is refused, each red in a test first | Same |
| A4 | Tokens on those six commits at most 1.25 times today's two passes | The check agent is the only addition |
| A5 | The first 10 steps landed with it: 10 of 10 have a record on the branch for every code commit | The second gap |

**Limits.** A session can still write a false result by hand. This stops a skipped review, and a dishonest one gets through. The gate keeps warning and never blocks (the user, 2026-10-09). If A5 is met, blocking is a question for the user.

## B. One best-of-three trial

**Why.** Our bars are written before the run, so a script can pick the winner. The pattern fits a step that failed its bar, has a cheap and automatic score, and has more than one plausible fix.

**The step.** 3.425's escape checks. They failed bar 7: 169 of 292 poses freed against 162, +2.4 points where +5 was needed (simulator, in process). The rows and the script are in `evaluations/policy-move-line-3425/`.

**First, is it still a fault?** 3.446, 3.447 and 3.455 came after that run. Run the same 292 poses on today's `dev`. If fewer than 30 are left that `dev` does not free for a default verb, there is too little left to win. Then pick another step from ROADMAP's "Tried, failed" by the same three tests, and write it here before any work.

**How.**

1. One worker holds the claim and runs a workflow with three builders, each in its own worktree. They get the same brief and the same bars, and a different first idea each. None sees another's work.
2. They tune on the 292 old poses only.
3. All three commit. Then the seed for the new poses is drawn. 3.425's script scores all three and `dev` on the same new poses, at least 292. Its seed is fixed in the code today, so it gets a seed option first. No model votes: the winner is the try that frees the most among those that meet B2 to B5.
4. The winner alone gets the reviews, the second opinion (it is the motion path), one mission on the live stack through the brain's HTTP API, and `ready`. The other two branches stay as a record, and go only on the user's word.

**Bars.**

| # | Bar | Why this number |
|---|---|---|
| B1 | The winner frees at least 5 points more than `dev`, exact McNemar p < 0.0167 | 3.425's bar 7, with its 0.05 divided by three tries |
| B2 | 0 contacts, and no more poses lost to nav2 than `dev` | The safety half of 3.425's bars |
| B3 | Median extra time at most 10 s | 3.425's bar 8 |
| B4 | 3.172's 20 trap poses: no fewer freed than `dev` | 3.425's bar 9 |
| B5 | 20 in-process surveys: rooms entered, summed, not lower than `dev`, and none ends worse. If fewer than 10 escapes ran, the section says so | 3.425's bar 11, where none ran |

**What the trial says about the pattern,** decided now. A try passes only if it meets every bar:

* The winner passes and at least one other fails: one try could have missed. Use it again on failed steps, one at a time.
* All three pass: one try was enough here.
* None passes: 3.425's result stands, and three tries bought nothing.

The section records the tokens of each builder, so the price of the two extra tries is known. One trial is one case and proves no rule.

**Cost.** About three builders' quota for one step. It starts only in the first half of a week, and session management first sets a count that covers the worker and its three builders. Whether three builder worktrees pass the claim hooks is untested, so that is checked before the builders start.

## C. Fewer scopes

**What the data says.** Ten scopes exist and eight have 0 worker slots (`ORCHESTRATORS.md`, January 1, 2027). A resting scope uses no quota until something wakes it. The cost is in start-ups and handovers:

* A fresh session holds about 101K tokens before its first tool call, and a handover costs about 1.3M tokens of cache reads (both measured December 3, 2026, the skill's REFERENCE G).
* `docs/handoffs/` holds 116 orchestrator handoffs dated December 20, 2026 to January 1, 2027.
* 3.457 was one small tool step on Sonnet. It needed a new orchestrator for its scope, and that one ended at 205K tokens.

**What changes.**

1. Close the three scopes with no open step: `body-agnostic`, `data-retention` and `dynamic-margin`. Body-agnostic's waiting items move first: 8a to `missions`, which owns 3.374.C that it waits for; 3.428's bar 4 to `desktop`, which ran it last time; its other parked items to a running scope. A step that moves takes its `*Owner:*` line along in the same push.
2. Keep their files, with `paused: yes: closed <date>; its steps go to <scope>`. Closed sections still name them as owner. The rule is that a scope's own orchestrator edits its file, so session management needs the user's yes to edit these three.
3. `remote-link` stays. The user set it aside and kept it.
4. A lone small step for a resting scope gets no orchestrator. Session management briefs the worker and checks the branch itself, or gives the step to a scope that is running.

**Bar.** C1: orchestrator handoffs per landed step fall by at least 25% over the two weeks after the change, against the two weeks before. The script that counts both is committed, with the "before" number, ahead of the change. A week with fewer workers lowers both counts, so the ratio is what is judged.

## D. Agent teams: not now

They are experimental and off by default, and teammates do not get worktrees of their own (Claude Code docs, read January 1, 2027). Our workers run in separate cloud sessions and share files through branches and claims. Look again when both of those change.

## Questions for the user

One at a time, in this order.

1. May A start after the reset, as one section with one worker? I recommend yes.
2. May session management make C's changes? I recommend yes.
3. May B run once A has landed? I recommend yes, early in a week.
