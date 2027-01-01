---
kind: engineering
domain: perception
status: current
verified: 2026-11-21
parent: docs/perception/ARCHITECTURE.md
---

# Perception -- engineering

How the on-board perception tier is built and measured today. Why it is a
detector plus a verifier with a three-state answer, why the sim never runs a
detector, and why the board is a Jetson are in the
[architecture spec](../../perception/ARCHITECTURE.md). This file is true only
until the code changes and is updated in the same commit.
`PLAN-onboard-perception.md` (4.10, 4.11, P3-P26) is the dated record behind
every number here.

## Implementation

| File | What it does |
|---|---|
| `brain/perceive.py` | The shipped tier. Tri-state constants; `Box`, `Detection`, `Candidate` (`margin`, `probability`), `Perception` (`as_dict()`); the `Detector`, `CropScorer`, `RegionProposer`, `TextScorer` protocols; `PerceptionPipeline`; `FrameReportedPipeline` (the sim); the concrete backends `YoloE`, `YoloDetector`, `ClipScorer`, `SegformerFloorProposer`, `OpenVocabCropSource`; `pipeline_for()`, `detector_for()`, `coco_class_for()`, `label_affinity()`, `Vocabulary`. 3.178's watch list: `PerceptionPipeline(watch=...)` (and `pipeline_for(watch=...)`, which also prompts `OpenVocabCropSource` with `[target, *list]`; `UltralyticsTextDetector.detect_text` takes a class list and labels each box with its class; `YoloE._set_text` encodes each text through the cache, one child per text not yet cached) scores every crop once against target, distractors, then the list; `Candidate.scores` keeps only the target's and the distractors' (so `probability` cannot move), `Candidate.watch` is the crop's `(item, P)` at `WATCH_GATE`, and a box whose label names a list item, and is not the target's own text or COCO word, is the list's only (`for_target=False`, capped apart under `max_crops`, never the target's; a frame can score up to twice `max_crops` crops, which B5 measures). A box whose class index is outside the prompt is dropped. Prompting YOLOE with more classes can still move the target's own boxes (per-anchor class choice, NMS): that is what B4's frame half measures. `Perception.watch` lists the frame's sightings `{label, bearing_deg, confidence, box}`, bearing off the camera axis, box in pixels (3.178.B, for the by-eye check). With no list every path is as before. |
| `brain/watch_list.py` | 3.178: the list's rules, no model. `normalise()` (default five, at most `MAX_ITEMS` 8, lower-cased, de-duplicated; `[]` is off), `item_for()` (exact, or the label's head noun: "tv remote" is a remote, "phone charger cable" is not a phone), `watched()` (drops an item the target contains or that contains the target, the found rule's substring test both ways), `for_target()` (normalise then `watched`; a lone string is refused), `sighting()` (softmax over every text but a distractor repeating an item, read at each list item, gate `WATCH_GATE` 0.9), `watch_block()` (the report's pins: reported landmarks whose label names an item, target excluded; `held` counts those a rule refused; under the default the block gains only `rule`, `held` 0 and each pin's `votes`). 3.178.D: `pin_ok()` (a pin needs >= `PIN_MIN_VOTES` 2 votes for its own item, with votes grouped by the item each label names and a non-item label as its own group, its item the most voted, and the runner-up's share of the top two under the inventory's `DISPUTE_SHARE`) is `watch_block(rule="votes")`. 3.178.E: a carried landmark (`carried`) whose votes sum to `brain.inventory.CARRY_WEIGHT` or more (less `_VOTE_SLACK` 0.5 for the report's rounding; whole-look totals under the cap are whole numbers) is judged on the dispute test alone (`_capped`), because `Inventory.seed` scales carried votes to the cap and only the shares survive. **Not shipped:** the default is `rule="label"` (3.178.A's), because D3 failed (4 of 5 passes pinned, the miss upstream of the rule), and failed again in 3.178.E on 50 passes (41 of 50, 82%; dev's rule 44 of 50). `evaluations/watch-list-3178/sweep.py` scores each report under both rules, paired; with `--placed` (3.178.E) it adds `placement.py`'s list items to the house as solid one-cell objects and starts clear of them. 3.178.F: it also counts each pass's independent views (`views`, the inventory's own new-view rule over every true sighting out to `MAX_RANGE_M`), and `passes_2v` / `reached_2v` / `found_2v` count over passes with `MIN_VIEWS` 2, since a report needs two hits and one viewpoint is one look; `diagnose_f.py` traces a lost pass stage by stage (tuning seeds only). |
| `brain/floor_eye.py` | 3.239: `FloorEye(backend, height_m, ahead_m, mount_pitch_deg, hfov_deg, max_range_m, classes=HAZARD_CLASSES, timeout_s=0.5)`: hazard-class boxes from YOLOE (`detect_text`) on a real camera's frame, each placed by `floor_contact()` (the box's bottom-centre pixel cast through a pinhole pitched `mount_pitch_deg - tilt_deg` below level onto the floor; square pixels, focal length from `hfov_deg`; none past `max_range_m` or within 2 deg of the horizon), in the simulator's detection shape (`bearing_deg` off the axis, `distance_m` from the centre, `range_from: "floor_contact"`). One worker thread; a tick waits at most `timeout_s`; a frame still being worked on is never queued behind; a raise, a timeout, no image or no `tilt_deg` mark nothing (counted, warned once). `close()` drops the backend. `make_floor_eye(config)` loads YOLOE from the `hazard_camera_*` keys ([PLACEHOLDER]s from the xacro until 3.231.A). Steers only. 3.244: `class_confidence` (label -> least confidence; `eye_gates(config)` gives the hazard classes `hazard_camera_confidence` and, with `stairs_watch` on, the stairs prompts `stairs_confidence`, and YOLOE the lowest of them, so one call a tick serves both), and each placed box's `edge`: its bottom-left and bottom-right corners cast the same way, `[[bearing, range], [bearing, range]]`, present only when both meet the floor. |
| `brain/stairs.py` | 3.244: stairs or a drop, a second layer and never the guard. `STAIRS_CLASSES` (YOLOE prompts: stairs, staircase, stairway, steps, step down); `strip_points(det, pose, pan)` (a detection's edge, or 0.375 m either side of its bottom-centre across the line of sight when it has none, cut to `MAX_EDGE_M` 1.5 m, as points every `EDGE_STEP_M` 0.25 m plus a row `BEYOND_M` 0.30 m further from the robot); `StairsWatch` (strips matched within `MATCH_M` 0.5 m; a first sighting is provisional, a second on a later tick within `confirm_s` (15 s) from a spot `CONFIRM_MOVE_M` 0.15 m away or a heading `CONFIRM_TURN_DEG` 10 deg off confirms, never the same still view; a re-sighting otherwise returns `seen`; a strip keeps at most `MAX_POINTS` 28 points; `reset()` on a new map; `unasked()` for a strip refused an ask while another was out; an edge that is not finite falls back to the centre; each strip's points go into the hazard list, source `stairs`, with the provisional or confirmed life; the slow and hold windows; `ask_vlm`/`poll_vlm`, the local VLM asked once per strip on its own worker thread, a yes confirming); `vlm_confirmer(client, yes_at, no_below)` (a `LocalVLMClient` asked with `VLM_TARGET`: True, False or None, never raising); `settings_from_config()`. Policy side in [policy](../policy/ENGINEERING.md) ("Stairs strips"). |
| `brain/text_encoder.py` | 3.81 T1-T2: the text features perception needs (YOLOE's prompt from MobileCLIP's text tower, CLIP RN50's target and distractor texts) come from a disk cache (`PICAR_TEXT_CACHE`, default `~/.cache/vision-picar/text-features`, one JSON per model and texts, written atomically) or, on a miss, from a CPU-only child (`python -m brain.text_encoder`, `CUDA_VISIBLE_DEVICES=""`, 20 s timeout under the brain's 30 s tick guard, a failed text not retried for 60 s); any failure is `PerceptionUnavailable`. The child cuts MobileCLIP's text tower out of `mobileclip_blt.ts` once per board (`mobileclip_blt_text_<size>.ts` beside it). Features equal the in-process ones (MobileCLIP bit-identical, CLIP within 3.7e-7). A new target costs 7-36 s on the Jetson; a cached one nothing. |
| `brain/perceive_lab.py` | Candidates behind the same protocols: `GroundingDino`, `Owlv2`, `OmDetTurbo`, `LlmDet`, `YoloWorld`, `VlmDetector`, `SamProposer`, `OpenVocabPipeline`, a TensorRT OWLv2 loaded lazily from `tools/trt/trt_owlv2.py`; `pipeline_for_spec()` builds any of them from strings; its `watch=` (3.178.B) prompts a `crops:yoloe` / `crops:yoloworld` crop source and its pipeline with the list, as `pipeline_for(watch=)` does, and is refused on any other shape (`watch_capable()`, `WATCH_BACKENDS`: only `UltralyticsTextDetector` takes a class list). Never imported by `brain/perceive.py`. |
| `brain/tiered.py` | Calls `pipeline.perceive(frame)` once per frame; computes 1.11a's corroboration verdict (`corroboration_for()`) and publishes the `Vocabulary` verdict. Policy-side details are in [policy](../policy/ENGINEERING.md). |
| `control/brain_server.py` | Builds the pipeline at mission start. The sequence is described once, in [mission](../mission/ENGINEERING.md) ("How a tiered mission is built"). `_perception_available()` answers health with `find_spec` for `ultralytics`, `open_clip`, `torch`. |
| `brain/inventory.py` | 3.46's object inventory: `frame_detections()` (a sim frame's per-cell detections grouped into one per object), `scan_returns()` / `range_at()` (the scan moved to the body centre; nearest return within 2 deg), `straddles_edge()` (3.204.B: whether the gate's returns, in bearing order, hold two adjacent ones more than a gap apart; read only when `Inventory(edge_gap_m=...)` is set, which `MissionRunner(inventory_edge_gate=True)` does with `EDGE_GAP_M`: such a detection, when its nearest return would be placed (within `MAX_RANGE_M`), is left unplaced and spares a miss like one with no return; `edge_gap_m` None, the default, is dev's rule exactly), `_range_of()` (3.460.B: the lidar's range or the floor contact's, see Interfaces), `Landmark`, `Inventory` (`observe()`, `report()`, `counts()`, `summary()`). A merge counts each frame's look once, in either merge order and whether the parts were seen in this frame or earlier ones (`_count_look()`: each landmark taking part is due its score plus one look if this is a new view for it and it was not already seen this frame; the merged score is the largest due, never a sum, 3.55). Hits, votes and misses are kept by frame (`Landmark._looks`, frame -> voted label; `_missed`, a set of frames) and a merge unions them, so no landmark holds more hits than frames that saw it; the merged landmark keeps whichever part's last hit and last miss viewpoints are newest (3.60). Any sighting clears a pending miss, counted or not, and a frame with no scan returns infers no miss (3.60). A landmark joins the list only with its first point (3.55). Its members are bounded (3.165): `Landmark.points` holds `[x, y, label, weight]`; `add()` folds an observation within `FOLD_M` of a same-label member into it (the weighted centroid), past `MAX_POINTS` the closest same-label pair folds (else the closest pair, under the heavier's label), and a merge is `take()`; the position is running sums (`_sx`, `_sy`, `_n`), still the mean of every observation, and `as_dict()["points"]` is `_n`. A carried landmark's saved point is an anchor (`_anchors`, member ids) that never folds or moves. `votes` is cached in `_votes`, cleared at every write to `_looks` or `_carried_votes`. Imports `robot.safety.scan_points_cm` (the lidar offset, one place) and `brain.goal_pose._wrap` (3.60) |
| `tools/inventory_label.py` | 3.46 criterion 6 (amendment 3): `vocab` (the judge model sorts YOLOE-pf's 4,585 names into objects or not, once), `detect` (YOLOE-pf over every walk), `judge` (Claude Opus 5.5 on Bedrock, us-east-1, judges each numbered box; model, region and estimate price from `config/models.json`'s `inventory_judge`, Y17; resumable, stops at `--budget`), `sample` (150 seeded frames on a local page the user answers blind), `score`. Writes only under recordings/inventory_eval (git-ignored); never touches a walk's `labels.json`. `RECORDINGS_DIR` and `INVENTORY_PF_WEIGHTS` point a worktree at the main checkout |
| `control/inventory_store.py` | `InventoryStore.latest_for(frame_id)` (3.50.D5): the chain's head on that frame (highest `carry_seq`, then mtime); waits up to `PENDING_WAIT_S` (2 s, under a drill's 3 s tick deadline) for this directory's saves still in flight (`save_async()`, counted module-wide until the local file is settled, since the brain builds a store per mission), raising `TimeoutError` past it; does not parse a file whose text does not name the frame; skips files that cannot be read, decoded or parsed (a warning names each: a skipped head forks the chain, and if it is read again later it outranks the missions written meanwhile, whose own sightings drop out -- the lesser harm than stopping all carrying), are not files, other frames and hidden `.tmp` saves; a directory that cannot be listed raises (a missing one is "nothing saved"); reads every report each lookup (the head is chosen by lineage), and nothing prunes the directory; S3 is never read back. The brain's sink is `save_async(mission_id, report)`; `report` may be a callable (3.70 S4: a survey's labels are built on the save's thread), called there before the write. `InventoryStore.save(mission_id, report)`: a local JSON file (written to a temporary name, fsynced, renamed, then the directory fsynced, so a cut-off save leaves the last good file; a crash's leftover `.tmp` is swept by the next save once an hour old, never this process's saves in progress; 3.55), plus `put_object` to S3 (a client from `walk_store.make_s3_client()`: 3 s connect, 10 s read, 3 tries, 3.389) of `_for_s3(report)` (3.50.D5, the user 2026-10-31: without `frame_id`, `carried_from`, `carry_seq`, `mission_id`, `set_aside`, (3.70 S4) `room_labels` and each row's `carried`, (3.175.B) `seen_seq` and (3.460.B) `height_m` and `range_from` and (3.460.C) `not_found`, and without carried landmarks this mission never saw (`last_step` unset); `counts` recomputed and ids renumbered from 1 from the uploaded lists (so neither tells how many were carried); a carried landmark seen again is uploaded, its belief and votes including the carried evidence) (SSE AES256) when a bucket is set; failures returned and logged, never raised. `inventory_store_from_config()` |
| `control/mission_runner.py` (inventory) | `_HaltGate` calls `MissionRunner._observe(frame)` inside every `get_camera_frame()`; `_observe` reads `world.get_pose()` and `robot.get_scan(max_range_m=4.5)` only when `detections_fn(frame)` is not None, then updates the inventory under `MissionRunner._lock` (the lock every reader takes) and drops a frame that lands after the mission ended, before its reads (`_ended()`, the rule `_finish` uses; 3.55). `_finish()` logs `summary()`, which may not raise on the way to the stop, and calls `inventory_sink(report)`. With `inventory_sight` on, a find takes `_hold_capture()` and `_join_sight()` instead (3.460.C, below) |
| `control/stairs_eval.py` | 3.244: the stairs watch's scorer, reached as `perception_eval stairs run|report`. `load_manifest()` refuses a frame set with no `manifest.json` or a frame whose bytes differ from its pinned SHA-256; `run()` asks YOLOE the brain's whole class list at `FLOOR_CONFIDENCE` 0.05 and keeps each stairs box's confidence and floor-contact range and the call's ms, gate-free (a frame with no tilt is skipped unless `--no-tilt-ok`, the public pilot); `report(saved, gate)` judges H1-H5 (a frame fires on a stairs box at or over the gate that was placed on the floor; false stops merge within `STOP_MERGE_S` 5 s; latency judged only on a Jetson host; a bar with no frames is `pending`; a manifest with `"house": false` is labelled NOT THE HOUSE on every line); `pilot_report()` sweeps gates. The capture side is `tools/rover/stairs_capture.py`. |
| `control/perception_eval.py` | P3's corpus scorer: `score` and `compare` subcommands (3.244: `stairs ...` is handed to `control/stairs_eval.py`). Reads each walk's `labels.json`; refuses a walk without one. 3.178.B: `score --watch default|a,b,...` (through `brain.watch_list.normalise`; needs `--detector crops:yoloe`, the shipped shape) runs the list pass (refused before any walk on another detector; an empty list is refused); each `FrameScore.watch` keeps the frame's sightings, the saved config names `watch` (None when off) and `watch_by_walk` (the list each walk ran with, less an item naming its target) and the label gains `[watch <items>]`, so `compare` tells list on from off; `format_watch` sums sightings per item, unjudged. |
| `control/identity_eval.py` | 3.48: rescores saved `perception_eval` records against today's `labels.json` (counting flips and uncovered frames), adds the cloud's recorded `navigate.target_visible` as a row (only the frames it was asked about, and the command prints how many: 3.76 N1, a never-asked visible frame counted as a cloud miss), and counts YES on the cloud's confabulations, at a fixed gate per model. Measurement only; nothing in the mission path reads it. |
| `tools/jetson/bench_identity_llama.py` | 3.48 amendments 1-3: one GGUF VLM under llama.cpp's `llama-server` (CUDA, `--cache-ram 0`) on the Jetson, asked `VlmDetector._locate()`'s prompt on each frame; scores P(it localises) from `top_logprobs` at the step the reply commits (deferring through a bare `[` and whitespace; a bare `{"bbox_2d": ...}` object read at its opening step), and records end-to-end latency, time to the deciding token, the drop in `MemAvailable`, unparsed replies and failed calls. Writes records `identity_eval` scores. 3.58: `--stop-at-decision` streams the reply and closes the connection at the deciding token (`decision_reached`, the point past which `p_localised` reads nothing), recording the client-side time to it; a mid-stream error or a cut stream is one failed frame. `compare_decisions` matches two records files frame by frame. Measurement only. |
| `tools/jetson/headroom_identity.sh`, `tools/jetson/perception_loop.py` | 3.58: 3.33's headroom window on the board (split simulator, robot server, brain, the ROS container with SLAM + nav2 goals, ONE perception pipeline at 4 Hz, desktop off, 15 W) plus `bench_identity_llama --stop-at-decision` resident for the window; samples `MemAvailable` every second, the wheel loop's late ticks, `tegrastats`, OOM events (one per `Killed process` line); perception's p90 from the window's frames only; every wait bounded; stops `picar-local-vlm` and refuses a busy :8090 (3.76 P1: a G4 container left running answered for the run's bridge); tears down and restores the desktop. `tegrastats` on JetPack 6 prints no throttle text, so `throttle_lines` is always 0: thermal headroom is read off temperature. `perception_loop.py` is 3.33's board script, now in the repo. |
| `service/local_vlm/server.py` | 3.80.B: the local VLM service, a FastAPI app on loopback. `create_app(make_driver, ...)` loads the driver off the event loop, watches it once a second, and ends the process (`_exit_on_death`, exit 3) half a second after it finds the driver gone; `main()` reads the environment and runs uvicorn. Y18 (3.309): `MissionTraceMiddleware` holds the brain's `x-mission-id`, each question logs one line (`<question> '<target>': <status> in <ms> ms`) carrying it, and `_serve()` installs the servers' `configure_logging()` handler with uvicorn's own logging config off (`log_config=None`), so uvicorn's lines carry it too (the operations spec has the trace). See "The local VLM service" below. |
| `service/local_vlm/driver.py` | `EdgeDriver`: one resident `edgellm_identity` process (TensorRT Edge-LLM), one request at a time under a lock; `ask()` writes the frame and a request file, reads the token stream to the deciding token or the deadline, cancels, and drains the cancelled tail in the background. `DIRECTION_PROMPT`, `direction_of()`, `parse_box()`; `DriverGone`. The prompt, request file, stopping rule and score are imported from `tools/jetson/bench_identity_llama.py` and `tools/jetson/bench_identity_trt.py`, not copied. |
| `brain/local_vlm.py` | 3.80.C: the brain's client, `LocalVLMClient` (`ask`, `direction`, `healthy`, `close`), `LocalVLMAbsent`, `model_size()` (the size the model sees a frame at, for a box's fractions) and `vlm_copy()` (3.308.B: the area-preserving 640x480 copy). |
| `tools/jetson/edgellm_identity.cpp`, `tools/jetson/build_edgellm_identity.sh`, `tools/jetson/patch_edgellm_trt103.py` | 3.78: the driver's source, and the script that builds Edge-LLM with it on the board. Two layouts, read from the tree: v0.12.1 on JetPack 7.2.1 (3.385.D: `examples/cpp`, CuTe DSL on, CUDA 13.2, no patch; the binaries and the plugin are linked to the v0.9.1 paths below, so the service and benches need no change) and v0.9.1 on JetPack 6.2.1 (`examples/llm`, patched by `patch_edgellm_trt103.py`). Under v0.12.1 the driver turns off the runtime's encoder embedding cache, which keeps every new image's encoder output on the GPU up to 256 MiB (2 MiB a frame here, 3.385.D diagnosis); `EDGELLM_ENCODER_CACHE_MB` sets a budget instead, and `EDGELLM_IDENTITY_INFO=1` lets the runtime's INFO log through for a diagnosis by hand (those lines land on the protocol stream). |
| `tools/jetson/systemd/picar-local-vlm.service`, `tools/jetson/install_services.sh` | The board's unit for the service, and the script that installs it. The script leaves it as found; `PICAR_LOCAL_VLM=1` enables and restarts it, after the stack answers (3.385.F). |
| `tools/jetson/vlm_hold.sh` | 3.108: sourced by board benches; `vlm_hold` / `vlm_restore` hold the service off for a run and put it back as found. |
| `tools/jetson/bench_local_vlm.sh`, `tools/jetson/bench_local_vlm.py` | 3.80.B's acceptance (B1-B6) on the board: the 299 pinned frames, the deadline and the driver-death checks, asked through the service's HTTP API under its own `picar-local-vlm-bench` unit. |
| `control/target_probe.py` | Pre-flight for a target string: firing rate and peak probability over a fixed random sample of existing frames. |
| `tools/contact_sheet.py`, `tools/label_prepass.py` | Labelling aids for a walk's `labels.json`: contact sheets to adjudicate by eye, and a two-opinion pre-pass (OWLv2 against the shipped tier) that bounds what needs eyeballing. One-off evaluation helpers; the recordings domain owns `labels.json` itself |
| `tools/clip_rooms_eval.py` | 3.51's early read on room recognition: the whole frame through `ClipScorer`'s RN50 against seven room prompts (`score`, timing the encode), and `report` (accuracy, macro, agreement with the cloud's recorded `room_guess`, causal smoothing) against each walk's `room_labels.json`. Measurement only; not on any shipped path. Results and labels in `docs/evaluations/` |
| `tools/clip_rooms_fewshot.py` | 3.54's few-shot room recognition: whole-frame RN50 embeddings (`embed`, timed), leave-one-walk-out nearest-centroid over K evenly spaced reference frames per room (`predict`), and `report` (accuracy, macro, the cloud comparison, a 5-frame vote, cost) against `room-labels-3.51.json` + `room-labels-3.54.json`. Measurement only; not on any shipped path |
| `tools/steer_check.py`, `tools/yoloworld_crops.py` | Historical evaluation scripts: does the tier act on what it sees (Phase G, against recorded frames), and YOLO-World as a crop source for CLIP. Kept as the record of the measurements they made; not on any shipped path |
| `tools/jetson/bench_perception.py` | Per-frame time split into detector pre/infer/post, CLIP GPU and CLIP CPU, over `tools/jetson/bench_frames.json` (60 pinned frames + 3 warm-up). |
| `tools/gpu/` | **Historical.** The rented-GPU runs of P7 (whole corpus on an A10G, 2026-09-11/12). They are not on any current path. Read `PLAN-onboard-perception.md` P7 before re-using them. 3.76 P3: an AWS failure now stops `ec2.sh` (it read as "no instance", so `down` left a GPU billing); a failed `up` names the instance it left running; `eval_host.sh` arms its 4 h dead-man switch before the corpus step and says "armed" only if it took; `run_matrix.sh` reaches the box with its arguments (it never ran as committed); `pacing_sweep`'s stub future answers `exception()` (its async rows recorded no calls). |
| `tools/hailo/` | **Historical, closed.** The Hailo compile loop (P6, P14-P16), which showed OWLv2 does not allocate on a Hailo-8L. The Hailo path is closed (architecture spec), so do not fund a re-run. `tools/hailo/README.md` explains how it works. |
| `requirements-perception.txt` | The optional install: `ultralytics`, `open_clip_torch`, `torch`, `torchvision`, `transformers`, `scipy`. |

**`PerceptionPipeline.perceive(frame)`, in order:**

0. One frame at a time per pipeline (3.76 L1): a frame arriving while
   another is still in the models -- one B3.2's guard gave up on, often a
   new target's first frame encoding its text -- is `unavailable` ("the
   previous frame is still in perception") at once, never waited on --
   unless that frame has been in the models past `BUSY_WEDGED_S` (60 s; a
   first frame's text encode runs at most two 20 s children), when
   `PerceptionWedged` is raised out of `perceive` for B3.2 to count, as a
   hung tick was. A busy frame breaks runs as any `unavailable` one does.
1. Read `pan_deg`, `tilt_deg` from the frame; base64-decode `image_base64`
   (failure -> `unavailable`).
2. `detector.detect(image, confidence)`; plus `proposer.propose(image)` boxes
   if a proposer is set. Any exception -> `unavailable`.
3. Crop rule (`_crops`): `label_gate` keeps only boxes labelled with the
   target's COCO word; `soft_gate` keeps labels in the CLIP-text accept set;
   `low_confidence` keeps all. Sort by area, keep `max_crops`. None left ->
   `absent`. A text-prompted detector (`OpenVocabCropSource`: YOLOE labels
   every box with the whole target text) refuses `label_gate` unless that
   text is the COCO word, and `soft_gate` unless it is in the accept set or
   a proposer's regions pass; `auto` takes `low_confidence` for it unless the
   target is its COCO word (3.76 L1: a multi-word target lost every box).
4. Score each crop with `scorer.score(image, box, (target,) + distractors)`;
   a wrong-length answer or an exception -> `unavailable`.
5. Gate: best candidate by `probability` (softmax of scores x 100); `>=
   match_probability` -> `detected`, else `absent` with candidates kept.
   If `match_margin` is set, gate on `margin` instead.
6. Bearing: `(box.centre_x / width - 0.5) * hfov_deg + pan`, width from
   `frame["image_width"]` or read from the JPEG header; no tilt correction.

With the shipped YOLOE, `detector_for()` wraps `YoloE` in
`OpenVocabCropSource`, which sets the target as YOLOE's text prompt and
returns its boxes labelled with the target string; YOLOE's own threshold
(0.05) applies and the pipeline's `confidence` is not applied again.

### The local VLM service: where each fact lives

The local VLM is a separate service with no domain of its own: its home is
this spec, and its what and why are in the
[architecture spec](../../perception/ARCHITECTURE.md) ("The local VLM: a
separate service, asked before the cloud"). This spec owns the server, the
driver, the client, their environment and how the service is run. What
other domains own is linked, not copied:

| Fact | Where |
|---|---|
| The server's routes and statuses; the client | "Interfaces" below |
| Environment variables and constants | "Parameters and configuration" below |
| Running it, checking it, holding it off | "Procedures" below |
| What a score means: yes, no, undecided; the count of unable answers; when the cloud is asked at arrival | [policy](../policy/ENGINEERING.md), "Arrival through the local tier (3.80.C)" |
| A frame's question, the box and the steer; the direction question | policy, "Every frame's question through the local tier (3.80.D)" and the paragraphs after it |
| An arrival on its sighting's frame, and the sighting that asks no box (3.272.B) | "Interfaces" below, "One VE answer per arrival frame" |
| The tier held down while absent, the probe, `stats.local_vlm` | policy, "A local VLM held down while absent (3.152)" |
| The `tier_local_*` keys' behaviour | policy, "Parameters and configuration" |
| The twin's Local VLM row and the operator line | [twin](../twin/ENGINEERING.md), "Interfaces", the `GET /mission/status` row (`renderLocalVlm()`) |
| Installing and updating the board's units; the env file; the service worktree | `tools/jetson/README.md` section 5 |
| The board lock the benches run under | [operations](../operations/ENGINEERING.md), "Procedures" (the board-side check) |
| Closing the client with a mission | [mission](../mission/ENGINEERING.md), "In-process" (`discard()`) |

## Interfaces

**The local VLM service (3.80.B):** `service/local_vlm/server.py`, its
own process on `127.0.0.1:8005` (`LOCAL_VLM_PORT`), systemd unit
`picar-local-vlm` (`OOMScoreAdjust=1000`; `tools/jetson/README.md`
section 5). It keeps 3.78's `edgellm_identity` driver resident
(`service/local_vlm/driver.py`) and asks with 3.78's own prompt, request
file, stopping rule and score, imported from
`tools/jetson/bench_identity_llama.py` and `bench_identity_trt.py` so the
service cannot drift from what was measured. `tools/jetson/bench_local_vlm.sh` (3.80.B's acceptance) installs its own `picar-local-vlm-bench` unit and env file, stops the production unit for the run and starts it again after only if it was running (3.76 P1: it deleted the production unit and rewrote its env file).
* `GET /health` (open, never secret-gated): `service` (`local_vlm`),
  `ready` (the driver is alive and has loaded), `alive`, `load_s` (null
  until loaded), `served` (requests answered), and from `main()` `engines`
  (the engine directory) and `pid`. It answers `ready: false` while the
  engines load (the load runs on a thread, not the event loop).
* Request body, both POST routes: `image_b64` (a base64 JPEG, at most
  `MAX_IMAGE_B64` 4,000,000 characters; not base64 or not a JPEG is a 400),
  `target` (1-200 characters), `deadline_s` (default 3.0, at most
  `MAX_DEADLINE_S` 30), `box` (default false). Both are gated by
  `require_secret()` (header `x-app-secret`), inert when `APP_SHARED_SECRET`
  is unset or empty; `robot/secret_gate.gate_admits()`: a non-ASCII secret in
  either form, a blank one admits no one, and `create_app()` refuses a secret
  with no UTF-8 bytes before the driver starts (3.267 open work 7). A 503 on either means not ready or the driver gone.
* `POST /identity` `{image_b64, target, deadline_s}` (secret-gated):
  `status` `answered` with the raw `score`, or `timeout`, `unparsed`,
  `busy`, `error` (each an *unable* answer). 503: absent.
* 3.80.F: `POST /direction` (same body, `box` ignored) asks
  `driver.DIRECTION_PROMPT`: one line, "Move: <word>", the word one of
  `left`, `right`, `forward`. The word follows a lead-in because VE's
  reduced vocabulary keeps the space-led ` left`/` forward` but not bare
  `left`/`Left`/`forward` (bare `right` survives), so a reply opening with
  the word could only say right. The reply is read at the first generated
  token that is a prefix of one word (`_option`); `direction_of()` sums each
  word's probability over that step's top-20 alternatives: `probs`, `mass`
  (their total), `direction` (the largest) and `p` (its share). `answered`
  when `mass` >= 0.5, else `unparsed`; a reply that ends with no word is
  `unparsed` (`error` when the driver's end line reports a failure); `timeout`, `busy`, `error` and 503 as `/identity`. At most 8
  tokens; cancelled at the word.
* 3.80.D: `box: true` (a sighting) reads a reply that decides yes on until
  its first JSON object with a well-formed `bbox_2d` closes, then cancels;
  the reply adds `box` `[x1, y1, x2, y2]` (the model's pixels) and
  `decision_ms`. The score is the one read at the deciding token, so it
  equals the reply without `box`. A no ends at the deciding token as
  before; a deadline after the decision returns `answered` with the score
  and `box` null.
* One request at a time. The driver's cancel check reads stdin, so only
  `C` is ever written while a request runs, and a request with under
  0.1 s left when the runtime frees is `timeout` without being sent (a `C`
  right behind its path could sit in the driver's stdin buffer unseen).
* A reply returns at the deciding token or at `deadline_s`, whichever is
  first. The cancelled tail (up to the next token, or the end of a
  prefill, ~1 s) is drained in the background with the runtime held, so
  the next request can be `busy`. A driver that does not end a cancelled
  request in 3 s is killed.
* A dead driver ends the process with exit 3 half a second later (so the
  request that found it gets its 503); a caller must also read a dropped
  connection as absent. systemd restarts it after 30 s, three times in
  15 min at most (`StartLimitBurst=4` counts the first start too),
  `OOMPolicy=continue`, `KillMode=mixed`.

**The brain's client (3.80.C):** `brain/local_vlm.py` `LocalVLMClient(url,
target, secret, deadline_s, frame_640)`, built per tiered mission by
`control/brain_server.py` `_local_identity_fn()` when `tier_local_vlm_url`
(env `LOCAL_VLM_URL`) is set; the secret is `LOCAL_VLM_SECRET`, else
`APP_SHARED_SECRET` for a loopback URL only (none for any other host). `ask(frame)` sends the frame's `image_base64` (re-encoded
to JPEG with Pillow when it is not one) and returns the service's dict. With
`frame_640` (3.308.B, `tier_local_frame_640`, env `TIER_LOCAL_FRAME_640`, off)
every question sends `vlm_copy(jpeg)`: a frame over `FRAME_AREA` (640 x 480
pixels) is resized, same aspect, to at most that area (1280x720 becomes
738x416, 391 image tokens instead of 480); a frame at or under it, or one
Pillow cannot read, goes whole. YOLOE + CLIP and the brain keep the full
frame, and `box_frac` is a fraction of the image, so it is the same on either.
A
refused or dropped connection or a 503 raises `LocalVLMAbsent`; the client's
own timeout (`deadline_s` + `TAIL_S` 2 s, the cancelled tail B6 measured)
returns status `timeout`; any other non-200, or a frame with no image,
returns status `error`. `ask(frame, box=True)` (3.80.D, every frame's
question; the brain passes `functools.partial(client.ask, box=True)` as the
policy's `local_sighting_fn`) adds `box_frac`: the box over the size Qwen2.5-VL
saw the frame at (`model_size()`, its processor's `smart_resize`: each side
to a multiple of 28, the area held between 128 and 512
image tokens of 28 x 28 pixels each (3.80.I; the 7.2.1 build's cap is 391,
"The board's engine VE"); 640x480 is seen as 644x476,
1280x720 as 840x448), clipped to [0, 1]. The board's engine VE keeps 17,920
of Qwen2.5's 151,665 output tokens (3.78 amendment 5,
`tools/jetson/edgellm_vocab_map.py`): a reply needing a token outside them
must re-check that list.
`direction(frame)` (3.80.F) posts to `/direction` with the same rules, and
returns status `unsupported` on a 404 (a service from before 3.80.F).

**One VE answer per arrival frame (3.272.B).** VE serves one request at a
time, and on the tick the arrival rule completes the tiered policy has often
already sent that frame's sighting (3.272.A: the arrival's question waited
1.9-2.0 s behind a yes read on for its box, then asked the same question
about the same pixels again, 0.78 s, the same score). Two rules in
`brain/tiered.py`:

* **No box on an arrival frame.** `MissionRunner._guarded_vision` hands the
  policy the robot's `get_scan`, cast to `ARRIVAL_SCAN_RANGE_M` (the radius
  + 0.5 m), each tick (`set_scan_reader()`; `close()` drops it). The read
  runs inside the vision call, only on a frame whose sighting is about to be
  asked with the target detected and centred. A frame
  question asks `box=False` (`_Question.box`, passed over the partial's
  `box=True`) when `_arrival_frame()` holds: perception DETECTED the target,
  the camera unpanned (perception's and the frame's `pan_deg`), the bearing
  within `ARRIVAL_CENTRE_DEG`, and the scan's median at that bearing
  (`ArrivalCheck._window`) within `ARRIVAL_RADIUS_M` and one surface
  (`ArrivalCheck._is_edge`) -- the arrival rule's geometry without its
  streak, so the frame holds the arrival or is one frame from it. VE then
  returns at its decision. No reader, an unusable scan or a reader that
  raises asks for the box, as before; a local-led arrival (VE's box is its
  bearing) is never such a frame, since perception does not detect it.
  Counted in `stats.local["sighting_no_box"]` when sent. Known consequences:
  the radius and centre are `brain/arrival.py`'s constants, which the
  agent's `ArrivalCheck()` is built with (an `ArrivalCheck` given others
  would drift from this); and the yes such a sighting lands is unlocated, so
  on a later frame where perception misses at close range it gives the
  arrival no local bearing (explore's `ArrivalCheck` clock), where a boxed
  yes would have carried the streak on as local-led (and then to the cloud,
  3.80.O): the streak starts again instead.
* **The arrival reuses its frame's sighting.** Every frame question records
  its frame (`close()` drops the last one) -- the frame's `image_base64` object itself, which the runner's
  copy of the frame shares and a frame decoded apart never does (held, its
  id is never reused; one object is one set of pixels), and for a frame with
  no pixels the robot's `metadata.seq` (never for a frame with pixels: a
  seq starts again with the robot server; the board's sim frames have none)
  -- and, before `local_done`,
  its reply (`_Question.got`); the last one is `_sighting_q` (either mode).
  `confirm_local()`, after its usual wait and the abandoned and tier-turn checks but before the "previous check still out" gate (no call is made, so VE need not be free), takes that reply
  (`_sighting_reply()`) when it is about the same frame, in this mission
  (`epoch`), under the same client generation, and `answered` with a numeric
  score: the verdict is `_local_verdict(reused=True)`, the same thresholds,
  `local_reused: true`, `local_called` still true (the frame was asked), not
  counted in `local_calls` (the arrival's own calls), counted in
  `stats.local["reused_sighting"]`; the simulator's overrule of a no
  (`_sim_over_local_no`) applies as before. A band score is reused and stays
  undecided; an unable reply (`timeout`, `unparsed`, `busy`, `error`) is not
  reused and VE is asked again. Sound because the two questions are one
  prompt (`request_doc`) and the score is read at the decision with or
  without a box (`driver.py` `_stream`).
* Bars B1 and B2 (`tests/test_arrival_reuse_3272.py`,
  `evaluations/vlm-latency-3272/sweep_b2.py`); the board's B3-B4 are
  3.272.BJ. Band answers re-asked a step apart (3.272.A's H3) are not
  changed.
`healthy(timeout=PROBE_TIMEOUT)` (3.152; httpx phases summing to `PROBE_TIMEOUT_S`, 0.8 s, amendment 1) GETs the free `/health`
and is True only for a 200 whose `ready` is true; a refusal, an error, a
slow reply or `ready: false` is False, and it never raises. The brain
passes it as the policy's `local_health_fn`. The
thresholds are the policy's
([policy engineering](../policy/ENGINEERING.md)).


**`Perception.as_dict()`** (published as the scene's `_perception` and on
`GET /mission/status` as `perception`): `status`, `crop_source`, `reason`,
`synthesised`, `pan_deg`, `tilt_deg`, `tilt_known` (3.365: false when the frame carried no tilt and `tilt_deg` reads 0.0 for it; since 3.374.B the field defaults to false, so a `Perception` built outside `perceive()` claims no tilt), `bearing_deg` (degrees, negative left,
null when unmeasurable), `match_margin`, `match_probability`, `similarity`,
`label`, `candidates`, `box_share` (3.91.C: the best box's area as a share of the frame, null with no best box or no frame size), `best_probability` and `best_label` (3.359: the strongest crop scored for the target, by P, even on an `absent` frame, whose crops are kept but has no `best`; null with no crop -- the mission debrief's "how close it came"), `box` and `image_size` (3.365: the best box in pixels `[x1, y1, x2, y2]` and the frame's `[width, height]`, null with no best box or no frame size; `brain/floor_eye.py` `target_floor_range` casts the box's bottom-centre onto the floor for a target under the lidar's plane).

**Protocols:**
`Detector.detect(image: bytes, confidence: float) -> Sequence[Detection]`;
`CropScorer.score(image: bytes, box: Box, texts: Sequence[str]) -> Sequence[float]`;
`RegionProposer.propose(image: bytes) -> Sequence[Box]`;
`TextScorer.text_similarity(anchor: str, texts) -> Sequence[float]` (optional).

**Factories:**
`pipeline_for(target, *, weights="yoloe-11s-seg.pt", clip_model="RN50", device=None, floor_mask=False, segmenter=DEFAULT_SEGMENTER, watch=(), **kwargs)`
raises `PerceptionUnavailable` naming the pip command when a library is
missing. Before it loads it waits until no `PerceptionPipeline.perceive` is
in flight in the process (a Stop cancels the loop, not the tick thread still
inside the ended mission's frame), up to `PERCEIVE_WAIT_S` (30 s, then it
builds anyway with a warning; frames given up on are not waited for again), runs `gc.collect()` and, when torch is already
imported and has CUDA, `torch.cuda.empty_cache()` (3.81.E), so the previous
mission's models, released by its policy's `close()`, are gone before the
next are built. `PerceptionPipeline(detector, scorer, target, *, hfov_deg=66.0, match_margin=None, match_probability=0.8, distractors=DEFAULT_DISTRACTORS, max_crops=None, crop_path="low_confidence", proposer=None, affinity_k=8, confidence=None, watch=())`.

**Sim frames.** `FrameReportedPipeline` reads `frame["detections"]`, a list
of `{label, bearing_deg, distance_m}` written by `sim/grid_world.py`
(bearing of the visible part via `renderer.visible_bearing`). No key ->
`unavailable`; no label containing the target -> `absent`; else `detected`,
nearest first, `synthesised: true`, models named `sim ground truth`.
`distance_m` is used only to order matches; arrival never reads it. When
the frame carries `image_size` (`SIM_DETECTION_BOX=on`, 3.374.B) each
detection's `box` (pixels) becomes the candidate's box, the `Perception`
takes the size, and the frame's `tilt_deg` with `tilt_known: true`; else a
unit box and no size, as before. Sim
frames carry `pan_deg` since 3.46 (the inventory composes it), but the
`Perception` this builds leaves `pan_deg` at 0, while the bearings are camera-relative (cast along
`GridWorld.view_angle()`). Arrival's panned-camera refusal therefore never
fires in the sim (policy ENG, Known gaps).

**Inventory** (3.46). `GET /mission/inventory` on the brain returns
`{"inventory": null}` before any mission, else
`{"inventory": {"reported": [...], "candidates": [...], "counts": {...},
"params": {...}, "map_id", "frame_id", "carried_from", "carry_seq",
"mission", "mission_id", "outcome", "room_labels"?}}` (`room_labels`: 3.70
S4's saved label block, present after a survey or when carried; mission
ENG). A landmark is
`{id, label, x_m, y_m, belief, reported, disputed, hits, misses, votes,
room, first_step, last_step, points, carried}` in the map frame of
`WorldInterface.get_pose()` (x east, y south). `GET /mission/status` carries
only `inventory: {frames, observations, unplaced, no_pose, landmarks,
reported, carried}`.

**Carried across missions** (3.50.D5). The inventory accepts frames by the
pose's `frame_id` when it holds one (so a container restart onto the same
saved map keeps recording), else by `map_id` as before. On a mission's
first usable pose the runner (`_seed_inventory()`, the lookup outside its
lock, once) asks `inventory_prior(frame_id)` -- the brain server sets it to
`InventoryStore.latest_for` -- and `Inventory.seed()` starts the mission
from that report: each landmark with belief at least `CARRY_MIN_BELIEF`
(0.5) as one point at its saved position, its belief and its votes (kept
in `Landmark._carried_votes` beside this mission's looks as weights scaled
to total at most `CARRY_WEIGHT`, 20, never rounded, names lower-cased; the
saved label first so a tie keeps its name; `votes` adds them, `hits` adds
their rounded total; a merge of carried parts weighs no more than the
heavier part),
`carried: true`; a new sighting within `MERGE_M` joins it. Nothing is
carried with no `frame_id` (the simulator's own world), with no report on
it (3.70 S4: the inventory then takes the frame at once, `Inventory.adopt()`),
or once recording has begun; the report names `carried_from` (the
mission id) and `carry_seq` (the carried report's plus one, 0 with nothing
carried; `carry_seq_of()` is the one parsing rule). Each mission saves
what it carried plus what it saw, so the chain's head -- the highest
`carry_seq` on the frame, mtime between equals, never the clock alone -- is
all a next mission needs. A lookup that raises (a directory that cannot be
listed, a save still in flight past `PENDING_WAIT_S`) detaches the
inventory (`Inventory.detach()`: its `frame_id` cleared), so a mission that
could not read the chain never becomes its head. Seeding never gives up:
nothing is recorded before a usable pose either, so nothing reaches the
frame unread. On frames with no detections the pose is read for it at most
every `SEED_EVERY_S` (2 s on either the wall clock, `seed_wall_clock`, or the
mission clock: a simulated clock can stand still or run fast); a frame with
detections reads
the pose anyway. Without `inventory_prior` (sweeps, harnesses) nothing extra
is read. Since 3.172 F5, right after the seed (`_recall_carried()`, under the
lock) the carried landmarks named as the target (`MissionMemory.names_target`)
with belief at least `REPORT_BELIEF` go to explore's `recall_from()`, best first
(since 3.175.B: newest sighting first by `seen_seq`, one with none last, then by
belief), less those this target's finds already found empty (3.460.C,
`not_found`, below); none for a survey. Since 3.205, when any landmark was carried, the
agent is first told the map is carried (`_mark_carried_map()`, explore's
`carried_map()`; an agent without it is not told), so explore's re-search by
sight may fire with no recall. `MissionRunner(..., inventory=True, detections_fn=None)`:
`detections_fn(frame) -> [{label, bearing_deg}] | None`, bearings off the
camera axis; None means the detector did not run on that frame, so no
miss is inferred from it.

**A real detector's sightings** (3.460.B; a find with
`inventory_sight` on passes them, 3.460.C below). `Inventory.observe(..., asked=None, floor_camera=None)`:

* `asked`: the names the detector was prompted with, spelled as its
  detections are labelled. A miss counts only for a landmark whose names were
  all asked: its reported name, and any other holding `DISPUTE_SHARE` of the
  votes the two share (`Landmark.names()`). Names are compared whole, lower
  case, single spaces: "red backpack" is not "backpack". A landmark not asked
  for is passed over before the stale hold, so its score, pending miss and
  miss viewpoint are untouched. None (not given): every name counts, as
  before. Empty: none does.
* `floor_camera`: `floor_eye.floor_camera_of(config)`. With it, a detection
  carrying `box`, `image_size`, `tilt_deg` and `tilt_known` (as `Perception`
  reports them) is also ranged by the floor under its box
  (`floor_eye.target_floor_range`), and `_range_of()` picks:

| Floor contact | Lidar | Placed by |
|---|---|---|
| no cue (no box, camera or known tilt), or at the horizon | a return | the lidar |
| within reach (`max_range_m`, 1.8 m) | more than `arrival.FLOOR_PAST_M` (0.30 m) past it | the floor contact |
| within reach | otherwise | the lidar |
| beyond reach | within `FLOOR_PAST_M` of it | the lidar, unless the box's top cast at that range is under `LIDAR_PLANE_M` (0.12 m, the scan plane): then no beam met it and it is a bearing. A top cut by the frame decides nothing |
| beyond reach | farther from it, either way | nothing: a bearing |
| within reach | no return, or dropped by the edge gate | the floor contact; under the gate, nothing when it lands more than `FLOOR_PAST_M` past every return there |
| beyond reach, or no cue | no return | nothing: a bearing |

  A box within `ARRIVAL_BOTTOM_PX` (2 px) of the bottom of the frame is cut:
  its cast is only the most its range can be. It is placed by a lidar range up
  to `FLOOR_PAST_M` past that, else left a bearing; never by the cast.
  A bearing with no range spares its landmark a miss, as before.
* A landmark row then also has `height_m` (its top above the floor, from the
  box's top row at the range used) and `range_from` (`floor` or `lidar`, that
  range), from its newest sighting under its own name whose box top is in the
  frame. Reported only; nothing decides on the stored values. Both keys are absent
  otherwise, so a report made without a camera is as before. `seed()` carries
  the pair, and a saved row without a sound one seeds as before.
* **What counts as a look** (3.460.C, `read_perception()`). With
  `inventory_sight: on` a find's inventory is fed by the `_perception` its own
  frame came back with, joined to that frame's pose and scan
  (`docs/engineering/mission/ENGINEERING.md`, "Perception into the
  inventory"). `frame["detections"]` is not read. Each frame counts once in
  the report's `sight_frames`, by what it came to:

| Answer | `sight_frames` | In the inventory |
|---|---|---|
| no scene: a timeout, a wedged model, any raise; a late answer goes nowhere | `no_answer` | nothing |
| a scene with no `_perception` | `no_perception` | nothing |
| `unavailable`, or a status it does not know | `unavailable` | nothing |
| `detected` with no finite bearing | `no_bearing` | nothing |
| `detected`, and a VLM said no to it (`_tier.candidate_refused`) | `refused` | nothing |
| `detected` | `seen` | a sighting under the target's own text; no miss for anything (`asked` empty: perception reports one best box) |
| `absent`, with no crop or a best P under `ABSENT_FLOOR_P` (0.05) | `absent` | a look for the target's name alone |
| `absent` at or above the floor, or with crops and no score that reads | `borderline` | nothing |
| a sighting or a look with no capture of that frame | `no_capture` | nothing |
| the same, and the body or the camera's pan moved | `moving` | nothing |
| the same, and the picture (`captured_at`) was joined already | `repeat` | nothing |
| the same, and the pose was unusable or on another map | `no_pose` | nothing |
| a raise on the way in | `failed` | whatever was in before it |
| anything after the mission ended | not counted | nothing |

  A look with no usable scan misses nothing (`observe()`, as before), and a pan
  that is not finite is no capture. Three
  `absent` answers look like a real look and are not told apart: a black or
  covered picture, a small target crowded out by the crop cap, and a thing
  under the picture or too far to make out. 3.460.E measures them.
* **Whose sighting it is** (3.460.C, M226, `_kept_name()`; only with
  `Inventory(sight=)`). A find asks for its target's words. A landmark within
  `MERGE_M` whose label ends in them, as whole words, keeps its name and takes
  the sighting: "backpack" seen at "red backpack" is a look at the red one. A
  landmark of the exact name there comes first, then the nearest. The fuller
  name still votes on a shorter one within `RELABEL_M` ("red backpack" seen at
  "backpack"). When neither name ends in the other's words ("cup" and
  "cupboard", "phone" and "phone charger") the sighting makes its own landmark
  there, however near (M227): on a find every sighting has the target's name,
  so it says nothing about the thing beside it. Two limits. A plain backpack
  within `MERGE_M` of the red one's place refreshes the red one, until a find
  for "red backpack" looks there and ages it. And two names for one thing
  ("couch", "sofa") are two landmarks.
* **A place a find cannot age** (3.460.C). A find recalls a landmark whose label
  contains its target, but a miss needs every one of its names asked. So a
  landmark the miss rule passes over, whose label contains an asked name, gets
  `not_found: {target: carry_seq}` when two looks that asked for it, from two
  places (`_new_view`) and by the miss rule's geometry (`_looked_at()`), did not
  see it. Belief, pending miss and miss viewpoint are untouched.
  `not_found_here()` is the one rule for reading it: `_recall_carried()` and
  `last_seen.recall_order()` pass the landmark over for that target until its
  `seen_seq` is newer. At most `NOT_FOUND_MAX` (8) targets, the oldest dropped
  first; carried by `seed()`; in a merge the newer entry for a target wins and
  one older than the merged `seen_seq` goes; a sighting under the landmark's
  own label clears all of it, one under another name clears the targets that
  name contains. Its row key is absent when empty.
* **Who fed it** (3.460.C). `Inventory(sight=SIGHT_PERCEPTION)` marks the report
  and every landmark it places, or looks at without seeing, with
  `sight: perception`. The landmark's mark is
  saved, carried by `seed()` whoever feeds the next mission, and kept by a
  merge. No mark, no key. `InventoryStore._save()` uploads no report that has
  either (`from_perception()`, asked after a callable report is built): the
  local file is written and S3 is not called.

**Health fields** (`GET /health` on the brain): `perception_available`,
`perception_detector`, `perception_clip_model`,
`perception_match_probability`, `perception_match_margin`,
`perception_crop_path`, `perception_floor_mask`, `tier_corroboration_bar`.

**Corroboration** (`_tier.corroboration`): `verdict` in `corroborated`,
`unclear`, `no_claim`, `unavailable`; `claimed`, `bar`, `local_probability`
(max over all candidates, not the gated best), `enforced: false`. Counted in
`_tier.stats` as `claims`, `corroborated`, `verdicts`.

## Parameters and configuration

**The detector choice.** The text-prompted detector is YOLOE (Ultralytics),
promoted in P22. P23 pinned the small `yoloe-11s-seg.pt` on all 1234 frames
of the then-labelled corpus. On the 365-frame subsample P22 had used, `26l`
led (91% vs 90% at 3 FP). On all 1234 frames the order inverted: `11s` 82%,
`v8l` 74%, `26l` 72%, `26x` 69%. `11s` also had the fewest false positives
at the 0.8 gate (2) and the lowest latency (139 ms vs 296 ms for `26l`).
The verifier is OpenAI CLIP RN50 via `open_clip`.

**The survey's room cut: doorways first (3.70.S8, `room_label_doors`,
default off).** Written here because the mission spec, which owns the
survey's `RoomLabeller` (`brain/room_labels.py`), was held by 3.263 when S8
landed; owed to mission ENG, beside `room_label_mode` (3.70's section file,
"3.70.S8"). With the key on (`MissionRunner(room_label_doors=...)`,
`RoomLabeller(doors=True)`) both asking and `layer()` cut with
`segment_doors()` instead of `segment()`: `door_cells()` marks a free cell
as a doorway when it lies on a wall-to-wall chord (occupied, or `CELL_NOGO`,
at both ends; a run ending in unknown floor or at the map's edge is not one)
of at most `DOOR_CHORD_M` 1.05 m, the floor is wider than that within
`DOOR_DEPTH_M` 0.45 m on both sides along the passage (a gap in a wall, not
a corridor), and both jambs go on as occupied for `DOOR_JAMB_M` 0.6 m beyond
the gap (a wall, not two pieces of furniture); metres rounded up to cells,
numpy over the map. Doorway cells are walls for `segment()` (unchanged; its
frozen reference stands), then each joins a neighbouring piece (the first
of rows j+1, j-1, columns i+1, i-1 that had one at the start of the pass)
and keeps clearance 0, so `rooms` mode never asks from one; a piece left
under `MIN_ROOM_M2` (a nook only doorways touched) then joins the piece it
touches most. With no doorway found the cut is `segment()`'s exactly.
`status()["doors"]` says which cut. Why: the watershed sees no neck at a
0.9 m door into a 1.2 m-deep room, and S8 found the cut joining true rooms
to be 88-93% of the cells S2 missed with a source that is always right.
Measured: rooms >= 95% up 44 -> 54 of 90 in the houses, 358 -> 380 and
359 -> 377 in ProcTHOR, fewer `wrong_deep` cells and no more calls; the
finder takes 18% of `segment()`'s time on a 400 x 400 map at 0.05 m
(laptop). S8's bar was met on the houses only, so the key is off (refused
at load unless a boolean; `config/robot.yaml` and `control/brain_config.py`
together). **Only the labeller follows the key:** the room-name editor
(`room_names.editor_view`, the edit route's `cut_hash`), `goal_policy`'s
room cut and explore's small-room pass still cut with `segment()`, so with
the key on a person would name pieces of another cut than the labels'
(both reviewers, S8). Wire them to the same cut before the key goes on.

**A wide tier for the door finder (3.70.S9; under the same off key).**
`door_cells(..., wide_chord_m=, wide_jamb_m=)` also marks a cell on a
wall-to-wall chord of at most `DOOR_WIDE_CHORD_M` whose floor opens wider
than that limit within `DOOR_DEPTH_M` on both sides and whose jambs both go
on as occupied for `DOOR_WIDE_JAMB_M` (a gap in a long wall, not two
cupboards); S8's tier is unchanged. Both tiers look along only the cells
on a short chord with walled jambs (indices, not whole-map shifts; the
same doorway cells as the whole-map form on S9's 109 tuning maps).
`segment_doors()` passes the module constants, `DOOR_WIDE_CHORD_M` 1.8 m
and `DOOR_WIDE_JAMB_M` 0.9 m (tuned on S8's sets); `None` turns the tier
off, and the finder is then S8's exactly. Measured on held-out sets with the
key on: ProcTHOR 400-569 rooms >= 95% 675 (off) -> 707 (S8's tier) -> 728,
`wrong_deep` 3,767 -> 2,989; houses 48 -> 55 -> 56 (D1 FAILED by one room);
no more calls; both tiers 11% of `segment()`'s time at 400 x 400. Module constants,
not config keys: the config was fenced by 3.263 when S9 ran (a key is owed
there if ever wanted). Values, tuning and the held-out judgement: 3.70's
section file, "3.70.S9"; `tests/test_room_coverage_s9.py`.

**Config keys** (`brain:` block of `config/robot.yaml`; empty or 0 means the
module default):

| Key | Shipped | Effective | Why |
|---|---|---|---|
| `perception_detector` | `""` | `yoloe-11s-seg.pt` | P22 promoted YOLOE; P23 on all 1234 labelled frames: 82% recall at 3 false positives vs 72% for `26l`, 139 ms vs 296 ms on laptop CPU |
| `perception_clip_model` | `""` | `RN50` (OpenAI weights) | 4.9: 7-10 ms a crop vs 25-50 for ViT-B/32, ~25M vs ~88M parameters |
| `perception_match_probability` | 0.0 | 0.8 | for the shipped detector, P23's calibration on all 1234 frames: `yoloe-11s-seg` reads 80% at 0.8 against its own best of 82%, with 2 false positives (`PLAN-onboard-perception.md` P23, "the gate problem dissolves"). The value was first set on 2026-09-07's two rig walks with an earlier pipeline (18/18 bottle, 25/31 backpack); those numbers do not describe today's detector |
| `perception_match_margin` | 0.0 | unused (probability gate) | override for sweeping the raw margin |
| `perception_crop_path` | `""` | `low_confidence` | bottle walk: label gate 7/18, open vocabulary 18/18, both with 0 false positives; backpack 9/31 vs 25/31 |
| `perception_floor_mask` | false | off | P24: with YOLOE the mask lost on 9 of 11 checkpoints, cost 15 points at a 3-FP budget, and took 836 ms against 139 |
| `tier_corroboration_bar` | 0.5 | 0.5 | **Canonical home of this key** (policy ENG points here). Passed to `TieredVision`; reported only, changes no decision. 1.11a, 209-frame search walk: at 0.8 kept 2 of 10 true sightings, at 0.5 kept 8 and rejected 34 of 34 storage-bin claims |

There is no device key: `ClipScorer` picks `cuda`, then `mps`, then `cpu`;
YOLOE takes Ultralytics' default unless a `device` is passed (the bench's
`--device`). On a Mac Ultralytics does not pick the GPU by itself.

**Constants in `brain/perceive.py`:**

| Constant | Value | Why |
|---|---|---|
| `DEFAULT_MAX_CROPS` | 16 | P24: 258 vs 251 true positives against 4, same 2 false positives, 139 vs 127 ms |
| `DEFAULT_MAX_CROPS_WITH_PROPOSER` | 32 | provisional, 2x the single-source budget; a second source must not crowd out the first |
| `LOW_CONFIDENCE` | 0.05 | open-vocabulary path and YOLOE's own threshold |
| `DEFAULT_CONFIDENCE` | 0.25 | label-gate path only |
| `DEFAULT_MATCH_MARGIN` | 0.05 | legacy margin gate; detected none of the bottle walk |
| `CLIP_LOGIT_SCALE` | 100.0 | CLIP's trained constant |
| `DEFAULT_DISTRACTORS` | 6 phrases ("a wall" ... "a household object") | bland, absorb "some object, not that one" |
| `DEFAULT_AFFINITY_K` | 8 | soft gate's accept-set size; an interior point of the 1..80 axis |
| `hfov_deg` | 66.0 | Camera Module 3's field of view (see Known gaps) |
| `DEFAULT_SEGMENTER` | `nvidia/segformer-b0-finetuned-ade-512-512` | floor proposer, off |
| `DEFAULT_YOLO_DETECTOR` | `yolo11s.pt` | the comparison baseline; label/soft gates only mean something for it |

**Instrument constants:** `control/perception_eval.py` `DEFAULT_GATES`
(0.90 ... 0.30), `--gate` 0.8, `MIN_USABLE_MARGIN` 1e-4;
`control/target_probe.py` `DEFAULT_SAMPLE` 200, `SEED` 7, gate 0.8, reject
above a 10% firing rate or a peak below 0.01 (labelled "inert", but see
Known gaps for what that peak actually measures);
`tools/jetson/bench_perception.py` `BUDGET_MS` 250, `DEFAULT_N` 60,
`WARMUP` 3.

**The local VLM service's environment** (read by `service/local_vlm/server.py`
`main()`; on the board from `~/.vision-picar-local-vlm.env`, mode 600):

| Variable | Default | Effect |
|---|---|---|
| `LOCAL_VLM_ENGINES` | required (the program ends with a line naming it, nothing started: `_required_env()`, 3.209.E) | The engine directory, `~` expanded: its `llm` and `visual` subdirectories are the driver's two arguments, and the tokenizer file in `llm` decodes token ids. On the board `~/bench-378/ws91/q25VE/engines` (3.78's VE) |
| `LOCAL_VLM_EDGELLM` | required | The Edge-LLM checkout, `~` expanded: the driver is `build/examples/llm/edgellm_identity` under it, and `build/libNvInfer_edgellm_plugin.so` is passed to the driver as `EDGELLM_PLUGIN_PATH`. On the board `~/bench-378/ell91` |
| `LOCAL_VLM_DRIVER_LOG` | `os.devnull` | A file the driver's stderr is appended to. Unset in production (the unit's env file does not carry it); `tools/jetson/bench_local_vlm.sh` sets it in its own unit's env file |
| `LOCAL_VLM_PORT` | 8005 (`DEFAULT_PORT`) | The port; the host is always `127.0.0.1` |
| `APP_SHARED_SECRET` | unset (the gate is inert) | The secret `/identity` and `/direction` require |

**The brain's side** (`control/brain_config.py`, `control/brain_server.py`):
`LOCAL_VLM_URL` overrides `tier_local_vlm_url` (default `""`: no local
tier); the board's `picar-stack` unit sets it to `http://127.0.0.1:8005`
(3.108). `LOCAL_VLM_SECRET` is the secret the client sends; without it the
brain's own `APP_SHARED_SECRET` is sent, to a loopback URL only
(`_local_vlm_secret()`). The keys beside the URL, with their defaults in
`control/brain_config.py`: `tier_local_no_below` 0.1, `tier_local_max_unable`
2, `tier_local_timeout_s` 3.0, `tier_local_probe_s` 5.0,
`tier_local_band_low` 0.5, `tier_local_cold_search_after` 1,
`tier_local_direction` false, `tier_local_frame_640` false. What each does is the
[policy engineering spec](../policy/ENGINEERING.md)'s.

**Local VLM constants:**

| Constant | Value | Where | Meaning |
|---|---|---|---|
| `READY_TIMEOUT_S` | 300 s | server | how long the driver may take to load before it is a death (VE loads in about 40 s idle; 3.78.F saw 70 s under load) |
| `DEATH_DELAY_S` | 0.5 s | server | between finding the driver gone and ending the process, so the request that found it gets its 503 |
| `CANCEL_GRACE_S` | 3 s | driver | a driver that has not ended a cancelled request by then is killed |
| `MIN_SEND_S` | 0.1 s | driver | with less than this left when the runtime frees, the answer is `timeout` and nothing is sent |
| `DIRECTION_MAX_TOKENS`, `DIRECTION_MIN_MASS` | 8, 0.5 | driver | the direction reply's length, and the share of the deciding token's probability the three words must hold |
| `TAIL_S` | 2 s | client | added to the deadline for the client's own HTTP timeout (the cancelled tail B6 measured) |
| `PROBE_TIMEOUT_S` | 0.8 s | client | the health probe's phases, summed (3.152) |
| `PATCH`, `MIN_PIXELS`, `MAX_PIXELS` | 28, 28 x 28 x 128, 28 x 28 x 512 | client | the image-token bounds `model_size()` assumes (3.80.I); the 7.2.1 build's cap is 391 ("The board's engine VE") |

**The board's engine VE.** 3.78's recipe, built again for JetPack 7.2.1
under TensorRT Edge-LLM v0.12.1 (3.385.D). The local VLM is off on the
board: 3.385's criterion 8 (memory) FAILED, and the miss was accepted
(3.385.F). The engines 3.385.F names are `~/bench-385D2/VE/engines`, with their
runtime in `~/bench-385D/ell121`. The paths in the environment table above
and under "Procedures" point into `~/bench-378`, which did not survive the
flash (3.385.I).

| Setting | Value | Source |
|---|---|---|
| Model | Qwen2.5-VL-3B-Instruct | `evaluations/jetpack-385/D/host_export.sh` |
| LLM weights | INT4 AWQ | the same script, `tensorrt-edgellm-quantize llm --quantization int4_awq`, on the export host |
| Visual encoder | FP16 | 3.385.D's recipe |
| Output vocabulary | 17,920 ids: `input_aware` 16,384 plus forced ids, padded to a multiple of 128 | 3.385.D; `tools/jetson/edgellm_vocab_map.py` |
| Input embedding table | FP8 | `--fp8-embedding`, the same script |
| Batch, input length, KV cache | 1, 1,024 tokens, 1,024 tokens | `evaluations/jetpack-385/D/retry2/board_build2.sh`, `llm_build` |
| Image tokens per image | 128 to 391, 28 x 28 px each | the same script, `visual_build`. The first 7.2.1 build allowed 512 (`evaluations/jetpack-385/D/board_build.sh`) |
| Generated tokens a request | stops at the deciding token, or reads on for the box; at most 64 (identity) or 8 (direction) | `tools/jetson/bench_identity_trt.py`, `service/local_vlm/driver.py` |

`model_size()` in `brain/local_vlm.py` still assumes a 512-token cap. A
1280x720 frame is 480 tokens there, over this build's 391. I have not
measured the boxes on that build.

On the Jetson at 15 W, JetPack 7.2.1, with this build (3.385.D):

* Decision p90 844 ms over 299 frames, desktop off, the stack stopped.
* Memory drop 3,354 MB against a bar of 3,000 MB (criterion 8, FAILED).
* `MemAvailable` minimum 119 MB under full load, against 1 GB (FAILED).

**The prompts.** A request is one user message, the image and then the text,
behind the chat template's system turn. Greedy (`top_k` 1), top-20
logprobs. The code is canonical. The text is copied here for reading.

* Identity (sighting and arrival questions; `PROMPT` in
  `tools/jetson/bench_identity_llama.py`, imported by the bench and the
  service), at most 64 tokens:
  `Output the bounding box of the {target} as JSON: [{"bbox_2d": [x1, y1, x2, y2]}]. If it is not visible, output []. Output JSON only.`
  The score is the probability that the reply opens an object (`{`) rather
  than closing the list (`]`), read from the logprobs (`p_localised`).
* Direction (`DIRECTION_PROMPT` in `service/local_vlm/driver.py`; off unless
  `tier_local_direction`), at most 8 tokens:
  `You are the camera of a small indoor robot searching a house for a {target}. Which single move brings the robot closer to finding the {target}: turn left, turn right, or go forward? Go forward only if the way ahead is open. Reply with one line in the form "Move: <word>", where <word> is one of left, right or forward.`

**Image tokens by frame source.** Computed from `model_size()` (each side to
a multiple of 28, the area held between 128 and 512 tokens), not measured:

| Source | Frame | Seen as | Image tokens |
|---|---|---|---|
| Simulator (`sim/renderer.py` default) | 320x200 | 420x252, scaled up to the floor | 135 |
| Phone walks, 3.78's corpus | 640x480 | 644x476 | 391 |
| The Rover's camera (`robot/camera_stream.py` default) | 1280x720 | 840x448, scaled down | 480 |

A 640x480 request is about 455 prompt tokens, image and text (3.78
amendment 4). That fits inside the 1,024 caps with the 64 generated.

**One question at a time.** The brain has one question out at a time
(`_who_one_at_a_time` in `brain/tiered.py`), and the driver serves one
request under a lock. A frame that arrives while a question is out is
answered by YOLOE + CLIP alone. The arrival takes the score of its own
frame's sighting, and waits only for another question's local phase ("One VE
answer per arrival frame", 3.272.B).

**How often VE is asked.** 3.272.A's 23 stacks on the Jetson on the bench (15 W,
JetPack 6.2.1, a simulated house): 5,415 sightings, p50 529 ms and p90
602 ms; 21 arrival questions, p50 726 ms and p90 793 ms. VE was busy 49% of
a mission (p50). The 3.135 soak served 14,084 questions in 4 h on the same
board.

The unit (`tools/jetson/systemd/picar-local-vlm.service`):
`OOMScoreAdjust=1000` (`picar-stack` is -900), `OOMPolicy=continue`,
`Restart=on-failure`, `RestartSec=30`, `StartLimitBurst=4` in
`StartLimitIntervalSec=900`, `KillMode=mixed`,
`ConditionPathExists=!/run/picar-vlm-hold`; the log is
`~/.vision-picar-local-vlm.log`. 3.152.B kept the start limit: no
restart-forever delay (30, 60, 120 s) met the stack's bars in a board
crash loop.

**Inventory constants** (`brain/inventory.py`, all `[PLACEHOLDER]`s left
at their first values because 3.46's tuning half met every bar with
them):

| Name | Value | Meaning |
|---|---|---|
| `L_HIT`, `L_MISS` | +0.85, -0.4 | log-odds per independent hit / miss; one hit reads 0.70. An isolated miss is held pending and forgiven unless the next independent look also misses (3.46 amendment 2) |
| `ABSENT_FLOOR_P` | 0.05 | 3.460.C: an `absent` whose best crop scored this or more is no look; from recorded phone walks, not the Rover's camera |
| `REPORT_BELIEF` | 0.8 | reported vs candidate: two hits and no miss |
| `STALE_BELIEF` | 0.7 | 3.175.B: a carried landmark not yet seen this mission, on its first independent miss, is held to at most this (before the forgiveness): not reported, so the next mission does not recall it; still carried; one hit from a new view reports it again. Each landmark records `seen_seq`, the `carry_seq` of the mission that last saw it under its own label (a vote under another name is not a sighting; a merge keeps the newer; a carried value that is not an integer from 0 to the saved report's `carry_seq` carries None, recalled last) |
| `NEW_VIEW_M`, `NEW_VIEW_DEG` | 0.5 m, 30 deg | what makes a look independent; time alone never does |
| `MERGE_M`, `RELABEL_M` | 0.5 m, 0.3 m | single linkage within a label; a different label this close is a vote |
| `FOLD_M`, `MAX_POINTS` | 0.05 m, 32 | 3.165: an observation this close to a same-label member folds into it; members a landmark at most (anchors excepted) |
| `RANGE_GATE_DEG`, `MAX_RANGE_M` | 2 deg, 4.0 m | lidar return taken for a bearing; beyond it, unplaced |
| `EDGE_GAP_M` | 1.0 m | 3.204.B (chosen on tuning seed 3462, amendment 1), read only with `inventory_edge_gate` on (OFF by default): adjacent returns in a detection's gate farther apart than this are a depth edge, and the detection is left unplaced |
| `MISS_RANGE_M`, `OCCLUSION_M` | 3.0 m, 0.3 m | a miss needs the place in view, near, and not behind something |
| `GROUP_DEG` | 8 deg | same-label sim cells this close in bearing are one detection |

Config keys (`brain:` block): `inventory_dir` (`recordings/inventory`),
`inventory_bucket` (`""`; env `INVENTORY_BUCKET`, which
`service/tunnel/run.sh` reads from the recordings stack's export unless
it is set, and leaves it unset if the lookup fails;
`INVENTORY_BUCKET=` (empty) means local only and overrides a bucket in
the yaml, 3.55),
`inventory_prefix` (`inventory`), `inventory_edge_gate` (`false`, 3.204.B: the depth-edge gate above; the user's word turns it on), `inventory_sight` (`off`, 3.460.C). Objects land at
`s3://<bucket>/<prefix>/<hostname>/<UTC time to the microsecond>-<target>.json`
(to the second before 3.55, when two quick missions shared a key).

## Procedures

### The local VLM service

**On the board it runs under systemd**, when it is enabled.
`tools/jetson/install_services.sh` installs the unit and leaves it as
found (a running one restarts on the new code); with `PICAR_LOCAL_VLM=1` it enables and restarts it after the stack
answers. It is off on JetPack 7.2.1 (3.385's criterion 8). Installing, the env file and updating
to a new `dev` are `tools/jetson/README.md` section 5's. It runs nowhere
else: the driver and the engines exist only on the board.

```bash
systemctl is-active picar-local-vlm
curl -s localhost:8005/health        # ready: true about 40 s after a start
tail ~/.vision-picar-local-vlm.log
```

**By hand, on the board** (what the unit runs; stop the unit first, the
port and the memory are the same):

```bash
LOCAL_VLM_ENGINES=~/bench-378/ws91/q25VE/engines \
LOCAL_VLM_EDGELLM=~/bench-378/ell91 \
    python -m service.local_vlm.server
```

**After its start limit** (four starts in 15 min) systemd leaves it
stopped, and the brain reads it as absent until a person runs:

```bash
sudo systemctl reset-failed picar-local-vlm && sudo systemctl start picar-local-vlm
```

**Holding it off for a bench (3.108).** A board bench sources
`tools/jetson/vlm_hold.sh` and calls `vlm_hold [log]` after its trap and
before its first `systemctl isolate`, then `vlm_restore` in its teardown.
`vlm_hold` notes whether the service was running, writes
`/run/picar-vlm-hold` (the bench's pid and start time) and stops the
service; while the flag exists the unit's condition makes every start a
skipped start. `vlm_restore` removes the flag this bench holds and starts
the service only if it was running (after `reset-failed`). `/run` is
cleared at boot, so a killed bench never leaves the VLM off past a reboot;
a flag whose owner is gone is taken over, and `install_services.sh` clears
it. `vlm_hold` returns 2 when it cannot hold (a unit without the
condition, a flag it cannot write, a service it cannot stop). Benches run
under the board lock ([operations](../operations/ENGINEERING.md)).

**Its acceptance bench:** `bash tools/jetson/bench_local_vlm.sh <out-dir>`
on the board, under the board lock.

**Off the board** nothing loads the model. `tests/test_local_vlm.py` runs
the real server and driver class against `tests/fake_edgellm_driver.py`,
which speaks the driver's protocol; `python -m tests.demo_local_tier` runs
one simulator mission through the brain's HTTP API with that service
answering.

**Install and warm the models** (the canonical home of the warm-up command;
other specs link here. Once per machine; the first run downloads
~600 MB: `yoloe-11s-seg.pt` 28 MB, YOLOE's text encoder
`mobileclip_blt.ts` 572 MB, and CLIP's weights):

```bash
pip install -r requirements-perception.txt
python -c 'from brain.perceive import pipeline_for; pipeline_for("x")'
```

Without the warm-up, the first tiered `POST /mission/start` downloads inside
the request and sits on "Starting..." for tens of seconds. Without the
install, health reports `perception_available: false` and the start is a
400. The detector is built first, so with the shipped YOLOE and no
`ultralytics` the detail is:

```text
The tiered policy cannot start: YOLOE needs ultralytics. `pip install -r requirements-perception.txt`.
```

With `ultralytics` present but no `open_clip`/`torch` it reads
`... open_clip_torch / torch are not installed. ...`. The older text
`ultralytics is not installed` appears only with a closed-vocabulary
`perception_detector` such as `yolo11s.pt`. Search the logs for
`The tiered policy cannot start`. A simulated robot never reaches this,
because it loads no model.

**Score the corpus** (free, local, minutes on CPU):

```bash
python -m control.perception_eval score --save shipped.json
python -m control.perception_eval score --walk <walk-name> --quiet
python -m control.perception_eval compare shipped.json other.json --fp-budget 0,3,16
```

`score` opens with these lines (the counts depend on the corpus on disk):

```text
corpus: <N> walk(s), <F> labelled frames, <V> visible   (recordings)
config: <detector label>, crop path low_confidence, metric <metric>
reference: labels.json (adjudicated) -- never walk.jsonl

  <walk-name>  target '<target>'  <frames> frames, <visible> visible
```

After them come the vocabulary verdict per walk, a per-walk table, a gate
table (TP, FP and both rates per gate), the `unavailable` count, and
milliseconds per frame on this machine. A walk without `labels.json` is
skipped by the corpus loader and refused when named.

**Pin the frame set before comparing.** The corpus grows, and rows over
different frames are not comparable. The supported way is to name the walks
with a repeated `--walk`, and quote the `corpus:` line's frame count beside
the result. P23/P24's 1234 frames are the 11 walks listed in that run's
records (`PLAN-onboard-perception.md` P23 note). `--frames-from FILE` is
**the replay detector's filter**. It is used with `--detector
replay:<same file>`, so that frames a recorded run never saw are not scored
as misses. It keeps the frames whose `<walk>/<frame>` key is among the JSON
file's keys or list items. A plain JSON list of keys therefore also works as
a pin, but that is not its purpose. Never compare a GPU row with a CPU row
(P24). Try a lab model with `--detector owlv2` or
`--detector crops:<backend>`. `compare` enforces the pin
(3.76 F10): it refuses files whose (walk, frame, label) sets differ, naming
both, and exits 1. A saved config records `detector_confidence` and
`segmenter` too, and the auto-label shows them, since either changes the
score (3.76 F11); the segmenter only when it is not the default, so a
default run's label still matches records written before the key.

**Pre-flight a target string** before a rig walk:

```bash
python -m control.target_probe "a red toolbox" "a white phone charger cable"
```

Read two numbers: a firing rate over 10% rejects the string. The peak is
read from `r.best`, which the pipeline sets only on a `detected` frame
(P >= 0.8), so a peak of 0.000 means "never passed 0.8 on any sampled frame",
not "the detector never grounds the prompt", and `--gate` below 0.8 changes
nothing (see Known gaps). A verdict of `REJECT -- gated to COCO ...` means a
colour word or noun put the target back into COCO's vocabulary.

**Look at one walk without labels:** `python -m tests.manual_perceive_walk
<dir> "red backpack"`.

**Time the tier** (the 3.33 risk-2 measurement; procedure in
`tools/jetson/README.md`):

```bash
python -m tools.jetson.bench_perception --recordings recordings --out bench-15w.json
python -m tools.jetson.bench_perception --recordings recordings --device mps   # a Mac's GPU
```

It prints devices, how many frames had crops, median and p90 of each stage,
and `budget 250 ms: WITHIN` or `OVER`. Recorded on the M1 MacBook Air,
2026-10-02, 60 pinned frames: detector on CPU and CLIP on MPS, median 119 ms
(p90 156), detector inference 108 ms, handling 6 ms, CLIP 31 ms a crop, 16 of
60 frames with a crop; both on MPS, median 36 ms (p90 66), detector 22 ms.
The Jetson numbers at 15 W and 25 W were taken on 2026-10-04 (3.33); they are in Known gaps.

**Measuring the inventory** (3.46): `python -m tests.inventory_sweep
--seed 3463` (3.60's judged set; 3462 was 3.46 sweep 3's) runs 20 frontier missions in `complex_house` with injected
detector errors and prints recall, placement, duplicates and precision,
and `hits_over_frames` (3.60: landmark-frames holding more hits than
distinct frames that saw them, counted by wrapping `observe()` from
outside the inventory); `--half 1|2`, `--clean`, `--steps`. 3.60 judged
on `--seed 3463`.

## Verification

| Test file (collected 2026-11-22, where a count is given) | What it pins |
|---|---|
| `tests/test_room_coverage_s8.py` (15) | 3.70.S8 (the survey's room cut; owed to mission ENG): the watershed alone joins two 1.2 m-deep rooms through a 0.9 m door; the door finder splits them at the door, gives every doorway cell to a piece with clearance 0, finds nothing in a corridor, between two short blocks or where a chord ends in unknown floor, works in metres (the same house at 0.05 m), cuts exactly as `segment()` with no doorway, and merges a nook only doorway cells touched; the labeller cuts with doors only when asked; `room_label_doors` is off in the yaml and the config, refuses a non-boolean and reaches the runner's labeller; the judged sweeps, ceilings and bars as measured (houses met; ProcTHOR FAILED on D1); the doors sweeps ran capped |
| `tests/test_room_coverage_s9.py` (18) | 3.70.S9 (the door finder's wide tier; owed to mission ENG): a chord exactly at the limit counts at 0.05 m; a wide tier of 0 m or less, or NaN, is refused; the tuning grid and pick as measured; the tier on at 1.8 m / 0.9 m in `segment_doors()`; the held-out sweeps, ceilings, bars (ProcTHOR met, houses FAILED on D1) and D5 as measured, each arm run as named; S8's finder alone misses a 1.5 m opening in a long wall; the wide tier finds it and the cut splits the rooms there; the same gap between two 0.9 m pieces, an opening wider than the limit and a wide corridor are not doors; metres, not cells; with the tier off the finder is S8's |
| `tests/test_perceive.py` (57) | tri-state (an empty good frame is `absent`; missing, undecodable, wedged detector or scorer is `unavailable`); open vocabulary is the default and `auto` still means 4.2's rule (for a closed-vocabulary detector; a text-prompted one gates only a target that is its COCO word, 3.76 L1); probability over every score; margin override; crop cap and its growth with a second source; bearing from centre, pan added, width read from the image; soft gate and vocabulary verdict; real backends say what to install |
| `tests/test_review_376l1.py` (8) | 3.76 L1: a frame still in perception keeps the next one out (`unavailable`, the detector entered once) and the pipeline opens again after it; past `BUSY_WEDGED_S` it raises `PerceptionWedged`; `auto` with a text-prompted detector takes the open-vocabulary path; `label_gate` and `soft_gate` on one are refused for a multi-word target, a one-word target keeps the label gate; a closed-vocabulary detector keeps it too |
| `tests/test_perceive_lab.py` (22) | lab backends and `pipeline_for_spec()` on fakes |
| `tests/test_bench_identity_llama.py` (21) | 3.48: the localisation score through a bare `[`, merged `[{` / `[]`, a code fence, whitespace before the brace (the smoke test's real reply), a bare object, an empty list; time to decision; the A10G prompt verbatim. 3.58: stopping at the decision changes no score on six reply shapes and stops at the deciding token, a bare `[` alone has not decided, the stream parser and its error chunk, `compare_decisions` |
| `tests/test_review_376p1.py` (29) | 3.76 P1: the local VLM bench leaves the production unit and env file alone, stops and restores the production service, bounds its driver-death wait; the headroom runs refuse a busy :8090, the identity run stops the production VLM; an OOM kill counts once; identity headroom perception is read inside the window; a list reply is not a bare object; one refused call is one failed frame; a secret on a command line is not recorded; round 1: the headroom runs put a running VLM back, a missing `ss` refuses, a garbled reply or one of the wrong shape is one failed frame; round 2: the mission run waits for its own VLM before restoring the production one |
| `tests/test_local_vlm.py` (34, counted 2026-11-22) | the service and `EdgeDriver` against `tests/fake_edgellm_driver.py`: the statuses, the deadline and the cancelled tail, one request at a time, the box, the direction, a dead or wedged driver, the 503 and the exit |
| `tests/test_local_arrival.py` (28), `tests/test_tiered_local.py` (51) | the client and the policy's use of it: absent against unable, the thresholds, the unable count, the cloud after it (policy's rows describe them) |
| `tests/test_arrival_reuse_3272.py` (22) | 3.272.B, B1: an arrival on its sighting's frame makes no second VE call and takes the sighting's score (yes, no, band; async and synchronous; frames matched by their pixels' object, or by seq with no pixels; also behind an abandoned check still holding VE); another frame, a restarted seq on other pixels, an unable reply, or a sighting from before a Stop is asked again; a closed policy takes no scan reader; a sighting on an arrival frame asks no box, any other (far, off centre, panned, no reader, a failing or unusable scan) asks its box; through `MissionRunner`, the scan reader is handed over and the arrival streak's first frame asks no box. Each seen failing with its bug re-introduced |
| `tests/test_local_vlm_down.py` (31) | 3.152: the tier held down, the probe, the state published |
| `tests/test_ui_local_vlm.py` (2) | the twin's Local VLM row and the operator line |
| `tests/test_review_376p2.py` (12) | 3.76 P2: right boxes a frame over the frames the judge read; an interrupted judge run stops paying and keeps its answers; a label-less box is a sighting; paid caches written in one step; a resumed CLIP run scores the rest of a split frame; two walk lists with one name keep separate embeddings; frame tools read frames only; room switches weighted by transitions; round 1: a second Ctrl-C during the wait keeps what landed, any error out of the loop stops the queue, two writers never share a temp file |
| `tests/test_review_376p3.py` (14) | 3.76 P3: the matrix script reaches the box with its arguments; the pacing stub future answers `exception()`; `down` with an expired session does not claim no instance (both `ec2.sh`); a failed launch names the instance left running; the dead-man switch is armed before the corpus step and said only if armed; `steer_check` scores on the band the policy steers on; `spec_lint` survives a datetime `verified`, ignores headings in fences, checks links with titles |
| `tests/test_identity_eval.py` (4) | 3.48: the cloud scored by `score_at` with silence never a YES nor a miss; today's labels win, flips and gaps counted; a YES on a confabulated frame is caught at its gate |
| `tests/test_perception_eval.py` (54) | the four cells, inclusive gate, `unavailable` never scored, recall at an FP budget admits exactly the budget, a walk without labels cannot be scored; 3.178.B: `--watch` reaches the pipeline, off by default, its sightings are saved per frame and summed, the run is labelled apart, older records still load, a detector without a class list and an empty list are refused before any walk, the config names each walk's list |
| `tests/test_target_probe.py` (2) | handoff 4h, fake pipeline: the probe's peak and its hits at `--gate` are taken over every candidate, so a prompt grounding below 0.8 is not called inert and a gate below 0.8 counts hits |
| `tests/test_tiered.py` (92) | corroboration verdicts, a wedged camera is not a failure to corroborate, landed async verdicts shown once |
| `tests/test_brain_server.py` | missing extras or bad weights refuse at start, health reports availability and the effective gate, a simulated robot loads no model, a real camera is never taken for the sim (the start-time probe frame) |
| `tests/test_inventory.py` | placement and the compass convention, the lidar offset, one pose is one look (red on a per-frame count), misses need view + range + no occlusion, a skipped frame says nothing, a wrong label is a vote, single linkage and its bridge (red without it), a merge inside one frame counts its look once (3.55, red without it), another map's pose refused; 3.60, each red on the 3.55 code: a later-frame join keeps one look per frame, no scan infers no miss, a re-sighting from near the last hit clears a pending miss, a later-frame join keeps the newest viewpoint |
| `tests/test_inventory_mission.py` | criterion 1 (identical actions with it on and off, frontier and tiered, three houses), no agent holds it, criteria 3-5 on four pinned sweep missions, the capture-time pose, no reads for a frame without detections, no inventory failure fails a mission, the sink, the store (local + S3 + failure), the route; 3.55, each red without its fix: inventory writes under the runner lock, no frame after the end, a failing summary still stops the robot, a cut-off save keeps the last good file, `INVENTORY_BUCKET=` is local only, two missions in one second get two files |
| `tests/test_real_sightings_3460.py` | 3.460.B, the traps red on the code before it: a look for keys lowers no backpack, no list is every name and an empty one is none, an unasked look leaves the pending miss and the viewpoint, names compared whole, a landmark with two names, None is never a miss; the range table row by row; the height, its carry, its merge, unsound saved values; the counted sweep's numbers (`evaluations/real-sightings-3460/`). 3.460.C: one test a row of the look table, the join by frame identity through whole explore and tiered finds, the moving rule with its planted 30 degree turn, `not_found`'s rules, and no S3 upload of a marked report |
| `tests/test_bearing_turns.py`, `tests/test_arrival.py` | the consumers, driven by `FrameReportedPipeline` (1.12) |
| `tests/test_stairs_watch.py` | 3.244 F1-F7: the strip's shape, provisional then confirmed, a long life kept through the cap and a refresh, the VLM confirmer and its worker, the eye's edge and per-class gates, off is off, on with no stairs is off, the hold or the cap, own moves capped, a mission end to end, the key |
| `tests/test_stairs_eval.py` | 3.244: the capture tool's frames, lines and pin; the scorer's refusals, H1-H5 judged and pending, stop merging, latency only on a Jetson, the pilot labelled, the `perception_eval stairs` hand-off |

No automated test loads a model; the concrete backends' model-touching
methods are excluded from coverage. **P3's only validation** was reproducing
4.11's published row exactly on first run (62/74 at P >= 0.8, 3 false
positives, on the four walks then in `recordings/`).

**Checklist for a model change:** score the whole labelled corpus with the
frame set pinned; report recall at matched false-positive budgets (0, 3,
16), never alone; re-check the gate for the new detector (scores move with
the model); time it with `tools/jetson/bench_perception.py` on the same
pinned frames; change `DEFAULT_DETECTOR` and the config comment in the same
commit.

## Known gaps

- **The local VLM: "configured" is not "up".** The brain's `/health` and
  the metrics row report `tier_local_vlm` as whether `tier_local_vlm_url`
  is non-empty, never whether the service answers. A VLM that is down
  still reads as configured there, and its questions are going to the paid
  cloud. The live state is `status.tier.stats.local_vlm` on
  `GET /mission/status` (a tiered mission's; stale once it has ended).
- **The local VLM runs only on the board**, so the automated suite covers
  the server, the driver class and the client against a fake driver, never
  the model; `main()` is excluded from coverage. Its accuracy and timing
  are 3.78's and 3.80's board records.
- **`LOCAL_VLM_ENGINES` and `LOCAL_VLM_EDGELLM` have no default**: a start
  without either (unset or empty) ends with a line naming it and pointing
  at `service/local_vlm/README.md`, and nothing is started (3.209.E).
- **The local VLM's direction question is built and off**
  (`tier_local_direction` false; 3.80.F's criterion F4 failed).
- **The watch list (3.178) is not in the car's perception yet.** `brain_server` builds `pipeline_for(target)` without `watch` until 3.178 B4-B6 (the target unchanged on 2,261 frames; p90 and `MemAvailable` on the board) are met, and `_HaltGate` calls `_observe` before the tier perceives, so `Perception.watch` has no path into the inventory. In the simulator the inventory already names everything, so the report's `watch` block fills there only. A new list's first frame runs one text-encoder child per uncached text (5 for a new default list), not one: B5's first-frame bar may need a batched encode in `brain/text_encoder.py`.
- **A watch-list item seen from one viewpoint is never reported, and a one-cell item can be ranged onto a nearer surface** (3.178.F). The report needs two independent looks, by design. The range is the nearest return within `RANGE_GATE_DEG` (2 deg), so under the simulator's 3 deg bearing noise a small item's sighting can land on a nearer edge, and through `RELABEL_M` another label's sighting can land on the item and take its looks as votes. On F's fresh run, 46 of 47 passes with two views reached a report (46 of 53 counting one-view glimpses). Two other range rules did not help on the tuning seeds; ranging by box extent is the open candidate.
- **The inventory fills only in the simulator.** 3.46 C (a second,
  prompt-free YOLOE pass on keyframes) is not built (closed 2026-10-10), so a real frame has
  no detections and `frame_detections()` returns None. Its criteria 2
  (Jetson budget) and 6 (labelled rig keyframes) are unmeasured. Since
  3.460.C a find's own detector can fill it, behind `inventory_sight`
  (off until 3.460.E passes on the Rover). No run with a real detector
  yet: the simulator runs none.
- **One far look can place a low thing wrongly** (3.460.B, bar 4 FAILED). In the
  simulator, with synthetic boxes and a 0.15 range error, 107 of 132 landmarks
  of things under the lidar's plane were within 0.5 m (81.1%, bar 90%); 23 of
  the 25 wrong ones had one look. Of the reported ones 87 of 89 were right. 43
  of 167 sighted things got no landmark.
- **The miss rule assumes the camera could have seen the thing** (3.460.B).
  Its near limit is 0.3 m whatever the tilt: with the configured geometry on a 4:3
  frame the nearest floor in view is 0.28 m from the centre at tilt 0, 0.39 m
  at 10 degrees up and 0.59 m at 20, so low things nearer than that would be
  missed wrongly. Its far limit is 3.0 m for every size of thing. The occlusion
  test reads the lidar, which passes over a low thing in front of another.
- **A wrong thing stays remembered after the arrival check says no** (3.460.C).
  Frames that read `detected` before the no are sightings under the target's
  name, and the frames after it are `refused`, which is no miss. So a later
  find goes there first. 3.460.G is the rule for it. The simulator's stand-in
  makes no false detections, so no bar of 3.460.C measured this.
- **Inventory precision costs of the forgiven miss.** 3.46 sweep 3
  (fresh missions) met every bar (recall 96.6%, precision 97.2%); on
  sweep 1's missions the same rule reads precision 91.7%: a 1:1 vote
  reported under the wrong label, and one object placed on another's
  surface.
- **Loop closures are unmeasured for the inventory.** In process the pose
  is the truth; an observation is placed in the pose at capture and is
  not re-placed when SLAM corrects.

- **Jetson numbers exist only for the shipped pipeline** (3.33, 2026-10-04,
  60 pinned frames): at 15 W median 60.6 ms, p90 109.9 ms a frame (GPU 44.4,
  CPU handling 18.6); at 25 W 64.2 / 120.4 ms. Torch-on-CUDA parity with
  the laptop: status 63/63, CLIP probability within 0.0002. P26 (decode
  once, batch crops, resize on GPU) is specified and not built, and not
  needed for the budget; `ClipScorer.score()` still decodes the whole JPEG
  again for every crop. **TensorRT was measured and not adopted**
  (`PLAN-ros-alignment.md` 3.41, `tools/jetson/bench_trt.py`):
  * fp16 engines move CLIP probabilities by up to 0.052;
  * a GPU resize flips one verdict;
  * p90 falls only 20-25%.
- **`hfov_deg` is 66.0, the Camera Module 3's field of view.** The Rover
  carries an OAK-D Lite; its field of view is not measured or configured, so
  every real-pixel bearing on the car will be scaled wrong until it is. Tilt
  correction is absent (no intrinsics).
- **INT8 is untested on the Jetson.**
- **1.11a is unenforced** and `oov_cold_search_after` has no config key.
  Enforcing it at arrival was rejected on 2026-10-02 in favour of a cloud
  identity check (policy).
- **A local false positive still steers.** For steering, the only bound is
  the per-frame `match_probability` (0.8). It can no longer end a mission
  `found`: since 2026-10-02 arrival also needs an identity yes on the
  arrival frame, the local VLM's or the cloud's (`TieredVision.confirm_arrival()`; mechanism in the
  [policy engineering spec](../policy/ENGINEERING.md), "Arrival").
- **Probe peaks recorded before 2026-10-03 are peaks over DETECTED frames
  only.** Until handoff 4h `control/target_probe.py` read the peak from
  `r.best`, set only at P >= 0.8, so an old "0.000 -- inert" verdict means
  "never passed 0.8", not "never grounded". It now takes the peak, and
  counts hits at `--gate`, over every candidate's probability
  (`tests/test_target_probe.py`). Re-probe a string before trusting an old
  inert verdict.
- **`YoloDetector`'s default weights are the YOLOE checkpoint.** Its
  signature is `weights: str = DEFAULT_DETECTOR`, which is now
  `yoloe-11s-seg.pt`, loaded through Ultralytics' `YOLO` class.
  `detector_for()` always passes weights explicitly, so nothing hits this
  today. A bare `YoloDetector()` would load the wrong model, and its intended
  default is `DEFAULT_YOLO_DETECTOR` (`yolo11s.pt`). This is latent.
- **Stale prose:** `config/robot.yaml` still says a 0 margin means "the
  module default 0.05" (0 means the probability gate); `requirements-perception.txt` and
  `brain/perceive_lab.py`'s docstring still describe YOLO11s and the floor
  mask as the shipped tier. `YoloE`'s class docstring in
  `brain/perceive.py` (around lines 1510-1535) gives P22's numbers for the
  `26l` checkpoint (91% vs 90%, a 3-FP gate at 0.391, "74% at the old
  P>=0.8 ... 91% at a gate near 0.4") as if they described the shipped
  `11s`, which P23 found calibrated at 0.8.
