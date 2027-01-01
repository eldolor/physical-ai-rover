# PLAN: build and test the three agent patterns we lack, then update the article

*Proposed January 1, 2027. Steps 0 to 2 approved by the user that day, to start after the quota resets on January 2, 2027, 13:00 UTC. Nothing is built and no step is claimed yet.*

We use 10 of 13 common patterns: prompt chaining, routing, parallel work in separate worktrees, orchestrator and workers, hierarchy, evaluator loop, review panel, shared task board, fresh context with handoffs, and approval gates. The selection is ours. Each of the 13 is described in Anthropic's "Building effective agents" or the Claude Code documentation.

The user asked for a plan to implement and test the three we lack, and then to update the software factory article with what we find.

| Pattern | The weakness it could fix | How it is tested |
|---|---|---|
| Scripted runs | A session decides when to start a review, and one recorded a review that it had not run | Test 1, then ten real steps |
| Agent teams | Two reviewers never talk, so a finding only one raised needs a third look | Test 1 |
| Best of three | A step that misses its bar gets one try | Test 2 |

## Order

| Step | What | Needs | Where |
|---|---|---|---|
| 0 | Settle three unknowns | the week's reset, January 2, 2027, 13:00 UTC | cloud; the desktop for the third |
| 1 | Build the scripted review | 0 | cloud, one worker |
| 2 | Test 1: today's way, the script and a team on the same six commits | 1 | cloud; the desktop for the team |
| 3 | Use the script on ten real steps | 2, if the script passed | the workers that land them |
| 4 | Test 2: best of three | 2 | cloud, one worker with three builders |
| 5 | Update the article | 2 and 4; it need not wait for 3 | rover-site |

Each test gets its own section from `plan_section.py new`. The bars below move there unchanged, before any run.

**Step 0, the unknowns.**

1. Can an agent inside a workflow run the `/code-review` skill? If not, the session runs `/code-review` itself and the script runs the rest.
2. Do three builders in worktrees of their own pass the claim hooks under one claim?
3. Does an agent team start on the desktop? Teams are experimental and off by default, and Claude spawns teammates only in an interactive session (Claude Code docs, read January 1, 2027). A cloud session cannot run this arm. `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` is set for that one session, never in the repo's settings.

## Step 1. The scripted review

* `.claude/workflows/review-change.js` takes the range, the diff id of each code commit, and whether a path is in `RISKY_PREFIXES`. It starts `/code-review`, and Thermos when the change is risky, at the same time. One more agent checks each finding that only one of them raised. All run on Sonnet, as now. If a reviewer dies or returns nothing, the result says `incomplete`.
* `plan_section.py reviewed --from <result>` checks the result and writes the record. A workflow script has no file or shell access, so it cannot do this itself. The command refuses a result that misses a commit or a required reviewer.
* The record goes to `docs-review/records/<step>.md` on the branch. Today it is a file in the `.git` of the machine that wrote it, and a cloud worker's orchestrator cannot see it. The push gate reads the new place as well as the old one.
* A `/review-change` skill runs both. CLAUDE.md section 6, rule 6 of `PARALLEL-SESSIONS.md` and the orchestrator's brief name it once step 2 has passed.

| # | Bar |
|---|---|
| S1 | With one reviewer stopped by hand, no record is written: 3 of 3 |
| S2 | A result for another commit, or with a commit missing, is refused, each shown red in a test first |
| S3 | In a fresh clone, the gate finds the record of a reviewed branch and warns on one without |

A session can still write a false result by hand. The script stops a skipped review, and a dishonest one gets through. The gate keeps warning and never blocks (the user, 2026-10-09).

## Step 2. Test 1: three ways to review the same six commits

**The cases.** The six commits of `docs-review/THERMOS-BUG-PASS.md`. They held 18 real bugs. `/code-review` found 17, Thermos 15, both together 18. That file keeps the counts and no list, so the list is rebuilt first, each bug with its commit and line. If it cannot be rebuilt, we pick other commits whose bugs are on record and write them here before any run.

**The arms.**

| Arm | What runs |
|---|---|
| Today | A session starts the two reviewers and merges their findings |
| Script | The workflow of step 1 |
| Team | The same two reviewers as teammates. Each tries to disprove what only the other found, and they hand in one list |

This compares whole pipelines, not one part of them. All three use the same model for the reviewers, the same Claude Code version, and clones cut off at the commit, so no later fix is in reach. The first two run in the cloud and the team on the desktop. We count findings and tokens, never time. The reviews are read-only, so teammates without worktrees cannot collide. One judge agent scores all findings against the list and the code, shuffled and without the arm's name. Each arm runs once.

Six commits and one run are a small sample. A gap of two between arms, in bugs or in false findings, counts as a tie, and the bars allow for it. Every bar is against today's way in the same test.

| # | Bar |
|---|---|
| R1 | Script: misses at most two more known bugs than today's way |
| R2 | Script: at most two more false findings |
| R3 | Script: at most 1.25 times the tokens |
| R4 | Team: misses at most two more known bugs |
| R5 | Team: at least three fewer false findings |
| R6 | Team: at most 1.5 times the tokens |

**What we do with it,** decided now.

* The script goes into use, in the cloud and on the desktop, if it meets S1 to S3 and R1 to R3. If it misses one, today's way stays and step 3 falls away.
* The team goes into use for reviews in desktop sessions if it meets R4 to R6 and, when the script passed too, also has at least three fewer false findings than the script. Cloud workers cannot run it.
* If today's way has fewer than three false findings, the team has nothing to improve and stays out.
* If a team does not start on the desktop, the pattern is recorded as not tested, and the article says so.

**Cost.** 36 reviewer runs, the checking agent and the judge. The first commit runs in all three arms, its tokens are counted, and session management says go or stop before the other five.

## Step 3. Ten real steps

Only if the script went into use. R7: the first ten steps that land have a record on the branch for every code commit, and the workflow's own run log shows both reviewers ran, 10 of 10. Blocking the gate on a missing record is then a question for the user.

## Step 4. Test 2: best of three

**The case.** 3.425's escape checks missed bar 7. They freed 169 of 292 poses against 162, +2.4 points where +5 was needed (simulator, in process). "Freed" is 3.425's: either end past 19.5 cm. 3.446 has changed the simulator's distances since. So 3.425's command, same seed, runs on today's `dev` first, and the poses it draws may differ from the old 292. If `dev` leaves fewer than 30 stuck, we pick another step from ROADMAP's "Tried, failed" with a cheap automatic score, and write it here first.

**How.**

1. One worker holds the claim and runs three builders, each in its own worktree. They get the same brief and bars and a different first idea, and none sees another's work.
2. They tune on that first set of poses only.
3. All three commit. Then a new seed is drawn and 3.425's script, given a seed option, scores all three and `dev` on the same new poses, at least 292.
4. The winner is the one that frees the most among those that meet B2 to B5. No model votes.
5. The winner alone gets the reviews, a second opinion (it is the motion path), one mission on the live stack through the brain's HTTP API, and `ready`. The other two branches stay as a record and go only on the user's word.

| # | Bar |
|---|---|
| B1 | Frees at least 5 points more than `dev`, exact McNemar p < 0.0167 (3.425's 0.05, divided by three tries) |
| B2 | 0 contacts, and no more poses lost to nav2 than `dev` |
| B3 | Median extra simulated time a pose, against `dev`, at most 10 s |
| B4 | 3.172's 20 trap poses: no fewer freed than `dev` |
| B5 | 20 in-process surveys: rooms entered, summed, not lower than `dev`, and none ends worse. 0 escapes ran in 3.425's 20, so this only guards against harm elsewhere |

**What we do with it,** decided now. A try passes only if it meets every bar.

* The winner passes and at least one other misses a bar: one try could have missed too. The pattern gets a second trial on another missed step, and goes into use only if that one ends the same way. A build that does not run counts as no try, not as a miss.
* All three pass: one try was enough here, and the pattern stays out.
* None passes: 3.425's result stands, and the pattern stays out.

**Cost.** About three builders' quota for one step. It starts only in the first half of a week. Session management first sets a count that covers the worker and its builders. The section records each builder's tokens.

## Step 5. The article

Both pages change together: the article "AI coding agents: How our software factory turns a request into finished code" and its notebook entry.

* The list of three missing patterns becomes what we tested and what came out, a miss included. Each pattern gets its result, its source and its cost.
* A pattern moves into the table, and the count of ten goes up, only if the rule above puts it into use.
* The explanation comes first and the result is its example. No dates in the article and no running log.
* The numbers go into the entry's sources block first. The article uses only those.
* It follows the `publish-article` skill, with a fresh reviewer and the 390 px check. It goes live on the user's yes.

## Apart from the patterns: fewer scopes

Eight of the ten scopes have 0 worker slots. A resting scope uses no quota until something wakes it. The cost is in start-ups and handovers: a handover costs about 1.3M tokens of cache reads (measured December 3, 2026, the skill's REFERENCE G), and `docs/handoffs/` held 116 orchestrator handoffs dated December 20, 2026 to January 1, 2027 at `1e1fff0bf`.

1. Close the three scopes with no open step: `body-agnostic`, `data-retention` and `dynamic-margin`. Their files stay, with `paused: yes: closed <date>; its steps go to <scope>`. Waiting items move first, each with its `*Owner:*` line. That includes the items queued in a scope's file without a step of their own, which `body-agnostic` and `data-retention` have.
2. A lone small step for a resting scope gets no orchestrator. Session management briefs the worker and checks the branch itself, or gives it to a scope that is running.

This is housekeeping and has no bar. Too much else moves the number of handoffs, such as the quota and the kind of work. We write down how often a closed scope had to be woken again.

## Questions for the user

One at a time.

1. May steps 0 to 2 start after the reset? Yes (the user, January 1, 2027).
2. May step 4 follow once Test 1 is read? I recommend yes, early in a week.
3. May session management make the scope changes? I recommend yes.
