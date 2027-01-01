---
kind: engineering
domain: operations
status: current
verified: 2026-12-02
parent: docs/operations/ARCHITECTURE.md
---

# Operations -- engineering

How the system is deployed, reached and checked today. The what and the
why are in the [architecture spec](../../operations/ARCHITECTURE.md). This
document is true only until the implementation changes. No secret values,
account IDs or hostnames appear here: each is named by the stack output or
file that holds it.

## Implementation

**Live infrastructure** (region `us-east-2`, all CloudFormation):

| Stack (default name) | Template | Holds |
|---|---|---|
| `vision-picar-serverless` | `cloudformation/serverless.yaml` | CloudFront distribution; private static S3 bucket read through an Origin Access Control; API Gateway HTTP API (`$default` stage, auto-deploy); `VisionFunction` and `WalksFunction` (Python 3.12, arm64, 1024 MB); `ApiInvokeRole`, the credentials role the gateway assumes |
| `vision-picar-recordings-s3` | `cloudformation/recordings-s3.yaml` | The walk bucket. Exports `<stack>-BucketName`, `-BucketArn`, `-AccessPolicyArn`. Imports nothing |
| deploy bucket | `cloudformation/deploy-bucket.yaml` | The Lambda zips. Adopted by resource import, not recreated. Exports `<stack>-BucketName` |

**Deleted 2026-09-05, kept as history only** (they back nothing):
`cloudformation/network.yaml`, `service.yaml`, `twin.yaml`, `brain.yaml`,
`admin.yaml`, `recordings.yaml`, `cdn.yaml`, `teleop-robot.yaml`,
`teleop-brain.yaml`. Their images are `service/twin/`, `service/brain/` and
`service/admin/`; all three are kept for B5 (`CLAUDE.md` section 4 and each
directory's README agree).

**Build and publish scripts:**

| File | What it does |
|---|---|
| `service/lambda/build.sh` | Builds two zips with `pip --platform manylinux2014_aarch64 --only-binary=:all:` for cp3.12. The vision zip is flat: `service/vision_analyze/` app files plus `service/lambda/vision_handler.py` and `config/models.json` (Y17: `vision_core.py` refuses to import without it). The walks zip carries all of `control/*.py`, the Lab console's page and files (`control/lab.html`, `lab.css`, `lab.js`, `admin.js`, `metrics.js`, and `web-shared/ui.css`), `config/robot.yaml`, `config/models.json` (the prices and the judge's model, read by `control/admin_prices.py`; Y17) and `service/lambda/walks_handler.py`. Uploads to `s3://<bucket>/lambda/<name>-<UTC stamp>.zip` and prints the deploy command |
| `service/static/sync.sh` | Uploads the rows `service/static/release.py` prints, each with `put-object` and an explicit content type and cache policy, then invalidates `/*` and waits for `Completed`. It does not use `aws s3 sync`, which would guess a type for the extensionless `admin` and `metrics` keys |
| `service/static/release.py` | 3.310 (Y20 part B): the upload rows, in order. The twin (`publish` `versioned` or `both`) under `v/<VERSION>-<sha12>/<key>` with `public, max-age=31536000, immutable`; then the root objects (`root` or `both`: the Lab console, `ui.css`, the PWA manifest and icons) with their own cache policy; then, LAST, the root `index.html`: `web-twin/index.html` with `<base href="/v/<prefix>/">` inserted after `<head>` -- the one put that flips every new page load. Refuses (exit 1, nothing put) on a malformed `VERSION`, no git, a twin file, `VERSION` or `assets.json` modified or untracked against `HEAD`, a page with its own `<base>` or not one `<head>`. `release.py prefix` prints the prefix |
| `service/static/assets.json` | The site: the twin's files, `manifest.json`, icons, and the Lab console: `control/lab.html` at the keys `admin`, `metrics` and `lab` (3.132 Stage 4), `lab.css`, `lab.js`, `admin.js`, `metrics.js`. Deploy the walks function before the page: without `GET .../estimate` every confirm reads "the cost could not be worked out" (it still asks). Cache `none` = `no-cache, must-revalidate`; `day` = `public, max-age=86400` (a versioned key is always `immutable`, whatever its row says). `publish`: `versioned`, `root` or `both` (3.310; `release.py`) |

**The tunnel** (`service/tunnel/`):

| File | What it does |
|---|---|
| `service/tunnel/run.sh` | Sources the secrets files, exports the variables below, sets `WORLD_MODE` from `ROBOT_MODE` when it is unset or empty (sim -> sim, anything else -> none), then starts three uvicorns on 127.0.0.1: robot :8000 (through `robot/locked_serve.py` since 3.155, its command line still `... uvicorn robot.server:app ...`: the robot server's touched pages are memory-locked first, `mlockall(MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT)`, when the memlock limit is unlimited -- `picar-stack.service`'s `LimitMEMLOCK=infinity` -- and otherwise it serves unlocked; one `robot server memory lock:` line says which), brain :8001 with `ROUTE_PREFIX=/brain`, proxy :8080. With `SIM_MOTOR_BOARD=fake` it first starts the simulated body's programs (`PLAN-ros-alignment.md` 3.36): `sim/body_server.py` on `SIM_BODY_URL` (default :8002) and one `sim/sensor_server.py` per entry of `SIM_SENSORS_URL` (default :8003 and :8004), exporting both URLs and `SIM_BODY_SHM` (default `picar_sim_body`) for the robot server. Refuses to start when `LOCAL_SECRET` is empty or under 16 characters (an empty one left `require_secret()` inert on the public tunnel; 3.76 H3-1); `VISION_SECRET` is optional (3.76 H3-3). With `INVENTORY_BUCKET` unset it looks the bucket up (3.46: `aws cloudformation list-exports`, the recordings stack's `vision-picar-recordings-s3-BucketName` export) and exports it for the brain; set, even to empty (3.55: local only), it is exported as given and nothing is looked up; a lookup that fails or finds none leaves it unset, so the brain falls back to `config/robot.yaml`'s `inventory_bucket`, never to the opt-out. The lookup is bounded (`--cli-connect-timeout 3 --cli-read-timeout 5`, one attempt; 3.76 H3-14). Under `SIM_LIDAR=fake` it removes a stale link first and exits if none appears in 5 s (3.76 H3-17). Its cleanup kills only its own children, so the ngrok agent survives, and waits up to 8 s for them to finish, once (the INT/TERM trap only exits; the EXIT trap cleans up) (3.76 H3-15) |
| `service/tunnel/proxy.py` | FastAPI catch-all. `/brain/*` -> brain; `/vision/*` -> the deployed vision service, answering `OPTIONS` itself with 204; everything else -> robot. Forwards the path as sent (`raw_path`, so `%2F`/`%23` stay encoded; a raw non-ASCII byte is percent-encoded once). On the REQUEST it drops `host`, `content-length` and the hop-by-hop headers (RFC 9110 7.6.1, plus any `connection` names), and refuses a body over `MAX_BODY_BYTES` (16 MB) with 413 before buffering it, and answers 503 while more than `MAX_INFLIGHT_BYTES` (48 MB) of bodies are buffered across requests; on the RESPONSE it drops `content-encoding`, `content-length` and the hop-by-hop headers, rewrites a `location` naming the robot or brain upstream to a path on the tunnel, and adds permissive CORS headers to `/vision/*` replies and to robot or brain 5xx (the robot and brain answer CORS themselves, except on an unhandled 500). The `/vision` preflight echoes the requested headers. An upstream error (or an invalid URL) becomes a JSON 502 `upstream <url> unreachable`; the proxy's own 413/503/502 carry `access-control-allow-origin: *`. Timeout 120 s. 3.76 H3 |
| `service/tunnel/restart.sh` | Stops whatever holds :8000/:8001/:8080 (graceful, then `kill -9` after 5 s), plus the simulator programs' ports under `SIM_MOTOR_BOARD=fake` (3.36; :8002-8004 unless the URLs say otherwise), restarts `run.sh` detached (log `~/.vision-picar-tunnel.log`), then polls both `/health` routes, and under the fake board the body program's too, until each reports the checkout's `git rev-parse --short HEAD`. The robot and brain are polled THROUGH the proxy (:8080), the secret goes to curl on stdin (never the command line), and it asks both again through the proxy 5 s later before saying OK. Where `picar-stack` is a systemd unit in any state but stopped (the Jetson) it refuses, naming the bench's stop and the unit's restart. 3.76 H3 |

ngrok itself is configured outside the repo: `ngrok start picar` uses the
user's own ngrok config, pointing at :8080.

**The tailnet** (3.392): `tools/jetson/tailnet_serve.sh`, run on the Jetson
and by `install_services.sh` after the stack answers. It needs `tailscale`
on PATH, `tailscale status --json` with `BackendState` `Running` and a
`Self.DNSName`, and refuses (exit 1, nothing set) otherwise, while any
`AllowFunnel` entry of `sudo tailscale serve status --json` is true, or
when that read fails or is not a JSON object (an unknown config never
passes for one without Funnel; `null` reads as empty). Every config is
checked, the top level and each `Foreground` session's. It runs
`sudo timeout 60 tailscale serve --bg http://127.0.0.1:8080`, stdin closed,
only when the `Web`
entry `<name>:443` handler `/` does not already proxy there, reads the
config back (Funnel there refuses too), then asks `https://<name>/health` up to 10 times, 3 s apart,
and prints `https://<name>`. `install_services.sh` turns any failure, or a
missing `tailscale`, into a WARNING and keeps ngrok.
`tests/test_tailnet_serve_3392.py` covers it with Tailscale stubbed.

**Health and identity:**

| File | What it does |
|---|---|
| `control/health.py` | `python -m control.health`. `check_robot()`, `check_brain()`, `check()`, `render()`. Exit 0 on OK, 1 otherwise |
| `robot/identity.py` | `identity(service, config_path)` -> `{service, version, git_revision, executable, config_path}`; `log_identity()` logs it at WARNING. Revision from `GIT_REVISION`, else `git rev-parse --short HEAD`, else `unknown`. `version` (3.310, Y20 part B): `release_version()`, the repo's `VERSION` file (one line, CalVer `YYYY.M.N`, month 1-12, `VERSION_PATTERN`), `unknown` when absent, unreadable or malformed; never raises. Since Y18 (3.309) also the mission trace and the logging every server installs (below) |
| `VERSION` | The release tag (3.310), bumped by hand at a release. Read by `robot/identity.py` (into `/health`'s `identity.version` on both servers) and `service/static/release.py` (the twin's prefix). `control/health.py` prints it on the `build` line as description, never a verdict input |

`robot/server.py` and `control/brain_server.py` each call `log_identity()`
at start-up and publish the result as `identity` on `GET /health`. Before
it, each calls `configure_logging()`, and so does the local VLM service.

**Logging (Y18, 3.309; 3.45 before it):** `configure_logging()` always
installs one stderr handler on the root logger (idempotent), at
`PICAR_LOG_LEVEL` or INFO when it is unset or not a level (a warning, never
fatal). Before Y18 it was installed only when the variable was set, and an
unset deployment logged WARNING and above only. The handler writes to the
`sys.stderr` of the moment (a handler holding the stream it was built with
wrote into a closed one after a test's capture or a harness's redirect). Its
line is `<epoch> <LEVEL> <logger> mission=<id> <message>` (`TEXT_FORMAT`; `-`
outside a mission): the ID before the message, so a reader that takes a
message's tail (`json.loads` of an `explore {...}` line, eleven evaluation
scripts) reads it unchanged, and the four regex readers anchored on
`<LEVEL> <logger> <message>` (`evaluations/slam-345/judge.py`,
`tour_goals.py`, `evaluations/nav2-cancel-3260/stretches.py`, `walls.py`)
allow an optional `mission=\S+ `. `LOG_FORMAT=json` makes it one JSON object
a line: `t`, `level`, `logger`, `msg`, `mission_id` (and `exc`). uvicorn's
`uvicorn`, `uvicorn.error` and `uvicorn.access` loggers lose their own
handlers and propagate to it, so its access lines carry the ID too; a logger
uvicorn left with no handler (`--no-access-log`) stays off. The `httpx`
logger is held at WARNING or above.

**One mission ID end to end (Y18, 3.309):** the brain names a mission at the
top of `launch()` (`control/brain_server.py` `new_mission_id()`: the UTC
start to the microsecond, then the target, as since 3.55) and makes it the
process's mission (`set_mission_id()`) before the robot's
`/autonomy/resume`, so that call carries it. Every outbound client of the
brain merges `mission_headers()`, `{"x-mission-id": <id>}` (robot, world,
navigator, no-go zones, the cloud's `/navigate`, `/room`, `/room-prior`,
the model check, the metrics row, the local VLM). The header carries
`clean_mission_id()` of the name: letters, digits and `-._:` (anything else
becomes `_`: `...Z-red backpack` is sent as `...Z-red_backpack`; no brace,
so a reader that takes an `explore {...}` line's JSON from its first `{`
still finds it), at most `MISSION_ID_MAX` 160 characters. The runner keeps the name itself (its
files and S3 keys are unchanged). The brain keeps the ID after the mission
ends (a late confirmation, a report written after the end) until the next
start names another; a start refused before its runner is in puts the
previous ID back. A server that receives the header holds it for that
request only (`MissionTraceMiddleware`, pure ASGI, so the route's thread and
uvicorn's access line see it). The robot server adopts an ID for its
background lines (the wheel loop, the watchdog, a person's D-pad) only at
its authenticated `/autonomy/resume`, from that request's own header: it
joins its 3.171 counter to it (`robot mission <N> opened by <driver> is
brain mission <id>`, kept as the mission's `trace`; a Start with no header
joins and stamps nothing). At the brain's `/autonomy/mission-closed` for that
mission (open, or already closed by a person's Stop) it logs the pair again
and drops the ID if it is still that mission's. A request that merely
carries the header (the brain's calls after its mission ended, an
unauthenticated `/health`) never changes what the process stamps. The cloud logs it too (the cloud-vision spec).
`evaluations/mission-trace-3309/live.py` measures it on one live mission.

**Mission metrics:**

| File | What it does |
|---|---|
| `control/metrics_client.py` | `row_for(status, git_revision=, config=, walk=)` builds a row from `MissionRunner.status()`; `started_at` is `finished_at` less the status's `budget.elapsed_s` (it was always null before 3.76 F13). `ship_run()` POSTs it and never raises. `ship_run_async()` does it on a daemon thread, which is how "off the mission's path" is met |
| `control/metrics_routes.py` | `register_metrics_routes(app, store, require_secret)`, mounted by `control/admin_server.py` and so by the walks Lambda |
| `control/metrics.js` | The Lab console's Metrics tab (was its own page until 3.132 Stage 4), served at `/metrics` from the static bucket. It loads once connected and while its tab is shown; with no secret it asks the person to connect and shows no error. Chart strokes are `var(--accent-*)`, so they follow the theme. Every stored value is escaped before it reaches the page (3.76 F14: a mission's target, typed by a person, ran as script in the page that holds the walks secret). Only the newest load paints, and an error clears the last window's numbers (3.76 N2) |

`MissionRunner._ship_metrics()` (`control/mission_runner.py`) calls the
shipper last, after the mission has ended; a late confirmation (3.53) re-sends
the same row (same `run_id`) with its verdict.

## Interfaces

**Public routes** (CloudFront behaviour and API Gateway route both
required):

| Path | Function | Notes |
|---|---|---|
| `POST /analyze`, `POST /describe`, `POST /navigate`, `GET /navigate/models`, `POST /room`, `POST /room-prior`, `POST /guidance`, `GET /health` | vision | cloud-vision owns their behaviour |
| `ANY /recording/{proxy+}`, `GET /stats` | walks | recordings owns their behaviour |
| `ANY /metrics/{proxy+}` | walks | see below |
| everything else | static bucket | default behaviour, `index.html` at `/` |

**Metrics routes** (`x-app-secret` = the walks secret, except where a row
names the rover token or the admin secret, 3.380.G):

| Method, path | Request | Response |
|---|---|---|
| `POST /metrics/runs` | Since 3.380.G a board posts with its rover token (`x-rover-token`) and the stored row adds `rover`; since 3.380.E the token is the only way in: no token, the walks secret, or a revoked or unknown token is 401. A row another rover stored is not replaced (409); a row the walks secret stored before 3.380.E (`rover: null`) may be; the check reads the held row first, and a read that fails is 503. `MetricsRun`: `run_id` (matches `^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$`), `started_at`, `finished_at`, `git_revision`, `policy`, `config`, `outcome`, `cancelled_by` (`stop` or `dpad` when `outcome` is `cancelled`, else null; 3.76 C9 -- deploy the walks function before any brain sends it; a walks function that does not know the field (422, `extra_forbidden` on `cancelled_by`) gets the row again without it, so only the label is lost, never the run; a refused value is not retried), `steps`, `target_object`, `walk`, `stats` (the tier's stats verbatim; since `50b2293` `cloud_calls` includes one `arrival_confirmation` call per arrival the cloud decides, so a release comparison across that commit shows the step; since 3.80.C a clear local VLM answer, and since 3.98 a simulator arrival, make none). Extra fields are refused (422); a `run_id` that fails the pattern, or that the store refuses (`x..y`, 3.76 F7), is a 400 | `{stored, day}`. Stored in the walk store as container `metrics-YYYY-MM-DD` (one per UTC day, beside the walks), object `<run_id>.json` |
| `POST /metrics/board-backup/presign` | 3.380.C, by content since 3.380.H: presigned PUTs for up to 100 blobs of the board's backup in one call. Behind the rover token (`x-rover-token`; the walks secret is refused, 401), and the rover is the token's: `{blobs: [{sha256, size}, ...]}`, 1 to 100 items (`MAX_BATCH`), each hash once a call; extra keys 422 at either level, a `board` or `rover` field included. `sha256` 64 lowercase hex; `size` an integer 0 to 5 GB (a string or a boolean 422). A store with no bucket (the local walk store) is 503, and so is a signing failure. | `{blobs: [...]}`, one answer a blob in the request's order: `{sha256, key, have: true}` when `fleet/<rover>/blobs/<sha256>` is held with that length and checksum (a `head_object` with `ChecksumMode`, 8 at a time); else `{sha256, key, url, expires_in: 900, headers}`: a SigV4 URL for that key whose signed headers include `content-length` and `x-amz-checksum-sha256`, so S3 refuses other bytes. Another rover's copy of the same bytes is never `have`. Signed by its own `s3v4` client: the default client in us-east-1 signs SigV2, which leaves the checksum in the query and drops the length |
| `POST /metrics/board-backup/snapshot` | 3.380.H: record a manifest the rover already stored as a blob as its snapshot for the day. Rover token; `{sha256, size}` of the manifest blob, `size` 1 to 64 MB (`MAX_MANIFEST_GZ`), extra keys 422. The manifest is gzip, JSON lines: a header `{format: 1, git, unsent: {files, bytes}}` (`git` null or 7-64 lowercase hex), then one `[path, sha256, size, mtime_ns, mode]` a file (`path` by the presign path rule below, `mode` 0 to 0o7777), with a sixth element, exactly `"archived"`, for a file the board freed (3.380.F; its blob is checked and counted like any other). The service reads it as a stream with caps (a line 768 bytes, 512 MB unpacked, 1,000,000 files) and refuses with 422: bytes that are not the named hash and length, not gzip or cut short, a bad header or line, a path named twice, one hash with two sizes. Path rule: relative, at most 512 bytes, at least two segments (the root's label first), each `^[A-Za-z0-9_][A-Za-z0-9._+=@-]{0,254}$` without `..`, and no segment matching the secret rule (`backup_routes.SECRET_RE`). The hold check trusts the blobs the rover's latest snapshot names (checked when it was written; retention frees only blobs no kept snapshot names) and HEADs the rest, 8 at a time, up to 2,000 (`HEAD_LIMIT`); past that, with no readable previous snapshot, it lists `fleet/<rover>/blobs/` (one call a 1,000) and checks every hash. When the last full check (`full_check` in the pointer) is 7 days old (`FULL_CHECK_DAYS`) or dated ahead of today, it lists as well, so a blob lost some other way is found within a week; a listing that runs past 8 s (`FULL_CHECK_BUDGET_S`) gives way to the HEADs and the full check is tried the next day | `{date, key, files, bytes}`: `fleet/<rover>/snapshots/<YYYY-MM-DD>.json` (`{format, date, received_at, manifest_sha256, manifest_size, files, bytes, archived, unsent, git, full_check, forgotten}`; `archived` counts the files marked so, since 3.380.F; `forgotten` the rows dropped, since 3.380.J), dated by the service's UTC clock, never the board's; a second the same day replaces it. 409 `{detail, missing, count}` when the manifest, or a blob it names, is not under this rover's prefix with that size (at most 1,000 hashes shown), and nothing is written. A read, list or write that fails is 503 |
| `GET /metrics/board-backup/snapshots`, `GET /metrics/fleet/snapshots?rover=` | 3.380.I (`control/fleet_routes.py`): the snapshot list a restore picks from. The first behind the rover token, its own rover only (a `rover` query parameter is ignored); the second behind the admin secret (a rover token 401), `rover` by the enrol rule (else 422). Each pointer is read with the registry's own client, 8 at a time (`fleet_retention.pointers`, then each object up to 64 KB); one that is not JSON, not dated as its key, or without a valid `manifest_sha256` and a `manifest_size` of 1 byte to 64 MB lists under `unreadable` and is never offered, as does a `.json` key there whose name is not a date. A store with no bucket, or a listing that fails, is 503 | `{rover, snapshots, unreadable}`, oldest first, each `{date, received_at, manifest_sha256, manifest_size, files, bytes, archived, unsent, git, forgotten, forgot_at}`. `Cache-Control: no-store` |
| `POST /metrics/board-backup/fetch`, `POST /metrics/fleet/fetch` | 3.380.I: presigned GETs for a restore. Rover token `{blobs: [<sha256>, ...]}` (the token's rover), or admin secret `{rover, blobs}`; 1 to 100 hashes (`RESTORE_BATCH`), each 64 lowercase hex and once a call; extra keys 422 (a `rover` field on the rover route included). Nothing is read: a blob that is not there answers the GET with 404, and the board checks every byte against the hash it asked for. Signed by the same `s3v4` client as the presign route; a signing failure, or a store with no bucket, is 503 | `{rover, blobs}`, in the request's order, each `{sha256, key, url, expires_in: 900}`, `key` exactly `fleet/<rover>/blobs/<sha256>`. `Cache-Control: no-store` |
| `POST /metrics/fleet/forget` | 3.380.J (`control/fleet_routes.py`, `control/fleet_retention.py`): the owner's forget, behind the admin secret as enrol is (a rover token or none 401, the secret unset 503). `{rover, paths, dry_run}`: 1 to 100 paths, each by the snapshot route's path rule after one trailing `/` is dropped; a path names that file or every file under it; extra keys 422. It reads every version the bucket keeps of the rover's snapshot pointers (a collected one keeps its bytes for the noncurrent rule's 90 days) and each one's manifest. A dry run writes nothing. A store with no bucket, or a read that fails, is 503 | `{rover, files, snapshots, older, bytes, dry_run}`: the (path, blob) pairs found, the current snapshots and the older pointer versions naming one. After a real forget also `{rewritten, forgotten, erased, freed, deleted, pending, error}` from the pass it runs; 202 with `pending: true` when the pass ran out of its 20 s (`FORGET_BUDGET_S`): the pairs are stored and the next scheduled pass finishes it. `Cache-Control: no-store` |
| `POST /metrics/board-backup/status` | 3.380.K (`control/fleet_routes.py`): the board's status after a pass. Rover token; the rover is the token's. `BoardStatus`: `board` (a label, 64 characters), `at`, `counts` (any of `pending`, `sent`, `rejected`, `gone`, `archived` -> `{files, bytes}`, integers 0 or more), `last_ok`, `last_error` (400 characters), `snapshot` (`at`, `date` `YYYY-MM-DD`, `error`); the board's local `roots` stay on the board. Extra keys at any level 422, a `rover` field included; times finite. At most 16 KB (413); not JSON 400. A registry the service cannot write is 503 | `{stored}`: `fleet/<rover>/status.json` as `{rover, received_at, status}`, `received_at` by the service's clock; each post replaces the last. No rover reads it back |
| `GET /metrics/fleet/rovers` | 3.380.K: the owner's fleet list, behind the admin secret (a rover token under any header, the walks secret or none 401; the secret unset 503). Every rover ever enrolled, read 16 at a time, five reads a rover: its record, `status.json`, J's `retention.json`, the listing of its snapshot pointers and the latest pointer. A read that fails, or an object that is not what it should be, names itself in the row's `errors` and the rest of the row still lists; past 10 s (`LIST_BUDGET_S`, inside the API's 30 s) no further read starts, and a row cut short keeps what it read with `unread: true`, nulls what it did not (never a zero that looks read) and names the skipped reads in `errors.budget`; a read already running gets 2 s more (`LIST_GRACE_S`) and is then left to finish on its daemon thread, its row `{rover, unread: true}`. Each call has its own 16 threads, so its queued reads never wait behind another call's; at most 64 fleet-list threads are alive at once across calls (`MAX_LIVE_THREADS`), hung ones included, so after four calls' worth of hung reads a later call finds no thread until the S3 client's own timeouts end them (since 3.380.M, 3 s to connect and 10 s a read, 3 tries in all: about 45 s at worst), and a row with no thread to read it lists `unread`. A rover listing that runs past both, finds no thread, or fails is 503, naming which; a stored number that is not finite lists as null; at most 1,000 rovers (`truncated`). A registry listing that fails is 503 | `{at, count, unread, truncated, rovers}`, each row `{rover, active, enrolled_at, revoked_at, last_backup: {snapshot_date, snapshot_at, sent_at}, pending, rejected, archived: {files, bytes, in_snapshot}, last_error, status, snapshot, retention, errors}`: `snapshot_date` and `snapshot_at` are the service's latest pointer, `sent_at` the board's `last_ok`; `pending`, `rejected` and `archived` the board's counts, `in_snapshot` the pointer's `archived` (3.380.F); `last_error` the board's, else its snapshot error; `retention` J's last pass or null. `Cache-Control: no-store` |
| `GET /metrics/fleet/usage?rover=` | 3.386 (`control/fleet_routes.py`): the rover's `usage.json` as the retention run wrote it, behind the admin secret (a rover token, the walks secret or none 401; the secret unset 503). `rover` by the enrol rule, else 422; a read that fails 503 | `{rover, usage}`: `usage` null before a run wrote one, else `{at, date, days: {YYYY-MM-DD: {bytes, blobs}}, storage: {current, noncurrent: {bytes, blobs}, classes: {class: bytes}}, split: {at, named, unnamed, unnamed_new} or null, grace_days, rebuilt?: {at, kept, reason}}`: `rebuilt` appears after a damaged usage was kept aside and rebuilt (3.394). `Cache-Control: no-store` |
| `GET /metrics/fleet/snapshot-summary?rover=&date=` | 3.386: a day's totals by root (a path's first component) and its change from the kept day before, behind the admin secret as above. `rover` by the enrol rule and `date` `YYYY-MM-DD`, else 422; no pointer for that day 404. Reads both manifests as `snapshot-files` does, inside its 20 s; the day's own unreadable is 503, the day before's unreadable is named in `previous_error` and the change fields are null | `{rover, date, manifest_sha256, previous: {date, manifest_sha256} or null, previous_error, roots: [{root, files, bytes, archived, archived_bytes, bytes_before, added, added_bytes, changed, changed_bytes, removed, removed_bytes}], total}`: changed is the same path with other bytes, `changed_bytes` the new size; the change fields are null on the first kept day. `Cache-Control: no-store` |
| `GET /metrics/fleet/snapshot-files?rover=&date=&prefix=&archived=&offset=&limit=` | 3.380.L (`control/fleet_routes.py`): one page of a day's manifest for the Lab's Backups tab, behind the admin secret (a rover token, the walks secret or none 401; the secret unset 503). `rover` by the enrol rule, `date` `YYYY-MM-DD`, `prefix` at most 512 bytes, `offset` 0 to 10,000,000, `limit` 1 to 500 (`FILES_PAGE_MAX`), else 422; no pointer for that day 404. Reads the pointer, then its manifest blob (`fleet_retention.read_manifest`, checked against its hash, at most 64 MB) with the registry's own client, and streams it, stopping at the page's end; a whole read past 20 s (`FILES_BUDGET_S`) is 503. Entries keep the manifest's order; a row that is not the stored shape is skipped. A pointer that names no manifest, another day, or a manifest that is not stored is 503 | `{rover, date, manifest_sha256, files, archived, forgotten, offset, entries: [{path, size, mtime_ns, mode, archived}], next}`: `next` the next page's offset or null. The hash rides on every page, since a forget rewrites the day's manifest. `Cache-Control: no-store` |
| `POST /metrics/fleet/enrol`, `POST /metrics/fleet/revoke` | 3.380.G (`control/fleet_routes.py`): behind the owner's admin secret (`x-fleet-admin-secret`, compared in constant time against `FLEET_ADMIN_SECRET`); unset, shorter than 16 characters or equal to the walks secret, 503, never open; a rover token or the walks secret is 401. `{rover}`, extra keys 422; `rover` 1-32 of `[a-z0-9-]`, starting with a letter or digit, and never `tokens` or `rovers` (else 422). Enrol deletes the rover's old token object, writes `fleet/rovers/<rover>.json` naming the new token's SHA-256, then `fleet/tokens/<sha256>.json` naming the rover, in that order, so a failure part way leaves no working token the owner was not given (run it again). A rover token is live only while both objects agree: the lookup reads the token's object, then the rover's record, and requires the record's hash to be this token's (two reads at any fleet size; one before the review, which let two enrols at once leave both tokens live). A stored object that is not a JSON object is damage and answers 503, never "absent". The token is `rvr_` and `secrets.token_urlsafe(32)`; only its hash is stored. Revoke deletes the token object and marks the record `revoked_at`. A registry the service cannot write is 503 | Enrol: `{rover, token}`, `Cache-Control: no-store`, the only time the token is shown. Revoke: `{rover, revoked: true}`; 404 a rover never enrolled |
| `POST /metrics/hw-rollups` | 3.366.E: one closed hardware/software metrics rollup from the board (`tools/jetson/hw_rollup.py`), behind the rover token since 3.380.G (a registry that cannot be read is 503). Since 3.380.E the walks secret is refused (401); the rows it stored before then keep `rover: null` in the pre-fleet containers: `HwRollup` -- `schema` 1, `kind` `mission` or `day`, `id`, `part`, `job`, `start_wall`, `end_wall`, `rows`, `boot_ids`, `revisions`, `metrics` (name -> `unit`, `lo`, `lo_at`, `hi`, `hi_at`, `mean`, `n`), and optional (3.367.E) `source` (`logger` or `reconstructed`), `outcome` (40 characters) and `provenance` (an object), which the board leaves out and `tools/jetson/hw_backfill.py` sets on a rollup rebuilt from older logs. At most 64 KB (413); not JSON or not an object 400; extra fields or a wrong type 422; `part` 1-999, `lo`/`hi`/`mean` and their times finite (NaN or infinity 422). The id is made safe by the board's own rule (`safe_id` = `hw_rollup.safe_name`: other characters to `_`, `..` to `__`, an `x` before a first character that is not a letter or digit, at most 112, no trailing dot), so every id is stored; a store that fails is a 503. The stored row adds `rover`, the token's. Since 3.380.K a rover-token post goes to the rover's own container, so 100 rovers each keep a rollup of the same id; a walks-secret post (no rover) goes to the pre-fleet container, where a row a rover stored before K is not replaced (409). The check reads the object first; a store read that fails is 503. The board sets a 400, 409, 413 or 422 aside as `.rejected` and retries anything else, a 401 included, so a board enrolled late sends its outbox then. 3.367.G: `open: true` marks the logger's open day or mission so far, stored as `<name>.open.json` beside the closed copy's `<name>.json`, so no order of requests can put one over the other; a closed copy is stored without an `open` key. | `{stored}`. Container `metrics-hw-<kind>.<rover>` for a rover's post (3.380.K; a rover id never holds a `.`, so a container names one rover), the pre-fleet `metrics-hw-mission` or `metrics-hw-day` for the walks secret's (the `metrics-` prefix keeps all of them out of the walks listing), object `<safe id>[.pN].json`; a repeat replaces it |
| `GET /metrics/hw-trends?days=&rover=&legacy=` | 3.367.A: the board's rollups read back for the Lab's Board health tab, behind the walks secret. `days` 1-90 (default 14, else 422): UTC days up to today. 3.380.K: with `rover` (a rover id, else 422), objects are listed in the rover's own containers (`metrics-hw-day.<rover>/`, `metrics-hw-mission.<rover>/`), plus the pre-fleet `metrics-hw-day/` and `metrics-hw-mission/` rows that name it, plus with `legacy=true` the pre-fleet rows that name no rover (the one board before the fleet); a name in both is read once, the rover's copy, because a day's parts are combined. With no `rover` the read is `jetson`'s with `legacy` (`LEGACY_ROVER`, the id 3.380.E enrols the one board under), whatever `legacy` says: before the enrol that is every pre-fleet row with no rover, as before the fleet, and a pre-fleet row a rover other than `jetson` stored (3.380.G's token posts, before K) shows only under its `rover`. Objects whose name starts with an earlier day are not fetched; the rest are read 16 at a time, with the 7 days before the window (`BASELINE_DAYS`: never listed, only rss_growth's look-back, so a flag does not depend on the window). A day rollup whose id is not `YYYYMMDD` is skipped. `control/hw_trends.py` answers: `days` and `missions` (a mission's `.pN` parts combined as one), `weeks` (ISO, UTC, built from the days), each with per metric `lo`/`lo_at`/`hi`/`hi_at`, a `mean` weighted by count, `n`, `rise` (a counter's growth, `hi - lo` summed over the parts whose low came no later than their high) and `resets` (parts whose counter went back, a robot server restart: left out of `rise`); a week cut by the window's start has `partial: true`; a day's parts (the logger's part 1 and a rebuilt stretch's `--day-part`, 900; the logger never reopens a day) are combined as one day, and a week or the window takes each day's `rise` and `resets` as combined, never `hi - lo` across parts, as a mission's are (3.367.F); an open copy is dropped where the closed copy of the same kind, id and part was read, and one not refreshed for 30 min (`OPEN_STALE_S`: a logger that stopped) keeps its data but is no longer open (`unfinished: true`); every period carries `open` (any part still being written, 3.367.G), `source` (`logger`, `reconstructed` or `mixed`, a rollup without the field being the logger's) and `outcome` (the last part's); `kpis` for the window (`KPIS`); `flags` (`FLAGS`: memory available under 500 MB, late wheel ticks rising, a throttle state above 0, tj at or above 80 C; and a service's RSS high more than 20% over its highest in the 7 calendar days before; each with its threshold's source). Combining never blends a percentile | `{days_asked, first_day, days, missions, weeks, kpis, flags, checks}` (`checks`, 3.367.H: every rule over the window's days and missions, its threshold and source, `worst` (lowest for a `<` rule, else highest) with its period, `checked` (for `rss_growth`, days with an RSS high and one in the 7 before: a first day is `no_data`, not `pass`), `failed` (`{mission, day}`: distinct periods) and `status` `pass`, `fail` or `no_data`; each label is built from its rule's threshold); 401 without the secret; 503 for a store that cannot be listed or read (any store error) |
| `POST /metrics/hw-now`, `GET /metrics/hw-now?rover=` | 3.387.A: the board's live snapshot. POST, behind the rover token (the walks secret is 401): `HwNow` -- `schema` 1, `wall` (finite), optional `uptime_s`, `boot_id` (64), `mission_id` (160), and `metrics` (name -> `[value, unit]`, at most 120, the names `tools/jetson/hw_rollup.py` `metrics_of` gives). Unlisted top-level keys are dropped, not refused, so a board's logger may grow a field before the walks Lambda is deployed; a metric outside the families `temp.`, `power.`, `cpu.`, `gpu.`, `mem.`, `fan.`, `throttle.`, `load.` and `proc.` (`NOW_FAMILIES`), or with an odd name, is dropped. At most 4 KB (413); not JSON or not an object 400; a wrong type, a non-finite value or another schema 422. The row adds `stored_at` and `rover` and is written over `metrics-hw-now.<rover>/latest.json`; the container comes from the token, so a rover writes only its own. GET, behind the walks secret (a rover token is 401): `rover` (else `jetson`, `LEGACY_ROVER`) picks the object; `age_s` is the server's clock minus `stored_at`, to 0.1 s, never minus the board's `wall`, which a skewed board clock could set ahead (review of 3.387.A). A metric name must match in full, so a trailing newline is dropped; a `Content-Length` over 4 KB is 413 before the body is read. Old versions expire after a day under the recordings bucket's `expire-hw-now-old-versions` rule (`Prefix: recordings/metrics-hw-now`), so overwriting every 30 s keeps about 2,880 per rover, not the bucket-wide 90 days' 259,000 | POST `{stored}`; GET the row with `age_s` and `checks` (3.387.C, `hw_trends.now_checks`: each `FLAGS` rule on a low or a high, tested on the value now, with `label`, `metric`, `test`, `threshold`, `source`, `value` and `status` `pass`, `fail` or `no_data`; the late-ticks rule needs a period and is left out), 404 with none stored; 503 for a store that fails |
| `POST /metrics/hw-summary`, `GET /metrics/hw-summary?scope=&id=` | 3.367.C: the written analysis of one `mission`, `day` or `week`, on demand only (the user, 2026-12-10), behind the walks secret. POST `{scope, id, again}` (extra keys 422): the last 90 days (plus the baseline) are read as `hw-trends` reads them, the period, the one before it of its kind and its flags are put as compact JSON (`control/hw_summary.py` `build_input`: lows, highs, means, units and UTC times; no frames, walks or map; over 24 KB 413), and a saved summary of the same input (`input_sha`, sha256 of it) is returned with no call (`saved: true`); a saved one of other input is returned with `stale: true` and no call unless `again`. Otherwise a `pending` marker is written first (a second POST or a GET within 180 s, `PENDING_S`, gets 202 and no call), then one Bedrock Converse call is made on `BOARD_SUMMARY_MODEL_ID` (`config/models.json` `bedrock.routes.board_summary`, Claude Opus 5.5 since 3.367.I, the user's pick 2026-12-10: current, and the room route's id, confirmed on this account by real calls; `BEDROCK_BOARD_SUMMARY_MODEL_ID` overrides; it was the walks judge, Opus 4.5, before), `maxTokens` 700, one attempt (a client of its own with no retry, read timeout 60 s). The answer is saved to `metrics-hw-summary/<scope>-<safe id, 80>-<sha256 of the id, 12>.json` (the hash keeps "a b" and "a_b" apart; a file whose `id` differs is not read as this one's) before it is returned: `text`, `model_id`, `tokens`, `cost_usd` (`admin_prices`), `written_at`, `previous_id`, `flags`, `input_bytes` (UTF-8 bytes), `input_sha`. A failed call or save puts back what was there before the marker; a failed save after a paid call returns the text with `save_error`. Not gated on `WALK_JUDGE_ENABLED`: that switch turns on Evaluate's automatic judge scoring, and each summary is already a person's click through a confirm that names the cost (review of 3.367). A gateway timeout (30 s) loses nothing: the Lambda still saves it and GET reads it. GET never calls the model: 200 the saved one with `stale` (the period's input now hashed again; `null` if it cannot be read), 202 one being written, 404 none | POST: the summary and `saved`; 404 a period not in the last 90 days; 502 a failed call (nothing saved); 503 an unreadable store or no model configured |
| `GET /metrics/summary?days=14` | `days` clamped to 1..90 | `{days, runs, count}`, newest first, rows whole, never aggregated. A store that cannot be listed is a 503 naming the error, never "no runs" (3.76 F12) |

**Health routes** (unauthenticated on both servers):

| Server | Verdict inputs | Description fields |
|---|---|---|
| Robot `GET /health` | `seconds_since_watchdog_poll` against `watchdog_poll_interval_s` x 10; and `drive.ros_up` false when `drive.mode` is `ros`, named by half (`drive.bridge_up` false: the bridge; else the plugin's posts, with `drive.ros_post_age_s`) | `mode`, `seconds_since_last_command`, `watchdog_timeout_s`, `watchdog_poll_age_s`, `driver`, `authority_holder`, `autonomy_latch`, `stop_owed` and `stop_file` (3.448.B), `last_refusal`, `last_stop_reason`, `watchdog` (3.164), `env_label`, `nogo`, `stairs` (3.243), `tilt` (3.247), `depth_drop` (3.222), `motor_board`, `camera`, `lidar_self_box_cm` (3.218), `scan_expected` (3.274), `battery`, `drive`, `goal_lease`; also on the route: `wheel_loop`, `lidar`, `depth`, `min_distance_cm`, `sim_map`, `refusal_counts`, `identity` |
| Brain `GET /health` (under `/brain` behind the tunnel) | `mission_running` and `seconds_since_last_tick` against `tick_timeout_s` plus `TICK_SLACK_S` (1 s, the loop's own sleep between ticks; 3.76 N1) | `robot_url`, `mission_running`, `seconds_since_last_tick`, `tick_rate_hz`, `navigate_model_id`, `navigate_prompt_variant`, `room_label_source`; also on the route, among others: `drills_allowed`, `identity`, `perception_available`, the `perception_*` settings, the `tier_*` settings (`tier_consecutive_frames` and others), `recording_allowed`, `faults` (`control/brain_server.py`'s `health()` is the full list) |

`control.health` output: `{status: ok|unhealthy, failed: [names],
parts: [{name, url, status: ok|unhealthy|unreachable, problems, identity,
description}]}`.

**Authentication.** `require_secret()` on the robot server, the brain, the
walks service and the vision service compares the `x-app-secret` header
with that process's `APP_SHARED_SECRET` (the robot's, the brain's, the local VLM's and the two sim servers' with
`hmac.compare_digest`, Y19 S1 and 3.285; the walks service's since 3.267 item 2). Every gate admits a non-ASCII secret in either form a client sends it, a browser's latin-1 bytes or curl's UTF-8 (`_secret_matches()`, 3.267 open work 6; the local VLM's, the sim servers' and the vision service's since open work 7, the ROS bridge's too, in constant time). One rule for an odd secret (3.267 open work 7): **blank (whitespace only) admits no one** at the robot server (since open work 8), walks, brain, local VLM, sim, vision and bridge gates; **a secret with no UTF-8 bytes** (a stray byte in the secrets file, which POSIX decodes as a lone surrogate) **refuses the robot server (open work 8), the brain, the local VLM, the sim servers, the vision service and the bridge at start**, and is a 401, never a 500, at their gates (`robot/secret_gate.py`, the vision service's and the bridge's own copies). Every runtime client in `robot/`, `world/`, `brain/`, `control/` and `sim/` sends the secret's UTF-8 bytes (httpx refuses a non-ASCII str header), as does the bridge's robot client, and the tunnel proxy forwards a request's header bytes untouched; the exception, the walks service's clients, is listed in 3.267's open work 7 (the brain's recording proxy sends bytes since open work 8). It is
inert when the variable is unset, which a robot server in `mode: hardware`
refuses unless `PICAR_INSECURE=1` (Y19 S2), and so does the brain on a
bind that is not loopback (`refuse_open_lan()` reads uvicorn's `--host` or
`UVICORN_HOST`; a bind set any other way, `uvicorn.run(host=)`, `--uds`
or gunicorn, is not seen; 3.285). The walks service refuses the same bind by the same rule, and always in Lambda,
where `PICAR_INSECURE` is no escape (`control/admin_server.refuse_open_service()`, 3.417). The Jetson scripts that source
`~/.vision-picar-local-secrets` refuse it unless it is mode 600
(`tools/jetson/secrets_mode.sh`). `/health` stays open on both servers, and so does `/` (the twin
page) on the robot server.

## Parameters and configuration

Every variable the five Python packages read is listed, generated, in
`docs/guides/ENV.md` (`tools/env_registry.py`, 3.273); this table keeps the
deployment's. Set but empty is unset, except the variables `ENV.md` lists as
exceptions (among them the two outbound secrets below).

| Variable or constant | Default | Unit | Read in | Why |
|---|---|---|---|---|
| `APP_SHARED_SECRET` | unset (gate inert) | secret | every server's `require_secret()`; `robot/factory.py` and `world/factory.py` for the ROS bridge | Gates inbound calls. `run.sh` sets it to `LOCAL_SECRET` |
| `ROBOT_SHARED_SECRET` | `APP_SHARED_SECRET` | secret | `control/brain_server.py` | The brain calling the robot. Same value locally. Set but empty sends no secret (an exception to the empty-value rule, 3.273) |
| `VISION_SHARED_SECRET` | `APP_SHARED_SECRET` | secret | `control/brain_server.py`, `control/admin_server.py` | The deployed vision service has its own secret; sending the local one would 401. `run.sh` sets it from `VISION_SECRET`, empty when there is none: the brain then sends no secret, never the local one (an exception to the empty-value rule, 3.273); the walks service's read treats empty as unset |
| `WALKS_SHARED_SECRET` | empty | secret | `build.sh`'s printed deploy command (the brain's metrics fallback to it ended at 3.380.E) | The walks and metrics secret. Reviewing walks is a separate privilege |
| `METRICS_URL` / `METRICS_SECRET` | empty / empty | URL / secret | `control/brain_config.py` (overrides `brain.metrics_url` / `brain.metrics_secret`) | Empty disables shipping, so tests and laptops post nothing. `run.sh` points it at the vision URL with the board's `ROVER_TOKEN` (3.380.G, read from `~/.vision-picar-rover-token`, mode 600, never exported itself; a file there whose last `ROVER_TOKEN=` line is not `rvr_` and 43 URL-safe characters stops `run.sh`), else, with no file (3.380.E), it clears `METRICS_URL` and says so on stderr, since the walks secret no longer posts; `control/metrics_client.py` sends a value starting `rvr_` as `x-rover-token`, anything else as `x-app-secret` |
| `VISION_URL` | config `brain.vision_url` (empty) | URL | `control/brain_config.py`, `control/admin_server.py` | `run.sh` defaults it to a hard-coded literal: the distribution's address as it was when written, not read from the `SiteUrl` output (see Known gaps) |
| `ROUTE_PREFIX` | empty | path | `robot/server.py`, `control/brain_server.py` | Lets two servers share one front door. The brain runs with `/brain` |
| `PROXY_ROBOT_URL` / `PROXY_BRAIN_URL` / `PROXY_VISION_URL` | `http://127.0.0.1:8000` / `:8001` / a hard-coded literal, as `VISION_URL` | URL | `service/tunnel/proxy.py` | Upstreams of the fan-out |
| `ENV_LABEL` | unset | text | robot server; the walks function (`control/admin_server.py`). Both Lambdas receive it from the `EnvLabel` stack parameter; the vision function reads it only to answer `GET /health` | Shows a non-production banner on the twin |
| `GIT_REVISION` | unset | text | `robot/identity.py` | Set at image build time; no `.git` in a container |
| `PICAR_LOG_LEVEL` | INFO | level | `robot/identity.py` `configure_logging()` | The servers' stderr handler's level (always installed since Y18); not a level: INFO and a warning |
| `LOG_FORMAT` | text | `json` | `robot/identity.py` `configure_logging()` | Y18: `json` gives one JSON object a line with `mission_id`; anything else the text line |
| `TUNNEL_LOG` | `~/.vision-picar-tunnel.log` | path | `service/tunnel/restart.sh` | Where `restart.sh` sends the detached `run.sh`'s output and says to look (`OK: ... (log: <path>)`). Only `restart.sh` reads it: a `run.sh` started by hand logs to the terminal. Not a spec of the log's content |
| `PICAR_MEMLOCK`, `PICAR_MEMLOCK_WAIT_S` | unset; `0` | `0` / seconds | `robot/locked_serve.py` | 3.155: `PICAR_MEMLOCK=0` (exactly `0`) skips the robot server's `mlockall`, for a harness's planted check; anything else locks. `PICAR_MEMLOCK_WAIT_S` is how long the lock waits for an unlimited memlock limit to appear (a harness's `prlimit` after the spawn) before serving unlocked; a value that is not a number is ignored (waits 0) and the line says `wait_s_ignored`. `picar-stack.service` sets neither. One stderr line, `robot server memory lock: {json}`, says what happened. `tests/test_locked_serve_3155.py` |
| `~/.vision-picar-local-secrets` | must exist (mode 600) | file | `run.sh`, `restart.sh` | `run.sh` refuses it, naming `chmod 600`, when group or others have any permission (Y19 S5; 400 passes; a symlink is judged by its target), and `restart.sh` says so before it stops the running stack. Holds `LOCAL_SECRET` (16 characters at least: `run.sh` refuses less) and `VISION_SECRET` (optional). Never in the repo |
| `~/.vision-picar-serverless-secrets` | optional | file | `run.sh` | Holds `WALKS_SECRET` for metrics. When present, the same mode check as the local file (Y19 S5). Since 3.380.G `install_services.sh` refuses a board whose copy holds `WALKS_SECRET` |
| `~/.vision-picar-rover-token` | optional (mode 600) | file | `tools/jetson/hw_metrics.py`, `tools/jetson/backup.py`, `install_services.sh`, `run.sh` | 3.380.G: `ROVER_TOKEN`, the board's one credential for the cloud, minted by `tools/fleet/fleet.py enrol`. Without it rollups wait in the outbox and backups stay `pending` |
| `FLEET_ADMIN_SECRET` | unset (admin routes 503; also under 16 characters) | secret | `control/fleet_routes.py` on the walks function | 3.380.G: the owner's enrol, revoke and (3.380.J) forget. Never on a board; must differ from the walks secret. Set from the template's `FleetAdminSecret` parameter (`NoEcho`, empty by default, which leaves the variable unset) since 3.380.J |
| Retention: `DAILY_DAYS`, `MONTHS`, `GRACE_DAYS` | 30, 12, 7 | days, months, days | `control/fleet_retention.py` | 3.380.J, decision 7: the snapshots of the last 30 service dates, the earliest of each of the 12 calendar months ending with today's, and the newest whatever its age; a blob no kept snapshot names is collected once 7 days old |
| `RetentionSchedule` | `rate(6 hours)`, no retry | | `serverless.yaml` | 3.380.J: an EventBridge Scheduler schedule invoking the walks function with `{"picar": "fleet-retention"}`; each rover is passed once a service date inside `RUN_BUDGET_S` (600 s) |
| `fleet-blobs-to-glacier-ir` | 90 | days | `recordings-s3.yaml` | 3.380.J, decision 8: objects under `fleet/` over 128 KB move to Glacier Instant Retrieval |
| `NavigateModelId` | `us.anthropic.claude-opus-5-5` (since 3.382) | model id | `serverless.yaml` -> `BEDROCK_NAVIGATE_MODEL_ID` | Chosen by measurement; owned by cloud-vision. Keep in step with the code default |
| `RoomModelId` | `us.anthropic.claude-opus-5-5` | model id | `serverless.yaml` -> `BEDROCK_ROOM_MODEL_ID` on the vision function | The model `/room` names a survey's rooms with (3.70 S2) and `/room-prior` asks a find's room prior with (3.190.C); owned by cloud-vision. Keep in step with `vision_core.py`'s `ROOM_MODEL_ID` default, for `NavigateModelId`'s reason: the variable wins over the code |
| `VisionSharedSecret` | `""` | secret | `serverless.yaml` | Empty means the function runs with NO auth. `build.sh` says so |
| `WalksSharedSecret` | none (required) | secret | `serverless.yaml` | Must hold a printable ASCII character (`AllowedPattern`, 3.417): the walks function refuses to start without its secret, so an empty or blank one fails the stack update instead |
| `VisionFunction` `Timeout` | 30 | s | `serverless.yaml` | A vision call is 1-3 s and Robot view allows two in flight |
| `WalksFunction` `Timeout` | 900 | s | `serverless.yaml` | Lambda's ceiling, sized for a replay, which re-asks every frame and outlived the old 60 s load-balancer limit. Deployed replay is off unless the stack is given `ReplayVisionUrl` (see Known gaps) |
| `ExpireAfterDays` (deploy bucket) | 365 | days | `deploy-bucket.yaml` | The zips are the only pre-built rollback path, at about 39 MB a build, and what a failed `serverless.yaml` update rolls back to: 30 days left a deploy a month after the last build unable to roll back (3.76 H2-7). Applies only once the deploy-bucket stack is updated with `ExpireAfterDays=365`. |
| `WATCHDOG_POLL_SLACK` | 10 | polls | `control/health.py` | The watchdog loop wakes every 0.1 s (`WATCHDOG_POLL_INTERVAL_S`); a stall is ten missed polls, 1 s |
| `TICK_SLACK_S` | 1.0 | s | `control/health.py` | Over B3.3's tick deadline before the loop reads as not turning: its own 0.25 s sleep between ticks (`tick_interval_s`) and a little more |
| `DEFAULT_TIMEOUT_S` | 5.0 | s | `control/health.py`, `control/metrics_client.py` | One health or metrics request |
| `MAX_DAYS` | 90 | days | `control/metrics_routes.py` | Bounds a summary to 90 LIST calls |

**Ports.** Default local stack: robot :8000, brain :8001, tunnel proxy
:8080, ROS bridge :8090, foxglove 127.0.0.1:8765 (only with `PICAR_FOXGLOVE=1`), and under the fake motor
board the sim body :8002 and sensors :8003/:8004 (3.36; a parallel stack
moves them with `SIM_BODY_URL` / `SIM_SENSORS_URL` and needs its own
`SIM_BODY_SHM`, or two body programs share one state block). When another session owns
those, take your own set with `eval "$(python tools/plan_section.py env)"`
(`PICAR_ROBOT_PORT`, `PICAR_BRAIN_PORT`, `PICAR_BRIDGE_PORT`,
`ROS_DOMAIN_ID` and the container and image names, from your section's
number; `docs/guides/PARALLEL-SESSIONS.md`), bind to 127.0.0.1, and point
the live tests at a dead port so they cannot drive someone else's robot:

```bash
PICAR_ROBOT_URL=http://127.0.0.1:9 PICAR_BRAIN_URL=http://127.0.0.1:9/brain \
PICAR_BRIDGE_URL=http://127.0.0.1:9 PICAR_ROS_CONTAINER=no-such-container \
  pytest tests/ -q
```

## Procedures

**Deploy the functions** (from the repo root, with AWS credentials):

```bash
set -a; source ~/.vision-picar-local-secrets
[ -f ~/.vision-picar-serverless-secrets ] && source ~/.vision-picar-serverless-secrets; set +a
export VISION_SHARED_SECRET="$VISION_SECRET" WALKS_SHARED_SECRET="$WALKS_SECRET"
bash service/lambda/build.sh <deploy-bucket> [region]   # exits 2 before building if either is empty   # bucket: deploy stack's DeployBucketName output; region defaults to us-east-2
# then run the "Deploy with:" command it prints, in THIS shell
```

**The export line is not optional, and `build.sh` enforces it** (handoff
4i): with either variable empty it prints `STOP: <name> is empty ...` on
stderr and exits 2 before building or uploading anything. The printed command expands
`$VISION_SHARED_SECRET` and `$WALKS_SHARED_SECRET`
(`service/lambda/build.sh`), but the secrets files define `VISION_SECRET`
and `WALKS_SECRET`. Pasted without the exports, `VisionSharedSecret` deploys
empty, and `cloudformation/serverless.yaml` then omits the vision function's
`APP_SHARED_SECRET`, which means **no authentication** on it.
Failure signature: an unauthenticated request to a gated route succeeds
instead of answering 401. `WalksSharedSecret` is required and never blank
since 3.417 (no default, `AllowedPattern`): an empty one fails the stack
update in CloudFormation's parameter check, before either function changes,
because the walks function refuses to start without its secret. Check the deployed functions' variable NAMES
(not values) with `aws lambda get-function-configuration --function-name
<name> --query 'keys(Environment.Variables)'`, taking each name from
`aws cloudformation describe-stack-resource --stack-name
vision-picar-serverless --logical-resource-id VisionFunction` (and
`WalksFunction`) `--query StackResourceDetail.PhysicalResourceId`; each
list must include `APP_SHARED_SECRET`.

Expected: `vision: <n>MB -> s3://...` and `walks: <n>MB -> s3://...`, then
the command. It deploys `cloudformation/serverless.yaml` to the stack
`vision-picar-serverless` with `--capabilities CAPABILITY_NAMED_IAM` and
`--region` set; run it as printed, because the zips were uploaded to that
region. This is the canonical deploy procedure; the cloud-vision and
recordings specs link here. A missing-`.so` import error at cold start means a wheel for
the wrong architecture got in. `build.sh` copies `config/robot.yaml` and
`control/brain_config.py` from one tree on purpose: `load_brain_config()`
rejects unknown keys, so a mismatched pair is a cold-start `ValueError`.

**Apply the deploy bucket's retention** (3.76 H2-7; once, then whenever
`ExpireAfterDays` changes). `aws cloudformation deploy` reuses a stack's
PREVIOUS parameter values, so a new template `Default` changes nothing on
a deployed stack -- pass the value explicitly:

```bash
aws cloudformation deploy --template-file cloudformation/deploy-bucket.yaml \
  --stack-name <deploy-bucket stack> --region us-east-2 \
  --parameter-overrides ExpireAfterDays=365
aws s3api get-bucket-lifecycle-configuration --bucket <DeployBucketName> \
  --query 'Rules[?ID==`expire-lambda-artifacts`].Expiration.Days'   # expect [365]
```

Verify against the bucket, not the stack status (the template's own note:
an imported bucket once reported `UPDATE_COMPLETE` with no lifecycle at
all). **Known limit:** the rule ages every zip alike, the live ones
included. Exempting the live keys would need the deploy to tag them (a
lifecycle rule can filter on a tag) and to untag the old ones -- new
steps in a manual deploy, so not done; a deploy more than `ExpireAfterDays`
after the previous build still cannot roll back.

**Publish the twin and consoles:**

```bash
aws cloudformation describe-stacks --stack-name vision-picar-serverless \
  --query 'Stacks[0].Outputs' --output table     # StaticBucketName, DistributionId
bash service/static/sync.sh <StaticBucketName> <DistributionId>
```

Expected: one line per asset, then the invalidation id, `waiting for
Completed`, and `Completed`: the script waits (`aws cloudfront wait
invalidation-completed`, about 10 min at most; 3.76 H2-12) and exits
non-zero if it never completes. `MISSING: <src>` means the manifest
names a file that does not exist; `release.py refused -- nothing uploaded`
means `VERSION` is malformed or a twin file is not committed (commit it:
the prefix names the commit). Since 3.310 the twin lives under
`v/<VERSION>-<sha12>/` and the root `index.html` points at it with a
`<base>`, uploaded last; earlier prefixes stay in the bucket, so a page
opened before a deploy keeps its own files. Check parity afterwards:
`curl -s <SiteUrl> | grep '<base href'` names this commit's prefix, and
`curl -s <SiteUrl><prefix>/app.js` (the prefix without its leading `/`)
diffs clean against `git show HEAD:web-twin/app.js`; the script prints
both commands. The root `app.js` and `js/*` are the last pre-3.310 deploy's
and no longer change. The `SiteUrl` output already carries the `https://`
scheme and the trailing slash, so do not add either.

**Run the local half for the deployed twin:**

```bash
bash service/tunnel/run.sh                      # or ROBOT_MODE=teleop bash service/tunnel/run.sh
ngrok start picar                               # in another terminal
```

In the twin's Settings: robot URL `https://<tunnel domain>`, brain URL
`https://<tunnel domain>/brain`, the local secret in both. Before a rig
walk, warm the perception models once, as the perception spec's
Procedures say (docs/engineering/perception/ENGINEERING.md), or the first
`POST /mission/start` leaves the Start button busy, labelled "Starting…"
(`web-twin/app.js`, `setButtonBusy`), while weights download. Failure signatures: `missing ~/.vision-picar-local-secrets` from
`run.sh`; `ERR_NGROK_334` from a second tunnel on the domain; a bare "Load
failed" on the phone when the servers were restarted under it.

**Restart after a code change** (never a plain `kill`):

```bash
bash service/tunnel/restart.sh
```

Expected: `OK: robot and brain both running <rev>`. `FAILED: expected every
server on <rev>; robot reports '...', brain '...', sim body '...'.` names
what each server reports (`service/tunnel/restart.sh`), then prints the
log's path and its errors.

**Check health:**

```bash
python -m control.health                                   # two bare uvicorns on :8000 / :8001
python -m control.health --robot-url http://127.0.0.1:8000 \
  --brain-url http://127.0.0.1:8001/brain --secret "$LOCAL_SECRET"   # under service/tunnel/run.sh
```

Under `service/tunnel/run.sh` the brain serves under `ROUTE_PREFIX=/brain`,
so the bare command's default brain URL gets a 404 and reports the brain
`unreachable`: pass `--brain-url .../brain` as above. Add `--json` for the
machine-readable form. Expected first line `OK`, then each part with `build version=<VERSION> git=<rev>
exe=<python>` (`version=(not reported)` from a server older than 3.310,
`unknown` from one whose `VERSION` file is missing or malformed). `UNHEALTHY  (brain)` with the robot ok when the brain is
down. A robot parked against a wall stays `OK`.

**B5 on the Jetson (first half built, 3.71).** Since 2026-10-11
systemd units from `tools/jetson/systemd/`, installed by
`tools/jetson/install_services.sh`, start at boot: `picar-stack` (`run.sh`:
robot server, brain and proxy, in simulator mode, `Restart=on-failure`) and
`picar-ngrok`, and since 3.366 `picar-metrics`. `picar-local-vlm`'s unit is
installed too, and left enabled or disabled as found: only
`PICAR_LOCAL_VLM=1` on the installer's command line enables and starts it
(3.385.F; from 3.108 until then its env file alone did). It is off on
JetPack 7.2.1 (`tools/jetson/README.md` section 5).
`picar-metrics` (`tools/jetson/hw_metrics.py`, the system `python3`, standard
library only) writes one JSON row a second to `~/hw-metrics/hw-<UTC
date>.jsonl`: every thermal zone (°C, `null` where the zone cannot be read),
the INA3221 rails (mV, mA, mW), CPU busy and MHz per core, GPU load,
`MemAvailable` and swap, the fan, the throttle-alert cooling devices, the
robot server's whole `/health`, the brain's `/health` status, and with the
board's `LOCAL_SECRET` the running mission's id from `/brain/mission/status`.
A source or server that fails is its error string and the row is still
written. A new file at UTC midnight and at each start; closed files are
gzipped and the directory held under 2,048 MB, oldest closed file first,
never the open one. It is its own unit, not part of `picar-stack`, so it
writes while the stack is down, and it only reads (`Restart=always`,
`Nice=10`, `OOMScoreAdjust=500`, `MemoryMax=200M`).
Since 3.366.B the sysfs files each source reads (zone types, rail labels, the fan's and cooling devices' names, the GPU load file) are found once and found again every 60 s (`LAYOUT_EVERY_S`), at once after a name or a rail or fan value could not be read; values are read every row, so a new zone or rail can take up to 60 s to appear. Since 3.366.C each row also carries `procs`: CPU % (of one core) and RSS
(MB) summed per service, matched by command line (`robot`, `brain`, `proxy`,
`local_vlm`, `ngrok`, the logger as `metrics`) or, for the ROS container, by
its `docker-<id>` cgroup; the classification is cached per pid for 60 s.
`tools/jetson/hw_rollup.py` names about 40 metrics in a row (`temp.*`,
`power.*`, `cpu.*`, `gpu.load`, `mem.*`, `fan.rpm`, `throttle.max`,
`proc.<service>.cpu|rss`, `robot.wheel.*`, `robot.board.*`, `robot.lidar.*`,
`robot.camera.age`, `robot.depth.*`, `robot.battery`, `brain.tick_age`,
`mission.*`; a metric the row lacks is left out, never 0) and keeps, for
each, the low and high water marks with their times, the mean and the count,
in two rollups: one per mission or survey (by `mission_id`, closed when the
brain answers with no mission, another id or `running: false`; a row where
the brain did not answer or its status could not be read stays in the open
mission, which closes only after 120 s of that, `UNKNOWN_CLOSE_S`) and one
per UTC day. Closed rollups are written to
`~/hw-metrics/rollups/<kind>-<id>[.pN].json` (the id made safe and at most
112 characters, the same rule as the route's; a mission id reopened after a
close is part 2, never a replacement) and copied
to `~/hw-metrics/outbox/`; the open ones are saved to `~/hw-metrics/rollups/open.json`
every 10 rows, so a restart carries on. Each row also replaces
`~/hw-metrics/latest.json` atomically: the metrics now, their units, and
both open rollups' marks. Since 3.367.G, every `OPEN_EVERY_S` (600 s of row time, the first a full period after start) the open day and mission are also written to the outbox as `open-<name>` with `open: true`, a name the closed copy never uses (so the outbox thread cannot send, set aside or delete a closed copy in a snapshot's place); closing removes the waiting snapshot, and no snapshot is written of a rollup after it closed; `rollups/` still holds closed copies only, which keeps part numbering. A counter's rise in a rollup is `hi - lo` while
the robot server did not restart.
`tools/jetson/hw_backfill.py` (3.367.E) writes rollups of the same format
for runs from before the logger, off copies of what they left: a
mission's `report.json` (start from its id, end and outcome from the
report), the robot server's frame logs (`robot.link.wheel_queued`,
`.wheel_delivered` (answered wheel commands, not repeats), `.stale_stops`,
`.send_errors` (failed attempts, retries included) as one count each,
n = 1, so `rise` is 0; `robot.link.cmd_rtt` (answered wheel commands) and
`.rx_gap` as marks, a gap never spanning two files; `frame_coverage`
counts only time within 2 s of a row), a `tegrastats` log as a day part (900 by default, local time
`--tz`; RAM used is `mem.ram_used`, never `mem.available`) and readings by
hand (`--spot`). Each carries `source: "reconstructed"` and a
`provenance` of its inputs' sha256; each is checked against `HwRollup`
before it is written. The first use: `docs/evaluations/board-bench/2026-12-09-backfill/`. Since 3.366.E the unit passes
`--rollup-url` (the walks API's `POST /metrics/hw-rollups` through CloudFront).
Since 3.380.G the logger sends with the rover's token, `ROVER_TOKEN` from
`--rover-token` (`~/.vision-picar-rover-token` by default, mode 600). The
unit no longer passes `--rollup-secrets` (3.380.H); `hw_metrics.py` still
accepts it and never reads it.
A thread sends the outbox every 5 s, deletes a file only
once it was stored (and only the copy it sent), sets a 400/409/413/422 aside as `.rejected`, and backs off
from 30 s to 30 min on any other failure. No AWS key is on the board.
`tests/test_hw_metrics_3366.py`, `tests/test_hw_rollup_3366.py`.
3.387.B: with a rollup URL and a token, the logger also posts a live
snapshot (`snapshot(row)`: `schema` 1, `wall`, `uptime_s`, `boot_id`, the
running mission's `mission_id`, and `metrics_of`'s metrics in `NOW_FAMILIES`
as `[value, unit]`) to `POST /metrics/hw-now`, the URL beside
`--rollup-url` (`now_url_for`), every `--now-every` seconds (30, `NOW_EVERY_S`;
0 turns it off). `NowPoster.offer` is the row loop's only call: it keeps a
reference to the newest row and never blocks. Its own thread
(`hw-metrics-now`, apart from the outbox's) calls `tick` every 0.1-1 s: the
first post goes a full period after the first row, then a period after each
attempt, sent or not. One try, a 10 s timeout, no outbox: a failed snapshot
is dropped and logged at the first failure of an outage and every 120th in a row. A real row with
the full stack added makes 998 bytes (2026-12-20, the fixture; bar 2 KB).
`tests/test_hw_now_board_3387.py`.

`picar-backup` (3.380, `tools/jetson/backup.py`, the system `python3`,
standard library only) is the board's store-and-forward backup. Files stay
where their writers put them; `~/board-backup/ledger.sqlite3` (WAL) holds a
row a file: remote path, local path, size, `mtime_ns`, mode, SHA-256, state
(`pending`, `sent`, `rejected`, `gone`, and since 3.380.F `archived`), the
reason, tries and `sent_at`, and a `meta` table (the last snapshot). A
ledger from before 3.380.H gains the `mode` column on open, and one from
before 3.380.F `named_sha`, `named_first` and `archived_at`. A scan every 60 s walks the
roots (`--root LABEL=PATH[:dotfiles,only=GLOB,skip=GLOB,nosecrets,free,free=GLOB]`,
more from `BACKUP_ROOTS`; an unknown option is refused): `recordings` (the repo's `recordings/`),
`hw-metrics` (3.380.E: `skip=*.jsonl,skip=latest.json`, top-level names
only, so hw_metrics' open day file and its every-second snapshot stay out and
the gzipped closed days go; appended all day, the open file was sent whole
again after every 30 s pause, 9,186,611,847 bytes on 12-15 for a 724 MB
snapshot), `logs` (`~/log-archive/`, the rotated service logs, dot-files
sent as `_<name>`), `maps` (the `picar-maps` volume, bound read-only at
`/srv/picar-maps` by the unit, since `/var/lib/docker` is root's), `config`
(3.380.H: `/etc/systemd/system`, top-level names matching `picar-*` only, so
the picar units and their drop-ins) and, when `picar-stack` sets
`ROBOT_FRAME_LOG`, `frame-log` (a drop-in `install_services.sh` writes). A
new or changed file is `pending`; one written in the last 30 s (`--settle`)
waits for the next scan (a future mtime, after the clock was set back,
counts as settled). A file the ledger knows that a scan no longer finds is
`gone`, so it drops out of later manifests (an `archived` file is never
called gone); a root that is not a directory
at that scan (an unmounted volume), a directory that could not be read and
an entry that could not be statted are skipped, never read as every file under them deleted. A file back with
the same size and mtime keeps its hash. The ledger keeps each file's last
stored version (`sent_sha`, `sent_size`, `sent_mtime_ns`, `sent_mode`) apart
from the version waiting (a ledger from before H gains these columns in one
transaction, reading them under the write lock, and an open fills any a
cut-short migration left empty; an open with nothing to migrate takes no
write lock), so a file changed since stays in the manifest as it was
stored until the change is. Never
sent: symlinks, FIFOs, sockets, dot-directories, dot-files outside a
`dotfiles` root, names matching `secret`, `.env`, `.pem`, `.key`, `id_rsa`
or `id_ed25519`, names the route's segment rule refuses, a file over 5 GB
(`rejected`, one PUT's limit), and in a `nosecrets` root a file with a line
that assigns a variable named like `*SECRET*`, `*TOKEN*`, `*PASSWORD*`,
`*PASSWD*`, `*PASSPHRASE*`, `*API_KEY*`, `*PRIVATE_KEY*`, `*ACCESS_KEY*` or
`*CREDENTIAL*` anywhere on it, or passes a flag named like one a value that
is not a path (`--authtoken abc`; `--rover-token /home/...` passes)
(`SECRET_TEXT_RE`; a name with any suffix counts, `TOKEN2=` and
`SECRETKEY=` included; a flag value starting `/`, `~` or a systemd specifier
and `/` (`%h/`) is a path;
a line whose first character is `#` or `;` is a comment and skipped; the
rule is searched a line at a time, a flag's name is bounded at 64
characters, and a line over 4,096 bytes is refused, so a crafted line
cannot make the search slow; `rejected` with that reason, decision 5). A directory whose
name the route's segment rule refuses (`..` in it, a leading dot, a secret
name) is never entered, and a root label must pass the same rule, so no
manifest line can make the route refuse the day's snapshot. Files are opened with `O_NOFOLLOW |
O_NONBLOCK` and checked regular by `fstat`, so a swap after the scan neither
follows a link nor blocks on a pipe.

Forwarding is by content (3.380.H). The uploader takes up to 100 pending
files oldest first, hashes each (a hash taken before an outage is kept
while the file's size and mtime hold), and asks `POST
/metrics/board-backup/presign` once for their distinct hashes with the
rover token (`--rover-token`, `ROVER_TOKEN` in
`~/.vision-picar-rover-token`, mode 600; a value that is not `rvr_` and 43
URL-safe characters is not sent). A `have` marks every file of that hash
`sent` with no bytes moved; otherwise it PUTs one file of the hash at
`--rate-mbps` (4 by default) and marks them all `sent` on S3's 200; a 4xx
from S3 counts against the copy it sent only. No PUT
starts after its URL has lived `expires_in` less 300 s, nor after the
pass's budget once one PUT went: the rest stay `pending` and are asked
again. A 422 from the route marks the batch `rejected` with the reason, as
does a file the uploader cannot read; a 4xx from S3 counts a try and is
`rejected` after 5 (`MAX_TRIES`). Every `rejected` file goes back to
`pending` at each start and every 6 h (`REQUEUE_S`). Anything else (no
network, a 400, 401 or 413 from the gateway, a 5xx, a truncated reply, an
answer that leaves a hash unanswered, a timeout, no `ROVER_TOKEN`) backs the
whole loop off, 5 s doubling to 10 min. A file deleted before it was sent
is `gone`. The uploader never changes a local file and deletes one only
when freeing it (below); a file the board deletes stays in S3.

Snapshots (3.380.H). After every pass, backlog or not, the uploader checks
whether a snapshot is due: none yet, 24 h by the board's clock since the
last, or the clock set back before the last. It writes the manifest of
every `sent` file (gzip with no timestamp, so an unchanged tree makes the
same bytes and so the same blob; the header carries `git rev-parse HEAD` of
`--worktree` and the count and bytes of files `pending` or `rejected`),
stores it as a blob through the same presign route, then posts `POST
/metrics/board-backup/snapshot`. A 409 puts every `sent` file of a missing hash
back to `pending`, takes every file whose last stored version it names out
of the manifest (a changed file waiting behind its next version included), and the snapshot waits until
nothing is `pending` (or `REQUEUE_S`), so the day's snapshot never leaves
those files out (a 409 that leaves nothing to wait for, a rejected or gone file's blob or
only the manifest itself, waits 15 min); a 422 waits `REQUEUE_S`; an outage waits 15 min
(`SNAPSHOT_RETRY_S`), so a check that outruns the gateway is not started
every pass; a local failure (a full disk) waits 15 min too. None of
them stops the uploader. A unit installed before 3.380.H still passes
`--presign-url` and `--secrets`: both are accepted (the API is derived from
the first, the second never read), with a warning to re-run the installer. `~/board-backup/status.json`
(atomic) holds the counts and bytes per state, `last_ok`, `last_error` and
`snapshot` (`at` by the board's clock, the service's `date`, the last
`error`), and `post` (when the last status post landed and why the last
one failed). Status (3.380.K): after every pass the uploader posts the same
status (without `post` and `roots`, the local paths) to `POST /metrics/board-backup/status`, which keeps
it as `fleet/<rover>/status.json` for the owner's fleet list
(`GET /metrics/fleet/rovers`). An unchanged status (all but `at`) goes again
only after 10 min (`STATUS_EVERY_S`); a changed one at once, except in an
outage (below). A failed post
(an outage, a 401, a 422) is kept in `post.error`, never stops a pass or
changes a ledger row, and is tried on the next pass; when the pass failed
too (an outage), only after 10 min, so a dead link does not add a timeout
to every pass. A `--board` label over 64 characters is cut to 64 in the
status, since the route would refuse every post. With no token nothing
is posted. `/etc/logrotate.d/picar` (`tools/jetson/logrotate/picar`) rotates
every unit's `append:` log daily (and past 50 MB at that run) into
`~/log-archive/`, gzipped, `copytruncate`, nothing deleted.
Freeing (3.380.F, decision 3). A root frees nothing unless it is marked
`free` (the whole root) or `free=GLOB` (top-level names matching GLOB,
repeatable); `picar-backup.service` marks none yet, so nothing frees on the
board until 3.380.E names its roots with the user. The `maps` and `config`
roots, and any `nosecrets` root, refuse `free` when the arguments are
parsed. `NEVER_FREE` names the state the robot and the brain read back,
which no `free` reaches: under `recordings`, `stairs/`, `nogo/`,
`inventory/`, `room-names/`, `room-prior.json` and `schedules/`; a pass
that skips any of them says so in the log. When a snapshot is recorded, the ledger notes the version
each named row was named at (`named_sha`) and the service date it was first
named at that version (`named_first`), and clears both on a row the
manifest left out. A free pass follows, within 6 h of that snapshot by the
board's clock (`FREE_WINDOW_S`) and at most 60 s of work a pass
(`FREE_BUDGET_S`; the rest at the next pass, the same window). It frees a
file only when its root frees it and its local path is under the root's
current path; it is `sent` and unchanged since (`sha256`, size and mtime
equal the stored version's); the latest snapshot named that version; 30
days have passed since `sent_at` by the board's clock (`FREE_AFTER_S`) and
since `named_first` by the service's dates up to the latest snapshot
(`FREE_AFTER_DAYS`), so a board clock that jumps ahead frees nothing early;
its directory lets the uploader unlink (`os.access`, so a read-only or
root-owned directory is never hashed for nothing); its bytes hash to the
stored blob once more; and the presign route answers `have` for that blob
now (one call a batch of 100, before any hashing: the route HEADs each blob
with its length and checksum, where the snapshot route trusts the last
snapshot's names for up to a week). A blob not held keeps its file, which
is set `pending` and sent again at once; no answer waits 15 min
(`free_retry_at`) and a refusal ends the pass until the next snapshot. A 409 or
422 on the snapshot ends any free pass still due. Other bytes behind the stored size and mtime are
kept and set `pending`, so they go up as a new version. Rows are marked
`archived` and committed a batch of up to 100 at a time before any unlink,
so a crash between leaves files on the board that the ledger calls
archived; the next scan calls each `sent` again. Each file's size and
mtime are checked once more just before its unlink, and an unlink that
fails, or a file written since it was hashed, puts the row back to `sent`
with the reason. Every later manifest names an
archived file with a sixth element, `"archived"`, at the SHA-256, size,
mtime and mode it was stored with: `[path, sha256, size, mtime_ns, mode,
"archived"]`, the sixth element exactly that string (a row without it is a
file on the board). A restore (3.380.I) fetches an archived row only with
`--archived`. The flag comes from `archived_at`, not the state, so a freed
version stays marked while a newer file at its path waits to be stored. A freed file back on the board with that
size and mtime (a restore with `--archived`) is `sent` again with `sent_at`,
`named_sha` and `named_first` reset, so both clocks start again and it is
kept another 30 days; one with other bytes is `pending`, and the manifest
names the stored version until the new one is stored. If that newer file
goes before it is sent, the row is `archived` again at the stored version
(`archived_at` marks a row whose stored version was freed; a newer version
stored clears it). A 409 naming an archived file's blob makes the row
`gone`, since no copy is left to send (its owner forgot it, 3.380.J),
unless a copy of the same bytes on the board is pending and sends the blob
again: then the row stays `archived` and the snapshot's hold waits for that
copy. Gone this way is for good: no later identical file brings the path back.
Every file a 409 or the free pass sets `pending` for a lost blob keeps its
hash, so a later 409 still counts it as a copy, but is marked `RESENT` so
that it is hashed again before it goes up (a fresh hash ends the mark); a
freed file whose blob was lost and that comes back to the board drops its
old hash and `archived_at`, so it too is hashed first. While a copy sends
the blob again, every freed version of that hash is kept and the snapshot
holds for it, whatever its row's state. A ledger with `archived` rows from before
`archived_at` existed gains it on open. With no root marked `free` the pass reads no rows. `status.json` counts `archived`
files and bytes, counted by state (a freed version waiting behind a newer
file counts under `pending`).
`tests/test_board_backup_3380.py` (against the real walks app over HTTP on
a fake S3), `tests/test_board_free_3380.py` (3.380.F, with a fake board
clock and a fake service clock), `tests/test_backup_routes_3380.py`.

Fleet identity (3.380.G). A board's one credential for the cloud is its
rover token, in `~/.vision-picar-rover-token` (`ROVER_TOKEN=`, mode 600).
The owner mints it on their own machine with `python3 -m tools.fleet.fleet
--url <walks API> --secrets ~/.vision-picar-fleet-admin enrol <rover> --out
FILE` (`tools/fleet/fleet.py`, standard library only): HTTPS only (plain
HTTP only to this machine) and no redirect followed, so the admin secret
goes only to `--url`; the secret read from a mode-600 file; the token
written mode 600 beside the target and renamed into place; an existing
`--out`, or a directory it cannot write in, refused before anything is
minted; a write that fails after the mint prints the token rather than
losing it. `revoke <rover>` ends a
token at once. `install_services.sh` refuses a board that holds
`WALKS_SECRET`, `WALKS_SHARED_SECRET` or `FLEET_ADMIN_SECRET` in any
`~/.vision-picar-*` file, `picar-*` unit or unit drop-in (`PICAR_UNIT_DIR` points
the suite at a stand-in), checks the token file is owner-only, and warns
when there is none. `tests/test_fleet_identity_3380.py`.

Retention and forget (3.380.J, `control/fleet_retention.py`). A pass over
one rover lists its snapshot pointers and keeps the last 30 service dates,
the earliest of each of the 12 calendar months ending with today's, the
newest whatever its age (the snapshot route trusts the newest one's names,
and a rover that stopped backing up keeps its last restore point), and any
dated ahead of today. In order: (1) it deletes every other pointer, before
any blob, so no pointer names a freed blob; (2) it reads every forget the
owner stored for the rover and rewrites each kept manifest that names a
forgotten pair without it (stored as a new blob with its checksum, the
pointer moved to it and given `forgotten` and `forgot_at`); (3) it lists
every version under `fleet/<rover>/blobs/` and, for each blob no kept
pointer names (their manifests included), erases every version when it is
a replaced manifest, or marked under `erase/`, or forgotten and stored
before the newest snapshot (which does not name it), or forgotten, stored
no later than the forget, and the forget 7 days old (a rover silent since,
revoked or offline); otherwise, once 7 days old and stored before the newest
snapshot, it deletes it with a delete marker, so the bucket's 90-day
noncurrent rule keeps a mistaken collection recoverable. A blob stored
after the newest snapshot waits however old it is (it may be in the next
one), so a rover with no snapshot loses nothing. Before any delete the pass
reads the pointers and the forgets again; if a snapshot was recorded, a
pointer moved or a forget added since it began, it collects nothing and is
not counted, and the next run passes the rover again. A forget list or a
kept manifest that cannot be read stops (2) and (3) for that rover that
day: nothing is freed while what it named is unknown. A key under
`snapshots/` whose name is not a date stops (3) only (the snapshot route
sorts the keys and may trust it); it is never deleted. A pointer is
rewritten only after a fresh read shows it whole and unchanged, and the
rewrite is a conditional put naming that read's ETag (`IfMatch`, 3.380.M):
S3 refuses it (412 PreconditionFailed, 409 ConditionalRequestConflict, or
404 NoSuchKey for a deleted key) when a snapshot or a delete landed since, the newer write stands, and the pass stops uncounted
with "the snapshots or the forgets changed during the pass". A refusal is
read back first: a retry refused because its first try S3 stored, its
answer lost, finds its own pointer and carries on. A put whose every try
timed out or failed otherwise is an error; the next pass finds the pointer
rewritten (a try S3 stored) or still due (none stored), and either way the
old manifest's erase mark is already written. Every other refusal (a 404
for a bucket or an access point or with no code, a 409 for the bucket's
state) is an error, not a race, and the read-back counts only NoSuchKey as
a deleted pointer. The path makes no HEAD call, whose bare 404 carries no
code. A read with no ETag rewrites nothing. So a snapshot that replaced a pointer is never
written over; the old manifest is marked under `erase/` before the
rewrite, so a pass that stops after it still has the next one erase it. A
mark goes once a fresh read finds no version of its manifest. The check
before the deletes compares each pointer whole, so the day's snapshot
recorded again with the same manifest also stops the collection. Deletes go 1,000 a
`DeleteObjects` call. The pass records itself in `fleet/<rover>/retention.json`.
Since 3.386 the run also writes `fleet/<rover>/usage.json` from the same
blob listing (`_blob_versions` keeps each version's size, storage class and
`LastModified`): bytes and blobs stored each UTC day (a stored version is
one upload: blobs are immutable and named by their hash), merged with the
stored days by the larger of the two so a day outlives the freeing, a
forget's erasure and the bucket's 90-day noncurrent expiry, 60 days kept
(`USAGE_DAYS`); storage now (`current` and `noncurrent` bytes and blobs,
bytes by storage class), with the pass's deletes applied; and the split of
the current blobs into those a kept snapshot names and those none names
(`unnamed_new`: stored after the newest snapshot), which only a finished
pass knows, with its own time. A rover the run does not pass (already
passed that date, or its pass stopped before the listing) gets a listing of
its own once the passes are done, the longest unrefreshed first, inside the
same 600 s; its split stays the last pass's. A stored usage whose read
fails (a timeout, a refusal) is never written over: Unreadable, named in
`usage_errors`. One that was read and is damaged (not JSON, not an object,
over 1 MiB, or bad `days`) is first stored byte for byte as
`fleet/<rover>/usage.unreadable-<sha256 prefix>.json` (3.394; retention never
reads, counts or deletes it, and no rule expires it), then rebuilt from the
run's listing with the good stored days kept, `rebuilt: {at, kept, reason}`
carried in later writes for 60 days, one WARNING and `usage_rebuilt` in the run's
report. A usage that fails is named in the run's `usage_errors` and changes
nothing else.
The scheduled run's client is `control/walk_store.py`'s bounded one (3 s to
connect, 10 s a read, 3 tries in all), so a hung read ends inside the run.
`run()` passes every enrolled rover (revoked ones too, whose backups are
kept) not yet passed that service date, the longest unpassed first, until
600 s; a pass cut short is not counted, so the next run takes it again.
`service/lambda/walks_handler.py` sends the schedule's event to
`run_scheduled()` with the walks bucket (`RECORDING_BUCKET`, which the handler already reads) and every other
event to the app. Forget stores its pairs as `fleet/<rover>/forget/<id>-<part>.json`,
`[SHA-256 of the path, SHA-256 of the bytes]` (the path itself is not
kept), 4,000 a part (about 560 KB; a part is read whole up to 4 MB), with
the forget's time; a part that fails deletes the parts already written,
so a forget is stored whole or not at all (a snapshot recorded while the
parts go up may already have applied the first ones). Its marks go up
before its parts, and a failure in either deletes the marks and parts this
call wrote, so a 503 leaves nothing behind. Once
stored, an error in its pass answers 202 `pending` with the error, never
a failure, since snapshots and the next pass apply it. Its scan of the pointer versions stops at 12 s
(`FORGET_SCAN_S`) with a 503 before anything is stored. The marks are
every manifest that named a pair, current or collected; then it runs the
pass. The snapshot route reads the forgets on every snapshot and drops
those pairs from the board's manifest, stores the rest as a new blob, names
it in the pointer and marks the board's own for erasure; so a board whose
ledger still holds a forgotten file, as an archived row or as a live file,
never brings the pair back, and the board never gets a 409 for it. A new
file at a forgotten path with other bytes is a new pair, backed up as
usual. The walks role gains `s3:ListBucketVersions`, `s3:GetObjectVersion`
and `s3:DeleteObjectVersion`, under `fleet/` only. `tests/test_fleet_retention_3380.py`.

Restore (3.380.I, `tools/jetson/restore.py`, the system `python3`, standard
library only). Run on the board as root; in place it refuses to start while
`systemctl is-active` says `picar-stack` or `picar-backup` runs, while
`docker ps` lists `picar-ros` or `picar-ros-<n>`, or when either command
cannot answer (no `docker` at all counts as no container). It reads its
roots, state directory, API and token file from the installed
`picar-backup` unit and its drop-ins (`--unit`), translating a
`BindReadOnlyPaths` destination back to its source, so `maps` restores into
`/var/lib/docker/volumes/picar-maps/_data`; `--root`, `--state`, `--api`
and `--rover-token` override. With the rover token it reads its own rover's
snapshots; with `--admin --rover ID` any rover's, the admin secret from
`FLEET_ADMIN_SECRET` or a prompt, never a file. In order: the snapshot list
and the chosen pointer (`latest`, or `--snapshot YYYY-MM-DD`); the manifest
blob, checked against the pointer's SHA-256 and size and then line by line
by the snapshot route's rules (a pointer whose manifest is gone, which a
forget's rewrite can leave for a moment, stops it before anything is
written); then the plan: each entry maps to `<root path>/<rest>` (or
`DIR/<label>/<rest>` with `--to`), and in a `dotfiles` root a last segment
`_rest` maps back to `.rest`, since the uploader sent `.rest` that way; a
name it could not have sent from that root (`_.`, `_`), or a top-level
name outside the root's `only=` glob or matching a `skip=` glob, is skipped
and reported, so a manifest can never put a non-picar unit under
`/etc/systemd/system`, and a snapshot from before 3.380.E never writes over
hw_metrics' live day file; so is a file a
`nosecrets` root refuses (below). These rule skips stay `archived` in the
rebuilt ledger with an empty local path, as entries with no root do, so
later snapshots still name them and a restore never loses a cloud copy (the
owner's forget removes one); they end the run with exit 2, never as a
failure a rerun repeats. An entry under
a label with no root on this board is not written. Every directory on
a target's path is made real: a file or a symlink in the way is moved
aside first, so no write follows a link inside a root (the root itself may
be a link). Fetch: a target that is a regular file of the entry's size
whose bytes hash to it is kept (its mode and mtime set); every other is
fetched 100 hashes a call (`POST .../fetch`) and 4 at a time into
`<root>/.restore-parts/` (a dot-directory, which the uploader never
enters; a link or a file planted there is moved aside first, and a link
there is never followed), with the batch's URLs asked for again, once for all threads, when they
are past 600 s of their 900 (a refetch that fails falls back to the old
URLs while they have 120 s left, asking again at most every 30 s, then
fails the rest of that batch at once) (`URL_FRESH_S`: a batch can wait behind large
files),
checked against its size and SHA-256 as it streams, in a `nosecrets` root
also skipped when a line assigns a secret (the uploader's own rule; a kept
local copy is judged the same way and left in place), given
its mode (never setuid or setgid: those bits are dropped), mtime and owner (as root: the owner of its nearest existing
directory, so files under `/home/picar` stay the picar user's), flushed,
and renamed into place; a target already there is moved aside just before
the rename. A blob whose bytes miss (more or fewer bytes, another hash, a
cut connection) is refused, its part deleted and its target left as it
was; the run ends nonzero naming each path, before the aside and ledger
phases, and a rerun finishes it. Aside (in place only): every file
`backup.walk()` yields under each root that the snapshot does not name and
could have named goes to `<state>/restore-aside-<UTC date>/<label>/<path>`
(a name already there gains `.1`, `.2`); across file systems a copy, then
each copied file and its directory flushed, then the original removed. A
file the uploader refuses (over 5 GB, unreadable by the uploader's user,
the unit's `User=` (an empty one is root, a number a uid even with no
passwd entry) or else the
state directory's owner, judged by the mode
bits of the file and of every directory down to it from the root, since the
restore itself runs as root and ACLs are not read, or a `nosecrets` file holding a secret, such
as a unit with its token) is never in a manifest, so it is no extra and
stays; only a `nosecrets` root's extras are read to decide it; nor is a
local file at an `archived` entry's path. Nothing a restore finds is deleted;
only its own parts are. Ledger: written to `ledger.sqlite3.restore`, in
`DELETE` journal mode, chowned to the state directory's owner, then the
old ledger and its WAL files are moved aside and the new one renamed into
place, each row's local path as the uploader's scan names it (the unit's
own root path, `/srv/picar-maps/...` for the map volume, not the host path
the restore wrote to; a `--root` whose path is the unit's translated one
keeps that mapping). Each written or kept file is `sent` with `sent_at` the restore's
time and no `named_*`, so freeing waits 30 days by both clocks; an
`archived` entry not fetched stays `archived`; an entry with no root here
is `archived` with an empty local path, so the next manifest still names
it. The uploader's first pass after a restore finds every file unchanged,
presigns nothing for them, and records a snapshot at once (no
`snapshot_at`). `latest` refuses, asking for `--snapshot`, when a newer
dated pointer could not be read (a stray key whose name is no date never counts) (a throttled read must never mean an older day)
or when it names no files while an earlier one names some (a board that
backed up empty). `--to DIR`: DIR must be empty, or hold the marker
`.restore-snapshot.json` of a cut-short run of the same snapshot; no root,
aside directory or ledger is touched, and the marker goes at the end. The
state directory and `--to` may not be under a root. The report names the
manifest's git revision and whether the worktree's matches; it checks out
nothing. Exit 0 done, 1 stopped or not finished, 2 done with entries that
have no root here.

The Backups tab (3.380.L, `control/backups_lab.js`, a tab of
`control/lab.html`) is the owner's view of all this, read through the fleet
routes with the admin secret: the fleet list (`GET /metrics/fleet/rovers`),
a rover's days (`GET /metrics/fleet/snapshots`), a day's files
(`GET /metrics/fleet/snapshot-files`, 200 a page, by prefix and by
`archived`), enrol, revoke and forget; since 3.386 a rover's uploads and
storage (`GET /metrics/fleet/usage`: the last 30 days newest first, one bar
a day scaled to the largest, and the storage split) and a day's totals by
root with the change from the kept day before
(`GET /metrics/fleet/snapshot-summary`). The admin secret is typed into the
tab and held in one script variable: never in storage, a cookie or a URL,
sent only as `x-fleet-admin-secret`, and a reload forgets it. The walks
secret typed there is refused before anything is sent, and the tab never
sends `x-app-secret`. Every string from a row or a manifest (a board label,
a last error, a path) goes in by `textContent`. Enrol shows the token once
in a dialog that Done or Escape empties; re-enrolling an active rover and
revoking each need the rover id typed exactly; so does enrolling a rover
whose record the list could not read, or one missing from a cut list, and
such a row reads "not read", never revoked. Forget asks a dry run first,
then needs `<rover> <path>` typed exactly, then reloads the day. A restore
never runs from the tab, and it calls no fetch route: it writes out the
command for the picked day, `sudo python3 -m tools.jetson.restore
--snapshot <date>`, with `--archived` when ticked, `--admin --rover
<rover>` for another rover's board, and with a check directory `python3 -m
tools.jetson.restore --snapshot <date> --to <dir>` (no sudo, as the
runbook's check; every argument shell-quoted, and a directory starting
with `-` given as `./-...` so argparse never reads it as an option; a rover
id and a date cannot start with `-`). More sends the
filter that made the list; a new filter hides it and drops a page still
out, until the fresh read. Use tries a secret on its own fleet list and
keeps it only when the service accepts it. Fleet reads run one at a time
(Use, Refresh, and the reads after an enrol, a revoke or a forget), so no
answer is overtaken and a Refresh pressed during a Use goes out with the
secret that Use settled; every call ends after 35 s (`BACKUPS_API_TIMEOUT_MS`
for a test), body included, so a stalled read frees the queue. A write
whose outcome is unknown (no answer in time, a failed or cut connection, an
answer it cannot read, an enrol answer with no token, or any 5xx, the
service's own included: enrol and revoke delete the old token before the
write that can fail) puts a warning under Rovers, outside the rover and day
panels, one per write, each with its own Dismiss; only that write
succeeding (an enrol or a revoke that worked settles both of that rover's
token warnings), or its Dismiss, takes it away, never a read or another
write. Only a 4xx is a write that did not run, and the forget route's own
503s that come before anything is stored (no S3 store; the scan ran out,
"nothing was stored"). A 200 whose answer cannot be read, or is not an
object, is a failure for a read and an unknown outcome for a write. An enrol warning says to
enrol the rover again to get a token, since one that ran revoked the old
token behind a new one nobody saw; a revoke says to refresh; a forget says
to pick the day again in a minute. Nothing is read again by itself. One
Refresh waits at most, and a failed read keeps the secret in use and the
list drawn and says so, never "Not connected". A row whose status read failed or was cut reads "status not read",
never "never posted". A manifest's `archived` mark
does not say why: a file the board freed and an entry a restore's root rules
skipped (`only=`, `nosecrets`) look the same, so the tab lists every archived
entry beside forget under that one name.

The rest is not built. `PLAN-brain-relocation.md` B5 lists what the units
must cover: the robot server first, and the ROS
container started only after `GET /wheels` reports `usable: true` (the
order docs/engineering/ros/ENGINEERING.md's Procedures and
`service/slam/README.md` section 3 require until
`HANDOFF-2026-10-02-spec-review.md` item 2a is fixed; a plain `After=` on
the robot server's unit is not enough, the unit must wait on `/wheels`), an
`EnvironmentFile` for `APP_SHARED_SECRET`, `ROBOT_MODE`,
`ROBOT_DRIVE`, `WORLD_MODE` and `ROBOT_SERIAL`, `dialout` group and a udev
rule for the motor board, and `Restart=on-failure` that never brings back
anything that moves on its own. No unit starts the ROS container, and
`picar-stack` takes its modes and secrets from `run.sh`'s files and the
shell, not an `EnvironmentFile`. The bring-up that precedes it is the
platform domain's procedure (`tools/jetson/README.md`).

**One session on the board at a time (3.93).**
* **The lock.** `tools/jetson/board_lock.py` holds `flock(2)` on the
  board's `~/.picar-board.lock` through a small Python holder kept on
  the far side of `ssh picar-jetson`. It writes the owner's line,
  `"<who> (<host>): <why>, since <iso>, until <iso>, token <hex>"`, to
  `~/.picar-board.owner`, the same format as a hold taken by hand.
* **The queue (3.403).** A waiter keeps a ticket in
  `~/.picar-board.queue` (`tools/lock_queue.py`, sent with the holder),
  flocked while it waits, so a dead waiter's ticket is pruned by the next
  reader. Only the head tries the lock. Rank: the virtual arrival,
  arrival plus one minute per level below high, on CLOCK_BOOTTIME, so the
  order never flips as tickets age and the board's NTP jump cannot reorder
  it. A `run` under a desktop hold waits at that hold's level. There is
  no default level: `run` and `hold` without `--priority` or
  `PICAR_LOCK_PRIORITY` exit 2 with a guide to the three levels. A `run` without
  `--wait` never queues and is busy while anyone ranked ahead waits. A
  hold by hand ignores the queue.
* **A hold ends by itself.** The holder lets go when:
  * its stdin closes;
  * no heartbeat byte arrives for `PICAR_BOARD_SILENCE_S` (90 s; the
    local side writes one every 20 s);
  * its `--max` passes (4 h).
* **Commands.**
  * `run` holds the lock for one command and gives it
    `PICAR_BOARD_TOKEN`.
  * `hold` / `release` keep a detached holder whose state lives in the
    worktree's git dir (`picar-board-hold.json`).
  * Busy is exit 75.
* **Exit codes.** 75 means another session holds the board; 1 means the
  board could not be reached (ssh, a missing `python3`).
* **`run`.** It forwards SIGTERM to its command before letting
  go (a SIGHUP, like a Ctrl-C, only keeps it waiting: see Signals). If the
  hold ends under a running command (`--max`, silence), it warns.
* **`hold`.** Interrupted or timed out, it stops its waiting keeper, so the
  keeper never takes the board later. A `_keep` pid is trusted only if its
  command line says so, so a reused pid is never taken for a hold.
* **The board-side check.** `board_lock_check.sh` is sourced by
  `headroom_identity.sh`, `headroom_mission.sh`, `bench_local_vlm.sh` and
  `install_services.sh`.
  It exits 75 under another session's hold, or under a token whose
  `until` has passed. The holder writes `until` on the board's clock, so
  the two clocks never meet. If the check itself fails, it exits 1.
  Otherwise it forks a detached keeper that holds the lock while the
  bench's pid lives, and neither a zombie nor an orphaned child counts as
  the bench:
  * **On a free board,** the keeper takes the lock at once.
  * **Under the caller's own token,** the keeper blocks on the lock, so the
    kernel hands it over the moment that hold ends, ahead of another
    session's polling acquirer.

  So a bench that outlives its session (Ctrl-C on the laptop leaves a
  remote `bash` running, since there is no tty and so no SIGHUP) still
  keeps the board.
* **Signals.** `run` never ends while its command runs, and never moves
  process groups: the command sits where any child would.
  * A Ctrl-C or a closed terminal reaches the command from the tty, and
    `run` keeps waiting.
  * A SIGTERM to `run` goes on to the command, every time. One that
    arrives before the command has started is delivered once it starts.
  * The holder's ssh runs in a session of its own, so the hold outlasts
    the command's teardown.

  Known limits:
  * A SIGINT sent to `run` alone is not forwarded (from a tty it would
    arrive twice). `Ctrl-\` is treated as Ctrl-C, and an inherited
    SIG_IGN (`nohup`) stays ignored.
  * SIGKILL of `run` alone (a `kill -9`, the OOM killer) frees the board
    while the command runs on unprotected.
  * Grandchildren are reached only through the command.
  * Ctrl-Z stops the heartbeat. Past 90 s the hold ends, and `run` warns.
  * Under the caller's own token, a bench keeper's blocking takeover beats
    polling acquirers, but not another blocking `flock(1)` waiter.

  A board-side bench keeps the board itself in each of these cases.

**The headroom mission's perception load (3.373.K).** `headroom_mission.sh`
runs a stand-in perception loop (`perception_loop.py`, 4 Hz) beside the
mission, except under `POLICY=tiered` without `PERCEPTION_LOOP=1`. The loop
reads the frames `bench_frames.json` names from `recordings/` in its own
checkout, so a bench checkout needs those walks there (`tools/jetson/README.md`
section 4). Where the loop is meant to run:
* No processed frame within 60 s of its models loading stops the run before
  the mission, with exit 3, through the usual teardown.
* Under 3.5 processed frames a second over the mission's window makes
  `valid` false in `summary.json`, which reports `perception_fps`.
* A frame the pipeline answers `unavailable` counts as none.
* The loop's traceback stays in `perception.err`, and its last lines go to
  `run.log`.

`MISSION_LIMIT_S` gives the run's mission its own time limit (3.373.M). Unset
or empty leaves `mission_time_limit_s` from the config, 1,200 s.

## Verification

| Test | What it proves |
|---|---|
| `tests/test_serverless_routes.py` | Every public route crosses both the CloudFront behaviour and the API Gateway route to the right function; the vision zip's flat layout imports (7 tests) |
| `tests/test_static_assets.py` | Every file `web-twin/index.html` and `control/lab.html` reference is in `service/static/assets.json` (the Lab page is both consoles since 3.132 Stage 4), plus the PWA manifest's icons, the manifest's keys and cache policies, and that `sync.sh` reads the same manifest; since 3.310 the twin's references are versioned, the Lab's stay at the root, and the PWA manifest names its start and icons by absolute path |
| `tests/test_plan_section.py` | the parallel-sessions tooling. 3.319: in temp git repos with dev's `.gitattributes` (`merge=union` on the section index), a stacked rebase leaves duplicate rows; `plan_section.refresh_index()` (run by `ready`) regenerates and commits just the index, so it equals a fresh `index`; the push gate's `refuse_stale_index()` refuses a committed index that `index` would change |
| `tests/test_plan_categories_3362.py` | 3.362: every section file names one of the 13 categories (`plan_section.CATEGORIES`) in a `*Category: <name>.*` line, so a section without one fails the docs-only gate too; the index's grouped table lists every section once under its category, with no count in any heading so two sections landing at once still rebase to a fresh index under `merge=union`; `board --category` lists exactly one category's steps, claimed ones included, and says how many rows with no category it hid (`--category uncategorised` lists them); the tree and a commit parse a category line alike, whatever its line endings; `new` refuses an unknown category before reserving a number |
| `tests/test_plan_owners_3372.py` | 3.372: every section with an open Steps row names an owner scope for each such row (`*Owner: <scope>.*`, or `*Owner: <scope>; 3.N.X <scope>.*` for a few steps), and every owner has a scope file in `docs/handoffs/orchestrators/`; each scope file's header (`scope`, `kind`, `session`, `handoff`, `slots`, `running`, `paused`, `updated`) parses and names its own file; the table in `docs/handoffs/ORCHESTRATORS.md` equals what `plan_section.py scopes` generates; `board --owner` lists exactly one scope's rows, claimed ones included, says how many rows had no owner, and refuses an unknown scope; owner lines carry over the 2026-12-10 per-owner lists |
| `tests/test_plan_answers_3457.py` | 3.457: `plan_section.py ready --help` prints the usage and exits 0, and `ready` with an argument it does not know exits other than 0, neither calling `cmd_ready`; `release <step>` that freed nothing names the step and exits other than 0, also with `--force` or `--unpushed` and where origin refuses deletes; bare `release` with nothing held and a `release --child` retry on a released record exit 0 |
| `tests/test_release_version.py` | 3.310: `VERSION` is one CalVer line; both servers' `/health` report it as `identity.version`, `unknown` without a file (the server still starts); `control.health` prints it and never fails on it; `sync.sh`, run in a throwaway git repo against a fake `aws`, puts the whole prefix (immutable) before any root key and the `<base>`d root `index.html` last, writes disjoint prefixes for two commits, and puts nothing on a modified or untracked twin file or a bad `VERSION` |
| `tests/test_ui_versioned_prefix.py` | 3.310: the staged bucket layout, behind a static server, loads the twin at 390 px against a real robot server: every asset 200 from the prefix, none from the root or an older (poisoned) prefix, no page error |
| `tests/test_headroom_load_3373.py` | 3.373.K: the headroom mission's own blocks, run with stub commands and a fake clock: a loop that loads and gives no processed frame stops the run before the mission and reaches the teardown, its error kept; under 3.5 frames a second over the window is not valid; a mission over midnight keeps its frames; `tiered` with no loop is not held to one |
| `tests/test_board_lock.py` | 3.93: a second hold is refused with the owner's line, by hand or by the tool; the lock frees on SIGKILL, on a silent heartbeat and at `--max`; the board-side check refuses a missing, wrong or expired token; review fixes: unreachable is not busy, SIGTERM ends the command first, a waiting or abandoned `hold` never takes the board later, a reused pid is not a hold, a bench keeps the board on its own, after its session's hold ends and against a waiting session, an orphan of the bench holds nothing, a Ctrl-C or SIGTERM reaches the command once and the hold outlasts its teardown, `run` never leaves its group, `release` reports a keeper that did not stop; 3.403: waiters served high, normal, low, a low waiter aging past a later normal one, a killed waiter leaving the queue, `status` listing the queue (34 tests, ~76 s, a local shell for ssh; on `SLOW_FILES`) |
| `tests/test_fleet_retention_3380.py` | 3.380.J, criteria 12 and 15 on a fake bucket with versions and ages and the real walks app: 400 daily snapshots keep exactly the reference set each day and never free a named blob; an unnamed blob waits 7 days; a rover silent from day 100 keeps its newest to day 500; an unreadable kept manifest frees nothing; 100 rovers, each pass writing under its own prefix only, a cut run resuming; the schedule's event reaches retention and both templates carry J's changes; forget, with the board's uploader over HTTP, erases a mission from every snapshot and every version, keeps a shared blob and a live copy, and stays forgotten through 10 more snapshots; a forget cut short is finished by the next pass |
| `tests/test_pre_e_fixes_3380.py` | 3.380.M, on J's versioned fake S3 (an ETag on every read, `IfMatch` refused as S3 refuses it) and the real walks app: every pointer rewrite is a put conditional on the ETag of the read it compared; a snapshot recorded, or the pointer deleted, at the rewrite stands and the pass frees nothing, and the next pass finishes the forget; a read with no ETag rewrites nothing. walk_store's client, the signing client and the scheduled retention client carry 3 s, 10 s and 3 tries; a silent endpoint ends a read after 3 connections (`timing`). Seven snapshots list whole on a 2-key page through both list routes, and retention keeps the same set there; both fetch routes only sign |
| `tests/test_board_restore_3380.py` | 3.380.I, criteria 8, 9, 10's restore and 13: `restore.py` against the real walks app on H's fake S3 serving presigned GETs, with the uploader making the snapshots. A 2,000-file board over seven roots wiped and restored identical (bytes, mtimes, modes), extras moved aside, dot-files back as dot-files, and the next pass sending nothing; `--to`; three days restored in any order; a freed file back only with `--archived` and kept 30 more days; 100 rovers' isolation and rover 17 restored onto a new board by the admin secret, then backing up on a fresh token; 20 SIGKILLs at random times plus 10 aimed at the aside and ledger phases, never a partial target or a lost file; refused blobs; forgotten files; the service guard and the unit's roots |
| `tests/test_admin_console_3380.py` | 3.380.L, on the real walks app over a live uvicorn with J's versioned fake S3 and snapshots from the real uploader, in Chromium at 390 px with no route stubbed: the fleet list with markup in a status post's free text shown as text; days oldest first with an unreadable one never offered; a day's files paged through `More`; the restore command for each option; enrol's token shown once and gone after Done; revoke and forget only after the exact words, forget after a dry run, and the forgotten paths gone from every day; the admin secret in no storage, URL or other header; no fetch route and no unconfirmed write; no sideways scroll. The route: every page of a 10,000-entry manifest gives each entry once in order, a 500-entry page of 500-byte paths under 1 MB, its refusals |
| `tests/test_fleet_status_3380.py` | 3.380.K, on a fake S3 and the real walks app: the board's uploader over HTTP posts its status after a pass, again only on a change or after 10 min, and a failed post (an outage, a 422, a revoked token) never stops a pass; the fleet list over 100 rovers matches what each posted and recorded, with J's retention state where it exists, in at most 5 store calls a rover plus one listing; a rover that never posted, damaged objects and a spent budget list without a 500; criterion 10's status half (100 hostile posts 422, 300 fleet-list calls with rover tokens 401, revoked and re-enrolled rovers, the rover-token-free GET route set pinned); 100 rovers each keep their own day and mission rollups, and the pre-fleet rollups read as before and merge for their rover |
| `tests/test_alb_routes.py` | The same check against the deleted ECS templates. History, still green |
| `tests/test_tunnel_proxy.py` | The proxy's prefix routing and header handling, no network (8 tests) |
| `tests/test_health.py` | Non-zero exit when either half is unreachable or broken, and the verdict's silence for a parked robot, an idle robot and a recorded veto (19 tests) |
| `tests/test_metrics.py` | Store and read a run, refuse unknown fields, the client never raises, and percentiles are never blended (21 tests) |
| `tests/test_brain_server.py` | The brain imports no backend or simulator (checked in a subprocess) |
| `tests/test_trace_header.py` | Y18: one frontier mission, an in-process brain over HTTP to a `uvicorn robot.server:app` subprocess at its default logging: every robot line from the mission's open to its close and every brain line from its start carry the brain's ID; each kind of brain client sends `x-mission-id` (and a source check names the exceptions); the join and a late close; the handler always on, its text and JSON lines, uvicorn's routing; no `print(` in server modules (15 tests) |
| `tests/test_watchdog_integration.py` | The watchdog loop runs against a real uvicorn subprocess |

Checklist for an operations change:

1. A new public route: add the CloudFront behaviour and the API Gateway
   route, then run `pytest tests/test_serverless_routes.py`.
2. A new page asset: add it to `service/static/assets.json`, then run
   `pytest tests/test_static_assets.py`.
3. A new `/health` field: put it in the verdict list or the description
   list in `control/health.py` deliberately, and pin it in
   `tests/test_health.py`.
4. After any deploy, verify against the deployed thing (bucket, function,
   distribution), not the template.

## Known gaps

- **hw_metrics' open day is in no backup until it closes (3.380.E).** The
  `hw-metrics` root skips `*.jsonl`, so today's rows reach S3 only once
  `hw_metrics.py` gzips the day at UTC midnight or at its next start; a board
  whose disk dies mid-day loses up to a day of rows. A day file whose gzip
  keeps failing (a full disk) stays `.jsonl` and is never sent; the only
  sign is `hw_metrics`' own stderr line. The trade: without the skip, every
  30 s pause sent the whole open file again (9.2 GB on 12-15).

The open design questions (B5, CORS on the serverless stack, replay as a
job, map backup, M11 rollback) are in the
[architecture spec's open questions](../../operations/ARCHITECTURE.md#open-questions)
and are not repeated here. These are the implementation gaps:

- **Fleet identity is half built (3.380.G).** The uploader and both units
  are on the rover token since 3.380.H, and each rover's rollups are in its
  own containers since 3.380.K. A read naming no rover (the Board health
  tab, the written summaries) is `jetson`'s with the pre-fleet rows
  (`LEGACY_ROVER`), so the one board shows across its enrol; another rover's
  rollups show only with `rover`, and a summary's saved name carries no
  rover, so summaries of a second rover wait for 3.380.L. The default rover is
  hard-coded (`LEGACY_ROVER = "jetson"`): 3.380.L passes `rover`
  explicitly, and 3.380.E confirms the board is enrolled as exactly
  `jetson`. Until it posts with its token, a no-rover read is byte-identical
  to the read before K (pinned); a pre-fleet row a rover other than
  `jetson` stored (3.380.G, never deployed) shows only under its `rover`. A mission metrics row (`POST /metrics/runs`) still
  shares one container a day across rovers, with G's 409 on a shared id;
  its ids carry the mission's start to the microsecond. The pre-fleet 409
  check reads, then writes. The rollup and mission metrics posts took the walks secret as well
  until 3.380.E dropped it, after the walks deploy and the board's enrol
  (2026-12-14).
  A mission row has no outbox: one refused (a revoked token, or a token
  file copied before the walks deploy) is lost, with a warning in the
  brain's log, as any row the service refuses has always been. 3.380.E deployed
  `FleetAdminSecret` with J's template (2026-12-14); a stack without it
  answers 503 on the admin routes. `service/lambda/build.sh`'s printed
  deploy command does not name the parameter yet. The admin routes have
  no lockout; the secret's length and API Gateway's throttle are the guard.
  The fleet list's `status` is the board's own word, posted with its token;
  `last_backup.snapshot_date` and `snapshot_at` are the service's. A board
  whose token was revoked cannot post why it stopped: the list shows the
  record's `revoked_at` and the last status it posted. Its free text
  (`last_error`, `board`, the snapshot error) reaches the list as the rover
  wrote it, capped; 3.380.L's console must escape it. A rover read with
  `legacy` fetches every pre-fleet object in the window to sort them by
  `rover`. A status post every
  pass during a backlog is one walks invocation a minute a rover.
- **The board backup keeps everything on the board too (3.380).** Freeing
  is built (3.380.F) but no root of `picar-backup.service` is marked `free`,
  so nothing frees on the board until a unit change names the roots.
  S3 collection runs since 3.380.E deployed J's templates and code (2026-12-14). An archived file
  lives in S3 only while some manifest names it: a ledger lost and rebuilt
  by a scan alone forgets its archived rows; `restore.py` (3.380.I)
  rebuilds them from the manifest, and writes each file it fetches at the
  mtime it was stored with. A writer that changes a file between the free
  pass's last `lstat` and its unlink, or keeps the size and mtime, loses
  that change; a file 30 days unchanged makes that unlikely, not
  impossible. Freeing leaves empty
  directories in place. A writer holding a file open for 30 days that
  writes after the unlink writes to a deleted inode, and that data is lost;
  so is a file renamed over the path between the last `lstat` and the
  unlink. 3.380.E checks that no service keeps such a handle in a root it
  marks `free`. `NEVER_FREE` and the refusal of `free` go by root label
  and top-level name: a root labelled otherwise, or a store moved by its
  environment variable (`INVENTORY_DIR`, `SCHEDULE_DIR` and the like), is
  not protected, so 3.380.E names the roots with that in mind. A lost blob
  found by the free pass while a copy is pending can make the next
  snapshot a 409 until the copy is stored (a stall, never a loss). A
  forgotten file's ledger rows stay on the board (3.380.J reaches the
  ledger only through the snapshot route's filter): every manifest still
  names them and the route drops them each day. A forgotten file still on
  the board goes up again when the free pass finds its blob gone, at most
  once each 30 days, named by no snapshot and erased by the next pass; it
  is never freed on the board.
  A freed file whose blob is lost while the only copy of its bytes on the
  board is `rejected`, or a copy whose bytes changed under the same size
  and mtime, leaves the manifest for good although the copy may store the
  blob later; that takes a lost blob and a refused copy together. An
  archived row kept for a pending copy holds each snapshot (up to 6 h at a
  time) until the copy is stored or rejected, so a large copy on a slow
  link delays the day's snapshot and freeing by its upload time. The 60 s budget is checked before each file is
  hashed, so one large recording can hold the uploader's loop past it
  (a 5 GB file at 50 MB/s, about 100 s, once a day at most). The snapshot route
  lists all of a rover's blobs, one S3 call a 1,000, inside API Gateway's
  30 s, on a rover's first snapshot and whenever more than 2,000 blobs are
  new since its last; how many fit is not measured, and past that the
  check wants a job. A blob deleted from S3 by anything but retention is not
  noticed while a kept snapshot names it until the weekly full check, up to
  7 days; on a rover whose listing takes over 8 s the full check never
  completes and such a blob is not noticed until a restore reads it
  (3.380.I).
  Retention and forget (3.380.J) take no lock against a snapshot. A
  snapshot recorded in the seconds between a pass's reading of the pointers
  and its deletes can name a blob the pass collects; the board's free pass
  asks for `have` before any unlink, and the weekly full check finds it, so
  it is sent again. A snapshot recorded between a pass's fresh read of a
  pointer and its rewrite is no longer written over: the rewrite is a
  conditional put on that read's ETag (3.380.M). It needs a botocore that
  knows `IfMatch` on `PutObject` (1.44.23 here); the walks Lambda takes
  botocore from the python3.12 runtime, whose version is not read here: an
  older one fails the rewrite as a parameter error, so the pass stops
  uncounted and frees nothing, and E reads the first `fleet_retention` log
  line. The pass's own pointer reads before the rewrite still take any 404,
  NoSuchBucket included, as a pointer deleted (J's code, kept): a pointer
  so read is skipped, its names not counted as referenced, and the
  pre-delete check finds the listing changed, so nothing is freed; the
  error then reads as a race, not the bucket. A 409 read back while our own first try is still being committed
  reads the old pointer: the pass stops as a lost race and the rewrite
  lands uncounted; the next pass finds it done. The old manifest's erase mark is written before the conditional
  put, so a lost race leaves it; it erases nothing while a pointer names
  that manifest. The evaluation shelf's and the inventory store's
  clients are bounded the same way (3.389): both build through `make_s3_client()`,
  so these two no longer keep botocore's defaults (60 s, 60 s, legacy retries).
  The 10 s read timeout is also a send timeout on a put: from the walks
  Lambda that never stalls; a walk store used over a slow uplink would see
  a stalled put fail and retry. The pass reads the pointers and forgets again before
  its deletes, which narrows that to the moment between that check and the
  deletes. Two passes at once on one rover (a forget beside the schedule)
  can each write a pointer the other moved; the check stops the one that
  sees the other's change, and a pass that finishes with an old forget list
  leaves a forgotten row named until the next pass, at most a day. A
  forgotten blob that no snapshot names any longer is erased with every
  version, without the 7 days or the 90-day noncurrent keep, even when it
  last backed a file nobody forgot: the owner forgot those bytes. The
  snapshot route marks the board's manifest for erasure before it knows the
  snapshot will be recorded; after a 409 the board stores its manifest
  again on the retry. The rules compare S3's `LastModified` (whole
  seconds) with the service clock's `received_at`; a blob stored in the
  same second as the newest snapshot, even just after it, counts as stored
  before it (a forgotten copy under another path is then erased early, and
  the board sends it again after a 409). A forget's pass that raises part
  way reports zero counts for work it may have done. A pass checks its deadline before the version
  listing, the second read and the deletes, but not inside them, so a
  forget's pass on a large rover can outlast the gateway's 30 s; its pairs
  and marks are stored by then and the schedule finishes it. A kept
  pointer with a damaged manifest hash stops that rover's collection until
  it leaves the kept set, which for the newest is never; the error is in
  `retention.json`. A forget whose scan passes 12 s (a long history of
  large manifests) cannot run through the route; it wants a job. A forgotten
  path's name and blob hash, never its bytes, stay in a manifest a board
  stored but whose snapshot was refused (named by no pointer) until
  retention collects it at 7 days, then for the noncurrent rule's 90; and
  the forget objects keep each path as an unkeyed SHA-256, which a guess
  of the path confirms. Forgets are never pruned. A rover whose pass alone
  takes over 600 s never completes one (not measured on Lambda; one rover
  today). Glacier Instant Retrieval bills a minimum storage duration, so a
  blob collected soon after its move to that class at 90 days is charged
  for the rest of it. The lifecycle rule takes every object over 128 KB
  under `fleet/`; only blobs and manifests reach that today. A manifest over 1,000,000 files or 64 MB of gzip is refused and
  retried every 6 h; a synthetic 100,000-file manifest from the uploader's
  own writer was 51 bytes a file, so the file cap binds first. A board that is never enrolled,
  or whose token is revoked, keeps every file `pending` and takes no
  snapshot. The `nosecrets` rule matches by name, so a secret in a drop-in
  under another name, or a bare value with no name, would be sent; it also
  refuses some lines that hold none (`X_TOKEN_FILE=/path`,
  `TOKENIZERS_PARALLELISM=false`, `--rover-token=/path`, `--max-tokens
  512`), and a unit with a line over 4,096 bytes. The route parses the previous
  manifest as well as the new one; on a synthetic manifest that doubles the
  parse but not the S3 calls (not measured on Lambda). `install_services.sh` names the drop-ins it
  refuses, after the units are written. A file
  the board deletes, a person's "What I saw" delete included, stays in S3.
  logrotate runs once a day, so a service log can pass 50 MB before it is
  rotated, and a board lost mid-day loses that day's live logs. The same
  holds for today's `hw-<date>.jsonl`, appended every second and so never
  settled until it closes at UTC midnight (its rollups go up every 10 min,
  3.367.G). A dot-file `.x` in the `logs` root and a file `_x` beside it
  would share a remote name; the rotated logs never do. The map volume's read-only bind is unproven on the board until
  3.380.E.

- **The usage lags and counts stored versions (3.386).** Today's volume is
  at most about 6 h old (the retention run's period), and the split into
  named and unnamed is as of the rover's last finished pass, once a service
  date. A day counts every blob version stored that day, the service's own
  rewritten manifests included; a blob stored again under the same key
  (never done by the board, which is answered `have`) counts again. The
  storage counts blobs only: pointers, status, forget parts and `usage.json`
  are left out. Volume before a rover's first run with 3.386 is read back
  only as far as the bucket still holds its versions (90 days after a
  freeing; an erased blob is gone). No board posts anything new for it.
  A refresh checks the run's budget only between rovers, so one rover with
  millions of blob versions can carry a run past 600 s (the Lambda allows
  900 s). A `usage.json` whose read fails is never written over and the run
  names it in `usage_errors`; a damaged one is kept aside and rebuilt
  (3.394). A rebuild from a body that could not be parsed loses the
  stored days whose blob versions are gone (a forget's erasures) and the
  split until the rover's next pass; the kept copy is not removed by any
  forget or pass, and there is no whole-rover forget. The write has no ETag condition: two runs at
  once could lose one merge, which the next run's larger-of-two restores.

- **A day's files page by rescanning (3.380.L).** `GET
  /metrics/fleet/snapshot-files` reads the day's manifest from S3 and
  unpacks it from the start on every page, so page N costs N pages of
  reading, and a read past the 20 s budget answers 503. Nothing timed it
  against a manifest near the 1,000,000-entry cap; the suite's largest is
  10,000 entries on its fake S3.
  The tab cannot tell a file the board freed from an entry a restore's
  root rules skipped: both are `archived` in the manifest. It warns that a
  write "may have run" on any 5xx but the forget route's two pre-store
  503s, so a 503 from a missing or misconfigured admin secret or registry
  also warns, though nothing ran, and so does "could not forget: <type>",
  which the route answers both when the forget undid its own marks and when
  it failed after storing. The service marks no 503 as "stored nothing" in
  a field, and matching more prose would be brittle. A dry run that counts
  nothing never clears a forget's warning: a manifest whose bytes are gone
  or damaged also counts nothing.
- **A restore brings back files, not everything around them (3.380.I).**
  A manifest holds no owner, so a file restored as root takes its nearest
  directory's owner; a file another user owned in a picar directory comes
  back as picar's. Directory modes and mtimes, and empty directories, are
  not in a manifest and are not restored; the moved-aside extras leave
  their directories behind. In a `dotfiles` root a real file named `_x`
  comes back as `.x` (the uploader sends both as `_x`; the rotated logs are
  all dot-files). A blob the bucket no longer holds fails its file with a
  404 on every run, and the restore never finishes in place; `--to` shows
  which. The aside directory is never emptied by any tool. Random-time
  SIGKILLs land almost all in the fetch phase, since the rest takes
  milliseconds (bar 6 aims 10 more at the aside and ledger phases). A
  cross-rover restore with `--admin` has the owner type the admin secret
  on the board; it is never written there, but it passes through the
  board's memory and terminal. A symlinked directory inside a root (other
  than the root itself) is moved aside and replaced by a real directory, so
  files that lived on another disk through it come back on the root's. A
  setuid or setgid bit is dropped on restore. The cross-file-system branch
  of a move aside (copy, flush, remove) has no test: the tests run on one
  file system. If a restore stops before its ledger phase and
  `picar-backup` is started anyway, the old ledger sends the restored files
  as new versions (their blobs are held, so no bytes go) and the extras
  stay. The uploader's user for the readability check is the unit's
  `User=` and that user's groups; `Group=` and `SupplementaryGroups=` are
  not read (the unit sets neither), and a bare numeric uid with no passwd
  entry is taken as its own gid. The restore routes have no test for an
  uppercase or newline-padded hash, a call carrying both the rover and the
  admin header, or a repeated `rover` parameter (a
  reviewer's second opinion, 2026-12-13: low risk by the code). A pointer
  listing past one S3 page is tested since 3.380.M. The fetch routes only
  sign, with no network call (`tests/test_pre_e_fixes_3380.py` pins it), and
  the client they sign with is bounded anyway. Nothing is measured on the board until
  3.380.E (criterion 16).

- **The brain's mission ID is one process-wide value (Y18, 3.309).** A start
  names its mission before it waits (up to `PREVIOUS_CLOSE_WAIT_S`) for the
  last runner to finish closing, so that runner's last calls -- its final
  stop, its navigator's end, its metrics row -- can carry the new mission's
  ID. A per-runner ID (a context variable copied into the runner's threads)
  would close it; not done, because the runner starts threads of its own
  that a context variable does not reach.
- **A refused person's start leaves the robot stamping its ID (Y18).** Its
  `/autonomy/resume` opened a robot mission (and adopted the ID); only a
  schedule's refused start is closed (3.163.B), so the robot server's lines
  carry the refused ID until the next resume. Likewise after a brain that
  dies mid-mission.

- **Deployed replay is off unless the stack is given `ReplayVisionUrl`.**
  The parameter's default is empty, so the walks function has no
  `VISION_URL` and answers 503. `WalksFunction` gets
  `VISION_SHARED_SECRET` from `VisionSharedSecret` whenever that is set,
  with or without the URL (handoff 3c), and the
  printed deploy command carries `ReplayVisionUrl`. The recordings spec's
  Known gaps (docs/engineering/recordings/ENGINEERING.md) is the canonical
  home for replay's behaviour.
- **Hostnames are hard-coded as defaults** in `service/tunnel/run.sh`
  (`VISION_URL`) and `service/tunnel/proxy.py` (`PROXY_VISION_URL`). They
  should come from the `SiteUrl` output; a new distribution would leave both
  pointing at the old one.
- **`control/health.py` reads no wheel-loop field.** Late safety ticks
  (`wheel_loop.late_ticks`) show only on the robot's health route.
- **`control.health`'s default brain URL does not match `run.sh`.** The
  default is `http://127.0.0.1:8001` with no prefix, so against the tunnel
  stack it needs `--brain-url .../brain` (see Procedures).
- **Only the Jetson's first half of B5 is built** (3.71), so off the
  Jetson the deployed twin needs a laptop running `service/tunnel/run.sh`
  and ngrok, and the car has no unit for the ROS container.
