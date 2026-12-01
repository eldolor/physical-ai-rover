# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Y3 (3.273) criteria b and c: every environment variable read in brain/
control/ robot/ world/ sim/ has a row in the generated docs/guides/ENV.md,
and "" means unset for every variable not on the exception list.

tools/env_registry.py is the scanner and the generator; these tests are its
gate. The criterion-c fixes each have a behaviour test below as well, so a
reverted fix fails twice: by its shape and by what it does.
"""

import ast
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import env_registry as reg  # noqa: E402


@pytest.fixture(scope="module")
def scanned():
    return reg.scan()


# --- criterion b: the registry -------------------------------------------------
def test_b_every_read_resolves_to_a_name(scanned):
    _, unresolved = scanned
    assert unresolved == [], f"reads whose variable the scan cannot name: {unresolved}"


def test_b_every_read_variable_has_a_row(scanned):
    reads, _ = scanned
    missing = sorted(set(reg.by_name(reads)) - set(reg.ROWS))
    assert missing == [], f"read in the code, no row in tools/env_registry.py ROWS: {missing}"


def test_b_no_row_for_a_variable_nothing_reads(scanned):
    reads, _ = scanned
    dead = sorted(set(reg.ROWS) - set(reg.by_name(reads)))
    assert dead == [], f"ROWS names variables nothing in the five packages reads: {dead}"


def test_b_every_read_variable_appears_in_env_md(scanned):
    reads, _ = scanned
    text = reg.ENV_MD.read_text()
    missing = [n for n in reg.by_name(reads) if f"`{n}`" not in text]
    assert missing == []


def test_b_env_md_is_generated_and_current(scanned):
    reads, _ = scanned
    assert reg.ENV_MD.read_text() == reg.render(reads), \
        "docs/guides/ENV.md is stale: run `python tools/env_registry.py --write`"


def test_b_the_scan_sees_every_read_form(tmp_path):
    """getenv, get, a subscript, `in`, a module constant, a loop over a dict,
    and a helper's parameter: each is found and named."""
    pkg = tmp_path / "brain"
    pkg.mkdir()
    (pkg / "m.py").write_text(textwrap.dedent('''
        import os
        NAME = "A_CONST"
        PAIRS = {"x": "A_LOOP_ONE", "y": "A_LOOP_TWO"}
        a = os.getenv("A_GETENV")
        b = os.environ.get("A_GET")
        def f():
            if "A_IN" in os.environ:
                return os.environ["A_IN"]
            for key, env in PAIRS.items():
                os.environ.get(env, "")
            return os.environ.get(NAME) or 1
        def g():
            def setting(env, default):
                return os.environ.get(env) or default
            return setting("A_PARAM", 1)
    '''))
    reads = [r for r in reg.scan_file(pkg / "m.py", tmp_path)[0]]
    assert {r.name for r in reads} == {"A_CONST", "A_LOOP_ONE", "A_LOOP_TWO", "A_GETENV",
                                       "A_GET", "A_IN", "A_PARAM"}


def test_b_depth_drop_says_it_has_no_yaml_twin():
    """Y2's item 3: `hardware.depth_drop` is refused by name (amendment 8: env only)."""
    what, twin = reg.ROWS["ROBOT_DEPTH_DROP"]
    assert twin == reg.NO_YAML_TWIN
    row = next(l for l in reg.ENV_MD.read_text().splitlines() if l.startswith("| `ROBOT_DEPTH_DROP`"))
    assert "no yaml twin" in row and "hardware.depth_drop" in row


# --- criterion c: the empty-value rule --------------------------------------------
def test_c_the_empty_value_rule_holds_outside_the_exception_list(scanned):
    reads, _ = scanned
    bad = [f"{r.name} at {r.path}:{r.line} ({r.shape})" for r in reg.empty_rule_departures(reads)]
    assert bad == [], "\n".join(["\"\" must mean unset (or list the variable in EXCEPTIONS "
                                 "with its reason):"] + bad)


def test_c_every_exception_is_still_needed(scanned):
    """An exception whose every read now conforms is stale: drop it."""
    reads, _ = scanned
    names = reg.by_name(reads)
    stale = [n for n in reg.EXCEPTIONS if all(r.conforms for r in names.get(n, []))]
    assert stale == []


def test_c_the_exception_list_is_the_section_files():
    """Written before the code (D-9): the same names as the section file's table."""
    text = (ROOT / "docs/plans/ros-alignment/3.273-y3-config-parity.md").read_text()
    table = text.split("**Exceptions**")[1].split("**Today's departures")[0]
    documented = {line.split("`")[1] for line in table.splitlines() if line.startswith("| `")}
    assert documented == set(reg.EXCEPTIONS)


@pytest.mark.parametrize("src, ok", [
    ('os.environ.get("N", "")', True),
    ('os.environ.get("N", "").strip().lower()', True),
    ('os.environ.get("N") or 3', True),
    ('1 if os.environ.get("N") else 2', True),
    ('os.environ.get("N") == "fake"', True),
    ('os.environ.get("N", "1") != "0"', True),
    ('os.environ.get("N", "1") == "1"', False),     # "" -> False, unset -> True
    ('os.environ.get("N", "8")', False),
    ('os.environ.get("N")', False),
    ('os.environ.get("N").strip()', False),
    ('3 or os.environ.get("N")', False),
    ('os.environ.get("N", d) or 0', False),
])
def test_c_the_shapes(src, ok):
    tree = ast.parse("import os\nx = " + src)
    reg._parents(tree)
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and getattr(n.func, "attr", "") == "get")
    assert reg.classify(call)[0] is ok, reg.classify(call)


# --- criterion c, by behaviour: the fixed reads --------------------------------------
_ADMIN_NUMBERS = {"JUDGE_SAMPLE_FRAMES": 8, "COLLISION_MAX_CHECKS": 12,
                  "REPLAY_MIN_COVERAGE": 0.8, "REPLAY_DEADLINE_S": 600.0}


def test_c_the_walks_service_starts_with_its_numbers_empty():
    """"" crashed control/admin_server.py at import (int("")). In a child
    process, so no module this suite holds is reloaded."""
    import json
    import os
    import subprocess
    env = {**os.environ, "BEDROCK_JUDGE_MODEL_ID": "", **{n: "" for n in _ADMIN_NUMBERS}}
    code = ("import json, control.admin_server as a; print(json.dumps("
            "{n: getattr(a, n) for n in %r} | {'model': a.JUDGE_MODEL_ID}))" % list(_ADMIN_NUMBERS))
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert {n: got[n] for n in _ADMIN_NUMBERS} == _ADMIN_NUMBERS
    assert got["model"].startswith("us.anthropic.")


def test_c_the_fake_lidar_defaults_with_its_variables_empty(monkeypatch):
    import sim.fake_lidar as fl
    from sim.body_state import DEFAULT_NAME
    for name in ("ROBOT_LIDAR", "SIM_BODY_SHM", "SIM_LIDAR_DROP", "SIM_LIDAR_CORRUPT"):
        monkeypatch.setenv(name, "")
    got = fl.parse_args([])
    assert (got.link, got.shm, got.drop, got.corrupt) == \
        ("/tmp/picar-lidar", DEFAULT_NAME, 0.0, 0.0)


def test_c_the_hazard_house_with_its_variables_empty(monkeypatch):
    from sim.maps import complex_house
    for name in ("SIM_HAZARD_RECALL", "SIM_HAZARD_FP", "SIM_HAZARD_SEED"):
        monkeypatch.setenv(name, "")
    empty = complex_house.build_complex_hazards_world()
    for name in ("SIM_HAZARD_RECALL", "SIM_HAZARD_FP", "SIM_HAZARD_SEED"):
        monkeypatch.delenv(name)
    unset = complex_house.build_complex_hazards_world()
    assert type(getattr(empty, "low_detector", None)) is type(getattr(unset, "low_detector", None))


def test_c_the_board_firmware_empty_is_stock(monkeypatch):
    from sim.fake_esp32 import FakeEsp32
    from sim.maps.scaled_house import build_scaled_world
    from sim.mock_robot import MockRobot
    monkeypatch.setenv("SIM_BOARD_FIRMWARE", "")
    board = FakeEsp32(MockRobot(build_scaled_world(), render=False))
    try:
        assert board.firmware == "stock"
    finally:
        getattr(board, "close", lambda: None)()


def test_c_the_body_server_shm_name_empty_is_the_default(monkeypatch):
    src = (ROOT / "sim/body_server.py").read_text() + (ROOT / "sim/sensor_server.py").read_text()
    assert 'os.environ.get("SIM_BODY_SHM", DEFAULT_NAME)' not in src
    assert src.count('os.environ.get("SIM_BODY_SHM") or DEFAULT_NAME') == 2


def test_c_robot_config_path_empty_is_the_shipped_config():
    src = (ROOT / "robot/server.py").read_text()
    assert 'create_app(os.environ.get("ROBOT_CONFIG_PATH") or None)' in src


def test_b_every_yaml_twin_is_a_key_the_config_knows():
    """A row's twin names a real config/robot.yaml key: a brain key in
    DEFAULTS, else a key config/schema.py checks."""
    from dataclasses import fields as dc_fields
    from config import schema
    from control.brain_config import DEFAULTS

    def known(dotted: str) -> bool:
        head, _, rest = dotted.partition(".")
        if head == "brain":
            return rest in DEFAULTS
        if not rest:
            return head in schema._TOP_SCALARS
        if head in schema._TYPED_BLOCKS:
            return rest in {f.name for f in dc_fields(schema._TYPED_BLOCKS[head])}
        spec = schema._PLAIN_BLOCKS.get(head, {})
        for part in rest.split("."):
            if not isinstance(spec, dict) or part not in spec:
                return False
            spec = spec[part]
        return True

    bad = [(name, twin) for name, (_, twins) in reg.ROWS.items() if twins != reg.NO_YAML_TWIN
           for twin in (t.strip() for t in twins.split(",")) if not known(twin)]
    assert bad == []


# --- review findings (3.273's /code-review) --------------------------------------
@pytest.mark.parametrize("src, ok", [
    ('os.environ.get("N", "0").strip() == "1"', True),       # after the chain
    ('"fake" == os.environ.get("N")', True),                 # the read on the right
    ('"1" != os.environ.get("N", "1")', False),
    ('os.environ.get("N").strip() == "1"', False),           # fails when unset
])
def test_review_comparisons_after_a_chain_and_on_the_right(src, ok):
    test_c_the_shapes(src, ok)


def _scan_src(tmp_path, src):
    pkg = tmp_path / "sim"
    pkg.mkdir(exist_ok=True)
    (pkg / "m.py").write_text(textwrap.dedent(src))
    return reg.scan_file(pkg / "m.py", tmp_path)[0]


def test_review_a_subscript_is_guarded_only_inside_its_test(tmp_path):
    reads = _scan_src(tmp_path, '''
        import os
        def unguarded():
            x = os.environ.get("A", "")
            return os.environ["A"]
        def guarded():
            if os.environ.get("B"):
                return os.environ["B"]
            return "B" in os.environ and 1
        def guarded_in():
            if "C" in os.environ:
                return os.environ["C"]
        def wrong_branch():
            if os.environ.get("D"):
                pass
            else:
                return os.environ["D"]
    ''')
    subs = {r.name: r.conforms for r in reads if r.kind == "subscript"}
    assert subs == {"A": False, "B": True, "C": True, "D": False}


def test_review_a_loop_variable_shadows_a_module_constant(tmp_path):
    reads = _scan_src(tmp_path, '''
        import os
        ENV = "FOO"
        def f():
            for ENV in ("BAR", "BAZ"):
                os.environ.get(ENV, "")
        def g():
            return os.environ.get(ENV) or 1
    ''')
    assert sorted((r.func, r.name) for r in reads) == [("f", "BAR"), ("f", "BAZ"), ("g", "FOO")]


def test_review_setdefault_and_pop_are_not_reads(tmp_path):
    reads = _scan_src(tmp_path, '''
        import os
        os.environ.setdefault("SIM_MAP", "starter_house")
        os.environ.pop("SIM_MAP", None)
    ''')
    assert reads == []
