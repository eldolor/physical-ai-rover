# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/hazard-course-3358/sweep_b.py

3.358.B (`docs/plans/ros-alignment/3.358-hazard-course.md`): 3.358.A's
sweep (`sweep.py`, the same 10 seeded starts, body, nav stand-in and judge)
run on this branch's brain, with E1 and E2 read as amendment 3 says: only
the camera hazards labelled as the course reports a dumbbell
(`hazard_course.DETECTED_AS`, "toy car") are counted and placed. Each row is
`sweep.py`'s row plus `dumbbell_hazards`, `added_labels`, `sightings`,
`joined` and `shrunk` (`brain/hazards.py` `HazardList`).

    python evaluations/hazard-course-3358/sweep_b.py B1            # all 10 starts
    python evaluations/hazard-course-3358/sweep_b.py B1 8          # one start
    python evaluations/hazard-course-3358/sweep_b.py judge B1

Rows go to results/<arm>.jsonl when every start ran. `SWEEP_B_NO_CLEAR=1`
turns the pose rule (`HazardList.clear_of`) off, the diagnostic the section
records; its rows go to results/<arm>-no-clear.jsonl. On the desktop wrap
it in `python tools/desktop_lock.py shared --why 3.358.B -- ...`.
"""

import importlib.util
import json
import os
import statistics
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS = Path(__file__).with_name("results")
WORKERS = int(os.environ.get("SWEEP_WORKERS", "4"))
NO_CLEAR = os.environ.get("SWEEP_B_NO_CLEAR") == "1"
_HELD = {}


def sweep():
    """3.358.A's sweep module, loaded once."""
    if "sweep3358" in sys.modules:
        return sys.modules["sweep3358"]
    spec = importlib.util.spec_from_file_location("sweep3358", Path(__file__).with_name("sweep.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sweep3358"] = mod
    spec.loader.exec_module(mod)
    return mod


def _dumbbell_placement(base, label):
    """`sweep.Placement` judging only hazards labelled `label`; it also
    keeps the agent's hazard list for the row."""

    class DumbbellPlacement(base):
        def sample(self):
            hz = getattr(self.agent_fn(), "hazards", None)
            if hz is None:
                return super().sample()
            _HELD["hz"] = hz
            items = hz._items
            hz._items = [h for h in items if h[5] == label]
            try:
                return super().sample()
            finally:
                hz._items = items
    return DumbbellPlacement


def run(task):
    """One start through `sweep.run`, amendment 3's reading."""
    from sim.maps import hazard_course as hc
    if NO_CLEAR:
        import brain.hazards as hazards_mod
        hazards_mod.HazardList.clear_of = lambda self, *a, **k: 0
    sw = sweep()
    saved = sw.Placement
    sw.Placement = _dumbbell_placement(saved, hc.DETECTED_AS)
    _HELD.clear()
    try:
        row = sw.run(task)
    finally:
        sw.Placement = saved
    hz = _HELD.get("hz")
    if hz is not None:
        row["added_labels"] = dict(hz.added_labels)
        row["dumbbell_hazards"] = hz.added_labels.get(f"camera:{hc.DETECTED_AS}", 0)
        row["sightings"], row["joined"], row["shrunk"] = hz.sightings, hz.joined, hz.shrunk
    row["pose_rule"] = not NO_CLEAR
    return row


def stats(rows):
    """B's criteria (3.358.B, written before measuring) over one arm's rows."""
    ok = [r for r in rows if not r.get("error")]
    met = [w for r in ok for w, m in zip(r["worst_m"], r["met_s"]) if m is not None]
    shares = [r["turn_share"] for r in ok if r["turn_share"] is not None]
    contacts = sum(r["low_contacts"] + r["other_contacts"] for r in ok)
    out = {
        "n": len(rows), "errors": len(rows) - len(ok),
        "found": sorted(r["k"] for r in ok if r["outcome"] == "found"),
        "dumbbell_hazards": [r.get("dumbbell_hazards") for r in ok],
        "e2_met": len(met), "e2_within": sum(w <= 0.15 for w in met),
        "e2_worst_m": max(met, default=None),
        "refused": sum(r["hazard_moves_refused"] or 0 for r in ok),
        "contacts": contacts,
        "turn_share_median": round(statistics.median(shares), 3) if shares else None,
        "turn_missions_under": sum(v < 0.30 for v in shares),
        "end_m_median": round(statistics.median(r["end_target_m"] for r in ok), 4) if ok else None,
    }
    full = not out["errors"] and len(rows) == 10
    verdict = {
        "A1": full and contacts == 0,       # every contact on the course is with a low thing here
        "A2": full and out["end_m_median"] <= 0.5,
        "E1": full and all(n is not None and n <= 6 for n in out["dumbbell_hazards"]),
        "E2": full and bool(met) and out["e2_within"] == len(met),
        "B2": full and out["refused"] <= 36,
        "E3": full and len(out["found"]) >= 9,
        "E4": full and contacts == 0,
        "E5": full and len(shares) == 10 and out["turn_missions_under"] == 10,
    }
    return out, verdict


def main(argv):
    if argv[:1] == ["judge"]:
        arm = argv[1]
        rows = [json.loads(line) for line in (RESULTS / f"{arm}.jsonl").open() if line.strip()]
        st, verdict = stats(rows)
        print(json.dumps({"stats": st, "verdict": verdict}, indent=1))
        return
    sw = sweep()
    arm = argv[0]
    ks = [int(k) for k in argv[1:]] or list(range(sw.STARTS))
    tasks = [t for t in sw.tasks(arm) if t[1] in ks]
    with Pool(WORKERS, maxtasksperchild=1) as pool:
        rows = sorted(pool.map(run, tasks), key=lambda r: r["k"])
    for r in rows:
        print(r["k"], r.get("outcome"), "dumbbell hazards", r.get("dumbbell_hazards"),
              "worst", r.get("worst_m"), "turns", r.get("turn_share"),
              "refused", r.get("hazard_moves_refused"),
              "contacts", r.get("low_contacts"), r.get("other_contacts"),
              "end", r.get("end_target_m"), r.get("error") or "", file=sys.stderr, flush=True)
    if len(rows) == sw.STARTS:
        RESULTS.mkdir(exist_ok=True)
        path = RESULTS / f"{arm}{'-no-clear' if NO_CLEAR else ''}.jsonl"
        with path.open("w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        print(path, file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
