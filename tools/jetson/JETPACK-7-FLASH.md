# Moving the Jetson from JetPack 6.2.1 to 7.2.1

3.385.C's run-book. The plan, the criteria and the findings behind each step
are in `docs/plans/ros-alignment/3.385-jetpack-72.md`. Section 1 is the
evening checklist for the person at the board. The session at the desktop
runs the rest. Every step is a stop point.

Two facts decide the order:

* The installer updates the board's boot firmware (QSPI) **first** and
  erases the NVMe **after**. A failure in the firmware update leaves the
  NVMe as it was.
* The NVMe backup does not hold the firmware. The way back for the firmware
  is the recovery kit in section 4, over USB.

## 1. The evening checklist

**Have ready:** a USB stick of 16 GB or more (it is erased), a monitor on
DisplayPort, a USB keyboard, a USB-A to USB-C **data** cable, one female-to-female
jumper wire, the Jetson's own 19 V supply. An Ethernet cable if there is one.

| # | You do | You should see | If not |
|---|---|---|---|
| 1 | Nothing yet. The session saves the board's data to the desktop (section 2) and tells you when it is done | "The board can be shut down" | Wait |
| 2 | Plug the stick into the desktop when asked, not before | The session names its model and size and asks before writing | If the model or size is not your stick, say no |
| 3 | Type the write command the session gives you, and your password | Progress to 5.0 GB, then a compare that prints nothing | Any error: stop, try another stick |
| 4 | **Recovery test.** Jetson unplugged from power. Jumper wire from pin 9 (`GND`) to pin 10 (`FC REC`) on the 12-pin button header. USB-C end in the Jetson, USB-A end in the desktop. Plug in the power | Nothing on the monitor. The session sees `0955:7523` on USB and reads the board's ID. It writes nothing | Not seen: the cable is charge-only, or the wire is on the wrong pins. **No flash tonight without this step** |
| 5 | Unplug the power. Take the jumper wire off. Leave the USB cable | The board is as before | -- |
| 6 | Monitor, keyboard and stick into the Jetson. Plug in the power. Press `Esc` again and again at the NVIDIA logo | A blue or black setup menu. The firmware line reads `36.4.4` | No picture: check DisplayPort, try the other cable |
| 6b | **Stop at the menu. Answer the session's question about the firmware**, asked only if step 4 passed. Yes means you will press `Y` in step 8, which rewrites the board's boot firmware. One owner's Orin Nano Super restarted without end right after it. The way back is section 4's USB kit, which has never flashed a board. Nobody documents whether 6.2.1 starts afterward | The session says "go on" | No: unplug the power, pull the stick. The board is still 6.2.1, unchanged |
| 7 | `Boot Manager`, then the USB stick, `Enter` | The installer starts | Stick not listed: another USB port, then write the stick again |
| 8 | **The prompt to update the firmware waits 30 seconds. Press `Y`** | A progress bar, a restart, a second pass, maybe another restart. Leave it alone | Missed it: restart and choose the stick again. Going on without the update makes the install fail later |
| 9 | When the menu `Install Jetson ISO r39.2.1` shows, **stop. Do not choose it.** Pull the stick, unplug the power, plug it in again | The old 6.2.1 system starts, or it does not. Either answer is useful: nobody has written down whether 6.2.1 runs under the new firmware. Wait 5 minutes | Does not start: note it, go on |
| 10 | Answer the session's last question, a separate one. Yes means the NVMe is erased | -- | No: section 4 puts the old firmware back |
| 11 | Stick in, `Esc`, `Boot Manager`, stick, `Install Jetson ISO r39.2.1`, target **NVMe** (not the microSD), confirm | About 10 minutes, then it asks to restart | Over 30 minutes with no change: photo, then section 1's "If it hangs" |
| 12 | Pull the stick when it restarts | Ubuntu's first questions: license, language, keyboard, time zone (Chicago), Wi-Fi | Black or gray screen: "If it hangs" |
| 13 | User name **`picar`**, computer name **`picar-jetson`**, a password of your own | The Ubuntu desktop | -- |
| 14 | **If a window offers software updates, say no.** It would move the board to 7.2.2 | -- | If you said yes, tell the session |
| 15 | Open a terminal and type the two commands the session gives you | The session logs in over ssh and takes over | -- |

**If it hangs.**

* **It restarts over and over with no NVIDIA menu, right after step 8.**
  One forum user's Orin Nano Super did this. Two minutes of it is enough.
  Unplug the power. The NVMe is not erased. Section 4 puts 36.4.4 back.
* **Black or gray screen with only a cursor after step 12, and no setup
  questions.** The reported cause was step 8's prompt timing out. Wait 5
  minutes, unplug, do steps 6 to 8 again with `Y`, then 11.
* **The installer shows no NVMe.** Power off, check the drive is seated,
  start again.
* Do not cut the power while a progress bar moves in step 8 or 11.

## 2. Before the flash: save what the image does not hold

The NVMe image is from 2026-12-16, 13:40 to 18:03 Central. `find -newermt`
on the board on 2026-12-17 found only metrics, logs, the backup ledger and
system files newer than that. All of it, and what the new system needs first,
goes to `~/jetson-carry-3385C/` on the desktop (mode 700): the image can give
the same files back, but only after unpacking 498 GB. Nothing here goes to
git or to a service.

Under the board lock, after `vlm_hold.sh` and with `picar-stack`,
`picar-ngrok`, `picar-metrics` and any running `picar-ros*` stopped:

| What | Size (2026-12-17) | Why |
|---|---|---|
| `~/vision-picar/recordings` | 448 MB | Criterion 6's 60 frames. Not on the desktop, and not one of `picar-backup`'s roots |
| `~/vision-picar-service/recordings`, `~/frame-logs`, `~/hw-metrics`, `~/log-archive` | 219, 239, 248 MB, 16 KB | data |
| Docker volume `picar-maps` | 79 MB, 28 files | maps: desktop and board only |
| `~/board-backup` | 5 MB | 3.380's ledger and status |
| `~/.vision-picar-*` (secrets, token, `.env`, logs), `~/.config/ngrok`, `~/picar-overrides`, `~/.picar-testday.json` | 13 MB | settings |
| `/etc/systemd/system/picar-*`, `/etc/udev/rules.d/99-picar-rover.rules`, `/etc/polkit-1/.../50-picar-poweroff.pkla` | small | settings |
| `yoloe-11s-seg.pt`, `mobileclip_blt.ts`, `~/vision-picar/bench-15w.json` | 600 MB | no second download; the old run |
| `git bundle --all` of `~/vision-picar` | about 200 MB | seven old plan commits the desktop's repo lacks |
| `pip freeze`, `dpkg -l`, `apt-mark showmanual` | small | the record |

Then a SHA-256 list of every root on the board and on the desktop, compared.
3.380 (its checklist, item 8) compares the restored roots with the same list.

3.380 also asks for a fresh S3 snapshot first. `picar-backup` has been stopped
since 2026-12-17 17:34 UTC and the service worktree stays at its commit, so
that is one `backup.py --once` from a separate worktree at `dev`. It is the
user's choice that evening: the desktop copy covers the flash without it.

Optional, 5 minutes: run the benchmark of section 3 once more on 6.2.1, so
the comparison has a same-day number beside October's.

## 3. After the flash

The pin comes first. NVIDIA serves 7.2.1 and 7.2.2 from one apt suite, so
any `apt upgrade` before it moves the board to 7.2.2 and TensorRT 11.

1. At the board: `sudo install` the sudo rule (development only, the user's
   choice of 2026-11-01). From the desktop: forget the old host key, then
   `ssh-copy-id picar-jetson`; the user types the password.
2. Read and record: `/etc/nv_tegra_release` (expect R39, revision 2.1),
   `/sys/class/dmi/id/bios_version`, `nvpmodel -q`, `df -h /`, `uname -r`.
3. The board lock, then copy
   `tools/jetson/apt/picar-jetpack-7.2.1.pref` to `/etc/apt/preferences.d/`.
   Check: `apt-cache policy nvidia-jetpack` shows candidate `7.2.1-b49`.
4. `sudo nvpmodel -m 0`, then `nvpmodel -q` must read 15W. The default is 25 W.
5. Code: `git init` in `~/vision-picar`, push `4064a9983` (the bench
   checkout, branch `jetson-bringup`), the service worktree at `a03935803`,
   and a worktree of `dev` for this step's `setup.sh`.
6. `bash tools/jetson/setup.sh` in the `dev` worktree, after the user's yes to
   its downloads: about 3.1 GB of Python wheels and up to 150 MB of Ubuntu
   packages. If torch fails on the GPU, record it, then try
   `JP7_TORCH=torch==2.16.0+cu132 JP7_VISION=torchvision==0.29.1+cu132`
   (3.6 GB) in a fresh venv.
7. The carried recordings and weights back, then **criterion 6**, at 15 W with
   nothing else running:

   ```bash
   python -m tools.jetson.bench_perception --recordings recordings --out bench-15w-jp721.json
   ```

   The bar is a p90 of at most 120.9 ms: 109.9 ms (3.33, the Jetson at 15 W,
   2026-10-04) plus 10%. Record it in the plan and in
   `docs/evaluations/BOARD-BENCH.md`, met or not.
8. `sudo apt-get install nvidia-jetpack` after the user's yes: CUDA 13.2,
   cuDNN, TensorRT 10.16.2, VPI and the container toolkit, at most 9.8 GB
   (the resolver's count from an empty system). Criterion 6 does not need it;
   step D does.
9. Docker, `python3-serial`, `rsync`, `efibootmgr` and `gdisk` came with the
   installer and `nvidia-jetpack` (2026-12-18). `logrotate` did not: install it,
   or `/etc/logrotate.d/picar` never runs. `picar` in groups `docker` and
   `dialout`; `ngrok` from equinox into `/usr/local/bin`.
10. Settings back: the secrets (mode 600), `ngrok` and its config, the udev
    rule, the `picar-*` drop-ins, the maps volume and the data roots. Compare
    each root by SHA-256 with section 2's list. With `rsync --files-from`,
    pass `-r` as well as `-a`, or the folders come back empty.
11. `.venv` of the service worktree linked, then
    `bash tools/jetson/install_services.sh`. `picar-local-vlm` stays disabled
    until step D rebuilds its engines. `picar-backup` from a `dev` at or after
    `000249e28`; tell 3.380's session the time, its 24 h window starts there.
12. Before any mission: encode each target once, with no time limit, so the
    text cache under `~/.cache/vision-picar/text-features` is warm (results,
    criterion 6 run 1). The cache was not carried.
13. Not carried: the ten old venvs, the old benches, Edge-LLM v0.6.0 and
    v0.9.1, 6.2.1's TensorRT engines. They are in the image.

## 4. Going back to 6.2.1

The kit is `~/jetson-r36.4.4-recovery/` on the desktop: NVIDIA's
`Jetson_Linux_R36.4.4_aarch64.tbz2` (SHA-1 checked), unpacked in `bsp/`, and a
Docker image, `picar-r3644-recovery` (Ubuntu 22.04 and the tools). On
2026-12-17 it built and signed the 36.4.4 firmware for this module offline
(3767, SKU 0005, FAB 300, Super). Its layout names one device, the QSPI chip.
It has not flashed a board yet.

**The firmware.** Jetson unpowered, jumper wire on pins 9 and 10, USB cable to
the desktop, power in. `lsusb` must show `0955:7523`. The first command only
reads the board's ID (section 1, step 4). The second writes the firmware chip
and leaves the NVMe alone; it needs the user's yes.

```bash
cd ~/jetson-r36.4.4-recovery && docker run --rm -it --privileged -v /dev/bus/usb:/dev/bus/usb -v $PWD:/w -w /w/bsp/Linux_for_Tegra -e USER=root -e NO_RECOVERY_IMG=1 -e NO_ESP_IMG=1 picar-r3644-recovery ./flash.sh --no-flash --no-systemimg -c bootloader/generic/cfg/flash_t234_qspi.xml jetson-orin-nano-devkit-super internal
```

```bash
cd ~/jetson-r36.4.4-recovery && docker run --rm -it --privileged -v /dev/bus/usb:/dev/bus/usb -v $PWD:/w -w /w/bsp/Linux_for_Tegra -e USER=root -e NO_RECOVERY_IMG=1 -e NO_ESP_IMG=1 picar-r3644-recovery ./flash.sh --no-systemimg -c bootloader/generic/cfg/flash_t234_qspi.xml jetson-orin-nano-devkit-super internal
```

Unplug the power between the two, and take the wire off after. The board is
then at 36.4.4 with an empty boot order: at the `Esc` menu pick the NVMe, or
the microSD.

**The NVMe, only if it was erased.** Boot the microSD's 6.2.1 system under
36.4.4 (it booted there on 2026-12-16). From the desktop, send each piece as
it is and unpack it on the board, with the commands and offsets in the
image folder's `RESTORE.txt`; never `conv=sparse`. 96 GB took 4 h 22 min over
Wi-Fi on the way out; Ethernet is faster. Then `e2fsck -fn`, and reboot to the
NVMe. No restored copy has ever been booted.
