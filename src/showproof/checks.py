"""Check implementations: verify each claim check against reality.

Every check returns a CheckResult with:
  passed    bool
  type      check type
  name      human label (check["name"] or a generated one)
  evidence  JSON-serializable dict of what was actually observed
            (sizes, hashes, dimensions, exit codes, extracted frame
            paths, response status, ...) — the receipt itself
  failures  list of plain-language reasons when passed is False

Stdlib only. Video/image probing uses ffprobe/ffmpeg when present;
PNG/JPEG/GIF/BMP/WebP/SVG/TIFF dimensions are parsed directly (EXIF
orientation applied) so image checks work without ffmpeg; AVIF/HEIF
dimensions come from ffprobe. Blank detection decodes via ffmpeg,
alpha-aware and sampled across animation; a header alone never passes
when ffmpeg can check the decode.
"""
from __future__ import annotations

import base64
import bisect  # noqa: F401  (kept: checks namespace / patch seam)
import codecs
import csv  # noqa: F401  (kept: checks namespace / patch seam)
import datetime  # noqa: F401  (kept: checks namespace / patch seam)
import hashlib
import heapq  # noqa: F401  (kept: checks namespace / patch seam)
import html as _html
import http.client
import http.cookiejar
import io  # noqa: F401  (kept: checks namespace / patch seam)
import json
import math
import os
import re
import signal
import socket
import sqlite3  # noqa: F401  (kept: checks namespace / patch seam)
import stat as _stat
import struct  # noqa: F401  (kept: checks namespace / patch seam)
import subprocess
import sys
import threading
import time
import unicodedata  # noqa: F401  (kept: checks namespace / patch seam)
import zlib
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.parse
import urllib.request
from array import array  # noqa: F401  (kept: checks namespace / patch seam)
from dataclasses import dataclass, field
from operator import mul, sub  # noqa: F401  (kept: checks namespace / patch seam)

from .claim import AESTHETIC_BOUNDS, AESTHETIC_FIELDS, nfc_existing_path  # noqa: F401  (kept: checks namespace / patch seam)
from .toolpath import safe_env, safe_which, sticky_python_name

CHECK_TYPES = ("file", "command", "git", "image", "screenshot",
               "video", "video-score", "diff", "audio", "url",
               "json", "text", "document", "data", "archive")


# URL redaction / safe-mode network / env-proxy / secret-scrubbing
# helpers live in checks_network.py (split out of this file for
# auditability; see docs/architecture.md). Every name is re-exported
# here: other modules and tests import them from .checks, and some
# tests monkeypatch them on this module (e.g. _resolve_public_addresses,
# _is_credential_name), which the callers remaining in this file
# resolve through this namespace exactly as before the split.
from .checks_network import (  # noqa: F401  (re-export)
    _BIDI_CONTROLS,
    _CONFUSABLES,
    _CREDENTIAL_HINT_RE,
    _CREDENTIAL_LEET,
    _CREDENTIAL_NAME_CACHE,
    _CREDENTIAL_NAME_LOCK,
    _NAT64_NETWORKS,
    _NON_KEY_WORDS,
    _NON_PUBLIC_V6_NETWORKS,
    _PATH_PARAM_RE,
    _SENSITIVE_HEADER_EXACT,
    _SENSITIVE_HEADER_SUBSTRINGS,
    _SENSITIVE_PARAM_EXACT,
    _SENSITIVE_PARAM_SUBSTRINGS,
    _SafeNetworkBlocked,
    _TruncatedDict,
    _TruncatedList,
    _blocked_network_error,
    _collect_header_secrets,
    _collect_set_cookie_secrets,
    _collect_url_secrets,
    _credential_values_in,
    _env_proxy_config,
    _env_proxy_raw,
    _env_secret_values,
    _evidence_text,
    _ip_is_public,
    _is_credential_name,
    _is_sensitive_header,
    _is_sensitive_param,
    _labelled_values_in_text,
    _literal_ip,
    _mask_credential_values,
    _no_proxy_bypass,
    _normalize_web_url,
    _normalized_host,
    _parse_env_proxy,
    _proxy_secrets,
    _proxy_would_be_used,
    _redact_params,
    _redact_path_params,
    _redact_url,
    _remove_dot_segments,
    _resolve_public_addresses,
    _scrub_obj_secret_values,
    _scrub_secret_values,
    _scrub_url_secrets,
    _split_url_userinfo,
    _url_netloc,
    _web_target_error,
    safe_mode_url_block_reason,
)


# Text normalization / needle-search helpers live in checks_text.py
# (split out of this file for auditability; see
# docs/architecture.md). Every name is re-exported here: other
# modules and tests import them from .checks, and some tests
# monkeypatch them on this module (e.g. _file_contains_failures),
# which the callers remaining in this file resolve through this
# namespace exactly as before the split. Callers that moved with
# the chunk resolve in checks_text, so patches aimed at them
# belong there (_search_norm, _REGEX_TIMEOUT). _forbidden_haystack
# has callers in both this file and checks_command.py
# (_stream_contains): patch the module whose caller is under test.
from .checks_text import (  # noqa: F401  (re-export)
    _ANSI_PARTIAL,
    _ANSI_SEQ_RE,
    _ANSI_STREAM_RE,
    _AnsiStripper,
    _BIDI_RUN_RE,
    _BIDI_SPECIAL_RE,
    _BOM_ENCODINGS,
    _BREAK_CLASS,
    _CACHE_LOCK,
    _DUPLICATE_UNIT_MIN,
    _ENCLOSING_DELETE,
    _INVISIBLE_RE,
    _INVISIBLE_TAIL_RE,
    _READ_CAP,
    _REGEX_CACHE,
    _REGEX_CHILD,
    _REGEX_MAX_PATTERN,
    _REGEX_TIMEOUT,
    _RI_RUN_RE,
    _SGR_RE,
    _SGR_STREAM_RE,
    _SHY_BREAK_RE,
    _SPLITTER_DELETE,
    _SPLITTER_RE,
    _STREAM_PENDING_CAP,
    _UNIT_DIGITS_RE,
    _UNIT_SPLIT_RE,
    _WS_FOLD,
    _WS_RE,
    _as_list,
    _bidi_visual,
    _bom_encoding,
    _char_weight,
    _contains_failures,
    _content_length,
    _file_contains_failures,
    _forbidden_fold,
    _forbidden_haystack,
    _forbidden_norm,
    _forbidden_norms,
    _has_splitter,
    _has_visible_content,
    _lf,
    _logical_norm,
    _lookalike_fold,
    _needle_list_failures,
    _nfc,
    _parsed_not_contains_failures,
    _read_text,
    _regex_search,
    _search_norm,
    _search_norms,
    _short_repr,
    _unique_content_length,
)


# Command stream judging / test-summary parsing helpers live in
# checks_command.py (split out of this file for auditability; see
# docs/architecture.md). Every name is re-exported here: other
# modules and tests import them from .checks, and the callers
# remaining in this file (_check_command) resolve them through
# this namespace exactly as before the split. Callers that moved
# with the chunk resolve in checks_command, so patches aimed at
# them belong there (e.g. checks_command._forbidden_haystack,
# looked up by _stream_contains; the archive/data scans resolve
# checks_archive._forbidden_haystack / checks_data._forbidden_haystack).
from .checks_command import (  # noqa: F401  (re-export)
    _AUTOTOOLS_RE,
    _BAZEL_RE,
    _BEHAVE_RE,
    _BUN_NOISE_RE,
    _BUN_OTHER_RE,
    _BUN_RAN_RE,
    _BUSTED_RE,
    _CATCH2_OK_RE,
    _CATCH2_RE,
    _COUNT_RE,
    _CRYSTAL_RE,
    _CSI_RE,
    _CTEST_FAILED_RE,
    _CTEST_NOT_RUN_RE,
    _CTEST_RE,
    _CUCUMBER_RE,
    _DENO_RE,
    _DOCTEST_RE,
    _DOTNET_RE,
    _DYN_OSC_RE,
    _EXUNIT_RE,
    _FLUTTER_RE,
    _FORGE_RE,
    _GINKGO_RE,
    _GOTESTSUM_RE,
    _GO_PKG_RE,
    _GO_RESULT_RE,
    _GO_RUN_RE,
    _GTEST_CAT_RE,
    _GTEST_DISABLED_RE,
    _GTEST_RAN_RE,
    _JASMINE_RE,
    _JEST_RE,
    _JUNIT_LINE_RE,
    _MESON_RE,
    _MINITEST_RE,
    _NEXTEST_RE,
    _NODE_RE,
    _NUM,
    _PEST_RE,
    _PHPUNIT_OK_COUNT_RE,
    _PHPUNIT_OK_RE,
    _PHPUNIT_SUMMARY_RE,
    _PLAYWRIGHT_OTHER_RE,
    _PLAYWRIGHT_PASSED_RE,
    _PYTEST_RE,
    _ROBOT_RE,
    _RSPEC_RE,
    _SCALATEST_RE,
    _SCREEN_TOKEN_RE,
    _SCREEN_TRIGGER_RE,
    _SGR_BG_RE,
    _SGR_CONCEAL_RE,
    _SGR_FG_RE,
    _SGR_SEQ_RE,
    _STRING_SEQ_RE,
    _SUREFIRE_RE,
    _TAP_DIRECTIVE_RE,
    _TAP_PLAN_RE,
    _TAP_TEST_RE,
    _TESTNG_RE,
    _TESTTHAT_CHECK_RE,
    _TESTTHAT_RE,
    _TRIAL_RE,
    _VISIBLE_TOKEN_RE,
    _VITEST_RE,
    _VSTEST_RE,
    _X11_COLOURS,
    _bucket_counts,
    _counts_dict,
    _decode_stream,
    _last_valid,
    _osc_colour,
    _parse_test_counts,
    _parse_test_counts_detailed,
    _resolve_colour,
    _stream_contains,
    _suffix_windows,
    _summary_candidates,
    _summary_screen_text,
    _visible_stream_text,
)


# Shared runner helpers live in checks_core.py (split out of this
# file for auditability; see docs/architecture.md). Every name is
# re-exported here: other modules and tests import them from
# .checks, and the callers remaining in this file resolve them
# through this namespace exactly as before the split. The
# run-context state is the single shared instance in checks_core.
# Callers that moved with a chunk resolve in their own module, so
# patches aimed at them belong there (e.g. checks_audio._ffprobe,
# while the video/image callers here still resolve checks._ffprobe).
from .checks_core import (  # noqa: F401  (re-export)
    _ACTIVE_COMMANDS,
    _ACTIVE_EVIDENCE,
    _ACTIVE_LOCK,
    _DATA_EMAIL_RE,
    _DATA_PII_DIGIT_RE,
    _DEAD_RUN_TOKENS,
    _DEEP_LOADS_LOCK,
    _MISSING,
    _RUN_LOCAL,
    _SHA256_CACHE,
    _SURROGATE_ESCAPE_RE,
    _SURROGATE_RE,
    _TRUNC,
    _WIN_ABS,
    _claim_evidence_path,
    _codec_allowed,
    _copy_evidence,
    _evidence_column_name,
    _evidence_suffix,
    _evidence_value,
    _ffprobe,
    _file_key,
    _json_equal,
    _json_lookup,
    _loads_deep,
    _loads_strict,
    _mask_pii_candidates,
    _mask_pii_text,
    _mask_secret_shaped,
    _mask_secret_shaped_text,
    _path_kind,
    _pii_replacement,
    _release_evidence_paths,
    _resolve,
    _same_file,
    _sha256,
    _sha256_counted,
    _split_json_key,
    _stable_file_key,
)


# The git runner lives in checks_git.py (split out of this file
# for auditability; see docs/architecture.md). Every name is
# re-exported here: other modules and tests import them from
# .checks, and _RUNNERS below resolves _check_git through this
# namespace exactly as before the split. _check_git itself
# resolves _git / _git_local_config in checks_git, so patches
# aimed at that caller belong there.
from .checks_git import (  # noqa: F401  (re-export)
    _TEST_GUARD_DIRS,
    _TEST_GUARD_KEYS,
    _TEST_GUARD_LANGS,
    _TEST_GUARD_MAX_BYTES,
    _TEST_GUARD_MAX_FILES,
    _TEST_GUARD_PATTERNS,
    _check_git,
    _git,
    _git_alternates,
    _git_borrowed_state,
    _git_dir_problem,
    _git_dirs_fs,
    _git_display,
    _git_fs_preflight,
    _git_in_progress,
    _git_info_attributes,
    _git_local_config,
    _git_lock_files,
    _git_sparse_included,
    _git_submodule_walk,
    _git_worktree_root,
    _run_test_guard,
    _test_guard_config,
    _test_guard_counts,
    _test_guard_lang,
    _test_guard_scan,
)


# The audio runner and taste gates live in checks_audio.py
# (split out of this file for auditability; see
# docs/architecture.md). Every name is re-exported here: other
# modules and tests import them from .checks, and _RUNNERS /
# _check_video_score resolve _check_audio / _audio_taste_failures
# through this namespace exactly as before the split.
# _audio_taste_failures resolves _audio_windows_db / _motion_arc /
# _TASTE_MAX_WINDOWS in checks_audio, so patches aimed at that
# caller belong there.
from .checks_audio import (  # noqa: F401  (re-export)
    _AUDIO_ANCILLARY_CAP,
    _AUDIO_EXT_FORMATS,
    _AUDIO_TASTE_FIELDS,
    _LOSSLESS_AUDIO_CODECS,
    _ONSET_BANDS_HZ,
    _SAMPLE_FMT_BYTES,
    _TASTE_CACHE,
    _TASTE_MAX_WINDOWS,
    _TasteTooLong,
    _audio_ancillary_bytes,
    _audio_extension_mismatch,
    _audio_taste_failures,
    _audio_windows_db,
    _audio_windows_db_uncached,
    _band_filter_graph,
    _check_audio,
    _ending_spike_db,
    _median,
    _motion_arc,
    _motion_arc_uncached,
    _parse_astats,
    _parse_db,
    _pearson,
    _probe_number,
    _rms_db,
    _stream_window_db,
    _taste_cached,
)


# The data runner lives in checks_data.py (split out of this
# file for auditability; see docs/architecture.md). Every name is
# re-exported here: other modules and tests import them from
# .checks, and _RUNNERS below resolves _check_data through this
# namespace exactly as before the split. _check_data resolves
# _value_matches_type / _ASCII_VISIBLE_RE / _NUMBER_RE in
# checks_data, so patches aimed at that caller belong there. The
# document runner stays here (citations verify through _check_url).
from .checks_data import (  # noqa: F401  (re-export)
    COLUMN_TYPES,
    _ANSI_ESCAPE_RE,
    _ASCII_SPACE_RE,
    _ASCII_VISIBLE_RE,
    _INT_RE,
    _NULL_STRINGS,
    _NUMBER_RE,
    _PARSE_SHOWN,
    _PARSE_STOP,
    _SQLITE_DB_CAP,
    _SQLITE_ROW_CAP,
    _cap_failures,
    _check_data,
    _check_data_sqlite,
    _data_format,
    _has_visible_chars,
    _is_null,
    _parse_data,
    _parse_data_rows,
    _value_matches_type,
)


# The archive runner lives in checks_archive.py (split out of
# this file for auditability; see docs/architecture.md). Every
# name is re-exported here: other modules and tests import them
# from .checks, and _RUNNERS below resolves _check_archive
# through this namespace exactly as before the split.
# _check_archive_inner resolves _archive_fold and the _ARCHIVE_*
# caps in checks_archive, so patches aimed at that caller belong
# there.
from .checks_archive import (  # noqa: F401  (re-export)
    _ARCHIVE_BAD_NAME_RE,
    _ARCHIVE_EXT_FORMATS,
    _ARCHIVE_GAP_SCAN_CAP,
    _ARCHIVE_LABELLED_NAME_RE,
    _ARCHIVE_MEMBER_CAP,
    _ARCHIVE_NESTED_CAP,
    _ARCHIVE_NESTED_DEPTH,
    _ARCHIVE_RESERVED,
    _ARCHIVE_RESERVED_RE,
    _ARCHIVE_TRAILING_CAP,
    _ARCHIVE_TRAILING_DOT_SPACE_RE,
    _ARCHIVE_VERIFY_CAP,
    _TarStreamGuard,
    _ZIP_SIGNATURES,
    _ancestor_collision,
    _archive_compression,
    _archive_fold,
    _archive_glob_matcher,
    _archive_labelled_name_values,
    _archive_member_name,
    _check_archive,
    _check_archive_inner,
    _compressed_tar_trailing,
    _nested_archive_kind,
    _open_tar_stream,
    _pax_filemode,
    _pax_privilege_key,
    _tar_header_block,
    _tar_header_size,
    _tar_member_reason,
    _tar_trailing_problem,
    _zip_eocd_in_tail,
    _zip_extra_fields,
    _zip_extra_problems,
    _zip_is_dir,
    _zip_member_reason,
    _zip_multidisk,
    _zip_structure_problems,
)


@dataclass
class CheckResult:
    passed: bool
    type: str
    name: str
    evidence: dict = field(default_factory=dict)
    failures: list = field(default_factory=list)
    duration_seconds: float = 0.0
    # Non-failing findings the receipt must still show (the
    # silent secret/PII scan's personal-data warnings). A passed
    # result with warnings is still a PASS; the warnings ride in
    # evidence["warnings"] too, where compact receipts read them.
    warnings: list = field(default_factory=list)
    # Judged-evidence identity snapshot (see
    # _identity_snapshot_entries):
    # internal bookkeeping for run_checks' end-of-run re-verify,
    # never part of the receipt (to_dict omits it).
    identity_snapshot: list = field(default_factory=list, repr=False,
                                    compare=False)

    def to_dict(self) -> dict:
        out = {
            "passed": self.passed,
            "type": self.type,
            "name": self.name,
            "evidence": self.evidence,
            "failures": self.failures,
            "duration_seconds": self.duration_seconds,
        }
        if self.warnings:
            out["warnings"] = list(self.warnings)
        return out


def _register_command(proc) -> None:
    token = getattr(_RUN_LOCAL, "run_token", None)
    if token is None:
        return
    with _ACTIVE_LOCK:
        dead = token in _DEAD_RUN_TOKENS
        if not dead:
            for procs in _ACTIVE_COMMANDS.values():
                procs.difference_update(
                    {p for p in procs if p.poll() is not None})
            _ACTIVE_COMMANDS.setdefault(token, set()).add(proc)
    if dead:
        # Registered after Ctrl-C already terminated this run's
        # trees: kill it now or the pool join hangs on its timeout.
        _terminate_tree(proc, grace=1)


def _unregister_command(proc) -> None:
    token = getattr(_RUN_LOCAL, "run_token", None)
    if token is None:
        return
    with _ACTIVE_LOCK:
        procs = _ACTIVE_COMMANDS.get(token)
        if procs is not None:
            procs.discard(proc)
            if not procs:
                del _ACTIVE_COMMANDS[token]


def _terminate_active_commands(token) -> None:
    with _ACTIVE_LOCK:
        _DEAD_RUN_TOKENS.add(token)
        procs = [p for p in _ACTIVE_COMMANDS.pop(token, ())
                 if p.poll() is None]
    if not procs:
        return
    # Terminate concurrently: grace periods must not stack per check.
    with ThreadPoolExecutor(max_workers=min(len(procs), 32),
                            thread_name_prefix="showproof-stop") as pool:
        list(pool.map(lambda p: _terminate_tree(p, grace=1), procs))


def run_checks(claim, bundle_dir: str | None = None, jobs: int = 1,
               no_commands: bool = False,
               bundle_root: str | None = None,
               max_age_ceiling_seconds: float | None = None,
               cache_dir: str | None = None) -> list:
    """Run every check in a Claim. bundle_dir receives copied evidence
    artifacts (images, extracted video frames).

    jobs=1 (default) runs sequentially. jobs>1 runs up to that many
    checks concurrently in threads — checks are subprocess/IO-bound
    (ffmpeg, commands, HTTP), so threads give real speedup. Results
    always come back in claim order, whatever order they finish in.
    With more than one check each check gets its own bundle subdir
    (check-<index>/), in sequential mode too: two checks copying
    same-basename evidence (dir-a/shot.png, dir-b/shot.png) must not
    overwrite each other, and evidence paths must not change just
    because --jobs changed. Generated evidence without a bundle
    (video frames, screenshot captures) is likewise named per check
    index. bundle_root is the bundle's top directory when bundle_dir
    is a per-claim subdir of it (verify-dir); git-clean exclusion
    covers the whole bundle either way. Effective parallelism is
    capped at 64 workers, matching the CLI/MCP surfaces: checks spawn
    their own subprocess pools, so unbounded jobs is a thread bomb.
    Only parallelize checks that are independent: a command check
    that produces a file another check reads must stay sequential
    (the default).

    no_commands=True is safe mode for untrusted claims: command checks
    are never executed and FAIL as "blocked by --no-commands" (not
    skipped), so a claim carrying one can never PASS in safe mode.
    Screenshot url capture is blocked the same way (Chromium's own
    subresource/redirect/file:// fetches cannot be confined), and
    url checks may fetch only public addresses (resolved, validated
    and pinned per connection, redirects included; loopback /
    private / link-local / cloud-metadata targets FAIL blocked).
    Other check types still run.

    max_age_ceiling_seconds is the operator's freshness ceiling
    (CLI --max-age-seconds / MCP max_age_seconds): it tightens
    every file-backed check strictest-wins, so a claim cannot
    out-vote the operator with a loose per-check limit. A stricter
    per-check/claim limit still wins over a looser ceiling.

    After every check completes, the identity of file-backed
    evidence that was judged is re-verified (see
    _reverify_identity): a later check (typically a command) that
    rewrote or deleted an already-judged artifact flips that
    check to FAIL, because its PASS no longer describes the
    final evidence. Produce evidence before the check that
    judges it.

    Every run also silently scans the claim file (or inline
    claim) and the text evidence files its checks reference for
    secrets/PII (secretscan.py): a credential appends one FAIL
    result, personal data one passing result with warnings, and
    clean files append nothing. No flag or check type opts in or
    out; findings never carry the value."""
    _validate_max_age_ceiling(max_age_ceiling_seconds)
    if isinstance(jobs, bool) or not isinstance(jobs, int) or jobs < 1:
        raise ValueError(f"jobs must be a positive integer, got {jobs!r}")
    base = getattr(claim, "base_dir", ".") or "."
    default_max_age = getattr(claim, "max_age_seconds", None)
    claim_path = getattr(claim, "source_path", "") or None
    # Snapshot the checks: a caller (or another thread) mutating the
    # claim mid-run must not change what this run verifies halfway.
    import copy
    try:
        checks = copy.deepcopy(list(claim.checks))
    except Exception:
        checks = list(claim.checks)
    # The claim file itself is judged input too: a command check
    # rewriting claim.json mid-run (to a weaker claim) used to
    # PASS, leaving a receipt whose claim hash describes checks
    # the file on disk no longer contains. Snapshot its digest
    # and re-verify at the end, like judged evidence.
    def _claim_digest():
        if not claim_path:
            return None
        try:
            return _sha256(claim_path)
        except OSError:
            return None

    claim_digest_before = _claim_digest()
    token = object()

    def one(indexed):
        index, check = indexed
        check_bundle = bundle_dir
        if bundle_dir and len(checks) > 1:
            check_bundle = os.path.join(bundle_dir, f"check-{index}")
        # Token saver cache: key is version + spec + input hashes,
        # so a changed input is a different key (stale impossible).
        # Only deterministic file-backed types qualify (saver.py).
        cache_key = None
        if cache_dir:
            from .saver import cache_key as _ck, load_cached
            cache_key = _ck(check, base,
                            default_max_age=default_max_age,
                            max_age_ceiling=max_age_ceiling_seconds,
                            bundle_dir=bundle_dir)
            hit = load_cached(cache_dir, cache_key)
            if hit is not None:
                evidence = dict(hit["evidence"])
                evidence["cached"] = True
                cached = CheckResult(
                    passed=hit["passed"],
                    type=str(check.get("type") or "check"),
                    name=str(check.get("name")
                             or check.get("type") or "check"),
                    evidence=evidence,
                    failures=list(hit["failures"]))
                if cached.passed:
                    cached.identity_snapshot = \
                        _identity_snapshot_entries(
                            check, evidence, base,
                            claim_path=claim_path)
                return cached
        result = run_check(check, base_dir=base, bundle_dir=check_bundle,
                         default_max_age_seconds=default_max_age,
                         max_age_ceiling_seconds=max_age_ceiling_seconds,
                         claim_path=claim_path,
                         no_commands=no_commands,
                         bundle_root=bundle_root or bundle_dir,
                         check_index=index, _run_token=token,
                         _identity_snapshot=True)
        if cache_key:
            # Eligible miss: mark it so the receipt's cache
            # report can count hits against misses instead of
            # hits against everything (ineligible checks carry
            # no marker and always ran). Saver mode only; the
            # stored entry's marker is overwritten True on hit.
            if isinstance(result.evidence, dict):
                result.evidence["cached"] = False
            from .saver import store_cached
            store_cached(cache_dir, cache_key, result)
        return result

    def _run_all():
        if jobs == 1 or len(checks) <= 1:
            return [one(item) for item in enumerate(checks)]
        pool = ThreadPoolExecutor(
            max_workers=min(jobs, len(checks), 64),
            thread_name_prefix="showproof-check")
        futures = [pool.submit(one, item)
                   for item in enumerate(checks)]
        try:
            # Collect in submission order: claim order is preserved
            # even when a later check finishes first.
            results = [future.result() for future in futures]
        except BaseException:
            # Ctrl-C lands on the main thread, never on the workers:
            # a bare shutdown(wait=True) would let every command
            # check run to its full timeout (and its tree outlive
            # the verifier). Cancel what has not started, terminate
            # this run's command trees, then join the workers
            # before re-raising.
            pool.shutdown(wait=False, cancel_futures=True)
            _terminate_active_commands(token)
            pool.shutdown(wait=True)
            raise
        pool.shutdown(wait=True)
        return results

    # A claim with both an audio motion-correlation bound and a
    # video-score on the same file needs two full video decodes
    # (taste motion arc + analyze leg) that one combined graph
    # produces together. Register those paths so whichever check
    # runs first computes both and caches them for the other.
    arc_paths = {_resolve(c["path"], base) for c in checks
                 if isinstance(c, dict) and c.get("type") == "audio"
                 and c.get("min_motion_correlation") is not None
                 and isinstance(c.get("path"), str) and c["path"]}
    score_paths = {_resolve(c["path"], base) for c in checks
                   if isinstance(c, dict)
                   and c.get("type") == "video-score"
                   and isinstance(c.get("path"), str) and c["path"]}
    both = arc_paths & score_paths
    try:
        if both:
            from ._videofix.analyze import expect_video_both
            with expect_video_both(both):
                results = _run_all()
        else:
            results = _run_all()
    except BaseException:
        # Parallel mode already terminated + joined in _run_all;
        # sequential mode reaches here with the interrupt still
        # unwinding, and any registered command tree must not
        # outlive the verifier. Idempotent either way.
        _terminate_active_commands(token)
        raise
    finally:
        with _ACTIVE_LOCK:
            _DEAD_RUN_TOKENS.discard(token)
            _ACTIVE_COMMANDS.pop(token, None)
    # End-of-run identity re-verify, after the pool has joined:
    # evidence a later (or concurrent) check rewrote no longer
    # matches the bytes its PASS describes.
    _reverify_identity(results)
    if claim_path and _claim_digest() != claim_digest_before:
        for result in results:
            if result.passed:
                result.passed = False
                result.failures.append(
                    f"claim file changed during the run: "
                    f"{claim_path} (a check or process rewrote "
                    f"it, so this PASS describes a claim the "
                    f"file no longer contains — re-run against "
                    f"the final claim)")
                if isinstance(result.evidence, dict):
                    result.evidence[
                        "claim_changed_during_run"] = True
    # Silent secret/PII scan of the claim and the evidence files
    # it references (secretscan.py): no flag or check type to
    # remember, because the files themselves are what get shared
    # and bundled -- receipt masking does not scrub them. A
    # credential FAILs as one extra result; personal data WARNs
    # on a passing result. Clean files add no result at all, so
    # honest claims keep their exact check count. Findings name
    # file/category/line only, never the value.
    try:
        from .secretscan import describe, scan_claim
        scan = scan_claim(claim, checks, base)
        findings = scan["findings"]
        failures = [
            f"secret in shared proof files: {describe(f)} "
            f"— remove the credential from the claim/evidence "
            f"and rotate it if it was real (receipts mask it; "
            f"the file itself does not)"
            for f in findings if f["severity"] == "fail"]
        warnings = [
            f"personal data in shared proof files: "
            f"{describe(f)} — remove it if it was not meant "
            f"to be shared"
            for f in findings if f["severity"] == "warn"]
        if scan["truncated"]:
            warnings.append(
                "secret/PII scan reached its size cap; the "
                "largest claim/evidence files were scanned "
                "head-and-tail only")
        if failures or warnings:
            results.append(CheckResult(
                passed=not failures,
                type="secret-scan",
                name="secret/PII scan of claim and evidence",
                evidence={
                    "files_scanned": scan["files_scanned"],
                    "findings": findings,
                    "warnings": warnings,
                    "truncated": scan["truncated"],
                },
                failures=failures,
                warnings=warnings))
    except Exception:
        # Fail closed, generically: a scan that cannot run must
        # not silently PASS, and the exception text may itself
        # carry the value it choked on.
        results.append(CheckResult(
            passed=False,
            type="secret-scan",
            name="secret/PII scan of claim and evidence",
            evidence={"files_scanned": 0, "findings": [],
                      "warnings": [], "truncated": False},
            failures=["secret/PII scan could not complete; "
                      "treating the claim/evidence as "
                      "unscanned rather than clean"]))
    return results


def run_check(check: dict, base_dir: str = ".",
              bundle_dir: str | None = None,
              default_max_age_seconds: float | None = None,
              claim_path: str | None = None,
              no_commands: bool = False,
              bundle_root: str | None = None,
              check_index: int | None = None,
              max_age_ceiling_seconds: float | None = None,
              _run_token=None,
              _identity_snapshot: bool = False) -> CheckResult:
    _validate_max_age_ceiling(max_age_ceiling_seconds)
    if check_index is not None and (
            isinstance(check_index, bool)
            or not isinstance(check_index, int) or check_index < 0):
        raise ValueError(
            f"check_index must be a non-negative integer or None, "
            f"got {check_index!r}")
    previous = (getattr(_RUN_LOCAL, "check_index", None),
                getattr(_RUN_LOCAL, "run_token", None),
                getattr(_RUN_LOCAL, "evidence_claims", None))
    _RUN_LOCAL.evidence_claims = []
    _RUN_LOCAL.check_index = check_index
    _RUN_LOCAL.run_token = _run_token
    try:
        return _run_check(check, base_dir=base_dir,
                          bundle_dir=bundle_dir,
                          default_max_age_seconds=default_max_age_seconds,
                          max_age_ceiling_seconds=max_age_ceiling_seconds,
                          claim_path=claim_path,
                          no_commands=no_commands,
                          bundle_root=bundle_root,
                          _identity_snapshot=_identity_snapshot)
    finally:
        _release_evidence_paths(_RUN_LOCAL.evidence_claims)
        (_RUN_LOCAL.check_index, _RUN_LOCAL.run_token,
         _RUN_LOCAL.evidence_claims) = previous


def _stable_evidence_paths(check: dict, base_dir: str) -> list:
    """Source files one check reads in several passes (hash, probe,
    decode, bundle copy). Under --jobs a sibling command check can
    swap the file between passes, so bounds from version A and a
    hash/copy from version B compose a PASS no single version
    earned. _run_check snapshots file identity before the runner
    and FAILs if it moved. The file check has its own guard;
    command/git/url produce or fetch, so they are exempt, as is a
    screenshot capture target (written by the check itself) --
    but its baseline must stay put."""
    ctype = check.get("type")
    paths = []
    if ctype == "diff":
        for field_name in ("before", "after"):
            if isinstance(check.get(field_name), str) \
                    and check[field_name]:
                paths.append(_resolve(check[field_name], base_dir))
    elif ctype == "screenshot":
        if not check.get("url") and isinstance(check.get("path"), str) \
                and check["path"]:
            paths.append(_resolve(check["path"], base_dir))
        if isinstance(check.get("baseline"), str) and check["baseline"]:
            paths.append(_resolve(check["baseline"], base_dir))
        for spec in check.get("viewports") or []:
            if isinstance(spec, dict) \
                    and isinstance(spec.get("baseline"), str) \
                    and spec["baseline"]:
                paths.append(_resolve(spec["baseline"], base_dir))
    elif ctype in ("image", "video", "video-score", "audio",
                   "document", "data", "text", "json", "archive"):
        if isinstance(check.get("path"), str) and check["path"]:
            paths.append(_resolve(check["path"], base_dir))
    return paths


# End-of-run evidence identity re-verify (loop 64). The
# changed-during-check guards above cover one check's own passes,
# but nothing covered the gap AFTER a check passed: a later
# command check rewriting out.txt left the file check PASS with a
# receipt sha256 describing bytes that no longer exist (the
# bundle only flagged the copy mismatch; the verdict stayed
# PASS). So run_checks snapshots the identity of judged
# file-backed evidence as each passing check finishes and
# re-verifies it once every check has completed; a mismatch
# flips that one check to FAIL.
#
# Identity is sha256 wherever the runner already recorded one
# (file/image/screenshot/audio/document/data, diff before/after)
# and wherever recording one at judge time is cheap (video,
# video-score, text, json, screenshot baseline: up to
# _IDENTITY_HASH_CAP). Above the cap with no recorded hash the
# identity is stat-only (realpath, inode, size, mtime_ns) and
# the receipt says so (identity_reverified.method): a same-size
# rewrite that also restores mtime_ns evades stat-only, and a
# bare touch trips it. With a hash, a touch (or a replace with
# identical bytes) still passes: mutation means content change,
# not timestamp change. Freshness is NOT re-judged here: age
# was judged at check time, and a file aging during a long run
# is not mutation. Scope is one run_checks call; verify-dir
# runs claims sequentially and re-verifies every claim's
# snapshots again once all claims have run (cli.cmd_verify_dir),
# so a later claim rewriting an earlier claim's evidence flips
# that PASS too. Anything rewriting evidence after the whole
# verify-dir run returns is outside both guards.
_IDENTITY_HASH_CAP = 256 * 1024 * 1024


def _judged_evidence(check: dict, evidence: dict,
                     base_dir: str) -> list:
    """(path, judged_sha256_or_None, expect_missing) for the
    file-backed evidence one passing check actually judged.
    Derived/extracted artifacts (bundle copies, video frames,
    diff images) are not judged sources and are excluded;
    command/git/url judge no file bytes and are excluded. A
    screenshot capture is judged after capture, so its path
    (from evidence, which carries any -r2 sibling name) is the
    judged file, baseline included when claimed."""
    ctype = check.get("type")
    sha = evidence.get("sha256")
    sha = sha.lower() if isinstance(sha, str) and re.fullmatch(
        r"[0-9a-fA-F]{64}", sha) else None

    def path_of(field_name="path"):
        value = evidence.get(field_name)
        if isinstance(value, str) and value:
            return value
        value = check.get(field_name)
        return _resolve(value, base_dir) if isinstance(
            value, str) and value else None

    if ctype == "file":
        path = path_of()
        if path is None:
            return []
        if check.get("exists") is False:
            return [(path, None, True)]  # judged absence
        return [(path, sha, False)]
    if ctype in ("image", "video", "video-score", "audio",
                 "document", "data", "archive"):
        path = path_of()
        return [(path, sha, False)] if path else []
    if ctype in ("text", "json"):
        # Inline text/data judges no file.
        if not isinstance(check.get("path"), str) \
                or not check["path"]:
            return []
        path = path_of()
        return [(path, sha, False)] if path else []
    if ctype == "screenshot":
        entries = []
        path = path_of()
        if path:
            entries.append((path, sha, False))
        # The bundle copy (and baseline diff image) are what the
        # receipt actually shows: a later check capturing over an
        # earlier check's bundle copy left both PASSing while the
        # first receipt displayed the second page's pixels. Judge
        # their identity too (the copy's sha is the shot's sha;
        # the diff image's sha is pinned when it is written).
        diff_sha = evidence.get("baseline_diff_image_sha256")
        diff_sha = diff_sha.lower() if isinstance(
            diff_sha, str) and re.fullmatch(
                r"[0-9a-fA-F]{64}", diff_sha) else None
        for field_name, field_sha in (("bundle_copy", sha),
                                      ("baseline_diff_image", diff_sha)):
            extra = evidence.get(field_name)
            if isinstance(extra, str) and extra and (
                    not path or os.path.realpath(extra)
                    != os.path.realpath(path)):
                entries.append((extra, field_sha, False))
        if isinstance(check.get("baseline"), str) \
                and check["baseline"]:
            base_sha = evidence.get("baseline_sha256")
            base_sha = base_sha.lower() if isinstance(
                base_sha, str) and re.fullmatch(
                    r"[0-9a-fA-F]{64}", base_sha) else None
            entries.append((_resolve(check["baseline"], base_dir),
                            base_sha, False))
        # Additional viewport captures + their baselines are
        # judged evidence too.
        for entry in evidence.get("viewports") or []:
            if not isinstance(entry, dict):
                continue
            entry_sha = entry.get("sha256")
            entry_sha = entry_sha.lower() if isinstance(
                entry_sha, str) and re.fullmatch(
                    r"[0-9a-fA-F]{64}", entry_sha) else None
            for field_name in ("path", "bundle_copy"):
                extra = entry.get(field_name)
                if isinstance(extra, str) and extra and (
                        not path or os.path.realpath(extra)
                        != os.path.realpath(path)):
                    entries.append((extra, entry_sha, False))
        for spec in check.get("viewports") or []:
            if isinstance(spec, dict) \
                    and isinstance(spec.get("baseline"), str) \
                    and spec["baseline"]:
                entries.append(
                    (_resolve(spec["baseline"], base_dir),
                     None, False))
        return entries
    if ctype == "diff":
        entries = []
        # The diff image is what the receipt shows, like the
        # baseline diff: pin its identity too (its sha is taken
        # from the bytes written, not re-read from the
        # predictable path).
        diff_sha = evidence.get("diff_image_sha256")
        diff_sha = diff_sha.lower() if isinstance(
            diff_sha, str) and re.fullmatch(
                r"[0-9a-fA-F]{64}", diff_sha) else None
        diff_image = evidence.get("diff_image")
        if isinstance(diff_image, str) and diff_image:
            entries.append((diff_image, diff_sha, False))
        for label in ("before", "after"):
            path = path_of(label)
            side_sha = evidence.get(f"{label}_sha256")
            side_sha = side_sha.lower() if isinstance(
                side_sha, str) and re.fullmatch(
                    r"[0-9a-fA-F]{64}", side_sha) else None
            if path:
                entries.append((path, side_sha, False))
        return entries
    return []


_GIT_FINGERPRINT_FIELDS = (
    "head_sha", "branch", "head_ref", "detached_head",
    "status_porcelain", "changed_files", "clean",
    "stash_entries", "commit_count")


def _git_fingerprint(evidence: dict) -> dict:
    return {field: evidence.get(field)
            for field in _GIT_FINGERPRINT_FIELDS}


def _is_volatile_pseudo_file(path: str) -> bool:
    """Kernel pseudo-files (/proc, /sys): content is generated on
    read and moves on its own (/proc/uptime every tick), so no
    end-of-run hash can ever match the judged bytes -- identity
    re-verification would flip honest PASSes to FAIL at random
    depending on tick timing. Judged by realpath, so a symlink
    to /proc/uptime is volatile and a /proc symlink pointing out
    to a real file is not."""
    real = os.path.realpath(path)
    return real == "/proc" or real.startswith("/proc/") or \
        real == "/sys" or real.startswith("/sys/")


def _identity_snapshot_entries(check: dict, evidence: dict,
                               base_dir: str, bundle_dir=None,
                               claim_path=None,
                               bundle_root=None) -> list:
    """Snapshot judged-evidence identity as a passing check
    finishes. Only called for checks with no failures: a FAIL
    stays FAIL whatever happens to its evidence afterwards, and
    skipping it also avoids hashing e.g. an over-cap data file
    the runner refused to hash. Reusing a recorded sha256 goes
    through _sha256's stat-keyed cache, so unchanged evidence
    costs no re-read; evidence already swapped since judging
    misses the cache, hashes differently, and is recorded
    unverified so the end-of-run pass compares final bytes
    against the judged hash instead of fast-pathing."""
    entries = []
    if check.get("type") == "git":
        # Git state is judged evidence too: a later command
        # dirtying the tree or switching branch left the git
        # PASS describing a repo that no longer exists, while
        # file evidence got end-of-run re-verification. Snapshot
        # the judged state; _reverify_identity re-runs the git
        # check and compares fingerprint + verdict.
        entries.append({
            "path": evidence.get("repo_root")
            or evidence.get("path") or base_dir,
            "git_fingerprint": _git_fingerprint(evidence),
            "git_check": dict(check),
            "base_dir": base_dir,
            "bundle_dir": bundle_dir,
            "claim_path": claim_path,
            "bundle_root": bundle_root,
        })
        return entries
    for path, judged_sha, expect_missing in _judged_evidence(
            check, evidence, base_dir):
        entry = {"path": path}
        entries.append(entry)
        if expect_missing:
            entry["missing"] = True
            continue
        try:
            st = os.stat(path)
        except OSError:
            entry["unverifiable"] = "it vanished right after " \
                "the check ran"
            entry["sha256"] = judged_sha
            continue
        if not _stat.S_ISREG(st.st_mode):
            entry["unverifiable"] = "it was no longer a regular " \
                "file right after the check ran"
            entry["sha256"] = judged_sha
            continue
        key = (os.path.realpath(path), st.st_ino, st.st_size,
               st.st_mtime_ns, st.st_ctime_ns)
        entry["key"] = key
        if _is_volatile_pseudo_file(path):
            entry["volatile"] = True
            entry["sha256"] = judged_sha
            continue
        if judged_sha is None and st.st_size > _IDENTITY_HASH_CAP:
            entry["sha256"] = None  # stat-only identity
            continue
        try:
            computed = _sha256(path)
            st_after = os.stat(path)
        except OSError:
            entry["unverifiable"] = "it could not be re-read " \
                "right after the check ran"
            entry["sha256"] = judged_sha
            continue
        entry["sha256"] = judged_sha or computed
        entry["verified"] = (
            computed == entry["sha256"]
            and key == (os.path.realpath(path), st_after.st_ino,
                        st_after.st_size, st_after.st_mtime_ns,
                        st_after.st_ctime_ns))
    return entries


def _reverify_identity(results: list) -> None:
    """Flip a passing check to FAIL when its judged evidence no
    longer has the identity it was judged with. Per-check, not
    whole-run: the rewriting command check keeps its own
    verdict, and a later check that judged the new bytes still
    passes. Records evidence["identity_reverified"] =
    {"method": "sha256" | "stat-size-mtime" | "absence" |
    "volatile" (kernel pseudo-file, existence only) (joined
    with "+" when mixed), "ok": bool} so the receipt states
    what was actually re-verified."""
    for result in results:
        entries = getattr(result, "identity_snapshot", None) or []
        if not entries:
            continue
        methods = []
        failures = []
        for entry in entries:
            path = entry["path"]
            if "git_fingerprint" in entry:
                methods.append("git-state")
                try:
                    final_evidence, final_failures = _check_git(
                        entry["git_check"], entry["base_dir"],
                        entry.get("bundle_dir"),
                        claim_path=entry.get("claim_path"),
                        bundle_root=entry.get("bundle_root"))
                except Exception as exc:
                    failures.append(
                        f"git state changed after it was checked: "
                        f"{path} could not be re-verified at the "
                        f"end of the run ({type(exc).__name__}: "
                        f"{exc}); the PASS cannot be shown to "
                        f"describe the final repository")
                    continue
                if final_failures or _git_fingerprint(
                        final_evidence) != entry["git_fingerprint"]:
                    detail = ("; ".join(final_failures)
                              if final_failures else
                              "HEAD/branch/status moved")
                    failures.append(
                        f"git state changed after it was checked: "
                        f"{path} ({detail}; a later check or "
                        f"process mutated the repository, so this "
                        f"PASS would not describe the final state "
                        f"— order any producing command before "
                        f"this check, or re-run)")
                continue
            if entry.get("missing"):
                methods.append("absence")
                if os.path.lexists(path):
                    failures.append(
                        f"evidence appeared after it was checked: "
                        f"{path} (the claim said it should not "
                        f"exist; a later check or process created "
                        f"it, so the PASS no longer describes the "
                        f"final state)")
                continue
            if entry.get("volatile"):
                # Existence/regular-file already re-checked above;
                # content identity cannot be re-verified for a
                # kernel pseudo-file whose bytes move on their
                # own, and the receipt method says so.
                methods.append("volatile")
                continue
            sha = entry.get("sha256")
            methods.append("sha256" if sha else "stat-size-mtime")
            if entry.get("unverifiable"):
                failures.append(
                    f"evidence changed after it was checked: "
                    f"{path} ({entry['unverifiable']}; the PASS "
                    f"cannot be shown to describe the final "
                    f"evidence — re-run against a stable artifact)")
                continue
            try:
                st = os.stat(path)
            except OSError:
                failures.append(
                    f"evidence changed after it was checked: "
                    f"{path} no longer exists (a later check or "
                    f"process deleted it, so the PASS no longer "
                    f"describes the final evidence)")
                continue
            if not _stat.S_ISREG(st.st_mode):
                failures.append(
                    f"evidence changed after it was checked: "
                    f"{path} is no longer a regular file (a later "
                    f"check or process replaced it, so the PASS "
                    f"no longer describes the final evidence)")
                continue
            if sha:
                key = (os.path.realpath(path), st.st_ino,
                       st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                if entry.get("verified") and key == entry["key"]:
                    continue  # stat identity intact: no re-hash
                try:
                    final = _sha256(path)
                except OSError as exc:
                    failures.append(
                        f"evidence changed after it was checked: "
                        f"{path} could not be re-read at the end "
                        f"of the run ({exc}); the PASS cannot be "
                        f"shown to describe the final evidence")
                    continue
                if final != sha:
                    failures.append(
                        f"evidence changed after it was checked: "
                        f"{path} (sha256 {sha} when checked != "
                        f"{final} at the end of the run; a later "
                        f"check or process rewrote it, so this "
                        f"PASS would not describe the final "
                        f"evidence — order any producing command "
                        f"before this check, or re-run)")
            elif (os.path.realpath(path), st.st_ino, st.st_size,
                    st.st_mtime_ns, st.st_ctime_ns) \
                    != entry["key"]:
                # ctime included: an in-place rewrite of a
                # >cap file that restores size+mtime (os.utime)
                # still bumps ctime, which userspace cannot
                # set back, so stat-only identity catches it.
                failures.append(
                    f"evidence changed after it was checked: "
                    f"{path} (size/mtime/inode changed; the file "
                    f"is over the "
                    f"{_IDENTITY_HASH_CAP // (1024 * 1024)}MB "
                    f"identity-hash cap, so content was "
                    f"re-verified by stat only and a touch also "
                    f"trips this — re-run against a stable "
                    f"artifact)")
        if isinstance(result.evidence, dict):
            result.evidence["identity_reverified"] = {
                "method": "+".join(dict.fromkeys(methods)),
                "ok": not failures,
            }
        if failures:
            result.failures.extend(failures)
            result.passed = False


def _run_check(check: dict, base_dir: str = ".",
               bundle_dir: str | None = None,
               default_max_age_seconds: float | None = None,
               claim_path: str | None = None,
               no_commands: bool = False,
               bundle_root: str | None = None,
               max_age_ceiling_seconds: float | None = None,
               _identity_snapshot: bool = False) -> CheckResult:
    started = time.perf_counter()
    if not isinstance(check, dict):
        return CheckResult(
            False, "?", "?", {},
            [f"check is not an object: {type(check).__name__}"],
            duration_seconds=0.0)
    ctype = check.get("type")
    fn = _RUNNERS.get(ctype)
    # A check name is printed in verdicts/logs: strip control chars
    # so a claim cannot forge a "Verdict: PASS" line via its name.
    name = "".join(ch if ord(ch) >= 32 and ord(ch) != 127 else " "
                   for ch in str(check.get("name")
                                  or _default_name(check)))
    identity = []
    slash_file = _trailing_slash_file(check, base_dir) \
        if fn is not None else None
    if fn is None:
        evidence, failures = {}, [f"unknown check type {ctype!r}"]
    elif slash_file is not None:
        evidence = {"path": slash_file}
        failures = [
            f"claimed path is spelled as a directory but "
            f"{slash_file} is a regular file; drop the trailing "
            f"slash to claim the file itself"]
    elif no_commands and ctype == "screenshot" \
            and check.get("chromium_path"):
        # chromium_path is a claim-supplied executable: running it in
        # safe mode would be command execution by another name.
        evidence = {"url": _redact_url(check.get("url")),
                    "chromium_path": check.get("chromium_path"),
                    "executed": False, "blocked": True,
                    "blocked_by": "--no-commands"}
        failures = ["blocked by --no-commands: screenshot "
                    "chromium_path names a claim-supplied executable "
                    "and was not run (safe mode)"]
    elif no_commands and ctype == "screenshot" \
            and check.get("url") and check.get("path"):
        # url+path captures INTO a claim-chosen path: capture_url
        # unlinks any existing file there first, so an untrusted
        # claim could delete/overwrite an arbitrary file in safe
        # mode without naming an executable. Capture without path
        # lands in the bundle/evidence dir and still runs.
        evidence = {"url": _redact_url(check.get("url")),
                    "path": check.get("path"),
                    "executed": False, "blocked": True,
                    "blocked_by": "--no-commands"}
        failures = ["blocked by --no-commands: screenshot url+path "
                    "would write the capture to a claim-chosen path "
                    "(overwriting whatever is there), and screenshot "
                    "url capture is blocked in safe mode either way; "
                    "use a screenshot of an existing file (path "
                    "only), or remove --no-commands only for a claim "
                    "you trust"]
    elif no_commands and ctype == "screenshot" and check.get("url"):
        # Capture itself, not just its destination: Chromium
        # resolves DNS, follows its own redirects and fetches
        # subresources (and reads file:// urls), none of which
        # safe mode can pin to public addresses the way the url
        # check's connection is pinned. A public page could still
        # reach loopback/metadata via an <img>/fetch, so the only
        # honest safe-mode scope is no capture at all.
        evidence = {"url": _redact_url(check.get("url")),
                    "executed": False, "blocked": True,
                    "blocked_by": "--no-commands"}
        failures = ["blocked by --no-commands: screenshot url "
                    "capture was not run (safe mode): headless "
                    "Chromium fetches subresources, follows its own "
                    "redirects, and reads file:// urls in ways safe "
                    "mode cannot confine to public addresses; use a "
                    "screenshot of an existing file (path only), or "
                    "remove --no-commands only for a claim you trust"]
    elif no_commands and ctype == "url" \
            and safe_mode_url_block_reason(check.get("url")):
        # Statically non-public target: FAIL blocked without a
        # fetch (or even a DNS lookup). Names that merely resolve
        # private are blocked at connect time in _check_url.
        reason = safe_mode_url_block_reason(check.get("url"))
        evidence = {"url": _redact_url(check.get("url")),
                    "executed": False, "blocked": True,
                    "blocked_by": "--no-commands",
                    "network_blocked": True}
        failures = [f"blocked by --no-commands: url check {reason}; "
                    f"it was not fetched (safe mode blocks "
                    f"loopback/private/link-local/cloud-metadata "
                    f"addresses for untrusted claims); remove "
                    f"--no-commands only for a claim you trust"]
    elif no_commands and ctype == "command":
        # Safe mode: never execute claim-supplied code. This is a FAIL,
        # not a skip — skipped proof must not let a claim PASS.
        cwd = (_resolve(check["cwd"], base_dir)
               if check.get("cwd") else base_dir)
        # Same env-secret scrub as the executed path: a command
        # quoting its own credential env value verbatim rode
        # into the receipt just because safe mode refused it.
        safe_secrets = _env_secret_values(
            check.get("env") if isinstance(check.get("env"), dict)
            else {})
        safe_command = check.get("command")
        if isinstance(safe_command, list):
            safe_command = [
                _scrub_secret_values(part, safe_secrets)
                if isinstance(part, str) else part
                for part in safe_command]
        elif isinstance(safe_command, str):
            safe_command = _scrub_secret_values(
                safe_command, safe_secrets)
        evidence = {"command": safe_command,
                    "cwd": _scrub_secret_values(cwd, safe_secrets),
                    "executed": False, "blocked": True,
                    "blocked_by": "--no-commands"}
        _attach_repeat_risk(
            evidence, safe_command,
            check.get("env")
            if isinstance(check.get("env"), dict) else None)
        failures = ["blocked by --no-commands: command check was not "
                    "executed (safe mode); remove --no-commands only "
                    "for a claim you trust"]
    else:
        stable = [(path, _stable_file_key(path))
                  for path in _stable_evidence_paths(check, base_dir)]
        try:
            if ctype == "git":
                evidence, failures = fn(
                    check, base_dir, bundle_dir, claim_path=claim_path,
                    bundle_root=bundle_root)
            elif ctype == "screenshot":
                # claim_path too: a capture destination naming the
                # claim file itself must be refused before Chromium
                # overwrites the proof being verified.
                evidence, failures = fn(
                    check, base_dir, bundle_dir,
                    no_commands=no_commands, claim_path=claim_path)
            elif ctype in ("url", "text", "document"):
                # Safe mode reaches the runner too: the url
                # check pins its connection to validated public
                # addresses (redirect hops included), and
                # text/document citations fetch through that
                # same pinned path.
                evidence, failures = fn(
                    check, base_dir, bundle_dir,
                    no_commands=no_commands)
            else:
                evidence, failures = fn(check, base_dir, bundle_dir)
        except SystemExit as exc:
            # A runner calling sys.exit must fail its own check, not
            # kill the whole parallel run (future.result re-raises
            # it on the main thread) and lose every other verdict.
            # KeyboardInterrupt still propagates: that is the user.
            evidence, failures = {}, [
                f"check errored: SystemExit: {exc.code!r}"]
        except Exception as exc:  # a crashed check is a failed check, with proof
            evidence, failures = {}, [f"check errored: {type(exc).__name__}: {exc}"]
        if not isinstance(evidence, dict) \
                or not isinstance(failures, list):
            evidence, failures = {}, [
                "check errored: runner returned malformed "
                f"evidence/failures ({type(evidence).__name__}/"
                f"{type(failures).__name__})"]
        else:
            failures = [str(f) for f in failures]
        for path, key_before in stable:
            if _stable_file_key(path) != key_before:
                failures.append(
                    f"evidence changed during the check: {path} "
                    f"(hash/probe/decode/copy may describe "
                    f"different versions; re-run against a stable "
                    f"artifact, and keep --jobs for independent "
                    f"checks only)")
        try:
            failures = failures + _freshness_failures(
                check, evidence, default_max_age_seconds,
                max_age_ceiling_seconds)
        except Exception as exc:  # e.g. evidence deleted mid-run
            failures = failures + [
                f"freshness check errored: {type(exc).__name__}: {exc}"]
        # Symlink transparency for every file-backed check, not just
        # file: evidence that is a link must say where it points.
        ev_path = evidence.get("path") if isinstance(evidence, dict) \
            else None
        if ev_path and os.path.lexists(ev_path) \
                and "is_symlink" not in evidence:
            evidence["is_symlink"] = os.path.islink(ev_path)
            evidence["resolved_path"] = os.path.realpath(ev_path)
        # Snapshot judged-evidence identity for run_checks'
        # end-of-run re-verify, as close to the judging as
        # possible. Passing checks only (see
        # _identity_snapshot_entries);
        # a snapshot error must not crash a passing check, but
        # it must not silently drop the guard either.
        if _identity_snapshot and not failures:
            try:
                identity = _identity_snapshot_entries(
                    check, evidence, base_dir,
                    bundle_dir=bundle_dir, claim_path=claim_path,
                    bundle_root=bundle_root)
            except Exception as exc:
                identity = [{
                    "path": str(evidence.get("path") or ctype),
                    "sha256": None,
                    "unverifiable": "identity snapshot errored "
                    f"({type(exc).__name__}: {exc})",
                }]
    duration = round(time.perf_counter() - started, 3)
    if isinstance(evidence, dict):
        evidence["duration_seconds"] = duration
    return CheckResult(not failures, str(ctype), name, evidence, failures,
                       duration_seconds=duration,
                       identity_snapshot=identity)


def _validate_max_age_ceiling(value) -> None:
    """Operator ceiling must be a finite number >= 0 (overflow-safe:
    a several-hundred-digit int crashes math.isfinite/float)."""
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"max_age_ceiling_seconds must be a finite number >= 0, "
            f"got {value!r}")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(
            "max_age_ceiling_seconds must be a finite number >= 0, "
            "got an integer too large to represent") from None
    if not math.isfinite(number) or number < 0:
        raise ValueError(
            f"max_age_ceiling_seconds must be a finite number >= 0, "
            f"got {value!r}")


def _freshness_failures(check: dict, evidence: dict,
                        default_max_age_seconds,
                        max_age_ceiling_seconds=None) -> list:
    """Stale evidence is not proof: evidence older than the
    max_age_seconds limit (per-check overrides claim-level; the
    operator ceiling tightens both, strictest wins) FAILS.
    Records age/modified_at/max_age_seconds in evidence either way.
    Age is measured against check time, not the claim file's mtime:
    writing the claim after producing the artifact is the normal
    workflow, so claim-newer-than-artifact proves nothing either
    way. Symlinks are judged by their target's mtime (the content
    actually checked); the link's own mtime is not evidence.

    Applies to every file-backed type including text/json (a
    claim-level limit used to silently not apply to them), and to
    both sides of a diff. A future-dated mtime is not "age 0": touch
    -d tomorrow must not make evidence fresh forever, so mtimes
    beyond a small clock-skew allowance FAIL as future-dated.
    (mtime itself is forgeable with touch; freshness proves the
    timestamp, not the birth of the file.)"""
    if check.get("type") not in ("file", "image", "screenshot", "video",
                                 "video-score", "diff", "audio",
                                 "document", "data", "text", "json",
                                 "archive"):
        return []
    candidates = [check.get("max_age_seconds",
                            default_max_age_seconds),
                  max_age_ceiling_seconds]
    limits = []
    for limit in candidates:
        if limit is None:
            continue
        if isinstance(limit, bool) \
                or not isinstance(limit, (int, float)):
            return [f"invalid max_age_seconds {limit!r}: must be a "
                    f"finite number >= 0"]
        try:
            number = float(limit)
        except OverflowError:
            return ["invalid max_age_seconds: integer too large to "
                    "represent; must be a finite number >= 0"]
        if not math.isfinite(number) or number < 0:
            return [f"invalid max_age_seconds {limit!r}: must be a "
                    f"finite number >= 0"]
        limits.append(number)
    if not limits:
        return []
    limit = min(limits)
    if check.get("exists") is False:
        return []
    paths = [evidence.get("path")]
    if check.get("type") == "diff":
        paths.append(evidence.get("before"))
    # A diff of a file against itself (or a symlink alias of it)
    # must not report the same stale file twice.
    seen_paths = set()
    unique_paths = []
    for path in paths:
        key = os.path.realpath(path) if path else None
        if key in seen_paths:
            continue
        seen_paths.add(key)
        unique_paths.append(path)
    paths = unique_paths
    failures = []
    now = time.time()
    for path in paths:
        if not path or not os.path.isfile(path):
            continue  # missing evidence already failed in the runner
        mtime = os.path.getmtime(path)
        age = now - mtime
        if path == evidence.get("path"):
            evidence["modified_at"] = time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime))
            # Negative age = future mtime inside the skew allowance;
            # clamping to 0 hid that from the receipt.
            evidence["age_seconds"] = round(age, 1)
            evidence["max_age_seconds"] = float(limit)
            evidence["fresh"] = -300 <= age <= float(limit)
        if age < -300:
            failures.append(
                f"future-dated evidence: {path} modified "
                f"{-age:.0f}s in the future; a future mtime cannot "
                f"prove freshness")
        elif age > float(limit):
            failures.append(
                f"stale evidence: {path} is {age:.0f}s old "
                f"(want <= {float(limit):g}s, max_age_seconds)")
    return failures


def _default_name(check: dict) -> str:
    ctype = check.get("type", "?")
    target = (check.get("path") or check.get("url")
              or check.get("command") or "")
    if check.get("type") == "diff":
        target = f"{check.get('before', '?')} -> {check.get('after', '?')}"
    if isinstance(target, list):
        target = " ".join(str(t) for t in target)
    if isinstance(target, str):
        target = _redact_url(target)
    return f"{ctype}: {target}" if target else ctype


def _trailing_slash_file(check: dict, base_dir: str):
    """Claimed file path spelled as a directory ("h.txt/").

    _resolve's normpath erases the trailing slash, so the claim
    proved a regular file at a path the OS itself refuses
    (ENOTDIR). Returns the resolved path when a file-backed
    check names a regular file with directory spelling
    (trailing slash/backslash, "/.", "/.."), else None.
    Directory-typed paths (git repo, command cwd) are exempt,
    and absence claims on missing paths stay absence."""
    fields = {
        "file": ("path",), "image": ("path",), "video": ("path",),
        "video-score": ("path",), "audio": ("path",),
        "document": ("path",), "data": ("path",),
        "archive": ("path",), "text": ("path",), "json": ("path",),
        "diff": ("before", "after"),
        "screenshot": ("path", "baseline"),
    }.get(check.get("type"), ())
    for field_name in fields:
        value = check.get(field_name)
        if not isinstance(value, str) or not value:
            continue
        spelled = value.replace("\\", "/")
        if spelled.endswith(("/", "/.", "/..")):
            resolved = _resolve(value, base_dir)
            if os.path.isfile(resolved):
                return resolved
    return None


def _check_file(check, base_dir, bundle_dir):
    path = _resolve(check["path"], base_dir)
    expect_exists = check.get("exists", True)
    # exists is about ANYTHING at the path, not just a regular
    # file: isfile() made exists:false PASS over a directory, a
    # FIFO, or a broken symlink left where the artifact was
    # claimed gone (evidence even said exists:false next to
    # is_symlink:true). A symlink TO a regular file is a file
    # check on its target, recorded as such below.
    kind = _path_kind(path)
    is_file = os.path.isfile(path)
    evidence = {"path": path, "exists": kind != "missing",
                "kind": kind}
    if kind == "symlink":
        # Name what the link actually points at: "symlink" alone
        # hid that the target was a FIFO/device, not a file.
        evidence["is_symlink"] = True
        evidence["resolved_path"] = os.path.realpath(path)
        evidence["target_kind"] = _path_kind(evidence["resolved_path"])
    # Shape guards (direct API / MCP parity with the claim layer):
    # exists: "false" is truthy and flipped the check's meaning,
    # sha256: "" was falsy and skipped the pin, NaN/negative/bool
    # bounds weakened or vacated the size gate.
    failures = []
    if not isinstance(expect_exists, bool):
        failures.append(f"file exists must be true/false, "
                        f"got {expect_exists!r}")
        expect_exists = True
    for field_name in ("min_bytes", "max_bytes"):
        value = check.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value < 0):
            failures.append(f"file {field_name} must be an integer "
                            f">= 0, got {value!r}")
    claimed_sha = check.get("sha256")
    if claimed_sha is not None and not (
            isinstance(claimed_sha, str)
            and re.fullmatch(r"[0-9a-fA-F]{64}", claimed_sha)):
        failures.append(f"file sha256 must be 64 hex characters, "
                        f"got {claimed_sha!r}")
        claimed_sha = None
    if failures:
        return evidence, failures
    if not expect_exists:
        # Absence proves absence only: exists: false combined with
        # sha256/contains/size bounds used to PASS on a missing
        # file with every other assertion silently dropped. (A
        # per-check max_age_seconds is rejected at the claim
        # layer; here it may be claim-level composition, which
        # freshness deliberately skips for absent evidence.)
        combined = [f for f in ("min_bytes", "max_bytes", "sha256",
                                "contains", "not_contains")
                    if check.get(f) is not None]
        if combined:
            failures.append(
                f"file exists: false cannot combine with "
                f"{'/'.join(combined)} (an absent file has no size, "
                f"hash, or content to prove)")
        if kind != "missing":
            failures.append(
                f"{kind} exists but claim says it should not: {path}")
        return evidence, failures
    if not is_file:
        if kind == "missing":
            return evidence, [f"file does not exist: {path}"]
        return evidence, [
            f"not a regular file ({kind}): {path}"]
    # One version of the file must satisfy every assertion: size,
    # hash, and contains are read in separate passes, so a file
    # swapped mid-check could pass min_bytes with the old bytes,
    # sha256 with the new, and contains with a third version.
    # _file_key carries ctime/inode, which a swap cannot restore.
    key_before = _stable_file_key(path)
    stat_size = key_before[2] if key_before else os.path.getsize(path)
    evidence["is_symlink"] = os.path.islink(path)
    evidence["resolved_path"] = os.path.realpath(path)
    size = stat_size
    # Hashing is how size becomes honest (bytes actually read,
    # see _sha256_counted), but an UNCLAIMED hash of a huge file
    # is a hang, not proof: a 2GB sparse file took ~8s to hash
    # for a bare min_bytes claim, a 1TB one ~an hour. Above the
    # identity-hash cap with no sha256 claimed, judge size by
    # stat (the identity re-verify is stat-only there too) and
    # say the hash was skipped; a claimed pin always hashes.
    if claimed_sha is None and stat_size > _IDENTITY_HASH_CAP:
        evidence["bytes"] = stat_size
        evidence["sha256_skipped"] = (
            f"file is over the "
            f"{_IDENTITY_HASH_CAP // (1024 * 1024)}MB identity-hash "
            f"cap and no sha256 was claimed; size judged by stat")
    else:
        try:
            digest, size = _sha256_counted(path)
        except OSError as exc:
            # Unreadable (chmod 000) or vanished mid-check: FAIL
            # with the evidence gathered, not a bare "check
            # errored" with an empty receipt.
            evidence["bytes"] = stat_size
            return evidence, [
                f"file exists but cannot be read: {path} "
                f"({type(exc).__name__}: {exc.strerror or exc}); "
                f"unreadable evidence proves nothing"]
        evidence["bytes"] = size
        evidence["sha256"] = digest
        if size != stat_size:
            evidence["stat_bytes"] = stat_size
    if size == 0 and check.get("min_bytes") != 0:
        failures.append("file is empty (0 bytes); an empty artifact is "
                        "not proof (set min_bytes: 0 to claim emptiness)")
    if check.get("min_bytes") is not None and size < check["min_bytes"]:
        failures.append(f"file is {size} bytes, want >= {check['min_bytes']}")
    if check.get("max_bytes") is not None and size > check["max_bytes"]:
        failures.append(f"file is {size} bytes, want <= {check['max_bytes']}")
    if claimed_sha is not None \
            and claimed_sha.lower() != evidence.get("sha256"):
        failures.append(f"sha256 {evidence.get('sha256')} != claimed "
                        f"{claimed_sha}")
    if check.get("contains") is not None \
            or check.get("not_contains") is not None:
        try:
            failures += _file_contains_failures(path, check, "file")
        except OSError as exc:
            failures.append(
                f"file exists but cannot be read: {path} "
                f"({type(exc).__name__}: {exc.strerror or exc}); "
                f"unreadable evidence proves nothing")
    if key_before is not None and _stable_file_key(path) != key_before:
        failures.append(
            f"file changed during the check: {path} (size/hash/"
            f"contains may describe different versions; re-run "
            f"against a stable artifact)")
    return evidence, failures


# ------------------------------------------------------------- command ---

_CAPTURE_CAP = 16 * 1024 * 1024  # per stream; beyond this we keep draining
_TAIL_CAP = 8192  # bytes of stream tail kept for the receipt


def _drain(stream, sink: dict) -> None:
    """Read a pipe to EOF, retaining at most _CAPTURE_CAP bytes.

    A command printing gigabytes must not OOM the verifier; the pipe
    keeps draining so the child never blocks on a full buffer. The
    head is kept for contains/test-count searches; the tail is kept
    separately so the receipt shows how the output actually ended,
    not the middle of a truncated stream. read1 returns whatever the
    pipe has now instead of waiting to fill the buffer, so partial
    output is already captured when a timeout kills the command.
    sink: {data, tail, total, truncated, lock}
    """
    read = getattr(stream, "read1", stream.read)
    try:
        while True:
            chunk = read(65536)
            if not chunk:
                break
            with sink["lock"]:
                sink["total"] += len(chunk)
                room = _CAPTURE_CAP - len(sink["data"])
                if room > 0:
                    sink["data"] += chunk[:room]
                if len(chunk) > room:
                    sink["truncated"] = True
                sink["tail"] += chunk
                if len(sink["tail"]) > _TAIL_CAP:
                    del sink["tail"][:-_TAIL_CAP]
    except (OSError, ValueError):
        pass


def _group_pids(pgid: int, exclude=()) -> dict:
    """{pid: starttime} for live members of a process group
    (Linux /proc; {} elsewhere). Zombies are dead, not members
    that can still write evidence."""
    if not os.path.isdir("/proc"):
        return {}
    found = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return {}
    for entry in entries:
        if not entry.isdigit() or int(entry) in exclude:
            continue
        parsed = _proc_stat(int(entry))
        if parsed is not None and parsed[3] == pgid \
                and parsed[2] != b"Z":
            found[int(entry)] = parsed[1]
    return found


def _is_anchor(proc) -> bool:
    """True for a subreaper supervisor (see _spawn_command):
    the process the verifier spawned is not the command but an
    anchor the command's orphans reparent to, so tree checks
    must exclude the anchor itself."""
    return bool(getattr(proc, "_showproof_anchor", False))


def _group_alive(proc) -> bool:
    """True while any process remains in the child's process group."""
    if _is_anchor(proc):
        return bool(_group_pids(proc.pid, exclude={proc.pid}))
    if hasattr(os, "killpg"):
        try:
            os.killpg(proc.pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return proc.poll() is None
    return proc.poll() is None


def _proc_stat(pid: int):
    """(ppid, starttime, state, pgrp) from /proc/<pid>/stat,
    or None.

    starttime (field 22) identifies one incarnation of a pid: a
    remembered descendant pid must never be signalled after the
    descendant exited and the pid was reused by an unrelated
    process."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            stat = fh.read()
        # comm is parenthesised and may contain spaces/parens;
        # fields after the last ')' are state, ppid, ... and
        # starttime is overall field 22, index 19 of that tail.
        fields = stat.rsplit(b")", 1)[1].split()
        return int(fields[1]), fields[19], fields[0], int(fields[2])
    except (OSError, ValueError, IndexError):
        return None


def _descendant_map(root: int) -> dict:
    """{pid: starttime} for all descendants of root via /proc
    (Linux; {} elsewhere).

    A grandchild that called setsid escapes the process group, so a
    group kill alone orphans it. While the parent chain is intact
    (timeout/interrupt, leader still alive) the descendants can be
    named and signalled individually."""
    if not os.path.isdir("/proc"):
        return {}
    children, starts = {}, {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return {}
    for entry in entries:
        if not entry.isdigit():
            continue
        parsed = _proc_stat(int(entry))
        if parsed is None:
            continue
        ppid, start, state, _pgrp = parsed
        if state == b"Z":
            continue  # a zombie is dead; its parent reaps it
        children.setdefault(ppid, []).append(int(entry))
        starts[int(entry)] = start
    found, stack = {}, list(children.get(root, []))
    while stack:
        pid = stack.pop()
        found[pid] = starts[pid]
        stack.extend(children.get(pid, []))
    return found


# Injected into every command child's environment (overriding any
# claim value) so escaped descendants can still be found after the
# leader exits: a setsid + double-fork daemon reparents to init and
# leaves the process group, but it inherits this token unless it
# deliberately scrubs its environment. The token is not a secret
# and is never recorded in evidence.
_CMD_TOKEN_ENV = "SHOWPROOF_CMD_TOKEN"


def _token_pids(token: str, exclude=()) -> dict:
    """{pid: starttime} for live processes carrying our token."""
    if not token or not os.path.isdir("/proc"):
        return {}
    needle = f"{_CMD_TOKEN_ENV}={token}".encode()
    found = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return {}
    for entry in entries:
        if not entry.isdigit() or int(entry) in exclude:
            continue
        try:
            with open(f"/proc/{entry}/environ", "rb") as fh:
                environ = fh.read()
        except OSError:
            continue
        if needle in environ.split(b"\0"):
            parsed = _proc_stat(int(entry))
            if parsed is not None and parsed[2] != b"Z":
                found[int(entry)] = parsed[1]
    return found


def _known_alive(known: dict) -> dict:
    """The subset of remembered {pid: starttime} still alive as
    the same incarnation (pid reuse does not count)."""
    alive = {}
    for pid, start in known.items():
        parsed = _proc_stat(pid)
        if parsed is not None and parsed[1] == start \
                and parsed[2] != b"Z":
            alive[pid] = start
    return alive


def _signal_tree(proc, sig, descendants) -> None:
    """Signal the child's whole tree: process group + descendants."""
    if os.name == "nt":
        # No killpg on Windows; taskkill /T walks the tree. SIGKILL
        # does not exist there either, hence the getattr dance.
        if sig == getattr(signal, "SIGKILL", 9):
            # Resolved, never bare: Windows searches the cwd before
            # PATH for a bare name, and a planted taskkill.exe in
            # the claim directory must not run here.
            taskkill = safe_which("taskkill") or os.path.join(
                os.environ.get("SystemRoot", r"C:\Windows"),
                "System32", "taskkill.exe")
            try:
                subprocess.run(
                    [taskkill, "/PID", str(proc.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=5,
                    env=safe_env())
                return
            except (OSError, subprocess.TimeoutExpired):
                pass
        try:
            proc.kill() if sig == getattr(signal, "SIGKILL", 9) \
                else proc.terminate()
        except OSError:
            pass
        return
    if _is_anchor(proc):
        # killpg would kill the anchor too; it must stay alive
        # as the subreaper orphans reparent to while the tree
        # is being terminated. Signal members individually.
        for pid in _group_pids(proc.pid, exclude={proc.pid}):
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                pass
    else:
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.send_signal(sig)
            except (ProcessLookupError, OSError):
                pass
    # descendants is {pid: starttime} (a plain pid list from an
    # older caller still works, unverified). Verify the incarnation
    # before signalling: a remembered pid may have been reused.
    items = descendants.items() if isinstance(descendants, dict) \
        else [(pid, None) for pid in descendants]
    for pid, start in items:
        if start is not None:
            parsed = _proc_stat(pid)
            if parsed is None or parsed[1] != start:
                continue
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass


def _tree_alive(proc, descendants) -> bool:
    if _is_anchor(proc):
        # The anchor stays alive by design; the tree is what
        # hangs under it.
        if _group_alive(proc):
            return True
    elif proc.poll() is None or _group_alive(proc):
        return True
    if isinstance(descendants, dict):
        return bool(_known_alive(descendants))
    for pid in descendants:
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            continue
    return False


def _pipe_holder_pids(proc) -> dict:
    """{pid: starttime} for processes holding proc's stdout/stderr
    pipes (Linux /proc; {} elsewhere).

    The last net for an escaped descendant: a grandchild that
    setsid'd, double-forked and exec'd with a scrubbed environment
    before the first descendant snapshot is invisible to the group,
    the snapshot and the token — but while it holds the inherited
    stdout/stderr pipe open, its /proc/<pid>/fd names the pipe
    inode. Only our own descendants can hold these fds (nobody else
    was given them), so holders are safe to terminate. A holder
    that closed both pipes and scrubbed its environment before any
    snapshot remains unfindable without a subreaper/cgroup; the
    docs say so instead of claiming otherwise."""
    if not os.path.isdir("/proc"):
        return {}
    targets = set()
    for stream in (getattr(proc, "stdout", None),
                   getattr(proc, "stderr", None)):
        try:
            targets.add(f"pipe:[{os.fstat(stream.fileno()).st_ino}]")
        except (OSError, ValueError, AttributeError):
            continue
    if not targets:
        return {}
    found = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return {}
    for entry in entries:
        if not entry.isdigit() or int(entry) == os.getpid() \
                or int(entry) == proc.pid:
            continue
        fd_dir = f"/proc/{entry}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink(os.path.join(fd_dir, fd)) in targets:
                    parsed = _proc_stat(int(entry))
                    if parsed is not None and parsed[2] != b"Z":
                        found[int(entry)] = parsed[1]
                    break
            except OSError:
                continue
    return found


def _terminate_tree(proc, grace: float, known: dict | None = None,
                    token: str = "") -> bool:
    """SIGTERM the tree, give it `grace` seconds, then SIGKILL.

    Returns True if anything was still alive to terminate. A bare
    SIGKILL denies cleanup (temp files, locks, flushed output); a
    bare SIGTERM lets a stubborn command outlive the verdict, so
    both, in that order, bounded. `known` carries descendants
    snapshotted while the leader was alive, `token` finds escaped
    ones by their inherited environment, and pipe holders are
    found by the stdout/stderr fds they still hold, so a daemon
    that setsid'd and reparented before the leader exited is still
    terminated instead of writing evidence after the verdict."""
    descendants = dict(known or {})

    def _refresh() -> dict:
        """Newly appeared tree members since the last snapshot.

        A SIGTERM handler can spawn a setsid daemon (token in its
        environment, both pipes closed) and exit: the snapshot
        taken before SIGTERM never names it, the group never
        held it, and the drains reach EOF, so it used to sleep
        past the verdict and write afterwards. Rediscovery
        during termination — token, pipe holders, and children
        of known descendants — names it while there is still a
        verdict to protect."""
        found = {}
        found.update(_descendant_map(proc.pid))
        if len(descendants) < 64:
            for pid in list(descendants):
                found.update(_descendant_map(pid))
        found.update(_token_pids(token, exclude={proc.pid}))
        found.update(_pipe_holder_pids(proc))
        found.pop(proc.pid, None)
        new = {pid: start for pid, start in found.items()
               if pid not in descendants}
        descendants.update(found)
        return new

    def _wait(deadline: float, sig) -> bool:
        """Wait out `deadline`; signal newcomers with `sig`.

        Returns True while anything is still alive at the end.
        Death is only believed after a fresh rediscovery finds
        nobody new: the spawn-on-SIGTERM daemon above appears
        exactly when the known tree dies."""
        last_refresh = 0.0
        while True:
            if not _tree_alive(proc, descendants):
                new = _refresh()
                if not new:
                    return False
                _signal_tree(proc, sig, new)
            elif time.monotonic() - last_refresh > 0.1:
                last_refresh = time.monotonic()
                new = _refresh()
                if new:
                    _signal_tree(proc, sig, new)
            if time.monotonic() >= deadline:
                return _tree_alive(proc, descendants) \
                    or bool(_refresh())
            time.sleep(0.02)

    _refresh()
    if not _tree_alive(proc, descendants):
        if _is_anchor(proc):
            _kill_anchor(proc)
        return False
    _signal_tree(proc, signal.SIGTERM, descendants)
    if _wait(time.monotonic() + grace, signal.SIGTERM):
        _signal_tree(proc, getattr(signal, "SIGKILL", 9),
                     descendants)
        _wait(time.monotonic() + 2,
              getattr(signal, "SIGKILL", 9))
    if _is_anchor(proc):
        # Tree dead (or unkillable past SIGKILL): the anchor
        # has nothing left to adopt. If something survived,
        # keep it so a later sweep still finds orphans under
        # it; the caller kills it before judging either way.
        if not _tree_alive(proc, descendants):
            _kill_anchor(proc)
    else:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass  # uninterruptible sleep; verdict must not hang
    return True


def _join_drains(threads, budget: float) -> None:
    """Join drain threads under one shared deadline, not per-thread:
    an escaped process holding a pipe open must not stack delays."""
    deadline = time.monotonic() + budget
    for thread in threads:
        thread.join(timeout=max(0.0, deadline - time.monotonic()))


# ------------------------------------------------- command supervisor --
# On Linux the command runs under a tiny subreaper supervisor
# (PR_SET_CHILD_SUBREAPER) instead of directly. Every orphaned
# descendant -- setsid, double-fork, environment scrubbed, both
# pipes closed, spawned from a SIGTERM handler as its parent
# exits -- reparents to the supervisor, so descendant_map(
# supervisor) always names it while there is a verdict to
# protect. Without it that last shape was unfindable: the
# handler's daemon was invisible to the group, the snapshot,
# the token and the pipes, and wrote after a PASS. The
# supervisor relays the command's pid and exit code over a
# pipe (the spec, argv and env included, travels the same way,
# never on a command line), ignores SIGTERM/SIGINT so group
# termination cannot kill the anchor first, reaps orphans so
# they do not linger as zombies, and terminates the tree if
# the verifier itself dies. Relay lines carry an auth token
# that travels only in the spec pipe (never argv/environ): the
# command could otherwise reopen the relay write end through
# /proc/<supervisor>/fd and forge {"exit": 0} while it kept
# running, or flood the pipe and park the verifier past its
# timeout. PR_SET_DUMPABLE=0 closes that /proc door as well
# (the exec'd command resets to dumpable as usual). Elsewhere
# (macOS/Windows, frozen binary, no /proc) the command spawns
# directly and the documented residual stands.
_SUPERVISOR_SRC = r"""
import ctypes, json, os, signal, sys, time
spec_fd, relay_fd = int(sys.argv[1]), int(sys.argv[2])
orig_ppid = os.getppid()
try:
    _libc = ctypes.CDLL(None, use_errno=True)
    _libc.prctl(36, 1, 0, 0, 0)
    _libc.prctl(4, 0, 0, 0, 0)
except Exception:
    pass
for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(sig, signal.SIG_IGN)
os.set_inheritable(relay_fd, False)
AUTH = [None]

def relay(obj):
    if AUTH[0] is not None:
        obj = dict(obj, auth=AUTH[0])
    data = (json.dumps(obj) + "\n").encode()
    while data:
        data = data[os.write(relay_fd, data):]

chunks = []
while True:
    chunk = os.read(spec_fd, 65536)
    if not chunk:
        break
    chunks.append(chunk)
os.close(spec_fd)
spec = json.loads(b"".join(chunks))
AUTH[0] = spec.get("relay_auth")
# The pipes on fd 1/2 belong to the command; the supervisor's
# own output must never land in the recorded evidence.
saved_out, saved_err = os.dup(1), os.dup(2)
devnull = os.open(os.devnull, os.O_WRONLY)
os.dup2(devnull, 1)
os.dup2(devnull, 2)
child_pid = os.fork()
if child_pid == 0:
    try:
        # Ignored dispositions survive exec: undo the anchor's
        # SIGTERM/SIGINT/SIGHUP ignore (and Python's SIGPIPE
        # ignore) or the command would shrug off termination
        # and broken pipes the direct spawn never hid.
        for sig in (signal.SIGTERM, signal.SIGINT,
                    signal.SIGHUP, signal.SIGPIPE):
            signal.signal(sig, signal.SIG_DFL)
        devnull_r = os.open(os.devnull, os.O_RDONLY)
        os.dup2(devnull_r, 0)
        os.dup2(saved_out, 1)
        os.dup2(saved_err, 2)
        if spec["shell"]:
            os.execve("/bin/sh", ["/bin/sh", "-c", spec["argv"]],
                      spec["env"])
        else:
            os.execvpe(spec["argv"][0], spec["argv"], spec["env"])
    except BaseException as exc:
        try:
            relay({"error": [getattr(exc, "errno", None),
                             getattr(exc, "strerror", None)
                             or str(exc),
                             spec["argv"][0]
                             if not spec["shell"]
                             else None,
                             type(exc).__name__]})
        except BaseException:
            pass
        os._exit(127)
os.close(saved_out)
os.close(saved_err)
relay({"pid": child_pid})
while True:
    try:
        pid, status = os.waitpid(-1, os.WNOHANG)
    except ChildProcessError:
        pid = 0
    if pid == child_pid:
        relay({"exit": os.waitstatus_to_exitcode(status)})
    if os.getppid() != orig_ppid:
        # Verifier died: the tree must not outlive it.
        try:
            os.killpg(os.getpgid(0), signal.SIGTERM)
        except OSError:
            pass
        time.sleep(1)
        try:
            os.killpg(os.getpgid(0), signal.SIGKILL)
        except OSError:
            pass
        sys.exit(0)
    if pid <= 0:
        # 5ms: exit relay latency is bounded by this slice;
        # 20ms made every short command check pay it. The
        # wakeup cost (waitpid + getppid) is trivial even
        # over a 600s command.
        time.sleep(0.005)
"""


def _supervisor_available() -> bool:
    return (sys.platform.startswith("linux")
            and os.path.isdir("/proc")
            and bool(sys.executable)
            and not getattr(sys, "frozen", False))


def _kill_anchor(proc) -> None:
    """Kill and reap a supervisor anchor (no-op otherwise)."""
    if not _is_anchor(proc):
        return
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    relay = getattr(proc, "_showproof_relay", None)
    if relay is not None:
        try:
            os.close(relay["fd"])
        except OSError:
            pass
        proc._showproof_relay = None


def _spawn_command(argv, shell, cwd, env):
    """(proc, relay_state_or_None) for one command check.

    relay_state is None on the direct-spawn path; under the
    supervisor it collects {"pid", "exit", "error"} lines the
    supervisor relays. OSError/ValueError from a direct spawn
    propagate to the caller; a supervised spawn reports the
    command's could-not-run through the relay instead, so the
    failure text is the same either way."""
    if not _supervisor_available():
        return subprocess.Popen(
            argv, shell=shell, cwd=cwd, env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True), None
    import json as _json
    spec_r, spec_w = os.pipe()
    relay_r, relay_w = os.pipe()
    # The supervisor's own environment must not be the claim's:
    # a PYTHONHOME/PYTHONPATH meant for the command would break
    # (or hijack) the anchor before the command ever ran. The
    # command's full env travels in the spec pipe.
    anchor_env = {k: v for k, v in env.items()
                  if not k.startswith("PYTHON")
                  and k != _CMD_TOKEN_ENV}
    try:
        proc = subprocess.Popen(
            # -S: the anchor imports only the stdlib, so site
            # initialisation is pure startup cost on every
            # command check (and one less thing a claim-shaped
            # environment can influence).
            [sys.executable, "-I", "-S", "-c", _SUPERVISOR_SRC,
             str(spec_r), str(relay_w)],
            cwd=cwd, env=anchor_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True, pass_fds=(spec_r, relay_w))
    except (OSError, ValueError):
        for fd in (spec_r, spec_w, relay_r, relay_w):
            try:
                os.close(fd)
            except OSError:
                pass
        raise
    os.close(spec_r)
    os.close(relay_w)
    proc._showproof_anchor = True
    relay_auth = os.urandom(16).hex()
    relay = {"fd": relay_r, "buf": b"", "pid": None,
             "exit": None, "error": None, "eof": False,
             "auth": relay_auth, "discarding": False}
    proc._showproof_relay = relay
    spec = _json.dumps(
        {"argv": argv, "shell": shell, "env": env,
         "relay_auth": relay_auth}).encode()
    try:
        while spec:
            spec = spec[os.write(spec_w, spec):]
    except OSError:
        relay["eof"] = True  # anchor died before the spec landed
    finally:
        os.close(spec_w)
    os.set_blocking(relay_r, False)
    return proc, relay


def _poll_relay(relay) -> None:
    """Drain supervisor relay lines without blocking.

    Bounded per call and in buffer: a command that reopened the
    relay pipe could flood it with newline-free megabytes, and
    the old read-until-short-chunk loop then never returned to
    the deadline check (and buffered without limit) — the
    timeout never fired. Lines without the spec-pipe auth token
    are not the supervisor's and are ignored."""
    if relay is None or relay["eof"]:
        return
    import json as _json
    budget = 262144
    try:
        while budget > 0:
            chunk = os.read(relay["fd"], min(65536, budget))
            if not chunk:
                relay["eof"] = True
                break
            budget -= len(chunk)
            if relay.get("discarding"):
                cut = chunk.find(b"\n")
                if cut == -1:
                    continue
                relay["discarding"] = False
                chunk = chunk[cut + 1:]
                if not chunk:
                    continue
            relay["buf"] += chunk
            if len(chunk) < 65536:
                break
    except BlockingIOError:
        pass
    except OSError:
        relay["eof"] = True
    while b"\n" in relay["buf"]:
        line, relay["buf"] = relay["buf"].split(b"\n", 1)
        if not line.strip():
            continue
        try:
            obj = _json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) \
                and obj.get("auth") == relay.get("auth"):
            for key in ("pid", "exit", "error"):
                if key in obj:
                    relay[key] = obj[key]
    if len(relay["buf"]) > 1048576:
        # A legitimate relay line is tiny (an error quoting a
        # huge argv[0] is the largest); past this it is a flood
        # fragment, dropped up to its newline so a later real
        # line still lands.
        relay["buf"] = b""
        relay["discarding"] = True


def _wait_relay(relay, timeout: float) -> None:
    """Wait up to `timeout` for relay activity, event-driven.

    The wait loop used to sleep-poll every 20ms: each command
    check paid up to a full poll slice of dead latency after
    the command had already exited (measured ~0.22s wall for a
    `true` check, most of it sleep). select() wakes the moment
    the supervisor relays the exit; the timeout still bounds
    the slice so descendant snapshots and the deadline keep
    their cadence. Falls back to sleep where select cannot
    watch the fd."""
    if timeout <= 0:
        return
    if relay is None or relay.get("eof"):
        time.sleep(timeout)
        return
    try:
        import select
        select.select([relay["fd"]], [], [], timeout)
    except (OSError, ValueError):
        time.sleep(timeout)



def _pip_hint_interpreter(command, os_name=None) -> str:
    """Interpreter spelling for the missing-module pip hint.

    The hint must install into the interpreter the command
    actually called, not a hardcoded ``python3``: on Windows that
    is often a Microsoft Store stub (the command that ran used
    ``python`` or ``py -3``), and a venv command
    (``.venv/Scripts/python.exe -m pytest``) needs pip through
    that same path or the module lands in the wrong environment.
    A recognisable Python head is echoed as written (``py -3``
    keeps its launcher flag), except an absolute/outside path:
    receipts redact those to ``<outside working directory>``, so
    echoing ``/home/x/.venv/bin/python`` would print a hint that
    cannot be copy-pasted (and leaks the home path into the
    bundle) -- its bare basename is named instead, under wording
    that already says "the interpreter the command calls".
    Anything else (``pytest -q``, a wrapper script) falls back
    to this platform's sticky Python name. Tokens carrying
    whitespace/backticks are not echoed -- the hint is
    copy-paste text, not a quoting puzzle.
    """
    if isinstance(command, list):
        tokens = [str(tok) for tok in command[:2]]
    elif isinstance(command, str):
        tokens = command.strip().split(None, 2)[:2]
    else:
        tokens = []
    if tokens:
        head = tokens[0].strip("\"'")
        base = re.split(r"[\\/]", head)[-1].lower()
        base = re.sub(r"\.(exe|bat|cmd)$", "", base)
        safe = head and not re.search(r"[\s`$;|&<>]", head)
        if safe and base == "py":
            flag = tokens[1] if len(tokens) > 1 else ""
            return f"py {flag}" if re.fullmatch(
                r"-3(?:\.\d+)?", flag) else "py -3"
        if safe and re.fullmatch(r"python3?(?:\.\d+)?", base):
            outside = head.startswith(("/", "~", "../", "..\\")) \
                or re.match(r"[A-Za-z]:[\\/]", head)
            return base if outside else head
    return sticky_python_name(os_name=os_name)


# Repeat-risk (silent flaky) detection: a command whose result
# can change between identical runs -- wall clock, randomness,
# network, shuffled order -- earns a warn-only note in the
# receipt. Static scan of the command as written; the command
# is never rerun to check (no extra cost, no side effects
# twice), and the note never changes the verdict. Precision
# over recall: a fixed seed, a localhost URL, a literal inside
# echo/grep, and a filename like test_random.py must stay
# silent, or every honest receipt grows a warning nobody reads.
_REPEAT_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]",
                       "0.0.0.0", "host.docker.internal"}
_REPEAT_PRINTERS = {"echo", "printf", "grep", "rg", "ag", "cat",
                    "sed", "awk", "head", "tail", "test", "[",
                    "true", "false", "ls", "wc", "diff", "cmp"}
_REPEAT_NETWORK_PROGRAMS = {"curl", "wget", "nc", "netcat",
                            "ncat", "ping", "ping6", "dig",
                            "nslookup", "host", "ssh", "scp",
                            "sftp", "ftp", "telnet"}
_REPEAT_INLINE = (
    ("time", "time.time()", re.compile(
        r"\btime\.time(?:_ns)?\s*\(|\bdatetime\.(?:now|today)\s*\("
        r"|\bdate\.today\s*\(|\bDate\.now\s*\(|\bnew Date\s*\(\s*\)"
        r"|\bSystem\.currentTimeMillis\s*\("
        r"|\bInstant\.now\s*\(|\btime\.Now\s*\(")),
    ("random", "Math.random()", re.compile(r"\bMath\.random\s*\(")),
    ("random", "uuid4", re.compile(
        r"\buuid\.uuid4\s*\(|\bcrypto\.randomUUID\s*\("
        r"|\bos\.urandom\s*\(|\bsecrets\.token\w*\s*\(")),
    ("network", "fetch/requests", re.compile(
        r"\bfetch\s*\(|\brequests\.(?:get|post|put|delete|head)"
        r"\s*\(|\burlopen\s*\(|\bhttps?\.get\s*\(")),
)
_REPEAT_PY_RANDOM = re.compile(
    r"\brandom\.(?:random|randint|choice|choices|shuffle|sample"
    r"|uniform|randrange|getrandbits)\s*\(")
# An RNG constructed with no seed: random.Random() /
# default_rng() / RandomState(None) draw from entropy, while
# Random(42) / default_rng(42) are the honest seeded fixtures.
_REPEAT_UNSEEDED_RNG = re.compile(
    r"\b(?:random\.Random|default_rng|RandomState)"
    r"\s*\(\s*(?:None\s*)?\)")


def _mask_shell_single_quotes(raw):
    """Blank single-quoted spans and escaped dollars: the shell
    does not expand '$RANDOM' or \\$RANDOM, so neither is
    repeat-sensitive. Double-quoted expansions stay visible."""
    out, quote, escaped = [], None, False
    for ch in raw:
        if escaped:
            out.append(" " if ch == "$" else ch)
            escaped = False
        elif quote == "'":
            if ch == "'":
                quote = None
            out.append("\n" if ch == "\n" else " ")
        elif ch == "\\":
            out.append(ch)
            escaped = True
        elif quote == '"':
            out.append(ch)
            if ch == '"':
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch if ch == '"' else " ")
        else:
            out.append(ch)
    return "".join(out)


def _mask_code_strings(code):
    """Blank string-literal contents in inline interpreter code:
    print('random.random() is unseeded') mentions the call, it
    does not make it. F-strings / template literals with ${}
    still execute, and eval/exec code is left unmasked, so a
    real call hidden in a string there is still caught."""
    if re.search(r"\b(?:eval|exec)\s*\(", code):
        return code
    out, index = [], 0
    while index < len(code):
        ch = code[index]
        if ch not in ("'", '"', "`"):
            out.append(ch)
            index += 1
            continue
        triple = code[index:index + 3] == ch * 3 and ch != "`"
        end = index + (3 if triple else 1)
        while end < len(code):
            if code[end] == "\\":
                end += 2
                continue
            if triple and code[end:end + 3] == ch * 3:
                end += 3
                break
            if not triple and code[end] == ch:
                end += 1
                break
            if not triple and code[end] == "\n":
                break
            end += 1
        literal = code[index:end]
        prefix = code[max(0, index - 2):index].lower()
        executes = (ch == "`" and "${" in literal) or (
            "f" in prefix and "{" in literal
            and not prefix[-1:].isalnum() or "f" in prefix[-1:])
        if executes and "{" in literal:
            out.append(literal)
        else:
            out.append("".join(
                "\n" if c == "\n" else " " for c in literal))
        index = end
    return "".join(out)


def _repeat_risk(command, claim_env=None):
    """{"signals": [{kind, pattern}], "note": str} or None.

    command is the secret-scrubbed shown command (str or list);
    claim_env only for PYTHONHASHSEED=random (value compared,
    never recorded)."""
    if isinstance(command, list):
        if not command or not all(
                isinstance(part, str) for part in command):
            return None
        raw = None
    elif isinstance(command, str) and command.strip():
        raw = command[:200_000]
    else:
        return None
    try:
        from .strength import _segments, _unwrap
        segments = _segments(command)
    except Exception:
        return None
    signals = []

    def add(kind, pattern):
        entry = {"kind": kind, "pattern": pattern}
        if entry not in signals and len(signals) < 8:
            signals.append(entry)

    def url_host(word):
        # Bracketed IPv6 first: [::1] must not parse as "[".
        match = re.search(r"https?://(\[[^\]]+\]|[^/\s:'\"@]+)",
                          word)
        return match.group(1).lower() if match else None

    programs = []
    parsed = []  # (operator_before, program, args), in order
    for op, words in segments:
        words = _unwrap(words)
        if not words:
            continue
        program = re.split(r"[\\/]", words[0])[-1].lower()
        program = re.sub(r"\.(exe|bat|cmd)$", "", program)
        programs.append(program)
        args = words[1:]
        parsed.append((op, program, args))
        # --help/--version prints and exits for any program we
        # flag (openssl rand --help, sort -R --help, git fetch
        # --help); -h/-V only where they mean help (ls -h and
        # sort -h are real flags). Inline code still runs with
        # a trailing --help, so -c/-e segments are never exempt.
        if "-c" not in args and "-e" not in args and (
                any(a in ("--help", "--version") for a in args)
                or (any(a in ("-h", "-V") for a in args)
                    and program in (
                        _REPEAT_NETWORK_PROGRAMS
                        | {"date", "shuf", "uuidgen", "sleep",
                           "git"}))):
            continue
        # Inline env assignment PYTHONHASHSEED=random cmd ...
        for word in words:
            if word == "PYTHONHASHSEED=random":
                add("order", "PYTHONHASHSEED=random")
        if program == "date":
            def fixed_value(value):
                # @epoch or an absolute ISO date/datetime:
                # date -d '2026-01-01' is deterministic, unlike
                # -d yesterday / 'next friday'.
                return value.startswith("@") or bool(re.match(
                    r"\d{4}-\d{2}-\d{2}"
                    r"(?:[ T]\d{2}:\d{2}(?::\d{2})?)?\b", value)) \
                    or bool(re.match(r"\d{4}/\d{2}/\d{2}\b", value))

            fixed = any(
                a in ("-r", "--reference")
                or a.startswith("--reference=")
                or (a.startswith("--date=")
                    and fixed_value(a[len("--date="):].strip()))
                or (a.startswith("-d") and len(a) > 2
                    and fixed_value(a[2:]))
                or (a in ("-d", "--date") and index + 1 < len(args)
                    and fixed_value(args[index + 1]))
                for index, a in enumerate(args))
            if not fixed:
                add("time", "date")
        elif program == "sleep":
            if not all(re.fullmatch(r"0+(?:\.0+)?s?", a)
                       for a in args if not a.startswith("-")) \
                    and any(not a.startswith("-") for a in args):
                add("time", "sleep")
        elif program == "shuf":
            if not any(a.startswith("--random-source")
                       for a in args):
                add("random", "shuf")
        elif program == "uuidgen":
            add("random", "uuidgen")
        elif program == "openssl" and "rand" in args:
            add("random", "openssl rand")
        elif program == "sort" and any(
                a == "--random-sort"
                or re.fullmatch(r"-[A-Za-z]*R[A-Za-z]*", a)
                for a in args) and not any(
                a.startswith("--random-source") for a in args):
            add("random", "sort -R")
        elif program == "ls" and any(
                a == "--sort=none"
                or re.fullmatch(r"-[A-Za-z]*U[A-Za-z]*", a)
                for a in args):
            add("order", "ls -U (directory order)")
        elif program == "git" and args and args[0] in (
                "pull", "fetch", "ls-remote"):
            # A local path repository (git ls-remote .,
            # git fetch ../sibling) never touches the network;
            # a bare name is a remote, no arg means origin.
            repo = next((a for a in args[1:]
                         if not a.startswith("-")), None)
            if not (repo and (repo == "." or repo.startswith(
                    ("./", "../", "/", "~/", "file://")))):
                add("network", f"git {args[0]}")
        elif program == "git" and args and args[0] == "clone" \
                and any(url_host(a) or a.startswith(
                    ("git@", "ssh://", "git://")) for a in args):
            add("network", "git clone (remote)")
        if program in _REPEAT_NETWORK_PROGRAMS:
            hosts = [url_host(a) for a in args]
            hosts = [h for h in hosts if h]
            local_only = hosts and all(
                h in _REPEAT_LOCAL_HOSTS for h in hosts)
            bare_local = any(a in _REPEAT_LOCAL_HOSTS
                             or a.rsplit("@", 1)[-1]
                             in _REPEAT_LOCAL_HOSTS for a in args)
            file_only = any(a.startswith("file://") for a in args) \
                and not hosts
            if not (local_only or bare_local or file_only):
                add("network", program)
        elif program not in _REPEAT_PRINTERS:
            for arg in args:
                host = url_host(arg)
                if host and host not in _REPEAT_LOCAL_HOSTS:
                    add("network", "external URL")
                    break
        # Order-shuffling runner flags. A fixed seed in the
        # same segment pins the shuffle: stay silent.
        seeded = any(
            re.match(r"--(?:randomly-)?seed=\d", a)
            or re.match(r"--sequence\.seed=\d", a)
            or (a in ("--seed", "--randomly-seed",
                      "--sequence.seed")
                and index + 1 < len(args)
                and args[index + 1].isdigit())
            for index, a in enumerate(args))
        for index, arg in enumerate(args):
            nxt = args[index + 1] if index + 1 < len(args) else ""
            if arg in ("--shuffle", "--random-order",
                       "--sequence.shuffle",
                       "--sequence.shuffle=true") \
                    or re.fullmatch(r"-shuffle=(?:on|true)", arg) \
                    or (arg == "-shuffle"
                        and nxt in ("on", "true")) \
                    or (arg == "--order" and nxt == "random") \
                    or arg == "--order=random" \
                    or arg in ("--randomly-seed=last",
                               "--randomly-seed=none"):
                if not seeded:
                    add("order", arg if arg != "--order"
                        else "--order random")
        # Inline interpreter code: python -c / node -e snippets
        # are code, unlike a grep pattern naming the same text.
        if re.fullmatch(r"python3?(?:\.\d+)?|node|ruby|perl|php",
                        program):
            code = ""
            for index, arg in enumerate(args):
                if arg in ("-c", "-e", "--eval") \
                        and index + 1 < len(args):
                    code = args[index + 1]
                    break
            if code:
                # Mentions inside string literals are not calls
                # (print('random.random()')); hosts are read from
                # the original code, where the URL literal lives.
                masked = _mask_code_strings(code)
                for kind, pattern, regex in _REPEAT_INLINE:
                    if regex.search(masked):
                        if kind == "network":
                            hosts = re.findall(
                                r"https?://(\[[^\]]+\]"
                                r"|[^/\s:'\"@]+)", code.lower())
                            if hosts and all(
                                    h in _REPEAT_LOCAL_HOSTS
                                    for h in hosts):
                                continue
                        add(kind, pattern)
                if _REPEAT_PY_RANDOM.search(masked) \
                        and not re.search(
                            # seed(42), or seed('fixed') with the
                            # literal masked to spaces above.
                            r"\brandom\.seed\s*\(\s*(?:\d|\s{2,}\))",
                            masked):
                    add("random", "random.* (unseeded)")
                if _REPEAT_UNSEEDED_RNG.search(masked):
                    # A seed elsewhere does not seed a fresh
                    # Random()/default_rng() instance.
                    add("random", "random.* (unseeded)")
        for arg in args:
            if "/dev/urandom" in arg or "/dev/random" in arg:
                if program not in _REPEAT_PRINTERS:
                    add("random", "/dev/urandom")
    # A deterministic sort in the same pipeline fixes directory
    # order: find | sort | head and ls -U | sort are repeatable.
    # sort -R (unseeded) or a stable key sort does not; a sort
    # after head cannot un-pick what head already chose.
    def deterministic_sort(args):
        if any(a.startswith("--random-source") for a in args):
            return True
        return not any(
            a in ("--random-sort", "-s", "--stable")
            or a.startswith("--stable")
            or re.fullmatch(r"-[A-Za-z]*[Rs][A-Za-z]*", a)
            for a in args)

    def piped_sort_between(start, end):
        """A deterministic sort segment strictly between the
        parsed indices, all joined by pipes (end may be None
        for 'anywhere after start in the same pipeline')."""
        for index in range(start + 1, len(parsed)):
            if end is not None and index >= end:
                break
            op, program, args = parsed[index]
            if op != "|" or program == "head":
                break  # head picks before any later sort runs
            if program == "sort" and deterministic_sort(args):
                return True
        return False

    ls_unordered = [i for i, (_op, p, a) in enumerate(parsed)
                    if p == "ls" and any(
                        x == "--sort=none" or re.fullmatch(
                            r"-[A-Za-z]*U[A-Za-z]*", x) for x in a)]
    if ls_unordered and all(
            piped_sort_between(i, None) for i in ls_unordered):
        signals = [s for s in signals
                   if s["pattern"] != "ls -U (directory order)"]
    # find/ls feeding head: which entry wins is directory order,
    # unless a deterministic sort sits between them in the pipe.
    sorted_before_head = any(
        piped_sort_between(i, j)
        for i, (_op, p, _a) in enumerate(parsed)
        if p in ("find", "ls")
        for j, (_op2, p2, _a2) in enumerate(parsed)
        if p2 == "head" and j > i)
    if any(p in ("find", "ls") for p in programs) \
            and "head" in programs and not sorted_before_head:
        add("order", "find/ls | head (directory order)")
    if raw is not None:
        # Shell expansions execute even inside double quotes and
        # printer segments: echo $(date) really reads the clock.
        # Single-quoted / escaped dollars never expand.
        raw = _mask_shell_single_quotes(raw)
        for kind, pattern, regex in (
                ("random", "$RANDOM", r"\$\{?S?RANDOM\b"),
                ("time", "$EPOCHSECONDS",
                 r"\$\{?EPOCH(?:SECONDS|REALTIME)\b"),
                ("time", "$(date", r"\$\(\s*date\b|`\s*date\b"),
                ("random", "/dev/urandom",
                 r"/dev/u?random\b")):
            if re.search(regex, raw):
                add(kind, pattern)
    if isinstance(claim_env, dict) \
            and str(claim_env.get("PYTHONHASHSEED")) == "random":
        add("order", "PYTHONHASHSEED=random")
    if not signals:
        return None
    kinds = []
    for entry in signals:
        if entry["kind"] not in kinds:
            kinds.append(entry["kind"])
    named = ", ".join(
        f"{kind} ({', '.join(e['pattern'] for e in signals if e['kind'] == kind)})"
        for kind in kinds)
    return {
        "signals": signals,
        "note": (f"repeat-risk: this command looks sensitive to "
                 f"{named}, so it may not pass on every run; "
                 f"one run is not proof it always passes "
                 f"(warn only -- showproof did not rerun it)"),
    }


def _attach_repeat_risk(evidence, command, claim_env=None):
    risk = _repeat_risk(command, claim_env)
    if risk:
        evidence["repeat_risk"] = risk
        # warnings is the channel compact receipts already
        # render as [warn] lines; the structured signals stay
        # in the full receipt evidence.
        evidence.setdefault("warnings", []).append(risk["note"])


def _check_command(check, base_dir, bundle_dir):
    command = check.get("command")
    cwd = os.path.abspath(
        _resolve(check["cwd"], base_dir) if check.get("cwd") else base_dir)
    shell = not isinstance(command, list)
    # Scrubbed from the first evidence draft, not after env
    # parsing: the early returns below (bad timeout, missing
    # cwd, ...) quoted a command carrying its own credential
    # env value verbatim into the receipt. The raw cwd/command
    # still drive execution; only the recorded copies scrub.
    env_secrets = _env_secret_values(
        check.get("env") if isinstance(check.get("env"), dict)
        else {})
    shown_command = command
    if isinstance(command, list):
        shown_command = [
            _scrub_secret_values(part, env_secrets)
            if isinstance(part, str) else part
            for part in command]
    elif isinstance(command, str):
        shown_command = _scrub_secret_values(command, env_secrets)
    evidence = {"command": shown_command,
                "cwd": _scrub_secret_values(cwd, env_secrets),
                "shell": shell}
    _attach_repeat_risk(
        evidence, shown_command,
        check.get("env") if isinstance(check.get("env"), dict)
        else None)

    def _early(failures):
        return evidence, [_scrub_secret_values(f, env_secrets)
                          for f in failures]

    timeout = check.get("timeout", 120)
    try:
        timeout_finite = math.isfinite(timeout)
    except (OverflowError, TypeError):
        # A several-hundred-digit int timeout crashed isfinite
        # (claim validation rejects it first; a direct caller
        # still gets a failure, not a crash).
        timeout_finite = False
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or not timeout_finite or timeout <= 0:
        return _early([
            f"invalid timeout {timeout!r}: must be a positive number "
            f"of seconds"])
    expect = check.get("expect_exit", 0)
    if isinstance(expect, bool) or not isinstance(expect, int) \
            or not -64 <= expect <= 255:
        # Claim validation rejects this first; a direct caller
        # still gets a failure, not True silently meaning exit 1.
        # 256 wraps to 0 at the OS level and no signal is past
        # 64: an impossible expectation must fail before the
        # command's side effects run, not after.
        return _early([
            f"invalid expect_exit {expect!r}: must be an integer "
            f"from -64 to 255 (signal deaths are negative, e.g. "
            f"-9 for SIGKILL, not the shell's 137)"])
    if isinstance(command, list):
        if not command or not isinstance(command[0], str) \
                or not command[0] \
                or any(not isinstance(c, str) for c in command):
            return _early(["command list must start with a "
                              "non-empty program name and contain "
                              "only strings"])
        argv = list(command)
    elif isinstance(command, str) and command.strip():
        argv = command
    else:
        return _early(["command must be a non-empty string or "
                          "list of strings"])
    if not os.path.isdir(cwd):
        kind = "is not a directory" if os.path.exists(cwd) \
            else "does not exist"
        return _early([f"cwd {kind}: {cwd}"])
    env = dict(os.environ)
    claim_env = check.get("env") or {}
    if not isinstance(claim_env, dict):
        return _early(["command env must map strings to strings "
                          "(or null to unset)"])
    # The history-chain signing key is the verifier's secret, not
    # the command's: inherited, a claim command (or the test suite
    # it runs) could print it straight into the shared receipt and
    # forge sealed history afterwards. Withhold the inherited
    # value; a claim that explicitly sets the variable gets its
    # own value, which is not a secret.
    if "SHOWPROOF_CHAIN_KEY" in env \
            and "SHOWPROOF_CHAIN_KEY" not in claim_env:
        del env["SHOWPROOF_CHAIN_KEY"]
        evidence["chain_key_withheld"] = True
    # The runner's file-command variables are the CI step's, not
    # the command's: inherited, a claim command could append a
    # forged verdict/strength to $GITHUB_OUTPUT, set environment
    # or PATH for every later step via $GITHUB_ENV/$GITHUB_PATH,
    # save state via $GITHUB_STATE, or append a fake PASS table
    # (or filler that suppresses the real one) to
    # $GITHUB_STEP_SUMMARY -- gate forgery that survives the
    # verdict, in plain CI exactly as in the composite action
    # (which also snapshots the files as a second line). Withhold
    # the inherited paths; a claim that explicitly sets one of
    # these variables gets its own value, visible in the claim.
    withheld = [name for name in (
        "GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH",
        "GITHUB_STATE", "GITHUB_STEP_SUMMARY")
        if name in env and name not in claim_env]
    for name in withheld:
        del env[name]
    if withheld:
        evidence["runner_env_withheld"] = withheld
    for key, value in claim_env.items():
        if value is None:
            env.pop(str(key), None)  # null unsets; "" is not unset
        else:
            env[str(key)] = str(value)
    if claim_env:
        # Overrides shape the result, so the receipt names them —
        # keys only: values may be secrets and bundles get shared.
        # A key that IS a credential value (named after the
        # secret it sits beside) scrubs like any other echo.
        evidence["env_keys"] = sorted(
            _scrub_secret_values(str(k), env_secrets)
            for k in claim_env)
        if _CMD_TOKEN_ENV in claim_env:
            # The injected escape-tracking token overrides any
            # claim value (see below); the receipt says so
            # instead of implying the claim's value ran.
            evidence["cmd_token_overridden"] = True
    # Empty PATH entries mean "cwd" to execvp/sh: a planted
    # ./python3 or ./ffprobe in the check's cwd would shadow the
    # real tool and fake its output. Strip them whether inherited
    # or claim-set; explicit entries (./bin) are honoured. The
    # receipt notes the change when it happens.
    sanitized = safe_env(env)
    if sanitized != env:
        evidence["path_sanitized"] = True
    env = sanitized
    if os.name == "posix" and "PWD" not in claim_env:
        # The inherited PWD names the verifier's directory, not the
        # check's cwd; tools trusting $PWD would look in the wrong
        # place (the shell fixes this itself, exec'd programs don't).
        env["PWD"] = cwd
    # Escape-tracking token (see _token_pids): set after claim env
    # so a claim cannot pre-seed or null it out.
    cmd_token = os.urandom(16).hex()
    env[_CMD_TOKEN_ENV] = cmd_token
    def _could_not_run(exc):
        # ValueError: embedded NUL in argv/env/cwd (claim validation
        # rejects these first; a direct caller still gets a failure
        # with evidence, not a crash).
        hint = ""
        if isinstance(exc, FileNotFoundError) \
                and isinstance(argv, list) and os.sep in argv[0] \
                and os.path.exists(os.path.join(cwd, argv[0])):
            # The program file is right there; ENOENT then means
            # its shebang interpreter (or ELF loader) is missing —
            # "No such file" alone sends people hunting the wrong
            # path.
            hint = (" (the program file exists; its shebang "
                    "interpreter or loader is probably missing)")
        elif isinstance(exc, FileNotFoundError) \
                and isinstance(argv, list):
            # The list form is the recommended form, and a venv
            # tool outside the activated shell is its commonest
            # ENOENT: the shell form already explains fresh-shell
            # PATH, the list form said only the bare errno.
            hint = (" (it never ran; install it, fix the "
                    "spelling, or use its full path — command "
                    "checks run in a fresh shell, so venv "
                    "activation and aliases do not carry over)")
        elif isinstance(exc, PermissionError) \
                and isinstance(argv, list):
            hint = " (found but not executable — it never ran)"
        return _early([f"command could not run: {exc}{hint}"])

    try:
        # stdin is /dev/null, never inherited: a command reading
        # stdin must get EOF, not consume the verifier's terminal
        # or pipe (or hang waiting for a human who isn't there).
        proc, relay = _spawn_command(argv, shell, cwd, env)
    except (OSError, ValueError) as exc:
        return _could_not_run(exc)
    # Registered so a Ctrl-C on the main thread during a parallel
    # run can terminate this tree (the interrupt never reaches this
    # worker thread). Unregistered on every exit path below.
    _register_command(proc)
    sinks = {name: {"data": bytearray(), "tail": bytearray(),
                    "total": 0, "truncated": False,
                    "lock": threading.Lock()}
             for name in ("stdout", "stderr")}
    threads = [threading.Thread(target=_drain, daemon=True,
                                 args=(getattr(proc, name), sinks[name]))
               for name in sinks]
    for t in threads:
        t.start()
    timed_out = False
    known_descendants: dict = {}
    exit_code = None
    spawn_error = None
    supervisor_died = False
    try:
        # Chunked wait: proc.wait(timeout=1e20) overflows the
        # underlying lock timeout on some platforms. On Linux the
        # wait is sliced so descendants can be snapshotted while
        # the parent chain is intact: a daemon that setsids,
        # double-forks and scrubs its environment is only findable
        # during that window (the token covers the rest; under
        # the supervisor it reparents to the anchor instead).
        # Under the supervisor proc is the anchor, which stays
        # alive after the command exits: the relayed exit code
        # is the command's, and the wait ends on the relay.
        deadline = time.monotonic() + timeout
        slice_seconds = 0.2 if os.path.isdir("/proc") else 3600
        last_snapshot = 0.0
        while True:
            if relay is not None:
                _poll_relay(relay)
                if relay["error"] is not None:
                    spawn_error = relay["error"]
                    break
                if relay["exit"] is not None:
                    exit_code = relay["exit"]
                    break
                if proc.poll() is not None:
                    _poll_relay(relay)
                    if relay["exit"] is not None:
                        exit_code = relay["exit"]
                    elif relay["error"] is not None:
                        spawn_error = relay["error"]
                    else:
                        supervisor_died = True
                        exit_code = proc.returncode
                    break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            if relay is not None:
                _wait_relay(relay, min(remaining, 0.2))
                if (time.monotonic() - last_snapshot >= 0.2
                        and len(known_descendants) < 4096):
                    last_snapshot = time.monotonic()
                    known_descendants = _known_alive(
                        known_descendants)
                    known_descendants.update(
                        _descendant_map(proc.pid))
                continue
            try:
                proc.wait(timeout=min(remaining, slice_seconds))
                break
            except subprocess.TimeoutExpired:
                if (slice_seconds < 3600
                        and len(known_descendants) < 4096):
                    known_descendants = _known_alive(
                        known_descendants)
                    known_descendants.update(
                        _descendant_map(proc.pid))
                continue
    except BaseException:
        # Ctrl-C / SystemExit: start_new_session put the child in
        # its own group, so the terminal's SIGINT never reached
        # it. Without this the command outlives the verifier.
        _terminate_tree(proc, grace=1, known=known_descendants,
                        token=cmd_token)
        _kill_anchor(proc)
        _join_drains(threads, budget=1)
        _unregister_command(proc)
        raise
    if spawn_error is not None:
        # The supervisor relayed the command's could-not-run:
        # same failure text as a direct spawn error.
        _kill_anchor(proc)
        _join_drains(threads, budget=1)
        _unregister_command(proc)
        errno_, message, filename, exc_name = (
            list(spawn_error) + [None] * 4)[:4]
        if exc_name == "ValueError" or errno_ is None:
            return _could_not_run(ValueError(message))
        return _could_not_run(
            OSError(errno_, message, filename))
    if timed_out:
        _terminate_tree(proc, grace=2, known=known_descendants,
                        token=cmd_token)
        if relay is not None:
            for _ in range(10):
                _poll_relay(relay)
                if relay["exit"] is not None:
                    exit_code = relay["exit"]
                    break
                _wait_relay(relay, 0.02)
    else:
        # The leader exited; anything it backgrounded must not
        # outlive the verdict (it could rewrite evidence after the
        # PASS). Brief grace for a background job finishing on its
        # own, then terminate what is left — process group,
        # snapshotted descendants, and token-carrying escapees
        # (setsid daemons leave the group and reparent to init,
        # so the group check alone called them gone). A drain
        # still blocked after the grace means someone holds a
        # pipe open: an escapee that also scrubbed its
        # environment and spawned before the first snapshot is
        # only findable by that fd (see _pipe_holder_pids) — it
        # used to sleep past the verdict and write afterwards
        # under a PASS whose counts came from the leader's
        # prefix alone.
        _join_drains(threads, budget=0.25)
        if _group_alive(proc) or _known_alive(known_descendants) \
                or _token_pids(cmd_token, exclude={proc.pid}) \
                or (relay is not None
                    and _descendant_map(proc.pid)) \
                or (any(t.is_alive() for t in threads)
                    and _pipe_holder_pids(proc)):
            if _terminate_tree(proc, grace=1,
                               known=known_descendants,
                               token=cmd_token):
                evidence["lingering_processes_killed"] = True
    _join_drains(threads, budget=2)
    if any(t.is_alive() for t in threads) \
            and _pipe_holder_pids(proc):
        # A holder that appeared (or respawned) during termination
        # still owns the stream: one more sweep before judging a
        # prefix as if it were the whole output.
        if _terminate_tree(proc, grace=1,
                           known=known_descendants, token=cmd_token):
            evidence["lingering_processes_killed"] = True
        _join_drains(threads, budget=2)
    if _token_pids(cmd_token, exclude={proc.pid}) \
            or (relay is not None and proc.poll() is None
                and _descendant_map(proc.pid)):
        # Spawned during termination and orphaned before the
        # last rediscovery (or after a normal exit's sweep):
        # a token carrier still alive here would outlive the
        # verdict. One final sweep; nobody left alive can
        # spawn another.
        if _terminate_tree(proc, grace=1,
                           known=known_descendants,
                           token=cmd_token):
            evidence["lingering_processes_killed"] = True
        _join_drains(threads, budget=2)
    _kill_anchor(proc)
    _unregister_command(proc)
    if exit_code is None:
        exit_code = proc.returncode
    # A drain still blocked here means the stream never reached
    # EOF (unkillable holder, non-Linux): what was captured is a
    # prefix, judged like a truncated stream below — absence and
    # test counts cannot be verified from it.
    incomplete = {name: thread.is_alive()
                  for name, thread in zip(sinks, threads)}
    texts, tails, snapshot = {}, {}, {}
    for name, sink in sinks.items():
        with sink["lock"]:
            snapshot[name] = (bytes(sink["data"]), bytes(sink["tail"]),
                              sink["total"],
                              sink["truncated"] or incomplete[name])
        texts[name], tails[name] = _decode_stream(
            snapshot[name][0], snapshot[name][1],
            snapshot[name][2])
        # Scrub before truncating: a secret straddling the tail
        # boundary would otherwise survive as a partial value.
        evidence[name] = _scrub_secret_values(
            tails[name], env_secrets)[-_TRUNC:]
        evidence[f"{name}_bytes"] = snapshot[name][2]
        if sink["truncated"]:
            evidence[f"{name}_truncated"] = True
        if incomplete[name]:
            evidence[f"{name}_output_incomplete"] = True
    if supervisor_died:
        evidence["supervisor_died"] = True
    if exit_code is not None:
        evidence["exit_code"] = exit_code
        if exit_code < 0 and os.name == "posix":
            signum = -exit_code
            evidence["signal"] = signum
            try:
                evidence["signal_name"] = signal.Signals(signum).name
            except ValueError:
                evidence["signal_name"] = f"SIG{signum}"
    if timed_out:
        evidence["timed_out_after"] = timeout
        return evidence, [f"command timed out after {timeout}s "
                          f"(process tree terminated)"]
    failures = []
    if supervisor_died:
        failures.append(
            "command supervisor died before reporting the "
            "command's exit; the recorded exit code is the "
            "supervisor's, not the command's")
    if exit_code != expect:
        if "signal_name" in evidence:
            # The mirror of the 128+signum hint below: expecting
            # the shell's 137 for a death the shell exec'd
            # directly (reported as -9) is the same confusion.
            hint = ""
            if expect == 128 + evidence["signal"]:
                hint = (f" ({expect} is the shell's 128+"
                        f"{evidence['signal']} spelling; a signal "
                        f"death reported directly is expect_exit "
                        f"{-evidence['signal']})")
            failures.append(
                f"killed by signal {evidence['signal']} "
                f"({evidence['signal_name']}), want exit "
                f"{expect}{hint}")
        else:
            # 126/127 from a shell mean the command never ran
            # (not executable / not found), not that it ran and
            # failed — say so, the fix is different. A list-form
            # program may legitimately exit 126/127 itself.
            hint = ""
            if shell and exit_code == 127:
                # Name the missing token: a claim copied from docs
                # (`python -m pytest` on a python3-only box, a venv
                # tool outside the activated shell) fails here, and
                # "command not found" alone does not say which word
                # to fix. The shell spells it on stderr.
                missing = re.search(
                    r"(?:^|:\s)([^\s:]{1,80}): "
                    r"(?:command )?not found",
                    evidence.get("stderr") or "", re.MULTILINE)
                named = (f": {missing.group(1)!r}"
                         if missing else "")
                hint = (f" (shell: command not found{named} — it "
                        f"never ran; install it, fix the spelling, "
                        f"or use its full path — command checks run "
                        f"in a fresh shell, so venv activation and "
                        f"aliases do not carry over)")
            elif shell and exit_code == 126:
                hint = (" (shell: found but not executable — "
                        "it never ran)")
            elif shell and 129 <= exit_code <= 192:
                # A shell reports an inner command's signal death
                # as 128+signum when it does not exec it (wait,
                # pipelines): "exit code 137, want -9" alone sends
                # people hunting a code that never existed.
                signum = exit_code - 128
                try:
                    name = signal.Signals(signum).name
                except ValueError:
                    name = f"SIG{signum}"
                hint = (f" (shell: 128+{signum} — the inner "
                        f"command may have died by signal "
                        f"{signum} ({name}); a signal death the "
                        f"shell execs directly is expect_exit "
                        f"{-signum})")
            failures.append(
                f"exit code {exit_code}, want {expect}{hint}")
            # The exit code alone hides the cause a newcomer needs
            # ("No module named pytest" sat only in the bundle
            # tail). Quote the last output line — from the already
            # secret-scrubbed evidence tail, control/bidi chars
            # stripped so output cannot forge a verdict line,
            # bounded — stderr first, where errors live.
            for stream_name in ("stderr", "stdout"):
                lines = [line.strip() for line in
                         (evidence.get(stream_name) or "")
                         .splitlines() if line.strip()]
                if not lines:
                    continue
                cause = "".join(
                    ch if ch.isprintable() else " "
                    for ch in lines[-1])[:200].strip()
                if cause and cause not in failures[-1] \
                        and "not found" not in cause:
                    failures[-1] += (
                        f"; last {stream_name} line: {cause}")
                    # The template's `-m pytest` on a box whose
                    # interpreter has no pytest: the cause alone
                    # does not say which interpreter to fix, and
                    # a hardcoded `python3 -m pip` is the Store
                    # stub on Windows -- name the interpreter
                    # the command itself called.
                    missing_mod = re.search(
                        r"No module named ['\"]?"
                        r"([A-Za-z_][\w.]*)", cause)
                    if missing_mod:
                        failures[-1] += (
                            f"; install the package providing "
                            f"{missing_mod.group(1)!r} for the "
                            f"interpreter the command calls (e.g. "
                            f"`{_pip_hint_interpreter(command)}"
                            f" -m pip install "
                            f"{missing_mod.group(1).split('.')[0]}` "
                            f"inside its venv), or point the command "
                            f"at the venv interpreter -- command "
                            f"checks run in a fresh shell, so venv "
                            f"activation does not carry over")
                break
    for stream_name in ("stdout", "stderr"):
        # One normalized-haystack cache per stream, shared by
        # every needle on it (see _stream_contains).
        stream_cache: dict = {}
        for needle in _as_list(check.get(f"{stream_name}_contains")):
            if not isinstance(needle, str) \
                    or not _search_norm(
                        _visible_stream_text(needle)).strip():
                # A colour-code-only (or OSC-payload-only, or
                # concealed) needle has no visible characters:
                # contains would prove only that output carried
                # an invisible sequence.
                failures.append(
                    f"invalid {stream_name}_contains needle "
                    f"{needle!r}: must be a non-empty string "
                    f"with visible characters")
            elif not _stream_contains(
                    (texts[stream_name], tails[stream_name]), needle,
                    _cache=stream_cache):
                if sinks[stream_name]["truncated"]:
                    note = (f" (searched first "
                            f"{_CAPTURE_CAP // (1024*1024)}MB and last "
                            f"{_TAIL_CAP // 1024}KB tail of "
                            f"{snapshot[stream_name][2]} bytes)")
                elif incomplete[stream_name]:
                    note = (f" (stream never reached EOF; searched "
                            f"the {snapshot[stream_name][2]} bytes "
                            f"captured before the verdict)")
                else:
                    note = ""
                # The classic fresh-user stumble: unittest (and
                # most CLIs) print their summary to stderr, so a
                # stdout_contains needle FAILs on passing work
                # with no hint why. If the needle is sitting in
                # the other stream, name the fix.
                other = "stderr" if stream_name == "stdout" \
                    else "stdout"
                if _stream_contains(
                        (texts[other], tails[other]), needle):
                    note += (f" (it is in {other} -- use "
                             f"{other}_contains for output on "
                             f"{other}, e.g. unittest's summary; "
                             f"the streams are searched "
                             f"separately)")
                failures.append(
                    f"{stream_name} does not contain {needle!r}{note}")
        for needle in _as_list(
                check.get(f"{stream_name}_not_contains")):
            if not isinstance(needle, str) \
                    or not _forbidden_norm(needle).strip():
                # A colour-code-only forbidden needle normalized
                # to nothing and PASSed any output: its absence
                # proves nothing.
                failures.append(
                    f"invalid {stream_name}_not_contains needle "
                    f"{needle!r}: must be a non-empty string "
                    f"with visible characters")
            elif _stream_contains(
                    (texts[stream_name], tails[stream_name]), needle,
                    forbidden=True, _cache=stream_cache):
                failures.append(
                    f"{stream_name} contains forbidden {needle!r}")
            elif snapshot[stream_name][3]:
                # Absence from the searched head+tail is not
                # absence from the stream: the forbidden text
                # could sit in the drained middle (or past the
                # captured prefix of a stream that never reached
                # EOF). Fail as unverifiable, never PASS on a
                # prefix.
                if incomplete[stream_name] \
                        and not sinks[stream_name]["truncated"]:
                    why = (f"{stream_name} never reached EOF "
                           f"({snapshot[stream_name][2]} bytes "
                           f"captured; a leftover process still "
                           f"holds it open)")
                else:
                    why = (f"{stream_name} was truncated "
                           f"({snapshot[stream_name][2]} bytes, "
                           f"searched first "
                           f"{_CAPTURE_CAP // (1024 * 1024)}MB and "
                           f"last {_TAIL_CAP // 1024}KB tail); "
                           f"reduce the output (quiet flags) so "
                           f"the whole stream is searched")
                failures.append(
                    f"{stream_name}_not_contains {needle!r} cannot "
                    f"be verified: {why}")
    # Test-count bounds (opt-in): counts always recorded when the
    # runner printed a summary, so the receipt shows how many tests
    # actually ran even when the claim only asserted exit code.
    # From a truncated / never-EOF stream they are not recorded at
    # all: the summary in the searched prefix may not be the last
    # one (a failing summary past the cap used to leave the
    # receipt showing the prefix's "100 passed"), and a summary in
    # the unsearched tail is not the searched text either.
    tests, ambiguous = _parse_test_counts_detailed(
        texts["stdout"], texts["stderr"])
    partial_streams = [name for name in ("stdout", "stderr")
                       if snapshot[name][3]]
    if partial_streams:
        evidence["tests"] = None
        evidence["tests_partial_output"] = True
        if ambiguous:
            evidence["tests_ambiguous"] = True
    elif tests is not None:
        evidence["tests"] = tests
    elif ambiguous:
        evidence["tests"] = None
        evidence["tests_ambiguous"] = True
    min_passed = check.get("min_tests_passed")
    max_skipped = check.get("max_tests_skipped")
    if min_passed is not None or max_skipped is not None:
        for field_name, value, floor in (
                ("min_tests_passed", min_passed, 1),
                ("max_tests_skipped", max_skipped, 0)):
            if value is not None and (isinstance(value, bool)
                                      or not isinstance(value, int)
                                      or value < floor):
                failures.append(
                    f"invalid {field_name} {value!r}: must be an "
                    f"integer >= {floor}")
                min_passed = max_skipped = None
                break
    if min_passed is not None or max_skipped is not None:
        from .provenance import (classify_test_provenance,
                                 summary_runner_mismatch)
        from .strength import command_assessment
        provenance = classify_test_provenance(
            check, cwd, env, _parse_test_counts)
        evidence["tests_provenance"] = provenance["status"]
        if check.get("expect_runner") is not None:
            evidence["expect_runner"] = check["expect_runner"]
        if provenance["literal"]:
            # A summary-shaped literal printed by the command, a
            # wrapper script, a Makefile recipe or a package
            # script is self-printed in every provenance tier:
            # `sleep 0; echo '99 passed in 0.01s'` beside a real
            # runner does not launder it.
            evidence["tests"] = None
            failures.append(provenance["failure"])
        elif command_assessment(check).get("trivial") \
                and check.get("expect_runner") != "custom":
            # A trivial printer (echo/printf/cat/inline print) can
            # emit a perfect summary without running any test:
            # `echo '99 passed'` satisfied min_tests_passed 99.
            # Bounds exist to prove a suite ran, so a command
            # that only prints cannot verify them. Declared
            # custom is the explicit trust tier and is exempt
            # here; the literal scan above still binds it.
            evidence["tests"] = None
            evidence["tests_provenance"] = "unverified"
            failures.append(
                "command only prints (echo/printf/cat/inline "
                "print), so its test-count summary is "
                "self-printed and min_tests_passed/"
                "max_tests_skipped cannot be verified; run the "
                "real test runner")
        elif partial_streams:
            # Only the first _CAPTURE_CAP bytes per stream are
            # searched, and a never-EOF stream is a prefix of
            # unknown length. A summary-shaped line in that
            # prefix is not the last summary when the real one
            # sits past the cap behind megabytes of padding, so
            # counts from a partial stream cannot verify bounds.
            evidence["tests"] = None
            failures.append(
                f"command output was truncated or incomplete "
                f"({'/'.join(partial_streams)}: over "
                f"{_CAPTURE_CAP // (1024 * 1024)}MB searched or "
                f"never reached EOF), so "
                f"min_tests_passed/max_tests_skipped cannot be "
                f"verified from a prefix; reduce the output "
                f"(quiet flags) or split the suite")
        elif ambiguous:
            failures.append(
                "test-count summaries on stdout and stderr "
                "disagree, so min_tests_passed/max_tests_skipped "
                "cannot be verified (their interleaving is "
                "unrecoverable; run one suite per check, or merge "
                "the streams with 2>&1 so the last summary is "
                "unambiguous)")
        elif tests is None:
            evidence["tests"] = None
            failures.append(
                "no test-count summary found in command output, so "
                "min_tests_passed/max_tests_skipped cannot be "
                "verified (supported summaries: pytest, unittest, "
                "jest, vitest, cargo, mocha, dotnet, phpunit, "
                "rspec, node, deno, surefire, nextest, playwright, "
                "exunit, minitest, crystal, flutter, testthat, "
                "scalatest, vstest, bun, junit-platform, pest, "
                "go (-v), gotestsum, gtest, catch2, doctest, "
                "cucumber, "
                "busted, testng, jasmine, robot, meson, "
                "autotools, ginkgo, trial, behave, forge, ctest, "
                "bazel, tap "
                "— run one suite per "
                "check with its summary enabled)")
        else:
            if min_passed is not None and tests["passed"] < min_passed:
                failures.append(
                    f"only {tests['passed']} test(s) passed "
                    f"({tests['failed']} failed, {tests['skipped']} "
                    f"skipped, {tests['runner']}), want "
                    f"min_tests_passed {min_passed}: exit 0 with too "
                    f"few tests is not proof the suite ran")
            if max_skipped is not None \
                    and tests["skipped"] > max_skipped:
                failures.append(
                    f"{tests['skipped']} test(s) skipped "
                    f"({tests['runner']}), want max_tests_skipped "
                    f"{max_skipped}: skipped tests prove nothing")
            if expect == 0 and tests["failed"]:
                failures.append(
                    f"test summary reports {tests['failed']} failed "
                    f"test(s) ({tests['runner']}) despite exit code "
                    f"{exit_code}")
        if not provenance["literal"] and not (
                command_assessment(check).get("trivial")
                and check.get("expect_runner") != "custom"):
            if provenance["failure"]:
                failures.append(provenance["failure"])
            elif tests is not None and not partial_streams \
                    and not ambiguous \
                    and summary_runner_mismatch(
                        provenance["identified"],
                        tests["runner"]):
                evidence["tests_provenance"] = "unverified"
                failures.append(
                    f"test summary runner '{tests['runner']}' "
                    f"does not match the identified runner "
                    f"({', '.join(sorted(provenance['identified']))}), "
                    f"so min_tests_passed/max_tests_skipped "
                    f"cannot be verified from a summary another "
                    f"program printed")
    # A needle may itself be an env value quoted back in a failure.
    return evidence, [_scrub_secret_values(f, env_secrets)
                      for f in failures]


# --------------------------------------------------------------- image ---

def _image_dimensions(path: str):
    """(width, height, format) display dimensions, or None.

    Headers are parsed directly (PNG/JPEG/GIF/BMP/WebP/SVG/TIFF, EXIF
    orientation applied) so dimension checks work without ffmpeg;
    AVIF/HEIF and anything unrecognized fall back to ffprobe, but only
    for actual image codecs/containers: a video file renamed .png
    must not pass as an image on its stream dimensions."""
    from .visual import IMAGE_CODECS, image_dimensions
    header = image_dimensions(path)
    if header and header["width"] and header["height"]:
        return header["width"], header["height"], header["format"]
    if header and header["format"] not in ("avif", "heif"):
        # Recognized header with zero dims is corrupt, not a reason to
        # go shopping for friendlier numbers from ffprobe.
        return 0, 0, header["format"]
    try:
        probe = _ffprobe(path)
    except Exception:
        probe = None
    if probe:
        videos = [s for s in probe.get("streams", [])
                  if s.get("codec_type") == "video"]
        # Animated AVIF/HEIF: prefer the sequence stream over the
        # primary still (same dims, honest frame count downstream).
        chosen = None
        for stream in videos:
            try:
                frames = int(stream.get("nb_frames") or 0)
            except (TypeError, ValueError):
                frames = 0
            if stream.get("codec_name") in ("av1", "hevc") and frames > 1:
                chosen = stream
                break
        if chosen is None and videos:
            chosen = next(
                (s for s in videos
                 if not (s.get("disposition") or {}).get("attached_pic")),
                videos[0])
        if chosen is not None:
            codec = chosen.get("codec_name", "unknown")
            if header and header["format"] in ("avif", "heif"):
                # Codec is content, brand is a claim: AV1 under a
                # generic mif1 (or lying heic) brand is AVIF,
                # HEVC under mif1/avif is HEIF.
                fmt = {"av1": "avif", "hevc": "heif"}.get(
                    codec, header["format"])
            elif codec in IMAGE_CODECS:
                from .visual import CODEC_FORMATS
                fmt = CODEC_FORMATS.get(codec, codec)
            else:
                return None  # video/audio codec: not image evidence
            width = int(chosen.get("width", 0) or 0)
            height = int(chosen.get("height", 0) or 0)
            width, height = _display_dimensions(chosen, width, height)
            return width, height, fmt
    if header:  # avif/heif brand but ffprobe could not read dims
        return 0, 0, header["format"]
    return None


def _image_stdev(path: str):
    """Alpha-aware flatness stdev of the least-blank sampled frame.

    ~0 means blank on both black and white backdrops (a fully
    transparent image is blank however colourful its hidden RGB; an
    alpha-only drawing is not). Animated images are sampled across
    their duration. None when the image cannot be decoded (missing
    ffmpeg, corrupt/truncated, over 100 megapixels, not an image)."""
    from .visual import image_metrics
    try:
        decoded = image_metrics(path)
    except Exception:
        return None
    if not decoded["ok"] or not decoded["metrics"]:
        return None
    return decoded["metrics"]["stdev"]


# Known image extensions -> the format the bytes must actually be.
# A PNG named photo.jpg passed every dimension/blank gate while
# breaking every downstream consumer that trusts the extension
# (and a url capture writes PNG bytes whatever path it is given).
# Unknown/absent extensions are not judged: format is recorded.
_IMAGE_EXT_FORMATS = {
    ".png": "png", ".apng": "png", ".jpg": "jpeg", ".jpeg": "jpeg",
    ".jfif": "jpeg", ".jpe": "jpeg", ".jfi": "jpeg",
    ".pjpeg": "jpeg", ".pjp": "jpeg", ".mpo": "jpeg",
    ".gif": "gif", ".webp": "webp",
    ".bmp": "bmp", ".dib": "bmp", ".svg": "svg", ".svgz": "svg",
    ".tif": "tiff", ".tiff": "tiff", ".ico": "ico", ".cur": "cur",
    ".jng": "jng",
    ".avif": "avif", ".avifs": "avif", ".heic": "heif",
    ".heif": "heif", ".heics": "heif", ".heifs": "heif",
    ".hif": "heif",
    ".jp2": "jpeg2000", ".jxl": "jpegxl", ".tga": "tga",
    ".ppm": "ppm", ".pgm": "pgm", ".pbm": "pbm", ".pam": "pam",
    ".exr": "exr", ".hdr": "hdr", ".qoi": "qoi", ".pcx": "pcx",
    ".xbm": "xbm", ".xpm": "xpm", ".dds": "dds",
    # Supported formats whose extensions were unmapped: PNG bytes
    # named .jls/.sgi/.ras/.j2k passed every gate (the real files
    # decode and record jpegls/sgi/sunrast/jpeg2000).
    ".jls": "jpegls",
    ".sgi": "sgi", ".rgb": "sgi", ".rgba": "sgi", ".bw": "sgi",
    ".ras": "sunrast", ".sun": "sunrast", ".sr": "sunrast",
    ".j2k": "jpeg2000", ".j2c": "jpeg2000", ".jpf": "jpeg2000",
    ".jpx": "jpeg2000", ".jpm": "jpeg2000",
    ".targa": "tga",
}
# .pnm is the family name: any PNM raster format satisfies it.
_IMAGE_EXT_FAMILIES = {".pnm": ("ppm", "pgm", "pbm", "pam")}


def _format_extension_mismatch(path: str, fmt) -> str | None:
    """Failure text when a known image extension lies about format."""
    ext = os.path.splitext(path)[1].lower()
    want = _IMAGE_EXT_FORMATS.get(ext)
    if want is None:
        family = _IMAGE_EXT_FAMILIES.get(ext)
        if family is None or not fmt or fmt in family:
            return None
        return (f"image format is {fmt} but the file is named {ext} "
                f"({path}); rename it to match its actual format or "
                f"convert it — extension-trusting consumers would "
                f"read the wrong format")
    if not fmt:
        return None
    if fmt == want == "svg" and ext in (".svg", ".svgz"):
        # .svgz is gzipped SVG and .svg is not: the decoder
        # sniffs either, extension-trusting servers/consumers
        # (Content-Encoding, unzip) do not.
        try:
            with open(path, "rb") as fh:
                gzipped = fh.read(2) == b"\x1f\x8b"
        except OSError:
            gzipped = ext == ".svgz"
        if gzipped != (ext == ".svgz"):
            return (f"image format is svg but the file is named "
                    f"{ext} and is {'gzipped' if gzipped else 'not gzipped'} "
                    f"({path}); .svgz must be gzipped SVG and .svg "
                    f"must not be")
        return None
    if fmt == want:
        return None
    return (f"image format is {fmt} but the file is named {ext} "
            f"({path}); rename it to match its actual format or "
            f"convert it — extension-trusting consumers would "
            f"read the wrong format")


_SVG_ACTIVE = re.compile(
    # An optional namespace prefix does not change the element:
    # <s:script> with s bound to the SVG namespace is a script
    # element to an XML parser, whatever the prefix is called.
    r"<\s*(?:[\w.-]+:)?(?:script|foreignobject|handler|listener)\b"
    # SMIL animation is active content the decoder does not
    # sample: librsvg renders one arbitrary state while a browser
    # plays the timeline, and <set>/<animate> can retarget href
    # at an external file after load. Animated raster evidence
    # (GIF/APNG/WebP) is sampled across its duration; SMIL cannot
    # be, so it fails like script instead of passing on one state.
    r"|<\s*(?:[\w.-]+:)?(?:animate|animatetransform|animatemotion"
    r"|animatecolor|set|mpath)\b"
    r"|(?<![-\w])(?:[\w.-]+:)?on[a-z]+\s*="
    r"|(?:href|src)\s*=\s*[\"']\s*javascript:"
    r"|<\s*(?:[\w.-]+:)?(?:image|use|feimage)\b[^>]*?"
    r"(?:xlink:href|href|src|srcset)\s*=\s*[\"']\s*"
    r"(?!#|data:image/)[^\"']"
    r"|@import\b"
    r"|url\(\s*[\"']?\s*(?!#|data:)"
    # An xml-stylesheet PI fetches CSS a browser applies and the
    # decoder does not; a DOCTYPE internal subset defines the
    # entities attribute values then expand from, hiding the
    # real href scheme from any literal scan.
    r"|<\?\s*xml-stylesheet\b[^>]*?(?:href)\s*=\s*[\"']\s*"
    r"(?!#|data:)[^\"']"
    r"|<!DOCTYPE[^>\[]*\["
    r"|<!ENTITY\b",
    re.IGNORECASE)

_SVG_HREF_VALUE = re.compile(
    r"(?:href|src)\s*=\s*([\"'])(.*?)\1",
    re.IGNORECASE | re.DOTALL)

# CSS animation/interaction is SMIL by another name: the decoder
# renders the first state, a browser plays @keyframes or restyles
# on :hover, so the judged pixels are one arbitrary frame.
_SVG_CSS_ACTIVE = re.compile(
    r"@keyframes\b|\banimation(?:-name)?\s*:|"
    r":(?:hover|focus|active|target)\b",
    re.IGNORECASE)

_SVG_NESTED_DATA = re.compile(
    r"data:image/svg\+xml(?:;[^,\"'() ]*)?,"
    r"([A-Za-z0-9+/=%_.\-~!$&*+,;:@]+)",
    re.IGNORECASE)

_SVG_STYLE_BLOCK = re.compile(
    r"<\s*(?:[\w.-]+:)?style\b[^>]*>(.*?)</\s*(?:[\w.-]+:)?style\s*>"
    r"|\bstyle\s*=\s*\"([^\"]*)\"|\bstyle\s*=\s*'([^']*)'",
    re.IGNORECASE | re.DOTALL)

_SVG_CSS_URL_EXTERNAL = re.compile(
    r"url\(\s*[\"']?\s*(?!#|data:)", re.IGNORECASE)


def _css_unescape(text: str) -> str:
    """CSS escape decoding: \\69mport, @keyfr\\61mes, \\75rl(...).

    A browser's CSS parser unescapes identifiers before matching
    @import/@keyframes/animation/:hover/url, so the literal scan
    passed every escaped spelling while the bundle copy fetched
    or animated in a browser."""
    def repl(match):
        if match.group(1):
            code = int(match.group(1), 16)
            return chr(code) if 0 < code <= 0x10FFFF else "\ufffd"
        return match.group(2)
    return re.sub(r"\\(?:([0-9a-fA-F]{1,6})[ \t\r\n\f]?|(.))",
                  repl, text, flags=re.DOTALL)


def _svg_text_active(text: str, depth: int = 0) -> bool:
    """Active-content scan over one SVG text (see caller)."""
    import base64 as _base64
    import html as _html
    import urllib.parse as _urlparse
    if _SVG_ACTIVE.search(text):
        return True
    decoded = _html.unescape(text)
    # @import with an entity in the keyword is legal XML inside
    # <style> and live CSS once parsed; same for CSS animation.
    if "@import" in decoded.lower() \
            or _SVG_CSS_ACTIVE.search(decoded):
        return True
    # CSS escapes are the same trick without entities, but only
    # inside CSS contexts (<style> bodies, style attributes):
    # unescape those and re-scan, so a benign backslash in text
    # content is not judged as CSS.
    for match in _SVG_STYLE_BLOCK.finditer(decoded):
        css = _css_unescape(next(
            group for group in match.groups() if group is not None))
        if "@import" in css.lower() \
                or _SVG_CSS_ACTIVE.search(css) \
                or _SVG_CSS_URL_EXTERNAL.search(css):
            return True
    nested_values = []
    for match in _SVG_HREF_VALUE.finditer(text):
        value = _html.unescape(match.group(2))
        value = re.sub(r"[\t\r\n]", "", value)
        # Browsers strip leading C0 controls + space from URLs
        # before scheme matching, so "\x01javascript:..." still
        # executes. strip(" \x00-\x20") was a character SET
        # (space, NUL, '-', 'x', '2', '0'), not a range, and let
        # every other control character through.
        value = value.lstrip(
            "".join(chr(code) for code in range(0x21)))
        if value.lower().startswith(
                ("javascript:", "vbscript:", "data:text/html",
                 "data:application/xhtml+xml",
                 "data:text/javascript")):
            return True
        if value.lower().startswith("data:image/svg+xml"):
            nested_values.append(value)
    if depth >= 32:
        # Nesting shrinks every level (the inner document is
        # contained in the outer), so depth is naturally bounded;
        # past the cap the scan cannot vouch for the innermost
        # document, which is itself a failure. The old cap of 2
        # passed script three data-URIs deep.
        return bool(nested_values) or bool(
            _SVG_NESTED_DATA.search(text))
    # A nested data:image/svg+xml is a whole SVG document: scan
    # what it carries, not just that it is inline. A clean nested
    # icon still passes. href/src values are the exact payload
    # (percent-encoded payloads carry '.'/':' the regex form
    # stopped at, truncating the scan before the script); the
    # regex form covers style url(data:...) contexts.
    payloads = []
    for value in nested_values:
        head, sep, payload = value.partition(",")
        if sep:
            payloads.append((";base64" in head.lower(), payload))
    for match in _SVG_NESTED_DATA.finditer(text):
        payloads.append(
            (";base64" in match.group(0).split(",", 1)[0].lower(),
             match.group(1)))
    for is_base64, payload in dict.fromkeys(payloads):
        payload = payload.strip()
        if len(payload) > 4 * 1024 * 1024:
            return True
        try:
            if is_base64:
                nested = _base64.b64decode(
                    re.sub(r"\s", "", payload),
                    validate=False).decode("utf-8", "ignore")
            else:
                nested = _urlparse.unquote(payload)
        except Exception:
            return True
        if _svg_text_active(nested, depth + 1):
            return True
    return False


def _svg_active_content(path: str) -> bool:
    """True when an SVG carries script/handlers/external refs.

    ffmpeg renders none of that (external images decode blank,
    script never runs), so the pixels judged are not what a
    browser shows from the bundle copy — and the bundle copy
    would execute the script / fetch the external file when
    opened. Evidence must be self-contained: inline assets as
    data: URIs and drop script. Streamed with overlap so a tag
    split across chunks (or parked past a head cap) still counts;
    comments are not stripped, so a commented-out script also
    fails — remove it, it is not evidence either way.

    Attribute values are entity-decoded before the scheme check:
    entities are legal in XML attribute values and browsers
    decode them, so href="java&#115;cript:..." and a tab entity
    inside the scheme (browsers strip tab/newline from URLs)
    passed the literal regex while still executing on click.
    The overlap tail is wide enough that a value padded with
    entities/space past a chunk boundary still counts.
    """
    tail = ""
    try:
        # A gzipped .svgz is still an SVG document: scanning the
        # compressed bytes saw no script in a script-carrying
        # svgz, which passed and would run from the bundle copy.
        with open(path, "rb") as probe_fh:
            gzipped = probe_fh.read(2) == b"\x1f\x8b"
        if gzipped:
            import gzip as _gzip
            fh = _gzip.open(path, "rb")
        else:
            fh = open(path, "rb")
        with fh:
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    return False
                text = tail + chunk.decode("utf-8", "ignore")
                if _svg_text_active(text):
                    return True
                tail = text[-262144:]
    except (OSError, EOFError):
        return False



def _image_structure_failure(path: str, fmt) -> str | None:
    """Failure text for structure the decoder does not judge.

    A PNG chunk CRC mismatch (ffmpeg ignores CRCs: corrupt
    IHDR/IDAT/tEXt passed) and a multi-page TIFF (ffmpeg decodes
    page 1 only: page 2 was invisible to image/diff/baseline)
    are not whole-file evidence however clean the judged pixels
    look; neither is APNG/WebP structure viewers reject or
    ignore while ffmpeg decodes it, a PNG IDAT stream ending
    early, or a missing JPEG/GIF/PNG terminator. Shared by
    image, diff sides, and screenshot baseline."""
    if fmt == "png":
        from .visual import png_crc_error
        chunk = png_crc_error(path)
        if chunk:
            return (f"png chunk {chunk} has a corrupt CRC "
                    f"({path}); the bytes are not what the writer "
                    f"wrote — re-export the image")
    if fmt == "tiff":
        from .visual import image_dimensions
        header = image_dimensions(path)
        pages = (header or {}).get("pages") or 1
        if pages > 1:
            return (f"multi-page tiff ({pages} pages, {path}); "
                    f"the decoder judges the first page only, so "
                    f"the other pages are unjudged evidence — "
                    f"export the page you mean as a single image")
    if fmt in ("png", "webp", "jpeg", "gif"):
        # Container structure viewers judge but ffmpeg does
        # not: APNG acTL/fcTL disagreement, WebP VP8X flag/chunk
        # disagreement, a PNG IDAT zlib stream ending early,
        # missing JPEG EOI / GIF trailer / PNG IEND. The judged
        # pixels were not the viewer-visible whole image.
        from .visual import image_structure_error
        structure = image_structure_error(path, fmt)
        if structure:
            return f"{structure} ({path})"
    return None



def _aesthetic_failures(check, metrics, noun):
    """Claimed aesthetic-richness floors vs measured metrics."""
    failures = []
    if not isinstance(metrics, dict):
        if any(check.get(f) is not None for f in AESTHETIC_FIELDS):
            failures.append(
                f"could not measure aesthetic richness for {noun} "
                "(palette/subject/composition/hierarchy/texture)")
        return failures
    for field_name, metric, _lo, _hi, _integer, label in \
            AESTHETIC_BOUNDS:
        floor = check.get(field_name)
        if floor is None:
            continue
        actual = metrics.get(metric)
        if actual is None or actual < floor:
            failures.append(
                f"{noun} {label} {actual} < min {floor} "
                f"(aesthetic richness "
                f"{metrics.get('aesthetic_richness_score')}/100; "
                "richen the palette/subject/composition or "
                "lower the claimed floor to the viewed artifact)")
    return failures


def _check_image(check, base_dir, bundle_dir):
    path = _resolve(check["path"], base_dir)
    evidence = {"path": path, "exists": os.path.isfile(path)}
    if not evidence["exists"]:
        return evidence, [f"image does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    from .visual import MAX_IMAGE_BYTES
    if evidence["bytes"] > MAX_IMAGE_BYTES:
        # Same 64MiB proof cap as screenshot/baseline: a valid
        # PNG carrying a 65MiB tEXt chunk PASSed and was copied
        # into the bundle whole. Fail before hashing/decoding/
        # copying -- ancillary payload (tEXt/iTXt/zTXt, EXIF,
        # XMP) is not proof, and hashing gigabytes to refuse
        # them would be its own denial of service.
        return evidence, [
            f"image is {evidence['bytes']} bytes, over the "
            f"{MAX_IMAGE_BYTES // (1024 * 1024)}MiB image limit; "
            f"strip ancillary chunks (tEXt/iTXt/EXIF/XMP) or "
            f"shrink the image"]
    evidence["sha256"] = _sha256(path)
    from .visual import (MAX_IMAGE_PIXELS, _metrics_look_blank,
                         image_dimensions, image_generator_metadata,
                         image_metrics)
    generator = image_generator_metadata(path)
    if generator:
        evidence["generator_metadata"] = generator
    header = image_dimensions(path)
    dims = _image_dimensions(path)
    failures = []
    if dims is None:
        # Formats without a parsed header (TGA/PPM/QOI/JXL/...)
        # get dimensions from ffprobe only: with ffprobe off PATH
        # a valid file read as "corrupt" (loop304). Name the tool.
        if not safe_which("ffprobe"):
            failures.append(
                f"could not read image dimensions: ffprobe is "
                f"missing (install FFmpeg) and this format's "
                f"dimensions are not in a header showproof parses "
                f"directly: {path}")
        else:
            failures.append(f"could not read image dimensions (corrupt, "
                            f"unsupported format, or not an image): {path}")
        width = height = 0
    else:
        width, height, fmt = dims
        evidence.update({"width": width, "height": height, "format": fmt})
        if header:
            if header["orientation"] != 1:
                evidence["orientation"] = header["orientation"]
                evidence["stored_width"] = header["stored_width"]
                evidence["stored_height"] = header["stored_height"]
            evidence["animated"] = header["animated"]
            if header.get("pages"):
                evidence["pages"] = header["pages"]
        if not width or not height:
            if fmt in ("avif", "heif") and not safe_which("ffprobe"):
                # AVIF/HEIF dimensions live in boxes only ffprobe
                # reads here; missing tool, not a corrupt file.
                failures.append(
                    f"could not read {fmt} image dimensions: "
                    f"ffprobe is missing (install FFmpeg): {path}")
            else:
                failures.append(f"image has zero/unreadable dimensions "
                                f"(corrupt or unsupported format): {path}")
        elif width * height > MAX_IMAGE_PIXELS:
            failures.append(
                f"image is {width}x{height} (over "
                f"{MAX_IMAGE_PIXELS // 1_000_000} megapixels); too large "
                f"to decode safely, downscale it first")
        mismatch = _format_extension_mismatch(path, fmt)
        if mismatch:
            failures.append(mismatch)
        from .visual import trailing_data_bytes
        trailing = trailing_data_bytes(path, fmt)
        if trailing:
            # Appended script/zip/second image: the decoder stops
            # at the logical end and judges clean pixels while
            # the bundle copy is a polyglot.
            evidence["trailing_bytes"] = trailing
            failures.append(
                f"image has {trailing} bytes of trailing data "
                f"after the {fmt} logical end (appended "
                f"script/archive/second image); the judged pixels "
                f"are not the whole file — strip the trailing data")
        from .visual import leading_data_bytes
        leading = leading_data_bytes(path, fmt)
        if leading:
            # Prefix script/archive: JPEG/GIF/JPEG2000 decoders
            # scan forward for the signature and judge clean
            # pixels while the bundle copy is a polyglot a
            # browser sniffs as HTML (the trailing gate's mirror).
            evidence["leading_bytes"] = leading
            failures.append(
                f"image has {leading} bytes of leading data "
                f"before the {fmt} signature (prepended "
                f"script/archive); the judged pixels are not the "
                f"whole file — strip the leading data")
        if fmt == "svg" and _svg_active_content(path):
            failures.append(
                "svg carries script, event handlers, or external "
                "references; the decoder renders none of that, so "
                "the judged pixels are not what a browser shows "
                "from the bundle copy (which would run/fetch it) "
                "— inline assets as data: URIs and remove script")
        structure = _image_structure_failure(path, fmt)
        if structure:
            failures.append(structure)
    for field_name, actual in (("width", width), ("height", height)):
        if check.get(field_name) is not None and actual != check[field_name]:
            failures.append(f"image {field_name} {actual}, "
                            f"want {check[field_name]}")
        lo, hi = check.get(f"min_{field_name}"), check.get(f"max_{field_name}")
        if lo is not None and actual < lo:
            failures.append(f"image {field_name} {actual} < min {lo}")
        if hi is not None and actual > hi:
            failures.append(f"image {field_name} {actual} > max {hi}")
    # A header is not proof: whenever ffmpeg is present the image must
    # actually decode, even with not_blank=false (a 40-byte PNG header
    # with claimed dimensions used to pass). Without ffmpeg, dimension
    # checks still work from headers and only the blank test fails.
    not_blank = check.get("not_blank", True)
    visual_qa_fields = ("no_edge_clipping", "safe_margin_px",
                        "min_contrast_ratio", "min_color_diversity",
                        "max_blank_region_ratio",
                        "max_empty_band_ratio",
                        "max_empty_top_ratio",
                        "max_empty_bottom_ratio",
                        "max_empty_left_ratio",
                        "max_empty_right_ratio",
                        "max_interior_empty_region_ratio",
                        "no_label_collisions",
                        "no_subtitle_intrusion",
                        *AESTHETIC_FIELDS)
    want_visual_qa = bool(check.get("_visual_qa")) or any(
        check.get(field_name) is not None
        for field_name in visual_qa_fields)
    if width and height and width * height <= MAX_IMAGE_PIXELS \
            and safe_which("ffmpeg"):
        decoded = image_metrics(path, visual_qa=want_visual_qa)
        evidence["animated"] = decoded["animated"]
        evidence["frames_sampled"] = decoded["frames_sampled"]
        if decoded.get("animated"):
            if decoded.get("duration"):
                evidence["animation_duration_seconds"] = round(
                    decoded["duration"], 3)
            if decoded.get("loop") is not None:
                evidence["loop"] = decoded["loop"]
        if decoded.get("frames_total"):
            # Sampled 24 of N: the receipt must not imply every
            # frame was judged (least-blank sampled frame wins).
            evidence["frames_total"] = decoded["frames_total"]
        if decoded.get("frames"):
            # The size blank metrics actually ran at (area-averaged
            # downscale), like the diff check's sampled_dimensions.
            evidence["sampled_dimensions"] = [
                decoded["frames"][0][0], decoded["frames"][0][1]]
        evidence["decodable"] = decoded["ok"]
        # Colour-rendering metadata is recorded, not applied:
        # blank metrics judge raw pixels, a colour-managed viewer
        # applies gamma/ICC (an extreme gAMA can flatten midtone
        # content the raw pixels call visible). The signature in
        # the receipt makes that gap visible instead of silent.
        if decoded.get("sample_aspect_ratio") not in (
                None, [1, 1]):
            # Non-square pixels: displayed shape is not
            # width/height (PNG pHYs, JFIF density, ...).
            evidence["sample_aspect_ratio"] = decoded[
                "sample_aspect_ratio"]
        from .visual import _color_profile_signature
        signature = _color_profile_signature(path)
        if signature is not None:
            evidence["color_profile"] = {
                "family": signature[0],
                "sha256": signature[1] or None}
        from .visual import _embedded_thumbnail_signature
        thumbnail = _embedded_thumbnail_signature(path)
        if thumbnail:
            # The preview a file manager shows is not the
            # judged main image; naming its hash makes a
            # stale/blank embedded thumbnail visible.
            evidence["embedded_thumbnail_sha256"] = thumbnail
        if decoded["metrics"]:
            evidence["luma_stdev"] = decoded["metrics"]["stdev"]
            evidence["channel_range"] = \
                decoded["metrics"]["channel_range"]
            evidence["content_fraction"] = \
                decoded["metrics"]["content_fraction"]
            qa = decoded["metrics"].get("visual_qa")
            if isinstance(qa, dict):
                qa = dict(qa)
                sampled = evidence.get("sampled_dimensions") or [
                    width, height]
                margins = qa.get("content_margins_px")
                if isinstance(margins, dict) and sampled[0] \
                        and sampled[1]:
                    # Metrics run on the area-averaged judged
                    # frame; report margins in original pixels so
                    # safe_margin_px means what the claim says.
                    margins = {
                        "left": int(margins["left"] * width
                                    / sampled[0]),
                        "right": int(margins["right"] * width
                                     / sampled[0]),
                        "top": int(margins["top"] * height
                                   / sampled[1]),
                        "bottom": int(margins["bottom"] * height
                                      / sampled[1]),
                    }
                    qa["content_margins_px"] = margins
                    qa["content_margin_px"] = min(margins.values())
                comp_margins = qa.get("composition_margins_px")
                if isinstance(comp_margins, dict) and sampled[0] \
                        and sampled[1]:
                    qa["composition_margins_px"] = {
                        "left": int(comp_margins["left"] * width
                                    / sampled[0]),
                        "right": int(comp_margins["right"] * width
                                     / sampled[0]),
                        "top": int(comp_margins["top"] * height
                                   / sampled[1]),
                        "bottom": int(comp_margins["bottom"] * height
                                      / sampled[1]),
                    }
                bbox = qa.get("composition_bbox_px")
                if isinstance(bbox, dict) and sampled[0] \
                        and sampled[1]:
                    qa["composition_bbox_px"] = {
                        "x": int(bbox["x"] * width / sampled[0]),
                        "y": int(bbox["y"] * height / sampled[1]),
                        "width": int(bbox["width"] * width
                                     / sampled[0]),
                        "height": int(bbox["height"] * height
                                      / sampled[1]),
                    }
                interior = qa.get(
                    "interior_empty_region_bbox_px")
                if isinstance(interior, dict) and sampled[0] \
                        and sampled[1]:
                    qa["interior_empty_region_bbox_px"] = {
                        "x": int(interior["x"] * width / sampled[0]),
                        "y": int(interior["y"] * height
                                 / sampled[1]),
                        "width": int(interior["width"] * width
                                     / sampled[0]),
                        "height": int(interior["height"] * height
                                      / sampled[1]),
                    }
                evidence["visual_qa"] = qa
            if decoded["metrics"].get("pattern_kind"):
                evidence["pattern_kind"] = \
                    decoded["metrics"]["pattern_kind"]
        if not decoded["ok"]:
            if decoded.get("error_kind") == "unsupported" and not not_blank:
                # This ffmpeg lacks the decoder (e.g. SVG without
                # librsvg); the file may be fine. Recorded, not hidden.
                evidence["decode_unverified"] = decoded.get("error")
            else:
                failures.append(
                    f"could not decode image (truncated/corrupt or "
                    f"unsupported): {decoded.get('error', path)}")
        elif not_blank:
            metrics = decoded["metrics"]
            min_stdev = check.get("min_stdev", 2.0)
            if metrics.get("pattern_kind"):
                # Noise / SMPTE bars / checkerboard clear every
                # blank gate (high stdev, full content fraction)
                # while picturing nothing: a test pattern is not
                # visual evidence of the claimed picture. A
                # deliverable that really is a pattern/texture
                # can claim not_blank: false with dimensions.
                failures.append(
                    f"image looks like a test pattern "
                    f"({metrics['pattern_kind']}), not picture "
                    f"content: stdev {metrics['stdev']}, content "
                    f"fraction {metrics['content_fraction']} "
                    f"(sampled {decoded['frames_sampled']} "
                    f"frame(s)); ship the real picture (a "
                    f"pattern deliverable needs a file/hash "
                    f"check, not visual evidence)")
            elif _metrics_look_blank(metrics, min_stdev):
                # Stdev alone passed near-blank evidence: a
                # 245->255 gradient, +-4 noise, white-on-248, a
                # single pixel in 100x100, a lone spinner ring.
                failures.append(
                    f"image looks blank/flat: stdev "
                    f"{metrics['stdev']} (min {min_stdev}), channel "
                    f"range {metrics['channel_range']}/255, content "
                    f"fraction {metrics['content_fraction']} "
                    f"(alpha-aware, sampled "
                    f"{decoded['frames_sampled']} frame(s))")
        if want_visual_qa and decoded["ok"]:
            qa = evidence.get("visual_qa")
            if not isinstance(qa, dict):
                failures.append(
                    "could not measure visual QA (edge clipping, "
                    "contrast, colour diversity, blank region)")
            else:
                if check.get("no_edge_clipping") is True and \
                        qa["edge_clipping_components"]:
                    failures.append(
                        "image has "
                        f"{qa['edge_clipping_components']} "
                        "label-sized foreground component(s) touching "
                        "the edge (possible clipped label/content); "
                        "add safe margin or move the content inward")
                margin = check.get("safe_margin_px")
                if margin is not None and (
                        qa["content_margin_px"] is None
                        or qa["content_margin_px"] < margin):
                    failures.append(
                        f"image content margin "
                        f"{qa['content_margin_px']}px < safe margin "
                        f"{margin}px (margins {qa['content_margins_px']})")
                contrast = check.get("min_contrast_ratio")
                if contrast is not None and \
                        qa["contrast_ratio"] < contrast:
                    failures.append(
                        f"image local contrast "
                        f"{qa['contrast_ratio']}:1 < min "
                        f"{contrast}:1 (labels/text may be unreadable)")
                diversity = check.get("min_color_diversity")
                if diversity is not None and \
                        qa["color_diversity"] < diversity:
                    failures.append(
                        f"image colour diversity "
                        f"{qa['color_diversity']} effective colours "
                        f"< min {diversity}")
                blank_ratio = check.get("max_blank_region_ratio")
                if blank_ratio is not None and \
                        qa["blank_region_ratio"] > blank_ratio:
                    failures.append(
                        f"image blank/background region "
                        f"{qa['blank_region_ratio']:.1%} > max "
                        f"{blank_ratio:.1%}")
                empty_bands = qa.get("empty_band_ratios") or {}
                for side in ("top", "bottom", "left", "right"):
                    caps = [check.get("max_empty_band_ratio"),
                            check.get(f"max_empty_{side}_ratio")]
                    actual = empty_bands.get(side)
                    for cap in caps:
                        if cap is not None and (
                                actual is None or actual > cap):
                            failures.append(
                                f"image empty {side} band "
                                f"{actual if actual is None else format(actual, '.1%')} "
                                f"> max {cap:.1%} (content bbox "
                                f"{qa.get('composition_bbox_px')}, "
                                f"composition margins "
                                f"{qa.get('composition_margins_px')}); "
                                "fit the viewport height/crop to "
                                "the content instead of shipping "
                                "dead space")
                interior_cap = check.get(
                    "max_interior_empty_region_ratio")
                if interior_cap is not None:
                    interior_ratio = qa.get(
                        "interior_empty_region_ratio")
                    if interior_ratio is None \
                            or interior_ratio > interior_cap:
                        failures.append(
                            "image largest interior empty panel "
                            f"region {interior_ratio if interior_ratio is None else format(interior_ratio, '.1%')} "
                            f"> max {interior_cap:.1%} of the "
                            "content bounding box (region "
                            f"{qa.get('interior_empty_region_bbox_px')}); "
                            "fill the panel, shrink it, or "
                            "rebalance the layout instead of "
                            "shipping a framed empty section")
                if check.get("no_label_collisions") is True and (
                        qa.get("label_collision_pairs")
                        or qa.get("label_subject_overlaps")
                        or qa.get("label_crowding_pairs")
                        or qa.get("label_merged_components")):
                    failures.append(
                        "image has possible label collisions: "
                        f"{qa.get('label_collision_pairs', 0)} "
                        "colliding pair(s), "
                        f"{qa.get('label_subject_overlaps', 0)} "
                        "label component(s) over a subject, "
                        f"{qa.get('label_crowding_pairs', 0)} "
                        "crowded pair(s), "
                        f"{qa.get('label_merged_components', 0)} "
                        "merged label component(s); separate the "
                        "labels or move them off the subject")
                failures += _aesthetic_failures(check, qa, "image")
                if check.get("no_subtitle_intrusion") is True and \
                        qa.get("subtitle_zone_crossings"):
                    failures.append(
                        "image has "
                        f"{qa['subtitle_zone_crossings']} label "
                        "component(s) crossing into the bottom "
                        "subtitle safe zone; keep labels above "
                        "the subtitle band or fully inside it")
                # Empty padding must not inflate a size claim:
                # content spanning under half the claimed
                # minimum dimension is a small picture on a
                # big canvas, not evidence at that size.
                span = qa.get("content_span_fraction") or [0, 0]
                for axis, claimed, actual, fraction in (
                        ("width", check.get("min_width"), width,
                         span[0]),
                        ("height", check.get("min_height"), height,
                         span[1])):
                    if claimed and actual and \
                            fraction * actual < claimed * 0.5:
                        failures.append(
                            f"image content spans only "
                            f"{fraction:.0%} of its {axis} "
                            f"({fraction * actual:.0f}px of "
                            f"{actual}px), under half the claimed "
                            f"min_{axis} {claimed}px; empty "
                            f"padding is inflating the size claim")
    elif not_blank:
        evidence["luma_stdev"] = None
        if not failures:
            failures.append("could not decode image to verify it is not "
                            "blank (ffmpeg missing or corrupt image)")
    if check.get("chart") is not None:
        # Chart/data-visual proof: measured bar lengths must
        # match the claimed series/data, labels/title verified
        # against the spec text (no OCR), truncated baseline
        # warned in evidence. See chart.py for honest limits.
        from .chart import chart_evidence
        chart_ev, chart_failures = chart_evidence(
            check, base_dir, path)
        evidence["chart"] = chart_ev
        failures.extend(chart_failures)
    copied = _copy_evidence(path, bundle_dir, "image")
    if copied:
        evidence["bundle_copy"] = copied
    return evidence, failures



# ---------------------------------------------------------- screenshot ---

def _friendly_request_error(message: str) -> str:
    """urllib's raw wrapping, translated into the fix.

    A first web claim against a server nobody started read
    ``request failed: <urlopen error [Errno 111] Connection
    refused>`` — true, and useless to a newcomer who does not know
    the server must already be running (showproof fetches, it does
    not start your app). Name the likely cause and next step for
    the common network failures; anything unrecognised passes
    through unchanged."""
    low = message.lower()
    if "connection refused" in low or "errno 111" in low \
            or "errno 61" in low or "winerror 10061" in low:
        return ("connection refused — nothing is listening there; "
                "start the server first (showproof fetches the "
                "page, it does not start your app), then re-run")
    if "name or service not known" in low \
            or "nodename nor servname" in low \
            or "temporary failure in name resolution" in low \
            or "getaddrinfo failed" in low:
        return ("host name does not resolve — check the url's "
                "host spelling and that DNS/network is up")
    if "timed out" in low or "timeout" in low:
        return ("request timed out — the server is too slow or "
                "not answering; check it is up, or raise the "
                "check's timeout")
    if "certificate" in low or "ssl" in low or "tls" in low:
        return (f"TLS/certificate error ({message}) — check the "
                f"certificate, or use http:// for a local dev "
                f"server")
    if "connection reset" in low or "errno 104" in low:
        return ("connection reset by the server — it closed the "
                "connection mid-request; check its logs")
    return message


def _probe_http_status(url: str, timeout: float,
                       safe_network: bool = False):
    """(status, final_url) following redirects, or (None, error).

    A styled 404/login page screenshots beautifully and is not blank,
    so pixel checks alone cannot tell it from the claimed page; the
    HTTP status can. Network errors return (None, error): Chromium
    screenshots its own error page just as happily, so the caller
    must FAIL on None rather than trust the capture. URL userinfo is
    sent as Basic auth (as Chromium would) and redacted from every
    returned string.
    """
    if "\\" in url:
        # Browser and urllib fetch different origins for backslash
        # URLs; the probe must not vouch for a different page than
        # Chromium screenshots.
        return None, "url must not contain backslashes"
    target_error = _web_target_error(url)
    if target_error:
        # host:99999 dropped its port and probed the default
        # port's 200 while Chromium shot its error page: the
        # pair composed a PASS for a page nobody claimed.
        return None, f"url target refused ({target_error})"
    clean, auth = _split_url_userinfo(url)
    headers = {"User-Agent": "showproof/0.1"}
    if auth:
        headers["Authorization"] = auth
    request = urllib.request.Request(_normalize_web_url(clean),
                                     headers=headers)
    registry: set = set()
    secret_sink: list = []
    # cookies=True: Chromium keeps cookies across the redirect
    # chain it captures, so the probe must too. Without a jar, a
    # site that sets a session cookie and redirects to /app probed
    # as final_url /login (200) while the capture landed on /app —
    # the receipt vouched for a page the shot never showed (and
    # the reverse login-wall case probed clean).
    opener = _web_opener(True, registry, cookies=True,
                         secret_sink=secret_sink,
                         safe_network=safe_network)
    # `timeout` is a total deadline here too: a redirect chain of
    # slow hops (or a header drip) reset urllib's per-read timeout
    # on every hop and held the probe for minutes.
    holder: dict = {}

    def _fetch():
        try:
            with opener.open(request, timeout=timeout) as resp:
                if _response_malformed_headers(resp):
                    holder["result"] = (
                        None, "malformed response header line; "
                        "the header block cannot be verified")
                else:
                    holder["result"] = (resp.status,
                                        _redact_url(resp.geturl()))
        except urllib.error.HTTPError as exc:
            if _response_malformed_headers(exc):
                holder["result"] = (
                    None, "malformed response header line; "
                    "the header block cannot be verified")
            else:
                holder["result"] = (exc.code,
                                    _redact_url(exc.geturl()))
        except Exception as exc:
            holder["result"] = (
                None, _friendly_request_error(
                    _scrub_url_secrets(str(exc) or repr(exc), url)))

    worker = threading.Thread(target=_fetch, daemon=True,
                              name="showproof-probe")
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        _shutdown_sockets(registry)
        worker.join(0.5)
        return None, f"HTTP probe timed out after {timeout:g}s"
    status, detail = holder["result"]
    # A redirect target echoing a credential into its path must not
    # carry it into screenshot evidence either.
    secrets = (_collect_header_secrets(headers)
               + _collect_url_secrets(url) + secret_sink)
    return status, _scrub_secret_values(detail, secrets)


_UI_SCREENSHOT_FIELDS = ("viewports", "require_text",
                         "no_console_errors",
                         "no_horizontal_overflow",
                         "no_clipped_elements", "no_overlap")


def _screenshot_ui_plan(check):
    """(viewport_specs, options, failures) for UI-probe fields.

    Runtime parity with claim validation for direct dicts: a
    malformed viewports/require_text shape FAILs by name instead
    of crashing or silently asserting nothing."""
    failures = []
    options = {"require_text": [],
               "no_console_errors": False,
               "no_horizontal_overflow": False,
               "no_clipped_elements": False,
               "no_overlap": False}
    require_text = check.get("require_text")
    if require_text is not None:
        if isinstance(require_text, list) and 1 <= len(require_text) <= 20 \
                and all(isinstance(t, str) and t.strip()
                        and len(t) <= 500 for t in require_text):
            options["require_text"] = list(require_text)
        else:
            failures.append(
                "screenshot require_text must be a list of 1-20 "
                "non-blank strings (max 500 chars each)")
    for field_name in options:
        if field_name == "require_text":
            continue
        if check.get(field_name) is True:
            options[field_name] = True
        elif check.get(field_name) is not None:
            failures.append(
                f"screenshot {field_name} must be true when "
                f"present (false asserts nothing; omit it)")
    specs = []
    viewports = check.get("viewports")
    if viewports is None:
        width = check.get("viewport_width", 1280)
        height = check.get("viewport_height", 800)
        if isinstance(width, int) and not isinstance(width, bool) \
                and isinstance(height, int) \
                and not isinstance(height, bool):
            specs = [{"name": "primary", "width": width,
                      "height": height}]
    elif isinstance(viewports, list) and 1 <= len(viewports) <= 4:
        names = set()
        for entry in viewports:
            if not isinstance(entry, dict) \
                    or set(entry) - {"name", "width", "height",
                                     "baseline"} \
                    or not {"name", "width", "height"} <= set(entry) \
                    or not isinstance(entry.get("name"), str) \
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}",
                                        entry["name"]) \
                    or entry["name"] in names \
                    or any(isinstance(entry.get(axis), bool)
                           or not isinstance(entry.get(axis), int)
                           or not 1 <= entry[axis] <= 16_384
                           for axis in ("width", "height")) \
                    or entry["width"] * entry["height"] > 100_000_000 \
                    or (entry.get("baseline") is not None
                        and (not isinstance(entry["baseline"], str)
                             or not entry["baseline"].strip())):
                failures.append(
                    "screenshot viewports entries must be unique "
                    "{name, width, height, baseline?} with name "
                    "1-32 letters/digits/-/_ and dimensions "
                    "1-16384 (100 megapixels max)")
                specs = []
                break
            names.add(entry["name"])
            specs.append(dict(entry))
    else:
        failures.append(
            "screenshot viewports must be a list of 1-4 "
            "{name, width, height} objects")
    return specs, options, failures


def _check_screenshot(check, base_dir, bundle_dir,
                      no_commands: bool = False, claim_path=None):
    """Screenshot proof: existing file, or capture `url` headlessly.

    {type: screenshot, path, min_width, min_height, not_blank: true}
    {type: screenshot, url, path?, viewport_width, viewport_height}
    path+url captures to path; url alone captures into the bundle (or
    .showproof-evidence/ next to the claim). Blank fails by default.
    For http(s) urls the final HTTP status is probed and recorded; a
    non-2xx final status FAILS unless expect_status claims it (a
    screenshot of a styled 404 is not proof of the claimed page, and
    a final 3xx means the redirect was never followed to a page —
    loop or missing Location), and
    an unreachable url (probe network error) FAILS outright, with or
    without expect_status: Chromium's error page is not blank, so
    pixel checks alone would pass it. The shot is still captured and
    bundled as evidence either way. file:// urls are not probed, but
    the file must exist: Chromium's error page for a missing file is
    not blank, so pixel checks alone would pass it. expect_status
    with a file:// url is unverifiable and FAILS. URL userinfo is
    redacted from evidence/failures (the capture itself still gets
    the original URL so Chromium can authenticate).
    Optional baseline + max_mean_diff (default 2.0) /
    max_changed_fraction proves the shot still looks like a
    known-good image, same dimensions required; the baseline must
    be a different file from the shot/capture destination, and a
    capture whose pixel size is not the claimed viewport FAILS.
    Capture-only fields (viewport/wait_ms/timeout/chromium_path)
    without a url FAIL instead of being silently ignored (a
    390px-viewport claim passed on a desktop file), an animated
    file is not a screenshot, and wait_ms/timeout are recorded
    so a rushed capture is visible in the receipt.
    No OCR: contains_text is rejected at schema validation.
    UI-probe fields (viewports/require_text/no_console_errors/
    no_horizontal_overflow/no_clipped_elements/no_overlap) capture
    via CDP at each viewport and judge the rendered DOM: visible
    text is innerText, not OCR. Baseline diff applies to the
    primary viewport, plus any per-viewport baseline.
    """
    from .screenshot import (MAX_CAPTURE_BYTES, analyze_ui_probe,
                             capture_ui_url, capture_url)
    ui_mode = any(check.get(f) is not None
                  for f in _UI_SCREENSHOT_FIELDS)
    ui_specs, ui_options, ui_failures = _screenshot_ui_plan(check) \
        if ui_mode else ([], {}, [])
    ui_captures = []

    url = check.get("url")
    if no_commands and url:
        # Defense in depth for direct callers; _run_check blocks
        # this first with the same verdict.
        return {"source": "url", "url": _redact_url(url),
                "executed": False, "blocked": True,
                "blocked_by": "--no-commands"}, [
            "blocked by --no-commands: screenshot url capture was "
            "not run (safe mode): headless Chromium fetches "
            "subresources, follows its own redirects, and reads "
            "file:// urls in ways safe mode cannot confine to "
            "public addresses; use a screenshot of an existing "
            "file (path only), or remove --no-commands only for "
            "a claim you trust"]
    evidence = {"source": "url" if url else "file"}
    status_failures = []
    if not url:
        for field_name in ("viewport_width", "viewport_height",
                           "wait_ms", "timeout", "chromium_path",
                           *_UI_SCREENSHOT_FIELDS):
            if check.get(field_name) is not None:
                status_failures.append(
                    f"screenshot {field_name} needs a url to capture; "
                    f"on an existing file it asserts nothing and "
                    f"would be silently ignored (use width/height "
                    f"to pin a file screenshot's size)")
    for field_name in ("max_mean_diff", "max_changed_fraction"):
        if check.get(field_name) is not None \
                and not check.get("baseline") and not any(
                    isinstance(v, dict) and v.get("baseline")
                    for v in check.get("viewports") or []):
            status_failures.append(
                f"screenshot {field_name} needs a baseline image; "
                f"without one the bound is never checked")
    if url:
        evidence["url"] = _redact_url(url)
        if not isinstance(url, str) or not re.match(
                r"(?:https?://|file:)", url, re.IGNORECASE):
            # "http:evil" has a scheme but no authority: the probe
            # would skip it and Chromium would resolve it against
            # something else entirely.
            return evidence, [
                f"screenshot url must start with http://, https://, "
                f"or file:, got {_redact_url(url)!r}"]
        shown_url = _redact_url(url)
        capture_target = url
        if re.match(r"file:", url, re.IGNORECASE):
            if check.get("expect_status") is not None:
                status_failures.append(
                    "screenshot expect_status cannot be verified for "
                    "a file: url (no HTTP status to probe); drop "
                    "expect_status or use an http(s) url")
            parts = urllib.parse.urlparse(url)
            if parts.netloc.lower() not in ("", "localhost"):
                status_failures.append(
                    f"screenshot file url host {parts.netloc!r} is "
                    f"not local; use file:///path")
                evidence["file_exists"] = False
            else:
                local = urllib.parse.unquote(parts.path or "")
                if not os.path.isabs(local):
                    # file:page.html means the claim's page, not
                    # whatever the process cwd happens to hold.
                    local = os.path.normpath(
                        os.path.join(base_dir, local))
                evidence["file_exists"] = os.path.isfile(local)
                if not evidence["file_exists"]:
                    status_failures.append(
                        f"screenshot file url does not exist or is "
                        f"not a regular file: {local}; a browser "
                        f"error page screenshot is not proof of the "
                        f"claimed page")
                suffix = (("?" + parts.query) if parts.query else "") \
                    + (("#" + parts.fragment) if parts.fragment
                       else "")
                capture_target = ("file://"
                                  + urllib.request.pathname2url(local)
                                  + suffix)
        if re.match(r"https?://", url, re.IGNORECASE):
            # A runtime dict bypassing claim validation could carry
            # timeout: "abc"/nan/10**30: float() here errored the
            # whole check generically before capture_url could
            # reject it by name. Probe with the cap; the capture
            # below FAILs with the real timeout error.
            raw_timeout = check.get("timeout", 60)
            probe_timeout = min(float(raw_timeout), 15.0) \
                if isinstance(raw_timeout, (int, float)) \
                and not isinstance(raw_timeout, bool) \
                and math.isfinite(raw_timeout) \
                and 0 < raw_timeout <= 86_400 else 15.0
            http_status, final = _probe_http_status(
                url, probe_timeout, safe_network=no_commands)
            if http_status is None:
                # Unreachable: expect_status cannot be verified and
                # the capture will be Chromium's non-blank error
                # page, which pixel checks would pass. Fail closed;
                # the shot is still captured below as evidence.
                evidence["http_probe_error"] = final
                expect = check.get("expect_status")
                want = (f"; cannot verify expect_status {expect}"
                        if expect is not None else "")
                status_failures.append(
                    f"screenshot url {shown_url} unreachable: HTTP probe "
                    f"failed ({final}){want}; a browser error page "
                    f"screenshot is not proof of the claimed page")
            else:
                evidence["http_status"] = http_status
                evidence["final_url"] = final
                final_scheme = urllib.parse.urlparse(final) \
                    .scheme.lower()
                if final_scheme not in ("http", "https"):
                    # e.g. a redirect to file://: Chromium blocks it
                    # and screenshots an error page, whatever
                    # expect_status claims about the 302.
                    status_failures.append(
                        f"screenshot url redirected to non-http(s) "
                        f"URL {final}; a browser error page "
                        f"screenshot is not proof of the claimed page")
                elif url.lower().startswith("https://") \
                        and final_scheme == "http":
                    evidence["https_downgrade"] = True
                    status_failures.append(
                        f"screenshot https url redirected down to "
                        f"http ({final}); the capture is "
                        f"unauthenticated plaintext, not proof of "
                        f"the https site")
                expect = check.get("expect_status")
                if expect is not None and (
                        isinstance(expect, bool)
                        or not isinstance(expect, int)
                        or not 100 <= expect <= 599):
                    # Runner parity with the claim layer: 200.0
                    # compared equal to the probed 200 and PASSed
                    # a shape the claim layer rejects, while
                    # "2xx"/[200] read as a plain mismatch.
                    status_failures.append(
                        f"screenshot expect_status must be an "
                        f"integer 100-599, got "
                        f"{_short_repr(expect)}")
                elif expect is not None and http_status != expect:
                    status_failures.append(
                        f"screenshot url returned HTTP {http_status}, "
                        f"want expect_status {expect} "
                        f"(final url {final})")
                elif expect is None and not 200 <= http_status < 300:
                    why = ("a redirect that was never followed to a "
                           "page (loop or missing Location)"
                           if 300 <= http_status < 400 else
                           "an error page screenshot")
                    status_failures.append(
                        f"screenshot url returned HTTP {http_status} "
                        f"(final url {final}); {why} is not proof of "
                        f"the claimed page (set expect_status: "
                        f"{http_status} to claim it itself)")
        if check.get("path"):
            path = _resolve(check["path"], base_dir)
        elif bundle_dir:
            path = os.path.join(bundle_dir, "screenshot-capture.png")
        else:
            # Per-check name: parallel (or sequential) screenshot
            # checks without a bundle used to capture over the same
            # file, so one check's verdict/evidence was another
            # page's pixels.
            path = os.path.join(
                base_dir, ".showproof-evidence",
                f"screenshot-capture{_evidence_suffix()}.png")
        # Two live checks writing one capture path (same claim run
        # twice concurrently, or two url+path checks naming one
        # output) captured over each other; the second writer gets
        # a -r2 sibling so each verdict reads its own pixels.
        path = _claim_evidence_path(path)
        # A relative chromium_path with a directory part is
        # claim-relative like every other path field (included
        # suites already rebase it onto the suite dir). Passed raw
        # it resolved against the verifier's cwd instead: the
        # claim's own browser was "not an executable file" from
        # any other cwd, and a same-named binary in the cwd — an
        # untrusted checkout — was executed in its place. A bare
        # name stays a PATH lookup and ~/... stays expanduser.
        chromium_path = check.get("chromium_path")
        if isinstance(chromium_path, str) and chromium_path \
                and ("/" in chromium_path or "\\" in chromium_path) \
                and not chromium_path.startswith("~") \
                and not os.path.isabs(chromium_path):
            chromium_path = _resolve(chromium_path, base_dir)
        # Capturing over the baseline (or over the file:// page
        # being shot) destroys the known-good/source evidence and
        # then diffs the fresh capture against itself: mean diff 0,
        # a guaranteed PASS. Refuse before anything is overwritten.
        guard = None
        if check.get("baseline") and _same_file(
                path, _resolve(check["baseline"], base_dir)):
            guard = ("screenshot capture path is the baseline image "
                     f"itself ({path}); capturing would overwrite "
                     f"the known-good baseline and diff the shot "
                     f"against itself")
        if guard is None and claim_path and _same_file(
                path, claim_path):
            # path: claim.png (a claim file with a .png name) was
            # overwritten by its own capture and the check PASSed
            # over the destroyed claim.
            guard = ("screenshot capture path is the claim file "
                     f"itself ({path}); capturing would overwrite "
                     f"the claim being verified")
        if guard is None and isinstance(chromium_path, str) \
                and chromium_path \
                and _same_file(path, chromium_path):
            # capture_url unlinks the destination before launching
            # the browser: naming the browser itself deleted it,
            # then the capture FAILed over the wreckage.
            guard = ("screenshot capture path is the chromium_path "
                     f"executable itself ({path}); capturing would "
                     f"delete the browser before it runs")
        if guard is None and re.match(
                r"file:", capture_target, re.IGNORECASE):
            local = urllib.parse.unquote(
                urllib.parse.urlparse(capture_target).path or "")
            if local and _same_file(path, local):
                guard = ("screenshot capture path is the file:// "
                         f"page being captured ({path}); capturing "
                         f"would overwrite the source page")
        if guard is None and os.path.splitext(path)[1].lower() \
                != ".png":
            # Chromium writes PNG bytes whatever the destination is
            # named. The old guard only refused known *image*
            # extensions (shot.jpg), so capturing to claim.json,
            # receipt.json, index.html, or a script overwrote that
            # file with PNG bytes and PASSed. The destination must
            # be .png-named, full stop. Refuse before writing.
            guard = (f"screenshot capture path {path} is not a .png "
                     f"name; headless Chromium writes PNG, so the "
                     f"capture would be a misnamed file — capture "
                     f"to a .png path")
        # Additional viewport captures land beside the primary:
        # shot.png -> shot.mobile.png. Each gets the same guards.
        extra_specs = []
        if ui_mode and guard is None and not ui_failures:
            stem, _ext = os.path.splitext(path)
            for spec in ui_specs[1:]:
                extra_path = _claim_evidence_path(
                    f"{stem}.{spec['name']}.png")
                extra_specs.append({**spec, "path": extra_path})
                baselines = [check.get("baseline"),
                             spec.get("baseline")]
                if any(b and _same_file(
                        extra_path, _resolve(b, base_dir))
                       for b in baselines) \
                        or (claim_path and _same_file(
                            extra_path, claim_path)) \
                        or (isinstance(chromium_path, str)
                            and chromium_path and _same_file(
                                extra_path, chromium_path)):
                    guard = ("screenshot capture path for viewport "
                             f"{spec['name']!r} ({extra_path}) names "
                             f"the baseline, claim file, or browser "
                             f"itself; capturing would overwrite it")
                    break
        if guard:
            evidence["path"] = path
            evidence["exists"] = os.path.isfile(path)
            return evidence, status_failures + [guard]
        if ui_mode and ui_failures:
            evidence["path"] = path
            evidence["exists"] = os.path.isfile(path)
            return evidence, status_failures + ui_failures
        # Recorded even on failure: wait_ms: 1 (capture the loading
        # shell before content settles) must be visible in the
        # receipt, not just in the claim.
        evidence["wait_ms"] = check.get("wait_ms", 2000)
        evidence["timeout"] = check.get("timeout", 60)
        if ui_mode:
            primary = ui_specs[0]
            capture = capture_ui_url(
                capture_target,
                [{"name": primary["name"], "path": path,
                  "width": primary["width"],
                  "height": primary["height"]}] + [
                    {"name": s["name"], "path": s["path"],
                     "width": s["width"], "height": s["height"]}
                    for s in extra_specs],
                timeout=check.get("timeout", 60),
                wait_ms=check.get("wait_ms", 2000),
                chromium_path=chromium_path)
            ui_captures = capture.get("captures") or []
            if ui_captures:
                first = ui_captures[0]
                evidence["captured_path"] = first["path"]
                evidence["captured_sha256"] = \
                    first["captured_sha256"]
                evidence["viewport"] = first["viewport"]
            if capture.get("browser"):
                evidence["browser"] = capture["browser"]
        else:
            capture = capture_url(
                capture_target, path,
                width=check.get("viewport_width", 1280),
                height=check.get("viewport_height", 800),
                timeout=check.get("timeout", 60),
                wait_ms=check.get("wait_ms", 2000),
                chromium_path=chromium_path)
            evidence.update({k: v for k, v in capture.items()
                             if k != "ok"})
        if not capture["ok"]:
            evidence["path"] = path
            # Honest exists: a failed capture publishes nothing
            # (a previous file at the destination is untouched,
            # and the capture error says so); the receipt shows
            # what is actually at the path.
            evidence["exists"] = os.path.isfile(path)
            return evidence, status_failures + [capture["error"]]
        evidence["captured"] = True
    else:
        path = _resolve(check["path"], base_dir)

    # Reuse the image verdict (dimensions + blank detection), but copy
    # evidence once, under a screenshot- prefix.
    image_check = {k: check[k] for k in
                   ("width", "height", "min_width", "min_height",
                    "max_width", "max_height", "not_blank", "min_stdev",
                    "no_edge_clipping", "safe_margin_px",
                    "min_contrast_ratio", "min_color_diversity",
                    "max_blank_region_ratio",
                    "max_empty_band_ratio",
                    "max_empty_top_ratio",
                    "max_empty_bottom_ratio",
                    "max_empty_left_ratio",
                    "max_empty_right_ratio",
                    "max_interior_empty_region_ratio",
                    "no_label_collisions",
                    "no_subtitle_intrusion",
                    *AESTHETIC_FIELDS)
                   if k in check}
    # Screenshots always carry visual-QA evidence/warnings: a
    # clipped label is exactly the defect a not-blank screenshot
    # used to pass silently. Explicit bounds above turn it into
    # a failure; without them it stays a warning in evidence.
    image_check["_visual_qa"] = True
    image_check["path"] = path
    img_evidence, failures = _check_image(image_check, base_dir, None)
    evidence.update(img_evidence)
    failures = [f.replace("image", "screenshot", 1) for f in failures]
    if not url and not os.path.isfile(path):
        # A first web claim names evidence/landing.png nobody took
        # yet; say how the file comes to exist.
        failures = [
            f + ("; save a screenshot there first, or give this "
                 "check a url instead and showproof captures one "
                 "with headless Chromium"
                 if f.startswith("screenshot does not exist")
                 else "")
            for f in failures]
    if not url:
        # Path-only pixels have no capture provenance. Generator
        # metadata naming an image library/editor is positive
        # evidence this file was drawn/processed there, not
        # captured by a browser; say so in the receipt instead
        # of letting "screenshot" imply a browser render.
        evidence["capture_provenance"] = "unverified-file"
        generator = evidence.get("generator_metadata")
        if generator:
            evidence["provenance_warning"] = (
                "screenshot file metadata names generator "
                f"{generator['software']!r}; this is drawn or "
                "processed image output, not verified browser "
                "capture provenance (capture from url to bind "
                "it to the page)")
            qa = evidence.get("visual_qa")
            if isinstance(qa, dict):
                qa.setdefault("warnings", []).append(
                    evidence["provenance_warning"])
    else:
        evidence["capture_provenance"] = "browser-capture"
    captured_sha = evidence.get("captured_sha256")
    if captured_sha and evidence.get("sha256") != captured_sha:
        # The destination is claim-chosen and known to sibling
        # checks: bytes swapped in between capture publishing and
        # judging are not the page Chromium shot, however good
        # they look (baseline-matching pixels over a login-wall
        # capture composed a PASS). Capture pins its sha256; the
        # judged file must be those exact bytes.
        failures.append(
            f"screenshot changed between capture and judging "
            f"(captured sha256 {captured_sha} != judged "
            f"{evidence.get('sha256')}); the judged pixels are not "
            f"the capture — re-run without anything else writing "
            f"the capture path")
    # The 64MiB cap itself is enforced by _check_image above
    # (its failure reads "screenshot is ... over the 64MiB image
    # limit" after the rename); oversize here only suppresses
    # the bundle copy and the baseline diff, which would copy
    # and decode the ancillary payload the cap just refused.
    oversize = isinstance(evidence.get("bytes"), int) \
        and evidence["bytes"] > MAX_CAPTURE_BYTES
    if os.path.isfile(path) and not oversize:
        already_in_bundle = bool(bundle_dir) and os.path.abspath(
            os.path.dirname(path)) == os.path.abspath(bundle_dir)
        if already_in_bundle:
            evidence["bundle_copy"] = path
        else:
            copied = _copy_evidence(path, bundle_dir, "screenshot")
            if copied:
                evidence["bundle_copy"] = copied
        # report.py embeds evidence["screenshot"] in the HTML bundle.
        evidence["screenshot"] = evidence.get("bundle_copy", path)
    failures = status_failures + failures
    viewport = evidence.get("viewport")
    if url and isinstance(viewport, dict) \
            and evidence.get("width") and evidence.get("height") \
            and (evidence["width"], evidence["height"]) != (
                viewport.get("width"), viewport.get("height")):
        # The shot is not at the claimed viewport (browser ignored
        # the window size / scaled by devicePixelRatio): responsive
        # layout proof at another size is not the claimed proof.
        failures.append(
            f"screenshot is {evidence['width']}x"
            f"{evidence['height']}, not the claimed viewport "
            f"{viewport.get('width')}x{viewport.get('height')}")
    if evidence.get("animated"):
        # One content frame among blank/login frames passed on the
        # least-blank sampled frame; a screenshot is a still.
        failures.append(
            f"screenshot is an animated {evidence.get('format')} "
            f"({evidence.get('frames_sampled')} frames sampled); "
            f"a screenshot must be a still image — export the "
            f"frame you mean as PNG/JPEG")
    if check.get("baseline") and os.path.isfile(path) \
            and not oversize:
        failures += _screenshot_baseline_failures(
            check, base_dir, bundle_dir, path, evidence)
    if ui_mode and ui_captures:
        # Judge every viewport: pixels (not blank, exact size),
        # optional per-viewport baseline diff, and the DOM probe.
        viewport_evidence = []
        specs_by_name = {s["name"]: s for s in ui_specs}
        for index, shot in enumerate(ui_captures):
            spec = specs_by_name.get(shot["name"], {})
            entry = {"name": shot["name"],
                     "width": shot["viewport"]["width"],
                     "height": shot["viewport"]["height"],
                     "path": shot["path"],
                     "sha256": shot["captured_sha256"]}
            if index == 0:
                entry["luma_stdev"] = evidence.get("luma_stdev")
                entry["bundle_copy"] = evidence.get("bundle_copy")
            else:
                img_check = {"path": shot["path"],
                             "width": spec.get("width"),
                             "height": spec.get("height")}
                for field_name in ("not_blank", "min_stdev"):
                    if field_name in check:
                        img_check[field_name] = check[field_name]
                img_ev, img_fail = _check_image(
                    img_check, base_dir, None)
                entry["luma_stdev"] = img_ev.get("luma_stdev")
                entry["judged_width"] = img_ev.get("width")
                entry["judged_height"] = img_ev.get("height")
                for failure in img_fail:
                    failures.append(
                        f"viewport {shot['name']!r}: "
                        + failure.replace("image", "screenshot", 1))
                if img_ev.get("sha256") != shot["captured_sha256"]:
                    failures.append(
                        f"viewport {shot['name']!r} screenshot "
                        f"changed between capture and judging")
                if img_ev.get("animated"):
                    failures.append(
                        f"viewport {shot['name']!r} screenshot is "
                        f"animated; a screenshot must be a still")
                if os.path.isfile(shot["path"]):
                    copied = _copy_evidence(
                        shot["path"], bundle_dir, "screenshot")
                    if copied:
                        entry["bundle_copy"] = copied
                if spec.get("baseline") \
                        and os.path.isfile(shot["path"]):
                    baseline_check = dict(check)
                    baseline_check["baseline"] = spec["baseline"]
                    entry_evidence = {}
                    for failure in _screenshot_baseline_failures(
                            baseline_check, base_dir, bundle_dir,
                            shot["path"], entry_evidence):
                        failures.append(
                            f"viewport {shot['name']!r}: {failure}")
                    entry.update({
                        k: v for k, v in entry_evidence.items()
                        if k.startswith("baseline")})
            probe = shot.get("probe")
            if isinstance(probe, dict) \
                    and probe.get("console_errors"):
                probe = dict(probe)
                probe["console_errors"] = [
                    _scrub_url_secrets(str(e), url)
                    for e in probe["console_errors"]]
            summary, probe_failures = analyze_ui_probe(
                probe, shot["name"], ui_options)
            entry.update(summary)
            failures += probe_failures
            viewport_evidence.append(entry)
        evidence["viewports"] = viewport_evidence
    if captured_sha and os.path.isfile(path) \
            and (os.path.getsize(path) > MAX_CAPTURE_BYTES
                 or _sha256(path) != captured_sha):
        # The baseline diff re-reads the destination after the
        # image verdict: overwriting it with baseline-matching
        # pixels for the diff, then restoring the capture before
        # the end-of-run identity re-verify, composed a PASS no
        # single version earned. The file must still be the
        # capture when judging finishes.
        failures.append(
            "screenshot changed during judging (the baseline diff "
            "read different bytes than the capture pinned); "
            "re-run without anything else writing the capture path")
    return evidence, failures


def _screenshot_baseline_failures(check, base_dir, bundle_dir, path,
                                  evidence) -> list:
    """Baseline bounds: shot must still look like the known-good image.

    Catches the wrong-page class pixel checks cannot: login redirect,
    styled 404, empty shell. Same dimensions required (a resized
    match is not the same page); mean diff bounded by
    max_mean_diff (default 2.0, as in the diff check) and, when
    set, the visibly-changed pixel share by max_changed_fraction
    (a 60x60 login modal on an 800x600 shot is mean diff 1.9 —
    under the default — but changed_fraction 0.0075).
    """
    from .visual import diff_images

    baseline = _resolve(check["baseline"], base_dir)
    max_diff = check.get("max_mean_diff", 2.0)
    max_changed = check.get("max_changed_fraction")
    evidence["baseline"] = baseline
    evidence["baseline_max_mean_diff"] = max_diff
    if max_changed is not None:
        evidence["baseline_max_changed_fraction"] = max_changed
    if not os.path.isfile(baseline):
        return [f"baseline image does not exist: {baseline}"]
    if _same_file(baseline, path):
        return [f"screenshot baseline is the screenshot itself "
                f"({baseline}); a diff against itself proves "
                f"nothing"]
    # The receipt named the baseline path but never its bytes:
    # a reviewer could not tell which known-good image the diff
    # judged, and identity re-verify had to hash it after the
    # fact. Record sha256/bytes like the shot itself.
    evidence["baseline_bytes"] = os.path.getsize(baseline)
    from .screenshot import MAX_CAPTURE_BYTES
    if evidence["baseline_bytes"] > MAX_CAPTURE_BYTES:
        # Same 64MiB proof cap as the shot: a baseline padded
        # with a 65MiB tEXt chunk PASSed the diff while carrying
        # ancillary payload no verdict judged. Checked before
        # hashing: hashing gigabytes to refuse them is its own
        # denial of service.
        return [f"screenshot baseline is "
                f"{evidence['baseline_bytes']} bytes, over the "
                f"{MAX_CAPTURE_BYTES // (1024 * 1024)}MiB "
                f"screenshot limit; strip ancillary chunks "
                f"(tEXt/iTXt) or shrink the baseline"]
    evidence["baseline_sha256"] = _sha256(baseline)
    dims = _image_dimensions(baseline)
    if dims:
        mismatch = _format_extension_mismatch(baseline, dims[2])
        if mismatch:
            return [f"baseline {mismatch}"]
        from .visual import trailing_data_bytes
        trailing = trailing_data_bytes(baseline, dims[2])
        if trailing:
            return [f"baseline image has {trailing} bytes of "
                    f"trailing data after the {dims[2]} logical "
                    f"end (appended script/archive/second image); "
                    f"a baseline must be one clean still"]
        from .visual import leading_data_bytes
        leading = leading_data_bytes(baseline, dims[2])
        if leading:
            return [f"baseline image has {leading} bytes of "
                    f"leading data before the {dims[2]} signature "
                    f"(prepended script/archive); a baseline must "
                    f"be one clean still"]
        if dims[2] == "svg" and _svg_active_content(baseline):
            return ["baseline svg carries script, event handlers, "
                    "or external references; a baseline must be "
                    "self-contained evidence"]
        structure = _image_structure_failure(baseline, dims[2])
        if structure:
            return [f"baseline {structure}"]
    out_diff = None
    if bundle_dir:
        os.makedirs(bundle_dir, exist_ok=True)
        # Distinct baseline/shot pairs keep distinct evidence
        # (sequential checks used to overwrite one shared name).
        pair = hashlib.sha256(
            (os.path.abspath(baseline) + "\0"
             + os.path.abspath(path)).encode()).hexdigest()[:8]
        out_diff = os.path.join(
            bundle_dir, f"screenshot-baseline-diff-{pair}.png")
        while _same_file(out_diff, baseline) \
                or _same_file(out_diff, path):
            # The diff image must not overwrite the baseline or the
            # screenshot evidence it is derived from.
            stem, ext = os.path.splitext(out_diff)
            out_diff = stem + "-evidence" + ext
        out_diff = _claim_evidence_path(out_diff)
        if os.path.islink(out_diff):
            # A planted symlink at the (predictable) diff name was
            # followed by the diff writer onto its target; replace
            # the link itself, like _copy_evidence does.
            os.unlink(out_diff)
    # Diff private copies verified byte-identical to the judged
    # shot/baseline, not the mutable paths themselves: the capture
    # destination is claim-chosen and known to sibling checks, so
    # overwriting it with baseline-matching pixels for the diff
    # and restoring the capture afterwards composed a PASS no
    # single version earned (image hash from the capture, mean
    # diff from the swap, identity re-verify seeing the restored
    # bytes). A copy whose hash differs from the judged sha256
    # FAILs instead of diffing whatever it caught.
    import shutil
    import tempfile
    pinned = []
    try:
        for source, want_sha in (
                (baseline, evidence["baseline_sha256"]),
                (path, evidence.get("sha256"))):
            fd, pinned_path = tempfile.mkstemp(
                prefix=".showproof-baseline-",
                suffix=os.path.splitext(source)[1],
                dir=bundle_dir or os.path.dirname(
                    os.path.abspath(path)))
            pinned.append(pinned_path)
            with os.fdopen(fd, "wb") as out, \
                    open(source, "rb") as fh:
                shutil.copyfileobj(fh, out)
            if want_sha and _sha256(pinned_path) != want_sha:
                return ["screenshot or baseline changed during "
                        "judging (the bytes available for the "
                        "baseline diff are not the judged bytes); "
                        "re-run against stable evidence"]
        result = diff_images(pinned[0], pinned[1],
                             out_diff=out_diff,
                             max_mean_diff=max_diff)
    finally:
        for pinned_path in pinned:
            try:
                os.unlink(pinned_path)
            except OSError:
                pass
    if "mean_diff" not in result:
        return [result.get("error", "baseline diff failed")]
    evidence["baseline_mean_diff"] = result["mean_diff"]
    evidence["baseline_max_diff"] = result.get("max_diff")
    evidence["baseline_same_dimensions"] = result.get("same_dimensions")
    evidence["baseline_changed_fraction"] = result.get(
        "changed_fraction")
    # The comparison runs at a sampled size (max 320px), not full
    # pixels: record it, or changed_fraction reads as a full-frame
    # pixel share it never measured (the diff check records this).
    evidence["baseline_sampled_dimensions"] = result.get(
        "sampled_dimensions")
    evidence["baseline_color_profile_differs"] = bool(
        result.get("color_profile_differs"))
    evidence["baseline_pixel_aspect_differs"] = bool(
        result.get("pixel_aspect_differs"))
    # Recorded, not failed: a capture has no embedded preview,
    # so a camera-JPEG baseline would always differ here; the
    # baseline claim is about the main image. The diff check,
    # whose claim is that two files look the same, FAILs it.
    evidence["baseline_embedded_thumbnail_differs"] = bool(
        result.get("embedded_thumbnail_differs"))
    evidence["baseline_blank"] = bool(result.get("blank_a"))
    if result.get("diff_image"):
        evidence["baseline_diff_image"] = result["diff_image"]
        # The writer hashes the bytes it published atomically;
        # re-hashing the predictable path would pin whatever a
        # sibling swapped in after the write.
        if result.get("diff_image_sha256"):
            evidence["baseline_diff_image_sha256"] = result[
                "diff_image_sha256"]
    failures = []
    if result.get("animated_a"):
        failures.append(
            f"screenshot baseline is animated ({baseline}); a "
            f"baseline must be one known-good still")
    if result.get("blank_a"):
        # A blank baseline matching a blank shot (not_blank off)
        # proved nothing; the diff check already rejects a
        # blank/blank match outright.
        failures.append(
            f"screenshot baseline is blank/near-blank "
            f"({baseline}); a baseline must be one known-good "
            f"still with content")
    if result.get("color_profile_differs"):
        # Same decoded pixels, different gamma/ICC: colour-managed
        # viewers render baseline and shot differently, so mean
        # diff 0 is not proof they look the same. The diff check
        # already FAILs this pair; the baseline gate passed it.
        failures.append(
            "screenshot baseline colour profile/gamma metadata "
            "differs from the shot (PNG gAMA/cHRM/iCCP/sRGB/cICP, "
            "JPEG/WebP/TIFF/BMP ICC, or AVIF/HEIF colr); the "
            "decoder ignores it but colour-managed "
            "viewers do not, so the pixel diff does not prove the "
            "shot looks like the baseline")
    if result.get("pixel_aspect_differs"):
        # Same pixels, non-square pixel aspect on one side: the
        # shot displays stretched relative to the baseline.
        failures.append(
            "screenshot baseline pixel aspect differs from the "
            "shot (PNG pHYs, JFIF density, GIF aspect, TIFF "
            "resolution, BMP ppm, or AVIF pasp); the decoder "
            "ignores it but honouring viewers stretch one side, "
            "so the pixel diff does not prove the shot looks "
            "like the baseline")
    max_diff_valid = not isinstance(max_diff, bool) \
        and isinstance(max_diff, (int, float)) \
        and math.isfinite(max_diff) and 0 <= max_diff < 255
    if not max_diff_valid:
        # Claim validation rejects these, but a direct/MCP dict
        # bypassing it passed any page: mean_diff > nan is False,
        # and 255 bounds nothing (max_changed_fraction already
        # re-validates at runtime for the same reason).
        failures.append(
            f"screenshot baseline max_mean_diff {max_diff!r} must "
            f"be a number in [0, 255); 255 (or nan) passes any page")
    if not result.get("same_dimensions"):
        failures.append(
            f"screenshot dimensions {result.get('dimensions_b')} != "
            f"baseline {result.get('dimensions_a')}; baseline "
            f"comparison needs the same viewport")
    if max_diff_valid and result["mean_diff"] > max_diff:
        failures.append(
            f"screenshot differs from baseline: mean diff "
            f"{result['mean_diff']} > max_mean_diff {max_diff} "
            f"(wrong page, login wall, or a real visual change)")
    if max_changed is not None:
        if isinstance(max_changed, bool) \
                or not isinstance(max_changed, (int, float)) \
                or not 0 <= max_changed < 1:
            failures.append(
                f"screenshot baseline max_changed_fraction "
                f"{max_changed!r} must be a number in [0, 1); 1 "
                f"bounds nothing")
        elif result.get("changed_fraction", 0.0) > max_changed:
            failures.append(
                f"screenshot differs from baseline: changed "
                f"fraction {result['changed_fraction']} > "
                f"max_changed_fraction {max_changed} (a small "
                f"region — modal, banner, error toast — changed "
                f"completely, which the mean diff cannot see)")
    return failures


# --------------------------------------------------------------- video ---

def _frame_rate(stream) -> float:
    """fps from avg_frame_rate, falling back to r_frame_rate.

    avg is the honest rate for VFR/slideshow exports (r_frame_rate is
    the container timebase guess and reads 25/30 on a 2fps slideshow
    in some muxers); 0.0 means ffprobe could not tell. The r fallback
    is capped at a plausible frame rate: cover art / single-image
    streams report avg 0/0 and r_frame_rate = the 90000Hz timebase,
    which read as fps 90000 and satisfied any min_fps (loop-17)."""
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = str(stream.get(key) or "")
        try:
            num, _, den = raw.partition("/")
            rate = float(num) / float(den or 1)
        except (ValueError, ZeroDivisionError):
            continue
        # avg is capped too, at a rate no camera reaches: a
        # patched/timebase avg (90000) satisfied every min_fps.
        if rate > 0 and (rate <= 10000 if key == "avg_frame_rate"
                         else rate <= 480):
            return rate
    return 0.0


def _video_sample_times(duration, fps, v_start=0.0, v_dur=0.0):
    """Seek times for the blank-guard samples (loop-17 fractions).

    Input seeking (`-ss` before `-i`) drops frames that START
    before the seek time, so a sample must land on a frame start,
    not merely inside a frame's display interval: on a 1s/10fps
    clip the 0.93 sample found no frame at/after 0.93s (the last
    frame starts at 0.9s) and a real video failed sampling.
    Snap each fraction DOWN to the frame grid -- the frame
    actually displayed at that instant -- clamp to the claimed
    picture end minus one frame interval (a picture ending
    inside the coverage slack is not a corrupt tail; a stream
    whose metadata claims frames that are not there still fails
    the seek), floor to milliseconds (rounding 29.97fps frame
    starts up would seek past the last frame again), and dedupe:
    at low fps several fractions share one frame, and sampling
    it repeatedly adds no evidence.
    """
    times = []
    picture_end = v_start + v_dur if v_dur else duration
    for frac in (0.09, 0.23, 0.37, 0.53, 0.67, 0.81, 0.93):
        at = duration * frac
        if fps > 0:
            at = min(at, picture_end - 1.0 / fps)
            if at > v_start:
                at = v_start + math.floor((at - v_start) * fps) / fps
            at = max(at, 0.0)
            at = math.floor(at * 1000) / 1000
        else:
            at = round(at, 3)
        if at not in times:
            times.append(at)
    return times


def _display_dimensions(stream, width, height):
    """(width, height) as displayed: phone clips store coded dims
    landscape plus a rotation flag, so aspect must use swapped dims
    for 90/270-degree rotation (side_data or legacy rotate tag), and
    anamorphic SAR stretches coded pixels (coded 180x320 SAR 2:1
    displays 360x320 near-square but satisfied aspect 9:16 before
    this, loop-17). Display width is rounded to whole pixels."""
    sar = 1.0
    try:
        num, den = (float(p) for p in
                    str(stream.get("sample_aspect_ratio") or "")
                    .split(":"))
        if den and num > 0:
            sar = num / den
    except ValueError:
        sar = 1.0
    width = int(round(width * sar))
    rotation = 0
    for side in stream.get("side_data_list") or []:
        if isinstance(side, dict) and side.get("rotation") is not None:
            try:
                rotation = int(side["rotation"])
            except (TypeError, ValueError):
                pass
    if not rotation:
        try:
            rotation = int((stream.get("tags") or {}).get("rotate", 0))
        except (TypeError, ValueError):
            rotation = 0
    # Rotated bounding box: right angles swap the axes, a
    # 45-degree displaymatrix displays near-square for 16:9 --
    # unswapped coded dims claimed the unrotated aspect.
    angle = math.radians(abs(rotation) % 180)
    cos, sin = abs(math.cos(angle)), abs(math.sin(angle))
    return (int(round(width * cos + height * sin)),
            int(round(width * sin + height * cos)))


def _frame_structure(path, blur_radius=0):
    """Mean-scaled luma edge grid (45x80, centre 70%x70%) or None.

    The not_static structure fingerprint: gradient magnitude
    block-averaged over the picture area (outer 15% excluded, so
    corner watermarks/timestamps and animating letterbox bars do
    not count), alpha premultiplied (invisible RGB is not
    structure), scaled by its own mean (a contrast/brightness
    pulse scales every edge together and cancels)."""
    from .visual import decode_image_frames
    try:
        decoded = decode_image_frames(path, max_frames=1, max_dim=320)
    except Exception:
        return None
    if not decoded.get("ok") or not decoded.get("frames"):
        return None
    width, height, rgba = decoded["frames"][0]
    if width < 8 or height < 8:
        return None
    red, green, blue, alpha = (rgba[0::4], rgba[1::4], rgba[2::4],
                               rgba[3::4])
    luma = [(0.299 * r + 0.587 * g + 0.114 * b) * a / 255.0
            for r, g, b, a in zip(red, green, blue, alpha)]
    if blur_radius:
        # Box blur via integral image: pixel-level temporal
        # noise averages away, picture structure (edges wider
        # than the kernel) survives. Used by the noise-motion
        # veto in _structural_motion.
        r = blur_radius
        integral = [0.0] * ((width + 1) * (height + 1))
        for y in range(height):
            row_sum = 0.0
            for x in range(width):
                row_sum += luma[y * width + x]
                integral[(y + 1) * (width + 1) + x + 1] = \
                    integral[y * (width + 1) + x + 1] + row_sum
        blurred = [0.0] * (width * height)
        for y in range(height):
            y0, y1 = max(0, y - r), min(height, y + r + 1)
            for x in range(width):
                x0, x1 = max(0, x - r), min(width, x + r + 1)
                blurred[y * width + x] = (
                    integral[y1 * (width + 1) + x1]
                    - integral[y0 * (width + 1) + x1]
                    - integral[y1 * (width + 1) + x0]
                    + integral[y0 * (width + 1) + x0]) \
                    / ((x1 - x0) * (y1 - y0))
        luma = blurred
    gw, gh = 45, 80
    x0, x1 = int(width * 0.15), int(width * 0.85)
    y0, y1 = int(height * 0.15), int(height * 0.85)
    cells = [0.0] * (gw * gh)
    counts = [0] * (gw * gh)
    col_cell = [min(gw - 1, (x - x0) * gw // max(1, x1 - x0))
                for x in range(x0, x1 - 1)]
    for y in range(y0, y1 - 1):
        row = y * width
        base = min(gh - 1, (y - y0) * gh // max(1, y1 - y0)) * gw
        for offset, gx in enumerate(col_cell):
            i = row + x0 + offset
            dx = luma[i + 1] - luma[i]
            dy = luma[i + width] - luma[i]
            cells[base + gx] += math.hypot(dx, dy)
            counts[base + gx] += 1
    grid = [c / n if n else 0.0 for c, n in zip(cells, counts)]
    mean = sum(grid) / len(grid)
    if mean <= 0:
        return [0.0] * len(grid)
    return [v / mean for v in grid]


def _structural_motion(sample_paths):
    """Structural-change evidence across sampled frames, or None.

    Mean pixel diff credited every fake-motion overlay: temporal
    grain (mean diff 20), a brightness pulse (59), hue cycling
    (154), a ticking timestamp and animating letterbox bars all
    passed not_static over one frozen still (loop-54). Light is
    not motion. Compare edge-structure grids instead; a sample
    pair proves motion on either leg (calibrated loop-54):
    global -- mean edge-grid diff >= 0.45 (moving pattern 0.51,
    Ken Burns/shake/slideshow >1.5; grain 0.29, pulse 0.31,
    hue 0.39, contrast pulse 0.15); concentrated -- 0.5-4% of
    cells change hard with >=60% density in some 5x5 window and
    mean diff >= 0.08 (small subject on a detailed background:
    2.6% / 0.84 / 0.14; the diffuse fakes change 9-20% of cells,
    a timestamp 0.08%, bars 1.1% at 0.28 density).

    Noise veto: a duplicated still under a strong additive
    noise overlay cleared the global leg (edge diff 0.52) --
    grain at alls=100 stays under it, but blend-addition noise
    does not. Its edge grid has a uniform high floor (median
    cell 0.85 of mean; real picture structure is concentrated,
    median ~0), and blurring the frames -- which averages
    pixel noise away while keeping picture edges -- collapses
    the diff (0.52 -> 0.12; a moving test pattern stays 0.41,
    random-rectangle animation 1.36). Global-leg motion with a
    high edge floor must survive the blur to count; the
    concentrated leg (small subject) is exempt, blur would
    erase the subject it exists to credit."""
    with ThreadPoolExecutor(max_workers=len(sample_paths)) as pool:
        grids = list(pool.map(_frame_structure, sample_paths))
    if any(g is None for g in grids):
        return None
    gw, gh = 45, 80
    best = {"edge_diff": 0.0, "changed_fraction": 0.0,
            "window_density": 0.0, "moving": False}
    global_moving = concentrated_moving = False
    for i in range(len(grids)):
        for j in range(i + 1, len(grids)):
            diffs = [abs(a - b) for a, b in zip(grids[i], grids[j])]
            mean = sum(diffs) / len(diffs)
            mask = [1 if d > 0.5 else 0 for d in diffs]
            fraction = sum(mask) / len(mask)
            density = 0.0
            for wy in range(gh - 4):
                for wx in range(gw - 4):
                    window = sum(
                        mask[(wy + dy) * gw + wx + dx]
                        for dy in range(5) for dx in range(5)) / 25
                    if window > density:
                        density = window
            global_moving = global_moving or mean >= 0.45
            concentrated_moving = concentrated_moving or (
                0.005 <= fraction <= 0.04 and density >= 0.6
                and mean >= 0.08)
            if mean > best["edge_diff"]:
                best = {"edge_diff": round(mean, 4),
                        "changed_fraction": round(fraction, 4),
                        "window_density": round(density, 3),
                        "moving": best["moving"]}
    best["moving"] = bool(global_moving or concentrated_moving)
    if global_moving and not concentrated_moving:
        floors = sorted(
            sorted(grid)[len(grid) // 2] for grid in grids)
        floor = floors[len(floors) // 2]
        if floor >= 0.6:
            with ThreadPoolExecutor(
                    max_workers=len(sample_paths)) as pool:
                blurred = list(pool.map(
                    lambda p: _frame_structure(p, blur_radius=4),
                    sample_paths))
            if all(g is not None for g in blurred):
                blurred_diff = max(
                    sum(abs(a - b) for a, b in zip(
                        blurred[i], blurred[j])) / len(blurred[i])
                    for i in range(len(blurred))
                    for j in range(i + 1, len(blurred)))
                best["edge_floor_median"] = round(floor, 4)
                best["blurred_edge_diff"] = round(blurred_diff, 4)
                if blurred_diff < 0.2:
                    best["moving"] = False
                    best["noise_veto"] = True
    return best


# Extracted video frames (main + blank-guard samples) per
# (video identity, timestamp, stream, quality, extension). The
# same file checked twice in one process -- duplicate video
# checks, fix's before/after, watch iterations, verify-dir over
# claims sharing a render -- re-ran 8 ffmpeg seeks/decodes for
# byte-identical JPEGs every time; the metrics/decode content
# caches (loop305) only saved re-measuring them. Only successful
# extracts are cached, with their stderr, so a corrupt-GOP file
# whose extract exits 0 under error concealment still reproduces
# its decode-error count from cache instead of passing clean.
_FRAME_CACHE: dict = {}
_FRAME_CACHE_BYTES = 0
_FRAME_CACHE_BUDGET = 64 * 1024 * 1024
_FRAME_CACHE_ENTRY_CAP = 16 * 1024 * 1024


def _frame_cache_get(key):
    if key is None:
        return None
    with _CACHE_LOCK:
        return _FRAME_CACHE.get(key)


def _frame_cache_put(key, stderr, data):
    global _FRAME_CACHE_BYTES
    if key is None or not data \
            or len(data) > _FRAME_CACHE_ENTRY_CAP:
        return
    with _CACHE_LOCK:
        old = _FRAME_CACHE.get(key)
        if old is not None:
            _FRAME_CACHE_BYTES -= len(old[1])
        if _FRAME_CACHE_BYTES + len(data) > _FRAME_CACHE_BUDGET:
            _FRAME_CACHE.clear()
            _FRAME_CACHE_BYTES = 0
        _FRAME_CACHE[key] = (stderr, data)
        _FRAME_CACHE_BYTES += len(data)


def _write_cached_frame(out, data):
    """Publish cached frame bytes atomically; False on failure
    (the caller then extracts for real, so the failure wording
    stays ffmpeg's). Temp sibling + replace, never a truncating
    write through a planted symlink at the evidence path."""
    import uuid
    tmp = os.path.join(
        os.path.dirname(os.path.abspath(out)),
        f".frame-{os.getpid()}-{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, out)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def _video_extension_mismatch(path, format_name, video_codec,
                              audio_codec=""):
    """Failure text when a known video extension lies about format.

    Delegates to _videofix.probe.video_extension_mismatch, shared
    with the score's container leg so the two cannot drift
    (loop-156); see there for the loop-92 rationale."""
    from ._videofix.probe import video_extension_mismatch
    return video_extension_mismatch(path, format_name, video_codec,
                                    audio_codec)


def _check_video(check, base_dir, bundle_dir):
    path = _resolve(check["path"], base_dir)
    evidence = {"path": path, "exists": os.path.isfile(path)}
    if not evidence["exists"]:
        return evidence, [f"video does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    probe = _ffprobe(path)
    if probe is None:
        return evidence, ["ffprobe failed or missing: cannot verify video"]
    fmt = probe.get("format", {})
    # Finite-or-0: a NaN duration satisfied every bound (all
    # comparisons False) and read as a verified length. Span,
    # not raw format duration: Matroska/ASF report the end
    # timestamp, so a 6s clip at a 3600s offset read as 3606s
    # and satisfied min_duration 3000 (loop-92).
    from ._videofix.probe import container_span
    duration = container_span(probe)
    # Cover art is a "video" stream with attached_pic disposition;
    # it is not the video. An mp3/m4a with a 360x640 cover satisfied
    # width/height/aspect/has_audio/min_duration here (only an
    # incidental frame-extract failure saved it) while video-score
    # already rejected it (loop-17). Same rule as _videofix.probe.
    # Judge the stream a player shows: the disposition-default
    # one. First-stream judging let a legit moving stream 0 cover
    # for the black/static default stream every player displayed
    # (loop-54); probe/analyze select the same stream.
    from ._videofix.probe import (audio_streams, mp4_faststart,
                                  pix_fmt_has_alpha,
                                  selected_audio_stream,
                                  selected_subtitle_stream,
                                  selected_video_stream,
                                  video_streams)
    video = selected_video_stream(probe)
    stream_count = len(video_streams(probe))
    # The audio a player plays, same rule as video: first-stream
    # judging let a non-default AAC track satisfy audio_codec
    # while the default silent Opus track played (loop-92).
    audio = selected_audio_stream(probe)
    audio_count = len(audio_streams(probe))
    has_audio = audio is not None
    if video is None:
        return evidence, ["no video stream found (cover art / "
                          "attached_pic does not count as video)"]
    width, height = int(video.get("width", 0)), int(video.get("height", 0))
    disp_w, disp_h = _display_dimensions(video, width, height)
    fps = _frame_rate(video)
    evidence.update({
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "display_width": disp_w,
        "display_height": disp_h,
        # SAR/rotation behind the displayed dims (loop-296):
        # coded 180x1280 at SAR 4:1 proved "720x1280" with the
        # stretch nowhere in the receipt.
        "sample_aspect_ratio": video.get(
            "sample_aspect_ratio", "") or "",
        "rotation": next(
            (side.get("rotation") for side in
             video.get("side_data_list") or []
             if isinstance(side, dict)
             and side.get("rotation") is not None),
            (video.get("tags") or {}).get("rotate", 0)),
        "aspect_ratio": round(disp_w / disp_h, 4) if disp_h else None,
        "fps": round(fps, 3),
        "video_codec": video.get("codec_name", ""),
        # Profile/level/tag (loop-257): "h264" hid High 4:4:4
        # Predictive encodes feed decoders reject.
        "video_profile": video.get("profile", "") or "",
        "video_level": video.get("level") or 0,
        "codec_tag": video.get("codec_tag_string", "") or "",
        "audio_codec": (audio or {}).get("codec_name", ""),
        "has_audio": has_audio,
        "video_stream_index": video.get("index"),
        "video_stream_count": stream_count,
        "audio_stream_index": (audio or {}).get("index"),
        "audio_stream_count": audio_count,
        "container_format": fmt.get("format_name", "") or "",
        "pix_fmt": video.get("pix_fmt", "") or "",
        "has_alpha": pix_fmt_has_alpha(video.get("pix_fmt", "")),
        "color_space": video.get("color_space", "") or "",
        "color_transfer": video.get("color_transfer", "") or "",
        "color_primaries": video.get("color_primaries", "") or "",
        "is_hdr": (video.get("color_transfer") in
                   ("smpte2084", "arib-std-b67")
                   or video.get("color_primaries") == "bt2020"),
        "subtitle_stream_count": sum(
            1 for stream in probe.get("streams", [])
            if stream.get("codec_type") == "subtitle"),
        # Colour range / field order / faststart / judged
        # subtitle track identity (loop-156): full-range,
        # interlaced, moov-at-end and wrong-language-default
        # files proved identically to clean ones, with no
        # evidence naming what was actually proved.
        "color_range": video.get("color_range", "") or "",
        "field_order": video.get("field_order", "") or "",
        "faststart": mp4_faststart(
            path, fmt.get("format_name", "") or ""),
    })
    # Judged audio identity + encode facts (loop-191): an
    # audio-description/commentary/dub default track, stream
    # bitrates and chapter count were invisible in the receipt.
    if audio is not None:
        _atags = audio.get("tags") or {}
        evidence.update({
            "audio_language": str(_atags.get("language") or ""),
            "audio_title": str(_atags.get("title")
                               or _atags.get("name") or ""),
            "audio_dispositions": sorted(
                name for name, flag in
                (audio.get("disposition") or {}).items()
                if flag and name != "default"),
        })
    for _field, _stream in (("video_bit_rate", video),
                            ("audio_bit_rate", audio)):
        try:
            evidence[_field] = int(
                (_stream or {}).get("bit_rate") or 0)
        except (TypeError, ValueError):
            evidence[_field] = 0
    evidence["chapters"] = len(probe.get("chapters") or [])
    _subtitle = selected_subtitle_stream(probe)
    if _subtitle is not None:
        _disp = _subtitle.get("disposition") or {}
        evidence.update({
            "subtitle_stream_index": _subtitle.get("index"),
            "subtitle_codec": _subtitle.get("codec_name", ""),
            "subtitle_language": str(
                (_subtitle.get("tags") or {}).get("language")
                or ""),
            "subtitle_default": bool(_disp.get("default")),
            "subtitle_forced": bool(_disp.get("forced")),
        })
    failures = []
    # Edit-list presentation longer than the container span
    # (repeat/hold/dwell elst): players present it, ffprobe
    # duration and the sample seeks below judge only the span,
    # so max_duration/not_static would prove half the timeline
    # (loop-124). A trim elst (<= span) is honoured by ffmpeg
    # and stays legal.
    from ._videofix.probe import edit_list_presentation
    presentation = edit_list_presentation(
        path, evidence["container_format"])
    if presentation:
        evidence["edit_list_presentation"] = round(presentation, 3)
        if duration >= 1.0 and presentation > \
                duration + max(1.0, duration * 0.1):
            failures.append(
                f"edit list presents {presentation:.2f}s over a "
                f"{duration:.2f}s container span (repeat/hold/"
                f"dwell segments players show but duration and "
                f"frame samples do not cover); re-mux without "
                f"the edit list")
    mismatch = _video_extension_mismatch(
        path, evidence["container_format"], evidence["video_codec"],
        evidence["audio_codec"])
    if mismatch:
        failures.append(mismatch)
    if check.get("min_duration") is not None and duration < check["min_duration"]:
        failures.append(f"duration {duration:.2f}s < min "
                        f"{check['min_duration']}s")
    if check.get("max_duration") is not None and duration > check["max_duration"]:
        failures.append(f"duration {duration:.2f}s > max "
                        f"{check['max_duration']}s")
    # Picture coverage: container duration is the LONGEST stream's.
    # A 3s picture starting at t=5 under 8s of audio satisfied
    # min_duration 7 (players show black for 5s; the quarter-sample
    # seeks landed on the first real frame and looked textured).
    # Fail when the video stream leaves a material head/tail of the
    # container without picture; small muxing offsets/audio overhang
    # stay legal under the slack below. Stream spans come from
    # stream_span: Matroska/WebM report no stream duration, so
    # the DURATION end tag is the span there -- reading only the
    # duration field skipped every tail leg on .mkv/.webm
    # (loop-308). A span neither source states skips the tail
    # leg; the sample seeks still guard the picture.
    # Relative to the container start: TS captures carry a PCR
    # start offset on every stream, which is not a black head.
    from ._videofix.probe import stream_span
    fmt_start = _probe_number(fmt.get("start_time"))
    v_start, v_dur = stream_span(video, fmt_start)
    evidence["video_start"] = round(v_start, 3)
    evidence["video_duration"] = round(v_dur, 3) if v_dur else None
    # Judged audio span too (loop-156): a late/early-ending
    # audio track is a lip-sync/hook fact the receipt hid.
    _a_start = _a_dur = 0.0
    if audio is not None:
        _a_start, _a_dur = stream_span(audio, fmt_start)
        evidence["audio_start"] = round(_a_start, 3)
        evidence["audio_duration"] = round(_a_dur, 3) \
            if _a_dur else None
    if duration >= 1.0:
        # Picture absence is black on screen: max(1s, 10%)
        # slack passed a 0.9s black head / 2s black tail
        # (loop-257, same tightening as the score coverage
        # leg). Muxing offsets stay legal under 0.75s/3%.
        slack = max(0.75, duration * 0.03)
        if v_start > slack:
            failures.append(
                f"video stream starts at {v_start:.2f}s of a "
                f"{duration:.2f}s container (no picture for the "
                f"first {v_start:.2f}s)")
        if v_dur and v_start + v_dur < duration - slack:
            failures.append(
                f"video stream ends at {v_start + v_dur:.2f}s of a "
                f"{duration:.2f}s container (picture covers "
                f"{v_dur:.2f}s; the rest is audio-only/black)")
        # Audio coverage, when the claim asserts audio
        # (loop-308): has_audio/audio_codec judged existence
        # and codec only, so a 0.2s sting under 6s of picture
        # satisfied has_audio: true + audio_codec: aac -- the
        # picture leg's mirror image, and scaffold/template
        # claims assert has_audio whenever a track exists.
        # Unasserted audio is not judged: a short sting on a
        # claim that never mentions audio breaks no promise.
        # Same slack as picture; unknown span skips the tail.
        if audio is not None and (
                check.get("has_audio") is True
                or check.get("audio_codec") is not None):
            if _a_start > slack:
                failures.append(
                    f"audio stream starts at {_a_start:.2f}s of "
                    f"a {duration:.2f}s container (no audio for "
                    f"the first {_a_start:.2f}s; has_audio/"
                    f"audio_codec claim a track that covers the "
                    f"video)")
            if _a_dur and _a_start + _a_dur < duration - slack:
                failures.append(
                    f"audio stream ends at "
                    f"{_a_start + _a_dur:.2f}s of a "
                    f"{duration:.2f}s container (audio covers "
                    f"{_a_dur:.2f}s; the rest is silent)")
    # Dimension bounds judge DISPLAYED dims (SAR + rotation),
    # like aspect_ratio and the image check's EXIF dims: coded
    # 360x640 rotated 90 displays 640x360 landscape but satisfied
    # width 360/height 640, while a landscape-coded phone clip
    # displaying 360x640 portrait failed that claim (loop-156).
    # Coded dims stay in the evidence as width/height.
    for field_name, actual, coded in (
            ("width", disp_w, width), ("height", disp_h, height)):
        shown = (f"{actual} displayed (coded {coded})"
                 if actual != coded else f"{actual}")
        if check.get(field_name) is not None and actual != check[field_name]:
            failures.append(f"video {field_name} {shown}, "
                            f"want {check[field_name]}")
        lo = check.get(f"min_{field_name}")
        if lo is not None and actual < lo:
            failures.append(f"video {field_name} {shown} < min {lo}")
        hi = check.get(f"max_{field_name}")
        if hi is not None and actual > hi:
            failures.append(f"video {field_name} {shown} > max {hi}")
    if check.get("has_audio") is not None and has_audio != check["has_audio"]:
        failures.append(f"has_audio={has_audio}, want {check['has_audio']}")
    # Stream spec: what platforms actually gate on. A 2fps slideshow,
    # a square export claimed as 9:16, or an HEVC file that will not
    # embed/play everywhere all passed duration+resolution alone.
    if check.get("aspect_ratio") is not None:
        raw = check["aspect_ratio"]
        if isinstance(raw, str):
            num, _, den = raw.partition(":")
            want = float(num) / float(den)
        else:
            want = float(raw)
        if not disp_h or not disp_w:
            failures.append("cannot verify aspect_ratio: ffprobe "
                            "reported no dimensions")
        elif abs(disp_w / disp_h - want) > 0.01 * want:
            failures.append(
                f"aspect ratio {disp_w}x{disp_h} "
                f"({disp_w / disp_h:.4f}) != {raw} ({want:.4f}) "
                f"beyond 1% tolerance")
    if check.get("min_fps") is not None or check.get("max_fps") is not None:
        if fps <= 0:
            failures.append("cannot verify fps bounds: ffprobe "
                            "reported no frame rate")
        else:
            # 29.97 must satisfy min_fps 30-style claims written
            # loosely, and 23.976 min_fps 24: allow 1% slack.
            if check.get("min_fps") is not None \
                    and fps < check["min_fps"] * 0.99:
                failures.append(f"fps {fps:.3f} < min_fps "
                                f"{check['min_fps']}")
            if check.get("max_fps") is not None \
                    and fps > check["max_fps"] * 1.01:
                failures.append(f"fps {fps:.3f} > max_fps "
                                f"{check['max_fps']}")
    # Effective (unique-picture) fps behind min_fps (loop-296):
    # avg_frame_rate alone let a 2-5 unique-fps slideshow
    # duplicated into a 30fps container satisfy min_fps 24.
    # Animation on twos and flat held-pose work legitimately
    # change picture at half the container rate, so only the
    # extreme disguise fails -- effective under a quarter of
    # the claimed rate with most frames duplicated -- and the
    # measured rate is named in the evidence either way. The
    # score's combined decode fills the same cache, so a claim
    # with both checks pays the 64x64 decode once.
    if check.get("min_fps") is not None \
            and check["min_fps"] >= 12 and fps > 0 \
            and duration >= 1.0:
        try:
            from ._videofix.analyze import frame_timing_metrics
            timing = frame_timing_metrics(
                path, stream_index=video.get("index"),
                pix_fmt=video.get("pix_fmt", "") or "",
                duration=duration)
        except Exception:
            timing = {}
        if timing.get("effective_fps") is not None:
            evidence["effective_fps"] = round(
                timing["effective_fps"], 3)
            evidence["duplicate_frame_ratio"] = round(
                timing.get("duplicate_frame_ratio") or 0.0, 4)
            if timing.get("time_weighted_fps") is not None:
                evidence["time_weighted_fps"] = round(
                    timing["time_weighted_fps"], 3)
            if timing["effective_fps"] < check["min_fps"] / 4 \
                    and (timing.get("duplicate_frame_ratio")
                         or 0.0) > 0.5:
                failures.append(
                    f"effective fps {timing['effective_fps']:.1f} "
                    f"unique pictures/s ({evidence['duplicate_frame_ratio']:.0%} "
                    f"duplicated frames in a {fps:.0f}fps "
                    f"container) < min_fps {check['min_fps']}: "
                    f"duplicated frames are not frame rate")
    for field_name, actual in (("video_codec", evidence["video_codec"]),
                               ("audio_codec", evidence["audio_codec"])):
        wanted = check.get(field_name)
        if wanted is None:
            continue
        if not actual:
            failures.append(f"cannot verify {field_name}: no "
                            f"{field_name.split('_')[0]} stream/codec "
                            f"reported by ffprobe")
        elif not _codec_allowed(actual, wanted):
            failures.append(f"{field_name} {actual!r} not in "
                            f"allowed {wanted!r}")
    # Extract a frame as visual evidence.
    ffmpeg = safe_which("ffmpeg")
    frame_at = check.get("frame_at", min(1.0, duration / 2 if duration else 0))
    if ffmpeg:
        out_dir = bundle_dir or os.path.join(
            os.path.dirname(os.path.abspath(path)), ".showproof-evidence")
        os.makedirs(out_dir, exist_ok=True)
        # Without a bundle the frame dir is shared by every check on
        # this file (and same-stem siblings a.mp4/a.mov): name it per
        # check, or parallel extracts overwrite/unlink each other's
        # frame and blank-guard samples mid-decode. In a bundle the
        # per-check subdir already separates them.
        suffix = "" if bundle_dir else _evidence_suffix()
        # Alpha video extracts as PNG: a JPEG drops alpha, so a
        # fully transparent (invisible) video's hidden RGB passed
        # blank/not_static as textured moving picture (loop-54).
        # PNG keeps alpha; the stdev/structure legs composite it.
        frame_ext = ".png" if evidence["has_alpha"] else ".jpg"
        frame = _claim_evidence_path(os.path.join(
            out_dir,
            f"frame-{os.path.splitext(os.path.basename(path))[0]}"
            f"{suffix}{frame_ext}"))
        # Main frame + blank-guard samples are independent seeks into the
        # same file; extract them concurrently (subprocess-bound).
        # Results/failures below are identical to the sequential form.
        not_static = check.get("not_static") is True
        sample_jobs = []
        if duration >= 0.2:
            # Seven samples at irregular fractions, not three
            # quarters: a 92%-black video with textured flashes
            # exactly at 25/50/75% (and the default frame_at) passed
            # the blank guard, and round eighths align with the
            # same flashes (loop-17). Fixed points are still
            # gameable in principle -- the score check's blackdetect
            # is the full-decode proof -- but majority-blank across
            # irregular samples is a real sanity bar.
            sample_jobs = [(at, frame + f".{int(at * 1000)}{frame_ext}")
                           for at in _video_sample_times(
                               duration, fps, v_start, v_dur)]

        # Jobs sharing a timestamp (frame_at on a quarter mark is
        # the common case) share one seek/decode: one ffmpeg with
        # an output per job writes byte-identical JPEGs to the
        # separate runs, at their own qualities.
        jobs = [(frame_at, frame, "3")] + [
            (at, tmp, "5") for at, tmp in sample_jobs]
        # Serve repeat extracts of this exact file from the frame
        # cache; only misses pay an ffmpeg seek/decode.
        video_key = _file_key(path)
        stream_index = video.get("index", 0)
        job_keys = [
            (video_key, at, stream_index, quality, frame_ext)
            if video_key is not None else None
            for at, _out, quality in jobs]
        procs = [None] * len(jobs)
        groups: dict = {}
        for index, (at, out, quality) in enumerate(jobs):
            hit = _frame_cache_get(job_keys[index])
            if hit is not None and _write_cached_frame(out, hit[1]):
                procs[index] = subprocess.CompletedProcess(
                    [], 0, stdout="", stderr=hit[0])
            else:
                groups.setdefault(at, []).append(
                    (index, out, quality))

        def _extract_group(at, outputs):
            cmd = [ffmpeg, "-v", "error", "-y", "-ss", str(at),
                   "-i", path]
            for _index, out, quality in outputs:
                # Map the stream the spec fields measured: default
                # selection picks the "best" video stream, so with
                # several video streams the evidence frame could
                # come from a different stream than width/codec did.
                cmd += ["-map", f"0:{video.get('index', 0)}",
                        "-frames:v", "1", "-q:v", quality, out]
            return subprocess.run(cmd, capture_output=True,
                                  text=True, timeout=120,
                                  env=safe_env())

        if groups:
            with ThreadPoolExecutor(max_workers=len(groups)) as pool:
                futures = {pool.submit(_extract_group, at, outputs):
                           outputs
                           for at, outputs in groups.items()}
                for future, outputs in futures.items():
                    result = future.result()
                    for index, _out, _quality in outputs:
                        procs[index] = result
            # Cache the fresh extracts, but only if the video is
            # still the file that was keyed: a swap mid-extract
            # must not store the new file's frames (or its clean
            # stderr) under the old identity.
            if video_key is not None \
                    and _file_key(path) == video_key:
                for outputs in groups.values():
                    for index, out, _quality in outputs:
                        result = procs[index]
                        if result.returncode != 0:
                            continue
                        try:
                            if os.path.getsize(out) \
                                    > _FRAME_CACHE_ENTRY_CAP:
                                continue
                            with open(out, "rb") as fh:
                                data = fh.read(
                                    _FRAME_CACHE_ENTRY_CAP + 1)
                        except OSError:
                            continue
                        _frame_cache_put(job_keys[index],
                                         result.stderr or "", data)
        proc, sample_procs = procs[0], procs[1:]
        # Decoder errors during the sampled extracts
        # (loop-257): error concealment produces a frame and
        # exit 0 over corrupt GOPs, so a mid-stream-corrupt
        # file passed blank/not_static on concealed pixels.
        # Count per extract group (shared-timestamp jobs share
        # one decode); >=10 in one group is a corrupt picture,
        # not a capture glitch. The score leg counts the full
        # decode; this judges what the samples touched.
        from ._videofix.probe import count_decode_errors
        _decode_errors = max(
            (count_decode_errors(p.stderr or "")
             for p in {id(p): p for p in procs}.values()),
            default=0)
        evidence["decode_error_count"] = _decode_errors
        if _decode_errors >= 10:
            failures.append(
                f"video decoder reported {_decode_errors} errors "
                f"extracting sampled frames (corrupt frames "
                f"hidden by error concealment are not verified "
                f"picture)")
        if proc.returncode == 0 and os.path.isfile(frame):
            evidence["frame"] = frame
            evidence["frame_at"] = frame_at
            # Stdev decodes are independent ffmpeg runs like the
            # extracts above; do main + blank-guard samples concurrently
            # instead of four sequential decodes. Order/results and
            # failure wording are identical to the sequential form.
            sample_tmps = [tmp for (at, tmp), p2
                           in zip(sample_jobs, sample_procs)
                           if p2.returncode == 0 and os.path.isfile(tmp)]
            with ThreadPoolExecutor(
                    max_workers=1 + len(sample_tmps)) as pool:
                stdev_future = pool.submit(_image_stdev, frame)
                sample_futures = [pool.submit(_image_stdev, tmp)
                                  for tmp in sample_tmps]
                stdev = stdev_future.result()
                sampled = [f.result() for f in sample_futures]
            # Motion gate (opt-in not_static, scaffold sets it):
            # a frozen textured frame passes every blank/spec test
            # while proving no render happened. Compare the first
            # sampled frame against each later sample; a real
            # video changes somewhere across seven irregular
            # points, a static loop differs only by codec noise.
            structure = None
            if not_static and len(sample_tmps) >= 2:
                structure = _structural_motion(sample_tmps)
                if structure is not None:
                    evidence["structural_motion"] = structure
            if any(check.get(f) is not None
                   for f in AESTHETIC_FIELDS):
                # Median sampled-frame aesthetic metrics: one
                # rich title card cannot carry a plain film.
                rows = []
                from .visual import image_metrics
                for tmp in sample_tmps or [frame]:
                    decoded = image_metrics(tmp, visual_qa=True)
                    qa = (decoded.get("metrics") or {}).get(
                        "visual_qa")
                    if isinstance(qa, dict):
                        rows.append(qa)
                if rows:
                    def _median(values):
                        ordered = sorted(values)
                        mid = len(ordered) // 2
                        return (ordered[mid] if len(ordered) % 2
                                else (ordered[mid - 1]
                                      + ordered[mid]) / 2)
                    metrics = {
                        metric: round(_median(
                            [row[metric] for row in rows]), 6)
                        for _f, metric, *_rest in AESTHETIC_BOUNDS}
                    metrics["aesthetic_richness_score"] = round(
                        _median([row["aesthetic_richness_score"]
                                 for row in rows]), 1)
                    metrics["frames_sampled"] = len(rows)
                    metrics["warnings"] = sorted({
                        warning for row in rows
                        for warning in row.get("warnings", [])
                        if any(word in warning for word in (
                            "palette", "subject coverage",
                            "composition mass", "hierarchy",
                            "gradient/texture"))})
                    evidence["aesthetic_richness"] = metrics
                    failures += _aesthetic_failures(
                        check, metrics, "video")
                else:
                    failures += _aesthetic_failures(
                        check, None, "video")
            for tmp in sample_tmps:
                os.unlink(tmp)
            evidence["frame_luma_stdev"] = stdev
            if stdev is None:
                failures.append(f"could not decode extracted frame "
                                f"at {frame_at}s to verify it is not "
                                f"blank")
            elif stdev < 2.0:
                failures.append(f"extracted frame at {frame_at}s looks "
                                f"blank (luma stdev {stdev})")
            # One good frame can hide a black video: the samples
            # above guard it, short clips included -- a 0.9s video
            # textured for 0.1s then black passed with frame_at in
            # the good part when this leg required >=1s (loop-54).
            if sample_jobs:
                evidence["sampled_frame_stdevs"] = sampled
                blank = sum(1 for s in sampled if s is not None and s < 2.0)
                if len(sampled) < len(sample_jobs) \
                        or any(s is None for s in sampled):
                    # Frames that cannot be extracted/decoded across
                    # the runtime are not evidence the video is fine:
                    # a short/corrupt tail must not hide behind one
                    # good frame at the start.
                    failures.append(
                        f"could not sample frames across the video "
                        f"(got {len(sampled)} of {len(sample_jobs)} "
                        f"samples, stdevs {sampled}); duration/content "
                        f"past the opening is unverified")
                elif blank * 2 > len(sampled):
                    failures.append(
                        f"video looks mostly blank/black: {blank}/"
                        f"{len(sampled)} sampled frames are flat "
                        f"(stdevs {sampled})")
            if not_static:
                if len(sample_tmps) < 2 or structure is None:
                    failures.append(
                        "could not verify the video moves "
                        "(not_static): too few sampled frames "
                        f"({len(sample_tmps)}) or undecodable "
                        "samples; a frozen frame is unverified, "
                        "not proven moving")
                elif not structure["moving"]:
                    failures.append(
                        f"video looks static/frozen: sampled frames "
                        f"show no structural change (edge diff "
                        f"{structure['edge_diff']}, changed "
                        f"{structure['changed_fraction']:.1%} of the "
                        f"picture area across {len(sample_tmps)} "
                        f"samples); grain, noise overlays, "
                        f"brightness/hue pulsing, corner overlays "
                        f"and letterbox bars over "
                        f"one still are not motion (remove "
                        f"not_static if a static card is the "
                        f"claimed deliverable)")
        else:
            for at, tmp in sample_jobs:
                if os.path.isfile(tmp):
                    os.unlink(tmp)
            failures.append(f"could not extract frame at {frame_at}s: "
                            f"{proc.stderr.strip()[:200]}")
    else:
        failures.append("ffmpeg missing: cannot extract frame evidence, "
                        "video not visually verified")
    return evidence, failures


# ---------------------------------------------------------- video-score ---

class _SlopgoneMissing(RuntimeError):
    """No scoring engine: no real slopgone, vendored engine broken,
    and no slopgone CLI on PATH."""


# Scoring is the slowest check (full audio+video decode); the same
# file+profile+captions flag scored twice in one process (duplicate
# video-score checks, fix's re-score of an unchanged file, watch
# iterations) must not pay it twice. Keyed by _file_key identity so
# a changed file re-scores. Only successes cached; deep-copied in
# and out so caller mutation cannot poison the cache.
_SCORE_CACHE: dict = {}


def _apply_cap_probe(result: dict, path: str, profile: str,
                     audio_stream: int | None = None) -> dict:
    """Swarm3 cap legs for engines that do not know them.

    The vendored engine measures and caps internally; an
    external slopgone (preferred for single-track speech)
    reports neither speech-presence nor test-pattern, so its
    100 for a sine under a colour chart must not reach the
    receipt. Measure the capped probe here and append the
    same zero-weight legs; _cap_static_score then applies
    the caps from their statuses. Any probe failure leaves
    the result untouched (legs unmeasured, never invented)."""
    if not isinstance(result, dict) \
            or result.get("via") == "vendored":
        return result
    names = {c.get("name") for c in result.get("checks", [])
             if isinstance(c, dict)}
    if {"speech-presence", "test-pattern", "sound-sync",
            "edge-clipping", "contrast", "subject-travel",
            "motion-smoothness", "scene-variety",
            "label-collision", "subtitle-safe-zone",
            "aesthetic-richness",
            "palette-richness", "subject-scale",
            "composition-thirds", "easing", "depth-layers",
            "title-reveal"} <= names:
        return result
    try:
        from ._videofix.analyze import (
            cached_video_leg, cap_probe_metrics,
            frame_timing_metrics)
        from ._videofix.probe import probe
        from ._videofix.score import evaluate_cap_legs
        info = probe(path, audio_stream=audio_stream)
        metrics = cap_probe_metrics(info)
        # Visual-quality legs also read the frame-timing
        # series (judder) and structural change (variety);
        # timing rides its cache (one 64x64 decode at most),
        # structural reads the cached video leg.
        metrics.update(frame_timing_metrics(
            path, stream_index=info.video_stream_index,
            pix_fmt=info.pix_fmt, duration=info.duration))
        leg = cached_video_leg(path) or {}
        if leg.get("structural_max_diff") is not None:
            metrics["structural_max_diff"] = \
                leg["structural_max_diff"]
        legs, _cap = evaluate_cap_legs(
            metrics, profile=profile, duration=info.duration,
            has_audio=bool(info.has_audio),
            has_video=bool(info.has_video))
    except Exception:
        return result
    if not legs:
        return result
    result = {**result, "checks": [
        *(result.get("checks") or []),
        *({"name": name, "status": status, "detail": detail,
           "fixable": False}
          for name, status, detail in legs
          if name not in names)]}
    for field_name in ("audio_env_cv", "audio_centroid_cv",
                       "picture_saturation",
                       "picture_unique_colors",
                       "sync_correlation",
                       "sync_best_correlation",
                       "sync_best_lag_seconds",
                       "sync_audio_events",
                       "sync_visual_events",
                       "edge_detail_ratio",
                       "edge_persistent_ratio",
                       "contrast_range", "subject_travel",
                       "subject_area_ratio",
                       "motion_diff_cv",
                       "motion_diff_autocorr",
                       "label_collision_frame_ratio",
                       "subtitle_intrusion_ratio",
                       "aesthetic_palette_hues",
                       "aesthetic_palette_harmony",
                       "aesthetic_subject_coverage",
                       "aesthetic_composition_balance",
                       "aesthetic_hierarchy_layers",
                       "aesthetic_gradient_texture",
                       "aesthetic_richness_score",
                       "palette_saturation",
                       "subject_scale_height_ratio",
                       "subject_scale_area_ratio",
                       "composition_center_lock_ratio",
                       "composition_thirds_distance",
                       "easing_jerk_ratio",
                       "depth_background_detail_ratio",
                       "depth_parallax_ratio",
                       "title_detail_peak_ratio",
                       "title_reveal_ratio"):
        if metrics.get(field_name) is not None:
            result[field_name] = round(metrics[field_name], 4)
    for field_name in ("subject_zones",
                       "subject_motion_samples",
                       "scene_palette_variety",
                       "palette_hue_bins",
                       "depth_detail_bands"):
        if metrics.get(field_name) is not None:
            result[field_name] = metrics[field_name]
    return result


def _slopgone_score(path: str, captions_burned: bool = False,
                    timeout: int = 600, profile: str = "speech",
                    audio_stream: int | None = None) -> dict:
    import copy
    key = _file_key(path)
    cache_key = (key, bool(captions_burned), profile, audio_stream) \
        if key is not None else None
    if cache_key is not None:
        with _CACHE_LOCK:
            hit = _SCORE_CACHE.get(cache_key)
        if hit is not None:
            return copy.deepcopy(hit)
    _raw_result = _slopgone_score_uncached(
        path, captions_burned=captions_burned, timeout=timeout,
        profile=profile, audio_stream=audio_stream)
    # Container span for the black-ratio cap: the raw probe is
    # cached by the scoring path above, so this is a dict hit.
    _duration = 0.0
    try:
        from ._videofix.probe import cached_raw_ffprobe, \
            container_span
        _cached = cached_raw_ffprobe(path)
        if _cached:
            _duration = container_span(_cached)
    except Exception:
        _duration = 0.0
    result = _cap_static_score(
        _apply_cap_probe(_raw_result, path, profile,
                         audio_stream=audio_stream),
        profile=profile,
        captions_burned=captions_burned, duration=_duration)
    if cache_key is not None:
        with _CACHE_LOCK:
            if len(_SCORE_CACHE) > 64:
                _SCORE_CACHE.clear()
            _SCORE_CACHE[cache_key] = copy.deepcopy(result)
    return result


def _cap_static_score(result: dict, profile: str = "speech",
                      captions_burned: bool = False,
                      duration: float = 0.0) -> dict:
    """Cap unproven post-ready claims below 85 for any engine.

    The vendored engine caps internally; an external slopgone
    (preferred for single-track speech) does not know the caps,
    and its 85 for a 100%-frozen still (loop-96), or its 100 for
    a silent/captionless clip whose speech legs skipped out of
    the denominator (loop-124), must not reach the receipt as
    post-ready. Same for a container/extension lie and a
    materially black picture (loop-156): the black cap needs
    the container span, which the caller passes from the cached
    probe; unknown duration leaves the vendored cap as the only
    black guard. A materially frozen picture (>1s and >15% of
    runtime, e.g. frozen head/tail padding or a long end-card
    under a moving head) caps the same way (loop-191/296),
    parsed from the frozen leg's percent detail."""
    if not isinstance(result, dict):
        return result
    statuses = {c.get("name"): c.get("status")
                for c in result.get("checks", [])
                if isinstance(c, dict)}
    capped = statuses.get("frozen-frames") == "fail" and \
        statuses.get("visual-change") == "fail"
    if profile == "speech" and statuses.get("captions") in (
            "skip", "fail"):
        capped = True
    if profile == "speech" and statuses.get("loudness") == "skip":
        capped = True
    if statuses.get("container") == "fail":
        capped = True
    # Loop-257 zero-weight cap legs, same parity rule.
    if any(statuses.get(name) == "fail" for name in
           ("picture-area", "decode-errors",
            "structural-change")):
        capped = True
    # Swarm3 cap legs, same parity rule: test-pattern fail and
    # speech-presence warn cap below post-ready; speech-
    # presence fail and a bed-flat sfx-restraint fail cap
    # below "close" (handled with stream-coverage below).
    if statuses.get("test-pattern") == "fail" \
            or statuses.get("speech-presence") == "warn" \
            or statuses.get("sfx-restraint") == "fail":
        capped = True
    if duration and statuses.get("black-frames") == "fail":
        for _check in result.get("checks", []):
            if not isinstance(_check, dict) or \
                    _check.get("name") != "black-frames":
                continue
            _match = re.search(r"([\d.]+)s black",
                               str(_check.get("detail") or ""))
            if _match:
                _black = float(_match.group(1))
                if _black > 1.0 and _black / duration > 0.15:
                    capped = True
    if duration and statuses.get("frozen-frames") == "fail":
        for _check in result.get("checks", []):
            if not isinstance(_check, dict) or \
                    _check.get("name") != "frozen-frames":
                continue
            _match = re.search(r"([\d.]+)% frozen",
                               str(_check.get("detail") or ""))
            if _match:
                _ratio = float(_match.group(1)) / 100.0
                # Same bar as the vendored leg (loop-296):
                # >1s and >15% frozen caps, parity with black.
                if _ratio > 0.15 and _ratio * duration > 1.0:
                    capped = True
    if capped and isinstance(result.get("score"), (int, float)) \
            and result["score"] > 84:
        result = {**result, "score": 84,
                  "grade": "close" if result.get("grade")
                  == "post-ready" else result.get("grade", "")}
    # Coverage failure caps below "close" in the vendored
    # engine; an external engine reporting the leg without
    # the cap must not reach the receipt above it (loop-257).
    # Same for speech-presence fail and the bed-flat
    # sfx-restraint fail (swarm3; the flat-bed verdict rides
    # in the leg detail, the only channel an external result
    # carries).
    # An external engine too old to report stream-coverage at
    # all leaves the uncovered tail unverified (loop-92): its
    # score must not reach the receipt above the coverage cap
    # just because the leg is absent rather than failing. The
    # import path falls back to the vendored engine below, so
    # this guards the CLI path (vendored unavailable).
    if result.get("via") in ("import", "cli") \
            and "stream-coverage" not in statuses \
            and isinstance(result.get("score"), (int, float)) \
            and result["score"] > 64:
        result = {**result, "score": 64,
                  "grade": "needs work" if result.get("grade")
                  in ("post-ready", "close")
                  else result.get("grade", "")}
    bed_flat = any(
        isinstance(_check, dict)
        and _check.get("name") == "sfx-restraint"
        and _check.get("status") == "fail"
        and "capped at 64" in str(_check.get("detail") or "")
        for _check in result.get("checks", []))
    if (statuses.get("stream-coverage") == "fail"
            or statuses.get("speech-presence") == "fail"
            or bed_flat) \
            and isinstance(result.get("score"), (int, float)) \
            and result["score"] > 64:
        result = {**result, "score": 64,
                  "grade": "needs work" if result.get("grade")
                  in ("post-ready", "close")
                  else result.get("grade", "")}
    return result


def _slopgone_score_uncached(path: str, captions_burned: bool = False,
                             timeout: int = 600,
                             profile: str = "speech",
                             audio_stream: int | None = None) -> dict:
    """Score a video; returns {score, grade, profile, checks, via}.

    Real slopgone import first, vendored engine second, CLI subprocess
    last. Raises _SlopgoneMissing when none works — the caller turns
    that into a FAIL, never a pass. A non-default profile is only
    understood by the vendored engine, so it forces that path: an
    sfx claim must never be silently scored as speech by an external
    engine that does not know the field. Same for an explicit
    ``audio_stream`` and for multi-track files (loop-96): which
    track the silence/loudness legs judge must be the claimed /
    disposition-default track, recorded in the evidence -- an
    external engine's stream choice is not that contract.
    """
    multi_track = False
    if audio_stream is None and profile == "speech":
        try:
            from ._videofix.probe import (audio_streams, container_span,
                                          edit_list_presentation,
                                          raw_ffprobe,
                                          selected_audio_stream,
                                          selected_video_stream,
                                          subtitle_streams,
                                          video_extension_mismatch)
            data, _detail = raw_ffprobe(path)
            if data:
                video = selected_video_stream(data) or {}
                audio = selected_audio_stream(data) or {}
                # Vendored-only legs (loop-124): soft-subtitle
                # caption measurement, missing-audio speech
                # failure, HDR colour cap, edit-list
                # presentation. An external engine skipping
                # those legs scored silent/captionless/HDR/
                # repeat-edit files 100 post-ready. Container/
                # extension lie likewise (loop-156).
                multi_track = (
                    len(audio_streams(data)) > 1
                    or not audio_streams(data)
                    or bool(subtitle_streams(data))
                    or bool(video_extension_mismatch(
                        path,
                        (data.get("format") or {}).get(
                            "format_name", ""),
                        video.get("codec_name", ""),
                        audio.get("codec_name", "")))
                    or video.get("color_transfer") in
                    ("smpte2084", "arib-std-b67")
                    or video.get("color_primaries") == "bt2020"
                    or (edit_list_presentation(
                        path, (data.get("format") or {}).get(
                            "format_name", "")) or 0)
                    > container_span(data)
                    + max(1.0, container_span(data) * 0.1))
        except Exception:
            multi_track = False
    if profile != "speech" or audio_stream is not None or multi_track:
        from ._videofix.analyze import analyze
        from ._videofix.probe import probe
        from ._videofix.score import score
        result = score(analyze(probe(path, audio_stream=audio_stream)),
                       captions_burned=captions_burned, profile=profile)
        return {**result, "via": "vendored"}
    try:
        # `python -m showproof` puts the cwd on sys.path: a slopgone/
        # package sitting in the (untrusted) claim directory would
        # otherwise be imported and executed here, and could report
        # any score it likes. Only import an installed slopgone.
        import importlib.util
        spec = importlib.util.find_spec("slopgone")
        origin = os.path.realpath(spec.origin) if spec and spec.origin \
            else ""
        cwd = os.path.realpath(os.getcwd())
        if not origin or origin == cwd or origin.startswith(cwd + os.sep):
            raise ImportError("slopgone in cwd is not trusted")
        from slopgone.analyze import analyze
        from slopgone.probe import probe
        from slopgone.score import score
    except ImportError:
        pass
    else:
        result = score(analyze(probe(path)),
                       captions_burned=captions_burned)
        names = {c.get("name") for c in result.get("checks", [])
                 if isinstance(c, dict)}
        if "stream-coverage" not in names:
            # External engine predates the coverage leg: an
            # uncovered tail would score post-ready unverified
            # (loop-92). The vendored engine measures it.
            pass
        else:
            return {**result, "via": "import"}
    try:
        from ._videofix.analyze import analyze
        from ._videofix.probe import probe
        from ._videofix.score import score
    except ImportError:
        pass
    else:
        result = score(analyze(probe(path)),
                       captions_burned=captions_burned)
        return {**result, "via": "vendored"}
    exe = safe_which("slopgone")
    if not exe:
        raise _SlopgoneMissing(
            "no video-score engine available (real slopgone not "
            "importable, vendored engine failed to load, no slopgone "
            "CLI on PATH); video-score cannot verify quality — "
            "reinstall showproof, or install slopgone from its source "
            "checkout (it is not on PyPI)")
    cmd = [exe, "score", path, "--json"]
    if captions_burned:
        cmd.append("--captions-burned")
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, env=safe_env())
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(
            f"slopgone CLI gave no JSON (exit {proc.returncode}): "
            f"{(proc.stderr or proc.stdout).strip()[:300]}")
    result = payload.get("before", payload)
    if "score" not in result:
        raise RuntimeError(f"slopgone CLI JSON has no score: "
                           f"{str(payload)[:300]}")
    return {**result, "via": "cli"}


def _check_video_score(check, base_dir, bundle_dir):
    path = _resolve(check["path"], base_dir)
    min_score = check["min_score"]
    profile = check.get("profile", "speech")
    evidence = {"path": path, "exists": os.path.isfile(path),
                "min_score": min_score, "profile": profile}
    if not evidence["exists"]:
        return evidence, [f"video does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    try:
        result = _slopgone_score(
            path,
            captions_burned=bool(check.get("captions_burned", False)),
            timeout=check.get("timeout", 600), profile=profile,
            audio_stream=check.get("audio_stream"))
    except _SlopgoneMissing as exc:
        evidence["slopgone"] = "missing"
        return evidence, [str(exc)]
    except subprocess.TimeoutExpired:
        return evidence, [f"slopgone timed out after "
                          f"{check.get('timeout', 600)}s scoring {path}"]
    except Exception as exc:  # scoring error is a FAIL with proof
        return evidence, [f"slopgone could not score video: "
                          f"{type(exc).__name__}: {exc}"]
    evidence.update({
        "score": result["score"],
        "grade": result.get("grade", ""),
        "checks": result.get("checks", []),
        "via": result.get("via", ""),
    })
    # Record the judged audio track (loop-96) when the engine
    # reports it; absent only from an external engine on a
    # single-track file, where the track is unambiguous anyway.
    evidence["captions_burned"] = bool(
        check.get("captions_burned", False))
    for field_name in ("audio_stream", "audio_stream_index",
                       "audio_streams", "captions_source",
                       "subtitle_stream_index", "subtitle_coverage",
                       "is_hdr", "edit_presentation",
                       # Container/codec/colour/timing identity
                       # (loop-156).
                       "container_format", "video_codec",
                       "audio_codec", "color_range", "field_order",
                       "subtitle_language", "subtitle_forced",
                       "video_start", "audio_start",
                       # Judged-track identity + encode facts
                       # (loop-191).
                       "audio_language", "audio_title",
                       "audio_dispositions", "pix_fmt",
                       "color_space", "video_bit_rate",
                       "audio_bit_rate", "chapters",
                       # Audible-band levels (loop-203).
                       "audio_mean_volume_db", "audible_mean_db",
                       "audio_out_of_band",
                       # Stereo honesty + invisible cues
                       # (loop-217).
                       "channel_rms_db", "mono_mean_db",
                       "audio_channel_fault",
                       "subtitle_invisible_cues",
                       # Timing/field/range honesty (loop-296).
                       "effective_fps", "duplicate_frame_ratio",
                       "time_weighted_fps", "max_frame_gap",
                       "interlaced_ratio", "coded_width",
                       "coded_height", "sample_aspect_ratio",
                       "rotation", "video_profile", "video_level",
                       "codec_tag", "active_picture_ratio",
                       "bar_fraction", "decode_error_count",
                       "structural_max_diff",
                       # Cap-probe metrics (swarm3).
                       "audio_env_cv", "audio_centroid_cv",
                       "picture_saturation",
                       "picture_unique_colors",
                       "sync_correlation",
                       "sync_best_correlation",
                       "sync_best_lag_seconds",
                       "sync_audio_events",
                       "sync_visual_events",
                       # Visual-quality metrics (vis/dec17-3).
                       "edge_detail_ratio",
                       "edge_persistent_ratio",
                       "contrast_range", "subject_travel",
                       "subject_zones", "subject_area_ratio",
                       "subject_motion_samples",
                       "scene_palette_variety",
                       "motion_diff_cv",
                       "motion_diff_autocorr",
                       "label_collision_frame_ratio",
                       "subtitle_intrusion_ratio",
                       "aesthetic_palette_hues",
                       "aesthetic_palette_harmony",
                       "aesthetic_subject_coverage",
                       "aesthetic_composition_balance",
                       "aesthetic_hierarchy_layers",
                       "aesthetic_gradient_texture",
                       "aesthetic_richness_score",
                       # Beauty metrics (beauty/dec18-5).
                       "palette_hue_bins", "palette_saturation",
                       "subject_scale_height_ratio",
                       "subject_scale_area_ratio",
                       "composition_center_lock_ratio",
                       "composition_thirds_distance",
                       "easing_jerk_ratio", "depth_detail_bands",
                       "depth_background_detail_ratio",
                       "depth_parallax_ratio",
                       "title_detail_peak_ratio",
                       "title_reveal_ratio"):
        if result.get(field_name) is not None:
            evidence[field_name] = result[field_name]
    failures = []
    if any(check.get(f) is not None for f in AESTHETIC_FIELDS):
        metrics = {
            "palette_hue_families": result.get(
                "aesthetic_palette_hues"),
            "palette_harmony": result.get(
                "aesthetic_palette_harmony"),
            "subject_coverage_ratio": result.get(
                "aesthetic_subject_coverage"),
            "composition_balance": result.get(
                "aesthetic_composition_balance"),
            "hierarchy_layers": result.get(
                "aesthetic_hierarchy_layers"),
            "gradient_texture_ratio": result.get(
                "aesthetic_gradient_texture"),
            "aesthetic_richness_score": result.get(
                "aesthetic_richness_score"),
        }
        evidence["aesthetic_richness"] = metrics
        failures += _aesthetic_failures(check, metrics, "video")
    if result["score"] < min_score:
        failing = [c["name"] for c in result.get("checks", [])
                   if c.get("status") == "fail"]
        detail = (f"slopgone score {result['score']}/100 "
                  f"({result.get('grade', '?')}, {profile} profile) "
                  f"< min_score {min_score}")
        if failing:
            detail += f"; failing checks: {', '.join(failing)}"
        failures.append(detail)
    return evidence, failures


# ----------------------------------------------------------------- url ---

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so expect_status can assert the 3xx itself."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _origin(url: str):
    try:
        parts = urllib.parse.urlparse(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if port is None:
        port = 443 if scheme == "https" else 80
    host = (parts.hostname or "").lower()
    if host and not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except (UnicodeError, ValueError):
            pass
    return scheme, host, port


_HOP_BY_HOP_HEADERS = frozenset({
    "host", "connection", "proxy-connection", "keep-alive", "te",
    "trailer", "upgrade", "proxy-authorization"})


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to http/https: a 302 to file:///etc/...
    must not turn a url check into a local-file read.

    urllib copies every request header onto the redirected request,
    so Authorization/Cookie/API-key headers would leak to whatever
    origin a redirect points at. Strip sensitive headers when the
    origin changes (scheme/host/port — an https->http downgrade
    included); same-origin redirects keep them, so an auth-wall
    flow still works. Hop-by-hop headers (Host above all: a copied
    Host names the previous origin to the next one) are stripped on
    every redirect and regenerated for the new URL. Userinfo in the
    redirect target becomes its own Basic auth instead of breaking
    the Host header. Each followed hop is appended to `chain` (when
    given) so evidence can show the path taken, downgrades included.
    """
    def __init__(self, chain=None, secret_sink=None):
        super().__init__()
        self._chain = chain
        self._secret_sink = secret_sink

    def http_error_302(self, req, fp, code, msg, headers):
        # Inspect the raw Location before urllib quotes/joins it: a
        # backslash or tab is a path character to urllib but a
        # separator (or stripped) to a browser, so "/\\evil.example/"
        # is same-origin here and cross-origin in Chromium — the
        # probe and the screenshot would judge different pages.
        if _response_malformed_headers(fp):
            # A malformed line truncated the header block: the
            # Location/Set-Cookie judged may not be the ones
            # served (or a later one was dropped entirely).
            raise urllib.error.URLError(
                "redirect response carries a malformed header "
                "line; its headers cannot be verified")
        if headers is not None:
            locations = []
            for name in ("Location", "URI"):
                for value in headers.get_all(name) or []:
                    locations.append(value)
                    if "\\" in value or any(
                            ch in value for ch in "\t\r\n"):
                        raise urllib.error.URLError(
                            "redirect Location with backslash/control "
                            f"characters refused: "
                            f"{_short_repr(_redact_url(value))}")
                    stripped = value.strip()
                    if re.match(r"https?:(?!//)", stripped,
                                re.IGNORECASE) \
                            or re.match(r"https?:///", stripped,
                                        re.IGNORECASE) \
                            or stripped.startswith("///"):
                        # "http:host/path", "http:///path" and
                        # "///host/path": a browser's URL parser
                        # reads host/path as the authority (a
                        # different origin, credentials stripped),
                        # urllib joins it as a same-origin path
                        # (credentials kept) — the two fetch
                        # different pages, so refuse the form.
                        raise urllib.error.URLError(
                            "redirect Location with ambiguous "
                            "scheme/slash form refused: "
                            f"{_short_repr(_redact_url(value))}")
            if len({v.strip() for v in locations}) > 1:
                # Duplicate differing Location headers: urllib takes
                # the first, other clients combine or take another —
                # which target was "the" redirect is ambiguous, so
                # following one silently proves the wrong page.
                raise urllib.error.URLError(
                    "redirect response carries conflicting Location "
                    "headers; target cannot be verified: "
                    + _short_repr([_redact_url(v)
                                   for v in locations]))
            if self._secret_sink is not None:
                for value in headers.get_all("Set-Cookie") or []:
                    self._secret_sink.extend(
                        _collect_set_cookie_secrets([value]))
            for name in ("Location", "URI"):
                values = headers.get_all(name) or []
                # Browsers strip leading/trailing spaces from the
                # Location value; urllib quotes a trailing space
                # into the path ("/target  " -> /target%20%20, a
                # different page that usually 404s).
                if values and len({v.strip() for v in values}) == 1 \
                        and any(v != v.strip() for v in values):
                    del headers[name]
                    headers[name] = values[0].strip()
        # Follow it ourselves instead of super(): urllib drains
        # the redirect body with an unbounded fp.read() before
        # following, so a 302 carrying an 8MB (or endless, or
        # trickling) body held the check to the total deadline
        # -- or filled memory inside it -- for a body nobody
        # judges. Each hop is a fresh Connection: close request
        # and a browser cancels the redirect body, so close it
        # unread and fetch the target. The join/quote/loop
        # bookkeeping below mirrors urllib's exactly.
        if headers is not None and "location" in headers:
            newurl = headers["location"]
        elif headers is not None and "uri" in headers:
            newurl = headers["uri"]
        else:
            return None
        urlparts = urllib.parse.urlparse(newurl)
        if urlparts.scheme not in ("http", "https", "ftp", ""):
            raise urllib.error.HTTPError(
                newurl, code,
                f"{msg} - Redirection to url '{newurl}' is not "
                f"allowed", headers, fp)
        if not urlparts.path and urlparts.netloc:
            urlparts = urlparts._replace(path="/")
            newurl = urllib.parse.urlunparse(urlparts)
        newurl = urllib.parse.quote(
            newurl, encoding="iso-8859-1",
            safe="!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        try:
            new = self.redirect_request(req, fp, code, msg,
                                        headers, newurl)
        except urllib.error.HTTPError:
            raise  # its body is read (capped) by the caller
        except Exception:
            try:
                fp.close()
            except Exception:
                pass
            raise
        if new is None:
            return None
        if hasattr(req, "redirect_dict"):
            visited = new.redirect_dict = req.redirect_dict
            if visited.get(newurl, 0) >= self.max_repeats \
                    or len(visited) >= self.max_redirections:
                raise urllib.error.HTTPError(
                    req.full_url, code, self.inf_msg + msg,
                    headers, fp)
        else:
            visited = new.redirect_dict = req.redirect_dict = {}
        visited[newurl] = visited.get(newurl, 0) + 1
        try:
            fp.close()
        except Exception:
            pass
        return self.parent.open(new, timeout=req.timeout)

    # 301/303/307/308 all funnel through http_error_302 in urllib.
    http_error_301 = http_error_303 = http_error_307 = \
        http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Fragment inheritance (fetch spec): a Location with no
        # fragment of its own inherits the request URL's, so an
        # SPA hash route survives the redirect in a browser.
        # urllib drops it, so final_url/chain recorded a URL the
        # visitor never lands on.
        raw_location = None
        if headers is not None:
            raw_location = headers.get("Location") \
                or headers.get("URI")
        if raw_location is not None and "#" not in raw_location \
                and "#" not in newurl:
            fragment = urllib.parse.urlparse(req.full_url).fragment
            if fragment:
                newurl = newurl + "#" + fragment
        if not re.match(r"https?://", newurl, re.IGNORECASE):
            raise urllib.error.URLError(
                "redirect to non-http(s) URL refused: "
                f"{_short_repr(_redact_url(newurl))}")
        target_error = _web_target_error(newurl)
        if target_error:
            raise urllib.error.URLError(
                f"redirect target refused ({target_error}): "
                f"{_short_repr(_redact_url(newurl))}")
        # Loop/hop-overflow pre-check, mirroring urllib's counts:
        # urllib checks AFTER redirect_request returns, so the
        # refused hop had already been appended to the evidence
        # chain — the receipt claimed a hop that was never taken.
        visited = getattr(req, "redirect_dict", {})
        if visited.get(newurl, 0) >= self.max_repeats \
                or len(visited) >= self.max_redirections:
            raise urllib.error.HTTPError(
                req.full_url, code, self.inf_msg + msg, headers, fp)
        clean, auth = _split_url_userinfo(newurl)
        clean = _normalize_web_url(clean)
        # Method rewriting (fetch-spec HTTP-redirect): 303 turns
        # anything but GET/HEAD into GET; 301/302 turn POST into
        # GET; every other combination preserves the method —
        # 307/308 by definition. urllib's redirect_request raises
        # HTTPError for any non-GET/HEAD/POST method, so a PUT
        # check answered 307/308 (or 301/302/303) was never
        # followed and failed as a phantom "loop or too many
        # redirects". Build the request ourselves instead. This
        # check sends no body, so there is nothing to replay.
        old_method = req.get_method()
        if code == 303 and old_method not in ("GET", "HEAD"):
            new_method = "GET"
        elif code in (301, 302) and old_method == "POST":
            new_method = "GET"
        else:
            new_method = old_method
        new_headers = {
            k: v for k, v in req.headers.items()
            if new_method == old_method
            or k.lower() not in ("content-length", "content-type")}
        new_req = urllib.request.Request(
            clean.replace(" ", "%20"), headers=new_headers,
            method=new_method, origin_req_host=req.origin_req_host,
            unverifiable=True)
        new_req.unredirected_hdrs = dict(req.unredirected_hdrs)
        cross_origin = _origin(req.full_url) != _origin(clean)
        for store in (new_req.headers, new_req.unredirected_hdrs):
            for name in [k for k in store
                         if k.lower() in _HOP_BY_HOP_HEADERS
                         or (cross_origin
                             and _is_sensitive_header(k))]:
                del store[name]
        if auth:
            new_req.headers["Authorization"] = auth
        if self._secret_sink is not None:
            # Credentials minted by the redirect itself (userinfo,
            # ?api_key= in the target) must be scrubbed if the final
            # page echoes them back into the receipt.
            self._secret_sink.extend(_collect_url_secrets(newurl))
            if auth:
                self._secret_sink.extend(
                    _collect_header_secrets({"Authorization": auth}))
        if self._chain is not None:
            shown_to = clean
            if auth:
                # The hop was fetched with redirect-minted Basic
                # auth; the chain showed the bare clean URL, so
                # the receipt hid that the landing page was
                # authenticated (the claimed URL's userinfo is
                # disclosed as ***@ in evidence url the same way).
                _shown = urllib.parse.urlparse(clean)
                shown_to = urllib.parse.urlunparse(_shown._replace(
                    netloc="***@" + _shown.netloc))
            self._chain.append({
                "status": code,
                "from": _redact_url(req.full_url),
                "to": _redact_url(shown_to)})
        return new_req


class _WebResponse(http.client.HTTPResponse):
    """Skip informational 1xx responses: http.client only skips
    100, so a site sending Early Hints (103) — or any other 1xx a
    proxy emits — judged as that status with the real response as
    its body. 101 stays final (protocol switch). The cap keeps a
    server streaming informational responses forever bounded by
    the check's total deadline, not by an arbitrary six.

    Also records the raw header lines: http.client's parser
    silently drops a malformed header line (space before the
    colon, no colon at all) AND every header after it, so
    "Content-Encoding : gzip" handed back the raw gzip body and
    not_contains passed over the compressed text, and a
    not_expect_headers claim passed over a header sent after the
    garbage line. `malformed_headers` flags that so callers fail
    closed instead of judging a truncated header block.

    Chunked trailers are recorded in `trailers` instead of
    discarded: http.client throws them away, so an
    X-Powered-By sent as a trailer passed not_expect_headers
    and an expect_headers for it read "absent" — the judged
    headers were not the served headers. A malformed trailer
    line flags malformed_headers the same way."""
    malformed_headers = False
    trailers = ()

    def _read_and_discard_trailer(self):
        trailers = []
        for _ in range(101):
            line = self.fp.readline(65537)
            if len(line) > 65536:
                raise http.client.LineTooLong("trailer line")
            if not line or line in (b"\r\n", b"\n"):
                self.trailers = trailers
                return
            stripped = line.rstrip(b"\r\n")
            if any((byte < 32 and byte != 9) or byte == 127
                   for byte in stripped):
                self.malformed_headers = True
                continue
            if stripped[:1] in (b" ", b"\t"):
                if not trailers:
                    self.malformed_headers = True
                else:
                    name, value = trailers[-1]
                    trailers[-1] = (
                        name, value + " "
                        + stripped.decode("latin-1").strip())
                continue
            match = _HEADER_LINE_RE.match(stripped)
            if not match:
                self.malformed_headers = True
                continue
            name = stripped[:match.end() - 1].decode("latin-1")
            value = stripped[match.end():].decode(
                "latin-1").strip()
            trailers.append((name, value))
        # More trailer lines than any honest response carries:
        # the rest is unread, so the headers cannot be verified.
        self.malformed_headers = True
        self.trailers = trailers

    def begin(self):
        self.trailers = []
        if not isinstance(self.fp, _HeaderRecordingReader):
            self.fp = _HeaderRecordingReader(self.fp)
        reader = self.fp
        for _ in range(32):
            self.headers = None
            reader.lines = []
            reader.recording = True
            try:
                super().begin()
            finally:
                # Local, not self.fp: _read_status nulls self.fp
                # when it raises BadStatusLine.
                reader.recording = False
            if _header_lines_malformed(reader.lines):
                self.malformed_headers = True
            if not 100 <= self.status < 200 or self.status == 101:
                return
        # 32 informational responses and still no final one:
        # falling through judged the 32nd 103 as the response,
        # so expect_status: 103 PASSed a page that never
        # arrived (the remaining 1xx/final bytes were its
        # "body"). A 1xx is never final (101 aside); fail
        # closed instead of vouching for an interim status.
        raise http.client.HTTPException(
            "too many informational (1xx) responses; no final "
            "response was received")


class _HeaderRecordingReader:
    """Buffered-reader delegate recording lines read while
    `recording` (the status/header block in begin()); body reads
    pass through unrecorded."""

    def __init__(self, fp):
        self._fp = fp
        self.lines = []
        self.recording = False

    def readline(self, size=-1):
        line = self._fp.readline(size)
        if self.recording:
            self.lines.append(line)
        return line

    def __getattr__(self, name):
        return getattr(self._fp, name)


_HEADER_LINE_RE = re.compile(
    rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+:")


def _header_lines_malformed(lines) -> bool:
    seen_header = False
    for raw in lines:
        line = raw.rstrip(b"\r\n")
        if any((byte < 32 and byte != 9) or byte == 127
               for byte in line):
            # Control bytes in a status/header line (NUL, VT,
            # a bare CR splitting one header into two): the
            # email parser tolerates or re-splits them, browsers
            # reject the response — judged != served. Obs-text
            # (>= 0x80) and HTAB stay legal.
            return True
        if not line:
            seen_header = False
            continue
        if line.startswith(b"HTTP/"):
            seen_header = False
            continue
        if line[:1] in (b" ", b"\t"):
            # Obs-fold continuation: only meaningful after a
            # header line; a leading fold is garbage the parser
            # drops along with the rest of the block.
            if not seen_header:
                return True
            continue
        if not _HEADER_LINE_RE.match(line):
            return True
        seen_header = True
    return False


def _response_malformed_headers(resp) -> bool:
    seen = set()
    obj = resp
    while obj is not None and id(obj) not in seen:
        seen.add(id(obj))
        if getattr(obj, "malformed_headers", False):
            return True
        obj = getattr(obj, "fp", None)
    return False


def _response_trailers(resp) -> list:
    """Chunked trailer (name, value) pairs recorded by
    _WebResponse, walking the HTTPError fp chain like
    _response_malformed_headers."""
    seen = set()
    obj = resp
    while obj is not None and id(obj) not in seen:
        seen.add(id(obj))
        trailers = getattr(obj, "trailers", None)
        if trailers:
            return list(trailers)
        obj = getattr(obj, "fp", None)
    return []


def _tracking_connection(base, registry, safe_network=False,
                         tls_hostname=None,
                         proxy_tls_hostname=None,
                         via_proxy=False):
    """HTTP(S)Connection subclass registering its socket in
    `registry`, so a total-deadline expiry can shut the socket down
    even while headers are still dripping in (before any response
    object exists to close).

    safe_network (--no-commands) additionally pins the connection
    to a validated public address: resolve, refuse if ANY answer
    is non-public, then connect to that exact address -- never
    re-resolving, so DNS rebinding cannot swap the target between
    validation and connect. Host/SNI/certificate hostname still
    use the claimed name. When an environment proxy carries the
    fetch, _EnvProxyHandler has already validated and pinned the
    target the same way (the proxy is asked for that address);
    via_proxy then means self.host is the operator's proxy, not
    the claim target, so it is connected to as configured.

    TLS server_hostname is always the claimed target hostname
    (tls_hostname, else the CONNECT tunnel host), never the
    proxy's: wrapping with the proxy name sent the wrong SNI and
    verified the certificate against the proxy, which broke every
    https fetch through a proxy (TLS EOF / name mismatch) on
    networks where direct egress is blocked. An https-scheme
    proxy gets its own TLS layer first, named for the proxy."""
    class _Conn(base):
        response_class = _WebResponse

        def _connect_pinned(self):
            if self._tunnel_host and not via_proxy:
                raise _SafeNetworkBlocked(
                    "blocked by --no-commands: safe mode does not "
                    "fetch through a proxy that chooses the target "
                    "itself")
            last_error = None
            for family, sockaddr in _resolve_public_addresses(
                    self.host, self.port):
                sock = socket.socket(family, socket.SOCK_STREAM)
                registry.add(sock)
                try:
                    if self.timeout is not \
                            socket._GLOBAL_DEFAULT_TIMEOUT:
                        sock.settimeout(self.timeout)
                    if self.source_address:
                        sock.bind(self.source_address)
                    sock.connect(sockaddr)
                except OSError as exc:
                    last_error = exc
                    registry.discard(sock)
                    sock.close()
                    continue
                self.sock = sock
                return
            raise last_error or urllib.error.URLError(
                f"could not connect to {self.host!r}")

        def connect(self):
            if safe_network and not via_proxy:
                self._connect_pinned()
                if base is http.client.HTTPSConnection:
                    self.sock = self._context.wrap_socket(
                        self.sock,
                        server_hostname=tls_hostname or self.host)
                    registry.add(self.sock)
                return
            # Register the raw socket before any TLS handshake:
            # a handshake drip otherwise has no socket to shut
            # down and the fetch thread leaks past the deadline.
            self.sock = self._create_connection(
                (self.host, self.port), self.timeout,
                self.source_address)
            registry.add(self.sock)
            if proxy_tls_hostname:
                context = getattr(self, "_context", None)
                if context is None:
                    import ssl
                    context = ssl.create_default_context()
                self.sock = context.wrap_socket(
                    self.sock,
                    server_hostname=proxy_tls_hostname)
                registry.add(self.sock)
            if self._tunnel_host:
                self._tunnel()
            if base is http.client.HTTPSConnection:
                self.sock = self._context.wrap_socket(
                    self.sock,
                    server_hostname=tls_hostname
                    or self._tunnel_host or self.host)
                registry.add(self.sock)

    return _Conn


def _request_proxy_attrs(req):
    return {
        "tls_hostname": getattr(req, "_showproof_tls_hostname",
                                None),
        "proxy_tls_hostname": getattr(
            req, "_showproof_proxy_tls_hostname", None),
        "via_proxy": bool(getattr(req, "_showproof_via_proxy",
                                  False)),
    }


class _TrackingHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, registry, safe_network=False):
        super().__init__()
        self._registry = registry
        self._safe_network = safe_network

    def http_open(self, req):
        return self.do_open(
            _tracking_connection(http.client.HTTPConnection,
                                 self._registry,
                                 self._safe_network,
                                 **_request_proxy_attrs(req)),
            req)


class _TrackingHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, registry, safe_network=False):
        super().__init__()
        self._registry = registry
        self._safe_network = safe_network

    def https_open(self, req):
        return self.do_open(
            _tracking_connection(http.client.HTTPSConnection,
                                 self._registry,
                                 self._safe_network,
                                 **_request_proxy_attrs(req)),
            req, context=self._context)


class _EnvProxyHandler(urllib.request.ProxyHandler):
    """Environment-proxy routing for url/citation fetches.

    Runs before the tracking handlers, rewrites the request to
    the operator's proxy (CONNECT tunnel for https, absolute-form
    for http), and returns None so the tracking handler performs
    the fetch with deadline socket registration. Direct fetches
    (no env proxy, NO_PROXY/loopback bypass) also return None
    untouched. A claim-supplied Proxy-Authorization is always
    dropped: proxy credentials come from the environment only,
    go only to the proxy, and never ride to the origin or across
    a redirect (it is hop-by-hop above).

    Safe mode: the target is resolved and validated locally and
    the proxy is asked for the pinned validated address, so the
    proxy cannot be used to reach a private target and DNS
    rebinding at the proxy cannot swap the target. Host, TLS SNI
    and certificate hostname remain the claimed name. A name with
    no locally-validated public address is refused before the
    proxy is contacted."""
    handler_order = 100

    def __init__(self, safe_network=False, secret_sink=None):
        # Not ProxyHandler.__init__: that binds http_open to a
        # fixed proxy dict read once from the environment. The
        # proxy decision here is per request (scheme, NO_PROXY,
        # redirect hops each re-decide).
        urllib.request.BaseHandler.__init__(self)
        self._safe_network = safe_network
        self._secret_sink = secret_sink

    def http_open(self, req):
        return self._route(req)

    def https_open(self, req):
        return self._route(req)

    def _route(self, req):
        for store in (req.headers, req.unredirected_hdrs):
            for name in [k for k in store
                         if k.lower() == "proxy-authorization"]:
                del store[name]
        parts = urllib.parse.urlparse(req.full_url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https") or not parts.hostname:
            return None
        host = parts.hostname
        try:
            port = parts.port or (443 if scheme == "https"
                                  else 80)
        except ValueError:
            return None
        try:
            config = _env_proxy_config(scheme, host, port)
        except ValueError as exc:
            raise urllib.error.URLError(str(exc))
        if config is None:
            return None
        if self._secret_sink is not None:
            self._secret_sink.extend(_proxy_secrets(config))
        if config["username"] is not None:
            user = urllib.parse.unquote(config["username"])
            password = urllib.parse.unquote(
                config["password"] or "")
            token = base64.b64encode(
                f"{user}:{password}".encode()).decode("ascii")
            req.add_header("Proxy-authorization",
                           f"Basic {token}")
        target_hostport = f"[{host}]:{port}" if ":" in host \
            else f"{host}:{port}"
        pinned_ip = None
        if self._safe_network:
            # Raises _SafeNetworkBlocked before any proxy
            # contact when every answer is not public.
            addresses = _resolve_public_addresses(host, port)
            pinned_ip = addresses[0][1][0]
        req._showproof_via_proxy = True
        req._showproof_tls_hostname = host
        if config["scheme"] == "https":
            req._showproof_proxy_tls_hostname = config["host"]
        if scheme == "https":
            req.set_proxy(config["hostport"], "https")
            if pinned_ip is not None:
                # CONNECT the validated address, not the name:
                # the proxy must not resolve (and possibly
                # rebind) the target itself. SNI/cert hostname
                # stay the claimed name via tls_hostname.
                req._tunnel_host = f"[{pinned_ip}]:{port}" \
                    if ":" in pinned_ip \
                    else f"{pinned_ip}:{port}"
        else:
            req.set_proxy(config["hostport"], "http")
            authority = target_hostport
            if pinned_ip is not None:
                authority = f"[{pinned_ip}]:{port}" \
                    if ":" in pinned_ip \
                    else f"{pinned_ip}:{port}"
            # Absolute-form without the fragment: stdlib copies
            # full_url into the selector, fragment included, and
            # a fragment credential must never be sent.
            path = parts.path or "/"
            req.selector = f"http://{authority}{path}"
            if parts.query:
                req.selector += "?" + parts.query
            if not any(k.lower() == "host" for k in req.headers) \
                    and not any(k.lower() == "host"
                                for k in req.unredirected_hdrs):
                req.add_header("Host", target_hostport)
        return None


class _BrowserCookiePolicy(http.cookiejar.DefaultCookiePolicy):
    """Domain=localhost cookies must come back to localhost:
    stdlib's effective-host rule rewrites a dotless host to
    localhost.local, so a Domain=localhost cookie stored fine
    and was then never returned — an honest local login flow
    (302 + Domain=localhost + dashboard) failed here and works
    in every browser. A Domain naming the request host or a
    parent of it returns; anything else keeps stdlib's rules."""

    def set_ok_domain(self, cookie, request):
        # The set side of the same rule: on Python 3.10 stdlib
        # rejects Domain=.localhost (and Domain=localhost) from
        # localhost outright, so the cookie never reaches the
        # jar; 3.12 accepts it. A Domain naming the exact request
        # host is what browsers accept, on every version.
        if cookie.domain_specified:
            domain = (cookie.domain or "").strip(".").lower()
            host = (urllib.parse.urlparse(
                request.full_url).hostname or "").lower()
            if domain and domain == host:
                return True
        return super().set_ok_domain(cookie, request)

    def return_ok_domain(self, cookie, request):
        if cookie.domain_specified:
            domain = (cookie.domain or "").lstrip(".").lower()
            host = (urllib.parse.urlparse(
                request.full_url).hostname or "").lower()
            if domain and host and (
                    host == domain
                    or host.endswith("." + domain)):
                return True
        return super().return_ok_domain(cookie, request)

    def return_ok_secure(self, cookie, request):
        if cookie.secure \
                and request.type not in self.secure_protocols:
            # Loopback is a trustworthy origin: browsers accept
            # Secure cookies from http://localhost / 127.0.0.1
            # and send them back, so a local login flow setting
            # `sess=...; Secure` (or __Host- with Secure) worked
            # in every browser and failed here when stdlib's
            # https-only rule dropped the cookie on the redirect
            # to the dashboard. Any other http host keeps the
            # https-only rule.
            host = _normalized_host(urllib.parse.urlparse(
                request.full_url).hostname)
            if host == "localhost" or host.endswith(".localhost"):
                return True
            ip = _literal_ip(host)
            if ip is not None and ip.is_loopback:
                return True
        return super().return_ok_secure(cookie, request)


class _BrowserCookieJar(http.cookiejar.CookieJar):
    """CookieJar with the browser rules stdlib does not enforce:
    __Host- cookies require Secure + Path=/ + no Domain, __Secure-
    cookies require Secure, and a Domain attribute on an IP host
    must name that exact address (Domain=0.0.1 on 127.0.0.1 widened
    the scope). Without these a login flow that every browser
    rejects (session cookie dropped) passed here because the jar
    happily carried the cookie to the dashboard."""

    def __init__(self):
        super().__init__(policy=_BrowserCookiePolicy())

    def set_cookie(self, cookie):
        name = cookie.name or ""
        if name.startswith("__Secure-") and not cookie.secure:
            return
        if name.startswith("__Host-") and (
                not cookie.secure or cookie.path != "/"
                or cookie.domain_specified):
            return
        if cookie.domain_specified:
            domain = (cookie.domain or "").lstrip(".").lower()
            host = (getattr(self, "_request_host", "") or "").lower()
            if _literal_ip(host) is not None and domain != host:
                return
        super().set_cookie(cookie)

    def extract_cookies(self, response, request):
        self._request_host = urllib.parse.urlparse(
            request.full_url).hostname or ""
        try:
            # Invalid attributes are ignored by browsers, not
            # honoured: Path=admin (no leading slash) fell back
            # to the default path, Max-Age=abc left a session
            # cookie, Domain= left a host-only cookie — stdlib
            # stored all three in forms that were then never
            # returned, failing honest login flows. Rewrite the
            # Set-Cookie values the jar sees (the response
            # headers themselves stay untouched for evidence).
            headers = response.info() \
                if hasattr(response, "info") else None
            values = headers.get_all("Set-Cookie") \
                if headers is not None else None
            if values:
                rewritten = [_browser_cookie_header(value)
                             for value in values]
                if rewritten != list(values):
                    import email.message
                    message = email.message.Message()
                    for value in rewritten:
                        if value is not None:
                            message["Set-Cookie"] = value
                    for value in headers.get_all(
                            "Set-Cookie2") or []:
                        message["Set-Cookie2"] = value

                    class _Response:
                        def info(self):
                            return message
                    super().extract_cookies(_Response(), request)
                    return
            super().extract_cookies(response, request)
        finally:
            self._request_host = ""


def _browser_cookie_header(value: str):
    """One Set-Cookie value with browser-ignored attributes
    dropped, or None for a cookie a browser drops whole
    (empty name). A name-only pair is name with empty value."""
    parts = str(value).split(";")
    first = parts[0].strip()
    name, sep, _val = first.partition("=")
    if not name.strip():
        return None
    if not sep:
        first = name.strip() + "="
    # SameSite=None and Partitioned are Secure-only in every
    # browser (Partitioned also requires SameSite=None): a
    # session cookie set with either but no Secure is dropped
    # whole, so carrying it to the dashboard passed a login
    # flow no visitor completes. stdlib ignores both
    # attributes, so judge them here.
    attr_map = {}
    for attr in parts[1:]:
        attr_name, _eq, attr_value = attr.partition("=")
        attr_map.setdefault(attr_name.strip().lower(),
                            attr_value.strip())
    if attr_map.get("samesite", "").lower() == "none" \
            and "secure" not in attr_map:
        return None
    if "partitioned" in attr_map and (
            "secure" not in attr_map
            or attr_map.get("samesite", "").lower() != "none"):
        return None
    out = [first]
    for attr in parts[1:]:
        attr_name, _eq, attr_value = attr.partition("=")
        key = attr_name.strip().lower()
        attr_value = attr_value.strip()
        if key == "path" and not attr_value.startswith("/"):
            continue
        if key == "max-age" and not re.fullmatch(
                r"-?\d+", attr_value):
            continue
        if key == "domain":
            # Empty Domain is ignored (host-only cookie); a
            # trailing dot is canonicalized away, as in the
            # host itself.
            attr_value = attr_value.rstrip(".")
            if not attr_value:
                continue
            out.append(f" Domain={attr_value}")
            continue
        out.append(" " + attr.strip())
    return ";".join(out)


class _MergingCookieProcessor(urllib.request.HTTPCookieProcessor):
    """Cookie jar for redirect flows (login POST/GET -> 302 ->
    dashboard needs the session cookie the 302 set; without a jar
    that honest flow failed). A claim-supplied Cookie header is
    merged with jar cookies instead of blocking them (stdlib
    add_cookie_header skips the jar when a Cookie header exists);
    on a name clash the jar's fresher value wins. The jar itself
    enforces domain/path/secure scoping, so cookies never cross to
    an unrelated origin.

    Pairs the jar itself added on an earlier hop are remembered:
    the redirect handler copies the whole Cookie header onto the
    next request, so a cookie the server then deleted
    (Max-Age=0) or scoped to the previous path rode along as if
    claim-supplied. Stale jar pairs are dropped and the jar
    re-adds whatever is still valid for this request."""
    def __init__(self, cookiejar=None):
        super().__init__(cookiejar)
        self._jar_pairs = set()

    def http_request(self, request):
        manual = request.get_header("Cookie")
        if manual is None:
            super().http_request(request)
            jar = request.get_header("Cookie")
            if jar:
                self._jar_pairs.update(
                    pair.strip() for pair in jar.split(";")
                    if pair.strip())
            return request
        for store in (request.headers, request.unredirected_hdrs):
            for name in [k for k in store if k.lower() == "cookie"]:
                del store[name]
        super().http_request(request)
        jar = request.get_header("Cookie")
        for store in (request.headers, request.unredirected_hdrs):
            for name in [k for k in store if k.lower() == "cookie"]:
                del store[name]
        jar_names = {pair.split("=", 1)[0].strip()
                     for pair in jar.split(";")} if jar else set()
        kept = [pair.strip() for pair in manual.split(";")
                if pair.strip()
                and pair.strip() not in self._jar_pairs
                and pair.split("=", 1)[0].strip()
                not in jar_names]
        if jar:
            self._jar_pairs.update(
                pair.strip() for pair in jar.split(";")
                if pair.strip())
            manual = "; ".join(kept + [jar])
        else:
            manual = "; ".join(kept)
        if manual:
            request.add_header("Cookie", manual)
        return request

    https_request = http_request

    def http_error_302(self, req, fp, code, msg, headers):
        # The session cookie usually rides the redirect response
        # itself; extract it, then let the redirect handler (later
        # in the error chain) follow. Returning None continues it.
        self.cookiejar.extract_cookies(fp, req)
        return None

    http_error_301 = http_error_303 = http_error_307 = \
        http_error_308 = http_error_302


def _web_opener(follow, registry, chain=None, cookies=False,
                secret_sink=None, safe_network=False):
    # Environment proxy routing is ours, not build_opener's
    # default ProxyHandler: per-request NO_PROXY decisions,
    # ALL_PROXY fallback, safe-mode pinned targets, and proxy
    # credentials scrubbed via secret_sink. Being a ProxyHandler
    # subclass keeps build_opener from adding its own.
    handlers = [_EnvProxyHandler(safe_network, secret_sink)]
    if cookies:
        # First: same handler_order as the redirect handler, and
        # the error chain is stable-sorted, so the cookie processor
        # sees (and extracts from) redirect responses first.
        handlers.append(_MergingCookieProcessor(
            _BrowserCookieJar()))
    handlers += [_SafeRedirect(chain, secret_sink) if follow
                 else _NoRedirect(),
                 _TrackingHTTPHandler(registry, safe_network),
                 _TrackingHTTPSHandler(registry, safe_network)]
    return urllib.request.build_opener(*handlers)


def _shutdown_sockets(registry):
    for sock in list(registry):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass


# WHATWG encoding labels, as an allowlist: a browser accepts
# exactly these labels (plus x-user-defined) and no others, and
# does not decode the label's nominal codec. iso-8859-1 /
# us-ascii / latin1 all mean windows-1252 (byte 0x80 is €,
# 0x93/0x94 curly quotes — Python's latin-1/ascii gave C1
# controls/replacement, so not_contains passed over text every
# visitor reads), shift_jis means the windows-31j superset
# (cp932), euc-kr means windows-949 (cp949), gb2312 means GBK,
# big5 means Big5-HKSCS. Anything off the list is unrecognized
# and sniffing continues: resolving labels through Python's
# codec registry instead honoured charset=utf-32 / cp037
# (EBCDIC) bodies no browser decodes that way, and crashed the
# check outright on charset=rot13/base64/hex ("not a text
# encoding" LookupError). "replacement" is the WHATWG
# replacement encoding (iso-2022-kr and friends): the decoder
# errors on the first byte, so the body reads as U+FFFD.
_CHARSET_LABEL_CODECS = {}
for _labels, _codec in (
        (("unicode-1-1-utf-8", "unicode11utf8", "unicode20utf8",
          "utf-8", "utf8", "x-unicode20utf8"), "utf-8"),
        (("866", "cp866", "csibm866", "ibm866"), "cp866"),
        (("iso-8859-1", "iso8859-1", "iso88591", "iso_8859-1",
          "iso_8859-1:1987", "iso8859", "latin1", "l1", "us-ascii",
          "ascii", "ansi_x3.4-1968", "csisolatin1", "iso-ir-100",
          "cp819", "ibm819", "windows-1252", "cp1252", "x-cp1252"),
         "windows-1252"),
        (("csisolatin2", "iso-8859-2", "iso8859-2", "iso88592",
          "iso_8859-2", "iso_8859-2:1987", "l2", "latin2"),
         "iso8859-2"),
        (("csisolatin3", "iso-8859-3", "iso8859-3", "iso88593",
          "iso_8859-3", "iso_8859-3:1988", "l3", "latin3"),
         "iso8859-3"),
        (("csisolatin4", "iso-8859-4", "iso8859-4", "iso88594",
          "iso_8859-4", "iso_8859-4:1988", "l4", "latin4"),
         "iso8859-4"),
        (("csisolatincyrillic", "cyrillic", "iso-8859-5",
          "iso8859-5", "iso88595", "iso_8859-5",
          "iso_8859-5:1988"), "iso8859-5"),
        (("arabic", "asmo-708", "csiso88596e", "csiso88596i",
          "csisolatinarabic", "ecma-114", "iso-8859-6",
          "iso-8859-6-e", "iso-8859-6-i", "iso8859-6", "iso88596",
          "iso_8859-6", "iso_8859-6:1987"), "iso8859-6"),
        (("csisolatingreek", "ecma-118", "elot_928", "greek",
          "greek8", "iso-8859-7", "iso8859-7", "iso88597",
          "iso_8859-7", "iso_8859-7:1987", "sun_eu_greek"),
         "iso8859-7"),
        (("csiso88598e", "hebrew", "iso-8859-8", "iso-8859-8-e",
          "iso-8859-8-i", "iso8859-8", "iso88598", "iso_8859-8",
          "iso_8859-8:1988", "visual"), "iso8859-8"),
        (("csisolatin6", "iso-8859-10", "iso8859-10", "iso885910",
          "iso_8859-10", "iso_8859-10:1992", "l6", "latin6"),
         "iso8859-10"),
        (("iso-8859-13", "iso8859-13", "iso885913"), "iso8859-13"),
        (("iso-8859-14", "iso8859-14", "iso885914", "iso_8859-14",
          "iso_8859-14:1998", "l8", "latin8"), "iso8859-14"),
        (("csisolatin9", "iso-8859-15", "iso8859-15", "iso885915",
          "iso_8859-15", "iso_8859-15:1998", "l9", "latin9"),
         "iso8859-15"),
        (("iso-8859-16", "iso8859-16", "iso885916", "l10",
          "latin10"), "iso8859-16"),
        (("cskoi8r", "koi", "koi8", "koi8-r", "koi8_r"), "koi8-r"),
        (("koi8-ru", "koi8-u"), "koi8-u"),
        (("csmacintosh", "mac", "macintosh"), "mac_roman"),
        (("x-mac-cyrillic", "x-mac-ukrainian"), "mac_cyrillic"),
        (("dos-874", "iso-8859-11", "iso8859-11", "iso885911",
          "tis-620", "windows-874"), "cp874"),
        (("cp1250", "windows-1250", "x-cp1250"), "cp1250"),
        (("cp1251", "windows-1251", "x-cp1251"), "cp1251"),
        (("cp1253", "windows-1253", "x-cp1253"), "cp1253"),
        (("cp1254", "csisolatin5", "iso-8859-9", "iso8859-9",
          "iso88599", "iso_8859-9", "iso_8859-9:1989", "l5",
          "latin5", "windows-1254", "x-cp1254"), "cp1254"),
        (("cp1255", "windows-1255", "x-cp1255"), "cp1255"),
        (("cp1256", "windows-1256", "x-cp1256"), "cp1256"),
        (("cp1257", "windows-1257", "x-cp1257"), "cp1257"),
        (("cp1258", "windows-1258", "x-cp1258"), "cp1258"),
        (("gb2312", "gb_2312", "gb_2312-80", "gbk", "x-gbk",
          "chinese", "csiso58gb231280", "iso-ir-58"), "gbk"),
        (("gb18030",), "gb18030"),
        (("big5", "big5-hkscs", "cn-big5", "csbig5", "x-x-big5"),
         "big5hkscs"),
        (("cseucpkdfmtjapanese", "euc-jp", "x-euc-jp"), "euc_jp"),
        (("iso-2022-jp", "csiso2022jp"), "iso2022_jp"),
        (("shift_jis", "shift-jis", "sjis", "ms932", "windows-31j",
          "csshiftjis", "ms_kanji", "x-sjis"), "cp932"),
        (("euc-kr", "windows-949", "ks_c_5601-1987",
          "ks_c_5601-1989", "ks_c_5601", "ksc5601", "ksc_5601",
          "csksc56011987", "iso-ir-149", "korean"), "cp949"),
        (("csiso2022kr", "hz-gb-2312", "iso-2022-cn",
          "iso-2022-cn-ext", "iso-2022-kr", "replacement"),
         "replacement"),
        (("csunicode", "iso-10646-ucs-2", "ucs-2", "unicode",
          "unicodefffe", "utf-16", "utf-16le"), "utf-16-le"),
        (("unicodefeff", "utf-16be"), "utf-16-be")):
    for _label in _labels:
        _CHARSET_LABEL_CODECS[_label] = _codec
del _labels, _codec, _label

# windows-1252 C1 range: Python's cp1252 leaves five bytes
# undefined (decode error -> replacement); WHATWG maps those to
# the C1 code points themselves.
_CP1252_C1 = {b: bytes([b]).decode("cp1252", "replace")
              if bytes([b]).decode("cp1252", "replace") != "\ufffd"
              else chr(b) for b in range(0x80, 0xA0)}


_X_USER_DEFINED = str.maketrans({
    chr(b): chr(0xF700 + b) for b in range(0x80, 0x100)})


def _decode_with_charset(data: bytes, charset) -> str:
    """Decode `data` under a charset label the way a browser
    does, falling back to utf-8 replacement for unknown or
    browser-refused labels."""
    # Double quotes only: charset='iso-8859-1' (single quotes)
    # is not a quoted-string to a browser — the label includes
    # the quotes and matches nothing, so the page decodes as
    # the default, not as latin-1.
    label = str(charset or "").strip().strip('"').strip().lower()
    if label == "x-user-defined":
        # WHATWG: ASCII stays, high bytes map to U+F780..U+F7FF.
        # latin-1 decode + translate is the same mapping in C;
        # the per-byte join cost ~2.5s per megabyte.
        return data.decode("latin-1").translate(_X_USER_DEFINED)
    # Allowlist only (see _CHARSET_LABEL_CODECS): a label off
    # the WHATWG list — 'iso-8859-1' in single quotes (the quotes
    # are part of the label to a browser), latin-1, utf_8,
    # utf-32, cp037, rot13 — is not an encoding a browser
    # applies, however Python's codec registry spells it.
    codec = _CHARSET_LABEL_CODECS.get(label)
    if codec is None:
        return data.decode("utf-8", errors="replace")
    if codec == "windows-1252":
        return data.decode("latin-1").translate(_CP1252_C1)
    if codec == "replacement":
        # WHATWG replacement encoding: the decoder errors on the
        # first byte and consumes the rest — one U+FFFD, whatever
        # ASCII needle the bytes spell.
        return "\ufffd" if data else ""
    if codec in ("gbk", "gb18030") and b"\x80" in data:
        # WHATWG: a standalone 0x80 is € under the GBK labels
        # and U+0080 under gb18030; Python's codecs call it an
        # incomplete multibyte sequence, so not_contains "€"
        # passed over the price every visitor reads.
        # surrogateescape marks only the bytes Python could not
        # decode (a 0x80 trail byte in a valid pair decodes
        # normally); a lead byte left undecodable before a
        # standalone 0x80 was one browser error, not FFFD + €.
        text = data.decode(codec, errors="surrogateescape")
        text = re.sub(r"[\udc81-\udcfe]\udc80", "\ufffd", text)
        text = text.replace(
            chr(0xDC80), "€" if codec == "gbk" else "\u0080")
        return re.sub(r"[\udc80-\udcff]", "\ufffd", text)
    try:
        return data.decode(codec, errors="replace")
    except (LookupError, ValueError):
        return data.decode("utf-8", errors="replace")


def _charset_label_recognized(label) -> bool:
    """Whether a browser's encoding sniffing accepts this
    charset label at all. An unrecognized label (bogus-xyz,
    utf-7, a Python-only codec name) does not end the sniff:
    the meta prescan still runs. Treating any header/meta
    charset string as final decoded a page declaring
    charset=bogus in the header and iso-8859-1 in a meta as
    utf-8 mojibake, so not_contains passed over the Café
    every visitor reads."""
    label = str(label or "").strip().strip('"').strip().lower()
    # Exact WHATWG label list: Python's codec lookup folds
    # punctuation away and knows hundreds of codecs no browser
    # applies (utf_8, latin-1, utf-32, cp037, rot13 all resolved
    # and ended the sniff with a decode no visitor gets).
    return label == "x-user-defined" \
        or label in _CHARSET_LABEL_CODECS


# WHATWG MIME-sniffing HTML patterns: a navigation response
# with no (or an invalid) Content-Type is sniffed, and a body
# opening with one of these renders as HTML — entities decoded,
# meta charset prescanned. Judging it as text/plain let
# not_contains pass over &#83;ECRET a visitor reads as SECRET.
_SNIFF_HTML_PATTERNS = (
    b"<!doctype html", b"<html", b"<head", b"<script",
    b"<iframe", b"<h1", b"<div", b"<font", b"<table", b"<a",
    b"<style", b"<title", b"<b", b"<body", b"<br", b"<p")


def _sniff_main_type(data: bytes):
    if data.startswith(codecs.BOM_UTF8):
        data = data[len(codecs.BOM_UTF8):]
    head = data[:512].lstrip(b" \t\n\f\r").lower()
    if head.startswith(b"<!--"):
        return "text/html"
    if head.startswith(b"<?xml") and (
            len(head) == 5 or head[5:6] in b" \t\n\f\r?"):
        return "application/xml"
    for pattern in _SNIFF_HTML_PATTERNS:
        if head.startswith(pattern) and (
                len(head) == len(pattern)
                or head[len(pattern):len(pattern) + 1]
                in b" \t\n\f\r/>"):
            return "text/html"
    return None


def _effective_main_type(headers, data: bytes):
    """(main type, sniffed?) the way a browser reads it: the
    declared type when it is a valid token/token, else MIME
    sniffing of the body (absent/empty/invalid Content-Type),
    unless X-Content-Type-Options: nosniff forbids it."""
    values = []
    if headers is not None and hasattr(headers, "get_all"):
        values = [value for value in
                  headers.get_all("Content-Type") or []
                  if value.strip()]
    if values:
        main = _content_type_params(values[0])[0]
        if re.fullmatch(
                r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+/"
                r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+", main):
            return main, False
    else:
        main = None
    if headers is not None and hasattr(headers, "get_all"):
        for value in headers.get_all(
                "X-Content-Type-Options") or []:
            if "nosniff" in [token.strip().lower()
                             for token in value.split(",")]:
                return main, False
    sniffed = _sniff_main_type(data or b"")
    return (sniffed, True) if sniffed else (main, False)


def _content_type_params(value: str):
    """(main type, [(name, value)]) for a Content-Type, splitting
    parameters on semicolons OUTSIDE double quotes: a naive
    split read boundary="charset=iso-8859-1" as a second charset
    parameter (false conflict on an honest page) and boundary=
    "a;b" as two parameters. Only a double-quoted value is a
    quoted-string (unescaped); single quotes stay part of the
    value, as a browser reads them. Parameter names are exact
    (charset* is a different parameter a browser ignores, where
    the email parser honoured it as charset)."""
    parts = []
    current = []
    in_quotes = False
    escaped = False
    for char in value:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\" and in_quotes:
            current.append(char)
            escaped = True
        elif char == '"':
            current.append(char)
            in_quotes = not in_quotes
        elif char == ";" and not in_quotes:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    main = parts[0].strip().lower()
    params = []
    for part in parts[1:]:
        name, sep, param_value = part.partition("=")
        param_value = param_value.strip() if sep else ""
        if len(param_value) >= 2 and param_value[0] == '"' \
                and param_value[-1] == '"':
            param_value = re.sub(r"\\(.)", r"\1",
                                 param_value[1:-1])
        params.append((name.strip().lower(), param_value))
    return main, params


def _normalized_content_type(value: str) -> str:
    """Content-Type with formatting-only differences erased
    (spacing, quoting, main-type/charset case, parameter order),
    so duplicate headers that mean the same thing are not a
    conflict. Other parameter values keep their case: a boundary
    is case-sensitive bytes."""
    main, params = _content_type_params(value)
    params = [(name, param_value.strip().lower()
               if name == "charset" else param_value)
              for name, param_value in params]
    return main + "".join(f";{name}={param_value}"
                          for name, param_value in sorted(params))


def _decode_http_body(raw: bytes, headers, cap: int,
                      empty_ok: bool = False):
    """(text, truncated, error) for a capped HTTP body.

    Honours Content-Encoding (gzip/deflate, decompressed output also
    capped so a zip bomb cannot expand past the read cap) and the
    Content-Type charset (a latin-1 page's "Café" must match "Café",
    not mojibake). Unknown charset/encoding falls back to utf-8
    replacement rather than crashing the check.

    Stream integrity is verified when the whole compressed body fit
    under the cap: a gzip/deflate stream that ends early (truncated
    download the server framed as complete) or carries trailing
    garbage is a decode error, not a partial body that contains /
    not_contains then judges as if it were whole. Concatenated gzip
    members are all decoded (a needle in the second member counts).
    empty_ok covers HEAD/204/304, where an empty body with a
    Content-Encoding header is legitimate.
    """
    truncated = len(raw) > cap
    data = raw[:cap + 1]
    encoding = ""
    if headers is not None:
        # Repeated Content-Encoding headers are one list (RFC 9110):
        # reading only the first decoded one layer of a double-gzip
        # body and let not_contains pass over still-compressed text.
        values = headers.get_all("Content-Encoding") \
            if hasattr(headers, "get_all") else None
        encoding = ", ".join(values) if values else \
            (headers.get("Content-Encoding") or "")
        encoding = encoding.strip().lower()
    tokens = [t.strip() for t in encoding.split(",") if t.strip()]
    if len(tokens) > 4:
        # Each layer re-decompresses up to the cap: thousands of
        # nested gzip layers in one header are a CPU bomb, and no
        # real server stacks more than two encodings.
        return "", truncated, (
            f"Content-Encoding stacks {len(tokens)} encodings; "
            f"body cannot be verified")
    error = None
    for token in reversed(tokens):
        if token in ("identity", ""):
            continue
        wbits = {"gzip": 31, "x-gzip": 31, "deflate": 15}.get(token)
        if wbits is None:
            # _short_repr: the token is server-controlled and a
            # 60k header value echoed whole into the receipt.
            error = (f"unsupported Content-Encoding "
                     f"{_short_repr(token)}; "
                     f"body cannot be verified")
            break
        input_complete = not truncated
        if not data:
            if not empty_ok:
                error = (f"could not decode {token} body: empty body "
                         f"is not a complete {token} stream")
            break
        out = b""
        rest = data
        while rest:
            obj = zlib.decompressobj(wbits)
            try:
                chunk = obj.decompress(rest, cap + 1 - len(out))
            except zlib.error:
                if token == "deflate" and not out:
                    # Some servers send raw deflate (no zlib wrapper).
                    try:
                        obj = zlib.decompressobj(-15)
                        chunk = obj.decompress(
                            rest, cap + 1 - len(out))
                    except zlib.error as exc:
                        error = f"could not decode {token} body: {exc}"
                        break
                else:
                    error = f"could not decode {token} body"
                    break
            out += chunk
            if len(out) > cap or obj.unconsumed_tail:
                truncated = True
                break
            if not obj.eof:
                if input_complete:
                    error = (f"could not decode {token} body: "
                             f"stream ends early (truncated or "
                             f"corrupt); body cannot be verified")
                break
            rest = obj.unused_data
            if rest and token == "deflate":
                if input_complete:
                    error = (f"could not decode {token} body: "
                             f"trailing data after end of stream")
                break
        if error:
            break
        data = out[:cap + 1]
    if error:
        return "", truncated, error
    if len(data) > cap:
        truncated = True
        data = data[:cap]
    if headers is not None and hasattr(headers, "get_all"):
        # Formatting-only duplicates (spacing/quoting/case/
        # parameter order) mean the same type; only a real
        # disagreement is ambiguous.
        ctypes = {_normalized_content_type(v)
                  for v in headers.get_all("Content-Type") or []}
        if len(ctypes) > 1:
            # Conflicting Content-Type headers (e.g. charset=utf-8
            # first, charset=iso-8859-1 second): reading only the
            # first judged mojibake while a client honouring the
            # other saw the needle — ambiguous, so unverifiable.
            return "", truncated, (
                "conflicting Content-Type headers "
                f"{_short_repr(sorted(ctypes))}; body cannot "
                f"be verified")
        # Duplicate charset parameters in ONE Content-Type
        # (charset=utf-8; charset=iso-8859-1): the email parser
        # takes the first, other MIME parsers the last — same
        # ambiguity as conflicting headers, so unverifiable.
        for value in headers.get_all("Content-Type") or []:
            charsets = {param_value.strip().lower()
                        for name, param_value
                        in _content_type_params(value)[1]
                        if name == "charset"}
            if len(charsets) > 1:
                return "", truncated, (
                    "conflicting charset parameters "
                    f"{_short_repr(sorted(charsets))} in "
                    f"Content-Type; body "
                    f"cannot be verified")
    # A byte-order mark outranks the header charset in every
    # browser: a UTF-16 page (BOM + NUL-interleaved ASCII) decoded
    # as utf-8 replacement text, so not_contains passed over words
    # every visitor reads plainly.
    for bom, codec in ((codecs.BOM_UTF32_LE, "utf-32"),
                       (codecs.BOM_UTF32_BE, "utf-32"),
                       (codecs.BOM_UTF8, "utf-8-sig"),
                       (codecs.BOM_UTF16_LE, "utf-16"),
                       (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(bom):
            return data.decode(codec, errors="replace"), \
                truncated, None
    main_type, _sniffed = _effective_main_type(headers, data) \
        if headers is not None else (None, False)
    is_json = main_type == "application/json" \
        or (main_type or "").endswith("+json")
    charset = None
    if headers is not None and not is_json:
        # Exact charset parameter only, parsed quote-aware (see
        # _content_type_params): the email parser also honoured
        # charset*=... (RFC 2231) as charset, which a browser
        # ignores — contains then passed on text no visitor
        # reads decoded that way. JSON is exempt from charset
        # entirely: RFC 8259 bodies are UTF-8 and fetch's json
        # decoder ignores the parameter, so a latin-1 JSON body
        # claiming charset=iso-8859-1 satisfied contains "Café"
        # over bytes every JSON consumer reads as replacement.
        try:
            ctypes = headers.get_all("Content-Type") \
                if hasattr(headers, "get_all") else None
            if not ctypes:
                single = headers.get("Content-Type")
                ctypes = [single] if single else []
            for value in ctypes:
                for name, param_value in \
                        _content_type_params(value)[1]:
                    if name == "charset" and param_value.strip():
                        charset = param_value.strip()
                        break
                if charset:
                    break
        except Exception:
            charset = None
        if charset and not _charset_label_recognized(charset):
            # An unrecognized label does not end encoding
            # sniffing: the XML declaration / meta prescan below
            # still runs, as in a browser.
            charset = None
    if not charset and headers is not None and not is_json:
        # No recognized header charset: browsers prescan HTML
        # for a meta charset. Without this a latin-1 page
        # declaring itself in <meta charset> decoded as utf-8
        # mojibake and not_contains passed over rendered text.
        if main_type in ("application/xhtml+xml", "application/xml",
                         "text/xml") \
                or (main_type or "").endswith("+xml"):
            # An XML declaration's encoding is what every XML
            # parser uses when the header names no charset;
            # ignoring it decoded a declared windows-1252 feed
            # as utf-8 mojibake.
            decl = re.match(
                rb"<\?xml\s[^>]*?encoding\s*=\s*[\"']"
                rb"([A-Za-z0-9._-]+)[\"']", data[:1024],
                re.IGNORECASE)
            if decl:
                declared = decl.group(1).decode(
                    "ascii", "replace")
                if _charset_label_recognized(declared):
                    charset = declared
        if not charset and main_type in ("text/html",
                                         "application/xhtml+xml"):
            # The HTML prescan skips comments: a meta charset
            # inside <!-- ... --> is not a declaration, and taking
            # it decoded the page in the wrong charset while the
            # real meta later in the head said otherwise.
            prescan = re.sub(rb"<!--.*?-->", b"", data[:1024],
                             flags=re.DOTALL)
            # An unterminated comment swallows the rest of the
            # prescan window, meta tags included.
            prescan = prescan.split(b"<!--", 1)[0]
            for tag in re.finditer(rb"<meta\b[^>]*>",
                                   prescan, re.IGNORECASE):
                # Only a charset attribute, or the charset of an
                # http-equiv Content-Type declaration, counts:
                # <meta name="description"
                # content="charset=iso-8859-1"> is prose about a
                # charset, and taking it decoded the page in a
                # charset no browser would use.
                attrs = {}
                for attr in re.finditer(
                        rb"([A-Za-z][A-Za-z0-9-]*)\s*=\s*"
                        rb"(?:\"([^\"]*)\"|'([^']*)'"
                        rb"|([^\s\"'>]+))",
                        tag.group(0)):
                    attr_name = attr.group(1).decode(
                        "ascii", "replace").lower()
                    if attr_name not in attrs:
                        attrs[attr_name] = next(
                            group for group in attr.groups()[1:]
                            if group is not None).decode(
                                "ascii", "replace").strip()
                candidate = attrs.get("charset") or None
                if candidate is None and attrs.get(
                        "http-equiv", "").lower() \
                        == "content-type":
                    found = re.search(
                        r"charset\s*=\s*[\"']?\s*"
                        r"([A-Za-z0-9._-]+)",
                        attrs.get("content", ""), re.IGNORECASE)
                    if found:
                        candidate = found.group(1)
                if not candidate \
                        or not _charset_label_recognized(candidate):
                    # Unrecognized labels do not end the prescan:
                    # a later meta may still declare the encoding.
                    continue
                charset = candidate
                # HTML spec: a meta declaring utf-16/32 is
                # really utf-8; x-user-defined means windows-1252.
                lowered = charset.lower()
                if lowered in ("utf-16", "utf-16le", "utf-16be",
                               "utf-32", "utf-32le", "utf-32be"):
                    charset = "utf-8"
                elif lowered == "x-user-defined":
                    charset = "windows-1252"
                break
    return _decode_with_charset(data, charset or "utf-8"), \
        truncated, None


def _http_framing_error(headers, raw_len: int, cap: int, method: str,
                        status: int):
    """Body-framing lies http.client tolerates silently.

    A Content-Length larger than the bytes that arrived (connection
    closed early) reads as a short complete body: contains judged
    the prefix and not_contains passed over the missing tail.
    Conflicting duplicate Content-Lengths: http.client uses the
    first, so "Content-Length: 5" + the real length hid everything
    past byte 5 from not_contains. A non-chunked Transfer-Encoding
    (gzip) transforms the body http.client hands back raw. All are
    "body cannot be verified", never a judged partial body. HEAD /
    204 / 304 legitimately carry a Content-Length with no body.
    """
    if headers is None:
        return None
    te_values = headers.get_all("Transfer-Encoding") or []
    te_tokens = [t.strip().lower() for value in te_values
                 for t in value.split(",") if t.strip()]
    if te_tokens and all(token == "identity"
                         for token in te_tokens):
        # Identity is the absence of a transform: Content-Length
        # framing below still guards the body. Refusing it
        # failed honest servers that spell the default out.
        te_tokens = []
    if te_tokens and te_tokens != ["chunked"]:
        return (f"unsupported Transfer-Encoding "
                f"{_short_repr(', '.join(te_tokens))}; body "
                f"cannot be verified")
    if te_tokens == ["chunked"]:
        # http.client honours chunked only when the header value
        # is exactly "chunked" (case aside): "chunked " with a
        # trailing space handed back the raw chunk framing as the
        # body, so a needle split across chunks hid from
        # not_contains and chunk-size text could satisfy contains.
        # Browsers trim the space and decode — the two judged
        # different bodies. Fail closed on the inexact spelling.
        if len(te_values) != 1 or te_values[0].lower() != "chunked":
            return (f"inexact Transfer-Encoding "
                    f"{_short_repr(te_values)}; body cannot be "
                    f"verified")
        if headers.get_all("Content-Length"):
            # Chunked + Content-Length is the classic smuggling
            # ambiguity: clients disagree on which framing wins,
            # so the judged body may not be the served body.
            return ("Transfer-Encoding: chunked with a "
                    "Content-Length header; body framing is "
                    "ambiguous and cannot be verified")
        return None  # chunked framing: IncompleteRead guards it
    lengths = []
    for value in headers.get_all("Content-Length") or []:
        for part in value.split(","):
            part = part.strip()
            # ASCII digits only, parsed without int() on the
            # raw text: isdigit() accepts latin-1 superscripts
            # int() rejects, and a 5000-digit length crashed
            # the check on Python's int-conversion cap instead
            # of failing it. A length past 18 digits is simply
            # larger than any capped read.
            if not re.fullmatch(r"[0-9]+", part):
                return (f"invalid Content-Length "
                        f"{_short_repr(value)}; body cannot be "
                        f"verified")
            lengths.append(part.lstrip("0") or "0")
    if len(set(lengths)) > 1:
        return (f"conflicting Content-Length headers "
                f"{_short_repr(lengths)}; body cannot be "
                f"verified")
    if lengths and method != "HEAD" \
            and status not in (204, 205, 304) \
            and not 100 <= status < 200 \
            and raw_len <= cap:
        declared = int(lengths[0]) if len(lengths[0]) <= 18 \
            else cap + 1
        if raw_len < declared:
            shown = lengths[0] if len(lengths[0]) <= 18 else \
                f"<{len(lengths[0])}-digit number>"
            return (f"response body incomplete: Content-Length "
                    f"{shown} but only {raw_len} bytes arrived; "
                    f"body cannot be verified")
    return None


def _valid_expect_status(expect) -> bool:
    """expect_status forms: an exact int (200), a status class
    ("2xx" — any success, for endpoints whose exact code is not
    the claim), or a non-empty list of exact ints ([200, 204])."""
    if isinstance(expect, bool):
        return False
    if isinstance(expect, int):
        return 100 <= expect <= 599
    if isinstance(expect, str):
        return re.fullmatch(r"[1-5][xX][xX]", expect) is not None
    if isinstance(expect, list):
        # Distinct, like the claim layer: [200, 200] is a
        # claim-shape error there and must not pass the runner.
        return bool(expect) and all(
            isinstance(item, int)
            and not isinstance(item, bool)
            and 100 <= item <= 599 for item in expect) \
            and len(set(expect)) == len(expect)
    return False


def _status_matches(expect, status: int) -> bool:
    if isinstance(expect, str):
        return status // 100 == int(expect[0])
    if isinstance(expect, list):
        return status in expect
    return status == expect


_HEADER_TOKEN_RE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")

_HOST_HEADER_RE = re.compile(
    r"(?:\[[0-9A-Fa-f:.%]+\]|[A-Za-z0-9._~-]+)"
    r"(?::[0-9]{1,5})?")


def _request_header_error(name, value):
    """Validation message for one claim request header, or None.
    Shared by the claim layer and the runner so both judge the
    same shapes: a malformed name/value was sent verbatim (a
    request line servers parse differently — the smuggling
    shape), a value past latin-1 passed validation and died as
    an opaque codec error mid-fetch, a claim Connection header
    was silently overwritten with "close" by the fetcher while
    the receipt listed it as sent, and a malformed Host
    ("exa mple", "evil/path") rode out verbatim. Obs-text
    values (café, \\x80) are legal header bytes and stay."""
    if not _HEADER_TOKEN_RE.fullmatch(name):
        return (f"url header name {name!r} is not a valid "
                f"HTTP token")
    if any((ord(ch) < 32 and ch != "\t") or ord(ch) == 127
           for ch in value):
        return (f"url header {name!r} value contains control "
                f"characters (header injection)")
    if any(ord(ch) > 255 for ch in value):
        return (f"url header {name!r} value contains characters "
                f"outside latin-1; header values are bytes and "
                f"cannot carry them")
    lowered = name.lower()
    if lowered in ("content-length", "transfer-encoding"):
        return (f"url header {name!r} is transport framing, "
                f"not a claim header; the check sends no body")
    if lowered == "connection":
        return (f"url header {name!r} is transport framing, "
                f"not a claim header; the fetcher always sends "
                f"Connection: close")
    if lowered == "host":
        host_value = value.strip()
        port = host_value.rpartition(":")[2] \
            if ":" in host_value else ""
        if not _HOST_HEADER_RE.fullmatch(host_value) \
                or (port.isdigit()
                    and not 1 <= int(port) <= 65535):
            return (f"url header {name!r} value {value!r} is "
                    f"not a valid host[:port] (use punycode for "
                    f"a unicode host)")
    return None


def _header_assertion_error(check):
    """Validation message for expect_headers / not_expect_headers,
    or None. An empty map/list asserts nothing and must not pass
    as an assertion; duplicate names differing only by case and a
    name claimed both present and absent are contradictions."""
    expect = check.get("expect_headers")
    if expect is not None:
        if not isinstance(expect, dict) or not expect:
            return ("url expect_headers must be a non-empty map of "
                    "header names to exact values, e.g. "
                    "{\"X-Frame-Options\": \"DENY\"}")
        for name, value in expect.items():
            if not isinstance(name, str) or not isinstance(value, str):
                # {"Content-Length": 16} is the natural first guess;
                # the generic map message sent authors hunting for a
                # shape error that was really an unquoted value.
                return (f"url expect_headers {name!r} value must be "
                        f"a string (header values are text; quote "
                        f"it: \"{value}\")" if isinstance(name, str)
                        else "url expect_headers names and values "
                             "must be strings")
        seen = set()
        for name, value in expect.items():
            if not _HEADER_TOKEN_RE.fullmatch(name):
                return (f"url expect_headers name {name!r} is not "
                        f"a valid HTTP token")
            if any((ord(ch) < 32 and ch != "\t") or ord(ch) == 127
                   for ch in value):
                return (f"url expect_headers {name!r} value "
                        f"contains control characters")
            if any(ord(ch) > 255 for ch in value):
                # Response header values are latin-1 bytes
                # (obs-text café matches); a character past
                # latin-1 can never be served in one.
                return (f"url expect_headers {name!r} value "
                        f"contains characters outside latin-1; "
                        f"no response header can carry them")
            if name.lower() in seen:
                return (f"url expect_headers repeats {name!r} "
                        f"(case-insensitive); keep one value")
            seen.add(name.lower())
    absent = check.get("not_expect_headers")
    if absent is not None:
        if not isinstance(absent, list) or not absent or any(
                not isinstance(name, str) for name in absent):
            return ("url not_expect_headers must be a non-empty "
                    "list of header names")
        seen_absent = set()
        for name in absent:
            if not _HEADER_TOKEN_RE.fullmatch(name):
                return (f"url not_expect_headers name {name!r} is "
                        f"not a valid HTTP token")
            if name.lower() in seen_absent:
                return (f"url not_expect_headers repeats {name!r} "
                        f"(case-insensitive)")
            seen_absent.add(name.lower())
        if expect and seen_absent & {k.lower() for k in expect}:
            return ("url expect_headers and not_expect_headers "
                    "claim the same header both present and absent")
    return None


_JSON_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"', re.DOTALL)


def _decoded_body_texts(body: str, headers) -> list:
    """Texts a consumer of this body actually reads, beyond the
    raw bytes: HTML entities decoded (&#83;ECRET renders SECRET)
    and JSON string values unescaped ("SECR\\u0045T" parses to
    SECRET). Searching only the raw body let not_contains pass
    over text every visitor/API client sees plainly, and made
    contains fail honestly served pages. JSON strings are taken
    from a whole-body parse when it parses (keys included, every
    duplicate-key pair), else from string-literal tokens so a
    truncated/invalid payload's complete strings still count."""
    if headers is None or not body:
        return []
    # Effective type, not just declared: a body sniffed as HTML
    # (absent/invalid Content-Type) renders entities decoded.
    main_type = _effective_main_type(
        headers, body.encode("utf-8", "ignore"))[0]
    texts = []
    if main_type in ("text/html", "application/xhtml+xml",
                     "application/xml", "text/xml") \
            or (main_type or "").endswith("+xml"):
        unescaped = _html.unescape(body)
        if unescaped != body:
            texts.append(unescaped)
    if main_type == "application/json" \
            or (main_type or "").endswith("+json"):
        strings = []
        pairs_seen = []

        def collect_pairs(pairs):
            pairs_seen.extend(pairs)
            return dict(pairs)

        try:
            data = json.loads(body, object_pairs_hook=collect_pairs)
        except (ValueError, RecursionError):
            data = None
            for match in _JSON_STRING_RE.finditer(body):
                try:
                    strings.append(json.loads(match.group(0)))
                except ValueError:
                    continue
                if len(strings) >= 20000:
                    break
        else:
            # Every duplicate-key pair's value too, not just the
            # last-wins dict: {"a":"SECR\u0045T","a":"ok"} hid the
            # forbidden text in the overwritten first value (some
            # parsers keep the first, and the bytes were served).
            stack = [data] + [value for _key, value in pairs_seen]
            for key, _value in pairs_seen:
                strings.append(key)
            while stack:
                value = stack.pop()
                if isinstance(value, str):
                    strings.append(value)
                elif isinstance(value, dict):
                    stack.extend(value.values())
                elif isinstance(value, list):
                    stack.extend(value)
        texts.extend(s for s in strings if s)
    return texts


_JSON_ASSERTION_TYPES = ("string", "number", "integer", "boolean",
                         "object", "array", "null")
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _json_assertion_error(check):
    """Validation message for url json_assertions, or None.

    Each entry: {path, equals?/contains?/type?/exists?} with the
    json check's dot-path spelling. An entry asserting nothing,
    exists:false beside a value assertion, or an unknown key is a
    claim error, never a silently ignored assertion."""
    assertions = check.get("json_assertions")
    if assertions is None:
        return None
    if not isinstance(assertions, list) or not assertions \
            or len(assertions) > 100:
        return ("url json_assertions must be a non-empty list of "
                "at most 100 assertions, e.g. [{\"path\": "
                "\"user.name\", \"equals\": \"Ada\"}]")
    for entry in assertions:
        if not isinstance(entry, dict):
            return ("url json_assertions entries must be objects "
                    "like {\"path\": \"user.name\", \"equals\": "
                    "\"Ada\"}")
        unknown = set(entry) - {"path", "equals", "contains",
                                "type", "exists"}
        if unknown:
            return (f"url json_assertions entry has unknown "
                    f"field(s) {sorted(map(str, unknown))}; valid: "
                    f"path, equals, contains, type, exists")
        if not isinstance(entry.get("path"), str) \
                or len(entry["path"]) > 1024 \
                or any(ord(ch) < 32 or ord(ch) == 127
                       for ch in entry["path"]):
            return ("url json_assertions path must be a string "
                    "dot path (\"user.name\", \"items.0.id\"; \"\" "
                    "addresses the whole document)")
        if not any(k in entry for k in
                   ("equals", "contains", "type", "exists")):
            return (f"url json_assertions entry for "
                    f"{entry['path']!r} asserts nothing; add "
                    f"equals, contains, type, or exists")
        if "exists" in entry \
                and not isinstance(entry["exists"], bool):
            return ("url json_assertions exists must be "
                    "true/false")
        if entry.get("exists") is False and any(
                k in entry for k in ("equals", "contains", "type")):
            return ("url json_assertions exists: false cannot "
                    "combine with equals/contains/type (an absent "
                    "value equals nothing)")
        if "type" in entry \
                and entry["type"] not in _JSON_ASSERTION_TYPES:
            return (f"url json_assertions type must be one of "
                    f"{', '.join(_JSON_ASSERTION_TYPES)}, got "
                    f"{entry['type']!r}")
    return None


def _headers_from_env_error(check):
    """Validation message for url headers_from_env, or None.

    {header name: ENV_VAR_NAME}: the secret lives in the
    environment, never as a literal in the claim file. The value
    is resolved at fetch time and masked in the receipt."""
    mapping = check.get("headers_from_env")
    if mapping is None:
        return None
    if not isinstance(mapping, dict) or not mapping:
        return ("url headers_from_env must be a non-empty map of "
                "header names to environment variable names, e.g. "
                "{\"Authorization\": \"API_TOKEN\"}")
    seen = set()
    for name, var in mapping.items():
        if not isinstance(name, str) \
                or not _HEADER_TOKEN_RE.fullmatch(name):
            return (f"url headers_from_env name {name!r} is not "
                    f"a valid HTTP token")
        if not isinstance(var, str) \
                or not _ENV_NAME_RE.fullmatch(var):
            return (f"url headers_from_env {name!r} must name an "
                    f"environment variable (letters, digits, "
                    f"underscore), got {var!r}; put the secret in "
                    f"the environment, not the claim")
        if name.lower() in seen:
            return (f"url headers_from_env repeats {name!r} "
                    f"(case-insensitive); keep one value")
        seen.add(name.lower())
    literal = check.get("headers") or {}
    if isinstance(literal, dict):
        clash = seen & {str(k).lower() for k in literal}
        if clash:
            return (f"url headers and headers_from_env both set "
                    f"{sorted(clash)}; keep one source per header")
    return None


def _json_type_name(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _json_assertion_failures(body, check, secrets):
    """(evidence list, failures) for json_assertions over body.

    Strict parse (duplicate keys / non-finite numbers fail like
    the json check); observed values are evidence-capped and
    credential-named paths masked, secrets scrubbed."""
    assertions = check.get("json_assertions") or []
    if not assertions:
        return None, []
    try:
        data = _loads_strict(body)
    except (ValueError, RecursionError) as exc:
        return [], [f"response body is not valid JSON for "
                    f"json_assertions: {exc}"]
    doc_secrets = list(secrets) + _credential_values_in(data)
    observed, failures = [], []
    for entry in assertions:
        path = entry["path"]
        value = data if path == "" else _json_lookup(data, path)
        sensitive = bool(path) and _is_credential_name(
            _split_json_key(path)[-1])

        def shown(v):
            if sensitive:
                return "***"
            return _mask_secret_shaped(
                _scrub_obj_secret_values(
                    _evidence_value(v), doc_secrets))

        record = {"path": path, "exists": value is not _MISSING}
        if value is not _MISSING:
            record["type"] = _json_type_name(value)
            record["value"] = shown(value)
        observed.append(record)
        if "exists" in entry and entry["exists"] \
                is not (value is not _MISSING):
            failures.append(
                f"json path {path!r} is "
                f"{'present' if value is not _MISSING else 'absent'}"
                f", claim says it must be "
                f"{'present' if entry['exists'] else 'absent'}")
            continue
        if value is _MISSING:
            if entry.get("exists") is not False:
                failures.append(
                    f"json path {path!r} is absent from the "
                    f"response body")
            continue
        if "type" in entry:
            want = entry["type"]
            got = _json_type_name(value)
            # integer is a number; number claim accepts both.
            if got != want and not (want == "number"
                                    and got == "integer"):
                failures.append(
                    f"json path {path!r} is type {got}, want "
                    f"{want}")
        if "equals" in entry and not _json_equal(
                value, entry["equals"]):
            failures.append(
                f"json path {path!r} is "
                f"{_short_repr(shown(value))}, want "
                f"{_short_repr(shown(entry['equals']))}")
        if "contains" in entry:
            needle = entry["contains"]
            if isinstance(value, str) and isinstance(needle, str):
                ok = needle in value
            elif isinstance(value, list):
                ok = any(_json_equal(item, needle)
                         for item in value)
            elif isinstance(value, dict) \
                    and isinstance(needle, dict):
                ok = all(k in value and _json_equal(value[k], v)
                         for k, v in needle.items())
            else:
                ok = False
            if not ok:
                failures.append(
                    f"json path {path!r} "
                    f"{_short_repr(shown(value))} does not contain "
                    f"{_short_repr(shown(needle))}")
    return observed, failures


def _check_url(check, base_dir, bundle_dir,
               no_commands: bool = False):
    url = check["url"]
    timeout = check.get("timeout", 15)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout) or timeout <= 0 \
            or timeout > 86400:
        # The claim layer caps timeout at a day; the runner must
        # too (direct API/MCP callers bypass the claim layer, and
        # an unbounded deadline is a hang, not a proof budget).
        return {"url": _redact_url(url)}, [
            f"invalid timeout {timeout!r}: must be a positive number "
            f"of seconds (at most 86400)"]
    follow = check.get("follow_redirects", True)
    evidence = {"url": _redact_url(url),
                "follow_redirects": bool(follow)}
    if not isinstance(url, str) or not re.match(r"https?://", url,
                                                re.IGNORECASE):
        # data: embeds the needle in the "response"; file:/ftp:
        # read local files into the evidence. Neither is web proof.
        return evidence, [f"url must start with http:// or "
                          f"https://, got {_redact_url(url)!r}"]
    if "\\" in url:
        # Browsers treat backslash as a separator in http(s) URLs,
        # urllib as a path character: the two fetch different
        # origins for the same claimed URL.
        return evidence, [f"url must not contain backslashes, got "
                          f"{_redact_url(url)!r}"]
    try:
        _parts = urllib.parse.urlparse(url)
        _port = _parts.port
    except ValueError:
        return evidence, [f"url has an invalid port, got "
                          f"{_redact_url(url)!r}"]
    if not _parts.hostname or _port == 0:
        return evidence, [f"url must name a host and a usable port, "
                          f"got {_redact_url(url)!r}"]
    if any(ord(ch) <= 32 or ord(ch) == 127
           for ch in urllib.parse.unquote(_parts.hostname)):
        # Claim layer rejects whitespace hosts; the runner
        # percent-encoded the space into a DNS name and fetched
        # a host nobody claimed (or died opaquely).
        return evidence, [f"url host must not contain whitespace "
                          f"or control characters, got "
                          f"{_redact_url(url)!r}"]
    if no_commands:
        # Defense in depth for direct callers (_run_check blocks
        # this first); names resolving private are refused at
        # connect time by the pinned connection below.
        reason = safe_mode_url_block_reason(url)
        if reason:
            evidence.update(executed=False, blocked=True,
                            blocked_by="--no-commands",
                            network_blocked=True)
            return evidence, [
                f"blocked by --no-commands: url check {reason}; "
                f"it was not fetched (safe mode blocks "
                f"loopback/private/link-local/cloud-metadata "
                f"addresses for untrusted claims); remove "
                f"--no-commands only for a claim you trust"]
    method = check.get("method", "GET")
    if not isinstance(method, str) \
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", method):
        # Hyphenated verbs are real (M-SEARCH); anything beyond a
        # letter-led token is a malformed request line.
        return evidence, [f"url method must be a plain HTTP verb, "
                          f"got {method!r}"]
    # Methods are case-sensitive on the wire: "head" is an unknown
    # verb servers may answer with a body, while the check judged
    # it as HEAD. Normalize to the verb the claim means.
    method = method.upper()
    if method == "CONNECT":
        # CONNECT asks for a tunnel, not a page: a 200 means the
        # tunnel opened and the "body" is tunneled bytes, which
        # proves nothing about the URL's content.
        return evidence, ["url method CONNECT opens a tunnel, not a "
                          "page fetch; use GET or HEAD"]
    evidence["method"] = method
    user_headers = check.get("headers") or {}
    # Mirror the claim layer's header validation for direct
    # callers: a list/str headers value crashed the check, a
    # space in a name was sent verbatim as a malformed request
    # header, and claim Content-Length/Transfer-Encoding framed
    # a body this check never sends.
    if not isinstance(user_headers, dict) or any(
            not isinstance(k, str) or not isinstance(v, str)
            for k, v in user_headers.items()):
        return evidence, ["url headers must map strings to strings"]
    _seen_headers = set()
    for _name, _value in user_headers.items():
        _header_error = _request_header_error(_name, _value)
        if _header_error:
            return evidence, [_header_error]
        if _name.lower() in _seen_headers:
            return evidence, [
                f"url headers repeat {_name!r} (case-insensitive); "
                f"keep one value"]
        _seen_headers.add(_name.lower())
    if user_headers:
        # Names only, never values: the receipt must show the
        # fetch was made with e.g. a Host override or preview
        # header, or the recorded status/body prove a page a
        # plain visitor may never see.
        evidence["request_headers"] = sorted(user_headers)
    # Validate assertions before fetching: an invalid expect_status
    # or header assertion must fail without side effects on the
    # target (and a silently ignored expect_headers used to PASS
    # any response at all through direct callers).
    if not _valid_expect_status(check.get("expect_status", 200)):
        return evidence, [
            f"invalid expect_status "
            f"{check.get('expect_status')!r}: must be an integer "
            f"100-599, a status class like '2xx', or a non-empty "
            f"list of integers 100-599"]
    header_error = _header_assertion_error(check)
    if header_error:
        return evidence, [header_error]
    json_error = _json_assertion_error(check)
    if json_error:
        return evidence, [json_error]
    env_error = _headers_from_env_error(check)
    if env_error:
        return evidence, [env_error]
    # Secret headers by env reference: resolve now, fail before
    # fetching when unset (a request without the credential
    # proves the unauthenticated response, not the claimed one).
    # Evidence records header + variable names, never values.
    env_headers = {}
    for name, var in (check.get("headers_from_env")
                      or {}).items():
        value = os.environ.get(var)
        if value is None or value == "":
            return evidence, [
                f"url headers_from_env {name!r} names "
                f"environment variable {var}, which is not set; "
                f"export it before running (the secret never "
                f"belongs in the claim file)"]
        request_header_error = _request_header_error(name, value)
        if request_header_error:
            return evidence, [
                f"url headers_from_env {name!r} value from "
                f"{var} is not a sendable header value"]
        env_headers[name] = value
    if env_headers:
        evidence["request_headers_from_env"] = {
            name: check["headers_from_env"][name]
            for name in sorted(env_headers)}
        evidence["request_headers"] = sorted(
            set(user_headers) | set(env_headers))
    headers = {"User-Agent": "showproof/0.1", **user_headers,
               **env_headers}
    if not any(k.lower() == "accept-encoding" for k in user_headers):
        headers["Accept-Encoding"] = "gzip, deflate"
    # URL userinfo becomes Basic auth (urllib alone sends it in the
    # Host header and the request dies); an explicit Authorization
    # header wins. Evidence keeps only the redacted URL.
    clean_url, url_auth = _split_url_userinfo(url)
    if url_auth and not any(k.lower() == "authorization"
                            for k in user_headers):
        headers["Authorization"] = url_auth
    clean_url = _normalize_web_url(clean_url)
    if _proxy_would_be_used(clean_url):
        # The fetch goes through the operator's environment
        # proxy; the receipt says so, without naming the proxy
        # or its credentials.
        evidence["env_proxy"] = True
    request = urllib.request.Request(
        clean_url, method=method, headers=headers)
    registry: set = set()
    chain: list = []
    # Secrets minted along the way (redirect userinfo/query keys,
    # Set-Cookie values) join the scrub list for the receipt.
    secret_sink: list = []
    opener = _web_opener(bool(follow), registry, chain, cookies=True,
                         secret_sink=secret_sink,
                         safe_network=no_commands)

    def _known_secrets(extra=()):
        return (_collect_header_secrets(headers)
                + _collect_url_secrets(url) + list(secret_sink)
                + list(extra))

    def _scrubbed_chain(secrets):
        return [{**hop,
                 "from": _evidence_text(_scrub_secret_values(
                     hop["from"], secrets), _TRUNC),
                 "to": _evidence_text(_scrub_secret_values(
                     hop["to"], secrets), _TRUNC)}
                for hop in chain]

    body_cap = 512 * 1024
    # `timeout` is a TOTAL deadline (connect + redirects + body), not
    # urllib's per-socket-read timeout: a drip-feed server sending a
    # byte every 0.3s otherwise holds the check open forever while
    # never tripping a single read timeout. Fetch on a daemon thread
    # and close the response if the deadline passes.
    holder: dict = {}

    def _fetch():
        try:
            with opener.open(request, timeout=timeout) as resp:
                holder["resp"] = resp
                holder.update(
                    status=resp.status,
                    raw=resp.read(body_cap + 1),
                    final_url=resp.geturl(),
                    headers=resp.headers,
                    trailers=_response_trailers(resp),
                    malformed_headers=
                    _response_malformed_headers(resp))
        except urllib.error.HTTPError as exc:
            # Includes 3xx when follow_redirects is false, redirect
            # loops (urllib gives up, surfaces the last 3xx), 4xx/5xx.
            holder["resp"] = exc
            try:
                raw = exc.read(body_cap + 1)
            except Exception:
                raw = b""
            holder.update(status=exc.code, raw=raw,
                          final_url=exc.geturl(), headers=exc.headers,
                          http_msg=str(exc.msg or ""),
                          trailers=_response_trailers(exc),
                          malformed_headers=
                          _response_malformed_headers(exc))
        except Exception as exc:  # URLError/OSError/timeout: reported
            holder["error"] = exc

    worker = threading.Thread(target=_fetch, daemon=True,
                              name="showproof-url")
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        # Shut every registered socket down to unblock the fetch
        # thread — including one still dripping response headers,
        # where no response object exists yet. Do NOT resp.close():
        # the buffered reader's lock is held by the in-progress
        # read, so close() blocks until the body ends — exactly the
        # hang the deadline exists to prevent.
        _shutdown_sockets(registry)
        worker.join(0.5)
        secrets = _known_secrets()
        evidence["url"] = _scrub_secret_values(evidence["url"],
                                               secrets)
        if chain:
            evidence["redirect_chain"] = _scrubbed_chain(secrets)
        return evidence, [
            f"request timed out after {timeout:g}s (total deadline, "
            f"including body download)"]
    if "error" in holder:
        secrets = _known_secrets()
        evidence["url"] = _scrub_secret_values(evidence["url"],
                                               secrets)
        if chain:
            evidence["redirect_chain"] = _scrubbed_chain(secrets)
        message = _scrub_secret_values(str(holder["error"]), secrets)
        blocked_at = message.find("blocked by --no-commands")
        if blocked_at != -1:
            # A name resolving private, or a redirect hop to one:
            # the pinned connection refused before connecting.
            # Report the block itself, not urllib's wrapping.
            evidence.update(executed=False, blocked=True,
                            blocked_by="--no-commands",
                            network_blocked=True)
            return evidence, [message[blocked_at:].rstrip("> ").strip()]
        return evidence, ["request failed: "
                          + _friendly_request_error(message)]
    status, raw = holder["status"], holder["raw"]
    resp_headers = holder.get("headers")
    location = (resp_headers.get("Location")
                or resp_headers.get("URI")) if resp_headers else None
    # Every credential in play: claim headers/URL, redirect-minted
    # secrets, the final URL/Location, and cookies the server set
    # (final response + jar). Any of them echoed into evidence
    # strings is scrubbed before the receipt is shared.
    jar_values = []
    for handler in opener.handlers:
        jar = getattr(handler, "cookiejar", None)
        if jar is not None:
            jar_values += [cookie.value for cookie in jar
                           if cookie.value]
    trailers = holder.get("trailers") or []
    secrets = _known_secrets(
        _collect_url_secrets(holder["final_url"])
        + _collect_url_secrets(location)
        + _collect_set_cookie_secrets(
            resp_headers.get_all("Set-Cookie")
            if resp_headers is not None else [])
        + _collect_set_cookie_secrets(
            [value for name, value in trailers
             if name.lower() == "set-cookie"])
        + [secret for name, value in trailers
           for secret in _collect_header_secrets({name: value})]
        + jar_values)
    evidence["url"] = _scrub_secret_values(evidence["url"], secrets)
    evidence["final_url"] = _evidence_text(
        _scrub_secret_values(
            _redact_url(holder["final_url"]), secrets), _TRUNC)
    if resp_headers is not None:
        if resp_headers.get("Content-Type"):
            # Shaped masking too, like body_excerpt: a server
            # putting an email/SSN in Content-Type (or an
            # asserted header below) wrote it into the receipt
            # verbatim while the same text in the body masked.
            evidence["content_type"] = _evidence_text(
                _mask_secret_shaped_text(_scrub_secret_values(
                    resp_headers.get("Content-Type"), secrets)))
        encodings = resp_headers.get_all("Content-Encoding")
        if encodings:
            # Scrubbed like content_type: a server echoing the
            # claim's credential as its Content-Encoding wrote the
            # secret into the shared receipt verbatim.
            evidence["content_encoding"] = _evidence_text(
                _mask_secret_shaped_text(_scrub_secret_values(
                    ", ".join(encodings), secrets)))
    body, body_truncated, decode_error = _decode_http_body(
        raw, resp_headers, body_cap,
        empty_ok=method == "HEAD" or status in (204, 205, 304)
        or 100 <= status < 200)
    framing_error = _http_framing_error(
        resp_headers, len(raw), body_cap, method, status)
    if framing_error and not decode_error:
        decode_error = framing_error
    if status in (204, 205) and not decode_error:
        # Null-body statuses: a browser's fetch body is null
        # whatever bytes the server sent, but http.client reads
        # a chunked 204's chunks (and any 205 body) as content,
        # so contains PASSed over SECRET no visitor ever sees
        # -- while the Content-Length form of the same 204 read
        # empty. Content on a 204/205 is a framing lie like
        # the others: fail closed. A genuinely empty 204/205
        # (Content-Length: 0, empty chunked) stays honest, and
        # 204's declared length counts even though http.client
        # left those bytes unread. HEAD/304 keep their
        # would-be Content-Length; contains there is already
        # refused below.
        declared = 0
        if resp_headers is not None:
            for value in resp_headers.get_all(
                    "Content-Length") or []:
                for part in value.split(","):
                    part = part.strip()
                    if re.fullmatch(r"[0-9]+", part) \
                            and len(part) <= 18:
                        declared = max(declared, int(part))
                    elif re.fullmatch(r"[0-9]+", part):
                        declared = max(declared, body_cap + 1)
        if raw or declared:
            decode_error = (
                f"HTTP {status} response carries a body "
                f"({max(len(raw), declared)} bytes); "
                f"{status} has no content, so the response "
                f"cannot be verified")
    if status == 304 or 100 <= status < 200:
        # Chunked 304 / 101 protocol bytes were recorded as
        # body_excerpt (and sniffed as a content type) though
        # contains is refused for having no verifiable body:
        # the receipt quoted a "body" that is a cached-copy
        # claim or another protocol's bytes.
        body = ""
        body_truncated = False
    trailer_framing = sorted({
        name for name, _value in trailers
        if name.lower() in ("content-encoding", "content-type",
                            "content-length",
                            "transfer-encoding", "trailer",
                            "host")})
    if trailer_framing and not decode_error:
        # Representation/framing fields in trailers (RFC 9110
        # forbids generating them there): browsers ignore a
        # trailer Content-Encoding and render the raw gzip,
        # expect_headers counts it present, and the body judge
        # searched the still-compressed bytes — not_contains
        # PASSed over the needle inside. Which reading is
        # "the" response is ambiguous; fail closed like the
        # other framing lies. Ordinary trailers (X-*, gRPC
        # status) stay judged as response headers.
        decode_error = (
            f"chunked trailer carries "
            f"{', '.join(trailer_framing)}; framing/"
            f"representation fields in trailers cannot be "
            f"verified (send them as response headers)")
    if resp_headers is not None and body:
        _main, _was_sniffed = _effective_main_type(
            resp_headers, body.encode("utf-8", "ignore"))
        if _was_sniffed:
            # Judged as HTML/XML by MIME sniffing, not by a
            # declared type: the receipt must say so.
            evidence["sniffed_content_type"] = _main
    if body_truncated:
        evidence["body_truncated"] = True
    # Wire bytes actually read (capped at body_cap + 1, flagged by
    # body_truncated) — not the decoded length, which gzip/charset
    # transcoding would make incomparable.
    evidence["body_bytes_read"] = len(raw)
    evidence["status"] = status
    evidence["redirected"] = holder["final_url"] != clean_url
    if chain:
        evidence["redirect_chain"] = _scrubbed_chain(secrets)
    if location:
        evidence["location"] = _evidence_text(
            _scrub_secret_values(
                _redact_url(location), secrets), _TRUNC)
    # A server echoing credentials into its body must not write
    # them into the shared receipt. Scrub before truncating: a
    # secret straddling the excerpt boundary leaked its prefix.
    evidence["body_excerpt"] = _mask_secret_shaped_text(
        _scrub_secret_values(
            body[:_TRUNC + 4096], secrets))[:_TRUNC]
    failures = []
    if holder.get("malformed_headers"):
        # The parser dropped the malformed line and every header
        # after it (Content-Encoding, Set-Cookie, the very header
        # a not_expect_headers claim names): the judged response
        # is not the served response, whatever the status/body.
        failures.append(
            "malformed response header line; headers after it "
            "cannot be verified (the response cannot be verified)")
    expect = check.get("expect_status", 200)
    if not _status_matches(expect, status):
        detail = f"HTTP status {status}, want {expect}"
        if 300 <= status < 400 and follow:
            detail += (" (redirect not followed to a final page: loop "
                       "or too many redirects; set follow_redirects: "
                       "false to assert the redirect itself)")
        elif evidence["redirected"]:
            detail += f" (redirected to {evidence['final_url']})"
        failures.append(detail)
    if follow:
        # A redirect loop / hop overflow / refused non-http target
        # surfaces as the last 3xx: with expect_status: 302 that
        # used to PASS as if the redirect itself had been claimed,
        # though follow_redirects asked for a final page. Asserting
        # a redirect requires follow_redirects: false.
        http_msg = holder.get("http_msg", "")
        if "infinite loop" in http_msg:
            failures.append(
                "redirect loop or too many redirects: no final page "
                "was reached (set follow_redirects: false to assert "
                "the redirect itself)")
        final_scheme = urllib.parse.urlparse(
            holder["final_url"]).scheme.lower()
        if final_scheme not in ("http", "https"):
            failures.append(
                f"redirect to non-http(s) URL was not followed: "
                f"{evidence['final_url']}")
        downgraded = any(
            urllib.parse.urlparse(hop["from"]).scheme.lower()
            == "https"
            and urllib.parse.urlparse(hop["to"]).scheme.lower()
            == "http" for hop in chain)
        if downgraded:
            evidence["https_downgrade"] = True
            failures.append(
                "https URL redirected down to http: the final page "
                f"({evidence['final_url']}) is unauthenticated "
                "plaintext, not proof of the https site (claim the "
                "http URL directly if that is the intent)")
    if resp_headers is not None and 300 <= status < 400:
        locations = []
        for name in ("Location", "URI"):
            locations += resp_headers.get_all(name) or []
        if len({v.strip() for v in locations}) > 1:
            # Asserting a redirect whose response names two
            # different targets: evidence showing only the first
            # hides the ambiguity other clients resolve differently.
            failures.append(
                "redirect response carries conflicting Location "
                "headers; target cannot be verified: "
                + _short_repr([_redact_url(v)
                               for v in locations]))
    if check.get("expect_headers") \
            or check.get("not_expect_headers"):
        # Header assertions judge the final response (after
        # redirects): names case-insensitive, values exact after
        # trimming optional whitespace, any one of duplicate
        # response headers may match. Observed claimed headers
        # are recorded (scrubbed: a Set-Cookie value is a live
        # credential) so the receipt shows what was asserted.
        observed = {}

        def _shown_values(name, values):
            # A sensitive response header's value is a live
            # credential the server minted (X-Session-Token,
            # X-Pwd): scrubbing only known secrets wrote it into
            # the shared receipt and failure verbatim. Redact by
            # name, whatever the value.
            if _is_sensitive_header(name):
                return ["***" for _v in values[:8]] + (
                    [f"…<+{len(values) - 8} more values>"]
                    if len(values) > 8 else [])
            shown = [_evidence_text(
                _mask_secret_shaped_text(
                    _scrub_secret_values(v, secrets)))
                for v in values[:8]]
            if len(values) > 8:
                shown.append(
                    f"…<+{len(values) - 8} more values>")
            return shown

        def _header_values(name):
            values = resp_headers.get_all(name) \
                if resp_headers is not None else None
            # Obs-fold: the parser keeps "2\r\n 3"; RFC 9112
            # recipients that accept folding read "2 3", and a
            # claim cannot even spell the folded form (control
            # characters are rejected), so compare unfolded.
            # Chunked trailers are response headers too: a
            # trailer X-Powered-By was invisible here, so
            # not_expect_headers passed over a sent header.
            return [re.sub(r"\r\n[ \t]*|\n[ \t]*", " ", v).strip()
                    for v in values or []] + [
                        value for trailer_name, value in trailers
                        if trailer_name.lower() == name.lower()]

        if len(raw) > body_cap and resp_headers is not None \
                and [v.strip().lower() for v in
                     resp_headers.get_all("Transfer-Encoding")
                     or []] == ["chunked"]:
            # The read stopped at the cap before the final
            # chunk, so trailers were never read: a claimed
            # header could be sitting in them unread.
            failures.append(
                "chunked response body exceeds the read cap; "
                "trailer headers cannot be verified")

        for name, wanted in (check.get("expect_headers")
                             or {}).items():
            values = _header_values(name)
            if values:
                observed[name] = _shown_values(name, values)
            if wanted.strip() not in values:
                shown_wanted = ("***" if _is_sensitive_header(name)
                                else wanted.strip())
                failures.append(
                    f"response header {name!r} is "
                    f"{_shown_values(name, values) if values else 'absent'}, want "
                    f"{shown_wanted!r}")
        for name in check.get("not_expect_headers") or []:
            values = _header_values(name)
            if values:
                observed[name] = _shown_values(name, values)
                failures.append(
                    f"response header {name!r} is present "
                    f"({_shown_values(name, values)}), claim says "
                    f"it must be absent")
        if observed:
            evidence["response_headers"] = observed
    if decode_error:
        failures.append(decode_error)
    if (check.get("contains") or check.get("not_contains")) and (
            method == "HEAD" or status == 304
            or 100 <= status < 200):
        # HEAD/304/1xx responses carry no verifiable body by
        # definition (304 = "your cached copy is current", but this
        # check holds no cached copy; 101's bytes are the upgraded
        # protocol): contains would always fail and not_contains
        # would vacuously pass. 204/205 are genuinely empty, so
        # not_contains there stays honest.
        what = ("HEAD response" if method == "HEAD"
                else f"HTTP {status} response")
        failures.append(f"{what} has no body to verify; contains/"
                        "not_contains cannot be verified (use GET "
                        "on a 200 response)")
    elif not decode_error:
        contains_failures = _contains_failures(body, check,
                                               "response body")
        decoded = _decoded_body_texts(body, resp_headers)
        if decoded:
            # The consumer's text counts both ways: a needle only
            # present decoded (JSON \u escape, HTML entity)
            # satisfies contains, and a forbidden needle hiding
            # behind an escape fails not_contains.
            for needle in _as_list(check.get("contains")):
                if not isinstance(needle, str):
                    continue
                failure = (f"response body does not contain "
                           f"{_short_repr(needle)}")
                if failure in contains_failures and any(
                        variant in haystack_variant
                        for text in decoded
                        for variant in _search_norms(needle)
                        for haystack_variant
                        in _search_norms(text)):
                    contains_failures.remove(failure)
            for text in decoded if check.get("not_contains") \
                    else []:
                for failure in _contains_failures(
                        text,
                        {"not_contains":
                         check.get("not_contains")},
                        "response body"):
                    if failure not in contains_failures:
                        contains_failures.append(failure)
        if body_truncated:
            contains_failures = [
                f + f" (only the first {body_cap} bytes were searched)"
                if "does not contain" in f else f
                for f in contains_failures]
        failures += contains_failures
    if check.get("json_assertions"):
        if method == "HEAD" or status == 304 \
                or 100 <= status < 200:
            what = ("HEAD response" if method == "HEAD"
                    else f"HTTP {status} response")
            failures.append(
                f"{what} has no body to verify; json_assertions "
                f"cannot be verified (use GET on a 200 response)")
        elif decode_error:
            failures.append(
                "json_assertions cannot be verified: the "
                "response body could not be decoded")
        elif body_truncated:
            failures.append(
                f"response body exceeds {body_cap} bytes; "
                f"json_assertions cannot be verified over the "
                f"unread tail")
        elif status == 206:
            failures.append(
                "HTTP 206 partial content: json_assertions "
                "cannot be verified over a slice of the "
                "resource")
        else:
            observed_json, json_failures = \
                _json_assertion_failures(body, check, secrets)
            if observed_json is not None:
                evidence["json_assertions"] = observed_json
            failures += json_failures
    if status == 206 and check.get("not_contains"):
        # 206 is a slice of the resource (Range request or a
        # server answering partial unasked): forbidden text in
        # the unserved ranges is invisible, so not_contains over
        # the slice is a fake pass. contains stays honest — the
        # needle was in the bytes actually served.
        failures.append(
            "HTTP 206 partial content: not_contains cannot be "
            "verified over the unserved ranges of the resource")
    if body_truncated and check.get("not_contains"):
        # A forbidden needle past the read cap would be invisible:
        # inconclusive is a FAIL, never a pass.
        failures.append(
            f"response body exceeds {body_cap} bytes; not_contains "
            f"cannot be verified over the unread tail")
    # Shaped masking over failures too: an unsupported
    # Content-Encoding token or asserted header value carrying
    # an SSN/email quoted it verbatim, while the same text in
    # body_excerpt masked (json/text failures already mask).
    return evidence, [_mask_secret_shaped_text(
                          _scrub_secret_values(f, secrets))
                      for f in failures]


# ---------------------------------------------------------------- json ---

def _check_json(check, base_dir, bundle_dir):
    evidence = {}
    failures = []
    key_before = None
    # Runner type defenses (claim layer rejects these shapes;
    # direct API must not coerce them into a different claim):
    # key: 123 addressed the "123" key, and exists: "false"/0
    # was truthy-or-ignored, so a present key PASSed an absence
    # claim spelled as a string.
    if check.get("key") is not None \
            and not isinstance(check["key"], str):
        return evidence, [f"json key must be a string, got "
                          f"{_short_repr(check['key'])}"]
    if "exists" in check and not isinstance(check["exists"], bool):
        return evidence, [f"json exists must be a boolean, got "
                          f"{_short_repr(check['exists'])}"]
    if check.get("path"):
        path = _resolve(check["path"], base_dir)
        evidence["path"] = path
        if not os.path.isfile(path):
            return evidence, [f"json file does not exist: {path}"]
        key_before = _stable_file_key(path)
        evidence["bytes"] = os.path.getsize(path)
        if evidence["bytes"] > _READ_CAP:
            # A truncated prefix would report misleading "invalid
            # JSON"; say the real reason (same as the data check).
            return evidence, [
                f"json file is {evidence['bytes']} bytes, over the "
                f"{_READ_CAP // (1024*1024)}MB verification cap"]
        try:
            text = _read_text(path, strict=True)
        except UnicodeDecodeError as exc:
            return evidence, [f"json file is not valid UTF-8/16/32 "
                              f"text: {exc}"]
    else:
        text = check["data"] if isinstance(check["data"], str) \
            else json.dumps(check["data"])
    try:
        data = _loads_strict(text)
    except (ValueError, RecursionError) as exc:
        return evidence, [f"invalid JSON: {exc}"]
    evidence["top_level_type"] = type(data).__name__
    # Credential values anywhere in the document (or claimed
    # equals): a duplicate under an innocent key, or a needle
    # quoting the value bare, scrubs like the labelled copy.
    doc_secrets = _credential_values_in(data)
    for value in _credential_values_in(check.get("equals")):
        if value not in doc_secrets:
            doc_secrets.append(value)

    def scrubbed(failures):
        # Canonical shaped mask too: a claimed equals/needle
        # quoting a bare SSN/card/email (not in the document,
        # so not a collected secret) rode into the failure
        # text and receipt unmasked.
        return [_mask_secret_shaped_text(
                    _scrub_secret_values(f, doc_secrets))
                for f in failures]
    # not_contains is a raw-text gate over the whole file (the
    # scaffold REPLACE_ME gate), unlike contains which probes the
    # addressed value. A placeholder in a deep/unpinned key fails.
    failures.extend(dict.fromkeys(
        _contains_failures(
            text, {"not_contains": check.get("not_contains")}, "json")
        + _parsed_not_contains_failures(data, check, "json")))
    key = check.get("key")
    # key "" addresses the empty-string key; only an absent key
    # means "the whole document".
    value = _json_lookup(data, key) if key is not None else data
    # A credential-named key's value is masked wherever the receipt
    # would quote it (evidence, mismatch/contains failures); the
    # judgement itself still compares the real value.
    key_sensitive = key is not None and _is_credential_name(
        _split_json_key(str(key))[-1])
    if key is None and "exists" in check:
        # exists is about a key; without one it asserted nothing
        # and any valid JSON passed (exists: false included).
        failures.append(
            "json exists has no meaning without key; name the key "
            "whose presence/absence is claimed")
    if key is not None:
        evidence["key"] = key if len(str(key)) <= _TRUNC \
            else _short_repr(str(key), _TRUNC)
        evidence["value"] = None if value is _MISSING \
            else _mask_secret_shaped(
                _scrub_obj_secret_values(_evidence_value(
                    _mask_credential_values(
                        value, key_sensitive)),
                    doc_secrets))
        if value is _MISSING:
            if check.get("exists", True):
                failures.append(
                    f"key {_short_repr(key)} not present in JSON")
            elif "equals" in check or check.get("contains") is not None:
                # exists: false plus equals/contains used to pass
                # vacuously on the missing key: an absent value
                # cannot equal or contain anything.
                failures.append(
                    f"key {_short_repr(key)} is absent, so it "
                    f"cannot satisfy equals/contains")
            return evidence, scrubbed(failures)
        if check.get("exists") is False:
            failures.append(
                f"key {_short_repr(key)} present but claim says absent")
    if "equals" in check:
        claimed = check["equals"]
        try:
            equal = _json_equal(value, claimed)
        except RecursionError:
            equal = False
        if not equal:
            failures.append(
                f"value {_short_repr(_mask_credential_values(value, key_sensitive))} "
                f"!= claimed "
                f"{_short_repr(_mask_credential_values(claimed, key_sensitive))}")
    if isinstance(check.get("contains"), list) \
            and not check["contains"]:
        # contains: [] asserted nothing and passed any value
        # (the claim layer rejects it; the runner defends too).
        failures.append(
            "json contains is an empty list; it asserts nothing")
    for needle in _as_list(check.get("contains")):
        if isinstance(value, str):
            # Substring means a string needle: str(123) / str(True)
            # coercion let contains: 123 pass against "abc123" and
            # contains: true against "True story" — the same type
            # confusion equals already rejects.
            # Substring search is text search: line endings,
            # composition, and invisible characters normalize
            # the same way as the text check. List membership
            # and object keys below stay exact.
            ok = isinstance(needle, str) \
                and bool(_search_norm(needle).strip()) \
                and any(variant in haystack_variant
                        for variant in _search_norms(needle)
                        for haystack_variant
                        in _search_norms(value))
        elif isinstance(value, (list, tuple)):
            # Strict membership: True must not match a 1 element.
            try:
                ok = any(_json_equal(item, needle) for item in value)
            except RecursionError:
                ok = False
        elif isinstance(value, dict):
            # Object keys are strings; a list/dict needle used to
            # raise TypeError (unhashable) and crash the check.
            ok = isinstance(needle, str) and needle in value
        else:
            ok = False
        if not ok:
            # Under a credential key the needle is a substring of
            # the secret itself; under an innocent key it is the
            # claim author's own text and stays readable.
            shown = "***" if key_sensitive and isinstance(
                needle, str) else needle
            failures.append(
                f"value does not contain {_short_repr(shown)}")
    if key is None and "equals" not in check \
            and check.get("contains") is None \
            and check.get("not_contains") is None \
            and (data is None or data == {} or data == []
                 or data == ""):
        # A bare json check asserts only that the file parses;
        # null/{}/[]/"" is a stub, not a deliverable (an explicit
        # equals: null / key claim still proves emptiness).
        failures.append(
            "json document is empty (null/{}/[]/\"\"); a bare "
            "parse check on a stub proves nothing -- assert a "
            "key/value, or equals if emptiness is the claim")
    if key_before is not None and _stable_file_key(path) != key_before:
        failures.append(
            f"json file changed during the check: {path} "
            f"(bytes and value may describe different versions; "
            f"re-run)")
    return evidence, scrubbed(failures)


# ---------------------------------------------------------------- text ---

def _count_text_chars(path: str) -> int:
    """Content length (see _content_length) of a file past the
    read cap, streamed with the BOM-declared encoding. Counting
    raw codepoints let invisible/combining padding inflate a
    huge file the same way it inflated a small one; counting
    only the 16MB prefix failed a 20MB file claiming 17M
    characters it actually had."""
    from collections import Counter
    counter = Counter()
    zwj_joins = 0
    ri_pairs = 0
    carry = ""  # trailing CR / ZWJ / regional-indicator run
    # ANSI sequences do not count (see _content_length); the
    # stripper is stateful so a sequence split across chunks
    # cannot leak its parameter bytes into the count.
    stripper = _AnsiStripper()
    with open(path, "rb") as fh:
        first = fh.read(1 << 20)
        decoder = codecs.getincrementaldecoder(
            _bom_encoding(first))(errors="replace")
        chunk = first
        while chunk:
            text = carry + stripper.feed(decoder.decode(chunk))
            chunk = fh.read(1 << 20)
            if chunk:
                # Hold back a trailing CR (CRLF may split), ZWJ
                # (its joined character is in the next chunk),
                # and regional-indicator run (flag pairing).
                hold = 0
                if text.endswith("\r"):
                    hold = 1
                tail = text[len(text) - hold:] if hold else ""
                body = text[:len(text) - hold] if hold else text
                if body.endswith("\u200d"):
                    tail = "\u200d" + tail
                    body = body[:-1]
                run = re.search(
                    "[\U0001f1e6-\U0001f1ff]+\\Z", body)
                if run and run.end() == len(body):
                    tail = run.group() + tail
                    body = body[:run.start()]
                carry = tail
            else:
                body = text
                carry = ""
            body = _lf(_nfc(body))
            counter.update(body)
            zwj_joins += body.count("\u200d")
            ri_pairs += sum(len(run) // 2
                            for run in _RI_RUN_RE.findall(body))
        tail_text = _lf(_nfc(stripper.feed(
            decoder.decode(b"", final=True))))
        counter.update(tail_text)
        zwj_joins += tail_text.count("\u200d")
        ri_pairs += sum(len(run) // 2
                        for run in _RI_RUN_RE.findall(tail_text))
    total = sum(count * _char_weight(ch)
                for ch, count in counter.items())
    return max(0, total - zwj_joins - ri_pairs)


_BINARY_MAGICS = ((b"%PDF-", "PDF"), (b"PK\x03\x04", "zip"),
                  (b"\x89PNG\r\n\x1a\n", "PNG"),
                  (b"\xff\xd8\xff", "JPEG"),
                  (b"GIF87a", "GIF"), (b"GIF89a", "GIF"))


# Format verdicts per file identity: the scan streams the whole
# file, and every text check on one artifact (contains, regex,
# min_length as separate checks) re-streamed it. Zero-size stat
# (procfs-style, where the key does not move with content) is
# never cached, matching _sha256_counted.
_TEXT_FORMAT_CACHE: dict = {}


def _text_file_format_failure(path: str):
    key = _file_key(path)
    if key is not None and key[2] > 0:
        with _CACHE_LOCK:
            hit = _TEXT_FORMAT_CACHE.get(key, _CACHE_MISS)
        if hit is not _CACHE_MISS:
            return hit
    else:
        key = None
    result = _text_file_format_failure_uncached(path)
    if key is not None:
        with _CACHE_LOCK:
            if len(_TEXT_FORMAT_CACHE) > 512:
                _TEXT_FORMAT_CACHE.clear()
            _TEXT_FORMAT_CACHE[key] = result
    return result


_CACHE_MISS = object()


def _text_file_format_failure_uncached(path: str):
    """Failure text when a claimed text file is not text, else None.

    The document check already refuses binary magic in a .md/.txt;
    the text check happily searched the bytes: a PNG with "hello"
    appended satisfied contains, a BOM-less UTF-16 file (NUL
    between every letter) satisfied not_contains + min_length
    while carrying the forbidden word, and a latin-1 file hid a
    non-ASCII forbidden needle behind decode-replacement
    mojibake. Stream the whole file: known binary magic, NUL
    bytes outside a UTF-16/32 BOM encoding, and bytes that do
    not strictly decode in the BOM-declared encoding (UTF-8 by
    default) are not a text deliverable."""
    with open(path, "rb") as fh:
        first = fh.read(1 << 20)
        for magic, kind in _BINARY_MAGICS:
            if first.startswith(magic):
                return (f"text file {path} has binary content "
                        f"({kind} magic); it is not a text "
                        f"deliverable -- rename/convert it, or "
                        f"prove it with a file/image/document "
                        f"check")
        encoding = _bom_encoding(first)
        decoder = codecs.getincrementaldecoder(encoding)(
            errors="strict")
        chunk = first
        while chunk:
            if encoding in ("utf-8", "utf-8-sig") \
                    and b"\x00" in chunk:
                return (f"text file {path} contains NUL bytes "
                        f"(binary content, or UTF-16/32 without "
                        f"a BOM); it is not plain text -- "
                        f"convert it to UTF-8 (or UTF-16/32 "
                        f"with BOM)")
            try:
                decoder.decode(chunk)
            except UnicodeDecodeError as exc:
                return (f"text file {path} is not valid "
                        f"{encoding} text: {exc}; convert it "
                        f"to UTF-8 (a BOM-declared UTF-16/32 "
                        f"file is honoured) -- mojibake cannot "
                        f"prove text content")
            chunk = fh.read(1 << 20)
        try:
            decoder.decode(b"", final=True)
        except UnicodeDecodeError as exc:
            return (f"text file {path} is not valid "
                    f"{encoding} text: {exc}; convert it "
                    f"to UTF-8 (a BOM-declared UTF-16/32 "
                    f"file is honoured)")
    return None


# ------------------------------------------------------------ citations ---
# Citation proof extends text/document instead of adding a 16th
# check type: the artifact under proof is still the document, and
# each cited URL is verified by the url runner itself, inheriting
# SSRF safe-mode pinning, body caps, total timeouts, redirect and
# decode handling. `citations: true` requires at least one cited
# URL and every cited URL reachable (2xx after redirects); the
# object form adds min/timeout/expect_status and quotes --
# [{url, quote}] asserting the quoted text actually appears on
# the cited page, which is what catches a fabricated citation
# whose link merely resolves.

_CITATION_MAX_URLS = 50
_CITATION_FENCE_RE = re.compile(
    r"(?ms)^[ \t]*(```+|~~~+)[^\n]*\n.*?^[ \t]*\1[ \t]*$")
_CITATION_INLINE_CODE_RE = re.compile(r"(`+)(?:(?!\1).)*?\1", re.S)
_CITATION_MD_LINK_RE = re.compile(
    r"(?<!!)\[[^\]]*\]\(\s*<?(https?://[^)\s>]+)>?")
_CITATION_REF_DEF_RE = re.compile(
    r"(?mi)^[ \t]{0,3}\[([^\]]+)\]:[ \t]*<?(https?://[^\s>]+)>?")
_CITATION_HTML_COMMENT_RE = re.compile(r"<!--.*?(?:-->|$)", re.S)
_CITATION_HREF_RE = re.compile(
    r"""(?i)\bhref\s*=\s*["'](https?://[^"'\s>]+)["']""")
_CITATION_BARE_RE = re.compile(
    r"https?://[^\s<>\[\]{}|\\^`\"']+", re.IGNORECASE)


def _citations_config(check):
    """(config, error): normalized citations field or why not.

    config = {min, timeout, expect_status, quotes:[{url,quote}]}
    Shared by claim validation and the runner so both judge the
    same shapes; a malformed field is an error, never silently
    dropped (dropped citations would PASS an uncited document).
    """
    raw = check.get("citations")
    if raw is None:
        return None, None
    if raw is True:
        raw = {}
    elif raw is False:
        return None, ("citations: false asserts nothing; omit the "
                      "field, or set citations: true to require "
                      "cited URLs to resolve")
    elif not isinstance(raw, dict):
        return None, ("citations must be true or an object like "
                      "{\"min\": 2, \"quotes\": [{\"url\": "
                      "\"https://...\", \"quote\": \"...\"}]}, got "
                      f"{_short_repr(raw)}")
    unknown = set(raw) - {"min", "timeout", "expect_status",
                          "quotes"}
    if unknown:
        return None, (f"citations has unknown field(s) "
                      f"{sorted(map(str, unknown))}; valid: min, "
                      f"timeout, expect_status, quotes")
    minimum = raw.get("min", 1)
    if isinstance(minimum, bool) or not isinstance(minimum, int) \
            or not 1 <= minimum <= _CITATION_MAX_URLS:
        return None, (f"citations min must be an integer "
                      f"1-{_CITATION_MAX_URLS}, got "
                      f"{_short_repr(minimum)} (min: 0 would let an "
                      f"uncited document pass)")
    timeout = raw.get("timeout", 10)
    if isinstance(timeout, bool) \
            or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout) \
            or not 0 < timeout <= 300:
        return None, (f"citations timeout must be a positive "
                      f"number of seconds (at most 300, per cited "
                      f"URL), got {_short_repr(timeout)}")
    expect = raw.get("expect_status", "2xx")
    if not _valid_expect_status(expect):
        return None, (f"citations expect_status must be an "
                      f"integer 100-599, a status class like "
                      f"'2xx', or a non-empty list of integers "
                      f"100-599, got {_short_repr(expect)}")
    quotes = raw.get("quotes", [])
    if not isinstance(quotes, list) \
            or len(quotes) > _CITATION_MAX_URLS:
        return None, (f"citations quotes must be a list of at "
                      f"most {_CITATION_MAX_URLS} "
                      f"{{\"url\", \"quote\"}} entries")
    for entry in quotes:
        if not isinstance(entry, dict) \
                or set(entry) != {"url", "quote"}:
            return None, ("citations quotes entries must be "
                          "{\"url\": \"https://...\", \"quote\": "
                          "\"text on that page\"} with no other "
                          "fields")
        url, quote = entry["url"], entry["quote"]
        if not isinstance(url, str) \
                or not re.match(r"https?://", url, re.IGNORECASE) \
                or "\\" in url \
                or any(ord(ch) <= 32 or ord(ch) == 127
                       for ch in url) \
                or _web_target_error(url):
            return None, (f"citations quote url must be a valid "
                          f"http(s) URL, got "
                          f"{_short_repr(_redact_url(url))}")
        if not isinstance(quote, str) or not quote.strip() \
                or len(quote) > 2000 \
                or not _has_visible_content(quote):
            return None, ("citations quote must be visible text "
                          "of at most 2000 characters copied "
                          "from the cited page")
    return {"min": minimum, "timeout": timeout,
            "expect_status": expect, "quotes": quotes}, None


_CITATION_TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid",
    "igshid", "ref_src", "ref_url", "_hsenc", "_hsmi", "vero_id",
    "wickedid", "yclid", "twclid", "li_fat_id", "mkt_tok"}


def _citation_key(url: str) -> str:
    """Identity of a cited source: normalized, fragment dropped
    (two section links to one page are one fetch), and spelling
    variants of one source merged -- http/https, a leading
    ``www.``, a trailing slash, and tracking parameters
    (``utm_*``/click ids) do not make one page into two sources
    toward a citations ``min``. Real query parameters stay: they
    can name a different document."""
    normalized = _normalize_web_url(url).split("#", 1)[0]
    try:
        parts = urllib.parse.urlparse(normalized)
    except ValueError:
        return normalized
    host = parts.hostname or ""
    if host.startswith("www."):
        host = host[4:]
    port = parts.port
    if port in (80, 443):
        port = None
    netloc = host + (f":{port}" if port else "")
    path = parts.path.rstrip("/") or "/"
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(
        parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
        and k.lower() not in _CITATION_TRACKING_PARAMS]
    return urllib.parse.urlunparse((
        "https", netloc, path, "",
        urllib.parse.urlencode(kept), ""))


def _extract_citations(text: str) -> list:
    """Unique cited http(s) URLs in document order.

    Markdown links, reference definitions, HTML hrefs, autolinks
    and bare URLs count; image embeds and URLs inside code
    fences/spans do not (an example URL in a code block is not a
    citation). Trailing sentence punctuation is stripped.
    """
    # HTML comments render as nothing: a URL parked in one is
    # not a citation a reader can follow (same for the
    # markdown comment spelling, an unused reference def).
    prose = _CITATION_HTML_COMMENT_RE.sub(" ", text)
    # Markdown comment definitions and raw-HTML elements the
    # reader never sees (display:none / visibility:hidden /
    # hidden attribute) are not citations either.
    prose = re.sub(r"(?mi)^[ \t]{0,3}\[//\]:.*$", " ", prose)
    prose = re.sub(
        r"(?is)<(\w+)\b[^>]*(?:style\s*=\s*[\"'][^\"']*"
        r"(?:display\s*:\s*none|visibility\s*:\s*hidden)"
        r"|(?<=\s)hidden(?=[\s=>]))[^>]*>.*?</\1\s*>",
        " ", prose)
    prose = _CITATION_FENCE_RE.sub(" ", prose)
    # An unclosed fence makes the rest of the file code.
    fence = re.search(r"(?m)^[ \t]*(```+|~~~+)", prose)
    if fence:
        prose = prose[:fence.start()]
    prose = _CITATION_INLINE_CODE_RE.sub(" ", prose)
    # Image embeds are not citations; strip them whole or the
    # bare-URL scan would resurrect the embed target.
    prose = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", prose)
    found = []
    for pattern, group in ((_CITATION_MD_LINK_RE, 1),
                           (_CITATION_HREF_RE, 1),
                           (_CITATION_BARE_RE, 0)):
        for match in pattern.finditer(prose):
            found.append((match.start(group), match.group(group)))
    # A reference/footnote definition renders only where the
    # body references its label ([label], [text][label],
    # [^label]); an unreferenced definition is invisible in
    # the rendered document, so a sources block nobody cites
    # cannot satisfy min. The bare-URL scan above would
    # resurrect every definition, so definitions are removed
    # from the prose first and re-added only when referenced.
    # (Bare URLs in a plain references list still count: they
    # are visible text, the extracted-PDF shape.)
    # Footnote definitions carry prose before the URL
    # ([^1]: Author. https://...); same rule: visible only
    # where the body references the footnote.
    footnotes = list(re.finditer(
        r"(?mi)^[ \t]{0,3}\[(\^[^\]]+)\]:[^\n]*$", prose))
    if footnotes:
        body = prose
        for match in reversed(footnotes):
            body = body[:match.start()] + " " + body[match.end():]
        found = [(pos, url) for pos, url in found
                 if not any(m.start() <= pos < m.end()
                            for m in footnotes)]
        for match in footnotes:
            label = re.escape(match.group(1).strip())
            if re.search(r"\[" + label + r"\]",
                         body, re.IGNORECASE):
                for url_match in _CITATION_BARE_RE.finditer(
                        match.group(0)):
                    found.append((match.start()
                                  + url_match.start(),
                                  url_match.group(0)))
    defs = list(_CITATION_REF_DEF_RE.finditer(prose))
    if defs:
        body = _CITATION_REF_DEF_RE.sub(" ", prose)
        found = [(pos, url) for pos, url in found
                 if not any(m.start(2) <= pos < m.end(2)
                            for m in defs)]
        for match in defs:
            label = re.escape(match.group(1).strip())
            if re.search(r"\[" + label + r"\]",
                         body, re.IGNORECASE):
                found.append((match.start(2), match.group(2)))
    urls, seen = [], set()
    for _pos, url in sorted(found):
        while url and url[-1] in ".,;:!?":
            url = url[:-1]
        while url and url[-1] in ")]}" \
                and url.count(url[-1]) > url.count(
                    {")": "(", "]": "[", "}": "{"}[url[-1]]):
            url = url[:-1]
        if not url or _web_target_error(url):
            continue
        key = _citation_key(url)
        if key not in seen:
            seen.add(key)
            urls.append(url)
    return urls


def _citation_failures(text, check, base_dir, bundle_dir,
                       no_commands=False):
    """(evidence, failures) for a text/document citations field.

    Every unique cited URL is fetched once through _check_url
    (quotes for that URL ride along as contains needles), so a
    dead link, a wrong status, a safe-mode-blocked target and a
    fabricated quote all FAIL with the url check's own evidence.
    """
    config, error = _citations_config(check)
    if error:
        return {}, [error]
    if config is None:
        return {}, []
    urls = _extract_citations(text)
    evidence = {"found": len(urls), "min": config["min"],
                "verified": 0, "urls": []}
    failures = []
    if len(urls) < config["min"]:
        failures.append(
            f"document cites {len(urls)} URL(s), want at least "
            f"{config['min']} (citations: no citations found "
            f"means the claims are unsourced; add markdown links "
            f"or bare URLs to the sources)")
    if len(urls) > _CITATION_MAX_URLS:
        failures.append(
            f"document cites {len(urls)} unique URLs, over the "
            f"{_CITATION_MAX_URLS}-citation verification cap; "
            f"split the document or cite fewer sources (a "
            f"partially verified reference list proves nothing "
            f"about the rest)")
        return evidence, failures
    quotes_by_key = {}
    for entry in config["quotes"]:
        quotes_by_key.setdefault(
            _citation_key(entry["url"]), []).append(entry)
    cited_keys = {_citation_key(url) for url in urls}
    for key, entries in quotes_by_key.items():
        if key not in cited_keys:
            failures.append(
                f"citations quote names {_redact_url(entries[0]['url'])} "
                f"which the document does not cite; quote proof "
                f"must anchor to a citation in the document")
    for url in urls:
        entries = quotes_by_key.get(_citation_key(url), [])
        sub = {"type": "url", "url": url,
               "expect_status": config["expect_status"],
               "timeout": config["timeout"]}
        if entries:
            sub["contains"] = [entry["quote"] for entry in entries]
        sub_evidence, sub_failures = _check_url(
            sub, base_dir, bundle_dir, no_commands=no_commands)
        record = {"url": _redact_url(url),
                  "ok": not sub_failures}
        if "status" in sub_evidence:
            record["status"] = sub_evidence["status"]
        if sub_evidence.get("final_url") \
                and _citation_key(sub_evidence["final_url"]) \
                != _citation_key(url):
            record["final_url"] = sub_evidence["final_url"]
        if entries:
            record["quotes"] = len(entries)
        if sub_evidence.get("env_proxy"):
            record["env_proxy"] = True
        evidence["urls"].append(record)
        if sub_failures:
            for failure in sub_failures:
                if entries and "does not contain" in failure:
                    failures.append(
                        f"citation {_redact_url(url)}: quoted "
                        f"text not found on the cited page "
                        f"({failure}); the quote is fabricated, "
                        f"paraphrased, or the page changed")
                else:
                    failures.append(
                        f"citation {_redact_url(url)}: {failure}")
        else:
            evidence["verified"] += 1
    if config["quotes"]:
        evidence["quotes_checked"] = len(config["quotes"])
    return evidence, failures


# ------------------------------------------------- document completeness --
#
# Shared by the text and document checks: the majority deliverable
# is a written document/report, and "contains Summary" alone
# passes a stub with TODOs, no title, sections out of order, and
# an empty table. These fields assert completeness directly:
#   sections: [..]        required headings, in order
#   title: "..."          exact title (first heading / first line)
#   require_title: true   some real title line is present
#   min_words: N          visible words outside fenced code
#   no_placeholders: true no TODO/TBD/FIXME/REPLACE_ME/lorem
#                         ipsum/XXX/[insert ...] left behind
#   allow_placeholders_in_code: true
#                         placeholders inside fenced code blocks
#                         or inline code spans are examples, not
#                         unfinished prose, and are exempt.
#                         Default false: code is judged too, so
#                         a quoted TODO in an example FAILs
#                         unless the claim opts in. Extracted
#                         PDF/DOCX text carries no fence markers,
#                         so the exemption can only apply where
#                         the source text itself marks code
#                         (markdown/text); it never guesses.
#   min_tables: N         at least N tables
#   tables_non_empty: true
#                         at least one table, and every table
#                         has a data row with a non-empty cell
# Tables are markdown pipe tables (header + --- separator) and
# tab-separated blocks (>=2 lines, >=2 columns), the shapes
# extracted document text actually carries. A space-aligned
# PDF table is not guessed at: min_tables on it FAILs honestly
# rather than passing on alignment noise.

_COMPLETENESS_FIELDS = ("sections", "title", "require_title",
                        "min_words", "no_placeholders",
                        "allow_placeholders_in_code",
                        "min_tables", "tables_non_empty")

_PLACEHOLDER_PATTERNS = (
    ("TODO", re.compile(r"\bTODO\b", re.IGNORECASE)),
    ("TBD", re.compile(r"\bTBD\b", re.IGNORECASE)),
    ("FIXME", re.compile(r"\bFIXME\b", re.IGNORECASE)),
    ("REPLACE_ME", re.compile(r"\bREPLACE[-_ ]?ME\b",
                               re.IGNORECASE)),
    ("lorem ipsum", re.compile(r"\blorem\s+ipsum\b",
                                re.IGNORECASE)),
    ("XXX", re.compile(r"\bXXX+\b", re.IGNORECASE)),
    ("[insert ...]", re.compile(
        r"\[\s*(?:insert|your|enter|add|fill(?:\s+in)?)\b[^\]]*\]",
        re.IGNORECASE)),
    ("<insert ...>", re.compile(
        r"<\s*(?:insert|your|enter)\b[^>]*>", re.IGNORECASE)),
    ("TBC", re.compile(r"\bTBC\b", re.IGNORECASE)),
    ("lorem", re.compile(r"\blorem\b", re.IGNORECASE)),
    ("{{...}}", re.compile(r"\{\{[^{}]+\}\}")),
    ("insert figure/table", re.compile(
        r"\b(?:insert|add)\s+(?:figure|table|chart|image|"
        r"photo|diagram)\b", re.IGNORECASE)),
    ("to be written", re.compile(
        r"\bto be (?:written|completed|added|filled in)\b",
        re.IGNORECASE)),
)


# Line-anchored placeholders, judged on the raw text: the
# folded views above collapse whitespace, which would turn a
# markdown horizontal rule (____ alone on a line) into a
# fill-in blank and lose "Coming soon" as a whole line.
_PLACEHOLDER_LINE_PATTERNS = (
    ("____", re.compile(
        r"(?<=[^\S\n])_{4,}(?=[^\S\n]|$)", re.MULTILINE)),
    ("coming soon", re.compile(
        r"(?mi)^[^\S\n]*coming soon[.!]?[^\S\n]*$")),
)


def _completeness_error(check: dict):
    """Shape error for the completeness fields, or None. Shared
    by the claim parser and the runners so a raw dict and a
    parsed claim judge the same shapes. Trivial spellings
    (min_words: 0, no_placeholders: false) assert nothing and
    are rejected, not silently dropped."""
    sections = check.get("sections")
    if sections is not None:
        if not isinstance(sections, list) or not sections \
                or len(sections) > 100 or any(
                    not isinstance(s, str) or not s.strip()
                    or len(s) > 500 for s in sections):
            return ("sections must be a non-empty list of up to "
                    "100 heading strings")
    title = check.get("title")
    if title is not None and (not isinstance(title, str)
                              or not title.strip()
                              or len(title) > 500):
        return "title must be a non-empty string"
    for field_name in ("require_title", "no_placeholders",
                       "tables_non_empty"):
        value = check.get(field_name)
        if value is not None and value is not True:
            return (f"{field_name} must be true when given "
                    f"(false asserts nothing; drop it)")
    allow = check.get("allow_placeholders_in_code")
    if allow is not None and not isinstance(allow, bool):
        return "allow_placeholders_in_code must be true/false"
    if allow is True and check.get("no_placeholders") is not True:
        return ("allow_placeholders_in_code needs "
                "no_placeholders: true (alone it asserts "
                "nothing)")
    for field_name in ("min_words", "min_tables"):
        value = check.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value < 1
                                  or value > 10_000_000):
            return (f"{field_name} must be an integer "
                    f"1-10000000, got {_short_repr(value)}")
    return None


def _strip_code(text: str) -> str:
    """Text with fenced code blocks and inline code spans
    removed (line structure kept for fences). An unterminated
    fence swallows the rest, as a markdown renderer shows it."""
    lines = _lf(text).split("\n")
    out, fence = [], None
    for line in lines:
        stripped = line.lstrip()
        marker = None
        for ch in ("`", "~"):
            if stripped.startswith(ch * 3):
                marker = ch
                break
        if fence is None and marker:
            fence = marker
            out.append("")
            continue
        if fence is not None:
            if marker == fence:
                fence = None
            out.append("")
            continue
        out.append(line)
    text = "\n".join(out)
    # Inline spans: `code` / ``code`` on one line.
    return re.sub(r"(`+)(?:(?!\1).)*?\1", " ", text)


def _heading_norm(value: str) -> str:
    """Heading comparison form: markdown decoration, leading
    numbering (1. / 1) / Chapter 2:), trailing colon and
    whitespace/case differences are presentation, not content."""
    value = _search_norm(value).strip()
    value = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", value)
    value = value.strip("*_`# ").rstrip(":").strip()
    value = re.sub(
        r"^(?:chapter|section|part)\s+\d+\s*[:.\-]?\s+",
        "", value, flags=re.IGNORECASE)
    value = re.sub(r"^\d+(?:\.\d+)*[.)]?\s+", "", value)
    return re.sub(r"\s+", " ", value).casefold()


def _heading_candidates(text: str) -> list:
    """(normalized, raw, is_title_level, line_index,
    is_marked_heading) per heading-like line,
    in document order: markdown ATX/setext headings and plain
    standalone lines (the shape extracted PDF/DOCX headings
    take). Fenced code never yields a heading."""
    lines = _strip_code(text).split("\n")
    candidates = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        atx = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", stripped)
        if atx:
            candidates.append((_heading_norm(atx.group(2)),
                               atx.group(2).strip(),
                               len(atx.group(1)) == 1, i, True))
            continue
        if i + 1 < len(lines) and re.fullmatch(
                r"=+|-+", lines[i + 1].strip() or " "):
            candidates.append((_heading_norm(stripped),
                               stripped,
                               lines[i + 1].strip().startswith("="),
                               i, True))
            continue
        # Plain standalone line: short, no sentence-final
        # punctuation. It is only ever matched against a
        # claimed section/title, never asserted on its own.
        if len(stripped) <= 200 and "|" not in stripped \
                and "\t" not in stripped and not re.search(
                r"[.!?;,]$", stripped):
            candidates.append((_heading_norm(stripped),
                               stripped.rstrip(":").strip(),
                               False, i, False))
    return candidates


def _document_tables(text: str) -> list:
    """[(data_rows, non_empty_data_rows)] per detected table:
    markdown pipe tables and tab-separated blocks."""
    lines = _strip_code(text).split("\n")
    tables = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        # Markdown pipe table: header, --- separator, data rows.
        if "|" in line and i + 1 < len(lines):
            sep = lines[i + 1].strip()
            cells = [c.strip() for c in sep.strip("|").split("|")]
            if cells and all(re.fullmatch(r":?-{1,}:?", c or "-")
                             for c in cells) \
                    and "-" in sep:
                rows = []
                j = i + 2
                while j < len(lines) and "|" in lines[j] \
                        and lines[j].strip():
                    rows.append([c.strip() for c in
                                 lines[j].strip().strip("|")
                                 .split("|")])
                    j += 1
                tables.append((len(rows), sum(
                    1 for row in rows if any(row))))
                i = j
                continue
        # Tab-separated block: >=2 lines of >=2 columns. The
        # first line is the header; the rest are data rows.
        if line.count("\t") >= 1:
            rows = []
            j = i
            while j < len(lines) and "\t" in lines[j] \
                    and lines[j].strip():
                rows.append([c.strip() for c in
                             lines[j].split("\t")])
                j += 1
            if len(rows) >= 2 and all(len(r) >= 2 for r in rows):
                data = rows[1:]
                tables.append((len(data), sum(
                    1 for row in data if any(row))))
                i = j
                continue
        i += 1
    return tables


def _completeness_failures(text: str, check: dict, label: str):
    """(evidence, failures) for the completeness fields present
    in check. No fields, no work."""
    if not any(check.get(f) is not None
               for f in _COMPLETENESS_FIELDS):
        return {}, []
    error = _completeness_error(check)
    if error:
        return {}, [f"{label} {error}"]
    evidence, failures = {}, []
    candidates = _heading_candidates(text)
    if check.get("sections"):
        # A heading with no body is a stub section, and a table
        # of contents listing the section names is not the
        # sections. Match headings in order such that every
        # matched section carries at least one visible word
        # before the next matched heading (or end of text);
        # body words exclude heading lines themselves, table
        # separators, and fenced code. The search backtracks
        # past TOC entries to the real headings when both
        # exist, and only reports empty/missing when no
        # assignment gives every section a body.
        lines = _strip_code(text).split("\n")
        want_set = {_heading_norm(sec)
                    for sec in check["sections"]}
        # Marked headings (ATX/setext) and lines naming a
        # claimed section are not body; a plain short line
        # (a lone URL in Sources, a one-line answer) is.
        heading_lines = {c[3] for c in candidates
                         if c[4] or c[0] in want_set}

        # Prefix sums so each body-word query is O(1) however
        # many heading candidates the search tries.
        prefix = [0]
        for idx, raw_line in enumerate(lines):
            line = raw_line.strip()
            if idx in heading_lines or not line or \
                    re.fullmatch(r"[|:\-\s]+", line) or \
                    re.fullmatch(r"=+|-+", line):
                prefix.append(prefix[-1])
            else:
                prefix.append(prefix[-1] + len(
                    re.findall(r"[^\W_]+", line)))

        def _body_words(start_line, end_line):
            return prefix[end_line] - prefix[start_line + 1]

        wants = [_heading_norm(sec)
                 for sec in check["sections"]]
        hits = [[k for k, c in enumerate(candidates)
                 if c[0] == want] for want in wants]
        chosen = [None] * len(wants)
        dead = set()

        def _assign(i, after):
            if i == len(wants):
                return True
            if (i, after) in dead:
                return False
            for k in hits[i]:
                if k <= after:
                    continue
                if i + 1 < len(wants):
                    nxt = next((j for j in hits[i + 1]
                                if j > k), None)
                    end = (candidates[nxt][3]
                           if nxt is not None
                           else len(lines))
                else:
                    end = len(lines)
                if _body_words(candidates[k][3], end) < 1:
                    continue
                chosen[i] = k
                if _assign(i + 1, k):
                    return True
                chosen[i] = None
            dead.add((i, after))
            return False

        if _assign(0, -1):
            evidence["sections_found"] = list(
                check["sections"])
            evidence["section_body_words"] = [
                _body_words(
                    candidates[chosen[i]][3],
                    candidates[chosen[i + 1]][3]
                    if i + 1 < len(chosen) else len(lines))
                for i in range(len(chosen))]
        else:
            # Diagnose greedily for the failure message:
            # missing/out-of-order vs present-but-empty.
            found, pos = [], -1
            for i, section in enumerate(check["sections"]):
                hit = next((k for k in hits[i] if k > pos),
                           None)
                if hit is None:
                    failures.append(
                        f"{label} section "
                        f"{_short_repr(section)} not found "
                        f"as a heading"
                        + (" in order after the previous "
                           "section" if found else "")
                        + " (headings seen: "
                        + ", ".join(_short_repr(c[1])
                                    for c in candidates[:8])
                        + ")")
                    continue
                nxt = next(
                    (j for j in range(hit + 1,
                                      len(candidates))
                     if candidates[j][0] in wants[i + 1:]),
                    None)
                end = (candidates[nxt][3]
                       if nxt is not None else len(lines))
                if _body_words(candidates[hit][3], end) < 1:
                    failures.append(
                        f"{label} section "
                        f"{_short_repr(section)} is empty "
                        f"(heading with no body text before "
                        f"the next section; a table-of-"
                        f"contents entry is not a section)")
                else:
                    found.append(section)
                pos = hit
            evidence["sections_found"] = found
    if check.get("title") is not None \
            or check.get("require_title") is True:
        # Title is the first title-level heading, else the
        # first heading-like line that is not a table/code.
        title_raw = next((c[1] for c in candidates if c[2]),
                         candidates[0][1] if candidates else "")
        evidence["title_found"] = title_raw[:200]
        if not title_raw or len(
                re.sub(r"\W", "", title_raw)) < 2:
            failures.append(
                f"{label} has no title (no heading or opening "
                f"line before the body)")
        elif check.get("title") is not None and \
                _heading_norm(title_raw) != \
                _heading_norm(check["title"]):
            failures.append(
                f"{label} title is {_short_repr(title_raw)}, "
                f"want {_short_repr(check['title'])}")
    if check.get("min_words") is not None:
        tokens = [t.casefold() for t in re.findall(
            r"[^\W_]+(?:['\u2019-][^\W_]+)*",
            _strip_code(text))]
        words = len(tokens)
        evidence["word_count"] = words
        evidence["unique_word_count"] = len(set(tokens))
        if words < check["min_words"]:
            failures.append(
                f"{label} has {words} word(s) outside code "
                f"blocks, want at least {check['min_words']} "
                f"(stub or truncated document)")
        elif check["min_words"] >= 50 and \
                evidence["unique_word_count"] < max(
                    5, check["min_words"] // 20):
            # Repeated-token padding reaches a word floor
            # without writing anything ("word word word...").
            # Real prose at this length carries far more
            # distinct words than one per twenty claimed.
            failures.append(
                f"{label} reaches {words} word(s) with only "
                f"{evidence['unique_word_count']} distinct "
                f"word(s); repeated-token padding is not a "
                f"{check['min_words']}-word document")
    if check.get("no_placeholders") is True:
        haystack = text
        if check.get("allow_placeholders_in_code") is True:
            haystack = _strip_code(text)
        # Forbidden-fold views: a homoglyph/invisible-split
        # TODO is still a TODO to every reader.
        views = _forbidden_norms(haystack)
        found = [name for name, pattern in _PLACEHOLDER_PATTERNS
                 if any(pattern.search(view) for view in views)]
        found += [name for name, pattern
                  in _PLACEHOLDER_LINE_PATTERNS
                  if pattern.search(haystack)]
        evidence["placeholders_found"] = found
        if found:
            failures.append(
                f"{label} still contains placeholder(s): "
                + ", ".join(found)
                + (" (placeholders in fenced/inline code are "
                   "exempt only with "
                   "allow_placeholders_in_code: true)"
                   if check.get("allow_placeholders_in_code")
                   is not True else
                   " (outside code blocks)"))
    if check.get("min_tables") is not None \
            or check.get("tables_non_empty") is True:
        tables = _document_tables(text)
        evidence["tables_found"] = len(tables)
        evidence["table_data_rows"] = [t[0] for t in tables]
        want = check.get("min_tables") or 1
        if len(tables) < want:
            failures.append(
                f"{label} has {len(tables)} table(s) "
                f"(markdown pipe or tab-separated), want at "
                f"least {want}")
        if check.get("tables_non_empty") is True:
            empty = [k + 1 for k, t in enumerate(tables)
                     if t[1] == 0]
            if empty:
                failures.append(
                    f"{label} table(s) "
                    + ", ".join(str(k) for k in empty)
                    + " have no data row with a non-empty "
                      "cell (header-only/empty table)")
    return evidence, failures


def _check_text(check, base_dir, bundle_dir, no_commands=False):
    evidence = {}
    key_before = None
    # Runner type defenses (claim layer rejects these shapes):
    # min_length: "5" crashed the comparison, -1/1.5/true
    # asserted ~nothing, regex: 123 was coerced to the pattern
    # "123", and regex: "" was falsy and silently dropped, so
    # a check asserting only an empty regex PASSed any text.
    min_length = check.get("min_length")
    if min_length is not None and (
            isinstance(min_length, bool)
            or not isinstance(min_length, int) or min_length < 0):
        return evidence, [f"text min_length must be an integer "
                          f">= 0, got {_short_repr(min_length)}"]
    if check.get("regex") is not None and (
            not isinstance(check["regex"], str)
            or not check["regex"]):
        return evidence, [f"text regex must be a non-empty "
                          f"string, got "
                          f"{_short_repr(check['regex'])}"]
    if check.get("path"):
        path = _resolve(check["path"], base_dir)
        evidence["path"] = path
        if not os.path.isfile(path):
            return evidence, [f"text file does not exist: {path}"]
        key_before = _stable_file_key(path)
        text = _read_text(path)
    else:
        text = str(check["text"])
    evidence["length"] = len(text)
    if check.get("min_length") is not None or len(text) < 1_000_000:
        # Counting a 16MB prefix nobody asserted on is waste;
        # min_length below computes it when it matters.
        evidence["content_length"] = _content_length(text)
    text_secrets = _labelled_values_in_text(text)
    # Scrub a window past the cut, then truncate: cutting first
    # left a secret prefix the whole-value scrub cannot match.
    # Canonical shaped mask over the excerpt window: labelled
    # secrets scrubbed, but a bare SSN/card/email in the text
    # rode into the receipt excerpt unmasked (the data check
    # already masked PII in its cells).
    evidence["excerpt"] = _mask_secret_shaped_text(
        _scrub_secret_values(
            text[:_TRUNC + 4096], text_secrets))[:_TRUNC]
    truncated = bool(check.get("path")) and os.path.getsize(path) \
        > _READ_CAP
    if truncated:
        evidence["truncated"] = True
    if check.get("path"):
        failures = _file_contains_failures(path, check, "text")
        format_failure = _text_file_format_failure(path)
        if format_failure:
            failures.append(format_failure)
    else:
        failures = _contains_failures(text, check, "text")
    if not _has_visible_content(text) \
            and check.get("min_length") != 0:
        # Empty / whitespace-only / invisible-only text is a
        # blank deliverable: not_contains over it is vacuous and
        # min_length over it is padding. min_length: 0 is the
        # explicit emptiness claim (as min_bytes: 0 is for file).
        # A file past the read cap whose prefix is blank could
        # still carry content later; only fail when the whole
        # file was read.
        if not truncated:
            failures.append(
                "text file has no visible content (empty, "
                "whitespace-only, or invisible characters only); "
                "a blank deliverable proves nothing (set "
                "min_length: 0 to claim emptiness)")
    if check.get("regex"):
        try:
            # Search-normalized haystack, like contains: a
            # composed pattern must match a decomposed file, and
            # an invisible character must not split the text a
            # pattern is looking for ("TODO" vs "T\u200bODO"
            # false-failed while contains found it).
            matched, matched_visible = _regex_search(
                _nfc(str(check["regex"])), _search_norm(text))
        except TimeoutError as exc:
            return evidence, [_scrub_secret_values(
                f, text_secrets) for f in failures + [str(exc)]]
        except re.error as exc:
            return evidence, [_scrub_secret_values(
                f, text_secrets)
                for f in failures + [f"invalid regex: {exc}"]]
        evidence["regex_matched"] = matched
        if matched and not matched_visible:
            failures.append(
                f"regex {_short_repr(str(check['regex']))} "
                f"matched only whitespace/invisible characters; "
                f"it proves nothing about the content")
        elif not matched:
            note = (f" (searched first {_READ_CAP // (1024*1024)}MB; "
                    f"file is larger)" if truncated else "")
            failures.append(f"text does not match regex "
                            f"{_short_repr(str(check['regex']))}{note}")
    if check.get("min_length") is not None:
        length = evidence.get("content_length")
        if length is None:
            length = _content_length(text)
            evidence["content_length"] = length
        if truncated and length < check["min_length"]:
            # Prefix shorter than the claim is not proof the
            # FILE is: count the whole stream before failing.
            length = _count_text_chars(path)
            evidence["content_length"] = length
            evidence["length"] = length
        if length < check["min_length"]:
            failures.append(
                f"text content length {length} < min "
                f"{check['min_length']} (grapheme-ish characters; "
                f"invisible/combining padding does not count)")
    if check.get("citations") is not None:
        if not check.get("path"):
            failures.append(
                "citations requires a text file path: URLs in "
                "inline claim text are supplied by the claim "
                "itself and prove no document cites them")
        elif truncated:
            failures.append(
                f"text file is larger than the "
                f"{_READ_CAP // (1024 * 1024)}MB read cap, so "
                f"citations past the prefix cannot be verified; "
                f"split the document")
        else:
            citation_evidence, citation_failures = \
                _citation_failures(text, check, base_dir,
                                   bundle_dir,
                                   no_commands=no_commands)
            if citation_evidence:
                evidence["citations"] = citation_evidence
            failures += citation_failures
    comp_evidence, comp_failures = _completeness_failures(
        text, check, "text")
    if comp_evidence or comp_failures:
        if truncated:
            # Completeness judged on a prefix is not proven:
            # a placeholder/section past the read cap would be
            # invisible. Fail rather than guess.
            comp_failures.append(
                "text file is larger than the read cap, so "
                "document completeness (sections/title/words/"
                "placeholders/tables) cannot be proven over "
                "the whole file")
        if "title_found" in comp_evidence:
            comp_evidence["title_found"] = \
                _mask_secret_shaped_text(_scrub_secret_values(
                    comp_evidence["title_found"],
                    text_secrets))[:200]
        evidence.update(comp_evidence)
        failures += comp_failures
    if key_before is not None and _stable_file_key(path) != key_before:
        # Contains streams the file, regex/min_length read the
        # prefix: a swap mid-check could pass each assertion on
        # a different version.
        failures.append(
            f"text file changed during the check: {path} "
            f"(assertions may describe different versions; "
            f"re-run)")
    return evidence, [_mask_secret_shaped_text(
                          _scrub_secret_values(f, text_secrets))
                      for f in failures]



# ---------------------------------------------------------------- diff ---

def _check_diff(check, base_dir, bundle_dir):
    """Prove two images match — or that they changed.

    {type: diff, before, after, max_mean_diff}  near-identical (default 2.0)
    {type: diff, before, after, min_mean_diff}  visibly changed
    Mean per-pixel difference 0-255 (max of luma and mean channel
    diff, alpha-aware) via visual.diff_images; the amplified diff
    image lands in the bundle as evidence. max_changed_fraction
    bounds the share of visibly changed pixels, which a mean
    bound alone cannot: a small region changing completely
    barely moves the mean. same_dimensions: false asserts the
    dimensions differ (it used to assert nothing).
    """
    from .visual import diff_images

    # Runner bound defenses (claim layer rejects these shapes):
    # a string bound crashed the trivial-bound comparison, a
    # NaN max paired with a positive min was silently ignored
    # (every NaN comparison is False, so any change PASSed),
    # and same_dimensions: "false" asserted nothing.
    for field_name, hi in (("max_mean_diff", 255),
                           ("min_mean_diff", 255),
                           ("max_changed_fraction", 1),
                           ("min_changed_fraction", 1)):
        value = check.get(field_name)
        if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 <= value <= hi):
            return {"before": check.get("before"),
                    "after": check.get("after")}, [
                f"diff {field_name} must be a finite number "
                f"0-{hi}, got {_short_repr(value)}"]
    if check.get("same_dimensions") is not None \
            and not isinstance(check["same_dimensions"], bool):
        return {"before": check.get("before"),
                "after": check.get("after")}, [
            f"diff same_dimensions must be true/false, got "
            f"{_short_repr(check['same_dimensions'])}"]
    before = _resolve(check["before"], base_dir)
    after = _resolve(check["after"], base_dir)
    # The 2.0 match bound is the default only for a match claim:
    # with a min bound present and no explicit max, applying it
    # made min_mean_diff > 2 unsatisfiable (mean had to be both
    # >= min and <= 2) -- a prove-a-change claim that could
    # never pass. An explicit max still bounds both sides.
    if check.get("max_mean_diff") is not None:
        max_diff = check["max_mean_diff"]
    elif check.get("min_mean_diff") is not None \
            or check.get("min_changed_fraction") is not None:
        max_diff = 255.0
    else:
        max_diff = 2.0
    evidence = {"path": after, "before": before, "after": after,
                "max_mean_diff": max_diff}
    failures = []
    for label, path in (("before", before), ("after", after)):
        if not os.path.isfile(path):
            failures.append(f"{label} image does not exist: {path}")
    if failures:
        return evidence, failures
    from .visual import MAX_IMAGE_BYTES
    for label, path in (("before", before), ("after", after)):
        evidence[f"{label}_bytes"] = os.path.getsize(path)
        if evidence[f"{label}_bytes"] > MAX_IMAGE_BYTES:
            # Same 64MiB proof cap as image/screenshot: either
            # side padded with a 65MiB tEXt chunk PASSed the
            # diff while carrying ancillary payload no verdict
            # judged. Fail before hashing/decoding either side.
            failures.append(
                f"{label} image is {evidence[f'{label}_bytes']} "
                f"bytes, over the "
                f"{MAX_IMAGE_BYTES // (1024 * 1024)}MiB image "
                f"limit; strip ancillary chunks "
                f"(tEXt/iTXt/EXIF/XMP) or shrink the image")
    if failures:
        return evidence, failures
    keys_before = (_stable_file_key(before),
                   _stable_file_key(after))
    evidence["before_sha256"] = _sha256(before)
    evidence["after_sha256"] = _sha256(after)
    if _same_file(before, after):
        return evidence, [f"diff before and after are the same file "
                          f"({before}); a diff against itself proves "
                          f"nothing"]
    for label, path in (("before", before), ("after", after)):
        dims = _image_dimensions(path)
        if dims:
            mismatch = _format_extension_mismatch(path, dims[2])
            if mismatch:
                failures.append(f"{label} {mismatch}")
            from .visual import trailing_data_bytes
            trailing = trailing_data_bytes(path, dims[2])
            if trailing:
                failures.append(
                    f"{label} image has {trailing} bytes of "
                    f"trailing data after the {dims[2]} logical "
                    f"end (appended script/archive/second image); "
                    f"the diff does not judge the whole file")
            from .visual import leading_data_bytes
            leading = leading_data_bytes(path, dims[2])
            if leading:
                failures.append(
                    f"{label} image has {leading} bytes of "
                    f"leading data before the {dims[2]} signature "
                    f"(prepended script/archive); the diff does "
                    f"not judge the whole file")
            if dims[2] == "svg" and _svg_active_content(path):
                failures.append(
                    f"{label} svg carries script, event handlers, "
                    f"or external references; the decoder renders "
                    f"none of that, so the diff is not what a "
                    f"browser shows")
            structure = _image_structure_failure(path, dims[2])
            if structure:
                failures.append(f"{label} {structure}")
    min_diff = check.get("min_mean_diff")
    min_changed = check.get("min_changed_fraction")
    # Trivial bounds (the claim layer rejects these shapes; the
    # runner defends too): a min of 0 asserts no change, and a
    # max of 255 / changed-fraction 1 bounds nothing. The two
    # trivial max bounds used to rescue each other --
    # {max_mean_diff: 255, max_changed_fraction: 1} passed any
    # pair of images in both layers. With a positive min bound
    # a 255 max is the documented prove-a-change form, and
    # same_dimensions alone is a real (if narrow) assertion.
    if min_diff is not None and not min_diff > 0:
        failures.append(
            "diff min_mean_diff 0 is trivial (identical images "
            "pass); set a positive bound or omit it")
    if min_changed is not None and not min_changed > 0:
        failures.append(
            "diff min_changed_fraction 0 is trivial (identical "
            "images pass); set a positive bound or omit it")
    max_changed = check.get("max_changed_fraction")
    has_real_bound = (
        (check.get("max_mean_diff") is not None and max_diff < 255)
        or (max_changed is not None and max_changed < 1)
        or (min_diff and min_diff > 0)
        or (min_changed and min_changed > 0))
    if not has_real_bound \
            and check.get("same_dimensions") is None \
            and (check.get("max_mean_diff") is not None
                 or max_changed is not None):
        failures.append(
            "diff bounds are trivial (max_mean_diff 255 / "
            "max_changed_fraction 1 pass any two images); set a "
            "real match bound, or min_mean_diff/"
            "min_changed_fraction to prove a change")
    out_diff = None
    if bundle_dir:
        os.makedirs(bundle_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(after))[0]
        # Two diff checks whose after-images share a stem
        # (a/shot.png, b/shot.png) used to write the same
        # diff-shot.png: the second overwrote the first check's
        # evidence while both receipts pointed at it. The input
        # paths hash into the name, so distinct pairs keep
        # distinct evidence and a re-run of the same pair
        # refreshes its own.
        pair = hashlib.sha256(
            (os.path.abspath(before) + "\0"
             + os.path.abspath(after)).encode()).hexdigest()[:8]
        out_diff = os.path.join(bundle_dir,
                                f"diff-{stem}-{pair}.png")
        while _same_file(out_diff, before) \
                or _same_file(out_diff, after):
            # The diff image must not overwrite its own inputs.
            stem2, ext = os.path.splitext(out_diff)
            out_diff = stem2 + "-evidence" + ext
        out_diff = _claim_evidence_path(out_diff)
    result = diff_images(before, after, out_diff=out_diff,
                         max_mean_diff=max_diff)
    for key in ("mean_diff", "max_diff", "identical", "dimensions_a",
                "dimensions_b", "same_dimensions", "diff_image",
                "animated_a", "animated_b", "frames_compared",
                "changed_fraction", "blank_a", "blank_b",
                "sampled_dimensions", "color_profile_differs",
                "embedded_thumbnail_differs",
                "pixel_aspect_differs", "sample_aspect_ratio_a",
                "sample_aspect_ratio_b", "display_aspect_ratio_a",
                "display_aspect_ratio_b", "diff_image_sha256",
                "frames_total_a", "frames_total_b", "pages_a",
                "pages_b", "duration_a",
                "duration_b", "loop_a", "loop_b"):
        if key in result:
            evidence[key] = result[key]
    if "mean_diff" not in result:
        return evidence, failures + [
            result.get("error", "image diff failed")]
    if result.get("color_profile_differs"):
        # Same decoded pixels, different PNG colour chunks /
        # JPEG ICC profile: colour-managed viewers render the
        # pair differently, so a pixel diff of 0 is not proof
        # they look the same (and a change claim measured 0).
        failures.append(
            "colour profile/gamma metadata differs between "
            "before and after (PNG gAMA/cHRM/iCCP/sRGB/cICP, "
            "JPEG/WebP/TIFF/BMP ICC, or AVIF/HEIF colr); the "
            "decoder ignores it but colour-managed "
            "viewers do not, so the pixel diff does not prove "
            "the images look the same")
    if result.get("embedded_thumbnail_differs"):
        # Same main pixels, different embedded preview: file
        # managers show the EXIF/JFIF thumbnail, so the pair's
        # previews disagree while the pixel diff reads 0.
        failures.append(
            "embedded thumbnail differs between before and "
            "after (EXIF/JFIF preview); file managers show the "
            "thumbnail, not the main image, so the pixel diff "
            "does not prove the images look the same — strip "
            "or regenerate the embedded thumbnail")
    if result.get("pixel_aspect_differs"):
        # Same decoded pixels, different pixel aspect: one side
        # displays stretched (PNG pHYs/JFIF density/GIF aspect/
        # TIFF resolution/BMP ppm/AVIF pasp), so a pixel diff
        # of 0 is not proof they look the same.
        failures.append(
            "pixel aspect differs between before and after "
            "(non-square pixels: PNG pHYs, JFIF density, GIF "
            "aspect, TIFF resolution, BMP ppm, or AVIF pasp); "
            "the decoder ignores it but honouring viewers "
            "stretch one side, so the pixel diff does not "
            "prove the images look the same")
    mean = result["mean_diff"]
    if mean > max_diff:
        failures.append(f"images differ too much: mean diff {mean} "
                        f"> max_mean_diff {max_diff}")
    if min_diff is not None:
        evidence["min_mean_diff"] = min_diff
        if mean < min_diff:
            failures.append(f"images barely changed: mean diff {mean} "
                            f"< min_mean_diff {min_diff} "
                            f"(claimed change is not visible)")
    changed = result.get("changed_fraction", 0.0)
    for field_name, bound, wording in (
            ("max_changed_fraction", check.get("max_changed_fraction"),
             "more pixels changed than claimed"),
            ("min_changed_fraction", min_changed,
             "fewer pixels changed than claimed")):
        if bound is None:
            continue
        evidence[field_name] = bound
        if field_name.startswith("max") and changed > bound:
            failures.append(
                f"changed fraction {changed} > {field_name} "
                f"{bound} ({wording}; a small region changing "
                f"completely barely moves the mean diff)")
        if field_name.startswith("min") and changed < bound:
            failures.append(
                f"changed fraction {changed} < {field_name} "
                f"{bound} ({wording}; a global tint shift is not "
                f"a visible change)")
    if check.get("same_dimensions") is True \
            and not result.get("same_dimensions"):
        failures.append(f"dimensions differ: before "
                        f"{result.get('dimensions_a')} vs after "
                        f"{result.get('dimensions_b')}")
    if check.get("same_dimensions") is False \
            and result.get("same_dimensions"):
        failures.append(
            f"dimensions are the same "
            f"({result.get('dimensions_a')}) but claim says they "
            f"differ (same_dimensions: false)")
    if result.get("blank_a") and result.get("blank_b") \
            and not (min_diff and min_diff > 0) \
            and not (min_changed and min_changed > 0):
        # Two blank images match trivially and prove nothing
        # about content (the image check rejects blank evidence
        # outright). A change claim between two solid colours
        # still passes via its min bound.
        failures.append(
            "both images are blank/near-blank; their match "
            "proves nothing about content")
    if (_stable_file_key(before),
                _stable_file_key(after)) != keys_before:
        failures.append(
            "diff input changed during the check (hashes and "
            "diff may describe different versions; re-run)")
    return evidence, failures


# ------------------------------------------- consistent values (docs) ---
# Numbers-consistency: the same named value (price, total, count,
# version, date) must agree across the document and other files
# (README, site copy, report). Extends `document` rather than a
# 16th type: the primary path is one source, `files` are the rest.

_CONSISTENT_MAX_ENTRIES = 50
_CONSISTENT_MAX_FILES = 20
_CONSISTENT_SOURCE_CAP = 4 * 1024 * 1024

_EXTRACT_CHILD = r"""
import json, re, sys
data = sys.stdin.buffer.read()
head, _, rest = data.partition(b"\n")
n = int(head)
pattern = rest[:n].decode("utf-8", "surrogatepass")
text = rest[n:].decode("utf-8", "surrogatepass")
out = []
for m in re.finditer(pattern, text, re.M):
    # Explicit claim patterns carry exactly one group; the
    # built-in duplicate-format pattern captures the unit first
    # (for its backreference) and the value last.
    groups = [g for g in m.groups() if g is not None]
    value = groups[-1] if groups else None
    if value is not None:
        out.append(value[:500])
    if len(out) >= 100:
        break
print(json.dumps(out))
"""


def _consistent_values_error(check):
    """Shape error for document consistent_values, or None.
    Shared by claim validation and the runner (direct calls)."""
    entries = check.get("consistent_values")
    if entries is None:
        return None
    if not isinstance(entries, list) or not entries \
            or len(entries) > _CONSISTENT_MAX_ENTRIES:
        return (f"document consistent_values must be a non-empty "
                f"list of at most {_CONSISTENT_MAX_ENTRIES} entries")
    labels = set()
    for entry in entries:
        if not isinstance(entry, dict) or not entry:
            return ("document consistent_values entries must be "
                    "objects {label, files, pattern?, value?}")
        unknown = set(entry) - {"label", "files", "pattern", "value"}
        if unknown:
            return ("document consistent_values entry has unknown "
                    f"field(s): {', '.join(sorted(map(str, unknown)))}")
        label = entry.get("label")
        if not isinstance(label, str) or not label.strip() \
                or len(label) > 200:
            return ("document consistent_values label must be a "
                    "non-empty string (max 200 characters)")
        if label.strip().lower() in labels:
            return (f"document consistent_values repeats label "
                    f"{label.strip()!r}; one entry per value")
        labels.add(label.strip().lower())
        files = entry.get("files")
        if not isinstance(files, list) or not files \
                or len(files) > _CONSISTENT_MAX_FILES or any(
                    not isinstance(f, str) or not f.strip()
                    for f in files):
            return (f"document consistent_values {label.strip()!r} "
                    f"files must be a non-empty list of at most "
                    f"{_CONSISTENT_MAX_FILES} file paths (the "
                    f"document path itself is the first source)")
        if len(set(files)) != len(files):
            return (f"document consistent_values {label.strip()!r} "
                    f"files repeat a path")
        if isinstance(check.get("path"), str) \
                and check["path"] in files:
            return (f"document consistent_values {label.strip()!r} "
                    f"files repeat the document path; it is "
                    f"already the first source")
        pattern = entry.get("pattern")
        if pattern is not None:
            if not isinstance(pattern, str) or not pattern \
                    or len(pattern) > 1000:
                return (f"document consistent_values "
                        f"{label.strip()!r} pattern must be a "
                        f"non-empty regex string (max 1000 "
                        f"characters)")
            try:
                groups = re.compile(pattern).groups
            except re.error as exc:
                return (f"document consistent_values "
                        f"{label.strip()!r} pattern is invalid: "
                        f"{exc}")
            if groups != 1:
                return (f"document consistent_values "
                        f"{label.strip()!r} pattern must have "
                        f"exactly one capture group for the value, "
                        f"got {groups}")
        if "value" in entry:
            value = entry["value"]
            if isinstance(value, bool) or not isinstance(
                    value, (str, int, float)) or (
                    isinstance(value, str) and not value.strip()):
                return (f"document consistent_values "
                        f"{label.strip()!r} value must be a "
                        f"non-empty string or a number")
            if pattern is None and not _is_numeric_consistent(
                    value):
                return (f"document consistent_values "
                        f"{label.strip()!r} value "
                        f"{_short_repr(value)} is not numeric; "
                        f"supply a pattern to extract a "
                        f"date/version/text value")
    return None


def _is_numeric_consistent(raw) -> bool:
    text = str(raw).strip().strip("\"'`").strip()
    cleaned = re.sub(r"[$\u20ac\u00a3\u00a5]", "", text)
    cleaned = cleaned.replace(",", "").replace("_", "")
    cleaned = re.sub(r"(?<=\d)[ \u00a0\u2009](?=\d)", "", cleaned)
    cleaned = cleaned.strip().rstrip("%").strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1].strip()
    return bool(re.fullmatch(
        r"[+-]?(\d+(\.\d*)?|\.\d+)"
        r"([eE][+-]?\d+|[kKmMbB])?", cleaned))


def _normalize_consistent_value(raw):
    """Canonical form for comparison, or None when a claimed
    expected value is not numeric. Formatting variants agree:
    $1,000 / 1000 / 1 000 / 1000.00 / 50% / 50. Non-numeric
    captures (dates, versions) compare as cleaned text."""
    from decimal import Decimal, InvalidOperation
    text = str(raw).strip().strip("\"'`").strip()
    cleaned = re.sub(r"[$\u20ac\u00a3\u00a5]", "", text)
    cleaned = cleaned.replace(",", "").replace("_", "")
    cleaned = re.sub(r"(?<=\d)[ \u00a0\u2009](?=\d)", "", cleaned)
    cleaned = cleaned.strip().rstrip("%").strip()
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative = True  # accounting negative: (1,234)
        cleaned = cleaned[1:-1].strip()
    scale = 1
    suffix = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))([kKmMbB])",
        cleaned)
    if suffix:
        # Attached shorthand scales: 128.4k = 128400. A spaced
        # unit (128400 m) never reaches here as a suffix.
        scale = {"k": 10**3, "m": 10**6,
                 "b": 10**9}[suffix.group(2).lower()]
        cleaned = suffix.group(1)
    if re.fullmatch(
            r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?",
            cleaned):
        try:
            number = Decimal(cleaned) * scale
        except InvalidOperation:
            return None
        if negative:
            number = -number
        return format(number.normalize(), "f")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return None
    # Text capture (only reachable via an explicit pattern):
    # collapse whitespace, drop a version 'v' prefix and
    # trailing sentence punctuation, fold case.
    text = re.sub(r"\s+", " ", text).strip().rstrip(".,;")
    if re.fullmatch(r"[vV]\d+(\.\d+)+", text):
        text = text[1:]
    return text.lower() or None


def _unformatted_large_number(raw):
    """Formatted suggestion for a large display number written
    without grouping (139820 -> '139,820'), or None. Comma,
    space and underscore grouping all count as formatted, so
    consistent_values agreement stays formatting-insensitive;
    this only feeds a readability warning in evidence."""
    text = str(raw).strip().strip("\"'`").strip()
    text = re.sub(r"[$\u20ac\u00a3\u00a5]", "", text)
    text = text.strip().rstrip("%").strip()
    if any(sep in text for sep in (",", "_", " ", "\u00a0",
                                   "\u2009")):
        return None
    match = re.fullmatch(r"([+-]?)(\d+)(\.\d+)?", text)
    if not match or len(match.group(2)) < 4:
        return None
    digits = match.group(2)
    if int(digits) < 1000:
        return None
    grouped = f"{int(digits):,}"
    return match.group(1) + grouped + (match.group(3) or "")


_CONSISTENT_NUMBER = (
    r"[+-]?[0-9](?:[0-9,_ ]*[0-9])?(?:\.[0-9]+)?"
    r"(?:[eE][+-]?[0-9]+|[kKmMbB](?![A-Za-z]))?%?")


def _consistent_label_prefix(label: str) -> str:
    """Label + separator/connector + approx/currency prefix
    shared by the labelled and duplicate-repeat patterns.
    Prose forms count, not only ``Label: N``: ``Revenue was
    $128,400``, ``Diameter (km): 139,820``, ``Revenue --
    128,400`` (em dash), ``Revenue: approximately 128,400``.
    A label whose number hides behind other words still
    extracts nothing and FAILs as missing, never guesses."""
    return (
        r"(?i)[\"']?(?<![A-Za-z0-9])" + label +
        r"(?![A-Za-z0-9])[\"']?[\s*_]*"
        r"(?:\([^)]{1,30}\))?[\s*_]*"
        r"(?:[:=]\s*"
        r"|\s+(?:was|is|are|were|reached|totalled|totaled|"
        r"equals?|stood at|came to|grew to|rose to|fell to|"
        r"dropped to|climbed to|amounted to)\s+"
        r"|\s*[\u2014\u2013]\s*|\s+-\s+|\s+)"
        r"[\s*_]*"
        r"(?:(?:approximately|about|around|roughly|nearly|"
        r"approx\.?|~|\u2248)\s*)?"
        r"[$\u20ac\u00a3\u00a5]?\s*"
        r"(?:(?:~|\u2248)\s*)?")


def _consistent_pattern(entry):
    if entry.get("pattern"):
        return entry["pattern"]
    label = re.escape(entry["label"].strip())
    return (
        _consistent_label_prefix(label) +
        r"(\(" + _CONSISTENT_NUMBER + r"\)|"
        + _CONSISTENT_NUMBER + r")"
        r"(?![0-9])")


def _consistent_patterns(entry):
    """Default extraction patterns for one entry.

    The labelled form alone missed hand-typed tables: a report
    could pin ``Diameter: 139820`` in prose while its table row
    ``| Jupiter diameter | 139821 |`` drifted unjudged, and a
    duplicate-format parenthetical ``139820 km (139,821 km)``
    hid the second, different figure behind the first. Default
    extraction therefore also reads (a) a markdown/TSV table row
    whose first cell is the label and whose next cell starts
    with the number, (b) a table row where the label is a later
    cell (``| Jupiter | Diameter | 139821 |``), and (c) a
    parenthetical repeat after a labelled value, same-unit or
    a bare grouped/large figure (``128400 (128,401)``; a year
    or percent parenthetical is not a restatement). Explicit
    claim patterns are used exactly as written, alone.
    """
    if entry.get("pattern"):
        return [entry["pattern"]]
    label = re.escape(entry["label"].strip())
    number = _CONSISTENT_NUMBER
    table = (
        r"(?im)^[ \t]*\|?[ \t]*[*_]*" + label +
        r"[*_]*[ \t]*(?:\||\t)[ \t]*[*_]*"
        r"[$\u20ac\u00a3\u00a5]?[ \t]*"
        r"(\(" + number + r"\)|" + number + r")"
        r"(?![0-9])")
    table_cell = (
        r"(?im)^[^\n]*\|[ \t]*[*_]*" + label +
        r"[*_]*[ \t]*\|[ \t]*[*_]*"
        r"[$\u20ac\u00a3\u00a5]?[ \t]*"
        r"(\(" + number + r"\)|" + number + r")"
        r"(?![0-9])")
    prefix = _consistent_label_prefix(label)
    duplicate = (
        prefix + number + r"[ \t]*([A-Za-z%]{1,12})[ \t]*"
        r"\([ \t]*[$\u20ac\u00a3\u00a5]?[ \t]*"
        r"(" + number + r")[ \t]*\1(?![A-Za-z0-9])")
    duplicate_bare = (
        prefix + number + r"[ \t]*"
        r"\([ \t]*[$\u20ac\u00a3\u00a5]?[ \t]*"
        r"([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?"
        r"|[0-9]{5,}(?:\.[0-9]+)?)"
        r"[ \t]*\)(?![0-9%])")
    return [_consistent_pattern(entry), table, table_cell,
            duplicate, duplicate_bare]


def _extract_consistent(pattern, text):
    """All capture-group values, in a timeout child (a claim
    pattern must not hang the verifier). Raises TimeoutError
    or re.error."""
    if len(pattern) > _REGEX_MAX_PATTERN:
        raise re.error("pattern over the length limit")
    re.compile(pattern)
    pattern_bytes = pattern.encode("utf-8", "surrogatepass")
    payload = (str(len(pattern_bytes)).encode("ascii") + b"\n"
               + pattern_bytes
               + text.encode("utf-8", "surrogatepass"))
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _EXTRACT_CHILD],
            input=payload, capture_output=True,
            timeout=_REGEX_TIMEOUT, env=safe_env())
    except subprocess.TimeoutExpired:
        raise TimeoutError(
            f"consistent_values pattern {_short_repr(pattern)} "
            f"did not finish within {_REGEX_TIMEOUT}s "
            f"(catastrophic backtracking?)")
    if proc.returncode != 0:
        raise re.error(proc.stderr.decode("utf-8", "replace")
                       .strip()[-200:] or "extract child failed")
    return json.loads(proc.stdout.decode("utf-8", "replace"))


def _consistent_source_text(path):
    """Text of one consistency source: document extraction for
    PDF/DOCX/XLSX/MD/TXT, capped plain-text read otherwise
    (README/site/report sources are often .html/.json/.csv).
    Returns (text, error)."""
    from .document import SUPPORTED, DocumentError, extract_document
    if not os.path.isfile(path):
        return None, "does not exist"
    if os.path.splitext(path)[1].lower() in SUPPORTED:
        try:
            return extract_document(path)["text"], None
        except DocumentError as exc:
            return None, str(exc)
    try:
        if os.path.getsize(path) > _CONSISTENT_SOURCE_CAP:
            return None, (f"is over the "
                          f"{_CONSISTENT_SOURCE_CAP // (1024 * 1024)}"
                          f"MiB consistency-source cap")
        with open(path, "rb") as handle:
            raw = handle.read(_CONSISTENT_SOURCE_CAP + 1)
    except OSError as exc:
        return None, f"cannot be read: {exc}"
    if b"\x00" in raw:
        return None, "is binary, not a text source"
    return raw.decode("utf-8", "replace"), None


def _consistent_values_failures(check, base_dir, primary_text):
    """(evidence list, failures) for consistent_values."""
    error = _consistent_values_error(check)
    if error:
        return [], [error]
    evidence = []
    failures = []
    text_cache = {}
    for entry in check.get("consistent_values") or []:
        label = entry["label"].strip()
        patterns = _consistent_patterns(entry)
        sources = [(str(check["path"]), primary_text)]
        for claimed in entry["files"]:
            resolved = _resolve(claimed, base_dir)
            if resolved == _resolve(str(check["path"]), base_dir):
                continue  # same file spelled differently
            if resolved not in text_cache:
                text_cache[resolved] = _consistent_source_text(
                    resolved)
            text, problem = text_cache[resolved]
            if problem:
                failures.append(
                    f"consistent value {label!r}: source "
                    f"{claimed} {problem}")
                sources.append((claimed, None))
            else:
                sources.append((claimed, text))
        values = {}
        normalized = {}
        formatting_warnings = []
        for claimed, text in sources:
            if text is None:
                continue
            try:
                found = []
                for pattern in patterns:
                    found.extend(_extract_consistent(
                        pattern, _nfc(text)))
            except (TimeoutError, re.error) as exc:
                failures.append(
                    f"consistent value {label!r}: {exc}")
                continue
            if not found:
                failures.append(
                    f"consistent value {label!r} not found in "
                    f"{claimed} (no "
                    + ("pattern match" if entry.get("pattern")
                       else "labelled number")
                    + "); a missing value cannot agree")
                continue
            for shown in found:
                suggestion = _unformatted_large_number(shown)
                if suggestion:
                    warning = (
                        f"{claimed} shows {label!r} as "
                        f"{shown.strip()!r} without thousands "
                        f"grouping; display it as "
                        f"{suggestion!r} in UI/report text "
                        "(the value still agrees)")
                    if warning not in formatting_warnings:
                        formatting_warnings.append(warning)
            norms = {_normalize_consistent_value(v) for v in found}
            values[claimed] = _mask_secret_shaped_text(
                found[0].strip())[:200]
            if len(norms) > 1:
                failures.append(
                    f"consistent value {label!r} is ambiguous in "
                    f"{claimed}: it states "
                    + ", ".join(sorted(
                        _mask_secret_shaped_text(v.strip())[:80]
                        for v in found[:5]))
                    + "; one file, one value")
                continue
            normalized[claimed] = norms.pop()
        record = {"label": label, "values": values,
                  "sources": len(sources)}
        if formatting_warnings:
            record["formatting_warnings"] = formatting_warnings
        distinct = set(normalized.values())
        if len(distinct) == 1:
            record["normalized"] = next(iter(distinct))
        elif distinct:
            record["normalized"] = normalized
        if "value" in entry:
            record["expected"] = _normalize_consistent_value(
                entry["value"])
        evidence.append(record)
        if len(distinct) > 1:
            failures.append(
                f"consistent value {label!r} differs across "
                f"files: " + ", ".join(
                    f"{claimed}={values[claimed]}"
                    for claimed in values
                    if claimed in normalized))
        elif distinct and "value" in entry:
            expected = record["expected"]
            if distinct != {expected}:
                failures.append(
                    f"consistent value {label!r} is "
                    + ", ".join(
                        f"{claimed}={values[claimed]}"
                        for claimed in values
                        if claimed in normalized)
                    + f", want {entry['value']!r} everywhere")
    return evidence, failures


# ---------------------------------------------- table-data consistency --
# A report table can drift from its dataset cell by cell while the
# headline numbers still agree (Venus period 224.7 in the table vs
# 225 in the data). table_data binds every numeric cell of the
# matching markdown table(s) to the data file row/column it claims
# to show, within an explicit rounding tolerance stated in the
# claim. Exact (tolerance 0) unless the claim says otherwise.

_TABLE_DATA_MAX_ENTRIES = 20
_TABLE_DATA_MAX_COLUMNS = 100
_TABLE_DATA_SHOWN = 20
_TABLE_UNIT_TOKENS = {"km", "m", "cm", "mm", "kg", "g", "day",
                      "days", "second", "seconds", "s", "percent",
                      "usd", "eur", "gbp", "count", "units", "unit"}


def _table_data_error(check):
    """Shape error for document table_data, or None. Shared by
    claim validation and the runner (direct calls)."""
    entries = check.get("table_data")
    if entries is None:
        return None
    if not isinstance(entries, list) or not entries \
            or len(entries) > _TABLE_DATA_MAX_ENTRIES:
        return (f"document table_data must be a non-empty list "
                f"of at most {_TABLE_DATA_MAX_ENTRIES} entries")
    for entry in entries:
        if not isinstance(entry, dict) or not entry:
            return ("document table_data entries must be objects "
                    "{data, key_column?, table_key?, columns?, "
                    "ignore_columns?, tolerance?, "
                    "relative_tolerance?, decimals?, "
                    "allow_subset?, format?}")
        unknown = set(entry) - {
            "data", "key_column", "table_key", "columns",
            "ignore_columns", "tolerance", "relative_tolerance",
            "decimals", "allow_subset", "format"}
        if unknown:
            return ("document table_data entry has unknown "
                    f"field(s): {', '.join(sorted(map(str, unknown)))}")
        data = entry.get("data")
        if not isinstance(data, str) or not data.strip() \
                or len(data) > 1000:
            return ("document table_data data must be a non-empty "
                    "data file path (csv/json/jsonl)")
        for field_name in ("key_column", "table_key"):
            value = entry.get(field_name)
            if value is not None and (
                    not isinstance(value, str)
                    or not value.strip() or len(value) > 200):
                return (f"document table_data {field_name} must "
                        f"be a non-empty column name")
        columns = entry.get("columns")
        if columns is not None:
            if not isinstance(columns, dict) or not columns \
                    or len(columns) > _TABLE_DATA_MAX_COLUMNS \
                    or any(not isinstance(k, str) or not k.strip()
                           or len(k) > 200
                           or not isinstance(v, str)
                           or not v.strip() or len(v) > 200
                           for k, v in columns.items()):
                return ("document table_data columns must be a "
                        "non-empty object mapping table headers "
                        "to data column names (max "
                        f"{_TABLE_DATA_MAX_COLUMNS})")
            if len(set(columns.values())) != len(columns):
                return ("document table_data columns map two "
                        "table headers to one data column; one "
                        "column, one showing")
        ignore = entry.get("ignore_columns")
        if ignore is not None:
            if not isinstance(ignore, list) or not ignore \
                    or len(ignore) > _TABLE_DATA_MAX_COLUMNS \
                    or any(not isinstance(v, str)
                           or not v.strip() or len(v) > 200
                           for v in ignore):
                return ("document table_data ignore_columns "
                        "must be a non-empty list of table "
                        "headers")
            if columns and set(ignore) & set(columns):
                return ("document table_data ignore_columns "
                        "also maps a column in columns; pick one")
        tolerance = entry.get("tolerance")
        if tolerance is not None and (
                isinstance(tolerance, bool)
                or not isinstance(tolerance, (int, float))
                or not math.isfinite(tolerance)
                or tolerance < 0 or tolerance > 1e12):
            return ("document table_data tolerance must be a "
                    "finite number 0-1e12 (absolute rounding "
                    "allowance per cell)")
        relative = entry.get("relative_tolerance")
        if relative is not None and (
                isinstance(relative, bool)
                or not isinstance(relative, (int, float))
                or not math.isfinite(relative)
                or relative < 0 or relative > 1):
            return ("document table_data relative_tolerance "
                    "must be a finite number 0-1")
        decimals = entry.get("decimals")
        if decimals is not None and (
                isinstance(decimals, bool)
                or not isinstance(decimals, int)
                or decimals < 0 or decimals > 12):
            return ("document table_data decimals must be an "
                    "integer 0-12 (table values rounded to "
                    "this many decimal places)")
        if decimals is not None and tolerance is not None:
            return ("document table_data states both decimals "
                    "and tolerance; state the rounding once")
        if entry.get("allow_subset") is not None \
                and entry["allow_subset"] is not True:
            return ("document table_data allow_subset must be "
                    "true when given (false asserts nothing; "
                    "drop it)")
        fmt = entry.get("format")
        if fmt is not None and not (
                isinstance(fmt, str) and fmt.strip().lower()
                in ("csv", "json", "jsonl", "ndjson")):
            return ("document table_data format must be csv, "
                    "json, or jsonl")
    return None


def _table_header_norm(value) -> str:
    """Header comparison form: markdown decoration, parenthetical
    units, case and punctuation are presentation. A trailing unit
    token (days/km/...) is dropped so 'Orbital period (days)'
    matches orbital_period_days."""
    text = str(value)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\([^)]*\)", " ", text)
    text = text.strip(" *_`#")
    text = re.sub(r"[^0-9A-Za-z]+", " ", text).casefold()
    tokens = text.split()
    while tokens and tokens[-1] in _TABLE_UNIT_TOKENS \
            and len(tokens) > 1:
        tokens.pop()
    return " ".join(tokens)


def _table_cell_text(value) -> str:
    text = str(value).strip()
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return text.strip(" *_`").strip()


def _table_cell_number(value):
    """Decimal for a numeric table/data cell, or None. Currency,
    thousands separators, percent and a trailing unit word are
    presentation; anything else must be the whole cell, so a
    prose cell containing a number is not a numeric cell."""
    from decimal import Decimal, InvalidOperation
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return Decimal(str(value))
    text = _table_cell_text(value)
    # Approximation and footnote markers are presentation:
    # "~139,820", "139,820 [1]", "139,820\u00b9" still state
    # the figure (the claim's tolerance judges closeness).
    text = re.sub(r"^(?:~|\u2248|approx\.?|about)\s*", "",
                  text, flags=re.IGNORECASE)
    text = re.sub(
        r"\s*(?:\[[0-9]+\]|[\u00b9\u00b2\u00b3"
        r"\u2070-\u2079]+|[*\u2020\u2021])\s*$", "", text)
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    text = re.sub(r"^[$\u20ac\u00a3\u00a5]\s*", "", text)
    text = text.rstrip("%").strip()
    text = re.sub(r"\s*[A-Za-z][A-Za-z/ ]*$", "", text).strip() \
        if re.search(r"\d\s*[A-Za-z]", text) else text
    cleaned = text.replace(",", "").replace("_", "")
    cleaned = re.sub(r"(?<=\d)[ \u00a0\u2009](?=\d)", "", cleaned)
    if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)"
                        r"([eE][+-]?\d+)?", cleaned):
        return None
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return None
    return -number if negative else number


def _markdown_tables(text: str) -> list:
    """[{headers, rows}] for tables outside code: markdown pipe
    tables and tab-separated blocks. The TSV shape is what
    extracted DOCX/PDF tables carry, so table_data can bind a
    report table in those formats, not only markdown."""
    lines = _strip_code(text).split("\n")
    tables = []
    i = 0
    while i + 1 < len(lines):
        # Tab-separated block: header + >=1 data row, >=2
        # columns, no pipe-table syntax on the header line.
        if "\t" in lines[i] and "|" not in lines[i]:
            block = []
            j = i
            while j < len(lines) and "\t" in lines[j] \
                    and lines[j].strip():
                block.append([c.strip() for c in
                              lines[j].split("\t")])
                j += 1
            if len(block) >= 2 and all(
                    len(r) >= 2 for r in block):
                headers = block[0]
                rows = []
                for row in block[1:]:
                    row = row + [""] * (len(headers)
                                        - len(row))
                    rows.append(row[:len(headers)])
                tables.append({"headers": headers,
                               "rows": rows})
                i = j
                continue
        line = lines[i].strip()
        sep = lines[i + 1].strip()
        if "|" in line and "|" in sep:
            sep_cells = [c.strip() for c in
                         sep.strip("|").split("|")]
            if sep_cells and "-" in sep and all(
                    re.fullmatch(r":?-{1,}:?", c or "-")
                    for c in sep_cells):
                def cells(raw):
                    raw = raw.strip().replace("\\|", "\x00")
                    if raw.startswith("|"):
                        raw = raw[1:]
                    if raw.endswith("|"):
                        raw = raw[:-1]
                    return [c.strip().replace("\x00", "|")
                            for c in raw.split("|")]
                headers = cells(line)
                rows = []
                j = i + 2
                while j < len(lines) and "|" in lines[j] \
                        and lines[j].strip():
                    row = cells(lines[j])
                    row += [""] * (len(headers) - len(row))
                    rows.append(row[:len(headers)])
                    j += 1
                tables.append({"headers": headers, "rows": rows})
                i = j
                continue
        i += 1
    return tables


def _table_data_failures(check, base_dir, primary_text):
    """(evidence list, failures) for table_data."""
    from decimal import Decimal
    error = _table_data_error(check)
    if error:
        return [], [error]
    evidence, failures = [], []
    tables = _markdown_tables(_nfc(primary_text))
    for entry in check.get("table_data") or []:
        claimed = entry["data"]
        resolved = _resolve(claimed, base_dir)
        record = {"data": claimed}
        evidence.append(record)
        if not os.path.isfile(resolved):
            failures.append(
                f"table_data data file does not exist: {claimed}")
            continue
        if os.path.getsize(resolved) > _READ_CAP:
            failures.append(
                f"table_data data file {claimed} is over the "
                f"{_READ_CAP // (1024 * 1024)}MiB read cap")
            continue
        fmt = _data_format(
            {"format": entry.get("format")}, resolved)
        if fmt not in ("csv", "json", "jsonl"):
            failures.append(
                f"table_data data file {claimed} must be csv, "
                f"json, or jsonl (set format if the extension "
                f"does not say so)")
            continue
        try:
            text = _read_text(resolved, strict=True)
        except (OSError, UnicodeDecodeError) as exc:
            failures.append(
                f"table_data data file {claimed} cannot be "
                f"read: {exc}")
            continue
        rows, data_columns, parse_failures = _parse_data_rows(
            fmt, text)
        if parse_failures:
            failures += [f"table_data {claimed}: {f}"
                         for f in parse_failures[:5]]
            continue
        if not rows or not data_columns:
            failures.append(
                f"table_data data file {claimed} has no data "
                f"rows; an empty dataset proves no table")
            continue
        # Key column: claimed name (exact, else unique normalized
        # match), else the first data column.
        key_column = entry.get("key_column")
        if key_column is not None and key_column not in data_columns:
            matches = [c for c in data_columns
                       if _table_header_norm(c)
                       == _table_header_norm(key_column)]
            if len(matches) == 1:
                key_column = matches[0]
            else:
                failures.append(
                    f"table_data key_column {key_column!r} is "
                    f"not a column of {claimed} (columns: "
                    + ", ".join(data_columns[:12]) + ")")
                continue
        if key_column is None:
            key_column = data_columns[0]
        record["key_column"] = key_column
        data_by_key = {}
        bad_data = False
        for row in rows:
            key = _table_cell_text(row.get(key_column, ""))
            norm = key.casefold()
            if not key:
                failures.append(
                    f"table_data {claimed} has a row with an "
                    f"empty {key_column!r} key")
                bad_data = True
            elif norm in data_by_key:
                failures.append(
                    f"table_data {claimed} repeats key "
                    f"{_short_repr(key)}; one row per key")
                bad_data = True
            else:
                data_by_key[norm] = row
        if bad_data:
            continue
        # Explicit column mapping, normalized-header keyed.
        explicit = {}
        for header, column in (entry.get("columns")
                               or {}).items():
            if column not in data_columns:
                matches = [c for c in data_columns
                           if _table_header_norm(c)
                           == _table_header_norm(column)]
                if len(matches) == 1:
                    column = matches[0]
                else:
                    failures.append(
                        f"table_data columns maps {header!r} to "
                        f"{column!r}, not a column of {claimed} "
                        f"(columns: "
                        + ", ".join(data_columns[:12]) + ")")
                    bad_data = True
                    continue
            explicit[_table_header_norm(header)] = (
                header, column)
        if bad_data:
            continue
        ignore = {_table_header_norm(h) for h in
                  entry.get("ignore_columns") or []}
        tolerance = Decimal(str(entry.get("tolerance", 0)))
        if entry.get("decimals") is not None:
            tolerance = Decimal(1).scaleb(
                -entry["decimals"]) / 2
            record["decimals"] = entry["decimals"]
        relative = Decimal(str(entry.get("relative_tolerance", 0)))
        record["tolerance"] = float(tolerance)
        if relative:
            record["relative_tolerance"] = float(relative)
        # Auto-match data columns by normalized header; ambiguous
        # normalized names need an explicit columns mapping.
        auto = {}
        ambiguous = set()
        for column in data_columns:
            if column == key_column:
                continue
            norm = _table_header_norm(column)
            if norm in auto:
                ambiguous.add(norm)
            auto[norm] = column
        for norm in ambiguous:
            auto.pop(norm, None)
        table_key_norm = _table_header_norm(
            entry.get("table_key") or key_column)
        candidates = []
        for table in tables:
            headers = table["headers"]
            key_idx = next(
                (i for i, h in enumerate(headers)
                 if _table_header_norm(h) == table_key_norm),
                None)
            if entry.get("table_key") is None and key_idx is None \
                    and headers:
                # Report tables often head the key column
                # differently ("Planet" vs data "name"): the
                # first column is the key when its values are
                # data keys.
                hits = sum(
                    1 for row in table["rows"]
                    if _table_cell_text(row[0]).casefold()
                    in data_by_key)
                if table["rows"] and hits \
                        and hits * 2 >= len(table["rows"]):
                    key_idx = 0
            if key_idx is None:
                continue
            mapping = {}
            for i, header in enumerate(headers):
                if i == key_idx:
                    continue
                norm = _table_header_norm(header)
                if norm in explicit:
                    mapping[i] = explicit[norm][1]
                elif norm in auto:
                    mapping[i] = auto[norm]
            if mapping:
                candidates.append((table, key_idx, mapping))
        if not candidates:
            seen = [" | ".join(t["headers"]) for t in tables[:4]]
            failures.append(
                f"table_data found no table matching "
                f"{claimed} (key {key_column!r}"
                + (f", table_key {entry['table_key']!r}"
                   if entry.get("table_key") else "")
                + "); tables seen: "
                + ("; ".join(seen) if seen else "none"))
            continue
        if explicit:
            shown = {h for _t, _k, m in candidates
                     for i, h in enumerate(_t["headers"])
                     if i in m}
            missing = [header for header, _c in explicit.values()
                       if header not in shown]
            if missing:
                failures.append(
                    "table_data mapped table header(s) not in "
                    "the matching table: "
                    + ", ".join(repr(h) for h in missing))
        record["tables"] = len(candidates)
        record["columns"] = {}
        mismatches = []
        mismatch_total = 0
        cells_checked = 0
        rows_checked = set()
        for table, key_idx, mapping in candidates:
            headers = table["headers"]
            for i, column in mapping.items():
                record["columns"][headers[i]] = column
            # A numeric column with no data match is exactly
            # where drift hides: fail unless explicitly ignored.
            for i, header in enumerate(headers):
                if i == key_idx or i in mapping \
                        or _table_header_norm(header) in ignore:
                    continue
                if any(_table_cell_number(row[i]) is not None
                       for row in table["rows"]):
                    failures.append(
                        f"table_data table column {header!r} is "
                        f"numeric but matches no column of "
                        f"{claimed}; map it in columns or list "
                        f"it in ignore_columns")
            seen_keys = set()
            for row in table["rows"]:
                key = _table_cell_text(row[key_idx])
                norm = key.casefold()
                if not key:
                    failures.append(
                        "table_data table row has an empty "
                        f"{headers[key_idx]!r} key")
                    continue
                if norm in seen_keys:
                    failures.append(
                        f"table_data table repeats row "
                        f"{_short_repr(key)}; one row per key")
                    continue
                seen_keys.add(norm)
                data_row = data_by_key.get(norm)
                if data_row is None:
                    failures.append(
                        f"table_data table row "
                        f"{_short_repr(key)} is not in "
                        f"{claimed} ({key_column!r} keys: "
                        + ", ".join(
                            _table_cell_text(r.get(key_column, ""))
                            for r in rows[:8]) + ")")
                    continue
                rows_checked.add(norm)
                for i, column in mapping.items():
                    table_value = _table_cell_number(row[i])
                    data_value = _table_cell_number(
                        data_row.get(column))
                    if table_value is None or data_value is None:
                        failures.append(
                            f"table_data row {key!r} column "
                            f"{headers[i]!r}: table shows "
                            f"{_short_repr(row[i])}, {claimed} "
                            f"{column!r} is "
                            f"{_short_repr(data_row.get(column))}; "
                            f"both must be numeric")
                        continue
                    cells_checked += 1
                    difference = abs(table_value - data_value)
                    allowed = tolerance + relative * abs(data_value)
                    if difference > allowed:
                        mismatch_total += 1
                        if len(mismatches) < _TABLE_DATA_SHOWN:
                            mismatches.append({
                                "row": _mask_secret_shaped_text(
                                    key)[:100],
                                "column": headers[i],
                                "data_column": column,
                                "table_value": str(table_value),
                                "data_value": str(data_value),
                                "difference": str(difference),
                            })
                        failures.append(
                            f"table_data row {key!r} column "
                            f"{headers[i]!r}: table shows "
                            f"{table_value}, {claimed} "
                            f"{column!r} is {data_value} "
                            f"(difference {difference} > "
                            f"tolerance {allowed})")
        record["rows_checked"] = len(rows_checked)
        record["cells_checked"] = cells_checked
        if mismatches:
            record["mismatches"] = mismatches
        if mismatch_total > len(mismatches):
            record["mismatches_total"] = mismatch_total
        if not entry.get("allow_subset"):
            missing_rows = [r for norm, r in data_by_key.items()
                            if norm not in rows_checked]
            if missing_rows:
                failures.append(
                    f"table_data table omits "
                    f"{len(missing_rows)} row(s) of {claimed}: "
                    + ", ".join(
                        _short_repr(_table_cell_text(
                            r.get(key_column, "")))
                        for r in missing_rows[:8])
                    + " (allow_subset: true if the table is "
                      "deliberately partial)")
        if cells_checked == 0:
            failures.append(
                f"table_data checked no numeric cells against "
                f"{claimed}; the matching table asserts nothing")
    # Cap formatted mismatch failures like parse failures: a
    # wholly drifted table must not flood the receipt.
    if len(failures) > _TABLE_DATA_SHOWN + 5:
        kept = failures[:_TABLE_DATA_SHOWN + 5]
        kept.append(
            f"... and {len(failures) - len(kept)} more "
            f"table_data failure(s)")
        failures = kept
    return evidence, failures


# ------------------------------------------------------------ document ---

def _check_document(check, base_dir, bundle_dir,
                    no_commands=False):
    """Document proof: PDF/DOCX/XLSX/MD/TXT actually contains the claim.

    {type: document, path, min_pages?, contains,
    consistent_values?}
    Text is extracted (pdftotext or minimal PDF parser; zip+XML for
    Office formats) and contains/not_contains/regex/min_length run on
    the extracted text, never on raw bytes. Page bounds only pass when
    a real page count is known; unknown pages FAIL rather than guess.
    """
    from .document import DocumentError, extract_document

    path = _resolve(check["path"], base_dir)
    evidence = {"path": path, "exists": os.path.isfile(path)}
    if not evidence["exists"]:
        return evidence, [f"document does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    evidence["sha256"] = _sha256(path)
    try:
        doc = extract_document(path)
    except DocumentError as exc:
        return evidence, [str(exc)]
    text = doc.pop("text")
    doc_secrets = _labelled_values_in_text(text)
    evidence.update(_scrub_obj_secret_values(doc, doc_secrets))
    evidence["text_length"] = len(text)
    evidence["excerpt"] = _mask_secret_shaped_text(
        _scrub_secret_values(
            text[:_TRUNC + 4096], doc_secrets))[:_TRUNC]
    failures = []
    pages = doc.get("pages")
    if not _has_visible_content(text) \
            and not (doc["format"] == "pdf" and pages):
        # An empty deliverable proves nothing: a blank .md, a DOCX
        # with no run text, a sheet with no cell values. A scanned
        # PDF is the exception — real pages, no text layer — so it
        # can still prove page bounds while `contains` fails
        # honestly. A DOCX page count is only app.xml metadata: a
        # blank DOCX claiming Pages=5 in metadata proved min_pages
        # and not_contains with no content at all.
        failures.append(
            f"document contains no extractable text "
            f"({doc['format']}, {evidence['bytes']} bytes); an empty "
            f"document cannot prove a deliverable")
    if not _has_visible_content(text) \
            and check.get("not_contains") is not None:
        # Absence from an empty text layer is not absence from the
        # document: a scanned PDF's pages may carry the forbidden
        # text as an image. not_contains needs text to search.
        failures.append(
            "document has no extractable text, so not_contains "
            "cannot be proven (the forbidden text could be in "
            "scanned/image content)")
    for field_name, test, wording in (
            ("pages", lambda p, v: p == v, "=="),
            ("min_pages", lambda p, v: p >= v, ">="),
            ("max_pages", lambda p, v: p <= v, "<=")):
        want = check.get(field_name)
        if want is None:
            continue
        if pages is None:
            # Name the missing tool: "page count unknown" alone
            # read as a corrupt PDF when pdfinfo was simply off
            # PATH and the built-in parser could not count either
            # (loop304).
            tool_note = ""
            if doc["format"] == "pdf":
                tool_note = (
                    "; pdfinfo is missing (install poppler-utils) "
                    "and the built-in parser could not count pages"
                    if not safe_which("pdfinfo") else
                    "; pdfinfo could not count pages and neither "
                    "could the built-in parser")
            failures.append(
                f"page count unknown for {doc['format']} document, "
                f"cannot prove {field_name} {wording} {want}"
                f"{tool_note}")
        elif not test(pages, want):
            failures.append(f"document has {pages} page(s), "
                            f"want {field_name} {wording} {want}")
    failures += _contains_failures(text, check, "document text")
    if check.get("regex"):
        try:
            matched, matched_visible = _regex_search(
                _nfc(str(check["regex"])), _search_norm(text))
        except TimeoutError as exc:
            failures.append(str(exc))
            matched = None
        except re.error as exc:
            failures.append(f"invalid regex: {exc}")
            matched = None
        if matched is not None:
            evidence["regex_matched"] = matched
            if matched and not matched_visible:
                failures.append(
                    f"regex {_short_repr(str(check['regex']))} "
                    f"matched only whitespace/invisible "
                    f"characters; it proves nothing about the "
                    f"content")
            elif not matched:
                failures.append(
                    f"document text does not match regex "
                    f"{_short_repr(str(check['regex']))}")
    evidence["content_length"] = _content_length(text)
    unique_length, duplicate_excluded = _unique_content_length(text)
    evidence["unique_content_length"] = unique_length
    if duplicate_excluded:
        evidence["duplicate_content_excluded"] = duplicate_excluded
    if check.get("min_length") is not None \
            and unique_length < check["min_length"]:
        failures.append(
            f"document text unique content length "
            f"{unique_length} < min "
            f"{check['min_length']} (grapheme-ish characters; "
            f"invisible/combining padding and repeated copied "
            f"sentences/lines do not count)")
    if check.get("citations") is not None:
        citation_evidence, citation_failures = \
            _citation_failures(text, check, base_dir, bundle_dir,
                               no_commands=no_commands)
        if citation_evidence:
            evidence["citations"] = citation_evidence
        failures += citation_failures
    if check.get("consistent_values") is not None:
        cv_evidence, cv_failures = _consistent_values_failures(
            check, base_dir, text)
        evidence["consistent_values"] = cv_evidence
        failures += cv_failures
    if check.get("table_data") is not None:
        td_evidence, td_failures = _table_data_failures(
            check, base_dir, text)
        evidence["table_data"] = td_evidence
        failures += td_failures
    comp_evidence, comp_failures = _completeness_failures(
        text, check, "document")
    if "title_found" in comp_evidence:
        comp_evidence["title_found"] = _mask_secret_shaped_text(
            _scrub_secret_values(comp_evidence["title_found"],
                                 doc_secrets))[:200]
    evidence.update(comp_evidence)
    failures += comp_failures
    copied = _copy_evidence(path, bundle_dir, "document")
    if copied:
        evidence["bundle_copy"] = copied
    return evidence, [_scrub_secret_values(f, doc_secrets)
                      for f in failures]


_RUNNERS = {
    "file": _check_file,
    "command": _check_command,
    "git": _check_git,
    "image": _check_image,
    "screenshot": _check_screenshot,
    "video": _check_video,
    "video-score": _check_video_score,
    "diff": _check_diff,
    "audio": _check_audio,
    "url": _check_url,
    "json": _check_json,
    "text": _check_text,
    "document": _check_document,
    "data": _check_data,
    "archive": _check_archive,
}
