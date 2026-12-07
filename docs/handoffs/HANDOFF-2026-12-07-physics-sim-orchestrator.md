# Handoff 2026-12-07: physics-sim orchestrator

From session_01JbXvZt7ikEb1t8auuBJKAa (lineage depth 5; took over 12-06 ~21:05 UTC from session_01JbXvZpg8J7LQQ6piEZUVL1,
not archived: see below), handing over ~01:15 UTC at ~195K tokens. Your lineage is 6 of 8: you can start workers, and your
own successor (depth 7) could not start workers, so **at your handoff ask the user to start the successor** (skill
section 2, lineage rule).

## The user's orders in force
Unchanged from `HANDOFF-2026-12-06g-physics-sim-orchestrator.md` "The user's orders in force" (read that list: the
attended Rover fit-only slice with the desktop as 3.352; "Rover data settles it" for B-1's scrub, friction 1.0 kept;
MuJoCo work as incremental steps visible in the admin console; other orchestrators start nothing; never mention
replacing the Rover, a replacement/defective board or waiting for January to the user; pop-ups only for what only the
user can settle).
* The user asked at ~00:20 UTC 12-07 "Are we ready to continue with the rest of the tests?". Answered: the held-back
  Rover tests (D8, D4, D5, D6, rug, shag) wait for C's committed predictions (C4); I promised to tell the user C's
  estimate and when the predictions are in, so the rest of the Rover session can be scheduled. **Owed: tell the user
  when C lands.**

## Workers running
| Session | Step | Model | Started | Estimate | State |
|---|---|---|---|---|---|
| session_01JbXvZr7hxc9umHux7iHp2U | 3.329.C the scenes (C1 bar; C2/C3 tables = D's predictions, C4) | opus | 12-07 00:59 | 6 h | just started; my child; brief tells it to report to me: **send it your id first** |
| session_01JbXvZqXg54c2F6Zt4FuSeu | 3.351 R1 judge fixes, MuJoCo re-runs H0/H2/H7/H8/H9 | opus | 12-06 17:05 | ETA ~04:30Z (worker's) | H7, H9 done (still fail: H7 311 H12.depth; H9 358 failed/746 unverified, wheel-floor labelled engine trait); H8 running, H0/H2 queued; /code-review done (one reason-text fix in protocol.py waits until lanes merge); Thermos running. Child of session_01JbXvZpg8J7LQQ6piEZUVL1 |

* 3.351's report: check `plan/3.351-r1-judge-fixes`, the disclosure paragraph under Criteria (other engines' verdicts
  that would flip, only MuJoCo re-run), gate `pass_j5b` with J5 as written beside it, then "push to dev". No new second
  opinion unless a bar's number changes.
* **Predecessor session_01JbXvZpg8J7LQQ6piEZUVL1 is kept unarchived** because only it can `release --child` 3.351's
  claim if that worker dies. Archive it once 3.351 has landed and released.
* 3.329.C's worker is my child: if it dies holding the claim, message me (if unarchived) to `release --child`.

## Done this session
| What | Dev sha |
|---|---|
| ORCHESTRATORS row | 8794b3c04 |
| 3.329.B-3 landed (B4 MET plain + D500-only, NOT MET lagged 4/5,760 worst 17.86 cm at ~250-350 ms vs 150 ms; B7 MET exhausted 1,850 s, 38/52 goals failed) | 8d3fe55f4 |
| 3.329.B umbrella done (failed bars in sub-rows) | cdd608153 |
| Bookkeeping: MERGED-STATE 3.329.B line, open-step count, queue deletes | 406616898 |

Decisions under the user's approval (2026-12-03): B7 run in the worker's container with its own ROS image tag;
B4's verdict not a bare MET (A.4 applies the bars to the variants; second opinion agreed), recorded with the age caveat;
new row **3.329.B-4** (the lag finding: age at the vet, lag sweep at exactly 3 periods, margin-vs-age curve; no
robot/safety.py change without a second opinion) — free, start it when a slot allows (safety, opus); umbrella closed.

## Next steps
* **Owed wording on B-3's record (lost):** my revision (a)-(d) reached the B-3 worker after its push; it made the edits uncommitted on `plan/3.329-b3-wording` and was archived before it could commit (the hook refused a commit on a done step), so they are not on dev. **Put them first in 3.329.B-4's brief** (B-4 touches the same files): (a) the lag headline names the age: "NOT MET at an effective reading age of ~250-350 ms (from code), not 3.36's 150 ms", and the page's variant label no longer reads as 3.36 criterion 8; (b) remove/rewrite any "about a centimetre more" comparison of 19.0 vs 17.86 cm (unlike ages) and bracket it with the grid's curve (3.36 file ~line 210: 150 ms 19.0 cm met; 0.4 s 63/432 under 18 cm); (c) the plain sweep's scan is 100-200 ms old here, the grid's 0; (d) a Log note that the before-measuring entry gave the age rule but no number; B-4's row adds: the age at the vet per run, and a margin-versus-age curve. Then re-upload the B3 page.
* C lands: check, push, bookkeeping, tell the user C is in (predictions committed) so the rest of the Rover session can
  be scheduled. Then E waits on D's held-out runs; B-4 can run beside C (Touches differ: B3 evals + its test file).
* 3.351 lands: as above.
* The desktop's 3.352 (Rover fit-only slice): claimed 12-06 18:59 by s-2f1ced1131c6, nothing pushed or reported yet;
  read DESKTOP-QUEUE; tell the user D2's pivot result in two lines.
* CLAUDE.md is over its SOFT budget (38,090/38,000): a trim is due (not ours unless asked).
* Day's end: report and one push notification (skill section 5); none sent yet for 12-07.

## Ledger rows
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-06 | pg8J7L/t7ikEb | qxuNQf | 3.329.B-3 | opus | 4 h | 21:04 | 00:58 | done, archived | 8d3fe55f4 |
| 12-06 | tVNFRV/pg8J7L/t7ikEb | qXg54c | 3.351 | opus | 6 h | 17:05 | - | running | - |
| 12-07 | t7ikEb | r7hxc9 | 3.329.C | opus | 6 h | 00:59 | - | running | - |

## Quota
00:58 UTC: five_hour `allowed`; seven_day not shown (06f: `allowed_warning` from ~12:50 12-06).

## Learned
* A section's umbrella row blocks the next step on the board until someone marks it done; claim the umbrella, mark,
  release (docs-only push), as done here.
* A worker's "before measuring" procedure can narrow a design's criterion; check its MET line against the design text,
  not only against the worker's own procedure.
