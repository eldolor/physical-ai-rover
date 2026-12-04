# Handoff 2026-12-04d: cloud orchestrator (ros-alignment scope)

From session_01JbXvZqtrnnUijYraYeR4cA at ~200K tokens (the hand-over line), 2026-12-04 ~23:55 UTC. No worker
running. `HANDOFF-2026-12-04c-...` and `-04b-` are history.

## Standing orders in force

* ONE cloud worker at a time (the user, 2026-12-04). The user, 2026-12-03: proceed on the orchestrator's
  recommendations; ask only spending, the user's hands or presence, or a call reserved to the user; one
  AskUserQuestion per question, recommendation first. Never the trust card; never force; size limits 200K/250K.
* **physics-sim orchestrator** (session_01JbXvZsNrJPLRT1uhMMrXko, the user 2026-12-04) owns 3.329 and its run-book
  3.331: start no workers there. 3.236.B, 3.73, 3.290.A stay ros-alignment.
* **3.307.C** (the user, 12-04 11:40): ~5 houses on the MuJoCo body, $5 cap, after 3.329.B lands; physics-sim
  tells you when B is on `dev`; then brief it (spend approved as stated).
* **Handover prompts must not start with "/"** (create_session refuses them); the physics-sim orchestrator's
  worker (section `orchestrate-autohandoff`) is changing the skill so a worded prompt suffices.

## Landed 12-04 under this id (records done: section files, MERGED-STATE; workers archived)

| step | dev sha | note |
|---|---|---|
| 3.305.F | 1814c966 | sweep pins in `ready`/gate on explore/frontier/room_labels; second opinion MERGE WITH NOTE |
| 3.305.G | b7911274f | `range_files` warns instead of skipping silently |
| 3.334.A | 75abd4bf0 | two load-flaky wall-clock tests marked `timing` |

Recorded follow-ups, not opened: wider sweep triggers (cost), `ready` failing on the range warning, the gate's
empty-base skip, four sibling fixed sleeps in `test_watchdog_reason.py` (open only if they flake).

## Board and environment

Free steps in scope all need the Rover, the Jetson or the desktop. 3.330.C's scope not yet checked. Fresh cloud
containers: FastAPI/opentelemetry breakage (a physics-sim worker pins it, section `otel-pin`); until on `dev`,
briefs say `pip install opentelemetry-api==1.45.3` in `.venv`, requirements.txt untouched. Desktop queue holds
3.307.B2's live pair, 3.288.G's G5, 3.260.J's L-J and branch deletes (3.305.F/G, 3.334).

A `send_later` wake (trig_01TuARW532C1Wxse63Rrd3bS, 2026-12-05 18:40 UTC) fires into the OLD session; ignore or
delete it (the old session is archived).

## Quota

five_hour `allowed`, no overage (22:12 UTC). No weekly reading.

## Ledger (cloud, this id)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-04 | ...qtrnnUij | ...raupCv5 | 3.305.F | sonnet | 2 h | 03:06 | 13:18 | a-e met | 1814c966 |
| 12-04 | ...qtrnnUij | ...sSTMU4C | 3.305.G | sonnet | 1 h | 13:20 | 15:08 | G1-G4 met | b7911274f |
| 12-04 | ...qtrnnUij | ...qyvdkUy | 3.334.A | sonnet | 1 h | 22:13 | 23:52 | L1-L4 met | 75abd4bf0 |

## Learned

* Workers can rebase several times while dev moves; the gate's "passed before a rebase" carries the pass.
* Branch deletes from the cloud fail (proxy); queue them for the desktop.
