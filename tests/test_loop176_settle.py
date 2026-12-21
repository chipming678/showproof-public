"""Loop 176 (settle): claim-error prefix contract.

History r6 found loop56 failing: strict-JSON claim errors had
gained a filename prefix ("error: claim.json: lone surrogate...")
while the test still expected the unprefixed form. Auditing every
claim-load path showed the prefix is the right contract -- most
errors already carried it (schema, YAML with line, oversize,
empty, UTF-16) -- and the defects were the paths that did not:

- missing / FIFO / dangling-symlink / directory named the file
  as a suffix ("claim file not found: x"), the directory twice;
- an unreadable claim escaped as a bare PermissionError (CLI
  printed the errno form, API/MCP got no ClaimError), and a
  NUL/surrogate/int/empty path argument crashed or named nothing;
- `watch`'s fail-fast pre-check worded directory/FIFO/dangling
  differently from `check` on the same file;
- verify-dir printed "[ERROR] name: dir/name: ..." -- the same
  file twice on one line;
- the MCP builtin fallback dropped the filename on most load
  errors (oversize, non-UTF-8, duplicate key, invalid JSON,
  empty, UTF-16-no-BOM misreported as invalid JSON) while its
  YAML errors carried it, called a directory/FIFO/dangling
  symlink plain "not found", let a sniffed NaN fall through to
  YAML, and accepted lone surrogates the engine rejects.

Contract settled here and in claim.py's module docstring: every
claim-load failure starts "{source}: " naming the file that
contains the problem, exactly once as a prefix (YAML parse
"{source}:{line}: ", schema "{source}: checks[i]: ", inline
"{source}: " with the caller's label). CLI adds only "error: ",
verify-dir only "[ERROR] " (plus the claim name when the detail
names a different file, e.g. an included suite), MCP only
"error: ". Exceptions that inherently name more: include cycles
spell the chain, a missing include prefixes the including file
and names the referenced file in the body, and the directory
error repeats the path inside its suggested verify-dir command.
"""
import json
import os

import pytest

from showproof import mcp
from showproof.claim import ClaimError, load_claim, parse_claim
from showproof.cli import main as cli_main

VALID = '{"task":"t","checks":[{"type":"file","path":"x"}]}'


def _write(tmp_path, name, data):
    path = tmp_path / name
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    return str(path)


def _load_error(path):
    with pytest.raises(ClaimError) as excinfo:
        load_claim(path)
    return str(excinfo.value)


def _assert_prefixed_once(message, path):
    assert message.startswith(path + ":"), message
    assert message.count(path) == 1, message


# ---------------------------------------------------------- engine

@pytest.mark.parametrize("name,body,fragment", [
    ("dup.json", '{"task":"a","task":"b","checks":[]}',
     "duplicate key 'task' in claim JSON"),
    ("surr.json", json.dumps(
        {"task": "bad\ud800",
         "checks": [{"type": "file", "path": "x"}]}),
     "lone surrogate in claim JSON string"),
    ("nan.json",
     '{"checks":[{"type":"json","data":{},"key":"a",'
     '"equals":NaN}]}',
     "NaN is not valid JSON"),
    ("inf.json",
     '{"checks":[{"type":"json","data":{},"key":"a",'
     '"equals":1e999}]}',
     "is not finite JSON"),
    ("inv.json", "{nope", "invalid JSON:"),
    ("unk.json", '{"chekcs":[]}', "unknown top-level field(s)"),
    ("unkf.json",
     '{"checks":[{"type":"file","path":"x","bogus":1}]}',
     "checks[0]: unknown field(s) for file check"),
    ("miss.json", '{"task":"t"}', "missing required field 'checks'"),
    ("num.json", "42", "claim must be a mapping"),
    ("empty.json", "", "empty claim file"),
    ("empty.yaml", "  \n", "empty claim file"),
    ("empty.claim", "", "empty claim file"),
    ("dup.yaml", "task: a\ntask: b\nchecks:\n"
                 "  - type: file\n    path: x\n",
     ":2: duplicate key 'task' in claim YAML"),
    ("inv.yaml", "task: [unclosed\n", ":1: unbalanced inline list"),
    ("unk.yaml", "chekcs: []\n", "unknown top-level field(s)"),
    ("surr.yaml", 'task: "bad\\ud800"\nchecks:\n'
                  "  - type: file\n    path: x\n",
     ":1: invalid unicode escape"),
    ("dup.claim", '{"task":"a","task":"b","checks":[]}',
     "duplicate key 'task' in claim JSON"),
    ("surr.claim", json.dumps(
        {"task": "bad\ud800",
         "checks": [{"type": "file", "path": "x"}]}),
     "lone surrogate in claim JSON string"),
    ("nan.claim",
     '{"checks":[{"type":"json","data":{},"key":"a",'
     '"equals":NaN}]}',
     "NaN is not valid JSON"),
    ("bad.claim", "task: [unclosed\n",
     ":1: unbalanced inline list"),
    ("u16.json", VALID.encode("utf-16-le"),
     "contains a NUL byte (UTF-16 or binary file?)"),
    ("u16.yaml", "task: t\n".encode("utf-16-le"),
     "contains a NUL byte (UTF-16 or binary file?)"),
    ("u16b.json", VALID.encode("utf-16"),
     "claim file is not UTF-8 text"),
    ("badutf.json", b'{"task":"\xff","checks":[]}',
     "claim file is not UTF-8 text"),
])
def test_engine_error_names_file_once_as_prefix(
        tmp_path, name, body, fragment):
    path = _write(tmp_path, name, body)
    message = _load_error(path)
    _assert_prefixed_once(message, path)
    assert fragment in message


def test_engine_oversize_missing_fifo_dangling_prefixed(tmp_path):
    big = tmp_path / "big.json"
    with open(big, "wb") as fh:
        fh.seek(16 * 1024 * 1024)
        fh.write(b"x")
    message = _load_error(str(big))
    _assert_prefixed_once(message, str(big))
    assert "claim file is over 16MB" in message

    missing = str(tmp_path / "nope.json")
    assert _load_error(missing) == \
        f"{missing}: claim file not found (check the path, or " \
        f"write one with `showproof init <path>`)"

    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "fifo.json"
        os.mkfifo(fifo)
        assert _load_error(str(fifo)) == \
            f"{fifo}: claim file not found (not a regular file)"

    dangle = tmp_path / "dangle.json"
    os.symlink("gone.json", dangle)
    assert _load_error(str(dangle)) == \
        f"{dangle}: claim file not found (dangling symlink)"


def test_engine_directory_prefix_and_verify_dir_hint(tmp_path):
    # The one documented repetition: the suggested command.
    message = _load_error(str(tmp_path))
    assert message.startswith(
        f"{tmp_path}: claim path is a directory, "
        f"not a claim file")
    assert "verify-dir" in message
    assert "not found" not in message


def test_engine_unreadable_is_claim_error_prefixed(tmp_path):
    path = _write(tmp_path, "unread.json", VALID)
    os.chmod(path, 0)
    try:
        try:
            with open(path):
                pass
        except OSError:
            pass
        else:
            pytest.skip("chmod 0 still readable here")
        message = _load_error(path)
    finally:
        os.chmod(path, 0o644)
    _assert_prefixed_once(message, path)
    assert "claim file is not readable (Permission denied)" \
        in message


@pytest.mark.parametrize("bad", ["a\x00b.json", "bad\ud800.json",
                                 "", 0, None])
def test_engine_bad_path_argument_is_claim_error(bad):
    with pytest.raises(ClaimError):
        load_claim(bad)


def test_engine_include_errors_name_the_right_file(tmp_path):
    child = _write(tmp_path, "child-bad.json",
                   '{"task":"a","task":"b","checks":[]}')
    parent = _write(tmp_path, "parent.json", json.dumps(
        {"include": ["child-bad.json"],
         "checks": [{"type": "file", "path": "x"}]}))
    message = _load_error(parent)
    # The broken file is the child, named once; not the parent.
    _assert_prefixed_once(message, child)
    assert parent not in message

    parent2 = _write(tmp_path, "parent2.json", json.dumps(
        {"include": ["gone.json"],
         "checks": [{"type": "file", "path": "x"}]}))
    message = _load_error(parent2)
    assert message.startswith(parent2 + ": included claim "
                              "not found")
    assert "gone.json" in message

    selfish = _write(tmp_path, "self.json", json.dumps(
        {"include": ["self.json"],
         "checks": [{"type": "file", "path": "x"}]}))
    message = _load_error(selfish)
    assert message.startswith("claim include cycle detected: ")
    assert message.count("self.json") == 2  # the chain, by design


def test_inline_errors_carry_source_label_once():
    with pytest.raises(ClaimError) as excinfo:
        parse_claim({"chekcs": []})
    assert str(excinfo.value).startswith(
        "<claim>: unknown top-level field(s)")
    with pytest.raises(ClaimError) as excinfo:
        parse_claim({"task": "bad\ud800",
                     "checks": [{"type": "file", "path": "x"}]})
    assert str(excinfo.value) == \
        "<claim>: lone surrogate in claim string; " \
        "not valid Unicode text"


# ------------------------------------------------------------- CLI

def test_cli_adds_only_error_prefix(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "dup.json",
           '{"task":"a","task":"b","checks":[]}')
    assert cli_main(["check", "dup.json", "--no-history"]) == 2
    err = capsys.readouterr().err
    assert err == "error: dup.json: duplicate key 'task' " \
                  "in claim JSON\n"
    assert cli_main(["check", "nope.json", "--no-history"]) == 2
    assert capsys.readouterr().err == \
        "error: nope.json: claim file not found (check the " \
        "path, or write one with `showproof init <path>`)\n"


def test_watch_precheck_words_like_check(tmp_path, monkeypatch,
                                         capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sub").mkdir()
    if hasattr(os, "mkfifo"):
        os.mkfifo(tmp_path / "fifo.json")
    os.symlink("gone.json", tmp_path / "dangle.json")
    for target in ("sub", "fifo.json", "dangle.json", "nope.json"):
        if target == "fifo.json" and not hasattr(os, "mkfifo"):
            continue
        assert cli_main(["check", target, "--no-history"]) == 2
        check_err = capsys.readouterr().err
        assert cli_main(["watch", target]) == 2
        assert capsys.readouterr().err == check_err, target


def test_verify_dir_names_each_file_once(tmp_path, monkeypatch,
                                         capsys):
    monkeypatch.chdir(tmp_path)
    claims = tmp_path / "claims"
    (claims / "shared").mkdir(parents=True)
    _write(claims, "bad-claim.json",
           '{"task":"a","task":"b","checks":[]}')
    _write(claims / "shared", "base.json",
           '{"task":"a","task":"b","checks":[]}')
    _write(claims, "parent-claim.json", json.dumps(
        {"include": ["shared/base.json"],
         "checks": [{"type": "file", "path": "x"}]}))
    assert cli_main(["verify-dir", "claims", "--no-history"]) == 2
    out = capsys.readouterr().out
    # Own-file error: path once, no "[ERROR] name: dir/name:".
    assert "[ERROR] claims/bad-claim.json: duplicate key" in out
    assert out.count("bad-claim.json") == 1
    # Included-suite error: claim name plus the suite's own
    # prefix -- two different files, each named once.
    assert "[ERROR] parent-claim.json: " \
           "claims/shared/base.json: duplicate key" in out
    assert out.count("parent-claim.json") == 1
    assert out.count("base.json") == 1


def test_verify_dir_json_detail_names_right_file(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    claims = tmp_path / "claims"
    (claims / "shared").mkdir(parents=True)
    _write(claims / "shared", "base.json",
           '{"task":"a","task":"b","checks":[]}')
    _write(claims, "parent-claim.json", json.dumps(
        {"include": ["shared/base.json"],
         "checks": [{"type": "file", "path": "x"}]}))
    assert cli_main(["verify-dir", "claims", "--json",
                     "--no-history"]) == 2
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    (entry,) = report["checks"]
    assert entry["name"] == \
        "parent-claim.json: claim failed to load"
    assert entry["detail"].startswith(
        "claims/shared/base.json: duplicate key")
    assert entry["detail"].count("base.json") == 1


# ------------------------------------------------------------- MCP

def test_mcp_engine_surface_matches_cli(tmp_path):
    path = _write(tmp_path, "dup.json",
                  '{"task":"a","task":"b","checks":[]}')
    with pytest.raises(ClaimError) as excinfo:
        mcp._resolve_claim({"claim_path": path})
    assert str(excinfo.value) == _load_error(path)
    with pytest.raises(ValueError) as excinfo:
        mcp._call("showproof_check", {"claim_path": path})
    assert str(excinfo.value) == _load_error(path)
    with pytest.raises(ClaimError) as excinfo:
        mcp._resolve_claim({"claim": {"chekcs": []}})
    assert str(excinfo.value).startswith(
        "<inline claim>: unknown top-level field(s)")


@pytest.mark.parametrize("name,body", [
    ("dup.json", '{"task":"a","task":"b","checks":[]}'),
    ("surr.json", json.dumps(
        {"task": "bad\ud800",
         "checks": [{"type": "file", "path": "x"}]})),
    ("nan.json",
     '{"checks":[{"type":"json","data":{},"key":"a",'
     '"equals":NaN}]}'),
    ("nan.claim",
     '{"checks":[{"type":"json","data":{},"key":"a",'
     '"equals":NaN}]}'),
    ("inf.json",
     '{"checks":[{"type":"json","data":{},"key":"a",'
     '"equals":1e999}]}'),
    ("inv.json", "{nope"),
    ("empty.json", ""),
    ("dup.yaml", "task: a\ntask: b\nchecks:\n"
                 "  - type: file\n    path: x\n"),
    ("u16.json", VALID.encode("utf-16-le")),
    ("u16.yaml", "task: t\n".encode("utf-16-le")),
    ("badutf.json", b'{"task":"\xff","checks":[]}'),
])
def test_mcp_fallback_error_equals_engine(tmp_path, name, body):
    # The builtin fallback (engine unavailable) must report the
    # same broken claim with the same words as load_claim.
    path = _write(tmp_path, name, body)
    with pytest.raises(ValueError) as excinfo:
        mcp._load_claim({"claim_path": path})
    assert str(excinfo.value) == _load_error(path)


def test_mcp_fallback_missing_fifo_dangling_directory(tmp_path):
    missing = str(tmp_path / "nope.json")
    with pytest.raises(ValueError) as excinfo:
        mcp._load_claim({"claim_path": missing})
    assert str(excinfo.value) == _load_error(missing)

    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "fifo.json"
        os.mkfifo(fifo)
        with pytest.raises(ValueError) as excinfo:
            mcp._load_claim({"claim_path": str(fifo)})
        assert str(excinfo.value) == _load_error(str(fifo))

    dangle = tmp_path / "dangle.json"
    os.symlink("gone.json", dangle)
    with pytest.raises(ValueError) as excinfo:
        mcp._load_claim({"claim_path": str(dangle)})
    assert str(excinfo.value) == _load_error(str(dangle))

    with pytest.raises(ValueError) as excinfo:
        mcp._load_claim({"claim_path": str(tmp_path)})
    assert str(excinfo.value).startswith(
        f"{tmp_path}: claim path is a directory, "
        f"not a claim file")


def test_mcp_fallback_oversize_and_unreadable(tmp_path):
    big = tmp_path / "big.json"
    with open(big, "wb") as fh:
        fh.seek(16 * 1024 * 1024)
        fh.write(b"x")
    with pytest.raises(ValueError) as excinfo:
        mcp._load_claim({"claim_path": str(big)})
    assert str(excinfo.value) == _load_error(str(big))

    path = _write(tmp_path, "unread.json", VALID)
    os.chmod(path, 0)
    try:
        try:
            with open(path):
                pass
        except OSError:
            pass
        else:
            pytest.skip("chmod 0 still readable here")
        with pytest.raises(ValueError) as excinfo:
            mcp._load_claim({"claim_path": path})
        assert str(excinfo.value) == _load_error(path)
    finally:
        os.chmod(path, 0o644)
