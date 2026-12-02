# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-latency-3272/sweep_b2.py

3.272.B, bar B2 (written before building): the simulator's arrival outcomes
unchanged on a pinned sweep -- found rate within 1 of 20, and 0 wrong
confirmations against the geometry -- before and after the fix, on the same
pinned pairs.

The harness is 3.143's ladder arm A1 (`evaluations/soak-find-3143/ladder.py`):
policy tiered, `tier_search: explore`, the tiered policy built by the brain
server's own `_tiered_vision_fn` from `config/robot.yaml`, a local tier
answering from the simulator's ground truth, 3.98's geometry at arrival, and
the $0 stand-in for every cloud question (nothing is paid). Two changes:

* frames carry the robot's `metadata.seq`, as the Rover's camera stream
  stamps them (`robot/camera_stream.py`): without it an arrival cannot know
  its frame's sighting (the fix's first half);
* arm `paced`: the fake VE takes time, in proportion to the board's at a
  20 ms tick (the board's 250 ms, /12.5): 42 ms to its decision (3.272.A's
  sighting p50 529 ms), +96 ms reading on to a yes's box (1.20 s), and the
  runner's tick is held to 20 ms; so a sighting can be out when the arrival
  asks, as on the board. Arm `instant` is A1's VE (no time). The paced
  arm's `verdict_s` is information only: scaled, not the board's.

A wrong confirmation is a decided arrival verdict `confirmed: true` on a
frame whose geometry (`brain/arrival.py` `geometry_identity`) says the
nearest centred object is not the target.

    python evaluations/vlm-latency-3272/sweep_b2.py ARM LABEL [out.json]

ARM is `instant` or `paced`. The "before" run imports the base commit's code:
SWEEP_ROOT=<a checkout of it> (default: this tree).
"""

import json
import logging
import os
import statistics
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("SWEEP_ROOT") or HERE.parents[1]).resolve()
sys.path.insert(0, str(ROOT))

from brain.arrival import geometry_identity  # noqa: E402
from control import brain_server  # noqa: E402
from control.brain_config import load_brain_config  # noqa: E402
from control.mission_runner import FOUND, MissionRunner  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from sim.mock_world import MockWorld  # noqa: E402
from tests.test_explore import FakeNav  # noqa: E402

# Pinned (3.272.B, before building): the slow house's eight (3.272.A: every
# slow verdict of runs 3-4 was in procthor:val:0), procthor:val:2's eight
# and home_first_floor's first four, from 3.135.C's soak list.
PAIRS = ([("procthor:val:0", t) for t in ("red backpack", "plunger", "dog bed", "box",
                                          "house plant", "garbage can", "sofa", "chair")]
         + [("procthor:val:2", t) for t in ("red backpack", "basketball", "plunger",
                                            "laundry hamper", "dog bed", "house plant",
                                            "garbage can", "sofa")]
         + [("home_first_floor", t) for t in ("red backpack", "sofa", "chair",
                                              "dining table")])
MAX_STEPS = 200          # tests/procthor_sweep.py's caps, as the ladder
TICK_CAP = 5000
ARMS = ("instant", "paced")
TICK_S = 0.020           # the board's 0.25 s tick, /12.5
DECIDE_S = 0.042         # 529 ms /12.5
READ_ON_S = 0.096        # 1.20 s /12.5


class StandinCloud:
    """The $0 stand-in: every question "not visible, RIGHT"; counted."""

    def __init__(self):
        self.calls = 0

    def __call__(self, frame):
        self.calls += 1
        return {"obstacles_ahead": [], "free_space": "clear", "doorway_visible": False,
                "important_objects": [], "safest_direction": "RIGHT",
                "_navigate": {"reasoning": "stand-in", "target_visible": False}}


class TruthLocal:
    """The ladder's A1 local tier: yes (with the target's box when asked)
    when the frame's ground truth holds the target, no otherwise. `paced`:
    VE's time, scaled (module docstring)."""

    HFOV_DEG = 60.0

    def __init__(self, target, paced):
        self.needle = target.strip().lower()
        self.paced = paced
        self.calls = {"box": 0, "no_box": 0}
        self._lock = threading.Lock()     # the worker's and the confirm's threads

    def ask(self, frame, box=False):
        with self._lock:
            self.calls["box" if box else "no_box"] += 1
        seen = [d for d in frame.get("detections") or []
                if self.needle in str(d.get("label", "")).lower()
                and isinstance(d.get("bearing_deg"), (int, float))]
        if self.paced:
            time.sleep(DECIDE_S + (READ_ON_S if (seen and box) else 0.0))
        if not seen:
            return {"status": "answered", "score": 0.0}
        near = min(seen, key=lambda d: d.get("distance_m") or float("inf"))
        x = min(max(0.5 + near["bearing_deg"] / self.HFOV_DEG, 0.05), 0.95)
        got = {"status": "answered", "score": 1.0}
        if box:
            got["box_frac"] = [x - 0.05, 0.4, x + 0.05, 0.6]
        return got

    __call__ = ask

    def direction(self, frame):
        return {"status": "unsupported", "score": None, "reason": "stub"}

    def close(self):
        pass


class SimRobot(MockRobot):
    """The ladder's SimRobot (`metadata.source` "sim"), its frames numbered."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._seq = 0

    def get_camera_frame(self):
        frame = super().get_camera_frame()
        self._seq += 1
        frame["metadata"] = {**(frame.get("metadata") or {"source": "sim"}), "seq": self._seq}
        return frame


def _watch(tier, target, log):
    """Record every arrival verdict with its frame's geometry."""
    for name in ("confirm_local", "confirm_cloud"):
        fn = getattr(tier, name)

        def wrapped(frame, *a, _fn=fn, _name=name, **kw):
            v = _fn(frame, *a, **kw)
            if isinstance(v, dict):
                log.append({"via": _name, "seq": (frame.get("metadata") or {}).get("seq"),
                            "confirmed": v.get("confirmed"), "undecided": bool(v.get("undecided")),
                            "tier": v.get("tier"), "reused": bool(v.get("local_reused")),
                            "geometry": geometry_identity(frame, target)})
            return v
        setattr(tier, name, wrapped)


def run(arm, house, target):
    paced = arm == "paced"
    grid = build_world(house)
    robot = SimRobot(grid, render=False)
    nav = FakeNav(robot)
    config = load_brain_config()
    config.update(tier_search="explore", sim_arrival_confirm="geometry",
                  tier_local_vlm_url="stub://truth")
    local = TruthLocal(target, paced)
    brain_server._local_identity_fn = lambda tg, *a, **k: local
    cloud, confirm = StandinCloud(), StandinCloud()
    tier = brain_server._tiered_vision_fn(target, cloud, config, simulated=True,
                                          confirm_vision_fn=confirm, local_secret=None)
    log = []
    _watch(tier, target, log)
    runner = MissionRunner(robot, policy="tiered", vision_fn=tier, tier_search="explore",
                           explore_goal_policy="rule", target_object=target, navigator=nav,
                           world=MockWorld(grid), max_steps=MAX_STEPS,
                           clock=lambda: grid.sim_time, idle=robot.pass_time,
                           vision_timeout_s=config["vision_timeout_s"],
                           arrival_confirm_timeout_s=config["arrival_confirm_timeout_s"],
                           max_vision_failures=config["max_vision_failures"])
    row = {"arm": arm, "house": house, "target": target}
    try:
        runner.start()
        ticks = 0
        while True:
            t0 = time.monotonic()
            if not runner.tick() or ticks >= TICK_CAP:
                break
            ticks += 1
            if paced:
                time.sleep(max(0.0, TICK_S - (time.monotonic() - t0)))
        s = runner.status()
        stats = (s.get("tier") or {}).get("stats") or {}
        decided = [v for v in log if not v["undecided"] and v["confirmed"] is not None]
        row.update(outcome=s["outcome"], ticks=ticks, steps=s.get("step"),
                   verdicts=s.get("arrival_verdicts") or [],
                   checks=log,
                   wrong=sum(1 for v in decided if v["confirmed"] is True
                             and v["geometry"] is False),
                   ve_calls=local.calls,
                   arrival_local_calls=stats.get("local_calls"),
                   reused=(stats.get("local") or {}).get("reused_sighting", 0),
                   sighting_no_box=(stats.get("local") or {}).get("sighting_no_box", 0),
                   cloud_calls=cloud.calls + confirm.calls)
    except Exception as e:  # noqa: BLE001 -- counted, as the ladder counts them
        row.update(outcome="exception", error=f"{type(e).__name__}: {e}")
    finally:
        close = getattr(tier, "close", None)
        if callable(close):
            close()
    return row


def main(argv):
    arm, label = argv[0], argv[1]
    if arm not in ARMS:
        raise SystemExit(f"arm must be one of {ARMS}")
    out = Path(argv[2]) if len(argv) > 2 else HERE / "sweep" / f"b2-{arm}-{label}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.WARNING)
    t, rows = time.time(), []
    for house, target in PAIRS:
        rows.append(run(arm, house, target))
        r = rows[-1]
        print(json.dumps({k: r.get(k) for k in ("house", "target", "outcome", "ticks", "wrong",
                                                "reused", "sighting_no_box",
                                                "arrival_local_calls")}), flush=True)
    vs = [v["verdict_s"] for r in rows for v in r.get("verdicts") or []
          if isinstance(v.get("verdict_s"), (int, float))]
    summary = {"arm": arm, "label": label, "root": str(ROOT), "pairs": len(rows),
               "found": sum(r["outcome"] == FOUND for r in rows),
               "wrong_confirmations": sum(r.get("wrong", 0) for r in rows),
               "exceptions": sum(r["outcome"] == "exception" for r in rows),
               "misses": [(r["house"], r["target"], r["outcome"]) for r in rows
                          if r["outcome"] != FOUND],
               "reused": sum(r.get("reused", 0) for r in rows),
               "sighting_no_box": sum(r.get("sighting_no_box", 0) for r in rows),
               "arrival_local_calls": sum(r.get("arrival_local_calls") or 0 for r in rows),
               "cloud_calls": sum(r.get("cloud_calls", 0) for r in rows),
               "verdict_s_p50": round(statistics.median(vs), 3) if vs else None,
               "verdict_s_p90": (round(sorted(vs)[max(0, -(-9 * len(vs) // 10) - 1)], 3)
                                 if vs else None),
               "verdicts": len(vs),
               "wall_s": round(time.time() - t)}
    out.write_text(json.dumps({**summary, "rows": rows}, indent=1) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main(sys.argv[1:])
