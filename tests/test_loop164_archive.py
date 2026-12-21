"""Loop 164 archive round 4: differentials past round 3.

Round 3 accounted structure past the member list, but probing
found more spellings extractors honour that the check did not:
a file member that is also another member's ancestor directory
(both cannot extract), the MS-DOS directory/volume attributes,
zip extra fields that rename (unicode-path) or retype (ASi mode)
a member, duplicate extra-field ids, zip64/central disk fields
saying "other volume", invisible format/tag characters in names,
and a garbage header block right after the last tar member
(tarfile eats it as EOF). Nested cab/deb/rpm/iso/cpio archives
passed unscanned like nested 7z/rar used to, a corrupt or
partial nested compression stream renamed data.bin passed, and
labelled-secret scrubbing missed nested/unsafe evidence names.
"""
import binascii
import bz2
import gzip
import hashlib
import io
import lzma
import os
import stat
import struct
import sys
import tarfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import explain_claim  # noqa: E402
from showproof.scaffold import ScaffoldError, scaffold_from_artifact  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buf.getvalue()


def _tar_bytes(members, fmt=None, mode="w"):
    buf = io.BytesIO()
    kwargs = {"format": fmt} if fmt else {}
    with tarfile.open(fileobj=buf, mode=mode, **kwargs) as archive:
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
    return buf.getvalue()


def _run(tmp_path, name, data, check=None):
    (tmp_path / name).write_bytes(data)
    claim_check = {"type": "archive", "path": name}
    claim_check.update(check or {})
    claim = parse_claim({"task": "package it", "checks": [claim_check]})
    claim.base_dir = str(tmp_path)
    return run_checks(claim)[0]


def _joined(result):
    return " ".join(result.failures)


# ------------------------------------------------- ancestor collision

def test_file_ancestor_directory_collision_fails(tmp_path):
    cases = {
        "a.zip": _zip_bytes([("dist", b"x"), ("dist/app.py", b"y")]),
        "b.zip": _zip_bytes([("dist/app.py", b"y"), ("dist", b"x")]),
        "c.zip": _zip_bytes([("Dist", b"x"), ("dist/app.py", b"y")]),
        "d.zip": _zip_bytes([("sub", b"x"), ("sub/dir/", b""),
                             ("a.txt", b"y")]),
        "e.tar": _tar_bytes([("dist", b"x"), ("dist/app.py", b"y")]),
        "f.zip": _zip_bytes([
            ("inner.zip", _zip_bytes([("dist", b"x"),
                                      ("dist/app.py", b"y")])),
            ("a.txt", b"x")]),
    }
    for name, data in cases.items():
        result = _run(tmp_path, name, data)
        assert not result.passed, name
        assert "ancestor" in _joined(result), (name, result.failures)
    # Explicit directory entries beside files under them are fine,
    # in either order.
    for members in ([("dist/", b""), ("dist/app.py", b"y")],
                    [("dist/app.py", b"y"), ("dist/", b"")],
                    [("a/b/c.txt", b"y"), ("a/", b""), ("a/b/", b"")]):
        result = _run(tmp_path, "ok.zip", _zip_bytes(members))
        assert result.passed, result.failures


# ------------------------------------------------------- DOS attributes

def test_dos_directory_and_volume_attributes(tmp_path):
    for label, data in (("empty", b""), ("payload", b"secret")):
        info = zipfile.ZipInfo("README.md")
        info.create_system = 0
        info.external_attr = 0x10  # MS-DOS directory
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr(info, data)
            archive.writestr("b.txt", b"y")
        result = _run(tmp_path, f"dos-{label}.zip", buf.getvalue(),
                      {"contains": ["README.md"]})
        assert not result.passed, label
    info = zipfile.ZipInfo("README.md")
    info.create_system = 0
    info.external_attr = 0x08  # MS-DOS volume label
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(info, b"")
        archive.writestr("b.txt", b"y")
    result = _run(tmp_path, "vol.zip", buf.getvalue(),
                  {"contains": ["README.md"]})
    assert not result.passed and "volume-label" in _joined(result)
    # Scaffold must not pin a DOS-directory entry as a file.
    info = zipfile.ZipInfo("plaindir")
    info.create_system = 0
    info.external_attr = 0x10
    with zipfile.ZipFile(tmp_path / "scaf.zip", "w") as archive:
        archive.writestr(info, b"")
        archive.writestr("README.md", b"hi")
    claim = scaffold_from_artifact(
        str(tmp_path / "scaf.zip"),
        claim_path=str(tmp_path / "c.json"), task="ship")
    assert "plaindir" not in claim["checks"][0]["contains"]


# ------------------------------------------------- zip extra-field lies

def _insert_local_extra(plain, extra):
    """Insert an extra field into the first local header only,
    fixing central/eocd offsets -- the spelling a streaming
    extractor sees but the central directory does not list."""
    raw = bytearray(plain)
    name_len, extra_len = struct.unpack("<HH", raw[26:30])
    insert_at = 30 + name_len + extra_len
    raw[28:30] = struct.pack("<H", extra_len + len(extra))
    crafted = bytearray(raw[:insert_at] + extra + raw[insert_at:])
    cursor = crafted.find(b"PK\x01\x02")
    while cursor >= 0:
        offset = struct.unpack("<I", crafted[cursor + 42:cursor + 46])[0]
        if offset >= insert_at:
            crafted[cursor + 42:cursor + 46] = struct.pack(
                "<I", offset + len(extra))
        cursor = crafted.find(b"PK\x01\x02", cursor + 4)
    eocd = crafted.rfind(b"PK\x05\x06")
    offset = struct.unpack("<I", crafted[eocd + 16:eocd + 20])[0]
    crafted[eocd + 16:eocd + 20] = struct.pack(
        "<I", offset + len(extra))
    return bytes(crafted)


def test_zip_extra_fields_rename_or_retype(tmp_path):
    plain = _zip_bytes([("a.txt", b"hello"), ("b.txt", b"y")])
    alternate = b"../.env"
    unicode_path = struct.pack(
        "<HH", 0x7075, 5 + len(alternate)) + b"\x01" + struct.pack(
        "<I", binascii.crc32(b"a.txt")) + alternate
    result = _run(tmp_path, "local-rename.zip",
                  _insert_local_extra(plain, unicode_path),
                  {"not_contains": ["*.env"]})
    assert not result.passed
    assert "unicode-path" in _joined(result)
    # The same field in both headers (zipfile applies it to the
    # central name) and an honest same-name field: one fails,
    # the other is legitimate structure.
    info = zipfile.ZipInfo("a.txt")
    info.extra = unicode_path
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(info, b"x")
        archive.writestr("b.txt", b"y")
    assert not _run(tmp_path, "both-rename.zip", buf.getvalue(),
                    {"not_contains": ["*.env"]}).passed
    info = zipfile.ZipInfo("a.txt")
    info.extra = struct.pack("<HH", 0x7075, 10) + b"\x01" \
        + struct.pack("<I", binascii.crc32(b"a.txt")) + b"a.txt"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(info, b"x")
    assert _run(tmp_path, "same-name.zip", buf.getvalue()).passed
    # ASi Unix mode: symlink/fifo/setuid past the external attrs.
    for label, mode in (("symlink", stat.S_IFLNK | 0o777),
                        ("fifo", stat.S_IFIFO | 0o644),
                        ("setuid", stat.S_IFREG | 0o4755)):
        payload = struct.pack("<IHIHH", 0, mode, 0, 0, 0) \
            + b"/etc/passwd"
        info = zipfile.ZipInfo("a.txt")
        info.extra = struct.pack("<HH", 0x756e, len(payload)) + payload
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr(info, b"x")
            archive.writestr("b.txt", b"y")
        result = _run(tmp_path, f"asi-{label}.zip", buf.getvalue())
        assert not result.passed, label
        assert "ASi" in _joined(result), label
    # Duplicate extra-field ids: first/last-wins extractors differ.
    info = zipfile.ZipInfo("a.txt")
    info.extra = struct.pack("<HH", 0x7075, 10) + b"\x01" \
        + struct.pack("<I", binascii.crc32(b"a.txt")) + b"a.txt" \
        + unicode_path
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(info, b"x")
    result = _run(tmp_path, "dup-extra.zip", buf.getvalue(),
                  {"not_contains": ["*.env"]})
    assert not result.passed


# ------------------------------------------- zip64 / disk-field lies

def test_zip64_and_central_disk_fields(tmp_path):
    plain = _zip_bytes([("a.txt", b"hello")])
    eocd_at = plain.rfind(b"PK\x05\x06")
    cd_at = plain.find(b"PK\x01\x02")

    def with_zip64(disk=0, cd_disk=0, entries_disk=1):
        record = struct.pack(
            "<4sQHHIIQQQQ", b"PK\x06\x06", 44, 45, 45,
            disk, cd_disk, entries_disk, 1, eocd_at - cd_at, cd_at)
        locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, eocd_at, 1)
        eocd = bytearray(plain[eocd_at:])
        eocd[8:12] = struct.pack("<HH", 0xFFFF, 0xFFFF)
        eocd[12:20] = struct.pack("<II", 0xFFFFFFFF, 0xFFFFFFFF)
        return plain[:eocd_at] + record + locator + bytes(eocd)

    assert _run(tmp_path, "z64ok.zip", with_zip64()).passed
    for label, kwargs in (("disk", {"disk": 1}),
                          ("cddisk", {"cd_disk": 2}),
                          ("entries", {"entries_disk": 0})):
        result = _run(tmp_path, f"z64{label}.zip",
                      with_zip64(**kwargs))
        assert not result.passed, label
        assert "multi-volume" in _joined(result), label
    # Per-member starting disk in the central record.
    raw = bytearray(plain)
    cd = raw.find(b"PK\x01\x02")
    raw[cd + 34:cd + 36] = struct.pack("<H", 1)
    result = _run(tmp_path, "central-disk.zip", bytes(raw))
    assert not result.passed and "disk 1" in _joined(result)
    # Sentinel counts with no zip64 end record behind them.
    raw = bytearray(plain)
    eocd = raw.rfind(b"PK\x05\x06")
    raw[eocd + 8:eocd + 12] = struct.pack("<HH", 0xFFFF, 0xFFFF)
    result = _run(tmp_path, "sentinel.zip", bytes(raw))
    assert not result.passed and "sentinel" in _joined(result)
    # Locator lies are refused by the reader itself.
    record = struct.pack(
        "<4sQHHIIQQQQ", b"PK\x06\x06", 44, 45, 45,
        0, 0, 1, 1, eocd_at - cd_at, cd_at)
    locator = struct.pack("<4sIQI", b"PK\x06\x07", 1, eocd_at, 3)
    eocd = bytearray(plain[eocd_at:])
    eocd[8:12] = struct.pack("<HH", 0xFFFF, 0xFFFF)
    eocd[12:20] = struct.pack("<II", 0xFFFFFFFF, 0xFFFFFFFF)
    assert not _run(tmp_path, "locator.zip",
                    plain[:eocd_at] + record + locator
                    + bytes(eocd)).passed


# --------------------------------------------- invisible name characters

def test_invisible_format_characters_in_names(tmp_path):
    for label, char in (("tag", "\U000e0065"),
                        ("arabic-mark", "\u061c"),
                        ("deprecated", "\u206a"),
                        ("annotation", "\ufff9"),
                        ("mongolian", "\u180e")):
        result = _run(
            tmp_path, f"invis-{label}.zip",
            _zip_bytes([(f"a.txt{char}", b"x"), ("a.txt", b"y")]))
        assert not result.passed, label
        result = _run(
            tmp_path, f"invis-env-{label}.zip",
            _zip_bytes([(f".env{char}", b"x"), ("b.txt", b"y")]),
            {"not_contains": ["*.env"]})
        assert not result.passed, label


# -------------------------------------- tar garbage block eaten as EOF

def test_tar_garbage_header_block_after_last_member(tmp_path):
    inner = _tar_bytes([("a.txt", b"x")])
    garbage = inner[:1024] + b"GARBAGE!" * 64 + b"\0" * 10240
    for name, data in (("g.tar", garbage),
                       ("g.tar.gz", gzip.compress(garbage)),
                       ("g.tar.bz2", bz2.compress(garbage)),
                       ("g.tar.xz", lzma.compress(garbage))):
        result = _run(tmp_path, name, data)
        assert not result.passed, name
        assert "trailing" in _joined(result), name
    nested = _zip_bytes([("inner.tar", garbage), ("b.txt", b"y")])
    assert not _run(tmp_path, "nested-garbage.zip", nested).passed
    # Short garbage and a lone zero block are truncations, and a
    # clean tar still passes.
    assert not _run(tmp_path, "short.tar",
                    inner[:1024] + b"GARBAGE").passed
    assert not _run(tmp_path, "onezero.tar",
                    inner[:1024] + b"\0" * 512).passed
    assert _run(tmp_path, "clean.tar", inner).passed
    assert _run(tmp_path, "clean.tar.gz",
                gzip.compress(inner)).passed


# ------------------------------------------- foreign archive formats

def test_foreign_archive_formats_unverifiable(tmp_path):
    blobs = {
        "cab": b"MSCF" + b"\0" * 100,
        "deb": b"!<arch>\n" + b"debian-binary/  " + b"\0" * 100,
        "rpm": b"\xed\xab\xee\xdb" + b"\0" * 100,
        "cpio": b"070701" + b"\0" * 100,
        "iso": b"\0" * 32768 + b"\x01CD001\x01" + b"\0" * 100,
    }
    for ext, blob in blobs.items():
        for member in (f"inner.{ext}", "data.bin"):
            result = _run(
                tmp_path, f"nested-{ext}-{member}.zip",
                _zip_bytes([(member, blob), ("a.txt", b"x")]))
            assert not result.passed, (ext, member)
        assert not _run(tmp_path, f"top.{ext}", blob).passed
        # Zip/tar bytes under a foreign-archive name are lies.
        assert not _run(tmp_path, f"lie.{ext}",
                        _zip_bytes([("a.txt", b"x")])).passed
        assert not _run(tmp_path, f"tlie.{ext}",
                        _tar_bytes([("a.txt", b"x")])).passed
    for name in ("x.tar.lz4", "x.tar.br", "x.msi", "x.dmg"):
        assert not _run(tmp_path, name,
                        _zip_bytes([("a.txt", b"x")])).passed, name
    # .nupkg/.vsix are zip packages and verify as such.
    assert _run(tmp_path, "pkg.nupkg",
                _zip_bytes([("a.txt", b"x")])).passed
    assert not _run(tmp_path, "pkg2.nupkg",
                    _tar_bytes([("a.txt", b"x")])).passed
    # Scaffold refuses foreign archives instead of laundering
    # them into a size-only file claim.
    (tmp_path / "setup.cab").write_bytes(blobs["cab"])
    try:
        scaffold_from_artifact(str(tmp_path / "setup.cab"),
                               task="ship")
    except ScaffoldError:
        pass
    else:
        raise AssertionError("scaffolded a .cab package")


# --------------------------------- nested corrupt / partial streams

def test_nested_corrupt_or_partial_stream_fails(tmp_path):
    inner = _tar_bytes([("a.txt", b"x")])
    partial = bytearray(inner)
    partial[1024:1536] = b"GARBAGE!" * 64
    cases = {
        "partial-bin.zip": _zip_bytes(
            [("data.bin", bytes(partial)), ("b.txt", b"y")]),
        "partial-gz.zip": _zip_bytes(
            [("data.bin", gzip.compress(bytes(partial))),
             ("b.txt", b"y")]),
        "fake-ustar.zip": _zip_bytes(
            [("data.bin", b"a.txt" + b"\0" * 252 + b"ustar"
              + b"\0" * 500), ("b.txt", b"y")]),
        "zstd-bin.zip": _zip_bytes(
            [("data.bin", b"\x28\xb5\x2f\xfd" + b"\0" * 100),
             ("b.txt", b"y")]),
        "zstd-name.zip": _zip_bytes(
            [("inner.zst", b"\x28\xb5\x2f\xfd" + b"\0" * 100),
             ("b.txt", b"y")]),
    }
    for label, compress in (("gz", gzip.compress),
                            ("bz2", bz2.compress),
                            ("xz", lzma.compress)):
        blob = compress(b"log line\n" * 20)
        bad = bytearray(blob)
        bad[-5] ^= 0xFF
        cases[f"badlog-{label}.zip"] = _zip_bytes(
            [(f"app.log.{label}", bytes(bad)), ("b.txt", b"y")])
        cases[f"trunclog-{label}.zip"] = _zip_bytes(
            [(f"app.log.{label}", blob[:len(blob) // 2]),
             ("b.txt", b"y")])
        # A valid single-file compressed log is still a plain
        # member, not a broken nested archive.
        result = _run(tmp_path, f"log-{label}.zip", _zip_bytes(
            [(f"app.log.{label}", blob), ("b.txt", b"y")]))
        assert result.passed, (label, result.failures)
    for name, data in cases.items():
        result = _run(tmp_path, name, data)
        assert not result.passed, name


# ------------------------------------------------------- secret scrub

def test_labelled_secret_scrubbed_from_all_evidence(tmp_path):
    secret = "supersecretvalue123"
    nested = _zip_bytes([
        ("inner.zip", _zip_bytes([(f"api_key={secret}.txt", b"x"),
                                  (f"{secret}.txt", b"y")])),
        ("a.txt", b"z")])
    result = _run(tmp_path, "scrub-nested.zip", nested)
    assert secret not in str(result.evidence)
    assert secret not in _joined(result)
    unsafe = _zip_bytes([(f"api_key={secret}.txt", b"x"),
                         (f"../{secret}.txt", b"y"),
                         ("a.txt", b"z")])
    result = _run(tmp_path, "scrub-unsafe.zip", unsafe)
    assert not result.passed
    assert secret not in str(result.evidence)
    assert secret not in _joined(result)


# ------------------------------------------------------- pinned sound

def _tar_header(name, size_field, typ=b"0", mode=b"0000644\0",
                prefix=b"", checksum=None):
    block = bytearray(512)
    block[0:len(name)] = name
    block[100:108] = mode
    block[108:116] = b"0000000\0"
    block[116:124] = b"0000000\0"
    block[124:136] = size_field
    block[136:148] = b"00000000000\0"
    block[148:156] = b"        "
    block[156:157] = typ
    block[257:263] = b"ustar\0"
    block[263:265] = b"00"
    if prefix:
        block[345:345 + len(prefix)] = prefix
    block[148:156] = checksum or ("%06o\0 " % sum(block)).encode()
    return bytes(block)


def test_tar_header_spellings_pinned(tmp_path):
    def base256(value, width=12):
        if value < 0:
            return value.to_bytes(width, "big", signed=True)
        return bytes([0x80]) + value.to_bytes(width - 1, "big")

    body = b"hello" + b"\0" * 507 + b"\0" * 10240
    assert _run(tmp_path, "b256.tar",
                _tar_header(b"a.txt", base256(5)) + body).passed
    result = _run(tmp_path, "b256-mode.tar",
                  _tar_header(b"a.txt", b"00000000005\0",
                              mode=base256(0o4755, 8)) + body)
    assert not result.passed and "setuid" in _joined(result)
    assert not _run(tmp_path, "neg.tar",
                    _tar_header(b"a.txt", base256(-1))
                    + b"\0" * 10240).passed
    assert not _run(tmp_path, "badsum.tar",
                    _tar_header(b"a.txt", b"00000000005\0",
                                checksum=b"000000\0 ") + body).passed
    result = _run(tmp_path, "prefix.tar",
                  _tar_header(b".env", b"00000000001\0", prefix=b"..")
                  + b"s" + b"\0" * 511 + b"\0" * 10240,
                  {"not_contains": ["*.env"]})
    assert not result.passed and "traversal" in _joined(result)
    # Duplicate pax path keys: last wins, like GNU tar.
    def pax_record(key, value):
        body_text = f" {key}={value}\n".encode()
        length = len(body_text) + 3
        while True:
            record = f"{length}".encode() + body_text
            if len(record) == length:
                return record
            length = len(record)

    def pax_tar(records, typ=b"x"):
        data = b"".join(pax_record(k, v) for k, v in records)
        header = _tar_header(b"paxheader",
                             ("%011o\0" % len(data)).encode(), typ=typ)
        member = _tar_header(b"a.txt", b"00000000001\0") \
            + b"x" + b"\0" * 511
        return header + data + b"\0" * ((-len(data)) % 512) \
            + member + b"\0" * 10240

    assert _run(tmp_path, "paxdup.tar",
                pax_tar([("path", ".env"), ("path", "a.txt")]),
                {"not_contains": ["*.env"]}).passed
    assert not _run(tmp_path, "paxdup2.tar",
                    pax_tar([("path", "a.txt"), ("path", ".env")]),
                    {"not_contains": ["*.env"]}).passed
    # A global pax path applies to the following member.
    assert not _run(tmp_path, "paxglobal.tar",
                    pax_tar([("path", ".env")], typ=b"g"),
                    {"not_contains": ["*.env"]}).passed


def test_member_spellings_and_semantics_pinned(tmp_path):
    # Special/link tar members and longname/pax traversal fail.
    for label, typ in (("fifo", tarfile.FIFOTYPE),
                       ("char", tarfile.CHRTYPE),
                       ("block", tarfile.BLKTYPE),
                       ("sym", tarfile.SYMTYPE),
                       ("hard", tarfile.LNKTYPE)):
        info = tarfile.TarInfo("evil")
        info.type = typ
        info.linkname = "/etc/passwd"
        info.devmajor = 1
        info.devminor = 3
        result = _run(tmp_path, f"t-{label}.tar",
                      _tar_bytes([(info, None), ("a.txt", b"x")]))
        assert not result.passed, label
    result = _run(tmp_path, "longname.tar",
                  _tar_bytes([("../" * 40 + ".env", b"s"),
                              ("a.txt", b"x")]),
                  {"not_contains": ["*.env"]})
    assert not result.passed
    info = tarfile.TarInfo("a.txt")
    info.pax_headers = {"path": "../.env"}
    result = _run(tmp_path, "paxpath.tar",
                  _tar_bytes([(info, b"s"), ("b.txt", b"x")],
                             fmt=tarfile.PAX_FORMAT),
                  {"not_contains": ["*.env"]})
    assert not result.passed
    # Sparse members count and verify at their real size.
    info = tarfile.TarInfo("sparse.bin")
    info.type = tarfile.GNUTYPE_SPARSE
    assert _run(tmp_path, "sparse.tar",
                _tar_bytes([(info, b"\0" * 1000),
                            ("a.txt", b"x")])).passed
    # Zip name encodings: utf8-flag lies and NUL names fail;
    # cp437 spelling is what contains must name.
    def raw_zip(name_bytes, flags):
        data = b"hello"
        crc = binascii.crc32(data)
        local = struct.pack(
            "<IHHHHHIIIHH", 0x04034b50, 20, flags, 0, 0, 0,
            crc, len(data), len(data), len(name_bytes), 0) \
            + name_bytes + data
        central = struct.pack(
            "<IHHHHHHIIIHHHHHII", 0x02014b50, 20, 20, flags, 0,
            0, 0, crc, len(data), len(data), len(name_bytes),
            0, 0, 0, 0, 0, 0) + name_bytes
        eocd = struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, 1, 1,
                           len(central), len(local), 0)
        return local + central + eocd

    assert not _run(tmp_path, "utf8lie.zip",
                    raw_zip(b"caf\x82.txt", 0x800)).passed
    assert not _run(tmp_path, "surrogate.zip",
                    raw_zip(b"a\xed\xa0\x80.txt", 0x800)).passed
    assert not _run(tmp_path, "nul.zip",
                    raw_zip(b"a\x00.txt", 0)).passed
    assert not _run(tmp_path, "cp437.zip",
                    raw_zip("café.txt".encode(), 0),
                    {"contains": ["café.txt"]}).passed
    # Duplicate names, empty archives, nesting depth.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("a.txt", b"1")
        archive.writestr("a.txt", b"2")
    assert not _run(tmp_path, "dup.zip", buf.getvalue()).passed
    assert not _run(tmp_path, "empty.zip", _zip_bytes([])).passed
    assert not _run(tmp_path, "empty.tar", b"\0" * 10240).passed
    level = _zip_bytes([("a.txt", b"x")])
    for index in range(4):
        level = _zip_bytes([(f"inner{index}.zip", level)])
    assert not _run(tmp_path, "deep.zip", level).passed
    # contains/not_contains are member paths, not member content;
    # sha256 pins the whole package, not a member.
    result = _run(tmp_path, "content.zip",
                  _zip_bytes([("a.txt", b"README.md secret")]),
                  {"contains": ["README.md"]})
    assert not result.passed
    result = _run(tmp_path, "shamember.zip",
                  _zip_bytes([("a.txt", b"hello")]),
                  {"sha256": hashlib.sha256(b"hello").hexdigest()})
    assert not result.passed
    # Freshness judges the archive file, not member timestamps.
    info = zipfile.ZipInfo("a.txt", date_time=(2000, 1, 1, 0, 0, 0))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(info, b"x")
    assert _run(tmp_path, "oldmember.zip", buf.getvalue(),
                {"max_age_seconds": 3600}).passed
    # Unsupported compression methods fail, never pass on headers.
    plain = bytearray(_zip_bytes([("a.txt", b"hello")]))
    plain[8:10] = struct.pack("<H", 98)
    cd = plain.find(b"PK\x01\x02")
    plain[cd + 10:cd + 12] = struct.pack("<H", 98)
    assert not _run(tmp_path, "ppmd.zip", bytes(plain)).passed


def test_docs_skill_explain_cover_round4():
    for rel in ("docs/claim-format.md", "skills/showproof/SKILL.md",
                "CHANGELOG.md"):
        text = open(os.path.join(ROOT, rel)).read()
        if rel == "skills/showproof/SKILL.md":
            import glob as _g
            for _f in sorted(_g.glob(os.path.join(
                    ROOT, "skills/showproof/recipes/*.md"))):
                text += open(_f).read()
        assert "ancestor" in text, rel
        assert "unicode-path" in text, rel
        assert "cab" in text, rel
    claim = parse_claim({"task": "ship", "checks": [
        {"type": "archive", "path": "r.zip",
         "contains": ["dist/app.whl"]}]})
    text = str(explain_claim(claim))
    assert "ancestor" in text and "unicode-path" in text
