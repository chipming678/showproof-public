"""Verdict rendering: terminal, JSON, and an HTML evidence bundle.

A result is a dict: {type, name, status, detail, evidence}
status is "pass", "fail", or "error". evidence may be a path string,
a dict (optionally with a "path" key), a list, or any JSON-able value.
File evidence is copied into the bundle so the receipt stays valid
after the original files move.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
import os
import re
import stat as _stat
import sys
import time

# html / shutil / urllib.parse / .strength are imported inside the
# functions that use them: this module is loaded by history (every
# `log` and every recorded verdict), and those four pull
# html.entities, lzma/bz2, ipaddress and ast/shlex respectively --
# none of which a plain log read or terminal verdict needs.

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
# Evidence keys that may hold a file worth copying into the bundle.
# contact_sheet may be a path or a nested evidence dict with a "path".
EVIDENCE_FILE_KEYS = ("path", "file", "image", "frame", "screenshot",
                      "bundle_copy", "contact_sheet", "contact-sheet",
                      "thumbnail", "poster")
# Images bigger than this are linked (download) instead of embedded:
# a 100 MB PNG in an <img> makes the receipt unopenable, and the file
# is in the bundle either way.
MAX_EMBED_BYTES = 10 * 1024 * 1024
# Bundle index.html card budget: markdown receipts cap at
# ~950KB, but the HTML page rendered every card whole -- a
# 10,000-check claim (the claim cap) with capped detail/raw
# evidence per card made a >200MB page no browser opens.
# Past the budget FAIL/ERROR cards are kept first (claim order
# within each class) with an honest omission note; verdict,
# counts and receipt.json stay complete.
BUNDLE_HTML_CARDS_MAX_CHARS = 8_000_000
# Receipt schema version, recorded in every summary (bundle
# receipt.json and --json alike, which compare treats as the same
# format): a reader meeting a future receipt can tell which shape
# it is parsing instead of guessing from which keys happen to be
# present. Bump only on a breaking shape change; additive keys
# keep the version.
RECEIPT_VERSION = 1
# Light mode (`check --light`, cli.py): a tiny low-risk preset
# -- exactly 2 checks (file + command, >=3 declared test
# cases), compact receipt, verified red/green, and a
# proof-strength gate of exactly 50 --
# explicitly NOT full proof. The CLI marks the run by setting
# ``_light_mode`` on the claim dict (private run state like
# ``_drift_warnings``; claim_hash excludes ``_`` keys and a claim
# file cannot set it), and every emitter below labels the
# receipt from that one mark, so no format can present a light
# PASS as a full one. Full receipts carry no ``mode`` key.
LIGHT_NON_CLAIM = (
    "Light mode (tiny low-risk check only, strength gate 50, "
    "red/green vs pre-fix git version): "
    "not full proof -- visual, release, security, multi-file "
    "or uncertain work needs the full route (gate 80); run a "
    "full `showproof check` without --light before claiming "
    "the work done.")


def _is_light(claim) -> bool:
    return isinstance(claim, dict) \
        and claim.get("_light_mode") is True


def _light_suffix(summary) -> str:
    """Verdict-line label for light receipts, else empty."""
    return (" (light mode, not full proof)"
            if summary.get("mode") == "light" else "")


# Prove route (`showproof prove`, cli.py): one command runs the
# full route -- lint, then interrogate, then check -- and writes
# the receipt itself, so the verdict an agent quotes is always
# tool-written, never typed. The CLI marks the run with the
# private ``_prove_route`` key (same pattern as ``_light_mode``:
# claim_hash excludes ``_`` keys, a claim file cannot set it) and
# summarize() copies a strictly-shaped subset into the receipt
# as ``route``. A plain `check` receipt carries no ``route``.
# The shape is validated field by field: at the API level a
# forged ``_prove_route`` can at worst label its own receipt,
# never flip a verdict (verdict/counts are recomputed here).
_PROVE_STAGES = ("lint", "interrogate", "check")


def _prove_route(claim):
    raw = claim.get("_prove_route") if isinstance(claim, dict) \
        else None
    if not isinstance(raw, dict) \
            or raw.get("command") != "prove":
        return None
    stages = raw.get("stages")
    if not isinstance(stages, dict):
        return None
    clean_stages = {}
    for name in _PROVE_STAGES:
        stage = stages.get(name)
        if not isinstance(stage, dict) \
                or stage.get("status") not in (
                    "pass", "fail", "skipped"):
            continue
        clean = {"status": stage["status"]}
        for key in ("errors", "warnings", "risks",
                    "attacks_run", "attacks_survived",
                    "passed", "total",
                    "consecutive_failures"):
            value = stage.get(key)
            if isinstance(value, int) \
                    and not isinstance(value, bool) \
                    and 0 <= value <= 1_000_000:
                clean[key] = value
        if stage.get("warn_cap_only") is True:
            clean["warn_cap_only"] = True
        detail = stage.get("detail")
        if isinstance(detail, str) and detail:
            clean["detail"] = detail[:500]
        clean_stages[name] = clean
    if not clean_stages:
        return None
    route = {"command": "prove", "stages": clean_stages}
    gate = raw.get("min_strength")
    if isinstance(gate, (int, float)) \
            and not isinstance(gate, bool) \
            and math.isfinite(gate) and 0 <= gate <= 100:
        route["min_strength"] = gate
    return route


# Extensions _safe_dest_name restores after a secret scrub eats
# them with the credential value (see there).
_DEST_KEEP_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg",
    ".tif", ".tiff", ".avif", ".heic", ".ico", ".mp4", ".mov",
    ".webm", ".mkv", ".mp3", ".wav", ".ogg", ".flac", ".m4a",
    ".pdf", ".txt", ".md", ".json", ".csv", ".tsv", ".xml",
    ".html", ".htm", ".log", ".zip", ".tar", ".gz", ".docx",
    ".xlsx", ".pptx", ".odt"})
# GitHub rejects job summaries over 1MB; a claim with thousands of
# checks (each detail cell capped at ~2k chars) blew past that and
# the whole summary was lost. Both markdown emitters cap their
# output under this, FAIL/ERROR rows first, with an honest
# truncation note -- verdict and counts stay complete.
GITHUB_SUMMARY_MAX_BYTES = 950_000
MARKDOWN_RECEIPT_MAX_BYTES = 950_000
_MAX_RAW_CHARS = 20000
# Per-string echo cap for every report surface. Claim load caps
# metadata (4096) and check names (1024), but path/command/url/
# needle strings are deliberately uncapped at load: a long needle
# or command is still judged in full, and claim_hash covers the
# real claim. What must not happen is the echo: one 200KB path
# rode into the generated name, the detail, and several evidence
# fields, making an ~800KB receipt (doubled again over MCP as
# text + structuredContent). 4096 keeps every existing emitter
# cap's output byte-identical (stdout/file text 2000, detail
# 4000, task metadata 4096) and bounds only the unbounded echo.
# The cap lives at the report choke points (summarize() for a
# fresh verdict, _scrub_untrusted_obj() for a forged/old receipt
# or history entry re-emitted by compare/log/trend), never at
# claim load alone: a forged receipt never passed claim load.
MAX_ECHO_CHARS = 4096
_ECHO_MARKER_RE = re.compile(
    r" … \[truncated, (\d+) chars total, "
    r"sha256:([0-9a-f]{16})\]$")
_RESERVED_STEMS = {"con", "prn", "aux", "nul"} | {
    f"{p}{n}" for p in ("com", "lpt") for n in range(1, 10)}
# Bidi/format controls that visually reorder or hide text
# (U+202E filename spoofing and friends), plus the other
# invisible format characters a display string can hide behind:
# soft hyphen, combining grapheme joiner, Mongolian vowel
# separator, the deprecated U+206A-U+206F bidi controls,
# interlinear annotation anchors (text between them can vanish
# in annotation-aware renderers), and tag characters (invisible
# ASCII smuggling). ZWNJ/ZWJ stay legal: they are load-bearing
# in real scripts and emoji sequences.
_BIDI_RE = re.compile(
    "[\u00ad\u034f\u061c\u180e\u200b\u200e\u200f\u202a-\u202e"
    "\u2060\u2066-\u206f\ufeff\ufff9-\ufffb"
    "\U000e0001\U000e0020-\U000e007f]")
# Controls/DEL/C1/surrogates a markdown cell cannot carry.
# U+2028/U+2029 too: not C0, but renderers break the line there,
# so a task/detail carrying one forged a heading or table row
# inside the job summary (loop247).
_MD_CONTROL_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\\ud800-\\udfff\u2028\u2029]")
# Characters a bundle destination name cannot carry: controls,
# DEL/C1, Windows-illegal punctuation, bidi format controls,
# lone surrogates (an invalid-UTF-8 evidence name crashed the
# length cap's UTF-8 encode), and the line/paragraph separators.
_DEST_UNSAFE_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f<>:\"/\\\\|?*\\ud800-\\udfff\u2028\u2029"
    "\u00ad\u034f\u061c\u180e\u200b\u200e\u200f\u202a-\u202e"
    "\u2060\u2066-\u206f\ufeff\ufff9-\ufffb"
    "\U000e0001\U000e0020-\U000e007f]")
# A check cannot honestly take longer than this (~31 years);
# larger values are a broken timer / hostile API result, and an
# uncapped sum overflowed to inf, which turned receipt.json's
# duration_seconds into the string "inf" (schema break) and the
# terminal banner into a 309-digit number.
MAX_DURATION_SECONDS = 1_000_000_000.0


_DISPLAY_CONTROL_RE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _strip_bidi(text: str) -> str:
    """Display text without bidi/format controls or raw C0/C1
    controls (tab/newline stay: raw evidence is a <pre>). An ESC
    or NUL in a task/name/detail rendered invisibly in the
    bundle page while receipt.md stripped it and the terminal
    escaped it -- one receipt, three readings."""
    return _DISPLAY_CONTROL_RE.sub("", _BIDI_RE.sub("", text))


def _status_of(result: dict) -> str:
    """pass/fail/error, with anything else read as error: an
    unknown status is not a pass, and machine formats (JUnit,
    SARIF) must not let it read as one. Exact match, like
    verdict(): "PASS" upper-case is unknown, not a pass --
    the HTML card used to lower-case it into a PASS pill
    under a FAIL banner."""
    status = result.get("status")
    return status if status in ("pass", "fail", "error") else "error"


def _display_type(result: dict) -> str:
    """Check type safe to print in a shared report.

    Real types are short slugs and pass through unchanged. A
    hostile/API type ("/home/alice/token=...") rode verbatim
    into the bundle HTML ctype, the JUnit classname and the
    SARIF ruleId/checkType -- the three emitters that did not
    redact it -- leaking the path and the labelled secret.
    Anything non-slug becomes a slug of its redacted form plus
    a hash of the raw value, so distinct hostile types stay
    distinct rules without carrying their payload."""
    raw = str(result.get("type") or "check")
    # A slug can still BE a token ("sk-live-..." is slug-shaped,
    # and glued "file<sk-...>" has no word boundary for the
    # shape mask): any token-prefix core degrades to a hash.
    lowered = raw.lower()
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", raw) \
            and not any(core in lowered for core in (
                "sk-", "sk_", "rk_", "whsec_", "aiza", "glpat-",
                "npm_", "pypi-", "hf_", "shpat_", "sg.", "ghp_",
                "gho_", "ghu_", "ghs_", "ghr_", "github_pat_",
                "akia", "asia", "xox", "eyj", "ya29.",
                "age-secret-key", "gsk_", "xai-", "pplx-",
                "dop_v1_", "sq0", "r8_", "token=", "secret=",
                "password=", "api_key", "apikey")):
        return raw
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-",
                  redact_text(raw)).strip("-._")[:48] or "check"
    if any(core in slug.lower() for core in (
            "sk-", "ghp_", "github_pat_", "akia", "asia", "xox",
            "eyj", "whsec_", "glpat-", "aiza")):
        slug = "check"
    digest = hashlib.sha256(
        raw.encode("utf-8", "replace")).hexdigest()[:8]
    return f"{slug}-{digest}"


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    # A string already echo-bounded by summarize() carries its
    # true length in the marker this cut removes: reporting the
    # bounded length instead ("4155 chars total" for a 100k task
    # in the HTML title/h1/card) understated what was cut.
    marker = _ECHO_MARKER_RE.search(text)
    total = int(marker.group(1)) if marker else len(text)
    return text[:limit].rstrip() + f" … [truncated, {total} chars total]"


def _bound_echo(obj, limit: int = MAX_ECHO_CHARS, _depth=0,
                _seen=frozenset()):
    """Copy with every string (keys included) bounded to `limit`
    chars plus a truncation marker carrying the exact original
    length and a sha256 prefix of the full string, so two values
    sharing a 4096-char prefix stay distinct (check identity in
    compare/trend, SARIF fingerprints, dict keys) and the reader
    can tell a cut echo from a short value. Strings at or under
    the limit pass through byte-identical, and an unchanged
    container is returned as-is (summarize() aliasing preserved).
    Idempotent: an already-bounded string is left alone, so the
    summarize -> MCP wire and history -> log passes do not
    re-truncate their own marker. Callers scrub secrets/paths
    first where they can; where redaction runs after (terminal,
    JSON, bundle), a labelled secret straddling the cut still
    redacts, because the label and a value prefix survive."""
    if isinstance(obj, str):
        if len(obj) <= limit:
            return obj
        marker = _ECHO_MARKER_RE.search(obj)
        if marker and int(marker.group(1)) > limit \
                and len(obj) <= limit + 64:
            return obj  # already bounded by an earlier pass
        digest = hashlib.sha256(
            obj.encode("utf-8", "replace")).hexdigest()[:16]
        return (obj[:limit]
                + f" … [truncated, {len(obj)} chars total, "
                  f"sha256:{digest}]")
    if _depth > 20:
        # Mirrors _redact_paths/_json_safe: deeper nesting is
        # already placeholdered by the JSON emitters.
        return obj
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return obj
        seen = _seen | {id(obj)}
        out = {}
        changed = False
        for key, value in obj.items():
            shown_key = _bound_echo(key, limit, _depth + 1, seen) \
                if isinstance(key, str) else key
            shown_value = _bound_echo(value, limit, _depth + 1,
                                      seen)
            if shown_key is not key or shown_value is not value:
                changed = True
            if shown_key in out:
                # Distinct keys colliding after the cut (same
                # prefix, length, and hash prefix): keep both
                # addressable instead of dropping one.
                n = 2
                while f"{shown_key} ({n})" in out:
                    n += 1
                shown_key = f"{shown_key} ({n})"
                changed = True
            out[shown_key] = shown_value
        return out if changed else obj
    if isinstance(obj, (list, tuple)):
        if id(obj) in _seen:
            return obj
        seen = _seen | {id(obj)}
        out = [_bound_echo(value, limit, _depth + 1, seen)
               for value in obj]
        if all(new is old for new, old in zip(out, obj)):
            return obj
        return out
    return obj


def _human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _url_path(rel: str) -> str:
    """Bundle-relative path as a URL: percent-encode each segment so
    names with spaces, '#', '?', '%' or non-ASCII still resolve.
    Lone surrogates (invalid-UTF-8 names) become U+FFFD first:
    quote() encodes strict UTF-8 and crashed on them."""
    from urllib.parse import quote
    return "/".join(quote(_strip_surrogates(seg), safe="-._~")
                    for seg in rel.replace(os.sep, "/").split("/"))


# Raw/escaped spelling on purpose: the pattern text itself must
# stay UTF-8-encodable (a literal surrogate in the pattern
# crashed pytest collection on py3.13); re parses the \u
# escapes to the same U+D800-U+DFFF range.
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _strip_surrogates(text: str) -> str:
    """Lone surrogates become U+FFFD: they are not valid Unicode
    text, cannot be encoded as UTF-8, and json.dumps would emit
    them as "\\ud800" escapes that strict JSON readers (including
    showproof's own claim/evidence parsers) reject."""
    return _SURROGATE_RE.sub("\ufffd", text)


def _json_safe(obj, _seen=None, _depth=0):
    """JSON-able copy: cycles/deep nesting/non-JSON values become
    placeholder strings instead of crashing the receipt."""
    if isinstance(obj, float) and not math.isfinite(obj):
        # Infinity/NaN are not JSON: a receipt carrying them is
        # unparseable by strict readers (jq, other languages).
        return str(obj)
    if isinstance(obj, str):
        return _strip_surrogates(obj)
    if isinstance(obj, int) and not isinstance(obj, bool) \
            and obj.bit_length() > 13_000:
        # Past Python's int<->str digit limit json.dumps raises
        # ValueError, and the fallback re-dumped the same int:
        # one huge evidence integer crashed every emitter. A
        # hashed placeholder keeps distinct values distinct.
        raw = obj.to_bytes((obj.bit_length() + 8) // 8, "little",
                           signed=True)
        return ("[integer too large for JSON: sha256:"
                + hashlib.sha256(raw).hexdigest()[:16] + "]")
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if _depth > 20:
        return "[nested too deep]"
    _seen = _seen if _seen is not None else set()
    if isinstance(obj, (dict, list, tuple)):
        if id(obj) in _seen:
            return "[circular reference]"
        _seen = _seen | {id(obj)}
        if isinstance(obj, dict):
            return {_strip_surrogates(
                        k if isinstance(k, str)
                        else "true" if k is True
                        else "false" if k is False
                        else "null" if k is None
                        else _json_safe(k, _seen, _depth + 1)
                        if isinstance(k, int)
                        and not isinstance(k, bool)
                        and k.bit_length() > 13_000
                        else str(k)):
                    _json_safe(v, _seen, _depth + 1)
                    for k, v in obj.items()}
        return [_json_safe(v, _seen, _depth + 1) for v in obj]
    return _strip_surrogates(_truncate(str(obj), 500))


def _contains_surrogate(obj) -> bool:
    """Any lone surrogate in a string/key (or a default=str value)?

    Iterative and cycle-safe; an absurdly large graph routes via
    _json_safe anyway rather than scanning forever."""
    seen = set()
    stack = [obj]
    nodes = 0
    while stack:
        value = stack.pop()
        nodes += 1
        if nodes > 100_000:
            return True
        if isinstance(value, str):
            if _SURROGATE_RE.search(value):
                return True
        elif isinstance(value, (dict, list, tuple)):
            if id(value) in seen:
                continue
            seen.add(id(value))
            if isinstance(value, dict):
                stack.extend(value.keys())
                stack.extend(value.values())
            else:
                stack.extend(value)
        elif value is not None and not isinstance(
                value, (bool, int, float)):
            try:
                text = str(value)
            except Exception:
                return True
            if _SURROGATE_RE.search(text):
                return True
    return False


def _safe_json_dumps(obj, indent=2) -> str:
    # Surrogate-bearing data reaches emitters via legacy/direct-API
    # results even though claim files reject it at load; sanitize
    # (U+FFFD) instead of emitting "\\ud800" escapes or crashing
    # the UTF-8 write of a PASS receipt.
    if _contains_surrogate(obj):
        return json.dumps(_json_safe(obj), indent=indent,
                          allow_nan=False)
    try:
        return json.dumps(obj, indent=indent, default=str,
                          allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        return json.dumps(_json_safe(obj), indent=indent,
                          allow_nan=False)


# ------------------------------------------------------ path redaction --
# Receipts get shared (PR comments, uploaded bundles, CI summaries,
# committed history), so no emitter may carry a local absolute path:
# it leaks the author's home directory / sibling project names and is
# a broken link on the reader's machine anyway. The rule everywhere:
# a path inside the working directory is shown working-directory-
# relative (that plus the claim location still identifies the exact
# artifact), a path outside it degrades to the bare file name, and a
# directory outside it to a placeholder (its name alone can be the
# private project). Copied bundle evidence becomes its bundle-
# relative path. There is no opt-out flag: a receipt that needs the
# raw path can be re-derived locally from the claim.

# Evidence/report keys whose string value IS a path (not prose), so a
# relative value escaping the cwd ("../../sibling/x.mp4") is also
# degraded instead of naming what sits next to the project. "claim"
# and "target" are deliberately absent: in some payloads they hold
# prose/command text, which prose redaction handles instead.
_PATH_KEYS = frozenset({
    "path", "path_b", "resolved_path", "file", "image", "frame",
    "screenshot", "sheet", "diff_image", "stamped", "bundle_copy",
    "contact_sheet", "contact-sheet", "thumbnail", "poster",
    "before", "after", "source", "claim_file",
    "fixed_claim_file", "fixed_path", "evidence_bundle", "font",
    "origin", "output", "includes", "cwd", "directory",
    "base_dir", "bundle_dir", "history_file", "chromium_path",
})
_DIR_KEYS = frozenset({"cwd", "directory", "base_dir", "bundle_dir"})
_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]|^\\\\")
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
# Absolute paths embedded in prose (detail lines, error messages,
# command output tails). The lookbehind keeps URL paths
# (https://host/a/b), fractions (1/2) and words (and/or) intact:
# a real path token starts after whitespace/quote/punctuation.
# Segment charset is deliberately filename-like: a looser class
# mangled prose such as closing tags (</b>) and regexes (/^# /).
# A segment may start with a dot (.github, .showproof, .venv):
# without that, "/home/u/proj/.github/x" matched only up to "proj"
# and the receipt showed the mangled "proj.github/x".
_SEG = r"\.?[\w@%+=~-]+(?:\.[\w@%+=~-]+)*"
_EMBEDDED_POSIX_RE = re.compile(
    r"(?<![\w.:/~%+=<-])/(?:" + _SEG + r"/)*" + _SEG + r"/?")
_EMBEDDED_WINDOWS_RE = re.compile(
    r"(?<![\w.:/~%+=<-])(?:[A-Za-z]:[\\/]|\\\\)[^\s'\"<>()\[\]{}|]+")
_EMBEDDED_HOME_RE = re.compile(
    r"(?<![\w.:/~%+=<-])~[\w.-]*/[^\s'\"<>()\[\]{}|]+")
_FILE_URL_RE = re.compile(r"file://[^\s'\"<>()\[\]{}|]+", re.IGNORECASE)
# A relative path escaping the cwd embedded in prose (a generated
# check label "file: ../sibling-secret/out.txt"): the absolute-path
# patterns above never match it, so the sibling name rode into
# shared receipts. display_path degrades it to the bare file name.
_EMBEDDED_ESCAPING_RE = re.compile(
    r"(?<![\w.:/~%+=<-])(?:\.\./)+" + _SEG +
    r"(?:/" + _SEG + r")*/?")
# Assignment/colon-glued paths: the lookbehind above excludes "="
# and ":" to protect URLs and fractions, so the most realistic
# leak shape of all -- command/env output quoting
# "path=/home/alice/secret/x.txt", "PATH=/usr/bin:/home/alice/bin",
# "--out=~/secret/x", "p=../sibling/x.txt",
# "p=C:\Users\alice\x.txt" -- rode verbatim into every receipt.
# These variants require the "=" (or, for a PATH-style list, ":")
# boundary explicitly and at least two segments with a
# letter-led first segment, so "ratio=/1/2" and a plain
# "https://host/a/b" (colon followed by "//", never "/seg/seg")
# stay intact; a URL query value that IS a local path
# ("?next=/home/alice/x") redacts, which is the point.
_SEG_ALPHA = r"\.?[A-Za-z_][\w@%+=~-]*(?:\.[\w@%+=~-]+)*"
_ASSIGN_POSIX_RE = re.compile(
    r"(?<=[=:])/" + _SEG_ALPHA + r"(?:/" + _SEG + r")+/?")
_ASSIGN_WINDOWS_RE = re.compile(
    r"(?<==)(?:[A-Za-z]:[\\/]|\\\\)[^\s'\"<>()\[\]{}|]+")
_ASSIGN_HOME_RE = re.compile(
    r"(?<==)~[\w.-]*/[^\s'\"<>()\[\]{}|]+")
_ASSIGN_ESCAPING_RE = re.compile(
    r"(?<==)(?:\.\./)+" + _SEG + r"(?:/" + _SEG + r")*/?")
# Angle-bracketed paths ("</home/alice/secret/x.txt>", the shape
# logs and markdown autolinks use): the embedded patterns exclude
# "<" to protect closing tags (</b>), so the whole path rode
# verbatim. Requiring an internal separator keeps </b> prose.
_ANGLE_POSIX_RE = re.compile(
    r"(?<=<)/" + _SEG_ALPHA + r"(?:/" + _SEG + r")+/?(?=>)")
_ANGLE_WINDOWS_RE = re.compile(
    r"(?<=<)(?:[A-Za-z]:[\\/]|\\\\)[^\s'\"<>()\[\]{}|]+(?=>)")
_ANGLE_HOME_RE = re.compile(
    r"(?<=<)~[\w.-]*/[^\s'\"<>()\[\]{}|]+(?=>)")
_ANGLE_ESCAPING_RE = re.compile(
    r"(?<=<)(?:(?:\.\./)+|(?:\.\.\\)+)" + _SEG +
    r"(?:[/\\]" + _SEG + r")*[/\\]?(?=>)")
# Windows-spelled escaping relatives in prose
# ("..\sibling-secret\x.txt"): the escaping pattern knew only
# forward slashes, so a quoted Windows path named the sibling.
_EMBEDDED_WIN_ESCAPING_RE = re.compile(
    r"(?<![\w.:/~%+=<\\-])(?:\.\.\\)+" + _SEG +
    r"(?:\\" + _SEG + r")*\\?")
_ASSIGN_WIN_ESCAPING_RE = re.compile(
    r"(?<==)(?:\.\.\\)+" + _SEG + r"(?:\\" + _SEG + r")*\\?")
# Prefixed escaping relatives ("./../sibling/x", "a/../../sibling/x",
# "evidence/../../secret.txt", windows spellings likewise): the
# escaping pattern anchors at "../", so any prefix segment hid the
# escape. Candidates are judged by net depth in redact_text, so an
# in-tree "docs/../README.md" mention is left alone.
_RELATIVE_TOKEN_RE = re.compile(
    r"(?<![\w.:/~%+=<\\-])(?:\./|\.\\)?(?:" + _SEG +
    r"[/\\])*(?:\.\.[/\\])+" + _SEG +
    r"(?:[/\\]" + _SEG + r")*[/\\]?")
# UNC spelled with forward slashes ("//server/share/secret/x"):
# the embedded pattern's lookbehind excludes the second slash.
# A dotless first segment and three segments spare protocol-
# relative URLs ("//cdn.example.com/lib.js").
_UNC_POSIX_RE = re.compile(
    r"(?<![\w.:/~%+=<-])//[A-Za-z_][\w-]*(?:/" + _SEG + r"){2,}/?")
# Respelled separators a reader still reads as a path: fullwidth /
# division / fraction slashes, JSON-escaped "\/", percent-encoded
# "%2F". Three segments and a leading separator spare prose math.
_LOOKALIKE_SLASHES = "／∕⁄"
_LOOKALIKE_PATH_RE = re.compile(
    r"(?<![\w.:/~%+=<-])[/" + _LOOKALIKE_SLASHES + r"]" + _SEG +
    r"(?:[/" + _LOOKALIKE_SLASHES + r"]" + _SEG + r"){2,}")
_ESCAPED_SLASH_PATH_RE = re.compile(
    r"(?:\\/" + _SEG + r"){3,}")
_PERCENT_SLASH_PATH_RE = re.compile(
    r"(?:%2[fF]" + _SEG + r"){3,}")
# Short-flag-glued path ("-o/home/alice/secret/x.txt"): the word
# character before the slash blocked the embedded pattern.
_FLAG_GLUED_RE = re.compile(
    r"(?<=-[A-Za-z])/" + _SEG_ALPHA + r"(?:/" + _SEG + r"){2,}/?")
_TRAILING_PUNCT = ".,;:!?"
# Directory-labelled assignments in prose ("PWD=/home/alice/proj",
# "cwd: /home/alice/proj", "HOME=/home/alice"): the label proves
# the value is a directory, so it takes the directory rule even
# when it does not exist on this machine (a receipt quoted from
# another machine) and has no trailing separator. Without this,
# prose redaction degraded it to the bare project/username.
_DIR_LABEL_RE = re.compile(
    r"(?i)\b(HOME|PWD|OLDPWD|cwd|workdir|working[_ ]directory|"
    r"base_dir|bundle_dir|directory|dir)(\s*[=:]\s*)"
    r"([^\s'\"<>()\[\]{}|]+)")


def _is_path_key(key) -> bool:
    return isinstance(key, str) and (
        key in _PATH_KEYS or key.endswith(("_path", "_file", "_dir")))


def _display_path(path, cwd=None, *, directory=False,
                  _cache=None) -> str:
    """A filesystem path safe to emit in a receipt/report.

    Inside the working directory: cwd-relative ("." for the cwd
    itself). Outside: the bare file name, or "<outside working
    directory>" for a directory (directory=True), whose name alone
    may be a private project. Relative paths that stay inside pass
    through normalised; ones escaping via ".." degrade like absolute
    outside paths. URLs (other than file:) pass through unchanged.
    """
    if not isinstance(path, str) or not path:
        return path
    if _SCHEME_RE.match(path):
        if path.lower().startswith("file://"):
            from urllib.parse import unquote, urlparse
            return display_path(unquote(urlparse(path).path),
                                cwd, directory=directory,
                                _cache=_cache)
        return path
    # A labelled credential in a path segment/file name is scrubbed
    # wherever the path is shown (receipt, SARIF uri, history,
    # error line): display form only, never used to open the file.
    path = _scrub_secrets(path)
    # Respelled separators (fullwidth/division/fraction slashes,
    # JSON-escaped "\/", percent-encoded "%2F") still read as the
    # path they spell: normalise before judging, so a whole-value
    # "／home／alice／x" or SARIF claim path degrades like the
    # plain spelling. Two or more respellings (or a leading one)
    # spare a lone lookalike inside an honest file name.
    if sum(path.count(ch) for ch in _LOOKALIKE_SLASHES) >= 2 \
            or path[:1] in tuple(_LOOKALIKE_SLASHES):
        for ch in _LOOKALIKE_SLASHES:
            path = path.replace(ch, "/")
    if path.count("\\/") >= 2:
        path = path.replace("\\/", "/")
    if len(re.findall(r"%2[fF]", path)) >= 2:
        path = re.sub(r"%2[fF]", "/", path)
    # A trailing separator spells a directory unambiguously: its
    # bare name may be the private project ("/home/alice/secret/"
    # degraded to "secret"), so it takes the directory rule.
    # In-cwd directories still show cwd-relative below.
    if len(path) > 1 and path[-1] in "/\\" \
            and path.rstrip("/\\"):
        directory = True
    # A home directory itself ("/home/alice", "/Users/alice",
    # "C:\\Users\\alice", "~alice") is a directory whose bare
    # name IS the username: "HOME=/home/alice" degraded to
    # "HOME=alice", leaking exactly what redaction exists to
    # hide. Same for a path that exists as a directory on this
    # machine (the receipt is written where the evidence
    # lives): prose cannot spell file-vs-directory, but the
    # filesystem can, and a directory's bare name may be the
    # private project. In-cwd directories still show
    # cwd-relative below.
    _posix = path.replace("\\", "/").rstrip("/")
    if re.fullmatch(r"/(?:home|Users)/[^/]+", _posix) \
            or re.fullmatch(r"[A-Za-z]:/Users/[^/]+", _posix) \
            or _posix in ("/root", "~") \
            or re.fullmatch(r"~[\w.-]+", _posix):
        directory = True
    elif re.match(r"^(?:/(?:home|Users)/[^/]+/|[A-Za-z]:/Users/[^/]+/"
                  r"|/root/|~[^/]*/)", _posix) \
            and "." not in _posix.rsplit("/", 1)[-1]:
        # Bare home descendant with no file extension
        # ("/home/alice/secret-proj" in prose, no label): the
        # bare name IS the private project. A dotted last
        # segment reads as a file and keeps its bare name
        # ("/home/alice/secret/x.txt" -> "x.txt").
        directory = True
    elif not directory and (os.path.isabs(path)
                             or path.startswith("~")
                             or os.path.normpath(path).startswith(
                                 ".." + os.sep)):
        # Only paths that can degrade to a bare name pay the
        # stat; plain in-tree relatives pass through below.
        try:
            if os.path.isdir(os.path.expanduser(path)):
                directory = True
        except (OSError, ValueError):
            pass
    # Windows-spelled escaping relative ("..\sibling\x.txt",
    # "a\..\..\sibling\x.txt") read on POSIX: backslash is a
    # legal POSIX name character, so the relative branch below
    # passed it through whole, sibling name included (SARIF uri).
    if "\\" in path and not _WINDOWS_ABS_RE.match(path):
        parts = [part for part in path.split("\\")
                 if part not in ("", ".")]
        depth = 0
        escapes = False
        for part in parts:
            if part == "..":
                depth -= 1
                escapes = escapes or depth < 0
            else:
                depth += 1
        if escapes:
            if directory:
                return "<outside working directory>"
            return parts[-1] if parts and parts[-1] != ".." \
                else "<outside working directory>"
    if _WINDOWS_ABS_RE.match(path) and os.name != "nt":
        name = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        return "<outside working directory>" if directory \
            else (name or path)
    if path == "~" or path.startswith("~/") \
            or re.match(r"^~[\w.-]+(?:/|$)", path):
        name = path.rstrip("/").rsplit("/", 1)[-1]
        return "<outside working directory>" if directory \
            else (name or path)
    if os.path.normpath(path) in (".", ".."):
        return os.path.normpath(path)
    if not os.path.isabs(path):
        # A relative path that does not escape via ".." is inside
        # the working directory by construction and passes through
        # normalised (the lexical-containment result below) --
        # without a getcwd + two realpaths (an lstat per path
        # component) for every evidence path in every receipt.
        # This is the common case: claims name evidence relative.
        normalised = os.path.normpath(path)
        if normalised != ".." and not normalised.startswith(
                ".." + os.sep):
            return normalised.replace(os.sep, "/")
    try:
        base = os.path.abspath(cwd or os.getcwd())
    except OSError:
        base = os.path.abspath(".")
    absolute = os.path.normpath(
        path if os.path.isabs(path) else os.path.join(base, path))
    relative = _cwd_relative(absolute, base, _cache)
    if relative is not None:
        return relative
    if directory:
        return "<outside working directory>"
    return os.path.basename(absolute) or absolute


def display_path(path, cwd=None, *, directory=False,
                 _cache=None) -> str:
    """_display_path, memoized within one redact_text call when
    _cache is given: receipt prose repeating one path (command
    output naming the same file hundreds of times) re-paid the
    secret scrub, respelling scans and realpath lstats per
    occurrence (~2.5ms each). The cache lives for one call, so
    filesystem state is read once per distinct path."""
    if _cache is None or not isinstance(path, str):
        return _display_path(path, cwd, directory=directory,
                             _cache=_cache)
    key = ("display", path, cwd, directory)
    if key not in _cache:
        _cache[key] = _display_path(
            path, cwd, directory=directory, _cache=_cache)
    return _cache[key]


def shell_quote_path(path: str, os_name=None) -> str:
    """A shown path as a copy-pasteable shell argument.

    Next-step hints ("then: showproof check <path>") are copied
    verbatim by first-time users; a claim in a spaced directory
    ("my proj/claim.json") split into two arguments and errored.
    Explain already quoted its hint; init and the directory-error
    hints did not. A leading "-" gets "./" so argparse reads a
    path, not flags. Manual quoting: shlex is import weight this
    module deliberately avoids.

    Windows (cmd and PowerShell alike) quotes with double
    quotes: single quotes are literal characters to cmd, and
    the backslash in every ``C:\\...`` path fell outside the
    POSIX safe set, so every Windows hint was single-quoted
    and broke when pasted into cmd. A double quote cannot
    appear in a Windows filename, so wrapping is exact.

    Control characters are escaped first (log_safe): quoting
    alone kept a literal newline inside the quotes, so a claim
    named "evil\\n::error::forged.claim.json" forged a GitHub
    workflow command at a line start in the check/lint/
    interrogate next: hint. Exact copy-paste is sacrificed
    only for control-character names, which no log may carry
    raw anyway."""
    path = log_safe(path)
    if path.startswith("-"):
        path = "./" + path
    if (os.name if os_name is None else os_name) == "nt":
        if path and re.fullmatch(
                r"[A-Za-z0-9_@%+=:,./\\\\-]+", path):
            return path
        return '"' + path.replace('"', '\\"') + '"'
    if path and re.fullmatch(r"[A-Za-z0-9_@%+=:,./-]+", path):
        return path
    return "'" + path.replace("'", "'\\''") + "'"


def _cwd_relative(absolute: str, base: str,
                  _cache=None) -> str | None:
    """absolute as cwd-relative if inside base, else None.

    Lexical containment first (a symlink inside the cwd is shown by
    where the claim pointed), then realpath containment (the cwd
    itself reached through a symlink, e.g. /tmp -> /private/tmp)."""
    # Lazy: building the pair tuple up front realpath()ed both
    # paths (lstat per component) even when lexical containment
    # already answered, which is nearly always.
    candidate, root = absolute, base
    for _ in range(2):
        if candidate == root:
            return "."
        if candidate.startswith(root.rstrip(os.sep) + os.sep):
            return os.path.relpath(candidate, root).replace(os.sep, "/")
        def realpath(value):
            if _cache is None:
                return os.path.realpath(value)
            key = ("realpath", value)
            if key not in _cache:
                _cache[key] = os.path.realpath(value)
            return _cache[key]
        candidate, root = realpath(absolute), realpath(base)
    return None


# Labelled-credential trigger mirroring strength._SECRET_TRIGGER_RE:
# the scrubber itself lives in strength (ast/shlex import weight), so
# it is only loaded when a string actually looks credential-bearing.
# MCP and explain/lint already scrubbed labelled secrets; the bundle
# and every other receipt emitter did not, so a task/detail/evidence
# value carrying "Bearer <token>", a URL password or ?api_key=...
# rode verbatim into the shared receipt.json/index.html/receipt.md.
_SECRET_TRIGGER_RE = re.compile(
    r"token|secret|s3cret|t0ken|passw|p@ssword|passcode|"
    r"passphrase|pwd|otp|totp|mfa|"
    r"pin|cvv|ssn|cred|mnemonic|dsn|recovery|backup|seed|"
    r"api[-_ ]?key|database[-_ ]?url|connection[-_ ]?string|"
    r"account[-_ ]?key|access[-_ ]?key|signing[-_ ]?key|"
    r"encryption[-_ ]?key|master[-_ ]?key|ssh[-_ ]?key|"
    r"license[-_ ]?key|db[-_]?pass|"
    r"auth|credential|private|session|cookie|signature|bearer|"
    r"basic\s|://[^/\s]*@|[?&;#](?:key|code|sig|jwt)="
    # Known-token shapes (mirrors strength's trigger): a bare
    # sk-.../ghp_.../JWT carries no label, so without these the
    # gate never loaded the scrubber and the token rode verbatim
    # into terminal/json/markdown/JUnit/SARIF/bundle/history.
    r"|sk[-_]|rk_|whsec_|AIza|glpat-|npm_|pypi-|hf_|shpat_|SG\.|"
    r"gh[pousr]_|github_pat_|AKIA|(?-i:ASIA)|xox[baprs]-|eyJ|"
    r"ya29\.|(?-i:AGE-SECRET-KEY)|gsk_|xai-|pplx-|dop_v1_|"
    r"sq0(?:atp|csp)-|r8_|xapp-|mfa\.",
    re.IGNORECASE)
_SENSITIVE_KEY_HINT_RE = re.compile(
    r"token|secret|s3cret|t0ken|passw|p@ssword|pwd|otp|totp|mfa|"
    r"pin|cvv|ssn|cred|mnemonic|dsn|recovery|backup|seed|auth|"
    r"credential|session|cookie|signature|key|jwt|bearer|private|"
    r"database|connection", re.IGNORECASE)
# Necessary-condition cores for the trigger (mirrors
# strength._SECRET_TRIGGER_CORES; "pass" also covers the
# passcode/passphrase spellings only strength's trigger names --
# a core hit merely confirms with the exact regex, so a superset
# core is a false alarm, never a verdict change). The bare
# alternation search ran over every receipt string at
# ~0.3us/char; lowered substring scans settle ordinary strings
# first. İ/ı/K/ſ are the only non-ASCII IGNORECASE matches for
# ASCII letters; text carrying one pays the regex as before.
_SECRET_TRIGGER_CORES = (
    "token", "secret", "s3cret", "t0ken", "pass", "p@ssword",
    "pwd", "otp", "mfa", "pin", "cvv", "ssn", "cred",
    "mnemonic", "dsn", "recovery", "backup", "seed",
    "apikey", "api-key", "api_key", "api key",
    "databaseurl", "database-url", "database_url", "database url",
    "connectionstring", "connection-string", "connection_string",
    "connection string", "auth", "private", "session", "cookie",
    "accountkey", "account-key", "account_key", "account key",
    "accesskey", "access-key", "access_key", "access key",
    "signingkey", "signing-key", "signing_key", "signing key",
    "encryptionkey", "encryption-key", "encryption_key",
    "encryption key", "masterkey", "master-key", "master_key",
    "master key", "sshkey", "ssh-key", "ssh_key", "ssh key",
    "licensekey", "license-key", "license_key", "license key",
    "dbpass", "db-pass", "db_pass",
    "signature", "bearer", "basic", "://",
    "key=", "code=", "sig=", "jwt=",
    "sk-", "sk_", "rk_", "whsec_", "aiza", "glpat-", "npm_",
    "pypi-", "hf_", "shpat_", "sg.", "ghp_", "gho_", "ghu_",
    "ghs_", "ghr_", "github_pat_", "akia", "asia", "xox", "eyj",
    "ya29.", "age-secret-key", "gsk_", "xai-", "pplx-",
    "dop_v1_", "sq0", "r8_", "xapp-", "mfa.")


# Every trigger alternative starts at a core occurrence (query
# alternatives one char before their core; "totp" needs its own
# core), so confirmation tries the pattern only there instead
# of rescanning a large string to reach a late trigger word.
_SECRET_TRIGGER_ANCHORS = tuple(
    (core, 1) if core in ("key=", "code=", "sig=", "jwt=")
    else (core, 0) for core in _SECRET_TRIGGER_CORES) \
    + (("totp", 0),)
# Lookahead enumerating every core occurrence (overlaps
# included) for short receipt strings, which otherwise pay one
# substring search per core; no core is a prefix of another, so
# one capture per position is complete (strength's
# _core_occurrence_re makes the same check generically).
_SECRET_TRIGGER_OCCURRENCE_RE = re.compile(
    "(?=(" + "|".join(
        re.escape(core) for core, _ in sorted(
            _SECRET_TRIGGER_ANCHORS, key=lambda kv: -len(kv[0])))
    + "))")
_SECRET_TRIGGER_DELTAS = dict(_SECRET_TRIGGER_ANCHORS)


def _secret_triggered(text: str) -> bool:
    if not text.isascii() and any(
            ch in text for ch in ("İ", "ı", "K", "ſ")):
        return bool(_SECRET_TRIGGER_RE.search(text))
    lowered = text.lower()
    if len(text) <= 96:
        return any(
            match.start() >= _SECRET_TRIGGER_DELTAS[match.group(1)]
            and _SECRET_TRIGGER_RE.match(
                text,
                match.start() - _SECRET_TRIGGER_DELTAS[match.group(1)])
            for match in _SECRET_TRIGGER_OCCURRENCE_RE.finditer(lowered))
    # Each core's next occurrence is cached in a heap and only
    # re-searched once pos passes it: re-finding every core at
    # every anchor made a string dense in one trigger word
    # quadratic (absent cores rescanned to end-of-text per
    # occurrence). Mirrors strength._core_anchored_finditer.
    heap = []
    for index, (core, delta) in enumerate(_SECRET_TRIGGER_ANCHORS):
        at = lowered.find(core, delta)
        if at >= 0:
            heap.append((at - delta, index))
    heapq.heapify(heap)
    pos = 0
    while heap and pos <= len(text):
        while heap and heap[0][0] < pos:
            _, index = heapq.heappop(heap)
            core, delta = _SECRET_TRIGGER_ANCHORS[index]
            at = lowered.find(core, pos + delta)
            if at >= 0:
                heapq.heappush(heap, (at - delta, index))
        if not heap:
            return False
        start = heap[0][0]
        if _SECRET_TRIGGER_RE.match(text, start):
            return True
        pos = start + 1
    return False


# Split/respelled/PII suspicion mirroring strength's fold gate:
# a fullwidth token, an invisible-split token, a whitespace-
# split token or a bare SSN/email carries no ASCII trigger
# substring, so the trigger alone returned it verbatim.
_FOLD_SUSPICIOUS_RE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    "\u00ad\u034f\u0600-\u0605\u061c\u115f\u1160"
    "\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3000\u3164\ufe00-\ufe0f\ufeff\uffa0"
    "\ufff0-\ufffb\U000e0000-\U000e0fff"
    "\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f"
    "\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff"
    "\ufe20-\ufe2f\u017f\u0251\u0299\u0262\u0274\u0280"
    "\u028f\u2c7d\u0370-\u03ff\u0400-\u04ff\u0500-\u052f"
    "\u0530-\u058f\u13a0-\u13ff\u1d00-\u1d2f\u2044\u2212"
    "\u2215\u2010\u2011\u2460-\u24ff\u2c80-\u2cff\ua730"
    "\ua731\uff00-\uff65\U0001d400-\U0001d7ff"
    "\U0001f130-\U0001f189\U0001f1e6-\U0001f1ff]"
    r"|(?i:(?:\b(?:sk|rk|gh[pousr]|github|glpat|npm|pypi|hf|"
    r"shpat|whsec|gsk|xai|pplx|dop_v1|sq0|r8|akia|asia|aiza|"
    r"eyj)[\w.-]*\s+[\w]"
    r"|\b(?:bearer|basic|token|apikey)\s+\S{4,}\s+\S"
    r"|\b(?:password|passphrase|secret|api[-_ ]?key|"
    r"access[-_ ]?key)\s+is\s+\S+\s+\S"
    r"|\b(?:api\s+key|pass\s+word|secret\s+key|"
    r"access\s+key|account\s+key)\s*[:=]"
    r"|\bs\s+k\s*[-_]|\bg\s+h\s*[pousr]\s*_"
    r"|\ba\s+k\s+i\s+a\b|\be\s+y\s+j\b"
    # Split email incl. lookalike @/dot separators, mirroring
    # strength._WS_SPLIT_RE (settle248); the bare lookalike @
    # below covers the glued respelling.
    r"|[\w.+\u2024\ufe52\uff0e\u3002\uff61-]\s+[@\ufe6b\uff20]"
    r"|[@\ufe6b\uff20]\s+[\w-]"
    r"|[\w-]\s+[.\u2024\ufe52\uff0e\u3002\uff61]\s*[\w-]+\s*"
    r"[@\ufe6b\uff20]"
    r"|[\w-][\u2024\ufe52\uff0e]\s+[\w-]+\s*[@\ufe6b\uff20]"
    r"|[@\ufe6b\uff20][\w-]+(?:[.\u2024\ufe52\uff0e\u3002\uff61]"
    r"[\w-]+)*\s+[.\u2024\ufe52\uff0e\u3002\uff61]\s*[\w-]"
    r"|[@\ufe6b\uff20][\w-]+(?:[.\u2024\ufe52\uff0e\u3002\uff61]"
    r"[\w-]+)*[.\u2024\ufe52\uff0e\u3002\uff61]\s+[a-z0-9]"
    r"|(?:\d{2,}\s+){2,}\d"
    r"|://\S*\s+\S*@))"
    r"|\ufe6b"
    r"|@|\[at\]|\(at\)|\d{3}[- .]\d{2}[- .]\d{4}"
    r"|\d{4}[- .]\d{4}|\d{13,}"
    r"|\d{6,}:[A-Za-z0-9_-]{20,}|[A-Za-z]{2}\d{2}[A-Za-z0-9]{11,}")


# Leet/encoded/dotted/spaced label spellings and the word-form
# obfuscated email carry no plain trigger substring (mirrors
# strength._ENCODED_LABEL_MARKERS); the gate must still load the
# scrubber or they ride into every receipt emitter.
_SCRUB_MARKERS = (
    "ap1", "p@ssw0rd", "%5fkey", "&#95;key", "&#x5f;key",
    "\\u005fkey", "key%3", "key&#", "key&equals", "key&colon",
    "token%3", "secret%3", "password%3", "token&#", "secret&#",
    "password&#", "a p i", "t o k e n", "s e c r e t", "p a s s",
    ".key", "/key", ".token", "/token", ".secret", "/secret",
    ".password", "/password")


def _scrub_secrets(text: str) -> str:
    lowered = text.lower()
    if not _secret_triggered(text) \
            and not any(marker in lowered
                        for marker in _SCRUB_MARKERS) \
            and not (" at " in lowered and " dot " in lowered) \
            and not _FOLD_SUSPICIOUS_RE.search(text) \
            and "truncated" not in text:
        return text
    from .strength import redact_secrets
    return redact_secrets(text)


def _is_sensitive_evidence_key(key) -> bool:
    """Credential-named evidence key (env/header/api_key values).

    The bare field name "key" is excluded: a json check records
    which key it looked up under evidence["key"], which is a field
    name, not a credential (same rule as the MCP scrubber)."""
    if not isinstance(key, str) or key.lower() == "key":
        return False
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.\- ]*", key):
        # A path-shaped dict key (".../sibling-secret/out.txt" in
        # evidence_map) is a location, not a credential label; its
        # value is a bundle-relative link, not a secret.
        return False
    if not _SENSITIVE_KEY_HINT_RE.search(key):
        return False
    from .strength import _is_sensitive_key
    return _is_sensitive_key(key)


def _copied_items(copied):
    """(all, plain) copied-evidence items, longest source first.

    redact_text used to re-sort the whole copied map for every
    receipt string and substring-search every source path in
    every string: a bundle with C evidence files and S receipt
    strings paid S sorts + S*C searches, quadratic in bundle
    size. Callers walking a tree compute this once and pass it
    down. `plain` is the subsequence whose source carries no
    slash/backslash -- the only sources that can occur in a
    string with neither. Each item also carries the labelled-
    scrub spelling of its destination: a copy named
    "evidence/api_key=___.png" is already scrubbed, but the
    prose scrub re-reads it as a credential assignment and
    rewrites it to "evidence/api_key=***", a file that does
    not exist, so redact_text restores the real name after."""
    items = tuple(
        (src, dest, _scrub_secrets(dest))
        for src, dest in sorted(
            (copied or {}).items(),
            key=lambda kv: len(kv[0]), reverse=True))
    plain = tuple(kv for kv in items
                  if "/" not in kv[0] and "\\" not in kv[0])
    # Lookup maps for redact_text's large-bundle path: scanning
    # every copied source as a substring of every receipt string
    # is quadratic in evidence count (1200 distinct evidence
    # files: 1.44M substring searches per emitter pass).
    by_src = {src: dest for src, dest, _x in items}
    by_scrubbed = {scrubbed: dest for _s, dest, scrubbed in items
                   if scrubbed != dest}
    return items, plain, frozenset(by_src.values()), \
        (by_src, by_scrubbed)


def _replace_copied(out: str, src: str, dest: str) -> str:
    """Replace prose mentions of copied evidence with its
    bundle path, boundary-aware: a bare source name ("a.txt",
    claim beside its evidence) substring-matched inside the
    bundle path itself, so receipt.json recorded
    "evidence/evidence/a.txt" -- a file that does not exist.
    An occurrence glued to a longer path/name on either side
    ("evidence/a.txt", "xa.txt", "a.txt.bak") is a different
    file and stays; a sentence-final period still counts."""
    parts, start = [], 0
    while True:
        index = out.find(src, start)
        if index < 0:
            parts.append(out[start:])
            return "".join(parts)
        before = out[index - 1] if index else ""
        after_index = index + len(src)
        after = out[after_index] if after_index < len(out) else ""
        after_next = out[after_index + 1] \
            if after_index + 1 < len(out) else ""
        glued = (
            before and (before.isalnum() or before in "_/\\~.-")
            or after and (after.isalnum() or after in "_-/\\")
            or after == "." and (after_next.isalnum()
                                 or after_next == "_"))
        if glued:
            parts.append(out[start:after_index])
        else:
            parts.append(out[start:index])
            parts.append(dest)
        start = after_index


_TOKEN_AFTER_SPACE_RE = re.compile(r" ([^\s'\"<>()\[\]{}|]+)")


def _spaced_candidate_plausible(candidate: str) -> bool:
    """True when a path extended across a space is really one path.

    A directory with a space in its name ("my proj", "Program
    Files") truncated the embedded-path match at the space, so the
    receipt kept the remainder verbatim -- leaking the home prefix
    the match had only partly covered and showing a path relative
    to the wrong base. Extending blindly would eat prose ("see
    /tmp/x and /tmp/y"), so an extension is accepted only when an
    ancestor that includes the space exists on this machine (the
    receipt is written where the evidence lives; the claimed file
    itself may be the missing one), or, for a Windows path read on
    POSIX where nothing can exist, when the next token carries a
    backslash, which prose after a drive path essentially never
    does."""
    last = candidate.rsplit(" ", 1)[-1]
    if "\\" in last and _WINDOWS_ABS_RE.match(candidate):
        return True
    # An ancestor that includes the last space exists: the space
    # sits inside a real directory name ("my proj é/REPLACE_ME/…"
    # -- the claimed file may be missing, its spaced ancestor is
    # not). Prose after a path ("/tmp/x and /tmp/y") has no such
    # ancestor.
    last_space = candidate.rfind(" ")
    # The ancestors judged are the candidate and each parent
    # prefix still containing the last space. Walking parents
    # by re-splitting a shrinking copy (and continuing past
    # the space, copying every remaining prefix) made a long
    # many-segment candidate quadratic in its length; slash
    # positions in one normalized copy name the same
    # ancestors directly. First probe is the candidate as
    # spelled; parents are its normalized prefixes, as before.
    try:
        if last_space >= 0 and os.path.lexists(
                os.path.expanduser(candidate)):
            return True
        normalized = candidate.replace("\\", "/")
        slash = normalized.rfind("/", 0, len(normalized))
        while slash > last_space:
            if os.path.lexists(os.path.expanduser(
                    normalized[:slash])):
                return True
            slash = normalized.rfind("/", 0, slash)
    except (OSError, ValueError):
        return False
    # The space sits in the final segment ("…/my proj/out
    # file.txt", file itself missing): the containing directory
    # exists, is itself spaced, and the last token is file-like.
    if "." in last or "/" in last:
        dirname = candidate.replace("\\", "/").rsplit("/", 1)[0]
        if " " in dirname:
            try:
                return os.path.lexists(os.path.expanduser(dirname))
            except (OSError, ValueError):
                return False
    return False


def _extend_spaced_path(text: str, start: int, end: int,
                        _cache=None) -> int:
    """Grow an embedded-path match across spaces inside segment
    names. The space may sit mid-segment ("my proj é/…": the
    first following token alone is not a real path), so try
    joining 1..8 following tokens and take the shortest join that
    is plausible -- shortest, so prose after a complete path is
    never eaten. Repeat for a second spaced segment."""
    for _ in range(8):
        if end - start > 4096:
            break
        tokens = []
        cursor = end
        for _ in range(8):
            match = _TOKEN_AFTER_SPACE_RE.match(text, cursor)
            if match is None:
                break
            token = match.group(1).rstrip(_TRAILING_PUNCT)
            if not token:
                break
            tokens.append(token)
            cursor += 1 + len(token)
        grown = None
        for count in range(1, len(tokens) + 1):
            candidate = text[start:end] + " " + " ".join(
                tokens[:count])
            if _cache is None:
                plausible = _spaced_candidate_plausible(candidate)
            else:
                key = ("plausible", candidate)
                if key not in _cache:
                    _cache[key] = _spaced_candidate_plausible(
                        candidate)
                plausible = _cache[key]
            if plausible:
                grown = end + sum(1 + len(t)
                                  for t in tokens[:count])
                break
        if grown is None:
            break
        end = grown
    return end


def redact_text(text, copied: dict | None = None,
                _items=None) -> str:
    """Prose with local paths display_path()-ed in place.

    Handles whole-token and embedded absolute paths, Windows/UNC and
    ~/ paths, and file:// URLs; http(s) URLs, fractions and ordinary
    slashes are left alone. Copied bundle evidence named in prose
    becomes its bundle-relative path."""
    if not isinstance(text, str) or not text:
        return text
    out = text
    items = ()
    maps = ({}, {})
    if copied:
        packed = _items if _items is not None \
            else _copied_items(copied)
        items, plain, _rels = packed[:3]
        if len(packed) > 3:
            maps = packed[3]
        chosen = plain if "/" not in out and "\\" not in out \
            else items
        if len(chosen) <= 64:
            for src, dest, _scrubbed in chosen:
                if src and src in out:
                    out = _replace_copied(out, src, dest)
        else:
            # Large bundle: substring-searching every copied
            # source in every receipt string is quadratic. A
            # replaceable mention is boundary-delimited (see
            # _replace_copied), so token candidates -- the token,
            # its punctuation-stripped form, and the parts after
            # =/:/;/, inside it -- find the same mentions by
            # dict lookup; _replace_copied still judges each
            # candidate's boundaries in the full string.
            by_src = maps[0]
            found = set()
            if out in by_src:
                found.add(out)
            for token in re.findall(
                    r"[^\s'\"<>()\[\]{}|`]+", out):
                candidates = {token,
                              token.rstrip(_TRAILING_PUNCT)}
                for part in re.split(r"[;,]", token):
                    candidates.add(part)
                    candidates.add(part.rstrip(_TRAILING_PUNCT))
                    for at, ch in enumerate(part):
                        if ch in "=:":
                            suffix = part[at + 1:]
                            candidates.add(suffix)
                            candidates.add(
                                suffix.rstrip(_TRAILING_PUNCT))
                found.update(c for c in candidates if c in by_src)
            for src in sorted(found, key=len, reverse=True):
                out = _replace_copied(out, src, by_src[src])
    out = _scrub_secrets(out)
    if len(items) <= 64:
        for _src, dest, scrubbed_dest in items:
            if scrubbed_dest != dest and scrubbed_dest in out:
                out = out.replace(scrubbed_dest, dest)
    elif maps[1]:
        by_scrubbed = maps[1]
        for token in set(re.findall(
                r"[^\s'\"<>()\[\]{}|`]+", out)):
            for candidate in (token,
                              token.rstrip(_TRAILING_PUNCT)):
                dest = by_scrubbed.get(candidate)
                if dest is not None and candidate in out:
                    out = out.replace(candidate, dest)
    if "/" not in out and "\\" not in out and "~" not in out \
            and not any(ch in out for ch in _LOOKALIKE_SLASHES) \
            and "%2" not in out:
        # Every embedded-path pattern needs a slash, backslash,
        # tilde or a respelled separator; most receipt strings
        # (names, statuses, hashes, details) have none and paid
        # four regex scans each.
        return out

    # One cache for the whole prose string: repeated paths
    # and spaced candidates judge once (see display_path).
    cache = {}

    def _sub_spaced(pattern, value):
        parts = []
        pos = 0
        for match in pattern.finditer(value):
            if match.start() < pos:
                continue
            end = _extend_spaced_path(value, match.start(),
                                      match.end(), cache)
            token = value[match.start():end]
            stripped = token.rstrip(_TRAILING_PUNCT)
            suffix = token[len(stripped):]
            parts.append(value[pos:match.start()])
            parts.append(token if stripped in ("/", "//")
                         else display_path(stripped,
                                           _cache=cache)
                         + suffix)
            pos = end
        parts.append(value[pos:])
        return "".join(parts)

    def _dir_label_sub(match):
        token = match.group(3)
        stripped = token.rstrip(_TRAILING_PUNCT)
        if "/" not in stripped and "\\" not in stripped \
                and not stripped.startswith("~"):
            return match.group(0)
        return (match.group(1) + match.group(2)
                + display_path(stripped, directory=True,
                               _cache=cache)
                + token[len(stripped):])

    out = _DIR_LABEL_RE.sub(_dir_label_sub, out)
    out = _FILE_URL_RE.sub(
        lambda m: display_path(
            m.group(0).rstrip(_TRAILING_PUNCT), _cache=cache)
        + m.group(0)[len(m.group(0).rstrip(_TRAILING_PUNCT)):], out)
    out = _sub_spaced(_EMBEDDED_WINDOWS_RE, out)
    out = _sub_spaced(_EMBEDDED_HOME_RE, out)
    # Respelled separators first: the plain pattern would match
    # only the ASCII-led prefix ("/home" of "/home∕alice∕x") and
    # leave the rest readable.
    out = _LOOKALIKE_PATH_RE.sub(
        lambda m: display_path("".join(
            "/" if ch in _LOOKALIKE_SLASHES else ch
            for ch in m.group(0)), _cache=cache)
        if any(ch in m.group(0) for ch in _LOOKALIKE_SLASHES)
        else m.group(0), out)
    out = _ESCAPED_SLASH_PATH_RE.sub(
        lambda m: display_path(m.group(0).replace("\\/", "/"),
                               _cache=cache),
        out)
    out = _PERCENT_SLASH_PATH_RE.sub(
        lambda m: display_path(
            re.sub(r"%2[fF]", "/", m.group(0)), _cache=cache),
        out)
    out = _sub_spaced(_ANGLE_WINDOWS_RE, out)
    out = _sub_spaced(_ANGLE_HOME_RE, out)
    out = _sub_spaced(_ANGLE_POSIX_RE, out)
    out = _sub_spaced(_ANGLE_ESCAPING_RE, out)
    out = _sub_spaced(_UNC_POSIX_RE, out)
    out = _sub_spaced(_EMBEDDED_POSIX_RE, out)
    out = _sub_spaced(_EMBEDDED_ESCAPING_RE, out)
    out = _sub_spaced(_EMBEDDED_WIN_ESCAPING_RE, out)

    def _relative_sub(match):
        token = match.group(0)
        parts = [part for part in re.split(r"[/\\]", token)
                 if part not in ("", ".")]
        depth = 0
        for part in parts:
            if part == "..":
                depth -= 1
                if depth < 0:
                    return display_path(token, _cache=cache)
            else:
                depth += 1
        return token  # in-tree mention ("docs/../README.md")

    out = _RELATIVE_TOKEN_RE.sub(_relative_sub, out)
    out = _sub_spaced(_ASSIGN_WINDOWS_RE, out)
    out = _sub_spaced(_ASSIGN_HOME_RE, out)
    out = _sub_spaced(_ASSIGN_POSIX_RE, out)
    out = _sub_spaced(_ASSIGN_ESCAPING_RE, out)
    out = _sub_spaced(_ASSIGN_WIN_ESCAPING_RE, out)
    out = _sub_spaced(_FLAG_GLUED_RE, out)
    return out


def _redact_paths(obj, copied: dict | None = None, _depth=0,
                  _key=None, _seen=frozenset(), _items=None):
    """Copy with local filesystem paths removed for shared output:
    copied evidence becomes its bundle-relative path, in-cwd paths
    become cwd-relative, outside paths degrade per display_path.
    Applies to dict keys too (evidence_map is keyed by source path)
    and to paths embedded in prose values (detail/error text)."""
    copied = copied or {}
    if _items is None and copied:
        _items = _copied_items(copied)
    rels = _items[2] if _items is not None else frozenset()
    if isinstance(obj, str):
        if obj in rels:
            # Already the bundle copy's scrubbed relative name
            # (evidence_files, evidence_sha256 keys, a restored
            # evidence path): re-scrubbing rewrites
            # "evidence/api_key=___.png" to a nonexistent
            # "evidence/api_key=***".
            return obj
        if obj in copied:
            # A whole value naming an in-cwd artifact keeps its
            # cwd-relative original location (that is what identifies
            # it; evidence_files names the bundle copy). Outside
            # artifacts show the bundle copy instead of a bare name.
            if _key != "bundle_copy":
                try:
                    base = os.path.abspath(os.getcwd())
                except OSError:
                    base = os.path.abspath(".")
                absolute = os.path.normpath(
                    obj if os.path.isabs(obj)
                    else os.path.join(base, obj))
                relative = _cwd_relative(absolute, base)
                if relative is not None:
                    return _scrub_secrets(relative)
            return copied[obj]
        if _is_path_key(_key):
            return _scrub_secrets(
                display_path(obj, directory=_key in _DIR_KEYS))
        if os.path.isabs(obj) or _WINDOWS_ABS_RE.match(obj) \
                or obj.startswith("~"):
            return _scrub_secrets(display_path(obj))
        if ".." in obj.split("/") and not any(
                ch.isspace() for ch in obj) and "/" in obj:
            # A bare escaping relative path as a whole value
            # ("../../sibling/x.mp4" as a check name): prose
            # redaction would miss it, and it names the sibling.
            return _scrub_secrets(display_path(obj))
        return redact_text(obj, copied, _items=_items)
    if _depth > 20:
        return "[nested too deep]"
    if isinstance(obj, (dict, list, tuple)):
        if id(obj) in _seen:
            return "[circular reference]"
        _seen = _seen | {id(obj)}
    if isinstance(obj, dict):
        out = {}
        for key, value in obj.items():
            shown_key = key
            if isinstance(key, str):
                if key in copied:
                    shown_key = copied[key]
                elif os.path.isabs(key) or _WINDOWS_ABS_RE.match(key) \
                        or key.startswith(("~", "../")):
                    shown_key = display_path(key)
            if isinstance(shown_key, str) and key not in copied \
                    and shown_key not in rels:
                shown_key = _scrub_secrets(shown_key)
            if shown_key in out:
                # Two outside artifacts with one bare name: keep both
                # entries addressable instead of silently dropping one.
                n = 2
                while f"{shown_key} ({n})" in out:
                    n += 1
                shown_key = f"{shown_key} ({n})"
            sensitive_key = _is_sensitive_evidence_key(key)
            if sensitive_key and isinstance(value, str):
                # env/header/api_key values: the check may have
                # judged with them, the shared receipt must not
                # carry them (command evidence keeps env keys only
                # for exactly this reason).
                out[shown_key] = "***"
            elif sensitive_key \
                    and isinstance(value, (list, tuple)):
                out[shown_key] = [
                    "***" if isinstance(item, str) else _redact_paths(
                        item, copied, _depth + 1, _seen=_seen,
                        _items=_items)
                    for item in value]
            else:
                out[shown_key] = _redact_paths(
                    value, copied, _depth + 1, _key=key, _seen=_seen,
                    _items=_items)
        return out
    if isinstance(obj, (list, tuple)):
        # A list under a path key (includes) holds paths; any other
        # list inherits no key (command argv strings still redact
        # as whole absolute paths above).
        item_key = _key if _is_path_key(_key) else None
        return [_redact_paths(v, copied, _depth + 1, _key=item_key,
                              _seen=_seen, _items=_items) for v in obj]
    return obj


# Public spellings for other emitters (history, MCP, explain, fix).
redact_paths = _redact_paths


def _assert_writable_output(path: str) -> None:
    """Refuse a report output that is not replaceable, before any
    bundle file is written (a receipt.md directory used to fail
    after index.html + receipt.json already showed the new PASS,
    leaving a half-updated bundle). Symlinks are replaceable: the
    writer replaces the link itself, never its target."""
    if os.path.islink(path):
        return
    if os.path.lexists(path) and not os.path.isfile(path):
        raise ValueError(
            f"report output exists and is not a regular file "
            f"(pass a file path, not a directory): "
            f"{display_path(path)}")


def _write_text_no_follow(path: str, text: str) -> None:
    """Write a report file without following a pre-planted symlink
    (index.html -> ~/something must not overwrite the target).

    A pre-existing non-regular file (FIFO, device) is refused:
    open("w") on a FIFO blocks forever, which in CI is a hung job
    instead of an exit-2 tool error. Lone surrogates (a JSON
    "\\ud800" in the task) are written backslash-escaped, like the
    terminal, instead of crashing the write with UnicodeEncodeError
    after the checks already ran.

    The write is atomic (unique sibling temp + os.replace): a crash
    or a concurrent reader mid-write sees the old receipt or the
    new one, never a torn half of each under a PASS banner. An
    existing file's permission bits are carried over.

    Replacing a symlink is the uniform contract for every
    replace-shaped report output (junit/sarif/badge/bundle
    receipts), whoever planted the link and whatever it points at
    -- the target's bytes are never touched, so a link onto the
    claim/evidence is neutralised, not an overwrite and not an
    error. But the link itself is destroyed, which surprises a
    user who symlinked their badge/report into place on purpose,
    so that one case warns on stderr (stdout/verdict untouched).
    Append-shaped outputs (history, GitHub summary) cannot
    replace: they follow links, so the CLI guard refuses them
    when the target is the claim/evidence/another report."""
    _assert_writable_output(path)
    was_link = os.path.islink(path)
    import uuid
    parent = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(
        parent, f".showproof-{os.getpid()}-{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8", "backslashreplace"))
        if os.path.isfile(path) and not os.path.islink(path):
            try:
                # Carry the mode over, minus setuid/setgid/sticky
                # and group/other write: a receipt pre-planted
                # 0o777 must not stay world-writable under a PASS
                # banner. 0o600/0o644/0o755 carry over unchanged.
                os.chmod(tmp, os.stat(path).st_mode & 0o755)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if was_link:
        print(f"showproof: warning: "
              f"{log_safe(display_path(path))} was a symlink; "
              f"replaced the link itself with the report, its "
              f"target was not touched", file=sys.stderr)


def log_safe(text) -> str:
    """One-line text safe for stdout/stderr in CI logs.

    Claim/evidence filenames and detail text are attacker-controlled
    on a fork PR: a raw newline lets a filename forge a GitHub
    workflow command at a line start ("::error::...", or worse
    "::stop-commands::"), and ESC sequences repaint the log.
    Control/C1/DEL/surrogate characters become \\xNN escapes, as
    do U+2028/U+2029 (renderers break the line there even though
    they are not C0); the text stays readable and on its own line."""
    text = str(text)
    if not text or text.isprintable():
        # Every character escaped below (controls, DEL/C1,
        # surrogates, bidi format controls) is non-printable, so
        # printable text is already log-safe. The per-character
        # walk (with a regex match per character) ran over every
        # name/detail of every verdict line.
        return text
    out = []
    for ch in text:
        code = ord(ch)
        if code < 0x20 or 0x7F <= code <= 0x9F \
                or 0xD800 <= code <= 0xDFFF \
                or code in (0x2028, 0x2029) \
                or _BIDI_RE.match(ch):
            # Bidi controls too: a filename carrying U+202E
            # visually reorders the verdict line it sits in.
            out.append(f"\\x{code:02x}" if code <= 0xFF
                       else f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out)


def verdict(results: list) -> str:
    if not results:
        return "FAIL"
    return "PASS" if all(r.get("status") == "pass" for r in results) else "FAIL"


def _requirements_line(summary) -> str:
    """One-line requirements coverage for every emitter, so a
    PASS without declared requirements -- or a PARTIAL -- cannot
    be over-read in any format."""
    cov = summary.get("requirements") or {}
    if not cov.get("declared"):
        return ("Requirements: not declared (verdict covers "
                "only these checks).")
    if cov.get("status") == "invalid":
        return (f"Requirements: declared but invalid/"
                f"unresolved ({cov.get('error', '')}); coverage "
                f"cannot be judged.")
    if cov.get("source") == "aggregate":
        source = ("aggregate of per-claim coverage, all "
                  "pinned manifests" if cov.get("pinned") else
                  "aggregate of per-claim coverage, not all "
                  "pinned")
    elif cov.get("pinned"):
        source = ("pinned manifest "
                  f"{cov.get('file')} sha256 "
                  f"{str(cov.get('sha256') or '')[:16]}...")
    else:
        source = "declared in the claim itself (not pinned)"
    line = (f"Requirements: {cov.get('proven', 0)}/"
            f"{cov.get('total', 0)} proven")
    if cov.get("not_proven"):
        ids = ", ".join(row["id"] for row in cov.get("items") or []
                        if row.get("status") == "not_proven")
        line += f", {cov['not_proven']} NOT PROVEN ({ids})"
    if cov.get("failed"):
        ids = ", ".join(row["id"] for row in cov.get("items") or []
                        if row.get("status") == "failed")
        line += f", {cov['failed']} failed ({ids})"
    if cov.get("undeclared_claims"):
        line += (f"; {cov['undeclared_claims']} claim(s) "
                 f"declared no requirements")
    if cov.get("errored_claims"):
        line += (f"; {cov['errored_claims']} claim(s) were "
                 f"not verified")
    return line + f" [{source}]"


def claim_hash(claim: dict) -> str:
    """SHA-256 of the canonical claim, so a receipt is tied to the exact
    claim that was checked (edit the claim, the hash changes).

    Operator/run metadata is not claim identity and is excluded:
    ``source_path``/``includes`` record how the claim was spelled on
    the command line (``claim.json`` vs ``./claim.json`` vs the
    absolute path hashed differently, so compare/log reported
    "claim changed" for the same file), ``_``-prefixed keys are
    internal run state (verify-dir's ``_proof_strength`` aggregate
    override), and an operator ``--max-age-seconds`` ceiling stashed
    as ``_claim_max_age_seconds`` must not rewrite the claim's own
    freshness limit in the hash."""
    if isinstance(claim, dict):
        own_max_age = claim.get("_claim_max_age_seconds",
                                claim.get("max_age_seconds"))
        claim = {key: value for key, value in claim.items()
                 if key not in ("source_path", "includes")
                 and not (isinstance(key, str)
                          and key.startswith("_"))}
        if "max_age_seconds" in claim:
            claim["max_age_seconds"] = own_max_age
    try:
        canonical = json.dumps(claim, sort_keys=True, separators=(",", ":"),
                               default=str)
    except (ValueError, TypeError, RecursionError):
        canonical = json.dumps(_json_safe(claim), sort_keys=True,
                               separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _duration_of(result: dict) -> float:
    """Per-check seconds: result field, else evidence copy, else 0."""
    value = result.get("duration_seconds")
    if value is None and isinstance(result.get("evidence"), dict):
        value = result["evidence"].get("duration_seconds")
    try:
        seconds = float(value or 0.0)
    except OverflowError:
        # A huge positive int is a broken timer, capped like
        # any other over-large duration, not zeroed.
        try:
            return MAX_DURATION_SECONDS if value > 0 else 0.0
        except Exception:
            return 0.0
    except (TypeError, ValueError):
        return 0.0
    # inf/nan durations (API misuse, a broken timer) made
    # receipt.json invalid JSON and the banner read "infs";
    # a huge-int duration crashed float() outright, and two
    # finite-but-huge durations summed to inf.
    if not math.isfinite(seconds):
        return 0.0
    return min(max(0.0, seconds), MAX_DURATION_SECONDS)


def format_duration(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds * 1000:.0f}ms"
    return f"{seconds:.2f}s"


def _known_secret_values(claim) -> list:
    """Exact credential values a receipt must never echo back.

    Labelled patterns are scrubbed by redact_text, but a bare
    value -- the task or a check name quoting the claim's env
    value, recorded output printing it -- carries no label to
    match. Collect claim header values, credential-named claim
    env values, credential-named values anywhere in the claim
    (a json `equals` under api_key, expect_headers), every value
    the claim labels in any string (URL userinfo/query, a command
    --api-key flag, a needle "api_key=...", Bearer in the task),
    and credential-named values from the verifier's own
    environment, length >= 8 so short values never mangle a
    receipt. (A non-credential env value is ordinary evidence
    and stays, matching the command check's recorded output.)
    This is the MCP exact-scrub, moved to the report choke point
    so the CLI emitters match it."""
    values = set()

    def add(value):
        if isinstance(value, str) and len(value) >= 8:
            values.add(value)
            # A scheme-prefixed header value: the token alone is
            # the part an echo would print.
            parts = value.split(None, 1)
            if len(parts) == 2 and len(parts[1]) >= 8:
                values.add(parts[1])

    from .strength import _is_sensitive_key, labelled_secret_values
    checks = claim.get("checks") if isinstance(claim, dict) else None
    for check in checks or []:
        if not isinstance(check, dict):
            continue
        for field_name in ("env", "headers"):
            mapping = check.get(field_name)
            if isinstance(mapping, dict):
                for name, value in mapping.items():
                    if field_name == "env" and (
                            str(name) == "SHOWPROOF_CHAIN_KEY"
                            or not _is_sensitive_key(str(name))):
                        # A claim-set chain key is the claim's own
                        # value, not the verifier's secret.
                        continue
                    add(value if isinstance(value, str)
                        else None if value is None else str(value))
    # Claim-wide labelled scan, bounded: a huge claim must not turn
    # receipt rendering into a second full parse. Past the caps a
    # labelled value's own occurrence still redacts by pattern;
    # only its bare repeats elsewhere could survive.
    if isinstance(claim, dict):
        stack = [(claim, 0)]
        nodes = 0
        scanned = 0
        seen = set()
        while stack and nodes < 20000 and scanned < 2_000_000:
            item, depth = stack.pop()
            nodes += 1
            if depth > 20:
                continue
            if isinstance(item, dict):
                if id(item) in seen:
                    continue
                seen.add(id(item))
                for key, value in item.items():
                    if isinstance(key, str) \
                            and key.lower() != "key" \
                            and key != "SHOWPROOF_CHAIN_KEY" \
                            and _is_sensitive_key(key) \
                            and isinstance(value, (str, int, float)) \
                            and not isinstance(value, bool):
                        add(str(value))
                    stack.append((value, depth + 1))
            elif isinstance(item, (list, tuple)):
                if id(item) in seen:
                    continue
                seen.add(id(item))
                if item and all(isinstance(v, str) for v in item):
                    # argv spelling: "--api-key" and its value are
                    # separate strings; joined, the label matches.
                    joined = " ".join(item)
                    if len(joined) <= 100_000:
                        scanned += len(joined)
                        for value in labelled_secret_values(
                                joined, min_length=8):
                            add(value)
                stack.extend((v, depth + 1) for v in item)
            elif isinstance(item, str) and len(item) <= 100_000:
                scanned += len(item)
                for value in labelled_secret_values(
                        item, min_length=8):
                    add(value)
    for key, value in os.environ.items():
        if len(value) >= 8 and _is_sensitive_key(key):
            add(value)
    return sorted(values, key=len, reverse=True)


def _scrub_known_secrets(obj, values, _depth=0, _seen=frozenset(),
                         _scrubber=None, _cache=None):
    """Copy with every known credential value replaced by ***,
    in every recognisable form (encoded, escaped, partial --
    see strength.make_secret_scrubber)."""
    if not values:
        return obj
    if _scrubber is None:
        from .strength import make_secret_scrubber
        _scrubber = make_secret_scrubber(values)
        _cache = {}
    if isinstance(obj, str):
        hit = _cache.get(obj)
        if hit is None:
            hit = _scrubber(obj)
            if len(_cache) < 8192 and len(obj) <= 4096:
                _cache[obj] = hit
        return hit
    if _depth > 20:
        return obj
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return obj
        seen = _seen | {id(obj)}
        return {
            _scrub_known_secrets(key, values, _depth + 1, seen,
                                 _scrubber, _cache)
            if isinstance(key, str) else key:
            _scrub_known_secrets(value, values, _depth + 1, seen,
                                 _scrubber, _cache)
            for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        if id(obj) in _seen:
            return obj
        seen = _seen | {id(obj)}
        return [_scrub_known_secrets(value, values, _depth + 1,
                                     seen, _scrubber, _cache)
                for value in obj]
    return obj

def _collect_labelled_values(obj) -> list:
    """Credential values an object itself labels or shapes, in
    any string (bounded walk): cross-field bare/encoded repeats
    of a value labelled/shaped in a sibling field -- evidence
    stdout printing a token, stderr its base64; a forged receipt
    task labelling api_key=... beside a check name quoting it
    bare -- carry no label in their own string to redact by."""
    values = []
    seen_values = set()
    stack = [(obj, 0)]
    seen = set()
    nodes = 0
    scanned = 0
    from .strength import labelled_secret_values
    while stack and nodes < 20000 and scanned < 2_000_000 \
            and len(values) < 256:
        item, depth = stack.pop()
        nodes += 1
        if depth > 20:
            continue
        if isinstance(item, dict):
            if id(item) in seen:
                continue
            seen.add(id(item))
            for key, value in item.items():
                if isinstance(key, str):
                    stack.append((key, depth + 1))
                stack.append((value, depth + 1))
        elif isinstance(item, (list, tuple)):
            if id(item) in seen:
                continue
            seen.add(id(item))
            stack.extend((v, depth + 1) for v in item)
        elif isinstance(item, str) and 8 <= len(item) <= 100_000 \
                and (_secret_triggered(item)
                     or _FOLD_SUSPICIOUS_RE.search(item)):
            scanned += len(item)
            for value in labelled_secret_values(item, min_length=8):
                if value not in seen_values and len(values) < 256:
                    seen_values.add(value)
                    values.append(value)
    return values


def _redact_secrets_obj(obj, _depth=0, _seen=frozenset()):
    """Copy with every string (keys included) through
    _scrub_secrets, copy-on-change so an unchanged container
    keeps its identity (summarize aliasing). Known-secret
    scrubbing alone left a bare PII shape or a respelled token
    in a task/name/history entry verbatim: only the emitters
    redacted per-string, and the history file / compare JSON
    re-emit the object itself."""
    if isinstance(obj, str):
        return _scrub_secrets(obj)
    if _depth > 30:
        return obj
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return obj
        seen = _seen | {id(obj)}
        out, changed = {}, False
        for key, value in obj.items():
            shown_key = _redact_secrets_obj(key, _depth + 1, seen) \
                if isinstance(key, str) else key
            shown = _redact_secrets_obj(value, _depth + 1, seen)
            changed = changed or shown_key is not key \
                or shown is not value
            out[shown_key] = shown
        return out if changed else obj
    if isinstance(obj, (list, tuple)):
        if id(obj) in _seen:
            return obj
        seen = _seen | {id(obj)}
        out = [_redact_secrets_obj(v, _depth + 1, seen)
               for v in obj]
        if all(new is old for new, old in zip(out, obj)):
            return obj
        return out if isinstance(obj, list) else tuple(out)
    return obj


def _scrub_untrusted_obj(obj, extra=()):
    """Copy safe to re-emit from an untrusted source (a forged/
    old receipt or history entry, a lint payload): verifier-env
    known secrets plus every value the object itself labels or
    shapes, scrubbed in every recognisable form. redact_text
    alone only sees one string at a time, so a bare env value or
    a cross-field repeat rode through compare/log/trend."""
    values = _known_secret_values({})
    for value in list(extra) + _collect_labelled_values(obj):
        if value not in values:
            values.append(value)
    # Bound after known-scrubbing, then redact: the truncation
    # marker hash stays distinct per original string, and a
    # labelled/userinfo/PII secret straddling the cut still
    # masks from its surviving prefix.
    return _redact_secrets_obj(
        _bound_echo(_scrub_known_secrets(obj, values)))


# Unchecked-area auto-suggest: an artifact asserted only as a
# file (or a sibling aspect no check covers) implies an area the
# receipt silently leaves unproved -- code never run, a page
# never rendered, a video whose sound was never measured. One
# compact line names the area and the check that would cover it.
# Deterministic from claim shape alone (extensions, types
# present, asserted fields); no task-text guessing. Hard areas
# (execution/rendering/playback/sound/visual/loudness) survive
# even on excellent claims; soft content areas (packaged/rows/
# values) drop there, and a strong claim shows at most two --
# honest, minimal noise. Soft areas also drop when the file
# check already asserts contains/sha256: those bytes are pinned.
# (extensions, key, area, suggested check, covering types, hard)
_UNCHECKED_AREAS = (
    (frozenset({".py", ".js", ".mjs", ".ts", ".tsx", ".jsx",
                ".go", ".rs", ".java", ".rb", ".php", ".sh",
                ".bash", ".c", ".h", ".cpp", ".cc", ".cs",
                ".swift", ".kt"}),
     "execution", "execution", "a command", ("command",), True),
    (frozenset({".html", ".htm", ".css"}),
     "rendering", "rendering", "a screenshot",
     ("screenshot",), True),
    (frozenset({".mp4", ".mov", ".webm", ".mkv", ".avi"}),
     "playback", "playback and sound", "a video-score",
     ("video", "video-score"), True),
    (frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp",
                ".bmp", ".svg", ".tif", ".tiff", ".avif"}),
     "visual", "visual content", "an image",
     ("image", "screenshot", "diff"), True),
    (frozenset({".wav", ".mp3", ".m4a", ".ogg", ".flac",
                ".aac"}),
     "loudness", "loudness and silence", "an audio",
     ("audio", "video-score"), True),
    (frozenset({".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz",
                ".whl", ".jar"}),
     "packaged", "packaged contents", "an archive",
     ("archive",), False),
    (frozenset({".csv", ".tsv", ".db", ".sqlite", ".sqlite3",
                ".parquet", ".xlsx"}),
     "rows", "rows and values", "a data", ("data",), False),
    (frozenset({".json", ".jsonl"}),
     "values", "values", "a json", ("json",), False),
)
_UNCHECKED_ORDER = ("execution", "rendering", "playback",
                    "sound", "visual", "loudness", "packaged",
                    "rows", "values")


def _unchecked_area_line(checks, present, score):
    """(line, execution_named) or (None, False). See the table
    above. Covering checks match by basename when they carry a
    path (an image check on other.png does not cover logo.png);
    command/screenshot cover at type level, since neither names
    the artifact it exercised. Artifact names are basenames
    only, so no directory leaks into the receipt."""
    groups = {}

    def add(key, area, suggestion, hard, artifact=None):
        group = groups.setdefault(
            key, [area, suggestion, hard, []])
        if artifact and artifact not in group[3]:
            group[3].append(artifact)

    def base_of(path):
        return os.path.basename(str(path).replace("\\", "/"))

    covered = {}
    for check in checks:
        if isinstance(check.get("path"), str) \
                and check["path"]:
            covered.setdefault(
                str(check.get("type") or ""), set()).add(
                    base_of(check["path"]))

    for check in checks:
        if check.get("type") != "file" \
                or not isinstance(check.get("path"), str):
            continue
        base = base_of(check["path"])
        ext = os.path.splitext(base)[1].lower()
        for exts, key, area, suggestion, covering, hard \
                in _UNCHECKED_AREAS:
            if ext not in exts:
                continue
            if key in ("execution", "rendering"):
                if covering[0] in present:
                    break
            elif not hard and (check.get("contains")
                               or check.get("sha256")):
                break
            elif any(base in covered.get(t, ())
                     or (t in present and not covered.get(t))
                     for t in covering):
                break
            if key == "playback" \
                    and base in covered.get("audio", ()):
                area, suggestion = "playback", "a video"
            artifact = base if not any(
                ch in base for ch in "*?[") else ext + " files"
            if len(artifact) > 40:
                artifact = artifact[:39] + "…"
            add(key, area, suggestion, hard, artifact)
            break

    # Sibling aspects of checks that did run: a plain video
    # check never measures sound; a URL check asserting HTML
    # markup never renders it. A bare URL suggests nothing --
    # it may be an API, and guessing would be noise.
    if "audio" not in present \
            and "video-score" not in present:
        for check in checks:
            if check.get("type") == "video":
                path = check.get("path")
                add("sound", "sound", "an audio", True,
                    base_of(path) if isinstance(path, str)
                    and path else None)
                break
    if "screenshot" not in present:
        for check in checks:
            contains = check.get("contains") \
                if check.get("type") == "url" else None
            if isinstance(contains, str) and any(
                    tag in contains.lower() for tag in
                    ("<html", "<body", "<div", "<head",
                     "<main", "<section")):
                add("rendering", "rendering", "a screenshot",
                    True)
                break

    if not groups:
        return None, False
    entries = [(key, groups[key]) for key in _UNCHECKED_ORDER
               if key in groups]
    strong = isinstance(score, (int, float)) \
        and not isinstance(score, bool) and score >= 75
    if strong and score >= 90:
        entries = [e for e in entries if e[1][2]]
    entries = entries[:2 if strong else 3]
    if not entries:
        return None, False
    parts = []
    for _key, (area, suggestion, _hard, names) in entries:
        of = ""
        if names:
            of = f" of {names[0]}"
            if len(names) > 1:
                of += f" (+{len(names) - 1} more)"
        parts.append(f"{area}{of} (add {suggestion} check)")
    return ("Not checked: " + "; ".join(parts) + ".",
            any(key == "execution" for key, _ in entries))


def non_claims(claim: dict, results: list, strength=None,
               verdict_str: str | None = None) -> list:
    """What this verdict does NOT prove, derived deterministically
    from the claim shape: check types present/absent, the fields
    asserted, the proof-strength band, and claim provenance when
    the claim carries any.

    A PASS receipt that only lists what passed invites the reader
    to over-read it ("tests passed" -> "the change is correct").
    Every receipt therefore carries its own limits in plain
    words. The lines are honest, not scary: they name the gap
    between the evidence checked and the conclusion a reader
    might jump to. FAIL gets the short version. Capped at six
    lines; the closing scope line always survives the cap. One
    line auto-suggests checks for implied-but-unchecked areas
    (code never run, page never rendered, sound never
    measured); strong claims get fewer, harder areas only."""
    if verdict_str is None:
        verdict_str = verdict(results)
    from .requirements import coverage as _req_coverage
    cov = _req_coverage(claim, results)
    if verdict_str == "PARTIAL":
        items = [LIGHT_NON_CLAIM] if _is_light(claim) else []
        ids = ", ".join(row["id"] for row in cov["items"]
                        if row["status"] == "not_proven")
        return items + [
            f"Requirements coverage is partial: "
            f"{cov['proven']}/{cov['total']} proven; NOT "
            f"PROVEN: {ids}. This is not a PASS and the work "
            f"is not done until each NOT PROVEN requirement is "
            f"mapped to a check that proves it."]
    if verdict_str != "PASS":
        items = [LIGHT_NON_CLAIM] if _is_light(claim) else []
        if cov["declared"] and cov["not_proven"]:
            ids = ", ".join(row["id"] for row in cov["items"]
                            if row["status"] == "not_proven")
            items.append(
                f"Requirements coverage is also partial: "
                f"NOT PROVEN: {ids}.")
        return items + ["This FAIL does not prove the work is "
                        "wrong everywhere — only that the "
                        "checks above did not pass as written."]
    checks = [c for c in (claim.get("checks") or [])
              if isinstance(c, dict)] \
        if isinstance(claim, dict) else []
    types = [str(c.get("type") or "") for c in checks]
    present = set(types)
    # First, so the six-line cap can never truncate the label
    # that qualifies the whole receipt.
    items = [LIGHT_NON_CLAIM] if _is_light(claim) else []
    if not cov["declared"]:
        items.append(
            "Requirements not declared: this PASS covers only "
            "these checks, not a spec.")
    elif cov.get("undeclared_claims") \
            or cov.get("errored_claims"):
        items.append(
            "Requirements coverage is incomplete across "
            "claims: some claims declared no requirements or "
            "were not verified, so this PASS does not cover "
            "a requirements list for every claim.")
    elif not cov.get("pinned"):
        items.append(
            "Requirements are not all pinned manifests: "
            "list authorship is not verified for every "
            "requirement." if cov.get("source") == "aggregate"
            else "Requirements self-declared in the claim, "
                 "not pinned: list authorship is not "
                 "verified.")

    score = strength.get("score") if isinstance(strength, dict) \
        else None
    if isinstance(score, (int, float)) \
            and not isinstance(score, bool):
        if score < 50:
            items.append(
                f"Proof strength is weak ({score:g}/100): this "
                "claim could pass even if the work were fake.")
        elif score < 75:
            items.append(
                f"Proof strength is moderate ({score:g}/100): "
                "the checks are real, but they leave room a "
                "stronger claim would close.")
    # Shallow-PASS label: no check mentions the claimed work's
    # key terms. Keyed on the coverage gap itself, not the
    # strength cap: a claim already scoring 50-74 (light route)
    # is never capped, but its PASS is just as shallow and must
    # be named. Name the terms in the receipt itself, near the
    # front, so the PASS cannot be read as proving work nothing
    # checked.
    _gap = None
    try:
        from .strength import _claim_coverage_gap
        _gap = _claim_coverage_gap(claim, checks)
    except Exception:
        _gap = None
    if _gap is not None:
        _terms = (" (" + ", ".join(_gap["uncovered"][:6]) + ")") \
            if _gap.get("uncovered") else ""
        items.append(
            "No check mentions the claimed work's key terms"
            f"{_terms}: this PASS proves the listed checks, "
            "not that the claimed work itself is present or "
            "correct.")

    # One compact auto-suggested line for areas the claim shape
    # implies but no check covers (see _unchecked_area_line).
    # Near the front so the six-line cap truncates generic
    # lines before this specific, actionable one.
    unchecked_line, execution_named = _unchecked_area_line(
        checks, present, score)
    if unchecked_line:
        items.append(unchecked_line)
    # Repeat-risk notes (checks._repeat_risk): a PASS from a
    # clock/random/network/shuffle-sensitive command is one
    # run, not proof it passes every run. Warn only -- the
    # verdict above already stands.
    risk_kinds = []
    for r in results or []:
        if not isinstance(r, dict):
            continue
        evidence = r.get("evidence")
        risk = evidence.get("repeat_risk") \
            if isinstance(evidence, dict) else None
        for signal in (risk or {}).get("signals") or []:
            kind = signal.get("kind") \
                if isinstance(signal, dict) else None
            if kind and kind not in risk_kinds:
                risk_kinds.append(str(kind))
    if risk_kinds:
        items.append(
            "At least one command check looks repeat-sensitive "
            f"({', '.join(risk_kinds)}): this PASS is the run "
            "that happened, not proof it passes on every run "
            "-- showproof did not rerun it.")

    commands = [c for c in checks if c.get("type") == "command"]
    if commands:
        bounded = [c for c in commands
                   if c.get("min_tests_passed") is not None
                   or c.get("max_tests_skipped") is not None]
        if bounded:
            from .strength import command_assessment
            verified = all(
                command_assessment(c).get("test_runner") is True
                for c in bounded)
            if verified:
                items.append(
                    "Passing tests do not prove the tests cover "
                    "the change or assert the right thing.")
            else:
                items.append(
                    "Test counts were read from command output "
                    "without a verified test runner: they do "
                    "not prove the tests are meaningful or "
                    "cover the change.")
        else:
            items.append(
                "Command checks prove the command ran and "
                "matched as asserted, not behaviour beyond "
                "what it exercised.")

    if "video-score" in present:
        profiles = {str(c.get("profile") or "speech")
                    for c in checks
                    if c.get("type") == "video-score"}
        captions_judged = False
        for r in results or []:
            if not isinstance(r, dict) \
                    or r.get("type") != "video-score":
                continue
            evidence = r.get("evidence")
            legs = evidence.get("checks") \
                if isinstance(evidence, dict) else None
            for leg in legs or []:
                if isinstance(leg, dict) \
                        and leg.get("name") == "captions" \
                        and leg.get("status") == "pass":
                    captions_judged = True
        if profiles == {"sfx"}:
            items.append(
                "Video score (sfx profile) judges technical "
                "quality only: speech and captions were not "
                "judged, and content accuracy is not proved.")
        elif captions_judged:
            items.append(
                "Video score judges technical quality and "
                "caption presence/timing, not that speech is "
                "intelligible, captions are word-perfect, or "
                "the content is accurate.")
        else:
            items.append(
                "Video score judges technical quality only: "
                "speech intelligibility, caption correctness "
                "and content accuracy are not proved.")
    elif "video" in present:
        items.append(
            "Video checks prove the container, duration and "
            "sampled frames as asserted, not that the content "
            "is correct or watchable throughout.")
    if "audio" in present:
        items.append(
            "Audio checks measure loudness and silence, not "
            "that the audio sounds good or speech is clear.")
    if present & {"image", "screenshot", "diff"}:
        items.append(
            "Visual checks prove pixels and dimensions as "
            "asserted, not that the design is good or any "
            "text in the image is correct (no OCR).")
    if "url" in present:
        items.append(
            "A fetched URL proves the page responded as "
            "checked, not that its content is correct or "
            "that it will stay up.")
    if "git" in present:
        items.append(
            "Git checks prove repository state as asserted, "
            "not that the code is correct or reviewed.")
    files = [c for c in checks if c.get("type") == "file"]
    if files and not any(c.get("contains") or c.get("sha256")
                         for c in files):
        items.append(
            "File existence and size do not prove the file's "
            "contents are correct.")
    elif any(c.get("sha256") for c in files):
        items.append(
            "A matching hash proves the bytes are the pinned "
            "bytes, not that they are correct.")
    if present & {"json", "text", "document"}:
        items.append(
            "Content checks prove the asserted values or "
            "strings are present, not that the whole "
            "document is correct.")
    data_checks = [c for c in checks if c.get("type") == "data"]
    if data_checks:
        if any(c.get("query") for c in data_checks):
            items.append(
                "Database queries prove the rows matched at "
                "check time, not that the data will stay "
                "correct.")
        else:
            items.append(
                "Data checks prove the asserted shape and "
                "values, not that the dataset is complete "
                "or correct.")
    if "archive" in present:
        items.append(
            "Archive checks prove the member list as "
            "asserted, not that the packaged contents work.")
    # The specific execution suggestion above replaces this
    # generic line; both would say the same thing twice.
    if not execution_named \
            and not present & {"command", "url", "screenshot"}:
        items.append(
            "No command or live check ran: nothing here "
            "proves the work runs.")
    if isinstance(claim, dict):
        if claim.get("fixed_from"):
            items.append(
                "This claim was produced by `showproof fix` "
                "from an earlier claim; that is provenance, "
                "not independent review.")
        elif claim.get("includes"):
            items.append(
                "Some checks came from included claim files; "
                "their authorship is not verified here.")
        elif claim.get("agent"):
            items.append(
                "The named agent is self-declared in the "
                "claim, not independently verified.")
    closing = ("This PASS covers only the checks listed, at "
               "the time they ran; anything not checked is "
               "not proved.")
    items = list(dict.fromkeys(items))
    if len(items) > 5:
        items = items[:5]
    items.append(closing)
    return items


def summarize(claim: dict, results: list,
              min_strength=None) -> dict:
    from .strength import proof_strength, strength_gate
    passed = sum(1 for r in results if r.get("status") == "pass")
    # verify-dir's aggregate claim carries the weakest claim's
    # strength under this private key: scoring the concatenated
    # checks let a strong claim hide a weak one behind a high
    # aggregate number. A claim file cannot set it (unknown
    # top-level fields are rejected and to_dict drops it).
    override = claim.get("_proof_strength") \
        if isinstance(claim, dict) else None
    # The override is verify-dir's weakest-claim aggregate, a
    # real proof_strength result. Anything else wearing the key
    # (score 999/inf/nan, grade/weak contradicting the score)
    # rendered as "999/100 (strong)" and passed the gate: only a
    # self-consistent 0-100 score is honoured, the rest is
    # rescored from the claim itself.
    _override_score = override.get("score") \
        if isinstance(override, dict) else None
    strength = override if (
        isinstance(_override_score, (int, float))
        and not isinstance(_override_score, bool)
        and math.isfinite(_override_score)
        and 0 <= _override_score <= 100
        and override.get("grade") == (
            "weak" if _override_score < 50 else
            "moderate" if _override_score < 75 else
            "strong" if _override_score < 90 else "excellent")
        and override.get("weak") is (_override_score < 50)) \
        else proof_strength(claim)
    # Operator strength gate (--min-strength): when set, the
    # verdict is FAIL if the proof is weaker than the gate even
    # when every check passed -- a weak PASS must not read as done
    # in any emitter. passed/total still count checks only, and
    # strength_gate says exactly why the verdict differs.
    from . import __version__
    # Requirements coverage (requirements.py): partial coverage
    # is PARTIAL, never a plain PASS -- even when every check
    # that ran passed, and even under a strength gate (the gate
    # field still says whether the number cleared it). A mapped
    # requirement whose check failed or is missing from the
    # results is FAIL, as is an invalid/unresolved block: this
    # choke point judges forged/hand-built result lists too, not
    # only run_checks output (which also appends a FAIL result
    # per NOT PROVEN requirement).
    from .requirements import coverage as _req_coverage
    from .requirements import strength_cap as _req_strength_cap
    req_cov = _req_coverage(claim, results)
    # The requirements ceiling binds the _proof_strength
    # override too: a forged/aggregate override of 93 beside a
    # partial-coverage claim (or 100 beside self-declared
    # inline requirements) must not outrun the cap proof_
    # strength() would have applied -- the number beside a
    # PARTIAL verdict says partial too, and the gate judges
    # the capped score.
    _cap = _req_strength_cap(claim)
    if _cap is not None and isinstance(strength, dict) \
            and isinstance(strength.get("score"), (int, float)) \
            and not isinstance(strength.get("score"), bool) \
            and strength["score"] > _cap[0]:
        strength = {**strength, "score": _cap[0],
                    "grade": ("weak" if _cap[0] < 50 else
                              "moderate" if _cap[0] < 75 else
                              "strong" if _cap[0] < 90
                              else "excellent"),
                    "weak": _cap[0] < 50,
                    "cap": {"points": _cap[0],
                            "reason": _cap[1]}}
    gate = strength_gate(strength, min_strength) \
        if min_strength is not None else None
    _real_results = [r for r in results
                     if not (isinstance(r, dict)
                             and r.get("type") == "requirement")]
    if req_cov["declared"] and req_cov["status"] == "invalid":
        verdict_str = "FAIL"
    elif req_cov["declared"] and req_cov["failed"]:
        verdict_str = "FAIL"
    elif req_cov["declared"] and req_cov["not_proven"] \
            and _real_results and all(
                r.get("status") == "pass" for r in _real_results):
        verdict_str = "PARTIAL"
    elif gate is not None and not gate["passed"]:
        verdict_str = "FAIL"
    else:
        verdict_str = verdict(results)
    summary = {
        "receipt_version": RECEIPT_VERSION,
        "showproof_version": __version__,
        "task": claim.get("task", ""),
        "verdict": verdict_str,
        **({"mode": "light"} if _is_light(claim) else {}),
        # What the verdict does not prove, derived from the
        # claim shape (see non_claims): every emitter renders
        # it, so a PASS cannot be over-read in any format.
        "non_claims": non_claims(claim, results, strength,
                                 verdict_str),
        "passed": passed,
        "total": len(results),
        # Sum of per-check times (work done). With --jobs this can
        # exceed wall-clock time; that is the point of parallel runs.
        "duration_seconds": round(min(
            sum(_duration_of(r) for r in results),
            MAX_DURATION_SECONDS), 3),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "claim_hash": claim_hash(claim),
        # Requirements coverage, always present: declared with
        # per-requirement proven/failed/not_proven, or honestly
        # not_declared so a PASS cannot imply a requirements
        # list nobody wrote.
        "requirements": req_cov,
        "proof_strength": strength,
        "checks": results,
    }
    # Silent environment/tool fingerprint (fingerprint.py):
    # coarse OS/arch/Python plus version tokens for only the
    # tools this claim's check types implicate -- no hostname,
    # user, or path, and no terminal/markdown rendering. The
    # claim's check list drives tool implication; an aggregate
    # claim without one falls back to the result types.
    from .fingerprint import environment_fingerprint
    claim_checks = claim.get("checks") \
        if isinstance(claim, dict) else None
    if not isinstance(claim_checks, list) or not claim_checks:
        claim_checks = [{"type": r.get("type")}
                        for r in results if isinstance(r, dict)]
    summary["environment"] = environment_fingerprint(claim_checks)
    # Token-saver cache hit report, only when the saver
    # actually engaged (saver.cache_report): a plain receipt
    # carries no cache field at all.
    from .saver import cache_report
    cache = cache_report(results)
    if cache is not None:
        summary["cache"] = cache
    if gate is not None:
        summary["strength_gate"] = gate
    route = _prove_route(claim)
    if route is not None:
        summary["route"] = route
    # Silent drift guard (drift.py, CLI check only): warnings ride
    # in under a private key a claim file cannot set (to_dict drops
    # it, claim_hash excludes "_"-keys). Advisory only -- they can
    # never flip a verdict -- so a forged list at the API level can
    # at worst add capped warning text to its own receipt.
    raw_warnings = claim.get("_drift_warnings") \
        if isinstance(claim, dict) else None
    if isinstance(raw_warnings, list):
        drift_warnings = [w[:500] for w in raw_warnings[:8]
                          if isinstance(w, str) and w]
        if drift_warnings:
            summary["warnings"] = drift_warnings
    # Every emitter renders from this summary (or its checks), so
    # exact-scrubbing here covers terminal/json/markdown/JUnit/
    # SARIF/GitHub-summary/bundle/history in one place. The claim
    # hash above is of the real claim, computed before scrubbing.
    known = _known_secret_values(claim)
    for value in _collect_labelled_values(results):
        if value not in known:
            known.append(value)
    # Bound the echo, not the judgement: checks already ran on
    # the full path/command/url/needle and claim_hash above is
    # of the real claim, so capping each recorded string here
    # (name, detail, evidence, task, strength suggestions)
    # bounds terminal/JSON/markdown/JUnit/SARIF/bundle/history/
    # MCP in one place. A copied evidence path cut here is
    # restored to its bundle-relative copy by write_bundle
    # (_restore_copied_evidence sees scrubbed != original).
    return _redact_secrets_obj(
        _bound_echo(_scrub_known_secrets(summary, known)))


def terminal_verdict(claim: dict, results: list,
                     min_strength=None) -> str:
    from .strength import strength_gate_line, strength_line
    summary = summarize(claim, results, min_strength=min_strength)
    mark = {"pass": "PASS", "fail": "FAIL", "error": "ERROR"}
    lines = [f"Receipt for: "
             f"{log_safe(redact_text(str(summary['task'] or '(no task stated)')))}"]
    # Identical check/warning/non-claim lines collapse to one
    # with an (xN) count (same rule as compact): repetition is
    # cut, the count -- and passed/total below -- stay honest.
    check_lines = []
    for r in summary["checks"]:
        name = log_safe(redact_text(
            str(r.get("name") or r.get("type") or "check")))
        timing = format_duration(_duration_of(r))
        check_lines.append(f"  [{mark[_status_of(r)]}] {name}: "
                     f"{log_safe(redact_text(str(r.get('detail', ''))))} "
                     f"({timing})")
    lines.extend(_dedupe_lines(check_lines))
    lines.append(
        f"Verdict: {summary['verdict']}"
        f"{_light_suffix(summary)} "
        f"({summary['passed']}/{summary['total']} checks passed, "
        f"{format_duration(summary['duration_seconds'])} check time)")
    lines.append(strength_line(summary["proof_strength"]))
    lines.append(_requirements_line(summary))
    gate = summary.get("strength_gate")
    if gate is not None:
        lines.append(strength_gate_line(gate))
    lines.extend(_dedupe_lines(
        [f"  [warn] {log_safe(redact_text(warning))}"
         for warning in summary.get("warnings") or []]))
    if summary["verdict"] == "PASS":
        lines.append("Does not prove:")
        lines.extend(_dedupe_lines(
            [f"  - {log_safe(redact_text(str(item)))}"
             for item in summary.get("non_claims") or []]))
    else:
        lines.extend(_dedupe_lines(
            [log_safe(redact_text(str(item)))
             for item in summary.get("non_claims") or []]))
    if summary["verdict"] != "PASS":
        if summary["verdict"] == "PARTIAL":
            lines.append(
                "Not done. Requirements coverage is partial: "
                "map each NOT PROVEN requirement to a check "
                "that proves it (or finish that work first), "
                "then re-run showproof. A partial receipt is "
                "not a PASS.")
        elif gate is not None and not gate["passed"] \
                and verdict(results) == "PASS":
            lines.append(
                "Not done. Every check passed, but the proof is "
                "too weak for the gate: strengthen the claim "
                "(see `showproof lint`), then re-run showproof.")
        elif gate is not None and not gate["passed"]:
            lines.append(
                "Not done. Fix the failing checks' work, "
                "strengthen past the gate; re-run showproof.")
        else:
            lines.append(
                "Not done. Fix the failing checks' work first "
                "(claim only if check wrong); re-run showproof.")
    return "\n".join(lines)


def _check_fingerprint(result: dict) -> str:
    """Stable hash of what a check proved: status, detail, evidence.

    Duration is excluded (timing noise is not a proof change).
    Evidence is hashed, never echoed, so delta comparison cannot
    leak paths the receipt redacted.
    """
    def strip_volatile(value):
        if isinstance(value, dict):
            return {k: strip_volatile(v) for k, v in value.items()
                    if k not in ("duration_seconds", "elapsed",
                                 "checked_at", "cached")}
        if isinstance(value, list):
            return [strip_volatile(v) for v in value]
        if isinstance(value, str):
            # Prior receipts carry redacted paths, fresh results
            # may carry absolute ones; compare redacted forms.
            return redact_text(value)
        return value

    payload = json.dumps(
        {"status": _status_of(result),
         "detail": str(result.get("detail", "")),
         "evidence": strip_volatile(result.get("evidence"))},
        sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def _evidence_refs(result: dict) -> list:
    """Evidence by path+hash reference, never pasted content."""
    refs = []
    evidence = result.get("evidence")
    if isinstance(evidence, dict):
        path = evidence.get("path")
        sha = evidence.get("sha256")
        if isinstance(path, str) and path:
            ref = {"path": log_safe(redact_text(path))}
            if isinstance(sha, str) and sha:
                ref["sha256"] = sha[:16]
            refs.append(ref)
    return refs


def _result_warnings(result: dict) -> list:
    """Warning strings anywhere in evidence (visual QA legs)."""
    found = []
    def walk(value, depth=0):
        if depth > 6:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "warnings" and isinstance(item, list):
                    found.extend(str(w) for w in item
                                 if isinstance(w, str))
                else:
                    walk(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                walk(item, depth + 1)
    walk(result.get("evidence"))
    return sorted(set(found))


def _compact_check_row(result: dict) -> dict:
    row = {
        "name": log_safe(redact_text(str(
            result.get("name") or result.get("type") or "check"))),
        "type": _display_type(result),
        "status": _status_of(result),
        "detail": log_safe(redact_text(
            str(result.get("detail", "")))),
    }
    refs = _evidence_refs(result)
    if refs:
        row["evidence_refs"] = refs
    return row


# Compact non-claim shortening: only the exact templates
# non_claims() emits, and only the part the compact head/payload
# already states (verdict, strength score/grade, the
# "does not prove:" label). The full sentences stay verbatim in
# the full receipt (summarize() is untouched); compact stdout
# was repeating "strength 18/100 (weak) ... Proof strength is
# weak (18/100): ..." on one line.
_COMPACT_NON_CLAIM_SUBS = (
    (re.compile(r"^Proof strength is (?:weak|moderate) "
                r"\(\d+(?:\.\d+)?/100\): "), ""),
    (re.compile(r"^This FAIL does not prove the work is wrong "
                r"everywhere — only that the checks above did "
                r"not pass as written\.$"),
     "the work is wrong everywhere; only these checks "
     "failed as written"),
    (re.compile(r"^This PASS covers only the checks listed, "
                r"at the time they ran; anything not checked "
                r"is not proved\.$"),
     "anything beyond the checks listed, at run time"),
)


def _compact_non_claim(text: str) -> str:
    for pattern, replacement in _COMPACT_NON_CLAIM_SUBS:
        shortened, count = pattern.subn(replacement, text)
        if count:
            return shortened
    return text


def _dedupe_lines(lines: list) -> list:
    """Identical rendered lines collapse to one, count kept:
    N checks failing the same way is one fact repeated, and
    the (xN) keeps the count honest. Order is first-seen."""
    counts = {}
    order = []
    for line in lines:
        if line not in counts:
            order.append(line)
        counts[line] = counts.get(line, 0) + 1
    return [line if counts[line] == 1
            else f"{line} (x{counts[line]})" for line in order]


def _dedupe_rows(rows: list) -> list:
    """Identical compact rows collapse to one with ``count``.

    The text rendering already collapsed identical failure
    lines to ``(xN)``; the JSON payload repeated the whole row
    (name/type/status/detail/evidence refs) per duplicate.
    Rows differing in any field -- evidence hash included --
    never merge, and sum(count) == len(original rows), so the
    failure count stays derivable beside passed/total."""
    seen = {}
    order = []
    for row in rows:
        key = json.dumps(row, sort_keys=True, default=str)
        if key not in seen:
            seen[key] = dict(row)
            order.append(seen[key])
        seen[key]["count"] = seen[key].get("count", 0) + 1
    for row in order:
        if row["count"] == 1:
            del row["count"]
    return order


def _compact_row_line(tag: str, row: dict) -> str:
    """One failure/changed line, evidence path always shown
    (unless the name/detail already carries it)."""
    line = f"  [{tag}] {row['name']}: {row['detail']}"
    for ref in row.get("evidence_refs") or []:
        path = ref.get("path")
        if path and path not in line:
            line += f" [{path}]"
    if row.get("count", 1) > 1:
        line += f" (x{row['count']})"
    return line


# Suggestion markers naming each cap's exact, gap-specific fix
# (the deliverable/input/self-pin named in the suggestion, not
# just the generic action). Keyed by coach token (strength.
# cap_fix); the fix tail is cut from the matching suggestion.
_CAP_SUGGESTION_MARKERS = {
    "pin-inputs": "provided-input coverage gap",
    "add-independent-anchor": "no independent anchor:",
    "check-named-deliverable": "deliverable coverage gap",
    "fix-git-self-pin": "git contains_commit self-pin",
    "cover-claim-terms": "checks do not mention",
    "replace-placeholders": "replace every REPLACE_ME",
    "substantial-check": "trivial pin",
    "add-acceptance-spec": "tests written and claimed",
    "map-requirements": "strength caps at",
    "fix-requirements": "strength caps at",
    "pin-requirements-manifest": "strength caps at",
}


def _compact_cap(strength: dict):
    """{points, reason, fix} for a binding cap, or None.

    Compact used to drop the cap entirely: a prove FAIL at
    strength 79/gate 80 said only "next:substantial-check~+N",
    so agents added checks that gained 0 under the cap and
    re-proved in a loop. The compact FAIL now names the cap
    reason and the exact fix (gap-specific suggestion tail
    when the scorer wrote one, else strength.cap_fix)."""
    cap = strength.get("cap") \
        if isinstance(strength, dict) else None
    if not isinstance(cap, dict) \
            or not isinstance(cap.get("reason"), str) \
            or not cap["reason"]:
        return None
    from .strength import cap_fix
    token, fix = cap_fix(cap["reason"])
    marker = _CAP_SUGGESTION_MARKERS.get(token)
    suggestions = strength.get("suggestions")
    if marker and isinstance(suggestions, list):
        for suggestion in suggestions:
            if not isinstance(suggestion, str) \
                    or marker not in suggestion:
                continue
            text = suggestion
            # Deliverable/anchor suggestions carry the exact
            # bound after a separator; cut the explanation head
            # there. The rest name the specific gap (which input
            # is unpinned, which pin is a self-pin) before the
            # fix, so the whole suggestion is the exact fix.
            if token == "check-named-deliverable" \
                    and "Fix in place -- " in text:
                text = text.split("Fix in place -- ", 1)[1]
            elif token == "add-independent-anchor" \
                    and "caps at " in text:
                tail = text.split("caps at ", 1)[1]
                if " -- " in tail:
                    text = tail.split(" -- ", 1)[1]
            fix = text.strip()
            break
    points = cap.get("points")
    return {
        "points": points if isinstance(points, (int, float))
        and not isinstance(points, bool) else None,
        "reason": log_safe(redact_text(cap["reason"]))[:300],
        "fix": log_safe(redact_text(fix))[:1000],
    }


def compact_summary(claim: dict, results: list,
                    min_strength=None, since: dict | None = None) -> dict:
    """Token-cheap receipt: verdict, strength, failures only.

    Passing checks stay silent. With ``since`` (a prior receipt
    summary dict), also lists only checks whose status/detail/
    evidence changed, matched by position, plus added/removed.
    """
    summary = summarize(claim, results, min_strength=min_strength)
    strength = summary.get("proof_strength") or {}
    # Silent strength coach: one compact next-best token, only
    # when strength <80 or a component is weak. Recomputed from
    # the breakdown, never trusted from an embedded copy.
    from .strength import next_best_token
    coach = next_best_token(strength)
    cap = _compact_cap(strength)
    non_claims = summary.get("non_claims") or []
    payload = {
        "verdict": summary["verdict"],
        **({"mode": "light"}
           if summary.get("mode") == "light" else {}),
        "passed": summary["passed"],
        "total": summary["total"],
        "proof_strength": {
            "score": strength.get("score"),
            "grade": strength.get("grade"),
            **({"cap": cap} if cap else {}),
        },
        "requirements": {
            key: (summary.get("requirements") or {}).get(key)
            for key in ("declared", "status", "total",
                        "proven", "failed", "not_proven",
                        "undeclared_claims", "errored_claims",
                        "pinned", "source", "complete")},
        "failed": _dedupe_rows(
            [_compact_check_row(r) for r in summary["checks"]
             if _status_of(r) != "pass"]),
        "non_claims_short": (
            _compact_non_claim(
                log_safe(redact_text(str(non_claims[0]))))
            + (f" (+{len(non_claims) - 1})"
               if len(non_claims) > 1 else "")
            if non_claims else ""),
    }
    # Silent fingerprint, compact form: the bare fp is enough
    # to tell two compact receipts ran in the same judging
    # environment; the full breakdown stays in the JSON
    # receipt. Cache counts ride along only when the saver
    # engaged. Neither touches the one-line stdout verdict.
    environment = summary.get("environment") or {}
    if environment.get("fp"):
        payload["env_fp"] = environment["fp"]
    if summary.get("cache") is not None:
        payload["cache"] = summary["cache"]
    if coach:
        payload["next_best"] = coach
    # Drift warnings first (they qualify the receipt itself),
    # then per-check evidence warnings; deduped, order kept.
    # The drift list itself may repeat a warning; collapse it
    # too -- a warning shown once is shown, twice is repetition.
    warnings = list(dict.fromkeys(summary.get("warnings") or []))
    warnings += [w for w in sorted(
        {w for r in summary["checks"] for w in _result_warnings(r)})
        if w not in warnings]
    if warnings:
        payload["warnings"] = [
            log_safe(redact_text(w)) for w in warnings]
    gate = summary.get("strength_gate")
    if gate is not None:
        payload["strength_gate"] = {
            "min_strength": gate.get("min_strength"),
            "passed": gate.get("passed"),
        }
    if since is not None:
        old_checks = since.get("checks") \
            if isinstance(since, dict) else None
        if not isinstance(old_checks, list):
            raise ValueError(
                "since receipt has no checks list; pass a "
                "receipt.json from --bundle or --json")
        changed = []
        unchanged = 0
        for i, result in enumerate(summary["checks"]):
            if i >= len(old_checks) \
                    or not isinstance(old_checks[i], dict):
                row = _compact_check_row(result)
                row["change"] = "added"
                changed.append(row)
            elif _check_fingerprint(old_checks[i]) \
                    != _check_fingerprint(result):
                row = _compact_check_row(result)
                row["change"] = (
                    f"{_status_of(old_checks[i])}->"
                    f"{_status_of(result)}")
                changed.append(row)
            else:
                unchanged += 1
        for old in old_checks[len(summary["checks"]):]:
            if isinstance(old, dict):
                row = _compact_check_row(old)
                row["change"] = "removed"
                changed.append(row)
        payload["changed"] = _dedupe_rows(changed)
        payload["unchanged"] = unchanged
        payload["since_verdict"] = since.get("verdict")
    return payload


def compact_verdict(claim: dict, results: list,
                    min_strength=None, since: dict | None = None,
                    saver: bool = False) -> str:
    """One-line verdict; FAIL lists only failed checks.

    With ``since``, lists only changed checks instead of all
    failures (unchanged failures were already reported).

    Token-saver runs (saver.saver_stdout_mode) always save the
    full receipt file and the CLI prints its path right after
    this stdout, so the non-claim tail -- verbatim in that
    file -- is not repeated here; repeating it plus the
    receipt-path line made saver stdout larger than plain
    --compact. Verdict, strength, gate, next-best, warnings,
    failures and their evidence paths are always shown. A
    non-PASS under a strength cap also prints the cap reason
    and its exact fix: without them the agent cannot tell a
    capped 79 from a weak 79 and loops adding checks that
    gain 0 under the cap.
    """
    payload = compact_summary(claim, results,
                              min_strength=min_strength, since=since)
    strength = payload["proof_strength"]
    head = (f"{'LIGHT ' if payload.get('mode') == 'light' else ''}"
            f"{payload['verdict']} "
            f"{payload['passed']}/{payload['total']} "
            f"strength {strength['score']}/100 "
            f"({strength['grade']})")
    req = payload.get("requirements") or {}
    if req.get("declared"):
        head += (f" requirements {req.get('proven', 0)}/"
                 f"{req.get('total', 0)} proven")
        if req.get("not_proven"):
            head += f", {req['not_proven']} NOT PROVEN"
    gate = payload.get("strength_gate")
    if gate is not None and not gate["passed"]:
        head += f" gate {gate['min_strength']} not met"
    if payload.get("next_best"):
        head += f" next:{payload['next_best']}"
    from .saver import saver_stdout_mode
    if payload["non_claims_short"] \
            and not (saver or saver_stdout_mode(payload)):
        head += f" | does not prove: {payload['non_claims_short']}"
    lines = [head]
    cap = strength.get("cap")
    if cap and payload["verdict"] != "PASS":
        points = cap.get("points")
        shown = f"{points:g}" if isinstance(
            points, (int, float)) else "?"
        lines.append(
            f"  cap {shown}: {cap['reason']} -- "
            f"fix: {cap['fix']}")
    lines += _dedupe_lines(
        [f"  [warn] {warning}"
         for warning in payload.get("warnings") or []])
    if since is not None:
        if not payload["changed"]:
            lines.append(
                f"  no check changes since "
                f"{payload.get('since_verdict') or 'prior receipt'} "
                f"({payload['unchanged']} unchanged)")
        lines += _dedupe_lines(
            [_compact_row_line(row["change"], row)
             for row in payload["changed"]])
    else:
        lines += _dedupe_lines(
            [_compact_row_line(row["status"].upper(), row)
             for row in payload["failed"]])
    return "\n".join(lines)


def load_since_receipt(path: str) -> dict:
    """Load a prior receipt for --since, before any check runs."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise ValueError(
            f"cannot read --since receipt {path}: "
            f"{exc.strerror or exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"--since receipt {path} is not valid JSON: {exc}"
        ) from exc
    if not isinstance(data, dict) \
            or not isinstance(data.get("checks"), list):
        raise ValueError(
            f"--since receipt {path} has no checks list; pass a "
            "receipt.json from --bundle or --json output")
    return data


def _safe_bundle_rel(rel):
    """A bundle-relative evidence reference, or None.

    evidence_map values are documented bundle-relative, and the
    emitters trusted that: a forged/restored map value that was
    absolute ("/home/alice/secret/x.png"), escaping
    ("../../sibling/x.png"), protocol-relative
    ("//evil.example/x.png") or a URL rode verbatim into the
    markdown href/image and the JSON receipt. Only a plain
    relative path that stays inside the bundle is a copy
    reference; anything else is no copy (name-only / degraded
    like any outside path)."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    if rel.startswith(("/", "\\", "~")) \
            or _WINDOWS_ABS_RE.match(rel) \
            or _SCHEME_RE.match(rel):
        return None
    # A colon before any separator reads as a scheme in a
    # markdown href ("javascript:...", "data:...").
    head = re.split(r"[/\\]", rel, maxsplit=1)[0]
    if ":" in head:
        return None
    parts = [part for part in re.split(r"[/\\]", rel)
             if part not in ("", ".")]
    depth = 0
    for part in parts:
        if part == "..":
            depth -= 1
            if depth < 0:
                return None
        else:
            depth += 1
    if not parts or depth == 0:
        return None
    # Original spelling kept: a pre-existing in-bundle file may
    # carry a backslash in its POSIX name, and the href quoting
    # already encodes it.
    return rel


def _safe_evidence_map(evidence_map):
    if not isinstance(evidence_map, dict):
        return None
    safe = {}
    for src, rel in evidence_map.items():
        shown = _safe_bundle_rel(rel)
        if shown is not None and isinstance(src, str):
            safe[src] = shown
    return safe or None


def json_report(claim: dict, results: list,
                evidence_map: dict | None = None,
                min_strength=None) -> str:
    # --json output gets piped into files/issues: same redaction as
    # the bundle receipt, not the raw internal summary. With a
    # bundle, evidence_map ({source: bundle-relative}) keeps copied
    # evidence addressable (per-claim/per-check subdirs) instead of
    # degrading every bundle_copy to a colliding bare basename.
    return _safe_json_dumps(_redact_paths(
        summarize(claim, results, min_strength=min_strength),
        _safe_evidence_map(evidence_map)))


def _evidence_paths(evidence, _depth=0, _seen=None,
                    _known=None) -> list:
    # _known maps bundle-relative copy paths to their size (or
    # None): after the known-secret scrub an evidence value may
    # already BE the bundle copy's relative path, which does not
    # exist relative to the cwd the receipt is rendered from, so
    # the existence stat alone would drop it from the card.
    paths = []
    if _depth > 20:
        return paths
    if isinstance(evidence, (dict, list, tuple)):
        _seen = _seen if _seen is not None else set()
        if id(evidence) in _seen:  # cyclic evidence must not hang/crash
            return paths
        _seen = _seen | {id(evidence)}
    def regular_size(value):
        # One stat per candidate: isfile()+getsize() statted the
        # same evidence two/three times per walk, and every
        # emitter (bundle copy, HTML, markdown) walks it again.
        if not isinstance(value, str):
            return None
        if _known is not None and value in _known:
            size = _known[value]
            return size if isinstance(size, int) else 0
        try:
            st = os.stat(value)
        except OSError:
            return None
        return st.st_size if _stat.S_ISREG(st.st_mode) else None

    if isinstance(evidence, str):
        if regular_size(evidence) is not None:
            paths.append(evidence)
    elif isinstance(evidence, dict):
        # path + bundle_copy are the same evidence twice (checks copy
        # images into the bundle themselves); keep only the copy when
        # both exist with the same size, so galleries don't double up.
        bundle_copy = evidence.get("bundle_copy")
        for key in EVIDENCE_FILE_KEYS:
            value = evidence.get(key)
            size = regular_size(value)
            if size is not None:
                if key == "path" \
                        and regular_size(bundle_copy) == size:
                    continue
                paths.append(value)
            elif isinstance(value, (dict, list, tuple)):
                paths.extend(_evidence_paths(
                    value, _depth + 1, _seen, _known))
    elif isinstance(evidence, (list, tuple)):
        for item in evidence:
            paths.extend(_evidence_paths(
                item, _depth + 1, _seen, _known))
    # Dedupe, keep order (path + bundle_copy often name the same
    # file). One distinct spelling cannot duplicate itself, so it
    # skips the realpath walk entirely -- the common case.
    if len(set(paths)) <= 1:
        return paths[:1]
    seen, out = set(), []
    for path in paths:
        real = os.path.realpath(path)
        if real not in seen:
            seen.add(real)
            out.append(path)
    return out


def _restore_copied_evidence(original, scrubbed, copied,
                             _depth=0):
    """Point scrubbed evidence values back at their bundle copy.

    summarize() exact-scrubs known secrets from every string, so
    evidence whose path carries one (a file named after the
    claim's API key, a directory named for a token) came back as
    "***.png": the copy sat in evidence/ and evidence_files, but
    the card showed no evidence, receipt.md linked nothing, and
    receipt.json's check named a file that does not exist. The
    bundle-relative copy name is already scrubbed, so wherever
    the original value is a copied source AND a scrub (known
    or labelled) would mangle it, the scrubbed twin (same
    position, same shape) becomes the copy's path. A clean
    path keeps its original spelling: an in-cwd artifact's
    cwd-relative location is what identifies it in the
    receipt, with evidence_files naming the copy."""
    if not copied or _depth > 20:
        return scrubbed
    if isinstance(original, str) and original in copied:
        if scrubbed != original \
                or _scrub_secrets(original) != original:
            return copied[original]
        return scrubbed
    if isinstance(original, dict) and isinstance(scrubbed, dict):
        return {
            key: _restore_copied_evidence(
                original.get(key), value, copied, _depth + 1)
            for key, value in scrubbed.items()}
    if isinstance(original, (list, tuple)) \
            and isinstance(scrubbed, list) \
            and len(original) == len(scrubbed):
        return [_restore_copied_evidence(
            item, twin, copied, _depth + 1)
            for item, twin in zip(original, scrubbed)]
    return scrubbed


def _file_digest(path: str) -> str:
    """Streamed SHA-256 (evidence can be a huge video; never read it
    whole into memory just to name a collision)."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same_content_digest(a: str, b: str, digest_a=None):
    """(shared SHA-256 or None, digest_a or None).

    Returning the digests lets the bundle copy record/name by
    them instead of hashing the same (possibly huge) evidence
    repeatedly: the collision path hashed src to compare, hashed
    src again for its collision name, then hashed dest again
    for the receipt."""
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return None, digest_a
        digest_a = digest_a or _file_digest(a)
        shared = digest_a if digest_a == _file_digest(b) else None
        return shared, digest_a
    except OSError:
        return None, digest_a


def _safe_dest_name(base: str, secrets=None, _scrubber=None) -> str:
    """A file name that survives copying/zipping/opening elsewhere:
    no control/bidi chars, no Windows-illegal <>:"/\\|?* (a POSIX
    file literally named "..\\..\\evil.png" unzips on Windows as a
    path escaping evidence/, "a:b.png" is an NTFS alternate data
    stream, and the rest cannot be created on NTFS at all), no
    trailing dot/space (in the stem either: "con .txt" is CON on
    Windows), no Windows-reserved stem (reserved with ANY
    extension chain: "con.tar.gz" is still CON), NFC-normalised,
    at most 200 UTF-8 bytes -- a 240-byte extension used to
    defeat the cap and could push the destination past NAME_MAX
    into an ENAMETOOLONG crash. Normal names pass through."""
    import unicodedata
    # A labelled credential in the file name ("api_key=<secret>.txt")
    # must not become the bundle copy's name: the receipt redacted
    # it, but the shared bundle's file listing carried it verbatim.
    # Known-secret forms (claim/env) scrub the same way. The scrub
    # eats the extension with the value ("api_key=***" for a .png),
    # leaving an extensionless copy no viewer opens by type, so a
    # recognised evidence extension is put back afterwards. The
    # allowlist matters: an arbitrary suffix could BE the secret
    # ("api_key=.hunter2x"), a known format suffix cannot.
    original_ext = os.path.splitext(base)[1].lower()
    if original_ext not in _DEST_KEEP_EXTS:
        original_ext = ""
    scrubbed = _scrub_secrets(base)
    if _scrubber is not None:
        scrubbed = _scrubber(scrubbed)
    else:
        known = list(secrets or []) or _known_secret_values({})
        if known:
            scrubbed = _scrub_known_secrets(scrubbed, known)
    if original_ext and scrubbed != base and not scrubbed.lower(
    ).endswith(original_ext):
        scrubbed += original_ext
    base = unicodedata.normalize(
        "NFC", _DEST_UNSAFE_RE.sub("_", scrubbed)).strip().rstrip(". ")
    if not base or base in (".", ".."):
        base = "evidence-file"
    stem, ext = os.path.splitext(base)
    stem = stem.rstrip(". ")
    if not stem:
        stem = "evidence-file"
    if stem.split(".")[0].strip().lower() in _RESERVED_STEMS:
        stem = "_" + stem
    if len((stem + ext).encode("utf-8")) > 200:
        suffix = "-" + hashlib.sha256(base.encode("utf-8")).hexdigest()[:8]
        if len(ext.encode("utf-8")) > 64:
            ext = ext.encode("utf-8")[:64].decode(
                "utf-8", "ignore").rstrip(". ")
        keep = 200 - len((suffix + ext).encode("utf-8"))
        stem = stem.encode("utf-8")[:max(keep, 1)].decode(
            "utf-8", "ignore").rstrip(". ") + suffix
    return stem + ext


_BUNDLE_RESERVED = frozenset({"index.html", "receipt.json", "receipt.md"})


def _folded_name(name: str) -> str:
    """Name identity on case-insensitive / normalising filesystems
    (default macOS APFS, Windows NTFS): Frame.png vs frame.png and
    NFC vs NFD spellings of one name are ONE file there, so a bundle
    carrying both unzips to a single evidence file and the receipt
    silently points at the wrong bytes."""
    import unicodedata
    return unicodedata.normalize("NFC", name).casefold()


def _stream_copy(src: str, dest: str) -> str:
    """Atomically copy src to dest, returning the SHA-256 of the
    bytes actually written. Temp sibling + os.replace, so a crash
    or concurrent reader never sees torn evidence, and a planted
    symlink at dest is replaced, not followed. If the source
    changes identity/size/mtime while copying (a sibling command
    still writing it), copy once more from the settled file.
    Each attempt reads at most the statted size (+1 byte to
    detect growth): reading to EOF let a still-growing source
    fill the bundle disk before the retry ever ran, the same
    bound checks._copy_evidence already applies. A source still
    changing after the retry raises a source-side OSError, so
    the caller flags the evidence missing instead of publishing
    torn bytes under the receipt."""
    import shutil
    import uuid
    digest = ""
    for attempt in range(2):
        before = os.stat(src)
        tmp = os.path.join(
            os.path.dirname(dest),
            f".copy-{os.getpid()}-{uuid.uuid4().hex}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        hasher = hashlib.sha256()
        copied = 0
        try:
            with open(src, "rb") as fin, os.fdopen(fd, "wb") as fout:
                while copied <= before.st_size:
                    chunk = fin.read(min(
                        1024 * 1024, before.st_size + 1 - copied))
                    if not chunk:
                        break
                    if copied + len(chunk) <= before.st_size:
                        hasher.update(chunk)
                        fout.write(chunk)
                    copied += len(chunk)
            if copied != before.st_size:
                # Grew or shrank under the copy: the temp holds a
                # prefix, never publish it. Retry once from the
                # settled file; still changing is the caller's
                # evidence_missing flag, not torn evidence.
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                if attempt == 0:
                    continue
                err = OSError(
                    "evidence changed size during bundle copy "
                    f"({before.st_size} bytes when statted, "
                    f"{copied} read); re-run against stable "
                    "evidence")
                err.filename = src  # source-side: caller flags it
                raise err
            shutil.copystat(src, tmp)
            # copystat carries setuid/setgid/sticky and
            # group/other write into the shared bundle: a
            # setuid or world-writable evidence file must not
            # stay either after copying. Read/execute and
            # owner-write are preserved (0o600 stays 0o600).
            try:
                os.chmod(tmp, os.stat(tmp).st_mode & 0o755)
            except OSError:
                pass
            os.replace(tmp, dest)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        digest = hasher.hexdigest()
        try:
            after = os.stat(src)
        except OSError:
            break
        if (before.st_ino, before.st_size, before.st_mtime_ns) == \
                (after.st_ino, after.st_size, after.st_mtime_ns):
            break
    return digest


def _is_bundle_recursion_source(src_real: str, bundle_real: str) -> bool:
    """Prior-bundle / archive-carrying-bundle evidence source.

    Copying it into a fresh bundle makes evidence-of-evidence:
    the other-agent solar zip held evidence/evidence duplicates
    because a release archive packed after `--bundle evidence/`
    swept the prior bundle inside, then travelled as evidence.
    Refuse (caller flags evidence_missing) when the source sits
    under another bundle's evidence/ (receipt markers beside
    it), under evidence/evidence or .git/.showproof, or is a
    zip/tar whose members carry .git, nested evidence, or a
    prior bundle. Evidence already in THIS bundle is the
    caller's bundle_copy path and never reaches here as a copy.
    """
    if src_real == bundle_real or src_real.startswith(
            bundle_real + os.sep):
        return False
    segments = [seg.casefold() for seg in src_real.split(os.sep)]
    if ".git" in segments or ".showproof" in segments:
        return True
    if any(a == b == "evidence"
           for a, b in zip(segments, segments[1:])):
        return True
    parts = src_real.split(os.sep)
    for index, segment in enumerate(parts[:-1]):
        if segment.casefold() != "evidence":
            continue
        parent = os.sep.join(parts[:index]) or os.sep
        if os.path.isfile(os.path.join(parent, "index.html")) \
                and os.path.isfile(
                    os.path.join(parent, "receipt.json")):
            return True
    # Archive source (file check on a release zip): member names
    # only, bounded, nothing extracted.
    try:
        import tarfile
        import zipfile
        names = []
        if zipfile.is_zipfile(src_real):
            with zipfile.ZipFile(src_real) as archive:
                names = archive.namelist()[:100000]
        elif tarfile.is_tarfile(src_real):
            with tarfile.open(src_real) as archive:
                names = [m.name for m in archive.getmembers()[:100000]]
    except Exception:
        return False
    folded = [name.replace("\\", "/").casefold() for name in names]
    bundle_dirs = {
        name.rpartition("/")[0] for name in folded
        if name.rpartition("/")[2] == "index.html"
        and (name.rpartition("/")[0] == "evidence"
             or name.rpartition("/")[0].endswith("/evidence"))}
    for name in folded:
        segs = name.split("/")
        if ".git" in segs or ".showproof" in segs:
            return True
        if any(a == b == "evidence" for a, b in zip(segs, segs[1:])):
            return True
        if name.rpartition("/")[0] in bundle_dirs and \
                name.rpartition("/")[2] in (
                    "index.html", "receipt.json", "receipt.md"):
            return True
    return False


def _copy_evidence(results: list, bundle_dir: str, uncopied=None,
                   secrets=None):
    """Copy file evidence into bundle/evidence/.

    Returns ({src: bundle_rel}, {bundle_rel: sha256 of the copy}).
    The copy hash is recorded in the receipt so a reader can verify
    the bundle bytes are the bytes the receipt describes, and a
    copy that no longer matches the check's own sha256 (evidence
    changed after the check ran) is visible instead of silent.
    Evidence that exists but cannot be read (chmod 000, owned by
    another user, vanished after the check) is appended to
    `uncopied` when given instead of crashing the whole bundle
    with a raw PermissionError naming the local path: the caller
    flags it evidence_missing like a missing file. Destination
    failures (disk full, unwritable bundle) still raise."""
    copied, hashes = {}, {}
    failed = set()
    # Resolve the destination-name scrubber once. secrets=None
    # means "verifier-env secrets" (what _safe_dest_name falls
    # back to per file -- an os.environ scan plus a sensitive-key
    # judgement per variable, repeated for every evidence file);
    # an explicit empty list means the caller already collected
    # claim+env secrets and found none, so no fallback at all.
    if secrets is None:
        secrets = _known_secret_values({})
    if secrets:
        from .strength import make_secret_scrubber
        dest_scrubber = make_secret_scrubber(secrets)
    else:
        dest_scrubber = lambda name: name  # noqa: E731
    evidence_dir = os.path.join(bundle_dir, "evidence")
    bundle_real = os.path.realpath(bundle_dir)
    occupied = None  # folded name -> exact name in evidence_dir
    # Folded bundle-relative path -> exact path, for every file
    # this receipt claims. Copies into evidence/ already kept
    # case/NFD twins distinct there, but evidence a check had
    # already placed in the bundle (check-0/Frame.png beside
    # Check-0/frame.png, Evidence/frame.png beside a copied
    # evidence/Frame.png) registered both spellings: one file
    # on APFS/NTFS, so the shared bundle unzipped to a single
    # evidence file and the receipt pointed at the wrong bytes.
    claimed = {}
    for result in results:
        srcs = _evidence_paths(result.get("evidence"))
        # Bundle-relative references _evidence_paths dropped
        # (they do not exist relative to the cwd): a restored
        # receipt naming "evidence/shot.png" still names the
        # copy in this bundle. Collect the raw file-key/string/
        # list spellings that resolve inside the bundle.
        raw_stack = [result.get("evidence")]
        raw_seen = set()
        while raw_stack:
            item = raw_stack.pop()
            if isinstance(item, str):
                if item not in srcs and not os.path.isabs(item) \
                        and not os.path.lexists(item):
                    normalised = os.path.normpath(item)
                    if normalised != ".." \
                            and not normalised.startswith(
                                ".." + os.sep) \
                            and _folded_name(
                                normalised.replace(os.sep, "/")
                            ) not in _BUNDLE_RESERVED \
                            and os.path.isfile(os.path.join(
                                bundle_dir, normalised)):
                        srcs.append(item)
            elif isinstance(item, dict):
                if id(item) in raw_seen:
                    continue
                raw_seen.add(id(item))
                for key in EVIDENCE_FILE_KEYS:
                    if key in item:
                        raw_stack.append(item[key])
            elif isinstance(item, (list, tuple)):
                if id(item) in raw_seen:
                    continue
                raw_seen.add(id(item))
                raw_stack.extend(item)
        for src in srcs:
            if src in copied or src in failed:
                continue
            # Checks may already copy evidence into the bundle
            # (bundle_copy). Don't copy it a second time into
            # evidence/ — link to where it already sits. Except the
            # receipt's own filenames: evidence sitting at
            # bundle/index.html would be overwritten by the receipt
            # page and the evidence link would point at the receipt
            # itself, so that evidence is copied into evidence/.
            # A bundle-relative reference ("evidence/shot.png",
            # as a restored receipt or an evidence_map records
            # it) names the copy already in this bundle when no
            # such file exists relative to the cwd: relink it
            # instead of flagging present evidence missing and
            # leaving the copy unlinked. The cwd spelling wins
            # when both exist (it is the judged artifact).
            effective_src = src
            if not os.path.isabs(src) and not os.path.lexists(src):
                normalised = os.path.normpath(src)
                if normalised != ".." and not normalised.startswith(
                        ".." + os.sep):
                    candidate = os.path.join(bundle_dir, normalised)
                    if os.path.isfile(candidate):
                        effective_src = candidate
            src_real = os.path.realpath(effective_src)
            if src_real.startswith(bundle_real + os.sep):
                rel = os.path.relpath(
                    src_real, bundle_real).replace(os.sep, "/")
                if _folded_name(rel) not in _BUNDLE_RESERVED:
                    twin = claimed.get(_folded_name(rel))
                    if twin is not None and twin != rel:
                        # Case/NFD twin of an already-claimed
                        # bundle file: rename this one in place
                        # to a folded-distinct name (copying it
                        # into evidence/ would leave the twin in
                        # the tree, and the zip would still
                        # collide on APFS/NTFS).
                        parent, _, leaf = rel.rpartition("/")
                        stem, ext = os.path.splitext(leaf)
                        n = 2
                        while True:
                            cand_leaf = f"{stem}-{n}{ext}"
                            cand_rel = (f"{parent}/{cand_leaf}"
                                        if parent else cand_leaf)
                            if _folded_name(cand_rel) not in claimed \
                                    and _folded_name(cand_rel) \
                                    not in _BUNDLE_RESERVED \
                                    and not os.path.lexists(
                                        os.path.join(
                                            bundle_dir,
                                            *cand_rel.split("/"))):
                                break
                            n += 1
                        cand_path = os.path.join(
                            bundle_dir, *cand_rel.split("/"))
                        try:
                            os.replace(src_real, cand_path)
                        except OSError:
                            pass  # copy path below still registers
                        else:
                            src_real, rel = cand_path, cand_rel
                    if claimed.get(_folded_name(rel)) not in (
                            None, rel):
                        pass  # rename failed: fall through to copy
                    else:
                        claimed[_folded_name(rel)] = rel
                        try:
                            if os.stat(src_real).st_nlink > 1:
                                # Hardlinked to a name outside the
                                # bundle: the "copy" is the outside
                                # file, and editing that name after
                                # the receipt is written silently
                                # changes the bundle's evidence.
                                # Snapshot in place (temp + replace
                                # breaks the link, bytes unchanged).
                                hashes[rel] = _stream_copy(
                                    src_real, src_real)
                            else:
                                hashes[rel] = _file_digest(src_real)
                        except OSError:
                            failed.add(src)
                            if uncopied is not None:
                                uncopied.append(src)
                            continue
                        copied[src] = rel
                        continue
            if _is_bundle_recursion_source(src_real, bundle_real):
                # Evidence-of-evidence: never copy a prior bundle,
                # .git/.showproof state, or an archive carrying
                # them into this bundle (box-in-box duplicates).
                failed.add(src)
                if uncopied is not None:
                    uncopied.append(src)
                continue
            if os.path.islink(evidence_dir):
                os.unlink(evidence_dir)  # never copy through a symlink
            if os.path.lexists(evidence_dir) \
                    and not os.path.isdir(evidence_dir):
                raise ValueError(
                    "evidence bundle path exists and is not a "
                    f"directory: {display_path(evidence_dir)} "
                    "(rename or remove it, or choose another "
                    "--bundle directory)")
            os.makedirs(evidence_dir, exist_ok=True)
            if occupied is None:
                occupied = {}
                for existing in os.listdir(evidence_dir):
                    occupied.setdefault(_folded_name(existing), existing)
            base = _safe_dest_name(os.path.basename(src), secrets,
                                   dest_scrubber)
            stem, ext = os.path.splitext(base)
            digest = None
            attempt = 0
            name = base
            while True:
                if attempt == 0:
                    name = base
                else:
                    if digest is None:
                        try:
                            digest = _file_digest(effective_src)
                        except OSError:
                            failed.add(src)
                            if uncopied is not None:
                                uncopied.append(src)
                            break
                    extra = "" if attempt == 1 else f"-{attempt}"
                    name = f"{stem}-{digest[:8]}{extra}{ext}"
                dest = os.path.join(evidence_dir, name)
                folded = _folded_name(name)
                if folded in occupied and occupied[folded] != name:
                    attempt += 1  # case/NFD twin already claimed
                    continue
                cand_rel = f"evidence/{name}"
                twin = claimed.get(_folded_name(cand_rel))
                if twin is not None and twin != cand_rel:
                    # Twin of claimed in-bundle evidence under a
                    # case-variant directory (Evidence/frame.png
                    # vs this evidence/Frame.png): occupied only
                    # sees inside evidence/ itself.
                    attempt += 1
                    continue
                if os.path.islink(dest):
                    # _stream_copy replaces the link itself
                    # (temp + os.replace), never its target.
                    # Unlinking first destroyed the evidence
                    # when the source WAS this symlink (a
                    # bundle-relative reference to
                    # evidence/link.txt): the copy then failed
                    # source-side and the link was gone.
                    break
                if not os.path.exists(dest):
                    break
                shared, digest = _same_content_digest(
                    effective_src, dest, digest) \
                    if os.path.isfile(dest) else (None, digest)
                if shared is not None:
                    # Identical: reuse -- unless the existing
                    # copy is hardlinked outside the bundle, in
                    # which case reuse keeps the outside name
                    # able to rewrite the bundle's evidence
                    # after the receipt hashed it. Recopying
                    # (temp + replace) snapshots it.
                    try:
                        if os.stat(dest).st_nlink > 1:
                            shared = _stream_copy(
                                effective_src, dest)
                    except OSError:
                        failed.add(src)
                        if uncopied is not None:
                            uncopied.append(src)
                        break
                    copied[src] = f"evidence/{name}"
                    hashes[copied[src]] = shared
                    break
                attempt += 1
            occupied[_folded_name(name)] = name
            if src not in copied and src not in failed:
                try:
                    hashes[f"evidence/{name}"] = _stream_copy(
                        effective_src, dest)
                except OSError as exc:
                    # Source-side failure (unreadable/vanished):
                    # flag it missing. Anything naming the temp
                    # destination (disk full, unwritable bundle)
                    # is the bundle's problem and stays loud.
                    if not exc.filename or os.path.abspath(
                            exc.filename) != os.path.abspath(
                                effective_src):
                        raise
                    failed.add(src)
                    if uncopied is not None:
                        uncopied.append(src)
                else:
                    copied[src] = f"evidence/{name}"
            if src in copied:
                claimed[_folded_name(copied[src])] = copied[src]
    return copied, hashes

def _evidence_label(src: str, evidence) -> str:
    base = os.path.basename(src).lower()
    if "contact" in base:
        return "Contact sheet"
    if base.startswith("frame-") or "frame" in base:
        return "Extracted frame"
    if "screenshot" in base or "shot" in base:
        return "Screenshot"
    return os.path.basename(src)


def _evidence_html(evidence, copied: dict, check_name: str = "",
                   _items=None, _sizes=None, _known=None) -> str:
    import html
    figures, links = [], []
    # Display name, extension and size come from the bundle copy,
    # never the source: the source basename rode verbatim into
    # figcaption/alt/link text, so a file named
    # "api_key=<secret>.png" leaked the secret into index.html
    # even though its copy and every receipt string were
    # scrubbed, and a source changed after copying misstated the
    # copy's size and embed decision.
    # write_bundle passes one shared map: rebuilding it per card
    # made a bundle with C evidence files pay C dict builds of
    # size C (quadratic in evidence count).
    known = _known if _known is not None else {
        rel: (_sizes or {}).get(rel) for rel in copied.values()}
    paths = _evidence_paths(evidence, _known=known)
    for src in paths:
        rel = copied.get(src) or (src if src in known else None)
        if not rel:
            continue
        label = _strip_bidi(_evidence_label(rel, evidence))
        base = _strip_bidi(os.path.basename(rel))
        size = known.get(rel)
        if size is None:
            try:
                size = os.path.getsize(src)
            except OSError:
                size = 0
        href = html.escape(_url_path(rel), quote=True)
        if (os.path.splitext(rel)[1].lower() in IMAGE_EXTS
                and size <= MAX_EMBED_BYTES):
            alt = label if label != base else f"Evidence image {base}"
            if check_name:
                alt = f"{alt} for {check_name}"
            alt_attr = html.escape(_truncate(alt, 300), quote=True)
            # A scaled-down screenshot is unreadable evidence: link to
            # the full-size copy. SVG is active content, so it
            # downloads instead of navigating (same rule as files).
            if os.path.splitext(rel)[1].lower() == ".svg":
                link = (f'<a href="{href}" download '
                        f'aria-label="Download evidence: {alt_attr}">')
            else:
                link = (f'<a href="{href}" '
                        f'aria-label="View full-size evidence: {alt_attr}">')
            figures.append(
                f'<figure>{link}<img src="{href}" '
                f'alt="{alt_attr}" '
                f'loading="lazy" decoding="async"></a>'
                f'<figcaption>{html.escape(label)} · '
                f'{html.escape(base)} · {_human_size(size)}</figcaption>'
                f'</figure>')
        else:
            # download: evidence may be active content (.html/.svg/.js);
            # a click must save it, not run it in the bundle's origin.
            note = (" (too large to embed)" if size > MAX_EMBED_BYTES
                    and os.path.splitext(rel)[1].lower() in IMAGE_EXTS
                    else "")
            links.append(
                f'<li><a href="{href}" download>'
                f'{html.escape(base)}</a> '
                f'<span class="fsize">{_human_size(size)}{note}</span></li>')
    parts = []
    if figures:
        parts.append('<div class="gallery">' + "".join(figures) + "</div>")
    if links:
        parts.append('<ul class="files">' + "".join(links) + "</ul>")
    if isinstance(evidence, dict):
        shown = {k: v for k, v in evidence.items()
                 if k not in EVIDENCE_FILE_KEYS}
        if shown:
            raw = _strip_bidi(_truncate(
                _safe_json_dumps(_redact_paths(shown, copied,
                                               _items=_items)),
                _MAX_RAW_CHARS))
            parts.append(
                "<details><summary>Raw evidence</summary>"
                f'<pre tabindex="0" aria-label="Raw evidence">'
                f"{html.escape(raw)}</pre>"
                "</details>")
    elif evidence and not paths:
        raw = _strip_bidi(_truncate(str(_redact_paths(
            evidence, copied, _items=_items)), _MAX_RAW_CHARS))
        parts.append(
            "<details><summary>Raw evidence</summary>"
            f'<pre tabindex="0" aria-label="Raw evidence">'
            f"{html.escape(raw)}</pre></details>")
    return "\n".join(parts)


def _makedirs_friendly(path: str, what: str) -> None:
    """makedirs without the raw errno leak: a parent component
    that is a file (`--junit out.txt/junit.xml`, `--bundle
    out.txt/sub`) used to surface as "[Errno 17] File exists:
    'out.txt'" with no hint which option caused it."""
    try:
        os.makedirs(path, exist_ok=True)
    except (FileExistsError, NotADirectoryError):
        raise NotADirectoryError(
            f"{what} path is blocked by a file, not a "
            f"directory: {display_path(path)}") from None


_DERIVED_FILE_KEYS = frozenset(
    {"bundle_copy", "contact_sheet", "contact-sheet",
     "thumbnail", "poster"})


def _readable_file(path: str) -> bool:
    """Regular file this process can actually open for reading.
    os.access lies for root/capability-dropped processes (a
    chmod-000 file reports readable, then the copy crashes), so
    open it; regular files only, never a FIFO that would block."""
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "rb"):
            return True
    except OSError:
        return False


def _missing_evidence(evidence, _depth=0, _seen=None) -> list:
    """Evidence file paths that could not be copied: missing,
    unreadable, a broken symlink, or not a regular
    file/directory (FIFO, device). They used to vanish silently
    -- _evidence_paths only returns regular files and the HTML
    raw-evidence block hides file keys -- so a PASS card could
    show no evidence and no explanation. A directory is present
    evidence (git checks, exists:true on a folder), not missing.
    A missing derived copy (bundle_copy/thumbnail/...) is not
    flagged when a sibling judged file is present and was
    copied. Bare string / list-of-string evidence (the shapes
    _evidence_paths copies from) is judged too: it used to fall
    through both branches, so evidence="missing.png" or
    ["missing.png"] showed a PASS card with no evidence, no
    missing flag, and an empty evidence_missing. A bare string
    is only judged when it is path-like (a separator, a ~ or ..
    prefix, or a filename extension with no spaces), so prose
    evidence ("all good") is not flagged as a missing file."""
    missing = []
    if _depth > 20:
        return missing
    if isinstance(evidence, str):
        value = evidence
        path_like = bool(value.strip()) \
            and not _SCHEME_RE.match(value) \
            and ("/" in value or "\\" in value
                 or value.startswith("~")
                 or (not any(ch.isspace() for ch in value)
                     and re.search(r"\.[A-Za-z0-9]{1,10}$",
                                   value)))
        if path_like and (not os.path.exists(value) or not (
                os.path.isfile(value)
                or os.path.isdir(value)) or (
                os.path.isfile(value)
                and not _readable_file(value))):
            return [value]
        return missing
    if isinstance(evidence, (dict, list, tuple)):
        _seen = _seen if _seen is not None else set()
        if id(evidence) in _seen:
            return missing
        _seen = _seen | {id(evidence)}
    if isinstance(evidence, dict):
        judged_present = any(
            isinstance(evidence.get(key), str)
            and os.path.isfile(evidence[key])
            for key in EVIDENCE_FILE_KEYS
            if key not in _DERIVED_FILE_KEYS)
        for key in EVIDENCE_FILE_KEYS:
            value = evidence.get(key)
            if isinstance(value, str) and value.strip() \
                    and not _SCHEME_RE.match(value):
                if key in _DERIVED_FILE_KEYS and judged_present:
                    continue
                if not os.path.exists(value) or not (
                        os.path.isfile(value)
                        or os.path.isdir(value)) or (
                        os.path.isfile(value)
                        and not _readable_file(value)):
                    if value not in missing:
                        missing.append(value)
            elif isinstance(value, (dict, list, tuple)):
                for item in _missing_evidence(
                        value, _depth + 1, _seen):
                    if item not in missing:
                        missing.append(item)
    elif isinstance(evidence, (list, tuple)):
        for item in evidence:
            for found in _missing_evidence(item, _depth + 1, _seen):
                if found not in missing:
                    missing.append(found)
    return missing


def _sha_mismatch(evidence, copied: dict, copy_hashes: dict,
                  _depth=0, _seen=None) -> bool:
    """A recorded sha256 in an evidence dict (any nesting)
    disagrees with the bundle copy of a file named beside it.
    Only bundle_copy/path were compared before, so evidence
    keyed by image/file/frame/screenshot, or nested, changed
    after the check with no flag on the card."""
    if _depth > 20 or not isinstance(evidence, (dict, list, tuple)):
        return False
    _seen = _seen if _seen is not None else set()
    if id(evidence) in _seen:
        return False
    _seen = _seen | {id(evidence)}
    if isinstance(evidence, list) or isinstance(evidence, tuple):
        return any(_sha_mismatch(item, copied, copy_hashes,
                                 _depth + 1, _seen)
                   for item in evidence)
    judged = evidence.get("sha256")
    if isinstance(judged, str) \
            and re.fullmatch(r"[0-9a-fA-F]{64}", judged):
        for key in EVIDENCE_FILE_KEYS:
            rel = copied.get(evidence.get(key))
            if rel and copy_hashes.get(rel) not in (
                    None, judged.lower()):
                return True
    return any(_sha_mismatch(value, copied, copy_hashes,
                             _depth + 1, _seen)
               for value in evidence.values()
               if isinstance(value, (dict, list, tuple)))


_BUNDLE_LOCK_STATE = None


def _bundle_lock(bundle_dir: str):
    """Serialise concurrent write_bundle calls on one directory.

    Each receipt file is replaced atomically, but the trio is
    not: two writers (threads, or two CI processes sharing an
    outdir) interleaved so index.html showed one run's PASS
    beside the other run's receipt.json -- a bundle that
    contradicts itself. An flock on the bundle directory fd
    (best-effort, like history's: absent on Windows) makes one
    writer's copy+receipts land whole before the next starts.
    Re-entrant per thread so a nested write to the same bundle
    cannot deadlock against itself."""
    import contextlib
    import threading
    global _BUNDLE_LOCK_STATE
    if _BUNDLE_LOCK_STATE is None:
        _BUNDLE_LOCK_STATE = threading.local()
    held = getattr(_BUNDLE_LOCK_STATE, "held", None)
    if held is None:
        held = _BUNDLE_LOCK_STATE.held = set()
    key = os.path.realpath(bundle_dir)
    if key in held:
        return contextlib.nullcontext()
    try:
        import fcntl
    except ImportError:
        return contextlib.nullcontext()

    @contextlib.contextmanager
    def locked():
        try:
            fd = os.open(bundle_dir, os.O_RDONLY)
        except OSError:
            yield  # cannot lock: best-effort, write unlocked
            return
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except OSError:
                yield  # filesystem without flock: write unlocked
                return
            held.add(key)
            try:
                yield
            finally:
                held.discard(key)
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    return locked()


def write_bundle(claim: dict, results: list, bundle_dir: str,
                 min_strength=None) -> dict:
    """Write index.html + receipt.json + receipt.md + copied evidence.

    Returns the summary dict (with evidence_files, evidence_map,
    evidence_sha256: the hash of each bundle copy's bytes, and
    evidence_missing: display paths of evidence that could not
    be copied)."""
    if os.path.lexists(bundle_dir) and not os.path.isdir(bundle_dir):
        raise NotADirectoryError(
            f"bundle path exists and is not a directory: "
            f"{display_path(bundle_dir)} "
            f"(pass a directory to --bundle)")
    _makedirs_friendly(bundle_dir, "bundle")
    with _bundle_lock(bundle_dir):
        return _write_bundle_locked(
            claim, results, bundle_dir, min_strength=min_strength)


def _write_bundle_locked(claim: dict, results: list,
                         bundle_dir: str,
                         min_strength=None) -> dict:
    import html

    from .strength import strength_gate_line, strength_line
    if os.path.lexists(bundle_dir) and not os.path.isdir(bundle_dir):
        # makedirs(exist_ok=True) on a file leaks a raw
        # "[Errno 17] File exists" with no hint which option
        # caused it; name the bundle path instead.
        raise NotADirectoryError(
            f"bundle path exists and is not a directory: "
            f"{display_path(bundle_dir)} "
            f"(pass a directory to --bundle)")
    _makedirs_friendly(bundle_dir, "bundle")
    # Preflight every output before writing anything: a blocked
    # receipt.md must not leave a new PASS index.html/receipt.json
    # beside a stale receipt from the previous run.
    for name in ("index.html", "receipt.json", "receipt.md"):
        _assert_writable_output(os.path.join(bundle_dir, name))
    uncopied = []
    known_secrets = _known_secret_values(claim)
    copied, copy_hashes = _copy_evidence(
        results, bundle_dir, uncopied, secrets=known_secrets)
    # A check's own sha256 describes the bytes it judged; if the
    # bundle copy hashes differently, the evidence changed after
    # the check (e.g. a later command check rewrote it). Say so on
    # the card instead of letting the receipt imply the copy is
    # the judged artifact. Bundle-local copies: caller results
    # (terminal verdict, history, exit code) are not mutated.
    bundle_results = []
    evidence_missing = []
    for r in results:
        notes = []
        if _sha_mismatch(r.get("evidence"), copied, copy_hashes):
            notes.append(
                "[bundle copy sha256 differs from the checked "
                "sha256: evidence changed after the check ran; "
                "see evidence_sha256 in receipt.json]")
        flagged = set()
        for missing in _missing_evidence(r.get("evidence")) + [
                src for src in _evidence_paths(r.get("evidence"))
                if src in uncopied]:
            if missing in copied or missing in copied.values():
                # Bundle-relative reference relinked to the copy
                # already in the bundle: present, not missing
                # (it only looked missing relative to the cwd).
                continue
            # evidence_missing is added to the summary after
            # summarize()'s known-secret scrub, so scrub here:
            # a missing file named for a secret leaked verbatim
            # in receipt.json even though the detail note (which
            # summarize does scrub) did not.
            shown = _bound_echo(_scrub_known_secrets(
                redact_text(display_path(missing)),
                known_secrets))
            if shown in flagged:
                continue
            flagged.add(shown)
            if shown not in evidence_missing:
                evidence_missing.append(shown)
            notes.append(
                f"[evidence not in bundle: {shown} "
                "(missing, unreadable, a broken symlink, or not "
                "a regular file)]")
        if notes:
            r = dict(r)
            r["detail"] = (
                f"{r.get('detail', '')} " + " ".join(notes)).strip()
        bundle_results.append(r)
    # After the missing/sha notes above, which judge the
    # original paths: evidence a check copied into the bundle
    # itself, under a
    # name carrying a secret bare (known or labelled) or a
    # Windows-illegal spelling, sits on disk under that name
    # even though every receipt string scrubs: rename the copy.
    # A name is clean exactly when _safe_dest_name leaves every
    # component alone -- judging by redact_text instead spelled
    # the scrub "***" where the copy already carried "___",
    # stripped its extension, and drifted it to -2, then -3, -4
    # on every re-run into the same bundle.
    if known_secrets:
        from .strength import make_secret_scrubber
        rename_scrubber = make_secret_scrubber(known_secrets)
    else:
        rename_scrubber = lambda name: name  # noqa: E731
    for src, rel in list(copied.items()):
        shown = "/".join(
            _safe_dest_name(part, known_secrets, rename_scrubber)
            if part not in (".", "..") else part
            for part in rel.split("/"))
        if shown == rel:
            continue
        old_path = os.path.join(bundle_dir, *rel.split("/"))
        if not os.path.isfile(old_path) or os.path.islink(
                old_path):
            continue
        stem, ext = os.path.splitext(shown)
        candidate, n = shown, 2
        # Folded twins of other claimed files count as taken
        # too: renaming onto a case-variant of a claimed name
        # re-created the APFS/NTFS collision _copy_evidence
        # now keeps apart.
        others = {_folded_name(other)
                  for other_src, other in copied.items()
                  if other_src != src}
        while candidate != rel and (
                os.path.lexists(os.path.join(
                    bundle_dir, *candidate.split("/")))
                or _folded_name(candidate) in others):
            candidate = f"{stem}-{n}{ext}"
            n += 1
        if candidate == rel:
            continue
        new_path = os.path.join(bundle_dir, *candidate.split("/"))
        # The scrubbed parent may not exist yet (a secret-named
        # directory); create it, but never through a symlink.
        parent = os.path.dirname(new_path)
        probe = bundle_dir
        linked = False
        for part in candidate.split("/")[:-1]:
            probe = os.path.join(probe, part)
            if os.path.islink(probe):
                linked = True
                break
        if linked:
            continue
        try:
            os.makedirs(parent, exist_ok=True)
            os.replace(old_path, new_path)
        except OSError:
            continue
        copied[src] = candidate
        if rel in copy_hashes:
            copy_hashes[candidate] = copy_hashes.pop(rel)
        # An emptied secret-named directory still carries the
        # name in the shared bundle's listing; drop it if empty.
        old_parent = os.path.dirname(old_path)
        while os.path.abspath(old_parent) != os.path.abspath(
                bundle_dir):
            try:
                os.rmdir(old_parent)
            except OSError:
                break
            old_parent = os.path.dirname(old_parent)
    summary = summarize(claim, bundle_results,
                        min_strength=min_strength)
    if copied:
        # The scrub may have mangled evidence paths carrying a
        # known secret; point them at their bundle copy so the
        # card, receipt.md and receipt.json all name the file
        # that is actually in the bundle. Copy the check dict:
        # with no known secrets summarize aliases the caller's.
        summary["checks"] = [
            {**check, "evidence": _restore_copied_evidence(
                original.get("evidence"),
                check.get("evidence"), copied)}
            if isinstance(check, dict) else check
            for original, check in zip(
                bundle_results, summary["checks"])]
    copy_sizes = {}
    for rel in copied.values():
        try:
            copy_sizes[rel] = os.path.getsize(
                os.path.join(bundle_dir, *rel.split("/")))
        except OSError:
            pass
    copied_items = _copied_items(copied)
    # Deduped: same-content sources share one copy, and listing
    # it twice made the meta count ("4 evidence file(s)") and
    # evidence_files disagree with evidence_sha256's keys.
    summary["evidence_files"] = sorted(set(copied.values()))
    summary["evidence_map"] = dict(copied)
    summary["evidence_sha256"] = dict(sorted(copy_hashes.items()))
    summary["evidence_missing"] = sorted(evidence_missing)
    passed = summary["verdict"] == "PASS"
    icon = ("✅" if passed
            else "⚠️" if summary["verdict"] == "PARTIAL"
            else "❌")
    banner_cls = ("banner-pass" if passed
                  else "banner-partial"
                  if summary["verdict"] == "PARTIAL"
                  else "banner-fail")
    task = html.escape(_strip_bidi(_truncate(redact_text(
        str(summary["task"] or "(no task stated)"), copied,
        _items=copied_items), 500)))
    title_task = html.escape(_strip_bidi(_truncate(redact_text(
        str(summary["task"] or "(no task stated)"), copied,
        _items=copied_items), 100)))
    n_failed = sum(1 for r in bundle_results
                   if r.get("status") == "fail")
    n_error = len(bundle_results) - summary["passed"] - n_failed
    counts = f"{summary['passed']}/{summary['total']} checks passed"
    if n_failed:
        counts += f" · {n_failed} failed"
    if n_error:
        counts += f" · {n_error} errored"

    cards = []
    known_sizes = {rel: copy_sizes.get(rel)
                   for rel in copied.values()}
    for r in summary["checks"]:
        status = _status_of(r)
        mark_icon, mark_text = {"pass": ("✅", "PASS"),
                                "fail": ("❌", "FAIL"),
                                "error": ("⚠️", "ERROR")}[status]
        detail = _strip_bidi(_truncate(redact_text(
            str(r.get("detail", "")), copied,
            _items=copied_items), 4000))
        name = _strip_bidi(_truncate(redact_text(
            str(r.get("name") or r.get("type") or "check"), copied,
            _items=copied_items), 300))
        cards.append((status != "pass",
            f'<article class="card card-{status}">'
            f'<header><span class="pill pill-{status}">'
            f'<span aria-hidden="true">{mark_icon}</span> {mark_text}</span>'
            f'<span class="ctype">{html.escape(_display_type(r))}</span>'
            f'<span class="ctype">{format_duration(_duration_of(r))}</span></header>'
            f"<h2>{html.escape(name)}</h2>"
            + (f'<p class="detail">{html.escape(detail)}</p>'
               if detail.strip() else "")
            + _evidence_html(r.get('evidence'), copied, name,
                             _items=copied_items,
                             _sizes=copy_sizes,
                             _known=known_sizes)
            + "</article>"))
    if sum(len(card) for _bad, card in cards) \
            > BUNDLE_HTML_CARDS_MAX_CHARS:
        kept, used = set(), 0
        for index in sorted(range(len(cards)),
                            key=lambda i: (not cards[i][0], i)):
            if used + len(cards[index][1]) \
                    <= BUNDLE_HTML_CARDS_MAX_CHARS:
                kept.add(index)
                used += len(cards[index][1])
        omitted_bad = sum(1 for i, (bad, _c) in enumerate(cards)
                          if bad and i not in kept)
        omitted_pass = len(cards) - len(kept) - omitted_bad
        cards = [card for i, card in enumerate(cards)
                 if i in kept]
        cards.append((True,
            '<article class="card card-error"><header>'
            '<span class="pill pill-error">'
            '<span aria-hidden="true">⚠️</span> TRUNCATED</span>'
            "</header><h2>Some check cards omitted</h2>"
            f'<p class="detail">Showing {len(kept)} of '
            f"{len(kept) + omitted_bad + omitted_pass} checks "
            f"({omitted_bad} failing/error and {omitted_pass} "
            "passing omitted) to keep this page openable. "
            "Verdict and counts above are complete; full "
            "per-check detail is in receipt.json.</p></article>"))
    cards = [card for _bad, card in cards]
    if not cards:
        cards.append(
            '<article class="card card-fail"><header>'
            '<span class="pill pill-fail">'
            '<span aria-hidden="true">❌</span> FAIL</span></header>'
            "<h2>No checks</h2>"
            '<p class="detail">No evidence, no receipt. An empty claim '
            "cannot PASS.</p></article>")

    missing_meta = (
        f"<li>{len(summary['evidence_missing'])} evidence "
        "file(s) missing from bundle</li>"
        if summary["evidence_missing"] else "")
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{icon} {summary['verdict']} — Receipt — {title_task}</title>
<style>
:root{{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--text:#17202a;--muted:#46586a;--line:#dfe5ea;--link:#0b57d0;
--pass:#146c2e;--pass-bg:#e6f4ea;--fail:#b00020;--fail-bg:#fdecea;
--error:#8a5a00;--error-bg:#fff4d6}}
@media (prefers-color-scheme:dark){{:root{{--bg:#11161c;--card:#1a222c;
--text:#e8eef4;--muted:#a9bccd;--line:#2c3947;--link:#8ab4f8;--pass:#5fd08a;--pass-bg:#17301f;
--fail:#ff8a94;--fail-bg:#3a1a20;--error:#ffd166;--error-bg:#38300f}}}}
*{{box-sizing:border-box}}
body{{font-family:system-ui,-apple-system,sans-serif;background:var(--bg);
color:var(--text);max-width:900px;margin:0 auto;padding:24px 16px 48px;
line-height:1.5}}
.tagline{{color:var(--muted);margin:0 0 4px}}
h1{{margin:0 0 16px;font-size:28px;line-height:1.25;overflow-wrap:anywhere}}
h1,.card h2,.detail,figcaption,.files{{unicode-bidi:isolate}}
.banner{{border-radius:14px;padding:20px 22px;margin:0 0 14px;
border:1px solid var(--line)}}
.banner-pass{{background:var(--pass-bg);border-color:var(--pass)}}
.banner-fail{{background:var(--fail-bg);border-color:var(--fail)}}
.banner-partial{{background:var(--error-bg);border-color:var(--error)}}
.banner .verdict{{font-size:52px;font-weight:800;line-height:1;margin:0}}
.banner-pass .verdict{{color:var(--pass)}} .banner-fail .verdict{{color:var(--fail)}} .banner-partial .verdict{{color:var(--error)}}
.banner p{{margin:8px 0 0;color:var(--muted)}}
.banner .nonclaims-head{{font-weight:700;color:var(--text)}}
.nonclaims{{margin:4px 0 0;padding-left:20px;color:var(--muted)}}
.meta{{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 20px;
padding:0;list-style:none}}
.meta li{{background:var(--card);border:1px solid var(--line);
border-radius:999px;padding:4px 12px;font-size:13px;color:var(--muted);
overflow-wrap:anywhere}}
a{{color:var(--link);overflow-wrap:anywhere}}
:focus-visible{{outline:3px solid var(--link);outline-offset:2px}}
.meta code{{color:var(--text)}}
.cards{{display:grid;gap:14px}}
.card{{background:var(--card);border:1px solid var(--line);
border-left:6px solid var(--line);border-radius:12px;padding:16px 18px}}
.card-pass{{border-left-color:var(--pass)}} .card-fail{{border-left-color:var(--fail)}}
.card-error{{border-left-color:var(--error)}}
.card header{{display:flex;flex-wrap:wrap;align-items:center;gap:10px}}
.pill{{font-weight:700;font-size:13px;border-radius:999px;padding:3px 10px}}
.pill-pass{{background:var(--pass-bg);color:var(--pass)}}
.pill-fail{{background:var(--fail-bg);color:var(--fail)}}
.pill-error{{background:var(--error-bg);color:var(--error)}}
.ctype{{color:var(--muted);font-size:13px;text-transform:uppercase;
letter-spacing:.06em;overflow-wrap:anywhere}}
.card h2{{margin:10px 0 4px;font-size:18px;overflow-wrap:anywhere}}
.detail{{margin:0;color:var(--muted);overflow-wrap:anywhere}}
.gallery{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));
gap:12px;margin-top:14px}}
figure{{margin:0}} figcaption{{color:var(--muted);font-size:13px;margin-top:6px;
overflow-wrap:anywhere}}
img{{max-width:100%;height:auto;display:block;border:1px solid var(--line);
border-radius:8px;background:var(--bg)}}
.files{{margin:12px 0 0;padding-left:18px;overflow-wrap:anywhere}}
.fsize{{color:var(--muted);font-size:13px}}
details{{margin-top:12px}} summary{{cursor:pointer;color:var(--muted);
padding:6px 0}}
pre{{background:var(--bg);padding:10px;overflow:auto;border-radius:8px;
font-size:13px}}
footer{{color:var(--muted);font-size:13px;margin-top:24px;overflow-wrap:anywhere}}
@media print{{:root{{color-scheme:light;--bg:#fff;--card:#fff;--text:#000;
--muted:#333;--line:#999;--link:#000;--pass:#0a5c22;--pass-bg:#fff;
--fail:#8f0018;--fail-bg:#fff;--error:#6b4700;--error-bg:#fff}}
body{{background:#fff;color:#000}} .card,.banner,figure{{break-inside:avoid}}
img{{max-height:60vh;object-fit:contain}} a{{text-decoration:underline}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;overflow:visible}}
details::details-content{{content-visibility:visible}}}}
@media (forced-colors:active){{.card,.banner,.pill,.meta li{{
border:1px solid CanvasText}} .card{{border-left-width:6px}}}}
</style></head><body><main>
<p class="tagline">Done isn't done until there's a receipt.</p>
<h1>{task}</h1>
<section class="banner {banner_cls}" aria-label="Verdict">
<p class="verdict"><span aria-hidden="true">{icon}</span> {summary['verdict']}{' (light mode)' if summary.get('mode') == 'light' else ''}</p>
<p>{counts}</p>
<p>{html.escape(strength_line(summary['proof_strength']))}</p>
<p>{html.escape(_requirements_line(summary))}</p>
{('<p>' + html.escape(strength_gate_line(summary['strength_gate'])) + '</p>') if summary.get('strength_gate') else ''}
{('<p class="nonclaims-head">Does not prove:</p><ul class="nonclaims">' + ''.join('<li>' + html.escape(str(item)) + '</li>' for item in summary.get('non_claims') or []) + '</ul>') if summary['verdict'] == 'PASS' else ''.join('<p>' + html.escape(str(item)) + '</p>' for item in summary.get('non_claims') or [])}
</section>
<ul class="meta">
<li>Checked <time datetime="{html.escape(summary['checked_at'], quote=True)}"><code>{html.escape(summary['checked_at'])}</code></time></li>
<li>Claim sha256 <code>{summary['claim_hash'][:16]}…</code></li>
<li>{len(summary['evidence_files'])} evidence file(s) in bundle</li>{missing_meta}
<li>Check time <code>{format_duration(summary['duration_seconds'])}</code></li>{'<li>Light mode — not full proof</li>' if summary.get('mode') == 'light' else ''}
</ul>
<div class="cards">{''.join(cards)}</div>
</main>
<footer>Generated by showproof · full claim hash
<code>{summary['claim_hash']}</code> · machine-readable copy:
<a href="receipt.json">receipt.json</a> · paste-ready copy:
<a href="receipt.md">receipt.md</a></footer>
</body></html>
"""
    # Build every payload before writing any of them, then write
    # index.html last: it is the entry point a reader opens, so it
    # only appears once the receipts it links to are in place.
    # The returned summary keeps the full evidence_map (callers use it
    # to build links); the file in the shared bundle must not leak
    # local absolute paths, so it gets the redacted copy.
    file_summary = {k: v for k, v in summary.items()
                    if k != "evidence_map"}
    receipt_json = _safe_json_dumps(_redact_paths(
        file_summary, copied, _items=copied_items))
    receipt_md = _markdown_receipt_summary(
        summary, bool(bundle_results), evidence_map=copied,
        _sizes=copy_sizes)
    _write_text_no_follow(
        os.path.join(bundle_dir, "receipt.json"), receipt_json)
    _write_text_no_follow(
        os.path.join(bundle_dir, "receipt.md"), receipt_md)
    _write_text_no_follow(os.path.join(bundle_dir, "index.html"), page)
    return summary


_XML_UNSAFE_RE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\\ud800-\\udfff\ufffe\uffff"
    "\u00ad\u034f\u061c\u180e\u200b\u200e\u200f\u202a-\u202e"
    "\u2060\u2066-\u206f\ufeff\ufff9-\ufffb\u2028\u2029"
    "\U000e0001\U000e0020-\U000e007f]")


def _xml_safe(text) -> str:
    """Text XML 1.0 can carry: C0 controls other than tab/newline/CR,
    lone surrogates and U+FFFE/U+FFFF are not well-formed anywhere in
    an XML document, attribute or body. ElementTree writes them raw,
    so one control character in a task/detail/filename made the
    whole JUnit file unparseable by CI reporters (and a surrogate
    crashed the write). They become U+FFFD. Bidi/format
    controls too: valid XML, but they reorder the CI report
    pane the file is uploaded to. One regex pass, not a per-char
    Python loop: over a multi-MB JUnit document (hundreds of
    checks with capped-but-large evidence) the loop alone took
    seconds longer than building the document."""
    return _XML_UNSAFE_RE.sub("\ufffd", str(text))


def junit_xml(claim: dict, results: list, min_strength=None) -> str:
    """JUnit XML for CI test reporters: one testcase per check.

    fail -> <failure>, error (or any unknown status) -> <error>,
    pass -> plain testcase. Empty results still emit one
    failing testcase: no evidence, no PASS. Per-case text is
    capped (name 500, detail 4000, evidence 20000 chars, task
    property 2000) so one huge check cannot make an
    unuploadable file; suite counts stay complete.
    """
    import xml.etree.ElementTree as ET

    summary = summarize(claim, results, min_strength=min_strength)
    gate = summary.get("strength_gate")
    failures = sum(1 for r in results if _status_of(r) == "fail")
    # Unknown statuses count as errors: they used to emit a
    # plain testcase with failures=0/errors=0, so a CI reporter
    # read PASS for a verdict the receipt called FAIL.
    errors = sum(1 for r in results if _status_of(r) == "error")
    if not results:
        failures = 1
    if gate is not None and not gate["passed"]:
        # The gate is an assertion the operator opted into: count
        # it, so a CI reporter cannot read green on a gate FAIL.
        failures += 1
    suite = ET.Element("testsuite", {
        "name": "showproof",
        "tests": str(max(len(results), 1)
                     + (1 if gate is not None else 0)),
        "failures": str(failures),
        "errors": str(errors),
        "skipped": "0",
        "time": f"{summary['duration_seconds']:.3f}",
        "timestamp": summary["checked_at"],
    })
    props = ET.SubElement(suite, "properties")
    for key in ("task", "verdict", "claim_hash", "checked_at",
                *(("mode",) if summary.get("mode") else ())):
        # JUnit files get uploaded to CI reporters: redact like the
        # bundle, never emit the raw task/detail/evidence paths.
        ET.SubElement(props, "property", {
            "name": key,
            "value": _truncate(redact_text(str(summary[key])), 2000)})
    if gate is not None:
        for key, value in (
                ("proof_strength", gate["score"]),
                ("min_strength", gate["min_strength"]),
                ("strength_gate", "pass" if gate["passed"]
                 else "fail")):
            ET.SubElement(props, "property", {
                "name": key, "value": str(value)})
        case = ET.SubElement(suite, "testcase", {
            "classname": "showproof.strength",
            "name": f"proof strength gate "
                    f"(>= {gate['min_strength']}/100)",
            "time": "0.000"})
        if not gate["passed"]:
            fail = ET.SubElement(case, "failure", {
                "message": f"proof strength {gate['score']}/100 "
                           f"is below --min-strength "
                           f"{gate['min_strength']}: the checks "
                           f"may pass, but the proof is too weak "
                           f"to trust"})
            fail.text = ("Strengthen the claim (specific needles, "
                         "visual evidence, freshness, a real "
                         "command; see `showproof lint`), then "
                         "re-run.")
    if not results:
        case = ET.SubElement(suite, "testcase",
                             {"classname": "showproof", "name": "no checks"})
        fail = ET.SubElement(case, "failure",
                             {"message": "claim has no checks: no evidence, no receipt"})
        fail.text = "Empty claim cannot PASS."
    for r in summary["checks"]:
        case = ET.SubElement(suite, "testcase", {
            "classname": f"showproof.{_display_type(r)}",
            "name": _truncate(redact_text(
                str(r.get("name") or r.get("type") or "check")), 500),
            "time": f"{_duration_of(r):.3f}",
        })
        detail = _truncate(redact_text(str(r.get("detail", ""))), 4000)
        evidence = r.get("evidence")
        body = detail
        if evidence is not None:
            body += "\n\nevidence: " + _truncate(_safe_json_dumps(
                _redact_paths(evidence)), _MAX_RAW_CHARS)
        status = _status_of(r)
        if status == "fail":
            node = ET.SubElement(case, "failure", {"message": detail or "check failed"})
            node.text = body
        elif status == "error":
            message = detail or "check error"
            if r.get("status") != "error":
                shown_status = _truncate(redact_text(
                    str(r.get("status"))), 50)
                message = (f"unknown check status "
                           f"{shown_status!r}: " + message)
            node = ET.SubElement(case, "error", {"message": message})
            node.text = body
        elif body.strip():
            out = ET.SubElement(case, "system-out")
            out.text = body
    ET.indent(suite)
    # Final pass over the serialized document: the only XML-invalid
    # characters present can come from user text (task/name/detail/
    # evidence), and _xml_safe replaces exactly those.
    return _xml_safe(ET.tostring(
        suite, encoding="unicode", xml_declaration=True)) + "\n"


# Evidence keys that name the artifact a check judged (not a derived
# copy: bundle_copy/contact_sheet/thumbnail/poster point at generated
# files, resolved_path duplicates path in absolute form).
_SARIF_LOCATION_KEYS = ("path", "file", "before", "after", "image",
                        "frame", "screenshot")
_SARIF_SKIP_KEYS = {"bundle_copy", "contact_sheet", "contact-sheet",
                    "thumbnail", "poster", "resolved_path"}


def _sarif_uri(path) -> str | None:
    """Artifact path as a SARIF artifactLocation uri.

    Relative paths pass through; absolute paths under the cwd become
    cwd-relative (run from the repo root and GitHub code scanning
    links the alert to the file); absolute paths outside the cwd
    degrade to the bare file name, like the bundle redaction — a
    SARIF file gets uploaded, so it must not leak local paths.
    URLs are not artifacts and return None.
    """
    if not isinstance(path, str) or not path.strip():
        return None
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path):
        return None
    # display_path also degrades relative paths escaping the cwd
    # ("../../sibling/x.txt"), which a plain pass-through leaked.
    # A labelled credential in the file name itself is scrubbed
    # too: the uploaded SARIF must not carry it in the uri.
    uri = _scrub_secrets(display_path(path.strip()))
    if not uri or uri in (".", ".."):
        return None
    # A claim-supplied relative path is uncapped at load and
    # display_path passes it through: bound the uri echo like
    # every other report string (a >4096-char path names no
    # file an OS will open, so no real location is lost).
    # Lone surrogates (invalid-UTF-8 evidence/claim names via
    # the API or a directory listing) become U+FFFD: quote()
    # encodes strict UTF-8 and crashed the whole SARIF write.
    uri = _strip_surrogates(_bound_echo(uri))
    from urllib.parse import quote
    # A SARIF uri is a URI, not a filesystem path: on Windows
    # display_path hands back backslash separators, and quoting
    # them (%5C) left every sub-directory location unlinkable in
    # code scanning. Only the OS separator converts -- a literal
    # backslash in a POSIX file name stays quoted.
    if os.sep != "/":
        uri = uri.replace(os.sep, "/")
    return "/".join(quote(seg, safe="-._~") for seg in uri.split("/"))


def _sarif_evidence_paths(evidence, _depth=0, _seen=None) -> list:
    """Candidate artifact paths from evidence, existence NOT required:
    a missing file is exactly the failure the alert must point at."""
    paths = []
    if _depth > 20:
        return paths
    if isinstance(evidence, (dict, list, tuple)):
        _seen = _seen if _seen is not None else set()
        if id(evidence) in _seen:
            return paths
        _seen = _seen | {id(evidence)}
    if isinstance(evidence, dict):
        for key in _SARIF_LOCATION_KEYS:
            value = evidence.get(key)
            if isinstance(value, str):
                paths.append(value)
        for key, value in evidence.items():
            if key in _SARIF_SKIP_KEYS:
                continue
            if isinstance(value, (dict, list, tuple)):
                paths.extend(_sarif_evidence_paths(
                    value, _depth + 1, _seen))
    elif isinstance(evidence, (list, tuple)):
        for item in evidence:
            paths.extend(_sarif_evidence_paths(item, _depth + 1, _seen))
    return paths


def _sarif_locations(result: dict, check, claim_path) -> list:
    candidates = _sarif_evidence_paths(result.get("evidence"))
    if isinstance(check, dict):
        for key in ("path", "before", "after"):
            if isinstance(check.get(key), str):
                candidates.append(check[key])
    locations, seen = [], set()
    for candidate in candidates:
        uri = _sarif_uri(candidate)
        if uri and uri not in seen:
            seen.add(uri)
            locations.append({"physicalLocation": {
                "artifactLocation": {"uri": uri},
                "region": {"startLine": 1},
            }})
        if len(locations) >= 5:
            break
    if not locations and claim_path:
        # Fallback only: the claim file is where to look when the
        # check judged no artifact (command, url, ...), not a second
        # location glued onto every alert.
        uri = _sarif_uri(claim_path)
        if uri:
            locations.append({"physicalLocation": {
                "artifactLocation": {"uri": uri},
                "region": {"startLine": 1},
            }})
    return locations


def _sarif_rule(rule_id: str, name: str | None = None) -> dict:
    name = name or "".join(
        part.capitalize() for part in
        re.split(r"[^A-Za-z0-9]+", rule_id) if part) or "Check"
    return {
        "id": rule_id,
        "name": name,
        "shortDescription": {
            "text": f"showproof {rule_id} check did not pass"},
        "fullDescription": {
            "text": f"A showproof {rule_id} check FAILed or errored: "
                    "the claimed evidence was missing, stale, or did "
                    "not match the claim, so the task is not proven "
                    "done."},
        "help": {
            "text": "Fix the evidence (or the claim, if the claim is "
                    "wrong) and re-run `showproof check`. The receipt "
                    "only PASSes when every check passes."},
        "defaultConfiguration": {"level": "error"},
        "properties": {"tags": ["showproof", "proof-of-done"]},
    }


# Controls a SARIF text field cannot carry: C0 other than tab/
# newline, DEL/C1, lone surrogates, U+2028/U+2029. JSON escaping
# made them wire-valid, but code-scanning UIs decode them back:
# an ESC/OSC sequence in a check name/detail repainted or
# hyperlinked the alert pane, and a NUL can fail the upload.
# Every other emitter already strips these (JUnit _xml_safe,
# markdown _MD_CONTROL_RE, terminal log_safe); SARIF was the
# odd one out (loop247).
_SARIF_CONTROL_RE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\\ud800-\\udfff\u2028\u2029]")


def _sarif_text(text: str) -> str:
    # Surrogates keep their U+FFFD spelling (the JSON-safe
    # form every other emitter shows); controls become spaces.
    return _SARIF_CONTROL_RE.sub(
        " ", _strip_bidi(_strip_surrogates(text)))


def sarif_report(claim: dict, results: list, claim_path=None,
                 min_strength=None) -> dict:
    """SARIF 2.1.0 log for GitHub code scanning / editor problem panes.

    One result per FAILed or errored check (ruleId = check type
    for real slug types; a hostile non-slug type becomes a
    redacted slug + hash, never the raw path/secret),
    level error, locations where an artifact path is known, falling
    back to the claim file). A PASS is a valid log with empty
    results, which is what clears previous alerts on re-upload; an
    empty claim still emits one synthetic result, because no
    evidence must never read as no problems. Exit codes are the
    caller's business and unchanged by writing this file.
    """
    from . import __version__

    summary = summarize(claim, results, min_strength=min_strength)
    gate = summary.get("strength_gate")
    checks = claim.get("checks") or []
    # Claim definitions line up with results by index only when the
    # counts match (verify-dir with a claim that failed to load adds
    # a result with no check definition); never guess a location
    # from a misaligned check.
    aligned = len(checks) == len(results)
    rule_ids = []
    for r in summary["checks"]:
        rule_id = _display_type(r)
        if rule_id not in rule_ids:
            rule_ids.append(rule_id)
    if not results:
        rule_ids = ["claim"]
    if gate is not None and not gate["passed"] \
            and "strength-gate" not in rule_ids:
        rule_ids.append("strength-gate")
    # Rule names must be unique within the driver (SARIF
    # reportingDescriptor.name): "file-exists" and "file_exists"
    # both camel-case to FileExists, which strict consumers
    # reject or merge. Later collisions get a numeric suffix.
    rules, used_names = [], set()
    for rule_id in rule_ids:
        rule = _sarif_rule(rule_id)
        if rule["name"] in used_names:
            n = 2
            while f"{rule['name']}{n}" in used_names:
                n += 1
            rule = _sarif_rule(rule_id, f"{rule['name']}{n}")
        used_names.add(rule["name"])
        if rule_id == "strength-gate":
            rule["shortDescription"] = {
                "text": "proof strength below the operator gate"}
            rule["fullDescription"] = {
                "text": "The claim's proof strength scored below "
                        "--min-strength: its checks may pass, but "
                        "the proof is too weak to trust as done."}
            rule["help"] = {
                "text": "Strengthen the claim (specific needles, "
                        "visual evidence, freshness, a real "
                        "command; see `showproof lint`) and "
                        "re-run `showproof check`."}
        rules.append(rule)
    sarif_results = []
    if not results:
        entry = {
            "ruleId": "claim",
            "ruleIndex": 0,
            "level": "error",
            "kind": "fail",
            "message": {"text": "claim has no checks: no evidence, "
                                "no receipt (empty claim cannot PASS)"},
            "properties": {"status": "fail", "checkType": "claim"},
        }
        locations = _sarif_locations({}, None, claim_path)
        if locations:
            entry["locations"] = locations
        sarif_results.append(entry)
    if gate is not None and not gate["passed"]:
        entry = {
            "ruleId": "strength-gate",
            "ruleIndex": rule_ids.index("strength-gate"),
            "level": "error",
            "kind": "fail",
            "message": {"text": (
                f"proof strength {gate['score']}/100 is below "
                f"--min-strength {gate['min_strength']}: the "
                f"checks may pass, but the proof is too weak "
                f"to trust")},
            "partialFingerprints": {"showproof/v1": hashlib.sha256(
                b"strength-gate\0proof strength gate\0"
            ).hexdigest()},
            "properties": {"status": "fail",
                           "checkType": "strength-gate",
                           "proofStrength": gate["score"],
                           "minStrength": gate["min_strength"]},
        }
        locations = _sarif_locations({}, None, claim_path)
        if locations:
            entry["locations"] = locations
        sarif_results.append(entry)
    occurrences = {}
    for index, r in enumerate(summary["checks"]):
        if _status_of(r) == "pass":
            continue
        rule_id = _display_type(r)
        name = _sarif_text(_truncate(redact_text(
            str(r.get("name") or rule_id)), 500))
        status = _status_of(r)
        detail = str(r.get("detail") or "check failed")
        check = checks[index] if aligned and isinstance(
            checks[index], dict) and (
                not checks[index].get("type")
                or checks[index].get("type") == r.get("type")) else None
        entry = {
            "ruleId": rule_id,
            "ruleIndex": rule_ids.index(rule_id),
            "level": "error",
            "kind": "fail",
            "message": {"text": _sarif_text(_truncate(redact_text(
                f"{name} ({rule_id}) {status.upper()}: {detail}"),
                2000))},
            # Fingerprint by occurrence among same rule+name,
            # not global index: inserting an unrelated check
            # before this one used to re-fingerprint the alert,
            # so code scanning closed it and opened a duplicate.
            "partialFingerprints": {"showproof/v1": hashlib.sha256(
                f"{rule_id}\0{name}\0"
                f"{occurrences.get((rule_id, name), 0)}".encode(
                    "utf-8", "replace")).hexdigest()},
            "properties": {
                "status": status,
                "checkName": name,
                "checkType": rule_id,
                "durationSeconds": round(_duration_of(r), 3),
            },
        }
        occurrences[(rule_id, name)] = \
            occurrences.get((rule_id, name), 0) + 1
        locations = _sarif_locations(r, check, claim_path)
        if locations:
            entry["locations"] = locations
        sarif_results.append(entry)
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "showproof",
                "version": __version__,
                "rules": rules,
            }},
            "automationDetails": {"id": "showproof"},
            "invocations": [{
                "executionSuccessful": True,
                "endTimeUtc": summary["checked_at"],
            }],
            "results": sarif_results,
            "properties": {
                "task": _sarif_text(_truncate(redact_text(
                    str(summary["task"] or "")), 500)),
                "verdict": summary["verdict"],
                "passed": summary["passed"],
                "total": summary["total"],
                "claimHash": summary["claim_hash"],
                "checkedAt": summary["checked_at"],
                **({"mode": summary["mode"]}
                   if summary.get("mode") else {}),
            },
        }],
    }


def sarif_json(claim: dict, results: list, claim_path=None,
               min_strength=None) -> str:
    return _safe_json_dumps(sarif_report(
        claim, results, claim_path, min_strength=min_strength))


def _md_mark(result: dict) -> str:
    """Result cell: pass/fail/error, unknown read as ERROR.

    The raw status word used to render verbatim, so a respelled
    "PASS" (or "skipped" for a check that never ran) sat in the
    markdown table under a FAIL banner while the HTML pill,
    JUnit and compare all read it as error. The original word
    stays visible in parentheses, like JUnit's message."""
    mark = {"pass": "✅ PASS", "fail": "❌ FAIL",
            "error": "⚠️ ERROR"}
    status = _status_of(result)
    if result.get("status") == status:
        return mark[status]
    shown = _md_cell(_truncate(str(result.get("status")), 50))
    return f"{mark[status]} ({shown})" if shown else mark[status]


def _md_cell(value) -> str:
    """User text safe inside markdown: no table break-out, no raw
    HTML, no link/image injection ([x](javascript:…) stays text,
    and bare https://… / www.… / a@b.c text is not autolinked
    into a clickable URL or mention in the job summary), no
    emphasis/strikethrough spoofing (**PASS** in a check name
    rendered as a bold verdict), no bidi reordering, and no
    local absolute paths (markdown receipts get pasted)."""
    text = _truncate(redact_text(str(value)), 2000)
    # Controls/surrogates first: a lone surrogate crashed the summary
    # write, and an ESC in a detail repainted the rendered summary.
    # One C regex pass, not a per-character Python join per cell.
    text = _MD_CONTROL_RE.sub(" ", text)
    text = _strip_bidi(text)
    text = (text.replace("\\", "\\\\").replace("|", "\\|")
            .replace("[", "\\[").replace("]", "\\]")
            .replace("`", "\\`").replace("*", "\\*")
            .replace("_", "\\_").replace("~", "\\~")
            .replace("<", "&lt;").replace(">", "&gt;"))
    # Break GFM autolinks last (the backslashes above are already
    # doubled, so these single ones are escapes, rendering as the
    # plain characters): an untrusted task/check name carrying a
    # bare URL or email must not become a clickable link in the
    # job summary or a pasted receipt. \@ also stops @mentions.
    text = text.replace("://", ":\\/\\/").replace("@", "\\@")
    text = re.sub(r"(?i)\b(www)\.", r"\1\\.", text)
    return text.strip()


def _md_line_bytes(line: str) -> int:
    return len(line.encode("utf-8", "backslashreplace")) + 1


def _cap_markdown_table(header: list, rows: list, extra: list,
                        footer: list, max_bytes: int,
                        limit_note: str) -> str:
    """Join header + check rows + extra + footer under max_bytes.

    rows are (is_bad, line): FAIL/ERROR rows are kept before PASS
    rows (a truncated summary must still show what failed), each
    class in claim order. Under the cap the output is exactly the
    uncapped join. Over it, omitted rows/extra lines are counted
    in a truncation note; the header verdict/counts are never
    dropped. A budget too small even for header+footer degrades
    to the verdict line plus the strength-gate line (a gate FAIL
    with every check passing is unexplained without it: "FAIL
    (3/3 checks passed)" and no reason) plus the note, as far as
    they fit."""
    full = header + [line for _bad, line in rows] + extra + footer
    if sum(map(_md_line_bytes, full)) <= max_bytes:
        return "\n".join(full)
    total_bad = sum(1 for bad, _line in rows if bad)
    total_pass = len(rows) - total_bad

    def note(shown_bad, shown_pass, omitted_extra):
        omitted_bad = total_bad - shown_bad
        omitted_pass = total_pass - shown_pass
        text = (f"_Truncated to stay under {limit_note}: showing "
                f"{shown_bad + shown_pass} of {len(rows)} checks "
                f"({shown_bad} failing/error, {shown_pass} "
                f"passing); {omitted_bad + omitted_pass} omitted "
                f"({omitted_bad} failing/error, {omitted_pass} "
                f"passing)")
        if omitted_extra:
            text += f"; {omitted_extra} evidence line(s) omitted"
        return (text + ". Verdict and counts above are complete; "
                "full per-check detail is in the --json output / "
                "evidence bundle._")

    # Reserve room for footer + note (counts change its length by
    # a few bytes; the rebuild loop below enforces the cap).
    budget = (max_bytes - sum(map(_md_line_bytes, footer))
              - _md_line_bytes(note(0, 0, len(extra))) - 2)
    if budget < sum(map(_md_line_bytes, header)):
        # Pin the gate line next to the verdict: the task cell
        # alone can push the header past a near-full summary's
        # remaining budget, and dropping the gate left a FAIL
        # whose counts all passed with no stated reason. The
        # fullmatch shape is strength_gate_line's exact output,
        # so a task quoting "Strength gate:" cannot pin itself.
        pinned = [header[0]] if header else []
        pinned += [
            line for line in header[1:]
            if re.fullmatch(
                r"\*\*Strength gate: (?:PASS|FAIL) "
                r"\(proof strength \d+/100 (?:>=|<) "
                r"--min-strength \d+\)\*\*", line)]
        for lines in (pinned + ["", note(0, 0, len(extra)), ""],
                      pinned + ["", "_Truncated._", ""],
                      pinned):
            text = "\n".join(lines)
            if len(text.encode(
                    "utf-8", "backslashreplace")) <= max_bytes:
                return text
        # A remaining budget too small even for the pinned lines
        # (a summary within ~110 bytes of the cap) used to raw-cut
        # them mid-word, dropping the gate reason entirely. Degrade
        # to a compact verdict + gate line that still states both,
        # then to the verdict alone; only a budget under the
        # verdict word itself raw-cuts.
        verdict_match = re.search(r"\b(PASS|PARTIAL|FAIL)\b",
                                  pinned[0] if pinned else "")
        verdict_word = verdict_match.group(1) \
            if verdict_match else "FAIL"
        compact = []
        gate_match = re.fullmatch(
            r"\*\*Strength gate: (PASS|FAIL) \(proof strength "
            r"(\d+)/100 (>=|<) --min-strength (\d+)\)\*\*",
            pinned[1]) if len(pinned) > 1 else None
        if gate_match:
            gate_word, score, op, minimum = gate_match.groups()
            compact.append(
                f"{verdict_word} — strength gate {gate_word} "
                f"({score}/100 {op} {minimum})")
            compact.append(
                f"{verdict_word} gate {score}{op}{minimum}")
        compact.append(verdict_word)
        for text in compact:
            if len(text.encode("utf-8")) <= max_bytes:
                return text
        raw = "\n".join(pinned).encode(
            "utf-8", "backslashreplace")
        return raw[:max(0, max_bytes)].decode("utf-8", "ignore")
    used = sum(map(_md_line_bytes, header))
    chosen, shown_bad, shown_pass = [], 0, 0
    ordered = ([row for row in rows if row[0]]
               + [row for row in rows if not row[0]])
    for bad, line in ordered:
        cost = _md_line_bytes(line)
        if used + cost <= budget:
            chosen.append(line)
            used += cost
            if bad:
                shown_bad += 1
            else:
                shown_pass += 1
    chosen_extra = []
    for line in extra:
        cost = _md_line_bytes(line)
        if used + cost <= budget:
            chosen_extra.append(line)
            used += cost
    while True:
        lines = (header + chosen + chosen_extra
                 + ["", note(shown_bad, shown_pass,
                             len(extra) - len(chosen_extra))]
                 + footer)
        if sum(map(_md_line_bytes, lines)) <= max_bytes \
                or not (chosen or chosen_extra):
            return "\n".join(lines)
        # Note grew past the reserve: drop the lowest-priority
        # kept line (extra first, then PASS rows, then bad rows).
        if chosen_extra:
            chosen_extra.pop()
        elif shown_pass:
            chosen.pop()
            shown_pass -= 1
        else:
            chosen.pop()
            shown_bad -= 1


def _non_claims_md(summary) -> list:
    """Markdown rendering of summary non_claims (header block,
    so the byte cap trims check rows before these limits)."""
    items = summary.get("non_claims") or []
    if not items:
        return []
    if summary.get("verdict") != "PASS":
        return [f"_{_md_cell(item)}_" for item in items] + [""]
    return (["**Does not prove:**", ""]
            + [f"- {_md_cell(item)}" for item in items]
            + [""])


def _warnings_md(summary) -> list:
    """Drift-guard warnings in the markdown header block, so the
    byte cap trims check rows before the receipt qualifier."""
    return [f"**Warning:** {_md_cell(warning)}"
            for warning in summary.get("warnings") or []] \
        + ([""] if summary.get("warnings") else [])


def github_summary_md(claim: dict, results: list,
                      max_bytes: int = GITHUB_SUMMARY_MAX_BYTES,
                      min_strength=None) -> str:
    """Markdown table for $GITHUB_STEP_SUMMARY (or stdout locally).

    Capped at max_bytes (default under GitHub's 1MB job-summary
    limit): FAIL/ERROR rows first, honest truncation note,
    verdict/counts complete."""
    from .strength import strength_gate_line, strength_line
    summary = summarize(claim, results, min_strength=min_strength)
    icon = ("✅" if summary["verdict"] == "PASS"
            else "⚠️" if summary["verdict"] == "PARTIAL"
            else "❌")
    lines = [
        f"## {icon} showproof: {summary['verdict']}"
        f"{_light_suffix(summary)} "
        f"({summary['passed']}/{summary['total']} checks passed)",
        "",
        f"**Task:** {_md_cell(summary['task'] or '(no task stated)')}",
        "",
        f"**{strength_line(summary['proof_strength'])}**",
        "",
    ]
    lines += [f"**{_md_cell(_requirements_line(summary))}**", ""]
    if summary.get("strength_gate"):
        # Header, not a table row: the byte cap trims rows first,
        # and the gate verdict must survive truncation.
        lines += [f"**{strength_gate_line(summary['strength_gate'])}**",
                  ""]
    lines += _warnings_md(summary)
    lines += _non_claims_md(summary)
    lines += [
        "| Check | Type | Result | Detail |",
        "|---|---|---|---|",
    ]
    rows = []
    if not results:
        rows.append((True, "| (no checks) | — | ❌ FAIL | "
                           "no evidence, no receipt |"))
    for r in summary["checks"]:
        rows.append((r.get("status") != "pass",
            f"| {_md_cell(r.get('name') or r.get('type') or 'check')} "
            f"| {_md_cell(_display_type(r))} "
            f"| {_md_mark(r)} "
            f"| {_md_cell(r.get('detail', ''))}"
            f"{' (' + format_duration(_duration_of(r)) + ')' if _duration_of(r) else ''} |"))
    footer = [
        "",
        f"_Checked {summary['checked_at']} · claim sha256 "
        f"`{summary['claim_hash'][:16]}…`_",
        "",
    ]
    return _cap_markdown_table(
        lines, rows, [], footer, max_bytes,
        "the 1MB GitHub job-summary limit")


def markdown_receipt(claim: dict, results: list,
                     bundle_dir: str | None = None,
                     evidence_map: dict | None = None,
                     max_bytes: int = MARKDOWN_RECEIPT_MAX_BYTES,
                     min_strength=None) -> str:
    """Copy-paste markdown receipt for a PR description or chat message.

    Self-contained: verdict, task, per-check table, evidence links.
    When evidence_map ({source path: bundle-relative path}) is given,
    images embed as markdown images (relative to bundle_dir if given,
    else to the bundle root, matching receipt.md inside the bundle).
    """
    summary = summarize(claim, results, min_strength=min_strength)
    evidence_map = _safe_evidence_map(evidence_map)
    if evidence_map:
        # Same scrub repair as write_bundle: an evidence path
        # carrying a known secret must still link its copy.
        summary["checks"] = [
            {**check, "evidence": _restore_copied_evidence(
                original.get("evidence"),
                check.get("evidence"), evidence_map)}
            if isinstance(check, dict) else check
            for original, check in zip(results, summary["checks"])]
    return _markdown_receipt_summary(
        summary, bool(results), bundle_dir, evidence_map,
        max_bytes)


def _markdown_receipt_summary(summary, has_results,
                              bundle_dir=None, evidence_map=None,
                              max_bytes=MARKDOWN_RECEIPT_MAX_BYTES,
                              _sizes=None):
    """markdown_receipt from an already-computed summary:
    write_bundle summarized once for index/receipt.json and then
    markdown_receipt summarized AGAIN (proof strength, claim
    hash, secret scrub over every check) for receipt.md."""
    from urllib.parse import quote

    from .strength import strength_gate_line, strength_line
    icon = ("✅" if summary["verdict"] == "PASS"
            else "⚠️" if summary["verdict"] == "PARTIAL"
            else "❌")
    lines = [
        f"## {icon} showproof receipt: {summary['verdict']}"
        f"{_light_suffix(summary)} "
        f"({summary['passed']}/{summary['total']} checks passed)",
        "",
        f"**Task:** {_md_cell(summary['task'] or '(no task stated)')}",
        "",
        f"**{strength_line(summary['proof_strength'])}**",
        "",
    ]
    lines += [f"**{_md_cell(_requirements_line(summary))}**", ""]
    if summary.get("strength_gate"):
        lines += [f"**{strength_gate_line(summary['strength_gate'])}**",
                  ""]
    lines += _warnings_md(summary)
    lines += _non_claims_md(summary)
    lines += [
        "| Check | Type | Result | Detail |",
        "|---|---|---|---|",
    ]
    rows = []
    if not has_results:
        rows.append((True, "| (no checks) | — | ❌ FAIL | "
                           "no evidence, no receipt |"))
    for r in summary["checks"]:
        rows.append((r.get("status") != "pass",
            f"| {_md_cell(r.get('name') or r.get('type') or 'check')} "
            f"| {_md_cell(_display_type(r))} "
            f"| {_md_mark(r)} "
            f"| {_md_cell(r.get('detail', ''))}"
            f"{' (' + format_duration(_duration_of(r)) + ')' if _duration_of(r) else ''} |"))
    # Evidence section: embed images, link the rest. Display
    # name/size/extension come from the bundle copy when there
    # is one (see _evidence_html: the source basename can carry
    # a labelled secret and its size can have moved on).
    evidence_lines = []
    evidence_map = _safe_evidence_map(evidence_map)
    known = {rel: (_sizes or {}).get(rel)
             for rel in (evidence_map or {}).values()}
    # A bundle_dir spelled as a URL is not a local bundle: the
    # pasted receipt must not turn evidence links external.
    shown_bundle = display_path(bundle_dir) \
        if bundle_dir and isinstance(bundle_dir, str) \
        and not _SCHEME_RE.match(bundle_dir) else None
    for r in summary["checks"]:
        for src in _evidence_paths(r.get("evidence"),
                                   _known=known):
            rel = (evidence_map or {}).get(src) or (
                src if src in known else None)
            label = _evidence_label(rel or src, r.get("evidence"))
            if rel:
                # bundle_dir as given may be absolute; the pasted
                # receipt must carry the cwd-relative form instead.
                href = os.path.join(shown_bundle, rel) \
                    if shown_bundle else rel
                # Percent-encode so spaces/#/?/() in names keep the
                # link intact; ':' stays for Windows drive prefixes.
                href = "/".join(
                    quote(_strip_surrogates(seg), safe="-._~:")
                    for seg in href.replace(os.sep, "/").split("/"))
                size = known.get(rel)
                if size is None:
                    try:
                        size = os.path.getsize(src)
                    except OSError:
                        size = 0
                if (os.path.splitext(rel)[1].lower() in IMAGE_EXTS
                        and size <= MAX_EMBED_BYTES):
                    evidence_lines.append(f"![{_md_cell(label)}]({href})")
                elif os.path.splitext(rel)[1].lower() in (
                        ".html", ".htm", ".xhtml", ".xht", ".xhtm",
                        ".shtml", ".shtm", ".jhtml", ".phtml",
                        ".mhtml", ".mht", ".hta", ".xml", ".xsl",
                        ".xslt", ".js", ".mjs", ".cjs", ".svg",
                        ".svgz", ".php", ".php3", ".php4", ".php5",
                        ".php7", ".phar", ".asp", ".aspx", ".ashx",
                        ".asmx", ".jsp", ".jspx", ".cfm", ".cfc",
                        ".erb", ".rhtml", ".swf", ".jar", ".xap"):
                    # Browser-active (mhtml/hta/xhtml/svgz render
                    # as a page) and server-template spellings
                    # (a receipt rendered on a static host beside
                    # the bundle must not link a file that host
                    # would execute) alike.
                    # Active content: the HTML bundle downloads
                    # it instead of navigating, and markdown has
                    # no download attribute, so a link here would
                    # run it in the bundle's origin when the
                    # receipt is rendered beside the bundle.
                    # Name only; the file is in the bundle.
                    evidence_lines.append(
                        f"- {_md_cell(os.path.basename(rel))} "
                        "(active-content evidence in the bundle; "
                        "not linked from this receipt)")
                else:
                    note = (f" ({_human_size(size)}, too large to embed)"
                            if size > MAX_EMBED_BYTES
                            and os.path.splitext(rel)[1].lower()
                            in IMAGE_EXTS else "")
                    evidence_lines.append(
                        f"- [{_md_cell(os.path.basename(rel))}]({href})"
                        f"{note}")
            else:
                # No bundle copy: name only, never the local path.
                evidence_lines.append(
                    f"- {_md_cell(label)}: "
                    f"`{_md_cell(os.path.basename(src))}`")
    for r in summary["checks"]:
        for missing in _missing_evidence(r.get("evidence")):
            if missing in known:
                continue  # bundle-relative copy, present by name
            if bundle_dir and not os.path.isabs(missing) \
                    and os.path.isfile(os.path.join(
                        bundle_dir, os.path.normpath(missing))):
                continue  # present in the bundle it references
            evidence_lines.append(
                "- evidence not in bundle: "
                f"`{_md_cell(display_path(missing))}` "
                "(missing, unreadable, a broken symlink, or not "
                "a regular file)")
    # Dedupe repeated evidence (same file under two checks).
    evidence_lines = list(dict.fromkeys(evidence_lines))
    extra = (["", "**Evidence:**", ""] + evidence_lines
             if evidence_lines else [])
    footer = []
    if summary["verdict"] != "PASS":
        gate = summary.get("strength_gate")
        if gate is not None and not gate["passed"] \
                and summary["passed"] == summary["total"] \
                and summary["total"]:
            footer += ["", "**Not done.** Every check passed, "
                           "but the proof is too weak for the "
                           "gate: strengthen the claim, then "
                           "re-run `showproof check`."]
        else:
            footer += ["", "**Not done.** Fix the failing checks, then "
                           "re-run `showproof check`."]
    footer += [
        "",
        f"_Checked {summary['checked_at']} · claim sha256 "
        f"`{summary['claim_hash'][:16]}…` · Done isn't done until "
        f"there's a receipt._",
        "",
    ]
    return _cap_markdown_table(
        lines, rows, extra, footer, max_bytes,
        "the markdown receipt size cap")


def write_junit(claim: dict, results: list, path: str,
                min_strength=None) -> str:
    # No-follow like the bundle files: in the action the default
    # junit path sits inside the (possibly PR-committed) bundle dir,
    # so a planted junit.xml symlink must not redirect the write
    # onto the claim/evidence/a source file.
    parent = os.path.dirname(os.path.abspath(path))
    _makedirs_friendly(
        parent, f"JUnit report {display_path(path)} parent")
    _write_text_no_follow(path, junit_xml(
        claim, results, min_strength=min_strength))
    return path


def write_sarif(claim: dict, results: list, path: str,
                claim_path=None, min_strength=None) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    _makedirs_friendly(
        parent, f"SARIF report {display_path(path)} parent")
    _write_text_no_follow(path, sarif_json(
        claim, results, claim_path,
        min_strength=min_strength) + "\n")
    return path


def snapshot_github_summary():
    """(path, dev, ino, size) of $GITHUB_STEP_SUMMARY before the
    checks run, or None when unset / not a regular file.

    Command checks no longer inherit the variable, but other
    claim-shaped subprocesses (a git fsmonitor hook, a
    claim-supplied chromium_path) still see the step
    environment: without this, one could append a fake PASS
    table -- or 950KB of filler suppressing the real table --
    before the engine appends its own. The caller restores the
    snapshot after the checks and before the summary append, so
    only the engine's table lands. A non-regular target is left
    to the existing output-safety validation, not guarded here.
    """
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        return None
    try:
        st = os.lstat(target)
    except OSError:
        return (target, None, None, 0)
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode):
        return None
    return (target, st.st_dev, st.st_ino, st.st_size)


def restore_github_summary(snapshot) -> None:
    """Truncate $GITHUB_STEP_SUMMARY back to its pre-check size.

    Same inode only, never through a planted symlink; a replaced
    or shrunk summary is a tool error (ValueError, exit 2), not
    a verdict appended to a file the claim rewrote. A summary
    created during the checks is truncated to empty.
    """
    if snapshot is None:
        return
    target, dev, ino, size = snapshot
    import stat as _stat
    try:
        st = os.lstat(target)
    except OSError:
        st = None
    if dev is None:
        if st is None:
            return
        if not _stat.S_ISREG(st.st_mode):
            raise ValueError(
                "$GITHUB_STEP_SUMMARY was replaced during "
                "verification; refusing to append the verdict "
                "to a file the claim rewrote")
        with open(target, "r+b") as fh:
            fh.truncate(0)
        return
    if st is None or not _stat.S_ISREG(st.st_mode) \
            or (st.st_dev, st.st_ino) != (dev, ino) \
            or st.st_size < size:
        raise ValueError(
            "$GITHUB_STEP_SUMMARY was replaced or shrank during "
            "verification; refusing to append the verdict to a "
            "file the claim rewrote")
    if st.st_size > size:
        with open(target, "r+b") as fh:
            fh.truncate(size)


def write_github_summary(claim: dict, results: list,
                         min_strength=None) -> str:
    """Append to $GITHUB_STEP_SUMMARY when set, else return markdown
    for the caller to print. Returns the markdown either way.

    The 1MB limit is on the whole summary file, and earlier steps
    may already have appended to it, so our budget is what remains
    under the cap -- not a fresh 950KB of our own."""
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        return github_summary_md(claim, results,
                                 min_strength=min_strength)
    try:
        existing = os.path.getsize(target)
    except OSError:
        existing = 0
    budget = GITHUB_SUMMARY_MAX_BYTES - existing
    if budget <= 0:
        # Never silent: a missing verdict table with no explanation
        # reads as "the action did not run". The verdict itself is
        # unaffected (exit code, bundle, log all still carry it).
        print("showproof: warning: $GITHUB_STEP_SUMMARY is already "
              f"{existing} bytes (budget {GITHUB_SUMMARY_MAX_BYTES}); "
              "verdict table not appended to the job summary",
              file=sys.stderr)
        return ""
    md = github_summary_md(claim, results, max_bytes=budget,
                           min_strength=min_strength)
    with open(target, "ab") as fh:
        fh.write(md.encode("utf-8", "backslashreplace"))
    return md
