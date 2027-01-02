"""3.460.C after seed 4630: why a sighted target stays a candidate.

The candidate-only first finds of the tuning seeds again, with a log beside
them. Simulator, no detector: a stand-in's errors. The causes and their order
are in the section file, written before the run. Nothing here is judged.

    python evaluations/real-sightings-3460/why_candidate.py OUT.jsonl
"""
import json
import math
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import finds  # noqa: E402

SEEDS = (4620, 4621)
ORDER = ("placed_wrong", "was_reported", "missed_down", "split", "range_refused", "moving", "dropped",
         "not_detected", "one_view")


def stored():
    """The candidate-only first finds, as `finds._lost` counts them."""
    rows = [json.loads(x) for s in SEEDS for x in (HERE / f"finds-{s}.jsonl").read_text().splitlines()]
    return [r for r in rows if r["arm"] == "sight" and r["find"] == "first"
            and finds._lost([r])["finds"].get("only_a_candidate")]


def other_view(a, b):
    from brain import inventory as inv
    return (math.dist(a[:2], b[:2]) >= inv.NEW_VIEW_M
            or abs(finds._wrap(a[2] - b[2])) >= inv.NEW_VIEW_DEG)


def causes(log, ends, top):
    """Every cause that fits. `log`: one dict a perceived frame, `at` its view,
    `said` the stand-in's draw, `in_view`, `why` what the join counted it as,
    `ranged`, `hit` the ids of the landmarks that counted a look in it.
    `ends`: the target's landmarks at the end. `top`: the highest belief a right
    one ever had."""
    from brain import inventory as inv
    fits = []
    right = [e for e in ends if e["right"]]
    if not right:
        fits.append("placed_wrong")
    if top >= inv.REPORT_BELIEF:
        fits.append("was_reported")
    if any(e["hits"] >= 2 for e in right):
        fits.append("missed_down")
    hits = [f["at"] for f in log if f["hit"]]
    if len(ends) > 1 and any(other_view(a, b) for a in hits for b in hits):
        fits.append("split")
    far = [f for f in log if f["in_view"] and hits and all(other_view(h, f["at"]) for h in hits)]
    if any(f["why"] == "seen" and not f["ranged"] for f in far):
        fits.append("range_refused")
    if any(f["said"] == "detected" and f["why"] == "moving" for f in far):
        fits.append("moving")
    if any(f["said"] == "detected" and f["why"] not in ("seen", "moving") for f in far):
        fits.append("dropped")
    if any(f["said"] != "detected" for f in far):
        fits.append("not_detected")
    if hits and not far:
        fits.append("one_view")
    return sorted(fits, key=ORDER.index)


def one(want):
    import logging
    from brain import inventory as inv
    from control.inventory_store import InventoryStore
    from control.mission_runner import MissionRunner
    logging.disable(logging.WARNING)
    log, at, held = [], {}, {"top": 0.0}
    made, join = finds.StandIn.__init__, MissionRunner._join_sight
    perceive = finds.StandIn.perceive

    def spots(eye):
        return [((c[0] + .5) * finds.CELL_M, (c[1] + .5) * finds.CELL_M)
                for c, n in eye.grid.objects.items() if n == eye.target]

    def right(eye, lm):
        return min(math.dist((lm.x, lm.y), s) for s in spots(eye)) <= inv.MERGE_M

    def init(self, robot, grid, target, rng):
        made(self, robot, grid, target, rng)
        held["eye"], frame = self, robot.get_camera_frame

        def noted():
            f = frame()
            at[self.n] = (grid.x * finds.CELL_M, grid.y * finds.CELL_M, math.degrees(grid.theta))
            return f
        robot.get_camera_frame = noted

    def looked(self, frame):
        before, n = Counter(self.counts), frame["metadata"]["standin"]
        entry = {"n": n, "t": round(self.grid.sim_time, 2), "at": [round(v, 3) for v in at[n]], "why": None,
                 "ranged": False, "hit": [],
                 "in_view": any(d["label"] == self.target for d in self.full(frame)["detections"])}
        log.append(entry)
        try:
            return perceive(self, frame)
        finally:
            entry["said"] = next(iter(Counter(self.counts) - before), None)

    def joined(self, capture, frame, scene):
        own = self.inventory
        held["own"] = own
        frames, unplaced = Counter(self.sight_frames), own.unplaced
        looks = {lm.id: len(lm._looks) for lm in own.landmarks}
        join(self, capture, frame, scene)
        entry = log[-1]
        if entry["n"] != frame["metadata"]["standin"]:
            raise AssertionError("the log is one frame behind")
        entry["why"] = next(iter(Counter(self.sight_frames) - frames), None)
        entry["ranged"] = entry["why"] == "seen" and own.unplaced == unplaced
        entry["hit"] = [lm.id for lm in own.landmarks if len(lm._looks) > looks.get(lm.id, 0)]
        held["top"] = max([held["top"]] + [lm.belief for lm in own.landmarks if right(held["eye"], lm)])

    finds.StandIn.__init__, finds.StandIn.perceive, MissionRunner._join_sight = init, looked, joined
    try:
        with tempfile.TemporaryDirectory() as tmp:
            row, _ = finds.find(want["house"], want["k"], want["seed"], "sight",
                                finds.first_start(want["k"]), InventoryStore(tmp))
    finally:
        finds.StandIn.__init__, finds.StandIn.perceive, MissionRunner._join_sight = made, perceive, join
    eye = held["eye"]
    ends = [{"belief": round(lm.belief, 3), "hits": lm.hits, "misses": lm.misses, "right": right(eye, lm),
             "off_m": round(min(math.dist((lm.x, lm.y), s) for s in spots(eye)), 2)} for lm in held["own"].landmarks]
    fits = causes(log, ends, held["top"])
    return {**{k: want[k] for k in ("house", "k", "seed", "target")}, "outcome": row["outcome"],
            "cause": fits[0] if fits else "other", "fits": fits,
            "changed": sorted(k for k, v in want.items() if row[k] != v),
            "top": round(held["top"], 3), "ends": ends,
            "log": [f for f in log if f["in_view"] or f["hit"]]}


def main(argv):
    if len(argv) != 1:
        raise SystemExit(__doc__)
    with ProcessPoolExecutor() as ex, Path(argv[0]).open("x") as f:
        rows = []
        for r in ex.map(one, stored()):
            rows.append(r)
            f.write(json.dumps(r) + "\n")
            f.flush()
    last = {"s", "off_m"}                   # the last moments go by the wall clock (the section, 4620 run again)
    print(len(rows), "finds;", sum(not r["changed"] for r in rows), "end as stored;",
          sum(0 < len(r["changed"]) and set(r["changed"]) <= last for r in rows), "differ in the end time or place only;",
          [(r["seed"], r["house"], r["k"], r["changed"]) for r in rows if set(r["changed"]) - last], "differ in more")
    for by in ("cause", "fits"):
        table = Counter((c, r["seed"], r["house"]) for r in rows for c in ([r[by]] if by == "cause" else r[by]))
        print(by, json.dumps({c: {"all": sum(n for (x, *_), n in table.items() if x == c),
                                  **{f"{s} {h}": n for (x, s, h), n in sorted(table.items()) if x == c}}
                              for c in (*ORDER, "other")}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
