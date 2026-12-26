# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.438 bars 4 and 5: the moved code is the base's code.

    python evaluations/safety-split-3438/same_code.py <base commit>

Run from the repo root of the split tree. Compares `robot/safety.py` at the
base (from git) with the three modules here:

  tree      every top-level def, class and assignment of the base exists once,
            in the module plan.py names, with the same syntax tree (docstrings
            included, line numbers not); nothing else is added
  bytecode  every function's compiled code, nested ones included: the same
            instructions, constants, names and free variables
  order     the names each module holds are in the base's order
  comments  every comment line of the base is in exactly one module, as often
  names     every name `robot.safety` has at the base it has now (imported
            names included): a moved one is the same object as the new
            module's and equal to the base's, an imported one is the base's
            object; the import graph has no cycle and no new edge
  globals   every name each module loads, at its top level too, resolves there
            to what it was

Prints each difference. The two call instructions and the comments that bar 5
excepts (one on an import, or one that names the module it sits in) are printed
with a note and do not count; the exit code is 1 when anything else is there."""
import ast
import builtins
import collections
import dis
import importlib
import io
import subprocess
import sys
import tokenize
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(Path.cwd()), str(HERE)]
import plan  # noqa: E402

MODULES = (plan.GEOMETRY, plan.HOLD, plan.CONTROLLER)
# Which robot.* modules each one may import (the direction, no cycle).
MAY_IMPORT = {
    plan.GEOMETRY: {"robot.interface", "robot.motion", "robot.body"},
    plan.HOLD: {"robot.interface", "robot.motion"},
    plan.CONTROLLER: {"robot.safety_geometry", "robot.safety_hold"},   # and the base's own
}
# Python compiles `X.f()` as a plain attribute load and call when the module
# imported X, and as a method call when it defined X (3.13, `dis`). These two
# call `_ScanPoints.of()`, which the controller will import: the same source
# (the tree check), a different instruction. The only two allowed.
CALLS_AN_IMPORT = ("SafetyController.footprint_clearance", "SafetyController._line_up_turn")


def items(src: str) -> list:
    """(name, dump, node) of each top-level definition; imports and the
    module docstring left out."""
    out = []
    for n in ast.parse(src).body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out.append((n.name, n))
        elif isinstance(n, ast.Assign):
            out.append((" ".join(ast.unparse(t) for t in n.targets), n))
        elif isinstance(n, (ast.Import, ast.ImportFrom)) or (
                isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)):
            continue
        else:
            out.append((f"<{type(n).__name__} {ast.unparse(n)[:60]}>", n))
    return [(name, ast.dump(n), n) for name, n in out]


def codes(src: str) -> dict:
    """qualified name -> a list of what its code object does."""
    out = collections.defaultdict(list)

    def walk(code, prefix):
        for c in code.co_consts:
            if hasattr(c, "co_code"):
                name = f"{prefix}{c.co_name}"
                consts = [k if not hasattr(k, "co_code") else f"<code {k.co_name}>"
                          for k in c.co_consts]
                ops = [(i.opname, i.arg) for i in dis.get_instructions(c)]
                out[name].append((ops, repr(consts), c.co_names, c.co_varnames, c.co_freevars,
                                  c.co_cellvars, c.co_flags, c.co_argcount))
                walk(c, name + ".")
    tree = ast.parse(src)
    for n in ast.walk(tree):            # a class keeps its first line's number: not code
        for k, v in (("lineno", 1), ("end_lineno", 1), ("col_offset", 0), ("end_col_offset", 0)):
            if hasattr(n, k):
                setattr(n, k, v)
    walk(compile(tree, "x", "exec"), "")
    return out


EXPECTED = "(expected: calls an import)"
COVERED = "(covered by bar 5: "


def counts(line: str) -> bool:
    """Whether a printed difference fails the bar."""
    return not (line.endswith(EXPECTED) or COVERED in line)


def covered(src: str, module: str, comment: str) -> str:
    """Why bar 5's own words except this comment of `src`, or "": it is on, or
    directly above, an import, or it names the module it sits in."""
    at = [t.start[0] for t in tokenize.generate_tokens(io.StringIO(src).readline)
          if t.type == tokenize.COMMENT and t.string.strip() == comment]
    body = [(n.lineno, n.end_lineno, isinstance(n, (ast.Import, ast.ImportFrom)))
            for n in ast.parse(src).body]
    if at and all(next((imp for _a, b, imp in body if b >= line), False) for line in at):
        return COVERED + "import block)"
    if module in comment or module[:-3].replace("/", ".") + " " in comment + " ":
        return COVERED + "names its module)"
    return ""


def comments(src: str) -> collections.Counter:
    return collections.Counter(
        t.string.strip() for t in tokenize.generate_tokens(io.StringIO(src).readline)
        if t.type == tokenize.COMMENT)


def robot_imports(src: str) -> set:
    out = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.ImportFrom):
            # `from . import x` and `from .x import y`: the package is robot
            mod = ".".join(p for p in (("robot",) if n.level else ()) + (n.module or "",) if p)
            if mod.split(".")[0] == "robot":
                out |= {f"robot.{a.name}" for a in n.names} if mod == "robot" else {mod}
        elif isinstance(n, ast.Import):
            out |= {a.name for a in n.names if a.name.startswith("robot")}
    return out


def compare(base: str, new: dict) -> list:
    """Every difference between the base's text and the three modules' texts."""
    bad = []
    had = items(base)
    got = {m: items(s) for m, s in new.items()}
    where = collections.defaultdict(list)
    for m, rows in got.items():
        for name, dump, _ in rows:
            where[name].append((m, dump))
    for name, dump, _ in had:
        want = MODULES if name in plan.REPEATED else (plan.WHERE.get(name, plan.CONTROLLER),)
        at = where.pop(name, [])
        if not set(m for m, _ in at) <= set(want) or not at or (
                name not in plan.REPEATED and len(at) != 1):
            bad.append(f"tree: {name} is in {[m for m, _ in at]}, not {want}")
        bad += [f"tree: {name} in {m} is not the base's" for m, d in at if d != dump]
    bad += [f"tree: {name} is new, in {[m for m, _ in at]}" for name, at in where.items()]
    order = {name: i for i, (name, _, _) in enumerate(had)}
    for m, rows in got.items():
        idx = [order[n] for n, _, _ in rows if n in order and n not in plan.REPEATED]
        if idx != sorted(idx):
            bad.append(f"order: {m} does not keep the base's order")
    a, b = codes(base), collections.defaultdict(list)
    for s in new.values():
        for k, v in codes(s).items():
            b[k] += v
    for k in sorted(set(a) | set(b)):
        if sorted(map(repr, a.get(k, []))) != sorted(map(repr, b.get(k, []))):
            bad.append(f"bytecode: {k}{' ' + EXPECTED if k in CALLS_AN_IMPORT else ''}")
    want, have = comments(base), sum((comments(s) for s in new.values()), collections.Counter())
    bad += [f"comment lost ({n}): {c} {covered(base, plan.CONTROLLER, c)}".rstrip()
            for c, n in (want - have).items()]
    for c, n in (have - want).items():
        why = [covered(s, m, c) for m, s in new.items() if c in comments(s)]
        bad.append(f"comment new ({n}): {c} {why[0] if all(why) else ''}".rstrip())
    for m, s in new.items():
        may = MAY_IMPORT[m] | (robot_imports(base) if m == plan.CONTROLLER else set())
        extra = robot_imports(s) - may
        if extra:
            bad.append(f"names: {m} imports {sorted(extra)}")
    return bad


def loads(src: str) -> set:
    """Every global name the module loads: its top level (defaults, decorators
    and annotations included), its functions and its classes."""
    out = set()

    def walk(code):
        out.update(i.argval for i in dis.get_instructions(code)
                   if i.opname in ("LOAD_GLOBAL", "LOAD_NAME"))
        for c in code.co_consts:
            if hasattr(c, "co_code"):
                walk(c)
    walk(compile(src, "x", "exec"))
    return {n for n in out if not n.startswith("__")}


def same(a, b) -> bool:
    """One object, or a definition of each module's own: a function or class of
    the same name (its code is `compare()`'s), or a value equal in type and
    content (`Geometry` field by field: each side has its own class)."""
    if a is b:
        return True
    if hasattr(a, "__qualname__") or hasattr(b, "__qualname__"):
        return type(a) is type(b) and a.__qualname__ == b.__qualname__
    if type(a).__name__ == type(b).__name__ == "Geometry":
        return all(getattr(a, k) == getattr(b, k) for k in type(b).__slots__)
    return type(a) is type(b) and a == b


def load(text: str, name: str):
    """A module from its text, not entered in sys.modules."""
    mod = types.ModuleType(name)
    exec(compile(text, name, "exec"), mod.__dict__)
    return mod


def resolve(old, mods: dict, new: dict, base: str) -> list:
    """Every global a module loads resolves in that module, to what it was. A
    missing import is not a syntax error, and several guards catch Exception
    and refuse: a NameError there would read as a veto (or, in
    `_BandHold._sector()`, as no scan). And bar 4: every name of the base's
    robot.safety, whether or not anything there loads it."""
    bad = []
    defined = {name for name, _, _ in items(base)}
    for m, mod in mods.items():
        for name in sorted(loads(new[m])):
            if not hasattr(mod, name):
                if not hasattr(builtins, name):
                    bad.append(f"globals: {m} loads {name}, which it does not have")
            elif name in vars(old) and not same(getattr(mod, name), getattr(old, name)):
                bad.append(f"globals: {name} in {m} is not the base's")
    now = mods[plan.CONTROLLER]
    for name, was in vars(old).items():
        if name.startswith("__"):
            continue
        if not hasattr(now, name):
            bad.append(f"names: robot.safety.{name} is gone")
            continue
        is_ = getattr(now, name)
        if name not in defined:                     # the base imported it: the same object
            if is_ is not was:
                bad.append(f"names: robot.safety.{name} is another object than the base's import")
            continue
        if not same(is_, was):
            bad.append(f"names: robot.safety.{name} is {is_!r}, the base's {was!r}")
        if name in plan.WHERE:
            part = mods[plan.WHERE[name]]
            if getattr(part, name, None) is not is_:
                bad.append(f"names: robot.safety.{name} is not {plan.WHERE[name]}'s object")
            if not same(getattr(part, name, None), was):
                bad.append(f"names: {name} in {plan.WHERE[name]} is not the base's value")
    return bad


def runtime(base: str, new: dict) -> list:
    return resolve(load(base, "safety_base"), {
        m: importlib.import_module(m[:-3].replace("/", ".")) for m in MODULES}, new, base)


def main() -> int:
    base = subprocess.check_output(["git", "show", f"{sys.argv[1]}:robot/safety.py"], text=True)
    new = {m: Path(m).read_text() if Path(m).exists() else "" for m in MODULES}
    bad = compare(base, new)
    if all(new.values()):
        bad += runtime(base, new)
    print("\n".join(bad))
    excepted = [b for b in bad if not counts(b)]
    bad = [b for b in bad if counts(b)]
    print(f"{len(items(base))} definitions, {sum(map(len, codes(base).values()))} functions, "
          f"{sum(comments(base).values())} comment lines at the base; {len(excepted)} differences bar 5 "
          f"excepts, {len(bad)} it does not: {'FAIL' if bad else 'PASS'}")
    return bool(bad)


if __name__ == "__main__":
    raise SystemExit(main())
