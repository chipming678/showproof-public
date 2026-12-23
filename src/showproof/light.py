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
and showproof invents no held-out inputs. The scan is
syntactic (Python AST, plus a narrow literal-table pattern
for other languages): a formula fitted to the cases, or a
table built by computation, still passes.

Honest limits (docs/light-mode.md): red/green proves the
declared tests detect the pre-fix code, not that they cover
the input space -- three weak cases chosen to pass a broken
implementation still pass, extra cases are author-declared
(not hidden inputs showproof invents), and only the one
file-checked file is rewound, so a fix spread over other
files is not red-tested as a whole. A test that asserts on
the changed file's *source text* instead of its behaviour
also fails red and passes green while the behaviour stays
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
