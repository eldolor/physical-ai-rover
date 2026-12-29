# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bar 5's two mutations, made in the source of a copy of the tree, and
`tests/test_ros_ramp_3450.py` run on each, 3 times. The tree itself is not touched.

    python evaluations/ros-ramp-3450/mutations.py <out.txt>
"""
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NEED = "            need = self.required_clearance_cm(v_bar, creep=self._creep_asked)\n"
MUTATIONS = {
    "none": None,
    "ramp twists get the 3 cm creep margin": (
        "robot/safety.py", NEED,
        NEED + "            if self._asked_v_m_s and abs(v_bar) < self._asked_v_m_s - 1e-6:\n"
               "                need = CREEP_MARGIN_CM\n"),
    "the ramp's gain 2.0 to 1.0": ("robot/ros_drive.py", "\nLINEAR_GAIN_PER_S = 2.0\n", "\nLINEAR_GAIN_PER_S = 1.0\n"),
}


def tree(into, change):
    files = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard", "--", "*.py", "*.yaml", "*.json", "*.ini",
                            "*.toml", "*.cfg", "sim", "bodies", "config"], check=True, capture_output=True, text=True).stdout
    for f in set(files.split("\n")) - {""}:
        if (ROOT / f).is_file() and not f.startswith("service/"):
            (into / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / f, into / f)
    if change:
        name, old, new = change
        text = (into / name).read_text()
        if text.count(old) != 1:
            raise SystemExit(f"{name}: the mutation's place is not there once")
        (into / name).write_text(text.replace(old, new))


def trial(name):
    with tempfile.TemporaryDirectory() as d:
        tree(Path(d), MUTATIONS[name])
        said = []
        for _ in range(3):
            p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_ros_ramp_3450.py"],
                               cwd=d, capture_output=True, text=True)
            failed = sorted(re.findall(r"^FAILED tests/test_ros_ramp_3450\.py::(\S+)", p.stdout, re.M))
            said.append((p.returncode, failed, p.stdout.strip().split("\n")[-1]))
    return name, said


if __name__ == "__main__":
    ok, lines = True, []
    with ThreadPoolExecutor(3) as pool:
        for name, said in pool.map(trial, MUTATIONS):
            red = [code == 1 and bool(failed) for code, failed, _ in said]
            good = not any(red) and all(c == 0 for c, _, _ in said) if name == "none" else all(red)
            ok &= good and len({str(f) for _, f, _ in said}) == 1
            lines.append(f"{name}: red {sum(red)} of 3{'' if good else '  NOT AS IT SHOULD BE'}; {said[0][2]}")
            lines += [f"    {f}" for f in said[0][1]]
    text = "\n".join(lines) + "\n"
    print(text, end="")
    Path(sys.argv[1]).write_text(text)
    sys.exit(not ok)
