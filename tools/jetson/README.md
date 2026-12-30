# Bringing up the Jetson

`PLAN-ros-alignment.md` 3.33 is the plan and its criteria; this is the
procedure for JetPack 6. The move to JetPack 7.2.1 is
[JETPACK-7-FLASH.md](JETPACK-7-FLASH.md) (3.385.C). Every step is a stop point: a failure is recorded and decided
on, not worked around.

## 0. Before the first boot (on the Mac)

* **The image:** `jetson-orin-nano-devkit-super-SD-image_JP6.2.1.zip`
  (11,725,610,175 bytes, from NVIDIA's JetPack 6.2.1 page). Write it with
  **balenaEtcher** (Flash from file -> the zip, unzipped not needed) to a
  128 GB A2 microSD, and let Etcher's verify finish -- NVIDIA publishes no
  checksum, so the verify is the check.
* **SSH key:** `~/.ssh/id_ed25519_jetson`, and `~/.ssh/config` already has
  `Host picar-jetson` -> `picar@picar-jetson.local`.

## 1. First boot (screen, keyboard, mouse, Ethernet, stock 19 V adapter)

1. **Firmware:** press Esc repeatedly at the NVIDIA logo and read the UEFI
   version. **36.0 or newer:** go on. **Older:** stop -- NVIDIA's JetPack 6
   update path first, on the stock adapter (`HARDWARE-BOM.md` 5.1).
2. Ubuntu's first-boot setup: user **`picar`**, hostname **`picar-jetson`**
   (the Mac's SSH config expects both).
3. From the Mac: `ssh-copy-id -i ~/.ssh/id_ed25519_jetson.pub picar-jetson`,
   then `ssh picar-jetson` must log in without a password.
4. Optional, after everything below works: `sudo apt update && sudo apt
   upgrade` takes it to JetPack 6.2.2 (Jetson Linux 36.5, still Ubuntu
   22.04 -- a maintenance release).

## 2. The code (no GitHub credentials on the robot)

The repo is private, so the Jetson does not clone from GitHub. The Mac
pushes to it over SSH:

```bash
# on the Jetson, once
git init vision-picar && cd vision-picar && git config receive.denyCurrentBranch updateInstead
# on the Mac, once
git remote add jetson picar-jetson:vision-picar
# every time
git push jetson dev && ssh picar-jetson 'cd vision-picar && git checkout -f dev'
```

The recorded walks are not in git: `rsync -a recordings/ picar-jetson:vision-picar/recordings/`
(~450 MB).

## 3. Set up, and the two risks

```bash
ssh picar-jetson
cd vision-picar && bash tools/jetson/setup.sh     # torch on cuda -- risk 1
python -m tools.jetson.bench_perception --recordings recordings --out bench-15w.json   # risk 2
```

`bench_trt.py` is 3.41 Part A: the same frames on TensorRT engines (arms
B1, B2) against torch (arm A). Run `build` first. Engines live in
`~/.cache/vision-picar/trt`, and a warm timing cache makes a new target
about 33 s. The venv needs the system TensorRT bindings linked in, plus
`onnx`/`onnxslim` (the paths below are JetPack 6's; on JetPack 7.2.1 they
are worked out in 3.385.D):

```bash
SP=.venv/lib/python3.10/site-packages
for d in tensorrt tensorrt-10.3.0.dist-info tensorrt_lean tensorrt_dispatch; do
  ln -s /usr/lib/python3.10/dist-packages/$d $SP/$d; done
# /tmp/jetson-constraints.txt is written by setup.sh and gone after a reboot: re-run setup.sh first
.venv/bin/pip install "onnx>=1.12,<1.18" "onnxslim>=0.1.71" -c /tmp/jetson-constraints.txt
python -m tools.jetson.bench_trt build --recordings recordings --out build.json
python -m tools.jetson.bench_trt run B1 --recordings recordings --out b1.json
```

Results: `evaluations/trt-341/`.

`setup.sh` runs the pipeline once on a blank frame and asserts that BOTH
networks ran on `cuda`. It should end with
`detector crops:yoloe-11s-seg.pt on cuda | CLIP on cuda`. The detector picks
its device on its first run, which is why the script runs it.

`bench_frames.json` pins the 60 (+3 warm-up) frames, so the laptop and the
board time the same frames. The budget is **250 ms a frame at 15 W**. The
laptop's numbers to compare against (M1 MacBook Air, 7-core GPU,
2026-10-02):

| devices | total (median / p90) | detector inference | handling | CLIP a crop |
|---|---|---|---|---|
| detector CPU, CLIP MPS (the defaults) | 119 / 156 ms | 108 ms | 6 ms | 31 ms |
| both on MPS (`--device mps`) | **36 / 66 ms** | **22 ms** | 14 ms | 26 ms |

Ultralytics does not choose the Mac's GPU by itself; `brain/perceive.py`'s
CLIP does.

**The first run downloads ~600 MB of weights** into the directory it runs
from: `yoloe-11s-seg.pt` (28 MB) and YOLOE's text encoder
`mobileclip_blt.ts` (572 MB), plus CLIP's from Hugging Face. Both files are
gitignored.

The suite: `pytest tests/ -q`. Its browser tests need
`python -m playwright install chromium` first -- installed without the
browser, they ERROR rather than skip (seen in the Python 3.10 run).

## 4. G4 and headroom

**Log every whole-stack run** in `docs/evaluations/BOARD-BENCH.md` (a
row in its trend table, records in `docs/evaluations/board-bench/<date>/`).

**Take the board lock first** (3.93): sessions share this board.
`python tools/jetson/board_lock.py status` says who holds it.
`board_lock.py hold --why "<what>"` (or `run -- <command>`) takes it. The
benches here refuse to run under another session's hold
(`board_lock_check.sh`); pass your `PICAR_BOARD_TOKEN` to them
(`docs/guides/PARALLEL-SESSIONS.md` rule 7).

**Stop the services first** (section 5): `picar-stack` holds :8000, :8001
and :8080 from boot and restarts itself when killed, so it would race the
bench's own stack for the ports.

```bash
sudo systemctl stop picar-stack picar-ngrok picar-local-vlm   # before the bench
sudo systemctl start picar-stack picar-ngrok                  # after (the VLM only if it was running)
```

**G4 is 5 consecutive runs of the live chain and nav suites against the
fake motor board, and a skip is not a pass.** A run counts only if pytest's
summary reads `18 passed` (13 chain, 5 nav) with 0 skipped and 0 failed. Any
skip or failure: find why, and start the count again.

Each requirement below is there because leaving it out forces a skip or a
failure:

| Requirement | Without it |
|---|---|
| A brain on :8001 under `ROUTE_PREFIX=/brain` (`run.sh` starts one) | the D-pad preemption test skips "no brain server" |
| `SIM_BOARD_FIRMWARE=fork` for the robot server | The fake board speaks the stock firmware, whose odometers are whole centimetres: a ROS turn closes on encoders up to ~4-6 deg from the truth and `test_a_verb_through_ros_means_what_it_meant` fails about one run in three (3.33; re-measured 2026-11-01: 11 of 48 turns off by more than 2 deg on stock, 0 of 48 on the fork, max 0.55 deg). G4 is judged on the fork, the firmware the Rover will be flashed with |
| `SIM_MAP=scaled_house` for the robot server **and** in pytest's own environment | the suites gate on `/health`'s `sim_map`; the nav suite also reads pytest's `SIM_MAP` |
| The container started only after `GET /wheels` reports `usable: true` | the fake board answers `usable: false` until its first frame, and a container that activates then loses its wheel plugin for good (`service/slam/README.md` section 3) |
| The container named `picar-ros`, and `docker` usable without sudo | the kill test runs `docker kill picar-ros` and FAILS (`PICAR_ROS_CONTAINER` overrides the name) |
| The secret in pytest's environment | the chain suite skips "the robot server wants a secret" |
| A fresh server and container for every run | the nav suite's mapping lap starts from the house's start pose, and SLAM keeps its map for the container's lifetime |

```bash
cd ~/vision-picar
export IMAGE=vision-picar-ros:jazzy                            # a tag of its own, never the desktop's shared :latest
docker build -t "$IMAGE" service/slam                          # once; Jazzy (-f service/slam/Dockerfile.humble is Humble)
chmod 600 ~/.vision-picar-local-secrets                        # run.sh and the install scripts refuse any wider mode (Y19)
set -a; source ~/.vision-picar-local-secrets; set +a           # LOCAL_SECRET (16+ characters, run.sh refuses less); VISION_SECRET optional
export APP_SHARED_SECRET="$LOCAL_SECRET"

# one run -- repeat this block five times
docker rm -f picar-ros 2>/dev/null
SIM_BOARD_FIRMWARE=fork SIM_MAP=scaled_house ROBOT_DRIVE=ros WORLD_MODE=ros ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake \
  bash service/tunnel/restart.sh                               # sim body :8002, sensors :8003/:8004, robot :8000, brain :8001/brain, all on 127.0.0.1
curl -s localhost:8000/health | grep -o '"sim_map": *"[a-z_]*"'   # expect "sim_map": "scaled_house"
until curl -s -H "x-app-secret: $LOCAL_SECRET" localhost:8000/wheels | grep -q '"usable": *true'; do sleep 0.5; done
docker run -d --name picar-ros --restart unless-stopped --network host \
  -e APP_SHARED_SECRET -e ROBOT_URL=http://127.0.0.1:8000 -e BRAIN_URL=http://127.0.0.1:8001/brain \
  "$IMAGE" ros2 launch picar_bringup picar.launch.py
until curl -s localhost:8090/health >/dev/null; do sleep 1; done
SIM_MAP=scaled_house .venv/bin/python -m pytest tests/test_ros_chain_live.py tests/test_nav_live.py -rs

# after the fifth run: `--restart unless-stopped` would bring it back at every
# boot, beside picar-stack, holding :8090 (3.76 P1)
docker rm -f picar-ros
```

`restart.sh` prints `OK: robot and brain both running <rev>` only once both
answer with the checkout's revision. The container line is
`service/slam/README.md`'s Linux form: host networking, because `run.sh`
binds the servers to 127.0.0.1. It ran on the board for G4: met
2026-10-05 on the fork firmware, 5 consecutive runs of 18 passed
(`PLAN-ros-alignment.md` 3.33). The authority for this list is
`docs/engineering/platform/ENGINEERING.md`; if the two disagree, fix both.

With `SIM_MOTOR_BOARD=fake`, `run.sh` starts the simulated body as its own
programs before the robot server (`PLAN-ros-alignment.md` 3.36):
`sim/body_server.py` (physics and the fake board) on :8002 and two
`sim/sensor_server.py` programs on :8003 and :8004. `restart.sh` frees
those ports too and waits for the body program to report the checkout's
revision as well, so the block above needs nothing extra. The robot server
started by hand without `SIM_BODY_URL` / `SIM_SENSORS_URL` refuses to
start. Both live suites wait up to 35 s for the bridge's `start_truth`
before moving the robot.

**Headroom** (3.33 step 7): a 10-minute nav2 run with the perception tier
processing frames. It passes when all three hold:

* 0 late ticks on the wheel loop (`/health`'s `wheel_loop`);
* at least 0.5 GB of memory free (`MemAvailable`), with the local VLM the
  first process killed -- the user's floor of 2026-10-14 (CLAUDE.md 3b; 3.33
  ran against 1 GB);
* no thermal throttling in `tegrastats`.

**A bench checkout needs the pinned walks** (3.373.K). The perception loop in
`headroom_mission.sh` reads its frames from `recordings/` in its own checkout,
and a fresh checkout has none. Make `recordings/` a real directory that links
only the walks `bench_frames.json` names. A link for `recordings` itself would
put the bench's records among the board's own.

```bash
# on the board, in the bench checkout
mkdir recordings && python3 -c "import json; print(*sorted({f['walk'] for f in json.load(open('tools/jetson/bench_frames.json'))}), sep='\n')" \
  | while read -r w; do
      [ -d ~/vision-picar/recordings/"$w" ] && ln -sT ~/vision-picar/recordings/"$w" recordings/"$w" || echo "MISSING $w"; done
# before deleting the checkout: the links first, never what they point at
find recordings -maxdepth 1 -type l -delete
```

## 5. The robot server, brain and tunnel as services (3.71)

Since 2026-10-11 the Jetson, not the laptop, serves the deployed twin: systemd
units start the stack at boot and restart it when it stops.

| Unit | Runs | Log |
|---|---|---|
| `picar-stack` | `service/tunnel/run.sh` (robot :8000, brain :8001, proxy :8080), sim mode | `~/.vision-picar-tunnel.log` |
| `picar-ngrok` | `ngrok start picar` -> the public URL | `~/.vision-picar-ngrok.log` |
| `picar-local-vlm` | `service/local_vlm` (3.80.B): Qwen2.5-VL-3B (3.78's VE) under TensorRT Edge-LLM on 127.0.0.1:8005; **off on JetPack 7.2.1** (3.385's criterion 8; the user, 2026-12-20); `picar-stack` sets `LOCAL_VLM_URL`, so the brain asks it when it is up | `~/.vision-picar-local-vlm.log` |
| `picar-backup` | `tools/jetson/backup.py` (3.380): store-and-forward backup of `recordings/`, `~/hw-metrics/`, the rotated logs in `~/log-archive/`, the `picar-maps` volume, the `picar-*` units and drop-ins, and the frame log to S3 (`fleet/<rover>/` in the recordings bucket: blobs by content and a snapshot a day), through the walks API's presigned PUTs on the board's rover token (`~/.vision-picar-rover-token`); no AWS key on the board. Its ledger and `status.json` are in `~/board-backup/`. `/etc/logrotate.d/picar` rotates every log in this table into `~/log-archive/`. Restore: section 6 | `~/.vision-picar-backup.log` |
| `picar-metrics` | `tools/jetson/hw_metrics.py` (3.366): one JSON row a second of temperatures, power rails, CPU, GPU, memory, fan, throttle states, the robot's `/health` and the brain's status, into `~/hw-metrics/hw-<UTC date>.jsonl` (closed files gzipped, the directory capped at 2,048 MB); its own unit, so it keeps writing while the stack is down | `~/.vision-picar-metrics.log` (its errors only) |

`picar-local-vlm` holds about 4 GB while it runs and is the first process
the kernel kills (`OOMScoreAdjust=1000`; `picar-stack` is -900).
`install_services.sh` leaves it as found, whether or not its env file is
there: off stays off, and a running one restarts on the new code. To turn it on: `PICAR_LOCAL_VLM=1 bash tools/jetson/install_services.sh`.
To turn it off: `sudo systemctl disable --now picar-local-vlm`. It reads
`~/.vision-picar-local-vlm.env` (mode 600):

```bash
LOCAL_VLM_ENGINES=/home/picar/bench-378/ws91/q25VE/engines
LOCAL_VLM_EDGELLM=/home/picar/bench-378/ell91
APP_SHARED_SECRET=<the LOCAL_SECRET of ~/.vision-picar-local-secrets>
```

The engines and the driver are built by 3.78's
`tools/jetson/build_edgellm_identity.sh` (Edge-LLM v0.9.1, patched for
JetPack 6.2 by `patch_edgellm_trt103.py`).

They run from a **service worktree**, `~/vision-picar-service` (its
`.venv` is a link to `~/vision-picar/.venv`), so the bench checkout in
`~/vision-picar` is never moved under them.

**Once:**

```bash
# on the Mac: the code, the secrets the twin already holds, the tunnel config
git push jetson origin/dev:refs/heads/dev
scp -p ~/.vision-picar-local-secrets ~/.vision-picar-serverless-secrets picar-jetson:
scp ~/Library/Application\ Support/ngrok/ngrok.yml picar-jetson:.config/ngrok/ngrok.yml
# on the Jetson
cd ~/vision-picar && git worktree add --detach ~/vision-picar-service dev
ln -s ~/vision-picar/.venv ~/vision-picar-service/.venv
curl -sSLo /tmp/ngrok.tgz https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-arm64.tgz
sudo tar -xzf /tmp/ngrok.tgz -C /usr/local/bin
cd ~/vision-picar-service && bash tools/jetson/install_services.sh
```

**The secret must be the Mac's.** The twin's Settings hold the Mac's
`LOCAL_SECRET`; a Jetson with its own file is refused: the twin
says "The robot didn't accept that access code." (operator voice) or "The
robot server rejected that secret." (Engineer voice), under a "Secret
rejected" status label (`web-twin/strings.js`, `robot.secretRejected`;
2026-10-11).

**One tunnel at a time.** ngrok's free plan gives one domain to one
running agent: stop ngrok on the Mac (`pkill -x ngrok`) before the
Jetson's starts, or one of them fails with ERR_NGROK_334.

**The tailnet (3.392).** The board is also served on its Tailscale name,
`https://<board>.<tailnet>.ts.net`, to the tailnet only: Tailscale proxies it
to the proxy on :8080 and provides the certificate, so the phone's browser
keeps the camera on the Record tab. ngrok runs beside it until 3.392.D (the
user's yes). Once, with the user present (they sign in; no session types a
password or holds an auth key):

```bash
# on the Jetson: install Tailscale (its install script, read before running), then sign in
curl -fsSL https://tailscale.com/install.sh -o /tmp/tailscale-install.sh && less /tmp/tailscale-install.sh
sh /tmp/tailscale-install.sh
sudo tailscale up            # prints a URL; the user signs in from their own browser
# in the tailnet's admin console, once: MagicDNS on, HTTPS certificates on
cd ~/vision-picar-service && bash tools/jetson/tailnet_serve.sh   # prints https://<name>
```

The phone needs the Tailscale app, signed in to the same tailnet. In the
twin's Settings: robot `https://<name>`, brain `https://<name>/brain`, the
same secret as before. `install_services.sh` runs `tailnet_serve.sh` at the
end; without Tailscale, or signed out, it warns and keeps ngrok.
`tailnet_serve.sh` refuses while Tailscale Funnel is on anywhere (Funnel is
the public internet) and leaves a correct serve entry alone.
Every device the tailnet's access rules let reach the board can reach the
robot and the brain, with the shared secret as the only other gate. Keep the
board unshared, and if anyone else is on the tailnet, add an access rule that
admits only the user's own devices to it.

**Update to a new `dev`:** only a tagged release, or a candidate on trial with the user's yes (`docs/guides/RELEASES.md`).

First check that `safety.sensor_to_bumper_cm` in the board's own `config/robot.yaml` is not under 0: the block below restarts the server, and it refuses to start on a negative one (3.442).

```bash
git push jetson origin/dev:refs/heads/dev                     # on the Mac
ssh picar-jetson 'cd ~/vision-picar-service && git checkout -q --detach dev \
  && .venv/bin/pip install -q -r requirements.txt && bash tools/jetson/install_services.sh'
curl -s https://<domain>/brain/health    # git_revision is the new commit
```

Push to `refs/heads/board-dev` (`git push jetson origin/dev:refs/heads/board-dev`, then
`git checkout -q --detach <sha>` in the service worktree): the pre-push hook gates
`refs/heads/dev` and demands claims, so the push to `dev` above is refused for
any commit not yet on the board (D-30, 2026-12-04). With the board held, pass
`PICAR_BOARD_TOKEN` to `install_services.sh`.

`install_services.sh` again so a changed unit file is applied (3.76 P1: the
restart alone kept the old units); it restarts the stack, the tunnel and, if
it is running, the local VLM, so the update restarts nothing again (each VLM
start counts against its limit of 4 in 15 min). A stopped VLM stays stopped.

`run.sh` exits when any one of its servers does (3.71), so systemd restarts
the whole set after a crash.

## 6. Restore a board from its backup (3.380.I)

`tools/jetson/restore.py` puts a rover's files back from any kept day: one a
day for 30 days, and the first of each month for 12. It reads the roots, the
state directory, the API and the token from the installed `picar-backup`
unit. In place it runs as root with `picar-stack`, `picar-backup` and the
ROS container stopped, and refuses otherwise. It never deletes a file it
finds: a local file the snapshot does not name, or one it replaces, goes to
`~/board-backup/restore-aside-<date>/`. Secrets are never in a backup.

Check a backup first, with nothing on the board touched:

```bash
cd ~/vision-picar-service
python3 -m tools.jetson.restore --list
python3 -m tools.jetson.restore --to /tmp/restore-check      # an empty directory
```

Onto the same board, after lost or damaged files:

```bash
sudo systemctl stop picar-stack picar-backup
docker stop picar-ros 2>/dev/null
cd ~/vision-picar-service
sudo python3 -m tools.jetson.restore --list
sudo python3 -m tools.jetson.restore                          # latest; or --snapshot YYYY-MM-DD
sudo systemctl start picar-backup picar-stack
```

Start `picar-backup` again only once the restore ends with `phase done`; a
restore that stops (a refused blob, the network) says why, and a rerun
finishes it.

If the files went while `picar-backup` was running, today's snapshot is
missing them: pick the day before with `--snapshot`. `--archived` also
fetches the files the board freed after 30 days in S3 (3.380.F); without it
they stay in S3 and out of the disk they were freed from.

Onto a new board, as the same rover:

1. Bring the board up as sections 1-3 and section 5's "Once" say, but do not
   copy the rover token yet. `install_services.sh` starts `picar-backup`;
   with no token it sends nothing and records no snapshot.
2. Provision the secrets by hand: `~/.vision-picar-local-secrets` (the
   Mac's `LOCAL_SECRET`), `~/.vision-picar-serverless-secrets` (`VISION_SECRET`
   only), `~/.config/ngrok/ngrok.yml` and `~/.vision-picar-local-vlm.env`,
   each mode 600.
3. On the owner's machine, enrol the rover afresh. This revokes the old
   board's token, so two boards never back up as one rover:

   ```bash
   python3 -m tools.fleet.fleet --url https://<walks> \
       --secrets ~/.vision-picar-fleet-admin enrol jetson --out /tmp/jetson-token
   scp -p /tmp/jetson-token picar-jetson:.vision-picar-rover-token && rm /tmp/jetson-token
   ```

4. On the new board, stop the services and restore:

   ```bash
   chmod 600 ~/.vision-picar-rover-token
   sudo systemctl stop picar-stack picar-backup
   docker stop picar-ros 2>/dev/null
   cd ~/vision-picar-service
   sudo python3 -m tools.jetson.restore --list
   sudo python3 -m tools.jetson.restore
   bash tools/jetson/install_services.sh       # the restored drop-ins applied, the services started
   ```

The restore rebuilds the uploader's ledger, so the new board sends nothing
again and records its first snapshot as that rover on its next pass. The
report names the snapshot's git revision and whether the worktree matches;
check out that commit by hand if it differs. A file under a root this board
does not have (no frame log, say) is not written, and stays named in later
snapshots.

To put one rover's files on another rover's board, run the restore there
with `--admin --rover <id>`; it asks for the admin secret at the prompt
(or reads `FLEET_ADMIN_SECRET` from the environment) and never writes it to
the board. That board keeps backing up as its own rover.
