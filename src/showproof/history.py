"""Verdict history: one JSON line per check run.

Every `showproof check` (and `verify-dir` / `badge`) appends its verdict
to `.showproof/history.jsonl` in the current directory, unless
`--no-history` is passed or SHOWPROOF_NO_HISTORY is set. `showproof log`
prints the recent entries, so "it passed" comes with a when, a claim
hash, and a checks-passed-% trend instead of a memory. `showproof log --trend`
compares the latest run of a claim against the previous one -- which
checks regressed, which were fixed, which were quietly removed (proof
that got smaller), whether the claim itself changed between runs, and
which checks flip-flop (flaky) across the window.

Entries are compact on purpose: verdict, score, claim hash, and per-check
status. Full evidence lives in the bundle, not the log.

Every appended entry is sealed into a tamper-evident hash chain
(prev_hash/entry_hash, optional HMAC sig; see chain.py and
docs/chain.md), so a recorded FAIL quietly edited into a PASS breaks
`showproof log --verify-chain`.
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
import sys

from .chain import (CHAIN_VERSION, GENESIS_HASH, _HASH_RE,
                    _key_bytes, _no_duplicate_keys,
                    _reject_constant, _reject_non_finite_float,
                    _signature, chain_key_from_env, entry_hash,
                    legacy_anchor, seal_entry)
from .report import (RECEIPT_VERSION, _bound_echo, _display_type,
                     _scrub_untrusted_obj, display_path, log_safe,
                     redact_text, summarize)

DEFAULT_HISTORY = os.path.join(".showproof", "history.jsonl")

# A history file is untrusted input (it gets committed, copied between
# machines, appended to by CI): one corrupt or hostile line must never
# crash `log`, exhaust memory, or inject terminal escapes into the
# output. Lines past the cap are skipped as corrupt -- a real entry is
# a few hundred bytes per check, so 16 MiB is tens of thousands of
# checks of headroom.
MAX_HISTORY_LINE_BYTES = 16 * 1024 * 1024
# Real entries nest ~4 deep (entry -> checks -> check). Anything past
# this is not a history entry; rejecting it before json.loads also
# keeps the C scanner's recursion (RecursionError, or worse on some
# builds) out of reach.
MAX_HISTORY_DEPTH = 100
_REVERSE_CHUNK_BYTES = 64 * 1024
_ANY_CLAIM = object()  # read_history(claim=...) sentinel: no filtering
_BIDI_CONTROLS = frozenset(
    "\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069\ufeff\u2028\u2029")
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
# Bounded wait for the append lock (see _acquire_append_lock).
_HISTORY_LOCK_TIMEOUT_SECONDS = 5.0


def _open_regular_binary(path):
    """Open `path` for binary reading iff it is a regular file.

    The isfile-then-open shape could be swapped for a FIFO between
    the check and the open and park the reader forever (the badge
    --check reader already opens this way); open non-blocking and
    judge the descriptor. A symlink to a regular file still opens.
    Returns None for missing/non-regular/unreadable-by-shape paths;
    genuine permission errors still propagate from os.open."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        # A symlink loop / over-long name is a shape problem the
        # old isfile check read as "no history", not a permission
        # error on a real file (those still propagate).
        import errno
        if exc.errno in (errno.ELOOP, errno.ENAMETOOLONG):
            return None
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def history_enabled(no_history: bool = False) -> bool:
    if no_history:
        return False
    return os.environ.get("SHOWPROOF_NO_HISTORY", "").lower() not in (
        "1", "true", "yes")


def _scalar_text(value, default: str = "") -> str:
    """Text for a history field, or `default` for containers.

    str() of a nested list/dict from a corrupt entry can be enormous
    (or recurse), so only scalars are ever stringified."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        # A several-thousand-digit int cannot even be str()'d.
        return str(value) if abs(value) < 10 ** 18 else default
    if isinstance(value, float) and math.isfinite(value):
        return str(value)
    return default


def _display_text(value, default: str = "", limit: int = 200) -> str:
    """History text safe to print: control/bidi characters escaped
    (a task name must not clear the screen, overwrite the verdict
    line with \\r, or forge extra PASS lines with \\n) and truncated
    so one entry cannot flood the terminal. JSON output keeps the
    raw value; this is display only."""
    text = _scalar_text(value, default)
    truncated = len(text) > limit
    if truncated:
        text = text[:limit]
    if not text or text.isprintable():
        # Every escaped character below (controls, DEL/C1,
        # surrogates, bidi controls incl. U+2028/U+2029/U+FEFF)
        # is non-printable, so printable text displays as-is.
        # The per-character walk ran over every name/task of
        # every log/trend/compare line.
        return text + ("…" if truncated else "")
    out = []
    for ch in text:
        code = ord(ch)
        # Lone surrogates (JSON "\\ud800" in a forged/corrupt entry)
        # cannot be encoded to a UTF-8 terminal at all: printing one
        # crashed `log` with UnicodeEncodeError.
        if code < 0x20 or 0x7F <= code <= 0x9F \
                or 0xD800 <= code <= 0xDFFF or ch in _BIDI_CONTROLS:
            out.append(f"\\x{code:02x}" if code <= 0xFF
                       else f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out) + ("…" if truncated else "")


def _verdict_text(value) -> str:
    """Normalised verdict for display/report: PASS/FAIL, else the
    cleaned raw word, else "?". A list verdict used to crash
    format_log's `<4` format spec (traceback, exit 1 = "FAIL")."""
    text = _scalar_text(value).strip().upper()
    return _display_text(text, "?", limit=16) if text else "?"


def _int_or_none(value):
    return value if isinstance(value, int) \
        and not isinstance(value, bool) else None


def _claim_of(entry: dict) -> str:
    claim = entry.get("claim")
    return claim if isinstance(claim, str) else ""


def _claim_key(claim) -> str:
    """Identity a claim path is matched by in history/trend.

    Entries record the display form (cwd-relative inside, bare name
    outside: history.jsonl gets committed, so it must not carry a
    home path), while callers may still pass the absolute path.
    Matching on the display form makes old absolute entries, new
    relative entries, and an absolute --claim filter all agree.
    Two different outside-cwd claims with the same file name share
    a key; the claim_hash in each entry still tells them apart."""
    return display_path(claim) if isinstance(claim, str) and claim else ""


def _claim_key_cached(claim, cache: dict) -> str:
    """_claim_key with a per-scan cache: a 100k-entry history
    repeats one claim path, and display_path (secret scrub +
    path normalisation) per entry -- twice per entry in the
    trend/select filters, which also re-keyed the wanted claim
    every iteration -- dominated the scan."""
    key = cache.get(claim)
    if key is None:
        key = cache[claim] = _claim_key(claim)
    return key


def _validate_limit(limit) -> None:
    if limit is not None and (isinstance(limit, bool)
                              or not isinstance(limit, int)):
        raise TypeError(
            f"limit must be an int or None, got {type(limit).__name__}")


def _input_lock_record(claim: dict, results: list):
    """The lock this run actually judged, for the history entry.

    Prefer the input-lock result's evidence (it captures the
    reviewer/CI environment form, which the claim itself may
    not mention); fall back to the claim's own pin when the run
    errored before a lock result existed. Digest + input paths
    + status only -- never the manifest path or the name of
    the environment variable that held it."""
    evidence = None
    status = None
    for result in results or []:
        if isinstance(result, dict) \
                and result.get("type") == "input-lock":
            # A post-writer re-verification appends a second
            # entry; the failing/latest one is the verdict the
            # history must record, not the earlier PASS.
            if isinstance(result.get("evidence"), dict):
                evidence = result["evidence"]
            status = result.get("status") or (
                "pass" if result.get("passed") else "fail")
            if status != "pass":
                break
    lock = claim.get("input_lock") if isinstance(claim, dict) \
        else None
    if evidence is None and not isinstance(lock, dict):
        return None
    digest = None
    inputs = []
    if evidence:
        digest = evidence.get("manifest_sha256")
        inputs = [entry.get("path") for entry in
                  evidence.get("inputs") or []
                  if isinstance(entry, dict)
                  and isinstance(entry.get("path"), str)]
    if not digest and isinstance(lock, dict):
        digest = lock.get("manifest_sha256")
    if not inputs and isinstance(lock, dict):
        inputs = [path for path in lock.get("inputs") or []
                  if isinstance(path, str)]
    if not isinstance(digest, str) \
            or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        digest = None
    if digest is None and not inputs and status is None:
        return None
    return {"manifest_sha256": digest, "inputs": inputs,
            "status": status or "unverified"}


def make_entry(claim: dict, results: list, claim_path: str = "",
               source: str = "check", min_strength=None) -> dict:
    summary = summarize(claim, results, min_strength=min_strength)
    lock_record = _input_lock_record(claim, results)
    total = summary["total"]
    # Task/names arrive bounded from summarize(); the claim path
    # and source are caller strings, so bound the recorded entry
    # as a whole (history.jsonl is committed and re-emitted).
    return _bound_echo({
        "checked_at": summary["checked_at"],
        # Provenance, like a receipt: proof-strength scoring can
        # change between showproof versions, so a trend delta
        # across an upgrade must be able to say so instead of
        # reading as the claim asserting less. Older entries
        # without it are legacy, not malformed.
        "showproof_version": summary.get("showproof_version"),
        # history.jsonl is committed/shared: no home paths in the
        # claim location, task, or check names it records.
        "task": redact_text(str(summary["task"])),
        "claim": display_path(claim_path) if claim_path else claim_path,
        "claim_hash": summary["claim_hash"],
        "verdict": summary["verdict"],
        "passed": summary["passed"],
        "total": total,
        "score_percent": round(100 * summary["passed"] / total) if total else 0,
        # Recorded so trend/gate can tell "claim edited, proof got
        # weaker" (same check names, softer assertions) from a
        # harmless claim edit. summarize() already computed it.
        "proof_strength": summary["proof_strength"]["score"],
        # Only when the operator set a gate: verdict above already
        # reflects it, and this says which bar it was judged by.
        **({"strength_gate": summary["strength_gate"]}
           if summary.get("strength_gate") else {}),
        # A light-mode PASS in the log must not read as a full
        # one later (report.LIGHT_NON_CLAIM).
        **({"mode": summary["mode"]}
           if summary.get("mode") else {}),
        # The pre-work lock this verdict was judged under, so
        # a later run that quietly drops or re-pins the lock is
        # visible in the log/trend, not just in a claim diff.
        **({"input_lock": lock_record} if lock_record else {}),
        # Requirements coverage counts, when declared, so a
        # PARTIAL entry stays explainable (and derivable) in
        # the log; not_declared entries carry nothing extra.
        **({"requirements": {
            key: summary["requirements"].get(key)
            for key in ("declared", "status", "total",
                        "proven", "failed", "not_proven",
                        "undeclared_claims", "errored_claims")}}
           if (summary.get("requirements") or {}).get("declared")
           else {}),
        "source": source,
        "checks": [
            {"type": r.get("type"),
             "name": redact_text(r["name"])
             if isinstance(r.get("name"), str) else r.get("name"),
             "status": r.get("status")}
            for r in summary["checks"]
        ],
    })


def _strip_surrogates(value):
    """Replace lone surrogates (a JSON "\\ud800" in a claim task or
    check name) with U+FFFD, recursively. They cannot be encoded as
    UTF-8, so sealing/writing them raised UnicodeEncodeError out of
    append_history and turned a PASS check into an exit-2 error;
    the recorded entry must be strict JSON verification can read."""
    if isinstance(value, str):
        # One C regex pass per string (append_history walks every
        # string of every entry); ordinary text returns as-is.
        if value.isascii() or not _SURROGATE_RE.search(value):
            return value
        return _SURROGATE_RE.sub("\ufffd", value)
    if isinstance(value, list):
        return [_strip_surrogates(item) for item in value]
    if isinstance(value, dict):
        return {_strip_surrogates(key): _strip_surrogates(item)
                for key, item in value.items()}
    return value


def _entry_depth_exceeds(entry) -> bool:
    """Iterative nesting check (entry dict = depth 1, matching the
    bracket count _depth_exceeds applies to the written line)."""
    stack = [(entry, 1)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, (dict, list)):
            if depth > MAX_HISTORY_DEPTH:
                return True
            children = value.values() if isinstance(value, dict) \
                else value
            stack.extend((child, depth + 1) for child in children)
    return False


def _scrub_chain_key(value, key: str):
    """Replace the exact signing key wherever an entry carries it.

    make_entry already scrubs known secrets from task/check names,
    but append_history is public API and seals whatever it is
    handed: an entry quoting the key would write it in plaintext
    next to the sig it produces, defeating the signature. Only
    keys of 8+ chars (the known-secret floor): scrubbing a 1-char
    key would mangle every entry it signs."""
    if isinstance(value, str):
        # Encoded/partial forms of the key are the key too: an
        # entry quoting base64 of it next to its own sig defeats
        # the signature the same way plaintext does.
        try:
            from .strength import scrub_known_secret_text
            return scrub_known_secret_text(value, [key])
        except Exception:
            return value.replace(key, "***")
    if isinstance(value, list):
        return [_scrub_chain_key(item, key) for item in value]
    if isinstance(value, dict):
        return {_scrub_chain_key(k, key): _scrub_chain_key(v, key)
                for k, v in value.items()}
    return value


def _acquire_append_lock(fd) -> bool:
    """Exclusive flock, bounded. True when the append may proceed.

    A claim command can spawn a daemon that flocks the history file
    before the record step; an unbounded LOCK_EX then parked the
    whole check run forever, past every command timeout. Honest
    concurrent appends hold the lock for a tail read plus a write
    and fsync, so a few seconds is generous; past it (or when the
    filesystem refuses locks outright) the record is skipped with
    a warning -- bookkeeping yields rather than hanging the run or
    appending unlocked and forking the chain. No fcntl (Windows)
    keeps the historical unlocked append."""
    try:
        import fcntl
    except ImportError:
        return True
    import time
    deadline = time.monotonic() + _HISTORY_LOCK_TIMEOUT_SECONDS
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
        except OSError:
            return False


def _tail_entry(fd):
    """Last parseable entry of the already-open history fd.

    Reading the tail by path while holding the lock on the fd left
    a swap window: the path replaced between the identity check
    and the tail read chained the new entry onto the *replacement*
    file's head while writing it to the old inode -- a fork plus a
    lost record. The dup shares the locked open file description;
    O_APPEND writes ignore the offset the reverse reader moves."""
    dup = os.dup(fd)
    try:
        with os.fdopen(dup, "rb") as fh:
            dup = None
            for raw, first in _iter_lines_reverse(fh):
                entry = _parse_entry(raw, first=first)
                if entry is not None:
                    return [entry]
            return []
    finally:
        if dup is not None:
            os.close(dup)


def append_history(entry: dict, path: str | None = None) -> str | None:
    """Append one entry. Returns the path written, or None on failure.

    History is bookkeeping, not proof: a read-only filesystem must not
    turn a PASS into an error, so failures warn on stderr and move on.
    """
    explicit_path = path is not None
    path = path or DEFAULT_HISTORY
    if not explicit_path and (os.path.islink(path)
                              or os.path.islink(
                                  os.path.dirname(path) or ".")):
        # A planted .showproof/history.jsonl symlink in a cloned repo
        # would make a plain `check` append JSON into whatever it
        # points at (the claim, a source file, .git/config) -- and
        # so would a planted .showproof directory symlink, which
        # redirects the append into another directory's
        # history.jsonl. An explicitly named --history-file symlink
        # is the user's own choice and stays allowed; the default
        # path is not.
        print(f"warning: could not write history {log_safe(display_path(path))}: "
              "default history path is a symlink; refusing to follow "
              "it (pass --history-file explicitly if intended)",
              file=sys.stderr)
        return None
    if not isinstance(entry, dict):
        # read_history only returns dicts; writing anything else would
        # be a line that silently never reads back.
        print(f"warning: could not write history {log_safe(display_path(path))}: "
              "entry is not a dict", file=sys.stderr)
        return None
    try:
        # Normalise before touching the filesystem: a circular,
        # unserialisable, or non-finite entry must warn, not crash
        # the check run (ValueError/TypeError are not OSError) or
        # leave a torn line. The round-trip also guarantees the
        # entry that gets hash-sealed below is byte-for-byte the
        # entry verification will read back (tuples -> lists,
        # non-string keys -> strings), and strips any chain fields
        # the caller supplied -- append_history seals, callers don't.
        entry = json.loads(json.dumps(entry, default=str,
                                      allow_nan=False))
        if _entry_depth_exceeds(entry):
            # Writing it would create a line read_history skips as
            # corrupt; the next append would then chain onto the
            # entry before it and fork the chain. Refuse, like the
            # over-size line below.
            print(f"warning: could not write history "
                  f"{log_safe(display_path(path))}: entry nested past "
                  f"{MAX_HISTORY_DEPTH} levels", file=sys.stderr)
            return None
        entry = _strip_surrogates(entry)
        chain_key = chain_key_from_env()
        if chain_key and len(chain_key) >= 8:
            entry = _scrub_chain_key(entry, chain_key)
        for field in ("prev_hash", "entry_hash", "sig", "chain_v"):
            entry.pop(field, None)
    except (TypeError, ValueError, RecursionError) as exc:
        print(f"warning: could not write history {log_safe(display_path(path))}: "
              f"{redact_text(str(exc))}",
              file=sys.stderr)
        return None
    try:
        directory = os.path.dirname(path)
        if directory:
            # Explicit mode: the makedirs default (0o777 & ~umask)
            # made .showproof world-writable under umask 0, so any
            # local user could rewrite the verdict history the
            # chain is meant to protect. Existing dirs untouched.
            os.makedirs(directory, exist_ok=True, mode=0o755)
        # A FIFO/socket history path would block the check run
        # forever on open; history is bookkeeping, never worth a hang.
        try:
            mode = os.stat(path).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and not (stat.S_ISREG(mode)
                                     or stat.S_ISCHR(mode)):
            print(f"warning: could not write history {log_safe(display_path(path))}: "
                  "not a regular file", file=sys.stderr)
            return None
        # O_NOFOLLOW on the default path closes the race between
        # the islink check above and this open (a symlink swapped
        # in meanwhile must not redirect the append); an explicit
        # --history-file symlink remains the user's choice.
        nofollow = 0 if explicit_path else getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT
                     | nofollow, 0o644)
        try:
            # Seal onto the current head while holding an exclusive
            # lock: two concurrent check runs reading the same head
            # would fork the chain (both entries claiming the same
            # prev_hash) and verification would call it tampering.
            # Bounded: a lock holder that never releases (a daemon
            # a claim command spawned) must not park the run, and
            # appending unlocked would fork the chain -- skip the
            # record with a warning instead (see the helper).
            if not _acquire_append_lock(fd):
                print(f"warning: could not write history "
                      f"{log_safe(display_path(path))}: history file "
                      "is locked by another process; record skipped",
                      file=sys.stderr)
                return None
            prev_hash = GENESIS_HASH
            # Decide from the opened fd under the lock, not the
            # pre-open stat: concurrent FIRST appends all stat'ed
            # "missing" (mode None), then each sealed onto genesis
            # in turn and forked the chain -- verify-chain then
            # reported tampering on an honest parallel run.
            fd_stat = os.fstat(fd)
            if not (stat.S_ISREG(fd_stat.st_mode)
                    or stat.S_ISCHR(fd_stat.st_mode)):
                print(f"warning: could not write history "
                      f"{log_safe(display_path(path))}: not a regular file",
                      file=sys.stderr)
                return None
            if stat.S_ISREG(fd_stat.st_mode) \
                    and fd_stat.st_nlink > 1:
                # A hardlinked history path is an alias of some
                # other file: appending writes the entry into
                # every name of the inode. A claim command that
                # hardlinks .showproof/history.jsonl (or an
                # explicit --history-file) onto the claim or its
                # evidence mid-run -- after the output-safety
                # preflight judged the path -- turned the record
                # step into proof corruption under a PASS. The
                # preflight refuses a hardlink it can see; this
                # refuses the one planted after it, default and
                # explicit alike. A deliberately hardlink-shared
                # history loses its record with a warning rather
                # than silently writing through the alias.
                print(f"warning: could not write history "
                      f"{log_safe(display_path(path))}: history "
                      "file has multiple hard links; refusing to "
                      "append through an alias (record skipped)",
                      file=sys.stderr)
                return None
            # Snapshot for the write-time re-judge below: a writer
            # that ignores the flock (logrotate copytruncate, a
            # daemon a claim command spawned) can truncate or
            # append between the tail read and our write; sealing
            # onto the vanished/old head then forks the chain.
            append_snapshot = (fd_stat.st_size,
                               fd_stat.st_mtime_ns,
                               fd_stat.st_nlink) \
                if stat.S_ISREG(fd_stat.st_mode) else None
            if stat.S_ISREG(fd_stat.st_mode) and fd_stat.st_size > 0:
                try:
                    path_stat = os.stat(path)
                except OSError:
                    path_stat = None
                if path_stat is None or (path_stat.st_ino,
                                         path_stat.st_dev) != \
                        (fd_stat.st_ino, fd_stat.st_dev):
                    # Replaced/unlinked while we waited for the
                    # lock: chaining onto the new file's head
                    # while writing the old inode forks/loses the
                    # entry. Bookkeeping yields; chain stays true.
                    print(f"warning: could not write history "
                          f"{log_safe(display_path(path))}: file changed "
                          f"during append", file=sys.stderr)
                    return None
                tail = _tail_entry(fd)
                if tail:
                    last_hash = tail[-1].get("entry_hash")
                    if isinstance(last_hash, str) and last_hash:
                        # Even a malformed/tampered hash is chained
                        # onto as-is: appending must not heal a break
                        # verification should keep reporting.
                        prev_hash = last_hash
                    else:
                        # Legacy (pre-chain) tail: anchor to it.
                        prev_hash = legacy_anchor(tail[-1])
            sealed = seal_entry(entry, prev_hash,
                                key=chain_key_from_env())
            line = json.dumps(sealed, default=str) + "\n"
            # If a previous write was torn (crash mid-append, hand
            # edit) the file may not end in "\n"; appending directly
            # would fuse two entries into one corrupt line and lose
            # both. Start on a fresh line instead.
            prefix = ""
            size = os.fstat(fd).st_size
            if size > 0:
                os.lseek(fd, size - 1, os.SEEK_SET)
                if os.read(fd, 1) != b"\n":
                    prefix = "\n"
            payload = (prefix + line).encode("utf-8")
            if len(payload) > MAX_HISTORY_LINE_BYTES:
                # Writing it anyway would create a line read_history
                # skips as corrupt and verify-chain calls a break --
                # and the next append would chain onto the entry
                # before it, forking the chain. Refuse instead.
                print(f"warning: could not write history "
                      f"{log_safe(display_path(path))}: entry exceeds "
                      f"{MAX_HISTORY_LINE_BYTES} bytes",
                      file=sys.stderr)
                return None
            if stat.S_ISREG(fd_stat.st_mode):
                # Re-judge identity at write time: replaced during
                # the tail read/seal, the entry would land in the
                # old inode while the path shows another history.
                try:
                    path_stat = os.stat(path)
                except OSError:
                    path_stat = None
                if path_stat is None or (path_stat.st_ino,
                                         path_stat.st_dev) != \
                        (fd_stat.st_ino, fd_stat.st_dev):
                    print(f"warning: could not write history "
                          f"{log_safe(display_path(path))}: file changed "
                          f"during append", file=sys.stderr)
                    return None
                now_stat = os.fstat(fd)
                if append_snapshot is not None and (
                        now_stat.st_size, now_stat.st_mtime_ns,
                        now_stat.st_nlink) != append_snapshot:
                    # Truncated/appended/hardlinked by a writer
                    # ignoring the flock during the tail read or
                    # seal (rotation copytruncate is the honest
                    # shape): the sealed prev_hash names a head
                    # that is no longer the tail, so writing
                    # would fork the chain. Skip the record; the
                    # next append seals onto the real head.
                    print(f"warning: could not write history "
                          f"{log_safe(display_path(path))}: file "
                          "changed during append (rotation or a "
                          "writer ignoring the lock); record "
                          "skipped", file=sys.stderr)
                    return None
            written = os.write(fd, payload)
            while written < len(payload):  # partial write (disk full…)
                chunk = os.write(fd, payload[written:])
                if chunk <= 0:  # a 0 return would spin forever
                    raise OSError("short write to history file")
                written += chunk
            if stat.S_ISREG(os.fstat(fd).st_mode):
                # Durability: without fsync a crash/power loss can
                # drop or tear the newest verdict after the check
                # already reported it recorded. Best-effort (some
                # filesystems refuse): the entry is written either
                # way, so a refusal warns, it does not un-record.
                try:
                    os.fsync(fd)
                except OSError as exc:
                    print(f"warning: history {log_safe(display_path(path))} "
                          f"written but not fsynced: "
                          f"{redact_text(str(exc))}", file=sys.stderr)
        finally:
            os.close(fd)
        return path
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        # ValueError covers UnicodeEncodeError from sealing onto a
        # corrupt tail (a surrogate/non-ASCII entry_hash or legacy
        # entry): bookkeeping warns, it must not crash the check
        # run that earned the verdict.
        print(f"warning: could not write history {log_safe(display_path(path))}: "
              f"{redact_text(str(exc))}",
              file=sys.stderr)
        return None


def record(claim: dict, results: list, claim_path: str = "",
           source: str = "check", no_history: bool = False,
           path: str | None = None, min_strength=None) -> str | None:
    """Append a verdict unless opted out. Returns path written or None."""
    if not history_enabled(no_history):
        return None
    return append_history(
        make_entry(claim, results, claim_path=claim_path,
                   source=source, min_strength=min_strength),
        path=path)


def _depth_exceeds(text: str) -> bool:
    """True if JSON nesting (outside strings) exceeds the cap."""
    # Fast path: bracket count is an upper bound on depth, counted in C.
    if text.count("[") + text.count("{") <= MAX_HISTORY_DEPTH:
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
            if depth > MAX_HISTORY_DEPTH:
                return True
        elif ch in "]}":
            depth -= 1
    return False


def _parse_entry(raw: bytes, first: bool = False):
    """One history line -> entry dict, or None if corrupt.

    Corrupt means: not UTF-8, not JSON, not an object, nested past
    the cap, a several-thousand-digit integer, or a NaN/Infinity
    token (Python's json accepts those by default; they are not JSON
    and re-emitting them would produce invalid `--json` output)."""
    # UTF-8 BOM: at the file start, or mid-file when histories were
    # concatenated. Either way it is not part of the entry.
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    raw = raw.strip()
    if not raw or len(raw) > MAX_HISTORY_LINE_BYTES:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if _depth_exceeds(text):
        return None
    try:
        entry = json.loads(text, parse_constant=_reject_constant,
                           parse_float=_reject_non_finite_float,
                           object_pairs_hook=_no_duplicate_keys)
    except (ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) else None


def _iter_lines_forward(fh):
    """(raw_line, is_first) with the per-line cap enforced while
    reading, so one giant line is discarded in chunks instead of
    being loaded whole."""
    first = True
    while True:
        raw = fh.readline(MAX_HISTORY_LINE_BYTES + 2)
        if not raw:
            return
        if len(raw) > MAX_HISTORY_LINE_BYTES and not raw.endswith(b"\n"):
            # Over-cap line: discard the rest of it, skip the entry.
            while raw and not raw.endswith(b"\n"):
                raw = fh.readline(_REVERSE_CHUNK_BYTES)
            first = False
            continue
        yield raw, first
        first = False


def _iter_lines_reverse(fh):
    """(raw_line, is_first) newest-first, reading backwards in
    chunks. `log -n 10` on a years-old history then parses only the
    tail instead of every entry ever recorded. Over-cap lines are
    discarded without being assembled in memory."""
    fh.seek(0, os.SEEK_END)
    pos = fh.tell()
    buffer = b""
    discarding = False  # inside an over-cap line, hunting its start
    while pos > 0:
        step = min(_REVERSE_CHUNK_BYTES, pos)
        pos -= step
        fh.seek(pos)
        chunk = fh.read(step)
        if discarding:
            newline = chunk.rfind(b"\n")
            if newline < 0:
                continue
            # Bytes before that newline end the previous line.
            buffer = chunk[:newline]
            discarding = False
            # Fall through: buffer is a line tail; split it below by
            # treating the (empty) remainder as already handled.
            parts = buffer.split(b"\n")
            buffer = parts[0]
            for part in reversed(parts[1:]):
                yield part, False
            continue
        data = chunk + buffer
        parts = data.split(b"\n")
        buffer = parts[0]
        for part in reversed(parts[1:]):
            yield part, False
        if len(buffer) > MAX_HISTORY_LINE_BYTES:
            # The line that ends at the next newline we already
            # yielded from is over the cap: drop what we hold and
            # skip back to its beginning.
            buffer = b""
            discarding = True
    if not discarding and buffer:
        yield buffer, True


def read_history(path: str | None = None, limit: int | None = None,
                 claim=_ANY_CLAIM) -> list:
    """Entries oldest-first; corrupt lines are skipped, never fatal.

    `limit` keeps only the newest `limit` matching entries and is
    honoured while reading (bounded memory, tail-only parse), not
    by loading the whole file and slicing. A negative limit means
    "all" (historical behaviour; the CLI rejects it as usage).
    `claim`, when given, keeps only entries recorded for that claim
    path. A missing file is an empty history; other OSErrors
    (unreadable file) propagate so callers do not mistake them for
    "no history"."""
    _validate_limit(limit)
    path = path or DEFAULT_HISTORY
    if limit == 0:
        return []
    fh = _open_regular_binary(path)
    if fh is None:
        return []
    claim_key = None if claim is _ANY_CLAIM else (
        _claim_key(claim) if isinstance(claim, str) else claim)
    bounded = limit is not None and limit >= 0
    key_cache: dict = {}
    with fh:
        if bounded:
            newest_first = []
            for raw, first in _iter_lines_reverse(fh):
                entry = _parse_entry(raw, first=first)
                if entry is None:
                    continue
                if claim_key is not None and _claim_key_cached(
                        _claim_of(entry), key_cache) != claim_key:
                    continue
                newest_first.append(entry)
                if len(newest_first) >= limit:
                    break
            newest_first.reverse()
            return newest_first
        entries = []
        for raw, first in _iter_lines_forward(fh):
            entry = _parse_entry(raw, first=first)
            if entry is None:
                continue
            if claim_key is not None and _claim_key_cached(
                        _claim_of(entry), key_cache) != claim_key:
                continue
            entries.append(entry)
        return entries


def read_trend_entries(path: str | None = None,
                       claim: str | None = None,
                       limit: int | None = None) -> list:
    """The trend window for one claim, oldest-first, bounded.

    Without `claim`, the most recent entry's claim wins (same rule
    as select_trend_entries) -- determined from the tail, so the
    window is collected in one backwards pass without loading the
    whole history."""
    _validate_limit(limit)
    if limit is None or limit < 0:
        return select_trend_entries(
            read_history(path=path, limit=None), claim=claim, limit=None)
    if limit == 0:
        return []
    path = path or DEFAULT_HISTORY
    fh = _open_regular_binary(path)
    if fh is None:
        return []
    newest_first = []
    key_cache = {}
    wanted_key = None
    with fh:
        for raw, first in _iter_lines_reverse(fh):
            entry = _parse_entry(raw, first=first)
            if entry is None:
                continue
            if claim is None:
                claim = _claim_of(entry)
            if wanted_key is None:
                wanted_key = _claim_key_cached(claim, key_cache)
            if _claim_key_cached(_claim_of(entry),
                                 key_cache) != wanted_key:
                continue
            newest_first.append(entry)
            if len(newest_first) >= limit:
                break
    newest_first.reverse()
    return newest_first


def _counts(entry: dict):
    """(passed, total) when both are sane ints, else None."""
    passed = _int_or_none(entry.get("passed"))
    total = _int_or_none(entry.get("total"))
    if passed is None or total is None or total < 0 \
            or not 0 <= passed <= total:
        return None
    return passed, total


def _check_outcomes(entry: dict):
    """(passed, total) from the recorded check list, else None.

    The check list is the detailed record; counts/verdict/score are
    summaries of it. When they disagree, the summaries are the lie
    (a hand-edited PASS over a failing check), so display and trend
    derive from the checks first."""
    checks = entry.get("checks")
    if not isinstance(checks, list):
        return None
    # One pass (this runs per entry of every log/trend read):
    # the all()+sum() shape walked the list twice and
    # strip/lowered every status, though real receipts carry
    # the exact word.
    passed = 0
    for check in checks:
        if not isinstance(check, dict):
            return None
        status = check.get("status")
        if status == "pass" or (
                isinstance(status, str)
                and status.strip().lower() == "pass"):
            passed += 1
    return passed, len(checks)


_OUTCOMES_UNSET = object()


def _strength_gate(entry: dict):
    """(gate|None, malformed): the recorded --min-strength gate.

    Mirrors compare._gate: fields must agree with each other and
    with the recorded proof_strength. A malformed gate is never
    trusted (it neither fails nor passes the entry); _inconsistent
    flags it instead."""
    gate = entry.get("strength_gate")
    if gate is None:
        return None, False
    if not isinstance(gate, dict):
        return None, True
    minimum = _int_or_none(gate.get("min_strength"))
    score = _int_or_none(gate.get("score"))
    passed = gate.get("passed")
    strength = entry.get("proof_strength")
    strength = strength if isinstance(strength, int) \
        and not isinstance(strength, bool) \
        and 0 <= strength <= 100 else None
    if minimum is None or not 0 <= minimum <= 100 \
            or score is None or not 0 <= score <= 100 \
            or not isinstance(passed, bool) \
            or passed != (score >= minimum) \
            or (strength is not None and score != strength) \
            or ("grade" in gate and gate.get("grade") != (
                "weak" if score < 50 else
                "moderate" if score < 75 else
                "strong" if score < 90 else "excellent")):
        return None, True
    return {"min_strength": minimum, "score": score,
            "passed": passed}, False


def _claim_hash_valid(value) -> bool:
    """A real claim_hash is a lowercase sha256 hex digest."""
    return isinstance(value, str) \
        and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _chain_fields_broken(entry: dict) -> bool:
    """True when recorded chain fields do not verify for this
    entry alone (mirrors compare._chain_status): forged
    prev/entry hashes or a signature downgrade must flag the
    entry inconsistent in trend, not only in --verify-chain."""
    if not any(field in entry for field in
               ("prev_hash", "entry_hash", "sig", "chain_v")):
        return False
    import hmac as _hmac
    prev_hash = entry.get("prev_hash")
    digest = entry.get("entry_hash")
    if type(entry.get("chain_v")) is not int \
            or entry.get("chain_v") != CHAIN_VERSION \
            or not isinstance(prev_hash, str) \
            or not _HASH_RE.match(prev_hash) \
            or not isinstance(digest, str) \
            or not _HASH_RE.match(digest):
        return True
    try:
        recomputed = entry_hash(entry, prev_hash)
    except (ValueError, TypeError, RecursionError):
        return True
    if not _hmac.compare_digest(recomputed, digest):
        return True
    key = chain_key_from_env()
    sig = entry.get("sig")
    if sig is not None:
        try:
            key_bytes = _key_bytes(key)
        except ValueError:
            return True
        if key_bytes is None or not isinstance(sig, str) \
                or not _HASH_RE.match(sig) \
                or not _hmac.compare_digest(
                    _signature(key_bytes, digest), sig):
            return True
    elif key is not None or "sig" in entry:
        return True
    return False


def _derived_verdict(entry: dict, outcomes=_OUTCOMES_UNSET):
    """PASS/FAIL recomputed from checks (else counts), else None.

    No checks is FAIL, never PASS: an entry claiming PASS 0/0 is
    proof of nothing. None only when neither checks nor counts were
    recorded -- then the recorded word is all there is. A recorded
    strength gate that failed is FAIL even when every check passed:
    deriving PASS from the checks alone turned a gate-failed run
    green in `log`/trend and flagged the honest entry inconsistent."""
    gate, _malformed = _strength_gate(entry)
    if outcomes is _OUTCOMES_UNSET:
        outcomes = _check_outcomes(entry)
    if outcomes is None:
        outcomes = _counts(entry)
    # Requirements coverage forces the verdict before the gate:
    # summarize verdicts PARTIAL (gate recorded beside it) when
    # every real check passes but a requirement is NOT PROVEN,
    # and not_proven > 0 never derives PASS -- including a
    # hand-edited entry whose requirement FAIL rows were
    # stripped so the surviving checks all pass, and a
    # counts-only entry (failed == 0 in the block says no real
    # check failed). A failed/invalid block is FAIL even when
    # the surviving check list passes.
    from .requirements import receipt_block_verdict
    req = entry.get("requirements")
    checks = entry.get("checks")
    if isinstance(checks, list) and checks:
        real = [c for c in checks if isinstance(c, dict)
                and c.get("type") != "requirement"]
        real_pass = bool(real) and all(
            c.get("status") == "pass" for c in real)
    elif isinstance(req, dict):
        real_pass = req.get("failed") == 0
    else:
        real_pass = False
    forced = receipt_block_verdict(req, real_pass)
    if forced is not None:
        return forced
    if gate is not None and not gate["passed"]:
        return "FAIL"
    if outcomes is None:
        return None
    passed, total = outcomes
    if total and passed == total:
        return "PASS"
    return "FAIL"


def _entry_verdict(entry: dict, outcomes=_OUTCOMES_UNSET) -> str:
    return _derived_verdict(entry, outcomes) \
        or _verdict_text(entry.get("verdict"))


def _percent(passed: int, total: int) -> int:
    if not total:
        return 0
    # round(100 * passed / total), half-to-even, exactly (integer
    # arithmetic: huge counts cannot overflow float division).
    quotient, remainder = divmod(100 * passed, total)
    if 2 * remainder > total or (
            2 * remainder == total and quotient % 2):
        quotient += 1
    return quotient


def _recomputed_score(entry: dict, outcomes=_OUTCOMES_UNSET):
    """Percent from a non-empty check list (detail wins over the
    counts summary when they disagree), else from sane counts.
    Zero-total evidence recomputes to None here; _score decides
    whether that is an honest 0 or unknown."""
    if outcomes is _OUTCOMES_UNSET:
        outcomes = _check_outcomes(entry)
    if outcomes is not None and outcomes[1] > 0:
        return _percent(*outcomes)
    counts = _counts(entry)
    if counts is not None and counts[1] > 0:
        return _percent(*counts)
    return None


def _strength(entry: dict):
    """Recorded proof_strength score (0-100 int), else None."""
    value = entry.get("proof_strength")
    if isinstance(value, int) and not isinstance(value, bool) \
            and 0 <= value <= 100:
        return value
    return None


def _version_text(entry: dict):
    """Recorded showproof_version when it is a sane string, else
    None. Absent is legacy; present-but-malformed (a container,
    empty, over-long) is _inconsistent's business, like a present
    receipt_version this build does not write. A merely different
    version is provenance to disclose, not a refusal: the schema
    contract is receipt_version, and strength scoring is the
    part that may not compare like-for-like across versions."""
    value = entry.get("showproof_version")
    if isinstance(value, str) and value and len(value) <= 64:
        return redact_text(value)
    return None


def _check_detail_inconsistent(entry: dict) -> bool:
    """True when a check's own detail contradicts its status.

    Receipt checks carry `passed`/`failures` beside `status`
    (history checks carry only type/name/status, so honest history
    never trips this). Flipping a failing check's status to "pass"
    while leaving passed=false and its failures list behind is the
    classic hand-edit; verdict/count recomputation reads only the
    status, so without this the forged PASS gated green in compare
    and trend alike. A non-list failures is malformed detail."""
    checks = entry.get("checks")
    if not isinstance(checks, list):
        return False
    for check in checks:
        if not isinstance(check, dict):
            continue
        status = check.get("status")
        is_pass = status == "pass" or (
            isinstance(status, str)
            and status.strip().lower() == "pass")
        if "passed" in check:
            passed = check["passed"]
            if not isinstance(passed, bool) or passed != is_pass:
                return True
        if "failures" in check:
            failures = check["failures"]
            if not isinstance(failures, list) \
                    or (is_pass and failures):
                return True
        if is_pass:
            # Evidence/detail left behind by a flipped status:
            # passed/failures were cleaned but the recorded exit
            # still contradicts the pass. Only unambiguous
            # signals count -- a bare non-zero exit_code can be
            # an honest expect_exit claim, so it needs the
            # recorded expectation beside it.
            evidence = check.get("evidence")
            if isinstance(evidence, dict):
                if "timed_out_after" in evidence \
                        or evidence.get("blocked") is True \
                        or evidence.get("executed") is False:
                    return True
                exit_code = evidence.get("exit_code")
                expected = evidence.get(
                    "expected_exit", evidence.get("expect_exit"))
                if isinstance(exit_code, int) \
                        and not isinstance(exit_code, bool) \
                        and isinstance(expected, int) \
                        and not isinstance(expected, bool) \
                        and exit_code != expected:
                    return True
            detail = check.get("detail")
            if isinstance(detail, str) and re.search(
                    r"\bexit(?: code)? [1-9]\d*\b"
                    r"|\bFAILED\b|\b[1-9]\d* tests? failed\b",
                    detail):
                return True
    return False


def _inconsistent(entry: dict, outcomes=_OUTCOMES_UNSET,
                  check_map=_OUTCOMES_UNSET) -> bool:
    """True when an entry's summaries contradict its own detail:
    verdict PASS over failing checks, score 100 at 0/1, counts that
    do not match the check list, impossible counts, a strength
    outside 0-100, a check whose passed/failures contradict its
    status, or a recorded check list too malformed to read (an
    absent list is legacy; a present-but-unreadable one -- checks
    null, non-dict items, container names -- is torn/forged and
    used to display as a clean PASS from the counts alone). Such
    an entry was hand-edited or torn; trend flags it and the
    regression gate refuses to trust the diff. Respelled
    verdict/status words and a present-but-unknown
    receipt_version count too -- compare already refuses both in
    a receipt, while trend normalised the respellings and ignored
    the version."""
    if "receipt_version" in entry and (
            type(entry.get("receipt_version")) is not int
            or entry.get("receipt_version") != RECEIPT_VERSION):
        return True
    if "showproof_version" in entry \
            and _version_text(entry) is None:
        return True
    if "verdict" in entry \
            and entry.get("verdict") not in ("PASS", "FAIL",
                                             "PARTIAL"):
        return True
    if "checks" in entry:
        if check_map is _OUTCOMES_UNSET:
            check_map = _check_map(entry)
        if check_map is None:
            return True
        if _check_detail_inconsistent(entry):
            return True
        checks = entry.get("checks")
        if isinstance(checks, list) and any(
                isinstance(check, dict)
                and check.get("status") not in (
                    "pass", "fail", "error")
                for check in checks):
            return True
    if outcomes is _OUTCOMES_UNSET:
        outcomes = _check_outcomes(entry)
    derived = _derived_verdict(entry, outcomes)
    raw = _scalar_text(entry.get("verdict")).strip().upper()
    if derived and raw in ("PASS", "FAIL", "PARTIAL") \
            and raw != derived:
        return True
    passed = _int_or_none(entry.get("passed"))
    total = _int_or_none(entry.get("total"))
    if passed is not None and total is not None \
            and (total < 0 or not 0 <= passed <= total):
        return True
    counts = _counts(entry)
    if counts is not None and outcomes is not None \
            and counts != outcomes:
        return True
    score = entry.get("score_percent")
    if score is not None:
        if not (isinstance(score, (int, float))
                and not isinstance(score, bool)
                and math.isfinite(score) and 0 <= score <= 100):
            return True
        recomputed = _score(entry, outcomes)
        if recomputed is not None and round(score) != recomputed:
            return True
    if "proof_strength" in entry and _strength(entry) is None:
        return True
    # Requirements block vs verdict/counts/checks/strength: a
    # PASS entry whose own block says not_proven > 0, counts
    # that do not sum, a status contradicting the counts, or
    # strength above the partial cap is hand-edited -- trend
    # flags it and the regression gate refuses it, exactly as
    # compare does for receipts.
    from .requirements import validate_receipt_block
    if validate_receipt_block(
            entry.get("requirements"),
            checks=entry.get("checks")
            if isinstance(entry.get("checks"), list) else None,
            strength_score=_strength(entry)) is not None:
        return True
    if _strength_gate(entry)[1]:
        return True
    if "claim_hash" in entry \
            and not _claim_hash_valid(entry.get("claim_hash")):
        # A present-but-malformed hash ("x", uppercase, padded)
        # is not a claim identity; treating it as one let a
        # changed task ride an identical forged hash past the
        # trend gate. Absent stays legacy/missing.
        return True
    if _chain_fields_broken(entry):
        return True
    return False


def _parse_checked_at(value):
    """checked_at as an aware datetime, else None. Only used to
    spot backdated/out-of-order runs in trend; unparseable legacy
    stamps are ignored, never fatal."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    from datetime import datetime, timezone
    text = value.strip()
    # A bare date is not a receipt stamp: fromisoformat reads it
    # as midnight UTC, inventing a time (and a timezone) the
    # receipt never recorded -- freshness/order then judge a
    # fabricated instant. Require a time component. Lowercase
    # "z" is valid ISO 8601 and other tools emit it.
    if "T" not in text and " " not in text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(
        tzinfo=timezone.utc)


def _display_counts(entry: dict, outcomes=_OUTCOMES_UNSET):
    """(passed, total) for display: recomputed from the check list
    when one was recorded, else the recorded counts, else
    (None, None). The verdict already derives from the checks; the
    counts beside it used to be the recorded summary, so a forged
    entry read "FAIL 2/2" (or, with a gate, an honest-looking
    "PASS 0/2") -- the numbers must tell the same story as the
    verdict. A present-but-unreadable check list is unknown, not
    the summary's word."""
    if outcomes is _OUTCOMES_UNSET:
        outcomes = _check_outcomes(entry)
    if outcomes is not None:
        return outcomes
    if "checks" in entry:
        return None, None
    counts = _counts(entry)
    return counts if counts is not None else (None, None)


def format_log(entries: list) -> str:
    """Recent verdicts, newest first, one per line."""
    if not entries:
        return ("No showproof history yet in this directory. Run "
                "`showproof check claim.json` here and the verdict "
                "lands in .showproof/history.jsonl (history is "
                "per working directory, not per claim).")
    # Forged/old entries are untrusted: bare env secrets and
    # cross-field repeats survive per-string redaction.
    entries = _scrub_untrusted_obj(entries)
    lines = []
    for entry in reversed(entries):
        if not isinstance(entry, dict):
            continue
        # Old entries may still carry absolute paths; display never
        # re-emits them even before the file itself is scrubbed.
        task = _display_text(
            redact_text(entry["task"])
            if isinstance(entry.get("task"), str) else entry.get("task"),
            "(no task stated)") or "(no task stated)"
        claim = _display_text(display_path(entry["claim"])
                              if isinstance(entry.get("claim"), str)
                              else entry.get("claim"))
        suffix = f"  ({claim})" if claim else ""
        gate, _malformed = _strength_gate(entry)
        if entry.get("mode") == "light":
            suffix += "  [light mode, not full proof]"
        if gate is not None and not gate["passed"]:
            # FAIL at n/n is otherwise unexplained in the log line.
            suffix += (f"  [strength gate FAILED: {gate['score']} "
                       f"< min {gate['min_strength']}]")
        passed, total = _display_counts(entry)
        lines.append(
            f"{_display_text(entry.get('checked_at'), '?', limit=64)}  "
            f"{_entry_verdict(entry):<4}  "
            f"{passed if passed is not None else '?'}"
            f"/{total if total is not None else '?'}  "
            f"{task}{suffix}")
    if not lines:
        return ("No showproof history yet in this directory. Run "
                "`showproof check claim.json` here and the verdict "
                "lands in .showproof/history.jsonl (history is "
                "per working directory, not per claim).")
    return "\n".join(lines)


# ------------------------------------------------------------- trend/diff
#
# A single green run is weak evidence: agents aim for green, checks get
# weakened or deleted to get there, and a check that passed yesterday
# can fail today without anyone noticing. The trend view answers the
# questions a reviewer actually asks of a history file: compared to
# last time, what regressed, what was fixed, what proof disappeared,
# did the claim itself change, and what keeps flip-flopping?

_SPARK = "▁▂▃▄▅▆▇█"


def _score(entry: dict, outcomes=_OUTCOMES_UNSET):
    """Score percent, recomputed from the check list (else counts)
    whenever either was recorded; the stored score_percent is only
    a fallback for entries with neither. A forged score_percent of
    100 over 0/1 checks must not display as a clean 100, and
    out-of-range/non-finite stored scores are corrupt, not clamped
    (NaN/Infinity must not crash round() either)."""
    if outcomes is _OUTCOMES_UNSET:
        outcomes = _check_outcomes(entry)
    recomputed = _recomputed_score(entry, outcomes)
    if recomputed is not None:
        return recomputed
    score = entry.get("score_percent")
    score_valid = (isinstance(score, (int, float))
                   and not isinstance(score, bool)
                   and math.isfinite(score) and 0 <= score <= 100)
    if outcomes == (0, 0) or _counts(entry) == (0, 0):
        # A recorded run with no checks scores 0 -- unless the
        # counts are impossible or the stored score is corrupt,
        # in which case it is unknown, not a clean number. A
        # forged stored 100 over 0/0 still reads 0.
        passed = _int_or_none(entry.get("passed"))
        total = _int_or_none(entry.get("total"))
        if passed is not None and total is not None \
                and (total < 0 or not 0 <= passed <= total):
            return None
        if score is not None and not score_valid:
            return None
        return 0
    if score_valid:
        return round(score)
    return None


def _check_map(entry: dict) -> dict:
    """{(type, name, occurrence): status} for one entry.

    Occurrence disambiguates checks that share a type+name, so two
    "tests pass" command checks diff against themselves, not each
    other. A missing/malformed check list yields None ("unknown"),
    not {}: diffing a real run against an entry whose checks were
    never recorded (old format, torn write) would report every
    check as REMOVED and trip the weakened-proof gate on bookkeeping
    damage instead of on proof actually shrinking. An empty list is
    a real recorded run with no checks and diffs as {}.
    """
    checks = entry.get("checks")
    if not isinstance(checks, list):
        return None
    out, seen = {}, {}
    for check in checks:
        if not isinstance(check, dict):
            return None
        raw_type = check.get("type")
        raw_name = check.get("name")
        type_ = raw_type if isinstance(raw_type, str) \
            else _scalar_text(raw_type)
        name = raw_name if isinstance(raw_name, str) \
            else _scalar_text(raw_name)
        if (raw_type not in (None, "") and not type_) \
                or (raw_name not in (None, "") and not name):
            # Container/huge-scalar type or name: the check cannot be
            # identified reliably (str() of it could be enormous or
            # recursive), so the whole list is unknown.
            return None
        key = (type_ or "check", name or type_ or "check")
        occurrence = seen.get(key, 0)
        seen[key] = occurrence + 1
        status = check.get("status")
        if status in ("pass", "fail", "error"):
            out[key + (occurrence,)] = status
        elif isinstance(status, str) and status.strip():
            out[key + (occurrence,)] = status.strip().lower()
        else:
            out[key + (occurrence,)] = "error"
    return out


def _check_label(key: tuple) -> dict:
    type_, name, occurrence = key
    label = {"type": _display_type({"type": type_}),
             "name": redact_text(name) if isinstance(name, str) else name}
    if occurrence:
        label["occurrence"] = occurrence + 1
    return label


def select_trend_entries(entries: list, claim: str | None = None,
                         limit: int | None = None) -> list:
    """Entries for one claim, oldest-first, last `limit` of them.

    Without `claim`, the claim of the most recent entry wins: a trend
    mixing different claims would diff unrelated proof against itself.
    Matching is on the claim's display form (see _claim_key), so an
    absolute path, its cwd-relative form, and a pre-redaction
    absolute history entry all select the same runs.
    """
    _validate_limit(limit)
    entries = _dict_entries(entries)
    if claim is None and entries:
        claim = _claim_of(entries[-1])
    key_cache: dict = {}
    wanted_key = _claim_key_cached(claim or "", key_cache)
    selected = [e for e in entries
                if _claim_key_cached(_claim_of(e), key_cache)
                == wanted_key]
    if limit is not None and limit >= 0:
        selected = selected[-limit:] if limit else []
    return selected


def _dict_entries(entries) -> list:
    if entries is None:
        return []
    try:
        return [e for e in entries if isinstance(e, dict)]
    except TypeError:
        return []


def _entry_summary(entry: dict, outcomes=_OUTCOMES_UNSET,
                   check_map=_OUTCOMES_UNSET) -> dict:
    """Latest/previous block with corrupt fields normalised, so the
    JSON report never re-emits a container verdict, a several-
    thousand-digit count (json.dumps would raise), or a non-string
    hash."""
    passed, total = _display_counts(entry, outcomes)
    gate, _malformed = _strength_gate(entry)
    summary = {
        "checked_at": _scalar_text(entry.get("checked_at")) or None,
        "verdict": _entry_verdict(entry, outcomes),
        "proof_strength": _strength(entry),
        "inconsistent": _inconsistent(entry, outcomes, check_map),
        "passed": passed if passed is not None
        and abs(passed) < 10 ** 18 else None,
        "total": total if total is not None
        and abs(total) < 10 ** 18 else None,
        "score_percent": _score(entry, outcomes),
        "claim_hash": entry.get("claim_hash")
        if _claim_hash_valid(entry.get("claim_hash")) else None,
        "showproof_version": _version_text(entry),
    }
    if gate is not None:
        summary["strength_gate"] = gate
    return summary


def _summary_strength(summary: dict):
    """Effective strength of an _entry_summary: the recorded
    proof_strength, else the strength gate's score."""
    if summary.get("proof_strength") is not None:
        return summary["proof_strength"]
    gate = summary.get("strength_gate")
    return gate["score"] if gate is not None else None


def analyze_trend(entries: list) -> dict:
    """Diff/trend report for one claim's entries (oldest-first).

    Pure function over history dicts, so it works on entries read from
    any history file. `regressed` / `weakened` are the gate signals:
    a check that passed last run and does not pass now, or a check
    that existed last run and is gone now (proof got smaller -- the
    classic way an agent turns red green without fixing anything).
    """
    # Untrusted entries: scrub bare env/cross-field secrets
    # before any field is derived for display.
    entries = _scrub_untrusted_obj(_dict_entries(entries))
    report = {
        "claim": display_path(_claim_of(entries[-1])) if entries else "",
        "task": redact_text(_scalar_text(entries[-1].get("task")))
        if entries else "",
        "runs": len(entries),
        "first_checked_at": _scalar_text(entries[0].get("checked_at"))
        or None if entries else None,
        "last_checked_at": _scalar_text(entries[-1].get("checked_at"))
        or None if entries else None,
        "verdicts": [],
        "scores": [],
        "pass_rate_percent": None,
        "current_streak": None,
        "latest": None,
        "previous": None,
        "score_delta": None,
        "strength_delta": None,
        "strength_dropped": False,
        # Previous run recorded a strength, latest records none
        # anywhere: stripping proof_strength (and the gate) used
        # to evade both the drop and gate-lowering checks.
        "strength_missing": False,
        # Previous run was judged by a strength bar the latest run
        # lowered/removed and would have failed: green by moving
        # the bar, not by strengthening the proof.
        "strength_gate_lowered": False,
        "claim_changed": False,
        "claim_hash_missing": False,
        # Both runs recorded a showproof_version and they differ:
        # strength scoring may have moved with the tool, so a
        # strength delta across the upgrade is disclosed, not
        # silently read as the claim asserting less (the gate
        # still judges the delta; receipt_version is the schema
        # refusal, this is provenance).
        "showproof_version_changed": False,
        # Entries whose summaries contradict their check list
        # (hand-edited PASS/score), and whether checked_at goes
        # backwards in file order (backdated/reordered runs).
        "inconsistent_entries": 0,
        "inconsistent": False,
        "timestamps_out_of_order": False,
        # Either side of the diff has no parseable checked_at.
        # File order is still the order evidence here (unlike
        # compare, where the stamps are all a file pair carries),
        # so this warns rather than refusing the gate -- but a
        # machine consumer must be able to see the stamp is gone
        # instead of reading a clean report.
        "timestamps_missing": False,
        # Latest run stamped >48h ahead of now: a freshness claim
        # that cannot be true yet (clock skew beyond timezone
        # offsets, or a forged stamp making a stale PASS read as
        # fresh forever). The gate refuses it; see cli cmd_log.
        "latest_in_future": False,
        "regressions": [],
        "fixes": [],
        "added_checks": [],
        "removed_checks": [],
        "still_failing": [],
        "flaky_checks": [],
        "regressed": False,
        "weakened": False,
        # False when either side of the diff has no recorded check
        # list: regressions/removed are then unknown, not empty.
        "check_diff_available": False,
    }
    if not entries:
        return report
    # One pass over each entry's check list: verdict, score and
    # inconsistency each used to rescan it (5 _check_outcomes
    # scans per entry, plus _check_map for flakiness), so a
    # 100k-entry trend paid ~6x the necessary status walks.
    # _check_map's statuses already carry the outcomes; only a
    # malformed/unidentifiable list falls back to a direct scan.
    # Flaky state is O(distinct checks), not a bool per
    # appearance (entries x checks).
    verdicts, scores, inconsistent_flags = [], [], []
    appearances: dict = {}
    last_maps: list = []
    last_outcomes: list = []
    for entry in entries:
        check_map = _check_map(entry)
        if check_map is None:
            outcomes = _check_outcomes(entry)
        else:
            outcomes = (sum(1 for status in check_map.values()
                            if status == "pass"), len(check_map))
            for key, status in check_map.items():
                state = appearances.get(key)
                passed_now = status == "pass"
                if state is None:
                    appearances[key] = [passed_now, 0, 1,
                                        int(passed_now)]
                else:
                    if state[0] != passed_now:
                        state[1] += 1
                    state[0] = passed_now
                    state[2] += 1
                    state[3] += int(passed_now)
        verdicts.append(_entry_verdict(entry, outcomes))
        scores.append(_score(entry, outcomes))
        inconsistent_flags.append(
            _inconsistent(entry, outcomes, check_map))
        last_maps = (last_maps + [check_map])[-2:]
        last_outcomes = (last_outcomes + [outcomes])[-2:]
    report["verdicts"] = verdicts
    report["scores"] = scores
    report["inconsistent_entries"] = sum(inconsistent_flags)
    report["inconsistent"] = any(inconsistent_flags[-2:])
    stamps = [s for s in (_parse_checked_at(e.get("checked_at"))
                          for e in entries) if s is not None]
    report["timestamps_out_of_order"] = any(
        b < a for a, b in zip(stamps, stamps[1:]))
    report["timestamps_missing"] = any(
        _parse_checked_at(e.get("checked_at")) is None
        for e in entries[-2:])
    latest_stamp = _parse_checked_at(entries[-1].get("checked_at"))
    if latest_stamp is not None:
        from datetime import datetime, timedelta, timezone
        report["latest_in_future"] = latest_stamp > \
            datetime.now(timezone.utc) + timedelta(hours=48)
    passes = sum(1 for v in report["verdicts"] if v == "PASS")
    report["pass_rate_percent"] = round(100 * passes / len(entries))
    streak_verdict = report["verdicts"][-1]
    streak = 0
    for verdict in reversed(report["verdicts"]):
        if verdict != streak_verdict:
            break
        streak += 1
    report["current_streak"] = {"verdict": streak_verdict, "runs": streak}
    latest = entries[-1]
    report["latest"] = _entry_summary(
        latest, last_outcomes[-1], last_maps[-1])
    # Flaky: status flips at least twice across consecutive
    # appearances (pass -> fail -> pass), tracked in the pass
    # above; a check absent from a run neither flips nor resets.
    for key in sorted(appearances):
        _last, flips, runs, passes_count = appearances[key]
        if flips >= 2:
            report["flaky_checks"].append({
                **_check_label(key), "flips": flips,
                "runs": runs,
                "pass_rate_percent": round(
                    100 * passes_count / runs),
            })
    if len(entries) < 2:
        return report
    previous = entries[-2]
    report["previous"] = _entry_summary(
        previous, last_outcomes[0], last_maps[0])
    if report["latest"]["score_percent"] is not None \
            and report["previous"]["score_percent"] is not None:
        report["score_delta"] = (report["latest"]["score_percent"]
                                 - report["previous"]["score_percent"])
    # The check that judges the work changed between runs: say so,
    # because a diff across two different claims is not like-for-like.
    latest_hash = report["latest"]["claim_hash"]
    previous_hash = report["previous"]["claim_hash"]
    report["claim_changed"] = bool(
        latest_hash and previous_hash and latest_hash != previous_hash)
    report["claim_hash_missing"] = not (latest_hash and previous_hash)
    latest_version = report["latest"].get("showproof_version")
    previous_version = report["previous"].get("showproof_version")
    report["showproof_version_changed"] = bool(
        latest_version and previous_version
        and latest_version != previous_version)
    # Effective strength: recorded score, else the gate's score.
    # A run that kept its gate but lost proof_strength still
    # states its strength there; reading only proof_strength let
    # a 90 -> gate-only-50 drop diff as "unknown" and gate green.
    latest_strength = _summary_strength(report["latest"])
    previous_strength = _summary_strength(report["previous"])
    if latest_strength is not None and previous_strength is not None:
        report["strength_delta"] = latest_strength - previous_strength
        # Same check names, softer assertions: proof got weaker
        # even though no check was removed. That is a weakened
        # gate signal, not a harmless claim edit.
        report["strength_dropped"] = report["strength_delta"] < 0
    report["strength_missing"] = previous_strength is not None \
        and latest_strength is None
    previous_gate = report["previous"].get("strength_gate")
    latest_gate = report["latest"].get("strength_gate")
    if previous_gate is not None and latest_strength is not None:
        latest_min = latest_gate["min_strength"] \
            if latest_gate is not None else 0
        report["strength_gate_lowered"] = bool(
            latest_min < previous_gate["min_strength"]
            and latest_strength < previous_gate["min_strength"])
    before, after = last_maps
    if before is None or after is None:
        # One side never recorded its checks: the diff is unknown.
        # Reporting every check as removed/added would manufacture a
        # weakened/regressed gate signal out of bookkeeping damage.
        return report
    report["check_diff_available"] = True
    for key in sorted(set(before) | set(after)):
        label = _check_label(key)
        if key not in before:
            report["added_checks"].append({**label, "status": after[key]})
        elif key not in after:
            report["removed_checks"].append(
                {**label, "was": before[key]})
        elif before[key] == "pass" and after[key] != "pass":
            report["regressions"].append(
                {**label, "from": before[key], "to": after[key]})
        elif before[key] != "pass" and after[key] == "pass":
            report["fixes"].append(
                {**label, "from": before[key], "to": after[key]})
        elif after[key] != "pass":
            report["still_failing"].append({**label, "status": after[key]})
    report["regressed"] = bool(report["regressions"])
    report["weakened"] = bool(report["removed_checks"])
    return report


def _sparkline(scores: list) -> str:
    return "".join(
        "?" if not isinstance(score, int) or isinstance(score, bool)
        else _SPARK[max(0, min(7, score * 8 // 101))]
        for score in scores)


def _label_text(check: dict) -> str:
    suffix = f" #{check['occurrence']}" if check.get("occurrence") else ""
    return (f"{_display_text(check.get('name'), 'check')} "
            f"({_display_text(check.get('type'), 'check', limit=64)})"
            f"{suffix}")


def _count_text(value) -> str:
    return str(value) if isinstance(value, int) \
        and not isinstance(value, bool) and abs(value) < 10 ** 18 else "?"


def _status_text(value) -> str:
    return _display_text(value, "error", limit=32) or "error"


def format_trend(report: dict) -> str:
    """Human-readable trend/diff block for `showproof log --trend`."""
    report = _scrub_untrusted_obj(report)
    if not report.get("runs"):
        return ("No showproof history yet in this directory. Run "
                "`showproof check claim.json` here and the verdict "
                "lands in .showproof/history.jsonl (history is "
                "per working directory, not per claim).")
    claim = _display_text(display_path(report["claim"])
                          if isinstance(report.get("claim"), str)
                          else report.get("claim")) \
        or "(no claim path recorded)"
    task = _display_text(redact_text(report["task"])
                         if isinstance(report.get("task"), str)
                         else report.get("task")) or "(no task stated)"
    lines = [f"Trend: {task}  ({claim})",
             f"  runs: {report['runs']}  "
             f"pass rate: {report['pass_rate_percent']}%  "
             f"streak: {_verdict_text(report['current_streak']['verdict'])} x"
             f"{report['current_streak']['runs']}"]
    scores = report["scores"]
    shown = " ".join(
        str(s) if isinstance(s, int) and not isinstance(s, bool)
        and abs(s) < 10 ** 18 else "?" for s in scores)
    # "scores" read as proof strength (the other 0-100 in every
    # receipt); these are per-run checks-passed percentages.
    lines.append(f"  checks passed %: {_sparkline(scores)}  "
                 f"({shown})")
    if report.get("inconsistent"):
        lines.append("  ! a recent history entry contradicts its "
                     "own check list (verdict/score/counts hand-edited "
                     "or torn); verdicts above are recomputed from "
                     "the checks")
    if report.get("timestamps_out_of_order"):
        lines.append("  ! checked_at goes backwards in file order "
                     "(backdated or reordered runs)")
    if report.get("timestamps_missing"):
        lines.append("  ! a recent run has no parseable checked_at "
                     "(its freshness cannot be told; file order "
                     "still orders the diff)")
    if report.get("latest_in_future"):
        lines.append("  ! latest checked_at is in the future "
                     "(clock skew or a forged stamp): its freshness "
                     "cannot be trusted")
    latest, previous = report["latest"], report["previous"]
    latest_gate = (latest or {}).get("strength_gate")
    if latest_gate is not None and not latest_gate["passed"]:
        lines.append(
            f"  ! latest run failed its strength gate "
            f"({latest_gate['score']} < min "
            f"{latest_gate['min_strength']}): FAIL even though "
            "the checks may all pass")
    if previous is None:
        lines.append(f"  latest: {_verdict_text(latest['verdict'])} "
                     f"{_count_text(latest['passed'])}/"
                     f"{_count_text(latest['total'])} at "
                     f"{_display_text(latest['checked_at'], '?', limit=64)}"
                     " -- no previous run of this "
                     "claim to compare against")
    else:
        delta = report["score_delta"]
        delta_text = "" if delta is None else f" ({delta:+d} pts)"
        lines.append(
            f"  latest: {_verdict_text(latest['verdict'])} "
            f"{_count_text(latest['passed'])}/"
            f"{_count_text(latest['total'])} at "
            f"{_display_text(latest['checked_at'], '?', limit=64)}"
            f"{delta_text} vs previous "
            f"{_verdict_text(previous['verdict'])} "
            f"{_count_text(previous['passed'])}/"
            f"{_count_text(previous['total'])} at "
            f"{_display_text(previous['checked_at'], '?', limit=64)}")
        if report["claim_changed"]:
            lines.append("  ! claim changed since previous run "
                         "(claim hash differs): the diff below compares "
                         "two different claims")
        if report.get("showproof_version_changed"):
            lines.append(
                "  ! showproof version changed since previous run "
                f"({_display_text(previous.get('showproof_version'), '?', limit=64)}"
                " -> "
                f"{_display_text(latest.get('showproof_version'), '?', limit=64)}"
                "): proof-strength scoring may have moved with "
                "the tool")
        if report.get("strength_dropped"):
            lines.append(
                f"  ! proof strength dropped "
                f"{_summary_strength(report['previous'])} -> "
                f"{_summary_strength(report['latest'])}: the claim "
                "asserts less than it did")
        if report.get("strength_missing"):
            lines.append(
                "  ! the previous run recorded proof strength and "
                "the latest records none: a strength drop or "
                "lowered gate cannot be ruled out")
        if report.get("strength_gate_lowered"):
            lines.append(
                "  ! the strength gate was lowered or removed "
                "since the previous run and the latest proof "
                "would have failed the old bar")
        for check in report["regressions"]:
            lines.append(f"  REGRESSED: {_label_text(check)} "
                         f"{_status_text(check['from'])} -> "
                         f"{_status_text(check['to'])}")
        for check in report["removed_checks"]:
            lines.append(f"  REMOVED: {_label_text(check)} was "
                         f"{check['was']} -- proof got smaller")
        for check in report["fixes"]:
            lines.append(f"  FIXED: {_label_text(check)} "
                         f"{_status_text(check['from'])} -> "
                         f"{_status_text(check['to'])}")
        for check in report["added_checks"]:
            lines.append(f"  ADDED: {_label_text(check)} "
                         f"now {_status_text(check['status'])}")
        for check in report["still_failing"]:
            lines.append(f"  STILL FAILING: {_label_text(check)} "
                         f"({_status_text(check['status'])})")
        if not report.get("check_diff_available", True):
            lines.append("  check diff unavailable: one of the runs "
                         "has no recorded check list (old or corrupt "
                         "history entry)")
        elif not any(report[k] for k in ("regressions", "removed_checks",
                                         "fixes", "added_checks",
                                         "still_failing")):
            lines.append("  no check changes vs previous run")
    for check in report["flaky_checks"]:
        lines.append(f"  FLAKY: {_label_text(check)} flipped "
                     f"{check['flips']}x over {check['runs']} runs "
                     f"(pass rate {check['pass_rate_percent']}%)")
    return "\n".join(lines)
