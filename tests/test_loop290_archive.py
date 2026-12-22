"""Loop 290 archive round 8: descriptor window shadow, zip64
descriptor/local-extra ambiguity, reparse attributes, contains
trailing-spelling normalization, scaffold secret-gate parity
after secrets round 7.

Probing what rounds 1-7 left found the data-descriptor audit
binding its slice to `window`, shadowing read_at's cache, so
every multi-member streaming zip (non-seekable writer, plain
or force-zip64) FAILed as a ValueError; an 8-byte descriptor
whose compressed-size high word equals the file size matched
the 4-byte reading and left its tail as unjudged gap; a local
zip64 extra holding (file, compressed) beside a lone
compressed-size sentinel passed the all-fields judging while
spec streaming readers take the first value as the compressed
size; Windows reparse-point/device attributes passed as
regular files; contains 'a.txt '/'a.txt.' false-failed while
the forbidden gate judged the stripped spelling; and scaffold
detection (widened by secrets round 7 to dotted/leet/encoded
labels, label directories, PII and more token shapes) had
outrun its gate vocabulary, so api.key=<v>, p@ssw0rd=<v>,
token/<v>, SSN/JWT/ya29. members and .envrc/.npmrc/.netrc
scaffolded into a clean PASS. The rest of the probe list
(traversal/duplicate/link spellings, global pax path, comment/
extra secret scope, excerpt masking, glob claim rejection,
sparse/nested bombs) was sound and is pinned.
"""
import binascii
import io
import json
import os
import struct
import sys
import tarfile
import warnings
import zipfile
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.scaffold import scaffold_from_artifact  # noqa: E402

VALUE = "ABCDEFGH12345678"


def _zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buf.getvalue()


def _run(tmp_path, name, data, check=None):
    (tmp_path / name).write_bytes(data)
    claim_check = {"type": "archive", "path": name}
    claim_check.update(check or {})
    claim = parse_claim({"task": "package it",
                         "checks": [claim_check]})
    claim.base_dir = str(tmp_path)
    return run_checks(claim)[0]


def _joined(result):
    return " ".join(result.failures)


class _NonSeekable(io.RawIOBase):
    def __init__(self):
        self.buf = io.BytesIO()

    def writable(self):
        return True

    def write(self, data):
        return self.buf.write(data)

    def seekable(self):
        return False


# ------------------------------------------- data descriptors

def test_multi_member_streaming_zip_passes(tmp_path):
    # Every member carries a data descriptor; the audit used to
    # crash on the second member's local header read.
    for force in (False, True):
        sink = _NonSeekable()
        with zipfile.ZipFile(sink, "w") as archive:
            for name in ("a.txt", "b.txt", "c.txt"):
                if force:
                    with archive.open(zipfile.ZipInfo(name), "w",
                                      force_zip64=True) as stream:
                        stream.write(b"hello " + name.encode())
                else:
                    archive.writestr(name, b"hello " + name.encode())
        result = _run(tmp_path, "stream.zip", sink.buf.getvalue(),
                      {"contains": ["a.txt", "c.txt"]})
        assert result.passed, (force, result.failures)


def _manual_zip(data=b"hello", raw=None, method=0, flags=0x8,
                local_sizes=(0, 0), central_sizes=None,
                extra_local=b"", extra_central=b"",
                descriptor=None, version=20,
                ext_attr=0o100644 << 16, name=b"a.txt"):
    raw = data if raw is None else raw
    crc = binascii.crc32(raw)
    central_sizes = central_sizes or (len(data), len(raw))
    local = struct.pack(
        "<IHHHHHIIIHH", 0x04034b50, version, flags, method, 0, 0,
        crc if not flags & 0x8 else 0, local_sizes[0],
        local_sizes[1], len(name), len(extra_local)) \
        + name + extra_local + data
    if descriptor:
        local += descriptor(crc, len(data), len(raw))
    central = struct.pack(
        "<IHHHHHHIIIHHHHHII", 0x02014b50, (3 << 8) | version,
        version, flags, method, 0, 0, crc, central_sizes[0],
        central_sizes[1], len(name), len(extra_central), 0, 0, 0,
        ext_attr, 0) + name + extra_central
    eocd = struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, 1, 1,
                       len(central), len(local), 0)
    return local + central + eocd


def test_descriptor_high_word_lies_fail(tmp_path):
    honest8 = lambda c, cs, fs: struct.pack(  # noqa: E731
        "<IIQQ", 0x08074b50, c, cs, fs)
    result = _run(tmp_path, "d.zip",
                  _manual_zip(descriptor=honest8))
    assert result.passed, result.failures
    # Compressed-size high word = file size: the 4-byte reading
    # matches the central record exactly, the 8-byte reading a
    # zip64 extractor honours is a lie.
    for descriptor in (
            lambda c, cs, fs: struct.pack(
                "<IIQQ", 0x08074b50, c, cs + (fs << 32), fs),
            lambda c, cs, fs: struct.pack(
                "<IQQ", c, cs + (fs << 32), fs),
            lambda c, cs, fs: struct.pack(
                "<IIQQ", 0x08074b50, c, cs, fs + (7 << 32))):
        result = _run(tmp_path, "d.zip",
                      _manual_zip(descriptor=descriptor))
        assert not result.passed, descriptor
        assert "descriptor" in _joined(result)
    # A zip64-marked entry must carry the 8-byte spelling.
    result = _run(tmp_path, "d.zip", _manual_zip(
        version=45,
        descriptor=lambda c, cs, fs: struct.pack(
            "<IIII", 0x08074b50, c, cs, fs)))
    assert not result.passed and "descriptor" in _joined(result)
    result = _run(tmp_path, "d.zip", _manual_zip(
        version=45, local_sizes=(0xFFFFFFFF, 0xFFFFFFFF),
        extra_local=struct.pack("<HHQQ", 0x0001, 16, 0, 0),
        descriptor=honest8))
    assert result.passed, result.failures


def test_local_zip64_sentinel_reading_judged(tmp_path):
    raw = b"hello hello hello hello"
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    cdata = comp.compress(raw) + comp.flush()
    assert len(cdata) != len(raw)
    # Lone compressed-size sentinel, extra holds (file,
    # compressed): spec readers take file as compressed size.
    result = _run(tmp_path, "z.zip", _manual_zip(
        data=cdata, raw=raw, method=8, flags=0,
        local_sizes=(0xFFFFFFFF, len(raw)),
        extra_local=struct.pack("<HHQQ", 0x0001, 16,
                                len(raw), len(cdata))))
    assert not result.passed and "sentinel" in _joined(result)
    # Honest spec spelling: one value for the sentinel field.
    result = _run(tmp_path, "z.zip", _manual_zip(
        data=cdata, raw=raw, method=8, flags=0,
        local_sizes=(0xFFFFFFFF, len(raw)),
        extra_local=struct.pack("<HHQ", 0x0001, 8, len(cdata))))
    assert result.passed, result.failures
    # Central ambiguity already failed via zipfile's spec read.
    result = _run(tmp_path, "z.zip", _manual_zip(
        data=cdata, raw=raw, method=8, flags=0,
        local_sizes=(len(cdata), len(raw)),
        central_sizes=(0xFFFFFFFF, len(raw)),
        extra_central=struct.pack("<HHQQ", 0x0001, 16,
                                  len(raw), len(cdata))))
    assert not result.passed


def test_reparse_and_device_attributes_fail(tmp_path):
    for attr in (0x400, 0x40, 0x440):
        result = _run(tmp_path, "r.zip", _manual_zip(
            flags=0, local_sizes=(5, 5), ext_attr=attr))
        assert not result.passed, hex(attr)
        assert "reparse" in _joined(result)


# ------------------------------------------------- glob spelling

def test_contains_trailing_spelling_normalizes(tmp_path):
    data = _zip_bytes([("a.txt", b"x"), ("x/.env", b"s")])
    for pattern in ("a.txt ", "a.txt.", "a.txt. ", "./a.txt"):
        result = _run(tmp_path, "p.zip", data,
                      {"contains": [pattern]})
        assert result.passed, (pattern, result.failures)
    # Claim judging uses the same normalization: respelled
    # duplicates and required-and-forbidden are load errors.
    for checks in (
            [{"type": "archive", "path": "p.zip",
              "contains": ["a.txt", "a.txt "]}],
            [{"type": "archive", "path": "p.zip",
              "contains": ["a.txt."],
              "not_contains": ["a.txt"]}]):
        with pytest.raises(ClaimError):
            parse_claim({"task": "package it", "checks": checks})
    # Traversal/backslash/drive patterns are claim errors, not
    # dead gates; ** crosses directories for the forbidden gate.
    for pattern in ("../*.env", "a/../*.env", "x\\*.env",
                    "C:/*.env"):
        with pytest.raises(ClaimError):
            parse_claim({"task": "package it", "checks": [
                {"type": "archive", "path": "p.zip",
                 "not_contains": [pattern]}]})
    result = _run(tmp_path, "p.zip", data,
                  {"not_contains": ["**/.env"]})
    assert not result.passed
    # Trailing slash (directory claim) and bare spelling (file
    # claim) are distinct gates, not respelled duplicates.
    data = _zip_bytes([("dist/app.py", b"x")])
    result = _run(tmp_path, "p.zip", data,
                  {"contains": ["dist/", "dist"]})
    assert result.passed, result.failures


# ------------------------------------------- scaffold gate parity

def _scaffold_archive_result(tmp_path, monkeypatch, members):
    (tmp_path / "s.zip").write_bytes(_zip_bytes(members))
    monkeypatch.chdir(tmp_path)
    claim_data = scaffold_from_artifact("s.zip")
    assert VALUE not in json.dumps(claim_data)
    claim = parse_claim(claim_data)
    claim.base_dir = str(tmp_path)
    claim.checks = claim.checks[:1]
    return run_checks(claim)[0]


def test_scaffold_secret_gate_parity(tmp_path, monkeypatch):
    base = [("README.md", b"hello world readme content here")]
    secret_names = [
        f"api.key={VALUE}.txt", f"p@ssw0rd={VALUE}.txt",
        f"api%5Fkey%3D{VALUE}.txt", f"ap1_key={VALUE}.txt",
        f"a p i _ k e y = {VALUE}.txt", f"auth={VALUE}.txt",
        f"session={VALUE}.txt", f"token/{VALUE}.txt",
        f"api_key/{VALUE}.txt", f"secret/{VALUE}/x.txt",
        "123-45-6789.txt", "4111-1111-1111-1111.txt",
        "378282246310005.txt", "john.doe@gmail.com.txt",
        "DE89370400440532013000.txt",
        "eyJ" + f"hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
        f"signature{VALUE}.txt",
        f"ya29.{VALUE}{VALUE}.txt", f"whsec_{VALUE}{VALUE}.txt",
        f"gsk_{VALUE}{VALUE}.txt",
        ".envrc", ".npmrc", ".netrc", ".pypirc",
    ]
    for name in secret_names:
        result = _scaffold_archive_result(
            tmp_path, monkeypatch, base + [(name, b"x")])
        assert not result.passed, name
    # Nested secret shapes trip the same gate.
    for inner_name in (f"api.key={VALUE}.txt",
                       f"token/{VALUE}.txt", "123-45-6789.txt"):
        inner = _zip_bytes([(inner_name, b"x"), ("ok.txt", b"y")])
        result = _scaffold_archive_result(
            tmp_path, monkeypatch, base + [("inner.zip", inner)])
        assert not result.passed, inner_name
    # An honest package still scaffolds to a PASS.
    result = _scaffold_archive_result(tmp_path, monkeypatch, base + [
        ("auth/login.py", b"x"), ("session/store.py", b"y"),
        ("tokenizer/model.txt", b"m")])
    assert result.passed, result.failures


# ------------------------------------------------- pinned sound

def test_traversal_duplicate_link_pins(tmp_path):
    for name in ("//server/share", "C:x", "a/..", "a/../../.env"):
        result = _run(tmp_path, "t.zip",
                      _zip_bytes([(name, b"s"), ("a.txt", b"x")]))
        assert not result.passed, name
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        data = _zip_bytes([("d/", b""), ("d/", b""),
                           ("a.txt", b"x")])
    result = _run(tmp_path, "d.zip", data)
    assert not result.passed and "duplicate" in _joined(result)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w",
                      format=tarfile.GNU_FORMAT) as archive:
        for name, kind, target in (
                ("link", tarfile.SYMTYPE, "/etc"),
                ("hard", tarfile.LNKTYPE, "/etc/passwd")):
            info = tarfile.TarInfo(name)
            info.type = kind
            info.linkname = target
            archive.addfile(info)
        info = tarfile.TarInfo("a.txt")
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))
    result = _run(tmp_path, "links.tar", buf.getvalue())
    assert not result.passed and "link member" in _joined(result)
    # A pax linkpath on a regular member is inert metadata;
    # a global pax path renames (and is judged) like a local one.
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w",
                      format=tarfile.PAX_FORMAT) as archive:
        info = tarfile.TarInfo("a.txt")
        info.size = 1
        info.pax_headers = {"linkpath": "/etc/passwd"}
        archive.addfile(info, io.BytesIO(b"x"))
    result = _run(tmp_path, "p.tar", buf.getvalue())
    assert result.passed, result.failures


def _tar_header(name, size, typeflag=b"0"):
    head = bytearray(512)
    head[0:len(name)] = name
    head[100:108] = b"%07o\0" % 0o644
    head[124:136] = b"%011o\0" % size
    head[136:148] = b"%011o\0" % 0
    head[148:156] = b"        "
    head[156:157] = typeflag
    head[257:263] = b"ustar\0"
    head[263:265] = b"00"
    head[148:156] = b"%06o\0 " % sum(head)
    return bytes(head)


def test_global_pax_path_and_comment_scope_pins(tmp_path):
    def record(key, value):
        body = f" {key}={value}\n".encode()
        size = len(body) + 1
        while len(str(size)) + len(body) != size:
            size = len(str(size)) + len(body)
        return str(size).encode() + body

    payload = record("path", "../.env")
    pad = lambda data: data + b"\0" * ((-len(data)) % 512)  # noqa: E731
    data = _tar_header(b"pax_global", len(payload), b"g") \
        + pad(payload) + _tar_header(b"a.txt", 1) + pad(b"x") \
        + b"\0" * 1024
    result = _run(tmp_path, "g.tar", data)
    assert not result.passed and "traversal" in _joined(result)
    # Comments/unknown extras judge nothing and leak nothing
    # (documented scope: member paths only).
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        info = zipfile.ZipInfo("a.txt")
        info.comment = f"api_key={VALUE}".encode()
        payload = f"api_key={VALUE}".encode()
        info.extra = struct.pack("<HH", 0x9999, len(payload)) \
            + payload
        archive.writestr(info, b"x")
        archive.comment = f"api_key={VALUE}".encode()
    result = _run(tmp_path, "c.zip", buf.getvalue())
    assert result.passed, result.failures
    assert VALUE not in json.dumps(result.evidence) \
        + _joined(result)


def test_excerpt_masking_pins(tmp_path):
    # Labelled member masks its bare sibling in the receipt,
    # in a contains-failure excerpt past the listing, and
    # across the nested boundary.
    data = _zip_bytes([(f"api_key={VALUE}.txt", b"x"),
                       (f"{VALUE}.txt", b"hello")])
    result = _run(tmp_path, "m.zip", data)
    assert result.passed, result.failures
    assert VALUE not in json.dumps(result.evidence)
    members = [(f"{VALUE}.txt", b"x")] \
        + [(f"f{i}.txt", b"x") for i in range(25)] \
        + [(f"api_key={VALUE}.txt", b"x")]
    result = _run(tmp_path, "m.zip", _zip_bytes(members),
                  {"contains": ["missing.txt"]})
    assert not result.passed
    assert VALUE not in json.dumps(result.evidence) \
        + _joined(result)
    inner = _zip_bytes([(f"api_key={VALUE}.txt", b"x")])
    data = _zip_bytes([("inner.zip", inner),
                       (f"{VALUE}.txt", b"x")])
    result = _run(tmp_path, "m.zip", data)
    assert result.passed, result.failures
    assert VALUE not in json.dumps(result.evidence)


def test_bomb_budget_pins(tmp_path):
    # Sparse real size counts toward the byte bound.
    sparse = tmp_path / "sparse.bin"
    with open(sparse, "wb") as fh:
        fh.seek(5_000_000)
        fh.write(b"end")
    with tarfile.open(tmp_path / "sparse.tar", "w",
                      format=tarfile.PAX_FORMAT) as archive:
        archive.add(sparse, arcname="sparse.bin")
    claim = parse_claim({"task": "package it", "checks": [
        {"type": "archive", "path": "sparse.tar",
         "max_total_bytes": 1000}]})
    claim.base_dir = str(tmp_path)
    result = run_checks(claim)[0]
    assert not result.passed
    assert result.evidence["total_bytes"] >= 5_000_000
    # Nested expansion spends the same verification budget.
    inner = _zip_bytes([("big.bin", b"\0" * 2_000_000)])
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("inner.zip", inner)]),
                  {"max_total_bytes": 1000})
    assert not result.passed
    # A member expanding past its declared size stops there.
    raw = b"hello hello hello hello"
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    cdata = comp.compress(raw) + comp.flush()
    result = _run(tmp_path, "bomb.zip", _manual_zip(
        data=cdata, raw=raw, method=8, flags=0,
        local_sizes=(len(cdata), 5),
        central_sizes=(len(cdata), 5)))
    assert not result.passed
