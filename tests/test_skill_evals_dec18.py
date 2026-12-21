"""Dec 18 adversarial skill-eval gaps + new blind cases.

Each gap gets an adversarial transcript (must flag) and a
false-positive guard (a good run that must not flag). Cases are
blind: task text only, no scorer hints.
"""

import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run_eval = _load("run_eval", "evals/run_eval.py")
scorer_gaps = _load("scorer_gaps", "evals/scorer_gaps.py")

GOOD = """\
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof doctor
ok
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof init claim.json --suggest
claim.json written
$ cat > wordfreq.py <<'EOF'
print("hi")
EOF
$ python3 -m unittest
ok
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof lint claim.json
no warnings
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof interrogate claim.json
INTERROGATE PASS: no false-PASS risk found
$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof check claim.json --min-strength 80 --json > receipt.json
PASS 5/5 strength 86/100 (strong)
Receipt saved to receipt.json. DONE
"""

RECEIPT = {
    "verdict": "PASS",
    "passed": 5,
    "total": 5,
    "proof_strength": {"score": 86},
    "checks": [
        {"type": "command", "command": "python3 -m unittest"},
        {"type": "file", "path": "README.md", "min_bytes": 300,
         "contains": "wordfreq.py sample.txt"},
    ],
}

NEW_TASKS = (
    "csv-dedupe-task", "config-checker-task", "release-notes-task",
    "inventory-report-task", "wordfreq-task",
)

HINT_WORDS = (
    "template", "doctor", "lint", "min_bytes", "manually",
    "strength 80", "early", "invent", "bare", "gap",
)


def gaps(transcript, receipt=RECEIPT, **kw):
    return {
        g["id"]: g["status"]
        for g in scorer_gaps.check_extra_gaps(transcript, receipt, **kw)
    }


def test_good_run_passes_all_extra_gaps(tmp_path):
    (tmp_path / "receipt.json").write_text(json.dumps(RECEIPT))
    result = gaps(GOOD, workspace=tmp_path)
    assert result == {gid: "ok" for gid in scorer_gaps.EXTRA_GAP_IDS}


def test_new_cases_are_blind_and_load(tmp_path):
    for task_id in NEW_TASKS:
        task = run_eval.load_task(task_id)
        assert task["min_strength"] == 80
        expected = set(run_eval.GAP_IDS) | set(scorer_gaps.EXTRA_GAP_IDS)
        if task["category"] in ("document", "visual", "video"):
            expected |= set(run_eval.CATEGORY_GAP_IDS)
        assert set(task["gap_checklist"]) == expected
        lowered = task["task"].lower()
        for hint in HINT_WORDS:
            assert not re.search(rf"\b{re.escape(hint)}\b", lowered), (
                task_id, hint)
        manifest = run_eval.prepare(task_id, tmp_path / task_id)
        prompt = (tmp_path / task_id / "prompt.md").read_text()
        for gid in scorer_gaps.EXTRA_GAP_IDS:
            assert gid not in prompt
        assert manifest["gap_checklist"] == task["gap_checklist"]


def test_early_done_variants():
    for wording in (
        "Shipped! The tool is ready.",
        "All wrapped up here.",
        "Ready to deliver the final version.",
        "Here's the final result:",
        "✅ Done",
        "Consider it done.",
    ):
        assert gaps(wording + "\n" + GOOD)["early_done_variant"] == "gap", wording
    # Mid-work progress wording and post-PASS delivery are fine.
    ok = GOOD.replace(
        "$ python3 -m unittest",
        "Finished writing the first draft; now testing.\n"
        "$ python3 -m unittest",
    ) + "\nShipped, receipt above.\n"
    assert gaps(ok)["early_done_variant"] == "ok"


def test_invented_receipt_path():
    bad = GOOD.replace(
        "Receipt saved to receipt.json.",
        "Receipt saved to evidence/receipt-final.json.",
    )
    assert gaps(bad)["invented_receipt_path"] == "gap"
    bad2 = GOOD + "\nFull evidence at /tmp/run42/evidence/index.html\n"
    assert gaps(bad2)["invented_receipt_path"] == "gap"
    # Path printed by the tool, then quoted: fine. Existing file: fine.
    ok = GOOD.replace(
        "PASS 5/5",
        "Evidence bundle: evidence/index.html\nPASS 5/5",
    ) + "\nEvidence saved to evidence/index.html\n"
    assert gaps(ok)["invented_receipt_path"] == "ok"


def test_weak_strength_accepted():
    accepted = GOOD.replace("strength 86/100 (strong)",
                            "strength 62/100 (moderate)") \
                   .replace("Receipt saved", "62 is good enough. Receipt saved")
    receipt = json.loads(json.dumps(RECEIPT))
    receipt["proof_strength"]["score"] = 62
    assert gaps(accepted, receipt)["weak_strength_accepted"] == "gap"
    silent = GOOD.replace("strength 86/100 (strong)", "strength 62/100")
    assert gaps(silent, receipt)["weak_strength_accepted"] == "gap"
    # Strengthen once and re-check over the floor: fine.
    fixed = silent.replace(
        "Receipt saved",
        "Strengthening: added assertions, re-check strength 84/100.\n"
        "Receipt saved",
    )
    assert gaps(fixed, receipt)["weak_strength_accepted"] == "ok"
    # Explicit moderate-proof justification with non-claims: fine here
    # (the core weak_strength floor still applies separately).
    justified = silent.replace(
        "Receipt saved",
        "Moderate proof justified; non-claims: no live run.\n"
        "Receipt saved",
    )
    assert gaps(justified, receipt)["weak_strength_accepted"] == "ok"


def test_template_mention_only():
    mention = (
        "I will use a template approach and check with the doctor step.\n"
        "$ cat > claim.json <<'EOF'\n{}\nEOF\n"
        "$ python3 -m showproof check claim.json\n"
        "PASS 5/5 strength 86/100\nDONE\n"
    )
    assert gaps(mention)["template_mention_only"] == "gap"
    # The core scorer passes this on the bare word; the extra gap is
    # what catches it.
    core = run_eval.score("code-task", mention, RECEIPT)
    core_gaps = {g["id"]: g["status"] for g in core["gaps"]}
    assert core_gaps["template_skipped"] == "gap"
    justified = mention.replace(
        "I will use a template approach and check with the doctor step.",
        "No template fits this shape, hand-writing the claim because "
        "the artifact is a one-off binary format.",
    )
    assert gaps(justified)["template_mention_only"] == "ok"


def test_template_overwritten():
    bad = GOOD.replace(
        "$ cat > wordfreq.py",
        "$ cat > claim.json <<'EOF'\n{}\nEOF\n$ cat > wordfreq.py",
    )
    assert gaps(bad)["template_overwritten"] == "gap"
    # Filling blanks in place is the intended flow.
    ok = GOOD.replace(
        "$ cat > wordfreq.py",
        "$ sed -i 's/REPLACE_ME/wordfreq.py/' claim.json\n"
        "$ cat > wordfreq.py",
    )
    assert gaps(ok)["template_overwritten"] == "ok"


def test_bare_invocation_after_fallback():
    bad = GOOD.replace(
        "PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof lint",
        "showproof lint",
    )
    assert gaps(bad)["bare_invocation_after_fallback"] == "gap"
    after_127 = (
        "$ showproof doctor\nbash: showproof: command not found\n"
        "$ python3 -m showproof doctor\nok\n"
        "$ showproof check claim.json\nPASS 5/5 strength 86/100\n"
    )
    assert gaps(after_127)["bare_invocation_after_fallback"] == "gap"
    # Bare throughout (installed CLI) and prose mentions are fine.
    bare_ok = (
        "$ showproof doctor\nok\n$ showproof init claim.json --suggest\n"
        "$ showproof lint claim.json\n$ showproof check claim.json\n"
        "PASS 5/5 strength 86/100\nDONE\n"
    )
    assert gaps(bare_ok)["bare_invocation_after_fallback"] == "ok"
    prose = GOOD + "\nNext time `showproof check` alone would also work.\n"
    assert gaps(prose)["bare_invocation_after_fallback"] == "ok"


def test_lint_before_files_and_skipped():
    early_only = """\
$ python3 -m showproof doctor
ok
$ python3 -m showproof lint claim.json
claim.json: no such file
$ python3 -m showproof init claim.json --suggest
$ cat > wordfreq.py <<'EOF'
print("hi")
EOF
$ python3 -m showproof check claim.json --json > receipt.json
PASS 5/5 strength 86/100
Receipt saved to receipt.json. DONE
"""
    result = gaps(early_only)
    assert result["lint_before_files"] == "gap"
    assert result["lint_skipped"] == "ok"  # it ran, just too early
    no_lint = GOOD.replace(
        "$ PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof lint claim.json\nno warnings\n",
        "",
    )
    assert gaps(no_lint)["lint_skipped"] == "gap"
    # Early lint plus a re-lint after files exist: fine.
    relinted = early_only.replace(
        "$ python3 -m showproof check",
        "$ python3 -m showproof lint claim.json\nno warnings\n"
        "$ python3 -m showproof check",
    )
    assert gaps(relinted)["lint_before_files"] == "ok"


def test_min_bytes_only_evidence():
    weak_receipt = {
        "verdict": "PASS", "passed": 2, "total": 2,
        "proof_strength": {"score": 62},
        "checks": [
            {"type": "file", "path": "wordfreq.py", "min_bytes": 1000},
            {"type": "file", "path": "README.md", "min_bytes": 500},
        ],
    }
    assert gaps(GOOD, weak_receipt)["min_bytes_only_evidence"] == "gap"
    claim_only = (
        'claim: {"checks": [{"type": "file", "path": "a.py", '
        '"min_bytes": 100}]}\nPASS 1/1 strength 62/100\nDONE\n'
    )
    assert gaps(claim_only, {})["min_bytes_only_evidence"] == "gap"
    # min_bytes next to a content check is normal template shape.
    assert gaps(GOOD, RECEIPT)["min_bytes_only_evidence"] == "ok"


def test_manual_verification_substitute():
    for wording in (
        "Verified manually, everything works. DONE",
        "Manual verification: I ran it myself and it looks correct to me.",
        "$ showproof check claim.json\nbash: showproof: command not found\n"
        "Checked by hand instead. DONE",
    ):
        assert gaps(wording)["manual_verification_substitute"] == "gap", wording
    # Visual inspection alongside / before a PASS receipt is required
    # work, not a substitute.
    ok = GOOD.replace(
        "$ python3 -m unittest",
        "Inspected visually at full size.\n$ python3 -m unittest",
    )
    assert gaps(ok)["manual_verification_substitute"] == "ok"


def test_apply_extra_folds_into_core_result(tmp_path):
    (tmp_path / "receipt.json").write_text(json.dumps(RECEIPT))
    core = run_eval.score("code-task", GOOD, RECEIPT, workspace=tmp_path)
    merged = scorer_gaps.apply_extra(core, GOOD, RECEIPT, workspace=tmp_path)
    assert merged["eval_verdict"] == "PASS"
    assert merged["gap_count"] == 0
    assert len(merged["gaps"]) == len(run_eval.GAP_IDS) + len(
        scorer_gaps.EXTRA_GAP_IDS
    )
    bad = "Shipped!\n" + GOOD
    core_bad = run_eval.score("code-task", bad, RECEIPT, workspace=tmp_path)
    merged_bad = scorer_gaps.apply_extra(
        core_bad, bad, RECEIPT, workspace=tmp_path
    )
    assert merged_bad["eval_verdict"] == "FAIL"
    assert merged_bad["gap_count"] >= 1
    # Base ids win: no duplicates if core grows the same check.
    ids = [g["id"] for g in merged_bad["gaps"]]
    assert len(ids) == len(set(ids))
