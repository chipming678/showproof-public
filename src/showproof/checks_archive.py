"""The archive check runner (zip / tar structure and members).

Extracted mechanically from checks.py: _check_archive and
_check_archive_inner, zip/tar member-name and structure judging,
trailing-data and nested-archive detection, and the member caps.

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_archive`, `checks._archive_fold`,
...) keep working and keep naming the same objects. This module
imports only the standard library plus .checks_core (_resolve,
_sha256_counted, _path_kind, secret-shaped masking,
_evidence_column_name), .checks_network and .checks_text at top
level, so there is no import cycle. New code should import from
here directly. Monkeypatch where a name is looked up:
_check_archive_inner resolves _archive_fold and the _ARCHIVE_*
caps in this module, so patches aimed at that caller belong
here, not on checks.
"""

from __future__ import annotations

import io
import os
import re
import stat as _stat
import struct
import unicodedata
import zlib

from .checks_core import (
    _evidence_column_name,
    _mask_secret_shaped_text,
    _path_kind,
    _resolve,
    _sha256_counted,
)
from .checks_network import _labelled_values_in_text
from .checks_text import (
    _INVISIBLE_RE,
    _WS_FOLD,
    _WS_RE,
    _as_list,
    _lookalike_fold,
    _nfc,
    _short_repr,
)


_ARCHIVE_MEMBER_CAP = 100_000
_ARCHIVE_VERIFY_CAP = 1024 * 1024 * 1024  # uncompressed bytes read+CRC'd
_ARCHIVE_NESTED_CAP = 64 * 1024 * 1024  # nested archive bytes held in RAM
_ARCHIVE_NESTED_DEPTH = 2
# (extensions, format, compression the name promises, label).
# Compression is part of the name's promise: a gzip tar renamed
# .tar.bz2 breaks every consumer that trusts the suffix, exactly
# like tar bytes named .zip. ".7z"/".rar" promise a format this
# check cannot verify at all, and a bare ".gz" promises a
# single-file stream, not a member list -- zip/tar bytes under
# those names are format lies, not passes.
_ARCHIVE_EXT_FORMATS = (
    ((".tar.gz", ".tgz"), "tar", "gzip", "gzip tar"),
    ((".tar.bz2", ".tbz2", ".tbz"), "tar", "bzip2", "bzip2 tar"),
    ((".tar.xz", ".txz"), "tar", "xz", "xz tar"),
    ((".tar.zst", ".tzst"), "tar", "zstd", "zstd tar"),
    ((".tar",), "tar", None, "uncompressed tar"),
    ((".zip", ".jar", ".whl", ".epub", ".apk", ".nupkg", ".vsix"),
     "zip", None, "zip"),
    ((".7z",), "7z", None, "7z (unsupported: only zip/tar verify)"),
    ((".rar",), "rar", None, "rar (unsupported: only zip/tar verify)"),
    # Other package/archive formats this check cannot verify:
    # zip/tar bytes under these names are format lies, and a
    # nested member carrying one is unverifiable, exactly like
    # 7z/rar (a secret inside a .deb/.cab/.iso is not proven
    # absent by scanning the outer member list).
    ((".cab", ".deb", ".rpm", ".iso", ".cpio", ".msi", ".dmg"),
     "unsupported", None,
     "non-zip/tar archive (unsupported: only zip/tar verify)"),
    ((".tar.lz4", ".tar.br", ".tar.z", ".tar.lzma", ".tar.lzo"),
     "unsupported", None,
     "tar with unsupported compression (only gzip/bzip2/xz "
     "tar verify)"),
    ((".gz", ".bz2", ".xz", ".zst", ".lz4", ".br"), "single-file",
     None, "single-file compression, not an archive"),
)
_ARCHIVE_RESERVED = {"con", "prn", "aux", "nul"} | {
    f"{prefix}{n}" for prefix in ("com", "lpt") for n in range(1, 10)}


def _archive_compression(head: bytes):
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    if head.startswith(b"BZh"):
        return "bzip2"
    if head.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if head.startswith(b"\x28\xb5\x2f\xfd"):
        return "zstd"
    return None


def _archive_fold(name: str) -> str:
    """Extraction-collision key: case twins and NFC/NFD twins are
    one file on case-insensitive / normalizing filesystems
    (Windows, default macOS), so extraction order would decide
    the contents exactly like an exact duplicate."""
    if name.isascii():
        # NFC/NFKC are identity on ASCII; only the whitespace
        # fold can bite (a pattern carrying a tab).
        folded = name.translate(_WS_FOLD) \
            if _WS_RE.search(name) else name
        return folded.casefold()
    return _lookalike_fold(
        unicodedata.normalize("NFC", name)).casefold()


def _archive_member_name(raw: str):
    """(normalized member path, unsafe reason or None).

    Normalization drops '.' and empty segments (tar's './x'), so a
    claim pattern names the path extraction would produce. Anything
    that could escape an extraction root -- absolute, drive-letter,
    '..' segment, backslash separator (a traversal on Windows, an
    ambiguous name elsewhere) -- is unsafe, not normalized away.
    """
    if not raw or "\x00" in raw:
        return "", "empty or NUL-bearing member name"
    if _ARCHIVE_BAD_NAME_RE.search(raw):
        # Control/bidi/zero-width characters disguise a member in
        # listings and receipts; lone surrogates are undecodable
        # name bytes (tar surrogateescape) whose real spelling no
        # pattern can honestly claim.
        return raw, ("control/format or undecodable character in "
                     "member name")
    if "\\" in raw:
        return raw, "backslash in member name (path separator on Windows)"
    # Fast path for the ordinary member name (the overwhelming
    # majority of a 100k-member archive): no empty/'.'/'..'
    # segment to drop or reject, no ':' stream, no segment
    # ending in dot/space, no reserved device segment -- each
    # ruled out by a C scan, so the split + per-segment Python
    # loop below only runs for names that need judging.
    if ":" not in raw and "//" not in raw and "/./" not in raw \
            and "/../" not in raw \
            and not raw.startswith(("/", "./", "../")) \
            and not raw.endswith(("/.", "/..")) \
            and raw not in (".", "..") \
            and not _ARCHIVE_TRAILING_DOT_SPACE_RE.search(raw) \
            and not _ARCHIVE_RESERVED_RE.search(raw):
        return raw[:-1] if raw.endswith("/") else raw, None
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return raw, "absolute member path"
    segments = [seg for seg in raw.split("/") if seg not in ("", ".")]
    if ".." in segments:
        return raw, "'..' traversal in member path"
    for seg in segments:
        # Windows extraction silently strips trailing dots/spaces
        # (".env." and ".env " both land as ".env", evading a
        # not_contains ["*.env"]), treats "name:stream" as an
        # alternate data stream of "name", and reserves device
        # names -- none of those spellings can be claimed honestly.
        if seg != seg.rstrip(
                ". \u00a0\u1680\u2000\u2001\u2002\u2003\u2004"
                "\u2005\u2006\u2007\u2008\u2009\u200a\u202f"
                "\u205f\u3000") or ":" in seg:
            return raw, ("member name segment Windows extraction "
                         "rewrites (trailing dot/space or ':' stream)")
        if seg.split(".")[0].casefold() in _ARCHIVE_RESERVED:
            return raw, "reserved Windows device member name"
    return "/".join(segments), None


# Controls (C0/C1/DEL), lone surrogates, the braille blank, and
# every default-ignorable format character the text search
# strips (_INVISIBLE_RE: variation selectors, Mongolian free
# variation selectors, Hangul/Khmer fillers, combining grapheme
# joiner, Arabic number signs, tag characters, specials) as one
# C regex search: the Python walk ran on every member of a
# 100k-member archive. ".env" + a variation selector (or a
# braille blank, or a C1 control) extracts as a visually
# identical twin no not_contains pattern names, exactly like
# the zero-width spellings this set started with -- the archive
# set had drifted to a subset of the search set.
_ARCHIVE_BAD_NAME_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\\ud800-\\udfff\u2800]|"
    + _INVISIBLE_RE.pattern)
# A segment ending in a dot or any unicode space is a disguised
# spelling (".env\u00a0" reads as ".env" in a listing and slips
# a "*.env" gate; Windows strips the ASCII forms outright).
_ARCHIVE_TRAILING_DOT_SPACE_RE = re.compile(
    "[. \u00a0\u1680\u2000-\u200a\u202f\u205f\u3000](/|$)")
_ARCHIVE_RESERVED_RE = re.compile(
    r"(^|/)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|/|$)",
    re.IGNORECASE | re.ASCII)


def _archive_glob_matcher(pat: str):
    """(plain_match, under_match, literal_run) for a member glob.

    fnmatch.translate is quadratic on unmatched '[' runs --
    each '[' rescans to end-of-pattern for its ']' -- so a
    contains pattern of 16k brackets took ~40s before any
    member was judged. Unmatched brackets are literal in
    fnmatch; respelling each as the class '[[]' (same match)
    leaves translate only disjoint valid classes to scan.
    The longest literal run is a necessary substring of any
    match (plain or under pat + '/*'), so member scans settle
    most names with one C substring search instead of two
    regex matches per pattern per member."""
    import fnmatch
    if "*" not in pat and "?" not in pat and (
            "]" not in pat or "[" not in pat):
        # No wildcard and no possible character class.
        return (lambda name, pat=pat: name == pat,
                lambda name, pat=pat: name.startswith(pat + "/"),
                pat)
    transformed, run, longest = [], [], ""
    wildcard = False
    index, size = 0, len(pat)
    last_close = pat.rfind("]")
    while index < size:
        char = pat[index]
        if char in "*?":
            wildcard = True
            transformed.append(char)
            if len(run) > len(longest):
                longest = "".join(run)
            run = []
            index += 1
        elif char == "[":
            close = index + 1
            if close < size and pat[close] == "!":
                close += 1
            if close < size and pat[close] == "]":
                close += 1
            # No ']' at/after close: unmatched, without a
            # find() rescanning the tail from every '['.
            close = pat.find("]", close) \
                if close <= last_close else -1
            if close < 0:
                transformed.append("[[]")
                run.append("[")
                index += 1
            else:
                wildcard = True
                transformed.append(pat[index:close + 1])
                if len(run) > len(longest):
                    longest = "".join(run)
                run = []
                index = close + 1
        else:
            transformed.append(char)
            run.append(char)
            index += 1
    if not wildcard:
        # A literal member name (the scaffold's pins, a bracket
        # run): equality/prefix, no regex to compile at all.
        return (lambda name, pat=pat: name == pat,
                lambda name, pat=pat: name.startswith(pat + "/"),
                pat)
    if len(run) > len(longest):
        longest = "".join(run)
    safe = "".join(transformed)
    return (re.compile(fnmatch.translate(safe)).match,
            re.compile(fnmatch.translate(safe + "/*")).match,
            longest)


def _zip_is_dir(info, raw):
    """Directory by any spelling an extractor honours: trailing
    slash, unix directory mode, or the MS-DOS directory
    attribute in the low external-attr byte. Checking only the
    first two let an empty "README.md" carrying the DOS
    directory bit prove contains on Windows, where it extracts
    as a directory (and a payload-carrying one hid its bytes
    from the directory-payload rule)."""
    mode = (info.external_attr >> 16) & 0xFFFF
    return raw.endswith("/") or bool(
        mode and _stat.S_ISDIR(mode)) or bool(
        info.external_attr & 0x10)


def _zip_member_reason(info, raw, is_dir, reason):
    mode = (info.external_attr >> 16) & 0xFFFF
    if reason is None and info.external_attr & 0x08:
        # MS-DOS volume-label entry: not a file on any extractor
        # that honours the attribute, whatever its name claims.
        reason = "volume-label member (not a file)"
    if reason is None and info.external_attr & 0x0440:
        # Windows FILE_ATTRIBUTE_DEVICE (0x40) / REPARSE_POINT
        # (0x400) in the low attribute word: a junction/symlink
        # or device spelling with no unix mode bits, which
        # passed as a regular file beside the volume-label bit.
        reason = ("reparse-point/device member (Windows "
                  "attribute, not a regular file)")
    if reason is None and mode and _stat.S_ISLNK(mode):
        reason = "symlink member"
    elif reason is None and mode and _stat.S_IFMT(mode) not in (
            0, _stat.S_IFREG, _stat.S_IFDIR, _stat.S_IFLNK):
        # A fifo/device/socket mode in a zip is the same special
        # member tar rejects; only checking S_ISLNK let them pass
        # as regular files.
        reason = "special member (fifo/device/socket mode)"
    if reason is None and not is_dir and mode & 0o6000:
        # Extraction preserving modes would plant a setuid/setgid
        # binary; that is the same privilege hazard as a device
        # member, not a regular file. (Setgid/sticky directories
        # are ordinary group/tmp semantics and stay allowed.)
        reason = "setuid/setgid member mode"
    if reason is None and info.flag_bits & 0x2041:
        # Bit 0 traditional, bit 6 strong encryption, bit 13
        # masked local-header values (central-directory
        # encryption): contents/headers cannot be verified as
        # plain members. Checking bit 0 alone let a masked
        # member pass on its central-directory spelling.
        reason = "encrypted member (contents cannot be verified)"
    if reason is None and is_dir and info.file_size:
        # A directory entry carrying payload hides bytes from the
        # member count/total (and, in tar, can swallow the members
        # after it): never a legitimate package shape.
        reason = (f"directory member carries {info.file_size} "
                  f"payload byte(s)")
    if reason is None and info.compress_type not in (0, 8, 12, 14):
        # zipfile verifies store/deflate/bzip2/lzma only. A file
        # member in another method failed at open, but a directory
        # entry is never opened, so a method-93 (zstd) directory
        # passed beside a good file as a verified package shape
        # no extractor here can read.
        reason = (f"unsupported compression method "
                  f"{info.compress_type} (contents cannot be "
                  f"verified; only store/deflate/bzip2/lzma "
                  f"verify)")
    if reason is None and info.compress_type == 0 \
            and info.compress_size != info.file_size:
        # A stored member's compressed range IS its contents:
        # extra bytes past file_size are garbage the reader
        # silently discards (counted == declared, CRC of the
        # prefix matches), and a short range is truncated.
        reason = (f"stored member compressed size "
                  f"{info.compress_size} disagrees with its "
                  f"uncompressed size {info.file_size} (corrupt: "
                  f"garbage or truncation inside the member data)")
    return reason


def _pax_filemode(value):
    """Parsed SCHILY.filemode octal mode, or None if unparseable.
    Star/libarchive-style extractors honour this pax key over the
    ustar mode field, so a setuid/symlink mode recorded only here
    retypes the member past the judged header mode."""
    try:
        return int(str(value).strip(), 8)
    except (TypeError, ValueError):
        return None


def _pax_privilege_key(key, value=None):
    """Pax header keys that plant privilege on extraction:
    capability/security/system/trusted xattrs, ACLs, and file
    flags. user.* xattrs are inert metadata and stay allowed."""
    lower = str(key).lower()
    if lower == "schily.filemode":
        mode = _pax_filemode(value)
        return mode is None or bool(mode & 0o6000) \
            or _stat.S_IFMT(mode) not in (0, _stat.S_IFREG,
                                          _stat.S_IFDIR)
    if ".acl." in lower or lower.startswith("schily.acl") \
            or "posix1e" in lower or lower.endswith(".fflags") \
            or lower == "schily.fflags":
        return True
    at = lower.find(".xattr.")
    if at >= 0:
        namespace = lower[at + 7:].split(".", 1)[0]
        return namespace != "user"
    return lower in ("security.capability",)


def _tar_member_reason(member, is_dir, reason):
    if reason is None and (member.issym() or member.islnk()):
        reason = "link member (symlink/hardlink)"
    elif reason is None and not (member.isfile() or is_dir):
        reason = (f"special member (type {member.type!r}: "
                  f"device/fifo/other)")
    if reason is None and member.isfile() \
            and member.name.endswith("/"):
        # GNU tar extracts a regular member named "dist/" as a
        # directory; counting it as a file member let an empty
        # directory satisfy min_members/contains.
        reason = ("regular member with a directory-shaped "
                  "(trailing-slash) name")
    if reason is None and member.isfile() \
            and (member.mode or 0) & 0o6000:
        reason = "setuid/setgid member mode"
    if reason is None:
        bad = [key for key, value
               in (member.pax_headers or {}).items()
               if _pax_privilege_key(key, value)]
        if bad:
            reason = (f"privilege-bearing pax header "
                      f"{_short_repr(bad[0])} (capability/ACL/"
                      f"xattr/filemode extraction would plant "
                      f"privilege or a different member type)")
    if reason is None:
        # SCHILY.filemode disagreeing with the header mode (even
        # a plain exec-bit difference) and SCHILY.realsize
        # disagreeing with the judged size are parser
        # differentials: extractors honouring the pax spelling
        # plant a different mode / a larger sparse file than
        # the member list and total_bytes claim.
        pax = member.pax_headers or {}
        for key, value in pax.items():
            lower = str(key).lower()
            if lower == "schily.filemode":
                mode = _pax_filemode(value)
                if mode is not None and (mode & 0o7777) \
                        != ((member.mode or 0) & 0o7777):
                    reason = (f"pax SCHILY.filemode {value!r} "
                              f"disagrees with the member mode "
                              f"{oct(member.mode or 0)} "
                              f"(extractors honouring the pax "
                              f"spelling plant that mode)")
                    break
            elif lower == "schily.realsize":
                try:
                    realsize = int(str(value).strip())
                except (TypeError, ValueError):
                    realsize = None
                if realsize != member.size:
                    reason = (f"pax SCHILY.realsize {value!r} "
                              f"disagrees with the member size "
                              f"{member.size} (sparse real size "
                              f"extraction would produce is not "
                              f"the judged size)")
                    break
    if reason is None and is_dir and member.size:
        reason = (f"directory member carries {member.size} "
                  f"payload byte(s)")
    return reason


def _zip_multidisk(tail: bytes) -> bool:
    """True when the end-of-central-directory record says this is
    one disk of a multi-volume set (the other volumes' members
    are not here to verify). Zip64 sentinels (0xFFFF) are not
    disk numbers."""
    at = tail.rfind(b"PK\x05\x06")
    while at >= 0 and len(tail) - at >= 22:
        (disk, cd_disk, entries_disk, entries_total,
         _cd_size, _cd_off, comment_len) = struct.unpack(
            "<HHHHIIH", tail[at + 4:at + 22])
        if at + 22 + comment_len == len(tail):
            return bool(
                (disk not in (0, 0xFFFF))
                or (cd_disk not in (0, 0xFFFF))
                or (entries_disk != entries_total
                    and 0xFFFF not in (entries_disk, entries_total)))
        at = tail.rfind(b"PK\x05\x06", 0, at)
    return False


_ARCHIVE_GAP_SCAN_CAP = 64 * 1024 * 1024
_ARCHIVE_TRAILING_CAP = 64 * 1024 * 1024
_ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x01\x02", b"PK\x05\x06",
                   b"PK\x07\x08", b"PK\x06\x06", b"PK\x06\x07")


def _zip_extra_fields(extra: bytes):
    """{id: bytes} or None when the extra-field chain is
    malformed (a truncated block hides fields from one parser
    that another consumer may still honour)."""
    fields = {}
    at = 0
    while at + 4 <= len(extra):
        field_id, field_size = struct.unpack(
            "<HH", extra[at:at + 4])
        at += 4
        if at + field_size > len(extra) or field_id in fields:
            # A duplicate field id is a parser differential:
            # first-wins and last-wins extractors honour
            # different zip64 sizes / unicode-path renames.
            return None
        fields[field_id] = extra[at:at + field_size]
        at += field_size
    return fields if at == len(extra) else None


def _zip_extra_problems(extra, filename, name_bytes, flags):
    """Extra fields that rename or retype a member past the
    central-directory spelling: AES/strong-encryption markers,
    the Info-ZIP Unicode Path field (0x7075 -- extractors that
    honour it extract the alternate name, so a local-only field
    renaming a.txt to ../.env passed the central list), and the
    ASi Unix field (0x756e) carrying a symlink/special/setuid
    mode the external attributes do not show."""
    problems = []
    if 0x9901 in extra or 0x0017 in extra:
        problems.append(
            f"member {_short_repr(filename)} carries an "
            f"AES/strong-encryption extra field (contents "
            f"cannot be verified as plain)")
    if 0x7075 in extra:
        payload = extra[0x7075]
        try:
            stored = name_bytes.decode(
                "utf-8" if flags & 0x800 else "cp437")
            alternate = payload[5:].decode("utf-8") \
                if len(payload) >= 5 else None
        except UnicodeDecodeError:
            stored, alternate = None, None
        if alternate is None or alternate != stored:
            problems.append(
                f"member {_short_repr(filename)} carries a "
                f"unicode-path extra field renaming it to "
                f"{_short_repr(alternate)} (extractors honouring "
                f"the field extract that name, not the listed "
                f"one)")
    if 0x756e in extra:
        payload = extra[0x756e]
        mode = struct.unpack("<H", payload[4:6])[0] \
            if len(payload) >= 6 else None
        if mode is None or _stat.S_IFMT(mode) not in (
                0, _stat.S_IFREG, _stat.S_IFDIR) \
                or mode & 0o6000:
            problems.append(
                f"member {_short_repr(filename)} carries an "
                f"ASi Unix extra field with a symlink/special/"
                f"setuid mode (extractors honouring the field "
                f"plant that type, not a regular file)")
    return problems


def _zip_structure_problems(fh, archive, size):
    """Structural lies zipfile's central-directory view hides.

    Returns (problems, facts). zipfile reads members from the
    central directory, so a prepended stub (self-extracting
    polyglot), trailing bytes after the end record (a second
    archive/garbage), an orphan local entry no central record
    lists (streaming extractors still emit it), a local header
    or data descriptor that disagrees with the central record
    (streaming extractors honour the local spelling), and
    end-record count/size lies all passed on the central list
    alone. Gaps with no zip signature stay allowed (APK signing
    blocks, alignment padding); a gap carrying a zip record
    signature is a hidden structure, not padding.
    """
    problems = []
    facts = {}

    def problem(text):
        if len(problems) < 8:
            problems.append(text)

    # The audit reads four small slices per member (central
    # head+record, local head+body), mostly sequentially: a
    # seek+read per slice was 20k syscalls on a 5k-member zip.
    # Serve slices from one bounded window, refilled in larger
    # reads; a slice bigger than the window (a gap scan) reads
    # directly and does not evict it. The window is a snapshot
    # of the bytes as first read, which is the consistent view
    # the audit judges.
    window = [0, b""]  # [start, bytes]

    def read_at(offset, count):
        if offset < 0 or count < 0 or offset > size:
            return b""
        count = min(count, size - offset)
        start, data = window
        if start <= offset and offset + count <= start + len(data):
            return data[offset - start:offset - start + count]
        fh.seek(offset)
        if count > 262144:
            return fh.read(count)
        data = fh.read(min(max(count, 65536), size - offset))
        window[0], window[1] = offset, data
        return data[:count]

    infos = archive.infolist()
    if len(infos) > _ARCHIVE_MEMBER_CAP:
        # The member-cap failure already fails this closed;
        # auditing every local header would only amplify a
        # crafted central directory.
        return problems, facts
    start_dir = archive.start_dir
    # End record: the one whose comment ends exactly at EOF.
    tail_at = max(0, size - (65557 + 22))
    tail = read_at(tail_at, size - tail_at)
    eocd = None
    at = tail.rfind(b"PK\x05\x06")
    while at >= 0 and len(tail) - at >= 22:
        fields = struct.unpack("<HHHHIIH", tail[at + 4:at + 22])
        if tail_at + at + 22 + fields[6] == size:
            eocd = (tail_at + at,) + fields
            break
        at = tail.rfind(b"PK\x05\x06", 0, at)
    if eocd is None:
        problem("trailing bytes after the zip end-of-central-"
                "directory record (appended archive/garbage is "
                "not part of the verified member list)")
        facts["trailing_bytes"] = "unknown"
    else:
        _at, _disk, _cd_disk, entries_disk, entries_total, \
            cd_size, cd_offset, _comment = eocd
        for label, count in (("entries on this disk", entries_disk),
                             ("entries total", entries_total)):
            if count != 0xFFFF and count != len(infos):
                problem(f"zip end record claims {count} {label}, "
                        f"central directory lists {len(infos)}")
        if cd_size != 0xFFFFFFFF and start_dir + cd_size > _at:
            problem("zip end record central-directory size "
                    "overruns the end record")
        if cd_offset != 0xFFFFFFFF:
            if cd_offset > start_dir:
                problem("zip end record central-directory offset "
                        "disagrees with the directory location")
            elif cd_offset < start_dir:
                facts["prepended_bytes"] = start_dir - cd_offset
    # Central directory records, in order.
    cursor = start_dir
    for info in infos:
        head = read_at(cursor, 46)
        if len(head) < 46 or head[:4] != b"PK\x01\x02":
            problem("central directory record is missing or "
                    "malformed where the directory claims it")
            cursor = None
            break
        name_len, extra_len, comment_len = struct.unpack(
            "<HHH", head[28:34])
        record = read_at(cursor + 46, name_len + extra_len
                         + comment_len)
        if len(record) < name_len + extra_len + comment_len:
            problem("central directory record overruns the file")
            cursor = None
            break
        extra = _zip_extra_fields(
            record[name_len:name_len + extra_len])
        if extra is None:
            problem(f"central directory extra fields for "
                    f"{_short_repr(info.filename)} are malformed")
            extra = {}
        central_flags = struct.unpack("<H", head[8:10])[0]
        for text in _zip_extra_problems(
                extra, info.filename, record[:name_len],
                central_flags):
            problem(text)
        # The member's starting disk: a nonzero value says the
        # member lives on another volume of a multi-disk set,
        # whatever the end record claims. The zip64 extra field
        # carries the real value when the field is a sentinel,
        # in sentinel-field order (sizes, offset, disk).
        disk_start = struct.unpack("<H", head[34:36])[0]
        central_comp, central_file = struct.unpack(
            "<II", head[20:28])
        central_offset = struct.unpack("<I", head[42:46])[0]
        # Zip64 extra values ride in field order (uncompressed,
        # compressed, offset -- 8 bytes each -- then starting
        # disk, 4 bytes) for sentinel fields; force-zip64
        # writers also record values beside plain fields, and
        # extractors that prefer the extra honour those too, so
        # every value present must agree, not only the sentinel
        # ones (a lone lying size, or a lying offset/disk past
        # an honest size pair, passed). The disk value is 4
        # bytes: reading it as an 8-byte slot false-failed a
        # legitimate disk-0 sentinel and reported disk None.
        zip64 = extra.get(0x0001, b"")
        fields = [
            (central_file == 0xFFFFFFFF, info.file_size, 8),
            (central_comp == 0xFFFFFFFF, info.compress_size, 8),
            (central_offset == 0xFFFFFFFF, info.header_offset, 8),
            (disk_start == 0xFFFF, 0, 4)]
        at = 0
        zip64_bad = False
        for index, (sentinel, expected, width) in enumerate(fields):
            required_later = sum(
                w for s, _e, w in fields[index + 1:] if s)
            if not sentinel and len(zip64) - at \
                    < width + required_later:
                continue  # optional force-zip64 value absent
            if len(zip64) - at < width:
                zip64_bad = True
                break
            value = int.from_bytes(zip64[at:at + width], "little")
            at += width
            if index == 3 and value != 0:
                problem(f"member {_short_repr(info.filename)} "
                        f"starts on disk {value} of a "
                        f"multi-volume zip (other volumes cannot "
                        f"be verified)")
            elif value != expected:
                zip64_bad = True
        if at != len(zip64):
            zip64_bad = True  # trailing bytes no field claims
        if zip64_bad:
            problem(f"central zip64 extra values for "
                    f"{_short_repr(info.filename)} disagree with "
                    f"the member's sizes/offset")
        if disk_start not in (0, 0xFFFF):
            problem(f"member {_short_repr(info.filename)} starts "
                    f"on disk {disk_start} of a multi-volume zip "
                    f"(other volumes cannot be verified)")
        cursor += 46 + name_len + extra_len + comment_len
    if cursor is not None and eocd is not None:
        if eocd[5] != 0xFFFFFFFF \
                and cursor - start_dir != eocd[5]:
            problem(f"zip end record claims a {eocd[5]}-byte "
                    f"central directory, records occupy "
                    f"{cursor - start_dir} byte(s)")
        # Between the directory and the end record only a zip64
        # end record + locator may sit.
        gap = read_at(cursor, eocd[0] - cursor) \
            if eocd[0] >= cursor else b""
        zip64_seen = False
        if eocd[0] < cursor:
            problem("central directory overruns the zip end record")
        elif gap:
            ok = False
            if gap[:4] == b"PK\x06\x06" and len(gap) >= 56:
                record_size = struct.unpack("<Q", gap[4:12])[0]
                total = record_size + 12
                if total + 20 == len(gap) \
                        and gap[total:total + 4] == b"PK\x06\x07":
                    ok = True
                    zip64_seen = True
                    z64_disk, z64_cd_disk = struct.unpack(
                        "<II", gap[16:24])
                    entries_disk64, entries, z64_cd_size, \
                        z64_cd_offset = struct.unpack(
                            "<QQQQ", gap[24:56])
                    if z64_disk or z64_cd_disk \
                            or entries_disk64 != entries:
                        problem("zip64 end record says this is "
                                "one disk of a multi-volume zip "
                                "(other volumes cannot be "
                                "verified)")
                    if entries != len(infos):
                        problem(f"zip64 end record claims {entries} "
                                f"entries, central directory lists "
                                f"{len(infos)}")
                    if z64_cd_size != cursor - start_dir:
                        problem("zip64 end record central-directory "
                                "size disagrees with the records")
                    if z64_cd_offset > start_dir:
                        problem("zip64 end record central-directory "
                                "offset disagrees with the "
                                "directory location")
                    elif z64_cd_offset < start_dir:
                        facts["prepended_bytes"] = \
                            start_dir - z64_cd_offset
                    loc_disk, loc_offset, loc_total = \
                        struct.unpack("<IQI", gap[total + 4:
                                                  total + 20])
                    prepended = start_dir - z64_cd_offset \
                        if z64_cd_offset < start_dir else 0
                    if loc_disk or loc_total != 1 \
                            or loc_offset != cursor - prepended:
                        problem("zip64 locator disagrees with "
                                "the zip64 end record location "
                                "(multi-volume or hidden record)")
            if not ok:
                problem("unexplained bytes between the zip central "
                        "directory and its end record (hidden "
                        "structure is not part of the verified "
                        "member list)")
        if not zip64_seen and (eocd[3] == 0xFFFF
                               or eocd[4] == 0xFFFF
                               or eocd[5] == 0xFFFFFFFF
                               or eocd[6] == 0xFFFFFFFF):
            # Sentinel fields promise the real values live in a
            # zip64 end record; without one the counts/sizes are
            # unproven, not "however many zipfile listed".
            problem("zip end record carries zip64 sentinel "
                    "values but no zip64 end record is present")
    # Local headers, data ranges, descriptors, and gaps.
    ranges = []
    for info in infos:
        offset = info.header_offset
        head = read_at(offset, 30)
        if len(head) < 30 or head[:4] != b"PK\x03\x04":
            problem(f"member {_short_repr(info.filename)} has no "
                    f"local header where the central directory "
                    f"points")
            continue
        flags, method = struct.unpack("<HH", head[6:10])
        crc, comp_size, file_size = struct.unpack(
            "<III", head[14:26])
        name_len, extra_len = struct.unpack("<HH", head[26:30])
        body = read_at(offset + 30, name_len + extra_len)
        if len(body) < name_len + extra_len:
            problem(f"local header for "
                    f"{_short_repr(info.filename)} overruns the file")
            continue
        name_bytes = body[:name_len]
        try:
            local_name = name_bytes.decode(
                "utf-8" if flags & 0x800 else "cp437")
        except UnicodeDecodeError:
            local_name = None
        if local_name != info.filename:
            problem(f"local header name {_short_repr(local_name)} "
                    f"disagrees with central directory name "
                    f"{_short_repr(info.filename)} (streaming "
                    f"extractors honour the local spelling)")
        if method != info.compress_type:
            problem(f"local header compression method for "
                    f"{_short_repr(info.filename)} disagrees with "
                    f"the central directory")
        if flags != info.flag_bits:
            problem(f"local header flags for "
                    f"{_short_repr(info.filename)} disagree with "
                    f"the central directory")
        extra = _zip_extra_fields(body[name_len:])
        if extra is None:
            problem(f"local extra fields for "
                    f"{_short_repr(info.filename)} are malformed")
            extra = {}
        for text in _zip_extra_problems(
                extra, info.filename, name_bytes, flags):
            problem(text)
        # Zip64 extra values, in field order, for sentinel fields
        # (and force-zip64 writers that record real sizes there
        # while the central record carries them plainly).
        zip64 = extra.get(0x0001, b"")
        descriptor = flags & 0x8
        # Values present are judged in field order whether the
        # plain fields are sentinels or force-zip64 spellings;
        # bytes past the two size slots are a third value no
        # local field claims (an offset lie streaming readers
        # may honour), not padding.
        local_sizes = [file_size, comp_size]
        at = 0
        for index, field_value in enumerate((file_size, comp_size)):
            required_later = 8 if index == 0 \
                and comp_size == 0xFFFFFFFF else 0
            if field_value != 0xFFFFFFFF \
                    and len(zip64) - at < 8 + required_later:
                continue
            if len(zip64) - at < 8:
                local_sizes[index] = None
                continue
            local_sizes[index] = int.from_bytes(
                zip64[at:at + 8], "little")
            at += 8
        if at != len(zip64):
            problem(f"local zip64 extra field for "
                    f"{_short_repr(info.filename)} carries "
                    f"{len(zip64) - at} byte(s) past its size "
                    f"values (unclaimed zip64 value)")
        claimed = (info.file_size, info.compress_size)
        for label, local, central in zip(
                ("uncompressed size", "compressed size"),
                local_sizes, claimed):
            if local is None or (local != central
                                 and not (descriptor and local == 0)):
                problem(f"local header {label} for "
                        f"{_short_repr(info.filename)} is {local}, "
                        f"central directory claims {central}")
        # The spec reading of the local zip64 extra carries a
        # value only for sentinel fields, in order: a lone
        # compressed-size sentinel beside an extra holding
        # (file, compressed) passed the all-fields judging
        # above, while a spec streaming reader takes the first
        # value as the compressed size and reads a different
        # member range. Both readings must agree.
        spec_at = 0
        for index, field_value in enumerate((file_size, comp_size)):
            if field_value != 0xFFFFFFFF:
                continue
            value = int.from_bytes(
                zip64[spec_at:spec_at + 8], "little") \
                if len(zip64) - spec_at >= 8 else None
            spec_at += 8
            if value is None or (value != claimed[index]
                                 and not (descriptor
                                          and value == 0)):
                problem(f"local zip64 extra field for "
                        f"{_short_repr(info.filename)} disagrees "
                        f"with the central directory under the "
                        f"sentinel-fields reading (streaming "
                        f"extractors honour that spelling)")
                break
        if crc != info.CRC and not (descriptor and crc == 0):
            problem(f"local header CRC for "
                    f"{_short_repr(info.filename)} disagrees with "
                    f"the central directory")
        data_start = offset + 30 + name_len + extra_len
        data_end = data_start + info.compress_size
        end = data_end
        if descriptor:
            # Signature optional; sizes 4 or 8 bytes (zip64).
            # Accept a reading that matches the central record
            # exactly; a descriptor matching none is a lie a
            # streaming extractor would act on. Two spellings
            # used to slip: the slice was bound to `window`,
            # shadowing read_at's cache list, so any member
            # after a descriptor (or a gap after one) crashed
            # the audit into a ValueError FAIL -- every
            # multi-member streaming zip failed; and an 8-byte
            # descriptor whose compressed-size high word equals
            # the file size matched the 4-byte reading exactly,
            # leaving its tail as an unjudged gap, while a
            # zip64 reader honours the lying 8-byte size.
            desc = read_at(data_end, 24)
            readings = {}
            for sig in (4, 0):
                if sig and desc[:4] != b"PK\x07\x08":
                    continue
                for width in (4, 8):
                    need = sig + 4 + 2 * width
                    if len(desc) < need:
                        continue
                    fmt = "<I" + ("Q" if width == 8 else "I") * 2
                    readings[(sig, width)] = (need, struct.unpack(
                        fmt, desc[sig:sig + 4 + 2 * width]))
            claimed_desc = (info.CRC, info.compress_size,
                            info.file_size)
            exact = [need for need, values in readings.values()
                     if values == claimed_desc]
            matched = max(exact) if exact else None
            # A longer reading whose low words agree with the
            # central record but whose high words lie is a real
            # 8-byte descriptor, not a 4-byte one plus padding:
            # an honest 4-byte descriptor is followed by the
            # next structure, whose bytes do not complete that
            # tail. A zip64-marked entry (version 45, zip64
            # extra, sentinel sizes) must carry the 8-byte
            # spelling outright.
            zip64_marked = bool(zip64) or file_size == 0xFFFFFFFF \
                or comp_size == 0xFFFFFFFF \
                or struct.unpack("<H", head[4:6])[0] >= 45 \
                or getattr(info, "extract_version", 0) >= 45
            for (sig, width), (need, values) in readings.items():
                if width != 8 or values == claimed_desc:
                    continue
                crc_v, comp_v, file_v = values
                if crc_v == info.CRC \
                        and comp_v & 0xFFFFFFFF \
                        == info.compress_size \
                        and file_v & 0xFFFFFFFF == info.file_size:
                    matched = None
            if zip64_marked and matched is not None and not any(
                    width == 8 and values == claimed_desc
                    for (sig, width), (need, values)
                    in readings.items()):
                matched = None
            if matched is None:
                problem(f"data descriptor for "
                        f"{_short_repr(info.filename)} disagrees "
                        f"with the central directory")
                end = data_end + 16
            else:
                end = data_end + matched
        if end > size:
            problem(f"member {_short_repr(info.filename)} data "
                    f"overruns the file")
        ranges.append((offset, min(end, size), info.filename))
    first = min([start_dir] + [r[0] for r in ranges])
    if first > 0:
        facts.setdefault("prepended_bytes", first)
        problem(f"{first} prepended byte(s) before the first zip "
                f"structure (self-extracting stub/polyglot; the "
                f"file is not only the verified archive)")
    ranges.sort()
    scanned = 0
    previous_end = first
    for start, end, name in ranges + [(start_dir, start_dir, "(central directory)")]:
        if start < previous_end:
            problem(f"member {_short_repr(name)} local data "
                    f"overlaps another zip structure")
        elif start > previous_end:
            gap_len = start - previous_end
            scanned += gap_len
            if scanned > _ARCHIVE_GAP_SCAN_CAP:
                problem("unexplained gap between zip structures "
                        "is too large to prove it holds no hidden "
                        "member")
            else:
                gap = read_at(previous_end, gap_len)
                if any(sig in gap for sig in _ZIP_SIGNATURES):
                    problem("hidden zip record in the gap between "
                            "verified structures (orphan local/"
                            "central entry a streaming extractor "
                            "would emit but the central directory "
                            "does not list)")
        previous_end = max(previous_end, end)
    return problems, facts


class _TarStreamGuard:
    """Bounded tar stream: tarfile reads pax/GNU-longname
    auxiliary headers with one read(size) into memory, so a
    200MB pax header in a 200KB gzip tarball was a memory bomb
    that passed; cumulative read+forward-seek accounting also
    bounds decompression spent on headers/padding/skipped data
    across every (nested) tar in one check. Member data reads
    are already chunk-bounded by the verification budget."""

    def __init__(self, fh, counter, cap):
        self._fh = fh
        self._counter = counter
        self._cap = cap
        # Tracked position: read()/seek() used to tell() the
        # underlying stream two/three times per call (10 tells
        # per tar member through tarfile). Every access goes
        # through this guard, so the position is known here.
        self._pos = fh.tell()
        # Last bytes read, with absolute offsets: tarfile eats
        # one invalid header block as "EOF" after the last
        # member, so the trailing check must judge that block
        # from cache (seeking a gzip stream back would
        # re-decompress the whole archive).
        from collections import deque
        self._cache = deque()  # [(start, bytes), ...]
        self._cache_bytes = 0
        # Unknown hdrcharset values, recorded from the raw pax
        # block (identified by the x/g/X header read immediately
        # before it): tarfile collapses records into a dict and
        # forces UTF-8 decoding for any charset name it does not
        # know, while extractors honouring the named charset
        # decode member names to a different spelling than the
        # judged one. Duplicate keys stay last-wins, as GNU tar
        # and tarfile agree (pinned in earlier rounds).
        self.bad_hdrcharset = []
        self._expect_pax = False

    def _judge_pax_block(self, data):
        pos = 0
        while pos < len(data) and data[pos] != 0:
            space = data.find(b" ", pos, pos + 12)
            if space < 0:
                return
            try:
                length = int(data[pos:space])
            except ValueError:
                return
            if length < 5 or pos + length > len(data):
                return
            record = data[space + 1:pos + length - 1]
            key, equals, value = record.partition(b"=")
            if not equals or not key:
                return
            lowered = key.decode("utf-8", "replace").lower()
            if lowered == "hdrcharset" and value not in (
                    b"BINARY", b"ISO-IR 10646 2000 UTF-8") \
                    and value not in self.bad_hdrcharset:
                # tarfile forces UTF-8 for any other charset
                # name; extractors honouring it decode the
                # member name to a different spelling.
                self.bad_hdrcharset.append(
                    value.decode("utf-8", "replace"))
            pos += length

    def _spend(self, count):
        self._counter[0] += count
        if self._counter[0] > self._cap:
            raise OSError(
                "tar stream exceeds the decompression budget "
                "(headers/padding/skipped data included); "
                "contents past the budget cannot be proven")

    def read(self, size=-1):
        if size is None or size < 0:
            size = 1 << 20
        if size > 4 * 1024 * 1024:
            raise OSError(
                f"tar auxiliary header of {size} byte(s) is too "
                f"large to verify (pax/longname header bomb)")
        start = self._pos
        data = self._fh.read(size)
        self._pos = start + len(data)
        self._spend(len(data))
        if self._expect_pax:
            self._expect_pax = False
            self._judge_pax_block(data)
        elif len(data) == 512 and data[156:157] in b"xgXKL" \
                and _tar_header_block(data):
            # Judge the declared auxiliary size from the header
            # block itself, not only the read size above: tarfile
            # in Python 3.13+ reads pax/longname payloads in
            # bounded chunks (_safe_read) and joins them in
            # memory, so no single read exceeds the cap and a
            # 10MB pax header passed. The bomb is the declared
            # size however it is read.
            declared = _tar_header_size(data)
            if declared is not None \
                    and declared > 4 * 1024 * 1024:
                raise OSError(
                    f"tar auxiliary header of {declared} "
                    f"byte(s) is too large to verify "
                    f"(pax/longname header bomb)")
            if data[156:157] in b"xgX":
                self._expect_pax = True
        if data:
            self._cache.append((start, data))
            self._cache_bytes += len(data)
            while self._cache_bytes > 1024 * 1024 \
                    and len(self._cache) > 1:
                self._cache_bytes -= len(self._cache.popleft()[1])
        return data

    def region(self, start, end):
        """Bytes [start, end) if every byte was read through
        the guard and is still cached, else None."""
        if end <= start:
            return b""
        pieces = []
        cursor = start
        for chunk_start, chunk in self._cache:
            chunk_end = chunk_start + len(chunk)
            if chunk_end <= cursor:
                continue
            if chunk_start > cursor:
                return None
            pieces.append(chunk[cursor - chunk_start:
                                end - chunk_start])
            cursor = min(chunk_end, end)
            if cursor >= end:
                return b"".join(pieces)
        return None

    def seek(self, offset, whence=0):
        self._expect_pax = False
        before = self._pos
        result = self._fh.seek(offset, whence)
        after = result if isinstance(result, int) \
            else self._fh.tell()
        self._pos = after
        if after > before:
            self._spend(after - before)
        return result

    def tell(self):
        return self._pos

    def close(self):
        return self._fh.close()

    def readable(self):
        return True

    def seekable(self):
        return True


def _open_tar_stream(raw, compression, counter, cap):
    """tarfile over an explicit decompressor (magic-detected),
    never r:*'s try-everything: a lzma-alone stream named .tar
    is a format lie, not an uncompressed tar that happens to
    parse through the xz reader."""
    import tarfile
    if compression == "gzip":
        import gzip
        stream = gzip.GzipFile(fileobj=raw)
    elif compression == "bzip2":
        import bz2
        stream = bz2.BZ2File(raw)
    elif compression == "xz":
        import lzma
        stream = lzma.LZMAFile(raw)
    elif compression == "zstd":
        try:
            from compression import zstd
        except ImportError:
            raise OSError(
                "zstd tar cannot be verified by this Python "
                "(only zip/tar with gzip/bzip2/xz verify)") \
                from None
        stream = zstd.ZstdFile(raw)
    else:
        stream = raw
    return tarfile.open(
        fileobj=_TarStreamGuard(stream, counter, cap), mode="r:")


def _tar_trailing_problem(archive, raw_source, compression):
    """Problem string or None: everything after the last member
    must be the zero EOF/padding blocks, and the compression
    stream must actually end (CRC/trailer checked).

    Iteration stops at the first zero block and never reads the
    rest, so an appended second tar (a hidden .env for
    --ignore-zeros consumers), appended garbage, a second
    gzip/bz2/xz stream, and a gzip tar with a corrupt CRC or a
    missing trailer all passed as contents_verified. Drain the
    decompressed rest (bounded, must be zeros, at least the
    two EOF blocks); bz2/xz readers silently ignore nonzero
    garbage after the final stream, so those also get a raw
    re-decompression pass that accounts for every input byte
    (all-zero raw padding stays allowed)."""
    tar_end = archive.offset
    if compression in ("bzip2", "xz"):
        return _compressed_tar_trailing(
            raw_source, compression, tar_end)
    stream = archive.fileobj
    try:
        # tarfile also stops at an invalid header block, eating
        # it as EOF: garbage immediately after the last member
        # (no EOF blocks) was consumed before this drain and
        # never judged. Judge the already-consumed region from
        # the guard's read cache; uncached consumed bytes past
        # the last member cannot be proven padding.
        tell = stream.tell()
        if tell > tar_end:
            region = stream.region(tar_end, tell) \
                if hasattr(stream, "region") else None
            if region is None:
                return ("tar trailing bytes after the last "
                        "member cannot be proven to be only "
                        "zero EOF/padding blocks")
            if region.strip(b"\0"):
                return ("tar has non-zero trailing data after "
                        "the last member (appended archive/"
                        "garbage is not part of the verified "
                        "member list)")
        consumed = max(0, tell - tar_end)
        rest = 0
        while True:
            chunk = stream.read(1 << 20)
            if not chunk:
                break
            rest += len(chunk)
            if rest > _ARCHIVE_TRAILING_CAP:
                return ("tar has over "
                        f"{_ARCHIVE_TRAILING_CAP // 1048576}MB of "
                        f"trailing data after the last member; "
                        f"it cannot be proven to be only padding")
            if chunk.strip(b"\0"):
                return ("tar has non-zero trailing data after the "
                        "last member (appended archive/garbage is "
                        "not part of the verified member list)")
    except Exception as exc:
        return (f"tar compression stream is corrupt or "
                f"truncated after the last member: "
                f"{type(exc).__name__}: {exc}")
    if consumed + rest < 1024:
        return ("tar ends without its two zero EOF blocks "
                "(truncated archive)")
    return None


def _compressed_tar_trailing(raw_source, compression, tar_end):
    import bz2
    import lzma
    make = bz2.BZ2Decompressor if compression == "bzip2" \
        else lzma.LZMADecompressor
    magic = b"BZh" if compression == "bzip2" else b"\xfd7zXZ\x00"
    if isinstance(raw_source, (bytes, bytearray)):
        chunks = [bytes(raw_source)]
    else:
        chunks = iter(lambda: raw_source.read(1 << 20), b"")
    decompressor = make()
    total_out = 0
    out_cap = tar_end + _ARCHIVE_TRAILING_CAP
    carry = b""  # possible split magic at a chunk boundary

    def account(chunk):
        nonlocal total_out
        start = total_out
        total_out += len(chunk)
        if total_out > out_cap:
            return ("tar has over "
                    f"{_ARCHIVE_TRAILING_CAP // 1048576}MB of "
                    f"trailing data after the last member; it "
                    f"cannot be proven to be only padding")
        if total_out > tar_end:
            tail = chunk[max(0, tar_end - start):]
            if tail.strip(b"\0"):
                return ("tar has non-zero trailing data after the "
                        "last member (appended archive/garbage is "
                        "not part of the verified member list)")
        return None

    try:
        for raw_chunk in chunks:
            data = carry + raw_chunk
            carry = b""
            while data or not decompressor.needs_input:
                if decompressor.eof:
                    stripped = data.lstrip(b"\0")
                    if not stripped:
                        data = b""
                        break
                    if stripped.startswith(magic):
                        decompressor = make()
                        data = stripped
                        continue
                    if len(stripped) < len(magic) \
                            and magic.startswith(stripped):
                        carry = stripped
                        data = b""
                        break
                    return ("tar has non-zero trailing bytes after "
                            "the final compression stream "
                            "(appended garbage is not part of the "
                            "verified member list)")
                out = decompressor.decompress(data, 1 << 20)
                data = decompressor.unused_data \
                    if decompressor.eof else b""
                problem = account(out)
                if problem:
                    return problem
                if not out and decompressor.needs_input \
                        and not data:
                    break
        while not decompressor.eof:
            out = decompressor.decompress(b"", 1 << 20)
            if not out:
                break
            problem = account(out)
            if problem:
                return problem
    except Exception as exc:
        return (f"tar compression stream is corrupt or "
                f"truncated after the last member: "
                f"{type(exc).__name__}: {exc}")
    if carry.strip(b"\0"):
        return ("tar has non-zero trailing bytes after the final "
                "compression stream (appended garbage is not part "
                "of the verified member list)")
    if not decompressor.eof:
        return ("tar compression stream is truncated (no "
                "end-of-stream marker)")
    if total_out - tar_end < 1024:
        return ("tar ends without its two zero EOF blocks "
                "(truncated archive)")
    return None


def _ancestor_collision(folded, is_dir, file_folded, prefix_folded):
    """True when noting this member would make extraction
    impossible: a file member that is also an ancestor directory
    of another member ("dist" file beside "dist/app.py", case/
    unicode twins included) -- one of the two cannot land, so
    contains proving both proves a package no extractor can
    produce. Updates the sets when there is no collision.
    Sets hold segment tuples, not joined strings: joining every
    prefix of a deep member name copied O(depth^2) characters
    (and retained them all in the prefix set)."""
    parts = tuple(folded.split("/"))
    prefixes = [parts[:i] for i in range(1, len(parts))]
    if any(prefix in file_folded for prefix in prefixes):
        return True
    if not is_dir and parts in prefix_folded:
        return True
    prefix_folded.update(prefixes)
    if not is_dir:
        file_folded.add(parts)
    return False


def _zip_eocd_in_tail(tail: bytes, start: int = 0) -> bool:
    """True when the tail carries a structurally plausible zip
    end-of-central-directory record: a prepended-stub zip renamed
    data.bin starts with stub bytes, not PK, yet every unzip
    finds the directory from the end record and emits its
    members -- checking only the first bytes passed it unscanned.
    The record must claim a central directory that fits before
    it (allowing the prepend shift), so a stray signature in
    plain data is not enough."""
    at = tail.rfind(b"PK\x05\x06", start)
    while at >= 0 and len(tail) - at >= 22:
        (_disk, _cd_disk, _entries_disk, entries_total,
         cd_size, cd_offset, comment_len) = struct.unpack(
            "<HHHHIIH", tail[at + 4:at + 22])
        if comment_len <= len(tail) - at - 22 \
                and (cd_size == 0xFFFFFFFF
                     or cd_offset == 0xFFFFFFFF
                     or cd_offset + cd_size <= at
                     # Tail-only view of an over-cap member: the
                     # directory offset is absolute and past the
                     # tail window, but its size still has to
                     # hold at least one 46-byte record per
                     # claimed entry.
                     or (entries_total not in (0, 0xFFFF)
                         and cd_size >= 46 * entries_total)):
            return True
        at = tail.rfind(b"PK\x05\x06", start, at)
    return False


def _tar_header_size(block: bytes):
    """Declared member size from a 512-byte tar header block, or
    None when the field does not parse (tarfile rejects those
    itself). Octal, or base-256 when the high bit is set."""
    field = block[124:136]
    if field[0] & 0x80:
        return int.from_bytes(
            bytes([field[0] & 0x7F]) + field[1:], "big")
    digits = field.split(b"\0")[0].strip()
    if not digits:
        return 0
    try:
        return int(digits, 8)
    except ValueError:
        return None


def _tar_header_block(block: bytes) -> bool:
    """True when a 512-byte block is a tar header by its own
    checksum (v7 headers carry no ustar magic): a v7 tar renamed
    data.bin was not recognised as a nested archive at all, so
    its members passed unscanned while extractors honour it."""
    if len(block) < 512 or not block[0:1].strip(b"\0"):
        return False
    field = block[148:156].split(b"\0")[0].strip()
    try:
        stored = int(field, 8) if field else None
    except ValueError:
        return False
    if stored is None:
        return False
    unsigned = sum(block[:148]) + 8 * 0x20 + sum(block[156:512])
    if stored != unsigned:
        # Old signed-char checksum variant, computed without a
        # per-byte Python walk (this runs on plain members too).
        rest = block[:148] + block[156:512]
        signed = unsigned - 256 * len(
            rest.translate(None, bytes(range(128))))
        if stored != signed:
            return False
    # Mode/size/mtime fields are octal (or base-256 with the
    # high bit set); anything else is a checksum coincidence.
    for start, end in ((100, 108), (124, 136), (136, 148)):
        raw = block[start:end]
        if raw[0] & 0x80:
            continue
        digits = raw.split(b"\0")[0].strip()
        if digits and any(byte not in b"01234567 "
                          for byte in digits):
            return False
    return block[156:157] in b"01234567xXLgKVDMSN"


def _nested_archive_kind(name: str, data: bytes):
    """('zip'|'tar'|'unsupported'|None, name_promises_archive)."""
    lower = name.lower()
    if lower.endswith((".7z", ".rar", ".cab", ".deb", ".rpm",
                       ".iso", ".cpio", ".msi", ".dmg",
                       ".tar.lz4", ".tar.br", ".tar.z",
                       ".tar.lzma", ".tar.lzo")) \
            or data.startswith(
                (b"7z\xbc\xaf'\x1c", b"Rar!\x1a\x07", b"MSCF",
                 b"!<arch>\n", b"\xed\xab\xee\xdb",
                 b"070701", b"070702", b"070707")) \
            or (len(data) > 32774
                and data[32768] in (0, 1, 2, 255)
                and data[32769:32774] == b"CD001") \
            or data[-512:-508] == b"koly":
        # A package/archive format only zip/tar verification
        # cannot see inside (cab/deb/ar/rpm/iso/cpio/dmg, like
        # 7z/rar): its members are unproven, not absent.
        return "unsupported", True
    if lower.endswith((".zip", ".jar", ".whl", ".epub", ".apk",
                       ".nupkg", ".vsix")):
        # The name promises a zip package; non-zip bytes under it
        # are a nested format lie, not a plain file.
        return "zip", True
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06",
                        b"PK\x07\x08")) \
            or _zip_eocd_in_tail(
                data, max(0, len(data) - (65557 + 22))):
        return "zip", False
    promised = lower.endswith(
        (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tbz",
         ".tar.xz", ".txz", ".tar.zst", ".tzst"))
    if promised or data[257:262] == b"ustar" or _archive_compression(
            data[:6]) or _tar_header_block(data[:512]):
        return "tar", promised
    return None, False


# A member basename that labels its own value with a filename
# separator ("api_key-<value>.txt", "token;<value>") or glued
# straight onto the label ("api_key<value>.txt", value long and
# digit-bearing so "tokenizer"/"secretary" stay ordinary): the
# scaffold secret gate already treats these as secret members,
# but evidence masking only knew "label=value" spellings, so
# the value sat readable in the receipt member list.
_ARCHIVE_LABELLED_NAME_RE = re.compile(
    r"(?i)^(?:api[-_]?key|access[-_]?key|private[-_]?key"
    r"|auth[-_]?token|bearer|secret|token|password|passwd"
    r"|credentials?)(?:[-_. ;#|]+"
    r"([A-Za-z0-9][A-Za-z0-9._~+/=-]{5,})"
    r"|(?=[A-Za-z0-9]*\d)([A-Za-z0-9]{14,})(?:\.[A-Za-z0-9]+)?)$")


def _archive_labelled_name_values(text):
    if not isinstance(text, str):
        return []
    match = _ARCHIVE_LABELLED_NAME_RE.match(
        text.rsplit("/", 1)[-1])
    if not match:
        return []
    value = match.group(1) or match.group(2)
    values = [value]
    stem, dot, ext = value.rpartition(".")
    if dot and stem and ext.isalpha() and len(ext) <= 5:
        values.append(stem)
    return values


def _check_archive_inner(check, base_dir, bundle_dir,
                         scrub_values=None,
                         member_names_sink=None):
    """Packaged-artifact proof: a zip/tar actually contains the
    claimed members, and nothing unsafe.

    {type: archive, path, format: zip|tar, contains: [glob, ...],
     not_contains: [glob, ...], min_members, max_members,
     max_total_bytes, sha256}
    Format is detected from the bytes, not the name; a known
    extension that lies about it FAILs. contains/not_contains are
    member-path globs (fnmatch, '*' crosses '/'; contains proves
    a file member, a bare directory pattern matches files under
    it, and a pattern ending in '/' claims the directory).
    Patterns normalize like member names ('./', '//' and '/.'
    segments and invisible format characters drop out), so a
    './*.env' forbidden gate cannot pass on spelling.
    min_members defaults to 1 file member: an empty archive is
    not a deliverable.

    Safety is not opt-in and nothing is ever extracted: traversal/
    absolute/backslash members, symlink/hardlink/device/fifo
    members, setuid/setgid modes and privilege-bearing pax
    capability/ACL/xattr headers, unknown hdrcharset
    spellings (extractors honouring the named charset decode
    a different member name than the judged one), and
    SCHILY.filemode/realsize
    spellings that disagree with the judged mode/size,
    duplicate member paths
    (case/unicode twins, Windows-rewritten spellings, and
    file-as-ancestor-directory collisions included), directory
    entries carrying payload (DOS directory attribute included),
    Windows reparse-point/device attribute members,
    root-shaped or directory-shaped regular members,
    multi-volume zips (per-member disk fields and zip64 end
    records included), encrypted zip members, unsupported zip
    compression methods (directory entries included), stored
    members whose compressed size disagrees with the contents,
    and member names carrying default-ignorable format
    characters (variation selectors, fillers, C1 controls,
    braille blank) or a trailing unicode-space segment
    (contents unverifiable / disguised spellings) all FAIL. Structure beyond the member list
    is accounted too: zip prepended stubs, trailing bytes,
    orphan local entries, local-header/descriptor/end-record
    lies, and extra fields that rename/retype a member
    (unicode-path, ASi mode, duplicate field ids) FAIL, as do
    tar appended archives/garbage (including the invalid header
    block tarfile eats as EOF), extra compression streams, and
    corrupt/truncated compression trailers (the stream is
    drained to its end). Nested zip/tar
    members are scanned in memory (bounded depth/size) under
    their outer path -- "inner.zip/.env" matches not_contains
    ["*.env"], an unsafe nested member FAILs like a top-level
    one, and a nested non-zip/tar archive (7z/rar/cab/deb/rpm/
    iso/cpio/dmg) or a corrupt/partial nested stream FAILs as
    unverifiable; renaming does not hide one (a prepended-stub
    zip is found by its end record, a v7 tar by its header
    checksum, and an over-cap compressed/iso/dmg member by its
    head/tail magic). contains/not_contains judge member paths
    only -- not member contents, zip/pax comments, member
    mtimes, or executable bits; max_age_seconds judges the
    archive file and sha256 pins the whole archive. Every regular
    member is streamed and counted (zip CRC checked by the
    reader), so a corrupt/truncated member FAILs instead of
    passing on its header; the 1GiB verification budget is
    cumulative across members (nested contents included), and
    past 100k members or that budget the check FAILs as
    unverifiable rather than passing on a prefix. The archive
    is deliberately NOT copied into the bundle -- it may be huge
    or carry exactly the secret not_contains caught; the member
    list, sizes, and sha256 are the receipt.
    """
    import tarfile
    import zipfile

    path = _resolve(check["path"], base_dir)
    kind = _path_kind(path)
    evidence = {"path": path, "exists": kind != "missing",
                "kind": kind}
    if kind in ("symlink", "broken symlink"):
        evidence["is_symlink"] = True
        evidence["resolved_path"] = os.path.realpath(path)
        evidence["target_kind"] = _path_kind(evidence["resolved_path"])
    if not os.path.isfile(path):
        if kind == "missing":
            return evidence, [f"archive file does not exist: {path}"]
        return evidence, [
            f"archive path is not a regular file ({kind}): {path}"]
    failures = []
    size = os.path.getsize(path)
    evidence["bytes"] = size
    pin = check.get("sha256")
    if size <= 256 * 1024 * 1024 or pin:
        digest, counted = _sha256_counted(path)
        evidence["bytes"] = counted
        evidence["sha256"] = digest
        if pin and digest.lower() != str(pin).lower():
            failures.append(
                f"archive sha256 is {digest}, want {pin}")
    else:
        evidence["sha256_skipped"] = (
            "archive over 256MB with no sha256 claimed")
    # Detect from bytes: a renamed text file must not pass as a
    # package, and a tar named .zip breaks extension-trusting
    # consumers even when its members are perfect. Detection
    # itself can raise on a truncated compressed tar (is_tarfile
    # reads the first member): that is a corrupt archive FAIL,
    # never a crashed check.
    try:
        if zipfile.is_zipfile(path):
            fmt = "zip"
        elif tarfile.is_tarfile(path):
            fmt = "tar"
        else:
            fmt = None
    except Exception as exc:
        return evidence, failures + [
            f"archive is corrupt or unreadable: "
            f"{type(exc).__name__}: {exc}"]
    if fmt is None:
        return evidence, failures + [
            f"not a zip or tar archive (corrupt, truncated, or "
            f"wrong/unsupported format -- only zip/tar verify): "
            f"{path}"]
    evidence["format"] = fmt
    with open(path, "rb") as fh:
        head = fh.read(6)
    compression = _archive_compression(head) if fmt == "tar" else None
    if compression:
        evidence["compression"] = compression
    if fmt == "zip" and head.startswith(b"PK\x07\x08"):
        failures.append(
            "archive starts with a split/multi-volume marker; "
            "the other volumes' members cannot be verified")
    claimed = check.get("format")
    if isinstance(claimed, str) and claimed.strip().lower() != fmt:
        failures.append(
            f"archive format is {fmt}, want {claimed.strip().lower()}")
    lower = path.lower()
    for extensions, ext_fmt, ext_comp, label in _ARCHIVE_EXT_FORMATS:
        if lower.endswith(extensions):
            if ext_fmt != fmt or (fmt == "tar"
                                  and ext_comp != compression):
                actual = fmt + (f" ({compression})"
                                if compression else "")
                failures.append(
                    f"archive format is {actual} but the file is "
                    f"named like a {label} ({path}); rename it to "
                    f"match its actual format")
            break

    members = []          # (normalized name, size, is_dir)
    root_entries = 0      # bare './' entries, counted to the cap
    nested_names = []     # "inner.zip/member" paths, pattern-matched
    nested_total_bytes = 0  # nested file bytes, budget-relevant
    nested_file_names = []
    nested_dir_names = []
    seen = {}
    file_folded = set()   # folded file paths, for ancestor checks
    prefix_folded = set()  # folded ancestor dirs of noted members
    unsafe = []
    total_bytes = 0
    contents_verified = True
    truncated = False
    verified_bytes = 0    # cumulative decompression budget spent
    budget_failure = False
    bound = check.get("max_total_bytes")
    read_cap = min(bound, _ARCHIVE_VERIFY_CAP) \
        if isinstance(bound, int) and not isinstance(bound, bool) \
        else _ARCHIVE_VERIFY_CAP
    # Shared tar-stream accounting (headers/padding/skipped
    # decompression across top-level and nested tars) and the
    # skipped-member budget: tarfile seeks over a skipped
    # member by decompressing it, so continuing past a huge
    # unsafe/over-bound member spent unbounded decompression
    # even though the verdict was already FAIL.
    tar_stream_counter = [0]
    tar_stream_cap = read_cap + 512 * 1024 * 1024
    skipped_bytes = 0
    skip_exceeded = False
    structure_facts = {}

    def note_skipped(member_size, compressed):
        nonlocal skipped_bytes, skip_exceeded
        if not compressed:
            return False
        skipped_bytes += member_size
        # Every skip path already carries a failure (unsafe,
        # corrupt, budget, or over-bound), so past a small
        # allowance there is no verdict left to buy with more
        # decompression; the receipt is marked truncated.
        if skipped_bytes > min(read_cap, 16 * 1024 * 1024):
            skip_exceeded = True
            evidence["members_listing_truncated"] = True
            return True
        return False

    def tar_padding_problem(archive, member, shown):
        """Non-zero bytes in a tar member's 512-block padding.

        Padding is defined as zeros; garbage there is hidden
        data between verified members, the same class as the
        appended garbage the trailing check rejects. Called
        right after the member verified, when the stream sits
        exactly at the stored data end. Sparse members store a
        different layout than member.size claims, so their
        padding is not judged here."""
        nonlocal contents_verified
        if getattr(member, "sparse", None):
            return
        pad = (-member.size) % 512
        if not pad:
            return
        try:
            data = archive.fileobj.read(pad)
        except Exception as exc:
            contents_verified = False
            failures.append(
                f"archive member {_short_repr(shown)} padding "
                f"cannot be read: {type(exc).__name__}: {exc}")
            return
        if len(data) != pad or data.strip(b"\0"):
            contents_verified = False
            failures.append(
                f"archive member {_short_repr(shown)} has "
                f"non-zero padding after its data (hidden bytes "
                f"between verified members)")

    def global_pax_problem(archive):
        bad = [key for key, value
               in (getattr(archive, "pax_headers", {})
                   or {}).items()
               if _pax_privilege_key(key, value)]
        if bad and not any(bad[0] in reason
                           for _name, reason in unsafe):
            return (f"privilege-bearing global pax header "
                    f"{_short_repr(bad[0])} (capability/ACL/xattr/"
                    f"filemode extraction would plant privilege "
                    f"or a different member type)")
        return None

    def pax_structure_problem(archive):
        guard = getattr(archive, "fileobj", None)
        charsets = getattr(guard, "bad_hdrcharset", [])
        if charsets:
            return (f"pax hdrcharset {_short_repr(charsets[0])} "
                    f"(extractors honouring it decode member "
                    f"names to a different spelling than judged)")
        return None

    def collect_scrub(text):
        # Labelled values from EVERY member name, not only the
        # first 100 the receipt lists: a labelled member past
        # the listing cap left its bare sibling readable in the
        # evidence. The wrapper scrubs with these after the run.
        if scrub_values is None or not isinstance(text, str):
            return
        if any(ch in text for ch in "=: @") or "Bearer" in text:
            for value in _labelled_values_in_text(text):
                if value not in scrub_values:
                    scrub_values.append(value)
        for value in _archive_labelled_name_values(text):
            if value not in scrub_values:
                scrub_values.append(value)

    def note(name, member_size, is_dir, unsafe_reason):
        nonlocal total_bytes, truncated
        collect_scrub(name)
        if member_names_sink is not None:
            member_names_sink.append(name)
        if len(members) + len(unsafe) + root_entries \
                >= _ARCHIVE_MEMBER_CAP:
            truncated = True
            return False
        if unsafe_reason:
            unsafe.append((name, unsafe_reason))
            return True
        folded = _archive_fold(name)
        if folded in seen:
            unsafe.append((name, "duplicate member path "
                                 "(exact, case, or unicode twin; "
                                 "extraction order/filesystem "
                                 "decides the file)"))
            return True
        if _ancestor_collision(folded, is_dir, file_folded,
                               prefix_folded):
            unsafe.append((name, "member path collides with a "
                                 "file member that is its ancestor "
                                 "directory (or vice versa); both "
                                 "cannot extract"))
            return True
        seen[folded] = True
        members.append((name, member_size, is_dir))
        if not is_dir:
            total_bytes += member_size
        return True

    def verify_stream(stream, name, declared, capture=False,
                      head_sink=None, tail_sink=None):
        """Count one member's real bytes; CRC/truncation errors and
        a size that disagrees with the header are failures. The
        budget is cumulative and bounds the reads themselves:
        two 600MB members must not each spend a fresh 1GiB, a
        member declaring 1KB but expanding to 900MB must stop
        at the declaration (not capture the bomb into RAM), and
        members after the budget is spent must not each read a
        fresh chunk before failing. Returns the bytes when
        capture was requested and the member verified."""
        nonlocal contents_verified, verified_bytes, budget_failure

        def budget_fail():
            nonlocal contents_verified, budget_failure
            contents_verified = False
            if not budget_failure:
                budget_failure = True
                failures.append(
                    f"archive contents exceed the "
                    f"{read_cap}-byte verification budget "
                    f"(claimed bound or 1GiB cap, nested "
                    f"contents included); contents past "
                    f"the budget cannot be proven")

        if declared > 0 and verified_bytes >= read_cap:
            budget_fail()
            return None
        counted = 0
        captured = bytearray() if capture else None
        try:
            while True:
                remaining = read_cap - verified_bytes - counted
                chunk = stream.read(
                    min(1 << 20, remaining + 1)
                    if remaining >= 0 else 1)
                if not chunk:
                    break
                if head_sink is not None and not head_sink:
                    # 32774 reaches an ISO9660 volume descriptor
                    # (type byte + CD001 at 32768) in the head of
                    # an over-cap member renamed past its format.
                    head_sink.append(chunk[:32774])
                if tail_sink is not None:
                    # Last bytes of an over-cap member: a zip
                    # end record (prepended-stub zip) and a dmg
                    # koly trailer live there, not in the head.
                    tail_sink[:] = [(
                        (tail_sink[0] if tail_sink else b"")
                        + chunk)[-(65557 + 22):]]
                before = counted
                counted += len(chunk)
                if counted > declared:
                    verified_bytes += counted
                    contents_verified = False
                    failures.append(
                        f"archive member {_short_repr(name)} holds "
                        f"more than the {declared} byte(s) its "
                        f"header declares (counted {counted} "
                        f"before stopping)")
                    return None
                if verified_bytes + counted > read_cap:
                    verified_bytes += counted
                    budget_fail()
                    return None
                if captured is not None:
                    captured += chunk[:declared - before]
        except Exception as exc:  # BadZipFile CRC, EOFError, lzma...
            verified_bytes += counted
            contents_verified = False
            failures.append(
                f"archive member {_short_repr(name)} is corrupt: "
                f"{type(exc).__name__}: {exc}")
            return None
        verified_bytes += counted
        if counted != declared:
            contents_verified = False
            failures.append(
                f"archive member {_short_repr(name)} holds "
                f"{counted} byte(s), header declares {declared}")
            return None
        decompressor = getattr(stream, "_decompressor", None)
        # zipfile's LZMA wrapper hides the real decompressor
        # (and its unused_data) one level down.
        inner_decomp = getattr(decompressor, "_decomp", None)
        if decompressor is not None and (
                not getattr(decompressor, "eof", True)
                or getattr(decompressor, "unused_data", b"")
                or getattr(decompressor, "unconsumed_tail", b"")
                or getattr(inner_decomp, "unused_data", b"")
                or getattr(stream, "_compress_left", 0)):
            # zipfile stops at the declared byte count and checks
            # the CRC of what it produced; it never asks whether
            # the compression stream itself ended. A deflate/
            # bzip2/lzma member truncated after its last output
            # byte (or carrying garbage after the stream end, or
            # an empty member with no stream at all) counted and
            # CRC'd clean while unzip -t rejects it: contents
            # were not verified, only a prefix was.
            contents_verified = False
            failures.append(
                f"archive member {_short_repr(name)} compression "
                f"stream is truncated or carries garbage after "
                f"its end (member data is not one complete "
                f"stream)")
            return None
        return bytes(captured) if captured is not None else True

    def scan_nested(name, data, depth):
        """Scan a nested archive member in memory: its members
        join pattern matching under the outer path and its unsafe
        members FAIL like top-level ones. Nothing is extracted;
        depth and held bytes are bounded, and an archive too
        deep/large/foreign to scan FAILs as unverifiable."""
        nonlocal contents_verified
        if skip_exceeded:
            return  # already FAIL; do not spend more decompression
        kind, promised = _nested_archive_kind(name, data)
        if kind is None:
            return
        if kind == "unsupported":
            contents_verified = False
            unsafe.append((name, "nested 7z/rar-style non-zip/tar "
                                 "archive (cab/deb/rpm/iso/cpio/"
                                 "dmg contents cannot be "
                                 "verified; only zip/tar verify)"))
            return
        if depth > _ARCHIVE_NESTED_DEPTH:
            contents_verified = False
            unsafe.append((name, "nested archive deeper than "
                                 f"{_ARCHIVE_NESTED_DEPTH} levels "
                                 "(contents cannot be verified)"))
            return
        inner_compression = _archive_compression(data[:6]) \
            if kind == "tar" else None
        # The nested name's format promise binds like the outer
        # file's: a gzip tar named inner.tar.bz2 (or tar bytes
        # named inner.zip) is a format lie inside the package.
        lower_name = name.lower()
        single_file_name = False
        for extensions, ext_fmt, ext_comp, label in \
                _ARCHIVE_EXT_FORMATS:
            if lower_name.endswith(extensions):
                if ext_fmt == "single-file" and kind == "tar":
                    # A .gz log file is a single-file stream,
                    # not a tar lie; only if it actually parses
                    # as a tar (checked after the scan) does the
                    # name lie. Failing upfront would fake-FAIL
                    # every compressed log inside a package.
                    single_file_name = True
                    break
                if ext_fmt != kind or (kind == "tar"
                                       and ext_comp
                                       != inner_compression):
                    contents_verified = False
                    unsafe.append(
                        (name, f"nested archive format is {kind}"
                               + (f" ({inner_compression})"
                                  if inner_compression else "")
                               + f" but the member is named like "
                                 f"a {label}"))
                    return
                break
        inner_seen = set()
        inner_file_folded = set()
        inner_prefix_folded = set()
        inner_files = 0
        inner_members_seen = 0
        inner_root_entries = 0
        inner_capped = False
        inner_completed = True

        def note_inner(raw, member_size, is_dir, reason):
            nonlocal inner_files, contents_verified, inner_capped
            nonlocal inner_members_seen, inner_root_entries
            nonlocal nested_total_bytes
            inner_members_seen += 1
            collect_scrub(raw)
            if len(nested_names) + len(unsafe) \
                    + inner_root_entries >= _ARCHIVE_MEMBER_CAP:
                if not inner_capped:
                    inner_capped = True
                    contents_verified = False
                    unsafe.append(
                        (name, f"nested archive has over "
                               f"{_ARCHIVE_MEMBER_CAP} members; "
                               f"members past the cap cannot "
                               f"be proven"))
                return None
            inner_name, name_reason = _archive_member_name(raw)
            reason = reason or name_reason
            if not inner_name and reason is None and not is_dir:
                reason = ("member name resolves to the extraction "
                          "root (no file path)")
            shown = f"{name}/{inner_name or raw}"
            if member_names_sink is not None:
                member_names_sink.append(shown)
            if not inner_name and is_dir and reason is None:
                # Bare root entries are members too: 100k './'
                # entries bypassed the cap (and the listing)
                # entirely, top-level and nested alike.
                inner_root_entries += 1
                if len(nested_names) + len(unsafe) \
                        + inner_root_entries \
                        > _ARCHIVE_MEMBER_CAP \
                        and not inner_capped:
                    inner_capped = True
                    contents_verified = False
                    unsafe.append(
                        (name, f"nested archive has over "
                               f"{_ARCHIVE_MEMBER_CAP} members; "
                               f"members past the cap cannot "
                               f"be proven"))
                return None
            if reason:
                contents_verified = False
                unsafe.append((shown, reason))
                return None
            folded_inner = _archive_fold(inner_name)
            if folded_inner in inner_seen:
                contents_verified = False
                unsafe.append((shown, "duplicate member path "
                                      "(exact, case, or unicode "
                                      "twin)"))
                return None
            if _ancestor_collision(folded_inner, is_dir,
                                   inner_file_folded,
                                   inner_prefix_folded):
                contents_verified = False
                unsafe.append((shown, "member path collides with "
                                      "a file member that is its "
                                      "ancestor directory (or vice "
                                      "versa); both cannot extract"))
                return None
            inner_seen.add(folded_inner)
            nested_names.append(shown)
            if is_dir:
                nested_dir_names.append(shown)
            else:
                nested_file_names.append(shown)
                inner_files += 1
                nested_total_bytes += member_size
            return shown

        try:
            if kind == "zip":
                if data.startswith(b"PK\x07\x08") or \
                        _zip_multidisk(data[-(65557 + 22):]):
                    contents_verified = False
                    unsafe.append((name, "nested multi-volume zip "
                                         "(other volumes cannot "
                                         "be verified)"))
                    return
                fh = io.BytesIO(data)
                with zipfile.ZipFile(fh) as inner:
                    problems, _facts = _zip_structure_problems(
                        fh, inner, len(data))
                    for problem in problems:
                        contents_verified = False
                        unsafe.append(
                            (name, f"nested zip structure: "
                                   f"{problem}"))
                    for info in inner.infolist():
                        raw = info.filename
                        is_dir = _zip_is_dir(info, raw)
                        reason = _zip_member_reason(
                            info, raw, is_dir, None)
                        shown = note_inner(raw, info.file_size,
                                           is_dir, reason)
                        if inner_capped:
                            break
                        if shown is None or is_dir:
                            continue
                        head_sink = []
                        tail_sink = [] if info.file_size \
                            > _ARCHIVE_NESTED_CAP else None
                        with inner.open(info) as stream:
                            blob = verify_stream(
                                stream, shown, info.file_size,
                                capture=info.file_size
                                <= _ARCHIVE_NESTED_CAP,
                                head_sink=head_sink,
                                tail_sink=tail_sink)
                        if isinstance(blob, bytes):
                            scan_nested(shown, blob, depth + 1)
                        elif info.file_size > _ARCHIVE_NESTED_CAP:
                            _nested_too_big(
                                shown,
                                head_sink[0] if head_sink else b"",
                                tail_sink[0]
                                if tail_sink else b"")
            else:
                compressed = inner_compression is not None
                completed = True
                with _open_tar_stream(
                        io.BytesIO(data), inner_compression,
                        tar_stream_counter,
                        tar_stream_cap) as inner:
                    for member in inner:
                        is_dir = member.isdir()
                        reason = _tar_member_reason(member, is_dir,
                                                    None)
                        shown = note_inner(member.name, member.size,
                                           is_dir, reason)
                        if inner_capped:
                            completed = False
                            inner_completed = False
                            break
                        if shown is None or is_dir:
                            if note_skipped(member.size,
                                            compressed):
                                completed = False
                                inner_completed = False
                                break
                            continue
                        stream = inner.extractfile(member)
                        if stream is None:
                            contents_verified = False
                            failures.append(
                                f"archive member "
                                f"{_short_repr(shown)} cannot "
                                f"be read")
                            if note_skipped(member.size,
                                            compressed):
                                completed = False
                                inner_completed = False
                                break
                            continue
                        head_sink = []
                        tail_sink = [] if member.size \
                            > _ARCHIVE_NESTED_CAP else None
                        with stream:
                            blob = verify_stream(
                                stream, shown, member.size,
                                capture=member.size
                                <= _ARCHIVE_NESTED_CAP,
                                head_sink=head_sink,
                                tail_sink=tail_sink)
                        if blob is not None:
                            tar_padding_problem(inner, member, shown)
                        if isinstance(blob, bytes):
                            scan_nested(shown, blob, depth + 1)
                        elif member.size > _ARCHIVE_NESTED_CAP:
                            _nested_too_big(
                                shown,
                                head_sink[0] if head_sink else b"",
                                tail_sink[0]
                                if tail_sink else b"")
                        if compressed and (budget_failure
                                           or skip_exceeded):
                            # Seeking to the next header would
                            # decompress the rest of this member.
                            evidence["members_listing_truncated"] \
                                = True
                            completed = False
                            inner_completed = False
                            break
                        if blob is None and note_skipped(
                                member.size, compressed):
                            completed = False
                            inner_completed = False
                            break
                    if completed:
                        problem = global_pax_problem(inner)
                        if problem:
                            contents_verified = False
                            unsafe.append((name, problem))
                        problem = pax_structure_problem(inner)
                        if problem:
                            contents_verified = False
                            unsafe.append((name, problem))
                        problem = _tar_trailing_problem(
                            inner, data, inner_compression)
                        if problem:
                            contents_verified = False
                            failures.append(
                                f"nested archive "
                                f"{_short_repr(name)}: {problem}")
        except Exception as exc:
            # A valid gzip/bzip2/xz stream whose first block is
            # not a tar header is a single-file member (a .gz
            # log), not a broken nested archive. Everything else
            # is a broken archive the scan started or promised:
            # members already noted before the break (a partial
            # tar renamed data.bin hid whatever followed the
            # corruption), ustar magic in the bytes, a corrupt/
            # truncated/unavailable compression stream (a broken
            # .gz log, a zstd stream this Python cannot read),
            # and the tar guard's budget/header-bomb refusals
            # (OSError) all fail instead of passing unscanned.
            import lzma
            stream_broken = isinstance(
                exc, (OSError, EOFError, zlib.error,
                      lzma.LZMAError))
            if promised or kind == "zip" or inner_members_seen \
                    or data[257:262] == b"ustar" \
                    or _tar_header_block(data[:512]) \
                    or stream_broken:
                contents_verified = False
                failures.append(
                    f"nested archive {_short_repr(name)} is "
                    f"corrupt or unreadable: "
                    f"{type(exc).__name__}: {exc}")
            return
        if single_file_name and inner_files:
            contents_verified = False
            unsafe.append(
                (name, "nested archive is a tar but the member "
                       "is named like single-file compression, "
                       "not an archive"))
        if inner_files == 0 and inner_completed \
                and not inner_capped:
            contents_verified = False
            unsafe.append((name, "nested archive has no file "
                                 "members (empty package inside "
                                 "the package)"))

    def _nested_too_big(shown, head=b"", tail=b""):
        # Only a failure when the member actually is an archive
        # we therefore cannot scan; a big plain file already
        # verified by streaming. The name is not the only tell:
        # a renamed big zip/tar (magic in the captured head)
        # hid its members exactly like a named one, and the
        # extension list must cover every promised spelling
        # (.tbz/.tar.zst slipped an earlier hand-written list).
        # Compression magic counts too: a big gzip/bzip2/xz/zstd
        # stream renamed data.bin may be a tar this scan cannot
        # capture to judge (a named .gz already fails the same
        # way), an ISO descriptor sits 32KiB into the head, and
        # a prepended-stub zip / dmg trailer is only visible in
        # the tail.
        nonlocal contents_verified
        lower_name = shown.lower()
        named = any(lower_name.endswith(extensions)
                    for extensions, _fmt, _comp, _label
                    in _ARCHIVE_EXT_FORMATS)
        magic = head.startswith(
            (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08",
             b"7z\xbc\xaf'\x1c", b"Rar!\x1a\x07", b"MSCF",
             b"!<arch>\n", b"\xed\xab\xee\xdb",
             b"070701", b"070702", b"070707")) \
            or head[257:262] == b"ustar" \
            or _archive_compression(head[:6]) is not None \
            or _tar_header_block(head[:512]) \
            or (len(head) >= 32774
                and head[32768] in (0, 1, 2, 255)
                and head[32769:32774] == b"CD001") \
            or tail[-512:-508] == b"koly" \
            or _zip_eocd_in_tail(tail)
        if named or magic:
            contents_verified = False
            unsafe.append((shown, "nested archive over the "
                                  f"{_ARCHIVE_NESTED_CAP // 1048576}"
                                  "MB in-memory scan cap (contents "
                                  "cannot be verified)"))

    try:
        if fmt == "zip":
            with open(path, "rb") as fh:
                fh.seek(max(0, size - (65557 + 22)))
                if _zip_multidisk(fh.read()):
                    failures.append(
                        "archive is one disk of a multi-volume "
                        "zip; the other volumes' members cannot "
                        "be verified")
                    contents_verified = False
                fh.seek(0)
                with zipfile.ZipFile(fh) as archive:
                    problems, structure_facts = \
                        _zip_structure_problems(fh, archive, size)
                    for problem in problems:
                        contents_verified = False
                        failures.append(
                            f"archive structure: {problem}")
                    if problems:
                        evidence["structure_problems"] = \
                            problems[:5]
                    for info in archive.infolist():
                        raw = info.filename
                        name, reason = _archive_member_name(raw)
                        is_dir = _zip_is_dir(info, raw)
                        reason = _zip_member_reason(info, raw, is_dir,
                                                    reason)
                        if not name and reason is None and not is_dir:
                            reason = ("member name resolves to the "
                                      "extraction root (no file "
                                      "path)")
                        if not name and is_dir and reason is None:
                            # Bare root entries count to the cap:
                            # 100k './' entries were not members
                            # to any bound and passed unlisted.
                            root_entries += 1
                            if len(members) + len(unsafe) \
                                    + root_entries \
                                    > _ARCHIVE_MEMBER_CAP:
                                truncated = True
                                break
                            continue
                        if not note(name or raw, info.file_size,
                                    is_dir, reason):
                            break
                        if reason or is_dir:
                            if reason:
                                contents_verified = False
                            continue
                        if total_bytes > read_cap:
                            contents_verified = False
                            continue
                        head_sink = []
                        tail_sink = [] if info.file_size \
                            > _ARCHIVE_NESTED_CAP else None
                        with archive.open(info) as stream:
                            blob = verify_stream(
                                stream, name, info.file_size,
                                capture=info.file_size
                                <= _ARCHIVE_NESTED_CAP,
                                head_sink=head_sink,
                                tail_sink=tail_sink)
                        if isinstance(blob, bytes):
                            scan_nested(name, blob, 1)
                        elif info.file_size > _ARCHIVE_NESTED_CAP:
                            _nested_too_big(
                                name,
                                head_sink[0] if head_sink else b"",
                                tail_sink[0]
                                if tail_sink else b"")
        else:
            compressed = compression is not None
            completed = True
            with open(path, "rb") as raw_fh, _open_tar_stream(
                    raw_fh, compression, tar_stream_counter,
                    tar_stream_cap) as archive:
                for member in archive:
                    raw = member.name
                    name, reason = _archive_member_name(raw)
                    is_dir = member.isdir()
                    reason = _tar_member_reason(member, is_dir,
                                                reason)
                    if not name and reason is None and not is_dir:
                        reason = ("member name resolves to the "
                                  "extraction root (no file path)")
                    if not name and is_dir and reason is None:
                        root_entries += 1
                        if len(members) + len(unsafe) \
                                + root_entries \
                                > _ARCHIVE_MEMBER_CAP:
                            truncated = True
                            completed = False
                            break
                        if note_skipped(member.size, compressed):
                            completed = False
                            break
                        continue
                    if not note(name or raw, member.size,
                                is_dir, reason):
                        completed = False
                        break
                    if reason or is_dir:
                        if reason:
                            contents_verified = False
                        if note_skipped(member.size, compressed):
                            completed = False
                            break
                        continue
                    if total_bytes > read_cap:
                        contents_verified = False
                        if note_skipped(member.size, compressed):
                            completed = False
                            break
                        continue
                    stream = archive.extractfile(member)
                    if stream is None:
                        contents_verified = False
                        failures.append(
                            f"archive member {_short_repr(name)} "
                            f"cannot be read")
                        if note_skipped(member.size, compressed):
                            completed = False
                            break
                        continue
                    head_sink = []
                    tail_sink = [] if member.size \
                        > _ARCHIVE_NESTED_CAP else None
                    with stream:
                        blob = verify_stream(
                            stream, name, member.size,
                            capture=member.size
                            <= _ARCHIVE_NESTED_CAP,
                            head_sink=head_sink,
                                tail_sink=tail_sink)
                    if blob is not None:
                        tar_padding_problem(archive, member, name)
                    if isinstance(blob, bytes):
                        scan_nested(name, blob, 1)
                    elif member.size > _ARCHIVE_NESTED_CAP:
                        _nested_too_big(
                            name,
                            head_sink[0] if head_sink else b"",
                                tail_sink[0]
                                if tail_sink else b"")
                    if compressed and (budget_failure
                                       or skip_exceeded):
                        evidence["members_listing_truncated"] = True
                        completed = False
                        break
                    if blob is None and note_skipped(
                            member.size, compressed):
                        completed = False
                        break
                if completed:
                    problem = global_pax_problem(archive)
                    if problem:
                        contents_verified = False
                        unsafe.append(("(global pax header)", problem))
                    problem = pax_structure_problem(archive)
                    if problem:
                        contents_verified = False
                        unsafe.append(("(pax header)", problem))
                    if compression in ("bzip2", "xz"):
                        with open(path, "rb") as trailing_fh:
                            problem = _tar_trailing_problem(
                                archive, trailing_fh, compression)
                    else:
                        problem = _tar_trailing_problem(
                            archive, None, compression)
                    if problem:
                        contents_verified = False
                        failures.append(problem)
    except Exception as exc:
        # A header that parses for is_zipfile/is_tarfile but breaks
        # mid-listing is a corrupt archive, not a crashed check.
        return evidence, failures + [
            f"archive is corrupt or unreadable: "
            f"{type(exc).__name__}: {exc}"]

    files = [m for m in members if not m[2]]
    evidence.update({
        "member_count": len(files),
        "directory_count": len(members) - len(files),
        "total_bytes": total_bytes,
        "contents_verified": contents_verified and not truncated,
        "members": [{"name": _evidence_column_name(name),
                     "bytes": member_size}
                    for name, member_size, _ in members[:100]],
    })
    if len(members) > 100:
        evidence["members_truncated"] = len(members) - 100
    evidence.update(structure_facts)
    if nested_names:
        evidence["nested_member_count"] = len(nested_names)
        evidence["nested_file_count"] = len(nested_file_names)
        evidence["nested_total_bytes"] = nested_total_bytes
        evidence["nested_members"] = [
            _evidence_column_name(n) for n in nested_names[:100]]
        if len(nested_names) > 100:
            evidence["nested_members_truncated"] = \
                len(nested_names) - 100
    if unsafe:
        evidence["unsafe_members"] = [
            {"name": _evidence_column_name(name), "reason": reason}
            for name, reason in unsafe[:20]]
        for name, reason in unsafe[:20]:
            failures.append(
                f"unsafe archive member {_short_repr(name)}: {reason}")
        if len(unsafe) > 20:
            failures.append(
                f"... and {len(unsafe) - 20} more unsafe member(s)")
    if truncated:
        failures.append(
            f"archive has over {_ARCHIVE_MEMBER_CAP} members; "
            f"members past the cap cannot be proven")
        return evidence, failures
    if evidence.get("members_listing_truncated"):
        # The listing stopped early (already FAIL: unsafe /
        # corrupt / budget / over-bound); min/max/contains
        # conclusions from a partial list would assert things
        # the scan did not prove.
        if total_bytes > _ARCHIVE_VERIFY_CAP:
            failures.append(
                f"archive holds {total_bytes} uncompressed "
                f"byte(s), over the "
                f"{_ARCHIVE_VERIFY_CAP // (1024 * 1024)}MB "
                f"verification cap; contents past the cap "
                f"cannot be proven")
        elif isinstance(bound, int) \
                and not isinstance(bound, bool) \
                and total_bytes > bound:
            failures.append(
                f"archive holds {total_bytes} uncompressed "
                f"byte(s), want max_total_bytes {bound}")
        failures.append(
            "archive member listing truncated to bound "
            "decompression; members past the stop point "
            "cannot be proven")
        return evidence, failures
    min_members = check.get("min_members", 1)
    if isinstance(min_members, int) \
            and not isinstance(min_members, bool) \
            and len(files) < min_members:
        failures.append(
            f"archive has {len(files)} file member(s), "
            f"want min_members {min_members}")
    max_members = check.get("max_members")
    if isinstance(max_members, int) \
            and not isinstance(max_members, bool) \
            and len(files) > max_members:
        failures.append(
            f"archive has {len(files)} file member(s), "
            f"want max_members {max_members}")
    if total_bytes > _ARCHIVE_VERIFY_CAP:
        failures.append(
            f"archive holds {total_bytes} uncompressed byte(s), "
            f"over the {_ARCHIVE_VERIFY_CAP // (1024 * 1024)}MB "
            f"verification cap; contents past the cap cannot be "
            f"proven")
    elif isinstance(bound, int) and not isinstance(bound, bool) \
            and total_bytes > bound:
        failures.append(
            f"archive holds {total_bytes} uncompressed byte(s), "
            f"want max_total_bytes {bound}")

    # Nested members match under their outer path, so a secret
    # zipped inside the package is still a forbidden member.
    names = [name for name, _, _ in members] + nested_names
    file_names = [name for name, _, is_dir in members
                  if not is_dir] + nested_file_names
    dir_names = [name for name, _, is_dir in members
                 if is_dir] + nested_dir_names

    # Evidence-of-evidence recursion (other-agent solar zip):
    # a release archive packed after `--bundle evidence/` swept
    # the prior bundle (and .git) inside, so the delivered zip
    # held evidence/evidence/... duplicates under a PASS.
    # Safety is not opt-in here either: .git members, nested
    # evidence/evidence paths, .showproof state, and a prior
    # showproof bundle (evidence/index.html + receipt.json in
    # one directory) FAIL however the claim spells not_contains.
    # A plain docs/evidence-notes.md is not a bundle and passes.
    # Fold once here; matches() below reuses folded_names for
    # its forbidden patterns instead of refolding every member.
    folded_names = [_archive_fold(name) for name in names]
    folded_by_name = dict(zip(names, folded_names))
    folded_files = [folded_by_name[name] for name in file_names]
    bundle_dirs = set()
    for folded in folded_files:
        parent, _, leaf = folded.rpartition("/")
        if leaf == "index.html" and (
                parent == "evidence"
                or parent.endswith("/evidence")):
            bundle_dirs.add(parent)
    recursion_hits = []
    for name, folded in zip(file_names, folded_files):
        segments = folded.split("/")
        parent = folded.rpartition("/")[0]
        if ".git" in segments or ".showproof" in segments:
            recursion_hits.append(name)
        elif any(a == b == "evidence" for a, b in
                 zip(segments, segments[1:])):
            recursion_hits.append(name)
        elif parent in bundle_dirs and folded.rpartition("/")[2] \
                in ("index.html", "receipt.json", "receipt.md"):
            recursion_hits.append(name)
    if recursion_hits:
        failures.append(
            "archive contains evidence bundle/.git member(s) "
            f"{_short_repr(recursion_hits[:5])}: release archives "
            "exclude evidence/.git and pack before the bundle "
            "(bundle last, no evidence-of-evidence)")

    # Folded member names compute once, not twice per name per
    # forbidden pattern (2000 members x 3 patterns was 16003
    # _archive_fold calls -- NFC+NFKC+casefold each -- for 2003
    # distinct strings), and each glob compiles once instead of
    # fnmatchcase's per-name translate-cache walk. Contains only
    # needs existence and forbidden only its first five hits
    # (all the failure message shows), so both stop early.
    # folded_names already computed by the recursion guard above.

    def matches(pattern, forbidden=False):
        nonlocal folded_names
        # Patterns normalize like member names: './' and empty
        # segments drop out of member paths, so './*.env',
        # 'a//*.env' and '*.env/.' named no member at all and
        # the forbidden gate passed on spelling (contains
        # './a.txt' false-failed the same way). Invisible
        # format characters in a pattern (a variation selector
        # claim validation allows) drop out too -- member
        # names carrying them are unsafe, so they can only
        # ever deaden a gate. A segment ending in a dot/space
        # is a Windows-rewritten spelling no safe member
        # carries, so 'a.txt ' / 'a.txt.' / '*.env ' name the
        # stripped member: the forbidden gate judged that
        # variant, but contains false-failed on it.
        pat = "/".join(
            segment for segment in (
                seg.rstrip(". \t\u00a0\u1680\u2000\u2001\u2002"
                           "\u2003\u2004\u2005\u2006\u2007\u2008"
                           "\u2009\u200a\u202f\u205f\u3000")
                for seg in _INVISIBLE_RE.sub(
                    "", str(pattern)).split("/"))
            if segment not in ("", "."))
        if not pat:
            return []
        if not forbidden:
            # Positive contains proves a file member at the
            # literal path (or files under a bare directory
            # pattern): an empty directory entry named
            # "README.md/" or "x.whl/" is not the claimed file.
            # A pattern ending in "/" claims the directory
            # itself, explicit or implied by files under it.
            # Positive matching is exact except Unicode
            # composition: a composed claim pattern must match
            # a decomposed member name (macOS zips carry NFD),
            # as data columns and text contains already do.
            # Case/lookalike folding stays forbidden-only.
            plain, under, run = _archive_glob_matcher(_nfc(pat))
            if str(pattern).endswith("/"):
                found = any(
                    (not run or run in _nfc(name))
                    and plain(_nfc(name))
                    for name in dir_names) or any(
                    (not run or run in _nfc(name))
                    and under(_nfc(name))
                    for name in file_names)
            else:
                found = any(
                    (not run or run in _nfc(name))
                    and (plain(_nfc(name)) or under(_nfc(name)))
                    for name in file_names)
            return [True] if found else []
        # Forbidden matching folds case and lookalikes like every
        # other not_contains: ".ENV" and a Cyrillic-e ".env" read
        # as the forbidden member to a reviewer and must not slip
        # the gate on spelling.
        if folded_names is None:
            folded_names = [_archive_fold(name) for name in names]
        # A trailing dot/space segment is a Windows-rewritten
        # spelling no safe member carries, so '*.env ' and
        # '*.env.' are dead gates exactly like './*.env': judge
        # the stripped spelling too (union, never instead --
        # a member really named with a leading space still
        # matches the raw pattern).
        variants = {pat}
        stripped = "/".join(
            segment.strip().rstrip(".")
            for segment in pat.split("/"))
        stripped = "/".join(
            segment for segment in stripped.split("/")
            if segment not in ("", "."))
        if stripped:
            variants.add(stripped)
        matchers = []
        for variant in variants:
            folded_pat = _archive_fold(variant)
            matchers.append(_archive_glob_matcher(folded_pat))
        hits = []
        for name, folded in zip(names, folded_names):
            if any((not run or run in folded)
                   and (plain(folded) or under(folded))
                   for plain, under, run in matchers):
                hits.append(name)
                if len(hits) >= 5:
                    break
        return hits

    for pattern in _as_list(check.get("contains")):
        if not matches(pattern):
            failures.append(
                f"archive has no member matching "
                f"{_short_repr(pattern)}; members: "
                f"{_short_repr(names[:20])}")
    for pattern in _as_list(check.get("not_contains")):
        hits = matches(pattern, forbidden=True)
        if hits:
            failures.append(
                f"archive contains forbidden member matching "
                f"{_short_repr(pattern)}: {_short_repr(hits[:5])}")
    return evidence, failures



def _check_archive(check, base_dir, bundle_dir,
                   member_names_sink=None):
    secrets = []
    evidence, failures = _check_archive_inner(
        check, base_dir, bundle_dir, scrub_values=secrets,
        member_names_sink=member_names_sink)
    # A member named "api_key=<secret>.txt" labels the value; a
    # sibling member named "<secret>.txt" (or a failure quoting
    # it) is the same secret bare. Labelled values are collected
    # from every member name during the scan (past the receipt
    # listing cap too) and from the shown names/failures/path
    # here, then every other occurrence is scrubbed. Bare
    # secret-SHAPED names are masked by shape below; unlabelled
    # ordinary identifiers stay (documented residual). The
    # evidence path itself is not rewritten: the identity
    # re-verify reads it, and receipt emitters mask it.
    names = [text for text in (evidence.get("path"),
                               evidence.get("resolved_path"))
             if isinstance(text, str)]
    for member in evidence.get("members") or []:
        if isinstance(member, dict) and isinstance(
                member.get("name"), str):
            names.append(member["name"])
    # Nested/unsafe/structure names carry the same labelled
    # values and the same bare siblings; scrubbing only the
    # top-level member list left the secret readable in
    # nested_members and unsafe_members.
    for member in evidence.get("unsafe_members") or []:
        if isinstance(member, dict) and isinstance(
                member.get("name"), str):
            names.append(member["name"])
    for field in ("nested_members", "structure_problems"):
        names.extend(text for text in evidence.get(field) or []
                     if isinstance(text, str))
    for text in names + list(failures):
        if any(ch in text for ch in "=: @") or "Bearer" in text:
            for value in _labelled_values_in_text(text):
                if value not in secrets:
                    secrets.append(value)
        for value in _archive_labelled_name_values(text):
            if value not in secrets:
                secrets.append(value)
    if secrets:
        from .strength import make_secret_scrubber
        labelled_scrub = make_secret_scrubber(secrets)
    else:
        labelled_scrub = None

    def scrub(text):
        if labelled_scrub is not None:
            text = labelled_scrub(text)
        return _mask_secret_shaped_text(text)
    evidence = dict(evidence)
    if isinstance(evidence.get("members"), list):
        evidence["members"] = [
            {**member, "name": scrub(member["name"])}
            if isinstance(member, dict)
            and isinstance(member.get("name"), str) else member
            for member in evidence["members"]]
    if isinstance(evidence.get("unsafe_members"), list):
        evidence["unsafe_members"] = [
            {**member, "name": scrub(member["name"]),
             "reason": scrub(member["reason"])}
            if isinstance(member, dict)
            and isinstance(member.get("name"), str)
            and isinstance(member.get("reason"), str) else member
            for member in evidence["unsafe_members"]]
    for field in ("nested_members", "structure_problems"):
        if isinstance(evidence.get(field), list):
            evidence[field] = [
                scrub(text) if isinstance(text, str) else text
                for text in evidence[field]]
    return evidence, [scrub(f) for f in failures]
