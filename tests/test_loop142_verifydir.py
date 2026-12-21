"""Loop 142: verify-dir adversarial round 5.

Proven before fixing (probe runs, exit codes in brackets):
- Cross-claim evidence mutation was unguarded: claim A PASSed on
  ev.txt, claim Z's command then deleted/rewrote ev.txt, and the
  aggregate exited 0 PASS describing evidence that no longer
  existed (with --bundle only a copy-mismatch note under the PASS
  receipt). Same for an exists:false check whose file a later
  claim created [0]. run_checks' identity re-verify scoped to one
  claim; verify-dir now re-verifies every claim's judged evidence
  after all claims run and flips stale PASSes to FAIL (exit 1) in
  the aggregate reports and, via a corrective append, history.

Attacked and sound (pinned below): FIFO / device (/dev/null,
/dev/zero) / socket / directory-symlink claim files error as
non-regular without hanging; FIFO include and FIFO evidence fail
cleanly; a symlinked claim escaping the tree resolves evidence
against the link's directory; nested claims under .git/.showproof/
node_modules are ignored (non-recursive); claim.json vs
.claim.json vs a-claim.json/a-claim.yaml naming collisions all run
and bundle; two claims with the same task and different verdicts
stay distinct in junit/sarif; verify-dir on a symlinked file /
broken symlink / FIFO target is a clean exit 2; an earlier claim
producing a later claim's evidence passes (sequential production,
like command-before-file within one claim); identical-bytes
rewrite and touch by a later claim still pass (content identity).
"""
import json
import os
import socket
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

ROOT = os.path.join(os.path.dirname(__file__), "..")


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


def _claim(path, checks=None, task="t", **extra):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "task": task,
        "checks": checks or [{"type": "file", "path": "ev.txt",
                              "min_bytes": 2}],
        **extra}), encoding="utf-8")
    return path


def _cmd(code):
    return [{"type": "command",
             "command": f"{sys.executable} -c \"{code}\""}]


def _claims(tmp_path, label="claims"):
    claims = tmp_path / label
    claims.mkdir(parents=True, exist_ok=True)
    (claims / "ev.txt").write_text("hello evidence\n")
    _claim(claims / "a-claim.json", task="A")
    return claims


# ------------------------------------------- cross-claim evidence --

def test_later_claim_deleting_earlier_evidence_flips_to_fail(tmp_path):
    claims = _claims(tmp_path)
    _claim(claims / "z-claim.json",
           _cmd("import os; os.remove('ev.txt')"), task="Z")
    proc = _cli(["verify-dir", ".", "--json", "--junit", "o.xml",
                 "--sarif", "s.json"], claims)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "_identity_snapshot" not in proc.stdout
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    first = report["checks"][0]
    assert first["name"].startswith("a-claim.json:")
    assert first["status"] == "fail" and first["passed"] is False
    assert "evidence changed after it was checked" in first["detail"]
    assert first["evidence"]["identity_reverified"]["ok"] is False
    # The mutating claim keeps its own verdict.
    assert report["checks"][1]["status"] == "pass"
    suite = ET.parse(claims / "o.xml").getroot()
    assert (suite.get("tests"), suite.get("failures"),
            suite.get("errors")) == ("2", "1", "0")
    sarif = json.loads((claims / "s.json").read_text())
    results = sarif["runs"][0]["results"]
    assert len(results) == 1
    assert "a-claim.json" in results[0]["message"]["text"]


def test_later_claim_rewriting_earlier_evidence_plain_and_bundle(
        tmp_path):
    claims = _claims(tmp_path)
    _claim(claims / "z-claim.json",
           _cmd("open('ev.txt','w').write('tampered!!')"), task="Z")
    proc = _cli(["verify-dir", ".", "--bundle", "bundle"], claims)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "[FAIL] a-claim.json:" in proc.stdout
    receipt = (claims / "bundle" / "receipt.md").read_text()
    assert "FAIL" in receipt
    assert "evidence changed after it was checked" in receipt


def test_later_claim_creating_judged_absent_file_flips(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    _claim(claims / "a-claim.json",
           [{"type": "file", "path": "gone.txt", "exists": False}],
           task="A")
    _claim(claims / "z-claim.json",
           _cmd("open('gone.txt','w').write('x')"), task="Z")
    proc = _cli(["verify-dir", ".", "--json"], claims)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    first = json.loads(proc.stdout)["checks"][0]
    assert first["status"] == "fail"
    assert "evidence appeared after it was checked" in first["detail"]


def test_cross_claim_mutation_corrects_history_and_error_wins(
        tmp_path):
    claims = _claims(tmp_path)
    _claim(claims / "z-claim.json",
           _cmd("import os; os.remove('ev.txt')"), task="Z")
    proc = _cli(["verify-dir", "claims", "--history-file",
                 "hist.jsonl"], tmp_path, history=True)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    entries = [json.loads(line) for line in
               (tmp_path / "hist.jsonl").read_text().splitlines()]
    a_entries = [e for e in entries if e["task"] == "A"]
    # Original PASS append, then the corrective FAIL append: the
    # latest record for the claim is the honest verdict.
    assert [e["verdict"] for e in a_entries] == ["PASS", "FAIL"]

    # Error precedence: mutation (1) plus a broken claim (2) is 2.
    claims = _claims(tmp_path, "claims2")
    _claim(claims / "m-claim.json",
           _cmd("import os; os.remove('ev.txt')"), task="M")
    (claims / "z-claim.json").write_text("{bad")
    proc = _cli(["verify-dir", "."], claims)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "[FAIL] a-claim.json:" in proc.stdout
    assert "[ERROR] ./z-claim.json:" in proc.stdout


def test_identical_rewrite_touch_and_production_still_pass(tmp_path):
    # Content identity: a later claim replacing the evidence with
    # identical bytes (or touching it) does not flip the PASS.
    claims = _claims(tmp_path)
    _claim(claims / "z-claim.json", _cmd(
        "data=open('ev.txt').read(); "
        "open('ev.txt','w').write(data)"), task="Z")
    proc = _cli(["verify-dir", ".", "--json"], claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr

    # Sequential production is legitimate: an earlier claim's
    # command producing a later claim's evidence, like
    # command-before-file within one claim.
    claims = tmp_path / "produce"
    claims.mkdir()
    _claim(claims / "a-claim.json",
           _cmd("open('ev.txt','w').write('produced evidence')"),
           task="A")
    _claim(claims / "b-claim.json", task="B")
    proc = _cli(["verify-dir", ".", "--jobs", "4"], claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ------------------------------------------------------- discovery --

def test_nonregular_claim_files_error_without_hanging(tmp_path):
    makers = {
        "fifo": lambda p: os.mkfifo(p),
        "devnull": lambda p: os.symlink("/dev/null", p),
        "devzero": lambda p: os.symlink("/dev/zero", p),
        "dirlink": lambda p: os.symlink(tmp_path, p),
    }
    for label, make in makers.items():
        claims = _claims(tmp_path, label)
        make(claims / "b-claim.json")
        proc = _cli(["verify-dir", label], tmp_path, timeout=30)
        assert proc.returncode == 2, (label, proc.stdout, proc.stderr)
        assert "not a regular claim file" in proc.stdout, label
    claims = _claims(tmp_path, "sock")
    sock = socket.socket(socket.AF_UNIX)
    cwd = os.getcwd()
    try:
        # Relative bind: AF_UNIX paths cap ~108 bytes and tmp_path
        # under a deep TMPDIR can exceed it.
        os.chdir(claims)
        sock.bind("b-claim.json")
        os.chdir(cwd)
        proc = _cli(["verify-dir", "sock"], tmp_path, timeout=30)
    finally:
        os.chdir(cwd)
        sock.close()
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "not a regular claim file" in proc.stdout

    # FIFO include / FIFO evidence also fail cleanly, no hang.
    claims = tmp_path / "fifo-inc"
    (claims / "shared").mkdir(parents=True)
    (claims / "ev.txt").write_text("hello evidence\n")
    os.mkfifo(claims / "shared" / "base.json")
    _claim(claims / "a-claim.json", task="A",
           include=["shared/base.json"])
    proc = _cli(["verify-dir", "fifo-inc"], tmp_path, timeout=30)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    claims = tmp_path / "fifo-ev"
    claims.mkdir()
    os.mkfifo(claims / "ev.txt")
    _claim(claims / "a-claim.json",
           [{"type": "file", "path": "ev.txt", "contains": "hello"}])
    proc = _cli(["verify-dir", "fifo-ev"], tmp_path, timeout=30)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "not a regular file (fifo)" in proc.stdout


def test_symlinked_claim_evidence_resolves_at_link_dir(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("claims-dir evidence\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ev.txt").write_text("outside evidence\n")
    _claim(outside / "real-claim.json",
           [{"type": "file", "path": "ev.txt",
             "contains": "claims-dir"}], task="OUT")
    os.symlink(outside / "real-claim.json", claims / "a-claim.json")
    proc = _cli(["verify-dir", "claims", "--json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_hidden_nested_claims_ignored_and_name_collisions(tmp_path):
    claims = _claims(tmp_path)
    for sub in (".git", ".showproof", "node_modules"):
        _claim(claims / sub / "bad-claim.json",
               [{"type": "file", "path": "nope.txt"}], task=sub)
    proc = _cli(["verify-dir", "claims", "--json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["total"] == 1

    claims = tmp_path / "collide"
    claims.mkdir()
    (claims / "ev.txt").write_text("hello evidence\n")
    _claim(claims / "a-claim.json", task="json")
    (claims / "a-claim.yaml").write_text(
        "task: yaml\nchecks:\n  - type: file\n"
        "    path: ev.txt\n    min_bytes: 2\n")
    _claim(claims / "claim.json", task="plain")
    _claim(claims / ".claim.json", task="hidden")
    proc = _cli(["verify-dir", ".", "--bundle", "bundle", "--json"],
                claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["total"] == 4
    proc = _cli(["verify-dir", "."], claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_same_task_different_verdicts_stay_distinct(tmp_path):
    claims = _claims(tmp_path)
    # Rename the passing claim's task to match the failing one.
    _claim(claims / "a-claim.json", task="same")
    _claim(claims / "b-claim.json",
           [{"type": "file", "path": "ev.txt", "contains": "NOPE"}],
           task="same")
    proc = _cli(["verify-dir", ".", "--json", "--junit", "o.xml",
                 "--sarif", "s.json"], claims)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    checks = json.loads(proc.stdout)["checks"]
    assert [c["status"] for c in checks] == ["pass", "fail"]
    assert checks[0]["name"].startswith("a-claim.json:")
    assert checks[1]["name"].startswith("b-claim.json:")
    suite = ET.parse(claims / "o.xml").getroot()
    names = [tc.get("name") for tc in suite.iter("testcase")]
    assert len(names) == len(set(names)) == 2
    sarif = json.loads((claims / "s.json").read_text())
    assert len(sarif["runs"][0]["results"]) == 1


def test_verify_dir_bad_targets_clean_exit_2(tmp_path):
    (tmp_path / "f.txt").write_text("x")
    os.symlink("f.txt", tmp_path / "linkfile")
    os.symlink("nope", tmp_path / "broken")
    os.mkfifo(tmp_path / "fifo")
    for target in ("linkfile", "broken", "fifo", "missing"):
        proc = _cli(["verify-dir", target], tmp_path, timeout=30)
        assert proc.returncode == 2, (target, proc.stdout,
                                      proc.stderr)
        assert "Traceback" not in proc.stderr, target
    proc = _cli(["verify-dir", "linkfile"], tmp_path)
    assert "is a file, not a directory" in proc.stderr
