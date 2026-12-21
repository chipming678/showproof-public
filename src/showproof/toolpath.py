"""Safe PATH handling for every external tool showproof runs.

The trap: an empty entry in PATH (``:/usr/bin``, ``/usr/bin:``,
``::``, or PATH="" itself) means "current directory" to
``shutil.which``, to POSIX ``execvp``, and to ``/bin/sh``. A stray
``./ffmpeg`` / ``./git`` / ``./chromium`` in an untrusted checkout
would then be found — and executed — just because the user ran
showproof there, and a fake tool can print whatever evidence the
claim needs. Doctor learned this first; this module is that lesson
applied everywhere:

- ``safe_which`` is the only tool lookup: empty PATH entries are
  skipped, so a tool is resolved from a real PATH directory or not
  at all. An explicitly written relative entry (``./bin``, ``.``)
  is the user's own PATH config and is honoured, as the shell
  would. An unset PATH keeps the platform default search path,
  minus any "." in it (Windows' defpath names the cwd; that is a
  platform default, not user config). An explicitly empty PATH
  finds nothing.
- ``sanitized_path`` / ``safe_env`` strip empty entries from the
  PATH handed to child processes, so a child that re-resolves
  tools itself (git helpers, a command check's shell, the slopgone
  CLI, Chromium's helpers) cannot fall into the same trap through
  the environment even when argv[0] was already resolved safely.
  A PATH with no real entries becomes the platform default, never
  "" — an empty PATH string is itself a cwd lookup to execvp/sh.

Internal tools (ffmpeg, ffprobe, git, chromium, pdftotext, ...)
are always resolved through ``safe_which`` and executed by the
resolved path, never by bare name: a bare name in subprocess argv
re-runs the PATH search inside execvp, empty entries included,
whatever a prior which() check concluded.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import threading

__all__ = ["safe_which", "sanitized_path", "safe_env",
           "sticky_python_name", "apply_sticky_python"]

_UNSET = object()

# Positive-hit cache: (name, effective PATH) -> resolved path.
# Every video/audio/image check re-resolved ffmpeg/ffprobe/git
# with a stat/access per PATH entry, dozens of times per claim
# (and per watch iteration). Only hits are cached -- a tool
# installed mid-process (watch mode) is still picked up -- and a
# hit is revalidated with one os.access, so a tool removed or
# made non-executable mid-process falls back to a fresh scan
# instead of handing callers a dead path. A different tool
# shadowing the same name earlier in an unchanged PATH is the
# one change not seen until the cached path stops validating;
# PATH itself is part of the key.
_WHICH_CACHE: dict = {}
_WHICH_LOCK = threading.Lock()


def _default_entries() -> list:
    """Platform default search dirs, cwd entries removed."""
    entries = [entry for entry in os.defpath.split(os.pathsep)
               if entry and entry != "."]
    if entries:
        return entries
    if os.name == "nt":
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        return [os.path.join(system_root, "System32")]
    return ["/usr/bin", "/bin"]


def sanitized_path(value: str | None = None) -> str:
    """PATH string with empty (cwd) entries removed.

    ``None`` (unset) and a value with no real entries at all both
    become the platform default: handing a child PATH="" would
    reintroduce the cwd trap, since execvp and sh treat an empty
    PATH as "current directory". Explicit relative entries are
    kept — they are config someone wrote, not an accident of
    splitting.
    """
    if value is None:
        return os.pathsep.join(_default_entries())
    entries = [entry for entry in str(value).split(os.pathsep) if entry]
    if not entries:
        return os.pathsep.join(_default_entries())
    return os.pathsep.join(entries)


def _path_key(env: dict) -> str:
    if "PATH" in env or os.name != "nt":
        return "PATH"
    # Windows env names are case-insensitive and the inherited key
    # is usually "Path"; setting both would hand CreateProcess a
    # duplicate. Reuse the existing spelling.
    for key in env:
        if str(key).upper() == "PATH":
            return key
    return "PATH"


def safe_env(env: dict | None = None) -> dict:
    """Copy of ``env`` (default: os.environ) with a sanitized PATH.

    On Windows env names are case-insensitive: a claim-set
    ``Path`` beside the inherited ``PATH`` is one variable to
    CreateProcess, so leaving both handed the child a duplicate
    env block whose unsanitized twin (empty entries = cwd) could
    win. Collapse every PATH spelling to the inherited one."""
    result = dict(os.environ if env is None else env)
    key = _path_key(result)
    if os.name == "nt":
        for other in [k for k in result
                      if k != key and str(k).upper() == "PATH"]:
            del result[other]
    result[key] = sanitized_path(result.get(key))
    return result


def safe_which(name: str, path=_UNSET) -> str | None:
    """shutil.which without the empty-PATH-entry trap.

    ``path`` defaults to the inherited PATH; pass a string to
    search that PATH instead, or None for the platform default.
    A ``name`` containing a directory separator is an explicit
    path, not a PATH lookup, and is checked as written.
    """
    if os.path.dirname(name) or (os.altsep and os.altsep in name):
        return shutil.which(name)
    if path is _UNSET:
        path = os.environ.get("PATH")
    cache_key = (name, path)
    with _WHICH_LOCK:
        cached = _WHICH_CACHE.get(cache_key)
    if cached is not None:
        if os.access(cached, os.X_OK) and not os.path.isdir(cached):
            return cached
        with _WHICH_LOCK:
            _WHICH_CACHE.pop(cache_key, None)
    if path is None:
        entries = _default_entries()
    else:
        entries = [entry for entry in str(path).split(os.pathsep)
                   if entry]
    for entry in entries:
        found = shutil.which(name, path=entry)
        if found:
            with _WHICH_LOCK:
                if len(_WHICH_CACHE) > 256:
                    _WHICH_CACHE.clear()
                _WHICH_CACHE[cache_key] = found
            return found
    return None


def sticky_python_name(executable=None, os_name=None) -> str:
    """Bare Python command name for a generated claim on this OS.

    Derived from the interpreter running showproof
    (``sys.executable``) but normalised to the one bare name that
    is safe to write into a shareable claim:

    - Windows: ``python`` -- never ``python3`` (often a Microsoft
      Store stub there) and never ``python.exe``/an absolute
      ``C:\\...\\python.exe`` (backslash escapes in JSON, home-path
      leak, and strength/provenance only recognise the bare
      ``python``/``python3`` program names).
    - POSIX: ``python3`` -- a venv's bare ``python`` may not exist
      in the fresh shell a command check runs in (Debian has no
      ``python``), while an activated venv provides ``python3``
      too. ``python3.12`` likewise normalises to ``python3``.
    - ``pythonw`` (no console: stdout/stderr vanish), ``python2``,
      PyPy/embedded/renamed interpreters: the platform name above.
      showproof itself needs Python 3.10+, so the running
      interpreter proves a Python 3 exists; only its spelling in
      a generated claim is at stake.

    The absolute ``sys.executable`` is deliberately not embedded:
    claims get shared and re-run on other machines, where that
    path is wrong and leaks the author's home directory.
    """
    nt = (os.name if os_name is None else os_name) == "nt"
    canonical = "python" if nt else "python3"
    exe = sys.executable if executable is None else executable
    base = re.split(r"[\\/]", str(exe or ""))[-1].lower()
    base = re.sub(r"\.(exe|bat|cmd)$", "", base)
    if not re.fullmatch(r"python3(?:\.\d+)?", base) \
            and base != "python":
        # pythonw*, python2*, pypy*, embedded app, empty: no safe
        # derived spelling, use the platform's canonical name.
        return canonical
    return canonical


def apply_sticky_python(claim, name=None):
    """Rewrite generated ``python3`` command heads to sticky form.

    Templates/scaffold spell their recount/test commands with the
    POSIX ``python3`` head; on Windows that is the Store stub, so
    every generated claim passes through here before it is
    written. Only a command's leading token is rewritten (string
    form ``"python3 -m ..."``, list form ``["python3", ...]``):
    ``python3`` inside a ``-c`` script or a needle is content,
    not an invocation, and stays verbatim. Mutates and returns
    ``claim`` -- pass a copy if the source must stay pristine.
    """
    sticky = name or sticky_python_name()
    if sticky == "python3":
        return claim
    for check in claim.get("checks", []) \
            if isinstance(claim, dict) else []:
        if not isinstance(check, dict):
            continue
        command = check.get("command")
        if isinstance(command, str):
            # Leading space / versioned head spellings are the
            # same Store-stub trap: " python3.12 -m pytest".
            match = re.match(
                r"(\s*)python3(?:\.\d+)?(?=\s|$)", command)
            if match:
                check["command"] = (match.group(1) + sticky
                                    + command[match.end():])
        elif isinstance(command, list) and command \
                and isinstance(command[0], str) \
                and re.fullmatch(r"python3(?:\.\d+)?",
                                 command[0]):
            check["command"] = [sticky, *command[1:]]
    return claim
