# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.U: its tests on dev's page, and on pages broken by hand, 3 times each.

    .venv/bin/python evaluations/twin-ux-3399/U/pages.py [page ...]

Each page is this commit's tree in a worktree of its own, with `web-twin/app.js`
changed. A case that must fail has to fail 3 of 3, one that must pass to pass
3 of 3. Exits 1 on any other count. Simulator, Chromium.
"""
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[3]
TESTS = "tests/test_ui_stop_mark_3399.py"
X1 = "after_the_page_has_spoken"
X2 = "second_tap_is_out"
# page: (what is changed, or whose `app.js` it is; cases that must fail; cases that must pass)
PAGES = {
    "dev": ("5ccf7411d", f"{X1} or {X2} or (late_robot_after and refusal) or any_later_taps"
            " or leaves_the_search_said or (does_not_come_back_once and late)",
            "(does_not_come_back_once and early) or (late_robot_after and answer) or words_are_gone or both_fail_is or one_server_connected"
            " or takes_a_later_taps or long_gone or bring_back_a_failure"),
    "before-the-review": ("179366906", f"({X2} and taken) or any_later_taps or takes_a_later_taps or long_gone",
                          f"{X2} and (hangs or fails)"),
    "before-the-second-opinion": ("c6b5a0b12", "leaves_the_search_said", "does_not_come_back_once"),
    "before-the-last-review": ("4bb8a7fd6", "bring_back_a_failure",
                               "leaves_the_search_said or does_not_come_back_once"),
    "always-back": (("if (told && !asked && again.every(out)) part", "if (told && !asked) part"),
                    "does_not_come_back_once", "leaves_the_search_said"),
    "back-for-good": (("        if (again.length) firstAnswer", "        if (false) firstAnswer"),
                      "leaves_the_search_said", "does_not_come_back_once"),
    "asked-stays": (("joined = true; asked = false; }", "joined = true; }"), f"{X1} or late_robot_after", ""),
    "never-redrawn": (("      if (allOut) firstAnswer", "      if (false) firstAnswer"),
                      f"({X2} and (taken or fails)) or any_later_taps", f"{X2} and hangs"),
    "one-of-two-taken": (("part.spoke.forEach(function (own) { own.remove(); })", "part.spoke[0].remove()"),
                         "both_fail_is", ""),
    "bar-skips-a-robot-marked-down": (("      tap = stopRobotToo(search);\n      if (tap) stops",
                                       "      tap = null;\n      if (tap) stops"),
                                      "one_server_connected and autopilot", "one_server_connected and robot"),
    "bar-needs-the-autopilot": (("    btn.disabled = true;\n    const stops",
                                 "    if (!state.brainConnected) return;\n    btn.disabled = true;\n    const stops"),
                                "one_server_connected and robot", "one_server_connected and autopilot"),
}


def run(tree, which, want):
    """Every case of `which`, 3 times; True if each ended as `want` each time."""
    if not which:
        return True
    ids = [n for n in subprocess.run(
        [sys.executable, "-m", "pytest", TESTS, "--collect-only", "-q", "-k", which],
        cwd=tree, capture_output=True, text=True).stdout.splitlines() if "::" in n]
    counts = {n: 0 for n in ids}
    for _ in range(3):
        out = subprocess.run([sys.executable, "-m", "pytest", TESTS, "-q", "-rA", "-n", "4", "-k", which],
                             cwd=tree, capture_output=True, text=True).stdout
        for n in re.findall(rf"^{want} (\S.*?\])(?: - .*)?$", out, re.M):
            counts[n] += 1
    for n, c in counts.items():
        print(f"  {want} {c} of 3  {n.split('::')[1]}", flush=True)
    return bool(ids) and set(counts.values()) == {3}


def main():
    ok = True
    for name in sys.argv[1:] or PAGES:
        change, fail, passes = PAGES[name]
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp) / "tree"
            subprocess.run(["git", "worktree", "add", "-q", "--detach", tree, "HEAD"], cwd=ROOT, check=True)
            try:
                app = tree / "web-twin/app.js"
                if isinstance(change, str):
                    app.write_bytes(subprocess.run(["git", "show", f"{change}:web-twin/app.js"], cwd=ROOT,
                                                   capture_output=True, check=True).stdout)
                else:
                    text = app.read_text()
                    assert text.count(change[0]) == 1, (name, text.count(change[0]))
                    app.write_text(text.replace(*change))
                print(name, flush=True)
                ok = run(tree, fail, "FAILED") and run(tree, passes, "PASSED") and ok
            finally:
                subprocess.run(["git", "worktree", "remove", "--force", tree], cwd=ROOT, check=True)
    print("as expected" if ok else "NOT as expected")
    sys.exit(not ok)


if __name__ == "__main__":
    main()
