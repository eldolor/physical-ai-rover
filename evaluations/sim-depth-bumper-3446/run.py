# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.446.C's counted runs, both arms, piece by piece. A stopped set goes on from where it was.

    python evaluations/sim-depth-bumper-3446/run.py <base tree> <branch tree> <rows> <seed> [--dry N] [--minutes M] [--no-push]

The commands are `run.sh`'s, which B used, and `nooks.py` (bar 15). Bars 5, 9, 11 and 12 are
run by hand. The two trees are clean checkouts of their own, so that committing rows in this
one moves neither arm. Run it again with the same words to go on:

* A piece writes to a folder of its own. Its rows are moved in when it ends well, and its stamp
  (`<arm>/<piece>.done.json`) is written last. Rows with no stamp are thrown away and run again.
* A stamp holds the arm's commit, the seed, the command with its size, the scripts' hash, the
  Python and numpy versions and the rows' hash. It also names the container. If one of the first differs from today's, the runner refuses the whole folder.
* Finished pieces are committed and pushed by the runner, 10 minutes or more apart, and at the end.
  A commit or push that fails stops it.
* `--minutes`: no new piece starts after that long. `--dry N` divides every size, never counts.
Exit 0: the set is complete. 4: time is up, pieces are left. Anything else is a fault.
"""
import argparse
import ctypes
import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LOADED = ("sim", "robot", "brain", "control", "world", "config", "bodies", "tests")
USED_SEEDS = (3446, 3447, 3448)
PUSH_EVERY_S = 600
FULL_NOOKS = 80
TRAILER = os.environ.get("PICAR_3446_TRAILER", "")


def git(tree, *args):
    r = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"git {' '.join(args)}: exit {r.returncode}\n{r.stderr[-2000:]}")
    return r.stdout


def pieces(seed, n):
    """(arm, piece, commands, the rows files they leave), in `run.sh`'s order."""
    s, out = str(seed), []
    for arm in ("base", "branch"):
        def add(name, *cmd, leaves=None):
            out.append((arm, name, [[arm, *map(str, cmd)]], [f"{arm}/{leaves or name}.jsonl.gz"]))
        add("errors", "errors", s, 20 // n, leaves=f"errors-{s}")
        add("veto", "veto", "-", s, 60 // n, leaves=f"veto-{s}")
        add("disc", "disc")
        for stop in (5, 20):
            for speed, lag in (("0.1", 0), ("0.3", 0), ("0.1", 2)):
                add(f"truth-{stop}cm-{speed}ms-lag{lag}", "truth", stop, s, 15 // n, speed, lag,
                    leaves=f"truth-{stop}cm-{speed}ms-lag{lag}-{s}")
            add(f"astern-{stop}cm", "astern", stop, s, 15 // n, leaves=f"astern-{stop}cm-{s}")
            add(f"missions-{stop}cm", "missions", "rule", stop, s, 40 // n, leaves=f"missions-{stop}cm-{s}")
        top = 300 + 60 // n
        add("explore", "missions", "explore", 300, top, leaves=f"explore-300-{top}")
        add("digest", "same", "digest", s, 500 // n, leaves=f"digest-{s}")
        add("noise", "same", "noise", s, 200 // n, leaves=f"noise-{s}")
        add("nooks", "nooks", s, max(1, FULL_NOOKS // n), leaves=f"nooks-{s}")
    out.append(("branch", "step", [["step", "same", "digest", s, str(500 // n)]], [f"step/digest-{s}.jsonl.gz"]))
    out.append(("both", "cost", [[arm, "same", "cost", s, str(2000 // n)] for _ in range(5) for arm in ("base", "branch")],
                ["base/cost.txt", "branch/cost.txt"]))
    # On the clock like the cost, so both arms are one piece: never split between two containers.
    out.append(("both", "live", [[arm, "live"] for arm in ("base", "branch")],
                [f"{arm}/live-scaled_house.jsonl.gz" for arm in ("base", "branch")]))
    return out


def die_with_parent():
    """A killed runner takes its script with it (Linux: PR_SET_PDEATHSIG, SIGKILL)."""
    ctypes.CDLL(None).prctl(1, 9)


def stop_leftovers(part):
    """Kill what a killed runner left behind (pool workers, `live.py`'s servers): the processes
    that carry this folder's own `PICAR_3446_ROWS`, and no others."""
    mark, left = f"PICAR_3446_ROWS={part}/".encode(), set()
    for _ in range(50):
        left = set()
        for p in Path("/proc").glob("[0-9]*"):
            try:
                if any(v.startswith(mark) for v in (p / "environ").read_bytes().split(b"\0")):
                    left.add(int(p.name))
            except OSError:
                continue
        for pid in left:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        if not left:
            return
        time.sleep(0.1)
    sys.exit(f"processes of a stopped run do not end: {sorted(left)}")


def scripts_hash():
    """The scripts that make rows. `judge.py` makes none."""
    return hashlib.sha256(b"".join(p.name.encode() + p.read_bytes() for p in sorted(HERE.glob("*.py"))
                                   if p.name != "judge.py")).hexdigest()[:12]


def container():
    """Which boot of which machine, as a short hash: told in the stamp, not judged."""
    return hashlib.sha256(Path("/proc/sys/kernel/random/boot_id").read_bytes()).hexdigest()[:8]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Runner:
    def __init__(self, a):
        self.a, self.rows, self.t0, self.pushed = a, a.rows.resolve(), time.time(), time.time()
        self.trees = {"base": a.base.resolve(), "branch": a.branch.resolve()}
        self.trees["step"] = self.trees["branch"]
        self.commit = {arm: git(t, "rev-parse", "HEAD").strip() for arm, t in self.trees.items()}
        self.commit["both"] = self.commit["base"] + " " + self.commit["branch"]
        if self.commit["base"] == self.commit["branch"]:
            sys.exit("both arms are the same commit")
        if REPO in self.trees.values():
            sys.exit("an arm is this checkout: committing rows would move it")
        self.scripts = scripts_hash()
        self.unmoved()
        # Not the shell's settings (dozens change the brain or the simulator): a set goes on as it began.
        self.env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "VIRTUAL_ENV")}
        out = subprocess.run([sys.executable, "tools/plan_section.py", "env", "3.446"], cwd=REPO,
                             check=True, capture_output=True, text=True).stdout
        self.env.update(re.findall(r"^export (\w+)=(\S+)$", out, re.M))

    def unmoved(self):
        """Before every piece: the arms are clean and where they were, and so are the scripts."""
        for arm in ("base", "branch"):
            dirty = git(self.trees[arm], "status", "--porcelain", "--", *LOADED)
            if dirty or git(self.trees[arm], "rev-parse", "HEAD").strip() != self.commit[arm]:
                sys.exit(f"{arm} is not a clean checkout of {self.commit[arm]}: {dirty[:200]}")
        if scripts_hash() != self.scripts:
            sys.exit("the scripts were edited during the run")
        if self.a.dry == 1 and git(REPO, "status", "--porcelain", "--", str(HERE / "*.py")):
            sys.exit("a counted run is of committed scripts only")

    def stamp_path(self, arm, name):
        return self.rows / arm / f"{name}.done.json"

    def want(self, arm, cmds):
        return {"commit": self.commit[arm], "seed": self.a.seed, "divisor": self.a.dry, "commands": cmds,
                "scripts": self.scripts, "python": f"{platform.python_version()} numpy {version('numpy')} {platform.machine()}"}

    def look(self, todo):
        """Refuse a folder of other runs; throw away what has no stamp. Returns the pieces left."""
        known = {f for *_, files in todo for f in files} | {f"{arm}/{name}.done.json" for arm, name, *_ in todo}
        stray = [str(p.relative_to(self.rows)) for p in self.rows.rglob("*") if p.is_file()
                 and p.name != "runner.log" and ".part" not in p.parts and str(p.relative_to(self.rows)) not in known]
        stray = [p for p in stray if Path(p).name not in ("commit", "commit.new")]
        if stray:
            sys.exit(f"{self.rows} holds files of another seed or size: {stray[:5]}")
        left, half = [], []
        for arm, name, cmds, files in todo:
            stamp = self.stamp_path(arm, name)
            if stamp.exists():
                got = json.loads(stamp.read_text())
                bad = [k for k, v in self.want(arm, cmds).items() if got.get(k) != v]
                bad += [f for f in files if not (self.rows / f).exists() or sha(self.rows / f) != got["rows"].get(f)]
                if bad:
                    sys.exit(f"{stamp} is of other runs or its rows were changed: {bad}")
                continue
            left.append((arm, name, cmds, files))
            half += [f for f in files if (self.rows / f).exists()]
        for arm in ("base", "branch"):
            c = self.rows / arm / "commit"
            if c.exists() and c.read_text().split() != [self.commit[arm]]:
                sys.exit(f"{c} says {c.read_text().split()}, the tree is {self.commit[arm]}")
        for f in half:
            print("thrown away, half written:", f, flush=True)
            (self.rows / f).unlink()
        shutil.rmtree(self.rows / ".part", ignore_errors=True)
        return left

    def run(self, arm, name, cmds, files):
        self.unmoved()
        part, t = self.rows / ".part", time.time()
        shutil.rmtree(part, ignore_errors=True)
        said = {}
        for who, script, *args in cmds:
            env = {**self.env, "PICAR_3446_ROWS": str(part / who)}
            if who == "step":
                env["PICAR_3446_STEP"] = "0.06"
            r = subprocess.run([sys.executable, str(HERE / f"{script}.py"), *args], cwd=self.trees[who], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, preexec_fn=die_with_parent)
            if r.returncode:
                sys.exit(f"{arm} {name}: exit {r.returncode}\n{r.stderr[-3000:]}")
            said[who] = said.get(who, "") + r.stdout
        if name == "cost":
            for who, text in said.items():
                (part / who).mkdir(parents=True, exist_ok=True)
                (part / who / "cost.txt").write_text(text)
        self.unmoved()                  # and nothing moved while it ran
        for f in files:
            (self.rows / f).parent.mkdir(parents=True, exist_ok=True)
            os.replace(part / f, self.rows / f)
        stamp = self.stamp_path(arm, name)
        stamp.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({**self.want(arm, cmds), "rows": {f: sha(self.rows / f) for f in files},
                           "container": container(), "seconds": round(time.time() - t, 1)}, indent=1)
        (part / "stamp").parent.mkdir(parents=True, exist_ok=True)
        (part / "stamp").write_text(text + "\n")
        os.replace(part / "stamp", stamp)
        shutil.rmtree(part)
        print(f"{time.strftime('%H:%M:%S', time.gmtime())} {arm} {name}: {time.time() - t:.0f} s", flush=True)

    def push(self, why):
        """Commit the finished pieces and push them; a refusal stops the runner."""
        if self.a.no_push:
            return
        rel = str(self.rows.relative_to(REPO))
        git(REPO, "add", "--", rel)
        if subprocess.run(["git", "-C", str(REPO), "diff", "--cached", "--quiet", "--", rel]).returncode:
            kind = f"a dry run, 1/{self.a.dry}, never counts" if self.a.dry > 1 else "counted rows"
            msg = f"eval(3.446.C): {kind}, seed {self.a.seed}: {why}" + (f"\n\n{TRAILER}" if TRAILER else "")
            r = subprocess.run(["git", "-C", str(REPO), "commit", "-q", "-m", msg, "--", rel], capture_output=True, text=True)
            if r.returncode:
                sys.exit(f"THE COMMIT WAS REFUSED:\n{r.stdout[-2000:]}{r.stderr[-3000:]}")
        for wait in (2, 4, 8, 16, 0):
            r = subprocess.run(["git", "-C", str(REPO), "push", "-q", "origin", "HEAD"], capture_output=True, text=True)
            if not r.returncode:
                break
            time.sleep(wait)
        else:
            sys.exit(f"THE PUSH FAILED:\n{r.stderr[-3000:]}")
        self.pushed = time.time()
        print(f"{time.strftime('%H:%M:%S', time.gmtime())} pushed: {why}", flush=True)

    def main(self):
        self.rows.mkdir(parents=True, exist_ok=True)
        with open(Path(git(REPO, "rev-parse", "--absolute-git-dir").strip()) / f"3446-{self.rows.name}.lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                sys.exit("another runner has these rows")
            stop_leftovers(self.rows / ".part")
            todo = pieces(self.a.seed, self.a.dry)
            left = self.look(todo)
            for arm in ("base", "branch"):
                (self.rows / arm).mkdir(exist_ok=True)
                new = self.rows / arm / "commit.new"
                new.write_text(self.commit[arm] + "\n")
                os.replace(new, self.rows / arm / "commit")
            print(f"{len(todo) - len(left)} of {len(todo)} pieces are there; {len(left)} to run", flush=True)
            self.push(f"{len(todo) - len(left)} of {len(todo)} pieces")     # git's trouble shows now, not later
            for i, piece in enumerate(left):
                if time.time() - self.t0 > self.a.minutes * 60:
                    self.push(f"{len(todo) - len(left) + i} of {len(todo)} pieces")
                    print(f"time is up: {len(left) - i} pieces left")
                    return 4
                if piece[1] == "nooks":         # 20 minutes long: what is done goes out first
                    self.push(f"{len(todo) - len(left) + i} of {len(todo)} pieces")
                self.run(*piece)
                if time.time() - self.pushed > PUSH_EVERY_S:
                    self.push(f"{len(todo) - len(left) + i + 1} of {len(todo)} pieces")
            self.push(f"all {len(todo)} pieces")
            print("the set is complete")
            return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("base", type=Path)
    p.add_argument("branch", type=Path)
    p.add_argument("rows", type=Path)
    p.add_argument("seed", type=int)
    p.add_argument("--dry", type=int, default=1, metavar="N")
    p.add_argument("--minutes", type=float, default=80.0)
    p.add_argument("--no-push", action="store_true")
    a = p.parse_args()
    if a.seed in USED_SEEDS:
        sys.exit(f"seed {a.seed} is used")
    sys.exit(Runner(a).main())
