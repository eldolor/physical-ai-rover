# Handoff 2026-12-04a: physics-sim orchestrator

From session_01JbXvZrx2pJzFXdBctic4fF, handing over above the size limit
(about 280K tokens). The scope is the physics-simulator upgrade: section 3.329
(the MuJoCo contact body) and its run-book section.

## Standing orders in force
* The user, 2026-12-04: "take over as the orchestrator for the Physics
  simulator upgrade and create 2 agents to execute the plan". The count is
  **two worker slots**.
* The user, 2026-12-03: the orchestrator decides everything except spending,
  the user's hands or presence, and calls reserved to the user's word.
  Questions to the user go one at a time, in pop-ups, recommendation first.
* **The user approved the 3.329 reversal in principle (2026-12-04):**
  MuJoCo as a second body for contact, the grid kept for navigation. B may
  start once A's design is reviewed. **Still open at 3.329.AU: where the
  body runs** (in process, or behind the fake board and lidar). Ask the
  user, one pop-up, with worker 1's recommendation first. Then close AU and
  open B.

## Workers (both claude-opus-5-5, effort high, started 13:35 UTC)
| Session | Step | Estimate | State |
|---|---|---|---|
| session_01JbXvZsFrsRmfTZwhvwL6vY | 3.329.A design (branch plan/3.329-design) | 3 h | running; told to record the user's approval in the Log and the spec |
| session_01JbXvZqQg8dNaeZ3Kh7Upf8 | D's run-book, a new section via `new mujoco-rover-runbook` | 2.5 h | running |

Each reports by send_message to the orchestrator; tell both your session id
when you take over. On the run-book's merge, add its step to 3.329.D's
Needs, in the 3.329 file.

## After these two
* B (the MuJoCo body behind the factory) needs AU. It is the next design-
  and code-heavy step: run it on the session's model.
* D needs the Rover: the replacement board arrives by 12-08, and the user
  must be present.
* C follows B. E and F follow C and D.
* A second B-parallel worker: none is available in 3.329 (one session per
  section). Keep slot 2 for a follow-up the run-book section names (a
  scripted driver step), or leave it empty.

## Done today in this scope (all on dev)
* 3.329.A1W: `RESULTS.md` and stills (`851665a34`); the artifact "Choosing
  a Physics Engine" (private to the user).
* 3.330.C: the Evaluations tab lists watchable folders first (`057e469c7`).
  The twin was deployed and parity checked.
* The re-plan for two workers (`a922427d6`); the ORCHESTRATORS row
  (`6d8a1fcc9`).

## Known
* The remote branch `plan/3.329-a1` is stale (all of it is in dev). GitHub
  refuses its delete (the remote hangs up); the user was told to delete it
  on github.com.
* The board shows 3.330.C as "free" although its row reads done. It is
  probably read from the stale `plan/3.330-lab-evaluations-tab` on origin.
  Ignore it.
* Last quota reading: five_hour allowed, no overage (13:30 UTC).
