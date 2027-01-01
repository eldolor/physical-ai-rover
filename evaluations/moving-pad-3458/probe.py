# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458, step 1: what moves the pad in the five cases of 3.399.AE's `void_tries.py`. Uncounted, no bars.

    python evaluations/moving-pad-3458/probe.py <folder> [runs of each case] [lanes]
    python evaluations/moving-pad-3458/probe.py <folder> --read

The tests are 3.399.AD's, unchanged. In pytest this file is a plugin: it puts `recorder.WATCH` in the page and writes a
line a try to `PAD_ROWS`, void or not.
"""
import collections
import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import recorder  # noqa: E402

FRAMES_MS = 34                   # a shift has the time of the next frame, which can be after the click that it sent astray
CASES = [f"test_the_stop_goes_at_once[{c}]" for c in ("home-touch", "home-key", "goals", "bar-search")] + [
    "test_the_first_stop_over_one_address[h1-turns]"]


def pytest_runtest_setup(item):
    m = item.module
    if "PAD_ROWS" not in os.environ or getattr(m, "_pad", False):
        return
    m._pad = True
    P, begin, rest, taps = m.Page, m.Page.__init__, m.Page.rest, m.Page.taps

    def init(p, *a, **k):
        p.own, p.sets = [], []
        k["init"] = recorder.WATCH + ";" + (k.get("init") or "")
        begin(p, *a, **k)

    def own(fn, what):
        def go(p, *a, **k):
            p.own.append([m.now(), what, str(a[:1])])
            try:
                return fn(p, *a, **k)
            finally:
                p.own.append([m.now(), what + " over", ""])
        return go

    def tapped(p, *a, **k):
        one = {"at": m.now()}
        p.sets.append(one)
        try:
            return taps(p, *a, **k)
        finally:
            one["over"] = m.now()

    def end(p):
        try:
            since = lambda t: round(1000 * (t - p.origin), 1)              # noqa: E731
            got = p.page.evaluate("() => ({shifts: pad.shifts, calls: pad.calls, clicks: pad.clicks, frames: pad.frames})")
            row = {"test": os.environ["PYTEST_CURRENT_TEST"].split("::")[1].split(" ")[0],
                   "own": [[since(t), *x] for t, *x in p.own], "sets": [[since(s["at"]), since(s.get("over", m.now()))] for s in p.sets], **got}
        except Exception as e:                  # it must not fail a run that passed
            row = {"fault": repr(e)}
        with open(os.environ["PAD_ROWS"], "a") as f:
            f.write(json.dumps(row) + "\n")
        rest(p)
    P.__init__, P.rest, P.taps, P.see, P.tab = init, end, tapped, own(P.see, "see"), own(P.tab, "tab")
    press = P.press
    by_key = own(press, "focus")                 # a key tap focuses its button first, which can scroll
    P.press = lambda p, sel, how="mouse", at=None: (by_key if how == "key" else press)(p, sel, how, at)


def one(job):
    folder, test, n = job
    r = subprocess.run([sys.executable, "-m", "pytest", f"tests/test_ui_stop_queue_3399.py::{test}", "-q", "-p", "no:cacheprovider",
                        "--tracing", "off"], cwd=ROOT, capture_output=True, text=True, timeout=300,
                       env={**{k: v for k, v in os.environ.items() if k != "PICAR_AD_ROWS"}, "PAD_ROWS": str(folder / "tries.jsonl"),
                            "PYTHONPATH": str(HERE), "PYTEST_PLUGINS": "probe"})
    said = re.findall(r"^\d+ (?:passed|failed).*|^E +.*", r.stdout, re.M)
    print(test, n, "ok" if r.returncode == 0 else "FAILED", said[:2], flush=True)


def read(rows):
    """Each shift from the first place taken to the last tap of its set; (test, row, shifts)."""
    out = []
    for r in (r for r in rows if "fault" not in r):
        inside = []
        for at, over in r["sets"]:
            # `taps()` takes the places first. A shift before its last click can send that click astray.
            clicks = [c for c in r["clicks"] if at <= c[0] <= over]
            for s in r["shifts"]:
                if clicks and at <= s["t"] <= clicks[-1][0] + FRAMES_MS:
                    s = {**s, "calls": r["calls"]}
                    nxt = next((c for c in clicks if c[0] >= s["t"]), clicks[-1])
                    inside.append((*recorder.cause(s, [o[0] for o in r["own"]]), s, round(nxt[0] - s["t"]), nxt[1]))
        out.append((r["test"], r, inside))
    return out


def tell(folder):
    rows = [json.loads(x) for x in (folder / "tries.jsonl").read_text().splitlines()]
    got, kinds = read(rows), collections.Counter()
    for case in CASES:
        of = [g for g in got if g[0] == case]
        print(f"{case}: {len(of)} tries, {sum(bool(g[2]) for g in of)} with a shift under the taps")
        for _, r, inside in of:
            hits = collections.Counter(c[1] for c in r["clicks"] if any(a <= c[0] <= b for a, b in r["sets"]))
            print("  hits", dict(hits))
            for names, layout, scroll, rest, s, ms, hit in inside:
                kinds["+".join(names)] += 1
                parts = "; ".join(f"{k} {a}->{b} \"{w}\"" for k, a, b, w in s["parts"])
                print(f"    {'+'.join(names)} layout {layout} scroll {scroll} rest {rest} | {parts} | offset {s['y'][0]['window']:.0f}->{s['y'][1]['window']:.0f}"
                      f" page {s['h']} | {ms} ms before a click that hit {hit}")
    print(dict(kinds), "faults:", [r["fault"] for r in rows if "fault" in r])


def main():
    folder = pathlib.Path(sys.argv[1]).resolve()
    if "--read" not in sys.argv:
        folder.mkdir(parents=True, exist_ok=True)
        runs, lanes = (int(x) for x in (sys.argv[2:] + ["1", "4"][len(sys.argv) - 2:])[:2])
        with concurrent.futures.ThreadPoolExecutor(lanes) as pool:
            list(pool.map(one, [(folder, t, n) for n in range(runs) for t in CASES]))
    tell(folder)


if __name__ == "__main__":
    main()
