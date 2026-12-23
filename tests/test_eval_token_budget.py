"""Eval token+quality gate: scorer usage recording + budgets.

Usage is recorded beside the verdict and never traded against
it; token_budget.py fails on over-budget/missing skill text and
on a receipt sample that stops being a strong PASS.
"""

import importlib.util
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run_eval = _load("run_eval", ROOT / "evals" / "run_eval.py")
token_budget = _load(
    "token_budget", ROOT / "evals" / "token_budget.py")

SKILL_DIR = ROOT / "skills" / "showproof"
RECEIPT = {
    "verdict": "PASS",
    "passed": 4,
    "total": 4,
    "proof_strength": {"score": 83, "grade": "strong"},
    "checks": [{"name": "tests", "status": "pass"}],
}
TRANSCRIPT = (
    "$ showproof doctor\nok\n"
    "$ showproof init claim.json --suggest\nwritten\n"
    "$ showproof check claim.json --min-strength 80\n"
    "PASS 4/4 strength 83/100\nDONE\n"
)


def test_prepare_manifest_records_core_and_recipe(tmp_path):
    manifest = run_eval.prepare("code-task", tmp_path / "bundle")
    core = len((SKILL_DIR / "SKILL.md").read_bytes())
    recipe = len((SKILL_DIR / "recipes" / "code.md").read_bytes())
    assert manifest["core_bytes"] == core
    assert manifest["skill_bytes"] == core
    assert manifest["recipe"] == "code.md"
    assert manifest["recipe_bytes"] == recipe
    assert manifest["loaded_prompt_bytes"] == (
        manifest["prompt_bytes"] + recipe)
    assert manifest["loaded_est_tokens"] == (
        manifest["loaded_prompt_bytes"] + 3) // 4
    assert manifest["core_est_tokens"] == (core + 3) // 4


def test_recipe_routing_by_category():
    assert run_eval.recipe_name_for({"category": "code"}) == "code.md"
    assert run_eval.recipe_name_for(
        {"category": "data"}) == "document.md"
    assert run_eval.recipe_name_for(
        {"category": "document"}) == "document.md"
    assert run_eval.recipe_name_for(
        {"category": "visual"}) == "visual.md"
    assert run_eval.recipe_name_for(
        {"category": "video"}) == "video.md"
    # A task spec may name its recipe explicitly.
    assert run_eval.recipe_name_for(
        {"category": "code", "recipe": "checks.md"}) == "checks.md"
    for path in sorted((ROOT / "evals" / "tasks").glob("*.json")):
        task = json.loads(path.read_text())
        usage = run_eval.prompt_usage(task)
        assert usage["recipe_bytes"] is not None, task["id"]
        assert usage["loaded_prompt_bytes"] == (
            usage["prompt_bytes"] + usage["recipe_bytes"])


def test_score_records_usage_receipt_and_strength():
    result = run_eval.score("code-task", TRANSCRIPT, RECEIPT)
    usage = result["usage"]
    assert usage["core_bytes"] == len(
        (SKILL_DIR / "SKILL.md").read_bytes())
    assert usage["recipe"] == "code.md"
    assert usage["loaded_prompt_bytes"] == (
        usage["prompt_bytes"] + usage["recipe_bytes"])
    assert usage["loaded_est_tokens"] > usage["prompt_est_tokens"]
    # No file size given: canonical JSON, labelled as such.
    assert usage["receipt_bytes_source"] == "canonical-json"
    assert usage["receipt_bytes"] == len(
        json.dumps(RECEIPT, sort_keys=True).encode())
    assert usage["receipt_est_tokens"] == (
        usage["receipt_bytes"] + 3) // 4
    assert usage["transcript_bytes"] == len(TRANSCRIPT.encode())
    assert usage["strength"] == 83
    assert usage["min_strength"] == 80


def test_score_receipt_bytes_from_file(tmp_path):
    receipt_path = tmp_path / "receipt.json"
    receipt_path.write_text(json.dumps(RECEIPT, indent=2) + "\n")
    result = run_eval.score(
        "code-task", TRANSCRIPT, RECEIPT,
        receipt_bytes=len(receipt_path.read_bytes()))
    assert result["usage"]["receipt_bytes_source"] == "file"
    assert result["usage"]["receipt_bytes"] == len(
        receipt_path.read_bytes())


def test_usage_never_trades_against_quality():
    # A cheap run with weak strength still fails; usage recording
    # does not soften the floor.
    weak = json.loads(json.dumps(RECEIPT))
    weak["proof_strength"]["score"] = 40
    result = run_eval.score("code-task", TRANSCRIPT, weak)
    assert result["eval_verdict"] == "FAIL"
    assert result["usage"]["strength"] == 40


def test_token_budget_passes_at_baseline():
    report = token_budget.measure()
    assert report["ok"], report["failures"]
    items = {i["name"]: i for i in report["items"]}
    # Dec 22 route-skill: core 10609 -> 8890 (conditional
    # doctor/init, lint+interrogate one pre-check stage,
    # token-saver default); recipes 74774 -> 74633, then the
    # Dec 22 own-checks merge added the anchor rule to
    # checks.md (+1374, new content): recipes -> 76007;
    # Dec 22 lint-trap: core 8890 -> 8898, recipes -> 75990; costfix core -> 8876;
    # r3 merge (sequence slots + anchor + costfix): core 8997, recipes 84099
    # (warnings-not-a-gate, paid by trims); Dec 22 r3:
    # core -> 8997 (lock-inputs provided-input rule, +117); Dec 22 sweep:
    # document example pins its provided input (+189) so the
    # example lints clean under the provided-input guard;
    # Dec 22 r3 merge: core lock-inputs + requirements +
    # prove lines, checks recipe coverage rule, workflow/
    # commands prove route, receipts carry requirements.
    assert items["core"]["bytes"] == 4639
    assert items["core"]["budget"] == 4639
    assert items["recipes_total"]["bytes"] == 85490
    assert items["recipes_total"]["budget"] == 85490
    # Saver measures real saver stdout (75), not compact+path.
    assert items["receipt_saver_stdout"]["bytes"] == 75
    assert items["receipt_compact_stdout"]["bytes"] == 135
    assert items["receipt_compact_json"]["bytes"] <= 518
    assert items["receipt_fail_compact"]["bytes"] == 275
    assert items["receipt_fail_saver"]["bytes"] == 229
    # Dec 21 weak-model loop: next-step lines paid for by
    # trimming repeated warning prose (5306 -> 5270). Dec 22
    # anchor: placeholder errors already name the fix, so the
    # weak warning stops repeating generic suggestions beside
    # them (5270 -> 4373).
    assert items["lint_templates_total"]["bytes"] == 4368
    assert items["templates_total"]["bytes"] == 17319
    assert items["templates_total"]["bytes"] == sum(
        i["bytes"] for n, i in items.items()
        if n.startswith("template:"))
    assert len(report["tasks"]) == 12
    for task in report["tasks"]:
        assert task["loaded_prompt_bytes"] == (
            task["prompt_bytes"] + task["recipe_bytes"])
        assert task["loaded_prompt_bytes"] <= task["loaded_budget"]


def test_receipt_sample_is_strong_pass():
    sample = token_budget.receipt_sample()
    assert sample["verdict"] == "PASS"
    assert sample["passed"] == sample["total"] == 5
    assert sample["strength"] >= 80
    assert sample["compact_shows_strength"]
    assert sample["compact_shows_non_claims"]
    # Saver/compact are repetition cuts of the plain receipt.
    assert sample["sizes"]["receipt_saver_stdout"] < \
        sample["sizes"]["receipt_terminal_plain"]
    assert sample["sizes"]["receipt_compact_json"] < \
        sample["sizes"]["receipt_terminal_plain"]


def test_token_budget_fails_when_over():
    budgets = dict(token_budget.BUDGETS, core=100)
    report = token_budget.measure(budgets=budgets)
    assert not report["ok"]
    assert any(f.startswith("core:") and "over budget" in f
               for f in report["failures"])
    # Loaded prompts inherit the core cap, so they fail too.
    assert any(f.startswith("loaded:") for f in report["failures"])


def test_token_budget_fails_on_missing_recipe(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "skills", root / "skills")
    shutil.copytree(ROOT / "evals", root / "evals")
    shutil.copytree(ROOT / "src", root / "src")
    (root / "skills" / "showproof" / "recipes"
     / "code.md").unlink()
    report = token_budget.measure(root=root)
    assert not report["ok"]
    assert any("recipe:code.md: missing" in f
               for f in report["failures"])
    assert any("recipes_total: missing" in f
               for f in report["failures"])


def test_token_budget_fails_on_grown_core(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "skills", root / "skills")
    shutil.copytree(ROOT / "evals", root / "evals")
    shutil.copytree(ROOT / "src", root / "src")
    core = root / "skills" / "showproof" / "SKILL.md"
    core.write_bytes(core.read_bytes() + b"\n" + b"x" * 500)
    report = token_budget.measure(root=root)
    assert not report["ok"]
    assert any(f.startswith("core:") for f in report["failures"])


def test_token_budget_cli_exit_codes(capsys):
    assert token_budget.main([]) == 0
    out = capsys.readouterr().out
    assert "token budget: PASS" in out
    assert "core" in out and "4639" in out
    assert token_budget.main(["--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert report["receipt_sample"]["strength"] >= 80
