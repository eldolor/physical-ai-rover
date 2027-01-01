#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# The full suite, once a night, on the latest origin/dev (user, 2026-10-09:
# pushes run only the fast tier, so the browser and live-stack tests run
# here instead). Reports; never blocks a push.
#
# Runs in its own worktree so it never touches a session's checkout, and
# writes to ~/.local/state/vision-picar/ (NIGHTLY_LOG_DIR overrides it):
#   nightly-<date>.log   the refresh's and the whole pytest output
#   nightly-<date>-failures.txt   each failure's text, written when it happens
#                        (tools/nightly_failures.py, 3.396.I)
#                        A second run on one date writes nightly-<date>-2.log and
#                        so on, and never touches the first one's files.
#   nightly-latest.txt   the night's line: date, commit tested ("-" if none,
#                        "?" if the run's own report never landed),
#                        RUNNING (written at the start, so a run that dies
#                        leaves that, never yesterday's verdict), then PASS,
#                        FAIL, STOPPED or SKIPPED (the desktop lock stayed
#                        busy, 3.129; low memory; outside the start window), and pytest's summary or the
#                        script's own ("fetch failed", "could not refresh",
#                        "nightly: ..."), with "(unlocked: why)" when the run
#                        had no lock. Lines may be ADDED after it: a refused
#                        run's "- SKIPPED" (another run held the lock) and
#                        "email failed". The first line is the night's verdict
#                        -- or, when no run got the lock tonight (a holder
#                        that is not a nightly run), tonight's "- SKIPPED".
#   "earlier: <line>" is the verdict of a run today that this one replaced
#   (3.396.I). Then a line for each test with three or more retries (3.396.B).
# and, on a FAIL only, emails the failing tests (see the end). The plan
# board shows any night that did not pass, a skipped or missed one too. STOPPED (the
# job was stopped mid-run: TERM, HUP, Ctrl-C) is not emailed; a signal that
# reaches only the script (an OOM kill, a kill -9 of its pid) is a FAIL. A
# signal that also kills the wrapper (Ctrl-\ in a terminal, a kill -9 of
# the job) leaves RUNNING: nothing is left to write the verdict.
#
# The schedule is a systemd user timer (3.396.B; launchd until the Mac was
# retired, 2026-11-12), 01:00 daily. The unit sets a start window, 01:00 to
# 03:00: a run that would start the suite outside it (a missed night caught up
# at the next boot, a long lock wait) is SKIPPED and says so, since the suite
# holds the desktop for about five hours. A start by hand has no window:
#   sh tools/nightly_suite.sh               run it now, at any hour
#   sh tools/nightly_suite.sh --units DIR   write the two unit files, no more
#   sh tools/nightly_suite.sh --install     write them and enable the timer
#   sh tools/nightly_suite.sh --uninstall   disable the timer (the files stay)
# The unit runs this script as origin/dev has it, not the main checkout's
# copy, which nothing keeps current.
# Any other argument is refused, exit 2, before anything is written or locked:
# a mistyped flag once started a run over the night's files (3.396.I).
set -u
case "$#:${1:-}" in
  0:|1:--install|1:--uninstall) ;;
  2:--units) case "$2" in ""|-*) echo "nightly: --units DIR" >&2; exit 2 ;; esac ;;
  *) echo "nightly: arguments not known: $*; one of --units DIR, --install, --uninstall, or none to run the suite" >&2
     exit 2 ;;
esac
repo="$(cd "$(dirname "$0")/.." && pwd)"
common="$(git -C "$repo" rev-parse --git-common-dir)" && [ -n "$common" ] \
  || { echo "nightly: $repo is not a git checkout" >&2; exit 1; }
case "$common" in /*) ;; *) common="$repo/$common" ;; esac
main="$(dirname "$common")"
logs="${NIGHTLY_LOG_DIR:-$HOME/.local/state/vision-picar}"
unit="picar-nightly"
units="$HOME/.config/systemd/user"
limit="${NIGHTLY_TIMEOUT_S:-24000}"      # about 19,000 s of tests on 2027-01-01 (an estimate: three nights ended at the 17,600 s limit, 84 to 88% done); at least 1.25 times that
at="01:00"; last="03:00"                 # the timer, and the latest the unit may start the suite
lock_wait="${NIGHTLY_LOCK_WAIT_S:-7200}"
mem_wait="${NIGHTLY_MEM_WAIT_S:-600}"

write_units() {
  start=$((limit + lock_wait + mem_wait + 1800))    # not a whole number: ends here
  mkdir -p "$1" || return 1
  # `$$` is systemd's `$`. The fetch is tried for 5 minutes, 20 at worst: a missed night
  # runs at the next start, maybe before the network is up. A failed fetch or show leaves last night's copy to
  # run, and the script then reports its own fetch failure. The start limit
  # is a backstop past every wait the script has of its own. KillMode=mixed:
  # a stop reaches the wrapper, which passes it on; what is left after
  # TimeoutStopSec is killed. OOMPolicy=continue: the wrapper outlives a
  # killed child and says so.
  cat > "$1/$unit.service" <<EOF
[Unit]
Description=vision-picar: the full test suite on origin/dev (tools/nightly_suite.sh)

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'd="\$\$0/.git"; n=0; until timeout 30 git -C "\$\$0" fetch -q origin dev || [ "\$\$n" -ge "\$\${NIGHTLY_FETCH_TRIES:-30}" ]; do n=\$\$((n + 1)); sleep 10; done; git -C "\$\$0" show origin/dev:tools/nightly_suite.sh > "\$\$d/nightly-suite.sh.new" && mv "\$\$d/nightly-suite.sh.new" "\$\$d/nightly-suite.sh"; exec /bin/sh "\$\$d/nightly-suite.sh"' "$main"
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=NIGHTLY_WINDOW=$at-$last
TimeoutStartSec=$start
TimeoutStopSec=30
KillMode=mixed
OOMPolicy=continue
EOF
  cat > "$1/$unit.timer" <<EOF
[Unit]
Description=vision-picar: the nightly full suite, $at

[Timer]
OnCalendar=*-*-* $at:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
}
if [ "${1:-}" = "--units" ]; then
  write_units "$2" && echo "wrote $2/$unit.service and $unit.timer (nothing enabled)"
  exit $?
fi
if [ "${1:-}" = "--install" ]; then
  write_units "$units" && systemctl --user daemon-reload \
    && systemctl --user enable --now "$unit.timer" && echo "installed: $units/$unit.timer ($at daily)"
  exit $?
fi
if [ "${1:-}" = "--uninstall" ]; then
  systemctl --user disable --now "$unit.timer" && echo "disabled $unit.timer; its files stay in $units"
  exit $?
fi

PATH="$PATH:$HOME/.local/bin:/usr/local/bin"; export PATH   # aws
mkdir -p "$logs"
# Where a FAIL is emailed (see the end); the wrapper mails its own FAILs too.
# SES is in sandbox mode on this account, so the address must be a verified
# identity. The address is not kept in the repo (it is public): it is the
# first line of ~/.vision-picar-nightly-email. NIGHTLY_EMAIL overrides it;
# NIGHTLY_EMAIL="" turns the email off; with neither, no email is sent.
to="${NIGHTLY_EMAIL-$(head -n 1 "$HOME/.vision-picar-nightly-email" 2>/dev/null | tr -d '[:space:]' || true)}"
# An email that is off by accident (no file, NIGHTLY_EMAIL not set) is said.
[ -n "$to" ] || [ -n "${NIGHTLY_EMAIL+set}" ] || \
  echo "nightly: no ~/.vision-picar-nightly-email and NIGHTLY_EMAIL not set: a FAIL will not be emailed" >> "$logs/nightly-job.log"
# One run at a time (rounds 10-11): every checkout of this repo shares $wt,
# and a second run's refresh would rewrite the tree under the first's
# pytest. A kernel lock (flock, through the venv's python: macOS has no
# flock(1)) that dies with its holders -- no pid file to go stale or be
# reused. The script runs again as this python's CHILD, the lock kept here
# and never inherited (round 14: an exec'd sh passed it to git, and a
# daemon git starts, fsmonitor or maintenance, held it for good; and an
# exec from python left SIGPIPE ignored in sh, which no sh can undo -- a
# child gets it back by Popen's restore_signals). A stop is passed on to the
# child, whose trap writes the report. A refused run ADDS its line: it never
# replaces a verdict the holder may already have written. A lock error that
# is not "held" (a filesystem with no flock) runs unlocked, said in
# nightly-job.log. With no venv python the run goes on unlocked too.
# NIGHTLY_LOCKED names the wrapper ("wrapper:<pid>", never a bare number
# such as launchd's pid 1), so a value left exported in the caller's
# environment never skips the lock (rounds 17-18). The sh must be the
# wrapper's own child: NIGHTLY_SH (a test hook) must exec its shell.
[ "${NIGHTLY_LOCKED:-}" = "wrapper:$PPID" ] || unset NIGHTLY_LOCKED NIGHTLY_UNLOCKED
if [ -z "${NIGHTLY_LOCKED:-}" ] && [ -x "$main/.venv/bin/python" ]; then
  NIGHTLY_TO="$to" exec "$main/.venv/bin/python" - "$common/nightly.lock" "$logs/nightly-latest.txt" \
    "${NIGHTLY_SH:-/bin/sh}" "$0" ${1+"$@"} <<'PY'
import errno, fcntl, json, os, shutil, signal, subprocess, sys, time
lock, latest, sh, script, args = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:]
day = time.strftime('%Y-%m-%d')
to = os.environ.pop("NIGHTLY_TO", "")

def mail(line):
    """The sh's email, for a FAIL only this wrapper saw (round 21: a broken
    night was reported but never mailed)."""
    if not to:
        return
    content = {"Simple": {"Subject": {"Data": "vision-picar nightly suite FAILED (-)"},
                          "Body": {"Text": {"Data": f"Nightly full suite FAILED ({day}).\n\n{line}\n"}}}}
    cmd = [shutil.which("aws") or "/usr/local/bin/aws", "sesv2", "send-email", "--region", "us-east-2",
           "--from-email-address", to, "--destination", f"ToAddresses={to}",
           "--content", json.dumps(content)]
    # The lock is held meanwhile: up to 60 s; 5 s if a stop already came, and
    # 5 s more once one comes during the send (launchd allows a stop 20 s;
    # rounds 22-25).
    ok = False
    try:
        aws = subprocess.Popen(cmd, stdout=subprocess.DEVNULL)
        end, seen = time.monotonic() + (5 if stop_seen else 60), len(stop_seen)
        while aws.poll() is None and time.monotonic() < end:
            if len(stop_seen) > seen:
                seen, end = len(stop_seen), min(end, time.monotonic() + 5)
            time.sleep(0.1)
        if aws.poll() is None:
            aws.kill()
            aws.wait()
        ok = aws.returncode == 0
    except OSError:
        pass
    if not ok:
        try:
            with open(latest, "a") as fh:
                fh.write(f"{day} email failed (see nightly-job.log)\n")
        except OSError:
            pass

def lines():
    try:
        return open(latest).read().splitlines()
    except OSError:
        return []

def report(line):
    """Tonight's line, with tonight's refused runs and the verdicts it
    replaced (3.396.I) kept under it (round 18;
    any line, the first too: round 19). A failed write is said and never
    stops the run (round 19: a full disk ended the night before the suite)."""
    keep = [*earlier, *(l for l in lines() if l.startswith((f"{day} - SKIPPED ", f"earlier: {day} ")))]
    tmp = f"{latest}.new.{os.getpid()}"              # its own name (round 21)
    try:
        with open(tmp, "w") as fh:
            fh.write("\n".join([line, *keep]) + "\n")
        os.replace(tmp, latest)
    except OSError as exc:
        print(f"nightly: could not write {latest}: {exc}", file=sys.stderr)
        try:
            os.unlink(tmp)                   # never one left per failing night (round 22)
        except OSError:
            pass

locked, earlier = True, []
try:
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError as exc:
    if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):
        print(f"nightly: no lock ({exc}); running unlocked", file=sys.stderr)
        os.environ["NIGHTLY_UNLOCKED"] = str(exc)     # the report says so (round 15)
        locked = False
    else:
        line = f"{day} - SKIPPED  another nightly run holds {lock}"
        print(f"nightly: {line}", file=sys.stderr)
        first = (lines() or [""])[0]
        # Added under tonight's line (a nightly run holds it and will write
        # its verdict); otherwise it IS tonight's line (round 16: a holder
        # that is no nightly run, a daemon from before round 14, left an old
        # PASS on top for good).
        try:
            with open(latest, "a" if first.startswith(day + " ") else "w") as fh:
                fh.write(line + "\n")
        except OSError as werr:              # said, never a traceback (round 20)
            print(f"nightly: could not write {latest}: {werr}", file=sys.stderr)
        sys.exit(1)
os.environ["NIGHTLY_LOCKED"] = f"wrapper:{os.getpid()}"
child, pending, stop_seen = None, [], []

def forward(sig, frame):
    stop_seen.append(sig)                # what ended the night, if the sh cannot say
    if child is None:                    # before Popen returned: passed on after it
        pending.append(sig)
        return
    try:
        child.send_signal(sig)
    except OSError:
        pass

# Before Popen (round 15): a stop in between killed this process, and with
# it the lock, while the sh ran on unsignalled.
for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
    if signal.getsignal(s) is not signal.SIG_IGN:   # nohup's HUP stays ignored (round 19)
        signal.signal(s, forward)
# Tonight's line, before the sh can die (round 17): an earlier run today
# must not stand in for this one.
# That run's verdict is kept under this one's (3.396.I).
first = (lines() or [""])[0]
if first.startswith(day + " ") and not first.startswith(f"{day} - SKIPPED "):
    earlier = [f"earlier: {first}"]
report(f"{day} - RUNNING  {'locked' if locked else 'unlocked'} {time.strftime('%H:%M')}")  # the sh's: "started"
earlier = []                             # in the file now, kept from there
try:
    child = subprocess.Popen([sh, script, *args], stdin=subprocess.DEVNULL)   # close_fds: no lock
except OSError as exc:                   # no fork, no sh (round 20): a FAIL, said
    if stop_seen:                        # ...unless the night was stopped first (round 26)
        report(f"{day} - STOPPED  nightly: stopped by signal {stop_seen[0]} before the script started")
    else:
        report(f"{day} - FAIL  nightly: could not start {sh}: {exc}")
        mail(f"nightly: could not start {sh}: {exc}")
    sys.exit(1)
for s in pending:                        # already in stop_seen: passed on, once
    try:
        child.send_signal(s)
    except OSError:
        pass
rc = child.wait()                        # PEP 475: retried after a handler
# One rule (round 21): if the sh ended with tonight's line still RUNNING (its
# own or this wrapper's) or not tonight's, its verdict never landed (it
# ended before writing one, or the write failed), and this writes one from
# what it knows -- never a run that looks hung, never yesterday's:
#   * a stop came through this wrapper (TERM, HUP, INT) -> STOPPED;
#   * otherwise a signal (an OOM kill; a SIGQUIT sent to the sh alone) ->
#     FAIL, mailed (round 22);
#   * exit 0, a PASS whose write failed -> PASS;
#   * any other exit (a set -u error, a check that failed, a FAIL whose
#     write failed) -> FAIL, mailed.
# Round 23: decided by the stop this wrapper saw, never by an exit code
# (pytest's own 3 is an internal error). Known limits: a stop that came
# after the sh had decided, with its write failed, reads STOPPED; a FAIL
# whose write failed may be mailed twice (the sh mails first); what a
# dead sh left running (the driver, and through it pytest) runs on unlocked
# -- under launchd the job's group is killed with it; a killpg here would
# hit a caller's own group.
first = (lines() or [""])[0]
if not first.startswith(day + " ") or first.startswith(f"{day} - RUNNING"):
    if stop_seen:
        report(f"{day} ? STOPPED  nightly: stopped by signal {stop_seen[0]}; "
               f"the script's own report never landed")
    elif rc == 0:
        report(f"{day} ? PASS  nightly: the script's own report could not be written")
    else:
        why = f"died of signal {-rc}" if rc < 0 else f"exited {rc} without a report"
        report(f"{day} ? FAIL  nightly: the script {why}")
        mail(f"nightly: the script {why}")
sys.exit(128 - rc if rc < 0 else rc)
PY
fi
unlocked="${NIGHTLY_UNLOCKED:-}"
[ -z "${NIGHTLY_LOCKED:-}" ] && unlocked="no venv python"
unset NIGHTLY_LOCKED NIGHTLY_SH NIGHTLY_UNLOCKED   # not into pytest, nor any script a test runs
wt="$common/nightly-worktree"
day="$(date +%Y-%m-%d)"
# This run's own files: a run earlier today keeps its own (3.396.I).
base="$logs/nightly-$day"; n=1
while [ -e "$base.log" ] || [ -e "$base-probe.jsonl" ] || [ -e "$base-failures.txt" ]; do
  n=$((n + 1)); base="$logs/nightly-$day-$n"
done
log="$base.log"; failures="$base-failures.txt"
rc=0; sha="-"; was_stopped=0; nodesk=""; probe_off=""     # sha: the commit tested; none until the refresh holds
drv=""; job=""; stopped=0
# TERM now and once more a second later (round 16): a TERM that lands in a
# job between its fork and its exec meets the sh's own trap there and is
# lost with the exec, and the job runs on unstopped. The driver keeps only
# the first stop; a git step dies of either.
stop_job() {
  kill -TERM "$1" 2>/dev/null
  ( sleep 1; kill -TERM "$1" 2>/dev/null ) > /dev/null 2>&1 &
}
trap 'stopped=1; was_stopped=1; [ -n "$drv" ] && stop_job "$drv"
      [ -n "$job" ] && stop_job "$job"' TERM HUP INT
# The night's line before anything can hang (round 14), after the trap (15):
# a run that dies in the fetch or the refresh leaves RUNNING, never
# yesterday's verdict.
# Tonight's line, with tonight's refused runs (their SKIPPED lines) and the
# verdicts it replaced ("earlier:") kept under it (rounds 17-18, 3.396.I). Known limit: one refused in the milliseconds
# between the grep and the mv is lost.
report() {
  skipped="$(grep -E "^($day - SKIPPED |earlier: $day )" "$logs/nightly-latest.txt" 2>/dev/null)"
  # Moved only if every write succeeded (round 20: a full disk wrote nothing,
  # the group still succeeded, and an empty file replaced the report).
  { printf '%s\n' "$1" && { [ -z "$skipped" ] || printf '%s\n' "$skipped"; }; } > "$logs/nightly-latest.txt.new.$$" \
    && mv "$logs/nightly-latest.txt.new.$$" "$logs/nightly-latest.txt" \
    || { rm -f "$logs/nightly-latest.txt.new.$$"; echo "nightly: could not write the report" >&2; }
}
report "$day - RUNNING  started $(date +%H:%M)${unlocked:+  (unlocked: $unlocked)}"
: > "$log"
# One step of the refresh, which a stop can end (round 15): sh runs a trap
# only after its foreground command, and a stalled fetch outlasts launchd's
# 20 s, so each step runs in the background and the trap's TERM reaches it.
# After a stop no further step runs.
# Until a background job is reaped, keeping its own code in $r: a trap ends
# a wait early, and a stop that reaches the sh twice can leave bash's wait
# answering before the job is gone (round 15). Capped (round 16): a reused
# pid must not hold the night.
reap() {
  wait "$1"; r=$?; _n=0
  while { [ $stopped -eq 1 ] || kill -0 "$1" 2>/dev/null; } && [ $_n -lt 90 ]; do
    stopped=0; _n=$((_n + 1)); wait "$1"; _w=$?
    if [ $_w -ne 127 ]; then r=$_w; elif kill -0 "$1" 2>/dev/null; then sleep 1; fi
  done
}
step() {
  [ $was_stopped -eq 1 ] && { r=130; return 130; }
  "$@" >> "$log" 2>&1 &
  job=$!
  [ $was_stopped -eq 1 ] && stop_job "$job"     # stopped before $job was known
  reap "$job"
  job=""
  return $r
}
# A stalled fetch must not hold the night either (round 11): git's own
# low-speed limit over https. Known limit: an ssh remote has no such limit
# (a default ssh command would override the user's core.sshCommand).
if ! step git -C "$main" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=120 \
    fetch -q origin dev; then
  rc=1; summary="fetch failed: $(tail -n 1 "$log")"     # names no commit: none was tested
else
  # Detached, forced and cleaned to the commit: a file a test left changed
  # cannot stop the refresh, and nothing carries over (3.76 J1). If that
  # fails (a directory deleted by hand and still registered, a bare one, a
  # `.git` pointing at a moved repo, a lock), the worktree is made again:
  # $wt is this script's own, inside .git, and `add -f -f` takes back a
  # registration even a locked one (J3). A failure of both is the night's
  # FAIL, reported and emailed like any other.
  { [ -e "$wt/.git" ] && step git -C "$wt" checkout -q -f --detach origin/dev \
      && step git -C "$wt" clean -q -ffdx; } \
    || { step rm -rf "$wt" && step git -C "$main" worktree add -q -f -f --detach "$wt" origin/dev; } \
    || { rc=1; summary="could not refresh $wt: $(tail -n 1 "$log")"; }
fi
# Stopped before the suite: no step after it ran. A refresh that failed on
# its own before the stop is still a FAIL (round 16): only a step the stop
# ended (> 128) or no failure at all reads STOPPED.
r=${r:-0}
if [ $was_stopped -eq 1 ] && { [ $rc -eq 0 ] || [ $r -gt 128 ]; }; then
  rc=130; summary="nightly: stopped before the suite ran"
fi
if [ $rc -eq 0 ]; then
  sha="$(git -C "$wt" rev-parse --short HEAD)"; [ -n "$sha" ] || sha="?"   # killed by a stop
  # A time limit (J2): launchd starts no second copy while one runs, so a
  # hung test would end every later night's report. pytest runs in its own
  # process group: on the limit it gets SIGINT (its teardown runs), then the
  # group SIGKILL a minute later. Stopping the job (TERM, HUP, INT) reaches
  # the driver through the trap: SIGINT, 10 s (launchd's ExitTimeOut is 20),
  # then SIGKILL. A stopped run reads STOPPED and sends no email (someone
  # stopped it; launchd allows 20 s). Known limit: a driver killed by SIGKILL
  # itself leaves the group running.
  # The desktop lock (3.129): the full suite is timed (live and browser
  # tests), so the driver holds `.git/heavy-run.lock` exclusive for it, as a
  # session's live run does: never beside another session's live run, suite
  # or training. It waits in the lock's queue (so new shared jobs line up
  # behind it and long ones step aside for it) for NIGHTLY_LOCK_WAIT_S
  # (7200), polling so a stop is still heard; then the night is SKIPPED, not
  # a FAIL, nothing is emailed, and the script exits 0. The wait is outside
  # the time limit. Asked for under a shared hold (Nested, a setup error
  # that never clears) it is a FAIL at once. A commit without
  # tools/desktop_lock.py, or a lock that cannot be used, runs unlocked,
  # said in the report.
  # 3.396.F: the per-test probe's file, beside the log; out by January 31, 2027.
  NIGHTLY_PROBE_LOG="$base-probe.jsonl" NIGHTLY_FAILURES_LOG="$failures" \
  "$main/.venv/bin/python" - "$wt" "$limit" "$main/.venv/bin/python" \
    "$lock_wait" "$mem_wait" >> "$log" 2>&1 <<'PY' &
import os, signal, subprocess, sys, time
wt, limit, py = sys.argv[1], float(sys.argv[2]), sys.argv[3]
lock_wait, mem_wait = float(sys.argv[4]), float(sys.argv[5])

# A stop only records itself; the driver polls. Nothing is raised from the
# handler, so no stop can land inside Popen, inside a wait that has reaped
# pytest but not kept its status, or into the cleanup (3.76 J2, rounds 2-7).
stop = {"sig": None, "at": None}

def stopped(sig, frame):
    if stop["sig"] is None:
        stop["sig"], stop["at"] = sig, time.monotonic()

# Handlers, not "ignore": a background job starts with SIGINT ignored, and an
# ignored signal would stay ignored in pytest; a handled one resets on exec.
for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
    if s == signal.SIGHUP and signal.getsignal(s) is signal.SIG_IGN:
        continue                         # nohup's, kept (round 19); INT is the sh's own
    signal.signal(s, stopped)

def kill(sig):
    try:
        os.killpg(p.pid, sig)
    except OSError:                      # gone, or a member we may not signal
        pass

# The unit's start window (3.396.B), "HH:MM-HH:MM": asked before the lock wait
# and again just before the suite. NIGHTLY_CLOCK, a file holding HH:MM, is a
# test hook. Known limit: a desktop suspended mid-suite goes on when it wakes.
def in_window():
    window = os.environ.get("NIGHTLY_WINDOW", "")
    if not window:
        return
    clock = os.environ.get("NIGHTLY_CLOCK", "")
    now = open(clock).read().strip() if clock else time.strftime("%H:%M")
    first, last = window.split("-")
    if first <= now <= last:
        print(f"start window {window}: {now} is inside", flush=True)
        return
    if hold is not None:
        hold.release()
    print(f"\nnightly: outside the start window {window}: it is {now}, the suite was not started")
    sys.exit(126)

env, hold = dict(os.environ), None
in_window()
sys.path.append(os.path.join(wt, "tools"))
try:
    import desktop_lock
except ImportError:
    desktop_lock = None
    print("desktop lock: none in this commit; the suite runs without it", flush=True)
if desktop_lock is not None:
    try:
        # 3.403: the nightly asks for low. A commit from before 3.403 has no
        # levels (its acquire takes no `default`), so it is asked without one.
        import inspect
        lvl = ({"default": "low"} if "default" in inspect.signature(desktop_lock.acquire).parameters
               else {})
        hold = desktop_lock.acquire("exclusive", "nightly full suite", **lvl,
                                    until=time.monotonic() + lock_wait,
                                    stop=lambda: stop["sig"] is not None)
    except desktop_lock.Busy as e:
        if stop["sig"] is None:              # a stop goes to its own check below
            print(f"\nnightly: desktop busy for {lock_wait:.0f} s: {e}")
            sys.exit(126)
    except desktop_lock.Nested as e:
        print(f"\nnightly: desktop lock: {e}")
        sys.exit(1)
    except OSError as e:                     # a read-only .git, a filesystem with no flock
        print(f"desktop lock: unusable ({e}); the suite runs without it", flush=True)
    if hold is not None:                 # the live tests' own locks pass through
        env[desktop_lock.ENV] = desktop_lock.token("exclusive")
# 3.396.B: room for the suite, as a fast tier asks (3.326, 3.391). Read under
# the exclusive hold, so no other suite is about to start; hence a short
# wait. Not `suite_slot()`: `ready` takes the slot and then the lock, so the
# lock and then the slot could hold each other.
floor = desktop_lock.mem_floor_mb() if hasattr(desktop_lock, "mem_room_mb") else 0
end = time.monotonic() + mem_wait
while floor > 0 and stop["sig"] is None:
    room = desktop_lock.mem_room_mb()
    if room is None or room >= floor:
        break
    if time.monotonic() >= end:
        if hold is not None:
            hold.release()
        print(f"\nnightly: low memory for {mem_wait:.0f} s: {room} MB of room, "
              f"the suite starts at {floor} MB")
        sys.exit(126)
    time.sleep(1)
if stop["sig"] is not None:              # stopped before pytest started (round 18)
    if hold is not None:
        hold.release()
    print(f"\nnightly: stopped by signal {stop['sig']}")
    sys.exit(124)
in_window()
# 3.396.B: the fast tier's memory cap (3.391), in a scope of its own. The
# scope runs pytest in place, so the pid, the group and the exit code stay
# pytest's. It outlives a driver killed by SIGKILL, for at most RuntimeMaxSec.
cmd, unit = [py, "-m", "pytest", "tests/", "-q", "-p", "no:cacheprovider"], ""
# 3.396.F: the per-test probe, in a commit that has it; else its file is not
# named to pytest at all.
if env.get("NIGHTLY_PROBE_LOG") and os.path.isfile(os.path.join(wt, "tools", "nightly_probe.py")):
    cmd += ["-p", "tools.nightly_probe"]
else:
    env.pop("NIGHTLY_PROBE_LOG", None)
# 3.396.I: each failure's text as it happens, likewise.
if env.get("NIGHTLY_FAILURES_LOG") and os.path.isfile(os.path.join(wt, "tools", "nightly_failures.py")):
    cmd += ["-p", "tools.nightly_failures"]
else:
    env.pop("NIGHTLY_FAILURES_LOG", None)
if hasattr(desktop_lock, "suite_limits"):
    unit = f"picar-nightly-suite-{os.getpid()}"
    cmd = desktop_lock.own_scope(cmd, [*desktop_lock.suite_limits(),
                                       f"RuntimeMaxSec={limit + 120:.0f}"], unit)
    if cmd[0] != "systemd-run":
        unit = ""
# pytest's tmp_path folders on disk, not in /tmp's RAM, and gone after (3.391 D).
tmp, fds = None, ()
try:
    import plan_section
    tmp = plan_section.run_tmp()
    tmp.__enter__()
    env["PYTEST_DEBUG_TEMPROOT"] = plan_section._RUN_TMP[-1][0]
    fds = tuple(fd for _, fd in plan_section._RUN_TMP)
except (ImportError, AttributeError, IndexError):    # a commit from before 3.391
    tmp = None
p = subprocess.Popen(cmd, cwd=wt, stdin=subprocess.DEVNULL, start_new_session=True, env=env,
                     pass_fds=fds, preexec_fn=getattr(desktop_lock, "oom_first", None))
why, deadline = None, time.monotonic() + limit
while p.poll() is None and stop["sig"] is None and time.monotonic() < deadline:
    time.sleep(0.2)
if p.poll() is None:                     # the limit, or a stop: SIGINT (pytest's teardown
    if stop["sig"] is None:              # stops what tests started), then SIGKILL
        why, end = f"timed out after {limit:.0f} s", time.monotonic() + 60
    else:
        why, end = f"stopped by signal {stop['sig']}", time.monotonic() + 10
    kill(signal.SIGINT)
    while p.poll() is None and time.monotonic() < end:
        if stop["at"] is not None:       # a stop in the limit's grace: 10 s from it
            end = min(end, stop["at"] + 10)  # (launchd's ExitTimeOut is 20)
        time.sleep(0.2)
kill(signal.SIGKILL)                     # whatever the run left behind in its group
rc = p.wait()
if unit:                                 # what a test left in a session of its own
    try:
        subprocess.run(["systemctl", "--user", "stop", f"{unit}.scope"], timeout=15,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass
if tmp is not None:
    tmp.__exit__(None, None, None)
if hold is not None:                     # the desktop lock: its note, then the lock
    hold.release()
# Its own line: pytest -q killed mid-line leaves no newline (round 7).
if why:
    print(f"\nnightly: {why}")
    sys.exit(124)
if rc < 0:                               # pytest itself killed (OOM, a crash): say so
    who, peak = desktop_lock.scope_oom_kill(unit) if unit else ("", "")
    print(f"\nnightly: pytest killed by signal {-rc}"
          + (f", out of memory ({who}, peak {peak or 'unknown'})" if who else ""))
    sys.exit(125)
sys.exit(rc)
PY
  drv=$!
  [ $was_stopped -eq 1 ] && stop_job "$drv"     # stopped before $drv was known
  reap "$drv"; rc=$r                  # the driver's own code, once it is gone
  drv=""                              # reaped: a later stop must not signal a reused pid
  # pytest's own summary ("N passed, M skipped in Xs") or the driver's line:
  # output a leftover server writes after it is not the night's summary
  # (round 8), nor its own "... in 0.03s" (round 14).
  w='(subtests )?(passed|failed|errors?|skipped|deselected|xfailed|xpassed|warnings?|rerun)'
  summary="$(grep -E "^nightly: |^(=+ )?[0-9]+ $w(, [0-9]+ $w)* in [0-9.]+s( \(.*\))?( =+)?\$|^(=+ )?no tests ran in " "$log" | tail -n 1)"
  # A driver killed before it wrote a line of its own: by a stop (round 20)
  # or by anything else, an OOM kill (round 21).
  if [ -z "$summary" ] && [ $rc -gt 128 ]; then
    if [ $was_stopped -eq 1 ]; then summary="nightly: stopped by signal $((rc - 128))"
    else summary="nightly: the driver died of signal $((rc - 128))"; fi
  fi
  [ -n "$summary" ] || summary="$(tail -n 1 "$log")"
  # The suite ran without the desktop lock (3.129): said in the report, apart
  # from "(unlocked: ...)", which is the nightly's own lock.
  nodesk="$(grep -m 1 -E '^desktop lock: (none|unusable)' "$log" | sed 's/^desktop lock: //')"
  # 3.396.F: a probe that turned itself off says so; the verdict is the suite's.
  probe_off="$(grep -m 1 '^nightly probe: off' "$log" | sed 's/^nightly probe: off: //')"
fi
# STOPPED only when the stop ended the run: the driver's own line decides
# when it wrote one; otherwise it died of the signal. A FAIL or a timeout a
# late stop landed on is still a FAIL.
busy=0
case "$summary" in
  "nightly: stopped "*) by_stop=1 ;;      # by a signal, or before the suite ran
  "nightly: desktop busy "*|"nightly: low memory "*|"nightly: outside the start window "*) by_stop=0; [ $rc -eq 126 ] && busy=1 ;;   # 3.129
  "nightly: "*) by_stop=0 ;;
  *) by_stop=0; [ $was_stopped -eq 1 ] && [ $rc -gt 128 ] && by_stop=1 ;;
esac
if [ $rc -eq 0 ]; then verdict=PASS; elif [ $by_stop -eq 1 ]; then verdict=STOPPED
elif [ $busy -eq 1 ]; then verdict=SKIPPED; rc=0; else verdict=FAIL; fi
report "$day $sha $verdict  $summary${unlocked:+  (unlocked: $unlocked)}${nodesk:+  (no desktop lock: $nodesk)}${probe_off:+  (probe off: $probe_off)}"
head -n 1 "$logs/nightly-latest.txt"

# 3.396.B: the tests that keep needing a retry, with their owners, under the
# verdict. Never part of it.
flaky=""
if [ -f "$wt/tools/retry_owners.py" ]; then
  flaky="$("$main/.venv/bin/python" "$wt/tools/retry_owners.py" "$common/plan-gate/timing-retries.log" "$wt" 2>> "$log")"
  [ -n "$flaky" ] && printf '%s\n' "$flaky" >> "$logs/nightly-latest.txt"
fi

# On failure only, an email through Amazon SES (user, 2026-10-09) to $to. A
# skipped night is shown by `plan_section.py board` (3.396.B).
if [ "$verdict" = FAIL ] && [ -n "$to" ]; then
  aws="$(command -v aws || echo /usr/local/bin/aws)"
  failed="$(grep -E '^(FAILED|ERROR) ' "$log" | head -20)"
  # A run that ended before pytest's summary: from the text kept as it went.
  [ -n "$failed" ] || failed="$(grep -E '^(FAILED|ERROR) ' "$failures" 2>/dev/null | head -20)"
  body="Nightly full suite FAILED on origin/dev $sha ($day).

$summary

$failed

$flaky

Full log: $log"
  [ -s "$failures" ] && body="$body
Each failure's text: $failures"
  "$aws" sesv2 send-email --region us-east-2 \
    --from-email-address "$to" \
    --destination "ToAddresses=$to" \
    --content "$(python3 -c 'import json,sys; print(json.dumps({"Simple": {"Subject": {"Data": sys.argv[1]}, "Body": {"Text": {"Data": sys.argv[2]}}}}))' \
      "vision-picar nightly suite FAILED ($sha)" "$body")" \
    >/dev/null 2>>"$logs/nightly-job.log" || echo "$day email failed (see nightly-job.log)" >> "$logs/nightly-latest.txt"
fi
exit $rc
