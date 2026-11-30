# D-4 results (board 62209dc2), written by the D-4 session as it goes
## 0b tilt guard (3.247) -- MET (phone level not taken)
- frames 19.37 Hz (10 s), imu_dropped 0; raw |a| at rest 8214-8384; gyro |g| <= 5 LSB
- raw (stack stopped) nose-dn ax -950, L-up ay +890, R-up ay -940, nose-up ax +950 (~6.7 deg): IMU_AXES placeholder signs right
- server after restart: nose-dn front +1.00/rear -0.97 cm; L-up +0.95/+0.95 cm
- two earlier passes showed nothing in /health (tilts outside the log window, likely)
## B1 (3.249.B) -- FAILED all bars; VLM not held
- 100: 0.143 (r1), 0.187 (r2); 150: 0.066; 190: 0.0; open: 30/30 with evidence
- evidence from ~23 cm in every frame; frames 1-9 return_share ~0.2, from 10 ~0.6
- files on board ~/b1-*.npz, ~/b1-all.log; depthai crash dump once at first open
## claims refused: 3.248.B (s-1f5bd7 holds 3.248), 3.249.B (waits user), 3.247.B (waits replacement board)
## battery 11.65 V start, 11.23 V after B1
## /health 500 (bug, on dev too): robot/stairs_guard.py:513 sets _good_at = -math.inf when the pose is placed from the oldest wheel history;
   status() then returns pose_age_s = inf -> json ValueError -> every GET /health 500 from each mission start (seen twice: 02:49 and 03:01 UTC)
   effect: the twin's header and its tilt Clear button go dark (Clear done through the API on the user's word); a twin Survey start never reached the brain until a stack restart
## Survey 1 (20261130t024919.176322z-survey): exhausted at 156.6 s, step 5, 1.85 m (odometry since restart); 4 frontier goals, 3 failed, 1 reached;
   coverage 0.915 of 31.7 m2 (saved map slam-a858c727 reloaded); explore refused every turn: depth "known low things" hazard-32/34/35 at -8.8 / -11.4 cm (inside the chassis);
   trip home cancelled after 0.3 m / 37.5 s, reason "stop" (not docked; not nav2_aborted). Rooms 0. Battery 11.12 V at end
## D-pad between surveys (0.73 + 0.66 m): REVERSE refused x3 "rear clearance 0.0cm < 20cm (astern_occluded)" -> no turn, no motion;
   FORWARD clamped by floor_band 10-20 cm; tilt TRIP 1 at 03:00 UTC: front dipped 0.62 cm (pitch -3.99 vs baseline -0.28) while driving forward near the wall;
   backed away 6.9 cm in 8 s then held (reverse clamped astern_occluded/retrace); cleared via API (twin-dpad driver) on the user's word: trips 1 clears 1
## Survey 2 (20261130t030104.838013z-survey), the corner: cancelled by STOP (the user) at 145.1 s, step 4, 0.65 m odometry since the restart incl. the D-pad setup;
   escape event fired (why wedged) at +21 s; REVERSE refused on the retrace track: rear clearance 0.7 cm < 20, then 0.2 cm < 3 -> never lined up or backed out;
   LEFT/FORWARD "not carried out through ROS"; explore refused moves for hazard-0 at -2.2..-5.4 cm (inside chassis); 4 goals, 4 failed; return skipped (reason person)
   3.248.B criterion 7: FAILED on 62209dc2 (lacks 3.248.A's last two commits incl. RENEW_M 20 cm). Contact: user gave no notes.
## Jetson went off ~03:06 UTC (no ping) at ~10.8 V after survey 2: cause unknown (battery ladder power-off at 10.0 V, or the user); the user: leave it off today.
   PUTBACK NOT DONE: board brain stays 62209dc2 on disk; /run drop-in gone at boot; board lock file on the board still names the desktop hold (until 04:22 -06:00); 3.80.E leftovers not done
## Not run: Test session 2 items 1, 2, 4, 5, 6 (for D-2). Battery: 11.65 V start, 11.23 after B1, 10.91 after restart, 10.79 at survey 2 end.
