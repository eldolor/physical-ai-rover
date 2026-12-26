---
kind: engineering
domain: recordings
status: current
verified: 2026-10-02
parent: docs/recordings/ARCHITECTURE.md
---

# Recordings -- engineering

How recorded walks are written, stored, scored, replayed and labelled
today. The what and the why are in the
[architecture spec](../../recordings/ARCHITECTURE.md). This document is
true only until the implementation changes, and it is updated in the same
commit as the code.

## Implementation

| File | What it does |
|---|---|
| `control/recording_routes.py` | `mount_recording_routes(app, store, *, prefix, require_secret, allow_recording, proxy)` adds `POST /recording/frame` and `POST /recording/finish`. It holds the naming contract (`WALK_NAME`) and the size caps. |
| `control/walk_store.py` | `WalkStore` (abstract), `LocalWalkStore(root)`, `S3WalkStore(bucket, prefix="recordings", client=None, export_prefix="exports")`, and `walk_store_from_config(config)`, the only place that picks a backend. `SAFE_NAME` guards every walk and file name on both backends, and neither backend lists a name it would refuse (a `.DS_Store`, a folder with a space), which once made the walk list or a download answer 500 (3.76 F8). `list_walks()` skips `METRICS_PREFIX` (`metrics-`) containers on both backends, and `admin_server._require_walk()` answers 404 for one, so no walk route reads, replays or deletes a day of metrics (handoff 4c). `make_s3_client()` builds this store's S3 client, the board backup's signing client and the scheduled fleet retention's with `s3_client_config()`: explicit connect and read timeouts and a bounded standard-mode retry (3.380.M), so a stalled S3 call ends instead of holding a thread for botocore's ten-minute default. |
| `control/admin_server.py` | The walks service: `create_app(config_path=None, store=None, shelf=None)`. Mounts the write routes and the metrics routes, then the review API and the Lab console's page and files (`/admin`, `/metrics`, `/lab`; `admin.js`, `metrics.js`, `lab.js`, `evaluations.js`, `board_health_lab.js`, `lab.css`, `ui.css`). Its own `require_secret` reads `APP_SHARED_SECRET` and compares it with `hmac.compare_digest` (`_secret_matches()`, the robot's and the brain's matcher: a non-ASCII secret in a browser's latin-1 form or a client's UTF-8; 3.267 item 2 and open work 6); unset or empty is inert, a blank (whitespace-only) one admits no request, and one with no UTF-8 bytes is a 401. Since 3.417 `create_app` first refuses to start without a non-blank secret in Lambda (`AWS_LAMBDA_FUNCTION_NAME` set; no escape) or on a uvicorn bind that is not loopback (`refuse_open_service()`, the brain's `refuse_open_lan` rule, `PICAR_INSECURE=1` the escape), and on a secret with no UTF-8 bytes (`refuse_unusable_secret()`). It then reads its CORS origins with the brain's `load_allowed_origins(config_path)` (`config/schema.py`'s parser; a malformed list is a `ConfigError` at start). Its `_bind_host`, `_is_loopback` and `_encodable` are copies, pinned by `tests/test_admin_refusal_3417.py`. |
| `control/lab.html`, `control/lab.js`, `control/lab.css` | 3.132 Stage 4: the Lab console, one page for the walks console, the metrics console and (3.330, `evaluations.js`) the evaluation media, deployed from the static bucket at `/admin`, `/metrics` and `/lab` (the same file at three keys); each address opens its own tab. `lab.js` holds what the tabs share (`window.Lab`): the one secret and Connect (tried on its own request, cleaned of a pasted `WALKS_SECRET=` line, kept only once it worked, even empty; `vp_admin_secret`, falling back to the old `vp_metrics_secret`), the tabs, the confirm dialog every paid action goes through (a newer question replaces an older one in the open dialog), the estimate it shows, and the slideshow's focus trap. `lab.css` uses `web-shared/ui.css`'s tokens only (`tests/test_ui_tokens.py`); at phone width the metrics runs are cards. | 3.371: the header's `#theme-toggle`, run by `web-twin/js/theme.js` in the head (served here as `/theme.js`), the twin's own (docs/engineering/twin/ENGINEERING.md, `web-shared/ui.css` row); `admin_server.py` serves it at `/theme.js`, and `service/lambda/build.sh` carries it.
| `control/admin_prices.py` | 3.132 Stage 4: dollars per million tokens for the models the console can spend on (this account's billed Bedrock rates, `config/models.json`'s `bedrock.prices_per_mtok` since Y17, read here by `load_models()`, which also gives `admin_server` its judge default; a model not listed has no dollar figure), tokens per call from the walk's median recorded `/navigate` usage (input never below 1,700: Astra's usage omits image tokens; output never below 130 since 3.382, Opus 5.5's median with its thinking), and `cost_usd()`. Judge calls are priced at `walk_eval`'s reply caps (`JUDGE_OUT_TOKENS` 600 out since 3.382, 200 before; collision checks 300, 150 before), held equal to `walk_eval.JUDGE_MAX_TOKENS` and `COLLISION_MAX_TOKENS` by `tests/test_models_parity.py` (no import: `walk_eval` imports this module). |
| `control/evaluation_shelf.py` | 3.330: read-only access to the `evaluations/` prefix, a sibling of `recordings/` (not a `WalkStore`: its keys hold folders, which the walk store refuses). `S3EvaluationShelf` (its client from `walk_store.make_s3_client()`: bounded, 3.389, and `signature_version` s3v4 so links are SigV4, 3.407; bucket root, paginated on a worker thread under one overall deadline, `LIST_DEADLINE_S` 20 s (3.395; the HTTP API in front cuts a request at 30 s): at the deadline `list()` returns the whole pages read with `truncated` and `deadline_hit` true, or raises `EvaluationShelfError` (a 503) when none were read, and the worker asks for no further page. One listing is in flight per shelf (3.407): a call made while it runs waits for it and shares its answer or error; one made after its deadline, with its worker still blocked, waits for that worker to end and then lists afresh. A listing has its own 20 s from when it starts; a caller whose own 20 s end sooner takes what has been read without stopping it; nothing is cached once the worker ends; the newest `MAX_OBJECTS` (5,000) by modified time, then `truncated`, and `skipped` counting refused names (shown in the tab); botocore errors become `EvaluationShelfError` (a 503); `url()` presigns `get_object` for 900 s with `ResponseContentType` from `CONTENT_TYPES`, or `attachment` for an unlisted type) and `LocalEvaluationShelf` (the directory `EVALUATIONS_DIR` names, which holds `evaluations/`; unset lists and serves nothing, so a dev server never exposes the repo's own `evaluations/` tree); `shelf_from_config()` follows `recording_backend`. `check_key()` refuses (`BadKeyError`, a 400), before any backend call, a key outside `evaluations/`, a segment outside `[A-Za-z0-9._-]` or equal to `.`/`..`, an empty segment, over 8 deep or over 512 characters; listings skip such keys. |
| `control/board_health_lab.js` | 3.367.B: the Lab console's Board health tab (`#board`). Loads `GET /metrics/hw-trends?days=` only when the tab is shown and connected (`stale`, as the Metrics tab). KPI tiles from `kpis`; inline-SVG strips, one per chosen metric (`CHART_METRICS`, several since 3.367.H) per day, week or mission, drawn at the panel's own pixel width (text 11 px at any width) and redrawn on resize; the checks table (every rule with its source, since 3.367.H; the flags before); the periods table (cards at phone width, `data-label` per cell), a name opening every metric's marks. Summary: `GET /metrics/hw-summary` first; a 202 says it is still writing; only on a 404 does it ask through `Lab.confirm` ("One paid call"), then POST once (a per-period `inFlight` keeps a second click from asking while this page's POST runs); a 202 or 504 answer says it is still writing (the service saves it). A `stale` summary is shown with "Write it again", which confirms and POSTs `again`; a `save_error` is shown; an error shows the service's `detail`. A week cut by the window reads "(part)"; the late-ticks tile names days with a counter reset. 3.367.F: missions get an Outcome column; a period whose `source` is `reconstructed` reads "rebuilt", `mixed` "part rebuilt"; `CHART_METRICS` adds `robot.link.*` and `mem.ram_used`; `#bh-tz` (UTC, US Central, Eastern, Pacific, the browser's zone; `localStorage` `vp_bh_tz`) formats every time through `Intl.DateTimeFormat` and never regroups days or weeks; a change redraws the tiles, flags and mission starts only (a mission row shows its start beside its UTC id), never closing an open row. 3.367.H: `#bh-reload` is disabled and reads "Refreshing…" while a load runs, `#bh-updated` the last load's time; `#bh-pick` (checkboxes, `localStorage` `vp_bh_metrics`, default tj, VDD_IN, memory available) chooses the strips, each `.bh-strip[data-metric]` its own SVG and scale over the same slots (`COUNTS`: plain bars from 0, a counter by its `rise`, a frame-log count by its sum, `mean` x `n`, so a week adds its days up; none chosen shows "Choose a metric", and stays none after a reload); `#bh-checks` draws `checks` (`hw_trends.checks`: every rule, `worst`, `status` pass, fail or no_data) and the failures below ("Failed (1 mission, 1 day)": distinct periods per scope); a failed load clears "Updated"; `open` periods read "so far", `unfinished` ones "unfinished". 3.387.C: `#bh-now-btn` reads `GET /metrics/hw-now` once per click (never on its own; a connect clears it): `NOW_TILES` as cards (`data-metric`), every other metric in `.bh-now-rest` (`nowName`: `temp.X` reads "X temperature", `power.X` "X power", `proc.X.rss` "X RSS"), and the answer's `checks` (`hw_trends.now_checks`) as a list; a metric whose rule fails is `.bh-now-bad`; `#bh-now-age` is the answer's `age_s` ("12 s ago", "stale: " and `.bh-now-stale` past 90 s, `NOW_STALE_S`); the service's own 404 (its `detail` says "no snapshot") reads "No snapshot", any other 404 or error `#bh-now-error`; the button is re-enabled whatever happened, a reconnect mid-read included. Every stored string is escaped before `innerHTML`; tokens only. `tests/test_ui_board_health_lab_3367.py`, `tests/test_ui_board_now_3387.py` |
| `control/evaluations.js` | 3.330: the Lab console's Evaluations tab. Loads only when the tab is shown and connected (`stale`, as the Metrics tab); folders with a video, page or image first, then raw data, each newest first, the first open (3.330.C); Play puts a `<video>` in the row, View an `<img>`, Open (HTML, text) opens a tab inside the click and points it at the link once minted, Open and Download open a tab inside the tap (a later click is dropped by a phone's popup blocker) and point it at the link once minted; a refused tab falls back to a `target=_blank` link, never navigating the console; a video's first error mints a fresh link and resumes at the same time (links live 15 minutes). A PDF is a `page`. Every name is escaped before `innerHTML`. |
| `control/admin.js` | The Lab console's Walks tab. Nothing paid starts on its own: Evaluate / Re-score, a Replay pick and Score them (the finished, unscored walks, one at a time) each fetch `GET .../estimate` and wait for the confirm, the control busy (`asking`) meanwhile. A walk's name is a button (`aria-expanded`); an open walk stays open across a search, filter, sort or Refresh (`expanded`); filters by label and by score. Every stored field is escaped before `innerHTML` (3.76 N2: a frame's `navigate.usage` token counts, stored as posted under the brain's secret, ran as script beside the walks secret). What is out for a walk (a replay, a score, a delete) is held by walk name (`inFlight`), so a row rebuilt by a search, sort or Refresh keeps its controls disabled and an answer lands on the row on screen and the walk the list holds now; Download asks `?link=1` and opens the link it is given; Connect tries its secret on its own request and keeps it only once it worked. |
| `control/walk_eval.py` | `compute_metrics(entries)`, `metric_flags()`, `judge_walk()`, `check_collisions()`, `score_walk(metrics, judge, collisions)`. Pure apart from the injected Bedrock client. 3.382: the judge and the collision check send `output_config.effort` `low` to an id in `models.json`'s `bedrock.effort_models` (`EFFORT_MODELS`, read through `admin_prices`), none to any other; caps `JUDGE_MAX_TOKENS` 600 (Opus 5.5 at 200 cut 8 of 20 replies at low effort; at 600 none of 20, at most 460 out) and `COLLISION_MAX_TOKENS` 300 (at most 59 out of 150 on 5 frames; 123 without effort). A reply that did not end cleanly raises `ValueError` naming the `stopReason` (`_reply_text`), so a cut verdict is a failed frame, never a verdict. `check_collisions()` counts the frames it meant to check and could not (`failed`: a call that raised, or one not started by its `deadline`), apart from frames with no image (3.76 F1, F3). |
| `control/walk_eval.py` `score_mission()` | 3.373.D: the card of one recorded mission or survey (`is_mission(meta)`: `source` is `mission`), beside the walk card, which it does not touch. Pure: `score_mission(meta, trace, robot, report=None, debrief=None)` takes the parsed files. `robot` is `[]` when `robot.jsonl` is missing but `sensors/scan.jsonl` exists (the robot server makes the first at the first refusal) and None when neither does. Completion from `outcome` (`FIND_COMPLETION`, `SURVEY_COMPLETION`; an out-of-time survey's is its `debrief.json` coverage; a cancel is 0 only for `CANCEL_BLAMES_ROBOT`, else not measured). Behavior is the weighted mean of the parts measured: `stuck` (explore's `escape` and `veto_stall`, `STUCK_RUN` steps in a row vetoed or fallen short, and, for a policy nav2 does not drive, the longest stretch with no executed FORWARD or REVERSE), `refusals` (distinct seconds holding a `SCORED_REFUSALS` row or a step the veto stopped; the brain's own veto writes only the step row, and a step row within `REFUSED_TWICE_S` of a refusal is that refusal; 3.373.I: a row with `halted` false, a twist the vet only slowed, is reported as `slowed` and not counted, and a record from before the flag counts every row; the seconds are shared over the mission's or `REFUSED_FLOOR_S`, whichever is more), `sighting` (the first step whose perception passed the gate, or explore's first `approach` goal) and `contacts` (explore's `felt` rows with `explore_felt` on). With `paused_s` above 0 the still stretch, a sighting's time and the refusals part are None: the record has the holds' total, not their times. A part the record lacks is None, listed in `not_measured`, and the others fill its weight. `score` is None with `not_scored` set (`unfinished`, `start-failed`, `cut`, `completion-not-measured`, `behavior-not-measured`). 3.373.I: `measures.interventions` is `meta.json`'s counts and `interventions_per_hour` their sum over `elapsed_s` less `paused_s` (None with no time, or with the tilt clears unknown, then `tilt_clears` in `not_measured`); reported, never scored. No model judge in it, and no stored file: `GET /recording/missions/{mission}/judges` computes it and returns it as `card` (3.373.E). No page shows it yet (3.373.G) |
| `control/stream_recorder.py` | 3.90 E: `StreamRecorder`, a thread in the brain that drains the teleop body's kept frames (`GET /teleop/frames?after=`) every 0.25 s and files each once a tick has decided on it or on a later frame of the same body's life (`MissionRunner.decided_past()`), or after the brain's hung-tick deadline (`tick_timeout_s` + 1 s), with the decision taken on it (`decision_for(seq, boot_id)`); past `MAX_PENDING_BYTES` (48 MB of waiting base64, ~60 s at 4 fps, ~30 s at 8) the oldest are filed. Frames are numbered by images written, which never goes back; `saved` and `frames_perceived` count rows actually appended. It starts one frame before the newest at the mission's start (the opening tick's frame), the probe read before the mission can move. A changed `boot_id` restarts its cursor. walk.jsonl rows are appended in batches of `ROW_BATCH` (25): on S3 an append rewrites the file. A failed append is never retried (an S3 append that raised may have landed; a retry would duplicate rows): its rows count as failed at once, and the walk is still finished, with `frames_failed` (images never stored) and `frames_without_rows` (images stored whose rows failed), whenever a frame was attempted. A recorder that ends on an error files the frames it holds as a normal end does. A lookup that raises costs one frame's decision, never the recorder. A brain killed between flushes leaves up to 24 images without rows (known limit). A brain that only proxies recordings refuses `record_walk` (`/health` `records_streams` false), and the twin says so before starting. Finishes the walk when the mission ends; `status.recording` is reported only for the mission it records. Writes through `recording_routes.store_frame()` / `finish_walk_meta()`, the routes' own bodies |
| `control/stream_recorder.py` `MissionRecorder` | 3.373.B: a mission or survey recorded like a walk, on every body, under `<brain.mission_record_dir>/<record_name(mission id)>/` on the brain's own disk (a `LocalWalkStore`, whatever `recording_backend` says; never in Git). The brain opens one per mission in `_open_mission_record()` before `runner.start()` (`open()` writes `meta.json` with `unfinished: true` and the `start` row) and starts its writer once the runner runs. `MissionRunner._record_step()` hands each decided step to `note_step(frame, row)`: the frame the tick itself decided on (`StepResult.frame`, the camera's own JPEG, never re-encoded; no second robot read) and its `step` row (tick, step, policy, action, executed, the `/action` reply as `detail`, reasoning, perception, tier, arrival, the scene less its pixels, pan and tilt; 3.373.I: `odometry`, the body's `distance_m` and `heading_deg` that `_guarded_vision()` read, `read: before_decision`, and `pose`, the world's `x_m`, `y_m`, `heading_deg`, `map_id` that the agent put on the frame, `read: after_action`; each null when the tick read none or the reading was unusable, and never a pose left on a frame seen again; 3.373.L: `inputs` and `inputs_after`, the next row). A row's `t` is when it was handed over, not when the writer reached it. Explore's new `events` follow as `explore` rows (each once, by identity); every cloud answer as a `cloud` row, and those that landed after the last decision in the `end` row. 3.373.I: `MissionRunner._note_intervention()` keeps each time a person stepped in (`runner.interventions`) and writes it as an `intervention` row whose `event` has `kind`: `dpad` (one hold: `by`, `at`, `held_s`, `refusals`, `resumed`), or the mission's end by a person, 3.99's own intervention with `at` and `reason`, `cancel` for `via: brain_stop` and `stop` for `via: robot_stop`. At the end the recorder adds a `tilt_clear` row for each one in the record's `robot.jsonl` (a local file, read on the writer thread) and writes `interventions`, a count for each of the four kinds, to the `end` row and `meta.json`: `tilt_clear` is null when the robot server wrote nothing into the record or the disk floor stopped the recording, and the field is null for a runner that keeps no list. The same two hold `via` (null unless canceled) and `cancel_reason` (`POST /mission/stop?reason=`); `meta.json` leaves a null field out. One daemon thread writes `frame-NNNN.jpg`, its `walk.jsonl` row (the walk row plus `trace_seq`) and its `trace.jsonl` row, appending in batches (25 rows or 1 s); it snapshots the world map and pose to `map-NNNN.json` in the record's sensors folder (a `map` row each) at the start, at every explore `goal_sent`, every 30 s and at the end, read on the writer thread, at most `MAX_MAPS` (500) and never below the floor. A row the writer cannot serialise or file is counted (`write_errors`) and the record goes on. When the mission loop's last tick has returned (`mission_loop`'s `finally` calls `stop()`, so a step a tick in flight notes after a Stop is kept; `grace_s`, the hung-tick deadline plus 1 s, is the fallback) it drains, writes the `end` row (outcome, end reason, ticks, elapsed, `tick_time_s`: the runner's n, p50, p90 and max tick time over its last 5,000 ticks, every tick (a hold's and a charge's included), also on `/mission/status`, recording on or off) and finishes `meta.json` (`unfinished: false`, `steps`, `frames`, `frames_failed`, `frames_without_rows`, `rows_dropped`, `steps_unrecorded`, `recording_stopped`, `maps`, `maps_read`, `maps_read_failed`, `maps_read_skipped`). The queue holds 256 steps; a full one drops the step and counts it, so the tick never waits on a disk. Free disk under `mission_record_floor_mb` (read every 2 s) stops the recording, never the mission. The directory is made absolute before it is used and recorded. A start that fails or is cancelled after `open()` calls `abandon()`: `start_failed` in `meta.json`, never a kill's `unfinished`. A record that cannot open is no refusal: `/mission/status` `record` says why (`{"off": ...}`), else its counters and `dir`. `meta.json` also holds `kind`, job, target, policy, `body` (`sim:<map>`, the robot's mode, or `in-process:<class>`), `identity` (version, `git_revision`, `dirty`), `brain_config` as loaded (any key naming a secret, password, token, API key or credential reads `(set)`), `time_limit_s`, 3.373.L's `room_hint` and `explore_ask` (this mission's own) and `robot_health_at_start` (the robot's `/health`, its safety thresholds included). |
| `control/stream_recorder.py` `TickReads` | 3.373.L: what the policy itself read, for the `step` row. `MissionRunner._begin_reads()` installs it at the first tick with a recorder (never without one: an unrecorded mission's calls pass through nothing) around the calls the agent already makes: the gate's `get_scan`, `get_depth_grid`, `get_odometry` and `get_wheel_state`, the agent's world (`_ReadWorld`, so the shared world is untouched), the safety controller's `forward_clearance` and `reverse_clearance`, the gated navigator's `get_goal`, the agent's `clock`, and `ExploreAgent._hits()`, which says when it reads the frame's detections. It makes no request. `inputs` holds the reads before the choice was committed (`set_goal`, `check_and_execute`, or explore's `_choose()` returning), `inputs_after` the rest; each field is a list in the order read: `pose`, `map`, `goal` (`state`, `x_m`, `y_m`, `vetoed`, `held`), `detections` (one list a tick), `scan` and `tier_scan` (`t`, the brain's wall clock at the read; `a0`, `da`, `r`), `clearance` (`way`, `cm`, `source`; a null source is a failed read, or a reply that was not a pair, 3.373.M), `grid` (`pan_deg`, `drop`, and `floor` when explore marks hazards from it), `odometry`, `wheels`, `clock`. An absent field was not read; a null was asked for and not received (the call raised or said unusable). Kept: only reads on the tick's own thread, between `begin()` and `take()`; a reading inside another is the outer one's, and the vision call's own are left out (its result is the row's `scene`). It never raises into the mission; a failed install is logged once and the rows have neither field. A `map` is the file's name: the writer files a map as it was read, `read-NNNN.json` in the sensors folder, only when it differs from the last one filed, with `cells` as `cells_z` (signed bytes, zlib, base64; `unpack_map()` undoes it), at most `MAX_READ_MAPS` (2,000); one not filed is `{"not_filed": "cap" \| "disk_floor" \| "error"}`. A new read added to a policy that goes round these calls is not on the row: put it through one of them |
| `control/mission_replay.py` | 3.373.F: a mission record's `step` rows played again through the policy's own code, in order. `load_record(dir)` reads the record; `Replay(record).run()` builds the mission from `meta.json`'s `brain_config` with `brain_server._tiered_vision_fn()` and `MissionRunner`, and calls `agent.step()` once per row (not `tick()`: the runner's budgets and back-off are not replayed). The body, world, nav2, perception, local model and the tier's worker are stand-ins over the record. `Inputs.of()` is the fixed list of fields the policy may see; the recorded reply reaches it only after it has chosen, through `ReplaySafety` and, for a goal or a hazard post, `ReplayNavigator`, and `recorded_choice()` is read after the last step. A local answer lands on the row it landed on (`HeldQuestions`). A question for the cloud is refused, never asked. A reading is the nearest in time to the step's start; `--strict` takes none from after it (with none before, the input is named), to show how far a score leans on that. A record with 3.373.L's `inputs` is answered from them first: `ReplayReads` sits where `TickReads` sat and gives each read the next recorded value (the last again, and named missing, when the policy reads more often), nav2's reply about the mission's own goal at the replay's own goal's place, and explore's hazard post taken or refused as the row's own events say (`ReplayNavigator.set_hazards`: on a tick with two posts, the `felt` events before the refusal say which one); an older record is played as before. A stand-in for an input the record lacks names it (`Stage.need`), and such a step never counts as reproduced. `summarize()` and `c4()` count by the rules in `3.373-mission-recording.md`, "3.373.F". A cloud answer never given, or an absent local model, stays named on every later step. Refuses (`Unsupported`) a record whose frames are not the simulator's, a drill, one with no step, one whose goals a person picked (`explore_ask`), one where only some steps hold `inputs`, or one with a setting in `UNSUPPORTED`; the CLI lists a refused or unreadable record under `refused`, exits 1, and C4 is then not met. CLI: `python -m control.mission_replay RECORDS [--revision R] [--strict] [--out counts.json] [--write DIR]`; a path inside a record is refused. For a record's own revision, run the file with `python -P` and PYTHONPATH at a `git archive` of it. A tool run by hand: no server imports it. C4 is failed (on C1's records, and again on new ones because a kill cut one survey), and on the new records' finds tiered and explore each reproduced every step alone: trust it only for simulator records of those two policies, made against the stand-in local model. `evaluations/mission-record-3373/f2_live.py` runs C4's 25 missions, one lock hold each, and `f2_score.py` scores them: the rule, strict, the old stand-ins, the no-peeking test, each record's own revision. A mission `f2_live.py` began that left no row was killed: it gets a row that says `cut` and is never started again (`<out>.begun` names what began) |
| `control/mission_replay_other.py` | 3.373.F part 2: a mission record's `step` rows put to ANOTHER policy (tiered to an explore find, explore to a tiered one). At each row the other policy is put down there as a new mission for the same target and commits its first choice: `translate(record, i, policy)` makes the row a one-step record holding only what it gives that policy (never the recorded choice, reply or goals), and `OtherReplay`, a `mission_replay.Replay`, plays it. **To call it:** `python -m control.mission_replay_other RECORD --policy tiered\|explore [--out counts.json] [--write DIR]`, where RECORD is one record or a directory of them (then its own policy's finds and the surveys are passed over). `--write` puts `replay-<policy>.json` under `DIR/<record name>/`; a path inside a record is refused. In code: `replay_other(mission_replay.load_record(dir), policy)`, then `summarize([...])`. Each step of the result has `recorded` and `recorded_kind`, `other` and `other_kind` (`to the target`, `search`, `other move`, `stop`), `in_view`, `missing` and `answered`. Show and count only `answered` steps: with a name in `missing` the choice leans on a stand-in. `first_difference` is the tick past which the record cannot say what the policy would have done had it run the mission. `--held` counts what is held and shows no choice. A tiered row without the map and pose read at the step is held for explore only where the recorder's snapshot was read from the same place. Exit 1 when a record is refused (`Unsupported`: its own policy, a survey, a record from before 3.373.L, a detector that is not the simulator's, `tier_async_cloud` off, and all that `mission_replay` refuses) or none was replayed. Calls no model, opens no robot, writes nothing in a record; run by hand, no server imports it. What its answers may be used for is `3.373-mission-recording.md`, "3.373.F part 2" |
| `robot/server.py` `MissionFiles` | 3.373.B: what only the robot server sees, in the same record: every refusal (`refuse()`, any driver) to `robot.jsonl` (`t_mono_s`, `wall`, `mission`, `reason`, `driver`, `detail`, and 3.373.I's `halted`: false when the vet only slowed a twist or let its turn through), a person's tilt clear to the same file (3.373.I: `kind: tilt_clear`, `driver`, `held_s` since the trip, null when that time is unknown, no `reason`; nothing about the row can fail the clear, which has already taken; a full queue gives it the oldest refusal's place, and the 100 MB cap does not apply to it), and `robot.get_scan()` at 2 Hz to `sensors/scan.jsonl` (`mono`, `wall`, `usable`, `a0`, `da`, `r` to the millimetre, `capture_unix`). Written only into a record whose directory the brain has made and whose `meta.json` is not yet finished (a close that never came writes no more), found from this server's open mission (`state["mission"]`'s `trace`, its Start's `x-mission-id`; never a request's header, which the brain keeps sending after its mission ended) by `mission_record_name()`, the brain's `record_name()` rule (`tests/test_mission_record_3373.py` pins the two); so a mission with `record: false`, a brain with recording off and a brain on another machine leave none. A refusal outside any record goes to `_none/robot.jsonl`, capped at 5 MB. Nothing is written below `mission_record_floor_mb` of free disk, and one record's `robot.jsonl` or scan file stops at 100 MB (a brain killed mid-mission leaves the robot's mission open). An open mission with no record directory for 10 s is logged once. The directory is looked up on the writer thread, never the request's. One daemon thread, started by the first mission opened or refusal and ended by the lifespan's shutdown (`close()`); a full queue (512) drops and counts. The directory: `MISSION_RECORD_DIR`, else the config's `brain.mission_record_dir`; `MISSION_RECORD` or the brain block's `mission_record` turns it off, read by `record_switch()`: on, off, true, false, 1, 0, the words `brain_config` accepts. |
| `tools/rover/mission_collect.py`, `tools/rover/mission_board.py` | 3.373.C: mission records off the board, from the desktop. `Source` runs `mission_board.py` (standard library, sent whole over `tools/jetson/board_lock.py`'s ssh, or run here for `--source DIR`) with one JSON argument: `list`, `pull` (a tar stream ended by a manifest of sizes and SHA-256), `hashes`, `delete`. `file_record()` puts the files in `S3Records` (`missions/<id>/...` in the walks bucket, on `S3WalkStore`'s client; each PUT carries its MD5) or `DirRecords`, lists the store again, and only then writes `collected.json` (`format`, `state`, `unfinished`, `why`, `files`, `bytes`, `verified_at`, `notes`, and `record` and `extra`: path to `[size, sha256, md5]`). `is_whole()`: `collected.json` is there and the listing matches it. `refuse_less()`: a store that holds a larger or an extra record file is never written to; of the added parts (`logs/`, `what-i-saw/`) the fuller copy stays. The Lab's results (`LAB`: `eval.json`, `judge-*.json`, `replay-*.json`) are never sent; a record that holds one is not pruned. `state_of()`: `finished`, `start_failed` and `cut` may be taken; `running` and `settling` are left alone. `up_to_date()` also compares the report and the logs beside the record, and reads a record again until 900 s after its end, so a late part is sent. On the board every call but `list` checks the lock's owner line for this session's token. `prune()` is the retention: never an unfinished record |
| `control/walk_replay.py` | `replay_walk(entries, frame_bytes_for, target_object, post_navigate, model_id, prompt_variant, max_workers, deadline)` (`deadline`: no frame is sent after it, 3.76 F3), which returns entries in `walk.jsonl` shape plus a per-frame diff |
| `control/label_assist.py` | CLI and functions: `propose()` (OWLv2 crops + CLIP), `propose_cloud()` (a Bedrock VLM), `assert_absent()` (walk-level negative). Writes `labels.candidate.json`; only `assert_absent()` produces a `labels.json` document. `propose_cloud()` retries only the call; a reply that came back and cannot be read is an error at once, and every reply's tokens count in `usage` (3.76 F9). |
| `control/brain_server.py` | Mounts the same write routes locally, with `allow_recording` read per request and `_proxy_recording()` forwarding `/recording/*` to `recording_proxy_url`. `/health` publishes `recording_allowed`. |
| `service/lambda/walks_handler.py` | `Mangum(create_app(...))`, built at module level, then `_assert_configured()`. With `RECORDING_BACKEND=s3` and no `RECORDING_BUCKET`, the import fails first inside `create_app()`: `walk_store_from_config()` constructs `S3WalkStore("")`, which raises `WalkStoreError: S3WalkStore needs a bucket name.`, so `_assert_configured()`'s own `RuntimeError` never runs (checked 2026-10-02 by a dry import with `mangum` stubbed). Either way the function refuses to start. With `RECORDING_BACKEND` unset it starts on the `local` backend and writes to its ephemeral disk (Known gaps). The template sets `s3`. |
| `cloudformation/recordings-s3.yaml` | The bucket and its `RecordingsAccessPolicy`. Exports `<stack>-BucketName`, `-BucketArn`, `-AccessPolicyArn`. |
| `cloudformation/serverless.yaml` | `WalksFunction`, `WalksRole` (the imported access policy plus `bedrock:InvokeModel` on the inference-profile and foundation-model ARNs, as `VisionRole`; Y19 S4), routes `ANY /recording/{proxy+}`, `GET /stats`, `ANY /metrics/{proxy+}` |

Readers owned by other domains: `control/perception_eval.py`
(perception), `sim/replay_robot.py` (playback as a robot),
`tests/demo_replay_mission.py` and `tests/manual_replay_navigate.py`.
`control/metrics_routes.py` and `control/metrics_client.py` (operations)
store one row per mission in the same `WalkStore`, under containers named
`metrics-YYYY-MM-DD`.

## Interfaces

**Write routes** (on the brain under its `ROUTE_PREFIX`, and on the walks
service; secret-gated):

| Route | Request | 200 response | Errors |
|---|---|---|---|
| `POST /recording/frame` | `walk`, `seq` (0-9999), `image_base64`, `media_type` (default `image/jpeg`), `navigate` (dict or null), `teleop_seq` (int or null) | `saved` (`frame-NNNN.jpg`), `walk`, `frames`, `dir` (path or `s3://` URI) | 400 bad name, seq or base64; 403 recording disabled with no proxy; 409 at 500 frames; 413 frame over 4 MiB; 502 proxy unreachable (brain only) |
| `POST /recording/finish` | `walk`, `model_id`, `target_object`, `capture_width`, `capture_height` | `walk`, `meta` | 400; 403; 404 no such walk |

**Review routes** (walks service; all secret-gated except the two health
routes and the page routes):

| Route | Does |
|---|---|
| `GET /health`, `GET /recording/health` | `status`, `recording_dir`, `recording_dir_exists`, `env_label`. Two paths because API Gateway sends `/health` to the vision function. |
| `GET /recording/walks` | Per walk: `frames`, `bytes`, `label`, `model_id`, `finished`, `recorded_at`, `eval` summary, `replays` summaries |
| `GET /recording/walks/{walk}` | `frames[]`, `entries` (`walk.jsonl` parsed), `label`, `model_id`, `meta`, `eval` |
| `GET /recording/walks/{walk}/frames/{file}` | Image bytes. `file` must match `frame-\d{4}\.(jpg\|png\|webp)`. |
| `GET /recording/walks/{walk}/download` | Zip. 307 to a presigned URL on S3, streamed inline locally. With `?link=1` the S3 answer is `{"url": ...}` instead (3.76 N2: the console's `fetch()` carries the secret header, and the 307 turned it into a cross-origin CORS request the bucket refuses). |
| `PUT /recording/walks/{walk}/tag` | `{label}` in `good`, `bad`, `training-ready`; empty or null clears it. 400 otherwise. |
| `PUT /recording/walks/{walk}/meta` | Merges `model_id`, `target_object`, `note` into `meta.json` |
| `POST /recording/walks/{walk}/evaluate?judge=true` | Recomputes and overwrites `eval.json` (manual) |
| `GET /recording/walks/{walk}/evaluation` | `eval.json` if its `schema` is current, else computes it (with the judge, when enabled) and stores it. This lazy read is the ONLY automatic scoring path: `POST /recording/finish` writes `meta.json` and never scores. `GET /recording/walks` only reads an existing `eval.json`, and marks one whose `schema` is not current, or that was scored before frames were deleted (`frames_deleted`, 3.76 F4), `stale: true` with a `stale_reason` (`older scorer` / `older judge` / `frames deleted`) (3.64; `older judge` since 3.382: a score whose `judge.model_id` is not today's `JUDGE_MODEL_ID`, so its `sensible_rate` came from another model; a metrics-only score never is); the console shows it as "old scorer" or "frames deleted" and never re-scores it by itself (that can be a paid judge run). The console calls this route only after a person's Score them and its confirm (3.132 Stage 4; it used to on every page load), for FINISHED walks only (`pendingWalks()` in `control/admin.js` filters `w.finished && !w.eval`, and skips a failed score, one running or one queued), one at a time; an unfinished walk (no `meta.json`) is scored only by the Evaluate button (`POST .../evaluate`), after its confirm. Any other client that GETs this route on an unfinished walk does score it. |
| `POST /recording/walks/{walk}/replay` | `{model_id, prompt_variant}`, synchronous. Each frame goes to `/navigate` through `post_navigate()`. No `/navigate` attempt and no collision call starts later than `REPLAY_DEADLINE_S` after the replay began, or with under 5 s left; a frame not sent counts as an error (`not sent: the replay's deadline passed`), so a replay against a slow service ends with a stored `unusable` record before the walks Lambda's 900 s (3.76 F3). `post_navigate()` always sends `media_type: image/jpeg` (even for a `.png` or `.webp` frame) and never sends `searched_rooms` (Known gaps). 503 only when no vision URL is configured (checked before any frame). Otherwise per-frame failures are swallowed by `replay_walk()`, counted in `errors` and described in `diff[].error`; below `REPLAY_MIN_COVERAGE` the sidecar is stored with `verdict: unusable`, `score: null`, flag `incomplete`, and the route returns **200** with that record. A vision service that is entirely down therefore yields a 200 `unusable` replay, not a 503. **An unusable replay never replaces a scored one** (3.64): the scored sidecar is kept -- an older scorer's too, since its per-frame answers can be re-scored; every response marks one of another `schema` `stale: true` (computed, never stored) -- gains `last_unusable{replayed_at, coverage, frames, errors}`, and is what the route returns. The console snapshots the stored record's stamp (`replayed_at` and `last_unusable.replayed_at`) before the POST and, when the response is lost (API Gateway gives up at 30 s; the function runs up to 900 s), polls `.../replays` every 10 s for up to 900 s for a record whose stamp differs -- only when no response came back or the gateway answered a bare 502/503/504; a refusal the server answered is shown at once. |
| `GET /recording/walks/{walk}/replays` | Every stored `replay-*.json` |
| `GET /recording/models` | Relays the vision service's `/navigate/models`. An empty list (never an error) when unreachable. |
| `GET /recording/summary` | Per (model, prompt, source, `basis`) rows over scored walks and replays -- a judged and a metrics-only score are two formulas, never one mean (3.76 F2); the console labels a recorded metrics-only row "no judge": `mean_score`, `median_score`, `best`, `worst`, `reach_rate`, `collisions`, `flags`, `median_frames`. Rows with collisions sort last. Anything with a null or missing score is skipped, which includes `unusable` replays and every metrics container (no `eval.json`, no replays), and so is any `eval.json` or replay whose `schema` is not current (3.64) or that predates a frame delete, and any score missing a part (3.76 F1): flagged `judge-incomplete` (the judge answered for no frame) or `collisions-unchecked` (the collision check raised or failed on a frame), or a stored card whose `judge` shows the same without the flag. A score whose collision check found a hit is kept whatever else failed: it is capped, and a model that hit something must stay visible. |
| `GET /stats` | `walks`, `frames`, `bytes` |
| `DELETE /recording/walks/{walk}` and `.../frames/{file}` | Deletes. A frame delete, if the manifest lists the frame, first adds the file to `frames_deleted` on `eval.json` and every replay, which makes them stale (3.76 F4); then rewrites `walk.jsonl` without that frame's row (a line it cannot parse is kept); then deletes the image. In that order a retry after any partial failure still finds the frame listed and marks again, or finds the marks made, and a failure never leaves a listed frame with no image. An image the manifest never listed was in no score and marks nothing. The reply's `marked` says whether the stored scores carry this frame, and the console follows it, keeping an already-stale score's own reason. Known limits (no lock spans a delete): a score stored while the marking pass runs, or a frame appended to the manifest during the delete (deleting from a walk still recording or being scored), can miss the mark or the row; a delete that fails after marking and is never retried leaves the scores marked for a frame still there. A score or replay that read the manifest before the delete and is stored after it gets the same mark (`_persist()`); one that finishes after its WALK was deleted is not stored, so it cannot bring the walk back (3.76 F5). Those two checks only read: a store that cannot answer them (S3 throttling) skips the check and stores the paid result anyway. Known limits: a frame delete landing between `_persist()`'s read and its write loses that one mark; a walk or frame deleted during the run while those checks fail is not seen (the walk comes back holding one sidecar, or the score reads current). `_require_walk()` answers 404 for a `metrics-` container and 400 for a name the store refuses (`a..b`, 3.76 F7). |
| `GET /recording/walks/{walk}/estimate?action=score\|replay&model_id=` | 3.132 Stage 4, free: what a score or a replay would spend, read from the walk's log. `{calls, navigate_calls, judge_calls, judge_enabled, upper_bound, model_id, judge_model_id, tokens_per_call, usd}`. A score's calls are exact by `_evaluate`'s rules (the frames `judge_walk` samples, plus one collision check per FORWARD with an image, capped); 0 with the judge off. A replay's are its decided frames with an image, plus at most the collision cap (`upper_bound`). Retries are not counted. `usd` is null when a part that makes calls has no price. 422 for another action, 404 for an unknown walk |
| `GET /recording/evaluations` | 3.330: `{objects: [{key, folder, name, size, modified, kind}], truncated, location}` (S3 adds `deadline_hit`, 3.395); `kind` is `video`, `image`, `page`, `text` or `file`. A built `JSONResponse` (3.87). 503 when the shelf cannot answer. |
| `GET /recording/evaluations/url?key=` | 3.330: `{url, expires_in: 900}`. S3: a presigned GET. Local: `/recording/evaluations/file?key=...&t=<expiry>.<hmac>`, the token an HMAC-SHA256 of `key|expiry` under `APP_SHARED_SECRET` (empty without one), because a `<video>` or a new tab cannot send `x-app-secret`. 400 for a key `check_key()` refuses. |
| `GET /recording/evaluations/file?key=&t=` | 3.330, the local backend only (404 on S3): the object's bytes, admitted by a valid unexpired token for that key or by `x-app-secret`. Every object carries `Content-Security-Policy: sandbox allow-scripts` and `nosniff`, so an HTML replay or an SVG opened as a document runs in an opaque origin and cannot read the console's stored secret; the path must resolve inside the shelf (a symlinked folder cannot reach out); an unlisted type is an attachment. |
| `GET /admin`, `/metrics`, `/lab` and the console's files | The Lab console (local runs; deployed copies come from S3), all `no-cache` |

**The walk layout** (identical on both backends; `<root>` is a directory
or the `recordings/` key prefix):

| File | Writer | Shape |
|---|---|---|
| `frame-NNNN.jpg` (`.png`, `.webp`) | write route | the bytes the cloud was sent |
| `walk.jsonl` | write route, one line per frame; or (3.90 E) the brain's stream recorder | `seq`, `file`, `media_type`, `navigate` (the live `/navigate` reply, or under Drive via brain the twin's reshaped mission status with `_missionStatus`), `teleop_seq`. A stream walk (`control/stream_recorder.py`, `record_walk` on `/mission/start`) files EVERY frame the teleop body received, with `perceived` (true: `navigate` is the decision taken on that frame, `_missionStatus.last_frame_seq` = `teleop_seq`; false: `navigate` null) and `captured_at`. Its `meta.json` adds `source: "stream"`, `frames_perceived` (rows appended for perceived frames), `frames_lost` (fell out of the robot's 16-frame buffer), `frames_over_cap`, `frames_failed` (images never stored), `frames_without_rows` (images stored whose rows failed; `frames` counts them, walk.jsonl does not), `frames_lookup_failed` (decision unreadable, filed unperceived), `capture`, `policy`, `frame_vote`. Cap `MAX_STREAM_FRAMES` 5,000 (a phone-posted walk keeps 500). `walk_eval` (`decided_entries()`) and `walk_replay` use only rows not `perceived: false`. 3.91 A: a perceived row's `navigate.cloud_answers` lists each tiered cloud answer taken when that frame's decision was filed (landed since the last filed decision), once: `trigger`, `asked_seq` (the robot seq it was asked on; it may be an earlier frame), `verdict`, `via_local_tier` (asked because the local tier was absent), `action` (the action the brain acts on, the scene's `safest_direction`: an unknown or missing reply action reads STOP) and `reply`, the scene's whole `_navigate` made safe to store (strings to 500 characters and 4,000 together, 16 items a level with `reply_action`, `model_id`, `target_visible`, `target_reached`, `target_direction` and `reasoning` first (`_REPLY_FIRST`, `brain/tiered.py`), three levels, non-finite numbers null, numpy scalars by value; `action` and `reply` are null for a scene with no `safest_direction` or `_navigate`): `reply_action` (what the reply said; null if it sent null, absent if it sent none), `model_id`, `target_visible`, `target_direction` (`to_scene` fills `not_visible` when the reply omits it), `target_reached`, `obstacle_ahead`, `room_guess`, `distance_estimate`, `reasoning`, `usage` (3.359: `{input_tokens, output_tokens}` when the service reported them); a failed call is `{trigger, asked_seq, error, status}` (the exception's type and an HTTP status if it has one; never its text, which can quote the endpoint). A frame decided on again takes none (the recorder may have filed it); they wait for the next new frame. Answers that landed after the last decision -- including a call that landed but that no frame collected, noted and not applied -- are in `meta.json` `cloud_answers_after_last_frame`. At most 64 answers wait to be filed (`CLOUD_ANSWERS_KEPT`); the oldest past that are dropped and counted in `tier.stats.cloud_answers_dropped`. A `reply` carries `unparsed: true` when the service could not parse the model's reply (3.91.C), and `obstacle_ahead` null when the prompt variant did not ask for it. Not recorded: the arrival confirmation; an answer landing after the mission's end was taken (a Stop during a synchronous call); the leftovers of a recording stopped before its mission |
| `meta.json` | finish route; meta route | `finished_at`, `frames`, `model_id`, `target_object`, `capture{width,height}`, `note` |
| `tags.json` | tag route | `{label}` |
| `eval.json` | scorer | `schema`, `walk`, `model_id`, `target_object`, `score`, `score_uncapped`, `verdict`, `flags` (may carry `judge-incomplete`, `collisions-unchecked`), `basis`, `components`, `metrics`, `judge`, `collisions` (with `failed`); `frames_deleted` once a frame it counted is deleted |
| `replay-<model>[__<prompt>].json` | replay | the scorer's fields plus `prompt_variant`, `replayed_at`, `frames` (attempted), `coverage`, `agreement`, `errors`, `diff`; `last_unusable` on a scored replay a later attempt failed to replace. The walk list's summary of it carries `stale` when its `schema` is not current |
| `labels.json` | a person (or `assert_absent()`) | `walk`, `description`, `target_visible_labels{file: bool}`, `adjudicated[]`, `proposed_by`, `note` |
| `labels.candidate.json` | `label_assist` | as `labels.json`, plus `candidate_scores`, `review_bands{visible,review,absent}`, `candidate_seen` and `usage{input_tokens,output_tokens}` (from `propose_cloud()`); `adjudicated` is always empty |

The twin builds walk names in `newWalkName()` as
`<target>[-<model tag>][-<prompt tag>]-YYYYMMDD-HHMMSS`. The target is
lower-cased, non-alphanumerics become `-`, and it is cut at 24 characters; the model and prompt tags are cut at 20 each, the head is cut so the name stays within 64 characters (`WALK_NAME_MAX`) with the timestamp whole, and a target starting `metrics` is prefixed `walk-` (3.76 F6).
The model tag is present only when a model was picked in the twin, and is
the id with its region and provider prefixes, `claude-`, and any date or
version suffix removed (`opus-4-5`, `fable-5-1`, `gpt-6-astra`). The prompt
tag is present only for a non-`default` wording. Walks without a model tag
exist in the corpus (`blue-bottle-20260907-142454`). The brain takes at most
64 characters (`WALK_NAME`, `control/recording_routes.py`), so the twin cuts
the joined target, model and prompt tags to fit (the prompt tag goes first)
and keeps the timestamp whole (3.76; the parts alone can reach 82). A
mission start with `record_walk` refuses a name that already exists
(`brain_server.py`); a walk with no stored frame does not exist on S3, so
that check covers only walks that already have one. A target starting `metrics` is named
`walk-metrics...`, since the brain refuses a walk named like a metrics day
(3.76 F6). The walks service
parses `recorded_at` from the timestamp, not from mtime, and, when
`meta.json` has no `target_object`, recovers the target from the name in
`_walk_target()`: it strips the timestamp, then a prompt tag matching only
`default` or `next-step*`, then a model tag starting with only `nova`,
`claude`, `haiku`, `sonnet`, `opus`, `qwen`, `llama` or `pixtral`. Any
other tag stays in the recovered target (Known gaps).

### A mission's judges (3.373.E)

`control/mission_judge_routes.py`, `register_mission_judge_routes()`, mounted
by `control/admin_server.py` behind the walks secret. The gateway's
`ANY /recording/{proxy+}` and CloudFront's `/recording/*` carry its routes.
The opinions are pure functions in `control/walk_eval.py`: `judge_steps()`
(the sample), `mission_judge_prompt()`, `judge_step()` (one paid call),
`mission_judge_record()` (one model's score) and `judge_agreement()`.
`score_mission()` and the walk card do not read any of it.

| Route | Does |
|---|---|
| `GET /recording/missions/{mission}/judges` | Free. `{mission, card, steps, judge_enabled, choices, judges[], agreement[]}`. `card` is `score_mission()` over the record as it is. A judge with another prompt version or other steps than today's sample is `stale`. 404 for a name with no `meta.json` whose `source` is `mission`, 400 for one the store refuses. |
| `GET .../judges/estimate?model_id=&model_id=` | Free. `{steps, calls, estimates[]}`, one row per model in the walk estimate's shape, so `Lab.costLines()` and `Lab.confirm()` serve both. 0 calls with the judge off. |
| `POST .../judges` `{model_ids, calls}` | Paid. `calls` is the number the person confirmed: 409 when the server counts another. 422 for a model not in `choices`, 409 with the judge off, with no step to judge, or while this process is judging the same mission with the same model, 503 with "No model was asked" when the record, a frame or the client cannot be had; none of these asks a model. Answers as the GET does, after the calls. |

* **The store.** `mission_store()`: `brain.mission_record_dir` on a local
  store, the prefix `missions/` in the walks' bucket on S3.
* **The file.** `judge-<model>.json`, one per model: `version`, `model_id`,
  `judged_at`, `asked`, `answered`, `sensible`, `score`, `verdict`,
  `sample[]` (`trace.jsonl` `seq`), `steps[{seq, file, action, sensible,
  better_action, why}]` or `error` in place of an opinion, `usage`. `score`
  is null unless every asked step was answered. An incomplete answer never
  replaces a complete one, even one to older steps: it is noted there as
  `last_incomplete`. A record deleted while it was judged gets no file, and
  the reply says `not_stored`.
* **Which steps.** `JUDGE_SAMPLE_FRAMES` of the `step` rows with a stored
  frame, evenly spaced, `WAIT` left out while there is any other choice.
  Asking about a mission that is still being recorded judges the steps it had
  then, and the file is `stale` once more arrive.
* **The models offered** are `admin_prices.judge_choices()`: the
  `navigate_choices` of `config/models.json` with a price there. Each client
  goes to its model's pinned region (`bedrock.regions`).
* **The cost named** prices every call at `MISSION_JUDGE_IN_TOKENS` (2,400: a
  1280x720 frame and the longest prompt) and `JUDGE_OUT_TOKENS` (600, the
  cap), so it is a ceiling for frames up to that size.
* **Retries.** botocore's own are off (`total_max_attempts` 1), because it
  retries a read timeout that may have been billed. `_ask()` retries only
  `UNBILLED` refusals, `ATTEMPTS` (4) in all, 1, 2 and 4 s apart plus up to
  0.5 s. No call starts later than `DEADLINE_S` (240) after the first, and
  one in flight ends within `READ_TIMEOUT_S` (90). `WORKERS` (8) calls run at
  once over all the models. An error is stored by its code, never its
  message, which can hold the account id.
* **The card.** `Lab.missionJudges(element, missionId)` in `control/lab.js`
  draws the no-model score, one row per model, a line per pair for the
  agreement, and the pick. No page calls it yet (3.373.G). When the answer is
  lost (the gateway gives up at 30 s) it reads the stored files every 10 s
  for up to 6 minutes and does not ask again.
* **Tests.** `tests/test_mission_judge_3373.py` (fakes, no paid call) and the
  3.373.E half of `tests/test_ui_lab.py`.
* **Known limits.** The guard against judging the same mission twice at once
  is per process, so two Lambda instances could both ask. A reply lost in a
  timeout may have been billed and is in no `usage`. GPT-6 Astra's `usage`
  may leave its image tokens out (3.80.Q). The deployed walks service sets no
  `WALK_JUDGE_ENABLED`, so there the judge is off.

## Parameters and configuration

| Key or constant | Default | Unit | Read in | Why |
|---|---|---|---|---|
| `brain.recording_backend` / `RECORDING_BACKEND` | `local` | `local` or `s3` | `walk_store_from_config()`, `brain_config.py` | A checkout with no AWS still records. The Lambda sets `s3`. |
| `brain.recording_dir` | `recordings` | path | same | Relative to the repo root; gitignored |
| `brain.recording_bucket` / `RECORDING_BUCKET` | empty | name | same | From the recordings stack's `BucketName` export |
| `brain.recording_prefix` / `RECORDING_PREFIX` | `recordings` | key prefix | same | |
| `brain.allow_recording` / `ALLOW_RECORDING` | `true` | bool | brain, per request | Turn off on any internet-reachable brain that should not take writes |
| `brain.recording_proxy_url` / `RECORDING_PROXY_URL`, `brain.recording_proxy_secret` / `RECORDING_PROXY_SECRET`, `brain.recording_proxy_timeout_s` | empty, empty, 10.0 | URL, secret, s | `brain_config.py`, `brain_server.py` | Forward writes to a peer that owns storage. The timeout has NO environment override; change it in `config/robot.yaml`. |
| `brain.vision_url` / `VISION_URL` | empty | URL | `admin_server.py` | Replay and `/recording/models`. Empty makes replay answer 503. |
| `brain.replay_timeout_s` | 60.0 | s | `_replay()`, passed to `post_navigate` | The mission's 20 s cost one 22-frame replay 21 frames to read timeouts |
| `VISION_SHARED_SECRET` (else `APP_SHARED_SECRET`) | unset | string | `post_navigate`, `/recording/models` | The vision service's own secret. The fallback is the walks service's OWN secret, which the vision service rejects unless the two happen to match. `cloudformation/serverless.yaml` sets this on `WalksFunction` from `VisionSharedSecret` when that is non-empty, and `VISION_URL` from `ReplayVisionUrl` when that is non-empty (Known gaps). |
| `APP_SHARED_SECRET` | unset | string | `admin_server.require_secret` | The walks service's secret, deliberately not the brain's. Template: `WalksSharedSecret`. Constant-time compare (3.267 item 2); unset or empty: the gate is inert, and the service refuses to start in Lambda or on a non-loopback bind (3.417); blank (whitespace only): every gated route is a 401, and the same refusal applies. Required by the template since 3.417 (no default, never blank). |
| `WALK_JUDGE_ENABLED` | off | bool | `admin_server.py` | The judge and the collision check run only when on |
| `BEDROCK_JUDGE_MODEL_ID` | `us.anthropic.claude-opus-5-5` (`config/models.json` `bedrock.routes.judge`, Y17; Opus 4.5 until 3.382) | id | same | The user's choice, 2026-12-15, with Opus 4.5 LEGACY on Bedrock. 3.382: 20 real judge calls at effort low and 600, none cut, all valid JSON, `sensible` the same as the 12 that parsed at 200 |
| `JUDGE_SAMPLE_FRAMES` / `COLLISION_MAX_CHECKS` | 8 / 12 | frames | same; both env-overridable (set but empty is unset, 3.273; it crashed the import) | Bound the paid calls per walk |
| `NAVIGATE_ATTEMPTS` | 4 | tries | `post_navigate` | Backoff `0.6 * 2**n + U(0, 0.4)` s. Retries 429, 5xx and transport errors; other 4xx fail at once. At 8 workers Bedrock throttled 10 of 22 frames. |
| `REPLAY_DEADLINE_S` | 600 | s | `admin_server.py` (env-overridable; empty is unset, 3.273), `_replay()` | No call starts after it; the slowest in flight (a collision call, 90 s x 3) ends by 870 s, inside the walks Lambda's 900 s (3.76 F3) |
| `REPLAY_MIN_COVERAGE` | 0.8 | fraction | `admin_server.py` (module constant, env-overridable; empty is unset, 3.273), used in `_replay()` | Below this a replay is stored as `verdict: unusable`, `score: null`, flag `incomplete` |
| `walk_replay.DEFAULT_WORKERS` | 6 | threads | `replay_walk()` | Throughput against Bedrock throttling. 150 frames once lost were all read timeouts, now retried. |
| `WALK_NAME` | `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` | | routes and walks service (copied) | The naming contract |
| `SAFE_NAME` | the same, up to 128 chars | | `walk_store.py` | Intersection of a safe directory name and a safe key segment |
| `S3_CONNECT_TIMEOUT_S` / `S3_READ_TIMEOUT_S` / `S3_MAX_ATTEMPTS` | 3 / 10 / 3 | s / s / tries | `walk_store.s3_client_config()` | 3.380.M. The read timeout is the wait for the next bytes, so a large file still streams. Tries in all, the first included (botocore's `total_max_attempts`). Worst case one call about 45 s, so a fleet-list read left on its thread ends; botocore's defaults allow about ten minutes |
| `brain.mission_record` / `MISSION_RECORD` | `on` | on, off, true, false, 1, 0 | `brain_config.py`, `_open_mission_record()`, `robot/server.py` | 3.373 (decided with the user 2026-12-10): every mission and survey recorded. A start's `record: false` turns it off for that mission; a start with `record_walk` is recorded as that walk instead. |
| `brain.mission_record_dir` / `MISSION_RECORD_DIR` | `recordings/missions` | path | both servers | Gitignored; the suite points it at a temporary directory |
| `brain.mission_record_floor_mb` | 1024 | MB free | `MissionRecorder._check_floor()` | Set from C2 (2026-12-21): 1.29 to 1.36 MB a minute on the board, so 1024 MB keeps over 12 hours of recording in reserve |
| `MISSION_QUEUE` / `MISSION_FLUSH_ROWS` / `MISSION_FLUSH_S` / `MAP_EVERY_S` / `MAX_MISSION_FRAMES` | 256 / 25 / 1.0 / 30.0 / 9,999 | steps / rows / s / s / frames | `stream_recorder.py` | 9,999: the Lab's frame names hold four digits |
| `MAX_FRAME_BYTES` / `MAX_FRAMES_PER_WALK` | 4 MiB / 500 | bytes / frames | `recording_routes.py` | Checked on the base64 length before decoding |
| `walk_eval.SCHEMA_VERSION` | 9 | | scorer | Bumping it rescores every stored `eval.json` on next read |
| `DEGENERATE_SHARE`, `STALL_RUN`, `OSCILLATION_RATE`, `IDENTITY_FLIPS`, `MIN_TURNS_FOR_OSCILLATION` | 0.90, 8, 0.40, 4, 6 | | scorer flags | Calibrated on the six walks of 2026-08-28/29 |
| Score weights | judge 0.45, behaviour 0.30, completion 0.25 (no judge: 0.55 / 0.45); capped at 40 on any collision; good at 70 or more, mixed at 45 or more | | `score_walk()` | The judge once carried 0.6 and let an 80-frame stall score 65 |
| Mission score weights (`COMPLETION_WEIGHT`, `BEHAVIOR_WEIGHTS`) | completion 0.45, behavior 0.55 of stuck 0.30, refusals 0.25, sighting 0.25, contacts 0.20; good at 70, mixed at 45 | | `score_mission()` | 3.373.D, set before scoring; C5 held over C1's missions (the simulator) with a smallest gap of 36 |
| `REFUSED_SHARE_ZERO`, `REFUSED_TWICE_S`, `STUCK_RUN`, `STUCK_EPISODES_ZERO`, `STUCK_MERGE_S`, `STILL_FREE_S`, `STILL_ZERO_S`, `CONTACTS_ZERO`, `LOST_SHARE_CUT` | 0.25, 0.5, 5, 5, 2.0, 30, 120, 2, 0.01 | share / s / steps / episodes / s / s / s / contacts / share | `score_mission()` | 3.373.D. Chosen with C1's raw counts in view, before any score. `STUCK_RUN` is the runner's `stuck_after` (a test pins it) |
| `REFUSED_FLOOR_S` | 20 (`STUCK_RUN / REFUSED_SHARE_ZERO`) | s | `score_mission()` | 3.373.I: no mission loses its whole refusals part to fewer refused seconds than the runner's `stuck_after`. Set with D's scores in view; it moved one of C1's 25 (the 3.7 s sofa find, 83 to 97) |
| `QUIET_S`, `SETTLE_S`, `LATE_LOG_S` | 120, 60, 900 | s | `tools/rover/mission_board.py` | 3.373.C: an unclosed record is `cut` only when no live brain started before it and no file changed for `QUIET_S` (a live writer files a map every 30 s); a closed one waits `SETTLE_S` for its report; log lines are looked for until `LATE_LOG_S` after the end |
| `KEEP_S` | 7 | days | `tools/rover/mission_collect.py` | Question 5 (the user, 2026-12-12): counted from `verified_at` or the bucket's own date on the record's newest file, whichever is later |
| `label_assist.HIGH` / `LOW` | 0.90 / 0.30 | probability | `propose()` | The band in between is what a person reviews |
| `download_url` `expires_s` | 900 | s | `S3WalkStore` | |
| Bucket lifecycle | to `STANDARD_IA` at 30 d; noncurrent versions expire at 90 d; incomplete uploads abort at 7 d; `exports/` expires at 1 d | days | `recordings-s3.yaml` | Walks never expire |
| `WalksFunction` `Timeout` / `MemorySize` | 900 / 1024 | s / MB | `serverless.yaml` | A replay re-asks every frame. 900 s is Lambda's ceiling. |

## Procedures

**Record a walk locally.** Start both servers, connect the brain in the
twin's Settings, then use Guide, then Robot view, then "Record this
walk". When the walk stops, the toast reads `N frames saved as <walk>`.
The frames are in `recordings/<walk>/` on the brain's machine. With
recording on and no brain connected, the twin toasts "Not recording".

**Sync rig walks to the bucket after every session.** The local brain
writes to disk. `<bucket>` is the recordings stack's `RecordingsBucketName`
output.

```bash
aws s3 sync recordings/ s3://<bucket>/recordings/
for w in recordings/*/; do n=$(basename "$w"); \
  echo "$n $(ls "$w" | wc -l) $(aws s3 ls "s3://<bucket>/recordings/$n/" | wc -l)"; done
```

Check per-walk object counts, not just that the prefix exists. Expect S3
to be a superset: server-side `eval.json` and replays exist only there.
The sync never deletes (no `--delete`), so those survive it.

Do not add `--size-only`. With it, `aws s3 sync` compares sizes only, and
a local edit that keeps a file's size (flipping one label in
`labels.json`, or a same-length change to `meta.json` or `tags.json`) is
silently skipped: the command succeeds, the object counts match, and the
bucket keeps the old ground truth. The default rule (size, or a local
copy newer than the object) uploads those edits, and does not re-upload
unchanged frames, because an uploaded object is always newer than the
local file it came from. If a sync is suspected of skipping, compare one
file directly: `aws s3 cp s3://<bucket>/recordings/<walk>/labels.json - | diff - recordings/<walk>/labels.json`.

**Collect mission records off the board** (3.373.C), from the desktop. The
profile needs read and write on the walks bucket, and
`cloudformation:ListExports` unless `RECORDING_BUCKET` is set.

```bash
python -m tools.rover.mission_collect list
python -m tools.rover.mission_collect collect --id <id> --priority normal --profile <profile>
python -m tools.rover.mission_collect prune --priority normal --profile <profile>   # lists; --delete deletes
```

`collect` and `prune` take the board's lock themselves. The simulator's
records: `--source recordings/missions --log <the servers' log>`. A run
that was cut is run again: it sends what is missing.

**Run the walks service and console locally:**

```bash
VISION_URL=http://127.0.0.1:8080 VISION_SHARED_SECRET=<vision secret> \
  uvicorn control.admin_server:app --port 8002
# open http://127.0.0.1:8002/admin
```

`VISION_URL` names a local vision service on its default port. That port
is also the tunnel proxy's (`service/tunnel/run.sh`): with the tunnel
stack up, point `VISION_URL` at the deployed site (or at the proxy's
forward to it, `http://127.0.0.1:8080/vision`), or at a local vision
service started on another port (see the cloud-vision engineering spec,
"Port 8080 is shared with the tunnel proxy"). Pointed at the bare proxy
by mistake, every replay frame is a 404 from the robot server and the replay
is stored `unusable`. Set `VISION_SHARED_SECRET` whenever the vision
service has a secret; without it the walks service signs with its own
`APP_SHARED_SECRET` and every frame is a 401.

**Score and replay from the command line** (base URL = the site, or the
local service; add `-H "x-app-secret: ..."` when a secret is set):

```bash
curl -X POST "$BASE/recording/walks/<walk>/evaluate?judge=false"
curl -X POST "$BASE/recording/walks/<walk>/replay" -H 'content-type: application/json' \
  -d '{"model_id":"us.anthropic.claude-opus-4-5-20251101-v1:0","prompt_variant":"bearing-only"}'
curl "$BASE/recording/walks/<walk>/replays"    # poll for a fresh replayed_at
```

Do not start a second replay when the POST times out. The first is still
running and writes its sidecar when done. Stacked replays are what used to
lose frames to throttling.

**Propose labels, then adjudicate:**

```bash
python -m control.label_assist recordings/<walk>
# <walk>: <n> frames -> <v> visible, <r> REVIEW, <a> absent  -> labels.candidate.json
```

It needs `requirements-perception.txt`. `--model <bedrock id>` proposes
with a cloud VLM instead. A walk that already has `labels.json` is
skipped unless `--force` is given, and even then only the candidate file
is written (for calibration). Review the REVIEW band and spot-check the
other two, record every looked-at frame in `adjudicated`, then save the
result as `labels.json`. Score it with `control/perception_eval.py`
(perception domain).

**Play a walk as a mission** (paid calls, one per frame under `vision`,
one per trigger under `tiered`). `VISION_URL` is the vision service's base
URL (the deployed site, or a local service); the client reads the vision
secret from `APP_SHARED_SECRET`, not `VISION_SHARED_SECRET`. `--policy
tiered` needs `requirements-perception.txt`; what a tiered replay does and
does not measure is canonical in the
[policy engineering spec](../policy/ENGINEERING.md#procedures).

```bash
VISION_URL=<vision base URL> APP_SHARED_SECRET=<vision secret> \
  python -m tests.demo_replay_mission recordings/<walk> "<target>" --policy vision
python -m tests.demo_replay_mission recordings/<walk> "<target>" --policy tiered   # same env
```

Expected output: a header `=== <n> frames from recordings/<walk>,
target='<target>', policy=<policy> ===`, then one line per step (step,
action, `[frame-NNNN.jpg]`, and under `tiered` a `<status margin | CLOUD
<trigger>>` or `| local>` tag, then the reasoning), then a summary block:
`Outcome:`, `Steps/calls:` (vision) or `Steps:` / `Paid calls: <c> over
<f> frames -- 1 per <r>` / `Triggers:` (tiered), `Wall clock:`, `Frames
used: <i> of <n>`, and `Arrived:`. With `VISION_URL` unset it exits at
once with `Set VISION_URL to the deployed vision service's base URL.`
A replay is open loop: `Outcome` is not a navigation result.

**Deploy or update the bucket stack**, and confirm what is actually
deployed, not what git says:

```bash
aws cloudformation deploy --template-file cloudformation/recordings-s3.yaml \
  --stack-name vision-picar-recordings-s3 --region us-east-2 \
  --capabilities CAPABILITY_NAMED_IAM
aws cloudformation get-template --stack-name vision-picar-recordings-s3 \
  --region us-east-2 --query TemplateBody --output text \
  | grep -E '^\s*(DeletionPolicy|UpdateReplacePolicy):'
```

`--capabilities CAPABILITY_NAMED_IAM` is required because the template
creates a named managed policy (`RecordingsAccessPolicy`, named
`<stack>-access`). Without it the deploy fails with
`InsufficientCapabilitiesException` before changing anything. Expected
from the second command, exactly two lines: `DeletionPolicy: Retain` and
`UpdateReplacePolicy: Retain` (indented, on the bucket). `--output text`
matters: with the default JSON output `TemplateBody` is one escaped string
on a single line, and grep prints the whole template or nothing useful.
Nothing printed means the deployed template is not the one in git.

The walks function is built and deployed together with the vision
function; the procedure is "Deploy the functions" in the
[operations engineering spec](../operations/ENGINEERING.md#procedures).
Pass `WalksSharedSecret`. That deploy enables replay only when it is also
given `ReplayVisionUrl` (the site URL) and `VisionSharedSecret` (Known
gaps).

**Recover a deleted object** (within the 90-day noncurrent window). A
delete on the versioned bucket leaves a delete marker on top of the old
version; removing the marker restores it. First see what is there:

```bash
aws s3api list-object-versions --bucket <bucket> --prefix recordings/<walk>/ \
  --query '{deleted: DeleteMarkers[?IsLatest].[Key,VersionId], versions: Versions[].[Key,VersionId,IsLatest,LastModified]}' \
  --output table
```

Expected: under `deleted`, one row per deleted key with its marker's
version id; under `versions`, the earlier versions of those keys with
`IsLatest` `False`. Both empty means nothing was ever under that prefix
(check the walk name) or the window has passed.

Restore a whole deleted walk by removing its latest delete markers:

```bash
aws s3api list-object-versions --bucket <bucket> --prefix recordings/<walk>/ \
  --query 'DeleteMarkers[?IsLatest].[Key,VersionId]' --output text \
  | while read -r key vid; do aws s3api delete-object --bucket <bucket> --key "$key" --version-id "$vid"; done
aws s3 ls s3://<bucket>/recordings/<walk>/ | wc -l
```

Expected: one `{"DeleteMarker": true, "VersionId": "..."}` per key, then a
count equal to the walk's object count before the delete. To roll back a
REWRITTEN object instead (a frame delete rewrites `walk.jsonl`), copy the
wanted older version over the current one:

```bash
aws s3api copy-object --bucket <bucket> --key recordings/<walk>/walk.jsonl \
  --copy-source "<bucket>/recordings/<walk>/walk.jsonl?versionId=<version>"
```

Expected: a JSON reply with `CopyObjectResult.ETag` and a new `VersionId`.
`GET /recording/walks/<walk>` then shows the restored rows.

**Failure signatures.**

| Symptom | Cause |
|---|---|
| The console shows 0 walks after a walk | The twin's brain URL pointed at a brain with recording off |
| Every save fails with 403 | `allow_recording` is false and no proxy is set |
| Replay answers 503 "No vision service configured" | `vision_url` is empty in this process. On the deployed walks function: the stack was deployed with `ReplayVisionUrl` empty. |
| Replay answers 200 but the sidecar is `unusable` and the failed frames' `diff[].error` read `RuntimeError: HTTP 401: ...` | `VISION_SHARED_SECRET` is unset, so frames were signed with the walks secret |
| Replay answers 200 but the sidecar is `unusable` and the failed frames' `diff[].error` read `RuntimeError: HTTP 404: ...` | `VISION_URL` points at something other than the vision service, typically the tunnel proxy on :8080 |
| `aws s3 sync` reports nothing to upload after a label edit | `--size-only` was used and the edit kept the file's size |
| The walks function fails at import (`Runtime.ImportModuleError` / init error) with `control.walk_store.WalkStoreError: S3WalkStore needs a bucket name.` | `RECORDING_BACKEND=s3` with no `RECORDING_BUCKET`: the stack was deployed without the bucket import. (`_assert_configured()`'s `RECORDING_BACKEND=s3 but RECORDING_BUCKET is unset` cannot appear: `create_app()` fails first.) |
| A replay row shows `unusable` / `incomplete` | Coverage below 0.8. `errors` in the sidecar is a count; the per-frame reasons are in `diff[].error`. |

## Verification

| Test | What it proves |
|---|---|
| `tests/test_walk_store.py` (78) | Both backends through one conformance suite, S3 via an in-memory client double: layout, names refused with separators or `..`, append, delete, and `download_url` (none locally, presigned on S3, keyed outside the walk prefix) |
| `tests/test_admin_server.py` (94) | The review routes, label vocabulary, lazy scoring, the replay coverage guard (`unusable`), replay's own timeout, retry on a read timeout and no retry on a 4xx, download as a zip, frame delete removing its `walk.jsonl` row, an unknown walk deleting nothing |
| `tests/test_walk_eval.py` (119) | Metrics, flags, score weights, the collision cap, judge parsing; 3.373.D: the walk card pinned value for value, the mission card's every outcome, cancel reason, missing file and unfinished or cut record, and C5 recomputed from `c5.json`; 3.373.I: `halted`, the floor, the interventions reported, and C5 again from `c5-i.json` |
| `tests/test_mission_reads_3373.py` | 3.373.L: explore missions run in process, recorded and replayed, every step held and reproduced; the same calls in the same order with a record and without; a vetoed goal and its escape; absent against null; a map filed once, as read; the arrival's own scan; a hazard post answered as the mission's was; a field taken off the row named again; the live runs and the tick cost pinned |
| `tests/test_mission_replay_3373.py` (66) | 3.373.F, on hand-written records: a short tiered find reproduced; changing every recorded choice leaves the replay as it was, changing the inputs does not; explore's goal from the recorded map; a missing input never counts as reproduced; no connection opened, the cloud refused; the record's files unchanged and no path inside one accepted; C4's counts pinned from `evaluations/mission-record-3373/f-c4.json` and `f-c4-strict.json`, and the second measurement's from `f2-*.json`; its mission list, its verdict and its peeking check; a killed mission cut and not restarted |
| `tests/test_mission_replay_other_3373.py` (16) | 3.373.F part 2, on hand-written records: each policy's first choice on the other's rows, and every input a row lacks named; the answer does not follow the recorded choice; no connection opened and the record unchanged; what is refused; the command and `--held`; the course: one real mission's record gives the choice the other policy makes for real from there, a stopped run resumes, the judge and the bars |
| `tests/test_mission_collect_3373.py` | 3.373.C, on made-up records and an in-memory S3: a record whole with its parts; cut told from running by each sign alone; a cut after every PUT and at every third block of the pull; a source that holds less; a part that lands late; the retention's every reason to keep; both servers started from one directory; C3's desktop and board runs pinned; the board part's lock and put-back on a made-up board |
| `tests/test_brain_server.py` | Recording switched off, the proxy forwarding and surfacing the peer's errors (502 when unreachable), names unable to escape the directory, `finish` recording the model and capture size |
| `tests/test_serverless_routes.py` | The write routes are present in the walks service, and every walks route has an API Gateway route and a CloudFront behaviour |
| `tests/test_lambda_packaging.py` | Every third-party import under `control/` is in `requirements-walks.txt` |
| `tests/test_ui_lab.py` (21) | 3.132 Stage 4, red first: opening spends nothing; Score them, Evaluate, Re-score and a Replay pick each ask with the cost and Cancel sends nothing; a failed estimate still asks; a newer question stays; a second click while the estimate loads asks once; one secret for both tabs (the old metrics key too); a pasted line cleaned; each old address opens its tab; an open walk survives a search; the name is a keyboard button; Metrics with no secret asks to connect; every control named; the slideshow traps and returns focus; filters; runs as cards at 390 px |
| `tests/test_ui_admin.py` (16) | The console at 390 px: replay dropdown fills even when the model list is slow, newest-first by recording time, score and label as separate controls, no sideways scroll |
| `tests/test_review_376n2.py` (25) | 3.76 N2: stored token counts are text, not markup; bulk delete asks again after it ran; a replay out survives a search and lands in the new row; a queued score cannot be clicked into a second run and a failed one says Evaluate; a Refresh during scoring keeps the scores (since 3.132 Stage 4 these start the queue from Score them, and a replay or score answers the confirm); Download works when the store hands out a link, and the route hands it out on `?link=1`; a card opens its own frame after a frame delete; the slideshow shows the picture of the frame it names; a Refresh shows a walk's new frames; a failed tag puts the stored label back; a failed Connect keeps the saved secret; a walk with no time sorts last; the metrics page paints only its newest load and clears on an error; round 1: a secret being tried goes on its own request only, Play waits for a slow frame, bulk delete skips a walk whose own delete is out, a failed manual score is not retried by itself, a tag that crosses a Refresh is shown (badge and dropdown); round 2: a second Next does not close the slideshow, Play gives a frame its time from when it lands, a frame that never answers does not stop Play, a 404 that is not the server's is not a delete; round 3: Play moves on from a frame that failed while paused, and from one whose body stalls |
| `tests/test_ui.py` | The twin side: recording reports when it cannot start, and a double tap does not begin two walks |
| `tests/test_ui_pipeline.py` | Overlapping frames get distinct sequence numbers |

Ran 2026-10-02: `test_walk_store`, `test_walk_eval`, `test_admin_server`,
`test_static_assets`, `test_serverless_routes`, `test_lambda_packaging`
and `test_vision` gave 252 passed (re-run 2026-12-02).

**Checklist for a change:** layout unchanged, or every reader updated
(scorer, replay, `ReplayRobot`, `perception_eval`, download); new routes
under `/recording/` (routed by the existing wildcard); a new third-party
import is added to `requirements-walks.txt`; a `SCHEMA_VERSION` bump if
`eval.json` changes meaning.

## Known gaps

- **Deployed replay is enabled only by two stack parameters, and whether
  the live stack has them is unchecked.** `serverless.yaml`'s
  `WalksFunction` sets `VISION_URL` from `ReplayVisionUrl` and
  `VISION_SHARED_SECRET` from `VisionSharedSecret`, each only when the
  parameter is non-empty (handoff 2026-10-02 fix 12, template fixed
  2026-10-05). It still sets no `WALK_JUDGE_ENABLED`, and the shipped
  `config/robot.yaml` has `vision_url: ""`. So:
  - a stack deployed with `ReplayVisionUrl` empty answers
    `POST .../replay` 503 "No vision service configured",
    `/recording/models` returns an empty list, and scoring is
    metrics-only, even though `WalksRole` grants Bedrock for the judge;
  - a stack given `ReplayVisionUrl` but an empty `VisionSharedSecret`
    would sign with the walks secret, the vision function would answer 401
    on every frame, 4xx is not retried, and every replay would be stored
    `unusable` with a 200.

  The architecture spec carries this as an open question, and the
  operations specs record the same gap. **UNCONFIRMED against the live
  stack**: no AWS call was made, and the deployed parameters decide the
  answer. `aws lambda get-function-configuration` on the walks function
  settles it.
- **The bucket-missing refusal keys on `RECORDING_BACKEND=s3`, and its
  own guard is dead code.** With `s3` and no bucket, `create_app()` raises
  `WalkStoreError` before `walks_handler._assert_configured()` runs, so
  the guard's message never appears; the refusal still happens, by
  accident of ordering. No test covers either path. A function deployed
  with `RECORDING_BACKEND` unset starts on the `local` backend and writes
  frames to its ephemeral disk, which is the failure the guard exists to
  stop. The template always sets `s3`, so this needs a hand-edited
  deployment to bite.
- **An empty walk exists locally and not on S3.** `create_walk()` makes a
  directory on `LocalWalkStore` and is a no-op on `S3WalkStore`, because a
  prefix exists only while an object carries it. Every real walk gets a
  frame immediately, so it is invisible in practice, but `walk_exists()`
  after `create_walk()` alone differs between backends. The append to
  `walk.jsonl` also differs: a real `O_APPEND` locally, read-modify-write
  on S3, which is safe only with one writer per walk.
- **Local recording has no cloud copy until someone syncs by hand.**
- **The collector leaves some things behind.** `_none/robot.jsonl` (refusals outside any mission) is not collected. A record whose writer died while its brain lives on reads `running` until that brain restarts. A brain inside another program (a harness, the suite) is not seen as a process, so only the 120 s of quiet protects its record. A rotated log segment that a power cut left half written gives what it holds, and `notes.log_segments_cut` names it.
- **A mission record's robot files need both servers on one disk.** `robot.jsonl` and `sensors/scan.jsonl` are written only where the brain made the record's directory, so a brain on another machine records frames, trace and meta without them. A record whose start failed after `open()` keeps `unfinished: true` and no `end` row. The `end` row is written when the loop ends, so a late confirmation (3.53) that turns `arrived_unconfirmed` into `found` afterwards is not in the record. `meta.json` is rewritten in place, so a kill mid-write can leave it unreadable. A person's no-go zones and named rooms, and the places carried from an earlier mission, are not in the record, so a replay runs without them (3.373.L). A tick that failed has no row, and what it read is dropped with it. Choices outside explore's `events` (`choices.jsonl` in every mode, 3.370 item 24) and the map's PNG are not written yet.
- **`label_assist` is tested only for `propose_cloud()`'s retry and usage** (`tests/test_review_376f.py`).
- **The write routes refuse a walk named `metrics-...`** (3.76 F6): it would be stored and never listed. Walk naming above handles it.
- **Known limits of 3.76 batch F's fixes.** The check that a walk still exists before a score or replay is stored narrows the race with a delete to the gap between two store calls; a frame delete marking a replay can overwrite one stored in the same instant (both need two people on one walk at once). Read-modify-write appends on S3 stay single-writer: every writer today is the brain's local store or one twin posting in sequence (3.76 F15).
- **Teleop entries record `obstacle_ahead: false`.** The twin's
  `missionStatusToRobotResult()` hardcodes it, so a Drive-via-brain walk's
  `walk.jsonl` carries a value nobody measured, and the scorer's
  `obstacle_rate` reads it.
- **Stale docstrings.** `admin_server.py`'s header still describes the EFS
  volume and says the write path stays in `brain_server.py`.
  `walks_handler.py` cites "two of the 39 walks", a corpus deleted on
  2026-09-07.
- **Replay is a synchronous request,** not a job.
- **Replay does not ask exactly the live question.** `post_navigate()`
  hardcodes `media_type: image/jpeg`, so a `.png` or `.webp` frame (which
  `FRAME_SUFFIX` allows) is sent to Bedrock labelled as JPEG; and it never
  sends `searched_rooms`, which a live mission's `brain/navigate.py`
  sends from mission memory. Replay therefore measures a model with no
  search memory. Every rig walk so far is JPEG, so the first difference
  has not bitten.
- **The recovered target can carry tags.** `_walk_target()` strips only
  prompt tags `default` / `next-step*` and model tags starting
  `nova|claude|haiku|sonnet|opus|qwen|llama|pixtral` (the model pattern
  also swallows any prompt tag after a recognised model). So with no
  `meta.json` target, a `fable-5-1` or `gpt-6-astra` model tag, and any
  prompt tag other than `next-step*` that follows one of them or no model
  tag at all (`bearing-only`, `center-third-path`,
  `default-with-distance`), stays in the recovered target, which goes into
  the judge's and the collision check's prompts. Checked against the
  regexes: `red-backpack-gpt-6-astra-<ts>` gives "red backpack gpt 6
  astra", `red-backpack-bearing-only-<ts>` gives "red backpack bearing
  only", while `red-backpack-opus-4-5-bearing-only-<ts>` gives "red
  backpack". Setting `target_object` through `PUT .../meta` avoids it for
  one walk.
- **The 307 redirect and `?link=1` are tested against a store double that
  hands out a link** (`tests/test_review_376n2.py`), never a real bucket.
