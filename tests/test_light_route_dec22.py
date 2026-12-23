"""Light route (Dec 22): check --light, gate 50, labelled.

Tiny low-risk one-file change only: exactly 2 checks (file on the
changed file + command running its test). The receipt must say
light in every format, a weak 2-check claim must still FAIL the
50 gate, any other shape exits 2 before running anything, and
--light + --min-strength is a usage error. Full route unchanged.

Run: pytest tests/test_light_route_dec22.py
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import main  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _write(tmp_path, claim, name="claim.json"):
    # Pre-fix add() committed, fix uncommitted: red/green.
    (tmp_path / "calc.py").write_text(
        "def add(a, b):\n    return a - b\n", encoding="utf-8")
    (tmp_path / "test_calc.py").write_text(
        "from calc import add\n\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n\n\n"
        "def test_zero():\n    assert add(0, 0) == 0\n\n\n"
        "def test_negative():\n    assert add(-1, 1) == 0\n",
        encoding="utf-8")
    for argv in (["init", "-q"],
                 ["config", "user.email", "t@example.com"],
                 ["config", "user.name", "t"],
                 ["add", "-A"],
                 ["-c", "core.hooksPath=/dev/null",
                  "-c", "commit.gpgsign=false",
                  "commit", "-qm", "pre-fix"]):
        subprocess.run(["git", "-C", str(tmp_path), *argv],
                       check=True, capture_output=True)
    (tmp_path / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n", encoding="utf-8")
    path = tmp_path / name
    path.write_text(json.dumps(claim), encoding="utf-8")
    return str(path)


STRONG = {
    "task": "Fix add", "claim": "add sums and its test passes",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "path": "calc.py",
         "contains": ["def add(a, b):", "return a + b"],
         "not_contains": ["TODO"]},
        {"type": "command",
         "command": f"{sys.executable} -m pytest "
                        "test_calc.py -q",
         "expect_exit": 0, "stdout_contains": "passed",
         "min_tests_passed": 3, "max_tests_skipped": 0},
    ],
}

WEAK = {
    "task": "t", "claim": "c",
    "checks": [
        {"type": "file", "path": "calc.py", "contains": "def add"},
        {"type": "command",
         "command": f"{sys.executable} -m pytest "
                        "test_calc.py -q",
         "expect_exit": 0, "min_tests_passed": 3,
         "max_tests_skipped": 0},
    ],
}


def test_light_pass_is_labelled_everywhere(tmp_path, capsys,
                                           monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _write(tmp_path, STRONG)
    # Light implies the compact receipt on stdout.
    assert main(["check", claim, "--light", "--no-history"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("LIGHT PASS 2/2 ")
    assert "not full proof" in out

    assert main(["check", claim, "--light", "--compact",
                 "--no-history"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("LIGHT PASS 2/2 ")

    # --json/--markdown stdout conflicts with the implied
    # compact receipt; the full receipt goes to a file instead.
    for flag in ("--json", "--markdown"):
        assert main(["check", claim, "--light", flag,
                     "--no-history"]) == 2, flag
        err = capsys.readouterr().err
        assert "--light" in err and "--receipt-out" in err

    receipt_path = tmp_path / "receipt.json"
    assert main(["check", claim, "--light",
                 "--receipt-out", str(receipt_path),
                 "--no-history"]) == 0
    capsys.readouterr()
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["mode"] == "light"
    assert receipt["strength_gate"]["min_strength"] == 50
    assert receipt["strength_gate"]["passed"] is True
    assert receipt["non_claims"][0].startswith("Light mode")
    assert "not full proof" in receipt["non_claims"][0]
    assert "full route (gate 80)" in receipt["non_claims"][0]

    bundle = tmp_path / "evidence"
    junit = tmp_path / "junit.xml"
    assert main(["check", claim, "--light", "--bundle",
                 str(bundle), "--junit", str(junit),
                 "--no-history"]) == 0
    capsys.readouterr()
    html = (bundle / "index.html").read_text(encoding="utf-8")
    assert "light mode" in html and "not full proof" in html
    assert "light mode, not full proof" in (
        bundle / "receipt.md").read_text(encoding="utf-8")
    assert json.loads((bundle / "receipt.json").read_text(
        encoding="utf-8"))["mode"] == "light"
    assert 'name="mode" value="light"' in junit.read_text(
        encoding="utf-8")


def test_light_weak_claim_fails_gate_50(tmp_path, capsys,
                                        monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _write(tmp_path, WEAK)
    assert main(["check", claim, "--light", "--no-history"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("LIGHT FAIL 2/2 ")
    assert "gate 50 not met" in out
    assert "not full proof" in out


def test_light_refuses_other_shapes_before_running(tmp_path,
                                                   capsys,
                                                   monkeypatch):
    monkeypatch.chdir(tmp_path)
    three = dict(STRONG, checks=STRONG["checks"] + [
        {"type": "command", "command": "touch SHOULD_NOT_RUN",
         "expect_exit": 0}])
    claim = _write(tmp_path, three)
    assert main(["check", claim, "--light", "--no-history"]) == 2
    assert "exactly 2 checks" in capsys.readouterr().err
    assert not (tmp_path / "SHOULD_NOT_RUN").exists()

    one = dict(STRONG, checks=STRONG["checks"][:1])
    claim = _write(tmp_path, one, "one.json")
    assert main(["check", claim, "--light", "--no-history"]) == 2
    capsys.readouterr()

    two_files = dict(STRONG, checks=[
        STRONG["checks"][0],
        {"type": "file", "path": "test_calc.py",
         "contains": "assert"}])
    claim = _write(tmp_path, two_files, "two.json")
    assert main(["check", claim, "--light", "--no-history"]) == 2
    capsys.readouterr()


def test_light_plus_min_strength_is_usage_error(tmp_path, capsys,
                                                monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _write(tmp_path, STRONG)
    for gate in ("10", "50", "80"):
        assert main(["check", claim, "--light",
                     "--min-strength", gate,
                     "--no-history"]) == 2
        assert "--light already sets" in capsys.readouterr().err


def test_light_dry_run_labels_and_runs_nothing(tmp_path, capsys,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _write(tmp_path, STRONG)
    assert main(["check", claim, "--light", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "light mode, not full proof" in out
    assert "not a PASS" in out


def test_full_route_receipt_has_no_light_label(tmp_path, capsys,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _write(tmp_path, STRONG)
    assert main(["check", claim, "--json", "--no-history"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert "mode" not in receipt
    assert "strength_gate" not in receipt


def test_skill_core_light_route_and_size():
    core_path = os.path.join(ROOT, "skills", "showproof",
                             "SKILL.md")
    with open(core_path, "rb") as fh:
        raw = fh.read()
    assert len(raw) <= 4639
    core = raw.decode("utf-8") + open(os.path.join(ROOT,"skills","showproof","recipes","code.md"),encoding="utf-8").read() + open(os.path.join(ROOT,"skills","showproof","recipes","workflow.md"),encoding="utf-8").read()
    for phrase in ("Light route only",
                   "Skip doctor/init/lint/",
                   "check claim.json --light",
                   "escalate",
                   "Unsure = full",
                   # Hard rules preserved through the rewrite.
                   "Copy the recipe example",
                   "Map the work",
                   "tools are",
                   "gate 80",
                   "init claim.json --suggest",
                   "Template route stronger",
                   "gate 80",
                   "Never batch separate lint/interrogate/check",
                   "install before any claim"):
        assert phrase in core, phrase
