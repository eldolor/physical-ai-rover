---
scope: desktop
kind: desktop
session: local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586
handoff: HANDOFF-2026-12-10-desktop-orchestrator.md
slots: 0: no workers until the user asks, then one at a time
running: 3.136.B (local_709da867, run 9)
paused: no
updated: 2026-12-12 15:00
---

# desktop

## Queue

Running; no workers until the user asks, then one at a time (the user,
2026-12-09). Rover work belongs to the Rover session: ask it before taking
the board lock.

1. 3.136.B (free), board lock.
2. 3.136.C (free), board lock.
3. 3.137.D (free), board lock.
4. 3.342.B (free), board lock.
5. 3.135.D (free), board lock; ask the Rover session first while it works.
6. Then 3.230.D-live (free), under the exclusive desktop lock.

Blocked by another owner: 3.136.D, 3.136.E and 3.136.R wait on the Rover;
3.202.C waits on the exclusive lock.
