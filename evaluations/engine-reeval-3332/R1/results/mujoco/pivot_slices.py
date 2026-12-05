# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.341.B: MuJoCo's pivot narrowing run as parallel slices of P's core grid,
merged into the one record a single `protocol.py mujoco pivot` run writes.

MuJoCo steps at 0.1 ms after F1's revision, so the 324-point narrowing is
about ten times its 1 ms cost; it is untimed (3.332: timed numbers are
3.340.B's), so it runs on the container's cores in parallel:

    # each worker: protocol.py's own `pivot` test (protocol.main), its grid
    # sliced to points[k::n], its own results root (the protocol writes its
    # drop cache without a lock)
    R1_RESULTS=<dir_k> <mujoco-python> pivot_slices.py part <k> <n> <dir_k>/pivot-default.json
    # merge, then check
    python3 pivot_slices.py merge R1/results/mujoco/pivot-default.json <part_0> ... <part_n-1>
    python3 pivot_slices.py check R1/results/mujoco/pivot-default.json <part_0> ... <part_n-1>

`check` shows the merged record is what one protocol.main run writes: the
same keys and schema (schema.json); the same points as the protocol's own
grid (P's core axes, 324 for an adapter with compliant contact), each once,
in the grid's order, each with exactly one run; provenance identical in every
slice (commit, params_fingerprint, settings including the calibration, dt,
variant, quick, timed); and the bars, `pass` and the points' set recomputed
from the merged points, never copied from a slice. A pivot record carries no
content hash: its provenance is the commit, the parameters' fingerprint and
the settings, which `check` compares slice by slice.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
HARNESS = HERE.parents[3] / "harness"
sys.path.insert(0, str(HARNESS))
import common as C  # noqa: E402

CORE = ("mass", "com_x", "driven", "kv", "tau_max", "compliance")   # protocol.CORE_AXES
PROVENANCE = ("schema", "round", "engine", "variant", "test", "commit", "params_fingerprint",
              "settings", "dt", "quick", "timed")
RECORD_KEYS = {"schema", "round", "engine", "variant", "test", "commit", "params_fingerprint",
               "settings", "dt", "quick", "timed", "started_utc", "wall_s", "points", "runs",
               "bars", "pass", "notes"}                                # protocol.main's record


def grid(compliant: bool = True) -> list[dict]:
    return C.grid(C.params(), CORE, compliant=compliant)


def core_id(point: dict) -> str:
    """protocol.core_id: the narrowing's key, a point's core axes only."""
    return C.point_id({a: point[a] for a in CORE})


def compliant_of(parts: list[dict]) -> bool:
    """Whether the slices ran P's compliance axis (protocol.main grids the
    rigid end only for a variant without compliant contact)."""
    return any(q["point"]["compliance"] != "rigid" for p in parts for q in p["points"])


def part(k: int, n: int, out: str) -> None:
    """protocol.main's `pivot` on points[k::n] of the core grid."""
    if not (n >= 1 and 0 <= k < n):
        raise SystemExit(f"part: need 0 <= k < n, got k={k} n={n}")
    _grid = C.grid

    def sliced(P, sweep, fixed=None, compliant=True):
        return _grid(P, sweep, fixed, compliant)[k::n]
    C.grid = sliced
    import protocol
    protocol.main(["mujoco", "pivot", "--out", out])


def _bars(points: list[dict], like: dict) -> dict:
    """protocol.t_pivot's bars from the points."""
    n_ok = sum(bool(p["plausible"]) for p in points)
    bars = json.loads(json.dumps(like))
    bars["pivot"]["pass"], bars["pivot"]["value"] = n_ok > 0, n_ok
    bars["pivot"]["points_met"] = [p["id"] for p in points if p["plausible"]]
    return bars


def merge(parts: list[dict]) -> dict:
    order = {core_id(pt): i for i, pt in enumerate(grid(compliant_of(parts)))}
    rec = {k: parts[0][k] for k in PROVENANCE}
    pts = sorted((q for p in parts for q in p["points"]), key=lambda q: order.get(q["id"], 1e9))
    runs = sorted((r for p in parts for r in p["runs"]), key=lambda r: order.get(r["point_id"], 1e9))
    bars = _bars(pts, parts[0]["bars"])
    notes = list(dict.fromkeys(n for p in parts for n in p["notes"]))
    notes.append(f"run as {len(parts)} parallel slices (points[k::{len(parts)}] of the core grid), "
                 "each protocol.main's own `pivot` test, merged by "
                 "R1/results/mujoco/pivot_slices.py; untimed (wall_s is the slices' sum)")
    rec.update(started_utc=min(p["started_utc"] for p in parts),
               wall_s=sum(p["wall_s"] for p in parts), points=pts, runs=runs, bars=bars,
               **{"pass": bars["pivot"]["pass"]}, notes=notes)
    return rec


def check(rec: dict, parts: list[dict]) -> list[str]:
    errs = []
    if set(rec) != RECORD_KEYS:
        errs.append(f"keys {sorted(set(rec) ^ RECORD_KEYS)} differ from protocol.main's record")
    errs += [f"schema: {e}" for e in C.validate(rec, C.load_schema())]
    for k in PROVENANCE:
        vals = {json.dumps(p[k], sort_keys=True) for p in parts}
        if len(vals) != 1:
            errs.append(f"provenance {k!r} differs across slices")
        elif json.dumps(rec[k], sort_keys=True) not in vals:
            errs.append(f"provenance {k!r} of the merge is not the slices'")
    g = grid(compliant_of(parts))
    by_id = {core_id(pt): pt for pt in g}
    want = [core_id(pt) for pt in g]
    got = [p["id"] for p in rec["points"]]
    if got != want:
        missing = set(want) - set(got)
        extra = {x for x in got if got.count(x) > 1 or x not in by_id}
        what = (f"missing {len(missing)}, duplicated or foreign {len(extra)}" if missing or extra
                else "every point present once, but not in the grid's order")
        errs.append(f"points: {len(got)} against the grid's {len(want)}; {what}")
    if [r["point_id"] for r in rec["runs"]] != want:
        errs.append("runs: not exactly one per grid point in the grid's order")
    for p in rec["points"]:
        ref = by_id.get(p["id"])
        if ref is None or any(p["point"].get(a) != ref[a] for a in CORE):
            errs.append(f"point {p['id']}: its core values are not the grid's")
            break
    if sum(len(p["points"]) for p in parts) != len(rec["points"]):
        errs.append("the slices' points do not add up to the merge's")
    bars = _bars(rec["points"], rec["bars"])
    if bars != rec["bars"] or rec["pass"] != bars["pivot"]["pass"]:
        errs.append("bars or pass are not recomputed from the merged points")
    return errs


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("part", "merge", "check") or len(argv) < (4 if argv[0] == "part" else 3):
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "part":
        part(int(argv[1]), int(argv[2]), argv[3])
        return 0
    out, paths = argv[1], argv[2:]
    parts = [json.loads(Path(p).read_text()) for p in paths]
    if cmd == "merge":
        rec = merge(parts)
        errs = check(rec, parts)
        if errs:
            print("\n".join(errs))
            return 1
        o = Path(out)
        tmp = o.with_name(o.name + ".tmp")
        tmp.write_text(json.dumps(rec) + "\n")
        os.replace(tmp, o)                 # never a truncated record over a good one
        stale = o.with_name(o.stem + ".error.json")
        if stale.exists():                 # protocol.plausible_points refuses a record beside one
            stale.unlink()
            print(f"removed a stale {stale.name}")
        n_ok = rec["bars"]["pivot"]["value"]
        print(f"merged {len(rec['points'])} points from {len(parts)} slices: {n_ok} plausible")
        return 0
    if cmd == "check":
        errs = check(json.loads(Path(out).read_text()), parts)
        print("\n".join(errs) if errs else "ok: the merge is what one protocol.main run writes")
        return 1 if errs else 0
    raise SystemExit(f"unknown command {cmd!r}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
