# 3.385.D's condition: headroom with the local VLM on (the Jetson, 15 W, JetPack 7.2.1)

Written 06:30 Central, December 19, 2026, before the run. Weekly usage 91% (all models) at the start; it resets 07:00 Central.

## The bar (cited from the plan, "3.385.D conditionally passed", unchanged)

Criterion 7's bar plus the VLM's. Every one must hold:

| Bar | Measured by | Threshold |
|---|---|---|
| MemAvailable, lowest point | `headroom.sh`'s 1 s sampler over the 600 s window, and my own 0.5 s sampler over the whole run beside it | at least 1,024 MB |
| Late wheel-loop ticks | `/health`'s `wheel_loop` over the window, as `headroom.sh` reads it | 0 |
| OOM kills | `dmesg` "killed process" count before and after (`headroom.sh`), and the kernel journal for the run | 0 |
| VLM request failures | the side client's log, below | 0 |

The rough margin of about 970 MB (4,328 MB, the third series' minimum with the VLM off, less VE's 3,354 MB drop) is arithmetic, not a result.

## The board found (06:29 Central)

`graphical.target`; `picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active; `picar-local-vlm` inactive and disabled; no drop-in for it; no `/run/picar-vlm-hold`; 15 W; the Claude app not running (`pgrep -xc claude-desktop` 0); no container; MemAvailable 6,118 MB. `~/.vision-picar-local-vlm.env`: mode 600, 156 bytes, sha256 `ff3bc8ec763c3d3379ce4d9c3e2f164a3e10a83cbb0d26b9b538c07a25841cf9`, contents (secret redacted):

```
LOCAL_VLM_ENGINES=/home/picar/bench-378/ws91/q25VE/engines
LOCAL_VLM_EDGELLM=/home/picar/bench-378/ell91
APP_SHARED_SECRET=<redacted>
```

## How the VLM is pointed at the retry's engines

The env file is not edited. A runtime drop-in, `/run/systemd/system/picar-local-vlm.service.d/385d-condition.conf`, adds a second `EnvironmentFile` (`~/bench-385D2/condition.env`) that sets `LOCAL_VLM_ENGINES=/home/picar/bench-385D2/VE/engines`, `LOCAL_VLM_EDGELLM=/home/picar/bench-385D/ell121` and `LOCAL_VLM_DRIVER_LOG`. The later file wins for those names; `APP_SHARED_SECRET` still comes from the env file. The unit is enabled with `--runtime`, so `multi-user.target` keeps it. The driver is `~/bench-385D/ell121/build/examples/llm/edgellm_identity`, the retry's binary (sha256 `a4466f6f...`), built from the source at this worktree's HEAD (`a3bd42ba...`); `EDGELLM_ENCODER_CACHE_MB` is unset, so the encoder cache is off. The service code runs from `~/vision-picar-service` (`5dc263141`); `service/local_vlm/` is the same at HEAD.

The VLM is started and answers one request before `headroom.sh` starts, so it is resident for the whole run, as an enabled-at-boot VLM would be.

## How VLM requests are made during the window

`headroom.sh`'s load drives nav2 goals; it starts no brain mission, so nothing in it asks the VLM. A side client does: `vlm_client.py`, on the board, sending D's 299 frames (the four walks of the retry bench, from the board's `recordings/`, their own targets) to `POST /identity` in a closed loop, one request at a time, the next sent the moment the last returns, no pause, cycling through the frames. The body is the brain's (`brain/local_vlm.py`): `image_b64`, `target`, `deadline_s` 3.0 (`tier_local_timeout_s`); the client's timeout is 5.0 s (the deadline plus the brain's `TAIL_S` of 2.0 s). It runs from before the stack starts until after the window ends; the window's requests are counted by their send times.

The rate, and why: under `tiered` at today's default pace (`tier_local_cold_search_after: 1`) 3.80.P measured 63.8 VE calls a minute, which is VE answering about back to back. The service answers one request at a time, so a closed loop with no pause is the highest rate a mission can ask for; at the retry's p50 of 804 ms it is about 75 a minute. If the window's rate comes out under 63.8 a minute, the run did not test the load and I record it so.

## What counts as a failure (fixed now)

A request fails unless it returns HTTP 200 with a JSON object whose `status` is `answered`. So each of these is a failure:

* any HTTP status other than 200 (503 not ready or absent, 401, 400, 5xx);
* a connection refused, reset or dropped;
* no reply within 5.0 s;
* a reply that is not JSON, not an object, or has no `status`;
* a `status` of `timeout`, `busy`, `unparsed` or `error`.

The retry bench on the same engines and frames had 0 `noparse`, 0 undecided and 0 errors, so `unparsed` is counted strictly. A service restart is also a failure: `NRestarts` above 0, a new service pid in `/health`, or `/health`'s `served` going down. Every request is one line of `vlm_requests.jsonl` (time, frame index, HTTP status, `status`, ms); no frame or reply text is kept.

## The procedure

Under the board lock for the whole job, from `~/bench-385E/repo3` (`243e0ec9e`; `headroom.sh`, `perception_loop.py`, `service/tunnel/` and `tests/demo_nav_goals.py` are unchanged from the third series' `acedacc79`), image `vision-picar-ros:dev-5dc263141dda`. `run_condition.sh` (beside this file): record the state, write the drop-in, enable and start the VLM, one check request, start the 0.5 s sampler and the client, run `headroom.sh` (it isolates `multi-user.target`, stops `picar-stack` and `picar-ngrok`, runs the 600 s window, tears down to `graphical.target` and starts them again), stop the client, then put the board back on any exit: the VLM stopped, the runtime enable and the drop-in removed, `daemon-reload`, the env file's sha256 checked against the value above, `graphical.target`, the services as found.

## A first start, aborted before any measurement (06:31:02 to 06:31:41 Central)

The check request never ran: `vlm_client.py` looked for D's walks under `~/bench-385E/repo3/recordings`, which does not hold them, and exited. `run_condition.sh` stopped and put the board back (the env file's sha256 matched). `headroom.sh` never started. The fix was the path only: the client reads `~/vision-picar/recordings`, where the retry bench read them (299 frames, checked). Logs: `aborted1/`.

## Results (the Jetson, 15 W, 06:33:01 to 06:47:43 Central)

The VLM ready at 06:33:15 (load 9.0 s), the check 17 answered of 17. `headroom.sh` as written: desktop off, `picar-stack` and `picar-ngrok` stopped, `vlm active`, the stack up 06:33:57, the mapping lap to 06:36:45, the window 06:37:12 to 06:47:25 (600 s of wall clock in `headroom.sh`'s count).

| Bar | Measured (the Jetson, 15 W) | Threshold | Verdict |
|---|---|---|---|
| MemAvailable, lowest point | 119 MB (`headroom.sh`, 596 samples at 1 s); 118 MB on my 0.5 s sampler (1,203 in the window, 1,707 over the run) | at least 1,024 MB | FAILED |
| Late wheel-loop ticks | 0 of 10,880 moving ticks in the window (0 of 13,744 since the start; worst period 0.068 s) | 0 | met |
| OOM kills | 0 (`dmesg` count unchanged; 0 OOM lines in the kernel journal from 06:33:31) | 0 | met |
| VLM request failures | 0 of 565 in the window (0 of 828 over the run, 17 of 17 in the check); `NRestarts` 0, the same pid, `served` 845 at the end | 0 | met |

The condition is NOT MET, on memory.

* MemAvailable sat under 1,024 MB for 615 of the 635 samples after the mapping lap; the median there was 163 MB. With the VLM resident and the desktop off it was 2,346 MB before the stack started (6,567 MB in the third series, VLM off), and 1,921 MB after the mapping lap.
* Nothing was killed. The VLM unit's `OOMScoreAdjust=1000` puts it first in line, and the kernel never acted.
* The VLM rate in the window was 55.3 a minute (565 over 613 s from the window's first line to its last), under the 63.8 a minute I set as the floor. The loop had no pause; each answer simply took longer under the load (p50 1,047 ms, p90 1,193 ms, max 1,431 ms, against the retry's 804 ms p50 with nothing else running). So the VLM bar's 0 failures is at 55.3 a minute, and I record the run as under that floor. The memory verdict does not depend on it: a faster rate cannot raise MemAvailable.
* Beside the bars: nav2 28/28 goals; perception 2,397 frames, median 97 ms, p90 168 ms (71 and 120 ms in the third series, VLM off); max temperature 63.8 C (trip 70 C).

The board put back at 06:47:43: `picar-local-vlm` stopped, its runtime enable and drop-in removed, `condition.env` deleted, `daemon-reload`; the env file's sha256 matches (`ff3bc8ec...`, mode 600, 156 bytes); `graphical.target`; `picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active; 15 W; no container; the lock FREE.

Logs: `run/` (`condition.log` ends with the CONDITION line; `headroom/` is `headroom.sh`'s output; `vlm_requests.jsonl` one line a request; `mem_all.log` the 0.5 s sampler). No frame and no reply text is kept; the hostname appears in none of them.

Ended 06:49 Central; weekly usage 91% then (all models).
