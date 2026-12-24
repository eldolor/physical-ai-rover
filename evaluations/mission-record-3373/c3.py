# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.C criterion C3: a finished record reaches the store whole with one
command; one cut by a restart is marked unfinished, never lost.

    python evaluations/mission-record-3373/c3.py desktop --work DIR [--house H]
    python evaluations/mission-record-3373/c3.py compare --name ID --source-list F --store-list F --manifest F

`desktop` runs the two missions on this machine (robot server, brain and the
stand-in local VLM of tests/demo_local_tier.py; the cloud at a dead address:
no paid call), both servers logging to one file as on the board, SIGKILLs
both servers in the second, starts them again, and collects into a directory.
`compare` is the board part's check: a listing taken on the board (`find -type
f -printf '%s %P\n'`) against `aws s3 ls --recursive`, both taken apart from
the collector. Both add counts only to c3.json: no frame, scan or map.
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests import demo_local_tier as lt          # noqa: E402

OUT = Path(__file__).with_name("c3.json")
TOOL = str(ROOT / "tools/rover/mission_collect.py")
LIMIT_S = 300


def listing(d: Path) -> dict:
    """What `find` sees, not the collector."""
    out = subprocess.run(["find", str(d), "-type", "f", "-printf", "%s %P\n"],
                         capture_output=True, text=True, check=True).stdout
    return {rel: int(size) for size, rel in (x.split(" ", 1) for x in out.splitlines())}


def verdict(source: dict, store: dict, manifest: dict) -> dict:
    """Count and bytes: the record against the source, all of it against the
    manifest. `collected.json` is the collector's own and not counted."""
    held = {k: v for k, v in store.items() if k != "collected.json"}
    record = {k: v for k, v in held.items() if not k.startswith(("logs/", "what-i-saw/"))}
    return {"source_files": len(source), "source_bytes": sum(source.values()),
            "store_record_files": len(record), "store_record_bytes": sum(record.values()),
            "store_files": len(held), "store_bytes": sum(held.values()),
            "manifest_files": manifest["files"], "manifest_bytes": manifest["bytes"],
            "state": manifest["state"], "unfinished": manifest["unfinished"], "why": manifest["why"],
            "equal": record == source and len(held) == manifest["files"]
            and sum(held.values()) == manifest["bytes"]}


def log_servers(text: str) -> dict:
    names = [x.split(" ", 3)[2] for x in text.splitlines() if " mission=" in x]
    return {"robot": sum(n.startswith("robot") for n in names),
            "brain": sum(n.startswith(("control", "brain")) for n in names)}


class Stack:
    def __init__(self, house, records, log):
        self.robot_p, self.brain_p, self.vlm_p = lt.free_port(), lt.free_port(), lt.free_port()
        self.log = log
        self.env = {k: v for k, v in os.environ.items() if k not in
                    ("APP_SHARED_SECRET", "LOCAL_SECRET", "LOCAL_VLM_SECRET", "MISSION_RECORD")}
        self.env.update(SIM_MAP=house, PICAR_LOG_LEVEL="INFO", METRICS_URL="", INVENTORY_BUCKET="",
                        MISSION_RECORD_DIR=str(records), WHAT_I_SAW_DIR=str(records.parent / "what-i-saw"),
                        VISION_URL=lt.DEAD_URL, ROBOT_URL=f"http://127.0.0.1:{self.robot_p}",
                        LOCAL_VLM_URL=f"http://127.0.0.1:{self.vlm_p}")
        self.vlm = self._start("-c", lt.SERVICE, str(self.vlm_p), "yes", "no")
        self.servers = []

    def _start(self, *args):
        with open(self.log, "a") as f:
            return subprocess.Popen([lt.PY, *args], cwd=lt.ROOT, env=self.env, stdout=f,
                                    stderr=subprocess.STDOUT)

    def up(self):
        self.servers = [self._start("-m", "uvicorn", app, "--port", str(port), "--host", "127.0.0.1",
                                    "--log-level", "warning")
                        for app, port in (("robot.server:app", self.robot_p),
                                          ("control.brain_server:app", self.brain_p))]
        lt.wait(f"http://127.0.0.1:{self.vlm_p}", ok=lambda r: r.json().get("ready"))
        lt.wait(f"http://127.0.0.1:{self.robot_p}")
        lt.wait(f"http://127.0.0.1:{self.brain_p}")
        return httpx.Client(base_url=f"http://127.0.0.1:{self.brain_p}", timeout=60)

    def down(self, sig=signal.SIGTERM, all_=False):
        for p in self.servers + ([self.vlm] if all_ else []):
            p.send_signal(sig)
        for p in self.servers + ([self.vlm] if all_ else []):
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()


def start(brain, target) -> str:
    r = brain.post("/mission/start", json={"target_object": target, "policy": "tiered",
                                           "mission_time_limit_s": LIMIT_S})
    r.raise_for_status()
    for _ in range(50):
        rec = brain.get("/mission/status").json().get("record") or {}
        if rec.get("dir"):
            return Path(rec["dir"]).name
        time.sleep(0.1)
    raise RuntimeError("the mission has no record")


def desktop(args) -> dict:
    work = Path(args.work).resolve()
    records, store, log = work / "recordings" / "missions", work / "store", work / "stack.log"
    records.mkdir(parents=True)

    def collect(*ids):
        r = subprocess.run([sys.executable, TOOL, "collect", *[x for i in ids for x in ("--id", i)],
                            "--source", str(records), "--log", str(log), "--to", str(store),
                            "--staging", str(work / "staging")], capture_output=True, text=True)
        print(r.stdout + r.stderr, flush=True)
        return r
    out = {"house": args.house, "revision": subprocess.run(
        ["git", "rev-parse", "--short=9", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()}
    stack = Stack(args.house, records, log)
    try:
        brain = stack.up()
        whole = start(brain, "red backpack")
        while brain.get("/mission/status").json().get("running"):
            time.sleep(0.5)
        out["whole_outcome"] = brain.get("/mission/status").json().get("outcome")
        time.sleep(62)                                  # the settle
        source = listing(records / whole)
        r = collect(whole)
        out["1_whole"] = {"exit": r.returncode, **verdict(
            source, listing(store / whole), json.loads((store / whole / "collected.json").read_text())),
            "log_lines": log_servers((store / whole / "logs/process.log").read_text())}

        cut = start(brain, "refrigerator")
        time.sleep(4)
        running = brain.get("/mission/status").json().get("running")
        r = collect(cut)
        out["3_running"] = {"was_running": running, "exit": r.returncode, "said": "running" in r.stdout,
                            "sent": len(listing(store / cut)) if (store / cut).is_dir() else 0,
                            "still_running": brain.get("/mission/status").json().get("running")}
        stack.down(signal.SIGKILL)
        stack.up()
        time.sleep(122)                                 # the quiet
        source = listing(records / cut)
        rows = (records / cut / "trace.jsonl").read_text()
        r = collect(cut)
        out["2_cut"] = {"exit": r.returncode, "end_rows": rows.count('"kind": "end"'), **verdict(
            source, listing(store / cut), json.loads((store / cut / "collected.json").read_text())),
            "source_kept": listing(records / cut) == source}
        before = listing(store)
        r = collect(whole, cut)
        out["4_again"] = {"exit": r.returncode, "said_0_sent": r.stdout.count("0 files sent"),
                          "store_same": listing(store) == before}
    finally:
        stack.down(all_=True)
    a, b, c, d = (out[k] for k in ("1_whole", "2_cut", "3_running", "4_again"))
    out["met"] = bool(
        a["exit"] == 0 and a["equal"] and not a["unfinished"] and all(a["log_lines"].values())
        and b["exit"] == 0 and b["equal"] and b["unfinished"] and b["end_rows"] == 0 and b["source_kept"]
        and c["was_running"] and c["still_running"] and c["sent"] == 0 and c["said"]
        and d["exit"] == 0 and d["said_0_sent"] == 2 and d["store_same"])
    return out


def compare(args) -> dict:
    source = {rel: int(size) for size, rel in
              (x.split(" ", 1) for x in Path(args.source_list).read_text().splitlines())}
    mark, store = f"missions/{args.name}/", {}
    for x in Path(args.store_list).read_text().splitlines():
        _, _, size, key = x.split(None, 3)
        store[key.split(mark, 1)[1]] = int(size)
    return verdict(source, store, json.loads(Path(args.manifest).read_text()))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="verb", required=True)
    d = sub.add_parser("desktop")
    d.add_argument("--work", required=True)
    d.add_argument("--house", default="scaled_house")
    c = sub.add_parser("compare")
    for name in ("--name", "--source-list", "--store-list", "--manifest"):
        c.add_argument(name, required=True)
    args = ap.parse_args()
    if args.verb == "compare":
        print(json.dumps(compare(args), indent=1))
        return
    got = desktop(args)
    print(json.dumps(got, indent=1))
    both = json.loads(OUT.read_text()) if OUT.exists() else {}
    both.setdefault("desktop", []).append(got)
    OUT.write_text(json.dumps(both, indent=1) + "\n")


if __name__ == "__main__":
    main()
