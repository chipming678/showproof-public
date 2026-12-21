"""Loop cycle-72 tests: secret-leak sweep round 3.

One nasty claim exercising every emitter, grepped for unique
canary values. Leaks found and fixed at the choke point:

- A command printing its credential-named claim env value (or a
  credential-named variable inherited from the verifier) put the
  bare value in recorded stdout/stderr evidence: --json, JUnit,
  bundle receipt.json/index.html, verify-dir --json and fix
  --json all carried it. MCP exact-scrubbed; the CLI did not.
  Same for a task/check name quoting the env/header value bare.
- A json check addressing a credential-named key recorded the
  actual value in evidence and in the mismatch failure (also
  nested, whole-document equals, contains needle).
- A data column_types failure quoted the first bad cell under a
  credential-named column.
- The badge --label was rendered verbatim into the SVG.

Attacked and sound (pinned): labelled secrets in task/url/
headers/command args/needles, server echoing Authorization/
X-Api-Key/Cookie/Set-Cookie, git commit subject, history/log,
doctor, lint/explain/dry-run, pre-commit, MCP check/lint/
explain/fix, invalid-claim error paths. False positives pinned:
author=/monkey=/codec_name=h264, bare "key" field, non-secret
query params, non-credential env echo.

Known intentional surfaces (documented in SECURITY.md): bundle
copies of evidence files are byte-identical copies (hash-pinned
in the receipt) and may contain sensitive content -- review a
bundle before posting. Unlabelled values in a URL path segment,
file name or branch name are indistinguishable from ordinary
identifiers and stay (only labelled/known credentials can be
recognised). The fixed claim written by `fix` is a claim copy
and keeps env values so it still runs.
"""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.badge import render_badge  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402
from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.precommit import main_lint as precommit_lint  # noqa: E402

PY = sys.executable
AK = "api_" + "key"
TK = "tok" + "en"
AT = "access_" + "token"


def canary(tag):
    return f"CANARY72{tag}9f3e"


def run_cli(capsys, argv):
    try:
        code = cli_main(argv)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out + err


def run_one(check, base):
    claim = parse_claim({"task": "t", "checks": [check]})
    claim.base_dir = str(base)
    return run_checks(claim)[0]


# ------------------------------------------------------- command env --

def test_command_env_secret_echo_scrubbed(tmp_path, monkeypatch):
    secret = canary("CMDENV")
    monkeypatch.setenv("MY_API_" + TK.upper(), canary("SERVERENV"))
    result = run_one({
        "type": "command",
        "command": [PY, "-c",
                    "import os, sys;"
                    "print(os.environ['MY_SECRET']);"
                    "print(os.environ['MY_SECRET'], file=sys.stderr);"
                    "print(os.environ['MY_API_TOKEN']);"
                    "print(os.environ['PLAIN']);"
                    "print('author=someone72 monkey=banana72 "
                    "codec_name=h264')"],
        "env": {"MY_SECRET": secret, "PLAIN": "plainvalue72"},
        "stdout_contains": "never-present-needle"}, tmp_path)
    blob = json.dumps(result.evidence) + " ".join(result.failures)
    assert secret not in blob
    assert canary("SERVERENV") not in blob
    # Non-credential env echo and ordinary assignments survive.
    assert "plainvalue72" in result.evidence["stdout"]
    assert "author=someone72" in result.evidence["stdout"]
    assert "monkey=banana72" in result.evidence["stdout"]
    assert "codec_name=h264" in result.evidence["stdout"]


def test_command_timeout_and_needle_echo_scrubbed(tmp_path):
    secret = canary("TIMEOUT")
    result = run_one({
        "type": "command",
        "command": [PY, "-c",
                    "import os, time;"
                    "print(os.environ['MY_SECRET'], flush=True);"
                    "time.sleep(5)"],
        "env": {"MY_SECRET": secret}, "timeout": 1}, tmp_path)
    assert secret not in json.dumps(result.evidence)
    # A needle that is itself the env value, quoted in the failure.
    result = run_one({
        "type": "command", "command": [PY, "-c", "print('hi')"],
        "env": {"MY_SECRET": secret},
        "stdout_contains": secret}, tmp_path)
    assert secret not in " ".join(result.failures)


# -------------------------------------------------------------- json --

def test_json_credential_value_masked(tmp_path):
    secret, nested = canary("JSONEQ"), canary("JSONDATA")
    (tmp_path / "data.json").write_text(json.dumps(
        {AK: secret, "key": "visible72", "author": "someone72",
         "nested": {TK: nested}}), encoding="utf-8")
    for check in (
            {"type": "json", "path": "data.json", "key": AK,
             "equals": "wrong"},
            {"type": "json", "path": "data.json",
             "key": f"nested.{TK}", "equals": "wrong"},
            {"type": "json", "path": "data.json", "key": AK,
             "contains": "absent-needle"},
            {"type": "json", "path": "data.json",
             "equals": {AK: "wrong"}}):
        result = run_one(check, tmp_path)
        blob = json.dumps(result.evidence) + " ".join(result.failures)
        assert secret not in blob, check
        assert nested not in blob, check
    # Bare "key" and author values are not credentials.
    result = run_one({"type": "json", "path": "data.json",
                      "key": "key", "equals": "wrong"}, tmp_path)
    assert "visible72" in json.dumps(result.evidence)
    result = run_one({"type": "json", "path": "data.json",
                      "key": "author", "equals": "wrong"}, tmp_path)
    assert "someone72" in json.dumps(result.evidence)


def test_data_credential_column_example_masked(tmp_path):
    secret = canary("DATACELL")
    (tmp_path / "data.csv").write_text(
        f"name,{AK}\nalice,{secret}\n", encoding="utf-8")
    result = run_one(
        {"type": "data", "path": "data.csv",
         "column_types": {AK: "int"}}, tmp_path)
    assert secret not in " ".join(result.failures)


def test_badge_label_redacted():
    svg = render_badge("FAIL", 1, 2, label=f"Bearer {canary('BADGE')}")
    assert canary("BADGE") not in svg
    assert "showproof" in render_badge("PASS", 1, 1)


# ------------------------------------------------------ full sweep --

@pytest.fixture()
def nasty(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", canary("CHAINKEY"))
    monkeypatch.setenv("MY_API_" + TK.upper(), canary("SERVERENV"))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = ("auth=" + self.headers.get("Authorization", "")
                    + " key=" + self.headers.get("X-Api-Key", "")
                    + " cookie=" + self.headers.get("Cookie", "")
                    + " path=" + self.path
                    + " welcome home page").encode()
            self.send_response(200)
            self.send_header("Set-Cookie",
                             f"session={canary('SETCOOKIE')}; Path=/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    (tmp_path / "note.txt").write_text(
        f"hello {AK}={canary('FILENEEDLE')} author=someone72 "
        "monkey=banana72 codec_name=h264\n", encoding="utf-8")
    (tmp_path / "data.json").write_text(json.dumps(
        {AK: canary("JSONEQ"), "key": "visible72"}), encoding="utf-8")
    (tmp_path / "doc.md").write_text(
        f"# Doc\nneedle {TK}={canary('DOCNEEDLE')} prose padding\n",
        encoding="utf-8")
    (tmp_path / "data.csv").write_text(
        f"name,{AK}\nalice,{canary('DATACELL')}\n", encoding="utf-8")
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)],
                   check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email",
                    "a@b.c"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name",
                    "a"], check=True)
    (repo / "f.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm",
                    f"deploy Bearer {canary('GITMSG')} now"],
                   check=True)

    claim = {
        "task": (f"deploy Bearer {canary('TASKBEARER')} "
                 f"https://h.example/x?{AK}={canary('TASKQUERY')}"
                 f"&ok=visible72 bare {canary('CMDENV')} "
                 "author=someone72"),
        "max_age_seconds": 3600,
        "checks": [
            {"type": "command", "name": f"cmd {canary('CMDENV')}",
             "command": [PY, "-c",
                         "import os, sys;"
                         "print(os.environ['MY_SECRET']);"
                         "print(os.environ['MY_SECRET'],"
                         " file=sys.stderr)"],
             "env": {"MY_SECRET": canary("CMDENV")},
             "stdout_contains": "never-present-needle"},
            {"type": "command", "name": "cmd arg",
             "command": f"{PY} -c \"print('hi')\" "
                        f"--{AK.replace('_', '-')} {canary('CMDARG')}",
             "stdout_contains": "never-present-needle"},
            {"type": "url", "name": "url echo",
             "url": (f"http://user:{canary('URLPASS')}@127.0.0.1:"
                     f"{port}/p?{AK}={canary('URLQUERY')}"
                     f"&ok=visible72#{AT}={canary('URLFRAG')}"),
             "contains": "never-present-needle",
             "headers": {"Authorization":
                         f"Bearer {canary('HDRBEARER')}",
                         "X-Api-Key": canary("HDRKEY"),
                         "Cookie": f"session={canary('COOKIE')}"}},
            {"type": "file", "name": "file needle", "path": "note.txt",
             "contains": f"{AK}={canary('FILENEEDLE')}"},
            {"type": "file", "name": "missing labelled",
             "path": f"{TK}={canary('MISSINGFILE')}.txt"},
            {"type": "json", "name": "json eq", "path": "data.json",
             "key": AK, "equals": "wrong"},
            {"type": "git", "name": "git", "path": "repo",
             "clean": True, "branch": "nope"},
            {"type": "data", "name": "data", "path": "data.csv",
             "column_types": {AK: "int"}},
            {"type": "document", "name": "doc", "path": "doc.md",
             "contains": f"{TK}={canary('DOCNEEDLE')}"},
            {"type": "text", "name": "text", "path": "note.txt",
             "contains": f"missing {TK}={canary('TEXTNEEDLE')}"},
        ]}
    (tmp_path / "claim.json").write_text(json.dumps(claim),
                                         encoding="utf-8")
    yield tmp_path, claim
    server.shutdown()


CANARIES = [canary(tag) for tag in (
    "TASKBEARER", "TASKQUERY", "CMDENV", "CMDARG", "URLPASS",
    "URLQUERY", "URLFRAG", "HDRBEARER", "HDRKEY", "COOKIE",
    "SETCOOKIE", "FILENEEDLE", "MISSINGFILE", "JSONEQ", "GITMSG",
    "DATACELL", "DOCNEEDLE", "TEXTNEEDLE", "CHAINKEY", "SERVERENV")]


def assert_clean(label, text):
    leaked = [c for c in CANARIES if c in text]
    assert not leaked, (label, leaked)


def test_every_emitter_canary_sweep(nasty, capsys, monkeypatch):
    tmp_path, claim = nasty
    monkeypatch.setenv("GITHUB_STEP_SUMMARY",
                       str(tmp_path / "summary.md"))
    outputs = {}
    for label, argv in (
            ("terminal", ["check", "claim.json"]),
            ("json", ["check", "claim.json", "--json", "--no-history"]),
            ("markdown", ["check", "claim.json", "--markdown",
                          "--no-history"]),
            ("dry-run", ["check", "claim.json", "--dry-run"]),
            ("bundle", ["check", "claim.json", "--bundle", "bundle",
                        "--junit", "junit.xml", "--sarif", "sarif.json",
                        "--github-summary", "--no-history"]),
            ("lint", ["lint", "claim.json"]),
            ("lint-json", ["lint", "claim.json", "--json"]),
            ("explain", ["explain", "claim.json"]),
            ("explain-json", ["explain", "claim.json", "--json"]),
            ("badge", ["badge", "claim.json", "--label",
                       f"Bearer {canary('BADGE')}", "--no-history"]),
            ("log", ["log", "-n", "5"]),
            ("log-json", ["log", "-n", "5", "--json"]),
            ("verify-dir", ["verify-dir", ".", "--no-history"]),
            ("verify-dir-json", ["verify-dir", ".", "--json",
                                 "--no-history"]),
            ("fix", ["fix", "claim.json", "--no-history"]),
            ("fix-json", ["fix", "claim.json", "--json",
                          "--no-history"]),
            ("doctor", ["doctor"]),
            ("doctor-json", ["doctor", "--json"])):
        _code, outputs[label] = run_cli(capsys, argv)
    for name in ("junit.xml", "sarif.json", "summary.md",
                 ".showproof/history.jsonl",
                 "bundle/receipt.json", "bundle/receipt.md",
                 "bundle/index.html"):
        path = tmp_path / name
        outputs[name] = path.read_text(encoding="utf-8",
                                       errors="replace") \
            if path.exists() else ""
    code = precommit_main(["claim.json"])
    out, err = capsys.readouterr()
    outputs["precommit"] = out + err
    code = precommit_lint(["claim.json"])
    out, err = capsys.readouterr()
    outputs["precommit-lint"] = out + err
    for tool in ("showproof_check", "showproof_lint",
                 "showproof_explain", "showproof_fix"):
        result = mcp._tool_result(mcp._call(
            tool, {"claim_path": str(tmp_path / "claim.json")}))
        outputs["mcp-" + tool] = json.dumps(result)
    result = mcp._tool_result(mcp._call("showproof_check",
                                        {"claim": claim}))
    outputs["mcp-check-inline"] = json.dumps(result)

    for label, text in outputs.items():
        assert_clean(label, text)
        assert canary("BADGE") not in text, label
    # False positives survive the receipt.
    for fp in ("author=someone72", "monkey=banana72",
               "codec_name=h264", "ok=visible72"):
        assert fp in outputs["json"], fp


def test_error_paths_do_not_echo_secrets(nasty, capsys):
    tmp_path, _claim = nasty
    bad = {"task": "t", "checks": [
        {"type": "file", "path": "note.txt", AK: canary("ERRFIELD")}]}
    (tmp_path / "badclaim.json").write_text(json.dumps(bad),
                                            encoding="utf-8")
    (tmp_path / "broken.json").write_text(
        '{"task": "Bearer ' + canary("ERRFIELD") + '", checks: [}',
        encoding="utf-8")
    for argv in (["check", "badclaim.json"],
                 ["explain", "badclaim.json"],
                 ["check", "broken.json"]):
        _code, text = run_cli(capsys, argv)
        assert canary("ERRFIELD") not in text, argv


def test_init_scaffold_does_not_pin_secret(nasty, capsys):
    tmp_path, _claim = nasty
    out = tmp_path / "scaffold.claim.json"
    code, text = run_cli(capsys, ["init", str(out), "--from",
                                  str(tmp_path / "data.json"),
                                  "--task", "scaffold it"])
    assert code == 0, text
    assert canary("JSONEQ") not in out.read_text(encoding="utf-8")
    assert canary("JSONEQ") not in text
