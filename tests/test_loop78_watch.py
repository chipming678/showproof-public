"""Loop 78: watch adversarial round 4.

Freshness (max_age_seconds) expiry with no file change, SIGTERM /
SIGHUP orphaning a command check's child, log injection through
watch's own ERROR/WARNING lines and the CLI Watching line, storm
recovery, and claim/include/git change detection end to end.

Run: pytest tests/test_loop78_watch.py
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import load_claim
from showproof.watch import snapshot, watch, watched_paths


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def _cli_env():
    src = os.path.abspath(os.path.join(os.path.dirname(__file__),
                                       "..", "src"))
    return {**os.environ, "PYTHONPATH": src,
            "SHOWPROOF_NO_HISTORY": "1"}


# ------------------------------------------------------ freshness expiry

def test_freshness_expiry_reruns_without_any_file_change():
    """A PASS under max_age_seconds stops being true with time
    alone. Watch used to poll only file changes, so the expired
    PASS stayed on screen forever. The re-run must wake at the
    expiry even when the poll interval is far longer, and must not
    pay the settle delay (no write to settle for)."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "hi")
        printed, sleeps, runs = [], [], [0]
        now = [1000.0]

        def run_once(path):
            runs[0] += 1
            if runs[0] == 1:
                result = {"type": "file", "name": "ev",
                          "status": "pass",
                          "evidence": {"path": evidence,
                                       "fresh": True,
                                       "max_age_seconds": 2.0}}
                return {"task": "t"}, [result], \
                    [claim_path, evidence], "PASS"
            result = {"type": "file", "name": "ev", "status": "fail",
                      "evidence": {"path": evidence, "fresh": False,
                                   "max_age_seconds": 2.0}}
            return {"task": "t"}, [result], \
                [claim_path, evidence], "FAIL stale"

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        watch(claim_path, interval=600, run_once=run_once,
              sleep=sleep, clock=lambda: now[0],
              emit=lambda text, c, r: printed.append(text),
              max_runs=2)
        assert runs[0] == 2, runs
        assert printed == ["PASS", "FAIL stale"], printed
        # One wake at the ~2s expiry, not the 600s interval, and no
        # settle sleep after it.
        assert len(sleeps) == 1, sleeps
        assert 0 < sleeps[0] <= 2.1, sleeps


def test_freshness_expiry_uses_diff_before_side_mtime():
    """A diff check's `before` image expires on its own mtime under
    the same limit; scheduling only from `path` (the after side)
    would leave the PASS up long past the before side's expiry."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        before = _write(os.path.join(tmp, "before.png"), "b")
        after = _write(os.path.join(tmp, "after.png"), "a")
        old = time.time() - 90
        os.utime(before, (old, old))
        sleeps, runs = [], [0]
        now = [0.0]

        def run_once(path):
            runs[0] += 1
            result = {"type": "diff", "name": "d", "status": "pass",
                      "evidence": {"path": after, "before": before,
                                   "fresh": True,
                                   "max_age_seconds": 100.0}}
            return {"task": "t"}, [result], \
                [claim_path, before, after], "PASS"

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        watch(claim_path, interval=600, run_once=run_once,
              sleep=sleep, clock=lambda: now[0],
              emit=lambda *a: None, max_runs=2)
        assert runs[0] == 2, runs
        assert sleeps and sleeps[0] <= 11, sleeps


def test_freshness_expiry_age_fallback_when_path_unstattable():
    """Evidence deleted between check and scheduling: the recorded
    age still schedules the expiry re-run that reports the loss."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        missing = os.path.join(tmp, "gone.txt")
        sleeps, runs = [], [0]
        now = [0.0]

        def run_once(path):
            runs[0] += 1
            result = {"type": "file", "name": "ev", "status": "pass",
                      "evidence": {"path": missing, "fresh": True,
                                   "age_seconds": 1.5,
                                   "max_age_seconds": 2.0}}
            return {"task": "t"}, [result], [claim_path], "PASS"

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        watch(claim_path, interval=600, run_once=run_once,
              sleep=sleep, clock=lambda: now[0],
              emit=lambda *a: None, max_runs=2)
        assert runs[0] == 2, runs
        assert sleeps and sleeps[0] <= 0.6, sleeps


def test_no_expiry_rerun_for_failing_stale_or_unlimited():
    """Expiry scheduling only for passing+fresh+limited evidence:
    an already-failing or already-stale verdict does not change at
    expiry, and unlimited evidence never expires. Scheduling any
    of those would re-execute checks for nothing."""
    cases = [
        {"status": "fail",
         "evidence": {"fresh": True, "max_age_seconds": 0.1}},
        {"status": "pass",
         "evidence": {"fresh": False, "max_age_seconds": 0.1}},
        {"status": "pass", "evidence": {}},
        {"status": "pass",
         "evidence": {"fresh": True, "max_age_seconds": "soon"}},
        {"status": "pass",
         "evidence": {"fresh": True, "max_age_seconds": True}},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "hi")
        for case in cases:
            result = {"type": "file", "name": "ev", **case}
            result["evidence"] = {**case["evidence"],
                                  "path": evidence}
            runs, polls = [0], [0]

            def run_once(path, result=result):
                runs[0] += 1
                return {"task": "t"}, [result], \
                    [claim_path, evidence], "verdict"

            def sleep(_seconds):
                polls[0] += 1
                if polls[0] > 3:
                    raise KeyboardInterrupt

            try:
                watch(claim_path, interval=0.05, run_once=run_once,
                      sleep=sleep, emit=lambda *a: None)
            except KeyboardInterrupt:
                pass
            assert runs[0] == 1, (case, runs)


def test_watch_rejects_bad_clock():
    try:
        watch("claim.json", interval=0.1,
              run_once=lambda p: None, clock="nope")
    except ValueError:
        return
    raise AssertionError("clock='nope' must raise ValueError")


# ------------------------------------------------------------ log safety

def test_error_and_storm_warning_lines_are_log_safe():
    """Watch's own lines carry exception text and evidence paths.
    A newline/ESC in a filename must not forge a CI workflow
    command at a line start or repaint the log."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evil = _write(
            os.path.join(tmp, "ev\n::error::forged\x1b[31m.txt"),
            "v0")
        printed, runs = [], [0]

        def run_once(path):
            runs[0] += 1
            before = snapshot([claim_path, evil])
            _write(evil, "v" * (runs[0] + 2))
            return ({"task": "t"}, [{"status": "pass"}],
                    [claim_path, evil], "PASS", before, [])

        watch(claim_path, interval=0.05, run_once=run_once,
              sleep=lambda _s: None,
              emit=lambda text, c, r: printed.append(text),
              max_runs=3)
        warnings = [p for p in printed if p.startswith("WARNING:")]
        assert len(warnings) == 1, printed
        assert "\n::error::" not in warnings[0], warnings
        assert "\x1b" not in warnings[0], warnings
        assert "\\x0a" in warnings[0], warnings

        printed.clear()

        def bad(_path):
            raise ValueError("bad\n::error::forged\x1b[31m")

        watch(claim_path, interval=0.05, run_once=bad,
              sleep=lambda _s: None,
              emit=lambda text, c, r: printed.append(text),
              max_runs=1)
        assert len(printed) == 1, printed
        assert "\n::error::" not in printed[0], printed
        assert "\x1b" not in printed[0], printed
        assert printed[0].startswith("ERROR: bad\\x0a"), printed


# ------------------------------------------------------------- SIGTERM

def test_stop_handler_installed_restored_and_custom_respected():
    if not hasattr(signal, "SIGTERM"):
        return
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        seen = []

        def run_once(path):
            seen.append(signal.getsignal(signal.SIGTERM))
            return {"task": "t"}, [{"status": "pass"}], [path], "PASS"

        before = signal.getsignal(signal.SIGTERM)
        watch(claim_path, interval=0.05, run_once=run_once,
              sleep=lambda _s: None, emit=lambda *a: None, max_runs=1)
        # Installed during the loop (not the default kill), restored
        # afterwards -- embedding callers keep their disposition.
        if before is signal.SIG_DFL:
            assert seen[0] is not signal.SIG_DFL, seen
        assert signal.getsignal(signal.SIGTERM) is before

        def custom(signum, frame):
            pass

        signal.signal(signal.SIGTERM, custom)
        try:
            seen.clear()
            watch(claim_path, interval=0.05, run_once=run_once,
                  sleep=lambda _s: None, emit=lambda *a: None,
                  max_runs=1)
            assert seen[0] is custom, seen
            assert signal.getsignal(signal.SIGTERM) is custom
        finally:
            signal.signal(signal.SIGTERM, before)


def test_sigint_default_handler_replaced_and_never_restored_to_dfl():
    """SIGINT's normal disposition is default_int_handler, not
    SIG_DFL, so a SIG_DFL-only install never owned SIGINT (the
    banner fix was a no-op for SIGINT) and restore could put
    SIG_DFL back for the shutdown window, where a second Ctrl-C
    dies by signal (-SIGINT) instead of exiting cleanly."""
    if not hasattr(signal, "SIGINT") or \
            not hasattr(signal, "default_int_handler"):
        return
    from showproof.watch import (_install_stop_handlers,
                                 _restore_stop_handlers)

    before = signal.getsignal(signal.SIGINT)
    try:
        # Normal CPython disposition: replaced during watch,
        # restored exactly afterwards.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        with tempfile.TemporaryDirectory() as tmp:
            claim_path = _write(os.path.join(tmp, "claim.json"),
                                "{}")
            seen = []

            def run_once(path):
                seen.append(signal.getsignal(signal.SIGINT))
                return {"task": "t"}, [{"status": "pass"}], \
                    [path], "PASS"

            watch(claim_path, interval=0.05, run_once=run_once,
                  sleep=lambda _s: None, emit=lambda *a: None,
                  max_runs=1)
            assert seen[0] is not signal.default_int_handler, seen
            assert seen[0] is not signal.SIG_DFL, seen
        assert signal.getsignal(signal.SIGINT) is \
            signal.default_int_handler

        # Started from SIG_DFL: restore lands on
        # default_int_handler, never back on the kill disposition.
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        installed = _install_stop_handlers()
        assert signal.SIGINT in installed
        _restore_stop_handlers(installed)
        assert signal.getsignal(signal.SIGINT) is \
            signal.default_int_handler

        # A caller's own handler and SIG_IGN are still respected.
        def custom(signum, frame):
            pass

        for disposition in (custom, signal.SIG_IGN):
            signal.signal(signal.SIGINT, disposition)
            installed = _install_stop_handlers()
            assert signal.SIGINT not in installed
            assert signal.getsignal(signal.SIGINT) is disposition
            _restore_stop_handlers(installed)
            assert signal.getsignal(signal.SIGINT) is disposition
    finally:
        signal.signal(signal.SIGINT, before)


# --------------------------------------------------------- storm recovery

def test_storm_cap_recovers_on_poll_change_and_verifies_final():
    """After the anti-storm cap stops re-runs for a self-rewriting
    evidence file, a later external edit seen while polling must
    re-trigger, verify the final state, and not warn again when
    the rewriting has stopped."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = _write(os.path.join(tmp, "claim.json"), "{}")
        evidence = _write(os.path.join(tmp, "ev.txt"), "v0")
        printed, runs = [], [0]
        state = {"edited": False, "quiet_polls": 0}

        def run_once(path):
            runs[0] += 1
            before = snapshot([claim_path, evidence])
            if runs[0] <= 3:
                _write(evidence, "self-" + "x" * runs[0])
                return ({"task": "t"}, [{"status": "pass"}],
                        [claim_path, evidence], "PASS", before, [])
            with open(evidence, encoding="utf-8") as fh:
                final = fh.read()
            return ({"task": "t"}, [{"status": "fail"}],
                    [claim_path, evidence], f"final:{final}",
                    before, [])

        def sleep(_seconds):
            if runs[0] == 3 and not state["edited"]:
                state["edited"] = True
                _write(evidence, "external-final-state")
            elif runs[0] >= 4:
                state["quiet_polls"] += 1
                if state["quiet_polls"] > 3:
                    raise KeyboardInterrupt

        try:
            watch(claim_path, interval=0.05, run_once=run_once,
                  sleep=sleep,
                  emit=lambda text, c, r: printed.append(text))
        except KeyboardInterrupt:
            pass
        assert runs[0] == 4, runs
        warnings = [p for p in printed if p.startswith("WARNING:")]
        assert len(warnings) == 1, printed
        assert printed[-1] == "final:external-final-state", printed


# ---------------------------------------------- claim / include / delete

def test_claim_edit_adding_check_watches_new_evidence():
    """Editing the claim to add a check must watch the new check's
    evidence from then on: editing that evidence flips the verdict
    without touching the claim again."""
    with tempfile.TemporaryDirectory() as tmp:
        claim_path = os.path.join(tmp, "claim.json")
        ev1 = _write(os.path.join(tmp, "one.txt"), "good")
        ev2 = _write(os.path.join(tmp, "two.txt"), "good")
        _write(claim_path, json.dumps({"checks": ["one.txt"]}))
        printed, ticks = [], [0]

        def run_once(path):
            with open(path, encoding="utf-8") as fh:
                names = json.load(fh)["checks"]
            results, paths = [], [path]
            for name in names:
                target = os.path.join(tmp, name)
                paths.append(target)
                with open(target, encoding="utf-8") as fh:
                    ok = fh.read() == "good"
                results.append({"type": "file", "name": name,
                                "status": "pass" if ok else "fail"})
            return {"checks": names}, results, paths, \
                f"{sum(r['status'] == 'pass' for r in results)}" \
                f"/{len(results)}"

        def sleep(_seconds):
            ticks[0] += 1
            if ticks[0] == 1:
                _write(claim_path,
                       json.dumps({"checks": ["one.txt", "two.txt"]}))
            elif ticks[0] >= 3:
                _write(ev2, "broken-" + "x" * ticks[0])

        watch(claim_path, interval=0.05, run_once=run_once,
              sleep=sleep,
              emit=lambda text, c, r: printed.append(text),
              max_runs=3)
        assert printed == ["1/1", "2/2", "1/2"], printed
        assert os.path.exists(ev1)


def test_included_suite_and_its_evidence_are_watched():
    with tempfile.TemporaryDirectory() as tmp:
        suite_dir = os.path.join(tmp, "suite")
        os.makedirs(suite_dir)
        suite = _write(os.path.join(suite_dir, "suite.json"),
                       json.dumps({"task": "s", "checks": [
                           {"type": "file", "path": "ev.txt",
                            "contains": "hi"}]}))
        _write(os.path.join(suite_dir, "ev.txt"), "hi")
        root = _write(os.path.join(tmp, "claim.json"),
                      json.dumps({"task": "t",
                                  "include": ["suite/suite.json"],
                                  "checks": [
                                      {"type": "file",
                                       "path": "root.txt"}]}))
        _write(os.path.join(tmp, "root.txt"), "x")
        claim = load_claim(root)
        paths = watched_paths(root, claim)
        assert suite in paths, paths
        assert os.path.join(suite_dir, "ev.txt") in paths, paths
        snap = snapshot(paths)
        _write(suite, json.dumps({"task": "s2", "checks": [
            {"type": "file", "path": "ev.txt", "contains": "bye"}]}))
        assert snapshot(paths)[suite] != snap[suite]


def test_evidence_delete_recreate_and_dir_entry_register():
    with tempfile.TemporaryDirectory() as tmp:
        evidence = _write(os.path.join(tmp, "ev.txt"), "same")
        snap = snapshot([evidence])
        os.unlink(evidence)
        assert snapshot([evidence])[evidence] is None
        _write(evidence, "same")  # recreated, identical content
        assert snapshot([evidence]) != snap
        directory = os.path.join(tmp, "dir")
        os.makedirs(directory)
        snap = snapshot([directory])
        _write(os.path.join(directory, "new-entry"), "x")
        assert snapshot([directory]) != snap


# ------------------------------------------------------------------- CLI

def _read_until(proc, needle, timeout):
    """Read watch stdout until needle appears (or timeout)."""
    import select
    chunks, deadline = [], time.time() + timeout
    fd = proc.stdout.fileno()
    while needle not in "".join(chunks):
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            break
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk.decode("utf-8", "replace"))
    return "".join(chunks)


def _start_watch(tmp, claim_path, interval="0.2"):
    return subprocess.Popen(
        [sys.executable, "-m", "showproof", "watch", claim_path,
         "--interval", interval],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env=_cli_env(), cwd=tmp)


def test_cli_watch_max_age_expiry_flips_pass_to_fail():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "x.txt"), "hi")
        claim_path = _write(os.path.join(tmp, "claim.json"),
                            json.dumps({"task": "t", "checks": [
                                {"type": "file", "path": "x.txt",
                                 "contains": "hi",
                                 "max_age_seconds": 2}]}))
        proc = _start_watch(tmp, claim_path)
        try:
            # Expiry at 2s; no file ever changes.
            out = _read_until(proc, "Verdict: FAIL", timeout=30)
            proc.send_signal(signal.SIGINT)
            rest, _ = proc.communicate(timeout=10)
            out += rest
        except BaseException:
            proc.kill()
            raise
        assert proc.returncode == 0, (proc.returncode, out)
        assert "Verdict: PASS" in out, out
        assert "Verdict: FAIL" in out, out
        assert out.index("Verdict: PASS") < \
            out.index("Verdict: FAIL"), out
        assert "Proof strength:" in out, out
        assert "Stopped watching." in out, out


def test_cli_watch_sigterm_kills_command_child_no_orphan():
    with tempfile.TemporaryDirectory() as tmp:
        command = (
            f"{sys.executable} -c \"import os, time; "
            "open('child.pid', 'w').write(str(os.getpid())); "
            "time.sleep(30)\"")
        claim_path = _write(os.path.join(tmp, "claim.json"),
                            json.dumps({"task": "t", "checks": [
                                {"type": "command",
                                 "command": command,
                                 "timeout": 35}]}))
        proc = _start_watch(tmp, claim_path)
        pid_path = os.path.join(tmp, "child.pid")
        try:
            for _ in range(100):
                if os.path.exists(pid_path):
                    break
                time.sleep(0.1)
            assert os.path.exists(pid_path), "command never started"
            with open(pid_path, encoding="utf-8") as fh:
                child_pid = int(fh.read())
            proc.send_signal(signal.SIGTERM)
            out, _ = proc.communicate(timeout=10)
        except BaseException:
            proc.kill()
            raise
        assert proc.returncode == 0, (proc.returncode, out)
        assert "Stopped watching." in out, out
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                os.kill(child_pid, 0)
            except OSError:
                break
            time.sleep(0.1)
        else:
            os.kill(child_pid, signal.SIGKILL)
            raise AssertionError(
                f"command child {child_pid} orphaned by SIGTERM")


def test_cli_watch_watching_line_is_log_safe():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "x.txt"), "hi")
        claim_path = _write(
            os.path.join(tmp, "cl\n::error::forged.json"),
            json.dumps({"task": "t", "checks": [
                {"type": "file", "path": "x.txt",
                 "contains": "hi"}]}))
        proc = _start_watch(tmp, claim_path)
        try:
            out = _read_until(proc, "Verdict: PASS", timeout=30)
            proc.send_signal(signal.SIGINT)
            rest, _ = proc.communicate(timeout=10)
            out += rest
        except BaseException:
            proc.kill()
            raise
        assert proc.returncode == 0, (proc.returncode, out)
        assert "\n::error::" not in out, out
        assert "\\x0a" in out, out
        assert "Verdict: PASS" in out, out


def test_cli_watch_git_commit_flips_dirty_fail_to_clean_pass():
    if not shutil.which("git"):
        return
    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)

        def git(*argv):
            subprocess.run(["git", "-C", repo, *argv], check=True,
                           capture_output=True, text=True, timeout=30)

        git("init", "-q")
        git("config", "user.email", "watch@test.invalid")
        git("config", "user.name", "watch test")
        _write(os.path.join(repo, "f.txt"), "one\n")
        git("add", "f.txt")
        git("commit", "-qm", "one")
        _write(os.path.join(repo, "f.txt"), "two\n")  # dirty tree
        claim_path = _write(os.path.join(tmp, "claim.json"),
                            json.dumps({"task": "t", "checks": [
                                {"type": "git", "path": "repo",
                                 "clean": True}]}))
        proc = _start_watch(tmp, claim_path)
        try:
            # Event-driven, not fixed sleeps: a git check can take
            # seconds under load, and committing before the first
            # verdict (or interrupting before the second) races it.
            out = _read_until(proc, "Verdict: FAIL", timeout=30)
            git("add", "f.txt")
            git("commit", "-qm", "two")
            out += _read_until(proc, "Verdict: PASS", timeout=30)
            proc.send_signal(signal.SIGINT)
            rest, _ = proc.communicate(timeout=10)
            out += rest
        except BaseException:
            proc.kill()
            raise
        assert proc.returncode == 0, (proc.returncode, out)
        assert "Verdict: FAIL" in out, out
        assert "Verdict: PASS" in out, out
        assert out.index("Verdict: FAIL") < \
            out.index("Verdict: PASS"), out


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
