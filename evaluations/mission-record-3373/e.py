# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.E criterion C6: two models judge the same 5 simulator missions.

    python evaluations/mission-record-3373/e.py --records <3.373-f2 dir> --work <dir outside the tree>
    ... --pay --shots <dir>       PAID: only after the user's yes; needs AWS_PROFILE

Without --pay it copies the 5 records to --work, starts the walks service on
them and reads the free estimate: no model is asked. With --pay it drives the
Lab's own card in a browser at 390 px, as a person would: tick both models,
Judge, read the confirm, press Cancel once (the first mission), then Judge.
A model that missed steps is asked once more, as the plan says.

The cap: a request is charged to the ledger at the ceiling its confirm named,
and the ledger saved to --out, just before Judge is pressed in the confirm. One
that would pass the cap is not sent. Anything unexpected (a refusal, a lost
answer, an error that is not an unusable reply) stops the run, to be read
before more is sent. A second run with the same --work and --out goes on from
there: only a model with no stored score is asked, within the same two tries.
Counts
and scores go to e.json, never a frame, a map or a model's words.
"""

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from control import admin_prices                                                      # noqa: E402

CAP_USD = 5.00
MODELS = ["us.anthropic.claude-opus-5-5", "us.openai.gpt-6-astra"]
MISSIONS = ["20261223T173655.823777Z-red_backpack", "20261223T195028.132577Z-desk",
            "20261223T223016.088462Z-bed", "20261224T015844.730398Z-toilet",
            "20261224T040415.595807Z-survey"]
PHONE = {"width": 390, "height": 844}


def hashes(d: Path) -> str:
    """One hash over the record's own files, a judge's left out."""
    h = hashlib.sha256()
    for p in sorted(x for x in d.rglob("*") if x.is_file() and not x.name.startswith("judge-")):
        h.update(str(p.relative_to(d)).encode() + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def billed(judge: dict) -> float:
    """What a judge's reported tokens cost. GPT-6 Astra's usage may leave its
    image tokens out (3.80.Q), so this is what was reported, not a bill."""
    pin, pout = admin_prices.price_of(judge["model_id"])
    return (judge["usage"]["input_tokens"] * pin + judge["usage"]["output_tokens"] * pout) / 1e6


def brief(state: dict) -> dict:
    return {"steps": state["steps"], "no_model": {k: state["card"][k] for k in ("score", "verdict", "not_scored")},
            "judges": [{**{k: j[k] for k in ("model_id", "version", "asked", "answered", "sensible", "score",
                                             "verdict", "sample", "usage", "stale")},
                        "said": [s.get("sensible") for s in j["steps"]],
                        "errors": [s["error"].split(":")[0] for s in j["steps"] if "error" in s]} for j in state["judges"]],
            "agreement": state["agreement"]}


def ask(page, models, charge=None) -> str:
    """Tick `models`, press Judge, and answer the confirm: Cancel, or with
    `charge` (called just before) Judge. Returns the confirm's own words."""
    card = page.locator("#judged")
    for box in card.locator("input[type=checkbox]").all():
        box.set_checked(box.get_attribute("value") in models)
    card.locator("button.btn-judge").click()
    page.locator("#confirm").wait_for(state="visible", timeout=30_000)
    words = page.locator("#confirm-body").inner_text()
    if charge is None:
        page.click("#confirm-cancel")
        page.wait_for_timeout(1500)
    else:
        charge(words)
        page.click("#confirm-ok")
        card.locator(".status.ok, .status.err").wait_for(timeout=420_000)
    return words


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--port", type=int, default=18373)
    ap.add_argument("--pay", action="store_true")
    ap.add_argument("--shots", type=Path)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("e.json"))
    args = ap.parse_args()
    if args.work.resolve().is_relative_to(ROOT):
        ap.error("--work goes outside the tree")
    if args.pay and (not os.environ.get("AWS_PROFILE") or not args.shots):
        ap.error("--pay needs AWS_PROFILE and --shots")
    for m in MISSIONS:
        meta = json.loads((args.records / m / "meta.json").read_text())
        assert str(meta["body"]).startswith("sim:"), f"{m} is not a simulator record"
        if not (args.work / m).exists():
            shutil.copytree(args.records / m, args.work / m)
    with socket.socket() as probe:       # an earlier run's server may still be asking
        if probe.connect_ex(("127.0.0.1", args.port)) == 0:
            raise SystemExit(f"port {args.port} is in use: stop that server first")
    pid = args.work / "server.pid"       # and one that closed its port may still be asking
    if pid.exists() and Path(f"/proc/{pid.read_text()}").exists():
        raise SystemExit(f"an earlier run's server (pid {pid.read_text()}) is alive: wait for it")
    log = open(args.work / "server.log", "a")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "MISSION_RECORD_DIR": str(args.work.resolve()),
           "WALK_JUDGE_ENABLED": "1", "RECORDING_BACKEND": "local"}
    env.pop("APP_SHARED_SECRET", None)
    if not args.pay:
        env.update(AWS_ACCESS_KEY_ID="none", AWS_SECRET_ACCESS_KEY="none")      # cannot spend
        env.pop("AWS_PROFILE", None)
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "control.admin_server:app", "--host",
                               "127.0.0.1", "--port", str(args.port)], cwd=args.work, env=env,
                              stdout=log, stderr=log)
    pid.write_text(str(server.pid))
    base = f"http://127.0.0.1:{args.port}"
    try:
        for _ in range(120):
            try:
                httpx.get(base + "/health", timeout=2)
                break
            except httpx.TransportError:
                time.sleep(0.5)
        named = {}
        for m in MISSIONS:
            e = httpx.get(f"{base}/recording/missions/{m}/judges/estimate", params={"model_id": MODELS},
                          timeout=60).raise_for_status().json()
            named[m] = {x["judge_model_id"]: x["usd"] for x in e["estimates"]}
            print(m, e["steps"], "steps", e["calls"], "calls", named[m])
        total = sum(sum(v.values()) for v in named.values())
        print(f"named in all: ${total:.2f}, cap ${CAP_USD:.2f}")
        if args.pay:
            pay(args, base, named)
    finally:
        server.terminate()
        server.wait(360)                 # it finishes a request in flight: 240 s and a 90 s read


def pay(args, base, named):
    from playwright.sync_api import sync_playwright
    out = {"source": "the desktop simulator, 5 of C4's second run's records", "models": MODELS,
           "cap_usd": CAP_USD, "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "ledger_usd": 0.0, "reported_usd": 0.0, "missions": []}
    if args.out.exists():
        out = json.loads(args.out.read_text())
    elif any(args.work.glob("*/judge-*")):
        raise SystemExit("--work holds judges and --out does not say what they cost")
    rows = out["missions"]

    def save():
        part = args.out.with_suffix(".part")
        part.write_text(json.dumps(out, indent=1) + "\n")
        os.replace(part, args.out)       # never half a ledger

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(viewport=PHONE).new_page()
        posts = []
        page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
        for m in MISSIONS:
            d = args.work / m
            row = next((r for r in rows if r["mission"] == m), None)
            if row is None:
                row = {"mission": m, "record_hash": hashes(d), "tries": [], "done": False}
                rows.append(row)
            if row["done"]:
                continue
            page.goto(base + "/lab", wait_until="load")
            page.evaluate("""(id) => {
              const el = document.createElement("section");
              el.className = "panel"; el.id = "judged";
              document.querySelector("#panel-walks").prepend(el);
              return Lab.missionJudges(el, id);
            }""", m)
            if m == MISSIONS[0] and "cancel" not in row:
                n = len(posts)
                row["cancel"] = {"confirm": ask(page, MODELS), "requests_sent": len(posts) - n,
                                 "files": len(list(d.glob("judge-*")))}

            def look():
                return httpx.get(f"{base}/recording/missions/{m}/judges", timeout=60).raise_for_status().json()

            def stamps(state):
                return {j["model_id"]: j["judged_at"] for j in state["judges"]}

            def fill(state):                 # what the last try stored, by the files it wrote
                last = row["tries"][-1]
                got = [j for j in state["judges"] if j["model_id"] in last["asked"]
                       and j["judged_at"] != last["before"].get(j["model_id"])]
                spent = sum(billed(j) for j in got)
                out["reported_usd"] = round(out["reported_usd"] + spent, 4)
                last.update(reported_usd=round(spent, 4), wrote=[j["model_id"] for j in got], **brief(state))
                save()
                errors = {s["error"].split(":")[0] for j in got for s in j["steps"] if "error" in s}
                if len(got) < len(last["asked"]) or errors - {"unusable reply"} or not all(
                        j["answered"] for j in got):
                    raise SystemExit(f"{m}: stopped, read this first. Wrote {last['wrote']}, errors "
                                     f"{sorted(errors)}, card {last.get('status')!r}, "
                                     f"ledger ${out['ledger_usd']:.2f}")

            state = look()
            if row["tries"] and "judges" not in row["tries"][-1]:
                fill(state)                  # an earlier run stopped before it could read this
            capped = False
            while len(row["tries"]) < 2:     # once, and once more for a model that missed steps
                want = [x for x in MODELS if not any(j["model_id"] == x and j["score"] is not None
                                                     for j in state["judges"])]
                if not want:
                    break
                ceiling = sum(named[m][x] for x in want)
                if out["ledger_usd"] + ceiling > CAP_USD:
                    capped = True
                    break

                def charge(words):
                    out["ledger_usd"] = round(out["ledger_usd"] + ceiling, 4)
                    row["tries"].append({"asked": want, "named_usd": round(ceiling, 4), "confirm": words,
                                         "before": stamps(state)})
                    save()
                t = time.time()
                ask(page, want, charge)
                row["tries"][-1].update(seconds=round(time.time() - t, 1),
                                        status=page.locator("#judged .status").inner_text())
                state = look()
                fill(state)
            if capped:
                save()
                raise SystemExit(f"{m}: stopped at the cap, ledger ${out['ledger_usd']:.2f}")
            if len([j for j in state["judges"] if j["model_id"] in MODELS and j["score"] is not None]) < 2:
                raise SystemExit(f"{m}: no score after two tries, so C6 is failed. Nothing more is asked.")
            row["record_unchanged"] = hashes(d) == row["record_hash"]
            page.locator("#judged").screenshot(path=str(args.shots / f"e-{MISSIONS.index(m) + 1}.png"))
            row["card_text"] = page.locator("#judged").inner_text().split("A judge's score")[0].split("\n")
            row["done"] = True
            save()
            print(m, row["tries"][-1]["agreement"] if row["tries"] else "not asked", f"ledger ${out['ledger_usd']:.2f}")
        browser.close()


if __name__ == "__main__":
    main()
