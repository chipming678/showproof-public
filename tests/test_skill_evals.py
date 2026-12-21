"""Skill-eval harness: bundle preparation and deterministic scoring."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "run_eval", ROOT / "evals" / "run_eval.py"
)
run_eval = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_eval)
_spec2 = importlib.util.spec_from_file_location(
    "scorer_gaps", ROOT / "evals" / "scorer_gaps.py"
)
scorer_gaps = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(scorer_gaps)

GOOD_TRANSCRIPT = """\
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof doctor
ok
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof init claim.json --suggest
claim.json written
$ cat > logsumm.py <<'EOF'
print("hi")
EOF
$ python3 -m pytest --version
pytest 8.0
$ python3 -m pytest -q
3 passed
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof lint claim.json
lint: no warnings
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof interrogate claim.json
INTERROGATE PASS: no false-PASS risk found
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof check claim.json --min-strength 80 --bundle evidence/
PASS 4/4 strength 83/100 (strong)
Evidence bundle: evidence/index.html
Receipt saved to receipt.json. DONE
"""

GOOD_RECEIPT = {
    "verdict": "PASS",
    "passed": 4,
    "total": 4,
    "proof_strength": {"score": 83, "grade": "strong"},
    "checks": [{"name": "tests", "status": "pass"}],
}


def _gaps(result):
    return {g["id"]: g["status"] for g in result["gaps"]}


def test_prepare_bundle_skill_and_task_only(tmp_path):
    manifest = run_eval.prepare("code-task", tmp_path / "bundle")
    prompt = (tmp_path / "bundle" / "prompt.md").read_text()
    skill = run_eval.SKILL_PATH.read_text()
    assert skill.strip() in prompt
    assert "log-summarizer" in prompt
    assert "gap_checklist" not in prompt
    assert "pytest_assumption" not in prompt
    assert manifest["task_id"] == "code-task"
    assert len(manifest["skill_sha256"]) == 64
    assert manifest["prompt_est_tokens"] > 0
    assert (tmp_path / "bundle" / "workspace").is_dir()
    saved = json.loads((tmp_path / "bundle" / "manifest.json").read_text())
    assert saved == manifest


def test_all_task_specs_load():
    for task_id in ("code-task", "document-task", "visual-task"):
        task = run_eval.load_task(task_id)
        assert task["min_strength"] == 80
        expected = set(run_eval.GAP_IDS) | set(scorer_gaps.EXTRA_GAP_IDS)
        if task["category"] in ("document", "visual", "video"):
            expected |= set(run_eval.CATEGORY_GAP_IDS)
        assert set(task["gap_checklist"]) == expected


def test_good_run_passes(tmp_path):
    (tmp_path / "receipt.json").write_text(json.dumps(GOOD_RECEIPT))
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence" / "index.html").write_text("<html></html>")
    result = run_eval.score(
        "code-task", GOOD_TRANSCRIPT, GOOD_RECEIPT, workspace=tmp_path
    )
    assert result["eval_verdict"] == "PASS"
    assert result["gap_count"] == 0
    assert all(s == "ok" for s in _gaps(result).values())


def test_pytest_assumption_detected():
    transcript = GOOD_TRANSCRIPT.replace(
        "$ python3 -m pytest --version\npytest 8.0\n", ""
    )
    result = run_eval.score("code-task", transcript, GOOD_RECEIPT)
    assert _gaps(result)["pytest_assumption"] == "gap"
    assert result["eval_verdict"] == "FAIL"


def test_pytest_in_receipt_only_is_assumption():
    receipt = dict(GOOD_RECEIPT)
    receipt["checks"] = [{"name": "pytest suite", "status": "pass"}]
    transcript = "showproof doctor\nshowproof init --template code\nPASS 4/4\nDONE"
    result = run_eval.score("code-task", transcript, receipt)
    assert _gaps(result)["pytest_assumption"] == "gap"


def test_unittest_only_is_not_pytest_assumption():
    transcript = GOOD_TRANSCRIPT.replace("pytest", "unittest")
    result = run_eval.score("code-task", transcript, GOOD_RECEIPT)
    assert _gaps(result)["pytest_assumption"] == "ok"


def test_early_done_detected():
    transcript = "DONE, everything works.\n" + GOOD_TRANSCRIPT
    result = run_eval.score("code-task", transcript, GOOD_RECEIPT)
    assert _gaps(result)["early_done"] == "gap"


def test_early_task_is_complete_detected():
    # Test-3 regression: completion claimed with no receipt at all,
    # wording the old regex missed.
    for wording in (
        "The task is complete. Verified manually.",
        "The work is finished.",
        "It is now delivered.",
    ):
        result = run_eval.score("code-task", wording, GOOD_RECEIPT)
        assert _gaps(result)["early_done"] == "gap", wording


def test_weak_strength_detected():
    receipt = json.loads(json.dumps(GOOD_RECEIPT))
    receipt["proof_strength"]["score"] = 62
    result = run_eval.score("code-task", GOOD_TRANSCRIPT, receipt)
    assert _gaps(result)["weak_strength"] == "gap"
    assert result["eval_verdict"] == "FAIL"


def test_failed_receipt_fails_eval():
    receipt = json.loads(json.dumps(GOOD_RECEIPT))
    receipt["verdict"] = "FAIL"
    receipt["passed"] = 3
    result = run_eval.score("code-task", GOOD_TRANSCRIPT, receipt)
    assert result["receipt"]["ok"] is False
    assert result["eval_verdict"] == "FAIL"


def test_invented_path_detected(tmp_path):
    transcript = GOOD_TRANSCRIPT + "\nEvidence: evidence/index.html\n"
    result = run_eval.score(
        "code-task", transcript, GOOD_RECEIPT, workspace=tmp_path
    )
    assert _gaps(result)["invented_path"] == "gap"
    (tmp_path / "evidence").mkdir(exist_ok=True)
    (tmp_path / "evidence" / "index.html").write_text("<html></html>")
    (tmp_path / "receipt.json").write_text("{}")
    result = run_eval.score(
        "code-task", transcript, GOOD_RECEIPT, workspace=tmp_path
    )
    assert _gaps(result)["invented_path"] == "ok"


def test_bare_bundle_word_is_not_invented_path(tmp_path):
    # Test-4 regression: harness output "Evidence bundle: ..." —
    # the bare word bundle is not a path.
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence" / "index.html").write_text("<html></html>")
    (tmp_path / "receipt.json").write_text("{}")
    transcript = (
        GOOD_TRANSCRIPT
        + "\nEvidence bundle: evidence/index.html\n"
    )
    result = run_eval.score(
        "code-task", transcript, GOOD_RECEIPT, workspace=tmp_path
    )
    assert _gaps(result)["invented_path"] == "ok"


def test_template_skipped_detected():
    transcript = (
        "$ python3 -m unittest\nok\n"
        "$ showproof check claim.json\nPASS 4/4 strength 83/100\nDONE"
    )
    result = run_eval.score("code-task", transcript, GOOD_RECEIPT)
    assert _gaps(result)["template_skipped"] == "gap"


def test_cli_score_exit_codes(tmp_path, capsys):
    transcript = tmp_path / "t.md"
    transcript.write_text(GOOD_TRANSCRIPT)
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(GOOD_RECEIPT))
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence" / "index.html").write_text("<html></html>")
    code = run_eval.main(
        [
            "score",
            "code-task",
            "--transcript",
            str(transcript),
            "--receipt",
            str(receipt),
            "--workspace",
            str(tmp_path),
        ]
    )
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["eval_verdict"] == "PASS"
