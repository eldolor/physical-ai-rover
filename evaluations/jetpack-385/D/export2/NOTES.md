# 3.385.D retry: the second VE export (December 18, 2026)

Started 16:32 Central; weekly usage 86% then (all models; the 5-hour window 13%).

The approval (the user, December 18, typed in the coordinating session): one
g6.2xlarge (L4) in us-east-2 at $0.9776/h, a $3 cap, a 3 h auto-terminate,
`abisee/cnn_dailymail` on the host only, then every resource removed and
each removal checked. The Jetson was not touched.

Script: `host_export2.sh` beside this file (stages `setup`, `textcal`,
`quantize`, `finish`), the first export's `../host_export.sh` with the
calibration change. Host log: `export.log` beside this file.

## The image-token limit (computed on the desktop; no frame left it)

D's 299 frames are the `set: "D"` rows of
`evaluations/local-vlm-3383/answers/ve.edge.board.box.D.jsonl`, read from
`~/vision-picar-data/recordings/`.

* Native sizes (PIL): 295 frames 640x480, 4 frames 480x640.
* Qwen2.5-VL's resize (Edge-LLM's `QwenViTRunner::getResizedImageSize`,
  the HF `smart_resize`): each side rounded half-to-even to a multiple of
  28 (patch 14 x merge 2). 640 -> 644, 480 -> 476. Downscaling applies only
  when the rounded area exceeds `max_image_tokens_per_image x 28 x 28`.
* Tokens per frame: (644 / 28) x (476 / 28) = 23 x 17 = 391, for all 299
  frames (min 391, max 391). The board's own records agree: every D row of
  the 3.383 file has `model_w`/`model_h` 644x476 or 476x644 (0 mismatches).
* Granularity: one image token is one 28x28 merged cell, so the count is
  already whole. The visual builder takes the limit in tokens and sizes its
  input profile as tokens x 4 patches; I found no further multiple it needs
  (read from Edge-LLM's `visualBuilder.cpp` and `qwenViTRunner.cpp`).
* At a limit of 391, max pixels = 391 x 784 = 306,544 = 644 x 476 exactly.
  The runtime downscales only when the area is strictly larger, so D's
  frames keep their October resolution.

The value is a board build option, not an export option: the exporter has
no image-token flag (`tensorrt-edgellm-export --help`), and `visual_build`
takes `--min-image-tokens`, `--max-image-tokens` and
`--max-image-tokens-per-image` (`../board_build.sh`). For the board build:

    visual_build ... --min-image-tokens 128 --max-image-tokens 391 --max-image-tokens-per-image 391

The minimum stays at the recipe's 128. It sets the smallest image the
profile accepts and `maxNumImages` (391 / 128 = 3); it does not size the
buffers. A frame of another size (the Rover's camera, say) larger than 391
tokens would be scaled down to fit.

## The calibration change, and why it is not "more samples"

The first export's log (`../host/export.log`) shows the warning for every
linear of the LLM, not just layer 35's `down_proj`: 252 "Forcing
pre_quant_scale=1" warnings, 36 layers x 7 projections (q, k, v, o, gate,
up, down), each after "Calling `forward_loop(model)` the second time did
not forward data through" that module. The earlier diagnosis read only the
last one. So AWQ ran nowhere in the first export's LLM: every linear was
plain max-calibrated INT4.

Why, read from the source on the host (ModelOpt 0.45.0
`model_calib.py` `awq_lite`; Edge-LLM 0.12.1 `quantization/quantize.py`):
* v0.12.1 calibrates INT4 AWQ of a VLM on images. `_is_image_blind_calibration`
  returns True for any model with a visual tower and an algorithm other
  than `max`, so the tool feeds 128 MMMU (image, question) pairs at batch 1
  ("Image calibration dataset: mmmu" in the first log). October's v0.9.x
  exports calibrated on text (`evaluations/tiered-380/K/host/export.log`:
  "Text calibration dataset: abisee/cnn_dailymail", 32 batches; 0 warnings).
* The calibration list is a Python list, so both passes did run (the first
  log shows the 128-step bar finishing after "Caching" and again after
  "Searching").
* `awq_lite` turns AWQ off for a module whose cached `act_scale` holds a
  NaN; that module then takes no search steps, and the post-pass reports it
  with exactly these two warnings. With layer 0's `q_proj` among them, the
  NaN entered at the LLM's input, which points at the FP16 visual tower's
  output on some MMMU image. That is inferred from the code path; I did not
  print the NaN.
* More MMMU samples would add more chances of a NaN, not fewer. MMMU is
  also a second dataset download, outside the approval (the first export
  fetched it without anyone noticing).

The change: text calibration on cnn_dailymail, October's VE recipe.
`host_export2.sh textcal` patches one line of the installed
`quantize.py` so `calibrate_on_images` is True only with
`--visual-quantization` (unset here), and the quantizer runs with
`--text-dataset abisee/cnn_dailymail --num-samples 512` under
`HF_HUB_OFFLINE=1`, so nothing beyond the cached cnn_dailymail could load.
That is 512 articles at up to 512 tokens, batches of 16 (32 batches),
against the first export's 128 short image prompts. Quantization took
807.8 s on the L4 (first export: 194.6 s).

Edge-LLM's own comment warns that text-only AWQ on a VLM can tune the
image-token ranges away. October's VE was calibrated this way and scored
97.2% precision on D, so the board run is the judge.

### The warning check: gone

From the quantize line to the end of this export's log, 0 lines match
"Forcing pre_quant_scale", "second time did not" or "awq_lite: Disabling"
(`export.log` beside this file). One widening was enough; no second was
tried.

## The export

* Edge-LLM `tensorrt-edgellm[quantize,onnx,vocab]==0.12.1`, torch 2.14.0,
  transformers 5.17.0, nvidia-modelopt 0.45.0, datasets 5.0.0, as the first
  export. Weights from the desktop through S3; both shards' SHA-256 checked
  on the host (OK).
* Reduced vocabulary 17,920 ids, 1,476 forced beyond the 16,384 base, the
  same as the first export. `vocab_map.safetensors` and
  `embedding.safetensors` are byte-identical to the first export's (sha256
  `679be34a...`, `8dddca51...`); the LLM weights differ.
* `--fp8-embedding`; no image-token setting in the export (above).

## Artifacts (the desktop, `~/jetpack-385-export2/`, outside the repo)

`onnx-VE.tar` 3,171,348,480 bytes, SHA-256
`dc9c7cfcd73988c82343761f40153ae75f9fcb9a43483c892f94ea56b4bae897`, equal on
the host and the desktop. Unpacked beside it into `onnx-VE/` and
`reduced_vocab/`; every file's size and sha256 is in `artifacts.sha256.txt`
beside this file. The main ones:

| File | Bytes | sha256 (first 12) |
|---|---|---|
| `onnx-VE/llm/model.onnx` | 2,307,381 | `9bd4fefab19a` |
| `onnx-VE/llm/model.onnx.data` | 1,506,179,152 | `34585bde8dfb` |
| `onnx-VE/llm/embedding.safetensors` | 311,165,100 | `8dddca51d9a8` |
| `onnx-VE/llm/vocab_map.safetensors` | 71,760 | `679be34a1401` |
| `onnx-VE/llm/config.json` | 2,029 | `302aa9d76d26` |
| `onnx-VE/visual/model.onnx` | 2,739,892 | `8b7a2353b3ba` |
| `onnx-VE/visual/model.onnx.data` | 1,337,368,832 | `5bb010a29809` |
| `onnx-VE/visual/config.json` | 1,006 | `b5d54e5663d0` |

Also there: `export.log` (unredacted; the copy beside this file has the
account id replaced).

## Host, time and cost

* Instance `i-094bff5da86ac1079`, g6.2xlarge (NVIDIA L4), on demand,
  us-east-2, launched with `tools/gpu/ec2.sh up` (`GPU_HOST_NAME` and
  `GPU_PREFIX` `vision-picar-export-385d2` / `export-385d2`; no key pair,
  SSM only, the role limited to that prefix), 150 GB gp3 root.
* Launched 16:36:58 Central (22:36:58 UTC). Guard: shutdown behavior set to
  `terminate` (read back: `terminate`) and `shutdown -h +180` at 16:37:55
  Central, so it could not outlive 19:37:55 Central.
* Terminate requested 17:29:04 Central; AWS reads "User initiated
  (2026-12-18 23:29:08 GMT)". 0.87 h.
* The weights upload to S3 took about 25 minutes of that hour (7.5 GB from
  the desktop, about 4-5 MB/s), with the host already up and billing.
* Compute: 0.87 h x $0.9776 = $0.85 (`ec2.sh status` read "~$0.85" just
  before termination). EBS: 150 GB gp3 for 0.87 h, about $0.01. S3 out to
  the desktop: 3.17 GB, at most $0.29 at $0.09/GB. S3 storage for under an
  hour: under $0.01. About $1.15 in all, inside the $3 cap.

## Cleanup, each checked (17:29 to 17:35 Central)

* Instance: `describe-instances` -> `terminated  User initiated (2026-12-18 23:29:08 GMT)`.
* Its volume: `describe-volumes` attached to the instance -> 0 (deleted on termination).
* Security group: deleted (`"Return": true`); `describe-security-groups` by name -> 0.
* Role: `get-role` -> `NoSuchEntity`.
* Instance profile: `get-instance-profile` -> `NoSuchEntity`.
* Key pair: none was created; `describe-key-pairs` matching `385` -> 0.
* S3: `s3 rm --recursive` on the prefix (weights, inputs, tar, log); then
  the prefix lists 0 objects and 0 in-flight multipart uploads; the bucket
  has no versioning, so nothing is kept.
* cnn_dailymail lived only in the host's HF cache, deleted with its volume.

Ended 17:36 Central; weekly usage 87% then (all models).

## For the board build (not done here; the Jetson was not touched)

The same `../board_build.sh` with the visual line changed to
`--min-image-tokens 128 --max-image-tokens 391 --max-image-tokens-per-image 391`,
from `~/jetpack-385-export2/onnx-VE.tar`.
