"""Claim loading and schema validation.

A claim is what an agent says it did, plus machine-checkable checks.
Accepted formats: JSON (.json) and a practical YAML subset (.yaml/.yml):
nested maps by indentation, lists with "- ", list-of-maps, inline lists
[a, b], inline maps {k: v}, quoted/plain scalars, numbers, true/false/null,
comments and block scalars (| and >, with -/+ chomping). Anchors/aliases,
tags, merge keys and multiple documents are outside the subset. Anything
outside the subset raises ClaimError with the offending line instead of
guessing. Claim loading never delegates to PyYAML, installed or not: the
same file must mean the same thing on every machine.

Composition: a claim file may carry a top-level "include":
["shared/base.claim.json", ...] list. Included claims' checks are
merged (depth-first, included first, then the including file's own
checks) so teams can reuse proof suites. Include paths resolve
relative to the including file; each included check's relative
paths resolve relative to the file that declared it. Cycles are an
error; including the same file twice (diamond) merges it once,
Freshness limits compose strictest-wins: a suite or
including claim can tighten a merged check's limit, never loosen
it (an explicit per-check limit still wins).

Error contract (settled loop176): every claim-load failure is a
ClaimError whose message starts "{source}: " naming the file that
contains the problem, exactly once as a prefix -- YAML parse
errors "{source}:{line}: ", schema errors "{source}: checks[i]: ",
inline data "{source}: " with the caller's source label. The CLI
adds only "error: ", verify-dir only "[ERROR] " (plus the claim
name when the detail names a different file, e.g. an included
suite), and MCP only "error: ", so no surface doubles or drops
the prefix. Inherent exceptions name more than one file: an
include cycle spells the chain, a missing include names the
including file as prefix and the referenced file in the body,
and the directory error repeats the path inside its suggested
`verify-dir` command.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import re
import sys
import unicodedata
import urllib.parse
from dataclasses import dataclass, field

CHECK_TYPES = ("file", "command", "git", "image", "screenshot",
               "video", "video-score", "diff", "audio", "url",
               "json", "text", "document", "data", "archive")

# Aesthetic-richness floors (beauty/dec18-2), shared by image,
# screenshot, video and video-score: (claim field, evidence
# metric, low, high, integer, label). Deterministic proxies,
# not taste: palette hue families/harmony, subject coverage,
# composition balance, hierarchy layers, gradient/texture.
AESTHETIC_BOUNDS = (
    ("min_palette_hues", "palette_hue_families", 1.1, 12.0,
     False, "palette hue families"),
    ("min_palette_harmony", "palette_harmony", 0.05, 1.0,
     False, "palette harmony"),
    ("min_subject_coverage", "subject_coverage_ratio", 0.001,
     0.95, False, "subject coverage"),
    ("min_composition_balance", "composition_balance", 0.05,
     1.0, False, "composition balance"),
    ("min_hierarchy_layers", "hierarchy_layers", 2, 8,
     True, "hierarchy layers"),
    ("min_gradient_texture", "gradient_texture_ratio", 0.001,
     1.0, False, "gradient/texture presence"),
)
AESTHETIC_FIELDS = frozenset(b[0] for b in AESTHETIC_BOUNDS)

# Runner identities a command check may declare with expect_runner
# beside test-count bounds. A named value is a provenance claim the
# engine verifies against the command / wrapper script / resolved
# make-or-package script; "custom" is the explicit declared-trust
# tier for a runner showproof cannot identify. The list mirrors the
# summary parsers plus the wrapper tools that can invoke them.
EXPECT_RUNNERS = (
    "custom", "pytest", "unittest", "jest", "vitest", "cargo",
    "nextest", "cargo-nextest", "mocha", "dotnet", "vstest",
    "phpunit", "rspec", "node", "deno", "bun", "surefire", "mvn",
    "mvnw", "gradle", "gradlew", "playwright", "exunit",
    "minitest", "crystal", "flutter", "testthat", "scalatest",
    "junit-platform", "pest", "go", "gotestsum", "gtest",
    "catch2", "doctest", "cucumber", "behat", "busted", "testng",
    "jasmine", "robot", "meson", "autotools", "ginkgo", "trial",
    "behave", "forge", "ctest", "bazel", "bazelisk", "tap", "ava",
    "tox", "nox", "swift", "mix", "make", "npm", "yarn", "pnpm",
    "just",
)

# Required field(s) per check type; at least one of each tuple must be present.
_REQUIRED = {
    "file": [("path",)],
    "command": [("command",)],
    "git": [("path",)],
    "image": [("path",)],
    "screenshot": [("path", "url")],
    "video": [("path",)],
    "video-score": [("path",), ("min_score",)],
    "diff": [("before",), ("after",)],
    "audio": [("path",)],
    "url": [("url",)],
    "json": [("path", "data")],
    "text": [("path", "text")],
    "document": [("path",)],
    "data": [("path",)],
    "archive": [("path",)],
}

# Known optional fields per type (unknown fields are an error: typos in a
# claim must fail loudly, not silently weaken the proof).
_FIELDS = {
    "file": {"path", "exists", "min_bytes", "max_bytes", "contains",
             "not_contains", "sha256", "max_age_seconds"},
    # command: min_tests_passed/max_tests_skipped parse the test
    # runner's own summary (pytest/unittest/jest/vitest/cargo/mocha)
    # so exit 0 with zero tests run, or everything skipped, cannot
    # pass as "tests pass". Opt-in; unparseable summary FAILs.
    "command": {"command", "cwd", "timeout", "expect_exit",
                "stdout_contains", "stderr_contains",
                "stdout_not_contains", "stderr_not_contains", "env",
                "min_tests_passed", "max_tests_skipped",
                "expect_runner"},
    # git: path = repo (or any dir inside it). clean/branch/
    # contains_commit/changed_files_max are assertions; evidence always
    # records status porcelain, HEAD sha, and branch.
    "git": {"path", "clean", "branch", "contains_commit",
            "changed_files_max",
            # test_guard: opt-in test-weakening guard (deleted
            # test files / assertion drop / added skips since a
            # base commit). Never default; allowances require a
            # declared reason recorded in the receipt.
            "test_guard"},
    # chart: bar-chart/data-visual proof -- measured bar
    # length ratios vs claimed series/data values, labels and
    # title verified against spec/source text (no OCR),
    # truncated baseline warned. See chart.py.
    "image": {"path", "width", "height", "min_width", "min_height",
              "max_width", "max_height", "not_blank", "min_stdev",
              "no_edge_clipping", "safe_margin_px",
              "min_contrast_ratio", "min_color_diversity",
              "max_blank_region_ratio", "max_empty_band_ratio",
              "max_empty_top_ratio", "max_empty_bottom_ratio",
              "max_empty_left_ratio", "max_empty_right_ratio",
              "max_interior_empty_region_ratio",
              "no_label_collisions", "no_subtitle_intrusion",
              *AESTHETIC_FIELDS,
              "chart",
              "max_age_seconds"},
    # screenshot: path = existing file, url = capture now via headless
    # Chromium (path+url = capture to that path). No contains_text: no OCR.
    "screenshot": {"path", "url", "width", "height", "min_width",
                   "min_height", "max_width", "max_height", "not_blank",
                   "min_stdev", "no_edge_clipping", "safe_margin_px",
                   "min_contrast_ratio", "min_color_diversity",
                   "max_blank_region_ratio", "max_empty_band_ratio",
                   "max_empty_top_ratio", "max_empty_bottom_ratio",
                   "max_empty_left_ratio", "max_empty_right_ratio",
                   "max_interior_empty_region_ratio",
                   "no_label_collisions",
                   "no_subtitle_intrusion",
                   *AESTHETIC_FIELDS,
                   "viewport_width", "viewport_height",
                   "timeout", "wait_ms", "chromium_path",
                   "expect_status", "baseline", "max_mean_diff",
                   "max_changed_fraction", "max_age_seconds",
                   # UI probe (url capture via CDP): multiple
                   # viewports, rendered visible text, console
                   # errors, horizontal overflow, clipped text,
                   # overlapping interactive elements.
                   "viewports", "require_text", "no_console_errors",
                   "no_horizontal_overflow", "no_clipped_elements",
                   "no_overlap"},
    "video": {"path", "min_duration", "max_duration", "width", "height",
              "min_width", "min_height", "max_width", "max_height",
              "has_audio", "frame_at", "not_static",
              # stream-spec assertions (platform-ready shorts):
              # aspect_ratio "9:16" (display dims, rotation-aware),
              # fps bounds, codec allowlists ("h264" or ["h264","hevc"])
              "aspect_ratio", "min_fps", "max_fps",
              "video_codec", "audio_codec",
              *AESTHETIC_FIELDS,
              "max_age_seconds"},
    # video-score profile: "speech" (default, narrated-short
    # calibration) or "sfx" (declared SFX-only/restrained: speech
    # timing + captions skipped, sparse-SFX loudness window).
    "video-score": {"path", "min_score", "captions_burned", "profile",
                    "audio_stream", "timeout", *AESTHETIC_FIELDS,
                    "max_age_seconds"},
    # diff: prove two images match (max_mean_diff) or changed
    # (min_mean_diff). Mean per-pixel diff 0-255 (luma + colour)
    # via visual.diff_images; changed_fraction bounds the share
    # of visibly changed pixels a mean bound cannot see.
    "diff": {"before", "after", "max_mean_diff", "min_mean_diff",
             "max_changed_fraction", "min_changed_fraction",
             "same_dimensions", "max_age_seconds"},
    # audio: prove an audio/video file has real, audible sound.
    "audio": {"path", "min_duration", "max_duration", "not_silent",
              "min_lufs", "max_lufs", "timeout", "max_age_seconds",
              # stream/format pins + defect bounds (checks._check_audio)
              "audio_stream", "audio_codec", "channels", "sample_rate",
              "max_true_peak_db", "max_dc_offset", "max_clipped_ratio",
              # opt-in forced-SFX proxies (see checks._audio_taste_*)
              "max_events_per_second", "min_silence_ratio",
              "max_silence_ratio", "max_end_spike_db",
              "max_tail_slope_db_per_second",
              "min_motion_correlation"},
    # url: follow_redirects defaults true; false asserts the 3xx itself
    # (expect_status: 302 + Location evidence).
    "url": {"url", "expect_status", "contains", "not_contains",
            "timeout", "headers", "method", "follow_redirects",
            "expect_headers", "not_expect_headers",
            # json_assertions: [{path, equals/contains/type/
            # exists}] over the JSON response body;
            # headers_from_env: {header: ENV_VAR} secret headers
            # by reference, never literal in the claim.
            "json_assertions", "headers_from_env"},
    # json not_contains: raw-text substring gate over the whole
    # file (scaffold's REPLACE_ME placeholder gate); contains is
    # value membership/substring, not_contains is file text.
    "json": {"path", "data", "key", "equals", "contains", "exists",
             "not_contains", "max_age_seconds"},
    # citations (text/document): true, or {min, timeout,
    # expect_status, quotes:[{url, quote}]} -- every URL cited in
    # the document must resolve, and each quote must appear on
    # its cited page. Verified through the url runner.
    "text": {"path", "text", "contains", "not_contains", "regex",
             "min_length", "citations", "max_age_seconds",
             # document completeness (shared with document)
             "sections", "title", "require_title", "min_words",
             "no_placeholders", "allow_placeholders_in_code",
             "min_tables", "tables_non_empty"},
    # document: PDF/DOCX/XLSX/MD/TXT text + page proof. min_pages only
    # passes when a real page count is known (PDF, DOCX metadata).
    "document": {"path", "contains", "not_contains", "regex",
                 "min_pages", "max_pages", "pages", "min_length",
                 "citations",
                 # consistent_values: [{label, files, pattern?,
                 # value?}] same named number/value must agree
                 # across this document and the listed files.
                 "consistent_values",
                 # table_data: [{data, key_column?, columns?,
                 # tolerance?/decimals?}] every numeric cell of
                 # the matching markdown table must agree with
                 # the data file row/column within tolerance.
                 "table_data",
                 "max_age_seconds",
                 # document completeness: sections in order,
                 # title, min_words, no_placeholders (code
                 # exemption opt-in), tables non-empty
                 "sections", "title", "require_title",
                 "min_words", "no_placeholders",
                 "allow_placeholders_in_code", "min_tables",
                 "tables_non_empty"},
    # data: tabular dataset proof. format inferred from extension
    # (.csv/.json/.jsonl/.ndjson) unless given.
    "data": {"path", "format", "min_rows", "max_rows", "columns",
             "no_nulls_in", "column_types", "not_contains",
             # sqlite: read-only SELECT proof over a database file
             "query", "params", "equals",
             "max_age_seconds"},
    # archive: packaged-artifact proof (zip/tar). contains/
    # not_contains are member-path globs (* crosses /), never
    # extracted; unsafe members (traversal, links, devices,
    # duplicates, encrypted) always FAIL in the runner.
    "archive": {"path", "format", "contains", "not_contains",
                "min_members", "max_members", "max_total_bytes",
                "sha256", "max_age_seconds"},
}
_COMMON = {"type", "name"}


class ClaimError(ValueError):
    """Claim file is unreadable or fails schema validation."""


@dataclass
class Claim:
    task: str
    checks: list
    claim: str = ""
    id: str = ""
    agent: str = ""
    base_dir: str = "."          # relative paths resolve against this
    source_path: str = ""
    max_age_seconds: float | None = None  # default freshness limit (file/image/video)
    # Pre-work input lock reference (inputlock.py): manifest
    # location by path/env-name + pinned manifest digest +
    # locked input paths. None = no lock declared (an
    # environment lock can still enforce one at check time).
    input_lock: dict | None = None
    raw: dict = field(default_factory=dict)
    # Resolved paths of claim files merged in via "include", in
    # first-encounter order, duplicates removed. Empty for a plain claim.
    includes: list = field(default_factory=list)
    # Origin claim file per check, aligned with checks ("" = declared
    # inline / by parse_claim). Included checks carry their suite file.
    check_sources: list = field(default_factory=list)
    # All origin files per check (a check deduped across suites
    # keeps every origin), aligned with checks.
    check_origins: list = field(default_factory=list)
    # Whether each check's max_age_seconds was explicit per-check
    # (True) or inherited/pinned from a claim-level limit (False).
    check_max_age_explicit: list = field(default_factory=list)
    # Normalized requirements block (requirements.py) when the
    # claim declares requirements, else None. Root claim only:
    # an included suite declaring requirements is an error, so
    # composition cannot smuggle or drop the bar.
    requirements: dict | None = None

    def to_dict(self) -> dict:
        out = {
            "id": self.id,
            "task": self.task,
            "claim": self.claim,
            "agent": self.agent,
            "checks": self.checks,
            "source_path": self.source_path,
            "max_age_seconds": self.max_age_seconds,
            "includes": list(self.includes),
        }
        if self.input_lock is not None:
            out["input_lock"] = self.input_lock
        if self.requirements is not None:
            # In the claim hash: editing the manifest items or
            # the mapping changes the receipt identity.
            out["requirements"] = self.requirements
        return out


# Check fields naming a local path. When a check is merged in from an
# included claim file, these are rebased onto that file's directory so
# the suite keeps working wherever it is included from. "baseline"
# (a screenshot's reference image) belongs here too: without it the
# baseline resolved against the including claim and a suite that
# passed standalone failed -- or silently compared against a
# same-named image next to the root claim -- once composed.
_PATH_FIELDS = ("path", "cwd", "before", "after", "chromium_path",
                "baseline")

_MAX_INCLUDE_DEPTH = 32
# Huge-tree bounds: a claim file may list at most this many includes,
# a composition may pull in at most this many distinct claim files,
# and the whole tree may total at most this many claim bytes. Each
# file is already capped at _MAX_CLAIM_BYTES and merged checks at
# _MAX_CHECKS; without tree caps, 500k include entries (or 10k
# 16MB suites) made load_claim itself the denial of service.
_MAX_INCLUDE_ENTRIES = 10000
_MAX_INCLUDE_FILES = 10000
_MAX_INCLUDE_TOTAL_BYTES = 64 * 1024 * 1024

_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]|^\\\\")


def load_claim(path: str) -> Claim:
    """Load and validate a claim from a .json/.yaml/.yml file.

    A top-level "include": ["other.claim.json"] merges the included
    files' checks into this claim (see module docstring)."""
    return _load_claim(_validate_claim_path(path), stack=(),
                       state=_IncludeState())


_MAX_CLAIM_BYTES = 16 * 1024 * 1024
_MAX_CHECKS = 10000
# Metadata is printed in verdicts/reports: a 15MB single-line
# task (legal under the file cap) flooded CI logs and receipts
# exactly like the unbounded error echoes capped elsewhere.
# Generous caps: a title/statement/identifier, not a document.
_MAX_METADATA_CHARS = 4096
_MAX_NAME_CHARS = 1024
# A timeout is a hang budget: an unbounded one (timeout: 999999999
# on a sleep command) parks CI effectively forever. 24h is far
# beyond any honest check; wait_ms/viewport are capped likewise.
_MAX_TIMEOUT_SECONDS = 86400
# Needles per contains-style field: each needle is searched in the
# evidence and pairwise-compared by lint/strength, so an unbounded
# list is a quadratic denial of service in a 16MB claim file.
_MAX_NEEDLES = 1000
# Needles per claim, across every check and contains-style
# field. The per-field cap alone allowed 10,000 checks x 1,000
# needles: lint on 2,000 x 1,000 hung >90s in strength's
# pairwise needle work, and check searches every needle in the
# evidence. 20,000 is 20 full fields, or 2 needles on each of
# 10,000 checks -- far past an honest claim, and the bound
# strength's needle-credit budget mirrors. A validation error,
# not a lint warning: the claim itself is the denial of
# service, so it is rejected before anything searches it.
_MAX_TOTAL_NEEDLES = 20000
_NEEDLE_FIELDS = ("contains", "not_contains", "stdout_contains",
                  "stderr_contains", "stdout_not_contains",
                  "stderr_not_contains")


def _total_needles(checks) -> int:
    total = 0
    for check in checks:
        if not isinstance(check, dict):
            continue
        for field_name in _NEEDLE_FIELDS:
            value = check.get(field_name)
            if value is not None:
                total += len(value) if isinstance(value, list) else 1
    return total
# ANSI escape sequences (colour, erase, hyperlink/title strings):
# search normalization strips them from needles, so a needle of
# only escape sequences is trivial however visible its parameter
# bytes look. Mirrors checks._ANSI_SEQ_RE.
_ANSI_SEQ_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\|$)"
    r"|[PX^_][^\x1b]*(?:\x1b\\|$)"
    r"|[ -/]+[0-~]"
    r"|[@-Z\\-_0-9=<>c])"
    r"|\u009b[0-?]*[ -/]*[@-~]"
    r"|\u009d[^\u009c\x07]*(?:\u009c|\x07|$)"
    r"|[\u0090\u0098\u009e\u009f][^\u009c]*(?:\u009c|$)")
# Inline (parse_claim/MCP) data gets the same shape caps the YAML
# parser enforces: depth and total values. A 5000-deep json
# "equals" used to parse, then crash report/lint serialization
# with RecursionError.
_MAX_CLAIM_DEPTH = 300
_MAX_CLAIM_NODES = 1_000_000


@dataclass
class _IncludeState:
    """Shared across one load_claim tree expansion."""
    # identity -> realpath of every distinct included file loaded.
    seen: dict = field(default_factory=dict)
    # identity -> loaded Claim, so a diamond re-encounter can still
    # register freshness tightening for the suite's checks.
    cache: dict = field(default_factory=dict)
    # origin realpath -> strictest claim-level limit under which
    # that file was re-encountered after already being merged.
    tighten: dict = field(default_factory=dict)
    total_bytes: int = 0


def _file_identity(path: str):
    """Identity for cycle/diamond detection. (st_dev, st_ino), not
    realpath: hardlink aliases of one suite are the same file, and
    realpath-only identity merged a hardlinked diamond twice (and
    let a hardlink cycle take an extra lap before detection).
    Missing files fall back to their realpath string."""
    try:
        st = os.stat(path)
    except OSError:
        return ("path", os.path.realpath(path))
    return (st.st_dev, st.st_ino)


def _normalize_separators(value: str) -> str:
    """On POSIX, backslashes in a claim path are separators (a claim
    authored on Windows must verify on Linux), mirroring
    checks._resolve."""
    if os.sep == "/" and "\\" in value:
        return value.replace("\\", "/")
    return value


_LISTDIR_CACHE: dict = {}


def _listdir_cached(directory: str):
    """listdir memoised on the directory's mtime: twin lookup
    runs per missing claim path, and a big directory listing
    per check is the cost the old ASCII early-return avoided.
    A changed directory (file added/renamed) changes mtime_ns
    and re-lists, so watch mode never serves a stale twin."""
    try:
        stamp = os.stat(directory).st_mtime_ns
    except OSError:
        return None
    hit = _LISTDIR_CACHE.get(directory)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    try:
        entries = os.listdir(directory)
    except OSError:
        return None
    if len(_LISTDIR_CACHE) > 64:
        _LISTDIR_CACHE.clear()
    _LISTDIR_CACHE[directory] = (stamp, entries)
    return entries


def nfc_existing_path(resolved: str) -> str:
    """Map a missing path to its on-disk normalization/case twin.

    macOS tooling often writes filenames decomposed (NFD: cafe +
    combining acute) while a claim authored elsewhere spells the
    same name composed (NFC). Byte-exact Linux filesystems treat
    those as different files: a contains check false-FAILed, and
    worse, an exists:false claim false-PASSed over a file that was
    right there. The same held for case: default macOS APFS and
    Windows NTFS are case-insensitive, so a claim authored there
    spelling ``readme.md`` for ``README.md`` passed at home and
    false-FAILed (or exists:false false-PASSed) on Linux CI.
    When the spelled path does not exist, walk its components
    and substitute a directory entry that is NFC+casefold-equal
    to the spelled component, but only when exactly one such
    entry exists (two twins on disk stay ambiguous and the
    spelled path stands). Exact matches always win; non-POSIX
    separators are untouched (the native filesystem already
    resolves both twins there)."""
    if os.sep != "/" or os.path.lexists(resolved):
        return resolved
    absolute = os.path.isabs(resolved)
    parts = [part for part in resolved.split("/") if part not in ("", ".")]
    current = "/" if absolute else "."
    for part in parts:
        candidate = os.path.join(current, part)
        if os.path.lexists(candidate):
            current = candidate
            continue
        if part == "..":
            return resolved
        entries = _listdir_cached(current)
        if entries is None:
            return resolved
        wanted = unicodedata.normalize("NFC", part).casefold()
        matches = [entry for entry in entries
                   if unicodedata.normalize(
                       "NFC", entry).casefold() == wanted]
        if len(matches) != 1:
            return resolved
        current = os.path.join(current, matches[0])
    return current


def _is_windows_abs(value: str) -> bool:
    return os.sep == "/" and bool(_WIN_ABS_RE.match(value))


def _resolve_include_entry(entry: str, base_dir: str) -> str:
    if _is_windows_abs(entry):
        return _normalize_separators(entry)
    entry = _normalize_separators(entry)
    joined = entry if os.path.isabs(entry) else os.path.join(
        base_dir, entry)
    return nfc_existing_path(joined)


def _short_repr(value, limit: int = 80) -> str:
    """repr() bounded for error messages: a 200k-char unknown key,
    check type, or include entry used to echo whole into the
    ClaimError, so one malformed claim flooded CI logs (and any
    receipt quoting the error) with attacker-chosen text. The
    head plus the true length still identifies the offender.
    Truncation happens before repr() where repr() itself is the
    hazard: repr() of a 200k-char string or a 100k-entry list
    builds the whole flood first, and repr() of an int past
    Python's digit limit raises ValueError inside the error
    being built (timeout: 10**5000 inline crashed validation
    with a bare ValueError, not a ClaimError)."""
    if isinstance(value, str):
        if len(value) <= limit:
            return repr(value)
        return f"{value[:limit]!r}…[{len(value)} chars]"
    if isinstance(value, bool) or value is None \
            or isinstance(value, float):
        return repr(value)
    if isinstance(value, int):
        if value.bit_length() <= 256:
            return repr(value)
        digits = int(value.bit_length() * 0.30103) + 1
        return f"<integer with ~{digits} digits>"
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        entries = list(value.items()) if isinstance(value, dict) \
            else list(value)
        flat = [item for entry in entries
                for item in (entry if isinstance(value, dict)
                             else (entry,))]
        # Only a small flat container of scalars is repr'd whole:
        # a nested/shared structure's repr can expand far past
        # its node count (a DAG of shared lists), and one huge
        # string entry floods the message by itself.
        if len(entries) <= 20 and all(
                item is None or isinstance(item, (bool, float))
                or (isinstance(item, int)
                    and item.bit_length() <= 256)
                or (isinstance(item, str) and len(item) <= limit)
                for item in flat):
            text = repr(value)
            if len(text) <= limit:
                return text
            return f"{text[:limit]}…[{len(text)} chars]"
        longest = max((len(item) for item in flat
                       if isinstance(item, str)), default=0)
        suffix = f"…[{longest} chars]" if longest > limit else ""
        return (f"<{type(value).__name__} with "
                f"{len(value)} entries>{suffix}")
    try:
        text = repr(value)
    except Exception:
        return f"<{type(value).__name__}>"
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…[{len(text)} chars]"


def _masked_url_text(text: str) -> str:
    """Mask URL userinfo and secret-shaped query values in text
    about to be echoed (an error message, a generated check
    label). The scheme errors echoed the URL whole --
    "ftp://user:SECRET@host/?token=SECRET" printed the credential
    into CI logs in the very error rejecting it -- while
    _validate_web_url masked its echoes and the generated label
    masked userinfo but left "?token=..." riding into explain
    output and included-check names. Non-strings pass through
    for _short_repr at the call site (url: true is a type error
    to name, not a masking crash)."""
    if not isinstance(text, str):
        return text
    shown = re.sub(r"(://)[^/@]*@", r"\1***@", text)
    return re.sub(
        r"([?&;](?:[^=&;]*(?:token|secret|password|passwd|api[-_]?key"
        r"|auth|session|credential|private[-_]?key|access[-_]?key"
        r"|signature)[^=&;]*|key|code|sig|jwt)=)[^&#;]*",
        r"\1***", shown, flags=re.IGNORECASE)


def _bounded_message(text: str, limit: int = 300) -> str:
    """Bound a borrowed error message (the runner's header
    validation echoes the offending header name whole, so a
    200k-char header name flooded the claim error)."""
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…[{len(text)} chars]"


def _no_duplicate_keys(pairs):
    """JSON object_pairs_hook: duplicate keys are a smuggling vector
    (a reviewer reads the first "checks", the parser keeps the last),
    so reject them instead of silently keeping one."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise ClaimError(
                f"duplicate key {_short_repr(key)} in claim JSON")
        out[key] = value
    return out


_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_SURROGATE_ESCAPE_RE = re.compile(r"\\u[dD][89a-fA-F]")


def _loads_json(text: str):
    """Strict JSON, mirroring the evidence parser (checks._loads_strict):
    Python's json tolerates NaN/Infinity constants, floats overflowing
    to inf (1e999) or underflowing to zero (1e-999), and lone
    surrogates ("\\ud800") that other consumers reject or replace.
    A claim file using any of those is not the JSON it claims to be:
    equals: NaN/Infinity/1e999 used to load (the one field exempt
    from the non-finite scan) and a surrogate path/name loaded, then
    crashed the check runner with a bare UnicodeEncodeError."""
    def finite_float(raw):
        value = float(raw)
        if not math.isfinite(value):
            raise ClaimError(
                f"number {_short_repr(raw)} is not finite JSON")
        if value == 0.0 and any(ch in "123456789" for ch in
                                raw.split("e")[0].split("E")[0]):
            raise ClaimError(
                f"number {_short_repr(raw)} underflows to zero; it cannot "
                f"be verified exactly")
        from decimal import Decimal
        if Decimal(raw) != Decimal(repr(value)):
            # 1.0000000000000001 collapses to 1.0: an equals
            # claim written that way PASSed a file holding 1.
            # Mirrors checks._loads_strict.
            raise ClaimError(
                f"number {_short_repr(raw)} loses precision as a float "
                f"(reads as {_short_repr(value)}); it cannot be verified "
                f"exactly -- quote it as a string or use fewer "
                f"digits")
        return value

    def no_constant(name):
        raise ClaimError(f"{name} is not valid JSON")

    data = json.loads(text, object_pairs_hook=_no_duplicate_keys,
                      parse_float=finite_float,
                      parse_constant=no_constant)
    # Lone-surrogate scan, regex-gated like the evidence parser: a
    # valid pair parses to one astral codepoint and passes, and a
    # literal "\\ud800" in a string value also passes.
    if _SURROGATE_ESCAPE_RE.search(text) \
            or _SURROGATE_RE.search(text):
        stack = [data]
        while stack:
            value = stack.pop()
            if isinstance(value, str):
                if _SURROGATE_RE.search(value):
                    raise ClaimError(
                        "lone surrogate in claim JSON string; "
                        "not valid Unicode text")
            elif isinstance(value, dict):
                stack.extend(value.keys())
                stack.extend(value.values())
            elif isinstance(value, list):
                stack.extend(value)
    return data


def _validate_claim_path(path) -> str:
    """Normalize a claim path argument to str, or ClaimError.

    An int is a file descriptor to os.path/open, a NUL byte or a
    lone surrogate crashes os.stat with a bare ValueError /
    UnicodeEncodeError naming nothing, and an empty path named
    nothing either ("claim file not found: "). The offending
    value is repr'd (bounded) so the error still names it once
    without printing raw control characters."""
    if isinstance(path, (str, os.PathLike)):
        path = os.fspath(path)
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    if not isinstance(path, str):
        raise ClaimError(
            f"{_short_repr(path)}: claim path must be a string "
            f"path, got {type(path).__name__}")
    if not path:
        raise ClaimError("claim path must not be empty")
    if "\x00" in path or _SURROGATE_RE.search(path):
        raise ClaimError(
            f"{_short_repr(path)}: claim path contains a NUL "
            f"byte or lone surrogate; not a usable file name")
    return nfc_existing_path(path)


def _is_symlink_loop(path: str) -> bool:
    """True when resolving path loops through symlinks (ELOOP),
    as opposed to a dangling link whose target is simply
    missing: the fix differs, so the error must not conflate
    them ("dangling symlink" sent the author hunting for a
    missing target that was never the problem)."""
    try:
        os.stat(path)
    except OSError as exc:
        import errno
        return exc.errno == errno.ELOOP
    return False


def _nearby_claim_suggestion(path: str) -> str:
    """Did-you-mean for a mistyped claim filename, or "".

    A newcomer who types claim.jso or CLAIM.json next to a real
    claim.json got only "check the path" and had to spot the typo
    themselves; every other surface (subcommands, flags, check
    types) already suggests the near miss. Scan only the directory
    the user pointed at, only claim-shaped names, bounded, and
    name only the basename: no new path information is disclosed
    beyond the directory they already named."""
    directory, name = os.path.split(path)
    if not name:
        return ""
    try:
        entries = os.listdir(directory or ".")
    except OSError:
        return ""
    candidates = sorted(
        entry for entry in entries[:2000]
        if entry.lower().endswith((".json", ".yaml", ".yml"))
        and os.path.isfile(os.path.join(directory or ".", entry)))
    if not candidates:
        return ""
    folded = {entry.casefold(): entry for entry in candidates}
    if name.casefold() in folded:
        return folded[name.casefold()]
    # Same stem, wrong claim extension (claim.yaml for claim.json)
    # scores only 0.6 with difflib; it is still the obvious intent.
    stem = os.path.splitext(name)[0].casefold()
    for entry in candidates:
        if os.path.splitext(entry)[0].casefold() == stem:
            return entry
    # Cutoff 0.8, not difflib's usual 0.6: at 0.6 an unrelated
    # nope.json "suggests" dup.json, which misleads more than the
    # bare not-found message did.
    close = difflib.get_close_matches(
        name.casefold(), sorted(folded), n=1, cutoff=0.8)
    return folded[close[0]] if close else ""


def _claim_path_error(path: str):
    """The not-a-claim-file message for path, or None if it is a
    regular file. Shared by load_claim and `watch`'s fail-fast
    pre-check so both surfaces word the same file the same way."""
    if os.path.isdir(path):
        # "not found" for a directory that plainly exists sends a
        # first-time user hunting for a typo that is not there.
        from .report import shell_quote_path
        return (f"{path}: claim path is a directory, not a claim "
                f"file (pass one claim .json/.yaml file, or use "
                f"`showproof verify-dir {shell_quote_path(path)}` "
                f"for a whole directory)")
    if not os.path.isfile(path):
        # A dangling symlink / FIFO / device plainly exists; bare
        # "not found" sent the author hunting for a typo. Keep the
        # "not found" wording (callers match on it), name the fact.
        if _is_symlink_loop(path):
            return (f"{path}: claim file not found "
                    f"(symlink loop)")
        if os.path.islink(path):
            return (f"{path}: claim file not found "
                    f"(dangling symlink)")
        if os.path.lexists(path):
            return (f"{path}: claim file not found "
                    f"(not a regular file)")
        suggestion = _nearby_claim_suggestion(path)
        hint = f"did you mean '{suggestion}'? " if suggestion else ""
        return (f"{path}: claim file not found"
                f" ({hint}check the path, or write one with "
                f"`showproof init <path>`)")
    return None


def _json_mistake_hint(text: str) -> str:
    """Next-step hint for the classic first-claim JSON mistakes.

    A bare "invalid JSON: Expecting property name..." does not tell
    a newcomer that JSON has no comments/trailing commas/single
    quotes, or that YAML content in a .json name is parsed as JSON
    because the format follows the extension (fresh-eyes r10).
    Only the recognised shapes earn a hint; anything else keeps
    the parser's own message alone."""
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith(("//", "#")):
        return (" (JSON has no comments; remove them, or use a "
                ".yaml/.yml claim where # comments work)")
    if re.search(r",\s*[}\]]", text):
        return (" (JSON has no trailing commas; remove the comma "
                "before the closing bracket)")
    if stripped.startswith("{'") or stripped.startswith("['"):
        return (" (JSON strings use double quotes, not single "
                "quotes)")
    first = stripped.splitlines()[0] if stripped else ""
    if first.startswith("---") or re.match(
            r"[A-Za-z_][\w-]*\s*:", first):
        return (" (this looks like YAML in a .json file: the "
                "format follows the extension, so rename it "
                ".yaml/.yml, or rewrite it as JSON)")
    return ""


def _read_claim_data(path: str):
    path_error = _claim_path_error(path)
    if path_error is not None:
        raise ClaimError(path_error)
    try:
        oversize = os.path.getsize(path) > _MAX_CLAIM_BYTES
    except OSError as exc:
        # Vanished / unreadable between the isfile check and here:
        # a claim error naming the file, never a bare OSError
        # (whose str() would name the file a second time).
        raise ClaimError(
            f"{path}: claim file is not readable "
            f"({exc.strerror or type(exc).__name__})") from exc
    if oversize:
        raise ClaimError(
            f"{path}: claim file is over {_MAX_CLAIM_BYTES // (1024*1024)}MB; "
            f"a claim is a receipt spec, not a data dump")
    try:
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read(_MAX_CLAIM_BYTES + 1)
    except OSError as exc:
        # Permission denied / vanished / I/O error: used to escape
        # as a bare PermissionError, so the CLI printed the errno
        # form and API/MCP callers got no ClaimError at all.
        raise ClaimError(
            f"{path}: claim file is not readable "
            f"({exc.strerror or type(exc).__name__})") from exc
    except UnicodeDecodeError as exc:
        # Invalid UTF-8 / a UTF-16 file used to crash load_claim
        # with a bare UnicodeDecodeError (traceback, no verdict).
        raise ClaimError(f"{path}: claim file is not UTF-8 text "
                         f"({exc}); save it as UTF-8") from exc
    if len(text) > _MAX_CLAIM_BYTES:
        # Grew past the cap between getsize and read; the capped
        # read would otherwise parse a truncated claim.
        raise ClaimError(
            f"{path}: claim file is over {_MAX_CLAIM_BYTES // (1024*1024)}MB; "
            f"a claim is a receipt spec, not a data dump")
    if not text.strip():
        # Same message for every extension: an empty .json used to
        # report a JSON parse error at char 0, an empty .yaml said
        # "empty claim file". The file being empty is the fact;
        # name the next step too (fresh-eyes r10: a bare "empty
        # claim file" left a newcomer with nowhere to go).
        raise ClaimError(
            f"{path}: empty claim file (write one with "
            f"`showproof init <path>`, or fill in "
            f"task/claim/checks)")
    if "\x00" in text:
        # A UTF-16 file without BOM decodes as UTF-8 with NULs
        # between every character and used to die as a bare JSON
        # parse error at char 1, naming neither the encoding nor
        # the fix. Literal NUL is invalid in JSON and YAML alike
        # (an escaped \\u0000 in a string stays legal).
        raise ClaimError(f"{path}: claim file contains a NUL byte "
                         f"(UTF-16 or binary file?); save it as UTF-8")
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".json":
            try:
                return _loads_json(text)
            except json.JSONDecodeError as exc:
                raise ClaimError(
                    f"{path}: invalid JSON: {exc}"
                    f"{_json_mistake_hint(text)}") from exc
            except ValueError as exc:
                # A 5000-digit integer trips Python's int-string
                # limit inside json.loads as a bare ValueError,
                # not a JSONDecodeError: still a claim error,
                # never a traceback. (ClaimError is a ValueError
                # too, but duplicate keys raise it directly and
                # must keep their own message.)
                if isinstance(exc, ClaimError):
                    # Keep the specific message (duplicate key,
                    # non-finite number, …) but name the file
                    # like every other claim error: verify-dir
                    # over many claims left the author guessing
                    # which one was broken.
                    raise ClaimError(f"{path}: {exc}") from exc
                raise ClaimError(
                    f"{path}: invalid JSON: {exc}") from exc
        if ext in (".yaml", ".yml"):
            try:
                return _parse_yaml(text, path)
            except ClaimError as exc:
                # Pretty-printed JSON in a YAML-named file died as
                # "unbalanced inline map", naming neither the
                # format mismatch nor the rename that fixes it
                # (fresh-eyes r10). Single-line JSON is valid
                # YAML-subset input, so only multi-line earns it.
                stripped = text.lstrip("\ufeff \t\r\n")
                if stripped.startswith("{") \
                        and "\n" in stripped:
                    raise ClaimError(
                        f"{exc} (this looks like pretty-printed "
                        f"JSON in a YAML-named file: the format "
                        f"follows the extension, so rename it "
                        f".json, or rewrite it as YAML)") from exc
                raise
        # Sniff: JSON first, then YAML subset.
        try:
            return _loads_json(text)
        except ClaimError as exc:
            # Duplicate keys: an error in either format.
            raise ClaimError(f"{path}: {exc}") from exc
        except ValueError:
            try:
                return _parse_yaml(text, path)
            except ClaimError as exc:
                # A badge.svg / notes.md handed over as a claim
                # died as a bare YAML indent error; say the name
                # is not a claim name and the format was sniffed.
                raise ClaimError(
                    f"{exc} (not a .json/.yaml claim name, so "
                    f"the format was sniffed; is this a claim "
                    f"file? write one with "
                    f"`showproof init claim.json`)") from exc
    except RecursionError:
        raise ClaimError(f"{path}: claim nesting is absurdly deep")


def _validate_include(value, source: str) -> list:
    """Normalize "include" to a list of non-empty path strings."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value:
        raise ClaimError(
            f"{source}: 'include' must be a claim file path or a "
            f"non-empty list of claim file paths, got "
            f"{_short_repr(value)}")
    if len(value) > _MAX_INCLUDE_ENTRIES:
        raise ClaimError(
            f"{source}: 'include' lists {len(value)} files, over "
            f"the {_MAX_INCLUDE_ENTRIES} cap; flatten the suite")
    for entry in value:
        if not isinstance(entry, str) or not entry.strip():
            raise ClaimError(
                f"{source}: 'include' entries must be non-empty path "
                f"strings, got {_short_repr(entry)}")
        if _has_line_break(entry):
            # A NUL used to crash load_claim with a bare ValueError
            # from os.path; other control/bidi chars forge or
            # visually reorder log lines via the recorded includes
            # list and the "[suite]" name prefix.
            raise ClaimError(
                f"{source}: 'include' entry {_short_repr(entry)} "
                f"contains control characters")
    return list(value)


def _supports_max_age(check: dict) -> bool:
    return "max_age_seconds" in _FIELDS.get(check.get("type"), ())


def _tighten_check(check: dict, explicit: bool, candidate):
    """Apply a claim-level freshness candidate to a merged check.

    Strictest wins, never loosens, and an explicit per-check limit
    is author intent that composition must not override. Returns
    (check, explicit), copying the dict only when it changes."""
    if candidate is None or explicit or not _supports_max_age(check):
        return check, explicit
    current = check.get("max_age_seconds")
    if current is not None and current <= candidate:
        return check, explicit
    check = dict(check)
    check["max_age_seconds"] = float(candidate)
    return check, explicit


def _load_claim(path: str, stack: tuple, state: _IncludeState,
                chain_limit=None) -> Claim:
    real = os.path.realpath(path)
    identity = _file_identity(path)
    if identity in [ident for ident, _ in stack]:
        chain = " -> ".join([p for _, p in stack] + [real])
        raise ClaimError(f"claim include cycle detected: {chain}")
    if len(stack) > _MAX_INCLUDE_DEPTH:
        raise ClaimError(
            f"{path}: include nesting deeper than {_MAX_INCLUDE_DEPTH} "
            f"levels; flatten the suite")
    if os.path.isfile(path):
        try:
            state.total_bytes += os.path.getsize(path)
        except OSError:
            pass  # _read_claim_data below reports it properly
        if state.total_bytes > _MAX_INCLUDE_TOTAL_BYTES:
            raise ClaimError(
                f"{path}: included claim files total over "
                f"{_MAX_INCLUDE_TOTAL_BYTES // (1024 * 1024)}MB; "
                f"a proof suite is a receipt spec, not a data dump")
    data = _read_claim_data(path)
    if isinstance(data, list):
        data = {"checks": data}
    if not isinstance(data, dict):
        raise ClaimError(
            f"{path}: claim must be a mapping, got "
            f"{type(data).__name__}; a claim is a JSON/YAML object "
            f"with 'task' and 'checks' (start from "
            f"`showproof init claim.json`)")
    if "include" in data and data["include"] is None:
        raise ClaimError(
            f"{path}: 'include' is present but null; omit it "
            f"instead of leaving an empty value that silently "
            f"drops the included checks")
    if stack and ("requirements" in data
                  or "requirement_map" in data):
        raise ClaimError(
            f"{path}: an included claim file cannot declare "
            f"'requirements'/'requirement_map'; requirements "
            f"belong to the root claim so composition cannot "
            f"smuggle in or drop the bar -- move them there")
    includes = _validate_include(data.get("include"), path)
    base_dir = os.path.dirname(os.path.abspath(path))
    own_limit = _validate_max_age(data.get("max_age_seconds"),
                                  f"{path}: 'max_age_seconds'")
    chain_candidates = [c for c in (chain_limit, own_limit)
                        if c is not None]
    effective_chain = min(chain_candidates) if chain_candidates else None

    merged_checks: list = []
    merged_sources: list = []
    merged_origins: list = []
    merged_explicit: list = []
    merged_includes: list = []
    merged_include_set: set = set()
    def add_check(check, origin, origins, explicit):
        merged_checks.append(check)
        merged_sources.append(origin)
        merged_origins.append(tuple(origins))
        merged_explicit.append(explicit)
        if len(merged_checks) > _MAX_CHECKS:
            # Early abort: merging the rest of a huge tree only to
            # fail the final cap check wastes the load.
            raise ClaimError(
                f"{path}: over {_MAX_CHECKS} checks after expanding "
                f"'include'; split the suite")

    for entry in includes:
        child_path = _resolve_include_entry(entry, base_dir)
        child_real = os.path.realpath(child_path)
        child_identity = _file_identity(child_path)
        if child_identity == identity or child_identity in [
                ident for ident, _ in stack]:
            chain = " -> ".join(
                [p for _, p in stack] + [real, child_real])
            raise ClaimError(f"claim include cycle detected: {chain}")
        if child_identity in state.seen:
            # Diamond: merge once. But if this second encounter sits
            # under a stricter freshness limit than the first, the
            # already-merged checks must not escape that gate just
            # because of include order -- register tightening for
            # every origin in the cached subtree; ancestors apply
            # it to the merged checks they hold.
            if effective_chain is not None:
                cached = state.cache.get(child_identity)
                origins = [state.seen[child_identity]]
                if cached is not None:
                    origins += list(cached.includes)
                for origin in origins:
                    current = state.tighten.get(origin)
                    if current is None or effective_chain < current:
                        state.tighten[origin] = effective_chain
            continue
        if not os.path.isfile(child_path):
            if os.path.exists(child_path):
                raise ClaimError(
                    f"{path}: included claim is not a file: "
                    f"{_short_repr(entry)} (resolved to "
                    f"{_short_repr(child_path)})")
            detail = " (symlink loop)" \
                if _is_symlink_loop(child_path) else \
                " (dangling symlink)" \
                if os.path.islink(child_path) else ""
            raise ClaimError(
                f"{path}: included claim not found{detail}: "
                f"{_short_repr(entry)} (resolved to "
                f"{_short_repr(child_path)})")
        if len(state.seen) >= _MAX_INCLUDE_FILES:
            raise ClaimError(
                f"{path}: composition pulls in over "
                f"{_MAX_INCLUDE_FILES} claim files; flatten the suite")
        state.seen[child_identity] = child_real
        child = _load_claim(child_path, stack + ((identity, real),),
                            state, effective_chain)
        if child.input_lock is not None:
            # A lock declared in an included suite would be
            # silently dropped by the merge (only checks merge)
            # -- the exact silent weakening input_lock exists to
            # prevent. It belongs on the root claim, whose
            # directory the locked paths resolve against.
            raise ClaimError(
                f"{child_path}: 'input_lock' in an included "
                f"claim is not merged; move it to the root claim "
                f"that includes this file")
        state.cache[child_identity] = child
        for included in [child_real] + list(child.includes):
            if included not in merged_include_set:
                merged_include_set.add(included)
                merged_includes.append(included)
        child_dir = os.path.dirname(os.path.abspath(child_path))
        child_explicit = list(child.check_max_age_explicit)
        child_origins = list(child.check_origins)
        for i, (check, origin) in enumerate(
                zip(child.checks, child.check_sources)):
            explicit = child_explicit[i] if i < len(child_explicit) \
                else "max_age_seconds" in check
            origins = child_origins[i] if i < len(child_origins) \
                else (origin,)
            if origin == child_real:
                check = _adopt_included_check(
                    check, child, child_dir, child_path)
            # The suite's limit applies to every check it merged,
            # not only its own: a nested suite's checks used to
            # lose the intermediate limit when the intermediate
            # file was itself included (loading it directly kept
            # the limit via the claim-level default). The including
            # claim's limit may tighten further, never loosen.
            for candidate in (child.max_age_seconds, own_limit):
                check, explicit = _tighten_check(
                    check, explicit, candidate)
            add_check(check, origin, origins, explicit)

    own = dict(data)
    own.pop("include", None)
    claim = _parse_claim_data(
        own, source=path, allow_empty_checks=bool(includes),
        base_dir=base_dir, defer_check_names=bool(includes))
    claim.base_dir = base_dir
    claim.source_path = path
    if includes:
        own_explicit = list(claim.check_max_age_explicit)
        for i, check in enumerate(claim.checks):
            explicit = own_explicit[i] if i < len(own_explicit) \
                else "max_age_seconds" in check
            add_check(check, real, (real,), explicit)
        claim.checks = merged_checks
        claim.check_sources = merged_sources
        claim.check_origins = merged_origins
        claim.check_max_age_explicit = merged_explicit
    else:
        claim.check_sources = [real] * len(claim.checks)
        claim.check_origins = [(real,)] * len(claim.checks)
    claim.includes = merged_includes
    # Apply diamond re-encounter tightening registered anywhere in
    # the tree so far to checks this level holds. Ancestors repeat
    # this, so a stricter registration after this level returns is
    # still applied where the check finally lands.
    if state.tighten:
        for i, check in enumerate(claim.checks):
            origins = claim.check_origins[i] \
                if i < len(claim.check_origins) else ()
            candidates = [state.tighten[o] for o in origins
                          if o in state.tighten]
            if not candidates:
                continue
            explicit = claim.check_max_age_explicit[i] \
                if i < len(claim.check_max_age_explicit) else False
            claim.checks[i], _ = _tighten_check(
                check, explicit, min(candidates))
    if not claim.checks and not stack:
        # Intermediate include-only wrappers may legitimately
        # contribute no checks of their own when their subtree
        # was already merged through a sibling (diamond): they
        # still carry freshness tightening for the shared
        # checks. Only the root claim must end up with evidence.
        raise ClaimError(
            f"{path}: no checks after expanding 'include' "
            f"(no evidence = no receipt)")
    if len(claim.checks) > _MAX_CHECKS:
        raise ClaimError(
            f"{path}: {len(claim.checks)} checks after expanding "
            f"'include' exceeds the {_MAX_CHECKS} cap")
    if claim.requirements is not None:
        # Mapping was deferred while suites merged: judge it
        # against the final check names (included checks carry
        # their "[suite] name" verdict label).
        from .requirements import (RequirementsError,
                                   validate_check_names)
        try:
            validate_check_names(
                claim.requirements["items"],
                claim.requirements["map"],
                [c.get("name") for c in claim.checks
                 if isinstance(c, dict)], source=path)
        except RequirementsError as exc:
            raise ClaimError(str(exc)) from exc
    total_needles = _total_needles(claim.checks)
    if total_needles > _MAX_TOTAL_NEEDLES:
        raise ClaimError(
            f"{path}: {total_needles} needles after expanding "
            f"'include' exceeds the {_MAX_TOTAL_NEEDLES} "
            f"total-needles cap; split the suite or drop "
            f"redundant needles")
    return claim


def _rebase_path(value: str, child_dir: str, field_name: str) -> str:
    if _is_windows_abs(value):
        # C:\evidence\out.txt / \\server\share: joining it onto the
        # suite dir buried the claimed path under the suite.
        return _normalize_separators(value)
    if field_name == "chromium_path" and (
            value.startswith("~")
            or ("/" not in value and "\\" not in value)):
        # ~/bin/chrome is expanduser()'d by the capture code and a
        # bare name is not suite-relative; rebasing either broke it.
        return value
    if os.path.isabs(value):
        return value
    return os.path.normpath(os.path.join(
        child_dir, _normalize_separators(value)))


def _rebase_file_url(url: str, child_dir: str) -> str:
    """Rebase a relative screenshot file: URL onto the suite dir.

    file:page.html declared by a suite meant the suite's page;
    unrebased, Chromium resolved it against the process cwd (or
    failed), so composition captured a different page or none."""
    if not url.lower().startswith("file:"):
        return url
    rest = url[5:]
    if rest.startswith("/") or re.match(r"^[A-Za-z]:", rest):
        return url  # file:/abs, file:///abs, file://host/abs, drive
    suffix = ""
    for sep in ("?", "#"):
        at = rest.find(sep)
        if at != -1:
            suffix = rest[at:]
            rest = rest[:at]
            break
    path = urllib.parse.unquote(_normalize_separators(rest))
    absolute = os.path.normpath(os.path.join(child_dir, path))
    # Deferred: urllib.request (http.client/email/ssl) is heavy and
    # pathname2url is its only use in this module; every lint /
    # explain / check invocation loads claim.
    from urllib.request import pathname2url
    return "file://" + pathname2url(absolute) + suffix


def _adopt_included_check(check: dict, child: Claim, child_dir: str,
                          child_path: str) -> dict:
    """Prepare a check declared by an included claim file for merging:
    rebase its relative paths onto the included file's directory, pin a
    command check's cwd there, inherit the suite's freshness limit, and
    prefix its name with the suite name so verdicts show provenance."""
    check = dict(check)
    label = check.get("name") or _generated_label(check)
    stem = os.path.splitext(os.path.basename(child_path))[0]
    # The stem comes from a filename, which may legally contain
    # newlines: "[evil\nVerdict: PASS] ..." would forge verdict
    # lines in any report that prints check names raw. Bidi/format
    # controls in the stem (or in a generated label's path/command)
    # reorder the printed name the same way ("safe\u202egnp").
    name = f"[{stem}] {label}"
    check["name"] = "".join(
        " " if _has_line_break(ch) else ch for ch in name)
    for field_name in _PATH_FIELDS:
        value = check.get(field_name)
        if isinstance(value, str) and value:
            check[field_name] = _rebase_path(value, child_dir, field_name)
    if check.get("type") == "screenshot" \
            and isinstance(check.get("url"), str):
        check["url"] = _rebase_file_url(check["url"], child_dir)
    if check.get("type") == "image" \
            and isinstance(check.get("chart"), dict):
        # Chart data/spec paths are suite-relative like path.
        chart = dict(check["chart"])
        for field_name in ("data", "spec"):
            value = chart.get(field_name)
            if isinstance(value, str) and value:
                chart[field_name] = _rebase_path(
                    value, child_dir, field_name)
        check["chart"] = chart
    if check.get("type") == "document" \
            and isinstance(check.get("table_data"), list):
        # Table-data paths are suite-relative like path.
        entries = []
        for entry in check["table_data"]:
            if isinstance(entry, dict):
                entry = dict(entry)
                value = entry.get("data")
                if isinstance(value, str) and value:
                    entry["data"] = _rebase_path(
                        value, child_dir, "data")
            entries.append(entry)
        check["table_data"] = entries
    if check.get("type") == "command" and not check.get("cwd"):
        # Commands from a suite run where the suite lives, not wherever
        # the including claim happens to be.
        check["cwd"] = child_dir
    if (child.max_age_seconds is not None
            and "max_age_seconds" not in check
            and _supports_max_age(check)):
        check["max_age_seconds"] = child.max_age_seconds
    return check


def _generated_label(check: dict) -> str:
    target = (check.get("path") or check.get("url")
              or check.get("command") or "")
    if check.get("type") == "diff":
        target = f"{check.get('before', '?')} -> {check.get('after', '?')}"
    if isinstance(target, list):
        target = " ".join(str(t) for t in target)
    if isinstance(target, str):
        # URL userinfo / secret query values must not ride into
        # the check name.
        target = _masked_url_text(target)
    ctype = check.get("type", "?")
    return f"{ctype}: {target}" if target else str(ctype)


def parse_claim(data, source: str = "<claim>") -> Claim:
    """Validate already-parsed claim data and return a Claim.

    Inline data cannot use "include" (paths would have nothing to
    resolve against); load such claims from a file with load_claim."""
    if isinstance(data, dict) and "include" in data \
            and data["include"] is None:
        raise ClaimError(
            f"{source}: 'include' is present but null; omit it "
            f"instead of leaving an empty value")
    if isinstance(data, dict) and data.get("include") is not None:
        raise ClaimError(
            f"{source}: 'include' needs a claim file so paths can "
            f"resolve; use load_claim(path) instead of parse_claim")
    return _parse_claim_data(data, source=source)


def _reject_cycles(data, source: str) -> None:
    """Reject self-referential claim data (YAML aliases can build
    it; parse_claim callers can too). A cycle used to hang the
    type validator's container walk forever. Shared-but-acyclic
    sub-objects are fine and walked once."""
    # Lone surrogates ride in with inline data (a JSON-RPC host
    # that kept "\ud800", a direct Python caller) even though the
    # file loaders reject them; downstream they crash encoding
    # (path/name) or can never match evidence text. Reject here so
    # every entry point means the same thing.
    def reject_surrogates(value):
        if isinstance(value, str) and _SURROGATE_RE.search(value):
            raise ClaimError(
                f"{source}: lone surrogate in claim string; "
                f"not valid Unicode text")
        if isinstance(value, int) and not isinstance(value, bool):
            # An int past Python's digit limit cannot be written
            # back out: claim_hash/report json.dumps crashed with
            # a bare ValueError on an inline equals/min_bytes of
            # 10**5000, while the file loaders reject the same
            # literal at parse. Same door, every entry point.
            limit = sys.get_int_max_str_digits() \
                if hasattr(sys, "get_int_max_str_digits") else 4300
            if limit and value.bit_length() > limit * 3.322 \
                    and abs(value) >= 10 ** limit:
                raise ClaimError(
                    f"{source}: integer with over {limit} digits "
                    f"in claim data; it cannot be serialized or "
                    f"verified exactly -- quote it as a string")
    if isinstance(data, dict):
        for key in data:
            reject_surrogates(key)
    done = set()
    stack = [(data, iter(data.values() if isinstance(data, dict)
                         else data if isinstance(data, list)
                         else ()), 0)]
    path = {id(data)}
    nodes = 0
    while stack:
        node, children, depth = stack[-1]
        if depth > _MAX_CLAIM_DEPTH:
            raise ClaimError(
                f"{source}: claim nesting is absurdly deep "
                f"(over {_MAX_CLAIM_DEPTH} levels)")
        advanced = False
        for child in children:
            nodes += 1
            if nodes > _MAX_CLAIM_NODES:
                raise ClaimError(
                    f"{source}: claim has over {_MAX_CLAIM_NODES} "
                    f"values; a claim is a receipt spec, not a "
                    f"data dump")
            reject_surrogates(child)
            if isinstance(child, (dict, list)):
                if id(child) in path:
                    raise ClaimError(
                        f"{source}: claim data is cyclic "
                        f"(self-referential); spell values out")
                if id(child) not in done:
                    if isinstance(child, dict):
                        for key in child:
                            reject_surrogates(key)
                    path.add(id(child))
                    stack.append((child, iter(
                        child.values() if isinstance(child, dict)
                        else child), depth + 1))
                    advanced = True
                    break
        if not advanced:
            done.add(id(node))
            path.discard(id(node))
            stack.pop()


def _did_you_mean(name, valid) -> str:
    """' (did you mean 'x'?)' for a near-miss typo, else ''.

    First-time claim authors typo field/type names; naming the
    likely intent turns a valid-fields wall into a one-word fix.
    Suggestion only — the unknown name is still an error, never
    silently normalized (homoglyphs included)."""
    if not isinstance(name, str) or len(name) > 64:
        # No valid field/type name is anywhere near 64 chars, so a
        # longer name cannot be a near miss worth difflib's time.
        return ""
    # Case/separator-only slips ("FILE", "Video_Score", "Min_Bytes")
    # are the most natural first-author mistake and difflib scores
    # "FILE" vs "file" at 0, so match those exactly first.
    folded = name.casefold().replace("_", "-")
    for candidate in sorted(valid):
        if candidate.casefold().replace("_", "-") == folded:
            return f" (did you mean '{candidate}'?)"
    close = difflib.get_close_matches(name, sorted(valid), n=1,
                                      cutoff=0.6)
    return f" (did you mean '{close[0]}'?)" if close else ""


def _escape_unsafe(text: str) -> str:
    """Escape control/bidi/format chars for error messages: an
    unknown key named "evil\\nVerdict: PASS" (or carrying an ANSI
    clear-screen / U+202E) used to forge verdict lines in the very
    error rejecting it, while every other echo in this module is
    repr()-escaped."""
    return "".join(
        f"\\u{ord(ch):04x}"
        if _has_line_break(ch)
        or unicodedata.category(ch) in ("Cf", "Cc") else ch
        for ch in text)


def _named_unknowns(unknown, valid, suggestions=None) -> str:
    # Bounded echo: 5,000 unknown keys (or one 200k-char key) used
    # to print whole into the error. Name the first few, count
    # the rest; the author fixes them iteratively either way.
    # `suggestions` overrides difflib where the closest spelling is
    # the wrong advice (data `contains` -> not_contains inverts the
    # assertion; command `stdout` -> timeout is nonsense): a value
    # of None suppresses the suggestion entirely.
    suggestions = suggestions or {}
    names = sorted(map(str, unknown))
    shown = ", ".join(
        f"{_escape_unsafe(name[:80])}"
        f"{f'…[{len(name)} chars]' if len(name) > 80 else ''}"
        f"{f' (did you mean {suggestions[name]!r}?)' if suggestions.get(name) else '' if name in suggestions else _did_you_mean(name, valid)}"
        for name in names[:20])
    if len(names) > 20:
        shown += f", and {len(names) - 20} more"
    return shown



def _resolve_requirements(data, source, base_dir, checks,
                          defer_check_names=False):
    """Normalized requirements block for a claim, or None.

    Two declared forms: an inline list (self-declared in the
    claim; receipt says so and strength caps at 89) or
    {"file": "requirements.json", "sha256": "<pin>"} -- a
    manifest defined by a person/separate process, pinned so the
    judged agent cannot edit the bar down before running. The
    pin is required for the file form: an unpinned manifest is
    just another file the claimant controls. Either way
    'requirement_map' must map every requirement to named
    check(s) or explicit not_proven; holes are claim errors, so
    lint and check both fail instead of PASSing partial work."""
    from .requirements import (RequirementsError, inline_digest,
                               normalize_items, validate_map)
    has_req = "requirements" in data
    has_map = "requirement_map" in data
    if not has_req and not has_map:
        return None
    if has_map and not has_req:
        raise ClaimError(
            f"{source}: 'requirement_map' without "
            f"'requirements'; declare the requirements it maps")
    if has_req and not has_map:
        raise ClaimError(
            f"{source}: 'requirements' without "
            f"'requirement_map'; map every requirement to check "
            f"name(s) or declare it not_proven with a reason -- "
            f"unmapped requirements are not covered by a PASS")
    declared = data["requirements"]
    check_names = None if defer_check_names else [
        c.get("name") for c in checks if isinstance(c, dict)]
    try:
        if isinstance(declared, list):
            items = normalize_items(declared, source)
            mapping = validate_map(items, data["requirement_map"],
                                   check_names=check_names,
                                   source=source)
            return {"declared": True, "source": "inline",
                    "pinned": False, "file": None,
                    "sha256": inline_digest(items),
                    "items": items, "map": mapping}
        if not isinstance(declared, dict):
            raise ClaimError(
                f"{source}: 'requirements' must be a list of "
                "{id, text} objects or a {file, sha256} "
                "manifest reference, got "
                f"{type(declared).__name__}")
        unknown = set(declared) - {"file", "sha256"}
        if unknown:
            raise ClaimError(
                f"{source}: 'requirements' has unknown field(s): "
                f"{_named_unknowns(unknown, {'file', 'sha256'})}; "
                f"valid: file, sha256")
        req_file = declared.get("file")
        if not isinstance(req_file, str) or not req_file.strip() \
                or _has_line_break(req_file):
            raise ClaimError(
                f"{source}: 'requirements.file' must be a "
                f"non-empty single-line path string")
        pin = declared.get("sha256")
        if not isinstance(pin, str) or not re.fullmatch(
                r"[0-9a-fA-F]{64}", pin or ""):
            raise ClaimError(
                f"{source}: 'requirements.sha256' pin is "
                f"required for a requirements file (64 hex "
                f"chars; `sha256sum {req_file}`): without a pin "
                f"the claimant can edit the manifest down to "
                f"what already passes. Whoever defines the "
                f"requirements supplies the pin")
        if base_dir is None:
            raise ClaimError(
                f"{source}: 'requirements.file' needs a claim "
                f"file so the manifest path can resolve; use "
                f"load_claim(path) instead of parse_claim, or "
                f"declare requirements inline")
        resolved = req_file if os.path.isabs(req_file) or \
            _is_windows_abs(req_file) else os.path.normpath(
                os.path.join(base_dir,
                             _normalize_separators(req_file)))
        if not os.path.isfile(resolved):
            raise ClaimError(
                f"{source}: requirements file not found: "
                f"{_short_repr(req_file)} (resolved to "
                f"{_short_repr(resolved)})")
        try:
            with open(resolved, "rb") as fh:
                raw = fh.read(_MAX_CLAIM_BYTES + 1)
        except OSError as exc:
            raise ClaimError(
                f"{source}: requirements file is not readable: "
                f"{_short_repr(req_file)} "
                f"({exc.strerror or type(exc).__name__})") from exc
        if len(raw) > _MAX_CLAIM_BYTES:
            raise ClaimError(
                f"{source}: requirements file "
                f"{_short_repr(req_file)} is over "
                f"{_MAX_CLAIM_BYTES // (1024 * 1024)}MB; a "
                f"requirements manifest is a list, not a dump")
        actual = hashlib.sha256(raw).hexdigest()
        if actual != pin.lower():
            raise ClaimError(
                f"{source}: requirements file "
                f"{_short_repr(req_file)} sha256 mismatch: "
                f"pinned {pin.lower()}, actual {actual}; the "
                f"manifest changed after it was pinned -- if "
                f"the change is legitimate, whoever defines "
                f"the requirements re-pins it, never the agent "
                f"being judged")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ClaimError(
                f"{source}: requirements file "
                f"{_short_repr(req_file)} is not UTF-8 text "
                f"({exc})") from exc
        ext = os.path.splitext(resolved)[1].lower()
        try:
            if ext == ".json":
                manifest = _loads_json(text)
            elif ext in (".yaml", ".yml"):
                manifest = _parse_yaml(text, resolved)
            else:
                try:
                    manifest = _loads_json(text)
                except ValueError:
                    manifest = _parse_yaml(text, resolved)
        except ClaimError as exc:
            raise ClaimError(
                f"{source}: requirements file "
                f"{_short_repr(req_file)}: {exc}") from exc
        items = normalize_items(manifest, resolved)
        mapping = validate_map(items, data["requirement_map"],
                               check_names=check_names,
                               source=source)
        return {"declared": True, "source": "file",
                "pinned": True, "file": req_file,
                "sha256": actual, "items": items, "map": mapping}
    except RequirementsError as exc:
        raise ClaimError(str(exc)) from exc


def _parse_claim_data(data, source: str = "<claim>",
                      allow_empty_checks: bool = False,
                      base_dir=None,
                      defer_check_names: bool = False) -> Claim:
    if isinstance(data, list):
        data = {"checks": data}
    if not isinstance(data, dict):
        raise ClaimError(
            f"{source}: claim must be a mapping, got "
            f"{type(data).__name__}; a claim is a JSON/YAML object "
            f"with 'task' and 'checks' (start from "
            f"`showproof init claim.json`)")
    _reject_cycles(data, source)
    # Unknown top-level keys are an error, same as unknown check
    # fields: a typo like "includes:" or "max_age_second:" must not
    # silently drop included checks or the freshness gate.
    # "fixed_from" is provenance metadata written by `showproof fix`
    # into <claim>.fixed.json; it carries no proof semantics.
    # Checked before 'checks' presence so a claim whose only checks
    # hide under a typo ("chekcs:") names the typo instead of just
    # reporting the field it failed to spell.
    valid_top = {"$schema", "task", "claim", "id", "agent",
                 "include", "max_age_seconds", "checks", "fixed_from",
                 "input_lock", "requirements", "requirement_map"}
    unknown = set(data) - valid_top
    if unknown:
        # The bare-check slip: docs show single checks as snippets
        # (data/archive), and a newcomer saves one as the whole
        # claim file. "unknown field(s): columns, path, type"
        # alone does not name the wrap; say it.
        # Any string "type" counts, not only a valid one: a bare
        # check with a typo'd/cased type ("File", "banana") got
        # only the misplaced-field note and no wrap guidance,
        # while the MCP fallback already guided every string
        # type. The type itself is judged once wrapped.
        bare = ("; this looks like a single check, not a claim — "
                "wrap it: {\"task\": \"...\", \"checks\": "
                "[<this check>]}"
                if isinstance(data.get("type"), str)
                and "checks" not in data else "")
        if not bare:
            # A check field at the top level ("path" beside
            # "checks") is placement, not spelling: name where
            # it belongs instead of only listing valid fields.
            misplaced = sorted(
                unknown & set().union(*_FIELDS.values(), _COMMON))
            if misplaced:
                bare = ("; " + ", ".join(misplaced[:5])
                        + (" is a check field" if len(misplaced) == 1
                           else " are check fields")
                        + " — check fields belong inside a "
                          "'checks' entry, not at the top level")
        raise ClaimError(
            f"{source}: unknown top-level field(s): "
            f"{_named_unknowns(unknown, valid_top)}; valid: $schema, "
            f"task, claim, id, agent, include, max_age_seconds, "
            f"checks, fixed_from, input_lock, requirements, "
            f"requirement_map{bare}")
    checks = data.get("checks")
    if checks is None:
        if allow_empty_checks:
            checks = []
        else:
            raise ClaimError(f"{source}: missing required field 'checks' "
                             f"(list of checks proving the claim)")
    if not isinstance(checks, list):
        # The single-check-as-object slip ("checks": {...}) is the
        # natural first-author shape error; name the wrap fix.
        raise ClaimError(
            f"{source}: 'checks' must be a list of check objects, "
            f"got {type(checks).__name__}; wrap it: "
            f"\"checks\": [{{\"type\": \"file\", \"path\": \"...\"}}]")
    if not checks and not allow_empty_checks:
        raise ClaimError(
            f"{source}: 'checks' must be a non-empty list; add "
            f"at least one check that would FAIL if the work "
            f"were broken (start from `showproof init "
            f"claim.json --template code|video|web|api|"
            f"document|data`)")
    if len(checks) > _MAX_CHECKS:
        raise ClaimError(f"{source}: {len(checks)} checks exceeds "
                         f"the {_MAX_CHECKS} cap")
    for i, check in enumerate(checks):
        _validate_check(check, f"{source}: checks[{i}]")
    total_needles = _total_needles(checks)
    if total_needles > _MAX_TOTAL_NEEDLES:
        raise ClaimError(
            f"{source}: {total_needles} needles across all checks "
            f"exceeds the {_MAX_TOTAL_NEEDLES} total-needles cap; "
            f"split the claim or drop redundant needles")
    task = data.get("task") or data.get("claim") or ""
    if not isinstance(task, str):
        raise ClaimError(f"{source}: 'task' must be a string")
    for field_name in ("task", "claim", "id", "agent",
                       "$schema", "fixed_from"):
        value = data.get(field_name)
        if value is not None and not isinstance(value, str):
            # $schema/fixed_from used to accept any JSON value
            # (a dict, NaN, a list): the schema says string, and
            # an ignored field is still not a smuggling channel.
            raise ClaimError(f"{source}: '{field_name}' must be a string")
    # Newlines/control chars in claim metadata would let a claim
    # forge verdict lines in terminal/CI logs ("x\nVerdict: PASS"
    # in claim/agent/id printed exactly like the real verdict in
    # explain/report output; only task was guarded). Unicode line
    # separators split lines in log viewers too, and bidi/format
    # controls visually reorder the printed metadata
    # ("safe\u202egnp.exe" renders as another name) -- the set
    # `init --task`/scaffold already reject, now at load too.
    for field_name in ("task", "claim", "id", "agent",
                       "$schema", "fixed_from"):
        value = data.get(field_name)
        if isinstance(value, str) and _has_line_break(value):
            raise ClaimError(
                f"{source}: '{field_name}' must be a single line "
                f"without control characters")
        if isinstance(value, str) \
                and len(value) > _MAX_METADATA_CHARS:
            raise ClaimError(
                f"{source}: '{field_name}' is {len(value)} "
                f"characters, over the {_MAX_METADATA_CHARS} cap; "
                f"metadata is a title/statement printed in the "
                f"verdict, not a document")
        if field_name in ("task", "claim") \
                and isinstance(value, str) and value \
                and not value.strip():
            # A whitespace-only task is truthy, so it hid the
            # claim fallback and printed a blank verdict title.
            raise ClaimError(
                f"{source}: '{field_name}' must not be "
                f"whitespace-only; omit it or state the task")
    if "max_age_seconds" in data \
            and data["max_age_seconds"] is None:
        raise ClaimError(
            f"{source}: 'max_age_seconds' is present but null; "
            f"omit it instead of leaving an empty value that "
            f"silently drops the freshness gate")
    max_age = _validate_max_age(data.get("max_age_seconds"),
                                 f"{source}: 'max_age_seconds'")
    input_lock = None
    if "input_lock" in data:
        from .inputlock import InputLockError, validate_claim_lock
        try:
            input_lock = validate_claim_lock(data["input_lock"],
                                             source)
        except InputLockError as exc:
            raise ClaimError(str(exc)) from None
    requirements = _resolve_requirements(
        data, source, base_dir, checks,
        defer_check_names=defer_check_names)
    return Claim(
        task=task,
        claim=str(data.get("claim") or ""),
        id=str(data.get("id") or ""),
        agent=str(data.get("agent") or ""),
        checks=checks,
        raw=data,
        max_age_seconds=max_age,
        input_lock=input_lock,
        check_sources=[""] * len(checks),
        check_origins=[("",)] * len(checks),
        check_max_age_explicit=[
            "max_age_seconds" in c for c in checks],
        requirements=requirements,
    )


# Bidi/format controls that reorder or invisibly mark displayed
# text: LRM/RLM, embeddings/overrides, isolates, ALM, BOM, plus
# the invisible format set badge/report already refuse (soft
# hyphen, Mongolian vowel separator, zero-width space, word
# joiner + invisible operators, deprecated format controls,
# interlinear annotation anchors, tag characters). The C1
# controls ride along: U+009B/U+009D are CSI/OSC terminal
# escapes, so a name carrying them erased or retitled the
# verdict line it printed in while the docs promised control
# characters in metadata are an error. Same set cli/scaffold
# reject in a task and the MCP fallback mirrors; the claim
# schema patterns carry the BMP part. ZWNJ/ZWJ stay legal
# (Persian text, emoji sequences), as do script format
# characters with visible jobs (Arabic number signs etc.).
_LINE_BREAK_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b\u200e\u200f"
    "\u2028\u2029\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff"
    "\ufff9-\ufffb\U000e0001\U000e0020-\U000e007f]")


def _has_line_break(value: str) -> bool:
    """True for text unfit to print as one verdict line: controls
    (C0, DEL, C1), line/paragraph separators, and bidi/invisible
    format controls."""
    return _LINE_BREAK_RE.search(value) is not None


def _is_finite_number(value) -> bool:
    """math.isfinite() on a several-hundred-digit int raises
    OverflowError (it converts to float first); ints are always
    finite, so only floats need the test. timeout/min_stdev/
    max_changed_fraction validation crashed bare on huge ints."""
    return isinstance(value, int) or math.isfinite(value)


def _float_convertible(value) -> bool:
    """True when float(value) is finite: the runner converts
    aspect_ratio/min_fps/max_fps to float (or multiplies by a
    float), so a huge int there crashed the check instead of
    failing validation."""
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _validate_max_age(value, where: str):
    """Freshness limit must be a non-negative number of seconds."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClaimError(f"{where} must be a number of seconds, "
                         f"got {_short_repr(value)}")
    try:
        number = float(value)
    except OverflowError:
        # A several-hundred-digit integer literal (JSON/YAML) is a
        # claim error, not a traceback: float() and math.isfinite()
        # both raise OverflowError on it.
        raise ClaimError(f"{where} must be a finite number >= 0, "
                         f"got an integer too large to represent")
    if not math.isfinite(number) or number < 0:
        # NaN compares false against every age: a NaN limit would
        # make any stale evidence "fresh" forever.
        raise ClaimError(f"{where} must be a finite number >= 0, "
                         f"got {_short_repr(value)}")
    return number


def _validate_check(check, where: str) -> None:
    if not isinstance(check, dict):
        raise ClaimError(
            f"{where}: check must be an object like "
            f"{{\"type\": \"file\", \"path\": \"...\"}}, got "
            f"{type(check).__name__}")
    ctype = check.get("type")
    if ctype is None:
        raise ClaimError(f"{where}: missing required field 'type'; "
                         f"valid types: {', '.join(CHECK_TYPES)}")
    if ctype not in CHECK_TYPES:
        raise ClaimError(f"{where}: unknown check type "
                         f"{_short_repr(ctype)}"
                         f"{_did_you_mean(ctype, CHECK_TYPES)}; "
                         f"valid types: {', '.join(CHECK_TYPES)}")
    if ctype == "screenshot" and "contains_text" in check:
        raise ClaimError(
            f"{where}: screenshot check has no contains_text (no OCR); "
            f"for a url capture use require_text (rendered DOM text, "
            f"still not OCR), else prove wording with a url/text check")
    unknown = set(check) - _FIELDS[ctype] - _COMMON
    if unknown:
        # Natural first-author fields that do not exist on this type
        # get the fix, not just the valid-fields wall: freshness on a
        # non-file check, content search on a shape check, and the
        # stream names on a command check.
        suggestions, hints = {}, []
        if "max_age_seconds" in unknown:
            suggestions["max_age_seconds"] = None
            hints.append(
                "max_age_seconds only applies to file-backed checks "
                "(not command/git/url, which have no evidence file "
                "to age); remove it here and put freshness on the "
                "file-backed checks or at the claim top level")
        if ctype == "data" and "contains" in unknown:
            suggestions["contains"] = None
            hints.append(
                "data has no contains: assert the shape with "
                "columns/min_rows/no_nulls_in/column_types, or use a "
                "text/file check to search the raw bytes")
        if ctype == "command":
            for stream in ("stdout", "stderr"):
                if stream in unknown:
                    suggestions[stream] = f"{stream}_contains"
        # A top-level claim field inside a check ("include"
        # nested in checks[0] merges nothing) is placement, not
        # spelling: name where it belongs. max_age_seconds has
        # its own hint above.
        misplaced = sorted(unknown & {
            "$schema", "task", "claim", "id", "agent", "include",
            "checks", "fixed_from", "input_lock",
            "requirements", "requirement_map"})
        if misplaced:
            for name in misplaced:
                suggestions[name] = None
            hints.append(
                ", ".join(misplaced[:5])
                + (" is a top-level claim field"
                   if len(misplaced) == 1
                   else " are top-level claim fields")
                + " — move it out of the check to the claim "
                  "top level")
        # map(str, ...): inline data can carry non-string keys,
        # and sorted() over mixed key types crashed with TypeError
        # instead of naming the unknown fields.
        raise ClaimError(
            f"{where}: unknown field(s) for {ctype} check: "
            f"{_named_unknowns(unknown, _FIELDS[ctype] | _COMMON, suggestions)}; "
            f"valid: {', '.join(sorted(_FIELDS[ctype] | _COMMON))}"
            + "".join(f"; {hint}" for hint in hints))
    if "max_age_seconds" in check:
        _validate_max_age(check["max_age_seconds"],
                          f"{where}: 'max_age_seconds'")
    if "timeout" in check:
        # timeout: null/0/negative/"5" must fail loudly: null silently
        # meant "wait forever", 0 meant instant timeout.
        timeout = check["timeout"]
        if isinstance(timeout, bool) \
                or not isinstance(timeout, (int, float)) \
                or not _is_finite_number(timeout) or timeout <= 0 \
                or timeout > _MAX_TIMEOUT_SECONDS:
            raise ClaimError(
                f"{where}: timeout must be a positive number of "
                f"seconds (at most {_MAX_TIMEOUT_SECONDS}), "
                f"got {_short_repr(timeout)}")
    if ctype == "url" and "follow_redirects" in check \
            and not isinstance(check["follow_redirects"], bool):
        raise ClaimError(f"{where}: url follow_redirects must be "
                         f"true/false, got {_short_repr(check['follow_redirects'])}")
    for alternatives in _REQUIRED[ctype]:
        if not any(check.get(a) not in (None, "") for a in alternatives):
            raise ClaimError(f"{where}: {ctype} check requires "
                             f"{' or '.join(alternatives)}")
    _validate_types(check, where)
    _validate_not_trivial(check, where)
    if ctype == "command":
        _validate_command(check, where)
    if ctype == "screenshot":
        _validate_screenshot(check, where)
    if ctype == "git":
        _validate_git(check, where)
    if ctype in ("diff", "audio"):
        _validate_diff_audio(check, where)
    if ctype == "document":
        _validate_document(check, where)
    if ctype == "image" and check.get("chart") is not None:
        # Shared with the runner: same shapes judged both ways.
        from .chart import chart_config_error
        chart_error = chart_config_error(check)
        if chart_error:
            raise ClaimError(
                f"{where}: {_bounded_message(chart_error)}")
    if ctype in ("text", "document") \
            and check.get("citations") is not None:
        # Shared with the runner: same shapes judged both ways.
        from .checks import _citations_config
        _config, citations_error = _citations_config(check)
        if citations_error:
            raise ClaimError(
                f"{where}: {_bounded_message(citations_error)}")
        if ctype == "text" and not check.get("path"):
            raise ClaimError(
                f"{where}: citations requires a text file path: "
                f"URLs in inline claim text are supplied by the "
                f"claim itself and prove no document cites them")
    if ctype == "data":
        _validate_data(check, where)
    if ctype == "archive":
        _validate_archive(check, where)
    if ctype in ("video", "video-score"):
        for field_name, _metric, lo, hi, integer, _label in \
                AESTHETIC_BOUNDS:
            value = check.get(field_name)
            if value is None:
                continue
            bad_type = isinstance(value, bool) or not isinstance(
                value, int if integer else (int, float))
            if bad_type or not _is_finite_number(value) \
                    or not lo <= value <= hi:
                kind = "an integer" if integer else "a number"
                raise ClaimError(
                    f"{where}: {field_name} {_short_repr(value)} "
                    f"must be {kind} between {lo} and {hi}")
    if ctype == "video-score":
        min_score = check["min_score"]
        if (not isinstance(min_score, (int, float))
                or isinstance(min_score, bool)
                or not 0 <= min_score <= 100):
            raise ClaimError(f"{where}: video-score min_score must be a "
                             f"number 0-100, got {_short_repr(min_score)}")
        profile = check.get("profile", "speech")
        if profile not in ("speech", "sfx"):
            raise ClaimError(f"{where}: video-score profile must be "
                             f"'speech' or 'sfx', got {_short_repr(profile)}")
        audio_stream = check.get("audio_stream")
        if audio_stream is not None and (
                isinstance(audio_stream, bool)
                or not isinstance(audio_stream, int)
                or audio_stream < 0):
            raise ClaimError(
                f"{where}: video-score audio_stream must be an "
                f"integer >= 0, got {_short_repr(audio_stream)}")
        if profile == "sfx" and check.get("captions_burned"):
            raise ClaimError(f"{where}: captions_burned has no meaning "
                             f"with profile 'sfx' (no speech to "
                             f"caption); drop one of them")


# --------------------------------------------------------------------------
# YAML subset parser
#
# Deterministic on purpose: the same claim file must mean the same
# thing whether or not PyYAML happens to be installed, so claim
# loading never delegates to PyYAML. Constructs outside the subset
# (anchors/aliases, tags, merge keys, multiple documents, directives,
# complex keys) raise ClaimError naming the line instead of being
# silently read as literal strings -- "not_contains: &x evil" used
# to search for the literal text "&x evil", which never matches, so
# the check passed while evil sat in the file. Quote a value to use
# those characters literally.
# --------------------------------------------------------------------------

_YAML_MAX_LINES = 1_000_000
_YAML_MAX_NODES = 1_000_000
_YAML_MAX_DEPTH = 200
# Indent digit is 1-9 (YAML spec): |0 used to parse with the
# content's own indentation kept, a meaning no YAML reader gives it.
_BLOCK_HEADER_RE = re.compile(r"^([|>])(?:([+-])([1-9])?|([1-9])([+-])?)?$")
_YAML_TRUE = {"true", "True", "TRUE", "yes", "Yes", "YES",
              "on", "On", "ON"}
_YAML_FALSE = {"false", "False", "FALSE", "no", "No", "NO",
               "off", "Off", "OFF"}
_YAML_NULL = {"null", "Null", "NULL", "~"}
_YAML_INT_RE = re.compile(r"^[+-]?(?:0|[1-9](?:_?\d)*)$")
_YAML_LEADING_ZERO_RE = re.compile(r"^[+-]?0(?:_?\d)+$")
_YAML_HEX_RE = re.compile(r"^([+-]?)0x[0-9a-fA-F](?:_?[0-9a-fA-F])*$")
_YAML_BIN_RE = re.compile(r"^([+-]?)0b[01](?:_?[01])*$")
_YAML_OCT_RE = re.compile(r"^([+-]?)0o[0-7](?:_?[0-7])*$")
_YAML_FLOAT_RE = re.compile(
    r"^[+-]?(?:(?:\d(?:_?\d)*)?\.\d(?:_?\d)*"
    r"|\d(?:_?\d)*\.(?:\d(?:_?\d)*)?)"
    r"(?:[eE][+-]?\d+)?$|^[+-]?\d(?:_?\d)*[eE][+-]?\d+$")
_YAML_NUMERIC_CHARS_RE = re.compile(
    r"[+-]?[0-9][0-9a-fA-FxXbBoOeE._+-]*")
_YAML_NONFINITE_WORDS = {"inf", "Inf", "INF", "infinity",
                         "Infinity", "nan", "NaN", "NAN"}
_YAML_NONFINITE_RE = re.compile(
    r"^[+-]?(?:\.inf|\.Inf|\.INF|inf|Inf|INF|infinity|Infinity"
    r"|\.nan|\.NaN|\.NAN|nan|NaN|NAN)$")


def _parse_yaml(text: str, source: str):
    # No BOM stripping here: claim files are read as utf-8-sig,
    # which removes exactly one BOM. A second BOM is invisible
    # leading whitespace and errors like other non-space indent
    # (JSON rejects a double BOM too).
    nul = text.find("\x00")
    if nul != -1:
        line = text[:nul].count("\n") + 1
        raise ClaimError(f"{source}:{line}: NUL byte in claim YAML")
    if text.count("\n") > _YAML_MAX_LINES:
        raise ClaimError(
            f"{source}: claim YAML has over {_YAML_MAX_LINES} lines; "
            f"a claim is a receipt spec, not a data dump")
    return _YamlSubset(text, source).parse()


class _YamlSubset:
    """Line-based parser for the documented YAML subset.

    Structural lines are (indent, content, lineno, tab_indented);
    blank and comment lines are dropped from that list but kept in
    raw_lines, because block scalars (| and >) consume raw text:
    blank lines, comment lines, and relative indentation inside a
    block scalar are content, not structure."""

    def __init__(self, text: str, source: str):
        self.source = source
        self.raw_lines = text.splitlines()
        self.lines = []
        for lineno, raw in enumerate(self.raw_lines, 1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            rest = raw.lstrip()
            leading = raw[:len(raw) - len(rest)]
            indent = len(raw) - len(raw.lstrip(" "))
            # Any leading whitespace that is not a plain space
            # (tab, NBSP, em/ideographic space) is invisible
            # structure: strip() ate it and the indent count
            # treated it as nesting a reviewer cannot see. A
            # stray BOM / zero-width character at line start is
            # the same trick (it glues itself to the key).
            bad_indent = any(ch != " " for ch in leading) or \
                rest[:1] in ("\ufeff", "\u200b", "\u200c",
                             "\u200d", "\u2060")
            self.lines.append((indent, stripped, lineno,
                               bad_indent))
        self.nodes = 0

    def err(self, lineno, message):
        raise ClaimError(f"{self.source}:{lineno}: {message}")

    def count_node(self, lineno):
        self.nodes += 1
        if self.nodes > _YAML_MAX_NODES:
            self.err(lineno, f"claim YAML has over "
                              f"{_YAML_MAX_NODES} values; a claim is "
                              f"a receipt spec, not a data dump")

    def parse(self):
        if not self.lines:
            # Whitespace-only never reaches here (the loader's
            # empty check fires first); this is comments only,
            # which read as "empty" with no explanation.
            raise ClaimError(
                f"{self.source}: empty claim file (nothing but "
                f"comments or blank lines; write one with "
                f"`showproof init <path>`, or fill in "
                f"task/claim/checks)")
        idx = 0
        indent, content, lineno, tab = self.lines[0]
        if tab:
            self.err(lineno, "tabs and other non-space whitespace are not allowed for YAML indentation; use spaces")
        if content.startswith("%"):
            self.err(lineno, "YAML directives (%...) are outside "
                             "the claim subset")
        if content == "---" or content.startswith("--- "):
            rest = _strip_yaml_comment(content[3:]).strip()
            if not rest:
                idx = 1
                if idx >= len(self.lines):
                    raise ClaimError(
                        f"{self.source}: empty claim file "
                        f"(nothing but comments or document "
                        f"markers; write one with "
                        f"`showproof init <path>`, or fill in "
                        f"task/claim/checks)")
            elif _split_key(rest) is not None:
                self.err(lineno, "a mapping cannot start on the "
                                 "'---' line; put it on the next line")
            else:
                # "--- {a: 1}" / "--- [..]": value on the marker line.
                self.lines[0] = (0, rest, lineno, False)
        value, idx = self.block(idx, self.lines[idx][0], 0)
        if idx < len(self.lines) \
                and self.lines[idx][1] == "...":
            idx += 1  # explicit document end, then nothing
        if idx < len(self.lines):
            _, content, lineno, tab = self.lines[idx]
            if tab:
                self.err(lineno,
                         "tabs and other non-space whitespace are not allowed for YAML indentation; use spaces")
            if content == "---" or content.startswith("--- "):
                self.err(lineno, "multiple YAML documents are "
                                 "outside the claim subset; one "
                                 "claim per file")
            if content.startswith("%"):
                self.err(lineno, "YAML directives (%...) are "
                                 "outside the claim subset")
            # No content echo: an include (or a sniffed non-claim
            # name) can point at a file the claim author does not
            # own, and linting that claim printed the file's line
            # into CI logs ("include: /etc/passwd" echoed a
            # passwd entry). The line number is the fix pointer.
            self.err(lineno, "unexpected content "
                             "(bad indentation?)")
        return value

    def block(self, idx, indent, depth):
        if depth > _YAML_MAX_DEPTH:
            self.err(self.lines[idx][2],
                     "claim YAML nesting is absurdly deep")
        _, content, lineno, tab = self.lines[idx]
        if tab:
            self.err(lineno, "tabs and other non-space whitespace are not allowed for YAML indentation; use spaces")
        if content.startswith("%"):
            self.err(lineno, "YAML directives (%...) are outside "
                             "the claim subset")
        if content in ("---", "...") \
                or content.startswith("--- "):
            self.err(lineno, "multiple YAML documents are outside "
                             "the claim subset; one claim per file")
        if content == "-" or content.startswith("- "):
            return self.list(idx, indent, depth)
        if content == "?" or content.startswith("? "):
            self.err(lineno, "complex YAML keys (? ...) are "
                             "outside the claim subset")
        if _split_key(content) is not None:
            return self.map(idx, indent, depth)
        return self.scalar(content, lineno, depth), idx + 1

    def map(self, idx, indent, depth, first=None):
        out = {}
        pending = first  # (content, lineno) from a "- key: value" item
        while True:
            if pending is not None:
                content, lineno = pending
                pending = None
            else:
                if idx >= len(self.lines):
                    break
                ind, content, lineno, tab = self.lines[idx]
                if ind < indent:
                    break
                if tab:
                    self.err(lineno, "tabs and other non-space "
                                     "whitespace are not allowed "
                                     "for YAML indentation; "
                                     "use spaces")
                if ind > indent:
                    self.err(lineno, "unexpected indent")
                if content == "..." or content == "---" \
                        or content.startswith("--- "):
                    break  # parse() reports the extra document
                if content.startswith("%"):
                    self.err(lineno, "YAML directives (%...) are "
                                     "outside the claim subset")
                if content == "?" or content.startswith("? "):
                    self.err(lineno, "complex YAML keys (? ...) "
                                     "are outside the claim subset")
                if _split_key(content) is None:
                    break
                idx += 1
            key, rest = _split_key(content)
            if key == "<<" and content.lstrip()[:1] not in "\"'":
                # A quoted '<<' is a literal key (an unknown
                # field, named as such by validation), not a
                # merge key: quoting is how YAML spells it.
                self.err(lineno, "YAML merge keys (<<) and anchors "
                                 "are outside the claim subset; "
                                 "spell the fields out")
            if key in out:
                self.err(lineno, f"duplicate key {_short_repr(key)} in "
                                 f"claim YAML")
            self.count_node(lineno)
            rest = _strip_yaml_comment(rest).strip()
            header = _BLOCK_HEADER_RE.match(rest)
            if header:
                value, idx = self.block_scalar(
                    header, lineno, indent, idx)
            elif rest[:1] in ("|", ">"):
                self.err(lineno, f"malformed block scalar header "
                                 f"{_short_repr(rest)} (want |, >, |-, >-, |+, "
                                 f">+, optionally with an indent "
                                 f"digit like |2)")
            elif rest:
                value = self.scalar(rest, lineno, depth)
            elif idx < len(self.lines) \
                    and self.lines[idx][0] > indent:
                value, idx = self.block(idx, self.lines[idx][0],
                                        depth + 1)
            elif idx < len(self.lines) \
                    and self.lines[idx][0] == indent \
                    and (self.lines[idx][1] == "-"
                         or self.lines[idx][1].startswith("- ")):
                # YAML allows list items at the key's own indent.
                value, idx = self.list(idx, indent, depth + 1)
            else:
                value = None
            out[key] = value
        return out, idx

    def list(self, idx, indent, depth):
        out = []
        while idx < len(self.lines):
            ind, content, lineno, tab = self.lines[idx]
            if ind != indent or not (content == "-"
                                     or content.startswith("- ")):
                break
            if tab:
                self.err(lineno, "tabs and other non-space "
                                 "whitespace are not allowed "
                                 "for YAML indentation; use spaces")
            idx += 1
            self.count_node(lineno)
            after = content[1:]
            if after.startswith("\t"):
                self.err(lineno, "tabs not allowed after '-' in "
                                 "claim YAML")
            content_col = indent + 1 + (
                len(after) - len(after.lstrip(" ")))
            item = _strip_yaml_comment(after.strip()).strip()
            header = _BLOCK_HEADER_RE.match(item)
            if not item:
                if idx < len(self.lines) \
                        and self.lines[idx][0] > indent:
                    value, idx = self.block(
                        idx, self.lines[idx][0], depth + 1)
                else:
                    value = None
            elif header:
                value, idx = self.block_scalar(
                    header, lineno, indent, idx)
            elif item[:1] in ("|", ">"):
                self.err(lineno, f"malformed block scalar header "
                                 f"{_short_repr(item)}")
            elif item == "-" or item.startswith("- "):
                self.err(lineno, "a nested list on the same line "
                                 "('- - x') is outside the claim "
                                 "subset; indent the inner list, "
                                 "or quote the value")
            elif _split_key(item) is not None:
                # "- key: value" starts a map whose sibling keys
                # align under the first key (content_col). Parsed
                # in place: copying every remaining line per item
                # made a 10k-check YAML claim quadratic.
                value, idx = self.map(idx, content_col, depth + 1,
                                      first=(item, lineno))
            else:
                value = self.scalar(item, lineno, depth)
            out.append(value)
        return out, idx

    def block_scalar(self, header, header_lineno, parent_indent,
                     idx):
        style = header.group(1)
        chomp = header.group(2) or header.group(5) or ""
        explicit = header.group(3) or header.group(4)
        block_indent = parent_indent + int(explicit) \
            if explicit else None
        start = header_lineno  # raw_lines index of the next line
        i = start
        while i < len(self.raw_lines):
            raw = self.raw_lines[i]
            if not raw.strip():
                i += 1
                continue
            ind = len(raw) - len(raw.lstrip(" "))
            if ind <= parent_indent:
                break
            if block_indent is None:
                block_indent = ind
            if ind < block_indent:
                break  # structural line; the caller errors on it
            i += 1
        if block_indent is None:
            block_indent = parent_indent + 1
        text_lines = [
            raw[block_indent:] if raw.strip() else ""
            for raw in self.raw_lines[start:i]]
        # Structural entries inside the block (its content lines)
        # are consumed by line number, whatever they look like.
        while idx < len(self.lines) and self.lines[idx][2] <= i:
            idx += 1
        trailing = 0
        while trailing < len(text_lines) \
                and text_lines[-1 - trailing] == "":
            trailing += 1
        core = text_lines[:len(text_lines) - trailing] \
            if trailing else text_lines
        if not core:
            return ("\n" * len(text_lines) if chomp == "+" else "",
                    idx)
        if style == "|":
            core_text = "\n".join(core)
        else:  # folded: single newlines become spaces
            parts = [core[0]]
            for prev, line in zip(core, core[1:]):
                if line == "":
                    parts.append("\n")
                elif prev == "":
                    parts.append(line)
                elif line.startswith(" ") or prev.startswith(" "):
                    parts.append("\n" + line)
                else:
                    parts.append(" " + line)
            core_text = "".join(parts)
        if chomp == "-":
            return core_text, idx
        if chomp == "+":
            return core_text + "\n" * (1 + trailing), idx
        return core_text + "\n", idx  # clip: one trailing newline

    def scalar(self, token, lineno, depth):
        if depth > _YAML_MAX_DEPTH:
            self.err(lineno, "claim YAML nesting is absurdly deep")
        self.count_node(lineno)
        token = _strip_yaml_comment(token).strip()
        if not token:
            return None
        first = token[0]
        if first == "&":
            self.err(lineno, "YAML anchors (&name) are outside "
                             "the claim subset; spell the value "
                             "out, or quote it to use '&' literally")
        if first == "*":
            self.err(lineno, "YAML aliases (*name) are outside "
                             "the claim subset; spell the value "
                             "out, or quote it to use '*' literally")
        if first == "!":
            self.err(lineno, "YAML tags (!tag) are outside the "
                             "claim subset; quote the value to "
                             "use '!' literally")
        if first in "%@`":
            self.err(lineno, f"a plain YAML scalar cannot start "
                             f"with {_short_repr(first)}; quote the value")
        if first in "|>":
            self.err(lineno, "block scalars (| and >) are only "
                             "allowed as a mapping or list value; "
                             "quote the value to use it literally")
        if token == "?" or token.startswith("? ") \
                or first == ":":
            self.err(lineno, "complex YAML keys are outside the "
                             "claim subset; quote the value")
        if first in "[{":
            value, pos = self.flow_value(token, 0, lineno, depth)
            if token[pos:].strip():
                self.err(lineno, "unexpected text after inline "
                                 f"value: {_short_repr(token[pos:].strip())}")
            return value
        if first in "\"'":
            return _decode_yaml_quoted(token, self.source, lineno)
        if first in "]}":
            self.err(lineno, f"unbalanced {_short_repr(first)} in claim YAML")
        return self.plain_scalar(token, lineno)

    def plain_scalar(self, token, lineno):
        first = token[0]
        if first in "&*!%@`|>" or token == "?" \
                or token.startswith("? ") or first == ":":
            # Re-run the indicator checks in scalar() wording by
            # delegating: flow plain scalars reach here directly.
            return self.scalar(token, lineno, 0)
        if token == "-" or token.startswith("- "):
            self.err(lineno, "unexpected '-' in claim YAML; "
                             "quote the value to use it literally")
        if token in _YAML_TRUE:
            return True
        if token in _YAML_FALSE:
            return False
        if token in _YAML_NULL:
            return None
        if first.isalpha() or first == "_":
            # Only the bool/null/non-finite spellings above are
            # non-strings starting with a letter. Skipping the
            # seven numeric regexes per word keeps a 500k-item
            # flow list (or 10k-check claim) linear and fast.
            if token in _YAML_NONFINITE_WORDS:
                self.err(lineno, f"non-finite number {_short_repr(token)} is "
                                 f"not allowed in a claim; quote "
                                 f"it to use it as a string")
            return token
        if len(token) > 512:
            # A numeric token this long is either an absurd
            # number (a 100k-digit hex int later crashes report
            # serialization on Python's int-string limit) or a
            # long string that merely starts with a digit. The
            # numeric regexes over megabytes of digits took
            # seconds; a charset test is C-speed. Quote a long
            # digit string to use it as a needle.
            if _YAML_NUMERIC_CHARS_RE.fullmatch(token):
                self.err(lineno, "number in claim YAML has "
                                 "absurdly many digits; quote it "
                                 "to use it as a string")
            return token
        if _YAML_NONFINITE_RE.match(token):
            self.err(lineno, f"non-finite number {_short_repr(token)} is not "
                             f"allowed in a claim; quote it to use "
                             f"it as a string")
        if _YAML_LEADING_ZERO_RE.match(token):
            # PyYAML reads 0100 as octal 64, a JSON-minded author
            # means 100; guessing either way can weaken a bound.
            self.err(lineno, f"ambiguous leading-zero number "
                             f"{_short_repr(token)} (YAML reads it as octal); "
                             f"drop the zero, or quote it")
        for regex, base in ((_YAML_HEX_RE, 16), (_YAML_BIN_RE, 2),
                            (_YAML_OCT_RE, 8)):
            if regex.match(token):
                sign = -1 if token.startswith("-") else 1
                digits = token.lstrip("+-")[2:].replace("_", "")
                return sign * int(digits, base)
        if _YAML_INT_RE.match(token):
            try:
                return int(token.replace("_", ""))
            except ValueError:
                self.err(lineno, "integer in claim YAML has "
                                 "absurdly many digits")
        if _YAML_FLOAT_RE.match(token):
            value = float(token.replace("_", ""))
            if not math.isfinite(value):
                self.err(lineno, f"number {_short_repr(token)} overflows to "
                                 f"infinity; quote it to use it "
                                 f"as a string")
            if value == 0.0 and any(
                    ch in "123456789" for ch in
                    token.split("e")[0].split("E")[0]):
                # 1e-999 underflows to exactly 0.0: equals: 0 then
                # passes a value that is not zero (the strict JSON
                # loaders reject the same spelling).
                self.err(lineno, f"number {_short_repr(token)} underflows to "
                                 f"zero; quote it to use it as a "
                                 f"string")
            from decimal import Decimal
            if Decimal(token.replace("_", "")) \
                    != Decimal(repr(value)):
                # Same collapse as the JSON loaders: equals:
                # 1.0000000000000001 read as 1.0 and PASSed 1.
                self.err(lineno, f"number {_short_repr(token)} loses "
                                 f"precision as a float (reads "
                                 f"as {_short_repr(value)}); quote it to use "
                                 f"it as a string, or use fewer "
                                 f"digits")
            return value
        # Plain string. Dates (2026-12-14) and ratios (9:16) stay
        # strings here, unlike PyYAML (date / sexagesimal int):
        # contains/aspect_ratio needles mean the literal text.
        return token

    def flow_value(self, s, pos, lineno, depth, allow_pair=False):
        """Parse one flow value at s[pos:]; return (value, pos).

        Cursor-based, not substring recursion: re-scanning the
        remaining token at every nesting level made a deeply
        nested inline value quadratic in the line length."""
        if depth > _YAML_MAX_DEPTH:
            self.err(lineno, "claim YAML nesting is absurdly deep")
        while pos < len(s) and s[pos] in " \t":
            pos += 1
        if pos >= len(s):
            self.err(lineno, "unbalanced inline value (inline "
                             "lists/maps must close on the same "
                             "line)")
        self.count_node(lineno)
        ch = s[pos]
        if ch in "&*!%@`|>":
            # An anchor/tag/alias decorating a flow collection
            # ("[&a {..}]", "{k: !!seq [..]}") used to die as
            # "unbalanced inline value" when the plain-token scan
            # hit the bracket; name the construct like every
            # other position does.
            self.plain_scalar(ch, lineno)  # raises the indicator
        if ch == "[":
            return self.flow_list(s, pos, lineno, depth)
        if ch == "{":
            return self.flow_map(s, pos, lineno, depth)
        if ch in "\"'":
            end = _quoted_end_at(s, pos)
            if end is None:
                self.err(lineno, "unterminated quoted string in "
                                 "inline value")
            value = _decode_yaml_quoted(s[pos:end], self.source,
                                         lineno)
            pos = end
            pair = self.flow_pair(s, pos, lineno, depth,
                                  allow_pair, value)
            return pair if pair is not None else (value, pos)
        if ch in ",]}":
            self.err(lineno, "empty entry in inline value")
        start = pos
        while pos < len(s) and s[pos] not in ",]}":
            if s[pos] in "[{":
                self.err(lineno, "unbalanced inline value")
            if allow_pair and s[pos] == ":" and (
                    pos + 1 >= len(s) or s[pos + 1] in " \t,]}"):
                break
            pos += 1
        token = s[start:pos].strip()
        if not token:
            self.err(lineno, "empty entry in inline value")
        if allow_pair and pos < len(s) and s[pos] == ":":
            pair = self.flow_pair(s, pos, lineno, depth, True,
                                  token, key_is_plain=True)
            return pair
        return self.plain_scalar(token, lineno), pos

    def flow_pair(self, s, pos, lineno, depth, allow_pair, key,
                  key_is_plain=False):
        """'[a: b]' is a one-pair map in YAML. At s[pos] == ':'
        (or just past a quoted key), parse the pair; else None."""
        if not allow_pair:
            return None
        probe = pos
        while probe < len(s) and s[probe] in " \t":
            probe += 1
        if probe >= len(s) or s[probe] != ":":
            return None
        after = probe + 1
        if after < len(s) and s[after] not in " \t,]}":
            return None
        if key_is_plain and key[:1] in "&*!%@`|>":
            self.plain_scalar(key, lineno)  # raises the indicator
        if key == "<<" and key_is_plain:
            # Quoted '<<' is a literal key, not a merge key.
            self.err(lineno, "YAML merge keys (<<) are outside "
                             "the claim subset")
        pos = after
        while pos < len(s) and s[pos] in " \t":
            pos += 1
        if pos < len(s) and s[pos] in ",]}":
            return {key: None}, pos
        value, pos = self.flow_value(s, pos, lineno, depth + 1)
        return {key: value}, pos

    def flow_list(self, s, pos, lineno, depth):
        pos += 1
        out = []
        while True:
            while pos < len(s) and s[pos] in " \t":
                pos += 1
            if pos >= len(s):
                self.err(lineno, "unbalanced inline list (must "
                                 "close on the same line)")
            if s[pos] == "]":
                return out, pos + 1
            if s[pos] == ",":
                self.err(lineno, "empty entry in inline list "
                                 "(',,')")
            value, pos = self.flow_value(s, pos, lineno, depth + 1,
                                         allow_pair=True)
            out.append(value)
            while pos < len(s) and s[pos] in " \t":
                pos += 1
            if pos < len(s) and s[pos] == ",":
                pos += 1
                continue
            if pos < len(s) and s[pos] == "]":
                return out, pos + 1
            self.err(lineno, "unbalanced inline list (must close "
                             "on the same line)")

    def flow_map(self, s, pos, lineno, depth):
        pos += 1
        out = {}
        while True:
            while pos < len(s) and s[pos] in " \t":
                pos += 1
            if pos >= len(s):
                self.err(lineno, "unbalanced inline map (must "
                                 "close on the same line)")
            if s[pos] == "}":
                return out, pos + 1
            if s[pos] == ",":
                self.err(lineno, "empty entry in inline map "
                                 "(',,')")
            if s[pos] in "[{":
                self.err(lineno, "complex keys in inline maps "
                                 "are outside the claim subset")
            quoted_key = s[pos] in "\"'"
            if quoted_key:
                end = _quoted_end_at(s, pos)
                if end is None:
                    self.err(lineno, "unterminated quoted string "
                                     "in inline map")
                key = _decode_yaml_quoted(s[pos:end], self.source,
                                          lineno)
                pos = end
                while pos < len(s) and s[pos] in " \t":
                    pos += 1
                has_value = pos < len(s) and s[pos] == ":" and (
                    pos + 1 >= len(s)
                    or s[pos + 1] in " \t,}]")
            else:
                start = pos
                while pos < len(s) and s[pos] not in ",]}":
                    if s[pos] in "[{":
                        self.err(lineno, "unbalanced inline map")
                    if s[pos] == ":" and (
                            pos + 1 >= len(s)
                            or s[pos + 1] in " \t,]}"):
                        break
                    pos += 1
                key = s[start:pos].strip()
                if not key:
                    self.err(lineno, "empty entry in inline map")
                if key[:1] in "&*!%@`|>":
                    self.plain_scalar(key, lineno)  # raises
                has_value = pos < len(s) and s[pos] == ":"
            if key == "<<" and not quoted_key:
                # Quoted '<<' is a literal key, not a merge key.
                self.err(lineno, "YAML merge keys (<<) and anchors "
                                 "are outside the claim subset")
            if key in out:
                self.err(lineno, f"duplicate key {_short_repr(key)} in "
                                 f"claim YAML")
            self.count_node(lineno)
            if has_value:
                pos += 1
                while pos < len(s) and s[pos] in " \t":
                    pos += 1
                if pos < len(s) and s[pos] in ",]}":
                    value = None
                else:
                    value, pos = self.flow_value(
                        s, pos, lineno, depth + 1)
            else:
                value = None
            out[key] = value
            while pos < len(s) and s[pos] in " \t":
                pos += 1
            if pos < len(s) and s[pos] == ",":
                pos += 1
                continue
            if pos < len(s) and s[pos] == "}":
                return out, pos + 1
            self.err(lineno, "unbalanced inline map (must close "
                             "on the same line)")


_YAML_COMMENT_RE = re.compile(r"(?:^|(?<=[ \t]))#")


def _strip_yaml_comment(token: str) -> str:
    """Cut a trailing ' # comment', respecting quoted spans.

    A quote only opens where a quoted scalar can start (after
    whitespace or flow punctuation), so an apostrophe inside a
    plain word ("it's # note") does not hide the comment."""
    if "#" not in token:
        return token  # C-speed scan; the loop below is per-char
    if '"' not in token and "'" not in token:
        match = _YAML_COMMENT_RE.search(token)
        return token[:match.start()].rstrip() if match else token
    quote = None
    i = 0
    while i < len(token):
        ch = token[i]
        if quote == '"':
            if ch == "\\":
                i += 1
            elif ch == '"':
                quote = None
        elif quote == "'":
            if ch == "'" and token[i + 1:i + 2] == "'":
                i += 1
            elif ch == "'":
                quote = None
        elif ch in "\"'" and (i == 0 or token[i - 1] in " \t[{,:"):
            quote = ch
        elif ch == "#" and (i == 0 or token[i - 1] in " \t"):
            return token[:i].rstrip()
        i += 1
    return token


def _quoted_end(token: str):
    return _quoted_end_at(token, 0)


_YAML_DQ_RE = re.compile(r'"(?:\\.|[^"\\])*"', re.S)
_YAML_SQ_RE = re.compile(r"'(?:''|[^'])*'", re.S)


def _quoted_end_at(token: str, start: int):
    """Index just past a quoted scalar at token[start], or None."""
    pattern = _YAML_DQ_RE if token[start] == '"' else _YAML_SQ_RE
    match = pattern.match(token, start)
    return match.end() if match else None


_YAML_DQ_ESCAPES = {
    "0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t",
    "n": "\n", "v": "\v", "f": "\f", "r": "\r", "e": "\x1b",
    " ": " ", '"': '"', "/": "/", "\\": "\\", "_": "\xa0",
    "N": "\x85", "L": "\u2028", "P": "\u2029",
}


def _decode_yaml_quoted(token: str, source: str, lineno: int):
    end = _quoted_end(token)
    if end is None:
        raise ClaimError(f"{source}:{lineno}: unterminated quoted "
                         f"string {_short_repr(token)}")
    if token[end:].strip():
        raise ClaimError(f"{source}:{lineno}: unexpected text "
                         f"after quoted string: "
                         f"{_short_repr(token[end:].strip())}")
    body = token[1:end - 1]
    if token[0] == "'":
        return body.replace("''", "'")
    if "\\" not in body:
        return body  # no escapes: skip the per-char loop
    out = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        esc = body[i + 1:i + 2]
        if esc in _YAML_DQ_ESCAPES:
            out.append(_YAML_DQ_ESCAPES[esc])
            i += 2
        elif esc in ("x", "u", "U"):
            width = {"x": 2, "u": 4, "U": 8}[esc]
            digits = body[i + 2:i + 2 + width]
            if len(digits) != width or any(
                    c not in "0123456789abcdefABCDEF"
                    for c in digits):
                raise ClaimError(
                    f"{source}:{lineno}: bad \\{esc} escape in "
                    f"quoted string")
            code = int(digits, 16)
            i += 2 + width
            if 0xD800 <= code <= 0xDBFF \
                    and body[i:i + 2] == "\\u":
                low_digits = body[i + 2:i + 6]
                if len(low_digits) == 4 and all(
                        c in "0123456789abcdefABCDEF"
                        for c in low_digits):
                    low = int(low_digits, 16)
                    if 0xDC00 <= low <= 0xDFFF:
                        code = 0x10000 + ((code - 0xD800) << 10) \
                            + (low - 0xDC00)
                        i += 6
            if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                raise ClaimError(
                    f"{source}:{lineno}: invalid unicode escape "
                    f"in quoted string")
            out.append(chr(code))
        else:
            raise ClaimError(f"{source}:{lineno}: bad escape "
                             f"\\{esc} in quoted string")
    return "".join(out)


def _split_key(content: str, flow: bool = False):
    """Split 'key: rest' the YAML way, or return None.

    A plain key ends at the first ': ' (or a trailing ':'); a
    colon glued to the value ('task:hello', 'https://x', '9:16')
    is part of a plain scalar, not a mapping. Quoted keys decode,
    so '"checks":' and 'checks:' are the same key for duplicate
    detection."""
    content = content.strip()
    if not content:
        return None
    if content[0] in "\"'":
        end = _quoted_end(content)
        if end is None:
            return None
        rest = content[end:].lstrip()
        if not rest.startswith(":"):
            return None
        after = rest[1:]
        if after and after[0] not in " \t" \
                and not (flow and after[0] in ",}]"):
            return None
        try:
            key = _decode_yaml_quoted(content[:end], "<yaml>", 0)
        except ClaimError:
            return None
        return key, after.strip()
    if content[0] in "[{*&!|>%@`,]}#":
        return None
    if content == "?" or content.startswith("? "):
        return None
    i = content.find(":")
    while i != -1:
        after = content[i + 1:]
        if after and after[0] not in " \t" \
                and not (flow and after[0] in ",}]"):
            i = content.find(":", i + 1)
            continue
        key = content[:i].strip()
        if not key or " #" in key or "\t#" in key:
            return None
        if flow and any(c in key for c in ",[]{}"):
            return None
        return key, after.strip()
    return None


_BOOL_FIELDS = {
    "file": ("exists",),
    "image": ("not_blank",),
    "video": ("has_audio", "not_static"),
    "video-score": ("captions_burned",),
    "json": ("exists",),
}


def _validate_dimensions(check, where: str, ctype: str) -> None:
    """Contradictory dimension bounds are a claim error, like
    min_bytes > max_bytes: min_width 100 with max_width 50 (or an
    exact width outside its own min/max) cannot pass on any
    evidence, so it is an authoring typo to name at load, not a
    FAIL to debug after a render. Assumes the fields already
    type-checked as positive integers or absent."""
    for axis in ("width", "height"):
        exact = check.get(axis)
        lo = check.get(f"min_{axis}")
        hi = check.get(f"max_{axis}")
        if lo is not None and hi is not None and lo > hi:
            raise ClaimError(
                f"{where}: {ctype} min_{axis} {_short_repr(lo)} > "
                f"max_{axis} {_short_repr(hi)}")
        if exact is not None and lo is not None and exact < lo:
            raise ClaimError(
                f"{where}: {ctype} {axis} {_short_repr(exact)} < "
                f"min_{axis} {_short_repr(lo)}")
        if exact is not None and hi is not None and exact > hi:
            raise ClaimError(
                f"{where}: {ctype} {axis} {_short_repr(exact)} > "
                f"max_{axis} {_short_repr(hi)}")


def _validate_json_value(value, where: str, field_name: str) -> None:
    """Inline json equals/contains/data must be a JSON value.

    A claim file can only spell JSON values, but parse_claim/MCP
    callers can hand in Python objects: a set/bytes/tuple/Decimal/
    arbitrary object, or a dict with non-string keys, loaded as
    "equals", could never equal strict-JSON evidence, and rode
    into claim_hash through json.dumps(default=str) -- a set
    hashed in hash-seed order (a different receipt identity per
    process), an object hashed its memory address, and {1: "a"}
    collided with {"1": "a"}. Reject at the door, like the
    non-finite scan above; spell it as the JSON value meant."""
    stack = [value]
    seen = set()
    while stack:
        item = stack.pop()
        if item is None or isinstance(item, (str, bool, int, float)):
            continue
        if isinstance(item, list):
            if id(item) not in seen:
                seen.add(id(item))
                stack.extend(item)
            continue
        if isinstance(item, dict):
            if id(item) in seen:
                continue
            seen.add(id(item))
            for key, sub in item.items():
                if not isinstance(key, str):
                    raise ClaimError(
                        f"{where}: json {field_name} object keys "
                        f"must be strings (JSON objects have no "
                        f"{type(key).__name__} keys), got a "
                        f"{type(key).__name__} key")
                stack.append(sub)
            continue
        raise ClaimError(
            f"{where}: json {field_name} must be a JSON value "
            f"(string, number, true/false, null, array, or object "
            f"with string keys), got {type(item).__name__}; "
            f"evidence JSON can never equal it")


def _validate_types(check, where: str) -> None:
    """Type-confusion guard: values that silently weaken a check.

    The runners use truthiness/comparisons, so exists: 0 flipped a
    file check's meaning, not_blank: 0 disabled the blank gate
    (only literal false was rejected), sha256: "" skipped the hash,
    expect_status: null matched a data: URL's None status, and NaN
    bounds compare false against everything. Reject those shapes at
    the schema layer; the runners also defend themselves.
    """
    ctype = check.get("type")
    # A present-but-null field is never meaningful proof config
    # (expect_status: null matched a data: URL's None status;
    # contains: null checked nothing). Omit the field instead.
    # json "equals: null" is the one legitimate null.
    for field_name, value in check.items():
        if value is None and field_name != "equals":
            raise ClaimError(f"{where}: '{field_name}' must not be "
                             f"null; omit it instead")
    name = check.get("name")
    if name is not None and (not isinstance(name, str)
                             or _has_line_break(name)):
        raise ClaimError(f"{where}: 'name' must be a single-line "
                         f"string without control characters")
    if isinstance(name, str) and not name.strip():
        # A whitespace-only name is truthy, so no generated label
        # replaced it: the verdict line for that check was blank,
        # hiding which assertion passed.
        raise ClaimError(f"{where}: 'name' must not be empty or "
                         f"whitespace-only; omit it for a generated "
                         f"label")
    if isinstance(name, str) and len(name) > _MAX_NAME_CHARS:
        raise ClaimError(f"{where}: 'name' is {len(name)} "
                         f"characters, over the "
                         f"{_MAX_NAME_CHARS} cap; a name is a "
                         f"verdict label, not a document")
    # Non-finite numbers anywhere, "equals" included: evidence
    # JSON is strict (no NaN/Infinity), so a non-finite equals can
    # never match -- it only made an invalid claim load quietly
    # instead of failing at the door like every other field.
    stack = list(check.items())
    seen_containers = set()
    while stack:
        key, value = stack.pop()
        if isinstance(value, float) and not math.isfinite(value):
            raise ClaimError(f"{where}: '{key}' must be finite, "
                             f"got {_short_repr(value)}")
        if isinstance(value, (dict, list)):
            if id(value) in seen_containers:
                continue
            seen_containers.add(id(value))
        if isinstance(value, dict):
            stack.extend(value.items())
        elif isinstance(value, list):
            stack.extend((key, v) for v in value)
    # A direct numeric bound past float range (min_bytes: 10**400,
    # spellable in JSON/YAML) loaded, then proof_strength's float()
    # conversion crashed lint/check/badge with a bare
    # "int too large to convert to float" naming no file or field.
    # Bounds are measurements a float must represent (the
    # min_fps/aspect_ratio rule, every bound edition); exact-value
    # fields (json equals/data/contains) keep big integers, which
    # serialize and compare exactly.
    for field_name, value in check.items():
        if field_name in ("equals", "data") or (
                ctype == "json" and field_name == "contains"):
            continue
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool) \
                and not _float_convertible(value):
            raise ClaimError(
                f"{where}: '{field_name}' must be a finite number "
                f"a float can represent, got "
                f"{_short_repr(value)}")
    for field_name in _BOOL_FIELDS.get(ctype, ()):
        value = check.get(field_name)
        if value is not None and not isinstance(value, bool):
            raise ClaimError(f"{where}: {ctype} {field_name} must be "
                             f"true/false, got {_short_repr(value)}")
    for field_name in ("path", "before", "after", "cwd",
                       "chromium_path", "baseline"):
        value = check.get(field_name)
        if value is not None and (not isinstance(value, str)
                                  or not value.strip()
                                  or "\x00" in value):
            raise ClaimError(f"{where}: {ctype} {field_name} must be "
                             f"a non-empty path string without NUL "
                             f"bytes, got {_short_repr(value)}")
    if ctype == "file":
        sha = check.get("sha256")
        if sha is not None and not (isinstance(sha, str)
                                    and re.fullmatch(r"[0-9a-fA-F]{64}",
                                                     sha)):
            raise ClaimError(f"{where}: file sha256 must be 64 hex "
                             f"characters, got {_short_repr(sha)}")
        for field_name in ("min_bytes", "max_bytes"):
            value = check.get(field_name)
            if value is not None and (isinstance(value, bool)
                                      or not isinstance(value, int)
                                      or value < 0):
                raise ClaimError(f"{where}: file {field_name} must be "
                                 f"an integer >= 0, got {_short_repr(value)}")
        lo, hi = check.get("min_bytes"), check.get("max_bytes")
        if lo is not None and hi is not None and lo > hi:
            raise ClaimError(f"{where}: file min_bytes {_short_repr(lo)} > "
                             f"max_bytes {_short_repr(hi)}")
        if check.get("exists") is False:
            # Absence proves absence only: exists: false with a
            # sha256 pin / contains / size bound / per-check
            # freshness limit PASSed on a missing file with every
            # other assertion silently dropped (the json
            # exists: false rule, file edition). A claim-level
            # max_age_seconds is composition, not this: it is
            # injected after validation and freshness skips
            # absent evidence.
            combined = [f for f in ("min_bytes", "max_bytes",
                                    "sha256", "contains",
                                    "not_contains",
                                    "max_age_seconds")
                        if f in check]
            if combined:
                raise ClaimError(
                    f"{where}: file exists: false cannot combine "
                    f"with {'/'.join(combined)} (an absent file "
                    f"has no size, hash, content, or age to prove)")
    if ctype == "command":
        command = check.get("command")
        if isinstance(command, list):
            # Only the program name must be non-empty: an empty
            # argument is legitimate argv. NUL anywhere is not —
            # execve strings cannot carry it.
            if not command or not isinstance(command[0], str) \
                    or not command[0] or any(
                        not isinstance(c, str) or "\x00" in c
                        for c in command):
                raise ClaimError(f"{where}: command list must start "
                                 f"with a non-empty program name and "
                                 f"contain only strings without NUL "
                                 f"bytes")
        elif not isinstance(command, str) or not command.strip() \
                or "\x00" in command:
            raise ClaimError(f"{where}: command must be a non-empty "
                             f"string (without NUL bytes) or list of "
                             f"strings")
        env = check.get("env")
        if env is not None and (not isinstance(env, dict) or any(
                not isinstance(k, str) or not k
                # Control/ANSI bytes in a name forge log lines:
                # env names (never values) are recorded in evidence.
                or any(ch in k for ch in "=") or _has_line_break(k)
                or not (v is None or (isinstance(v, str)
                                      and "\x00" not in v))
                for k, v in env.items())):
            raise ClaimError(f"{where}: command env must map variable "
                             f"names (non-empty, no '=' or control "
                             f"characters) to strings, or null to "
                             f"unset the variable")
        expect = check.get("expect_exit")
        if expect is not None and (isinstance(expect, bool)
                                   or not isinstance(expect, int)
                                   or not -64 <= expect <= 255):
            # 256 wraps to 0 at the OS level; no signal death
            # is past -64. An impossible expectation is a
            # claim error, discovered before anything runs.
            raise ClaimError(
                f"{where}: command expect_exit must be an "
                f"integer from -64 to 255, got "
                f"{_short_repr(expect)}")
    if ctype in ("image", "video"):
        for field_name in ("width", "height", "min_width",
                           "min_height", "max_width", "max_height"):
            value = check.get(field_name)
            if value is not None and (isinstance(value, bool)
                                      or not isinstance(value, int)
                                      or value <= 0):
                raise ClaimError(f"{where}: {ctype} {field_name} "
                                 f"must be a positive integer, "
                                 f"got {_short_repr(value)}")
        _validate_dimensions(check, where, ctype)
    if ctype in ("video", "audio"):
        for field_name in ("min_duration", "max_duration"):
            value = check.get(field_name)
            if value is not None and (isinstance(value, bool)
                                      or not isinstance(value,
                                                        (int, float))
                                      or value < 0):
                raise ClaimError(f"{where}: {ctype} {field_name} "
                                 f"must be a number >= 0, "
                                 f"got {_short_repr(value)}")
        lo, hi = check.get("min_duration"), check.get("max_duration")
        if lo is not None and hi is not None and lo > hi:
            raise ClaimError(f"{where}: {ctype} min_duration {_short_repr(lo)} > "
                             f"max_duration {_short_repr(hi)}")
    if ctype == "video":
        frame_at = check.get("frame_at")
        if frame_at is not None and (isinstance(frame_at, bool)
                                     or not isinstance(frame_at,
                                                       (int, float))
                                     or frame_at < 0):
            raise ClaimError(f"{where}: video frame_at must be a "
                             f"number >= 0, got {_short_repr(frame_at)}")
        if frame_at is not None \
                and check.get("max_duration") is not None \
                and frame_at > check["max_duration"]:
            # The claimed duration ceiling ends before the frame
            # being extracted: no video can satisfy both.
            raise ClaimError(
                f"{where}: video frame_at {_short_repr(frame_at)} > "
                f"max_duration {_short_repr(check['max_duration'])}")
        for field_name in ("min_fps", "max_fps"):
            value = check.get(field_name)
            if value is not None and (isinstance(value, bool)
                                      or not isinstance(value,
                                                        (int, float))
                                      or value <= 0
                                      or not _float_convertible(value)):
                raise ClaimError(f"{where}: video {field_name} must "
                                 f"be a number > 0, got {_short_repr(value)}")
        lo, hi = check.get("min_fps"), check.get("max_fps")
        if lo is not None and hi is not None and lo > hi:
            raise ClaimError(f"{where}: video min_fps {_short_repr(lo)} > "
                             f"max_fps {_short_repr(hi)}")
        aspect = check.get("aspect_ratio")
        if aspect is not None:
            ok = False
            if isinstance(aspect, str):
                # ASCII digits and the explicit Python-whitespace
                # class, matching claim.schema.json exactly:
                # \d also matched Arabic-Indic digits (float()
                # parses them) and ECMA \s/\d in the schema
                # pattern meant something else again, so schema
                # and runtime disagreed on those spellings.
                match = re.fullmatch(
                    r"([0-9]+(?:\.[0-9]+)?)"
                    r"[\t\n\x0b\x0c\r \x1c-\x1f\x85\xa0\u1680"
                    r"\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]*:"
                    r"[\t\n\x0b\x0c\r \x1c-\x1f\x85\xa0\u1680"
                    r"\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]*"
                    r"([0-9]+(?:\.[0-9]+)?)", aspect)
                # A 400-digit component floats to inf, and the
                # runner's float(num)/float(den) then compares
                # against inf/nan instead of a real ratio.
                ok = bool(match) and all(
                    math.isfinite(float(g)) and float(g) > 0
                    for g in match.groups()) and math.isfinite(
                        float(match.group(1))
                        / float(match.group(2)))
            elif isinstance(aspect, (int, float)) \
                    and not isinstance(aspect, bool):
                ok = aspect > 0 and _float_convertible(aspect)
            if not ok:
                raise ClaimError(
                    f"{where}: video aspect_ratio must be \"W:H\" "
                    f"(e.g. \"9:16\") or a positive width/height "
                    f"number, got {_short_repr(aspect)}")
            # Aspect against the dimension bounds: width 100 +
            # height 100 + aspect 9:16 (or min_width 1000 +
            # max_height 100 + 9:16) cannot pass on any video,
            # but only failed after a probe -- the dimension-pair
            # rule, ratio edition. The runner allows 1% slack, so
            # reject only when the whole ratio range the bounds
            # permit misses that interval. Fractions keep huge
            # integer bounds exact (int/int division overflows).
            from fractions import Fraction
            want = Fraction(
                float(aspect.split(":")[0]) / float(aspect.split(":")[1])
                if isinstance(aspect, str) else float(aspect))
            w_lo = check.get("width") or check.get("min_width") or 1
            w_hi = check.get("width") or check.get("max_width")
            h_lo = check.get("height") or check.get("min_height") or 1
            h_hi = check.get("height") or check.get("max_height")
            ratio_lo = Fraction(w_lo, h_hi) if h_hi else Fraction(0)
            ratio_hi = Fraction(w_hi, h_lo) if w_hi else None
            if ratio_lo > want * Fraction(101, 100) or (
                    ratio_hi is not None
                    and ratio_hi < want * Fraction(99, 100)):
                raise ClaimError(
                    f"{where}: video aspect_ratio "
                    f"{_short_repr(aspect)} contradicts the "
                    f"width/height bounds (no dimensions inside "
                    f"them have that ratio, even with the "
                    f"runner's 1% tolerance)")
        for field_name in ("video_codec", "audio_codec"):
            value = check.get(field_name)
            if value is None:
                continue
            names = [value] if isinstance(value, str) else value
            if not isinstance(names, list) or not names or any(
                    not isinstance(n, str)
                    or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", n)
                    for n in names):
                raise ClaimError(
                    f"{where}: video {field_name} must be a codec "
                    f"name or non-empty list of codec names "
                    f"(e.g. \"h264\" or [\"h264\", \"hevc\"]), "
                    f"got {_short_repr(value)}")
        if check.get("has_audio") is False \
                and check.get("audio_codec") is not None:
            # audio_codec fails when there is no audio stream and
            # has_audio: false fails when there is one: no video
            # satisfies both (the git clean: false pair, video
            # edition). Named at load, not after a probe.
            raise ClaimError(
                f"{where}: video has_audio: false contradicts "
                f"audio_codec (a codec claim needs an audio "
                f"stream to judge); drop one of them")
    if ctype == "text" and check.get("text") is not None \
            and not isinstance(check["text"], str):
        raise ClaimError(f"{where}: text text must be a string")
    if ctype in ("text", "document"):
        value = check.get("min_length")
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value < 0):
            raise ClaimError(f"{where}: {ctype} min_length must be "
                             f"an integer >= 0, got {_short_repr(value)}")
        regex = check.get("regex")
        if regex is not None and not isinstance(regex, str):
            raise ClaimError(f"{where}: {ctype} regex must be a string")
        from .checks import _completeness_error
        comp_error = _completeness_error(check)
        if comp_error:
            raise ClaimError(f"{where}: {ctype} {comp_error}")
    if ctype == "json" and check.get("key") is not None \
            and not isinstance(check["key"], str):
        raise ClaimError(f"{where}: json key must be a string")
    if ctype == "json":
        for field_name in ("equals", "data"):
            if field_name in check:
                _validate_json_value(check[field_name], where,
                                     field_name)
        if "contains" in check:
            needles = check["contains"]
            for needle in (needles if isinstance(needles, list)
                           else [needles]):
                _validate_json_value(needle, where, "contains")
    if ctype == "json" and "exists" in check \
            and check.get("key") is None:
        # exists is about a key; without one it asserted nothing
        # and any valid JSON passed (exists: false included).
        raise ClaimError(f"{where}: json exists requires key")
    if ctype == "json" and check.get("exists") is False and (
            "equals" in check or "contains" in check):
        raise ClaimError(
            f"{where}: json exists: false cannot combine with "
            f"equals/contains (an absent value cannot equal or "
            f"contain anything)")
    if ctype == "git":
        ref = check.get("contains_commit")
        if ref is not None and (not isinstance(ref, str)
                                or ref.startswith("-")
                                or any(ch.isspace() or ord(ch) < 32
                                       for ch in ref)):
            raise ClaimError(f"{where}: git contains_commit must be "
                             f"a ref/sha without leading '-' or "
                             f"whitespace, got {_short_repr(ref)}")
    if ctype == "url":
        url = check.get("url")
        if not isinstance(url, str) or not re.match(
                r"https?://", url, re.IGNORECASE):
            # data:/file:/ftp: URLs are not web proof: data: lets the
            # claimant embed the needle in the "response", file:
            # reads local files into the evidence bundle.
            raise ClaimError(f"{where}: url must start with http:// "
                             f"or https://, got "
                             f"{_short_repr(_masked_url_text(url))}")
        _validate_web_url(url, where)
        status = check.get("expect_status")
        if status is not None and not (
                (isinstance(status, int)
                 and not isinstance(status, bool)
                 and 100 <= status <= 599)
                or (isinstance(status, str)
                    and re.fullmatch(r"[1-5][xX][xX]", status))
                or (isinstance(status, list) and status
                    and all(isinstance(item, int)
                            and not isinstance(item, bool)
                            and 100 <= item <= 599
                            for item in status)
                    and len(set(status)) == len(status))):
            raise ClaimError(
                f"{where}: url expect_status must be an integer "
                f"100-599, a status class like '2xx', or a "
                f"non-empty list of distinct integers 100-599, "
                f"got {_short_repr(status)}")
        # Header assertions share the runner's validation so a
        # claim and a direct call judge the same shapes.
        from .checks import (_header_assertion_error,
                             _headers_from_env_error,
                             _json_assertion_error,
                             _request_header_error)
        header_error = _header_assertion_error(check)
        if header_error:
            raise ClaimError(
                f"{where}: {_bounded_message(header_error)}")
        json_error = _json_assertion_error(check)
        if json_error:
            raise ClaimError(
                f"{where}: {_bounded_message(json_error)}")
        for entry in check.get("json_assertions") or []:
            for field_name in ("equals", "contains"):
                if field_name in entry:
                    _validate_json_value(
                        entry[field_name], where,
                        f"json_assertions {field_name}")
        env_error = _headers_from_env_error(check)
        if env_error:
            raise ClaimError(
                f"{where}: {_bounded_message(env_error)}")
        method = check.get("method")
        if method is not None and not (isinstance(method, str)
                                       and re.fullmatch(
                                           r"[A-Za-z][A-Za-z0-9-]*",
                                           method)):
            raise ClaimError(f"{where}: url method must be a plain "
                             f"HTTP verb, got {_short_repr(method)}")
        headers = check.get("headers")
        if headers is not None:
            if not isinstance(headers, dict) or any(
                    not isinstance(k, str) or not isinstance(v, str)
                    for k, v in headers.items()):
                raise ClaimError(f"{where}: url headers must map "
                                 f"strings to strings")
            seen = set()
            for key, value in headers.items():
                # Shared with the runner: malformed names/values
                # sent verbatim, control bytes, values past
                # latin-1, claim framing headers (Content-Length
                # framed a body never sent, Connection was
                # silently overwritten), malformed Host.
                request_header_error = _request_header_error(
                    key, value)
                if request_header_error:
                    raise ClaimError(
                        f"{where}: "
                        f"{_bounded_message(request_header_error)}")
                if key.lower() in seen:
                    raise ClaimError(
                        f"{where}: url headers repeat {_short_repr(key)} "
                        f"(case-insensitive); keep one value")
                seen.add(key.lower())

def _validate_web_url(url, where: str, field: str = "url") -> None:
    """An http(s) URL must have a host, a valid port, and no
    whitespace/control characters: "http://", "http://exa mple/"
    and a raw newline in the path used to pass validation and die
    later as an opaque request failure."""
    shown = _masked_url_text(url)
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
        raise ClaimError(
            f"{where}: {field} must not contain whitespace or "
            f"control characters, got {_short_repr(shown)}")
    if "\\" in url:
        # Browsers treat backslash as a separator in http(s) URLs,
        # urllib as a path character: same claim, different origin.
        raise ClaimError(
            f"{where}: {field} must not contain backslashes, "
            f"got {_short_repr(shown)}")
    try:
        parts = urllib.parse.urlparse(url)
        port = parts.port
    except ValueError:
        raise ClaimError(
            f"{where}: {field} has an invalid port, got {_short_repr(shown)}")
    if not parts.hostname:
        raise ClaimError(
            f"{where}: {field} must name a host, got {_short_repr(shown)}")
    if port == 0:
        raise ClaimError(
            f"{where}: {field} port 0 is not connectable, "
            f"got {_short_repr(shown)}")


def _validate_needle_contradictions(check, where: str) -> None:
    """contains + not_contains over the same haystack must not
    contradict: contains "longer needle" with not_contains
    "needle" (or an NFC/NFD, homoglyph, or tab/space respelling
    of it) loaded and could only FAIL after the evidence was
    fetched -- the archive required-and-forbidden rule, text
    edition. Judging uses the runner's own forbidden fold, so a
    pair is rejected only when every haystack passing contains
    necessarily trips not_contains; case still differs
    (contains "SECRET", not_contains "secret" is satisfiable).
    Archive member patterns keep their own judging in
    _validate_archive; command streams judge separately."""
    ctype = check.get("type")
    if ctype == "command":
        pairs = (("stdout_contains", "stdout_not_contains"),
                 ("stderr_contains", "stderr_not_contains"))
    elif ctype in ("file", "text", "url", "document", "json"):
        pairs = (("contains", "not_contains"),)
    else:
        return
    for pos_field, neg_field in pairs:
        if neg_field not in check:
            continue
        positive = check.get(pos_field)
        positive = positive if isinstance(positive, list) \
            else [positive] if positive is not None else []
        # json contains may probe non-string membership; only a
        # string needle (or a string equals, whose value the
        # parsed not_contains view necessarily sees) contradicts
        # a forbidden text needle.
        positive = [(pos_field, needle) for needle in positive
                    if isinstance(needle, str)]
        if ctype == "json" and isinstance(check.get("equals"), str):
            positive.append(("equals", check["equals"]))
        negative = check[neg_field]
        negative = negative if isinstance(negative, list) \
            else [negative]
        negative = [needle for needle in negative
                    if isinstance(needle, str)]
        if not positive or not negative:
            continue
        from .checks import _forbidden_norms
        folded_pos = [(field_name, needle, _forbidden_norms(needle))
                      for field_name, needle in positive]
        folded_neg = [(needle, _forbidden_norms(needle))
                      for needle in negative]
        # Pairwise substring judging is quadratic in needle
        # counts; past the budget only exact folded equality is
        # judged (set lookup), so validation itself cannot
        # become the denial of service the needle caps prevent.
        substring_ok = len(folded_pos) * len(folded_neg) <= 100_000
        neg_variants = {variant for _, variants in folded_neg
                        for variant in variants if variant}
        for field_name, needle, variants in folded_pos:
            # Contains passes when ANY reading (visual/logical
            # bidi) is present, so the pair is impossible only
            # when EVERY reading trips the forbidden gate.
            readings = [variant for variant in variants if variant]
            if readings and all(
                    variant in neg_variants or (
                        substring_ok and any(
                            neg_variant and neg_variant in variant
                            for _, neg_variants_tuple in folded_neg
                            for neg_variant in neg_variants_tuple))
                    for variant in readings):
                raise ClaimError(
                    f"{where}: {ctype} {field_name} needle "
                    f"{_short_repr(needle)} contradicts "
                    f"{neg_field} (the forbidden text is "
                    f"inside the required text under the "
                    f"search normalization, so no evidence "
                    f"can pass both); drop one of them")


def _validate_not_trivial(check, where: str) -> None:
    """Adversarial guard: a check that cannot fail is not proof.

    Rejects empty/whitespace needles (always contained), regexes that
    match the empty string (match everything), inline text/json data
    (the claimant supplying both evidence and expectation), and
    weakening the blank-image gate below its default.
    """
    ctype = check.get("type")
    for field_name in ("contains", "not_contains", "stdout_contains",
                       "stderr_contains", "stdout_not_contains",
                       "stderr_not_contains"):
        if field_name not in check:
            continue
        needles = check[field_name]
        needles = needles if isinstance(needles, list) else [needles]
        if not needles:
            raise ClaimError(f"{where}: {field_name} must not be empty")
        if len(needles) > _MAX_NEEDLES:
            raise ClaimError(
                f"{where}: {field_name} lists {len(needles)} "
                f"needles, over the {_MAX_NEEDLES} cap; split the "
                f"assertion across checks")
        for needle in needles:
            if needle is None:
                raise ClaimError(
                    f"{where}: {field_name} needle must not be null "
                    f"(a null needle silently checks nothing)")
            # json contains may legitimately probe list/dict
            # membership with non-strings; every other needle is a
            # text search and must be a real string ("contains: yes"
            # in YAML is boolean True, which searched for "True").
            # json not_contains is a raw-text search, so it is a
            # string needle like the rest.
            if not (ctype == "json" and field_name == "contains") \
                    and not isinstance(needle, str):
                raise ClaimError(
                    f"{where}: {field_name} needle {_short_repr(needle)} must be "
                    f"a string")
            if isinstance(needle, str) and not needle.strip():
                raise ClaimError(
                    f"{where}: {field_name} needle {_short_repr(needle)} is trivial "
                    f"(empty text is contained in everything)")
            if isinstance(needle, str) \
                    and not (ctype == "json"
                             and field_name == "contains") \
                    and not any(
                        not ch.isspace()
                        and unicodedata.category(ch)
                        not in ("Cf", "Mn", "Me", "Mc", "Cc")
                        for ch in _ANSI_SEQ_RE.sub("", needle)):
                # A needle of zero-width/format characters or
                # ANSI escape sequences only: search
                # normalization strips them, leaving the empty
                # needle that is contained in everything.
                # (json contains is exempt: it may probe an exact
                # object key / list member, where the invisible
                # spelling is the value under test.)
                raise ClaimError(
                    f"{where}: {field_name} needle {_short_repr(needle)} has "
                    f"no visible characters; it proves nothing")
    _validate_needle_contradictions(check, where)
    if ctype == "text" and not check.get("path"):
        raise ClaimError(
            f"{where}: inline 'text' is not evidence; point the "
            f"check at a file with 'path'")
    if ctype in ("text", "document"):
        # document regex had NO trivial guard: regex: ".*" on a PDF
        # passed validation and proved nothing.
        pattern = check.get("regex")
        if pattern is not None:
            if len(str(pattern)) > 65536:
                raise ClaimError(
                    f"{where}: regex pattern is {len(str(pattern))} "
                    f"characters, over the 65536-character limit")
            try:
                compiled = re.compile(str(pattern))
            except re.error as exc:
                raise ClaimError(f"{where}: invalid regex: {exc}")
            # Probes are mutually dissimilar realistic texts, all
            # >= 2 chars: the old set included "x", so "..", "\w\w",
            # "[\s\S]{2}" and "(?![x]$)[\s\S]" — patterns matching
            # essentially any real deliverable — slipped through by
            # failing the one-character probe.
            probes = ("hello world", "12345",
                      "Report Q4: revenue up 12%",
                      "the quick brown fox", "ab", "42")
            if all(compiled.search(p) is not None for p in probes) \
                    or compiled.search("") is not None:
                raise ClaimError(
                    f"{where}: regex {_short_repr(pattern)} matches "
                    f"(almost) any text, so it proves nothing")
    if ctype == "json" and not check.get("path"):
        raise ClaimError(
            f"{where}: inline 'data' is not evidence; point the check "
            f"at a file with 'path'")
    if ctype in ("image", "screenshot"):
        if check.get("not_blank") is False:
            raise ClaimError(
                f"{where}: not_blank: false disables the blank-image "
                f"gate; blank evidence cannot pass")
        min_stdev = check.get("min_stdev")
        if min_stdev is not None and (isinstance(min_stdev, bool)
                                      or not isinstance(min_stdev,
                                                        (int, float))
                                      or not _is_finite_number(min_stdev)
                                      or min_stdev < 2.0):
            # min_stdev: true used to slip past (bool excluded from
            # the < 2.0 test) and then gate at stdev < True == 1.0.
            raise ClaimError(
                f"{where}: min_stdev {_short_repr(min_stdev)} must be a number "
                f">= 2.0 (the blank-image gate default)")
        for _bool_field in ("no_edge_clipping",
                            "no_label_collisions",
                            "no_subtitle_intrusion"):
            if check.get(_bool_field) is not None \
                    and check.get(_bool_field) is not True:
                raise ClaimError(
                    f"{where}: {_bool_field} must be true when "
                    "present; false asserts nothing, omit it")
        for field_name, lo, hi, integer in (
                ("safe_margin_px", 1, 100000, True),
                ("min_contrast_ratio", 1.5, 21.0, False),
                ("min_color_diversity", 1.1, 4096.0, False),
                ("max_blank_region_ratio", 0.0, 0.99, False),
                ("max_empty_band_ratio", 0.0, 0.95, False),
                ("max_empty_top_ratio", 0.0, 0.95, False),
                ("max_empty_bottom_ratio", 0.0, 0.95, False),
                ("max_empty_left_ratio", 0.0, 0.95, False),
                ("max_empty_right_ratio", 0.0, 0.95, False),
                ("max_interior_empty_region_ratio", 0.0, 0.95, False),
                *((field_name, lo, hi, integer)
                  for field_name, _metric, lo, hi, integer, _label
                  in AESTHETIC_BOUNDS)):
            value = check.get(field_name)
            if value is None:
                continue
            bad_type = isinstance(value, bool) or not isinstance(
                value, int if integer else (int, float))
            if bad_type or not _is_finite_number(value) \
                    or not lo <= value <= hi:
                kind = "an integer" if integer else "a number"
                raise ClaimError(
                    f"{where}: {field_name} {_short_repr(value)} "
                    f"must be {kind} between {lo} and {hi}")


def _validate_command(check, where: str) -> None:
    # Test-count bounds: min_tests_passed 0 would be trivial (a suite
    # that ran nothing passes), so the floor is 1.
    for field_name, floor in (("min_tests_passed", 1),
                              ("max_tests_skipped", 0)):
        value = check.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value < floor):
            raise ClaimError(
                f"{where}: command {field_name} must be an integer "
                f">= {floor}, got {_short_repr(value)}")
    expect_runner = check.get("expect_runner")
    if expect_runner is not None:
        if check.get("min_tests_passed") is None \
                and check.get("max_tests_skipped") is None:
            raise ClaimError(
                f"{where}: command expect_runner is only meaningful "
                f"with min_tests_passed/max_tests_skipped; add a "
                f"test-count bound or drop expect_runner")
        if expect_runner not in EXPECT_RUNNERS:
            raise ClaimError(
                f"{where}: command expect_runner must be a runner "
                f"name ({', '.join(EXPECT_RUNNERS)}) or \"custom\", "
                f"got {_short_repr(expect_runner)}")


_UI_SCREENSHOT_FIELDS = ("viewports", "require_text",
                         "no_console_errors",
                         "no_horizontal_overflow",
                         "no_clipped_elements", "no_overlap")


def _validate_screenshot_ui(check, where: str) -> None:
    """UI-probe fields: url-only, bounded, non-trivial shapes."""
    viewports = check.get("viewports")
    if viewports is not None:
        if not isinstance(viewports, list) \
                or not 1 <= len(viewports) <= 4:
            raise ClaimError(
                f"{where}: screenshot viewports must be a list of "
                f"1-4 {{name, width, height}} objects")
        names = set()
        for entry in viewports:
            if not isinstance(entry, dict) \
                    or set(entry) - {"name", "width", "height",
                                     "baseline"} \
                    or not {"name", "width", "height"} <= set(entry):
                raise ClaimError(
                    f"{where}: screenshot viewports entries must be "
                    f"{{name, width, height, baseline?}}, got "
                    f"{_short_repr(entry)}")
            name = entry["name"]
            if not isinstance(name, str) \
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name):
                raise ClaimError(
                    f"{where}: screenshot viewport name must be "
                    f"1-32 letters/digits/-/_ , got "
                    f"{_short_repr(name)}")
            if name in names:
                raise ClaimError(
                    f"{where}: screenshot viewport name {name!r} "
                    f"is duplicated")
            names.add(name)
            for axis in ("width", "height"):
                value = entry[axis]
                if isinstance(value, bool) \
                        or not isinstance(value, int) \
                        or not 1 <= value <= 16_384:
                    raise ClaimError(
                        f"{where}: screenshot viewport {name!r} "
                        f"{axis} must be an integer 1-16384, got "
                        f"{_short_repr(value)}")
            if entry["width"] * entry["height"] > 100_000_000:
                raise ClaimError(
                    f"{where}: screenshot viewport {name!r} is over "
                    f"the 100 megapixel capture limit")
            if entry.get("baseline") is not None \
                    and (not isinstance(entry["baseline"], str)
                         or not entry["baseline"].strip()):
                raise ClaimError(
                    f"{where}: screenshot viewport {name!r} "
                    f"baseline must be a path string")
        first = viewports[0]
        for field_name, axis in (("viewport_width", "width"),
                                 ("viewport_height", "height")):
            if check.get(field_name) is not None \
                    and check[field_name] != first[axis]:
                raise ClaimError(
                    f"{where}: screenshot {field_name} "
                    f"{check[field_name]} contradicts the first "
                    f"viewports entry ({first['name']!r} "
                    f"{first['width']}x{first['height']}); the first "
                    f"viewport is the primary capture")
    require_text = check.get("require_text")
    if require_text is not None:
        if not isinstance(require_text, list) \
                or not 1 <= len(require_text) <= 20 \
                or any(not isinstance(t, str) or not t.strip()
                       or len(t) > 500 for t in require_text):
            raise ClaimError(
                f"{where}: screenshot require_text must be a list "
                f"of 1-20 non-blank strings (max 500 chars each) "
                f"that must visibly render in the page")
        if len({" ".join(t.split()) for t in require_text}) \
                != len(require_text):
            raise ClaimError(
                f"{where}: screenshot require_text has duplicates")
    for field_name in ("no_console_errors",
                       "no_horizontal_overflow",
                       "no_clipped_elements", "no_overlap"):
        if check.get(field_name) is not None \
                and check[field_name] is not True:
            raise ClaimError(
                f"{where}: screenshot {field_name} must be true "
                f"when present (false asserts nothing; omit it)")


def _validate_screenshot(check, where: str) -> None:
    if "contains_text" in check:
        raise ClaimError(
            f"{where}: screenshot check has no contains_text (no OCR); "
            f"for a url capture use require_text (rendered DOM text, "
            f"still not OCR), else prove wording with a url/text check")
    for field_name in ("path", "url", "chromium_path"):
        value = check.get(field_name)
        if value is not None and not isinstance(value, str):
            raise ClaimError(f"{where}: screenshot {field_name} must be a string")
    url = check.get("url")
    if "url" in check and (not isinstance(url, str)
                           or not url.strip()):
        # url: "" beside a path used to be silently ignored, so a
        # capture claim quietly became an existing-file check.
        raise ClaimError(
            f"{where}: screenshot url must be a non-empty string; "
            f"omit it to check an existing file")
    if url:
        if re.match(r"https?://", url, re.IGNORECASE):
            _validate_web_url(url, where, "screenshot url")
        elif re.match(r"file:", url, re.IGNORECASE):
            # file:page.html (relative) is a real form: included
            # suites rebase it onto the suite dir, and the check
            # resolves it against the claim dir. file://host/ is
            # not local and is rejected.
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
                raise ClaimError(
                    f"{where}: screenshot url must not contain "
                    f"control characters, got "
                    f"{_short_repr(_masked_url_text(url))}")
            host = urllib.parse.urlparse(url).netloc
            if host.lower() not in ("", "localhost"):
                raise ClaimError(
                    f"{where}: screenshot file url host {_short_repr(host)} "
                    f"is not local; use file:///path")
        else:
            # "http:evil" has a scheme but no authority: the probe
            # skipped it and Chromium resolved it against something
            # other than the claimed page.
            raise ClaimError(
                f"{where}: screenshot url must start with http://, "
                f"https://, or file:, got "
                f"{_short_repr(_masked_url_text(url))}")
        capture_path = check.get("path")
        if isinstance(capture_path, str) and capture_path \
                and not capture_path.lower().endswith(".png"):
            # url+path is a capture destination and Chromium writes
            # PNG: path: claim.json overwrote the claim itself with
            # PNG bytes and PASSed (the runtime guard only refused
            # known image extensions like .jpg). A file screenshot
            # (path without url) may be any image format.
            raise ClaimError(
                f"{where}: screenshot capture path {_short_repr(capture_path)} "
                f"is not a .png name; headless Chromium writes PNG "
                f"— capture to a .png path")
    for field_name in ("width", "height", "min_width", "min_height",
                       "max_width", "max_height", "viewport_width",
                       "viewport_height", "wait_ms"):
        value = check.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value <= 0):
            raise ClaimError(
                f"{where}: screenshot {field_name} must be a positive "
                f"integer, got {_short_repr(value)}")
        cap = {"viewport_width": 16_384, "viewport_height": 16_384,
               "wait_ms": 600_000}.get(field_name)
        if cap is not None and value is not None and value > cap:
            raise ClaimError(
                f"{where}: screenshot {field_name} {_short_repr(value)} is over "
                f"the {cap} limit")
    _validate_dimensions(check, where, "screenshot")
    _validate_screenshot_ui(check, where)
    _viewports = check.get("viewports") or []
    viewport_w = _viewports[0]["width"] if _viewports else \
        check.get("viewport_width", 1280)
    viewport_h = _viewports[0]["height"] if _viewports else \
        check.get("viewport_height", 800)
    if isinstance(viewport_w, int) and isinstance(viewport_h, int) \
            and viewport_w * viewport_h > 100_000_000:
        # 16384x16384 passes each side's cap but is 268 megapixels:
        # a capture the image verdict refuses to decode, after
        # Chromium spent ~1GB making it. Fail at claim time.
        raise ClaimError(
            f"{where}: screenshot viewport {_short_repr(viewport_w)}x{_short_repr(viewport_h)} "
            f"is over the 100 megapixel capture limit; shrink the "
            f"viewport")
    if url:
        # A capture is exactly the viewport (default 1280x800):
        # width 390 beside viewport_width 1280 -- or with no
        # viewport at all -- cannot pass on any capture, but
        # only failed after Chromium ran. Name the fix at load,
        # like the other contradictory bounds. (An existing-file
        # screenshot has no viewport and keeps free bounds.)
        for axis, viewport in (("width", viewport_w),
                               ("height", viewport_h)):
            exact = check.get(axis)
            lo = check.get(f"min_{axis}")
            hi = check.get(f"max_{axis}")
            bad = (exact is not None and exact != viewport) \
                or (lo is not None and lo > viewport) \
                or (hi is not None and hi < viewport)
            if bad:
                raise ClaimError(
                    f"{where}: screenshot {axis} bounds "
                    f"contradict the capture viewport "
                    f"({viewport_w}x{viewport_h}"
                    f"{'' if 'viewport_width' in check or 'viewport_height' in check else ', the default'}): "
                    f"a capture is exactly viewport-sized, so "
                    f"set viewport_{axis} to the claimed size "
                    f"or drop the {axis} bound")
    timeout = check.get("timeout")
    if timeout is not None and (isinstance(timeout, bool)
                                or not isinstance(timeout, (int, float))
                                or timeout <= 0):
        raise ClaimError(f"{where}: screenshot timeout must be positive, "
                         f"got {_short_repr(timeout)}")
    if check.get("not_blank") is not None \
            and not isinstance(check["not_blank"], bool):
        raise ClaimError(f"{where}: screenshot not_blank must be true/false")
    min_stdev = check.get("min_stdev")
    if min_stdev is not None and (isinstance(min_stdev, bool)
                                  or not isinstance(min_stdev, (int, float))
                                  or min_stdev < 0):
        raise ClaimError(f"{where}: screenshot min_stdev must be >= 0")
    expect = check.get("expect_status")
    if expect is not None and (isinstance(expect, bool)
                               or not isinstance(expect, int)
                               or not 100 <= expect <= 599):
        raise ClaimError(
            f"{where}: screenshot expect_status must be an integer "
            f"100-599, got {_short_repr(expect)}")
    if expect is not None and not check.get("url"):
        raise ClaimError(
            f"{where}: screenshot expect_status needs a url to probe")
    if expect is not None and url and re.match(r"file:", url,
                                               re.IGNORECASE):
        raise ClaimError(
            f"{where}: screenshot expect_status cannot be verified "
            f"for a file: url (no HTTP status to probe)")
    baseline = check.get("baseline")
    if baseline is not None and not isinstance(baseline, str):
        raise ClaimError(f"{where}: screenshot baseline must be a path string")
    max_diff = check.get("max_mean_diff")
    if max_diff is not None and (isinstance(max_diff, bool)
                                 or not isinstance(max_diff, (int, float))
                                 or not 0 <= max_diff <= 255):
        raise ClaimError(
            f"{where}: screenshot max_mean_diff must be 0-255, "
            f"got {_short_repr(max_diff)}")
    if max_diff is not None and not baseline and not any(
            isinstance(v, dict) and v.get("baseline")
            for v in check.get("viewports") or []):
        raise ClaimError(
            f"{where}: screenshot max_mean_diff needs a baseline image")
    if max_diff is not None and max_diff >= 255:
        raise ClaimError(
            f"{where}: screenshot max_mean_diff 255 passes any "
            f"page against the baseline; set a real regression "
            f"bound")
    max_changed = check.get("max_changed_fraction")
    if max_changed is not None and (isinstance(max_changed, bool)
                                    or not isinstance(max_changed,
                                                      (int, float))
                                    or not _is_finite_number(max_changed)
                                    or not 0 <= max_changed <= 1):
        raise ClaimError(
            f"{where}: screenshot max_changed_fraction must be "
            f"0-1, got {_short_repr(max_changed)}")
    if max_changed is not None and not baseline and not any(
            isinstance(v, dict) and v.get("baseline")
            for v in check.get("viewports") or []):
        raise ClaimError(
            f"{where}: screenshot max_changed_fraction needs a "
            f"baseline image")
    if max_changed is not None and max_changed >= 1:
        raise ClaimError(
            f"{where}: screenshot max_changed_fraction 1 bounds "
            f"nothing (every pixel may change); set a real "
            f"regression bound")
    if not url:
        # Capture-only fields on an existing-file screenshot were
        # silently ignored: a 390px mobile-viewport claim passed
        # on a 1280px desktop file.
        for field_name in ("viewport_width", "viewport_height",
                           "wait_ms", "timeout", "chromium_path",
                           *_UI_SCREENSHOT_FIELDS):
            if check.get(field_name) is not None:
                raise ClaimError(
                    f"{where}: screenshot {field_name} needs a url "
                    f"to capture; on an existing file it asserts "
                    f"nothing (use width/height to pin a file "
                    f"screenshot's size)")


def _validate_git(check, where: str) -> None:
    if not isinstance(check.get("path"), str) or not check["path"]:
        raise ClaimError(f"{where}: git path must be a non-empty string")
    if check.get("clean") is not None \
            and not isinstance(check["clean"], bool):
        raise ClaimError(f"{where}: git clean must be true/false, "
                         f"got {_short_repr(check['clean'])}")
    for field_name in ("branch", "contains_commit"):
        value = check.get(field_name)
        if value is not None and (not isinstance(value, str) or not value
                                  or any(ch.isspace() or ord(ch) < 32
                                         or ord(ch) == 127
                                         for ch in value)):
            raise ClaimError(f"{where}: git {field_name} must be a "
                             f"non-empty string without whitespace, "
                             f"got {_short_repr(value)}")
    branch = check.get("branch")
    if isinstance(branch, str) and branch and (
            branch.startswith(("-", "/", "."))
            or branch.endswith(("/", "."))
            or branch == "@" or "@{" in branch or ".." in branch
            or "//" in branch
            or any(ch in branch for ch in "~^:?*[\\")
            or any(part.startswith(".") or part.endswith(".lock")
                   for part in branch.split("/"))):
        # A name git check-ref-format forbids can never be the
        # current branch: branch: "-x"/"a..b"/"feat~1" loaded and
        # only FAILed after probing the repo, while the other
        # impossible pairs are named at load. (A branch literally
        # named "refs/heads/main" stays legal: evidence strips
        # one prefix, so that name is satisfiable.)
        raise ClaimError(
            f"{where}: git branch {_short_repr(branch)} is not a "
            f"valid branch name (git forbids leading '-', '..', "
            f"'@{{', '~^:?*[\\', '//', and components starting "
            f"with '.' or ending '.lock')")
    limit = check.get("changed_files_max")
    if limit is not None and (isinstance(limit, bool)
                              or not isinstance(limit, int) or limit < 0):
        raise ClaimError(f"{where}: git changed_files_max must be an "
                         f"integer >= 0, got {_short_repr(limit)}")
    if check.get("clean") is False and limit == 0:
        # clean: false asserts a dirty tree (changed >= 1);
        # changed_files_max: 0 asserts none changed. No tree
        # satisfies both -- a contradictory pair, named at load
        # like the min/max pairs.
        raise ClaimError(
            f"{where}: git clean: false contradicts "
            f"changed_files_max: 0 (a dirty tree has at least "
            f"one changed file); drop one of them")
    if "test_guard" in check:
        # Shared with the engine so claim and direct run_check
        # judge the same shapes (allowances require a reason).
        from .checks import _test_guard_config
        _config, error = _test_guard_config(check)
        if error:
            raise ClaimError(f"{where}: {error}")


def _validate_diff_audio(check, where: str) -> None:
    ctype = check["type"]
    numeric = ("max_mean_diff", "min_mean_diff",
               "max_changed_fraction",
               "min_changed_fraction") if ctype == "diff" else \
        ("min_duration", "max_duration", "min_lufs", "max_lufs",
         "timeout", "max_events_per_second", "min_silence_ratio",
         "max_silence_ratio", "max_end_spike_db",
         "max_tail_slope_db_per_second", "min_motion_correlation",
         "max_true_peak_db", "max_dc_offset", "max_clipped_ratio")
    for field_name in numeric:
        value = check.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, (int, float))):
            raise ClaimError(f"{where}: {ctype} {field_name} must be a "
                             f"number, got {_short_repr(value)}")
    if ctype == "diff":
        for field_name in ("before", "after"):
            if not isinstance(check.get(field_name), str):
                raise ClaimError(f"{where}: diff {field_name} must be a path string")
        for field_name in ("max_mean_diff", "min_mean_diff"):
            value = check.get(field_name)
            if value is not None and not 0 <= value <= 255:
                raise ClaimError(f"{where}: diff {field_name} must be "
                                 f"0-255, got {_short_repr(value)}")
        lo, hi = check.get("min_mean_diff"), check.get("max_mean_diff")
        if lo is not None and hi is not None and lo > hi:
            raise ClaimError(f"{where}: diff min_mean_diff {_short_repr(lo)} > "
                             f"max_mean_diff {_short_repr(hi)}")
        for field_name in ("max_changed_fraction",
                           "min_changed_fraction"):
            value = check.get(field_name)
            if value is not None and not 0 <= value <= 1:
                raise ClaimError(
                    f"{where}: diff {field_name} must be 0-1, "
                    f"got {_short_repr(value)}")
        clo = check.get("min_changed_fraction")
        chi = check.get("max_changed_fraction")
        if clo is not None and chi is not None and clo > chi:
            raise ClaimError(
                f"{where}: diff min_changed_fraction {_short_repr(clo)} > "
                f"max_changed_fraction {_short_repr(chi)}")
        # Trivial bounds: a min of 0 asserts no change, a max of
        # 255 (or changed-fraction 1) alone passes every pair.
        # The documented prove-a-change form pairs max 255 with
        # a positive min bound, which stays valid.
        if lo is not None and lo == 0:
            raise ClaimError(
                f"{where}: diff min_mean_diff 0 is trivial "
                f"(identical images pass); set a positive bound "
                f"or omit it")
        if clo is not None and clo == 0:
            raise ClaimError(
                f"{where}: diff min_changed_fraction 0 is "
                f"trivial (identical images pass); set a "
                f"positive bound or omit it")
        # The two trivial max bounds must not rescue each
        # other: {max_mean_diff: 255, max_changed_fraction: 1}
        # passed any pair of images when each guard required
        # the other bound to be absent.
        has_real_bound = (
            (hi is not None and hi < 255)
            or (chi is not None and chi < 1)
            or (lo and lo > 0) or (clo and clo > 0))
        if not has_real_bound \
                and check.get("same_dimensions") is None \
                and (hi is not None or chi is not None):
            raise ClaimError(
                f"{where}: diff bounds are trivial "
                f"(max_mean_diff 255 / max_changed_fraction 1 "
                f"pass any two images); set a real match "
                f"bound, or pair it with min_mean_diff/"
                f"min_changed_fraction to prove a change")
        if check.get("same_dimensions") is not None \
                and not isinstance(check["same_dimensions"], bool):
            raise ClaimError(f"{where}: diff same_dimensions must be true/false")
    else:
        if not isinstance(check.get("path"), str):
            raise ClaimError(f"{where}: audio path must be a path string")
        for field_name in ("min_duration", "max_duration", "timeout"):
            value = check.get(field_name)
            if value is not None and value <= 0:
                raise ClaimError(f"{where}: audio {field_name} must be > 0")
        lo, hi = check.get("min_lufs"), check.get("max_lufs")
        if lo is not None and hi is not None and lo > hi:
            raise ClaimError(f"{where}: audio min_lufs {_short_repr(lo)} > max_lufs {_short_repr(hi)}")
        if check.get("not_silent") is not None \
                and not isinstance(check["not_silent"], bool):
            raise ClaimError(f"{where}: audio not_silent must be true/false")
        for field_name in ("min_silence_ratio", "max_silence_ratio"):
            value = check.get(field_name)
            if value is not None and not 0 <= value <= 1:
                raise ClaimError(
                    f"{where}: audio {field_name} must be 0-1, "
                    f"got {_short_repr(value)}")
        lo = check.get("min_silence_ratio")
        hi = check.get("max_silence_ratio")
        if lo is not None and hi is not None and lo > hi:
            raise ClaimError(
                f"{where}: audio min_silence_ratio {_short_repr(lo)} > "
                f"max_silence_ratio {_short_repr(hi)}")
        value = check.get("max_events_per_second")
        if value is not None and value <= 0:
            raise ClaimError(
                f"{where}: audio max_events_per_second must be > 0")
        value = check.get("min_motion_correlation")
        if value is not None and not -1 <= value <= 1:
            raise ClaimError(
                f"{where}: audio min_motion_correlation must be "
                f"-1..1, got {_short_repr(value)}")
        for field_name, minimum in (("audio_stream", 0),
                                    ("channels", 1),
                                    ("sample_rate", 1)):
            value = check.get(field_name)
            if value is not None and (isinstance(value, bool)
                                      or not isinstance(value, int)
                                      or value < minimum):
                raise ClaimError(
                    f"{where}: audio {field_name} must be an integer "
                    f">= {minimum}, got {_short_repr(value)}")
        value = check.get("audio_codec")
        if value is not None:
            names = [value] if isinstance(value, str) else value
            if not isinstance(names, list) or not names or any(
                    not isinstance(n, str)
                    or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", n)
                    for n in names):
                raise ClaimError(
                    f"{where}: audio audio_codec must be a codec name "
                    f"or non-empty list of codec names (e.g. \"opus\" "
                    f"or [\"mp3\", \"aac\"]), got {_short_repr(value)}")
        value = check.get("max_dc_offset")
        if value is not None and value < 0:
            raise ClaimError(
                f"{where}: audio max_dc_offset must be >= 0, "
                f"got {_short_repr(value)}")
        value = check.get("max_clipped_ratio")
        if value is not None and not 0 <= value <= 1:
            raise ClaimError(
                f"{where}: audio max_clipped_ratio must be 0-1, "
                f"got {_short_repr(value)}")


def _validate_document(check, where: str) -> None:
    if not isinstance(check.get("path"), str):
        raise ClaimError(f"{where}: document path must be a string")
    for field_name in ("pages", "min_pages", "max_pages", "min_length"):
        value = check.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value < 0):
            raise ClaimError(
                f"{where}: document {field_name} must be a non-negative "
                f"integer, got {_short_repr(value)}")
    if (check.get("min_pages") is not None
            and check.get("max_pages") is not None
            and check["min_pages"] > check["max_pages"]):
        raise ClaimError(f"{where}: document min_pages > max_pages")
    # An exact page count outside its own min/max cannot pass on
    # any document (the dimension-pair rule, page edition).
    pages = check.get("pages")
    if pages is not None and check.get("min_pages") is not None \
            and pages < check["min_pages"]:
        raise ClaimError(
            f"{where}: document pages {_short_repr(pages)} < "
            f"min_pages {_short_repr(check['min_pages'])}")
    if pages is not None and check.get("max_pages") is not None \
            and pages > check["max_pages"]:
        raise ClaimError(
            f"{where}: document pages {_short_repr(pages)} > "
            f"max_pages {_short_repr(check['max_pages'])}")
    if check.get("regex") is not None and not isinstance(check["regex"], str):
        raise ClaimError(f"{where}: document regex must be a string")
    if check.get("consistent_values") is not None:
        from .checks import _consistent_values_error
        error = _consistent_values_error(check)
        if error:
            raise ClaimError(f"{where}: {_bounded_message(error)}")
    if check.get("table_data") is not None:
        from .checks import _table_data_error
        error = _table_data_error(check)
        if error:
            raise ClaimError(f"{where}: {_bounded_message(error)}")


def _validate_data(check, where: str) -> None:
    if not isinstance(check.get("path"), str) or not check["path"]:
        raise ClaimError(f"{where}: data path must be a non-empty string")
    fmt = check.get("format")
    # Same normalization the engine applies (_data_format):
    # case/space-insensitive, ndjson is jsonl. The claim layer
    # rejected "CSV"/"ndjson" outright, so a format the engine
    # deliberately accepts could never be claimed end-to-end.
    if fmt is not None and not (
            isinstance(fmt, str)
            and fmt.strip().lower() in ("csv", "json", "jsonl",
                                        "ndjson", "sqlite")):
        raise ClaimError(f"{where}: data format must be csv, json, "
                         f"jsonl, or sqlite, got {_short_repr(fmt)}")
    min_rows = check.get("min_rows")
    if min_rows is not None and (isinstance(min_rows, bool)
                                 or not isinstance(min_rows, int)
                                 or min_rows < 0):
        raise ClaimError(f"{where}: data min_rows must be an integer "
                         f">= 0, got {_short_repr(min_rows)}")
    for field_name in ("columns", "no_nulls_in"):
        value = check.get(field_name)
        if value is None:
            continue
        if (not isinstance(value, list) or not value
                or any(not isinstance(v, str) or not v.strip()
                       for v in value)):
            raise ClaimError(f"{where}: data {field_name} must be a "
                             f"non-empty list of column names")
        if len(set(value)) != len(value):
            raise ClaimError(f"{where}: data {field_name} has duplicate "
                             f"column names")
    columns, no_nulls = check.get("columns"), check.get("no_nulls_in")
    if columns and no_nulls and not set(no_nulls) <= set(columns):
        raise ClaimError(f"{where}: data no_nulls_in must be a subset "
                         f"of columns, got {_short_repr(sorted(set(no_nulls)-set(columns)))} "
                         f"outside columns")
    column_types = check.get("column_types")
    if column_types is not None:
        if (not isinstance(column_types, dict) or not column_types
                or any(not isinstance(k, str) or not k.strip()
                       for k in column_types)
                or any(v not in ("int", "number", "bool", "string",
                                 "date")
                       for v in column_types.values())):
            raise ClaimError(
                f"{where}: data column_types must be a non-empty "
                f"object mapping column names to int, number, bool, "
                f"string, or date, got {_short_repr(column_types)}")
        if columns and not set(column_types) <= set(columns):
            raise ClaimError(
                f"{where}: data column_types keys must be a subset "
                f"of columns, got "
                f"{_short_repr(sorted(set(column_types) - set(columns)))} "
                f"outside columns")

    query = check.get("query")
    is_sqlite = (isinstance(fmt, str)
                 and fmt.strip().lower() == "sqlite") or (
                     fmt is None and check["path"].lower().endswith(
                         (".db", ".sqlite", ".sqlite3")))
    max_rows = check.get("max_rows")
    if max_rows is not None and not is_sqlite:
        # max_rows bounds the sqlite query result only; on csv/json
        # the engine never enforced it, so accepting it there was a
        # silent pass on an unasserted ceiling.
        raise ClaimError(f"{where}: data max_rows only applies to "
                         f"format sqlite; set format: sqlite")
    if max_rows is not None and (isinstance(max_rows, bool)
                                 or not isinstance(max_rows, int)
                                 or max_rows < 0):
        raise ClaimError(f"{where}: data max_rows must be an integer "
                         f">= 0, got {_short_repr(max_rows)}")
    if (min_rows is not None and max_rows is not None
            and min_rows > max_rows):
        raise ClaimError(f"{where}: data min_rows {min_rows} > "
                         f"max_rows {max_rows}")
    if query is not None and not is_sqlite:
        raise ClaimError(f"{where}: data query only applies to "
                         f"format sqlite; set format: sqlite")
    if is_sqlite and not (isinstance(query, str) and query.strip()):
        raise ClaimError(f"{where}: data format sqlite requires a "
                         f"non-empty query (a read-only SELECT)")
    if query is not None and len(query) > 10000:
        raise ClaimError(f"{where}: data query is over 10000 chars")
    params = check.get("params")
    if params is not None:
        if query is None:
            raise ClaimError(f"{where}: data params requires query")
        if (not isinstance(params, list) or len(params) > 100
                or any(not isinstance(v, (str, int, float, bool))
                       and v is not None for v in params)):
            raise ClaimError(f"{where}: data params must be a list of "
                             f"at most 100 scalar values")
    if "equals" in check and not is_sqlite:
        raise ClaimError(f"{where}: data equals only applies to "
                         f"format sqlite (first cell of first row)")


def _validate_archive(check, where: str) -> None:
    if not isinstance(check.get("path"), str) or not check["path"]:
        raise ClaimError(f"{where}: archive path must be a non-empty string")
    fmt = check.get("format")
    if fmt is not None and not (
            isinstance(fmt, str)
            and fmt.strip().lower() in ("zip", "tar")):
        raise ClaimError(f"{where}: archive format must be zip or tar, "
                         f"got {_short_repr(fmt)}")
    for field_name in ("min_members", "max_members",
                       "max_total_bytes"):
        value = check.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value < 1):
            # min_members: 0 would let an empty archive pass as a
            # packaged deliverable; the default floor is 1.
            raise ClaimError(f"{where}: archive {field_name} must be "
                             f"an integer >= 1, got {_short_repr(value)}")
    lo, hi = check.get("min_members"), check.get("max_members")
    if lo is not None and hi is not None and lo > hi:
        raise ClaimError(f"{where}: archive min_members {_short_repr(lo)} > "
                         f"max_members {_short_repr(hi)}")
    sha = check.get("sha256")
    if sha is not None and not (isinstance(sha, str)
                                and re.fullmatch(r"[0-9a-fA-F]{64}",
                                                 sha)):
        raise ClaimError(f"{where}: archive sha256 must be 64 hex "
                         f"characters, got {_short_repr(sha)}")
    collected = {}
    for field_name in ("contains", "not_contains"):
        value = check.get(field_name)
        if value is None:
            continue
        patterns = value if isinstance(value, list) else [value]
        # Non-string/empty needles already rejected by
        # _validate_not_trivial; member patterns add path rules.
        if len(set(patterns)) != len(patterns):
            raise ClaimError(f"{where}: archive {field_name} has "
                             f"duplicate member patterns")
        for pattern in patterns:
            if _has_line_break(pattern) or "\\" in pattern:
                raise ClaimError(
                    f"{where}: archive {field_name} pattern "
                    f"{_short_repr(pattern)} must be a single-line member path "
                    f"with '/' separators (no backslashes or "
                    f"control characters)")
            stripped = pattern.strip("/")
            if (pattern.startswith("/") or not stripped
                    or re.match(r"^[A-Za-z]:", pattern)
                    or ".." in stripped.split("/")):
                raise ClaimError(
                    f"{where}: archive {field_name} pattern "
                    f"{_short_repr(pattern)} must be a relative member path "
                    f"without '..' segments; unsafe members fail "
                    f"the check itself, they cannot be claimed")
            if field_name == "contains" and not any(
                    ch.isalnum() for ch in pattern):
                raise ClaimError(
                    f"{where}: archive contains pattern "
                    f"{_short_repr(pattern)} is trivial (a bare wildcard "
                    f"matches any non-empty archive); name a "
                    f"member, e.g. 'dist/*.whl'")
        collected[field_name] = patterns
    if not collected:
        return
    # Duplicate/contradiction judging must use the runner's
    # pattern semantics, not raw spelling: patterns normalize
    # like member names ('./', '//', '/.' segments and invisible
    # format characters drop out) and the forbidden gate folds
    # case/lookalikes (plus a trailing dot/space stripped
    # variant). Raw-spelling judging let contains ["a.txt"] +
    # not_contains ["./a.txt"] (or ["A.txt"] + ["a.txt"], or an
    # exact member inside a forbidden glob) load as a claim no
    # archive can pass, and respelled duplicates load beside
    # exact duplicates being an error. Shared with the runner
    # so the two cannot drift.
    from .checks import _INVISIBLE_RE, _archive_fold
    import fnmatch

    def normalized(pattern):
        # Trailing dot/space segments normalize away like the
        # runner's (no safe member carries that spelling), so
        # contains ['a.txt '] beside not_contains ['a.txt'] is
        # the contradiction it is, not a loadable claim.
        return "/".join(
            segment for segment in (
                seg.rstrip(". \t\u00a0\u1680\u2000\u2001\u2002"
                           "\u2003\u2004\u2005\u2006\u2007\u2008"
                           "\u2009\u200a\u202f\u205f\u3000")
                for seg in _INVISIBLE_RE.sub(
                    "", pattern).split("/"))
            if segment not in ("", "."))

    def forbidden_variants(pattern):
        pat = normalized(pattern)
        variants = {pat}
        stripped = "/".join(
            segment.strip().rstrip(".")
            for segment in pat.split("/"))
        stripped = "/".join(
            segment for segment in stripped.split("/")
            if segment not in ("", "."))
        if stripped:
            variants.add(stripped)
        return variants

    for field_name, patterns in collected.items():
        seen_norm, seen_fold = {}, {}
        for pattern in patterns:
            norm = normalized(pattern)
            # A trailing slash claims the directory itself,
            # the bare spelling a file (or files under it):
            # distinct gates, not respelled duplicates.
            key = norm + ("/" if pattern.endswith("/") else "")
            if key in seen_norm:
                raise ClaimError(
                    f"{where}: archive {field_name} has duplicate "
                    f"member patterns ({_short_repr(pattern)} is "
                    f"{_short_repr(seen_norm[key])} respelled; "
                    f"patterns normalize like member names)")
            seen_norm[key] = pattern
            # Folded twins: exact contains patterns differing
            # only by case/normalization/lookalike need both
            # members, and an archive carrying both fails the
            # duplicate-member gate; folded not_contains globs
            # are the same gate twice. (Folded contains globs
            # stay distinct: "*.WHL" and "*.whl" are different
            # exact-spelling gates.)
            is_glob = any(ch in norm for ch in "*?[")
            if is_glob and field_name == "contains":
                continue
            folded = _archive_fold(norm) \
                + ("/" if pattern.endswith("/") else "")
            if folded in seen_fold:
                raise ClaimError(
                    f"{where}: archive {field_name} has duplicate "
                    f"member patterns ({_short_repr(pattern)} and "
                    f"{_short_repr(seen_fold[folded])} are the same "
                    f"member under case/normalization folding)")
            seen_fold[folded] = pattern
    for required in collected.get("contains", []):
        req_norm = normalized(required)
        req_fold = _archive_fold(req_norm)
        req_exact = not any(ch in req_norm for ch in "*?[")
        for forbidden in collected.get("not_contains", []):
            for variant in forbidden_variants(forbidden):
                forb_fold = _archive_fold(variant)
                if req_fold == forb_fold or (req_exact and (
                        fnmatch.fnmatchcase(req_fold, forb_fold)
                        or fnmatch.fnmatchcase(
                            req_fold, forb_fold + "/*"))):
                    raise ClaimError(
                        f"{where}: archive pattern "
                        f"{_short_repr(required)} is required by "
                        f"contains but forbidden by not_contains "
                        f"pattern {_short_repr(forbidden)} "
                        f"(patterns normalize and fold like member "
                        f"names, so respellings are the same "
                        f"gate); it cannot be required and "
                        f"forbidden")
