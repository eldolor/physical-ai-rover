# Desktop queue: requests from the cloud orchestrator to the desktop orchestrator

Protocol: `docs/handoffs/HANDOFF-2026-11-30-desktop-orchestrator.md`.
The cloud orchestrator appends requests; the desktop orchestrator
(session_01JbXvZqm1FfidTCUogP5jLN) starts a desktop session for each and
reports by `send_message` to the cloud orchestrator named here.

**Cloud orchestrator now:** session_01JbXvZrmbW1yn8PNRX4PdSc (since
2026-11-30 00:10 UTC; the handover was done by clearing this session's
context, so the id is unchanged; report here).

## Open requests

### D-1: desktop cleanup (approved by the user, 2026-11-29)

Brief: `docs/handoffs/HANDOFF-2026-11-30-desktop-cleanup-brief.md` (paste its
contents as the new session's first message; its report goes to the cloud
orchestrator named above, or to you to relay).

### D-2: test session 2 on the Rover (the user present; approved 2026-11-29)

Fixes 4 (3.248.A `0b0fa1f4`) and 5 (3.249.A `92e4a2de`) are on `dev`. Start a
desktop session **only when the user says they are beside the Rover**, with
this first message: "Run test session 2: read CLAUDE.md, then
`docs/plans/ros-alignment/3.240-rover-test-day.md` section 'Test session 2'
on current `dev`, and walk the user through items 0, 0b, 1-5, 5b, 6, 7 in
order. Claim nothing for the plan beyond what each item's section says;
take the board lock as item 0 does; record each item's numbers met or failed
in its own section file on a branch, run `ready`, and report to the cloud
orchestrator (the id above) before pushing to `dev`."

### D-3: 3.249.C, S5 over nav2 (needs Docker and the ROS image)

Start a desktop session with: "Claim 3.249.C (`python tools/plan_section.py
claim 3.249.C`; refused: stop and report). Read CLAUDE.md, then
`docs/plans/ros-alignment/3.249-depth-drop-zones.md` (S5's bar, amendment 2).
Run explore over nav2 on `scaled_house_stairs` with `SIM_DROP=evidence`,
per `service/slam/README.md`, under your own image tag (never rebuild
`vision-picar-ros:latest`), holding the desktop's exclusive lock
(`python tools/desktop_lock.py exclusive --why 3.249.C -- ...`). Record S5
met or failed in the section file with its numbers, run `/code-review` if any
code changes, `ready`, and report to the cloud orchestrator (the id above)
before pushing to `dev`. About 1-2 h." Can run any time the desktop is free;
not during D-2.
