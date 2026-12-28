# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bars 9 and 10: 3.418's trips home from a nook and `tests/dock_sweep.py`'s
find missions, through `MissionRunner`, at a 5 cm stop.

    python evaluations/slowed-line-3447/trips.py run <dev|fix> <nook|find> <seed> <out.jsonl> [n] [workers]
    python evaluations/slowed-line-3447/trips.py report <nook|find> <seed> <dev.jsonl> <fix.jsonl>

nav2's stand-in drives through the veto. Here its posts land as 3.24's chain
model says (sent every 50 ms, 40 to 150 ms late, one in ten at 300, in
order), and a period in which none lands re-vets the standing command, as
the robot server's wheel loop does. A post carries the twist worked out in the period it
lands in: the timing is the chain's, the lateness of the content is not
modeled, on either arm. The veto run is the server's (3.260.D).

`n`: nooks (80 counted), or starts a house (184 counted; `scaled_house` has
112). Each find start has two post timings; a timing's seed is its start's,
the same on both arms. One arm a process, one file an arm.
"""
import math
import random
import sys
from collections import deque

import common
from common import acting, verdict

STOP_CM = 5.0
FIND_HOUSES = {"scaled_house": 112, "home_first_floor": 184, "complex_house": 184}
FULL = {"nook": 80, "find": 184}
COUNTED = {"nook": 240, "find": 960}        # pairs
LIMIT_S = 200.0
RUN = {}                                    # the live run's timing, counts and body


class Posts:
    """When nav2's posts land: 3.24's chain, period by period."""

    def __init__(self, seed):
        from tests import ros_verb_sweep as rv
        self.rng, self.rv, self.now, self.due = random.Random(seed), rv, 0.0, deque()
        self.last = 0.0

    def landed(self) -> bool:
        rv = self.rv
        late = rv.SPIKE_S if self.rng.random() < rv.SPIKE_P else self.rng.uniform(*rv.DELAY_S)
        self.last = max(self.now + late, self.last)
        self.due.append(self.last)
        self.now += rv.LOOP_S
        hit = False
        while self.due and self.due[0] <= self.now + 1e-9:
            self.due.popleft()
            hit = True
        return hit


def _nav_class(real_class):
    """nav2's stand-in with the chain's timing in front of its vet."""
    def make():
        class ChainNav(real_class()):
            def __init__(self, robot):
                super().__init__(robot)
                self.veto_rule = "3.260.D"
                self.safety.min_distance_cm = STOP_CM
                self._vet = self.safety.vet_wheel_velocity
                self.safety.vet_wheel_velocity = self._period
                RUN["nav"] = self

            def _loop(self, left, right):
                """The wheel loop's tick on the speeds that stand."""
                if not (left or right):
                    self.safety.forget_cap_bar()
                    return 0.0, 0.0, None
                w = self.robot.get_wheel_state()
                RUN["ticks"] += 1
                RUN["act"] += acting(self.safety, (left + right) / 2 * w["wheel_radius_m"])
                return self._vet(left, right, revet=True)

            def _period(self, left, right):
                if not RUN["posts"].landed():
                    RUN["no_post"] += 1
                    w = self.robot.get_wheel_state()
                    return self._loop(w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"])
                left, right, why = self._vet(left, right)
                left, right, again = self._loop(left, right)
                return left, right, why or again
        return ChainNav
    return make


def one(job):
    from tests import dock_sweep as ds
    from tests import footprint_sweep as fs
    RUN.update(posts=Posts(job["timing"]), act=0, ticks=0, no_post=0, nav=None)
    if not hasattr(ds, "_real_nav"):
        ds._real_nav = ds.inflated_nav_class
        ds.inflated_nav_class = _nav_class(ds._real_nav)
        ds.LIMIT_S = LIMIT_S
    if job["kind"] == "nook":
        from tests import wedged_bar_sweep as wb
        wb.SEEDS = job["offsets"]
        row = wb.nook_trip(("fix", job["nook"], job["depth"], "short", (tuple(job["cell"]), tuple(job["dir"]))))
    else:
        row = ds.run_one(("3447", job["house"], tuple(job["start"]), "find"))
    grid = RUN["nav"].grid
    at = {"x": round(grid.x, 3), "y": round(grid.y, 3), "deg": round(math.degrees(grid.theta) % 360, 1),
          "ahead_cm": round(fs.truth(grid, 1)[0], 1), "astern_cm": round(fs.truth(grid, -1)[0], 1),
          "from_dock_m": row["err_m"]}
    return {**job, "row": row, "end": at,
            "act": RUN["act"], "ticks": RUN["ticks"], "no_post": RUN["no_post"]}


def jobs(kind, seed, n):
    if kind == "nook":
        from tests.tight_home_sweep import nooks
        return [dict(key=f"nook/{i}/{depth}", kind="nook", nook=i, depth=depth, cell=c, dir=d,
                     offsets=f"3447-{seed}", timing=f"3447-nook-{seed}-{i}-{depth}")
                for i, (c, d) in enumerate(nooks(n)) for depth in range(3)]
    from tests.dock_sweep import spread_starts
    # The houses in turn, so that a sweep cut short holds some of each.
    by = {h: [dict(key=f"find/{h}/{i}/{t}", kind="find", house=h, start=s, timing=f"3447-find-{seed}-{h}-{i}-{t}")
              for i, s in enumerate(spread_starts(h, min(n, most), f"3447-{seed}")) for t in "ab"]
          for h, most in FIND_HOUSES.items()}
    return [by[h][i] for i in range(max(map(len, by.values()))) for h in by if i < len(by[h])]


def _pairs(what, dev, fix, good):
    """(good on dev only, good on the fix only), as keys."""
    a = {r["key"] for r in dev if good(r)}
    b = {r["key"] for r in fix if good(r)}
    print(f"{what}: dev {len(a)}, fix {len(b)}, of {len(dev)}; dev only {len(a - b)}, fix only {len(b - a)}")
    return a - b, b - a


def report(kind, seed, dev, fix):
    if [r["key"] for r in sorted(dev, key=lambda r: r["key"])] != [r["key"] for r in sorted(fix, key=lambda r: r["key"])]:
        raise SystemExit("the two files do not hold the same runs")
    common.whole(dev, len(dev))
    if seed == common.COUNTED_SEED:
        common.whole(dev, COUNTED[kind])
    act, ticks, none = (sum(r[k] for r in fix) for k in ("act", "ticks", "no_post"))
    full = len(dev) == COUNTED[kind]
    common.size(seed, full)
    print(f"{len(dev)} pairs ({'the counted size' if full else 'a trial'}); the memory acted on {act} of {ticks} "
          f"moving ticks, in {sum(r['act'] > 0 for r in fix)} runs; periods with no post {none}")
    docked = lambda r: r["row"]["return"] == "docked"            # noqa: E731
    lost, won = _pairs("docked", dev, fix, docked)
    end = {r["key"]: r for r in fix}
    for k in sorted(lost):
        print("  lost trip", k, end[k]["row"]["return"], end[k]["row"].get("return_reason") or end[k]["row"].get("reason"),
              end[k]["end"])
    if kind == "nook":
        return verdict(9, "docked", len(lost) - len(won) <= 4, f"net {len(lost) - len(won)} fewer, at most 4 of 240")
    a, b = _pairs("found", dev, fix, lambda r: r["row"]["outcome"] == "found")
    c, d = _pairs("not stuck", dev, fix,
                  lambda r: not (r["row"]["outcome"] == "blocked" or r["row"]["return"] == "failed"))
    for name, rows in (("dev", dev), ("fix", fix)):
        by = {r["key"]: (r["row"]["outcome"], r["row"]["return"]) for r in rows}
        starts = {k[:-2] for k in by}
        print(f"{name}: the two timings of a start agree (outcome and trip) in "
              f"{sum(by.get(s + '/a') == by.get(s + '/b') for s in starts)} of {len(starts)}")
    # Under the least count no line of the bar is met.
    thin = full and act < 2000
    under = f"; UNDER ITS LEAST COUNT: {act} acting ticks of 2,000" if thin else ""
    ok = [verdict(10, "found", len(a) - len(b) <= 14 and not thin, f"net {len(a) - len(b)} fewer, at most 14 of 960{under}"),
          verdict(10, "ended stuck", len(c) - len(d) <= 14 and not thin, f"net {len(c) - len(d)} more, at most 14 of 960{under}")]
    if full:
        ok.append(verdict(10, "least count", not thin, f"{act} acting ticks, least 2,000 of 960"))
    return all(ok)


if __name__ == "__main__":
    if sys.argv[1] == "run":
        _, _, arm, kind, seed, path = sys.argv[:6]
        n = int(sys.argv[6]) if len(sys.argv) > 6 else FULL[kind]
        common.check_arms(int(seed))
        common.size(int(seed), n == FULL[kind])
        common.install(arm)
        rows = common.sweep(path, int(seed), jobs(kind, seed, n), one, int(sys.argv[7]) if len(sys.argv) > 7 else 4,
                            arm=f"{arm} {kind}")
        print(arm, kind, len(rows), "rows")
    else:
        kind, seed = sys.argv[2], int(sys.argv[3])
        sys.exit(not report(kind, seed, *(common.read_rows(p, seed, f"{arm} {kind}")
                                          for arm, p in zip(("dev", "fix"), sys.argv[4:6]))))
