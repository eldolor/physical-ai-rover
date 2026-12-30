# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD's counted run: the 76 new cases, 13 of them on `dev`'s page too, and the older 126.

    python evaluations/twin-ux-3399/AD/count_bars.py <folder> <the commit with dev's page>
    python evaluations/twin-ux-3399/AD/count_bars.py <folder> <commit> --once     the 76 once each, not the count
    python evaluations/twin-ux-3399/AD/count_bars.py --list

Each run is a pytest of its own. S, W and R: 20 each, four at a time, but S8's five cases, which run
alone, as P's 10 each do. P1 to P4 also run 10 times on `dev`'s page, in a worktree in the folder. The
126 run by ../AB/count_bars.py, as it stands. Every run's text and numbers stay in the folder.

A case is met if every run passes and at most 2 in 20, or 1 in 10, were void: the test file says so
from what was there before the press, and makes the run again. Then P1, P2 and P4: each run on the branch
against the median of `dev`'s 10, both ways, as the bars say. Runs on `dev`'s page are the measure and are not judged.

A command that was cut off goes on where it stopped: a run on record is not made again. That holds for the new
cases alone; ../AB/count_bars.py wants a folder that is not there yet.
"""
import collections
import concurrent.futures
import json
import os
import pathlib
import re
import statistics
import subprocess
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[3]
FILE = "tests/test_ui_stop_queue_3399.py"
OUT = ("test_with_no_room_at_all_the_stop_is_late_and_not_lost", "test_a_fault_in_a_taps_room_loses_neither_it_nor_the_next_stop",
       "test_a_stop_by_finger_that_is_to_go_again_keeps_its_click", "test_a_drive_post_at_the_press_has_its_second_stop",
       "test_the_check_fails_a_page_that")
S8 = ("drive-touch", "drive-mouse", "drive-key", "joystick", "bar")
MEASURE = ("test_what_a_tap_does_direct", "test_what_a_tap_does_through_ros", "test_taps_on_a_bad_day",
           "test_a_held_press_is_not_under_the_cap")


def cases():
    """(S, W and R; S8's; P), by the headings of the test file."""
    part, of = None, {}
    for line in (ROOT / FILE).read_text().splitlines():
        if head := re.match(r"# -{5,} (.*?) -{5,}$", line):
            part = {"P": "P", "o": None}.get(head[1][0], "S") if head[1][:2] in ("P:", "ou") else "S"
        elif test := re.match(r"def (test_\w+)", line):
            of[test[1]] = None if test[1] in OUT else part
    got = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", FILE], cwd=ROOT, capture_output=True, text=True)
    every = [i.split("::")[1] for i in got.stdout.splitlines() if "::" in i]
    s = [i for i in every if of[i.split("[")[0]] == "S"]
    alone = [f"test_the_stop_goes_at_once[{n}]" for n in S8]
    p = [i for i in every if of[i.split("[")[0]] == "P"]
    if got.returncode or (len(s), len(p)) != (56, 20) or not set(alone) <= set(s):
        sys.exit(f"the cases are not the table's: {len(s)} and {len(p)}, wanted 56 and 20; exit {got.returncode}")
    return [i for i in s if i not in alone], alone, p


def one(job):
    page, test, n, folder = job
    name = f"{page}-{re.sub(r'[^A-Za-z0-9]+', '_', test).strip('_')}-{n:02}"
    rows = folder / f"{name}.jsonl"
    rows.unlink(missing_ok=True)
    began = time.time()
    r = subprocess.run([sys.executable, "-m", "pytest", f"{FILE}::{test}", "-q", "-rA", "-p", "no:cacheprovider", "--tracing", "off"],
                       cwd=folder / "dev" if page == "dev" else ROOT, env={**os.environ, "PICAR_AD_ROWS": str(rows)},
                       capture_output=True, text=True)
    text = r.stdout + r.stderr
    (folder / f"{name}.txt").write_text(text)
    got = [json.loads(x) for x in rows.read_text().splitlines()] if rows.exists() else []
    voids = [x["void"] for x in got if "void" in x]
    ok = r.returncode == 0 and re.search(r"^1 passed", text, re.M) is not None
    word = "ok" if ok else "void" if re.search(r"^E +\S*\bVoid: ", text, re.M) and got and "void" in got[-1] else "FAILED"
    return {"page": page, "test": test, "n": n, "word": word, "voids": voids, "row": next((x for x in got if "void" not in x), None),
            "s": round(time.time() - began, 1), "at": round(began)}


def watch_the_clock(log):
    """A machine that stood still during a run is evidence, not an excuse: it is written down."""
    last = time.time()
    while True:
        time.sleep(1)
        now = time.time()
        if now - last > 5:
            print(json.dumps({"gap_s": round(now - last, 1), "at": round(now)}), file=log, flush=True)
        last = now


def against_dev(rows):
    """(case, what, dev's median, the runs outside) of P1, P2 and P4."""
    out = []
    for test in sorted({t for page, t in rows if page == "dev"}):
        name, case = test.rstrip("]").split("[")
        dev, here = rows["dev", test], rows["branch", test]
        want = []
        if name in MEASURE[:2]:
            want.append(("first_motion_ms", 50, 0))
            if name == MEASURE[1] and case in ("one", "six-of-15"):
                want.append(("turned", 15, 0))
        elif name == MEASURE[3]:
            want += [("first_post_ms", 50, 0), ("pan" if case == "look" else "turned", 0, 0.1)]
        for key, by, share in want:
            if not dev or not here:
                out.append((test, key, None, ["no rows"]))
                continue
            mid = statistics.median(r[key] for r in dev)
            far = [r[key] for r in here if abs(r[key] - mid) > max(by, share * abs(mid))]
            out.append((test, key, mid, far, min(r[key] for r in here), max(r[key] for r in here)))
    return out


def main():
    s, alone, p = cases()
    measure = [t for t in p if t.split("[")[0] in MEASURE]
    if len(measure) != 13:
        sys.exit(f"{len(measure)} cases for dev's page, wanted 13")
    if sys.argv[1] == "--list":
        print(*s, *alone, *p, sep="\n")
        print(f"{len(s) + len(alone) + len(p)} cases; {20 * (len(s) + len(alone)) + 10 * len(p) + 10 * len(measure)} runs, and the 126 older ones' 2,520")
        return 0
    folder, commit, once = pathlib.Path(sys.argv[1]).resolve(), sys.argv[2], "--once" in sys.argv
    folder.mkdir(parents=True, exist_ok=True)
    git = lambda *a, cwd=ROOT: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()   # noqa: E731
    if not once and not (folder / "dev").exists():
        git("worktree", "add", "--detach", str(folder / "dev"), "HEAD")
        git("rm", "-rq", "web-twin", "service/static", cwd=folder / "dev")
        git("checkout", commit, "--", "web-twin", "service/static", cwd=folder / "dev")
    book = folder / "runs.jsonl"
    done = [json.loads(x) for x in book.read_text().splitlines()] if book.exists() else []
    done = [r for r in done if "test" in r]
    log = book.open("a")
    print(json.dumps({"commit": git("rev-parse", "HEAD"), "dirty": git("status", "--short", "--untracked-files=no"), "dev_page": commit,
                      "at": round(time.time()), "on_record": len(done)}), file=log, flush=True)
    threading.Thread(target=watch_the_clock, args=(log,), daemon=True).start()

    def times(n, page, tests):
        return [(page, t, i, folder) for i in range(1, (1 if once else n) + 1) for t in tests]
    parts = [(4, times(20, "branch", s)), (1, times(20, "branch", alone)), (1, times(10, "branch", p))]
    if not once:
        parts.append((1, times(10, "dev", measure)))
    for wide, jobs in parts:
        with concurrent.futures.ThreadPoolExecutor(wide) as pool:
            have = {(r["page"], r["test"], r["n"]) for r in done}
            jobs = [j for j in jobs if j[:3] not in have]
            while jobs:
                again = []
                for r in pool.map(one, jobs):
                    print(json.dumps(r), file=log, flush=True)
                    done.append(r)
                    if r["word"] == "void" and r["n"] < 100 and not once:
                        again.append((r["page"], r["test"], r["n"] + 100, folder))
                jobs = again
    say = []
    rows = collections.defaultdict(list)
    of = collections.defaultdict(list)
    for r in done:
        of[r["page"], r["test"]].append(r)
        if r["row"]:
            rows[r["page"], r["test"]].append(r["row"])
    bad = 0
    for t in s + alone + p:
        mine, n = of["branch", t], 1 if once else 10 if t in p else 20
        ok, failed, voids = sum(r["word"] == "ok" for r in mine), sum(r["word"] == "FAILED" for r in mine), sum(len(r["voids"]) for r in mine)
        good = ok == n and not failed and (once or voids <= (1 if t in p else 2))
        bad += not good
        first = [r["row"]["stops"][0] for r in mine if r["row"] and r["row"].get("stops")]
        turned = [r["row"]["turned_after"] for r in mine if r["row"] and "turned_after" in r["row"]]
        say.append(f"{'met' if good else 'NOT MET'} {ok} of {n}, {failed} failed, {voids} void: {t}"
                   + (f"; the STOP left {min(first)} to {max(first)} ms after the press" if first else "")
                   + (f"; turned {min(turned)} to {max(turned)} after its answer" if turned else ""))
    made = [r["row"].get("taps_made_room", 0) for r in done if r["page"] == "branch" and r["row"]]
    say.append(f"{sum(made)} taps dropped reads, in {sum(map(bool, made))} of {len(made)} runs")
    if not once:
        for t in measure:
            mine = of["dev", t]
            say.append(f"dev's page: {sum(r['word'] == 'ok' for r in mine)} of {len(mine)} passed, {len(rows['dev', t])} with numbers: {t}")
        for test, key, mid, far, *span in against_dev(rows):
            bad += bool(far)
            say.append(f"{'NOT MET' if far else 'met'} {test} {key}: dev's median {mid}, here {span}, outside: {far}")
    say.append(f"{bad} bars missed")
    (folder / "summary.txt").write_text("\n".join(say) + "\n")
    print("\n".join(say), flush=True)
    if not once:
        older = folder / "older"
        bad += subprocess.run([sys.executable, str(ROOT / "evaluations/twin-ux-3399/AB/count_bars.py"), str(older)], cwd=ROOT).returncode
    return min(bad, 100)


if __name__ == "__main__":
    sys.exit(main())
