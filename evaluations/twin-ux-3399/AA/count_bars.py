"""3.399.AA's counted run: each test of bars 1 to 14, 20 times, each a pytest of its own, four at a time.

python evaluations/twin-ux-3399/AA/count_bars.py <folder for each run's whole text>
python evaluations/twin-ux-3399/AA/count_bars.py --list

A run whose press missed its window (PressMissed, raised from the press's own time, before any
request is read) is made again, at most 2 for the 20 of a case. A third fails the case. The test file's own
second tries are off here (PICAR_PRESS_ONCE), so each run is one try. Every run
stays in the folder and in runs.txt. The five strict xfails of 3.399.AB are not in it.
"""
import collections
import concurrent.futures
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
NEW, STATUS = "tests/test_ui_second_tap_3399.py", "tests/test_ui_twin_status_3399.py"
RUNS, AGAIN = 20, 2
BARS, CASES = {*map(str, range(1, 15)), "6b", "11b", "11c"}, 67


def cases():
    """(bar, test id): by the headings of the new test file, and bars 1 and 12 on dev's own two tests."""
    bar, of = None, {}
    for line in (ROOT / NEW).read_text().splitlines():
        if head := re.match(r"# -+ (?:bar (\w+))?", line):
            bar = head[1]
        elif (test := re.match(r"def (test_\w+)", line)) and bar:
            of[test[1]] = bar
    got = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", NEW, STATUS], cwd=ROOT,
                         capture_output=True, text=True)
    of.update(test_a_second_tap_on_a_stop_the_autopilot_missed_starts_no_search="1",
              test_a_stop_that_reached_neither_server_is_tapped_again_and_ends_the_search="12")
    names = {i: i.split("::")[1].split("[")[0] for i in got.stdout.splitlines() if "::" in i}
    lost = set(of) - set(names.values()), BARS ^ set(of.values())
    if got.returncode or any(lost) or len([n for n in names.values() if n in of]) != CASES:
        sys.exit(f"not every bar's tests are there: exit {got.returncode}, {lost}\n{got.stdout[-500:]}{got.stderr[-500:]}")
    return [(of[name], i) for i, name in names.items() if name in of]


def one(job):
    bar, test, n, folder = job
    r = subprocess.run([sys.executable, "-m", "pytest", test, "-q", "-rA", "-p", "no:cacheprovider", "--tracing", "off"],
                       cwd=ROOT, env={**os.environ, "PICAR_PRESS_ONCE": "1"}, capture_output=True, text=True)
    text = r.stdout + r.stderr
    (folder / (re.sub(r"\W+", "_", test.split("::")[1]) + f"-{n:02}.txt")).write_text(text)
    missed = r.returncode != 0 and re.search(r"^E +.*PressMissed", text, re.M) is not None
    ok = r.returncode == 0 and re.search(r"^1 passed", text, re.M) is not None
    return bar, test, n, "missed" if missed else "ok" if ok else "FAILED", re.findall(r"^PRESS .*", text, re.M)


def main():
    todo = cases()
    if sys.argv[1] == "--list":
        for bar, test in todo:
            print(bar, test)
        print(len(todo), "tests,", len(todo) * RUNS, "runs")
        return 0
    folder = pathlib.Path(sys.argv[1])
    folder.mkdir(parents=True)
    ok, missed, failed = collections.Counter(), collections.Counter(), collections.Counter()
    with (folder / "runs.txt").open("w") as log, concurrent.futures.ThreadPoolExecutor(4) as pool:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout
        print("commit", commit.strip(), file=log)
        jobs = [(bar, test, n, folder) for n in range(1, RUNS + 1) for bar, test in todo]
        while jobs:
            again = []
            for bar, test, n, word, press in pool.map(one, jobs):
                print(f"bar {bar} run {n} {word} {test} {press}", file=log, flush=True)
                {"ok": ok, "missed": missed, "FAILED": failed}[word][test] += 1
                if word == "missed" and missed[test] <= AGAIN:
                    again.append((bar, test, RUNS + missed[test], folder))
            jobs = again
        bad = 0
        for bar, test in todo:
            good = ok[test] == RUNS and not failed[test] and missed[test] <= AGAIN
            bad += not good
            print(f"{'met' if good else 'NOT MET'} bar {bar} {ok[test]} of {RUNS}, {failed[test]} failed,"
                  f" {missed[test]} made again: {test}", file=log)
        print(f"{len(todo) - bad} of {len(todo)} cases met", file=log)
    print((folder / "runs.txt").read_text()[-9000:])
    return bad


if __name__ == "__main__":
    sys.exit(main())
