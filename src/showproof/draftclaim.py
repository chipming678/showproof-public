"""Draft a claim from the git diff, deterministically.

Proof cheaper than doubt: the agent should not spend tokens composing
a claim from scratch when the diff already says what changed. This
module reads git status/diff (no LLM, no network) and drafts checks
for the changed files. The draft is deliberately NOT passable as-is:
the task carries a REPLACE_ME placeholder and the test-command check
asserts a REPLACE_ME output needle, so the agent must review, state
the real task, and set real bounds before any PASS is possible.
Strength scoring applies to the filled claim exactly as usual.
"""
from __future__ import annotations

import os
import subprocess

from .toolpath import safe_env, safe_which, sticky_python_name

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp",
               ".tif", ".tiff", ".avif"}
_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_DOC_EXTS = {".md", ".rst", ".txt", ".adoc"}
_TEST_HINTS = ("test_", "_test.", ".test.", ".spec.", "/tests/",
               "/test/", "__tests__")


class DraftClaimError(Exception):
    pass


def _git(repo, *args):
    # Resolved path + sanitized env, same rule as every other tool
    # spawn: a bare "git" re-searches PATH in execvp where an empty
    # entry means cwd, so a planted ./git in an untrusted checkout
    # would run. Ambient GIT_* vars are scrubbed so a hook/CI
    # environment cannot redirect the draft at another repo, and
    # repo config cannot turn status into code execution via
    # fsmonitor/hooks or a transport fetch via promisor remotes.
    git = safe_which("git")
    if not git:
        raise DraftClaimError("git is not installed; cannot draft "
                              "a claim from the diff")
    env = safe_env({k: v for k, v in os.environ.items()
                    if not k.startswith("GIT_")})
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env["GIT_ALLOW_PROTOCOL"] = ""
    overrides = ["-c", "core.fsmonitor=false",
                 "-c", "core.hooksPath=/dev/null",
                 "-c", "core.pager=cat",
                 "-c", "protocol.allow=never",
                 "-c", "credential.helper="]
    try:
        proc = subprocess.run(
            [git, *overrides, "-C", repo, *args], capture_output=True,
            text=True, timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DraftClaimError(f"git failed: {exc}") from exc
    if proc.returncode != 0:
        raise DraftClaimError(
            f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def changed_files(repo=".", base=None):
    """[(status, path)] for staged+unstaged+untracked, plus base diff."""
    _git(repo, "rev-parse", "--git-dir")
    seen = {}
    if base:
        out = _git(repo, "diff", "--name-status", f"{base}...HEAD")
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                seen[parts[-1]] = parts[0][:1]
    out = _git(repo, "status", "--porcelain=v1",
               "--untracked-files=all")
    for line in out.splitlines():
        if len(line) < 4:
            continue
        status, path = line[:2], line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        path = path.strip().strip('"')
        code = "D" if "D" in status else (
            "A" if status == "??" or "A" in status else "M")
        seen[path] = code
    return sorted(seen.items(), key=lambda kv: kv[1])


def _is_test(path):
    low = "/" + path.lower()
    return any(h in low for h in _TEST_HINTS)


def _detect_runner(repo, test_paths):
    """(command, expect_runner) suggestion from repo shape, or None."""
    names = set(os.listdir(repo)) if os.path.isdir(repo) else set()
    py_tests = [p for p in test_paths if p.endswith(".py")]
    if py_tests and ("pyproject.toml" in names or "pytest.ini" in names
                     or "setup.cfg" in names or "tests" in names):
        # Double quotes quote in cmd, PowerShell and POSIX sh
        # alike; a spaced test path unquoted split into two
        # arguments and pytest collected neither.
        target = " ".join(
            f'"{path}"' if any(c in path for c in ' \t"')
            else path for path in sorted(py_tests)[:5])
        # Sticky Python head: python on Windows (python3 there
        # is often a Microsoft Store stub), python3 on POSIX.
        return (f"{sticky_python_name()} -m pytest {target} -q",
                "pytest")
    js_tests = [p for p in test_paths
                if p.endswith((".js", ".ts", ".jsx", ".tsx"))]
    if js_tests and "package.json" in names:
        return ("npm test", "npm")
    if any(p.endswith(".go") for p in test_paths) and "go.mod" in names:
        return ("go test ./...", "go")
    if any(p.endswith(".rs") for p in test_paths) \
            and "Cargo.toml" in names:
        return ("cargo test", "cargo")
    return None


def draft_claim(repo=".", base=None, task=None):
    """Claim dict drafted from the diff. Raises on non-repo/empty."""
    changes = changed_files(repo, base=base)
    if not changes:
        raise DraftClaimError(
            "no changes found (clean tree"
            + (f", no diff vs {base}" if base else "")
            + "); nothing to draft a claim from")
    checks = []
    test_paths = []
    for path, code in changes:
        if code == "D":
            checks.append({
                "type": "file",
                "name": f"deleted file stays deleted: {path}",
                "path": path, "exists": False})
            continue
        ext = os.path.splitext(path)[1].lower()
        if _is_test(path):
            test_paths.append(path)
        if ext in _IMAGE_EXTS:
            checks.append({
                "type": "image",
                "name": f"changed image real, not blank: {path} "
                        f"(set min_width/min_height)",
                "path": path, "min_width": 1, "min_height": 1,
                "not_blank": True})
        elif ext in _VIDEO_EXTS:
            checks.append({
                "type": "video",
                "name": f"changed video real, moving: {path} "
                        f"(set duration/resolution bounds)",
                "path": path, "min_duration": 1,
                "not_static": True})
        elif ext in _DOC_EXTS:
            checks.append({
                "type": "text",
                "name": f"changed doc carries the claimed text: {path}",
                "path": path,
                "contains": "REPLACE_ME_CLAIMED_DOC_TEXT"})
        else:
            checks.append({
                "type": "file",
                "name": f"changed file not stub: {path} (raise min_bytes, "
                        f"add distinctive needle)",
                "path": path, "min_bytes": 1})
    detected = _detect_runner(repo, test_paths)
    if detected:
        command, runner = detected
        checks.append({
            "type": "command",
            "name": "tests pass, really ran (set min_tests_passed "
                    "to real count)",
            "command": command,
            "expect_runner": runner,
            "stdout_contains": "REPLACE_ME_TEST_SUMMARY_NEEDLE",
            "min_tests_passed": 1, "max_tests_skipped": 0,
            "timeout": 600})
    else:
        checks.append({
            "type": "command",
            "name": "real test/build command, with test-count bounds",
            "command": "REPLACE_ME_TEST_COMMAND",
            "stdout_contains": "REPLACE_ME_EXPECTED_OUTPUT",
            "timeout": 600})
    return {
        "task": task or "REPLACE_ME: what this change does "
                        "(draft from diff; review checks)",
        # No literal placeholder token in the claim text itself:
        # lint/strength scan the whole claim, so naming the
        # token here capped an honestly filled draft weak
        # forever (same trap as a placeholder not_contains).
        "claim": "DRAFT from git diff: changed files real, tests pass. "
                 "Fill placeholders, set bounds, delete inapplicable checks.",
        "max_age_seconds": 3600,
        "checks": checks,
    }
