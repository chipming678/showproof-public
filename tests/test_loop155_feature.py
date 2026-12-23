"""Loop 155 feature: --min-strength proof-strength gate.

Strength was advisory only: a weak "file exists" PASS still exited
0, so CI/agent loops gating on the exit code merged fake proof.
The gate is operator-set (flag / MCP arg / Action input /
pre-commit args), never claim-set: below N the verdict FAILs and
exits 1 even when every check passed, in every receipt format.
"""
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import strength_gate as exported_gate  # noqa: E402
from showproof.cli import main  # noqa: E402
from showproof.history import make_entry  # noqa: E402
from showproof.mcp import TOOLS, _call  # noqa: E402
from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.precommit import main_lint as precommit_lint  # noqa: E402
from showproof.report import (github_summary_md, junit_xml,  # noqa: E402
                              markdown_receipt, sarif_report,
                              summarize, terminal_verdict,
                              write_bundle)
from showproof.strength import (proof_strength, strength_gate,  # noqa: E402
                                validate_min_strength)

ROOT = os.path.join(os.path.dirname(__file__), "..")

WEAK = {"task": "output written", "checks": [
    {"type": "file", "name": "out exists", "path": "out.txt"}]}
PASSING = [{"type": "file", "name": "out exists", "status": "pass",
            "detail": "evidence verified", "evidence": None}]


def _write_claim(d, claim=WEAK, name="claim.json"):
    with open(os.path.join(d, "out.txt"), "w") as fh:
        fh.write("hello world, this is the real output\n")
    path = os.path.join(d, name)
    with open(path, "w") as fh:
        json.dump(claim, fh)
    return path


def _score(claim=WEAK):
    return proof_strength(claim)["score"]


# --- engine -----------------------------------------------------------

def test_gate_boundary_equal_passes_below_fails():
    strength = proof_strength(WEAK)
    assert strength_gate(strength, strength["score"])["passed"]
    assert not strength_gate(
        strength, strength["score"] + 1)["passed"]
    assert strength_gate(strength, 0)["passed"]
    gate = strength_gate(strength, 75)
    assert gate == {"min_strength": 75, "score": strength["score"],
                    "grade": strength["grade"], "passed": False}
    assert exported_gate is strength_gate


@pytest.mark.parametrize("bad", [-1, 101, 75.5, "75", True, None,
                                 float("nan"), float("inf")])
def test_validate_min_strength_rejects_mistyped_gate(bad):
    with pytest.raises(ValueError):
        validate_min_strength(bad)
    assert validate_min_strength(75.0) == 75


def test_summarize_gate_flips_verdict_not_counts():
    summary = summarize(WEAK, PASSING, min_strength=75)
    assert summary["verdict"] == "FAIL"
    assert (summary["passed"], summary["total"]) == (1, 1)
    assert summary["strength_gate"]["passed"] is False
    # No gate: byte-for-byte the old shape (no new key).
    plain = summarize(WEAK, PASSING)
    assert plain["verdict"] == "PASS"
    assert "strength_gate" not in plain
    # Gate met: PASS, gate recorded.
    met = summarize(WEAK, PASSING, min_strength=_score())
    assert met["verdict"] == "PASS"
    assert met["strength_gate"]["passed"] is True


def test_every_emitter_shows_gate_fail():
    text = terminal_verdict(WEAK, PASSING, min_strength=75)
    assert "Verdict: FAIL (1/1 checks passed" in text
    assert "Strength gate: FAIL" in text
    assert "Every check passed, but the proof is too weak" in text
    md = markdown_receipt(WEAK, PASSING, min_strength=75)
    assert "receipt: FAIL" in md and "Strength gate: FAIL" in md
    gh = github_summary_md(WEAK, PASSING, min_strength=75)
    assert "showproof: FAIL" in gh and "Strength gate: FAIL" in gh
    suite = ET.fromstring(junit_xml(WEAK, PASSING, min_strength=75))
    assert suite.get("tests") == "2"
    assert suite.get("failures") == "1"
    names = [c.get("name") for c in suite.iter("testcase")]
    assert any("proof strength gate" in n for n in names)
    sarif = sarif_report(WEAK, PASSING, claim_path="claim.json",
                         min_strength=75)
    run = sarif["runs"][0]
    assert [r["ruleId"] for r in run["results"]] == ["strength-gate"]
    assert run["results"][0]["properties"]["minStrength"] == 75
    # Gate met: junit gate case passes, sarif stays empty.
    suite = ET.fromstring(
        junit_xml(WEAK, PASSING, min_strength=_score()))
    assert suite.get("failures") == "0"
    sarif = sarif_report(WEAK, PASSING, min_strength=_score())
    assert sarif["runs"][0]["results"] == []


def test_bundle_receipts_carry_gate():
    with tempfile.TemporaryDirectory() as d:
        bundle = os.path.join(d, "evidence")
        summary = write_bundle(WEAK, PASSING, bundle,
                               min_strength=75)
        assert summary["verdict"] == "FAIL"
        receipt = json.load(open(os.path.join(bundle,
                                              "receipt.json")))
        assert receipt["strength_gate"]["passed"] is False
        html = open(os.path.join(bundle, "index.html")).read()
        assert "Strength gate: FAIL" in html
        md = open(os.path.join(bundle, "receipt.md")).read()
        assert "Strength gate: FAIL" in md


def test_history_entry_records_gate_verdict():
    entry = make_entry(WEAK, PASSING, claim_path="claim.json",
                       min_strength=75)
    assert entry["verdict"] == "FAIL"
    assert entry["strength_gate"]["min_strength"] == 75
    assert "strength_gate" not in make_entry(WEAK, PASSING)


# --- CLI --------------------------------------------------------------

def test_cli_check_gate_exit_codes(capsys):
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d)
        assert main(["check", claim, "--no-history"]) == 0
        capsys.readouterr()
        assert main(["check", claim, "--no-history",
                     "--min-strength", "75"]) == 1
        out = capsys.readouterr().out
        assert "Verdict: FAIL" in out
        assert main(["check", claim, "--no-history", "--json",
                     "--min-strength", str(_score())]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["verdict"] == "PASS"
        assert payload["strength_gate"]["passed"] is True


@pytest.mark.parametrize("bad", ["101", "-1", "75.5", "abc", "1_0",
                                 "+75", " 75"])
def test_cli_bad_gate_is_usage_error(capsys, bad):
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d)
        with pytest.raises(SystemExit) as exc:
            main(["check", claim, "--min-strength", bad])
        assert exc.value.code == 2


def test_cli_lint_gate_without_running(capsys):
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d)
        assert main(["lint", claim, "--json",
                     "--min-strength", "75"]) == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is False
        assert payload["strength_gate"]["passed"] is False
        assert main(["lint", claim, "--min-strength",
                     str(_score())]) == 1  # warnings still exit 1
        assert "Strength gate: PASS" in capsys.readouterr().out


def test_cli_dry_run_previews_gate_exit_zero(capsys):
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d)
        assert main(["check", claim, "--dry-run",
                     "--min-strength", "75"]) == 0
        out = capsys.readouterr().out
        assert "Strength gate: FAIL" in out
        assert "would FAIL the gate" in out
        assert main(["check", claim, "--dry-run", "--json",
                     "--min-strength", "75"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["verdict"] is None
        assert payload["strength_gate"]["passed"] is False


def test_cli_verify_dir_weakest_claim_gated(capsys):
    with tempfile.TemporaryDirectory() as d:
        _write_claim(d, name="a.claim.json")
        strong = {"task": "output written", "max_age_seconds": 3600,
                  "checks": [
                      {"type": "file", "name": "content pinned",
                       "path": "out.txt", "min_bytes": 10,
                       "contains": "hello world, this is the "
                                   "real output"},
                      {"type": "command", "name": "tests pass",
                       "command": "python3 -m pytest -q tests",
                       "stdout_contains": "passed"}]}
        _write_claim(d, claim=strong, name="b.claim.json")
        assert proof_strength(strong)["score"] > _score()
        # Gate between the two scores: weak claim sinks the dir.
        gate = _score() + 1
        assert main(["verify-dir", d, "--no-history", "--json",
                     "--min-strength", str(gate)]) == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["verdict"] == "FAIL"
        assert payload["strength_gate"]["score"] == _score()
    with tempfile.TemporaryDirectory() as d:
        _write_claim(d, name="a.claim.json")
        _write_claim(d, name="b.claim.json")
        # Gate exactly at the weakest score: every claim clears it.
        assert main(["verify-dir", d, "--no-history",
                     "--min-strength", str(_score())]) == 0


def test_cli_gate_with_no_commands_safe_mode(capsys):
    # Safe mode + gate compose: blocked command FAILs, and the
    # gate line still renders; neither masks the other.
    claim_dict = {"task": "run it", "checks": [
        {"type": "command", "name": "tests",
         "command": "python3 -m pytest -q"}]}
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d, claim=claim_dict)
        assert main(["check", claim, "--no-history",
                     "--no-commands",
                     "--min-strength", "100"]) == 1
        out = capsys.readouterr().out
        assert "blocked by --no-commands" in out
        assert "Strength gate: FAIL" in out


def test_claim_cannot_set_own_gate(capsys):
    # A claim field naming a gate is an unknown field, not a bar
    # the claim lowers for itself.
    claim_dict = dict(WEAK, min_strength=0)
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d, claim=claim_dict)
        assert main(["check", claim, "--no-history"]) == 2


# --- MCP / pre-commit / action / completions --------------------------

def test_mcp_check_and_lint_gate():
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d)
        payload = _call("showproof_check",
                        {"claim_path": claim, "min_strength": 75})
        assert payload["verdict"] == "FAIL"
        assert payload["strength_gate"]["passed"] is False
        payload = _call("showproof_lint",
                        {"claim_path": claim, "min_strength": 75})
        assert payload["ok"] is False
        assert payload["strength_gate"]["min_strength"] == 75
        for bad in (101, -1, 75.5, "75", True):
            with pytest.raises(ValueError):
                _call("showproof_check",
                      {"claim_path": claim, "min_strength": bad})
    schemas = {t["name"]: t["inputSchema"]["properties"]
               for t in TOOLS}
    assert schemas["showproof_check"]["min_strength"]["maximum"] == 100
    assert schemas["showproof_lint"]["min_strength"]["maximum"] == 100
    assert "min_strength" not in schemas["showproof_explain"]


def test_precommit_forwards_gate_both_hooks(capsys):
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d)
        assert precommit_main(["--min-strength", "75", claim]) == 1
        capsys.readouterr()
        assert precommit_main(
            [f"--min-strength={_score()}", claim]) == 0
        capsys.readouterr()
        assert precommit_lint(["--min-strength=75", claim]) == 1
        capsys.readouterr()
        # Value-less gate is a named config error, never eats claim.
        assert precommit_lint(["--min-strength", claim]) == 2
        assert "needs a value" in capsys.readouterr().err


def test_action_and_docs_name_the_gate():
    action = open(os.path.join(ROOT, "action.yml")).read()
    assert "min-strength:" in action
    assert '--min-strength=$MIN_STRENGTH' in action
    for rel in ("README.md", "docs/integrations.md", "docs/faq.md",
                "skills/showproof/recipes/workflow.md", "CHANGELOG.md"):
        assert "min-strength" in open(
            os.path.join(ROOT, rel)).read(), rel


def test_completions_offer_gate_as_number():
    from showproof.cli import build_parser
    from showproof.completions import generate_completion
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, build_parser())
        assert "--min-strength" in script, shell
