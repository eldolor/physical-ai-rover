# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD's one check after the count (amendment 16, M171): S1's second `/stop` and the drive post behind it.

    python evaluations/twin-ux-3399/AD/check_drive_posts.py <folder>

162 runs, each a pytest of its own, four at a time: a drive post forced between the press and the page's handler
(side A, 2 cases, 20 each), one whose answer the page has not handled at the press (side B, 2 cases, 10 each), the
five cases with a held press as they are (20 each), and the two plants. By count_bars.py's own one run and its rule for void runs.
"""
import concurrent.futures
import json
import pathlib
import subprocess
import sys
import threading

import count_bars as count

FORCED, PLANT = "test_a_drive_post_at_the_press_has_its_second_stop", "test_the_check_fails_a_page_that"
CASES = {**{f"{FORCED}[A-{n}]": 20 for n in ("hold-slow", "turns-then-hold")},
         **{f"{FORCED}[B-{n}]": 10 for n in ("hold-slow", "turns-then-hold")},
         **{f"test_the_stop_goes_at_once[{n}]": 20 for n in ("hold-slow", "joystick-slow", "worst-bar", "worst-home")},
         "test_a_stop_that_never_waited_still_goes_at_once[turns-then-hold]": 20,
         **{f"{PLANT}[{n}]": 1 for n in ("always", "never")}}


def main():
    folder = pathlib.Path(sys.argv[1]).resolve()
    folder.mkdir(parents=True)
    git = lambda *a: subprocess.run(["git", *a], cwd=count.ROOT, capture_output=True, text=True, check=True).stdout.strip()   # noqa: E731
    done, say, bad = [], ["commit " + git("rev-parse", "HEAD") + " " + git("status", "--short", "--untracked-files=no")], 0
    with (folder / "runs.jsonl").open("w") as log, concurrent.futures.ThreadPoolExecutor(4) as pool:
        threading.Thread(target=count.watch_the_clock, args=(log,), daemon=True).start()
        jobs = [("branch", t, i, folder) for i in range(1, 21) for t, n in CASES.items() if i <= n]
        while jobs:
            again = []
            for r in pool.map(count.one, jobs):
                print(json.dumps(r), file=log, flush=True)
                done.append(r)
                if r["word"] == "void" and r["n"] < 100:
                    again.append(("branch", r["test"], r["n"] + 100, folder))
            jobs = again
    for t, n in CASES.items():
        mine = [r for r in done if r["test"] == t]
        ok, failed, voids = sum(r["word"] == "ok" for r in mine), sum(r["word"] == "FAILED" for r in mine), sum(len(r["voids"]) for r in mine)
        good = ok == n and not failed and voids <= n // 10
        bad += not good
        rows = [(r["n"], r["row"]) for r in mine if r["row"] and "stops" in r["row"]]
        two = [(n, w) for n, w in rows if len(w["stops"]) == 2]
        say.append(f"{'met' if good else 'NOT MET'} {ok} of {n}, {failed} failed, {voids} void: {t}")
        if rows:
            say.append(f"    the first /stop left {min(w['stops'][0] for _, w in rows)} to {max(w['stops'][0] for _, w in rows)} ms after the press;"
                       f" a second one in {len(two)} runs")
        for n, w in two:
            why = " NEEDS THE 10 MS" if w["needs_the_10_ms"] else ""
            why += "" if any(a < 0 < (b or 9e9) for a, b in w["drive_posts"]) else " NOT SEEN BY THE COUNT'S CHECK"
            say.append(f"    run {n}: stops {w['stops']}, drive posts [asked, over] {w['drive_posts']}{why}")
        say += [f"    failed: run {r['n']}" for r in mine if r["word"] == "FAILED"]
    say.append(f"{len(done)} runs, {bad} cases not met")
    (folder / "summary.txt").write_text("\n".join(say) + "\n")
    print("\n".join(say))
    return min(bad, 100)


if __name__ == "__main__":
    sys.exit(main())
