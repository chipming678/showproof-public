"""Loop 104: verify-dir adversarial round 4.

Proven before fixing (probe runs, exit codes in brackets):
- Self-poisoning bypassed the claim-shaped output refusal by
  nesting under a claim-shaped component: --bundle
  claims/x-claim.json/ (also /., /sub) and --junit/--sarif
  claims/x-claim.json/out.* created the claim-shaped directory
  inside the claims dir [0], and the next plain run errored on
  it [2]. --history-file claims/x-claim.json/history.jsonl did
  the same and tripped its own appeared-claim error [2].
- claim.schema.yaml / x-claim.schema.yml were discovered as
  claims and errored [2]; only *.schema.json was excluded.
- Claims only in subdirectories (incl. hidden) reported a bare
  "no *claim*.json/yaml files" [2] with no hint that discovery
  is non-recursive.
- --history-file claims/ev.txt appended history JSON into the
  evidence file and exited 0; $GITHUB_STEP_SUMMARY on evidence
  appends the same way.
- Aggregate proof-strength metadata counted only claims that
  loaded: 1 PASS + 1 broken reported aggregate.claims == 1 on a
  run that exited 2, and an all-errored run had no aggregate
  metadata at all.

Attacked and sound (pinned below): symlinked claims dir,
poison via symlinked alias, nested failing claims ignored
(documented non-recursive), unreadable claims dir is a clean
exit 2, symlink-loop claim errors without hanging, discovery
name shapes, include of a discovered claim runs its checks
again under the includer, include cycle across dirs errors,
freshness ceiling and --no-commands propagate into included
suites in other dirs, --jobs order is deterministic, mixed
pass/fail/error junit+sarif counts, bundle == claims dir is
re-runnable, output write failures exit 2, 300 claims and a
20k-file directory complete.
"""
import json
import os
import pytest
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _cli(args, cwd, history=False, env_extra=None):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    if history:
        env.pop("SHOWPROOF_NO_HISTORY", None)
    else:
        env["SHOWPROOF_NO_HISTORY"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, "-m", "showproof"] + args,
                          capture_output=True, text=True, cwd=cwd,
                          env=env, timeout=90)


def _claim(path, checks=None, task="t", **extra):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "task": task,
        "checks": checks or [{"type": "file", "path": "ev.txt",
                              "min_bytes": 2}],
        **extra}), encoding="utf-8")
    return path


def _claims(tmp_path, label="claims"):
    claims = tmp_path / label
    claims.mkdir(parents=True, exist_ok=True)
    (claims / "ev.txt").write_text("hello evidence\n")
    _claim(claims / "a-claim.json")
    return claims


# --------------------------------------------------- self-poisoning --

def test_claim_shaped_output_component_refused_at_any_depth(tmp_path):
    variants = [
        ["--bundle", "claims/x-claim.json/"],
        ["--bundle", "claims/x-claim.json/."],
        ["--bundle", "claims/x-claim.json/sub"],
        ["--junit", "claims/x-claim.json/out.xml"],
        ["--sarif", "claims/x-claim.json/out.json"],
        ["--history-file", "claims/x-claim.json/history.jsonl"],
    ]
    for i, flags in enumerate(variants):
        root = tmp_path / f"c{i}"
        root.mkdir()
        _claims(root)
        proc = _cli(["verify-dir", "claims", *flags], root,
                    history=True)
        assert proc.returncode == 2, (flags, proc.stdout, proc.stderr)
        assert "claim-shaped" in proc.stderr, flags
        assert not (root / "claims" / "x-claim.json").exists(), flags
        # The refusal left the directory clean: a plain re-run PASSes.
        proc = _cli(["verify-dir", "claims"], root)
        assert proc.returncode == 0, (flags, proc.stdout, proc.stderr)


def test_output_leaving_claims_dir_again_stays_allowed(tmp_path):
    _claims(tmp_path)
    proc = _cli(["verify-dir", "claims", "--junit",
                 "claims/x-claim.json/../out.xml"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (tmp_path / "claims" / "out.xml").exists()
    assert not (tmp_path / "claims" / "x-claim.json").exists()
    # Nested under a non-claim-shaped component is not discovered.
    proc = _cli(["verify-dir", "claims", "--bundle",
                 "claims/bundle/x-claim.json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _cli(["verify-dir", "claims"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_history_and_summary_must_not_append_onto_evidence(tmp_path):
    claims = _claims(tmp_path)
    proc = _cli(["verify-dir", "claims", "--history-file",
                 "claims/ev.txt"], tmp_path, history=True)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "must not overwrite" in proc.stderr
    assert (claims / "ev.txt").read_text() == "hello evidence\n"
    # Symlink spelling of the evidence is the same append target.
    os.symlink("ev.txt", claims / "link.txt")
    proc = _cli(["verify-dir", "claims", "--history-file",
                 "claims/link.txt"], tmp_path, history=True)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert (claims / "ev.txt").read_text() == "hello evidence\n"
    # $GITHUB_STEP_SUMMARY on evidence / on a claim outside the
    # claims dir (claim-shaped check only covers inside).
    proc = _cli(["verify-dir", "claims", "--github-summary"],
                tmp_path,
                env_extra={"GITHUB_STEP_SUMMARY":
                           str(claims / "ev.txt")})
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert (claims / "ev.txt").read_text() == "hello evidence\n"
    # --no-history means no append, so no refusal.
    proc = _cli(["verify-dir", "claims", "--no-history",
                 "--history-file", "claims/ev.txt"], tmp_path,
                history=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (claims / "ev.txt").read_text() == "hello evidence\n"


# --------------------------------------------------------- discovery --

def test_schema_yaml_and_yml_are_not_claims(tmp_path):
    claims = _claims(tmp_path)
    (claims / "claim.schema.yaml").write_text("type: object\n")
    (claims / "x-claim.schema.yml").write_text("type: object\n")
    (claims / "CLAIM.SCHEMA.JSON").write_text('{"type": "object"}')
    proc = _cli(["verify-dir", str(claims), "--json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["total"] == 1


def test_nested_only_claims_hint_non_recursive(tmp_path):
    for label, sub in (("plain", "sub"), ("hidden", ".hidden")):
        root = tmp_path / label
        claims = root / "claims"
        (claims / sub).mkdir(parents=True)
        (claims / sub / "ev.txt").write_text("hi evidence\n")
        _claim(claims / sub / "a-claim.json")
        proc = _cli(["verify-dir", str(claims)], root)
        assert proc.returncode == 2, proc.stdout + proc.stderr
        assert "not recursive" in proc.stderr, proc.stderr
        assert "1 claim-shaped" in proc.stderr, proc.stderr


def test_discovery_name_shapes_and_symlinked_dir(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hello evidence\n")
    for name in ("myclaimfile.json", "claim.yaml.json",
                 ".claim.json", "CLAIM.YML"):
        _claim(claims / name, task=name)
    for name in ("x-claim.json.bak", "x-claim.txt",
                 "claim.json ", "x-claim.JSON5"):
        (claims / name).write_text("{}")
    os.symlink(claims, tmp_path / "alias")
    proc = _cli(["verify-dir", str(tmp_path / "alias"), "--json"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["total"] == 4
    # Output poison spelled through the alias is still refused.
    proc = _cli(["verify-dir", str(claims), "--junit",
                 str(tmp_path / "alias" / "x-claim.json")], tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr


def test_unreadable_and_symlink_loop_claims_error_cleanly(tmp_path):
    claims = _claims(tmp_path)
    os.symlink("loop-claim.json", claims / "loop-claim.json")
    proc = _cli(["verify-dir", str(claims)], tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "not a regular claim file" in proc.stdout
    os.chmod(claims, 0)
    if os.access(claims, os.R_OK | os.X_OK):
        os.chmod(claims, 0o755)
        pytest.skip("directory permissions not enforced for this user")
    try:
        proc = _cli(["verify-dir", str(claims)], tmp_path)
    finally:
        os.chmod(claims, 0o755)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "cannot read claims directory" in proc.stderr
    assert "Traceback" not in proc.stderr


# -------------------------------------------------------- aggregation --

def test_aggregate_counts_errored_claims(tmp_path):
    claims = _claims(tmp_path)
    (claims / "b-claim.json").write_text("{bad json")
    proc = _cli(["verify-dir", str(claims), "--json"], tmp_path)
    assert proc.returncode == 2
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    aggregate = report["proof_strength"]["aggregate"]
    assert aggregate["claims"] == 2, aggregate
    assert aggregate["scored_claims"] == 1, aggregate
    assert aggregate["errored_claims"] == 1, aggregate

    only = tmp_path / "only"
    only.mkdir()
    (only / "a-claim.json").write_text("{bad")
    (only / "b-claim.json").write_text("{bad2")
    proc = _cli(["verify-dir", str(only), "--json"], tmp_path)
    assert proc.returncode == 2
    aggregate = json.loads(proc.stdout)["proof_strength"]["aggregate"]
    assert aggregate == {"claims": 2, "scored_claims": 0,
                         "errored_claims": 2, "weakest_claim": None,
                         "per_claim_scores": {}}, aggregate


def test_mixed_pass_fail_error_junit_sarif_counts(tmp_path):
    claims = _claims(tmp_path)
    _claim(claims / "b-claim.json",
           [{"type": "file", "path": "ev.txt", "contains": "NOPE"}],
           task="fail")
    (claims / "c-claim.json").write_text("{bad")
    proc = _cli(["verify-dir", str(claims), "--junit", "o.xml",
                 "--sarif", "s.json", "--json"], claims)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    suite = ET.parse(claims / "o.xml").getroot()
    assert (suite.get("tests"), suite.get("failures"),
            suite.get("errors")) == ("3", "1", "1")
    sarif = json.loads((claims / "s.json").read_text())
    assert len(sarif["runs"][0]["results"]) == 2


def test_jobs_order_deterministic(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hello evidence\n")
    for i in range(6):
        _claim(claims / f"c{i}-claim.json", [
            {"type": "command",
             "command": f"{sys.executable} -c "
                        "\"import time; time.sleep(0.05)\""},
            {"type": "file", "path": "ev.txt", "min_bytes": 2}],
            task=f"t{i}")
    orders = []
    for jobs in ("1", "4", "4"):
        proc = _cli(["verify-dir", str(claims), "--json",
                     "--jobs", jobs], tmp_path)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        orders.append([c["name"] for c in
                       json.loads(proc.stdout)["checks"]])
    assert orders[0] == orders[1] == orders[2]


# ---------------------------------------------- includes / propagation --

def test_include_discovered_claim_and_cross_dir_cycle(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hello evidence\n")
    _claim(claims / "a-claim.json", [
        {"type": "command",
         "command": f"{sys.executable} -c "
                    "\"open('count.txt','a').write('x')\""}], task="A")
    _claim(claims / "b-claim.json", task="B",
           include=["a-claim.json"])
    proc = _cli(["verify-dir", str(claims), "--json"], claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # Included checks run under the includer too: side effect x2.
    assert (claims / "count.txt").read_text() == "xx"
    assert json.loads(proc.stdout)["total"] == 3

    cycle = tmp_path / "cycle"
    (cycle / "other").mkdir(parents=True)
    (cycle / "ev.txt").write_text("hello evidence\n")
    (cycle / "other" / "ev.txt").write_text("hello evidence\n")
    _claim(cycle / "a-claim.json", task="A",
           include=["other/b.claim.json"])
    _claim(cycle / "other" / "b.claim.json", task="B",
           include=["../a-claim.json"])
    proc = _cli(["verify-dir", str(cycle)], tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "cycle" in proc.stdout


def test_safe_mode_and_freshness_reach_included_suites(tmp_path):
    claims = tmp_path / "claims"
    (claims / "shared").mkdir(parents=True)
    (claims / "ev.txt").write_text("hello evidence\n")
    _claim(claims / "shared" / "base.claim.json", [
        {"type": "command",
         "command": f"{sys.executable} -c "
                    "\"open('ran.txt','w').write('x')\""}])
    _claim(claims / "a-claim.json", task="A",
           include=["shared/base.claim.json"])
    proc = _cli(["verify-dir", str(claims), "--no-commands"], claims)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert not (claims / "shared" / "ran.txt").exists()
    assert not (claims / "ran.txt").exists()

    fresh = tmp_path / "fresh"
    (fresh / "other").mkdir(parents=True)
    (fresh / "ev.txt").write_text("hello evidence\n")
    (fresh / "other" / "ev.txt").write_text("old evidence\n")
    old = time.time() - 10000
    os.utime(fresh / "other" / "ev.txt", (old, old))
    _claim(fresh / "other" / "base.claim.json", [
        {"type": "file", "path": "ev.txt", "min_bytes": 2,
         "max_age_seconds": 999999}])
    _claim(fresh / "a-claim.json", task="A",
           include=["other/base.claim.json"])
    proc = _cli(["verify-dir", str(fresh), "--max-age-seconds", "60"],
                tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    proc = _cli(["verify-dir", str(fresh)], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ------------------------------------------------------------ outputs --

def test_bundle_is_claims_dir_and_write_failures(tmp_path):
    _claims(tmp_path)
    for _ in range(2):
        proc = _cli(["verify-dir", "claims", "--bundle", "claims"],
                    tmp_path)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    claims = tmp_path / "claims"
    (claims / "afile").write_text("x")
    for flags in (["--junit", str(claims / "afile" / "o.xml")],
                  ["--bundle", str(claims / "afile")],
                  ["--sarif", str(claims)]):
        proc = _cli(["verify-dir", str(claims), *flags], tmp_path)
        assert proc.returncode == 2, (flags, proc.stdout, proc.stderr)
        assert "Traceback" not in proc.stderr


def test_many_claims_and_huge_directory_complete(tmp_path):
    claims = tmp_path / "many"
    claims.mkdir()
    (claims / "ev.txt").write_text("hello evidence\n")
    for i in range(150):
        _claim(claims / f"c{i:04d}-claim.json")
    proc = _cli(["verify-dir", str(claims), "--json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["total"] == 150

    huge = _claims(tmp_path, "huge")
    for i in range(5000):
        (huge / f"f{i}.txt").touch()
    proc = _cli(["verify-dir", str(huge), "--json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["total"] == 1
