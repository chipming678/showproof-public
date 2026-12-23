"""Light-mode hardening: red/green evidence, not a promise.

A light PASS used to need only a file needle plus a passing
test command at strength >= 50. That let a broken ``add()``
earn LIGHT PASS behind one weak, never-failed test: nothing
proved the test could fail, or that the changed file was the
fix. Light now additionally requires, before any PASS:

- shape (refused pre-run, exit 2): exactly one ``file`` check
  with a ``contains`` needle on the changed code file (never
  a test file -- rewinding the tests proves nothing) and one
  ``command`` check declaring ``min_tests_passed >= 3`` (the
  regression case plus at least two extra/property cases),
  ``max_tests_skipped: 0`` and ``expect_exit`` absent/0 (a
  nonzero expectation lets a suite with failing tests be the
  "green" run);
- green counts: the passing run's own summary must report
  ``failed == 0``, ``skipped == 0`` and at least the declared
  passed count -- exit 0 alone is not green;
- red/green (verified here, only when the green run would
  otherwise PASS): the changed file is tracked in git and
  differs from its pre-fix version (``HEAD`` for an uncommitted
  fix, ``HEAD^`` for a fix already committed as ``HEAD``), no
  other non-test file is dirty/untracked-code (or, for a
  committed fix, changed in that commit), and the *same*
  command check FAILs with that pre-fix version in place --
  with at least one real test failure in its summary, not a
  collection/syntax error, a stdout-needle miss, or a dropped
  passed count -- and PASSes again after the fix is restored.
  The file is swapped in place for the red run and restored
  byte-for-byte (hash-verified, mode and times restored)
  afterwards; hashes and the base ref land in the receipt.
  The swap never follows a symlink: the file must be a
  regular, singly-linked file, every write is no-follow and
  inode-checked, and if the command replaces the path during
  red the impostor name is unlinked (never written through)
  and the fix recreated. The workspace (git status entries
  plus hashes of code/test/config files) is rechecked after
  red and after the green re-run, so a command that breaks
  or rewrites a helper file mid-verification fails instead
  of passing on state it manufactured.

No git base, an untracked/new file, an unchanged file, a
dirty helper, or a test that also passes pre-fix (never
failed) cannot earn a LIGHT PASS: the command result flips
to FAIL with the reason. Escalate to the full route instead
of stretching light.

Anti-hardcode: a changed file whose new code is a literal
lookup table (``{(2, 3): 5, ...}[(a, b)]``) or a chain of
literal-equality branches returning literals, keyed to the
declared cases, is refused a LIGHT PASS -- red/green over
three author-chosen inputs cannot tell it from a real fix,
and showproof invents no held-out inputs. That includes
the one-entry form ``{(2, 3): 5}.get((a, b), 0)`` (one
declared case answered, the rest defaulted): a changed
function whose every return is a constant or a lookup
into a constant tuple-keyed table with a constant default
is refused. Single-key (scalar) dispatch and a cache
whose fallback computes are not that shape and pass. The
scan is syntactic (Python AST, plus a narrow literal-table
pattern for other languages): a formula fitted to the
cases, a scalar-key table, or a table built by
computation still passes.

Honest limits (docs/light-mode.md): red/green proves the
declared tests detect the pre-fix code, not that they cover
the input space -- three weak cases chosen to pass a broken
implementation still pass, extra cases are author-declared
(not hidden inputs showproof invents), and only the one
file-checked file is rewound, so a fix spread over other
files is not red-tested as a whole. One hardcoded shape is
refused mechanically (constant_return_fix): a changed
function whose every return constant-folds independent of
its required inputs, or answers from a constant
tuple-keyed lookup table with a constant default (the
one-entry ``{(2, 3): 5}.get((a, b), 0)`` included), in
python (AST folding) or the narrow JS/TS literal shapes;
a scalar-key dispatch table, a lookup wrapped in another
expression, imported helpers and config attributes cannot
be folded without guessing and are not caught. A test
that asserts on the changed file's *source text* instead
of its behaviour also fails red and passes green while
the behaviour stays
broken; showproof cannot tell a source assertion from a
behaviour assertion in an arbitrary runner, so that remains
a documented loophole, as do dirty test files/conftest
helpers (allowed, since writing the regression test beside
the fix is the normal flow) which are not rewound either.
"""
from __future__ import annotations

import ast
import hashlib
import os
import posixpath
import re
import stat as statmod
import subprocess
import time

from .toolpath import safe_env, safe_which

LIGHT_MIN_STRENGTH = 50
# Regression case + at least two extra/property cases.
LIGHT_MIN_TESTS_PASSED = 3

_TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs",
              "testing"}
_TEST_NAME = re.compile(
    r"^(test_.+|.+_tests?|.+\.tests?|.+_spec|.+\.spec|"
    r"conftest)\.[^.]+$", re.IGNORECASE)
_CODE_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".rb", ".go", ".rs", ".java", ".kt", ".kts", ".scala",
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".cs",
    ".php", ".swift", ".m", ".mm", ".sh", ".bash", ".zsh",
    ".pl", ".pm", ".lua", ".r", ".jl", ".ex", ".exs",
    ".erl", ".hrl", ".clj", ".cljs", ".hs", ".ml", ".fs",
    ".fsx", ".vb", ".dart", ".groovy", ".ps1", ".bat",
    ".cmd", ".sql",
}
_CONFIG_EXTS = {".toml", ".yaml", ".yml", ".ini", ".cfg",
                ".json", ".xml"}
# Untracked code under these is build/cache output, not a
# helper the fix could hide in (gitignore should cover them;
# when it does not, they still must not block a light PASS).
_ARTIFACT_DIRS = {"__pycache__", "node_modules", ".venv",
                  "venv", ".tox", ".nox", "htmlcov", "dist",
                  "build", "target", ".showproof",
                  ".pytest_cache", ".mypy_cache",
                  ".ruff_cache"}
_HASH_CAP_BYTES = 8 * 1024 * 1024
_HASH_TOTAL_CAP = 64 * 1024 * 1024
_HASH_FILE_CAP = 1000


def _norm_rel(path):
    return posixpath.normpath(
        str(path or "").replace("\\", "/"))


def _is_test_path(path):
    rel = _norm_rel(path)
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p.lower() in _TEST_DIRS for p in parts[:-1]):
        return True
    return bool(parts and _TEST_NAME.match(parts[-1]))


def _ext(path):
    return os.path.splitext(str(path))[1].lower()


def _is_code_path(path):
    return _ext(path) in _CODE_EXTS


def _is_identity_path(path):
    """Files whose content identity the workspace recheck
    hashes: code, tests and config (a helper, a conftest or a
    pytest config rewritten mid-run changes what green means).
    """
    return (_is_code_path(path) or _is_test_path(path)
            or _ext(path) in _CONFIG_EXTS)


def light_shape_error(checks, label="--light"):
    """Why a claim is not light-shaped, or None if it is.

    Shared by CLI ``check --light`` and MCP ``mode="light"`` so
    both refuse the same shapes pre-run (nothing executes).
    """
    checks = list(checks or [])
    types = sorted(str(c.get("type")) for c in checks
                   if isinstance(c, dict))
    if types != ["command", "file"] or len(checks) != 2:
        return (f"{label} is only for a tiny low-risk change: "
                f"exactly 2 checks, one file check on the changed "
                f"file and one command check running its test; "
                f"this claim has {len(checks)} check(s) "
                f"({', '.join(types) or 'none'}). Escalate to the "
                f"full route (doctor/init/lint/interrogate, "
                f"--min-strength 80) -- visual, release, security, "
                f"multi-file or uncertain work is never light")
    file_check = next(c for c in checks if c.get("type") == "file")
    command = next(c for c in checks if c.get("type") == "command")
    contains = file_check.get("contains")
    needles = contains if isinstance(contains, list) else [contains]
    if not any(isinstance(n, str) and n.strip() for n in needles):
        return (f"{label} file check must declare a distinctive "
                f"`contains` needle from the fix itself; existence "
                f"or size alone cannot earn a LIGHT PASS. Add the "
                f"needle, or escalate to the full route "
                f"(--min-strength 80)")
    if _is_test_path(file_check.get("path")):
        return (f"{label} file check must bind to the changed "
                f"code file, not a test file "
                f"({file_check.get('path')!r}): rewinding the "
                f"tests for the red run proves nothing about "
                f"the fix. Point it at the changed code file, "
                f"or escalate to the full route "
                f"(--min-strength 80)")
    expect_exit = command.get("expect_exit")
    if expect_exit is not None and (
            isinstance(expect_exit, bool) or expect_exit != 0):
        return (f"{label} command check must declare "
                f"expect_exit: 0 (or omit it); "
                f"expect_exit {expect_exit!r} would let a suite "
                f"with failing tests count as the green run. "
                f"Fix the expectation, or escalate to the full "
                f"route (--min-strength 80)")
    min_tests = command.get("min_tests_passed")
    if (isinstance(min_tests, bool)
            or not isinstance(min_tests, int)
            or min_tests < LIGHT_MIN_TESTS_PASSED):
        return (f"{label} command check must declare "
                f"min_tests_passed >= {LIGHT_MIN_TESTS_PASSED} "
                f"(the regression case plus at least two "
                f"extra/property cases with different inputs); "
                f"one weak or never-failed test cannot earn a "
                f"LIGHT PASS. Add cases, or escalate to the full "
                f"route (--min-strength 80)")
    if command.get("max_tests_skipped") != 0:
        return (f"{label} command check must declare "
                f"max_tests_skipped: 0, so skipped cases cannot "
                f"hide the regression/extra cases. Fix the bound, "
                f"or escalate to the full route "
                f"(--min-strength 80)")
    return None


def _git(cwd, *argv):
    """git stdout bytes, or None on any failure. Read-only verbs
    only (rev-parse/show/status/diff); never writes the repo."""
    git = safe_which("git")
    if not git:
        return None
    env = safe_env({k: v for k, v in os.environ.items()
                    if not k.startswith("GIT_")})
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["GIT_GRAFT_FILE"] = os.devnull
    try:
        proc = subprocess.run(
            [git, "-C", cwd, *argv], capture_output=True,
            timeout=30, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fail_command(results, command_index, reason, evidence):
    result = results[command_index]
    result["status"] = "fail"
    result["passed"] = False
    result["detail"] = reason
    failures = list(result.get("failures") or [])
    failures.append(reason)
    result["failures"] = failures
    ev = result.get("evidence")
    if not isinstance(ev, dict):
        ev = {}
    ev["light_red_green"] = evidence
    result["evidence"] = ev


def _counts(evidence):
    """Validated test counts from a result's evidence, or None."""
    if not isinstance(evidence, dict):
        return None
    tests = evidence.get("tests")
    if not isinstance(tests, dict):
        return None
    counts = {}
    for key in ("passed", "failed", "skipped"):
        value = tests.get(key)
        if isinstance(value, bool) or not isinstance(value, int) \
                or value < 0:
            return None
        counts[key] = value
    if isinstance(tests.get("runner"), str):
        counts["runner"] = tests["runner"]
    return counts


def _green_problem(evidence, min_tests):
    """Why a would-be green run is not green, or None.

    The check itself already binds counts when expect_exit is
    0; light re-binds them from the recorded summary so a
    cached/relayed result, or any path that let failing tests
    ride along, cannot be the green half of red/green.
    """
    if isinstance(evidence, dict):
        exit_code = evidence.get("exit_code")
        if exit_code is not None and exit_code != 0:
            return f"green run exited {exit_code}, not 0"
    counts = _counts(evidence)
    if counts is None:
        return ("green run recorded no test-count summary, so "
                "failed == 0 cannot be verified")
    if counts["failed"] != 0:
        return (f"green run summary reports {counts['failed']} "
                f"failed test(s); a suite with failures is not "
                f"green, whatever its exit code")
    if counts["skipped"] != 0:
        return (f"green run summary reports {counts['skipped']} "
                f"skipped test(s), want 0")
    if counts["passed"] < min_tests:
        return (f"green run summary reports only "
                f"{counts['passed']} passed test(s), want "
                f">= {min_tests}")
    return None


_COLLECTION_MARKERS = (
    "error collecting", "errors during collection",
    "collection error", "interrupted:",
)


def _red_problem(red):
    """Why a failing red run is not a real test failure.

    Red must fail *tests*: a collection/syntax/import error,
    a stdout-needle miss, or a dropped passed count with zero
    failures proves the pre-fix file broke the harness, not
    that the regression cases detect the bug.
    """
    counts = _counts(red.evidence)
    if counts is None:
        return ("red run recorded no test-count summary, so a "
                "real test failure on pre-fix code is unproven")
    if counts["failed"] < 1:
        return (f"red run failed the check with "
                f"{counts['failed']} failed test(s) "
                f"({counts['passed']} passed): the failure came "
                f"from a needle/count/exit bound, not from a "
                f"test detecting the pre-fix bug")
    text = ""
    if isinstance(red.evidence, dict):
        text = "\n".join(
            str(red.evidence.get(name) or "")
            for name in ("stdout", "stderr")).lower()
    if any(marker in text for marker in _COLLECTION_MARKERS):
        return ("red run died in collection, so no test "
                "actually failed on the pre-fix code; a "
                "syntax/import break is not a regression case")
    # Error-only summaries merge into failed in the count
    # parser (pytest "1 error", unittest "errors=1"): require
    # an explicit failure count when an error count is shown.
    error_only = (
        re.search(r"\b[1-9]\d* errors? in [\d.]+s\b", text)
        or re.search(r"\berrors?\s*=\s*[1-9]", text))
    explicit_failed = (
        re.search(r"\b[1-9]\d* failed\b", text)
        or re.search(r"\bfailures?\s*=\s*[1-9]", text)
        or "--- fail" in text)
    if error_only and not explicit_failed:
        return ("red run summary reports errors, not failed "
                "tests, so no test actually failed on the "
                "pre-fix code; a syntax/import break is not a "
                "regression case")
    return None


# --------------------------------- constant-return (hardcoded) fix
#
# Red/green cannot tell a real fix from a hardcoded one when
# every author case shares one expected value: add(a, b)
# returning constant 5 is red on a-b and green on 2+3 / 1+4 /
# 0+5. Pinning the test files does not close that (the weak
# cases are then pinned, still weak), and capping unpinned
# light runs would kill the normal flow (regression test
# written beside the fix) without touching it. The mechanical
# shape that is detectable: a changed function whose every
# reachable return constant-folds independent of its required
# inputs (5 + 0*a, a same-value lookup table, int("5"), a
# same-file constant helper, an untouched default parameter).
# That cannot earn a LIGHT PASS -- a genuinely constant
# function (flag/version/default) escalates to the full
# route, where a stronger claim can say so. What cannot be
# folded without guessing (a table with different values per
# case, imported helpers, eval/globals, config attributes)
# is documented in docs/light-mode.md, not patched. Clamps,
# defaults and flags returning different values on different
# paths do not fold and pass light normally.

_MISS = (False, None)


def _ok(value):
    return (True, value) if len(repr(value)) <= 500 else _MISS


def _fold_all(nodes, env, functions, depth):
    folded = [_fold(n, env, functions, depth + 1) for n in nodes]
    if all(ok for ok, _ in folded):
        return True, [value for _, value in folded]
    return False, None


def _truthiness(node, env, functions, depth=0):
    """True/False when a test's truthiness is input-free
    (``a or True``, ``a and False``), else None."""
    import ast
    ok, value = _fold(node, env, functions, depth)
    if ok:
        return bool(value)
    if isinstance(node, ast.BoolOp):
        parts = [_truthiness(v, env, functions, depth + 1)
                 for v in node.values]
        if isinstance(node.op, ast.Or) and True in parts:
            return True
        if isinstance(node.op, ast.And) and False in parts:
            return False
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        inner = _truthiness(node.operand, env, functions, depth + 1)
        return None if inner is None else not inner
    return None


def _fold(node, env, functions, depth=0):
    """(True, value) when an expression's value cannot depend
    on the function's inputs, else (False, None)."""
    import ast
    if node is None or depth > 6:
        return _MISS
    try:  # pure literal subtrees, incl. containers/arithmetic
        return _ok(ast.literal_eval(node))
    except Exception:
        pass
    if isinstance(node, ast.Name):
        return _ok(env[node.id]) if node.id in env else _MISS
    if isinstance(node, ast.NamedExpr):
        return _fold(node.value, env, functions, depth + 1)
    if isinstance(node, ast.Attribute):
        key = (f"{node.value.id}.{node.attr}"
               if isinstance(node.value, ast.Name) else None)
        return _ok(env[key]) if key in env else _MISS
    if isinstance(node, ast.IfExp):
        truth = _truthiness(node.test, env, functions, depth)
        if truth is not None:
            return _fold(node.body if truth else node.orelse,
                         env, functions, depth + 1)
        ok_b, body = _fold(node.body, env, functions, depth + 1)
        ok_o, other = _fold(node.orelse, env, functions, depth + 1)
        if ok_b and ok_o and body == other:
            return _ok(body)
        return _MISS
    if isinstance(node, ast.BoolOp):
        values = list(node.values)
        while values:
            ok, value = _fold(values[0], env, functions, depth + 1)
            if not ok:
                return _MISS
            if isinstance(node.op, ast.And) and not value:
                return _ok(value)
            if isinstance(node.op, ast.Or) and value:
                return _ok(value)
            values = values[1:]
            if not values:
                return _ok(value)
        return _MISS
    if isinstance(node, ast.BinOp):
        ok_l, left = _fold(node.left, env, functions, depth + 1)
        ok_r, right = _fold(node.right, env, functions, depth + 1)
        if ok_l and ok_r:
            import operator
            ops = {ast.Add: operator.add, ast.Sub: operator.sub,
                   ast.Mult: operator.mul, ast.Div: operator.truediv,
                   ast.FloorDiv: operator.floordiv,
                   ast.Mod: operator.mod, ast.Pow: operator.pow,
                   ast.BitAnd: operator.and_, ast.BitOr: operator.or_,
                   ast.BitXor: operator.xor, ast.LShift: operator.lshift,
                   ast.RShift: operator.rshift}
            fn = ops.get(type(node.op))
            if fn is None or (isinstance(node.op, ast.Pow)
                              and not (isinstance(right, (int, float))
                                  and abs(right) <= 64)):
                return _MISS
            try:
                return _ok(fn(left, right))
            except Exception:
                return _MISS
        # One unknown side, value still input-free.
        same = ast.dump(node.left) == ast.dump(node.right)
        zero = (ok_l and left == 0) or (ok_r and right == 0)
        if isinstance(node.op, (ast.Mult, ast.BitAnd)) and zero:
            return _ok(0)
        if isinstance(node.op, (ast.Sub, ast.BitXor, ast.Mod)) and same:
            return _ok(0)
        if isinstance(node.op, (ast.Div, ast.FloorDiv)) and same:
            return _ok(1)
        if isinstance(node.op, ast.Mod) and (
                (ok_l and left == 0) or (ok_r and right == 1)):
            return _ok(0)
        if isinstance(node.op, ast.FloorDiv) and ok_l and left == 0:
            return _ok(0)
        if isinstance(node.op, ast.Pow) and (
                (ok_r and right == 0) or (ok_l and left == 1)):
            return _ok(1)
        return _MISS
    if isinstance(node, ast.Subscript):
        ok, container = _fold(node.value, env, functions, depth + 1)
        if not ok:
            return _MISS
        ok_i, index = _fold(node.slice, env, functions, depth + 1)
        if ok_i:
            try:
                return _ok(container[index])
            except Exception:
                return _MISS
        # Lookup whose every value is one constant: the
        # result cannot depend on the key.
        try:
            values = (list(container.values())
                      if isinstance(container, dict)
                      else list(container))
        except Exception:
            return _MISS
        if values and all(v == values[0] for v in values):
            return _ok(values[0])
        return _MISS
    if isinstance(node, ast.Call):
        return _fold_call(node, env, functions, depth)
    return _MISS


_FOLD_BUILTINS = {"int", "float", "str", "bool", "abs",
                  "round", "len", "sum", "min", "max",
                  "sorted", "list", "tuple", "set", "chr",
                  "ord", "hex", "oct", "bin", "repr"}
_MUTATING = {"append", "extend", "insert", "remove", "pop",
             "clear", "sort", "reverse", "update", "add",
             "discard", "setdefault", "write"}


def _fold_call(node, env, functions, depth):
    import ast
    # dict.get(unknown_key, same_default) over a same-value
    # table folds before generic argument folding.
    if isinstance(node.func, ast.Attribute) \
            and node.func.attr == "get" and len(node.args) == 2:
        ok_c, container = _fold(node.func.value, env, functions, depth + 1)
        ok_d, default = _fold(node.args[1], env, functions, depth + 1)
        if ok_c and ok_d and isinstance(container, dict) and container:
            values = list(container.values())
            if all(v == values[0] == default for v in values):
                return _ok(values[0])
    ok, args = _fold_all(node.args, env, functions, depth)
    kwargs = {}
    if ok:
        for keyword in node.keywords:
            if keyword.arg is None:
                ok = False
                break
            ok_k, value = _fold(keyword.value, env, functions, depth + 1)
            if not ok_k:
                ok = False
                break
            kwargs[keyword.arg] = value
    if isinstance(node.func, ast.Name):
        name = node.func.id
        callee = functions.get(name) or env.get(name)
        if isinstance(callee, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.Lambda)) and depth < 3:
            # Unknown arguments bind as unknown; a helper
            # returning a constant regardless still folds.
            raw = [(_fold(a, env, functions, depth + 1))
                   for a in node.args]
            bound = {}
            for (pname, _default), (a_ok, a_value) in zip(
                    _function_params(callee), raw):
                if a_ok:
                    bound[pname] = a_value
            for keyword in node.keywords:
                if keyword.arg:
                    k_ok, k_value = _fold(
                        keyword.value, env, functions, depth + 1)
                    if k_ok:
                        bound[keyword.arg] = k_value
            return _fold_callee(callee, bound, env, functions, depth)
        if not ok or name in env:
            return _MISS
        if name in _FOLD_BUILTINS:
            import builtins
            try:
                return _ok(getattr(builtins, name)( *args, **kwargs))
            except Exception:
                return _MISS
        if name == "iter" and len(args) == 1:
            try:
                return _ok(list(args[0]))
            except Exception:
                return _MISS
        if name == "next" and args:
            try:
                return _ok(list(args[0])[0])
            except Exception:
                return _ok(args[1]) if len(args) > 1 else _MISS
        return _MISS
    if not ok or not isinstance(node.func, ast.Attribute):
        return _MISS
    ok_o, obj = _fold(node.func.value, env, functions, depth + 1)
    method = node.func.attr
    if not ok_o or method in _MUTATING or method.startswith("_"):
        return _MISS
    if not isinstance(obj, (str, bytes, list, tuple, dict, set, int, float)):
        return _MISS
    try:
        return _ok(getattr(obj, method)(*args, **kwargs))
    except Exception:
        return _MISS


def _function_params(node):
    """[(name, default_node_or_None)] in call order."""
    positional = list(node.args.posonlyargs) + list(node.args.args)
    defaults = [None] * (len(positional)
                         - len(node.args.defaults)) \
        + list(node.args.defaults)
    params = list(zip([a.arg for a in positional], defaults))
    if node.args.vararg:
        params.append((node.args.vararg.arg, None))
    params.extend(zip([a.arg for a in node.args.kwonlyargs],
                      node.args.kw_defaults))
    if node.args.kwarg:
        params.append((node.args.kwarg.arg, None))
    return params


def _own_scope_nodes(node):
    """Nodes in a function's own scope (not nested defs)."""
    import ast
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        yield child
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                              ast.ClassDef, ast.Lambda)):
            continue
        stack.extend(ast.iter_child_nodes(child))


def _reachable_returns(node):
    """Return nodes that can execute: dead code after an
    unconditional return, and the untaken branch of a
    constant-test if/while, do not count -- otherwise
    ``return 5; return a + b`` evades by decoration."""
    import ast
    returns = []

    def block(statements):
        for stmt in statements:
            if isinstance(stmt, ast.Return):
                returns.append(stmt)
                return  # rest of this block is dead
            if isinstance(stmt, ast.Raise):
                return
            if isinstance(stmt, ast.If):
                truth = _truthiness(stmt.test, {}, {})
                if truth is not False:
                    block(stmt.body)
                if truth is not True:
                    block(stmt.orelse)
                continue
            if isinstance(stmt, ast.While):
                if _truthiness(stmt.test, {}, {}) is not False:
                    block(stmt.body)
                block(stmt.orelse)
                continue
            if isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    block(case.body)
                continue
            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.stmt) and not isinstance(
                        child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                ast.ClassDef)):
                    block([child])
                elif isinstance(child, ast.ExceptHandler):
                    block(child.body)

    block(node.body)
    return returns


def _local_env(node, env, functions):
    """env plus names bound once to a folded constant (or a
    local lambda) in the function's own scope; reassigned,
    loop and with names are unknown unless every iterated
    value is the same constant."""
    import ast
    result = dict(env)
    unknown = set()

    def bind(name, value):
        if name in unknown:
            return
        if name in result and result[name] != value:
            if isinstance(result[name], dict) and isinstance(value, dict):
                merged=dict(value); merged.update(result[name]); result[name]=merged; return
            unknown.add(name)
            result.pop(name, None)
        else:
            result[name] = value

    def unbind(target):
        for sub in ast.walk(target):
            if isinstance(sub, ast.Name) and isinstance( sub.ctx, ast.Store):
                unknown.add(sub.id)
                result.pop(sub.id, None)

    for child in _own_scope_nodes(node):
        if isinstance(child, (ast.Assign, ast.AnnAssign)) \
                and getattr(child, "value", None) is not None:
            targets = (child.targets if isinstance(
                child, ast.Assign) else [child.target])
            if isinstance(child.value, ast.Lambda) and len(
                    targets) == 1 and isinstance( targets[0], ast.Name):
                bind(targets[0].id, child.value)
                continue
            ok, value = _fold(child.value, result, functions)
            for target in targets:
                if ok and isinstance(target, ast.Name):
                    bind(target.id, value)
                elif ok and isinstance( target, (ast.Tuple, ast.List)) \
                        and isinstance(value, (tuple, list)) \
                        and len(target.elts) == len(value):
                    for elt, item in zip(target.elts, value):
                        if isinstance(elt, ast.Name):
                            bind(elt.id, item)
                        else:
                            unbind(elt)
                elif ok and isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) and isinstance(result.get(target.value.id, {}), dict):
                    kok,key=_fold(target.slice,result,functions)
                    if kok and isinstance(key,tuple):
                        updated=dict(result.get(target.value.id,{})); updated[key]=value; result[target.value.id]=updated
                    else: unbind(target.value)
                else:
                    unbind(target)
        elif isinstance(child, (ast.For, ast.AsyncFor)):
            ok, iterable = _fold(child.iter, result, functions)
            bound = False
            if ok and isinstance(child.target, ast.Name):
                try:
                    items = list(iterable)
                except Exception:
                    items = []
                if items and all(i == items[0] for i in items):
                    bind(child.target.id, items[0])
                    bound = True
            if not bound:
                unbind(child.target)
        elif isinstance(child, ast.AugAssign):
            unbind(child.target)
        elif isinstance(child, (ast.With, ast.AsyncWith)):
            for item in child.items:
                if item.optional_vars is not None:
                    unbind(item.optional_vars)
    return result


def _fold_callee(callee, bound, env, functions, depth):
    """Fold a same-file helper/lambda call, or miss."""
    import ast
    inner = dict(env)
    inner.update(bound)
    for name, default in _function_params(callee):
        if name not in inner and default is not None:
            ok, value = _fold(default, env, functions, depth + 1)
            if ok:
                inner[name] = value
    if isinstance(callee, ast.Lambda):
        return _fold(callee.body, inner, functions, depth + 1)
    inner = _local_env(callee, inner, functions)
    returns = _reachable_returns(callee)
    if not returns:
        return _MISS
    folded = [_fold(r.value, inner, functions, depth + 1)
              if r.value is not None else (True, None)
              for r in returns]
    if all(ok for ok, _ in folded) and len(
            {repr(v) for _, v in folded}) == 1:
        return folded[0]
    return _MISS


def _py_module(source):
    """({qualname: (dump, node)}, module_const_env) or None
    when unparseable. Module lambda assigns and class
    constants (``C.v``) count."""
    import ast
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    found = {}

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = prefix + child.name
                found[qual] = (ast.dump(child), child)
                visit(child, qual + ".")
            elif isinstance(child, ast.ClassDef):
                visit(child, prefix + child.name + ".")
            else:
                visit(child, prefix)

    visit(tree, "")
    env = {}
    for child in tree.body:
        if isinstance(child, ast.ClassDef):
            for stmt in child.body:
                if isinstance(stmt, ast.Assign) and len(
                        stmt.targets) == 1 and isinstance(
                        stmt.targets[0], ast.Name):
                    ok, value = _fold(stmt.value, env, {})
                    if ok:
                        env[f"{child.name}."
                            f"{stmt.targets[0].id}"] = value
        elif isinstance(child, ast.Assign) and len(
                child.targets) == 1 and isinstance(
                child.targets[0], ast.Name):
            name = child.targets[0].id
            if isinstance(child.value, ast.Lambda):
                found[name] = (ast.dump(child.value), child.value)
                continue
            ok, value = _fold(child.value, env, {})
            if ok:
                env[name] = value
            else:
                env.pop(name, None)
    return found, env


def _is_tuple_table(table, env, functions=None):
    import ast
    fake=ast.Call(func=ast.Attribute(value=table,attr="get"),args=[ast.Constant(value=0),ast.Constant(value=0)],keywords=[])
    return _lookup_table_return(fake, env, functions)

def _lookup_table_return(node, env, functions=None):
    """Return is a lookup into a constant tuple-keyed table.

    The one-entry evasion of the >=2-entry dispatch scan:
    ``{(2, 3): 5}.get((a, b), 0)`` answers the one declared
    case that needs a nonzero value and defaults the rest,
    so red/green over author-chosen inputs cannot tell it
    from a fix. A changed function whose every return is a
    constant or such a lookup is refused light. The table
    must be constant (a dict literal whose keys are all
    tuples and whose keys/values fold, or a name resolving
    through ``env`` to such a dict) and a ``.get`` default
    must fold too. What stays honest: single-key dispatch
    (scalar keys -- ``{200: "ok"}.get(code, "unknown")`` is
    how status/label maps are written), a cache whose
    fallback computes (``.get((a, b), a + b)``), a table
    whose values are computed, and a name that does not
    resolve to a constant dict (a live cache). A genuinely
    tuple-keyed constant dispatch escalates to the full
    route, like a genuinely constant function.
    """
    import ast
    if node is None:
        return False
    if isinstance(node, ast.Subscript):
        table = node.value
    elif isinstance(node, ast.Call) \
            and isinstance(node.func, ast.Attribute) \
            and node.func.attr == "get" \
            and 1 <= len(node.args) <= 2 and not node.keywords:
        table = node.func.value
        if len(node.args) == 2 \
                and not _fold(node.args[1], env, {})[0]:
            return False  # computing fallback: cache/dispatch
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Call) and isinstance(node.func.func, ast.Name) and node.func.func.id=="getattr" and len(node.func.args) in (2,3) and _fold(node.func.args[1],env,{})==(True,"get") and node.args:
        table=node.func.args[0]
        if len(node.args)>1 and not _fold(node.args[1],env,{})[0]:
            return False
    else:
        return False
    if isinstance(table, ast.DictComp):
        if len(table.generators)!=1: return False
        ok,pairs=_fold(table.generators[0].iter,env,{})
        if ok and pairs and all(isinstance(pair,tuple) and len(pair)==2 and isinstance(pair[0],tuple) for pair in pairs):
            return True
        return bool(ok and pairs) and isinstance(table.key,ast.Tuple) and _fold(table.value,env,{})[0] and all(isinstance(pair,tuple) for pair in pairs)
    if isinstance(table, ast.Call) and isinstance(table.func, ast.Name) and functions and table.func.id in functions:
        callee=functions[table.func.id]
        if isinstance(callee, ast.Lambda):
            return _is_tuple_table(callee.body,env,functions)
        returns=_reachable_returns(callee)
        return bool(returns) and all(r.value is not None and _is_tuple_table(r.value,env,functions) for r in returns)
    if isinstance(table, ast.Dict):
        if not table.keys:
            return False
        def entry(key,value):
            if key is None:
                return isinstance(value,ast.Dict) and bool(value.keys) and all(entry(k2,v2) for k2,v2 in zip(value.keys,value.values))
            if not isinstance(key, ast.Tuple):
                return False
            key_folds = _fold(key, env, {})[0] or all(
                _fold(elt, env, {})[0] for elt in key.elts)
            return key_folds and _fold(value, env, {})[0]
        return all(entry(k,v) for k,v in zip(table.keys,table.values))
    ok, value = _fold(table, env, {})
    return bool(ok and isinstance(value, dict) and value
                and all(isinstance(k, tuple) for k in value))


def _py_constant_return(source, base_source):
    """Changed python functions whose every reachable return
    folds independent of their required inputs."""
    import ast
    current = _py_module(source)
    base = _py_module(base_source)
    if current is None or base is None:
        return []
    functions, module_env = current
    base_functions, _benv = base
    by_name = {}
    for qual, (_dump, node) in functions.items():
        by_name.setdefault(qual.rsplit(".", 1)[-1], node)
    flagged = []
    for qual, (dump, node) in functions.items():
        if qual in base_functions and base_functions[qual][0] == dump:
            continue  # unchanged: not this fix
        params = _function_params(node)
        if not [name for name, default in params
                if default is None
                and name not in ("self", "cls")]:
            continue  # no-input constant getter is ordinary
        env = dict(module_env)
        for name, default in params:
            if default is not None:
                ok, value = _fold(default, module_env, by_name)
                if ok:
                    env[name] = value
        if isinstance(node, ast.Lambda):
            if _fold(node.body, env, by_name)[0] \
                    or _lookup_table_return(node.body, env, by_name):
                flagged.append(qual)
            continue
        if any(isinstance(n, (ast.Yield, ast.YieldFrom))
               for n in _own_scope_nodes(node)):
            continue
        returns = _reachable_returns(node)
        # A return that always raises (a / 0) never returns;
        # the except-branch constant is the real return.
        returns = [r for r in returns if not ( isinstance(r.value, ast.BinOp)
            and isinstance(r.value.op, (ast.Div, ast.FloorDiv, ast.Mod))
            and _fold(r.value.right, module_env, by_name)
            == (True, 0))]
        if not returns:
            continue
        env = _local_env(node, env, by_name)
        if all(r.value is None
               or _fold(r.value, env, by_name)[0]
               or _lookup_table_return(r.value, env, by_name)
               for r in returns):
            flagged.append(qual)
    return flagged


_JS_LITERAL = ( r"(?:-?\d[\d_]*(?:\.\d+)?|'[^'\\]*'|\"[^\"\\]*\""
    r"|`[^`$]*`|true|false|null|undefined)")
_JS_FUNCTION = re.compile( r"function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*\{"
    r"([^{}]*)\}")
_JS_ARROW = re.compile( r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
    r"\(([^)]*)\)\s*=>\s*(?:\{([^{}]*)\}|([^;\n]+))")


def _js_params(params):
    """(required_names, {defaulted_name: literal})."""
    required, defaulted = [], {}
    for part in params.split(","):
        part = part.strip()
        if not part:
            continue
        match = re.fullmatch( r"([A-Za-z_$][\w$]*)\s*(?::[^=]+)?"
            r"(?:=\s*(" + _JS_LITERAL + r"))?", part)
        if not match:
            return None, {}
        if match.group(2) is not None:
            defaulted[match.group(1)] = match.group(2)
        else:
            required.append(match.group(1))
    return required, defaulted


def _js_const_expr(expr, defaulted):
    """JS return expression that cannot depend on inputs."""
    expr = expr.strip().rstrip(";").strip()
    ident = r"[A-Za-z_$][\w$]*"
    if re.fullmatch(_JS_LITERAL, expr) or expr in defaulted:
        return True
    if re.fullmatch(_JS_LITERAL + r"(?:\s*[-+*/%]\s*"
                    + _JS_LITERAL + r")+", expr):
        return True
    if re.fullmatch(r"(?:0\s*\*\s*" + ident + r"|" + ident
                    + r"\s*\*\s*0)(?:\s*\+\s*" + _JS_LITERAL
                    + r")?", expr) or re.fullmatch(
            _JS_LITERAL + r"\s*\+\s*0\s*\*\s*" + ident, expr):
        return True
    if re.fullmatch(r"\[\s*" + _JS_LITERAL
                    + r"\s*\]\s*\[\s*0\s*\]", expr):
        return True
    if re.fullmatch(r"(?:Number|parseInt|parseFloat)\(\s*"
                    + _JS_LITERAL + r"\s*\)", expr):
        return True
    ternary = re.fullmatch(r"[^?:;]+\?\s*(" + _JS_LITERAL
                           + r")\s*:\s*(" + _JS_LITERAL + r")", expr)
    return bool(ternary
                and ternary.group(1) == ternary.group(2))


def _js_constant_return(source, base_source):
    """Changed JS/TS functions whose whole body returns a
    constant expression while taking required parameters.
    A clamp/flag returning different values does not match."""
    flagged = []
    candidates = [(m.group(1), m.group(2), m.group(3), m.group(0))
                  for m in _JS_FUNCTION.finditer(source)]
    for match in _JS_ARROW.finditer(source):
        body = match.group(3)
        if body is None:
            body = "return " + (match.group(4) or "")
        candidates.append((match.group(1), match.group(2),
                           body, match.group(0)))
    for name, params, body, whole in candidates:
        required, defaulted = _js_params(params)
        if not required or whole in base_source:
            continue
        body = body.strip()
        local = re.fullmatch(
            r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*("
            + _JS_LITERAL + r")\s*;\s*return\s+\1\s*;?", body)
        single = re.fullmatch(r"return\s+(.+?)\s*;?", body, re.DOTALL)
        if local or (single and _js_const_expr( single.group(1), defaulted)):
            if name not in flagged:
                flagged.append(name)
    return flagged


def constant_return_fix(path, current, base_blob):
    """Names of changed functions in the fix that ignore their
    inputs and return only constants, or [].

    ``current``/``base_blob`` are bytes (fix / pre-fix). Only
    python (AST) and the narrow JS/TS literal shape are
    judged; other languages return [] (documented limit)."""
    ext = _ext(path)
    try:
        source = current.decode("utf-8")
        base_source = base_blob.decode("utf-8")
    except (UnicodeDecodeError, AttributeError):
        return []
    if ext == ".py":
        return _py_constant_return(source, base_source)
    if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
        return _js_constant_return(source, base_source)
    return []


# ------------------------------------------- no-follow file swap

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _identity(st):
    return (st.st_dev, st.st_ino)


def _read_no_follow(path, identity=None):
    fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not statmod.S_ISREG(st.st_mode):
            raise OSError("not a regular file")
        if identity is not None and _identity(st) != identity:
            raise OSError("inode changed")
        chunks = []
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks), st
    finally:
        os.close(fd)


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _write_no_follow(path, data, identity, mode=None, times=None):
    """Overwrite the exact inode, never a symlink target."""
    fd = os.open(path, os.O_WRONLY | _O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not statmod.S_ISREG(st.st_mode) \
                or _identity(st) != identity \
                or st.st_nlink != 1:
            raise OSError(
                "changed file was replaced or hardlinked; "
                "refusing to write through it")
        os.ftruncate(fd, 0)
        _write_all(fd, data)
        if mode is not None and hasattr(os, "fchmod"):
            os.fchmod(fd, mode)
        if times is not None:
            os.utime(fd, times)
    finally:
        os.close(fd)


def _restore_fixed(path, current, identity, mode, times):
    """Restore fix bytes+mode+times after red.

    Returns (tampered_reason_or_None, error_or_None). If the
    command swapped the path for a symlink, a hardlink, a
    different regular file, or deleted it, the impostor name
    is unlinked -- unlink removes the name itself, never a
    symlink target or a hardlink's other name -- and the fix
    is recreated with O_EXCL. Nothing is ever written through
    a symlink or into a foreign inode.
    """
    tampered = None
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        tampered = "changed file was deleted during the red run"
        st = None
    except OSError as exc:
        return None, str(exc)
    if st is not None and (
            statmod.S_ISLNK(st.st_mode)
            or not statmod.S_ISREG(st.st_mode)
            or _identity(st) != identity
            or st.st_nlink != 1):
        kind = ("a symlink" if statmod.S_ISLNK(st.st_mode)
                else "a hardlink" if st.st_nlink != 1
                and statmod.S_ISREG(st.st_mode)
                else "a different file")
        tampered = (f"changed file was replaced with {kind} "
                    f"during the red run")
        if not (statmod.S_ISLNK(st.st_mode)
                or statmod.S_ISREG(st.st_mode)):
            return tampered, (
                "path is no longer a regular file or symlink; "
                "refusing to remove it")
    try:
        if tampered:
            if st is not None:
                os.unlink(path)
            fd = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL
                | _O_NOFOLLOW, mode)
            try:
                _write_all(fd, current)
                if hasattr(os, "fchmod"):
                    os.fchmod(fd, mode)
                os.utime(fd, times)
            finally:
                os.close(fd)
        else:
            _write_no_follow(path, current, identity,
                             mode=mode, times=times)
        data, st = _read_no_follow(path)
        if _sha256(data) != _sha256(current):
            return tampered, "hash mismatch after restore"
        if hasattr(os, "fchmod") \
                and statmod.S_IMODE(st.st_mode) != mode:
            return tampered, "mode mismatch after restore"
    except OSError as exc:
        return tampered, str(exc)
    return tampered, None


# --------------------------------------------- workspace identity

def _workspace_snapshot(root, rel):
    """Git status entries + content hashes, changed file aside.

    Tracked entries all count; untracked entries count only
    for code/test/config files outside artifact dirs (claim
    and receipt JSON are hashed but never block as "dirty";
    caches and coverage output are ignored). Returns None
    when git status cannot be read.
    """
    out = _git(root, "status", "--porcelain=v1", "-z",
               "--untracked-files=all")
    if out is None:
        return None
    tokens = out.split(b"\0")
    entries = {}
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if len(token) < 4:
            continue
        xy = token[:2].decode("ascii", "replace")
        path = token[3:].decode("utf-8", "surrogateescape")
        if xy[0] in "RC" or xy[1] in "RC":
            index += 1  # rename/copy origin token follows
        if path == rel:
            continue
        if xy == "??":
            parts = path.split("/")
            if any(p in _ARTIFACT_DIRS for p in parts[:-1]):
                continue
            if not _is_identity_path(path):
                continue
        entries[path] = xy
    return {"entries": entries, "hashes": None}


def _snapshot_hashes(root, snapshot):
    """Fill content hashes for identity files; False if the
    set is too large to verify honestly."""
    hashes = {}
    total = 0
    paths = [p for p in snapshot["entries"]
             if _is_identity_path(p)]
    if len(paths) > _HASH_FILE_CAP:
        return False
    for path in paths:
        full = os.path.join(root, path)
        try:
            st = os.lstat(full)
        except OSError:
            hashes[path] = "missing"
            continue
        if statmod.S_ISLNK(st.st_mode):
            try:
                hashes[path] = "link:" + os.readlink(full)
            except OSError:
                hashes[path] = "link:?"
            continue
        if not statmod.S_ISREG(st.st_mode) \
                or st.st_size > _HASH_CAP_BYTES:
            hashes[path] = f"stat:{st.st_mode}:{st.st_size}"
            continue
        total += st.st_size
        if total > _HASH_TOTAL_CAP:
            return False
        try:
            data, _st = _read_no_follow(full)
        except OSError:
            hashes[path] = "unreadable"
            continue
        hashes[path] = _sha256(data)
    snapshot["hashes"] = hashes
    return True


def _other_dirty(snapshot):
    """Non-test files dirty beside the changed file: a helper
    (or config/data) change light would not rewind."""
    others = []
    for path, xy in sorted(snapshot["entries"].items()):
        if _is_test_path(path):
            continue
        if xy == "??":
            # Untracked claim/receipt JSON and docs are normal
            # proof artifacts; untracked code/config (incl.
            # helper data JSON) is a helper the red run would
            # leave in place.
            if _is_code_path(path) or _ext(path) in _CONFIG_EXTS:
                base = path.rsplit("/", 1)[-1].lower()
                if base not in ("claim.json", "receipt.json"):
                    others.append(path)
        else:
            others.append(path)
    return others


def _snapshot_diff(before, after):
    changed = []
    for path in sorted(set(before["entries"])
                       | set(after["entries"])):
        if before["entries"].get(path) \
                != after["entries"].get(path):
            changed.append(path)
    before_hashes = before.get("hashes") or {}
    after_hashes = after.get("hashes") or {}
    for path in sorted(set(before_hashes) | set(after_hashes)):
        if before_hashes.get(path) != after_hashes.get(path) \
                and path not in changed:
            changed.append(path)
    return changed


def _literal(node):
    """True for a constant or a tuple/list of constants."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.Tuple, ast.List)):
        return bool(node.elts) and all(
            _literal(elt) for elt in node.elts)
    if isinstance(node, ast.UnaryOp) and isinstance(
            node.op, (ast.USub, ast.UAdd)):
        return _literal(node.operand)
    return False


def _hardcode_dispatch(data):
    """Literal lookup/equality dispatch in source, or None.

    The hardcoded-add shape: ``{(2, 3): 5, (0, 0): 0}[(a, b)]``
    or ``if a == 2 and b == 3: return 5`` chains -- behaviour
    keyed to the declared cases, indistinguishable from a fix
    by red/green over author-chosen inputs. Python is read by
    AST; other languages get one narrow pattern (a brace table
    of literal pairs subscripted/returned). A dispatch already
    present in the pre-fix version is the caller's to excuse.
    """
    try:
        tree = ast.parse(data.decode("utf-8", "replace"))
    except (SyntaxError, ValueError):
        tree = None
    if tree is not None:
        branches = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict) and len(node.keys) >= 2 \
                    and all(k is not None and _literal(k)
                            for k in node.keys) \
                    and all(_literal(v) for v in node.values):
                return ("a literal lookup table "
                        f"({len(node.keys)} literal key(s) -> "
                        "literal values)")
            if isinstance(node, ast.If):
                test = node.test
                parts = test.values if isinstance(
                    test, ast.BoolOp) else [test]
                literal_eq = parts and all(
                    isinstance(part, ast.Compare)
                    and len(part.ops) == 1
                    and isinstance(part.ops[0], ast.Eq)
                    and (_literal(part.left)
                         or _literal(part.comparators[0]))
                    for part in parts)
                returns_literal = any(
                    isinstance(stmt, ast.Return)
                    and stmt.value is not None
                    and _literal(stmt.value)
                    for stmt in node.body)
                if literal_eq and returns_literal:
                    branches += 1
        if branches >= 2:
            return (f"{branches} literal-equality "
                    "branches returning literals")
        return None
    text = data.decode("utf-8", "replace")
    if re.search(r"\{\s*\(?\s*-?[\d\"'][^}]{0,200}?"
                 r"(?::|=>)\s*-?[\d\"'][^}]*\}", text):
        return "a literal lookup table"
    return None


_SUPPORT_NAMES = {"conftest", "helper", "helpers", "fixture",
                  "fixtures", "factory", "factories",
                  "support", "mocks", "mock", "fakes", "fake"}


def _dirty_test_support(root, snapshot):
    """Dirty test-support files light cannot rewind.

    A modified tracked conftest/helper/fixture can
    manufacture the green red/green then certifies (tampered
    expected values, patched behaviour); light has no pin
    mechanism, so that escalates to the full route where
    the support file is sha256-pinned and reviewable. An
    untracked new support file is the honest new-fixture
    flow and passes unless its contents patch behaviour
    (monkeypatch/mock/setattr/collection hooks), which is
    tamper-shaped in a tiny fix. Dirty test files
    themselves stay allowed: writing the regression case
    beside the fix is the normal light flow."""
    flagged = []
    for path, xy in sorted(snapshot["entries"].items()):
        parts = path.split("/")
        stem = parts[-1].lower().rsplit(".", 1)[0]
        in_test_dir = any(part.lower() in _TEST_DIRS
                          for part in parts[:-1])
        is_support = stem in _SUPPORT_NAMES or (
            in_test_dir and _ext(path) == ".py"
            and not _TEST_NAME.match(parts[-1]))
        if not is_support:
            continue
        if xy != "??":
            flagged.append(path)
            continue
        try:
            full = os.path.join(root, path)
            if os.path.getsize(full) > 262144:
                flagged.append(path)
                continue
            with open(full, encoding="utf-8",
                      errors="replace") as handle:
                text = handle.read()
        except OSError:
            flagged.append(path)
            continue
        if re.search(r"monkeypatch|\bmock\b|unittest\.mock"
                     r"|setattr\s*\(|collection_modifyitems"
                     r"|collect_ignore", text):
            flagged.append(path)
    return flagged



def _source_text_tests(root, rel):
    """Test files asserting on the changed file's text
    without importing it: red/green then proves the needle
    appeared, not that behaviour changed (a comment carrying
    ``return a + b`` passes over broken code). A test that
    imports the module has behaviour beside the text and
    passes; reading fixture/output files is not this."""
    stem = os.path.splitext(os.path.basename(rel))[0]
    base = os.path.basename(rel)
    flagged = []
    roots = [root] + [os.path.join(root, d) for d in
                      ("tests", "test", "__tests__", "spec")]
    seen = set()
    for start in roots:
        if not os.path.isdir(start):
            continue
        for dirpath, dirnames, filenames in os.walk(start):
            dirnames[:] = [d for d in dirnames
                           if d not in _ARTIFACT_DIRS
                           and not os.path.islink(
                               os.path.join(dirpath, d))]
            if os.path.relpath(dirpath, root).count(os.sep) > 3:
                dirnames[:] = []
                continue
            for filename in filenames:
                if not _TEST_NAME.match(filename):
                    continue
                full = os.path.join(dirpath, filename)
                if full in seen:
                    continue
                seen.add(full)
                try:
                    if os.path.getsize(full) > 262144:
                        continue
                    with open(full, encoding="utf-8",
                              errors="replace") as handle:
                        text = handle.read()
                except OSError:
                    continue
                reads_changed = (
                    base in text and re.search(
                        r"open\s*\(|read_text|readFile|"
                        r"read_bytes|Path\s*\(", text))
                imports_changed = re.search(
                    r"(?:^|\n)\s*(?:from|import)\s+"
                    + re.escape(stem) + r"\b"
                    r"|require\([^)]*" + re.escape(stem)
                    + r"|from\s+['\"][^'\"]*"
                    + re.escape(stem) + r"['\"]", text)
                if reads_changed and not imports_changed:
                    flagged.append(os.path.relpath(
                        full, root).replace(os.sep, "/"))
    return flagged


def apply_light_red_green(claim, results, base_dir):
    """Verify red/green for a would-be light PASS, in place.

    ``claim`` is the claim dict (checks + max_age_seconds),
    ``results`` the normalised result dicts. Runs only when
    every result passed and strength clears the light gate --
    an already-failing run gains nothing from more command
    executions. On any failure the command result flips to
    FAIL; on success the evidence is recorded on it.
    Returns True when red/green was verified.
    """
    checks = claim.get("checks") or []
    if light_shape_error(checks) is not None:
        return False
    if not results or any(r.get("status") != "pass"
                          for r in results):
        return False
    from .strength import proof_strength
    if proof_strength(claim)["score"] < LIGHT_MIN_STRENGTH:
        return False
    file_check = next(c for c in checks if c.get("type") == "file")
    command_check = next(c for c in checks
                         if c.get("type") == "command")
    command_index = next(
        i for i, r in enumerate(results)
        if r.get("type") == "command")
    min_tests = command_check["min_tests_passed"]
    evidence = {"verified": False,
                "min_tests_passed": min_tests}

    def refuse(reason):
        _fail_command(results, command_index,
                      f"light red/green: {reason}", evidence)
        return False

    green_evidence = results[command_index].get("evidence")
    problem = _green_problem(green_evidence, min_tests)
    if problem:
        return refuse(problem + "; not a green run, so no "
                      "red/green PASS -- fix the suite, or "
                      "escalate to the full route")
    evidence["green_tests"] = _counts(green_evidence)

    raw_path = file_check.get("path") or ""
    path = raw_path if os.path.isabs(raw_path) else os.path.join(
        base_dir or ".", raw_path)
    path = os.path.normpath(path)
    try:
        lst = os.lstat(path)
    except OSError:
        return refuse(
            "changed file is not a regular file; no pre-fix "
            "version can be rewound -- escalate to the full route")
    if statmod.S_ISLNK(lst.st_mode) \
            or not statmod.S_ISREG(lst.st_mode):
        return refuse(
            "changed file is a symlink or not a regular file; "
            "the red swap never follows a link -- escalate to "
            "the full route")
    if lst.st_nlink != 1:
        return refuse(
            "changed file is hardlinked (link count "
            f"{lst.st_nlink}); swapping it in place would "
            "rewrite the other name too -- break the link, "
            "or escalate to the full route")
    identity = _identity(lst)
    mode = statmod.S_IMODE(lst.st_mode)
    times = (lst.st_atime, lst.st_mtime)
    try:
        current, _st = _read_no_follow(path, identity)
    except OSError as exc:
        return refuse(
            f"changed file could not be read without following "
            f"a link ({exc}); escalate to the full route")
    evidence["file"] = os.path.basename(path)
    evidence["fixed_sha256"] = _sha256(current)

    parent = os.path.dirname(os.path.abspath(path))
    root_out = _git(parent, "rev-parse", "--show-toplevel")
    head_out = _git(parent, "rev-parse", "--verify",
                    "HEAD^{commit}")
    if root_out is None or head_out is None:
        return refuse(
            "no git base ref for the changed file, so no "
            "fail-before-fix (red) run can be verified; a "
            "recorded claim of one is a promise, not a receipt "
            "-- commit the pre-fix file first, or escalate to "
            "the full route")
    root = root_out.decode("utf-8", "replace").strip()
    head = head_out.decode("utf-8", "replace").strip()
    rel = os.path.relpath(os.path.abspath(path), root)
    if rel.startswith(".." + os.sep) or rel == "..":
        return refuse(
            "changed file is outside its git worktree; no "
            "pre-fix version can be rewound -- escalate to the "
            "full route")
    rel = rel.replace(os.sep, "/")
    if _is_test_path(rel):
        return refuse(
            "changed file is a test file in the repo; light "
            "binds to the changed code file -- escalate to "
            "the full route")
    evidence["path_in_repo"] = rel
    head_blob = _git(root, "show", f"HEAD:{rel}")
    if head_blob is None:
        return refuse(
            "changed file is not in HEAD (new/untracked), so "
            "there is no pre-fix version the regression test "
            "could have failed on; new-file work is never light "
            "-- escalate to the full route")
    if head_blob != current:
        base_ref, base_sha, base_blob = "HEAD", head, head_blob
    else:
        parent_out = _git(parent, "rev-parse", "--verify",
                          "HEAD^^{commit}")
        parent_blob = _git(root, "show", f"HEAD^:{rel}")
        if parent_out is None or parent_blob is None \
                or parent_blob == current:
            return refuse(
                "changed file is unchanged from HEAD (and HEAD "
                "did not change it), so the test never failed "
                "on pre-fix code; unchanged/never-failed tests "
                "cannot earn a LIGHT PASS -- make the fix, add "
                "a case that fails before it, or escalate to "
                "the full route")
        base_ref = "HEAD^"
        base_sha = parent_out.decode(
            "utf-8", "replace").strip()
        base_blob = parent_blob
        # A committed fix that also changed a helper is a
        # multi-file fix: only this file is rewound, so the
        # helper half would stay "fixed" during red.
        diff_out = _git(root, "diff", "--name-only", "-z",
                        "HEAD^", "HEAD")
        if diff_out is None:
            return refuse(
                "could not list the fix commit's files, so a "
                "multi-file fix cannot be ruled out -- "
                "escalate to the full route")
        committed = [p.decode("utf-8", "surrogateescape")
                     for p in diff_out.split(b"\0") if p]
        others = [p for p in committed
                  if p != rel and not _is_test_path(p)]
        if others:
            evidence["other_changed_files"] = others[:10]
            return refuse(
                "fix commit also changed "
                + ", ".join(others[:5])
                + "; only the file-checked file is rewound, "
                "so a multi-file fix is never light -- "
                "escalate to the full route")
    evidence.update({
        "base_ref": base_ref,
        "base_commit": base_sha,
        "pre_fix_sha256": _sha256(base_blob),
    })

    # Anti-hardcode: new literal dispatch keyed to the declared
    # cases is not a fix red/green can distinguish (the
    # lookup-table add). A dispatch the pre-fix file already
    # had is not this change's doing.
    dispatch = _hardcode_dispatch(current)
    if dispatch and not _hardcode_dispatch(base_blob):
        evidence["hardcode_dispatch"] = dispatch
        return refuse(
            f"changed file adds {dispatch}: hardcoded answers "
            "keyed to the declared cases pass red/green without "
            "fixing anything, and light invents no held-out "
            "inputs -- implement the behaviour, or escalate to "
            "the full route with extra/property cases")

    hardcoded = constant_return_fix(rel, current, base_blob)
    if hardcoded:
        evidence["constant_return_functions"] = hardcoded[:10]
        return refuse(
            "changed function(s) "
            + ", ".join(hardcoded[:5])
            + " ignore their inputs and return only a "
              "constant, or answer from a constant "
              "tuple-keyed lookup table keyed to the "
              "declared cases, so author-chosen cases pass "
              "a hardcoded fix; light cannot prove this "
              "-- implement the behaviour, add cases with "
              "different expected values, or escalate to the "
              "full route")

    # Workspace identity before red: any other dirty non-test
    # file is a helper/config change red would leave in place
    # (broken helper beside a trivial file-checked change).
    before = _workspace_snapshot(root, rel)
    if before is None:
        return refuse(
            "git status could not be read, so other dirty "
            "files beside the fix cannot be ruled out -- "
            "escalate to the full route")
    others = _other_dirty(before)
    if others:
        evidence["other_dirty_files"] = others[:10]
        return refuse(
            "other files are dirty beside the changed file ("
            + ", ".join(others[:5])
            + "); only the file-checked file is rewound, so "
            "a helper change would stay in place during red "
            "-- commit or stash them, or escalate to the "
            "full route")
    source_tests = _source_text_tests(root, rel)
    if source_tests:
        evidence["source_text_tests"] = source_tests[:10]
        return refuse(
            "test file(s) "
            + ", ".join(source_tests[:5])
            + " assert on the changed file's source text "
              "without importing it, so red/green proves the "
              "needle appeared, not that behaviour changed "
              "-- call the code in the cases, or escalate to "
              "the full route")
    support = _dirty_test_support(root, before)
    if support:
        evidence["dirty_test_support"] = support[:10]
        return refuse(
            "test-support file(s) dirty beside the fix ("
            + ", ".join(support[:5])
            + "); a modified conftest/helper/fixture is not "
              "rewound for red and can manufacture the green "
              "-- commit it first, or escalate to the full "
              "route where it is sha256-pinned")
    if not _snapshot_hashes(root, before):
        return refuse(
            "too many dirty code/test/config files to verify "
            "workspace identity honestly -- escalate to the "
            "full route")

    # Red run: same command check, pre-fix file in place.
    # Restored byte-for-byte (mode/times too) in finally,
    # hash-verified, never through a symlink/hardlink. The
    # red file gets a fresh mtime so bytecode caches cannot
    # serve the green module (or vice versa after restore).
    red = None
    tampered = None
    restore_error = None
    try:
        # Distinct from the fixed file's mtime by >1s: a
        # same-size swap inside one second otherwise leaves
        # timestamp-based bytecode caches (pyc stores whole
        # seconds) serving the green module during red.
        red_time = max(time.time(), times[1]) + 2.0
        _write_no_follow(path, base_blob, identity,
                         times=(red_time, red_time))
        from .checks import run_check
        red = run_check(command_check, base_dir=base_dir)
    except Exception as exc:  # inconclusive red is not red
        evidence["red_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        tampered, restore_error = _restore_fixed(
            path, current, identity, mode, times)
    if restore_error:
        return refuse(
            f"could not restore the fixed file after the red "
            f"run ({restore_error}); verify the file by hand "
            f"before trusting anything")
    evidence["restored_sha256"] = evidence["fixed_sha256"]
    evidence["mode_restored"] = True
    if tampered:
        evidence["tampered_during_red"] = tampered
        return refuse(
            tampered + "; the fix was restored without "
            "following the impostor, but a command that "
            "replaces the changed file mid-verification "
            "cannot earn a LIGHT PASS -- escalate to the "
            "full route")
    if red is None:
        return refuse(
            "red run could not execute, so fail-before-fix is "
            "unproven -- escalate to the full route")
    evidence["red_passed"] = bool(red.passed)
    evidence["red_tests"] = _counts(red.evidence)
    evidence["red_failures"] = [str(f)[:300]
                                for f in (red.failures or [])][:5]

    def workspace_problem(stage):
        after = _workspace_snapshot(root, rel)
        if after is None or not _snapshot_hashes(root, after):
            return (f"workspace identity could not be "
                    f"rechecked {stage}, so a helper file "
                    f"rewritten mid-verification cannot be "
                    f"ruled out")
        changed = _snapshot_diff(before, after)
        if changed:
            evidence["workspace_changed"] = changed[:10]
            return (f"workspace changed {stage} ("
                    + ", ".join(changed[:5])
                    + "); a command that rewrites helper/test/"
                    "config files mid-verification cannot earn "
                    "a LIGHT PASS on state it manufactured")
        return None

    problem = workspace_problem("during the red run")
    if problem:
        return refuse(problem + " -- escalate to the full route")
    evidence["workspace_rechecked"] = True

    if red.passed:
        return refuse(
            f"regression test also passes on the pre-fix file "
            f"({base_ref} {base_sha[:12]}), so it never failed "
            f"and proves nothing about the fix; add a case "
            f"that fails before the fix (extra/property inputs, "
            f"not just the happy path), or escalate to the "
            f"full route")
    problem = _red_problem(red)
    if problem:
        return refuse(
            problem + "; add a case that fails as a test on "
            "pre-fix code, or escalate to the full route")

    # Green re-run after restore: the first green may have
    # been cached or stateful, and red may have left the
    # workspace broken in a way status alone cannot see.
    try:
        from .checks import run_check
        regreen = run_check(command_check, base_dir=base_dir)
    except Exception as exc:
        evidence["regreen_error"] = f"{type(exc).__name__}: {exc}"
        return refuse(
            "post-red green re-run could not execute, so the "
            "restored fix is unproven -- escalate to the "
            "full route")
    evidence["regreen_tests"] = _counts(regreen.evidence)
    evidence["regreen_passed"] = bool(regreen.passed)
    problem = workspace_problem("during the green re-run")
    if problem:
        return refuse(problem + " -- escalate to the full route")
    if not regreen.passed:
        evidence["regreen_failures"] = [
            str(f)[:300] for f in (regreen.failures or [])][:5]
        return refuse(
            "post-red green re-run FAILs with the fix restored, "
            "so the first green was stateful/flaky or red left "
            "the workspace broken -- fix that, or escalate to "
            "the full route")
    problem = _green_problem(regreen.evidence, min_tests)
    if problem:
        return refuse(
            "post-red green re-run: " + problem
            + " -- escalate to the full route")

    evidence["verified"] = True
    evidence["green_passed"] = True
    result = results[command_index]
    ev = result.get("evidence")
    if not isinstance(ev, dict):
        ev = {}
    ev["light_red_green"] = evidence
    result["evidence"] = ev
    return True
