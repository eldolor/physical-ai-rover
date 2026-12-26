# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/demo_export.py

`PLAN-ros-alignment.md` 3.335.B, criterion 8: recorded demonstration
episodes (robot/demo_recorder.py) as a LeRobot dataset (codebase v2.1
layout), for behaviour cloning. Offline, on the desktop, never on the board.

    python tools/demo_export.py --out DATASET EPISODE_DIR [EPISODE_DIR ...]
    python tools/demo_export.py --out DATASET --root recordings/demos --last 3

Writes:

    DATASET/meta/info.json            features, fps, totals, paths
    DATASET/meta/episodes.jsonl       one line an episode: index, tasks, length
    DATASET/meta/tasks.jsonl          the task strings
    DATASET/meta/episodes_stats.jsonl per-episode min/max/mean/std/count
    DATASET/data/chunk-000/episode_NNNNNN.parquet

One parquet row a sample that has a frame. A sample without one is left out
(counted in info.json's `demo_export.dropped_no_frame`, its commands in
`commands_in_dropped`), never filled. The
frame is the recorder's JPEG, unchanged, as an image column.

* `observation.state`: odometry `distance_m`, `heading_deg`, then the depth
  veto's clearance in cm (0 when the veto saw nothing in range); 0 for a
  stream the sample marked missing, with `observation.state_valid` saying
  which were real.
* `observation.scan`: the lidar in 360 one-degree bins, body frame, 0 = no
  return; the nearest return in each bin.
* `action`: what was being commanded at the sample: one-hot FORWARD,
  REVERSE, LEFT, RIGHT, STOP, then speed, duration_s, angle_deg, left_rad_s,
  right_rad_s. In order: a verb still running at the sample; else a
  `/wheels` command under `WHEELS_HOLD_S` old (the watchdog's second: it
  stands until then); else the last command that ended since the previous
  sample; else zeros. `action.source` (0 none, 1 running, 2 standing,
  3 ended), `action.fate` (0 none or running, 1 executed, 2 clamped,
  3 refused, 4 error) and `action.driver` (0 none, 1 person, 2 autonomy).
  Commands that ended in one sample and are not its action are counted in
  `demo_export.commands_collapsed`.
* `timestamp` is `frame_index / fps`, the grid LeRobot checks;
  `observation.time_s` is the sample's measured time since the episode's
  first exported sample. `fps` is the episodes' `rate_hz`; mixed rates are
  refused.

pyarrow is an optional install (`pip install -r requirements-demos.txt`).
`build_episode()` needs only the standard library and Pillow.
"""

import argparse
import io
import json
import math
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from robot.demo_recorder import episodes as list_episodes, is_person, read_episode  # noqa: E402

CODEBASE_VERSION = "v2.1"
CHUNKS_SIZE = 1000
SCAN_BINS = 360
STATE_NAMES = ["odom_distance_m", "odom_heading_deg", "depth_veto_cm"]
ACTION_NAMES = ["FORWARD", "REVERSE", "LEFT", "RIGHT", "STOP",
                "speed", "duration_s", "angle_deg", "left_rad_s", "right_rad_s"]
VERBS = ACTION_NAMES[:5]
FATES = {"executed": 1, "clamped": 2, "refused": 3, "error": 4}
WHEELS_HOLD_S = 1.0         # safety.watchdog_timeout_s: a standing command lapses then
IMAGE_KEY = "observation.images.front"
DEFAULT_TASK = "teleop demonstration"


def _num(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) \
        and math.isfinite(v) else 0.0


def scan_bins(row: dict) -> list:
    """The scan row (`a0`, `da`, `r`) as SCAN_BINS one-degree bins, 0 for no
    return, the nearest return in each bin."""
    out = [0.0] * SCAN_BINS
    if not row or "missing" in row:
        return out
    a0, da = _num(row.get("a0")), _num(row.get("da"))
    for i, r in enumerate(row.get("r") or []):
        if r is None or not math.isfinite(r) or r <= 0:
            continue
        b = int(math.floor((a0 + i * da) % 360.0)) % SCAN_BINS
        out[b] = r if out[b] == 0.0 else min(out[b], r)
    return out


def state_of(sample: dict):
    odo = sample.get("odometry") or {}
    depth = sample.get("depth") or {}
    path = (depth.get("path") or {}) if "missing" not in depth else {}
    odo_ok = "missing" not in odo
    depth_ok = "missing" not in depth and bool(path)
    state = [_num(odo.get("distance_m")) if odo_ok else 0.0,
             _num(odo.get("heading_deg")) if odo_ok else 0.0,
             _num(path.get("veto_cm")) if depth_ok else 0.0]
    valid = [int(odo_ok), int(odo_ok), int(depth_ok)]
    return state, valid


def choose_action(sample: dict):
    """(command, source) for the sample, by the rule in the docstring."""
    now = sample.get("command") or {}
    if "missing" not in now and now:
        if now.get("running"):
            return now, 1
        if (now.get("kind") == "wheels" and (now.get("left_rad_s") or now.get("right_rad_s"))
                and now.get("fate") in ("executed", "clamped")
                and _num(now.get("age_s")) < WHEELS_HOLD_S):
            return now, 2
    cmds = sample.get("commands") or []
    if cmds:
        return cmds[-1], 3
    return None, 0


def action_of(command):
    a = [0.0] * len(ACTION_NAMES)
    if command is None:
        return a, 0, 0
    verb = command.get("action")
    if command.get("kind") == "stop":
        verb = "STOP"
    if verb in VERBS:
        a[VERBS.index(verb)] = 1.0
    for i, key in enumerate(("speed", "duration", "angle", "left_rad_s", "right_rad_s")):
        a[5 + i] = _num(command.get(key))
    driver = 1 if is_person(command.get("driver", "")) else 2
    return a, FATES.get(command.get("fate"), 0), driver


def build_episode(path, episode_index: int, start_index: int, fps: float = 5.0) -> dict:
    """One recorded episode as LeRobot rows (no pyarrow): `rows`, `length`,
    `task`, `image_shape`, and what was left out."""
    from PIL import Image

    ep = read_episode(path)
    rows, dropped, in_dropped, collapsed = [], 0, 0, 0
    t0 = None
    shape = None
    for s in ep["samples"]:
        frame = s.get("frame") or {}
        cmds = s.get("commands") or []
        if "missing" in frame or not frame.get("file"):
            dropped += 1
            in_dropped += len(cmds)
            continue
        data = (Path(path) / frame["file"]).read_bytes()
        if shape is None:
            with Image.open(io.BytesIO(data)) as im:
                shape = [im.height, im.width, 3]
        if t0 is None:
            t0 = s["mono"]
        state, valid = state_of(s)
        chosen, source = choose_action(s)
        chosen_seq = chosen.get("seq") if chosen else None
        collapsed += sum(1 for c in cmds if c.get("seq") != chosen_seq)
        action, fate, driver = action_of(chosen)
        n = len(rows)
        rows.append({
            IMAGE_KEY: {"bytes": data, "path": frame["file"]},
            "observation.state": state,
            "observation.state_valid": valid,
            "observation.scan": scan_bins(s.get("scan") or {}),
            "action": action,
            "action.fate": fate,
            "action.driver": driver,
            "action.source": source,
            "observation.time_s": round(s["mono"] - t0, 4),
            "timestamp": round(n / fps, 6),
            "frame_index": n,
            "episode_index": episode_index,
            "index": start_index + n,
            "task_index": 0,
        })
    return {"rows": rows, "length": len(rows), "image_shape": shape,
            "task": ep["meta"].get("task") or DEFAULT_TASK, "name": ep["meta"].get("episode"),
            "dropped_no_frame": dropped, "commands_in_dropped": in_dropped,
            "commands_collapsed": collapsed,
            "skipped_lines": ep["skipped"]}


def features(image_shape) -> dict:
    return {
        IMAGE_KEY: {"dtype": "image", "shape": image_shape,
                    "names": ["height", "width", "channel"]},
        "observation.state": {"dtype": "float32", "shape": [len(STATE_NAMES)],
                              "names": STATE_NAMES},
        "observation.state_valid": {"dtype": "int64", "shape": [len(STATE_NAMES)],
                                    "names": STATE_NAMES},
        "observation.scan": {"dtype": "float32", "shape": [SCAN_BINS], "names": None},
        "action": {"dtype": "float32", "shape": [len(ACTION_NAMES)], "names": ACTION_NAMES},
        "action.fate": {"dtype": "int64", "shape": [1], "names": None},
        "action.driver": {"dtype": "int64", "shape": [1], "names": None},
        "action.source": {"dtype": "int64", "shape": [1], "names": None},
        "observation.time_s": {"dtype": "float32", "shape": [1], "names": None},
        "timestamp": {"dtype": "float32", "shape": [1], "names": None},
        "frame_index": {"dtype": "int64", "shape": [1], "names": None},
        "episode_index": {"dtype": "int64", "shape": [1], "names": None},
        "index": {"dtype": "int64", "shape": [1], "names": None},
        "task_index": {"dtype": "int64", "shape": [1], "names": None},
    }


def _stats(values) -> dict:
    """min/max/mean/std/count over rows of a vector (or a scalar) column."""
    vecs = [v if isinstance(v, list) else [v] for v in values]
    if not vecs:
        return {}
    n, width = len(vecs), len(vecs[0])
    cols = [[float(v[i]) for v in vecs] for i in range(width)]
    mean = [sum(c) / n for c in cols]
    std = [math.sqrt(sum((x - m) ** 2 for x in c) / n) for c, m in zip(cols, mean)]
    return {"min": [min(c) for c in cols], "max": [max(c) for c in cols],
            "mean": mean, "std": std, "count": [n]}


def _hf_features(feats: dict) -> dict:
    """The schema metadata HF `datasets` reads (what LeRobot loads with)."""
    out = {}
    for key, f in feats.items():
        if f["dtype"] == "image":
            out[key] = {"_type": "Image"}
        elif f["shape"] == [1]:
            out[key] = {"dtype": f["dtype"], "_type": "Value"}
        else:
            out[key] = {"feature": {"dtype": f["dtype"], "_type": "Value"},
                        "length": f["shape"][0], "_type": "Sequence"}
    return out


def _write_parquet(rows: list, feats: dict, path: Path) -> None:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise SystemExit("the export needs pyarrow: pip install -r requirements-demos.txt")
    types = {"float32": pa.float32(), "int64": pa.int64()}
    fields, arrays = [], []
    for key, f in feats.items():
        col = [r[key] for r in rows]
        if f["dtype"] == "image":
            t = pa.struct([("bytes", pa.binary()), ("path", pa.string())])
        elif f["shape"] == [1]:
            t = types[f["dtype"]]
        else:
            t = pa.list_(types[f["dtype"]], f["shape"][0])
        fields.append(pa.field(key, t))
        arrays.append(pa.array(col, type=t))
    meta = {b"huggingface": json.dumps({"info": {"features": _hf_features(feats)}}).encode()}
    table = pa.Table.from_arrays(arrays, schema=pa.schema(fields, metadata=meta))
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)


def episode_rate(path) -> float:
    return float(json.loads((Path(path) / "meta.json").read_text()).get("rate_hz", 5.0))


def export(episode_dirs, out, robot_type: str = "waveshare_ugv_rover") -> dict:
    out = Path(out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise SystemExit(f"{out} exists and is not an empty directory; the export writes a new dataset")
    seen, dirs = set(), []
    for d in episode_dirs:
        key = Path(d).resolve()
        if key not in seen:
            seen.add(key)
            dirs.append(Path(d))
    rates = {episode_rate(d) for d in dirs}
    if len(rates) != 1:
        raise SystemExit(f"episodes recorded at different rates {sorted(rates)}; export them apart")
    fps = rates.pop()
    # Written in place; a failure removes everything it wrote (the
    # directory it made, or every entry of the empty one it was given).
    created = not out.exists()
    try:
        return _export(dirs, out, fps, robot_type)
    except BaseException:
        if created:
            shutil.rmtree(out, ignore_errors=True)
        elif out.is_dir():
            for child in out.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
        raise


def _export(dirs, out, fps, robot_type) -> dict:
    """One episode in memory at a time: built, written, dropped."""
    (out / "meta").mkdir(parents=True, exist_ok=True)
    shape, feats = None, None
    done, total, tasks = [], 0, []      # tasks: of the episodes written, first seen first
    totals = {"dropped_no_frame": 0, "commands_in_dropped": 0, "commands_collapsed": 0,
              "skipped_lines": 0}
    with open(out / "meta" / "episodes.jsonl", "w") as ef, \
            open(out / "meta" / "episodes_stats.jsonl", "w") as sf:
        for d in dirs:
            e = len(done)
            b = build_episode(d, e, total, fps=fps)
            for k in totals:
                totals[k] += b[k]
            if not b["rows"]:
                print(f"skipped {d}: no sample with a frame", file=sys.stderr)
                continue
            if shape is None:
                shape, feats = b["image_shape"], features(b["image_shape"])
            elif b["image_shape"] != shape:
                raise SystemExit(f"{d}: frames {b['image_shape']} differ from {shape}; "
                                 "export them separately")
            if b["task"] not in tasks:
                tasks.append(b["task"])
            for r in b["rows"]:
                r["task_index"] = tasks.index(b["task"])
            chunk = e // CHUNKS_SIZE
            _write_parquet(b["rows"], feats,
                           out / "data" / f"chunk-{chunk:03d}" / f"episode_{e:06d}.parquet")
            ef.write(json.dumps({"episode_index": e, "tasks": [b["task"]],
                                 "length": b["length"], "source": b["name"]}) + "\n")
            stats = {k: _stats([r[k] for r in b["rows"]]) for k, f in feats.items()
                     if f["dtype"] != "image"}
            sf.write(json.dumps({"episode_index": e, "stats": stats}) + "\n")
            total += b["length"]
            done.append(b["name"])
    if not done:
        raise SystemExit("no episode had a sample with a frame")
    with open(out / "meta" / "tasks.jsonl", "w") as tf:
        for t, task in enumerate(tasks):
            tf.write(json.dumps({"task_index": t, "task": task}) + "\n")
    info = {
        "codebase_version": CODEBASE_VERSION, "robot_type": robot_type,
        "total_episodes": len(done), "total_frames": total, "total_tasks": len(tasks),
        "total_videos": 0, "total_chunks": (len(done) - 1) // CHUNKS_SIZE + 1,
        "chunks_size": CHUNKS_SIZE, "fps": fps, "splits": {"train": f"0:{len(done)}"},
        "data_path": "data/chunk-{episode_chunk:03d}/episode_{episode_index:06d}.parquet",
        "video_path": None, "features": feats,
        "demo_export": {**totals, "sources": done},
    }
    (out / "meta" / "info.json").write_text(json.dumps(info, indent=2))
    return info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    ap.add_argument("episodes", nargs="*", help="episode directories")
    ap.add_argument("--out", required=True, help="the new dataset's directory")
    ap.add_argument("--root", help="take episodes from this demo_dir")
    ap.add_argument("--last", type=int, default=0, help="with --root: only the newest N")
    a = ap.parse_args(argv)
    dirs = [Path(p) for p in a.episodes]
    if a.root:
        found = list_episodes(a.root)
        dirs += found[-a.last:] if a.last else found
    if not dirs:
        ap.error("no episodes: name directories or --root")
    info = export(dirs, a.out)
    print(f"{info['total_episodes']} episodes, {info['total_frames']} frames -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
