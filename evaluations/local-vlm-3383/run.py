# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/local-vlm-3383/run.py

3.383.A: one runner for every candidate row. Asks one pinned frame set (D, T
or S1) in one form (`forms3383.FORMS`) through one runtime and appends one
JSONL row per frame. Resumable: a key already in the file is skipped. Local
weights and local servers only; no frame leaves the machine it runs on.

Runtimes:

* `torch`   -- HF transformers on this machine (`--model` a weights dir).
               Token probabilities, greedy, stops at the deciding token.
* `llamacpp` -- a running `llama-server` (`--url`), streamed, closed at the
               deciding token (3.58's rule). Token probabilities.
* `edge`    -- the board's local VLM service `/identity` (`--url`), as
               3.92's `run_qwen.py` asked it: TensorRT Edge-LLM rows.
* `litert`  -- a LiteRT-LM (or any) command run once per frame
               (`--cmd`, with `{image}` and `{prompt}` placeholders), reply
               text only: scored 1 (a box) or 0.

    PICAR_RECORDINGS=~/vision-picar-data/recordings USE_HUB_KERNELS=NO HF_HUB_OFFLINE=1 \\
      ~/vision-picar-data/cosmos-eval/venv/bin/python evaluations/local-vlm-3383/run.py \\
      --set D --form box --runtime torch --name qwen25-3b-fp16 \\
      --model ~/vision-picar-data/cosmos-eval/weights/Qwen2.5-VL-3B-Instruct \\
      --coords qwen25_pixels --device "desktop GTX 1660 Super"

Writes `answers/<name>.<form>.<set>.jsonl` and, once, its
`.config.json` (model, runtime, the build files' sha256, the form's prompt).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shlex
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness3383 as H                 # noqa: E402
import forms3383 as F                   # noqa: E402
from tools.jetson.bench_identity_llama import (  # noqa: E402
    MAX_TOKENS, TOP_LOGPROBS, WARMUP, stream_chunks)

ANSWERS = H.HERE / "answers"
WEIGHT_EXT = (".safetensors", ".gguf", ".bin", ".onnx", ".engine", ".tflite", ".litertlm",
              ".task", ".pt", ".pth")


def out_path(name: str, form: str, set_: str) -> Path:
    return ANSWERS / f"{name}.{form}.{set_}.jsonl"


def build_files(model: str) -> dict:  # pragma: no cover - reads multi-GB files
    """sha256 of every weight file under `model` (a file or a directory)."""
    p = Path(model).expanduser()
    files = [p] if p.is_file() else sorted(q for q in p.rglob("*")
                                           if q.is_file() and q.suffix in WEIGHT_EXT)
    return {str(q.relative_to(p.parent if p.is_file() else p)): H.sha256_file(q) for q in files}


def row_for(frame, set_: str, form, score, parsed, decided, reply: str, box, coords,
            ms: float, n_in=None, model_w=None, model_h=None) -> dict:
    return {"key": frame.key, "set": set_, "target": frame.target, "visible": frame.visible,
            "score": float(score), "parsed": bool(parsed), "decided": decided,
            "box": box, "box_frac_x": F.box_frac_x(box, coords, model_w, model_h) if coords else None,
            "reply": reply[:200], "ms": round(ms, 1), "n_in": n_in,
            "model_w": model_w, "model_h": model_h}


# ---------------------------------------------------------------------------
# Runtimes. Each returns a callable ask(frame) -> row fields.
# ---------------------------------------------------------------------------

def torch_runtime(a, form):  # pragma: no cover - needs a GPU and weights
    import torch
    from PIL import Image
    from transformers import (AutoModelForImageTextToText, AutoProcessor,
                              StoppingCriteria, StoppingCriteriaList)

    proc = AutoProcessor.from_pretrained(a.model, trust_remote_code=a.trust_remote_code)
    kw = {}
    if a.nf4:
        from transformers import BitsAndBytesConfig
        kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.float16, bnb_4bit_use_double_quant=True,
            llm_int8_skip_modules=a.nf4_skip.split(",") if a.nf4_skip else None)
    if a.offload:
        kw["max_memory"] = {0: f"{a.gpu_mib}MiB", "cpu": "10GiB"}
        kw["offload_folder"] = str(Path(a.model).expanduser().parent / "offload")
    model = AutoModelForImageTextToText.from_pretrained(
        a.model, dtype=torch.float16, trust_remote_code=a.trust_remote_code,
        device_map="auto" if a.offload else "cuda", **kw).eval()
    tok = proc.tokenizer
    special = set(tok.all_special_ids)
    cache = {}

    def dec(i):
        if i not in cache:
            cache[i] = tok.decode([i], skip_special_tokens=False)
        return cache[i]

    def entries(gen, scores):
        out = []
        for step, chosen in enumerate(gen):
            lp = torch.log_softmax(scores[step][0].float(), dim=-1)
            top = torch.topk(lp, TOP_LOGPROBS)
            out.append({"token": dec(chosen), "logprob": float(lp[chosen]),
                        "special": chosen in special,
                        "top_logprobs": [{"token": dec(i), "logprob": v, "special": i in special}
                                         for i, v in zip(top.indices.tolist(), top.values.tolist())]})
        return out

    class AtDecision(StoppingCriteria):
        def __init__(self, n_in):
            self.n_in = n_in

        def __call__(self, ids, scores, **k):
            c = [{"token": dec(t), "special": t in special} for t in ids[0, self.n_in:].tolist()]
            return F.decided(form, c)

    tmpl_kw = {"enable_thinking": False} if a.no_thinking else {}

    def ask(frame):
        img = Image.open(frame.path).convert("RGB")
        text = form.prompt.format(target=frame.target)
        if form.chat:
            msgs = [{"role": "user", "content": [{"type": "image", "image": img},
                                                 {"type": "text", "text": text}]}]
            inputs = proc.apply_chat_template(msgs, tokenize=True, add_generation_prompt=True,
                                              return_dict=True, return_tensors="pt", **tmpl_kw)
        else:
            inputs = proc(text=text, images=img, return_tensors="pt")
        inputs = inputs.to("cuda")
        if "pixel_values" in inputs:
            inputs["pixel_values"] = inputs["pixel_values"].to(torch.float16)
        n_in = int(inputs["input_ids"].shape[1])
        t0 = time.perf_counter()
        with torch.inference_mode():
            out = model.generate(**inputs, max_new_tokens=MAX_TOKENS, do_sample=False,
                                 output_scores=True, return_dict_in_generate=True,
                                 stopping_criteria=StoppingCriteriaList([AtDecision(n_in)]))
        ms = (time.perf_counter() - t0) * 1000
        gen = out.sequences[0, n_in:].tolist()
        content = entries(gen, out.scores)
        score, parsed, at = F.score_content(form, content)
        # The text past the deciding token was never generated; the box is
        # parsed from a full greedy reply only when steering needs it.
        reply = tok.decode(gen, skip_special_tokens=True)
        box = None
        if a.full_reply or a.set == "S1":
            with torch.inference_mode():
                full = model.generate(**inputs, max_new_tokens=MAX_TOKENS, do_sample=False)
            reply = tok.decode(full[0, n_in:].tolist(), skip_special_tokens=form.chat)
            _, box = F.parse_reply(form, reply)
        mw = mh = None
        if "image_grid_thw" in inputs:     # Qwen2.5-VL: patches of 14 px
            _, gh, gw = inputs["image_grid_thw"][0].tolist()
            mw, mh = int(gw) * 14, int(gh) * 14
        return dict(score=score, parsed=parsed, decided=at, reply=reply, box=box, ms=ms,
                    n_in=n_in, model_w=mw, model_h=mh)
    return ask


def scaled_jpeg(path, longest: int) -> bytes:
    """The frame scaled down so its longest side is `longest` px, aspect kept,
    re-encoded at JPEG quality 95 (amendment 5). A frame already that small
    is sent as recorded."""
    import io
    from PIL import Image
    im = Image.open(path)
    if max(im.size) <= longest:
        return Path(path).read_bytes()
    k = longest / max(im.size)
    im = im.convert("RGB").resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=95)
    return buf.getvalue()


def read_stream(lines, form, stop_early: bool) -> tuple:
    """`(content, whole)` from llama-server's event stream. `whole` is False
    when the stream ended with neither `[DONE]` nor a decision: the server
    went away mid-reply, so what came is not an answer (3.383 review)."""
    ended = []

    def watched():
        for line in lines:
            text = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
            if text.strip() == "data: [DONE]":
                ended.append(True)
            yield line
    content = []
    for entry in stream_chunks(watched()):
        content.append(entry)
        if stop_early and F.decided(form, content):
            return content, True
    return content, bool(ended)


def llamacpp_runtime(a, form):  # pragma: no cover - needs a running server
    import urllib.request
    if not form.chat:
        raise SystemExit(f"form {form.name} is a raw prompt; llama-server's chat route would wrap it")

    def ask(frame):
        t0 = time.perf_counter()
        jpeg = scaled_jpeg(frame.path, a.longest) if a.longest else frame.path.read_bytes()
        body = {"stream": True, "temperature": 0, "top_k": 1, "max_tokens": MAX_TOKENS,
                "logprobs": True, "top_logprobs": TOP_LOGPROBS,
                "messages": [{"role": "user", "content": [
                    {"type": "image_url", "image_url": {
                        "url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}},
                    {"type": "text", "text": form.prompt.format(target=frame.target)}]}]}
        if a.no_thinking:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        req = urllib.request.Request(a.url.rstrip("/") + "/v1/chat/completions",
                                     data=json.dumps(body).encode(),
                                     headers={"content-type": "application/json"})
        stop_early = not (a.full_reply or a.set == "S1")
        with urllib.request.urlopen(req, timeout=120.0) as r:
            content, whole = read_stream(r, form, stop_early)
        ms = (time.perf_counter() - t0) * 1000
        if not whole:
            return dict(error="the stream ended before a decision or [DONE]", ms=ms)
        score, parsed, at = F.score_content(form, content)
        reply = "".join(e["token"] for e in content)
        box = F.parse_reply(form, reply)[1] if not stop_early else None
        return dict(score=score, parsed=parsed, decided=at, reply=reply, box=box, ms=ms)
    return ask


def edge_runtime(a, form):  # pragma: no cover - needs the board's service
    import httpx
    from brain.local_vlm import model_size
    from PIL import Image
    if form.name != "box":
        raise SystemExit("the edge service asks 3.78's box prompt only")
    secret = os.environ.get("APP_SHARED_SECRET")
    client = httpx.Client(timeout=30, headers={"x-app-secret": secret} if secret else {})

    def ask(frame):
        jpeg = frame.path.read_bytes()
        t0 = time.perf_counter()
        r = client.post(a.url.rstrip("/") + "/identity",
                        json={"image_b64": base64.b64encode(jpeg).decode(),
                              "target": frame.target, "box": True, "deadline_s": 6.0})
        ms = (time.perf_counter() - t0) * 1000
        got = r.json() if r.status_code == 200 else {"status": f"HTTP {r.status_code}"}
        if r.status_code != 200:
            # A transport failure is not a reply: never stored as a NO.
            return dict(error=f"HTTP {r.status_code}", ms=ms)
        ok = got.get("status") == "answered" and got.get("score") is not None
        w, h = Image.open(frame.path).size
        mw, mh = model_size(w, h)
        box = got.get("box")
        return dict(score=got.get("score") or 0.0, parsed=ok, decided=None,
                    reply=json.dumps({"status": got.get("status")}), ms=ms,
                    box=[float(v) for v in box[:4]] if box else None, model_w=mw, model_h=mh)
    return ask


def litert_runtime(a, form):  # pragma: no cover - needs the runtime binary
    if not a.cmd:
        raise SystemExit("--cmd is required for --runtime litert")

    def ask(frame):
        argv = [p.format(image=str(frame.path), prompt=form.prompt.format(target=frame.target))
                for p in shlex.split(a.cmd)]
        t0 = time.perf_counter()
        done = subprocess.run(argv, capture_output=True, text=True, timeout=120)
        ms = (time.perf_counter() - t0) * 1000
        if done.returncode != 0:
            return dict(error=f"exit {done.returncode}: {done.stderr.strip()[-200:]}", ms=ms)
        reply = done.stdout.strip()
        score, parsed, box = F.score_text(form, reply)
        return dict(score=score, parsed=parsed, decided=None, reply=reply, box=box, ms=ms)
    return ask


RUNTIMES = {"torch": torch_runtime, "llamacpp": llamacpp_runtime,
            "edge": edge_runtime, "litert": litert_runtime}


def main(argv=None) -> int:  # pragma: no cover - drives a model
    ap = argparse.ArgumentParser(description="3.383 runner")
    ap.add_argument("--set", required=True, choices=("D", "T", "S1"))
    ap.add_argument("--form", required=True, choices=sorted(F.FORMS))
    ap.add_argument("--runtime", required=True, choices=sorted(RUNTIMES))
    ap.add_argument("--name", required=True, help="the row's name, e.g. paligemma2-3b-448.fp16")
    ap.add_argument("--model", default="", help="weights (torch) or build file (recorded)")
    ap.add_argument("--url", default="", help="llamacpp / edge server")
    ap.add_argument("--cmd", default="", help="litert: argv template with {image} {prompt}")
    ap.add_argument("--coords", choices=F.COORDS, default=None)
    ap.add_argument("--device", required=True, help='e.g. "desktop GTX 1660 Super"')
    ap.add_argument("--dtype", default="fp16")
    ap.add_argument("--unofficial", default="", help="who built it, when not the vendor")
    ap.add_argument("--nf4", action="store_true")
    ap.add_argument("--nf4-skip", default="")
    ap.add_argument("--offload", action="store_true")
    ap.add_argument("--gpu-mib", type=int, default=4000)
    ap.add_argument("--trust-remote-code", action="store_true")
    ap.add_argument("--no-thinking", action="store_true")
    ap.add_argument("--full-reply", action="store_true", help="also parse a full reply's box")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-hash", action="store_true", help="skip the build files' sha256")
    ap.add_argument("--longest", type=int, default=0,
                    help="llamacpp: scale each frame so its longest side is this (amendment 5)")
    ap.add_argument("--choice", default="", help="T: the frozen D choice to ask at, when the row's "
                    "name differs from the run it was frozen on (amendment 5's reported runs)")
    a = ap.parse_args(argv)

    form = F.FORMS[a.form]
    if a.coords == "none" and a.set == "S1":
        raise SystemExit("S1 is scored on the box's position: --coords none would answer nothing")
    if a.coords == "qwen25_pixels" and a.runtime in ("llamacpp", "litert"):
        raise SystemExit("qwen25_pixels needs the width the model saw; this runtime does not report it")
    if a.longest and a.runtime != "llamacpp":
        raise SystemExit("--longest is wired for the llamacpp runtime only")
    if a.choice and a.set != "T":
        raise SystemExit("--choice is for T only")
    if a.set == "T":
        # T is asked only in the form frozen on D (`score.py d`), never before,
        # and only while D's answers are the ones the choice was made on.
        base = a.choice or a.name
        frozen = H.load_choice(base)
        if frozen is None or frozen["form"] != a.form:
            raise SystemExit(f"T waits on D: no frozen choice for {base} in form {a.form} "
                             f"(choices/{base}.json: {frozen and frozen['form']})")
        d_now = H.file_sha256(out_path(base, a.form, "D"))
        if d_now != frozen.get("d_sha256"):
            raise SystemExit(f"{base}: D's answers changed since the choice was frozen")
        dcfg = out_path(base, a.form, "D").with_suffix(".config.json")
        d_longest = json.loads(dcfg.read_text()).get("longest") if dcfg.exists() else None
        if not a.choice and (a.longest or None) != d_longest:
            raise SystemExit(f"{base}: its gate was frozen on D at longest={d_longest}, this run is "
                             f"at {a.longest or None}. Another size is a reported run: --name NAME.tN "
                             f"--choice {base}")
        if a.choice:
            # A borrowed gate is asked on the base run's own T setup: same
            # weights, runtime, board and flags (amendment 5).
            bcfg = out_path(base, a.form, "T").with_suffix(".config.json")
            if not bcfg.exists():
                raise SystemExit(f"--choice {base}: no T run of {base} to match ({bcfg.name})")
            bt = json.loads(bcfg.read_text())
            mine = {"runtime": a.runtime, "model": a.model, "coords": a.coords,
                    "no_thinking": a.no_thinking, "device": a.device, "dtype": a.dtype}
            off = {k: (bt.get(k), v) for k, v in mine.items() if bt.get(k) != v}
            if off:
                raise SystemExit(f"--choice {base}: this run differs from {base}'s T run: {off}")
    sets = H.checked_sets()
    frames = sets[a.set][: a.limit] if a.limit else sets[a.set]
    out = out_path(a.name, a.form, a.set)
    out.parent.mkdir(parents=True, exist_ok=True)
    cfg = out.with_suffix(".config.json")
    same = {"name": a.name, "set": a.set, "form": a.form, "runtime": a.runtime,
            "device": a.device, "dtype": a.dtype, "model": a.model, "coords": a.coords,
            "nf4": a.nf4, "offload": a.offload, "no_thinking": a.no_thinking,
            "unofficial": a.unofficial or None, "longest": a.longest or None,
            "choice": a.choice or None}
    if cfg.exists():
        old = json.loads(cfg.read_text())
        diff = {k: (old.get(k), v) for k, v in same.items() if old.get(k) != v}
        if diff:
            raise SystemExit(f"{out.name} was started with other settings: {diff}")
    else:
        head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                              cwd=H.REPO).stdout.strip()
        cfg.write_text(json.dumps({
            **same, "prompt": form.prompt,
            "build_sha256": {} if a.no_hash or not a.model else build_files(a.model),
            "max_tokens": MAX_TOKENS, "top_logprobs": TOP_LOGPROBS, "git": head,
            "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, indent=1) + "\n")
    seen = set(H.load_answers(out)) if out.exists() else set()
    ask = RUNTIMES[a.runtime](a, form)
    for f in frames[:WARMUP]:
        ask(f)
    ms = []
    with out.open("a") as fh:
        for f in frames:
            if f.key in seen:
                continue
            got = ask(f)
            if got.get("error"):
                fh.write(json.dumps({"key": f.key, "error": got["error"],
                                     "ms": round(got["ms"], 1)}) + "\n")
                fh.flush()
                print(f"{f.key} ERROR {got['error']} (asked again on resume)", flush=True)
                continue
            r = row_for(f, a.set, form, got["score"], got["parsed"], got["decided"],
                        got["reply"], got.get("box"), a.coords, got["ms"], got.get("n_in"),
                        got.get("model_w"), got.get("model_h"))
            fh.write(json.dumps(r) + "\n")
            fh.flush()
            ms.append(r["ms"])
            print(f"{f.key} vis={f.visible} p={r['score']:.3f} parsed={r['parsed']} "
                  f"{r['ms']:.0f}ms", flush=True)
    if ms:
        print(json.dumps({"frames": len(ms), "p50_ms": statistics.median(ms),
                          "max_ms": max(ms)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
