# 3.385.F: the evidence for the verdict (JetPack 7.2.1 on the Jetson)

Written December 20, 2026, for the user's verdict, due 2027-01-15. It states what was measured and holds no recommendation. Every number is from the Jetson Orin Nano Super on my bench at 15 W unless it says otherwise. Sources: `docs/plans/ros-alignment/3.385-jetpack-72.md` (the plan) and `evaluations/jetpack-385/`.

## The criteria (the plan's "Criteria"; any miss and 6.2.1 stays)

| # | Criterion | Result | Where |
|---|---|---|---|
| 1 | G1, live chain 20/20 | MET on Humble (20/20, 33 passed) and on Jazzy (20/20, 33 passed, 0 late of 14,679) | E second series; G board stage |
| 2 | G2, ground-truth sweeps | MET on both; Jazzy: 5,760 runs, closest 19.7 cm, 0 contacts | E; G board stage |
| 3 | G3, ROS dies, the mission fails, a person drives | MET twice on both; mission `failed` at 2.085 and 2.258 s (Humble), 2.193 and 1.587 s (Jazzy), bar 3.0 s | E third series; G board stage |
| 4 | G4, 5 runs of 18, fork firmware | MET on both (Jazzy 5/5, 0 late of 26,880) | E; G board stage |
| 5 | R5 3 laps; R6 6/6 twice on `scaled_house` | MET on both | E; G board stage |
| 6 | Perception p90 within 10% of 109.9 ms | MET: 100.9 ms against 120.9 | 3.385.C |
| 7 | Headroom, 0 late ticks | MET on both, VLM off: 0 late; MemAvailable low 4,328 MB (Humble), 4,300 MB (Jazzy) | E third series; G board stage |
| 8 | The local VLM (VE) on Edge-LLM | FAILED: memory drop 3,354 MB against at most 3,000 MB, after the one retry; decision p90 844 ms, met; the harness (D1) not run | 3.385.D retry |
| 9 | The suite on the board | MET on the Jazzy image at `b673f8f52`: 10,662 passed, 0 failed, 0 errors, 189 skipped, every skip named, 5 h 49 min | `EG/suite2/` |

Criterion 9 failed three times before it was met: the third series (14 UI tests, fixed in 3.385.H), the fourth (11 others, fixed in fix11), and the first joint run at `c0128cea1` (13 failed, fixed by four test fixes). None of the 13 traced to JetPack 7.2.1 or Jazzy (`EG/diagnosis/`). By the user's amendment, criterion 9 was judged once, on the Jazzy image. The Humble image has no board suite of its own since the fixes.

## Criterion 8 in detail

* The bench: D's 299 frames, desktop off. Memory fell from 5,780 MB to 2,426 MB (a drop of 3,354 MB), flat within about 25 MB to the end. The visual engine is 1.35 GB at a 391-token or a 512-token image limit.
* VE leaves about 450 MB less free memory than on 6.2.1 (about 2,430 MB at its lowest, against about 2,870 MB). About 80 MB of that is the new firmware (7,925 MB of RAM against 8,005 MB).
* From the bench, not judged: the same yes or no as 6.2.1's harness record on 286 of 299 (D1's bar is 285). Precision 84.0% at gate 0.5 (D1a's bar is 95%; 6.2.1 had 97.2%).
* The user's conditional pass (December 19) needed one headroom run with the VLM on under full load. MemAvailable bottomed at 119 MB against a 1 GB bar, median 163 MB. 0 late ticks of 10,880, 0 OOM kills, 0 VLM failures of 565. The condition was NOT MET and D is FAILED.
* Today `picar-local-vlm` is disabled on the board. The engines are kept under `~/bench-385D2`.

## Jazzy beside Humble on the same board

* tf2 0.36.23 and `slam_toolbox` 2.8.5 come from Jazzy's apt. Both carry the fixes Humble needed source builds for. Cyclone DDS is kept. The image is 3.98 GB; Humble's is 4.01 GB.
* The collision monitor did not slow the robot in any R6 run, on either distro: its own log has no slowdown line in them. The 8 counts a run on Jazzy against 4 on Humble are the bridge's tally, which compares two topics that arrive separately. Why the tally differs is inferred, not measured (the plan's "R6's slow count"). Where the monitor did act, G1 logged 2 slowdowns in every run on both distros, and R5 4 or 5.
* R6's unreachable goal: Jazzy's nav2 rejects it at once ("outside bounds"), aborted at 0.6 s with the wheels stopped. Humble went through about 18 s of recovery first. Both are within the 60 s bar.
* A saved map reloaded on Jazzy: `matched` at 1.0 s, and `slam_toolbox` active in 0.104 s. The map came from one 45 s mission in the simulated house. Bring-up on a full-size real-house graph is unmeasured.

## What each verdict would take

Update, December 21, 2026: the user chose 7.2.1 with Jazzy, and the board's `:latest` is now the Jazzy image `730911faec06` (all bars met, `board/run1/`). Humble stays on the board as `:humble-3.385`. The rest of this section is as it was before the verdict.

The board today runs JetPack 7.2.1, the brain at `5dc263141` (its checkout moved to `e07ab2151` at 15:05 on December 20, by 3.387.D's logger install, and loads at the next restart), and the Humble image as `:latest` (`1b6eefda80e3`). The Jazzy image `plan-3.385-jazzy` (`1a8fd4c62c9f`) is on the board, unused by the service.

* Keep 7.2.1 on Humble: the board as it is now. The VLM stays off unless its memory is solved.
* Keep 7.2.1 and switch to Jazzy:
  * In the repo: `Dockerfile.jazzy` becomes the default build, and `service/slam/README.md` and the specs that name Humble change.
  * On the board: retag `:latest` to a Jazzy build of the merged commit, then restart the stack.
  * The way back to Humble is one tag, while the Humble image stays on the board.
* Roll back to 6.2.1: the QSPI boot firmware first, then the NVMe image.
  * 6.2.1 does not boot under the new firmware. We saw it during the flash: once the firmware read 39.2.1, the 6.2.1 kernel 5.15.148-tegra panicked about 7.6 s into boot, with a NULL pointer dereference in `camrtc_hsp_get_fw_hash` (the plan's 3.385.C record, "Results").
  * So the firmware goes back to 36.4.4 first, with the recovery kit and the steps in `tools/jetson/JETPACK-7-FLASH.md` section 4 (from `5deedc4b1`). Writing that firmware needs the user's yes and the user's hands: a jumper wire, the USB cable and power. The kit built and signed the 36.4.4 firmware on December 17 but has never flashed a board.
  * Then the NVMe image kept on the desktop goes back. It is checked by sha256. A boot of it has not been proven: the boot test waits on a disk of 500 GB or more, which would be a purchase. The microSD's 6.2.1 system booted under 36.4.4 on December 16.

The cutoff is 2027-01-15, and the replacement Rover is due late January 2027.

## Open beside the verdict (follow-ups, not criteria)

* The push gate's two gaps: no UI tests, and nothing run serially or on the board.
* Pinning Playwright.
* The bridge's `monitor_slows` tally: count the monitor's own state.
* `slam_toolbox` bring-up on a large map. (Measured after the verdict, on
  December 20: met, 5 of 5 reloads of a 103.6 MB map, about 2 s each.)
* `test_covered_floor`'s 1 ms bar for 3.248.
* The tests that leak state.
* Board cleanup after F (`~/bench-385*`, the D engines, the Jazzy image), asked first.

## The services installer and the local VLM

Until December 20, 2026, a plain re-run of `tools/jetson/install_services.sh`
turned `picar-local-vlm` back on, because its env file is still on the board.
Fixed the same day: the installer leaves the unit as found, and only
`PICAR_LOCAL_VLM=1` enables and starts it.
