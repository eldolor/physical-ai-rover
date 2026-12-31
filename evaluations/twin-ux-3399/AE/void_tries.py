# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AE, after the count: why a try of the eight-turn scene is void. Uncounted (M193).

    python evaluations/twin-ux-3399/AE/void_tries.py <folder> b59ad7ef9    the set: 5 cases, 20 runs each on both pages
    python evaluations/twin-ux-3399/AE/void_tries.py <folder> --read       the reading again, from the rows
    python evaluations/twin-ux-3399/AE/void_tries.py <folder> --bad        planted faults, each must be told

After one run of each case on each page the set stops by itself if the probe did not write what it should.

The tests are the counted ones, run by `count_bars.py`'s own `one()`, four at a time. In pytest this file is a plugin
(`PYTEST_PLUGINS`): before a try's page closes it writes that try to `VOID_TRIES`, void or not. It does nothing before
the STOP's press. It waits after a void one, so that its STOP and its turns are over and have their times.

The reading (the section has the words): a turn is a request that a tap sent, and its tap is the last click before it
that sent no other. "Both turns" are the last two that were asked before the press. A click that sent nothing while
fewer than two were open, by the browser's record, is a turn never sent.
"""
import concurrent.futures
import contextlib
import copy
import json
import os
import pathlib
import signal
import subprocess
import sys

LEFT_MS, STOP_LEFT_MS, STOP_HAD_MS = 200, 100, 150
CASES = [f"test_the_stop_goes_at_once[{c}]" for c in ("home-touch", "home-key", "goals", "bar-search")] + [
    "test_the_first_stop_over_one_address[h1-turns]"]


# ---------- in pytest: one line a try ----------

def write(p, name, page):
    """Every tap and the STOP of this try, in ms from the STOP's press."""
    at, void = p.void_at
    since = lambda t: None if t is None else round(1000 * (t - at), 1)            # noqa: E731
    tap = lambda r: r["m"] == "POST" and r["p"].endswith(("/action", "/world/goal"))        # noqa: E731
    theirs, clicks = [r for r in p.s.rows["robot"] if r["m"] == "POST" and r["t"] >= p.t0 and r["driver"] == "twin-dpad"], sorted(p.pressed)

    def served(r):
        got = next((x for x in theirs if r["p"].endswith(x["p"]) and r["asked"] - 0.002 <= x["t"] <= (r["over"] or 9e9) + 0.002), None)
        if got:
            theirs.remove(got)
        return got or {}
    turns, free = [], list(clicks)
    for r in sorted((r for r in p.net.by.values() if tap(r)), key=lambda r: r["asked"]):
        mine, there = max((c for c in free if c <= r["asked"] + 0.001), default=None), served(r)
        if mine is not None:
            free.remove(mine)
        turns.append({"tap": since(mine), "asked": since(r["asked"]), "left": since(r["left"]), "over": since(r["over"]),
                      "server_had": since(there.get("t")), "server_ended": since(there.get("end"))})
    # Over a second address the browser asks permission first (OPTIONS). What the server had that no turn here accounts for
    # is told too, and the page's own words: a tap that waits before it is a request is in none of the rows above.
    asks = [{"path": r["p"], "asked": since(r["asked"]), "left": since(r["left"]), "over": since(r["over"]), "failed": r.get("failed")}
            for r in sorted(p.net.by.values(), key=lambda r: r["asked"])
            if r["m"] == "OPTIONS" and r["p"].endswith(("/action", "/world/goal", "/stop"))]
    more = [{"path": r["p"], "had": since(r["t"]), "ended": since(r.get("end"))} for r in theirs if r["p"] in ("/action", "/world/goal")]
    words = [[since(t), w] for t, w, *_ in p.said("logged", min(clicks, default=at) - 0.001) if t <= at]
    stop = next((r for r in sorted(p.net.by.values(), key=lambda r: r["asked"])
                 if r["m"] == "POST" and r["p"].endswith("/stop") and "/mission" not in r["p"] and r["asked"] >= at - 0.001), None)
    row = {"page": page, "test": name, "void": void, "turns": turns, "permissions": asks, "at_the_server_only": more, "page_said": words,
           "sent_nothing": [{"tap": since(c), "open": sum(t["asked"] < since(c) and (t["over"] is None or t["over"] > since(c)) for t in turns)}
                            for c in free],
           "stop": None if stop is None else {"asked": since(stop["asked"]), "left": since(stop["left"]), "server_had": since(served(stop).get("t"))}}
    with open(os.environ["VOID_TRIES"], "a") as f:
        f.write(json.dumps(row) + "\n")


def pytest_runtest_setup(item):
    m = item.module
    if "VOID_TRIES" not in os.environ or getattr(m, "_void_tries", False):
        return
    m._void_tries, judged, rest = True, m.void_unless, m.Page.rest

    def void_unless(p, at):
        p.void_at = (at, None)
        try:
            judged(p, at)
        except m.Void as why:
            p.void_at = (at, str(why))
            raise

    def end(p):
        try:
            if hasattr(p, "void_at"):
                until = m.now() + 6
                while p.void_at[1] and m.now() < until and any(r["m"] == "POST" and not r["over"] for r in p.net.by.values()):
                    p.page.wait_for_timeout(50)
                write(p, os.environ["PYTEST_CURRENT_TEST"].split("::")[1].split(" ")[0], "dev" if m.ROOT.name == "dev" else "branch")
        finally:
            rest(p)
    m.void_unless, m.Page.rest = void_unless, end


# ---------- the reading ----------

def read(row):
    """[what is not as (a) and (b) say] of a void try; and its widest times."""
    before, bad = [t for t in row["turns"] if t["asked"] < 0], []
    two, stop = before[-2:], row["stop"] or {}
    if len(two) < 2:
        bad.append(f"{len(two)} turns were sent before the press")
    late = [None if None in (t["tap"], t["left"]) else round(t["left"] - t["tap"], 1) for t in two]
    if any(x is None or x > LEFT_MS for x in late):
        bad.append(f"(a) the turns left {late} ms after their taps")
    ends = [t["server_ended"] for t in two if t["over"] is not None and t["over"] <= 0]
    if not ends or any(x is None or x >= 0 for x in ends):
        bad.append(f"(a) the missing turn ended at the server at {ends} ms")
    if row["at_the_server_only"]:
        bad.append(f"(a) cannot be read: turns the browser's record has not: {row['at_the_server_only']}")
    never = [c for c in row["sent_nothing"] if c["open"] < 2]
    if never:
        bad.append(f"(a) a turn was never sent: {never}")
    for what, most in (("left", STOP_LEFT_MS), ("server_had", STOP_HAD_MS)):
        if stop.get(what) is None or stop[what] > most:
            bad.append(f"(b) the STOP: {what} {stop.get(what)} ms, at most {most}")
    return bad, {"late": late, "ended": ends, "stop_left": stop.get("left"), "stop_had": stop.get("server_had")}


def not_written(rows, runs):
    """Of the first runs, one of each case on each page: what the probe did not write. It says nothing of what was measured."""
    out = []
    for page in ("branch", "dev"):
        for case in CASES:
            of, ended = [r for r in rows if (r["page"], r["test"]) == (page, case)], [r for r in runs if (r["page"], r["test"]) == (page, case)]
            if not ended or len(of) != sum(1 + len(r["voids"]) for r in ended if r["word"] != "void") + sum(len(r["voids"]) for r in ended if r["word"] == "void"):
                out.append(f"{page} {case}: {len(of)} tries, and {len(ended)} runs with {sum(len(r['voids']) for r in ended)} voids")
            for r in of:
                if not r["stop"] or None in r["stop"].values():
                    out.append(f"{page} {case}: a time of the STOP is missing: {r['stop']}")
                if not r["turns"] or not r["page_said"]:
                    out.append(f"{page} {case}: {len(r['turns'])} turns, {len(r['page_said'])} words of the page")
                if "h1-turns" in case and not r["permissions"]:
                    out.append(f"{page} {case}: no permission request")
    return out


def tell(rows, runs):
    out, held = [], True
    for page in ("branch", "dev"):
        of = [r for r in rows if r["page"] == page]
        void = [r for r in of if r["void"]]
        words = [r["word"] for r in runs if r["page"] == page]
        out.append(f"{page}: {len(words)} runs, {words.count('ok')} passed, {words.count('void')} void twice, "
                   f"{words.count('FAILED')} failed; {len(of)} tries, {len(void)} void")
        told = sorted((r["test"], v) for r in runs if r["page"] == page for v in r["voids"])
        if told != sorted((r["test"], r["void"]) for r in void):         # one void before the press, of the search, has no times
            held = held and page != "branch"
            out.append(f"  NOT AS THEY SAY: the runs tell of these voids, and the tries of others: {told}")
        for r in void:
            bad, times = read(r)
            if page == "branch":
                held = held and not bad
            out.append(f"  {'as (a) and (b) say' if not bad else 'NOT AS THEY SAY'} {r['test']} \"{r['void']}\" {json.dumps(times)} {'; '.join(bad)}")
    if any(r["word"] == "FAILED" for r in runs if r["page"] == "branch"):
        held = False
        out.append("a run failed on the new page")
    void = [r for r in rows if r["page"] == "branch" and r["void"]]
    if void:
        t = [read(r)[1] for r in void]
        most = lambda v: max((x for x in v if x is not None), default=None)       # noqa: E731
        out.append(f"new page, void tries, widest: a turn left {most([x for y in t for x in y['late']])} ms after its tap; the missing one ended "
                   f"{most([x for y in t for x in y['ended']])} ms from the press; the STOP left after {most([y['stop_left'] for y in t])} ms, "
                   f"at the server after {most([y['stop_had'] for y in t])} ms")
    # What a late page would do without a void try is seen too.
    late = [round(t["left"] - t["tap"], 1) for r in rows if r["page"] == "branch" for t in r["turns"] if None not in (t["left"], t["tap"])]
    out.append(f"new page, all tries: {len(late)} turns left at most {max(late, default=None)} ms after their taps")
    # The same in tries that are not void: a finding of its own, on either page.
    for page in ("branch", "dev"):
        odd = [(r["test"], sum(c["open"] < 2 for c in r["sent_nothing"]), len(r["at_the_server_only"])) for r in rows if r["page"] == page
               and (r["at_the_server_only"] or any(c["open"] < 2 for c in r["sent_nothing"]))]
        out.append(f"{page}, all tries: {len(odd)} with a click that sent nothing while fewer than two were open, or a turn that the server alone knows {odd or ''}")
    out.append("(a) and (b) hold for every void try on the new page" if held and void else
               "no void try on the new page" if held else "THEY DO NOT HOLD: stop, and send the times")
    return out, held


def planted(rows, runs):
    good = next(r for r in rows if r["page"] == "branch" and r["void"] and not read(r)[0])
    gone = lambda r: next(t for t in [t for t in r["turns"] if t["asked"] < 0][-2:] if t["over"] is not None and t["over"] <= 0)   # noqa: E731
    alone = [{"page": "branch", "test": good["test"], "word": "ok", "voids": [good["void"]]}]
    faults = {"a turn that left late": lambda r: gone(r).update(tap=gone(r)["left"] - 201),
              "a turn never sent": lambda r: r["sent_nothing"].append({"tap": -100, "open": 1}),
              "a turn only the server knows": lambda r: r["at_the_server_only"].append({"path": "/action", "had": -900, "ended": -5}),
              "one turn alone": lambda r: r.update(turns=r["turns"][-1:]),
              "the missing one not ended": lambda r: gone(r).update(server_ended=5),
              "its end not known": lambda r: gone(r).update(server_ended=None),
              "a STOP that left late": lambda r: r["stop"].update(left=101),
              "a STOP that came late": lambda r: r["stop"].update(server_had=151),
              "no STOP": lambda r: r.update(stop=None)}
    missed = 0
    for what, change in faults.items():
        bad = copy.deepcopy(good)
        change(bad)
        said = tell([bad], alone)[1]             # alone, or another bad row would tell for it
        missed += said
        print("MISSED" if said else "told", what, read(bad)[0])
    lost = tell([], alone)[1]
    print("MISSED" if lost else "told", "a void that no try has")
    if not tell([good], alone)[1]:
        sys.exit("the good row does not pass by itself: these say nothing")
    return missed + lost


def main():
    import count_bars as c
    folder = pathlib.Path(sys.argv[1]).resolve()
    tries, book = folder / "tries.jsonl", folder / "runs.jsonl"
    load = lambda f: [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []            # noqa: E731
    if sys.argv[2] == "--bad":
        return planted(load(tries), load(book))
    if sys.argv[2] != "--read":
        git = lambda *a, cwd=c.ROOT: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()   # noqa: E731
        if folder.exists() or git("status", "--short", "--untracked-files=no"):
            sys.exit("a new folder and a clean tree, please")
        folder.mkdir(parents=True)
        git("worktree", "add", "--detach", str(folder / "dev"), "HEAD")          # as count_bars.py makes it
        git("rm", "-rq", "web-twin", "service/static", cwd=folder / "dev")
        git("checkout", sys.argv[2], "--", "web-twin", "service/static", cwd=folder / "dev")
        os.environ.update(PYTEST_PLUGINS="void_tries", PYTHONPATH=str(pathlib.Path(__file__).resolve().parent), VOID_TRIES=str(tries))

        def stopped(*_):                         # its servers and browsers too; the rows that ended are kept
            c.STOPPED.set()
            for pid in list(c.LIVE):
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(pid, signal.SIGKILL)
            os._exit(1)
        for what in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            if signal.getsignal(what) is not signal.SIG_IGN:
                signal.signal(what, stopped)
        with book.open("a") as log, concurrent.futures.ThreadPoolExecutor(4) as pool:
            for some in (range(1, 2), range(2, 21)):
                jobs = [(page, t, i, folder) for i in some for t in CASES for page in ("branch", "dev")]
                for got in concurrent.futures.as_completed([pool.submit(c.one, j) for j in jobs]):
                    print(json.dumps(got.result()), file=log, flush=True)
                gone = not_written(load(tries), load(book)) if 1 in some else []
                if gone:
                    sys.exit("stopped after the first 10 runs, the probe did not write:\n" + "\n".join(gone))
                print("the first 10 runs are written as they should be" if 1 in some else "the 200 runs are over", flush=True)
    out, held = tell(load(tries), load(book))
    if sys.argv[2] != "--read":
        (folder / "summary.txt").write_text(f"at {git('rev-parse', '--short=9', 'HEAD')}, dev's page {sys.argv[2]}\n" + "\n".join(out) + "\n")
    print("\n".join(out))
    return 0 if held else 1


if __name__ == "__main__":
    sys.exit(main())
