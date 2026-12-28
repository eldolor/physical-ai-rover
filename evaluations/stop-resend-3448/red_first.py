# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448's bar 9: the code broken one part at a time, each in a copy of the tree, and
whether the test named for that part then fails.

    python evaluations/stop-resend-3448/red_first.py ROWS.jsonl [--only WORD]

`red` is true only when a test failed, and the same tests pass in a copy with nothing
broken. A break whose text is no longer in the code is a row with `error`. A break that
has a good row for this control/, test file and break is not made again, so a stopped run
goes on with the same line; every other row of an older run leaves the file."""
import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
# (name, what of bar 9 it stands for, file, the code, the broken code, the test's file, its -k)
BREAKS = [('raise sends none',
  '',
  'control/brain_server.py',
  '                robot().stop()\n                sent.settle()\n            except',
  "                raise OSError('x')\n            except",
  'tests/test_stop_resend_3448.py',
  'raises_before'),
 ('zones not waited',
  '',
  'control/brain_server.py',
  'and not work.wait(left(END_WRITE_S))',
  'and False',
  'tests/test_stop_resend_3448.py',
  'right_after_a_stop'),
 ('held no thread',
  '',
  'control/shutdown_stop.py',
  '            self._voiding = None\n            return False\n        self._lifted',
  '            return False\n        self._lifted',
  'tests/test_stop_resend_3448.py',
  'blocks_no_start'),
 ('fallback waits',
  '',
  'control/brain_server.py',
  '                stop_runner(runner, sent)\n'
  '                finish_record(runner)\n'
  '            finally:\n'
  '                done.set()',
  '                end()\n            finally:\n                done.set()',
  'tests/test_stop_resend_3448.py',
  'no_other_ends'),
 ('put back first',
  '',
  'control/brain_server.py',
  'put_back = stopping.put_back_beside(left(END_WRITE_S))',
  'r_ = stopping.put_back_lifted(left(END_WRITE_S)); put_back = lambda: r_',
  'tests/test_stop_resend_3448.py',
  'waits_for_the_debrief'),
 ('handler sends on the loop',
  'part 3',
  'control/brain_server.py',
  '                handed = True\n                end_off_loop(runner)\n',
  '                runner.stop(LOOP_CANCELLED_NOTE)\n',
  'tests/test_stop_resend_3448.py',
  'hold_the_brain or pages_own'),
 ('every cancel handed off',
  'M117 1',
  'control/brain_server.py',
  '            if getattr(runner, "operator_stopped", False):\n                # 3.448',
  '            if True:\n                # 3.448',
  'tests/test_stop_resend_3448.py',
  'no_stop_keeps'),
 ('answer not cut',
  '',
  'control/brain_server.py',
  'by = time.monotonic() + STOP_ANSWER_S',
  'by = time.monotonic() + 15',
  'tests/test_stop_resend_3448.py',
  'pages_own'),
 ('begin after not-running',
  '',
  'control/mission_runner.py',
  '            self.end_stop.begin()       # before a start can see this mission as over\n'
  '            self._running = False\n',
  '            self._running = False\n            self.end_stop.begin()\n',
  'tests/test_stop_resend_3448.py',
  'reads_as_over'),
 ('begin only in thread (mission)',
  'M117 2',
  'control/brain_server.py',
  '            sent.begin()                    # out from here',
  '            pass  # out from here',
  'tests/test_stop_resend_3448.py',
  'before_its_thread'),
 ('registered after thread',
  'M117 2',
  'control/brain_server.py',
  '        stops_out.append(sent)              # before',
  '        pass  # before',
  'tests/test_stop_resend_3448.py',
  'before_its_thread'),
 ('no launch wait',
  '',
  'control/brain_server.py',
  '            while a_stop_is_out():',
  '            while False:',
  'tests/test_stop_resend_3448.py',
  'no_mission_starts'),
 ('no stopped check after wait',
  '',
  'control/brain_server.py',
  '            refuse_if_stopping()\n'
  '            if build["stopped"]:\n'
  '                raise HTTPException(status_code=409,\n'
  '                                    detail="Stopped while the mission was being set up.")\n'
  '            # 3.137',
  '            # 3.137',
  'tests/test_stop_resend_3448.py',
  'ends_a_start_that_waits'),
 ('failed not resent',
  '',
  'control/brain_server.py',
  'sent = runner.end_stop = send_stop()',
  'pass',
  'tests/test_stop_resend_3448.py',
  'sent_again or unheard_one'),
 ('pending resent',
  '',
  'control/brain_server.py',
  'elif ended_already and not sent.out:',
  'elif ended_already:',
  'tests/test_stop_resend_3448.py',
  'unheard_one or own_end'),
 ('heard answered as true',
  '',
  'control/brain_server.py',
  ' or (ended_already and sent.heard):',
  ':',
  'tests/test_stop_resend_3448.py',
  'says_so'),
 ('always true',
  'part 4',
  'control/brain_server.py',
  '            answered = sent.heard is True\n',
  '            answered = True\n',
  'tests/test_stop_resend_3448.py',
  'refused_stop or hold_the_brain'),
 ('midmission settles end',
  '',
  'control/mission_runner.py',
  'self._safe_stop(self.end_stop)',
  'self._safe_stop()',
  'tests/test_stop_resend_3448.py',
  'says_so'),
 ('no-thread fallback',
  '',
  'control/brain_server.py',
  '                stop_runner(runner, sent)\n                finish_record(runner)\n            finally:',
  '                pass\n            finally:',
  'tests/test_stop_resend_3448.py',
  'no_thread_to'),
 ('no restore generation',
  'zones over the dock',
  'control/brain_server.py',
  '            runner.restore_generation = generation      #',
  '            pass      #',
  'tests/test_stop_resend_3448.py',
  'zones_back'),
 ('no restore',
  'zones over the dock',
  'control/brain_server.py',
  '                    _nogo_restore(runner, generation)\n'
  '            except Exception as e:  # noqa: BLE001 -- the store keeps them; the keeper',
  '                    pass\n            except Exception as e:  # noqa: BLE001 -- the store keeps them; the keeper',
  'tests/test_stop_resend_3448.py',
  'zones_back'),
 ('idle says ok',
  'part 2',
  'control/brain_server.py',
  '            if not await _until_set(sent.done, by) or not sent.heard:',
  '            await _until_set(sent.done, by)\n            if False:',
  'tests/test_stop_resend_3448.py',
  'no_mission_says or refusal_with'),
 ('words dropped',
  '',
  'control/brain_server.py',
  'did not take the Stop ({sent.error})',
  'did not take the Stop',
  'tests/test_stop_resend_3448.py',
  'refusal_with'),
 ('relatch not held',
  'part 1',
  'control/brain_server.py',
  'held = stopping.hold_put_back(start_id)',
  'held = False',
  'tests/test_stop_resend_3448.py',
  'put_back_with_no or proxys_404'),
 ('hook relatch fail not voided',
  '',
  'control/shutdown_stop.py',
  'return can_void and self._void_until(start_id, by)',
  'return False',
  'tests/test_stop_resend_3448.py',
  'tries_again'),
 ('hook one void',
  '',
  'control/shutdown_stop.py',
  '            if left <= 0:\n                return False\n            time.sleep(min(HOOK',
  '            return False\n            time.sleep(min(HOOK',
  'tests/test_stop_resend_3448.py',
  'tries_again or still_unanswered'),
 ('valve gone',
  '',
  'control/stop_sent.py',
  'and time.monotonic() - self._began < GIVEN_UP_S',
  '',
  'tests/test_stop_resend_3448.py',
  'for_ever'),
 ('settle twice',
  '',
  'control/stop_sent.py',
  '        if self.done.is_set():\n            return\n',
  '',
  'tests/test_stop_resend_3448.py',
  'settled_once'),
 ('record finished never',
  '',
  'control/brain_server.py',
  '                finish_record(runner)\n                generation',
  '                generation',
  'tests/test_stop_resend_3448.py',
  'says_so'),
 ('claim waited inline',
  '',
  'control/brain_server.py',
  'timeout=max(0.0, by - time.monotonic())))[0]',
  'timeout=10))[0]',
  'tests/test_stop_resend_3448.py',
  'late_checks'),
 ('generation read late',
  '',
  'control/brain_server.py',
  '            if state["reconfirm"] is _CLAIMED:\n'
  '                state["reconfirm"] = None\n'
  '                start_reconfirm(runner, generation)',
  '            if True:\n'
  '                state["reconfirm"] = None\n'
  '                start_reconfirm(runner, state["generation"])',
  'tests/test_arrival_reconfirm.py',
  'start_during_a_stop'),
 ('a 401 read as heard',
  'a 401 to the /stop',
  'control/brain_server.py',
  '            answered = sent.heard is True\n',
  '            answered = True\n',
  'tests/test_stop_resend_3448.py',
  'refused_stop and 401'),
 ('a 500 read as heard',
  'a 500 to the /stop',
  'control/brain_server.py',
  '            answered = sent.heard is True\n',
  '            answered = True\n',
  'tests/test_stop_resend_3448.py',
  'refused_stop and 500'),
 ("relatch not held, a proxy's 404",
  "a proxy's 404 to the relatch",
  'control/brain_server.py',
  'held = stopping.hold_put_back(start_id)',
  'held = False',
  'tests/test_stop_resend_3448.py',
  'proxys_404'),
 ("every /stop taken for the end's",
  'a mid-mission /stop',
  'control/mission_runner.py',
  '            if sent is not None:\n                sent.settle(error)',
  '            (sent or self.end_stop).settle(error)',
  'tests/test_stop_resend_3448.py',
  'mid_mission'),
 ('the answer waits for the other end',
  "a mission's own end, the server silent",
  'control/brain_server.py',
  'by = time.monotonic() + STOP_ANSWER_S',
  'by = time.monotonic() + 15',
  'tests/test_stop_resend_3448.py',
  'own_end'),
 ('the relatch takes all the time',
  '',
  'control/shutdown_stop.py',
  'min(HOOK_RELATCH_S, left / 2) if can_void else left',
  'left',
  'tests/test_stop_resend_3448.py',
  'leaves_time'),
 ('no void with no thread',
  '',
  'control/shutdown_stop.py',
  '            done = self._void_inline(within_s)\n',
  '            done = self.put_back_lifted(within_s)\n',
  'tests/test_stop_resend_3448.py',
  'shutdown_with_no_thread'),
 ('a void past the deadline',
  '',
  'control/shutdown_stop.py',
  ' or within_s < VOID_TIMEOUT_S',
  '',
  'tests/test_stop_resend_3448.py',
  'keeps_to_the_hooks'),
 ('a void with nothing lifted',
  '',
  'control/shutdown_stop.py',
  '        if not (self._lifted or self.waiting or not self._no_lift_in_flight.is_set()):\n            return True\n',
  '',
  'tests/test_stop_resend_3448.py',
  'keeps_to_the_hooks'),
 ('no /stop with no thread',
  '',
  'control/brain_server.py',
  'the event loop sends it")\n            send()\n',
  'the event loop sends it")\n            sent.settle(RuntimeError())\n',
  'tests/test_stop_resend_3448.py',
  'no_mission_is_sent'),
 ('held, and still lifted',
  '',
  'control/shutdown_stop.py',
  '        self._lifted = None                 # a shutdown undoes it by this ID, no other\n',
  '',
  'tests/test_stop_resend_3448.py',
  'voids_alone'),
 ("a blind camera tick writes the end's",
  'a mid-mission /stop',
  'control/mission_runner.py',
  '        self._safe_stop()\n        if failures < budget:\n            self.idle(CAMERA_RETRY_S)',
  '        self._safe_stop(self.end_stop.begin())\n'
  '        if failures < budget:\n'
  '            self.idle(CAMERA_RETRY_S)',
  'tests/test_stop_resend_3448.py',
  'failed_tick'),
 ("a blind vision tick writes the end's",
  'a mid-mission /stop',
  'control/mission_runner.py',
  '        self._safe_stop()\n        if failures < budget:\n            return self._running',
  '        self._safe_stop(self.end_stop.begin())\n        if failures < budget:\n            return self._running',
  'tests/test_stop_resend_3448.py',
  'failed_tick'),
 ("a lost link writes the end's",
  'a mid-mission /stop',
  'control/mission_runner.py',
  '        self._safe_stop()\n        if end is not None:',
  '        self._safe_stop(self.end_stop.begin())\n        if end is not None:',
  'tests/test_stop_resend_3448.py',
  'failed_tick'),
 ("a lost read writes the end's",
  'a mid-mission /stop',
  'control/mission_runner.py',
  '            self._safe_stop()\n            self.idle(LINK_RETRY_S)',
  '            self._safe_stop(self.end_stop.begin())\n            self.idle(LINK_RETRY_S)',
  'tests/test_stop_resend_3448.py',
  'only_the_missions_end'),
 ("a return's first stop writes the end's",
  'a mid-mission /stop',
  'control/mission_runner.py',
  '        if go:\n            self._safe_stop()',
  '        if go:\n            self._safe_stop(self.end_stop.begin())',
  'tests/test_stop_resend_3448.py',
  'only_the_missions_end'),
 ('a shutdown with no thread ends early',
  '',
  'control/shutdown_stop.py',
  '        except RuntimeError:\n            logger.exception("no thread for %s: it runs here", name)',
  '        except ZeroDivisionError:\n            logger.exception("no thread for %s: it runs here", name)',
  'tests/test_stop_resend_3448.py',
  'whole_hook'),
 ('a thread that never started is joined',
  '',
  'control/shutdown_stop.py',
  '        thread.start()\n        self._threads.append(thread)        # started: `settle()` joins it\n',
  '        self._threads.append(thread)\n        thread.start()\n',
  'tests/test_stop_resend_3448.py',
  'whole_hook'),
 ("the shutdown's end that raises sends none",
  '',
  'control/shutdown_stop.py',
  '                sent.settle(self._stop_once(self._state.get("robot")))',
  '                pass',
  'tests/test_stop_resend_3448.py',
  'running_missions_end_still')]


def whole(test):
    """Whether every test of the file passes in such a copy, with nothing broken."""
    return run(test, "", None)[0] == 0


def one(row, code_hash, passes):
    name, part, file, code, broken, test, k = row
    got = {"cell": "red", "arm": "branch", "code": code_hash, "name": name, "part": part, "test": f"{test} -k '{k}'"}
    if not passes[test]:
        return {**got, "red": False, "error": "its tests do not pass on the code as it is"}
    if (REPO / file).read_text().count(code) != 1:
        return {**got, "red": False, "error": f"the code is there {(REPO / file).read_text().count(code)} times"}
    try:
        rc, failed = run(test, k, (file, code, broken))
    except subprocess.TimeoutExpired:
        return {**got, "red": False, "error": "its test hung"}
    return {**got, "red": rc == 1 and bool(failed), "failed": failed}


def run(test, k, change):
    with tempfile.TemporaryDirectory(prefix="r3448-") as tmp:
        root = Path(tmp)
        for e in REPO.iterdir():
            if e.name in ("control", "tests"):
                shutil.copytree(e, root / e.name, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
            elif e.name not in (".git", ".claude"):
                (root / e.name).symlink_to(e)
        if change is not None:
            file, code, broken = change
            (root / file).write_text((root / file).read_text().replace(code, broken))
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:warnings",
                            test, "-k", k], cwd=root, capture_output=True, text=True, timeout=180,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return r.returncode, [ln.split(" ")[1].split("::")[-1] for ln in r.stdout.splitlines() if ln.startswith("FAILED ")]


def git(*words):
    return subprocess.run(["git", *words], cwd=REPO, capture_output=True, text=True, check=True).stdout


def made_of(row):
    """The break's own words and its test file: a row stands for these."""
    return hashlib.sha256(repr(row).encode() + (REPO / row[5]).read_bytes()).hexdigest()[:12]


def rows_of(path):
    """The whole rows of the file: a kill can cut the last one."""
    out = []
    for line in path.read_text().splitlines() if path.exists() else ():
        try:
            out.append(json.loads(line))
        except ValueError:
            print("a cut row is made again:", line[:60], flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--only", default="")
    ap.add_argument("--lanes", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true", help="say what would be made, and change nothing")
    a = ap.parse_args()
    code = git("rev-parse", "HEAD:control").strip()[:12] + ("+" if git("status", "--porcelain", "control") else "")
    out = Path(a.out)
    of = {b[0]: made_of(b) for b in BREAKS}
    old = rows_of(out)
    if code.endswith("+") or any(r["cell"] != "red" for r in old):
        raise SystemExit("control/ is not committed, or the file holds other runs: nothing is made or changed")
    kept = [r for r in old if r["code"] == code and "error" not in r and r.get("of") == of.get(r["name"])]
    done = {r["name"] for r in kept}
    breaks = [b for b in BREAKS if a.only in b[0] and b[0] not in done]
    if a.dry_run:
        print(f"branch {code}: would make {len(breaks)} breaks")
        return
    whole_file = out.with_suffix(".part")               # a kill here loses no row
    whole_file.write_text("".join(json.dumps(r) + "\n" for r in kept))
    whole_file.replace(out)
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as pool, open(out, "a", buffering=1) as f:
        named = sorted({b[5] for b in breaks})
        passes = dict(zip(named, pool.map(whole, named)))
        for row in pool.map(lambda b: {**one(b, code, passes), "of": of[b[0]]}, breaks):
            f.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
