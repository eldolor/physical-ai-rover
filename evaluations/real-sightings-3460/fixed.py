"""3.460.C: the check after the rounding fix. Not a counted run.

The 360 first finds of this arm on the tuning seeds again, on the fixed code.
Simulator, no detector: a stand-in's errors. What must hold, and what is only
printed, was written in the section file before the fix.

    python evaluations/real-sightings-3460/fixed.py run OUT.jsonl --seed 4620
    python evaluations/real-sightings-3460/fixed.py compare fixed-4620.jsonl
"""
import json
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import finds  # noqa: E402

SEEDS = (4620, 4621)
CODE = ("brain", "control", "sim", "robot", "world", "config", "bodies", "tests",
        "tools/plan_section.py", "evaluations/real-sightings-3460/*.py")


def commit():
    """The commit the finds run on; refused when the code they use differs from it."""
    def git(*a):
        return subprocess.run(("git", "-C", str(finds.ROOT), *a), check=True, capture_output=True, text=True).stdout
    changed = git("status", "--porcelain", "--", *CODE)
    if changed:
        raise SystemExit(f"uncommitted code, so no commit names it:\n{changed}")
    return git("rev-parse", "HEAD").strip()


def key(r):
    return r["house"], r["k"]


def one(args):
    import logging
    from control.inventory_store import InventoryStore
    logging.disable(logging.WARNING)
    house, k, seed = args
    with tempfile.TemporaryDirectory() as tmp:
        return finds.find(house, k, seed, "sight", finds.first_start(k), InventoryStore(tmp))[0]


def numbers(rows):
    """Bars 2, 3, 11 and 12 over first finds alone."""
    tally = sum((Counter(r["tally"]) for r in rows), Counter())
    add = lambda f: sum(r[f] for r in rows)                                             # noqa: E731
    lost = finds._lost(rows)["frames"]
    return {"finds": len(rows),
            "bar2_lowered_not_asked": tally["own_lowered_not_asked"] + tally["shadow_lowered_not_asked"],
            "bar2_lowered_asked": [tally["own_lowered_asked"], tally["shadow_lowered_asked"]],
            "bar3_recorded_a_miss": tally["no_answer_changed"], "bar3_frames": tally["no_answer_frames"],
            "bar11": [add("reported_right"), add("reported")], "bar12": [add("things_held"), add("things_sighted")],
            "detections": lost["detected"], "detections_moving": lost["detected"] - lost["seen"]
            - sum(lost[w] for w in lost if w not in ("detected", "seen", "moving")),
            "frames_moving": sum(r["sight_frames"].get("moving", 0) for r in rows)}


def compare(rows):
    """`rows` against the stored first finds of their seed."""
    if len({r["seed"] for r in rows}) != 1:
        raise SystemExit("not the rows of one seed")
    seed, code = rows[0]["seed"], {r["code"] for r in rows}
    old = [r for r in map(json.loads, (HERE / f"finds-{seed}.jsonl").read_text().splitlines())
           if r["arm"] == "sight" and r["find"] == "first"]
    was = {key(r): r for r in old}
    if {(r["arm"], r["find"], r["low"]) for r in rows} != {("sight", "first", "on")} or len(code) != 1:
        raise SystemExit("not this arm's first finds from one commit")
    if seed not in SEEDS or len(rows) != len(was) or {key(r) for r in rows} != set(was):
        raise SystemExit(f"{len(rows)} rows for seed {seed}: not its {len(was)} first finds, once each")
    now = numbers(rows)
    right, reported = now["bar11"]
    return {"note": "simulator, no detector; a check after the rounding fix, not a counted run",
            "seed": seed, "code": rows[0]["code"],
            "before": numbers(old), "after": now,
            "holds": {"bar2": now["bar2_lowered_not_asked"] == 0 and now["bar2_lowered_asked"][1] > 0,
                      "bar3": now["bar3_recorded_a_miss"] == 0 and now["bar3_frames"] > 0,
                      "bar11": reported > 0 and right >= 0.95 * reported},
            "changed": {f: sum(r[f] != was[key(r)][f] for r in rows) for f in ("path", "outcome")},
            "held": {"gained": sum(r["things_held"] > was[key(r)]["things_held"] for r in rows),
                     "lost": sum(r["things_held"] < was[key(r)]["things_held"] for r in rows)}}


def main(argv):
    if argv[:1] == ["compare"] and len(argv) == 2:
        got = compare([json.loads(x) for x in Path(argv[1]).read_text().splitlines()])
        print(json.dumps(got, indent=1))
        missed = [bar for bar, held in got["holds"].items() if not held]
        if missed:
            raise SystemExit(f"MISSED on seed {got['seed']}: {', '.join(missed)}")
        return
    if argv[:1] != ["run"] or len(argv) != 4 or argv[2] != "--seed" or int(argv[3]) not in SEEDS:
        raise SystemExit(__doc__)
    code = commit()
    jobs = [(h, k, int(argv[3])) for k in range(finds.FINDS) for h in finds.HOUSES]
    with ProcessPoolExecutor() as ex, Path(argv[1]).open("x") as f:
        for row in ex.map(one, jobs):
            f.write(json.dumps({**row, "code": code}) + "\n")
            f.flush()
    print(len(jobs), "rows")


if __name__ == "__main__":
    main(sys.argv[1:])
