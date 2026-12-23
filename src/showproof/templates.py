"""Starter claim templates: strong checks that can actually fail.

Every template is schema-valid out of the box, but deliberately FAILS
until the agent replaces the REPLACE_ME placeholders with real paths,
commands, and expected content. A template that passes untouched would
prove nothing. Each one covers the classic fake-done modes for its task
type: missing/empty artifact, wrong content, broken command, blank
visual, stale evidence (max_age_seconds on every template).

Generated-claim bytes are token cost: task/claim/check names are
terse (actionable guidance kept, rationale lives here), and
default-valued fields are omitted (command expect_exit 0, command
timeout 120, url timeout 15 -- the check defaults). Fields that
earn strength or state a contract stay explicit even at their
default value (screenshot/url expect_status 200, max_age_seconds).

Numbers that cannot be placeholders (min_tests_passed, min_rows,
min_bytes, the web template's 8080 port, ...) are starting points
sized to force a decision: set them to the real artifact's size. Leaving min_tests_passed at the
template value when the suite is bigger is weakening the receipt;
lowering it to fit a genuinely smaller suite is sizing, same as
min_bytes. Check names say so where it matters.

Per-template audit against current check features:

- code: the test command carries min_tests_passed/max_tests_skipped
  (exit 0 with zero tests collected, or everything skipped, must not
  pass as "tests pass" -- the skill rule), and the tests check is
  where the test file gets pinned (sha256 field, or input_lock
  listing it): an unpinned runner is own-checks, cap 79, however
  green -- the tests can be rewritten to match the deliverable. The entry-point command
  asserts output, not just exit 0 (`true` exits 0). One OPT-IN git
  check proves the work is committed on the claimed branch; delete
  it only when the task is explicitly uncommitted work. The
  implementation needle is a distinctive signature/line, not a
  short or generic name alone: beside min_bytes a stock/short
  needle earns no strength credit (lint names it once the
  placeholder is filled; the unfilled placeholder itself is
  already a lint error, not a stock needle).
- video: stream-spec assertions (aspect_ratio, fps bounds, codec
  allowlists) catch slideshow/square/wrong-codec exports that
  duration+resolution alone pass. No bare min_bytes file check:
  lint names size-only checks, the stream/audio/score/ffprobe
  checks already prove the render is real, and an arbitrary byte
  floor false-fails a legitimately efficient encode. See
  verify->fix note below.
- web: the screenshot asserts expect_status (a styled 404/login
  page is not blank) and one OPT-IN baseline screenshot check
  catches wrong-page shots on regression work; delete it for a
  brand-new page, where no known-good baseline exists yet (a
  baseline copied from the shot itself proves nothing). An
  independent fetch command proves the page answers outside the
  url/screenshot checks too (swap it for the real build/test
  command when one exists -- that proves more); without any
  command check the filled template scored only 74, under the
  strong grade.
- api: a live 200 with claimed field/value needles is not enough
  (a catch-all handler returns 200 for everything), so the error
  path asserts the claimed error status, a saved response pins
  exact typed values via the json check, an independent fetch
  parses the body and asserts the field's TYPE (substring needles
  cannot), and the test command carries test-count bounds. One
  OPT-IN json check covers list payloads; delete it for
  single-object endpoints.
- code/document/data also carry the sequence slots: an
  `input_lock` slot (zero digest + REPLACE_ME input: paste the
  `lock-inputs` snippet from BEFORE the work; delete only when
  inspect found no provided input), `requirements` +
  `requirement_map` (one requirement per check, anchor included;
  add/delete pairs to match the spec, never map two requirements
  to one check), and a `consistent_values` slot on a document
  check (one entry per repeated number, value counted from the
  locked input/recount, not copied from the deliverable; delete
  only when no number repeats). Document also gains an anchor
  recount command re-reading the locked input.
- document: uses the document check itself (extracted text, not raw
  bytes, so a renamed text file cannot pose as a PDF). No min_pages
  by default: page counts are unprovable for MD/TXT and FAIL rather
  than guess, so the check name tells PDF/DOCX authors to add it.
- data: column_types proves values are the claimed types, not just
  present; the summary must equal the exact row count (exists:true
  proved nothing), and an independent recount command does not
  trust the summary file. The size-floor file check also asserts
  the claimed header: a bare min_bytes check is lint-named
  size-only, and a filled template must not model a warned shape.
  No check may carry REPLACE_ME as a
  not_contains needle: lint/strength scan the whole claim for the
  placeholder, so an honestly filled claim would stay capped weak
  forever.

Verify->fix loop: the video template's checks are deliberately the
ones `showproof fix` (via slopgone) can actually repair -- exact
1080x1920 (reframe), loudness -16..-12 LUFS (loudnorm to -14),
captions (safe-zone pop captions, or captions_burned when already
burned in), dead air (silence cut). Duration is a range, never an
exact pin, because cutting dead air legitimately shortens the file;
a sha256 pin would also break after any fix, so templates never pin
hashes. Loop: check -> FAIL -> fix -> recheck the fixed claim ->
only then done. Taste (SFX choice, timing feel) is not fixable and
no check here pretends otherwise. The video template carries one
OPT-IN audio check with recommended SFX-restraint bounds (event
density, silence ratio, end-spike, tail slope): keep it for
SFX-only/ambient videos, delete it for narration/music, where
wall-to-wall sound is correct. min_motion_correlation is
deliberately NOT in that check: there is no calibrated bound for
it yet, and an uncalibrated bound false-fails good sound design;
add it by hand only with a bound measured on a known-good video.
"""
from __future__ import annotations

import copy

from .toolpath import apply_sticky_python

TEMPLATE_NAMES = ("code", "video", "web", "api", "document", "data")

# Sequence slots shared by code/document/data (see module
# docstring): lock first, one requirement per check, numbers tied
# back to the locked input. Zero digest / value 0 are the
# cannot-be-a-placeholder numbers: they FAIL until replaced with
# the lock-inputs digest / the counted value.
_INPUT_LOCK_SLOT = {
    "manifest_env": "SHOWPROOF_INPUT_LOCK",
    "manifest_sha256": "0" * 64,
    "inputs": ["REPLACE_ME_INPUT"],
}


def _requirements_slot(check_names):
    """One requirement per check (anchor included), 1:1 mapped."""
    return (
        [{"id": f"R{i + 1}",
          "text": f"REPLACE_ME_REQUIREMENT_{i + 1}"}
         for i in range(len(check_names))],
        [{"id": f"R{i + 1}", "checks": [name]}
         for i, name in enumerate(check_names)],
    )


def _readme_numbers_check(files):
    return {"type": "document",
            "name": "README numbers agree (consistent_values "
                    "per number, value from locked input)",
            "path": "REPLACE_ME/README.md", "min_length": 100,
            "min_words": 100, "no_placeholders": True,
            "contains": ["REPLACE_ME_LABEL",
                         "REPLACE_ME_README_HEADING"],
            "consistent_values": [
                {"label": "REPLACE_ME_LABEL", "files": files,
                 "value": 0}]}


_TEMPLATES = {
    "code": {
        "task": "REPLACE_ME: done",
        "claim": "Code real, tests+entry pass",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "name": "impl: distinctive signature, not short or generic",
             "path": "REPLACE_ME/src/module.py", "min_bytes": 500,
             "contains": "REPLACE_ME_FUNCTION_OR_CLASS_NAME",
             "not_contains": "TODO"},
            {"type": "file", "name": "tests assert+pin test file",
             "path": "REPLACE_ME/tests/test_module.py", "min_bytes": 200,
             "sha256": "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499",  # REPLACE_ME: real test-file hash
             "contains": ["REPLACE_ME_TEST_ASSERTION_OR_NAME",
                          "assert"]},
            {"type": "command", "name": "tests pass+ran (min_tests_passed=real "
             "size, max_tests_skipped 0)",
             "command": "python3 -m pytest REPLACE_ME/tests -q",
             "stdout_contains": "passed",
             "stdout_not_contains": "Traceback",
             "min_tests_passed": 10, "max_tests_skipped": 0,
             "timeout": 600},
            {"type": "command", "name": "entry runs, prints claimed result",
             "command": "REPLACE_ME_COMMAND_A_USER_WOULD_RUN",
                          "stdout_contains": "REPLACE_ME_EXPECTED_OUTPUT"},
            _readme_numbers_check(["REPLACE_ME_SAMPLE_OR_OUTPUT"]),
            {"type": "git", "name": "OPT-IN committed clean; DELETE only if "
             "uncommitted",
             "path": "REPLACE_ME_REPO_DIR", "clean": True,
             "branch": "REPLACE_ME_BRANCH",
             "contains_commit": "REPLACE_ME_COMMIT_SHA",
             "changed_files_max": 0},
        ],
    },
    "video": {
        "task": "REPLACE_ME: final video",
        "claim": "Stream spec, duration range, ~-14 LUFS, score, "
                 "frame. FAIL->fix->recheck",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "video", "name": "vertical stream spec (fix: reframe 1080x1920; "
             "fps/codec only if platform differs)",
             "path": "REPLACE_ME/final.mp4",
             "width": 1080, "height": 1920,
             "aspect_ratio": "9:16",
             "min_fps": 24, "max_fps": 60,
             "video_codec": ["h264", "hevc"], "audio_codec": "aac",
             "min_duration": 10, "max_duration": 180,
             "has_audio": True, "not_static": True},
            {"type": "audio", "name": "audible ~-14 LUFS, not clipped (fix: loudnorm)",
             "path": "REPLACE_ME/final.mp4", "min_duration": 10,
             "not_silent": True, "min_lufs": -16, "max_lufs": -12,
             "max_true_peak_db": -1, "max_clipped_ratio": 0.01},
            {"type": "audio", "name": "OPT-IN SFX restraint (keep "
             "SFX-only/ambient; DELETE for narration/music)",
             "path": "REPLACE_ME/final.mp4", "min_duration": 10,
             "max_events_per_second": 2, "min_silence_ratio": 0.3,
             "max_end_spike_db": 6,
             "max_tail_slope_db_per_second": 1.0},
            {"type": "video-score", "name": "score (SFX-only: profile sfx, no captions_burned)",
             "path": "REPLACE_ME/final.mp4", "min_score": 85,
             "captions_burned": True},
            {"type": "image", "name": "extracted frame visible",
             "path": "REPLACE_ME/frame.png",
             "min_width": 540, "min_height": 960, "not_blank": True},
            {"type": "command", "name": "ffprobe codecs/size (adjust needles if export differs)",
             "command": "ffprobe -v error -show_entries "
                        "stream=codec_name,width,height -of "
                        "default=noprint_wrappers=1 REPLACE_ME/final.mp4",
                          "stdout_contains": ["codec_name=h264", "width=1080",
                                 "height=1920", "codec_name=aac"],
             "timeout": 60},
            {"type": "file", "name": "captions timed (delete if burned in; adjust "
             "00:00: if later)",
             "path": "REPLACE_ME/captions.srt", "min_bytes": 100,
             "contains": ["00:00:", "REPLACE_ME_FIRST_CAPTION_LINE"]},
        ],
    },
    "web": {
        "task": "REPLACE_ME: page/app done",
        "claim": "Serves claimed content, non-blank desktop+mobile "
                 "200, source placeholder-free",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "url", "name": "page 200 headline+CTA (real port/path)",
             "url": "http://localhost:8080/REPLACE_ME_PATH",
             "expect_status": 200,
             "contains": ["REPLACE_ME_HEADLINE_TEXT",
                          "REPLACE_ME_CTA_OR_SECOND_LINE"],
             "not_contains": ["Lorem ipsum", "TODO"]},
            {"type": "screenshot", "name": "desktop+mobile render, headline, no console/"
             "overflow/clipping/overlap, 200 (same port/path)",
             "url": "http://localhost:8080/REPLACE_ME_PATH",
             "path": "REPLACE_ME/screenshot.png",
             "viewports": [{"name": "desktop", "width": 1280,
                            "height": 800},
                           {"name": "mobile", "width": 390,
                            "height": 844}],
             "require_text": ["REPLACE_ME_HEADLINE_TEXT"],
             "no_console_errors": True,
             "no_horizontal_overflow": True,
             "no_clipped_elements": True, "no_overlap": True,
             "no_edge_clipping": True,
             "max_empty_bottom_ratio": 0.25,
             "min_width": 1280, "min_height": 800, "not_blank": True,
             "expect_status": 200},
            {"type": "screenshot", "name": "OPT-IN baseline vs known-good (DELETE new page; "
             "raise diff bounds if dynamic)",
             "path": "REPLACE_ME/screenshot.png",
             "baseline": "REPLACE_ME/baseline.png",
             "max_mean_diff": 2.0, "max_changed_fraction": 0.05,
             "no_edge_clipping": True,
             "max_empty_bottom_ratio": 0.25,
             "min_width": 1280, "min_height": 800, "not_blank": True},
            {"type": "file", "name": "source has claimed feature",
             "path": "REPLACE_ME/index.html", "min_bytes": 1000,
             "contains": "REPLACE_ME_HEADLINE_TEXT",
             "not_contains": "TODO"},
            {"type": "json", "name": "OPT-IN status ok (DELETE if none written)",
             "path": "REPLACE_ME/status.json",
             "key": "status", "equals": "ok"},
            {"type": "command", "name": "independent fetch 200+headline (same port/path; "
             "swap build/test if any)",
             "command": "python3 -c \"import urllib.request; "
                        "r=urllib.request.urlopen("
                        "'http://localhost:8080/REPLACE_ME_PATH'); "
                        "b=r.read().decode('utf-8','replace'); "
                        "assert r.status==200 and "
                        "'REPLACE_ME_HEADLINE_TEXT' in b; "
                        "print(r.status, len(b), 'bytes')\"",
             "stdout_contains": " bytes",
             "timeout": 30},
        ],
    },
    "api": {
        "task": "REPLACE_ME: API endpoint done",
        "claim": "200 claimed fields/values, error status, saved "
                 "response exact, tests ran",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "url", "name": "endpoint 200 field+value (real port/path)",
             "url": "http://localhost:8080/REPLACE_ME_ENDPOINT",
             "expect_status": 200,
             "headers": {"Accept": "application/json"},
             "contains": ["\"REPLACE_ME_FIELD\"",
                          "REPLACE_ME_EXPECTED_VALUE"],
             "not_contains": ["Traceback", "Internal Server Error"],
             },
            {"type": "url", "name": "error status, not catch-all 200 (contract "
             "status+missing-id path)",
             "url": "http://localhost:8080/REPLACE_ME_ENDPOINT/"
                    "REPLACE_ME_MISSING_ID",
             "expect_status": 404,
             "headers": {"Accept": "application/json"},
             "contains": "REPLACE_ME_ERROR_FIELD",
             },
            {"type": "json", "name": "saved response exact (real capture; typed, "
             "number/bool unquoted)",
             "path": "REPLACE_ME/response.json",
             "key": "REPLACE_ME_FIELD",
             "equals": "REPLACE_ME_EXPECTED_VALUE"},
            {"type": "json", "name": "OPT-IN list has item (key may be dot-path; DELETE "
             "single-object)",
             "path": "REPLACE_ME/response.json",
             "key": "REPLACE_ME_ITEMS_FIELD",
             "contains": "REPLACE_ME_EXPECTED_ITEM"},
            {"type": "file", "name": "handler real, not stub (distinctive signature/line, "
             "not short or generic)",
             "path": "REPLACE_ME/src/api.py", "min_bytes": 500,
             "contains": "REPLACE_ME_ROUTE_OR_HANDLER",
             "not_contains": "TODO"},
            {"type": "file", "name": "API tests assert+pin test file",
             "path": "REPLACE_ME/tests/test_api.py", "min_bytes": 200,
             "sha256": "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499",  # REPLACE_ME: real test-file hash
             "contains": ["REPLACE_ME_TEST_ASSERTION_OR_NAME",
                          "assert"]},
            {"type": "command", "name": "API tests pass+ran, pinned: "
             "min_tests_passed=real size, max_tests_skipped 0 "
             "unless claimed",
             "command": "python3 -m pytest REPLACE_ME/tests -q",
             "stdout_contains": "passed",
             "stdout_not_contains": "Traceback",
             "min_tests_passed": 10, "max_tests_skipped": 0,
             "timeout": 600},
            {"type": "command", "name": "independent fetch JSON+field type "
             "(REPLACE_ME_FIELD_TYPE str/int/float/bool/list/dict, "
             "real port/path)",
             "command": "python3 -c \"import json,urllib.request; "
                        "d=json.load(urllib.request.urlopen("
                        "'http://localhost:8080/REPLACE_ME_ENDPOINT'))"
                        "; assert isinstance(d['REPLACE_ME_FIELD'], "
                        "REPLACE_ME_FIELD_TYPE); "
                        # The printed label carries the claimed
                        # type, so the stdout needle stays
                        # specific even when the field name
                        # itself is a generic word ("name =",
                        # "status =" -- lint's generic-needle
                        # warning, correctly, on the bare label).
                        "print('REPLACE_ME_FIELD "
                        "(REPLACE_ME_FIELD_TYPE) =', "
                        "d['REPLACE_ME_FIELD'])\"",
                          "stdout_contains": "REPLACE_ME_FIELD "
                                "(REPLACE_ME_FIELD_TYPE) =",
             "timeout": 30},
        ],
    },
    "document": {
        "task": "REPLACE_ME: document done",
        "claim": "Real length, title+sections extracted, no "
                 "placeholders",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "name": "document substantial",
             "path": "REPLACE_ME/report.md", "min_bytes": 2000,
             "contains": "REPLACE_ME_TITLE",
             "not_contains": "TODO"},
            {"type": "document", "name": "title+sections, no filler (PDF/DOCX add "
             "min_pages; consistent_values per number)",
             "path": "REPLACE_ME/report.md",
             "contains": ["REPLACE_ME_TITLE",
                          "REPLACE_ME_SECTION_HEADING"],
             "not_contains": ["Lorem ipsum", "TODO"],
             "regex": "(?m)^#{1,2} .+", "min_length": 2000,
             "consistent_values": [
                 {"label": "REPLACE_ME_LABEL",
                  "files": ["REPLACE_ME_LOCKED_SOURCE"],
                  "value": 0}]},
            {"type": "text", "name": "final section (PDF/DOCX: move to document check, "
             "delete this)",
             "path": "REPLACE_ME/report.md",
             "contains": "REPLACE_ME_FINAL_SECTION_HEADING",
             "min_length": 2000},
            {"type": "command", "name": "words >= bar (adjust path/500)",
             "command": "python3 -c \"import sys; "
                        "n=len(open('REPLACE_ME/report.md').read().split()); "
                        "print(n, 'words'); sys.exit(0 if n >= 500 else 1)\"",
             "stdout_contains": "words"},
            {"type": "command", "name": "anchor recount from locked input "
             "(read output, then fill)",
             "command": "REPLACE_ME_RECOUNT_COMMAND_READING_LOCKED_INPUT",
             "stdout_contains": "REPLACE_ME_LABEL: "
                                "REPLACE_ME_TOTAL_FROM_LOCKED_INPUT"},
        ],
    },
    "data": {
        "task": "REPLACE_ME: dataset/export done",
        "claim": "Claimed columns/types/rows; summary+recount agree",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "data", "name": "shape+types (min_rows claimed)",
             "path": "REPLACE_ME/data.csv", "min_rows": 100,
             "columns": ["REPLACE_ME_COLUMN_A", "REPLACE_ME_COLUMN_B"],
             "no_nulls_in": ["REPLACE_ME_COLUMN_A",
                             "REPLACE_ME_COLUMN_B"],
             "column_types": {"REPLACE_ME_COLUMN_A": "int",
                              "REPLACE_ME_COLUMN_B": "string"}},
            {"type": "file", "name": "data header+size",
             "path": "REPLACE_ME/data.csv", "min_bytes": 1000,
             "contains": "REPLACE_ME_COLUMN_A,REPLACE_ME_COLUMN_B"},
            {"type": "json", "name": "summary rows exact, unquoted",
             "path": "REPLACE_ME/summary.json",
             "key": "rows", "equals": "REPLACE_ME_ROW_COUNT_AS_NUMBER"},
            {"type": "command", "name": "independent recount",
             "command": "python3 -c \"import csv; "
                        "n=sum(1 for _ in csv.reader("
                        "open('REPLACE_ME/data.csv'))) - 1; "
                        "print(n, 'rows')\"",
                          "stdout_contains": "REPLACE_ME_ROW_COUNT rows"},
            {"type": "text", "name": "export header, no junk",
             "path": "REPLACE_ME/data.csv",
             "contains": "REPLACE_ME_COLUMN_A,REPLACE_ME_COLUMN_B",
             "not_contains": "TODO",
             "min_length": 500},
            _readme_numbers_check(
                ["REPLACE_ME_SUMMARY_OR_LOCKED_SOURCE"]),
        ],
    },
}


# Inject the sequence slots into code/document/data: input_lock
# plus one requirement per non-OPT-IN check, mapped 1:1, so the
# map can never drift from the checks it names. OPT-IN checks
# stay unmapped (deleting one must not orphan a mapping).
for _slot_name in ("code", "document", "data"):
    _slot_template = _TEMPLATES[_slot_name]
    _slot_template["input_lock"] = dict(_INPUT_LOCK_SLOT)
    _mapped = [c["name"] for c in _slot_template["checks"]
               if not str(c.get("name", "")).startswith("OPT-IN")]
    (_slot_template["requirements"],
     _slot_template["requirement_map"]) = \
        _requirements_slot(_mapped)
del _slot_name, _slot_template, _mapped

# Light-mode starter (`init --light`): exactly two checks for a
# small fix -- the changed file carries a distinctive needle,
# and the targeted tests actually ran and passed: at least 3
# cases (regression + extra/property inputs), none skipped,
# and the same command must FAIL on the file's pre-fix git
# version (red/green, light.py) before a LIGHT PASS. Sized to
# clear light mode's default strength gate (50) once filled in
# honestly, and to FAIL untouched like every template. It is
# deliberately not in TEMPLATE_NAMES / --template: light is a
# mode with its own check path (`check --light`, receipt
# labelled not-full-proof), not a task type.
_LIGHT_TEMPLATE = {
    "task": "REPLACE_ME: small fix done",
    "claim": "Changed file carries the fix, targeted tests "
             "ran+pass (light mode, not full proof)",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file",
         "name": "fix real, not stub (distinctive signature/line, "
                 "not short or generic)",
         "path": "REPLACE_ME/src/module.py", "min_bytes": 200,
         "contains": "REPLACE_ME_FUNCTION_OR_CLASS_NAME",
         "not_contains": "TODO"},
        {"type": "command",
         "name": "regression+extra cases pass+ran, fail on "
                 "pre-fix file: min_tests_passed>=3 real count, "
                 "max_tests_skipped 0; pin tests full-route",
         "command": "python3 -m pytest REPLACE_ME/tests -q",
         "stdout_contains": "passed",
         "stdout_not_contains": "Traceback",
         "min_tests_passed": 3, "max_tests_skipped": 0,
         "timeout": 600},
    ],
}


def get_light_template() -> dict:
    """Deep copy of the 2-check light-mode starter claim."""
    return apply_sticky_python(copy.deepcopy(_LIGHT_TEMPLATE))


def get_template(name: str) -> dict:
    """Return a deep copy of a starter claim template by name.

    The stored templates spell command heads ``python3`` (POSIX);
    the copy handed out rewrites them to this platform's sticky
    Python (``python`` on Windows, where ``python3`` is often a
    Microsoft Store stub) -- see toolpath.sticky_python_name.
    """
    try:
        return apply_sticky_python(copy.deepcopy(_TEMPLATES[name]))
    except KeyError:
        raise ValueError(
            f"unknown template {name!r}; valid: {', '.join(TEMPLATE_NAMES)}"
        ) from None


# --- Template suggestion (token saving) ---------------------------------
# Deterministic, local-only: pick the starter template from repo
# signals so the agent does not spend tokens deciding or composing
# a claim shape from scratch. No LLM, no network. A previous claim
# in the project wins over signals: its check structure is reused
# with values blanked to REPLACE_ME (experience reuse, values never
# carried over -- a copied path/needle would prove the old task).

import json as _json
import os as _os
import subprocess as _subprocess

_SIGNAL_EXTS = {
    "video": {".mp4", ".mov", ".mkv", ".webm", ".avi"},
    "data": {".csv", ".tsv", ".parquet", ".sqlite", ".sqlite3", ".db"},
    "document": {".pdf", ".docx", ".odt", ".epub"},
    "web": {".html", ".htm", ".css", ".jsx", ".tsx", ".vue", ".svelte"},
    "code": {".py", ".js", ".ts", ".go", ".rs", ".java", ".c", ".cpp",
             ".h", ".rb", ".php", ".swift", ".kt"},
}
_API_HINTS = ("api", "routes", "endpoints", "openapi", "swagger")
# Research/document work is majority agent output: citation-shaped
# files suggest the document template (recipe: docs/recipes.md).
_DOC_HINTS = ("research", "citation", "sources", "bibliography",
              "references", "report", "notes")
# Visual work (recipe: docs/recipes.md section 5): named visual
# artifacts suggest the template whose claim shape judges them --
# UI/chart/screenshot images the web template (screenshot check),
# animation/storyboard files the video template. Hint-gated so a
# stray logo in a code repo does not flip the suggestion.
_VISUAL_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg",
                      ".gif", ".avif"}
_UI_HINTS = ("screenshot", "chart", "poster", "thumbnail",
             "landing", "dashboard", "ui-", "ui_")
_ANIMATION_HINTS = ("animation", "animated", "storyboard",
                    "trailer", "explainer")
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv",
              "dist", "build", ".showproof", ".showproof-evidence"}


def _repo_files(root):
    """Relative file paths under root, bounded and deterministic."""
    out = []
    for dirpath, dirnames, filenames in _os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if d not in _SKIP_DIRS
                             and not d.startswith("."))
        for name in sorted(filenames):
            out.append(_os.path.relpath(
                _os.path.join(dirpath, name), root))
            if len(out) >= 2000:
                return out
    return out


def _changed_files(root):
    """Git working-tree changed paths, or [] outside a repo."""
    # Resolved git + sanitized env (see draftclaim._git): a bare
    # "git" would re-search PATH with cwd for empty entries, and
    # repo config fsmonitor/hooks must not turn status into code
    # execution in an untrusted checkout.
    from .toolpath import safe_env, safe_which
    git = safe_which("git")
    if not git:
        return []
    env = safe_env({k: v for k, v in _os.environ.items()
                    if not k.startswith("GIT_")})
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env["GIT_ALLOW_PROTOCOL"] = ""
    try:
        proc = _subprocess.run(
            [git, "-c", "core.fsmonitor=false",
             "-c", "core.hooksPath=/dev/null",
             "-c", "core.pager=cat",
             "-c", "protocol.allow=never",
             "-c", "credential.helper=",
             "-C", root, "status", "--porcelain"],
            capture_output=True, text=True, timeout=10, env=env)
    except (OSError, _subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    paths = []
    for line in proc.stdout.splitlines():
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path:
            paths.append(path)
    return paths


def _blank_value(value, key=""):
    if isinstance(value, dict):
        return {k: _blank_value(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_blank_value(v, key) for v in value]
    if isinstance(value, str):
        if key in ("type",):
            return value
        return "REPLACE_ME"
    return value


def _past_claim(root, exclude=None):
    """Previous claim.json-shaped file in root, blanked, or None."""
    try:
        names = sorted(_os.listdir(root))
    except OSError:
        return None
    exclude_abs = _os.path.abspath(exclude) if exclude else None
    for name in names:
        low = name.lower()
        if not (low.endswith(".json") and "claim" in low
                and not low.endswith(".schema.json")):
            continue
        path = _os.path.join(root, name)
        if exclude_abs and _os.path.abspath(path) == exclude_abs:
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                data = _json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        checks = data.get("checks")
        if not isinstance(checks, list) or not checks:
            continue
        if not all(isinstance(c, dict) and c.get("type")
                   for c in checks):
            continue
        blanked = {
            "task": "REPLACE_ME: what was done",
            "claim": "REPLACE_ME: what receipt must prove",
            "checks": [_blank_value(c) for c in checks],
        }
        if isinstance(data.get("max_age_seconds"), (int, float)):
            blanked["max_age_seconds"] = data["max_age_seconds"]
        types = [c["type"] for c in checks]
        return name, blanked, types
    return None


def suggest_claim(root=".", exclude=None):
    """Suggest a starter claim from repo signals / past claim.

    Returns (label, claim_dict, reasons): label is a template name
    or "past-claim"; reasons are short human strings naming the
    signals that decided it, so the choice is auditable.
    """
    past = _past_claim(root, exclude=exclude)
    if past is not None:
        name, claim, types = past
        return "past-claim", claim, [
            f"previous claim {name} found; reusing its check "
            f"structure ({', '.join(types)}) with values blanked"]
    files = _repo_files(root)
    changed = set(_changed_files(root))
    scores = {name: 0 for name in TEMPLATE_NAMES}
    reasons = {name: [] for name in TEMPLATE_NAMES}
    for rel in files:
        weight = 3 if rel in changed else 1
        ext = _os.path.splitext(rel)[1].lower()
        low = rel.lower()
        for template, exts in _SIGNAL_EXTS.items():
            if ext in exts:
                scores[template] += weight
        if any(hint in low for hint in _API_HINTS) and \
                ext in _SIGNAL_EXTS["code"] | {".json", ".yaml", ".yml"}:
            scores["api"] += 2 * weight
        if ext in (".md", ".rst", ".txt") and (
                "docs" in low or "report" in low or "readme" in low):
            scores["document"] += weight
        if ext in (".md", ".rst", ".txt", ".bib", ".tex") and any(
                hint in low for hint in _DOC_HINTS):
            scores["document"] += 2 * weight
            if "research/citation/source files present" not in \
                    reasons["document"]:
                reasons["document"].append(
                    "research/citation/source files present")
        if ext in _VISUAL_IMAGE_EXTS and any(
                hint in low for hint in _UI_HINTS):
            scores["web"] += 2 * weight
            if "visual UI/chart/screenshot files present" not in \
                    reasons["web"]:
                reasons["web"].append(
                    "visual UI/chart/screenshot files present")
        if any(hint in low for hint in _ANIMATION_HINTS) and ext in (
                _SIGNAL_EXTS["video"] | _VISUAL_IMAGE_EXTS
                | {".html", ".css", ".js", ".json"}):
            scores["video"] += 2 * weight
            if "animation/storyboard files present" not in \
                    reasons["video"]:
                reasons["video"].append(
                    "animation/storyboard files present")
    if any("test" in _os.path.basename(f).lower() for f in files):
        scores["code"] += 2
        reasons["code"].append("test files present")
    best = max(TEMPLATE_NAMES,
               key=lambda n: (scores[n], -TEMPLATE_NAMES.index(n)))
    if scores[best] == 0:
        best = "code"
        return best, get_template(best), [
            "no strong repo signals; defaulting to code template"]
    exts = sorted({ _os.path.splitext(f)[1].lower() for f in files
                    if _os.path.splitext(f)[1].lower()
                    in _SIGNAL_EXTS.get(best, set())})
    why = reasons[best][:]
    if exts:
        why.append(f"{best} files present ({', '.join(exts[:4])})")
    changed_best = [f for f in changed
                    if _os.path.splitext(f)[1].lower()
                    in _SIGNAL_EXTS.get(best, set())]
    if changed_best:
        why.append(f"changed files match {best} "
                   f"({', '.join(sorted(changed_best)[:3])})")
    if best == "api":
        why.append("api/route/openapi paths present")
    return best, get_template(best), why or [f"{best} signals strongest"]


# --- Template routing gap (lint) ---------------------------------------
# A hand-written claim that already matches a template's shape but
# omits its stronger slots/fields is exactly the skipped-routing
# failure: the agent composed a weaker claim instead of starting
# from init --suggest/--template. Lint names the route and the
# missing pieces compactly. This is structural only -- it never
# opens evidence, and a strong claim (>=90, gated by the caller)
# or a claim matching fewer than three template slots is left
# alone, so bespoke strong proof is not nagged into a template.

_ROUTE_CORE_FIELDS = {
    "file": ("contains", "min_bytes"),
    "text": ("contains", "min_length"),
    "document": ("contains", "min_length"),
    "command": ("stdout_contains", "min_tests_passed"),
    "url": ("expect_status", "contains"),
    "json": ("key", "equals", "contains"),
    "data": ("columns", "min_rows", "column_types"),
    "video": ("width", "height", "not_static"),
    "audio": ("not_silent", "min_lufs", "max_lufs"),
    "video-score": ("min_score",),
    "image": ("not_blank", "min_width", "min_height"),
    "screenshot": ("not_blank", "require_text", "no_console_errors"),
    "git": ("clean", "contains_commit"),
}


def _route_core(check):
    fields = _ROUTE_CORE_FIELDS.get(check.get("type"), ())
    return tuple(f for f in fields if f in check)


def template_route_gap(checks):
    """Best template this claim resembles but is weaker than.

    Returns {"template", "missing", "matched", "slots"} or None.
    `missing` is a compact list of slot labels ("command" for an
    absent slot, "command:min_tests_passed" for a present check
    missing core template fields), capped at four. OPT-IN and
    delete-if-not-applicable template checks are not required
    slots. A gap needs >=3 matched slots and >=2 missing pieces,
    so small or unrelated claims never route-warn.
    """
    checks = [c for c in checks if isinstance(c, dict)]
    if len(checks) < 3:
        return None
    # A template's defining check type must be present: generic
    # file/text/command slots alone do not make a notes claim a
    # weaker data claim (or a data claim a weaker document one).
    _DEFINING = {
        "code": {"command"},
        "video": {"video", "video-score"},
        "web": {"url", "screenshot"},
        "api": {"url", "json"},
        "document": {"document"},
        "data": {"data"},
    }
    _present = {c.get("type") for c in checks}
    # Fields a sibling check on the same artifact already covers
    # are not missing: text contains the header the file slot
    # wanted, a file size floor is the text length floor.
    _EQUIV = {"contains": ("contains",),
              "min_length": ("min_length", "min_bytes", "min_words"),
              "min_bytes": ("min_bytes", "min_length")}
    def _covered_elsewhere(slot, field):
        equiv = _EQUIV.get(field, (field,))
        # A field present on ANY sibling check of the same type
        # is not missing. Role-split checks legitimately divide
        # the template's fields: the test command carries
        # min_tests_passed, the entry command stdout_contains.
        # Demanding both on the one matched check named fields
        # the claim already had, and a weak agent looped
        # re-setting them / re-initing instead of proceeding
        # (R2 gate run 1). Strength still scores each check on
        # its own fields; this warning only routes.
        if any(c.get("type") == slot["type"]
               and any(f in c for f in equiv) for c in checks):
            return True
        path = None
        for c in checks:
            if c.get("type") == slot["type"] and c.get("path"):
                path = c["path"]
                break
        if not path:
            return False
        return any(c.get("path") == path
                   and any(f in c for f in equiv)
                   for c in checks)
    best = None
    for name in TEMPLATE_NAMES:
        if not (_DEFINING.get(name, set()) & _present):
            continue
        # Code is the generic fallback route: a document/data
        # check defines the task type, so a report/dataset claim
        # with a recount command is not a weaker code claim.
        if name == "code" and _present & {"document", "data"}:
            continue
        slots = [c for c in _TEMPLATES[name]["checks"]
                 if not str(c.get("name", "")).startswith("OPT-IN")
                 # README-numbers consistent_values slot: delete
                 # only when no number repeats, so routing must
                 # not demand it of every code/data claim.
                 and not str(c.get("name", "")).startswith(
                     "README numbers agree")
                 # Words command beside the anchor recount is
                 # redundant length evidence, not a route slot.
                 and not str(c.get("name", "")).startswith(
                     "words >= bar")
                 and "delete this" not in
                 str(c.get("name", "")).lower()
                 and "delete if" not in
                 str(c.get("name", "")).lower()]
        used = set()
        matched = 0
        missing = []
        gap = 0
        field_gap = 0
        for slot in slots:
            core = _route_core(slot)
            candidates = [
                (len(set(core) & set(_route_core(c))), i)
                for i, c in enumerate(checks)
                if i not in used and c.get("type") == slot["type"]]
            if not candidates:
                if slot["type"] not in missing:
                    missing.append(slot["type"])
                gap += 1
                continue
            overlap, index = max(candidates)
            used.add(index)
            matched += 1
            absent = [f for f in core
                      if f not in _route_core(checks[index])
                      and not _covered_elsewhere(slot, f)]
            # json equals/contains are alternatives, not both owed.
            if slot["type"] == "json" and (
                    "equals" in checks[index]
                    or "contains" in checks[index]):
                absent = [f for f in absent
                          if f not in ("equals", "contains")]
            if absent:
                label = slot["type"] + ":" + "+".join(absent)
                if label not in missing:
                    missing.append(label)
                gap += len(absent)
                field_gap += len(absent)
        if matched >= 3 and gap < 2:
            return None  # already template-strength somewhere
        # Absent slots alone can be redundant template padding
        # (file/text beside a real data check); a present check
        # missing core fields is the skipped-routing signal.
        if matched < 3 or gap < 2 or not field_gap:
            continue
        rank = (matched, matched / max(len(slots), 1), -gap)
        if best is None or rank > best[0]:
            best = (rank, {"template": name,
                           "missing": missing[:4],
                           "matched": matched,
                           "slots": len(slots)})
    return best[1] if best else None
