# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.455's harness (docs/plans/ros-alignment/3.455-watchdog-cuts-waiting-verb.md).

    python evaluations/watchdog-cuts-3455/cuts.py trial ROWS.jsonl [--only hang,ok] [--runs 8] [--dev CHECKOUT]
    python evaluations/watchdog-cuts-3455/cuts.py run ROWS.jsonl --dev CHECKOUT
    python evaluations/watchdog-cuts-3455/cuts.py judge ROWS.jsonl

One run: one command (`stop-early`: and a STOP) over 3.454's stack, which is the real robot server on the fake motor
board with a stub bridge. `watched.py` tells which watchdog poll said "stop", and how old the stamp
it judged was. What moved is the board's own log of its setpoints."""
import argparse
import concurrent.futures
import json
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "stop-outlives-3454")]
import count  # noqa: E402
import httpx  # noqa: E402
import show  # noqa: E402
from bars import RUNS, report, why_void  # noqa: E402

now = time.monotonic
HANG = {"GET /goal": "hang"}            # the goal read alone: the client gives up at 2 s
# drive; faults; deg: of the LEFT; driver; mute: seconds after the command when the ROS plugin dies.
CELLS = {
    "hang": dict(drive="ros", faults=HANG),
    "slow": dict(drive="ros", faults={"GET /goal": 1.5}),
    "brain": dict(drive="ros", faults=HANG, driver="brain"),
    "ok": dict(drive="ros"),
    "direct": dict(drive="direct", faults=HANG),
    # a STOP 100 ms after the LEFT; the plugin posts nothing until 100 ms after that, so the LEFT never drives.
    # `trial*-uncounted.jsonl` also have `pair`, an earlier cell with a RIGHT in the STOP's place.
    "stop-early": dict(drive="ros"),
    "dies-wait": dict(drive="ros", faults=HANG, mute=1.7),
    "dies-mid": dict(drive="ros", deg=90, mute=0.8),
    "held": dict(drive="direct", faults=HANG),              # one /wheels post, then a silent driver
    "held-stop": dict(drive="direct"),                      # 3.454's `wheels-hang`, run by its own code
}
BLOCK = 5


class Stack(count.Stack):
    def __init__(self, drive, repo):
        self.mute, self.posts, self.fires = threading.Event(), [], []
        show.HERE = HERE                # where uvicorn finds `watched`
        super().__init__(drive, repo)

    def _start(self, target, env, watched=False):
        return super()._start("watched:app" if watched else target, env, watched)

    def _read(self, lines):
        def rows():
            for x in lines:
                if x.startswith('{"watchdog"'):
                    self.fires.append(json.loads(x))
                else:
                    yield x
        super()._read(rows())

    def _actuator(self, r, track):
        """`count.Stack`'s wheel plugin, with a log of its posts and a switch that kills it."""
        c = httpx.Client(base_url=self.url, timeout=5, headers={"x-driver": "ros"})
        while not self.done.wait(0.05):
            if self.mute.is_set():
                continue
            v, w, at = self.bridge.twist
            v, w = (v, w) if now() - at < 0.25 else (0.0, 0.0)
            t = now()
            try:
                c.post("/wheels", json={"left_rad_s": (v - w * track / 2) / r, "right_rad_s": (v + w * track / 2) / r})
                self.posts.append((t, now()))
            except httpx.HTTPError:
                pass


def one(stack, cell, i):
    c = CELLS[cell]
    if cell == "held-stop":
        return {**count.one(stack, None, "wheels-hang"), "cell": cell}
    begun = False
    try:
        stack.mute.clear()
        if not stack.rested():
            raise RuntimeError("the robot was not at rest before the run")
        t = now()
        while c["drive"] == "ros" and not (stack.posts and stack.posts[-1][0] > t + 0.1):
            time.sleep(0.01)                                # the plugin posts again, so the server counts ROS as up
            if now() > t + 10:
                raise RuntimeError("the plugin does not post")
        time.sleep(0.013 * (i % 8))                         # another phase of the watchdog's 100 ms each run
        log0 = stack.setpoints()
        seq, n, fired = (log0[-1]["seq"] if log0 else 0), len(stack.rows), len(stack.fires)
        truth, over, threads = [], threading.Event(), []

        def poll():
            h = httpx.Client(timeout=5)
            while not over.is_set():
                truth.append((now(), h.get(stack.body + "/truth").json()["heading_deg"]))
                over.wait(0.05)

        def post(path, body):
            def go():
                try:
                    stack.http.post(stack.url + path, json=body, headers={"x-driver": c.get("driver", "twin-dpad")})
                except httpx.HTTPError:
                    pass                                    # the server's own row says what became of it
            threads.append(threading.Thread(target=go, daemon=True))
            threads[-1].start()
        poller = threading.Thread(target=poll, daemon=True)
        poller.start()
        stack.bridge.faults.update(c.get("faults", {}))
        begun, t0 = True, now()
        if cell == "held":
            post("/wheels", {"left_rad_s": -2.0, "right_rad_s": 2.0})
        else:
            if cell == "stop-early":
                stack.mute.set()
                time.sleep(0.03)                            # a post on its way is in
            post("/action", {"action": "LEFT", "angle": c.get("deg", 30)})
        if cell == "stop-early":
            time.sleep(0.1)
            post("/stop", {})
            time.sleep(0.1)
            stack.mute.clear()
        if "mute" in c:
            time.sleep(max(0.0, t0 + c["mute"] - now()))
            stack.mute.set()
        for t in threads:
            t.join(30)
        time.sleep(1.3 if cell in ("held", "dies-mid", "dies-wait") else 0.3)      # past the watchdog's second
        over.set()
        poller.join(5)
        mine = sorted((r for r in stack.rows[n:] if r["p"].endswith(("/action", "/wheels"))), key=lambda r: r["t"])
        zero = mine[0]["t"]

        def ms(t):
            return None if t is None else round(1000 * (t - zero), 1)
        log = stack.setpoints(seq)
        cmds = []
        for r in mine:
            ans, asked = count.parsed(r["answer"]), count.parsed(r["body"])
            got = ans.get("result") if isinstance(ans.get("result"), dict) else {}
            cmds.append({"what": asked.get("action", "WHEELS"), "t": ms(r["t"]), "end": ms(r["end"]),
                         **{k: ans.get(k) for k in ("executed", "reason", "detail")},
                         **{k: got.get(k) for k in ("via", "superseded", "turned_deg")}})
        ends = [e for _, e in stack.posts]
        return {"cell": cell, "cmds": cmds, "ill": [f"{r['p']} {r.get('raised') or r['status']}" for r in mine if count.ill(r)],
                "left": count.merged([[ms(a), ms(b)] for a, b, _ in count.spans(log, -1)]),
                "right": count.merged([[ms(a), ms(b)] for a, b, _ in count.spans(log, 1)]),
                "turned": count.turned(truth, zero),
                # each poll that said "stop": when, its stamp, the stamp's age, the age one poll before, and
                # how long before it the plugin's last answered post was
                "fires": [{"at": ms(f["watchdog"]), "stamp": ms(f["stamp"]), "age_ms": round(1000 * (f["watchdog"] - f["stamp"])),
                           "age_before_ms": round(1000 * (f["before"][0] - f["before"][1])) if f["before"][0] else None,
                           "post_ago_ms": round(1000 * min((f["watchdog"] - e for e in ends if e <= f["watchdog"]), default=9e3))}
                          for f in stack.fires[fired:]],
                "last_post": ms(max((t for t, _ in stack.posts), default=None)),
                # the harness's own lateness: from one answer to its next post, never the server's time to answer
                "post_gap_ms": round(1000 * max((b - a for (_, a), (b, _) in zip(stack.posts, stack.posts[1:]) if b > t0 and a < t0 + 2.6), default=0)),
                "rested": (stack.mute.clear(), stack.rested())[1]}
    except Exception as e:  # noqa: BLE001 -- before the first command it is void, after it counted
        return {"cell": cell, "broke" if begun else "void": f"{type(e).__name__}: {e}"[:400]}


def block(cell, repo, ids):
    stack = None
    left = list(ids)
    try:
        stack = Stack(CELLS[cell]["drive"], repo)
        time.sleep(1.0)
        while left:
            r = one(stack, cell, left[0])
            yield left.pop(0), r
            if not r.get("rested"):
                return
    except Exception as e:  # noqa: BLE001 -- the stack itself
        if left:
            yield left[0], {"cell": cell, "void": f"{type(e).__name__}: {e}"[:400]}
    finally:
        if stack is not None:
            stack.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["trial", "run", "judge"])
    ap.add_argument("rows", type=Path)
    ap.add_argument("--only", default=",".join(CELLS))
    ap.add_argument("--runs", type=int, default=5, help="of a trial")
    ap.add_argument("--lanes", type=int, default=3)
    ap.add_argument("--dev", type=Path, help="the dev arm: a checkout of dev")
    a = ap.parse_args()
    if a.what == "judge":
        sys.exit(report([json.loads(x) for x in a.rows.read_text().splitlines()]))
    if a.what == "run" and (not a.dev or a.rows.exists()):
        ap.error("run needs --dev, and a new file: the count runs once")
    repos = {"dev": a.dev, "branch": show.REPO} if a.what == "run" else {"dev" if a.dev else "branch": a.dev or show.REPO}
    shas, lock, todo = {k: count.sha(v) for k, v in repos.items()}, threading.Lock(), []
    for (arm, cell), n in RUNS.items():
        if a.what == "trial":
            n = a.runs if arm in repos and cell in a.only.split(",") else 0
        todo += [(at, arm, cell, range(at, min(at + BLOCK, n))) for at in range(0, n, BLOCK)]

    def lane(job):
        _, arm, cell, ids = job
        left, tries = list(ids), dict.fromkeys(ids, 0)
        while left:                                         # a void run is made again, at most 3 times in all
            for i, r in block(cell, repos[arm], list(left)):
                row = {**r, "arm": arm, "run": i, "attempt": tries[i], "sha": shas[arm], "counted": a.what == "run"}
                row["voided"] = why_void(row)
                tries[i] += 1
                if row["voided"] is None or tries[i] == 3:
                    left.remove(i)
                with lock, open(a.rows, "a") as f:
                    f.write(json.dumps(row) + "\n")
                print(arm, cell, i, row["voided"] or "ok", flush=True)
    todo.sort(key=lambda j: j[0])                           # the arms and cells take turns
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as x:
        for f in [x.submit(lane, j) for j in todo]:
            f.result()
