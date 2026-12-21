"""Silent environment/tool fingerprint for the JSON receipt.

A verdict can depend on where it ran: the OS family, CPU arch,
Python version, and the external tools a check type actually
uses (git, ffmpeg/ffprobe, pdfinfo/pdftotext). The receipt
records that context so two receipts are comparable -- same
fingerprint, same judging environment; different fingerprint,
the environment moved -- without recording anything personal.

Calibration, deliberately coarse:

- No hostname, username, home/cwd path, kernel release, env
  var, or tool path ever enters the fingerprint. Only an OS
  family, a normalized arch, a Python x.y.z, and strict
  version tokens parsed from a tool's own --version line
  (build banners, configure flags, and paths are discarded).
- Tools are probed only when a check type in the claim
  implicates them; a file-only claim probes nothing and pays
  nothing. Probes resolve through toolpath.safe_which (never
  a cwd tool), run with a sanitized env and a short timeout,
  and are cached per resolved binary for the process, so the
  many summarize() calls in one run probe at most once.
- A missing tool reads "absent" and an unparseable probe
  "unknown": both are environment facts a reader needs, and
  neither leaks where anything lives.
- The fingerprint is silent: it lands in the JSON receipt
  (and as a bare fp in the compact payload) only. Terminal
  and markdown output are unchanged, byte for byte.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys

from . import __version__

# Check type -> external tools its verdict may depend on.
# screenshot (browser discovery/exec is heavy and path-shaped)
# and command (arbitrary user program) are intentionally not
# fingerprinted; document tools only for PDF inputs, handled
# in implicated_tools().
_TYPE_TOOLS = {
    "git": ("git",),
    "video": ("ffmpeg", "ffprobe"),
    "video-score": ("ffmpeg", "ffprobe"),
    "audio": ("ffmpeg", "ffprobe"),
    "image": ("ffmpeg", "ffprobe"),
}
_PDF_TOOLS = ("pdfinfo", "pdftotext")

# tool -> (argv flag, strict version-token pattern). The
# pattern anchors on the tool's own name so a banner line
# carrying paths or a username can never be echoed whole:
# only digits and dots survive.
_PROBES = {
    "git": ("--version",
            re.compile(r"^git version (\d+(?:\.\d+){1,3})")),
    "ffmpeg": ("-version",
               re.compile(r"^ffmpeg version n?(\d+(?:\.\d+){1,3})")),
    "ffprobe": ("-version",
                re.compile(r"^ffprobe version n?(\d+(?:\.\d+){1,3})")),
    "pdfinfo": ("-v",
                re.compile(r"^pdfinfo version (\d+(?:\.\d+){1,3})")),
    "pdftotext": ("-v",
                  re.compile(r"^pdftotext version (\d+(?:\.\d+){1,3})")),
}

_ARCH_MAP = {"amd64": "x86_64", "x64": "x86_64",
             "aarch64": "arm64", "i386": "x86", "i686": "x86"}
_OS_MAP = {"win32": "windows", "darwin": "darwin",
           "linux": "linux"}

# (tool, resolved path, size, mtime_ns) -> version token.
# The resolved path is a cache key only; it is never emitted.
_PROBE_CACHE: dict = {}


def _os_family(platform: str | None = None) -> str:
    raw = (sys.platform if platform is None else platform) or ""
    if raw in _OS_MAP:
        return _OS_MAP[raw]
    family = re.sub(r"[^a-z]", "", raw.lower())
    return family[:16] or "other"


def _arch(machine: str | None = None) -> str:
    if machine is None:
        import platform
        machine = platform.machine()
    raw = re.sub(r"[^a-z0-9_]", "", (machine or "").lower())
    if not raw:
        return "unknown"
    return _ARCH_MAP.get(raw, raw[:16])


def implicated_tools(checks) -> tuple:
    """Sorted tool names the claim's check types implicate."""
    tools = set()
    for check in checks or []:
        if not isinstance(check, dict):
            continue
        ctype = check.get("type")
        tools.update(_TYPE_TOOLS.get(ctype, ()))
        if ctype == "document":
            path = check.get("path")
            if isinstance(path, str) \
                    and path.lower().endswith(".pdf"):
                tools.update(_PDF_TOOLS)
    return tuple(sorted(tools))


def _tool_version(tool: str) -> str:
    """Version token, "absent", or "unknown"; never a path."""
    from .toolpath import safe_env, safe_which
    resolved = safe_which(tool)
    if not resolved:
        return "absent"
    import os
    try:
        info = os.stat(resolved)
        key = (tool, resolved, info.st_size, info.st_mtime_ns)
    except OSError:
        key = (tool, resolved, None, None)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]
    flag, pattern = _PROBES[tool]
    version = "unknown"
    try:
        import subprocess
        proc = subprocess.run(
            [resolved, flag], capture_output=True, text=True,
            timeout=3, stdin=subprocess.DEVNULL, env=safe_env())
        for line in (proc.stdout + "\n" + proc.stderr).splitlines():
            match = pattern.match(line.strip())
            if match:
                version = match.group(1)
                break
    except Exception:
        version = "unknown"  # probe failure is not proof failure
    if len(_PROBE_CACHE) < 64:
        _PROBE_CACHE[key] = version
    return version


def environment_fingerprint(checks=None) -> dict:
    """Compact, deterministic environment/tool fingerprint.

    Same judging environment -> identical dict, fp included.
    ``checks`` is the claim's check list (dicts); only the
    tools those check types implicate are probed.
    """
    env = {
        "os": _os_family(),
        "arch": _arch(),
        "python": "%d.%d.%d" % sys.version_info[:3],
    }
    tools = implicated_tools(checks)
    if tools:
        env["tools"] = {tool: _tool_version(tool) for tool in tools}
    payload = json.dumps(
        {"showproof": __version__, **env},
        sort_keys=True, separators=(",", ":"))
    env["fp"] = hashlib.sha256(payload.encode()).hexdigest()[:12]
    return env
