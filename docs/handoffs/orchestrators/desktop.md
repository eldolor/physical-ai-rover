---
scope: desktop
kind: desktop
session: local_a6a7883f-8e65-472e-a930-749672f929ff
handoff: HANDOFF-2026-12-18-desktop-orchestrator.md
slots: 2 (the user, 2026-12-21)
running: 3.377.A (local_e1ff2042)
paused: no
updated: 2026-12-21 12:55
---

# desktop

## Queue

The user, 2026-12-13 (quota): this week only 3.342.B ran (on dev `90339ee31`, 2026-12-14); 3.230.D-live, 3.377.A, 3.379.A and 3.378.A are parked until the replacement Rover arrives.

3.380.E, December 21: criteria 6, 7, 10 (isolation, on AWS) and 16 are recorded (`2f71718d9`), claim released. Open: `IfMatch` (a `fleet_retention` line that rewrites a pointer), item 7 (3.385's), a second real rover.

3.230.D-wire (`ea4eb087e`) and D-live (`0c04290f7`) done December 21, all 4 D-live conditions met (simulator on the desktop); claims released. 3.377.A started 2026-12-21 (the user asked for a second worker). 3.378.A and 3.379.A stay parked. Next: 3.260.J (L-J), then 3.228.C (simulator half), then 3.360.A, one at a time under the exclusive desktop lock.

Running; no workers until the user asks, then one at a time (the user,
2026-12-09). Rover work belongs to the Rover session: ask it before taking
the board lock.

3. 3.377.A (free; P8, the local VLM's p90 under steady load), 3.379.A (free; P7, arrival to verdict) and 3.378.A (free; late wheel-loop ticks under that load), board lock; opened 2026-12-12 from 3.136.B and C, evidence only.

Done 2026-12-12: 3.136.B (`8f556ce0e`, P8 FAILED, now 3.377) and 3.136.C (`c16d8d040`, on runs 3-4 with no further run; P7 FAILED, now 3.379). The user, 2026-12-12: no next worker yet.

Waiting on the replacement Rover (due late January 2027), though the board shows them free: 3.137.D (the 10 plug/unplug cycles need the Rover's charger, UPS and pack) and 3.135.D (battery cycles).

Blocked by another owner: 3.136.D, 3.136.E and 3.136.R wait on the Rover;
3.202.C waits on the exclusive lock.
