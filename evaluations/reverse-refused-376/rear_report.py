# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/reverse-refused-376/rear_report.py -- 3.376.E's counts, from the
four arms `rear_corners.py run` wrote. `python rear_corners.py report <dir>
<out.json>` calls it. Counts and body-frame numbers only.
"""

import json
import math
import random
import statistics
from collections import Counter

ARMS = ("today", "recorded", "nomast", "wall")


def spread(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return {"n": len(xs), "min": xs[0], "p25": xs[len(xs) // 4], "median": xs[len(xs) // 2],
            "p75": xs[3 * len(xs) // 4], "max": xs[-1]}


def counts(xs):
    return dict(sorted(Counter(xs).items(), key=lambda kv: (-kv[1], str(kv[0]))))


def share(n, d):
    return round(n / d, 3) if d else None


def starts_of(rows):
    return [s for r in rows for s in r["starts"]]


def arm_summary(rows):
    per_run = [r["contact_starts"] for r in rows]
    return {"runs": len(rows), "starts_of_contact": sum(per_run),
            "runs_with_a_contact": sum(n > 0 for n in per_run), "per_run": per_run,
            "contact_steps": sum(r["contact_steps"] for r in rows),
            "least_gap_cm": min(r["min_gap_cm"] for r in rows),
            "found": sum(r["outcome"] == "found" for r in rows),
            "goals": sum(r["goals"] for r in rows),
            "goals_reached": sum(r["goals_reached"] for r in rows),
            "spins": sum(r["spins"] for r in rows), "spins_done": sum(r["spins_done"] for r in rows),
            "metres": round(sum(r["metres"] for r in rows), 1),
            "capped": sum(r["capped"] for r in rows),
            "track_drops": sum(sum(r["track_drops"].values()) for r in rows)}


def outline_left(rows):
    """Of a run set's starts, how many still touch with a smaller outline:
    `[starts, runs]` each."""
    def n(ok):
        return [sum(bool(ok(s)) for s in starts_of(rows)), sum(any(ok(s) for s in r["starts"]) for r in rows)]
    margins = sorted({0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0})
    return {"all": n(lambda s: True), "cad_plan_view": n(lambda s: s.get("touches_cad_outline")),
            "smaller_on_every_side_by_cm":
                {str(m): n(lambda s, m=m: s.get("touches_smaller_by_cm", 0.0) >= m) for m in margins}}


def part_1(arms, partly_hit):
    today, starts = arms["today"], starts_of(arms["today"])
    n = {a: sum(r["contact_starts"] for r in rows) for a, rows in arms.items()}
    verbs = sum(s["mover"].startswith("verb") for s in starts)
    smaller = sum(bool(s.get("touches_1cm_smaller")) for s in starts)
    return {
        "arms": {a: arm_summary(rows) for a, rows in arms.items()},
        "1_shadow_too_wide": n["recorded"] <= n["today"] / 2,
        "1_starts_in_a_bin_some_recorded_scan_missed":
            sum(int(round(s["bearing_deg"])) in partly_hit for s in starts),
        "1_bearing_deg": spread([abs(s["bearing_deg"]) for s in starts]),
        "2_not_the_mast": n["nomast"] > 5,
        "3_the_clock": n["wall"] <= n["today"] / 2,
        "4_outline": smaller < len(starts) / 2,
        "4_touch_with_the_outline_1cm_smaller": smaller,
        "4_added_afterwards_starts_and_runs_left": {a: outline_left(arms[a])
                                                    for a in ("today", "recorded")},
        "4_touch_with_the_pivot_2cm_ahead_behind":
            [sum(bool(s.get(f"touches_pivot_2cm_{w}")) for s in starts) for w in ("ahead", "behind")],
        "4_whole_turn_touches_with_the_pivot_2cm_ahead_behind":
            [sum(bool(s.get(f"whole_turn_touches_pivot_2cm_{w}")) for s in starts)
             for w in ("ahead", "behind")],
        "4_control_touch_with_the_outline_as_it_is": sum(bool(s.get("touches_itself")) for s in starts),
        "5_not_vetted": sum(s["turning"] and not s["vetted"] for s in starts),
        "6_nav2_stand_in": verbs < 10, "6_starts_by_the_brains_verbs": verbs,
        "starts": len(starts) if len(starts) == n["today"] else "MISMATCH",
        "runs": len(today)}


def rule_row(rule, rows):
    """One rule over `rows`: starts prevented, and what it does to the
    contact-free turns of 5 degrees or more."""
    starts = starts_of(rows)
    free = [t for r in rows for t in r["turns"] if t["kind"] == "contact-free" and t["deg"] >= 5.0]
    hit = [t["rules"][rule] for t in free if rule in t["rules"]]
    total = sum(t["deg"] for t in free)
    return {"prevented": sum(s.get("rules", {}).get(rule, False) for s in starts),
            "of_starts": len(starts),
            "runs_left_with_a_contact": sum(any(not s.get("rules", {}).get(rule, False)
                                                for s in r["starts"]) for r in rows),
            "contact_free_turns": len(free), "refused": sum(h["first"] for h in hit),
            "cut": sum(not h["first"] for h in hit),
            "right": sum(h["right"] for h in hit), "needless": sum(not h["right"] for h in hit),
            "was_opening": sum(h["opening"] for h in hit),
            "degrees_lost_share": share(sum(h["lost_deg"] for h in hit), total),
            "degrees_lost_needlessly_share": share(sum(h["lost_deg"] for h in hit if not h["right"]),
                                                   total)}


def by_mover(rows, rule):
    out = {}
    for t in (t for r in rows for t in r["turns"] if t["kind"] == "contact-free" and t["deg"] >= 5.0):
        o = out.setdefault(t["mover"], {"turns": 0, "stopped": 0, "needless": 0})
        o["turns"] += 1
        if rule in t["rules"]:
            o["stopped"] += 1
            o["needless"] += not t["rules"][rule]["right"]
    return out


def smaller_turns(rows, cap):
    starts = starts_of(rows)
    free = [t for r in rows for t in r["turns"] if t["kind"] == "contact-free" and t["deg"] >= 5.0]
    return {"put_off": sum(s.get("turned_deg", 0.0) > cap for s in starts), "of_starts": len(starts),
            "contact_free_turns_cut": sum(t["deg"] > cap + 1e-6 for t in free), "of_turns": len(free),
            "degrees_lost_share": share(sum(max(0.0, t["deg"] - cap) for t in free),
                                        sum(t["deg"] for t in free))}


def slower_turns(rows, slow_rad_s, corner_cm=math.hypot(12.65, 11.55)):
    """What `slow_rad_s` would cost: the time every turn took against the time
    it would take, and how fast the corner moves at each. The brain's verbs
    turn far faster in the simulator than nav2 asks, so they are apart."""
    starts, turns = starts_of(rows), [t for r in rows for t in r["turns"]]
    slow_deg_s = math.degrees(slow_rad_s)

    def one(verbs):
        ts = [t for t in turns if (t["mover"].startswith("verb") or t["mover"] == "line-up") == verbs]
        ss = [abs(s["turn_rad_s"]) for s in starts if s["mover"].startswith("verb") == verbs]
        return {"starts": len(ss), "turn_rad_s": spread(ss),
                "corner_cm_s": spread([round(w * corner_cm, 1) for w in ss]),
                "seconds_turning": round(sum(t["s"] for t in ts)),
                "seconds_turning_slow": round(sum(max(t["s"], t["deg"] / slow_deg_s) for t in ts))}
    return {"prevented": 0, "corner_cm_s_slow": round(slow_rad_s * corner_cm, 1),
            "nav2": one(False), "verbs": one(True),
            "simulated_seconds_all_runs": round(sum(r["sim_s"] for r in rows))}


def other_way(rows):
    starts = [s for s in starts_of(rows) if "other_way_clear" in s]
    ok = [s for s in starts if s["other_way_clear"]]
    return {"turns": len(starts), "clear_the_other_way": len(ok),
            "by_mover": {m: [sum(s["mover"] == m for s in ok), n]
                         for m, n in counts(s["mover"] for s in starts).items()},
            "extra_deg_when_clear": spread([round(s["other_way_deg"] - s["whole_turn_deg"], 1) for s in ok])}


def noise(a, b, f):
    """Paired by start: the total difference, its sign-flip p (two-sided,
    20,000 draws) and the total difference 40 starts find 80 % of the time."""
    d = [f(x) - f(y) for x, y in zip(a, b)]
    rng, s = random.Random(0), abs(sum(d))
    p = sum(abs(sum(x if rng.random() < 0.5 else -x for x in d)) >= s - 1e-9
            for _ in range(20000)) / 20000
    return {"difference": round(sum(d), 2), "p": round(p, 3),
            "detectable": round(2.8 * statistics.stdev(d) * math.sqrt(len(d)), 1)}


def report(folder):
    from sweep import RUNS
    from rear_corners import (CAPS_DEG, HERE, MN_KEYS, M_KEYS, N_KEYS, RULES, SLOW_RAD_S)
    arms = {a: json.loads((folder / f"{a}.json").read_text())["rows"] for a in ARMS}
    for a, arm_rows in arms.items():
        if [r["seed"] for r in arm_rows] != list(range(RUNS)):
            raise SystemExit(f"{a}.json: not starts 0 to {RUNS - 1}")
    rec = json.loads((HERE.parent / "lidar-self-box-3218" / "selfhits-20261126.json").read_text())
    whole = {int(k) for k, v in rec["under_30cm"].items() if v["n"] == rec["scans"]}
    partly = {b for b in range(-180, 181) if abs(b) >= 134} - whole - {180}
    rows = arms["today"]
    starts = starts_of(rows)
    turns = [t for r in rows for t in r["turns"]]
    part_2 = {
        "causes": counts(s["cause"] for s in starts),
        "causes_recorded_mast": counts(s["cause"] for s in starts_of(arms["recorded"])),
        "starts_by_mover": counts(s["mover"] for s in starts),
        "starts_at": counts(f"{'left' if s['left_cm'] > 0 else 'right'} rear corner"
                            if s["ahead_cm"] < -12 and abs(s["left_cm"]) > 11
                            else "elsewhere" for s in starts),
        "granted": counts(s.get("granted") for s in starts),
        "corner_gap_at_turn_start_cm": spread([s.get("corner_gap_at_turn_start_cm") for s in starts]),
        "outline_gap_at_turn_start_cm": spread([s.get("gap_at_turn_start_cm") for s in starts]),
        "turned_before_touching_deg": spread([s.get("turned_deg") for s in starts]),
        "seen_age_s": spread([s["seen_age_s"] for s in starts]),
        "seen_in_the_same_turn_only": sum(s["seen_age_s"] is not None
                                          and not s.get("seen_before_this_turn") for s in starts),
        "turns": counts(f"{t['kind']}" for t in turns),
        "contact_free_turns_5deg_whose_gap_went_under_1cm": sum(
            t["kind"] == "contact-free" and t["deg"] >= 5 and t["min_gap_cm"] < 1.0 for t in turns),
        "rules": {k: rule_row(k, rows) for k in RULES},
        "rules_recorded_mast": {k: rule_row(k, arms["recorded"]) for k in M_KEYS + N_KEYS + MN_KEYS},
        "M_60s_by_mover": by_mover(rows, "M_60s"),
        "smaller_turn_deg": {str(c): smaller_turns(rows, c) for c in CAPS_DEG},
        "slower_turn": slower_turns(rows, SLOW_RAD_S),
        "other_way": other_way(rows),
        "noise_wall_against_today": {
            "starts_of_contact": noise(arms["wall"], rows, lambda r: r["contact_starts"]),
            "runs_with_a_contact": noise(arms["wall"], rows, lambda r: r["contact_starts"] > 0),
            "goals_reached": noise(arms["wall"], rows, lambda r: r["goals_reached"]),
            "metres": noise(arms["wall"], rows, lambda r: r["metres"])},
        "nomast_against_today": {
            "starts_of_contact": noise(arms["nomast"], rows, lambda r: r["contact_starts"]),
            "runs_with_a_contact": noise(arms["nomast"], rows, lambda r: r["contact_starts"] > 0),
            "goals_reached": noise(arms["nomast"], rows, lambda r: r["goals_reached"]),
            "metres": noise(arms["nomast"], rows, lambda r: r["metres"])},
        "starts": [{k: v for k, v in s.items() if k != "rules"} | {"seed": r["seed"]}
                   for r in rows for s in r["starts"]],
    }
    return {"section": "3.376.E",
            "what": "simulator, 40 explore finds on complex_house per arm, today's code; a "
                    "diagnosis, nothing in robot/ changed",
            "part_1": part_1(arms, partly),
            "part_2_counted_beside_the_same_runs_not_judged": part_2}
