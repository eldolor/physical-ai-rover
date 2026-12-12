---
scope: desktop
kind: desktop
session: local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586
handoff: HANDOFF-2026-12-10-desktop-orchestrator.md
slots: 0: no workers until the user asks, then one at a time
running: none
paused: no
updated: 2026-12-12 17:30
---

# desktop

## Queue

Running; no workers until the user asks, then one at a time (the user,
2026-12-09). Rover work belongs to the Rover session: ask it before taking
the board lock.

1. 3.137.D (free), board lock. (3.136.B done 2026-12-12, `8f556ce0e`: P8 FAILED, now 3.377. 3.136.C done 2026-12-12 on runs 3-4, no run: P7 FAILED, now 3.379.)
2. 3.342.B (free, after 3.137.D), board lock.
3. 3.135.D (free), board lock; ask the Rover session first while it works.
4. 3.230.D-live (free), under the exclusive desktop lock.
5. 3.377.A (free; P8, the local VLM's p90 under steady load), 3.379.A (free; P7, arrival to verdict) and 3.378.A (free; late wheel-loop ticks under that load), board lock; opened 2026-12-12 from 3.136.B and C, evidence only.

Blocked by another owner: 3.136.D, 3.136.E and 3.136.R wait on the Rover;
3.202.C waits on the exclusive lock.
