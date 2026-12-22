"""Loop cycle-154 tests: secret-leak sweep round 4.

Prior rounds scrubbed whole known values and labelled patterns.
Round 4 planted distinct canaries in encoded/partial forms and as
bare repeats of a value labelled elsewhere, and found:

- Command output printing base64/hex/repr-escaped/reversed/
  separator-joined forms, or a prefix/suffix/middle slice, of its
  credential env value rode into evidence verbatim. Same for a
  server echo, doctor banner, history task (chain key), badge
  label, MCP result: every known-secret scrub was exact-value only.
- A value labelled anywhere in the claim (URL userinfo/query,
  command --api-key flag or argv, needle "api_key=...", Bearer in
  the task, json equals under a credential key) quoted bare in
  the task/check name/evidence leaked: known-secret collection
  only knew env/headers/verifier env.
- Bare repeats inside one artifact: document/text excerpt and git
  subject ("api_key=<secret> ... <secret>"), a json value
  duplicated under an innocent key, a data credential-column
  value quoted by a not_contains needle, an archive member named
  "<secret>.txt" beside "api_key=<secret>.txt".
- Label forms redact_secrets missed: Authorization with Token/
  ApiKey schemes, "the password is <secret>", encoded separators
  (api_key&#61;... / api_key%3D...), respelled labels
  (zero-width padding, small caps), PEM private-key bodies.
- Bundle evidence copies kept a labelled/known secret in the
  copy's file name on disk, though receipt strings redacted it.
- Argparse errors echoed an unknown flag's value; MCP protocol
  errors echoed client input unredacted; scaffold secret-shape
  detection missed the new label forms; init --task accepted a
  verifier-env secret bare.

Fixed at choke points: strength.make_secret_scrubber (all forms +
long partial slices) behind checks/report/doctor/mcp/history
scrubs, strength.labelled_secret_values feeding redact_secrets
bare-repeat scrubbing and report._known_secret_values claim-wide
collection, per-check credential-value collection (json/data/
text/document/archive/git), bundle dest-name scrub + rename.

Residuals, intentional: unlabelled values indistinguishable from
ordinary identifiers (bare file/member/branch names, a bare
--task or extra positional, glued "Bearer<secret>"), PWD/OLDPWD,
bare code=/sig= in prose (credentials only in query/fragment),
partial slices under 12 chars, bundle evidence copies are
byte-identical by design (SECURITY.md: review before posting),
the fixed claim written by `fix` keeps env values so it runs.
False positives pinned: author/monkey/keyboard/secretary/
tokenizer/passwordless/PWD, "password is required", non-credential
env echo.
"""
import base64
import json
import os
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.badge import render_badge  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402
from showproof.strength import redact_secrets  # noqa: E402

PY = sys.executable
AK = "api_" + "key"


def canary(tag):
    return f"CANARY154{tag}9f3eXYZ"


def forms(secret):
    return [
        secret,
        base64.b64encode(secret.encode()).decode(),
        base64.urlsafe_b64encode(secret.encode()).decode().rstrip("="),
        secret.encode().hex(),
        secret[:16],
        secret[-16:],
        secret[4:20],
        secret[::-1],
        " ".join(secret),
    ]


def assert_no_forms(label, text, secret):
    leaked = [f for f in forms(secret) if f in text]
    assert not leaked, (label, leaked)


def run_cli(capsys, argv):
    try:
        code = cli_main(argv)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out + err


def run_one(check, base, task="t"):
    claim = parse_claim({"task": task, "checks": [check]})
    claim.base_dir = str(base)
    return run_checks(claim)[0]


# ------------------------------------------------------- encoded forms --

def test_command_encoded_and_partial_env_echo_scrubbed(tmp_path):
    secret = canary("CMDENC")
    code = (
        "import os, base64;"
        "s = os.environ['MY_SECRET'];"
        "print(base64.b64encode(s.encode()).decode());"
        "print(s.encode().hex());"
        "print(repr(s));"
        "print(s[:16]); print(s[-16:]); print(s[4:20]);"
        "print(' '.join(s)); print(s[::-1]);"
        "print('author=someone154 monkey=banana154 "
        "keyboard=us154 secretary=ann154 tokenizer=fast154 "
        "passwordless=on154')")
    result = run_one({
        "type": "command", "command": [PY, "-c", code],
        "env": {"MY_SECRET": secret, "PLAIN": "plainvalue154"},
        "stdout_contains": "never-present-needle"}, tmp_path)
    blob = json.dumps(result.evidence) + " ".join(result.failures)
    assert_no_forms("command", blob, secret)
    for fp in ("author=someone154", "monkey=banana154",
               "keyboard=us154", "secretary=ann154",
               "tokenizer=fast154", "passwordless=on154"):
        assert fp in result.evidence["stdout"], fp


def test_command_repr_escaped_secret_scrubbed(tmp_path):
    secret = 'CANARY154"quote\\back/slash+plus'
    result = run_one({
        "type": "command",
        "command": [PY, "-c",
                    "import os, json, urllib.parse;"
                    "s = os.environ['MY_SECRET'];"
                    "print(repr(s)); print(json.dumps(s));"
                    "print(urllib.parse.quote(s, safe=''))"],
        "env": {"MY_SECRET": secret},
        "stdout_contains": "never-present-needle"}, tmp_path)
    blob = result.evidence["stdout"]
    assert "CANARY154" not in blob
    assert "quote" not in blob


def test_redact_new_label_forms_and_bare_repeat():
    secret = canary("LABEL")
    for text in (
            f"Authorization: Token {secret}",
            f"Authorization: ApiKey {secret}",
            f"the password is {secret}",
            f"password: is {secret}",
            f"{AK}&#61;{secret}",
            f"{AK}%3D{secret}",
            "pass\u200bword=" + secret,
            "\u1d18\u1d00ssword=" + secret,
            "-----BEGIN " + f"RSA PRIVATE KEY-----\n{secret}\n"
            "-----END RSA PRIVATE KEY-----",
            f"{AK}={secret} and bare {secret} again"):
        assert secret not in redact_secrets(text), text
    # False positives stay readable.
    for text in ("author=someone154", "monkey=banana154",
                 "keyboard=us154", "secretary=ann154",
                 "tokenizer=fast154", "passwordless=on154",
                 "PWD=/home/someone154", "password is required",
                 "token count is 154"):
        assert redact_secrets(text) == text, text


# ------------------------------------------------- bare repeats in claim --

def test_bare_repeat_of_claim_labelled_values(tmp_path, capsys,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    secret = canary("BARE")
    (tmp_path / "note.txt").write_text("hello\n", encoding="utf-8")
    claim = {
        "task": f"deploy {secret} now",
        "checks": [
            {"type": "url", "name": f"url {secret}",
             "url": f"http://user:{secret}@127.0.0.1:9/p"
                    f"?{AK}={secret}",
             "contains": "never-present-needle"},
            {"type": "file", "name": "needle", "path": "note.txt",
             "contains": f"{AK}={secret}"},
            {"type": "command", "name": "argv",
             "command": [PY, "-c", "print('hi')", "--api-key", secret],
             "stdout_contains": "never-present-needle"},
        ]}
    (tmp_path / "claim.json").write_text(json.dumps(claim),
                                         encoding="utf-8")
    for label, argv in (
            ("json", ["check", "claim.json", "--json", "--no-history"]),
            ("terminal", ["check", "claim.json", "--no-history"]),
            ("markdown", ["check", "claim.json", "--markdown",
                          "--no-history"]),
            ("explain", ["explain", "claim.json"]),
            ("lint", ["lint", "claim.json"]),
            ("dry-run", ["check", "claim.json", "--dry-run"]),
            ("verify-dir", ["verify-dir", ".", "--json",
                            "--no-history"]),
            ("fix-json", ["fix", "claim.json", "--json",
                          "--no-history"])):
        _code, text = run_cli(capsys, argv)
        assert_no_forms(label, text, secret)
    result = mcp._tool_result(mcp._call("showproof_check",
                                        {"claim": claim}))
    assert_no_forms("mcp", json.dumps(result), secret)


# ---------------------------------------------- bare repeats in artifact --

def test_artifact_bare_repeats(tmp_path):
    secret = canary("ARTIFACT")
    (tmp_path / "doc.md").write_text(
        f"bare {secret}\n" + "padding prose\n" * 300
        + f"{AK}={secret}\n", encoding="utf-8")
    (tmp_path / "data.json").write_text(json.dumps(
        {AK: secret, "nested": {"x": secret}}), encoding="utf-8")
    (tmp_path / "data.csv").write_text(
        f"name,{AK}\nalice,{secret}\n", encoding="utf-8")
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as zf:
        zf.writestr(f"{AK}={secret}.txt", "hello")
        zf.writestr(f"{secret}.txt", "hello")
    for check in (
            {"type": "document", "path": "doc.md",
             "contains": "never-present-needle"},
            {"type": "text", "path": "doc.md",
             "contains": "never-present-needle"},
            {"type": "json", "path": "data.json",
             "key": "nested.x", "equals": "wrong"},
            {"type": "json", "path": "data.json",
             "equals": {"nested": {"x": "wrong"}}},
            {"type": "data", "path": "data.csv",
             "not_contains": [secret]},
            {"type": "archive", "path": "a.zip",
             "contains": ["nope*"]}):
        result = run_one(check, tmp_path)
        blob = json.dumps(result.evidence) + " ".join(result.failures)
        # Evidence path fields name the artifact itself; the
        # secret must not appear anywhere else.
        assert secret not in blob, check


def test_git_subject_bare_repeat_and_truncation(tmp_path):
    secret = canary("GIT")
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)],
                   check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email",
                    "a@b.c"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name",
                    "a"], check=True)
    (repo / "f.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subject = ("x" * 180 + f" {AK}={secret} bare {secret}")
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", subject],
                   check=True)
    result = run_one({"type": "git", "path": "repo", "clean": True,
                      "branch": "nope"}, tmp_path)
    blob = json.dumps(result.evidence) + " ".join(result.failures)
    assert secret not in blob
    assert secret[:16] not in blob


# ------------------------------------------------------------ emitters --

@pytest.fixture()
def nasty(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", canary("CHAIN"))
    secret = canary("SWEEP")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = ("echo " + self.headers.get("Authorization", "")
                    + " " + base64.b64encode(
                        secret.encode()).decode()
                    + " welcome home page").encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    (tmp_path / "note.txt").write_text("hello author=someone154\n",
                                       encoding="utf-8")
    (tmp_path / f"{AK}={secret}.txt").write_text("hello\n",
                                                 encoding="utf-8")
    claim = {
        "task": f"deploy {secret} author=someone154",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "command", "name": f"cmd {secret}",
             "command": [PY, "-c",
                         "import os, base64;"
                         "s = os.environ['MY_SECRET'];"
                         "print(base64.b64encode(s.encode())"
                         ".decode()); print(s[:16])"],
             "env": {"MY_SECRET": secret},
             "stdout_contains": "never-present-needle"},
            {"type": "url", "name": "url",
             "url": f"http://user:{secret}@127.0.0.1:{port}/p"
                    f"?{AK}={secret}",
             "contains": "never-present-needle",
             "headers": {"Authorization": f"Token {secret}"}},
            {"type": "file", "name": "labelled name",
             "path": f"{AK}={secret}.txt", "contains": "hello"},
        ]}
    (tmp_path / "claim.json").write_text(json.dumps(claim),
                                         encoding="utf-8")
    yield tmp_path, claim, secret
    server.shutdown()


def test_every_emitter_encoded_sweep(nasty, capsys, monkeypatch):
    tmp_path, claim, secret = nasty
    monkeypatch.setenv("GITHUB_STEP_SUMMARY",
                       str(tmp_path / "summary.md"))
    outputs = {}
    for label, argv in (
            ("terminal", ["check", "claim.json"]),
            ("json", ["check", "claim.json", "--json", "--no-history"]),
            ("markdown", ["check", "claim.json", "--markdown",
                          "--no-history"]),
            ("bundle", ["check", "claim.json", "--bundle", "bundle",
                        "--junit", "junit.xml", "--sarif", "sarif.json",
                        "--github-summary", "--no-history"]),
            ("lint", ["lint", "claim.json"]),
            ("explain", ["explain", "claim.json"]),
            ("badge", ["badge", "claim.json", "--label", secret,
                       "--no-history"]),
            ("log", ["log", "-n", "5", "--json"]),
            ("verify-dir", ["verify-dir", ".", "--json",
                            "--no-history"]),
            ("fix-json", ["fix", "claim.json", "--json",
                          "--no-history"]),
            ("doctor", ["doctor", "--json"])):
        _code, outputs[label] = run_cli(capsys, argv)
    for name in ("junit.xml", "sarif.json", "summary.md",
                 ".showproof/history.jsonl",
                 "bundle/receipt.json", "bundle/receipt.md",
                 "bundle/index.html"):
        path = tmp_path / name
        outputs[name] = path.read_text(encoding="utf-8",
                                       errors="replace") \
            if path.exists() else ""
    # Bundle copy file names on disk are an emitter too.
    outputs["bundle-names"] = "\n".join(
        str(p.relative_to(tmp_path))
        for p in (tmp_path / "bundle").rglob("*"))
    for tool in ("showproof_check", "showproof_lint",
                 "showproof_explain", "showproof_fix"):
        result = mcp._tool_result(mcp._call(
            tool, {"claim_path": str(tmp_path / "claim.json")}))
        outputs["mcp-" + tool] = json.dumps(result)
    for label, text in outputs.items():
        assert_no_forms(label, text, secret)
        assert_no_forms(label + "-chain", text, canary("CHAIN"))
    assert "author=someone154" in outputs["json"]


def test_badge_and_history_chain_forms(tmp_path, monkeypatch):
    secret = canary("BADGE154")
    monkeypatch.setenv("MY_API_TOKEN", secret)
    svg = render_badge(
        "FAIL", 1, 2,
        label=base64.b64encode(secret.encode()).decode())
    assert_no_forms("badge", svg, secret)

    from showproof.history import append_history
    monkeypatch.setenv("SHOWPROOF_CHAIN_KEY", canary("CHAIN"))
    entry = {"task": "task " + base64.b64encode(
        canary("CHAIN").encode()).decode()
        + " " + canary("CHAIN")[:16],
        "verdict": "PASS", "checks": []}
    path = append_history(entry, str(tmp_path / "history.jsonl"))
    text = (tmp_path / "history.jsonl").read_text(encoding="utf-8")
    assert path
    assert_no_forms("history", text, canary("CHAIN"))


def test_doctor_scrubs_encoded_env(monkeypatch):
    from showproof.doctor import _scrub_secrets
    secret = canary("DOCTOR")
    monkeypatch.setenv("MY_API_TOKEN", secret)
    text = _scrub_secrets(
        "banner " + base64.b64encode(secret.encode()).decode()
        + " " + secret[:16])
    assert_no_forms("doctor", text, secret)


def test_error_paths_mask_flag_values(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    secret = canary("ERRFLAG")
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": [
            {"type": "file", "path": "note.txt"}]}), encoding="utf-8")
    for argv in (["check", "claim.json", "--bogus", secret],
                 ["check", "claim.json", f"--bogus={secret}"],
                 ["check", "claim.json", "--api-key", secret]):
        code, text = run_cli(capsys, argv)
        assert code == 2
        assert secret not in text, argv
    # Extra positional stays readable for debugging.
    code, text = run_cli(capsys, ["check", "claim.json",
                                  "extrafile154.txt"])
    assert "extrafile154.txt" in text


def test_scaffold_and_init_secret_forms(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    secret = canary("SCAFFOLD")
    from showproof.scaffold import _looks_secret
    assert _looks_secret(f"Authorization: Token {secret}")
    assert _looks_secret(f"the password is {secret}")
    assert _looks_secret(f"{AK}&#61;{secret}")
    assert not _looks_secret("author=someone154 monkey=banana154")
    monkeypatch.setenv("MY_API_TOKEN", secret)
    code, text = run_cli(capsys, ["init", "out.json", "--task",
                                  f"deploy {secret}"])
    assert code == 2
    assert secret not in text
    assert not (tmp_path / "out.json").exists()


def test_explain_truncation_straddle(tmp_path, monkeypatch):
    secret = canary("STRADDLE")
    monkeypatch.setenv("MY_API_TOKEN", secret)
    claim = parse_claim({
        "task": "x" * 1990 + secret,
        "checks": [{"type": "file", "path": "note.txt",
                    "name": "y" * 190 + secret}]})
    from showproof.explain import explain_claim
    blob = json.dumps(explain_claim(claim))
    assert secret not in blob
    assert secret[:16] not in blob
