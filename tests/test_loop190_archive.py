"""Loop 190 archive round 5: renamed nested archives and pax
mode/size spellings.

Probing what rounds 1-4 left found nested archives that renaming
hid from the scan: a prepended-stub zip renamed data.bin (found
by unzip from its end record, not by its first bytes), a v7 tar
renamed data.bin (no ustar magic; only the header checksum says
tar), and over-cap members renamed past their format (compressed
tar streams, ISO descriptors 32KiB in, dmg koly trailers and
stub-zip end records in the tail). SCHILY.filemode/realsize pax
spellings also disagreed with the judged mode/size unchecked.
The rest of the probe list (comments, global/duplicate pax,
concatenated streams, AES methods, depth, glob spelling) was
sound and is pinned.
"""
import bz2
import gzip
import io
import json
import lzma
import os
import struct
import sys
import tarfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks_archive  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402


def _zip_bytes(members, comment=None, file_comments=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w",
                         compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            if file_comments and name in file_comments:
                info.comment = file_comments[name]
            archive.writestr(info, data)
        if comment:
            archive.comment = comment
    return buf.getvalue()


def _tar_bytes(members, fmt=tarfile.USTAR_FORMAT):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=fmt) as archive:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _v7_bytes(members):
    """Ustar bytes with the magic/prefix zeroed and checksums
    refixed: a v7 tar only its header checksum identifies."""
    data = bytearray(_tar_bytes(members))
    offset = 0
    while offset + 512 <= len(data) and data[offset:offset + 1] != b"\0":
        size = int(data[offset + 124:offset + 135]
                   .split(b"\0")[0].strip() or b"0", 8)
        data[offset + 257:offset + 512] = b"\0" * 255
        data[offset + 148:offset + 156] = b" " * 8
        data[offset + 148:offset + 156] = (
            "%06o\0 " % sum(data[offset:offset + 512])).encode()
        offset += 512 + ((size + 511) // 512) * 512
    return bytes(data)


def _run(tmp_path, name, data, check=None):
    (tmp_path / name).write_bytes(data)
    claim_check = {"type": "archive", "path": name}
    claim_check.update(check or {})
    claim = parse_claim({"task": "package it", "checks": [claim_check]})
    claim.base_dir = str(tmp_path)
    return run_checks(claim)[0]


def _joined(result):
    return " ".join(result.failures)


# ------------------------------------------- renamed nested archives

def test_nested_stub_zip_renamed_is_scanned(tmp_path):
    evil = _zip_bytes([(".env", b"secret")])
    for payload in (b"STUBSTUB" + evil,
                    b"STUB" + evil + b"GARBAGEGARBAGE"):
        result = _run(tmp_path, "outer.zip",
                      _zip_bytes([("data.bin", payload),
                                  ("a.txt", b"x")]),
                      {"not_contains": ["*.env"]})
        assert not result.passed, result.failures
        assert "data.bin/.env" in _joined(result)
    # A clean zip renamed data.bin is scanned, not refused:
    # its members are claimable under the outer path.
    clean = _zip_bytes([("inner.txt", b"x")])
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("data.bin", clean), ("a.txt", b"x")]),
                  {"contains": ["data.bin/inner.txt"],
                   "not_contains": ["*.env"]})
    assert result.passed, result.failures


def test_nested_v7_tar_renamed_is_scanned(tmp_path):
    evil = _v7_bytes([(".env", b"secret"), ("a.txt", b"x")])
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("data.bin", evil), ("a.txt", b"x")]),
                  {"not_contains": ["*.env"]})
    assert not result.passed
    assert "data.bin/.env" in _joined(result)
    clean = _v7_bytes([("inner.txt", b"x")])
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("data.bin", clean), ("a.txt", b"x")]),
                  {"contains": ["data.bin/inner.txt"]})
    assert result.passed, result.failures
    # Top-level v7 was already judged member by member.
    result = _run(tmp_path, "plain.tar", evil,
                  {"not_contains": ["*.env"]})
    assert not result.passed and ".env" in _joined(result)


def test_over_cap_renamed_nested_archive_fails(tmp_path, monkeypatch):
    # Archive caps moved to checks_archive; patch there.
    monkeypatch.setattr(checks_archive, "_ARCHIVE_NESTED_CAP", 1000)
    big_tar = _tar_bytes([(".env", b"s"),
                          ("pad.bin", os.urandom(5000))])
    payloads = {
        "gzip tar": gzip.compress(big_tar),
        "bzip2 tar": bz2.compress(big_tar),
        "xz tar": lzma.compress(big_tar),
        "iso": b"\0" * 32768 + b"\x01CD001\x01" + os.urandom(5000),
        "dmg": os.urandom(5000) + b"koly" + b"\0" * 508,
        "stub zip": b"STUB" * 100 + _zip_bytes(
            [(".env", b"s"), ("pad.bin", os.urandom(3000))]),
        "v7 tar": _v7_bytes([(".env", b"s"),
                             ("pad.bin", os.urandom(3000))]),
    }
    for label, payload in payloads.items():
        assert len(payload) > 1000, label
        result = _run(tmp_path, "outer.zip",
                      _zip_bytes([("data.bin", payload),
                                  ("a.txt", b"x")]),
                      {"not_contains": ["*.env"]})
        assert not result.passed, (label, result.failures)
        assert "in-memory scan cap" in _joined(result), label
    # A big plain member renamed data.bin still passes: only
    # archive-shaped bytes are unverifiable over the cap.
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("data.bin", os.urandom(5000)),
                              ("a.txt", b"x")]))
    assert result.passed, result.failures


# ------------------------------------------------------- pax spellings

def _pax_tar(pax, name="a.txt", data=b"hi", global_pax=None):
    buf = io.BytesIO()
    kwargs = {"pax_headers": global_pax} if global_pax else {}
    with tarfile.open(fileobj=buf, mode="w",
                      format=tarfile.PAX_FORMAT, **kwargs) as archive:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        if pax:
            info.pax_headers = pax
        archive.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_schily_filemode_and_realsize_lies_fail(tmp_path):
    for value in ("0104755", "4755", "0120777", "0100755",
                  "not-octal"):
        result = _run(tmp_path, "a.tar",
                      _pax_tar({"SCHILY.filemode": value}))
        assert not result.passed, (value, result.failures)
        assert "SCHILY.filemode" in _joined(result), value
    # A filemode agreeing with the header mode is inert metadata.
    result = _run(tmp_path, "a.tar",
                  _pax_tar({"SCHILY.filemode": "0100644"}))
    assert result.passed, result.failures
    # Global filemode applies to every following member.
    result = _run(tmp_path, "a.tar",
                  _pax_tar(None, global_pax={
                      "SCHILY.filemode": "0104755"}))
    assert not result.passed
    assert "SCHILY.filemode" in _joined(result)
    # Sparse real size past the judged size breaks the total.
    result = _run(tmp_path, "a.tar",
                  _pax_tar({"SCHILY.realsize": "999999"}),
                  {"max_total_bytes": 1000})
    assert not result.passed
    assert "SCHILY.realsize" in _joined(result)
    result = _run(tmp_path, "a.tar",
                  _pax_tar({"SCHILY.realsize": "2"}))
    assert result.passed, result.failures


def _header(name, size, typeflag=b"0"):
    head = bytearray(512)
    head[0:len(name)] = name.encode()
    head[100:108] = b"0000644\0"
    head[124:136] = ("%011o\0" % size).encode()
    head[136:148] = b"00000000000\0"
    head[148:156] = b" " * 8
    head[156:157] = typeflag
    head[257:263] = b"ustar\0"
    head[263:265] = b"00"
    head[148:156] = ("%06o\0 " % sum(head)).encode()
    return bytes(head)


def _pax_record(key, value):
    body = f" {key}={value}\n".encode()
    length = len(body) + 2
    while len(str(length)) + len(body) != length:
        length = len(str(length)) + len(body)
    return str(length).encode() + body


def _pax_block(records, typeflag):
    payload = b"".join(records)
    return _header("pax", len(payload), typeflag) + payload \
        + b"\0" * ((512 - len(payload) % 512) % 512)


def _member(name, data):
    return _header(name, len(data)) + data \
        + b"\0" * ((512 - len(data) % 512) % 512)


def test_global_and_duplicate_pax_judged_by_final_spelling(tmp_path):
    # A global header mid-archive renames/privileges what follows.
    data = _member("first.txt", b"x") \
        + _pax_block([_pax_record("path", "../.env")], b"g") \
        + _member("a.txt", b"hi") + b"\0" * 1024
    result = _run(tmp_path, "a.tar", data,
                  {"not_contains": ["*.env"]})
    assert not result.passed and "../.env" in _joined(result)
    data = _member("first.txt", b"x") \
        + _pax_block([_pax_record("security.capability", "x")], b"g") \
        + _member("a.txt", b"hi") + b"\0" * 1024
    result = _run(tmp_path, "a.tar", data)
    assert not result.passed
    assert "security.capability" in _joined(result)
    # Duplicate pax keys: last occurrence wins (GNU tar and
    # tarfile agree), and the final spelling is what is judged.
    for records, passed in (
            ([_pax_record("path", "a.txt"),
              _pax_record("path", "../.env")], False),
            ([_pax_record("path", "../.env"),
              _pax_record("path", "a.txt")], True)):
        data = _pax_block(records, b"x") + _member("a.txt", b"hi") \
            + b"\0" * 1024
        result = _run(tmp_path, "a.tar", data,
                      {"not_contains": ["*.env"]})
        assert result.passed is passed, result.failures


def test_old_gnu_sparse_counts_real_size(tmp_path):
    head = bytearray(512)
    head[0:10] = b"sparse.bin"
    head[100:108] = b"0000644\0"
    head[124:136] = ("%011o\0" % 3).encode()
    head[136:148] = b"00000000000\0"
    head[148:156] = b" " * 8
    head[156:157] = b"S"
    head[257:263] = b"ustar "
    head[386:398] = ("%011o\0" % 5000000).encode()
    head[398:410] = ("%011o\0" % 3).encode()
    head[483:495] = ("%011o\0" % 5000003).encode()
    head[148:156] = ("%06o\0 " % sum(head)).encode()
    data = bytes(head) + b"end" + b"\0" * 509 + b"\0" * 1024
    result = _run(tmp_path, "sparse.tar", data,
                  {"max_total_bytes": 1000})
    assert not result.passed
    assert "5000003" in _joined(result)


# --------------------------------------------------------- pinned sound

def test_comments_are_not_members_and_never_echoed(tmp_path):
    # contains/not_contains judge member paths, not comments or
    # member contents; a comment secret must still never reach
    # the receipt.
    secret = b"api_key=SECRETVALUE123"
    result = _run(tmp_path, "a.zip",
                  _zip_bytes([("a.txt", b"hi")], comment=secret,
                             file_comments={"a.txt": secret}),
                  {"not_contains": ["*.env"]})
    assert result.passed, result.failures
    assert "SECRETVALUE123" not in json.dumps(result.evidence) \
        + _joined(result)
    result = _run(tmp_path, "a.tar",
                  _pax_tar({"comment": secret.decode()}),
                  {"not_contains": ["*.env"]})
    assert result.passed, result.failures
    assert "SECRETVALUE123" not in json.dumps(result.evidence) \
        + _joined(result)
    # Member content is likewise not a member path.
    result = _run(tmp_path, "a.zip",
                  _zip_bytes([("a.txt", b"the .env file")]),
                  {"not_contains": ["*.env"]})
    assert result.passed, result.failures


def test_concatenated_streams_and_xz_checks(tmp_path):
    plain = _tar_bytes([("a.txt", b"hi")])
    evil = _tar_bytes([(".env", b"s")])
    for label, encode in (("gz", gzip.compress),
                          ("bz2", bz2.compress),
                          ("xz", lzma.compress)):
        result = _run(tmp_path, f"a.tar.{label}",
                      encode(plain) + encode(evil),
                      {"not_contains": ["*.env"]})
        assert not result.passed, label
        result = _run(tmp_path, f"a.tar.{label}",
                      encode(plain) + encode(b"\0" * 1024))
        assert result.passed, (label, result.failures)
        result = _run(tmp_path, f"a.tar.{label}",
                      encode(plain) + b"GARBAGE!")
        assert not result.passed, label
    for check in (lzma.CHECK_NONE, lzma.CHECK_CRC32,
                  lzma.CHECK_CRC64, lzma.CHECK_SHA256):
        result = _run(tmp_path, "a.tar.xz",
                      lzma.compress(plain, check=check))
        assert result.passed, (check, result.failures)


def test_aes_method_and_patched_flag_fail(tmp_path):
    base = _zip_bytes([("a.txt", b"hello world" * 10)])
    for method in (99, 98, 9):  # WinZip AES, PPMd, Deflate64
        data = bytearray(base)
        data[8:10] = struct.pack("<H", method)
        at = data.find(b"PK\x01\x02")
        data[at + 10:at + 12] = struct.pack("<H", method)
        result = _run(tmp_path, "a.zip", bytes(data))
        assert not result.passed, method
    data = bytearray(base)  # flag bit 5: compressed patched data
    for offset in (6, data.find(b"PK\x01\x02") + 8):
        flags = struct.unpack("<H", data[offset:offset + 2])[0]
        data[offset:offset + 2] = struct.pack("<H", flags | 0x20)
    result = _run(tmp_path, "a.zip", bytes(data))
    assert not result.passed


def test_hardlink_to_outside_member_fails(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        info = tarfile.TarInfo("a.txt")
        info.size = 2
        archive.addfile(info, io.BytesIO(b"hi"))
        link = tarfile.TarInfo("link")
        link.type = tarfile.LNKTYPE
        link.linkname = "/etc/passwd"
        archive.addfile(link)
    result = _run(tmp_path, "a.tar", buf.getvalue())
    assert not result.passed and "link member" in _joined(result)


def test_nested_depth_exactness(tmp_path):
    leaf = _zip_bytes([("leaf.txt", b"x")])
    level1 = _zip_bytes([("inner.zip", leaf)])
    # Two nested levels scan and the leaf is claimable.
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("inner.zip", level1)]),
                  {"contains": ["inner.zip/inner.zip/leaf.txt"]})
    assert result.passed, result.failures
    # A third nested level is unverifiable, not a pass.
    level2 = _zip_bytes([("inner.zip", level1)])
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("inner.zip", level2)]))
    assert not result.passed
    assert "deeper than 2 levels" in _joined(result)


def test_contains_glob_spelling_and_member_metadata_scope(tmp_path):
    # Patterns are globs: [1] is a character class, [[] a literal.
    result = _run(tmp_path, "a.zip",
                  _zip_bytes([("file1.txt", b"x")]),
                  {"contains": ["file[1].txt"]})
    assert result.passed, result.failures
    result = _run(tmp_path, "a.zip",
                  _zip_bytes([("file[1].txt", b"x")]),
                  {"contains": ["file[[]1].txt"]})
    assert result.passed, result.failures
    # contains proves a file member, not its exec bit or mtime;
    # max_age_seconds judges the archive file itself.
    info = zipfile.ZipInfo("tool")
    info.external_attr = 0o100644 << 16
    info.date_time = (1980, 1, 1, 0, 0, 0)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(info, b"#!/bin/sh\n")
    result = _run(tmp_path, "a.zip", buf.getvalue(),
                  {"contains": ["tool"], "max_age_seconds": 3600})
    assert result.passed, result.failures
