# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.351: judging R1's shared judge fixes (J1-J5) on MuJoCo, without
touching R1's records.

Run in the engine's venv, from evaluations/engine-reeval-3332:

    .engines/venv-mujoco/bin/python R1/judge3351.py h0probe          # J1(a), J1(b)
    .engines/venv-mujoco/bin/python R1/judge3351.py spill            # J4(a)
    .engines/venv-mujoco/bin/python R1/judge3351.py units H7 --only compliant --shard 0/4
    .engines/venv-mujoco/bin/python R1/judge3351.py merge H7 --only compliant

* `units` runs amendment 13's units of a scene (protocol.a13_units, in R1's
  order, the same Pi/S/S1 read from R1's committed subset). With --only
  compliant it keeps the units on a compliant point. A shard i/n takes every
  n-th of those, starting at i. Each unit is written to the shard file as
  soon as it ends. A shard restarted with the same arguments skips the units
  its file already holds, so a container restart loses at most one unit.
* `merge` judges the shards' runs with the fixed judge (protocol.judge, so
  the same bars R1 wrote) and compares each run with R1's record of the same
  run, matched by (case, point, seed, speed, angle, phase, mode). It writes
  `results/mujoco-3351/<scene>.json` and the before/after summary
  `<scene>.compare.json`.
Every record carries the branch commit and the harness and adapter hashes.
Nothing here writes to `results/mujoco/` (R1's).
"""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "results" / "mujoco-3351"
# MuJoCo's calibration cache for these re-runs is this section's own: J2 changes
# the fingerprint, and R1's committed entries must never be overwritten
os.environ.setdefault("R1_MUJOCO_CALIB_DIR", str(OUT))
sys.path.insert(0, str(HERE.parent / "harness"))
import common as C  # noqa: E402
import protocol as PR  # noqa: E402

ENGINE, VARIANT = "mujoco", "default"
R1_DIR = HERE / "results" / ENGINE


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                              cwd=HERE, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _dirty() -> bool | None:
    """Uncommitted changes to what makes, judges or drives these runs (None:
    git could not say)."""
    try:
        r = subprocess.run(["git", "status", "--porcelain", "--", "../harness", "../mujoco",
                            "judge3351.py"], capture_output=True, text=True, cwd=HERE, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return bool(r.stdout.strip())


def _prov(Sim) -> dict:
    piv = R1_DIR / f"pivot-{VARIANT}.json"           # J4's zeta source (implied_zeta_for)
    return {"commit": _commit(), "harness_dirty": _dirty(), "harness_source": PR.harness_source(),
            "adapter_source": PR.adapter_hash(Sim), "params_fingerprint": C.params_fingerprint(PR.P),
            "zeta_source_sha256": PR._sha256_file(piv)[:16] if piv.exists() else None}


SAME = ("harness_source", "adapter_source", "params_fingerprint", "zeta_source_sha256")


def _write(path: Path, doc: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(PR._plain(doc) if hasattr(PR, "_plain") else doc, default=float))
    tmp.replace(path)


def _keep(u: dict, only: str) -> bool:
    if only == "all":
        return True
    pt = u["core"] if u["kind"] == "h0" else u["job"]["point"]
    comp = pt.get("compliance", "rigid") != "rigid"
    return comp if only == "compliant" else not comp


def cmd_units(a) -> int:
    Sim = PR.load(ENGINE)
    sets, prov = PR.a13_sets(ENGINE, VARIANT, C.compliant_variant(Sim, VARIANT))
    units = [u for u in PR.a13_units(a.scene, sets) if _keep(u, a.only)]
    i, n = (int(x) for x in a.shard.split("/"))
    mine = units[i::n]
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{a.scene}-{a.only}.s{i}of{n}.shard.json"
    lock = open(path.with_suffix(".lock"), "w")
    try:                                       # one process per shard file (the bug pass)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit(f"{path.name}: another process holds this shard")
    doc = json.loads(path.read_text()) if path.exists() else None
    now = _prov(Sim)
    if doc is not None and any(doc["prov"].get(k) != now.get(k) for k in SAME):
        # a resumed shard never mixes harness, adapter or params versions (the bug pass)
        raise SystemExit(f"{path.name} was made under {[doc['prov'].get(k) for k in SAME]}, "
                         f"now {[now.get(k) for k in SAME]}: delete it to start over")
    if doc is None:
        doc = {"schema": "r1-3351-shard/1", "scene": a.scene, "only": a.only, "shard": [i, n],
               "units_total": len(units), "units_mine": len(mine), "subset": prov,
               "prov": now, "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "done": []}
    have = {d["key"] for d in doc["done"]}
    sl = PR.sensor_layer()
    for u in mine:
        key = PR.unit_key(u)
        if key in have:
            continue
        t0 = time.time()
        pt = {"id": u["job"]["pid"], "point": u["job"]["point"]} if u["kind"] == "start" else None
        runs = PR._run_unit(Sim, VARIANT, a.scene, u, sl)
        doc["done"].append({"k": u["k"], "key": key, "point": pt, "runs": runs,
                            "wall_s": time.time() - t0})
        doc["prov_last"] = _prov(Sim)
        _write(path, doc)
        print(f"{a.scene} {i}/{n}: {len(doc['done'])}/{len(mine)} units "
              f"({time.time() - t0:.0f} s)", flush=True)
    doc["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _write(path, doc)
    return 0


def _run_id(r: dict) -> str:
    m = r.get("metrics") or {}
    return json.dumps([r.get("case"), r.get("point_id"), r.get("seed"), r.get("speed"),
                       r.get("angle_deg"), r.get("phase"), m.get("mode")], sort_keys=True,
                      default=str)


def _h12_class(h: dict | None, j5b: bool = False) -> list[str]:
    """Why an H12.depth verdict is what it is: the failing clauses (with j5b,
    under pass_j5b: the impulse balance in place of J5's two checks)."""
    if not h:
        return []
    out = []
    if not h.get("wheel_floor_pass", True):
        out.append("wheel_floor")
    for b, v in (h.get("bodies") or {}).items():
        if not v.get("pass", True):
            out.append(f"body:{b}:{(v.get('contact') or {}).get('part_kind', '?')}")
    bal = h.get("balance") or {}
    if j5b:
        if (bal.get("impulse") or {}).get("pass") is False:
            out.append("balance_impulse(J5b)")
    else:
        if bal.get("pass") is False:
            out.append("balance")
        if (bal.get("moving") or {}).get("pass") is False:
            out.append("balance_moving")
    if (h.get("push_bound") or {}).get("pass") is False:
        out.append("push")
    if (h.get("pass_j5b", "absent") if j5b else h.get("pass_j5", h.get("pass", "absent"))) is None:
        out.append("unverified")
    return out


def cmd_merge(a) -> int:
    shards = sorted(OUT.glob(f"{a.scene}-{a.only}.s*of*.shard.json"))
    if not shards:
        raise SystemExit("no shard files")
    docs = [json.loads(p.read_text()) for p in shards]
    n = {d["shard"][1] for d in docs}
    if len(n) != 1 or len(docs) != n.pop():
        raise SystemExit(f"shards inconsistent or missing: {[p.name for p in shards]}")
    if len({tuple(d["prov"].get(k) for k in SAME) for d in docs}) != 1:
        raise SystemExit("the shards were made under different harness, adapter or params")
    Sim = PR.load(ENGINE)
    now = _prov(Sim)
    if any(docs[0]["prov"].get(k) != now.get(k) for k in SAME):
        # judged by the code that made them, never a later judge (the code review)
        raise SystemExit(f"the shards were made under {[docs[0]['prov'].get(k) for k in SAME]}, "
                         f"the code now is {[now.get(k) for k in SAME]}: merge from that commit")
    done = [u for d in docs for u in d["done"]]
    want = sum(d["units_mine"] for d in docs)
    complete = len(done) == want and all("finished_utc" in d for d in docs)
    sets, prov = PR.a13_sets(ENGINE, VARIANT, C.compliant_variant(Sim, VARIANT))
    cov = PR.a13_coverage(a.scene, sets, [], prov)
    res = PR._a13_finish(a.scene, done, cov)
    rec = {"schema": "r1-3351/1", "engine": ENGINE, "variant": VARIANT, "test": a.scene,
           "only": a.only, "complete": complete, "units": len(done), "units_wanted": want,
           "prov": [d["prov"] for d in docs], "subset": docs[0]["subset"],
           "note": "3.351: R1's units re-run under the fixed judge (J1-J5); not an R1 record",
           "bars": res["bars"], "runs": res["runs"],
           # a subset or an unfinished merge is never a scene's verdict (the bug pass)
           "pass": res["pass"] if (a.only == "all" and complete) else None,
           "pass_on_these_runs": res["pass"]}
    _write(OUT / f"{a.scene}-{a.only}.json", rec)
    before = {}
    r1 = R1_DIR / f"{a.scene}-default.json"
    if r1.exists():
        for r in json.loads(r1.read_text())["runs"]:
            before[_run_id(r)] = r
    # R1's verdict on the SAME runs (its records of the units re-run here),
    # so a subset is compared with the same subset, never with R1's whole scene
    matched = [before[_run_id(r)] for r in res["runs"] if _run_id(r) in before]
    recpoints = {p["id"]: p for p in res["points"]}
    # (R1's H0 brakes carry no CoM metrics: _j_h0 judges them by R1's own rule)
    bars_before = PR.judge(a.scene, matched, recpoints) if matched else {}
    rows = []
    for r in res["runs"]:
        b = before.get(_run_id(r))
        hb = ((b or {}).get("metrics") or {}).get("h12_depth")
        ha = (r.get("metrics") or {}).get("h12_depth")
        if ha is None and hb is None:
            continue
        rows.append({"id": _run_id(r), "before": hb and hb.get("pass"),
                     "after_j5b": (ha.get("pass_j5b", "absent") if ha else "absent"),
                     "after_why_j5b": _h12_class(ha, j5b=True),
                     "before_why": _h12_class(hb),
                     # J5's own verdict ("pass" is J5b's, the gate; the code review)
                     "after": ha.get("pass_j5", ha.get("pass")) if ha else "absent",
                     "after_why": _h12_class(ha), "after_a9": ha and (ha.get("a9") or {}).get("pass")})
    tally: dict = {}
    tally_b: dict = {}
    for x in rows:
        k = f"{x['before']} -> {x['after']}"
        tally[k] = tally.get(k, 0) + 1
        k = f"{x['before']} -> {x['after_j5b']}"
        tally_b[k] = tally_b.get(k, 0) + 1
    why_after: dict = {}
    for x in rows:
        for w in x["after_why"]:
            why_after[w] = why_after.get(w, 0) + 1
    why_after_b: dict = {}
    for x in rows:
        for w in x["after_why_j5b"]:
            why_after_b[w] = why_after_b.get(w, 0) + 1
    why_before: dict = {}
    for x in rows:
        for w in x["before_why"]:
            why_before[w] = why_before.get(w, 0) + 1
    cmp_ = {"scene": a.scene, "only": a.only, "complete": complete, "matched_runs": sum(
        x["before"] is not None or bool(x["before_why"]) for x in rows), "runs": len(rows),
        "h12_depth_transitions": tally, "h12_depth_transitions_j5b": tally_b, "failing_clauses_before": why_before,
        "failing_clauses_after": why_after, "failing_clauses_after_j5b": why_after_b,
        "bars_after": {k: {"pass": v.get("pass"), "value": v.get("value")}
                       for k, v in res["bars"].items()},
        "bars_r1_same_runs": {k: {"pass": v.get("pass"), "value": v.get("value")}
                              for k, v in bars_before.items()},
        "r1_runs_matched": len(matched),
        "rows": rows}
    _write(OUT / f"{a.scene}-{a.only}.compare.json", cmp_)
    print(json.dumps({k: v for k, v in cmp_.items() if k != "rows"}, indent=1, default=str))
    return 0


def _h0_point(Sim, pid: str, mu: float) -> dict:
    """The H0 brake's point: a core of Pi (H0's tier A) with the brake's floor
    friction (a brake's point_id is C.point_id of that, protocol._h0_runs)."""
    sets, _ = PR.a13_sets(ENGINE, VARIANT, C.compliant_variant(Sim, VARIANT))
    for core in sets["A"]:
        pt = dict(core, floor_friction=mu)
        if C.point_id(pt) == pid:
            return pt
    raise KeyError(pid)


def _brake(Sim, pt: dict, v: float, mu: float) -> dict:
    """One H0 brake exactly as protocol._h0_runs makes it, with J1's floor."""
    pt = dict(pt, floor_friction=mu)
    scene = PR.S.build("H0", PR.P, pt, {"layout": "open"})
    run = PR.Run(Sim, scene, pt, VARIANT, 0)
    try:
        run.settle()
        run.drive(v)
        run.run_for(2.0)
        run.drive(0.0)
        s0 = run.sim.chassis()
        fl = PR.BrakeFloor(s0, pt, mu)
        run.run_for(5.0, watch=fl)
        s1 = run.sim.chassis()
        m = fl.result()
        m["stop_m"] = math.hypot(s1["x"] - s0["x"], s1["y"] - s0["y"])
        m["floor_v2_m"] = (s0["vx"] ** 2 + s0["vy"] ** 2) / (2 * mu * PR.P["gravity"])
        imp = m["fn_impulse_over_mgT"]       # None when the floor saw no step
        m["pass_impulse"] = imp is not None and abs(imp - 1.0) <= PR.IMPULSE_TOL
        m["pass_j1"] = (m["com_peak_m"] >= (1 - PR.FLOOR_TOL) * m["floor_measured_m"]
                        and m["pass_impulse"])
        m["pass_half_mu"] = m["com_peak_m"] >= (1 - PR.FLOOR_TOL) * m["floor_measured_half_mu_m"]
        return m
    finally:
        run.close()


def cmd_h0probe(a) -> int:
    Sim = PR.load(ENGINE)
    probe = json.loads((HERE.parent / "mujoco" / "probes" / "h0-probe-default.json").read_text())
    out = []
    for p in probe["probes"]:
        pid = p["point_id"]
        base = _h0_point(Sim, pid, p["mu"])
        m = _brake(Sim, base, p["v"], p["mu"])
        m.update(point_id=pid, mu=p["mu"], v=p["v"], probe_com_peak_over_floor=p["com_peak_over_floor"],
                 probe_net_m=p["net_m"])
        out.append(m)
        print(f"{pid} mu {p['mu']}: peak/floor_meas {m['com_peak_m'] / m['floor_measured_m']:.3f} "
              f"pass {m['pass_j1']} (impulse {m['fn_impulse_over_mgT']})  half-mu pass {m['pass_half_mu']}  net {m['stop_m'] * 1000:.2f} mm "
              f"(probe {p['net_m'] * 1000:.2f})", flush=True)
    doc = {"schema": "r1-3351-h0probe/1", "prov": _prov(Sim), "brakes": out,
           "j1a": sum(b["pass_j1"] for b in out), "j1b_fail": sum(not b["pass_half_mu"] for b in out),
           "n": len(out)}
    OUT.mkdir(parents=True, exist_ok=True)
    _write(OUT / "h0-probe-j1.json", doc)
    print(f"J1(a): {doc['j1a']}/{doc['n']} pass; J1(b): {doc['j1b_fail']}/{doc['n']} fail at mu/2")
    return 0


def cmd_spill(a) -> int:
    """J4(a): R1's failing H7 spill run (ae1210fc53, seed 0, forward, 0.2 m/s)."""
    Sim = PR.load(ENGINE)
    rec = json.loads((R1_DIR / "H7-default.json").read_text())
    pts = {p["id"]: p["point"] for p in rec["points"]}
    pt = pts["ae1210fc53"]
    scene = PR.S.build("H7", PR.P, pt, {"kind": "spill"})
    run, t_go = PR.phase2(Sim, scene, pt, VARIANT, 0, 0.2, "forward",
                          PR._duration(scene, 0.2))
    try:
        dep = PR.h12_depth(run.rec, scene, 0.2, float(run.sim.static_deflection))
    finally:
        run.close()
    doc = {"schema": "r1-3351-spill/1", "prov": _prov(Sim), "point_id": "ae1210fc53",
           "h12_depth": dep}
    OUT.mkdir(parents=True, exist_ok=True)
    _write(OUT / "h7-spill-j4.json", doc)
    print(json.dumps({"wheel_floor_judged_mm": dep["wheel_floor_judged_mm"],
                      "a9": dep["a9"], "contact": dep["wheel_floor_contact"], "pass": dep["pass"]},
                     indent=1, default=str))
    return 0


BALANCE_CASES = [  # R1's balance failures (3.341's log): H2's 3 pivots, H8's 3 worst star runs
    ("H2", {"kind": "shag", "sink_mm": 5.0}, "1aecc2f79f", 0, 0.1, "pivot"),
    ("H2", {"kind": "shag", "sink_mm": 5.0}, "1aecc2f79f", 3, 0.1, "pivot"),
    ("H2", {"kind": "shag", "sink_mm": 5.0}, "1aecc2f79f", 4, 0.1, "pivot"),
    ("H8", {"kind": "star"}, "43207be419", 1, 0.2, "forward"),
    ("H8", {"kind": "star"}, "8e680eb4db", 3, 0.2, "forward"),
    ("H8", {"kind": "star"}, "30c1a9b3af", 4, 0.2, "forward"),
]


def cmd_balanceprobe(a) -> int:
    """J5(a), the second opinion's check: on every sample amendment 9 took
    (quiet, near-vertical normals), the vertical sum of MuJoCo's FULL contact
    forces on the Rover (normal and friction, mj_contactForce in the contact
    frame) against m a_z, beside the normal-only sum the judge sees."""
    import mujoco
    import numpy as np
    Sim = PR.load(ENGINE)
    out = []
    for sc, case, pid, seed, v, mode in BALANCE_CASES:
        rec = json.loads((R1_DIR / f"{sc}-default.json").read_text())
        pt = {p["id"]: p["point"] for p in rec["points"]}[pid]
        rows = []
        orig = PR.Recorder.sample

        def sample(self, sim, ch, wh, _rows=rows):
            n0 = self.balance_n_a9
            orig(self, sim, ch, wh)
            if self.balance_n_a9 == n0:
                return
            d, m = sim.d, sim.m
            f6 = np.zeros(6)
            full = normal = 0.0
            for k in range(d.ncon):
                s0, s1 = sim._side(k, 0), sim._side(k, 1)
                if s0[4] == "rover" and s1[4] != "rover":
                    sign = -1.0                    # rover is geom1: the frame's force acts on geom2
                elif s1[4] == "rover" and s0[4] != "rover":
                    sign = 1.0
                else:
                    continue
                mujoco.mj_contactForce(m, d, k, f6)
                fr = np.asarray(d.contact[k].frame).reshape(3, 3)
                fw = sign * (fr.T @ f6[:3])        # world force on the Rover
                full += float(fw[2])
                normal += sign * f6[0] * float(fr[0, 2])
            target = self.mass * float(sim.imu()["acc"][2])
            _rows.append({"t": sim.time, "normal_err": abs(normal - target) / target,
                          "full_err": abs(full - target) / target,
                          "judge_fz_err": abs(self.fz - target) / target})
        PR.Recorder.sample = sample
        try:
            scene = PR.S.build(sc, PR.P, pt, case)
            scene = PR._turned(scene, 0.0)
            run, t_go = PR.phase2(Sim, scene, pt, VARIANT, seed, v, mode, PR._duration(scene, v))
            try:
                if mode == "forward":
                    PR.phase3(run)
                bal = PR.h12_depth(run.rec, scene, v)["balance"]
            finally:
                run.close()
        finally:
            PR.Recorder.sample = orig
        if bal is None:          # a rigid run has no balance check (J5 judges compliant points)
            raise SystemExit(f"{sc} {pid}: the run is rigid; the balance probe's cases must be compliant")
        worst = lambda k: max((r[k] for r in rows), default=None)  # noqa: E731
        res = {"scene": sc, "case": case, "point_id": pid, "seed": seed, "speed": v, "mode": mode,
               "samples": len(rows), "worst_normal_only_err": worst("normal_err"),
               "worst_judge_err": worst("judge_fz_err"), "worst_full_force_err": worst("full_err"),
               "full_within_10pct": all(r["full_err"] <= PR.BALANCE_TOL for r in rows),
               "j5_at_rest": {k: bal[k] for k in ("pass", "worst_error", "samples")},
               "j5_moving": bal["moving"], "j5b_impulse": bal["impulse"]}
        out.append(res)
        print(json.dumps(res), flush=True)
    doc = {"schema": "r1-3351-balance/1", "prov": _prov(Sim), "cases": out}
    OUT.mkdir(parents=True, exist_ok=True)
    _write(OUT / "balance-probe-j5.json", doc)
    return 0


def cmd_sheetprobe(a) -> int:
    """J6's evidence for H7's sheet failures: R1's sheet run (1aecc2f79f,
    seed 0, forward, 0.3 m/s). Wheel L2's floor pair on bare floor before the
    sheet and on the sheet, beside its sheet pair (depth, F_n, normal, F_spell).
    Wraps the Recorder's per-pair judge to read; it changes no verdict."""
    import numpy as np
    Sim = PR.load(ENGINE)
    rec = json.loads((R1_DIR / "H7-default.json").read_text())
    pt = {p["id"]: p["point"] for p in rec["points"]}["1aecc2f79f"]
    scene = PR.S.build("H7", PR.P, pt, {"kind": "sheet"})
    floor, rows, pending = {}, {"bare_floor": [], "on_sheet": []}, {}
    orig = PR.Recorder._judge_j4

    def jj(self, part, b, d, fn, nv, wheel_cs, axle, t):
        j, how = orig(self, part, b, d, fn, nv, wheel_cs, axle, t)
        if part != "L2":
            return j, how
        if b == "floor":
            floor[part] = (t, d * 1e3, fn)
            if pending.get(part) is not None and pending[part]["t"] == t:
                # the sheet pair came first this step: fill its floor half now
                pending[part].update(floor_depth_mm=d * 1e3, floor_fn_n=fn)
                pending[part] = None
            if 1.5 <= t < 2.0 and (not rows["bare_floor"] or t - rows["bare_floor"][-1]["t"] >= 0.2):
                rows["bare_floor"].append({"t": t, "floor_depth_mm": d * 1e3, "floor_fn_n": fn,
                                           "linear_k_depth_mm": fn / self.kc * 1e3})
        elif b == "sheet" and (not rows["on_sheet"] or t - rows["on_sheet"][-1]["t"] >= 0.5):
            n = np.asarray(nv, dtype=float)
            # the floor pair of THIS step (the code review: pairs are judged in
            # dict order, so the floor pair may come after the sheet pair)
            ft, fd, ff = floor.get(part, (None, None, None))
            row = {"t": t, "sheet_depth_mm": d * 1e3, "sheet_fn_n": fn,
                   "sheet_normal": [round(float(x), 3) for x in n / max(np.linalg.norm(n), 1e-12)],
                   "floor_depth_mm": fd if ft == t else None, "floor_fn_n": ff if ft == t else None,
                   "f_spell_n": self.spell_f.get((part, b)), "judged_by": how["judged_by"]}
            rows["on_sheet"].append(row)
            pending[part] = row if ft != t else None
        return j, how

    PR.Recorder._judge_j4 = jj
    try:
        run, _ = PR.phase2(Sim, scene, pt, VARIANT, 0, 0.3, "forward", PR._duration(scene, 0.3))
        try:
            dep = PR.h12_depth(run.rec, scene, 0.3, float(run.sim.static_deflection))
            k = run.rec.kc
        finally:
            run.close()
    finally:
        PR.Recorder._judge_j4 = orig
    doc = {"schema": "r1-3351-sheet/1", "prov": _prov(Sim), "point_id": "1aecc2f79f",
           "k_n_per_m": k, "sheet_feature_mm": scene.body("sheet").feature_m * 1e3,
           "rows": rows, "sheet_verdict": dep["bodies"].get("sheet")}
    OUT.mkdir(parents=True, exist_ok=True)
    _write(OUT / "h7-sheet-j6.json", doc)
    print(json.dumps(rows, indent=1, default=str))
    return 0


WHEEL_FLOOR_LIMIT_MM = 3.0     # protocol.h12_depth's wheel-floor clause (judged < 0.003 m)


def cmd_dropprobe(a) -> int:
    """J6's evidence for H9's wheel-floor failures: R1's drop run (8e680eb4db,
    seed 0, forward, 0.1 m/s), whose judged sample is wheel R0 landing on the
    lower floor (3.73 mm at 0.0 N, F_spell 53.6 N, still deepening). Every
    step of R0's floor pair for 20 ms either side of that sample: depth, F_n,
    F_patch and the judge's verdict, beside the F_patch averaged
    over the trailing 2 and 5 ms (over the steps the pair was judged on: a
    step it was absent from is not a zero in the mean, the bug pass). Wraps
    the Recorder's per-pair judge to read; it changes no verdict."""
    Sim = PR.load(ENGINE)
    rec = json.loads((R1_DIR / "H9-default.json").read_text())
    pid = "8e680eb4db"
    pt = {p["id"]: p["point"] for p in rec["points"]}[pid]
    scene = PR.S.build("H9", PR.P, pt, {"kind": "drop"})
    allr: list = []
    orig = PR.Recorder._judge_j4

    def jj(self, part, b, d, fn, nv, wheel_cs, axle, t):
        j, how = orig(self, part, b, d, fn, nv, wheel_cs, axle, t)
        if part == "R0" and b == "floor":
            allr.append({"t": t, "depth_mm": d * 1e3, "fn_n": fn,
                         "f_patch_n": how.get("f_patch_n", fn), "f_spell_n": how.get("f_spell_n"),
                         "rate_m_s": how.get("rate_m_s"), "judged_mm": j * 1e3,
                         "judged_by": how["judged_by"]})
        return j, how

    PR.Recorder._judge_j4 = jj
    try:
        run, _ = PR.phase2(Sim, scene, pt, VARIANT, 0, 0.1, "forward", PR._duration(scene, 0.1))
        try:
            dep = PR.h12_depth(run.rec, scene, 0.1, float(run.sim.static_deflection))
            k = run.rec.kc
        finally:
            run.close()
    finally:
        PR.Recorder._judge_j4 = orig
    # 20 ms either side of the judged sample (the judge is called every step)
    tj = (dep.get("wheel_floor_contact") or {}).get("t")
    if tj is None:
        raise SystemExit("the run has no judged wheel-floor contact")
    # the trailing means over every recorded step of the pair (the code review:
    # never over the window alone, which would shorten its first means)
    for i, st in enumerate(allr):
        if abs(st["t"] - tj) > 0.020 + 1e-9:
            continue
        for w in (2, 5):
            win, j = [], i
            while j >= 0 and st["t"] - allr[j]["t"] < w * 1e-3 - 1e-9:
                win.append(allr[j]["f_patch_n"])
                j -= 1
            st[f"f_patch_mean_{w}ms_n"] = sum(win) / len(win)
            st[f"judged_on_mean_{w}ms_mm"] = max(0.0, st["depth_mm"] - st[f"f_patch_mean_{w}ms_n"] / k * 1e3)
    steps = [x for x in allr if abs(x["t"] - tj) <= 0.020 + 1e-9]
    for x in steps:
        x["dt_ms"] = (x["t"] - tj) * 1e3
    limit = WHEEL_FLOOR_LIMIT_MM
    doc = {"schema": "r1-3351-drop/1", "prov": _prov(Sim), "point_id": pid, "k_n_per_m": k,
           "wheel_floor_limit_mm": limit, "steps": steps,
           "summary": {"steps": len(steps),
                       "over_limit_per_step": sum(s["judged_mm"] > limit for s in steps),
                       "over_limit_on_mean_2ms": sum(s["judged_on_mean_2ms_mm"] > limit for s in steps),
                       "over_limit_on_mean_5ms": sum(s["judged_on_mean_5ms_mm"] > limit for s in steps),
                       "zero_force_steps": sum(s["fn_n"] < 0.01 for s in steps),
                       "max_depth_mm": max((s["depth_mm"] for s in steps), default=None)},
           "verdict": {"wheel_floor_judged_mm": dep.get("wheel_floor_judged_mm"),
                       "wheel_floor_pass": dep.get("wheel_floor_pass"),
                       "contact": dep.get("wheel_floor_contact")}}
    OUT.mkdir(parents=True, exist_ok=True)
    _write(OUT / "h9-drop-j6.json", doc)
    print(json.dumps(doc["summary"], indent=1), json.dumps(doc["verdict"], default=str))
    return 0


def _cutoff_case(args) -> dict:
    """One run of `cutoffprobe`: phase 2 forward then phase 3, every J5b
    interval with the judge's terms beside MuJoCo's FULL contact force."""
    import mujoco
    import numpy as np
    sink, pid, seed = args
    Sim = PR.load(ENGINE)
    rec = json.loads((R1_DIR / "H2-default.json").read_text())
    pt = {p["id"]: p["point"] for p in rec["points"]}[pid]
    rows: list = []
    acc = {"full": 0.0, "nz_min": 1.0, "phase": 2}
    orig_call, orig_sample = PR.Recorder.__call__, PR.Recorder.sample

    def call(self, sim, _acc=acc):
        # this step's force first: orig_call ends an interval by calling sample(),
        # which closes the window, so the step must already be in it (the bug pass)
        d, m = sim.d, sim.m
        f6 = np.zeros(6)
        for k in range(d.ncon):
            s0, s1 = sim._side(k, 0), sim._side(k, 1)
            if s0[4] == "rover" and s1[4] != "rover":
                sign = -1.0                        # rover is geom1: the frame's force acts on geom2
            elif s1[4] == "rover" and s0[4] != "rover":
                sign = 1.0
            else:
                continue
            mujoco.mj_contactForce(m, d, k, f6)
            fr = np.asarray(d.contact[k].frame).reshape(3, 3)
            _acc["full"] += sign * float((fr.T @ f6[:3])[2]) * sim.dt
            _acc["nz_min"] = min(_acc["nz_min"], abs(float(fr[0, 2])))
        orig_call(self, sim)

    def sample(self, sim, ch, wh, _acc=acc, _rows=rows):
        pre = (self.imp_fz, self.imp_fric, self.imp_t, self.imp_vertical, self.imp_vz0,
               self.balance_imp_n)
        orig_sample(self, sim, ch, wh)
        fz, fric, t, vert, vz0, n0 = pre
        if self.balance_imp_n > n0:            # a judged interval (not dropped)
            mgT = self.mass * PR.P["gravity"] * t
            want = self.mass * (PR.P["gravity"] * t + self.imp_vz0 - vz0)
            _rows.append({"t": sim.time, "phase": _acc["phase"], "vertical": vert,
                          "nz_min": _acc["nz_min"],
                          "judged": max(0.0, abs(fz - want) - (0.0 if vert else fric)) / mgT,
                          "normal_only_err": (fz - want) / mgT,
                          "full_force_err": (_acc["full"] - want) / mgT,
                          "cone_allowance": fric / mgT,
                          "judged_cone_every_interval": max(0.0, abs(fz - want) - fric) / mgT})
        _acc["full"], _acc["nz_min"] = 0.0, 1.0

    PR.Recorder.__call__, PR.Recorder.sample = call, sample
    try:
        scene = PR._turned(PR.S.build("H2", PR.P, pt, {"kind": "shag_block", "sink_mm": sink}), 0.0)
        run, _ = PR.phase2(Sim, scene, pt, VARIANT, seed, 0.1, "forward", PR._duration(scene, 0.1))
        try:
            imp2 = PR.h12_depth(run.rec, scene, 0.1)["balance"]["impulse"]
            acc["phase"] = 3
            PR.phase3(run)
            imp3 = PR.h12_depth(run.rec, scene, 0.1)["balance"]["impulse"]
        finally:
            run.close()
    finally:
        PR.Recorder.__call__, PR.Recorder.sample = orig_call, orig_sample
    if not rows:
        raise SystemExit(f"{args}: no judged J5b interval")
    over = [r for r in rows if r["judged"] > PR.BALANCE_TOL]
    return {"sink_mm": sink, "point_id": pid, "seed": seed,
            "j5b_phase2": {k: imp2[k] for k in ("pass", "samples", "tilted", "worst_error")},
            "j5b_phase3": {k: imp3[k] for k in ("pass", "samples", "tilted", "worst_error")},
            "intervals": len(rows), "over": over,
            "worst_full_force_err": max(abs(r["full_force_err"]) for r in rows),
            "worst_judged_cone_every_interval": max(r["judged_cone_every_interval"] for r in rows)}


def cmd_cutoffprobe(a) -> int:
    """J6's evidence for H2's J5b failures: every run of H2's merged record
    that J5b fails on the balance (shag_block, 10 and 15 mm), re-run with each
    20 Hz interval's normal-only vertical impulse (the judge's) beside MuJoCo's
    FULL contact force (normal and friction, mj_contactForce), and beside the
    verdict the integrated cone bound would give if it applied on every
    interval, not only a tilted one. Wraps the Recorder to read; it changes no
    verdict. Phase 3's record holds phase 2's intervals too.

    Each case is re-built as a held-block forward run at 0.1 m/s, angle 0,
    which every failure it found was (checked below, never assumed). Run it
    from the commit whose harness made the record: protocol.py is in
    harness_source, and this probe's prov names the code it ran under."""
    from multiprocessing import Pool
    merged = json.loads((OUT / "H2-compliant.json").read_text())

    def imp(r):
        return (((r.get("metrics") or {}).get("h12_depth") or {}).get("balance") or {}).get("impulse") or {}
    failing = [r for r in merged["runs"] if imp(r).get("pass") is False]
    for r in failing:
        if (r["case"].get("kind") != "shag_block" or r["speed"] != 0.1 or r["angle_deg"]
                or r["phase"] not in (2, 3) or r["metrics"].get("mode") not in ("forward", None)):
            raise SystemExit(f"cutoffprobe re-builds held-block forward runs only, not {_run_id(r)}")
    cases = sorted({(r["case"]["sink_mm"], r["point_id"], r["seed"]) for r in failing})
    with Pool(4) as pool:
        out = pool.map(_cutoff_case, cases)
    doc = {"schema": "r1-3351-cutoff/1", "prov": _prov(PR.load(ENGINE)), "cases": out,
           "summary": {"runs_failing_j5b": len(failing),
                       "cases": len(out),
                       "over_intervals": sum(len(c["over"]) for c in out),
                       "over_vertical": sum(r["vertical"] for c in out for r in c["over"]),
                       "worst_full_force_err": max(c["worst_full_force_err"] for c in out),
                       "worst_judged_cone_every_interval": max(
                           c["worst_judged_cone_every_interval"] for c in out)}}
    OUT.mkdir(parents=True, exist_ok=True)
    _write(OUT / "h2-cutoff-j6.json", doc)
    print(json.dumps(doc["summary"], indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("units")
    u.add_argument("scene")
    u.add_argument("--only", choices=("compliant", "rigid", "all"), default="all")
    u.add_argument("--shard", default="0/1")
    m = sub.add_parser("merge")
    m.add_argument("scene")
    m.add_argument("--only", choices=("compliant", "rigid", "all"), default="all")
    sub.add_parser("h0probe")
    sub.add_parser("spill")
    sub.add_parser("balanceprobe")
    sub.add_parser("sheetprobe")
    sub.add_parser("dropprobe")
    sub.add_parser("cutoffprobe")
    a = ap.parse_args(argv)
    return {"units": cmd_units, "merge": cmd_merge, "h0probe": cmd_h0probe,
            "spill": cmd_spill, "balanceprobe": cmd_balanceprobe,
            "sheetprobe": cmd_sheetprobe, "dropprobe": cmd_dropprobe,
            "cutoffprobe": cmd_cutoffprobe}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
