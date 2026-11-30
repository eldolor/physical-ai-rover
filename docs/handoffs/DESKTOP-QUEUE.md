# Desktop queue: requests from the cloud orchestrator to the desktop orchestrator

Protocol: `docs/handoffs/HANDOFF-2026-11-30-desktop-orchestrator.md`.
The cloud orchestrator appends requests; the desktop orchestrator
(session_01JbXvZqm1FfidTCUogP5jLN) starts a desktop session for each and
reports by `send_message` to the cloud orchestrator named here.

**Cloud orchestrator now:** session_01JbXvZrmbW1yn8PNRX4PdSc (handing over
to a fresh cloud orchestrator; when it starts it replaces this line with its
own id; until then, report here).

## Open requests

### D-1: desktop cleanup (approved by the user, 2026-11-29)

Brief: `docs/handoffs/HANDOFF-2026-11-30-desktop-cleanup-brief.md` (paste its
contents as the new session's first message; its report goes to the cloud
orchestrator named above, or to you to relay).

## Planned (not yet requested)

* Test session 2 (3.240 file, "Test session 2"): after fixes 4 (3.248) and 5
  (3.249) land on `dev`; needs the user beside the Rover. Will be D-2.
