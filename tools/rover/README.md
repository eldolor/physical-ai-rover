# tools/rover: bring-up tools for the Rover (3.168)

For 3.140.B (L0). Run from the repository root on the Jetson with its
`.venv`, under `tools/jetson/board_lock.py`. Stop `picar-stack` first for the
serial tools (they refuse a held port); run them under `sudo` so a holder
cannot hide. **Each serial tool opens its port read-only:
none can send the board a wheel or servo command.** Flashing is not here.
The day's order and the checks around these tools: `docs/hardware/ROVER-ARRIVAL-RUNBOOK.md`.

| Row | Tool | What it needs from the day |
|---|---|---|
| L0.3 | `python -m tools.rover.serial_route --out r.json --rules-out 99-picar-rover.rules`, then `bash tools/rover/install_udev.sh 99-picar-rover.rules [--yes]` | Which port is which, and whether the D500 shows up as its own USB serial device behind the driver board. Without `--yes` the script changes nothing |
| L0.5 | `python -m tools.rover.board_compare --port /dev/ttyTHS1 --seconds 60 --out c.json` | Press reset during the capture for the boot text and the silence, and turn a wheel by hand (the row is not met while speeds and odometers stay at zero). Every difference goes into `sim/fake_esp32.py` |
| L0.6 | `python -m tools.rover.lidar_check capture --port /dev/picar-lidar --out cap.bin`, then `score cap.bin --wall-bearing B --wall-m M --box-m M` | A taped wall and a narrow box (15 cm or less, face square to the lidar) dead ahead, nothing nearer within 30 degrees of it; distances from the lidar's centre |
| L0.4 | `python -m tools.rover.dump_firmware --check`, then `--port /dev/ttyTHS1 [--before no_reset]` | esptool on the board. On the 40-pin UART: hold BOOT, tap EN. Reads only; check `esptool --help` still takes `read_flash`, `--before no_reset` (not tried against a real esptool). The image stays in `~/rover-firmware/` |
| L0.8 | `python -m tools.rover.camera_check --device /dev/videoN --seconds 620` | Each camera in turn, 10 minutes, beside the running stack with the stack's own camera unset (this tool opens the device itself) |

## Stairs frames (3.244): `stairs_capture.py`

`python -m tools.rover.stairs_capture station|approach|drive|pin --out ~/stairs-frames ...` reads the
robot server's `/frame` only (it never moves the Rover) and writes JPEGs, `captures.jsonl` and, on
`pin`, the frozen `manifest.json` that `python -m control.perception_eval stairs` scores. The day's
checklist: `tools/rover/stairs_capture.md`. The frames are a home's inside: never committed or
uploaded unasked. Tests: `tests/test_stairs_eval.py`.

## Test day (3.240): `test_day.py`, from the DESKTOP, not the Jetson

`python -m tools.rover.test_day board --check [--with-kit]`, then `board [--with-kit]`, and
`putback` at the end; `rehearse [--with-kit] [--ros IMAGE]` runs the same keys here on the fakes
first. The user's checklist: `docs/plans/ros-alignment/3.240-rover-test-day.md`.

It is the hand routine of 3.218.B, 3.229.B and 3.228.C as one command. `board` takes the board
lock (`tools/jetson/board_lock.py`) for the day (`hold --max` 8 h), writes what it found to
`~/.picar-testday.json` on the board before its first change, fetches the revision into
`~/vision-picar` from a git bundle (skipped when the board has it; incremental only from an
ancestor) under `refs/picar/testday`, never the board's `dev`, checks the service worktree out
detached, and puts the hardware keys in a `/run` drop-in on `picar-stack` (a reboot drops it, so a
reboot alone returns sim mode). It starts the ROS container with no restart policy, then requires
both servers' `/health` at the bundled revision and the robot in the asked mode. Any failure after
the first change, a Ctrl-C included, runs `putback`, which restores the state file's revision
(unless `--keep-code`) and units, removes the drop-in and container, and releases the lock, even
when the put-back itself fails. `putback` run alone takes the lock first. A running ROS container
other than its own is refused: on host networking it holds :8090. `--check` only reads. A
`--with-kit` key is sent only when the code that reads it is in that revision (`git grep -w`),
since a key nothing reads would be ignored without a word. `rehearse` runs under the desktop lock
(shared), drops the device keys, and has no ROS unless `--ros IMAGE`.

Tests: `tests/test_rover_test_day.py` (24, a fake board and a scratch repository for the bundle:
the order, the put-back on failure, the refusals, the kit's probe) and
`tests/test_rover_rehearsal_live.py` (the rehearsal for real, ~30 s, on `SLOW_FILES`).

Dry-run on the fakes by `tests/test_rover_tools.py`. `board_compare` reads
the fake's real output as its reference, so the two cannot drift apart.
What it cannot see read-only: whether the board's INPUT is deaf after a reset
for longer than its output is silent.

## The contact session's driver (3.331.C): `contact_runs.py`, ON THE JETSON

The scripted driver for the attended contact session (3.329.D); its specification is
`evaluations/mujoco-3329/rover/RUNBOOK.md` section 5, its conditions
`evaluations/mujoco-3329/rover/conditions.yaml` (section 7's tables, a list-valued key a grid).
Run on the Jetson in tmux (one clock with the robot server and the frame log), with the
stack up as the run-book's section 4.1 says (`ROBOT_DRIVE=direct`, `ROBOT_FRAME_LOG` set):

    python -m tools.rover.contact_runs --list [--heldout S] [--verbose]
    python -m tools.rover.contact_runs --block B1 --out ~/runs-3331/<YYYYMMDD>/
    python -m tools.rover.contact_runs --block B6 --heldout S --out ...   # B6, B7, B8-B9 need it

Per run: the name and where to put the Rover; **Enter** drives (`s` skips, `c` skips the rest of
the condition, `n` notes, `q` ends the block); the gate (no person's stop latched, the tilt guard
clear, the battery at or above 11.2 V `[PLACEHOLDER]`, `/wheels` and `/scan` usable, the frame
log growing); a 3 s countdown; the run; its wheel numbers. A person's STOP ends the run and the
driver waits until the user types `yes` (`POST /autonomy/resume`); a tilt trip waits for the
twin's Clear (the driver never clears it). Ctrl-C sends `/stop` and exits. The run log is
`<out>/<block>.jsonl`, every row flushed as written: `session`, then per run `post` (every
`/wheels` answer), `poll` (20 Hz), `health` (2 Hz), `scan` (whole scans on the board's runs), and
the `run` row (monotonic `t_start`, `t_onset`, `t_stop_sent`, `t_rest`; outcome `done`, `held`,
`tripped`, `stopped_short`, `person_stop`, `would_trip_abort`, `cap`, `refused:<reason>`,
`interrupted`).

It posts only `/wheels`, `/action`, `/stop` and `/autonomy/resume`, as driver `brain` (rule 4:
`robot/safety.py` vets every move). Rehearsal flags (`--auto`, `--return`, `--once`,
`--first-run`) are refused unless `/health` names a simulator house. On the fakes:
`python tests/manual_contact_runs_3331.py all|first|press`; tests:
`tests/test_contact_runs_3331.py`.

## Mission records off the board (3.373.C): `mission_collect.py`, from the DESKTOP

    python -m tools.rover.mission_collect list
    python -m tools.rover.mission_collect collect --id <id> --priority normal --profile <aws profile>
    python -m tools.rover.mission_collect collect --all --priority normal --profile <aws profile>
    python -m tools.rover.mission_collect prune --priority normal --profile <aws profile>

`list` shows each record on the board and its state. `collect` pulls a finished record over ssh,
adds `logs/process.log`, `logs/motor.jsonl` (Rover only) and `what-i-saw/`, puts it in the private
walks bucket under `missions/<id>/`, and checks files and bytes against the bucket. A record cut by a
restart goes up marked `unfinished`. A running mission is left alone. Run it again after any
failure: it sends only what is missing. The board needs no cloud credentials and no new build.

`collect` and `prune` take the board lock (`--wait S` waits for it). `prune` lists the records whose
bucket copy was verified 7 days ago or more; `prune --delete` deletes them from the board, for good.
An unfinished record is never deleted.

The simulator's records on the desktop: `--source recordings/missions --log <the servers' log>`.
`--to DIR` files into a directory instead of the bucket. The frames show the house: never commit them.

Tests: `tests/test_mission_collect_3373.py`. How it works: `docs/engineering/recordings/ENGINEERING.md`.
