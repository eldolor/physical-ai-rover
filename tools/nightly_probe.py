# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/nightly_probe.py

3.396.F: a pytest plugin the nightly alone loads (`-p tools.nightly_probe`),
to test whether something in the pytest process grows over the long serial
run and makes a late wall-clock test overrun. Out by January 31, 2027.

Inert unless `NIGHTLY_PROBE_LOG` names a file, and inert under an xdist
worker. Then one jsonl line per test, written when its teardown is reported:
its position in the run, nodeid, outcome and durations. Over its own window
(from `pytest_runtest_logstart` to the teardown's report), the change in the
process's major faults, CPU time and context switches, its threads at the
start and end, gc's collections, its longest pause and every gen-2 pause,
and any step of the wall clock against the monotonic one. At the window's
end, levels whose change is read between lines: descriptors, the CPU it is
on and that CPU's MHz, the load average; and, at most SLOW_EVERY_S old
(fresh for a failed test), RSS, swap, the system's pswpin and the package
temperature.

The file is buffered and never fsynced; nothing is read in a test's call
phase except gc's own callback. It never changes gc's thresholds, never
freezes and never collects. A write that fails turns it off for the run; the
terminal summary then says `nightly probe: off`, which the nightly puts on
its report line. It never fails a test.

    python tools/nightly_probe.py summarize <probe.jsonl>   the night's thirds
"""

from __future__ import annotations

import gc
import glob
import json
import os
import resource
import sys
import threading
import time

ENV = "NIGHTLY_PROBE_LOG"
OFF_LINE = "nightly probe: off"
SLOW_EVERY_S = 5.0                 # RSS, swap, the system's pswpin, the temperature


def _usage() -> dict:
    """One syscall: CPU time, major faults, context switches (voluntary and
    not). Cheaper than /proc/self/stat and status, which 3.396.F criterion 1
    needs at a test's start."""
    u = resource.getrusage(resource.RUSAGE_SELF)
    return {"utime": u.ru_utime, "stime": u.ru_stime, "majflt": u.ru_majflt,
            "vcs": u.ru_nvcsw, "ncs": u.ru_nivcsw}


def _status_kb() -> dict:
    """VmRSS and VmSwap (kB), one read of /proc/self/status."""
    out = {}
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith(("VmRSS:", "VmSwap:")):
                k, _, v = line.partition(":")
                out[k] = int(v.split()[0])
    return out


def _getcpu():
    """libc's sched_getcpu, which reads no file; None where it is missing."""
    try:
        import ctypes
        f = ctypes.CDLL(None, use_errno=True).sched_getcpu
        f.restype, f.argtypes = ctypes.c_int, []
        return f
    except (OSError, AttributeError):
        return None


_SCHED_GETCPU = _getcpu()


def _cpu() -> int:
    """The CPU the process is on: sched_getcpu, else /proc/self/stat field 39."""
    if _SCHED_GETCPU is not None:
        n = _SCHED_GETCPU()
        if n >= 0:
            return n
    with open("/proc/self/stat") as f:
        return int(f.read().rpartition(")")[2].split()[36])


def _pswpin() -> int | None:
    with open("/proc/vmstat") as f:
        for line in f:
            if line.startswith("pswpin "):
                return int(line.split()[1])
    return None


def _fds() -> int:
    return len(os.listdir("/proc/self/fd"))


def _mhz(cpu) -> int | None:
    """The clock of the CPU the process last ran on. One CPU, not all twelve:
    each read of scaling_cur_freq costs about 20 us (3.396.F criterion 1)."""
    try:
        with open(f"/sys/devices/system/cpu/cpu{int(cpu)}/cpufreq/scaling_cur_freq") as f:
            return round(int(f.read()) / 1000)
    except (OSError, ValueError, TypeError):
        return None


def _temp_c(path) -> float | None:
    if not path:
        return None
    try:
        with open(path) as f:
            return int(f.read()) / 1000
    except (OSError, ValueError):
        return None


def _pkg_zone() -> str | None:
    zones = sorted(glob.glob("/sys/class/thermal/thermal_zone*"))
    for z in zones:
        try:
            with open(os.path.join(z, "type")) as f:
                if f.read().strip() == "x86_pkg_temp":
                    return os.path.join(z, "temp")
        except OSError:
            pass
    return os.path.join(zones[0], "temp") if zones else None


class Probe:
    """The plugin. Its own time per test is in each line as `probe_ms`."""

    def __init__(self, path: str):
        self.path, self.f, self.off = path, None, None
        self.pos, self.cur, self.outcome = 0, None, {}
        self.zone = _pkg_zone()
        self.slow, self.slow_at = {}, None
        self.gc_t0 = None
        self.gc_n = [0, 0, 0]
        self.gc_max = 0.0
        self.gc2 = []

    # ---- gc: counted always; the window takes its share ----
    def _gc(self, phase, info):
        if phase == "start":
            self.gc_t0 = time.perf_counter()
            return
        if self.gc_t0 is None:
            return
        ms = (time.perf_counter() - self.gc_t0) * 1000
        self.gc_t0 = None
        g = info.get("generation", 0)
        if 0 <= g <= 2:
            self.gc_n[g] += 1
        if ms > self.gc_max:
            self.gc_max = ms
        if g == 2:
            self.gc2.append(round(ms, 3))

    def _snap(self) -> dict:
        """The window's start and end: no file is read (criterion 1)."""
        return {**_usage(), "threads": threading.active_count(),
                "clock": time.time() - time.monotonic(), "t": time.time()}

    def _levels(self, fresh=False) -> dict:
        """At the window's end only: levels, whose change is read between
        consecutive lines. RSS, swap, the system's pswpin and the temperature
        are at most SLOW_EVERY_S old (`slow_age_s`), and fresh for a failed
        test: each read of /proc costs 4 times as much on a core at 900 MHz,
        and criterion 1's p99 is under 1 ms."""
        now = time.monotonic()
        if fresh or self.slow_at is None or now - self.slow_at >= SLOW_EVERY_S:
            st = _status_kb()
            self.slow = {"rss_kb": st.get("VmRSS"), "swap_kb": st.get("VmSwap"),
                         "pswpin": _pswpin(), "temp_c": _temp_c(self.zone)}
            self.slow_at = now
        cpu = _cpu()
        return {**self.slow, "slow_age_s": round(now - self.slow_at, 4), "fds": _fds(),
                "cpu": cpu, "mhz": _mhz(cpu), "load": round(os.getloadavg()[0], 2)}

    def _turn_off(self, why: str):
        self.off = f"{why} at test {self.pos}"
        if self._gc in gc.callbacks:
            gc.callbacks.remove(self._gc)
        try:
            if self.f is not None:
                self.f.close()
        except OSError:
            pass
        self.f = None

    def start(self):
        try:
            self.f = open(self.path, "w", buffering=1 << 16)   # tonight's, as the log is
        except OSError as e:
            self._turn_off(f"open failed ({e.__class__.__name__}: {e})")
            return
        gc.callbacks.append(self._gc)

    # ---- pytest hooks ----
    def pytest_runtest_logstart(self, nodeid, location):
        if self.off is not None:
            return
        t = time.perf_counter()
        try:
            self.pos += 1
            self.gc_max, self.gc2 = 0.0, []
            self.cur = {"nodeid": nodeid, "s": self._snap(), "gc": list(self.gc_n)}
            self.outcome = {}
        except Exception as e:                   # never fail a test
            self._turn_off(f"read failed ({e.__class__.__name__}: {e})")
            return
        self.cur["probe_s"] = time.perf_counter() - t

    def pytest_runtest_logreport(self, report):
        if self.off is not None or self.cur is None or report.nodeid != self.cur["nodeid"]:
            return
        self.outcome[report.when] = (report.outcome, round(report.duration, 6))
        if report.when != "teardown":
            return
        try:
            self._write()
        except Exception as e:
            self._turn_off(f"write failed ({e.__class__.__name__}: {e})")
        finally:
            self.cur = None

    def _write(self):
        c, a = self.cur, self.cur["s"]
        t = time.perf_counter()
        b = self._snap()
        res = [o for o, _ in self.outcome.values()]
        lv = self._levels(fresh="failed" in res)
        outcome = ("failed" if "failed" in res else "skipped" if "skipped" in res else "passed")
        d = lambda k: (None if a.get(k) is None or b.get(k) is None else b[k] - a[k])
        line = {
            "pos": self.pos, "id": c["nodeid"], "outcome": outcome,
            "dur": {w: v for w, (_, v) in self.outcome.items()},
            "start": round(a["t"], 3), "window_s": round(b["t"] - a["t"], 6),
            "majflt": d("majflt"),
            "utime_s": round(d("utime"), 3), "stime_s": round(d("stime"), 3),
            "vcs": d("vcs"), "ncs": d("ncs"),
            "threads": [a["threads"], b["threads"]],
            "clock_step_ms": round(d("clock") * 1000, 3),
            "gc": [n - m for n, m in zip(self.gc_n, c["gc"])],
            "gc_max_ms": round(self.gc_max, 3), "gc2_ms": self.gc2,
            **lv,
        }
        line["probe_ms"] = round((c.get("probe_s", 0.0) + time.perf_counter() - t) * 1000, 3)
        self.f.write(json.dumps(line, separators=(",", ":")) + "\n")

    def pytest_sessionfinish(self, session, exitstatus):
        """The buffer out before the terminal summary (the terminal reporter
        prints it after every sessionfinish), so a write that fails here is
        still said there."""
        if self.f is not None:
            try:
                self.f.flush()
            except OSError as e:
                self._turn_off(f"write failed ({e.__class__.__name__}: {e})")

    def pytest_terminal_summary(self, terminalreporter):
        if self.off is not None:
            terminalreporter.write_line(f"{OFF_LINE}: {self.off}")

    def pytest_unconfigure(self, config):
        if self._gc in gc.callbacks:
            gc.callbacks.remove(self._gc)
        if self.f is not None:
            try:
                self.f.close()
            except OSError:
                pass
            self.f = None


def pytest_configure(config):
    path = os.environ.pop(ENV, "")               # not into a child a test starts
    if not path or os.environ.get("PYTEST_XDIST_WORKER") or not sys.platform.startswith("linux"):
        return
    probe = Probe(path)
    probe.start()
    config.pluginmanager.register(probe, "nightly_probe_instance")


# ---- the night's thirds ----

def _p(vals, q):
    if not vals:
        return None
    v = sorted(vals)
    return v[min(len(v) - 1, int(q * len(v)))]


def summarize(path: str) -> dict:
    rows = []
    with open(path) as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass                             # a line cut by a killed run
    rows.sort(key=lambda r: r["pos"])
    n = len(rows)
    out = {"tests": n, "thirds": []}
    for i in range(3):
        part = rows[i * n // 3:(i + 1) * n // 3]
        g2 = [ms for r in part for ms in r.get("gc2_ms", [])]
        last = part[-1] if part else {}
        out["thirds"].append({
            "tests": len(part), "gen2": len(g2), "gen2_p99_ms": _p(g2, 0.99),
            "gc_max_ms": max((r.get("gc_max_ms", 0) for r in part), default=None),
            "rss_kb_end": last.get("rss_kb"),
            "swap_kb_end": last.get("swap_kb"),
            "threads_end": (last.get("threads") or [None, None])[1],
            "fds_end": last.get("fds"),
            "majflt": sum(r.get("majflt") or 0 for r in part),
        })
    f3, l3 = out["thirds"][0], out["thirds"][2]
    out["gen2_late_ratio"] = (round(l3["gen2_p99_ms"] / f3["gen2_p99_ms"], 2)
                              if f3["gen2"] >= 30 and l3["gen2"] >= 30 and f3["gen2_p99_ms"] else None)
    out["failed"] = [{k: r.get(k) for k in ("pos", "id", "gc_max_ms", "majflt", "clock_step_ms",
                                              "threads", "fds", "mhz", "temp_c", "load")}
                     for r in rows if r.get("outcome") == "failed"]
    out["probe_ms_p99"] = _p([r.get("probe_ms", 0) for r in rows], 0.99)
    return out


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "summarize":
        print(json.dumps(summarize(sys.argv[2]), indent=1))
    else:
        print(__doc__)
        sys.exit(2)
