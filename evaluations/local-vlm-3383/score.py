# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/local-vlm-3383/score.py

3.383: the scorer. numpy only; reads answer files, never a model.

    PY=/home/anshu/vision-picar/.venv/bin/python
    $PY evaluations/local-vlm-3383/score.py pin            # once (3.383.A); refuses to overwrite
    $PY evaluations/local-vlm-3383/score.py verify
    $PY evaluations/local-vlm-3383/score.py ve-d           # VE's own D row, for reference
    $PY evaluations/local-vlm-3383/score.py d  NAME FORM [FORM ...] [--unscored]
    $PY evaluations/local-vlm-3383/score.py t  NAME
    $PY evaluations/local-vlm-3383/score.py s1 NAME

`d` chooses the gate per form and the form (3.383 Method), freezes the
choice in `choices/NAME.json`, and judges C1. `t` judges C2 against VE on T
with the label check's overrides applied to every model alike. `s1` judges
C3. Results go to `results/`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import harness3383 as H     # noqa: E402

ANSWERS = H.HERE / "answers"
RESULTS = H.HERE / "results"


def answers(name: str, form: str, set_: str) -> dict:
    return H.load_answers(ANSWERS / f"{name}.{form}.{set_}.jsonl")


def lookalikes() -> set:
    """3.58's 34: frames of D Opus 4.5 called visible that the labels say
    are not (`identity_eval.confabulations`)."""
    from control.identity_eval import cloud_records, confabulations
    from control.perception_eval import load_corpus
    return confabulations(cloud_records(load_corpus(H.RECORDINGS, only=H.D_WALKS)))


def _write(name: str, doc: dict) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    p = RESULTS / name
    p.write_text(json.dumps(doc, indent=1, default=float) + "\n")
    return p


def cmd_pin(a) -> int:
    if H.PINS.exists() and not a.force:
        print(f"{H.PINS} exists; the sets are pinned")
        return 1
    sets = H.all_sets()
    doc = {k: H.pin(v) for k, v in sets.items()}
    H.PINS.write_text(json.dumps(doc, indent=0, sort_keys=True) + "\n")
    for k, v in doc.items():
        print(f"{k}: {v['frames']} frames, {v['visible']} in view, {v['walks']} walks, "
              f"sha256 {v['sha256']}")
    return 0


def cmd_verify(a) -> int:
    problems = H.verify(H.all_sets(), json.loads(H.PINS.read_text()))
    print("\n".join(problems) or "D, T and S1 match pins.json")
    return 1 if problems else 0


def _d_row(frames, ans, gate, confab) -> dict:
    c = H.confusion(frames, ans, gate)
    c["lookalikes_yes"] = sum(1 for k in confab if H.says_yes(ans.get(k), gate))
    c["lookalikes"] = len(confab)
    return c


def cmd_ve_d(a) -> int:
    frames = H.checked_sets()["D"]
    row = _d_row(frames, H.load_ve_d(), H.VE_GATE, lookalikes())
    print(json.dumps(row, indent=1))
    return 0


def cmd_d(a) -> int:
    frames = H.checked_sets()["D"]
    confab = lookalikes()
    per = {}
    for form in a.forms:
        ans = answers(a.name, form, "D")
        d_sha = H.file_sha256(ANSWERS / f"{a.name}.{form}.D.jsonl")
        gaps = H.coverage(frames, ans)
        if gaps:
            print(f"{form}: {len(gaps)} D frames unanswered, e.g. {gaps[:3]}")
            return 2
        ch = H.choose_gate(frames, ans, scored=not a.unscored)
        ch.update(_d_row(frames, ans, ch["gate"], confab))
        ch["at_0.5"] = _d_row(frames, ans, 0.5, confab)
        ch["d_sha256"] = d_sha
        per[form] = ch
    form = H.choose_form(per, list(a.forms))
    choice = {"name": a.name, "form": form, "gate": per[form]["gate"],
              "d_sha256": per[form]["d_sha256"],
              "scored": not a.unscored, "per_form": per, "c1": H.c1(per[form]),
              "rule": "3.383 Method: lowest gate with D precision >= 95% (amendment 1 if none); "
                      "the form with more recall there"}
    if a.dry_run:
        print(json.dumps(choice, indent=1, default=float))
        return 0
    p = H.freeze_choice(a.name, choice)
    for f, c in per.items():
        mark = " <- frozen" if f == form else ""
        print(f"{a.name} {f}: gate {c['gate']:.4g} reached95={c['reached']} "
              f"precision {H._pct(c['precision'])} ({c['tp']}/{c['tp'] + c['fp']}) "
              f"recall {H._pct(c['recall'])} ({c['tp']}/{c['visible']}) "
              f"look-alikes {c['lookalikes_yes']}/{c['lookalikes']} noparse {c['noparse']}{mark}")
    print(f"C1 {'MET' if choice['c1']['met'] else 'FAILED: ' + '; '.join(choice['c1']['fails'])}"
          f"  ({p.name})")
    return 0


def frozen_for_t(name: str, base: str):
    """`(choice, problem)`: the frozen choice `name`'s T answers are scored
    at, or why not. The candidate and a `--ve` row pass the same checks."""
    choice = H.load_choice(base)
    if choice is None:
        return None, f"no frozen D choice for {base}"
    if H.file_sha256(ANSWERS / f"{base}.{choice['form']}.D.jsonl") != choice.get("d_sha256"):
        return None, f"{base}: D's answers changed since the choice was frozen"
    tcfg = ANSWERS / f"{name}.{choice['form']}.T.config.json"
    asked_at = json.loads(tcfg.read_text()).get("choice") if tcfg.exists() else None
    if (asked_at or name) != base:
        return None, f"{name}'s T answers were asked at {asked_at or name}'s gate, not {base}'s"
    return choice, None


def cmd_t(a) -> int:
    base = a.choice or a.name
    choice, problem = frozen_for_t(a.name, base)
    if problem:
        print(problem)
        return 2
    frames = H.checked_sets()["T"]
    overrides = H.load_overrides()
    frames, flips = H.apply_overrides(frames, overrides)
    # VE: its earlier T record by default; amendment 4 adds VE asked through
    # this harness (`--ve ve.edge.board`) and VE's model under llama.cpp
    # (`--ve ve.q4km.llamacpp.board`, a reference), each at its frozen gate.
    ve_gate, ve_tag = H.VE_GATE, ""
    if a.ve:
        vch, problem = frozen_for_t(a.ve, a.ve)
        if problem:
            print(problem)
            return 2
        ve, ve_gate, ve_tag = answers(a.ve, vch["form"], "T"), vch["gate"], f".vs-{a.ve}"
        vgaps = H.coverage(frames, ve)
        if vgaps:
            print(f"{len(vgaps)} T frames unanswered by {a.ve}, e.g. {vgaps[:3]}")
            return 2
    else:
        ve = H.load_ve_t()
    cand = answers(a.name, choice["form"], "T")
    gaps = H.coverage(frames, cand)
    if gaps:
        print(f"{len(gaps)} T frames unanswered, e.g. {gaps[:3]}")
        return 2
    from label_check import answered
    todo = H.unchecked(frames, ve, cand, choice["gate"], answered(), ve_gate)
    if todo and not a.provisional:
        how = ("label_check.py build cannot queue them: it compares with VE's deployed record at "
               "the row's own choice" if a.ve or a.choice
               else f"label_check.py build {a.name}; serve")
        print(f"{len(todo)} of {a.name}'s disagreements with VE wait on the label check "
              f"({how}). --provisional to score anyway.")
        return 2
    cmp = H.compare(frames, ve, cand, choice["gate"], ve_gate)
    verdict = H.c2(cmp)
    seen = {H.obj(f.target) for f in H.checked_sets()["D"]}
    split = {}
    for part, keep in (("objects_seen_in_D", lambda f: H.obj(f.target) in seen),
                       ("objects_not_in_D", lambda f: H.obj(f.target) not in seen)):
        sub = [f for f in frames if keep(f)]
        split[part] = H.compare(sub, ve, cand, choice["gate"], ve_gate) if sub else None
    fired = {r["key"] for r in H.iter_jsonl(H.PERCEPTION_T) if r["status"] == "detected"}
    sub = [f for f in frames if f.key in fired]
    doc = {"name": a.name, "choice": a.choice or a.name, "form": choice["form"], "gate": choice["gate"],
           "provisional": bool(todo), "unchecked": len(todo),
           "label_check": {"answered": len(overrides), "flips": len(flips), "flipped": flips},
           "c2": verdict, "compare": cmp, "reported": {
               **split,
               "perception_fired": H.compare(sub, ve, cand, choice["gate"], ve_gate) if sub else None,
               "all_at_0.5": H.compare(frames, ve, cand, 0.5, 0.5)},
           "ve": a.ve or "record (3.92's live /identity rows)", "ve_gate": ve_gate}
    p = _write(f"{a.name}.T{ve_tag}{'.provisional' if todo else ''}.json", doc)
    ci = cmp["ci"]
    for who, n in ((a.name, cmp["noparse_c"]), (a.ve or "VE", cmp["noparse_ve"])):
        if n:
            print(f"WARNING: {n} of {cmp['frames']} of {who}'s replies did not parse; each counts "
                  f"as a NO. Read them before using these numbers.")
    print(f"{a.name} on T ({cmp['frames']} frames, {cmp['walks']} walks; {len(flips)} labels flipped "
          f"by the check): false yeses {cmp['fy_c']} vs VE {cmp['fy_ve']} "
          f"(99% CI of the difference {ci['fy_diff'][0]:+.0f} to {ci['fy_diff'][1]:+.0f}); "
          f"recall {H._pct(cmp['recall_c'])} vs {H._pct(cmp['recall_ve'])} "
          f"(CI {100 * ci['recall_diff'][0]:+.1f} to {100 * ci['recall_diff'][1]:+.1f} points)")
    if todo:
        print(f"PROVISIONAL: {len(todo)} disagreements not yet label-checked; not a verdict")
    print(f"C2 {'MET' if verdict['met'] else 'FAILED'}: 2a {verdict['2a_safer']}, "
          f"2b {verdict['2b_finds_more']}, objects over +3: {verdict['objects_over'] or 'none'} "
          f"({p.name})")
    return 0


def cmd_s1(a) -> int:
    choice = H.load_choice(a.name)
    if choice is None:
        print(f"no frozen D choice for {a.name}")
        return 2
    frames = H.checked_sets()["S1"]
    ans = answers(a.name, choice["form"], "S1")
    gaps = H.coverage(frames, ans)
    if gaps:
        print(f"{len(gaps)} S1 frames unanswered")
        return 2
    res = H.local_order(frames, H.s1_perception(), H.box_thirds(ans, choice["gate"]))
    ve = H.local_order(frames, H.s1_perception(), H.s1_ve_box())
    p = _write(f"{a.name}.S1.json", {"name": a.name, "c3": res, "ve": ve})
    print(f"{a.name} S1: local order {res['right']}/60 (answered {res['answered']}), "
          f"box alone {res['box_right']}; VE {ve['right']} and {ve['box_right']}. "
          f"C3 {'MET' if res['met'] else 'FAILED'} ({p.name})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="3.383 scorer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pin")
    p.add_argument("--force", action="store_true")
    sub.add_parser("verify")
    sub.add_parser("ve-d")
    p = sub.add_parser("d")
    p.add_argument("name")
    p.add_argument("forms", nargs="+", help="in preference order; 3.78's box first")
    p.add_argument("--unscored", action="store_true", help="1/0 answers: no gate to choose")
    p.add_argument("--dry-run", action="store_true", help="print, freeze nothing")
    p = sub.add_parser("t")
    p.add_argument("name")
    p.add_argument("--provisional", action="store_true",
                   help="score before the label check is complete; marked, never a verdict")
    p.add_argument("--choice", default="", help="score at this run's frozen D choice (amendment 5)")
    p.add_argument("--ve", default="", help="VE's answers from this harness run (a frozen choice's name) "
                   "in place of VE's earlier T record (amendment 4)")
    sub.add_parser("s1").add_argument("name")
    a = ap.parse_args(argv)
    return {"pin": cmd_pin, "verify": cmd_verify, "ve-d": cmd_ve_d, "d": cmd_d,
            "t": cmd_t, "s1": cmd_s1}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
