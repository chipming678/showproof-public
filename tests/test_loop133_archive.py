"""Loop 133 archive round 3: structure past the member list.

Loop 111 hardened member names/nesting/caps, but the check still
stopped at the member list: a tar with a second archive appended
after its EOF blocks, a gzip tar with a corrupt CRC or missing
trailer, and bz2/xz trailing garbage all passed
contents_verified (iteration never drained the stream); a zip
with a prepended stub, trailing bytes, an orphan local entry, or
local-header/descriptor/end-record lies passed on its central
directory alone. Setuid/setgid modes and pax capability/ACL
headers planted privilege on extraction; an empty directory
entry satisfied `contains: ["README.md"]`; a regular member
named "." or "dist/" counted as a file; nested format lies and
renamed over-cap nested archives slipped; skipping a huge unsafe
tar.gz member decompressed it anyway, and a huge pax auxiliary
header was read into memory whole.
"""
import bz2
import gzip
import io
import lzma
import os
import stat
import struct
import sys
import tarfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks_archive  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import explain_claim  # noqa: E402
from showproof.scaffold import ScaffoldError, scaffold_from_artifact  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _zip(path, members, compression=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, "w", compression=compression) as archive:
        for name, data in members:
            if isinstance(name, tuple):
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


def _tar_bytes(members, mode="w"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as archive:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buf.getvalue()


def _run(check, base):
    claim = parse_claim({"task": "package it", "checks": [check]})
    claim.base_dir = str(base)
    return run_checks(claim)[0]


def _joined(result):
    return " ".join(result.failures)


# ------------------------------------------------------- tar trailing

def test_tar_appended_archive_and_garbage_fail(tmp_path):
    base = _tar_bytes([("a.txt", b"x")])
    second = _tar_bytes([(".env", b"s")])
    (tmp_path / "appended.tar").write_bytes(base + second)
    result = _run({"type": "archive", "path": "appended.tar",
                   "not_contains": ["*.env"]}, tmp_path)
    assert not result.passed and "trailing" in _joined(result)
    assert result.evidence["contents_verified"] is False
    (tmp_path / "garbage.tar").write_bytes(base + b"GARBAGE" * 100)
    assert not _run({"type": "archive", "path": "garbage.tar"},
                    tmp_path).passed
    # Zero padding (blocking factor) stays legitimate.
    (tmp_path / "padded.tar").write_bytes(base + b"\0" * 100000)
    assert _run({"type": "archive", "path": "padded.tar"},
                tmp_path).passed
    # Missing EOF blocks is a truncated archive.
    (tmp_path / "noeof.tar").write_bytes(base[:1024])
    result = _run({"type": "archive", "path": "noeof.tar"}, tmp_path)
    assert not result.passed and "EOF" in _joined(result)


def test_compressed_tar_stream_drained_to_its_end(tmp_path):
    _tar(str(tmp_path / "a.tar.gz"), [("a.txt", b"x")], mode="w:gz")
    gz = (tmp_path / "a.tar.gz").read_bytes()
    _tar(str(tmp_path / "b.tar.gz"), [(".env", b"s")], mode="w:gz")
    cases = {
        "multi.tar.gz": gz + (tmp_path / "b.tar.gz").read_bytes(),
        "garbage.tar.gz": gz + b"GARBAGE",
        "notrailer.tar.gz": gz[:-8],
    }
    bad = bytearray(gz)
    bad[-8] ^= 0xFF  # gzip CRC
    cases["badcrc.tar.gz"] = bytes(bad)
    bad = bytearray(gz)
    bad[-1] ^= 0xFF  # gzip ISIZE
    cases["badisize.tar.gz"] = bytes(bad)
    for name, data in cases.items():
        (tmp_path / name).write_bytes(data)
        result = _run({"type": "archive", "path": name,
                       "not_contains": ["*.env"]}, tmp_path)
        assert not result.passed, name
        assert result.evidence["contents_verified"] is False, name
    # A second stream of pure zero padding and trailing zero
    # bytes are padding, not a hidden archive.
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf,
                       mtime=0) as stream:
        stream.write(b"\0" * 10240)
    (tmp_path / "pad.tar.gz").write_bytes(gz + buf.getvalue())
    assert _run({"type": "archive", "path": "pad.tar.gz"},
                tmp_path).passed
    (tmp_path / "zeros.tar.gz").write_bytes(gz + b"\0" * 100)
    assert _run({"type": "archive", "path": "zeros.tar.gz"},
                tmp_path).passed


def test_bz2_xz_trailing_garbage_and_second_stream_fail(tmp_path):
    for ext, mode, compress in (
            ("tar.bz2", "w:bz2", bz2.compress),
            ("tar.xz", "w:xz", lzma.compress)):
        _tar(str(tmp_path / f"a.{ext}"), [("a.txt", b"x")], mode=mode)
        data = (tmp_path / f"a.{ext}").read_bytes()
        _tar(str(tmp_path / f"b.{ext}"), [(".env", b"s")], mode=mode)
        second = (tmp_path / f"b.{ext}").read_bytes()
        for label, blob in (("app", data + b"GARBAGE"),
                            ("multi", data + second),
                            ("trunc", data[:-4])):
            name = f"{label}.{ext}"
            (tmp_path / name).write_bytes(blob)
            result = _run({"type": "archive", "path": name,
                           "not_contains": ["*.env"]}, tmp_path)
            assert not result.passed, name
        # Zero padding stream / raw zero padding passes.
        (tmp_path / f"pad.{ext}").write_bytes(
            data + compress(b"\0" * 10240))
        assert _run({"type": "archive", "path": f"pad.{ext}"},
                    tmp_path).passed, ext
        (tmp_path / f"zeros.{ext}").write_bytes(data + b"\0" * 8)
        assert _run({"type": "archive", "path": f"zeros.{ext}"},
                    tmp_path).passed, ext


# ------------------------------------------------------- zip structure

def test_zip_stub_trailing_second_archive_and_orphan_fail(tmp_path):
    _zip(str(tmp_path / "a.zip"), [("a.txt", b"x")])
    plain = (tmp_path / "a.zip").read_bytes()
    _zip(str(tmp_path / "b.zip"), [(".env", b"s")])
    second = (tmp_path / "b.zip").read_bytes()
    cases = {
        "stub.zip": b"#!/bin/sh\necho hi\n" + plain,
        "trailing.zip": plain + b"GARBAGE",
        "second.zip": plain + second,
    }
    # Orphan local entry inserted before the central directory:
    # streaming extractors emit .env, the directory never lists it.
    orphan_local = second[:second.find(b"PK\x01\x02")]
    cd_at = plain.find(b"PK\x01\x02")
    crafted = bytearray(plain[:cd_at] + orphan_local + plain[cd_at:])
    eocd = crafted.rfind(b"PK\x05\x06")
    offset = struct.unpack("<I", crafted[eocd + 16:eocd + 20])[0]
    crafted[eocd + 16:eocd + 20] = struct.pack(
        "<I", offset + len(orphan_local))
    cases["orphan.zip"] = bytes(crafted)
    for name, data in cases.items():
        (tmp_path / name).write_bytes(data)
        result = _run({"type": "archive", "path": name,
                       "contains": ["a.txt"],
                       "not_contains": ["*.env"]}, tmp_path)
        assert not result.passed, name
        assert "structure" in _joined(result), (name, result.failures)
    assert _run({"type": "archive", "path": "a.zip"}, tmp_path).passed
    # A signature-free gap (APK signing block shape) stays allowed.
    gap = b"APK Sig Block 42" + b"\0" * 100
    crafted = bytearray(plain[:cd_at] + gap + plain[cd_at:])
    eocd = crafted.rfind(b"PK\x05\x06")
    offset = struct.unpack("<I", crafted[eocd + 16:eocd + 20])[0]
    crafted[eocd + 16:eocd + 20] = struct.pack("<I", offset + len(gap))
    (tmp_path / "gap.zip").write_bytes(bytes(crafted))
    assert _run({"type": "archive", "path": "gap.zip"},
                tmp_path).passed
    # Archive comment is legitimate structure.
    with zipfile.ZipFile(tmp_path / "a.zip", "a") as archive:
        archive.comment = b"release notes"
    assert _run({"type": "archive", "path": "a.zip"}, tmp_path).passed


def test_zip_local_descriptor_and_end_record_lies_fail(tmp_path):
    # Local CRC/sizes disagreeing with the central directory.
    _zip(str(tmp_path / "local.zip"), [("a.txt", b"hello")],
         compression=zipfile.ZIP_STORED)
    raw = bytearray((tmp_path / "local.zip").read_bytes())
    raw[14:18] = b"\xde\xad\xbe\xef"
    raw[18:22] = struct.pack("<I", 999)
    raw[22:26] = struct.pack("<I", 999)
    (tmp_path / "local.zip").write_bytes(raw)
    result = _run({"type": "archive", "path": "local.zip"}, tmp_path)
    assert not result.passed and "local header" in _joined(result)
    # End-record entry count lie.
    _zip(str(tmp_path / "count.zip"), [("a.txt", b"x")])
    raw = bytearray((tmp_path / "count.zip").read_bytes())
    eocd = raw.rfind(b"PK\x05\x06")
    raw[eocd + 8:eocd + 10] = struct.pack("<H", 99)
    raw[eocd + 10:eocd + 12] = struct.pack("<H", 99)
    (tmp_path / "count.zip").write_bytes(raw)
    result = _run({"type": "archive", "path": "count.zip"}, tmp_path)
    assert not result.passed and "end record claims 99" in _joined(result)
    # Data descriptor lie (streaming extractors honour it).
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
        archive.writestr("a.txt", b"hello world")
    honest = sink.buf.getvalue()
    (tmp_path / "dd.zip").write_bytes(honest)
    assert _run({"type": "archive", "path": "dd.zip"}, tmp_path).passed
    # Descriptor without the optional signature also passes.
    at = honest.find(b"PK\x07\x08")
    stripped = bytearray(honest[:at] + honest[at + 4:])
    eocd = stripped.rfind(b"PK\x05\x06")
    offset = struct.unpack("<I", stripped[eocd + 16:eocd + 20])[0]
    stripped[eocd + 16:eocd + 20] = struct.pack("<I", offset - 4)
    (tmp_path / "ddnosig.zip").write_bytes(bytes(stripped))
    assert _run({"type": "archive", "path": "ddnosig.zip"},
                tmp_path).passed
    lying = bytearray(honest)
    lying[at + 4:at + 8] = b"\xde\xad\xbe\xef"
    lying[at + 8:at + 12] = struct.pack("<I", 999)
    lying[at + 12:at + 16] = struct.pack("<I", 999)
    (tmp_path / "ddlie.zip").write_bytes(bytes(lying))
    result = _run({"type": "archive", "path": "ddlie.zip"}, tmp_path)
    assert not result.passed and "data descriptor" in _joined(result)
    # Zip64 local extra sizes lie; honest zip64 passes.
    path = tmp_path / "z64.zip"
    with zipfile.ZipFile(path, "w", allowZip64=True) as archive:
        with archive.open(zipfile.ZipInfo("a.txt"), "w",
                          force_zip64=True) as stream:
            stream.write(b"hello")
    assert _run({"type": "archive", "path": "z64.zip"},
                tmp_path).passed
    raw = bytearray(path.read_bytes())
    at = raw.find(b"\x01\x00\x10\x00")
    raw[at + 4:at + 12] = struct.pack("<Q", 999999)
    raw[at + 12:at + 20] = struct.pack("<Q", 999999)
    path.write_bytes(raw)
    result = _run({"type": "archive", "path": "z64.zip"}, tmp_path)
    assert not result.passed and "local header" in _joined(result)


def test_zip64_end_record_and_aes_extra(tmp_path):
    _zip(str(tmp_path / "plain.zip"), [("a.txt", b"hello")])
    plain = (tmp_path / "plain.zip").read_bytes()
    eocd_at = plain.rfind(b"PK\x05\x06")
    cd_at = plain.find(b"PK\x01\x02")
    eocd64 = struct.pack("<4sQHHIIQQQQ", b"PK\x06\x06", 44, 45, 45,
                         0, 0, 1, 1, eocd_at - cd_at, cd_at)
    locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, eocd_at, 1)
    eocd = bytearray(plain[eocd_at:])
    eocd[8:12] = struct.pack("<HH", 0xFFFF, 0xFFFF)
    eocd[12:20] = struct.pack("<II", 0xFFFFFFFF, 0xFFFFFFFF)
    (tmp_path / "eocd64.zip").write_bytes(
        plain[:eocd_at] + eocd64 + locator + bytes(eocd))
    assert _run({"type": "archive", "path": "eocd64.zip",
                 "contains": ["a.txt"]}, tmp_path).passed
    # AES extra field: encrypted contents cannot verify as plain.
    info = zipfile.ZipInfo("a.txt")
    info.extra = struct.pack("<HH", 0x9901, 7) + b"\x02\x00AE\x03\x00\x00"
    with zipfile.ZipFile(tmp_path / "aes.zip", "w") as archive:
        archive.writestr(info, b"hello")
    result = _run({"type": "archive", "path": "aes.zip"}, tmp_path)
    assert not result.passed and "AES" in _joined(result)
    # Strong-encryption and masked-header flag bits, not just bit 0.
    for label, bit in (("strong", 0x40), ("masked", 0x2000)):
        _zip(str(tmp_path / f"{label}.zip"), [("a.txt", b"hello")])
        raw = bytearray((tmp_path / f"{label}.zip").read_bytes())
        raw[6:8] = struct.pack("<H", bit)
        cd = raw.find(b"PK\x01\x02")
        raw[cd + 8:cd + 10] = struct.pack("<H", bit)
        (tmp_path / f"{label}.zip").write_bytes(raw)
        result = _run({"type": "archive", "path": f"{label}.zip"},
                      tmp_path)
        assert not result.passed, label
        assert "encrypted" in _joined(result), label


# ---------------------------------------------------- privilege members

def test_setuid_setgid_and_pax_privilege_fail(tmp_path):
    _zip(str(tmp_path / "setuid.zip"),
         [(("run.sh", stat.S_IFREG | 0o4755), b"#!/bin/sh\n"),
          ("a.txt", b"x")])
    result = _run({"type": "archive", "path": "setuid.zip"}, tmp_path)
    assert not result.passed and "setuid/setgid" in _joined(result)
    for label, mode in (("setuid", 0o4755), ("setgid", 0o2755)):
        info = tarfile.TarInfo("run.sh")
        info.mode = mode
        _tar(str(tmp_path / f"t{label}.tar"),
             [(info, b"#!/bin/sh\n"), ("a.txt", b"x")])
        result = _run({"type": "archive", "path": f"t{label}.tar"},
                      tmp_path)
        assert not result.passed and "setuid/setgid" in _joined(result)
    # Setgid/sticky directories are ordinary semantics.
    info = tarfile.TarInfo("shared/")
    info.type = tarfile.DIRTYPE
    info.mode = 0o2775
    _tar(str(tmp_path / "setgiddir.tar"),
         [(info, None), ("shared/a.txt", b"x")])
    assert _run({"type": "archive", "path": "setgiddir.tar"},
                tmp_path).passed
    for label, headers in (
            ("cap", {"SCHILY.xattr.security.capability": "\x00\x02"}),
            ("acl", {"SCHILY.acl.access": "user::rwx"}),
            ("sysxattr", {"SCHILY.xattr.system.posix_acl_access": "x"})):
        info = tarfile.TarInfo("a.txt")
        info.pax_headers = headers
        _tar(str(tmp_path / f"pax{label}.tar"), [(info, b"x")],
             fmt=tarfile.PAX_FORMAT)
        result = _run({"type": "archive", "path": f"pax{label}.tar"},
                      tmp_path)
        assert not result.passed, label
        assert "privilege-bearing pax" in _joined(result), label
    info = tarfile.TarInfo("a.txt")
    info.pax_headers = {"SCHILY.xattr.user.foo": "bar"}
    _tar(str(tmp_path / "paxuser.tar"), [(info, b"x")],
         fmt=tarfile.PAX_FORMAT)
    assert _run({"type": "archive", "path": "paxuser.tar"},
                tmp_path).passed


# ------------------------------------------------- contains / root names

def test_contains_proves_a_file_not_a_directory_entry(tmp_path):
    _zip(str(tmp_path / "dirs.zip"),
         [("README.md/", b""), ("x.txt/", b""), ("dist/", b""),
          ("a.bin", b"x")])
    for pattern in ("README.md", "*.txt", "dist"):
        result = _run({"type": "archive", "path": "dirs.zip",
                       "contains": [pattern]}, tmp_path)
        assert not result.passed, pattern
    # A trailing slash claims the directory itself.
    assert _run({"type": "archive", "path": "dirs.zip",
                 "contains": ["dist/"]}, tmp_path).passed
    # Implied directory (files under it, no explicit entry) too.
    _zip(str(tmp_path / "implied.zip"), [("dist/app.py", b"x")])
    assert _run({"type": "archive", "path": "implied.zip",
                 "contains": ["dist/", "dist"]}, tmp_path).passed
    # Nested directory entries do not prove nested files either.
    inner = _zip_bytes([("README.md/", b""), ("b.txt", b"y")])
    _zip(str(tmp_path / "outer.zip"), [("inner.zip", inner)])
    result = _run({"type": "archive", "path": "outer.zip",
                   "contains": ["inner.zip/README.md"]}, tmp_path)
    assert not result.passed


def test_root_and_directory_shaped_regular_members_fail(tmp_path):
    _zip(str(tmp_path / "dot.zip"), [(".", b"x")])
    result = _run({"type": "archive", "path": "dot.zip"}, tmp_path)
    assert not result.passed and "extraction root" in _joined(result)
    info = tarfile.TarInfo(".")
    _tar(str(tmp_path / "dot.tar"), [(info, b"x")])
    assert not _run({"type": "archive", "path": "dot.tar"},
                    tmp_path).passed
    # GNU tar extracts a regular "dist/" member as a directory;
    # it must not count as the package's one file member.
    info = tarfile.TarInfo("dist/")
    _tar(str(tmp_path / "regslash.tar"), [(info, b"")])
    result = _run({"type": "archive", "path": "regslash.tar"},
                  tmp_path)
    assert not result.passed
    assert "directory-shaped" in _joined(result)
    # The ordinary "./" root directory entry stays fine.
    root = tarfile.TarInfo("./")
    root.type = tarfile.DIRTYPE
    _tar(str(tmp_path / "rootdir.tar"),
         [(root, None), ("./a.txt", b"x")])
    result = _run({"type": "archive", "path": "rootdir.tar",
                   "contains": ["a.txt"]}, tmp_path)
    assert result.passed, result.failures


# ------------------------------------------------------------- nested

def test_nested_structure_and_format_lies_fail(tmp_path):
    inner_tar = _tar_bytes([("a.txt", b"x")])
    inner_gz = _tar_bytes([("a.txt", b"x")], mode="w:gz")
    inner_zip = _zip_bytes([("a.txt", b"x")])
    cases = {
        "nesttrail.zip": [("inner.tar", inner_tar + b"GARBAGE" * 50),
                          ("a.txt", b"x")],
        "neststub.zip": [("inner.zip", b"#!/bin/sh\n" + inner_zip),
                         ("a.txt", b"x")],
        "nestlie.zip": [("inner.tar.bz2", inner_gz), ("a.txt", b"x")],
        "nestlie2.zip": [("inner.gz", inner_gz), ("a.txt", b"x")],
    }
    bad_gz = bytearray(inner_gz)
    bad_gz[-8] ^= 0xFF
    cases["nestgzcrc.zip"] = [("inner.tar.gz", bytes(bad_gz)),
                              ("a.txt", b"x")]
    for name, members in cases.items():
        _zip(str(tmp_path / name), members)
        result = _run({"type": "archive", "path": name}, tmp_path)
        assert not result.passed, name
    _zip(str(tmp_path / "nestok.zip"),
         [("inner.tar.gz", inner_gz), ("a.txt", b"x")])
    assert _run({"type": "archive", "path": "nestok.zip",
                 "contains": ["inner.tar.gz/a.txt"]},
                tmp_path).passed
    # A single-file .gz log inside the package is not a tar lie.
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf,
                       mtime=0) as stream:
        stream.write(b"log line\n" * 100)
    _zip(str(tmp_path / "withlog.zip"),
         [("app.log.gz", buf.getvalue()), ("a.txt", b"x")])
    assert _run({"type": "archive", "path": "withlog.zip"},
                tmp_path).passed


def test_big_nested_archive_renamed_or_rare_extension_fails(
        tmp_path, monkeypatch):
    monkeypatch.setattr(checks_archive, "_ARCHIVE_NESTED_CAP", 100_000)
    inner = _zip_bytes([(".env", b"s"), ("pad.bin", b"\0" * 200_000)])
    _zip(str(tmp_path / "renamed.zip"),
         [("data.bin", inner), ("a.txt", b"x")])
    result = _run({"type": "archive", "path": "renamed.zip",
                   "not_contains": ["*.env"]}, tmp_path)
    assert not result.passed
    assert "in-memory scan cap" in _joined(result)
    for ext in ("x.tbz", "x.tar.zst", "x.tgz"):
        _zip(str(tmp_path / f"big{ext}.zip"),
             [(ext, b"\0" * 200_000), ("a.txt", b"x")])
        result = _run({"type": "archive", "path": f"big{ext}.zip"},
                      tmp_path)
        assert not result.passed, ext
        assert "in-memory scan cap" in _joined(result), ext
    # A big plain member (no archive magic/name) still passes by
    # streaming, and members after it are still listed.
    _zip(str(tmp_path / "bigplain.zip"),
         [("big.bin", b"\0" * 200_000), (".env", b"s")])
    result = _run({"type": "archive", "path": "bigplain.zip",
                   "not_contains": ["*.env"]}, tmp_path)
    assert not result.passed
    assert "forbidden member" in _joined(result)


# ------------------------------------------------- decompression honesty

def test_skipped_huge_tar_member_does_not_decompress(tmp_path):
    path = tmp_path / "bombskip.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo("../evil")
        info.size = 20_000_000
        archive.addfile(info, io.BytesIO(b"\0" * 20_000_000))
        info = tarfile.TarInfo("a.txt")
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))
    result = _run({"type": "archive", "path": "bombskip.tar.gz"},
                  tmp_path)
    assert not result.passed
    assert "unsafe archive member" in _joined(result)
    # Listing stopped instead of decompressing the skipped member
    # to reach a.txt; the receipt says so and no unproven
    # min_members conclusion is asserted.
    assert result.evidence["members_listing_truncated"] is True
    assert "min_members" not in _joined(result)


def test_pax_auxiliary_header_bomb_fails(tmp_path):
    def header(name, size, typ):
        block = bytearray(512)
        block[0:len(name)] = name.encode()
        block[100:108] = b"0000644\0"
        block[124:136] = ("%011o\0" % size).encode()
        block[148:156] = b"        "
        block[156:157] = typ
        block[257:263] = b"ustar\0"
        block[263:265] = b"00"
        block[148:156] = ("%06o\0 " % sum(block)).encode()
        return bytes(block)

    size = 10_000_000
    with gzip.open(tmp_path / "paxbomb.tar.gz", "wb") as stream:
        stream.write(header("paxheader", size, b"x"))
        stream.write(b"\0" * size)
        stream.write(b"\0" * ((-size) % 512))
        stream.write(header("a.txt", 1, b"0"))
        stream.write(b"x" + b"\0" * 511)
        stream.write(b"\0" * 10240)
    result = _run({"type": "archive", "path": "paxbomb.tar.gz"},
                  tmp_path)
    assert not result.passed
    assert "auxiliary header" in _joined(result)


def test_declared_size_lie_fails_corrupt(tmp_path):
    _zip(str(tmp_path / "declie.zip"), [("a.bin", b"\0" * 5_000_000)],
         compression=zipfile.ZIP_STORED)
    raw = bytearray((tmp_path / "declie.zip").read_bytes())
    raw[22:26] = struct.pack("<I", 1000)          # local file_size
    cd = raw.find(b"PK\x01\x02")
    raw[cd + 24:cd + 28] = struct.pack("<I", 1000)  # central
    (tmp_path / "declie.zip").write_bytes(raw)
    result = _run({"type": "archive", "path": "declie.zip",
                   "max_total_bytes": 2000}, tmp_path)
    assert not result.passed
    # zipfile caps output at the declared size and the CRC
    # over the truncated stream cannot match.
    assert "corrupt" in _joined(result)


def test_member_cap_exact_and_evidence_listing_cap(
        tmp_path, monkeypatch):
    monkeypatch.setattr(checks_archive, "_ARCHIVE_MEMBER_CAP", 3)
    _zip(str(tmp_path / "cap3.zip"),
         [(f"f{i}.txt", b"x") for i in range(3)])
    assert _run({"type": "archive", "path": "cap3.zip"},
                tmp_path).passed
    _zip(str(tmp_path / "cap4.zip"),
         [(f"f{i}.txt", b"x") for i in range(4)])
    assert not _run({"type": "archive", "path": "cap4.zip"},
                    tmp_path).passed
    monkeypatch.setattr(checks_archive, "_ARCHIVE_MEMBER_CAP", 100_000)
    _zip(str(tmp_path / "many.zip"),
         [(f"f{i:05}.txt", b"x") for i in range(5000)])
    result = _run({"type": "archive", "path": "many.zip"}, tmp_path)
    assert result.passed, result.failures
    assert len(result.evidence["members"]) == 100
    assert result.evidence["members_truncated"] == 4900


# ------------------------------------------------------- scaffold/docs

def test_scaffold_refuses_structurally_lying_packages(tmp_path):
    _zip(str(tmp_path / "stub.zip"), [("a.txt", b"x")])
    plain = (tmp_path / "stub.zip").read_bytes()
    (tmp_path / "stub.zip").write_bytes(b"#!/bin/sh\n" + plain)
    _tar(str(tmp_path / "appended.tar"), [("a.txt", b"x")])
    with open(tmp_path / "appended.tar", "ab") as stream:
        stream.write(_tar_bytes([(".env", b"s")]))
    _zip(str(tmp_path / "setuid.zip"),
         [(("run.sh", stat.S_IFREG | 0o4755), b"x"), ("a.txt", b"y")])
    # A directory-mode entry without a trailing slash is not
    # pinned as a file member (the scaffolded claim must pass).
    info = zipfile.ZipInfo("plaindir")
    info.create_system = 3
    info.external_attr = (stat.S_IFDIR | 0o755) << 16
    with zipfile.ZipFile(tmp_path / "plaindir.zip", "w") as archive:
        archive.writestr(info, b"")
        archive.writestr("a.txt", b"x")
        archive.writestr("README.md", b"hi")
    claim = scaffold_from_artifact(
        str(tmp_path / "plaindir.zip"),
        claim_path=str(tmp_path / "c.json"), task="ship")
    assert "plaindir" not in claim["checks"][0]["contains"]
    parsed = parse_claim(claim)
    parsed.base_dir = str(tmp_path)
    assert all(r.passed for r in run_checks(parsed))
    for name in ("stub.zip", "appended.tar", "setuid.zip"):
        try:
            scaffold_from_artifact(str(tmp_path / name), task="ship")
        except ScaffoldError:
            continue
        raise AssertionError(f"scaffolded a lying package: {name}")


def test_docs_skill_explain_cover_round3():
    for rel in ("docs/claim-format.md", "skills/showproof/SKILL.md",
                "CHANGELOG.md"):
        text = open(os.path.join(ROOT, rel)).read()
        if rel == "skills/showproof/SKILL.md":
            import glob as _g
            for _f in sorted(_g.glob(os.path.join(
                    ROOT, "skills/showproof/recipes/*.md"))):
                text += open(_f).read()
        assert "setuid" in text, rel
        assert "orphan" in text, rel
    claim = parse_claim({"task": "ship", "checks": [
        {"type": "archive", "path": "r.zip",
         "contains": ["dist/app.whl"]}]})
    text = str(explain_claim(claim))
    assert "setuid" in text and "orphan" in text
