"""Loop 266: verify-dir / watch round 8 (adversarial QA).

Defects proven by probe before fixing:
- A claim renamed mid-run (a later claim's command renaming an
  already-verified claim, same inode or byte-identical copy)
  drew BOTH "appeared and was not verified" and "deleted"
  errors, exited 2, sank the aggregate to 0 and counted 3
  claims for a 2-claim directory, though the verified spec
  stands in the directory exactly as judged -- the alias-churn
  falsehood of round 7 with both halves at once. Renames are
  paired now: verified + unchanged spec is a note; renamed
  before its turn keeps one error and is not counted twice
  under the new name. Rename-plus-edit still errors.
- A real claim renamed `prod-claim.schema.json` was silently
  excluded by the schema name shape beside a PASS aggregate.
  A schema-shaped file whose content is a claim (task +
  checks/include) now draws a stderr note; a genuine schema
  stays silent.
- Watch did not poll the files that decide git clean
  (.git/config, info/exclude, info/attributes, root
  .gitignore/.gitattributes): an in-place edit moved neither
  the repo dir mtime nor HEAD/index, so a clean PASS stayed
  on screen after the rules moved.

Pinned sound: case/hidden discovery (trailing-space and
fullwidth-dot names are not claims), nested claims ignored
(documented non-recursive), broken+FAIL+gate precedence
(exit 2, aggregate 0, every emitter), secret-shaped claim
filename/task masking on every surface, claim-shaped
directory/FIFO/socket exit 2 without hanging, symlinked
claims directory, watch A-B-A revert during a run re-runs,
debounce change-then-revert prints no duplicate verdict.
"""
import json
import os
import socket
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import load_claim  # noqa: E402
from showproof.watch import snapshot, watch, watched_paths  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
CONTENT = [{"type": "file", "name": "c", "path": "ev.txt",
            "contains": "hello world real", "min_bytes": 5}]


def _cli(args, cwd, timeout=90):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    env["SHOWPROOF_NO_HISTORY"] = "1"
    return subprocess.run([sys.executable, "-m", "showproof"] + args,
                          capture_output=True, text=True, cwd=cwd,
                          env=env, timeout=timeout)


def _claim(directory, name, checks=None, task="t"):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(
        {"task": task, "checks": checks or CONTENT}))
    return path


def _evidence(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "ev.txt").write_text("hello world real\n")


def _command(script):
    return {"type": "command",
            "command": [sys.executable, "-c", script]}


# ------------------------------------------------------------- renames --

def test_verified_claim_renamed_mid_run_is_note_not_double_error(
        tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json", task="a")
    _claim(d, "b-claim.json",
           [_command("import os;os.rename('a-claim.json',"
                     "'z-claim.json')")] + CONTENT, task="b")
    proc = _cli(["verify-dir", ".", "--json", "--min-strength", "1"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "PASS"
    assert report["passed"] == report["total"] == 3
    aggregate = report["proof_strength"]["aggregate"]
    assert aggregate["claims"] == 2
    assert aggregate["errored_claims"] == 0
    assert report["proof_strength"]["score"] > 0
    assert "renamed to z-claim.json" in proc.stderr
    assert "already verified once" in proc.stderr


def test_verified_claim_copied_and_deleted_mid_run_is_note(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json", task="a")
    _claim(d, "b-claim.json",
           [_command("import shutil,os;"
                     "shutil.copyfile('a-claim.json','z-claim.json');"
                     "os.unlink('a-claim.json')")] + CONTENT, task="b")
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "PASS"
    assert report["proof_strength"]["aggregate"]["claims"] == 2


def test_claim_renamed_before_its_turn_errors_once_not_counted_twice(
        tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json",
           [_command("import os;os.rename('b-claim.json',"
                     "'z-claim.json')")] + CONTENT, task="a")
    _claim(d, "b-claim.json", task="b")
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    # a's two checks + ONE error for b, not changed+appeared+deleted.
    assert report["total"] == 3
    aggregate = report["proof_strength"]["aggregate"]
    assert aggregate["claims"] == 2
    assert aggregate["errored_claims"] == 1
    assert "renamed to z-claim.json" in proc.stderr


def test_verified_claim_renamed_and_edited_mid_run_still_errors(
        tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json", task="a")
    script = ("import json,os;os.rename('a-claim.json','z-claim.json');"
              "data=json.load(open('z-claim.json'));data['task']='weak';"
              "data['checks']=[{'type':'file','path':'ev.txt'}];"
              "json.dump(data,open('z-claim.json','w'))")
    _claim(d, "b-claim.json", [_command(script)] + CONTENT, task="b")
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "appeared after discovery" in proc.stderr


# ---------------------------------------------------- schema-shaped --

def test_claim_under_schema_name_is_named_not_silent(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json", task="a")
    _claim(d, "prod-claim.schema.json",
           [{"type": "file", "path": "missing.txt"}], task="hidden")
    (d / "claim.schema.json").write_text(
        '{"$schema": "x", "type": "object", "properties": {}}')
    (d / "suite-claim.schema.yaml").write_text(
        "task: yaml claim\nchecks:\n  - type: file\n"
        "    path: missing.txt\n")
    _claim(d, "sk-" + "live1234567890abcdef-claim.schema.json",
           [{"type": "file", "path": "missing.txt"}], task="secret")
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["verdict"] == "PASS"
    assert "sk-live" not in proc.stdout + proc.stderr
    assert "prod-claim.schema.json looks like a claim" in proc.stderr
    assert "suite-claim.schema.yaml looks like a claim" in proc.stderr
    assert "note: claim.schema.json looks" not in proc.stderr


# ---------------------------------------------------------- watch git --

def test_watch_polls_git_clean_deciding_files(tmp_path):
    d = tmp_path / "repo"
    (d / ".git" / "info").mkdir(parents=True)
    (d / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    for rel in (".gitignore", ".gitattributes", ".git/config",
                ".git/info/exclude", ".git/info/attributes"):
        (d / rel).write_text("x\n")
    _claim(d, "claim.json", [{"type": "git", "path": ".",
                              "clean": True}])
    paths = watched_paths(str(d / "claim.json"),
                          load_claim(str(d / "claim.json")))
    for rel in (".gitignore", ".gitattributes", ".git/config",
                ".git/info/exclude", ".git/info/attributes",
                ".git/HEAD", ".git/index"):
        assert str(d / rel) in paths, (rel, paths)
    snap = snapshot(paths)
    (d / ".gitignore").write_text("ignored.txt\n")  # in-place edit
    assert snapshot(paths) != snap
    snap = snapshot(paths)
    (d / ".git" / "info" / "exclude").write_text("other.txt\n")
    assert snapshot(paths) != snap


def test_watch_worktree_common_info_rules(tmp_path):
    d = tmp_path / "wt"
    common = tmp_path / "common"
    gitdir = common / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    d.mkdir()
    (gitdir / "HEAD").write_text("ref: refs/heads/main\n")
    (gitdir / "commondir").write_text("../..\n")
    (d / ".git").write_text(f"gitdir: {gitdir}\n")
    _claim(d, "claim.json", [{"type": "git", "path": ".",
                              "clean": True}])
    paths = watched_paths(str(d / "claim.json"),
                          load_claim(str(d / "claim.json")))
    assert str(common / "info" / "exclude") in paths, paths
    assert str(common / "info" / "attributes") in paths, paths
    assert str(d / ".gitignore") in paths, paths


# --------------------------------------------------------- pinned sound --

def test_discovery_case_hidden_and_lookalike_names(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    for name in ("CLAIM.JSON", "Claim.YaML", ".hidden-claim.json",
                 "claim.json ", "claim．json",
                 "x-claim.schema.JSON"):
        _claim(d, name, task=name)
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["total"] == 3
    assert set(report["proof_strength"]["aggregate"]
               ["per_claim_scores"]) == {
                   "CLAIM.JSON", "Claim.YaML", ".hidden-claim.json"}


def test_broken_plus_fail_plus_gate_precedence_every_emitter(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    (d / "a-claim.json").write_text("{broken")
    _claim(d, "b-claim.json", [{"type": "file", "path": "missing.txt"}],
           task="b")
    _claim(d, "c-claim.json", task="c")
    for flags in (["--json"], ["--markdown"], [],
                  ["--json", "--min-strength", "50"],
                  ["--junit", "r.xml"], ["--sarif", "r.sarif"]):
        proc = _cli(["verify-dir", "."] + flags, d)
        assert proc.returncode == 2, (flags, proc.stdout, proc.stderr)
    proc = _cli(["verify-dir", ".", "--json", "--min-strength", "50"], d)
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    assert report["proof_strength"]["score"] == 0
    assert report["strength_gate"]["passed"] is False
    assert (report["passed"], report["total"]) == (1, 3)


def test_secret_shaped_claim_name_and_task_masked_everywhere(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "sk-" + "live1234567890abcdef-claim.json", task="t AKIA" + "IOSFODNN7EXAMPLE")
    _claim(d, "b-claim.json", [{"type": "file", "path": "missing.txt"}],
           task="b")
    for flags in (["--json"], ["--markdown"], [],
                  ["--junit", "r.xml"], ["--sarif", "r.sarif"]):
        proc = _cli(["verify-dir", "."] + flags, d)
        body = proc.stdout + proc.stderr
        for flag, fname in (("--junit", "r.xml"),
                            ("--sarif", "r.sarif")):
            if flag in flags:
                body += (d / fname).read_text()
        assert proc.returncode == 1, (flags, body)
        assert "sk-live" not in body, flags
        assert "AKIA" not in body, flags


def test_claim_shaped_nonregular_entries_error_without_hanging(
        tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json", task="a")
    (d / "dir-claim.json").mkdir()
    os.mkfifo(d / "fifo-claim.json")
    sock = socket.socket(socket.AF_UNIX)
    cwd = os.getcwd()
    os.chdir(d)  # AF_UNIX paths cap ~108 chars; tmp paths exceed it
    try:
        sock.bind("sock-claim.json")
    finally:
        os.chdir(cwd)
    try:
        proc = _cli(["verify-dir", ".", "--json"], d, timeout=30)
    finally:
        sock.close()
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert proc.stderr.count("not a regular claim file") == 3


def test_symlinked_claims_directory_and_nested_ignored(tmp_path):
    real = tmp_path / "real"
    _evidence(real)
    _claim(real, "a-claim.json", task="a")
    _claim(real / "sub", "nested-claim.json",
           [{"type": "file", "path": "missing.txt"}], task="nested")
    os.symlink(real, tmp_path / "linkdir")
    proc = _cli(["verify-dir", "linkdir", "--json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["total"] == 1


def test_watch_revert_during_run_still_reruns(tmp_path):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text("{}")
    evidence = tmp_path / "ev.txt"
    evidence.write_text("hello world real\n")
    # Old mtime: a fresh file's ctime is still settling and is
    # recorded as mtime (documented trade), which would hide
    # the revert; an old mtime makes the ctime move visible.
    past = 1_000_000_000
    os.utime(evidence, (past, past))
    old = evidence.stat()
    printed, runs = [], [0]

    def run_once(path):
        runs[0] += 1
        before = snapshot([str(claim_path), str(evidence)])
        if runs[0] == 1:
            # A -> B -> A during the run, mtime restored: ctime
            # still moves, so the during-run change is seen and
            # the final state is re-verified instead of leaving
            # the mid-run verdict on screen.
            evidence.write_text("junk junk junk!!\n")
            evidence.write_text("hello world real\n")
            os.utime(evidence, ns=(old.st_atime_ns, old.st_mtime_ns))
            result = {"type": "file", "name": "ev", "status": "fail"}
            return {"task": "t"}, [result], \
                [str(claim_path), str(evidence)], "FAIL", before, []
        result = {"type": "file", "name": "ev", "status": "pass"}
        return {"task": "t"}, [result], \
            [str(claim_path), str(evidence)], "PASS", before, []

    watch(str(claim_path), interval=0.05, run_once=run_once,
          sleep=lambda s: None,
          emit=lambda text, c, r: printed.append(text), max_runs=2)
    assert runs[0] == 2
    assert printed == ["FAIL", "PASS"]


def test_watch_debounce_change_then_revert_no_duplicate_print(
        tmp_path):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text("{}")
    evidence = tmp_path / "ev.txt"
    evidence.write_text("hello\n")
    printed, runs, sleeps = [], [0], [0]

    def run_once(path):
        runs[0] += 1
        result = {"type": "file", "name": "ev", "status": "pass"}
        return {"task": "t"}, [result], \
            [str(claim_path), str(evidence)], "PASS"

    def sleep(seconds):
        sleeps[0] += 1
        if sleeps[0] == 1:
            evidence.write_text("changed!\n")  # poll sees a change
        elif sleeps[0] == 2:
            evidence.write_text("hello\n")  # reverts while settling

    watch(str(claim_path), interval=0.05, run_once=run_once,
          sleep=sleep, emit=lambda text, c, r: printed.append(text),
          max_runs=2)
    assert runs[0] == 2  # one extra run, verdict unchanged
    assert printed == ["PASS"]


def test_verify_dir_jobs_parallel_claims_stay_ordered(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    for i in range(6):
        _claim(d, f"c{i}-claim.json",
               [_command("pass")] + CONTENT, task=f"t{i}")
    proc = _cli(["verify-dir", ".", "--json", "--jobs", "4"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    names = [c["name"].split(":")[0] for c in report["checks"]]
    assert names == sorted(names)
    assert report["passed"] == report["total"] == 12
