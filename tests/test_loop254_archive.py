"""Loop 254 archive round 7: pattern-spelling gates, root-entry
cap, scaffold nested secret parity, zip64 disk/trailing values,
unknown pax hdrcharset, labelled filename masking, generic lint.

Probing what rounds 1-6 left found forbidden patterns spelled
'./*.env', 'a//*.env', '*.env/.' or with a variation selector /
trailing space naming no member at all, so the gate passed on
spelling; 100k bare './' root entries bypassed the member cap
top-level, in tar, and nested; scaffold secret detection read
only the top-level listing, so a nested credentials.txt /
api_key=<value> / sk- member scaffolded a clean PASS (and
keystore/id_ecdsa shapes the secret regex caught had no gate
pattern at all, nested or not); a label glued onto its value
("api_key<value>.txt") was pinned verbatim into the claim and
sat unmasked in evidence, like the '-'/';' separator spellings;
the central zip64 disk value is 4 bytes, so a legitimate disk-0
sentinel false-failed as "disk None" while trailing offset/disk
lies and a lone lying size past an honest pair passed; an
unknown pax hdrcharset decoded member names differently in
extractors honouring the named charset than in tarfile; stock
entrypoint names scored full strength credit from any
subdirectory (a/setup.py, b/package.json), fullwidth, or as a
character-class glob. The rest of the probe list (traversal
spellings, duplicate twins, links, descriptor lies, overlapping
members, comment scope, nested byte bound) was sound and is
pinned.
"""
import binascii
import io
import json
import os
import re
import struct
import sys
import tarfile
import warnings
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks_archive  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.scaffold import scaffold_from_artifact  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
VALUE = "ABCDEFGH12345678"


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


# ------------------------------------------------- pattern spelling

def test_pattern_spelling_cannot_deaden_the_gate(tmp_path):
    data = _zip_bytes([(".env", b"s"), ("x/.env", b"s"),
                       ("a/.env", b"s"), ("a.txt", b"x")])
    for pattern in ("./*.env", "./.env", "./x/*.env", "a//*.env",
                    "*.env/.", "*.env\ufe0f", "*.env ", " *.env",
                    "*.env.", "*.env\u00a0"):
        result = _run(tmp_path, "p.zip", data,
                      {"not_contains": [pattern]})
        assert not result.passed, pattern
    # Contains normalizes the same way instead of false-failing.
    data = _zip_bytes([("a.txt", b"x"), ("a/b.txt", b"y")])
    for pattern in ("./a.txt", "a//b.txt", "a/./b.txt",
                    "a.txt\ufe0f"):
        result = _run(tmp_path, "p.zip", data,
                      {"contains": [pattern]})
        assert result.passed, (pattern, result.failures)
    # A pattern that normalizes to nothing matches nothing.
    result = _run(tmp_path, "p.zip", data, {"not_contains": ["."]})
    assert result.passed, result.failures


# ------------------------------------------------- root-entry cap

def test_root_entries_count_toward_the_member_cap(
        tmp_path, monkeypatch):
    monkeypatch.setattr(checks_archive, "_ARCHIVE_MEMBER_CAP", 10)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        data = _zip_bytes([("./", b"")] * 20 + [("a.txt", b"x")])
    result = _run(tmp_path, "roots.zip", data, {"max_members": 1})
    assert not result.passed and "over 10 members" in _joined(result)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        for _ in range(20):
            info = tarfile.TarInfo("./")
            info.type = tarfile.DIRTYPE
            archive.addfile(info)
        info = tarfile.TarInfo("a.txt")
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))
    result = _run(tmp_path, "roots.tar", buf.getvalue(),
                  {"max_members": 1})
    assert not result.passed and "over 10 members" in _joined(result)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        inner = _zip_bytes([("./", b"")] * 20 + [("a.txt", b"x")])
    result = _run(tmp_path, "outer.zip",
                  _zip_bytes([("inner.zip", inner), ("a.txt", b"x")]))
    assert not result.passed and "over 10 members" in _joined(result)
    # A few root entries stay ordinary packaging.
    monkeypatch.setattr(checks_archive, "_ARCHIVE_MEMBER_CAP", 100_000)
    result = _run(tmp_path, "few.zip",
                  _zip_bytes([("./", b""), ("a.txt", b"x")]))
    assert result.passed, result.failures


# ------------------------------------------------- scaffold parity

def _scaffold_self(tmp_path, members):
    path = tmp_path / "pkg.zip"
    path.write_bytes(_zip_bytes(members))
    claim = scaffold_from_artifact(
        str(path), claim_path=str(tmp_path / "claim.json"))
    parsed = parse_claim(claim)
    parsed.base_dir = str(tmp_path)
    return claim, [r.passed for r in run_checks(parsed)]


def test_scaffold_nested_secret_gate_parity(tmp_path):
    for inner_name in ("credentials.txt", "mysecret.txt",
                       ".aws/credentials", f"api_key={VALUE}.txt",
                       f"sk-live-{VALUE}.txt", "auth_token.txt",
                       "id_ecdsa", "cert.keystore"):
        inner = _zip_bytes([(inner_name, b"s"),
                            ("app.py", b"print(1)\n" * 30)])
        claim, passed = _scaffold_self(
            tmp_path, [("inner.zip", inner),
                       ("app.py", b"print(1)\n" * 30)])
        assert not passed[0], inner_name
        assert VALUE not in json.dumps(claim), inner_name
    # The same shapes at the top level trip the gate too
    # (keystore/id_ecdsa had no gate pattern at all).
    for member in ("cert.keystore", "id_ecdsa", "id_dsa",
                   "cert.jks", "key.ppk"):
        _claim, passed = _scaffold_self(
            tmp_path, [(member, b"x"),
                       ("app.py", b"print(1)\n" * 30)])
        assert not passed[0], member
    # Ordinary nested lookalikes still scaffold clean.
    inner = _zip_bytes([("tokenizer.txt", b"s" * 50),
                        ("app.py", b"print(1)\n" * 30)])
    _claim, passed = _scaffold_self(
        tmp_path, [("inner.zip", inner),
                   ("app.py", b"print(1)\n" * 30)])
    assert all(passed)


def test_scaffold_glued_label_never_pinned(tmp_path):
    for member in (f"api_key{VALUE}.txt", f"Bearer{VALUE}.txt",
                   f"token{VALUE}.txt", f"secret{VALUE}.txt"):
        claim, passed = _scaffold_self(
            tmp_path, [(member, b"x"),
                       ("app.py", b"print(1)\n" * 30)])
        assert not passed[0], member
        assert VALUE not in json.dumps(claim), member


# ------------------------------------------------- zip64 values

def _manual_zip(extra_local=b"", extra_central=b"", disk=0,
                central_sizes=None):
    name, data = b"a.txt", b"x"
    crc = binascii.crc32(data)
    local = struct.pack(
        "<IHHHHHIIIHH", 0x04034b50, 45, 0, 0, 0, 0, crc, 1, 1,
        len(name), len(extra_local)) + name + extra_local + data
    comp, file_size = central_sizes or (1, 1)
    central = struct.pack(
        "<IHHHHHHIIIHHHHHII", 0x02014b50, (3 << 8) | 45, 45, 0, 0,
        0, 0, crc, comp, file_size, len(name), len(extra_central),
        0, disk, 0, 0, 0) + name + extra_central
    eocd = struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, 1, 1,
                       len(central), len(local), 0)
    return local + central + eocd


def test_zip64_disk_and_trailing_values(tmp_path):
    def extra(payload):
        return struct.pack("<HH", 0x0001, len(payload)) + payload

    # The disk value is 4 bytes: disk 0 is legitimate, disk 7
    # is a multi-volume member named by its real number.
    result = _run(tmp_path, "z.zip", _manual_zip(
        extra_central=extra(struct.pack("<I", 0)), disk=0xFFFF))
    assert result.passed, result.failures
    result = _run(tmp_path, "z.zip", _manual_zip(
        extra_central=extra(struct.pack("<I", 7)), disk=0xFFFF))
    assert not result.passed and "disk 7" in _joined(result)
    # Sentinel sizes plus the 4-byte disk, honest and lying.
    for disk_value, ok in ((0, True), (3, False)):
        result = _run(tmp_path, "z.zip", _manual_zip(
            extra_central=extra(struct.pack(
                "<QQI", 1, 1, disk_value)),
            disk=0xFFFF,
            central_sizes=(0xFFFFFFFF, 0xFFFFFFFF)))
        assert result.passed is ok, (disk_value, result.failures)
    # Trailing offset/disk lies past an honest size pair, a lone
    # lying size, and unclaimed trailing bytes all FAIL; the
    # honest spellings pass.
    cases = [
        (struct.pack("<QQQI", 1, 1, 9999, 7), False),
        (struct.pack("<QQQI", 1, 1, 0, 0), True),
        (struct.pack("<Q", 999), False),
        (struct.pack("<Q", 1), True),
        (struct.pack("<QQB", 1, 1, 0xFF), False),
    ]
    for payload, ok in cases:
        result = _run(tmp_path, "z.zip", _manual_zip(
            extra_central=extra(payload)))
        assert result.passed is ok, (payload.hex(), result.failures)
    # Local: a third value is unclaimed; one honest size is fine.
    result = _run(tmp_path, "z.zip", _manual_zip(
        extra_local=extra(struct.pack("<QQQ", 1, 1, 9999))))
    assert not result.passed and "zip64" in _joined(result)
    result = _run(tmp_path, "z.zip", _manual_zip(
        extra_local=extra(struct.pack("<Q", 1))))
    assert result.passed, result.failures


# ------------------------------------------------- duplicate pax

def _pax_record(key, value):
    body = f" {key}={value}\n".encode()
    for digits in range(1, 6):
        total = digits + len(body)
        if len(str(total)) == digits:
            break
    return str(total).encode() + body


def _tar_raw(name, data=b"x", typeflag=b"0"):
    hdr = bytearray(512)
    hdr[0:len(name)] = name
    hdr[100:108] = b"0000644\0"
    hdr[108:116] = b"0000000\0"
    hdr[116:124] = b"0000000\0"
    hdr[124:136] = f"{len(data):011o}\0".encode()
    hdr[136:148] = b"00000000000\0"
    hdr[148:156] = b"        "
    hdr[156:157] = typeflag
    hdr[257:263] = b"ustar\0"
    hdr[263:265] = b"00"
    hdr[148:156] = f"{sum(hdr):06o}\0 ".encode()
    return bytes(hdr) + data + b"\0" * ((-len(data)) % 512)


def _tar_pax(pax_data, global_=False):
    return (_tar_raw(b"pax", pax_data,
                     typeflag=b"g" if global_ else b"x")
            + _tar_raw(b"a.txt") + b"\0" * 1024)


def test_unknown_pax_hdrcharset_fails(tmp_path):
    result = _run(tmp_path, "d.tar", _tar_pax(
        _pax_record("hdrcharset", "CP437")))
    assert not result.passed
    assert "hdrcharset" in _joined(result), result.failures
    result = _run(tmp_path, "d.tar", _tar_pax(
        _pax_record("hdrcharset", "CP437"), global_=True))
    assert not result.passed
    # Nested unknown hdrcharset fails like a top-level one.
    result = _run(tmp_path, "o.zip", _zip_bytes(
        [("inner.tar", _tar_pax(_pax_record("hdrcharset", "CP437"))),
         ("a.txt", b"x")]))
    assert not result.passed
    # Honest spellings pass: BINARY charset. Duplicate keys stay
    # last-wins, as GNU tar and tarfile agree (earlier pin).
    result = _run(tmp_path, "d.tar", _tar_pax(
        _pax_record("hdrcharset", "BINARY")
        + _pax_record("path", "../.env")
        + _pax_record("path", "a.txt")))
    assert result.passed, result.failures


# ------------------------------------------------- labelled names

def test_labelled_filename_values_masked(tmp_path):
    for name in (f"api_key-{VALUE}.txt", f"api_key_{VALUE}.txt",
                 f"token;{VALUE}.txt", f"password#{VALUE}.txt",
                 f"secret|{VALUE}.txt", f"api_key.{VALUE}.txt",
                 f"api_key{VALUE}.txt", f"Bearer{VALUE}.txt"):
        result = _run(tmp_path, "lab.zip", _zip_bytes(
            [(name, b"x"), (f"{VALUE}.txt", b"y"),
             ("a.txt", b"z")]))
        assert result.passed, (name, result.failures)
        assert VALUE not in json.dumps(result.evidence), name
        assert VALUE not in _joined(result), name
    # Ordinary lookalikes stay readable in the receipt.
    result = _run(tmp_path, "lab.zip", _zip_bytes(
        [("secretary.txt", b"x"), ("tokenizer.txt", b"y")]))
    names = [m["name"] for m in result.evidence["members"]]
    assert names == ["secretary.txt", "tokenizer.txt"]


# ------------------------------------------------- generic lint

def test_generic_entrypoint_lint():
    from showproof.strength import generic_member, glob_member_factor
    for name in ("a/setup.py", "b/package.json", "c/dockerfile",
                 "d/makefile", "e/changelog.md", "f/manifest.json",
                 "ＲＥＡＤＭＥ.md", "readme.md ", "README*.md",
                 "[R]EADME.md", "x/index.html", "x/main.py"):
        assert generic_member(name), name
    # app.py/app.js stay root-only (the scaffold's own pin).
    assert generic_member("app.py")
    assert not generic_member("dist/app.py")
    assert not generic_member("dist/checkout.py")
    assert glob_member_factor("[a-z][a-z][a-z][a-z].py") == 0.25
    assert glob_member_factor("dist/checkout*") == 0.5
    assert glob_member_factor("dist/checkout.py") == 1.0


# ------------------------------------------------- pinned sound

def test_traversal_duplicate_link_descriptor_pins(tmp_path):
    for name in ("../.env", "a/../../.env", "/etc/passwd",
                 "C:/windows/x", "C:x", "//server/share",
                 "a\\..\\.env", "a/.."):
        result = _run(tmp_path, "t.zip",
                      _zip_bytes([(name, b"s"), ("a.txt", b"x")]))
        assert not result.passed, name
    for members in ([("a.txt", b"x"), ("A.TXT", b"y")],
                    [("café.txt", b"x"), ("cafe\u0301.txt", b"y")],
                    [("a/", b""), ("a", b"x")]):
        result = _run(tmp_path, "d.zip", _zip_bytes(members))
        assert not result.passed and "duplicate" in _joined(result)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w",
                      format=tarfile.GNU_FORMAT) as archive:
        for name, kind, target in (
                ("link", tarfile.SYMTYPE, "/etc/passwd"),
                ("hard", tarfile.LNKTYPE, "a.txt")):
            info = tarfile.TarInfo(name)
            info.type = kind
            info.linkname = target
            archive.addfile(info)
        info = tarfile.TarInfo("a.txt")
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))
    result = _run(tmp_path, "links.tar", buf.getvalue())
    assert not result.passed and "link member" in _joined(result)
    # Data descriptor: honest passes, lying sizes FAIL.
    name, data = b"a.txt", b"hello"
    crc = binascii.crc32(data)

    def descriptor_zip(desc_crc, desc_comp, desc_file):
        local = struct.pack(
            "<IHHHHHIIIHH", 0x04034b50, 20, 0x8, 0, 0, 0, 0, 0, 0,
            len(name), 0) + name + data
        descriptor = struct.pack(
            "<IIII", 0x08074b50, desc_crc, desc_comp, desc_file)
        central = struct.pack(
            "<IHHHHHHIIIHHHHHII", 0x02014b50, (3 << 8) | 20, 20,
            0x8, 0, 0, 0, crc, len(data), len(data), len(name),
            0, 0, 0, 0, 0, 0) + name
        eocd = struct.pack(
            "<IHHHHIIH", 0x06054b50, 0, 0, 1, 1, len(central),
            len(local) + len(descriptor), 0)
        return local + descriptor + central + eocd

    result = _run(tmp_path, "dd.zip",
                  descriptor_zip(crc, len(data), len(data)))
    assert result.passed, result.failures
    result = _run(tmp_path, "dd.zip",
                  descriptor_zip(crc, len(data), 999))
    assert not result.passed and "descriptor" in _joined(result)


def test_comment_scope_and_nested_bound_pins(tmp_path):
    # Comments judge nothing and leak nothing (documented scope).
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        info = zipfile.ZipInfo("a.txt")
        info.comment = f"api_key={VALUE}".encode()
        payload = f"api_key={VALUE}".encode()
        info.extra = struct.pack("<HH", 0x9999, len(payload)) + payload
        archive.writestr(info, b"x")
        archive.comment = f"api_key={VALUE}".encode()
    result = _run(tmp_path, "c.zip", buf.getvalue())
    assert result.passed, result.failures
    assert VALUE not in json.dumps(result.evidence)
    # A nested expansion past the claimed bound FAILs on the
    # cumulative budget even though the outer total is small;
    # the same ratio inside the bound is not itself a failure.
    inner = _zip_bytes([("big.bin", b"\0" * 5_000_000)])
    result = _run(tmp_path, "nest.zip",
                  _zip_bytes([("inner.zip", inner), ("a.txt", b"x")]),
                  {"max_total_bytes": 100_000})
    assert not result.passed
    result = _run(tmp_path, "nest.zip",
                  _zip_bytes([("inner.zip", inner), ("a.txt", b"x")]),
                  {"max_total_bytes": 50_000_000})
    assert result.passed, result.failures


def test_docs_skill_explain_cover_round7():
    docs = open(os.path.join(ROOT, "docs", "claim-format.md")).read()
    # Skill split: core + per-task recipes; pins read the bundle.
    import glob
    skill = open(os.path.join(ROOT, "skills", "showproof",
                              "SKILL.md")).read()
    for path in sorted(glob.glob(os.path.join(
            ROOT, "skills", "showproof", "recipes", "*.md"))):
        skill += open(path).read()
    assert "hdrcharset" in docs
    # Recipe trim (ceabb16): skill keeps generic "pax/ACL/xattr
    # lies"; hdrcharset stays named in docs/claim-format.md.
    for text in (docs, skill):
        assert "./*.env" in text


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
