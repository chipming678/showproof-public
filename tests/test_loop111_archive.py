"""Loop 111 archive follow-up: scaffold + adversarial archive hunt.

Loop 108 added the `archive` check; this round attacks what it
missed. `init --from release.zip` scaffolded a generic size-only
file claim (a corrupt/unsafe/secret package of the right length
passed); directory entries carrying payload hid bytes (and, in
tar, later members) from the count; zip fifo/device/socket modes
passed as regular files; case/unicode/lookalike twins, Windows-
rewritten spellings (".env.", ".env ", ADS, reserved names), and
control/bidi member names slipped the duplicate and not_contains
gates; zip/tar bytes named .7z/.rar/.tar.bz2 (wrong compression)
passed as format lies; nested archives were never scanned, so a
secret or traversal member zipped inside the package was
invisible; the 1GiB verification budget was per-member, so two
600MB members each spent a fresh budget; a truncated compressed
tar crashed the check instead of FAILing corrupt; multi-volume
zips passed on a partial member list.
"""
import hashlib
import io
import json
import os
import stat
import struct
import sys
import tarfile
import unicodedata
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks_archive  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import explain_claim, lint_claim  # noqa: E402
from showproof.mcp import _builtin_verify, _call  # noqa: E402
from showproof.scaffold import ScaffoldError, scaffold_from_artifact  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.watch import watched_paths  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _zip(path, members):
    with zipfile.ZipFile(path, "w",
                         compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            if isinstance(name, tuple):  # (name, unix mode)
                info = zipfile.ZipInfo(name[0])
                info.create_system = 3
                info.external_attr = name[1] << 16
                archive.writestr(info, data)
            else:
                archive.writestr(name, data)
    return path


def _tar(path, members, mode="w", fmt=None):
    kwargs = {"format": fmt} if fmt else {}
    with tarfile.open(path, mode, **kwargs) as archive:
        for name, data in members:
            if isinstance(name, tarfile.TarInfo):
                info = name
                if data is not None:
                    info.size = len(data)
                archive.addfile(
                    info, io.BytesIO(data) if data is not None else None)
            else:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    return path


def _run(check, base, **kwargs):
    claim = parse_claim({"task": "package it", "checks": [check]})
    claim.base_dir = str(base)
    return run_checks(claim, **kwargs)[0]


def _joined(result):
    return " ".join(result.failures)


# ------------------------------------------------------------- scaffold

def test_scaffold_zip_measures_members_not_just_size(tmp_path):
    pkg = _zip(str(tmp_path / "release.zip"),
               [("dist/app.py", b"print(1)\n"), ("README.md", b"hi"),
                ("dist/", b"")])
    claim = scaffold_from_artifact(
        pkg, claim_path=str(tmp_path / "c.json"), task="ship the app")
    kinds = [c["type"] for c in claim["checks"]]
    assert kinds == ["archive", "file", "command"], kinds
    archive = claim["checks"][0]
    assert archive["format"] == "zip"
    assert "README.md" in archive["contains"]
    assert "dist/app.py" in archive["contains"]
    assert archive["min_members"] == 2
    assert archive["max_members"] > 2  # rebuild slack
    assert "sha256" not in archive  # a rebuild must still pass
    parsed = parse_claim(claim)
    parsed.base_dir = str(tmp_path)
    results = run_checks(parsed)
    assert all(r.passed for r in results), [r.failures for r in results]
    warnings = [w["message"] for w in lint_claim(parsed)]
    assert not any("archive" in w for w in warnings), warnings
    assert proof_strength(parsed)["score"] >= 50
    # A legitimate rebuild (one more member, still in bounds) passes;
    # dropping a pinned member fails.
    _zip(pkg, [("dist/app.py", b"print(2)\n"), ("README.md", b"hi"),
               ("CHANGELOG.md", b"new")])
    assert all(r.passed for r in run_checks(parsed))
    _zip(pkg, [("README.md", b"hi"), ("CHANGELOG.md", b"new")])
    assert not all(r.passed for r in run_checks(parsed))


def test_scaffold_tar_gz_and_glob_escaping(tmp_path):
    pkg = _tar(str(tmp_path / "release.tar.gz"),
               [("./pkg/data[1].txt", b"rows"), ("./README.md", b"hi")],
               mode="w:gz")
    claim = scaffold_from_artifact(
        pkg, claim_path=str(tmp_path / "c.json"), task="ship")
    archive = claim["checks"][0]
    assert archive["format"] == "tar"
    assert "pkg/data[[]1[]].txt" in archive["contains"]
    parsed = parse_claim(claim)
    parsed.base_dir = str(tmp_path)
    assert all(r.passed for r in run_checks(parsed))


def test_scaffold_secret_member_never_pinned_and_gate_fails(tmp_path):
    pkg = _zip(str(tmp_path / "release.zip"),
               [("app.py", b"x"), ("config/.env", b"SECRET=hunter2"),
                ("keys/id_rsa", b"private"), ("README.md", b"hi")])
    claim = scaffold_from_artifact(
        pkg, claim_path=str(tmp_path / "c.json"), task="ship")
    blob = json.dumps(claim)
    assert ".env" not in json.dumps(claim["checks"][0]["contains"])
    assert "id_rsa" not in json.dumps(claim["checks"][0]["contains"])
    assert "hunter2" not in blob
    parsed = parse_claim(claim)
    parsed.base_dir = str(tmp_path)
    results = run_checks(parsed)
    assert not results[0].passed  # secret gate, not fitted away
    assert "forbidden member" in _joined(results[0])
    # Removing the secrets passes the same claim.
    _zip(pkg, [("app.py", b"x"), ("README.md", b"hi"),
               ("extra.txt", b"y"), ("more.txt", b"z")])
    assert run_checks(parsed)[0].passed


def test_scaffold_refuses_unsafe_empty_corrupt_and_foreign(tmp_path):
    cases = []
    cases.append(_zip(str(tmp_path / "evil.zip"),
                      [("../escape.txt", b"x"), ("ok.txt", b"y")]))
    cases.append(_zip(str(tmp_path / "empty.zip"), []))
    cases.append(_zip(str(tmp_path / "dup.zip"),
                      [("A.txt", b"1"), ("a.txt", b"2")]))
    fake = tmp_path / "fake.zip"
    fake.write_bytes(b"just text, not a package")
    cases.append(str(fake))
    cases.append(_tar(str(tmp_path / "lie.tar.bz2"),
                      [("a.txt", b"x")], mode="w:gz"))
    for path in cases:
        try:
            scaffold_from_artifact(path, task="ship")
        except ScaffoldError:
            continue
        raise AssertionError(f"scaffolded a bad archive: {path}")
    for name in ("release.7z", "release.rar"):
        path = tmp_path / name
        path.write_bytes(b"7z\xbc\xaf'\x1c" + b"\0" * 64)
        try:
            scaffold_from_artifact(str(path), task="ship")
        except ScaffoldError as exc:
            assert "only zip/tar" in str(exc)
        else:
            raise AssertionError(f"scaffolded {name}")
    # Every member secret-looking: nothing honest to pin.
    only_secret = _zip(str(tmp_path / "secret.zip"),
                       [(".env", b"SECRET=x")])
    try:
        scaffold_from_artifact(only_secret, task="ship")
    except ScaffoldError:
        pass
    else:
        raise AssertionError("scaffolded an all-secret archive")


def test_scaffold_cli_init_from_archive(tmp_path):
    from showproof.cli import main as cli_main
    _zip(str(tmp_path / "release.zip"),
         [("app.py", b"x"), ("README.md", b"hi")])
    claim_path = tmp_path / "c.json"
    rc = cli_main(["init", str(claim_path), "--from",
                   str(tmp_path / "release.zip"), "--task", "ship"])
    assert rc == 0
    claim = json.loads(claim_path.read_text())
    assert claim["checks"][0]["type"] == "archive"
    # Unsafe archive: exit 2 and no claim file left behind.
    _zip(str(tmp_path / "evil.zip"), [("../x", b"y"), ("a.txt", b"z")])
    bad_claim = tmp_path / "bad.json"
    rc = cli_main(["init", str(bad_claim), "--from",
                   str(tmp_path / "evil.zip"), "--task", "ship"])
    assert rc == 2 and not bad_claim.exists()


# ---------------------------------------------------- member-name gates

def test_directory_payload_and_special_zip_modes_fail(tmp_path):
    _zip(str(tmp_path / "dirpay.zip"),
         [("dist/", b"X" * 10000), ("a.txt", b"x")])
    result = _run({"type": "archive", "path": "dirpay.zip",
                   "max_total_bytes": 100}, tmp_path)
    assert not result.passed and "directory member carries" in _joined(result)
    info = tarfile.TarInfo("dist/")
    info.type = tarfile.DIRTYPE
    _tar(str(tmp_path / "tdir.tar"),
         [("a.txt", b"x"), (info, b"X" * 5000), (".env", b"s")])
    result = _run({"type": "archive", "path": "tdir.tar",
                   "not_contains": ["*.env"]}, tmp_path)
    assert not result.passed and "directory member carries" in _joined(result)
    for label, mode in [("fifo", stat.S_IFIFO | 0o644),
                        ("dev", stat.S_IFCHR | 0o644),
                        ("sock", stat.S_IFSOCK | 0o644)]:
        _zip(str(tmp_path / f"{label}.zip"),
             [((label, mode), b"payload"), ("a.txt", b"x")])
        result = _run({"type": "archive", "path": f"{label}.zip"},
                      tmp_path)
        assert not result.passed, label
        assert "special member" in _joined(result), label


def test_case_unicode_lookalike_twins_are_duplicates(tmp_path):
    twins = [
        [("A.txt", b"1"), ("a.txt", b"2")],
        [(unicodedata.normalize("NFC", "café.txt"), b"1"),
         (unicodedata.normalize("NFD", "café.txt"), b"2")],
        [("README.md", b"1"), ("RЕADME.md", b"2")],  # Cyrillic Е
        [("./a.txt", b"1"), ("a.txt", b"2")],
        [("dist/", b""), ("dist", b"x")],
    ]
    for i, members in enumerate(twins):
        _zip(str(tmp_path / f"twin{i}.zip"), members)
        result = _run({"type": "archive", "path": f"twin{i}.zip"},
                      tmp_path)
        assert not result.passed, members
        assert "duplicate" in _joined(result), members


def test_windows_rewritten_and_control_names_fail(tmp_path):
    bad = [".env.", ".env ", "a.txt:hidden", "CON", "nul.txt",
           "a\x1b[31mRED.txt", "b\u202eevil.txt", "c\u200b.txt"]
    for i, name in enumerate(bad):
        _zip(str(tmp_path / f"bad{i}.zip"),
             [(name, b"s"), ("ok.txt", b"x")])
        result = _run({"type": "archive", "path": f"bad{i}.zip",
                       "not_contains": ["*.env"]}, tmp_path)
        assert not result.passed, repr(name)
        assert "unsafe archive member" in _joined(result), repr(name)


def test_not_contains_folds_case_and_lookalikes(tmp_path):
    for i, name in enumerate(["config/.ENV", "config/.еnv",
                              "config/.env.local"]):
        _zip(str(tmp_path / f"env{i}.zip"),
             [(name, b"s"), ("a.txt", b"x")])
        result = _run({"type": "archive", "path": f"env{i}.zip",
                       "not_contains": ["*.env", "*.env.*"]}, tmp_path)
        assert not result.passed, name
        assert "forbidden member" in _joined(result), name
    # Positive contains stays literal: the Cyrillic spelling is
    # not the claimed member.
    _zip(str(tmp_path / "look.zip"), [("RЕADME.md", b"x")])
    result = _run({"type": "archive", "path": "look.zip",
                   "contains": ["README.md"]}, tmp_path)
    assert not result.passed


def test_member_name_encodings(tmp_path):
    # cp437 zip name (no UTF-8 flag) decodes and can be claimed.
    path = tmp_path / "cp437.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("cafXXXX.txt", b"x")
    raw = bytearray(path.read_bytes())
    at = raw.find(b"cafXXXX.txt")
    raw[at + 3:at + 7] = "é".encode("cp437") + b"   "
    raw[raw.rfind(b"cafXXXX.txt") + 3:
        raw.rfind(b"cafXXXX.txt") + 7] = "é".encode("cp437") + b"   "
    path.write_bytes(raw)
    result = _run({"type": "archive", "path": "cp437.zip",
                   "contains": ["café   .txt"]}, tmp_path)
    assert result.passed, result.failures
    # Undecodable tar name bytes: unsafe, never a surrogate receipt.
    _tar(str(tmp_path / "badname.tar"), [("aXXXX.txt", b"x")])
    raw = bytearray((tmp_path / "badname.tar").read_bytes())
    raw[1:5] = b"\xff\xfe\x80\x81"
    raw[148:156] = b"        "
    raw[148:156] = ("%06o\0 " % sum(raw[:512])).encode()
    (tmp_path / "badname.tar").write_bytes(raw)
    result = _run({"type": "archive", "path": "badname.tar"}, tmp_path)
    assert not result.passed and "undecodable" in _joined(result)
    json.dumps(result.evidence)  # receipt stays serializable
    # Invalid UTF-8 zip name with the UTF-8 flag: corrupt FAIL.
    _zip(str(tmp_path / "badname.zip"), [("aXXXX.txt", b"x")])
    raw = bytearray((tmp_path / "badname.zip").read_bytes())
    at = raw.find(b"aXXXX.txt")
    raw[at + 1:at + 5] = b"\xff\xfe\x80\x81"
    raw[6:8] = struct.pack("<H", 0x800)
    cent = raw.find(b"PK\x01\x02")
    raw[cent + 8:cent + 10] = struct.pack("<H", 0x800)
    cat = raw.rfind(b"aXXXX.txt")
    raw[cat + 1:cat + 5] = b"\xff\xfe\x80\x81"
    (tmp_path / "badname.zip").write_bytes(raw)
    result = _run({"type": "archive", "path": "badname.zip"}, tmp_path)
    assert not result.passed and "corrupt" in _joined(result)


# ------------------------------------------------------------ formats

def test_format_lies_fail_honestly(tmp_path):
    _zip(str(tmp_path / "fake.7z"), [("a.txt", b"x")])
    _tar(str(tmp_path / "fake.rar"), [("a.txt", b"x")])
    _tar(str(tmp_path / "x.tar.bz2"), [("a.txt", b"x")], mode="w:gz")
    _tar(str(tmp_path / "x.tar.gz"), [("a.txt", b"x")], mode="w")
    _tar(str(tmp_path / "x.tar.xz"), [("a.txt", b"x")], mode="w:bz2")
    _tar(str(tmp_path / "x.gz"), [("a.txt", b"x")], mode="w:gz")
    for name in ("fake.7z", "fake.rar", "x.tar.bz2", "x.tar.gz",
                 "x.tar.xz", "x.gz"):
        result = _run({"type": "archive", "path": name}, tmp_path)
        assert not result.passed, name
        assert "named like" in _joined(result), (name, result.failures)
    # Honest names for every supported compression pass.
    for name, mode in [("ok.tar", "w"), ("ok.tar.gz", "w:gz"),
                       ("ok.tgz", "w:gz"), ("ok.tar.bz2", "w:bz2"),
                       ("ok.tar.xz", "w:xz")]:
        _tar(str(tmp_path / name), [("a.txt", b"x")], mode=mode)
        result = _run({"type": "archive", "path": name,
                       "contains": ["a.txt"]}, tmp_path)
        assert result.passed, (name, result.failures)
    # Real 7z/rar bytes: unsupported, said plainly.
    for name, magic in [("real.7z", b"7z\xbc\xaf'\x1c"),
                        ("real.rar", b"Rar!\x1a\x07\x01\x00")]:
        (tmp_path / name).write_bytes(magic + b"\0" * 100)
        result = _run({"type": "archive", "path": name}, tmp_path)
        assert not result.passed
        assert "only zip/tar verify" in _joined(result)


def test_zip64_data_descriptor_pax_gnu_long_names(tmp_path):
    path = tmp_path / "z64.zip"
    with zipfile.ZipFile(path, "w", allowZip64=True) as archive:
        with archive.open(zipfile.ZipInfo("a.txt"), "w",
                          force_zip64=True) as stream:
            stream.write(b"hello")
    result = _run({"type": "archive", "path": "z64.zip",
                   "contains": ["a.txt"]}, tmp_path)
    assert result.passed, result.failures

    class NonSeekable(io.RawIOBase):
        def __init__(self):
            self.buf = io.BytesIO()

        def writable(self):
            return True

        def write(self, data):
            return self.buf.write(data)

        def seekable(self):
            return False

    sink = NonSeekable()
    with zipfile.ZipFile(sink, "w") as archive:
        archive.writestr("a.txt", b"hello")  # data descriptor
    (tmp_path / "dd.zip").write_bytes(sink.buf.getvalue())
    result = _run({"type": "archive", "path": "dd.zip",
                   "contains": ["a.txt"]}, tmp_path)
    assert result.passed, result.failures

    long_name = "a/" + "b" * 150 + "/file.txt"
    for label, fmt in [("pax", tarfile.PAX_FORMAT),
                       ("gnu", tarfile.GNU_FORMAT)]:
        _tar(str(tmp_path / f"{label}.tar"), [(long_name, b"x")],
             fmt=fmt)
        result = _run({"type": "archive", "path": f"{label}.tar",
                       "contains": [long_name]}, tmp_path)
        assert result.passed, (label, result.failures)


def test_sparse_tar_counts_real_size_and_truncated_tar_fails(tmp_path):
    sparse = tmp_path / "sparse.bin"
    with open(sparse, "wb") as fh:
        fh.seek(5_000_000)
        fh.write(b"end")
    with tarfile.open(tmp_path / "sparse.tar", "w",
                      format=tarfile.PAX_FORMAT) as archive:
        archive.add(sparse, arcname="sparse.bin")
    result = _run({"type": "archive", "path": "sparse.tar",
                   "max_total_bytes": 1000}, tmp_path)
    assert not result.passed
    assert "5000003" in _joined(result)
    _tar(str(tmp_path / "trunc.tar.gz"), [("a.txt", b"x" * 10000)],
         mode="w:gz")
    raw = (tmp_path / "trunc.tar.gz").read_bytes()
    (tmp_path / "trunc.tar.gz").write_bytes(raw[:len(raw) // 2])
    result = _run({"type": "archive", "path": "trunc.tar.gz"}, tmp_path)
    assert not result.passed
    assert "corrupt" in _joined(result)
    assert "check errored" not in _joined(result)


def test_multi_volume_zip_fails(tmp_path):
    _zip(str(tmp_path / "split.zip"), [("a.txt", b"x")])
    raw = (tmp_path / "split.zip").read_bytes()
    (tmp_path / "split.zip").write_bytes(b"PK\x07\x08" + raw)
    result = _run({"type": "archive", "path": "split.zip"}, tmp_path)
    assert not result.passed and "multi-volume" in _joined(result)
    # EOCD claiming disk 1 of a set.
    _zip(str(tmp_path / "disk.zip"), [("a.txt", b"x")])
    raw = bytearray((tmp_path / "disk.zip").read_bytes())
    at = raw.rfind(b"PK\x05\x06")
    raw[at + 4:at + 6] = struct.pack("<H", 1)
    (tmp_path / "disk.zip").write_bytes(raw)
    result = _run({"type": "archive", "path": "disk.zip"}, tmp_path)
    assert not result.passed and "multi-volume" in _joined(result)


# -------------------------------------------------------------- nested

def _inner_zip(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w",
                         compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buf.getvalue()


def test_nested_archive_scanned_under_outer_path(tmp_path):
    _zip(str(tmp_path / "outer.zip"),
         [("inner.zip", _inner_zip([("../evil", b"x"),
                                    (".env", b"s"),
                                    ("ok.txt", b"y")])),
          ("a.txt", b"x")])
    result = _run({"type": "archive", "path": "outer.zip",
                   "not_contains": ["*.env"]}, tmp_path)
    assert not result.passed
    joined = _joined(result)
    assert "inner.zip/../evil" in joined
    assert "inner.zip/.env" in joined
    assert result.evidence["nested_member_count"] >= 2
    # A clean nested package passes and its members are claimable.
    _zip(str(tmp_path / "clean.zip"),
         [("dist/app.whl", _inner_zip([("app/__init__.py", b"x")])),
          ("README.md", b"hi")])
    result = _run({"type": "archive", "path": "clean.zip",
                   "contains": ["dist/app.whl/app/__init__.py"],
                   "not_contains": ["*.env"]}, tmp_path)
    assert result.passed, result.failures
    # Nested format lie / empty / unsupported all fail closed.
    _zip(str(tmp_path / "lie.zip"),
         [("dist/app.whl", b"not a wheel"), ("a.txt", b"x")])
    result = _run({"type": "archive", "path": "lie.zip"}, tmp_path)
    assert not result.passed and "nested archive" in _joined(result)
    _zip(str(tmp_path / "emptyinner.zip"),
         [("inner.zip", _inner_zip([])), ("a.txt", b"x")])
    result = _run({"type": "archive", "path": "emptyinner.zip"},
                  tmp_path)
    assert not result.passed and "empty package" in _joined(result)
    _zip(str(tmp_path / "foreign.zip"),
         [("inner.7z", b"7z\xbc\xaf'\x1c" + b"\0" * 32),
          ("a.txt", b"x")])
    result = _run({"type": "archive", "path": "foreign.zip"}, tmp_path)
    assert not result.passed and "nested 7z/rar" in _joined(result)
    # Nested expansion spending the claimed bound fails
    # explicitly, even though the outer total is inside it.
    _zip(str(tmp_path / "expand.zip"),
         [("inner.zip", _inner_zip([("big.bin", b"\0" * 5000)])),
          ("a.txt", b"x")])
    result = _run({"type": "archive", "path": "expand.zip",
                   "max_total_bytes": 1000}, tmp_path)
    assert not result.passed
    assert "verification budget" in _joined(result)
    # Depth beyond the scan bound fails unverifiable, not passes.
    deep = _inner_zip([("leaf.txt", b"x")])
    for _ in range(3):
        deep = _inner_zip([("inner.zip", deep)])
    _zip(str(tmp_path / "deep.zip"), [("inner.zip", deep)])
    result = _run({"type": "archive", "path": "deep.zip"}, tmp_path)
    assert not result.passed and "deeper than" in _joined(result)


# ---------------------------------------------------------------- caps

def test_verification_budget_is_cumulative(tmp_path, monkeypatch):
    monkeypatch.setattr(checks_archive, "_ARCHIVE_VERIFY_CAP", 1000)
    _zip(str(tmp_path / "two.zip"),
         [("a.bin", b"\0" * 800), ("b.bin", b"\0" * 800)])
    result = _run({"type": "archive", "path": "two.zip"}, tmp_path)
    assert not result.passed
    assert result.evidence["contents_verified"] is False
    assert "verification cap" in _joined(result)
    # A compression bomb against a claimed bound fails on the bound.
    monkeypatch.setattr(checks_archive, "_ARCHIVE_VERIFY_CAP",
                        1024 * 1024 * 1024)
    _zip(str(tmp_path / "bomb.zip"), [("big.bin", b"\0" * (5 << 20))])
    result = _run({"type": "archive", "path": "bomb.zip",
                   "max_total_bytes": 1000}, tmp_path)
    assert not result.passed and "max_total_bytes 1000" in _joined(result)


def test_member_cap_fails_unverifiable(tmp_path, monkeypatch):
    monkeypatch.setattr(checks_archive, "_ARCHIVE_MEMBER_CAP", 3)
    _zip(str(tmp_path / "many.zip"),
         [(f"f{i}.txt", b"x") for i in range(6)])
    result = _run({"type": "archive", "path": "many.zip"}, tmp_path)
    assert not result.passed and "over 3 members" in _joined(result)


# ---------------------------------------------- parity: strength/lint/mcp

def test_strength_lint_explain_mcp_parity(tmp_path):
    huge = parse_claim({"task": "ship", "checks": [
        {"type": "archive", "path": "r.zip",
         "contains": ["dist/app.whl"], "max_members": 10 ** 6,
         "max_total_bytes": 10 ** 15}]})
    sane = parse_claim({"task": "ship", "checks": [
        {"type": "archive", "path": "r.zip",
         "contains": ["dist/app.whl"], "max_members": 50,
         "max_total_bytes": 10 ** 6}]})
    warnings = [w["message"] for w in lint_claim(huge)]
    assert any("max_total_bytes is past" in w for w in warnings)
    assert any("max_members is past" in w for w in warnings)
    assert not any("past the" in w["message"]
                   for w in lint_claim(sane))
    huge_spec = proof_strength(huge)["components"]["specificity"]["points"]
    sane_spec = proof_strength(sane)["components"]["specificity"]["points"]
    assert sane_spec > huge_spec
    text = json.dumps(explain_claim(sane))
    assert "nested" in text and "case/unicode-twin" in text
    # MCP engine parity: a real archive passes, a secret fails;
    # the builtin fallback still fails closed.
    _zip(str(tmp_path / "r.zip"), [("dist/app.whl",
                                    _inner_zip([("a.py", b"x")])),
                                   ("README.md", b"hi")])
    claim = {"task": "ship", "checks": [
        {"type": "archive", "path": str(tmp_path / "r.zip"),
         "contains": ["dist/app.whl"], "not_contains": ["*.env"]}]}
    payload = _call("showproof_check", {"claim": claim})
    assert payload["verdict"] == "PASS", payload
    _zip(str(tmp_path / "r.zip"), [(".env", b"s"), ("README.md", b"hi")])
    payload = _call("showproof_check", {"claim": claim})
    assert payload["verdict"] == "FAIL", payload
    verdict = _builtin_verify(claim)
    assert verdict["verdict"] == "FAIL"
    assert "cannot verify" in verdict["checks"][0]["detail"]


# ------------------------------------------- bundle / watch / dir / fix

def test_bundle_never_copies_the_archive(tmp_path):
    _zip(str(tmp_path / "r.zip"),
         [("a.txt", b"hello"), (".env", b"SECRET=hunter2")])
    claim = parse_claim({"task": "ship", "checks": [
        {"type": "archive", "path": "r.zip",
         "not_contains": ["*.env"]}]})
    claim.base_dir = str(tmp_path)
    bundle = tmp_path / "bundle"
    results = run_checks(claim, bundle_dir=str(bundle))
    assert not results[0].passed
    assert "bundle_copy" not in results[0].evidence
    copied = [p for p in bundle.rglob("*") if p.is_file()] \
        if bundle.exists() else []
    for path in copied:
        assert path.read_bytes() != (tmp_path / "r.zip").read_bytes()
        assert b"hunter2" not in path.read_bytes()


def test_watch_verify_dir_and_fix_interaction(tmp_path):
    from showproof.cli import main as cli_main
    from showproof.fix import fix_claim
    _zip(str(tmp_path / "r.zip"), [("a.txt", b"x")])
    claim = {"task": "ship", "checks": [
        {"type": "archive", "path": "r.zip", "contains": ["a.txt"]}]}
    parsed = parse_claim(claim)
    parsed.base_dir = str(tmp_path)
    paths = watched_paths(str(tmp_path / "claim.json"), parsed)
    assert str(tmp_path / "r.zip") in paths
    # verify-dir runs the archive claim (and safe mode with it).
    claims_dir = tmp_path / "claims"
    claims_dir.mkdir()
    (claims_dir / "pkg.claim.json").write_text(json.dumps(
        {"task": "ship", "checks": [
            {"type": "archive", "path": "../r.zip",
             "contains": ["a.txt"]}]}))
    assert cli_main(["verify-dir", str(claims_dir),
                     "--no-commands", "--no-history"]) == 0
    # fix cannot repair a missing member and must not touch the
    # original archive or invent a .fixed package.
    before = hashlib.sha256((tmp_path / "r.zip").read_bytes()).hexdigest()
    claim_path = tmp_path / "fixme.json"
    claim_path.write_text(json.dumps(
        {"task": "ship", "checks": [
            {"type": "archive", "path": "r.zip",
             "contains": ["missing.txt"]}]}))
    report = fix_claim(str(claim_path))
    assert report["after"]["verdict"] == "FAIL", report
    after = hashlib.sha256((tmp_path / "r.zip").read_bytes()).hexdigest()
    assert before == after
    assert not list(tmp_path.glob("*.fixed.*"))


def test_docs_and_skill_cover_scaffold_and_nested():
    for rel in ("docs/claim-format.md", "docs/scaffold.md",
                "CHANGELOG.md"):
        text = open(os.path.join(ROOT, rel)).read()
        assert "archive" in text, rel
    # Skill core routes extra check types to recipes/checks.md.
    import glob as _g
    skill = open(os.path.join(
        ROOT, "skills/showproof/SKILL.md")).read()
    for _f in sorted(_g.glob(os.path.join(
            ROOT, "skills/showproof/recipes/*.md"))):
        skill += open(_f).read()
    assert "archive" in skill
    scaffold_doc = open(os.path.join(ROOT, "docs/scaffold.md")).read()
    assert "nested" in scaffold_doc or "secret" in scaffold_doc
    claim_doc = open(os.path.join(ROOT, "docs/claim-format.md")).read()
    assert "nested" in claim_doc
