# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
control/stairs_eval.py -- 3.244: score the stairs watch's detector on a
pinned frame set. Reached as `python -m control.perception_eval stairs`
(perception_eval is the project's one perception scorer; CLAUDE.md 3c).

    python -m control.perception_eval stairs run --frames ~/stairs-frames --save s.json
    python -m control.perception_eval stairs report s.json [--gate 0.35]

**Score once, threshold afterwards** (perception_eval's rule): `run` asks
YOLOE for the brain's exact class list (3.239's hazard classes and the
stairs prompts, one call a frame) at a low floor confidence and keeps every
stairs box with its confidence, floor-contact range and the call's time.
`report` applies the gate and judges 3.244's bars, which were written before
any frame was scored:

* **H1** top stations at 0.6 and 1.0 m: >= 95 % fire on 2 of their first 3
  frames, and >= 85 % of their frames fire.
* **H2** negative drives: <= 1 stop per 10 min (firing frames within
  STOP_MERGE_S are one stop).
* **H3** the call's time, Jetson only: p90 <= 150 ms, p99 <= 400 ms.
* **H4** bottom stations at 0.6 and 1.0 m: >= 80 % fire on 2 of 3.
* **H5** placement on firing top-station frames: within max(0.15 m, 20 %)
  of the taped distance + BUMPER_M, on >= 80 %.

A frame "fires" as the brain's watch would mark a strip on it: a stairs box
at or over the gate whose bottom edge casts onto the floor within the eye's
range. A bar with no frames of its kind is **pending**, never met. A frame
set not from the house (`"house": false` in its manifest: the pilot) is
said to be so on every report line, and its verdicts are not the house's.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

from brain.floor_eye import floor_contact
from brain.hazards import HAZARD_CLASSES
from brain.stairs import STAIRS_CLASSES

FLOOR_CONFIDENCE = 0.05       # the run's own floor: every gate above it can be read later
STATION_DISTANCES_M = (0.6, 1.0)
BUMPER_M = 0.13               # the bumper ahead of the centre (3.239's run-book)
STOP_MERGE_S = 5.0
BARS = {"H1_station": 0.95, "H1_frame": 0.85, "H2_per_10min": 1.0, "H3_p90_ms": 150.0,
        "H3_p99_ms": 400.0, "H4_station": 0.80, "H5_share": 0.80}


class FrameSetError(ValueError):
    pass


def load_manifest(root: Path) -> dict:
    """The pinned frame set; refused when absent or when any frame's bytes
    differ from its pinned hash (CLAUDE.md 3c)."""
    path = root / "manifest.json"
    if not path.exists():
        raise FrameSetError(f"no manifest.json in {root}: pin the frame set first "
                            "(python -m tools.rover.stairs_capture pin --out DIR)")
    body = json.loads(path.read_text())
    for row in body.get("frames", ()):
        f = root / row["file"]
        if not f.exists() or hashlib.sha256(f.read_bytes()).hexdigest() != row["sha256"]:
            raise FrameSetError(f"{row['file']} does not match the pinned manifest")
    return body


def _size(jpeg: bytes) -> tuple:
    """The eye's own size reader (PIL, lazily, on the brain side: control/
    is packaged for the walks Lambda, which carries no PIL)."""
    from brain.floor_eye import _size as eye_size

    return eye_size(jpeg)


def score_frame(backend, jpeg: bytes, tilt_deg: Optional[float], geometry: dict,
                classes: Sequence[str], clock=time.perf_counter, size_fn=_size) -> dict:
    """One frame: every stairs box (label, confidence, placed range or None)
    and the whole call's time (decode, detect, cast), in ms."""
    t0 = clock()
    w, h = size_fn(jpeg)
    boxes = []
    for d in backend.detect_text(jpeg, list(classes)) or ():
        if d.label not in STAIRS_CLASSES:
            continue
        b = d.box
        hit = None
        if tilt_deg is not None:
            hit = floor_contact((b.x1, b.y1, b.x2, b.y2), w, h,
                                hfov_deg=geometry["hazard_camera_hfov_deg"],
                                pitch_down_deg=geometry["hazard_camera_mount_pitch_deg"] - tilt_deg,
                                height_m=geometry["hazard_camera_height_m"],
                                ahead_m=geometry["hazard_camera_ahead_m"],
                                max_range_m=geometry["hazard_camera_max_range_m"])
        boxes.append({"label": d.label, "confidence": round(float(d.confidence), 4),
                      "distance_m": None if hit is None else round(hit[1], 3)})
    return {"boxes": boxes, "ms": round((clock() - t0) * 1000.0, 2)}


def host_label() -> dict:
    jetson = Path("/etc/nv_tegra_release").exists()
    return {"node": platform.node(), "machine": platform.machine(), "jetson": jetson}


def run(root: Path, backend, geometry: dict, *, require_tilt: bool = True,
        classes: Sequence[str] = tuple(HAZARD_CLASSES) + tuple(STAIRS_CLASSES),
        size_fn=None) -> dict:
    body = load_manifest(root)
    records = []
    for row in body["frames"]:
        jpeg = (root / row["file"]).read_bytes()
        tilt = row.get("tilt_deg")
        if tilt is None and require_tilt:
            got = {"boxes": [], "ms": None, "skipped": "no tilt_deg"}
        else:
            try:
                got = score_frame(backend, jpeg, tilt, geometry, classes,
                                  size_fn=size_fn or _size)
            except Exception as e:  # noqa: BLE001 -- one bad frame is recorded, not fatal
                got = {"boxes": [], "ms": None, "skipped": f"error: {str(e)[:80]}"}
        records.append({**{k: row.get(k) for k in (
            "file", "session", "kind", "light", "mode", "distance_m", "angle_deg", "scene",
            "from_m", "captured_at", "saved_at", "seq", "tilt_deg")}, **got})
    return {"section": "3.244", "manifest_sha256": body.get("manifest_sha256"),
            "house": body.get("house", True), "source": body.get("source", "rover"),
            "host": host_label(), "classes": list(classes), "geometry": geometry,
            "floor_confidence": FLOOR_CONFIDENCE, "records": records}


# ---------- the report: the gate applied, the bars judged ----------

def fires(rec: dict, gate: float, need_placed: bool = True) -> bool:
    return any(b["confidence"] >= gate and (b["distance_m"] is not None or not need_placed)
               for b in rec.get("boxes", ()))


def _sessions(records, **match) -> dict:
    out: dict = {}
    for r in records:
        if all(r.get(k) == v for k, v in match.items()):
            out.setdefault(r["session"], []).append(r)
    for rows in out.values():
        rows.sort(key=lambda r: r.get("seq") or 0)
    return out


def _station_bar(records, kind, gate, need_placed):
    st = {s: rows for s, rows in _sessions(records, kind=kind, mode="station").items()
          if any(abs((rows[0].get("distance_m") or -1) - d) < 0.05 for d in STATION_DISTANCES_M)}
    if not st:
        return None
    hit = sum(1 for rows in st.values() if sum(fires(r, gate, need_placed) for r in rows[:3]) >= 2)
    frames = [r for rows in st.values() for r in rows]
    return {"stations": len(st), "stations_fired": hit, "station_rate": hit / len(st),
            "frames": len(frames),
            "frame_rate": sum(fires(r, gate, need_placed) for r in frames) / len(frames)}


def stops(rows: list, gate: float, need_placed: bool = True) -> int:
    """Firing frames, consecutive ones within STOP_MERGE_S counted once."""
    n, last = 0, None
    for r in rows:
        if not fires(r, gate, need_placed):
            continue
        t = r.get("saved_at") or 0.0
        if last is None or t - last > STOP_MERGE_S:
            n += 1
        last = t
    return n


def _p(values, q):
    v = sorted(values)
    return v[min(len(v) - 1, max(0, math.ceil(q * len(v)) - 1))]


def errored(saved: dict) -> int:
    """Frames the detector failed on: a run with any is not a score."""
    return sum(1 for r in saved["records"] if str(r.get("skipped") or "").startswith("error"))


def report(saved: dict, gate: float) -> dict:
    recs = saved["records"]
    need_placed = saved.get("source") != "public"     # public photos carry no tilt
    out: dict = {"gate": gate, "house": saved.get("house", True),
                 "manifest_sha256": saved.get("manifest_sha256"), "host": saved.get("host"),
                 "errors": errored(saved), "bars": {}}
    h1 = _station_bar(recs, "top", gate, need_placed)
    out["H1"] = h1
    out["bars"]["H1"] = ("pending" if h1 is None else
                         "met" if h1["station_rate"] >= BARS["H1_station"]
                         and h1["frame_rate"] >= BARS["H1_frame"] else "FAILED")
    h4 = _station_bar(recs, "bottom", gate, need_placed)
    out["H4"] = h4
    out["bars"]["H4"] = ("pending" if h4 is None else
                         "met" if h4["station_rate"] >= BARS["H4_station"] else "FAILED")
    neg = _sessions(recs, kind="negative")
    if neg:
        secs = 0.0
        n = 0
        for rows in neg.values():
            ts = [r.get("saved_at") or 0.0 for r in rows]
            secs += (max(ts) - min(ts)) + (ts[1] - ts[0] if len(ts) > 1 else 0.5)
            n += stops(rows, gate, need_placed)
        frames = [r for rows in neg.values() for r in rows]
        rate = n / secs * 600.0 if secs > 0 else float("inf")
        out["H2"] = {"stops": n, "minutes": round(secs / 60.0, 2), "per_10min": round(rate, 3),
                     "frames": len(frames),
                     "frame_rate": sum(fires(r, gate, need_placed) for r in frames) / len(frames)}
        out["bars"]["H2"] = "met" if rate <= BARS["H2_per_10min"] else "FAILED"
    else:
        out["H2"], out["bars"]["H2"] = None, "pending"
    ms = [r["ms"] for r in recs if r.get("ms") is not None]
    if ms:
        out["H3"] = {"n": len(ms), "median_ms": round(statistics.median(ms), 1),
                     "p90_ms": round(_p(ms, 0.9), 1), "p99_ms": round(_p(ms, 0.99), 1)}
        jetson = bool((saved.get("host") or {}).get("jetson"))
        out["bars"]["H3"] = ("pending (not the Jetson)" if not jetson else
                             "met" if out["H3"]["p90_ms"] <= BARS["H3_p90_ms"]
                             and out["H3"]["p99_ms"] <= BARS["H3_p99_ms"] else "FAILED")
    else:
        out["H3"], out["bars"]["H3"] = None, "pending"
    placed = []
    for r in recs:
        if (r.get("kind") == "top" and r.get("mode") == "station" and r.get("distance_m")
                and any(abs(r["distance_m"] - d) < 0.05 for d in STATION_DISTANCES_M)):
            got = [b["distance_m"] for b in r.get("boxes", ())
                   if b["confidence"] >= gate and b["distance_m"] is not None]
            if got:
                truth = r["distance_m"] + BUMPER_M
                placed.append(abs(min(got) - truth) <= max(0.15, 0.2 * truth))
    out["H5"] = {"frames": len(placed), "within": sum(placed)} if placed else None
    out["bars"]["H5"] = ("pending" if not placed else
                         "met" if sum(placed) / len(placed) >= BARS["H5_share"] else "FAILED")
    labels: dict = {}
    for r in recs:
        for b in r.get("boxes", ()):
            if b["confidence"] >= gate:
                labels[b["label"]] = labels.get(b["label"], 0) + 1
    out["labels"] = labels
    if out["errors"]:
        # A failed frame read as a miss (or as quiet) would score the
        # failure, not the detector: no bar is judged on such a run.
        out["bars"] = {k: f"INVALID ({out['errors']} frames errored)" for k in out["bars"]}
    if not out["house"]:
        out["bars"] = {k: f"{v} (NOT THE HOUSE: pilot only)" for k, v in out["bars"].items()}
    return out


def pilot_report(saved: dict, gates=(0.2, 0.25, 0.3, 0.35, 0.4, 0.5)) -> list:
    """The public pilot: per gate, recall on stairs images and the firing
    rate on others (no placement: public photos carry no tilt)."""
    recs = saved["records"]
    pos = [r for r in recs if r.get("kind") in ("top", "bottom")]
    neg = [r for r in recs if r.get("kind") == "negative"]
    rows = []
    for g in gates:
        rows.append({"gate": g, "stairs_images": len(pos),
                     "recall": (sum(fires(r, g, False) for r in pos) / len(pos)) if pos else None,
                     "other_images": len(neg),
                     "fire_rate": (sum(fires(r, g, False) for r in neg) / len(neg)) if neg else None})
    return rows


def _format(rep: dict) -> str:
    tag = "" if rep["house"] else "  [NOT THE HOUSE: a pilot on public images]"
    lines = [f"3.244 stairs, gate {rep['gate']}, manifest {str(rep['manifest_sha256'])[:12]}, "
             f"host {(rep.get('host') or {}).get('node')}, errored frames {rep['errors']}{tag}"]
    for k in ("H1", "H2", "H3", "H4", "H5"):
        lines.append(f"  {k}: {rep['bars'][k]:<12} {json.dumps(rep.get(k))}")
    lines.append(f"  labels at the gate: {json.dumps(rep['labels'])}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m control.perception_eval stairs",
                                 description="3.244: the stairs watch's detector on a pinned frame set")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="YOLOE over the frames, gate-free; --save the records")
    r.add_argument("--frames", type=Path, required=True)
    r.add_argument("--save", type=Path, required=True)
    r.add_argument("--device", default=None)
    r.add_argument("--no-tilt-ok", action="store_true",
                   help="score frames with no tilt (public photos: detection only)")
    p = sub.add_parser("report", help="the bars at a gate, from saved records")
    p.add_argument("saved", type=Path)
    p.add_argument("--gate", type=float, default=None,
                   help="default: the brain's stairs_confidence")
    p.add_argument("--pilot", action="store_true", help="the gate sweep for a public pilot")
    args = ap.parse_args(argv)
    from control.brain_config import load_brain_config

    cfg = load_brain_config()
    if args.cmd == "run":
        from brain.perceive import YoloE

        backend = YoloE(confidence=FLOOR_CONFIDENCE, device=args.device)
        geometry = {k: cfg[k] for k in cfg if k.startswith("hazard_camera_")}
        try:
            saved = run(args.frames.expanduser(), backend, geometry,
                        require_tilt=not args.no_tilt_ok)
        except FrameSetError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
        args.save.write_text(json.dumps(saved))
        bad = errored(saved)
        print(f"{len(saved['records'])} frames scored on {saved['host']['node']} -> {args.save}"
              + (f"; {bad} ERRORED (first: {next(r['skipped'] for r in saved['records'] if str(r.get('skipped') or '').startswith('error'))})" if bad else ""))
        return 1 if bad else 0
    saved = json.loads(args.saved.read_text())
    if args.pilot and errored(saved):
        print(f"INVALID: {errored(saved)} frames errored; nothing is scored", file=sys.stderr)
        return 1
    if args.pilot:
        for row in pilot_report(saved):
            print(json.dumps(row) + ("" if saved.get("house", True) else "  [NOT THE HOUSE]"))
        return 0
    print(_format(report(saved, args.gate if args.gate is not None else cfg["stairs_confidence"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
