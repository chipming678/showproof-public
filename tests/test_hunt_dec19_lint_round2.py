"""Dec 19 bug hunt round 2: lint warnings for other-agent shapes.

Exposed shapes this pins shut: task-only and claim-only claims
linting clean (the parser copies claim into task, masking the
missing field), a lint-clean 50-79 claim failing the skill's
`check --min-strength 80` final gate with no lint warning,
REPLACE_ME left in task/claim/agent while every check was
filled, all-generic needles ("success", stdout "passed" with
no test count, require_text "Home") past the stock/short
warnings, and consistent_values single-file entries respelled
as two paths ("README.md" + "./README.md", or the document
itself as "./report.md"). Template shapes stay clean: stdout
"passed" beside a real min_tests_passed, "assert" beside a
specific test needle, and a generic needle beside a specific
expect_headers pin.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

STRONG = [
    {"type": "file", "path": "src/app.py", "min_bytes": 800,
     "contains": "def compute_invoice_total(items, tax_rate):"},
    {"type": "command",
     "command": "python3 -m unittest discover -s tests",
     "min_tests_passed": 42, "max_tests_skipped": 0,
     "stdout_contains": "Ran 42 tests in"},
    {"type": "file", "path": "tests/test_app.py", "min_bytes": 400,
     "sha256": "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499",
     "contains": "assert compute_invoice_total(items, 0.1) == 110"},
    {"type": "git", "path": ".", "clean": True, "branch": "main",
     "contains_commit": "9f2c41ab7e03d5f81a6c2b4907de13f5a8c6b201",
     "changed_files_max": 5},
]


def _lint(data):
    data.setdefault("checks", STRONG)
    data.setdefault("max_age_seconds", 86400)
    return lint_claim(parse_claim(data))


def _messages(warnings):
    return " | ".join(w["message"] for w in warnings)


def test_strong_both_fields_claim_is_clean():
    warnings = _lint({"task": "Add invoice totals",
                      "claim": "Invoice totals compute with tax"})
    assert warnings == [], warnings


def test_task_only_and_claim_only_warn():
    task_only = _lint({"task": "Add invoice totals"})
    assert "task-only" in _messages(task_only), task_only
    claim_only = _lint({"claim": "Invoice totals compute with tax"})
    assert "claim-only" in _messages(claim_only), claim_only
    neither = _lint({})
    assert "no task/claim text" in _messages(neither), neither


def test_under_80_warns_about_the_final_gate():
    # Two decent checks, strength in the 50s-70s: lint used to
    # stay silent, then `check --min-strength 80` failed it.
    data = {"task": "Add invoice totals",
            "claim": "Invoice totals compute with tax",
            "max_age_seconds": 86400, "checks": STRONG[:2]}
    claim = parse_claim(data)
    score = proof_strength(claim)["score"]
    assert 50 <= score < 80, score
    messages = _messages(lint_claim(claim))
    assert "--min-strength 80" in messages, messages
    # At/over the gate there is no gate warning.
    strong = _messages(_lint({"task": "Add invoice totals",
                              "claim": "Invoice totals compute"}))
    assert "--min-strength 80" not in strong, strong


def test_replace_me_in_top_level_text_is_an_error():
    for field in ("task", "claim", "agent"):
        data = {"task": "Add invoice totals",
                "claim": "Invoice totals compute with tax",
                field: "REPLACE_ME: fill this in"}
        warnings = _lint(data)
        errors = [w for w in warnings if w["level"] == "error"]
        assert any(field in w["message"]
                   and "REPLACE_ME" in w["message"]
                   for w in errors), (field, warnings)
    # Claim-only REPLACE_ME names claim once, not task+claim.
    warnings = _lint({"claim": "REPLACE_ME: what receipt proves"})
    errors = [w for w in warnings if w["level"] == "error"]
    assert len(errors) == 1 and "claim" in errors[0]["message"], errors


def test_unfilled_templates_name_the_task_placeholder():
    for name in TEMPLATE_NAMES:
        claim = parse_claim(get_template(name))
        errors = [w["message"] for w in lint_claim(claim)
                  if w["level"] == "error"]
        assert any(m.startswith("task still contains a REPLACE_ME")
                   for m in errors), (name, errors)


def test_all_generic_needles_warn():
    for needle in ("success", "passed", "function",
                   "status: success"):
        warnings = _lint({
            "task": "Add invoice totals",
            "claim": "Invoice totals compute with tax",
            "checks": [dict(STRONG[0], contains=needle)]
            + STRONG[1:]})
        assert "generic words only" in _messages(warnings), \
            (needle, warnings)
    # stdout "passed" with no test count behind it.
    warnings = _lint({
        "task": "Fix the bug", "claim": "Bug is fixed",
        "checks": [STRONG[0],
                   {"type": "command",
                    "command": "python3 -m pytest -q",
                    "stdout_contains": "passed"}] + STRONG[2:]})
    assert "generic words only" in _messages(warnings), warnings
    # Screenshot require_text page furniture.
    warnings = _lint({
        "task": "Build the landing page UI",
        "claim": "Landing page renders",
        "checks": [{"type": "screenshot",
                    "url": "https://app.acme.com/",
                    "path": "shot.png", "min_width": 1280,
                    "min_height": 800,
                    "require_text": ["Home", "About"],
                    "no_console_errors": True,
                    "no_horizontal_overflow": True,
                    "max_empty_band_ratio": 0.2,
                    "no_edge_clipping": True}] + STRONG[1:]})
    assert "generic words only" in _messages(warnings), warnings
    # JSON contains success.
    warnings = _lint({
        "task": "Add the API endpoint",
        "claim": "Endpoint returns the invoice",
        "checks": [{"type": "json", "path": "out.json",
                    "contains": "success"}] + STRONG[1:]})
    assert "generic words only" in _messages(warnings), warnings


def test_template_needle_shapes_stay_clean():
    # stdout "passed" beside a real test count (code template).
    warnings = _lint({
        "task": "Fix the bug", "claim": "Bug is fixed",
        "checks": [STRONG[0],
                   {"type": "command",
                    "command": "python3 -m pytest -q",
                    "min_tests_passed": 42, "max_tests_skipped": 0,
                    "stdout_contains": "passed"}] + STRONG[2:]})
    assert "generic words only" not in _messages(warnings), warnings
    # "assert" beside a specific test needle (code template).
    warnings = _lint({
        "task": "Add invoice totals",
        "claim": "Invoice totals compute with tax",
        "checks": [STRONG[0], STRONG[1],
                   dict(STRONG[2], contains=[
                       "assert compute_invoice_total(items, 0.1)"
                       " == 110", "assert"]),
                   STRONG[3]]})
    assert "generic words only" not in _messages(warnings), warnings
    # Generic body needle beside a specific header pin.
    warnings = _lint({
        "task": "Deploy the endpoint",
        "claim": "Endpoint live with shipped version header",
        "checks": [{"type": "url",
                    "url": "https://app.acme.com/health",
                    "expect_status": 200,
                    "contains": '"status": "ok"',
                    "expect_headers": {"x-app-version": "1.2.3"}}]
        + STRONG[1:]})
    assert "generic words only" not in _messages(warnings), warnings
    # A distinctive short needle is not generic.
    warnings = _lint({
        "task": "Add invoice totals",
        "claim": "Invoice totals compute with tax",
        "checks": [dict(STRONG[0], contains="def export_csv")]
        + STRONG[1:]})
    assert "generic words only" not in _messages(warnings), warnings


def _doc(files):
    return {"type": "document", "path": "report.md",
            "min_length": 2000,
            "contains": "Revenue grew because churn fell "
                        "sharply in March",
            "consistent_values": [
                {"label": "total revenue", "value": 139820,
                 "files": files}]}


def test_consistent_values_respelled_single_file_warns():
    for files in (["README.md"],
                  ["README.md", "./README.md"],
                  ["./report.md", "README.md"]):
        warnings = _lint({
            "task": "Write the report",
            "claim": "Report numbers match the source",
            "checks": [_doc(files)] + STRONG[1:]})
        assert "single-file" in _messages(warnings), \
            (files, warnings)
    # Source plus README is the real shape: no warning.
    warnings = _lint({
        "task": "Write the report",
        "claim": "Report numbers match the source",
        "checks": [_doc(["data/results.csv", "README.md"])]
        + STRONG[1:]})
    assert "single-file" not in _messages(warnings), warnings
