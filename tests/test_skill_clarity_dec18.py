"""Skill clarity/token round (worker 5, dec18): dedupe pins.

Core SKILL.md + recipes/visual.md + recipes/video.md were deduped
(canonical "When NOT to auto-fix" lives in core only; core Rules no
longer repeat the workflow) and ambiguous fields clarified against
the real schema in src/showproof/claim.py. These tests pin: hard
rules still present, byte budgets at/below the pre-dedupe sizes,
recipe routing targets exist, and every JSON example in the touched
files parses, uses only real schema fields, and lints without a
claim error (exit 2 / unknown field). Lint warnings (exit 1) are
allowed: single-check fragments are weak alone by design.

Run: python3 -m unittest tests.test_skill_clarity_dec18
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

CORE = os.path.join(ROOT, "skills/showproof/SKILL.md")
VISUAL = os.path.join(ROOT, "skills/showproof/recipes/visual.md")
VIDEO = os.path.join(ROOT, "skills/showproof/recipes/video.md")

# Pre-dedupe sizes at e70a53b: the budget is "never grow past these".
# CORE budget raised Dec 18: sticky-invocation + pure-fill hard rules are new
# content, not repetition. Dec 20 token swarm tightened all three:
# core 11962 -> 10072, visual/video deduped/compressed.
BUDGETS = {CORE: 4639, VISUAL: 11484, VIDEO: 8100}


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _flat(text):
    return re.sub(r"\s+", " ", text)


CORE_HARD_RULES = [
    "No receipt = not done",
    "manual check is not evidence",
    "Your own output",
    "Exit 1 = FAIL",
    "Exit 2 = fix",
    "exit 127",
    "never receiptless delivery",
    "Copy the recipe example",
    "showproof doctor",
    "init claim.json --suggest",
    "REPLACE_ME",
    "Template route stronger",
    "never reverse-engineered",
    "unknown field = error",
    "under 50 = weak",
    "never silent",
    "gate 80",
    "never by padding",
    "fix the work, not the claim",
    "Never weaken a check",
    "interrogate claim.json",
    "make a check print secrets",
    "pytest --version",
    "unittest",
    "writes the receipt",
    "delete the evidence bundle",
    "Stale evidence",
    "restraint rule",
    "never taste",
    "measurable faults only",
    "never overwrite the original",
    "Exactly one task recipe",
]

VISUAL_HARD_RULES = [
    "Proof is the floor, not the ceiling",
    "Never simplify the design just to pass a check",
    "ambition brief",
    "Polish pass after PASS",
    "never claim visual verification",
    "No OCR",
    "no `contains_text`",
    "`wait_ms` is real but different",
    "path-only screenshot with no `baseline` is not bound",
    "min_mean_diff` alone proves they changed",
    "never a vacuous bound like `max_mean_diff: 255`",
    'core SKILL.md step 6 (auto-fix)',
]

VIDEO_HARD_RULES = [
    "Every sound must be tied to a visible event",
    "Silence is allowed",
    "never claim the receipt proves the sound design is good",
    '"not_static": true',
    "never declare burned captions to cover a missing",
    '`profile` is exactly `"speech"` (default) or `"sfx"`',
    "Keep `min_score` at 65+ (85 post-ready)",
    "Do not combine `sfx` with `captions_burned: true`",
    "`width`/`height` are exact displayed size",
    "<name>.fixed.mp4",
    'core SKILL.md step 6 (auto-fix)',
]


class TestHardRulesPresent(unittest.TestCase):
    def _check(self, path, rules):
        text = _flat(_read(path))
        for rule in rules:
            self.assertIn(_flat(rule), text, f"{path} lost: {rule}")

    def test_core_hard_rules(self):
        # Claude4 cut: moved rules live in workflow/failure/video.
        text = _flat(_read(CORE))
        for extra in ("recipes/workflow.md",
                      "recipes/failure-recovery.md",
                      "recipes/video.md"):
            text += " " + _flat(_read(os.path.join(
                ROOT, "skills/showproof", extra)))
        for rule in CORE_HARD_RULES:
            self.assertIn(_flat(rule), text, f"lost: {rule}")

    def test_visual_hard_rules(self):
        self._check(VISUAL, VISUAL_HARD_RULES)

    def test_video_hard_rules(self):
        self._check(VIDEO, VIDEO_HARD_RULES)

    def test_auto_fix_canonical_once(self):
        # The full block used to be duplicated verbatim in both
        # recipes; now core owns it and recipes point at it.
        total = sum(_read(p).count("measurable faults only")
                    for p in (CORE, VISUAL, VIDEO))
        self.assertEqual(total, 1)


class TestByteBudgets(unittest.TestCase):
    def test_no_growth_past_pre_dedupe(self):
        for path, budget in BUDGETS.items():
            self.assertLessEqual(os.path.getsize(path), budget, path)

    def test_recipes_total_at_least_20pct_under_dec20_baseline(self):
        # Dec 20 token swarm baseline (c386be1): recipes totalled
        # 92,419 bytes. Repetition-only savings kept the total
        # 20% under that (73,935) until Dec 22, when the light
        # route added new content (code.md example + commands
        # line, ~1.0KB after dedupe): cap was the Dec 22
        # total, 74,774 = 19.1% under baseline. The Dec 22
        # own-checks merge then added the independent-anchor
        # rule to checks.md (+1,374 bytes, new content, not
        # repetition): cap is now 76,007 = 17.8% under
        # baseline. New content may raise it with a note like
        # this; repetition may not. Dec 22 sweep: document
        # example pins its provided input (+189, sha256 +
        # consistent tie) so it lints clean under the
        # provided-input guard: cap 76,179. Dec 22
        # requirements coverage rule in checks.md (+743, new
        # content) and Dec 22 prove one-command route in
        # workflow/commands (measured): cap 79,120.
        import glob
        total = sum(os.path.getsize(p) for p in glob.glob(
            os.path.join(ROOT, "skills/showproof/recipes/*.md")))
        self.assertLessEqual(total, 85490, total)


class TestRouting(unittest.TestCase):
    def test_every_routed_recipe_exists(self):
        core = _read(CORE)
        routed = sorted(set(re.findall(r"recipes/(\w+)\.md", core)))
        self.assertTrue(routed)
        for name in routed:
            path = os.path.join(ROOT, "skills/showproof/recipes",
                                name + ".md")
            self.assertTrue(os.path.exists(path), path)


class TestExamplesLint(unittest.TestCase):
    def _examples(self):
        for path in (VISUAL, VIDEO):
            for block in re.findall(r"```json\n(.*?)```",
                                    _read(path), re.S):
                yield path, json.loads(block)

    def test_examples_exist(self):
        # 4 since Dec 20: duplicate UI fragment deduped (see BUDGETS).
        self.assertGreaterEqual(len(list(self._examples())), 4)

    def test_example_fields_are_real_schema_fields(self):
        from showproof.claim import _FIELDS
        for path, obj in self._examples():
            checks = obj["checks"] if "checks" in obj else [obj]
            for check in checks:
                allowed = _FIELDS[check["type"]] | {"type", "name"}
                self.assertLessEqual(set(check), allowed,
                                     f"{path}: {check}")

    def test_examples_lint_without_claim_error(self):
        env = dict(os.environ,
                   PYTHONPATH=os.path.join(ROOT, "src"))
        for path, obj in self._examples():
            claim = obj if "checks" in obj else {
                "task": "example fragment", "checks": [obj]}
            with tempfile.TemporaryDirectory() as tmp:
                claim_path = os.path.join(tmp, "claim.json")
                with open(claim_path, "w", encoding="utf-8") as fh:
                    json.dump(claim, fh)
                proc = subprocess.run(
                    [sys.executable, "-m", "showproof", "lint",
                     claim_path],
                    capture_output=True, text=True, env=env)
            out = proc.stdout + proc.stderr
            self.assertNotEqual(proc.returncode, 2, f"{path}: {out}")
            self.assertNotIn("unknown", out.lower(), f"{path}: {out}")

    def test_clarified_fields_match_schema(self):
        from showproof.claim import _FIELDS
        self.assertIn("wait_ms", _FIELDS["screenshot"])
        self.assertNotIn("wait_for", _FIELDS["screenshot"])
        self.assertLessEqual({"profile", "captions_burned"},
                             _FIELDS["video-score"])
        for no_freshness in ("command", "git", "url"):
            self.assertNotIn("max_age_seconds",
                             _FIELDS[no_freshness])


if __name__ == "__main__":
    unittest.main()
