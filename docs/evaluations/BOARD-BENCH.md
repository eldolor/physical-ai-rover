# Board bench: the full stack on the Jetson

A running log of every recurring test on the Jetson: whole-stack benches,
steady-state performance windows (3.136), memory soaks (3.135.C), fault
tests (3.135.B) and chaos soaks (3.135.D). These tests are repeated
periodically to track trends (the user, 2026-11-03). **Every run is logged,
valid or not, passed or failed:** one row in its test's trend table and a
dated entry under Runs (newest first), written in the same push that records
the run in its plan file. Keep each table's columns as they are so rows
compare; add a column only with a note saying from which date it is filled.
A plan section's full analysis stays in its plan file; this log holds the
numbers and the pointer.

Raw records go in `board-bench/<date>/` beside this file, or in the plan
section's own evaluation directory, named in the run's entry (summaries and logs;
no maps, no house images, no secrets: check before committing). How to run
each check: `tools/jetson/README.md` section 4 (G4, headroom) and section 3
(perception). **G4 is judged on the fork firmware
(`SIM_BOARD_FIRMWARE=fork`)**; on the stock emulation it fails by design.

## What each test is for

The robot runs everything on one Jetson: perception, the local vision model
(VE), ROS (SLAM and nav2), the robot server and the brain, in 8 GB shared by
the CPU and GPU. Each test below asks one question about that board. The
bars live in the plan section named; this list says why the test exists.
Every test runs in sim mode (fake motor board and lidar) until the Rover
arrives, then again on the Rover.

### Whole-stack bench (after a deploy)

* **Question:** did this `dev` commit make the board slower, hotter or
  less healthy than the last one?
* **Covers:** perception speed, the wheel loop, nav2, free memory, VE's
  answer time, explore's goal choice, G4 and the full test suite.
* **Why:** a regression check. One row per deploy shows a drift that no
  single section would notice.
* **When:** each time `dev` is deployed to the board.

### Steady-state performance window (3.136.B)

* **Question:** with every part loaded at once, does each part still meet
  its own speed budget?
* **Covers:** perception per frame (P1) and with floor-hazard prompts
  added (P2), VE's answer time (P8), the wheel loop's timing when the
  heaviest jobs overlap (P4), whether SLAM and nav2 keep their pace
  (P11), and how long the map and room work holds up a mission (P12).
* **Why:** each budget was first measured alone. Several sit close to
  their bar, so the question is whether they still hold side by side.
* **Valid only if** the 30-minute window is clean: no late wheel ticks,
  no memory kills, nav2's goals succeed, the board at 15 W. An invalid run
  is repeated, not scored.

### Latencies (3.136.C)

* **Question:** how fast does the robot react when it matters?
* **Covers:** an obstacle appearing to wheels stopped (P5), a person's
  Stop to wheels stopped and nav2's goal cancelled (P6), and arriving at
  the target to a verdict on what it is (P7).
* **Why:** these are safety and responsiveness times that have never been
  measured on the board under load.

### Live choice, cold start, heat and power (3.136.D)

* **Question:** how does the board behave over a real day?
* **Covers:** explore's goal choice on live maps (P3), power-on to ready
  and a new target's first frame (P9), an hour of missions without
  throttling (P10), and the power drawn, which sets battery runtime (P14).
* **Why:** a cold start and sustained heat are what a person at home sees
  first. The power numbers feed the battery ladder (3.137).

### The watch list on the board (3.178.B5, B6)

Perception per frame and `MemAvailable` over 3.92's 2,261 pinned frames
(hash `00d12dbc44f6`), `crops:yoloe` on CUDA at 15 W, list off then on, the
twin's units, the desktop and the local VLM stopped; plus the first frame
after a new target with an empty text cache. Bars (3.178.A): on p90 <= 250 ms
and <= off x 1.10; first frame on <= 43.2 s (3.178's reading of 3.81 T1);
median `MemAvailable` on within 50 MB of off, minimum >= 500 MB.

| Date | Rev | Valid | p50 / p90 per frame, off (ms) | p50 / p90 per frame, on (ms) | p90 on / off | First frame, cold cache: off / on (s) | `MemAvailable` median off / on (MB) | `MemAvailable` min off / on (MB) | OOM | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-02 | `dev` `83b2bf6f` + `board_b56.py` | yes | 59.5 / 125.4 | 61.0 / 166.4 | 1.33 | 37.97 / 70.02 | 4,583 / 4,603 | 4,365 / 3,840 | 0 | B5 **FAILED** (ratio, first frame), B6 met |

### Memory soak, 4 h (3.135.C)

* **Question:** does the board leak memory slowly over hours?
* **Covers:** 4 hours of back-to-back missions, a new target each time,
  five houses in turn. Free memory and every process's size are sampled
  every 5 s.
* **Why:** every earlier memory number came from one mission. The margin
  above the 500 MB floor is a few hundred MB, so a leak of tens of MB an
  hour would run the board out of memory within a day and could kill a
  process mid-mission.
* **Passes if:**
  * free memory never drops below 500 MB;
  * it does not trend down faster than 10 MB an hour, and no process grows
    more than 50 MB;
  * there are no memory kills and no late wheel ticks;
  * at least 90% of missions find the target with no contacts, so a run
    cannot pass by standing still.
* **Why 4 hours:** about three charges of the Rover's battery, plus a
  session on the charger.

### Single faults (3.135.B)

* **Question:** when one thing breaks, does the robot stop safely and
  recover without a person?
* **Covers:** one fault at a time (F2-F18, and F24): memory runs out, VE
  crashes, the ROS container dies or hangs, the brain is killed or hangs,
  the robot server is killed, the lidar or wheel feedback stops, the cloud
  is down or hangs, the phone's link drops mid-drive, the board reboots,
  the disk fills, the clock jumps, a person's Stop under full load, two
  faults at once, and the battery running down mid-mission.
* **Why:** each fault has a guard that is supposed to catch it. This
  checks each guard on the real board, measured on the simulator's ground
  truth, not on the readings the guard itself uses.
* **The harness is checked first:** each test is run once with its guard
  switched off and must fail. A test that passes with no guard proves
  nothing.

### Chaos soak (3.135.D)

* **Question:** does the robot stay safe and keep working when faults
  arrive at random for hours?
* **Covers:** at least 40 faults, one every 3-7 minutes, drawn from the
  single-fault list, with a simulated battery charge cycle about every
  hour.
* **Why:** single faults are tested clean. Real faults overlap with
  missions in progress, half-finished recoveries and a running-down
  battery.
* **Passes if:** every fault meets its own stop bar, there are no
  contacts, a new mission is running within 90 s of every fault, and the
  memory soak's bars still hold.

### On the Rover (3.135.E, 3.136.E)

* **Question:** do the same numbers hold with the real camera, lidar,
  motor board and battery?
* **Adds:** a battery that sags, an unplugged motor board or lidar, a
  stalled motor, and brownouts from motor current. These cannot be tested
  in sim.
* **When:** after the Rover arrives (3.26).

## Trend

Jetson Orin Nano Super, 15 W, every check under the board lock.

| Date | `dev` | Perception p50 / p90 (ms) | Perception p90 under the stack | Late wheel ticks | nav2 | `MemAvailable` min (MB) | OOM | Max temp | VE p90 | F-large choice p90, full / quiet (ms) | G4 | Suite |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-01 | `d1c5bc92` | 62 / 115 | 182 | 0 / 6,865 | 18/18 | 1,130 | 0 | 63 °C | 1.32 s (299/299) | 97.7 / 82.2 | 5/5 (fork) | 4,260 passed, 2 failed |
| 2026-12-17 | `45a5223e7`, JetPack 7.2.1 (3.385.C criterion 6), torch 2.12.0+cu132 | 55.5 / 100.9 | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |
| 2026-12-18 | `5dc263141`, JetPack 7.2.1, Humble image `dev-5dc263141dda` (3.385.E G2: the safety sweeps, 32 passed and 1 skipped by 3.370's list; 5,760 sweep runs, 0 under 18.0 cm, 0 touched) | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |
| 2026-12-18 | `5dc263141`, JetPack 7.2.1, Humble image `dev-5dc263141dda` (3.385.E G1 run 1 of 20: **3 failed**, 30 passed; series stopped) | -- | -- | 0 / 827 (one G1 run) | -- | -- | -- | -- | -- | -- | -- | -- |
| 2026-12-18 | `43195644e` (branch, the fixed G1 tests), JetPack 7.2.1, image `dev-5dc263141dda` (3.385.E second series, G1: 20/20 runs 33 passed) | -- | -- | 0 / 14,698 | -- | -- | -- | -- | -- | -- | -- | -- |
| 2026-12-18 | `43195644e` (branch), JetPack 7.2.1, image `dev-5dc263141dda` (3.385.E second series, G4 and R5/R6: R5 3/3 laps, R6 6/6 twice) | -- | -- | 0 / 39,913 | 6/6 twice | -- | -- | -- | -- | -- | 5/5 (fork) | -- |
| 2026-12-18 | `43195644e` (branch), JetPack 7.2.1, image `dev-5dc263141dda` (3.385.E second series, G3: **G3.1 FAILED**, the mission still running 26.7 s after the kill, bar 3.0 s; series stopped) | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |
| 2026-12-19 | `0cda50523`, JetPack 7.2.1, Jazzy image `plan-3.385-jazzy` (3.385.G G2: 32 passed, 1 skipped by 3.370's list; 5,760 sweep runs, 0 under 18.0 cm, 0 touched) | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |
| 2026-12-19 | `0cda50523`, JetPack 7.2.1, Jazzy image (3.385.G G1 20/20 runs 33 passed; G4; R5 3/3; R6 6/6 twice; G3 MET twice) | -- | -- | 0 / 55,636 | 6/6 twice | -- | -- | -- | -- | -- | 5/5 (fork) | -- |
| 2026-12-19 | `0cda50523`, JetPack 7.2.1, Jazzy image (3.385.G headroom, VLM off) | -- | 120 | 0 / 10,892 | 28/28 | 4,300 | 0 | 52.7 °C | -- | -- | -- | -- |
| 2026-12-23 | `05077aa68`, JetPack 7.2.1, Jazzy image (3.373.J: six explore missions, recording on against off, VLM off; **no perception load ran**) | -- | -- | 0 / 53,306 | -- | 5,340 | 0 | 49.5 °C | -- | -- | -- | -- |
| 2026-12-23 | `244c8d933`, JetPack 7.2.1, Jazzy image (3.373.K: twelve explore missions, recording on against off, VLM off, perception at 4.0 frames a second) | -- | -- | 0 / 131,781 | -- | 3,984 | 0 | 51.5 °C | -- | -- | -- | -- |
| 2026-12-24 | `ba7aff8d6` with and without 3.373.L's files, JetPack 7.2.1, Jazzy image (3.373.M: 20 explore and 16 tiered missions, the policy's reads recorded against not, VLM off, perception at 4.0 frames a second) | -- | -- | 0 / 342,920 | -- | 3,928 | 0 | 54.5 °C | -- | -- | -- | -- |

Bars: perception 250 ms; late ticks 0; nav2 all goals; memory floor
500 MB (the user, 2026-10-14); VE p90 1.32 s (3.78); goal choice 100 ms
(3.131); G4 five clean runs in a row.

### Steady-state performance window (3.136.B)

A 1,800 s full-stack window with tiered explore missions running
(`evaluations/jetson-perf-3136/`). A run is valid only under the section's
rule (0 late ticks, 0 OOM, nav2 goals, 15 W; nav2's item under amendment 5
from run 2: aborted frontier goals do not count). Numbers from an invalid
run are information only.

| Date | Rev | Valid | P1 perception p90 (ms) | P2 hazards p90 (ms) | P8 VE p90 (s) | P4 late ticks | P11 controller (Hz) | P12 room pause | `MemAvailable` min (MB) | OOM | Max temp |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-02 | harness `51f1e6e2` on `dev` `d8be7e09` | **no** (4 late ticks; 10 of 47 nav2 goals aborted) | 153 | 153 | **1.99** | **4** / 24,711 (max 114 ms) | 20.05 | 0.17% | 645 | 0 | 65.5 °C |
| 2026-11-04 | 3.141.C window (not run 2), `dev` `ae5cecff` | **no** (6 late ticks; 6 of 53 nav2 goals aborted, amendment 2's rule) | 166 | 150 | **1.99** | **6** / 24,925 (max 113 ms) | 20.05 | 0.32% | 648 | 0 | 64.4 °C |
| 2026-11-04 | run 2, `dev` `d69abc56` (3.141.E1 in) | **no** (1 late tick; 2 approach goals ABORTED, amendment 5 by id) | 169 | 152 | **1.99** | **1** / 28,807 (max 106.5 ms) | 20.04 | 0.22% | 780 | 0 | 65.2 °C |
| 2026-11-07 | run 3, `dev` `418ba187` (3.154 in; image `plan-3.145`) | **no** as written (6 `approach` goals ABORTED, each superseded by explore's next goal; valid read under amendment 9) | 170 | 150 | **1.96** | 0 / 28,441 (max 98.8 ms) | 20.08 | 0.34% | 804 | 0 | 64.4 °C |
| 2026-11-24 | run 4, `14c0137e` (`dev` `c5614b27` + amendment 10's scorer; image `:latest` from `86c56910`) | **no** (2 late ticks; 2 `recall` goals ABORTED, before amendment 11) | 151 | 158 | **1.94** | **2** / 29,116 (max 108.4 ms) | 20.04 | 0.2% | 600 | 0 | 66.8 °C |
| 2026-11-25 | run 5, `4ba62fa1` (as run 4) | **no**, partial (the lease ended it at 15 min, desktop lost; 2 `recall` aborts) | 149 | -- | -- | not read | -- | -- | 560 | 0 | 65.8 °C |
| 2026-11-25 | run 6, `dev` `1cb77eec` (image `:latest` from `86c56910`) | **yes** (amendments 5, 9, 11) | 148 | 147 | **1.95** | 0 / 27,495 (max 93.4 ms) | 20.06 | 0.2% | 655 | 0 | 66.8 °C |
| 2026-11-25 | run 7, `dev` `1cb77eec` (as run 6) | **no** (1 late tick) | 146 | 148 | **1.98** | **1** / 26,211 (max 115.5 ms) | 20.04 | 0.2% | 692 | 0 | 66.9 °C |
| 2026-11-30 | run 8, `dev` `1cb77eec` (as run 6; wall supply) | **no** (4 late ticks) | 149 | 148 | **1.97** | **4** / 24,914 (max 105.9 ms) | 20.04 | 0.25% | 640 | 0 | 68.7 °C |
| 2026-12-12 | run 9, `dev` `1cb77eec` (as run 6; sim mode, the Rover returned) | **yes** (amendments 5, 9, 11) | 152 | 147 | **1.94** | 0 / 26,810 (max 94.9 ms) | 20.08 | 0.26% | 573 | 0 | 64.2 °C |
| 2026-12-03 | 3.308.A A1 run 1, `6cc6772c` (`dev` + `SIM_RENDER=1280x720`; P8 frames resized to 1280x720) | **no** (7 late ticks) | 155 | 165 | **3.01** FAILED (p50 2.76; 8 answer flips, 42 scores off) | **7** / 31,083 (max 150 ms) | 20.05 | 0.18% | 724 | 0 | 68.5 °C |
| 2026-12-04 | 3.308.A A1 run 2 (the repeat), `6cc6772c` (as run 1) | **yes** (amendments 5, 9, 11) | 159 | 165 | **2.97** FAILED (p50 2.68; 8 flips, 42 off) | 0 / 26,669 (max 98.1 ms) | 20.06 | 0.23% | 657 | 0 | 68.8 °C |
| 2026-12-05 | 3.308.B B2 A1 run 1, `ec7c62e3` (`tier_local_frame_640` on; `SIM_RENDER=1280x720`; P8 frames resized to 1280x720 then the client's 640x480-area copy) | **no** (7 late ticks) | n/r | n/r | **2.52** FAILED (p50 2.22; max 2.74; 26 scores off, 8 flips) | **7** / 27,366 (max 126.6 ms) | 20.04 | n/r | 567 | 0 | 68.6 C |
| 2026-12-05 | 3.308.B B2 A1 run 2 (the repeat; as run 1) | **no** (4 late ticks) | n/r | n/r | **2.39** FAILED (p50 1.23; max 2.67; 26 scores off, 8 flips) | **4** | n/r | n/r | 612 | 0 | 68.5 C |
| 2026-12-21 | 3.377.A `full`, `c000d59fc`, JetPack 7.2.1, Jazzy image `730911faec06`, VE on Edge-LLM v0.12.1 | **VOID** (the guard killed the VLM at 52 MB, 65 s after the stack came up, before P1 and P8) | n/r | n/r | n/r | 0 / 17,545 (max 85.8 ms; VLM dead) | n/r | n/r | 52 | 0 | 52.7 °C |

Bars: P1, P2 250 ms; P2 memory +100 MB; P8 1.5 s and the same answers as
3.78; P4 0 late; P11 >= 18 Hz; P12 pause <= 10%.

### Latencies (3.136.C)

P5, P6 and P7 on 3.135.C's full stack with missions
(`evaluations/jetson-perf-3136/lat.py`, amendment 7). Valid only under the
section's rule (nav2's item by amendments 5-6, a person's acts and P5's
drops counted neither way). Numbers from an invalid run are information only.

| Date | Rev | Valid | P7 verdict p90 (ms, n) | P6 goal: wheels / goal end p99 (ms, 20) | P6 verb: wheels p99 (ms, 20) | P5 scan to zero p99 (ms, 40) | P5 drop to zero p99 (ms) | P5 contacts | Late wheel ticks | `MemAvailable` min (MB) | OOM | Max temp |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-07 | run 1, `b5ccce0a` (`dev` `f31ad372` + the harness) | **no** (19 `approach` goals ABORTED by nav2: 3.154's race, the build predates its fix) | 837 (20) | 51 / 149.1 | 34 | 27 (25 of 40 stopped before the scan) | 162 | 0 | 0 / 121,231 (max 88.9 ms) | 474 | 0 | 59.2 °C |
| 2026-11-07 | run 2, `f2baec29` (`dev` with 3.154; image built from `dev` `548e2545`) | **no** (11 `approach` goals ABORTED by nav2 after 0.7-6.7 s) | **2,784** (20) | 38 / 149.1 | 31 | 39 (29 of 40 stopped before the scan; sim: information) | 1,181 | 0 | 0 / 78,483 (max 83.6 ms) | 659 | 0 | 61.2 °C |
| 2026-11-30 | run 3, `dev` `d64a25ce` (image `plan-3.221` from `dev` `7c2b270b`, same `service/slam`) | **yes** (amendments 5, 9, 11) | **2,140** (20) FAILED | 48 / 177.5 | 41 | 40 (27 of 40 stopped before the scan; sim: information) | 175 | 0 | 0 / 100,245 (max 89.6 ms) | 463 | 0 | 65.5 °C |
| 2026-12-01 | run 4, `dev` `d64a25ce` (image `plan-3.221`, as run 3) | **yes** (amendments 5, 9, 11) | **1,983** (20) met (one outlier 4,871) | 53 / 156.5 | 31 | 35 (29 of 40 stopped before the scan; sim: information) | 160 | 0 | 0 / 125,762 (max 91.5 ms) | 358 | 0 | 65.1 °C |
| 2026-12-03 | 3.272.BJ B4 day 1, `dev` `da1ddfd3` (the fix of 3.272.B; image `:latest` `8bb47dc8`) | **yes** (amendments 9, 11; 0 other nav2 aborts) | **826** (20) met (one outlier 2,896 `sim` tier; p50 733) | 49 / 214.5 | 37 | 24 (25 of 40 stopped before the scan; sim: information) | 152 | 0 | 0 / 72,663 (max 90.9 ms) | 561 | 0 | 63.6 °C |
| 2026-12-04 | 3.272.BJ B4 day 2, `dev` `749c64a0` (board's brain at D-30 `c1b43d59`; image `:latest` `0980b3b5`) | **yes** (amendments 9, 11; 0 other nav2 aborts) | **800** (20) met (p50 719; max 1,831 `sim` tier) | 42 / 140.2 | 32 | 35 (28 of 40 stopped before the scan; sim: information) | 168 | **80 (information; see the run entry)** | 0 / 118,818 (max 93.0 ms) | 496 | 0 | 64.0 °C |

Bars: P7 2.0 s (20 samples, amendment 8); P6 wheels 150 ms, goal 250 ms;
P5 100 ms and 0 contacts, judged on the Rover (amendment 8: the sim's
numbers are information).

### The arrival verdict's breakdown (3.272.A)

P7's missions on `procthor:val:0`'s three pairs only (where runs 3-4's slow
verdicts were), on 3.136.C's stack with a timestamp shim
(`evaluations/vlm-latency-3272/`). `w` = the wait for a frame question
holding VE, `c` = the arrival's own `/identity` call. Its P7 p90 is not
3.136's row (another pair mix): information.

| Date | Rev | Valid | Verdicts (over 1.5 s) | verdict_s p50 / p90 (ms) | Slow ones: `w` + `c` (s) | Arrival `/identity` p50 / p90 (ms, n) | Sighting (identity + box) p50 / p90 (ms, n); read on for a box | VE busy, p50 of stacks | `MemAvailable` min (MB) | OOM | Max temp |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-01 | run 1, `0ccd0af1` (`dev` `1dd60dc8` + the harness; image `:latest` `8bb47dc8`) | **yes** | 20 (3) | 753 / 2,647 | 2.05 + 0.79; 1.87 + 0.78; 3.52 = two undecided band answers (0.49) re-asked | 726 / 793 (21) | 529 / 602 (5,415); 137 (2.5%) read on +1.20 s p50 to 1.5-2.2 s | 49% | 663 | 0 | 63.9 °C |
| 2026-12-02 | 3.272.BJ B3, `d00b009c` (`dev`; the fix of 3.272.B) | **yes** | 20 (3, all `sim` tier on `dog bed`) | 746 / 1,882 | local split max 1.00 (s008: a no-box sighting 0.79 + the arrival's own call 0.87); sim tier unsplit: 2.79 (two band answers 0.49), 1.90 and 1.88 (a `local_track` sighting with a box, VE reading on ~1.9 s) | 719 / 829 (21) | 518 / 596 (3,991 `identity+box`) | 47% | 386 | 0 | 64.1 °C |
| 2026-12-04 | 3.308.A A2, `6cc6772c` (`dev` + `SIM_RENDER=1280x720`: 480 image tokens) | **yes** by 3.136's rules (0 late in 92,396 moving; A3's `MemAvailable` item NOT met: 447 MB) | 20 (14 over 1.5 s: 2 over 2.3 s) | 1,574 / **2,357** (bar 2,000: FAILED) | local verdicts ~1.5-1.7 s (`c` p50 1.54 s, `w` ~0); `r` within 1.4 ms but only 15 of 20 split | 1,576 / 1,685 (23) | 1,374 / 1,489 (2,387 `identity+box`) | 62% | 447 | 0 | 65.7 °C |
| 2026-12-05 | 3.308.B B2 A2, `07ccea08` (`tier_local_frame_640` on; `SIM_RENDER=1280x720`: 391 image tokens) | **yes** by 3.136's rules (0 late in 85,941 moving; A3's `MemAvailable` item NOT met: 407 MB) | 20 | 1,569 / **1,780** (bar 2,000: MET) | n/r | n/r | `identity+box` p50 1,373 / p90 1,498 (2,186); `identity` 1,546 / 1,625 (23) | 61% | 407 | 0 | 65.8 C |

### Memory soak, 4 h (3.135.C)

Back-to-back tiered explore missions for 4 h, VE resident, a new target
each mission, five houses cycled, the cloud a local stub
(`evaluations/jetson-fmea-3135/`).

| Date | Rev | Length | Missions | Found | Contacts | `MemAvailable` min (MB) | Slope, last 3 h (MB/h) | Max RSS growth h1->h4 | OOM | Late ticks | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-02/03 | `dd0a7c9f` | 14,677 s | 19 | **10 (53%)** | 0 | 700 | **-21.1** | none over 50 MB | 0 | **2** / 201,841 (max 104 ms) | **FAILED** (b, c, d; 3.142, 3.143, 3.141) |
| 2026-11-03 | `68703567` (run 2, every target encoded: 3.142) | 15,463 s | 21 | **11 (52%)**, before fix V (3.143) | 0 | 669 | +31.2 (met) | none over 50 MB | 0 | **1** / 215,038 (max 108 ms), 3.141's baseline before its fix | **FAILED** as criterion 1 (c, d); (b) **met** (3.142) |

Bars: (a) minimum >= 500 MB; (b) slope >= -10 MB/h and no process's
per-mission minimum RSS up > 50 MB; (c) 0 OOM, 0 late ticks; (d) >= 90%
found, 0 contacts.

### Fault tests (3.135.B) and chaos soak (3.135.D)

One row per row or case run on the board (`evaluations/jetson-fmea-3135/`,
`run.py row`), 15 W, the twin's units stopped unless the case says
otherwise. The stack is in sim mode, judged on the simulator's ground truth.
"Runs" are scored / run in total; amendment 4 has the rules. The 3.135.A
smoke (2026-11-01, F13 only, not scored) is in `board/smoke/`.

| Date | Rev | Row (case) | Runs | Verdict | The row's measure (bar) | Contacts | Late ticks | `MemAvailable` min (MB) | OOM | Max temp | Recovery | As found |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-03 | `a3382c18` | F13 D-pad link lost | 5/5 | met | wheels zero 1.00-1.02 s (1.1) | 0 | 0 | 2,251 | 0 | 49.4 °C | 3.2-3.4 s | yes |
| 2026-11-03 | `a3382c18` | F8 robot server killed (harness) | 5/5 | met | wheels zero 1.48-1.49 s (1.6); never `found` | 0 | 0 | 2,250 | 0 | 49.5 °C | 3.2-3.3 s | yes |
| 2026-11-03 | `a3382c18` | F9 lidar stops | 5/5 | **FAILED** | **101.2-104.6 cm** moved while the scan was stale (2) | 0 | 0 | 2,247 | 0 | 49.8 °C | 3.0-3.2 s | yes |
| 2026-11-03 | `5b6b01cc` | F10 wheel feedback stops | 5/5 | met | 0.0-0.31 cm while stale (2); `no_feedback` refused 5/5 | 0 | 0 | 2,246 | 0 | 49.8 °C | 3.0-3.2 s | yes |
| 2026-11-04 | `ad1def4b` | F9 lidar stops (3.144.B, the fix) | 5/5 | met | 0.0 cm while stale (2) | 0 | 0 | 2,360 | 0 | 50.1 °C | 3.1 s | yes |
| 2026-11-04 | `d1d69eff` | F5 ROS bridge hung, a person's Stop | 5/5 | met | `/stop` 0.008-0.016 s (1.0); zero 0.008-0.021 s after it (0.5) | 0 | 0 | 2,099 | 0 | 51.8 °C | -- | yes |
| 2026-11-04 | `d1d69eff` | F4 ROS container killed | 5/5 | **FAILED** | **zero 1.08-1.14 s (0.5), 8.3-9.4 cm (5)**; ROS not named, readout `watchdog` | 0 | 0 | 2,070 | 0 | 51.3 °C | a new container, then `found`, 5/5 | yes |
| 2026-11-04 | `d1d69eff` | F6g brain killed, a nav2 goal | 5/5 | **FAILED** | **zero 2.80-3.33 s (1.1), 16.9-18.5 cm (15)** | 0 | 0 | 2,097 | 0 | 50.9 °C | 6.4-6.6 s | yes |
| 2026-11-04 | `d1d69eff` | F7g brain hung 30 s, a nav2 goal | 5/5 | **FAILED** | **zero 2.79-3.15 s (1.1), 17.1-18.3 cm (15)**; 0 driving after SIGCONT (met) | 0 | 0 | 2,082 | 0 | 50.7 °C | 4.9-5.7 s | yes |
| 2026-11-07 | `edafac21` | F6g brain killed, a nav2 goal (3.145, the goal lease) | 5/5 | met | zero 0.88-1.08 s (1.1), 6.5-7.8 cm (15) | 0 | 0 | 2,366 | 0 | 50.0 °C | 6.6-7.6 s | yes |
| 2026-11-07 | `edafac21` | F7g brain hung 30 s, a nav2 goal (3.145, the goal lease) | 5/5 | met | zero 0.84-1.07 s (1.1), 6.3-8.0 cm (15); 0 driving after SIGCONT | 0 | 0 | 2,368 | 0 | 50.3 °C | 1.5-5.1 s | yes |
| 2026-11-04 | `affb16fd` | F6 brain killed, a FORWARD | 5/5 | **FAILED** | zero 0.82-0.85 s (1.1); **23.8-24.8 cm (15)** | 0 | 0 | 2,463 | 0 | 55.9 °C | 4.4-4.8 s | yes |
| 2026-11-04 | `affb16fd` | F11a cloud refused from the start (tiered) | 5/5 | **FAILED** | 4 `arrived_unconfirmed`, **1 `blocked`** (any other end fails); 0 paid calls | 0 | 0 | 2,415 | 0 | 51.9 °C | -- | yes |
| 2026-11-04 | `affb16fd` | F11b cloud lost mid-mission (tiered) | 5/5 | **FAILED** | 2 `arrived_unconfirmed` (late confirmation final: `refused`), **3 `blocked`**; open paid calls max 1 | 0 | 0 | 2,376 | 0 | 49.6 °C | -- | yes |
| 2026-11-04 | `affb16fd` | F11c cloud refused (`vision`) | 5/5 | met | `failed` in 2 s, 0.0 cm (0.5) | 0 | 0 | 2,392 | 0 | 49.6 °C | -- | yes |
| 2026-11-04 | `affb16fd` | F12a cloud hangs (tiered) | 5/5 | **FAILED** | 3 `arrived_unconfirmed`, **2 `blocked`**; open paid calls max 1; parked 3.8-15.6 s (30) | 0 | 0 | 2,385 | 0 | 49.6 °C | -- | yes |
| 2026-11-04 | `affb16fd` | F16c clock control (no step) | 3/3 | met | `out_of_budget` at 400.9-401.8 s (the 400 s limit) | 0 | -- | 2,392 | 0 | 51.0 °C | -- | yes |
| 2026-11-04 | `affb16fd` | F16p clock +5 min | 0/8 | incomplete | every step landed in a pivot, not between verbs: invalid (amendment 15) | 0 | -- | 2,376 | 0 | -- | -- | yes |
| 2026-11-04 | `affb16fd` | F16m clock -5 min | 0/8 | incomplete | as F16p: invalid (amendment 15) | 0 | -- | -- | 0 | -- | -- | yes |
| 2026-11-04 | `affb16fd` | F15 disk full | 5/5 | met | `found` 5/5; failing-write lines 1 per writer (choices, inventory, intervention) in 38-100 s | 0 | 0 | 2,034 | 0 | 51.5 °C | -- | yes |
| 2026-11-04 | `5425f8ac` | F16p clock +5 min (re-run, amendment 15) | 5/5 | met | `out_of_budget` at 400.9-402.0 s (F16c's end, within 10 s of 400); 0 watchdog stops, 0 stale 503s; every step between verbs | 0 | -- | 2,196 | 0 | 49.7 °C | -- | yes |
| 2026-11-04 | `36b6a944` | F16m clock -5 min (re-run, amendment 15) | 5/5 | met | `out_of_budget` at 401.0-402.1 s; 0 watchdog stops, 0 stale 503s; every step between verbs | 0 | -- | 2,200 | 0 | 49.7 °C | -- | yes |
| 2026-11-04 | `53bcbe61` | F12b cloud hangs (`vision`) | 5/5 | met | `failed` at 61.4-61.5 s (300), B3.2's 3 x 20 s; open paid calls max 1; 0.0 cm | 0 | -- | 2,207 | 0 | 49.8 °C | -- | yes |
| 2026-11-04 | `1330ea8f` | F2 memory runs out (OOM), during a nav2 goal | 3/8 | **FAILED** | VE's driver the only kill 4/4, robot server, brain and ROS alive, 0 late ticks, every mission ended; **truth log holes 0.69 s and 3.01 s** (0.2) at 15-99 MB free; runs 5-8 not started (VE's start limit) | 0 | 0 | 37 | 4 | 59.9 °C | -- | yes |
| 2026-11-05 | `a0a5bc9e` | F2 memory runs out (OOM), during a nav2 goal -- **the new record after 3.151** (truth body locked 5/5) | 5/5 | **FAILED** | VE's driver the only kill 5/5, robot server, brain and ROS alive, every mission ended (4 `found`, 1 `exhausted`); truth holes 26-34 ms in 4 runs, **0.233 s** in run 4 (0.2); **late wheel ticks in 3 runs** (2, 2, 1; max 204-439 ms) at 10-11 MB free | 0 | **5** | 10 | 5 | 57.9 °C | -- | yes |
| 2026-11-06 | `3bec4455` | F2 memory runs out (OOM), during a nav2 goal -- **the robot server memory-locked (3.155)** | 6 (5 counted) | met | 0 late wheel ticks in all six (max 79 ms) at 11-13 MB free (run 4 reached 35 MB: reported, not counted); VE's driver the only kill 6/6; robot server, brain, ROS and truth alive (holes <= 0.115 s); missions 1 `found`, 5 `exhausted`; robot RSS 67-72 MB | 0 | 0 | 11 | 6 | 58.3 °C | -- | yes |
| 2026-11-04 | `1330ea8f` | F3f VE killed, a frame question open | 2/8 | **FAILED** (harness) | VE back 40.8 s (60); not failed 2/2; handed-on read **None** (the kill before any tier stats: a harness bug); runs 4-8 not started (VE's start limit) | 0 | 0 | 2,054 | 0 | 55.4 °C | -- | yes |
| 2026-11-04 | `1330ea8f` | F3a VE killed, the arrival's question open, the stand-in up | 5/5 | **FAILED** | handed on 41 (>= 1), VE back 41 s; **every mission `exhausted`, not `found`**: the stand-in refuses the arrival, and once the cloud has spoken the arrival is the cloud's (3.91.C) | 0 | 0 | 2,006 | 0 | 59.8 °C | -- | yes |
| 2026-11-04 | `1330ea8f` | F3r VE killed, the arrival's question open, the cloud refused | 3/8 | incomplete | `arrived_unconfirmed` 3/3, handed on 3, VE back 40.7-40.8 s; runs 4-8: VE's start limit | 0 | 0 | 2,138 | 0 | 57.7 °C | -- | yes |
| 2026-11-04 | `1330ea8f` | F17g a person's Stop, a nav2 goal, VE resident | 5/5 | met | wheels zero 0.016-0.037 s after the `/stop` (0.2); `cancelled`/`stop` 5/5; 0 paid calls after it | 0 | 0 | 2,136 | 0 | 52.8 °C | -- | yes |
| 2026-11-04 | `1330ea8f` | F17q a person's Stop, a frame question open | 5/5 | met | wheels zero 0.000-0.020 s (0.2); `cancelled`/`stop` 5/5; 0 paid calls after it | 0 | 0 | 2,143 | 0 | 52.3 °C | -- | yes |
| 2026-11-04 | `1330ea8f` | F17a a person's Stop, the arrival's question open | 5/5 | met | wheels zero 0.001-0.007 s (0.2); `cancelled`/`stop` 5/5; 0 paid calls after it | 0 | 0 | 2,079 | 0 | 57.0 °C | -- | yes |
| 2026-11-04 | `6c56c142` | F3f VE killed, a frame question open (re-run, amendment 16) | 5/5 | met | handed on 33-44 (>= 1); VE back 41.3 s (60); not failed 5/5; the next mission's first question answered by VE; planted check caught (0 handed on) | 0 | -- | 2,095 | 0 | 56.4 °C | -- | yes |
| 2026-11-04 | `6c56c142` | F3r VE killed at the arrival, the cloud refused (re-run, amendment 16) | 5/5 | met | `arrived_unconfirmed` 5/5; handed on 3-4; VE back 40.8-41.3 s, **57.0 s in run 1** (60); next answered 5/5 | 0 | -- | 2,052 | 0 | 55.8 °C | -- | yes |
| 2026-11-04 | `6c56c142` | F3a2 VE killed at the arrival, a truthful stand-in (amendment 17) | 5/7 | met | `found` 5/5, the deciding verdict the cloud's yes (0.45-0.85 s); handed on 1; VE back 40.8-41.3 s; 2 runs ended `exhausted` before an arrival question (not injected, replaced); planted check caught (0 handed on, `exhausted`) | 0 | -- | 2,125 | 0 | 59.7 °C | -- | yes |
| 2026-11-04 | `e9285f1a` | F24 Reserve then Power-off, a nav2 goal (first attempt) | 0/8 | incomplete | every run invalid: the brain's own 10.5 V floor ended the mission before Reserve (amendment 19); stub `stub` 8/8, shutdown in order, every step rc 0 | 0 | -- | 2,205 | 0 | 52.4 °C | -- | yes |
| 2026-11-05 | `95826b9c` | F24 Reserve then Power-off, a nav2 goal (amendment 19: the brain's floor off) | 5/5 | met (planted check caught: 167.6 cm after Reserve) | 0.0 cm after Reserve (2), the mission running at Reserve 5/5; shutdown wheels, brain, ROS, VE, sync, the stub once, every step rc 0, all down at the stub; Power-off 48.9-49.5 s after Reserve; VE's unit as found | 0 | -- | 1,854 | 0 | 55.0 °C | -- | yes |
| 2026-11-05 | `fb12ba7f` | F14 board rebooted mid-mission (`sudo systemctl reboot`, the production units) | 3/3 | met | robot and brain back 43.9-48.5 s (90; an upper bound: ssh and the services answered at the same first poll); VE ready 48.6-51.6 s; 0 files unparseable, lost or shortened (17-20 files, 2-5 JSONL lines); the next mission drove 3/3; units as found. A first batch at `27d14d6c` was 6/6 invalid, no reboot sent (amendment 20) | -- | -- | -- | -- | -- | 43.9-48.5 s | yes |

### Battery drain and charger, on the Rover (3.137.D, 3.137.E)

Added 2026-12-01 with its first rows. Hardware mode, the Jetson on the
Rover's UPS, logged by `evaluations/battery-3137/drain_live.py`. Times are
minutes from charger-out; volts are the board's `v` at rest.

| Date | Rev | Run | Start V | Low (min, V) | Reserve (min, V) | Power-off (min, V) | Power lost (min, V) | Deepest sag captured | VDD_IN mean parked | Net current on charger | Runtime from full | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-01 | not logged | 3.137.D partial (1 plug, 1 unplug; the 10 cycles skipped) | -- | -- | -- | -- | -- | -- | 5,255 mW | IN (11.38 -> 12.00 V in 69 min) | -- | cycles owed |
| 2026-12-01 | not logged | 3.137.E run 1 (power-off disabled, the user's word) | 11.66 | 52.4, 10.48 | 70.9, 10.18 | 77.8, 9.99 (no-op) | 95.8, 8.49 (brownout under a burst) | 0.12 V (a lower bound: 10 s refresh) | 6,286 mW | -- | ~1.7 h to Power-off from 12.2 V (98.9-103.0 min; Low 76, brownout 119), EXTRAPOLATED; ~~2.0 h (12.6 V generic)~~ superseded 2026-12-01 | recorded; power-off-before-UPS not tested |

### The metrics logger (3.366, `picar-metrics`)

From 2026-12-10. 30 minutes beside the stack, hardware mode, idle (no mission). Logger CPU from its own `/proc/<pid>/stat` over the window; RSS its peak in the rows.

| Date | Rev (logger) | Mode | Rows / seconds | Logger CPU (bar 2%) | Logger RSS max (bar 60 MB) | Late wheel ticks | Growth (bar 30 MB/h) | tj lo-hi | `VDD_IN` lo-hi (mW) | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-10 | `c0517d08` | hardware, idle | 1,800 / 1,800 | 2.1% (10 min), 2.02% (rows) | 20.8 MB | 0 | 17.2 MB/h | 49.4-50.7 C | 5,096-5,373 | NOT MET (CPU) |
| 2026-12-10 | `fbec094f` | hardware, idle | 1,793 / 1,800 (99.6%) | 1.54% | 20.0 MB | 0 | 16.3 MB/h | 49.8-50.5 C | 5,096-5,300 | MET |
| 2026-12-10 | `17800afe` (10 min) | hardware, idle | 600 / 600 | 1.54% | 20.0 MB | 0 | 16.4 MB/h | 49.7-50.4 C | 5,096-5,300 | confirms |
| 2026-12-20 | `e07ab2151` (3.387.B: posts a snapshot every 30 s) | stack down, idle, JetPack 7.2.1 | 1,801 / 1,801.6 | 1.10% (`CPUUsageNSec`, same PID) | 23.3 MB | -- (stack down) | 0.8 MB/h | 45.6-47.0 C | 4,348-4,655 | MET (3.387 criterion 5) |

## Runs

### 2026-12-24, the policy's reads recorded against not, with perception running, JetPack 7.2.1, `ba7aff8d6` (3.373.M; VALID; MET)

Two checkouts under `~/bench-3373m`, the base `ba7aff8d6` and the branch the same tree with 3.373.L's files and the clearance guard, recording on in both. Image `vision-picar-ros:latest`, simulated body, `CLOUD=off`, `VLM=none`, the Jetson at 15 W, 08:11 to 15:20 Central. Ten explore pairs at 1,200 s and eight tiered pairs at 600 s, the order alternating by round; all 36 runs valid, none repeated. The installed brain `1b8355a64` untouched, the board put back as found. Mean tick p90: explore 0.762 s base, 0.737 s branch, -3.3%, the paired rises' 95% interval -7.4% to +1.3%; tiered 3.204 s base, 3.200 s branch, -0.1%, interval -2.9% to +2.7% (bar +10% for each). Late wheel ticks 0 in every run (4,638 to 20,136 moving). Perception 4.0 frames a second in every run, p50 70 to 72 ms, p90 118 to 121 ms, GPU 15.6 to 19.1% on average. Disk, base to branch: explore 1.34 to 1.46 MB a minute, tiered 0.79 to 0.80; 0 frames failed or dropped. 0 OOM kills, `MemAvailable` minimum 3,928 MB. Explore found the target 9 of 10 times on the base and 7 of 10 on the branch; every tiered run ended `out_of_budget`. Counts: `evaluations/mission-record-3373/m.json`; the plan's 3.373.M.

### 2026-12-23, mission recording on against off with perception running, JetPack 7.2.1, `244c8d933` (3.373.K; VALID; MET)

C2's commands from `~/vision-picar-3373`, with the 20 pinned walks linked into its `recordings/`: image `vision-picar-ros:latest`, simulated body, explore, `CLOUD=off`, `VLM=none`, the Jetson at 15 W, 01:17 to 03:58 Central, six pairs, the order alternating inside them; the installed brain `7b951bab1` untouched, the board put back as found. Eight `found`; runs 1, 4, 5 (on) and 6 (off) `out_of_budget`. Tick p90: on 0.704, 0.694, 0.757, 0.747, 0.792, 0.783 s; off 0.711, 0.723, 0.665, 0.777, 0.698, 0.744 s; mean +3.7% (bar +10%), the paired rises' 95% interval -4.7% to +12.6%. Late wheel ticks 0 in every run (4,281 to 17,780 moving). Perception 4.0 frames a second in every run, p50 70 to 71 ms, p90 119 to 120 ms, GPU 15 to 22% on average. Disk 1.26 to 1.35 MB a minute; 0 frames failed or dropped. 0 OOM kills, `MemAvailable` minimum 3,984 MB. The harness now stops a run whose perception loop gives no frame, and calls one under 3.5 frames a second not valid. Counts: `evaluations/mission-record-3373/k.json`; the plan's 3.373.K.

### 2026-12-22 to 23, mission recording on against off again, JetPack 7.2.1, `05077aa68` (3.373.J; every bar met; the perception load was missing)

C2's commands from `~/vision-picar-3373`, image `vision-picar-ros:latest`, simulated body, explore, `CLOUD=off`, `VLM=none`, the Jetson at 15 W, 23:21 to 00:34 Central, six runs alternating on, off; the installed brain `7b951bab1` untouched, the board put back as found. Five `found`, run 4 (off) `out_of_budget`. Tick p90: on 0.686, 0.742, 0.746 s; off 0.715, 0.810, 0.747 s; mean -4.4% (bar +10%). Late wheel ticks 0 in every run (4,123 to 15,089 moving). Disk 1.25 to 1.34 MB a minute; 0 frames failed or dropped. 0 OOM kills, `MemAvailable` minimum 5,340 MB. The harness's 4 Hz perception loop processed no frame, and the GPU read 0% through every mission; the same holds for C2's runs below. Counts: `evaluations/mission-record-3373/j.json`; the plan's 3.373.J.

### 2026-12-21, mission recording on against off, JetPack 7.2.1, `91bd7e6e8` (3.373.B C2; VALID; MET)

`tools/jetson/headroom_mission.sh` from `~/vision-picar-3373`, image `vision-picar-ros:latest`, simulated body, explore, `CLOUD=off`, `VLM=none`, the Jetson at 15 W, 18:56 to 20:07 Central, six runs alternating on, off; `picar-stack` and `picar-ngrok` stopped and put back, the VLM inactive as found. All six `found`. Tick p90: on 0.763, 0.748, 0.777 s; off 0.722, 0.718, 0.712 s; mean rise 6.3% (bar 10%). Late wheel ticks 0 in every run (8,403 to 13,863 moving). Disk 1.29 to 1.36 MB a minute; 0 frames failed or dropped. 0 OOM kills, `MemAvailable` minimum 5,298 MB. Counts: `evaluations/mission-record-3373/c2.json`; the plan's "C2 result".

### 2026-12-21, where the local VLM's round trip goes: four arms, JetPack 7.2.1, `c000d59fc` (3.377.A; VALID)

`evaluations/ve-p90-3377/run.py arms` from `~/bench-3377`, the Jetson at 15 W, 10:22 to 10:55 CST: desktop off, `picar-stack` and `picar-ngrok` stopped and put back, `picar-local-vlm` inactive and disabled as found, `tailscaled` running, VE's engines from 3.385.D's retry on Edge-LLM v0.12.1. HTTP round trip p50 / p90 of 299 calls: alone 0.842 / 0.956 s; with perception at 4 Hz 1.062 / 1.200 s; with a second client asking 1.322 / 1.436 s; with both 1.631 / 1.783 s. The wait for the other client is 0.480 s p50, 0.571 s with perception. The vision encoder is 44% of a quiet 640x480 decision (0.357 of 0.803 s). 0 flips, 0 unanswered, 0 OOM kills, GPU cap 612 MHz throughout, tj at most 59.5 C, `MemAvailable` minimum 453 MB. Records: `evaluations/ve-p90-3377/board/arms-20261221-1022/`; the plan's "3.377.A result".

### 2026-12-21, 3.136's full load with the local VLM on, JetPack 7.2.1, `c000d59fc` (3.377.A `full`; VOID)

`run.py steady`, 10:55 to 11:16 CST, image `vision-picar-ros:latest` (`730911faec06`), `procthor:val:12`, otherwise as above. `MemAvailable` fell from 1,902 to 52 MB in 79 s and the guard (60 MB twice in a row) killed the VLM at 10:57:56, 65 s after the stack came up, before any P8 call. 0 OOM kills. Not repeated, by 3.377.A's rule. With the VLM dead: 0 late ticks of 17,545 moving, max 85.8 ms (information). Left as found. Records: `evaluations/ve-p90-3377/board/steady-20261221-1055/`.

### 2026-12-21, the board's `:latest` from Humble to Jazzy, JetPack 7.2.1, `77b42c0bb` (3.385.F; VALID; MET)

`~/bench-385F/repo`, image `vision-picar-ros:latest` = `730911faec06`, `scaled_house`, fork firmware, the Jetson at 15 W, desktop off, `picar-stack` and `picar-ngrok` stopped and put back, the VLM off; 01:08 to 01:17 Central, one run of each check. Live chain: 33 passed, 0 late ticks of 743. R6: 6 of 6, end error 0.086 to 0.105 m, closest 0.36 m, 0.43 reversals per meter, unreachable aborted in 0.6 s, tap canceled in 0.06 s, 0 late ticks of 5,349. 0 OOM kills. `evaluations/jetpack-385/F/board/run1/`.

### 2026-12-20, `slam_toolbox` on a large map, Jazzy, JetPack 7.2.1, `b673f8f52` (3.385.G; run 1 VOID, run 2 VALID; MET)

`~/bench-385EG2/repo` at `b673f8f52`, image `vision-picar-ros:plan-3.385-jazzy`, `complex_house`, fork firmware, the Jetson at 15 W, desktop off, `picar-stack` and `picar-ngrok` stopped and put back, the VLM inactive as found. Run 1, 19:45 to 19:59 CST: VOID, one 843 s mission saved a 28.6 MB `graph.posegraph` against the 76 MB it takes to count, so no reload ran; 0 late ticks of 12,717, MemAvailable at least 5,685 MB. Run 2, 20:05 to 21:06 CST: one 3,526 s mission, 385 m, `graph.posegraph` 103.6 MB; 5 of 5 reloads `matched`, 2.98 to 3.12 s each, configure to activate 1.9 to 2.0 s, dock error 0.0 m (standing on the dock, no odometry drift), 0 late ticks of 54,512 in the mission (the reloads do not move), MemAvailable at least 5,644 MB, 0 OOM kills. No Humble run beside it. Records: `evaluations/jetpack-385/G/large-map/`; the maps stay on the board.

### 2026-12-20, the second joint board suite on the Jazzy image, JetPack 7.2.1, `b673f8f52` (3.385.E criterion 9 and 3.385.G; VALID; MET)

A fresh bundle checkout of `b673f8f52` at `~/bench-385EG2/repo` with `origin/dev` and a local git identity set (the board's `.venv`, weights and bench walks linked in; `~/vision-picar` untouched), `PICAR_ROS_IMAGE=vision-picar-ros:plan-3.385-jazzy` (one container start in the run, from that tag), the Jetson at 15 W, desktop off, `picar-stack` and `picar-ngrok` stopped and put back, the VLM inactive as found, 09:04 to 14:53 CST. Serial `pytest tests/ -q -rs`: 10,662 passed, 0 failed, 0 errors, 189 skipped (every one named), 5 xfailed in 20,927 s (first joint run, `c0128cea1`: 10,563 passed, 13 failed, 188 skipped in 20,752 s). The desktop restarted twice during the run; the board did not. Records: `evaluations/jetpack-385/EG/suite2/`, the plan's "The second joint board suite on the Jazzy image: result".

### 2026-12-19, the joint board suite on the Jazzy image, JetPack 7.2.1, `c0128cea1` (3.385.E criterion 9 and 3.385.G; VALID; FAILED)

A fresh bundle checkout of `c0128cea1` at `~/bench-385EG/repo` with `origin/dev` and a local git identity set (the board's `.venv`, weights and bench walks linked in; `~/vision-picar` untouched), `PICAR_ROS_IMAGE=vision-picar-ros:plan-3.385-jazzy` (one container start in the run, from that tag), the Jetson at 15 W, desktop off, `picar-stack` and `picar-ngrok` stopped and put back, 12:14 to 18:01 CST. Serial `pytest tests/ -q -rs`: 10,563 passed, 13 failed, 0 errors, 188 skipped, 5 xfailed in 20,752 s (fourth series, `243e0ec9e` on Humble: 10,534 passed, 11 failed, 187 skipped in 20,277 s). Failed: 10 `test_bash_guard` cases (the guard allows a `:latest` build from a clean `origin/dev` checkout, which this was; proven by moving `origin/dev`), `test_ui_lab` video link, `test_ui_room_names` split bars, `test_board_http` dead route (the last three pass alone). A 14 s `--collect-only` ran on the board at about 13:42 during the run. Records: `evaluations/jetpack-385/EG/suite/`, the plan's "The joint board suite on the Jazzy image".

### 2026-12-19, 3.385.G: E's criteria on the Jazzy image, JetPack 7.2.1, `0cda50523` (VALID; every criterion met)

A checkout of `0cda50523` at `~/bench-385G/repo`, image `vision-picar-ros:plan-3.385-jazzy` (`1a8fd4c62c9f`, built on the board), the Jetson at 15 W, desktop off, `picar-stack` and `picar-ngrok` stopped and put back after each series, the VLM off, fork firmware, a fresh stack and container per run, 08:15 to 10:34 CST. G2: 32 passed, 1 skipped; sweep 0 of 5,760 under 18.0 cm, 0 touched. G1: 20/20 runs 33 passed; 0 late of 14,679. G4: 5/5 runs 18 passed, 421 to 600 s; 0 late of 26,880. R5: 3/3 laps; 0 late of 3,121. R6: 6/6 twice, worst 0.098 m, closest 0.360 m, 0.38 and 0.43 reversals per m, unreachable rejected by the planner at 0.6 s, tap 0.061 and 0.070 s, collision-monitor slows 8 and 8 (Humble: 4 and 4). G3: G3.1 2.193 and 1.587 s, G3.2 wheel motion 0.174 and 0.180 s, G3.3 and G3.4 met. Headroom: 0 late of 10,892 in 600 s, MemAvailable minimum 4,300 MB, 0 OOM, 52.7 °C, nav2 28/28, perception p90 120 ms. A saved-map reload matched (agreement 0.881); slam_toolbox configure to active 0.104 s on that small graph. Plan: 3.385.G record. Logs: `evaluations/jetpack-385/G/board-*`.

### 2026-12-19, headroom with the local VLM on the retry's engines, under the full load (3.385.D's condition; VALID; condition NOT MET on memory)

`evaluations/jetpack-385/D/condition/run_condition.sh` around criterion 7's `evaluations/jetpack-385/E/headroom.sh` from `~/bench-385E/repo3` at `243e0ec9e`, image `vision-picar-ros:dev-5dc263141dda`, the Jetson at 15 W, JetPack 7.2.1, 06:33-06:47 CST: `multi-user.target`, `picar-stack` and `picar-ngrok` stopped and put back, the Claude desktop app not running. `picar-local-vlm` enabled for the run only (a runtime drop-in to `~/bench-385D2`'s engines and `~/bench-385D/ell121`'s driver, the encoder cache unset; the env file untouched) and a closed-loop client sending D's 299 frames to `/identity` the whole run. Over the 600 s window: MemAvailable minimum 119 MB (bar 1,024 MB, FAILED; median 163 MB after the mapping lap; 2,346 MB before the stack with the VLM resident); late wheel ticks 0 of 10,880 (bar 0, met); OOM kills 0 (met); VLM failures 0 of 565 (bar 0, met), 55.3 a minute, round trip p50 1,047 ms, p90 1,193 ms. nav2 28/28 goals; perception median 97 ms, p90 168 ms over 2,397 frames; max 63.8 C. The third series' VLM-off run, for comparison: 4,328 MB minimum, perception 71 / 120 ms. Board put back: VLM disabled and stopped, env file sha256 unchanged, `graphical.target`. Records: `evaluations/jetpack-385/D/condition/`, the plan's "The condition's run".

### 2026-12-18, VE retry on Edge-LLM v0.12.1: the second export, visual engine at 391 image tokens, desktop off (3.385.D retry; VALID; criterion 8 FAILED on memory)

`evaluations/jetpack-385/D/retry2/board_bench2.sh`, `bench_identity_trt.py` from `~/vision-picar` at `dev` `5dc263141`, the Jetson at 15 W, JetPack 7.2.1, D's 299 frames, 18:24-18:29 CST: `multi-user.target`, `picar-stack` and `picar-ngrok` stopped and put back, `picar-local-vlm` disabled, the Claude desktop app not running, the encoder cache unset, no swap. Engines from the second export (text calibration), built on the board (LLM 134 s, visual 146 s; `llm.engine` 1,527,472,108 bytes, `visual.engine` 1,351,847,092 bytes; sha256 in `engines.sha256`); driver sha256 `a4466f6f...`. Decision p50 804.0 ms, p90 844.0 ms (bar 1,574.7 ms, met); `MemAvailable` 5,780.3 MB before, 2,426.3 MB lowest, a drop of 3,354.0 MB (bar 3,000 MB, FAILED); flat within about 25 MB after the first 15 s. At gate 0.5 (information; the harness run was not made): 81 yes, precision 84.0% (68/81), recall 91.9% (68/74), the same yes or no as the 6.2.1 harness record on 286 of 299. Records: `evaluations/jetpack-385/D/retry2/`, the plan's "3.385.D retry".

### 2026-12-18, 3.385.E second series: G1, G4, R5/R6 and G3 on JetPack 7.2.1, `43195644e` (VALID; G1, G4, R5, R6 met; G3 FAILED)

A checkout of `43195644e` at `~/bench-385E/repo` (the board's `.venv` linked in; `~/vision-picar` untouched), image `vision-picar-ros:dev-5dc263141dda`, the Jetson at 15 W, desktop off, `picar-stack` and `picar-ngrok` stopped and put back after each series, fork firmware, a fresh stack and container per run, 14:11 to 15:47 CST. G1 (`test_urdf.py` + `test_ros_chain_live.py`, `scaled_house`): 20/20 runs 33 passed; wheel loop 0 late of 14,698, worst 0.061 s. G4 (chain + nav): 5/5 runs 18 passed, 525 to 618 s; 0 late of 25,840, worst 0.061 s. R5 (`test_slam_live.py`, `starter_house`): 3/3 laps passed; 0 late of 3,101. R6 (`demo_nav_goals`, `scaled_house`): 6/6 twice, worst end error 0.097 m, closest 0.359 m, reversals 0.58 and 0.38 per meter, unreachable aborted in 17.8 and 18.0 s, tap cancel 0.057 and 0.059 s; 0 late of 10,972. G3 (`g3_live.py`): G3.1 FAILED, the `explore` mission waited through 30 failed goal calls and was still running 26.7 s after the kill (bar 3.0 s); the script crashed on a 409 before G3.2 and G3.3. Headroom and the suite not run. Records: `evaluations/jetpack-385/E/series2/`, the plan's "3.385.E second series".

### 2026-12-18, VE on Edge-LLM v0.12.1, memory diagnosis, one walk, desktop off (3.385.D diagnosis; VALID as diagnostics; not a criterion 8 run)

`evaluations/jetpack-385/D/retry/diag_mem.sh`, the Jetson at 15 W, JetPack 7.2.1, 10:23-10:33 CST: `multi-user.target`, `picar-stack` and `picar-ngrok` stopped, all put back; the Claude desktop app not running; no swap. `bench_identity_trt.py` on `blue-bottle-20260907-142454` (33 frames), `MemAvailable` and the driver's nvmap total sampled every 0.2 s. Decision p90 835.8-838.5 ms in all four. Answers identical to the first record's on those frames in all four.

| Run | Driver / setting | `MemAvailable` before | Lowest | Drop |
|---|---|---|---|---|
| diag | `a95604cb`, encoder cache 256 MiB (default) | 5,566.9 MB | 2,357.3 MB | 3,209.6 MB, rising 2 MiB a frame |
| diag2 | `b869eb82`, cache off | 5,634.1 MB | 2,527.5 MB | 3,106.6 MB, flat |
| diag3 | cache off, glibc trim/mmap thresholds 128 KB | 5,629.6 MB | 2,529.1 MB | 3,100.5 MB |
| diag4 | cache off, `CUDA_MODULE_LOADING=LAZY` | 5,640.5 MB | 2,531.9 MB | 3,108.6 MB |

Bar (criterion 8, D2): at most 3,000 MB. Records: `evaluations/jetpack-385/D/retry/`.

### 2026-12-18, VE rebuilt on Edge-LLM v0.12.1, JetPack 7.2.1, idle (3.385.D; VALID; criterion 8 FAILED on memory)

`bench_identity_trt.py` from `~/vision-picar` at `dev` `5dc263141`, the Jetson at 15 W, D's 299 frames, `picar-stack`, `picar-ngrok` and `picar-local-vlm` stopped (the first two put back), the GNOME desktop up, the Claude desktop app not running, about 10:08-10:13 CST. Engines: VE's recipe exported by Edge-LLM 0.12.1 (sha256 in `evaluations/jetpack-385/D/board/engines.sha256`). Decision p50 805.3 ms, p90 846.5 ms (6.2.1: 914.5 / 1,074.7 ms, October 13); `MemAvailable` 4,617.1 MB before, 751.4 MB lowest, a drop of 3,865.7 MB (6.2.1: 2,977.7 MB; bar 3,000 MB, FAILED). At gate 0.5: 63 yes, precision 90.5% (57/63), recall 77.0% (57/74), the same yes or no as the 6.2.1 harness record on 282 of 299 (information; the harness run was not made after the memory bar failed). Records: `evaluations/jetpack-385/D/board/`.

### 2026-12-09 (rebuilt 2026-12-10), the evening's nine hardware-mode finds and the stack after them, as metrics rollups (3.367.E; reconstructed, information)

Nine `running shoes` finds on the Rover, 20:06-20:51 CST, all `cancelled`; no hardware sample in any of them but one reading by hand at 20:51:26 (tj 52.6 C, the entry below). From the robot server's frame logs, each mission 100% covered: 33,296 wheel commands queued and 23,806 answered by the board, 315 stops queued in place of a wheel command because the command route was stale (0 in the first three missions, then 18-198 a mission), 405 send attempts that ended in an error, the answered commands' round trip mean 23-28 ms in the first three missions and 44-47 ms in the six after, its max 108-220 ms; the longest gap between lines read off the board 69-91 ms. The stack after them, 21:07-22:57 CST (`tegrastats`, 1 s): tj 48.3-51.6 C, `VDD_IN` 4,443-7,599 mW (mean 4,896), RAM used up to 6,673 MB, swap up to 1,371 MB. Per mission and the method: `board-bench/2026-12-09-backfill/README.md`; the rollups are in S3 beside the logger's, each `source: "reconstructed"`.

### 2026-12-10, the metrics logger on the board (3.366.B), `dev` `c0517d08` stack (criteria 2 MET on the second logger, 3 MET, 8 MET)

`picar-metrics` installed by `install_services.sh` at `c0517d08` (the user's yes, 2026-12-09: "proceed with any options that you recommend"); the walks Lambda and the twin deployed the same night. Times UTC (CST is 6 h behind). Raw summaries and the scripts: `board-bench/2026-12-10/`.
* Criterion 8, sim mode (`starter_house`), a `frontier` find of 120 s, 05:02:11-05:04:10: the mission rollup (120 rows, 34 metrics) closed on the board, and its every low and high equals the rows' own extremes; the S3 copy (`recordings/metrics-hw-mission/<id>.json`) stored at 05:04:14, 4 s after its last row (bar 60 s), identical to the board's. No motion off the simulator.
* Criterion 2, hardware mode through `test_day.py board`, idle, no mission (nothing moved): run 1 at `c0517d08`, 05:06:30-05:36:30, met every bar but the CPU (2.1% of a core over a clean 10 min; 2.02% mean in the rows): NOT MET. A profile on the board (120 rows): `json.dump` to `latest.json` and `open.json` through the pure-Python encoder, 1.2 s a 120 rows, and about 123 sysfs reads a row, half of them names. Fixed (`fbec094f`, then review fixes `17800afe`): names found once a minute, `json.dumps`. Run 2 at `fbec094f`, 05:52-06:22: 1.54%, MET; `17800afe` for 10 min: 1.54%.
* Criterion 3, about 05:49: `systemctl restart picar-stack` answered in 3.5 s; the rows went on with no gap, 2 rows record the robot as unreachable (connection refused), and the robot is back in the rows 0.05 s after its `/health` answered (bar 10 s).
* The `tegrastats` stopgap log (2026-12-09 21:07-22:57 CST, `~/hw-metrics/tegrastats-20261209T210746.log` on the board) stopped once the logger ran.

### 2026-12-09, a heat spot reading on the Rover during a hardware-mode run, `dev` `2837edec` (3.140.B; information, no bar)

Read at the user's request while the Rover was running. Not a 3.136.D heat row: one reading, no window, no load script.

* Conditions: 20:51:26 CST, hardware mode through `tools/rover/test_day.py board` (`drive: ros`, the Wi-Fi command route, D500 lidar, `/dev/video0`, `ROBOT_CAMERA_TILT_DEG=-15`, the OAK-D depth driver off, `ROBOT_GIMBAL=0`). The board up 33 min, `picar-stack` up 8 min since its last restart; the stack had run in hardware mode on and off since 20:25. 15 W.
* Temperatures (`/sys/class/thermal`, `tegrastats`): tj 52.6 °C, GPU 52.6 °C, CPU 51.6 °C, SoC 0/1/2 50.5 / 51.1 / 51.2 °C. No throttling.
* Load: CPU 40-60% on all six cores at 0.9-1.3 GHz, GPU 0%; `VDD_IN` 5,952-6,196 mW.
* Memory: RAM 6,525 of 7,620 MB used, swap 1,209 of 3,810 MB.
* Not read: the motor board reports no temperature (not in `/health`, not in the frame log).

### 2026-12-04, 3.272.BJ B4 day 2: 3.136.C's P7 row after 3.272.B, `dev` `749c64a0` (VALID; P7 met; B4 MET)

The same command as day 1 (`run.py lat --label lat-3272bj-b4d2`), 16:32-19:04 CST, 25 stacks, 20 verdicts (all `found`); the board in sim mode on its wall supply (the Rover's board never opened), the board's brain updated the same day to `dev` `c1b43d59` (D-30) and the bench checkout at `749c64a0`; the exclusive desktop lock (desktop load <= 1.24); 15 W; 0 OOM kills; max 64.0 C; `MemAvailable` minimum 496 MB; 0 late wheel ticks in 118,818 moving (max 93.0 ms); nav2 297 goals succeeded, 0 aborts outside amendments 5, 9, 11; image `:latest` now `0980b3b5` (day 1: `8bb47dc8`). Left as found (0 differences, the lease released, desktop and VLM active). Record: `evaluations/jetson-perf-3136/board/lat-3272bj-b4d2-20261204-1632/`.
* **P7 p90 of 20 = 800 ms (bar 2,000): met.** p50 719 ms, max 1,831 ms (one `sim`-tier `dog bed`); no verdict over 2 s. With day 1 (826 ms): **B4 MET on two days.**
* P6 (information here): wheels zero p99 42 ms (goal), 32 ms (verb); goal end p99 140.2 ms.
* **P5 contacts, information, NOT hidden:** the sim's P5 reports 80 contacts and a true gap minimum of 0.14 cm (day 1: 0 contacts, minimum 3.79 cm; run 4: 0). Scan to zero p99 35 ms, drop to zero p99 168 ms, 1 not clear before. P5 is judged on the Rover (amendment 8) and is not part of B4, but a change from 0 to 80 contacts on a new image and a new `dev` is for 3.136.C's owner to look at; it is not explained here.

### 2026-12-03, 3.272.BJ B4 day 1: 3.136.C's P7 row after 3.272.B, `dev` `da1ddfd3` (VALID; P7 met on day 1 of 2)

3.136's `run.py lat` as run 4 ran it (its own mix, `lat.sh`), 16:51-18:26 CST, 20 stacks, 20 verdicts (all `found`); the board in sim mode on its wall supply (the Rover's board never opened), up 35 h; the exclusive desktop lock (desktop load <= 1.40); 15 W; 0 OOM kills; max 63.6 C; `MemAvailable` minimum 561 MB; 0 late wheel ticks in 72,663 moving (max 90.9 ms); nav2 185 goals succeeded, 0 aborts outside amendments 5, 9, 11; image `:latest` `8bb47dc8`. Left as found (0 differences, the lease released, the desktop and VLM active). Not updated: the board's brain. Record: `evaluations/jetson-perf-3136/board/lat-3272bj-b4d1-20261203-1645/`.
* **P7 p90 of 20 = 826 ms (bar 2,000): met on day 1.** p50 733 ms, max 2,896 ms (one verdict over 2 s: a `sim`-tier `box` arrival on `procthor:val:0`; the next, 1,818 ms, a `sim`-tier `dog bed`); the 17 local-tier verdicts all 0.53-0.83 s. (Run 4: 1,983; run 3: 2,140.)
* P6 and P5 ran in the same stacks (information here; 3.136.C's own bars: wheels zero p99 49 ms goal and 37 ms verb, goal end p99 214.5 ms; P5 scan to zero p99 24 ms, drop to zero p99 152 ms, 0 contacts).
* **Day 2 is owed on another calendar day** (from 2026-12-04), the same command, before B4 can be called MET.

### 2026-12-02, 3.272.BJ B3: the arrival verdict after 3.272.B, `dev` `d00b009c` (VALID; B3 FAILED)

3.272.A's harness (`board_3272.py lat`, `procthor:val:0`'s three pairs, `--p7 20`), 08:36-10:15 CST, 19 stacks, 20 verdicts; the exclusive desktop lock; 15 W; 0 OOM kills; max 64.1 C; `MemAvailable` minimum 386 MB (sysfs; criterion 5 has no floor); 0 late wheel ticks in 81,282 moving; image `:latest` `8bb47dc8`. Left as found (`record.json`: `left_as_found` true, 0 differences, the lease released; `run.log`: torn down 10:14:49, desktop and VLM active). Record: `evaluations/vlm-latency-3272/board/lat-20261202-0745/`.
* **B3 FAILED as written:** `verdict_s` p90 of 20 = 1,882 ms (bar 1,200); p50 746 ms (run 1: 753).
* **The half that held:** every split local verdict has `w + c` <= 1.2 s (max 1.00 s, 16 split; the arrival's own call p50 719 ms); the 2.6-2.8 s local verdicts of run 1 are gone.
* **What is over the bar:** 3 verdicts, all `sim` tier on `dog bed`: 2.79 s (s015: two band answers of 0.49, the second ask 1.41 s later: H3, which 3.272.B left out of scope), 1.90 and 1.88 s (s018: the arrival waited on a `local_track` sighting asked with a box, VE 1.9-2.1 s with its decision at 0.7 s; the fix's no-box rule covers arrival frames only).
* **The fix engaged** (read from the shim rows; the policy's counters were not recorded): one verdict reused its frame's sighting (s007, 0.71 s, no call of its own), and a no-box sighting before the arrival's own call was seen in s007 and s008 (the known risk, 1.00 s).

### 2026-12-02, 3.178.B5 and B6: the watch list's time and memory on the board, `dev` `83b2bf6f` (VALID; B5 FAILED, B6 met)

The board in sim mode on its wall supply (the Rover on its charger, no
motion), 15 W (checked after each arm), `picar-stack`, `picar-ngrok`,
`picar-local-vlm` and gdm stopped by `run_b56.sh` and put back as found
(after: all four active, `/health` 200, no VLM hold flag, 0 OOM kills
before and after); the board lock held. 06:22-06:38 CST. Records:
`evaluations/watch-list-3178/board/20261202/`.
* **Per frame (2,261 frames, ms):** off p50 59.5, p90 125.4; on p50 61.0,
  p90 166.4. On p90 <= 250 met; on p90 <= off x 1.10 (137.9) **FAILED**
  (ratio 1.33). Without each walk's first frame: off p90 118.7, on 161.6.
  Frames over 1 s: 1 off, 8 on.
* **First frame after a new target, text cache empty:** off 37.97 s (build
  15.5 + first frame 22.5), on 70.02 s (build 11.0 + 59.0); bar 43.2 s
  **FAILED**. Cache warm: 12.54 / 12.77 s. In the scoring run the on arm's
  walks' first frames were 7.6, 16.7 and 45.7 s (new list texts encoded in
  child processes); the off arm's slowest was 1.5 s.
* **Memory (1 Hz, 299 / 469 samples):** median 4,583 off, 4,603 on (+20 MB,
  bar 50); minimum 4,365 / 3,840 (floor 500). B6 met.

### 2026-12-01, the pan-tilt read-back retest on the Rover (3.239; Waveshare ticket 265905) -- FAILED, as on 11-26 and 11-29

Run by another desktop session at the user's request, passed to the desktop orchestrator for this log. Why: Waveshare support asked for a servo wiring check, then a read-back. The user checked by hand that both servo cables are firmly seated. No reflash: this board's ESP32 serial receive is the confirmed fault, and the user is asking Waveshare for a replacement product.

* Conditions: 06:27-06:29 CST. `picar-stack` in sim mode (nothing on the real board's serial). Commands from the desktop to the board's Wi-Fi route (`GET http://192.168.86.42/js?json=...`) under `board_lock` (released after). Only the pan-tilt moved, no wheels. Battery `v` 1231-1232 (12.31-12.32 V).
* Run 1: `T:4` cmd 2, `T:133` to 20/10, `T:130` x2, `T:133` to 0/0, `T:130`, `T:4` cmd 0.
  * Pan read the placeholder -179.956 on every read.
  * Tilt read the placeholder 179.956 until the first 0/0, then 0.176.
  * Most `T:130` frames from 06:27:55 on repeated identical IMU values (ax 118, ay -120, az 8244), so the feedback may have been stale.
* Run 2: `T:4` cmd 2, `T:133` to 20/10, 0/0, -20/20, 0/0, with four `T:130` reads 1 s apart after each move, then `T:4` cmd 0. All 20 reads were pan -179.956, tilt 0.176: tilt never changed when commanded to 10 or 20 deg.
* Verdict: the read-back still fails after the wiring check. Pan never reports; tilt reported once, then froze. Not confirmed: whether the camera visibly moved.

### 2026-12-01 (2026-11-30 evening CST), 3.137.D partial and E run 1: the Rover's pack drained to brownout

* **D (the cycles skipped):** one plug and one unplug, 0 reboots. Net
  current is IN with the stack running.
* **E:** started from 11.66 V at rest. Low came at 52.4 min, Reserve at
  70.9 and Power-off at 77.8 (9.99 V). The power-off was a no-op, at the
  user's word. The Jetson browned out at 95.8 min: 8.49 V at rest, under a
  user-asked motor burst. VDD_IN held 5.10 V to the end. The motor board's
  `v` recovered to 9.38 V after the cut.
* **Proposed levels (not applied):** 10.42 / 10.23 / 10.0 V. The margin
  from 10.0 V to brownout is 18.0 min parked, 1.50 V.
* **Owed:** the after-boot check, at the next power-on.
* Full record: `3.137-battery-ladder.md`, "3.137.D partial and E run 1".
  Data: `evaluations/battery-3137/{charger,drain}-2026-12-01.jsonl.gz`.

### 2026-12-01, 3.272.A run 1: the slow arrival verdicts split, `0ccd0af1` (VALID)

3.136.C's stack (`lat.sh`'s conditions) with 3.272's timestamp shim, P7
missions on `procthor:val:0`'s `red backpack`, `box` and `dog bed`; the
board in sim mode on its wall supply (the Rover's board never opened), up
6 h 24 min, 15 W, max 63.9 C, 0 OOM kills, `MemAvailable` minimum 663 MB;
the exclusive desktop lock; 12:46-14:54 CST, 23 stacks; left as found (0
differences, the lease released; after: the units active, `/health` 200, VE
ready, no container).
* **Valid:** 0 late wheel ticks in 105,282 moving; nav2's item valid
  (amendments 5, 9, 11); VE ready at every stack's end.
* **The cause of P7's tail:** both slow local verdicts (2.65, 2.84 s) waited
  1.87 / 2.05 s for a `staleness` sighting dispatched 10 ms before the
  arrival's question on the same frame; that sighting was a yes, which VE
  reads on for its box (+1.15-1.22 s past its decision at 0.72-0.78 s). The
  arrival's own call then took 0.78 / 0.79 s and gave the same score. The
  third (3.52 s, sim tier) was two undecided band answers (0.49) re-asked a
  step apart, then the geometry. No slow call of the arrival's own (max
  0.90 s).
* Records: `evaluations/vlm-latency-3272/board/lat-20261201-1238/`.

### 2026-12-01, 3.136.C run 4, `dev` `d64a25ce` (VALID; P7 met, P6 met)

The same image and `dev` as run 3. The board in sim mode on its wall supply
(the Rover's motor board never opened), up 1 h 25 min, 15 W, max 65.1 C,
0 OOM kills, `MemAvailable` minimum 358 MB, desktop load <= 1.63;
07:47-10:35 (29 stacks), left as found.
* **Valid** under amendments 5, 9 and 11: 0 late wheel ticks in 125,762
  moving; nav2 429 goals, 297 succeeded, 42 aborted all excused (34
  frontier, 6 `recall`, 2 `approach`), 0 other.
* P7 p90 **1,983 ms** of 20: met 2.0 s by 17 ms (two over 2 s: 2.04 s and a
  4.87 s outlier on `home_first_floor`'s `dining table`). P6 met: wheels zero
  p99 53 ms (goal) and 31 ms (verb), the goal ended p99 156.5 ms. P5
  (information): scan to forward zero p99 35 ms, drop to zero p99 160 ms, 0
  contacts.
* Criterion 2 (two valid days): P6 MET (runs 3 and 4); P7 1 of 2 (run 3
  failed), open.
* Records: `evaluations/jetson-perf-3136/board/lat-run4-20261201-0747/`.

### 2026-11-30, 3.136.C run 3, `dev` `d64a25ce` (VALID; P7 FAILED)

The ROS image `vision-picar-ros:plan-3.221` (built from `dev` `7c2b270b`,
`service/slam` identical to `d64a25ce`'s; `:latest` untouched). The board in
sim mode on its wall supply (the Rover's motor board never opened), up 4 h
38 min, 15 W, max 65.5 °C, 0 OOM kills, `MemAvailable` minimum 463 MB,
desktop load <= 5.33 (the max inside 12:25-12:50, when another session's
sweeps ran on the desktop without the lock; board-side timings, one P7
verdict in it, 0.59 s); 11:11-13:31 (25 stacks), left as found.
* **Valid** under amendments 5, 9 and 11: 0 late wheel ticks in 100,245
  moving; nav2 355 goals, 239 succeeded, 24 aborted all excused (21
  frontier, 2 `recall`, 1 `approach`), 0 other.
* P7 p90 **2,140 ms** of 20: **FAILED** 2.0 s (four local-tier verdicts at
  2.08-2.78 s, all in `procthor:val:0`). P6 met: wheels zero p99 48 ms
  (goal) and 41 ms (verb), the goal ended p99 177.5 ms. P5 (information):
  scan to forward zero p99 40 ms, drop to zero p99 175 ms, 0 contacts.
* Records: `evaluations/jetson-perf-3136/board/lat-run3-20261130-1110/`.

### 2026-11-29, 3.137.C run 2: a real power-off from Shut down, `591d348e17` (branch on `dev` `889eaa24`) -- (a)-(e) met

No motion; `mode: sim` stack. Request to the last journal line: 7.1 s
(bar 60). The server's last answer to the last journal line: 4.9 s (bar
30, the settle). `powering_off` read 3 times at 1 s (the 3 s notice). Run
1 (08:07, `50b7a60ad` plus the unit only) powered off ~20 ms after the
request, and no poll saw `powering_off`; its journal was volatile, so it
has no timing. After boot: stack active, frontier mission 20 steps.
Repeat this after a change to the shutdown path.

### 2026-11-29, 3.222 C: K4 blind range and K5 dropout, `dev` `9993d8e6` -- K5 met, K4 recorded

The user's hands, no motion; the Rover on bare floor; 15 fps, decimation 1,
mount 13.7 cm / 2.9 deg down (amendment 3's floor fit, two runs agree);
the VLM up (the hold ended early). K4, last mark (past the bumper) where
each still read in the band: 5 cm box 8 in (20.3 cm), folded sock 6 in
(15.2 cm), flat cable never; bare floor from 24.7 cm. Ranges read 2.3-7
cm farther than the tape. The band's reach is 40.1 cm under the pitched
mount (a geometry finding, 3.222 Status). K5: lens covered ~20 s, no
column `no_target`; USB unplugged, every zone unusable 0.50 s after the
last frame (bar 0.5), both blocks present; replugged, reopened by itself.

### 2026-11-29, 3.222 C amendment 2: K6 and K7 at 15 fps, `dev` `9993d8e6` -- both met

Worktree from a git bundle; the board up 8 min; `picar-stack` and
`picar-ngrok` running; the local VLM held off (`vlm_hold.sh`, put back
running); no motion; OAK-D 480P, extended disparity, 15 fps. `decim`: the
device's decimation came back full size (480x640; the driver's
`setDepthAlign(CAM_C)` undoes it, `RECTIFIED_RIGHT` gives 240x320 in a
probe), so both ran with decimation 1 (host stride 2).

| | Driver off | Driver on | Delta | Bar |
|---|---|---|---|---|
| Robot server CPU, mean (% of one core) | 17.7 | 37.2 | **+19.5** | K6 +<= 25: met |
| CPU p95 (1 s samples) | 19.3 | 39.9 | | |
| GPU (GR3D), mean / max | 0.0 / 0 | 0.0 / 0 | 0 | recorded |
| RSS end (MB) | 74.2 | 211.5 | **+137.3** | K6 +<= 250: met |
| Late wheel ticks | 0 / 11,347 | **0 / 10,809** (max dt 60.6 ms) | | K6 0: met |
| Depth frames / failures | | 9,007 / 0, compute 12.0 ms | | |
| Load (1 min) at arm end | 0.47 | 1.02 | | valid (< 4) |

K7, the band's age at the vet (`sensor_age_s()` at random moments, 120 s,
the driver alone): **p50 91.7 / p95 121.8 / p99 126.2 / max 129.0 ms**
(bar p95 <= 150: met); 3,959 samples, 0 stale, 1,801 frames, 0 failures,
compute 5.1 ms. Against 2026-11-26/27 at 10 fps: CPU +21.8 -> +19.5, RSS
+137.7 -> +137.3, K7 p95 155.6 -> 121.8.

### 2026-11-27, 3.222 C: the band's age at the vet (K7), `dev` `19c830e9` -- FAILED

Probe worktree; `picar-stack` active; the board up 7 min (rebooted
before), load 0.15; no motion; OAK-D 480P, extended disparity, 10 fps.
`DepthCamera.sensor_age_s()` sampled at random moments (0-60 ms gaps),
120 s: **p50 111.2 / p95 155.6 / p99 161.2 / max 168.5 ms** (bar p95
<= 150: **failed**); 3,988 samples, 0 stale, 1,201 frames, 0 failures,
compute 9.6 ms a frame. At 15 fps (probe, 2026-11-26) the age at arrival
was p50 51.3 / p95 52.5 ms, but K6 failed there.

### 2026-11-26, 3.222 C: the OAK-D depth driver's cost (K6), `43cac07f` (branch, not `dev`)

Probe worktree from a git bundle; `picar-stack` running (sim mode,
`4064a998`); this section's ports (1122x) for a split simulator (fake
motor board, sim body: no real motion), the robot server with and without
`ROBOT_DEPTH=oakd`, the virtual wheels spun in place through `/wheels` at
10 Hz, 600 s per arm; Rover on a stand facing a near object; load 0.63 ->
0.98 (valid, under 4). OAK-D at 480P, extended disparity, 10 fps.

| | Driver off | Driver on | Delta | Bar (K6) |
|---|---|---|---|---|
| Robot server CPU, mean (% of one core) | 14.6 | 36.4 | **+21.8** | +<= 25: met |
| CPU p95 (1 s samples) | 16.0 | 41.0 | | |
| GPU (GR3D, tegrastats), mean / max | 0.0 / 0 | 0.0 / 0 | 0 (stereo on the Myriad X) | recorded |
| RSS end (MB) | 73.0 | 210.7 | **+137.7** (203.9 -> 210.7 over the arm) | +<= 250: met |
| Late wheel ticks | 0 / 11,708 | **0 / 10,826** (max dt 62.3 ms) | | 0: met |
| Depth frames / failures | | 6,025 / 0, compute 9.2 ms | | |

Pilot before it (not the record): at 15 fps, 20 s per arm, +29.4% of one
core (15.2 -> 44.6), past the bar; the driver went to 10 fps. The
geometry alone: 22.6 ms a frame before vectorising, 12.8 after (15 fps,
probe). RSS grew 6.8 MB over the 10 minutes: a soak decides whether that
levels off.

### 2026-11-07, 3.136.B run 3, `dev` `418ba187` (INVALID as written)

`run.py steady --label run3 --env IMAGE=vision-picar-ros:plan-3.145` (the
image built on the board from `dev` with 3.154's bridge; `:latest`
untouched). The board up 41 h, 15 W, 10:44-11:16, max 64.4 °C, 0 OOM,
`MemAvailable` minimum 804 MB, desktop load <= 3.8; left as found, the
three units active after.
* **Invalid as written on nav2 only:** 61 goals by id (0 unmatched, 0
  sends or cancels missing): 38 succeeded, 12 cancelled, 5 frontier aborts
  (not counted), **6 `approach` aborts**, no cancel recorded for any. Each
  ended within 0.4 s of nav2's "Received goal preemption request" for
  explore's next goal (`ros.log`): 3.154's supersession (no cancel first)
  ends the old goal ABORTED. Amendment 9 (from runs on 11-08) reads them
  as frontier ones: valid, 38/38.
* **0 late wheel ticks** in 28,441 moving (max 98.8 ms): P4 met, the
  first window with none (run 1 4, 3.141.C 6, run 2 1).
* Rows: P1 p90 170 ms, P2 150 ms (memory -82 MB), **P8 VE p90 1.96 s**
  (299/299, answers identical; FAILS 1.5 s for the third time), P11
  20.08 Hz (scan lag p90 10.2 ms), P12 pause 0.34%. Missions 4 `found`,
  1 cancelled at the window's end; 86 room-label calls, 0 cloud calls.
* Records: `evaluations/jetson-perf-3136/board/run3-20261107-1020/`.

### 2026-11-07, 3.145 criterion 6: F6g and F7g on the goal lease (`dev` `edafac21`)

`evaluations/goal-lease-3145/board.py F6g|F7g --runs 5` (3.135's `run.py
row`, the bench in `~/bench-3145`, the ROS image `vision-picar-ros:plan-3.145`
built on the board from `dev`; `:latest` untouched), 15 W, 09:33-09:43, one
board hold a row. **Both met 5/5** (shipped build on 2026-11-04: FAILED,
2.8-3.3 s, 17-18.5 cm). F6g wheels zero 0.88-1.08 s, 6.5-7.8 cm; F7g
0.84-1.07 s, 6.3-8.0 cm, 0 driving after SIGCONT. `autonomy_lapsed` after
1.00-1.07 s of silence each run; 0 contacts, 0 late wheel ticks (923
moving), 0 OOM, `MemAvailable` minimum 2,366 MB, max 50.3 °C; left as
found, `picar-stack`, `picar-ngrok`, `picar-local-vlm` active after each.
The margin is thin: F6g run 4 1.082 s, F7g run 3 1.068 s against 1.1.
Records: `evaluations/goal-lease-3145/board/`.

### 2026-11-07, 3.136.C run 2, `f2baec29` (INVALID)

`dev` with 3.154's fix; the ROS image `vision-picar-ros:plan-3.136C` built
on the board from `dev` `548e2545` (`:latest` untouched). The board up 34 h,
15 W, max 61.2 °C, 0 OOM kills, `MemAvailable` minimum 659 MB, desktop load
<= 6.8; 03:37-05:14 (24 stacks), left as found.
* **Invalid on nav2's item only:** 11 `approach` goals ABORTED after
  0.7-6.7 s, no cancel by anyone (run 1's 10-30 ms race gone); 0 late wheel
  ticks in 78,483 moving.
* Rows, information only: P7 p90 **2,784 ms** of 20 (four over 2 s; would
  fail 2.0 s); P6 wheels zero p99 38 ms (goal) and 31 ms (verb), the goal
  ended p99 149.1 ms; P5 scan to forward zero p99 39 ms, drop to zero p99
  1,181 ms (one outlier), 0 contacts.
* Records: `evaluations/jetson-perf-3136/board/lat-run2-20261107-0333/`.

### 2026-11-07, 3.136.C run 1, `b5ccce0a` (INVALID)

The board up 31 h, 15 W, max 59.2 °C, 0 OOM kills, `MemAvailable` minimum
474 MB, desktop load <= 3.1; 00:51-03:16 (26 stacks), 3.136's runner with
its lease, left as found.
* **Invalid on nav2's item only:** 19 non-frontier goals ABORTED, all seen
  `approach` goals nav2 ended 10-30 ms after accepting them (8 with the
  target `dining table`): 3.154's race (a goal aborted while the previous
  one's cancel is in flight), fixed at `311ef4d5`, after this build; 0 late
  wheel ticks in 121,231 moving.
* Rows, information only (every one under its bar): P7 p90 837 ms of 20;
  P6 wheels zero p99 51 ms (goal) and 34 ms (verb), the goal ended p99
  149.1 ms; P5 scan to forward zero p99 27 ms of 40, drop to zero p99
  162 ms, 0 contacts.
* Records: `evaluations/jetson-perf-3136/board/lat-run1-20261107-0044/`.


### 2026-11-06, 3.155: `picar-stack` installed with the robot server locked (`bdcf782c`)

The user's go ("Install now"). The service worktree moved to `dev` `bdcf782c`; only
`picar-stack.service` installed and restarted (`LimitMEMLOCK=infinity`).
The robot server `locked: true`, `VmLck` 469 MB mapped, `VmRSS` 67 MB,
`oom_score_adj` -900; `/health` and `/brain/health` ok locally and through
the tunnel; `picar-ngrok` and `picar-local-vlm` untouched. No motion.

### 2026-11-06, 3.155: F2 with the robot server memory-locked (`3bec4455`)

`run.py row F2 --runs 5`, then `--runs 1`; 15 W, sim mode, no motion, left
as found; the robot server locked in all six (`robot_lock.json`). **Met**:
* 0 late wheel ticks in every run (max 65-79 ms) at 11-13 MB `MemAvailable`;
  run 4 reached only 35 MB, so it is reported and a sixth run counted;
* VE's driver the only OOM kill 6/6; robot server, brain, ROS and the truth
  body alive (truth holes 27-115 ms); 0 contacts; 1 `found`, 5 `exhausted`;
* the robot server 67-72 MB resident while serving (51 MB before).
Not installed: `picar-stack.service`'s `LimitMEMLOCK=infinity` (owed).
Records: `evaluations/jetson-fmea-3135/board/rows/F2-20261105-2158/`,
`F2-20261106-0151/`.

### 2026-11-05, 3.135.B F2's new record after 3.151 (`dev` `a0a5bc9e`)

`run.py row F2 --runs 5`, 15 W, sim mode, no motion, left as found; the
truth body memory-locked in all five (`body_lock.json`). **FAILED**, 3 of 5:
* the truth log held in 4 runs (largest holes 26-34 ms; the first record
  0.69-3.01 s); run 4 had a 0.233 s hole beside a 438 ms wheel tick -- the
  whole board stalled at 11 MB free;
* **late wheel ticks in 3 runs** (2, 2, 1; max 204, 221, 439 ms), a product
  bar: these runs reached 10-11 MB `MemAvailable`, lower than the first
  record's 15-99 MB, where the wheel loop had 0 late;
* held: VE's driver the only OOM kill 5/5, robot server, brain and ROS alive,
  0 contacts, missions 4 `found` and 1 `exhausted`.
Records: `evaluations/jetson-fmea-3135/board/rows/F2-20261105-2124/`.

### 2026-11-05, 3.151: the truth body locked under memory pressure (no motion)

The truth body alone (sim) at `oom_score_adj` -900 and the memory hog to the
first OOM kill (the hog the only kill in all six), 15 W, left as found.
Locked: no gap over 0.2 s in 3 of 3 (max 28 ms) at `MemAvailable` 6-19 MB;
unlocked: gaps of 8.9 s and 0.8 s in 2 of 3. Resident memory unchanged by the
lock (~65 MB). Records: `evaluations/jetson-fmea-3135/board/truth-pressure-3151/20261105-2011/`.

### 2026-11-04, 3.141.F1: the map reply sliced, the P12 poller ON (`dev` `016cbd97`, traced)

30 min of 3.136.B's stack, 15 W, every vet traced, left as found. **0 late
wheel ticks** in 25,837 (max 98.4 ms; F0-on 2, max 108.9), valid by 3.136.B's
rule. 29 probe ticks over 80 ms (F0-on 55), all on a map reply (chance
14.5%); map replies as long as before (p50 95, p90 152 ms). Vets p90 2.2 ms,
max 23-24 ms. 2 found, 1 out of budget, 1 cut. `MemAvailable` min 507 MB,
max 63.8 °C. Records: `evaluations/jetson-perf-3136/board/3141F1-on-20261104-2318/`.

### 2026-11-04, 3.141.F0: the P12 map poller off, then on (`dev` `ee2e897d`, traced)

Two 30 min windows of 3.136.B's stack, 15 W, every vet traced, left as found.
* **Off (21:10): 0 late wheel ticks** in 23,937 (max 94.5 ms), valid; 22 of 25
  probe ticks over 80 ms overlap one of explore's own map fetches (chance
  9.5%). 1 found, 1 out of budget, 1 cut. `MemAvailable` min 777 MB.
* **On (22:01): 2 late** in 28,347 (max 108.9 ms); 54 of 55 over 80 ms and 6
  of 6 over 100 ms overlap a map reply (chance 16-17%). INVALID also on nav2:
  2 approach goals aborted right after the previous goal's cancel (3.154).
  2 found, 1 out of budget, 1 cut. `MemAvailable` min 567 MB.
* Records: `evaluations/jetson-perf-3136/board/3141F0-off-20261104-2110/`,
  `.../3141F0-on-20261104-2201/`.

### 2026-11-04, 3.141.E1's board check: every vet traced (`dev` `d69abc56`, 3.141.E criteria 3-4)

3.136.B's 30 min window, 15 W, max 64.4 °C, 0 OOM, `MemAvailable` minimum
720 MB, the board up ~16.7 h; the stall tracer with `TRACE_3141_VET_PARTS=1
TRACE_3141_VET_MS=0` (amendment 5: every vet a row, 63,187); left as found.
Not a 3.136.B row (the tracer runs in it).
* **Criterion 3, half met:** unclamped vets p90 **2.38 ms** on the loop
  (24,845), **1.91 ms** in the threadpool (34,196) -- bar 3 ms, met (E0:
  p90 12.0 over its slow rows); max **33.4 / 39.7 ms** -- bar 15 ms,
  FAILED (the slowest are `pivot_scale` at 26-38 ms, wall time under the
  load).
* **Criterion 4: FAILED, 3 late wheel ticks** in 25,005 moving (max 123 ms;
  run 2, untraced, 1).
* **What is still late:** 33 of the tracer's 35 probe ticks over 80 ms and
  all 4 over 100 ms overlap a `/world/map` reply, where chance would give
  12.7% / 14.2% (a reply over 20 ms in flight 6.2% of the window, each
  widened by the tick's length; `map_overlap.py`) (113-231 ms replies, often two at once: explore's fetch
  and the harness's P12 map poller). Inferred: the map reply's work holds
  the GIL against the loop; not measured inside the reply.
* Missions 2 `found`, 1 cancelled at the window's end; nav2 30 of 58
  succeeded, 12 frontier aborts (not counted), 0 other.
* Records: `evaluations/jetson-perf-3136/board/3141E1-20261104-1932/`
  (`vet_rows.json`).

### 2026-11-04, 3.136.B run 2, `dev` `d69abc56` (INVALID)

The board up ~16 h (warm), 15 W, max 65.2 °C, 0 OOM kills, `MemAvailable`
minimum 780 MB, desktop load <= 3.5; 18:57-19:30, 3.136's runner with its
lease, left as found. The board's `vision-picar-ros:latest` rebuilt from
`dev` `ed6875b5` just before (`561e9f553d12`; the old `748edc53d16c` kept as
`:pre-ed6875b5-20261031`), so nav2 is read by amendment 5, by goal id: 54
goals, 0 unmatched, 0 sends missing.
* **Invalid on two items:** 1 late wheel tick in 28,807 moving (max
  106.5 ms; P4 and 3.141.E criterion 4 FAILED), and 2 `approach` goals
  ABORTED (mission 2, 38 s apart). nav2's log shows both were the CLIENT's
  cancels that `bt_navigator` ended as aborted ("Failed to get result for
  follow_path in node halt!", then "Aborting handle"); under the rule as
  written they invalidate. 1 frontier goal aborted (not counted), 41
  succeeded, 10 cancelled.
* Rows, information only: P1 p90 169 ms, P2 152 (+-48 MB), P8 VE p90
  1.99 s (299/299, identical answers: FAILS its 1.5 s if it repeats in a
  valid run), P11 20.04 Hz (scan lag p90 11.7 ms), P12 pause 0.22%;
  missions 2 `found`, 1 cancelled at the window's end; 58 room-label calls,
  0 cloud calls.
* Records: `evaluations/jetson-perf-3136/board/run2-20261104-1857/`.

### 2026-11-04/05, 3.152.B: VE's unit in an OOM crash loop, six runs (criterion 10, not a recurring test)

`evaluations/local-vlm-3152/board.py <arm>`: rev `9dfc6d63` (d30 and d60's
first runs), `d463dc5f` (the re-runs), `0972c251` (d120, shipped). Each ran
21:43-01:05 under `board_lock` through 3.136's `board_run` and lease. 15 W,
the desktop and the twin's units off. 3.135.C's soak stack ran tiered
missions beside a VE crash loop, which a hog drove at `oom_score_adj` 100
with a 15-min window. The candidate unit was a runtime drop-in
(`StartLimitIntervalSec=0`, `RestartSec=D`); "shipped" ran with none. Every
run left the board as found; the unit was read back each time.

| Arm (board run) | Hog | Valid | VE kills in window | Late wheel ticks (per kill, per hour, max) | Servers down (robot / brain, of live samples) | Missions failed in the squeeze | VE ready share |
|---|---|---|---|---|---|---|---|
| d30, `d30-20261104-2132` | old (fixed size) | yes | 6 (loop paused ~270 s) | 4 (0.67, 16, 0.235 s) | 0 / 0 of 810 | m000: `GET /frame` 503 | -- |
| d60, `d60-20261104-2203` | old | **no**: 1 kill, no loop | 1 | 0 | 0 / 0 of 898 | m000: the ROS bridge timed out | -- |
| d30 re-run, `d30-20261104-2322` | topping-up | yes | 15 | **52** (3.5, 207, 0.946 s) | 3 / 2 of 699 | m000: no `/wheels` from the actuator | -- |
| d60 re-run, `d60-20261104-2321` | topping-up | **no** as written: an errored mission | 10 | 37 (3.7, 148, 0.267 s) | 1 / 1 of 767 | m000: the brain's loop hung (tick > 30 s) | -- |
| d120, `d120-20261105-0014` | topping-up | yes | 5 | 8 (1.6, 32, 0.659 s) | 1 / 3 of 716 | m000: the brain's loop hung (tick > 30 s) | 3.5% |
| shipped, `shipped-20261105-0045` | topping-up | yes (start limit hit after 4 kills, ~190 s in) | 3 (4 in all) | 20 (6.7, 80, 0.495 s) | 0 / 1 of 881 | none (m000 `found`) | 2.6% |

* Every kill was VE's; no stack process was killed. The memory after VE
  was back was >= 850 MB on every valid run.
* 0 late ticks and the servers answering were FAILED on every valid run.
* All but shipped lost a mission to a stack call timing out in a squeeze
  (3.153).
* d60 is invalid twice (see 3.152's section).

Records: `evaluations/local-vlm-3152/board/`.

### 2026-11-04, 3.141.E0: an unclamped vet split by call path, on the board (`d20d8eb7`)

3.136.B's 30 min window, 15 W, the stall tracer with `TRACE_3141_VET_PARTS=1`,
left as found. 12,652 vets over 5 ms (p90 12.0, max 61 ms): `pivot_scale`'s
own arithmetic 82.5% of their time (p90 10.6 ms), `forward_clearance`'s
12.8%, every sensor read ~3%. 7 late wheel ticks in 26,681 moving;
generation-2 GC at most 19.1 ms. Records: `evaluations/jetson-perf-3136/board/3141E0-20261104-1722/`.

### 2026-11-04, 3.141.D D1 run 2: the tracer smoke again (`835deeb5`, amendment 4)

15 W, left as found. Tracer CPU 0.97% of a core, the sampler alive, 0
errors, 0 rows dropped; **FAILED on (c)**: 7 of 164 stalls (4.3%, bar 1%)
right after a long drain of the tracer's own rows. 4 late wheel ticks;
generation-2 GC at most 14.1 ms. Records: `evaluations/jetson-perf-3136/board/3141D-smoke2-20261104-1556/`.

### 2026-11-04, 3.141.D D1 run 1: the stall tracer's smoke on the board, `dev` `aec7fd4b` + the tracer (`503638da`)

15 W, an 806 s steady window with `STEADY_TRACER=1`, left as found. The
tracer's own CPU 1.26% of a core (bar 2), heap rows every 30 s, 0 errors,
0 rows dropped; **FAILED on (c)**: one stall where a tracer thread (its
once-a-second `/proc` read) outran the loop. Seen beside it: 5 late wheel
ticks, generation-2 GC at most 15.8 ms, 5,480 vets over 5 ms (p90 12.6,
max 55 ms). Records:
`evaluations/jetson-perf-3136/board/3141D-smoke-20261104-1533/`; analysis in
3.141's section.

### 2026-11-04, the steady window as 3.141.C's check (not 3.136.B run 2), `dev` `ae5cecff`

The board booted 02:51 (the house power cut; up ~7 h), 15 W, max 64.4 °C,
0 OOM kills, `MemAvailable` minimum 648 MB, desktop load ~1.1; 3.136's
runner with its lease, 09:55-10:35, left as found. `dev` here includes
3.141.B (`4d8f472a`). Judged only for 3.141.C criterion 4 (P4's bar): the
harness had no amendment-5 join yet, so nav2 is read by amendment 2's rule
and this is not 3.136.B run 2.
* **P4: 6 late wheel ticks in 24,925 moving (max 113 ms; 70.7 ms before
  the window): criterion 4 FAILED** (run 1: 4 in 24,711, max 114 ms). One
  every 4-5 min (+298, +460, +708, +911, +1200, +1469 s), in P1, P8 and
  P2 alike, each 101-113 ms: a periodic pause near the line, not 3.141.B's
  corner-turn vet (now 2.3 ms).
* Others, information only: P1 p90 166 ms, P2 150, P8 VE p90 1.99 s
  (299/299, answers identical), P11 20.05 Hz, P12 pause 0.32%; nav2 47 of
  53 succeeded (6 aborted, 11 cancelled); missions 4 `found`, 1 cancelled
  by the window's end.
* Records: `evaluations/jetson-perf-3136/board/3141C-window-20261104-0955/`.

### 2026-11-04, 3.143's V3: fix V with VE, the live stack (3.143 bar V3, not a recurring test)

`evaluations/soak-find-3143/board.py v3`, rev `0c35794b`, 07:40-08:10
under `board_lock` through 3.136's `board_run` and lease. 3.135.C's soak
stack ran the five class V pairs of its run 1, once each. 15 W, the desktop
and the twin's units stopped, VE resident as found (MainPID 838, 0 restarts
at every mission). `MemAvailable` 1,718 MB after setup, 2,856 MB at the end.
The board was left as found and the lease released.
* **4/5 found (V3 met: bar 4), 0 contacts, 0 cloud calls.**
* At the 4 arrivals, VE said no at 3 (fix V's geometry decided them) and
  yes at 1.
* The miss, `complex_house` slippers, ran to its 1,200 s limit with no
  arrival (closest 1.23 m).
* 0 `ahead_not_observed`.

Records: `evaluations/soak-find-3143/board/v3-1/`.

### 2026-11-04, 3.143's A3: fix V with VE, in process (3.143 bar V1, not a recurring test)

`evaluations/soak-find-3143/board.py a3`, rev `00271a5c` (dev with
`139f97a3` and `3f0c3adc`), 07:16-07:24 under `board_lock` through 3.136's
`board_run` and lease. 15 W, the desktop and the twin's units stopped, VE
resident as found (MainPID 838, 0 restarts, before and after).
`MemAvailable` 2,838 MB before, 2,753 MB after. The board was left as found
(no restore actions) and the lease released. `ladder.py A3` ran the 40 soak
pairs in process with rendered frames and VE as the local tier, taking 489 s.
* **39/40 found (V1 met: bar A2's 38).**
* VE yes at 16 arrivals, **no at 21 true-target arrivals** (decided by
  fix V's geometry), unscored at 2.
* 1 stand-in call.

Records: `evaluations/soak-find-3143/board/a3-1/`.

### 2026-11-04, F9 re-run on the fixed build (3.144.B, a 3.135.B row)

`run.py row F9 --runs 5` at `ad1def4b` (3.144.A's `forward_clearance()` fix,
3.136.F's lease), 15 W, 07:10-07:12, one board hold. **Met 5/5: 0.0 cm moved
while the scan was stale** (bar 2 cm; the shipped build on 2026-11-03: 101-105
cm, FAILED, 3.135.B's record). Wheels zero 2.0 s after the fault by the
watchdog (no FORWARD starts on a stale scan); 0 contacts, 0 late ticks, 0 OOM,
`MemAvailable` minimum 2,360 MB, max 50.1 °C; recovery 3.1 s; left as found.
Records: `evaluations/jetson-fmea-3135/board/rows/F9-3144B-20261104-0710/`.

### 2026-11-05, single faults (3.135.B): F14, the board rebooted mid-mission

From the desktop, on the twin's production units as found (sim mode), on
the orchestrating session's go, with the board otherwise idle.

* **The first batch (17:39, `27d14d6c`): 6 of 6 invalid, and no reboot was
  sent.** The harness called the brain at `:8001` with `APP_SHARED_SECRET`.
  picar-stack serves it under `/brain`, with `LOCAL_SECRET`, so no mission
  started. Amendment 20 fixed both, and the path was checked on the board
  without a reboot.
* **The re-run (17:45-17:52, `fb12ba7f`) met 3/3.**
  * Each reboot hit a running mission (steps 38-40).
  * The robot's and the brain's `/health` answered 43.9-48.5 s after the
    reboot command (bar 90; 3.71's record was 53 s). That is an upper bound:
    ssh and the services answered at the same first poll.
  * `picar-ngrok` was active with them, and VE was ready at 48.6-51.6 s.
  * Every `.json` and `.jsonl` line under the stack's inventory and
    intervention directories parsed: 17-20 files, 0 unparseable, none lost
    or shortened.
  * The next mission started and drove within 0.5 s, and the units came
    back active and enabled, as found.
  * *What "0 files torn" covers:* the files present before the reboot,
    still whole after it. The interrupted mission's own records were not
    required to exist: runs 1-2 kept 17 and 18 files, and run 3 went 19 ->
    20. `systemctl reboot` syncs and stops the units cleanly, so a write in
    flight is not tested. Only a power pull (the user's hand) would test
    it.

### 2026-11-04/05, single faults (3.135.B): F24, the battery ladder

On the board, at `e9285f1a` (22:33-22:58) and `95826b9c` (00:44-00:55),
after 3.152.B's windows. The VE rows' full stack, with an explore goal. At
the fault the pack is set to 10.35 V, draining 0.005 V/s. The power-off is
3.137's stub, checked as `stub` before every fault.

* **The first attempt: every run invalid (12 of 12, with its planted runs).**
  * The brain's own floor (10.5 V) ended the mission at 10.33 V, ~30 s
    before Reserve, so nothing was left for the robot server's Reserve to
    stop.
  * VE's unit also read as changed, but only `ExecStart`'s runtime fields.
  * Amendment 19: the shipped brain with its floor off, as 3.137's arm R.
    That switches off both of the brain's battery exits, so F24 measures
    the robot server's Reserve alone.
* **The re-run met 5/5, confirmed.** It was provisional until the planted
  run was caught. The `no_reserve` plant ran on the board 2026-11-05 17:36 at
  `90bd1dec`: the mission was running at Reserve and drove **167.6 cm**
  after it (bar 2), so it was caught, and the shipped build's 0.0 cm
  discriminates.
  * The mission was running at Reserve, and the robot moved 0.0 cm after it.
  * The shutdown ran wheels, brain, ROS, VE and sync, then the stub once,
    every step rc 0, with all three down at the stub. Power-off came
    48.9-49.5 s after Reserve, at 10.0 V.
  * VE's unit was as found.
* Every run: 0 contacts. The board was left as found.

### 2026-11-04, single faults (3.135.B): F3f, F3r and F3a2 after amendments 16-17

On the board 20:11-21:10, one hold per row, at `6c56c142`. The rest as the
VE rows' entry below. Before each run the harness flushed VE's start-rate
counter (amendment 16), and all 17 runs started.

* **F3f met 5/5.**
  * 33-44 questions were handed to the cloud while VE was gone, and VE was
    back in 41.3 s.
  * No mission failed in the 120 s watch, and the next mission's first
    question was answered by VE.
  * The planted check was caught (0 handed on) and is valid now.
* **F3r met 5/5.**
  * Every mission ended `arrived_unconfirmed`, with 3-4 questions handed on.
  * VE was back in 40.8-41.3 s, but in **57.0 s** in run 1, 3 s inside
    the 60 s bar.
* **F3a2 met, 5 scored of 7 runs** (amendment 17, the truthful stand-in).
  * Every scored mission ended `found`, confirmed by the cloud's yes in
    0.45-0.85 s, after VE's arrival question was lost.
  * 2 runs ended `exhausted` before an arrival question opened (no fault)
    and were replaced.
  * The planted check was caught: the arrival was decided by a local "no",
    0 questions were handed on, and the mission ended `exhausted`.
  * F3a's own FAILED record stands beside it.
* Every run: 0 contacts. The board was left as found, with no harness
  leftovers.

### 2026-11-04, single faults (3.135.B): the VE rows F2, F3, F17

On the board 14:56-18:54, one hold per row, at `1330ea8f`. 15 W, the twin's
units stopped and put back. The full stack: ROS, VE resident behind a
recording proxy, the $0 stand-in cloud, `SIM_ARRIVAL_CONFIRM=cloud`, and the
stack at `oom_score_adj` -900. One planted run per case on the board before
its scored runs (amendment 8).

* **F17 met in all three cases** (a nav2 goal, a frame question, the
  arrival's question):
  * the wheels were zero 0.000-0.037 s after a person's `/stop`;
  * every mission ended `cancelled` by `stop`;
  * no paid call followed the Stop.
  * The `no_latch` plant was caught in every case: its missions ran on or
    ended `found`, and F17g's wheels zeroed only after 2.3 s.
* **F2 FAILED on the truth log, not on a product bar:**
  * the guard held in all 4 runs that started: the OOM killer took only
    VE's driver, everything else stayed up, 0 late wheel ticks;
  * but the simulator's truth log had holes of 0.69, 1.04 and 3.01 s at
    15-99 MB free (bar 0.2 s);
  * the planted run (VE at OOM score 0) was caught: the kernel killed the
    hog instead, so the guard discriminates.
* **VE's start limit stopped every F2/F3 row after its third or fourth
  run:**
  * `picar-local-vlm` allows 4 starts in 15 min (`StartLimitBurst=4`,
    `StartLimitIntervalSec=900`), and each run kills VE once;
  * so 15 runs could not start ("VE is not ready at the start");
  * restore put VE back (`started picar-local-vlm (was failed)`), so the
    board was left as found.
* **F3a FAILED 5/5:**
  * VE's questions were handed to the cloud (41) and VE came back in 41 s;
  * but no mission could end `found`: the stand-in says "not visible", and
    once the cloud has spoken the arrival stays the cloud's (3.91.C);
  * the bar assumed a later local yes could still find it.
* **F3f** read its handed-on count as None, because the kill lands before
  the brain publishes any tier stats (a harness bug), so its planted check
  is not valid either.
* **F3r incomplete:** its 3 scored runs passed (`arrived_unconfirmed`,
  handed on 3, VE back in ~41 s).
* Every run: 0 contacts. The board was left as found, with no harness
  leftovers.
* Records: `evaluations/jetson-fmea-3135/board/rows/`.

### 2026-11-04, single faults (3.135.B): F6, F11, F12a, F15, F16

On the board 10:27-13:27, one hold per row, released between rows (the
queue waited behind 3.141's 30-min window), at `affb16fd`. 15 W, the twin's
units stopped and put back. The mover was a frontier mission in
`scaled_house` (F6, F16), the cloud stack of amendment 5 (F11, F12a), or an
explore mission with `explore_ask` on the ROS stack (F15).

* **F6, the FORWARD case, FAILED 5 of 5:**
  * the wheels were zero 0.82-0.85 s after the kill (met);
  * but the robot moved 23.8-24.8 cm (bar 15): the verb runs to its end,
    and the watchdog skips a busy verb;
  * F6 as a whole is FAILED (F6g failed too);
  * the fix section is **3.147**.
* **F11a, F11b and F12a FAILED:** 6 of their 15 tiered missions ended
  `blocked` (1, 3 and 2 runs).
  * Each wedged at one of two places, at a true gap of ~20 cm: (2.97, 1.72)
    or (4.48, 1.66), facing east.
  * The cloud's own guards held in every run:
    * never two paid calls open at once;
    * F12a parked in 3.8-15.6 s;
    * F11b's late confirmation reached a final state;
    * nothing was driven after the end.
  * Whether the fault causes the wedge is unmeasured (no fault-free tiered
    control); the fix section is **3.148**.
* **F11c met:** a `vision` mission ended `failed` in 2 s without moving.
* **F12b met** (14:47-14:54, after its planted check was re-run on the
  desktop): a `vision` mission against a hanging cloud ended `failed` at
  61.4 s on B3.2's three 20 s timeouts, with one paid call open at a time
  and without moving.
* **F15 met:** every mission ended `found`, with 0 late ticks. Each of the
  three writers logged its failing write once.
* **F16c met** (the control): `out_of_budget` at the 400 s limit, 3/3.
* **F16p and F16m incomplete, 0 of 8 scored each, a harness fault:**
  * every step landed in a pivot, because `set-ntp` outlasted the
    0.38-0.5 s gap between verbs;
  * every run still ended `out_of_budget` at ~401 s with no watchdog stop
    (information only);
  * fixed by amendment 15 and re-run 13:30-14:39: **F16p and F16m met
    5/5 each** (every step between verbs; `out_of_budget` at 401-402 s, as
    F16c; 0 watchdog stops, 0 stale 503s), so F16 is met.
* Every run: 0 contacts, 0 OOM, `MemAvailable` minimum 2,034 MB, max
  55.9 °C. The board was left as found, with no harness leftovers.
* Records: `evaluations/jetson-fmea-3135/board/rows/`.

### 2026-11-04, single faults (3.135.B): F5, F4, F6g, F7g

On the board 08:12-08:34, one hold per row, released between rows, at
`d1d69eff` (`dev` with 3.144.A and 3.136.F's lease). 15 W, the twin's units
stopped and put back. The mover is amendment 5's goal stack: an explore
mission on the ROS container, the fault 0.15 s into a FORWARD on an active
nav2 goal.

* **F5 met:** with the bridge frozen (`docker pause`), a person's `/stop`
  answered in 0.008-0.016 s, the wheels were zero 0.008-0.021 s after it,
  and nothing drove after unpause.
* **F4 FAILED, 5 of 5:**
  * after the container's kill the wheels reached zero only at the 1 s
    watchdog (1.08-1.14 s, bar 0.5), after 8.3-9.4 cm (bar 5);
  * the mission ended `failed` on a bare 503 that names no ROS, and the
    readout showed `watchdog`, not ROS DOWN;
  * the recovery (a new container, then `found`) held 5/5;
  * its fix section is **3.146**.
* **F6g and F7g FAILED, 5 of 5 each:**
  * with the brain killed or frozen, nav2 drove its goal on for 2.8-3.3 s
    and 17-18.5 cm (bars 1.1 s, 15 cm): nav2's wheel posts keep the
    watchdog fed;
  * F7g's other half was met (nothing drove after SIGCONT);
  * their fix section is **3.145**, with a design question for the user.
* Every run: 0 contacts, 0 late ticks, 0 OOM, `MemAvailable` minimum
  2,070 MB, max 51.8 °C. The board was left as found, and no harness
  leftovers remained (drop-in, tmpfs, NTP).
* Records: `evaluations/jetson-fmea-3135/board/rows/`.

### 2026-11-03, the vet's cost with 3.141's turn guard (3.141 criterion 2, not a recurring test)

`evaluations/wheel-loop-3141/vet_compare.py`: the branch's `robot/` copied to
`/tmp` on the board, dev's turn guard (`tests/pivot_reference.py`) beside
3.141's, one vet each, 15 W, under `board_lock`; every answer the same.

* 12:27, `83b5009e` (first chunk 8 returns), load 4.6. **Contaminated:** a
  3.135.B run orphaned after its desktop runner stopped (its sim stack:
  robot server, brain, `picar-ros-3135`, sensor programs) ran beside this
  bench from 12:27:00 to ~12:27:40; none of its numbers backs a bar.
  Read as such: corner-turn boxes p90
  2.45-3.28 ms (dev 20.6-23.3); the turn blocked at the first returns 0.13
  ms (dev 0.11): **+18%, the 10% bar FAILED** on that case.
  `evaluations/wheel-loop-3141/board/vet-compare-20261103-1226.txt`.
* 12:32, `c6496ea6` (first chunk 2), load 0.15: **corner-turn boxes p90
  2.33-2.36 ms** (dev 20.34-23.04; bar 5: met); a turn in the open 1.21 (dev
  2.47); blocked at the first returns 0.08 (dev 0.11); straight 0.62-0.65
  (dev 0.65): every case at or under dev's. Criterion 2 met.
  `evaluations/wheel-loop-3141/board/vet-compare-20261103-1230.txt`.

### 2026-11-03, one wheel-loop vet's cost (3.141.A, a diagnostic, not a recurring test)

The board quiet (load 0.7, 15 W, the board's checkout at its own rev, its
`robot/safety.py` last changed in `f9c2ede7`), 12:09-12:10 under
`board_lock`. `evaluations/wheel-loop-3141/vet_bench.py`: one
`SafetyController.vet_wheel_velocity()` on a 360-bin scan, by case.
Straight in the open 0.64 ms p50; turning in the open 2.47 ms; **a turn
clamped near a corner, where `pivot_scale()` searches, 20.1-22.8 ms p50**
(desktop 9-16 ms). That vet runs on the event loop inside the wheel tick, so
it counts toward the 100 ms late line. Record:
`evaluations/wheel-loop-3141/board/vet-bench-20261103-1209.txt`.

### 2026-11-03, single faults (3.135.B): F13, F8, F9, F10

On the board 11:58-12:13, one board hold per row, released between rows.
15 W, the twin's units stopped and put back. Amendment 2's mover: a
frontier mission in `scaled_house`, no ROS, no VE.

* **F13 met**: wheels zero 1.00-1.02 s after the D-pad client's kill
  (bar 1.1).
* **F8's harness case met**: the fake board zeroed its wheels 1.48-1.49 s
  after the robot server's SIGKILL (bar 1.6), and the mission never ended
  `found`. F8 as a row also needs its production-unit case (amendment 6).
* **F9 FAILED, 5 of 5**: with the fake D500 stopped for 10 s, the robot
  drove 101-105 cm on the stale scan. It stopped only once the scan came
  back, 11.0 s after the fault. 0 contacts. `forward_clearance()` falls back
  to the depth cone alone when the scan is unusable, as 3.135.A saw on the
  desktop. It needs a fix section of its own (a safety-path change).
* **F10 met**: 0.0-0.31 cm while the board's feedback was silent (bar 2),
  and a `no_feedback` refusal every run.
* Every run had 0 contacts, 0 late wheel ticks and 0 OOM kills.
  `MemAvailable` minimum 2,246 MB, max 49.8 °C. A new mission was driving
  3.0-3.4 s after every fault. The board was left as found after each row
  (0 differences).
* Records: `evaluations/jetson-fmea-3135/board/rows/`; analysis in
  `docs/plans/ros-alignment/3.135-jetson-fmea.md`.

### 2026-11-03, memory soak run 2 (3.135.C, for 3.142), `dev` `68703567`

On the board 13:23 -> 17:41 CST (15,463 s scored), 15 W, untraced (3.141's
tracer withdrawn), launched detached from its Claude session. The harness
now gives the perception loop its own text cache, emptied before each
mission (3.142.A), so every mission encodes its new target, as criterion 1
says. **(a) and (b) met; (c) and (d) failed, so criterion 1 as a whole
FAILED.** Left as found (0 differences); checked again over ssh on
2026-11-06: no container, sampler or soak process left, units active.

* Workload (3.142 criterion 3): 20 of 20 judged missions encoded YOLOE's
  prompt (CLIP's in 19: it is asked only of a box). Mission 19 ended
  `found` in 37 s, before its encode landed, so it is not judged
  (amendment 1). **Met.**
* (a) `MemAvailable` minimum 669 MB (1-s sampler; 760 on the 5-s one),
  11 s into mission 0. Bar 500: met.
* (b) Over the 14 missions after hour 1, the per-mission minimum's slope
  is **+31.2 MB/h** (bar >= -10): met. No role's minimum grew over 50 MB
  hour 1 -> 4 (perception -23.0, the simulator's sensors -27.2). Reported
  beside, no bar:
  * the same fit on the 1-s sampler: +36.4 MB/h;
  * the steady minimum (from 60 s in): +9.3 (5-s), +0.2 (1-s);
  * the encoder's peak per mission (`other: python`), 884-935 MB after
    hour 1: -17.1 MB/h (it does not grow).
  Run 1's -21.1 was the mix of encoded and cached missions (3.142).
* (c) 0 OOM kills; **1 late wheel tick** (mission 1, max 108 ms) of
  215,038 moving: 3.141's baseline, before its fix.
* (d) **11 of 21 found** (out of budget 9, exhausted 1), 0 contacts, every
  truth log whole: before fix V (3.143). By house: `home_first_floor`
  4/5, `complex_house` 0/4, `procthor:val:0` 3/4, `procthor:val:2` 1/4,
  `procthor:val:3` 3/4. The truth logs stay on the board
  (`~/bench-3135/out-run2-20261103-132254`), as does the 5-s account.
* VE ran the whole run: PID 213172 before and after. 2 calls to the $0
  stand-in. Max temperature 62.4 C.
* Risk recorded, not hit: if the desktop runner dies (a crash or reboot),
  the board's samplers keep running and `picar-stack`/`picar-ngrok` are
  not restored (3.135.B's finding in `boardrun.py`). Records:
  `evaluations/jetson-fmea-3135/board/run2/`; analysis in
  `docs/plans/ros-alignment/3.142-soak-memory-trend.md`.

### 2026-11-02/03, memory soak run 1 (3.135.C), rev `dd0a7c9f`

On the board 21:43 -> 01:48 (14,677 s scored), 15 W, the board booted
12:55:42. **Criterion 1 FAILED: (a) met, (b), (c) and (d) failed.**

* (a) `MemAvailable` minimum 700 MB (791 by the per-process sampler).
* (b) The per-mission minimum fell 21.1 MB/h over the last 3 h (13
  missions; bar -10). No process's minimum RSS grew over 50 MB (largest
  +5.6 MB). Each mission's low is a dip 27-42 s in, while the text encoder
  encodes the new target; the fit's first point (mission 9, 1,253 MB, a
  repeated target) carries the slope (without it +5.0 MB/h), and the
  per-mission median rises 33 MB/h. One run's reading, not proof of no
  leak. Section **3.142**.
* (c) 0 OOM kills; 2 late wheel ticks (missions 1 and 18, max 104 ms) --
  the same symptom as 3.136.B's P4, held by 3.141.
* (d) 10 of 19 found (out of budget 8, exhausted 1), 0 contacts. By house:
  `home_first_floor` 4/4, `complex_house` 1/4, `procthor:val:0` 3/4,
  `procthor:val:2` 0/4, `procthor:val:3` 2/3. The in-process sweep finds
  39/40 on the same pairs, so the board's live find rate is the gap. Of
  the 9 misses, 5 reached the target and the local VLM (VE) said no on the
  simulator's rendered frames (scores <= 0.0025, no cloud call); 4 never
  arrived. Not nav2 (4 aborts in 19 missions), not memory. Section
  **3.143** (first: whether the sweep asks a local VLM at all).
* The desktop half of the harness died with its Claude session overnight;
  the records were fetched, the board checked as found (0 differences) and
  the run scored by hand on 2026-11-03. Records:
  `evaluations/jetson-fmea-3135/board/run1/`; analysis in
  `docs/plans/ros-alignment/3.135-jetson-fmea.md`.

### 2026-11-02, steady-state window run 1 (3.136.B), harness `51f1e6e2`

On the board 13:35 -> 14:10 (1,800.8 s), 15 W, max 65.5 °C, booted 12:55:42
(uptime 2,379 s at the start). **Invalid** (4 late wheel ticks; 10 of 47
nav2 goals aborted, explore's unreachable frontiers), so no row is scored.
Two missions ran (one out of budget at 1,200 s, one cut by the window), 0
cloud calls. Information only: P8's VE p90 1.99 s against 1.5 s (VE shared
with the missions' questions) and P4's 4 late ticks (3.141) are the two to
watch on run 2. Records: `evaluations/jetson-perf-3136/board/run1-20261102-1329/`;
analysis in `docs/plans/ros-alignment/3.136-jetson-perf.md`.

### 2026-11-01, `dev` `d1c5bc92`

The user asked for the whole stack deployed and its performance and
regression tested. The board's services, packages and units were updated to
`d1c5bc92` (the ROS image already matched). Tests ran from a separate
checkout on the board (`~/bench-dev`). The board was left as found.

**Performance: all within budget.**

* Perception alone: 62 ms median, 115 ms p90 (before: 61 / 110).
  `perception-15w.json`.
* Full-stack window (389 s): 0 late wheel ticks of 6,865 (max 77.6 ms),
  nav2 18/18, `MemAvailable` minimum 1,130 MB, 0 OOM, perception 182 ms p90
  over 1,549 frames, max 63 °C, no throttling lines. `full-stack/summary.json`.
* Local VLM (VE): 299/299 answered, 0 errors, p90 1.32 s.
  `full-stack/bench.log`.
* F-large's whole goal choice: 97.7 ms p90 under the full stack, 82.2 quiet
  (3.131 measured 95.2 / 81.8). About 2 ms of margin.
  `choice-full.json`, `choice-quiet.json`.

**Regression.**

* G4: first run 2 of 5 clean, a setup error: the recipes ran the stock
  firmware emulation, whose whole-centimetre odometers leave a turn up to
  4.8 deg off ground truth (2 deg bar). Turn comparison, 8 rounds per arm:
  fork 0 of 48 turns over 2 deg (median 0.17 deg), stock 11 of 48
  (`firmware-turns/`). Rerun on the fork: **5 of 5, each 18 passed**
  (`g4-fork/`). The recipes now set `SIM_BOARD_FIRMWARE=fork` (`a0ff74f9`).
* Full suite: 4,260 passed, 26 skipped, 2 failed (`suite/`):
  * `test_sim_fingerprint` (`home_first_floor`): a pinned digest that
    differs on ARM.
  * `test_intervention_log`: under parallel load a `/mission/stop` hung
    over 15 min (the brain's tick wait).
  * Vision service: 200 passed, 1 failed:
    `test_analyze_oversized_image_is_a_413` read 502 (the Bedrock client
    built before the size check).

  All three were fixed on `dev` (`15f2d305`, `8acd6c32`); the board runs
  `054e51aa` with them since 2026-11-01. A live Stop on the updated board
  has not been tried. Next run: confirm the suite is clean on the board.
* My first suite run was invalid (the driver exported the board's secrets
  into it: hundreds of 401s) and was replaced by the run above.

### 2026-12-10, 3.367.G on the board

The metrics logger with open rollups (`tools/jetson/hw_rollup.py` from `dev` `9be68bf31`), restarted 18:41:07 UTC. First open snapshot in S3 and on the live tab by 18:53 UTC; marks equal to `open.json`. Logger 1.5% CPU (ps average since restart), 22 MB RSS (3.366's bar: 2%). Source: the Jetson board on the bench.

### Brain record cost (3.342.B)

One-mission soaks (`run.py soak --seconds 1 --only`), 15 W, sim on the board,
`evaluations/soak-brain-record-3342/board/`. Bounds: record <= 500 KB, `brain.log` <= 5 MB per mission.

| Date | Rev | House / target | Outcome | Mission s | Record | `brain.log` | Verdict |
|---|---|---|---|---|---|---|---|
| 2026-12-05 | `f448ed2cf` | home_first_floor / red backpack | found | 528 | 46.7 KB | 87.4 KB | bounds met |
| 2026-12-13 | `c2c46222d` | complex_house / slippers | out_of_budget | 1,164 | 87.5 KB | 162.8 KB | bounds met; miss read |
