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
# document runner lives in checks_document.py (its citations
# verify through checks_url._check_url).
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


# The image and diff runners live in checks_image.py (split out
# of this file for auditability; see docs/architecture.md). Every
# name is re-exported here: other modules and tests import them
# from .checks, and _RUNNERS below resolves _check_image /
# _check_diff through this namespace exactly as before the split.
# _check_image / _check_diff resolve _image_dimensions and
# friends in checks_image, so patches aimed at those callers
# belong there.
from .checks_image import (  # noqa: F401  (re-export)
    _IMAGE_EXT_FAMILIES,
    _IMAGE_EXT_FORMATS,
    _SVG_ACTIVE,
    _SVG_CSS_ACTIVE,
    _SVG_CSS_URL_EXTERNAL,
    _SVG_HREF_VALUE,
    _SVG_NESTED_DATA,
    _SVG_STYLE_BLOCK,
    _aesthetic_failures,
    _check_diff,
    _check_image,
    _css_unescape,
    _display_dimensions,
    _format_extension_mismatch,
    _image_dimensions,
    _image_stdev,
    _image_structure_failure,
    _svg_active_content,
    _svg_text_active,
)


# The video and video-score runners live in checks_video.py
# (split out of this file for auditability; see
# docs/architecture.md). Every name is re-exported here: other
# modules and tests import them from .checks, and _RUNNERS below
# resolves _check_video / _check_video_score through this
# namespace exactly as before the split. _check_video resolves
# _image_stdev / _frame_structure / _FRAME_CACHE_BYTES and
# _check_video_score resolves _slopgone_score /
# _slopgone_score_uncached in checks_video, so patches aimed at
# those callers belong there.
from .checks_video import (  # noqa: F401  (re-export)
    _FRAME_CACHE,
    _FRAME_CACHE_BUDGET,
    _FRAME_CACHE_BYTES,
    _FRAME_CACHE_ENTRY_CAP,
    _SCORE_CACHE,
    _SlopgoneMissing,
    _apply_cap_probe,
    _cap_static_score,
    _check_video,
    _check_video_score,
    _frame_cache_get,
    _frame_cache_put,
    _frame_rate,
    _frame_structure,
    _slopgone_score,
    _slopgone_score_uncached,
    _structural_motion,
    _video_extension_mismatch,
    _video_sample_times,
    _write_cached_frame,
)


# The url runner and its HTTP transport live in checks_url.py
# (split out of this file for auditability; see
# docs/architecture.md). Every name is re-exported here: other
# modules and tests import them from .checks, and _RUNNERS below
# resolves _check_url through this namespace exactly as before
# the split. _check_url resolves _resolve_public_addresses in
# checks_url, so patches aimed at that caller belong there.
from .checks_url import (  # noqa: F401  (re-export)
    _BrowserCookieJar,
    _BrowserCookiePolicy,
    _CHARSET_LABEL_CODECS,
    _CP1252_C1,
    _ENV_NAME_RE,
    _EnvProxyHandler,
    _HEADER_LINE_RE,
    _HEADER_TOKEN_RE,
    _HOP_BY_HOP_HEADERS,
    _HOST_HEADER_RE,
    _HeaderRecordingReader,
    _JSON_ASSERTION_TYPES,
    _JSON_STRING_RE,
    _MergingCookieProcessor,
    _NoRedirect,
    _SNIFF_HTML_PATTERNS,
    _SafeRedirect,
    _TrackingHTTPHandler,
    _TrackingHTTPSHandler,
    _WebResponse,
    _X_USER_DEFINED,
    _browser_cookie_header,
    _charset_label_recognized,
    _check_url,
    _content_type_params,
    _decode_http_body,
    _decode_with_charset,
    _decoded_body_texts,
    _effective_main_type,
    _friendly_request_error,
    _header_assertion_error,
    _header_lines_malformed,
    _headers_from_env_error,
    _http_framing_error,
    _json_assertion_error,
    _json_assertion_failures,
    _json_type_name,
    _normalized_content_type,
    _origin,
    _request_header_error,
    _request_proxy_attrs,
    _response_malformed_headers,
    _response_trailers,
    _shutdown_sockets,
    _sniff_main_type,
    _status_matches,
    _tracking_connection,
    _valid_expect_status,
    _web_opener,
)


# The screenshot runner lives in checks_screenshot.py (split out
# of this file for auditability; see docs/architecture.md). Every
# name is re-exported here: other modules and tests import them
# from .checks, and _RUNNERS below resolves _check_screenshot
# through this namespace exactly as before the split.
# _check_screenshot resolves _check_image in checks_image and
# _web_opener in checks_url, so patches aimed at those callers
# belong in those modules.
from .checks_screenshot import (  # noqa: F401  (re-export)
    _UI_SCREENSHOT_FIELDS,
    _check_screenshot,
    _probe_http_status,
    _screenshot_baseline_failures,
    _screenshot_ui_plan,
)


# The text and document runners live in checks_document.py
# (split out of this file for auditability; see
# docs/architecture.md). Every name is re-exported here: other
# modules and tests import them from .checks, and _RUNNERS below
# resolves _check_text / _check_document through this namespace
# exactly as before the split. _extract_consistent resolves
# _REGEX_TIMEOUT in checks_document, so patches aimed at that
# caller belong there (and in checks_text for its own regex
# child).
from .checks_document import (  # noqa: F401  (re-export)
    _BINARY_MAGICS,
    _CACHE_MISS,
    _CITATION_BARE_RE,
    _CITATION_FENCE_RE,
    _CITATION_HREF_RE,
    _CITATION_HTML_COMMENT_RE,
    _CITATION_INLINE_CODE_RE,
    _CITATION_MAX_URLS,
    _CITATION_MD_LINK_RE,
    _CITATION_REF_DEF_RE,
    _CITATION_TRACKING_PARAMS,
    _COMPLETENESS_FIELDS,
    _CONSISTENT_MAX_ENTRIES,
    _CONSISTENT_MAX_FILES,
    _CONSISTENT_NUMBER,
    _CONSISTENT_SOURCE_CAP,
    _EXTRACT_CHILD,
    _PLACEHOLDER_LINE_PATTERNS,
    _PLACEHOLDER_PATTERNS,
    _TABLE_DATA_MAX_COLUMNS,
    _TABLE_DATA_MAX_ENTRIES,
    _TABLE_DATA_SHOWN,
    _TABLE_UNIT_TOKENS,
    _TEXT_FORMAT_CACHE,
    _check_document,
    _check_text,
    _citation_failures,
    _citation_key,
    _citations_config,
    _completeness_error,
    _completeness_failures,
    _consistent_label_prefix,
    _consistent_pattern,
    _consistent_patterns,
    _consistent_source_text,
    _consistent_values_error,
    _consistent_values_failures,
    _count_text_chars,
    _document_tables,
    _extract_citations,
    _extract_consistent,
    _heading_candidates,
    _heading_norm,
    _is_numeric_consistent,
    _markdown_tables,
    _normalize_consistent_value,
    _strip_code,
    _table_cell_number,
    _table_cell_text,
    _table_data_error,
    _table_data_failures,
    _table_header_norm,
    _text_file_format_failure,
    _text_file_format_failure_uncached,
    _unformatted_large_number,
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
    out; findings never carry the value.

    Locked provided inputs (inputlock.py): when the claim
    declares input_lock, or SHOWPROOF_INPUT_LOCK is set in the
    environment (reviewer/CI-held, so dropping the claim field
    cannot drop the lock), the pre-work manifest is verified
    BEFORE any check runs -- a tampered seed FAILs without
    executing command checks against it -- and again after, so a
    check that mutates its input mid-run flips the run to FAIL.
    The lock appends one "input-lock" result; no lock configured
    appends nothing, so unlocked claims keep their check count.
    """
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
    # Locked provided inputs, verified before anything runs: a
    # seed edited/deleted/replaced since `lock-inputs` hashed it
    # before the work must FAIL here, not after command checks
    # have consumed (or "repaired") the tampered bytes. Fail
    # closed on any lock error -- an unreadable manifest proves
    # nothing, so it is a FAIL, never a skip.
    from .inputlock import claim_lock_of, verify_lock
    _lock_claim = claim_lock_of(claim)
    try:
        _lock_before = verify_lock(base, _lock_claim, checks)
    except Exception:
        _lock_before = {
            "passed": False,
            "failures": ["input-lock verification could not "
                         "complete; treating the locked inputs "
                         "as unverified rather than unchanged"],
            "evidence": {"manifest_source": None,
                         "manifest_name": None,
                         "manifest_sha256": None, "inputs": []}}
    if _lock_before is not None and not _lock_before["passed"]:
        _lock_before["evidence"]["phase"] = "before checks"
        return [CheckResult(
            passed=False, type="input-lock",
            name="locked provided inputs unchanged",
            evidence=_lock_before["evidence"],
            failures=_lock_before["failures"])]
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
    # Locked inputs re-verified after the run: a command check
    # that rewrote its seed mid-run (then judged its own output
    # against the new bytes) flips the run to FAIL even though
    # every individual check passed.
    if _lock_before is not None:
        try:
            _lock_after = verify_lock(base, _lock_claim, checks)
        except Exception:
            _lock_after = {
                "passed": False,
                "failures": ["input-lock re-verification could "
                             "not complete; treating the locked "
                             "inputs as unverified rather than "
                             "unchanged"],
                "evidence": _lock_before["evidence"]}
        if _lock_after is None:
            # A lock was configured before checks and is not
            # configured now: the environment lock was removed
            # mid-run. That is a FAIL, never a silent downgrade
            # to the before-checks PASS.
            _lock_after = {
                "passed": False,
                "failures": ["input-lock configuration was "
                             "removed during the run; locked "
                             "inputs are unverified at the end "
                             "of the run"],
                "evidence": _lock_before["evidence"]}
        _lock_final = _lock_after if not _lock_after["passed"] \
            else _lock_before
        _lock_final["evidence"]["phase"] = "before and after checks"
        results.append(CheckResult(
            passed=_lock_final["passed"], type="input-lock",
            name="locked provided inputs unchanged",
            evidence=_lock_final["evidence"],
            failures=_lock_final["failures"]))
    # Requirements coverage (requirements.py): every explicit
    # NOT PROVEN requirement appends one FAIL result, so verdict,
    # exit code, badge, history, JUnit/SARIF and verify-dir all
    # inherit "partial coverage cannot PASS" without each surface
    # re-deriving it. report.summarize relabels the all-else-pass
    # case PARTIAL and carries the full coverage block. An
    # invalid/unresolved requirements block (a Claim built
    # without load validation) fails closed the same way. A
    # manifest rewritten mid-run flips passing results, like a
    # claim rewritten mid-run: the PASS would describe a bar the
    # file no longer contains.
    try:
        from .requirements import coverage as _req_coverage
        _cov = _req_coverage(claim)
        if _cov["declared"] and _cov["status"] == "invalid":
            results.append(CheckResult(
                passed=False, type="requirement",
                name="requirements coverage",
                evidence={"requirements_status": "invalid"},
                failures=[f"requirements declared but invalid/"
                          f"unresolved: {_cov.get('error')}; "
                          f"coverage cannot be judged, so this "
                          f"cannot PASS"]))
        elif _cov["declared"]:
            _block = getattr(claim, "requirements", None) or {}
            if _block.get("source") == "file" \
                    and _block.get("file"):
                _manifest = _block["file"]
                if not os.path.isabs(_manifest):
                    _manifest = os.path.join(base, _manifest)
                try:
                    _actual = _sha256(_manifest)
                except OSError:
                    _actual = None
                if _actual != _block.get("sha256"):
                    for result in results:
                        if result.passed:
                            result.passed = False
                            result.failures.append(
                                "requirements manifest changed "
                                "during the run (its sha256 no "
                                "longer matches the pin, so this "
                                "PASS describes requirements the "
                                "file no longer contains -- "
                                "re-run against the final, "
                                "re-pinned manifest)")
            for _row in _cov["items"]:
                if _row["status"] == "not_proven":
                    results.append(CheckResult(
                        passed=False, type="requirement",
                        name=f"requirement {_row['id']}: "
                             f"NOT PROVEN",
                        evidence={
                            "requirement_id": _row["id"],
                            "requirement_text": _row["text"],
                            "not_proven_reason":
                                _row.get("not_proven_reason", ""),
                            "requirements_total": _cov["total"],
                            "requirements_not_proven":
                                _cov["not_proven"],
                        },
                        failures=[
                            f"requirement {_row['id']} NOT "
                            f"PROVEN: {_row['text']} (declared "
                            f"not_proven: "
                            f"{_row.get('not_proven_reason', '')}); "
                            f"partial requirements coverage "
                            f"cannot PASS -- map it to a check "
                            f"that proves it, or the work is "
                            f"not done"]))
    except Exception:
        results.append(CheckResult(
            passed=False, type="requirement",
            name="requirements coverage",
            evidence={"requirements_status": "error"},
            failures=["requirements coverage could not be "
                      "judged; treating declared requirements "
                      "as unproven rather than covered"]))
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
