"""Loop 219 archive round 6: member-stream completeness,
disguised names, secret masking, scaffold gate specificity.

Probing what rounds 1-5 left found zip members whose
compression stream was truncated after its last output byte,
carried garbage after the stream end, or was empty with no
stream at all: counted + CRC clean, contents_verified on a
prefix. Stored-size lies, unsupported methods on directory
entries, non-zero tar padding, and default-ignorable member
names (variation selectors, fillers, C1, braille blank) or
trailing unicode-space segments also passed. Secret-shaped
member names sat unmasked in evidence, a labelled member past
the receipt listing cap left its bare sibling readable, and
scaffold's secret gate never tripped on labelled members,
key material renamed past its suffix, or credential words
inside a basename. The rest of the probe list (root uid/gid,
linkpath on a regular member, contiguous type, zip64
extensible sector, gzip header fields, DOS hidden attribute,
fullwidth/ligature folds, zstd fail-closed) was sound and is
pinned.
"""
import binascii
import bz2
import gzip
import io
import json
import os
import re
import struct
import sys
import tarfile
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.scaffold import scaffold_from_artifact  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _zip_bytes(members, compression=zipfile.ZIP_DEFLATED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compression) as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buf.getvalue()


def _tar_bytes(members, fmt=tarfile.USTAR_FORMAT):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=fmt) as archive:
        for name, data in members:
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


def _manual_zip(name, method, comp, raw):
    crc = binascii.crc32(raw)
    nb = name.encode()
    local = struct.pack(
        "<IHHHHHIIIHH", 0x04034b50, 20, 0, method, 0, 0, crc,
        len(comp), len(raw), len(nb), 0) + nb + comp
    central = struct.pack(
        "<IHHHHHHIIIHHHHHII", 0x02014b50, 20, 20, 0, method, 0, 0,
        crc, len(comp), len(raw), len(nb), 0, 0, 0, 0, 0, 0) + nb
    eocd = struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, 1, 1,
                       len(central), len(local), 0)
    return local + central + eocd


# ------------------------------------------------- disguised names

def test_default_ignorable_member_names_fail(tmp_path):
    # ".env" + an invisible twin extracts as a visually identical
    # file no not_contains pattern names.
    for cp in (0xFE0F, 0xFE00, 0x034F, 0x115F, 0x1160, 0x17B4,
               0x180B, 0x180D, 0x2800, 0x3164, 0xFFA0, 0xFFF0,
               0xE0100, 0xE01EF, 0x2065, 0x0080, 0x0085, 0x009B,
               0x0600, 0x06DD, 0x070F, 0x0890, 0x08E2):
        name = ".env" + chr(cp)
        result = _run(tmp_path, "inv.zip",
                      _zip_bytes([(name, b"s"), ("a.txt", b"x")]),
                      {"not_contains": ["*.env"]})
        assert not result.passed, hex(cp)
        assert "control/format" in _joined(result), hex(cp)
    # Same in tar, and nested.
    result = _run(tmp_path, "inv.tar",
                  _tar_bytes([(".env\ufe0f", b"s"), ("a.txt", b"x")],
                             fmt=tarfile.PAX_FORMAT),
                  {"not_contains": ["*.env"]})
    assert not result.passed
    inner = _zip_bytes([(".env\u2800", b"s")])
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("inner.zip", inner), ("a.txt", b"x")]),
                  {"not_contains": ["*.env"]})
    assert not result.passed


def test_trailing_unicode_space_segment_fails(tmp_path):
    for cp in (0x00A0, 0x1680, 0x2000, 0x2007, 0x202F, 0x205F,
               0x3000):
        name = ".env" + chr(cp)
        result = _run(tmp_path, "sp.zip",
                      _zip_bytes([(name, b"s"), ("a.txt", b"x")]),
                      {"not_contains": ["*.env"]})
        assert not result.passed, hex(cp)
    # Internal unicode space and a trailing hyphen are ordinary.
    result = _run(tmp_path, "ok.zip",
                  _zip_bytes([("my\u00a0file-.txt", b"x"),
                              ("a-.txt", b"y")]))
    assert result.passed, result.failures


# ------------------------------------------- member stream honesty

def test_member_compression_stream_must_end_exactly(tmp_path):
    raw = b"hello world " * 20
    deflate = zlib.compress(raw)[2:-4]
    cases = [
        ("deflate trunc", 8, deflate[:-1], raw),
        ("deflate garbage", 8, deflate + b"GARBAGE!", raw),
        ("deflate empty no stream", 8, b"", b""),
        ("bz2 trunc trailer", 12, bz2.compress(raw)[:-6], raw),
        ("bz2 garbage", 12, bz2.compress(raw) + b"GARBAGE!", raw),
        ("bz2 empty no stream", 12, b"", b""),
    ]
    # Zip LZMA payload taken from a real writer.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w",
                         compression=zipfile.ZIP_LZMA) as archive:
        archive.writestr("a.txt", raw)
    written = buf.getvalue()
    nlen, elen = struct.unpack("<HH", written[26:30])
    csize = struct.unpack("<I", written[18:22])[0]
    lzma_comp = written[30 + nlen + elen:30 + nlen + elen + csize]
    cases += [
        ("lzma trunc", 14, lzma_comp[:-3], raw),
        ("lzma garbage", 14, lzma_comp + b"GARBAGE!", raw),
        ("lzma empty no stream", 14, b"", b""),
    ]
    for label, method, comp, member_raw in cases:
        result = _run(tmp_path, "m.zip",
                      _manual_zip("a.txt", method, comp, member_raw))
        assert not result.passed, label
        assert result.evidence.get("contents_verified") is False, label
    # Legit empty and large members in every method still pass.
    for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED,
                   zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
        result = _run(tmp_path, "ok.zip",
                      _zip_bytes([("empty.txt", b""),
                                  ("big.bin", os.urandom(300000))],
                                 compression=method))
        assert result.passed, (method, result.failures)


def test_stored_size_lie_and_unsupported_method_fail(tmp_path):
    result = _run(tmp_path, "s.zip",
                  _manual_zip("a.txt", 0, b"helloGARBAGE", b"hello"))
    assert not result.passed and "stored member" in _joined(result)
    result = _run(tmp_path, "s.zip",
                  _manual_zip("a.txt", 0, b"hel", b"hello"))
    assert not result.passed
    # A directory entry is never opened, so an unsupported method
    # there passed beside a good file.
    data = bytearray(_zip_bytes([("d/", b""), ("a.txt", b"x")],
                                compression=zipfile.ZIP_STORED))
    struct.pack_into("<H", data, 8, 93)
    at = data.find(b"PK\x01\x02")
    struct.pack_into("<H", data, at + 10, 93)
    result = _run(tmp_path, "d.zip", bytes(data))
    assert not result.passed
    assert "unsupported compression method 93" in _joined(result)


def test_tar_member_padding_must_be_zero(tmp_path):
    plain = bytearray(_tar_bytes([("a.txt", b"x"), ("b.txt", b"y")]))
    plain[513:1024] = b"G" * (1024 - 513)
    result = _run(tmp_path, "p.tar", bytes(plain))
    assert not result.passed and "padding" in _joined(result)
    result = _run(tmp_path, "p.tar.gz", gzip.compress(bytes(plain)))
    assert not result.passed and "padding" in _joined(result)
    inner = _tar_bytes([("a.txt", b"x")])
    inner = bytearray(inner)
    inner[513:1024] = b"G" * (1024 - 513)
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("inner.tar", bytes(inner)),
                              ("a.txt", b"x")]))
    assert not result.passed and "padding" in _joined(result)
    # Zero padding (the ordinary shape) passes.
    assert _run(tmp_path, "ok.tar",
                _tar_bytes([("a.txt", b"x")])).passed


# --------------------------------------------------- secret masking

def test_secret_shaped_member_names_masked(tmp_path):
    secret = "sk-" + "live-ABCDEFGHIJKLMNOP1234567890"
    result = _run(tmp_path, "a.zip",
                  _zip_bytes([(f"{secret}.txt", b"x"),
                              ("a.txt", b"y")]),
                  {"not_contains": ["sk-*"]})
    assert not result.passed
    assert secret not in json.dumps(result.evidence)
    assert secret not in _joined(result)
    # Labelled member past the 100-name receipt cap: its bare
    # sibling in the listing must still be scrubbed.
    value = "ABCDEFGH12345678"
    members = [(f"{value}.txt", b"x")]
    members += [(f"f{i}.txt", b"x") for i in range(120)]
    members.append((f"api_key={value}.txt", b"x"))
    result = _run(tmp_path, "a.zip", _zip_bytes(members))
    assert result.passed, result.failures
    assert value not in json.dumps(result.evidence)
    # A labelled archive path labels the value for member
    # scrubbing; the receipt layer masks the path itself.
    result = _run(tmp_path, f"api_key={value}.zip",
                  _zip_bytes([(f"{value}.txt", b"x"),
                              ("a.txt", b"y")]))
    assert value not in json.dumps(result.evidence.get("members"))
    from showproof.report import redact_text
    assert value not in redact_text(result.evidence["path"])


# --------------------------------------------------------- scaffold

def _scaffold_self(tmp_path, members):
    path = tmp_path / "pkg.zip"
    path.write_bytes(_zip_bytes(members))
    claim = scaffold_from_artifact(
        str(path), claim_path=str(tmp_path / "claim.json"))
    parsed = parse_claim(claim)
    parsed.base_dir = str(tmp_path)
    return claim, [r.passed for r in run_checks(parsed)]


def test_scaffold_secret_gate_specificity(tmp_path):
    value = "ABCDEFGH12345678"
    for member in (f"api_key={value}.txt",
                   f"Bearer {value}.txt",
                   "cert.pem.txt", "mysecret.txt",
                   "auth_token.txt"):
        claim, passed = _scaffold_self(
            tmp_path, [(member, b"x"),
                       ("app.py", b"print(1)\n" * 30)])
        assert not passed[0], member
        assert value not in json.dumps(claim), member
    # Ordinary lookalikes scaffold and pass clean.
    for member in ("secretary.txt", "tokenizer.txt",
                   "keyboard.txt", "author.txt"):
        _claim, passed = _scaffold_self(
            tmp_path, [(member, b"x" * 50),
                       ("app.py", b"print(1)\n" * 30)])
        assert all(passed), member


# ----------------------------------------------------- pinned sound

def test_metadata_scope_and_format_pins(tmp_path):
    # Root ownership is ordinary tar semantics (root-built
    # packages); contains judges paths, not uid/gid/uname.
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w",
                      format=tarfile.PAX_FORMAT) as archive:
        info = tarfile.TarInfo("a.txt")
        info.size = 1
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        info.pax_headers["linkpath"] = "/etc/passwd"
        archive.addfile(info, io.BytesIO(b"x"))
    assert _run(tmp_path, "u.tar", buf.getvalue()).passed
    # Contiguous-file type '7' is a regular member.
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        info = tarfile.TarInfo("a.txt")
        info.size = 1
        info.type = b"7"
        archive.addfile(info, io.BytesIO(b"x"))
    assert _run(tmp_path, "c.tar", buf.getvalue()).passed
    # DOS hidden/system attributes do not hide a member from
    # the forbidden gate.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        info = zipfile.ZipInfo(".env")
        info.external_attr = 0x02 | 0x04
        archive.writestr(info, b"s")
        archive.writestr("a.txt", b"x")
    result = _run(tmp_path, "h.zip", buf.getvalue(),
                  {"not_contains": ["*.env"]})
    assert not result.passed
    # Fullwidth spelling folds onto the forbidden gate; a
    # ligature twin is a duplicate.
    result = _run(tmp_path, "f.zip",
                  _zip_bytes([("．ｅｎｖ", b"s"), ("a.txt", b"x")]),
                  {"not_contains": ["*.env"]})
    assert not result.passed
    result = _run(tmp_path, "f.zip",
                  _zip_bytes([("ﬀ.txt", b"x"), ("ff.txt", b"y")]))
    assert not result.passed and "duplicate" in _joined(result)
    # zstd fails closed on a Python without it, nested or not.
    frame = bytes.fromhex("28b52ffd") + b"\0" * 20
    result = _run(tmp_path, "a.tar.zst", frame)
    assert not result.passed
    result = _run(tmp_path, "o.zip",
                  _zip_bytes([("log.zst", frame), ("a.txt", b"x")]))
    assert not result.passed


def test_gzip_header_fields_and_zip64_sector_pins(tmp_path):
    secret = "ABCDEFGH12345678"
    tar = _tar_bytes([("a.txt", b"x")])
    comp = zlib.compressobj(6, zlib.DEFLATED, -15)
    body = comp.compress(tar) + comp.flush()
    header = (b"\x1f\x8b\x08\x18\0\0\0\0\0\xff"
              + b"api_key=" + secret.encode() + b"\0"
              + secret.encode() + b"\0")
    trailer = struct.pack("<II", zlib.crc32(tar), len(tar))
    result = _run(tmp_path, "p.tar.gz", header + body + trailer)
    assert result.passed, result.failures
    assert secret not in json.dumps(result.evidence)
    assert secret not in _joined(result)
    # Zip64 extensible data sector is defined metadata after the
    # central directory (like a comment), not a hidden member.
    data = _zip_bytes([("a.txt", b"x")],
                      compression=zipfile.ZIP_STORED)
    local_end = data.find(b"PK\x01\x02")
    cd = data[local_end:data.find(b"PK\x05\x06")]
    sector = b"PK\x03\x04" + b"HIDDEN" * 10
    z64 = struct.pack("<IQHHIIQQQQ", 0x06064b50, 44 + len(sector),
                      45, 45, 0, 0, 1, 1, len(cd), local_end) + sector
    loc = struct.pack("<IIQI", 0x07064b50, 0, local_end + len(cd), 1)
    eocd = struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, 0xFFFF,
                       0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    result = _run(tmp_path, "z.zip",
                  data[:local_end] + cd + z64 + loc + eocd)
    assert result.passed, result.failures


def test_docs_skill_explain_cover_round6():
    docs = open(os.path.join(ROOT, "docs", "claim-format.md")).read()
    # Skill split: core + per-task recipes; pins read the bundle.
    import glob
    skill = open(os.path.join(ROOT, "skills", "showproof",
                              "SKILL.md")).read()
    for path in sorted(glob.glob(os.path.join(
            ROOT, "skills", "showproof", "recipes", "*.md"))):
        skill += open(path).read()
    explain = open(os.path.join(ROOT, "src", "showproof",
                                "explain.py")).read()
    for text in (docs, skill):
        assert "variation selectors" in text
        assert "padding" in text
    assert "invisible-format-name" in explain


def test_anchors_unchanged():
    from showproof.strength import proof_strength
    from showproof.templates import get_template
    for name in ("fake", "real"):
        data = json.loads(open(os.path.join(
            ROOT, "examples", "demo", f"{name}.claim.json")).read())
        assert proof_strength(data)["score"] == 98, name
    anchors = {"code": 79, "video": 100, "web": 98, "api": 79,
               "document": 85, "data": 89}
    for name, anchor in anchors.items():
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] == anchor
        assert proof_strength(get_template(name))["score"] == 49
