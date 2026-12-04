# Handoff 2026-12-04c: cloud orchestrator (ros-alignment scope), idle

session_01JbXvZqtrnnUijYraYeR4cA, 2026-12-04 15:15 UTC, ~140K tokens, idle (no worker). Still the
orchestrator; a successor reads this only if this session is gone. `HANDOFF-2026-12-04b-...` is history.

## Standing orders in force

* ONE cloud worker at a time (the user, 2026-12-04). The user, 2026-12-03: proceed on the
  orchestrator's recommendations; ask only spending, the user's hands or presence, or a call reserved
  to the user; one AskUserQuestion per question, recommendation first. Never the trust card; never force.
* **physics-sim orchestrator** (the user, 2026-12-04; row in `ORCHESTRATORS.md`) owns 3.329 and its
  run-book section 3.331: start no workers there. 3.236.B, 3.73, 3.290.A stay ros-alignment.
* **3.307.C** (the user, 12-04 11:40): ~5 houses on the MuJoCo body, $5 cap, after 3.329.B lands;
  physics-sim tells this orchestrator when B is on `dev`; then brief it (spend approved as stated).

## Landed 12-04 under this id

| step | dev sha | note |
|---|---|---|
| 3.305.F | 1814c966 | sweep pins in `ready`/gate on explore/frontier/room_labels; second opinion MERGE WITH NOTE |
| 3.305.G | b7911274f | `range_files` warns instead of skipping silently; "6-8 min" |

Records done (section file, MERGED-STATE). Workers archived. Follow-ups recorded, not opened: wider
sweep triggers (cost), `ready` failing on the warning, the gate's empty-base skip.

## Board

Free steps all need the Rover, the Jetson or the desktop (3.91.C, 3.116.D, 3.135.D, 3.136.B-C,
3.137.D, 3.228.C, 3.250.B, 3.260.J L-J (queued), 3.330.C not checked for scope). Desktop queue holds
3.307.B2's live pair, 3.288.G's G5, 3.260.J's L-J and branch deletes.

## Quota

five_hour `allowed`, no overage (15:15 UTC). No weekly reading.

## Ledger (cloud, this id)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-04 | ...rixzjLJ -> ...qtrnnUij | ...raupCv5 | 3.305.F | sonnet | 2 h | 03:06 | 13:18 | a-e met | 1814c966 |
| 12-04 | ...qtrnnUij | ...sSTMU4C | 3.305.G | sonnet | 1 h | 13:20 | 15:08 | G1-G4 met | b7911274f |
