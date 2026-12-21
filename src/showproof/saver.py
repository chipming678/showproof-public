"""Token saver: save repetition, never proof.

Cached checks are keyed by showproof version + exact check spec +
a fingerprint of every input file the check reads. A changed
input is a different key, so a stale hit is impossible by
construction. Only deterministic, file-backed, side-effect-free
check types are eligible; command/git/url/screenshot/video/
audio/video-score always run (side effects, network, time, or
tool variance). Freshness (max_age) is time-dependent, so any
max_age bound disqualifies the check. Bundle runs disqualify
(evidence copies are side effects a cache hit would skip).

Coverage audit (token/dec20-5): the deterministic types read
more than their headline ``path`` in three places, all now
fingerprinted instead of disqualified -- document
``consistent_values[].files[]`` and ``table_data[].data`` (extra
local files), and a sqlite data file's ``-wal``/``-shm``
sidecars (uncheckpointed rows live there, not in the main
file). Inline text/json specs (direct API only; the claim layer
rejects them as evidence) judge only the spec itself, which the
key already hashes. What still disqualifies: citations (fetches
URLs named in the document), baseline/viewports (screenshot
shapes), url/env/command fields on any type, and a sqlite query
calling a time/random function (its result is a function of the
clock, not of the hashed bytes).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat

from . import __version__

ELIGIBLE = {"file", "text", "json", "document", "data", "image",
            "archive", "diff"}
# Fields that make a check read beyond its named input files, or
# judge something time/network dependent.
_DISQUALIFY_KEYS = ("citations", "url", "baseline", "viewports",
                    "max_age_seconds", "env", "command",
                    "headers_from_env", "chromium_path")
_INPUT_FIELDS = ("path", "before", "after")
# sqlite functions whose result moves while the file bytes stand
# still. A query using one is freshness by another name.
_SQLITE_NONDET = re.compile(
    r"\b(random|randomblob|date|time|datetime|julianday|strftime"
    r"|unixepoch|timediff)\s*\(|\bcurrent_(date|time|timestamp)\b",
    re.IGNORECASE)


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _input_fingerprint(resolved):
    """Fingerprint one input path without ever opening a
    non-regular file.

    The old key hashed whatever ``path`` named and recorded
    "MISSING" on any OSError: a FIFO blocked the open forever,
    /dev/zero hashed forever, and missing / directory / FIFO /
    unreadable all shared one key, so a kind change rode a stale
    hit (wrong evidence, wrong failure reason). Kind, symlink
    target, and -- for regular files only -- content hash now
    separate every state a runner can distinguish. A directory's
    contents are not fingerprinted: no eligible runner reads
    them, it judges the kind alone.
    """
    try:
        lst = os.lstat(resolved)
    except OSError:
        return "missing"
    link = None
    if stat.S_ISLNK(lst.st_mode):
        try:
            link = os.readlink(resolved)
        except OSError:
            link = "?"
    try:
        st = os.stat(resolved)
    except OSError:
        # Broken symlink (or a parent lost search permission):
        # the link target spelling is what evidence records.
        return f"broken-symlink:{link}" if link is not None \
            else "unstatable"
    mode = st.st_mode
    if stat.S_ISREG(mode):
        try:
            digest = _sha256_file(resolved)
        except OSError as exc:
            # Unreadable is not missing: size + permission bits +
            # errno class separate it from every other state.
            return (f"unreadable:{type(exc).__name__}:"
                    f"{st.st_size}:{stat.S_IMODE(mode):o}"
                    f":link={link}")
        return f"file:{digest}:link={link}"
    kind = ("directory" if stat.S_ISDIR(mode) else
            "fifo" if stat.S_ISFIFO(mode) else
            "socket" if stat.S_ISSOCK(mode) else
            "char-device" if stat.S_ISCHR(mode) else
            "block-device" if stat.S_ISBLK(mode) else "other")
    return f"{kind}:link={link}"


def _nested_inputs(check, base_dir):
    """Extra local files a deterministic check reads, as
    [field, resolved, fingerprint] rows, or None when the shape
    is not provably a list of local paths (malformed shapes run
    uncached; the runner fails them deterministically anyway,
    but an unparsed shape must never be assumed file-free)."""
    rows = []

    def add(field, value):
        if not isinstance(value, str) or not value.strip():
            return False
        resolved = os.path.realpath(
            os.path.join(base_dir or ".", value))
        rows.append([field, resolved,
                     _input_fingerprint(resolved)])
        return True

    consistent = check.get("consistent_values")
    if consistent is not None:
        if not isinstance(consistent, list) or not consistent:
            return None
        for entry in consistent:
            files = entry.get("files") \
                if isinstance(entry, dict) else None
            if not isinstance(files, list) or not files:
                return None
            for value in files:
                if not add("consistent_values.files", value):
                    return None
    table_data = check.get("table_data")
    if table_data is not None:
        if not isinstance(table_data, list) or not table_data:
            return None
        for entry in table_data:
            if not isinstance(entry, dict) \
                    or not add("table_data.data",
                               entry.get("data")):
                return None
    return rows


def _sqlite_sidecars(check, base_dir):
    """-wal/-shm fingerprints for a sqlite data check, else [].

    WAL-mode rows not yet checkpointed live in ``<db>-wal``;
    hashing only the main file let a changed database hit a
    stale PASS. Sidecar absence is fingerprinted too, so a wal
    appearing/disappearing is a different key."""
    if check.get("type") != "data" \
            or not isinstance(check.get("path"), str):
        return []
    fmt = check.get("format")
    ext = os.path.splitext(check["path"])[1].lower()
    if fmt != "sqlite" and ext not in (".db", ".sqlite",
                                       ".sqlite3"):
        return []
    resolved = os.path.realpath(
        os.path.join(base_dir or ".", check["path"]))
    return [[f"sqlite{suffix}", resolved + suffix,
             _input_fingerprint(resolved + suffix)]
            for suffix in ("-wal", "-shm")]


def cache_key(check, base_dir, default_max_age=None,
              max_age_ceiling=None, bundle_dir=None):
    """Cache key string, or None when the check must always run."""
    if bundle_dir or default_max_age is not None \
            or max_age_ceiling is not None:
        return None
    if not isinstance(check, dict) \
            or check.get("type") not in ELIGIBLE:
        return None
    if any(check.get(k) is not None for k in _DISQUALIFY_KEYS):
        return None
    query = check.get("query")
    if query is not None and (not isinstance(query, str)
                              or _SQLITE_NONDET.search(query)):
        return None
    inputs = []
    for field in _INPUT_FIELDS:
        value = check.get(field)
        if isinstance(value, str) and value:
            resolved = os.path.realpath(
                os.path.join(base_dir or ".", value))
            inputs.append([field, resolved,
                           _input_fingerprint(resolved)])
    nested = _nested_inputs(check, base_dir)
    if nested is None:
        return None
    inputs.extend(nested)
    inputs.extend(_sqlite_sidecars(check, base_dir))
    if not inputs:
        # Inline text/json judge the spec alone (already in the
        # key); every other eligible type without a path is a
        # malformed shape the runner rejects -- never cache it.
        inline = (check.get("type") == "text"
                  and isinstance(check.get("text"), str)) or (
                      check.get("type") == "json"
                      and "data" in check)
        if not inline:
            return None
    payload = json.dumps(
        {"version": __version__, "check": check, "inputs": inputs},
        sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def _cache_path(cache_dir, key):
    return os.path.join(cache_dir, key + ".json")


def load_cached(cache_dir, key):
    if not cache_dir or not key:
        return None
    try:
        with open(_cache_path(cache_dir, key),
                  encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    # The entry must name the key it was stored under: a PASS
    # entry copied over another check's filename (stale-cache
    # swap) is a miss, not proof. Entries written before key
    # binding have no key and simply miss once.
    if not isinstance(data, dict) \
            or data.get("version") != __version__ \
            or data.get("key") != key \
            or not isinstance(data.get("passed"), bool) \
            or not isinstance(data.get("failures"), list) \
            or not all(isinstance(f, str)
                       for f in data["failures"]) \
            or not isinstance(data.get("evidence"), dict):
        return None
    return data


def store_cached(cache_dir, key, result):
    if not cache_dir or not key:
        return
    try:
        os.makedirs(cache_dir, exist_ok=True)
        tmp = _cache_path(cache_dir, key) + f".tmp{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": __version__, "key": key,
                       "passed": bool(result.passed),
                       "failures": list(result.failures),
                       "evidence": result.evidence},
                      fh, default=str)
        os.replace(tmp, _cache_path(cache_dir, key))
    except OSError:
        pass  # cache is an optimization; never fail proof for it


def cache_report(results):
    """Token-saver cache hit report for the receipt, or None.

    Derived from the per-check evidence markers run_checks
    leaves in saver mode (cached True = hit, False = eligible
    miss). Silent when the saver never engaged -- no markers,
    no report, so a plain receipt is unchanged. Ineligible
    checks (command/git/url/...) are total minus eligible:
    they always ran, and the report says how many that was
    instead of implying the cache covered everything.
    """
    hits = misses = 0
    for result in results or []:
        evidence = result.get("evidence") \
            if isinstance(result, dict) else None
        cached = evidence.get("cached") \
            if isinstance(evidence, dict) else None
        if cached is True:
            hits += 1
        elif cached is False:
            misses += 1
    eligible = hits + misses
    if not eligible:
        return None
    return {"hits": hits, "misses": misses,
            "eligible": eligible, "total": len(results),
            "hit_rate": round(hits / eligible, 3)}


def default_cache_dir():
    return os.environ.get("SHOWPROOF_CACHE_DIR") or os.path.join(
        ".showproof", "cache")


def saver_enabled(flag):
    if flag:
        return True
    return os.environ.get("SHOWPROOF_TOKEN_SAVER", "").lower() \
        in ("1", "true", "yes")


def saver_stdout_mode(payload):
    """True when a compact payload came from a token-saver run.

    The saver always saves the full receipt file (and the CLI
    prints its path after the compact stdout), so saver stdout
    may point at that file instead of repeating what it holds
    verbatim -- that repetition is what made saver stdout
    LARGER than plain --compact, which saves no receipt.
    Detected from the cache report a saver run leaves in the
    payload (eligible checks carry cached markers), or from
    the env default that turns the saver on. A saver run with
    no cache-eligible check and no env default is not detected
    here; it renders the plain compact head.
    """
    if isinstance(payload, dict) \
            and payload.get("cache") is not None:
        return True
    return saver_enabled(False)
