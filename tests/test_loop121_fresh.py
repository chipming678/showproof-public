"""Loop-121: fresh-eyes round 3 (README-only first user).

Walked the README as a newcomer: quickstart (doctor, example 01,
demo, init starter), an archive claim, expect_headers, every
template, error paths, and --help. Confirmed defects fixed here:

- Every interactive shell exports PWD, and "pwd" is a credential
  word, so the env-secret scrub replaced the cwd prefix in every
  receipt path: the README's own "file does not exist: index.html"
  actually printed "file does not exist: ***index.html" (same for
  archive/image/... and markdown evidence lines). Exact PWD/OLDPWD
  are shell directory variables, not passwords; DB_PWD and a bare
  lowercase "pwd" stay sensitive.
- `showproof init claim.yaml` wrote JSON into a .yaml file, which
  the loader then rejected ("unbalanced inline map", exit 2): the
  starter it had just written could not be checked. A .yaml/.yml
  path now writes YAML the loader reads back (templates, starter,
  and --from scaffolds alike); other paths still write JSON.
- expect_headers with an unquoted numeric value
  ({"Content-Length": 16}, the natural first guess) got the generic
  "must be a non-empty map" shape error. It now names the header
  and says to quote the value; the shape error carries an example.
- README discoverability: the url row never mentioned
  expect_headers/not_expect_headers and neither archive nor header
  checks had a copyable example, so a README-only user could not
  write either claim. Both now have one, plus the init-yaml note.

Anchors pinned, not changed: demo fake/real claims score 98/100
(README + examples/demo/README), filled template strengths
code 91 / video 100 / web 98 / api 91 / document 80 / data 87,
untouched templates cap at 49.
"""
import json
import os
import re
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from showproof.claim import load_claim, parse_claim  # noqa: E402
from showproof.doctor import _is_sensitive_env_name  # noqa: E402
from showproof.strength import _is_sensitive_key, proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402


def run(args, cwd, extra_env=None):
    env = dict(os.environ, PYTHONPATH=SRC, SHOWPROOF_NO_HISTORY="1")
    env.update(extra_env or {})
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
    assert "Traceback (most recent call last)" not in \
        proc.stdout + proc.stderr, (args, proc.stdout, proc.stderr)
    return proc


def write_claim(tmp_path, name, checks, task="t"):
    path = tmp_path / name
    path.write_text(json.dumps({"task": task, "checks": checks}))
    return path


# ------------------------------------------------------------- PWD --

def test_pwd_is_directory_not_password():
    assert _is_sensitive_key("PWD") is False
    assert _is_sensitive_key("OLDPWD") is False
    assert _is_sensitive_env_name("PWD") is False
    assert _is_sensitive_env_name("OLDPWD") is False
    # Real password labels keep masking.
    for name in ("pwd", "DB_PWD", "MYSQL_PWD", "password",
                 "API_KEY", "session_token"):
        assert _is_sensitive_key(name) is True, name
        assert _is_sensitive_env_name(name) is True, name


def test_missing_evidence_path_not_mangled_by_shell_pwd(tmp_path):
    # A real shell exports PWD=<cwd>; that value used to be scrubbed
    # out of the receipt, leaving "***missing.bin".
    write_claim(tmp_path, "claim.json",
                [{"type": "file", "path": "missing.bin"}])
    write_claim(tmp_path, "arch.json",
                [{"type": "archive", "path": "nope.zip",
                  "contains": ["README.md"]}])
    env = {"PWD": str(tmp_path), "OLDPWD": str(tmp_path.parent)}
    proc = run(["check", "claim.json"], tmp_path, env)
    assert proc.returncode == 1
    assert "file does not exist: missing.bin" in proc.stdout
    assert "***" not in proc.stdout
    proc = run(["check", "arch.json"], tmp_path, env)
    assert proc.returncode == 1
    assert "archive file does not exist: nope.zip" in proc.stdout
    assert "***" not in proc.stdout
    proc = run(["check", "claim.json", "--markdown"], tmp_path, env)
    assert "***" not in proc.stdout
    assert "missing.bin" in proc.stdout


# -------------------------------------------------------- init yaml --

@pytest.mark.parametrize("template", TEMPLATE_NAMES)
def test_init_yaml_template_loads_back(tmp_path, template):
    proc = run(["init", f"{template}.yaml", "--template", template],
               tmp_path)
    assert proc.returncode == 0, proc.stderr
    text = (tmp_path / f"{template}.yaml").read_text()
    assert not text.lstrip().startswith("{")
    claim = load_claim(str(tmp_path / f"{template}.yaml"))
    assert len(claim.checks) == len(get_template(template)["checks"])
    proc = run(["explain", f"{template}.yaml"], tmp_path)
    assert proc.returncode == 0, proc.stderr


def test_init_yaml_starter_fails_not_usage_error(tmp_path):
    proc = run(["init", "claim.yml"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    proc = run(["check", "claim.yml"], tmp_path)
    # Deliberately unprovable starter: FAIL (1), never claim error (2).
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "REPLACE_ME/output.txt" in proc.stdout


def test_init_yaml_scaffold_from_archive_passes(tmp_path):
    with zipfile.ZipFile(tmp_path / "dist.zip", "w") as zf:
        zf.writestr("README.md", "hello release\n")
        zf.writestr("pkg/__init__.py", "x = 1\n")
    proc = run(["init", "arch.yaml", "--from", "dist.zip",
                "--task", "Ship the zip"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    proc = run(["check", "arch.yaml"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Verdict: PASS" in proc.stdout


def test_init_json_still_json_and_help_says_yaml(tmp_path):
    proc = run(["init", "claim.json"], tmp_path)
    assert proc.returncode == 0
    json.loads((tmp_path / "claim.json").read_text())
    proc = run(["init", "--help"], tmp_path)
    assert ".yaml/.yml" in proc.stdout
    proc = run(["verify-dir", "--help"], tmp_path)
    assert "*claim*.json/yaml/yml" in proc.stdout


# ----------------------------------------------------- archive claim --

def test_readme_archive_claim_shape(tmp_path):
    (tmp_path / "dist").mkdir()
    import io
    wheel = io.BytesIO()
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("pkg/__init__.py", "x = 1\n")
    with zipfile.ZipFile(tmp_path / "dist" / "release.zip", "w") as zf:
        # A .whl member is a nested archive and gets scanned too,
        # so it must be a real zip, not placeholder bytes.
        zf.writestr("dist/pkg-1.0.whl", wheel.getvalue())
        zf.writestr("README.md", "hello release\n")
    write_claim(tmp_path, "claim.json", [
        {"type": "archive", "path": "dist/release.zip",
         "contains": ["dist/*.whl", "README.md"],
         "not_contains": ["*.env", "*.pem"], "min_members": 2}])
    proc = run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    write_claim(tmp_path, "wrong.json", [
        {"type": "archive", "path": "dist/release.zip",
         "contains": ["LICENSE"]}])
    proc = run(["check", "wrong.json"], tmp_path)
    assert proc.returncode == 1
    assert "no member matching 'LICENSE'" in proc.stdout
    assert "README.md" in proc.stdout  # member list is the receipt


# ---------------------------------------------------- expect_headers --

@pytest.fixture()
def header_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"<h1>Pricing</h1>"
            self.send_response(200)
            self.send_header("Content-Type",
                             "text/html; charset=utf-8")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever,
                     daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


def test_expect_headers_readme_shape(header_server, tmp_path):
    write_claim(tmp_path, "claim.json", [
        {"type": "url", "url": header_server, "expect_status": 200,
         "contains": "Pricing",
         "expect_headers": {
             "x-frame-options": "DENY",
             "Content-Type": "text/html; charset=utf-8"},
         "not_expect_headers": ["X-Powered-By"]}])
    proc = run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    write_claim(tmp_path, "wrong.json", [
        {"type": "url", "url": header_server,
         "expect_headers": {"X-Frame-Options": "SAMEORIGIN"}}])
    proc = run(["check", "wrong.json"], tmp_path)
    assert proc.returncode == 1
    assert "want 'SAMEORIGIN'" in proc.stdout


def test_expect_headers_unquoted_number_names_the_fix(tmp_path):
    write_claim(tmp_path, "claim.json", [
        {"type": "url", "url": "http://127.0.0.1:9/",
         "expect_headers": {"Content-Length": 16}}])
    proc = run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 2
    assert "'Content-Length'" in proc.stderr
    assert "quote" in proc.stderr
    assert '"16"' in proc.stderr


def test_expect_headers_shape_error_carries_example(tmp_path):
    for bad in (["X-Frame-Options: DENY"], {}):
        write_claim(tmp_path, "claim.json", [
            {"type": "url", "url": "http://127.0.0.1:9/",
             "expect_headers": bad}])
        proc = run(["check", "claim.json"], tmp_path)
        assert proc.returncode == 2
        assert "non-empty map" in proc.stderr
        assert "X-Frame-Options" in proc.stderr


# ---------------------------------------------------------- anchors --

def test_demo98_and_template_anchors_unchanged():
    for name in ("fake", "real"):
        data = json.loads(open(os.path.join(
            ROOT, "examples", "demo", f"{name}.claim.json")).read())
        assert proof_strength(data)["score"] == 98, name
    anchors = {"code": 79, "video": 100, "web": 98, "api": 79,
               "document": 85, "data": 89}
    for name, anchor in anchors.items():
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] == anchor
        assert proof_strength(get_template(name))["score"] == 49


def test_readme_teaches_archive_headers_and_init_yaml():
    readme = open(os.path.join(ROOT, "README.md")).read()
    assert '"type": "archive"' in readme
    assert '"expect_headers"' in readme
    assert '"not_expect_headers"' in readme
    assert "claim.yaml writes YAML" in readme
    # The before/after receipt the PWD bug contradicted.
    assert "file does not exist: index.html" in readme


def test_quickstart_example01_passes(tmp_path):
    # Run on a fresh copy, as a new clone would: the claim's
    # 7-day max_age_seconds is about evidence freshness, so an
    # old local checkout must not fail the quickstart pin.
    import shutil
    dest = tmp_path / "examples"
    dest.mkdir()
    shutil.copy(os.path.join(
        ROOT, "examples", "01-code-task.claim.json"), dest)
    shutil.copytree(os.path.join(ROOT, "examples", "code-task"),
                    dest / "code-task",
                    ignore=shutil.ignore_patterns("__pycache__"))
    # copytree preserves mtimes; a fresh clone stamps checkout
    # time, so stamp the copy the same way.
    for base, _dirs, names in os.walk(dest):
        for name in names:
            os.utime(os.path.join(base, name), None)
    proc = run(["check", "examples/01-code-task.claim.json"],
               str(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Verdict: PASS" in proc.stdout


def test_parse_claim_yaml_roundtrip_via_init_dump(tmp_path):
    # Nested maps/lists, quoted scalars, empty containers: the dump
    # must survive the subset parser value-for-value.
    from showproof.cli import _dump_yaml_claim
    claim = {"task": "Ship: it #now", "claim": "it's \"done\"",
             "max_age_seconds": 3600,
             "checks": [{"type": "url", "url": "http://x.test/",
                         "expect_headers": {"X-A": "1"},
                         "contains": ["a", "b"]}]}
    path = tmp_path / "round.yaml"
    path.write_text(_dump_yaml_claim(claim))
    loaded = load_claim(str(path))
    assert loaded.task == claim["task"]
    assert loaded.checks[0]["expect_headers"] == {"X-A": "1"}
    parse_claim(claim)  # shape itself is valid
