#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# evaluations/local-vlm-3383/litert_d.sh -- 3.383 (amendment 2): one set asked
# of a LiteRT-LM build ON the board (litert_board.py under board_serve.sh's
# JOB mode: the twin's units and the local VLM stopped and put back). Run from
# the repo root on the desktop, under the board lock:
#
#   python tools/jetson/board_lock.py run --why "3.383: NAME on D" -- \
#     bash evaluations/local-vlm-3383/litert_d.sh NAME FORM SET MODEL [litert_board.py args]
#
# MODEL is a path on the board. The answers come back to answers/NAME.FORM.SET.jsonl
# only when the job ended 0 with a row for every frame of the set. The
# board's output starts empty each run unless RESUME=1 (then the config must
# match the last run's). COORDS (default gemma_yx1000) goes to the runner.
set -uo pipefail
NAME="${1:?name}"; FORM="${2:?form}"; SET="${3:?set}"; MODEL="${4:?model on the board}"; shift 4
: "${PICAR_BOARD_TOKEN:?run me under tools/jetson/board_lock.py run}"
B=picar-jetson; SSHO=(-o ServerAliveInterval=15 -o ServerAliveCountMax=4); S=evaluations/local-vlm-3383; PY=/home/anshu/vision-picar/.venv/bin/python
BREC="${BREC:-/home/picar/vp-378/recordings}"
mkdir -p "$S/logs" "$S/answers"
FR="$S/logs/frames-$SET.json"
$PY - "$SET" "$FR" <<'PY'
import json, sys
sys.path.insert(0, "evaluations/local-vlm-3383")
import harness3383 as H
s, out = sys.argv[1], sys.argv[2]
pins = json.loads(H.PINS.read_text())[s]["per_frame"]
frames = H.checked_sets()[s]
json.dump([[f.key, f.target, f.visible, pins[f.key][1]] for f in frames], open(out, "w"))
PY
ssh "$B" 'mkdir -p ~/bench-3383/tools/jetson ~/bench-3383/out'
scp -q "$S/board_serve.sh" "$S/litert_board.py" "$S/forms3383.py" "$FR" "$B:bench-3383/"
scp -q tools/jetson/board_lock_check.sh tools/jetson/vlm_hold.sh tools/jetson/bench_identity_llama.py "$B:bench-3383/tools/jetson/"
REMOTE_OUT="bench-3383/out/$NAME.$FORM.$SET.jsonl"
ANS="$S/answers/$NAME.$FORM.$SET.jsonl"; CFG="${ANS%.jsonl}.config.json"
COORDS="${COORDS:-gemma_yx1000}"
STARTED=$(date +%Y-%m-%dT%H:%M:%S%z)
# The run's config, written before the run; a resume must match it.
NEWCFG=$(mktemp); trap 'rm -f "$NEWCFG"' EXIT
$PY - "$NEWCFG" "$NAME" "$FORM" "$SET" "$MODEL" "$COORDS" "$STARTED" "$*" <<'PY' || exit 3
import json, subprocess, sys
sys.path.insert(0, "evaluations/local-vlm-3383")
import forms3383 as F
out, name, form, set_, model, coords, started, extra = sys.argv[1:]
sha = subprocess.run(["ssh", "picar-jetson", "sha256sum", model], capture_output=True, text=True).stdout.split()
if not sha:
    sys.exit(f"STOP: no {model} on the board")
json.dump({"name": name, "set": set_, "form": form, "prompt": F.FORMS[form].prompt,
           "runtime": "litert-lm (litert_lm Python API, GPU backend)",
           "device": "jetson-orin-nano-super-15w", "dtype": "LiteRT-LM build", "model": model,
           "coords": coords, "extra_args": extra, "build_sha256": {model: sha[0]}, "scored": False,
           "max_tokens": 64, "git": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                                   text=True).stdout.strip(),
           "started": started}, open(out, "w"), indent=1)
PY
if [ "${RESUME:-0}" = 1 ]; then
  [ -e "$CFG" ] || { echo "STOP: RESUME=1 but no $CFG"; exit 2; }
  $PY - "$CFG" "$NEWCFG" <<'PY' || exit 2
import json, sys
a, b = (json.load(open(p)) for p in sys.argv[1:])
keys = ("name", "set", "form", "prompt", "model", "coords", "build_sha256", "extra_args")
diff = [k for k in keys if a.get(k) != b.get(k)]
if diff:
    sys.exit(f"STOP: RESUME=1 but the config differs on {diff}")
PY
else
  ssh "$B" "rm -f ~/$REMOTE_OUT"
fi
# forms3383 finds bench_identity_llama under its repo root (parents[2]), so
# the runner sits at ~/bench-3383/evaluations/local-vlm-3383/ beside
# ~/bench-3383/tools/jetson/.
ssh "$B" "mkdir -p ~/bench-3383/evaluations/local-vlm-3383 && mv ~/bench-3383/forms3383.py ~/bench-3383/litert_board.py ~/bench-3383/evaluations/local-vlm-3383/"
q() { printf '%q ' "$@"; }
JOB="cd ~/bench-3383 && ~/litert-346/venv/bin/python evaluations/local-vlm-3383/litert_board.py $(q --model "$MODEL" --form "$FORM" --set "$SET" --coords "$COORDS" --frames "$(basename "$FR")" --recordings "$BREC" --out "/home/picar/$REMOTE_OUT" "$@")"
BLOG="$S/logs/$NAME.$FORM.$SET.board.log"
$PY tools/desktop_lock.py exclusive --why "3.383: $NAME (LiteRT-LM on the board)" -- \
  ssh "${SSHO[@]}" "$B" "$(q env PICAR_BOARD_TOKEN="$PICAR_BOARD_TOKEN" JOB="$JOB" MAX_S="${MAX_S:-14400}" bash /home/picar/bench-3383/board_serve.sh "$NAME" "$MODEL" none)" \
  > "$BLOG" 2>&1
rc=$?
tail -8 "$BLOG"
scp -q "$B:bench-3383/out/$NAME/job.log" "$S/logs/$NAME.$FORM.$SET.job.log" 2>/dev/null
[ "$rc" = 0 ] && grep -q "^== job exit 0 " "$BLOG" || { echo "STOP: the board job did not end 0 (rc=$rc); answers not copied"; exit 3; }
TMP="$ANS.part"
scp -q "$B:$REMOTE_OUT" "$TMP" || { echo "STOP: no answers came back"; exit 3; }
$PY - "$TMP" "$FR" "$*" <<'PY' || { rm -f "$TMP"; exit 3; }
import json, sys
rows = {json.loads(l)["key"] for l in open(sys.argv[1]) if l.strip()}
frames, extra = json.load(open(sys.argv[2])), sys.argv[3].split()
if "--limit" in extra:  # a probe: the runner asks the set's first N frames
    frames = frames[:int(extra[extra.index("--limit") + 1])]
want = {k for k, *_ in frames}
if rows != want:
    sys.exit(f"STOP: {len(want - rows)} frames have no row ({len(rows)} of {len(want)}); answers not kept")
PY
mv "$TMP" "$ANS"; cp "$NEWCFG" "$CFG"
echo "rc=$rc; $(wc -l < "$ANS") rows"
