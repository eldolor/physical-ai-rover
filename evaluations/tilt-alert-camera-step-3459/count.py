# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.459.B's count, for the live bars of the section: the real robot server over the fake motor board (simulator).

    python evaluations/tilt-alert-camera-step-3459/count.py JOB ROWS.jsonl [--n N] [--same] [--plant P] [--lanes L]

JOB: `false` (bar 1), `stops` (2 and 3), `agree` (4), `gaps` (7), `noimu` (9), `health` (10 a), `moves` (11), and `judge`, which reads
a file again. Every one of them judges 10 (d) too. At most four pairs of servers run at a time: eight used up four cores. `--same`: old code on both sides, the control run before the count. `--plant`: one of
`served.py`'s faults in the new side, or `old`, the guard before 3.459, in its place. The old and the new side of a case
run in turn, each on a server of its own, side by side with the other lanes.

A run whose oldest IMU frame while no stop was on is 0.15 s or more is run again (`rerun` in the file, not in the bars).
"""
import argparse
import collections
import concurrent.futures
import json
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure as m  # noqa: E402

now, LONG, FAST, SLOW = time.monotonic, m.LONG, 270.0, 135.0
OLDEST = 0.15


def rig(side, a, drive="direct", dps=SLOW, driver="twin-dpad", **env):
    if side == "old" or a.same or a.plant == "old":
        return m.Rig(drive, dps, driver, GUARD="old", **env)
    return m.Rig(drive, dps, driver, GUARD="new", PLANT=a.plant or "", **env)


def sides(a):
    return ("old", "new")


def again(run, n, out, tag):
    """`n` runs that count; one on a slow machine, or one that `run` itself says did not test its case, is kept apart."""
    done = tries = 0
    while done < n and tries < 3 * n + 10:
        tries += 1
        row = {**tag, **run()}
        row["rerun"] = row.get("oldest_frame_s", 0) >= OLDEST or row.pop("void", False)
        done += not row["rerun"]
        out.append(row)


def common(x):
    return {"false": x["false"], "aside": x["aside"], "calls": x["calls"], "on_loop": x["on_loop"], "oldest_frame_s": round(x["age"], 3),
            "read_ms": round(x["read_ms"], 2)}


# ---- bar 1
FALSE = {"0.36 s": ("direct", FAST, 90), "0.67 s": ("direct", FAST, 180), "1.0 s": ("direct", SLOW, 135), "1.33 s": ("direct", SLOW, 180),
         "a servo that does not move": ("direct", 0.01, None), "two TILT_STEP 20": ("direct", SLOW, "tilt"), "a look on the fallback": ("fallback", SLOW, None)}


def false(name, a):
    drive, dps, deg = FALSE[name]
    r, out, way = rig("new", a, drive, dps), [], [1]

    def one():
        time.sleep(0.25)
        r.forget()
        if deg is None:
            r.look()
        elif deg == "tilt":
            for d in (20, -20):
                r.c.post("/action", json={"action": "TILT_STEP", "angle": d})
        else:
            way[0] = -way[0]
            r.c.post("/action", json={"action": "LOOK_STEP", "angle": way[0] * deg})
        time.sleep(0.15)
        x = r.seen()
        return {"step_s": round(x["look"][-1][1] - x["look"][0][0], 3), **common(x)}
    try:
        if deg not in (None, "tilt"):            # from one side to the other, and the 90s from the centre
            r.c.post("/action", json={"action": "LOOK_CENTER"})
            r.c.post("/action", json={"action": "LOOK_STEP", "angle": {90: 90, 180: 90, 135: 67}[deg]})
        again(one, a.n or 40, out, {"bar": "false", "case": name})
    finally:
        r.s.close()
    return out


# ---- bars 2 and 3
def stop_once(r, how, name):
    what, at, after = m.STOPS[name]
    r.imu("ok")
    time.sleep(0.5)
    r.forget()
    if what in ("turn", "straight"):
        r.way, t0, sent = -r.way, now(), False
        w = r.way * (0.1 if what == "straight" else 0.06) / r.s.r
        while now() < t0 + 1.4:
            if not sent and now() > t0 + 0.4:
                r.imu(how)
                sent = True
            r.c.post("/wheels", json={"left_rad_s": w if what == "straight" else -w, "right_rad_s": w})
            time.sleep(0.08)
        r.c.post("/wheels", json={"left_rad_s": 0, "right_rad_s": 0})
    elif what == "idle":
        time.sleep(0.2)
        r.imu(how)
        time.sleep(0.9)
    else:
        r.imu(how, **({} if at == "before" else {"at": at, "after_s": after}))
        time.sleep(after if at == "before" else 0)
        r.look()
        time.sleep(0.9)
    x = r.seen()
    last, st = x["last"][0], x["status"]
    ups = [round(t[0] - last, 3) for p, t in zip([[0, 0]] + st, st) if t[1] and not p[1]]
    return {"told_s": ups[-1] if ups and st[-1][1] else None, "alerts_s": ups, **common(x)}


def stops(case, a):
    (how, name), out = case, []
    rigs = {s: rig(s, a) for s in sides(a)}
    try:
        for _ in range(a.n or 20):
            for s, r in rigs.items():
                again(lambda: stop_once(r, how, name), 1, out, {"bar": "stops", "side": s, "how": how, "case": name})
    finally:
        for r in rigs.values():
            r.s.close()
    return out


# ---- bars 4 and 7
def gap_once(r, kind, gap, after_step):
    r.forget()
    if after_step:
        r.imu("imu", at="look", after_s=LONG - 0.3, for_s=gap)
        t = threading.Thread(target=r.look)
        t.start()
        time.sleep(LONG - 0.3)
        got = r.straight(kind)
        t.join()
    else:
        r.imu("imu", for_s=gap)
        time.sleep(0.3)
        got = r.straight(kind)
    time.sleep(0.7)
    x = r.seen()
    out = {**m.said(got), "tilt": bool(x["tilt"]), "agrees": m.agrees(x), **common(x)}
    if after_step:
        end = x["look"][-1][1]
        out.update(last_before_end_s=round(end - x["last"][0], 3), back_after_end_s=round(x["back"][0] - end, 3))
        out["void"] = not (out["last_before_end_s"] >= 0.26 and out["back_after_end_s"] >= 0.02)
    return out


AGREE = [(k, g, s) for g in (0.6, 0.4, 0.35) for k in ("verb", "wheels") for s in (True, False)]


def gaps(case, a, both=True):
    (kind, gap, after), out = case, []
    rigs = {s: rig(s, a) for s in (sides(a) if both else ("new",))}
    try:
        for _ in range(a.n or 20):
            for s, r in rigs.items():
                again(lambda: gap_once(r, kind, gap, after), 1, out, {"bar": "gaps" if both else "agree", "side": s, "kind": kind, "gap_s": gap, "after_step": after})
    finally:
        for r in rigs.values():
            r.s.close()
    return out


# ---- bar 9, 10 (a), 11
def noimu(_, a):
    r, out = rig("new", a, NO_IMU="1"), []

    def one():
        r.forget()
        r.look()
        x, t = r.seen(), r.c.get("/health").json()["tilt"]
        return {"state": t["state"], "unusable": t["unusable"], "ever": any(s[1] for s in x["status"]), **common(x)}
    try:
        again(one, a.n or 10, out, {"bar": "noimu"})
    finally:
        r.s.close()
    return out


def health(_, a):
    rigs, off, out = {s: rig(s, a) for s in sides(a)}, threading.Event(), []

    def looks(r):
        while not off.is_set():
            r.look()
    ts = [threading.Thread(target=looks, args=(r,)) for r in rigs.values()]
    try:
        for r in rigs.values():
            r.forget()
        for t in ts:
            t.start()
        cs = {s: r.s.http("twin-dpad") for s, r in rigs.items()}
        for block in range(4):
            for s, c in cs.items():
                ms = []
                for _ in range(a.n or 300):
                    t = now()
                    c.get("/health")
                    ms.append(1000 * (now() - t))
                    time.sleep(0.01)
                ms.sort()
                out.append({"bar": "health", "side": s, "block": block, "ms": [round(x, 3) for x in ms], "rerun": False})
        for r in out[-2:]:                       # 10 (d): what each side's status() calls were, all blocks
            r.update(common(rigs[r["side"]].seen()))
    finally:
        off.set()
        for t in ts:
            if t.ident:
                t.join()
        for r in rigs.values():
            r.s.close()
    return out


def moves(case, a):
    (who, drive, driver, kind), out = case, []
    rigs = {s: rig(s, a, drive, driver=driver) for s in sides(a)}

    def one(r):
        r.forget()
        t = threading.Thread(target=r.look)
        t.start()
        time.sleep(LONG - 0.3)
        sent = now()
        got = r.straight(kind)
        over = now()
        t.join()
        time.sleep(0.15)
        x = r.seen()
        # a look holds no lock under `drive: ros`, so a move waits for nothing there: timed from its sending
        since = sent if drive == "ros" else x["look"][-1][1]
        return {**m.said(got), "tilt": bool(x["tilt"]), "move_s": round(over - since, 3), **common(x)}
    try:
        for _ in range(a.n or 20):
            for s, r in rigs.items():
                again(lambda: one(r), 1, out, {"bar": "moves", "side": s, "case": f"{who}, {kind}, {drive}"})
    finally:
        for r in rigs.values():
            r.s.close()
    return out


JOBS = {"false": (false, list(FALSE), 7), "stops": (stops, m.STOP_CASES, 4), "agree": (lambda c, a: gaps(c, a, False), AGREE, 6),
        "gaps": (gaps, [c for c in AGREE if c[1] == 0.35], 4), "noimu": (noimu, [0], 1), "health": (health, [0], 1),
        "moves": (moves, m.REFUSED, 4)}


# ---- the bars, as the section has them
def med(v):
    return statistics.median(v)


def judge(rows):
    bad = []

    def bar(ok, text):
        print(("met    " if ok else "MISSED ") + text)
        bad.append(not ok)
    void = sum(r["rerun"] for r in rows)
    rows = [r for r in rows if not r["rerun"]]
    print(f"{len(rows)} runs that count, {void} run again")
    looped = [r for r in rows if "on_loop" in r]
    bar(not sum(r["on_loop"] for r in looped), f"10 (d): {sum(r['on_loop'] for r in looped)} of {sum(r['calls'] for r in looped)} status() calls on the event loop")
    by = collections.defaultdict(list)
    for r in rows:
        by[(r["bar"], r.get("how"), r.get("case"), r.get("kind"), r.get("gap_s"), r.get("after_step"))].append(r)
    agree = [0, 0, 0]
    for k, g in by.items():
        o, n = ([r for r in g if r.get("side", "new") == s] for s in ("old", "new"))
        name = ", ".join(str(x) for x in k[1:] if x is not None)
        if k[0] == "false":
            f = sum(r["false"] > 0 for r in n)
            bar(not f, f"1: {name}: {f} of {len(n)} runs with a false spell; step {med([r['step_s'] for r in n]):.2f} s; {sum(r['aside'] for r in n)} samples set aside")
        elif k[0] == "stops":
            vo, vn = ([r["told_s"] for r in x] for x in (o, n))
            if None in vo + vn:
                bar(False, f"2: {name}: never told, old {vo.count(None)}, new {vn.count(None)}")
                continue
            late = [v for v in vn if v > 0.30]
            ok = not late or (med(vn) <= med(vo) + 0.025 and max(vn) <= max(vo) + 0.05)
            bar(ok, f"2: {name}: new {med(vn):.3f} ({min(vn):.3f} to {max(vn):.3f}), old {med(vo):.3f} ({min(vo):.3f} to {max(vo):.3f}); "
                    f"{len(late)} of {len(vn)} over 0.30")
            one = [r for r in n if len(r["alerts_s"]) == 1 and r["alerts_s"][0] >= 0]
            bar(len(one) == len(n), f"3: {name}: {len(one)} of {len(n)} with one alert that stays (old {sum(len(r['alerts_s']) == 1 and r['alerts_s'][0] >= 0 for r in o)})")
        elif k[0] == "agree":
            agree = [x + sum(r["agrees"][i] for r in n) for i, x in enumerate(agree)]
            print(f"       4: {name}: {[sum(r['agrees'][i] for r in n) for i in range(3)]} [the veto said quiet, status() too, set aside]")
        elif k[0] == "gaps":
            bar(sum(r["tilt"] for r in o) == sum(r["tilt"] for r in n), f"7: {name}: with a tilt reason, old {sum(r['tilt'] for r in o)} of {len(o)}, "
                f"new {sum(r['tilt'] for r in n)} of {len(n)}")
        elif k[0] == "noimu":
            bar(all(r["state"] == "no_imu" and not r["unusable"] and not r["ever"] for r in n), f"9: {len(n)} camera steps with no IMU")
        elif k[0] == "health":
            vo, vn = (med([v for r in x for v in r["ms"]]) for x in (o, n))
            p = [sorted(v for r in x for v in r["ms"]) for x in (o, n)]
            bar(vn <= vo + 0.2, f"10 (a): median new {vn:.2f} ms, old {vo:.2f}; p99 (no bar) {p[1][int(len(p[1]) * .99)]:.2f}, {p[0][int(len(p[0]) * .99)]:.2f}")
        elif k[0] == "moves":
            vo, vn = (med([r["move_s"] for r in x]) for x in (o, n))
            bar(all(r["executed"] and not r["tilt"] for r in n) and abs(vn - vo) <= 0.05 * vo, f"11: {name}: {sum(bool(r['executed']) and not r['tilt'] for r in n)} "
                f"of {len(n)} ran; {vn:.3f} s, old {vo:.3f} ({100 * (vn / vo - 1):+.1f}%)")
    if any(k[0] == "agree" for k in by):
        said, same, aside = agree
        bar(said >= 100 and same + aside == said and aside <= 0.02 * said, f"4: {same} of {said} agree, {aside} set aside")
    print("ALL MET" if not any(bad) else f"{sum(bad)} MISSED")
    return not any(bad)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("job", choices=[*JOBS, "judge"])
    p.add_argument("rows")
    p.add_argument("--n", type=int)
    p.add_argument("--same", action="store_true")
    p.add_argument("--plant", default="")
    p.add_argument("--lanes", type=int)
    p.add_argument("--part", default="0/1", help="I/N: the I-th of N parts of the cases, added to the file")
    a = p.parse_args()
    if a.job != "judge":
        t0, (fn, cases, lanes) = now(), JOBS[a.job]
        i, n = (int(x) for x in a.part.split("/"))
        with concurrent.futures.ThreadPoolExecutor(a.lanes or lanes) as pool:
            got = [r for g in pool.map(lambda c: fn(c, a), cases[i::n]) for r in g]
        with open(a.rows, "a" if i else "w") as f:
            f.writelines(json.dumps({**r, "same": a.same, "plant": a.plant}) + "\n" for r in got)
        print(f"{len(got)} rows in {now() - t0:.0f} s")
    sys.exit(not judge([json.loads(x) for x in Path(a.rows).read_text().splitlines()]))


if __name__ == "__main__":
    main()
