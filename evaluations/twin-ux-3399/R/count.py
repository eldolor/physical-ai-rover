"""3.399.R bar 10: 10 rounds of 3 runs of the two new modules, a looping copy of
the page module beside them. A round waits (at most 60 min in all) for no `ready` or
fast tier; past that it runs one at a time, without a copy, and says so.
    count.py <dir for logs> <result file> [try]      (`try`: one run, no copy, to see that it runs the tests)"""
import os, re, signal, subprocess, sys, time, shutil
R = os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * 3))
PY = "/home/anshu/vision-picar/.venv/bin/python"
logs, out, TRY = sys.argv[1], sys.argv[2], sys.argv[3:] == ["try"]
def cmd(why, t, *a):
    return [PY, "tools/desktop_lock.py", "shared", "--priority", "normal", "--why", why, "--",
            "timeout", "-k", "10", str(t), PY, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", *a]
def spawn(name, c):
    return subprocess.Popen(c, cwd=R, stdout=open(f"{logs}/{name}.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
def busy():
    s = subprocess.run([PY, "tools/desktop_lock.py", "status"], cwd=R, capture_output=True, text=True).stdout
    return bool(re.search(r"fast tier|ready|EXCLUSIVE", s))
def say(line):
    line = time.strftime("%H:%M:%S ") + line
    print(line, flush=True); open(out, "a").write(line + "\n")
MOD, BOTH = "tests/test_ui_stop_mark_3399.py", ["tests/test_ui_stop_mark_3399.py", "tests/test_stop_mark_3399.py"]
def copy(): return spawn(f"copy-{int(time.time())}", cmd("3.399.R copy", 2700, MOD))
waited, c = 0, None
say("sha " + subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=R, capture_output=True, text=True).stdout.strip())
for n in range(1, 2 if TRY else 11):
    while busy() and waited < 3600:
        time.sleep(20); waited += 20
    alone = TRY or busy()
    if alone and c and c.poll() is None:
        c.wait()
    if not alone and (c is None or c.poll() is not None):
        c = copy(); time.sleep(8)
    names = [f"r{n}-{i}" for i in ((1,) if TRY else (1, 2, 3))]
    load0, live0 = os.getloadavg()[0], bool(c and c.poll() is None)
    ps, restarts = [], 0
    for x in names:
        p = spawn(x, cmd("3.399.R count", 2700, *BOTH)); ps.append(p)
        if alone: p.wait()
    while any(p.poll() is None for p in ps):
        if not alone and c.poll() is not None:
            c = copy(); restarts += 1
        time.sleep(1)
    last = [open(f"{logs}/{x}.log").read().strip().splitlines()[-1] for x in names]
    say(f"round {n} {'one at a time, no copy' if alone else 'three side by side'}; copy alive start {live0} end "
        f"{bool(c and c.poll() is None)}, restarted {restarts}; 1-min load {load0:.1f} to {os.getloadavg()[0]:.1f}; "
        f"exits {[p.returncode for p in ps]}; {' | '.join(last)}")
if c and c.poll() is None:
    os.killpg(c.pid, signal.SIGTERM)
