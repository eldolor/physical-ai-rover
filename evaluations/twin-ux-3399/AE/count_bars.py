# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AE's counted run: its 30 new cases, and 47 of 3.399.AD's that the change can reach.

    python evaluations/twin-ux-3399/AE/count_bars.py <folder> <the commit with dev's page>
    python evaluations/twin-ux-3399/AE/count_bars.py <folder> <commit> --once     each once, not the count
    python evaluations/twin-ux-3399/AE/count_bars.py <folder> --judge             the runs on record again
    python evaluations/twin-ux-3399/AE/count_bars.py <folder> --bad               the judge, given bad rows
    python evaluations/twin-ux-3399/AE/count_bars.py --list

Each run is a pytest of its own. The new cases run 20 times each, three at a time, and 26 of them 10 times on `dev`'s
page (not S2 and S3). 3.399.AD's: S1 20 times each, four at a time, but S8's five alone; P4 10 times on each page, alone.

A case is met if every run passes and at most 2 in 20, or 1 in 10, were void. Then P1 to P4 and F1's statuses: each run
on the branch against the median of `dev`'s 10, or of the quick runs, as the section says. Runs on `dev`'s page are
the measure and are not judged. One bar of one case is known to be missed (KNOWN): it has a line of its own, as failed,
and is in no total. That case's other bars are judged as every case's are. A command that was cut off goes on where it stopped.
"""
import collections
import concurrent.futures
import contextlib
import copy
import json
import math
import os
import pathlib
import re
import signal
import statistics
import subprocess
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[3]
NEW, OLD = "tests/test_ui_slow_reads_3399.py", "tests/test_ui_stop_queue_3399.py"
L1, F1 = "test_a_held_press_refreshes", "test_a_watched_search_piles_up_no_reads"
F2, P3 = "test_the_ending_of_a_watched_search_is_told_in_time", "test_lost_contact_is_still_said"
S23 = ("test_a_held_press_in_a_search_ends_at_once", "test_a_press_that_is_not_refreshed_ends_by_the_watchdog")
S1 = ("test_the_stop_goes_at_once", "test_a_stop_that_never_waited_still_goes_at_once", "test_the_first_stop_over_one_address",
      "test_the_zero_of_letting_go_waits_for_no_read", "test_a_fault_in_making_room_loses_no_stop", "test_dropped_reads_come_back",
      "test_a_stop_among_reads_of_two_seconds_loses_no_robot")
S8 = tuple(f"test_the_stop_goes_at_once[{n}]" for n in ("drive-touch", "drive-mouse", "drive-key", "joystick", "bar"))
P4 = ("test_a_held_press_is_not_under_the_cap", "test_taps_on_a_bad_day")
LONGEST_S = 300                                  # the longest run of the trial took 62 s
LIVE, LOCK, STOPPED = set(), threading.Lock(), threading.Event()       # the runs under way, each the head of its own group
KINDS = ("/frame", "/depth", "/odometry", "/world/pose", "/battery", "/health")

# All six uncounted runs miss it: the first pose is 4,291 to 4,379 ms later than on `dev`, and 4,000 are allowed. Up to
# KNOWN_MS it is the known miss; later than that it is a miss like any other.
KNOWN, KNOWN_KIND, KNOWN_MS = f"{L1}[turn-remap-r3]", "/world/pose", 5000


def name_of(test):
    return test.split("[")[0]


def case_of(test):
    return test.rstrip("]").split("[")[1] if "[" in test else ""


def cases():
    """(the new ones, 3.399.AD's S1 but S8's, S8's, P4). Both files hold tests outside the count too."""
    def every(file):
        got = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", file], cwd=ROOT, capture_output=True, text=True)
        return [i.split("::")[1] for i in got.stdout.splitlines() if "::" in i]
    new, old = [t for t in every(NEW) if name_of(t) in (L1, F1, F2, P3, *S23)], every(OLD)
    s = [t for t in old if name_of(t) in S1]
    p = [t for t in old if name_of(t) == P4[0] or t == P4[1] + "[slow-reads]"]
    if (len(new), len(s), len(p)) != (30, 42, 5) or not set(S8) <= set(s):
        sys.exit(f"the cases are not the table's: {len(new)}, {len(s)} and {len(p)}, wanted 30, 42 and 5")
    return new, [t for t in s if t not in S8], list(S8), p


def read(line):
    try:
        got = json.loads(line) if line.startswith("{") else None
        return got if isinstance(got, dict) else None
    except ValueError:
        return None


def one(job):
    page, test, n, folder = job
    file = NEW if name_of(test) in (L1, F1, F2, P3, *S23) else OLD
    began = time.time()
    with LOCK:                                   # begun and known, or not begun at all
        if STOPPED.is_set():
            raise RuntimeError("the driver was stopped")
        r = subprocess.Popen([sys.executable, "-m", "pytest", f"{file}::{test}", "-q", "-rA", "-p", "no:cacheprovider", "--tracing", "off"],
                             cwd=folder / "dev" if page == "dev" else ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             env={k: v for k, v in os.environ.items() if k != "PICAR_AD_ROWS"}, start_new_session=True)
        LIVE.add(r.pid)
    try:
        text = r.communicate(timeout=LONGEST_S)[0]
    except subprocess.TimeoutExpired:
        os.killpg(r.pid, signal.SIGKILL)         # its servers and its browser too
        text = r.communicate()[0] + f"\ncut off after {LONGEST_S} s\n"
    finally:
        LIVE.discard(r.pid)
    (folder / f"{page}-{re.sub(r'[^A-Za-z0-9]+', '_', test).strip('_')}-{n:03}.txt").write_text(text)
    # A run that misses its bar has its numbers too: they are printed before they are judged.
    said = [x for x in map(read, text.splitlines()) if x is not None]
    voids = [x["void"] for x in said if "void" in x]
    ok = r.returncode == 0 and re.search(r"^1 passed", text, re.M) is not None
    void = not ok and re.search(r"^E +\S*\bVoid: ", text, re.M) is not None
    return {"page": page, "test": test, "n": n, "word": "ok" if ok else "void" if void else "FAILED", "voids": voids,
            "row": None if void else next((x for x in reversed(said) if "void" not in x), None),
            "s": round(time.time() - began, 1), "at": round(began)}


# ---------- the judge ----------

def slow(test):
    got = re.search(r"r(\d)$", case_of(test))
    return int(got[1]) if got else 0


def kinds(row):
    return {k: v for k, v in row["came"].items() if k in KINDS}


def pace(row):
    return row["way"] / row["way_s"]


def quick_of(test):
    case = case_of(test)
    return f"{L1}[{'joy-quick' if case.startswith('joy') else 'left-search-quick' if 'search' in case else 'left-quick'}]"


def missed(test, row, dev, quick):
    """What this run of the branch misses of the bars that are read against other runs. `dev`: the same case's rows
    on `dev`'s page; `quick`: the rows with quick reads on the branch."""
    out, mid = [], lambda rows, of: statistics.median(map(of, rows))        # noqa: E731
    name, r = name_of(test), slow(test)
    if name == L1:
        of = pace if "remap" in test else lambda x: x["way"]
        if of(row) < 0.97 * mid(quick, of):
            out.append(f"P1: way {of(row):.1f}, quick {mid(quick, of):.1f}")
    if name in (L1, F1):
        here = kinds(row)
        for k in KINDS:
            n = mid(dev, lambda x: kinds(x).get(k, [0])[0])
            if n >= 1 and k not in here and (k not in ("/battery", "/health") or r <= 2):
                out.append(f"P2: no {k}, dev {n}")
            if r == 3 and k in here and n >= 1:
                first = mid([x for x in dev if k in kinds(x)], lambda x: kinds(x)[k][1])
                if here[k][1] > first + (KNOWN_MS if (test, k) == (KNOWN, KNOWN_KIND) else 4000):
                    out.append(f"P2: first {k} at {here[k][1]}, dev {first}")
        total = lambda x: sum(v[0] for v in kinds(x).values())        # noqa: E731
        if total(row) < math.floor(0.75 * mid(dev, total)):
            out.append(f"P2: {total(row)} reads, dev {mid(dev, total)}")
        frames = lambda x: kinds(x).get("/frame", [0])[0]             # noqa: E731
        least = {2: mid(dev, frames) - 1, 3: 0}.get(r, math.floor(0.8 * mid(dev, frames)))
        if frames(row) < least:
            out.append(f"P2: {frames(row)} frames, dev {mid(dev, frames)}")
        if r <= 2 and row["lost"]:
            out.append("P2: lost contact was said")
    if name == F1:
        n = mid(dev, lambda x: x["status"])
        if row["status"] < 0.9 * n:
            out.append(f"F1: {row['status']} statuses, dev {n}")
        if "h1" in test and (row["status_gap"] is None or row["status_gap"] > 3700):
            out.append(f"F1: {row['status_gap']} between two statuses")
    if name == P3 and row["lost_after"] > mid(dev, lambda x: x["lost_after"]) + 1500:
        out.append(f"P3: lost contact after {row['lost_after']}, dev {mid(dev, lambda x: x['lost_after'])}")
    if name == P4[0]:                                # 3.399.AD's P4, as its count_bars.py has it
        for key, by, share in (("first_post_ms", 50, 0), ("pan" if "look" in test else "turned", 0, 0.1)):
            m = mid(dev, lambda x: x[key])
            if abs(row[key] - m) > max(by, share * abs(m)):
                out.append(f"P4: {key} {row[key]}, dev {m}")
    return out


def judge(done, every, once):
    """(the lines to say, how many cases miss a bar other than the known one)."""
    of, say, bad, own, more = collections.defaultdict(list), [], 0, [], 0
    for r in done:
        of[r["page"], r["test"]].append(r)
    rows = {k: [r["row"] for r in v if r["row"]] for k, v in of.items()}
    for t in every:
        mine, n = of["branch", t], 1 if once else 10 if name_of(t) in P4 else 20
        ok, voids = sum(r["word"] == "ok" for r in mine), sum(len(r["voids"]) for r in mine)
        failed = sum(r["word"] == "FAILED" for r in mine)
        far = []
        if name_of(t) in (L1, F1, P3, P4[0]):
            dev, quick = rows.get(("dev", t)), rows.get(("branch", quick_of(t))) if name_of(t) == L1 else ["-"]
            least = 1 if once else 10            # of `dev`'s; a median of one run is no measure
            short = [f"{len(have or [])} rows of {who} to compare with, wanted {n_}" for who, have, n_ in
                     (("dev's page", dev, least), ("the quick press", quick, least if name_of(t) == L1 else 1)) if len(have or []) < n_]
            far = [m for r in mine if r["row"] for m in missed(t, r["row"], dev, quick)] if dev and quick else []
            far = [*short, *far]
        good = ok == n and not failed and (once or voids <= n // 10) and not far
        if t == KNOWN:
            more = not good
            firsts = lambda page: [kinds(x)[KNOWN_KIND][1] for x in rows.get((page, t), []) if KNOWN_KIND in kinds(x)]        # noqa: E731
            here, there = firsts("branch"), firsts("dev")
            over = sum(x > statistics.median(there) + 4000 for x in here) if there else "?"
            own = [f"FAILED (M191), whatever the runs say: P2 of {t}, the first {KNOWN_KIND}: {over} of {len(here)} runs more than 4000 later "
                   f"than dev's median of {statistics.median(there) if there else 'none'}; all of them: {here}"]
        else:
            bad += not good
        say.append(f"{'met' if good else 'NOT MET'}{' (its other bars)' if t == KNOWN else ''} {ok} of {n}, {failed} failed, {voids} void: {t}" + (f"; {far[:5]}" if far else ""))
        on = of["dev", t]
        if on:
            say.append(f"    dev's page: {sum(r['word'] == 'ok' for r in on)} of {len(on)} passed, {len(rows.get(('dev', t), []))} with numbers, "
                       f"{sum(len(r['voids']) for r in on)} void")
    total = f"{bad} of the other {len(every) - 1} cases miss a bar"
    return [*say, *own, total + (f"; and {KNOWN} misses another bar too" if more else "")], bad + more


def bad_rows(done, every, once):
    """The judge must call each of these bad, and by the name of its bar; as they stand it calls them good. First `dev`'s own rows as if they were the branch's, then one good row
    of the branch's for each bar, with one number of it made bad."""
    def with_row(test, change):
        out = copy.deepcopy(done)
        r = next(r for r in out if r["page"] == "branch" and r["test"] == test and r["row"])
        change(r["row"])
        return out

    def says(runs, test):
        return next(x for x in judge(runs, every, once)[0] if not x.startswith("FAILED") and (x.endswith(test) or f"{test};" in x))
    out = []
    for case in ("left-r3", "joy-r3", "left-h1-r3"):
        t = f"{L1}[{case}]"
        theirs = next((r for r in done if r["page"] == "dev" and r["test"] == t and r["word"] == "FAILED" and r["row"]), None)
        if not theirs:
            print("NO TEST (dev's own run): none that failed, with its numbers:", t)
            continue
        out.append(("dev's own run", t, "P1: way", says([{**theirs, "page": "branch"} if r["page"] == "branch" and r["test"] == t else r for r in done], t)))
    all_of = lambda t: f" {sum(r['page'] == 'branch' and r['test'] == t for r in done)} failed"        # noqa: E731
    left, search = f"{L1}[left-r1]", f"{F1}[h1-r3]"
    pose = statistics.median(r["row"]["came"][KNOWN_KIND][1] for r in done if r["page"] == "dev" and r["test"] == KNOWN and r["row"])
    p3, p4 = f"{P3}[press-h1]", f"{P4[0]}[alone]"
    for what, test, name, change in [
            ("P1, the way", left, "P1: way", lambda r: r.update(way=0.96 * r["way"] - 1)),
            ("P2, a kind", left, "P2: no /depth", lambda r: r["came"].pop("/depth")),
            ("P2, all reads", left, " reads, dev", lambda r: [v.__setitem__(0, 1) for v in r["came"].values()]),
            ("P2, the first at r3", f"{L1}[left-r3]", "P2: first /frame", lambda r: r["came"]["/frame"].__setitem__(1, 30000)),
            ("P2, the frames", f"{L1}[left-r2]", " frames, dev", lambda r: r["came"]["/frame"].__setitem__(0, 1)),
            ("P2, lost contact", left, "P2: lost contact", lambda r: r.update(lost=["Lost contact"])),
            ("F1, statuses", search, " statuses, dev", lambda r: r.update(status=5)), ("F1, the gap", search, "between two statuses", lambda r: r.update(status_gap=3701)),
            ("F1, no gap", search, "None between two statuses", lambda r: r.update(status_gap=None)),
            ("P2, the known miss at another case", f"{L1}[left-r3]", "P2: first /world/pose", lambda r: r["came"]["/world/pose"].__setitem__(1, 30000)),
            ("P2, the known miss 1 ms too late", KNOWN, "P2: first /world/pose", lambda r: r["came"][KNOWN_KIND].__setitem__(1, pose + 5001)),
            ("P1, at the known case", KNOWN, "P1: way", lambda r: r.update(way=0.9 * r["way"])),
            ("P2, another kind at the known case", KNOWN, "P2: first /depth", lambda r: r["came"]["/depth"].__setitem__(1, 30000)),
            ("P3", p3, "P3: lost", lambda r: r.update(lost_after=r["lost_after"] + 3000)),
            ("P4", p4, "P4: first_post", lambda r: r.update(first_post_ms=r["first_post_ms"] + 200))]:
        out.append((what, test, name, says(with_row(test, change), test)))
    failed = [{**r, "word": "FAILED"} if r["page"] == "branch" and r["test"] == S8[0] else r for r in done]
    out.append(("a run that fails", S8[0], all_of(S8[0]), says(failed, S8[0])))
    out.append(("a run that is not there", S8[1], "NOT MET", says([r for r in done if r["test"] != S8[1]], S8[1])))
    out.append(("no measure", left, "rows of dev's page", says([r for r in done if (r["page"], r["test"]) != ("dev", left)], left)))
    quick = quick_of(left)
    out.append(("no quick press", left, "rows of the quick press", says([r for r in done if (r["page"], r["test"]) != ("branch", quick)], left)))
    if not once:
        three = [{**r, "voids": ["planted"] if r["n"] <= 3 else []} if r["page"] == "branch" and r["test"] == S8[0] else r for r in done]
        out.append(("three voids of 20", S8[0], " 3 void", says(three, S8[0])))
    wrong = 0
    for what, test, name, line in out:
        good = says(done, test).startswith("met")
        caught = line.startswith("NOT MET") and name in line
        wrong += not (good and caught)
        print("called bad" if good and caught else "NO TEST, it misses a bar as it stands" if not good else "PASSED AS GOOD",
              f"({what}):", line[:260])
    return wrong


def watch_the_clock(log):
    """A machine that stood still during a run is evidence, not an excuse: it is written down."""
    last = time.time()
    while True:
        time.sleep(1)
        now = time.time()
        if now - last > 5:
            print(json.dumps({"gap_s": round(now - last, 1), "at": round(now)}), file=log, flush=True)
        last = now


def trees(record):
    """What the runs on record ran on, and each time the machine stood still."""
    heads, gaps = [r for r in record if "commit" in r], [r["gap_s"] for r in record if "gap_s" in r]
    on = sorted({(r["commit"], r["dev_page"], r["once"], r["dirty"]) for r in heads})
    return [f"the driver was started {len(heads)} times"] + [f"on {c[:9]}, dev's page {d}{', each once' if o else ''}{', NOT CLEAN' if x else ''}" for c, d, o, x in on] + [
        f"the machine stood still {len(gaps)} times, s: {gaps}"]


def main():
    new, s, alone, p = cases()
    every = new + s + alone + p
    measure = [t for t in new if name_of(t) not in S23]
    if sys.argv[1] == "--list":
        print(*every, sep="\n")
        print(f"{len(every)} cases; {20 * (len(new) + len(s) + len(alone)) + 10 * len(measure) + 20 * len(p)} runs")
        return 0
    folder, once = pathlib.Path(sys.argv[1]).resolve(), "--once" in sys.argv
    folder.mkdir(parents=True, exist_ok=True)
    book = folder / "runs.jsonl"
    record = [json.loads(x) for x in book.read_text().splitlines()] if book.exists() else []
    done = [r for r in record if "test" in r]
    if "--bad" in sys.argv:
        return bad_rows(done, every, any(r.get("once") for r in record))
    if "--judge" in sys.argv:
        say, bad = judge(done, every, any(r.get("once") for r in record))
        say += trees(record)
        print("\n".join(say))
        return min(bad, 100)
    commit = sys.argv[2]
    head, dirty = [subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
                   for a in (("rev-parse", "HEAD"), ("status", "--short", "--untracked-files=no"))]
    if dirty:
        sys.exit("the tree is not clean:\n" + dirty)
    other = {(r["commit"], r["dev_page"], r["once"]) for r in record if "commit" in r} - {(head, commit, once)}
    if other:
        sys.exit(f"this folder has runs of {other}: take a new one")
    git = lambda *a, cwd=ROOT: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()   # noqa: E731
    if not (folder / "dev").exists():
        git("worktree", "add", "--detach", str(folder / "dev"), "HEAD")
        git("rm", "-rq", "web-twin", "service/static", cwd=folder / "dev")
        git("checkout", commit, "--", "web-twin", "service/static", cwd=folder / "dev")
    # A start that was cut off leaves the branch's own page there.
    if git("rev-parse", "HEAD", cwd=folder / "dev") != head or git("diff", commit, "--", "web-twin", "service/static", cwd=folder / "dev") \
            or git("diff", "HEAD", "--stat", "--", ".", ":!web-twin", ":!service/static", cwd=folder / "dev"):
        sys.exit(f"{folder / 'dev'} is not {head[:9]} with the page of {commit}: remove it")
    log = book.open("a")
    print(json.dumps({"commit": head, "dirty": dirty, "dev_page": commit,
                      "once": once, "at": round(time.time()), "on_record": len(done)}), file=log, flush=True)
    for what in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(what) is not signal.SIG_IGN:                 # `nohup` keeps its meaning
            signal.signal(what, lambda *_: sys.exit("stopped"))
    threading.Thread(target=watch_the_clock, args=(log,), daemon=True).start()

    def times(n, page, tests):
        return [(page, t, i, folder) for i in range(1, (1 if once else n) + 1) for t in tests]
    for wide, jobs in [(3, times(20, "branch", new) + times(10, "dev", measure)), (4, times(20, "branch", s)),
                       (1, times(20, "branch", alone) + times(10, "branch", p) + times(10, "dev", p))]:
        def left(jobs=jobs):
            """Not run yet; and one more for each void run, also of a command that was cut off."""
            word = {(r["page"], r["test"], r["n"]): r["word"] for r in done}
            again = [] if once else [(p, t, n + 100, f) for p, t, n, f in jobs if word.get((p, t, n)) == "void"]
            return [j for j in jobs + again if j[:3] not in word]
        with concurrent.futures.ThreadPoolExecutor(wide) as pool:
            under_way = {}
            try:
                while left():
                    under_way = {pool.submit(one, j): j[:3] for j in left()}
                    for got in concurrent.futures.as_completed(under_way):
                        r = got.result()         # each as it ends: a slow one hides no other
                        print(json.dumps(r), file=log, flush=True)
                        done.append(r)
            except BaseException:                # stopped: no more is begun, and what is under way ends unrecorded
                for what in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                    signal.signal(what, signal.SIG_IGN)
                pool.shutdown(wait=False, cancel_futures=True)
                # What had ended is kept, or a run that failed would be made again.
                have = {(r["page"], r["test"], r["n"]) for r in done}
                for f, key in under_way.items():
                    if f.done() and not f.cancelled() and not f.exception() and key not in have:
                        print(json.dumps(f.result()), file=log, flush=True)
                with LOCK:
                    STOPPED.set()
                    for pid in list(LIVE):
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(pid, signal.SIGKILL)
                raise
    say, bad = judge(done, every, once)
    log.flush()
    say += trees([json.loads(x) for x in book.read_text().splitlines()])
    (folder / "summary.txt").write_text("\n".join(say) + "\n")
    print("\n".join(say), flush=True)
    return min(bad, 100)


if __name__ == "__main__":
    sys.exit(main())
