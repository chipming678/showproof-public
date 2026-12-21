"""draft-claim: deterministic claim draft from the git diff."""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from showproof.draftclaim import DraftClaimError, draft_claim  # noqa: E402
from showproof.cli import main  # noqa: E402


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


@pytest.fixture()
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    (tmp_path / "app.py").write_text("def add(a, b):\n    return a + b\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_empty_diff_refused(repo):
    with pytest.raises(DraftClaimError):
        draft_claim(repo=str(repo))
    assert main(["draft-claim", "--repo", str(repo)]) == 2


def test_not_a_repo_refused(tmp_path):
    with pytest.raises(DraftClaimError):
        draft_claim(repo=str(tmp_path))


def test_draft_from_changes(repo):
    (repo / "app.py").write_text("def add(a, b):\n    return a + b + 0\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text(
        "def test_add():\n    assert True\n")
    (repo / "README.md").write_text("# hello\n")
    (repo / "shot.png").write_bytes(b"\x89PNG" + b"\x00" * 64)
    (repo / "clip.mp4").write_bytes(b"\x00" * 128)
    claim = draft_claim(repo=str(repo))
    types = [c["type"] for c in claim["checks"]]
    assert "file" in types and "text" in types
    assert "image" in types and "video" in types
    cmd = [c for c in claim["checks"] if c["type"] == "command"]
    assert len(cmd) == 1
    assert cmd[0]["expect_runner"] == "pytest"
    assert "test_app.py" in cmd[0]["command"]
    # Draft can never auto-pass: placeholders present.
    blob = json.dumps(claim)
    assert "REPLACE_ME" in blob
    assert claim["task"].startswith("REPLACE_ME")


def test_deleted_file_check(repo):
    (repo / "app.py").unlink()
    claim = draft_claim(repo=str(repo))
    deleted = [c for c in claim["checks"]
               if c.get("exists") is False]
    assert deleted and deleted[0]["path"] == "app.py"


def test_cli_stdout_and_out(repo, capsys):
    (repo / "app.py").write_text("x = 2\n")
    assert main(["draft-claim", "--repo", str(repo)]) == 0
    claim = json.loads(capsys.readouterr().out)
    assert claim["checks"]
    out = repo / "claim.json"
    assert main(["draft-claim", "--repo", str(repo),
                 "--out", str(out)]) == 0
    assert json.loads(out.read_text())["checks"]
    # Refuses overwrite without --force.
    assert main(["draft-claim", "--repo", str(repo),
                 "--out", str(out)]) == 2
    assert main(["draft-claim", "--repo", str(repo),
                 "--out", str(out), "--force"]) == 0


def test_draft_claim_fails_check_until_filled(repo, tmp_path):
    (repo / "app.py").write_text("x = 3\n")
    out = tmp_path / "claim.json"
    assert main(["draft-claim", "--repo", str(repo),
                 "--out", str(out)]) == 0
    # Checking the untouched draft must not PASS (exit 1 or 2).
    assert main(["check", str(out)]) != 0
