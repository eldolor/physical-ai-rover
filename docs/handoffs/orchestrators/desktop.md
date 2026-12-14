---
scope: desktop
kind: desktop
session: local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586
handoff: HANDOFF-2026-12-14-desktop-orchestrator.md
slots: 0: no workers until the user asks, then one at a time
running: none
paused: no
updated: 2026-12-14 22:25
---

# desktop

## Queue

The user, 2026-12-13 (quota): this week only 3.342.B ran (on dev `90339ee31`, 2026-12-14); 3.230.D-live, 3.377.A, 3.379.A and 3.378.A are parked until the replacement Rover arrives.

3.380.E (the user, 2026-12-14): steps 1-4 deployed and the board installed (docs `56897d770`); criterion 6 latency and 16 (12-14 snapshot) met. Owed on 12-15, after ~22:10 UTC, in one session: the board's sampler log `~/3380e/backup-rss-cpu.log` (24 h mean CPU, peak RSS), the 12-15 sent counts (criterion 7's daily volume), `restore --to` on the 12-15 snapshot (~21:07 UTC, criterion 16 full size), the first `fleet_retention` CloudWatch line (~02:53 UTC; IfMatch accepted?). Then mark E done and archive local_56af014d.

Running; no workers until the user asks, then one at a time (the user,
2026-12-09). Rover work belongs to the Rover session: ask it before taking
the board lock.

2. 3.230.D-live (free), under the exclusive desktop lock.
3. 3.377.A (free; P8, the local VLM's p90 under steady load), 3.379.A (free; P7, arrival to verdict) and 3.378.A (free; late wheel-loop ticks under that load), board lock; opened 2026-12-12 from 3.136.B and C, evidence only.

Done 2026-12-12: 3.136.B (`8f556ce0e`, P8 FAILED, now 3.377) and 3.136.C (`c16d8d040`, on runs 3-4 with no further run; P7 FAILED, now 3.379). The user, 2026-12-12: no next worker yet.

Waiting on the replacement Rover (due late January 2027), though the board shows them free: 3.137.D (the 10 plug/unplug cycles need the Rover's charger, UPS and pack) and 3.135.D (battery cycles).

Blocked by another owner: 3.136.D, 3.136.E and 3.136.R wait on the Rover;
3.202.C waits on the exclusive lock.
