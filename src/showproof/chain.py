"""Tamper-evident hash chain over the verdict history.

Every entry appended to `.showproof/history.jsonl` is sealed with

    prev_hash   entry_hash of the previous entry (genesis for the first)
    entry_hash  SHA-256 over a domain separator, prev_hash, and the
                canonical JSON of the entry itself
    chain_v     chain format version (1)
    sig         optional HMAC-SHA256 of entry_hash, present only when
                SHOWPROOF_CHAIN_KEY is set in the environment

so editing, deleting, inserting, or reordering a recorded verdict
breaks every link after it, and `showproof log --verify-chain` says
where. This is the receipt for the receipts: a PASS line an agent
quietly rewrote from FAIL no longer verifies.

Honest limits (see docs/chain.md): a hash chain is tamper-*evident*,
not tamper-proof. Whoever can rewrite the whole file can recompute
the whole chain, and deleting the newest entries (tail truncation)
leaves a shorter chain that still verifies. Two anchors close those
holes: set SHOWPROOF_CHAIN_KEY (kept outside the repo) so entries
carry an HMAC a file-rewriter cannot forge, and/or record the head
hash somewhere the rewriter cannot reach (commit it, print it in CI)
and compare later. Verification therefore reports `head_hash`.

Entries written before the chain existed (no prev_hash/entry_hash)
are a legacy prefix: allowed only before the first chained entry,
counted in the report, and the first chained entry anchors to a
hash of the last legacy entry, so that entry at least cannot be
edited afterwards without detection. Earlier legacy entries are
unprotected -- that is reported, not hidden. A file with no chained
entries at all never verifies OK: a gate with nothing to check must
not pass vacuously.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re

CHAIN_VERSION = 1
GENESIS_HASH = "0" * 64
CHAIN_KEY_ENV = "SHOWPROOF_CHAIN_KEY"
_CHAIN_FIELDS = ("prev_hash", "entry_hash", "sig")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
# Same per-line cap as history.py: a real entry is a few hundred
# bytes per check; a line past this is corrupt, not an entry.
MAX_CHAIN_LINE_BYTES = 16 * 1024 * 1024
# Same nesting cap as history.py (MAX_HISTORY_DEPTH): verification
# and plain `log` must agree on what an entry is. A sealed entry
# nested past the cap verified VALID here while read_history
# skipped it as corrupt -- and the next honest append chained onto
# the entry before it, forking the chain it was extending.
MAX_CHAIN_DEPTH = 100


def chain_key_from_env(env=None):
    """Signing key from SHOWPROOF_CHAIN_KEY, or None.

    Environment only, never a CLI flag (argv is visible in `ps`) and
    never written to disk by showproof. An empty value means unset:
    signing silently off is bad, but so is signing with "" -- the
    verify side applies the same rule, so both agree."""
    value = (os.environ if env is None else env).get(CHAIN_KEY_ENV, "")
    return value or None


def _key_bytes(key):
    if key is None:
        return None
    if isinstance(key, str):
        # An env value with non-UTF-8 bytes arrives surrogateescaped
        # (os.environ); encoding plain UTF-8 raised UnicodeEncodeError
        # out of verify/compare as a traceback. surrogateescape
        # recovers the exact bytes the operator set, so signing and
        # verifying agree; a genuinely unencodable str (a lone high
        # surrogate) is a clean ValueError, never a codec crash.
        try:
            return key.encode("utf-8", "surrogateescape") or None
        except UnicodeEncodeError:
            raise ValueError(
                "chain key is not encodable text") from None
    if isinstance(key, (bytes, bytearray)):
        return bytes(key) or None
    raise TypeError(f"chain key must be str, bytes, or None, "
                    f"got {type(key).__name__}")


def _validate_json_value(root) -> None:
    """Reject anything strict JSON cannot reproduce from the file.

    default=str used to seal sets/bytes/objects by hashing their
    repr -- a hash no reader could ever recompute from the written
    line, and for objects not even twice in one process. Int dict
    keys crashed sort_keys with a bare comparison TypeError.
    Nesting past MAX_CHAIN_DEPTH is rejected for the same reason
    read_history skips it (see the constant). Iterative, so the
    check itself cannot recurse into a RecursionError."""
    stack = [(root, 1)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, dict):
            if depth > MAX_CHAIN_DEPTH:
                raise ValueError(
                    f"entry nested past {MAX_CHAIN_DEPTH} levels")
            for key, item in value.items():
                if not isinstance(key, str):
                    raise TypeError(
                        "entry keys must be strings, got "
                        f"{type(key).__name__}")
                stack.append((item, depth + 1))
        elif isinstance(value, (list, tuple)):
            if depth > MAX_CHAIN_DEPTH:
                raise ValueError(
                    f"entry nested past {MAX_CHAIN_DEPTH} levels")
            stack.extend((item, depth + 1) for item in value)
        elif value is None or isinstance(value, (str, bool, int)):
            continue
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("entry contains a non-finite float")
        else:
            raise TypeError(
                "entry values must be strict JSON, got "
                f"{type(value).__name__}")


def _canonical(entry: dict) -> bytes:
    """Canonical JSON of an entry minus its chain fields.

    Strict: NaN/Infinity, circular structures, huge ints, non-JSON
    types, non-string keys, and nesting past the history cap raise
    (ValueError/TypeError) instead of hashing a representation
    verification could not reproduce from the file."""
    body = {k: v for k, v in entry.items() if k not in _CHAIN_FIELDS}
    _validate_json_value(body)
    return json.dumps(body, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def entry_hash(entry: dict, prev_hash: str) -> str:
    """The hash a sealed entry must carry for this prev_hash."""
    digest = hashlib.sha256()
    digest.update(b"showproof-history-chain-v1\n")
    digest.update(prev_hash.encode("ascii"))
    digest.update(b"\n")
    digest.update(_canonical(entry))
    return digest.hexdigest()


def legacy_anchor(entry: dict) -> str:
    """Hash anchoring the first chained entry to the last legacy one."""
    digest = hashlib.sha256()
    digest.update(b"showproof-history-legacy-anchor-v1\n")
    digest.update(_canonical(entry))
    return digest.hexdigest()


def _signature(key: bytes, digest_hex: str) -> str:
    return hmac.new(key, b"showproof-history-sig-v1\n"
                    + digest_hex.encode("ascii"),
                    hashlib.sha256).hexdigest()


def seal_entry(entry: dict, prev_hash: str = GENESIS_HASH,
               key=None) -> dict:
    """Copy of `entry` sealed onto `prev_hash`. Input is not mutated,
    and any chain fields it already carried are replaced -- re-sealing
    a copied entry must not let it impersonate its original position."""
    if not isinstance(entry, dict):
        raise TypeError("entry must be a dict")
    if not isinstance(prev_hash, str) or not prev_hash:
        raise ValueError("prev_hash must be a non-empty string")
    sealed = {k: v for k, v in entry.items() if k not in _CHAIN_FIELDS}
    sealed["chain_v"] = CHAIN_VERSION
    sealed["prev_hash"] = prev_hash
    sealed["entry_hash"] = entry_hash(sealed, prev_hash)
    key = _key_bytes(key)
    if key is not None:
        sealed["sig"] = _signature(key, sealed["entry_hash"])
    return sealed


def _report(status, entries, chained, legacy, signed, head_hash,
            first_bad_index=None, reason=None):
    return {
        "ok": status == "valid",
        "status": status,
        "entries": entries,
        "chained": chained,
        "legacy_prefix": legacy,
        "signed": signed,
        "head_hash": head_hash,
        "first_bad_index": first_bad_index,
        "reason": reason,
    }


class _ChainVerifier:
    """Incremental chain verification, one entry at a time.

    verify_history_file streams through this instead of loading
    every entry (and every corrupt line number) into memory: a
    years-old history is exactly the file --verify-chain runs on,
    and its size must not decide whether verification fits in RAM.
    `feed` returns a break reason or None; counters/head freeze at
    the break, matching the report verify_entries always produced.
    """

    def __init__(self, key=None):
        self.key = _key_bytes(key)
        self.chained = self.legacy = self.signed = 0
        self.head_hash = None
        self.expected_prev = GENESIS_HASH
        self.seen_chained = False
        self.first_bad_index = None
        self.reason = None

    def feed(self, index, entry):
        if self.reason is not None:
            return self.reason
        reason = self._feed(index, entry)
        if reason is not None:
            self.first_bad_index = index
            self.reason = reason
        return reason

    def _feed(self, index, entry):
        if not isinstance(entry, dict):
            return f"entry {index + 1} is not an object"
        has_hash = "entry_hash" in entry
        has_prev = "prev_hash" in entry
        if not has_hash and not has_prev \
                and ("sig" in entry or "chain_v" in entry):
            # Chain fields were partially stripped: a sig/chain_v
            # with no hashes is not a pre-chain legacy entry (those
            # never carried either field), it is a sealed entry
            # someone unsealed. Treating it as legacy would let it
            # anchor a fresh chain and verify VALID.
            return (f"entry {index + 1} carries sig/chain_v but no "
                    "prev_hash/entry_hash (chain fields stripped)")
        if not has_hash and not has_prev:
            if self.seen_chained:
                return (f"entry {index + 1} has no chain fields but "
                        "follows chained entries (inserted or "
                        "stripped entry)")
            self.legacy += 1
            try:
                self.expected_prev = legacy_anchor(entry)
            except (ValueError, TypeError, RecursionError):
                return (f"legacy entry {index + 1} cannot be "
                        "canonicalised (not strict JSON)")
            return None
        self.seen_chained = True
        # type() is int: True == 1 in Python, and a bool chain_v is
        # not a version this code ever wrote.
        if type(entry.get("chain_v")) is not int \
                or entry.get("chain_v") != CHAIN_VERSION:
            return (f"entry {index + 1} has an unsupported "
                    f"chain_v, expected {CHAIN_VERSION}")
        prev_hash = entry.get("prev_hash")
        digest = entry.get("entry_hash")
        if not isinstance(prev_hash, str) or not _HASH_RE.match(prev_hash):
            return f"entry {index + 1} has a malformed prev_hash"
        if not isinstance(digest, str) or not _HASH_RE.match(digest):
            return f"entry {index + 1} has a malformed entry_hash"
        if prev_hash != self.expected_prev:
            return (f"entry {index + 1} prev_hash does not match the "
                    "previous entry (an entry was deleted, inserted, "
                    "reordered, or the file was truncated at the front)")
        try:
            recomputed = entry_hash(entry, prev_hash)
        except (ValueError, TypeError, RecursionError):
            return (f"entry {index + 1} cannot be canonicalised "
                    "(not strict JSON)")
        if not hmac.compare_digest(recomputed, digest):
            return (f"entry {index + 1} entry_hash mismatch "
                    "(the recorded verdict was edited)")
        sig = entry.get("sig")
        if "sig" in entry and sig is None:
            # seal_entry never writes sig: null; it is malleability
            # (the field is excluded from the hash, so adding it
            # changed nothing verification could see).
            return (f"entry {index + 1} has a null sig "
                    "(malformed chain field)")
        if sig is not None:
            self.signed += 1
            if self.key is None:
                return (f"entry {index + 1} is signed but no "
                        f"{CHAIN_KEY_ENV} is set to verify it")
            if not isinstance(sig, str) or not _HASH_RE.match(sig) \
                    or not hmac.compare_digest(
                        _signature(self.key, digest), sig):
                return (f"entry {index + 1} signature mismatch "
                        "(forged entry or wrong key)")
        elif self.key is not None:
            return (f"entry {index + 1} is unsigned but "
                    f"{CHAIN_KEY_ENV} is set (downgrade: signed "
                    "history must stay signed)")
        self.chained += 1
        self.head_hash = digest
        self.expected_prev = digest
        return None

    def report(self, total_entries: int) -> dict:
        if self.reason is not None:
            return _report("broken", total_entries, self.chained,
                           self.legacy, self.signed, self.head_hash,
                           self.first_bad_index, self.reason)
        if not total_entries:
            return _report("empty", 0, 0, 0, 0, None,
                           reason="no history entries")
        if self.chained == 0:
            return _report(
                "unchained", total_entries, 0, self.legacy, 0, None,
                reason="no chained entries (history predates the "
                       "hash chain, or chain fields were stripped)")
        return _report("valid", total_entries, self.chained,
                       self.legacy, self.signed, self.head_hash)


def verify_entries(entries, key=None) -> dict:
    """Verify a list of history entries (oldest first).

    Pure function: works on entries from any source. `key`, when
    given, requires every chained entry to carry a valid signature
    (an unsigned chained entry is then a downgrade, not a pass);
    signed entries verified without a key are broken, not skipped --
    "signed, trust me" is exactly what the signature exists to stop.
    """
    verifier = _ChainVerifier(key)
    total = 0
    for index, entry in enumerate(entries or []):
        total = index + 1
        verifier.feed(index, entry)
    return verifier.report(total)


def _reject_constant(name):
    raise ValueError(f"invalid JSON constant {name}")


def _reject_non_finite_float(text):
    # 1e999 overflows to inf; strict-JSON entries never contain it.
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number {text}")
    return value


def _no_duplicate_keys(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"duplicate key {k!r}")
        obj[k] = v
    return obj


def _depth_exceeds(text: str) -> bool:
    """True if JSON nesting (outside strings) exceeds the cap.
    Mirrors history._depth_exceeds so both readers agree."""
    if text.count("[") + text.count("{") <= MAX_CHAIN_DEPTH:
        return False
    depth = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_CHAIN_DEPTH:
                return True
        elif ch in "]}":
            depth -= 1
    return False


def _open_regular_binary(path):
    """Binary read handle iff `path` is a regular file, else None.

    Non-blocking open + fstat, like the badge/history readers: an
    isfile-then-open shape could be swapped for a FIFO in between
    and park verification forever. (Duplicated from history.py,
    which imports this module.)"""
    import stat as _stat
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        import errno
        if exc.errno in (errno.EACCES, errno.EPERM):
            raise
        return None
    try:
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def verify_history_file(path, key=None) -> dict:
    """Verify a history.jsonl file, corrupt lines included.

    Unlike read_history (which skips corrupt lines so `log` stays
    readable), verification treats a non-empty unparseable line as a
    break: that is what a torn or hand-forged entry looks like, and
    skipping it would let a deleted verdict hide as "corruption".
    A missing file is an empty history (status "empty"); callers
    that named the file explicitly should error before calling.
    Streams line by line: memory does not grow with history size
    (corrupt line numbers kept: first 20, plus the total count).
    """
    verifier = _ChainVerifier(key)
    total = 0
    corrupt_lines = []
    corrupt_count = 0
    fh = _open_regular_binary(path) if path else None
    if fh is not None:
        with fh:
            line_no = 0
            while True:
                raw = fh.readline(MAX_CHAIN_LINE_BYTES + 2)
                if not raw:
                    break
                line_no += 1
                if len(raw) > MAX_CHAIN_LINE_BYTES \
                        and not raw.endswith(b"\n"):
                    corrupt_count += 1
                    if len(corrupt_lines) < 20:
                        corrupt_lines.append(line_no)
                    while raw and not raw.endswith(b"\n"):
                        raw = fh.readline(64 * 1024)
                    continue
                if raw.startswith(b"\xef\xbb\xbf"):
                    raw = raw[3:]
                raw = raw.strip()
                if len(raw) > MAX_CHAIN_LINE_BYTES:
                    # Content cap, matching history._parse_entry:
                    # a line of exactly cap+1 bytes plus its
                    # newline fit the readline budget and verified
                    # VALID here while read_history skipped it as
                    # corrupt -- readers must agree on an entry.
                    corrupt_count += 1
                    if len(corrupt_lines) < 20:
                        corrupt_lines.append(line_no)
                    continue
                if not raw:
                    continue
                try:
                    text = raw.decode("utf-8")
                    if _depth_exceeds(text):
                        raise ValueError("entry nested past the cap")
                    entry = json.loads(
                        text,
                        parse_constant=_reject_constant,
                        parse_float=_reject_non_finite_float,
                        object_pairs_hook=_no_duplicate_keys)
                except (ValueError, UnicodeDecodeError, RecursionError):
                    corrupt_count += 1
                    if len(corrupt_lines) < 20:
                        corrupt_lines.append(line_no)
                    continue
                if not isinstance(entry, dict):
                    corrupt_count += 1
                    if len(corrupt_lines) < 20:
                        corrupt_lines.append(line_no)
                    continue
                verifier.feed(total, entry)
                total += 1
    report = verifier.report(total)
    report["corrupt_lines"] = corrupt_lines
    report["corrupt_count"] = corrupt_count
    if corrupt_count and report["status"] != "broken":
        report["ok"] = False
        report["status"] = "broken"
        report["reason"] = (f"line {corrupt_lines[0]} is not a valid "
                            "history entry (corrupt or forged line)")
    return report


def format_chain_report(report: dict) -> str:
    """Human-readable verdict for `showproof log --verify-chain`."""
    status = report.get("status")
    if status == "valid":
        lines = [f"History chain: VALID -- {report['chained']} chained "
                 f"entr{'y' if report['chained'] == 1 else 'ies'}"
                 + (f", {report['signed']} signed"
                    if report.get("signed") else "")
                 + f", head "
                   f"{report['head_hash'][:16] if isinstance(report.get('head_hash'), str) and _HASH_RE.match(report['head_hash']) else '?'}…"]
        if report.get("legacy_prefix"):
            lines.append(
                f"  note: {report['legacy_prefix']} legacy "
                f"entr{'y' if report['legacy_prefix'] == 1 else 'ies'} "
                "before the chain started are not protected (only the "
                "last one is anchored); everything chained verifies.")
        lines.append("  anchor the head hash outside the repo (commit "
                     "or CI log) to also catch tail truncation and "
                     "whole-file rewrites; see docs/chain.md.")
        return "\n".join(lines)
    if status == "empty":
        return ("History chain: NOTHING TO VERIFY -- no history "
                "entries. Run `showproof check claim.json` first.")
    if status == "unchained":
        return (f"History chain: UNCHAINED -- {report['entries']} "
                "entries, none sealed. They predate the hash chain "
                "(or the chain fields were stripped); the next "
                "`showproof check` starts the chain anchored to the "
                "last of them.")
    reason = report.get("reason") or "chain broken"
    try:
        from .report import _scrub_untrusted_obj, redact_text
        reason = redact_text(str(_scrub_untrusted_obj(str(reason))))
    except Exception:
        reason = "chain broken"
    return (f"History chain: BROKEN -- {reason}. "
            f"({report.get('chained', 0)} chained entries verified "
            "before the break; do not trust verdicts at or after it.)")
