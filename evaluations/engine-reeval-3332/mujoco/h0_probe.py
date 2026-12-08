# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.341.B: the H0 brake probe (the orchestrator's ruling, 10:41Z 12-06).

H0 (a13, e5a3e4db7) FAILED H12.friction_floor: 1,217 of 1,464 brakes stopped
short of v^2/2 mu g, down to 0.44 of it at mu 1.0. The record holds the
chassis' net travel over the 5 s after the cut and no trace, so it cannot
tell a judge artefact (net, not peak, travel; a chassis that pitches and
settles back) from an engine limit (friction beyond the cone). This probe
re-runs a handful of those brakes exactly as protocol.py's _h0_runs does
(settle, drive v for 2 s, cut, 5 s), reads the same net stop, and traces
beside it, at 1 kHz:

  * peak along-heading travel (the heading at the cut) against net travel;
  * pitch;
  * each wheel's |F_t| / (mu F_n), per contact and summed per wheel, with
    the contact's own friction coefficient (MuJoCo's fricmix result) beside
    the scene's mu;
  * the summed floor normal force against m g, the chassis' deceleration
    against mu g, and any rover contact that is not a wheel.

It reads protocol.py and the adapter; it changes neither (the ruling: never
protocol.py). Untimed: wall time is bookkeeping, never a result.

    R1_ENVS=... <venv-mujoco>/bin/python mujoco/h0_probe.py [--smoke] [--out FILE]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import subprocess
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "harness"))
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402
import protocol as PR  # noqa: E402

import mujoco  # noqa: E402

P = PR.P
RESULTS = PR.results_root() / "mujoco"          # the H0 record read (R1_RESULTS honoured)
PROBES = HERE / "probes"                        # never results/: not a judged record
TRACE_HZ = 1000
# the brakes probed: (mu, v) and how many of the worst (lowest stop/floor)
# and best runs from the H0 record at each
PICKS = [((1.0, 0.5), 3, 1), ((0.5, 0.5), 2, 1)]


def chosen(h0: dict, smoke: bool, cores: dict) -> list[dict]:
    """The H0 record's brakes to re-run: the worst and the best by stop/floor,
    and the worst on a rigid point (rigid points fail too)."""
    out = []
    for (mu, v), n_worst, n_best in PICKS:
        rows = [r for r in h0["runs"] if r["phase"] == "brake" and r["speed"] == v
                and r["metrics"]["friction"] == mu and not r.get("blowup")]
        off = [r["point_id"] for r in rows if r["point_id"] not in cores]
        if off:
            raise SystemExit(f"{off[:3]}: not on this grid (other parameters?)")
        rows.sort(key=lambda r: r["metrics"]["stop_m"] / r["metrics"]["floor_m"])
        rigid = [r for r in rows if cores[r["point_id"]]["compliance"] == "rigid"]
        pick, seen = [], set()
        for r in rows[:n_worst] + rigid[:1] + rows[-n_best:]:
            if r["point_id"] not in seen:
                seen.add(r["point_id"])
                pick.append(r)
        out += pick[:1] if smoke else pick
        if smoke:
            break
    return out


def cores_by_pid(mus) -> dict:
    """point_id(core + floor_friction) -> core, over the whole grid."""
    m = {}
    for core in C.grid(P, PR.CORE_AXES, compliant=True):
        for mu in mus:
            m[C.point_id(dict(core, floor_friction=mu))] = core
    return m


def wheel_contacts(sim) -> tuple[dict, list, float]:
    """Each wheel's contacts with anything not the rover: per contact
    (F_n, |F_t|, the contact's friction); plus the rover's other contacts and
    the summed normal force of every rover contact."""
    m, d = sim.m, sim.d
    gid = {g: n for n, g in sim.wheel_geom.items()}
    wheels = {n: [] for n in sim.wheel_geom}
    other, fn_all = [], 0.0
    cf = np.zeros(6)
    for k in range(d.ncon):
        c = d.contact[k]
        s0, s1 = sim._side(k, 0), sim._side(k, 1)
        if (s0[4] == "rover") == (s1[4] == "rover"):
            continue                       # not a rover-world contact
        mujoco.mj_contactForce(m, d, k, cf)
        fn, ft = float(cf[0]), float(math.hypot(cf[1], cf[2]))
        fn_all += fn
        g = c.geom[0] if s0[4] == "rover" else c.geom[1]
        if g in gid:
            wheels[gid[g]].append((fn, ft, float(c.friction[0])))
        elif fn > 0.0:
            rv = s0 if s0[4] == "rover" else s1
            other.append({"part": rv[1], "fn": fn})
    return wheels, other, fn_all


def contact_force_world(sim) -> tuple[np.ndarray, float, float]:
    """The summed force every contact puts on the rover, in the world frame,
    from this step's solve (mj_contactForce's contact-frame force; the
    frame's normal points geom1 -> geom2, so the force on geom2 is +); the
    summed normal force; and the largest |F_t|/(mu F_n) of any contact (the
    cone, checked every step)."""
    m, d = sim.m, sim.d
    cf = np.zeros(6)
    total = np.zeros(3)
    fn_sum, cone = 0.0, 0.0
    for k in range(d.ncon):
        s0, s1 = sim._side(k, 0)[4] == "rover", sim._side(k, 1)[4] == "rover"
        if s0 == s1:
            continue
        mujoco.mj_contactForce(m, d, k, cf)
        c = d.contact[k]
        f = np.asarray(c.frame).reshape(3, 3).T @ cf[:3]
        total += f if s1 else -f
        fn_sum += float(cf[0])
        if cf[0] > 1e-6:
            cone = max(cone, math.hypot(cf[1], cf[2]) / (float(c.friction[0]) * cf[0]))
    return total, fn_sum, cone


def probe(run, mu, v) -> dict:
    """protocol._h0_runs' brake, traced."""
    sim = run.sim
    mass = float(sim.m.body_subtreemass[sim.m.jnt_bodyid[sim.m.joint("root").id]])
    g = P["gravity"]
    run.settle()
    run.drive(v)
    run.run_for(2.0)
    run.drive(0.0)
    s0 = sim.chassis()
    h = np.array([math.cos(s0["yaw"]), math.sin(s0["yaw"])])
    p0 = np.array([s0["x"], s0["y"]])
    root = sim.m.jnt_bodyid[sim.m.joint("root").id]
    com0 = np.array(sim.d.subtree_com[root])     # mj_step's (start of its step)
    impulse = np.zeros(3)                        # the contacts' impulse on the rover
    # the CoM's velocity along the heading, from the contacts' impulse (Newton:
    # gravity is vertical); it starts from the CoM's own velocity at the cut
    # (mj_subtreeVel writes only the subtree_* fields, never the trajectory)
    mujoco.mj_subtreeVel(sim.m, sim.d)
    v_com = float(np.asarray(sim.d.subtree_linvel[root])[:2] @ h)
    v_com0 = v_com
    fn_max_step, cone_max_step = 0.0, 0.0        # every step's, not the 1 kHz samples'
    every = max(1, int(round(1.0 / (TRACE_HZ * sim.dt))))
    n = int(round(5.0 / sim.dt))
    tr = {"t": [], "along": [], "pitch_deg": [], "vx_h": [], "fn_sum_over_mg": [],
          "com_along": [], "com_v": [],
          "wheel_ratio": {w: [] for w in sim.wheel_geom}, "wheel_omega": {w: [] for w in sim.wheel_geom}}
    worst_contact = {"ratio": 0.0}
    mu_seen = set()
    other_seen = {}
    for i in range(n):
        run.step(1)
        fw, fn_step, cone_step = contact_force_world(sim)
        impulse += fw * sim.dt
        v_com += float(fw[:2] @ h) / mass * sim.dt
        fn_max_step = max(fn_max_step, fn_step)
        cone_max_step = max(cone_max_step, cone_step)
        if i % every:
            continue
        s = sim.chassis()
        p = np.array([s["x"], s["y"]])
        tr["t"].append(round((i + 1) * sim.dt, 4))
        tr["along"].append(float((p - p0) @ h))
        tr["pitch_deg"].append(math.degrees(s["pitch"]))
        tr["vx_h"].append(float(np.array([s["vx"], s["vy"]]) @ h))
        tr["com_along"].append(float((np.array(sim.d.subtree_com[root])[:2] - com0[:2]) @ h))
        tr["com_v"].append(v_com)
        wc, other, fn_all = wheel_contacts(sim)
        tr["fn_sum_over_mg"].append(fn_all / (mass * g))
        for o in other:
            other_seen[o["part"]] = max(other_seen.get(o["part"], 0.0), o["fn"])
        ws = sim.wheels()
        for w, cs in wc.items():
            fn = sum(c[0] for c in cs)
            ft = sum(c[1] for c in cs)          # an upper bound on |sum F_t|
            tr["wheel_ratio"][w].append(ft / (mu * fn) if fn > 1e-6 else None)
            tr["wheel_omega"][w].append(ws[w]["speed"])
            for fn_c, ft_c, mu_c in cs:
                mu_seen.add(round(mu_c, 6))
                if fn_c > 1e-6 and ft_c / (mu_c * fn_c) > worst_contact["ratio"]:
                    worst_contact = {"ratio": ft_c / (mu_c * fn_c), "wheel": w, "t": tr["t"][-1],
                                     "fn": fn_c, "ft": ft_c, "mu_contact": mu_c}
    s1 = sim.chassis()
    com1 = np.array(sim.d.subtree_com[root])
    net = math.hypot(s1["x"] - s0["x"], s1["y"] - s0["y"])
    v0 = math.hypot(s0["vx"], s0["vy"])
    floor = v0 ** 2 / (2 * mu * g)
    along = np.array(tr["along"])
    t = np.array(tr["t"])
    ca = np.array(tr["com_along"])
    cv = np.array(tr["com_v"])
    # on the CoM (the chassis origin swings with pitch): the stopping time is
    # the first sample at or below 1 % of v0; the deceleration's mean to it
    # and its peak over 10 ms windows (None where there is no stop to measure)
    stopped = np.nonzero(cv <= 0.01 * v0)[0]
    stop_found = bool(stopped.size)
    i_stop = int(stopped[0]) if stop_found else len(cv) - 1
    t_stop = float(t[i_stop])
    a_mean = v0 / t_stop if stop_found and t_stop > 0 else None
    spacing = every * sim.dt
    w10 = max(1, int(round(0.010 / spacing)))
    a_peak = float(np.max(-(cv[w10:i_stop + 1] - cv[:i_stop + 1 - w10]) / (w10 * spacing))) \
        if stop_found and i_stop > w10 else None
    ratios = [r for w in tr["wheel_ratio"].values() for r in w if r is not None]
    fn_mean_to_stop = float(np.mean(tr["fn_sum_over_mg"][:i_stop + 1]))
    com_along = float((com1[:2] - com0[:2]) @ h)
    T = n * sim.dt
    return {
        "mu": mu, "v": v, "v_at_cut": v0, "floor_m": floor, "net_m": net,
        # the chassis origin (the judge's point), which swings with pitch
        "peak_along_m": float(along.max()), "final_along_m": float(along[-1]),
        "net_over_floor": net / floor, "peak_over_floor": float(along.max()) / floor,
        "settle_back_m": float(along.max() - along[-1]),
        "stop_found": stop_found, "t_stop_s": t_stop if stop_found else None,
        "v_com_at_cut": v_com0,
        "a_mean_over_mu_g": a_mean / (mu * g) if a_mean is not None else None,
        "a_peak10ms_over_mu_g": a_peak / (mu * g) if a_peak is not None else None,
        "pitch_deg": {"at_cut": math.degrees(s0["pitch"]), "min": min(tr["pitch_deg"]),
                      "max": max(tr["pitch_deg"]), "final": tr["pitch_deg"][-1]},
        "fn_sum_over_mg": {"min": min(tr["fn_sum_over_mg"]), "max": max(tr["fn_sum_over_mg"])},
        "wheel_ratio_max": max(ratios) if ratios else None,
        "worst_contact": worst_contact,
        "mu_contact_values": sorted(mu_seen),
        "non_wheel_contacts_max_fn": other_seen,
        "mass_kg": mass,
        # Newton on the whole rover over the 5 s: the contacts' horizontal
        # impulse against m v0 (it ends at rest), the vertical against m g T
        "com_along_m": com_along, "com_over_floor": com_along / floor,
        # the judge's question on the CoM: how far it went before it turned
        # back, and how hard it sprang back (the soft friction constraint)
        "com_peak_m": float(ca.max()), "com_peak_over_floor": float(ca.max()) / floor,
        "com_peak_t_s": float(t[int(ca.argmax())]),
        "com_rebound_m": float(ca.max() - ca[-1]),
        "com_v_min": float(cv.min()), "com_v_min_over_v0": float(cv.min()) / v0,
        "impulse_h_over_m_v0": float(-(impulse[:2] @ h) / (mass * v0)),
        "impulse_z_over_m_g_T": float(impulse[2] / (mass * g * T)),
        "fn_mean_to_stop_over_mg": fn_mean_to_stop,
        "fn_max_every_step_over_mg": fn_max_step / (mass * g),
        "cone_max_every_step": cone_max_step,
        # the stop's own friction bound with the normal force it had: v0 can
        # be shed no faster than mu * mean(F_n)/m over the stopping time
        "v0_over_mu_fn_t": (v0 / (mu * fn_mean_to_stop * g * t_stop)
                            if stop_found and t_stop > 0 else None),
        "trace": tr,
    }


def _commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true", help="one brake, to check the probe runs")
    ap.add_argument("--h0", default=str(RESULTS / "H0-default.json"))
    ap.add_argument("--out", default=str(PROBES / "h0-probe-default.json"))
    a = ap.parse_args(argv)
    h0 = json.loads(Path(a.h0).read_text())
    if h0.get("params_fingerprint") != C.params_fingerprint(P):
        raise SystemExit(f"{a.h0} was made under other parameters "
                         f"({h0.get('params_fingerprint')} != {C.params_fingerprint(P)})")
    cores = cores_by_pid({mu for (mu, _), _, _ in PICKS})
    picks = chosen(h0, a.smoke, cores)
    Sim = PR.load("mujoco")
    t0 = time.time()
    out = []
    for r in picks:
        core = cores.get(r["point_id"])
        mu, v = r["metrics"]["friction"], r["speed"]
        pt = dict(core, floor_friction=mu)
        run = PR.Run(Sim, PR.S.build("H0", P, pt, {"layout": "open"}), pt, "default", 0)
        try:
            res = probe(run, mu, v)
        finally:
            run.close()
        res.update(point_id=r["point_id"], core=core, compliance=core["compliance"], h0_stop_m=r["metrics"]["stop_m"],
                   h0_floor_m=r["metrics"]["floor_m"],
                   reproduces=abs(res["net_m"] - r["metrics"]["stop_m"]) < 1e-6)
        out.append(res)
        f = lambda x, fmt=".2f": "--" if x is None else format(x, fmt)  # noqa: E731
        print(f"{r['point_id']} mu {mu} v {v}: net/floor {res['net_over_floor']:.3f} "
              f"chassis peak/floor {res['peak_over_floor']:.3f} a/mu g {f(res['a_mean_over_mu_g'])} "
              f"(peak {f(res['a_peak10ms_over_mu_g'])}) wheel |Ft|/mu Fn max "
              f"{res['wheel_ratio_max']} mu_contact {res['mu_contact_values']} "
              f"Fn/mg {res['fn_sum_over_mg']} com/floor {res['com_over_floor']:.3f} "
              f"com peak/floor {res['com_peak_over_floor']:.3f} rebound "
              f"{res['com_rebound_m'] * 1e3:.2f} mm v_min/v0 {res['com_v_min_over_v0']:.3f} "
              f"J_h/mv0 {res['impulse_h_over_m_v0']:.3f} J_z/mgT {res['impulse_z_over_m_g_T']:.3f} other {res['non_wheel_contacts_max_fn']} "
              f"reproduces {res['reproduces']}", flush=True)
    doc = {"schema": "r1/h0-probe/1", "engine": "mujoco", "variant": "default",
           "commit_h0": h0.get("commit"), "commit": _commit(),
           "adapter_source": PR.adapter_hash(Sim), "adapter_source_h0": h0.get("adapter_source"),
           "params_fingerprint": C.params_fingerprint(P),
           "smoke": a.smoke, "trace_hz": TRACE_HZ, "wall_s": time.time() - t0,
           "notes": ["untimed: wall_s is bookkeeping",
                     "re-runs protocol._h0_runs' brake (settle, 2 s at v, cut, 5 s) traced",
                     "wheel |F_t| is the sum of its contacts' |F_t|: an upper bound"],
           "probes": out}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(doc, allow_nan=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
