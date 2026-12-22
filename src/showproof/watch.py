"""Watch mode: re-verify a claim whenever its evidence changes.

`showproof watch claim.json` runs the claim once, then polls the claim
file and every evidence path named in its checks. When something
changes it re-runs and prints the verdict -- but only when the verdict
actually changed (PASS/FAIL, pass count, any check's identity/status,
or the claim itself), so a long editing session produces a short,
readable log instead of a wall of identical receipts. Ctrl-C stops
cleanly, and so do SIGTERM/SIGHUP (converted to the same clean stop
when their disposition is the default -- for SIGINT that includes
CPython's default_int_handler -- so a command check's child
process is terminated instead of orphaned; a caller's own handler
or SIG_IGN is respected).

Freshness expiry is a change too: a passing check whose evidence
carries a max_age_seconds limit stops being true with time alone,
no file edit involved. Watch schedules a re-run at the earliest
such expiry (from the effective limit and evidence mtime the check
itself recorded), so an expired PASS is re-verified -- and normally
flips to FAIL -- instead of staying on screen forever. A screenshot
capture check renews its evidence on that re-run, so it re-captures
once per max_age period; that is what keeping its PASS honest
costs, and the poll-interval floor still rate-limits it.

Polling, not filesystem events: no dependencies, works on every OS and
on network/VM filesystems where inotify-style watchers silently die.
The cost is two stat() calls per watched path per interval.

Change detection is more than (mtime, size): device, inode, mode,
owner and ctime are included, and symlinks are lstat()ed as well
as stat()ed. That
catches same-size edits with the mtime restored (`touch -r`,
`rsync -t`, `cp -p`), chmod-only changes (evidence becoming
unreadable), atomic rename-replacement, and symlink retargeting --
all invisible to a plain mtime+size poll. Content is never hashed:
evidence can be a multi-GB video, and hashing it every poll would
burn the CPU watch mode exists to save. (A same-size edit on a
filesystem whose ctime granularity is coarse enough to alias, with
mtime also restored, can still slip through; touch the claim to
force a re-run.)

One ctime caveat: ctime is unstable in the moments after a write.
Writeback finalizes it slightly after mtime on some filesystems
(btrfs), and the first read of a fresh file bumps atime under
relatime, which bumps ctime with it -- so a just-written claim,
evidence or capture file can show a ctime-only "change" with no
edit behind it, re-triggering watch (and re-capturing a screenshot)
for nothing. A ctime within _CTIME_SETTLE_NS of mtime therefore
carries no edit signal and is recorded as mtime; only a ctime well
past mtime -- the signature of a later metadata/content change
with mtime restored to an older value -- counts. The trade: a
same-size edit whose mtime is restored to within that window of
the edit itself slips through, like the coarse-granularity case
above.

Debounce: after a change is detected, watch waits for the watched
paths to stop changing (checked every min(interval, 0.5s), capped at
`settle_polls` checks) before re-running, so a claim or evidence file
caught mid-save -- truncated, half-written -- does not produce a
flicker ERROR/FAIL verdict. The cap means a continuously-written file
(a growing log, a render in progress) cannot starve re-runs forever:
after the cap the claim runs anyway.

Changes during a run are not lost. Paths are snapshotted before and
after each run; anything that changed while checks were running
schedules one more run (after the usual poll delay, so a pathological
check cannot spin the loop). The exception is evidence a check itself
rewrites on every run -- a screenshot check capturing to its named
path -- or watch would re-capture forever. The CLI names those
capture paths explicitly (run_once's optional sixth return value),
so suppression applies only to them: an external edit landing
during two consecutive runs still schedules the run that sees the
final state, instead of leaving a stale PASS on screen. Callers
that do not name capture paths keep the older heuristic (same path
changed during two consecutive runs = self-rewriting). The claim
file is exempt from suppression either way: editing the claim
during a long run always schedules a re-run. Two anti-storm caps
apply even with named captures: a non-capture path that changes
during three consecutive runs (a command check regenerating the
evidence it verifies), or any non-capture paths changing during
six consecutive runs (a check rotating its rewrites across two or
more evidence files, so no single path ever reaches three), stops
scheduling re-runs, with a printed warning that the final state
was not re-verified, instead of re-executing the claim at poll
rate forever. A change detected while polling (not during a run)
starts a fresh episode.

Interval is floored at MIN_POLL_INTERVAL and capped at
MAX_POLL_INTERVAL: `--interval 0.000000001` must not busy-spin stat()
calls, and `--interval 1e308` must not overflow time.sleep().

Honest limits:
- Only paths named in the claim are watched (path / before / after /
  baseline, a command check's cwd, a screenshot's chromium_path when
  it names a path, a screenshot's local `file:` page, plus included
  claim files). Files a command reads internally are invisible;
  touch the claim or a named evidence file to force a re-run.
- A directory path (e.g. a git check) is watched by its own mtime,
  which changes when entries are added/removed/renamed, not when a
  file inside it is edited in place. A git check (or command cwd)
  inside a repo also watches that repo's `.git` internals (HEAD,
  index, HEAD reflog, packed-refs, current branch ref, config and
  info/exclude + info/attributes -- via the real gitdir for
  worktrees/submodules) and the repo root's .gitignore /
  .gitattributes, so commits, staging, ref-only moves
  (`reset --soft`) and edits to the rules that decide clean
  re-trigger; other unstaged in-place edits inside the tree
  still do not.
- url checks have no local file; they re-run when something else
  changes.
"""
from __future__ import annotations

import json
import math
import os
import re
import signal
import threading
import time
import urllib.parse

from .claim import nfc_existing_path

# Check fields that name a local evidence path worth polling.
# "baseline" is a screenshot check's reference image; editing it must
# re-trigger just like editing the shot itself.
_PATH_FIELDS = ("path", "before", "after", "cwd", "baseline")

# Poll interval bounds. Below the floor, stat() polling is a CPU spin
# with no useful latency win; above the cap, time.sleep() overflows
# on some platforms (OverflowError for huge finite values).
MIN_POLL_INTERVAL = 0.05
MAX_POLL_INTERVAL = 3600.0

# Debounce: how often to check for stability while settling, and the
# default cap on settle checks before running anyway.
_SETTLE_INTERVAL = 0.5
_DEFAULT_SETTLE_POLLS = 5

# A ctime this close to mtime is writeback/atime settling after the
# write that set mtime, not a later edit (see module docstring).
# Observed settling bumps land well under a millisecond past mtime;
# two seconds leaves generous headroom for a loaded filesystem
# while still catching mtime-restored edits of any file whose
# mtime is older than the window -- the rsync -t / cp -p case.
_CTIME_SETTLE_NS = 2_000_000_000


def _normalize_separators(value: str) -> str:
    """Mirror checks._resolve: on POSIX, backslashes in a claim path
    are separators (a claim authored on Windows must verify -- and be
    watched -- on Linux). Without this, watch polls a literal
    'sub\\out.txt' that never exists while the check reads
    'sub/out.txt', so edits never re-trigger."""
    if os.sep == "/" and "\\" in value:
        return value.replace("\\", "/")
    return value


_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]|^\\\\")


def _resolve_claim_path(value: str, base_dir: str) -> str:
    """Mirror checks._resolve: a Windows-absolute path (C:\\... or
    \\\\server\\share) is never joined onto base_dir -- the check
    opens it as written (cwd-relative on POSIX), so joining it
    watched <base>/C:/... while the evidence read was elsewhere."""
    if os.sep == "/" and "\\" in value and _WIN_ABS_RE.match(value):
        return value.replace("\\", "/")
    value = _normalize_separators(value)
    joined = value if os.path.isabs(value) \
        else os.path.join(base_dir, value)
    return nfc_existing_path(joined)


def _file_url_path(url, base_dir: str):
    """Local file a screenshot `file:` url captures, or None.

    Mirrors checks._check_screenshot: percent-decoded, query and
    fragment dropped, a relative file:page.html resolves against
    the claim dir. Without this, editing the captured page never
    re-triggered watch and a stale PASS stayed on screen. http(s)
    urls (and url checks, http-only) have no local file."""
    if not isinstance(url, str) \
            or not re.match(r"file:", url, re.IGNORECASE):
        return None
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        return None
    if parts.netloc.lower() not in ("", "localhost"):
        return None  # not local; the check itself FAILs it
    local = urllib.parse.unquote(parts.path or "")
    if not local:
        return None
    if not os.path.isabs(local):
        local = os.path.normpath(os.path.join(base_dir, local))
    return local


def _read_small(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(4096)
    except (OSError, ValueError):
        return ""


def _add_git_dir(git_dir: str, add, seen_git_dirs: set) -> None:
    """Watch the .git files whose change means the repo state the
    check judged has moved: HEAD (branch switch), index (staging,
    and commits replace it), logs/HEAD + the current branch ref +
    packed-refs (ref-only moves like `reset --soft` /
    `update-ref` touch neither HEAD nor index)."""
    git_dir = os.path.abspath(git_dir)
    if git_dir in seen_git_dirs:
        return
    seen_git_dirs.add(git_dir)
    # config / info/exclude / info/attributes / sparse patterns
    # decide what clean
    # means (excludes, text/eol rules, status config) exactly as
    # HEAD/index decide the judged state: editing one in place
    # touched neither the repo dir's mtime nor HEAD/index, so a
    # clean PASS stayed on screen after the rules moved.
    for name in ("HEAD", "index", os.path.join("logs", "HEAD"),
                 "packed-refs", "config",
                 os.path.join("info", "exclude"),
                 os.path.join("info", "attributes"),
                 os.path.join("info", "sparse-checkout")):
        add(os.path.join(git_dir, name))
    # Linked worktree: refs and packed-refs live in the common dir,
    # HEAD/index/logs in this gitdir.
    common = git_dir
    commondir = _read_small(os.path.join(git_dir, "commondir")).strip()
    if commondir:
        common = os.path.abspath(
            commondir if os.path.isabs(commondir)
            else os.path.join(git_dir, commondir))
        add(os.path.join(common, "packed-refs"))
        # info/ rules live in the common dir for linked worktrees.
        for name in (os.path.join("info", "exclude"),
                     os.path.join("info", "attributes"),
                     os.path.join("info", "sparse-checkout")):
            add(os.path.join(common, name))
    head = _read_small(os.path.join(git_dir, "HEAD")).strip()
    if head.startswith("ref:"):
        ref = head[4:].strip()
        if ref.startswith("refs/") and ".." not in ref.split("/") \
                and all(ord(ch) >= 32 and ord(ch) != 127
                        for ch in ref):
            add(os.path.join(common, ref))


def _add_git_at(directory: str, add, seen_git_dirs: set) -> bool:
    """If `directory` is a repo root, watch its .git internals.
    Worktree/submodule roots carry a `.git` *file* naming the real
    gitdir; watching only that file missed every commit made in
    the worktree (its HEAD/index live in the gitdir)."""
    git_dir = os.path.join(directory, ".git")
    try:
        if os.path.isdir(git_dir):
            _add_git_dir(git_dir, add, seen_git_dirs)
            # Root ignore/attributes rules decide clean too, and
            # an in-place edit moves no directory mtime.
            add(os.path.join(directory, ".gitignore"))
            add(os.path.join(directory, ".gitattributes"))
            return True
        if os.path.isfile(git_dir):
            add(os.path.join(directory, ".gitignore"))
            add(os.path.join(directory, ".gitattributes"))
            add(git_dir)  # worktree moves rewrite it
            for line in _read_small(git_dir).splitlines():
                if line.startswith("gitdir:"):
                    target = line[len("gitdir:"):].strip()
                    if target:
                        _add_git_dir(
                            target if os.path.isabs(target)
                            else os.path.join(directory, target),
                            add, seen_git_dirs)
                    break
            return True
    except (OSError, ValueError):
        return False
    return False


def _add_git_ancestors(directory: str, add, seen_git_dirs: set) -> None:
    """A git check's path may be any dir inside the repo (the check
    judges the whole repo via rev-parse), and a command cwd inside
    a repo reads repo state too. Watching only <path>/.git missed
    commits entirely for a subdir path, leaving a stale verdict."""
    if not os.path.isdir(directory):
        # A not-yet-created cwd/git path is itself watched, so its
        # creation re-triggers and the search runs then; searching
        # ancestors of a phantom path would adopt whatever repo
        # happens to enclose the claim.
        return
    current = os.path.abspath(directory)
    while not _add_git_at(current, add, seen_git_dirs):
        parent = os.path.dirname(current)
        if parent == current:
            return
        current = parent


def watched_paths(claim_path: str, claim) -> list:
    """Claim file + every evidence path its checks name, resolved.

    Relative paths resolve against the claim's base_dir, matching how
    checks resolve them. Order is stable, duplicates removed. A
    watched directory that is a git repo root -- and a git check or
    command cwd anywhere inside a repo -- also contributes the
    repo's `.git` internals (see _add_git_dir), so a commit (which
    touches neither the directory's mtime nor any named file) still
    re-triggers.
    """
    if not isinstance(claim_path, str) or not claim_path:
        raise ValueError("claim_path must be a non-empty string")
    base_dir = getattr(claim, "base_dir", ".") or "."
    if not isinstance(base_dir, str):
        base_dir = "."
    paths = []
    seen = set()  # `in paths` is O(n^2) on a many-check claim

    def add(resolved: str) -> None:
        resolved = os.path.abspath(resolved)
        if resolved not in seen:
            seen.add(resolved)
            paths.append(resolved)

    add(claim_path)
    _req = getattr(claim, "requirements", None)
    if isinstance(_req, dict) and _req.get("file"):
        add(_resolve_claim_path(_req["file"], base_dir))
    for included in getattr(claim, "includes", []) or []:
        if isinstance(included, str) and included:
            add(included)
    repo_dirs = []  # git paths / command cwds: search ancestors
    for check in getattr(claim, "checks", []) or []:
        if not isinstance(check, dict):
            continue
        for field_name in _PATH_FIELDS:
            value = check.get(field_name)
            if not isinstance(value, str) or not value:
                continue
            resolved = _resolve_claim_path(value, base_dir)
            add(resolved)
            if (check.get("type") == "git" and field_name == "path") \
                    or (check.get("type") == "command"
                        and field_name == "cwd"):
                repo_dirs.append(resolved)
        # A screenshot's local file: page is evidence too.
        local_page = _file_url_path(check.get("url"), base_dir)
        if local_page:
            add(local_page)
        # chromium_path only when it names a path; a bare program name
        # is resolved via PATH by the capture code, and watching
        # <base_dir>/<name> would watch the wrong file. The capture
        # code expanduser()s it and resolves a relative path against
        # the process cwd, while included suites rebase it onto the
        # suite dir (claim-relative intent) -- watch both relative
        # resolutions: missing the real binary is a stale PASS, the
        # extra path costs at most one spurious re-run.
        chromium = check.get("chromium_path")
        if isinstance(chromium, str) and ("/" in chromium
                                          or "\\" in chromium):
            chromium = os.path.expanduser(
                _normalize_separators(chromium))
            if os.path.isabs(chromium) \
                    or _WIN_ABS_RE.match(chromium):
                add(chromium)
            else:
                add(os.path.join(base_dir, chromium))
                add(chromium)  # abspath pins it to the cwd
    # Locked provided inputs + their manifest: editing a seed
    # must re-trigger watch, and report outputs must never
    # overwrite the lock or its inputs (output safety reuses
    # this list as its protected set).
    try:
        from .inputlock import claim_lock_of, locked_paths
        for locked in locked_paths(base_dir,
                                   claim_lock_of(claim)):
            add(locked)
    except Exception:
        pass
    seen_git_dirs = set()
    for directory in repo_dirs:
        _add_git_ancestors(directory, add, seen_git_dirs)
    # Git repo roots among the other watched directories (snapshot
    # the list: add() appends while we iterate).
    for path in list(paths):
        _add_git_at(path, add, seen_git_dirs)
    return paths


def capture_paths(claim) -> list:
    """Paths a check itself rewrites on every run: a screenshot
    check with both url and path captures to that path. These are
    the only paths watch may suppress as self-rewriting; every
    other evidence path changing during a run is an edit whose
    final state must be verified."""
    base_dir = getattr(claim, "base_dir", ".") or "."
    if not isinstance(base_dir, str):
        base_dir = "."
    out = []
    for check in getattr(claim, "checks", []) or []:
        if not isinstance(check, dict) \
                or check.get("type") != "screenshot" \
                or not check.get("url"):
            continue
        value = check.get("path")
        if not isinstance(value, str) or not value:
            continue
        resolved = os.path.abspath(
            _resolve_claim_path(value, base_dir))
        if resolved not in out:
            out.append(resolved)
    return out


def _stat_tuple(stat_fn, path: str):
    try:
        st = stat_fn(path)
    except (OSError, ValueError):
        # Missing, permission-denied, dangling symlink (stat only),
        # or an embedded null byte from a hostile/typo'd claim path:
        # all mean "no usable file here", never a watcher crash.
        return None
    # Mode is in the tuple so chmod registers directly; ctime alone
    # cannot carry it for a fresh file, whose ctime is still
    # settling (recorded as mtime, per _CTIME_SETTLE_NS). Device
    # joins inode (inode numbers repeat across filesystems, so a
    # mount swap could alias), and uid/gid join mode: a chown of a
    # fresh file is likewise ctime-settled away, yet it can flip
    # who may read the evidence.
    ctime = st.st_ctime_ns \
        if st.st_ctime_ns - st.st_mtime_ns > _CTIME_SETTLE_NS \
        else st.st_mtime_ns
    return (st.st_mtime_ns, st.st_size, st.st_dev, st.st_ino,
            st.st_mode, st.st_uid, st.st_gid, ctime)


def snapshot(paths: list) -> dict:
    """{path: ((mtime_ns, size, dev, ino, mode, uid, gid,
    ctime_ns), lstat-tuple)
    or None}, with a still-settling ctime recorded as mtime.

    The first tuple follows symlinks (the evidence itself); the
    second describes the link, so retargeting a symlink to a file
    with identical size/mtime still registers. None means neither
    stat nor lstat could see anything (missing path). A dangling
    symlink yields (None, lstat-tuple), distinct from missing.
    """
    snap = {}
    for path in paths:
        followed = _stat_tuple(os.stat, path)
        link = _stat_tuple(os.lstat, path)
        snap[path] = None if followed is None and link is None \
            else (followed, link)
    return snap


def changed_paths(old: dict, new: dict) -> list:
    """Paths whose snapshot entry differs (edited, created, deleted,
    or newly watched / no longer watched)."""
    return [p for p in sorted(set(old) | set(new)) if old.get(p) != new.get(p)]


def verdict_signature(results: list) -> tuple:
    """What counts as a verdict change worth printing.

    Overall PASS/FAIL, the pass count, and each check's identity
    (type, name) and status in order -- swapping one passing check
    for a different passing check is a new receipt, not the old one.
    Detail text is deliberately excluded: details carry ages, hashes
    and output tails that churn without the verdict changing.
    """
    passed = sum(1 for r in results if r.get("status") == "pass")
    overall = "PASS" if results and passed == len(results) else "FAIL"
    return (overall, passed, len(results),
            tuple((r.get("type"), r.get("name"), r.get("status"))
                  for r in results))


def _claim_fingerprint(claim_dict) -> str:
    """Stable fingerprint of the parsed claim, so a semantic claim
    edit (different task, different assertion, same verdict) prints a
    fresh receipt instead of leaving the old claim's verdict on
    screen. Whitespace-only edits parse identically and do not
    reprint. The fingerprint is only ever compared, never printed,
    so claim contents (e.g. command env) cannot leak through it."""
    try:
        return json.dumps(claim_dict, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(claim_dict)


def _log_safe(text) -> str:
    """One-line text safe for a terminal/CI log (mirrors
    report.log_safe; kept local so watch stays import-light).
    Watch's own ERROR/WARNING lines carry exception text and
    evidence paths, both attacker-controlled via filenames: a raw
    newline in a filename could forge a workflow command
    ("::error::...") at a line start and ESC sequences repaint
    the log. Control/C1/DEL/surrogate characters become escapes."""
    out = []
    for ch in str(text):
        code = ord(ch)
        if code < 0x20 or 0x7F <= code <= 0x9F \
                or 0xD800 <= code <= 0xDFFF:
            out.append(f"\\x{code:02x}" if code <= 0xFF
                       else f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out)


def _freshness_deadline(results, clock) -> float | None:
    """Monotonic time at which a passing check's fresh evidence
    expires (mtime + effective max_age_seconds), or None.

    The effective limit is read from the evidence the check itself
    recorded (per-check vs claim-level vs operator ceiling already
    resolved there); recomputing it from the claim here would get
    the override/ceiling interaction wrong. Only passing, currently
    fresh checks schedule: an already-failing check's verdict does
    not change at expiry, and already-stale evidence only gets
    staler. A diff check's `before` side expires on its own mtime
    under the same limit, so it is statted too."""
    if not results:
        return None
    wall_now = time.time()
    earliest = None
    for result in results:
        if not isinstance(result, dict) \
                or result.get("status") != "pass":
            continue
        evidence = result.get("evidence")
        if not isinstance(evidence, dict) \
                or evidence.get("fresh") is not True:
            continue
        limit = evidence.get("max_age_seconds")
        if isinstance(limit, bool) \
                or not isinstance(limit, (int, float)) \
                or not math.isfinite(limit) or limit < 0:
            continue
        candidates = []
        for key in ("path", "before"):
            path = evidence.get(key)
            if not isinstance(path, str) or not path:
                continue
            try:
                candidates.append(
                    os.path.getmtime(path) + float(limit))
            except (OSError, ValueError):
                continue
        if not candidates:
            # Evidence vanished / became unstattable between the
            # check and scheduling: fall back to the recorded age
            # so expiry still re-runs (and reports the loss)
            # instead of leaving the PASS up.
            age = evidence.get("age_seconds")
            if isinstance(age, (int, float)) \
                    and not isinstance(age, bool) \
                    and math.isfinite(age):
                candidates.append(wall_now + float(limit) - age)
        for expiry in candidates:
            if earliest is None or expiry < earliest:
                earliest = expiry
    if earliest is None:
        return None
    return clock() + (earliest - wall_now)


def _install_stop_handlers() -> dict:
    """SIGINT/SIGTERM/SIGHUP -> KeyboardInterrupt, default disposition only.

    The default disposition kills the watcher instantly, mid-check,
    and a command check's child (own session, so the terminal's
    SIGINT never reaches it) is orphaned and keeps running --
    possibly rewriting evidence after the watcher is gone. Raising
    KeyboardInterrupt instead runs the same cleanup Ctrl-C does.
    A caller-installed handler or SIG_IGN (nohup) is respected;
    off the main thread signals cannot be installed at all.
    Returns {signal: previous handler} to restore.

    SIGINT's normal disposition is not SIG_DFL: CPython installs
    signal.default_int_handler at startup, so a SIG_DFL-only test
    never installed our handler for SIGINT at all -- adding SIGINT
    to the list below was a no-op for the signal it named, and the
    watcher never owned the disposition it claimed to. Treat
    default_int_handler as the default it is and replace it too,
    so the recorded previous handler is default_int_handler and
    restoring it can never reintroduce SIG_DFL (see
    _restore_stop_handlers)."""
    installed = {}
    if threading.current_thread() is not threading.main_thread():
        return installed

    def _stop(signum, frame):
        raise KeyboardInterrupt

    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            current = signal.getsignal(sig)
            if current is signal.SIG_DFL or (
                    name == "SIGINT" and current is getattr(
                        signal, "default_int_handler", None)):
                installed[sig] = signal.signal(sig, _stop)
        except (OSError, ValueError):
            installed.pop(sig, None)
    return installed


def _restore_stop_handlers(installed: dict) -> None:
    """Restore handlers _install_stop_handlers replaced.

    SIGINT is never restored to SIG_DFL: a process that started
    with SIG_DFL (embedded interpreter, handlers not installed)
    would otherwise regain a kill disposition for the whole
    shutdown window after "Stopped watching." -- a second Ctrl-C
    landing there dies by signal (exit -SIGINT) instead of
    exiting cleanly. default_int_handler is CPython's own
    default, so restoring it keeps standard Ctrl-C semantics
    (KeyboardInterrupt) without the kill window."""
    if threading.current_thread() is not threading.main_thread():
        return
    for sig, previous in installed.items():
        if sig == getattr(signal, "SIGINT", None) \
                and previous is signal.SIG_DFL:
            previous = getattr(signal, "default_int_handler",
                               previous)
        try:
            signal.signal(sig, previous)
        except (OSError, ValueError):
            pass


def _default_emit(text, claim_dict, results) -> None:
    # Never print claim_dict/results: a claim can carry command env
    # values, and the render text is the receipt.
    print(text, flush=True)


def _validate_run_output(output, claim_abs: str):
    """Normalize run_once's return, or raise ValueError (-> ERROR
    verdict, watching continues). A malformed return must not crash
    the watcher, iterate a string path character by character, or
    leave watch polling zero paths forever."""
    before_snapshot = None
    self_rewriting = None  # None: caller didn't name capture paths
    try:
        if len(output) == 6:
            (claim_dict, results, paths, render, before_snapshot,
             self_rewriting) = output
        elif len(output) == 5:
            claim_dict, results, paths, render, before_snapshot = output
        else:
            claim_dict, results, paths, render = output
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "run_once must return (claim_dict, results, paths, render)"
            " optionally followed by before_snapshot and "
            "self_rewriting_paths"
        ) from exc
    if before_snapshot is not None and not isinstance(before_snapshot, dict):
        raise ValueError("run_once before_snapshot must be a dict or None")
    if self_rewriting is not None:
        if not isinstance(self_rewriting, (list, tuple, set)) or \
                not all(isinstance(p, str) and p
                        for p in self_rewriting):
            raise ValueError(
                "run_once self_rewriting_paths must be path strings")
        self_rewriting = {os.path.abspath(p) for p in self_rewriting}
    if not isinstance(results, (list, tuple)) or \
            not all(isinstance(r, dict) for r in results):
        raise ValueError("run_once results must be a list of dicts")
    if not isinstance(paths, (list, tuple)) or \
            not all(isinstance(p, str) and p for p in paths):
        raise ValueError("run_once paths must be a list of path strings")
    deduped = list(dict.fromkeys(paths))  # O(n), order-stable
    if claim_abs not in deduped:
        # The claim file is always watched, whatever run_once says:
        # without it, fixing a broken claim could never re-trigger.
        deduped.insert(0, claim_abs)
    return (claim_dict, list(results), deduped, str(render),
            before_snapshot, self_rewriting)


def watch(claim_path: str, interval: float = 2.0, run_once=None,
          sleep=time.sleep, emit=None, max_runs: int | None = None,
          settle_polls: int = _DEFAULT_SETTLE_POLLS,
          clock=time.monotonic) -> int:
    """Poll-and-rerun loop. Returns the number of verdicts printed.

    run_once(claim_path) -> (claim_dict, results, watched, render)
    where watched is the list of paths to poll until the next run; an
    optional fifth element, a snapshot() taken just before the checks
    ran, lets watch detect changes during the very first run and on
    paths a claim edit just added (watch cannot snapshot those before
    run_once reveals them). It
    may raise, in which case the error becomes the current "verdict"
    (printed once per distinct error, watching continues -- a claim
    being edited mid-save must not kill the watcher).
    emit(text, claim_dict, results) receives each verdict block to
    print; the default prints only the text. max_runs caps the number
    of check runs (tests / scripted use). settle_polls caps the
    debounce wait after a detected change (0 disables settling).
    clock is the monotonic time source for freshness-expiry
    scheduling (tests pair a fake clock with a fake sleep).
    KeyboardInterrupt propagates to the caller for a clean exit
    message; it is never swallowed as an ERROR verdict. SIGINT /
    SIGTERM / SIGHUP with the default disposition raise it too
    (see _install_stop_handlers), so no check child is orphaned.
    """
    if not isinstance(claim_path, str) or not claim_path:
        raise ValueError("claim_path must be a non-empty string")
    if isinstance(interval, bool) or \
            not isinstance(interval, (int, float)) or \
            not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval must be a finite number > 0 seconds")
    if not callable(run_once):
        raise ValueError("run_once callable is required")
    if not callable(sleep):
        raise ValueError("sleep must be callable")
    if not callable(clock):
        raise ValueError("clock must be callable")
    if emit is None:
        emit = _default_emit
    if not callable(emit):
        raise ValueError("emit must be callable")
    if max_runs is not None and (isinstance(max_runs, bool)
                                 or not isinstance(max_runs, int)
                                 or max_runs < 1):
        raise ValueError("max_runs must be None or an integer >= 1")
    if isinstance(settle_polls, bool) or \
            not isinstance(settle_polls, int) \
            or not 0 <= settle_polls <= 10000:
        # An unbounded cap lets a continuously-written file starve
        # re-runs for as long as the caller typo'd.
        raise ValueError("settle_polls must be an integer 0..10000")

    effective = min(max(float(interval), MIN_POLL_INTERVAL),
                    MAX_POLL_INTERVAL)
    settle_interval = min(effective, _SETTLE_INTERVAL)
    claim_abs = os.path.abspath(claim_path)

    stop_handlers = _install_stop_handlers()
    try:
        return _watch_loop(
            claim_path, claim_abs, effective, settle_interval,
            run_once, sleep, emit, max_runs, settle_polls, clock)
    finally:
        _restore_stop_handlers(stop_handlers)


def _watch_loop(claim_path, claim_abs, effective, settle_interval,
                run_once, sleep, emit, max_runs, settle_polls,
                clock) -> int:
    printed = 0
    runs = 0
    last_signature = None
    paths = [claim_abs]
    baseline = None  # snapshot taken after the last run
    pending_rerun = False  # something changed during the last run
    self_rewriting = set()  # heuristic: changed during the last run
    named_self_rewriting = None  # capture paths run_once named
    during_streak = {}  # path -> consecutive runs it changed during
    storm_warned = set()  # paths already warned about this episode
    during_run_streak = 0  # consecutive runs with any during-change
    rotating_warned = False  # rotating-storm warning this episode
    expiry_deadline = None  # monotonic: passing evidence goes stale

    while True:
        if baseline is not None:
            # Poll until something changes (or a during-run change
            # already scheduled this rerun -- still sleep first, so
            # reruns are rate-limited by the interval, never a spin).
            # Freshness expiry also ends the poll: wake at the
            # deadline even if the interval is far longer, but never
            # sleep below the poll floor for it, so a tiny
            # max_age_seconds cannot spin check execution either.
            while True:
                nap = effective
                if expiry_deadline is not None:
                    nap = min(nap, max(expiry_deadline - clock(),
                                       MIN_POLL_INTERVAL))
                sleep(nap)
                # Dict compare, not changed_paths(): sorting every
                # watched path on every poll is O(n log n) churn on
                # a many-check claim for a yes/no answer.
                current = snapshot(paths)
                expired = expiry_deadline is not None \
                    and clock() >= expiry_deadline
                if pending_rerun or expired or current != baseline:
                    break
            # Debounce: wait for writes to settle so a mid-save file
            # does not produce a flicker verdict. Capped, so a file
            # under continuous write cannot starve re-runs. An
            # expiry-only wake has no write to settle for, and
            # settling would just extend the stale PASS on screen.
            if pending_rerun or current != baseline:
                previous = current
                for _ in range(settle_polls):
                    sleep(settle_interval)
                    current = snapshot(paths)
                    if current == previous:
                        break
                    previous = current
            if not pending_rerun:
                # Poll/expiry-triggered run: a fresh episode, so
                # the anti-storm budgets below start over. A
                # pending (during-change) rerun keeps counting.
                during_run_streak = 0
                rotating_warned = False
            pending_rerun = False
            expiry_deadline = None
        runs += 1
        before = snapshot(paths)
        claim_dict = results = None
        try:
            (claim_dict, results, paths, render,
             before_snapshot, named) = _validate_run_output(
                run_once(claim_path), claim_abs)
            if named is not None:
                named_self_rewriting = named
            if before_snapshot is not None:
                before = before_snapshot
            signature = (_claim_fingerprint(claim_dict),
                         verdict_signature(results))
        except Exception as exc:  # claim mid-edit, evidence vanished...
            # Log-safe: exception text carries claim/evidence paths,
            # and a newline/ESC in a filename must not forge log
            # lines. The signature keeps the raw text (compared,
            # never printed).
            render = f"ERROR: {_log_safe(exc)}"
            signature = ("ERROR", type(exc).__name__, str(exc))
            # Keep polling the last known paths (claim file always
            # among them) so fixing either the claim or the evidence
            # retriggers.
        if signature != last_signature:
            emit(render, claim_dict, results)
            printed += 1
            last_signature = signature
        # Baseline AFTER the run (and after emit, whose history write
        # may touch a watched directory): evidence a check itself
        # rewrites must not retrigger us forever. But a change that
        # landed *during* the run means this verdict may already be
        # stale, so schedule one more run. Suppression applies only
        # to capture paths run_once named (screenshot url+path);
        # without that, fall back to the heuristic that a path
        # changing during two consecutive runs is self-rewriting.
        # The heuristic alone lost external edits landing during
        # consecutive runs -- the final state was never verified
        # and a stale PASS stayed on screen. The claim file always
        # retriggers.
        baseline = snapshot(paths)
        # Freshness expiry of this verdict (None on ERROR / no
        # max_age limit / already stale): the poll wakes then even
        # if nothing on disk changes. Computed after emit like the
        # baseline, so a history write cannot skew it.
        expiry_deadline = _freshness_deadline(results, clock)
        during = {p for p in before.keys() & baseline.keys()
                  if before[p] != baseline[p]}
        suppress = named_self_rewriting \
            if named_self_rewriting is not None else self_rewriting
        # Anti-storm: a check that rewrites its own evidence every
        # run (a command check regenerating the file a file check
        # verifies, a cwd whose mtime churns) changed during every
        # run, so pending_rerun re-ran it forever at poll rate --
        # executing commands endlessly with no verdict change. A
        # path that changed during 3 consecutive runs is treated
        # as self-rewriting and stops scheduling reruns, but not
        # silently: warn once per episode that its final state
        # was not re-verified (touch the claim to force a run;
        # later poll-detected changes still re-trigger normally).
        # External edits during one or two consecutive runs still
        # schedule the run that verifies the final state. The
        # per-path cap alone was evaded by rotation: a check
        # rewriting evidence A on odd runs and B on even runs
        # reset each path's streak every other run and re-ran at
        # poll rate forever with no warning. So consecutive runs
        # with *any* unsuppressed during-change are also capped
        # (six: external edits during up to five consecutive runs
        # still schedule their verifying run).
        storm = set()
        if named_self_rewriting is not None:
            during_streak = {
                p: during_streak.get(p, 0) + 1
                for p in during - suppress - {claim_abs}}
            storm = {p for p, streak in during_streak.items()
                     if streak >= 3}
            for path in sorted(storm - storm_warned):
                emit(f"WARNING: {_log_safe(path)} changed during "
                     "3 consecutive "
                     "watch runs (a check rewriting its own "
                     "evidence?); not re-running for it again until "
                     "it changes while watch is polling -- touch "
                     "the claim to force a re-run",
                     None, None)
                storm_warned.add(path)
            storm_warned &= set(during_streak)
        active = during - suppress - {claim_abs}
        if active:
            during_run_streak += 1
        else:
            during_run_streak = 0
            rotating_warned = False
        if during_run_streak >= 6 and active - storm:
            storm |= active
            if not rotating_warned:
                emit("WARNING: watched paths changed during 6 "
                     "consecutive watch runs (a check rotating "
                     "rewrites across its own evidence?); not "
                     "re-running for them again until one changes "
                     "while watch is polling -- touch the claim "
                     "to force a re-run",
                     None, None)
                rotating_warned = True
        pending_rerun = bool(during - suppress - storm) or \
            claim_abs in during
        self_rewriting = during - {claim_abs}
        if max_runs is not None and runs >= max_runs:
            return printed
