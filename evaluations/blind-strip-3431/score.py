"""3.431's scorer: the counted runs in `counted/` against Criteria 1-9 and
amendments 1 and 2, as the section words them. Prints one line a bar row and
a verdict (met / FAILED); writes `counted/score.json`.

    python evaluations/blind-strip-3431/score.py

A row's members are fixed by start index from the OFF run on the same
starts (amendment 1), never by the ON run's own flags.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
C = HERE / "counted"
DEV = HERE / "repro-dev"
STOPS, SPEEDS = (5, 20), (25, 50)
LINE_PLUS = {5: 8.0, 20: 23.0}                 # amendment 2: the line + 3 cm


def load(name):
    p = C / name
    return json.loads(p.read_text()) if p.exists() else None


def asked_turn(r):
    return sum(a for v, a in r["plan"] if v in ("LEFT", "RIGHT"))


def turn_done(r):
    return r["plan_done"] and abs(r["turned"] - asked_turn(r)) <= 2.0


out, verdicts = [], []


def row(bar, what, ok, detail):
    verdict = "met" if ok else "FAILED"
    if ok is None:
        verdict = "reported"
    verdicts.append({"bar": bar, "row": what, "verdict": verdict, "detail": detail})
    out.append(f"{bar:4s} {what:44s} {verdict:8s} {detail}")


def cp(R):
    return sum(r["contact"] for r in R), sum(bool(r["pushed"]) for r in R)


def bars_1_2():
    names = [(m, k, sp, "") for m in STOPS for sp in SPEEDS for k in ("approach", "pivot")]
    names += [(20, k, 25, f"-enc{e}") for e in ("1.05", "0.95") for k in ("approach", "pivot")]
    for m, k, sp, enc in names:
        off, on = load(f"OFF-{m}-{k}-s{sp}{enc}.json"), load(f"ON-{m}-{k}-s{sp}{enc}.json")
        if off is None or on is None:
            row("1", f"{k} {m} s{sp}{enc}", False, "missing")
            continue
        idx = [i for i, r in enumerate(off) if r["seen_before_contact"]]
        R = [on[i] for i in idx]
        c, p = cp(R)
        oc, op = cp([off[i] for i in idx])
        row("1", f"{k} {m} s{sp}{enc} (seen {len(idx)})", c == 0 and p == 0,
            f"ON contact {c} pushed {p}; OFF {oc} / {op}")
        if k == "approach":
            n = sum(r["G_end"] <= 6.0 for r in R)
            row("2", f"{k} {m} s{sp}{enc}", n >= 0.9 * len(R),
                f"G_end <= 6 cm in {n}/{len(R)}")
        else:
            n, no = sum(turn_done(r) for r in R), sum(turn_done(off[i]) for i in idx)
            row("2b", f"{k} {m} s{sp}{enc}", n >= 55, f"carried out {n}/{len(R)}; OFF {no}")


def bar_3():
    keys_skip = {"arm"}
    for m in STOPS:
        for sp in SPEEDS:
            for k in ("approach", "pivot", "pivot-unseen", "blind-ahead"):
                new = load(f"seed0-OFF-{m}-{k}-s{sp}.json")
                p = DEV / f"dev-{m}-{k}-s{sp}.json"
                if new is None or not p.exists():
                    row("3", f"{k} {m} s{sp}", False, "missing")
                    continue
                old = json.loads(p.read_text())
                diff = sum(any(o.get(f) != n.get(f) for f in o if f not in keys_skip)
                           for o, n in zip(old, new)) + abs(len(old) - len(new))
                row("3", f"{k} {m} s{sp}", diff == 0, f"{diff} of {len(old)} runs differ")


def bar_4():
    for m in STOPS:
        for sp in SPEEDS:
            for k in ("pivot-unseen", "blind-ahead"):
                off, on = load(f"OFF-{m}-{k}-s{sp}.json"), load(f"ON-{m}-{k}-s{sp}.json")
                if off is None or on is None:
                    row("4", f"{k} {m} s{sp}", False, "missing")
                    continue
                for seen in (False, True):
                    idx = [i for i, r in enumerate(off) if r["seen"] == seen]
                    oc, op = cp([off[i] for i in idx])
                    c, p = cp([on[i] for i in idx])
                    row("4", f"{k} {m} s{sp} seen={seen} ({len(idx)})",
                        c <= oc and p <= op, f"ON {c} / {p} against OFF {oc} / {op}")


def bar_10():
    for m in STOPS:
        off, on = load(f"OFF-{m}-approach-wheels-s25.json"), load(f"ON-{m}-approach-wheels-s25.json")
        if off is not None and on is not None:
            idx = [i for i, r in enumerate(off) if r["seen_before_contact"]]
            R = [on[i] for i in idx]
            c, p = cp(R)
            n = sum(r["G_end"] <= LINE_PLUS[m] for r in R)
            row("10", f"approach-wheels {m} (seen {len(idx)})", c == 0 and p == 0,
                f"ON contact {c} pushed {p}; OFF {cp([off[i] for i in idx])}")
            row("10", f"approach-wheels {m} progress", n >= 0.9 * len(R),
                f"G_end <= {LINE_PLUS[m]:.0f} cm in {n}/{len(R)}")
        off, on = load(f"OFF-{m}-pivot-wheels-s25.json"), load(f"ON-{m}-pivot-wheels-s25.json")
        if off is not None and on is not None:
            idx = [i for i, r in enumerate(off) if r["seen_before_contact"]]
            R = [on[i] for i in idx]
            c, p = cp(R)
            n, no = sum(turn_done(r) for r in R), sum(turn_done(off[i]) for i in idx)
            row("10", f"pivot-wheels {m} (seen {len(idx)})", c == 0 and p == 0,
                f"ON contact {c} pushed {p}; OFF {cp([off[i] for i in idx])}")
            row("10", f"pivot-wheels {m} progress", n >= 55, f"carried out {n}/{len(R)}; OFF {no}")


def bar_11_14():
    for m in STOPS:
        off, on = load(f"OFF-{m}-reverse-s25.json"), load(f"ON-{m}-reverse-s25.json")
        if off is not None and on is not None:
            c, p = cp(on)
            n = sum(r["G_end"] <= 6.0 for r in on)
            row("11", f"reverse {m}", c == 0 and p == 0 and n >= 0.9 * len(on),
                f"ON contact {c} pushed {p}, G_end <= 6 cm in {n}/{len(on)}; OFF {cp(off)}")
        for kind, bar in (("removed", "14"), ("removed-behind", "M40b")):
            off, on = load(f"OFF-{m}-{kind}-s25.json"), load(f"ON-{m}-{kind}-s25.json")
            if off is None or on is None:
                continue
            n, no = sum(r["after_travel"] >= 30.0 for r in on), sum(r["after_travel"] >= 30.0 for r in off)
            detail = f"drove on >= 30 cm in {n}/{len(on)}; OFF {no}; ON contact/pushed {cp(on)}"
            if kind == "removed-behind":
                b = sorted(r["behind_cm"] for r in on if r.get("behind_cm") is not None)
                detail += f"; box behind {b[0]:.1f}-{b[-1]:.1f} cm" if b else "; no box placed"
            row(bar, f"{kind} {m}", (n >= 55) if bar == "14" else None, detail)


def missions():
    res = {}
    for arm in "CQPW":
        for st in ("OFF", "ON"):
            res[(st, arm, "survey")] = load(f"missions-{st}-{arm}-survey.json")
    for st in ("OFF", "ON"):
        res[(st, "C", "find")] = load(f"missions-{st}-C-find.json")
    true_over = 0
    for arm in "CQPW":
        off, on = res[("OFF", arm, "survey")], res[("ON", arm, "survey")]
        if off is None or on is None:
            row("5", f"survey {arm}", False, "missing")
            continue
        so, sn = off["summary"], on["summary"]
        bar5 = "12" if arm == "W" else "5"
        if arm != "W":
            true_over += sn["decided_true"]
        row(bar5, f"survey {arm}: binds with nothing there", None if arm == "W" else sn["decided_false"] == 0,
            f"{sn['decided_false']} (true {sn['decided_true']}, decided {sn['decided']}, binds {sn['binds']})")
        row("6" if arm != "W" else "12", f"survey {arm}: coverage median",
            None if arm == "W" else sn["coverage_median"] >= so["coverage_median"] - 0.02,
            f"ON {sn['coverage_median']} OFF {so['coverage_median']}")
        if arm != "W":
            row("7", f"survey {arm}: contacts low / other",
                sn["low_contacts"] <= so["low_contacts"] and sn["other_contacts"] <= so["other_contacts"],
                f"ON {sn['low_contacts']} / {sn['other_contacts']}; OFF {so['low_contacts']} / {so['other_contacts']}")
        row("13", f"survey {arm}: record", None,
            f"controllers {sn['controllers']} sharing {sn['sharing']}; left out ON {sn['left_out']} OFF {so['left_out']}")
        row("M40a", f"survey {arm}: outcomes", None, f"ON {sn['outcomes']}; OFF {so['outcomes']}")
    if all(res[("OFF" if i == 0 else "ON", a, "survey")] is not None for a in "CQP" for i in (0, 1)):
        row("5", "survey C+Q+P: true binds", true_over > 0, f"{true_over}")
    off, on = res[("OFF", "C", "find")], res[("ON", "C", "find")]
    if off is not None and on is not None:
        so, sn = off["summary"], on["summary"]
        fo, fn = so["outcomes"].get("found", 0), sn["outcomes"].get("found", 0)
        row("8", "find C: found", fn >= fo - 2, f"ON {fn} OFF {fo} of {sn['missions']}")
        row("M40a", "find C: outcomes", None, f"ON {sn['outcomes']}; OFF {so['outcomes']}")
        row("13", "find C: record", None,
            f"binds {sn['binds']} decided {sn['decided']} true {sn['decided_true']} false {sn['decided_false']}")


def main():
    bars_1_2()
    bar_3()
    bar_4()
    bar_10()
    bar_11_14()
    missions()
    print("\n".join(out))
    (C / "score.json").write_text(json.dumps(verdicts, indent=1) + "\n")
    return 0 if all(v["verdict"] != "FAILED" for v in verdicts) else 1


if __name__ == "__main__":
    sys.exit(main())
