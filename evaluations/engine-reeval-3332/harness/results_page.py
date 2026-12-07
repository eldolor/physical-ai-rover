# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (3.340.A): round 1's results as one static page.

    python3 results_page.py                    # R1/results.html from R1/results/
    python3 results_page.py --fake OUT.html    # the same page from made-up records (a demo, never uploaded)

Ported from 3.329.A1's `results_page.py` to the r1/1 record schema
(`harness/schema.json`, 3.338.A), in A1W's form: the concepts first, then
each bar, with a table of engine against bar. Uploading is `upload.py`'s job.

The rules this page keeps (3.332, "How the user sees the results" and "Every
failure gets an answer before a round is done"):
* A failed bar is marked FAILED (red, the word spelled out). A bar with no
  record is "not run", never a pass.
* Every failed bar has a follow-up cell: a named step or a written reason,
  read from `R1/follow-ups.json`. A failure without either is listed at the
  top of the page, and the page says the round is not done.
* Records that do not match the schema, runs that errored, and runs marked
  `quick` are listed, not hidden.
* An E4 number counts only from a record with `timed: true` (3.332: "no timed
  number except step B's"); Chrono's reads "not comparable: desktop" unless
  its timed record says an amendment allows it.
* The page is static: no script, nothing fetched. Stills under
  `R1/frames/<engine>/` are embedded (small ones); videos are only named
  (they are never committed, `upload.py` puts them on the shelf).

`R1/follow-ups.json`:
    {"answers":   [{"engine": "drake" | "*", "bar": "H1.edge12" | "H1" (a whole group),
                    "step": "3.340.C" | null, "reason": "written reason" | null}],
     "artefacts": [{"engine": "genesis", "what": "the board's 12 ms step",
                    "step": ..., "reason": ...}]}
An answer needs a step or a reason of at least 10 characters.
"""

from __future__ import annotations

import argparse
import base64
import html
import importlib.util
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent
ROUND = EVAL / "R1"
ENGINES = ("mujoco", "drake", "genesis", "chrono")
SCENES = ("H0", "H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8", "H9", "H10", "H11", "G")
CHECKS = ("e1", "e1b", "e2", "e3", "e5", "e7", "e8", "h12", "hash")
EXPECTED_TESTS = tuple(t.lower() for t in ("pivot",) + SCENES + CHECKS)   # schema.json's `test` description
IMAGE_EMBED_MAX = 250_000                         # bytes per embedded still
IMAGE_EMBED_TOTAL = 2_000_000
MIN_REASON = 10
STEP = re.compile(r"^3\.\d+(\.[A-Za-z0-9]+)*$")
# results/<engine>-<section>/: a later section's re-run of R1's units under a
# changed judge (3.351: results/mujoco-3351/). Not R1 records: shown in their
# own block, never on R1's bars.
# a re-run's shard files: work in progress until merged; the page never reads
# them, so neither its digest nor the upload carries them (3.351's code review)
SHARD_SUFFIX = ".shard.json"
SECTION_DIR = re.compile(r"^(?:mujoco|drake|genesis|chrono)-(\d{4})$")

# The bars by group, as 3.332 words them. `asks` is the plain-words version;
# `kind` is the bar's usual kind (each record carries its own).
GROUPS = [
    ("P", "P: the pivot narrows the plausible box", "gate",
     "Which combinations of mass, centre of mass, motor gain, torque limit and friction turn like the "
     "Rover turns: an open-loop pivot reaches 50-100 % of the command at friction 0.7, and a "
     "closed-loop 90-degree pivot completes at every friction. An engine with no such point is out. "
     "Every later J bar is judged at those points only."),
    ("H0", "H0: flat hardwood", "R",
     "Walls at scaled_house's size, the pivots and braking. Braking from 0.2, 0.3 and 0.5 m/s is "
     "recorded, not judged: the Rover has no braking number yet. A stop is never shorter than "
     "v^2/(2 mu g) (a sanity gate under H12)."),
    ("H1", "H1: rigid steps", "J",
     "Hard edges of 3, 6, 12 and 20 mm and a 5 mm slot. J: at some point the 12 mm edge is crossed at "
     "0.3 m/s or slower in 4 of 5 seeds and holds at 0.03 m/s in 4 of 5; a 6 mm carpet edge crossed "
     "at 0.2 m/s gives a nose-up pitch of 3-7 degrees. The actual hold speed is recorded."),
    ("H2", "H2: soft floors and cushions", "J",
     "Shag with a rest sinkage of 5, 10 and 15 mm, and a 10 cm cushion. J: at one point on shag the "
     "Rover advances at least 0.5 m in 10 s free, and its wheels slip at least 80 % pushing a held "
     "4 cm block."),
    ("H3", "H3: free objects", "J",
     "The balance board with a sloped edge, a pair of shoes, a box. J board: the Rover stalls with "
     "80 % slip and its nose pitched up while the board moves under 5 cm. J overhang: the top plate "
     "goes under the board's raised edge. J shoes: the front climbs a shoe in 3 of 5 seeds."),
    ("H4", "H4: rollers", "R",
     "A 10 mm pen at 0, 45 and 90 degrees and a 6 cm ball. Recorded only; judged by H12."),
    ("H5", "H5: cloth", "J",
     "A flat sock, a balled sock and a towel on tile. J (representable): driven over at 0.2 m/s for "
     "10 seeds with no blow-up and H12's depth bar met. Drag, wrap and high-centring are recorded."),
    ("H6", "H6: cables", "J",
     "A 3.5 mm charger cable in a loop and a 9 mm cord across the path. J (representable) as H5; "
     "dragged, rolled and caught are recorded."),
    ("H7", "H7: slippery patches", "R",
     "A spill (friction 0.1) under the left wheels and a sheet of paper on hardwood. Yaw change and "
     "the sheet's travel are recorded; judged by H12."),
    ("H8", "H8: caught underneath", "J",
     "Four chair legs, a star-base chair, a sofa overhang. J chair legs: a drive between two legs at "
     "20 degrees off centre ends wedged in 3 of 5 seeds. J high-centring: the 4 cm spoke lifts a "
     "driven wheel (normal force under 10 % of its share)."),
    ("H9", "H9: drops", "J",
     "An 18 cm stair edge at 0.1 m/s. J: once the centre of mass passes the edge the Rover falls "
     "(pitch beyond 20 degrees) in 5 of 5 seeds, with no blow-up."),
    ("H10", "H10: moving things", "J",
     "A pet-sized box crossing at 0.5 m/s and a door swinging closed through the Rover's position. "
     "J (representable): kinematic bodies push the Rover with no blow-up in 10 of 10 seeds."),
    ("H11", "H11: speed in a cluttered house", "gate",
     "scaled_house's walls with 30 small objects, two cables and a towel, the Rover at 0.2 m/s with "
     "turns. It is the scene E4's real-time factor is measured in."),
    ("G", "G: the glare room", "gate",
     "3.222's room of 2026-11-29: polished hardwood, a bright door and windows, a white column. It is "
     "the scene E7's bands are measured in."),
    ("E1", "E1: the sensors, for avoidance", "gate",
     "Each hurdle appears in exactly the sensors the fusion map names (D500 scan, OAK-D floor band, "
     "the camera's stand-in detector) and not in the rest; at least 99 % of scan rays and depth pixels "
     "within 1 cm of the analytic answer."),
    ("E1b", "E1b: the camera at any pan", "gate",
     "The pan-tilt view's mask of what the chassis hides matches an analytic cast of the CAD meshes, "
     "IoU of at least 0.95. The floor area visible behind the rear bumper is a score."),
    ("E2", "E2: the bump signals", "gate",
     "At 20 Hz in all three phases: wheel angles, body pose, IMU, each wheel's torque and speed, and "
     "they carry the J outcomes (wheels turning while the body is still; the pitch; the wedge)."),
    ("E3", "E3: recovery physics", "gate",
     "Phase 3, 0.3 m of reverse at 0.1 m/s after forced contact: frees the Rover (0.25 m or more) in "
     "10 of 10 seeds where nothing holds it; wedged, frees it or reports the holding forces; never a "
     "blow-up."),
    ("E4", "E4: speed with every sensor on", "gate",
     "The real-time factor in H11 with every sensor on at P's slowest pivot-plausible point, timed "
     "one engine at a time on the cloud container's 4 cores with nothing else running. RTF of at "
     "least 2. An engine that fails it is out unless every engine fails it."),
    ("E5", "E5: real sensor faults and delays", "gate",
     "Each fault applies per sensor and is seeded (dropouts, the floor band blind on glossy floor, "
     "detector recall and false positives, sensor ages, the near blind zone); a seeded run is "
     "bit-identical in 10 fresh processes."),
    ("E6", "E6: sensors the Rover does not have yet", "score",
     "Worker-hours to add a rear ToF ray, a rear camera, a wider lens, a bumper switch, a tilted-up "
     "camera and a wheel-current reading. Under 1 hour each is the target; recorded, never "
     "eliminates."),
    ("E7", "E7: glare and reflections", "gate",
     "The engine gives the primitives our glare model needs: rays from any point, a material tag per "
     "surface and light positions. The bands are judged once on our layer and recorded per engine."),
    ("E8", "E8: the battery under motor load", "gate",
     "Each wheel's torque and speed every step, which our pack model turns into voltage: cruising "
     "sag 0.5-0.6 V, a seeded start dip, bit-repeatable."),
    ("H12", "H12: stable and repeatable", "gate",
     "No blow-up in any seed; H1's and H5's scenes identical to the bit over 10 fresh processes; "
     "parked 60 s, drift of 1 mm or less; rigid contact depth under a quarter of the smallest "
     "feature, never over 1 mm on the edge scenes."),
]
GROUP_IDS = [g[0] for g in GROUPS]
GROUP = {g[0]: g for g in GROUPS}
# a bar's group by its leading token; longest first so E1b is not read as E1
_TOKEN = re.compile(r"^(?:E1b|H1[0-2]|H[0-9]|E[0-9]|G|P|pivot)(?![0-9A-Za-z])", re.I)
TEST_GROUP = {"pivot": "P", "hash": "H12"}


def esc(x) -> str:
    return html.escape(str(x), quote=True)


def group_of(bar_id: str, test: str) -> str:
    m = _TOKEN.match(bar_id.replace(" ", ""))
    if m:
        t = m.group(0).upper().replace("PIVOT", "P")
        t = "E1b" if t == "E1B" else t
        if t in GROUP:
            return t
    t = TEST_GROUP.get(test.lower(), test.upper().replace("E1B", "E1b"))
    return t if t in GROUP else "other"


# -- reading the records ------------------------------------------------------

def _load_validator():
    """`common.validate` and `common.load_schema` from the sibling harness
    file, if it is there (3.338.A); else None and the page says so."""
    p = HERE / "common.py"
    if not p.exists():
        return None
    try:
        spec = importlib.util.spec_from_file_location("_r1_common_for_page", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        schema = mod.load_schema()
        return lambda doc: mod.validate(doc, schema)
    except Exception:                                   # noqa: BLE001 - a missing numpy etc.
        return None


def scrub(text: str, limit: int = 240) -> str:
    """An error's tail with local paths cut to their last component."""
    t = re.sub(r"(?:/[\w.@+-]+){2,}", lambda m: "…/" + m.group(0).rsplit("/", 1)[-1], str(text))
    t = " ".join(t.split())
    return t[-limit:]


def read_records(results: Path, validate=None, round_name: str = "R1"):
    """-> (records, errors, invalid, unreadable). A record is (engine, path, doc);
    an error is (engine, path, doc, a good result sits beside it)."""
    records, errors, invalid, unreadable = [], [], [], []
    if not results.exists():
        return records, errors, invalid, unreadable
    for f in sorted(results.rglob("*.json")):
        rel = f.relative_to(results)
        if len(rel.parts) > 1 and SECTION_DIR.match(rel.parts[0]):
            continue                               # a section's re-run: sections_html()
        if f.name.endswith(".error.json"):
            try:
                eng = rel.parts[0] if len(rel.parts) > 1 and rel.parts[0] != "timed" else f.name.split("-", 1)[0]
                good = f.with_name(f.name[:-len(".error.json")] + ".json").exists()
                edoc = json.loads(f.read_text())
                if not isinstance(edoc, dict):
                    raise ValueError("not an object")
                errors.append((eng, rel.as_posix(), edoc, good))
            except (OSError, ValueError):
                unreadable.append(rel.as_posix())
            continue
        try:
            doc = json.loads(f.read_text())
        except (OSError, ValueError):
            unreadable.append(rel.as_posix())
            continue
        if not isinstance(doc, dict):
            unreadable.append(rel.as_posix())
            continue
        problems = validate(doc) if validate else []
        if doc.get("engine") == "fake":
            problems = problems + ["engine 'fake' is the harness's own test double, not a result"]
        if str(doc.get("round", "")).upper() != round_name.upper() and doc.get("round"):
            problems = problems + [f"record is for round {doc.get('round')}, this page is {round_name}"]
        if problems:
            invalid.append((rel.as_posix(), problems[:3]))
            continue
        records.append((str(doc.get("engine") or rel.parts[0]), rel.as_posix(), doc))
    return records, errors, invalid, unreadable


def records_digest(round_dir: Path) -> str:
    """A hash of every input the page reads, so upload.py can refuse a page that
    was built before the records (or follow-ups) changed."""
    import hashlib
    h = hashlib.sha256()
    files = sorted(f for f in (round_dir / "results").rglob("*.json")
                   if not f.name.endswith(SHARD_SUFFIX)) if (round_dir / "results").exists() else []
    files += [f for f in [round_dir / "follow-ups.json"] if f.exists()]
    if (round_dir / "frames").exists():              # stills are embedded in the page
        files += sorted(f for f in (round_dir / "frames").rglob("*") if f.is_file())
    for f in files:
        h.update(f.relative_to(round_dir).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def sections_html(results: Path) -> str:
    """Later sections' re-runs of R1's units (results/<engine>-<section>/),
    one row per scene from its `.compare.json`: R1's verdict on the same runs
    against the re-judged one. A file that cannot be read is listed."""
    if not results.exists():
        return ""
    dirs = sorted(d for d in results.iterdir() if d.is_dir() and SECTION_DIR.match(d.name))
    if not dirs:
        return ""
    out = ["<h2 id='sections'>Re-runs by later sections</h2>"
           "<p>Not R1's records: a later section re-ran some of R1's units under a changed judge. "
           "R1's bars above are unchanged by them. \"Before\" is R1's verdict on the same runs; "
           "\"after\" is the re-judged one. The section's plan file has each change and its evidence.</p>"]
    for d in dirs:
        sec = SECTION_DIR.match(d.name).group(1)
        rows, other, bad = [], [], []
        for f in sorted(d.glob("*.json")):
            if not f.name.endswith(".compare.json"):
                if not f.name.endswith(".shard.json"):
                    other.append(f.name)
                continue
            try:
                c = json.loads(f.read_text())
                if not isinstance(c, dict):
                    raise ValueError("not an object")
                rows.append(c)
            except (OSError, ValueError):
                bad.append(f.name)
        out.append(f"<h3>Section {esc(sec[0])}.{esc(sec[1:])}: <code>results/{esc(d.name)}/</code></h3>")
        if rows:
            out.append("<div class='wrap'><table><tr><th>scene</th><th>runs</th>"
                       "<th>H12.depth before</th><th>after</th><th>transitions</th>"
                       "<th>failing clauses before</th><th>after</th><th>other bars that moved</th></tr>")
            for c in rows:
                def bar(k):
                    b = (c.get(k) or {}).get("H12.depth") or {}
                    if not b and c.get(k) and not any("H12.depth" in (c.get(x) or {}) for x in
                                                      ("bars_r1_same_runs", "bars_after")):
                        return "<td>not judged</td>"   # a scene judged on other bars (H0)
                    if not b:          # no matched R1 runs: say so, never a blank "unverified"
                        return "<td>no baseline</td>" if k == "bars_r1_same_runs" else "<td>none</td>"
                    cls = "failed" if b.get("pass") is False else ("met" if b.get("pass") else "unverified")
                    word = "FAILED: " if b.get("pass") is False else ""
                    return f"<td class='{cls}'>{esc(word + fmt(b.get('value')))}</td>"
                tr = c.get("h12_depth_transitions_j5b") or c.get("h12_depth_transitions") or {}
                fa = c.get("failing_clauses_after_j5b") or c.get("failing_clauses_after") or {}
                scope = f"{c.get('scene', '?')} ({c.get('only', '?')})" + ("" if c.get("complete") else ", PARTIAL")
                runs = fmt(c.get("runs"))
                if not c.get("runs") and c.get("r1_runs_matched"):   # H0's rows are not run-matched
                    runs = f"{fmt(c.get('r1_runs_matched'))} (R1 matched)"
                out.append(f"<tr><td>{esc(scope)}</td><td>{esc(runs)}</td>"
                           f"{bar('bars_r1_same_runs')}{bar('bars_after')}"
                           f"<td>{esc(fmt(tr))}</td><td>{esc(fmt(c.get('failing_clauses_before')))}</td>"
                           f"<td>{esc(fmt(fa))}</td><td>{esc(_moved_bars(c))}</td></tr>")
            out.append("</table></div>")
        else:
            out.append("<p>No scene merged yet.</p>")
        if bad:
            out.append("<p class='failed'>Unreadable: " + esc(", ".join(bad)) + "</p>")
        if other:
            out.append("<p><small>Also here: " + esc(", ".join(other)) + "</small></p>")
    return "\n".join(out)


def _moved_bars(c: dict) -> str:
    """Every bar but H12.depth whose verdict or value differs between R1's
    judge and the re-run's, as 'name: before -> after' (3.351: H0's friction
    floor, E3, H8.J.highcentre). An empty string when none moved."""
    def subset_miss(b):        # amendment 13: a J miss pending on R1's subset
        return b.get("pass") is None and str(b.get("value") or "").startswith("NOT MET on R1's subset")

    def word(b):
        if subset_miss(b):
            return str(b["value"])
        w = "FAILED" if b.get("pass") is False else ("met" if b.get("pass") else "unverified")
        return w if b.get("value") is None else f"{w} {fmt(b.get('value'))}"

    def not_met(b):            # R1's judge on the same runs reads a J miss as False; the
        # re-run's record applies amendment 13 (pending on R1's subset): the same miss
        return b.get("pass") is False or subset_miss(b)
    before, after = c.get("bars_r1_same_runs") or {}, c.get("bars_after") or {}
    out = []
    for k in sorted(set(before) & set(after)):   # no baseline, no move (the code review)
        b0, b1 = before[k], after[k]
        if k == "H12.depth" or b0 == b1 or not (isinstance(b0, dict) and isinstance(b1, dict)):
            continue
        if not_met(b0) and not_met(b1) and (subset_miss(b0) or subset_miss(b1)):
            continue
        out.append(f"{k}: {word(b0)} -> {word(b1)}")
    return "; ".join(out)


def read_followups(path: Path):
    """-> (answers, artefacts, problem). A file that cannot be read gives a
    problem string, which the page shows; it never silently reads as empty."""
    if not path.exists():
        return [], [], ""
    try:
        d = json.loads(path.read_text())
        if not isinstance(d, dict):
            raise ValueError("the top level is not an object")
        out = []
        for k in ("answers", "artefacts"):
            v = d.get(k, [])
            if not isinstance(v, list):
                raise ValueError(f"{k!r} is not a list")
            out.append([x for x in v if isinstance(x, dict)])
            if len(out[-1]) != len(v):
                raise ValueError(f"{k!r} holds an entry that is not an object")
        return out[0], out[1], ""
    except (OSError, ValueError) as e:
        return [], [], f"follow-ups.json could not be read ({type(e).__name__}: {e}): every failure reads as unanswered"


def answer_ok(a: dict) -> bool:
    step, reason = a.get("step"), a.get("reason")
    return bool((isinstance(step, str) and STEP.match(step.strip()))
                or (isinstance(reason, str) and len(reason.strip()) >= MIN_REASON))


def answer_text(a: dict) -> str:
    step, reason = a.get("step"), (a.get("reason") or "").strip()
    return (f"step {step}" if step else "") + (": " if step and reason else "") + reason


def find_answer(answers, engine: str, bar: str, group: str):
    for a in answers:
        if a.get("engine") not in (engine, "*", "all"):
            continue
        if a.get("bar") in (bar, group) and answer_ok(a):
            return a
    return None


# -- the cells -----------------------------------------------------------------

def fmt(v, limit: int = 110) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.3g}"
    if isinstance(v, dict):
        s = ", ".join(f"{k}={fmt(x, 30)}" for k, x in list(v.items())[:6])
        return s + (", …" if len(v) > 6 else "")
    if isinstance(v, (list, tuple)):
        s = ", ".join(fmt(x, 30) for x in v[:6])
        return "[" + s + (", …" if len(v) > 6 else "") + "]"
    s = str(v)
    return s if len(s) <= limit else s[:limit - 1] + "…"


class Cell:
    """One engine's result on one bar: state is met, failed, mixed, pending
    (amendment 13: a J not met on R1's subset), recorded, notrun or noncomp;
    text is what the page shows."""

    def __init__(self, state: str, text: str, kind: str = "", detail: str = ""):
        self.state, self.text, self.kind, self.detail = state, text, kind, detail


def bar_cell(engine: str, bar_id: str, entries: list) -> Cell:
    """entries: [(variant, record, bar)] for one engine and bar."""
    if bar_id.upper().startswith("E4"):
        timed = [e for e in entries if e[1].get("timed") is True]
        if not timed:
            if engine == "chrono":
                return Cell("noncomp", "not comparable: desktop", "gate")
            return Cell("notrun", "not timed yet: no number is taken before step B", "gate")
        if engine == "chrono" and not any("amendment" in " ".join(e[1].get("notes", [])).lower()
                                          for e in timed):
            return Cell("noncomp", "not comparable: desktop", "gate")
        entries = timed
    kind = entries[0][2].get("kind", "")
    lines, verdicts, pending, unver = [], [], False, False
    for variant, rec, bar in entries:
        p = bar.get("pass")
        verdicts.append(p if kind in ("J", "gate") else None)
        word = {True: "met", False: "FAILED" if kind in ("J", "gate") else "recorded: no", None: "recorded"}[p]
        if kind == "score" and p is None:
            word = "score"
        # amendment 13 (3.338): a J not met on the subset is pending, never a
        # failure nor a pass; a pass judged only on the run set says so
        if p is None and bar.get("not_met_subset"):
            word, pending = "PENDING", True
        elif p is None and kind in ("J", "gate"):
            # 3.340.C1: a judged bar nobody checked is UNVERIFIED, never "recorded"
            word, unver = "UNVERIFIED", True
        elif p is True and bar.get("scope") == "run_set":
            word = "met on R1's run set"
        bits = [fmt(bar.get("value"))]
        pm = bar.get("points_met")
        if pm is not None:
            bits.append(f"met at {len(pm)} point{'s' if len(pm) != 1 else ''}")
        if bar.get("outside_P"):
            bits.append("needs outside P: " + fmt(bar["outside_P"], 70))
        if rec.get("quick"):
            bits.append("quick run")
        if isinstance(bar.get("coverage"), dict) and bar["coverage"].get("text"):
            bits.append("coverage: " + fmt(bar["coverage"]["text"], 400))
        if p is None and kind in ("J", "gate") and not bar.get("not_met_subset"):
            det = bar.get("detail")
            why = det.get("unverified") if isinstance(det, dict) else None
            if why:
                bits.append("not checked: " + fmt("; ".join(map(str, why)) if isinstance(why, list) else why, 200))
        # 3.340.C2: amendment 13's scope and coverage on every bar, or its absence said
        if not (isinstance(bar.get("coverage"), dict) and bar["coverage"].get("text")):
            bits.append("coverage: not recorded")
        if bar.get("scope"):
            bits.append("scope: " + str(bar["scope"]).replace("_", " "))
        prefix = f"{variant}: " if len(entries) > 1 else ""
        lines.append(f"{prefix}{word}" + (" - " + "; ".join(b for b in bits if b) if any(bits) else ""))
    judged = kind in ("J", "gate")
    if True in verdicts and False in verdicts:
        state = "mixed"
    elif False in verdicts:
        state = "failed" if judged else "recorded"
    elif pending:                      # never shown as met while a variant is pending
        state = "pending"
    elif unver:                        # never met, never recorded, while a variant is unchecked
        state = "unverified"
    elif True in verdicts:
        state = "met"
    else:
        state = "recorded"
    detail = "; ".join(sorted({fmt(e[2].get("threshold"), 160) for e in entries if e[2].get("threshold")}))
    return Cell(state, "\n".join(lines), kind, detail)


def collect(records):
    """-> bars[group][bar_id][engine] = [(variant, record, bar)], plus bar meta."""
    bars: dict = {}
    meta: dict = {}
    for engine, _rel, rec in records:
        for bar_id, bar in rec.get("bars", {}).items():
            g = group_of(bar_id, rec.get("test", ""))
            bars.setdefault(g, {}).setdefault(bar_id, {}).setdefault(engine, []).append(
                (rec.get("variant", "default"), rec, bar))
            m = meta.setdefault((g, bar_id), {"kind": bar.get("kind", ""), "threshold": "", "cites": ""})
            m["threshold"] = m["threshold"] or bar.get("threshold", "")
            m["cites"] = m["cites"] or bar.get("cites", "")
    return bars, meta


def pivot_summary(records):
    """engine -> (plausible, total) over its pivot records' points of P."""
    out: dict = {}
    for engine, _rel, rec in records:
        pts = rec.get("points", [])
        if rec.get("test") == "pivot" and pts:
            a, b = out.get(engine, (0, 0))
            out[engine] = (a + sum(1 for p in pts if p.get("plausible") is True), b + len(pts))
    return out


def tests_run(records) -> dict:
    """engine -> the set of test names (lower case) it has a record for."""
    out: dict = {}
    for engine, _rel, rec in records:
        out.setdefault(engine, set()).add(str(rec.get("test", "?")).lower())
    return out


# -- the page --------------------------------------------------------------------

CSS = """
:root{color-scheme:light dark;--bg:#fff;--fg:#1d1d1f;--mute:#5f6368;--line:#c8ccd0;--head:#f1f3f4;
--ok:#e3f4e3;--okfg:#14532d;--no:#fbe0e0;--nofg:#7f1d1d;--mix:#fdf0d5;--mixfg:#7c4a03;--idle:#f1f3f4;
--accent:#1a56a0}
@media (prefers-color-scheme:dark){:root{--bg:#16181b;--fg:#e8eaed;--mute:#9aa0a6;--line:#3c4043;--head:#25282c;
--ok:#173a22;--okfg:#b7e4c7;--no:#4a1b1b;--nofg:#ffc9c9;--mix:#4a3410;--mixfg:#ffe1a8;--idle:#25282c;
--accent:#8ab4f8}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{font:15px/1.5 system-ui,-apple-system,sans-serif;margin:0;padding:16px;background:var(--bg);color:var(--fg);
max-width:1100px;margin-inline:auto;overflow-wrap:break-word}
h1{font-size:1.5em;margin:.2em 0 .4em}h2{font-size:1.25em;margin:1.6em 0 .4em;border-bottom:1px solid var(--line);padding-bottom:.2em}
h3{font-size:1.05em;margin:1.3em 0 .2em}
p,li{max-width:70ch}.asks{color:var(--mute);margin:.1em 0 .5em}
.wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;margin:.4em 0 1em;border:1px solid var(--line);border-radius:6px}
table{border-collapse:collapse;width:100%;min-width:560px}
th,td{min-width:92px;border:1px solid var(--line);padding:6px 8px;font-size:13px;vertical-align:top;text-align:left;white-space:pre-line}
th{background:var(--head)}td.met{background:var(--ok);color:var(--okfg)}td.failed{background:var(--no);color:var(--nofg);font-weight:600}
td:first-child{min-width:140px}td.mixed,td.pending{background:var(--mix);color:var(--mixfg)}td.unverified{background:var(--mix);color:var(--mixfg);font-style:italic}td.notrun,td.noncomp,td.recorded{background:var(--idle);color:var(--mute)}
.banner{border:2px solid var(--nofg);background:var(--no);color:var(--nofg);padding:10px 12px;border-radius:6px;margin:.8em 0}
.banner.note{border-color:var(--mixfg);background:var(--mix);color:var(--mixfg)}
.banner.good{border-color:var(--okfg);background:var(--ok);color:var(--okfg)}
.tag{display:inline-block;font-size:11px;border:1px solid var(--line);border-radius:4px;padding:0 4px;color:var(--mute);margin-left:4px}
code{font-size:.92em}small,.mute{color:var(--mute)}img{max-width:100%;height:auto;border:1px solid var(--line);border-radius:4px}
.stills{display:flex;flex-wrap:wrap;gap:10px}.stills figure{margin:0;flex:1 1 260px;max-width:100%}
figcaption{font-size:12px;color:var(--mute)}
details{margin:.4em 0}summary{cursor:pointer}
"""


def _td(cell: Cell, extra: str = "") -> str:
    return f"<td class='{cell.state}'>{esc(cell.text)}{extra}</td>"


def concepts_html() -> str:
    return """
<h2 id="concepts">1. The concepts</h2>
<p><b>What is being decided.</b> Which physics engine the Rover's simulator is built on. Today's
simulator moves the Rover exactly as commanded, so it cannot show what really happens on the floor:
a wheel catching a rug edge, sinking into shag, shoving the balance board, wedging under a chair. An
engine produces those from contact, friction and mass. Round 1 asks whether each of four engines
(MuJoCo, Drake, Genesis, Project Chrono) <em>can</em> produce them, with the Rover's real sensors on.</p>
<p><b>The same world in every engine.</b> The Rover is the one from Waveshare's own CAD (six 80 mm
wheels, a 174.5 mm track, belly 23.4 mm up under the centre); the scenes H0-H11 and G are the fifty
household hurdles grouped into ten physics jobs; one parameter file (<code>params.json</code>) holds every
number, so no engine has its own. Each engine runs with its own best documented settings, written
down before its first run.</p>
<p><b>P, the plausible box.</b> Nobody has measured the Rover's mass, centre of mass, motor gain or
floor friction yet, so every one is swept over a range. "At some point in P" means at least one
combination met the bar. P is narrowed first by the pivot: only combinations that turn like the
Rover turns count.</p>
<p><b>The kinds of bar.</b></p>
<ul>
<li><b>Gate</b>: failing it puts the engine out.</li>
<li><b>J</b>: judged against something the real Rover did. The engine must be able to reproduce it at
some pivot-plausible point.</li>
<li><b>R</b> and <b>score</b>: recorded and never judged (no Rover number yet), or used to rank
engines that survive.</li>
</ul>
<p><b>Three phases per scene.</b> (1) approach and avoid with every sensor on; (2) forced contact with
avoidance off; (3) recovery, 0.3 m of reverse at 0.1 m/s.</p>
<p><b>Time.</b> Real-time factor (RTF) is simulated seconds per wall-clock second; E4 needs at least 2
with every sensor on. It is timed one engine at a time in one container with nothing else running, and
no other timed number is taken.</p>
<p><b>How to read the colours.</b> Green: met. Red with <b>FAILED</b>: the bar failed. Amber: some contact
variants met it and some failed, or <b>PENDING</b>: a J not met on R1's subset of the pivot-plausible
points (amendment 13), neither a pass nor a failure until every plausible point is searched. Grey: recorded only, not run yet, or not comparable. Every red cell
has a follow-up in the last column, a named step or a written reason. A round is not done until every
failure has one.</p>
"""


EXPECTED_VARIANTS = {"drake": ("point", "hydroelastic")}     # every other engine: "default"


def coverage_html(records, present, built_utc: str, errors=()) -> tuple:
    """3.340.C3/C4: what this page covers, per engine and variant, with what
    is not run said as such; -> (html, partial)."""
    by: dict = {}
    empty: dict = {}
    for e, _rel, rec in records:
        by.setdefault((e, rec.get("variant", "default")), set()).add(str(rec.get("test", "?")).lower())
        if not rec.get("runs") and not rec.get("bars") and not rec.get("points"):
            # amendment 13 gives some scenes no runs (e.g. G): by design, not failed, pending or met
            empty.setdefault((e, rec.get("variant", "default")), set()).add(str(rec.get("test", "?")).lower())
    rows, partial = [], False
    for e in present:
        want = EXPECTED_VARIANTS.get(e, ("default",))
        have = sorted({v for (e2, v) in by if e2 == e} | set())
        for v in list(want) + [v for v in have if v not in want]:
            done = by.get((e, v), set())
            if not done:
                partial = True
                errd = any(e2 == e for e2, *_ in errors)
                rows.append(f"<tr><td>{esc(e)}</td><td>{esc(v)}</td><td class='notrun' colspan='2'>"
                            + ("not run to a result: an errored run is listed under section 5" if errd
                               else "not run: no record") + "</td></tr>")
                continue
            miss = [t for t in EXPECTED_TESTS if t not in done]
            partial = partial or bool(miss)
            rows.append(f"<tr><td>{esc(e)}</td><td>{esc(v)}</td><td>{esc(', '.join(sorted(done)))}"
                        + "".join(f"<br><i>{esc(t)}: no runs by design (amendment 13 runs no cases there); "
                                  "not failed, not pending, not met</i>"
                                  for t in sorted(empty.get((e, v), ())) if t != "pivot") + "</td>"
                        + (f"<td class='notrun'>not run: {esc(', '.join(miss))}</td>" if miss
                           else "<td class='met'>none</td>") + "</tr>")
    out = ("<h2 id='covers'>What this page covers</h2>"
           f"<p class='asks'>Built {esc(built_utc)} UTC from the records on disk at that time. A variant or "
           "scene with no record is <b>not run</b>: not failed, not met.</p>"
           "<div class='wrap'><table><tr><th>engine</th><th>variant</th><th>scenes recorded</th>"
           "<th>scenes not run</th></tr>" + "".join(rows) + "</table></div>")
    return out, partial


def settings_html(records) -> str:
    rows = {}
    for engine, _rel, rec in records:
        key = (engine, rec.get("variant", "default"))
        rows.setdefault(key, rec)
    if not rows:
        return ""
    out = ["<h2 id='settings'>2. Settings each engine ran with (F1)</h2><div class='wrap'><table>",
           "<tr><th>engine</th><th>variant</th><th>step (ms)</th><th>solver settings</th></tr>"]
    for (engine, variant), rec in sorted(rows.items()):
        out.append(f"<tr><td>{esc(engine)}</td><td>{esc(variant)}</td><td>{float(rec.get('dt') or 0) * 1000:g}</td>"
                   f"<td>{esc(fmt(rec.get('settings') or {}, 300))}</td></tr>")
    out.append("</table></div>")
    return "".join(out)


def stills_html(round_dir: Path) -> str:
    fr = round_dir / "frames"
    if not fr.exists():
        return ""
    figs, total, named = [], 0, []
    for f in sorted(fr.rglob("*")):
        if f.suffix.lower() not in (".png", ".jpg", ".jpeg") or not f.is_file() or f.is_symlink():
            continue
        rel = f.relative_to(fr).as_posix()
        size = f.stat().st_size
        if size <= IMAGE_EMBED_MAX and total + size <= IMAGE_EMBED_TOTAL:
            total += size
            mime = "image/png" if f.suffix.lower() == ".png" else "image/jpeg"
            data = base64.b64encode(f.read_bytes()).decode()
            figs.append(f"<figure><img alt='{esc(rel)}' src='data:{mime};base64,{data}'>"
                        f"<figcaption>{esc(rel)}</figcaption></figure>")
        else:
            named.append(rel)
    if not figs and not named:
        return ""
    s = "<h2 id='stills'>Stills</h2>"
    if figs:
        s += "<div class='stills'>" + "".join(figs) + "</div>"
    if named:
        s += ("<p class='mute'>Too large to embed (open them from the Evaluations tab): "
              + ", ".join(f"<code>{esc(n)}</code>" for n in named) + "</p>")
    return s


def build(round_dir: Path = ROUND, engines=ENGINES, commit: str = "", title: str = "Round 1",
          banner_note: str = "") -> str:
    results = round_dir / "results"
    validate = _load_validator()
    records, errors, invalid, unreadable = read_records(results, validate, round_dir.name)
    answers, artefacts, fu_problem = read_followups(round_dir / "follow-ups.json")
    present = [e for e in engines]
    for e, _rel, *_ in records + errors:
        if e not in present and e != "timed":
            present.append(e)
    bars, meta = collect(records)

    # failures: (engine, group, bar_id) with a failed cell
    cells: dict = {}
    failures, hard = [], []
    for g, by_bar in bars.items():
        for bar_id, by_engine in by_bar.items():
            for e in present:
                if e in by_engine:
                    c = bar_cell(e, bar_id, by_engine[e])
                    cells[(g, bar_id, e)] = c
                    if c.state in ("failed", "mixed"):          # a failed variant needs an answer too
                        failures.append((e, g, bar_id))
                    if c.state == "failed":
                        hard.append((e, g, bar_id))
    for e in present:       # E4 for an engine with no timed record still gets a cell
        for g, by_bar in bars.items():
            for bar_id, by_engine in by_bar.items():
                if bar_id.upper().startswith("E4") and (g, bar_id, e) not in cells:
                    cells[(g, bar_id, e)] = bar_cell(e, bar_id, [])
    unanswered = [(e, g, b) for e, g, b in failures if not find_answer(answers, e, b, g)]

    # errored runs: a test with only an error file is a failure that needs an answer
    error_rows = []
    for e, rel, doc, has_good in errors:
        test = Path(rel).name[:-len(".error.json")]
        if rel.startswith("timed/") or "/" not in rel:
            test = test.split("-", 1)[1] if "-" in test else test          # <engine>-<test>[-variant]
        err_answer = find_answer(answers, e, test, test.split("-", 1)[0].upper())
        error_rows.append((e, rel, scrub(doc.get("error", "")), has_good, err_answer))
    err_unanswered = [r for r in error_rows if r[4] is None]      # an errored re-run is a failure even beside an older good result
    art_unanswered = [a for a in artefacts if not answer_ok(a)]
    n_unanswered = len(unanswered) + len(err_unanswered) + len(art_unanswered) + len(invalid) + len(unreadable)

    parts = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
             f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<meta name='records-digest' content='{records_digest(round_dir)}'>"
             f"<title>Simulator engine re-evaluation, {esc(title)}</title><style>{CSS}</style></head><body>",
             f"<h1>Simulator engine re-evaluation, {esc(title)} (3.332)</h1>",
             "<p>Four physics engines on the CAD Rover and the household hurdles, every sensor on. "
             "Bars were frozen before any run (<code>docs/plans/ros-alignment/3.332-engine-reeval.md</code>). "
             "Raw numbers: <code>results/</code>; videos: <code>videos/&lt;engine&gt;/</code>, "
             "listed in <code>videos.md</code>.</p>"]
    if banner_note:
        parts.append(f"<div class='banner note'>{esc(banner_note)}</div>")
    if not validate:
        parts.append("<div class='banner note'>Records were NOT checked against the schema "
                     "(harness/common.py was not importable here).</div>")
    if fu_problem:
        parts.append(f"<div class='banner'>{esc(fu_problem)}</div>")
    if not (records or errors or invalid or unreadable):
        parts.append("<div class='banner'>No records yet: nothing here has run. Every bar below reads "
                     "<b>not run</b>. This page is the skeleton the round fills in.</div>")
    elif n_unanswered:
        parts.append(f"<div class='banner'><b>Round not done: {n_unanswered} failure"
                     f"{'s' if n_unanswered != 1 else ''} without an answer.</b> "
                     "Every failed bar and suspected harness artefact needs a named follow-up step or a "
                     "written reason (3.332). See the follow-up column and the list at the end.</div>")
    elif failures or error_rows or artefacts:
        parts.append("<div class='banner good'>Every failure below has a follow-up step or a written "
                     "reason.</div>")
    else:
        parts.append("<div class='banner good'>No bar failed in the records read.</div>")
    fps = sorted({str(rec.get("params_fingerprint")) for _e, _r, rec in records})
    if len(fps) > 1:
        parts.append("<div class='banner note'><b>Records disagree on the parameter file</b> "
                     f"({len(fps)} fingerprints: {esc(', '.join(f[:12] for f in fps))}): "
                     "they were not all run on one <code>params.json</code>, so they do not compare.</div>")
    quick = sorted({(e, rec.get("test")) for e, _r, rec in records if rec.get("quick")})
    if quick:
        parts.append(f"<div class='banner note'><b>{len(quick)} record(s) are quick runs</b> (a smoke, not "
                     "the round's real numbers): " + esc(", ".join(f"{e}/{t}" for e, t in quick)) + ".</div>")
    built_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")
    cov_html, partial = coverage_html(records, present, built_utc, errors)
    if partial and (records or errors):
        parts.append("<div class='banner note'><b>PARTIAL page.</b> Some engines, variants or scenes have no "
                     f"record yet (listed under \"What this page covers\"). Built {esc(built_utc)} UTC.</div>")
    parts.append(concepts_html())
    parts.append(cov_html)
    parts.append(settings_html(records))

    # overview: groups x engines
    ran = tests_run(records)
    pivots = pivot_summary(records)

    def roll(g: str, e: str) -> Cell:
        cs = [cells[(g, b, e)] for b in bars.get(g, {}) if (g, b, e) in cells]
        if g == "P" and e in pivots and not any(c.state in ("failed", "mixed") for c in cs):
            ok, tot = pivots[e]
            word = "met" if ok else "failed"
            txt = f"{'met' if ok else 'FAILED'}: {ok} of {tot} points pivot-plausible"
            return Cell(word, txt)
        if not cs:
            return Cell("notrun", "not run")
        states = [c.state for c in cs]
        n_fail = sum(s == "failed" for s in states)
        if n_fail:
            return Cell("failed", f"FAILED {n_fail} of {len(cs)}")
        if "mixed" in states:
            return Cell("mixed", "mixed: some variants failed")
        n_unv = sum(s == "unverified" for s in states)
        if "pending" in states:          # amendment 13: never a pass, never a failure
            return Cell("pending", f"pending: {sum(s == 'pending' for s in states)} of {len(cs)} "
                                   "not met on R1's subset"
                        + (f"; unverified: {n_unv} not checked" if n_unv else ""))
        if n_unv:
            return Cell("unverified", f"unverified: {n_unv} of {len(cs)} not checked")
        if "met" in states:
            return Cell("met", f"met {sum(s == 'met' for s in states)} of {len(cs)}"
                        + (f", {sum(s in ('notrun', 'noncomp') for s in states)} not run"
                           if any(s in ("notrun", "noncomp") for s in states) else ""))
        return Cell(states[0] if states[0] in ("noncomp", "notrun") else "recorded",
                    cs[0].text.split("\n")[0] if states[0] in ("noncomp", "notrun") else "recorded only")

    def verdict(e: str) -> str:
        out_of = sorted({g for (e2, g, _b) in hard if e2 == e and g != "E4"}
                        | ({"P"} if e in pivots and pivots[e][0] == 0 else set()),
                        key=lambda x: GROUP_IDS.index(x) if x in GROUP_IDS else 99)
        e4_fail = any(e2 == e and g == "E4" for (e2, g, _b) in hard)
        missing = [t for t in EXPECTED_TESTS if t not in ran.get(e, set())]
        n_pend = sum(1 for (g, _b, e2), c in cells.items() if e2 == e and c.state == "pending")
        txt = []
        if out_of:
            txt.append("out (" + ", ".join(out_of) + ")")
        n_unv = sum(1 for (g, _b, e2), c in cells.items() if e2 == e and c.state == "unverified")
        if n_unv:
            txt.append(f"unverified: {n_unv} bar(s) not checked (never met)")
        if n_pend:
            txt.append(f"pending: {n_pend} J not met on R1's subset (never ranked on, amendment 13)")
        if e4_fail:
            txt.append("fails E4: out unless every engine fails it")
        if missing:
            txt.append(f"incomplete: {len(EXPECTED_TESTS) - len(missing)} of {len(EXPECTED_TESTS)} tests recorded")
        return "; ".join(txt) or "no bar failed"

    parts.append("<h2 id='overview'>3. Engine against bar</h2>"
                 "<p class='asks'>One line per bar group; the detail, with each bar's numbers, is in "
                 "section 4. The verdict row reads the frozen decision rule mechanically; the round's "
                 "verdict itself is the written one in <code>RESULTS.md</code>.</p>"
                 "<div class='wrap'><table><tr><th>bar group</th>"
                 + "".join(f"<th>{esc(e)}</th>" for e in present) + "</tr>")
    parts.append("<tr><th>verdict (by the rule)</th>" + "".join(
        f"<th>{esc(verdict(e))}</th>" for e in present) + "</tr>")
    for g in GROUP_IDS + (["other"] if "other" in bars else []):
        title_g = GROUP[g][1] if g in GROUP else "Other bars (not in the catalogue)"
        parts.append(f"<tr><td><a href='#g-{esc(g)}'>{esc(title_g)}</a></td>"
                     + "".join(_td(roll(g, e)) for e in present) + "</tr>")
    parts.append("</table></div>")

    # detail per group
    parts.append("<h2 id='bars'>4. Each bar</h2>")
    for g in GROUP_IDS + (["other"] if "other" in bars else []):
        title_g, asks = (GROUP[g][1], GROUP[g][3]) if g in GROUP else (
            "Other bars (not in the catalogue)",
            "Bars a record carries whose id the page does not know. Shown so none is hidden.")
        parts.append(f"<h3 id='g-{esc(g)}'>{esc(title_g)}</h3><p class='asks'>{esc(asks)}</p>")
        by_bar = bars.get(g, {})
        if not by_bar:
            parts.append("<div class='wrap'><table><tr><th>bar</th>"
                         + "".join(f"<th>{esc(e)}</th>" for e in present) + "<th>follow-up</th></tr>"
                         f"<tr><td>{esc(g)}</td>"
                         + "".join("<td class='notrun'>not run</td>" for _ in present)
                         + "<td>-</td></tr></table></div>")
            continue
        parts.append("<div class='wrap'><table><tr><th>bar</th>"
                     + "".join(f"<th>{esc(e)}</th>" for e in present) + "<th>follow-up</th></tr>")
        for bar_id in sorted(by_bar):
            m = meta[(g, bar_id)]
            label = f"<b>{esc(bar_id)}</b>" + (f"<span class='tag'>{esc(m['kind'])}</span>" if m["kind"] else "")
            if m["threshold"]:
                label += f"<br><small>{esc(fmt(m['threshold'], 200))}</small>"
            if m["cites"]:
                label += f"<br><small>evidence: {esc(fmt(m['cites'], 120))}</small>"
            tds, ups = [], []
            for e in present:
                c = cells.get((g, bar_id, e))
                if c is None:
                    tds.append("<td class='notrun'>not run</td>")
                    continue
                tds.append(_td(c))
                if c.state in ("failed", "mixed"):
                    a = find_answer(answers, e, bar_id, g)
                    ups.append(f"<b>{esc(e)}</b>: " + (esc(answer_text(a)) if a
                                                        else "<b>NO ANSWER (round not done)</b>"))
            parts.append(f"<tr><td>{label}</td>{''.join(tds)}<td>{'<br>'.join(ups) if ups else '-'}</td></tr>")
        parts.append("</table></div>")

    if error_rows or invalid or unreadable:
        parts.append("<h2 id='errors'>5. Runs that did not produce a result</h2><div class='wrap'><table>"
                     "<tr><th>engine</th><th>run</th><th>what happened</th><th>follow-up</th></tr>")
        for e, rel, err, has_good, ans in error_rows:
            what = err or "(no message)"
            if has_good:
                what += "  [an older good result sits beside it: this run still failed]"
            fu = esc(answer_text(ans)) if ans else "<b>NO ANSWER (round not done)</b>"
            parts.append(f"<tr><td>{esc(e)}</td><td>{esc(rel)}</td><td class='failed'>"
                         f"{esc(what)}</td><td>{fu}</td></tr>")
        for rel, probs in invalid:
            parts.append(f"<tr><td>?</td><td>{esc(rel)}</td><td class='failed'>does not match schema r1/1: "
                         f"{esc('; '.join(probs))}</td><td><b>NO ANSWER (round not done)</b></td></tr>")
        for rel in unreadable:
            parts.append(f"<tr><td>?</td><td>{esc(rel)}</td><td class='failed'>unreadable JSON</td>"
                         "<td><b>NO ANSWER (round not done)</b></td></tr>")
        parts.append("</table></div>")

    if artefacts:
        parts.append("<h2 id='artefacts'>6. Suspected harness artefacts</h2><div class='wrap'><table>"
                     "<tr><th>engine</th><th>what</th><th>follow-up</th></tr>")
        for a in artefacts:
            ok = answer_ok(a)
            parts.append(f"<tr><td>{esc(a.get('engine', '?'))}</td><td>{esc(a.get('what', ''))}</td>"
                         f"<td>{esc(answer_text(a)) if ok else '<b>NO ANSWER (round not done)</b>'}</td></tr>")
        parts.append("</table></div>")

    if unanswered or err_unanswered:
        parts.append("<h2 id='open'>Failures without an answer</h2><ul>"
                     + "".join(f"<li>{esc(e)}: {esc(b)}</li>" for e, _g, b in unanswered)
                     + "".join(f"<li>{esc(r[0])}: {esc(r[1])} (errored)</li>" for r in err_unanswered)
                     + "</ul>")
    parts.append(sections_html(results))
    parts.append(stills_html(round_dir))
    runs = sorted({(e, rec.get("variant", "default"), rec.get("test"), rec.get("wall_s"), rec.get("timed"),
                    rec.get("commit")) for e, _r, rec in records}, key=lambda r: tuple(str(x) for x in r))
    if runs:
        parts.append("<details><summary>Every record read (" + str(len(runs)) + ")</summary><div class='wrap'>"
                     "<table><tr><th>engine</th><th>variant</th><th>test</th><th>wall s</th><th>timed</th>"
                     "<th>commit</th></tr>"
                     + "".join(f"<tr><td>{esc(e)}</td><td>{esc(v)}</td><td>{esc(t)}</td>"
                               f"<td>{esc(fmt(w))}</td><td>{esc(fmt(tm))}</td><td>{esc(c or '')}</td></tr>"
                               for e, v, t, w, tm, c in runs) + "</table></div></details>")
    parts.append(f"<p><small>Built from the records under <code>{esc(round_dir.name)}/results/</code>"
                 + (f" at commit {esc(commit)}" if commit else "")
                 + ". The plan's 3.332 file has the frozen bars and the decision rule.</small></p>"
                 "</body></html>")
    html_out = "\n".join(p for p in parts if p)
    return html_out


# -- made-up records, for the page's own tests and a demo ---------------------------

def fake_records(out: Path) -> None:
    """Write records that match schema.json under `out` (a `results/` directory):
    four engines, most bars met, a failure answered, a failure not, a mixed
    cell, a timed E4, a quick run, an errored run. Numbers are invented; the
    page built from them is a demo, never uploaded."""
    def rec(engine, test, bars, variant="default", timed=False, quick=False, notes=None, pts=None):
        d = {"schema": "r1/1", "round": "R1", "engine": engine, "variant": variant, "test": test,
             "commit": "0123456789ab", "params_fingerprint": "fake", "settings": {"variant": variant, "dt": 0.002},
             "dt": 0.002, "quick": quick, "timed": timed, "wall_s": 12.5, "points": pts or [],
             "runs": [], "bars": bars, "pass": None}
        if notes:
            d["notes"] = notes
        p = out / engine / f"{test}{'' if variant == 'default' else '-' + variant}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, indent=1))

    def bar(kind, ok, value=None, thr="", **kw):
        d = {"kind": kind, "pass": ok}
        if value is not None:
            d["value"] = value
        if thr:
            d["threshold"] = thr
        d.update(kw)
        return d

    for engine in ENGINES:
        pts = [{"id": f"p{i}", "point": {"kv": k}, "plausible": k > 1} for i, k in enumerate((1, 10, 50))]
        rec(engine, "pivot", {"P.plausible": bar("gate", True, "2 of 3")}, pts=pts)
        rec(engine, "H1", {"H1.edge12": bar("J", engine != "genesis", "crossed 5/5, held 4/5",
                                            "12 mm edge crossed in 4 of 5 seeds at 0.3 m/s or slower",
                                            points_met=["p1"] if engine != "genesis" else [],
                                            cites="3.230.A2"),
                           "H1.holdspeed": bar("R", None, {"0.12": 0.35})})
        rec(engine, "H3", {"H3.board": bar("J", engine != "chrono", "stall 0.8 cm",
                                           "the Rover stalls with 80 % slip while the board moves under 5 cm",
                                           outside_P={"kv": 100} if engine == "chrono" else None)})
        rec(engine, "e2", {"E2.signals": bar("gate", True, "all produced")})
        rec(engine, "h12", {"H12.blowup": bar("gate", True, "none in 600 runs"),
                            "H12.depth": bar("gate", engine != "genesis", "0.4 mm" if engine != "genesis" else "1.8 mm")})
    rec("drake", "H8", {"H8.legs": bar("J", True, "wedged 4/5")}, variant="point")
    rec("drake", "H8", {"H8.legs": bar("J", False, "wedged 1/5")}, variant="hydroelastic")
    rec("mujoco", "H11", {"E4.rtf": bar("gate", True, 3.4, "RTF >= 2")}, timed=True)
    rec("drake", "H11", {"E4.rtf": bar("gate", False, 0.9, "RTF >= 2")}, timed=True)
    rec("genesis", "H11", {"E4.rtf": bar("gate", True, 2.6, "RTF >= 2")}, timed=False)
    rec("genesis", "e5", {"E5.faults": bar("gate", True, "all apply")}, quick=True)
    err = out / "chrono" / "e7.error.json"
    err.write_text(json.dumps({"error": "pychrono import failed in /root/.engines/mamba/envs/chrono/lib/x.so"}))
    (out.parent / "follow-ups.json").write_text(json.dumps({
        "answers": [{"engine": "genesis", "bar": "H1.edge12", "step": "3.332.R2", "reason": None},
                    {"engine": "genesis", "bar": "H12.depth", "step": None, "reason": None},
                    {"engine": "drake", "bar": "E4.rtf", "step": None,
                     "reason": "slow by design; R2 re-times it at the narrowed point"}],
        "artefacts": [{"engine": "genesis", "what": "the board's step looks like a harness artefact",
                       "step": None, "reason": "checked: the motor law is the engine's own"}]}))


def git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=HERE, capture_output=True,
                              text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--round-dir", type=Path, default=ROUND, help="R1 (default) or R2's folder")
    ap.add_argument("--title", default="Round 1")
    ap.add_argument("--fake", type=Path, metavar="OUT.html",
                    help="build from made-up records into this file (a demo, never uploaded)")
    a = ap.parse_args(argv)
    if a.fake:
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            rd = Path(t) / "R1"
            fake_records(rd / "results")
            a.fake.write_text(build(rd, banner_note="DEMO: invented records, not a result of any engine.",
                                    commit=git_head(), title=a.title))
        print(a.fake)
        return 0
    out = a.round_dir / "results.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(a.round_dir, commit=git_head(), title=a.title))
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
