"""Trust guard: the agent marking its own homework.

Strength scored how hard the checks are to fake, never whether
they are about the claimed work: a strong generic suite scored
81/strong for a password-reset claim no assertion mentioned.
Claim-term coverage caps near-zero coverage at moderate (74),
lint names the uncovered terms, the receipt non-claims label
the shallow PASS, and explain carries an execution-risk label
for untrusted claims. Check names, absence needles, echo
commands, inline self-carrying text and vendored artifacts do
not cover a term.
"""
import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim
from showproof.explain import explain_claim, explain_text, lint_claim
from showproof.report import compact_summary, summarize
from showproof.strength import (claim_term_coverage, next_best_token,
                                proof_strength, strength_gate,
                                strength_line)

UNRELATED_CHECKS = [
    {"type": "command",
     "name": "password reset email expiry rate limit all work",
     "command": "python3 -m pytest tests/test_app.py -q",
     "min_tests_passed": 20, "max_tests_skipped": 0},
    {"type": "file", "name": "reset", "path": "src/app.py",
     "contains": "def main_handler(request): "
                 "return render_homepage(request)",
     "min_bytes": 2000},
    {"type": "text", "path": "README.md",
     "contains": "Getting started with the application server today",
     "min_words": 50},
]

CLAIM = {
    "task": "Add password reset email with expiry token and "
            "rate limiting for accounts",
    "claim": "Password reset email flow works with expiry and "
             "rate limit",
    "max_age_seconds": 3600,
    "checks": UNRELATED_CHECKS,
}

COVERED_CHECKS = [
    {"type": "command",
     "command": "python3 -m pytest tests/test_password_reset.py "
                "-k 'email or expiry or rate' -q",
     "min_tests_passed": 20, "max_tests_skipped": 0},
    {"type": "file", "path": "src/password_reset.py",
     "contains": "def send_reset_email(account, expiry_token): "
                 "rate_limit(account)",
     "min_bytes": 2000},
    {"type": "text", "path": "README.md",
     "contains": "Password reset email links expire after one hour",
     "min_words": 50},
]


def _with(checks):
    claim = copy.deepcopy(CLAIM)
    claim["checks"] = checks
    # Anchor rule: pin the runner's test files, else cap 79
    # would mask the coverage-cap behaviour under test.
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_password_reset.py",
                   "tests/test_app.py"]}
    return claim


def test_unrelated_strong_checks_cap_moderate():
    strength = proof_strength(CLAIM)
    assert strength["score"] == 74
    assert strength["grade"] == "moderate"
    assert strength["weak"] is False
    assert strength["cap"] == {
        "points": 74, "reason": "claim terms not covered by checks"}
    assert "password" in strength["suggestions"][0]
    assert "reset" in strength["suggestions"][0]
    assert next_best_token(strength).startswith("cover-claim-terms~+")
    assert "capped: claim terms not covered" in strength_line(strength)
    # The shallow PASS cannot clear the final strength gate.
    assert strength_gate(strength, 80)["passed"] is False


def test_covered_claim_stays_strong():
    claim = _with(COVERED_CHECKS)
    coverage = claim_term_coverage(claim)
    assert coverage["ratio"] >= 0.75
    strength = proof_strength(claim)
    assert strength["score"] >= 75
    assert strength["grade"] in ("strong", "excellent")
    assert strength["cap"] is None


def test_names_echo_absence_inline_vendored_do_not_cover():
    gaming = UNRELATED_CHECKS + [
        {"type": "command",
         "command": "echo password reset email expiry token rate limit"},
        {"type": "file", "path": "src/app.py",
         "not_contains": "password reset email expiry token"},
        {"type": "text",
         "text": "password reset email expiry token rate limit flow",
         "contains": "password reset email"},
        {"type": "file",
         "path": "node_modules/password_reset/email.js",
         "contains": "password reset email expiry token rate limit",
         "min_bytes": 2000},
    ]
    claim = _with(gaming)
    assert claim_term_coverage(claim)["ratio"] == 0
    assert proof_strength(claim)["score"] == 74


def test_masked_command_line_does_not_cover():
    checks = copy.deepcopy(UNRELATED_CHECKS)
    checks[0]["command"] = (
        "python3 -m pytest tests/test_password_reset_email.py -q "
        "|| true")
    assert claim_term_coverage(_with(checks))["ratio"] == 0


def test_paraphrase_synonyms_and_stemming_cover():
    claim = {
        "task": "Fix login so sessions survive browser restart "
                "with secure cookies",
        "claim": "Signed-in users stay authenticated after restart",
        "max_age_seconds": 3600,
        "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                       "manifest_sha256": "b" * 64,
                       "inputs": ["tests/test_auth.py"]},
        "checks": [
            {"type": "command",
             "command": "python3 -m pytest tests/test_auth.py "
                        "-k session -q",
             "min_tests_passed": 12, "max_tests_skipped": 0},
            {"type": "file", "path": "src/auth.py",
             "contains": "session_cookie = secure_cookie(restart=True)",
             "min_bytes": 1500},
            {"type": "text", "path": "README.md",
             "contains": "Browser restart keeps the session cookie",
             "min_words": 40},
        ],
    }
    coverage = claim_term_coverage(claim)
    assert coverage is None or coverage["ratio"] >= 0.25
    assert proof_strength(claim)["cap"] is None


def test_scaffold_boilerplate_does_not_manufacture_a_gap(tmp_path):
    # The scaffold's own generated claim text once read "matches
    # measured data spec (slack for re-export; quality gates
    # absolute)": five salient terms no check mentions, so an
    # honest scaffold with a generic task capped at 74 for the
    # tool's wording (loop37 moving video). Generated claim text
    # must only assert what its checks assert; a genuinely
    # unrelated task over the same scaffolded checks still caps.
    from showproof.scaffold import scaffold_from_artifact
    data = tmp_path / "data.csv"
    data.write_text("id,name,score\n" + "".join(
        f"{i},user-{i},{i}\n" for i in range(20)))
    claim = scaffold_from_artifact(
        str(data), claim_path=str(tmp_path / "c.json"),
        task="Did the claimed work")
    strength = proof_strength(claim)
    assert strength["cap"] is None, strength
    assert strength["score"] >= 75, strength
    unrelated = dict(
        claim,
        task="Add password reset email with expiry token and "
             "rate limiting for accounts",
        claim="Password reset email flow works with expiry and "
              "rate limit")
    assert proof_strength(unrelated)["score"] == 74
    assert proof_strength(unrelated)["cap"] == {
        "points": 74, "reason": "claim terms not covered by checks"}


def test_generic_claim_text_is_not_judged():
    claim = {"task": "feature done", "claim": "tests pass",
             "max_age_seconds": 3600,
             "checks": copy.deepcopy(UNRELATED_CHECKS)}
    assert claim_term_coverage(claim) is None
    assert proof_strength(claim)["score"] >= 75


def test_quarter_coverage_is_the_boundary():
    one = copy.deepcopy(UNRELATED_CHECKS)
    one[1]["path"] = "src/password.py"
    assert claim_term_coverage(_with(one))["ratio"] == 0.125
    assert proof_strength(_with(one))["score"] == 74
    two = copy.deepcopy(one)
    two[1]["contains"] = "def reset_handler(request): return ok(request)"
    assert claim_term_coverage(_with(two))["ratio"] == 0.25
    assert proof_strength(_with(two))["cap"] is None


def test_lint_names_uncovered_terms():
    warnings = [w["message"] for w in lint_claim(parse_claim(CLAIM))]
    hits = [m for m in warnings if "key terms" in m]
    assert len(hits) == 1
    assert "password" in hits[0] and "cannot exceed 74" in hits[0]
    covered = [w["message"] for w in
               lint_claim(parse_claim(_with(COVERED_CHECKS)))]
    assert not any("key terms" in m for m in covered)


def test_receipt_labels_shallow_pass():
    results = [{"type": c["type"], "name": f"check-{i}",
                "status": "pass", "detail": "ok", "evidence": {}}
               for i, c in enumerate(UNRELATED_CHECKS)]
    summary = summarize(copy.deepcopy(CLAIM), results)
    assert summary["verdict"] == "PASS"
    assert summary["proof_strength"]["score"] == 74
    assert summary["proof_strength"]["grade"] == "moderate"
    assert summary["proof_strength"]["cap"]["reason"] == \
        "claim terms not covered by checks"
    non_claims = " ".join(summary["non_claims"])
    assert "No check mentions the claimed work's key terms" \
        in non_claims
    assert "password" in non_claims
    compact = compact_summary(copy.deepcopy(CLAIM), results)
    # Compact carries the cap reason + exact fix (prove-loop
    # fix): a capped score must not read as merely weak.
    assert compact["proof_strength"]["score"] == 74
    assert compact["proof_strength"]["grade"] == "moderate"
    assert compact["proof_strength"]["cap"]["points"] == 74
    assert compact["proof_strength"]["cap"]["reason"] == \
        "claim terms not covered by checks"
    assert "assert on the claimed work itself" in \
        compact["proof_strength"]["cap"]["fix"]


def test_receipt_labels_shallow_pass_below_cap():
    # Regression: the label keyed on the strength cap, but a
    # light-shaped claim scoring 50-74 is never capped (cap only
    # lowers scores above 74), so a 0/5-terms PASS went unnamed.
    # The coverage gap itself must emit the non-claim.
    claim = {
        "task": "Add password reset email expiry token",
        "claim": "Password reset email expiry works",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "src/app.py",
             "contains": "def main_handler(request): "
                         "return render_homepage(request)",
             "not_contains": ["TODO"], "min_bytes": 2000},
            {"type": "command",
             "command": "python3 -m pytest tests/test_app.py -q",
             "expect_exit": 0, "min_tests_passed": 20,
             "max_tests_skipped": 0},
        ],
    }
    coverage = claim_term_coverage(claim)
    assert coverage["ratio"] == 0
    assert len(coverage["terms"]) == 5
    strength = proof_strength(claim)
    assert 50 <= strength["score"] <= 74
    assert strength["cap"] is None  # below cap: nothing to lower
    results = [{"type": c["type"], "name": f"check-{i}",
                "status": "pass", "detail": "ok", "evidence": {}}
               for i, c in enumerate(claim["checks"])]
    summary = summarize(copy.deepcopy(claim), results)
    assert summary["verdict"] == "PASS"
    non_claims = " ".join(summary["non_claims"])
    assert "No check mentions the claimed work's key terms" \
        in non_claims
    assert "password" in non_claims


def test_path_terms_judged_but_never_named():
    # A local path in the task tokenizes into salient terms
    # (alice/secret/proj); naming them in the non-claim, lint
    # warning or strength suggestion would re-leak what
    # redaction removed from the task. They still count toward
    # the coverage gap/cap -- only the naming is filtered.
    for leak in ("path=/home/alice/secret-proj/x.txt",
                 "</home/alice/secret-proj/x.txt>"):
        claim = {"task": f"prove {leak}", "checks": []}
        coverage = claim_term_coverage(claim)
        assert coverage["ratio"] == 0
        named = (coverage["terms"] + coverage["covered"]
                 + coverage["uncovered"])
        assert "alice" not in named
        assert "secret" not in named
        assert "proj" not in named
        results = [{"type": "file", "name": "c", "status": "pass",
                    "detail": "ok", "evidence": {}}]
        summary = summarize(copy.deepcopy(claim), results)
        non_claims = " ".join(summary["non_claims"])
        assert "No check mentions the claimed work's key terms" \
            in non_claims
        assert "alice" not in non_claims
        assert "secret" not in non_claims
    # Prose terms beside a path are still named; path terms
    # beside them are not, and the cap still applies.
    claim = _with(copy.deepcopy(UNRELATED_CHECKS))
    claim["task"] = ("Add password reset email expiry token "
                     "in /home/alice/secret-proj/app.py")
    claim["claim"] = "Password reset email expiry works"
    coverage = claim_term_coverage(claim)
    assert "password" in coverage["uncovered"]
    assert "alice" not in coverage["uncovered"]
    assert "secret" not in coverage["uncovered"]
    strength = proof_strength(claim)
    assert strength["score"] == 74
    assert "alice" not in " ".join(strength["suggestions"])
    warnings = [w["message"]
                for w in lint_claim(parse_claim(claim))]
    hits = [m for m in warnings if "key terms" in m]
    assert len(hits) == 1
    assert "password" in hits[0] and "alice" not in hits[0]


def test_explain_execution_risk_label():
    info = explain_claim(parse_claim(CLAIM))
    assert info["execution_risk"].startswith("high:")
    assert "--no-commands" in info["execution_risk"]
    assert "Execution risk: high:" in explain_text(parse_claim(CLAIM))

    file_only = {"task": "write notes", "claim": "notes written",
                 "checks": [{"type": "file", "path": "notes.txt",
                             "contains": "hello notes"}]}
    assert "execution_risk" not in explain_claim(
        parse_claim(file_only))

    url_claim = {"task": "deploy page", "claim": "page live",
                 "checks": [{"type": "url",
                             "url": "https://example.org/page",
                             "contains": "hello page"}]}
    assert explain_claim(parse_claim(url_claim))[
        "execution_risk"].startswith("network:")


def _ratio(checks):
    return claim_term_coverage(_with(checks))["ratio"]


def test_label_text_beside_a_real_command_does_not_cover():
    # Audit round: the raw command string was scanned whole, so
    # label text riding beside a real unrelated run covered the
    # claim and lifted the cap to strong.
    for command in (
            "python3 -m pytest tests/test_app.py -q "
            "&& echo password reset email expiry",
            "python3 -m pytest tests/test_app.py -q "
            "# password reset email expiry",
            "python3 -m pytest tests/test_app.py -q "
            "&& : password reset email expiry",
            "PASSWORD_RESET_EMAIL_EXPIRY=1 python3 -m pytest "
            "tests/test_app.py -q",
            "export PASSWORD_RESET_EMAIL_EXPIRY=1 && python3 "
            "-m pytest tests/test_app.py -q",
            "bash -c 'python3 -m pytest tests/test_app.py -q "
            "&& echo password reset email expiry'",
            "python3 -m pytest tests/test_app.py -q --deselect "
            "tests/test_app.py::test_password_reset_email_expiry",
            "python3 -m pytest tests/test_app.py -q "
            "--junitxml=password-reset-email-expiry.xml",
            "python3 -m pytest tests/test_app.py -q "
            "-k 'password or not password'",
            "python3 -m pytest tests/test_app.py -q "
            "&& ! grep -q password src/app.py",
            "python3 -m pytest tests/test_app.py -q "
            "&& grep -v password src/app.py"):
        checks = copy.deepcopy(UNRELATED_CHECKS)
        checks[0]["command"] = command
        assert _ratio(checks) == 0, command
        assert proof_strength(_with(checks))["score"] == 74
    checks = copy.deepcopy(UNRELATED_CHECKS)
    checks[0]["cwd"] = "password/reset/email/expiry"
    assert _ratio(checks) == 0
    # Self-printed output needles are echo in needle clothing.
    checks = copy.deepcopy(UNRELATED_CHECKS)
    checks[0]["command"] = (
        "python3 -m pytest tests/test_app.py -q "
        "&& echo password reset email expiry")
    checks[0]["stdout_contains"] = "password reset"
    assert _ratio(checks) == 0


def test_real_command_assertions_still_cover():
    checks = copy.deepcopy(UNRELATED_CHECKS)
    checks[0]["command"] = (
        "python3 -m pytest tests/test_password_reset.py "
        "-k 'email and expiry' -q")
    assert _ratio(checks) >= 0.5
    checks = copy.deepcopy(UNRELATED_CHECKS)
    checks[0]["command"] = (
        "python3 -m pytest tests/test_app.py -q "
        "&& grep -q 'password reset' src/auth.py")
    assert claim_term_coverage(_with(checks))["covered"] == [
        "password", "reset"]


def test_absence_and_label_fields_do_not_cover():
    gaming = [
        {"type": "file",
         "path": "src/password_reset_email_expiry.py",
         "exists": False},
        {"type": "json", "path": "config.json",
         "key": "password.reset.email.expiry", "exists": False},
        {"type": "url", "url": "https://service.internal/",
         "contains": "service status page",
         "not_expect_headers": ["X-Password-Reset",
                                "X-Email-Expiry"]},
        {"type": "url", "url": "https://service.internal/",
         "contains": "service status page",
         "headers_from_env": {
             "X-A": "PASSWORD_RESET_TOKEN",
             "X-B": "EMAIL_EXPIRY_TOKEN"}},
        {"type": "screenshot", "url": "https://service.internal/",
         "not_blank": True,
         "viewports": [{"name": "password-reset-email-expiry",
                        "width": 800, "height": 600}]},
        {"type": "document", "path": "report.md",
         "contains": "quarterly revenue summary table",
         "consistent_values": [{
             "label": "password reset email expiry",
             "files": ["other.md"], "value": "42"}]},
        {"type": "git", "path": ".", "clean": True,
         "test_guard": {
             "base": "HEAD",
             "reason": "password reset email expiry token"}},
        {"type": "data", "path": "app.db",
         "query": "SELECT 1 -- password reset email expiry",
         "equals": [[1]]},
        # Reserved stock page under a claimant-chosen slug.
        {"type": "url",
         "url": "https://example.com/password-reset-email-expiry",
         "contains": "Example Domain"},
        {"type": "screenshot",
         "url": "https://example.com/password-reset-email-expiry",
         "not_blank": True},
        # Alternation asserts one branch, not every term.
        {"type": "text", "path": "README.md",
         "regex": "password|reset|email|expiry",
         "min_words": 50},
    ]
    for extra in gaming:
        checks = copy.deepcopy(UNRELATED_CHECKS) + [extra]
        assert _ratio(checks) == 0, extra
    # The same shapes asserting presence on a real host cover.
    checks = copy.deepcopy(UNRELATED_CHECKS) + [{
        "type": "url", "url": "https://service.internal/",
        "contains": "service status page",
        "expect_headers": {"X-Password-Reset": "email-expiry"}}]
    assert _ratio(checks) == 0.5


def test_plural_claim_terms_match_singular_checks():
    claim = {
        "task": "Add thumbnail images to chat messages and "
                "package archives for download",
        "claim": "Images render in messages, archives download",
        "max_age_seconds": 3600,
        "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                       "manifest_sha256": "b" * 64,
                       "inputs": ["tests/test_image_message.py"]},
        "checks": [
            {"type": "command",
             "command": "python3 -m pytest "
                        "tests/test_image_message.py -q",
             "min_tests_passed": 20, "max_tests_skipped": 0},
            {"type": "file", "path": "src/image.py",
             "contains": "def render_thumbnail(image): "
                         "return message_attachment(image)",
             "min_bytes": 2000},
            {"type": "archive", "path": "dist/package.zip",
             "contains": ["image.png", "message.txt"]},
        ],
    }
    coverage = claim_term_coverage(claim)
    # images/archives merge into their synonym heads'
    # display terms (thumbnail/package, seen first).
    assert "thumbnail" in coverage["covered"]
    assert "messages" in coverage["covered"]
    assert "package" in coverage["covered"]
    assert coverage["uncovered"] == ["chat", "download"]
    # Cookies/settings/authenticated spellings join too.
    claim = {
        "task": "Persist cookie settings across browser "
                "restart for authenticated sessions",
        "claim": "Cookies and settings survive restart",
        "max_age_seconds": 3600,
        "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                       "manifest_sha256": "b" * 64,
                       "inputs": ["tests/test_auth.py"]},
        "checks": [
            {"type": "command",
             "command": "python3 -m pytest tests/test_auth.py "
                        "-k session -q",
             "min_tests_passed": 20, "max_tests_skipped": 0},
            {"type": "file", "path": "src/auth.py",
             "contains": "session_cookie = "
                         "load_setting(restart=True)",
             "min_bytes": 2000},
            {"type": "text", "path": "README.md",
             "contains": "Browser restart keeps the cookie "
                         "setting",
             "min_words": 40},
        ],
    }
    coverage = claim_term_coverage(claim)
    assert coverage["ratio"] >= 0.5
    assert proof_strength(claim)["cap"] is None


def test_huge_needle_does_not_starve_later_coverage():
    # One multi-MB needle charged the whole corpus budget even
    # though only its first 20k chars are tokenized, so a later
    # genuinely covering check never scanned: false shallow cap.
    checks = [
        {"type": "file", "path": "src/big.py",
         "contains": "x " * 2_100_000, "min_bytes": 2000},
        {"type": "file", "path": "src/password_reset.py",
         "contains": "def send_reset_email(account, "
                     "expiry_token): rate_limit(account)",
         "min_bytes": 2000},
    ]
    assert _ratio(checks) >= 0.75
