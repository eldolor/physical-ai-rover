---
kind: engineering
domain: cloud-vision
status: current
verified: 2026-10-02
parent: docs/cloud-vision/ARCHITECTURE.md
---

# Cloud vision -- engineering

How the vision service is built and deployed today. The what and the why
are in the [architecture spec](../../cloud-vision/ARCHITECTURE.md). This
document is true only until the implementation changes, and it is updated
in the same commit as the code.

## Implementation

| File | What it does |
|---|---|
| `service/vision_analyze/app.py` | FastAPI app. `create_app()` builds the routes. `_decode_image()` does the shared auth, JSON parse, base64 decode and size check. `_check_secret()` compares `x-app-secret` in constant time (`hmac.compare_digest`, 3.76 H2-9) through `_secret_matches()`, this service's copy of the repo's matcher (a non-ASCII secret in a browser's latin-1 form or a client's UTF-8); unset or empty is inert, a blank (whitespace-only) secret or one with no UTF-8 bytes admits no one, and `create_app()` refuses the latter at start (`_refuse_unusable_secret()`, 3.267 open work 7). `_target_object()` bounds the target and refuses a blank one (3.76 H2-8, round 2). Every route's model call goes through `_vision_call()` (round 3 P5): an `ImageRejected` from `vision_core` maps to its own 400/413; every other failure, Bedrock's `ValidationException` included, is 502 (round 3 P1). The request gate is `MAX_REQUEST_IMAGE_BYTES` (the Lambda payload); Bedrock's `MAX_IMAGE_BYTES` is checked by `vision_core` after conversion (round 3 P3). |
| `config/models.json` | Y17 (3.284): every cloud model id, the region pins, `EFFORT_MODELS`, the `/navigate` choices (in picker order) and the billed prices, and nowhere else in code. Keys: `anthropic_api.vision` (`brain/vision.py`); `bedrock.routes.{default,navigate,guidance,room,judge,board_summary}` (`vision_core.py`'s `MODEL_ID`, `NAVIGATE_MODEL_ID`, `GUIDANCE_MODEL_ID`, `ROOM_MODEL_ID`, and `brain/room_prior.py`; `admin_server.JUDGE_MODEL_ID`, `admin_server.BOARD_SUMMARY_MODEL_ID` (3.367.I)); `bedrock.navigate_choices`, `.regions`, `.effort_models` (`vision_core.py`; `room_effort_models` until 3.382); `bedrock.prices_per_mtok` (`control/admin_prices.py`); `inventory_judge` (`tools/inventory_label.py`). Readers: `brain/model_config.py` (brain and tools), `control/admin_prices.py` (its own read: the walks Lambda has no `brain/`), `vision_core._load_models()` (beside itself first -- the zip and the image are flat -- then the repo's `config/` when the module sits deep enough to have one; it logs the path it read). Each raises at import on a missing or unparseable file, naming the path; there is no default in code. The env vars below (`BEDROCK_*_MODEL_ID`) still override these ids. |
| `service/vision_analyze/vision_core.py` | Prompts, the model allow-list (from `models.json`), prompt variants, region pins, one `bedrock-runtime` client per region (`_get_client(model_id)`), the five `describe_image_bytes*()` calls (scene, person, navigate, guidance, room), `describe_room_prior()` and their `_parse_*_json()` parsers. |
| `brain/vision_text.py` | 3.440: the text and reply reading both sides share, one copy: the scene prompt's two wordings from one body (`SCENE_PROMPT_ROBOT` for `brain/vision.py`, `SCENE_PROMPT_PHOTO` for `/analyze`), `_EMPTY_SCHEMA`, `_loads_object()`, `_parse_scene_json()`, `DISTANCE_ESTIMATES`, `MAX_TARGET_CHARS`, `CLEAN_STOPS`, and the room prior's prompt, types, cap and parser. Standard library only. Logs as `vision`. The service imports it flat, as `vision_text`. |
| `brain/rooms.py` | `identify_room()` and `ROOM_FEATURES`: the service's room guesser too (flat, as `rooms`; until 3.440 a hand-kept copy, `rooms_core.py`). Drops non-string and empty items and refuses a non-list (3.76 H2-5: here the list is the model's unvalidated output). Imports nothing. |
| `service/vision_analyze/rooms.py`, `vision_text.py` | **Symlinks** to the two files above, not a copy the service owns: an edit made through one edits `brain/`'s file. They serve the suite and a local `uvicorn`. The builds copy the files from `brain/`, never the links, so the zip and the image hold regular files; a dangling link fails either build, and the image build imports `app` once, so a module left out stops it too. |
| `service/vision_analyze/requirements.txt` | `fastapi`, `uvicorn[standard]`, `boto3`, `pillow-heif`, `pillow` |
| `service/vision_analyze/Dockerfile` | `python:3.12-slim`, flat `/app`, `uvicorn app:app` on port 8080. `models.json` comes from the named build context `config`, and `rooms.py` and `vision_text.py` from `brain` (3.440): `docker build --build-context config=config --build-context brain=brain ...`, from the repo root. Used for local container runs. There is no ECS deployment since 2026-09-05. |
| `service/vision_analyze/tests/` | The service's own suite (`test_app.py`, `test_review_376h2.py`; `conftest.py` puts the service dir on `sys.path` so the flat imports resolve) |
| `service/lambda/vision_handler.py` | `handler = Mangum(app, lifespan="off")`, with `from app import app` as a FLAT import |
| `service/lambda/requirements-vision.txt` | Only what Lambda adds: `mangum`. Its comment says `boto3` comes from the runtime, but `build.sh` also installs `service/vision_analyze/requirements.txt`, which lists `boto3`, so the vision zip DOES bundle `boto3` (and `botocore`). See Known gaps. |
| `service/lambda/build.sh` | Builds both Lambda zips for `manylinux2014_aarch64` / CPython 3.12 with `--only-binary=:all:`, copies `app.py`, `vision_core.py`, `vision_handler.py`, `config/models.json`, and from `brain/` `rooms.py` and `vision_text.py` (3.440), to the zip ROOT (and `models.json` into the walks zip's `config/`, Y17), uploads to the deploy bucket, and prints the deploy command |
| `cloudformation/serverless.yaml` | `VisionFunction`, `VisionRole` (`bedrock:InvokeModel` on `arn:<partition>:bedrock:*:<account>:inference-profile/*` and `arn:<partition>:bedrock:*::foundation-model/*`: any region, because profiles route across regions, a `global.` profile's foundation-model ARN has an empty region, and `MODEL_REGIONS` pins Fable to us-east-1; Y19 S4, 3.267, `tests/test_auth_gate.py`; in the template, not deployed: the user's decision, 3.267), `ApiInvokeRole`, the HTTP API with `CredentialsArn` integrations, the routes, and the CloudFront behaviours |
| `brain/vision.py` | Manual only: no mission, sim run or hardware path calls it. `describe_image()`, `describe_frame()` and `describe_base64()` call the Anthropic Messages API with `MODEL` (`models.json`'s `anthropic_api.vision`, `claude-sonnet-5`), `max_tokens=500` and `ANTHROPIC_API_KEY`. Only `tests/manual_describe_image.py` and the mocked `tests/test_vision.py` / `tests/test_coverage_gaps.py` use it, `tests/test_review_376h2.py` imports its parser (`_parse_scene_json`), and `tests/test_models_parity.py` reads its `MODEL`. |

The client of `/navigate` in the brain (`brain/navigate.py`) belongs to
the policy domain. The replay client (`control/admin_server.py`'s
`post_navigate`) belongs to recordings.

## Interfaces

All POST bodies are JSON. When `APP_SHARED_SECRET` is set, every POST
route requires header `x-app-secret`. `GET /health` and
`GET /navigate/models` are not gated.

| Method, path | Request | 200 response | Errors |
|---|---|---|---|
| `GET /health` | none | `{"status": "ok", "env_label": <ENV_LABEL, stripped; "" when unset>}` (3.64: behind CloudFront this is what the twin's and the console's banners read) | none |
| `POST /analyze` | `image_base64`, `media_type` (default `image/jpeg`) | `obstacles_ahead[]`, `free_space`, `doorway_visible`, `important_objects[]`, `safest_direction`, `room_guess` (from `identify_room`) | 400 bad JSON, a body that is not a JSON object, a non-string `media_type`, missing `image_base64`, base64 that cannot be decoded at all, or a non-native image (HEIC) Pillow cannot read; 401 secret; 413 a request image over `MAX_REQUEST_IMAGE_BYTES` (4.5 MB), an image that would decode to more than `MAX_DECODE_PIXELS`, or bytes Pillow cannot open that are over `MAX_IMAGE_BYTES` (3.75 MB; a readable image over it is shrunk to fit instead, converted or native); 502 model failure, any Bedrock refusal included. Native-format bytes Pillow cannot open (non-image bytes labelled `image/jpeg`) and a mismatched `media_type` go to Bedrock and come back 502 (Known gaps); a native image with a side over 8000 px is shrunk and sent as JPEG, not sent as is. |
| `POST /describe` | same as `/analyze` | `summary`, `room_type`, `objects[]` | same as `/analyze` |
| `GET /navigate/models` | none | `default`, `models[{id,label}]`, `default_prompt`, `prompts[]` (sorted) | none |
| `POST /navigate` | `image_base64`, `media_type`, `target_object` (required), `searched_rooms[]` (optional; non-strings dropped), `model_id` (optional, must be in the list), `prompt_variant` (optional, must be in the list) | see the schema below | 400 missing or blank target, a target that is not a string or is over 200 characters (`MAX_TARGET_CHARS`), `model_id`/`prompt_variant` not a string or off the list (all checked before any Bedrock call); 401; 413; 502 (any Bedrock refusal). `searched_rooms` keeps non-blank strings, each cut to 64 characters, de-duplicated, the first 20 (the brain sends them sorted, so which 20 is arbitrary; 3.76 H2-8). |
| `POST /room` | `image_base64`, `media_type` (no target) | `room` (one lowercase name of at most three words, a leading article dropped, or `unclear`; a reply of `unknown`, `none` or `n/a` reads as `unclear`, `_ROOM_UNCLEAR`), `model_id`, `usage`; `_raw` (the reply, first 200 characters) only when it was not a name; `_stop` (Bedrock's `stopReason`, logged once as a warning) only when the reply did not end cleanly (not `end_turn` or `stop_sequence`: cut on `max_tokens`, a guardrail); such a reply is always `unclear`, even when its first word would pass as a name, with its text under `_raw` if there was any (3.70 S2b) | 400, 401, 413, 502 (as `/analyze`) |
| `POST /room-prior` | `target_object` (1-200 characters, spaces collapsed; no image) | 3.190.C: `reply` (the model's text, at most 2,000 characters), `stop` (Bedrock's `stopReason`), `prior` (this service's reading of the reply by the brain's rule -- `parse_room_prior`, a copy of `brain/room_prior.py`'s `parse` -- or null), `model_id`, `usage`. Text only, on `ROOM_MODEL_ID` with `/room`'s effort; the prompt is `brain/room_prior.py`'s `PROMPT` copied (`ROOM_PRIOR_PROMPT`; `tests/test_room_prior.py` pins the two identical). The brain re-reads and caches `reply` itself | 400 (no, blank, non-string or over-long target; a body not an object), 401, 502 (any model error) |
| `POST /guidance` | `image_base64`, `media_type`, `target_object` (required) | `target_visible`, `position` (`far_left`, `left`, `center`, `right`, `far_right`, `not_visible`), `proximity` (`near`, `medium`, `far`, `unknown`), `guidance`, `bounding_box` `{x_min,y_min,x_max,y_max}` in 0-1 or `null`; `_raw` when the reply held no JSON object; `_stop` as `/navigate`'s (3.382) | 400, 401, 413, 502 |

**`/navigate` reply.** The reply is `_NAVIGATE_EMPTY_SCHEMA` merged under
the model's JSON, then coerced by `_parse_navigate_json()`:

| Field | Values | Coercion |
|---|---|---|
| `target_visible` | bool | coerced to a real bool (handoff 4b): `true` or the string `"true"` (any case, trimmed) is true, anything else false -- before the reached-implies-visible check below. `brain/navigate.py` reads it with `is True`; `brain/tiered.py`'s `confirm_cloud()` (the cloud half of `confirm_arrival()`) reads the normalised `_navigate.target_visible` as the arrival's identity verdict (handoff 1a); `web-twin/app.js` reads it by truthiness (Robot view's zone highlight, `const zone = result.target_visible ? ...`). |
| `target_direction` | `left`, `center`, `right`, `not_visible` | trimmed and lower-cased, then anything off `TARGET_DIRECTIONS` becomes `not_visible` (handoff 4b) |
| `target_reached` | bool | `is True` only. Forced `false` when `target_visible` is false. |
| `obstacle_ahead` | bool | REMOVED when the variant's template does not ask for it (`variant_asks_obstacle()`). Otherwise coerced like `target_visible` (handoff 4b). `brain/navigate.py` reads it with `is True`; in Robot view the OBSTACLE banner is strict (`=== true`) while the HUD's OBS row and the haptic/audio cue read it by truthiness -- harmless since the service coerces it (handoff 4b). |
| `room_guess` | string | non-string, or empty after `strip()`, becomes `unclear`; any other string passes through stripped, so an invented label (`"spaceship"`) reaches the caller as a room |
| `action` | `FORWARD`, `LEFT`, `RIGHT`, `REVERSE`, `STOP` | anything else becomes `STOP` |
| `reasoning` | string | |
| `distance_estimate` | `within_one_step`, `a_few_steps`, `far`, `unknown` | off-list becomes `unknown`; always present |
| `path_ahead` | `open_floor`, `blocked`, `unclear` | off-list becomes `unclear`; always present; never used to recompute `obstacle_ahead` |
| `model_id`, `prompt_variant` | the model and wording that answered | added after parsing |
| `usage` | a dict, `{input_tokens, output_tokens}`; always present | from Bedrock's `usage`; each count may be `null` when Bedrock omits it |
| `_raw` | the unparsed text | only when the reply held no JSON object |
| `_stop` | Bedrock's `stopReason` | only when the reply did not end cleanly (not `end_turn` or `stop_sequence`: cut on `max_tokens`, a guardrail), logged once as a warning (3.382). A reply cut mid-JSON also carries `_raw` and reads as `STOP` with `target_visible` false: safe, and a stalled step |

All four parsers read the reply through `_loads_object()` (3.76 H2-1,
H2-2, round 2 S7). It tries the whole text, then the content of the first
```` ``` ```` fence, then the first object `json.JSONDecoder().raw_decode`
reads from the first `{` -- so prose before or after the JSON, or a
```` ``` ```` inside a JSON string, no longer loses the answer. The result
must be a JSON OBJECT. `brain/vision.py` mirrors it (round 2 S5). Valid JSON that is not an object (a
list, `null`, a number) is a parse failure like any other: the empty
schema plus `_raw`, HTTP 200. It used to escape as a `TypeError` and a
502, which the brain reads as the cloud being unreachable. A parse
failure is the model's answer, not an outage: at arrival it reads as "not
confirmed" (`confirm_cloud()` needs an explicit `target_visible: true`),
which is the documented fail-safe direction (3.47's rule: only transport,
5xx, 408 and 429 are unreachable).

**Image handling.** `_bedrock_image_format()` maps `image/jpg` to `jpeg`.
Any format outside `gif`, `jpeg`, `png`, `webp` (in practice iPhone HEIC)
is transcoded to JPEG with Pillow and `pillow_heif` before the call
(`_convert_to_jpeg()`), all through `_prepare_image()`. This is how the
architecture spec's "converted to an accepted format" is met today. A
converted image is fitted, not refused (round 2 S4): sides capped at
`MAX_IMAGE_SIDE_PX` (8000) and encoded at quality 85; if still over
`MAX_IMAGE_BYTES`, scaled once by 0.9 x sqrt(limit / size) and re-encoded,
then by 3/4 per pass in the rare case it is still over (round 3 P5), so a
48 MP iPhone HEIC can be described. A conversion Pillow cannot do raises
`ImageRejected(400)`; a native image over `MAX_IMAGE_BYTES` raises
`ImageRejected(413)` -- both before any Bedrock call. A native image
(JPEG, PNG, GIF, WebP) over `MAX_IMAGE_BYTES` or with a side over 8000 px
(read from the header by `Image.open`, no pixel decode) goes through the
same shrink and is sent as JPEG (3.76 round 4, G2); one Pillow cannot open
is sent, or refused 413, exactly as before. Small native images are sent
untouched. Every open goes through `_open_image()`, which reads the size from the
header with Pillow's own bomb check off (it raised before the size was
known, so a 14000 px flat PNG skipped the shrink); this service's ceiling
is `MAX_DECODE_PIXELS` instead: an image that would decode to more pixels
is a 413 before any pixel is decoded, converted or native. A JPEG is
decoded through `draft()` at the smallest scale that still covers the
target size, so the ceiling applies to that reduced decode (3.76 round 5).

**What is not validated before the model call.** `_decode_image()` only
base64-decodes, with `base64.b64decode()`'s default non-strict mode (it
discards characters outside the alphabet rather than refusing them), and
checks the size. It never opens the bytes as an image. So a body whose
base64 decodes to something that is not an image, or that does not match
its `media_type`, goes to Bedrock and comes back as a 502 ("Vision ...
failed: ... ValidationException ..."). A HEIC that Pillow cannot open is
a 400 since 3.76 H2-3.

**CORS.** `allow_origins` comes from `ALLOWED_ORIGINS`, defaulting to
`http://localhost:5173` and `http://localhost:8000`. Methods are `POST`
and `OPTIONS`; headers are `Content-Type`, `x-app-secret` and (Y18)
`x-mission-id`. The deployed function sets no `ALLOWED_ORIGINS`. It relies
on same-origin through CloudFront.

**The mission ID (Y18, 3.309).** The brain sends `x-mission-id` on every
call. `MissionLogMiddleware` (pure ASGI, added last so outermost) holds the
request's ID and logs one line per request on the `vision_analyze` logger,
which is set to INFO so the line survives Lambda's WARNING root:
`<METHOD> <path> -> <status> in <ms> ms mission=<id>` (`-` with no header;
a preflight is not logged); `_vision_call`'s failure line ends with the same
`mission=<id>`. `MISSION_HEADER`, `MISSION_ID_MAX` (160) and
`clean_mission_id()` are a hand mirror of `robot/identity.py`'s (this
directory imports nothing from the repo); `tests/test_trace_header.py` reads
the constants here and both test files pin the same cleaning cases.

**Edge routing** (`cloudformation/serverless.yaml`). API Gateway routes
`POST /analyze`, `POST /describe`, `POST /navigate`,
`GET /navigate/models`, `POST /room`, `POST /room-prior` (3.190.C), `POST /guidance` and `GET /health` to the vision
integration. CloudFront has a behaviour for `/analyze`, `/describe`,
`/navigate`, `/navigate/*`, `/room`, `/room-prior`, `/guidance` and `/health`, each with
`CachingDisabled` and `AllViewerExceptHostHeader` (forwarding `Host` makes
API Gateway answer 403).

## Parameters and configuration

| Key or constant | Default | Unit | Read in | Why |
|---|---|---|---|---|
| `BEDROCK_MODEL_ID` (`MODEL_ID`) | `us.anthropic.claude-opus-5-5` (since 2026-12-15, 3.382; `models.json` `bedrock.routes.default`) | id | `vision_core.py` | Base model for `/describe`, and the fallback for `/analyze`. Sonnet 4.5 until 3.382, when Bedrock refused it to this account ("marked by provider as Legacy and you have not been actively using the model in the last 30 days"); the user chose Opus 5.5 over Sonnet 5.5, which needs a Marketplace subscription. 3.382, effort `low`, 20 frames each: 0 of 40 cut, all parsed, at most 468 tokens out; 3.15 s and 3.47 s median, but p90 10.18 s and 12.75 s and a maximum of 22.06 s (criterion 7 FAILED): two `/describe` calls ran past `_BEDROCK_CONFIG`'s 20 s `read_timeout` and would have been 502s. |
| `BEDROCK_ANALYZE_MODEL_ID` | `MODEL_ID` | id | `vision_core.py` | `/analyze` shares the default route with `/describe`: Opus 5.5 since 3.382 (Sonnet 4.5, refused by Bedrock since, before) |
| `BEDROCK_NAVIGATE_MODEL_ID` (`NAVIGATE_MODEL_ID`) | `us.anthropic.claude-opus-5-5` (Claude Opus 5.5 since 2026-12-15, 3.382; `models.json` `bedrock.routes.navigate`) | id | `vision_core.py`; set by the template's `NavigateModelId` (same default, `tests/test_models_parity.py`) | The user's choice, made when AWS listed Opus 4.5 as LEGACY (since 2026-11-23; end of life 2027-05-23, `get-foundation-model`, read 2026-12-15). Checked against Opus 4.5 under today's prompt on 20 labeled frames of three walks (3.382): at effort `low`, 0 of 20 cut, 20/20 valid JSON, `target_visible` 0 wrong and no false YES (Opus 4.5 the same), FORWARD 8 to 7, 2.11 s median and 3.53 s max for the Converse call from us-east-2 (Opus 4.5: 1.85 s median). Not ranked by a replay against the other choices. Opus 4.5 held the route from 2026-08-29, chosen by replay: all 22 frames of `red-backpack-20260829-195904`, FORWARD rate 0.591 (13/22) under `default`, obstacle-aware. The code default and the template default are held equal by a test (Y17). |
| `BEDROCK_GUIDANCE_MODEL_ID` (`GUIDANCE_MODEL_ID`) | `us.anthropic.claude-opus-5-5` (since 2026-12-15, 3.382; `models.json` `bedrock.routes.guidance`) | id | `vision_core.py` | The user's choice (2026-12-15), accepting the higher cost a call. 3.382, effort `low`, 20 real frames: 0 cut, 20/20 valid JSON, at most 185 tokens out, 1.73 s median and 2.76 s max. Nova Lite held it before; its claimed measurement ("~3x Sonnet's latency with matching accuracy") was never recorded (UNCONFIRMED). Never replayed. |
| `BEDROCK_NAVIGATE_MODEL_CHOICES` | the 7 in `models.json` `bedrock.navigate_choices` | comma list | `_load_navigate_model_choices()` | Overrides the allow-list without a code change. Labels then equal the ids. `NAVIGATE_MODEL_ID` is always added to the list (3.76 H2-6), so the advertised default is pickable. |
| `BEDROCK_MODEL_REGIONS` | `us.anthropic.claude-fable-5-1` and `global.anthropic.claude-fable-5-1` to `us-east-1` (`models.json` `bedrock.regions`) | `model=region` list | `_load_model_regions()` | Fable 5.1 was refused from us-east-2 and us-west-2 ("data retention mode 'default' is not available", 2026-09-21). An empty string drops every pin. |
| `NAVIGATE_PROMPT_VARIANT` (`DEFAULT_PROMPT_VARIANT`) | `default` | name | `vision_core.py` | One shipped wording (decided 2026-09-03). An unknown name logs a warning and becomes `default`, so replies and `/navigate/models` report what actually runs (3.76 H2-6); `describe_image_bytes_navigate()` itself raises `ValueError` on an unknown variant rather than running another (round 2 S8). |
| `APP_SHARED_SECRET` | unset (no auth) | string | `app.py` | Set from the template's `VisionSharedSecret`. Empty means `/navigate` is publicly billable. |
| `ALLOWED_ORIGINS` | localhost:5173, localhost:8000 | comma list | `app.py` | Local dev only |
| `MAX_IMAGE_BYTES` | 3,750,000 | bytes | `vision_core.py` (`_prepare_image()`, after any conversion) | Bedrock's per-image limit, from botocore's `bedrock-runtime` model (`ImageSource`: "no more than 3.75 MB, 8000 px, and 8000 px"); 5 MB was the Anthropic API's. 3.76 H2-4. |
| `MAX_DECODE_PIXELS` | 50,000,000 | pixels | `vision_core._convert_to_jpeg()` | Measured peak RSS of decode + convert + thumbnail + encode (fresh process, laptop): 48.8 MP (an iPhone 48 MP photo) 604 MB, 50 MP 686 MB, 64 MP 540-792 MB by shape, 81 MP 878 MB, 100 MP 1234 MB. The function has 1024 MB and the app ~60 MB; above the ceiling a 413, never an OOM kill with nothing logged (3.76 round 5). |
| `MAX_REQUEST_IMAGE_BYTES` | 4,500,000 | bytes | `app.py` (`_decode_image()`) | Lambda's 6 MB (6,291,456 B) synchronous payload: base64 makes 4.5 MB about 6.0 MB, plus the JSON. A gate at 3.75 MB here refused the HEIC photos conversion would have shrunk (round 3 P3). |
| `MAX_TARGET_CHARS`, `MAX_SEARCHED_ROOMS`, `MAX_ROOM_CHARS` | 200, 20, 64 | chars, entries, chars | `app.py` | Caller text that goes into the prompt is bounded (3.76 H2-8) |
| Bedrock client `connect_timeout` / `read_timeout` / `retries` | 5 / 20 / `total_max_attempts: 1` | s | `vision_core._BEDROCK_CONFIG` | Under the function's 30 s, so a hung call raises and is logged (502) instead of the function being killed; botocore's default read timeout is 60 s (3.76 H2-11). One attempt: botocore's default retried a read timeout 5 times (measured against a local socket), each retry a possible second paid call (round 2 S1). `tests/test_review_376h2.py` pins attempts x (connect + read) below the template's `Timeout`. |
| `_RETRYABLE_CODES`, `_RETRY_BACKOFF_S`, `_CALL_BUDGET_S` | `ThrottlingException`, `ServiceUnavailableException`; 1; 28 | -; s; s | `vision_core._converse()` | One attempt also dropped botocore's retry of a throttle, so `_converse()` retries those two codes (refusals before any work) ONCE, after 1 s, only if elapsed + 1 s + a whole attempt (25 s) still fits 28 s; otherwise the error stands (502). Round 3 P2. Elapsed runs from the request's entry (`mark_request_start()` in `_decode_image()`, a context variable), so decoding and any conversion count (round 4, G1). |
| `maxTokens` | 936 (`/analyze`, `/describe`: `SCENE_MAX_TOKENS`, `DESCRIBE_MAX_TOKENS`, 500 until 3.382; twice the longest reply seen, 468), 600 (`/navigate`, `/guidance`: `NAVIGATE_MAX_TOKENS`, `GUIDANCE_MAX_TOKENS`, 300 until 3.382), 256 (`/room`, `ROOM_MAX_TOKENS`), 512 (`/room-prior`, `ROOM_PRIOR_MAX_TOKENS`: 3.116.C's, as measured) | tokens | `vision_core.py` | Opus 5.5 always thinks and its thinking counts against the cap; effort is the only control (default `medium`). Every call to an id in `EFFORT_MODELS` (`models.json` `bedrock.effort_models`, `us.anthropic.claude-opus-5-5` today) sends `output_config.effort` `low` (`EFFORT`, through `additionalModelRequestFields`, `_effort_fields()`); `/room` and `/room-prior` since 3.70 S2b, `/navigate`, `/guidance`, `/analyze` and `/describe` since 3.382. Measured on real calls: at 16 every `/room` call stopped on `max_tokens` with no text (3.70 S2b; at low effort, 57 tokens out); without effort, 4 of 10 `/navigate` calls stopped on `max_tokens` at 300 (3.382, pass A); at low effort 0 of 20, at most 291 tokens (median 126), `/guidance` at most 185. 600 gives the 291 room: the model does not see the cap, so a larger one changes no reply that ends under it and only bounds a long one's cost. Only ids a real call confirmed get the field: older Claude models and other vendors refuse it (every call a 502); a thinking id off the list gets none and shows as cut replies with `_stop`, and start-up logs a warning for each route whose default is off the list (`_warn_without_effort`). A model picked per request (the `/navigate` allow-list) gets the field by the same rule. `BEDROCK_ROOM_MODEL_ID` is stripped where it is read, and an empty one is the default |
| `BEDROCK_ROOM_MODEL_ID` (`ROOM_MODEL_ID`) | `us.anthropic.claude-opus-5-5` (`models.json` `bedrock.routes.room`) | Bedrock id | `vision_core.py`, `serverless.yaml` `RoomModelId` | `/room`'s and `/room-prior`'s model (3.190.C: the one 3.116.C measured; the brain reads its cache under the same id, `brain/room_prior.py` `MODEL_ID`, pinned equal): the user's choice for room labels (2026-10-13), confirmed with two real Converse calls on walk frames from us-east-2 that day. The brain and the service read the one key; the template parameter is held equal by `tests/test_models_parity.py` |
| `VisionFunction` `Timeout` / `MemorySize` | 30 / 1024 | s / MB | `serverless.yaml` | A `/navigate` call to Opus 5.5 at effort low took 2.11 s median, 3.53 s max (3.382, 20 Converse calls from a cloud container to us-east-2, the Lambda not in the path). A `/navigate` call to Opus 4.5 took 3.6 s a step when measured (`PLAN-onboard-perception.md`; the three 2026-09-21 models answered in 2.7-5.9 s, UNCONFIRMED: no plan or evaluation record holds those three figures), with up to two calls in flight from Robot view (`serverless.yaml:211`'s comment says "1-3s" for the same call). 30 s bounds a hung call. |
| `VisionFunction` runtime / architecture | `python3.12` / `arm64` | | `serverless.yaml`, `build.sh` | arm64 is cheaper and must match the wheels `build.sh` pulls |

**The `/navigate` allow-list** (`_DEFAULT_NAVIGATE_MODEL_CHOICES`, in picker order):

| Id | Label | Evidence |
|---|---|---|
| `us.anthropic.claude-opus-5-5` | default (since 3.382) | 20 labeled frames against Opus 4.5 (3.382); not ranked by a replay |
| `us.anthropic.claude-opus-4-5-20251101-v1:0` | previous default | replay, 22 frames; LEGACY on Bedrock since 2026-11-23, end of life 2027-05-23 |
| `us.anthropic.claude-fable-5-1` | unmeasured | confirmed by a real call on 2026-09-21 (`docs/archive/CLAUDE-2026-10-06.md`); the 2.7 s on frame 0010 of `blue-bottle-20260907-142454` is UNCONFIRMED; region-pinned |
| `us.anthropic.claude-opus-5` | unmeasured | confirmed the same day; 4.9 s on the same frame UNCONFIRMED |
| `us.openai.gpt-6-astra` | unmeasured | confirmed the same day; 5.9 s on the same frame UNCONFIRMED |
| `qwen.qwen3-vl-235b-a22b` | non-Anthropic axis | replay: FORWARD rate 0.773 under `default`, `obstacle_rate` 0.000 |
| `amazon.nova-lite-v1:0` | cheap baseline | replay: wandered without arriving; drives into a wall-only frame. UNCONFIRMED: no record of "22/22 FORWARD into a couch", which this row said until 2026-12-02 |

Claude Sonnet 4.5 ("cautious, the control": FORWARD rate 0.000 under `default` in the full 5x3 of 2026-09-02) left the list in 3.382: Bedrock refuses it to this account as legacy and unused since 2026-12-15, so picking it made every step a 502 (the user, 2026-12-15).

**Prompt variants** (`NAVIGATE_PROMPT_VARIANTS`):

| Name | Differs from `default` by | Status |
|---|---|---|
| `default` | none | shipped |
| `default-with-distance` | adds question 6 and the `distance_estimate` field | measured on 80 frames: `within_one_step` 60%. Must not drive a veto. |
| `next-step-obstacle` | rewrites questions 2 and 5 | replay only. FORWARD rate on the 22-frame invalid corpus (2026-08-30): Opus 4.5 0.318, Sonnet 4.5 1.000, Qwen3-VL 1.000: the always-FORWARD mode. Question 5 broke it, not the region change (`docs/archive/CLAUDE-history-2026-09.md`, the 2026-08-30 and 2026-09-02 matrices) |
| `next-step-and-walls` | `next-step-obstacle` plus a clause about walls | replay only; same corpus and date: Opus 0.455, Sonnet 0.955 (one frame in 22 off `next-step-obstacle`), Qwen 1.000 (nothing). Do not promote |
| `center-third-path` | question 2 asks about the bottom of the centre third; adds `path_ahead` | replay only; measured 2026-09-02 (same 22 frames): Opus 0.591, Sonnet 0.091 (still the never-FORWARD stall), Qwen 0.818. Moves question 2 alone, which is how question 5 was blamed for `next-step-obstacle`'s result. Not promoted |
| `bearing-only` | removes question 2 and `obstacle_ahead` | M1 (`PLAN-microduck-transplants.md`, 2026-09-02): the only variant with no degenerate cell on the 22-frame replay (Sonnet 0.000 to 0.591); not promoted |

Every variant is accepted by `/navigate` from any caller. "Replay only" is
a convention. The service does not enforce it.

## Procedures

**Run the service's suite** (no AWS, every model call mocked):

```bash
pytest service/vision_analyze/tests/ -q      # expect: 223 passed (2026-12-02: 129 + 86 + 8)
```

It lives apart from `tests/` because both directories are named `tests`.
A bare `pytest` from the repo root relies on the `__init__.py` files to
tell them apart.

**Run it locally against real Bedrock** (needs AWS credentials with
`bedrock:InvokeModel`; a real call costs money):

```bash
cd service/vision_analyze && APP_SHARED_SECRET=test ALLOWED_ORIGINS='*' \
  uvicorn app:app --port 8080
curl -s localhost:8080/navigate/models | python -m json.tool
# expect: {"default": "us.anthropic.claude-opus-5-5", "models": [...7...], "default_prompt": "default", "prompts": [...6...]}
```

The twin's Settings default the vision URL to port 8080 on localhost.

**Port 8080 is shared with the tunnel proxy.** `service/tunnel/run.sh`
starts its proxy on 127.0.0.1:8080 (operations owns that layout), so the
local vision service and the tunnel stack cannot both use it. While the
tunnel stack is up, the twin's vision URL depends on where the page was
loaded from:

| Page served from | Vision URL |
|---|---|
| CloudFront (the deployed site) | the site itself (same origin) |
| the tunnel's public domain (ngrok) | `https://<domain>/vision` |
| the laptop, through the proxy or the robot server | `http://127.0.0.1:8080/vision` |

`service/tunnel/proxy.py` forwards `/vision/*` to the DEPLOYED vision
service (`PROXY_VISION_URL`) and answers the preflight itself, because the
serverless stack answers no `OPTIONS` and sends no CORS headers; pointing
a tunnel-served page straight at the site fails as "Load failed". The
bare `:8080` (no `/vision`) is the robot server behind the proxy, and
`/navigate` there answers 404.

To use a LOCAL vision service while the tunnel is up, start it on
another port, for example `--port 8085`, and set the twin's vision URL
(or the walks service's `VISION_URL`) to match. Symptom of the collision:
uvicorn exits with `address already in use`, or, if the proxy won,
`/navigate` answers 404 from the robot server behind it.

**Build and deploy the function.** The canonical procedure, including the
region, both secrets and the expected output, is "Deploy the functions" in
the [operations engineering spec](../operations/ENGINEERING.md#procedures).
Do not copy the deploy command here: run the one `service/lambda/build.sh`
prints, which carries `--region` and the zip keys for this build. Both
functions deploy together from `cloudformation/serverless.yaml`; pass
`VisionSharedSecret`, or the vision function runs with no auth.

Vision-specific smoke test, against the stack's `ApiEndpoint` output (the
gateway without CloudFront) and then the `SiteUrl` output (which already
ends in `/`):

```bash
curl -s <ApiEndpoint>/health                 # {"status":"ok","env_label":""} (the label, when the stack sets one)
curl -s <SiteUrl>navigate/models             # default + 7 models + 6 prompts
```

A 403 on the second line only is the CloudFront `Host` forwarding fault
in Failure signatures below.

**Add a model to the allow-list.**

1. Make one real Converse call with a real walk frame, from the DEPLOYED
   region (`us-east-2`, not the laptop's ambient region). Confirm the reply
   parses inside 300 tokens. The most faithful call is the service's own
   `/navigate`, run locally against Bedrock with the candidate as the only
   allowed model, so the real prompt, parser and token cap are used (a real
   call costs money; stop the tunnel stack first, or pick another port):

   ```bash
   cd service/vision_analyze && AWS_REGION=us-east-2 \
     BEDROCK_NAVIGATE_MODEL_CHOICES=<new id> uvicorn app:app --port 8085 &
   sleep 3   # until uvicorn logs "Application startup complete"
   python -c 'import base64,json,sys; print(json.dumps({"image_base64": base64.b64encode(open(sys.argv[1],"rb").read()).decode(), "media_type":"image/jpeg", "target_object":"blue bottle", "model_id":sys.argv[2]}))' \
     recordings/blue-bottle-20260907-142454/frame-0010.jpg '<new id>' \
     | curl -s localhost:8085/navigate -H 'content-type: application/json' -d @- | python -m json.tool
   kill %1
   ```

   Expected: a 200 whose JSON has `action` in the vocabulary,
   `target_visible`, `reasoning`, `model_id` equal to the new id, a
   `usage.output_tokens` below 600, and NO `_raw` or `_stop` key (`_raw` means the
   reply did not parse as JSON). A 502 whose detail carries
   `ValidationException` or `AccessDeniedException` means the model is not
   usable from that region (Failure signatures). The bare Bedrock call,
   without the service, has this shape (AWS CLI v2 takes the image bytes
   as base64 inside the JSON):

   ```bash
   B64=$(base64 < recordings/blue-bottle-20260907-142454/frame-0010.jpg | tr -d '\n')
   printf '[{"role":"user","content":[{"image":{"format":"jpeg","source":{"bytes":"%s"}}},{"text":"Is a blue bottle visible? Reply with ONLY JSON: {\\"action\\": \\"FORWARD|LEFT|RIGHT|REVERSE|STOP\\", \\"target_visible\\": true|false, \\"reasoning\\": \\"...\\"}"}]}]' "$B64" > /tmp/converse-msg.json
   aws bedrock-runtime converse --region us-east-2 --model-id '<new id>' \
     --messages file:///tmp/converse-msg.json --inference-config maxTokens=600 \
     --query '{text: output.message.content[0].text, stop: stopReason, usage: usage}'
   ```

   Expected: `stop` is `end_turn` (not `max_tokens`) and `text` is a JSON
   object. This proves the model answers from the region; only the
   `/navigate` call above proves the service's prompt parses.
2. Add the model to `config/models.json`'s `bedrock.navigate_choices`
   labelled "unmeasured", and its billed price to `bedrock.prices_per_mtok`
   if known (Cost Explorer; a guessed price is worse than none).
3. If the model only answers elsewhere, add a `bedrock.regions` pin.
   Update the values pinned in `service/vision_analyze/tests/test_models_config.py`.
4. Redeploy (operations procedure above).
5. Expected after the deploy: `curl -s <SiteUrl>navigate/models` lists the
   new id with label `unmeasured`.
6. Rank the model only after a replay (recordings domain).

**Change the default navigate model.** Change `config/models.json`'s
`bedrock.routes.navigate` and the template's `NavigateModelId` default in
the same commit (`tests/test_models_parity.py` fails until both agree, and
pins today's value: update it there too), then redeploy. Confirm it from a live reply, not from the code: expected,
`GET <SiteUrl>navigate/models` reports the new id as `default`, and a
`POST /navigate` with no `model_id` echoes it in `model_id`. The old id in
either place means the env var (the template parameter) still wins.

**Change a shared prompt, parser or room rule (3.440).** Edit `brain/vision_text.py` or
`brain/rooms.py`; there is no second copy. The edit reaches `/analyze` or `/room-prior` at the
next deploy, with nothing changed under `service/`, so treat it as a change to a paid route:

1. `pytest tests/test_vision_parity.py` fails on a changed prompt, type, cap or allow-list, and on
   any change to the request a route sends, and says the change reaches the paid route and needs a
   deploy. If the change is meant, update the pin in the same commit.
2. `python -I evaluations/vision-shared-3440/capture.py <tree> <out.json>` on `dev`'s tree and on
   yours, then compare: only the requests you meant to change may differ. It calls no model.
3. Confirm a prompt change with a real call, then redeploy (operations procedure above).

Both files import the standard library only: neither the zip nor the image has a `brain/`.

**Failure signatures.**

| Symptom | Cause |
|---|---|
| `Runtime.ImportModuleError` at cold start | The zip was not flat, or a dependency is missing (`pillow-heif` was missed once). `tests/test_lambda_packaging.py` guards it. |
| 403 and nothing in the function's logs | Invocation is going through a resource policy (a Function URL, or an integration with no `CredentialsArn`) |
| 403 from API Gateway through CloudFront | The viewer's `Host` header is being forwarded (wrong origin request policy) |
| 502 with `ValidationException ... data retention mode` | The model is not enabled in this region. Pin it. (Kept 502 on purpose, 3.76 round 3 P1: as a 4xx it would end an arrived mission `failed` without 3.47's late re-ask.) |
| 502 with `AccessDeniedException` | The model is in the catalogue but not invokable on the account |
| The twin's Robot view says "Load failed" | The page is cross-origin from the service. The Settings connection check reports it. |

## Verification

| Test | What it proves |
|---|---|
| `service/vision_analyze/tests/test_mission_trace.py` (Y18, 6 tests) | A `/navigate` call's line, a refused call's and a model failure's each carry the request's `x-mission-id`; no header logs `-`; a bad header is cleaned and capped; the mirror cleans as `robot/identity.py` does; the preflight allows the header |
| `service/vision_analyze/tests/test_app.py` (147 collected, passing 2026-12-15) | Each route's validation and status codes (400/401/413/502); every `describe_*` judges the image before it makes a Bedrock client, so a too-large image is a 413 even where no client can be made (the Jetson, no AWS region: was a 502, 2026-11-01); searched rooms forwarded and sanitised; `model_id` and `prompt_variant` rejected off-list before any model call; `/navigate/models` publishes both lists; each variant changes only what it claims (string-surgery tests); `distance_estimate` and `path_ahead` always present and coerced; `obstacle_ahead` stripped under `bearing-only` even when volunteered; region pins and per-region client caching; pins emptied by env; `/room` (3.70 S2): the name verbatim, no target needed, 400/401/502 as the others, a reply cut to one short lowercase name or `unclear` (with `_raw`); 3.70 S2b: low effort and a 256-512 cap on `ROOM_MODEL_ID`, effort only to `ROOM_EFFORT_MODELS` (near misses and unconfirmed spellings pinned without it; both defaults pinned on it; a warning at start-up otherwise), a reply not ending cleanly is `unclear` with `_stop` and one warning, the id stripped and never empty; 3.382: `/navigate` and `/guidance` send low effort and a 600 cap to Opus 5.5, `/analyze` and `/describe` low effort and 936, no effort to any picked or configured id off `EFFORT_MODELS`, both defaults pinned on the list, a cut reply carries `_stop` (and `/navigate` reads as `STOP`), a warning at start-up for a default off the list; `/room-prior` (3.190.C): the reply returned raw with the service's reading of it, a malformed reply a 200 with `prior` null, a model error a 502, a bad target a 400 with no call, the secret enforced |
| `service/vision_analyze/tests/test_review_376h2.py` (86) | 3.76 H2: non-object JSON replies and fenced replies with trailing prose parse; unreadable or oversized (3.75 MB, also after conversion) images are 400/413 with no Bedrock call; any `important_objects` survives `/analyze`; `identify_room()` ignores empty and non-string items; non-object bodies and a non-string `media_type` are 400; an unknown default variant and a default model missing from the picker are corrected; target and room lengths bounded; the client's timeouts fit in Lambda's. Round 2: a read timeout is attempted once (local socket); unhashable `model_id`/`prompt_variant` are 400; converted images are shrunk under the byte and 8000 px limits; JSON with prose around it parses; the navigate call refuses an unknown variant; one image limit; a blank target is 400. Round 3: every Bedrock refusal (ValidationException, AccessDenied) is 502 on all four routes; a throttle or ServiceUnavailable is retried once, only once, not for other codes, and not when the budget is spent (stub client); a 4.2 MB BMP declared non-native is shrunk and sent; the request gate is the Lambda bound and fits 6 MB; shrinking takes at most 3 encodes. Round 4: the retry budget counts a slow conversion before the call (a clock stub); a native image over 8000 px or over the byte limit is shrunk to JPEG; a small one is sent untouched; unreadable native bytes are sent as before. Round 5: an image over Pillow's bomb limit is still measured and shrunk; over `MAX_DECODE_PIXELS` is a 413 (native and converted); a JPEG is decoded at reduced size |
| `tests/test_review_376h2.py` | 3.76 H2: the deploy bucket keeps Lambda zips at least 365 days (rollback; the text only -- the live value needs the explicit deploy in the operations spec), `sync.sh` waits for the invalidation to complete, attempts x Bedrock timeouts fit the template's `Timeout`; round 2: the `brain/rooms.py` and `brain/vision.py` mirrors, and (round 3 P4) `/mission/start` refusing a blank target or one over `brain.navigate.MAX_TARGET_CHARS` for the cloud policies (`vision`, `tiered`) with 400, while a 250-character `frontier` target still starts |
| `tests/test_serverless_routes.py` | Every vision route has an API Gateway route and a CloudFront behaviour, and no gateway route points at a path no app serves |
| `tests/test_lambda_packaging.py` | The vision zip installs the service's own requirements, those cover its imports, `mangum` is packaged, and `boto3` is not LISTED in `requirements-vision.txt`. It reads requirement files, not the built zip, so it does not catch that `boto3` is bundled anyway through the service's own list. |
| `tests/test_cfn_templates.py` | cfn-lint over the templates. Skips without cfn-lint. |
| `tests/test_models_parity.py` (13) | Y17 (3.284): no model-id literal outside `config/models.json` and the excluded trees (`git grep --untracked`; tests, docs, evaluations, `cloudformation/`); `serverless.yaml`'s `NavigateModelId`/`RoomModelId` defaults equal `models.json`; every other model parameter in a live template fails it (the deleted `admin.yaml`/`service.yaml` are frozen records, exempt); the brain, admin and inventory values byte for byte as before Y17; `build.sh` ships the file to both zips and the Dockerfile copies it; a missing or broken file raises naming the path |
| `service/vision_analyze/tests/test_models_config.py` (8) | Y17: `vision_core`'s defaults byte for byte as before (choices in order, region pins, effort ids); a flat copy (the zip's layout, no repo above) loads the same values; the copy beside the module wins, and the real candidate list puts it first; the image's `/app/vision_core.py` (two parents) gets no repo fallback instead of an `IndexError` at import (review); no stray copy beside the module in the repo; no file anywhere fails the import naming where it looked |
| `tests/test_vision_parity.py` (20) | 3.440 (3.415 before it): each side takes the shared names by import and defines, changes or shadows none; the links point at `brain/`; the shared files import only the standard library; the three shared prompts (sha256), the shared values and one whole request a route (sha256, less the model id) are pinned; loading a shared file, either way, loads no other module of ours or a package; each sender sends `SCENE_PROMPT`, no `system`, and parses with `_parse_scene_json`; what `build.sh` and the Dockerfile copy starts in an empty directory, and is on the push gate's risky list. |
| `tests/test_vision.py` (9) | `brain/vision.py`'s parsing and frame entry points, with the API mocked |

**Not automated:** the real Bedrock call. After any change to
`vision_core.py`'s model call, verify it by hand with one live `/navigate`
against the deployed `ApiEndpoint`.

**Checklist for a change:** the service suite is green; the route is
listed in the gateway and in CloudFront; the code default and the
template parameter agree; a live reply echoes the expected `model_id` and
`prompt_variant`.

## Known gaps

- **`/analyze` and `/describe` have no caller in the repo.** The twin
  lists them only to strip a pasted route suffix
  (`VISION_SERVICE_ROUTES`). Both are still routed and tested.
- **Stale docstrings and comments.** `app.py`'s header still calls the
  service "ECS Fargate replacement", and says `ANTHROPIC_API_KEY` is required.
  `vision_core.py`'s header still describes a private subnet and a VPC
  endpoint, and its model note (`vision_core.py:43`) names
  `cloudformation/service.yaml`'s `NavigateModelId`. That template's stack
  was deleted on 2026-09-05; the live parameter is `NavigateModelId` in
  `cloudformation/serverless.yaml`, which the comment above
  `NAVIGATE_MODEL_ID` (`vision_core.py:116-121`) names `serverless.yaml` but still cites the deleted `service.yaml` for where it started; `vision_core.py:43` and `:244` also still cite `service.yaml`.
  The code below all of them is current.
- **`boto3` is bundled although the packaging says it is not.**
  `service/vision_analyze/requirements.txt` lists `boto3`, and `build.sh`
  installs that file into the zip, so the vision function carries its own
  `boto3`/`botocore` (about 10 MB) instead of the runtime's. Harmless
  today; the comment in `requirements-vision.txt` and the test name
  `test_boto3_is_not_bundled` overstate what is checked.
- **`room_guess` is coerced only partly**: it falls back to `unclear`
  when non-string or empty, so an invented label passes. The flags and
  `target_direction` (and `/guidance`'s `target_visible`) are coerced in
  the service since handoff 4b; the coercion takes effect on the deployed
  Lambda only after `service/lambda/build.sh` and a stack deploy.
- **Non-image bytes in a native format reach Bedrock.** The route layer
  base64-decodes non-strictly and never opens a JPEG/PNG/GIF/WebP, so a bad
  upload costs a call attempt and comes back 502. **Known limit (3.76
  round 3 P1):** Bedrock answers a malformed frame, a deployed-wrong model
  id, "on-demand throughput not supported" and a model not enabled in the
  region all with `ValidationException`, and the class cannot tell them
  apart. All are 502, so the brain reads a malformed frame Bedrock rejects
  as the cloud being unreachable (an arrival ends `arrived_unconfirmed` and
  re-asks later) -- the safer reading for the misconfigurations.
- **No throttling at the edge.** The HTTP API stage sets no throttling and
  the function no reserved concurrency; anyone holding the shared secret
  can call `/navigate` as fast as they like (3.76 H2-8, a template change
  that needs a deploy). The raw `ApiEndpoint` is as reachable as
  CloudFront, behind the same secret.
- **Error `detail` carries the botocore message** (it can name the
  function's role ARN). Kept: only a secret holder sees it, and the brain
  words its errors by what came back (3.64 D7r).
- **The two scene prompts differ, on purpose.** `SCENE_PROMPT_ROBOT` frames
  the view as the robot's. `SCENE_PROMPT_PHOTO` frames it as a photo taken by
  the owner and asks for specific object names. The rest is one text
  (`brain/vision_text.py`, 3.440).
- **The arrival coercion is tested.**
  `test_target_visible_and_obstacle_ahead_are_real_booleans` feeds
  `_parse_navigate_json()` a string `"true"`, and
  `test_a_string_false_cannot_pass_the_reached_implies_visible_guard`
  (`test_app.py`) feeds `target_reached: true` with
  `target_visible: "false"` (handoff 4b). No gap remains here.
- **No automated test of the real model call,** and no measurement of
  the three 2026-09-21 models beyond one frame each.
- **Bedrock throughput is shared** account-wide and per region. Replay
  bursts have been throttled (the recordings domain handles retries).
- **Not yet earned: this spec's `verified:` stays 2026-10-02** (3.298). Read in
  code and plan on 2026-12-02: every route, parser, constant, template
  property, build step and variant measurement above, and the test counts
  (223 = 129 + 86 + 8). Still unverified (the lists below are not exhaustive: also the "answered inside the 300 cap" and Opus 5.5 230-300 / 57 token figures, and the Fable us-east-2 / us-west-2 refusals, which rest on code comments): the three UNCONFIRMED figures and
  claims marked so above (Opus 4.5 "10/22" and the red blanket, the 2.7 / 4.9 /
  5.9 s latencies, Nova Lite's 22/22 row, Nova's guidance "3x" note); that each
  model id answers on Bedrock (no paid call was made; the ids are as
  `config/models.json` and 3.70 / 2026-09-21 records say); and the mirror
  procedure's text, which 3.293 is also editing and is not on `origin/dev`.
