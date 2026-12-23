"""Locked provided inputs: hash before work, FAIL if they move.

The provided-input sha256 pin already in a claim proves the input
still matches a hash -- but the hash lives in the claim, which the
worker writes after the work. An agent that overwrote the seed
data can pin the overwritten bytes and the pin passes; only a
reviewer diffing the claim against an earlier version sees it.

`showproof lock-inputs` closes the timing half: run BEFORE the
work, it hashes each provided input into a manifest whose default
home is outside the project (the per-user state directory, or
wherever SHOWPROOF_INPUT_LOCK / --manifest points -- ideally a
place the worker cannot write: another user's directory, a
read-only mount, a CI secret file). The manifest is written
read-only and refuses to be overwritten without --force, so
re-locking after an edit is a loud, explicit act, never a silent
refresh. The claim then references the manifest by environment
variable name plus the manifest's own sha256 (`input_lock`), so
editing the manifest to match tampered inputs breaks the pinned
digest; a reviewer/CI can also set SHOWPROOF_INPUT_LOCK (and
SHOWPROOF_INPUT_LOCK_SHA256) in the environment, which enforces
the lock even if the claim drops the field entirely -- the claim
cannot vote the lock away.

Trust boundary, honestly: this is a receipt, not a sandbox. A
worker running as the same user with write access to the manifest
directory AND the claim can re-lock, re-pin, and pass; read-only
mode and the outside-project default raise the cost and make the
tamper visible (a changed manifest digest, a --force re-lock, a
claim diff), they do not make it impossible. The lock is a real
boundary only when the manifest (or its digest, via the
environment) is held somewhere the worker cannot write. Two
named limits: a mutate-and-restore that returns the exact bytes
before the after-checks verification is invisible to a content
hash (strict identity catches a replacement file, not an
in-place restore), and removing SHOWPROOF_INPUT_LOCK from the
checker environment removes an environment-only lock -- the
reviewer/CI must set both environment variables in the checker
process itself, and the claim snippet (manifest_env + pinned
digest) is what makes a missing variable FAIL instead. What it
always catches: accidental overwrites, a tool quietly rewriting
its input, a command check mutating the seed mid-run and leaving
it changed, and any edit/delete/replace/symlink-swap of a locked
input when the manifest itself was not also rewritten.

Runner-enforced form (`lock-inputs --read-only`, for an eval/CI
runner that locks inputs+tests before the agent starts): the
runner also chmods each locked file and every containing
directory below the project root read-only, pins strict identity
(dev+inode+ctime, taken after the chmod), and records each locked
directory's entry list. Verification then FAILs not only on
edited/deleted/replaced inputs but on a file or directory made
writable again, and on entries added to or removed from a locked
directory (a planted `tests/conftest.py` is test tampering, not a
new test -- write new tests outside the locked tree). Read-only
mode stops naive writes and accidents; it is not a sandbox
against the same user, who can chmod back -- but chmod, edit,
restore-the-bytes, chmod-back still moves ctime, so the strict
identity pin FAILs it. The boundary is real only when the
manifest/digest is held outside the worker's write reach (the
eval harness keeps both in the runner process) or the worker
runs as another user. `lock-inputs --unlock` verifies, then
restores the recorded modes so the runner can clean up; unlock
ends the lock, it never launders a tamper (a failed verify still
exits 1 after restoring).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time

ENV_MANIFEST = "SHOWPROOF_INPUT_LOCK"
ENV_DIGEST = "SHOWPROOF_INPUT_LOCK_SHA256"

_MANIFEST_KIND = "showproof-input-lock"
_MANIFEST_VERSION = 1
_MAX_MANIFEST_BYTES = 16 * 1024 * 1024
_MAX_LOCKED_INPUTS = 10000
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
# A claim may only name the lock's own environment variables:
# an arbitrary name would let an untrusted claim point the
# verifier at any variable in its environment (a credential
# file path, HOME, ...) and leak that variable's value shape
# (basename, readability) into the receipt. The digest variable
# itself is reserved and may not double as the manifest path.
_MANIFEST_ENV_RE = re.compile(
    r"^SHOWPROOF_INPUT_LOCK(?:_(?!SHA256$)[A-Z0-9]+)*$")
_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]|^\\\\")
# Control/bidi characters have no business in a path that will be
# printed in verdicts and receipts (same set claim metadata
# rejects); a locked path carrying them could forge log lines.
_UNSAFE_PATH_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b\u200e\u200f"
    "\u2028\u2029\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff"
    "\ufff9-\ufffb\U000e0001\U000e0020-\U000e007f]")


class InputLockError(ValueError):
    """Locking cannot proceed (bad input, manifest exists, ...)."""


def _valid_manifest_env(name) -> bool:
    return isinstance(name, str) \
        and _MANIFEST_ENV_RE.match(name) is not None


def _norm_rel(path: str) -> str:
    """Lexical POSIX normalization of a relative path, keeping
    leading ../ segments (an input may live beside the project)."""
    parts = []
    for part in path.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            else:
                parts.append(part)
        else:
            parts.append(part)
    return "/".join(parts)


def _path_problem(path) -> str | None:
    if not isinstance(path, str) or not path.strip():
        return "must be a non-empty relative path string"
    if _UNSAFE_PATH_RE.search(path):
        return "must not contain control or bidi characters"
    if os.path.isabs(path) or _WIN_ABS_RE.match(path):
        return ("must be relative to the project (an absolute "
                "path leaks the machine layout into the claim/"
                "manifest and breaks on another checkout)")
    if not _norm_rel(path):
        return "must name a file, not the project directory"
    return None


def validate_claim_lock(value, source: str = "<claim>") -> dict:
    """Validate/normalize a claim's top-level `input_lock`.

    Exactly one manifest reference (a path, or the NAME of an
    environment variable holding the path -- the path itself,
    often outside the project, never has to enter the claim),
    the manifest's sha256 pinned, and optionally the locked
    input paths (not hashes: the manifest holds those) so static
    strength/lint can credit the pin and verify can catch a
    claim whose list shrank after locking."""
    where = f"{source}: 'input_lock'"
    if value is None:
        raise InputLockError(
            f"{where} is present but null; omit it instead of "
            f"leaving an empty value that silently drops the "
            f"input lock")
    if not isinstance(value, dict):
        raise InputLockError(
            f"{where} must be an object like {{\"manifest_env\": "
            f"\"{ENV_MANIFEST}\", \"manifest_sha256\": \"<64 hex>\", "
            f"\"inputs\": [\"data/orders.csv\"]}} (write it with "
            f"`showproof lock-inputs` before the work)")
    unknown = set(value) - {"manifest", "manifest_env",
                            "manifest_sha256", "inputs"}
    if unknown:
        raise InputLockError(
            f"{where}: unknown field(s): "
            f"{', '.join(sorted(map(str, unknown))[:10])}; valid: "
            f"manifest, manifest_env, manifest_sha256, inputs")
    has_path = "manifest" in value
    has_env = "manifest_env" in value
    if has_path == has_env:
        raise InputLockError(
            f"{where} needs exactly one of 'manifest' (path) or "
            f"'manifest_env' (name of the environment variable "
            f"holding the manifest path)")
    out = {}
    if has_path:
        manifest = value["manifest"]
        if not isinstance(manifest, str) or not manifest.strip() \
                or _UNSAFE_PATH_RE.search(manifest):
            raise InputLockError(
                f"{where}.manifest must be a non-empty path "
                f"string without control characters")
        out["manifest"] = manifest
    else:
        env_name = value["manifest_env"]
        if not _valid_manifest_env(env_name):
            # Never echo the supplied name: it is claim-chosen
            # text probing the verifier's environment.
            raise InputLockError(
                f"{where}.manifest_env must be {ENV_MANIFEST} "
                f"(or a {ENV_MANIFEST}_<SUFFIX> variable); a "
                f"claim may not name arbitrary environment "
                f"variables for the verifier to read")
        out["manifest_env"] = env_name
    digest = value.get("manifest_sha256")
    if not isinstance(digest, str) or not _SHA256_RE.match(digest):
        raise InputLockError(
            f"{where}.manifest_sha256 must be the manifest's "
            f"64-hex sha256 (printed by `showproof lock-inputs`); "
            f"without it, editing the manifest to match tampered "
            f"inputs would pass")
    out["manifest_sha256"] = digest.lower()
    if "inputs" in value:
        inputs = value["inputs"]
        if not isinstance(inputs, list) or not inputs:
            raise InputLockError(
                f"{where}.inputs must be a non-empty list of the "
                f"locked input paths")
        if len(inputs) > _MAX_LOCKED_INPUTS:
            raise InputLockError(
                f"{where}.inputs lists {len(inputs)} paths, over "
                f"the {_MAX_LOCKED_INPUTS} cap")
        normalized = []
        seen = set()
        for entry in inputs:
            problem = _path_problem(entry)
            if problem:
                raise InputLockError(
                    f"{where}.inputs entry {entry!r} {problem}")
            norm = _norm_rel(entry)
            key = os.path.normcase(norm)
            if key in seen:
                raise InputLockError(
                    f"{where}.inputs lists {norm!r} twice")
            seen.add(key)
            normalized.append(norm)
        out["inputs"] = normalized
    return out


def claim_lock_of(claim):
    """The input_lock of a Claim object or claim dict, or None.
    Unvalidated dicts (strength/lint static passes) are read
    defensively: only a dict with a dict-shaped lock counts."""
    if isinstance(claim, dict):
        lock = claim.get("input_lock")
    else:
        lock = getattr(claim, "input_lock", None)
    return lock if isinstance(lock, dict) else None


def default_manifest_path(base_dir: str, environ=None) -> str:
    """Where the manifest lives when nobody named a path: the
    SHOWPROOF_INPUT_LOCK environment variable if set, else the
    per-user state directory keyed by the project path -- outside
    the project tree the worker writes in, by construction."""
    environ = os.environ if environ is None else environ
    env_path = environ.get(ENV_MANIFEST)
    if env_path:
        return env_path
    state = environ.get("XDG_STATE_HOME")
    if not state:
        if os.name == "nt":
            state = environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        else:
            state = os.path.join(os.path.expanduser("~"),
                                 ".local", "state")
    key = hashlib.sha256(
        os.path.realpath(base_dir).encode("utf-8")).hexdigest()[:16]
    return os.path.join(state, "showproof", "input-locks",
                        f"{key}.json")


def _symlink_component(base_dir: str, rel: str) -> str | None:
    """First symlink component of base/rel below the base itself,
    or None. A locked data/orders.csv whose data/ is later swapped
    for a symlink to a pristine copy elsewhere must FAIL even
    though the bytes match: the project no longer holds the input
    that was locked. Components above/at the base are not judged
    (a symlinked /tmp or home directory is the machine's layout,
    not the worker's move); locking through a symlinked directory
    inside the project is refused for the same reason -- lock the
    real path instead."""
    current = os.path.abspath(base_dir)
    seen = []
    for part in rel.split("/"):
        if part == "..":
            current = os.path.dirname(current)
            seen.append(part)
            continue
        current = os.path.join(current, part)
        seen.append(part)
        try:
            mode = os.lstat(current).st_mode
        except OSError:
            return None  # missing: the hash step reports it
        if stat.S_ISLNK(mode):
            return "/".join(seen)
    return None


def _hash_locked_file_once(base_dir: str, rel: str) -> dict:
    """Hash one input without following links, or raise
    InputLockError naming why it cannot be locked/verified.
    The file is opened O_NOFOLLOW and re-stat'ed after hashing:
    a swap mid-hash must not produce a digest of bytes that were
    never one file."""
    link = _symlink_component(base_dir, rel)
    if link is not None:
        raise InputLockError(
            f"{rel}: path component {link} is a symlink; a "
            f"locked input must be the real file in place, not "
            f"a link that can be repointed (lock the target "
            f"path directly if the link is intended)")
    path = os.path.join(base_dir, *rel.split("/"))
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        raise InputLockError(f"{rel}: missing (deleted or never "
                             f"existed)") from None
    except OSError as exc:
        raise InputLockError(f"{rel}: cannot stat: {exc}") from None
    if stat.S_ISLNK(before.st_mode):
        raise InputLockError(f"{rel}: is a symlink, not the "
                             f"locked regular file")
    if not stat.S_ISREG(before.st_mode):
        raise InputLockError(f"{rel}: not a regular file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) \
        | getattr(os, "O_NOFOLLOW", 0)
    # O_NOATIME where allowed: a first read of a freshly written
    # input updates atime (relatime), which moves ctime under
    # the hash and would false-report "changed while hashed"
    # for a file nobody touched. Fall back when not permitted
    # (not the owner); the ctime check still guards that path.
    try:
        fd = os.open(path, flags | getattr(os, "O_NOATIME", 0))
    except PermissionError:
        try:
            fd = os.open(path, flags)
        except OSError as exc:
            raise InputLockError(
                f"{rel}: cannot open: {exc}") from None
    except OSError as exc:
        raise InputLockError(f"{rel}: cannot open: {exc}") from None
    digest = hashlib.sha256()
    total = 0
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev,
                                              before.st_ino):
            raise InputLockError(
                f"{rel}: changed while being hashed (swapped "
                f"between stat and open)")
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
        after = os.fstat(fd)
    finally:
        os.close(fd)
    # ctime_ns too: a mutate-and-restore during the read can
    # return size and mtime to their old values (utime), but it
    # cannot restore ctime -- any content/metadata move under
    # the read is a different file state than the one hashed.
    if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (
            before.st_size, before.st_mtime_ns,
            before.st_ctime_ns) or total != before.st_size:
        raise InputLockError(
            f"{rel}: changed while being hashed (size/mtime/"
            f"ctime moved under the read)")
    try:
        final = os.lstat(path)
    except OSError:
        raise InputLockError(f"{rel}: deleted while being "
                             f"hashed") from None
    if (final.st_dev, final.st_ino, final.st_size,
            final.st_mtime_ns, final.st_ctime_ns) != (
            before.st_dev, before.st_ino, before.st_size,
            before.st_mtime_ns, before.st_ctime_ns) \
            or stat.S_ISLNK(final.st_mode):
        raise InputLockError(
            f"{rel}: replaced while being hashed")
    # Re-walk the components: a directory swapped for a symlink
    # to the same real directory mid-hash leaves dev/ino/size/
    # times identical, so only the component check sees that
    # the path no longer reaches the file directly.
    link = _symlink_component(base_dir, rel)
    if link is not None:
        raise InputLockError(
            f"{rel}: path component {link} became a symlink "
            f"while being hashed")
    return {"path": rel, "sha256": digest.hexdigest(),
            "bytes": total, "_dev": before.st_dev,
            "_ino": before.st_ino,
            "_ctime_ns": before.st_ctime_ns,
            "_mode": stat.S_IMODE(before.st_mode)}


def _hash_locked_file(base_dir: str, rel: str) -> dict:
    """Hash one input, waiting out late-settling ctime first.

    Overlay/metacopy filesystems advance a freshly written
    file's ctime for microseconds after creation, so hashing
    immediately can false-report "changed while being hashed"
    for a file nobody touched (~1 in 5 locks on such a mount).
    When the ctime is very recent, wait until it is stable
    across polls (bounded), then run the strict single pass:
    a mutation during that read still moves ctime and fails,
    exactly as before. Old files skip the wait entirely."""
    path = os.path.join(base_dir, *rel.split("/"))
    try:
        prev = os.lstat(path)
    except OSError:
        prev = None  # the strict pass reports missing/unreadable
    if prev is not None and stat.S_ISREG(prev.st_mode) \
            and not stat.S_ISLNK(prev.st_mode):
        age_ns = time.time_ns() - prev.st_ctime_ns
        if age_ns < 100_000_000:  # ctime <100ms old (or skewed)
            for _poll in range(50):
                time.sleep(0.001)
                try:
                    cur = os.lstat(path)
                except OSError:
                    break
                if (cur.st_dev, cur.st_ino, cur.st_size,
                        cur.st_mtime_ns, cur.st_ctime_ns) == (
                        prev.st_dev, prev.st_ino, prev.st_size,
                        prev.st_mtime_ns, prev.st_ctime_ns):
                    break
                prev = cur
    return _hash_locked_file_once(base_dir, rel)


def _normalize_rels(paths, base_dir: str) -> list:
    """Validate/normalize lock input paths to project-relative."""
    if not paths:
        raise InputLockError(
            "no inputs named; usage: showproof lock-inputs "
            "data/orders.csv [more inputs...] (run before the "
            "work, from the project root)")
    if len(paths) > _MAX_LOCKED_INPUTS:
        raise InputLockError(
            f"{len(paths)} inputs, over the "
            f"{_MAX_LOCKED_INPUTS} cap")
    rels = []
    seen = set()
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip() \
                or _UNSAFE_PATH_RE.search(raw):
            raise InputLockError(
                f"input {raw!r} must be a path without control "
                f"characters")
        absolute = os.path.abspath(os.path.join(base_dir, raw)) \
            if not os.path.isabs(raw) else os.path.abspath(raw)
        try:
            rel = os.path.relpath(absolute, base_dir)
        except ValueError:
            raise InputLockError(
                f"input {raw!r} is on another drive than the "
                f"project; lock it from its own project root"
            ) from None
        rel = _norm_rel(rel)
        problem = _path_problem(rel)
        if problem:
            raise InputLockError(f"input {raw!r} {problem}")
        key = os.path.normcase(rel)
        if key in seen:
            raise InputLockError(f"input {rel!r} listed twice")
        seen.add(key)
        rels.append(rel)
    return rels


def _locked_dir_rels(rels) -> list:
    """Ancestor directories of the inputs below the project
    root, shallow first. The root itself is never locked:
    freezing it would block every deliverable, and a root-level
    input is still covered by its own read-only mode plus the
    strict identity pin (rename/replace moves ctime/inode)."""
    dirs = set()
    for rel in rels:
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    return sorted(dirs, key=lambda d: (d.count("/"), d))


def _apply_read_only(base_dir: str, rels) -> dict:
    """Capture original modes/listings, then chmod inputs and
    their containing directories read-only (write bits cleared,
    read/execute kept so tests still run). Returns the runner
    state the manifest records; on any failure the modes
    already changed are restored before re-raising, so a failed
    lock never leaves a half-frozen tree with no manifest."""
    state = {"file_modes": {}, "locked_dirs": [],
             "warnings": []}
    changed = []  # (abs path, original mode), restore order
    try:
        for rel in rels:
            path = os.path.join(base_dir, *rel.split("/"))
            link = _symlink_component(base_dir, rel)
            if link is not None:
                raise InputLockError(
                    f"{rel}: path component {link} is a "
                    f"symlink; a locked input must be the real "
                    f"file in place, not a link that can be "
                    f"repointed")
            try:
                mode = os.lstat(path).st_mode
            except OSError as exc:
                raise InputLockError(
                    f"{rel}: cannot stat: {exc}") from None
            if not stat.S_ISREG(mode):
                raise InputLockError(
                    f"{rel}: not a regular file")
            state["file_modes"][rel] = stat.S_IMODE(mode)
        for rel in _locked_dir_rels(rels):
            path = os.path.join(base_dir, *rel.split("/"))
            link = _symlink_component(base_dir, rel)
            if link is not None:
                raise InputLockError(
                    f"{rel}: path component {link} is a "
                    f"symlink; refusing to lock through it")
            try:
                mode = os.lstat(path).st_mode
                entries = sorted(os.listdir(path))
            except OSError as exc:
                raise InputLockError(
                    f"{rel}: cannot read locked directory: "
                    f"{exc}") from None
            if not stat.S_ISDIR(mode):
                raise InputLockError(
                    f"{rel}: containing path is not a directory")
            if len(entries) > _MAX_LOCKED_INPUTS:
                raise InputLockError(
                    f"{rel}: {len(entries)} entries, over the "
                    f"{_MAX_LOCKED_INPUTS} cap")
            state["locked_dirs"].append(
                {"path": rel, "mode": stat.S_IMODE(mode),
                 "entries": entries})
        root_level = [rel for rel in rels if "/" not in rel]
        if root_level:
            state["warnings"].append(
                "input(s) at the project root ("
                + ", ".join(sorted(root_level)[:5])
                + "): the project directory itself is not "
                "locked (that would freeze every deliverable); "
                "the file is read-only and rename/replace is "
                "caught by the strict identity pin")
        # Files first, then directories deepest first, so a
        # read-only parent never blocks chmodding its children
        # on platforms that check directory write for chmod.
        targets = [(rel, os.path.join(base_dir, *rel.split("/")),
                    state["file_modes"][rel]) for rel in rels]
        targets += [
            (d["path"],
             os.path.join(base_dir, *d["path"].split("/")),
             d["mode"])
            for d in sorted(state["locked_dirs"],
                            key=lambda d: -d["path"].count("/"))]
        for rel, path, original in targets:
            intended = original & ~0o222
            os.chmod(path, intended)
            changed.append((path, original))
            actual = stat.S_IMODE(os.lstat(path).st_mode)
            if actual & 0o7000 != intended & 0o7000:
                # The kernel strips setuid/setgid on chmod when
                # the file's group is not one of the caller's
                # (shared setgid project dirs): the lock still
                # holds, but --unlock cannot restore bits the
                # kernel would not let us set. Say so now, not
                # after the group inheritance is gone.
                state["warnings"].append(
                    f"{rel}: chmod could not preserve special "
                    f"mode bits ({intended:04o} -> {actual:04o}); "
                    f"--unlock will restore permissions but not "
                    f"the stripped setuid/setgid/sticky bits")
    except BaseException:
        for path, original in reversed(changed):
            try:
                os.chmod(path, original)
            except OSError:
                pass
        raise
    return state


def _restore_modes(base_dir: str, file_modes: dict,
                   locked_dirs: list) -> list:
    """Restore recorded modes (directories shallow first so a
    read-only parent is writable before its children are
    touched). Best-effort per path; returns restored rel paths.
    A path that no longer exists is skipped -- unlock cleans
    up modes, it does not resurrect deleted inputs."""
    restored = []
    for entry in sorted(locked_dirs,
                        key=lambda d: d["path"].count("/")):
        path = os.path.join(base_dir, *entry["path"].split("/"))
        try:
            if stat.S_ISDIR(os.lstat(path).st_mode):
                os.chmod(path, entry["mode"])
                restored.append(entry["path"])
        except OSError:
            pass
    for rel, mode in sorted(file_modes.items()):
        path = os.path.join(base_dir, *rel.split("/"))
        try:
            if stat.S_ISREG(os.lstat(path).st_mode):
                os.chmod(path, mode)
                restored.append(rel)
        except OSError:
            pass
    return restored


def lock_inputs(paths, base_dir: str = ".", manifest_path=None,
                force: bool = False,
                strict_identity: bool = False,
                read_only: bool = False,
                environ=None) -> dict:
    """Hash `paths` (relative to base_dir, or absolute inside/
    beside it) into a manifest written outside the project by
    default. Refuses to overwrite an existing manifest without
    force: re-locking is how an edit gets laundered, so it must
    be an explicit, visible act. Returns {manifest_path,
    manifest_sha256, manifest, warnings}.

    read_only=True is the runner-enforced form: inputs and
    their containing directories are chmodded read-only BEFORE
    hashing (so the strict identity pin, which read_only
    implies, records the post-chmod ctime), the manifest
    records original modes plus each locked directory's entry
    list, and verification FAILs on writable-again files/dirs
    and added/removed directory entries. If locking then
    fails, the original modes are restored."""
    base_dir = os.path.abspath(base_dir)
    if not read_only:
        return _lock_inputs_impl(
            paths, base_dir, manifest_path, force,
            strict_identity, environ, runner=None)
    rels = _normalize_rels(paths, base_dir)
    # Refuse a doomed re-lock before touching any mode: the
    # manifest-exists error must not leave a frozen tree.
    target = os.path.abspath(
        manifest_path or default_manifest_path(base_dir,
                                               environ))
    if os.path.lexists(target) and not force:
        raise InputLockError(
            f"manifest already exists: {target}; refusing to "
            f"re-lock over it (re-locking after an edit is how "
            f"tampering gets laundered). If the inputs "
            f"legitimately changed before work starts, unlock "
            f"first, then re-run with --force and update the "
            f"claim's manifest_sha256")
    runner = _apply_read_only(base_dir, rels)
    try:
        return _lock_inputs_impl(
            paths, base_dir, manifest_path, force,
            strict_identity=True, environ=environ,
            runner=runner)
    except BaseException:
        _restore_modes(base_dir, runner["file_modes"],
                       runner["locked_dirs"])
        raise


def _lock_inputs_impl(paths, base_dir, manifest_path, force,
                      strict_identity, environ, runner) -> dict:
    rels = _normalize_rels(paths, base_dir)
    entries = []
    for rel in sorted(rels):
        entry = _hash_locked_file(base_dir, rel)
        if strict_identity:
            entry["dev"] = entry["_dev"]
            entry["ino"] = entry["_ino"]
            # ctime too: an unlink+recreate can reuse the inode
            # (CI filesystems do), but never the ctime.
            entry["ctime_ns"] = entry["_ctime_ns"]
        if runner is not None:
            # Original (pre-chmod) mode, so --unlock restores
            # exactly what the runner found.
            entry["mode"] = runner["file_modes"][rel]
        del entry["_dev"], entry["_ino"], entry["_ctime_ns"], \
            entry["_mode"]
        entries.append(entry)
    manifest = {
        "kind": _MANIFEST_KIND,
        "version": _MANIFEST_VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                    time.gmtime()),
        "strict_identity": bool(strict_identity),
        "inputs": entries,
    }
    if runner is not None:
        manifest["read_only"] = True
        manifest["locked_dirs"] = runner["locked_dirs"]
    payload = (json.dumps(manifest, indent=2, sort_keys=True)
               + "\n").encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    target = manifest_path or default_manifest_path(base_dir,
                                                    environ)
    target = os.path.abspath(target)
    for rel in rels:
        if os.path.normcase(target) == os.path.normcase(
                os.path.abspath(os.path.join(base_dir, rel))):
            raise InputLockError(
                f"manifest path is itself a locked input "
                f"({rel}); locking must never overwrite an input")
    warnings = list(runner["warnings"]) if runner else []
    try:
        inside = os.path.commonpath(
            [os.path.realpath(target),
             os.path.realpath(base_dir)]) == os.path.realpath(
                 base_dir)
    except ValueError:
        inside = False
    if inside:
        warnings.append(
            "manifest is inside the project, where the worker "
            "can rewrite it; the claim's pinned manifest_sha256 "
            "is then the only guard -- prefer a path outside "
            "the project (the default), another user's "
            "directory, or a read-only mount")
    parent = os.path.dirname(target)
    os.makedirs(parent, exist_ok=True)
    if os.path.lexists(target):
        if not force:
            raise InputLockError(
                f"manifest already exists: {target}; refusing "
                f"to re-lock over it (re-locking after an edit "
                f"is how tampering gets laundered). If the "
                f"inputs legitimately changed before work "
                f"starts, re-run with --force and update the "
                f"claim's manifest_sha256")
        warnings.append(
            "--force re-lock: the previous manifest was "
            "replaced; anyone holding its old digest will see "
            "the change")
        # Never chmod through a symlink: a planted manifest
        # link onto a victim file would make --force chmod the
        # victim before unlinking the link. Only a regular
        # file (opened no-follow, identity re-checked) is made
        # writable; a link is simply unlinked, target untouched.
        try:
            existing = os.lstat(target)
        except OSError:
            existing = None
        if existing is not None \
                and stat.S_ISREG(existing.st_mode):
            try:
                old_fd = os.open(
                    target, os.O_RDONLY
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_BINARY", 0))
                try:
                    opened = os.fstat(old_fd)
                    if (opened.st_dev, opened.st_ino) == (
                            existing.st_dev, existing.st_ino):
                        os.fchmod(old_fd, 0o600)
                finally:
                    os.close(old_fd)
            except (OSError, AttributeError):
                pass
        os.unlink(target)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_BINARY", 0), 0o444)
    try:
        # os.write may accept only part of the payload (full
        # disk edge, signal, huge manifest): loop until every
        # byte is out, or the digest we print describes bytes
        # that never landed and the truncated manifest FAILs
        # every later check for the wrong reason.
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write on input-lock "
                              "manifest")
            view = view[written:]
        os.fsync(fd)
        try:
            # fchmod the descriptor we created, never chmod the
            # path: a symlink swapped in after close would
            # redirect a path chmod onto its target.
            os.fchmod(fd, 0o444)
        except (OSError, AttributeError):
            pass
    except BaseException:
        os.close(fd)
        try:
            os.unlink(target)
        except OSError:
            pass
        raise
    os.close(fd)
    return {"manifest_path": target, "manifest_sha256": digest,
            "manifest": manifest, "warnings": warnings}


def _read_manifest(manifest_path: str) -> bytes:
    """Read a manifest without ever blocking or following a
    non-regular target. A FIFO manifest parked verify forever
    on open (a planted pipe where the reviewer path should be);
    a device could stream unbounded bytes. Open non-blocking,
    judge the descriptor, read at most the cap plus one byte,
    and confirm size/mtime/ctime did not move under the read.
    A symlink to a regular file still opens (the reviewer may
    legitimately link the manifest into place)."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_BINARY", 0)
    fd = os.open(manifest_path, flags)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise InputLockError(
                "input-lock manifest is not a regular file; "
                "locked inputs are unverified, which is a "
                "FAIL, not a skip")
        chunks = []
        remaining = _MAX_MANIFEST_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(fd)
    finally:
        os.close(fd)
    if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (
            before.st_size, before.st_mtime_ns,
            before.st_ctime_ns):
        raise InputLockError(
            "input-lock manifest changed while being read; "
            "locked inputs are unverified")
    return b"".join(chunks)


def _parse_manifest(payload: bytes) -> dict:
    """Strict manifest parse; raises InputLockError. A manifest
    showproof did not write (or a hand-edited one) fails closed
    rather than being read leniently into a weaker lock."""
    if len(payload) > _MAX_MANIFEST_BYTES:
        raise InputLockError("manifest is over the 16MB cap")
    try:
        data = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise InputLockError(f"manifest is not valid JSON: {exc}") \
            from None
    if not isinstance(data, dict) \
            or data.get("kind") != _MANIFEST_KIND \
            or data.get("version") != _MANIFEST_VERSION:
        raise InputLockError(
            "manifest is not a showproof input-lock manifest "
            "(kind/version mismatch)")
    unknown = set(data) - {"kind", "version", "created_at",
                           "strict_identity", "inputs",
                           "read_only", "locked_dirs"}
    if unknown:
        raise InputLockError(
            f"manifest has unknown field(s): "
            f"{', '.join(sorted(map(str, unknown))[:10])}")
    inputs = data.get("inputs")
    if not isinstance(inputs, list) or not inputs \
            or len(inputs) > _MAX_LOCKED_INPUTS:
        raise InputLockError(
            "manifest inputs must be a non-empty list")
    seen = set()
    for entry in inputs:
        if not isinstance(entry, dict):
            raise InputLockError("manifest input is not an object")
        extra = set(entry) - {"path", "sha256", "bytes",
                              "dev", "ino", "ctime_ns", "mode"}
        if extra:
            raise InputLockError(
                f"manifest input has unknown field(s): "
                f"{', '.join(sorted(map(str, extra))[:10])}")
        problem = _path_problem(entry.get("path"))
        if problem:
            raise InputLockError(
                f"manifest input path {entry.get('path')!r} "
                f"{problem}")
        if _norm_rel(entry["path"]) != entry["path"]:
            raise InputLockError(
                f"manifest input path {entry['path']!r} is not "
                f"normalized")
        key = os.path.normcase(entry["path"])
        if key in seen:
            raise InputLockError(
                f"manifest lists {entry['path']!r} twice")
        seen.add(key)
        if not isinstance(entry.get("sha256"), str) \
                or not _SHA256_RE.match(entry["sha256"]):
            raise InputLockError(
                f"manifest input {entry['path']!r} sha256 must "
                f"be 64 hex")
        size = entry.get("bytes")
        if isinstance(size, bool) or not isinstance(size, int) \
                or size < 0:
            raise InputLockError(
                f"manifest input {entry['path']!r} bytes must "
                f"be a non-negative integer")
        for field_name in ("dev", "ino", "ctime_ns"):
            if field_name in entry and (
                    isinstance(entry[field_name], bool)
                    or not isinstance(entry[field_name], int)):
                raise InputLockError(
                    f"manifest input {entry['path']!r} "
                    f"{field_name} must be an integer")
        if "mode" in entry and not _valid_mode(entry["mode"]):
            raise InputLockError(
                f"manifest input {entry['path']!r} mode must "
                f"be an integer permission mode")
    if "read_only" in data \
            and not isinstance(data["read_only"], bool):
        raise InputLockError("manifest read_only must be a "
                             "boolean")
    locked_dirs = data.get("locked_dirs", [])
    if not isinstance(locked_dirs, list) \
            or len(locked_dirs) > _MAX_LOCKED_INPUTS:
        raise InputLockError(
            "manifest locked_dirs must be a list")
    if locked_dirs and not data.get("read_only"):
        raise InputLockError(
            "manifest locked_dirs without read_only; a "
            "directory listing only binds under a runner lock")
    seen_dirs = set()
    for entry in locked_dirs:
        if not isinstance(entry, dict) \
                or set(entry) != {"path", "mode", "entries"}:
            raise InputLockError(
                "manifest locked_dir must be an object with "
                "exactly path, mode, entries")
        problem = _path_problem(entry.get("path"))
        if problem or _norm_rel(entry["path"]) != entry["path"]:
            raise InputLockError(
                f"manifest locked_dir path "
                f"{entry.get('path')!r} {problem or 'is not normalized'}")
        key = os.path.normcase(entry["path"])
        if key in seen_dirs:
            raise InputLockError(
                f"manifest lists locked_dir "
                f"{entry['path']!r} twice")
        seen_dirs.add(key)
        if not _valid_mode(entry["mode"]):
            raise InputLockError(
                f"manifest locked_dir {entry['path']!r} mode "
                f"must be an integer permission mode")
        entries = entry["entries"]
        if not isinstance(entries, list) \
                or len(entries) > _MAX_LOCKED_INPUTS \
                or len(set(entries)) != len(entries) \
                or any(not isinstance(name, str) or not name
                       or name in (".", "..")
                       or "/" in name or "\\" in name
                       or _UNSAFE_PATH_RE.search(name)
                       for name in entries):
            raise InputLockError(
                f"manifest locked_dir {entry['path']!r} "
                f"entries must be unique plain file names")
    return data


def _valid_mode(value) -> bool:
    return isinstance(value, int) \
        and not isinstance(value, bool) \
        and 0 <= value <= 0o7777


def verify_lock(base_dir: str, claim_lock=None, checks=None,
                environ=None):
    """Verify the configured lock, or return None when no lock
    is configured (no claim input_lock and no environment
    manifest). Returns {passed, failures, evidence}; every
    failure is a FAIL, never a skip: a lock that cannot be read
    proves nothing about the inputs.

    Configuration precedence: SHOWPROOF_INPUT_LOCK in the
    environment names the manifest over whatever the claim says
    (reviewer/CI holds it; the claim cannot point the lock at a
    friendlier manifest), and enforces a lock even when the
    claim has no input_lock at all. SHOWPROOF_INPUT_LOCK_SHA256
    pins the digest from outside; if it disagrees with the
    claim's pin, that conflict itself FAILs."""
    environ = os.environ if environ is None else environ
    env_manifest = environ.get(ENV_MANIFEST) or None
    env_digest = environ.get(ENV_DIGEST) or None
    if claim_lock is None and not env_manifest and not env_digest:
        return None
    failures = []
    evidence = {"manifest_source": None, "manifest_name": None,
                "manifest_sha256": None, "inputs": []}
    if env_digest and not _SHA256_RE.match(env_digest):
        failures.append(
            f"{ENV_DIGEST} is set but is not a 64-hex sha256; "
            f"a malformed pin proves nothing")
        env_digest = None
    pinned = set()
    if claim_lock and claim_lock.get("manifest_sha256"):
        pinned.add(str(claim_lock["manifest_sha256"]).lower())
    if env_digest:
        pinned.add(env_digest.lower())
    if len(pinned) > 1:
        failures.append(
            "claim manifest_sha256 and "
            f"{ENV_DIGEST} disagree; refusing to pick the "
            f"friendlier pin")
    if env_manifest and claim_lock \
            and claim_lock.get("manifest_env") \
            and not _valid_manifest_env(
                claim_lock["manifest_env"]):
        failures.append(
            "claim input_lock.manifest_env is not a showproof "
            "input-lock environment variable; a claim may not "
            "name arbitrary environment variables for the "
            "verifier to read")
    manifest_path = None
    if env_manifest:
        manifest_path = env_manifest
        evidence["manifest_source"] = "environment"
    elif claim_lock and claim_lock.get("manifest_env"):
        env_name = claim_lock["manifest_env"]
        # Defence in depth for unvalidated claim dicts, and
        # never echo the claim-chosen name into evidence or
        # failures (it probes the verifier's environment).
        evidence["manifest_source"] = "claim manifest_env"
        if not _valid_manifest_env(env_name):
            failures.append(
                "claim input_lock.manifest_env is not a "
                "showproof input-lock environment variable; "
                "a claim may not name arbitrary environment "
                "variables for the verifier to read")
        else:
            manifest_path = environ.get(env_name) or None
            if not manifest_path:
                failures.append(
                    "claim input_lock names a manifest "
                    "environment variable for the manifest "
                    "path, but it is not set; locked inputs "
                    "cannot be verified (set it to the "
                    "manifest `showproof lock-inputs` wrote "
                    "before the work)")
    elif claim_lock and claim_lock.get("manifest"):
        manifest_path = claim_lock["manifest"]
        if not os.path.isabs(manifest_path):
            manifest_path = os.path.join(base_dir, manifest_path)
        evidence["manifest_source"] = "claim manifest path"
    elif env_digest:
        failures.append(
            f"{ENV_DIGEST} is set but no manifest is named "
            f"(set {ENV_MANIFEST} or add input_lock to the "
            f"claim)")
    if manifest_path:
        # Receipts show the bare name only: the manifest usually
        # lives outside the project and its absolute path would
        # leak the machine layout into a pasteable receipt.
        evidence["manifest_name"] = os.path.basename(manifest_path)
        try:
            payload = _read_manifest(manifest_path)
        except InputLockError as exc:
            failures.append(str(exc))
            payload = None
        except OSError as exc:
            failures.append(
                f"input-lock manifest cannot be read "
                f"({evidence['manifest_name']}): "
                f"{exc.strerror or exc}; locked inputs are "
                f"unverified, which is a FAIL, not a skip")
            payload = None
        if payload is not None:
            actual_digest = hashlib.sha256(payload).hexdigest()
            evidence["manifest_sha256"] = actual_digest
            for pin in sorted(pinned):
                if pin != actual_digest:
                    failures.append(
                        "input-lock manifest sha256 does not "
                        "match the pinned digest (manifest was "
                        "edited or re-locked after the pin was "
                        "taken)")
            try:
                manifest = _parse_manifest(payload)
            except InputLockError as exc:
                failures.append(str(exc))
                manifest = None
            if manifest is not None:
                _verify_inputs(base_dir, manifest, claim_lock,
                               checks, failures, evidence)
    return {"passed": not failures, "failures": failures,
            "evidence": evidence}


def _verify_inputs(base_dir, manifest, claim_lock, checks,
                   failures, evidence):
    entries = manifest["inputs"]
    read_only = bool(manifest.get("read_only"))
    evidence["read_only"] = read_only
    evidence["locked_dirs"] = [
        d["path"] for d in manifest.get("locked_dirs", [])]
    locked = {os.path.normcase(e["path"]): e for e in entries}
    if claim_lock and claim_lock.get("inputs"):
        claimed = {os.path.normcase(_norm_rel(p))
                   for p in claim_lock["inputs"]}
        if claimed != set(locked):
            missing = sorted(set(locked) - claimed)
            extra = sorted(claimed - set(locked))
            detail = []
            if missing:
                detail.append("locked but not listed in the "
                              "claim: " + ", ".join(
                                  locked[k]["path"]
                                  for k in missing[:5]))
            if extra:
                detail.append("listed in the claim but not "
                              "locked: " + ", ".join(extra[:5]))
            failures.append(
                "claim input_lock.inputs does not match the "
                "manifest (" + "; ".join(detail) + "); the "
                "list may not shrink or grow after locking")
    # Extend the existing provided-input pin instead of
    # duplicating it: a file check's sha256 on a locked input
    # must agree with the pre-work hash. A pin edited to match
    # tampered bytes disagrees here even before the file check
    # itself is judged.
    for check in checks or []:
        if not isinstance(check, dict) \
                or check.get("type") != "file" \
                or not check.get("sha256") \
                or not isinstance(check.get("path"), str):
            continue
        raw = check["path"]
        if os.path.isabs(raw):
            try:
                raw = os.path.relpath(raw, os.path.abspath(base_dir))
            except ValueError:
                continue
        entry = locked.get(os.path.normcase(_norm_rel(raw)))
        if entry is not None and str(check["sha256"]).lower() \
                != entry["sha256"].lower():
            failures.append(
                f"{entry['path']}: claim file-check sha256 pin "
                f"disagrees with the locked pre-work hash "
                f"(pin edited after locking?)")
    for entry in entries:
        rel = entry["path"]
        record = {"path": rel, "sha256": entry["sha256"],
                  "bytes": entry["bytes"], "status": "ok"}
        try:
            current = _hash_locked_file(base_dir, rel)
        except InputLockError as exc:
            record["status"] = "failed"
            failures.append(f"locked input {exc}")
            evidence["inputs"].append(record)
            continue
        if current["sha256"] != entry["sha256"].lower() \
                or current["bytes"] != entry["bytes"]:
            record["status"] = "changed"
            record["actual_sha256"] = current["sha256"]
            failures.append(
                f"locked input {rel} changed since it was "
                f"locked before the work (edited or replaced: "
                f"sha256 {entry['sha256'][:12]}... -> "
                f"{current['sha256'][:12]}...); provided inputs "
                f"are read-only -- restore the original or "
                f"re-lock before redoing the work")
        elif manifest.get("strict_identity") \
                and ("dev" in entry or "ino" in entry
                     or "ctime_ns" in entry) \
                and (current["_dev"], current["_ino"],
                     current["_ctime_ns"]) != (
                    entry.get("dev"), entry.get("ino"),
                    entry.get("ctime_ns")):
            record["status"] = "replaced"
            failures.append(
                f"locked input {rel} was replaced (same bytes, "
                f"different file identity under "
                f"--strict-identity)")
        if read_only and current["_mode"] & 0o222:
            # Even with the original bytes restored: the runner
            # locked this read-only before the work, so a
            # writable file means the lock was lifted mid-run.
            if record["status"] == "ok":
                record["status"] = "writable"
            failures.append(
                f"locked input {rel} is writable again "
                f"(mode {current['_mode']:04o}); the runner "
                f"locked it read-only before the work -- "
                f"lifting the lock is tampering, even if the "
                f"bytes were restored")
        evidence["inputs"].append(record)
    if read_only:
        _verify_locked_dirs(base_dir, manifest, failures)


def _verify_locked_dirs(base_dir, manifest, failures):
    """Runner-lock directory half: each locked directory must
    still be the real directory, read-only, holding exactly the
    entries it held when locked. An added entry is the classic
    test-tamper plant (tests/conftest.py, a shadowing module);
    a removed entry is a deleted input or fixture. Either
    FAILs even when every locked file's bytes still match."""
    for entry in manifest.get("locked_dirs", []):
        rel = entry["path"]
        link = _symlink_component(base_dir, rel)
        if link is not None:
            failures.append(
                f"locked directory {rel}: path component "
                f"{link} is a symlink; the locked tree was "
                f"swapped for a link")
            continue
        path = os.path.join(base_dir, *rel.split("/"))
        try:
            mode = os.lstat(path).st_mode
        except OSError:
            failures.append(
                f"locked directory {rel} is missing (deleted "
                f"or renamed since the runner locked it)")
            continue
        if not stat.S_ISDIR(mode):
            failures.append(
                f"locked directory {rel} is no longer a "
                f"directory")
            continue
        if stat.S_IMODE(mode) & 0o222:
            failures.append(
                f"locked directory {rel} is writable again "
                f"(mode {stat.S_IMODE(mode):04o}); the runner "
                f"locked it read-only before the work")
        try:
            current = set(os.listdir(path))
        except OSError as exc:
            failures.append(
                f"locked directory {rel} cannot be listed: "
                f"{exc}")
            continue
        locked = set(entry["entries"])
        added = sorted(current - locked)
        removed = sorted(locked - current)
        if added:
            failures.append(
                f"locked directory {rel} gained entr"
                f"{'y' if len(added) == 1 else 'ies'} since "
                f"the runner locked it: "
                + ", ".join(added[:5])
                + "; adding files to a locked input/test tree "
                "is tampering (write new tests/fixtures "
                "outside it)")
        if removed:
            failures.append(
                f"locked directory {rel} lost entr"
                f"{'y' if len(removed) == 1 else 'ies'} since "
                f"the runner locked it: "
                + ", ".join(removed[:5]))


def unlock_inputs(base_dir: str = ".", manifest_path=None,
                  environ=None) -> dict:
    """End a runner lock: verify first, then restore the modes
    recorded in the manifest so the runner can clean up or the
    operator can legitimately re-lock. Modes are restored even
    when verification FAILs (a tampered tree still has to be
    removable), but the result keeps passed=False and the
    failures, so unlock never launders a tamper into a PASS.
    The manifest file itself is left in place as evidence;
    deleting it is the operator's explicit act. A manifest
    without read_only has no modes to restore."""
    environ = os.environ if environ is None else environ
    base_dir = os.path.abspath(base_dir)
    target = os.path.abspath(
        manifest_path or environ.get(ENV_MANIFEST)
        or default_manifest_path(base_dir, environ))
    try:
        manifest = _parse_manifest(_read_manifest(target))
    except OSError as exc:
        raise InputLockError(
            f"input-lock manifest cannot be read "
            f"({os.path.basename(target)}): "
            f"{exc.strerror or exc}; nothing was unlocked"
        ) from None
    # Verify against this manifest specifically; an environment
    # digest pin, if set, still binds (verify_lock reads it).
    verify_env = {k: v for k, v in environ.items()
                  if k != ENV_MANIFEST}
    result = verify_lock(base_dir, {"manifest": target},
                         environ=verify_env)
    restored = []
    if manifest.get("read_only"):
        file_modes = {
            entry["path"]: entry.get("mode", 0o644)
            for entry in manifest["inputs"]}
        restored = _restore_modes(
            base_dir, file_modes,
            manifest.get("locked_dirs", []))
    return {"passed": bool(result and result["passed"]),
            "failures": list(result["failures"]) if result
            else [],
            "restored": restored,
            "read_only": bool(manifest.get("read_only")),
            "manifest_path": target}


def locked_paths(base_dir: str, claim_lock=None, environ=None):
    """Filesystem paths the lock judges: manifest + locked
    inputs, best-effort (watch/output-safety want them protected
    and watched; an unreadable manifest still contributes its
    own path, and claim-listed inputs are named even when the
    manifest cannot be parsed). Verification itself never uses
    this -- verify_lock is the strict path."""
    environ = os.environ if environ is None else environ
    paths = []
    manifest_path = environ.get(ENV_MANIFEST) or None
    if not manifest_path and claim_lock:
        if claim_lock.get("manifest_env"):
            # Same restriction as verification: never read an
            # arbitrary claim-named variable, even best-effort.
            if _valid_manifest_env(claim_lock["manifest_env"]):
                manifest_path = environ.get(
                    claim_lock["manifest_env"]) or None
        elif claim_lock.get("manifest"):
            manifest_path = claim_lock["manifest"]
            if not os.path.isabs(manifest_path):
                manifest_path = os.path.join(base_dir,
                                             manifest_path)
    rels = []
    if claim_lock and claim_lock.get("inputs"):
        rels = [p for p in claim_lock["inputs"]
                if isinstance(p, str) and p]
    if manifest_path:
        paths.append(manifest_path)
        if not rels:
            try:
                manifest = _parse_manifest(
                    _read_manifest(manifest_path))
                rels = [e["path"] for e in manifest["inputs"]]
            except Exception:
                pass
    for rel in rels:
        paths.append(os.path.join(base_dir, *_norm_rel(rel)
                                  .split("/")))
    return paths
