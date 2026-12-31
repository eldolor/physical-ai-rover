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
fewer than two were open, by the browser's record, is a turn never sent, unless (1) or (3) explains it.
"""
import concurrent.futures
import contextlib
import copy
import json
import os
import pathlib
import re
import signal
import subprocess
import sys

LEFT_MS, STOP_LEFT_MS, STOP_HAD_MS = 200, 100, 150
SAID_MS, ANSWER_MS, MORE_TRIES, NEW_IN_A_CASE = 100, 100, 5, 3         # M194: a refused tap; lost clicks
TWO_OPEN = re.compile(r"not sent: 2 commands are still open")
CASES = [f"test_the_stop_goes_at_once[{c}]" for c in ("home-touch", "home-key", "goals", "bar-search")] + [
    "test_the_first_stop_over_one_address[h1-turns]"]


# ---------- in pytest: one line a try ----------

# Listens and changes nothing. At a click: whether the page was connected (it hides its hint to connect then), and what
# its header said, and what the click hit: the test takes the button's place once, before the first tap. Of a log entry: the title too, where the reason is. The entry itself says "NOT SENT" for two reasons.
WATCH = """() => {
  window.voidClicks = []; window.voidWords = [];
  window.addEventListener('click', (e) => window.voidClicks.push([e.timeStamp,
    document.getElementById('drive-connect-hint').style.display === 'none', document.getElementById('header-conn-text').textContent,
    (e.target.closest('button') || {}).id || e.target.id || e.target.tagName + '.' + e.target.className]), true);
  new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => { if (n.nodeType === 1 && n.matches('.entry'))
    window.voidWords.push([performance.now(), n.textContent, n.title]); }))).observe(document.getElementById('log'), {childList: true});
}"""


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
    first = min(clicks, default=at) - 0.001
    words = [[since(t), w, title] for t, w, title in p.said("voidWords", first) if t <= at]
    shown = {since(t): (on, head, hit) for t, on, head, hit in p.said("voidClicks", first)}

    at_click = lambda c: next((v for k, v in shown.items() if abs(k - c) <= 0.2), (None, None, None))         # noqa: E731
    for t in turns:
        t["hit"] = None if t["tap"] is None else at_click(t["tap"])[2]

    def nothing(c):
        """A click that sent nothing."""
        mine = at_click(c)
        return {"tap": c, "open": sum(t["asked"] < c and (t["over"] is None or t["over"] > c) for t in turns),
                "answer_before": min((round(c - t["over"], 1) for t in turns if t["over"] is not None and t["over"] <= c), default=None),
                "said": [f"{w} | {title}" for x, w, title in words if 0 <= x - c <= SAID_MS], "connected": mine[0], "header": mine[1], "hit": mine[2],
                "permission_open": any(a["path"].endswith(("/action", "/world/goal")) and a["asked"] <= c and (a["over"] is None or a["over"] > c)
                                       for a in asks)}
    stop = next((r for r in sorted(p.net.by.values(), key=lambda r: r["asked"])
                 if r["m"] == "POST" and r["p"].endswith("/stop") and "/mission" not in r["p"] and r["asked"] >= at - 0.001), None)
    brain = next((r for r in sorted(p.net.by.values(), key=lambda r: r["asked"])
                  if r["m"] == "POST" and r["p"].endswith("/mission/stop") and r["asked"] >= at - 0.001), None)
    row = {"page": page, "test": name, "void": void, "pressed": len(clicks), "turns": turns,
           "mission_stop": brain and {"asked": since(brain["asked"]), "left": since(brain["left"])}, "permissions": asks, "at_the_server_only": more, "page_said": words,
           "sent_nothing": [nothing(since(c)) for c in free],
           "stop": None if stop is None else {"asked": since(stop["asked"]), "left": since(stop["left"]), "server_had": since(served(stop).get("t"))}}
    with open(os.environ["VOID_TRIES"], "a") as f:
        f.write(json.dumps(row) + "\n")


def pytest_runtest_setup(item):
    m = item.module
    if "VOID_TRIES" not in os.environ or getattr(m, "_void_tries", False):
        return
    m._void_tries, judged, rest, begin = True, m.void_unless, m.Page.rest, m.Page.__init__

    def init(p, *a, **k):
        begin(p, *a, **k)
        p.page.evaluate(WATCH)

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
                who = os.environ["PYTEST_CURRENT_TEST"].split("::")[1].split(" ")[0], "dev" if m.ROOT.name == "dev" else "branch"
                try:
                    write(p, *who)
                except Exception as e:           # it must not turn a run that passed into one that failed
                    with open(os.environ["VOID_TRIES"], "a") as f:
                        f.write(json.dumps({"page": who[1], "test": who[0], "void": p.void_at[1], "fault": repr(e)}) + "\n")
        finally:
            rest(p)
    m.void_unless, m.Page.rest, m.Page.__init__ = void_unless, end, init


# ---------- the reading ----------

def refused(c):
    """M194 (1): the page said at that tap that two were open, and an earlier turn's answer had come at most 100 ms before it."""
    return any(TWO_OPEN.search(w) for w in c["said"]) and c["answer_before"] is not None and c["answer_before"] <= ANSWER_MS


def missed(row):
    """(3): the clicks that hit something other than their own control, whether they sent something or not."""
    own = "world-map" if "[goals]" in row["test"] else "btn-left"
    return [(c["tap"], c["hit"], c.get("said")) for c in row["sent_nothing"] + row["turns"] if c.get("hit") not in (None, own)]


def unexplained(row):
    """The clicks that sent nothing with fewer than two open, as they followed one another. Not those that (1) explains, nor (3)'s."""
    off = {tap for tap, *_ in missed(row)}
    clicks = sorted([(t["tap"], None) for t in row["turns"] if t["tap"] is not None] + [(c["tap"], c) for c in row["sent_nothing"]], key=lambda x: x[0])
    runs = [[]]
    for _, c in clicks:
        if c and c["tap"] in off:
            continue
        if c and c["open"] < 2 and not refused(c):
            runs[-1].append(c)
        elif runs[-1]:
            runs.append([])
    return [x for x in runs if x]


def lost(row):
    """(2); and by (3) one click that missed its control is enough."""
    return any(len(x) >= 2 for x in unexplained(row)) or bool(missed(row))


def read(row):
    """[what is not as (a) and (b) say] of a void try; and its widest times."""
    # By its tap too: one that was tapped before the press and asked after it is a turn that went late.
    # Not a request of another control, that a click which missed has sent.
    off = {tap for tap, *_ in missed(row)}
    before, bad = [t for t in row["turns"] if (t["asked"] < 0 or (t["tap"] is not None and t["tap"] < 0)) and (t["tap"] is None or t["tap"] not in off)], []
    if not re.fullmatch(r"\d+ taps were open", row["void"] or "") or row["pressed"] < 8:
        bad.append(f"void for another reason: {row['void']}, {row['pressed']} clicks")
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
    never = [c for x in unexplained(row) for c in x]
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
            # A run that failed, or a search that ended by itself before the STOP, is no fault of the probe.
            tries = sum((r["word"] != "void") + sum(not v.startswith("the search ended") for v in r["voids"]) for r in ended if r["word"] != "FAILED")
            if not ended or not of or len(of) < tries or any("fault" in r for r in of):
                out.append(f"{page} {case}: {len(of)} tries of {tries}, {len(ended)} runs; {[r['fault'] for r in of if 'fault' in r]}")
            for r in (r for r in of if "fault" not in r):
                if not r["stop"] or r["stop"]["asked"] is None:
                    out.append(f"{page} {case}: no STOP")
                if not any(None not in t.values() for t in r["turns"]) :
                    out.append(f"{page} {case}: {len(r['turns'])} turns, none with all its times")
                if any(None in (c["connected"], c["hit"]) for c in r["sent_nothing"]) or any(t["tap"] is not None and t["hit"] is None for t in r["turns"]):
                    out.append(f"{page} {case}: a click without whether the page was connected, or what it hit")
                if "h1-turns" in case and not r["permissions"]:
                    out.append(f"{page} {case}: no permission request")
    if not any(r.get("page_said") for r in rows):            # in one try none is a result: the page was silent
        out.append("no word of the page in any try")
    return out


def tell(rows, runs):
    out, held = [], True
    for r in rows:
        if "fault" in r:
            held = False
            out.append(f"NOT WRITTEN: {json.dumps(r)}")
    rows = [r for r in rows if "fault" not in r]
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
            out.append(f"  {'as (a) and (b) say' if not bad else 'NOT AS THEY SAY'} {r['test']} \"{r['void']}\"{', WITH A CLICK THAT MISSED ITS CONTROL' if missed(r) else ''} {json.dumps(times)} {'; '.join(bad)}")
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
    # M194 (2), void or not.
    count = {page: {case: [r for r in rows if (r["page"], r["test"]) == (page, case) and lost(r)] for case in {r["test"] for r in rows}}
             for page in ("branch", "dev")}
    new, old = [sum(map(len, count[page].values())) for page in ("branch", "dev")]
    out.append(f"tries with lost clicks: {new} on the new page, {old} on dev's")
    for page in count:
        for case, of in sorted(count[page].items()):
            if of:
                out.append(f"  {page}, {len(of)}: {case}")
        for r in rows:
            if r["page"] == page and missed(r):
                out.append(f"  {page} {r['test']}{', void' if r['void'] else ''}: clicks that missed their control (ms, what they hit, the page's words) {json.dumps(missed(r))}")
            for x in unexplained(r) if r["page"] == page else []:
                out.append(f"  {page} {r['test']}{', void' if r['void'] else ''}: {'lost clicks' if len(x) > 1 else 'one click'} {json.dumps(x)}")
    # Beside the reading, and with no limit: clicks that sent nothing and of which the page said nothing, however many were open.
    for page in count:
        dumb = [(r["test"], [(c["tap"], c["open"], c.get("hit")) for c in r["sent_nothing"] if not c["said"]]) for r in rows if r["page"] == page]
        dumb = [x for x in dumb if x[1]]
        out.append(f"{page}: {len(dumb)} tries with clicks that the page did not answer in any way, whatever was open; (tap, open, what it hit):")
        out += [f"  {t} {c}" for t, c in dumb]
    over = [case for case in count["branch"] if len(count["branch"][case]) >= NEW_IN_A_CASE and not count["dev"][case]]
    if new - old >= MORE_TRIES or over:
        held = False
        out.append(f"THE LOST CLICKS REACH A LIMIT: {new} against {old}; {MORE_TRIES} more are too many, or {NEW_IN_A_CASE} in a case where dev has none: {over}")
    out.append("(a) and (b) hold for every void try on the new page, and no limit is reached" if held and void else
               "no void try on the new page, and no limit is reached" if held else "THEY DO NOT HOLD: stop, and send the times")
    return out, held


def planted(rows, runs):
    good = next((r for r in rows if r["page"] == "branch" and r["void"] and "fault" not in r and "[goals]" not in r["test"] and not missed(r) and not read(r)[0]), None)
    if good is None:
        print("no void try here to plant faults in; void-tries/planted/ has made-up ones")
        return 2
    gone = lambda r: next(t for t in [t for t in r["turns"] if t["asked"] < 0][-2:] if t["over"] is not None and t["over"] <= 0)   # noqa: E731
    tap = {"tap": -100, "open": 1, "said": ["#9 LEFT 90 [NOT SENT] | LEFT 90 not sent: 2 commands are still open."], "answer_before": 12,
           "connected": True, "header": "Connected", "permission_open": False, "hit": "btn-left"}
    aside = {**tap, "said": [], "answer_before": None, "hit": "DIV.dpad"}
    look = {**aside, "open": 2, "hit": "btn-look-left", "said": ["#9 LOOK_LEFT [NOT SENT] | LOOK_LEFT not sent: 2 commands are still open."]}
    alone = [{"page": "branch", "test": good["test"], "word": "ok", "voids": [good["void"]]}]
    faults = {"a turn that left late": lambda r: gone(r).update(tap=gone(r)["left"] - 201),
              "a turn never sent": lambda r: r["sent_nothing"].append({**tap, "said": [], "answer_before": None}),
              "a refused tap without the page's words": lambda r: r["sent_nothing"].append({**tap, "said": []}),
              "a refused tap 101 ms after the answer": lambda r: r["sent_nothing"].append({**tap, "answer_before": 100.1}),
              "a look in the missing turn's place": lambda r: (gone(r).update(hit="btn-look-left"), r.update(turns=[t for t in r["turns"] if t["asked"] < 0][-2:])),
              "a turn asked after the press": lambda r: r["turns"].append({"tap": -50, "asked": 160, "left": 170, "over": None, "server_had": 171, "server_ended": None}),
              "a void for another reason": lambda r: r.update(void="the page had 7 of 8 presses"),
              "a click that never came": lambda r: r.update(pressed=7),
              "a turn only the server knows": lambda r: r["at_the_server_only"].append({"path": "/action", "had": -900, "ended": -5}),
              "one turn alone": lambda r: r.update(turns=r["turns"][-1:]),
              "the missing one not ended": lambda r: gone(r).update(server_ended=5),
              "its end not known": lambda r: gone(r).update(server_ended=None),
              "a STOP that left late": lambda r: r["stop"].update(left=101),
              "a STOP that came late": lambda r: r["stop"].update(server_had=151),
              "no STOP": lambda r: r.update(stop=None)}
    wrong = 0
    for what, change in faults.items():
        bad = copy.deepcopy(good)
        change(bad)
        said = tell([bad], alone)[1]             # alone, or another bad row would tell for it
        wrong += said
        print("MISSED" if said else "told", what, read(bad)[0])
    twice = {**copy.deepcopy(good), "void": None, "sent_nothing": [{**tap, "tap": x, "said": [], "answer_before": None} for x in (-1210, -1205)]}
    theirs = lambda n, page, case: [{**twice, "page": page, "test": case} for _ in range(n)]        # noqa: E731
    explained = {**copy.deepcopy(good), "sent_nothing": [tap]}
    for what, some, wants in [
            ("a void that no try has", None, False),
            ("a try that was not written", [{"page": "branch", "test": "a", "void": None, "fault": "KeyError"}], False),
            ("5 tries more than dev's", theirs(6, "branch", "a") + theirs(1, "dev", "a"), False),
            ("3 in a case where dev has none", theirs(3, "branch", "a") + theirs(3, "dev", "b"), False),
            ("4 tries more than dev's pass", theirs(5, "branch", "a") + theirs(1, "dev", "a"), True),
            ("2 in a case where dev has none pass", theirs(2, "branch", "a"), True),
            ("a void try with a click that missed its control is no turn never sent", [{**copy.deepcopy(good), "sent_nothing": [aside]}], True),
            ("3 tries with one silent click that missed, where dev has none", [{**twice, "sent_nothing": [aside]}] * 3, False),
            ("3 tries with one click answered as Look left, where dev has none", [{**twice, "sent_nothing": [look]}] * 3, False),
            ("3 tries with a click that sent another control's request, where dev has none",
             [{**twice, "sent_nothing": [], "turns": [{**good["turns"][-1], "hit": "btn-look-left"}]}] * 3, False),
            ("2 such tries pass", [{**twice, "sent_nothing": [aside]}] * 2, True),
            ("a refused tap that (1) explains passes", [explained], True),
            ("one lost click each in 5 tries that are not void passes", [{**twice, "sent_nothing": twice["sent_nothing"][:1]}] * 5, True),
            ("5 tries with a tap that (1) explains between two lost clicks pass",
             [{**twice, "sent_nothing": [twice["sent_nothing"][0], {**tap, "tap": -1207}, twice["sent_nothing"][1]]}] * 5, True)]:
        got = tell([] if some is None else some if some[0]["void"] else [good] + some, alone)[1]
        wrong += got != wants
        print("told" if got == wants else "MISSED", what)
    if not tell([good], alone)[1]:
        sys.exit("the good row does not pass by itself: these say nothing")
    return wrong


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
