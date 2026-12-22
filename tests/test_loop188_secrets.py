"""Loop cycle-188 tests: secret-leak sweep round 5.

End-to-end canary audit across every output surface. Prior rounds
scrubbed labelled values and known (env/header/claim-labelled)
secrets in every recognisable form, but a known-token-SHAPED
secret carrying no label -- sk-.../ghp_.../AKIA.../xoxb-.../a
JWT -- was only masked in explain/lint text and data cells. The
same token in a task, check name, path, needle, command argv/
output, URL/header echo, document/data/image metadata, archive
member name or git branch/subject rode verbatim into terminal,
JSON, markdown, JUnit, SARIF, GitHub summary, bundle receipt/
HTML, history file, log/trend, badge, compare, verify-dir, fix
and MCP output. The JWT shape also stopped at the second dot,
leaving the signature segment behind everywhere it did mask.

Forged/old inputs leaked further: compare/log/trend re-emitted a
bare verifier-env secret and cross-field repeats (labelled in
the task, quoted bare in a check name) because per-string
redaction cannot see either; a check type glued to a token
("file<sk-...>") is slug-shaped and passed _display_type; a
forged chain_v was repr-echoed by the chain verifier; lint
--json's proof_strength suggestions were never scrubbed.

Fixed at choke points: strength's canonical token-shape mask
inside redact_secrets (trigger gates in strength+report mirror
it), shaped values joining labelled_secret_values so encoded/
partial/reversed repeats scrub claim- and evidence-wide
(summarize collects from results too), report._scrub_untrusted_obj
(env + self-labelled/shaped values) behind compare/history/
log-json/chain-json/lint-json, _display_type degrading
token-cored types to a hash, chain reasons never echoing forged
fields. Explain/scaffold/data shape copies gained the JWT
signature segment and the new shapes (ASIA, whsec_, ya29.,
AGE-SECRET-KEY, gsk_, xai-, pplx-, dop_v1_, sq0atp-, r8_).

Residuals, intentional: bundle evidence copies are byte-identical
by design (SECURITY.md), the fixed claim keeps claim values so
it runs, glued prose tokens ("task-live-streaming" is not a
credential), partial slices under 12 chars, unlabelled values
indistinguishable from ordinary identifiers.
False positives pinned: author/monkey/keyboard/secretary/
tokenizer/passwordless, "password is required", "token count",
short sk-/ghp_ spellings, Asia prose, task-list/risk-management.
"""
import base64
import json
import os
import struct
import subprocess
import sys
import threading
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402
from showproof.report import _display_type, redact_text  # noqa: E402
from showproof.strength import redact_secrets  # noqa: E402

PY = sys.executable
ENV = "ENV188canaryValueXYZ9"
LAB = "LAB188canaryValueXYZ9"
SK = "sk-" + "live188CANARYabcdefghij"
GHP = "ghp_" + "188CANARYabcdefghijklmnopqrstuv"
JWT = ("eyJhbGciOiJIUzI1NiJ9.eyJjYW5hcnkxODgiOiJ4eXoxMjM0NTY3ODkwIn0"
       ".signature188canaryXYZ")
DSN_PW = "CANARY188dsnpass"
DSN = f"postgres://svc:{DSN_PW}@db.internal:5432/app"
PEM_BODY = "CANARY188pemBodyXYZabcdefghij"
AKIA = "AKIA" + "188CANARYXYZ1234"
SLACK = "xoxb-" + "1880-CANARYslackXYZ"
CANARIES = {
    "env": ENV, "lab": LAB, "sk": SK, "ghp": GHP, "jwt": JWT,
    "jwt_sig": "signature188canaryXYZ", "dsn_pw": DSN_PW,
    "pem_body": PEM_BODY, "akia": AKIA, "slack": SLACK,
    "sk_b64": base64.b64encode(SK.encode()).decode(),
    "sk_hex": SK.encode().hex(), "sk_rev": SK[::-1],
    "env_b64": base64.b64encode(ENV.encode()).decode(),
}


def assert_clean(label, text):
    leaked = [k for k, v in CANARIES.items() if v in text]
    assert not leaked, (label, leaked)


def run_cli(capsys, argv):
    try:
        code = cli_main(argv)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out + err


@pytest.fixture(autouse=True)
def _env_secret(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", ENV)


# --------------------------------------------------------- shape mask --

def test_redact_masks_bare_token_shapes():
    shapes = [
        SK, GHP, JWT, AKIA, SLACK,
        "ASIA" + "188CANARYXYZ1234",
        "whsec_" + "188CANARYabcdefghijklmnopqrst",
        "ya29." + "188CANARYabcdefghijklmnopqrst",
        "AGE-SECRET-KEY-" + "1188CANARYABCDEFGHIJKLMNOPQRSTUV",
        "gsk_" + "188CANARYabcdefghijklmnopqrstuv",
        "xai-" + "188CANARYabcdefghijklmnopqrstuv",
        "pplx-" + "188CANARYabcdefghijklmnopqrstuv",
        "dop_v1_" + "188deadbeef" * 4,
        "sq0atp-" + "188CANARYabcdefghij",
        "r8_" + "188CANARYabcdefghijklmnopqrstuv",
        "AIza" + "188CANARYabcdefghijklmnopqrstuv",
        "glpat-" + "188CANARYabcdefghij",
        "npm_" + "188CANARYabcdefghijklmnopqrstuv",
        "hf_" + "188CANARYabcdefghijklmnopqrstuv",
        "github_pat_" + "188CANARYabcdefghijklmnopqrstuv",
        "sk_" + "live_188CANARYabcdefghij",
    ]
    for shape in shapes:
        for fn in (redact_secrets, redact_text):
            out = fn(f"task {shape} end")
            assert shape not in out, (fn.__name__, shape, out)
    # Encoded/reversed repeats of a shaped value in the same text.
    text = f"{SK} {CANARIES['sk_b64']} {CANARIES['sk_rev']}"
    assert_clean("encoded-repeat", redact_secrets(text))


def test_redact_shape_false_positives_stay():
    for text in ("author=someone188", "monkey=banana188",
                 "keyboard=us188", "secretary=ann188",
                 "tokenizer=fast188", "passwordless=on188",
                 "password is required", "token count is 188",
                 "sk-123 short", "ghp_short", "Asia is a continent",
                 "task-list and risk-management notes",
                 "hf_short", "the jwt= claim is documented"):
        # jwt= is a query credential label: value masks, prose
        # around it stays; the rest is byte-identical.
        if "jwt=" in text:
            continue
        assert redact_secrets(text) == text, text
        assert redact_text(text) == text, text


def test_display_type_token_cored_degrades():
    assert _display_type({"type": "video-score"}) == "video-score"
    for raw in (SK, f"file{SK}", f"file-{GHP}", JWT):
        shown = _display_type({"type": raw})
        assert SK not in shown and GHP not in shown \
            and JWT not in shown, shown


# ------------------------------------------------------- claim surfaces --

def _png_with_text(text):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)
                              & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * 8 for _ in range(8))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"tEXt", b"Comment\x00" + text.encode())
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def _mega_claim(tmp_path):
    (tmp_path / f"{SK}.txt").write_text(
        f"hello {JWT} {DSN}\napi_key={LAB}\n"
        f"-----BEGIN " + f"PRIVATE KEY-----\n{PEM_BODY}\n"
        "-----END PRIVATE KEY-----\n", encoding="utf-8")
    (tmp_path / "note.txt").write_text("hello world\n",
                                       encoding="utf-8")
    (tmp_path / "data.csv").write_text(f"note\n{SK}\n{JWT}\n",
                                       encoding="utf-8")
    (tmp_path / "doc.md").write_text(
        f"# Title {SK}\nbody {JWT} {AKIA}\n", encoding="utf-8")
    (tmp_path / "img.png").write_bytes(_png_with_text(
        f"{SK} {JWT} api_key={LAB} bare {LAB}"))
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        z.writestr(f"{GHP}.txt", "x")
        z.writestr(f"api_key={LAB}.txt", "y")
    allc = " ".join([ENV, LAB, SK, GHP, JWT, DSN, AKIA, SLACK])
    claim = {
        "task": f"deploy {allc} api_key={LAB}",
        "claim": f"done {SK}", "agent": f"agent {JWT}",
        "id": f"id-{AKIA}",
        "checks": [
            {"type": "file", "name": f"file {SK} {JWT}",
             "path": f"{SK}.txt", "contains": JWT},
            {"type": "file", "name": "needle", "path": "note.txt",
             "contains": f"missing {GHP} {AKIA}"},
            {"type": "command", "name": f"cmd {ENV}",
             "command": [PY, "-c",
                         "import os,base64,sys;"
                         "s=os.environ['MY_SECRET'];print(s);"
                         "print(base64.b64encode(s.encode())"
                         ".decode());"
                         f"print('{SK}');"
                         f"print('{CANARIES['sk_b64']}',"
                         "file=sys.stderr)",
                         "--api-key", LAB],
             "env": {"MY_SECRET": ENV},
             "stdout_contains": "never188needle"},
            {"type": "url", "name": f"url {SLACK}",
             "url": f"http://user:{LAB}@127.0.0.1:9/p"
                    f"?api_key={LAB}",
             "headers": {"Authorization": f"Bearer {LAB}",
                         "X-Custom": SK},
             "contains": "never188"},
            {"type": "archive", "name": "arch", "path": "a.zip",
             "contains": [f"{GHP}.txt"]},
            {"type": "data", "name": "data", "path": "data.csv",
             "columns": ["note"]},
            {"type": "document", "name": "doc", "path": "doc.md",
             "contains": "never188needle"},
            {"type": "image", "name": "img", "path": "img.png"},
        ]}
    (tmp_path / "claim.json").write_text(json.dumps(claim),
                                         encoding="utf-8")
    return claim


def test_shaped_canaries_every_surface(tmp_path, capsys,
                                       monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _mega_claim(tmp_path)
    surfaces = [
        ("terminal", ["check", "claim.json", "--no-history"]),
        ("json", ["check", "claim.json", "--json",
                  "--no-history"]),
        ("markdown", ["check", "claim.json", "--markdown",
                      "--no-history"]),
        ("dry-run", ["check", "claim.json", "--dry-run"]),
        ("explain", ["explain", "claim.json"]),
        ("explain-json", ["explain", "claim.json", "--json"]),
        ("lint", ["lint", "claim.json"]),
        ("lint-json", ["lint", "claim.json", "--json"]),
        ("fix", ["fix", "claim.json", "--no-history"]),
        ("fix-json", ["fix", "claim.json", "--json",
                      "--no-history"]),
        ("verify-dir", ["verify-dir", ".", "--no-history"]),
        ("verify-dir-json", ["verify-dir", ".", "--json",
                             "--no-history"]),
        ("badge", ["badge", "claim.json", "--label",
                   f"x {SK} {JWT} {ENV}", "--no-history"]),
    ]
    for label, argv in surfaces:
        _code, text = run_cli(capsys, argv)
        assert_clean(label, text)
    # File emitters + bundle receipt surfaces + history.
    monkeypatch.setenv("GITHUB_STEP_SUMMARY",
                       str(tmp_path / "summary.md"))
    _code, text = run_cli(capsys, [
        "check", "claim.json", "--history-file", "hist.jsonl",
        "--junit", "j.xml", "--sarif", "s.sarif",
        "--bundle", "bundle", "--github-summary"])
    assert_clean("check-files-stdout", text)
    for name in ("j.xml", "s.sarif", "summary.md", "hist.jsonl",
                 "bundle/index.html", "bundle/receipt.json",
                 "bundle/receipt.md"):
        assert_clean(name, (tmp_path / name).read_text(
            encoding="utf-8", errors="replace"))
    bundle_names = "\n".join(
        str(p.relative_to(tmp_path))
        for p in (tmp_path / "bundle").rglob("*"))
    assert_clean("bundle-names", bundle_names)
    for label, argv in (
            ("log", ["log", "--history-file", "hist.jsonl"]),
            ("log-json", ["log", "--json",
                          "--history-file", "hist.jsonl"]),
            ("trend", ["log", "--trend",
                       "--history-file", "hist.jsonl"]),
            ("trend-json", ["log", "--trend", "--json",
                            "--history-file", "hist.jsonl"])):
        _code, text = run_cli(capsys, argv)
        assert_clean(label, text)
    for tool in ("showproof_check", "showproof_lint",
                 "showproof_explain"):
        result = mcp._tool_result(mcp._call(tool,
                                            {"claim": claim}))
        assert_clean("mcp-" + tool, json.dumps(result))


def test_url_echo_and_git_metadata(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = (f"echo {SK} {JWT} "
                    f"{self.headers.get('Authorization')} "
                    f"{self.path}").encode()
            self.send_response(200)
            self.send_header("X-Echo", SK)
            self.send_header("Set-Cookie", f"s={LAB}")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever,
                     daemon=True).start()
    try:
        port = server.server_address[1]
        claim = {"task": "t", "checks": [{
            "type": "url", "name": "url",
            "url": f"http://127.0.0.1:{port}/p?api_key={LAB}",
            "headers": {"Authorization": f"Bearer {LAB}",
                        "X-Custom": SK},
            "contains": "never188"}]}
        (tmp_path / "claim.json").write_text(json.dumps(claim),
                                             encoding="utf-8")
        _code, text = run_cli(capsys, ["check", "claim.json",
                                       "--json", "--no-history"])
        assert_clean("url-echo", text)
    finally:
        server.shutdown()
    # Git branch + commit subject carrying shaped/labelled values.
    subprocess.run(["git", "init", "-q", "-b", f"feat-{SK}"],
                   cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "a@b.c"],
                   cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "a"],
                   cwd=tmp_path, check=True)
    (tmp_path / "note.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "note.txt"], cwd=tmp_path,
                   check=True)
    subprocess.run(["git", "commit", "-qm",
                    f"msg {SK} {JWT} api_key={LAB} bare {LAB}"],
                   cwd=tmp_path, check=True)
    (tmp_path / "gclaim.json").write_text(json.dumps(
        {"task": "g", "checks": [{"type": "git", "name": "git",
                                  "path": "."}]}),
        encoding="utf-8")
    _code, text = run_cli(capsys, ["check", "gclaim.json",
                                   "--json", "--no-history"])
    assert_clean("git", text)


def test_verify_dir_cross_claim_repeat(tmp_path, capsys,
                                       monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "note.txt").write_text("hello\n", encoding="utf-8")
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "a-claim.json").write_text(json.dumps({
        "task": f"api_key={LAB}",
        "checks": [{"type": "file", "name": "a",
                    "path": "../note.txt"}]}), encoding="utf-8")
    (claims / "b-claim.json").write_text(json.dumps({
        "task": f"bare {LAB} {SK}",
        "checks": [{"type": "file", "name": f"b {LAB}",
                    "path": "../note.txt",
                    "contains": CANARIES["sk_b64"]}]}),
        encoding="utf-8")
    for label, argv in (
            ("vdir", ["verify-dir", "claims", "--no-history"]),
            ("vdir-json", ["verify-dir", "claims", "--json",
                           "--no-history"]),
            ("vdir-md", ["verify-dir", "claims", "--markdown",
                         "--no-history"])):
        _code, text = run_cli(capsys, argv)
        assert_clean(label, text)


# ----------------------------------------------------- forged inputs --

def test_forged_history_compare_chain(tmp_path, capsys,
                                      monkeypatch):
    monkeypatch.chdir(tmp_path)
    allc = " ".join([ENV, LAB, SK, GHP, JWT, AKIA, SLACK])
    entry = {"task": f"t api_key={LAB} {allc}",
             "claim": "claim.json", "verdict": "FAIL",
             "passed": 0, "total": 1,
             "checked_at": "2026-01-01T00:00:00Z",
             "claim_hash": SK,
             "checks": [{"name": f"c {LAB} {SK} {ENV}",
                         "type": f"file{SK}", "status": "fail"}],
             "proof_strength": {"score": 10, "grade": "weak"}}
    (tmp_path / "forged.jsonl").write_text(
        json.dumps(entry) + "\n" + json.dumps(
            {**entry, "checked_at": "2026-01-02T00:00:00Z"})
        + "\n", encoding="utf-8")
    for label, argv in (
            ("log", ["log", "--history-file", "forged.jsonl"]),
            ("log-json", ["log", "--json",
                          "--history-file", "forged.jsonl"]),
            ("trend", ["log", "--trend",
                       "--history-file", "forged.jsonl"]),
            ("trend-json", ["log", "--trend", "--json",
                            "--history-file", "forged.jsonl"])):
        _code, text = run_cli(capsys, argv)
        assert_clean("forged-" + label, text)
    forged = {"task": f"t api_key={LAB} {allc}", "verdict": "FAIL",
              "passed": 0, "total": 1, "claim_hash": SK,
              "checked_at": JWT,
              "proof_strength": {"score": 10, "grade": "weak",
                                 "weak": True},
              "checks": [{"name": f"c {LAB} {SK} {ENV}",
                          "type": f"file{SK}", "status": "fail",
                          "detail": allc}]}
    (tmp_path / "r0.json").write_text(json.dumps(forged),
                                      encoding="utf-8")
    (tmp_path / "r1.json").write_text(json.dumps(forged),
                                      encoding="utf-8")
    for label, argv in (
            ("compare", ["compare", "r0.json", "r1.json"]),
            ("compare-json", ["compare", "r0.json", "r1.json",
                              "--json"])):
        _code, text = run_cli(capsys, argv)
        assert_clean("forged-" + label, text)
    result = mcp._tool_result(mcp._call("showproof_compare", {
        "old_path": str(tmp_path / "r0.json"),
        "new_path": str(tmp_path / "r1.json")}))
    assert_clean("mcp-compare", json.dumps(result))
    # Forged chain_v is never repr-echoed.
    from showproof.chain import format_chain_report, verify_entries
    report = verify_entries([{"task": "t", "chain_v": SK,
                              "prev_hash": "0" * 64,
                              "entry_hash": "1" * 64}])
    assert_clean("chain", json.dumps(report)
                 + format_chain_report(report))


def test_badge_errors_never_echo_input():
    from showproof.badge import render_badge
    for kwargs in ({"verdict": SK, "passed": 0, "total": 1},
                   {"verdict": "FAIL", "passed": 0, "total": 1,
                    "checked_at": SK},
                   {"verdict": "FAIL", "passed": 0, "total": 1,
                    "strength_gate": {"min_strength": SK}}):
        with pytest.raises(ValueError) as excinfo:
            render_badge(**kwargs)
        assert_clean("badge-error", str(excinfo.value))
    assert_clean("badge-svg", render_badge(
        "FAIL", 0, 1, label=f"x {SK} {JWT} {ENV}"))


def test_doctor_and_precommit_scrub_shaped():
    from showproof.doctor import _safe_line, _scrub_secrets
    from showproof.precommit import _safe
    banner = f"tool 1.0 {SK} api_key={LAB} {JWT} {ENV}"
    assert_clean("doctor", _scrub_secrets(banner)
                 + _safe_line(banner))
    assert_clean("precommit", _safe(banner))


def test_init_task_shaped_secret_refused(tmp_path, capsys,
                                         monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, text = run_cli(capsys, ["init", "--task",
                                  f"deploy {SK}", "--force",
                                  "init-claim.json"])
    assert_clean("init-task", text)
    if (tmp_path / "init-claim.json").exists():
        assert_clean("init-file", (tmp_path / "init-claim.json")
                     .read_text(encoding="utf-8"))
