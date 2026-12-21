"""DX: mistyped claim filename earns a did-you-mean.

Subcommands, flags and check types already suggested near misses;
the claim path itself -- the first thing a new user types -- only
said "check the path". claim.jso / CLAIM.json next to a real
claim.json now suggest it, on CLI and MCP surfaces alike, while a
genuinely unrelated missing name keeps the old wording.

Run: pytest tests/test_dx_claim_suggestion.py
"""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import _claim_path_error, _nearby_claim_suggestion  # noqa: E402


@pytest.fixture()
def claim_dir(tmp_path):
    (tmp_path / "claim.json").write_text("{}")
    (tmp_path / "notes.txt").write_text("not a claim")
    return tmp_path


def test_typo_suggests_real_claim(claim_dir):
    err = _claim_path_error(str(claim_dir / "claim.jso"))
    assert "did you mean 'claim.json'?" in err
    assert "claim file not found" in err


def test_case_only_typo_suggests_real_claim(claim_dir):
    err = _claim_path_error(str(claim_dir / "CLAIM.json"))
    assert "did you mean 'claim.json'?" in err


def test_wrong_extension_same_stem_suggests(claim_dir):
    err = _claim_path_error(str(claim_dir / "claim.yaml"))
    assert "did you mean 'claim.json'?" in err


def test_unrelated_name_keeps_old_wording(claim_dir):
    err = _claim_path_error(str(claim_dir / "zzzzzz.yaml"))
    assert "did you mean" not in err
    assert "check the path" in err


def test_non_claim_files_are_not_suggested(claim_dir):
    # notes.txt exists but is not claim-shaped; notes.tx must not
    # suggest it.
    assert _nearby_claim_suggestion(str(claim_dir / "notes.tx")) == ""


def test_missing_directory_no_suggestion(tmp_path):
    err = _claim_path_error(str(tmp_path / "nope" / "claim.json"))
    assert "did you mean" not in err


def test_cli_surfaces_suggestion(claim_dir):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(
        os.path.dirname(__file__), "..", "src")
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.cli", "check", "claim.jso"],
        cwd=claim_dir, env=env, capture_output=True, text=True,
        timeout=30)
    assert proc.returncode == 2
    assert "did you mean 'claim.json'?" in proc.stderr


def test_mcp_loader_surfaces_suggestion(claim_dir):
    from showproof.mcp import _load_claim
    with pytest.raises(ValueError, match=r"did you mean 'claim\.json'"):
        _load_claim({"claim_path": str(claim_dir / "claim.jso")})
