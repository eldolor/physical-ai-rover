---
scope: depth-camera
kind: cloud
session: session_01JbXvZpJdyFDHHkoDsbho3B (took over from session_01JbXvZpDB4iQrghsxTJieLM, 2026-12-22 ~22:21 UTC; lineage 3 of 8)
handoff: HANDOFF-2026-12-22b-depth-camera-orchestrator.md; its plan is `ros-alignment/3.252-near-field-phantoms.md` amendment 4
slots: 1 (the user asked 2, 2026-12-20; rule 8 allows one session per section, and every open step is 3.252's)
running: 3.252.H (session_01JbXvZqPsmQCbNLfVXnaUNE): branch done and reviewed, second opinion agreed with conditions (recorded); its push waits on 3.408.B (twin-ux, desktop queue). 3.408.A (UI triage) on dev dfccebc17, handed to twin-ux
paused: no (the user started it, 2026-12-20)
updated: 2026-12-23 02:20 (session_01JbXvZpJdyFDHHkoDsbho3B)
---

# depth-camera

Fixing the OAK-D Lite's depth on the Rover (the user, 2026-12-13): the
phantoms at 20-28 cm that clamp every forward move, the drop guard that
cannot see glossy floor, and the camera settings that may help. The
replacement Rover keeps the OAK-D Lite (no camera with an IR projector), so
every fix works with the Lite as it is. The plan, its reasons and every bar
are in 3.252's amendment 4. This scope also owns the front lights and the
speakers (3.252.D, G), since F1 needs the lights.

Standing order (the user, 2026-12-20): no overlap allow for 3.252.D. D
waits until 3.335.C (the joystick, which holds `robot/server.py`) lands;
work E and H meanwhile. G and J follow D.

Fact (the user, 2026-12-21, by pop-up): no OAK-D Lite is in hand until the
replacement Rover; it went back with the Rover on 2026-12-12. So every live-camera
arm (F1-F5, the brightness and device filters) waits for late January; cloud work
and replays of saved frames go first.

## Queue

Cloud sessions, now (no Rover until late January 2027):

1. 3.252.D: the front lights (`T:132`) and the speakers through the robot
   server, simulator and fakes first.
2. 3.252.E: done, on dev at `5d437d8e4` (2026-12-22). Then, by the user's
   order of 2026-12-21 (amendment 6): 3.252.K: done, on dev at `3528a02d5` (2026-12-22); 3.252.L: done, on dev at `7cf096aae` (2026-12-22; L1 met, L2 and L3 FAILED by L-mirror); then H.
3. 3.252.H, beside D and E: the veto passes a floor-band thing that keeps
   its range while the body drives. A veto change: `/code-review` and the
   Thermos pass, judged on ground truth; H2 needs a session with the ROS
   image (amendment 3's live stack).
4. 3.252.G, after D: original droid chirps while the wheels move, off by
   default.
5. 3.252.J, after D: spoken words on four mission events (amendment 5).
   It touches the mission loop: the Thermos pass too.

The Rover, the user present (late January; Rover work runs in the Rover
desktop session, which this scope asks, and the board lock is taken there):

6. 3.252.B then 3.252.F in one board hold (no motion). In the same visit,
   3.249.B (B1, the stairwell and open-floor frames; ros-alignment's step,
   asked of that scope).
7. 3.252.C on B's and F's numbers: F's winners and the confidence rule in
   `robot/oakd_depth.py`, bars written before code.
8. 3.252.I: the chosen settings on the moving Rover, bars written from B's
   and F's numbers before the run.
9. Then ros-alignment's 3.159.C (a real stair edge, guarded) on the same
   settings, asked of that scope.

Every code step gets `/code-review`; D, H and C also get the Thermos pass
(routes, the motion path, the veto). Workers deploy nothing.

Handed to another owner: the drop guard's sections, 3.249 and 3.159, stay
ros-alignment's (F5 and F6 feed them by amendment); 3.248 and 3.253 (the
corner escapes, lidar and retrace) stay with ros-alignment and missions.
