#!/usr/bin/env python3
"""Deterministic token-budget gate for the skill's loaded text.

Measures, with no model and no network, the bytes an agent pays
for showproof: the core skill, every recipe (and the total), the
starter templates as `init` writes them, the per-task loaded
prompt (core bundle + the one routed recipe, via run_eval), and
fixed receipt samples (strong PASS, strong FAIL, weak gated FAIL,
duplicate failures) in plain / compact / token-saver /
compact-JSON renderings, plus lint output for every starter
template, a weak claim, and a clean claim. Each item is compared
with a budget; anything over budget, missing, or a sample that
stops carrying its verdict/counts/strength/evidence/non-claims/
next step fails the gate (exit 1).

Budgets are a ratchet anchored after the Dec 20 token swarm
(core 10647, recipes total 73833; pre-swarm core 11962, recipes
92419) and tightened by the claim/receipt trim (templates
12599 -> 11887, template lint 7740 -> 5306, duplicate-failure
compact JSON 648 -> 348; the saver budget now measures real
saver stdout -- compact_verdict(saver=True) + receipt path, 75
-- not plain compact + path, 179). Shrinking is free; growing
means deliberately raising a budget here in the same change that
justifies it. Token saving comes from repetition only -- this
gate never rewards dropping a check, a non-claim, or strength:
the PASS sample must stay PASS at strength >= 80, and every
trimmed rendering must still show verdict, counts, strength,
failure evidence, non-claims (inline in compact, via the full
receipt path in saver), and the next step (next: token / fix
line), or the gate fails however small it got.

  python3 evals/token_budget.py          # table, exit 0/1
  python3 evals/token_budget.py --json   # machine-readable
"""

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Ratchet budgets in bytes (post Dec 20 token swarm). Per-recipe budgets
# stop bloat moving between recipes; the total stops it growing
# overall; loaded-prompt budgets price what one task actually
# loads (core bundle + one routed recipe).
BUDGETS = {
    "core": 4639,  # claude4 skill cut: 7 plain steps, logic in prove/recipes
    "recipe:checks.md": 11462,  # Dec 22 requirements coverage rule
    "recipe:code.md": 8253,  # Dec 23 pinned test file in example (+83, Mack v12)
    "recipe:commands.md": 4397,  # Dec 22 prove + light routes (measured)
    "recipe:document.md": 12138,  # Dec 22 r3-12 sequence slots (document+data examples)
    "recipe:failure-recovery.md": 10473,
    "recipe:video.md": 8030,
    "recipe:visual.md": 11484,
    "recipe:workflow.md": 19258,  # claude4: +edge cases moved from core
    "recipes_total": 85490,  # claude4 edge cases + Mack pinned-test example
    "template:code": 3250,  # Dec 23 sha256 pin slot on test check
    "template:video": 2328,
    "template:web": 2634,
    "template:api": 2906,  # Dec 23 pinned test-file check
    "template:document": 2912,
    "template:data": 3289,
    "templates_total": 17319,  # Dec 23 pin slots
    # Receipt samples below, ratcheted at measured size. Saver
    # stdout is the real saver rendering (non-claims live in
    # the full receipt it points at) + the receipt-path line.
    "receipt_terminal_plain": 916,  # +requirements-not-declared line/non-claim
    "receipt_compact_stdout": 141,
    "receipt_saver_stdout": 75,
    "receipt_compact_json": 518,  # +requirements block (measured r3 merge)
    "receipt_fail_terminal": 704,  # +requirements line
    "receipt_fail_compact": 275,
    "receipt_fail_saver": 229,
    "receipt_fail_compact_json": 891,  # +requirements block (measured)
    "receipt_weak_fail_compact": 184,
    "receipt_weak_fail_saver": 138,
    "receipt_dup_fail_terminal": 536,  # +requirements line
    "receipt_dup_fail_compact_json": 568,  # +requirements block (measured)
    # Lint text: every fresh template (grouped REPLACE_ME
    # errors), a weak claim, and the clean strong sample.
    "lint_templates_total": 4368,  # anchor: no repeated generic suggestions
    "lint_weak": 1023,  # Dec 22 lint-trap next line
    "lint_clean": 129,
}

# Loaded prompt = prepared bundle (core+protocol+task) + routed
# recipe. Budgets are set per task from the same baseline; they
# are filled in measure() from BUDGETS via the core/recipe caps
# plus the fixed protocol+task text, so a task-text edit that
# grows the bundle is visible but the skill text is what is
# ratcheted. See _loaded_budget().

# Fixed receipt sample: a strong PASS (strength 91, gate 80) with
# fixed durations, rendered through the real report functions.
# Deterministic: no clock, no filesystem, no command runs. The
# env fingerprint in compact JSON is fixed-length, so its size
# does not vary by machine.
SAMPLE_CLAIM = {
    "task": "log tool",
    # Runner anchor: test files pinned (input_lock), else cap 79.
    "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                   "manifest_sha256": "b" * 64,
                   "inputs": ["tests/test_tool.py"]},
    "claim": "tool summarizes logs; README matches sample",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "tool", "path": "tool.py",
         "min_bytes": 2000, "contains": "def summarize_log(path):",
         "sha256": "a" * 64},
        {"type": "command", "name": "tests",
         "command": "python3 -m unittest discover -s tests -v",
         "expect_exit": 0, "stdout_contains": "Ran 12 tests",
         "min_tests_passed": 12},
        {"type": "command", "name": "example",
         "command": "python3 tool.py sample.log",
         "expect_exit": 0, "stdout_contains": "errors: 3"},
        {"type": "text", "name": "readme", "path": "README.md",
         "min_length": 2000, "contains": "errors: 3",
         "consistent_values": [
             {"files": ["README.md", "sample.log"],
              "pattern": "errors: (\\d+)"}]},
        {"type": "file", "name": "sample", "path": "sample.log",
         "min_bytes": 200, "contains": "ERROR disk full"},
    ],
}
SAMPLE_RESULTS = [
    {"type": c["type"], "name": c["name"], "status": "pass",
     "detail": "evidence verified", "duration_seconds": 0.001,
     "evidence": {}}
    for c in SAMPLE_CLAIM["checks"]
]
SAMPLE_MIN_STRENGTH = 80

# Same claim, two failures with evidence paths: the FAIL
# rendering must keep both failure details + evidence.
FAIL_RESULTS = [dict(r, evidence=dict(r["evidence"]))
                for r in SAMPLE_RESULTS]
FAIL_RESULTS[1].update(
    status="fail",
    detail="command exited 1 (expected 0); "
           "stdout missing 'Ran 12 tests'",
    evidence={"path": "tests/test_tool.py", "sha256": "b" * 64})
FAIL_RESULTS[3].update(
    status="fail",
    detail="README.md does not contain 'errors: 3'",
    evidence={"path": "README.md", "sha256": "c" * 64})

# Weak gated FAIL: carries gate + next: coach token.
WEAK_CLAIM = {"task": "x", "claim": "y", "checks": [
    {"type": "file", "name": "f", "path": "a.txt"}]}
WEAK_FAIL_RESULTS = [
    {"type": "file", "name": "f", "status": "fail",
     "detail": "missing: a.txt", "duration_seconds": 0.001,
     "evidence": {"path": "a.txt"}}]

# Five identical failures: dedupe must keep the count.
DUP_FAIL_RESULTS = [
    {"type": "file", "name": "same", "status": "fail",
     "detail": "missing file", "duration_seconds": 0,
     "evidence": {}} for _ in range(5)]


def _load_run_eval(root):
    spec = importlib.util.spec_from_file_location(
        "run_eval", Path(root) / "evals" / "run_eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _import_src(root, name):
    src = str(Path(root) / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    return importlib.import_module(name)


def _item(name, num_bytes, budget):
    return {
        "name": name,
        "bytes": num_bytes,
        "est_tokens": (
            (num_bytes + 3) // 4 if num_bytes is not None else None),
        "budget": budget,
        "over_by": (
            num_bytes - budget
            if num_bytes is not None and budget is not None
            and num_bytes > budget else 0),
        "ok": num_bytes is not None
        and (budget is None or num_bytes <= budget),
    }


def _file_bytes(path):
    path = Path(path)
    return len(path.read_bytes()) if path.is_file() else None


def _render(report, claim, results, min_strength=None):
    """All receipt renderings of one sample + parsed payload."""
    plain = report.terminal_verdict(
        claim, results, min_strength=min_strength) + "\n"
    compact = report.compact_verdict(
        claim, results, min_strength=min_strength) + "\n"
    saver = report.compact_verdict(
        claim, results, min_strength=min_strength,
        saver=True) + "\nFull receipt: .showproof/receipt.json\n"
    payload = report.compact_summary(
        claim, results, min_strength=min_strength)
    compact_json = json.dumps(payload, sort_keys=True) + "\n"
    return {"plain": plain, "compact": compact, "saver": saver,
            "payload": payload, "compact_json": compact_json}


def _bytes(text):
    return len(text.encode("utf-8"))


def receipt_sample(root=ROOT):
    """Render the fixed samples; return sizes + quality facts.

    Quality facts are adversarial: a trimmed rendering that
    drops verdict, counts, strength, failure evidence,
    non-claims, or the next step fails the gate at any size.
    Saver stdout omits the non-claim tail by design -- it is
    verbatim in the full receipt saver points at -- so saver
    must carry that path instead.
    """
    report = _import_src(root, "showproof.report")
    ok = _render(report, SAMPLE_CLAIM, SAMPLE_RESULTS,
                 SAMPLE_MIN_STRENGTH)
    fail = _render(report, SAMPLE_CLAIM, FAIL_RESULTS,
                   SAMPLE_MIN_STRENGTH)
    weak = _render(report, WEAK_CLAIM, WEAK_FAIL_RESULTS,
                   SAMPLE_MIN_STRENGTH)
    dup = _render(report, WEAK_CLAIM, DUP_FAIL_RESULTS)
    payload = ok["payload"]
    strength = (payload.get("proof_strength") or {}).get("score")

    # Lint samples through the real lint path.
    templates = _import_src(root, "showproof.templates")
    claim_mod = _import_src(root, "showproof.claim")
    explain = _import_src(root, "showproof.explain")

    def lint_bytes(claim_dict):
        claim = claim_mod.Claim(
            task=claim_dict.get("task", ""),
            claim=claim_dict.get("claim", ""),
            checks=claim_dict.get("checks", []),
            max_age_seconds=claim_dict.get("max_age_seconds"),
            input_lock=claim_dict.get("input_lock"))
        warnings = explain.lint_claim(claim)
        text = explain.lint_text(claim, warnings) + "\n"
        return _bytes(text), text, warnings

    lint_template_sizes = {}
    lint_template_texts = {}
    for name in templates.TEMPLATE_NAMES:
        size, text, _w = lint_bytes(templates.get_template(name))
        lint_template_sizes[name] = size
        lint_template_texts[name] = text
    lint_weak_size, lint_weak_text, _w = lint_bytes(WEAK_CLAIM)
    lint_clean_size, lint_clean_text, _w = lint_bytes(SAMPLE_CLAIM)

    fail_payload = fail["payload"]
    dup_rows = dup["payload"].get("failed") or []
    quality = {
        # PASS compact/saver: verdict, counts, strength,
        # non-claims (compact) / receipt path (saver).
        "compact_shows_strength": (
            isinstance(strength, (int, float))
            and f"strength {strength}/100" in ok["compact"]),
        "compact_shows_non_claims": (
            "does not prove:" in ok["compact"]),
        "saver_shows_verdict_counts_strength": (
            ok["saver"].startswith(
                f"PASS {payload.get('passed')}/"
                f"{payload.get('total')} strength "
                f"{strength}/100")),
        "saver_shows_receipt_path": (
            "Full receipt: .showproof/receipt.json"
            in ok["saver"]),
        # FAIL compact/saver/JSON: verdict, counts, strength,
        # both failures with detail + evidence, non-claims.
        "fail_compact_complete": all(
            part in fail["compact"] for part in (
                "FAIL 3/5", f"strength {strength}/100",
                "does not prove:", "[FAIL] tests:",
                "stdout missing 'Ran 12 tests'",
                "[tests/test_tool.py]", "[FAIL] readme:",
                "README.md does not contain 'errors: 3'")),
        "fail_saver_complete": all(
            part in fail["saver"] for part in (
                "FAIL 3/5", f"strength {strength}/100",
                "[FAIL] tests:", "[tests/test_tool.py]",
                "[FAIL] readme:",
                "Full receipt: .showproof/receipt.json")),
        "fail_json_complete": (
            fail_payload.get("verdict") == "FAIL"
            and fail_payload.get("passed") == 3
            and fail_payload.get("total") == 5
            and bool(fail_payload.get("non_claims_short"))
            and [r.get("name") for r
                 in fail_payload.get("failed") or []]
            == ["tests", "readme"]
            and all(r.get("evidence_refs")
                    for r in fail_payload["failed"])),
        "fail_terminal_next_step": (
            "Not done. Fix the failing checks"
            in fail["plain"]),
        # Weak gated FAIL: gate + next-step coach token in
        # both compact and saver.
        "weak_next_step": (
            "gate 80 not met" in weak["compact"]
            and "next:" in weak["compact"]
            and "next:" in weak["saver"]
            and "does not prove:" in weak["compact"]),
        # Duplicate failures: one row/line, count kept, and
        # sum(count) reconciles with passed/total.
        "dup_count_kept": (
            len(dup_rows) == 1
            and dup_rows[0].get("count") == 5
            and dup["payload"].get("passed") == 0
            and dup["payload"].get("total") == 5
            and "(x5)" in dup["compact"]
            and "(x5)" in dup["plain"]),
        # Lint: template errors + strength survive grouping;
        # weak warnings and clean verdict survive.
        "lint_templates_complete": all(
            "error(s)" in text and "REPLACE_ME" in text
            and "Proof strength:" in text
            and "all " in text and " checks:" in text
            for text in lint_template_texts.values()),
        "lint_weak_complete": (
            "warning(s)" in lint_weak_text
            and "Proof strength:" in lint_weak_text
            and "next:" in lint_weak_text),
        "lint_clean_complete": (
            "no warnings" in lint_clean_text
            and "Proof strength:" in lint_clean_text),
    }
    return {
        "verdict": payload.get("verdict"),
        "passed": payload.get("passed"),
        "total": payload.get("total"),
        "strength": strength,
        "min_strength": SAMPLE_MIN_STRENGTH,
        "compact_shows_strength":
            quality["compact_shows_strength"],
        "compact_shows_non_claims":
            quality["compact_shows_non_claims"],
        "quality": quality,
        "lint_template_sizes": lint_template_sizes,
        "sizes": {
            "receipt_terminal_plain": _bytes(ok["plain"]),
            "receipt_compact_stdout": _bytes(ok["compact"]),
            "receipt_saver_stdout": _bytes(ok["saver"]),
            "receipt_compact_json": _bytes(ok["compact_json"]),
            "receipt_fail_terminal": _bytes(fail["plain"]),
            "receipt_fail_compact": _bytes(fail["compact"]),
            "receipt_fail_saver": _bytes(fail["saver"]),
            "receipt_fail_compact_json":
                _bytes(fail["compact_json"]),
            "receipt_weak_fail_compact": _bytes(weak["compact"]),
            "receipt_weak_fail_saver": _bytes(weak["saver"]),
            "receipt_dup_fail_terminal": _bytes(dup["plain"]),
            "receipt_dup_fail_compact_json":
                _bytes(dup["compact_json"]),
            "lint_templates_total":
                sum(lint_template_sizes.values()),
            "lint_weak": lint_weak_size,
            "lint_clean": lint_clean_size,
        },
    }

def measure(root=ROOT, budgets=None):
    """Measure everything under root against budgets.

    Returns a report dict; report["ok"] is the gate verdict and
    report["failures"] names every over-budget/missing item and
    every receipt-sample quality failure.
    """
    root = Path(root)
    budgets = dict(BUDGETS if budgets is None else budgets)
    items = []

    skill_dir = root / "skills" / "showproof"
    items.append(_item(
        "core", _file_bytes(skill_dir / "SKILL.md"),
        budgets.get("core")))

    recipes_dir = skill_dir / "recipes"
    recipe_names = sorted(
        {k.split(":", 1)[1] for k in budgets
         if k.startswith("recipe:")}
        | {p.name for p in recipes_dir.glob("*.md")}
    ) if recipes_dir.is_dir() else sorted(
        k.split(":", 1)[1] for k in budgets
        if k.startswith("recipe:"))
    recipes_total = 0
    recipes_missing = False
    for name in recipe_names:
        size = _file_bytes(recipes_dir / name)
        if size is None:
            recipes_missing = True
        else:
            recipes_total += size
        items.append(_item(
            f"recipe:{name}", size, budgets.get(f"recipe:{name}")))
    items.append(_item(
        "recipes_total",
        None if recipes_missing else recipes_total,
        budgets.get("recipes_total")))

    # Templates as init writes them (indent=2 JSON + newline).
    try:
        templates = _import_src(root, "showproof.templates")
        template_sizes = {
            name: len((json.dumps(
                templates.get_template(name), indent=2)
                + "\n").encode("utf-8"))
            for name in templates.TEMPLATE_NAMES
        }
    except Exception as exc:  # broken src is a gate failure
        template_sizes = {}
        items.append(_item(f"templates_import:{exc}", None, None))
    for name in sorted(template_sizes):
        items.append(_item(
            f"template:{name}", template_sizes[name],
            budgets.get(f"template:{name}")))
    if template_sizes:
        items.append(_item(
            "templates_total", sum(template_sizes.values()),
            budgets.get("templates_total")))

    # Per-task loaded prompt (core bundle + routed recipe). The
    # budget prices the skill text at its caps plus this task's
    # fixed protocol/task overhead, measured from the bundle with
    # the core swapped for its budget.
    tasks = []
    try:
        run_eval = _load_run_eval(root)
        for path in sorted(
                (root / "evals" / "tasks").glob("*.json")):
            task = json.loads(path.read_text(encoding="utf-8"))
            usage = run_eval.prompt_usage(
                task,
                skill_path=skill_dir / "SKILL.md",
                recipes_dir=recipes_dir)
            overhead = usage["prompt_bytes"] - usage["core_bytes"]
            recipe_budget = budgets.get(
                f"recipe:{usage['recipe']}", usage["recipe_bytes"])
            loaded_budget = None
            if budgets.get("core") is not None \
                    and recipe_budget is not None:
                loaded_budget = (
                    budgets["core"] + overhead + recipe_budget)
            item = _item(
                f"loaded:{task['id']}",
                usage["loaded_prompt_bytes"], loaded_budget)
            items.append(item)
            tasks.append({
                "task_id": task["id"],
                "category": task["category"],
                "recipe": usage["recipe"],
                "core_bytes": usage["core_bytes"],
                "recipe_bytes": usage["recipe_bytes"],
                "prompt_bytes": usage["prompt_bytes"],
                "prompt_est_tokens": usage["prompt_est_tokens"],
                "loaded_prompt_bytes": usage["loaded_prompt_bytes"],
                "loaded_est_tokens": usage["loaded_est_tokens"],
                "loaded_budget": loaded_budget,
                "min_strength": task.get("min_strength", 80),
            })
    except Exception as exc:
        items.append(_item(f"tasks_import:{exc}", None, None))

    sample = None
    quality_failures = []
    try:
        sample = receipt_sample(root)
        for name, size in sample["sizes"].items():
            items.append(_item(name, size, budgets.get(name)))
        if sample["verdict"] != "PASS" \
                or sample["passed"] != sample["total"]:
            quality_failures.append(
                f"receipt sample is not PASS "
                f"({sample['verdict']} "
                f"{sample['passed']}/{sample['total']})")
        if not isinstance(sample["strength"], (int, float)) \
                or sample["strength"] < SAMPLE_MIN_STRENGTH:
            quality_failures.append(
                f"receipt sample strength {sample['strength']} "
                f"below floor {SAMPLE_MIN_STRENGTH}")
        if not sample["compact_shows_strength"]:
            quality_failures.append(
                "compact receipt no longer shows strength")
        if not sample["compact_shows_non_claims"]:
            quality_failures.append(
                "compact receipt no longer shows non-claims")
        for name, holds in (sample.get("quality")
                            or {}).items():
            if not holds:
                quality_failures.append(
                    f"receipt/lint quality: {name} lost")
    except Exception as exc:
        quality_failures.append(f"receipt sample failed: {exc}")

    failures = [
        (f"{i['name']}: missing" if i["bytes"] is None else
         f"{i['name']}: {i['bytes']} bytes over budget "
         f"{i['budget']} by {i['over_by']}")
        for i in items if not i["ok"]
    ] + quality_failures
    return {
        "ok": not failures,
        "items": items,
        "tasks": tasks,
        "receipt_sample": sample,
        "failures": failures,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true",
                        help="print the full report as JSON")
    parser.add_argument("--root", default=str(ROOT),
                        help="repo root to measure (default: this repo)")
    args = parser.parse_args(argv)
    report = measure(root=Path(args.root))
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        for item in report["items"]:
            size = ("missing" if item["bytes"] is None
                    else str(item["bytes"]))
            budget = ("-" if item["budget"] is None
                      else str(item["budget"]))
            mark = "ok  " if item["ok"] else "OVER"
            print(f"{mark} {item['name']:<28} {size:>8} "
                  f"/ {budget:>8} bytes "
                  f"(~{item['est_tokens']} tok)")
        sample = report["receipt_sample"]
        if sample:
            print(f"receipt sample: {sample['verdict']} "
                  f"{sample['passed']}/{sample['total']} "
                  f"strength {sample['strength']}/100 "
                  f"(floor {sample['min_strength']})")
        for failure in report["failures"]:
            print(f"FAIL {failure}")
        print("token budget: "
              + ("PASS" if report["ok"] else "FAIL"))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
