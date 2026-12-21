"""Loop cycle 53 (fresh-eyes UX): first-time-user friction.

Walked the README golden path and the error paths as a new user:
- missing-evidence paths under a dot-directory (.github/.showproof/
  .venv) were mangled in receipts ("proj.github/x"),
- typo'd type/field/top-level names listed valid names but never
  suggested the likely intent, and a claim whose checks hid under
  "chekcs:" only reported the missing field,
- a check with no "type" said "unknown check type None",
- explain ended with a "<claim file>" placeholder instead of the
  copy-pasteable command, lint counted [error] lines as warnings,
- --help had no examples and several flags/positionals had no help
  text or shown defaults at all.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.cli import build_parser  # noqa: E402
from showproof.explain import explain_text, lint_claim, lint_text  # noqa: E402
from showproof.report import redact_text  # noqa: E402

FILE = {"type": "file", "path": "out.txt", "min_bytes": 10,
        "contains": "real expected content"}


def _claim(checks, **extra):
    data = {"task": "fresh eyes", "checks": checks}
    data.update(extra)
    return data


# ------------------------------------------------- dot-dir path display --

def test_redact_text_dot_directory_segments_not_mangled(tmp_path,
                                                        monkeypatch):
    work = tmp_path / "proj"
    (work / ".github").mkdir(parents=True)
    monkeypatch.chdir(work)
    inside = work / ".github" / "workflows" / "ci.yml"
    outside = tmp_path / ".showproof" / "history.jsonl"
    text = redact_text(f"missing: {inside}; also {outside}; "
                       "docs https://example.com/.well-known/x, "
                       "ratio 1/2, and/or either, </b>, /^# /")
    assert "missing: .github/workflows/ci.yml" in text
    assert "also history.jsonl" in text
    assert "proj.github" not in text
    assert str(tmp_path) not in text
    # Prose/URL shapes the segment charset exists to protect.
    assert "https://example.com/.well-known/x" in text
    assert "1/2" in text and "and/or" in text
    assert "</b>" in text and "/^# /" in text


# ------------------------------------------------------- did-you-mean --

def test_unknown_check_type_suggests_near_miss():
    with pytest.raises(ClaimError, match=r"did you mean 'file'"):
        parse_claim(_claim([{"type": "fiel", "path": "x"}]))


def test_unknown_check_field_suggests_near_miss():
    with pytest.raises(ClaimError, match=r"pth \(did you mean 'path'\?\)"):
        parse_claim(_claim([{"type": "file", "pth": "x"}]))
    with pytest.raises(ClaimError, match=r"did you mean 'min_bytes'"):
        parse_claim(_claim([{"type": "file", "path": "x",
                             "min_byte": 5}]))


def test_unknown_top_level_suggests_and_names_typo_without_checks():
    # No valid "checks" at all: the typo itself must be named, not
    # just the field it failed to spell.
    with pytest.raises(ClaimError,
                       match=r"chekcs \(did you mean 'checks'\?\)"):
        parse_claim({"task": "x", "chekcs": [FILE]})


def test_far_off_names_get_no_suggestion_but_still_error():
    with pytest.raises(ClaimError) as exc:
        parse_claim(_claim([{"type": "file", "path": "x",
                             "zzzzzz": 1}]))
    assert "unknown field" in str(exc.value)
    assert "did you mean" not in str(exc.value)


def test_missing_check_type_says_missing_not_none():
    with pytest.raises(ClaimError, match="missing required field 'type'"):
        parse_claim(_claim([{"path": "x"}]))


# --------------------------------------------------- explain / lint --

def test_explain_ends_with_copy_pasteable_check_command(tmp_path,
                                                        monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = parse_claim(_claim([FILE]))
    claim.source_path = "my claim.json"
    text = explain_text(claim)
    assert "showproof check 'my claim.json'" in text
    assert "<claim file>" not in text


def test_lint_header_counts_errors_as_errors():
    claim = parse_claim(_claim([
        {"type": "file", "path": "REPLACE_ME/out.txt",
         "min_bytes": 100, "contains": "REPLACE_ME_TEXT"}]))
    warnings = lint_claim(claim)
    assert any(w["level"] == "error" for w in warnings)
    header = lint_text(claim, warnings).splitlines()[0]
    errors = sum(1 for w in warnings if w["level"] == "error")
    assert header.startswith(f"lint: {errors} error(s)")


# ------------------------------------------------------------- --help --

def _subparsers(parser):
    for action in parser._actions:
        if action.choices and isinstance(action.choices, dict):
            return action.choices
    return {}


def test_every_flag_and_positional_has_help_text():
    parser = build_parser()
    parsers = {"showproof": parser, **_subparsers(parser)}
    missing = []
    for name, sub in parsers.items():
        for action in sub._actions:
            if action.dest in ("help", "command"):
                continue
            if not (action.help or "").strip():
                missing.append(f"{name}: {action.dest}")
    assert missing == []


def test_help_shows_examples_exit_codes_and_defaults(capsys):
    parser = build_parser()
    top = parser.format_help()
    assert "examples:" in top
    assert "showproof check claim.json" in top
    assert "exit codes: 0 PASS, 1 FAIL" in top
    subs = _subparsers(parser)
    assert "examples:" in subs["check"].format_help()
    assert "exit codes: 0 PASS, 1 FAIL" in subs["check"].format_help()
    init_help = subs["init"].format_help()
    assert "examples:" in init_help
    assert "default claim.json" in init_help
    assert "--force" in init_help and "overwrite" in init_help
