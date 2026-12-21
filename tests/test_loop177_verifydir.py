"""Loop 177: verify-dir round 6 (--min-strength gate / badge /
compare interplay).

Proven before fixing (probe runs, exit codes in brackets):
- Aggregate strength scored only the claims that loaded: breaking
  the weakest claim *raised* the combined score (9 -> 14) and a
  --min-strength gate PASSed in the JSON/markdown/GitHub/JUnit/
  SARIF/bundle reports beside the ERROR row [2, gate PASS]. A
  claim appearing mid-run was not counted in the aggregate at
  all and likewise gate-PASSed [2]. Compare then reported the
  broken-weakest-claim bundle as "proof strength 9 -> 14 (+5)".
  An errored/appeared/disappeared/changed claim was not verified,
  so it is now the weakest claim with no proof: aggregate score
  0, gate FAIL in every combined report, per-claim scores kept.
- The empty-dir nested-claims hint counted .git/hooks,
  .showproof and node_modules claim-shaped files and told the
  user to run verify-dir on each subdirectory [2, "found 2"].
  Those trees are pruned from the hint walk now.

Attacked and sound (pinned below): gate boundary per claim with
duplicate symlink/hardlink aliases counted once; badge gate with
--bundle receipt; compare gate-lowered on verify-dir bundles;
empty dir never vacuous-PASSes (also --json); hidden top-level
claim discovered, nested ignored; --no-commands and the freshness
ceiling compose with the gate; --jobs result/history order
deterministic; bundle inside the claims dir is not self-discovered
on re-run and same-stem .json/.yaml claims keep distinct bundle
evidence; one malformed claim among many (others still run, exit
2); cross-claim evidence mutation flips to FAIL under a passing
gate with a corrective history record; 40 claims under a gate.
"""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.join(os.path.dirname(__file__), "..")
WEAK = [{"type": "file", "name": "exists", "path": "ev.txt"}]
CONTENT = [{"type": "file", "name": "content", "path": "ev.txt",
            "contains": "hello world real output", "min_bytes": 10}]


def _cli(args, cwd, history=False, env_extra=None, timeout=90):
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
                          env=env, timeout=timeout)


def _claim(directory, name, checks=None, task="t"):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(
        {"task": task, "checks": checks or WEAK}), encoding="utf-8")
    return path


def _dir(tmp_path, name="claims"):
    claims = tmp_path / name
    claims.mkdir(parents=True, exist_ok=True)
    (claims / "ev.txt").write_text("hello world real output here\n")
    return claims


# ------------------------------------------------------- gate taint --

def test_errored_claim_sinks_aggregate_gate_every_emitter(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, "a-claim.json", CONTENT, task="stronger")
    (claims / "b-claim.json").write_text("{broken")
    summary = tmp_path / "summary.md"
    proc = _cli(["verify-dir", ".", "--min-strength", "5",
                 "--junit", "j.xml", "--sarif", "s.json",
                 "--bundle", "bundle", "--github-summary"],
                claims,
                env_extra={"GITHUB_STEP_SUMMARY": str(summary)})
    assert proc.returncode == 2, proc.stdout + proc.stderr
    # Per-claim line for the claim that loaded may gate-PASS; the
    # combined reports must not.
    assert "Strength gate: FAIL (proof strength 0/100" \
        in summary.read_text()
    receipt = json.loads(
        (claims / "bundle" / "receipt.json").read_text())
    assert receipt["verdict"] == "FAIL"
    assert receipt["proof_strength"]["score"] == 0
    assert receipt["strength_gate"] == {
        "min_strength": 5, "score": 0, "grade": "weak",
        "passed": False}
    aggregate = receipt["proof_strength"]["aggregate"]
    assert aggregate["claims"] == 2
    assert aggregate["scored_claims"] == 1
    assert aggregate["errored_claims"] == 1
    assert aggregate["weakest_claim"] is None
    assert aggregate["per_claim_scores"]["a-claim.json"] > 5
    suite = ET.parse(claims / "j.xml").getroot()
    props = {p.get("name"): p.get("value")
             for p in suite.find("properties")}
    assert props["strength_gate"] == "fail"
    assert props["proof_strength"] == "0"
    gate_cases = [c for c in suite.findall("testcase")
                  if c.get("classname") == "showproof.strength"]
    assert len(gate_cases) == 1
    assert gate_cases[0].find("failure") is not None
    sarif = json.loads((claims / "s.json").read_text())
    assert any(r["ruleId"] == "strength-gate"
               for r in sarif["runs"][0]["results"])
    proc = _cli(["verify-dir", ".", "--min-strength", "5", "--json"],
                claims)
    assert proc.returncode == 2
    report = json.loads(proc.stdout)
    assert report["strength_gate"]["passed"] is False
    assert report["proof_strength"]["score"] == 0
    proc = _cli(["verify-dir", ".", "--min-strength", "5",
                 "--markdown"], claims)
    assert proc.returncode == 2
    assert "Strength gate: FAIL (proof strength 0/100" in proc.stdout


def test_appeared_claim_counted_and_sinks_gate(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, "a-claim.json",
           [{"type": "command", "name": "plant",
             "command": "cp a-claim.json z-claim.json"}] + WEAK,
           task="planter")
    proc = _cli(["verify-dir", ".", "--min-strength", "5", "--json"],
                claims)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    assert report["proof_strength"]["score"] == 0
    assert report["strength_gate"]["passed"] is False
    aggregate = report["proof_strength"]["aggregate"]
    assert aggregate["claims"] == 2, aggregate
    assert aggregate["errored_claims"] == 1, aggregate


def test_compare_breaking_weakest_claim_drops_strength(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, "a-claim.json", WEAK, task="weak")
    _claim(claims, "b-claim.json", CONTENT, task="stronger")
    assert _cli(["verify-dir", ".", "--bundle", "old"],
                claims).returncode == 0
    (claims / "a-claim.json").write_text("{broken")
    assert _cli(["verify-dir", ".", "--bundle", "new"],
                claims).returncode == 2
    old = json.loads((claims / "old" / "receipt.json").read_text())
    new = json.loads((claims / "new" / "receipt.json").read_text())
    assert old["proof_strength"]["score"] > 0
    assert new["proof_strength"]["score"] == 0
    proc = _cli(["compare", "old", "new", "--fail-on-regression"],
                claims)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "proof strength dropped" in proc.stdout
    assert "(+5)" not in proc.stdout


def test_all_errored_gate_fails_not_vacuous(tmp_path):
    claims = _dir(tmp_path)
    (claims / "a-claim.json").write_text("{bad")
    (claims / "b-claim.json").write_text("[1]")
    proc = _cli(["verify-dir", ".", "--min-strength", "1", "--json"],
                claims)
    assert proc.returncode == 2
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    assert report["passed"] == 0 and report["total"] == 2
    assert report["strength_gate"]["passed"] is False
    assert report["proof_strength"]["aggregate"] == {
        "claims": 2, "scored_claims": 0, "errored_claims": 2,
        "weakest_claim": None, "per_claim_scores": {}}


def test_malformed_among_many_others_run_exit_2(tmp_path):
    claims = _dir(tmp_path)
    for i in range(5):
        _claim(claims, f"c{i}-claim.json", WEAK, task=f"T{i}")
    (claims / "c2-claim.json").write_text("{bad")
    proc = _cli(["verify-dir", ".", "--min-strength", "5", "--json"],
                claims)
    assert proc.returncode == 2
    report = json.loads(proc.stdout)
    names = [c["name"] for c in report["checks"]]
    assert names == [f"c{i}-claim.json: exists" if i != 2 else
                     "c2-claim.json: claim failed to load"
                     for i in range(5)]
    assert report["passed"] == 4 and report["total"] == 5


# ---------------------------------------------------------- pinned --

def test_gate_boundary_and_duplicate_aliases_counted_once(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, "a-claim.json", WEAK, task="A")
    os.symlink("a-claim.json", claims / "b-claim.json")
    os.link(claims / "a-claim.json", claims / "c-claim.json")
    proc = _cli(["verify-dir", ".", "--json"], claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    score = json.loads(proc.stdout)["proof_strength"]["score"]
    assert json.loads(proc.stdout)["proof_strength"][
        "aggregate"]["claims"] == 1
    assert "verifying it once" in proc.stderr
    proc = _cli(["verify-dir", ".", "--min-strength", str(score)],
                claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _cli(["verify-dir", ".", "--min-strength",
                 str(score + 1)], claims)
    assert proc.returncode == 1
    assert "Strength gate: FAIL" in proc.stdout


def test_badge_gate_bundle_receipt_and_stdout(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, "claim.json", WEAK, task="weak")
    proc = _cli(["badge", "claim.json", "--min-strength", "90",
                 "--bundle", "bb"], claims)
    assert proc.returncode == 1
    assert "strength gate FAILED" in proc.stdout
    receipt = json.loads((claims / "bb" / "receipt.json").read_text())
    assert receipt["verdict"] == "FAIL"
    assert receipt["strength_gate"]["passed"] is False


def test_compare_gate_lowered_on_verify_dir_bundles(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, "a-claim.json", WEAK, task="weak")
    assert _cli(["verify-dir", ".", "--min-strength", "90",
                 "--bundle", "old"], claims).returncode == 1
    assert _cli(["verify-dir", ".", "--bundle", "new"],
                claims).returncode == 0
    proc = _cli(["compare", "old", "new", "--fail-on-regression"],
                claims)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "strength gate was lowered or removed" in proc.stdout


def test_empty_dir_never_vacuous_pass_and_hint_prunes_vcs(tmp_path):
    claims = tmp_path / "claims"
    for sub in (".git/hooks", ".showproof", "node_modules/pkg"):
        _claim(claims / sub, "x-claim.json", WEAK)
    for extra in ([], ["--json"], ["--min-strength", "0"]):
        proc = _cli(["verify-dir", "."] + extra, claims)
        assert proc.returncode == 2, proc.stdout + proc.stderr
        assert "PASS" not in proc.stdout
        assert "subdirectories" not in proc.stderr
    _claim(claims / "real", "y-claim.json", WEAK)
    proc = _cli(["verify-dir", "."], claims)
    assert proc.returncode == 2
    assert "found 1 claim-shaped file(s) in subdirectories" \
        in proc.stderr


def test_hidden_top_claim_discovered_nested_ignored(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, ".claim.json", WEAK, task="hidden")
    _claim(claims / "sub", "nested-claim.json",
           [{"type": "file", "path": "missing.txt"}], task="nested")
    proc = _cli(["verify-dir", ".", "--min-strength", "5", "--json"],
                claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["total"] == 1
    assert report["proof_strength"]["aggregate"]["claims"] == 1


def test_safe_mode_and_freshness_compose_with_gate(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, "a-claim.json",
           [{"type": "command", "name": "run",
             "command": "true"}] + WEAK, task="A")
    _claim(claims, "b-claim.json", WEAK, task="B")
    proc = _cli(["verify-dir", ".", "--no-commands",
                 "--min-strength", "5", "--json"], claims)
    assert proc.returncode == 1
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    assert report["strength_gate"]["passed"] is True
    assert [(c["name"], c["status"]) for c in report["checks"]] == [
        ("a-claim.json: run", "fail"),
        ("a-claim.json: exists", "pass"),
        ("b-claim.json: exists", "pass")]
    proc = _cli(["verify-dir", ".", "--max-age-seconds", "0",
                 "--min-strength", "90", "--json"], claims)
    assert proc.returncode == 1
    report = json.loads(proc.stdout)
    assert report["strength_gate"]["passed"] is False
    assert report["passed"] < report["total"]


def test_jobs_order_and_history_deterministic_under_gate(tmp_path):
    claims = _dir(tmp_path)
    for i in range(4):
        _claim(claims, f"c{i}-claim.json",
               [{"type": "command", "name": f"cmd{j}",
                 "command": f"sleep 0.0{j}; true"}
                for j in range(3)] + WEAK, task=f"T{i}")
    orders = []
    for _ in range(2):
        proc = _cli(["verify-dir", ".", "--jobs", "4",
                     "--min-strength", "90", "--json"], claims)
        assert proc.returncode == 1
        orders.append([c["name"] for c in
                       json.loads(proc.stdout)["checks"]])
    assert orders[0] == orders[1]
    assert orders[0][:4] == [f"c0-claim.json: cmd{j}"
                             for j in range(3)] + \
        ["c0-claim.json: exists"]
    proc = _cli(["verify-dir", ".", "--jobs", "4",
                 "--min-strength", "90",
                 "--history-file", "hist.jsonl"], claims,
                history=True)
    assert proc.returncode == 1
    entries = [json.loads(line) for line in
               (claims / "hist.jsonl").read_text().splitlines()]
    assert [e["task"] for e in entries] == [f"T{i}" for i in range(4)]
    assert all(e["verdict"] == "FAIL"
               and e["strength_gate"]["passed"] is False
               for e in entries)


def test_bundle_inside_claims_rerun_and_same_stem_collision(tmp_path):
    claims = _dir(tmp_path)
    (claims / "x").mkdir()
    (claims / "y").mkdir()
    (claims / "x" / "ev.txt").write_text("AAAA content one\n")
    (claims / "y" / "ev.txt").write_text("BBBB content two longer\n")
    _claim(claims, "a-claim.json",
           [{"type": "file", "name": "a ev", "path": "x/ev.txt",
             "contains": "AAAA"}], task="A")
    (claims / "a-claim.yaml").write_text(
        "task: B\nchecks:\n  - type: file\n    name: b ev\n"
        "    path: y/ev.txt\n    contains: BBBB\n")
    for _ in range(2):
        proc = _cli(["verify-dir", ".", "--bundle", "bundle"],
                    claims)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    receipt = json.loads(
        (claims / "bundle" / "receipt.json").read_text())
    assert receipt["passed"] == receipt["total"] == 2
    copies = sorted(
        (claims / "bundle" / name).read_text()
        for name in receipt["evidence_files"])
    assert copies == ["AAAA content one\n",
                      "BBBB content two longer\n"]


def test_cross_claim_mutation_flips_under_passing_gate(tmp_path):
    claims = _dir(tmp_path)
    _claim(claims, "a-claim.json", CONTENT, task="victim")
    _claim(claims, "z-claim.json",
           [{"type": "command", "name": "mutate",
             "command": "printf 'tampered\\n' > ev.txt"}], task="mut")
    proc = _cli(["verify-dir", ".", "--min-strength", "5",
                 "--history-file", "hist.jsonl"], claims,
                history=True)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "[FAIL] a-claim.json: content" in proc.stdout
    entries = [json.loads(line) for line in
               (claims / "hist.jsonl").read_text().splitlines()]
    victim = [e for e in entries if e["task"] == "victim"]
    assert victim[-1]["verdict"] == "FAIL"


def test_many_claims_under_gate_counts(tmp_path):
    claims = _dir(tmp_path)
    for i in range(40):
        _claim(claims, f"c{i:03d}-claim.json", WEAK, task=f"T{i}")
    proc = _cli(["verify-dir", ".", "--min-strength", "5", "--json"],
                claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "PASS"
    assert report["passed"] == report["total"] == 40
    aggregate = report["proof_strength"]["aggregate"]
    assert aggregate["claims"] == 40
    assert len(aggregate["per_claim_scores"]) == 40
