"""Shared helpers for the check runners.

Extracted mechanically from checks.py: the per-thread run context
and generated-evidence path claiming, claim-path resolution
(_resolve), file identity keys and the sha256 cache, evidence
copying into the bundle, the ffprobe wrapper and codec-name
matching shared by the video/audio runners, strict JSON loading /
equality / lookup shared by the url/json/data runners, PII and
secret-shaped masking for evidence surfaces, and receipt-safe
column naming.

checks.py re-exports every name defined here, so existing imports
(`from .checks import _resolve`, `checks._ffprobe`, ...) keep
working and keep naming the same objects -- the run-context state
(_RUN_LOCAL, _ACTIVE_COMMANDS, _ACTIVE_LOCK, _DEAD_RUN_TOKENS,
_ACTIVE_EVIDENCE) is the one shared instance the dispatch code in
checks.py and the runners in checks_git / checks_audio /
checks_data / checks_archive all mutate. This module imports only
the standard library plus .claim (nfc_existing_path), .toolpath
(safe_which) and .checks_text (_CACHE_LOCK, shared with the
regex-search cache, _short_repr) at top level, so there is no
import cycle.
New code should import from here directly. Monkeypatch where a
name is looked up: callers remaining in checks.py resolve
checks._ffprobe / checks._copy_evidence / checks._resolve, while
the extracted runners resolve the same names in their own module
(e.g. checks_audio._ffprobe).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat as _stat
import sys
import threading

from .checks_text import (
    _CACHE_LOCK,
    _short_repr,
)
from .claim import nfc_existing_path
from .toolpath import safe_which


_TRUNC = 2000  # evidence text truncation


# Per-thread run context: which check this thread is running (so
# generated evidence filenames can be made unique per check without
# threading an index through every runner signature) and which
# run_checks invocation it belongs to (so Ctrl-C in parallel mode
# can terminate exactly this run's command trees, not a concurrent
# MCP call's). _ACTIVE_COMMANDS maps run token -> live command
# processes; entries are pruned once the process exits, so a stale
# entry can never signal a reused pid (poll() reaps / caches the
# exit code of the original child).
_RUN_LOCAL = threading.local()
_ACTIVE_COMMANDS: dict = {}
_ACTIVE_LOCK = threading.Lock()
# Run tokens whose command trees were already terminated (Ctrl-C):
# a worker that was between Popen and _register_command when the
# interrupt landed must have its tree killed on registration, or
# the pool join waits out that command's full timeout. Tokens are
# forgotten once the run has fully unwound (run_checks finally).
_DEAD_RUN_TOKENS: set = set()
# Generated evidence paths (bundle copies, captures, frames, diff
# images) currently being written by a live check, keyed by
# absolute path. Per-check names separate checks within one run,
# but two concurrent runs of the same claim (parallel MCP calls)
# generate identical paths and overwrote each other's evidence
# mid-write, so one receipt showed another run's pixels. A second
# live writer gets a -r2/-r3 sibling instead; uncontended paths
# keep their deterministic names. Released when the check ends.
_ACTIVE_EVIDENCE: dict = {}


def _claim_evidence_path(path: str) -> str:
    claims = getattr(_RUN_LOCAL, "evidence_claims", None)
    if claims is None:
        claims = _RUN_LOCAL.evidence_claims = []
    key = os.path.normcase(os.path.abspath(path))
    if key in claims:
        return path  # this check already owns it
    with _ACTIVE_LOCK:
        if key not in _ACTIVE_EVIDENCE:
            _ACTIVE_EVIDENCE[key] = threading.get_ident()
            claims.append(key)
            return path
        stem, ext = os.path.splitext(path)
        for n in range(2, 10000):
            alt = f"{stem}-r{n}{ext}"
            alt_key = os.path.normcase(os.path.abspath(alt))
            if alt_key not in _ACTIVE_EVIDENCE:
                _ACTIVE_EVIDENCE[alt_key] = threading.get_ident()
                claims.append(alt_key)
                return alt
    return path  # absurd contention: fall back to the shared name


def _release_evidence_paths(claims) -> None:
    if not claims:
        return
    with _ACTIVE_LOCK:
        for key in claims:
            _ACTIVE_EVIDENCE.pop(key, None)


def _evidence_suffix() -> str:
    index = getattr(_RUN_LOCAL, "check_index", None)
    return f"-check-{index}" if index is not None else ""


_WIN_ABS = re.compile(r"^[A-Za-z]:[\\/]|^\\\\")


def _resolve(path: str, base_dir: str) -> str:
    """Resolve a claim path against base_dir.

    Claims are portable: a claim authored on Windows (backslash
    separators, drive letters) must still verify on Linux/macOS CI,
    and vice versa. Backslashes become separators on POSIX; a Windows
    absolute path (C:\\... or \\\\server\\share) is never joined onto
    base_dir, so the failure names the real claimed path.
    """
    path = str(path)
    if os.sep == "/" and "\\" in path:
        if _WIN_ABS.match(path):
            return path.replace("\\", "/")
        path = path.replace("\\", "/")
    joined = path if os.path.isabs(path) else os.path.join(base_dir, path)
    # Lexical .. / . collapse: sub/../f.txt must resolve even when sub/
    # does not exist on this machine (kernel resolution would ENOENT).
    resolved = os.path.normpath(joined)
    # With a relative base ("." or ""), normpath can yield "-i" or
    # "file:/etc/passwd" / "http:/evil/x": downstream tools would
    # read those as an option or a URL protocol, not a local file.
    # Pin such results to an explicit ./ relative path.
    if not os.path.isabs(resolved) and not resolved.startswith(
            (".", os.sep)) and (
            resolved.startswith("-")
            or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", resolved)):
        resolved = os.path.join(".", resolved)
    return nfc_existing_path(resolved)


# Per-process caches: one claim often checks the same artifact several
# ways (video + audio + file on one mp4), and each used to re-probe /
# re-hash it. Keyed by (realpath, inode, size, mtime_ns, ctime_ns)
# so a file changed
# mid-run (or between watch iterations) is re-read, never served stale.
# (_CACHE_LOCK itself lives in checks_text.py and is
# re-exported at the top of this file: the regex-search
# cache there shares it with the caches here.)
_SHA256_CACHE: dict = {}
# (ffprobe JSON cache lives in _videofix.probe, shared with visual
# and video-score; see _ffprobe below.)


def _file_key(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    # ctime/inode included: size+mtime alone let a command check
    # swap in same-size content, restore mtime_ns with utime, and
    # have a later sha256/ffprobe check served the cached verdict
    # for the old bytes. ctime cannot be set from userspace.
    return (os.path.realpath(path), st.st_ino, st.st_size,
            st.st_mtime_ns, st.st_ctime_ns)


def _stable_file_key(path: str):
    """Identity snapshot for changed-during-check guards:
    (realpath, inode, size, mtime_ns).

    Deliberately no ctime: on overlay/btrfs mounts ctime bumps
    spontaneously after a fresh write (delayed metadata), so a
    ctime guard false-FAILed stable evidence intermittently --
    reproduced with no writer at all. Inode+size+mtime still
    catch a replaced or rewritten file; only an in-place,
    same-size rewrite with mtime restored via utime evades it,
    which needs a deliberate racer rather than an accident.
    (The sha256/probe caches keep ctime in _file_key: there a
    spurious bump only costs a cache miss.)"""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        # ValueError: embedded NUL byte; UnicodeEncodeError (a
        # ValueError) for lone surrogates. parse_claim rejects
        # both, but run_check is also a public entry point and a
        # crashed check must FAIL, not raise (fuzz round 2).
        return None
    return (os.path.realpath(path), st.st_ino, st.st_size,
            st.st_mtime_ns)


def _sha256_counted(path: str):
    """(sha256 hexdigest, bytes actually read).

    The count is the honest size: procfs files stat as 0 bytes
    while carrying real content (/proc/version), sysfs as 4096
    for a 5-byte value, so st_size alone both lied in evidence
    ("bytes": 0 next to a hash of 182 bytes) and judged bounds
    wrong (max_bytes: 0 PASSed over real content). Such files
    are never cached either: their stat key does not move when
    the content does (/proc/uptime kept one cached hash while
    its bytes changed every second), so a cached digest was a
    stale PASS. Cache only when the bytes read match st_size,
    the regular-file case the key actually identifies."""
    key = _file_key(path)
    if key is not None:
        with _CACHE_LOCK:
            hit = _SHA256_CACHE.get(key)
        if hit is not None:
            return hit
    digest = hashlib.sha256()
    count = 0
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
            count += len(chunk)
    result = (digest.hexdigest(), count)
    if key is not None and count == key[2]:
        with _CACHE_LOCK:
            if len(_SHA256_CACHE) > 512:
                _SHA256_CACHE.clear()
            _SHA256_CACHE[key] = result
    return result


def _sha256(path: str) -> str:
    return _sha256_counted(path)[0]


# ---------------------------------------------------------------- file ---

def _path_kind(path: str) -> str:
    """What actually sits at path, without following the final link
    for the symlink case. 'missing' when nothing is there."""
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return "missing"
    if _stat.S_ISLNK(mode):
        return "symlink" if os.path.exists(path) else "broken symlink"
    if _stat.S_ISREG(mode):
        return "file"
    if _stat.S_ISDIR(mode):
        return "directory"
    if _stat.S_ISFIFO(mode):
        return "fifo"
    if _stat.S_ISSOCK(mode):
        return "socket"
    if _stat.S_ISCHR(mode) or _stat.S_ISBLK(mode):
        return "device"
    return "other"


def _same_file(a: str, b: str) -> bool:
    """True when two paths name one file (symlink/hardlink/alias)."""
    if os.path.realpath(a) == os.path.realpath(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _copy_evidence(path: str, bundle_dir, prefix: str):
    if not bundle_dir:
        return None
    import uuid

    from .report import _safe_dest_name
    os.makedirs(bundle_dir, exist_ok=True)
    # Same dest-name rule as the bundle evidence/ copies: a POSIX
    # file named "..\\..\\evil.png" or "a:b.png" must not become a
    # bundle member that escapes on Windows unzip or cannot be
    # created on NTFS, and a 250-byte basename plus prefix must
    # not push dest past NAME_MAX.
    dest = _claim_evidence_path(os.path.join(
        bundle_dir,
        f"{prefix}-{_safe_dest_name(os.path.basename(path))}"))
    # Atomic publish: copyfile truncates dest in place, so a
    # concurrent run sharing the bundle (or a crash mid-copy) left
    # torn evidence under a PASS receipt, and a planted symlink at
    # dest was followed onto its target. Copy to a unique sibling
    # and os.replace: readers see the old copy or the new one,
    # never half of each, and the link itself is replaced.
    tmp = os.path.join(
        bundle_dir, f".copy-{os.getpid()}-{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    os.close(fd)
    try:
        # Bounded copy: the size caps judge the file as statted,
        # but a sibling swapping in a huge file between judging
        # and copying would fill the bundle before the identity
        # re-verify could flip the verdict. Copy at most the
        # statted size (+1 to detect growth) and refuse a size
        # change instead of publishing torn/huge evidence.
        expected = os.path.getsize(path)
        copied = 0
        with open(path, "rb") as src, open(tmp, "wb") as out:
            while copied <= expected:
                chunk = src.read(min(1 << 20,
                                      expected + 1 - copied))
                if not chunk:
                    break
                out.write(chunk)
                copied += len(chunk)
        if copied != expected:
            raise OSError(
                f"evidence changed size during bundle copy "
                f"({path}: {expected} bytes when statted, "
                f"{copied} copied); re-run against stable evidence")
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return dest


def _ffprobe(path: str):
    """Raw ffprobe JSON (deep copy) or None.

    Delegates to the shared raw cache in _videofix.probe: visual
    and video-score probe the same file in the same claim, and
    each subsystem keeping its own cache paid an ffprobe apiece.
    TimeoutExpired still propagates, as the direct form did.
    """
    if not safe_which("ffprobe"):
        return None
    from ._videofix.probe import raw_ffprobe
    try:
        data, _detail = raw_ffprobe(path)
    except json.JSONDecodeError:
        return None
    return data


def _codec_allowed(actual, wanted) -> bool:
    names = [wanted] if isinstance(wanted, str) else list(wanted)
    return actual.lower() in {str(n).lower() for n in names}


_MISSING = object()
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_SURROGATE_ESCAPE_RE = re.compile(r"\\u[dD][89a-fA-F]")


_DEEP_LOADS_LOCK = threading.Lock()


def _loads_deep(text: str, **kwargs):
    """json.loads for legitimately deep documents.

    On Python 3.10 the C scanner spends the Python recursion
    limit per nesting level, so a 2000-deep JSON array (legal,
    a few KB) died with RecursionError; 3.12 parses it under a
    separate C limit. Raise the limit just for this parse,
    sized by an upper bound on nesting (every bracket char,
    strings included) and capped, then restore it: past the
    cap the RecursionError still propagates as invalid."""
    estimate = text.count("[") + text.count("{")
    limit = sys.getrecursionlimit()
    wanted = min(estimate + 1000, 9000)
    if wanted <= limit:
        return json.loads(text, **kwargs)
    # The limit is process-global: serialize raised parses so a
    # concurrent restore cannot drop it mid-parse.
    with _DEEP_LOADS_LOCK:
        sys.setrecursionlimit(wanted)
        try:
            return json.loads(text, **kwargs)
        finally:
            sys.setrecursionlimit(limit)


def _loads_strict(text: str):
    """json.loads that rejects what Python tolerates but JSON forbids.

    Duplicate object keys (last silently won, hiding a value),
    NaN/Infinity constants, floats overflowing to inf (1e999),
    floats losing precision (1.0000000000000001 reads as 1.0, so
    equals: 1 passed a value that is not 1), and
    lone surrogates ("\\ud800": Python and JS keep it, Go replaces
    it with U+FFFD, Rust rejects it -- consumers disagree on the
    value, so it proves nothing) all parsed cleanly before.
    Raises ValueError with a plain message; RecursionError from
    pathological nesting propagates for the caller to report as
    invalid."""
    def no_duplicates(pairs):
        obj = {}
        for name, val in pairs:
            if name in obj:
                raise ValueError(
                    f"duplicate key {_short_repr(name)} in JSON object")
            obj[name] = val
        return obj

    def finite_float(raw):
        val = float(raw)
        if not math.isfinite(val):
            raise ValueError(
                f"number {_short_repr(raw)} is not finite JSON")
        if val == 0.0 and any(ch in "123456789" for ch in
                              raw.split("e")[0].split("E")[0]):
            # 1e-999 underflows to exactly 0.0: equals: 0 then
            # passed a value that is not zero. Overflow was
            # already rejected; underflow to zero is the same
            # silent precision loss in the other direction.
            raise ValueError(
                f"number {_short_repr(raw)} underflows to zero; "
                f"it cannot be verified exactly")
        from decimal import Decimal
        if Decimal(raw) != Decimal(repr(val)):
            # 1.0000000000000001 and 9007199254740993.0 collapse
            # onto a different number as floats: equals against
            # the collapsed value PASSed a distinct JSON number.
            # A shortest-round-trip spelling (0.1, 1.10, 1e2,
            # 0.30000000000000004) still parses; a literal whose
            # digits the float cannot carry cannot be verified
            # exactly, like the underflow above.
            raise ValueError(
                f"number {_short_repr(raw)} loses precision as "
                f"a float (reads as {val!r}); it cannot be "
                f"verified exactly -- quote it as a string or "
                f"use fewer digits")
        return val

    def no_constant(name):
        raise ValueError(f"{name} is not valid JSON")

    # No BOM stripping here: the encoding signature is consumed at
    # decode time (_read_text). A leading \ufeff in already-decoded
    # text is a SECOND BOM / stray content, and stripping it (the
    # old lstrip ate any number) accepted invalid JSON.
    data = _loads_deep(text,
                       object_pairs_hook=no_duplicates,
                       parse_float=finite_float,
                       parse_constant=no_constant)
    # Lone-surrogate scan, only when the raw text could contain
    # one (a \uD800-\uDFFF escape or a literal surrogate char):
    # the common case pays two C-speed regex searches, not a walk
    # over every parsed string. A valid pair (\ud83d\ude00) parses
    # to one astral codepoint and passes; a literal "\\ud800" in a
    # string value triggers the walk and also passes.
    if _SURROGATE_ESCAPE_RE.search(text) \
            or _SURROGATE_RE.search(text):
        stack = [data]
        while stack:
            value = stack.pop()
            if isinstance(value, str):
                if _SURROGATE_RE.search(value):
                    raise ValueError(
                        "lone surrogate in JSON string; not valid "
                        "Unicode text")
            elif isinstance(value, dict):
                stack.extend(value.keys())
                stack.extend(value.values())
            elif isinstance(value, list):
                stack.extend(value)
    return data


def _json_equal(a, b) -> bool:
    """Deep equality where bool never equals a number, at any depth
    ([True] == [1] and {"x": True} == {"x": 1} in plain Python).
    int/float still compare numerically: 1 equals 1.0 in JSON."""
    # Iterative: a 500-deep nested value (legal JSON, a few KB)
    # hit the recursion limit and identical values compared
    # unequal. Seen container pairs keep a self-referential
    # claimed value (direct API) from looping forever.
    stack = [(a, b)]
    seen = set()
    while stack:
        a, b = stack.pop()
        if isinstance(a, bool) or isinstance(b, bool):
            if not (isinstance(a, bool) and isinstance(b, bool)
                    and a == b):
                return False
            continue
        # JSON has no NaN/Infinity: a non-finite claimed value
        # (YAML .inf, direct API) must never "equal" anything,
        # not even another inf (plain == said inf == inf).
        if (isinstance(a, float) and not math.isfinite(a)) \
                or (isinstance(b, float)
                    and not math.isfinite(b)):
            return False
        if isinstance(a, dict) and isinstance(b, dict):
            if a.keys() != b.keys():
                return False
            pair = (id(a), id(b))
            if pair not in seen:
                seen.add(pair)
                stack.extend((a[k], b[k]) for k in a)
            continue
        if isinstance(a, (list, tuple)) \
                and isinstance(b, (list, tuple)):
            if len(a) != len(b):
                return False
            pair = (id(a), id(b))
            if pair not in seen:
                seen.add(pair)
                stack.extend(zip(a, b))
            continue
        if type(a) is not type(b) and not (
                isinstance(a, (int, float))
                and isinstance(b, (int, float))):
            return False
        if a != b:
            return False
    return True


def _split_json_key(key: str) -> list:
    """Split a dot-path on unescaped dots: 'a\\.b.c' -> ['a.b', 'c'],
    so keys that literally contain a dot stay addressable."""
    parts, buf, i = [], [], 0
    while i < len(key):
        ch = key[i]
        if ch == "\\" and i + 1 < len(key) and key[i + 1] in ".\\":
            buf.append(key[i + 1])
            i += 2
        elif ch == ".":
            parts.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1
    parts.append("".join(buf))
    return parts


def _json_lookup(data, key: str):
    """Dot-path lookup: a.b.0.c (\\ . escapes a literal dot in a key,
    negative indexes count from the end); _MISSING when absent."""
    current = data
    for part in _split_json_key(str(key)):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) \
                and re.fullmatch(r"-?[0-9]+", part):
            # ASCII digits only, bounded length: str.isdigit() also
            # accepts '²' (int() then raises) and '٣' (int() == 3,
            # a non-ASCII spelling of an index), and int() on a
            # 5000-digit part raises past the digit cap. An index
            # with >18 digits is out of range for any real list.
            if len(part.lstrip("-")) > 18:
                return _MISSING
            idx = int(part)
            if -len(current) <= idx < len(current):
                current = current[idx]
            else:
                return _MISSING
        else:
            return _MISSING
    return current


def _evidence_value(value):
    """Observed json value for the receipt, size/depth capped.

    Embedding the raw value duplicated a multi-MB document into
    every receipt/bundle, and a deeply nested value (legal JSON
    within the read cap) crashed receipt serialization with
    RecursionError. Small values stay exact; big/deep ones become
    a labelled preview. Iterative walk: no recursion to blow."""
    budget = _TRUNC
    stack = [(value, 0)]
    nodes = 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if nodes > 500 or depth > 50:
            break
        if isinstance(item, str):
            budget -= len(item) + 2
        elif isinstance(item, bool) or item is None \
                or isinstance(item, float):
            budget -= 8
        elif isinstance(item, int):
            if item.bit_length() > 14000:
                break
            budget -= 24
        elif isinstance(item, (list, tuple)):
            if len(item) > 500:
                break
            budget -= 2
            stack.extend((child, depth + 1) for child in item)
        elif isinstance(item, dict):
            if len(item) > 500:
                break
            budget -= 2
            for k, child in item.items():
                budget -= len(str(k)) + 4
                stack.append((child, depth + 1))
        else:
            break
        if budget < 0:
            break
    else:
        return value
    preview = {"_truncated": True, "type": type(value).__name__,
               "preview": _short_repr(value, 500)}
    if isinstance(value, (list, dict, str)):
        preview["length"] = len(value)
    return preview


# PII shapes, validated where a checksum/range exists so an
# ordinary long id or date-shaped number stays readable.
# Mirrors strength._PII_RE (dotted SSN/card, lowercase/dashed
# IBAN, "[at] ... dot ..." email), with two data-surface
# differences. Boundaries are digit-only, not \b: a shape glued
# to a word character ("note_123-45-6789_x", a header or cell
# carrying the identifier as a substring) reconstructs verbatim
# exactly like the glued tokens, but \b never matched there and
# the receipt republished it. And the email local/domain are
# length-bounded (RFC maxima): unbounded, the pattern rescanned
# a megabyte-long field from every position looking for "@".
# Telegram/Bearer/Basic shapes ride the same pass for the same
# glued reason (their \b anchors in the token pattern miss
# "note_123456:AA..._x" / "xBearer ..." on data surfaces).
_DATA_PII_DIGIT_RE = re.compile(
    r"(?P<ssn>(?<!\d)\d{3}[- .]\d{2}[- .]\d{4}(?!\d))"
    r"|(?P<card>(?<!\d)(?:\d[ .-]?){12,18}\d(?!\d))"
    r"|(?P<iban>[A-Za-z]{2}\d{2}(?:[- ]?[A-Za-z0-9]{4}){2,7}"
    r"(?:[- ]?[A-Za-z0-9]{1,3})?)"
    r"|(?P<tg>(?<!\d)\d{6,}:[A-Za-z0-9_-]{30,})"
    r"|(?P<bearer>Bearer\s+)[A-Za-z0-9._-]{16,}"
    r"|(?P<basic>Basic\s+)"
    r"(?=[A-Za-z0-9+/]*[0-9+/=])[A-Za-z0-9+/=]{16,}",
    re.IGNORECASE)
_DATA_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])"
    r"(?P<email>[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\."
    r"[A-Za-z]{2,63})"
    r"|(?<![A-Za-z0-9._%+-])"
    r"(?P<obfemail>[A-Za-z][A-Za-z0-9._%+-]{0,63}"
    r"(?:[._%+-][A-Za-z0-9._%+-]{0,63}|\d[A-Za-z0-9._%+-]{0,63})"
    r"\s*(?:\[at\]|\(at\)|\bat\b)\s*"
    r"[A-Za-z0-9-]{1,63}(?:\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"[A-Za-z0-9-]{1,63})+)",
    re.IGNORECASE)


def _pii_replacement(match):
    """Masked form of a PII candidate, or None to keep it (a
    card-shaped number that fails Luhn/issuer, an SSN with an
    unissued area/group/serial, an IBAN failing mod-97)."""
    groups = match.groupdict()
    if groups.get("tg"):
        return "***"
    if groups.get("bearer"):
        return groups.get("bearer") + "***"
    if groups.get("basic"):
        return groups.get("basic") + "***"
    if groups.get("email"):
        local, _, domain = groups.get("email").partition("@")
        return local[:1] + "***@" + domain
    if groups.get("obfemail"):
        local = re.split(r"\s*(?:\[at\]|\(at\)|\bat\b)\s*",
                         groups.get("obfemail"),
                         flags=re.IGNORECASE)[0]
        return local[:1] + "***@***"
    if groups.get("ssn"):
        area, group, serial = re.split(r"[- .]", groups.get("ssn"))
        if area in ("000", "666") or area >= "900" \
                or group == "00" or serial == "0000":
            return None
        return "***-**-" + serial
    if groups.get("card"):
        digits = re.sub(r"[ .-]", "", groups.get("card"))
        if not 13 <= len(digits) <= 19 or not re.match(
                r"(?:4|5[1-5]|2[2-7]|3[47]|6(?:011|5))", digits):
            return None
        total, double = 0, False
        for ch in reversed(digits):
            digit = int(ch)
            if double:
                digit = digit * 2 - 9 if digit > 4 else digit * 2
            total += digit
            double = not double
        if total % 10:
            return None
        return "***" + digits[-4:]
    compact = re.sub(r"[- ]", "", groups.get("iban")).upper()
    if not 15 <= len(compact) <= 34:
        return None
    rearranged = compact[4:] + compact[:4]
    numeric = "".join(
        str(int(ch, 36)) if ch.isalpha() else ch
        for ch in rearranged)
    if int(numeric) % 97 != 1:
        return None
    return compact[:2] + "**" + compact[-4:]


def _mask_pii_candidates(pattern, text: str) -> str:
    """Mask validated candidates. A candidate that fails its
    checksum/range check first retries shorter prefixes: a
    glued suffix can extend a valid IBAN into a longer invalid
    candidate ("DE89...3000y" reads as a 23-char IBAN failing
    mod-97), and re.sub would keep the whole match and never
    retry the valid prefix inside it."""
    out, pos = [], 0
    while True:
        match = pattern.search(text, pos)
        if match is None:
            break
        replacement = _pii_replacement(match)
        if replacement is None:
            # Overshoot: a glued suffix extended a valid IBAN/
            # card into a longer invalid candidate. Retry
            # shorter prefixes ending at the same start (only
            # near the start of the text, where shown surfaces
            # quote it, so a huge field of invalid candidates
            # does not pay the retry per candidate).
            groups = match.groupdict()
            if match.start() < 65536 and (
                    groups.get("iban") or groups.get("card")):
                for end in range(match.end() - 1,
                                 match.start() + 12, -1):
                    sub = pattern.match(text, match.start(), end)
                    if sub is None or sub.end() != end:
                        continue
                    replacement = _pii_replacement(sub)
                    if replacement is not None:
                        out.append(text[pos:match.start()])
                        out.append(replacement)
                        pos = end
                        break
                else:
                    replacement = None
            if replacement is None:
                # Past the candidate, not one character in:
                # advancing one character rescanned overlapping
                # invalid candidates (a 200KB hex field paid
                # 30x the regex sub it replaced).
                out.append(text[pos:match.end()])
                pos = match.end()
            continue
        out.append(text[pos:match.start()])
        out.append(replacement)
        pos = match.end()
    if not out:
        return text
    out.append(text[pos:])
    return "".join(out)


def _mask_pii_text(text: str) -> str:
    # Gates first: this runs on header names, examples and
    # failures, and a megabyte-long field with no "@", digit or
    # bearer/basic marker must not pay the alternation scan.
    if "@" in text \
            or re.search(r"\[at\]|\(at\)", text, re.IGNORECASE) \
            or (re.search(r"\bat\b", text, re.IGNORECASE)
                and re.search(r"\bdot\b", text, re.IGNORECASE)):
        text = _mask_pii_candidates(_DATA_EMAIL_RE, text)
    if re.search(r"\d|bearer|basic", text, re.IGNORECASE):
        text = _mask_pii_candidates(_DATA_PII_DIGIT_RE, text)
    return text


def _mask_secret_shaped_text(text: str) -> str:
    # Canonical mask lives in strength (compound labels, PII,
    # split/respelled spellings, truncation straddles): the
    # data-cell copy had drifted -- a split token after a word
    # ("note sk-\u200blive...") leaked because its folded view
    # glued the preceding word onto the token boundary, and
    # compound labels (session_id=, otp_code=) never matched.
    if not text:
        return text
    from .strength import mask_secret_shaped
    # Literal PII first: the folded scan drops whitespace, so
    # "mail jane.doe@example.com SSN ..." folded the preceding
    # word into the email local part and ate the space after
    # the domain ("m***@example.comSSN ..."). Masking the
    # literal shapes first keeps word boundaries; the folded
    # pass still catches split/respelled shapes.
    return mask_secret_shaped(_mask_pii_text(text))


def _mask_secret_shaped(value, _depth=0):
    """Copy with secret-shaped substrings masked in every string
    (dict keys included), before any repr truncation can leave a
    usable prefix of a token that starts near the cut. A huge
    string masks an 8KB window only: every caller quotes at
    most a few hundred characters of it (mismatch example,
    duplicate-header list, bounded evidence value), and masking
    a 16MB field whole hung the check in the shaped scan."""
    if isinstance(value, str):
        return _mask_secret_shaped_text(value[:8192])
    if _depth > 55:
        return value
    if isinstance(value, dict):
        return {_mask_secret_shaped(key, _depth + 1)
                if isinstance(key, str) else key:
                _mask_secret_shaped(item, _depth + 1)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask_secret_shaped(item, _depth + 1)
                for item in value]
    return value


def _evidence_column_name(name: str) -> str:
    """Column name bounded for the receipt: non-printable
    characters escaped (a header carrying ESC/BEL must not forge
    terminal output, and "id\\u200b" must not read as a second
    "id" column in the receipt) and length capped (one 2MB
    header name duplicated into columns + null_counts made a
    4MB receipt)."""
    def escape(ch):
        if ch.isprintable():
            return ch
        code = ord(ch)
        if code < 256:
            return f"\\x{code:02x}"
        if code < 65536:
            return f"\\u{code:04x}"
        return f"\\U{code:08x}"
    escaped = "".join(escape(ch) for ch in name)
    if len(escaped) > 200:
        return escaped[:200] + f"...<+{len(escaped) - 200} chars>"
    return escaped
