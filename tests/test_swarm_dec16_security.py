"""Swarm Dec 16 security: directory-path leaks in prose redaction.

A directory path in prose degraded to its bare name, so
"HOME=/home/alice" became "HOME=alice" (username leak) and
"PWD=/home/alice/secret-proj" named the private project, even
though structured directory fields already degraded to
"<outside working directory>". Home roots, existing
directories, and directory-labelled assignments now take the
directory rule; files keep their bare name and in-cwd
directories stay cwd-relative.

Also pins: a fresh bundle carries no local home path (the
committed self-proof bundle predates path redaction and is
known-stale; regeneration needs the full suite), and the
gitleaks allowlist covers only fake fixtures in tests/research.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import display_path, redact_text  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
PLACEHOLDER = "<outside working directory>"


def test_home_root_never_shows_username():
    assert redact_text("HOME=/home/alice") == f"HOME={PLACEHOLDER}"
    assert redact_text("at /home/alice end") == \
        f"at {PLACEHOLDER} end"
    assert redact_text("at /Users/alice end") == \
        f"at {PLACEHOLDER} end"
    assert display_path("/home/alice") == PLACEHOLDER
    assert display_path("~alice") == PLACEHOLDER
    assert display_path("~") == PLACEHOLDER
    assert display_path("/root") == PLACEHOLDER
    assert display_path(r"C:\Users\alice") == PLACEHOLDER


def test_directory_labelled_assignments_take_directory_rule():
    for text in ("PWD=/home/alice/secret-proj",
                 "OLDPWD=/home/alice/other",
                 "cwd: /home/alice/secret-proj",
                 "dir=/home/alice/secret-proj",
                 "base_dir=/srv/private/project"):
        out = redact_text(text)
        assert "alice" not in out and "secret-proj" not in out, text
        assert PLACEHOLDER in out, text


def test_existing_directory_outside_cwd_is_placeholder(tmp_path):
    outside = tmp_path / "private-proj"
    outside.mkdir()
    out = redact_text(f"at {outside} end")
    assert "private-proj" not in out
    assert PLACEHOLDER in out


def test_files_and_in_cwd_directories_unchanged():
    # A file outside the cwd still degrades to its bare name.
    assert redact_text("file /home/alice/secret/x.txt end") == \
        "file x.txt end"
    # The cwd itself and in-cwd paths stay relative.
    assert redact_text(f"PWD={os.getcwd()}") == "PWD=."
    assert display_path(os.path.join(os.getcwd(), "README.md")) == \
        "README.md"
    # Ordinary prose with slashes is not mangled.
    assert redact_text("ratio=/1/2 see https://example.com/a/b") == \
        "ratio=/1/2 see https://example.com/a/b"


def test_fresh_bundle_has_no_local_home_path(tmp_path):
    claim = {
        "claim": "bundle path hygiene",
        "checks": [{
            "type": "file", "name": "readme",
            "path": os.path.join(ROOT, "README.md"),
            "contains": ["showproof"],
        }, {
            "type": "command", "name": "env echo",
            "command": ["python3", "-c",
                        "import os; print('HOME=' + os.environ['HOME'])"],
            "expect_exit": 0, "stdout_contains": "HOME=",
        }],
    }
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim))
    bundle = tmp_path / "bundle"
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check",
         str(claim_path), "--bundle", str(bundle)],
        capture_output=True, text=True, env=env, cwd=ROOT,
        timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    home = os.path.expanduser("~")
    for name in ("receipt.json", "receipt.md", "index.html"):
        text = (bundle / name).read_text(errors="replace")
        assert home not in text, name


def test_gitleaks_allowlist_scoped_to_fixtures():
    if not os.path.exists(os.path.join(ROOT, ".gitleaks.toml")):
        return  # not shipped in the sdist; nothing to pin there
    config = open(os.path.join(ROOT, ".gitleaks.toml")).read()
    assert "^tests/" in config and "^research/" not in config
    # No blanket allowlist of source or the whole repo.
    assert "src/" not in config
    assert "useDefault = true" in config
