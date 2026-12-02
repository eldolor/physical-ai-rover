# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.70.S6 R1 and R2 (docs/plans/ros-alignment/3.70-survey-and-mission-ends.md,
"S6: how R1-R3 are measured"): the tiered room source on 3.54's real frames,
the cloud tier played from each frame's recorded `room_guess` (no paid call).

    python -m tools.clip_rooms_fewshot embed --root <recordings> --device cpu --out emb.npz
    python evaluations/survey-370/s6_r1r2.py fit emb.npz   # (accept, margin) on the 10 non-cloud walks
    python evaluations/survey-370/s6_r1r2.py run emb.npz ACCEPT MARGIN [out.json]

The module has no model import: it reads the embeddings `embed` wrote.
"""

import json
import sys
from pathlib import Path
from typing import Optional

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from brain.room_labels import (FewShotRooms, TieredRoomSource, UNABLE,  # noqa: E402
                               ROOM_CLIP_EXAMPLES, ROOM_LOCAL_MAX_UNABLE)
from tools.clip_rooms_fewshot import (K_PRIMARY, ROOMS, cloud_room,  # noqa: E402
                                      leave_one_walk_out)

CLOUD_ACCURACY = 0.884          # 3.54's, on the 189 mapped frames
R1_BAR = CLOUD_ACCURACY - 0.05
R2_BAR = 0.20


def load(path: str):
    data = np.load(path)
    meta = json.loads(str(data["meta"]))
    return meta["rows"], data["emb"]


def scored_rows(rows) -> list:
    return [i for i, r in enumerate(rows) if r["label"] in ROOMS]


def cloud_walks(rows) -> list:
    """Walks with a recorded cloud answer on any decided frame."""
    return sorted({rows[i]["walk"] for i in scored_rows(rows)
                   if rows[i]["cloud_raw"] is not None})


def held_out_scores(rows, emb, walks_out) -> list:
    """For frames of `walks_out`-excluded walks: LOWO K=10 centroids as in
    3.54 -> (label, best room, best score, margin to the runner-up)."""
    idx = [i for i in scored_rows(rows) if rows[i]["walk"] not in walks_out]
    sub = [rows[i] for i in idx]
    e = emb[idx]
    out = []
    for walk in sorted({r["walk"] for r in sub}):
        cents = []
        for room in ROOMS:
            pool = [j for j, r in enumerate(sub) if r["walk"] != walk and r["label"] == room]
            if pool:
                from tools.clip_rooms_fewshot import centroid, pick_evenly
                cents.append((room, centroid(e[pick_evenly(pool, K_PRIMARY)])))
        for j, r in enumerate(sub):
            if r["walk"] == walk:
                sc = sorted(((float(c @ e[j]), room) for room, c in cents), reverse=True)
                out.append((r["label"], sc[0][1], sc[0][0], sc[0][0] - sc[1][0]))
    return out


def fit(rows, emb) -> dict:
    cw = set(cloud_walks(rows))
    held = held_out_scores(rows, emb, cw)
    grid = []
    for a in np.arange(0.50, 0.9801, 0.01):
        for mg in np.arange(0.0, 0.1001, 0.01):
            ans = [(lab, best) for lab, best, s, m in held if s >= a - 1e-9 and m >= mg - 1e-9]
            if ans:
                acc = sum(lab == best for lab, best in ans) / len(ans)
                grid.append({"accept": round(float(a), 2), "margin": round(float(mg), 2),
                             "answered": len(ans), "share": round(len(ans) / len(held), 4),
                             "accuracy": round(acc, 4)})
    ok = [g for g in grid if g["accuracy"] >= CLOUD_ACCURACY and g["share"] >= 0.10]
    if ok:
        pick, rule = max(ok, key=lambda g: (g["answered"], -g["accept"])), "most answered with accuracy >= 88.4%"
    else:
        ok = [g for g in grid if g["share"] >= 0.30]
        pick, rule = max(ok, key=lambda g: (g["accuracy"], g["answered"])), "fallback: best accuracy with >= 30% answered"
    return {"frames": len(held), "walks_used": len({rows[i]["walk"] for i in scored_rows(rows)} - cw),
            "rule": rule, "pick": pick}


def seeds_from_other_walks(rows, emb, walk: str, k: int = ROOM_CLIP_EXAMPLES) -> dict:
    from tools.clip_rooms_fewshot import pick_evenly
    out = {}
    for room in ROOMS:
        pool = [i for i in scored_rows(rows) if rows[i]["walk"] != walk and rows[i]["label"] == room]
        out[room] = [emb[i] for i in pick_evenly(pool, k)]
    return out


def run_walk(rows, emb, walk: str, accept: float, margin: float, seeded: bool,
             every: int = 1, min_rooms: int = 2) -> dict:
    idx = [i for i in scored_rows(rows) if rows[i]["walk"] == walk
           and rows[i]["cloud_raw"] is not None and cloud_room(rows[i]["cloud_raw"])]
    idx = sorted(idx, key=lambda i: rows[i]["frame"])[::every]
    store = FewShotRooms(accept=accept, margin=margin, min_rooms=min_rooms)
    if seeded:
        for room, vs in seeds_from_other_walks(rows, emb, walk).items():
            for v in vs:
                store.add(room, v)
    state = {}

    def embed(f):
        return emb[f["i"]]

    def cloud(f):
        return cloud_room(rows[f["i"]]["cloud_raw"])

    src = TieredRoomSource(embed, cloud, local=None, store=store)
    n = answered = right = cloud_asks = clip_asks = unable = 0
    live = live_unable = live_wrong = 0     # asks while tier 1 had >= min_rooms rooms
    run = 0
    for i in idx:
        n += 1
        is_live = len(store.examples) >= min_rooms
        name, tier = src.ask({"i": i}, run >= ROOM_LOCAL_MAX_UNABLE)
        live += is_live
        if name is UNABLE:
            live_unable += is_live
            unable += 1
            run += 1
            continue
        run = 0
        answered += 1
        right += name == rows[i]["label"]
        cloud_asks += tier == "cloud"
        clip_asks += tier == "clip"
        live_wrong += is_live and tier == "clip" and name != rows[i]["label"]
    return {"walk": walk, "asks": n, "answered": answered, "right": right,
            "cloud": cloud_asks, "clip": clip_asks, "unable": unable,
            "live": live, "live_unable": live_unable, "live_clip_wrong": live_wrong}


def pool(rows_) -> dict:
    t = {k: sum(r[k] for r in rows_) for k in ("asks", "answered", "right", "cloud", "clip", "unable",
                                      "live", "live_unable", "live_clip_wrong")}
    t["accuracy"] = round(t["right"] / t["answered"], 4) if t["answered"] else None
    t["cloud_share"] = round(t["cloud"] / t["asks"], 4) if t["asks"] else None
    t["live_unable_rate"] = round(t["live_unable"] / t["live"], 4) if t["live"] else None
    t["unanswered_share"] = round(1 - t["answered"] / t["asks"], 4) if t["asks"] else None
    return t


def run(rows, emb, accept: float, margin: float) -> dict:
    walks = cloud_walks(rows)
    out = {"accept": accept, "margin": margin, "cloud_walks": walks}
    for name, kw in (("A_cold", dict(seeded=False)), ("B_seeded", dict(seeded=True)),
                     ("A_cold_every3", dict(seeded=False, every=3)),
                     ("B_seeded_every3", dict(seeded=True, every=3)),
                     ("A_cold_minrooms1", dict(seeded=False, min_rooms=1))):
        per = [run_walk(rows, emb, w, accept, margin, **kw) for w in walks]
        out[name] = {"pooled": pool(per), "walks": per}
    a, b = out["A_cold"]["pooled"], out["B_seeded"]["pooled"]
    out["R1"] = {"bar": round(R1_BAR, 4), "A": a["accuracy"], "B": b["accuracy"],
                 "met": bool(a["accuracy"] is not None and b["accuracy"] is not None
                             and a["accuracy"] >= R1_BAR and b["accuracy"] >= R1_BAR)}
    out["R2"] = {"bar": R2_BAR, "A": a["cloud_share"], "B": b["cloud_share"],
                 "met": bool(a["cloud_share"] is not None and a["cloud_share"] <= R2_BAR)}
    return out


def main(argv):
    if len(argv) < 2 or argv[0] not in ("fit", "run"):
        sys.exit(__doc__)
    rows, emb = load(argv[1])
    if argv[0] == "fit":
        print(json.dumps(fit(rows, emb), indent=1))
        return
    result = run(rows, emb, float(argv[2]), float(argv[3]))
    text = json.dumps(result, indent=1)
    if len(argv) > 4:
        Path(argv[4]).write_text(text)
    print(text)


if __name__ == "__main__":
    main(sys.argv[1:])
