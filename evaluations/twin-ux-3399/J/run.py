# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.J: C's `false_reports.py`, its 10 starts, `lanes` at a time, unchanged.

    python evaluations/twin-ux-3399/J/run.py <label> <tree> [lanes] [starts]
    INSIST=1 python ...      the autopilot is `tests/insisting_brain.py`

`INSIST=1`: since 3.425 the rule-based search no longer asks for FORWARDs the
veto refuses, so it hardly ever stands still for 20 s and moves again: the
script passes on the old page too. `tests/insisting_brain.py` puts back that
one comparison, and with it the stand-stills C met.

`tree` is the checkout whose servers and page run (its own C/false_reports.py
is imported from it, so nothing of C's is edited); `starts` is a comma list of
indexes into C's STARTS (default all 10). Each lane is a process with its own
ports. What the script could not say is noted beside it, by wrapping, never
changing, what it calls:

* `loop_s`: the time between its odometry reads (0.25 s asked for);
* `card_s`: between its card reads (0.5 s asked for);
* `lag_ms`: from an odometry answer to the card's text read after it;
* `page_odo_ms`: the time each of the page's own odometry reads took, and
  `page_gap_ms` the time between their starts, all of them and while the card
  said stuck;
* `clear_ms`: from the script's first odometry read of a move that ended a
  stand-still of 20 s to the first card read without the words.

Writes `false_reports-<label>.jsonl` and `timing-<label>.jsonl` here.
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
BASE_PORT = 12900          # below this section's own ten, two a lane


def lane(tree, starts, out):
    sys.path.insert(0, str(pathlib.Path(tree) / "evaluations/twin-ux-3399/C"))
    spec = importlib.util.spec_from_file_location(
        "false_reports", pathlib.Path(tree) / "evaluations/twin-ux-3399/C/false_reports.py")
    fr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fr)
    from playwright.sync_api import sync_playwright

    real_get, real_open = fr.httpx.get, fr.open_page
    log = {}

    def get(url, **kw):
        t0 = time.monotonic()
        r = real_get(url, **kw)
        if url.endswith("/odometry"):
            o = r.json()
            log["odo"].append((t0, time.monotonic(), o.get("distance_m") or 0.0, o.get("heading_deg") or 0.0))
        return r

    def open_page(b, **kw):
        page = real_open(b, **kw)
        page.evaluate("() => { performance.setResourceTimingBufferSize(20000); }")
        real_eval = page.evaluate

        def evaluate(js, *a):
            text = real_eval(js, *a)
            if "mission-card" in js:
                log["card"].append((time.monotonic(), bool(fr.STUCK.search(text or ""))))
            return text
        page.evaluate = evaluate
        real_close = page.context.close

        def close():
            log["page"] = real_eval(
                "() => performance.getEntriesByType('resource').filter(e => e.name.endsWith('/odometry'))"
                ".map(e => [e.startTime, e.responseEnd])")
            real_close()
        page.context.close = close
        return page

    fr.httpx.get, fr.open_page = get, open_page
    if os.environ.get("INSIST"):
        common = sys.modules["common"]
        real_up = common._up
        common._up = lambda module, *a: real_up(
            "tests.insisting_brain:app" if module == "control.brain_server:app" else module, *a)
    with sync_playwright() as p, open(out, "w") as f:
        b = fr.launch(p)
        for i in starts:
            log.clear()
            log.update(odo=[], card=[], page=[])
            got = fr.one(b, "after", *fr.STARTS[i])
            f.write(json.dumps({"i": i, "got": got, "timing": timing(log), "load1": os.getloadavg()[0]}) + "\n")
            f.flush()
        b.close()


def spread(xs):
    xs = sorted(xs)
    if not xs:
        return None
    return {"n": len(xs), "p50": round(xs[len(xs) // 2], 3), "p90": round(xs[int(len(xs) * .9)], 3),
            "max": round(xs[-1], 3)}


def timing(log):
    odo, card, page = log["odo"], log["card"], log["page"]
    clears, ref, moved_at = [], None, None
    for t0, t1, d, h in odo:
        if ref is None or abs(d - ref[0]) >= 0.02 or abs((h - ref[1] + 180) % 360 - 180) >= 2:
            before = [s for t, s in card if t < t0]
            if ref and t0 - moved_at >= 20 and before and before[-1]:
                gone = [t for t, s in card if t > t1 and not s]
                clears.append(round(1000 * (gone[0] - t1)) if gone else None)
            ref, moved_at = (d, h), t0
    lag, j = [], 0
    for t, _ in card:
        while j + 1 < len(odo) and odo[j + 1][1] <= t:
            j += 1
        lag.append(1000 * (t - odo[j][1]))
    return {"loop_s": spread([b[0] - a[0] for a, b in zip(odo, odo[1:])]),
            "card_s": spread([b[0] - a[0] for a, b in zip(card, card[1:])]),
            "lag_ms": spread(lag), "lag_min_ms": round(min(lag), 1) if lag else None,
            "page_odo_ms": spread([e - s for s, e in page if e]),
            "page_gap_ms": spread([b[0] - a[0] for a, b in zip(page, page[1:])]),
            "page_reads": len(page), "clear_ms": clears}


def main():
    if sys.argv[1] == "--lane":
        return lane(sys.argv[2], [int(i) for i in sys.argv[3].split(",")], sys.argv[4])
    label, tree = sys.argv[1], str(pathlib.Path(sys.argv[2]).resolve())
    lanes = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    starts = [int(i) for i in sys.argv[4].split(",")] if len(sys.argv) > 4 else list(range(10))
    procs, parts = [], []
    for n in range(lanes):
        mine = starts[n::lanes]
        if not mine:
            continue
        part = HERE / f".{label}-{n}.part"
        env = {**os.environ, "PICAR_ROBOT_PORT": str(BASE_PORT + 2 * n),
               "PICAR_BRAIN_PORT": str(BASE_PORT + 2 * n + 1)}
        procs.append(subprocess.Popen([sys.executable, __file__, "--lane", tree, ",".join(map(str, mine)),
                                       str(part)], env=env, cwd=tree))
        parts.append(part)
    codes = [p.wait() for p in procs]
    rows = sorted((json.loads(x) for part in parts for x in part.read_text().splitlines()), key=lambda r: r["i"])
    for part in parts:
        part.unlink()
    total = sum(len(r["got"]["false"]) for r in rows)
    end = {"page": label, "searches": len(rows), "false_reports": total,
           "searches_with_a_report": sum(1 for r in rows if r["got"]["report_samples"]), "lanes": lanes,
           "insisting": bool(os.environ.get("INSIST")),
           "endings": sum(len(r["timing"]["clear_ms"]) for r in rows)}
    (HERE / f"false_reports-{label}.jsonl").write_text(
        "".join(json.dumps(x) + "\n" for x in [r["got"] for r in rows] + [end]))
    (HERE / f"timing-{label}.jsonl").write_text(
        "".join(json.dumps({"i": r["i"], "load1": r["load1"], **r["timing"]}) + "\n" for r in rows))
    print(json.dumps(end))
    return 0 if len(rows) == len(starts) and not any(codes) else 2


if __name__ == "__main__":
    sys.exit(main())
