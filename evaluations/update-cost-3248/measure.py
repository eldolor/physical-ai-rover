# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.248.D: the CPU time of one `RetraceTrack.update()` on the desktop, by
condition. The plan and the decision rule are in
`docs/plans/ros-alignment/3.248-covered-floor-escape.md` ("3.248.D, the plan").

    python tools/desktop_lock.py exclusive --priority normal --why 3.248.D -- \\
        python evaluations/update-cost-3248/measure.py run OUT.json

`one` is a single fresh-process run and prints one JSON line.
"""
import json
import os
import pathlib
import statistics
import subprocess
import sys
import tempfile
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[2]
BUILT = "5db217628"          # robot/retrace.py as 3.248.A left it
RUNS = 12
BURNER_MAX_S = 300           # a burner ends itself, whatever happens to this script

BURN = ("import time,sys\n"
        "end=time.monotonic()+float(sys.argv[1]); d={}\n"
        "while time.monotonic()<end:\n"
        "    for i in range(20000): d[i%5000,i&7]=(i*1.5)%7.0\n")


def _cpu():
    return int(open("/proc/self/stat").read().rsplit(")", 1)[1].split()[36])


def _mhz(cpu):
    return int(open(f"/sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_cur_freq").read()) / 1000.0


def one(old_path):
    sys.path.insert(0, str(ROOT))
    if old_path:
        mod = types.ModuleType("retrace_built")
        exec(compile(open(old_path).read(), old_path, "exec"), mod.__dict__)
        track = mod.RetraceTrack()
    else:
        from robot.body import nominal
        from robot.retrace import RetraceTrack
        track = RetraceTrack(nominal())
    t, s, times = 0.0, 0.0, []
    for k in range(400):                 # the test's own loop
        s += 0.01
        t += 0.05
        a = time.thread_time()
        track.update(t, s, (k * 0.5) % 360.0)
        times.append(time.thread_time() - a)
    cpu = _cpu()
    ms = sorted(x * 1000.0 for x in times)
    print(json.dumps({"median": statistics.median(ms), "p10": ms[40], "p99": ms[395],
                      "min": ms[0], "cpu": cpu, "mhz": _mhz(cpu),
                      "load1": os.getloadavg()[0]}))


def _child(old=None, pin=None, cov=False):
    cmd = [sys.executable]
    if cov:
        cmd += ["-m", "coverage", "run", "--source=robot",
                "--data-file=" + os.path.join(tempfile.gettempdir(), f"cov-3248-{os.getpid()}")]
    cmd += [__file__, "one"] + ([old] if old else [])
    if pin is not None:
        cmd = ["taskset", "-c", str(pin)] + cmd
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise SystemExit(out.stderr)
    return json.loads(out.stdout.strip().splitlines()[-1])


class burners:
    """`cpus`: one busy process per entry, pinned to it (or to the set)."""

    def __init__(self, cpus):
        self.cpus = cpus

    def __enter__(self):
        self.procs = [subprocess.Popen(["taskset", "-c", c, sys.executable, "-c", BURN,
                                        str(BURNER_MAX_S)]) for c in self.cpus]
        time.sleep(1.0)

    def __exit__(self, *exc):
        for p in self.procs:
            p.kill()
        for p in self.procs:
            p.wait()


def _wait_load(ok, limit_s, what):
    end = time.monotonic() + limit_s
    while not ok(os.getloadavg()[0]):
        if time.monotonic() > end:
            raise SystemExit(f"load never {what}: {os.getloadavg()}")
        time.sleep(2.0)


def _summary(rows):
    med = [r["median"] for r in rows]
    return {"n": len(rows), "median": statistics.median(med), "lowest": min(med),
            "highest": max(med), "p10": statistics.median(r["p10"] for r in rows),
            "p99": statistics.median(r["p99"] for r in rows),
            "mhz": statistics.median(r["mhz"] for r in rows),
            "load1": [rows[0]["load1"], rows[-1]["load1"]],
            "under_1ms": sum(m < 1.0 for m in med)}


def run(out):
    old = os.path.join(tempfile.mkdtemp(prefix="retrace-3248-"), "retrace_built.py")
    with open(old, "w") as f:
        f.write(subprocess.check_output(["git", "show", f"{BUILT}:robot/retrace.py"],
                                        cwd=ROOT, text=True))
    rows = {k: [] for k in ("a_quiet", "a_quiet_built", "c_coverage", "d_shared_core",
                            "e_own_core", "b_gate_load")}
    start = time.time()
    _wait_load(lambda x: x < 1.5, 180, "fell under 1.5")
    for k in range(RUNS):
        for new in ((True, False) if k % 2 else (False, True)):
            rows["a_quiet" if new else "a_quiet_built"].append(_child(None if new else old))
    rows["c_coverage"] = [_child(cov=True) for _ in range(RUNS)]
    with burners(["0"]):
        rows["d_shared_core"] = [_child(pin=6) for _ in range(RUNS)]
    with burners(["1", "2", "3", "4", "5"]):
        rows["e_own_core"] = [_child(pin=6) for _ in range(RUNS)]
    with burners(["0-5"] * 8):
        _wait_load(lambda x: x >= 7.0, 200, "reached 7")
        rows["b_gate_load"] = [_child() for _ in range(RUNS)]
    summary = {k: _summary(v) for k, v in rows.items()}
    json.dump({"head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                               text=True).strip(),
               "started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(start)),
               "took_s": round(time.time() - start), "summary": summary, "runs": rows},
              open(out, "w"), indent=1)
    for k, v in summary.items():
        print(k, {a: (round(b, 3) if isinstance(b, float) else b) for a, b in v.items()})


if __name__ == "__main__":
    if sys.argv[1] == "one":
        one(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        run(sys.argv[2])
