"""`showproof doctor`: is this machine ready to verify claims?

Core = Python 3.10+ (showproof itself is stdlib-only). Everything else
unlocks check types and is reported, not required:

- ffmpeg / ffprobe: video + audio checks, blank-image detection
- chromium:         screenshot checks with a `url` (file screenshots
                    never need a browser)
- slopgone:         `video-score` checks and `showproof fix` video repairs;
                    a vendored engine is built in, a real slopgone
                    install is optional and preferred when present
- git:              `git` checks
- pdftotext/pdfinfo: PDF `document` checks (Poppler). Without them a
                    minimal parser still reads many PDFs, but a broken
                    pdftotext is worse than none — its rejection of a
                    PDF is final — so both are probed, not assumed.

A tool counts as ready only when its probe actually proves it: the
binary must run, exit 0, and print a banner naming that tool
immediately followed by a version number (`ffmpeg version 6.1.1`,
not `ffmpeg: error loading libavcodec.so.60`). A stub/shim/wrong
binary earlier in PATH that
exits nonzero, prints nothing, prints another tool's banner, hangs,
floods output, or cannot be executed at all is reported as broken,
not "found" — doctor saying ready when the first real check would
fail is exactly the lie showproof exists to catch.

A banner alone is not capability: an old or minimal ffmpeg prints a
perfect banner and then fails every audio check for lack of
loudnorm/afftfilt. So ffmpeg is probed with `-filters` and ffprobe
with `-demuxers` (same single spawn, banner on stderr) and the
filters/demuxers the checks actually use must be listed. The
ffmpeg row also probes `-encoders`: `showproof fix` re-encodes
video with libx264, audio with aac, and burns captions with
the ass filter; audio-only repairs name libopus/libvorbis for
.ogg/.opus sources and flac for .flac, and an .mp3 repair
relies on ffmpeg's default mp3 encoder (libmp3lame, or
libshine) — none of which a check needs. An LGPL ffmpeg
(no libx264), a build without libass, or one without those
external-lib audio encoders passes every check and then fails
fix, so those gaps are named in the row's detail as fix limits
(the row stays ok: the checks it gates do work).
Tools with
no cheap capability probe (chromium, git, Poppler, a slopgone CLI)
are labelled "version probe only" in their detail instead of
implying more proof than was gathered. The vendored slopgone
engine is verified by importing it, not asserted. Probes run with
credential-named environment variables scrubbed (SHOWPROOF_CHAIN_KEY
included): doctor executes suspect PATH binaries, and no signing
key or API token must ride along into them. A banner that echoes
such a value back is scrubbed from the report too, so doctor
output can be pasted into an issue — scrubbed before any
truncation or repr, since cutting a banner at 100 chars (or
repr-escaping its backslashes) first would leave a recognisable
secret prefix the whole-value scrub can no longer match. The rest of the environment
stays: legitimate tools may need HOME / LD_LIBRARY_PATH /
fontconfig to run at all, and a version probe needs no credential.

The python row also probes the optional stdlib extension modules
the engine relies on: sqlite3/zlib are imported at engine startup,
so a Python built without them cannot run any check and the core
row is broken, not ready; ssl (https url checks) and bz2/lzma
(.tar.bz2/.tar.xz archive checks) are named as python limits, and
`doctor --claim` blocks a claim that needs a missing one instead
of reading ready and FAILing at run time.

Limits, stated plainly: doctor does not write anything, so it does
not prove the temp directory or disk is writable; it does not
report PyYAML (not a runtime dependency — the YAML claim subset is
built in); only Chromium has an env override
(SHOWPROOF_CHROMIUM/CHROME_PATH), other tools come from PATH; and
a version-probe row carries no minimum version beyond a parseable
banner, because the checks degrade gracefully on old git/Poppler
and an ancient Chromium is labelled "version probe only", not
proven able to capture.

Exit 0 when core is ok; `--strict` also fails on any missing or
broken tool.

`doctor --claim PATH` is a preflight for one claim: it loads and
validates the claim (includes merged), works out which of the
tools above that claim's checks actually need, and reports only
those. A tool is *required* when a check cannot PASS without it,
*degraded* when a fallback exists but proves less (a PDF without
pdftotext falls back to the minimal parser; a present-but-broken
pdftotext still blocks, because its rejection of a PDF is final).
Irrelevant missing tools neither print nor fail the preflight, so
a file-only claim on a box without Chromium reads ready instead
of sending the agent to install a browser it does not need — and
a video claim on a box without ffmpeg reads not-ready before the
check FAILs for a reason that looks like the work is not done.
Preflight runs no check, executes no claim command, fetches no
URL, probes no claim-supplied `chromium_path`, and writes no
history: command checks and a claim-supplied browser are named
as not probed, never as verified. Exit 0 when core and every
required tool are ok (degraded-missing still exits 0, named);
`--strict` with `--claim` also fails on a degraded tool, still
ignoring irrelevant ones. A claim that does not load exits 2.
"""
from __future__ import annotations

import importlib.util
import os
import re
import signal
import subprocess
import sys
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from types import SimpleNamespace

from .toolpath import safe_env, safe_which  # noqa: F401  (re-export)

MIN_PYTHON = (3, 10)

# A version banner is a few hundred bytes. Anything past this is a
# broken or hostile binary flooding the pipe; cap the read so doctor
# cannot be memory-blown by `yes` wearing an ffmpeg costume.
_MAX_PROBE_OUTPUT = 64 * 1024
_PROBE_TIMEOUT = 10

# Capability the checks actually exercise. An ffmpeg without these
# measurement filters (pre-4.4, or a minimal --disable-filters
# build) banners fine and then fails audio/video analysis; an
# ffprobe without the common container demuxers cannot read the
# files video/audio checks judge. Listed by `-filters` /
# `-demuxers` in the same spawn that prints the banner.
_REQUIRED_FFMPEG_FILTERS = (
    "loudnorm", "afftfilt", "astats", "volumedetect", "silencedetect",
    "blackdetect", "freezedetect", "signalstats", "scdet")
_REQUIRED_FFPROBE_DEMUXERS = ("mov", "matroska", "mp3", "wav", "image2")
# Encoders/filter `showproof fix` cannot work without, probed for
# the ffmpeg row's detail only: no check needs them, so lacking
# one is a named fix limit, not a broken row. libx264 is absent
# from LGPL builds (no --enable-gpl) and ass from builds without
# libass; both are common enough that "all tools ready" followed
# by a fix dying on `Unknown encoder 'libx264'` is a real trap.
# The audio-only repair path names its encoders just as
# explicitly (fix._fix_audio_only): libopus/libvorbis preserve an
# .ogg/.opus source codec, flac writes .flac, and .mp3 sets no
# codec so ffmpeg's default mp3 encoder must exist — there is no
# native mp3 encoder, only libmp3lame (or libshine, which
# auto-selection also accepts). Native opus/vorbis encoders do
# not satisfy the explicit libopus/libvorbis names.
_FIX_FFMPEG_ENCODERS = ("libx264", "aac", "libopus", "libvorbis",
                        "libmp3lame", "flac")
_FIX_ENCODER_PURPOSE = {
    "libx264": "video",
    "aac": "audio",
    "libopus": "opus audio (.ogg/.opus)",
    "libvorbis": "vorbis audio (.ogg)",
    "libmp3lame": "mp3 audio",
    "flac": "flac audio",
}
_FIX_FFMPEG_FILTERS = ("ass",)

# Optional stdlib extension modules (a from-source Python built
# without the dev libraries simply lacks them). sqlite3/zlib are
# imported at checks.py top level: without either, the engine
# cannot even import and every check dies with a traceback, so
# they are core. ssl/bz2/lzma gate single check shapes (https
# url, .tar.bz2/.tar.xz archive): named python limits, and a
# claim needing one blocks in preflight.
_CORE_STDLIB = ("sqlite3", "zlib")
_FEATURE_STDLIB = {
    "ssl": "https url checks will fail",
    "bz2": ".tar.bz2 archive checks will fail",
    "lzma": ".tar.xz archive checks will fail",
}


@dataclass
class ToolStatus:
    name: str
    ok: bool
    core: bool
    detail: str
    hint: str = ""
    path: str | None = None
    missing_stdlib: tuple = ()

    def to_dict(self) -> dict:
        return {"name": _scrub_secrets(self.name), "ok": self.ok,
                "core": self.core,
                "detail": _scrub_secrets(self.detail),
                "hint": _scrub_secrets(self.hint) or None,
                "path": _scrub_secrets(self.path) if self.path else None}


# Credential-named env vars: word-part matching, not substring, so
# "author"/"monkey" are not credentials and "API_KEY"/"apiKey" are.
# Mirrors strength._is_sensitive_key; duplicated in miniature
# because doctor is on the light-import path and a version probe
# needs none of these either way.
_SENSITIVE_ENV_WORDS = frozenset({
    "token", "secret", "password", "passwd", "pwd", "pass",
    "passcode", "passphrase", "auth", "authorization", "credential",
    "credentials", "session", "cookie", "signature", "private",
    "otp", "pin", "cvv", "ssn",
    "key", "jwt", "bearer", "apikey", "privatekey", "accesskey"})
_SENSITIVE_ENV_JOINED = ("apikey", "privatekey", "accesskey",
                         "chainkey", "authtoken", "accesstoken",
                         "refreshtoken", "clientsecret")


def _is_sensitive_env_name(name) -> bool:
    # Cached by name (names are not secrets): every scrub used to
    # re-split every environment name, and doctor scrubs per
    # banner line, so this regex ran thousands of times per run.
    return _is_sensitive_env_name_cached(str(name))


@lru_cache(maxsize=1024)
def _is_sensitive_env_name_cached(name: str) -> bool:
    # Exact PWD/OLDPWD are shell directory variables, not passwords
    # (mirrors strength._is_sensitive_key): scrubbing PWD's value
    # mangled every cwd-prefixed path in doctor/receipt output.
    if name in ("PWD", "OLDPWD"):
        return False
    parts = [p.lower() for p in re.findall(
        r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+", name)]
    for part in parts:
        if part in _SENSITIVE_ENV_WORDS or (
                part.endswith("s")
                and part[:-1] in _SENSITIVE_ENV_WORDS):
            return True
    for first, second in zip(parts, parts[1:]):
        if first == "pass" and second in ("word", "code", "phrase"):
            return True
    joined = "".join(parts)
    return any(part in joined for part in _SENSITIVE_ENV_JOINED)


def _secret_values() -> list:
    """Credential-named env values (length >= 8, like the receipt
    scrub) that doctor output must never echo back: a suspect
    binary can print its inherited environment into its banner,
    and doctor output gets pasted into issues."""
    values = set()
    environb = getattr(os, "environb", None)
    if environb is not None:
        # Iterating os.environ decodes every name and value;
        # doctor re-collects per scrub, so decode only the
        # credential-named entries (surrogateescape, exactly as
        # os.environ itself decodes).
        items = ((name.decode("utf-8", "surrogateescape"), value)
                 for name, value in environb.items())
    else:
        items = ((name, value) for name, value in os.environ.items())
    for name, raw_value in items:
        if not _is_sensitive_env_name(name):
            continue
        value = raw_value.decode("utf-8", "surrogateescape") \
            if isinstance(raw_value, bytes) else raw_value
        if len(value) >= 8:
            values.add(value)
            parts = value.split(None, 1)
            if len(parts) == 2 and len(parts[1]) >= 8:
                values.add(parts[1])
    return sorted(values, key=len, reverse=True)


def _scrub_secrets(text):
    if not text:
        return text
    # Labelled/shaped secrets too, not only env values: a suspect
    # binary's banner printing api_key=... or a bare sk-... token
    # it read from a config file is not in doctor's environment,
    # so the known-value scrub alone let it into the report.
    try:
        from .strength import redact_secrets
        text = redact_secrets(text)
    except Exception:
        pass
    values = _secret_values()
    if not values:
        return text
    # Every recognisable form (base64/hex/partial/repr-escaped),
    # not just the whole value: a banner printing an encoded or
    # sliced env secret carried it past the exact replace. The
    # strength import is local and only paid when a credential
    # env var is actually present.
    try:
        return _env_secret_scrubber(tuple(values))(text)
    except Exception:
        for value in values:
            if value in text:
                text = text.replace(value, "***")
        return text


# One-entry scrubber cache, keyed by the env values themselves.
# Doctor scrubs per banner line (hundreds of lines across the
# parallel probes) and rebuilding the scrubber's forms/grams per
# line dominated doctor's runtime whenever a credential env var
# was present (~4ms a line). These are the process's own env
# values, already resident in os.environ -- not claim secrets --
# and the entry is replaced as soon as the values change, so a
# rotated/removed credential stops scrubbing (and being held) on
# the next call. Probes run on threads: build under the lock,
# apply outside it (the scrubber only reads its tables).
_scrubber_cache: tuple = (None, None)
_scrubber_lock = threading.Lock()


def _env_secret_scrubber(values: tuple):
    global _scrubber_cache
    cached_values, scrubber = _scrubber_cache
    if cached_values == values and scrubber is not None:
        return scrubber
    from .strength import make_secret_scrubber
    with _scrubber_lock:
        cached_values, scrubber = _scrubber_cache
        if cached_values == values and scrubber is not None:
            return scrubber
        scrubber = make_secret_scrubber(values)
        _scrubber_cache = (values, scrubber)
        return scrubber


# ANSI escape sequences: CSI (colour/cursor), OSC (hyperlinks,
# titles), and single-character escapes. Stripped whole, not just
# the ESC byte: a colourised banner ("<ESC>[32mgit version ...")
# is a real banner, and leaving "[32m" glued to the tool name
# reported a working tool broken. Stripping also keeps a fake
# banner from clearing the screen or forging an `[ok]` line.
_ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-Z\\-_]")


def _clean(text) -> str:
    """One display-safe line: ANSI escapes are stripped, other
    control/bidi/format characters become spaces, whitespace
    collapses."""
    out = []
    for ch in _ANSI_RE.sub("", str(text)):
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs"):
            out.append(" ")
        else:
            out.append(ch)
    return " ".join("".join(out).split())


def _safe_line(text, limit=None) -> str:
    """Display-safe line with credential values scrubbed BEFORE
    truncation. Scrubbing only the finished report missed every
    cut made earlier: a banner truncated at 100 chars kept a
    secret prefix, and repr() doubled a secret's backslashes
    past the whole-value match. Scrub the raw text (exact value,
    backslashes and tabs intact), clean it, scrub again (the
    whitespace-collapsed form), then cut."""
    cleaned = _scrub_secrets(_clean(_scrub_secrets(str(text))))
    return cleaned[:limit] if limit is not None else cleaned


class _ProbeOverflow(Exception):
    """Version probe produced more output than a banner ever should."""


def _kill_tree(proc) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def _run_bounded(cmd, timeout=_PROBE_TIMEOUT, **_kw):
    """subprocess.run(capture_output) with a hard output cap.

    Reads both pipes concurrently, storing at most _MAX_PROBE_OUTPUT
    bytes each; a flooding tool is killed instead of buffered into
    memory. stdin is /dev/null so a tool waiting on terminal input
    cannot hang doctor or eat the user's keystrokes. The child runs
    in its own session so timeout/overflow kills grandchildren that
    inherited the pipes too.
    """
    env = safe_env()
    # Doctor's whole job is executing suspect PATH binaries to see
    # if they are real; credentials must not be handed to them —
    # not showproof's own signing key (command checks scrub it for
    # the same reason) and not any other credential-named variable
    # either. A version/capability probe needs no token. The rest
    # of the environment stays: legitimate tools may need HOME /
    # LD_LIBRARY_PATH / fontconfig to run at all.
    for name in [n for n in env if _is_sensitive_env_name(n)]:
        del env[name]
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env,
        start_new_session=(os.name == "posix"))
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    overflow = threading.Event()

    def drain(stream, key):
        try:
            while True:
                chunk = stream.read1(8192)
                if not chunk:
                    return
                room = _MAX_PROBE_OUTPUT - len(buffers[key])
                if len(chunk) > room:
                    buffers[key] += chunk[:max(room, 0)]
                    overflow.set()
                    _kill_tree(proc)
                    return
                buffers[key] += chunk
        except (OSError, ValueError):
            return

    readers = [threading.Thread(target=drain, args=(proc.stdout, "stdout"),
                                 daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, "stderr"),
                                 daemon=True)]
    for reader in readers:
        reader.start()
    try:
        returncode = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        proc.wait()
        for reader in readers:
            reader.join(timeout=1)
        raise
    for reader in readers:
        reader.join(timeout=1)
    if any(reader.is_alive() for reader in readers):
        # The tool exited but a grandchild still holds the pipe open.
        _kill_tree(proc)
        for reader in readers:
            reader.join(timeout=1)
    if overflow.is_set():
        raise _ProbeOverflow(
            f"more than {_MAX_PROBE_OUTPUT // 1024} KiB of output")
    return SimpleNamespace(
        stdout=bytes(buffers["stdout"]).decode("utf-8", "replace"),
        stderr=bytes(buffers["stderr"]).decode("utf-8", "replace"),
        returncode=returncode)


def _listed_capabilities(streams, header, kind=""):
    """Names listed under a `-filters`/`-demuxers` header, or None
    when the output has no such list at all (a banner-only shim
    answering every flag with its version line). Entry lines are
    `<flags> <name>[,<alias>...] <description>`; only the name
    column counts, so a description mentioning loudnorm is not
    loudnorm being present. The flags/signature columns count too:
    a mux-only format (` E mov ...`, as `-formats` lists it) is
    not a demuxer ffprobe can read with, a filter line whose
    third column is not a stream signature (`A->A`, `V->V`) is
    prose wearing a listing's clothes, and an encoder line must
    carry a V/A/S type flag (`V....D libx264 ...`), not the
    legend's `V..... = Video`. Header and entries must be
    in the same stream, as the real tools print them."""
    names = set()
    seen_header = False
    for stream in streams:
        in_list = False
        for line in stream.splitlines():
            stripped = line.strip()
            if stripped == header:
                in_list = True
                seen_header = True
                continue
            if not in_list:
                continue
            parts = stripped.split(None, 3)
            if len(parts) < 3:
                continue
            flags, name, signature = parts[0], parts[1], parts[2]
            if kind == "demuxers" and "D" not in flags:
                continue
            if kind == "filters" and not re.fullmatch(
                    r"[AVN]->[AVN]", signature):
                continue
            if kind == "encoders" and not (
                    len(flags) >= 6 and flags[0] in "VAS"
                    and name != "="):
                continue
            names.update(name.split(","))
    return names if seen_header else None


def _probe_version(cmd, tokens, run, flag="--version",
                   required=(), required_header="", required_kind=""):
    """Run `<tool> <flag>`; return (ok, banner-or-reason, listed).

    `listed` is the capability set parsed from the listing (None
    when no listing was printed), so callers can check optional
    capabilities from the same spawn.

    ok only when the tool exits 0 and some early output line names
    the tool (word-boundary token, so "digital version 1" is not
    git) immediately followed by a version-shaped number. A digit
    anywhere on the line is not a version: a wrapper printing
    "ffmpeg: error loading libavcodec.so.60" or "ffmpeg is not
    installed; try version 7" and exiting 0 is broken, not ready.
    Warnings printed before the banner are skipped; the
    banner may be on stdout or stderr. Every failure mode — cannot
    execute, timeout, flood, undecodable bytes, nonzero exit, empty
    or wrong-tool output — is a reason, never a silent "found".

    With `required`, the same output must also list those
    capabilities (ffmpeg filters / ffprobe demuxers): a banner
    from a build too old or too minimal to do the checks' work is
    broken, not ready.
    """
    try:
        proc = run(cmd, capture_output=True, text=True,
                   errors="replace", stdin=subprocess.DEVNULL,
                   timeout=_PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {_PROBE_TIMEOUT}s on {flag}", None
    except _ProbeOverflow as exc:
        return False, f"flooded {flag} output ({exc})", None
    except UnicodeDecodeError:
        return False, f"printed undecodable bytes for {flag}", None
    except (OSError, ValueError) as exc:
        # Bad shebang, wrong-arch ELF, permission denied, NUL in path:
        # which() found a name, but nothing runnable behind it.
        return False, f"could not execute ({_safe_line(exc, 120)})", None
    streams = []
    for stream in (getattr(proc, "stdout", ""), getattr(proc, "stderr", "")):
        if isinstance(stream, bytes):
            stream = stream.decode("utf-8", "replace")
        streams.append(stream or "")
    if sum(len(s) for s in streams) > 2 * _MAX_PROBE_OUTPUT:
        return False, f"flooded {flag} output", None
    # Banner grammar: <token> [for Testing] [:/,-] [version] <number>,
    # where the number is dotted (6.1.1, 2.43.0.windows.1), an ffmpeg
    # nightly (N-118123-gabc, git-2025-01-01), or n-prefixed (n7.0).
    # Anything between the name and the number ("ffmpeg build 2024",
    # "Chromium failed ..., error 5") is prose, not a banner; a
    # negated name ("not ffmpeg 1.2") is prose too.
    pattern = re.compile(
        r"(?<!\bnot )(?<!\bno )\b(?:"
        + "|".join(re.escape(t) for t in tokens) + r")\b"
        r"(?:\s+for\s+Testing)?[\s:/,-]*"
        r"(?:version[\s:/,-]*)?v?"
        r"(?:\d+(?:\.\d+)+(?:[-+._][0-9A-Za-z.-]*)?"
        r"|[Nn]-\d+(?:-[0-9A-Za-z.-]*)?"
        r"|[Nn]\d+(?:\.\d+)*"
        r"|git-\d{4}-\d{2}-\d{2}(?:-[0-9A-Za-z.-]*)?)",
        re.IGNORECASE)
    first_line = ""
    banner = ""
    for stream in streams:
        for line in stream.splitlines()[:50]:
            # Scrub before the banner/first_line truncations below:
            # cutting first leaks a secret prefix (see _safe_line).
            cleaned = _safe_line(line)
            if not cleaned:
                continue
            if not first_line:
                first_line = cleaned
            if not banner and pattern.search(cleaned):
                banner = cleaned[:100]
                # First banner + first line are all this scan
                # collects (capabilities parse the raw streams
                # below); scrubbing the remaining listing lines
                # -- ffmpeg -filters prints hundreds -- was pure
                # cost once the banner was in hand.
                break
        if banner:
            break
    returncode = getattr(proc, "returncode", None)
    if returncode:
        # A correct-looking banner with a failing exit is a shim
        # erroring out, not a working tool.
        reason = f"exit {returncode} on {flag}"
        if first_line:
            reason += f": {first_line[:80]}"
        return False, reason, None
    if banner:
        listed = None
        if required:
            listed = _listed_capabilities(
                streams, required_header, required_kind)
            missing = [name for name in required
                       if listed is None or name not in listed]
            if missing:
                return False, (
                    f"lacks required {required_kind}: "
                    f"{', '.join(missing)} (banner was {banner!r}; "
                    f"too old or a minimal build)"), listed
        return True, banner, listed
    if not first_line:
        return False, f"printed nothing for {flag} (empty stub?)", None
    return False, (f"unexpected {flag} output, no "
                   f"{'/'.join(tokens)} version banner: "
                   f"{first_line[:80]!r}"), None


def _tool(name: str, purpose: str, hint: str, version_args=("--version",),
          tokens=None, which=safe_which, run=_run_bounded,
          required=(), required_header="", required_kind="",
          proof_note="version probe only",
          detail_note=None) -> ToolStatus:
    path = which(name)
    if not path:
        return ToolStatus(name, ok=False, core=False,
                          detail=f"missing — needed for {purpose}",
                          hint=hint)
    ok, banner, listed = _probe_version(
        [path, *version_args], tokens or (name,), run,
        flag=version_args[0], required=required,
        required_header=required_header, required_kind=required_kind)
    if not ok:
        return ToolStatus(
            name, ok=False, core=False,
            detail=f"broken — found at {_safe_line(path)} but {banner} "
                   f"(needed for {purpose})",
            hint=hint + f"; or remove/fix the broken {name} earlier "
                        f"in PATH",
            path=path)
    detail = f"{banner} ({purpose}; {proof_note})"
    if detail_note is not None:
        note = detail_note(path, listed, run)
        if note:
            detail += f"; {note}"
    return ToolStatus(name, ok=True, core=False, detail=detail,
                      path=path)


def _ffmpeg_fix_note(path, listed_filters, run) -> str:
    """Fix-only ffmpeg capability the check row would otherwise
    imply: the encoders fix names or defaults to (a second
    spawn, `-encoders` — ffmpeg honours only one listing flag
    per run) and the ass filter (already in the `-filters`
    listing). Missing pieces are named, not fatal: every check
    still works without them, only `showproof fix` fails, and
    it fails there with ffmpeg's own error. An encoder probe
    that itself fails (hang, flood, nonzero) is reported as
    unverified, never as missing."""
    notes = []
    unverified = ""
    for name in _FIX_FFMPEG_FILTERS:
        if not listed_filters or name not in listed_filters:
            notes.append(f"no {name} filter, so caption burn in "
                         f"showproof fix will fail")
    ok, reason, listed = _probe_version(
        [path, "-encoders"], ("ffmpeg",), run, flag="-encoders",
        required=_FIX_FFMPEG_ENCODERS, required_header="Encoders:",
        required_kind="encoders")
    if not ok:
        if reason.startswith("lacks required encoders:"):
            for name in _FIX_FFMPEG_ENCODERS:
                if listed and name in listed:
                    continue
                if name == "libmp3lame" and listed \
                        and "libshine" in listed:
                    # .mp3 repair sets no codec; ffmpeg's
                    # auto-selection accepts libshine too.
                    continue
                notes.append(
                    f"no {name} encoder, so showproof fix "
                    f"{_FIX_ENCODER_PURPOSE[name]} repairs will fail"
                    + (" (LGPL build without --enable-gpl?)"
                       if name == "libx264" else ""))
        else:
            unverified = f"could not verify fix encoders ({reason})"
    if notes and unverified:
        notes.append(unverified)
    if notes:
        return ("fix limits: " + "; ".join(notes)
                + " (checks unaffected)")
    if unverified:
        # Not a confirmed limit: no "fix limits:" prefix, so the
        # summary does not claim repairs will fail.
        return unverified + " (checks unaffected)"
    return ""


def _missing_stdlib(find_spec) -> tuple:
    """Optional stdlib modules that are absent or unimportable.

    Presence on disk is not proof (a broken _sqlite3 .so has a
    spec and still cannot import), so a found module is imported
    -- a few ms, and doctor already spawns tool probes. A finder
    that raises cannot verify the module: fail closed and count
    it missing rather than call the core ready on a guess."""
    import importlib
    missing = []
    for name in _CORE_STDLIB + tuple(_FEATURE_STDLIB):
        try:
            spec = find_spec(name)
        except Exception:  # noqa: BLE001 - unverifiable = missing
            spec = None
        if spec is None:
            missing.append(name)
            continue
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 - broken .so = missing
            missing.append(name)
    return tuple(missing)


def _python_status(version_info, find_stdlib_spec=None) -> ToolStatus:
    if version_info is None:
        version_info = sys.version_info
    missing = _missing_stdlib(
        find_stdlib_spec or importlib.util.find_spec)
    core_missing = [n for n in missing if n in _CORE_STDLIB]
    feature_missing = [n for n in missing if n in _FEATURE_STDLIB]
    try:
        parts = [int(version_info[i]) if i < len(version_info) else 0
                 for i in range(3)]
    except (TypeError, ValueError, IndexError):
        return ToolStatus(
            "python", ok=False, core=True,
            detail=f"unparseable Python version {version_info!r} "
                   f"(need >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]})",
            hint="install Python 3.10+: https://www.python.org/downloads/",
            path=sys.executable or None, missing_stdlib=missing)
    major, minor, micro = parts
    python_ok = (major, minor) >= MIN_PYTHON and not core_missing
    detail = (f"Python {major}.{minor}.{micro} "
              f"(need >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]})")
    if core_missing:
        detail = (f"broken — {detail} but stdlib module(s) "
                  f"{', '.join(core_missing)} missing/unimportable; "
                  f"the check engine imports them at startup, so "
                  f"no check can run on this Python")
    if feature_missing:
        detail += ("; python limits: " + "; ".join(
            f"no {name} module, so {_FEATURE_STDLIB[name]}"
            for name in feature_missing))
    if core_missing:
        hint = ("reinstall Python with sqlite3/zlib support "
                "(a from-source build needs the sqlite3 and zlib "
                "dev libraries), or use a python.org / distro "
                "Python: https://www.python.org/downloads/")
    elif (major, minor) < MIN_PYTHON:
        hint = ("install Python 3.10+: "
                "https://www.python.org/downloads/")
    else:
        hint = ""
    return ToolStatus(
        "python", ok=python_ok, core=True, detail=detail,
        hint=hint, path=sys.executable or None,
        missing_stdlib=missing)


def _install_hints(platform: str) -> dict:
    """Install hints for *this* OS: telling a macOS user to apt
    install (or a Windows user to brew) is not actionable. Unknown
    platforms get every route, labelled."""
    if platform == "darwin":
        return {
            "ffmpeg": "install FFmpeg: brew install ffmpeg "
                      "| https://ffmpeg.org/download.html",
            "git": "install git: brew install git "
                   "| https://git-scm.com/downloads",
            "poppler": "install Poppler: brew install poppler "
                       "| https://poppler.freedesktop.org/",
        }
    if platform.startswith("win"):
        return {
            "ffmpeg": "install FFmpeg: choco install ffmpeg "
                      "| https://ffmpeg.org/download.html",
            "git": "install git: choco install git "
                   "| https://git-scm.com/downloads",
            "poppler": "install Poppler for Windows: "
                       "https://poppler.freedesktop.org/ "
                       "(put pdftotext/pdfinfo on PATH)",
        }
    if platform.startswith("linux"):
        return {
            "ffmpeg": "install FFmpeg: apt install ffmpeg "
                      "(Debian/Ubuntu) | https://ffmpeg.org/download.html",
            "git": "install git: apt install git (Debian/Ubuntu) "
                   "| https://git-scm.com/downloads",
            "poppler": "install Poppler: apt install poppler-utils "
                       "(Debian/Ubuntu) | https://poppler.freedesktop.org/",
        }
    return {
        "ffmpeg": "install FFmpeg: apt install ffmpeg (Linux) | "
                  "brew install ffmpeg (macOS) | choco install ffmpeg "
                  "(Windows) | https://ffmpeg.org/download.html",
        "git": "install git: apt install git (Linux) | brew install git "
               "(macOS) | https://git-scm.com/downloads",
        "poppler": "install Poppler: apt install poppler-utils (Linux) | "
                   "brew install poppler (macOS) | "
                   "https://poppler.freedesktop.org/",
    }


def _vendored_engine():
    """(ok, reason): the built-in slopgone engine, verified by
    importing the modules video-score/fix actually use. Asserting
    "vendored engine built in" without importing it is exactly the
    fake-OK doctor exists to catch — a partial install would pass
    doctor and fail the first real score."""
    import importlib
    try:
        for module in ("showproof._videofix.analyze",
                       "showproof._videofix.probe",
                       "showproof._videofix.score",
                       "showproof._videofix.fix"):
            importlib.import_module(module)
    except Exception as exc:  # noqa: BLE001 - any import failure counts
        return False, f"{type(exc).__name__}: {_safe_line(exc, 100)}"
    return True, ""


def _spec_has_engine_modules(spec) -> bool:
    """An importable slopgone counts only if the engine submodules
    the checks import (analyze/probe/score/fix) exist as files.
    Checked on disk, not imported: doctor does not execute a
    third-party package just to report on it, and a broken
    __init__ still falls back to the vendored engine at check
    time. A single-file module or namespace package has no
    submodules to import and is not the engine."""
    locations = getattr(spec, "submodule_search_locations", None)
    if not locations:
        return False
    for name in ("analyze", "probe", "score", "fix"):
        if not any(os.path.isfile(os.path.join(loc, name + ".py"))
                   or os.path.isfile(os.path.join(loc, name,
                                                  "__init__.py"))
                   for loc in locations):
            return False
    return True


def run_doctor(which=None, run=None, version_info=None,
               find_chromium=None,
               find_spec=importlib.util.find_spec,
               platform=None, find_stdlib_spec=None) -> list:
    """All tool statuses, core first. Injectable for tests.

    Defaults are the safe variants: safe_which (no cwd via empty
    PATH entries) and a bounded-output probe runner. One probe
    blowing up never takes the whole report down with it.
    """
    which = which or safe_which
    run = run or _run_bounded
    results = [_python_status(version_info, find_stdlib_spec)]
    hints = _install_hints(platform or sys.platform)

    ffmpeg_hint = hints["ffmpeg"]
    chromium_hint = ("install Chromium/Chrome, or set SHOWPROOF_CHROMIUM "
                     "to the browser binary")

    def _chromium():
        finder = find_chromium
        env_note = ""
        if finder is None:
            from .screenshot import _candidate, find_chromium as finder
            # A configured-but-unusable browser env var is silently
            # skipped by find_chromium (it falls through to PATH /
            # common paths, as capture does). Doctor must say so:
            # "all ready" while SHOWPROOF_CHROMIUM points at nothing
            # hides the user's own misconfiguration from them.
            for env in ("SHOWPROOF_CHROMIUM", "CHROME_PATH"):
                configured = os.environ.get(env)
                if configured and not _candidate(configured):
                    env_note = (f"{env}={_safe_line(configured, 100)} is set "
                                f"but not a usable browser, ignoring it")
                    break
        chromium = finder()
        if not chromium:
            detail = ("missing — needed for screenshot checks with a url "
                      "(file screenshots work without it)")
            if env_note:
                detail += f"; {env_note}"
            return ToolStatus(
                "chromium", ok=False, core=False, detail=detail,
                hint=("point SHOWPROOF_CHROMIUM at a working browser "
                      "binary, or unset it and " + chromium_hint)
                if env_note else chromium_hint)
        ok, banner, _listed = _probe_version(
            [chromium, "--version"],
            ("chromium", "chrome", "headlesschrome"), run)
        if not ok:
            return ToolStatus(
                "chromium", ok=False, core=False,
                detail=f"broken — found at {_safe_line(chromium)} but "
                       f"{banner} (needed for screenshot url checks)"
                       + (f"; {env_note}" if env_note else ""),
                hint=chromium_hint + "; or point SHOWPROOF_CHROMIUM at "
                                     "a working browser",
                path=chromium)
        detail = f"{banner} (screenshot url checks; version probe only)"
        if env_note:
            detail += f"; {env_note}"
        return ToolStatus(
            "chromium", ok=True, core=False, detail=detail, path=chromium)

    def _slopgone():
        # A working engine makes this row ready; a broken CLI / cwd
        # copy / partial module must not be reported as the working
        # install, only noted and ignored. The vendored fallback is
        # verified by import, not asserted: if it cannot import and
        # nothing else works, the row is broken like any other.
        notes = []
        try:
            slopgone_path = which("slopgone")
        except Exception as exc:  # noqa: BLE001 - probe isolation
            slopgone_path = None
            notes.append(f"PATH lookup failed ({_safe_line(exc, 80)})")
        if slopgone_path:
            ok, banner, _listed = _probe_version(
                [slopgone_path, "--version"], ("slopgone",), run)
            if ok:
                return ToolStatus(
                    "slopgone", ok=True, core=False,
                    detail=f"{banner} (video-score checks, showproof "
                           f"fix; version probe only)",
                    path=slopgone_path)
            notes.append(f"slopgone on PATH at {_safe_line(slopgone_path)} "
                         f"is not usable ({banner}), ignoring it")
        spec = None
        try:
            spec = find_spec("slopgone")
        except Exception as exc:  # noqa: BLE001 - broken finder/spec
            notes.append(f"slopgone module lookup failed "
                         f"({_safe_line(exc, 80)}), ignoring it")
        origin = getattr(spec, "origin", None) if spec is not None else None
        if origin and os.path.isfile(origin):
            real = os.path.realpath(origin)
            try:
                cwd = os.path.realpath(os.getcwd())
            except OSError:
                # Deleted cwd: it cannot contain the (existing)
                # origin file, so this is not a cwd copy. Without
                # the guard the whole slopgone probe fell into the
                # generic "probing failed" note.
                cwd = None
            prefix = (cwd if cwd.endswith(os.sep)
                      else cwd + os.sep) if cwd else None
            if cwd and (real == cwd or real.startswith(prefix)):
                # `python -m showproof` puts cwd on sys.path; the
                # check engine refuses a cwd slopgone as untrusted,
                # so doctor must not call it the installed engine.
                notes.append("slopgone copy in the current directory "
                             "ignored (not an installed engine)")
            elif not _spec_has_engine_modules(spec):
                notes.append("slopgone module found but its engine "
                             "submodules (analyze/probe/score/fix) "
                             "are missing, ignoring it")
            else:
                detail = ("importable as a Python module "
                          "(video-score checks, showproof fix)")
                if notes:
                    detail += "; " + "; ".join(notes)
                return ToolStatus("slopgone", ok=True, core=False,
                                  detail=detail, path=origin)
        vendored_ok, vendored_reason = _vendored_engine()
        if not vendored_ok:
            detail = (f"broken — vendored engine failed to import "
                      f"({vendored_reason}) and no usable slopgone "
                      f"CLI/module was found (needed for video-score "
                      f"checks, showproof fix)")
            if notes:
                detail += "; " + "; ".join(notes)
            return ToolStatus(
                "slopgone", ok=False, core=False, detail=detail,
                hint="reinstall showproof, or install slopgone from "
                     "its source checkout (it is not on PyPI)")
        detail = ("vendored engine built in, import verified "
                  "(video-score checks, showproof fix); a real "
                  "slopgone install is optional and preferred when "
                  "present")
        if notes:
            detail += "; " + "; ".join(notes)
        return ToolStatus("slopgone", ok=True, core=False, detail=detail)

    # Each probe spawns one subprocess (ffmpeg two when its
    # filters pass: -filters, then -encoders for the fix note);
    # run them concurrently (order preserved) instead of paying
    # sequential process spawns on every `doctor`. ffmpeg/ffprobe
    # check capability is a listing (-filters/-demuxers, banner
    # on stderr) in that same single spawn, not a second round.
    probes = [
        ("ffmpeg", ffmpeg_hint,
         lambda: _tool("ffmpeg", "video/audio checks, blank detection",
                       ffmpeg_hint, version_args=("-filters",),
                       which=which, run=run,
                       required=_REQUIRED_FFMPEG_FILTERS,
                       required_header="Filters:",
                       required_kind="filters",
                       proof_note="required filters present",
                       detail_note=_ffmpeg_fix_note)),
        ("ffprobe", ffmpeg_hint,
         lambda: _tool("ffprobe", "video/audio checks",
                       ffmpeg_hint + " (ffprobe ships with ffmpeg)",
                       version_args=("-demuxers",), which=which, run=run,
                       required=_REQUIRED_FFPROBE_DEMUXERS,
                       required_header="Formats:",
                       required_kind="demuxers",
                       proof_note="required demuxers present")),
        ("chromium", chromium_hint, _chromium),
        ("slopgone", "", _slopgone),
        ("git", hints["git"],
         lambda: _tool("git", "git checks", hints["git"],
                       which=which, run=run)),
        ("pdftotext", hints["poppler"],
         lambda: _tool(
             "pdftotext",
             "PDF document checks; minimal-parser fallback without it, "
             "but a broken pdftotext rejects PDFs outright",
             hints["poppler"], version_args=("-v",),
             which=which, run=run)),
        ("pdfinfo", hints["poppler"],
         lambda: _tool(
             "pdfinfo",
             "PDF page counts for document checks; without it the "
             "minimal parser counts pages, and a page bound fails "
             "only when no count is known",
             hints["poppler"] + " (pdfinfo ships with pdftotext)",
             version_args=("-v",), which=which, run=run)),
    ]

    def _guarded(name, hint, probe):
        try:
            return probe()
        except Exception as exc:  # noqa: BLE001 - one bad probe, one row
            if name == "slopgone":
                # Still only as ready as the vendored engine proves
                # to be; a probe explosion is not proof of anything.
                vendored_ok, vendored_reason = _vendored_engine()
                if vendored_ok:
                    return ToolStatus(
                        name, ok=True, core=False,
                        detail="vendored engine built in, import "
                               "verified (video-score checks, "
                               "showproof fix); probing for a real "
                               f"slopgone failed ({_safe_line(exc, 80)})")
                return ToolStatus(
                    name, ok=False, core=False,
                    detail=f"broken — vendored engine failed to "
                           f"import ({vendored_reason}); probing "
                           f"for a real slopgone also failed "
                           f"({_safe_line(exc, 80)})",
                    hint="reinstall showproof, or install slopgone "
                         "from its source checkout (it is not on "
                         "PyPI)")
            return ToolStatus(
                name, ok=False, core=False,
                detail=f"probe failed: {type(exc).__name__}: "
                       f"{_safe_line(exc, 120)}",
                hint=hint)

    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        results.extend(pool.map(
            lambda entry: _guarded(*entry), probes))
    # A banner/error line can echo a credential value the tool was
    # handed by someone else (or read from its own config); the
    # report must not repeat it. Scrubbed here so API consumers
    # get the same guarantee as the CLI text/JSON emitters.
    for result in results:
        result.detail = _scrub_secrets(result.detail)
        result.hint = _scrub_secrets(result.hint)
        if result.path:
            result.path = _scrub_secrets(result.path)
    return results


def core_ok(results: list) -> bool:
    return all(r.ok for r in results if r.core)


def _format_row(r, tag: str, seen_hints=None) -> list:
    if r.ok:
        mark = "ok     "
    elif r.detail.startswith(("broken", "probe failed")):
        mark = "broken "
    else:
        mark = "missing"
    lines = [f"[{mark}] {_clean(_scrub_secrets(r.name))} "
             f"({tag}): {_clean(_scrub_secrets(r.detail))}"]
    if not r.ok and r.hint:
        # Identical install advice for several missing tools
        # (ffmpeg+ffprobe, pdftotext+pdfinfo) printed in full
        # under every row: say it once, point at it after.
        hint = _clean(_scrub_secrets(r.hint))
        if seen_hints is not None and hint in seen_hints:
            lines.append("          hint: same as above")
        else:
            if seen_hints is not None:
                seen_hints.add(hint)
            lines.append(f"          hint: {hint}")
    return lines


def format_doctor(results: list) -> str:
    lines = []
    seen_hints = set()
    for r in results:
        lines.extend(_format_row(
            r, "core" if r.core else "optional", seen_hints))
    missing = [r.name for r in results if not r.ok and not r.core]
    if not core_ok(results):
        lines.append("Core not ready: fix the core item above first.")
    elif missing:
        lines.append(f"Core ready. Optional missing/broken: {', '.join(missing)} "
                     f"(only the check types named above need them).")
        if any("python limits:" in r.detail for r in results):
            lines.append("Python limits named above also apply "
                         "(the check shapes named there will fail).")
    elif any("python limits:" in r.detail for r in results) and \
            not any("fix limits:" in r.detail for r in results):
        lines.append("All tools ready for checks, with python "
                     "limits named above (the check shapes named "
                     "there will fail).")
    elif any("fix limits:" in r.detail for r in results):
        # Degraded, not broken: every check works, some fix
        # repairs will not. An unqualified "All tools ready."
        # is the line a skimming reader acts on.
        extra = (" Python limits named above also apply."
                 if any("python limits:" in r.detail
                        for r in results) else "")
        lines.append("All tools ready for checks, with fix limits "
                     "named above (showproof fix repairs named "
                     f"there will fail).{extra}")
    elif any("could not verify fix encoders" in r.detail
             for r in results):
        lines.append("All tools ready for checks; fix encoders "
                     "could not be verified (see the ffmpeg row).")
    else:
        lines.append("All tools ready.")
    return _scrub_secrets("\n".join(lines))


# Canonical doctor order; claim preflight lists needs in this order
# whatever order the checks declare them in.
_TOOL_ORDER = ("python", "ffmpeg", "ffprobe", "chromium", "slopgone",
               "git", "pdftotext", "pdfinfo")

# Extensions whose dimensions only ffprobe can read (the common
# formats' headers are parsed directly: PNG/JPEG/GIF/BMP/WebP/
# SVG/TIFF/ICO); a PASS on one of these needs ffprobe, a PASS on
# a PNG does not. Every other known image extension in
# checks._IMAGE_EXT_FORMATS belongs here -- a .tga/.ppm/.jxl
# claim preflighted "Ready" without ffprobe, then FAILed at run
# time blaming corrupt dimensions (loop304).
_FFPROBE_IMAGE_EXTS = (
    ".avif", ".avifs", ".heic", ".heif", ".heics", ".heifs", ".hif",
    ".jp2", ".j2k", ".j2c", ".jpf", ".jpx", ".jpm", ".jxl", ".jls",
    ".jng", ".svgz", ".tga", ".targa", ".ppm", ".pgm", ".pbm",
    ".pam", ".pnm", ".exr", ".hdr", ".qoi", ".pcx", ".xbm", ".xpm",
    ".dds", ".sgi", ".rgb", ".rgba", ".bw", ".ras", ".sun", ".sr")


def _ext(path) -> str:
    return os.path.splitext(str(path or ""))[1].lower()


def claim_tool_needs(checks) -> dict:
    """Which doctor tools a claim's checks need, without running any.

    `checks` is a validated claim's check list (includes already
    merged by load_claim). Returns {"required": [...],
    "degraded": [...], "blocking_if_broken": [...], "notes": [...]}
    in canonical tool order. Required = a check cannot PASS without
    the tool; degraded = a fallback proves less without it;
    blocking_if_broken = degraded when missing but blocking when
    present-and-broken (pdftotext: missing falls back to the
    minimal PDF parser, broken rejects the PDF outright and that
    verdict is final). Notes name what preflight deliberately does
    not probe — claim commands and a claim-supplied chromium_path
    are never executed to prove readiness. An unknown check type
    raises ValueError: guessing its tools would be a fake ready.
    """
    required = {"python"}
    degraded = set()
    blocking_if_broken = set()
    stdlib_features = set()
    command_checks = 0
    claim_browser = False
    for check in checks:
        ctype = check.get("type") if isinstance(check, dict) else None
        if ctype == "url":
            # https needs the optional ssl module; http is pure
            # stdlib. Without ssl the fetch FAILs at run time, so
            # preflight must not read ready for an https claim.
            if str(check.get("url") or "").lower().startswith(
                    "https://"):
                stdlib_features.add("ssl")
        elif ctype == "archive":
            # tar compression readers are optional modules too.
            ext = _ext(check.get("path"))
            if ext in (".xz", ".txz"):
                stdlib_features.add("lzma")
            elif ext in (".bz2", ".tbz", ".tbz2", ".tb2"):
                stdlib_features.add("bz2")
        elif ctype in ("file", "json", "text", "data"):
            pass  # stdlib only (sqlite3/zlib are core-row gated)
        elif ctype == "command":
            command_checks += 1
        elif ctype == "git":
            required.add("git")
        elif ctype == "image":
            # not_blank cannot be false in a valid claim, and blank
            # detection decodes via ffmpeg: always required.
            required.add("ffmpeg")
            if _ext(check.get("path")) in _FFPROBE_IMAGE_EXTS:
                required.add("ffprobe")
        elif ctype == "screenshot":
            required.add("ffmpeg")  # blank gate, as image
            if check.get("url"):
                if check.get("chromium_path"):
                    claim_browser = True
                else:
                    required.add("chromium")
            elif _ext(check.get("path")) in _FFPROBE_IMAGE_EXTS:
                required.add("ffprobe")
            if _ext(check.get("baseline")) in _FFPROBE_IMAGE_EXTS:
                required.add("ffprobe")
        elif ctype == "diff":
            required.add("ffmpeg")  # both sides decode via ffmpeg
            if _ext(check.get("before")) in _FFPROBE_IMAGE_EXTS \
                    or _ext(check.get("after")) in _FFPROBE_IMAGE_EXTS:
                required.add("ffprobe")
        elif ctype in ("video", "audio"):
            # ffprobe judges the streams; ffmpeg extracts the frame
            # evidence (video) / measures loudness (audio). Either
            # missing FAILs the check, never skips it.
            required.update(("ffmpeg", "ffprobe"))
        elif ctype == "video-score":
            required.update(("ffmpeg", "ffprobe", "slopgone"))
        elif ctype == "document":
            if _ext(check.get("path")) == ".pdf":
                degraded.add("pdftotext")
                blocking_if_broken.add("pdftotext")
                if any(check.get(field) is not None for field in
                       ("pages", "min_pages", "max_pages")):
                    # A page bound only passes on a known count.
                    # pdfinfo is the preferred source, but the
                    # built-in parser counts pages when pdfinfo is
                    # missing/broken (it already did when pdftotext
                    # was missing too, so requiring pdfinfo made
                    # preflight say "cannot PASS" about a claim
                    # that PASSed with both poppler tools gone --
                    # loop304). Degraded, not required: the
                    # fallback count can still be unknown (object
                    # streams, oversized PDFs), and then the bound
                    # FAILs naming pdfinfo.
                    degraded.add("pdfinfo")
                # Without a page bound pdfinfo only fills the
                # pages evidence field; missing it proves no less.
        else:
            raise ValueError(
                f"unknown check type {ctype!r}: cannot preflight "
                f"its tools")
    degraded -= required
    blocking_if_broken &= degraded
    notes = []
    if command_checks:
        notes.append(
            f"{command_checks} command check(s) not probed: "
            f"preflight never executes claim commands, so the "
            f"tools they call are not verified")
    if claim_browser:
        notes.append(
            "screenshot chromium_path is claim-supplied and was "
            "not probed or executed; its readiness is not verified")
    return {
        "required": [n for n in _TOOL_ORDER if n in required],
        "degraded": [n for n in _TOOL_ORDER if n in degraded],
        "blocking_if_broken": [n for n in _TOOL_ORDER
                               if n in blocking_if_broken],
        "stdlib_features": sorted(stdlib_features),
        "notes": notes,
    }


def claim_preflight(results: list, needs: dict,
                    strict: bool = False) -> dict:
    """Verdict for `doctor --claim`: ready only when core and every
    required tool are ok and no blocking-if-broken tool is broken.
    Degraded-missing is named but still ready, unless strict.
    Irrelevant tools never count either way."""
    by_name = {r.name: r for r in results}
    blocking = []
    degraded_missing = []
    python_row = by_name.get("python")
    missing_stdlib = set(
        getattr(python_row, "missing_stdlib", ()) or ())
    if any(name in missing_stdlib
           for name in needs.get("stdlib_features", ())):
        # The check shape needs an optional stdlib module this
        # Python lacks (ssl/bz2/lzma); it cannot PASS, so the
        # python row blocks even though the core itself is ok.
        blocking.append("python")
    for name in needs["required"]:
        result = by_name.get(name)
        if (result is None or not result.ok) \
                and name not in blocking:
            blocking.append(name)
    for name in needs["degraded"]:
        result = by_name.get(name)
        if result is not None and result.ok:
            continue
        broken = result is not None and result.detail.startswith(
            ("broken", "probe failed"))
        if broken and name in needs["blocking_if_broken"]:
            blocking.append(name)
        else:
            degraded_missing.append(name)
    ready = not blocking and not (strict and degraded_missing)
    return {"ready": ready, "blocking": blocking,
            "degraded_missing": degraded_missing, "strict": strict}


def format_claim_preflight(results: list, needs: dict, verdict: dict,
                           claim_path: str, check_count: int) -> str:
    by_name = {r.name: r for r in results}
    lines = [f"Claim preflight: {_safe_line(claim_path)} "
             f"({check_count} check(s); runs no checks, writes "
             f"nothing)"]
    seen_hints = set()
    for name in _TOOL_ORDER:
        if name in needs["required"]:
            tag = "core, required" if name == "python" else "required"
        elif name in needs["degraded"]:
            tag = "degraded"
        else:
            continue  # irrelevant to this claim: not shown, not counted
        result = by_name.get(name)
        if result is not None:
            lines.extend(_format_row(result, tag, seen_hints))
    for note in needs["notes"]:
        lines.append(f"note: {note}.")
    if verdict["blocking"]:
        lines.append(
            "Not ready: " + ", ".join(verdict["blocking"])
            + " missing/broken — a check needing it cannot PASS "
              "until that is fixed (install hints above).")
    elif verdict["degraded_missing"] and verdict["strict"]:
        lines.append(
            "Not ready (--strict): degraded tool(s) "
            + ", ".join(verdict["degraded_missing"])
            + " missing/broken; the claim can still PASS on the "
              "fallback, proving less.")
    elif verdict["degraded_missing"]:
        lines.append(
            "Ready, degraded: every required tool is ok; "
            + ", ".join(verdict["degraded_missing"])
            + " missing/broken, so the fallback proves less "
              "(--strict fails on this).")
    else:
        lines.append("Ready: every tool this claim needs is ok.")
    return _scrub_secrets("\n".join(lines))
