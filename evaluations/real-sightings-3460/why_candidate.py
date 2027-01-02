"""3.460.C after seed 4630: why a sighted target stays a candidate.

The candidate-only first finds of the tuning seeds again, with a log beside
them. Simulator, no detector: a stand-in's errors. The causes and their order
are in the section file, written before the run. Nothing here is judged.
`why-candidate.jsonl`, and the 40 detections lost to rounding, come from the
code before the fix at ac9b028db: run now, the default mode gives other logs.

    python evaluations/real-sightings-3460/why_candidate.py OUT.jsonl
    python evaluations/real-sightings-3460/why_candidate.py OUT.jsonl --fixed   # the three rows of the check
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


def after_the_fix():
    """The finds of `fixed-4621.jsonl` with a wrong report, or with a thing
    sighted that the stored row had not sighted and that is not held."""
    def first(name):
        rows = [json.loads(x) for x in (HERE / name).read_text().splitlines()]
        return {(r["house"], r["k"]): r for r in rows if r["arm"] == "sight" and r["find"] == "first"}
    was = first("finds-4621.jsonl")
    return [{f: v for f, v in r.items() if f != "code"} for at, r in first("fixed-4621.jsonl").items()
            if r["reported"] > r["reported_right"]
            or r["things_sighted"] > max(was[at]["things_sighted"], r["things_held"])]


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
    if any(other_view(a["at"], b["at"]) and set(a["hit"]).isdisjoint(b["hit"])
           for a in log if a["hit"] for b in log if b["hit"]) and len(ends) > 1:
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


ROUNDING = 1e-6


def over_by_rounding(rows):
    """C10 point 4 keeps a frame at no more than 0.20 m and 5 degrees. Of the
    detections dropped as `moving`: those over neither limit but for the
    rounding of a float, and the finds that lost one from another view so."""
    from control.mission_runner import SIGHT_MOVED_M, SIGHT_TURNED_DEG
    dropped = [(n, f, f["motion"]) for n, r in enumerate(rows) for f in r["log"]
               if f["said"] == "detected" and f["why"] == "moving"]
    no_read = [d for d in dropped if d[2]["since_s"] is None or d[2]["since_s"] < 0.5]
    rest = [(n, f, m["drove"] - SIGHT_MOVED_M, m["turned"] + m["panned"] - SIGHT_TURNED_DEG)
            for n, f, m in dropped if (n, f, m) not in no_read]
    only = [d for d in rest if 0 < max(d[2:]) <= ROUNDING]
    other = {n for n, f, *_ in only if all(other_view(h["at"], f["at"]) for h in rows[n]["log"] if h["hit"])}
    above = [max(d[2:]) for d in rest if max(d[2:]) > ROUNDING]
    return {"detections_dropped": len(dropped), "no_read_old_enough": len(no_read),
            "by_rounding": len(only), "by_the_drive": sum(d[2] > 0 for d in only),
            "by_the_turn": sum(d[3] > 0 for d in only),
            "largest_excess": max((max(d[2:]) for d in only), default=None),
            "smallest_real_excess": min(above, default=None), "finds_that_lost_another_view": len(other)}


def why_no_range(det, returns, bearing, camera, edge_gap_m):
    """Which row of B's range table this sighting fell in, and its numbers."""
    from brain import inventory as inv
    lidar = inv.range_at(returns, bearing)
    near, floor, cut = inv._floor_casts(det, camera)
    edge = (lidar is not None and lidar <= inv.MAX_RANGE_M and edge_gap_m is not None
            and inv.straddles_edge(returns, bearing, edge_gap_m))
    nums = {"lidar": lidar and round(lidar, 2), "floor": floor and round(floor, 2), "cut": cut}
    if near is not None:
        row = "near"
    elif lidar is None:
        row = "no_return_and_" + ("cut" if cut else "no_cue" if floor is None else "floor_past_reach")
    elif edge:
        row = "edge"
    elif floor is None:
        row = "no_cue"
    elif cut:
        row = "cut_lidar_past_it" if lidar - floor > inv.FLOOR_PAST_M else "cut_lidar_short"
    elif abs(lidar - floor) > inv.FLOOR_PAST_M:
        row = "past_reach_lidar_" + ("farther" if lidar > floor else "nearer")
    else:
        row = "past_reach_agree"
    return {"row": row, **nums}


def one(want):
    import logging
    from brain import inventory as inv
    from control.inventory_store import InventoryStore
    from control.mission_runner import MissionRunner
    logging.disable(logging.WARNING)
    log, at, held = [], {}, {"top": 0.0}
    made, join = finds.StandIn.__init__, MissionRunner._join_sight
    perceive, range_of, moved = finds.StandIn.perceive, inv.Inventory._range_of, MissionRunner._moved_since

    def spots(eye):
        return [((c[0] + .5) * finds.CELL_M, (c[1] + .5) * finds.CELL_M)
                for c, n in eye.grid.objects.items() if n == eye.target]

    def right(eye, lm):
        return min(math.dist((lm.x, lm.y), s) for s in spots(eye)) <= inv.MERGE_M

    def init(self, robot, grid, target, rng):
        made(self, robot, grid, target, rng)
        held["eye"], frame, draw = self, robot.get_camera_frame, self.draw_box

        def drawn(bearing, range_m, *a):
            log[-1]["drew_m"] = round(range_m, 2)
            return draw(bearing, range_m, *a)
        self.draw_box = drawn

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

    def ranged(self, det, returns, bearing, camera):
        got = range_of(self, det, returns, bearing, camera)
        if self is held.get("own"):
            eye = held["eye"]
            held["range"] = {**why_no_range(det, returns, bearing, camera, self.edge_gap_m),
                             "used": got[0] and round(got[0], 2), "from": got[1],
                             "true": round(min(math.dist(at[log[-1]["n"]][:2], s) for s in spots(eye)), 2)}
        return got

    def motion(self, asked_at):
        """The reads `_moved_since` measured from, after it dropped the older ones."""
        said = moved(self, asked_at)
        reads = list(self._sight_odo)
        held["motion"] = {"moving": said, "since_s": round(asked_at - reads[0][0], 2) if reads else None,
                          "turned": sum(abs(finds._wrap(b[2] - a[2])) for a, b in zip(reads, reads[1:])),
                          "panned": sum(abs(b[3] - a[3]) for a, b in zip(reads, reads[1:])),
                          "drove": reads[-1][1] - reads[0][1] if reads else None}
        return said

    def joined(self, capture, frame, scene):
        own = self.inventory
        held["own"], held["range"] = own, None
        frames, unplaced = Counter(self.sight_frames), own.unplaced
        looks = {lm.id: len(lm._looks) for lm in own.landmarks}
        join(self, capture, frame, scene)
        entry = log[-1]
        if entry["n"] != frame["metadata"]["standin"]:
            raise AssertionError("the log is one frame behind")
        entry["why"] = next(iter(Counter(self.sight_frames) - frames), None)
        entry["ranged"] = entry["why"] == "seen" and own.unplaced == unplaced
        entry["hit"] = [lm.id for lm in own.landmarks if len(lm._looks) > looks.get(lm.id, 0)]
        entry["range"], entry["motion"] = held["range"], held.get("motion")
        entry["marks"] = [[lm.id, len(lm._looks), round(lm.score, 2), round(lm.x, 2), round(lm.y, 2)]
                          for lm in own.landmarks]
        held["top"] = max([held["top"]] + [lm.belief for lm in own.landmarks if right(held["eye"], lm)])

    finds.StandIn.__init__, finds.StandIn.perceive, MissionRunner._join_sight = init, looked, joined
    inv.Inventory._range_of, MissionRunner._moved_since = ranged, motion
    try:
        with tempfile.TemporaryDirectory() as tmp:
            row, _ = finds.find(want["house"], want["k"], want["seed"], "sight",
                                finds.first_start(want["k"]), InventoryStore(tmp))
    finally:
        finds.StandIn.__init__, finds.StandIn.perceive, MissionRunner._join_sight = made, perceive, join
        inv.Inventory._range_of, MissionRunner._moved_since = range_of, moved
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
    if not argv or argv[0].startswith("-") or argv[1:] not in ([], ["--fixed"]):
        raise SystemExit(__doc__)
    with ProcessPoolExecutor() as ex, Path(argv[0]).open("x") as f:
        rows = []
        for r in ex.map(one, after_the_fix() if argv[1:] else stored()):
            rows.append(r)
            f.write(json.dumps(r) + "\n")
            f.flush()
    print("rounding", json.dumps(over_by_rounding(rows)))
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
