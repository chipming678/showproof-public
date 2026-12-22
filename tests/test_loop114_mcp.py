"""Loop-114 MCP round 5: argv handling + archive/schema parity.

Bug proven then fixed here: `showproof-mcp --help` / `--version` /
`--bogus` ignored argv entirely and started the stdio server, so a
human (or a typo'd MCP client config) hung on stdin instead of
getting help, a version, or a usage error. main() now parses argv
with argparse like the `showproof` CLI and the pre-commit entry
points: --help/--version (abbreviations included) print and exit
0 without serving or reading stdin, anything else exits 2.

Pinned alongside: entry-point parity (console script mapping,
`python -m showproof.mcp`, running mcp.py as a file, no-args
still serves), the `archive` type through MCP (engine PASS/FAIL,
safe mode, builtin fallback fail-closed, unknown-field refusal),
tool-schema drift vs the engine (advertised check types, inline
claim fields, claim.schema.json per-type fields incl. archive
and audio_stream living only on audio/video-score, builtin
implemented/unimplemented split covering every engine type and
every non-builtin field failing closed), and protocol robustness
(id shapes, lenient initialize/cursor/_meta, strict
params/arguments, garbage frames never killing the session).
"""
import io
import json
import os
import subprocess
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import __version__, mcp  # noqa: E402
from showproof.claim import CHECK_TYPES, _FIELDS  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


def run_argv(args, timeout=10):
    """Entry point with stdin held open: answering must not wait
    for EOF (the old server hung here until the client gave up)."""
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof.mcp", *args],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=ENV, cwd=ROOT)
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise AssertionError(f"showproof-mcp {args} hung (serving?)")
    out, err = proc.communicate()
    return rc, out.decode(), err.decode()


def run_server(payload: bytes, timeout=30):
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp"], input=payload,
        capture_output=True, timeout=timeout, env=ENV, cwd=ROOT)
    lines = [line for line in proc.stdout.decode().splitlines()
             if line.strip()]
    return proc.returncode, [json.loads(line) for line in lines], \
        proc.stderr


def rpc(msg_id, method, params=None):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return (json.dumps(msg) + "\n").encode()


# ------------------------------------------------------------- argv

@pytest.mark.parametrize("args", [["--help"], ["-h"], ["--hel"]])
def test_help_exits_0_without_serving(args, capsys, monkeypatch):
    stdin = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
    monkeypatch.setattr(sys, "stdin", stdin)
    assert mcp.main(args) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert out.startswith("usage: showproof-mcp [-h] [--version]")
    for tool in mcp.TOOLS:  # help names the real tools, no drift
        assert tool["name"] in out
    assert "no arguments" in out
    assert stdin.tell() == 0  # stdin never read: nothing served


@pytest.mark.parametrize("args", [["--version"], ["--vers"]])
def test_version_exits_0_without_serving(args, capsys, monkeypatch):
    stdin = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
    monkeypatch.setattr(sys, "stdin", stdin)
    assert mcp.main(args) == 0
    out, err = capsys.readouterr()
    assert out == f"showproof-mcp {__version__}\n"
    assert err == ""
    assert stdin.tell() == 0


@pytest.mark.parametrize("args", [
    ["--bogus"], ["serve"], ["-V"], ["--help=x"], ["--version=x"],
    ["claim.json"], ["--"], ["--", "claim.json"],
    ["--no-commands"], ["-"],
])
def test_unknown_argv_exits_2_without_serving(args, capsys,
                                              monkeypatch):
    stdin = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
    monkeypatch.setattr(sys, "stdin", stdin)
    assert mcp.main(args) == 2
    out, err = capsys.readouterr()
    assert out == ""  # protocol channel stays clean
    assert "usage: showproof-mcp" in err
    assert "error:" in err
    assert stdin.tell() == 0


@pytest.mark.parametrize("args,rc", [(["--help"], 0),
                                     (["--version"], 0),
                                     (["--bogus"], 2)])
def test_argv_answers_with_stdin_held_open(args, rc):
    got, out, err = run_argv(args)
    assert got == rc
    if rc == 0:
        assert out and err == ""
    else:
        assert out == "" and "unrecognized arguments" in err


def test_no_args_still_serves():
    rc, out, _ = run_server(rpc(1, "ping"))
    assert rc == 0
    assert out == [{"jsonrpc": "2.0", "id": 1, "result": {}}]


def test_help_wins_over_unknown_like_cli(capsys, monkeypatch):
    # argparse parity with the CLI/pre-commit entries: a help
    # token answers even alongside junk (there is no verdict to
    # neutralise -- the server takes no claim), but it still
    # never serves.
    stdin = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
    monkeypatch.setattr(sys, "stdin", stdin)
    assert mcp.main(["--bogus", "--help"]) == 0
    out, _ = capsys.readouterr()
    assert out.startswith("usage: showproof-mcp")
    assert stdin.tell() == 0


def test_entry_point_parity():
    # Console script, module, and direct-file runs are one main().
    # Regex, not tomllib: this guard must also run on Python 3.10
    # (tomllib is 3.11+; the unguarded import failed the 3.10 CI
    # leg and any sdist suite run on the minimum Python).
    import re
    with open(os.path.join(ROOT, "pyproject.toml")) as fh:
        scripts = dict(re.findall(
            r'^(showproof[a-z-]*) = "(showproof\.[^"]+)"',
            fh.read(), re.M))
    assert scripts["showproof-mcp"] == "showproof.mcp:main"
    assert scripts["showproof"] == "showproof.cli:main"
    for args, rc in [(["--help"], 0), (["--version"], 0),
                     (["--bogus"], 2)]:
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "src", "showproof",
                                          "mcp.py"), *args],
            input=b"", capture_output=True, timeout=10, env=ENV,
            cwd=ROOT)
        assert proc.returncode == rc, args
        if args == ["--version"]:
            assert proc.stdout.decode() == \
                f"showproof-mcp {__version__}\n"


# ---------------------------------------------------------- archive

def _zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return str(path)


def test_archive_through_mcp_engine(tmp_path):
    good = _zip(tmp_path / "r.zip",
                {"a.txt": "hello", "pkg/b.txt": "world"})
    check = {"type": "archive", "path": good, "format": "zip",
             "contains": ["a.txt", "pkg/*"],
             "not_contains": ["*.secret"], "min_members": 2,
             "max_members": 5, "max_total_bytes": 1000}
    claim = {"task": "t", "checks": [check]}
    out = mcp._call("showproof_check", {"claim": claim})
    assert out["verdict"] == "PASS"
    # Safe mode runs archive: no execution, network, or extraction.
    out = mcp._call("showproof_check",
                    {"claim": claim, "no_commands": True})
    assert out["verdict"] == "PASS"
    # Unsafe member and format lie FAIL, never PASS.
    evil = _zip(tmp_path / "evil.zip", {"../escape.txt": "x"})
    for bad in ({"type": "archive", "path": evil},
                {"type": "archive", "path": good, "format": "tar"},
                {"type": "archive",
                 "path": str(tmp_path / "missing.zip")}):
        out = mcp._call("showproof_check",
                        {"claim": {"task": "t", "checks": [bad]}})
        assert out["verdict"] == "FAIL", bad
    # Unknown archive field is a named error, not silently dropped.
    with pytest.raises(ValueError, match="unknown field.*archive"):
        mcp._call("showproof_check", {"claim": {
            "task": "t",
            "checks": [{"type": "archive", "path": good,
                        "bogus_field": 1}]}})
    # Claim-file form resolves the archive relative to the claim.
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": [
            {"type": "archive", "path": "r.zip",
             "contains": ["a.txt"]}]}))
    out = mcp._call("showproof_check",
                    {"claim_path": str(tmp_path / "claim.json")})
    assert out["verdict"] == "PASS"
    # Lint/explain know the type too.
    explained = mcp._call("showproof_explain", {"claim": claim})
    assert explained["checks"][0]["type"] == "archive"
    assert "archive" in explained["checks"][0]["will_verify"][0]


def test_archive_builtin_fails_closed(tmp_path):
    good = _zip(tmp_path / "r.zip", {"a.txt": "hello"})
    out = mcp._builtin_verify({"task": "t", "checks": [
        {"type": "archive", "path": good, "contains": ["a.txt"]}]})
    assert out["verdict"] == "FAIL"
    assert "builtin verifier cannot verify archive" in \
        out["checks"][0]["detail"]
    assert "refusing to pass unverified proof" in \
        out["checks"][0]["detail"]


# ----------------------------------------------------- schema drift

def test_tool_schema_matches_engine():
    assert [t["name"] for t in mcp.TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix",
        "showproof_lint", "showproof_explain",
        "showproof_compare"]
    for tool in mcp.TOOLS:
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert set(schema["properties"]) == \
            mcp._TOOL_ARGS[tool["name"]]
    # Advertised check types are exactly the engine's, in order.
    desc = mcp.TOOLS[0]["description"]
    listed = desc.split("Check types: ", 1)[1].split(". ", 1)[0]
    assert [t.strip() for t in listed.split(",")] == \
        list(CHECK_TYPES)
    # Inline claim fields are exactly the claim layer's top level
    # (and claim.schema.json's), additionalProperties closed.
    with open(os.path.join(ROOT, "claim.schema.json")) as fh:
        claim_schema = json.load(fh)
    assert set(mcp._INLINE_CLAIM_SCHEMA["properties"]) == \
        set(claim_schema["properties"]) == {
            "$schema", "task", "claim", "id", "agent", "include",
            "max_age_seconds", "checks", "fixed_from",
            "input_lock", "requirements",
            "requirement_map"}
    assert mcp._INLINE_CLAIM_SCHEMA["additionalProperties"] is False


def test_claim_schema_fields_match_engine():
    with open(os.path.join(ROOT, "claim.schema.json")) as fh:
        claim_schema = json.load(fh)
    subs = claim_schema["properties"]["checks"]["items"]["oneOf"]
    by_type = {}
    for sub in subs:
        ctype = sub["properties"]["type"]["const"]
        by_type[ctype] = sub
        assert set(sub["properties"]) == \
            set(_FIELDS[ctype]) | {"type", "name"}, ctype
        assert sub["additionalProperties"] is False, ctype
    assert list(by_type) == list(CHECK_TYPES)
    # The two fields that drifted before, named outright:
    # archive carries its full field set; audio_stream exists
    # only where the engine judges an audio stream.
    assert set(by_type["archive"]["properties"]) == {
        "type", "name", "path", "format", "contains",
        "not_contains", "min_members", "max_members",
        "max_total_bytes", "sha256", "max_age_seconds"}
    for ctype, sub in by_type.items():
        assert ("audio_stream" in sub["properties"]) == \
            (ctype in ("audio", "video-score")), ctype


def test_audio_stream_field_placement_through_mcp(tmp_path):
    # video + audio_stream: unknown field, named error.
    with pytest.raises(ValueError, match="unknown field.*video"):
        mcp._call("showproof_check", {"claim": {"task": "t",
            "checks": [{"type": "video", "path": "x.mp4",
                        "audio_stream": 0}]}})
    # audio/video-score + audio_stream: accepted field; the
    # verdict then judges the (missing) evidence, and a bad
    # value is a validation error, never silently ignored.
    out = mcp._call("showproof_check", {"claim": {"task": "t",
        "checks": [{"type": "audio",
                    "path": str(tmp_path / "no.mp3"),
                    "audio_stream": 0}]}})
    assert out["verdict"] == "FAIL"
    for ctype, extra in (("audio", {}),
                         ("video-score", {"min_score": 50})):
        with pytest.raises(ValueError, match="audio_stream"):
            mcp._call("showproof_check", {"claim": {"task": "t",
                "checks": [{"type": ctype, "path": "x.mp4",
                            "audio_stream": -1, **extra}]}})


def test_builtin_coverage_is_fail_closed_for_every_engine_field():
    implemented = set(mcp._BUILTIN_FIELDS)
    assert implemented | mcp._BUILTIN_UNIMPLEMENTED == \
        set(CHECK_TYPES)
    assert not implemented & mcp._BUILTIN_UNIMPLEMENTED
    assert set(mcp._CHECKS) == implemented
    for ctype in CHECK_TYPES:
        engine_fields = set(_FIELDS[ctype]) | {"type", "name"}
        if ctype in implemented:
            # Builtin never claims a field the engine lacks.
            assert mcp._BUILTIN_FIELDS[ctype] <= engine_fields
            # Every engine field it does not implement (archive-
            # style max_age_seconds, command env, ...) FAILs
            # closed instead of being silently dropped.
            for field_name in sorted(
                    engine_fields - mcp._BUILTIN_FIELDS[ctype]):
                out = mcp._builtin_verify({"task": "t", "checks": [
                    {"type": ctype, "path": "x", field_name: 1}]})
                assert out["verdict"] == "FAIL", (ctype, field_name)
                assert "cannot verify" in \
                    out["checks"][0]["detail"], (ctype, field_name)
        else:
            out = mcp._builtin_verify({"task": "t", "checks": [
                {"type": ctype, "path": "x"}]})
            assert out["verdict"] == "FAIL", ctype
            assert f"cannot verify {ctype}" in \
                out["checks"][0]["detail"], ctype


# --------------------------------------------------------- protocol

def test_protocol_id_shapes_and_leniency():
    payload = b"".join([
        rpc(0, "ping"), rpc("", "ping"), rpc(1.5, "ping"),
        # Missing jsonrpc member: lenient (wrong value is not,
        # pinned in loop 87); extra members/_meta/cursor ignored.
        b'{"id":2,"method":"ping","extra":1}\n',
        rpc(3, "tools/list", {"cursor": "bogus",
                              "_meta": {"progressToken": "x"}}),
        # tools/call before initialize, and initialize twice:
        # answered, not a session-state trap for simple clients.
        rpc(4, "initialize", {"protocolVersion": "2024-11-05"}),
        rpc(5, "initialize", {"protocolVersion": 123}),
        rpc(6, "ping"),
    ])
    rc, out, _ = run_server(payload)
    assert rc == 0
    by_id = {m["id"]: m for m in out}
    assert by_id[0]["result"] == {}
    assert by_id[""]["result"] == {}
    assert by_id[1.5]["result"] == {}
    assert by_id[2]["result"] == {}
    assert [t["name"] for t in by_id[3]["result"]["tools"]] == \
        [t["name"] for t in mcp.TOOLS]
    assert by_id[4]["result"]["protocolVersion"] == "2024-11-05"
    # Non-string protocolVersion falls back to newest spoken.
    assert by_id[5]["result"]["protocolVersion"] == \
        mcp._PROTOCOL_VERSIONS[-1]
    assert by_id[5]["result"]["serverInfo"] == {
        "name": "showproof", "version": __version__}
    assert by_id[6]["result"] == {}


def test_protocol_strict_params_and_arguments():
    payload = b"".join([
        rpc(1, "ping", []),
        rpc(2, "tools/call", {"name": "showproof_check",
                              "arguments": None}),
        rpc(3, "tools/call", {"name": "showproof_check",
                              "arguments": []}),
        rpc(4, "tools/call", {"arguments": {}}),
        rpc(5, "resources/list"),
        rpc(6, "ping"),
    ])
    rc, out, _ = run_server(payload)
    assert rc == 0
    by_id = {m["id"]: m for m in out}
    assert by_id[1]["error"]["code"] == -32602
    assert by_id[2]["error"]["code"] == -32602
    assert by_id[3]["error"]["code"] == -32602
    assert by_id[4]["error"]["code"] == -32602
    assert by_id[5]["error"]["code"] == -32601
    assert by_id[6]["result"] == {}  # session survives all of it


def test_protocol_garbage_frames_never_kill_session():
    payload = b"".join([
        b"\n  \n",
        b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n',
        b'{"jsonrpc":"2.0","id":' + b"9" * 5000 +
        b',"method":"ping"}\n',
        b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
        b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n',
        b"null\n42\n\"hi\"\n",
        rpc(3, "ping"),
    ]) + b'{"jsonrpc":"2.0","id":4,"method":"ping"}'  # no \n at EOF
    rc, out, _ = run_server(payload)
    assert rc == 0
    # Settle 220: a lone-surrogate id is an Invalid Request
    # (loop210: echoing it emits a surrogate escape strict
    # frame parsers reject; docs/integrations.md), answered
    # with id null and no surrogate escape on the wire.
    # Huge-digit id and the two-frames-one-line are parse
    # errors, non-objects invalid, and both real pings --
    # including the unterminated last frame -- are answered.
    assert out[0] == {"jsonrpc": "2.0", "id": None, "error": {
        "code": -32600,
        "message": "Invalid Request: id must be a string or number"}}
    codes = [m["error"]["code"] for m in out if "error" in m]
    assert codes == [-32600, -32700, -32700,
                     -32600, -32600, -32600]
    assert out[-2] == {"jsonrpc": "2.0", "id": 3, "result": {}}
    assert out[-1] == {"jsonrpc": "2.0", "id": 4, "result": {}}


# ------------------------------------------------------------- docs

def test_docs_and_skill_name_argv_behaviour():
    for rel in ("README.md", "docs/integrations.md",
                "skills/showproof/SKILL.md", "CHANGELOG.md"):
        with open(os.path.join(ROOT, rel)) as fh:
            text = fh.read()
        if rel == "skills/showproof/SKILL.md":
            import glob as _g
            for _f in sorted(_g.glob(os.path.join(
                    ROOT, "skills/showproof/recipes/*.md"))):
                text += open(_f).read()
        assert "showproof-mcp --help" in text, rel
        assert "--version" in text, rel
