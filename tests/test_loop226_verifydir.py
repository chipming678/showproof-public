"""Loop 226: verify-dir / watch round 7 (adversarial QA).

Defects proven by probe before fixing:
- The empty-dir nested hint counted claim-shaped files under
  .venv/venv/.hg/.svn/.tox/.pytest_cache/.mypy_cache/
  .showproof-evidence/junks and told the user to run verify-dir
  there; a claim in a symlinked subdirectory or six levels deep
  got no hint at all; a 21k-file top level exhausted the walk
  budget before the subdirectory was seen and the hint silently
  implied "nothing nested"; a lone claim.schema.json got no
  explanation. The hint scan is now lazy/bounded with a
  truncation note, prunes tool internals + junks, lists a
  symlinked subdir one level deep, and names the schema exclusion.
- A shared included suite rewritten mid-run errored only its
  first owner: the other claim's PASS stayed its latest history
  record for a spec that no longer stood as judged. Every owner
  now gets its own error + corrective history record.
- A hardlink alias of a verified claim appearing/disappearing
  mid-run was reported as an unverified/deleted claim and sank
  the aggregate to 0, though discovery itself verifies aliases
  once. Alias churn is a note now; genuinely new/vanished claims
  still error.
- Dangling-symlink and symlink-loop claim files were reported
  "(missing)"; they now name the actual breakage, like `check`.
- Watch snapshots carried inode without device (inode numbers
  repeat across filesystems) and no owner (a chown of a fresh
  file is ctime-settled away yet can flip readability).

Pinned sound: JSON purity with alias+error+command output,
per-claim weakest aggregate, duplicate-content distinct claims
run twice, interval strictness, watch --min-strength flip on
claim edit with history appended on verdict change only,
SIGTERM/SIGINT clean exit 0, same-size mtime-restored edit
detection, claim replaced by dangling symlink mid-run errors.
"""
import json
import os
import re
import signal
import subprocess
import sys
import time

ROOT = os.path.join(os.path.dirname(__file__), "..")
CONTENT = [{"type": "file", "name": "content", "path": "ev.txt",
            "contains": "hello world real output", "min_bytes": 10}]


def _cli(args, cwd, history=False, timeout=90):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    if history:
        env.pop("SHOWPROOF_NO_HISTORY", None)
    else:
        env["SHOWPROOF_NO_HISTORY"] = "1"
    return subprocess.run([sys.executable, "-m", "showproof"] + args,
                          capture_output=True, text=True, cwd=cwd,
                          env=env, timeout=timeout)


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _claim(directory, name, checks=None, task="t", **kw):
    return _write(directory / name, json.dumps(
        {"task": task, "checks": checks or CONTENT, **kw}))


def _evidence(directory):
    return _write(directory / "ev.txt",
                  "hello world real output\n")


# ------------------------------------------------------- nested hint --

def test_nested_hint_prunes_tool_internals_and_junks(tmp_path):
    for sub in (".venv/lib", "venv", ".hg", ".svn", ".tox",
                ".pytest_cache", ".mypy_cache",
                ".showproof-evidence", "junks/scrap"):
        d = tmp_path / ("empty-" + re.sub(r"[^a-z]+", "-", sub))
        _write(d / sub / "a-claim.json", "{}")
        proc = _cli(["verify-dir", str(d)], tmp_path)
        assert proc.returncode == 2, (sub, proc.stdout, proc.stderr)
        assert "found" not in proc.stderr, (sub, proc.stderr)
    # A plain subdirectory is still hinted (build/ is the user's).
    d = tmp_path / "empty-build"
    _write(d / "build" / "a-claim.json", "{}")
    proc = _cli(["verify-dir", str(d)], tmp_path)
    assert proc.returncode == 2
    assert "found 1 claim-shaped" in proc.stderr, proc.stderr


def test_nested_hint_symlinked_subdir_and_loop(tmp_path):
    real = tmp_path / "real"
    _write(real / "a-claim.json", "{}")
    _write(real / "inner" / "b-claim.json", "{}")
    d = tmp_path / "empty"
    d.mkdir()
    os.symlink(real, d / "sub")
    os.symlink(d, d / "loop")  # symlink loop back to the top
    proc = _cli(["verify-dir", str(d)], tmp_path)
    assert proc.returncode == 2
    # Direct entries of the symlinked subdir count (1); the claim
    # one level deeper inside it is not recursed into, and the
    # loop neither hangs nor counts.
    assert "found at least 1 claim-shaped" in proc.stderr, \
        proc.stderr


def test_nested_hint_schema_only_and_deep(tmp_path):
    d = tmp_path / "schema"
    _write(d / "claim.schema.json", "{}")
    proc = _cli(["verify-dir", str(d)], tmp_path)
    assert proc.returncode == 2
    assert "claim.schema.json is a schema, not a claim" \
        in proc.stderr, proc.stderr
    deep = tmp_path / "deep"
    _write(deep / "a/b/c/d/e/f" / "a-claim.json", "{}")
    proc = _cli(["verify-dir", str(deep)], tmp_path)
    assert proc.returncode == 2
    assert "found 1 claim-shaped" in proc.stderr, proc.stderr


def test_nested_scan_truncation_is_honest_and_bounded(monkeypatch):
    from showproof import cli

    class Entry:
        def __init__(self, name, is_dir=False):
            self.name = name
            self.path = "/x/" + name
            self._is_dir = is_dir

        def is_dir(self, follow_symlinks=True):
            return self._is_dir

        def is_symlink(self):
            return False

    class Scan:
        def __init__(self, entries):
            self._entries = entries

        def __enter__(self):
            return self

        def __iter__(self):
            return iter(self._entries)

        def __exit__(self, *exc):
            return False

    # 25000 top-level files: the scan must stop at its budget
    # (not materialise/walk everything) and say it truncated.
    many = [Entry(f"f{i}.txt") for i in range(25000)]
    monkeypatch.setattr(os, "scandir", lambda root: Scan(many))
    count, truncated = cli._nested_claim_count("/x")
    assert count == 0 and truncated is True


def test_empty_dir_no_hint_stdout_empty(tmp_path):
    d = tmp_path / "empty"
    d.mkdir()
    proc = _cli(["verify-dir", str(d), "--json"], tmp_path)
    assert proc.returncode == 2
    assert proc.stdout == ""
    assert "no *claim*" in proc.stderr


# ------------------------------------------------- spec change owners --

def _shared_include_dir(tmp_path, changer):
    d = tmp_path / "claims"
    _evidence(d)
    _write(d / "suite.json", json.dumps({"checks": [
        {"type": "file", "path": "ev.txt", "contains": "hello"}]}))
    rewrite = ("open('suite.json','w').write("
               "'{\\\"checks\\\":[{\\\"type\\\":\\\"file\\\","
               "\\\"path\\\":\\\"ev.txt\\\","
               "\\\"contains\\\":\\\"hello\\\"}]}')")
    for name in ("a-claim.json", "b-claim.json"):
        checks = [{"type": "file", "path": "ev.txt",
                   "contains": "world"}]
        if name == changer:
            checks = [{"type": "command",
                       "command": [sys.executable, "-c", rewrite],
                       "cwd": "."}]
        _write(d / name, json.dumps(
            {"task": name, "include": "suite.json",
             "checks": checks}))
    return d


def _history_verdicts(path):
    return [(json.loads(line)["task"],
             json.loads(line)["verdict"])
            for line in path.read_text().splitlines() if line]


def test_shared_include_change_errors_every_owner(tmp_path):
    # b's command rewrites the suite after both claims judged it.
    d = _shared_include_dir(tmp_path, changer="b-claim.json")
    hist = tmp_path / "hist.jsonl"
    proc = _cli(["verify-dir", str(d), "--json",
                 "--history-file", str(hist)], tmp_path,
                history=True)
    assert proc.returncode == 2, proc.stderr
    agg = json.loads(proc.stdout)
    assert agg["proof_strength"]["score"] == 0, agg
    assert agg["proof_strength"]["aggregate"]["errored_claims"] == 2
    assert "a-claim.json: claim spec changed" in proc.stderr
    assert "b-claim.json: claim spec changed" in proc.stderr
    verdicts = _history_verdicts(hist)
    # Each owner's latest record is the corrective FAIL, not PASS.
    latest = {}
    for task, verdict in verdicts:
        latest[task] = verdict
    assert latest["a-claim.json"] == "FAIL", verdicts
    assert latest["b-claim.json"] == "FAIL", verdicts


def test_shared_include_change_before_second_turn(tmp_path):
    # a's command rewrites the suite; b errors at its turn, and a
    # (already PASS-recorded) still gets its end-of-run error.
    d = _shared_include_dir(tmp_path, changer="a-claim.json")
    hist = tmp_path / "hist.jsonl"
    proc = _cli(["verify-dir", str(d), "--json",
                 "--history-file", str(hist)], tmp_path,
                history=True)
    assert proc.returncode == 2, proc.stderr
    agg = json.loads(proc.stdout)
    assert agg["proof_strength"]["score"] == 0, agg
    latest = {}
    for task, verdict in _history_verdicts(hist):
        latest[task] = verdict
    assert latest["a-claim.json"] == "FAIL", latest
    assert latest["b-claim.json"] == "FAIL", latest


def test_claim_replaced_by_dangling_symlink_mid_run(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    code = ("import os; os.unlink('b-claim.json'); "
            "os.symlink('gone.json', 'b-claim.json')")
    _claim(d, "a-claim.json", checks=[
        {"type": "command",
         "command": [sys.executable, "-c", code], "cwd": "."}])
    _claim(d, "b-claim.json")
    proc = _cli(["verify-dir", str(d), "--json"], tmp_path)
    assert proc.returncode == 2, proc.stderr
    agg = json.loads(proc.stdout)
    assert agg["proof_strength"]["score"] == 0, agg
    assert "b-claim.json" in proc.stderr


# ------------------------------------------------------------ aliases --

def _alias_dir(tmp_path, mode):
    d = tmp_path / mode
    _evidence(d)
    code = ("import os; os.link('a-claim.json', 'b-claim.json')"
            if mode == "appear" else
            "import os; os.unlink('b-claim.json')")
    _claim(d, "a-claim.json", checks=[
        {"type": "command",
         "command": [sys.executable, "-c", code], "cwd": "."},
        *CONTENT])
    if mode == "disappear":
        os.link(d / "a-claim.json", d / "b-claim.json")
    return d


def test_alias_appearing_mid_run_is_note_not_error(tmp_path):
    d = _alias_dir(tmp_path, "appear")
    proc = _cli(["verify-dir", str(d), "--json",
                 "--min-strength", "1"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    agg = json.loads(proc.stdout)  # stdout stays pure JSON
    assert agg["verdict"] == "PASS", agg
    assert agg["proof_strength"]["aggregate"]["claims"] == 1
    assert "already verified once" in proc.stderr


def test_alias_disappearing_mid_run_is_note_not_error(tmp_path):
    d = _alias_dir(tmp_path, "disappear")
    proc = _cli(["verify-dir", str(d), "--json"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    agg = json.loads(proc.stdout)
    assert agg["verdict"] == "PASS", agg
    assert "disappeared during the run" in proc.stderr


def test_genuine_new_claim_mid_run_still_errors(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    code = ("open('b-claim.json','w').write("
            "'{\\\"task\\\":\\\"b\\\",\\\"checks\\\":"
            "[{\\\"type\\\":\\\"file\\\",\\\"path\\\":\\\"ev.txt\\\"}]}')")
    _claim(d, "a-claim.json", checks=[
        {"type": "command",
         "command": [sys.executable, "-c", code], "cwd": "."},
        *CONTENT])
    proc = _cli(["verify-dir", str(d), "--json"], tmp_path)
    assert proc.returncode == 2, proc.stderr
    agg = json.loads(proc.stdout)
    assert agg["proof_strength"]["score"] == 0, agg
    assert agg["proof_strength"]["aggregate"]["claims"] == 2


def test_duplicate_content_distinct_claims_run_twice(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    counter = ("open('count.txt','a').write('x\\n')")
    checks = [{"type": "command",
               "command": [sys.executable, "-c", counter],
               "cwd": "."}, *CONTENT]
    _claim(d, "a-claim.json", checks=checks)
    _claim(d, "b-claim.json", checks=checks)
    proc = _cli(["verify-dir", str(d), "--json"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    agg = json.loads(proc.stdout)
    assert agg["proof_strength"]["aggregate"]["claims"] == 2
    assert (d / "count.txt").read_text() == "x\nx\n"


# ------------------------------------------- dangling / loop / purity --

def test_dangling_and_loop_claims_named_precisely(tmp_path):
    for mode in ("dangling", "loop"):
        d = tmp_path / mode
        d.mkdir()
        target = "gone.json" if mode == "dangling" \
            else str(d / "a-claim.json")
        os.symlink(target, d / "a-claim.json")
        proc = _cli(["verify-dir", str(d), "--json"], tmp_path)
        assert proc.returncode == 2, (mode, proc.stderr)
        agg = json.loads(proc.stdout)
        assert agg["verdict"] == "FAIL", agg
        kind = "dangling-symlink" if mode == "dangling" \
            else "symlink-loop"
        assert kind in proc.stderr, (mode, proc.stderr)
        assert "(missing)" not in proc.stderr


def test_verify_dir_json_purity_alias_error_command(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json", checks=[
        {"type": "command",
         "command": [sys.executable, "-c", "print('CMDOUT')"]},
        *CONTENT])
    os.link(d / "a-claim.json", d / "b-claim.json")
    _write(d / "c-claim.json", "{broken")
    proc = _cli(["verify-dir", str(d), "--json"], tmp_path)
    assert proc.returncode == 2
    agg = json.loads(proc.stdout)  # notes/errors stayed on stderr
    assert "note:" not in proc.stdout
    assert "[ERROR]" not in proc.stdout
    assert "note:" in proc.stderr and "[ERROR]" in proc.stderr
    aggregate = agg["proof_strength"]["aggregate"]
    assert aggregate["claims"] == 2, aggregate
    assert aggregate["errored_claims"] == 1, aggregate
    assert agg["proof_strength"]["score"] == 0


def test_aggregate_weakest_per_claim_scores(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json", checks=[
        {"type": "file", "path": "ev.txt"}])
    _claim(d, "b-claim.json", checks=CONTENT + [
        {"type": "command", "name": "recount",
         "command": [sys.executable, "-c",
                     "print(open('ev.txt').read().strip())"],
         "stdout_contains": "hello world real output"}],
        max_age_seconds=3600)
    proc = _cli(["verify-dir", str(d), "--json"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    agg = json.loads(proc.stdout)
    aggregate = agg["proof_strength"]["aggregate"]
    assert aggregate["weakest_claim"] == "a-claim.json", aggregate
    assert agg["proof_strength"]["score"] == \
        aggregate["per_claim_scores"]["a-claim.json"]
    assert aggregate["per_claim_scores"]["b-claim.json"] > \
        aggregate["per_claim_scores"]["a-claim.json"]


# ---------------------------------------------------------------- watch --

def test_watch_snapshot_device_and_owner_register(monkeypatch):
    from types import SimpleNamespace

    from showproof import watch as watch_mod

    def fake_stat(dev=1, uid=1000, gid=1000):
        return SimpleNamespace(
            st_mtime_ns=10**18, st_size=5, st_dev=dev, st_ino=7,
            st_mode=0o100644, st_uid=uid, st_gid=gid,
            st_ctime_ns=10**18)

    state = {"dev": 1, "uid": 1000, "gid": 1000}
    monkeypatch.setattr(
        os, "stat", lambda p: fake_stat(**state))
    monkeypatch.setattr(
        os, "lstat", lambda p: fake_stat(**state))
    before = watch_mod.snapshot(["/x/ev.txt"])
    state["dev"] = 2  # same inode number, different filesystem
    assert watch_mod.changed_paths(
        before, watch_mod.snapshot(["/x/ev.txt"])) == ["/x/ev.txt"]
    state.update(dev=1, uid=0)  # chown, ctime settled
    assert watch_mod.changed_paths(
        before, watch_mod.snapshot(["/x/ev.txt"])) == ["/x/ev.txt"]
    state.update(uid=1000)
    assert watch_mod.changed_paths(
        before, watch_mod.snapshot(["/x/ev.txt"])) == []


def test_watch_same_size_mtime_restored_edit_registers(tmp_path):
    from showproof.watch import changed_paths, snapshot

    ev = _write(tmp_path / "ev.txt", "hello")
    old = time.time() - 86400
    os.utime(ev, (old, old))
    before = snapshot([str(ev)])
    ev.write_text("world")  # same size
    os.utime(ev, (old, old))  # mtime restored; ctime is now
    assert changed_paths(before, snapshot([str(ev)])) == [str(ev)]


def test_watch_interval_strictness():
    import argparse

    from showproof.cli import _positive_finite_float

    for good in ("2", "0.5", ".5", "1e1", "5.", "0.05"):
        assert _positive_finite_float(good) > 0
    for bad in ("", "0", "-1", "+2", " 2", "2 ", "1_0", "nan",
                "inf", "1e999", "5e", "e5", "２", "2\n"):
        try:
            _positive_finite_float(bad)
        except argparse.ArgumentTypeError:
            continue
        raise AssertionError(f"interval {bad!r} accepted")


def _wait_for(predicate, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def test_watch_min_strength_flip_and_history_on_change_only(tmp_path):
    _evidence(tmp_path)
    strong = {"task": "t", "max_age_seconds": 3600, "checks": [
        *CONTENT,
        {"type": "command",
         "command": [sys.executable, "-c", "print(1)"]}]}
    weak = {"task": "t", "checks": [
        {"type": "file", "path": "ev.txt"}]}
    claim_path = _write(tmp_path / "claim.json", json.dumps(strong))
    hist = tmp_path / "hist.jsonl"
    out_path = tmp_path / "watch.out"
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    env.pop("SHOWPROOF_NO_HISTORY", None)
    with open(out_path, "w") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "showproof", "watch",
             str(claim_path), "--interval", "0.05",
             "--min-strength", "15",
             "--history-file", str(hist)],
            stdout=out, stderr=subprocess.STDOUT, cwd=tmp_path,
            env=env)
        try:
            assert _wait_for(lambda: hist.exists()
                             and len(hist.read_text()
                                     .splitlines()) == 1)
            assert "Verdict: PASS" in out_path.read_text()
            # Claim edit weakens proof below the gate: verdict
            # flips to FAIL and history appends exactly once.
            claim_path.write_text(json.dumps(weak))
            assert _wait_for(
                lambda: len(hist.read_text().splitlines()) == 2)
            assert _wait_for(
                lambda: "Verdict: FAIL" in out_path.read_text())
            # Evidence rewritten with identical content re-runs
            # but the verdict does not change: no history append.
            ev = tmp_path / "ev.txt"
            ev.write_text("hello world real output\n")
            future = time.time() + 5
            os.utime(ev, (future, future))
            time.sleep(1.5)
            assert len(hist.read_text().splitlines()) == 2
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=10)
    assert proc.returncode == 0
    assert "Stopped watching." in out_path.read_text()


def test_watch_sigint_clean_exit(tmp_path):
    _evidence(tmp_path)
    claim_path = _claim(tmp_path, "claim.json")
    out_path = tmp_path / "watch.out"
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    env["SHOWPROOF_NO_HISTORY"] = "1"
    with open(out_path, "w") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "showproof", "watch",
             str(claim_path), "--interval", "0.05"],
            stdout=out, stderr=subprocess.STDOUT, cwd=tmp_path,
            env=env)
        try:
            # Banner prints before the first check runs; signal
            # only once the first verdict is out and the watcher
            # is in its poll loop (signalling mid-first-check
            # raced cleanup on CI py3.10).
            assert _wait_for(
                lambda: "Verdict:" in out_path.read_text())
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
    # Output in the assert: a bare -SIGINT here (CI flake) is
    # undiagnosable without knowing whether the banner/verdict/
    # "Stopped watching." had printed before the signal landed.
    assert proc.returncode == 0, out_path.read_text()
    assert "Stopped watching." in out_path.read_text()


# --------------------------------------------------------------- anchors --

def test_honest_anchors_exact():
    from showproof.claim import load_claim
    from showproof.strength import proof_strength
    from showproof.templates import TEMPLATE_NAMES, get_template

    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 74, junk
    exact = {"code": 89, "video": 100, "web": 98, "api": 91,
             "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
