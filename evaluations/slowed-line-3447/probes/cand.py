# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE ONLY. PICAR_3447=1: robot.safety with 3.447's candidate, by source replacement."""
import os, sys, importlib.util, logging
logging.disable(logging.CRITICAL)
ROOT=os.getcwd(); sys.path.insert(0,ROOT)
ON=os.environ.get("PICAR_3447")=="1"
def swap(s,a,b):
    assert s.count(a)==1,(s.count(a),a); return s.replace(a,b)
def patched():
    s=open(ROOT+"/robot/safety.py").read()
    s=swap(s,"""        if v == 0 or (cap is None and not revet):
            self._cap_bar_v = None
        if cap is not None""","""        if v == 0:
            self._cap_bar_v = None
        if v != 0:
            v_bar = self._line_v(v, cap is not None, revet and reason is None)
        if cap is not None""")
    s=swap(s,"""            v_bar = self._capped_bar_v(v_bar, cap, revet)
        elif revet and self._cap_bar_v is not None:
            # The cap lapsed or was cleared under a standing capped command:
            # its re-vets keep the asked bar until a new command (review).
            v_bar = self._capped_bar_v(v_bar, math.inf, True)
""","")
    s=swap(s,"    def forget_cap_bar(self)","""    def _line_v(self, v, capped, revet):
        mem = self._cap_bar_v if revet else None
        if mem is not None and (mem > 0) != (v > 0):
            mem = None
        line = abs(v) if mem is None else max(abs(v), abs(mem))
        if capped and self._asked_v_m_s is not None:
            line = max(line, abs(self._asked_v_m_s))
        self._cap_bar_v = math.copysign(line, v)
        return self._cap_bar_v

    def forget_cap_bar(self)""")
    return s
if ON:
    spec=importlib.util.find_spec("robot.safety")
    m=importlib.util.module_from_spec(spec); sys.modules["robot.safety"]=m
    exec(compile(patched(),spec.origin,"exec"),m.__dict__)
    import robot; robot.safety=m
