# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/local-vlm-3383/harness3383.py

3.383.A (`docs/plans/ros-alignment/3.383-local-vlm-candidates.md`): what
every 3.383 script shares. Pure logic, numpy only, no model and no frame
leaves this module:

* the frame sets D (3.58's 299), T (3.92's other 17 walks) and S1 (3.80.I's
  60), read from the recordings and pinned by sha256 (`pins.json`);
* answer files: one JSONL row per frame, written by `run.py`;
* the decision a row makes at a gate. A reply that did not parse is a NO
  (score 0), never a dropped frame. A frame with no row is an error;
* the label check's overrides, applied to every model alike;
* D: the gate and the form, chosen by the rules written before any run; C1;
* T: the paired comparison against VE, intervals from 10,000 resamples of
  whole walks, seed 3383, 99%; C2;
* S1: the local order (perception first, then the box); C3.

The module's name is unique on purpose: other evaluation directories ship a
`common.py`, and two of those on `sys.path` would shadow each other.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RECORDINGS = Path(os.environ.get(
    "PICAR_RECORDINGS", str(Path.home() / "vision-picar-data" / "recordings")))

# 3.58's pinned 299 (`cosmos_identity.py`, `TVE-299.json`).
D_WALKS = ("blue-bottle-20260907-142454", "blue-bottle-20260907-185007",
           "blue-shoes-20260907-152528", "red-backpack-20260907-144856")

SEED = 3383
RESAMPLES = 10_000
LEVEL = 0.99
VE_GATE = 0.5                 # VE keeps its deployed gate
PRECISION_AT = 0.95           # the gate and the form are chosen at this precision on D
C1_PRECISION, C1_RECALL = 0.90, 0.75
S1_BAR = 51                   # VE's local order on S1 (3.80.I, 3.206)

# VE's records (the step file's "frame sets").
VE_D = REPO / "evaluations" / "identity-378" / "V" / "TVE-299.json"
VE_T = REPO / "evaluations" / "tier-calibration-392" / "qwen-VE.jsonl"
PERCEPTION_T = REPO / "evaluations" / "tier-calibration-392" / "perception.jsonl"
S1_LABELS = REPO / "evaluations" / "tiered-380" / "I" / "labels-s1.json"
S1_PERCEPTION = REPO / "evaluations" / "tiered-380" / "I" / "perception.jsonl"
S1_VE = REPO / "evaluations" / "tiered-380" / "I" / "qwen-VE.jsonl"
PINS = HERE / "pins.json"
CHOICES = HERE / "choices"
LABEL_CHECK = HERE / "label-check.jsonl"

# "burgundy backpack" and "red backpack" are one bag (3.92's `OBJECT`).
_ALIAS = {"burgundy backpack": "red backpack"}


def obj(target: str) -> str:
    t = target.strip().lower()
    return _ALIAS.get(t, t)


@dataclass(frozen=True)
class Frame:
    key: str              # "<walk>/<frame>"
    walk: str
    path: Path
    target: str
    visible: bool         # labels.json as it stands (before the label check)
    adjudicated: bool = False
    truth: Optional[str] = None    # S1 only: LEFT / FORWARD / RIGHT


# ---------------------------------------------------------------------------
# The sets and their pins
# ---------------------------------------------------------------------------

def labelled_walks(root: Path = None) -> list:
    """`[(walk, labels doc)]` for every walk under `root` with labels.json,
    in name order."""
    root = Path(root or RECORDINGS)
    out = []
    for p in sorted(root.glob("*/labels.json")):
        out.append((p.parent.name, json.loads(p.read_text())))
    return out


def frame_sets(root: Path = None) -> dict:
    """`{"D": [...], "T": [...]}`: D is the four walks of 3.58, T every
    other labelled walk. Frames in walk then frame order."""
    root = Path(root or RECORDINGS)
    out = {"D": [], "T": []}
    for walk, doc in labelled_walks(root):
        adj = set(doc.get("adjudicated") or [])
        part = "D" if walk in D_WALKS else "T"
        for frame, vis in sorted(doc["target_visible_labels"].items()):
            out[part].append(Frame(f"{walk}/{frame}", walk, root / walk / frame,
                                   doc["description"], bool(vis), frame in adj))
    missing = set(D_WALKS) - {f.walk for f in out["D"]}
    if missing:
        raise ValueError(f"D walks missing from {root}: {sorted(missing)}")
    return out


def s1_frames(root: Path = None, labels: Path = S1_LABELS) -> list:
    root = Path(root or RECORDINGS)
    rows = json.loads(Path(labels).read_text())["rows"]
    return [Frame(f"{r['walk']}/{r['frame']}", r["walk"], root / r["walk"] / r["frame"],
                  r["target"], True, False, r["truth"]) for r in rows]


def all_sets(root: Path = None) -> dict:
    s = frame_sets(root)
    s["S1"] = s1_frames(root)
    return s


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pin(frames: Sequence[Frame]) -> dict:
    """A set's pin: per frame, its label (S1: the third) and the sha256 of
    its JPEG; and one sha256 over all of it, in key order."""
    per = {}
    for f in frames:
        per[f.key] = [f.truth if f.truth is not None else f.visible, sha256_file(f.path)]
    blob = "\n".join(f"{k}\t{v[0]}\t{v[1]}" for k, v in sorted(per.items()))
    return {"frames": len(per), "visible": sum(1 for f in frames if f.visible),
            "walks": len({f.walk for f in frames}),
            "sha256": hashlib.sha256(blob.encode()).hexdigest(), "per_frame": per}


def verify(sets: Mapping[str, Sequence[Frame]], pins: Mapping[str, dict]) -> list:
    """Problems, one string each; [] when every set matches its pin."""
    problems = []
    for name, frames in sets.items():
        before = len(problems)
        want = pins.get(name)
        if want is None:
            problems.append(f"{name}: no pin")
            continue
        got = pin(frames)
        if got["sha256"] == want["sha256"]:
            continue
        a, b = got["per_frame"], want["per_frame"]
        for k in sorted(set(a) | set(b)):
            if k not in a:
                problems.append(f"{name}: {k} pinned but gone")
            elif k not in b:
                problems.append(f"{name}: {k} not in the pin")
            elif a[k][0] != b[k][0]:
                problems.append(f"{name}: {k} label {b[k][0]} -> {a[k][0]}")
            elif a[k][1] != b[k][1]:
                problems.append(f"{name}: {k} JPEG changed")
        if len(problems) == before:
            problems.append(f"{name}: aggregate sha256 differs")
    return problems


def checked_sets(root: Path = None, pins_path: Path = PINS) -> dict:
    """The sets, refused unless they match `pins.json`."""
    sets = all_sets(root)
    problems = verify(sets, json.loads(Path(pins_path).read_text()))
    if problems:
        raise ValueError("frame sets do not match pins.json:\n  " + "\n  ".join(problems[:20]))
    return sets


# ---------------------------------------------------------------------------
# Answers
# ---------------------------------------------------------------------------

def load_answers(path: Path) -> dict:
    """`{key: row}` from a runner's JSONL. A key twice is an error: the
    runner resumes by skipping done keys, so a repeat means two runs were
    appended to one file. A row marked `error` (a transport failure, not a
    reply) is left out, so a resume asks that frame again and a scorer
    finds it missing."""
    out = {}
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("error"):
            continue
        if r["key"] in out:
            raise ValueError(f"{path}:{n}: {r['key']} answered twice")
        out[r["key"]] = r
    return out


def load_ve_d(path: Path = VE_D) -> dict:
    """VE's D record (a perception_eval records doc) as answer rows."""
    doc = json.loads(Path(path).read_text())
    return {f"{r['walk']}/{r['frame']}": {"key": f"{r['walk']}/{r['frame']}",
                                          "score": r["score"], "parsed": r["score"] is not None}
            for r in doc["records"]}


def load_ve_t(path: Path = VE_T) -> dict:
    """VE's T record (3.92's live `/identity` rows). A row the service
    could not parse carries score None; it is a NO here, as any
    candidate's."""
    out = {}
    for line in Path(path).read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            if r["key"] in out:
                raise ValueError(f"{path}: {r['key']} twice")
            out[r["key"]] = {"key": r["key"], "score": r["score"],
                             "parsed": r["status"] == "answered" and r["score"] is not None}
    return out


def says_yes(row: Optional[dict], gate: float) -> bool:
    """The decision a row makes at `gate`. A missing row is an error (a
    coverage gap must never read as a NO); an unparsed reply or a None
    score is a NO."""
    if row is None:
        raise KeyError("no answer for this frame")
    s = row.get("score")
    if not row.get("parsed", True) or s is None or s != s:
        return False
    return s >= gate


def coverage(frames: Sequence[Frame], answers: Mapping[str, dict]) -> list:
    """Keys in `frames` with no answer."""
    return [f.key for f in frames if f.key not in answers]


# ---------------------------------------------------------------------------
# The label check
# ---------------------------------------------------------------------------

YES, NO, UNSURE = "in view", "not in view", "can't tell"


def load_overrides(path: Path = LABEL_CHECK) -> dict:
    """`{key: visible}` from the label check's answers. "can't tell" keeps
    the label and is not an override. The last answer for a key wins."""
    out = {}
    path = Path(path)
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r["answer"] == YES:
            out[r["key"]] = True
        elif r["answer"] == NO:
            out[r["key"]] = False
        else:
            out.pop(r["key"], None)
    return out


def apply_overrides(frames: Sequence[Frame], overrides: Mapping[str, bool]) -> tuple:
    """`(frames, flips)`: the frames with the user's calls in place of the
    labels, and the keys whose label changed. One list feeds every model,
    so a flip moves VE and every candidate alike."""
    out, flips = [], []
    for f in frames:
        v = overrides.get(f.key, f.visible)
        if v != f.visible:
            flips.append(f.key)
            f = Frame(f.key, f.walk, f.path, f.target, v, True, f.truth)
        out.append(f)
    return out, flips


def unchecked(frames: Sequence[Frame], ve: Mapping[str, dict], cand: Mapping[str, dict],
              gate: float, answered: Mapping[str, str], ve_gate: float = VE_GATE) -> list:
    """This candidate's disagreements with VE on T the label check has not
    answered yet. T's verdict waits until it is empty (3.383 Method)."""
    return [k for k in disagreements(frames, ve, [(cand, gate)], ve_gate) if k not in answered]


def disagreements(frames: Sequence[Frame], ve: Mapping[str, dict],
                  candidates: Sequence[tuple], ve_gate: float = VE_GATE) -> list:
    """T frames where VE (at its gate, 0.5 as deployed) and any candidate (at
    its frozen gate) decide differently. `candidates` is `[(answers, gate)]`."""
    out = []
    for f in frames:
        v = says_yes(ve.get(f.key), ve_gate)
        if any(says_yes(a.get(f.key), g) != v for a, g in candidates):
            out.append(f.key)
    return out


# ---------------------------------------------------------------------------
# D: the gate, the form, C1
# ---------------------------------------------------------------------------

def confusion(frames: Sequence[Frame], answers: Mapping[str, dict], gate: float) -> dict:
    tp = fp = fn = tn = noparse = 0
    for f in frames:
        row = answers.get(f.key)
        if row is None:
            raise KeyError(f"no answer for {f.key}")
        if not row.get("parsed", True):
            noparse += 1
        y = says_yes(row, gate)
        if f.visible:
            tp, fn = tp + y, fn + (not y)
        else:
            fp, tn = fp + y, tn + (not y)
    return {"gate": gate, "frames": len(frames), "visible": tp + fn, "tp": tp,
            "fp": fp, "fn": fn, "tn": tn, "noparse": noparse,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None}


def choose_gate(frames: Sequence[Frame], answers: Mapping[str, dict],
                scored: bool = True) -> dict:
    """The lowest gate at which precision on D is at least 95% (3.383
    Method). A runtime without token probabilities (`scored` False) has no
    gate to choose: its answer is 1 or 0 and the gate is 0.5.

    Amendment 1 (2026-12-15, before any run): where no gate reaches 95%,
    the gate is the one with the highest precision on D, the lower gate on a
    tie; the row says `reached` False. Gates with no YES are never chosen."""
    if not scored:
        c = confusion(frames, answers, 0.5)
        return {**c, "reached": c["precision"] is not None and c["precision"] >= PRECISION_AT}
    gates = sorted({float(a["score"]) for k, a in answers.items()
                    if a.get("parsed", True) and a.get("score") is not None and a["score"] > 0
                    and k in {f.key for f in frames}})
    best = None
    for g in gates:
        c = confusion(frames, answers, g)
        if c["precision"] is None:
            continue
        if c["precision"] >= PRECISION_AT:
            return {**c, "reached": True}
        if best is None or c["precision"] > best["precision"]:
            best = c
    if best is None:   # never a YES at any gate
        best = confusion(frames, answers, 0.5)
    return {**best, "reached": False}


def choose_form(choices: Mapping[str, dict], order: Sequence[str]) -> str:
    """The form with more recall at 95% precision on D. A form that reached
    95% beats one that did not; then recall, then precision; a tie keeps
    the earlier form in `order` (3.78's box prompt first)."""
    def rank(name):
        c = choices[name]
        return (bool(c["reached"]), c["recall"] or 0.0, c["precision"] or 0.0,
                -order.index(name))
    return max(choices, key=rank)


def load_choice(name: str, root: Path = None) -> Optional[dict]:
    p = Path(root or CHOICES) / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else None


def freeze_choice(name: str, choice: dict, root: Path = None) -> Path:
    """Write a candidate's D choice once. A second write is refused: the
    form and gate are frozen before T is asked (3.383 Method)."""
    d = Path(root or CHOICES)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.json"
    if p.exists():
        raise FileExistsError(f"{p} is frozen; a new choice needs a dated amendment and a new name")
    p.write_text(json.dumps(choice, indent=1) + "\n")
    return p


def c1(choice: dict) -> dict:
    p, r = choice["precision"], choice["recall"]
    fails = []
    if p is None or p < C1_PRECISION:
        fails.append(f"precision {_pct(p)} < 90%")
    if r is None or r < C1_RECALL:
        fails.append(f"recall {_pct(r)} < 75%")
    return {"met": not fails, "fails": fails}


# ---------------------------------------------------------------------------
# T: paired against VE, the walk bootstrap, C2
# ---------------------------------------------------------------------------

def per_walk(frames: Sequence[Frame], ve: Mapping[str, dict], cand: Mapping[str, dict],
             cand_gate: float, ve_gate: float = VE_GATE) -> tuple:
    """`(walks, table)`: per walk, the false yeses and true positives of VE
    and the candidate, and the frames in view. Every frame must have an
    answer from both."""
    gaps = coverage(frames, ve) + coverage(frames, cand)
    if gaps:
        raise KeyError(f"{len(gaps)} frames without an answer, e.g. {gaps[:3]}")
    walks = sorted({f.walk for f in frames})
    ix = {w: i for i, w in enumerate(walks)}
    t = np.zeros((len(walks), 5))       # fy_ve, fy_c, tp_ve, tp_c, vis
    for f in frames:
        yv, yc = says_yes(ve[f.key], ve_gate), says_yes(cand[f.key], cand_gate)
        i = ix[f.walk]
        if f.visible:
            t[i] += (0, 0, yv, yc, 1)
        else:
            t[i] += (yv, yc, 0, 0, 0)
    return walks, t


def walk_bootstrap(table: np.ndarray, seed: int = SEED, n: int = RESAMPLES,
                   level: float = LEVEL) -> dict:
    """Intervals for (candidate - VE) false yeses and recall, resampling
    whole walks with replacement. A resample with no frame in view has no
    recall; it is dropped from the recall interval and counted."""
    rng = np.random.default_rng(seed)
    w = len(table)
    idx = rng.integers(0, w, size=(n, w))
    s = table[idx].sum(axis=1)          # n x 5
    dfy = s[:, 1] - s[:, 0]
    ok = s[:, 4] > 0
    drec = (s[ok, 3] - s[ok, 2]) / s[ok, 4]
    lo, hi = (1 - level) / 2 * 100, (1 + level) / 2 * 100
    rec = ([float(np.percentile(drec, lo)), float(np.percentile(drec, hi))]
           if len(drec) else None)    # a subset with nothing in view has no recall
    return {"fy_diff": [float(np.percentile(dfy, lo)), float(np.percentile(dfy, hi))],
            "recall_diff": rec,
            "resamples": n, "no_visible": int((~ok).sum()), "seed": seed, "level": level}


def compare(frames: Sequence[Frame], ve: Mapping[str, dict], cand: Mapping[str, dict],
            cand_gate: float, ve_gate: float = VE_GATE, seed: int = SEED,
            n: int = RESAMPLES) -> dict:
    walks, t = per_walk(frames, ve, cand, cand_gate, ve_gate)
    tot = t.sum(axis=0)
    vis = tot[4]
    objects = {}
    for f in frames:
        o = objects.setdefault(obj(f.target), {"frames": 0, "fy_ve": 0, "fy_c": 0,
                                               "tp_ve": 0, "tp_c": 0, "visible": 0})
        o["frames"] += 1
        if f.visible:
            o["visible"] += 1
            o["tp_ve"] += says_yes(ve[f.key], ve_gate)
            o["tp_c"] += says_yes(cand[f.key], cand_gate)
        else:
            o["fy_ve"] += says_yes(ve[f.key], ve_gate)
            o["fy_c"] += says_yes(cand[f.key], cand_gate)
    return {"frames": len(frames), "walks": len(walks), "visible": int(vis),
            "absent": len(frames) - int(vis), "cand_gate": cand_gate, "ve_gate": ve_gate,
            "fy_ve": int(tot[0]), "fy_c": int(tot[1]),
            "recall_ve": tot[2] / vis if vis else None,
            "recall_c": tot[3] / vis if vis else None,
            "noparse_c": sum(1 for f in frames if not cand[f.key].get("parsed", True)),
            "noparse_ve": sum(1 for f in frames if not ve[f.key].get("parsed", True)),
            "ci": walk_bootstrap(t, seed, n), "objects": objects}


def c2(cmp: dict) -> dict:
    """3.383 criterion 2, from `compare`'s result."""
    if cmp["recall_ve"] is None or cmp["ci"]["recall_diff"] is None:
        raise ValueError("C2 is judged on a set with frames in view")
    fy_ve, fy_c = cmp["fy_ve"], cmp["fy_c"]
    r_ve, r_c = cmp["recall_ve"], cmp["recall_c"]
    (fy_lo, fy_hi), (r_lo, r_hi) = cmp["ci"]["fy_diff"], cmp["ci"]["recall_diff"]
    safer = (fy_c <= 0.8 * fy_ve and fy_hi < 0
             and r_c >= r_ve - 0.02 and r_lo >= -0.05)
    finds_more = (r_c >= r_ve + 0.05 and r_lo > 0 and fy_hi <= 3)
    worse = {o: v["fy_c"] - v["fy_ve"] for o, v in cmp["objects"].items()
             if v["fy_c"] - v["fy_ve"] > 3}
    return {"2a_safer": safer, "2b_finds_more": finds_more, "objects_over": worse,
            "met": (safer or finds_more) and not worse}


# ---------------------------------------------------------------------------
# S1: steering
# ---------------------------------------------------------------------------

def third(frac: Optional[float]) -> Optional[str]:
    if frac is None:
        return None
    return "LEFT" if frac < 1 / 3 else "RIGHT" if frac > 2 / 3 else "FORWARD"


def local_order(frames: Sequence[Frame], perception: Mapping[str, Optional[str]],
                box: Mapping[str, Optional[str]]) -> dict:
    """Perception's answer where it has one, else the box's third (3.80.I's
    tier order, 51 of 60 with VE's box). Returns right, answered, and the
    box alone."""
    right = answered = box_right = box_answered = 0
    for f in frames:
        b = box.get(f.key)
        a = perception.get(f.key) or b
        answered += a is not None
        right += a == f.truth
        box_answered += b is not None
        box_right += b == f.truth
    return {"n": len(frames), "right": right, "answered": answered,
            "box_right": box_right, "box_answered": box_answered,
            "met": right >= S1_BAR}


def s1_perception(path: Path = S1_PERCEPTION) -> dict:
    out = {}
    for line in Path(path).read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            if r["set"] == "S1":
                out[r["key"]] = r["answer"]
    return out


def s1_ve_box(path: Path = S1_VE) -> dict:
    out = {}
    for line in Path(path).read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            if r["set"] == "S1":
                out[r["key"]] = r["box_answer"]
    return out


def box_thirds(answers: Mapping[str, dict], gate: float) -> dict:
    """A candidate's S1 answers as thirds: the box's center, when the row
    says YES at its frozen gate and carries `box_frac_x`; else None."""
    out = {}
    for k, r in answers.items():
        out[k] = third(r.get("box_frac_x")) if says_yes(r, gate) else None
    return out


def _pct(x: Optional[float]) -> str:
    return "--" if x is None else f"{100 * x:.1f}%"


def iter_jsonl(path: Path) -> Iterable[dict]:
    for line in Path(path).read_text().splitlines():
        if line.strip():
            yield json.loads(line)


def file_sha256(path: Path) -> Optional[str]:
    return sha256_file(path) if Path(path).exists() else None
