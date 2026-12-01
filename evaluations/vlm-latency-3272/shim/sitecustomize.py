# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-latency-3272/shim/sitecustomize.py

3.272.A's timestamps for the brain (criterion 1). Put this directory on
PYTHONPATH with LAT_SHIM_LOG set; it does nothing until one of these modules
is imported, then wraps on the class. It only reads `time.monotonic()` and
writes a row: it never waits, never changes an argument or an answer.
Nothing in brain/ or control/ is edited.

| module          | wraps                            | row (`k`) |
|-----------------|----------------------------------|-----------|
| brain.local_vlm | `LocalVLMClient._post`           | `call`: route, box, t0/t1, thread, status, score, VE's `ms` and `decision_ms` |
| brain.tiered    | `TieredVision.confirm_local`     | `confirm`: t0/t1, thread, whether a frame question held VE at entry, the verdict's state |
| brain.tiered    | `TieredVision._ask_tiers`        | `q`: a frame question's t0/t1, thread, trigger |
| brain.agent     | `MissionAgent._confirm_identity` | `verdict`: t, `verdict_s`, tier (only when the identity carries `verdict_s`) |

3.136's `shim_lat` is not loaded: its rows serve P5 and P6, which this run
does not measure, and its plants are off. Ubuntu ships its own
sitecustomize (apport's hook); this one shadows it on the path, so it runs
that one too.
"""

import importlib.abc
import importlib.util
import json
import os
import sys
import threading
import time

_LOG = os.environ.get("LAT_SHIM_LOG", "")
_lock = threading.Lock()
_fh = None


def _write(row: dict) -> None:
    global _fh
    try:
        with _lock:
            if _fh is None:
                _fh = open(_LOG, "a", buffering=1)
            _fh.write(json.dumps({**row, "pid": os.getpid()}) + "\n")
    except OSError:
        pass                     # a full disk never breaks the brain


def _now() -> float:
    return round(time.monotonic(), 4)


def _patch_local_vlm(mod) -> None:
    post = mod.LocalVLMClient._post

    def wrapped(self, route, frame, box=False):
        t0 = _now()
        try:
            got = post(self, route, frame, box=box)
        except Exception as e:
            _write({"k": "call", "route": route, "box": bool(box), "t0": t0, "t1": _now(),
                    "tid": threading.get_ident(), "status": "absent", "error": type(e).__name__})
            raise
        g = got if isinstance(got, dict) else {}
        _write({"k": "call", "route": route, "box": bool(box), "t0": t0, "t1": _now(),
                "tid": threading.get_ident(), "status": g.get("status"), "score": g.get("score"),
                "ve_ms": g.get("ms"), "decision_ms": g.get("decision_ms")})
        return got
    mod.LocalVLMClient._post = wrapped


def _patch_tiered(mod) -> None:
    confirm = mod.TieredVision.confirm_local
    ask = mod.TieredVision._ask_tiers

    def confirm_wrapped(self, *a, **k):
        t0 = _now()
        q = getattr(self, "_inflight_question", None)
        # As confirm_local's own condition for waiting (review).
        held = q is not None and not q.local_done.is_set() and self.next_confirm_is_local()
        v = confirm(self, *a, **k)
        d = v if isinstance(v, dict) else {}
        _write({"k": "confirm", "t0": t0, "t1": _now(), "tid": threading.get_ident(),
                "held": held, "held_trigger": getattr(q, "trigger", None) if held else None,
                "none": v is None, "tier": d.get("tier"), "confirmed": d.get("confirmed"),
                "undecided": bool(d.get("undecided")), "local_status": d.get("local_status"),
                "local_score": d.get("local_score"), "local_called": d.get("local_called")})
        return v

    def ask_wrapped(self, frame, q, fn):
        t0 = _now()
        try:
            return ask(self, frame, q, fn)
        finally:
            _write({"k": "q", "t0": t0, "t1": _now(), "tid": threading.get_ident(),
                    "trigger": getattr(q, "trigger", None)})

    mod.TieredVision.confirm_local = confirm_wrapped
    mod.TieredVision._ask_tiers = ask_wrapped


def _patch_agent(mod) -> None:
    confirm = mod.MissionAgent._confirm_identity

    def wrapped(self, readout, frame):
        # Only a verdict decided in THIS call: a refused arrival hands back
        # its stored verdict (`verdict_s` and all) on every later frame
        # (review); a new decided verdict is a new `arrival_verdicts` entry.
        before = self.arrival_verdicts[-1].get("n") if self.arrival_verdicts else 0
        out = confirm(self, readout, frame)
        after = self.arrival_verdicts[-1].get("n") if self.arrival_verdicts else 0
        ident = out.get("identity") if isinstance(out, dict) else None
        if (after != before and isinstance(ident, dict)
                and isinstance(ident.get("verdict_s"), (int, float))):
            _write({"k": "verdict", "t": _now(), "verdict_s": ident["verdict_s"],
                    "tier": ident.get("tier"), "confirmed": ident.get("confirmed")})
        return out
    mod.MissionAgent._confirm_identity = wrapped


_PATCH = {"brain.local_vlm": _patch_local_vlm, "brain.tiered": _patch_tiered,
          "brain.agent": _patch_agent}


class _Loader(importlib.abc.Loader):
    def __init__(self, inner, name):
        self.inner, self.name = inner, name

    def create_module(self, spec):
        return self.inner.create_module(spec)

    def exec_module(self, module):
        self.inner.exec_module(module)
        _PATCH[self.name](module)   # before any importer binds its names


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name not in _PATCH:
            return None
        for f in sys.meta_path:
            if f is self:
                continue
            spec = f.find_spec(name, path, target) if hasattr(f, "find_spec") else None
            if spec is not None and spec.loader is not None:
                spec.loader = _Loader(spec.loader, name)
                return spec
        return None


def _chain_system_sitecustomize() -> None:
    here = os.path.dirname(os.path.abspath(__file__))
    for d in sys.path:
        if not d or os.path.abspath(d) == here:
            continue
        p = os.path.join(d, "sitecustomize.py")
        if os.path.isfile(p):
            try:
                spec = importlib.util.spec_from_file_location("_system_sitecustomize", p)
                spec.loader.exec_module(importlib.util.module_from_spec(spec))
            except Exception:  # noqa: BLE001 -- the system hook is optional
                pass
            return


_chain_system_sitecustomize()
if _LOG:
    for _n in _PATCH:
        if _n in sys.modules:      # imported before us (never at start-up)
            _PATCH[_n](sys.modules[_n])
    sys.meta_path.insert(0, _Finder())
