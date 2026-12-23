"""Loop 93: lint/explain/strength DoS + correctness round 4.

Flagged: lint on 2000 checks x 1000 needles hung >90s (strength
pairwise needle work; per-field caps existed but no total cap),
explain 200x100 took 1.0s. Root fixes pinned here:

- claim validation caps total needles at 20,000 across all
  checks/fields (a validation error, not a lint warning: the
  claim itself is the denial of service), merged includes
  included, MCP builtin fallback at parity;
- strength needle credit is budgeted (credited needles, gram
  entries, candidate-scan chars) with an honest truncation
  suggestion -- past the budget needles earn 0, so stuffing
  can only lower the score;
- lint substring/contradiction scans settle on gram counts
  instead of pairwise/haystack searches, with a verification
  budget whose exhaustion is reported;
- explain truncates needle listings, task/name display, and
  escapes bidi controls instead of echoing them.

Correctness hunt: placeholder respellings (replace-me) evaded
the weak cap, absolute-vs-relative spellings of one artifact
scored as independent proof, HEAD contains earned specificity
for a body that cannot exist, screenshot expect_status earned
points with nothing probing it, and known token shapes
(sk_live_, AIza, glpat-, npm_, pypi-) echoed through explain
with no lint warning. Honest anchors unchanged at the time;
settled later: filled-code anchor 89 -> 91 (loop-103 added
changed_files_max to the code template) and bidi check
names/tasks are rejected at load (loop-100), with explain/lint
escaping kept as defense in depth for raw Claims; metadata/name
length caps at parse (loop-146: 4,096/1,024) likewise supersede
feeding 100k names/tasks to explain, whose display truncation
now pins at max-legal lengths (loop-152 settle).
"""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import strength
from showproof.claim import Claim, ClaimError, load_claim, parse_claim
from showproof.explain import explain_claim, explain_text, lint_claim
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")
STRONG = {"type": "file", "path": "a.txt", "min_bytes": 500,
          "contains": "specific content here"}
TESTS = {"type": "command", "command": "pytest -q",
         "min_tests_passed": 20}


def _claim(checks, **kw):
    data = {"task": "do the thing", "max_age_seconds": 3600,
            "checks": checks}
    data.update(kw)
    if "input_lock" not in data:
        _locked = [c["path"] for c in checks
                   if isinstance(c, dict)
                   and isinstance(c.get("path"), str)
                   and ("test_" in c["path"]
                        or "/tests/" in c["path"])]
        if _locked:
            data["input_lock"] = {
                "manifest_env": "SHOWPROOF_INPUT_LOCK",
                "manifest_sha256": "b" * 64, "inputs": _locked}
    return parse_claim(data)


def _messages(warnings):
    return " | ".join(w["message"] for w in warnings)


def _stuffed(n_checks, n_needles):
    return [{"type": "text", "path": f"f{i}.txt",
             "contains": [f"needle-{i}-{j}-specific-text"
                          for j in range(n_needles)]}
            for i in range(n_checks)]


# ------------------------------------------------------- total cap --

def test_total_needles_cap_is_validation_error():
    with pytest.raises(ClaimError, match="total-needles cap"):
        _claim(_stuffed(21, 1000))
    # Exactly at the cap is a (huge but) valid claim.
    claim = _claim(_stuffed(20, 1000))
    assert len(claim.checks) == 20
    # Absence fields count too.
    checks = _stuffed(11, 1000)
    for check in checks:
        check["not_contains"] = [f"absent-{j}" for j in range(1000)]
    with pytest.raises(ClaimError, match="total-needles cap"):
        _claim(checks)


def test_total_needles_cap_covers_merged_includes(tmp_path):
    suite = {"task": "suite", "checks": _stuffed(15, 1000)}
    (tmp_path / "suite.json").write_text(json.dumps(suite))
    root = {"task": "root", "include": ["suite.json"],
            "checks": _stuffed(6, 1000)}
    (tmp_path / "root.json").write_text(json.dumps(root))
    with pytest.raises(ClaimError, match="total-needles cap"):
        load_claim(str(tmp_path / "root.json"))


def test_mcp_builtin_total_needles_parity():
    from showproof.mcp import _builtin_claim_error
    claim = {"task": "t", "checks": _stuffed(21, 1000)}
    assert "total-needles cap" in _builtin_claim_error(claim)
    claim = {"task": "t", "checks": _stuffed(20, 1000)}
    assert _builtin_claim_error(claim) is None


# --------------------------------------------------- strength budget --

def test_strength_raw_stuffed_claim_truncates_honestly():
    # Raw dict bypassing validation: 200 x 1000 needles. Past
    # the credited-needle budget, needles earn 0 and the
    # result says so instead of hanging or silently scoring.
    raw = {"task": "t", "max_age_seconds": 3600,
           "checks": _stuffed(200, 1000)}
    result = proof_strength(raw)
    assert any("needle credit truncated" in s
               for s in result["suggestions"])
    # At-cap claim scores the same: stuffing past the budget
    # bought nothing.
    at_cap = {"task": "t", "max_age_seconds": 3600,
              "checks": _stuffed(20, 1000)}
    assert result["score"] == proof_strength(at_cap)["score"]


def test_registry_budgets_are_conservative(monkeypatch):
    check = {"type": "file", "path": "a.txt"}
    monkeypatch.setattr(strength, "_MAX_CREDITED_NEEDLES", 3)
    registry = strength._NeedleRegistry()
    points = [registry.points(check, f"specific needle {i} here")
              for i in range(6)]
    assert points[3:] == [0.0, 0.0, 0.0]
    assert registry.truncated

    monkeypatch.setattr(strength, "_MAX_CREDITED_NEEDLES", 20000)
    monkeypatch.setattr(strength, "_MAX_GRAM_ENTRIES", 10)
    registry = strength._NeedleRegistry()
    registry.points(check, "a specific long needle here")
    assert registry.truncated
    assert registry.points(
        check, "another specific needle") == 0.0

    monkeypatch.setattr(strength, "_MAX_GRAM_ENTRIES", 10 ** 9)
    monkeypatch.setattr(strength, "_MAX_CANDIDATE_CHARS", 1)
    registry = strength._NeedleRegistry()
    registry.points(check, "alpha beta gamma delta epsilon")
    # Substring query whose candidate scan exceeds the budget:
    # conservative 0, never an unverified full credit.
    assert registry.points(check, "beta gamma") == 0.0
    assert registry.truncated


def test_lint_raw_stuffed_claim_truncates_honestly():
    claim = Claim(task="t", claim="c", max_age_seconds=3600,
                  checks=_stuffed(200, 1000))
    warnings = lint_claim(claim)
    assert "per-needle lint is truncated" in _messages(warnings)


def test_explain_needle_listing_is_bounded():
    claim = _claim(_stuffed(2, 1000))
    info = explain_claim(claim)
    for entry in info["checks"]:
        assert len(entry["will_verify"]) <= 31
        assert len(entry["could_fail"]) <= 31
        assert "more needles" in entry["will_verify"][-1]


# ------------------------------------------------- gaming / accuracy --

@pytest.mark.parametrize("placeholder", [
    "REPLACE_ME", "replace_me", "Replace-Me", "REPLACE ME",
    "replace_me_function_name"])
def test_placeholder_respellings_stay_capped(placeholder):
    claim = _claim([
        {"type": "text", "path": "a.txt",
         "contains": [placeholder + " specific long needle"]},
        TESTS])
    result = proof_strength(claim)
    assert result["score"] < 50, result
    warnings = lint_claim(claim, strength=result)
    assert any(w["level"] == "error" for w in warnings)


def test_absolute_and_relative_spellings_are_one_artifact(tmp_path):
    base = [{"type": "text", "path": "a.txt",
             "contains": ["alpha specific needle one"]}, TESTS]
    one = proof_strength(Claim(
        task="t", checks=base, max_age_seconds=3600,
        base_dir=str(tmp_path)))
    for spelling in ("./a.txt", "sub/../a.txt",
                     str(tmp_path / "a.txt")):
        dup = proof_strength(Claim(
            task="t", max_age_seconds=3600,
            base_dir=str(tmp_path),
            checks=base + [{"type": "text", "path": spelling,
                            "contains": [
                                "beta specific needle two"]}]))
        # Same artifact, second assertion: near-duplicate
        # credit only, never a second independent group.
        assert dup["score"] <= one["score"] + 1, (spelling, dup)


def test_head_contains_earns_nothing_and_lint_warns():
    claim = _claim([
        {"type": "url", "url": "https://example.com",
         "method": "HEAD", "contains": ["specific page needle"]},
        TESTS])
    assert "HEAD request with contains" in _messages(
        lint_claim(claim))
    get = _claim([
        {"type": "url", "url": "https://example.com",
         "method": "GET", "contains": ["specific page needle"]},
        TESTS])
    assert proof_strength(claim)["components"]["specificity"][
        "points"] < proof_strength(get)["components"][
        "specificity"]["points"]


def test_screenshot_expect_status_needs_http_url():
    # Validation rejects this; a raw Claim/dict must not earn
    # specificity or pass lint silently either.
    check = {"type": "screenshot", "path": "s.png",
             "min_width": 1280, "min_height": 800,
             "expect_status": 404}
    claim = Claim(task="t", checks=[check, TESTS],
                  max_age_seconds=3600)
    assert "expect_status with no http(s) url" in _messages(
        lint_claim(claim))
    without = Claim(task="t", max_age_seconds=3600, checks=[
        {k: v for k, v in check.items()
         if k != "expect_status"}, TESTS])
    assert proof_strength(claim)["score"] == \
        proof_strength(without)["score"]


@pytest.mark.parametrize("secret", [
    "sk_" + "live_51H7examplevalue123",
    "AIza" + "SyExampleValue1234567890abc",
    "glpat-" + "ExampleValue123456",
    "npm_" + "ExampleValue1234567890",
    "pypi-" + "AgEIExampleValue123456",
    "password=hunter2x",
])
def test_secret_shapes_warn_and_never_echo(secret):
    claim = _claim([
        {"type": "text", "path": "a.txt", "contains": [secret]},
        TESTS])
    warnings = lint_claim(claim)
    assert "looks like it contains a secret" in _messages(warnings)
    assert secret not in json.dumps(warnings)
    assert secret not in explain_text(claim)
    assert secret not in json.dumps(explain_claim(claim))


def test_bidi_controls_escaped_in_explain_and_lint():
    # Settled (loop-100 claim-parse round): bidi/format controls
    # in check names and claim metadata are now REJECTED at load,
    # a stronger guard than this round's escape-on-display. Pin
    # the rejection, and keep the escaping pin for a raw Claim
    # that bypasses validation (defense in depth: explain/lint
    # must still never echo the control raw).
    checks = [{"type": "text", "path": "a.txt",
               "name": "safe\u202egnp.exe", "contains": ["ok"]}, TESTS]
    with pytest.raises(ClaimError, match="without control"):
        _claim(checks)
    with pytest.raises(ClaimError, match="without control"):
        _claim([{"type": "text", "path": "a.txt",
                 "contains": ["ok"]}, TESTS],
               task="task \u202e spoof")
    claim = Claim(task="task \u202e spoof", checks=checks,
                  max_age_seconds=3600)
    text = explain_text(claim)
    assert "\u202e" not in text
    assert "\\u202e" in text
    assert "\u202e" not in json.dumps(lint_claim(claim))


def test_huge_name_and_task_display_truncated():
    # Settled (loop-146 claim-parse round, loop-152): metadata
    # caps at 4,096 chars and check name at 1,024 (documented in
    # docs/claim-format.md, mirrored as schema maxLength and in
    # the MCP fallback), so the 100k shapes this test originally
    # fed explain are now REJECTED at parse -- the stronger
    # guard, like bidi above. Pin both layers: parse rejection
    # (each field alone, so one cannot hide the other; the error
    # names the cap, never echoes the value), and display
    # truncation still firing at the maximum legal lengths,
    # which remain far past the display limits.
    huge_check = {"type": "text", "path": "a.txt",
                  "name": "N" * 100000, "contains": ["ok"]}
    with pytest.raises(ClaimError, match="'name'.*1024 cap") as exc:
        _claim([huge_check, TESTS])
    assert "N" * 100 not in str(exc.value)
    with pytest.raises(ClaimError, match="'task'.*4096 cap") as exc:
        _claim([{"type": "text", "path": "a.txt",
                 "contains": ["ok"]}, TESTS], task="T" * 100000)
    assert "T" * 100 not in str(exc.value)
    claim = _claim([
        {"type": "text", "path": "a.txt", "name": "N" * 1024,
         "contains": ["ok"]}, TESTS],
        task="T" * 4096, claim="C" * 4096, agent="A" * 4096)
    info = explain_claim(claim)
    assert info["task"] == "T" * 2000 + "…[truncated]"
    assert info["claim"] == "C" * 2000 + "…[truncated]"
    assert info["agent"] == "A" * 2000 + "…[truncated]"
    assert info["checks"][0]["name"] == \
        "N" * 200 + "…[name truncated]"
    warnings = lint_claim(claim)
    assert warnings  # the short "ok" needle warns, named truncated
    for warning in warnings:
        assert len(warning["check"]) < 300
        assert "N" * 300 not in warning["message"]
    assert any(w["check"] == "N" * 200 + "…[name truncated]"
               for w in warnings)
    # Strength never echoes name/task at all, max-legal included.
    scored = json.dumps(proof_strength(claim))
    assert "N" * 300 not in scored and "T" * 300 not in scored


def test_substring_and_contradictory_scans_still_fire_at_scale():
    needles = [f"needle-{j}-specific-text" for j in range(1000)]
    needles.append("needle-7-specific")  # substring of needle-7-…
    checks = [
        {"type": "text", "path": "a.txt", "contains": needles[:1000]},
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 20,
         "stdout_contains": [f"out-{j}-specific" for j in range(500)],
         "stdout_not_contains": ["out-3-specific"]},
        STRONG]
    # Settled (loop297/303): the contradiction is rejected at
    # load now -- and at this scale the rejection itself must
    # not hang (the DoS this round exists for). Lint still
    # names it on a raw Claim bypassing validation.
    with pytest.raises(ClaimError, match="contradicts"):
        _claim(checks)
    claim = Claim(task="do the thing", max_age_seconds=3600,
                  checks=checks)
    messages = _messages(lint_claim(claim))
    assert "contradictory needles" in messages
    claim2 = _claim([
        {"type": "text", "path": "a.txt",
         "contains": needles[:999] + ["needle-7-specific"]},
        TESTS])
    assert "substring needles" in _messages(lint_claim(claim2))


def test_short_needle_warnings_aggregate():
    claim = _claim([
        {"type": "text", "path": "a.txt",
         "contains": [f"x{j}" for j in range(100)],
         "not_contains": [a + b for a in "abcdefghij"
                          for b in "abcdefghij"]},
        TESTS])
    warnings = lint_claim(claim)
    short = [w for w in warnings if "very short" in w["message"]]
    tiny = [w for w in warnings if "1-2 characters" in w["message"]]
    assert len(short) == 1 and "100 contains needles" in \
        short[0]["message"]
    assert len(tiny) == 1


def test_data_format_alias_explained_as_engine_format():
    for raw, shown in (("CSV", "csv"), ("ndjson", "jsonl"),
                       (" csv ", "csv")):
        claim = _claim([
            {"type": "data", "path": "d.csv", "format": raw,
             "min_rows": 100, "columns": ["a", "b"]}, TESTS])
        will = explain_claim(claim)["checks"][0]["will_verify"][0]
        assert f"({shown})" in will, will


def test_lint_json_schema_keys_stable(tmp_path, capsys):
    from showproof.cli import main
    path = tmp_path / "claim.json"
    # Claim text plus a code-template-shaped claim (strength 93):
    # lint-clean, so rc 0 pins the clean-payload shape.
    path.write_text(json.dumps(
        {"task": "t", "claim": "the thing is proven",
         "max_age_seconds": 3600,
         "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                        "manifest_sha256": "b" * 64,
                        "inputs": ["tests/test_module.py"]},
         "checks": [
            {"type": "file", "path": "src/module.py",
             "min_bytes": 500,
             "contains": "def handle_checkout(order_id):",
             "not_contains": "TODO"},
            {"type": "file", "path": "tests/test_module.py",
             "min_bytes": 200, "sha256": "a" * 64,
             "contains": ["test_checkout_total_is_exact",
                          "assert"]},
            {"type": "command",
             "command": "python3 -m pytest tests -q",
             "expect_exit": 0, "stdout_contains": "passed",
             "stdout_not_contains": "Traceback",
             "min_tests_passed": 20, "max_tests_skipped": 0},
            {"type": "command",
             "command": "python3 -m app --checkout-demo",
             "expect_exit": 0,
             "stdout_contains":
                 "checkout total computed correctly"}]}))
    assert main(["lint", str(path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    # next_action: every lint outcome names the one exact next
    # command; clean means interrogate next, check only after.
    assert set(payload) == {"claim", "warnings",
                            "proof_strength", "ok",
                            "next_action"}
    assert payload["next_action"].startswith(
        "showproof interrogate ")
    assert payload["next_action"].endswith(
        "; check only if clean")
    assert set(payload["proof_strength"]) == {
        "score", "grade", "weak", "components", "suggestions",
        "cap"}
    for warning in payload["warnings"]:
        assert set(warning) == {"level", "check", "message"}
    assert payload["warnings"] == []
    assert payload["ok"] is True


def test_honest_anchors_exact():
    demo = proof_strength(load_claim(
        os.path.join(ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 74, junk
    # Settled anchor: code 89 -> 91 in the loop-103 init round,
    # which added changed_files_max: 0 to the code template's git
    # check (a real extra assertion, not score inflation -- the
    # attribution assert below proves removing it returns 89).
    # Other anchors unchanged; raw templates still cap at 49
    # (pinned in test_loop103_init), so no gaming cap moved.
    exact = {"code": 79, "video": 100, "web": 98, "api": 79,
             "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
        if name == "code":
            stripped = json.loads(blob)
            for check in stripped["checks"]:
                check.pop("changed_files_max", None)
            # Lock the filled test file so the unpinned-runner
            # cap does not mask the attribution score.
            stripped["input_lock"] = {
                "manifest_env": "SHOWPROOF_INPUT_LOCK",
                "manifest_sha256": "b" * 64,
                "inputs": ["a realistic filled value here"
                           "/tests/test_module.py"]}
            assert proof_strength(stripped)["score"] == 89
