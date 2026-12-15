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
# MODEL is a path on the board. The answers come back to answers/NAME.FORM.SET.jsonl.
set -uo pipefail
NAME="${1:?name}"; FORM="${2:?form}"; SET="${3:?set}"; MODEL="${4:?model on the board}"; shift 4
: "${PICAR_BOARD_TOKEN:?run me under tools/jetson/board_lock.py run}"
B=picar-jetson; S=evaluations/local-vlm-3383; PY=/home/anshu/vision-picar/.venv/bin/python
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
# forms3383 finds bench_identity_llama under its repo root (parents[2]), so
# the runner sits at ~/bench-3383/evaluations/local-vlm-3383/ beside
# ~/bench-3383/tools/jetson/.
ssh "$B" "mkdir -p ~/bench-3383/evaluations/local-vlm-3383 && mv ~/bench-3383/forms3383.py ~/bench-3383/litert_board.py ~/bench-3383/evaluations/local-vlm-3383/"
JOB="cd ~/bench-3383 && ~/litert-346/venv/bin/python evaluations/local-vlm-3383/litert_board.py --model $MODEL --form $FORM --set $SET --frames $(basename "$FR") --recordings $BREC --out ~/$REMOTE_OUT $*"
$PY tools/desktop_lock.py exclusive --why "3.383: $NAME (LiteRT-LM on the board)" -- \
  ssh "$B" "PICAR_BOARD_TOKEN=$PICAR_BOARD_TOKEN JOB='$JOB' bash ~/bench-3383/board_serve.sh $NAME $MODEL none" \
  > "$S/logs/$NAME.$FORM.$SET.board.log" 2>&1
rc=$?
tail -8 "$S/logs/$NAME.$FORM.$SET.board.log"
scp -q "$B:bench-3383/out/$NAME/job.log" "$S/logs/$NAME.$FORM.$SET.job.log" 2>/dev/null
scp -q "$B:$REMOTE_OUT" "$S/answers/$NAME.$FORM.$SET.jsonl" || { echo "no answers came back"; exit 3; }
CFG="$S/answers/$NAME.$FORM.$SET.config.json"
[ -e "$CFG" ] || $PY - "$CFG" "$NAME" "$FORM" "$SET" "$MODEL" <<'PY'
import json, subprocess, sys, time
sys.path.insert(0, "evaluations/local-vlm-3383")
import forms3383 as F
cfg, name, form, set_, model = sys.argv[1:]
sha = subprocess.run(["ssh", "picar-jetson", f"sha256sum {model}"], capture_output=True, text=True).stdout.split()
json.dump({"name": name, "set": set_, "form": form, "prompt": F.FORMS[form].prompt,
           "runtime": "litert-lm (litert_lm Python API, GPU backend)",
           "device": "jetson-orin-nano-super-15w", "dtype": "LiteRT-LM build", "model": model,
           "build_sha256": {model: sha[0] if sha else None}, "scored": False,
           "max_tokens": 64, "git": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                                   text=True).stdout.strip(),
           "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, open(cfg, "w"), indent=1)
PY
echo "rc=$rc; $(wc -l < "$S/answers/$NAME.$FORM.$SET.jsonl") rows"
