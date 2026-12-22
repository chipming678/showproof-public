"""The git check runner.

Extracted mechanically from checks.py: _check_git and its helpers
(git invocation through toolpath, .git directory / config /
worktree / submodule inspection, and the test-guard that proves a
claimed test count was not faked by editing the tests).

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_git`, `checks._git`, ...) keep
working and keep naming the same objects. This module imports
only the standard library plus .checks_core (_resolve),
.checks_network (secret scrubbing) and .toolpath (safe_env,
safe_which) at top level, so there is no import cycle. New code
should import from here directly. Monkeypatch where a name is
looked up: _check_git resolves _git / _git_local_config in this
module, so patches aimed at that caller belong here, not on
checks.
"""

from __future__ import annotations

import heapq
import math
import os
import re
import stat as _stat
import subprocess
import sys

from .checks_core import _resolve
from .checks_network import (
    _labelled_values_in_text,
    _scrub_secret_values,
)
from .toolpath import (
    safe_env,
    safe_which,
)


# ----------------------------------------------------------------- git ---

def _git_display(value):
    """Evidence-safe spelling of a surrogateescape string: raw
    non-UTF-8 filename bytes ride through the check as lone
    surrogates (so distinct names stay distinct and filesystem
    joins round-trip), but a receipt must not carry them --
    JSON consumers reject lone surrogates and UTF-8 file writes
    crash on them. Display collapses each such byte to U+FFFD;
    counting and comparison keep the raw form.

    Repo-controlled names are also receipt-injection surface: a
    filename carrying ESC[31m or a newline rode raw into
    status_porcelain and the failure line (terminal repaint /
    forged receipt lines), and a bidi override can visually
    rename a path. Control/format characters are shown escaped.
    Length is capped too: one 3.6KB nested path (or a 2KB
    promisor remote name) per evidence entry, times the 100-entry
    list caps, made receipts unbounded in practice; the marker
    names how much was cut, counting keeps the raw form."""
    if value is None:
        return None
    value = re.sub(r"[\ud800-\udfff]", "\ufffd", value)
    # Labelled secrets in repo-controlled names (a tag, branch,
    # or file literally named token=<value>) rode into the
    # receipt verbatim; only the HEAD subject was scrubbed.
    value = _scrub_secret_values(
        value, _labelled_values_in_text(value))

    def escape(match):
        ch = match.group(0)
        return {"\n": "\\n", "\r": "\\r", "\t": "\\t"}.get(
            ch, f"\\x{ord(ch):02x}" if ord(ch) < 0x100
            else f"\\u{ord(ch):04x}")

    value = re.sub(
        r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e"
        r"\u2060-\u2064\u2066-\u2069\ufeff]", escape, value)
    if len(value) > 300:
        value = value[:300] + f"…<truncated {len(value) - 300} chars>"
    return value


def _git_alternates(common_dir):
    """(entries, problem, truncated) from objects/info/alternates,
    read bounded and regular-files only. The old plain open()
    hung forever on a FIFO alternates (git's own object lookup
    blocks on it too, so the check never returned) and read a
    multi-megabyte single line whole into the receipt. A symlink
    to a regular file is the legit shared setup and still reads;
    anything else (FIFO/device/socket/directory) is a problem
    the caller names -- and, for the checked repo, fails fast
    on before any object-touching git command can block."""
    path = os.path.join(common_dir, "objects", "info", "alternates")
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return [], None, False
    except OSError as exc:
        return [], f"unreadable ({exc.strerror or exc})", False
    if not _stat.S_ISREG(info.st_mode):
        return [], "not a regular file", False
    try:
        fd = os.open(path, os.O_RDONLY
                     | getattr(os, "O_NONBLOCK", 0))
        try:
            if not _stat.S_ISREG(os.fstat(fd).st_mode):
                return [], "not a regular file", False
            raw = os.read(fd, 65537)
        finally:
            os.close(fd)
    except OSError as exc:
        return [], f"unreadable ({exc.strerror or exc})", False
    truncated = len(raw) > 65536
    entries = [line.strip() for line in
               raw[:65536].decode("utf-8", "replace").splitlines()
               if line.strip()
               and not line.lstrip().startswith("#")]
    return entries, None, truncated


def _git_borrowed_state(common_dir):
    """Neutralized-but-present history borrowing in a git common
    dir: grafts file, replace refs. GIT_GRAFT_FILE/GIT_NO_REPLACE
    stop both forging ancestry/counts, but the receipt was silent
    about their presence -- unlike alternates/stash, which it
    names. Filesystem only (for-each-ref could run a repo's
    core.alternateRefsCommand); packed-refs is scanned in chunks
    so a huge ref store stays bounded."""
    state = {}
    grafts = os.path.join(common_dir, "info", "grafts")
    try:
        if os.path.getsize(grafts) > 0:
            state["grafts_file"] = True
    except OSError:
        pass
    replace = 0
    try:
        replace += len(os.listdir(
            os.path.join(common_dir, "refs", "replace")))
    except OSError:
        pass
    try:
        # Regular files only, opened non-blocking and re-checked
        # with fstat like alternates: a FIFO packed-refs made
        # this plain open() block forever (git's own lookup
        # blocks on it too, but only up to the _git timeout --
        # this read had none).
        packed = os.path.join(common_dir, "packed-refs")
        if _stat.S_ISREG(os.stat(packed).st_mode):
            fd = os.open(packed, os.O_RDONLY
                         | getattr(os, "O_NONBLOCK", 0))
            try:
                if _stat.S_ISREG(os.fstat(fd).st_mode):
                    tail = b""
                    while True:
                        chunk = os.read(fd, 262144)
                        if not chunk:
                            break
                        data = tail + chunk
                        replace += data.count(b" refs/replace/")
                        tail = data[-16:]
            finally:
                os.close(fd)
    except OSError:
        pass
    if replace:
        state["replace_refs"] = replace
    return state


def _git_info_attributes(common_dir):
    """True when .git/info/attributes carries real rules. Those
    rules are uncommitted and invisible in the tree, yet they
    decide clean: text/ident/working-tree-encoding there made a
    byte-different worktree renormalize to the index blob (once
    the index stat cache was reset, e.g. update-index
    --cacheinfo, status read clean) with the receipt silent --
    unlike info/exclude, whose effect the ignored list names,
    and a local core.attributesFile, which is neutralized and
    named. Named like grafts, never counted dirty: local
    attribute rules are legit, the reader just has to see them.
    Bounded regular-file read only, scanned in chunks: the old
    single 64KB read let 70KB of comment padding push the real
    rule past the window, so a CRLF worktree renormalized clean
    with the receipt silent again. Past the scan cap the file
    is named conservatively -- naming is harmless, silence is
    the defect."""
    if not common_dir:
        return False
    path = os.path.join(common_dir, "info", "attributes")
    try:
        if not _stat.S_ISREG(os.stat(path).st_mode):
            return False
        fd = os.open(path, os.O_RDONLY
                     | getattr(os, "O_NONBLOCK", 0))
        try:
            if not _stat.S_ISREG(os.fstat(fd).st_mode):
                return False
            tail = b""
            scanned = 0
            while scanned <= 8388608:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                scanned += len(chunk)
                lines = (tail + chunk).split(b"\n")
                tail = lines.pop()
                if any(line.strip()
                       and not line.lstrip().startswith(b"#")
                       for line in lines):
                    return True
            else:
                return True
            return bool(tail.strip()
                        and not tail.lstrip().startswith(b"#"))
        finally:
            os.close(fd)
    except OSError:
        return False


def _git_dir_problem(git_dir, common_dir, root=None):
    """Label of the first git-dir file that exists but is not a
    regular file (FIFO/device/socket/directory where git
    expects a file), or None. Alternates got this fail-fast
    treatment in an earlier round; packed-refs did not: a FIFO
    packed-refs blocked git's HEAD lookup up to the 60s _git
    timeout and then blocked the borrowed-state packed-refs
    scan forever, so the check never returned. The same shape
    in config/HEAD/index/info/attributes/a ref file blocks
    whichever git command reads it first. A symlink to a
    regular file is the legit shared setup and passes (stat
    follows); a broken symlink is left to git, which errors
    fast on it. Bounded walks, symlinks not followed."""
    names = ("HEAD", "index", "config", "config.worktree",
             "packed-refs", "shallow", "commondir", "gitdir",
             "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD",
             "FETCH_HEAD", "ORIG_HEAD", "BISECT_LOG",
             "info/attributes", "info/exclude", "info/refs",
             # info/sparse-checkout: status and the sparse
             # check-rules verification both read it when sparse
             # checkout is on; a FIFO there burned two 60s _git
             # timeouts (123s) before failing.
             "info/sparse-checkout",
             "logs/HEAD", "logs/refs/stash")
    seen = set()
    for base in (git_dir, common_dir):
        if not base:
            continue
        for name in names:
            path = os.path.join(base, name)
            if path in seen:
                continue
            seen.add(path)
            try:
                info = os.stat(path)
            except OSError:
                continue
            if not _stat.S_ISREG(info.st_mode):
                return name
        # Loose refs: tag --points-at / status read them all,
        # so a FIFO ref file blocks like packed-refs does.
        refs_dir = os.path.join(base, "refs")
        if refs_dir in seen:
            continue
        seen.add(refs_dir)
        visited = 0
        for dirpath, dirnames, filenames in os.walk(refs_dir):
            dirnames[:] = [d for d in dirnames
                           if not os.path.islink(
                               os.path.join(dirpath, d))]
            # nsmallest, not sorted: the visited cap examines
            # at most 4096 names, but sorted() ordered the
            # whole directory first -- a refs dir with 500k
            # loose refs paid a full sort to look at 4096.
            for name in heapq.nsmallest(
                    4097 - visited, filenames):
                visited += 1
                if visited > 4096:
                    break
                path = os.path.join(dirpath, name)
                try:
                    info = os.stat(path)
                except OSError:
                    continue
                if not _stat.S_ISREG(info.st_mode):
                    return os.path.relpath(
                        path, base).replace(os.sep, "/")
            if visited > 4096:
                break
    if common_dir:
        # Object alternates, in the common dir only (a linked
        # worktree's own gitdir copy is never read). This used
        # to fail fast only after rev-parse named the dirs, on
        # the assumption that rev-parse touches no objects;
        # newer git (2.56 in CI) blocks on a FIFO alternates
        # during that first rev-parse, so the check burned the
        # 60s timeouts and returned without naming alternates.
        # The filesystem preflight must catch it before any git
        # invocation, like packed-refs above.
        try:
            info = os.stat(os.path.join(
                common_dir, "objects", "info", "alternates"))
        except OSError:
            info = None
        if info is not None and not _stat.S_ISREG(info.st_mode):
            return "objects/info/alternates"
        # Pack files: object lookup opens .idx/.pack by name.
        pack_dir = os.path.join(common_dir, "objects", "pack")
        try:
            with os.scandir(pack_dir) as entries:
                for count, entry in enumerate(entries):
                    if count > 4096:
                        break
                    if not entry.name.endswith(
                            (".idx", ".pack", ".rev")):
                        continue
                    try:
                        info = entry.stat()
                    except OSError:
                        continue
                    if not _stat.S_ISREG(info.st_mode):
                        return f"objects/pack/{entry.name}"
        except OSError:
            pass
        # Sibling worktrees: worktree list reads each sibling's
        # HEAD/gitdir/locked; a FIFO sibling HEAD blocked it to
        # the 60s timeout and clean then passed with the
        # worktree evidence silently absent. Reftable stores
        # refs in reftable/*.ref, read like loose refs.
        for sub, names in (("worktrees", ("HEAD", "gitdir",
                                          "commondir", "locked",
                                          "index")),
                           ("reftable", None)):
            base = os.path.join(common_dir, sub)
            try:
                with os.scandir(base) as entries:
                    listed = []
                    for entry in entries:
                        if len(listed) >= 100:
                            break
                        listed.append(entry.name)
            except OSError:
                continue
            for entry_name in listed:
                if names is None and not (
                        entry_name.endswith(".ref")
                        or entry_name == "tables.list"):
                    continue
                targets = ([f"{entry_name}/{name}"
                            for name in names]
                           if names else [entry_name])
                for target in targets:
                    try:
                        info = os.stat(os.path.join(base, target))
                    except OSError:
                        continue
                    if not _stat.S_ISREG(info.st_mode):
                        return f"{sub}/{target}"
    if root:
        # Root attribute/ignore files status reads on every
        # run. (Nested ones are read as status traverses; a
        # FIFO there still bounds out at the status timeout
        # and fails classified, it cannot hang the check.)
        for name in (".gitignore", ".gitattributes",
                     ".gitmodules"):
            try:
                info = os.stat(os.path.join(root, name))
            except OSError:
                continue
            if not _stat.S_ISREG(info.st_mode):
                return name
    return None


def _git_lock_files(*dirs):
    """Stale/in-flight lock files in git dir(s): an index.lock or
    HEAD.lock left by a crashed (or running) git operation read
    clean with the receipt silent. Named, never counted dirty --
    the tree really is clean, another operation may not be done."""
    locks = []
    for directory in dirs:
        if not directory:
            continue
        for name in ("index.lock", "HEAD.lock", "config.lock",
                     "packed-refs.lock", "shallow.lock"):
            if name not in locks and os.path.lexists(
                    os.path.join(directory, name)):
                locks.append(name)
        # A ref lock (refs/heads/main.lock) means a ref update
        # is in flight or crashed: the branch evidence may be
        # mid-move. Bounded walk, symlinks not followed.
        refs_dir = os.path.join(directory, "refs")
        visited = 0
        for dirpath, dirnames, filenames in os.walk(refs_dir):
            dirnames[:] = [d for d in dirnames
                           if not os.path.islink(
                               os.path.join(dirpath, d))]
            for name in heapq.nsmallest(
                    4097 - visited, filenames):
                visited += 1
                if visited > 4096 or len(locks) >= 20:
                    break
                if name.endswith(".lock"):
                    rel = os.path.relpath(
                        os.path.join(dirpath, name),
                        directory).replace(os.sep, "/")
                    if rel not in locks:
                        locks.append(rel)
            if visited > 4096 or len(locks) >= 20:
                break
    return locks


def _git_in_progress(git_dir):
    """Unfinished-operation labels from per-worktree state files
    (merge/cherry-pick/revert/rebase/bisect/sequencer). A merge
    stopped with --no-commit -s ours, a rebase stopped at a
    break, and a bisect in flight all leave a clean porcelain,
    so clean:true passed with the receipt silent -- unlike a
    stash, which has always been named. Named, never counted
    dirty: the tree really is clean, the operation is not done."""
    labels = []
    for name, label in (("MERGE_HEAD", "merge"),
                        ("MERGE_MODE", "merge"),
                        ("CHERRY_PICK_HEAD", "cherry-pick"),
                        ("REVERT_HEAD", "revert"),
                        ("rebase-merge", "rebase"),
                        ("rebase-apply", "rebase-apply"),
                        ("REBASE_HEAD", "rebase"),
                        ("BISECT_LOG", "bisect"),
                        # A bisect whose log was deleted (or not
                        # yet written) still carries its start/
                        # names/terms state files.
                        ("BISECT_START", "bisect"),
                        ("BISECT_NAMES", "bisect"),
                        ("BISECT_TERMS", "bisect"),
                        ("sequencer", "sequencer"),
                        # A squash merge leaves no MERGE_HEAD, only
                        # SQUASH_MSG (removed by the commit that
                        # finishes it): an identical-result squash
                        # read clean, receipt silent.
                        ("SQUASH_MSG", "squash-merge")):
        if label not in labels and os.path.lexists(
                os.path.join(git_dir, name)):
            labels.append(label)
    if not labels and os.path.lexists(
            os.path.join(git_dir, "MERGE_MSG")):
        # cherry-pick -n / revert -n whose result is already in
        # HEAD leave only MERGE_MSG (AUTO_MERGE also survives a
        # finished cherry-pick, so it proves nothing alone).
        # MERGE_MSG is removed by the commit/abort that finishes
        # the operation; alone, it is an uncommitted operation.
        labels.append("merge-message")
    return labels


def _git_worktree_root(path):
    """Worktree root for `path` from the filesystem alone: the
    nearest ancestor carrying a .git entry, mirroring git
    discovery. None when there is none, when `path` is inside
    that .git directory, or when `path` itself is a bare git
    dir nested in some other tree -- in those shapes git's own
    refusal (must run in a work tree / bare) is the evidence
    and must not be overridden into judging a parent tree."""
    real = os.path.realpath(path)
    current = real
    while True:
        dot = os.path.join(current, ".git")
        if os.path.lexists(dot):
            if real == dot or real.startswith(dot + os.sep):
                return None
            return current
        if current == real and os.path.lexists(
                os.path.join(real, "HEAD")) and os.path.isdir(
                os.path.join(real, "objects")) and os.path.isdir(
                os.path.join(real, "refs")):
            return None
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def _git(path: str, *args: str,
         extra_overrides=(),
         input_text=None,
         errors="replace") -> subprocess.CompletedProcess:
    # A repo is claim-supplied input: its .git/config must not turn a
    # read-only status into code execution (core.fsmonitor, hooks,
    # pager, ext:: transport, credential helpers) or hide changes
    # (core.fileMode=false hiding a chmod, core.ignorecase=true on a
    # case-sensitive filesystem hiding a case-twin untracked file,
    # core.quotePath=false emitting raw non-UTF-8 filenames).
    # -c overrides repo-local config for every invocation. The
    # judged tree is pinned with GIT_WORK_TREE below: a -c
    # core.worktree override (blank or the real root) does NOT
    # beat core.worktree in .git/config or config.worktree --
    # real git reads the file value during setup and status
    # judged a different, clean tree (the sandbox git wrapper
    # strips that config, so only CI saw it). Ambient GIT_*
    # variables are scrubbed too: a GIT_DIR/GIT_WORK_TREE
    # inherited from a hook or
    # CI environment would silently point the check at another repo,
    # GIT_NO_REPLACE_OBJECTS stops refs/replace/* grafts and
    # GIT_GRAFT_FILE=<devnull> stops .git/info/grafts from making a
    # dangling commit look like a HEAD ancestor.
    # Resolve git safely and run the resolved path: a bare "git"
    # re-searches PATH in execvp, where an empty entry means the
    # cwd and a planted ./git would fake the repo evidence. The
    # child PATH is sanitized too, so git's own helper lookup
    # cannot fall into the same trap.
    git = safe_which("git")
    if not git:
        raise FileNotFoundError(
            "git is not installed; git check cannot verify "
            "the repository")
    env = safe_env({k: v for k, v in os.environ.items()
                    if not k.startswith("GIT_")})
    env["GIT_TERMINAL_PROMPT"] = "0"
    # Env beats config: pager.<cmd> in repo config must not turn
    # log/tag/stash into code execution if a future caller ever
    # runs git attached to a tty (today stdout is a pipe).
    env["GIT_PAGER"] = "cat"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["GIT_GRAFT_FILE"] = os.devnull
    # Empty allowlist, not just -c protocol.allow=never below: a
    # per-protocol key in repo config (protocol.file.allow=always,
    # protocol.ext.allow=always) is more specific than the generic
    # key and wins over it regardless of source, so a promisor
    # lazy fetch could still run a transport (ext:: is a command).
    # GIT_ALLOW_PROTOCOL overrides every protocol.* config.
    env["GIT_ALLOW_PROTOCOL"] = ""
    # Pin the judged tree to the .git ancestor of the claim
    # path (see above): GIT_WORK_TREE is the one spelling git
    # setup honours over config/config.worktree core.worktree.
    # It also overrides core.bare=true, so _check_git re-checks
    # the effective core.bare from config and keeps the bare
    # failure for a main tree. No root found (bare git dir,
    # inside .git, not a repo): leave git to refuse as before.
    worktree_root = _git_worktree_root(path)
    if worktree_root:
        env["GIT_WORK_TREE"] = worktree_root
    overrides = ["-c", "core.fsmonitor=false",
                 "-c", "core.hooksPath=/dev/null",
                 "-c", "core.pager=cat",
                 "-c", "core.quotePath=true",
                 "-c", "core.worktree=",
                 "-c", "core.untrackedCache=false",
                 "-c", "core.checkStat=default",
                 "-c", "color.ui=false",
                 # Read-only local proof never needs transport:
                 # a partial clone's promisor remote must not turn
                 # status/log into a network fetch (lazy object
                 # fetch) — missing objects fail closed instead.
                 "-c", "protocol.allow=never",
                 "-c", "credential.helper=",
                 # Repo config must not transcode the HEAD subject
                 # evidence into another encoding (mojibake/spoof).
                 "-c", "i18n.logOutputEncoding=UTF-8",
                 # log.showSignature + gpg.program in repo config
                 # would run that program while reading the HEAD
                 # subject (and stash list); never verify here.
                 "-c", "log.showSignature=false",
                 # trace2 targets in repo config would make a
                 # read-only check append to a repo-chosen path.
                 "-c", "trace2.eventTarget=",
                 "-c", "trace2.normalTarget=",
                 "-c", "trace2.perfTarget=",
                 # Rename detection decides changed_files: local
                 # status.renames=false (or a tiny
                 # diff.renameLimit) splits one staged rename
                 # into D+A, so changed_files_max: 1 failed on a
                 # single rename, and renames=copies would pair
                 # copies instead. Pin git's defaults so the
                 # count is a property of the tree, not of
                 # repo-local (or operator) config.
                 "-c", "status.renames=true",
                 "-c", "diff.renames=true",
                 "-c", "diff.renameLimit=1000",
                 # Judge the repo's own index: a local
                 # core.indexFile redirect (like core.worktree)
                 # swaps in another index, reclassifying staged
                 # work and splitting a staged rename into D+??.
                 "-c", "core.indexFile=",
                 # The commit-graph and multi-pack-index are
                 # caches git trusts without re-reading objects:
                 # a crafted commit-graph (valid checksum, false
                 # parent edge) forged rev-list/commit_count
                 # evidence, the cache analogue of grafts/replace
                 # refs. Read objects, not caches.
                 "-c", "core.commitGraph=false",
                 "-c", "core.multiPackIndex=false",
                 # contains_commit ambiguity is detected from
                 # git's warning; repo config must not silence it.
                 "-c", "core.warnAmbiguousRefs=true",
                 # GIT_GRAFT_FILE=<devnull> above makes git print
                 # a 7-line grafts-deprecation hint on EVERY
                 # status, polluting status_warnings on clean
                 # repos and crowding real warnings out of the
                 # cap. The grafts file itself is named in
                 # evidence instead (grafts_file).
                 "-c", "advice.graftFileDeprecated=false"]
    if os.name == "posix":
        # On Windows the exec bit does not exist; forcing fileMode
        # there would invent mode changes. On POSIX a mode change
        # is a real change and repo config must not hide it.
        # core.trustctime=false would hide a same-size edit whose
        # mtime was restored to the index value (ctime differs).
        overrides += ["-c", "core.fileMode=true",
                      "-c", "core.symlinks=true",
                      "-c", "core.trustctime=true"]
    if sys.platform.startswith("linux"):
        # Linux filesystems are case-sensitive in practice; a repo
        # config claiming otherwise hides case-twin files. (macOS
        # and Windows default filesystems really are insensitive,
        # so forcing this there would invent dirt.)
        overrides += ["-c", "core.ignorecase=false"]
    overrides += list(extra_overrides)
    try:
        return subprocess.run(
            # --no-optional-locks: a read-only check must not take
            # the index lock (status refreshing the index), or
            # parallel git checks on one repo fail each other with
            # index.lock errors and the verifier mutates the repo
            # it is only inspecting.
            [git, "--no-optional-locks", *overrides, "-C", path,
             *args],
            input=input_text,
            # utf-8 explicitly: the locale encoding would mangle
            # valid UTF-8 names under an ASCII locale. Callers
            # reading paths/refs/config pass
            # errors="surrogateescape" so non-UTF-8 names stay
            # distinct (two untracked files b"\xff.txt" and
            # b"\xfe.txt" both decoded to the same U+FFFD name
            # and changed_files counted 2 of 3, passing a
            # changed_files_max: 2 bound) and round-trip through
            # argv/stdin/filesystem joins; display strings go
            # through _git_display.
            capture_output=True, text=True, encoding="utf-8",
            errors=errors, timeout=60, env=env)
    except subprocess.TimeoutExpired:
        # A huge/slow repo must FAIL classified with the evidence
        # gathered so far, not crash the check into an empty
        # "check errored" receipt.
        return subprocess.CompletedProcess(
            args, 124, stdout="",
            stderr=f"git {args[0] if args else ''} timed out "
                   f"after 60s in {_git_display(path)}")
    except OSError as exc:
        return subprocess.CompletedProcess(
            args, 127, stdout="",
            stderr=f"git could not run in {_git_display(path)}: {exc}")


def _git_local_config(path, extra=None):
    """(filter driver names, sparse flag, unneutralizable names)
    from repo-local config only; promisor remotes are added to
    extra["promisor_remotes"] when a dict is passed. A clean/process
    filter defined
    in .git/config is repo-supplied code: git status hashing a
    same-size edit runs it. Drivers from global/system config
    (the usual git-lfs install) are the user's own and stay.
    Reading config executes nothing."""
    names, bad_names, sparse = set(), set(), False
    # Promisor validity mirrors what git itself will lazy-fetch
    # from (probed): extensions.partialclone naming a remote OR
    # remote.<name>.promisor=true enables fetching, a later
    # promisor=false does not revoke it, but a later empty
    # extensions.partialclone does -- and either way the remote
    # needs a url. The old any-mention set exempted missing
    # objects for a promisor remote that does not exist, has no
    # url, or was emptied away: clean passed over a hollow repo
    # no promisor could supply.
    partialclone_remote = None
    promisor_flagged, remote_urls = set(), set()
    entries = []
    # Full list with scopes, not --local/--worktree: those scopes
    # do NOT expand include.path/includeIf, so a filter driver
    # defined in an included file (repo-controlled, via the
    # include line in .git/config) escaped neutralization while
    # status still honoured it. Included entries report scope
    # "local"; config.worktree entries report "worktree" when
    # extensions.worktreeConfig is on; global/system drivers
    # (git-lfs) keep their own scope and stay untouched.
    proc = _git(path, "config", "--null", "--list", "--show-scope",
                errors="surrogateescape")
    if proc.returncode == 0:
        # -z format: scope NUL key\nvalue NUL, repeated.
        tokens = proc.stdout.split("\0")
        for scope, entry in zip(tokens[::2], tokens[1::2]):
            if scope in ("local", "worktree"):
                entries.append(entry)
    else:
        # Malformed included file etc.: fall back to the scopes
        # that do not expand includes so drivers defined directly
        # in .git/config are still neutralized.
        for scope in ("--local", "--worktree"):
            proc = _git(path, "config", scope, "--null", "--list",
                        errors="surrogateescape")
            if proc.returncode == 0:
                entries.extend(proc.stdout.split("\0"))
    for entry in entries:
        key, _, value = entry.partition("\n")
        key = key.strip()
        if key.lower() == "core.sparsecheckout":
            sparse = value.strip().lower() in ("true", "yes", "on",
                                                "1")
        elif key.lower() == "core.attributesfile":
            # A repo-local attributes file redirect defines
            # attributes (filter/text/eol/...) from an uncommitted
            # file outside the repo: status and the LFS check-attr
            # would judge by rules the receipt cannot see. The
            # operator's global attributes file is theirs (like
            # global LFS drivers) and stays; a local one is
            # neutralized by the caller.
            if extra is not None and value.strip():
                extra["local_attributes_file"] = True
        elif key.lower() in ("core.autocrlf", "core.eol",
                             "core.excludesfile"):
            # Repo-local line-ending/ignore redirects decide
            # clean invisibly, like info/attributes: a local
            # core.autocrlf=true (or core.eol=crlf under a text
            # rule) renormalizes a CRLF worktree to the index
            # blob, and a local core.excludesFile hides untracked
            # work behind ignored_files with nothing saying the
            # ignore source was an uncommitted redirect rather
            # than a committed .gitignore. Named, never
            # neutralized or counted dirty: a Windows checkout
            # legitimately carries autocrlf, and pinning it off
            # would read that whole tree dirty. The operator's
            # global values are theirs and stay unnamed. Last
            # value wins, as git reads it.
            if extra is not None:
                lowered = value.strip().lower()
                if key.lower() == "core.autocrlf":
                    extra["local_autocrlf"] = lowered in (
                        "true", "yes", "on", "1", "input")
                elif key.lower() == "core.eol":
                    extra["local_eol"] = lowered in ("lf", "crlf")
                else:
                    extra["local_excludes_file"] = bool(
                        value.strip())
        elif key.lower() == "extensions.partialclone":
            # Partial clone: objects may be absent locally and
            # borrowed from the promisor on demand. Transport is
            # disabled in _git, so the receipt must name it.
            # Last value wins; an empty one clears the remote.
            partialclone_remote = value.strip() or None
        elif key.startswith("remote.") and \
                key.lower().endswith(".promisor"):
            if value.strip().lower() in ("true", "yes", "on", "1"):
                promisor_flagged.add(key[7:-9])
        elif key.startswith("remote.") and \
                key.lower().endswith(".url"):
            if value.strip():
                remote_urls.add(key[7:-4])
        elif key.startswith("filter.") and "." in key[7:]:
            name, _, kind = key[7:].rpartition(".")
            if kind not in ("clean", "smudge", "process"):
                continue
            # .gitattributes references a filter by any
            # whitespace-free token (evil+1, -evil, evil:1 all
            # work; a non-UTF-8 name byte rides as a surrogate
            # and the -c override re-emits the raw byte, where
            # a U+FFFD spelling would neutralize a driver that
            # does not exist and let the real one execute), and
            # -c can re-emit any such name except one
            # containing "=" (the -c parser splits there). A name
            # with whitespace cannot be referenced from attributes
            # at all; a "=" name can be referenced but cannot be
            # neutralized, so the caller must fail closed rather
            # than let status execute it.
            if re.fullmatch(r"[^\s=]+", name):
                names.add(name)
            elif "=" in name and not re.search(r"\s", name):
                bad_names.add(name)
    if extra is not None:
        extra["promisor_remotes"] = {
            name for name in promisor_flagged | (
                {partialclone_remote} if partialclone_remote
                else set())
            if name in remote_urls}
    return names, sparse, bad_names


def _git_sparse_included(path, rel_paths):
    """Subset of rel_paths the repo's sparse-checkout patterns
    INCLUDE, or None when that cannot be verified. The sparse
    flag alone proves nothing: core.sparseCheckout=true set by
    hand (no pattern file) plus skip-worktree hid a deletion
    behind clean:true, and so did deleting a file the patterns
    include. check-rules answers from the real patterns."""
    # rel_paths may carry surrogateescape bytes; stdin/stdout
    # round-trip them raw, so a non-UTF-8 sparse-excluded name
    # verifies like any other instead of reading as a hidden
    # deletion.
    proc = _git(path, "sparse-checkout", "check-rules", "-z",
                input_text="\0".join(rel_paths) + "\0",
                errors="surrogateescape")
    if proc.returncode == 0:
        return {p for p in proc.stdout.split("\0") if p}
    # Old git without check-rules: trust sparse only when a real
    # pattern file exists (the manual-flag attack has none).
    detail = (proc.stderr or "").lower()
    if "unknown" in detail or "usage" in detail:
        git_path = _git(path, "rev-parse", "--git-path",
                        "info/sparse-checkout",
                        errors="surrogateescape")
        if git_path.returncode == 0:
            pattern_file = git_path.stdout.strip()
            if not os.path.isabs(pattern_file):
                pattern_file = os.path.join(path, pattern_file)
            try:
                if os.path.getsize(pattern_file) > 0:
                    return set()
            except OSError:
                pass
    return None


def _git_dirs_fs(directory):
    """(git_dir, common_dir, problem) for a worktree/submodule
    directory, from the filesystem alone (no git invocation):
    .git may be a directory or a "gitdir: <path>" file, and a
    linked gitdir's commondir file points at the shared dir.
    Bounded regular files only -- a FIFO .git/commondir must
    not hang the preflight that exists to avoid hangs. problem
    is ".git" when the .git entry itself exists but is neither
    a directory nor a regular file (git discovery blocks
    reading a FIFO .git); dirs are None when unreadable."""

    def read_small(path):
        try:
            if not _stat.S_ISREG(os.stat(path).st_mode):
                return None
            fd = os.open(path, os.O_RDONLY
                         | getattr(os, "O_NONBLOCK", 0))
            try:
                if not _stat.S_ISREG(os.fstat(fd).st_mode):
                    return None
                return os.read(fd, 4096).decode(
                    "utf-8", "surrogateescape")
            finally:
                os.close(fd)
        except OSError:
            return None

    dot = os.path.join(directory, ".git")
    if os.path.isdir(dot):
        git_dir = dot
    else:
        try:
            dot_info = os.stat(dot)
        except OSError:
            return None, None, None
        if not _stat.S_ISREG(dot_info.st_mode):
            return None, None, ".git"
        text = read_small(dot)
        if not text or not text.startswith("gitdir:"):
            return None, None, None
        target = text[len("gitdir:"):].strip()
        git_dir = target if os.path.isabs(target) else os.path.join(
            directory, target)
    common = read_small(os.path.join(git_dir, "commondir"))
    if common and common.strip():
        target = common.strip()
        common_dir = target if os.path.isabs(target) else \
            os.path.join(git_dir, target)
        return git_dir, common_dir, None
    return git_dir, git_dir, None


def _git_fs_preflight(path):
    """(problem_label, repo_root_candidate) from the filesystem
    alone, before any git invocation: the nearest ancestor
    carrying a .git entry is the repo git discovery would find
    (ambient GIT_* is scrubbed, so nothing redirects it), and
    a non-regular git-dir file there would block the first
    git command that reads it -- config/packed-refs/HEAD
    included, so this cannot wait for rev-parse to name the
    dirs. A bare git dir passed as the path itself is checked
    the same way. No .git found: (None, None), git judges."""
    real = os.path.realpath(path)
    current = real
    while True:
        if os.path.lexists(os.path.join(current, ".git")):
            git_dir, common_dir, problem = _git_dirs_fs(current)
            if problem:
                return problem, current
            if git_dir:
                problem = _git_dir_problem(
                    git_dir, common_dir, root=current)
                if problem:
                    return problem, current
            return None, current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    if os.path.lexists(os.path.join(real, "HEAD")) \
            and os.path.isdir(os.path.join(real, "objects")) \
            and os.path.isdir(os.path.join(real, "refs")):
        problem = _git_dir_problem(real, real)
        if problem:
            return problem, real
    return None, None


def _git_submodule_walk(repo_root):
    """Initialized/uninitialized submodules via index gitlinks
    (mode 160000), recursively, depth/count capped. Parent status
    alone cannot see assume-unchanged edits or info/exclude-hidden
    files inside a submodule, so the check inspects each one.
    Paths escaping the repo (symlinked gitlink) are not followed:
    parent status already reports that as a type change.
    Returns (subs, truncated, blocked, blocked_files): the
    depth/count caps and any ls-files failure make the scan
    incomplete, and the caller must not let clean:true pass on
    a partial scan. blocked lists initialized submodules whose
    alternates file is not a regular file, blocked_files
    (rel, label) pairs for any other non-regular git-dir file
    (a FIFO packed-refs/config/index in the submodule): any
    git call touching them (including the parent's own status
    recursion) blocks until the 60s timeout, so the caller
    fails fast before status, like the checked repo itself."""
    subs, stack, seen = [], [(repo_root, "", 0)], set()
    truncated = False
    blocked = []
    blocked_files = []
    root_real = os.path.realpath(repo_root)
    while stack:
        directory, prefix, depth = stack.pop()
        proc = _git(directory, "ls-files", "--stage", "-z",
                    errors="surrogateescape")
        if proc.returncode != 0:
            truncated = True
            continue
        for field in proc.stdout.split("\0"):
            meta, tab, rel = field.partition("\t")
            parts = meta.split()
            if not tab or len(parts) < 2 or parts[0] != "160000":
                continue
            full_rel = prefix + rel
            if any(s[0] == full_rel for s in subs):
                continue
            if len(subs) >= 50 or depth > 5:
                # A gitlink exists that will not be inspected:
                # hidden edits inside it are unproven either way.
                truncated = True
                continue
            sub_dir = os.path.join(directory, rel)
            real = os.path.realpath(sub_dir)
            inside = real.startswith(root_real + os.sep)
            initialized = bool(
                inside and os.path.isdir(sub_dir)
                and os.path.lexists(os.path.join(sub_dir, ".git")))
            # parts[1] is the index gitlink sha: the caller needs
            # it to tell "submodule HEAD moved" from "files inside
            # the submodule are dirty" when counting changed files.
            subs.append((full_rel, sub_dir, initialized, parts[1]))
            if initialized and real not in seen:
                seen.add(real)
                sub_git_dir, common, problem = \
                    _git_dirs_fs(sub_dir)
                if problem:
                    blocked_files.append((full_rel, problem))
                    continue
                if common and _git_alternates(common)[1] == \
                        "not a regular file":
                    blocked.append(full_rel)
                    continue
                if sub_git_dir:
                    problem = _git_dir_problem(
                        sub_git_dir, common, root=sub_dir)
                    if problem:
                        blocked_files.append((full_rel, problem))
                        continue
                stack.append((sub_dir, full_rel + "/", depth + 1))
    return subs, truncated, blocked, blocked_files


# ------------------------------------------------------- test guard --
# Opt-in test-weakening guard (git check field `test_guard`).
# Loosened/deleted/skipped tests are the most-measured way agents
# game "tests pass", but legitimate refactors delete and move tests
# too, so this is NEVER on by default: a claim opts in with
# test_guard: true (zero allowances) or an object declaring
# allowances plus a reason, which the receipt records. The guard
# compares test files at a base commit (test_guard.base, else
# contains_commit, else HEAD) against the working tree as it stands
# (tracked + untracked, ignored files excluded): assertion totals,
# test counts, skip/xfail markers, and deleted test files.
# Language coverage is deliberately narrow and documented --
# Python, JS/TS, Go, Rust patterns below; anything else is ignored,
# never guessed at. Counting is textual: an assertion inside a
# comment or string counts, and a helper that asserts on behalf of
# many tests counts once. It is a weakening tripwire, not a proof
# the tests are good.

_TEST_GUARD_KEYS = {"base", "allow_test_deletions",
                    "allow_assertion_drop_pct", "allow_skips_added",
                    "allow_test_count_drop", "reason"}
_TEST_GUARD_MAX_FILES = 2000
_TEST_GUARD_MAX_BYTES = 2 * 1024 * 1024
_TEST_GUARD_LANGS = {".py": "python", ".js": "javascript",
                     ".jsx": "javascript", ".mjs": "javascript",
                     ".cjs": "javascript", ".ts": "typescript",
                     ".tsx": "typescript", ".go": "go",
                     ".rs": "rust"}
_TEST_GUARD_DIRS = {"tests", "test", "__tests__", "spec", "specs",
                    "testing"}
_TEST_GUARD_PATTERNS = {
    "python": {
        "assertions": re.compile(
            r"\bassert\s|\bassert\w*\s*\(|self\.assert\w+\s*\("
            r"|pytest\.raises\s*\(|assertRaises\w*\s*\("),
        "skips": re.compile(
            r"pytest\.mark\.(?:skip|skipif|xfail)\b"
            r"|pytest\.(?:skip|xfail)\s*\("
            r"|unittest\.(?:skip|skipIf|skipUnless|expectedFailure)\b"
            r"|@(?:skip|skipIf|skipUnless|expectedFailure)\b"),
        "tests": re.compile(
            r"^\s*(?:async\s+)?def\s+test\w*\s*\(", re.MULTILINE),
    },
    "javascript": {
        "assertions": re.compile(
            r"\bexpect\s*\(|\bassert(?:\.\w+)?\s*\("
            r"|\.should\b|\bshould\s*\("),
        "skips": re.compile(
            r"\b(?:it|test|describe|context)\.skip\s*\("
            r"|\b(?:xit|xdescribe|xtest)\s*\("
            r"|\b(?:it|test)\.todo\s*\("),
        "tests": re.compile(
            r"\b(?:it|test)(?:\.\w+)?\s*\("),
    },
    "typescript": None,  # filled from javascript below
    "go": {
        "assertions": re.compile(
            r"\bt\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\s*\("
            r"|\b(?:assert|require)\.\w+\s*\("),
        "skips": re.compile(r"\bt\.Skip(?:f|Now)?\s*\("),
        "tests": re.compile(
            r"^func\s+(?:Test|Fuzz)\w*\s*\(", re.MULTILINE),
    },
    "rust": {
        "assertions": re.compile(
            r"\b(?:debug_)?assert(?:_eq|_ne)?!\s*\("),
        "skips": re.compile(r"#\[\s*ignore\b"),
        "tests": re.compile(r"#\[\s*test\s*\]"),
    },
}
_TEST_GUARD_PATTERNS["typescript"] = _TEST_GUARD_PATTERNS["javascript"]


def _test_guard_config(check):
    """(config, error): config None when the guard is off (absent
    or false -- the default, behaviour unchanged), else a dict of
    resolved allowances. Invalid shapes are an error, never a
    silently weaker guard; claim validation shares this so a claim
    file and a direct run_check judge the same shapes."""
    raw = check.get("test_guard")
    if raw is None or raw is False:
        return None, None
    config = {"base": None, "allow_test_deletions": False,
              "allow_assertion_drop_pct": 0, "allow_skips_added": 0,
              "allow_test_count_drop": 0, "reason": None}
    if raw is True:
        return config, None
    if not isinstance(raw, dict):
        return None, ("git test_guard must be true, false, or an "
                      "object of allowances")
    unknown = sorted(set(raw) - _TEST_GUARD_KEYS)
    if unknown:
        return None, (f"git test_guard has unknown field(s) "
                      f"{unknown}; known fields are "
                      f"{sorted(_TEST_GUARD_KEYS)}")
    base = raw.get("base")
    if base is not None and (not isinstance(base, str) or not base
                             or base.startswith("-")
                             or any(ch.isspace() or ord(ch) < 32
                                    or ord(ch) == 127
                                    for ch in base)):
        return None, ("git test_guard.base must be a ref/sha "
                      "without leading '-' or whitespace")
    config["base"] = base
    deletions = raw.get("allow_test_deletions", False)
    if not isinstance(deletions, bool):
        return None, "git test_guard.allow_test_deletions must be true/false"
    config["allow_test_deletions"] = deletions
    pct = raw.get("allow_assertion_drop_pct", 0)
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) \
            or not math.isfinite(pct) or not 0 <= pct <= 100:
        return None, ("git test_guard.allow_assertion_drop_pct "
                      "must be a number 0-100")
    config["allow_assertion_drop_pct"] = pct
    for field_name in ("allow_skips_added", "allow_test_count_drop"):
        value = raw.get(field_name, 0)
        if isinstance(value, bool) or not isinstance(value, int) \
                or value < 0 or value > 2**1024 - 2**970 - 1:
            return None, (f"git test_guard.{field_name} must be "
                          f"an integer >= 0 within float range")
        config[field_name] = value
    reason = raw.get("reason")
    if reason is not None and (not isinstance(reason, str)
                               or not reason.strip()
                               or len(reason) > 500):
        return None, ("git test_guard.reason must be a non-empty "
                      "string of at most 500 characters")
    config["reason"] = reason.strip() if reason else None
    # The escape hatch is a declaration, not a silent knob: any
    # allowance past the zero defaults must say why, and the
    # receipt records both. A weakening the reviewer cannot see
    # declared is exactly what the guard exists to surface.
    if (config["allow_test_deletions"]
            or config["allow_assertion_drop_pct"] > 0
            or config["allow_skips_added"] > 0
            or config["allow_test_count_drop"] > 0) \
            and not config["reason"]:
        return None, ("git test_guard allowances require a reason "
                      "(the declaration is recorded in the "
                      "receipt); add test_guard.reason")
    return config, None


def _test_guard_lang(path):
    """Language when `path` is a test file by location/name, the
    string "rust-candidate" for a .rs file whose test status
    depends on content (inline #[test] modules), else None.
    Unknown languages return None: ignored, not guessed."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    if not parts:
        return None
    name = parts[-1].lower()
    ext = os.path.splitext(name)[1]
    lang = _TEST_GUARD_LANGS.get(ext)
    if lang is None:
        return None
    in_test_dir = any(p.lower() in _TEST_GUARD_DIRS
                      for p in parts[:-1])
    named = (
        (lang == "python" and (name.startswith("test_")
                               or name.endswith("_test.py")
                               or name == "conftest.py"))
        or (lang in ("javascript", "typescript")
            and (".test." in name or ".spec." in name))
        or (lang == "go" and name.endswith("_test.go"))
        or (lang == "rust" and name.endswith("_test.rs")))
    if in_test_dir or named:
        return lang
    if lang == "rust":
        return "rust-candidate"
    return None


def _test_guard_counts(lang, text):
    patterns = _TEST_GUARD_PATTERNS[lang]
    return {kind: len(pattern.findall(text))
            for kind, pattern in patterns.items()}


def _test_guard_scan(texts):
    """{path: {lang, assertions, skips, tests}} for the test files
    among candidate {path: text}; non-test files drop out."""
    scanned = {}
    for path, text in texts.items():
        lang = _test_guard_lang(path)
        if lang is None:
            continue
        if lang == "rust-candidate":
            if "#[test]" not in text and "#[cfg(test)]" not in text:
                continue
            lang = "rust"
        scanned[path] = {"lang": lang,
                         **_test_guard_counts(lang, text)}
    return scanned


def _run_test_guard(check, path, repo_root, config):
    """(evidence, failures) for an opted-in guard. Fail closed:
    an unresolvable base, an unreadable/oversize test file, or a
    scan cap makes the guard unproven, never a quiet pass."""
    base = config["base"] or check.get("contains_commit") or "HEAD"
    base_source = ("test_guard.base" if config["base"]
                   else "contains_commit"
                   if check.get("contains_commit") else "HEAD")
    evidence = {"base": _git_display(base), "base_source": base_source,
                "allowances": {
                    "allow_test_deletions":
                        config["allow_test_deletions"],
                    "allow_assertion_drop_pct":
                        config["allow_assertion_drop_pct"],
                    "allow_skips_added": config["allow_skips_added"],
                    "allow_test_count_drop":
                        config["allow_test_count_drop"]},
                "reason": config["reason"]}
    if not isinstance(base, str) or base.startswith("-"):
        return evidence, [f"test_guard base {_git_display(base)!r} "
                          f"is not a usable ref/sha"]
    resolved = _git(path, "rev-parse", "--verify", f"{base}^{{commit}}")
    if resolved.returncode != 0 or not resolved.stdout.strip():
        evidence["base_found"] = False
        return evidence, [
            f"test_guard base {_git_display(base)!r} is not a commit "
            f"in this repo; test weakening since it is unproven"]
    base_sha = resolved.stdout.strip().splitlines()[0]
    evidence["base_sha"] = base_sha

    # Base candidates with sizes, so an oversize blob is named
    # before it is read into memory.
    tree = _git(path, "ls-tree", "-r", "-z", "-l", base_sha,
                errors="surrogateescape")
    if tree.returncode != 0:
        return evidence, ["test_guard could not list the base "
                          "tree; test weakening is unproven"]
    base_texts, oversize = {}, []
    for entry in tree.stdout.split("\0"):
        meta, tab, rel = entry.partition("\t")
        fields = meta.split()
        if not tab or len(fields) < 4 or fields[1] != "blob":
            continue
        if _test_guard_lang(rel) is None:
            continue
        try:
            size = int(fields[3])
        except ValueError:
            continue
        if size > _TEST_GUARD_MAX_BYTES:
            oversize.append(rel)
            continue
        base_texts[rel] = None  # filled below, after the cap check
    # Current candidates: tracked (index) + untracked, ignored
    # excluded. A tracked file deleted from the worktree is still
    # in the index listing; isfile filters it into "deleted".
    listing = _git(path, "ls-files", "-co", "--exclude-standard",
                   "-z", errors="surrogateescape")
    if listing.returncode != 0:
        return evidence, ["test_guard could not list working-tree "
                          "files; test weakening is unproven"]
    current_paths = []
    for rel in listing.stdout.split("\0"):
        if not rel or _test_guard_lang(rel) is None:
            continue
        full = os.path.join(repo_root, rel)
        if os.path.isfile(full):
            current_paths.append(rel)
    if len(base_texts) > _TEST_GUARD_MAX_FILES \
            or len(current_paths) > _TEST_GUARD_MAX_FILES:
        return evidence, [
            f"test_guard scan cap reached "
            f"({_TEST_GUARD_MAX_FILES} candidate files); test "
            f"weakening is unproven for the unscanned rest"]
    for rel in list(base_texts):
        blob = _git(path, "cat-file", "blob", f"{base_sha}:{rel}",
                    errors="surrogateescape")
        if blob.returncode != 0:
            return evidence, [
                f"test_guard could not read base version of "
                f"{_git_display(rel)}; test weakening is unproven"]
        base_texts[rel] = blob.stdout
    current_texts = {}
    for rel in current_paths:
        full = os.path.join(repo_root, rel)
        try:
            if os.path.getsize(full) > _TEST_GUARD_MAX_BYTES:
                oversize.append(rel)
                continue
            with open(full, encoding="utf-8",
                      errors="replace") as handle:
                current_texts[rel] = handle.read()
        except OSError:
            oversize.append(rel)
    if oversize:
        evidence["unreadable_or_oversize"] = [
            _git_display(p) for p in sorted(set(oversize))[:20]]
        return evidence, [
            "test_guard could not scan test file(s) "
            + ", ".join(evidence["unreadable_or_oversize"][:5])
            + " (unreadable or over "
            f"{_TEST_GUARD_MAX_BYTES // (1024 * 1024)}MB); test "
            "weakening is unproven"]

    base_files = _test_guard_scan(base_texts)
    current_files = _test_guard_scan(current_texts)
    totals = {}
    for label, files in (("base", base_files),
                         ("current", current_files)):
        totals[label] = {
            kind: sum(f[kind] for f in files.values())
            for kind in ("assertions", "skips", "tests")}
    evidence["files"] = {"base": len(base_files),
                         "current": len(current_files)}
    evidence["languages"] = sorted(
        {f["lang"] for f in base_files.values()}
        | {f["lang"] for f in current_files.values()})
    if not base_files:
        evidence["no_base_test_files"] = True

    # Deleted test files, excusing a move/rename: a new test file
    # (not at base) carrying at least the deleted file's tests and
    # assertions in the same language is the same tests relocated.
    deleted = sorted(set(base_files) - set(current_files))
    new_files = sorted(set(current_files) - set(base_files))
    moved, remaining_new = [], list(new_files)
    still_deleted = []
    for rel in deleted:
        match = next(
            (n for n in remaining_new
             if current_files[n]["lang"] == base_files[rel]["lang"]
             and current_files[n]["tests"]
             >= base_files[rel]["tests"]
             and current_files[n]["assertions"]
             >= base_files[rel]["assertions"]), None)
        if match:
            remaining_new.remove(match)
            moved.append({"from": _git_display(rel),
                          "to": _git_display(match)})
        else:
            still_deleted.append(rel)
    evidence["deleted_test_files"] = [
        _git_display(p) for p in still_deleted[:20]]
    evidence["deleted_test_files_count"] = len(still_deleted)
    evidence["moved_test_files"] = moved[:20]

    base_a = totals["base"]["assertions"]
    drop_a = max(0, base_a - totals["current"]["assertions"])
    drop_pct = round(drop_a / base_a * 100, 2) if base_a else 0.0
    skips_added = max(0, totals["current"]["skips"]
                      - totals["base"]["skips"])
    tests_drop = max(0, totals["base"]["tests"]
                     - totals["current"]["tests"])
    evidence["assertions"] = {"base": base_a,
                              "current":
                                  totals["current"]["assertions"],
                              "drop": drop_a, "drop_pct": drop_pct}
    evidence["skips"] = {"base": totals["base"]["skips"],
                         "current": totals["current"]["skips"],
                         "added": skips_added}
    evidence["tests"] = {"base": totals["base"]["tests"],
                         "current": totals["current"]["tests"],
                         "drop": tests_drop}

    failures, declared = [], []
    checks = [
        (still_deleted and not config["allow_test_deletions"],
         bool(still_deleted),
         f"test_guard: {len(still_deleted)} test file(s) deleted "
         f"since {_git_display(base)}: "
         + ", ".join(evidence["deleted_test_files"][:5])
         + " (declare allow_test_deletions with a reason if this "
           "is a legitimate removal)"),
        (drop_pct > config["allow_assertion_drop_pct"] + 1e-9,
         drop_a > 0,
         f"test_guard: assertions dropped {base_a} -> "
         f"{totals['current']['assertions']} ({drop_pct}% > "
         f"allow_assertion_drop_pct "
         f"{config['allow_assertion_drop_pct']}) since "
         f"{_git_display(base)}"),
        (skips_added > config["allow_skips_added"],
         skips_added > 0,
         f"test_guard: {skips_added} skip/xfail marker(s) added "
         f"({totals['base']['skips']} -> "
         f"{totals['current']['skips']}, allowance "
         f"{config['allow_skips_added']}) since "
         f"{_git_display(base)}"),
        (tests_drop > config["allow_test_count_drop"],
         tests_drop > 0,
         f"test_guard: test count dropped "
         f"{totals['base']['tests']} -> "
         f"{totals['current']['tests']} (allowance "
         f"{config['allow_test_count_drop']}) since "
         f"{_git_display(base)}"),
    ]
    for over, happened, message in checks:
        if over:
            failures.append(message)
        elif happened:
            # Within a declared allowance: the receipt says so,
            # with the reason, instead of reading as untouched.
            declared.append(message.split(" (declare")[0])
    evidence["weakening_within_allowance"] = declared
    evidence["passed"] = not failures
    return evidence, failures


def _check_git(check, base_dir, bundle_dir, claim_path=None,
               bundle_root=None):
    """Git proof: the work is committed, on the claimed branch, clean.

    {type: git, path: repo, clean: true, branch: main,
     contains_commit: <sha-or-ref>, changed_files_max: 0,
     test_guard: true}  # opt-in test-weakening guard
    Evidence always records status porcelain, HEAD sha, and branch.
    Outside a repo (or git missing) this FAILs loudly, never passes.
    """
    path = _resolve(check["path"], base_dir)
    evidence = {"path": _git_display(path)}
    if not os.path.isdir(path):
        return evidence, [f"git path is not a directory: {_git_display(path)}"]
    if not safe_which("git"):
        return evidence, ["git is not installed; git check cannot "
                          "verify the repository"]
    # Fail fast on a non-regular git-dir file (FIFO packed-refs
    # /config/HEAD/index/a loose ref/...) BEFORE any git
    # invocation: git blocks opening it, each _git call only
    # bounds out at its 60s timeout, and the borrowed-state
    # scan once blocked on packed-refs forever. Filesystem
    # discovery mirrors git's own (nearest .git ancestor).
    preflight_problem, preflight_root = _git_fs_preflight(path)
    if preflight_problem:
        evidence["repo_root"] = _git_display(preflight_root)
        if preflight_problem == "objects/info/alternates":
            # Same evidence/failure shape the post-rev-parse
            # alternates fail-fast below always produced.
            evidence["object_alternates_unreadable"] = \
                "not a regular file"
            return evidence, [
                "git object alternates is not a regular file in "
                f"{_git_display(preflight_root)}; git would block "
                "reading it, so the repository cannot be verified"]
        evidence["git_dir_unreadable"] = _git_display(
            preflight_problem)
        return evidence, [
            f"git {_git_display(preflight_problem)} is not a "
            f"regular file in {_git_display(preflight_root)}; "
            "git would block reading it, so the repository "
            "cannot be verified"]
    top = _git(path, "rev-parse", "--show-toplevel",
               errors="surrogateescape")
    if top.returncode != 0:
        detail = (top.stderr or top.stdout).strip()[:300]
        if "dubious ownership" in detail:
            # safe.directory refusal is not "not a repo": name it
            # so the fix (trust the repo or fix ownership) is clear.
            return evidence, [
                f"git refuses repository at {_git_display(path)}: dubious "
                f"ownership (safe.directory); the check cannot "
                f"verify a repo git will not read"]
        bare = _git(path, "rev-parse", "--is-bare-repository")
        if bare.returncode == 0 and bare.stdout.strip() == "true":
            return evidence, [f"bare git repository has no working "
                              f"tree to verify: {_git_display(path)}"]
        if "must be run in a work tree" in detail:
            return evidence, [
                f"git path is inside a .git directory, not a "
                f"working tree: {_git_display(path)}"]
        if "not a git repository" in detail:
            # git's own two-line fatal ("...mount point /home\n
            # Stopping at filesystem boundary...") printed raw
            # escaped to \x0a with the mount path redacted into
            # nonsense; the fix is what a first-time author needs.
            return evidence, [
                f"not a git repository: {_git_display(path)} (point path at the "
                f"repo root or a directory inside it, or git init "
                f"there first)"]
        # Any other git refusal: one line, whitespace collapsed, so
        # the receipt never carries a raw multi-line stderr dump.
        detail = " ".join(detail.split())
        return evidence, [f"not a git repository: {_git_display(path)}"
                          + (f" ({detail})" if detail else "")]
    repo_root = top.stdout.strip()
    evidence["repo_root"] = _git_display(repo_root)
    # GIT_WORK_TREE pinning (see _git) also overrides
    # core.bare=true, which used to make rev-parse refuse a
    # main tree outright. Keep that failure: effective
    # core.bare (last non-command value, includes expanded)
    # on a tree whose .git is a directory/symlink is bare.
    # A .git FILE (linked worktree of a bare repo, submodule,
    # separate git dir) is a real worktree even when the
    # shared config says bare=true, and stays judged.
    dot_git = os.path.join(repo_root, ".git")
    try:
        dot_is_file = _stat.S_ISREG(os.stat(dot_git).st_mode) \
            and not os.path.islink(dot_git)
    except OSError:
        dot_is_file = False
    if not dot_is_file:
        bare_value = None
        cfg = _git(path, "config", "--null", "--list",
                   "--show-scope", errors="surrogateescape")
        if cfg.returncode == 0:
            tokens = cfg.stdout.split("\0")
            for scope, entry in zip(tokens[::2], tokens[1::2]):
                key, sep, value = entry.partition("\n")
                if scope != "command" and \
                        key.strip().lower() == "core.bare":
                    # No value at all is boolean true in git
                    # config; an explicit empty value is false.
                    bare_value = value.strip().lower() if sep \
                        else "true"
        if bare_value in ("true", "yes", "on") or (
                bare_value and bare_value.lstrip("-").isdigit()
                and int(bare_value) != 0):
            return evidence, [
                f"bare git repository has no working "
                f"tree to verify: {_git_display(path)}"]

    # Fail fast on a non-regular alternates file BEFORE any
    # object-touching command: git blocks opening a FIFO
    # alternates (rev-parse HEAD never returned), and the old
    # direct open() of it hung the check forever. rev-parse of
    # the git dirs touches no objects, so it is safe here; the
    # result is reused by the evidence block below.
    early_dirs = _git(path, "rev-parse", "--path-format=absolute",
                      "--git-common-dir", "--absolute-git-dir",
                      errors="surrogateescape")
    early_common = None
    if early_dirs.returncode == 0:
        early_lines = early_dirs.stdout.splitlines()
        if len(early_lines) >= 2:
            early_common = early_lines[0].strip()
    if early_common:
        _entries, alt_problem, _trunc = _git_alternates(early_common)
        if alt_problem == "not a regular file":
            evidence["git_common_dir"] = _git_display(early_common)
            evidence["object_alternates_unreadable"] = alt_problem
            return evidence, [
                "git object alternates is not a regular file in "
                f"{_git_display(repo_root)}; git would block "
                "reading it, so the repository cannot be verified"]

    # An empty repo (no commits yet) still gets branch/status
    # evidence below, but it can never PASS: there is no committed
    # work to prove, whatever clean/branch claim.
    failures = []
    # HEAD^{commit}, not HEAD: a ref file hand-written to point at
    # a tree/blob object resolves under plain HEAD, status/log
    # exit 0 empty, and clean+branch PASSed with commit_count 0
    # and the tree sha recorded as head_sha.
    head = _git(path, "rev-parse", "--verify", "--quiet",
                "HEAD^{commit}")
    if head.returncode != 0 or not head.stdout.strip():
        evidence["head_sha"] = None
        raw_head = _git(path, "rev-parse", "--verify", "--quiet",
                        "HEAD")
        if raw_head.returncode == 0 and raw_head.stdout.strip():
            evidence["head_object"] = raw_head.stdout.strip()
            failures.append(
                f"HEAD points at non-commit object "
                f"{evidence['head_object'][:12]} in "
                f"{_git_display(repo_root)}; "
                f"there is no HEAD commit to prove")
        else:
            failures.append(
                f"git repo has no HEAD commit yet: "
                f"{_git_display(repo_root)}")
    else:
        evidence["head_sha"] = head.stdout.strip()
        evidence["head_short"] = evidence["head_sha"][:12]

    # Full ref, not --short: HEAD symref'd to refs/tags/v1 or
    # refs/remotes/origin/main shortened to "v1"/"origin/main"
    # and passed a branch claim for a ref that is not a branch.
    branch_proc = _git(path, "symbolic-ref", "-q", "HEAD",
                       errors="surrogateescape")
    head_ref = branch_proc.stdout.strip() or None
    branch = head_ref[len("refs/heads/"):] \
        if head_ref and head_ref.startswith("refs/heads/") else None
    evidence["branch"] = _git_display(branch)
    evidence["head_ref"] = _git_display(head_ref)
    evidence["detached_head"] = branch is None

    # Receipt context the claim fields cannot express (there is no
    # tag/remote/commit-count field; unknown fields are rejected):
    # a clean local branch that is ahead of its upstream is
    # committed but NOT pushed, a linked worktree's clean says
    # nothing about the main worktree, and a shallow clone's
    # history is truncated. Record all of it; none of it passes
    # or fails the claim by itself. Remote URLs are never recorded
    # (they can embed credentials).
    git_common_dir = git_dir = None
    dirs = _git(path, "rev-parse", "--path-format=absolute",
                "--git-common-dir", "--absolute-git-dir",
                errors="surrogateescape")
    if dirs.returncode == 0:
        lines = dirs.stdout.splitlines()
        if len(lines) >= 2:
            git_common_dir = lines[0].strip()
            git_dir = lines[1].strip()
            evidence["git_common_dir"] = _git_display(git_common_dir)
            evidence["git_dir"] = _git_display(git_dir)
            evidence["linked_worktree"] = git_dir != git_common_dir
            # A .git file redirecting to another repo's git dir
            # (or a legit --separate-git-dir / submodule gitdir)
            # passes clean/branch against that other repo's
            # index and refs while linked_worktree reads false;
            # name the separation instead of leaving the reader
            # to diff git_dir against repo_root by eye.
            # islink, not just realpath: a .git SYMLINK to another
            # directory realpaths to exactly git_dir, so the
            # comparison alone read separate_git_dir: false while
            # index/refs/objects all lived elsewhere.
            evidence["separate_git_dir"] = (
                not evidence["linked_worktree"]
                and (os.path.islink(os.path.join(repo_root, ".git"))
                     or os.path.realpath(git_dir)
                     != os.path.realpath(
                         os.path.join(repo_root, ".git"))))
            # Symlinked git-dir internals borrow state the same
            # way alternates borrow objects: .git/objects -> a
            # superset repo, .git/index -> another index,
            # .git/refs or HEAD -> another repo's branch. Legit
            # in shared setups, named like alternates, never
            # counted dirty.
            symlinked = []
            if os.path.islink(os.path.join(repo_root, ".git")):
                symlinked.append(".git")
            for base, names in (
                    (git_dir, ("index", "HEAD")),
                    (git_common_dir,
                     ("objects", "refs", "config", "packed-refs"))):
                for name in names:
                    if name not in symlinked and os.path.islink(
                            os.path.join(base, name)):
                        symlinked.append(name)
            if symlinked:
                evidence["git_dir_symlinks"] = symlinked
    if git_dir:
        in_progress = _git_in_progress(git_dir)
        if in_progress:
            evidence["in_progress_operations"] = in_progress
        locks = _git_lock_files(git_dir, git_common_dir)
        if locks:
            evidence["git_lock_files"] = locks
    # Other worktrees of this repo are outside this check's scope
    # (their dirt is not judged), but the receipt must show they
    # exist: clean here says nothing about a dirty sibling tree.
    # Locked/prunable siblings are named too: a prunable entry is
    # a worktree whose directory is gone, still counted above.
    worktrees = _git(path, "worktree", "list", "--porcelain")
    if worktrees.returncode == 0:
        wt_lines = worktrees.stdout.splitlines()
        evidence["worktree_count"] = len([
            line for line in wt_lines
            if line.startswith("worktree ")])
        for key, label in (("worktree_locked_count", "locked"),
                           ("worktree_prunable_count", "prunable")):
            count = len([line for line in wt_lines
                         if line == label
                         or line.startswith(label + " ")])
            if count:
                evidence[key] = count
    if git_common_dir and git_dir:
        # A sibling worktree mid-merge/rebase/bisect is not
        # judged here, but clean in this tree must not read as
        # "the repo is settled": name how many siblings carry
        # unfinished-operation state (the main worktree's state
        # lives in the common dir itself). Filesystem only,
        # bounded, symlinks not followed.
        siblings = []
        if os.path.realpath(git_dir) != \
                os.path.realpath(git_common_dir):
            siblings.append(git_common_dir)
        try:
            wt_entries = sorted(os.listdir(
                os.path.join(git_common_dir, "worktrees")))[:100]
        except OSError:
            wt_entries = []
        for entry in wt_entries:
            candidate = os.path.join(
                git_common_dir, "worktrees", entry)
            if os.path.isdir(candidate) and not os.path.islink(
                    candidate) and os.path.realpath(candidate) != \
                    os.path.realpath(git_dir):
                siblings.append(candidate)
        in_progress_siblings = sum(
            1 for sibling in siblings
            if _git_in_progress(sibling))
        if in_progress_siblings:
            evidence["worktree_in_progress_count"] = \
                in_progress_siblings
    # Borrowed objects: a repo whose objects live only in an
    # alternate (objects/info/alternates) passes clean/contains
    # while holding no objects of its own. Legit for shared
    # clones, but the receipt names the borrowing. Grafts/replace
    # refs are neutralized for judging but named the same way.
    common_dir = git_common_dir
    if common_dir:
        alternates, alt_problem, alt_truncated = \
            _git_alternates(common_dir)
        if alternates:
            evidence["object_alternates"] = [
                _git_display(entry) for entry in alternates[:20]]
            if len(alternates) > 20:
                evidence["object_alternates_truncated"] = \
                    len(alternates) - 20
        if alt_problem:
            evidence["object_alternates_unreadable"] = alt_problem
        if alt_truncated:
            evidence["object_alternates_file_truncated"] = True
        evidence.update(_git_borrowed_state(common_dir))
        if _git_info_attributes(common_dir):
            evidence["info_attributes"] = True
    superproc = _git(path, "rev-parse",
                     "--show-superproject-working-tree",
                     errors="surrogateescape")
    if superproc.returncode == 0:
        evidence["superproject"] = \
            _git_display(superproc.stdout.strip()) or None
    shallow = _git(path, "rev-parse", "--is-shallow-repository")
    if shallow.returncode == 0:
        evidence["shallow"] = shallow.stdout.strip() == "true"
    if evidence.get("head_sha"):
        # Commit times are receipt context only (no freshness
        # claim field; author/committer dates are forgeable via
        # GIT_AUTHOR_DATE/GIT_COMMITTER_DATE, so they prove what
        # the commit claims, not when work happened).
        subject = _git(path, "log", "-1",
                       "--format=%s%x00%ct%x00%at", "HEAD")
        if subject.returncode == 0:
            fields = subject.stdout.strip().rsplit("\0", 2)
            text = fields[0].strip()
            # Scrub before truncating, with the values the full
            # subject labels: a bare repeat, or a secret
            # straddling the 200-char cut, leaked its prefix.
            subject_secrets = _labelled_values_in_text(text)
            # Display-escape too: a subject carrying ESC sequences
            # repainted the receipt terminal like a filename did.
            evidence["head_subject"] = _git_display(
                _scrub_secret_values(
                    text[:4096], subject_secrets)[:200])
            if len(text) > 200:
                evidence["head_subject_truncated"] = len(text) - 200
            if len(fields) == 3:
                for key, value in (
                        ("head_committer_time", fields[1]),
                        ("head_author_time", fields[2])):
                    if value.strip().lstrip("-").isdigit():
                        evidence[key] = int(value)
        count = _git(path, "rev-list", "--count", "HEAD")
        if count.returncode == 0 and count.stdout.strip().isdigit():
            evidence["commit_count"] = int(count.stdout.strip())
        elif count.returncode != 124:
            # HEAD exists but its history cannot be walked (a
            # parent object deleted/corrupt): commit_count was
            # simply absent and clean+branch passed over a
            # hollow history. Named here; a passing clean/bound
            # fails as unproven below unless a promisor partial
            # clone explains the absence. A timeout is a budget
            # fact, not corruption, and stays unnamed-but-absent.
            evidence["history_unreadable"] = True
        tags = _git(path, "tag", "--points-at", "HEAD")
        if tags.returncode == 0:
            tag_names = [t for t in tags.stdout.splitlines() if t]
            evidence["tags_at_head"] = [
                _git_display(_scrub_secret_values(
                    name, _labelled_values_in_text(name)
                    + (locals().get("subject_secrets") or [])))
                for name in tag_names[:20]]
            if len(tag_names) > 20:
                evidence["tags_at_head_truncated"] = \
                    len(tag_names) - 20
    evidence["upstream"] = None
    if branch is not None:
        upstream = _git(path, "rev-parse", "--symbolic-full-name",
                        "@{upstream}", errors="surrogateescape")
        if upstream.returncode == 0 and upstream.stdout.strip():
            evidence["upstream"] = \
                _git_display(upstream.stdout.strip())
            ahead_behind = _git(
                path, "rev-list", "--left-right", "--count",
                "HEAD...@{upstream}")
            parts = ahead_behind.stdout.split()
            if ahead_behind.returncode == 0 and len(parts) == 2 \
                    and all(p.isdigit() for p in parts):
                evidence["ahead_of_upstream"] = int(parts[0])
                evidence["behind_upstream"] = int(parts[1])

    # Submodules and locally-defined filter drivers, gathered
    # before status: status hashing must not execute a filter
    # command from this repo's (or a submodule's) .git/config.
    # Neutralize each local driver to `cat`; global/system drivers
    # (typical git-lfs) are untouched. A repo that genuinely needs
    # a local filter reads dirty instead of executing repo code.
    submodules, submodules_truncated, submodules_blocked, \
        submodules_blocked_files = _git_submodule_walk(repo_root)
    if submodules:
        evidence["submodules"] = [
            {"path": _git_display(rel), "initialized": initialized}
            for rel, _dir, initialized, _sha in submodules]
    if submodules_truncated:
        evidence["submodules_truncated"] = True
    if submodules_blocked:
        evidence["submodule_object_alternates"] = {
            _git_display(rel): ["<unreadable: not a regular file>"]
            for rel in submodules_blocked}
        return evidence, failures + [
            "git object alternates is not a regular file in "
            f"submodule {_git_display(submodules_blocked[0])}; "
            "git would block reading it, so the repository "
            "cannot be verified"]
    if submodules_blocked_files:
        evidence["submodule_git_dir_unreadable"] = {
            _git_display(rel): _git_display(label)
            for rel, label in submodules_blocked_files}
        first_rel, first_label = submodules_blocked_files[0]
        return evidence, failures + [
            f"git {_git_display(first_label)} is not a regular "
            f"file in submodule {_git_display(first_rel)}; "
            "git would block reading it, so the repository "
            "cannot be verified"]
    local_extra = {}
    filter_names, sparse, bad_filter_names = \
        _git_local_config(path, local_extra)
    if sparse:
        evidence["sparse_checkout"] = True
    if local_extra.get("promisor_remotes"):
        evidence["partial_clone"] = True
        evidence["promisor_remotes"] = [
            _git_display(name) for name in
            sorted(local_extra["promisor_remotes"])[:20]]
    # Sparse is per-repo: a submodule's absent skip-worktree
    # files are sparse checkout only if that submodule enables it.
    sub_sparse = {}
    partial_submodules = []
    for sub_rel, sub_dir, initialized, _sha in submodules:
        if initialized:
            sub_extra = {}
            sub_names, sub_is_sparse, sub_bad = \
                _git_local_config(sub_dir, sub_extra)
            filter_names |= sub_names
            bad_filter_names |= sub_bad
            sub_sparse[sub_rel] = sub_is_sparse
            if sub_extra.get("local_attributes_file"):
                local_extra["local_attributes_file"] = True
            for key in ("local_autocrlf", "local_eol",
                        "local_excludes_file"):
                if sub_extra.get(key):
                    local_extra[key] = True
            if sub_extra.get("promisor_remotes"):
                partial_submodules.append(sub_rel)
    if partial_submodules:
        evidence["partial_clone_submodules"] = [
            _git_display(rel) for rel in partial_submodules]
    if bad_filter_names:
        # A local filter driver whose name contains "=" can be
        # referenced from .gitattributes but cannot be overridden
        # with -c; running status could execute repo code, so
        # refuse to verify instead of guessing. Names are capped
        # like every other evidence list: thousands of drivers
        # in local config made the receipt (and the failure
        # line) unbounded.
        shown_bad = sorted(bad_filter_names)[:20]
        evidence["local_filter_drivers_unneutralizable"] = [
            _git_display(name) for name in shown_bad]
        if len(bad_filter_names) > 20:
            evidence["local_filter_drivers_unneutralizable"
                     "_truncated"] = len(bad_filter_names) - 20
        return evidence, failures + [
            "local git filter driver(s) "
            + ", ".join(_git_display(name) for name in shown_bad)
            + " cannot be neutralized safely; refusing to run "
              "git status in a repo whose config could execute"]
    if len(filter_names) > 256:
        # Each neutralized driver is four -c overrides on every
        # status/check-attr argv; an adversarial config with
        # tens of thousands of drivers bloats argv toward
        # ARG_MAX and the receipt without bound. Fail closed
        # like the unneutralizable case rather than guess which
        # drivers the attributes actually reference.
        evidence["local_filter_drivers_count"] = len(filter_names)
        return evidence, failures + [
            f"{len(filter_names)} local git filter drivers is "
            "more than can be neutralized safely; refusing to "
            "run git status in a repo whose config could execute"]
    filter_overrides = []
    for name in sorted(filter_names):
        # required=false is load-bearing, not decoration: an
        # empty process override does not clear a process
        # driver from global/system config (the usual git-lfs
        # install), so on a machine whose ambient filter.lfs
        # points at a missing git-lfs, status still ran it and
        # died "clean filter 'lfs' failed" even though the
        # local driver was neutralized to cat. With required
        # off, a broken ambient process falls back to the cat
        # clean filter and raw bytes are judged (a smudged
        # real file reads dirty, never clean-hidden); a
        # working ambient driver still runs as the user's own.
        filter_overrides += ["-c", f"filter.{name}.clean=cat",
                             "-c", f"filter.{name}.smudge=cat",
                             "-c", f"filter.{name}.process=",
                             "-c", f"filter.{name}.required=false"]
    if filter_names:
        evidence["local_filter_drivers_neutralized"] = [
            _git_display(name)
            for name in sorted(filter_names)[:20]]
        if len(filter_names) > 20:
            evidence["local_filter_drivers_neutralized"
                     "_truncated"] = len(filter_names) - 20
    for key in ("local_autocrlf", "local_eol",
                "local_excludes_file"):
        if local_extra.get(key):
            evidence[key] = True
    if local_extra.get("local_attributes_file"):
        # Status and check-attr must judge by committed
        # attributes (plus the operator's global file when no
        # local redirect exists), not a repo-local redirect.
        filter_overrides += ["-c", "core.attributesFile="]
        evidence["local_attributes_file_neutralized"] = True

    # --untracked-files=all: with "normal", an untracked directory
    # collapses to one entry, so exclusions below could hide every
    # dirty file inside it. Per-file entries keep clean honest.
    # --ignore-submodules=none: a committed .gitmodules
    # ignore=all must not hide a dirty submodule from clean:true.
    # -z: paths are raw and NUL-separated (rename/copy entries are
    # "XY new\0old\0"). Parsing the quoted human format instead
    # let an untracked file literally named "x -> claim.json"
    # parse as the claim file and vanish from the dirty list.
    # --ignored=matching: ignored paths are recorded in evidence
    # (never counted dirty — git semantics). Without it, work
    # hidden via the UNCOMMITTED .git/info/exclude (or a local
    # core.excludesFile) was invisible in the receipt: clean:true
    # passed and nothing showed the shelved file existed, unlike
    # a stash, which the receipt has always named. "matching"
    # lists an ignored directory once, not its contents, so a
    # node_modules/ does not flood the receipt.
    # Status stderr is evidence, and one warning class is a
    # hiding place: an unreadable directory (chmod 000) makes
    # git warn "could not open directory" and report the tree
    # clean, hiding an edited tracked file or any untracked
    # work inside it -- clean:true passed over both. Record
    # every warning line (capped); an unreadable-directory
    # warning makes a passing clean/changed_files_max unproven
    # below, like the submodule scan cap. Other warnings (an
    # unreadable .gitignore only ever over-reports dirt) are
    # named, not failed.
    status_warnings, status_warnings_count = [], 0
    unreadable_dirs = []

    def note_status_warnings(proc, prefix=""):
        nonlocal status_warnings_count
        for line in (proc.stderr or "").splitlines():
            line = line.strip()
            if not line:
                continue
            status_warnings_count += 1
            shown = _git_display(prefix + line)
            if len(status_warnings) < 20:
                status_warnings.append(shown)
            if "could not open directory" in line.lower():
                unreadable_dirs.append(shown)

    status = _git(path, "status", "--porcelain=v1", "-z",
                  "--untracked-files=all", "--ignored=matching",
                  "--ignore-submodules=none",
                  extra_overrides=filter_overrides,
                  errors="surrogateescape")
    if status.returncode != 0:
        detail = _git_display(
            (status.stderr or status.stdout).strip()[:300])
        return evidence, failures + [
            f"git status failed in {_git_display(repo_root)}: "
            f"{detail}"]
    note_status_warnings(status)
    entries = []  # (xy, path, orig_path_or_None)
    fields = status.stdout.split("\0")
    index = 0
    while index < len(fields):
        field = fields[index]
        index += 1
        if len(field) < 4:
            continue
        xy, rel = field[:2], field[3:]
        orig = None
        if "R" in xy or "C" in xy:
            if index < len(fields):
                orig = fields[index]
                index += 1
        entries.append((xy, rel, orig))
    # showproof's own artifacts are not the agent's uncommitted work:
    # the claim file, the evidence bundle, and .showproof/ history would
    # otherwise make clean:true impossible from inside the repo.
    # Only UNTRACKED artifacts are excluded: a tracked claim file
    # modified in place, or a tracked file renamed onto the claim
    # path, is uncommitted work and must break clean:true. Only the
    # history file showproof itself writes is excluded, not the
    # whole .showproof/ directory. Compare repo-relative paths,
    # not realpaths of the entries: realpath made any untracked
    # SYMLINK pointing at the claim file/bundle/history vanish
    # from the dirty list (clean:true passed with the symlink
    # sitting in the tree). realpath only the artifact and the
    # repo root, so a repo reached through a symlink still
    # matches its claim file, while a symlink entry whose own
    # path is not the artifact stays dirty.
    # bundle_root, not bundle_dir: with several checks (or verify-dir
    # claims) bundle_dir is a per-check/per-claim subdir, and the
    # rest of the bundle (index.html, evidence/, sibling subdirs)
    # is still showproof's own output, not dirty work.
    # Loop state beside the claim (lint/interrogate bookkeeping
    # showproof itself writes) is likewise its own artifact:
    # linting before check must not dirty the clean:true the
    # claim is about to prove.
    _claim_dir = (os.path.dirname(os.path.abspath(claim_path))
                  if claim_path else repo_root)
    own = [os.path.realpath(o) for o in
           (claim_path, bundle_root or bundle_dir,
            os.path.join(repo_root, ".showproof", "history.jsonl"),
            os.path.join(_claim_dir, ".showproof",
                         "lint-state.json"),
            os.path.join(_claim_dir, ".showproof",
                         "interrogate.json"))
           if o]

    def own_rels(base):
        rels = []
        base_real = os.path.realpath(base)
        for artifact in own:
            rel = os.path.relpath(artifact, base_real)
            if rel != ".." and not rel.startswith(".." + os.sep):
                rels.append(rel.replace(os.sep, "/"))
        return rels

    def is_own(rel, rels):
        rel = rel.rstrip("/")
        return any(rel == o or rel.startswith(o.rstrip("/") + "/")
                   for o in rels)

    root_own_rels = own_rels(repo_root)
    # Store only the first 100 lines of each class but count them
    # all: a huge dirty tree must not build unbounded evidence
    # strings just to report its size.
    excluded, porcelain, ignored = [], [], []
    excluded_count = porcelain_count = ignored_count = 0
    porcelain_paths = set()
    # An untracked (or ignored) embedded repo collapses to one
    # "?? dir/" status entry however much work is inside it;
    # changed_files counts it once (deliberate, pinned), but
    # the receipt must say it is a repo, not a plain directory
    # -- a bound pass over a whole nested repo read like one
    # stray folder. Named, count unchanged.
    embedded, ignored_embedded = [], []
    embedded_count = ignored_embedded_count = 0

    def note_embedded(xy, base, rel, shown):
        nonlocal embedded_count, ignored_embedded_count
        if xy not in ("??", "!!") or not rel.endswith("/"):
            return
        directory = os.path.join(base, rel)
        if os.path.islink(directory) or not os.path.lexists(
                os.path.join(directory, ".git")):
            return
        if xy == "??":
            embedded_count += 1
            if len(embedded) < 100:
                embedded.append(_git_display(shown))
        else:
            ignored_embedded_count += 1
            if len(ignored_embedded) < 100:
                ignored_embedded.append(_git_display(shown))

    for xy, rel, orig in entries:
        if xy in ("??", "!!") and is_own(rel, root_own_rels):
            excluded_count += 1
            if len(excluded) < 100:
                excluded.append(_git_display(
                    f"{xy} {orig} -> {rel}" if orig
                    else f"{xy} {rel}"))
        elif xy == "!!":
            ignored_count += 1
            if len(ignored) < 100:
                ignored.append(_git_display(rel))
            note_embedded(xy, repo_root, rel, rel.rstrip("/"))
        else:
            porcelain_count += 1
            porcelain_paths.add(rel.rstrip("/"))
            note_embedded(xy, repo_root, rel, rel.rstrip("/"))
            if len(porcelain) < 100:
                porcelain.append(_git_display(
                    f"{xy} {orig} -> {rel}" if orig
                    else f"{xy} {rel}"))
    # Ignored files inside submodules are just as invisible in the
    # parent receipt (a submodule's own .git/info/exclude), so name
    # them with their submodule prefix. Dirty files inside a
    # submodule count individually too: parent status collapses
    # them to one " M sub" entry, so changed_files_max: 1 passed
    # with five untracked files inside the submodule. When the
    # parent entry is unstaged-only and the submodule HEAD still
    # matches the index gitlink, that entry means exactly those
    # internal files, so it is replaced by them in the count
    # (a moved submodule HEAD keeps its own entry as well).
    # A stash inside a submodule is shelved work the parent
    # receipt never showed; name it like the top-level stash.
    sub_dirty_paths, gitlink_replaced = set(), set()
    submodule_stash = {}
    submodule_in_progress = {}
    # Borrowed/truncated state inside a submodule was invisible:
    # the parent receipt named its own alternates/shallow/grafts,
    # but a submodule borrowing objects or sitting on a shallow
    # boundary passed silent. Named per submodule, like its stash.
    submodule_alternates = {}
    submodule_shallow = []
    submodule_grafts = []
    submodule_replace = {}
    submodule_locks = {}
    submodule_info_attributes = []
    known_sub_rels = {rel for rel, _d, _i, _s in submodules}
    parent_xy_map = {rel.rstrip("/"): xy for xy, rel, _o in entries
                     if rel.rstrip("/") in known_sub_rels}
    for sub_rel, sub_dir, initialized, gitlink_sha in submodules:
        if not initialized:
            continue
        sub_stash = _git(sub_dir, "stash", "list")
        if sub_stash.returncode == 0:
            stash_count = len([line for line in
                               sub_stash.stdout.splitlines() if line])
            if stash_count:
                submodule_stash[_git_display(sub_rel)] = stash_count
        sub_git_dir = _git(sub_dir, "rev-parse",
                           "--path-format=absolute",
                           "--absolute-git-dir", "--git-common-dir",
                           errors="surrogateescape")
        if sub_git_dir.returncode == 0:
            sub_lines = sub_git_dir.stdout.splitlines()
            if sub_lines:
                sub_ops = _git_in_progress(sub_lines[0].strip())
                if sub_ops:
                    submodule_in_progress[
                        _git_display(sub_rel)] = sub_ops
            if len(sub_lines) >= 2:
                sub_common = sub_lines[1].strip()
                sub_alt, sub_alt_problem, _t = \
                    _git_alternates(sub_common)
                if sub_alt:
                    submodule_alternates[_git_display(sub_rel)] = [
                        _git_display(entry)
                        for entry in sub_alt[:20]]
                elif sub_alt_problem:
                    submodule_alternates[_git_display(sub_rel)] = \
                        [f"<unreadable: {sub_alt_problem}>"]
                if os.path.lexists(os.path.join(sub_common,
                                                "shallow")):
                    submodule_shallow.append(_git_display(sub_rel))
                borrowed = _git_borrowed_state(sub_common)
                if borrowed.get("grafts_file"):
                    submodule_grafts.append(_git_display(sub_rel))
                if borrowed.get("replace_refs"):
                    submodule_replace[_git_display(sub_rel)] = \
                        borrowed["replace_refs"]
                sub_locks = _git_lock_files(
                    sub_lines[0].strip(), sub_common)
                if sub_locks:
                    submodule_locks[_git_display(sub_rel)] = sub_locks
                if _git_info_attributes(sub_common):
                    submodule_info_attributes.append(
                        _git_display(sub_rel))
        sub_status = _git(sub_dir, "status", "--porcelain=v1", "-z",
                          "--untracked-files=all",
                          "--ignored=matching",
                          "--ignore-submodules=none",
                          extra_overrides=filter_overrides,
                          errors="surrogateescape")
        if sub_status.returncode != 0:
            detail = _git_display(
                (sub_status.stderr
                 or sub_status.stdout).strip()[:300])
            failures.append(
                f"git status failed in submodule "
                f"{_git_display(sub_rel)}: {detail}")
            continue
        note_status_warnings(sub_status, prefix=sub_rel + ": ")
        sub_own_rels = own_rels(sub_dir)
        sub_fields = sub_status.stdout.split("\0")
        sub_index = 0
        sub_dirty = set()
        while sub_index < len(sub_fields):
            field = sub_fields[sub_index]
            sub_index += 1
            if len(field) < 4:
                continue
            xy, rel = field[:2], field[3:]
            if "R" in xy or "C" in xy:
                sub_index += 1  # orig path field
            if xy in ("??", "!!") and is_own(rel, sub_own_rels):
                continue
            if xy == "!!":
                ignored_count += 1
                if len(ignored) < 100:
                    ignored.append(_git_display(f"{sub_rel}/{rel}"))
                note_embedded(xy, sub_dir, rel,
                              f"{sub_rel}/{rel.rstrip('/')}")
            else:
                prefixed = f"{sub_rel}/{rel.rstrip('/')}"
                sub_dirty.add(prefixed)
                note_embedded(xy, sub_dir, rel, prefixed)
                if prefixed in known_sub_rels:
                    parent_xy_map[prefixed] = xy
        sub_dirty_paths |= sub_dirty
    for sub_rel, sub_dir, initialized, gitlink_sha in submodules:
        if not initialized or parent_xy_map.get(sub_rel) != " M":
            continue
        if not any(p.startswith(sub_rel + "/")
                   for p in sub_dirty_paths):
            continue
        sub_head = _git(sub_dir, "rev-parse", "--verify",
                        "--quiet", "HEAD^{commit}")
        if sub_head.returncode == 0 and \
                sub_head.stdout.strip() == gitlink_sha:
            gitlink_replaced.add(sub_rel)
    # A deinitialized submodule keeps its gitdir under
    # <common>/modules/<name>: a stash (or unfinished merge)
    # shelved there is invisible to parent status and to the
    # initialized-submodule scan above, so clean passed with
    # the receipt silent. Name it like an initialized
    # submodule's, mapping path -> name through .gitmodules
    # (read with git config -f, which executes nothing and
    # does not expand includes; regular bounded file only, so
    # a FIFO .gitmodules cannot hang the check). A name that
    # would escape the modules dir is not followed.
    uninitialized = [rel for rel, _dir, initialized, _sha
                     in submodules if not initialized]
    if uninitialized and git_common_dir:
        modules_dir = os.path.join(git_common_dir, "modules")
        name_by_path = {}
        gitmodules = os.path.join(repo_root, ".gitmodules")
        try:
            modules_ok = _stat.S_ISREG(
                os.stat(gitmodules).st_mode) and \
                os.path.getsize(gitmodules) <= 1048576
        except OSError:
            modules_ok = False
        if modules_ok:
            parsed = _git(repo_root, "config", "-f", gitmodules,
                          "--null", "--list",
                          errors="surrogateescape")
            if parsed.returncode == 0:
                for entry in parsed.stdout.split("\0"):
                    key, _, value = entry.partition("\n")
                    if key.startswith("submodule.") and \
                            key.lower().endswith(".path"):
                        name_by_path[value.strip()] = key[10:-5]
        for rel in uninitialized:
            # Nested deinitialized submodules live under their
            # parent's modules dir, not this repo's; only the
            # top level maps through this .gitmodules. A path
            # like libs/sub is still top-level: nested means
            # another gitlink is a proper prefix of this one.
            if any(rel.startswith(other + "/")
                   for other, _d, _i, _s in submodules
                   if other != rel):
                continue
            name = name_by_path.get(rel, rel)
            gitdir = os.path.normpath(
                os.path.join(modules_dir, name))
            if not gitdir.startswith(
                    os.path.normpath(modules_dir) + os.sep) \
                    or not os.path.isdir(gitdir):
                continue
            stash_log = os.path.join(
                gitdir, "logs", "refs", "stash")
            try:
                if _stat.S_ISREG(os.stat(stash_log).st_mode):
                    with open(stash_log, "rb") as fh:
                        stash_count = fh.read(1048576).count(b"\n")
                    if stash_count:
                        submodule_stash[_git_display(rel)] = \
                            stash_count
            except OSError:
                pass
            sub_ops = _git_in_progress(gitdir)
            if sub_ops:
                submodule_in_progress[_git_display(rel)] = sub_ops
    if submodule_stash:
        evidence["submodule_stash_entries"] = submodule_stash
    if submodule_in_progress:
        evidence["submodule_in_progress_operations"] = \
            submodule_in_progress
    if submodule_alternates:
        evidence["submodule_object_alternates"] = submodule_alternates
    if submodule_shallow:
        evidence["submodule_shallow"] = submodule_shallow
    if submodule_grafts:
        evidence["submodule_grafts"] = submodule_grafts
    if submodule_replace:
        evidence["submodule_replace_refs"] = submodule_replace
    if submodule_locks:
        evidence["submodule_lock_files"] = submodule_locks
    if submodule_info_attributes:
        evidence["submodule_info_attributes"] = \
            submodule_info_attributes
    # An uninitialized gitlink whose directory holds files but
    # no .git is invisible to parent status (it reports clean):
    # work shelved in a deinitialized-looking submodule dir.
    # A genuinely deinitialized submodule is an empty/absent
    # directory and stays clean. Symlinked gitlinks are left to
    # parent status (type change), never walked through.
    gitlink_files, gitlink_paths = [], set()
    gitlink_truncated = False
    for sub_rel, sub_dir, initialized, _sha in submodules:
        if initialized or os.path.islink(sub_dir) \
                or not os.path.isdir(sub_dir):
            continue
        # onerror: an unreadable subdir inside the gitlink hid
        # its files from the walk and clean:true passed; a walk
        # error makes the scan incomplete (unproven below),
        # like hitting the file cap.
        def _walk_error(_exc):
            nonlocal gitlink_truncated
            gitlink_truncated = True

        for dirpath, dirnames, filenames in os.walk(
                sub_dir, onerror=_walk_error):
            dirnames.sort()
            for name in sorted(filenames) + [
                    d for d in dirnames
                    if os.path.islink(os.path.join(dirpath, d))]:
                if len(gitlink_paths) >= 10000:
                    gitlink_truncated = True
                    break
                full = os.path.join(dirpath, name)
                rel = sub_rel + "/" + os.path.relpath(
                    full, sub_dir).replace(os.sep, "/")
                gitlink_paths.add(rel)
                if len(gitlink_files) < 100:
                    gitlink_files.append(_git_display(rel))
            if gitlink_truncated:
                break
        if gitlink_truncated:
            break
    if gitlink_paths:
        evidence["uninitialized_submodule_files"] = gitlink_files
        evidence["uninitialized_submodule_files_count"] = \
            len(gitlink_paths)
        if len(gitlink_paths) > 100:
            evidence["uninitialized_submodule_files_truncated"] = \
                len(gitlink_paths) - 100
    if gitlink_truncated:
        evidence["uninitialized_submodule_scan_truncated"] = True
    if ignored_count:
        evidence["ignored_files"] = ignored
        evidence["ignored_files_count"] = ignored_count
        if ignored_count > 100:
            evidence["ignored_files_truncated"] = ignored_count - 100
    if embedded_count:
        evidence["embedded_repos"] = embedded
        if embedded_count > 100:
            evidence["embedded_repos_truncated"] = \
                embedded_count - 100
    if ignored_embedded_count:
        evidence["ignored_embedded_repos"] = ignored_embedded
        if ignored_embedded_count > 100:
            evidence["ignored_embedded_repos_truncated"] = \
                ignored_embedded_count - 100
    if excluded_count:
        evidence["excluded_showproof_artifacts"] = excluded
        if excluded_count > 100:
            evidence["excluded_showproof_artifacts_truncated"] = \
                excluded_count - 100
    # assume-unchanged / skip-worktree index bits make git status
    # report a modified file as clean: the classic way to hide
    # uncommitted work from clean:true. ls-files -v tags them with
    # a lowercase letter / "S". A skip-worktree file absent from
    # disk is sparse checkout ONLY when that repo actually enables
    # sparse checkout; without it, skip-worktree + delete hides a
    # deletion behind a clean status. The sparse flag alone is
    # not proof either (set by hand, no patterns, it hid the same
    # deletion): an absent file is sparse only when the repo's
    # actual patterns exclude it. Sparse-absent files are named
    # in evidence either way. Assume-unchanged always counts.
    # The same bits inside a submodule hide edits from the parent
    # status too (it recurses and sees a clean submodule), so scan
    # every initialized submodule with its path as prefix.
    hidden, hidden_paths = [], set()
    absent_skip, absent_skip_count = [], 0
    # Content-absent tracked files are clean by git semantics
    # but the bytes are not there: an LFS pointer that was never
    # smudged (clean:true passed, receipt silent, unlike the
    # alternates/partial-clone borrowing the receipt names) and
    # a tracked symlink whose target is missing (git-annex
    # style). Neither breaks clean -- a pointer-only clone is
    # legit -- but the receipt must name them, in submodules
    # too. A pointer-shaped plain text file is not LFS: only
    # files whose filter attribute is actually lfs count.
    lfs_pointers, broken_symlinks = [], []
    lfs_pointer_paths, broken_symlink_paths = set(), set()
    # Index objects that do not exist in the object store: a
    # deleted/corrupt blob leaves a stat-clean index, so status
    # reads clean and clean+branch+contains passed over work
    # whose bytes the repo no longer holds (unlike a partial
    # clone, where the promisor explains the absence and is
    # named). Batch-check every index sha (gitlinks excluded:
    # the submodule commit need not exist in the parent).
    missing_objects, missing_object_paths = [], set()
    object_scan_failed = False
    # The promisor exemption is per-repository: a partial-clone
    # SUBMODULE explained away a missing PARENT blob (and a
    # partial parent a missing submodule blob), so clean passed
    # over objects no promisor could supply. Track missing/scan
    # failure in repos with no promisor of their own.
    unexplained_missing = False
    scan_dirs = [(repo_root, "", sparse,
                  bool(local_extra.get("promisor_remotes")))] + [
        (sub_dir, sub_rel + "/", sub_sparse.get(sub_rel, False),
         sub_rel in partial_submodules)
        for sub_rel, sub_dir, initialized, _sha in submodules
        if initialized]
    for scan_dir, prefix, scan_sparse, scan_partial in scan_dirs:
        ls_files = _git(scan_dir, "ls-files", "-v", "--stage", "-z",
                        errors="surrogateescape")
        if ls_files.returncode != 0:
            detail = _git_display(
                (ls_files.stderr
                 or ls_files.stdout).strip()[:300])
            failures.append(
                f"git ls-files failed in "
                f"{_git_display(scan_dir)}: {detail}")
            continue
        absent_candidates = []
        small_candidates = []
        index_shas = {}
        for field in ls_files.stdout.split("\0"):
            if len(field) < 3:
                continue
            tag = field[0]
            meta, tab, rel = field[2:].partition("\t")
            if not tab:
                continue
            parts = meta.split()
            mode = parts[0] if parts else ""
            if mode != "160000" and len(parts) >= 2 \
                    and set(parts[1]) != {"0"}:
                # All-zero sha is intent-to-add, not a missing
                # object; gitlinks name submodule commits.
                index_shas.setdefault(parts[1], []).append(rel)
            full = os.path.join(scan_dir, rel)
            present = os.path.lexists(full)
            if mode == "120000" and present \
                    and os.path.islink(full) \
                    and not os.path.exists(full):
                if prefix + rel not in broken_symlink_paths:
                    broken_symlink_paths.add(prefix + rel)
                    if len(broken_symlinks) < 100:
                        broken_symlinks.append(
                            _git_display(prefix + rel))
            elif mode in ("100644", "100755") and present \
                    and not os.path.islink(full):
                # Stat only here; the pointer sniff below opens
                # just the files check-attr marks filter=lfs.
                # Opening every small tracked file made the scan
                # cost one open per file in a huge repo.
                try:
                    info = os.lstat(full)
                    if _stat.S_ISREG(info.st_mode) \
                            and info.st_size <= 1024:
                        small_candidates.append(rel)
                except OSError:
                    pass
            if tag == "S" and not present and scan_sparse:
                absent_candidates.append(rel)
            elif tag.islower() or tag == "S":
                hidden_paths.add(prefix + rel)
                if len(hidden) < 100:
                    hidden.append(_git_display(prefix + rel))
        if index_shas:
            batch = _git(scan_dir, "cat-file", "--batch-check",
                         input_text="\n".join(sorted(index_shas))
                         + "\n")
            if batch.returncode != 0:
                object_scan_failed = True
                if not scan_partial:
                    unexplained_missing = True
            else:
                for line in batch.stdout.splitlines():
                    sha, _, rest = line.partition(" ")
                    if rest.strip() == "missing" \
                            and sha in index_shas:
                        if not scan_partial:
                            unexplained_missing = True
                        for rel in index_shas[sha]:
                            if prefix + rel \
                                    not in missing_object_paths:
                                missing_object_paths.add(prefix + rel)
                                if len(missing_objects) < 100:
                                    missing_objects.append(
                                        _git_display(prefix + rel))

        def sniff_pointer(rel):
            # Regular files only, opened non-blocking and
            # re-checked with fstat: a tracked file replaced
            # by a FIFO made open() block forever (status
            # itself reports the typechange; the LFS-pointer
            # sniff must not hang the whole check), and a
            # swap between lstat and open must not reopen
            # that hole.
            try:
                fd = os.open(os.path.join(scan_dir, rel),
                             os.O_RDONLY
                             | getattr(os, "O_NONBLOCK", 0))
                try:
                    if not _stat.S_ISREG(os.fstat(fd).st_mode):
                        return False
                    head = os.read(fd, 1024)
                finally:
                    os.close(fd)
            except OSError:
                return False
            return head.startswith(
                b"version https://git-lfs."
                b"github.com/spec/v1\n") \
                and b"\noid sha256:" in head

        if small_candidates:
            attrs = _git(scan_dir, "check-attr", "--stdin", "-z",
                         "filter",
                         input_text="\0".join(
                             sorted(set(small_candidates))) + "\0",
                         extra_overrides=filter_overrides,
                         errors="surrogateescape")
            if attrs.returncode == 0:
                tokens = attrs.stdout.split("\0")
                # -z format: path NUL attr NUL value NUL, repeated.
                lfs_rels = [rel for rel, _attr, value in zip(
                    tokens[::3], tokens[1::3], tokens[2::3])
                    if value == "lfs"]
            else:
                # check-attr unavailable: sniff every candidate
                # (the old behaviour) rather than lose the naming.
                lfs_rels = sorted(set(small_candidates))
            for rel in lfs_rels:
                if sniff_pointer(rel) \
                        and prefix + rel not in lfs_pointer_paths:
                    lfs_pointer_paths.add(prefix + rel)
                    if len(lfs_pointers) < 100:
                        lfs_pointers.append(
                            _git_display(prefix + rel))
        if absent_candidates:
            included = _git_sparse_included(scan_dir,
                                            absent_candidates)
            for rel in absent_candidates:
                if included is not None and rel not in included:
                    absent_skip_count += 1
                    if len(absent_skip) < 100:
                        absent_skip.append(
                            _git_display(prefix + rel))
                else:
                    # Patterns include it (or cannot be verified):
                    # a hidden deletion, not sparse checkout.
                    hidden_paths.add(prefix + rel)
                    if len(hidden) < 100:
                        hidden.append(_git_display(prefix + rel))
    hidden_count = len(hidden_paths)
    if hidden_count:
        evidence["hidden_index_entries"] = hidden
        if hidden_count > 100:
            evidence["hidden_index_entries_truncated"] = \
                hidden_count - 100
    if absent_skip_count:
        evidence["skip_worktree_absent_files"] = absent_skip
        evidence["skip_worktree_absent_files_count"] = \
            absent_skip_count
        if absent_skip_count > 100:
            evidence["skip_worktree_absent_files_truncated"] = \
                absent_skip_count - 100
    if lfs_pointer_paths:
        evidence["lfs_pointer_files"] = lfs_pointers
        evidence["lfs_pointer_files_count"] = len(lfs_pointer_paths)
        if len(lfs_pointer_paths) > 100:
            evidence["lfs_pointer_files_truncated"] = \
                len(lfs_pointer_paths) - 100
    if broken_symlink_paths:
        evidence["broken_symlink_files"] = broken_symlinks
        evidence["broken_symlink_files_count"] = \
            len(broken_symlink_paths)
        if len(broken_symlink_paths) > 100:
            evidence["broken_symlink_files_truncated"] = \
                len(broken_symlink_paths) - 100
    if missing_object_paths:
        evidence["missing_objects"] = missing_objects
        evidence["missing_objects_count"] = len(missing_object_paths)
        if len(missing_object_paths) > 100:
            evidence["missing_objects_truncated"] = \
                len(missing_object_paths) - 100
    if object_scan_failed:
        evidence["object_scan_failed"] = True
    # A stash is shelved work, not a dirty tree, so it does not
    # break clean -- but the receipt must show it exists.
    stash = _git(path, "stash", "list")
    if stash.returncode == 0:
        evidence["stash_entries"] = len(
            [line for line in stash.stdout.splitlines() if line])
    if status_warnings_count:
        evidence["status_warnings"] = status_warnings
        if status_warnings_count > len(status_warnings):
            evidence["status_warnings_truncated"] = \
                status_warnings_count - len(status_warnings)
    evidence["status_porcelain"] = porcelain
    if porcelain_count > 100:
        evidence["status_porcelain_truncated"] = porcelain_count - 100
    # Distinct paths, not entries: a staged file that also carries
    # an assume-unchanged bit (or a staged deletion recreated as
    # untracked) is one changed file, not two. Dirty files inside
    # a submodule count individually, replacing the collapsed
    # gitlink entry when that entry means only those files.
    changed_paths = (porcelain_paths | hidden_paths | gitlink_paths
                     | sub_dirty_paths) - gitlink_replaced
    evidence["changed_files"] = len(changed_paths)
    evidence["clean"] = not changed_paths
    if check.get("clean") is not None and evidence["clean"] != check["clean"]:
        if check["clean"]:
            detail = "; ".join(porcelain[:5])
            if hidden_count:
                detail += ("; " if detail else "") + (
                    f"{hidden_count} assume-unchanged/skip-worktree "
                    f"file(s) hidden from git status: "
                    f"{'; '.join(hidden[:5])}")
            if gitlink_paths:
                detail += ("; " if detail else "") + (
                    f"{len(gitlink_paths)} file(s) inside an "
                    f"uninitialized submodule directory: "
                    f"{'; '.join(gitlink_files[:5])}")
            if sub_dirty_paths and not porcelain:
                detail += ("; " if detail else "") + (
                    f"{len(sub_dirty_paths)} dirty file(s) inside "
                    f"submodule(s): "
                    f"{'; '.join(_git_display(p) for p in sorted(sub_dirty_paths)[:5])}")
            failures.append(
                f"working tree is not clean: "
                f"{evidence['changed_files']} changed file(s): {detail}")
        else:
            failures.append("working tree is clean but claim says "
                            "clean: false")
    if check.get("branch") is not None and branch != check["branch"]:
        if branch:
            actual = _git_display(branch)
        elif head_ref:
            actual = f"{_git_display(head_ref)} (not a branch)"
        else:
            actual = "detached HEAD (no branch)"
        failures.append(f"branch is {actual}, want {_git_display(check['branch'])!r}")
    limit = check.get("changed_files_max")
    if limit is not None and evidence["changed_files"] > limit:
        failures.append(f"{evidence['changed_files']} changed file(s) > "
                        f"changed_files_max {limit}")
    if (submodules_truncated or gitlink_truncated) and (
            (check.get("clean") is True and evidence["clean"])
            or (limit is not None
                and evidence["changed_files"] <= limit)):
        # The scan hit its cap: unscanned submodules could hide
        # edits, so a passing clean/bound would be a guess.
        failures.append(
            "submodule scan incomplete (cap reached or "
            "unreadable directory); clean/changed_files_max "
            "unproven for unscanned submodules")
    if (unexplained_missing
            or (evidence.get("history_unreadable")
                and not evidence.get("partial_clone"))) and (
            (check.get("clean") is True and evidence["clean"])
            or (limit is not None
                and evidence["changed_files"] <= limit)):
        # The tree agrees with the index, but the objects behind
        # it (or HEAD's history) are not in the repo and no
        # promisor explains borrowing them: clean would prove
        # agreement with a hollow index. Named in evidence
        # either way; branch/contains claims judge themselves.
        failures.append(
            "git objects are missing or HEAD history is "
            "unreadable in this repo (see missing_objects / "
            "history_unreadable); clean/changed_files_max "
            "unproven for work the repo no longer holds")
    if unreadable_dirs and (
            (check.get("clean") is True and evidence["clean"])
            or (limit is not None
                and evidence["changed_files"] <= limit)):
        # Git could not open a directory, so its contents --
        # tracked edits or untracked work -- are invisible to
        # status; a passing clean/bound would be a guess.
        failures.append(
            "git status could not open a directory; "
            "clean/changed_files_max unproven for its "
            f"contents: {unreadable_dirs[0]}")
    ref = check.get("contains_commit")
    # is not None, not truthiness: contains_commit: "" passed
    # silently as if the field were absent (claim validation
    # rejects it, but the engine must fail closed on its own).
    if ref is not None:
        evidence["contains_commit"] = _git_display(ref)
        # Resolve to a sha first so the raw claim string is never
        # passed as a git argument twice (option-injection surface).
        # No --quiet: an ambiguous short sha must say so, not read
        # as a missing commit.
        resolved = _git(path, "rev-parse", "--verify",
                        f"{ref}^{{commit}}") \
            if not str(ref).startswith("-") else None
        if resolved is None or resolved.returncode != 0 \
                or not resolved.stdout.strip():
            evidence["contains_commit_found"] = False
            detail = (resolved.stderr or "") if resolved else ""
            if resolved is not None and resolved.returncode == 124:
                failures.append(
                    f"contains_commit {_git_display(ref)!r} could not be "
                    f"resolved: {detail.strip()[:200]}")
            elif "ambiguous" in detail:
                failures.append(
                    f"contains_commit {_git_display(ref)!r} is ambiguous in "
                    f"this repo; use a longer sha")
            else:
                failures.append(
                    f"contains_commit {_git_display(ref)!r} is not a commit "
                    f"in this repo")
        else:
            resolved_sha = resolved.stdout.strip().splitlines()[0]
            ancestor = _git(path, "merge-base", "--is-ancestor",
                            resolved_sha, "HEAD")
            contained = ancestor.returncode == 0
            evidence["contains_commit_found"] = True
            evidence["contains_commit_in_head"] = contained
            # Name what the ref actually resolved to: a name
            # that is both a tag and a branch resolves by git's
            # ref lookup order (tag first) with only a stderr
            # warning, so "v1" could prove the tag while the
            # claim author meant the branch -- the receipt must
            # show the sha and the ambiguity.
            evidence["contains_commit_resolved"] = resolved_sha
            if "ambiguous" in (resolved.stderr or ""):
                evidence["contains_commit_ambiguous"] = True
            if ancestor.returncode == 124:
                failures.append(
                    f"contains_commit {_git_display(ref)!r} ancestry check "
                    f"timed out; containment is unproven")
            elif not contained:
                head_label = evidence.get("head_short") or "(no HEAD)"
                failures.append(
                    f"HEAD {head_label} does not contain "
                    f"commit {_git_display(ref)!r} "
                    f"(not an ancestor)")
    guard_config, guard_error = _test_guard_config(check)
    if guard_error:
        failures.append(guard_error)
    elif guard_config is not None:
        guard_evidence, guard_failures = _run_test_guard(
            check, path, repo_root, guard_config)
        evidence["test_guard"] = guard_evidence
        failures.extend(guard_failures)
    return evidence, failures
