# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Amendment 13's sizing (3.338, 'Amendments to 3.332'): the reduced R1
scene sweep (tiers A-D) and its R2 deferrals D1-D5, in runs and core-hours
at MuJoCo's RTF (0.2 with sensors on, 6.4 physics only).

    python evaluations/engine-reeval-3332/R1/amendment13_cost.py

A cost model, not a run: per run, phase 1, phase 2 forward and reverse are
settle (1 s) + protocol._duration; a pivot adds 1.37 s for the 90-degree
turn; phase 3 is 4 s; H11's drive is 31 s. It reproduces the 2026-12-05
full-protocol table within 1 % (H3 within 4 %). H5 and H6 take that table's
deformable factors (x1.4 and x1.43). `--original` prints the frozen protocol's
sizing as the harness ran it before 3.338.F (H4's 45- and 90-degree pens dropped);
`--own-rtf` adds each engine's own measured untimed RTF (2026-12-05, one
core, nominal all6 point, H1 at 0.2 m/s and G; the slower of the two is
used): MuJoCo 0.186 sensors / 6.23 physics; Drake point contact 0.184 /
2.60; Drake hydroelastic 0.143 / 0.49; Genesis 1.2 physics from its R1I
smoke, its sensors-on RTF not measured (MuJoCo's 0.186, an estimate).
The rule is the same at every RTF; a slower engine takes longer.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "harness"))
import common as C  # noqa: E402
import protocol as PR  # noqa: E402
import scenes as S  # noqa: E402

P = PR.P
R = PR.RUNS
PIV = 1.37                       # the pivot's 90 degrees at rim_speed 0.1 m/s
RTF_SENSORS, RTF_PHYSICS = 0.2, 6.4
DEFORM = {"H5": 1.4, "H6": 1.43}  # the 12-05 table's ~60 / ~40 against this model's 43 / 28
SP = R["speeds"]
AN = R["angles_deg"]
JSP = [0.1, 0.2, 0.3]            # tier B's speeds for a J that names none
P1SEEDS = 2                      # tier D's seeds
SUBSET, ANCHORS = 16, 3
SCENES = ["H0", "H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8", "H9", "H10", "H11"]
FWD = {"fwd"}
PT0 = C.nominal_point(P)


def dur(n, case, v):
    return PR._duration(S.build(n, P, PT0, case), v)


def ncond(n, case, design):
    axes = []
    if n == "H1" and case.get("top") == "carpet":
        axes = ["carpet_friction"]
    if n == "H2":
        axes = ["carpet_friction"]
    if n == "H3" and case.get("kind") == "board":
        axes = ["board_mass", "board_friction"] + (["carpet_friction"] if case["floor"] == "carpet" else [])
    d = len(axes)
    return {"all": 3 ** d, "cover": (2 ** d + 1) if d > 1 else 3 ** d, "centre": 1}[design]


def cases(n, fixed_h4=True):
    """The scene's cases; H4's pens at 45 and 90 degrees included (the
    harness fix amendment 13 requires), unless fixed_h4 is False."""
    if n == "H4" and fixed_h4:
        return S.cases(n, P)
    an = PR.PLAN[n].get("angles", AN)
    return [c for c in S.cases(n, P) if not ("angle_deg" in c and c["angle_deg"] not in an)]


def sp(n):
    return PR.PLAN[n].get("speeds", SP)


def ang(n, c):
    return [0.0] if "angle_deg" in c else PR.PLAN[n].get("angles", AN)


def se(n):
    return PR.PLAN[n].get("seeds", P["grid"]["seeds"])


def cost(items):
    """(scene, case, n conditions, speeds, angles, seeds, kinds) per point ->
    (runs, phase-1 sim-s, phase-2/3 sim-s). kinds: p1, fwd (+ phase 3), piv, rev."""
    runs = p1 = p23 = 0
    for n, case, nc, sps, ans, seeds, kinds in items:
        for v in sps:
            for _a in ans:
                d = dur(n, case, v)
                k = nc * seeds
                f = DEFORM.get(n, 1.0)
                if n == "H11":
                    runs += k
                    p23 += k * 31.0
                    continue
                if "p1" in kinds:
                    runs += k
                    p1 += k * (1 + d) * f
                if "fwd" in kinds:
                    runs += 2 * k
                    p23 += k * (1 + d + 4) * f
                if "piv" in kinds:
                    runs += k
                    p23 += k * (1 + d + PIV) * f
                if "rev" in kinds:
                    runs += k
                    p23 += k * (1 + d) * f
    return runs, p1, p23


def core_h(p1, p23, rtf=None):
    sens, phys = rtf or (RTF_SENSORS, RTF_PHYSICS)
    return (p1 / sens + p23 / phys) / 3600


def ch(items):
    return core_h(*cost(items)[1:])


# -- the tiers ------------------------------------------------------------------
def tier_a(n):          # every point of Pi
    if n == "H8":
        return [(n, {"kind": "star"}, 1, [0.2], [0.0], 5, FWD)]
    if n == "H9":
        return [(n, {"kind": "drop"}, 1, sp(n), [0.0], 5, FWD)]
    if n == "H11":
        return [(n, {"kind": "house"}, 1, sp(n), [0.0], 1, FWD)]
    return []


def tier_b(n):          # the J cases at S
    if n == "H1":
        return [(n, {"kind": "step", "height": 0.012, "top": "hardwood", "angle_deg": 0.0}, 1, SP, [0.0], 5, FWD),
                (n, {"kind": "step", "height": 0.006, "top": "carpet", "angle_deg": 0.0}, 3, [0.2], [0.0], 5, FWD)]
    if n == "H2":
        return [(n, c, 3, [0.1], [0.0], 5, FWD) for c in cases(n) if c["kind"] != "cushion"]
    if n == "H3":
        return [(n, {"kind": "board", "floor": "carpet", "tilt": "level"}, 9, JSP, AN, 5, FWD),
                (n, {"kind": "board", "floor": "hardwood", "tilt": "overhang"}, 5, JSP, AN, 5, FWD),
                (n, {"kind": "shoes"}, 1, JSP, AN, 5, FWD)]
    if n == "H8":
        return [(n, {"kind": "legs"}, 1, JSP, [0.0], 5, FWD)]
    if n in ("H5", "H6", "H10"):
        return [(n, c, 1, sp(n), [0.0], se(n), FWD) for c in cases(n)]
    return []


def tier_c(n):          # the full protocol at the anchors, conditions at centre
    if n in ("H0", "H11"):
        return []
    return [(n, c, 1, sp(n), ang(n, c), se(n), {"fwd", "piv", "rev"}) for c in cases(n)]


def tier_d(n):          # phase 1 at the anchors
    if n in ("H0", "H11"):
        return []
    v = [0.2] if 0.2 in sp(n) else sp(n)[:1]
    return [(n, c, 1, v, [0.0], P1SEEDS, {"p1"}) for c in cases(n) if c.get("angle_deg", 0.0) == 0.0]


def h0(npts):           # H0 unchanged: 12 brakes + 1 park a point; the 12-05 table's sim-s
    return 13 * npts, 0.0, (19154 / 122) * npts


def sweep(label, npts, subset=SUBSET, anchors=ANCHORS):
    subset, anchors = min(subset, npts), min(anchors, npts)
    print(f"\n{label}: |Pi| {npts}, S {subset}, S1 {anchors}")
    print(f"{'scene':5s} {'runs':>7s} {'p1 sim-s':>9s} {'p2-3 sim-s':>11s} {'core-h':>7s}")
    tot = [0, 0.0, 0.0]
    for n in SCENES:
        r = list(h0(npts)) if n == "H0" else [0, 0.0, 0.0]
        for tier, m in ((tier_a, npts), (tier_b, subset), (tier_c, anchors), (tier_d, anchors)):
            x = cost(tier(n))
            r = [r[i] + m * x[i] for i in range(3)]
        tot = [tot[i] + r[i] for i in range(3)]
        print(f"{n:5s} {r[0]:7.0f} {r[1]:9.0f} {r[2]:11.0f} {core_h(r[1], r[2]):7.2f}")
    print(f"total {tot[0]:7.0f} {tot[1]:9.0f} {tot[2]:11.0f} {core_h(tot[1], tot[2]):7.2f}"
          f"   ({core_h(tot[1], tot[2]) / 4:.1f} h on 4 cores)")
    return core_h(tot[1], tot[2])


def deferrals(npts, subset=SUBSET, anchors=ANCHORS):
    """D1-D5 at |Pi| = npts: what R2 must run to complete what R1 leaves out."""
    full_j = {
        "H1 edge12": [("H1", {"kind": "step", "height": 0.012, "top": "hardwood", "angle_deg": 0.0}, 1, SP, [0.0], 5, FWD)],
        "H1 carpet pitch": [("H1", {"kind": "step", "height": 0.006, "top": "carpet", "angle_deg": 0.0}, 3, [0.2], [0.0], 5, FWD)],
        "H2": [("H2", c, 3, [0.1], [0.0], 5, FWD) for c in cases("H2") if c["kind"] != "cushion"],
        "H3 board": [("H3", {"kind": "board", "floor": "carpet", "tilt": "level"}, 27, SP, AN, 5, FWD)],
        "H3 overhang": [("H3", {"kind": "board", "floor": "hardwood", "tilt": "overhang"}, 9, SP, AN, 5, FWD)],
        "H3 shoes": [("H3", {"kind": "shoes"}, 1, SP, AN, 5, FWD)],
        "H8 legs": [("H8", {"kind": "legs"}, 1, SP, [0.0], 5, FWD)],
    }
    in_b = {
        "H1 edge12": full_j["H1 edge12"], "H1 carpet pitch": full_j["H1 carpet pitch"], "H2": full_j["H2"],
        "H3 board": [("H3", {"kind": "board", "floor": "carpet", "tilt": "level"}, 9, JSP, AN, 5, FWD)],
        "H3 overhang": [("H3", {"kind": "board", "floor": "hardwood", "tilt": "overhang"}, 5, JSP, AN, 5, FWD)],
        "H3 shoes": [("H3", {"kind": "shoes"}, 1, JSP, AN, 5, FWD)],
        "H8 legs": [("H8", {"kind": "legs"}, 1, JSP, [0.0], 5, FWD)],
    }
    print(f"\nDeferrals to 3.332.R2 at |Pi| {npts} (core-h, each only if needed):")
    d1 = 0.0
    for k in full_j:
        d = ch(full_j[k]) * npts - ch(in_b[k]) * subset
        d1 += d
        print(f"  D1 {k:16s} {d:7.1f}")
    print(f"  D1 all J unmet    {d1:7.1f}")
    rep = sum(ch([(n, c, 1, sp(n), [0.0], se(n), FWD) for c in cases(n)]) for n in ("H5", "H6", "H10"))
    print(f"  D2 H5/H6/H10 J at Pi minus S {rep * (npts - subset):7.1f} (H12 and E3 ride on every run)")
    full = lambda n, kinds: [(n, c, ncond(n, c, "all"), sp(n), ang(n, c), se(n), kinds) for c in cases(n)]  # noqa: E731
    inner = [n for n in SCENES if n not in ("H0", "H11")]
    p23 = sum(ch(full(n, {"fwd", "piv", "rev"})) for n in inner) * npts
    done = sum(ch(tier_a(n)) * npts + ch(tier_b(n)) * subset + ch(tier_c(n)) * anchors for n in inner)
    print(f"  D3 the rest of phases 2-3 {p23 - done - d1 - rep * (npts - subset):7.1f}")
    p1 = sum(ch(full(n, {"p1"})) for n in inner) * npts - sum(ch(tier_d(n)) for n in inner) * anchors
    print(f"  D4 the rest of phase 1    {p1:7.1f}")
    # t_hold: per height and point about 200 sim-s (10 coarse + ~10 fine speeds), 4 heights
    print(f"  D5 t_hold beyond S        {(npts - subset) * 4 * 200 / RTF_PHYSICS / 3600:7.1f}")


def original(npts=122):
    print(f"\nThe frozen protocol at |Pi| {npts} (H4's pens as the harness ran them before "
          "3.338.F: 45 and 90 degrees dropped)")
    tot = 0.0
    for n in SCENES[1:]:
        it = [(n, c, ncond(n, c, "all"), sp(n), ang(n, c), se(n),
               FWD if n == "H11" else {"p1", "fwd", "piv", "rev"}) for c in cases(n, fixed_h4=False)]
        r = cost(it)
        tot += core_h(r[1], r[2]) * npts
        print(f"{n:5s} runs {r[0] * npts:8d}  p1 {r[1] * npts:10.0f}  p2-3 {r[2] * npts:11.0f}  "
              f"core-h {core_h(r[1], r[2]) * npts:7.0f}")
    print(f"total core-h (H0 aside) {tot:.0f}")


# Each engine's own measured untimed RTF (sensors on, physics only), 2026-12-05.
# The slower of H1 (0.2 m/s) and G, one core, nominal all6 point.
OWN = [
    ("MuJoCo", 122, 3, (min(0.212, 0.186), min(6.43, 6.23))),
    ("Drake default (point)", 174, 3, (min(0.187, 0.184), min(2.60, 2.85))),
    ("Drake hydroelastic", 54, 2, (min(0.143, 0.156), min(0.61, 0.49))),
    ("Genesis (Pi pending; at 122)", 122, 3, (0.186, 1.2)),   # sensors: an estimate
]


def totals(npts, subset=SUBSET, anchors=ANCHORS):
    subset, anchors = min(subset, npts), min(anchors, npts)
    tot = list(h0(npts))
    for n in SCENES:
        for tier, m in ((tier_a, npts), (tier_b, subset), (tier_c, anchors), (tier_d, anchors)):
            x = cost(tier(n))
            tot = [tot[i] + m * x[i] for i in range(3)]
    return tot


def own_rtf():
    print("\nAt each engine's own RTF (the same run set; core-h, wall-h on 4 cores):")
    print(f"{'engine and variant':30s} {'RTF s/p':>11s} {'MuJoCo-RTF':>11s} {'own core-h':>11s} {'wall-h':>7s}")
    for label, npts, anchors, rtf in OWN:
        _, p1, p23 = totals(npts, anchors=anchors)
        base, own_ch = core_h(p1, p23), core_h(p1, p23, rtf)
        print(f"{label:30s} {rtf[0]:5.3f}/{rtf[1]:4.2f} {base:11.1f} {own_ch:11.1f} {own_ch / 4:7.1f}")


def main(argv: list[str]) -> None:
    if "--original" in argv:
        original()
    sweep("MuJoCo", 122)
    a = sweep("Drake default", 174)
    b = sweep("Drake hydroelastic (rigid only)", 54, anchors=2)
    print(f"\nDrake, both variants: {a + b:.1f} core-h")
    deferrals(122)
    if "--own-rtf" in argv:
        own_rtf()


if __name__ == "__main__":
    main(sys.argv[1:])
