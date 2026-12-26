"""3.401 probe: N loaded 90-degree pivots (D2 HW 90deg w5) through run_block()
on one FakeStack; the board's odometers (odlt/odrt in the frame log) are truth.
usage, from the repo root: python evaluations/pivot-coast-3401/probe.py OUT_JSONL N
(arm.sh runs it loaded; summ.py prints the criteria's numbers)."""
import sys, json, math, os, time, bisect
sys.path.insert(0, os.getcwd())
from tests.manual_contact_runs_3331 import FakeStack
import tools.rover.contact_runs as cr
from tests.test_contact_runs_3331 import pick

out_path, n = sys.argv[1], int(sys.argv[2])
d = out_path + ".stack"
st = FakeStack(run_dir=d)


def frames():
    fr = []
    for r in st.frame_rows():
        if r.get("dir") == "rx" and r.get("frame"):
            try:
                j = json.loads(r["raw"])
            except ValueError:
                continue
            if j.get("T") == 1001 and "odlt" in j:
                # rx time: it lags the board's own ms by under 1 ms here (checked).
                fr.append((r["mono"], j["odlt"], j["odrt"]))
    fr.sort()
    return fr


def ang(fa, fb):
    return math.degrees(((fb[2] - fa[2]) - (fb[1] - fa[1])) / 1e4 / cr.TRACK_M)


def at(fr, t):
    """odlt/odrt at t: the last frame before t carried forward at the speed
    of the frame interval before it (the wheels turn at their setpoint until
    the stop arrives, so the frame after t cannot be used)."""
    ts = [x[0] for x in fr]
    i = bisect.bisect_left(ts, t)
    p, a = fr[i - 2], fr[i - 1]
    k = (t - a[0]) / (a[0] - p[0])
    return (t, a[1] + k * (a[1] - p[1]), a[2] + k * (a[2] - p[2]))


def last_before(fr, t):
    ts = [x[0] for x in fr]
    return fr[bisect.bisect_left(ts, t) - 1]


try:
    log = cr.RunLog(out_path + ".drv.jsonl")
    meta = cr.load_conditions()["meta"]
    drv = cr.Driver(st.server(), log, meta, auto=True, rehearse_return=True,
                    ask=lambda p: "yes", say=lambda m: None)
    drv.session("P3401", {"probe": True})
    c = pick("B2", "D2 HW 90deg w5")
    res = []
    with open(out_path, "w") as f:
        for k in range(n):
            out = cr.run_block(drv, "P3401", [c], once=True)
            time.sleep(0.3)               # the frame log flushed past the return
            run = [r for r in out if r["kind"] == "run"][-1]
            ret = [r for r in out if r["kind"] == "return"]
            fr = frames()
            f0 = last_before(fr, run["t_start"])
            f_rest = last_before(fr, run["t_rest"])
            f_pre = last_before(fr, run["t_rest"] - 0.1)
            f_send = at(fr, run["t_stop_sent"])
            row = {"k": k, "outcome": run["outcome"], "driver_rest_deg": run.get("wheel_angle_deg"),
                   "board_rest_deg": round(ang(f0, f_rest), 3),
                   "board_send_deg": round(ang(f0, f_send), 3),
                   "send_s": round(run["t_stop_sent"] - run["t_start"], 4),
                   "lead_deg": run.get("pivot_lead_deg"), "coast_s": run.get("pivot_coast_s"),
                   "coast_source": run.get("pivot_coast_source"),
                   "rest_moved_last_100ms_deg": round(ang(f_pre, f_rest), 3),
                   "load": os.getloadavg()[0]}
            row["coast_deg"] = round(row["board_rest_deg"] - row["board_send_deg"], 3)
            f.write(json.dumps(row) + "\n"); f.flush()
finally:
    st.close()
