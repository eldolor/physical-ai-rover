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
start and end, gc's collections, its longest pause and its total pause,
and any step of the wall clock against the monotonic one. At the window's
end, levels whose change is read between lines: descriptors, the CPU it is
on and that CPU's MHz, the load average; and, at most SLOW_EVERY_S old
(fresh for a failed test), RSS, swap, the system's pswpin and the package
temperature; and, at most FREEZE_EVERY_S old (fresh for a failed test),
`gc.get_freeze_count()`, which walks the frozen set (9.9 ms at 1.1 million
objects on the desktop).

The file's first line is a header, read once: how the CPUs were set to
scale (cpufreq and intel_pstate), read only.

The file is buffered and never fsynced; nothing is read in a test's call
phase except gc's own callback. It never changes gc's thresholds, never
freezes and never collects. A write that fails turns it off for the run; the
terminal summary then says `nightly probe: off`, which the nightly puts on
its report line. It never fails a test.

    python tools/nightly_probe.py summarize <probe.jsonl>   the header and the night's thirds
"""

from __future__ import annotations

import gc
import glob
import json
import math
import os
import re
import resource
import sys
import threading
import time

ENV = "NIGHTLY_PROBE_LOG"
OFF_LINE = "nightly probe: off"
FREEZE_EVERY_S = 300.0             # gc.get_freeze_count(): about 42 reads a night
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


CPUFREQ = ("scaling_governor", "energy_performance_preference", "scaling_driver",
           "scaling_min_freq", "scaling_max_freq")
PSTATE = ("status", "no_turbo", "min_perf_pct", "max_perf_pct")


def _read(path) -> str | None:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _header(base="/sys/devices/system/cpu") -> dict:
    """The night's first line, read once: how the CPUs were set to scale.
    Read only; the probe sets nothing (3.396.F, the governor header). Each
    cpufreq field is grouped by value with the CPUs that hold it."""
    cpus = sorted((int(m.group(1)), d) for d in glob.glob(f"{base}/cpu[0-9]*/cpufreq")
                  if (m := re.search(r"/cpu(\d+)/cpufreq$", d)))
    cpufreq = {}
    for name in CPUFREQ:
        groups = {}
        for n, d in cpus:
            groups.setdefault(_read(os.path.join(d, name)), []).append(n)
        cpufreq[name] = [{"value": v, "cpus": c} for v, c in groups.items()]
    pstate = {k: _read(f"{base}/intel_pstate/{k}") for k in PSTATE}
    return {"kind": "header", "python": sys.version.split()[0], "cpufreq_cpus": len(cpus),
            "cpufreq": cpufreq, "intel_pstate": pstate,
            "gc_threshold": list(gc.get_threshold()), "freeze": gc.get_freeze_count()}


def _safe(read):
    """A level that cannot be read is None for that line; the probe stays on
    (a test that ran out of descriptors must not end the night's lines)."""
    try:
        return read()
    except (OSError, ValueError, IndexError):
        return None


def _r(v, n):
    return None if v is None else round(v, n)


FLUSH_EVERY_S = 30.0               # a SIGKILLed run loses at most this much, and a failed line none


class Probe:
    """The plugin. Its own time per test is in each line as `probe_ms`."""

    def __init__(self, path: str):
        self.path, self.f, self.off = path, None, None
        self.pos, self.cur, self.outcome = 0, None, {}
        self.zone = _safe(_pkg_zone)              # never abort pytest's start
        self.slow, self.slow_at = {}, None
        self.freeze, self.freeze_at = None, None
        self.flushed_at = time.monotonic()
        self.gc_t0 = None
        self.gc_n = [0, 0, 0]
        self.gc_max = 0.0
        self.gc_ms = 0.0

    # ---- gc: counted always; the window takes its share. On Python 3.14
    # (incremental gc) an automatic collection reports generation 1 only, so
    # the bars read every pause, not gen 2's (3.396.F, review). ----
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
        self.gc_ms += ms
        if ms > self.gc_max:
            self.gc_max = ms

    def _snap(self) -> dict:
        """The window's start and end: no file is read (criterion 1)."""
        mono, wall = time.monotonic(), time.time()
        return {**(_safe(_usage) or {}), "threads": threading.active_count(),
                "clock": wall - mono, "t": wall, "mono": mono}

    def _levels(self, fresh=False) -> dict:
        """At the window's end only: levels, whose change is read between
        consecutive lines. RSS, swap, the system's pswpin and the temperature
        are at most SLOW_EVERY_S old (`slow_age_s`), and fresh for a failed
        test: each read of /proc costs 4 times as much on a core at 900 MHz,
        and criterion 1's p99 is under 1 ms."""
        now = time.monotonic()
        if fresh or self.slow_at is None or now - self.slow_at >= SLOW_EVERY_S:
            st = _safe(_status_kb) or {}
            self.slow = {"rss_kb": st.get("VmRSS"), "swap_kb": st.get("VmSwap"),
                         "pswpin": _safe(_pswpin), "temp_c": _temp_c(self.zone)}
            self.slow_at = now
        if fresh or self.freeze_at is None or now - self.freeze_at >= FREEZE_EVERY_S:
            self.freeze, self.freeze_at = gc.get_freeze_count(), now
        cpu = _safe(_cpu)
        load = _safe(os.getloadavg)
        return {**self.slow, "slow_age_s": round(now - self.slow_at, 4),
                "freeze": self.freeze, "freeze_age_s": round(now - self.freeze_at, 4),
                "fds": _safe(_fds),
                "cpu": cpu, "mhz": _mhz(cpu), "load": round(load[0], 2) if load else None}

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
        try:
            head = _header()
        except Exception as e:                   # the per-test lines matter more
            head = {"kind": "header", "error": f"{e.__class__.__name__}: {e}"}
        try:
            self.f.write(json.dumps(head, separators=(",", ":")) + "\n")
        except Exception as e:                   # never abort pytest's start
            self._turn_off(f"write failed ({e.__class__.__name__}: {e})")
            return
        gc.callbacks.append(self._gc)

    # ---- pytest hooks ----
    def pytest_runtest_logstart(self, nodeid, location):
        if self.off is not None:
            return
        t = time.perf_counter()
        try:
            self.pos += 1
            self.gc_max, self.gc_ms = 0.0, 0.0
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
        d = lambda k: (None if a.get(k) is None or b.get(k) is None else b[k] - a[k])   # noqa: E731
        line = {
            "pos": self.pos, "id": c["nodeid"], "outcome": outcome,
            "dur": {w: v for w, (_, v) in self.outcome.items()},
            "start": round(a["t"], 3), "window_s": round(b["mono"] - a["mono"], 6),
            "majflt": d("majflt"),
            "utime_s": _r(d("utime"), 3), "stime_s": _r(d("stime"), 3),
            "vcs": d("vcs"), "ncs": d("ncs"),
            "threads": [a["threads"], b["threads"]],
            "clock_step_ms": round(d("clock") * 1000, 3),
            "gc": [n - m for n, m in zip(self.gc_n, c["gc"])],
            "gc_max_ms": round(self.gc_max, 3), "gc_ms": round(self.gc_ms, 3),
            **lv,
        }
        line["probe_ms"] = round((c.get("probe_s", 0.0) + time.perf_counter() - t) * 1000, 3)
        self.f.write(json.dumps(line, separators=(",", ":")) + "\n")
        now = time.monotonic()
        if outcome == "failed" or now - self.flushed_at >= FLUSH_EVERY_S:
            self.f.flush()                       # to the kernel; never fsynced
            self.flushed_at = now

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
    """The nearest-rank quantile: the smallest value with at least q of the
    values at or below it."""
    if not vals:
        return None
    v = sorted(vals)
    return v[max(0, math.ceil(q * len(v)) - 1)]


MIN_THIRD = 1000                   # tests in each third before the thirds are compared


def summarize(path: str) -> dict:
    rows, header = [], None
    with open(path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue                         # a line cut by a killed run
            if isinstance(r, dict) and isinstance(r.get("pos"), int):
                rows.append(r)
            elif isinstance(r, dict) and r.get("kind") == "header" and header is None:
                header = r
    rows.sort(key=lambda r: r["pos"])
    n = len(rows)
    out = {"header": header, "tests": n, "thirds": []}
    for i in range(3):
        part = rows[i * n // 3:(i + 1) * n // 3]
        longest = [r.get("gc_max_ms") or 0.0 for r in part]
        last = part[-1] if part else {}
        out["thirds"].append({
            "tests": len(part), "gc_longest_p99_ms": _p(longest, 0.99),
            "gc_max_ms": max(longest, default=None),
            "rss_kb_end": last.get("rss_kb"),
            "swap_kb_end": last.get("swap_kb"),
            "threads_end": (last.get("threads") or [None, None])[1],
            "fds_end": last.get("fds"),
            "freeze_end": last.get("freeze"),
            "freeze_max": max((r["freeze"] for r in part if r.get("freeze") is not None),
                              default=None),
            "majflt": sum(r.get("majflt") or 0 for r in part),
        })
    f3, l3 = out["thirds"][0], out["thirds"][2]
    out["gc_late_ratio"] = (round(l3["gc_longest_p99_ms"] / f3["gc_longest_p99_ms"], 2)
                            if f3["tests"] >= MIN_THIRD and l3["tests"] >= MIN_THIRD
                            and f3["gc_longest_p99_ms"] else None)
    out["failed"] = [{k: r.get(k) for k in ("pos", "id", "dur", "mhz", "cpu", "gc", "gc_max_ms",
                                              "gc_ms", "freeze", "freeze_age_s", "majflt", "clock_step_ms",
                                              "threads", "fds", "temp_c", "load")}
                     for r in rows if r.get("outcome") == "failed"]
    out["probe_ms_p99"] = _p([r.get("probe_ms", 0) for r in rows], 0.99)
    return out


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "summarize":
        print(json.dumps(summarize(sys.argv[2]), indent=1))
    else:
        print(__doc__)
        sys.exit(2)
