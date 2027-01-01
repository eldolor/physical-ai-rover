# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/env_registry.py

The environment variables the system reads, found by reading the code, and
`docs/guides/ENV.md` generated from them (PLAN-body-agnostic.md Y3, section
3.273; the audit's finding C5).

Run:  python tools/env_registry.py           print ENV.md as it should be
      python tools/env_registry.py --write   write docs/guides/ENV.md
      python tools/env_registry.py --check   exit 1 when ENV.md is stale, a read
                                             variable has no row, a row names
                                             nothing read, or a read breaks the
                                             empty-value rule

tests/test_env_registry.py runs the same checks in the suite.

**What is scanned (criterion b):** every `os.environ.get(N)`, `os.getenv(N)`,
`os.environ[N]` and `N in os.environ` in brain/ control/ robot/ world/ sim/
(their `tests/` directories excepted). A name that is not a literal is
resolved from a module-level string constant, else from the string literals
of the enclosing top-level function (a loop over a dict of names) and the
module-level dicts and tuples it names; a read that resolves to nothing is
reported, never skipped.

**The empty-value rule (criterion c):** a variable set to "" behaves as if
it were unset, except the variables in EXCEPTIONS, each with its reason. A
read conforms by its shape (`classify()`):

* a default of "" (`os.environ.get(N, "")`, with or without `.strip()` and
  friends): "" and unset give the same value by construction;
* `os.environ.get(N) or <fallback>`, the read not last in the `or`;
* a truth test of the bare read (`if os.environ.get(N):`, `not ...`);
* a comparison with constants whose answer is the same for "" as for the
  default (`os.environ.get(N) == "fake"`).

A subscript `os.environ[N]` conforms when it sits in the body of an `if`
(or `while`, or a conditional expression) whose test reads N: its guard.
Any other shape, and every `N in os.environ`, is a departure from the rule;
the check fails on one whose variable is not in EXCEPTIONS.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("brain", "control", "robot", "world", "sim")
ENV_MD = ROOT / "docs" / "guides" / "ENV.md"
_NAME = re.compile(r"[A-Z][A-Z0-9_]{2,}")
_STR_METHODS = {"strip", "lstrip", "rstrip", "lower", "upper"}

# --- criterion c: the variables whose "" has a meaning of its own -------------
# The same list, with the same reasons, is in docs/plans/ros-alignment/
# 3.273-y3-config-parity.md, written before the code.
EXCEPTIONS = {
    "INVENTORY_BUCKET": "\"\" is local only, even over a bucket in the yaml (3.55): the opt-out "
                        "keeps a list of what is in the house off S3; service/tunnel/run.sh "
                        "sets it empty on purpose",
    "LOCAL_VLM_URL": "\"\" switches the local VLM tier off, even over a yaml URL (3.80); unset "
                     "keeps the yaml's",
    "LOCAL_VLM_SECRET": "\"\" sends no secret to the local VLM; unset sends the brain's own "
                        "APP_SHARED_SECRET to a localhost VLM",
    "ROBOT_SHARED_SECRET": "\"\" makes the brain send no secret to the robot; unset falls back "
                           "to APP_SHARED_SECRET",
    "VISION_SHARED_SECRET": "\"\" makes the brain send no secret to the vision service, so "
                            "service/tunnel/run.sh's empty export keeps the local "
                            "APP_SHARED_SECRET out of the cloud (the walks service's own read "
                            "treats \"\" as unset)",
    "BATTERY_POWEROFF_CMD": "\"\" is no power-off command (the logged stub), over the yaml's "
                            "and the hardware default `systemctl poweroff`: how a desktop drain "
                            "test can never power off its own machine (3.137)",
    "ROBOT_LIDAR_SELF_BOX_CM": "\"\" switches the unit calibration file's lidar self box off "
                               "without a commit (3.218's review; the file since Y7)",
}


@dataclass(frozen=True)
class Read:
    name: str
    path: str          # repo-relative
    line: int
    func: str          # the enclosing top-level function or class.method, or "<module>"
    kind: str          # "get", "getenv", "subscript", "in"
    conforms: bool     # obeys the empty-value rule by its shape
    shape: str         # why (or why not)


def _is_environ(node) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ"
            and isinstance(node.value, ast.Name) and node.value.id == "os")


def _parents(tree) -> None:
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            child._parent = node


def _scope(node) -> ast.AST | None:
    """The outermost def (a method counts with its class) holding `node`."""
    found = None
    while node is not None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found = node
        node = getattr(node, "_parent", None)
    return found


def _scope_name(scope) -> str:
    if scope is None:
        return "<module>"
    parent = getattr(scope, "_parent", None)
    if isinstance(parent, ast.ClassDef):
        return f"{parent.name}.{scope.name}"
    return scope.name


def _module_constants(tree) -> tuple[dict, dict]:
    """Module-level `X = "LIT"` strings, and `X = {...}` / `(...)` containers
    of string literals (their literals, keys and values)."""
    strings, containers = {}, {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 \
                and isinstance(stmt.targets[0], ast.Name):
            name, value = stmt.targets[0].id, stmt.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                strings[name] = value.value
            elif isinstance(value, (ast.Dict, ast.Tuple, ast.List, ast.Set)):
                containers[name] = {n.value for n in ast.walk(value)
                                    if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    return strings, containers


def _literals(expr, scope, containers) -> set:
    """The variable-like string literals in `expr`, following a name to a
    module-level container or to a container assigned in `scope`."""
    local = {}
    if scope is not None:
        for n in ast.walk(scope):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 \
                    and isinstance(n.targets[0], ast.Name) \
                    and isinstance(n.value, (ast.Dict, ast.Tuple, ast.List, ast.Set)):
                local[n.targets[0].id] = n.value
    found = set()
    for n in ast.walk(expr):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and _NAME.fullmatch(n.value):
            found.add(n.value)
        elif isinstance(n, ast.Name) and n.id in local and local[n.id] is not expr:
            found |= _literals(local[n.id], None, containers)
        elif isinstance(n, ast.Name) and n.id in containers:
            found |= {s for s in containers[n.id] if _NAME.fullmatch(s)}
    return found


def _names_of(arg, node, scope, strings, containers) -> list[str]:
    """The variable name(s) a read's argument stands for; [] if unresolved.

    A literal; a loop variable (the literals of the loop's iterable); a
    parameter of the function holding the read (the literals passed for it
    where that function is called in `scope`); else a module-level string
    constant. A loop variable or parameter shadows a constant of its name."""
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return [arg.value]
    if not isinstance(arg, ast.Name):
        return []
    up = getattr(node, "_parent", None)
    while up is not None:
        loops = [up] if isinstance(up, ast.For) else \
            up.generators if isinstance(up, (ast.ListComp, ast.SetComp, ast.DictComp,
                                             ast.GeneratorExp)) else []
        for loop in loops:
            if any(isinstance(t, ast.Name) and t.id == arg.id for t in ast.walk(loop.target)):
                return sorted(_literals(loop.iter, scope, containers))
        if isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            params = [a.arg for a in up.args.args]
            if arg.id in params and scope is not None:
                at = params.index(arg.id)
                fname = getattr(up, "name", None)
                found = set()
                for call in ast.walk(scope):
                    if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) \
                            and call.func.id == fname and len(call.args) > at:
                        found |= _literals(call.args[at], scope, containers)
                return sorted(found)
            break                          # not bound here: a module constant, or nothing
        up = getattr(up, "_parent", None)
    return [strings[arg.id]] if arg.id in strings else []


def _truth_context(node) -> bool:
    parent = getattr(node, "_parent", None)
    if isinstance(parent, (ast.If, ast.While, ast.IfExp, ast.Assert)) and parent.test is node:
        return True
    if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not):
        return True
    if isinstance(parent, ast.BoolOp):
        return _truth_context(parent)
    return False


def _const(node):
    """A constant (or a tuple/list/set of them) as a value, else raise."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return tuple(_const(e) for e in node.elts)
    raise ValueError("not a constant")


def _apply(value, chain):
    for method in chain:
        value = getattr(value, method)()
    return value


def _classify_compare(node, parent, default, chain) -> tuple[bool, str]:
    """A read compared with constants: conforms when the answer is the same
    for "" as for unset (the default, or None), after any str-method chain."""
    if parent.left is node:
        ops, others = parent.ops, parent.comparators
    elif len(parent.ops) == 1 and isinstance(parent.ops[0], (ast.Eq, ast.NotEq)):
        ops, others = parent.ops, [parent.left]        # `"fake" == os.environ.get(N)`
    else:
        return False, "a comparison this check cannot read"
    if not all(isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)) for op in ops):
        return False, "a comparison this check cannot read"
    try:
        unset = None if default is None else _const(default)
        rights = [_const(c) for c in others]
    except ValueError:
        return False, "a comparison with a non-constant"
    if chain and unset is None:
        return False, f"a chained .{'().'.join(chain)}() that fails when unset"

    def answer(v):
        out = True
        for op, right in zip(ops, rights):
            if isinstance(op, (ast.In, ast.NotIn)) and not isinstance(right, tuple):
                raise ValueError("a substring test")
            hit = {ast.Eq: lambda: v == right, ast.NotEq: lambda: v != right,
                   ast.In: lambda: v in right, ast.NotIn: lambda: v not in right}[type(op)]()
            out = out and hit
        return out
    try:
        if answer(_apply("", chain)) == answer(_apply(unset, chain)):
            return True, "comparison with constants, same answer for \"\" and unset"
    except (ValueError, TypeError, AttributeError):
        return False, "a comparison this check cannot read"
    return False, "a comparison whose answer differs for \"\" and unset"


def classify(call) -> tuple[bool, str]:
    """Whether a get/getenv read obeys the empty-value rule, by its shape."""
    default = call.args[1] if len(call.args) > 1 else None
    if isinstance(default, ast.Constant) and default.value == "":
        return True, 'default ""'
    node, chain = call, []
    while True:
        parent = getattr(node, "_parent", None)
        grand = getattr(parent, "_parent", None)
        if (isinstance(parent, ast.Attribute) and parent.attr in _STR_METHODS
                and isinstance(grand, ast.Call) and grand.func is parent and not grand.args):
            chain.append(parent.attr)
            node = grand
            continue
        break
    parent = getattr(node, "_parent", None)
    if isinstance(parent, ast.Compare):
        return _classify_compare(node, parent, default, chain)
    if chain:
        return False, f"a chained .{'().'.join(chain)}() without a \"\" default"
    if default is None or (isinstance(default, ast.Constant) and default.value is None):
        if isinstance(parent, ast.BoolOp) and isinstance(parent.op, ast.Or) \
                and parent.values[-1] is not node:
            return True, "`or` fallback"
        if _truth_context(node):
            return True, "truth test"
    if default is not None:
        return False, f"a non-empty default ({ast.unparse(default)})"
    return False, f"the bare value used as {type(parent).__name__}"


def _guarded(sub, name, strings, containers) -> bool:
    """Whether a subscript `os.environ[name]` sits in the body of an `if`,
    `while` or conditional expression whose test reads `name` (a get or an
    `in`), so that it cannot raise KeyError when the variable is unset."""
    child, up = sub, getattr(sub, "_parent", None)
    while up is not None:
        body = up.body if isinstance(getattr(up, "body", None), list) else [getattr(up, "body", None)]
        if isinstance(up, (ast.If, ast.While, ast.IfExp)) and child in body:
            scope = _scope(up)
            for n in ast.walk(up.test):
                arg = None
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                        and n.func.attr == "get" and _is_environ(n.func.value) and n.args:
                    arg = n.args[0]
                elif isinstance(n, ast.Compare) and len(n.ops) == 1 \
                        and isinstance(n.ops[0], ast.In) and _is_environ(n.comparators[0]):
                    arg = n.left
                if arg is not None and name in _names_of(arg, n, scope, strings, containers):
                    return True
        child, up = up, getattr(up, "_parent", None)
    return False


def scan_file(path: Path, root: Path = ROOT) -> tuple[list[Read], list[str]]:
    """The reads in one file, and the reads it could not resolve to a name."""
    tree = ast.parse(path.read_text(), filename=str(path))
    _parents(tree)
    strings, containers = _module_constants(tree)
    rel = path.relative_to(root).as_posix()
    reads, unresolved, subscripts, subnodes = [], [], [], []
    for node in ast.walk(tree):
        kind = arg = None
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr == "getenv" \
                    and isinstance(f.value, ast.Name) and f.value.id == "os":
                kind = "getenv"
            elif isinstance(f, ast.Attribute) and f.attr == "get" \
                    and _is_environ(f.value):
                kind = "get"
            if kind:
                arg = node.args[0] if node.args else None
        elif isinstance(node, ast.Subscript) and _is_environ(node.value) \
                and isinstance(node.ctx, ast.Load):
            kind, arg = "subscript", node.slice
        elif isinstance(node, ast.Compare) and len(node.ops) == 1 \
                and isinstance(node.ops[0], (ast.In, ast.NotIn)) \
                and _is_environ(node.comparators[0]):
            kind, arg = "in", node.left
        if kind is None:
            continue
        scope = _scope(node)
        names = _names_of(arg, node, scope, strings, containers)
        if not names:
            unresolved.append(f"{rel}:{node.lineno}")
            continue
        if kind in ("get", "getenv"):
            ok, shape = classify(node)
        elif kind == "in":
            ok, shape = False, "`in os.environ`: set-but-empty differs from unset"
        else:
            ok, shape = None, "subscript"
        for name in names:
            read = Read(name, rel, node.lineno, _scope_name(scope), kind, bool(ok), shape)
            (subscripts if ok is None else reads).append((read, scope))
            if ok is None:
                subnodes.append(node)
    for (r, s), sub in zip(subscripts, subnodes):
        ok = _guarded(sub, r.name, strings, containers)
        reads.append((Read(r.name, r.path, r.line, r.func, r.kind, ok,
                           "subscript under a guard" if ok else "a subscript with no guard"), s))
    return [r for r, _ in reads], unresolved


def scan(root: Path = ROOT) -> tuple[list[Read], list[str]]:
    reads, unresolved = [], []
    for pkg in PACKAGES:
        for path in sorted((root / pkg).rglob("*.py")):
            if "tests" in path.relative_to(root).parts:
                continue
            got, bad = scan_file(path, root)
            reads += got
            unresolved += bad
    return sorted(reads, key=lambda r: (r.name, r.path, r.line)), unresolved


def by_name(reads) -> dict[str, list[Read]]:
    out: dict[str, list[Read]] = {}
    for r in reads:
        out.setdefault(r.name, []).append(r)
    return out


def empty_rule_departures(reads) -> list[Read]:
    """Reads that break the empty-value rule for a variable not excepted."""
    return [r for r in reads if not r.conforms and r.name not in EXCEPTIONS]


# --- the rows: what each variable does, and its yaml twin -------------------------
NO_YAML_TWIN = "-"
# NAME: (what it does, the config/robot.yaml key it overrides or NO_YAML_TWIN).
# Every variable the scan finds needs a row, and every row a variable read.
ROWS = {
    # the brain: overrides of the `brain:` block (control/brain_config.py)
    "ROBOT_URL": ("Where the brain reaches the robot server", "brain.robot_url"),
    "VISION_URL": ("The cloud vision service (/navigate, /room, /health); also read directly "
                   "by brain/navigate.py's direct client", "brain.vision_url"),
    "LOCAL_VLM_URL": ("The local VLM tier's service (3.80.B)", "brain.tier_local_vlm_url"),
    "LOCAL_VLM_SECRET": ("The secret sent to the local VLM", NO_YAML_TWIN),
    "MISSION_RECORD": ("Records every mission and survey like a walk, on or off (3.373.B); "
                       "read by the brain and the robot server", "brain.mission_record"),
    "MISSION_RECORD_DIR": ("Where mission records go; the robot server writes its rows "
                           "into the same directory (3.373.B)", "brain.mission_record_dir"),
    "HW_METRICS_LATEST": ("The board metrics file `GET /brain/metrics` serves to the twin "
                          "(3.366.D; written by tools/jetson/hw_metrics.py); unset or \"\": "
                          "no logger, `configured: false`", NO_YAML_TWIN),
    "RECHARGE_RESUME": ("`1`: resume a mission after a recharge (3.156.D)",
                        "brain.recharge_resume"),
    "TIER_SEARCH": ("The tiered policy's search when nothing is seen", "brain.tier_search"),
    "TIER_LOCAL_DIRECTION": ("true/false: the local VLM may give a direction (3.80.F)",
                             "brain.tier_local_direction"),
    "TIER_LOCAL_FRAME_640": ("true/false: send the local VLM a 640x480-area copy of a larger "
                             "frame (3.308.B)", "brain.tier_local_frame_640"),
    "TIER_STEER_ON_CANDIDATE": ("true/false: steer on a candidate sighting (3.80.F)",
                                "brain.tier_steer_on_candidate"),
    "TIER_COLD_SEARCH_AFTER": ("Frames before a cold cloud question, a whole number >= 1 "
                               "(3.80.P)", "brain.tier_cold_search_after"),
    "TIER_LOCAL_COLD_SEARCH_AFTER": ("Frames before a cold local question, >= 1 (3.80.P)",
                                     "brain.tier_local_cold_search_after"),
    "EXPLORE_SIGHT": ("`auto` or `perception`: what explore sees with", "brain.explore_sight"),
    "EXPLORE_HAZARDS": ("off/depth/camera/both: what feeds explore's hazard list (3.239)",
                        "brain.explore_hazards"),
    "STAIRS_WATCH": ("off/on: the stairs watch (3.244)", "brain.stairs_watch"),
    "EXPLORE_DROPS": ("off/on: drop evidence as hazards (3.249)", "brain.explore_drops"),
    "EXPLORE_FELT": ("off/on: felt obstacles (3.263)", "brain.explore_felt"),
    "INVENTORY_SIGHT": ("off/on: what the on-board detector sees on a find goes into the object inventory (3.460.C)", "brain.inventory_sight"),
    "ARRIVAL_LOW_TARGET": ("off/on: arrival on a target at or under the lidar's height: bottom edge, lidar and camera agreeing, close-in holds and steps small, a per-frame line (3.374)", "brain.arrival_low_target"),
    "EXPLORE_FLOOR_RANGE": ("off/on: a low target ranged by the camera's floor contact, pinned, arrival on it (3.365)", "brain.explore_floor_range"),
    "EXPLORE_HELD": ("off/on: driven and held, marked (3.230.C)", "brain.explore_held"),
    "EXPLORE_CLIMB": ("off/on: one bounded climb at a hold (3.230.C)", "brain.explore_climb"),
    "EXPLORE_HELD_KEEP": ("off/on: a held mark kept with the map as a zone (3.230.D)", "brain.explore_held_keep"),
    "SIM_ARRIVAL_CONFIRM": ("`geometry` or `cloud`: how a simulated arrival is confirmed",
                            "brain.sim_arrival_confirm"),
    "NAVIGATE_MODEL_ID": ("The /navigate model a mission naming none asks for",
                          "brain.navigate_model_id"),
    "NAVIGATE_PROMPT_VARIANT": ("The /navigate prompt wording a mission naming none asks for",
                                "brain.navigate_prompt_variant"),
    "EXPLORE_GOAL_POLICY": ("rule/learned/network/rooms: explore's goal choice (3.65)",
                            "brain.explore_goal_policy"),
    "FIND_ROOM_LABELS": ("off/frame/cloud: a find's own room labels (3.116.B)",
                         "brain.find_room_labels"),
    "FIND_PRIOR_SOURCE": ("off/cloud: a find's cloud room prior (3.190.C)",
                          "brain.find_prior_source"),
    "PLANNER": ("off/mock: the deliberation tier in front of explore's goal choice "
                "(3.307.B2)", "brain.planner"),
    "EXPLORE_ASK": ("0/1/true/false: explore asks a person at each goal (3.88)",
                    "brain.explore_ask"),
    "EXPLORE_CHOICE_DIR": ("Where ask mode's choices are written", "brain.explore_choice_dir"),
    "INTERVENTION_DIR": ("Where every mission's intervention line goes (3.99)",
                         "brain.intervention_dir"),
    "ALLOW_RECORDING": ("1/true/yes: this brain may record walks", "brain.allow_recording"),
    "RECORDING_PROXY_URL": ("A peer brain that records the frames this one cannot",
                            "brain.recording_proxy_url"),
    "RECORDING_PROXY_SECRET": ("That peer's own APP_SHARED_SECRET",
                               "brain.recording_proxy_secret"),
    "RECORDING_BACKEND": ("`local` or `s3`: where walks are kept", "brain.recording_backend"),
    "RECORDING_BUCKET": ("The walks' S3 bucket", "brain.recording_bucket"),
    "RECORDING_PREFIX": ("The walks' key prefix", "brain.recording_prefix"),
    "EVALUATIONS_DIR": ("The Lab console's local Evaluations shelf: a folder holding "
                        "`evaluations/`; unset lists nothing (3.330)", NO_YAML_TWIN),
    "INVENTORY_BUCKET": ("The private bucket a mission's inventory is uploaded to (3.46)",
                         "brain.inventory_bucket"),
    "INVENTORY_DIR": ("Where a mission's inventory is written locally", "brain.inventory_dir"),
    "SCHEDULE_DIR": ("Where scheduled missions are kept", "brain.schedule_dir"),
    "METRICS_URL": ("Where a mission's metrics row is sent", "brain.metrics_url"),
    "METRICS_SECRET": ("The metrics service's secret", "brain.metrics_secret"),
    # the brain: its own
    "ROBOT_SHARED_SECRET": ("The secret the brain sends to the robot (else APP_SHARED_SECRET)",
                            NO_YAML_TWIN),
    "VISION_SHARED_SECRET": ("The secret sent to the vision service (the brain's; the walks "
                             "service's falls back to APP_SHARED_SECRET)", NO_YAML_TWIN),
    "WHAT_I_SAW_DIR": ("Where 'what I saw' reports are kept (else beside the inventory)",
                       NO_YAML_TWIN),
    "SIM_PERCEPTION_BLIND": ("`1`: perception blind to the target, so only the local tier "
                             "finds it (3.80.O, an evaluation switch)", NO_YAML_TWIN),
    "SCHEDULE_CLOCK_FILE": ("A file of seconds that moves the schedule's clock on (an "
                            "accelerated week's harness only)", NO_YAML_TWIN),
    "NOGO_DIR": ("Where the no-go zones are kept", NO_YAML_TWIN),
    "ROOM_NAMES_DIR": ("Where the rooms' given names are kept", NO_YAML_TWIN),
    "ROOM_PRIOR_CACHE": ("The cloud room prior's cache file (3.190.C)", NO_YAML_TWIN),
    "PICAR_TEXT_CACHE": ("The CLIP text encoder's cache directory", NO_YAML_TWIN),
    # every server
    "APP_SHARED_SECRET": ("The secret a caller must send (`x-app-secret`); unset, routes are "
                          "open (local dev and the suite); the walks service refuses to start "
                          "without it in Lambda (3.417)", NO_YAML_TWIN),
    "ROUTE_PREFIX": ("A path prefix the server answers under (the tunnel's `/brain`)",
                     NO_YAML_TWIN),
    "ENV_LABEL": ("The deployment's name, for the twin's banner", NO_YAML_TWIN),
    "GIT_REVISION": ("The build's revision, for the identity line (images have no .git)",
                     NO_YAML_TWIN),
    "PICAR_LOG_LEVEL": ("The level of the stderr log handler every server installs (3.45; "
                        "always on since Y18, INFO when unset)", NO_YAML_TWIN),
    "LOG_FORMAT": ("`json`: the servers log one JSON object a line (Y18); else the text line",
                   NO_YAML_TWIN),
    # the walks service (control/admin_server.py)
    "BEDROCK_JUDGE_MODEL_ID": ("The walk judge's Bedrock model", NO_YAML_TWIN),
    "BEDROCK_BOARD_SUMMARY_MODEL_ID": ("The Board health summaries' Bedrock model (3.367.I)", NO_YAML_TWIN),
    "JUDGE_SAMPLE_FRAMES": ("Frames the walk judge samples (8)", NO_YAML_TWIN),
    "COLLISION_MAX_CHECKS": ("FORWARD frames the collision check reads (12)", NO_YAML_TWIN),
    "WALK_JUDGE_ENABLED": ("1/true/yes: run the walk judge (Bedrock)", NO_YAML_TWIN),
    "FLEET_ADMIN_SECRET": ("The owner's fleet admin secret (`x-fleet-admin-secret`): enrol and "
                           "revoke rovers (3.380.G); unset, those routes answer 503", NO_YAML_TWIN),
    "REPLAY_MIN_COVERAGE": ("A replay scoring fewer frames than this share is unscored (0.8)",
                            NO_YAML_TWIN),
    "REPLAY_DEADLINE_S": ("How long a replay keeps starting calls (600 s; the Lambda dies at "
                          "900)", NO_YAML_TWIN),
    # the robot server and its backends (robot/)
    "ROBOT_CONFIG_PATH": ("The config file the robot server, the brain server and the body "
                          "server load (the brain since 3.267)",
                          NO_YAML_TWIN),
    "ROBOT_MODE": ("The backend: sim, hardware, teleop, replay", "mode"),
    "ROBOT_DRIVE": ("`direct` or `ros`: who turns verbs into wheel commands", "drive.mode"),
    "ROS_BRIDGE_URL": ("The ROS container's bridge", "drive.bridge_url, world.bridge_url"),
    "WORLD_MODE": ("The world backend: none, sim, ros", "world.mode"),
    "ROBOT_SERIAL": ("The motor board's serial device", "hardware.serial_port"),
    "ROBOT_COMMAND_URL": ("A board's web route for commands, when its serial receive is dead "
                          "(3.217, a stopgap)", "hardware.command_url"),
    "ROBOT_FRAME_LOG": ("A directory for the motor board's frame log: every frame read and "
                        "command sent, as JSONL (3.331.B); unset, no log", NO_YAML_TWIN),
    "ROBOT_FRAME_LOG_MAX_MB": ("The frame log's size cap, MB (default 2048; 3.331.B)",
                               NO_YAML_TWIN),
    "DEMO_RECORD": ("1 records teleop demonstrations, 0 does not (3.335.B; "
                    "robot/demo_recorder.py)", "demo.record"),
    "DEMO_DIR": ("Where demonstration episodes are written (3.335.B)", "demo.dir"),
    "ROBOT_LIDAR": ("The D500's serial device (the fake lidar's pty link too)",
                    "hardware.lidar_port"),
    "LIDAR_YAW_DEG": ("The lidar's mounting yaw; wins over the unit's calibration file "
                      "(`bodies/rover/calibration/<unit>.yaml`, Y7)", NO_YAML_TWIN),
    "ROBOT_LIDAR_SELF_BOX_CM": ("The part of the car its own lidar sees (3.218); wins over the "
                                "unit's calibration file (Y7)", NO_YAML_TWIN),
    "PICAR_UNIT": ("Which Rover unit this is: names its calibration file, read on a real "
                   "board (Y7, D-5)", "hardware.unit"),
    "ROBOT_CAMERA": ("The camera device", "hardware.camera_device"),
    "ROBOT_CAMERA_TILT_DEG": ("The open-loop camera tilt with the gimbal off (3.239)",
                              "hardware.camera_tilt_deg"),
    "ROBOT_GIMBAL": ("on/off: drive the pan-tilt through the board (3.220)", "hardware.gimbal"),
    "ROBOT_SET_UP_REFRESH": ("3.451: on/off: the motor board's heartbeat and lamps sent again "
                             "once a second on the serial line (on; `off` for a board that fails "
                             "the Rover's check; any other value refuses the start)", NO_YAML_TWIN),
    "ROBOT_AUDIO": ("3.252.D: the ALSA device the speakers play on; unset, no audio "
                    "(`robot/audio.py`)", NO_YAML_TWIN),
    "ROBOT_AUDIO_PLAYER": ("3.252.D: the player program (default `aplay`)", NO_YAML_TWIN),
    "ROBOT_CHIRPS": ("3.252.G: on/off: a chirp now and then while the wheels are commanded "
                     "to move; unset, off; any other value refuses the start", NO_YAML_TWIN),
    "ROBOT_CHIRP_GAP_S": ("3.252.G: the gap between chirps, `low,high` seconds of drive "
                          "time (default `20,60`)", NO_YAML_TWIN),
    "ROBOT_SPEECH": ("3.252.J: on/off: spoken lines on four mission events (needs "
                     "`ROBOT_AUDIO`); unset, off; any other value refuses the start",
                     NO_YAML_TWIN),
    "ROBOT_SPEECH_ENGINE": ("3.252.J: the speech program (default `espeak-ng`)", NO_YAML_TWIN),
    "ROBOT_DEPTH": ("The depth camera driver (`oakd`)", "hardware.depth"),
    "ROBOT_DEPTH_DROP": ("on/off/evidence: the OAK-D's drop block (amendment 8: env only; "
                         "`hardware.depth_drop` is refused by name since 3.269)", NO_YAML_TWIN),
    "ROBOT_BAND_HOLD": ("3.252.H: `1` on: the floor band passes a near thing that keeps its "
                        "range over lidar-confirmed travel (off unless 1; a brain-side "
                        "controller defers those zones to the robot server)", NO_YAML_TWIN),
    "ROBOT_BLIND_STRIP_MEMORY": ("3.431: `1` or `0` overrides the file either way: the veto keeps "
                                 "a low thing the floor band saw after it drops into the blind "
                                 "strip (off by default; anything else refused at start)",
                                 "safety.blind_strip_memory"),
    "ROBOT_TILT_RECORD": ("3.331.G: the tilt guard's record mode below a 2.0 cm hard limit; a "
                          "one-shot token, set only by `test_day board --tilt-record` or `test_day "
                          "restart --tilt-record` (3.390), spent "
                          "by the start (`robot/tilt_guard.py` `record_at_start()`)",
                          NO_YAML_TWIN),
    "ROBOT_DEPTH_FPS": ("The depth camera's frame rate (15)", "hardware.depth_fps"),
    "ROBOT_DEPTH_DECIMATE": ("The depth camera's on-device decimation", "hardware.depth_decimate"),
    "ROBOT_DEPTH_ALIGN": ("The depth camera's alignment", "hardware.depth_align"),
    "DEPTH_HEIGHT_CM": ("The depth camera's mount height", "hardware.depth_mount.height_cm"),
    "DEPTH_PITCH_DEG": ("The depth camera's mount pitch", "hardware.depth_mount.pitch_deg"),
    "DEPTH_X_CM": ("The depth camera's mount, ahead of centre", "hardware.depth_mount.x_cm"),
    "DEPTH_LATERAL_CM": ("The depth camera's mount, to the side",
                         "hardware.depth_mount.lateral_cm"),
    "TRACK_SCRUB": ("The chassis' effective/geometric track ratio (3.35); wins over the unit's "
                    "calibration file (Y7); the ROS container reads it too", NO_YAML_TWIN),
    "ROBOT_STOP_FILE": ("The file that is there only while no person's Stop is owed (3.448.B); `off`: "
                        "none is kept, for the tests", NO_YAML_TWIN),
    "ROBOT_STAIRS_DIR": ("Where the stairs guard keeps its frames (3.244)", NO_YAML_TWIN),
    "PICAR_INSECURE": ("`1`: let `mode: hardware`, or the brain or the walks service on a "
                       "non-loopback bind, start with "
                       "no APP_SHARED_SECRET (every route open)", NO_YAML_TWIN),
    "PICAR_MEMLOCK": ("`0`: skip locking the robot server's memory (robot/locked_serve.py)",
                      NO_YAML_TWIN),
    "PICAR_MEMLOCK_WAIT_S": ("How long locked_serve waits for the memory lock", NO_YAML_TWIN),
    "BATTERY_LOW_V": ("The ladder's Low level, a test day's override (3.137.E)",
                      "battery.low_v"),
    "BATTERY_RESERVE_V": ("The ladder's Reserve level", "battery.reserve_v"),
    "BATTERY_POWEROFF_V": ("The ladder's Power-off level (never under 9.5 V)",
                           "battery.poweroff_v"),
    "BATTERY_RESERVE_MAX_S": ("The longest Reserve may last", "battery.reserve_max_s"),
    "BATTERY_SHUTDOWN_CMDS": ("The shutdown steps, as JSON [[name, cmd], ...]",
                              "battery.shutdown_steps"),
    "BATTERY_POWEROFF_CMD": ("The power-off command", "battery.poweroff_cmd"),
    # the simulator (sim/, and robot/factory.py's simulated backends)
    "SIM_MAP": ("The house: starter_house, scaled_house, home_first_floor, complex_house, "
                "procthor:val:<n>", "sim_map"),
    "SIM_MOVERS": ("People and pets that move (3.30)", NO_YAML_TWIN),
    "SIM_MOTOR_BOARD": ("`fake`: the body runs as its own programs behind a fake board (3.36)",
                        NO_YAML_TWIN),
    "SIM_LIDAR": ("`fake`: the D500 faked on a pty (3.42)", NO_YAML_TWIN),
    "SIM_CAMERA": ("`fake`: a 30 fps noise camera, for the stream's own measurements (3.90)",
                   NO_YAML_TWIN),
    "SIM_CAMERA_FPS": ("The fake camera's frame rate", NO_YAML_TWIN),
    "SIM_BODY_URL": ("The body server (SIM_MOTOR_BOARD=fake)", NO_YAML_TWIN),
    "SIM_SENSORS_URL": ("The sensor server (SIM_MOTOR_BOARD=fake)", NO_YAML_TWIN),
    "SIM_BODY_SHM": ("The body's shared-memory name", NO_YAML_TWIN),
    "SIM_ODOM_DRIFT": ("`left,right` encoder scales", "sim.odom_drift"),
    "SIM_DROP": ("on/off/evidence: the simulated depth camera's drop block (3.249)",
                 NO_YAML_TWIN),
    "SIM_RENDER": ("`WIDTHxHEIGHT` of the simulated camera's picture (3.308); unset, 320x200",
                   NO_YAML_TWIN),
    "SIM_FLOOR_BAND": ("`0` withholds the floor band, as a body with no depth driver (3.237.A)",
                       NO_YAML_TWIN),
    "SIM_DEPTH_PHANTOM": ("`<share>[,<near_cm>,<far_cm>]`: phantom floor-band returns",
                          NO_YAML_TWIN),
    "SIM_LOW_STEP": ("Low things as steps the wheels may stall on: 1/on, a threshold in m/s, "
                     "inf", NO_YAML_TWIN),
    "SIM_LOW_SCATTER": ("`<n>:<seed>`: low things scattered on the floor (3.237.A)",
                        NO_YAML_TWIN),
    "SIM_SLIP_LOW": ("`1`: wheels slip on low things", NO_YAML_TWIN),
    "SIM_WHEEL_SPIN": ("`1`: the wheels turn and the body does not move, anywhere (3.252.H)",
                       NO_YAML_TWIN),
    "SIM_IMU_NOISE": ("`1`: IMU noise on", NO_YAML_TWIN),
    "SIM_START_TURN_DEG": ("Turn the start pose by this much (against the costmap's lattice)",
                           NO_YAML_TWIN),
    "SIM_HAZARD_RECALL": ("complex_house's low-object detector recall (0.8)", NO_YAML_TWIN),
    "SIM_HAZARD_FP": ("complex_house's low-object detector false-positive rate (0.05)",
                      NO_YAML_TWIN),
    "SIM_HAZARD_SEED": ("complex_house's low-object detector seed (0)", NO_YAML_TWIN),
    "SIM_FLOOR_RANGE_SIGMA": ("the camera floor-contact stand-in's relative noise on low things; unset: none (3.365)", NO_YAML_TWIN),
    "SIM_FLOOR_RANGE_SEED": ("the floor-contact stand-in's noise seed (0, 3.365)", NO_YAML_TWIN),
    "SIM_DETECTION_BOX": ("off/on: each sim detection carries a pixel box and the frame its image_size; unset: off (3.374)", NO_YAML_TWIN),
    "SIM_LIDAR_GRAZE": ("labels whose top meets the lidar's plane; their scan returns flicker; unset: none (3.374)", NO_YAML_TWIN),
    "SIM_LIDAR_GRAZE_SEED": ("the lidar-height flicker's seed (0, 3.374)", NO_YAML_TWIN),
    "SIM_OBJECTS_VISIBLE": ("`off` empties the sim frame's 0.9 m `objects_visible`; unset: kept (3.374)", NO_YAML_TWIN),
    "SIM_LIDAR_DROP": ("The fake lidar's packet drop rate", NO_YAML_TWIN),
    "SIM_LIDAR_CORRUPT": ("The fake lidar's packet corruption rate", NO_YAML_TWIN),
    "SIM_BOARD_FIRMWARE": ("`stock` or `fork`: the fake board's firmware (3.28)", NO_YAML_TWIN),
    "SIM_BOARD_SILENT_S": ("Seconds the fake board stays silent after boot", NO_YAML_TWIN),
    "SIM_BOARD_MODULE": ("The fake board's boot module type (3.220)", NO_YAML_TWIN),
    "SIM_BATTERY_V": ("A simulated pack at this voltage (3.137); unset, no battery",
                      NO_YAML_TWIN),
    "SIM_BATTERY_DRAIN_V_PER_S": ("The simulated pack's drain", NO_YAML_TWIN),
    "SIM_BATTERY_REFRESH_S": ("How often the simulated pack's reading changes", NO_YAML_TWIN),
    "SIM_BATTERY_SAG_V": ("The simulated pack's sag under load", NO_YAML_TWIN),
    "SIM_BATTERY_SAG_S": ("How long a sag lasts", NO_YAML_TWIN),
    "SIM_BATTERY_CHARGE_V_PER_S": ("The simulated pack's charge rate", NO_YAML_TWIN),
}


def render(reads) -> str:
    names = by_name(reads)
    out = [
        "# Environment variables",
        "",
        "*Generated by `python tools/env_registry.py --write` from the code (Y3, section 3.273);",
        "do not edit by hand. `tests/test_env_registry.py` fails when it is stale.*",
        "",
        "Every environment variable read in `brain/`, `control/`, `robot/`, `world/` and `sim/`",
        "(found by an AST scan of `os.environ` and `os.getenv`). Where a variable has a yaml twin,",
        "the variable wins over `config/robot.yaml`, which wins over the code's default.",
        "",
        "**An empty value is unset** (`VAR=` behaves as if `VAR` were not set), except for the",
        "variables marked *exception*, listed with their reasons below the table. Scripts and",
        "services outside these five packages (`service/`, `tools/`, the ROS container) read",
        "their own variables and are not listed here.",
        "",
        "| Variable | What it does | yaml twin | `\"\"` | Read in |",
        "|---|---|---|---|---|",
    ]
    for name in sorted(names):
        what, twin = ROWS.get(name, ("(no row)", NO_YAML_TWIN))
        twin_text = "no yaml twin" if twin == NO_YAML_TWIN else \
            ", ".join(f"`{t.strip()}`" for t in twin.split(","))
        empty = "*exception*" if name in EXCEPTIONS else "unset"
        where = sorted({f"`{r.path}`" for r in names[name]})
        out.append(f"| `{name}` | {what} | {twin_text} | {empty} | {', '.join(where)} |")
    out += ["", "## Exceptions to the empty-value rule", "",
            "Each of these gives `\"\"` a meaning of its own, relied on today:", ""]
    for name in sorted(EXCEPTIONS):
        out.append(f"* `{name}`: {EXCEPTIONS[name]}.")
    out.append("")
    return "\n".join(out)


def problems(reads, unresolved) -> list[str]:
    names = by_name(reads)
    found = [f"unresolved read at {u}" for u in unresolved]
    found += [f"no row for {n}" for n in sorted(set(names) - set(ROWS))]
    found += [f"a row for {n}, which nothing reads" for n in sorted(set(ROWS) - set(names))]
    found += [f"{r.name} at {r.path}:{r.line}: \"\" is not unset ({r.shape})"
              for r in empty_rule_departures(reads)]
    return found


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    ap.add_argument("--write", action="store_true", help="write docs/guides/ENV.md")
    ap.add_argument("--check", action="store_true", help="exit 1 if anything is wrong")
    args = ap.parse_args(argv)
    reads, unresolved = scan()
    found = problems(reads, unresolved)
    text = render(reads)
    if args.write:
        ENV_MD.write_text(text)
    elif args.check:
        if not ENV_MD.exists() or ENV_MD.read_text() != text:
            found.append(f"{ENV_MD.relative_to(ROOT)} is stale: run with --write")
    else:
        sys.stdout.write(text)
    for line in found:
        print(line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
