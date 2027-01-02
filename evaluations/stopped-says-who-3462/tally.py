# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.462.B's count: `says.py`'s four scenes, with the page and the server each from a checkout of its own.

    python evaluations/stopped-says-who-3462/tally.py trial ROWS.jsonl --dev CHECKOUT [--runs 1]
    python evaluations/stopped-says-who-3462/tally.py run ROWS.jsonl --dev CHECKOUT
    python evaluations/stopped-says-who-3462/tally.py judge ROWS.jsonl [WHEELS.jsonl]

The bars are section 4 of docs/plans/ros-alignment/3.462-stopped-says-who.md. Each row is written as its run ends,
and `run` on a file that has rows goes on where it stopped (same commit only). A run is void by the server's own rows,
never by the page's words."""
import argparse
import collections
import concurrent.futures
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "watchdog-cuts-3455")]
import cuts  # noqa: E402
import says  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

CELLS, SHARED = tuple(says.CELLS), ("app.js", "strings.js")
STOP, DOG, FIRST = (f"Can't turn left: {w}." for w in (
    "a Stop came first", "it stopped after hearing nothing for a moment", "the robot was stopped first"))
# arm: page, server, engineer, runs of each cell, the words of each cell in CELLS' order (None: the server's detail)
ARMS = {
    "new": ("branch", "branch", 0, 20, (DOG, STOP, STOP, FIRST)),
    "new-page-old-server": ("branch", "dev", 0, 20, (DOG, STOP, FIRST, FIRST)),
    "old-page-new-server": ("dev", "branch", 0, 5, (STOP,) * 4),
    "control": ("dev", "dev", 0, 5, (STOP,) * 4),
    "engineer": ("branch", "branch", 1, 5, (None,) * 4),
}
SAME = ("kind", "color", "safety", "log_tag", "log_class", "posts", "executed", "reason", "last_stop")


def void(r):
    """Why the scene did not happen, by the server's rows and the board's log; None when it did."""
    if r.get("broke"):
        return None if r["tapped"] else r["broke"]
    c, pressed = r["cell"], (r["answer"]["detail"] or "").startswith("a stop was pressed")
    if r["drove"]:
        return "the turn drove"
    if (r["watchdog_polls"] > 0) != (c == "watchdog"):
        return f"{r['watchdog_polls']} watchdog polls"
    if r["stops"] != {"watchdog": [], "brain-stop": ["brain"]}.get(c, ["twin-dpad"]):
        return f"stops: {r['stops']}"
    return None if pressed == (c == "pressed") else "the STOP came at another moment"


def words(arm, r):
    want = ARMS[arm][4][CELLS.index(r["cell"])]
    return want or f"Can't turn left: {r['answer']['detail']}."


def same(r):
    """What 3.462 must not change, of one run."""
    got = {**r, "log_tag": r["log"].split("\u2192")[1], "executed": r["answer"]["executed"], "reason": r["answer"]["reason"],
           "last_stop": r["last_stop_reason"][0]}
    return json.dumps([got[k] for k in SAME], sort_keys=True)


def lane(job):
    arm, cell, ids, out, repos, sha, counted = job
    page_of, server_of, engineer = ARMS[arm][:3]
    tries, left, stack = dict.fromkeys(ids, 0), list(ids), None
    try:
        stack = cuts.Stack("ros", Path(repos[server_of]))
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = says.open_page(browser, stack.url, engineer, {
                f: (Path(repos[page_of]) / "web-twin" / f).read_text() for f in SHARED})
            posts = []
            page.on("request", lambda q: posts.append([q.url[len(stack.url):], q.headers.get("x-driver"), q.post_data])
                    if q.method == "POST" else None)
            while left:
                i, t = left[0], time.time()
                posts.clear()
                stack.tapped = False
                try:
                    r = says.one(stack, page, cell, out.parent / f"{cell}-new.png" if counted and arm == "new" and i == 0 else None)
                    r["posts"] = [list(x) for x in posts]
                except Exception as e:  # noqa: BLE001 -- after the tap it is a miss
                    r = {"broke": f"{type(e).__name__}: {e}"[:300], "tapped": stack.tapped}
                r = {"arm": arm, "cell": cell, "run": i, "attempt": tries[i], "counted": counted, "sha": sha, "s": round(time.time() - t, 1), **r}
                r["void"] = void(r)
                with open(out, "a") as f:
                    f.write(json.dumps(r) + "\n")
                tries[i] += 1
                if r["void"] is None or tries[i] == 3:
                    left.pop(0)
                print(arm, cell, i, r["void"] or r.get("broke") or ("ok" if r["note"] == words(arm, r) else "MISS " + r["note"]), flush=True)
    finally:
        if stack is not None:
            stack.close()


def judge(rows, wheels):
    bad, by = [], collections.defaultdict(list)
    for r in rows:
        by[r["arm"], r["cell"]].append(r)

    def line(name, ok, said):
        print(f"{'met   ' if ok else 'MISSED'} {name}: {said}")
        bad.extend([] if ok else [name])
    good = {}
    for arm, (*_, n, _w) in ARMS.items():
        for cell in CELLS:
            got = by[arm, cell]
            valid = [r for r in got if r["void"] is None]
            hit = [r for r in valid if not r.get("broke") and r["note"] == words(arm, r)]
            good[arm, cell] = [r for r in valid if not r.get("broke")]
            line(f"{arm} / {cell}", len(valid) == n and len(hit) == n and len(got) - len(valid) <= 3,
                 f"{len(hit)} of {n}, void {len(got) - len(valid)}")
    runs = [r for a in ("new", "new-page-old-server") for c in CELLS for r in good[a, c]]
    person = [r for r in runs if "twin-dpad" in r["stops"]]
    line("4 a person's STOP called the watchdog's", not any("hearing nothing" in r["note"] for r in person) and person, f"of {len(person)}")
    other = [r for r in runs if "twin-dpad" not in r["stops"]]
    line("4 a Stop that nobody pressed", not any("a Stop" in r["note"] for r in other) and other, f"of {len(other)}")
    for cell in CELLS:
        want = {same(r) for r in good["control", cell]}
        off = [(r["arm"], r["run"], same(r)) for a in ARMS for r in good[a, cell] if same(r) not in want]
        line(f"9 unchanged / {cell}", len(want) == 1 and not off, f"{len(off)} differ, {len(want)} form in the control {off[:1]}")
    if wheels is not None:
        kept = [r for r in wheels if not r["voided"]]
        ok = [r for r in kept if not r.get("broke") and not r.get("ill") and len(r.get("cmds", [])) == 1]      # it was answered
        told = [c["detail"] for r in ok for c in r["cmds"] if c["reason"] == "stopped"]
        wrong = [d for d in told if d != "the watchdog stopped this command as it was applied"]
        said = f"{len(ok)} posts, {len(kept) - len(ok)} not answered, {len(told)} answered stopped, {len(wrong)} of them do not name the watchdog"
        if told or len(ok) != 200 or len(kept) != 200:
            line("8 wheels", len(ok) == len(kept) == 200 and not wrong, said)
        else:
            print("NOT SEEN 8 wheels:", said)
    print("void runs:", dict(collections.Counter(f"{r['arm']}/{r['cell']}: {r['void']}" for r in rows if r["void"])))
    print("commits:", {json.dumps(r["sha"]) for r in rows}, "misses:", bad)
    return bool(bad)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["trial", "run", "judge"])
    ap.add_argument("rows", type=Path)
    ap.add_argument("wheels", type=Path, nargs="?")
    ap.add_argument("--dev", type=Path)
    ap.add_argument("--runs", type=int, default=1)
    a = ap.parse_args()
    old = [json.loads(x) for x in a.rows.read_text().splitlines()] if a.rows.exists() else []
    if a.what == "judge":
        sys.exit(judge(old, None if a.wheels is None else [json.loads(x) for x in a.wheels.read_text().splitlines()]))
    here, dev = cuts.show.REPO, a.dev.resolve()
    for f in {p.relative_to(r) for r in (here, dev) for d in ("web-twin", "web-shared") for p in (r / d).rglob("*") if p.is_file()}:
        assert f.name in SHARED or (here / f).read_bytes() == (dev / f).read_bytes(), f"the pages differ in {f} too"
    sha = {k: cuts.count.sha(v) for k, v in (("branch", here), ("dev", dev))}
    counted = a.what == "run"
    assert not counted or "+edits" not in "".join(sha.values()), sha
    assert all(r["sha"] == sha for r in old), "these rows are another commit's"
    seen, jobs = collections.Counter((r["arm"], r["cell"], r["run"]) for r in old), []
    done = {(r["arm"], r["cell"], r["run"]) for r in old if r["void"] is None} | {k for k, n in seen.items() if n >= 3}
    for arm, (*_, n, _w) in ARMS.items():
        for cell in CELLS:
            ids = [i for i in range(n if counted else a.runs) if (arm, cell, i) not in done]
            jobs += [(arm, cell, ids[k:k + 10], a.rows, {"branch": str(here), "dev": str(dev)}, sha, counted) for k in range(0, len(ids), 10)]
    with concurrent.futures.ProcessPoolExecutor(3) as x:
        for f in [x.submit(lane, j) for j in jobs]:
            f.result()
