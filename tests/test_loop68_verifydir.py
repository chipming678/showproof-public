"""Loop 68: verify-dir adversarial round 3.

Proven before fixing (probe runs, exit codes in brackets):
- Claim A rewrote claim B to a trivial spec: plain verify-dir
  PASSed the weakened B [0], --junit/--bundle FAILed the stale
  preloaded B [1] -- the verdict depended on output flags.
- Claim A deleted claim B: --junit PASSed B from preload [0]
  although the claim file no longer existed.
- Claim A created a new failing claim mid-run: PASS [0]; a
  re-run FAILed [1]. A claim deleting itself also PASSed [0].
- The same claim under symlink+hardlink aliases ran 3 times
  (command side effect x3) and counted 3x in the aggregate.
- Aggregate proof strength scored the concatenated checks: a
  9/100 claim next to a 47/100 claim reported 47/100 in the
  combined JSON/GitHub summary, hiding the weak claim.
- claim.schema.json was discovered as a claim and errored;
  a directory named x-claim.json errored as "claim file not
  found", and --bundle claims/x-claim.json poisoned the next
  run the same way.
- An errored claim left no history entry: history showed only
  the PASSing claim from a run that exited 2.

Attacked and sound (pinned below): fail+invalid precedence is
2, only-invalid is 2 with error entries in junit, duplicate
check names across claims stay distinct in junit, hidden /
dash-prefixed / upper-case .JSON/.YAML claims are discovered,
package.json is not a claim, --jobs history chain stays valid.
Non-recursive discovery and later-claim-rewrites-earlier-
evidence (bundle copy-hash flag) are documented behaviour.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _env(history=False):
    env = dict(os.environ)
    # CI sets $GITHUB_STEP_SUMMARY: --github-summary then appends
    # to that file instead of printing to stdout (and pollutes
    # the real job summary), so the escapes test judged the
    # runner's environment, not the product. Scrub it; tests
    # that want a summary file set it themselves.
    env.pop("GITHUB_STEP_SUMMARY", None)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    if history:
        env.pop("SHOWPROOF_NO_HISTORY", None)
    else:
        env["SHOWPROOF_NO_HISTORY"] = "1"
    return env


def _cli(args, cwd, history=False):
    return subprocess.run([sys.executable, "-m", "showproof"] + args,
                          capture_output=True, text=True, cwd=cwd,
                          env=_env(history), timeout=60)


def _claim(path, checks, task="loop68", **extra):
    path.write_text(json.dumps(
        {"task": task, "checks": checks, **extra}), encoding="utf-8")
    return path


def _mutator_claims(claims, script, b_checks=None):
    """a-claim runs script; b-claim judges ev.txt."""
    claims.mkdir(parents=True, exist_ok=True)
    (claims / "ev.txt").write_text("real evidence here\n")
    (claims / "mutate.py").write_text(script, encoding="utf-8")
    _claim(claims / "a-claim.json", [
        {"type": "command",
         "command": f"{sys.executable} mutate.py"}], task="A")
    _claim(claims / "b-claim.json", b_checks or [
        {"type": "file", "path": "ev.txt",
         "contains": "NOT THERE AT ALL"}], task="B strong")
    return claims


# ------------------------------------------- cross-claim spec mutation --

def test_earlier_claim_rewriting_later_claim_is_error_any_flags(tmp_path):
    weak = json.dumps({"task": "B weak", "checks": [
        {"type": "file", "path": "ev.txt", "min_bytes": 1}]})
    script = (f"import pathlib\n"
              f"pathlib.Path('b-claim.json').write_text({weak!r})\n")
    for i, flags in enumerate(([], ["--junit", "out.xml"],
                               ["--bundle", "bundle"], ["--json"])):
        claims = _mutator_claims(tmp_path / f"c{i}", script)
        proc = _cli(["verify-dir", str(claims), *flags], claims)
        assert proc.returncode == 2, (flags, proc.stdout, proc.stderr)
        assert "changed" in proc.stdout + proc.stderr


def test_earlier_claim_deleting_later_claim_never_passes(tmp_path):
    for i, flags in enumerate(([], ["--junit", "out.xml"])):
        claims = _mutator_claims(
            tmp_path / f"c{i}", "import os\nos.unlink('b-claim.json')\n",
            b_checks=[{"type": "file", "path": "ev.txt",
                       "min_bytes": 1}])
        proc = _cli(["verify-dir", str(claims), *flags], claims)
        assert proc.returncode == 2, (flags, proc.stdout, proc.stderr)


def test_included_suite_rewritten_mid_run_is_error(tmp_path):
    weak = json.dumps({"task": "base weak", "checks": [
        {"type": "file", "path": "../ev.txt", "min_bytes": 1}]})
    for i, flags in enumerate(([], ["--junit", "out.xml"])):
        claims = tmp_path / f"c{i}"
        (claims / "shared").mkdir(parents=True)
        (claims / "ev.txt").write_text("real evidence here\n")
        _claim(claims / "shared" / "base.claim.json", [
            {"type": "file", "path": "../ev.txt",
             "contains": "NOT THERE"}], task="base")
        (claims / "mutate.py").write_text(
            "import pathlib\npathlib.Path("
            f"'shared/base.claim.json').write_text({weak!r})\n")
        _claim(claims / "a-claim.json", [
            {"type": "command",
             "command": f"{sys.executable} mutate.py"}], task="A")
        _claim(claims / "b-claim.json", [
            {"type": "file", "path": "ev.txt", "min_bytes": 1}],
            task="B", include=["shared/base.claim.json"])
        proc = _cli(["verify-dir", str(claims), *flags], claims)
        assert proc.returncode == 2, (flags, proc.stdout, proc.stderr)


def test_new_claim_appearing_mid_run_is_not_silently_skipped(tmp_path):
    bad = json.dumps({"task": "C bad", "checks": [
        {"type": "file", "path": "ev.txt", "contains": "NOPE"}]})
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("x" * 50)
    (claims / "mutate.py").write_text(
        f"import pathlib\n"
        f"pathlib.Path('c-claim.json').write_text({bad!r})\n")
    _claim(claims / "a-claim.json", [
        {"type": "command",
         "command": f"{sys.executable} mutate.py"}], task="A")
    proc = _cli(["verify-dir", str(claims), "--json"], claims)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    assert any("appeared" in c["name"] for c in report["checks"])


def test_claim_deleting_itself_is_error(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "mutate.py").write_text(
        "import os\nos.unlink('a-claim.json')\n")
    _claim(claims / "a-claim.json", [
        {"type": "command",
         "command": f"{sys.executable} mutate.py"}], task="A")
    proc = _cli(["verify-dir", str(claims)], claims)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "deleted during the run" in proc.stdout


def test_later_claim_rewriting_earlier_claim_is_error(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("real evidence here\n")
    _claim(claims / "a-claim.json", [
        {"type": "file", "path": "ev.txt", "min_bytes": 1}], task="A")
    (claims / "mutate.py").write_text(
        "import pathlib\n"
        "pathlib.Path('a-claim.json').write_text('{}')\n")
    _claim(claims / "b-claim.json", [
        {"type": "command",
         "command": f"{sys.executable} mutate.py"}], task="B")
    proc = _cli(["verify-dir", str(claims)], claims)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "changed" in proc.stdout


# ------------------------------------------------------------ discovery --

def test_duplicate_claim_aliases_run_once(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    _claim(claims / "a-claim.json", [
        {"type": "command", "command":
         f"{sys.executable} -c "
         "\"open('count.txt','a').write('x')\""}], task="A")
    os.symlink("a-claim.json", claims / "b-claim.json")
    os.link(claims / "a-claim.json", claims / "c-claim.json")
    proc = _cli(["verify-dir", str(claims), "--json"], claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["total"] == 1, report
    assert (claims / "count.txt").read_text() == "x"
    assert "same file" in proc.stderr


def test_schema_file_is_not_a_claim_and_names_still_discovered(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hello world evidence\n")
    (claims / "claim.schema.json").write_text(
        '{"$schema": "x", "type": "object"}')
    (claims / "package.json").write_text("{}")
    for name in ("-claim.json", ".hidden-claim.JSON"):
        _claim(claims / name, [
            {"type": "file", "path": "ev.txt", "min_bytes": 3}],
            task=name)
    (claims / "UPPER-CLAIM.YAML").write_text(
        "task: yaml claim\nchecks:\n"
        "  - type: file\n    path: ev.txt\n    min_bytes: 3\n")
    proc = _cli(["verify-dir", str(claims), "--json"], claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["total"] == 3


def test_directory_named_like_claim_errors_clearly(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hello evidence\n")
    _claim(claims / "a-claim.json", [
        {"type": "file", "path": "ev.txt", "min_bytes": 3}], task="A")
    (claims / "sub-claim.json").mkdir()
    os.mkfifo(claims / "fifo-claim.json")  # must error, never hang
    os.symlink("gone.json", claims / "broken-claim.json")
    proc = _cli(["verify-dir", str(claims)], claims)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert proc.stdout.count("not a regular claim file") == 3


def test_claim_shaped_output_inside_claims_dir_refused(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hello evidence\n")
    _claim(claims / "a-claim.json", [
        {"type": "file", "path": "ev.txt", "min_bytes": 3}], task="A")
    for flags in (["--bundle", "x-claim.json"],
                  ["--junit", "x-claim.json"],
                  ["--history-file", "x-claim.json"]):
        proc = _cli(["verify-dir", str(claims), *flags], claims)
        assert proc.returncode == 2, (flags, proc.stdout, proc.stderr)
        assert "claim-shaped" in proc.stderr
    # A normally-named bundle inside the dir stays fine, twice.
    for _ in range(2):
        proc = _cli(["verify-dir", str(claims),
                     "--bundle", "bundle"], claims)
        assert proc.returncode == 0, proc.stdout + proc.stderr


# ----------------------------------------------------------- aggregation --

def test_aggregate_strength_is_weakest_claim(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("alpha beta gamma delta " * 20)
    (claims / "data.json").write_text('{"answer": 42}')
    _claim(claims / "a-claim.json", [
        {"type": "file", "path": "ev.txt"}], task="weak task")
    _claim(claims / "b-claim.json", [
        {"type": "file", "path": "ev.txt", "min_bytes": 100,
         "contains": "alpha beta gamma delta alpha"},
        {"type": "command",
         "command": f"{sys.executable} -c "
                    "\"print('alpha beta gamma delta')\"",
         "stdout_contains": "alpha beta gamma"},
        {"type": "text", "path": "ev.txt",
         "contains": "delta alpha beta", "min_length": 100},
        {"type": "json", "path": "data.json", "key": "answer",
         "equals": 42}], task="strong task")
    scores = {}
    for name in ("a-claim.json", "b-claim.json"):
        proc = _cli(["lint", str(claims / name), "--json"], claims)
        scores[name] = json.loads(proc.stdout)["proof_strength"]["score"]
    assert scores["a-claim.json"] < scores["b-claim.json"], scores
    proc = _cli(["verify-dir", str(claims), "--json"], claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    strength = json.loads(proc.stdout)["proof_strength"]
    assert strength["score"] == scores["a-claim.json"], strength
    assert strength["aggregate"]["weakest_claim"] == "a-claim.json"
    assert strength["aggregate"]["per_claim_scores"] == scores


def test_errored_claim_is_recorded_in_history(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hi evidence\n")
    _claim(claims / "a-claim.json", [
        {"type": "file", "path": "ev.txt", "min_bytes": 2}],
        task="A pass")
    (claims / "b-claim.json").write_text("{bad json")
    proc = _cli(["verify-dir", str(claims)], claims, history=True)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    entries = [json.loads(line) for line in
               (claims / ".showproof" / "history.jsonl")
               .read_text().splitlines()]
    assert [(e["claim"], e["verdict"]) for e in entries] == [
        ("a-claim.json", "PASS"), ("b-claim.json", "FAIL")], entries
    proc = _cli(["log", "--verify-chain"], claims, history=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "VALID" in proc.stdout


def test_fail_plus_invalid_is_2_and_only_invalid_reports(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hi evidence\n")
    _claim(claims / "a-claim.json", [
        {"type": "file", "path": "ev.txt", "contains": "NOPE"}],
        task="fail")
    (claims / "b-claim.json").write_text("{not json")
    proc = _cli(["verify-dir", str(claims), "--json"], claims)
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["verdict"] == "FAIL"

    only = tmp_path / "only"
    only.mkdir()
    (only / "a-claim.json").write_text("{nope")
    proc = _cli(["verify-dir", str(only), "--junit", "o.xml",
                 "--sarif", "s.json"], only)
    assert proc.returncode == 2
    assert 'errors="1"' in (only / "o.xml").read_text()
    sarif = json.loads((only / "s.json").read_text())
    assert sarif["runs"][0]["results"], sarif


def test_duplicate_check_names_across_claims_stay_distinct(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hi evidence\n")
    for name in ("a-claim.json", "b-claim.json"):
        _claim(claims / name, [
            {"type": "file", "path": "ev.txt", "name": "same",
             "contains": "NOPE"}], task=name)
    proc = _cli(["verify-dir", str(claims), "--junit", "o.xml"],
                claims)
    assert proc.returncode == 1
    junit = (claims / "o.xml").read_text()
    assert 'name="a-claim.json: same"' in junit
    assert 'name="b-claim.json: same"' in junit
    assert 'failures="2"' in junit


def test_github_summary_escapes_claim_filename(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hi evidence\n")
    _claim(claims / "a|claim.json", [
        {"type": "file", "path": "ev.txt", "name": "x | y",
         "min_bytes": 2}], task="pipe task")
    proc = _cli(["verify-dir", str(claims), "--github-summary"],
                claims)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "a\\|claim.json: x \\| y" in proc.stdout


def test_jobs_history_chain_stays_valid(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "ev.txt").write_text("hi evidence\n")
    for letter in "abcd":
        _claim(claims / f"{letter}-claim.json", [
            {"type": "file", "path": "ev.txt", "min_bytes": 2},
            {"type": "command",
             "command": f"{sys.executable} -c \"pass\""}],
            task=letter)
    proc = _cli(["verify-dir", str(claims), "--jobs", "4"],
                claims, history=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = (claims / ".showproof" / "history.jsonl") \
        .read_text().splitlines()
    assert len(lines) == 4
    proc = _cli(["log", "--verify-chain"], claims, history=True)
    assert proc.returncode == 0 and "VALID" in proc.stdout
