"""Loop cycle 6: watch-mode adversarial tests.

File changes during watch (including during a run), claim edits,
debounce/settle, CPU-spin guards, malformed run_once output, and CLI
exit codes.

Run: pytest tests/test_loop6_watch.py  OR  python3 tests/test_loop6_watch.py
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim
from showproof.watch import (MAX_POLL_INTERVAL, MIN_POLL_INTERVAL,
                             changed_paths, snapshot, verdict_signature,
                             watch, watched_paths)


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def _claim(tmp, checks):
    claim = parse_claim({"task": "t", "checks": checks})
    claim.base_dir = tmp
    return claim


# ------------------------------------------------------- change detection

def test_snapshot_catches_mtime_restored_same_size_edit():
    """touch -r / rsync -t / cp -p: same size, mtime restored. A plain
    (mtime, size) poll misses this; ctime cannot be restored. The
    restored mtime is an older one, as in the real cases: a ctime
    within the settle window of mtime is writeback/atime settling
    after a fresh write, not an edit (next test), so it is ignored."""
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(os.path.join(tmp, "a.txt"), "AAAA")
        old = os.stat(path).st_mtime_ns - 3600 * 1_000_000_000
        os.utime(path, ns=(old, old))
        snap = snapshot([path])
        _write(path, "BBBB")
        os.utime(path, ns=(old, old))
        assert os.stat(path).st_size == 4
        assert os.stat(path).st_mtime_ns == old
        assert changed_paths(snap, snapshot([path])) == [path]


def test_snapshot_ignores_fresh_file_ctime_settling():
    """A just-written file's ctime moves on its own (writeback
    finalization, first-read atime under relatime) with mtime, size,
    inode and mode unchanged. Counting that as an edit re-triggered
    watch -- re-capturing named screenshot paths and re-running on
    an untouched claim -- intermittently on btrfs. A same-mode chmod
    deterministically reproduces the metadata-only ctime bump."""
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(os.path.join(tmp, "a.txt"), "data")
        snap = snapshot([path])
        os.chmod(path, os.stat(path).st_mode & 0o7777)
        assert changed_paths(snap, snapshot([path])) == []


def test_snapshot_catches_chmod_and_rename_replace():
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(os.path.join(tmp, "a.txt"), "data")
        snap = snapshot([path])
        os.chmod(path, 0o600)  # evidence becomes less readable
        assert changed_paths(snap, snapshot([path])) == [path]
        snap = snapshot([path])
        staging = _write(os.path.join(tmp, ".tmp-save"), "data")
        os.replace(staging, path)  # atomic editor save, same content
        assert changed_paths(snap, snapshot([path])) == [path]


def test_snapshot_symlink_retarget_and_dangling():
    with tempfile.TemporaryDirectory() as tmp:
        one = _write(os.path.join(tmp, "one"), "1111")
        two = _write(os.path.join(tmp, "two"), "2222")
        # Identical size and mtime: only the link target differs.
        os.utime(two, ns=(os.stat(one).st_atime_ns,
                          os.stat(one).st_mtime_ns))
        link = os.path.join(tmp, "link")
        try:
            os.symlink(one, link)
        except OSError:
            return  # platform without symlinks
        snap = snapshot([link])
        os.unlink(link)
        os.symlink(two, link)
        assert changed_paths(snap, snapshot([link])) == [link]
        # Dangling symlink is not the same as a missing path, and
        # retargeting one dangling link to another registers.
        os.unlink(link)
        os.symlink(os.path.join(tmp, "ghost-1"), link)
        dangling = snapshot([link])
        assert dangling[link] is not None
        assert snapshot([os.path.join(tmp, "absent")])[
            os.path.join(tmp, "absent")] is None
        os.unlink(link)
        os.symlink(os.path.join(tmp, "ghost-2"), link)
        assert changed_paths(dangling, snapshot([link])) == [link]


def test_snapshot_null_byte_path_does_not_crash():
    """A claim path with an embedded null byte (JSON "\\u0000") made
    os.stat raise ValueError, killing the watcher outside its error
    handling. It must read as simply missing."""
    with tempfile.TemporaryDirectory() as tmp:
        bad = os.path.join(tmp, "a.txt") + "\x00evil"
        assert snapshot([bad]) == {bad: None}


def test_watched_paths_backslash_baseline_chromium_git():
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "sub"))
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, ".git"))
        _write(os.path.join(repo, ".git", "HEAD"), "ref: refs/heads/main\n")
        claim = _claim(tmp, [
            # Windows-authored path: checks resolve it to sub/out.txt,
            # so watch must poll that, not a literal backslash name.
            {"type": "file", "path": "sub\\out.txt"},
            # url present: chromium_path is a capture-only field and
            # claim validation rejects it on an existing-file shot.
            {"type": "screenshot", "path": "shot.png",
             "url": "http://localhost:9/",
             "baseline": "base.png", "chromium_path": "bin/chrome"},
            {"type": "screenshot", "url": "http://localhost:9/",
             "chromium_path": "chromium"},  # bare name: PATH lookup
            {"type": "git", "path": "repo"},
        ])
        paths = watched_paths(os.path.join(tmp, "claim.json"), claim)
        assert os.path.join(tmp, "sub", "out.txt") in paths, paths
        assert os.path.join(tmp, "shot.png") in paths, paths
        assert os.path.join(tmp, "base.png") in paths, paths
        assert os.path.join(tmp, "bin", "chrome") in paths, paths
        assert os.path.join(tmp, "chromium") not in paths, paths
        # A commit touches neither the repo dir mtime nor named files.
        assert os.path.join(repo, ".git", "HEAD") in paths, paths
        assert os.path.join(repo, ".git", "index") in paths, paths
        # A ref-only move (reset --soft) touches neither HEAD nor
        # index; the reflog / branch ref / packed-refs carry it.
        assert os.path.join(repo, ".git", "logs", "HEAD") in paths, paths
        assert os.path.join(repo, ".git", "packed-refs") in paths, paths
        assert os.path.join(
            repo, ".git", "refs", "heads", "main") in paths, paths


def test_watched_paths_worktree_git_file_and_bad_claim_path():
    with tempfile.TemporaryDirectory() as tmp:
        tree = os.path.join(tmp, "tree")
        os.makedirs(tree)
        _write(os.path.join(tree, ".git"), "gitdir: /elsewhere/.git\n")
        claim = _claim(tmp, [{"type": "git", "path": "tree"}])
        paths = watched_paths(os.path.join(tmp, "claim.json"), claim)
        assert os.path.join(tree, ".git") in paths, paths
        for bad in ("", None, 42):
            try:
                watched_paths(bad, claim)
            except ValueError:
                continue
            raise AssertionError(f"claim_path={bad!r} must raise")


def test_watched_paths_screenshot_file_url_page():
    """A screenshot of a local file: page: editing the page must
    re-trigger, or watch keeps showing the old PASS. Relative,
    absolute, localhost and percent-encoded forms resolve the way
    the check resolves them; http(s) has no local file to watch."""
    with tempfile.TemporaryDirectory() as tmp:
        page = os.path.join(tmp, "my page.html")
        claim = _claim(tmp, [
            {"type": "screenshot", "url": "file:my%20page.html#top"},
            {"type": "screenshot",
             "url": "file://localhost" + page.replace(" ", "%20")},
            {"type": "screenshot", "url": "http://localhost:9/"},
            {"type": "url", "url": "http://localhost:9/"},
        ])
        paths = watched_paths(os.path.join(tmp, "claim.json"), claim)
        assert page in paths, paths
        assert not any("localhost" in p for p in paths), paths


def test_watched_paths_git_subdir_and_worktree_gitdir():
    """A git path may be any dir inside the repo, and a worktree's
    HEAD/index live in the gitdir its .git file names. Watching
    only <path>/.git missed every commit in both shapes."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, ".git", "refs", "heads"))
        os.makedirs(os.path.join(repo, "sub", "deep"))
        _write(os.path.join(repo, ".git", "HEAD"),
               "ref: refs/heads/main\n")
        gitdir = os.path.join(tmp, "main.git", "worktrees", "wt")
        os.makedirs(gitdir)
        _write(os.path.join(gitdir, "HEAD"), "ref: refs/heads/wt\n")
        _write(os.path.join(gitdir, "commondir"), "../..\n")
        tree = os.path.join(tmp, "wt")
        os.makedirs(tree)
        _write(os.path.join(tree, ".git"), f"gitdir: {gitdir}\n")
        claim = _claim(tmp, [
            {"type": "git", "path": "repo/sub/deep"},
            {"type": "git", "path": "wt"},
            {"type": "command", "command": "true",
             "cwd": "repo/sub"},
        ])
        paths = watched_paths(os.path.join(tmp, "claim.json"), claim)
        for name in ("HEAD", "index", os.path.join("logs", "HEAD"),
                     "packed-refs",
                     os.path.join("refs", "heads", "main")):
            assert os.path.join(repo, ".git", name) in paths, paths
        assert os.path.join(tree, ".git") in paths, paths
        assert os.path.join(gitdir, "HEAD") in paths, paths
        assert os.path.join(gitdir, "index") in paths, paths
        # Branch refs / packed-refs live in the common dir.
        common = os.path.join(tmp, "main.git")
        assert os.path.join(common, "packed-refs") in paths, paths
        assert os.path.join(
            common, "refs", "heads", "wt") in paths, paths


def test_watched_paths_windows_abs_and_chromium_forms():
    """Windows-absolute evidence is opened as written, never joined
    onto the claim dir; chromium_path is expanduser()'d by the
    capture code and a relative one resolves against the cwd there
    (claim-relative in included suites), so both are watched."""
    with tempfile.TemporaryDirectory() as tmp:
        home = os.environ.get("HOME")
        os.environ["HOME"] = os.path.join(tmp, "home")
        try:
            claim = _claim(tmp, [
                {"type": "file", "path": "C:\\evidence\\out.txt"},
                {"type": "screenshot", "url": "http://localhost:9/",
                 "chromium_path": "~/bin/chrome"},
                {"type": "screenshot", "url": "http://localhost:9/",
                 "chromium_path": "bin/chrome"},
            ])
            paths = watched_paths(os.path.join(tmp, "claim.json"),
                                  claim)
        finally:
            if home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = home
        assert os.path.join(tmp, "C:", "evidence", "out.txt") \
            not in paths, paths
        assert os.path.abspath(os.path.join(
            "C:", "evidence", "out.txt")) in paths, paths
        assert os.path.join(tmp, "home", "bin", "chrome") in paths, paths
        assert os.path.join(tmp, "bin", "chrome") in paths, paths
        assert os.path.join(tmp, "~", "bin", "chrome") not in paths, \
            paths
        assert os.path.abspath(os.path.join("bin", "chrome")) \
            in paths, paths


# ------------------------------------------------------------ validation

def test_watch_rejects_bad_arguments_upfront():
    def run_once(_path):
        return {"task": "t"}, [{"status": "pass"}], [], "x"

    bad_calls = [
        {"interval": float("nan")}, {"interval": float("inf")},
        {"interval": -1}, {"interval": "2"}, {"interval": True},
        {"interval": None}, {"max_runs": 0}, {"max_runs": -3},
        {"max_runs": True}, {"max_runs": 1.5},
        {"settle_polls": -1}, {"settle_polls": 0.5},
        {"run_once": None}, {"run_once": "nope"},
        {"sleep": None}, {"emit": "nope"},
    ]
    for overrides in bad_calls:
        kwargs = {"interval": 0.1, "run_once": run_once,
                  "sleep": lambda _i: None, "emit": lambda *a: None,
                  "max_runs": 1}
        kwargs.update(overrides)
        try:
            watch("claim.json", **kwargs)
        except ValueError:
            continue
        raise AssertionError(f"{overrides} must raise ValueError")
    for bad_path in ("", None):
        try:
            watch(bad_path, run_once=run_once)
        except ValueError:
            continue
        raise AssertionError(f"claim_path={bad_path!r} must raise")


def test_interval_floored_and_capped_no_spin_no_overflow():
    """--interval 1e-9 busy-spun stat(); 1e308 overflowed time.sleep
    and killed watch after the first verdict."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "v0")
        for interval, expected_poll in ((1e-9, MIN_POLL_INTERVAL),
                                        (1e308, MAX_POLL_INTERVAL)):
            sleeps = []
            ticks = [0]

            def sleep(seconds):
                sleeps.append(seconds)
                ticks[0] += 1
                _write(evidence, "v" * (ticks[0] + 2))

            watch(claim_path, interval=interval,
                  run_once=lambda p: ({"task": "t"},
                                      [{"status": "pass"}],
                                      [p, evidence], "PASS"),
                  sleep=sleep, emit=lambda *a: None, max_runs=2)
            assert sleeps and sleeps[0] == expected_poll, sleeps
            assert all(MIN_POLL_INTERVAL <= s <= MAX_POLL_INTERVAL
                       for s in sleeps), sleeps


# ---------------------------------------------- changes during a run

def _during_run_watch(tmp, edit_on_runs, max_runs, use_before=False):
    """run_once edits evidence/claim mid-run; sleep does nothing, so
    only during-run detection can produce the next run."""
    claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
    evidence = _write(os.path.join(tmp, "ev.txt"), "v0")
    runs = []

    def run_once(path):
        runs.append(len(runs) + 1)
        before = snapshot([claim_path, evidence]) if use_before else None
        if len(runs) in edit_on_runs:
            target, text = edit_on_runs[len(runs)]
            _write(target, text)
        output = ({"task": "t"}, [{"status": "pass"}],
                  [claim_path, evidence], f"run{len(runs)}")
        return output + (before,) if use_before else output

    watch(claim_path, interval=0.05, run_once=run_once,
          sleep=lambda _i: None, emit=lambda *a: None,
          max_runs=max_runs)
    return runs, claim_path, evidence


def test_evidence_change_during_run_is_not_swallowed():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "v0")
        runs = []
        sleeps = [0]

        def run_once(path):
            runs.append(len(runs) + 1)
            if len(runs) == 2:
                # Edit lands during run 2 (paths known from run 1);
                # the old baseline-after-run design swallowed it
                # forever, leaving run 2's verdict stale.
                _write(evidence, "changed-during-run")
            return ({"task": "t"}, [{"status": "pass"}],
                    [claim_path, evidence], "PASS")

        def sleep(_interval):
            sleeps[0] += 1
            if sleeps[0] == 1:
                _write(evidence, "trigger-run-2")

        watch(claim_path, interval=0.05, run_once=run_once, sleep=sleep,
              emit=lambda *a: None, max_runs=3)
        assert runs == [1, 2, 3], runs


def test_first_run_change_detected_via_before_snapshot():
    with tempfile.TemporaryDirectory() as tmp:
        evidence = os.path.join(tmp, "ev.txt")
        runs, _, _ = _during_run_watch(
            tmp, {1: (evidence, "changed-during-first-run")},
            max_runs=2, use_before=True)
        assert runs == [1, 2], runs


def test_claim_edit_during_every_run_always_retriggers():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = os.path.join(tmp, "claim.json")
        runs, _, _ = _during_run_watch(
            tmp, {1: (claim_path, '{"edit": 1}'),
                  2: (claim_path, '{"edit": 22}')},
            max_runs=3)
        assert runs == [1, 2, 3], runs


def test_self_rewriting_evidence_does_not_loop_forever():
    """A screenshot check capturing to its named path rewrites the
    evidence on every run. One extra run is fine; an endless
    re-capture loop is not."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "shot.png"), "frame0")
        runs = [0]
        sleeps = [0]

        def run_once(path):
            runs[0] += 1
            # CLI-style: snapshot before the checks rewrite evidence.
            before = snapshot([claim_path, evidence])
            _write(evidence, f"frame{runs[0]}-captured")
            return ({"task": "t"}, [{"status": "pass"}],
                    [claim_path, evidence], "PASS", before)

        def sleep(_interval):
            sleeps[0] += 1
            if sleeps[0] > 8:
                raise KeyboardInterrupt

        try:
            watch(claim_path, interval=0.05, run_once=run_once,
                  sleep=sleep, emit=lambda *a: None)
        except KeyboardInterrupt:
            pass
        # Initial run + the one scheduled rerun, then quiet polling.
        assert runs[0] == 2, runs


# ---------------------------------------------------------------- debounce

def test_debounce_skips_mid_save_partial_content():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "complete-v1")
        seen = []
        ticks = [0]

        def run_once(path):
            with open(evidence, encoding="utf-8") as fh:
                seen.append(fh.read())
            return ({"task": "t"}, [{"status": "pass"}],
                    [claim_path, evidence], "PASS")

        def sleep(_interval):
            ticks[0] += 1
            if ticks[0] == 1:
                _write(evidence, "partial-")  # editor mid-save
            elif ticks[0] == 2:
                _write(evidence, "complete-v2-longer")

        watch(claim_path, interval=0.05, run_once=run_once, sleep=sleep,
              emit=lambda *a: None, max_runs=2)
        assert seen == ["complete-v1", "complete-v2-longer"], seen


def test_debounce_cap_prevents_starvation():
    """A file under continuous write must still get re-runs."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "v0")
        runs = [0]
        ticks = [0]

        def run_once(path):
            runs[0] += 1
            return ({"task": "t"}, [{"status": "pass"}],
                    [claim_path, evidence], "PASS")

        def sleep(_interval):
            ticks[0] += 1
            _write(evidence, "growing-" + "x" * ticks[0])

        watch(claim_path, interval=0.05, run_once=run_once, sleep=sleep,
              emit=lambda *a: None, max_runs=3)
        assert runs[0] == 3, runs


# ------------------------------------------- malformed output / signature

def test_malformed_run_once_output_errors_and_recovers():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "v0")
        outputs = [
            ({"task": "t"}, [{"status": "pass"}], None, "bad paths"),
            ({"task": "t"}, [{"status": "pass"}], "abc", "string paths"),
            ({"task": "t"}, "not-results", [claim_path], "bad results"),
            ({"task": "t"}, [{"status": "pass"}],
             [claim_path, evidence], "recovered"),
        ]
        printed = []
        ticks = [0]

        def run_once(path):
            return outputs.pop(0)

        def sleep(_interval):
            # Until a run succeeds only the claim is watched.
            ticks[0] += 1
            _write(claim_path, '{"tick": %d}' % ticks[0])

        watch(claim_path, interval=0.05, run_once=run_once, sleep=sleep,
              emit=lambda text, c, r: printed.append(text), max_runs=4)
        # Four runs, three prints: the two identical paths errors
        # dedupe to one ERROR line, then results error, then recovery.
        assert len(printed) == 3, printed
        assert all(p.startswith("ERROR:") for p in printed[:2]), printed
        assert printed[2] == "recovered", printed


def test_empty_paths_still_watches_claim_file():
    """run_once returning no paths used to leave watch polling
    nothing, silently dead forever."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        runs = [0]
        ticks = [0]

        def run_once(path):
            runs[0] += 1
            return {"task": "t"}, [{"status": "pass"}], [], "PASS"

        def sleep(_interval):
            ticks[0] += 1
            _write(claim_path, '{"tick": %d}' % ticks[0])

        watch(claim_path, interval=0.05, run_once=run_once, sleep=sleep,
              emit=lambda *a: None, max_runs=2)
        assert runs[0] == 2, runs


def test_signature_covers_check_identity_and_claim_edits():
    assert verdict_signature(
        [{"type": "file", "name": "a", "status": "pass"}]) != \
        verdict_signature(
            [{"type": "video", "name": "b", "status": "pass"}])
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "v0")
        claims = [{"task": "first", "checks": [{"contains": "alpha"}]},
                  {"task": "second", "checks": [{"contains": "beta"}]},
                  {"task": "second", "checks": [{"contains": "beta"}]}]
        printed = []
        ticks = [0]

        def run_once(path):
            return (claims.pop(0), [{"type": "file", "name": "x",
                                     "status": "pass"}],
                    [claim_path, evidence], "PASS")

        def sleep(_interval):
            ticks[0] += 1
            _write(evidence, "v" * (ticks[0] + 2))

        watch(claim_path, interval=0.05, run_once=run_once, sleep=sleep,
              emit=lambda text, c, r: printed.append(text), max_runs=3)
        # Semantic claim edit reprints even though verdict is unchanged;
        # the identical third run does not.
        assert printed == ["PASS", "PASS"], printed


def test_error_signature_includes_exception_type():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "v0")
        errors = [ValueError("same message"), TypeError("same message")]
        printed = []
        ticks = [0]

        def run_once(path):
            if errors:
                raise errors.pop(0)
            return ({"task": "t"}, [{"status": "pass"}],
                    [claim_path, evidence], "PASS")

        def sleep(_interval):
            ticks[0] += 1
            _write(claim_path, '{"tick": %d}' % ticks[0])

        watch(claim_path, interval=0.05, run_once=run_once, sleep=sleep,
              emit=lambda text, c, r: printed.append(text), max_runs=3)
        assert len(printed) == 3, printed


def test_default_emit_prints_only_render_not_claim():
    """The old default emit=print dumped claim_dict (command env
    values included) and results to stdout."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            watch(claim_path, interval=0.05,
                  run_once=lambda p: (
                      {"task": "t",
                       "checks": [{"env": {"TOKEN": "s3cret-value"}}]},
                      [{"status": "pass"}], [p], "the receipt"),
                  sleep=lambda _i: None, max_runs=1)
        assert out.getvalue() == "the receipt\n", out.getvalue()


def test_keyboard_interrupt_not_swallowed_as_error():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")

        def run_once(path):
            raise KeyboardInterrupt

        try:
            watch(claim_path, interval=0.05, run_once=run_once,
                  sleep=lambda _i: None, emit=lambda *a: None)
        except KeyboardInterrupt:
            return
        raise AssertionError("KeyboardInterrupt must propagate")


# --------------------------------------------------------------------- CLI

def _cli_env():
    src = os.path.abspath(os.path.join(os.path.dirname(__file__),
                                       "..", "src"))
    return {**os.environ, "PYTHONPATH": src, "SHOWPROOF_NO_HISTORY": "1"}


def _watch_cli(tmp, interval, act=None, wait=1.2):
    """Start real watch, optionally act(), SIGINT, return (rc, out)."""
    claim_path = os.path.join(tmp, "claim.json")
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof", "watch", claim_path,
         "--interval", str(interval)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env=_cli_env())
    try:
        time.sleep(wait)
        if act is not None:
            act()
            time.sleep(1.5)
        proc.send_signal(2)  # SIGINT, like Ctrl-C
        out, _ = proc.communicate(timeout=10)
    except BaseException:
        proc.kill()
        raise
    return proc.returncode, out


def _simple_claim(tmp, contains="hi"):
    _write(os.path.join(tmp, "x.txt"), "hi there\n")
    _write(os.path.join(tmp, "claim.json"), json.dumps(
        {"task": "t", "checks": [
            {"type": "file", "path": "x.txt", "contains": contains}]}))


def test_cli_watch_huge_and_tiny_interval_exit_zero_on_sigint():
    with tempfile.TemporaryDirectory() as tmp:
        _simple_claim(tmp)
        rc, out = _watch_cli(tmp, "1e308")
        assert rc == 0, (rc, out)  # was OverflowError crash, exit 2
        assert "every 3600s" in out, out
        assert "Verdict: PASS" in out, out
        assert "Stopped watching." in out, out
        rc, out = _watch_cli(tmp, "0.000000001")
        assert rc == 0, (rc, out)
        assert f"every {MIN_POLL_INTERVAL:g}s" in out, out


def test_cli_watch_claim_edit_reruns_and_flips_verdict():
    with tempfile.TemporaryDirectory() as tmp:
        _simple_claim(tmp, contains="alpha")  # evidence says "hi there"

        def fix_claim():
            _simple_claim(tmp, contains="hi")

        rc, out = _watch_cli(tmp, "0.1", act=fix_claim)
        assert rc == 0, (rc, out)
        assert "Verdict: FAIL" in out, out
        assert "Verdict: PASS" in out, out
        assert out.index("Verdict: FAIL") < out.index("Verdict: PASS"), out


def test_cli_watch_usage_errors_exit_2():
    with tempfile.TemporaryDirectory() as tmp:
        _simple_claim(tmp)
        cases = [
            (["watch", tmp], "directory"),
            (["watch", os.path.join(tmp, "missing.json")], "not found"),
            (["watch", os.path.join(tmp, "claim.json"),
              "--interval", "nan"], "interval"),
            (["watch", os.path.join(tmp, "claim.json"),
              "--interval", "inf"], "interval"),
            (["watch", os.path.join(tmp, "claim.json"),
              "--interval", "-1"], "interval"),
        ]
        for argv, needle in cases:
            proc = subprocess.run(
                [sys.executable, "-m", "showproof", *argv],
                capture_output=True, text=True, env=_cli_env(), timeout=30)
            assert proc.returncode == 2, (argv, proc.stdout, proc.stderr)
            assert needle in proc.stderr, (argv, proc.stderr)


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
