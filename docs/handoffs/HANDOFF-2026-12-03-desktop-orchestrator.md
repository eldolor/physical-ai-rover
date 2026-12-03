# Handoff 2026-12-03: the desktop orchestrator, to a fresh session

Written ~20:45 CST 2026-12-02 (the desktop's clock) at the user's request.
Read with `HANDOFF-2026-12-01c-desktop-orchestrator.md` (last night's Rover
runs), `HANDOFF-2026-11-30-desktop-orchestrator.md` (the queue watcher),
CLAUDE.md, `docs/guides/PARALLEL-SESSIONS.md`, `DESKTOP-QUEUE.md` and the
orchestrate skill (`.claude/skills/orchestrate/SKILL.md`, as of `8d0ed3eb`).

## Standing orders (the user, in force)

* **Two workers** (2026-12-02 evening: "reduce the number of workers to 2
  going forward"; replaces that morning's four). Count only workers really
  working; park work blocked on the user and start another.
* Act on your own recommendations; ask before any spending/AWS, force
  pushes, `PICAR_SKIP_GATE`, `PICAR_CLAIM_BYPASS`, `release --force`, power
  pulls, and Rover motion without the user beside it. The auto-mode
  classifier also refused a `PICAR_CLAIM_BYPASS=1` push the user had
  authorised in a pasted note (2026-12-03): find the claim to release
  instead.
* Questions: one AskUserQuestion at a time, recommendation first.
* **Do not approve the `confirm_repository_trust` card.**
* `start_session` is refused on Remote Control turns: use background
  agents (`isolation: worktree`) then; when the user writes from the
  desktop app, start real sessions (they asked why there were none).
* Reviews on Sonnet; `/code-review` on every code change, Thermos too on
  risky ones.

## The user's decisions tonight (record each in its section file)

* **3.288:** option 2: a D-pad press pauses the mission, only STOP ends it,
  no time limit. Already written into 3.288's file (my push, below).
* **3.290:** the balance board is an overhang at the top plate's height
  (photo `evaluations/rover-2026-12-02/balance-board-overhang.jpg`); the
  user wants it recognised. Written into 3.290's file.
* **3.315 opened:** the tilt guard must pass carpet, rug and tile edges and
  trip only on a real drop (a stairwell). Criteria C1-C5 written.
* **3.248:** "Trust the lidar astern": allow a short reverse (~10 cm) when
  the lidar sees the rear sector clear, with no covered floor, the
  `astern_occluded` reading fixed first. **Not yet written into 3.248's
  file** (the 3.286 push edits it): write it after 3.286 lands.
* **Order for the two slots:** 3.315, then 3.288 (both simulator), then
  3.248's reverse, then the board runs (3.272.BJ B4 day 1, ~3 h; 3.308.A).
* 3.263's claim released (the user's choice, for 3.312); 3.308.A's claim
  released (3.312 parked on it). 3.312 then landed (`24fad80a`).

## Rover evening 2026-12-02 (board deployed at `1099a237`, 3.276.A+C)

Logs (poses, not committed): `.git/orchestrator/rover-2026-12-02-all.log`
and `-corner.log` in the main checkout; the corner run starts at line 15887.
Not yet recorded in the section files:

* **Corner (3.248.B/3.253.B/3.256.B):** Survey started in the corner (D-pad
  first, then Survey: the order works). Its own REVERSE refused again
  (`astern_occluded`, best lane 0.5 cm, track 174 poses); it got out by
  turning 97 deg and a frontier goal (1.09 m). Then it climbed onto a
  carpet edge: felt mark (wheels 0.26 m, pose 0.07 m), then tilt trips.
* **Tilt (3.276.B evidence, now 3.315):** carpet edge pitch 4.81 deg -> rear
  0.91 cm, re-trips after each Clear (baseline stays the flat floor's);
  tile lip roll +1.67 (baseline -1.27) -> front 0.60 cm; 6 trips, 5 clears.
  No braking trip seen on flat floor (the 3.276 fix held there).
* **Felt board (3.263.B): not run fairly.** Every floor edge tripped the
  guard; the user then D-pad drove into the board again: unrecognised
  (3.290).
* Board **put back to sim** at the end (`test_day putback`); the user
  keeps the Jetson on, Rover on charge.

## In flight (background agents of the old session; they die with it)

The old session stays open until these report; if it is closed, check each
branch and restart the push from a fresh agent.

| Agent | Step | Worktree / branch | State at handoff |
|---|---|---|---|
| a954b55f13c0b2f6f | 3.286 + the 12-01 Rover record (`734c09cb`, rebased) | `agent-a954b55f13c0b2f6f`, `plan/3.286-retrace-drop` | gate running; told to drop the four new section files from the record (the user's choice) and re-claim 3.263 before pushing |
| a161ed0d95ad5128d | 3.236.A6 (criterion 6 MET under the amendment) | `agent-a161ed0d95ad5128d`, `d12r-3236a` (`b718f5e9`) | rebased; push pending |
| session `local_cd241b72-5069-43af-b11d-9014c46b6539` | 3.275 perception readout | `plan-3-275-perception-readout-9ffeb1` | gate running; pushes on pass. **Then the twin deploy is ours** (`service/static/sync.sh`, parity check, a phone screenshot first) |
| the old orchestrator | five plan sections (3.287, 3.288, 3.290, 3.291, 3.315 + the photo) | `laughing-wilson-b0b773`, `plan/rover-1202-sections` | push retrying (lost races); if not on `dev`, push it from that branch (claims held by session `s-6b9783`) |

Done today: 3.272.BJ B3 (VALID, FAILED, p90 1.88 s vs 1.2) and 3.178.B5
(FAILED)/B6 (met), on `dev` `fecdcdd4`; suggested follow-ups there.

## Claims held by the old session (`s-6b9783`)

3.236 (A6 agent), 3.248, 3.253, 3.256 (Rover results to record), 3.263 (the
3.286 agent, for its record), 3.272.BJ (kept for B4), 3.286, 3.287, 3.288,
3.290, 3.291, 3.315. A new session has a new id: release what is finished
(`plan_section.py release`, from the worktree that holds it) and take over
the rest by re-claiming once the old session's claims are released, or ask
the old session to `plan_claims.py allow <section> --session <new>`.

## Next, in order

1. See the four pushes above land; delete their branches (rule 11) and the
   `plan/3.287..3.291-*` pointer branches once the sections are on `dev`;
   delete `plan/3.308-a-render-size` only after 3.308.A lands.
2. Deploy the twin when 3.275 lands.
3. Record the 12-02 Rover evening in 3.248/3.253/3.256/3.263/3.276 and the
   3.248 decision above.
4. Start 3.315 (worker, safety: both reviews), then 3.288.
5. **3.308.A** (the user's section): `SIM_RENDER` built on
   `origin/plan/3.308-a-render-size` (`93188551`; tests pass; amendment 1
   written: a 1280-wide picture is cast at 320 columns and scaled up, as
   1280 rays a frame took 0.33-0.48 s). Needs: rebase onto 3.312 (same
   files), `/code-review`, push, then A1-A3 on the board after B4 or when
   the board is free; reclaim 3.308.A first.
6. DESKTOP-QUEUE: D-16 (3.312 and 3.289 branch deletes) is open; earlier
   deletes done (52 refs, 2026-12-02); the 3.70.S7R sweep tests request is
   still open.
7. The Rover exchange: return started by 12-05/06, window closes 12-08
   (`waveshare-ticket-263625` memory).

Queue watcher: restart it (the command is in HANDOFF-2026-11-30).
