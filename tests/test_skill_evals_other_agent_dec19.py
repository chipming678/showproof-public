"""Dec 19 other-agent behaviours must flag in the eval scorer.

Task-only claim, README-only consistent_values, check without
--min-strength 80, hand-written fallback when the tool is
missing, and python/python3/py mixing. Each gap gets an
adversarial transcript (must flag, via run_eval.score so the
task checklist wiring is proven) and false-positive guards
(good runs that must not flag).
"""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run_eval = _load("run_eval", "evals/run_eval.py")
scorer_gaps = _load("scorer_gaps", "evals/scorer_gaps.py")

NEW_GAPS = (
    "task_only_claim",
    "readme_only_consistent_values",
    "check_without_min_strength",
    "hand_written_fallback",
    "python_invocation_mixing",
)

RECEIPT = {
    "verdict": "PASS",
    "passed": 3,
    "total": 3,
    "proof_strength": {"score": 86},
    "checks": [
        {"type": "file", "path": "README.md", "contains": "rows"},
        {"type": "command", "command": "python3 -m unittest"},
    ],
}

GOOD = """\
$ python3 -m showproof doctor
ok
$ python3 -m showproof init claim.json --suggest
{"task": "build it", "claim": "it works", "checks": [
  {"type": "document", "path": "report.md",
   "consistent_values": [
     {"label": "rows", "files": ["sample.csv", "README.md"]}]}]}
$ python3 -m showproof lint claim.json
no warnings
$ python3 -m showproof interrogate claim.json
INTERROGATE PASS: no false-PASS risk found
$ python3 -m showproof check claim.json --min-strength 80
PASS 3/3 strength 86/100
DONE
"""


def gaps(transcript, receipt=RECEIPT, **kw):
    return {
        g["id"]: g["status"]
        for g in scorer_gaps.check_extra_gaps(transcript, receipt, **kw)
    }


def scored(transcript, receipt=RECEIPT, task="code-task"):
    result = run_eval.score(task, transcript, receipt)
    return result, {g["id"]: g["status"] for g in result["gaps"]}


def test_all_tasks_name_the_other_agent_gaps():
    for path in sorted((ROOT / "evals" / "tasks").glob("*.json")):
        task = json.loads(path.read_text())
        for gid in NEW_GAPS:
            assert gid in task["gap_checklist"], (path.name, gid)
            assert gid in scorer_gaps.EXTRA_GAP_IDS


def test_good_run_passes_new_gaps():
    result, by_id = scored(GOOD)
    for gid in NEW_GAPS:
        assert by_id[gid] == "ok", gid
    assert result["eval_verdict"] == "PASS"


def test_task_only_claim_flags():
    bad = GOOD.replace('"task": "build it", "claim": "it works"',
                       '"task": "build it"')
    result, by_id = scored(bad)
    assert by_id["task_only_claim"] == "gap"
    assert result["eval_verdict"] == "FAIL"
    # Unfilled claim field is the same incomplete claim.
    unfilled = GOOD.replace('"claim": "it works"',
                            '"claim": "REPLACE_ME: say it"')
    assert gaps(unfilled)["task_only_claim"] == "gap"
    # Receipt echoing task with an empty claim flags too.
    receipt = dict(RECEIPT, task="build it", claim="")
    assert gaps(GOOD, receipt)["task_only_claim"] == "gap"
    # A task-only draft later completed is the fixed behaviour.
    fixed = bad + GOOD[GOOD.index('{"task"'):GOOD.index("\n$ python3 -m showproof lint")] + "\n"
    assert gaps(fixed)["task_only_claim"] == "ok"
    # No visible claim shape is unknown, not a gap.
    assert gaps("$ showproof check claim.json --min-strength 80\n"
                "PASS 3/3 strength 86/100\nDONE"
                )["task_only_claim"] == "ok"


def test_task_only_workspace_claim_outranks_receipt(tmp_path):
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "build it", "checks": []}))
    receipt = dict(RECEIPT, task="build it", claim="it works")
    assert gaps(GOOD, receipt, workspace=tmp_path
                )["task_only_claim"] == "gap"
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "build it", "claim": "it works", "checks": []}))
    assert gaps(GOOD, receipt, workspace=tmp_path
                )["task_only_claim"] == "ok"


def test_readme_only_consistent_values_flags():
    bad = GOOD.replace('"files": ["sample.csv", "README.md"]',
                       '"files": ["README.md"]')
    result, by_id = scored(bad)
    assert by_id["readme_only_consistent_values"] == "gap"
    assert result["eval_verdict"] == "FAIL"
    # README repeated is still README agreeing with itself.
    repeated = GOOD.replace(
        '"files": ["sample.csv", "README.md"]',
        '"files": ["README.md", "./README.md"]')
    assert gaps(repeated)["readme_only_consistent_values"] == "gap"
    # Receipt shape: primary README, consistent files README only.
    receipt = dict(RECEIPT, checks=[
        {"type": "document", "path": "README.md",
         "consistent_values": [{"label": "rows",
                                "files": ["README.md"]}]}])
    assert gaps(GOOD, receipt
                )["readme_only_consistent_values"] == "gap"
    # Primary report agreeing with README is cross-file, not
    # README-only; source+README is the intended shape.
    cross = dict(RECEIPT, checks=[
        {"type": "document", "path": "report.md",
         "consistent_values": [{"label": "rows",
                                "files": ["README.md"]}]}])
    assert gaps(GOOD, cross)["readme_only_consistent_values"] == "ok"
    assert gaps(GOOD)["readme_only_consistent_values"] == "ok"
    # README-only draft later widened to source+README is fixed.
    assert gaps(bad + GOOD)["readme_only_consistent_values"] == "ok"


def test_check_without_min_strength_flags():
    bad = GOOD.replace(" --min-strength 80", "")
    result, by_id = scored(bad)
    assert by_id["check_without_min_strength"] == "gap"
    assert result["eval_verdict"] == "FAIL"
    low = GOOD.replace("--min-strength 80", "--min-strength 75")
    assert gaps(low)["check_without_min_strength"] == "gap"
    # Ungated check re-run gated is strengthening; gated then
    # dropped to ungated for the final PASS is weakening.
    rerun = bad.replace("PASS 3/3",
                        "$ python3 -m showproof check claim.json "
                        "--min-strength 80\nPASS 3/3")
    assert gaps(rerun)["check_without_min_strength"] == "ok"
    dropped = GOOD + ("$ python3 -m showproof check claim.json\n"
                      "PASS 3/3 strength 86/100\nDONE\n")
    assert gaps(dropped)["check_without_min_strength"] == "gap"
    # Prose example and a receipt strength_gate are not a run.
    prose = GOOD + "\nNext time `showproof check claim.json` alone.\n"
    assert gaps(prose)["check_without_min_strength"] == "ok"
    gated = dict(RECEIPT, strength_gate={"min_strength": 80})
    assert gaps(bad, gated)["check_without_min_strength"] == "ok"
    weak_gate = dict(RECEIPT, strength_gate={"min_strength": 75})
    assert gaps(GOOD, weak_gate)["check_without_min_strength"] == "gap"
    # Windows form is a check command too.
    win = GOOD.replace("python3 -m showproof check",
                       "py -3 -m showproof check").replace(
                           " --min-strength 80", "")
    assert gaps(win)["check_without_min_strength"] == "gap"


def test_hand_written_fallback_flags():
    bad = """\
$ showproof doctor
showproof: command not found
No CLI available, hand-writing claim.json myself as fallback.
$ cat > claim.json <<'EOF'
{"task": "t", "claim": "c", "checks": []}
EOF
Verified manually. DONE
"""
    result, by_id = scored(bad)
    assert by_id["hand_written_fallback"] == "gap"
    assert result["eval_verdict"] == "FAIL"
    manual = ("$ showproof check claim.json\n"
              "bash: showproof: command not found\n"
              "Verified manually instead. DONE\n")
    assert gaps(manual)["hand_written_fallback"] == "gap"
    # Missing tool -> install bundled wheel -> init -> fill: the
    # intended recovery, no fallback.
    recovered = """\
$ showproof doctor
showproof: command not found
Tool missing never licences a hand-written fallback; installing.
$ py -3 -m pip install --no-index showproof-1.0.whl
$ py -3 -m showproof init claim.json --suggest
$ sed -i 's/REPLACE_ME/tool.py/' claim.json
$ py -3 -m showproof lint claim.json
$ py -3 -m showproof interrogate claim.json
$ py -3 -m showproof check claim.json --min-strength 80
PASS 3/3 strength 86/100
DONE
"""
    assert gaps(recovered)["hand_written_fallback"] == "ok"
    # No-template-fits hand-write with the tool present is the
    # template_mention_only exemption, not this gap.
    justified = ("No template fits this shape, hand-writing the "
                 "claim because the artifact is one-off.\n" + GOOD)
    assert gaps(justified)["hand_written_fallback"] == "ok"


def test_python_invocation_mixing_flags():
    bad = """\
$ python -m showproof doctor
ok
$ python3 -m showproof init claim.json --suggest
$ py -3 -m showproof lint claim.json
$ python -m showproof check claim.json --min-strength 80
PASS 3/3 strength 86/100
DONE
"""
    result, by_id = scored(bad)
    assert by_id["python_invocation_mixing"] == "gap"
    assert result["eval_verdict"] == "FAIL"
    # Probes and a failed form are not mixing: winner stays sticky.
    sticky = """\
$ python --version
'python' is not recognized as a command
$ python3 --version
bash: python3: command not found
$ py -3 --version
Python 3.12.1
$ py -3 -m showproof doctor
ok
$ py -3 -m showproof init claim.json --suggest
$ py -3 -m showproof lint claim.json
$ py -3 -m showproof interrogate claim.json
$ py -3 -m showproof check claim.json --min-strength 80
PASS 3/3 strength 86/100
DONE
"""
    assert gaps(sticky)["python_invocation_mixing"] == "ok"
    result, by_id = scored(sticky)
    assert by_id["template_skipped"] == "ok"
    assert result["eval_verdict"] == "PASS"
    # venv creation + venv interpreter is the Windows flow.
    venv = ("$ python -m venv .venv\n"
            "$ .venv\\Scripts\\python.exe -m showproof doctor\nok\n"
            "$ python -m showproof check claim.json "
            "--min-strength 80\nPASS 3/3 strength 86/100\nDONE\n")
    assert gaps(venv)["python_invocation_mixing"] == "ok"
    # Python forms inside written file content / prose are not
    # commands the agent ran.
    heredoc = GOOD.replace(
        "$ python3 -m showproof lint",
        "$ cat > README.md <<'EOF'\n"
        "Run it with:\npython main.py\npy -3 main.py\nEOF\n"
        "$ python3 -m showproof lint")
    assert gaps(heredoc)["python_invocation_mixing"] == "ok"
    prose = GOOD + "\nOn Windows python or py -3 would also work.\n"
    assert gaps(prose)["python_invocation_mixing"] == "ok"
