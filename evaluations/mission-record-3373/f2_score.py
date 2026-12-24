# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.F, C4 again: score f2_live.py's records by the rules of `7b863aded`.

    python evaluations/mission-record-3373/f2_score.py --records <dir> \\
        --live <dir>/../f2-live.jsonl --out <directory for the counts>

Writes `f2-c4.json` (the rule as written), `f2-c4-strict.json`,
`f2-c4-old.json` (the same records with 3.373.L's `inputs` taken away: the old
stand-ins) and `f2-checks.json`: the verdict with the plan's own conditions,
the tiered finds with a yes and without, every step held and still different,
the no-peeking test, and the replay in a tree at each record's own revision.
Counts and the names of choices only: no place, no map.

`control/mission_replay.py` does the replay and the counting; nothing here
changes a rule. Records are read, never written.
"""

import argparse
import collections
import hashlib
import json
import logging
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from control import mission_replay as mr      # noqa: E402

SHIFT = (0.7, -0.6)             # past OWN_PLACE_M and GOAL_MATCH_M: another place
OTHER = {"LEFT": "RIGHT", "RIGHT": "LEFT", "FORWARD": "REVERSE"}
FINDS, SURVEYS = 20, 5


def rows(record: Path) -> list:
    return [json.loads(x) for x in
            (record / "trace.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def copy_with(record: Path, change, where: Path) -> Path:
    """The record with its trace rows changed, its other files by link."""
    out = where / record.name
    out.mkdir(parents=True)
    for p in record.iterdir():
        if p.name != "trace.jsonl":
            (out / p.name).symlink_to(p)
    got = rows(record)
    change(got)
    (out / "trace.jsonl").write_text("".join(json.dumps(r) + "\n" for r in got), encoding="utf-8")
    return out


def no_inputs(trace: list) -> None:
    for r in trace:
        r.pop("inputs", None)
        r.pop("inputs_after", None)


def lie(trace: list) -> None:
    """Every recorded choice changed. A goal moves in explore's event and in
    nav2's reply about it, by the same shift: the reply is an input, and it
    must still read as the mission's own goal."""
    sent = None                 # the mission's last goal as each tick began
    steps = [i for i, r in enumerate(trace) if r["kind"] == "step"]
    for i, j in zip(steps, steps[1:] + [len(trace)]):
        r = trace[i]
        r.update(action=OTHER.get(r["action"], "LEFT"), reasoning="changed")
        r["scene"] = {**(r.get("scene") or {}), "safest_direction": "REVERSE", "turn_deg": 17,
                      "_navigate": {"action": "REVERSE"}}
        for field in ("inputs", "inputs_after"):
            for g in (r.get(field) or {}).get("goal") or ():
                if (g and sent and g.get("x_m") is not None
                        and math.dist(sent, (g["x_m"], g["y_m"])) <= mr.OWN_PLACE_M):
                    g["x_m"] += SHIFT[0]
                    g["y_m"] += SHIFT[1]
        for e in (x["event"] for x in trace[i:j] if x["kind"] == "explore"):
            if e["event"] == "verb":
                e["action"] = OTHER.get(e["action"], "LEFT")
            if e.get("goal"):
                if e["event"] == "goal_sent":
                    sent = tuple(e["goal"])
                e["goal"] = [e["goal"][0] + SHIFT[0], e["goal"][1] + SHIFT[1]]
                e["kind"] = "changed"


class Copycat(mr.Replay):
    """A replay that peeks: it gives the recorded choice. The no-peeking test
    must catch it."""

    def _one(self, i: int) -> tuple:
        super()._one(i)
        return mr.recorded_choice(self.record, i), []


def moved(before: list, after: list) -> int:
    return sum(a != b for a, b in zip(before, after)) + abs(len(before) - len(after))


def peeking(record: Path, tmp: Path) -> dict:
    lied = mr.load_record(copy_with(record, lie, tmp))
    true = mr.load_record(record)
    return {"steps": len(true.steps),
            "changed": sum(not mr.same_choice(mr.recorded_choice(true, i), mr.recorded_choice(lied, i))
                           for i in range(len(true.steps))),
            "replay_moved": moved(mr.Replay(true).run(), mr.Replay(lied).run()),
            "copycat_moved": moved(Copycat(true).run(), Copycat(lied).run())}


def hashes(record: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(record.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(record)).encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def replay_all(records: list, strict: bool = False) -> tuple:
    got, refused = [], []
    for d in records:
        try:
            got.append(mr.replay_record(mr.load_record(d), strict))
        except Exception as e:  # noqa: BLE001 -- listed, and C4 is then not met
            refused.append({"record": d.name, "why": f"{type(e).__name__}: {e}"[:300]})
    return got, refused


def at_revision(records: list, revision: str, tmp: Path) -> dict:
    """{record: its steps}, replayed with the policy's code as it was then."""
    tree, out = tmp / f"tree-{revision}", tmp / f"out-{revision}"
    tree.mkdir()
    tar = subprocess.run(["git", "archive", revision], cwd=ROOT, capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(tree)], input=tar.stdout, check=True)
    env = {**os.environ, "PYTHONPATH": str(tree)}
    for d in records:
        run = subprocess.run([sys.executable, "-P", str(ROOT / "control" / "mission_replay.py"), str(d),
                              "--write", str(out)], cwd=tmp, env=env, capture_output=True, text=True)
        if f"policy code: {tree.resolve()}" not in run.stderr:
            raise RuntimeError(f"not the tree at {revision}: {run.stderr[-300:]}")
    return {p.parent.name: json.loads(p.read_text())["steps"] for p in out.glob("*/replay-*.json")}


def split(live: list, got: dict) -> dict:
    """The tiered finds by what the local model says to a frame's question."""
    out = {}
    for name, says in (("always no", ("no",)), ("some or all yes", ("yes", "no,no,yes"))):
        mine = [got[r["record"]] for r in live
                if r["kind"] == "tiered" and r["frame_question"] in says and r["record"] in got]
        s = mr.summarize(mine)
        out[name] = {k: s[k] for k in ("missions", "steps", "reproduced", "share", "not_held",
                                       "held_but_different", "best_constant", "other_steps",
                                       "different_by_choice")}
    return out


def held_but_different(live: list, got: dict) -> list:
    n = {r["record"]: r["n"] for r in live}
    return [{"mission": n[name], "tick": s["tick"], "recorded": mr.label(tuple(s["recorded"])),
             "replayed": mr.label(tuple(s["replayed"]))}
            for name, r in got.items() for s in r["steps"] if not s["equal"] and not s["missing"]]


def verdict(live: list, c4: dict) -> dict:
    """C4 by the plan: the share, and every mission there, whole and played.
    A mission killed as it ran left no row, so it is named by its number. The
    line for each policy alone is its own answer, never C4's."""
    finds = [r for r in live if r["kind"] != "survey"]
    whole = [r for r in live if r["whole"] and r.get("dirty") is False]
    there = {r["n"] for r in whole}
    return {"finds": len(finds), "surveys": len(live) - len(finds),
            "every_find_whole": len(finds) == FINDS and all(r in whole for r in finds),
            "not_whole": [n for n in range(1, FINDS + SURVEYS + 1) if n not in there],
            "none_refused": not c4["refused"], "finds_share_at_bar": c4["met"],
            "c4_met": len(there) == FINDS + SURVEYS and c4["met"],
            "trusted_alone": sorted(p for p, s in c4["by_policy"].items()
                                    if s["missions"] == FINDS // 2      # each of its finds played
                                    and sum(r["kind"] == p for r in whole) == FINDS // 2
                                    and s["reproduced"] >= mr.C4_BAR * s["steps"])}


def with_checks(checks: dict) -> dict:
    """No policy is trusted on a replay that peeks, that another copy of its
    own revision contradicts, or that changed a record."""
    clean = (checks["records_unchanged"]
             and all(p["replay_moved"] == 0 and p["copycat_moved"] == p["steps"] for p in checks["no_peeking"])
             and all(r["different"] == 0 and r["records"] == r["of"] for r in checks["own_revision"]))
    verdict = {**checks["verdict"], "checks_clean": clean}
    if not clean:
        verdict.update(trusted_alone=[], c4_met=False)
    return {**checks, "verdict": verdict}


def deeds(record: Path) -> dict:
    """What a mission did, in counts: what the text about it rests on."""
    trace = rows(record)
    steps = [r for r in trace if r["kind"] == "step"]
    return {"actions": dict(collections.Counter(r["action"] for r in steps)),
            "target_detected": sum((r.get("perception") or {}).get("status") == mr.DETECTED for r in steps),
            "felt": sum(r["kind"] == "explore" and r["event"]["event"] == "felt" for r in trace),
            "hazard_refused": sum(r["kind"] == "explore" and r["event"]["event"] == "hazard_nav_refused"
                                  for r in trace)}


def live_file(root: Path, tries: list) -> dict:
    return {"source": "the desktop simulator, the live local stack",
            "tries": [{**r, **(deeds(root / r["record"]) if r["record"] else {})} for r in tries],
            "left_no_row": left_over(root, tries)}


def last_tries(tries: list) -> list:
    """Each mission's last try, in the list's order (a try with no step row
    is followed by one more)."""
    return [r for _, r in sorted({r["n"]: r for r in tries if r["n"]}.items())]


def left_over(root: Path, tries: list) -> list:
    """Records no try names: a mission killed as it ran. Listed, never scored."""
    named = {r.get("record") for r in tries}
    return [{"record": d.name, "steps": sum(r["kind"] == "step" for r in rows(d)),
             "unfinished": json.loads((d / "meta.json").read_text()).get("unfinished")}
            for d in sorted(root.iterdir()) if d.is_dir() and d.name not in named]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--live", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--prefix", default="f2")
    args = ap.parse_args()
    logging.disable(logging.CRITICAL)
    tries = [json.loads(x) for x in args.live.read_text().splitlines()]
    live = last_tries(tries)
    records = [args.records.resolve() / r["record"] for r in live if r["record"]]
    before = {d.name: hashes(d) for d in records}

    def counts(got):
        """mr.c4's `met` knows the finds' share only. The verdict is in the
        checks file, so no counts file says "met" for C4."""
        got["finds_share_at_bar"] = got.pop("met")
        return got

    def write(name, got):
        (args.out / f"{args.prefix}-{name}.json").write_text(json.dumps(got, indent=1) + "\n")

    played, refused = replay_all(records)
    c4 = mr.c4(played, refused)
    got = {r["record"]: r for r in played}
    checks = {"source": "the desktop simulator, the live local stack", "verdict": verdict(live, c4),
              "tiered_by_frame_answer": split(live, got),
              "held_but_different": held_but_different(live, got)}
    write("c4", counts(c4))
    write("checks", checks)
    print(json.dumps(checks["verdict"]), flush=True)
    with tempfile.TemporaryDirectory(prefix="f2-score-") as t:
        tmp = Path(t)
        write("c4-strict", counts(mr.c4(*replay_all(records, strict=True), strict=True)))
        old = [copy_with(d, no_inputs, tmp / "old") for d in records]
        write("c4-old", counts(mr.c4(*replay_all(old))))
        playable = [d for d in records if d.name in got]
        checks["no_peeking"] = [{"mission": r["n"], **peeking(d, tmp / "lie")}
                                for r in live for d in playable if d.name == r["record"]]
        revisions = collections.defaultdict(list)
        for d in playable:
            revisions[got[d.name]["revision"]].append(d)
        checks["own_revision"] = []
        for revision, mine in revisions.items():
            theirs = at_revision(mine, revision, tmp)
            here = {d.name: json.loads(json.dumps(got[d.name]["steps"])) for d in mine}
            checks["own_revision"].append({
                "revision": revision, "records": len(theirs), "of": len(mine),
                "steps": sum(map(len, theirs.values())),
                "different": sum(moved(here[k], theirs.get(k, [])) for k in here)})
    checks["records_unchanged"] = before == {d.name: hashes(d) for d in records}
    write("checks", with_checks(checks))
    write("live", live_file(args.records.resolve(), tries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
